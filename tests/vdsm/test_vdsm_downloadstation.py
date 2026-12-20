"""Integration tests for Download Station tools against virtual-dsm.

Requires DS installed in the golden image (see tests/vdsm/setup_dsm.py
_install_download_station_via_ssh). Tests skip only when the golden image's
meta.json doesn't list DS; an image that lists it but whose DS APIs are
missing (a stopped package) goes to ds_backend_ready and fails on CI.

One test per tool, exercising the real call shapes verified in #123: string
task statuses, the DS2 weekly-plan API, ``setserverconfig``, ``Task.edit``
v2, DS2 create (URI as form POST, torrent as multipart), and DSM's actual
delete semantics. Run on every DSM version CI runs (``--dsm-version``; see this folder's CLAUDE.md).

Run with: uv run pytest -m vdsm -v tests/vdsm/test_vdsm_downloadstation.py
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import re
import time
from typing import TYPE_CHECKING, Any
from urllib.parse import urlencode

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from tests.vdsm.golden_image import download_station_skip_reason, load_golden_meta
from tests.vdsm.ssh import ssh_exec

if TYPE_CHECKING:
    from pathlib import Path

    from mcp_synology.core.client import DsmClient
    from tests.personas import Persona, ReauthSpy

pytestmark = pytest.mark.vdsm


# A magnet URI that's parseable but won't actually leech anything in CI
# (random hex hash with no real torrent behind it). DS accepts magnets at
# create time without verifying the swarm — the task sits at "waiting" or
# "downloading" with 0 bytes, which is fine for exercising the tools.
_FAKE_MAGNET = "magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567&dn=test-file"

_TASK_ID = re.compile(r"\bdbid_\d+\b")


def _magnet(n: int) -> str:
    """A distinct fake magnet per ``n`` (DS rejects a second task with the same hash)."""
    return f"magnet:?xt=urn:btih:{n:040x}&dn=test-file-{n}"


# HTTP download tests fetch a file the NAS serves itself (File Station
# Download on the guest's own 127.0.0.1:5000), so they never depend on an
# external host. External hosts made these tests skip on a slow network, and
# dual-stack ones never finish on DSM 7.1: vdsm's QEMU networking has no IPv6
# route and DS 3.9 does not fall back to IPv4 (#123).
_SOURCE_DIR = "/testshare"
_SOURCE_NAME = "ds-source.bin"
_SOURCE_SIZE = 4 * 1024 * 1024


def _unpack(nas_client: Any) -> tuple[DsmClient, Any, Any, dict[str, str]]:
    """Unpack the nas_client tuple yielded by conftest."""
    return nas_client  # type: ignore[return-value]


@pytest.fixture
async def _ds_available(
    nas_client: Any,
    dsm_version: str,
    request: pytest.FixtureRequest,
    live_clients: set[DsmClient],
) -> bool:
    """Skip if the image has no DS; otherwise wait (once per session) for its back end."""
    client, _, _, _ = _unpack(nas_client)
    info = await client.query_api_info()
    reason = download_station_skip_reason(load_golden_meta(dsm_version), info)
    if reason is not None:
        pytest.skip(reason)
    request.getfixturevalue("ds_backend_ready")
    # Each client cached the API list when it logged in. For the session's first DS test
    # that can be before the wait above, and a slow boot registers DS's APIs only after
    # it (CI, DSM 7.1: "API 'SYNO.DownloadStation.Task' not found"). Refresh every open
    # client; one created later logs in after the wait and is already current.
    for open_client in list(live_clients):
        await open_client.query_api_info()
    return True


async def _all_task_ids(client: DsmClient) -> list[str]:
    data = await client.request("SYNO.DownloadStation.Task", "list", version=1)
    return [str(t["id"]) for t in data.get("tasks", [])]


@pytest.fixture
async def _clean_queue(nas_client: Any, _ds_available: bool) -> Any:
    """Start and end each write test with an empty DS queue."""
    client, _, _, _ = _unpack(nas_client)

    async def _purge() -> None:
        ids = await _all_task_ids(client)
        if ids:
            await client.request(
                "SYNO.DownloadStation.Task",
                "delete",
                version=1,
                params={"id": ",".join(ids), "force_complete": "false"},
            )

    await _purge()
    yield
    await _purge()


def _ids_in(text: str) -> list[str]:
    return _TASK_ID.findall(text)


def _synthetic_torrent(tmp_path: Path) -> Path:
    """A minimal valid single-file .torrent (bencoded), no network needed."""

    def b(x: Any) -> bytes:
        if isinstance(x, int):
            return b"i%de" % x
        if isinstance(x, str):
            x = x.encode()
        if isinstance(x, bytes):
            return b"%d:%s" % (len(x), x)
        return b"d" + b"".join(b(k) + b(x[k]) for k in sorted(x)) + b"e"

    payload = b"mcp-synology vdsm torrent payload" * 64
    info = {
        "name": "vdsm-probe.bin",
        "length": len(payload),
        "piece length": 16384,
        "pieces": hashlib.sha1(payload).digest(),  # noqa: S324 — BitTorrent v1 uses SHA-1
    }
    path = tmp_path / "vdsm-probe.torrent"
    path.write_bytes(b({"announce": "http://127.0.0.1:1/announce", "info": info}))
    return path


def _local_url(client: DsmClient) -> str:
    """URL for the NAS-served source file, fetched by DS from inside the guest."""
    query = urlencode(
        {
            "api": "SYNO.FileStation.Download",
            "version": "2",
            "method": "download",
            "mode": "download",
            "path": f"{_SOURCE_DIR}/{_SOURCE_NAME}",
            # DS fetches this URL itself, so the session can't go as the cookie.
            # JSON-quoted, since DSM misreads some session IDs as a bare _sid (#176).
            "_sid": json.dumps(client.sid or ""),
        }
    )
    return f"http://127.0.0.1:5000/webapi/entry.cgi?{query}"


async def _writable_names(client: DsmClient) -> list[str]:
    listing = await client.request(
        "SYNO.FileStation.List", "list", version=2, params={"folder_path": "/writable"}
    )
    return [f["name"] for f in listing.get("files", [])]


async def _remove_from_writable(client: DsmClient, name: str) -> None:
    from mcp_synology.modules.filestation.operations.delete import delete_files

    if name in await _writable_names(client):
        await delete_files(client, paths=[f"/writable/{name}"])


@pytest.fixture
async def _local_source(nas_client: Any, _clean_queue: None, tmp_path: Path) -> Any:
    """Put a random file on the NAS for DS to download; clean up its copies after."""
    from mcp_synology.modules.filestation.transfer import upload_file

    client, _, _, _ = _unpack(nas_client)
    local = tmp_path / _SOURCE_NAME
    local.write_bytes(os.urandom(_SOURCE_SIZE))
    await upload_file(client, local_path=str(local), dest_folder=_SOURCE_DIR, overwrite=True)
    await _remove_from_writable(client, _SOURCE_NAME)
    yield _local_url(client)
    await _remove_from_writable(client, _SOURCE_NAME)


async def _task(client: DsmClient, task_id: str) -> dict[str, Any]:
    data = await client.request(
        "SYNO.DownloadStation.Task",
        "getinfo",
        version=1,
        params={"id": task_id, "additional": "transfer"},
    )
    return data["tasks"][0]  # type: ignore[no-any-return]


async def _wait_for(
    client: DsmClient, task_id: str, done: Any, *, timeout: float = 120
) -> dict[str, Any]:
    """Poll a task until ``done(task)`` is true; fail with its last state otherwise."""
    deadline = time.monotonic() + timeout
    task = await _task(client, task_id)
    while not done(task):
        if task["status"] == "error" or time.monotonic() > deadline:
            pytest.fail(f"task {task_id} never reached the expected state: {task}")
        await asyncio.sleep(2)
        task = await _task(client, task_id)
    return task


def _downloaded(task: dict[str, Any]) -> int:
    return int(task.get("additional", {}).get("transfer", {}).get("size_downloaded", 0))


# An HTTP/1.0 server with no Content-Length, run inside the DSM guest (#355): DS
# can't know the size until the connection closes. 40 chunks of 64 KiB, one every
# 0.75 s, so the task stays partial for about 30 s.
_UNSIZED_PORT = 8099
_UNSIZED_BYTES = 40 * 65536
_UNSIZED_SERVER = f"""
import socket, time
s = socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
s.bind(("127.0.0.1", {_UNSIZED_PORT})); s.listen(5)
while True:
    c, _ = s.accept()
    try:
        c.recv(65536)
        c.sendall(b"HTTP/1.0 200 OK\\r\\nContent-Type: application/octet-stream\\r\\n"
                  b"Connection: close\\r\\n\\r\\n")
        for _ in range(40):
            c.sendall(b"x" * 65536); time.sleep(0.75)
    except Exception:
        pass
    c.close()
"""


@pytest.fixture
def _unsized_server(vdsm_container: Any, dsm_version: str) -> Any:
    """Serve an unsized download on the guest's loopback; stop it after."""
    password = str(load_golden_meta(dsm_version).get("admin_password", ""))

    def ssh(cmd: str) -> tuple[int, str]:
        return ssh_exec(vdsm_container.host, vdsm_container.ssh_port, password, cmd, sudo=False)

    def run(cmd: str) -> str:
        rc, out = ssh(cmd)
        assert rc == 0, f"{cmd!r} failed ({rc}): {out}"
        return out

    script = base64.b64encode(_UNSIZED_SERVER.encode()).decode()
    run(f"echo {script} | base64 -d > /tmp/mcp_unsized.py")
    run("setsid nohup python3 /tmp/mcp_unsized.py > /dev/null 2>&1 < /dev/null &")
    time.sleep(2)
    try:
        yield f"http://127.0.0.1:{_UNSIZED_PORT}/mcp-unsized.bin"
    finally:
        # Best effort, so a failed test keeps its own error. The brackets keep the
        # name out of this shell's own command line, or pkill would kill the shell.
        rc, out = ssh("pkill -f '[m]cp_unsized.py'; rm -f /tmp/[m]cp_unsized.py")
        if rc != 0:
            print(f"unsized server cleanup failed ({rc}): {out}")


# A sized download served slowly inside the DSM guest, so a task stays partial without
# writing Download Station's settings (#208: the NAS-wide `http_max_download` cap the
# unfinished-task test used to set was written seconds before its task, where the stall
# began in 5 of the 9 hits analyzed). 4 MiB, one 16 KiB chunk a second: partial for about
# four minutes.
# One thread a connection, so a retry by DS doesn't wait behind the first.
_SLOW_PORT = 8098
_SLOW_CHUNKS = 256
_SLOW_SERVER = f"""
import socket, threading, time
def serve(c):
    try:
        c.recv(65536)
        c.sendall(b"HTTP/1.0 200 OK\\r\\nContent-Type: application/octet-stream\\r\\n"
                  b"Content-Length: {_SLOW_CHUNKS * 16384}\\r\\nConnection: close\\r\\n\\r\\n")
        for _ in range({_SLOW_CHUNKS}):
            c.sendall(b"x" * 16384); time.sleep(1)
    except Exception:
        pass
    c.close()
s = socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
s.bind(("127.0.0.1", {_SLOW_PORT})); s.listen(5)
while True:
    c, _ = s.accept()
    threading.Thread(target=serve, args=(c,), daemon=True).start()
"""


@pytest.fixture
def _slow_server(vdsm_container: Any, dsm_version: str) -> Any:
    """Serve a sized download slowly on the guest's loopback; stop it after."""
    password = str(load_golden_meta(dsm_version).get("admin_password", ""))

    def ssh(cmd: str) -> tuple[int, str]:
        return ssh_exec(vdsm_container.host, vdsm_container.ssh_port, password, cmd, sudo=False)

    script = base64.b64encode(_SLOW_SERVER.encode()).decode()
    for cmd in (
        f"echo {script} | base64 -d > /tmp/mcp_slow.py",
        "setsid nohup python3 /tmp/mcp_slow.py > /dev/null 2>&1 < /dev/null &",
    ):
        rc, out = ssh(cmd)
        assert rc == 0, f"{cmd!r} failed ({rc}): {out}"
    time.sleep(2)
    try:
        yield f"http://127.0.0.1:{_SLOW_PORT}/mcp-slow.bin"
    finally:
        rc, out = ssh("pkill -f '[m]cp_slow.py'; rm -f /tmp/[m]cp_slow.py")
        if rc != 0:
            print(f"slow server cleanup failed ({rc}): {out}")


class TestVdsmDownloadStationReads:
    async def test_list_downloads_empty_queue(self, nas_client: Any, _clean_queue: None) -> None:
        from mcp_synology.modules.downloadstation.tasks import list_downloads

        client, _, _, _ = _unpack(nas_client)
        result = await list_downloads(client)
        assert "Download Station queue" in result
        assert "No items to display" in result

    async def test_get_download_stats_returns_speeds(
        self, nas_client: Any, _ds_available: bool
    ) -> None:
        from mcp_synology.modules.downloadstation.stats import get_download_stats

        client, _, _, _ = _unpack(nas_client)
        result = await get_download_stats(client)
        assert "Download (total)" in result
        assert "Upload (total)" in result

    async def test_get_download_config_returns_known_fields(
        self, admin_client: Any, _ds_available: bool
    ) -> None:
        from mcp_synology.modules.downloadstation.config import get_download_config

        client, _, _, _ = _unpack(admin_client)
        result = await get_download_config(client)
        assert "Default destination" in result
        assert "BT max download" in result
        # The bake configured default_destination=writable; as admin this is
        # the NAS-wide view (the test user's view is pinned in TestVdsmDownloadStationNonAdmin).
        assert "writable" in result
        assert "your user view" not in result

    async def test_get_schedule_returns_flags_rates_and_grid(
        self, admin_client: Any, _ds_available: bool
    ) -> None:
        from mcp_synology.modules.downloadstation.config import get_schedule

        client, _, _, _ = _unpack(admin_client)
        result = await get_schedule(client)
        assert "Enabled" in result
        assert "Limited download rate" in result
        assert "Sun" in result and "Sat" in result
        assert "Legend" in result
        assert "malformed" not in result


class TestVdsmDownloadStationTasks:
    async def test_create_list_info_pause_resume_edit_delete(
        self, nas_client: Any, _clean_queue: None
    ) -> None:
        from mcp_synology.modules.downloadstation.tasks import (
            create_download,
            delete_download,
            edit_download,
            get_download_info,
            list_downloads,
            pause_download,
            resume_download,
        )

        client, _, _, _ = _unpack(nas_client)

        created = await create_download(client, uri=_FAKE_MAGNET, destination="writable")
        ids = _ids_in(created)
        assert len(ids) == 1, f"create_download should return the new task id:\n{created}"
        task_id = ids[0]

        listed = await list_downloads(client)
        assert task_id in listed
        assert "unknown(" not in listed  # string statuses render (#123 bug 1)
        in_flight = await list_downloads(client, status_filter="downloading")
        assert task_id in in_flight  # filters work on string statuses

        info = await get_download_info(client, task_ids=[task_id])
        assert "Detail" in info and "writable" in info
        # Several IDs, one missing: getinfo 404s the whole call, so each is read alone (#998).
        both = await get_download_info(client, task_ids=[task_id, "dbid_999999999"])
        assert "writable" in both
        assert both.endswith("dbid_999999999: not found (no such task, or not yours).")

        paused = await pause_download(client, task_ids=[task_id])
        assert "ok" in paused
        assert task_id in await list_downloads(client, status_filter="paused")
        resumed = await resume_download(client, task_ids=[task_id])
        assert "ok" in resumed

        edited = await edit_download(client, task_ids=[task_id], destination="testshare")
        assert "ok" in edited  # Task.edit v2 (#123 bug 5)
        assert "testshare" in await get_download_info(client, task_ids=[task_id])

        deleted = await delete_download(client, task_ids=[task_id])
        assert "ok" in deleted
        assert task_id not in await _all_task_ids(client)

    async def test_list_downloads_reports_true_total_and_pages(
        self, nas_client: Any, _clean_queue: None
    ) -> None:
        """#140: v1 Task.list's ``total`` is the page size, not the queue size."""
        from mcp_synology.modules.downloadstation.tasks import create_download, list_downloads

        client, _, _, _ = _unpack(nas_client)
        ids = [
            _ids_in(await create_download(client, uri=_magnet(i), destination="writable"))[0]
            for i in range(3)
        ]

        first = await list_downloads(client, limit=2)
        assert "Download Station queue (all" in first  # not a task's title (#140)
        assert "3 task(s) total; showing 1–2." in first, first
        assert "offset=2" in first
        rest = await list_downloads(client, offset=2, limit=2)
        assert "3 task(s) total; showing 3–3." in rest, rest
        assert sorted(_ids_in(first) + _ids_in(rest)) == sorted(ids)

    async def test_pause_holds_on_a_task_still_starting(
        self, nas_client: Any, _clean_queue: None
    ) -> None:
        """#243: a pause sent 1.5 to 2 s after create was undone about 3 times in 10. The
        tool checks, and pauses again, so an `ok` is still true well after the window."""
        from mcp_synology.modules.downloadstation.tasks import create_download, pause_download

        client, _, _, _ = _unpack(nas_client)
        for i, delay in enumerate([1.5, 2.0] * 4):
            task_id = _ids_in(
                await create_download(client, uri=_magnet(500 + i), destination="writable")
            )[0]
            await asyncio.sleep(delay)
            reply = await pause_download(client, task_ids=[task_id])
            assert "ok" in reply.split(), reply
            await asyncio.sleep(2)
            task = await _task(client, task_id)
            assert task["status"] == "paused", (delay, task)
            await client.request(
                "SYNO.DownloadStation.Task",
                "delete",
                version=1,
                params={"id": task_id, "force_complete": "false"},
            )

    async def test_pause_of_several_tasks_reads_each_one(
        self, nas_client: Any, _clean_queue: None
    ) -> None:
        """#545: `getinfo` for a list gives a string status only to the first task and an integer
        to the rest, so every task after the first read as unknown, and one that was undone got
        no second pause. In the window on purpose, as a multi-ID call meets it."""
        from mcp_synology.modules.downloadstation.tasks import create_download, pause_download

        client, _, _, _ = _unpack(nas_client)
        for round_number, delay in enumerate([1.5, 2.0]):
            ids = [
                _ids_in(
                    await create_download(
                        client, uri=_magnet(600 + round_number * 10 + i), destination="writable"
                    )
                )[0]
                for i in range(3)
            ]
            await asyncio.sleep(delay)
            reply = await pause_download(client, task_ids=ids)
            for task_id in ids:
                row = next(ln for ln in reply.splitlines() if task_id in ln)
                assert row.split()[1:] == ["ok"], reply
            await asyncio.sleep(2)
            for task_id in ids:
                task = await _task(client, task_id)
                assert task["status"] == "paused", (delay, task)

    async def test_a_list_reads_finished_and_failed_tasks_after_the_first(
        self, nas_client: Any, _clean_queue: None, _local_source: str
    ) -> None:
        """#545: the same list read, for `finished` and a failed task, whose integer varies with
        its reason. Pins the translation against what each DSM version sends."""
        from mcp_synology.modules.downloadstation.helpers import named_status
        from mcp_synology.modules.downloadstation.tasks import create_download

        client, _, _, _ = _unpack(nas_client)
        finished = _ids_in(
            await create_download(
                client, allow_local_addresses=True, uri=_local_source, destination="writable"
            )
        )[0]
        await _wait_for(client, finished, lambda t: t["status"] == "finished", timeout=120)
        failed = _ids_in(
            await create_download(
                client,
                allow_local_addresses=True,
                uri="http://127.0.0.1:5000/mcp-synology-missing.iso",
                destination="writable",
            )
        )[0]
        await _wait_for(client, failed, lambda t: t["status"] == "error", timeout=60)
        running = _ids_in(await create_download(client, uri=_magnet(620), destination="writable"))[
            0
        ]
        data = await client.request(
            "SYNO.DownloadStation.Task",
            "getinfo",
            version=1,
            params={"id": ",".join([running, finished, failed]), "additional": "detail"},
        )
        assert {t["id"]: named_status(t) for t in data["tasks"]}.get(finished) == "finished", data
        assert {t["id"]: named_status(t) for t in data["tasks"]}.get(failed) == "error", data

    async def test_status_filter_looks_past_the_first_page(
        self, nas_client: Any, _clean_queue: None
    ) -> None:
        """#140: the filter used to run over one page only, so a paused task
        past ``limit`` was missed."""
        from mcp_synology.modules.downloadstation.tasks import (
            create_download,
            list_downloads,
            pause_download,
        )

        client, _, _, _ = _unpack(nas_client)
        ids = [
            _ids_in(await create_download(client, uri=_magnet(i), destination="writable"))[0]
            for i in range(3)
        ]
        await pause_download(client, task_ids=[ids[-1]])

        paused = await list_downloads(client, status_filter="paused", limit=1)
        assert _ids_in(paused) == [ids[-1]], paused
        assert "1 task(s) total; showing 1–1." in paused

    async def test_file_station_style_destinations_work(
        self, nas_client: Any, _clean_queue: None
    ) -> None:
        """File Station shows ``/writable``; DS rejects that form unless we strip the slash.

        Raw DSM 7.2.2: create with "/writable" gives 403 "Destination doesn't
        exist", and edit with "/testshare" gives error 100.
        """
        from mcp_synology.modules.downloadstation.tasks import (
            create_download,
            edit_download,
            get_download_info,
        )

        client, _, _, _ = _unpack(nas_client)
        task_id = _ids_in(await create_download(client, uri=_FAKE_MAGNET, destination="/writable"))[
            0
        ]
        assert "writable" in await get_download_info(client, task_ids=[task_id])
        assert "ok" in await edit_download(client, task_ids=[task_id], destination="/testshare/")
        assert "testshare" in await get_download_info(client, task_ids=[task_id])
        # A folder that doesn't exist (a /volume1 real path, as get_file_info shows):
        # edit fails with a bare DSM 100, so the error must point at the destination.
        with pytest.raises(ToolError) as exc:
            await edit_download(client, task_ids=[task_id], destination="/volume1/testshare")
        error = _error(exc.value)
        assert "DSM error 100" in error["message"], error
        assert "share-relative" in error["suggestion"]

    async def test_missing_destination_folder_then_create_folder(
        self, nas_client: Any, _clean_queue: None
    ) -> None:
        """#296: Download Station doesn't create missing folders. A create into a new
        subfolder of a share the user can write gets 403, and the suggested fix works:
        create_folder in File Station's form, then the same create succeeds."""
        from mcp_synology.modules.downloadstation.tasks import create_download, get_download_info
        from mcp_synology.modules.filestation.operations.create import create_folder

        client, _, _, _ = _unpack(nas_client)
        folder = f"mcp296-{os.urandom(3).hex()}/season 1"
        with pytest.raises(ToolError) as exc:
            await create_download(client, uri=_FAKE_MAGNET, destination=f"writable/{folder}")
        error = _error(exc.value)
        # DSM's 403 "Destination doesn't exist" is not_found on the destination (#334).
        assert error["code"] == "not_found", error
        assert error["param"] == "destination", error
        assert "DSM error 403" in error["message"], error
        assert "create it first with File Station's create_folder" in error["suggestion"]
        try:
            await create_folder(client, paths=[f"/writable/{folder}"])
            task_id = _ids_in(
                await create_download(client, uri=_FAKE_MAGNET, destination=f"writable/{folder}")
            )[0]
            assert folder in await get_download_info(client, task_ids=[task_id])
        finally:
            await _remove_from_writable(client, folder.split("/")[0])

    async def test_error_task_shows_dsm_reason(self, nas_client: Any, _clean_queue: None) -> None:
        """DSM sets ``status_extra.error_detail`` on a failed task (``broken_link`` for a 404)."""
        from mcp_synology.modules.downloadstation.tasks import create_download, list_downloads

        client, _, _, _ = _unpack(nas_client)
        missing = "http://127.0.0.1:5000/mcp-synology-missing.iso"
        task_id = _ids_in(
            await create_download(
                client, allow_local_addresses=True, uri=missing, destination="writable"
            )
        )[0]
        await _wait_for(client, task_id, lambda t: t["status"] == "error", timeout=60)
        assert "error (broken_link)" in await list_downloads(client, status_filter="error")

    async def test_create_from_magnet_longer_than_get_url_limit(
        self, nas_client: Any, _clean_queue: None
    ) -> None:
        """#123 bug 14: a GET URL past ~8 KB gets HTTP 414; create uses POST."""
        from mcp_synology.modules.downloadstation.tasks import create_download

        client, _, _, _ = _unpack(nas_client)
        tracker = "&tr=http%3A%2F%2Ftracker{}.invalid%3A6969%2Fannounce"
        trackers = "".join(tracker.format(i) for i in range(250))
        long_magnet = "magnet:?xt=urn:btih:" + "c" * 40 + "&dn=long-magnet" + trackers
        assert len(long_magnet) > 10_000
        created = await create_download(client, uri=long_magnet, destination="writable")
        assert len(_ids_in(created)) == 1, created

    async def test_create_keeps_commas_inside_a_uri(
        self, nas_client: Any, _clean_queue: None
    ) -> None:
        """#397: a comma inside a URI no longer splits it, through DS2 and through v1
        (username/password sources), whose comma-separated string gets it as "\\,"."""
        from mcp_synology.modules.downloadstation.tasks import create_download

        client, _, _, _ = _unpack(nas_client)
        url = "http://127.0.0.1:5000/mcp-synology,comma.iso"
        magnet = _magnet(397) + ",%20The"
        created = await create_download(
            client, allow_local_addresses=True, uri=f"{url},{magnet}", destination="writable"
        )
        assert len(_ids_in(created)) == 2, created

        v1_url = "http://127.0.0.1:5000/mcp-synology,v1.iso"
        await create_download(
            client,
            allow_local_addresses=True,
            uri=v1_url,
            destination="writable",
            username="u",
            password="p",
        )

        data = await client.request(
            "SYNO.DownloadStation.Task", "list", version=1, params={"additional": "detail"}
        )
        uris = [t["additional"]["detail"]["uri"] for t in data["tasks"]]
        assert len(uris) == 3, uris
        assert url in uris and magnet in uris
        # DSM puts the credentials into the URI it shows (masked).
        assert [u for u in uris if u.endswith("/mcp-synology,v1.iso")], uris

    async def test_create_from_torrent_file(
        self, nas_client: Any, _clean_queue: None, tmp_path: Path
    ) -> None:
        """#123 bug 6: v1 file upload is broken on DSM 7.2.2; DS2 multipart works."""
        from mcp_synology.modules.downloadstation.tasks import create_download

        client, _, _, _ = _unpack(nas_client)
        torrent = _synthetic_torrent(tmp_path)
        created = await create_download(
            client, torrent_file_path=str(torrent), destination="writable"
        )
        ids = _ids_in(created)
        assert len(ids) == 1, created
        assert ids[0] in await _all_task_ids(client)

    async def test_http_title_passkey_is_masked(self, nas_client: Any, _clean_queue: None) -> None:
        # QA on #144: DSM titles an HTTP task with the URL's last segment, so a private
        # tracker's .../<passkey>.torrent link put the passkey in the title.
        from mcp_synology.modules.downloadstation.tasks import (
            create_download,
            get_download_info,
            list_downloads,
        )

        client, _, _, _ = _unpack(nas_client)
        passkey = "Zq7Lm2Xc9Vb4Nn8Kk1Jj6Hh3Gg5Ff0Dd"  # synthetic
        url = f"http://127.0.0.1:5000/download/123/{passkey}.torrent"
        task_id = _ids_in(
            await create_download(
                client, allow_local_addresses=True, uri=url, destination="writable"
            )
        )[0]

        raw = await _task(client, task_id)
        assert passkey in raw["title"], f"DSM no longer titles HTTP tasks from the URL: {raw}"
        info = await get_download_info(client, task_ids=[task_id])
        listed = await list_downloads(client)
        assert passkey not in info
        assert passkey not in listed
        assert "***.torrent" in info and "***.torrent" in listed

    async def test_sort_by_completed_and_completed_column(
        self, nas_client: Any, _local_source: str
    ) -> None:
        """#145: the finished task sorts ahead of a newer unfinished one, and the
        list shows its completion time."""
        from mcp_synology.modules.downloadstation.tasks import create_download, list_downloads

        client, _, _, _ = _unpack(nas_client)
        finished = _ids_in(
            await create_download(
                client, allow_local_addresses=True, uri=_local_source, destination="writable"
            )
        )[0]
        await _wait_for(client, finished, lambda t: t["status"] == "finished")
        pending = _ids_in(await create_download(client, uri=_magnet(7), destination="writable"))[0]

        assert _ids_in(await list_downloads(client)) == [finished, pending]  # queue order
        latest = await list_downloads(client, sort_by="completed", limit=1)
        assert _ids_in(latest) == [finished], latest
        assert "newest completed first" in latest
        row = next(line for line in latest.splitlines() if finished in line)
        assert re.search(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}", row), row  # Completed column
        assert "2 task(s) total; showing 1–1." in latest

    async def test_delete_keeps_finished_file(self, nas_client: Any, _local_source: str) -> None:
        """#123 bug 7: DSM never deletes a finished task's file."""
        from mcp_synology.modules.downloadstation.tasks import create_download, delete_download

        client, _, _, _ = _unpack(nas_client)
        created = await create_download(
            client, allow_local_addresses=True, uri=_local_source, destination="writable"
        )
        task_id = _ids_in(created)[0]
        task = await _wait_for(client, task_id, lambda t: t["status"] == "finished")

        await delete_download(client, task_ids=[task_id])
        names = await _writable_names(client)
        assert task["title"] in names, f"finished file should be kept; /writable has {names}"

    async def test_force_complete_on_finished_task_is_refused(
        self, nas_client: Any, _local_source: str
    ) -> None:
        """#130: DSM refuses force_complete on a finished task (per-task 405).

        The task stays listed, so the result must not count it as removed and
        must say to retry without force_complete, which does delete it.
        """
        from mcp_synology.modules.downloadstation.tasks import create_download, delete_download

        client, _, _, _ = _unpack(nas_client)
        created = await create_download(
            client, allow_local_addresses=True, uri=_local_source, destination="writable"
        )
        task_id = _ids_in(created)[0]
        await _wait_for(client, task_id, lambda t: t["status"] == "finished")

        refused = await delete_download(client, task_ids=[task_id], force_complete=True)
        assert "0 of 1 task(s) removed" in refused, refused
        assert "error 405" in refused, refused
        assert "retry them with force_complete=false" in refused, refused
        assert task_id in await _all_task_ids(client)

        retried = await delete_download(client, task_ids=[task_id])
        assert "1 of 1 task(s) removed" in retried, retried
        assert task_id not in await _all_task_ids(client)

    @pytest.mark.parametrize("force_complete", [False, True])
    async def test_delete_unfinished_task_keeps_partial_data_only_when_asked(
        self, nas_client: Any, _clean_queue: None, _slow_server: str, force_complete: bool
    ) -> None:
        """Deleting an unfinished HTTP task discards its partial data; with
        ``force_complete`` DSM moves the partial file into the destination.

        Which one DSM does depends on the source. From the NAS's own File Station URL
        (#128), DS 3.9 and 4.1 discarded it either way; from a sized download served
        inside the guest (#208), every DSM version this suite runs moves it with
        ``force_complete``. So the tool never claims either ("DSM may still discard
        partial data; check the destination"), and this pins what DSM does with this
        source, so a change shows up here.
        """
        from mcp_synology.modules.downloadstation.tasks import create_download, delete_download

        client, _, _, _ = _unpack(nas_client)
        name = _slow_server.rsplit("/", 1)[-1]
        await _remove_from_writable(client, name)  # a moved file from an earlier run
        try:
            created = await create_download(
                client, allow_local_addresses=True, uri=_slow_server, destination="writable"
            )
            task_id = _ids_in(created)[0]
            task = await _wait_for(client, task_id, lambda t: _downloaded(t) > 0)
            assert task["status"] != "finished", f"slow server didn't hold it partial: {task}"

            await delete_download(client, task_ids=[task_id], force_complete=force_complete)
            assert task_id not in await _all_task_ids(client)
            await asyncio.sleep(10)  # give DS time for any deferred move
            names = await _writable_names(client)
            if force_complete:
                assert task["title"] in names, f"partial file should be moved: {names}"
            else:
                assert task["title"] not in names, f"partial data should be discarded: {names}"
        finally:
            await _remove_from_writable(client, name)

    async def test_unknown_size_reads_unknown_until_dsm_knows_it(
        self, nas_client: Any, _clean_queue: None, _unsized_server: str
    ) -> None:
        """#345: a download whose server sends no size has size 0 in DSM while it runs.

        The tools show ``unknown`` and ``<n> downloaded (size unknown)`` then, not
        ``0 B``. DSM fills in the real size once the task completes (at
        ``finishing`` or ``finished``; QA's probe, all four versions).
        """
        from mcp_synology.modules.downloadstation.tasks import (
            create_download,
            get_download_info,
            list_downloads,
        )

        client, _, _, _ = _unpack(nas_client)
        name = _unsized_server.rsplit("/", 1)[1]
        await _remove_from_writable(client, name)
        try:
            created = await create_download(
                client, allow_local_addresses=True, uri=_unsized_server, destination="writable"
            )
            task_id = _ids_in(created)[0]
            task = await _wait_for(client, task_id, lambda t: _downloaded(t) > 0)
            assert task["status"] not in ("finishing", "finished"), task
            assert int(task["size"]) == 0, f"DSM knew the size: {task}"

            listed = await list_downloads(client)
            row = next(line for line in listed.splitlines() if task_id in line)
            assert re.search(r"\bunknown\s+\S+ \S+ downloaded \(size unknown\)", row), row
            info = await get_download_info(client, task_ids=[task_id])
            assert re.search(r"Size:\s+unknown", info), info
            assert re.search(r"\S+ \S+ downloaded \(size unknown\)", info), info

            task = await _wait_for(
                client, task_id, lambda t: t["status"] == "finished", timeout=180
            )
            assert int(task["size"]) == _UNSIZED_BYTES, task
            info = await get_download_info(client, task_ids=[task_id])
            assert re.search(r"Size:\s+2\.5 MiB", info), info
            assert "2.5 MiB / 2.5 MiB (100%)" in info, info
            assert "size unknown" not in info, info
        finally:
            await _remove_from_writable(client, name)


@pytest.mark.ds_config_writes  # last: a DS settings write can stall the next task (#208)
class TestVdsmDownloadStationSettings:
    async def test_set_download_config_round_trip(
        self, admin_client: Any, _ds_available: bool
    ) -> None:
        """#123 bug 4: config writes go through setserverconfig."""
        from mcp_synology.modules.downloadstation.config import set_download_config

        client, _, _, _ = _unpack(admin_client)
        before = await client.request("SYNO.DownloadStation.Info", "getconfig", version=1)
        try:
            await set_download_config(client, bt_max_download=123)
            after = await client.request("SYNO.DownloadStation.Info", "getconfig", version=1)
            assert after["bt_max_download"] == 123
        finally:
            await set_download_config(client, bt_max_download=int(before["bt_max_download"]))

    async def test_set_schedule_plan_and_rates_round_trip(
        self, admin_client: Any, _ds_available: bool
    ) -> None:
        """#123 bugs 2/3: the plan is read from and written to DS2."""
        from mcp_synology.modules.downloadstation.config import get_schedule, set_schedule

        client, _, _, _ = _unpack(admin_client)
        scheduler = "SYNO.DownloadStation2.Settings.Scheduler"
        before = await client.request(scheduler, "get", version=1)
        plan = "2" * 24 + "0" * 24 + "1" * 120  # Sun limited, Mon off, rest full
        try:
            await set_schedule(client, schedule_plan=plan, download_rate=256, upload_rate=0)
            stored = await client.request(scheduler, "get", version=1)
            assert stored["schedule"] == plan
            assert stored["download_rate"] == 256
            rendered = await get_schedule(client)
            sun = next(ln for ln in rendered.splitlines() if ln.startswith("Sun"))
            mon = next(ln for ln in rendered.splitlines() if ln.startswith("Mon"))
            assert sun.count("~") == 24 and mon.count(".") == 24
        finally:
            await set_schedule(
                client,
                schedule_plan=str(before["schedule"]),
                download_rate=int(before["download_rate"]),
                upload_rate=int(before["upload_rate"]),
            )


def _error(exc: ToolError) -> dict[str, Any]:
    return json.loads(str(exc))["error"]  # type: ignore[no-any-return]


class TestVdsmDownloadStationNonAdmin:
    """What the bake's non-admin test user sees (#124), pinned on DS 3.9 and 4.1.

    ``nas_client`` is that user; ``admin_client`` checks NAS-wide state; the
    re-auth spy asserts DSM's 105s never trigger a session re-auth.
    """

    async def test_get_download_config_is_the_users_own_view(
        self, nas_client: Any, nas_persona: Persona, _ds_available: bool
    ) -> None:
        from mcp_synology.modules.downloadstation.config import get_download_config

        assert nas_persona.is_admin is False
        client, _, _, _ = _unpack(nas_client)
        result = await get_download_config(client)
        assert "your user view" in result
        assert "writable" in result  # the bake set the test user's own default

    async def test_get_schedule_degrades_without_reauth(
        self, nas_client: Any, reauth_spy: ReauthSpy, _ds_available: bool
    ) -> None:
        """DS2 Scheduler.get answers 105: flags still shown, plan marked unavailable."""
        from mcp_synology.modules.downloadstation.config import get_schedule

        client, _, _, _ = _unpack(nas_client)
        result = await get_schedule(client)
        assert "Enabled" in result
        assert "weekly plan not available" in result
        assert "Limited download rate" not in result
        reauth_spy.assert_105_never_reauthed()

    @pytest.mark.ds_config_writes  # #208
    async def test_set_schedule_plan_is_refused_with_nothing_applied(
        self, nas_client: Any, admin_client: Any, reauth_spy: ReauthSpy, _ds_available: bool
    ) -> None:
        from mcp_synology.modules.downloadstation.config import set_schedule

        user, _, _, _ = _unpack(nas_client)
        admin, _, _, _ = _unpack(admin_client)
        scheduler = "SYNO.DownloadStation2.Settings.Scheduler"
        before = await admin.request(scheduler, "get", version=1)
        with pytest.raises(ToolError) as exc:
            await set_schedule(user, schedule_plan="0" * 168, download_rate=1)
        error = _error(exc.value)
        assert error["code"] == "permission_denied"
        assert "nothing was applied" in error["message"]
        assert await admin.request(scheduler, "get", version=1) == before
        reauth_spy.assert_105_never_reauthed()

    @pytest.mark.ds_config_writes  # #208
    async def test_schedule_enabled_flag_is_nas_wide(
        self, nas_client: Any, admin_client: Any, _ds_available: bool
    ) -> None:
        """v1 Schedule.setconfig works for the test user and flips the NAS-wide flag."""
        from mcp_synology.modules.downloadstation.config import set_schedule

        user, _, _, _ = _unpack(nas_client)
        admin, _, _, _ = _unpack(admin_client)
        flags = "SYNO.DownloadStation.Schedule"
        before = bool((await admin.request(flags, "getconfig", version=1))["enabled"])
        try:
            await set_schedule(user, enabled=not before)
            after = await admin.request(flags, "getconfig", version=1)
            assert bool(after["enabled"]) is (not before)
        finally:
            await set_schedule(admin, enabled=before)

    @pytest.mark.ds_config_writes  # #208
    async def test_set_download_config_rates_are_refused(
        self, nas_client: Any, admin_client: Any, reauth_spy: ReauthSpy, _ds_available: bool
    ) -> None:
        """#123 bug 12: DSM ignores a non-manager's rate writes, so nothing is sent."""
        from mcp_synology.modules.downloadstation.config import set_download_config

        user, _, _, _ = _unpack(nas_client)
        admin, _, _, _ = _unpack(admin_client)
        info = "SYNO.DownloadStation.Info"
        before = await admin.request(info, "getconfig", version=1)
        with pytest.raises(ToolError) as exc:
            await set_download_config(user, bt_max_download=321)
        error = _error(exc.value)
        assert error["code"] == "permission_denied"
        assert "bt_max_download" in error["message"]
        assert await admin.request(info, "getconfig", version=1) == before
        reauth_spy.assert_105_never_reauthed()

    @pytest.mark.ds_config_writes  # #208
    async def test_set_download_config_destination_is_per_user(
        self, nas_client: Any, admin_client: Any, _ds_available: bool
    ) -> None:
        """#124: DSM applies a non-manager's default_destination to that user only."""
        from mcp_synology.modules.downloadstation.config import set_download_config

        user, _, _, _ = _unpack(nas_client)
        admin, _, _, _ = _unpack(admin_client)
        info = "SYNO.DownloadStation.Info"
        try:
            result = await set_download_config(user, default_destination="testshare")
            assert "your own default destination" in result
            mine = await user.request(info, "getconfig", version=1)
            assert mine["default_destination"] == "testshare"
            nas_wide = await admin.request(info, "getconfig", version=1)
            assert nas_wide["default_destination"] == "writable"
        finally:
            await set_download_config(user, default_destination="writable")

    async def test_list_downloads_shows_only_own_tasks(
        self, nas_client: Any, admin_client: Any, _clean_queue: None
    ) -> None:
        from mcp_synology.modules.downloadstation.tasks import create_download, list_downloads

        user, _, _, _ = _unpack(nas_client)
        admin, _, _, _ = _unpack(admin_client)
        admin_task = _ids_in(await create_download(admin, uri=_FAKE_MAGNET))[0]
        try:
            assert admin_task not in await list_downloads(user)
            assert admin_task in await list_downloads(admin)
        finally:
            await admin.request(
                "SYNO.DownloadStation.Task",
                "delete",
                version=1,
                params={"id": admin_task, "force_complete": "false"},
            )

    async def test_list_downloads_total_counts_only_own_tasks(
        self, nas_client: Any, admin_client: Any, _clean_queue: None
    ) -> None:
        """#140: the total (from DS2 when present) must be scoped like v1's
        list: a non-manager's own tasks, not the whole queue."""
        from mcp_synology.modules.downloadstation.tasks import create_download, list_downloads

        user, _, _, _ = _unpack(nas_client)
        admin, _, _, _ = _unpack(admin_client)
        admin_tasks = [
            _ids_in(await create_download(admin, uri=_magnet(i), destination="writable"))[0]
            for i in range(2)
        ]
        try:
            mine = _ids_in(await create_download(user, uri=_magnet(9), destination="writable"))
            # DSM itself: DS2's total is scoped to the caller, like v1's list.
            ds2 = "SYNO.DownloadStation2.Task"
            page = {"offset": "0", "limit": "1"}
            assert (await user.request(ds2, "list", version=2, params=page))["total"] == 1
            everyone = len(await _all_task_ids(admin))
            assert everyone >= 3
            assert (await admin.request(ds2, "list", version=2, params=page))["total"] == everyone
            # limit=1 makes each page full, so the total comes from DS2.
            listed = await list_downloads(user, limit=1)
            assert _ids_in(listed) == mine
            assert "1 task(s) total; showing 1–1." in listed, listed
            assert f"{everyone} task(s) total; showing 1–1." in await list_downloads(admin, limit=1)
        finally:
            await admin.request(
                "SYNO.DownloadStation.Task",
                "delete",
                version=1,
                params={"id": ",".join(admin_tasks), "force_complete": "false"},
            )

    async def test_another_users_task_reads_as_not_found(
        self, nas_client: Any, admin_client: Any, _clean_queue: None
    ) -> None:
        """#136: DSM answers 544 (resume/edit/delete) and 101 (pause, no match)
        for another user's task, exactly as for a missing ID; the tools say
        "not found (no such task, or not yours)" instead of a bare code, and
        pause's 101 names every cause it covers."""
        from mcp_synology.modules.downloadstation.tasks import (
            create_download,
            delete_download,
            edit_download,
            pause_download,
            resume_download,
        )

        user, _, _, _ = _unpack(nas_client)
        admin, _, _, _ = _unpack(admin_client)
        magnet = "magnet:?xt=urn:btih:" + "e" * 40 + "&dn=admins-task"
        theirs = _ids_in(await create_download(admin, uri=magnet, destination="writable"))[0]
        try:
            for result in (
                await resume_download(user, task_ids=[theirs]),
                await edit_download(user, task_ids=[theirs], destination="writable"),
                await delete_download(user, task_ids=[theirs]),
            ):
                assert "not found (no such task, or not yours)" in result, result
            assert "nothing was deleted" in await delete_download(user, task_ids=[theirs])
            with pytest.raises(ToolError) as exc:
                await pause_download(user, task_ids=[theirs])
            error = _error(exc.value)
            assert error["code"] == "invalid_parameter"  # 101 also covers own tasks
            assert "belongs to another user" in error["message"]
            assert theirs in await _all_task_ids(admin)  # untouched
        finally:
            await admin.request(
                "SYNO.DownloadStation.Task",
                "delete",
                version=1,
                params={"id": theirs, "force_complete": "false"},
            )

    async def test_pause_own_finished_or_paused_task_names_every_cause(
        self, nas_client: Any, _local_source: str
    ) -> None:
        """QA on #146: pause's whole-call 101 also covers the caller's own finished or
        already-paused task, so the error can't claim the task is missing."""
        from mcp_synology.modules.downloadstation.tasks import create_download, pause_download

        client, _, _, _ = _unpack(nas_client)
        finished = _ids_in(
            await create_download(
                client, allow_local_addresses=True, uri=_local_source, destination="writable"
            )
        )
        await _wait_for(client, finished[0], lambda t: t["status"] == "finished")
        paused = _ids_in(await create_download(client, uri=_magnet(8), destination="writable"))
        await pause_download(client, task_ids=paused)
        await _wait_for(client, paused[0], lambda t: t["status"] == "paused", timeout=30)

        for ids in (finished, paused):
            with pytest.raises(ToolError) as exc:
                await pause_download(client, task_ids=ids)
            error = _error(exc.value)
            assert error["code"] == "invalid_parameter", error
            assert "finished, or already paused" in error["message"]
            assert "were found" not in error["message"]

    async def test_create_without_destination_uses_own_default(
        self, nas_client: Any, _local_source: str
    ) -> None:
        """#133: DS2 create answers 120 to any user who omits destination;
        create_download fills in the user's own default instead."""
        from mcp_synology.modules.downloadstation.tasks import create_download

        client, _, _, _ = _unpack(nas_client)
        created = await create_download(client, allow_local_addresses=True, uri=_local_source)
        task_id = _ids_in(created)[0]
        assert "won't start" not in created
        await _wait_for(client, task_id, lambda t: t["status"] == "finished")
        assert "ds-source.bin" in await _writable_names(client)


class TestVdsmDownloadStationUnconfiguredUser:
    """A DS-granted non-admin that never set a default destination (#124).

    DS queues such a user's tasks but never starts them, and with no default
    to fill in, create_download refuses a create that omits ``destination``.
    """

    async def test_create_without_destination_is_refused_and_creates_nothing(
        self, fresh_client: Any, _ds_available: bool
    ) -> None:
        from mcp_synology.modules.downloadstation.tasks import create_download

        client, _, _, _ = _unpack(fresh_client)
        with pytest.raises(ToolError) as exc:
            await create_download(client, uri=_FAKE_MAGNET)
        error = _error(exc.value)
        assert error["code"] == "invalid_parameter"
        assert "set_download_config" in error["suggestion"]
        assert await _all_task_ids(client) == []

    async def test_create_with_destination_says_it_wont_start(
        self, fresh_client: Any, _local_source: str
    ) -> None:
        """The NAS-served source finishes in about 2 s for a configured user, so
        still ``waiting`` after 10 s is unambiguous (a magnet could be slow anyway)."""
        from mcp_synology.modules.downloadstation.tasks import create_download

        client, _, _, _ = _unpack(fresh_client)
        created = await create_download(
            client, allow_local_addresses=True, uri=_local_source, destination="writable"
        )
        task_ids = _ids_in(created)
        try:
            assert "won't start" in created
            assert "set_download_config(default_destination=" in created
            await asyncio.sleep(10)
            assert (await _task(client, task_ids[0]))["status"] == "waiting"
        finally:
            await client.request(
                "SYNO.DownloadStation.Task",
                "delete",
                version=1,
                params={"id": ",".join(task_ids), "force_complete": "false"},
            )
