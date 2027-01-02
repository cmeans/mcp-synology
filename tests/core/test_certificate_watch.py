"""#886: a certificate the connection doesn't trust is explained in every tool's reply, whatever
the tool made of it (a lost connection, a section left out, a task handed off)."""

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from mcp.client import Client
from mcp.server.mcpserver.exceptions import ToolError

from mcp_synology.core import tls
from mcp_synology.core.certificate_watch import note_certificate_failure, watch_certificates
from mcp_synology.core.client import DsmClient
from mcp_synology.core.client.catalog import ApiCatalog
from mcp_synology.core.state import ApiInfoEntry
from mcp_synology.modules.filestation import metadata, search
from mcp_synology.modules.filestation.tasks import follow_up, polling
from mcp_synology.server import create_server
from mcp_synology.server.errors import certificate_note, with_certificate_failure
from mcp_synology.server.registry import _MODULE_REGISTRY
from tests.conftest import make_api_cache, make_test_config
from tests.modules.filestation.test_registration_state import PATH_CALLS
from tests.modules.photos.dsm import api_cache
from tests.virtual_clock import VirtualClock

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

EXPLAINED = "presented a different certificate from the one this config trusts"

# One call per tool that reaches the NAS. "{dir}" is an allowed local folder.
CALLS: dict[str, dict[str, Any]] = {
    **{name: args for name, args in PATH_CALLS.items() if " " not in name},
    "download_file": {"path": "/s/a", "dest_folder": "{dir}"},
    "upload_file": {"dest_folder": "/s/d", "local_path": "{dir}/f.jpg"},
    "list_shares": {},
    "file_task": {"handle": "delete:FileStation_5A", "action": "status"},
    "get_system_info": {},
    "get_resource_usage": {},
    "list_photos": {},
    "list_photo_collections": {"type": "album"},
    "get_photo": {"ids": [1]},
    "download_photos": {"ids": [1], "dest_folder": "{dir}"},
    "photo_album": {"action": "create", "name": "a"},
    "photo_share_link": {"action": "share", "album_id": 1},
    "photo_folder": {"action": "create", "name": "a", "parent_path": "/"},
    "tag_photos": {"action": "add", "ids": [1], "tags": ["a"]},
    "edit_photo": {"ids": [1], "rating": 3},
    "edit_person": {"action": "rename", "person_id": 1, "name": "a"},
    "photo_request": {"action": "list"},
    "merge_people": {"target_id": 1, "merge_ids": [2]},
    "delete_photo_albums": {"album_ids": [1]},
    "upload_photos": {"local_paths": ["{dir}/f.jpg"], "folder_path": "/"},
    "copy_photos": {"ids": [1], "destination_id": 2},
    "move_photos": {"ids": [1], "destination_id": 2},
    "photo_task": {},
    "delete_photos": {"ids": [1]},
    "delete_photo_folders": {"folder_ids": [1]},
    "list_downloads": {},
    "get_download_info": {"task_ids": ["dbid_1"]},
    "get_download_stats": {},
    "get_download_config": {},
    "get_schedule": {},
    "create_download": {"uri": "http://example.com/a.iso"},
    "delete_download": {"task_ids": ["dbid_1"]},
    "pause_download": {"task_ids": ["dbid_1"]},
    "resume_download": {"task_ids": ["dbid_1"]},
    "edit_download": {"task_ids": ["dbid_1"], "destination": "s"},
    "set_download_config": {"bt_max_download": 1},
    "set_schedule": {"enabled": True},
    "get_storage_overview": {},
    "list_storage_pools": {},
    "list_volumes": {},
    "list_disks": {},
    "list_ssd_caches": {},
    "get_storage_schedules": {},
    "get_storage_settings": {},
    "list_external_storage": {},
    "get_volume": {"volume": "volume_1"},
    "get_disk": {"disk": "sda"},
    "list_snapshots": {},
    "list_packages": {},
    "get_package": {"package": "p"},
    "search_packages": {},
    "control_container": {"container": "a", "action": "stop"},
    "delete_container": {"container": "a"},
    "pull_container_image": {"image": "a"},
    "delete_container_image": {"image": "a"},
    "update_container_image": {"image": "a"},
    "delete_unused_images": {},
    "export_container_image": {"image": "a", "folder": "/docker"},
    "import_container_image": {"file": "/docker/a.tar"},
    "add_image_registry": {"name": "r", "url": "https://r.example.com"},
    "choose_image_registry": {"registry": "r"},
    "delete_image_registry": {"registry": "r"},
    "create_container_network": {"name": "n"},
    "change_container_network": {"container": "web", "network": "n", "action": "connect"},
    "delete_container_network": {"network": "n"},
    "create_container": {"image": "busybox:1", "name": "web"},
    "edit_container": {"container": "web", "auto_restart": True},
    "control_compose_project": {"project": "p", "action": "stop"},
    "delete_container_project": {"project": "p"},
    "create_container_project": {"name": "p", "folder": "/docker/p"},
    "edit_container_project": {"project": "p", "compose": "services:"},
    "build_container_project": {"project": "p"},
    "control_package": {"package": "a", "action": "stop"},
    "install_package": {"package": "a"},
    "update_package": {"package": "a"},
    "uninstall_package": {"package": "a"},
    "list_containers": {},
    "get_container": {"container": "c"},
    "get_container_log": {"container": "c"},
    "list_container_events": {},
    "list_container_images": {},
    "get_container_image": {"image": "i"},
    "search_image_registry": {"query": "q"},
    "list_image_tags": {"image": "i"},
    "list_image_registries": {},
    "list_container_networks": {},
    "list_container_projects": {},
    "get_container_project": {"project": "p"},
    "share_snapshot": {"action": "create", "share": "s"},
    "delete_snapshots": {"share": "s", "snapshots": ["GMT+00-2026.10.28-15.04.00"]},
    "set_snapshot_schedule": {"share": "s", "enabled": False},
    "get_surveillance_info": {},
    "list_cameras": {},
    "get_home_mode": {},
    "get_camera": {"camera_id": 1},
    "list_recordings": {},
    "get_camera_image": {"camera_id": 1, "dest_folder": "{dir}"},
    "list_camera_snapshots": {},
    "list_surveillance_logs": {},
    "download_recording": {"recording_id": 1, "dest_folder": "{dir}"},
    "move_camera": {"camera_id": 1, "action": "home"},
}


def changed_certificate() -> httpx.ConnectError:
    """As httpx raises it: the certificate's own error is the cause."""
    changed = tls.CertificateChanged("cd" * 32, "ab" * 32)
    exc = httpx.ConnectError(str(changed))
    exc.__cause__ = changed
    return exc


def _client(monkeypatch: pytest.MonkeyPatch) -> DsmClient:
    """A client that logged in before the certificate changed, on a NAS with every API."""
    dsm = DsmClient(base_url="https://nas:5443")
    others = {
        r.api_name: ApiInfoEntry(path="entry.cgi", min_version=1, max_version=9)
        for m in _MODULE_REGISTRY.values()
        for r in m.MODULE_INFO.required_apis
    }
    # Not required of any NAS: DSM 7.1 doesn't have it.
    others["SYNO.Docker.Project"] = others["SYNO.Docker.Container"]
    dsm.apis = ApiCatalog({**others, **make_api_cache(), **api_cache()})

    async def get_client(_: object) -> DsmClient:
        return dsm

    monkeypatch.setattr("mcp_synology.server.manager.SharedClientManager.get_client", get_client)
    return dsm


def _answer_with(dsm: DsmClient, answer: Callable[[httpx.Request], httpx.Response]) -> list[str]:
    """Answers what the open client sends; the URLs it sent. Not respx, which replaces the
    cause of an exception it raises."""
    sent: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        sent.append(str(request.url))
        return answer(request)

    for http in (dsm._http, dsm._http_once):
        assert http is not None
        http._transport = httpx.MockTransport(handle)
    return sent


def _server(folder: Path) -> Client:
    everything: dict[str, Any] = {
        name: {"enabled": True, "permission": "write"} for name in _MODULE_REGISTRY
    }
    everything["containers"]["settings"] = {"allow_create": True}
    config = make_test_config(
        modules=everything, check_for_updates=False, allowed_local_paths=[str(folder)]
    )
    return Client(create_server(config))


def _given(value: Any, folder: Path) -> Any:
    if isinstance(value, list):
        return [_given(v, folder) for v in value]
    return value.replace("{dir}", str(folder)) if isinstance(value, str) else value


def test_every_tool_has_a_call() -> None:
    assert set(CALLS) == {t.name for m in _MODULE_REGISTRY.values() for t in m.MODULE_INFO.tools}


@pytest.mark.parametrize("tool", CALLS)
async def test_every_tool_explains_a_changed_certificate(
    tool: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "f.jpg").write_bytes(b"x")
    clock = VirtualClock(monkeypatch)
    for module in (search, metadata, polling, follow_up):
        clock.patch_module(module)
    dsm = _client(monkeypatch)

    def refuse(_: httpx.Request) -> httpx.Response:
        raise changed_certificate()

    async with dsm, _server(tmp_path) as client:
        sent = _answer_with(dsm, refuse)
        args = {k: _given(v, tmp_path) for k, v in CALLS[tool].items()}
        result = await client.call_tool(tool, args)
    assert sent, "the tool refused the call itself, so this tests nothing"
    text = " ".join(getattr(c, "text", "") for c in result.content)
    assert text.count(EXPLAINED) == 1, text
    assert tls.shown("ab" * 32) in text
    assert "may still have applied" not in text, "nothing was sent"
    if result.is_error:
        assert json.loads(text[text.index("{") :])["error"]["retryable"] is False, text


async def test_a_task_started_before_it_keeps_its_handle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The delete is running on the NAS: the reply must still say how to follow it up, and a
    pending update notice comes last."""

    async def notice(_: object) -> str:
        return "\n\nUPDATE NOTICE"

    monkeypatch.setattr("mcp_synology.server.updates.UpdateNotifier.take_update_notice", notice)
    VirtualClock(monkeypatch).patch_module(polling)
    dsm = _client(monkeypatch)

    def answer(request: httpx.Request) -> httpx.Response:
        query = dict(request.url.params)
        if query["method"] == "status":
            raise changed_certificate()
        data: dict[str, Any] = {"taskid": "FileStation_5A", "tasks": [], "total": 0, "offset": 0}
        if query["method"] == "list_share":
            data = {"shares": [{"name": "s", "path": "/s", "isdir": True}], "total": 1, "offset": 0}
        elif query["method"] == "getinfo":
            data = {"files": [{"name": "a", "path": "/s/a", "isdir": False}]}
        return httpx.Response(200, json={"success": True, "data": data})

    async with dsm, _server(tmp_path) as client:
        _answer_with(dsm, answer)
        result = await client.call_tool("delete_files", {"paths": ["/s/a"]})
    text = " ".join(getattr(c, "text", "") for c in result.content)
    assert "delete:FileStation_5A" in text, text
    assert text.index(EXPLAINED) < text.index("UPDATE NOTICE"), text
    assert "localhost:5443" in text, "the command to compare fingerprints has the NAS's port"


@pytest.mark.parametrize(
    "source", [{"uri": "http://example.com/a"}, {"torrent_file_path": "{dir}/a.torrent"}]
)
async def test_a_create_that_wasnt_sent_isnt_reported_as_maybe_applied(
    source: dict[str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only the create is refused, as when the reads before it use a connection already open."""
    (tmp_path / "a.torrent").write_bytes(b"d8:announce3:abce")
    dsm = _client(monkeypatch)
    creates = 0

    def answer(request: httpx.Request) -> httpx.Response:
        nonlocal creates
        if request.method == "POST":
            creates += 1
            raise changed_certificate()
        return httpx.Response(200, json={"success": True, "data": {"default_destination": "s"}})

    async with dsm, _server(tmp_path) as client:
        _answer_with(dsm, answer)
        args = {k: _given(v, tmp_path) for k, v in source.items()}
        result = await client.call_tool("create_download", {**args, "destination": "s"})
    assert creates == 1
    text = " ".join(getattr(c, "text", "") for c in result.content)
    assert "may still have applied" not in text, text
    assert text.count(EXPLAINED) == 1, text


async def test_a_call_waiting_on_another_calls_login_is_told_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dsm = _client(monkeypatch)
    logins = 0

    async def login() -> None:
        nonlocal logins
        logins += 1
        await asyncio.sleep(0.05)
        error = changed_certificate()
        note_certificate_failure(error)  # as the client that sent it does
        raise error

    dsm.sid = "expired"
    dsm.set_re_auth_callback(login)
    async with dsm, _server(tmp_path) as client:
        _answer_with(
            dsm, lambda _: httpx.Response(200, json={"success": False, "error": {"code": 119}})
        )
        tools = ("get_storage_settings", "list_external_storage")
        results = await asyncio.gather(*(client.call_tool(t, {}) for t in tools))
    assert logins == 1
    for result in results:
        text = " ".join(getattr(c, "text", "") for c in result.content)
        assert text.count(EXPLAINED) == 1, text


@pytest.mark.parametrize("action", ["status", "stop"])
async def test_file_tasks_login_that_meets_one_is_told_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, action: str
) -> None:
    """It raises the login's own error, which has to keep the certificate failure behind it."""
    dsm = _client(monkeypatch)

    async def login() -> None:
        error = changed_certificate()
        note_certificate_failure(error)
        raise error

    dsm.sid = "expired"
    dsm.set_re_auth_callback(login)
    async with dsm, _server(tmp_path) as client:
        _answer_with(
            dsm, lambda _: httpx.Response(200, json={"success": False, "error": {"code": 119}})
        )
        given = {"handle": "delete:FileStation_5A", "action": action}
        result = await client.call_tool("file_task", given)
    text = " ".join(getattr(c, "text", "") for c in result.content)
    assert text.count(EXPLAINED) == 1, text
    assert '"retryable": false' in text


class TestWatch:
    def test_another_network_error_is_left_alone(self) -> None:
        error = ToolError('x: {"error": {"retryable": true}}')
        with watch_certificates() as watch:
            note_certificate_failure(httpx.ConnectError("refused"))
        assert certificate_note(watch) == ""
        assert with_certificate_failure(error, watch) is error

    def test_a_later_network_error_doesnt_replace_it(self) -> None:
        with watch_certificates() as watch:
            note_certificate_failure(changed_certificate())
            note_certificate_failure(httpx.PoolTimeout(""))
        assert EXPLAINED in certificate_note(watch)

    def test_the_tools_own_words_stay(self) -> None:
        body = {"error": {"message": "Already deleted: /s/a", "retryable": True}}
        for own in (None, "Try again."):
            given = {"error": {**body["error"], **({"suggestion": own} if own else {})}}
            with watch_certificates() as watch:
                note_certificate_failure(changed_certificate())
            told = str(with_certificate_failure(ToolError(f"x: {json.dumps(given)}"), watch))
            assert told.startswith("x: ")
            error = json.loads(told.removeprefix("x: "))["error"]
            assert error["message"] == "Already deleted: /s/a"
            assert error["retryable"] is False
            assert EXPLAINED in error["suggestion"]
            assert (own or "Don't retry.") in error["suggestion"][-60:]

    def test_an_error_that_isnt_structured(self) -> None:
        with watch_certificates() as watch:
            note_certificate_failure(changed_certificate())
        told = str(with_certificate_failure(ToolError("odd {text"), watch))
        assert told.startswith("odd {text\n\n")
        assert EXPLAINED in told

    async def test_a_task_the_call_starts_is_watched_and_the_next_call_isnt_told(self) -> None:
        async def fails() -> None:
            note_certificate_failure(changed_certificate())

        with watch_certificates() as first:
            await asyncio.create_task(fails())
        with watch_certificates() as second:
            pass
        assert certificate_note(first)
        assert certificate_note(second) == ""
