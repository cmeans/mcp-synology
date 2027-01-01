"""What happens on the NAS when a client goes away partway through a tool call, on virtual-dsm.

Each test starts the real ``mcp-synology serve`` as an MCP client does, begins one call, waits
until the work is under way (the server's debug log names each DSM request), and ends the
session: ``eof`` is the client closing the server's stdin, as on a normal quit; ``kill`` is
SIGKILL of the server, as when the computer loses power, so it can't send another request. Then
the NAS itself is read, over SSH or from a new session. README.md's "What happens if you close
the session" says the same to users: change both together.

Run with: uv run pytest -m vdsm -v tests/vdsm/test_vdsm_session_close.py --dsm-version 7.2.2
"""

from __future__ import annotations

import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
import yaml

from tests.vdsm.golden_image import load_golden_meta
from tests.vdsm.test_vdsm_task_handles import Nas

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from mcp_synology.core.config.models import AppConfig
    from tests.vdsm.container import VirtualDsmContainer

pytestmark = pytest.mark.vdsm

_HANDLE = re.compile(r"`((?:delete|copy):FileStation_\w+)`")
_DOCKER = "/usr/local/bin/docker"
_IMAGE = "ghcr.io/linuxcontainers/alpine"  # not Docker Hub, which limits downloads
_GONE_WITHIN = 30  # seconds for a closed session's server to stop its task and log out


class Session:
    """One ``mcp-synology serve`` and the client's end of its pipes."""

    def __init__(self, folder: Path, config: dict[str, Any]) -> None:
        folder.mkdir()
        (folder / "config.yaml").write_text(yaml.safe_dump(config))
        # Nothing of the developer's: no SYNOLOGY_* that could point at a real NAS, no keyring.
        env = {k: v for k, v in os.environ.items() if not k.startswith(("SYNOLOGY_", "DBUS_"))}
        env |= {
            "HOME": str(folder),
            "PYTHON_KEYRING_BACKEND": "keyring.backends.null.Keyring",
            "SYNOLOGY_LOG_LEVEL": "debug",
        }
        self.log = folder / "serve.log"
        serve = Path(sys.executable).with_name("mcp-synology")
        with self.log.open("w") as errlog:
            self.process = subprocess.Popen(
                [str(serve), "serve", "--config", str(folder / "config.yaml")],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=errlog,
                env=env,
                text=True,
            )
        self._lines: queue.Queue[str] = queue.Queue()
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()
        self._id = 0
        self._send(
            "initialize",
            protocolVersion="2025-06-18",
            capabilities={},
            clientInfo={"name": "vdsm-session-close", "version": "1"},
        )
        self._answer(60)
        self._write({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def _read(self) -> None:
        assert self.process.stdout is not None
        for line in self.process.stdout:
            self._lines.put(line)

    def _write(self, message: dict[str, Any]) -> None:
        assert self.process.stdin is not None
        self.process.stdin.write(json.dumps(message) + "\n")
        self.process.stdin.flush()

    def _send(self, method: str, **params: Any) -> None:
        self._id += 1
        self._write({"jsonrpc": "2.0", "id": self._id, "method": method, "params": params})

    def _answer(self, within: float) -> dict[str, Any]:
        deadline = time.monotonic() + within
        while True:
            line = self._lines.get(timeout=max(0.01, deadline - time.monotonic()))
            message: dict[str, Any] = json.loads(line)
            if message.get("id") == self._id:
                return message

    def start(self, tool: str, **arguments: Any) -> None:
        self._send("tools/call", name=tool, arguments=arguments)

    def reply(self, within: float = 120) -> str:
        result = self._answer(within)["result"]
        return "\n".join(block.get("text", "") for block in result["content"])

    def call(self, tool: str, **arguments: Any) -> str:
        self.start(tool, **arguments)
        return self.reply()

    def until_sent(self, request: str, within: float = 120) -> None:
        """Wait until the server has sent DSM this request (``API/method``), with no reply yet
        to the call that sent it."""
        deadline = time.monotonic() + within
        while f": {request} v" not in self.log.read_text():
            assert time.monotonic() < deadline, f"never sent {request}: {self._tail()}"
            assert self._lines.empty(), f"answered without {request}: {self._lines.get()}"
            time.sleep(0.02)

    def end(self, how: str) -> None:
        if how == "kill":
            self.process.kill()
        else:
            assert self.process.stdin is not None
            self.process.stdin.close()
        code = self.process.wait(_GONE_WITHIN)
        assert code == (-9 if how == "kill" else 0), self._tail()
        self._reader.join(10)  # what it wrote last is in, too
        left = [json.loads(line) for line in self._lines.queue]
        # On a close, the SDK answers the call it cancels with an error of its own.
        early = [m for m in left if m.get("error", {}).get("message") != "Connection closed"]
        assert not early, f"the call was answered first: {early}"

    def _tail(self) -> str:
        return self.log.read_text()[-2000:]


@pytest.fixture
def nas(vdsm_container: VirtualDsmContainer, dsm_version: str) -> Iterator[Nas]:
    helper = Nas(vdsm_container, str(load_golden_meta(dsm_version).get("admin_password", "")))
    try:
        yield helper
    finally:
        helper.cleanup()


@pytest.fixture
def session(
    vdsm_config: tuple[AppConfig, dict[str, str]], dsm_version: str, tmp_path: Path
) -> Iterator[Callable[[], Session]]:
    """Starts a session as the administrator, with the modules these tests use."""
    connection = vdsm_config[0].connection
    assert connection is not None
    meta = load_golden_meta(dsm_version)
    local = tmp_path / "local"
    local.mkdir()
    config = {
        "schema_version": 1,
        "instance_id": "vdsm-session-close",
        "connection": {"host": connection.host, "port": connection.port, "https": False},
        "auth": {
            "username": meta.get("admin_user", "admin"),
            "password": meta.get("admin_password", ""),
        },
        "check_for_updates": False,
        "modules": {
            "filestation": {
                "enabled": True,
                "permission": "write",
                "settings": {"allowed_local_paths": [str(local)], "copy_move_timeout": 10},
            },
            "packages": {"enabled": True, "permission": "write"},
            "containers": {
                "enabled": True,
                "permission": "write",
                "settings": {"allow_create": True},
            },
        },
    }
    opened: list[Session] = []

    def start() -> Session:
        opened.append(Session(tmp_path / f"session{len(opened)}", config))
        return opened[-1]

    try:
        yield start
    finally:
        for one in opened:
            if one.process.poll() is None:
                one.process.kill()
                one.process.wait()


def _until(check: Callable[[], bool], what: str, within: float = 120) -> None:
    deadline = time.monotonic() + within
    while not check():
        assert time.monotonic() < deadline, f"not within {within:g} s: {what}"
        time.sleep(1)


def _settled(nas: Nas, folder: str) -> int:
    """How many files are there once that no longer changes: DSM's stop can take a moment."""
    counts = [-1, nas.count(folder)]

    def same() -> bool:
        counts.append(nas.count(folder))
        return counts[-1] == counts[-2]

    _until(same, f"an end to the changes in {folder}", 30)
    return counts[-1]


@pytest.mark.parametrize("how", ["eof", "kill"])
def test_a_delete_of_two_folders(how: str, session: Callable[[], Session], nas: Nas) -> None:
    """A close stops the folder being deleted where it is; after a kill the NAS finishes that
    one. The next one isn't started either way."""
    first, second = nas.tree("/writable/close-1", 300), nas.tree("/writable/close-2", 2, 5)
    one = session()
    one.start("delete_files", paths=[first, second], recursive=True)
    one.until_sent("SYNO.FileStation.Delete/status")
    one.end(how)
    if how == "eof":
        left = _settled(nas, first)
        assert 0 < left <= 150_000
        time.sleep(3)
        assert nas.count(first) == left
    else:
        _until(lambda: not nas.exists(first), "the delete's end")
    assert nas.count(second) == 10
    two = session()
    _until(
        lambda: "No File Station delete, copy or move tasks" in two.call("file_task"),
        "an empty list of tasks",
        30,
    )


def test_a_copy_closed_before_its_reply(session: Callable[[], Session], nas: Nas) -> None:
    """Stopped: part of the copy stays, and the source is whole."""
    source, dest = nas.tree("/writable/close-src", 100), nas.folder("/writable/close-dst")
    one = session()
    one.start("copy_files", paths=[source], dest_folder=dest)
    one.until_sent("SYNO.FileStation.CopyMove/status")
    _until(lambda: nas.count(dest) > 0, "the first file copied", 20)
    one.end("eof")
    copied = _settled(nas, dest)
    assert 0 < copied < 50_000
    time.sleep(3)
    assert nas.count(dest) == copied
    assert nas.count(source) == 50_000


@pytest.mark.parametrize("tool", ["move_files", "restore_from_recycle_bin"])
def test_a_move_closed_before_its_reply(
    tool: str, session: Callable[[], Session], nas: Nas
) -> None:
    """To another shared folder, where a move copies: stopped with the files split between the
    two, and none lost. Within one shared folder it's a rename, done at once."""
    bin_ = "/#recycle" if tool == "restore_from_recycle_bin" else ""
    source = nas.tree(f"/writable{bin_}/close-src", 100)
    dest = nas.folder("/testshare/close-dst")
    one = session()
    share = {"share": "writable"} if bin_ else {}
    one.start(tool, paths=[source], dest_folder=dest, **share)
    one.until_sent("SYNO.FileStation.CopyMove/status")
    _until(lambda: nas.count(dest) > 0, "the first file moved", 20)
    one.end("eof")
    moved, left = _settled(nas, dest), nas.count(source)
    assert left > 0 and moved > 0
    assert 50_000 <= left + moved <= 50_001  # the file it was on can be in both
    time.sleep(3)
    assert (nas.count(source), nas.count(dest)) == (left, moved)


@pytest.mark.parametrize("how", ["eof after the hand-off", "kill"])
def test_a_copy_that_goes_on(how: str, session: Callable[[], Session], nas: Nas) -> None:
    """A handed-off copy, or one whose server was killed, runs on, and a new session finds it."""
    # Enough files for a fast disk to be still at it when the new session looks.
    source, dest = nas.tree("/writable/close-src", 300), nas.folder("/writable/close-dst")
    one = session()
    one.start("copy_files", paths=[source], dest_folder=dest)
    if how == "kill":
        one.until_sent("SYNO.FileStation.CopyMove/status")
    else:
        assert _HANDLE.search(one.reply())
    one.end(how.split()[0])
    copied = nas.count(dest)
    two = session()
    listed = two.call("file_task")
    handle = _HANDLE.search(listed)
    assert handle and source in listed, listed
    try:
        _until(lambda: nas.count(dest) > copied, "another copied file")
    finally:
        two.call("file_task", handle=handle[1], action="stop")
        two.end("eof")


@pytest.mark.parametrize("how", ["eof", "kill"])
def test_a_download_to_this_computer(
    how: str, session: Callable[[], Session], nas: Nas, tmp_path: Path
) -> None:
    """Nothing under the file's own name; a kill leaves the unfinished temporary file."""
    folder = nas.folder("/writable/close-down")
    nas.run(f"truncate -s 3G /volume1{folder}/big.bin && chmod 666 /volume1{folder}/big.bin")
    local = tmp_path / "local"
    one = session()
    one.start("download_file", path=f"{folder}/big.bin", dest_folder=str(local))
    _until(lambda: any(f.stat().st_size for f in local.iterdir()), "the download's first bytes")
    one.end(how)
    left = [f.name for f in local.iterdir()]
    if how == "eof":
        assert left == []
    else:
        assert len(left) == 1 and re.fullmatch(r"\.mcp-synology-[0-9a-f]+\.part", left[0]), left


@pytest.mark.parametrize("how", ["eof", "kill"])
def test_an_upload(how: str, session: Callable[[], Session], nas: Nas, tmp_path: Path) -> None:
    """Nothing of it in the folder, and the file it would have replaced is as it was."""
    folder = nas.folder("/writable/close-up")
    nas.run(f"echo old > /volume1{folder}/big.bin && chmod 666 /volume1{folder}/big.bin")
    big = tmp_path / "local" / "big.bin"
    with big.open("wb") as file:
        file.truncate(3 * 2**30)
    one = session()
    one.start("upload_file", local_path=str(big), dest_folder=folder, overwrite=True)
    one.until_sent("SYNO.FileStation.Upload/upload")
    time.sleep(0.5)
    one.end(how)
    for _ in range(2):
        found = nas.run(f"cd /volume1{folder} && echo && ls && cat big.bin").split()
        assert found == ["big.bin", "old"]
        time.sleep(3)


@pytest.mark.parametrize("how", ["eof", "kill"])
def test_a_package_install(how: str, session: Callable[[], Session]) -> None:
    """It goes on in DSM. Text Editor: see test_vdsm_packages.py."""
    one = session()
    one.start("install_package", package="TextEditor")
    one.until_sent("SYNO.Core.Package.Installation/install")
    time.sleep(0.5)
    one.end(how)
    two = session()
    try:
        _until(
            lambda: (
                re.search(r"State: +running", two.call("get_package", package="TextEditor"))
                is not None
            ),
            "Text Editor installed",
        )
    finally:
        two.call("uninstall_package", package="TextEditor")


@pytest.mark.usefixtures("containers_ready")
@pytest.mark.parametrize("how", ["eof", "kill"])
def test_an_image_download(how: str, session: Callable[[], Session], nas: Nas) -> None:
    """It goes on in DSM."""
    one = session()
    one.start("pull_container_image", image=_IMAGE)
    one.until_sent("SYNO.Docker.Image/pull_start")
    time.sleep(0.5)
    one.end(how)
    two = session()
    try:
        _until(lambda: _IMAGE in two.call("list_container_images"), "the image's download")
    finally:
        nas.run(f"{_DOCKER} rmi {_IMAGE}:latest")


@pytest.mark.usefixtures("containers_ready")
@pytest.mark.parametrize("how", ["eof", "kill"])
def test_a_new_container(how: str, session: Callable[[], Session], nas: Nas) -> None:
    """It's there, started or not: nothing takes a container back."""
    name = f"close-{how}"  # its own: DSM remembers one that docker itself deletes
    one = session()
    one.start("create_container", image="busybox:1.37.0", name=name, command=["sleep", "99"])
    one.until_sent("SYNO.Docker.Container/create")
    time.sleep(0.2)
    one.end(how)
    two = session()
    try:
        _until(lambda: name in two.call("list_containers"), "the container", 30)
    finally:
        nas.run(f"{_DOCKER} rm -f {name}")
