"""A transfer's work on this machine's disk runs in a worker thread (#910, N5), so a slow disk or
network folder doesn't hold the event loop, which every tool call shares."""

from __future__ import annotations

import os
import shutil
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any

import anyio
import anyio.lowlevel
import anyio.to_thread
import httpx
import pytest
import respx

import mcp_synology
from mcp_synology.core.client import disk, downloads, uploads
from mcp_synology.core.client.disk import off_the_loop
from mcp_synology.core.errors import SynologyError
from tests.conftest import BASE_URL, make_api_cache, make_client

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable

URL = f"{BASE_URL}/webapi/entry.cgi"
OCTETS = {"content-type": "application/octet-stream"}


class _Threads:
    """Which steps ran on the event loop's thread, and which off it."""

    def __init__(self) -> None:
        self.loop = threading.get_ident()
        self.on: set[str] = set()
        self.off: set[str] = set()

    def noting(self, step: str, call: Callable[..., Any]) -> Callable[..., Any]:
        def noted(*args: Any, **kwargs: Any) -> Any:
            (self.on if threading.get_ident() == self.loop else self.off).add(step)
            return call(*args, **kwargs)

        return noted


class _File:
    """An open file whose reads and writes are noted."""

    def __init__(self, threads: _Threads, fh: Any) -> None:
        self._fh = fh
        self.read = threads.noting("read", fh.read)
        self.write = threads.noting("write", fh.write)
        self.flush = threads.noting("flush", fh.flush)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._fh, name)

    def __enter__(self) -> _File:
        return self

    def __exit__(self, *_exc: object) -> None:
        self._fh.close()


def _note_open(monkeypatch: pytest.MonkeyPatch, module: Any, threads: _Threads) -> None:
    def opening(*args: Any) -> _File:
        return _File(threads, open(*args))  # noqa: SIM115 - the code under test closes it

    monkeypatch.setattr(module, "open", threads.noting("open", opening), raising=False)


@pytest.mark.parametrize("overwrite", [True, False])
@respx.mock
async def test_a_download(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, overwrite: bool) -> None:
    threads = _Threads()
    _note_open(monkeypatch, downloads, threads)
    monkeypatch.setattr(os, "fsync", threads.noting("fsync", os.fsync))
    monkeypatch.setattr(shutil, "disk_usage", threads.noting("free space", shutil.disk_usage))
    publish = threads.noting("publish", downloads._publish_download)
    monkeypatch.setattr(downloads, "_publish_download", publish)
    respx.get(URL).respond(content=b"x" * 200_000, headers=OCTETS)
    dest = tmp_path / "a.bin"
    async with make_client(make_api_cache()) as client:
        written = await client.download_binary(
            "SYNO.FileStation.Download", "download", 2, {}, dest, overwrite=overwrite
        )
    assert written == 200_000
    assert dest.read_bytes() == b"x" * 200_000
    assert threads.on == set()
    assert threads.off == {"free space", "open", "write", "flush", "fsync", "publish"}


@pytest.mark.parametrize("answer", ["DSM's error", "a dropped connection"])
@respx.mock
async def test_a_failed_downloads_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, answer: str
) -> None:
    threads = _Threads()
    monkeypatch.setattr(type(tmp_path), "unlink", threads.noting("remove", type(tmp_path).unlink))
    noted = threads.noting("read", type(tmp_path).read_bytes)
    monkeypatch.setattr(type(tmp_path), "read_bytes", noted)

    async def dropped() -> AsyncIterator[bytes]:
        yield b"x"
        raise httpx.ReadError("")

    if answer == "DSM's error":
        error = {"success": False, "error": {"code": 400}}
        # A type DSM doesn't send JSON as, so the body is saved, read back and removed.
        respx.get(URL).respond(json=error, headers={"content-type": "application/x-odd"})
    else:
        respx.get(URL).respond(content=dropped(), headers=OCTETS)
    async with make_client(make_api_cache()) as client:
        with pytest.raises((SynologyError, httpx.ReadError)):
            await client.download_binary(
                "SYNO.FileStation.Download", "download", 2, {}, tmp_path / "a"
            )
    assert list(tmp_path.iterdir()) == []
    assert threads.on == set()
    assert threads.off == ({"read", "remove"} if answer == "DSM's error" else {"remove"})


@respx.mock
async def test_download_files_own_free_space_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mcp_synology.modules.filestation import transfer
    from mcp_synology.modules.filestation.paths import ResolvedPath

    threads = _Threads()
    monkeypatch.setattr(shutil, "disk_usage", threads.noting("free space", shutil.disk_usage))

    async def fetched(*_args: Any, **_kwargs: Any) -> int:
        return 5

    monkeypatch.setattr(transfer, "fetch_file", fetched)  # only the tool's check is left
    info = {"path": "/video/a", "name": "a", "isdir": False, "additional": {"size": 5}}
    respx.get(URL).respond(json={"success": True, "data": {"files": [info]}})
    async with make_client(make_api_cache()) as client:
        await transfer.download_file(
            client, path=ResolvedPath("/video/a"), dest_folder=str(tmp_path)
        )
    assert (threads.on, threads.off) == (set(), {"free space"})


async def test_stuck_transfers_leave_the_servers_threads_free() -> None:
    """The MCP SDK reads calls and writes replies through anyio's default threads."""
    free = threading.Event()
    async with anyio.create_task_group() as group:
        try:
            for _ in range(60):
                group.start_soon(off_the_loop, free.wait, 30)
            for _ in range(10):  # each has asked for its thread
                await anyio.sleep(0)
            assert disk._TRANSFER_THREADS.statistics().tasks_waiting == 40
            assert anyio.to_thread.current_default_thread_limiter().borrowed_tokens == 0
        finally:
            free.set()


def test_only_disk_py_hands_work_to_anyios_threads() -> None:
    """Anywhere else, it would run on the default ones, which the server's own I/O needs. The
    keyring's work (#973) has a limiter of its own in core/keyring_threads.py."""
    src = Path(mcp_synology.__file__).parent
    users = {
        file.relative_to(src).as_posix()
        for file in src.rglob("*.py")
        if "anyio.to_thread" in file.read_text(encoding="utf-8")
    }
    assert users == {"core/client/disk.py", "core/keyring_threads.py"}
    keyring = (src / "core/keyring_threads.py").read_text(encoding="utf-8")
    assert keyring.count("anyio.to_thread.run_sync(") == 1
    assert "limiter=_KEYRING_THREADS" in keyring


@respx.mock
async def test_a_canceled_uploads_read_ends_before_its_file_closes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    started, finish = threading.Event(), threading.Event()
    steps: list[str] = []

    class Slow:
        def __init__(self, fh: Any) -> None:
            self._fh = fh

        def __getattr__(self, name: str) -> Any:
            return getattr(self._fh, name)

        def read(self, size: int = -1) -> Any:
            started.set()
            assert finish.wait(30)
            data = self._fh.read(size)
            steps.append("read")
            return data

        def close(self) -> None:
            steps.append("closed")
            self._fh.close()

    def opening(*args: Any) -> Slow:
        return Slow(open(*args))  # noqa: SIM115 - the code under test closes it

    monkeypatch.setattr(uploads, "open", opening, raising=False)
    respx.post(URL).respond(json={"success": True, "data": {}})
    local = tmp_path / "a"
    local.write_bytes(b"x")
    async with make_client(make_api_cache()) as client, anyio.create_task_group() as group:

        async def upload() -> None:
            await client.upload_multipart(
                "SYNO.FileStation.Upload", "upload", 2, {}, file_path=local, filename="a"
            )

        group.start_soon(upload)
        while not started.is_set():
            await anyio.sleep(0)
        group.cancel_scope.cancel()
        await anyio.lowlevel.cancel_shielded_checkpoint()
        assert steps == []
        finish.set()
    assert steps == ["read", "closed"]


@pytest.mark.parametrize("creates", [True, False])
@respx.mock
async def test_an_upload(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, creates: bool) -> None:
    threads = _Threads()
    _note_open(monkeypatch, uploads, threads)
    route = respx.post(URL).respond(json={"success": True, "data": {}})
    local = tmp_path / "a.bin"
    local.write_bytes(b"x" * 200_000)
    async with make_client(make_api_cache()) as client:
        await client.upload_multipart(
            "SYNO.FileStation.Upload",
            "upload",
            2,
            {"path": "/video"},
            file_path=local,
            filename="a.bin",
            creates=creates,
        )
    request = route.calls.last.request
    assert b"x" * 200_000 in request.content
    # DSM needs the length: a body sent in chunks of no stated length isn't what it was sent.
    assert request.headers["content-length"] == str(len(request.content))
    assert "transfer-encoding" not in request.headers
    assert threads.on == set()
    assert threads.off == {"open", "read"}


@respx.mock
async def test_the_loop_runs_while_a_flush_waits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The flush under way can only end once the loop has run something else."""
    ran = threading.Event()
    flush = downloads._flush_to_disk

    def waiting(fh: Any) -> None:
        assert ran.wait(30), "the event loop was held"
        flush(fh)

    monkeypatch.setattr(downloads, "_flush_to_disk", waiting)
    respx.get(URL).respond(content=b"x", headers=OCTETS)
    async with make_client(make_api_cache()) as client, anyio.create_task_group() as group:
        group.start_soon(
            client.download_binary, "SYNO.FileStation.Download", "download", 2, {}, tmp_path / "a"
        )
        while not any(tmp_path.iterdir()):
            await anyio.sleep(0)
        ran.set()
    assert (tmp_path / "a").read_bytes() == b"x"


@pytest.mark.parametrize("step", ["_create_file", "_flush_to_disk"])
@respx.mock
async def test_a_cancellation_waits_for_the_step_under_way_and_leaves_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    started, finish = threading.Event(), threading.Event()
    real = getattr(downloads, step)

    def slow(arg: Any) -> Any:
        started.set()
        assert finish.wait(30)
        return real(arg)

    monkeypatch.setattr(downloads, step, slow)
    respx.get(URL).respond(content=b"x", headers=OCTETS)
    dest = tmp_path / "a"
    async with make_client(make_api_cache()) as client, anyio.create_task_group() as group:
        group.start_soon(
            client.download_binary, "SYNO.FileStation.Download", "download", 2, {}, dest
        )
        while not started.is_set():
            await anyio.sleep(0)
        group.cancel_scope.cancel()
        finish.set()
    assert list(tmp_path.iterdir()) == []


@respx.mock
async def test_an_uploads_file_is_closed_when_the_upload_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened: list[Any] = []

    def opening(*args: Any) -> Any:
        opened.append(open(*args))  # noqa: SIM115 - the code under test closes it
        return opened[-1]

    monkeypatch.setattr(uploads, "open", opening, raising=False)
    respx.post(URL).mock(side_effect=httpx.WriteTimeout(""))
    local = tmp_path / "a"
    local.write_bytes(b"x")
    async with make_client(make_api_cache()) as client:
        with pytest.raises(httpx.WriteTimeout):
            await client.upload_multipart(
                "SYNO.FileStation.Upload", "upload", 2, {}, file_path=local, filename="a"
            )
    assert [fh.closed for fh in opened] == [True]
