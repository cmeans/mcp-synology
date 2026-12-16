"""How Photos', Download Station's and Surveillance Station's settings reach their tools (#910,
Phase 2). File Station's are in `filestation/test_registration_state.py`.

As there: the real server, an MCP client and the HTTP requests, with nothing that names where a
tool's function lives, so these tests stay as they are when registration is redesigned. (They do
name Photos' `tasks` and `transfer`, to give them a simulated clock.)
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

import httpx
import pytest
import respx
from mcp.client import Client

from mcp_synology.core.client import DsmClient
from mcp_synology.core.client.catalog import ApiCatalog
from mcp_synology.core.state import ApiInfoEntry
from mcp_synology.modules import surveillance
from mcp_synology.modules.photos import tasks as photo_tasks
from mcp_synology.modules.photos import transfer as photo_transfer
from mcp_synology.server import create_server
from tests.conftest import BASE_URL, make_api_cache, make_test_config
from tests.modules.photos.dsm import FakePhotos, api_cache, captured, install, make_client
from tests.virtual_clock import VirtualClock

if TYPE_CHECKING:
    from pathlib import Path

ITEM = "SYNO.Foto.Browse.Item"
FOLDER = "SYNO.Foto.Browse.Folder"
FILE = "SYNO.Foto.BackgroundTask.File"
INFO = "SYNO.Foto.BackgroundTask.Info"
# In a refusal of a local path outside the allowed folders.
REFUSED = "is outside the folders this server may use"


def connect(module: str, settings: dict[str, Any] | None = None, **top: Any) -> Client:
    enabled = {"enabled": True, "permission": "write", "settings": settings or {}}
    config = make_test_config(modules={module: enabled}, check_for_updates=False, **top)
    return Client(create_server(config))


def use_client(monkeypatch: pytest.MonkeyPatch, client: DsmClient) -> None:
    async def get_client(_: object) -> DsmClient:
        return client

    monkeypatch.setattr("mcp_synology.server.manager.SharedClientManager.get_client", get_client)


async def call(client: Client, tool: str, **args: Any) -> str:
    result = await client.call_tool(tool, args)
    return " ".join(getattr(c, "text", "") for c in result.content)


LOCAL_TOOLS: dict[str, tuple[str, dict[str, Any]]] = {
    "download_photos": ("photos", {"ids": [1], "dest_folder": "{folder}"}),
    "upload_photos": ("photos", {"local_paths": ["{folder}/f.jpg"], "folder_path": "/"}),
    "create_download": ("downloadstation", {"torrent_file_path": "{folder}/f.torrent"}),
    "get_camera_image": ("surveillance", {"camera_id": 1, "dest_folder": "{folder}"}),
    "download_recording": ("surveillance", {"recording_id": 1, "dest_folder": "{folder}"}),
}


@pytest.mark.parametrize("where", ["module", "shared", "both"])
@pytest.mark.parametrize("tool", LOCAL_TOOLS)
async def test_allowed_local_paths(
    tool: str, where: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The module's own allowed folders and the shared ones reach every tool that reads or
    writes local files: one outside them is refused, one inside isn't."""
    module, args = LOCAL_TOOLS[tool]
    inside, outside, other = tmp_path / "in", tmp_path / "out", tmp_path / "other"
    for folder in (inside, outside, other):
        folder.mkdir()
        (folder / "f.jpg").write_bytes(b"x")
        (folder / "f.torrent").write_bytes(b"d4:infod4:name1:aee")
    dsm = DsmClient(base_url=BASE_URL)
    cameras = {
        r.api_name: ApiInfoEntry(path="entry.cgi", min_version=1, max_version=9)
        for r in surveillance.MODULE_INFO.required_apis
    }
    dsm.apis = ApiCatalog({**make_api_cache(), **api_cache(), **cameras})
    use_client(monkeypatch, dsm)
    own = {"allowed_local_paths": [str(inside)]} if where != "shared" else {}
    shared_folder = inside if where == "shared" else other
    shared = {"allowed_local_paths": [str(shared_folder)]} if where != "module" else {}

    def given(value: Any, folder: Path) -> Any:
        if isinstance(value, list):
            return [given(v, folder) for v in value]
        return value.replace("{folder}", str(folder)) if isinstance(value, str) else value

    replies, sent = {}, {}
    with respx.mock(assert_all_called=False) as router:
        refused = {"success": False, "error": {"code": 105}}
        router.route().mock(return_value=httpx.Response(200, json=refused))
        async with dsm, connect(module, own, **shared) as client:
            for folder in (inside, outside, other):
                before = router.calls.call_count
                given_args = {k: given(v, folder) for k, v in args.items()}
                replies[folder.name] = await call(client, tool, **given_args)
                sent[folder.name] = router.calls.call_count - before
    assert REFUSED in replies["out"], replies["out"]
    assert REFUSED not in replies["in"], replies["in"]
    assert (REFUSED in replies["other"]) is (where != "both"), replies["other"]
    assert sent["in"], "nothing reached the NAS, so something else refused it"


@pytest.mark.parametrize(
    ("uri", "settings", "refused"),
    [
        ("http://nas.example.com/a.iso", {}, True),  # the configured host
        ("http://192.168.1.5/a.iso", {}, True),
        ("http://example.com/a.iso", {}, False),
        ("http://nas.example.com/a.iso", {"allow_local_addresses": True}, False),
    ],
)
@respx.mock
async def test_the_nas_and_its_network_as_download_sources(
    uri: str, settings: dict[str, Any], refused: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``connection.host`` and ``allow_local_addresses`` reach create_download."""
    dsm = DsmClient(base_url=BASE_URL)
    dsm.apis = ApiCatalog(make_api_cache())
    use_client(monkeypatch, dsm)
    route = respx.route().mock(return_value=httpx.Response(200, json={"success": False}))
    host = {"host": "nas.example.com", "port": 5000}
    async with dsm, connect("downloadstation", settings, connection=host) as client:
        reply = await call(client, "create_download", uri=uri)
    assert ("allow_local_addresses" in reply) is refused, reply
    assert route.called is not refused


@pytest.mark.parametrize(
    ("settings", "limit"), [({}, "300 s"), ({"max_recording_seconds": 60}, "60 s")]
)
async def test_max_recording_seconds(
    settings: dict[str, Any], limit: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The limit reaches download_recording, which refuses a longer stretch before any request."""
    use_client(monkeypatch, DsmClient(base_url=BASE_URL))
    stretch = {"start": "2026-01-01T00:00:00Z", "end": "2026-01-01T09:00:00Z"}
    async with connect("surveillance", settings) as client:
        reply = await call(client, "download_recording", camera_id=1, **stretch)
    assert f"({limit}) one call may save" in reply, reply


PHOTO_TASKS: dict[str, dict[str, Any]] = {
    "copy_photos": {"ids": [12], "destination_id": 14},
    "move_photos": {"ids": [12], "destination_id": 14},
    "delete_photos": {"ids": [12]},
    "delete_photo_folders": {"folder_ids": [14]},
}


@pytest.mark.parametrize(("setting", "seconds"), [(None, 30), (50, 50)], ids=["default", "set"])
@pytest.mark.parametrize("tool", PHOTO_TASKS)
@respx.mock
async def test_photos_task_timeout(
    tool: str, setting: int | None, seconds: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each of the four waits ``task_timeout``, then hands the task off."""
    item = {"id": 12, "filename": "f.jpg", "folder_id": 10}
    folder = {"id": 14, "name": "/dest", "parent": 10}
    fake = FakePhotos().on(ITEM, "get", 2, {"list": [item]}).on(ITEM, "count", 1, {"count": 1})
    fake.on(FOLDER, "get", 2, {"folder": folder})
    for method in ("copy", "move", "delete"):
        fake.on(FILE, method, 1, captured("bg-copy"))
    fake.on(INFO, "get_status", 1, captured("bg-copy-status"))
    install(fake)
    dsm = make_client()
    use_client(monkeypatch, dsm)
    clock = VirtualClock(monkeypatch)
    clock.patch_module(photo_tasks)
    settings = {} if setting is None else {"task_timeout": setting}
    async with dsm, connect("photos", settings) as client:
        start = clock.now()
        assert "photos:" in await call(client, tool, **PHOTO_TASKS[tool])
        assert clock.now() - start == pytest.approx(seconds, abs=3)
    # The three kinds of task answer alike here: the request says which one this was.
    assert [c.method for c in fake.of(FILE)] == [tool.split("_")[0]]


@pytest.mark.parametrize(("setting", "started"), [(None, 2), (10, 1)], ids=["default", "set"])
@respx.mock
async def test_photos_upload_budget(
    setting: int | None, started: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """upload_photos starts no new file after ``task_timeout``. Each upload takes 20 s here."""
    for n in range(4):
        (tmp_path / f"{n}.jpg").write_bytes(b"x")
    fake = FakePhotos().on(FOLDER, "get", 2, captured("folder-get-root"))
    stored = {"success": True, "data": {"action": "new", "id": 41}}
    fake.multipart = lambda _request: httpx.Response(200, json=stored)

    async def answer(request: httpx.Request) -> httpx.Response:
        if request.headers.get("content-type", "").startswith("multipart/"):
            await asyncio.sleep(20)
        return fake.handle(request)

    respx.route().mock(side_effect=answer)
    dsm = make_client()
    use_client(monkeypatch, dsm)
    VirtualClock(monkeypatch).patch_module(photo_transfer)
    settings: dict[str, Any] = {"allowed_local_paths": [str(tmp_path)]}
    if setting is not None:
        settings["task_timeout"] = setting
    paths = [str(tmp_path / f"{n}.jpg") for n in range(4)]
    async with dsm, connect("photos", settings) as client:
        reply = await call(client, "upload_photos", local_paths=paths, folder_path="/")
    assert f"Uploaded {started} of 4 file(s)" in reply, reply
