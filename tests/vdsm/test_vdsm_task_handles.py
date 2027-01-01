"""Task handoff, follow-up, stop and list on virtual-dsm (#245).

A delete, copy, move or restore that outlives its wait is handed off: it keeps
running on the NAS and the reply carries a handle. ``file_task`` lists this
user's running tasks, follows one up (from any session of the same user) and
stops it. A new server process seeds its records from the running tasks at its
first connection (``discover_running_tasks``).

The delete trees are 300,000 empty files (600 dirs x 500), built over SSH in
about 19 s; on CI's vdsm they delete in about 20 s. Copy, move and restore are
slower per file (300,000 files took 90-105 s to copy and 50-70 s to move or
restore, depending on the DSM version, #132), so their trees are a quarter of
that, 75,000 files.
Either way a 2 s wait always hands off, with time left for the follow-ups. Run on
every DSM version CI runs (``--dsm-version``; see this folder's CLAUDE.md).

Run with: uv run pytest -m vdsm -v tests/vdsm/test_vdsm_task_handles.py
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
import time
from typing import TYPE_CHECKING, Any

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from mcp_synology.core.auth import AuthManager
from mcp_synology.core.client import DsmClient
from mcp_synology.core.dsm_values import dsm_str
from mcp_synology.core.errors import SynologyError
from mcp_synology.modules.filestation.operations.copy_move import copy_files, move_files
from mcp_synology.modules.filestation.operations.delete import delete_files
from mcp_synology.modules.filestation.operations.rename import rename
from mcp_synology.modules.filestation.operations.restore import restore_from_recycle_bin
from mcp_synology.modules.filestation.tasks.file_task import file_task
from mcp_synology.modules.filestation.tasks.progress import taskid_started
from mcp_synology.modules.filestation.tasks.records import TaskRecords
from mcp_synology.modules.filestation.tasks.running import _list_running, discover_running_tasks
from tests.vdsm.conftest import _ssh
from tests.vdsm.golden_image import load_golden_meta
from tests.vdsm.transport import rewrite_client

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable

    from mcp_synology.core.config.models import AppConfig
    from tests.personas import ReauthSpy
    from tests.vdsm.container import VirtualDsmContainer

pytestmark = pytest.mark.vdsm

DIRS, PER_DIR = 600, 500
TREE_FILES = DIRS * PER_DIR
COPY_DIRS = DIRS // 4  # copy, move and restore trees (#132: the slowest tests)
COPY_FILES = COPY_DIRS * PER_DIR
WAIT = 2  # seconds before a handoff; every tree here takes far longer
FINISH_WITHIN = 300  # seconds a handed-off task gets to finish
_HANDLE = re.compile(r"Handle: `((?:delete|copy|move|restore):FileStation_\w+)`")
_NO_RUNNING = "DSM has no task with this handle:"
_NOT_RUNNING = "it may have finished, failed, been stopped or still be running"
_NOT_STOPPED = "That task had already finished, so nothing was stopped."


def _assert_started_near(handle: str, before: float) -> None:
    """The handle's task ID carries the start time (``taskid_started``), give or take
    the VM's clock."""
    started = taskid_started(handle.partition(":")[2])
    assert started is not None, handle
    assert abs(started - before) < 300, (handle, started, before)


def _handle(reply: str) -> str:
    match = _HANDLE.search(reply)
    assert match, f"no handle in reply:\n{reply}"
    return match.group(1)


class Nas:
    """SSH access to the guest's volume, as the golden image's admin."""

    def __init__(self, container: VirtualDsmContainer, password: str) -> None:
        self.container = container
        self.password = password
        self.created: list[str] = []

    def run(self, cmd: str, *, timeout: int = 60, sudo: bool = True) -> str:
        rc, out = _ssh(self.container, self.password, f"sh -c '{cmd}'", timeout, sudo=sudo)
        assert rc == 0, f"ssh {cmd!r} failed (rc={rc}): {out[-500:]}"
        return out

    def tree(self, share_path: str, dirs: int = DIRS, per_dir: int = PER_DIR) -> str:
        """Build ``dirs`` x ``per_dir`` empty files at ``share_path`` (e.g. /writable/x).

        ``sync`` flushes them first: on DSM 7.1 a Delete ``stop`` right after the tree was
        built sometimes took over 60 s to answer, while the same stop answered in 1 s on
        a settled tree.
        """
        vol = f"/volume1{share_path}"
        share, in_bin, _ = share_path.partition("/#recycle/")
        if in_bin and not self.exists(f"{share}/#recycle"):  # else later tests find the bin on
            self.created.append(f"/volume1{share}/#recycle")
        self.created.append(vol)
        self.run(
            f"mkdir -p {vol} && cd {vol} && for d in \\$(seq 1 {dirs}); do mkdir d\\$d; "
            f"(cd d\\$d && seq 1 {per_dir} | xargs touch); done; chmod -R 777 {vol} && sync",
            timeout=600,
        )
        return share_path

    def folder(self, share_path: str) -> str:
        vol = f"/volume1{share_path}"
        self.created.append(vol)
        self.run(f"mkdir -p {vol} && chmod 777 {vol}")
        return share_path

    def count(self, share_path: str) -> int:
        out = self.run(
            f"find /volume1{share_path} -type f 2>/dev/null | wc -l", timeout=180, sudo=False
        )
        return int(out.splitlines()[-1].strip())

    def exists(self, share_path: str) -> bool:
        out = self.run(
            f"test -e /volume1{share_path} && echo yes || echo no", sudo=False
        ).splitlines()
        return out[-1].strip() == "yes"

    def cleanup(self) -> None:
        if self.created:
            rc, out = _ssh(self.container, self.password, f"rm -rf {' '.join(self.created)}", 600)
            assert rc == 0, f"cleanup rm -rf {self.created} failed (rc={rc}): {out[-500:]}"


@pytest.fixture
def nas(vdsm_container: VirtualDsmContainer, dsm_version: str) -> Any:
    meta = load_golden_meta(dsm_version)
    helper = Nas(vdsm_container, str(meta.get("admin_password", "")))
    try:
        yield helper
    finally:
        helper.cleanup()


@pytest.fixture
def admin_session(
    vdsm_config: tuple[AppConfig, dict[str, str]], dsm_version: str, dsm_transport: str
) -> Callable[[], contextlib.AbstractAsyncContextManager[DsmClient]]:
    """Open another, separately logged-in admin session (a second client of one user)."""
    config, _ = vdsm_config
    meta = load_golden_meta(dsm_version)
    admin = config.model_copy(
        update={
            "instance_id": f"vdsm-admin2-{dsm_version.replace('.', '-')}",
            "auth": config.auth.model_copy(
                update={
                    "username": meta.get("admin_user", "admin"),
                    "password": meta.get("admin_password", ""),
                }
            ),
        }
    )

    @contextlib.asynccontextmanager
    async def session() -> AsyncIterator[DsmClient]:
        conn = admin.connection
        assert conn is not None
        client = DsmClient(base_url=f"http://{conn.host}:{conn.port}", verify_ssl=False, timeout=30)
        async with client:
            if dsm_transport != "get":  # as the conftest's sessions (#263)
                rewrite_client(client, dsm_transport)
            await client.query_api_info()
            auth = AuthManager(admin, client)
            await auth.login()
            try:
                yield client
            finally:
                await auth.logout()

    return session


@contextlib.asynccontextmanager
async def _stopped_at_exit(client: DsmClient, records: TaskRecords) -> AsyncIterator[list[str]]:
    """Stop every handle appended to the yielded list when the test ends (no orphans)."""
    handles: list[str] = []
    try:
        yield handles
    finally:
        for handle in handles:
            try:
                reply = await file_task(client, records=records, handle=handle, action="stop")
            except Exception as e:
                reply = f"{type(e).__name__}: {e}"
            print(f"cleanup stop {handle}: {reply}")
        # Fail here, not in a later test, if a task outlives its test (90 s: a late stop).
        deadline = time.monotonic() + 90
        while handles:
            listing = await file_task(client, records=records)
            if not any(f"`{h}`" in listing for h in handles):
                break
            assert time.monotonic() < deadline, f"still running after stop:\n{listing}"
            await asyncio.sleep(2)


async def _until_finished(
    check: Callable[[], Awaitable[str]], *, still: str, within: float = FINISH_WITHIN
) -> tuple[str, list[str]]:
    """Call ``check`` every 2 s until its reply no longer starts with ``still``."""
    deadline = time.monotonic() + within
    seen: list[str] = []
    reply = await check()
    while reply.startswith(still):
        seen.append(reply)
        assert time.monotonic() < deadline, f"not finished after {within}s:\n{reply}"
        await asyncio.sleep(2)
        reply = await check()
    return reply, seen


async def _stop(client: DsmClient, records: TaskRecords, handle: str, expected: str) -> None:
    """Stop a running task: "Stopped ...", or a reply for DSM 7.1's late answer.

    DSM 7.1 sometimes answers a Delete ``stop`` only after about 60 s, although the
    delete halts at once (the file count froze at the stop; seen in 4 of 7 full 7.1
    runs, never on 7.2.2). file_task waits ``STOP_WAIT`` (15 s) for the answer, then the
    task's status decides (#630): "Stopped …" when the task is gone, or "A stop was sent …
    hasn't confirmed it yet" while it still shows as running, never a claim it stopped.
    """
    stopped = await file_task(client, records=records, handle=handle, action="stop")
    if "hasn't confirmed it yet" in stopped or "the task ended meanwhile" in stopped:
        assert "isn't known" not in stopped, stopped
        print(f"stop of {handle} answered late (DSM 7.1 stall): {stopped}")
        return
    assert stopped.startswith(expected), stopped


async def _gone(client: DsmClient, records: TaskRecords, handle: str) -> str:
    """Status until DSM no longer has the task (up to 90 s, for a late-answered stop)."""
    deadline = time.monotonic() + 90
    reply = await file_task(client, records=records, handle=handle)
    while not (reply.startswith(_NO_RUNNING) or _NOT_RUNNING in reply):
        assert time.monotonic() < deadline, reply
        await asyncio.sleep(2)
        reply = await file_task(client, records=records, handle=handle)
    return reply


def _admin(admin_client: Any) -> DsmClient:
    client: DsmClient = admin_client[0]
    return client


# --- Delete ---------------------------------------------------------------


async def test_delete_handoff_then_status_until_finished(
    admin_client: Any, admin_session: Any, nas: Nas
) -> None:
    client = _admin(admin_client)
    path = nas.tree("/writable/del245a")
    records = TaskRecords()

    async with _stopped_at_exit(client, records) as handles:
        before = time.time()
        reply = await delete_files(
            client, paths=[path], recycle_bin_status={}, timeout=WAIT, records=records
        )
        assert reply.startswith(f"Still deleting on the NAS: {path} ("), reply
        handle = _handle(reply)
        handles.append(handle)
        assert handle.startswith("delete:")
        _assert_started_near(handle, before)

        async with admin_session() as other:
            first = await file_task(other, records=records, handle=handle)
            assert first.startswith(f"Still deleting on the NAS: {path} ("), first
            assert f"Handle: `{handle}`" in first

            final, _ = await _until_finished(
                lambda: file_task(other, records=records, handle=handle),
                still="Still deleting",
            )
            assert "Permanently deleted 1 item(s):" in final, final
            assert path in final
            # DSM forgets the task after its final status; the record keeps the result.
            again = await file_task(other, records=records, handle=handle)
            assert again == final
            # A stop now stops nothing, and says so.
            stop = await file_task(other, records=records, handle=handle, action="stop")
            assert stop == f"{_NOT_STOPPED}\n{final}"

    assert not nas.exists(path)


async def test_delete_handoff_then_stop(admin_client: Any, admin_session: Any, nas: Nas) -> None:
    client = _admin(admin_client)
    path = nas.tree("/writable/del245b")
    records = TaskRecords()

    async with _stopped_at_exit(client, records) as handles:
        reply = await delete_files(
            client, paths=[path], recycle_bin_status={}, timeout=WAIT, records=records
        )
        handle = _handle(reply)
        handles.append(handle)
        # Stop once files are going (a stop while DSM still counts deletes nothing).
        deadline = time.monotonic() + 60
        while nas.count(path) == TREE_FILES:
            assert time.monotonic() < deadline, "the delete never started removing files"
            await asyncio.sleep(0.5)

        async with admin_session() as other:
            await _stop(other, records, handle, f"Stopped delete of {path}; it may be partly done.")
            left = nas.count(path)
            await asyncio.sleep(10)
            assert nas.count(path) == left
            assert 0 < left < TREE_FILES

            await _gone(other, records, handle)
            again = await file_task(other, records=records, handle=handle, action="stop")
            # The record still names the path, so not the reply with no record.
            assert again.startswith(f"DSM has no task for the delete of {path}: {_NOT_RUNNING}"), (
                again
            )


async def test_file_task_list_shows_running_delete(admin_client: Any, nas: Nas) -> None:
    client = _admin(admin_client)
    path = nas.tree("/writable/del245c")
    records = TaskRecords()

    async with _stopped_at_exit(client, records) as handles:
        reply = await delete_files(
            client, paths=[path], recycle_bin_status={}, timeout=WAIT, records=records
        )
        handle = _handle(reply)
        handles.append(handle)

        listing = await file_task(client, records=records)
        assert "Running File Station tasks (1)" in listing, listing
        assert f"`{handle}`" in listing
        assert path in listing
        assert "delete" in listing

        # A second delete of the same path starts nothing and returns the same handle.
        second = await delete_files(
            client, paths=[path], recycle_bin_status={}, timeout=WAIT, records=records
        )
        assert second.startswith(
            f"A delete of {path} was already running on the NAS, so no second one was started."
        ), second
        assert _handle(second) == handle

    listing = await file_task(client, records=records)
    assert listing.startswith("No File Station delete, copy or move tasks are running"), listing


async def test_other_user_cannot_see_handle(
    admin_client: Any, nas_client: Any, reauth_spy: ReauthSpy, nas: Nas
) -> None:
    client = _admin(admin_client)
    user_client: DsmClient = nas_client[0]
    path = nas.tree("/writable/del245d")
    records = TaskRecords()

    async with _stopped_at_exit(client, records) as handles:
        reply = await delete_files(
            client, paths=[path], recycle_bin_status={}, timeout=WAIT, records=records
        )
        handle = _handle(reply)
        handles.append(handle)

        theirs = TaskRecords()
        status = await file_task(user_client, records=theirs, handle=handle)
        assert status.startswith(_NO_RUNNING), status
        assert "started by a different DSM user" in status
        stop = await file_task(user_client, records=theirs, handle=handle, action="stop")
        assert stop.startswith(_NO_RUNNING), stop
        listing = await file_task(user_client, records=theirs)
        assert listing.startswith("No File Station delete, copy or move tasks are running")
        assert reauth_spy.reauths == 0, reauth_spy.codes

        # The other user's stop didn't touch it: still running for its owner.
        mine = await file_task(client, records=records, handle=handle)
        assert mine.startswith("Still deleting on the NAS"), mine


async def test_discovery_seeds_records_in_a_new_session(
    admin_client: Any, admin_session: Any, nas: Nas
) -> None:
    """A restarted server (new session, empty records) still gives the full result."""
    client = _admin(admin_client)
    path = nas.tree("/writable/del245e")
    started = TaskRecords()

    async with _stopped_at_exit(client, started) as handles:
        reply = await delete_files(
            client, paths=[path], recycle_bin_status={}, timeout=WAIT, records=started
        )
        handle = _handle(reply)
        handles.append(handle)

        async with admin_session() as other:
            records = TaskRecords()
            found = await discover_running_tasks(other, records)
            assert found is not None
            note = found.text()
            assert note is not None
            assert note.startswith("Note: 1 operation(s) still running on the NAS:"), note
            assert f"deleting {path} (" in note
            assert f"handle `{handle}`" in note

            final, _ = await _until_finished(
                lambda: file_task(other, records=records, handle=handle),
                still="Still deleting",
            )
            assert "Permanently deleted 1 item(s):" in final, final
            assert path in final
            assert await discover_running_tasks(other, TaskRecords()) is None


# --- Copy -----------------------------------------------------------------


async def test_copy_handoff_then_status_until_finished(
    admin_client: Any, admin_session: Any, nas_client: Any, nas: Nas
) -> None:
    client = _admin(admin_client)
    user_client: DsmClient = nas_client[0]
    src = nas.tree("/writable/cp245a", dirs=COPY_DIRS)
    dest = nas.folder("/writable/cp245a_dst")
    records = TaskRecords()

    async with _stopped_at_exit(client, records) as handles:
        before = time.time()
        reply = await copy_files(
            client, paths=[src], dest_folder=dest, timeout=WAIT, records=records
        )
        assert reply.startswith(f"Still copying on the NAS: {src} ("), reply
        handle = _handle(reply)
        handles.append(handle)
        assert handle.startswith("copy:")
        _assert_started_near(handle, before)

        async with admin_session() as other:
            listing = await file_task(other, records=records)
            assert f"`{handle}`" in listing
            assert f"{src} -> {dest}/" in listing

            # Another user can't see or stop it; the copy still finishes in full below.
            theirs = await file_task(user_client, records=TaskRecords(), handle=handle)
            assert theirs.startswith(_NO_RUNNING), theirs
            stop = await file_task(user_client, records=TaskRecords(), handle=handle, action="stop")
            assert stop.startswith(_NO_RUNNING), stop

            final, seen = await _until_finished(
                lambda: file_task(other, records=records, handle=handle),
                still="Still copying",
            )
            assert seen, "the copy finished before the first follow-up"
            assert f"Copied 1 item(s) to {dest}/:" in final, final

    assert nas.count(f"{dest}/cp245a") == COPY_FILES
    assert nas.count(src) == COPY_FILES


async def test_copy_handoff_then_stop(admin_client: Any, admin_session: Any, nas: Nas) -> None:
    client = _admin(admin_client)
    src = nas.tree("/writable/cp245b", dirs=COPY_DIRS)
    dest = nas.folder("/writable/cp245b_dst")
    records = TaskRecords()

    async with _stopped_at_exit(client, records) as handles:
        reply = await copy_files(
            client, paths=[src], dest_folder=dest, timeout=WAIT, records=records
        )
        handle = _handle(reply)
        handles.append(handle)

        async with admin_session() as other:
            await _stop(other, records, handle, f"Stopped copy of {src}; it may be partly done.")
            copied = nas.count(dest)
            await asyncio.sleep(10)
            assert nas.count(dest) == copied
            assert copied < COPY_FILES
            await _gone(other, records, handle)


async def test_a_stop_after_599s_touches_no_one_elses_task(
    admin_client: Any, nas_client: Any, nas: Nas
) -> None:
    """The blind stop depends on this: an admin's stop of a regular user's task leaves it alone."""
    client = _admin(admin_client)
    user_client: DsmClient = nas_client[0]
    path = nas.tree("/writable/del521o")
    records = TaskRecords()

    async with _stopped_at_exit(user_client, records) as handles:
        reply = await delete_files(
            user_client, paths=[path], recycle_bin_status={}, timeout=WAIT, records=records
        )
        handle = _handle(reply)
        handles.append(handle)
        stop = await file_task(client, records=TaskRecords(), handle=handle, action="stop")
        assert stop.startswith(_NO_RUNNING), stop
        assert "A stop was sent" in stop
        mine = await file_task(user_client, records=records, handle=handle)
        assert mine.startswith("Still deleting on the NAS"), mine


async def test_a_handle_of_the_wrong_kind_stops_the_task(admin_client: Any, nas: Nas) -> None:
    """A task ID isn't tied to its API: CopyMove's status and stop act on a Delete (#593)."""
    client = _admin(admin_client)
    path = nas.tree("/writable/del521k")
    records = TaskRecords()

    async with _stopped_at_exit(client, records) as handles:
        reply = await delete_files(
            client, paths=[path], recycle_bin_status={}, timeout=WAIT, records=records
        )
        handle = _handle(reply)
        handles.append(handle)
        wrong = "copy:" + handle.partition(":")[2]
        # DSM 7.1 can answer the stop late, as _stop allows for (#669).
        await _stop(client, TaskRecords(), wrong, "Stopped copy of")
        await _gone(client, records, handle)


async def test_stop_of_a_finished_or_unknown_copy_says_so(admin_client: Any, nas: Nas) -> None:
    """file_task never says "Stopped" for a copy that had finished or that DSM doesn't know;
    for one DSM doesn't know, a stop goes anyway and the reply says it can't be confirmed.

    DSM behavior (7.1 and 7.2.2) this guards against, pinned at the raw API level:
    CopyMove ``stop`` answers success for any task ID (finished and unread, forgotten,
    made up), unlike Delete ``stop``, which answers 401 for a task it doesn't have.
    """
    client = _admin(admin_client)
    src = nas.tree("/writable/cp245c", dirs=2, per_dir=5)
    dest = nas.folder("/writable/cp245c_dst")
    copymove = "SYNO.FileStation.CopyMove"
    made_up = "FileStation_00000000DEADBEEF"

    async def start() -> str:
        data = await client.request(
            copymove,
            "start",
            version=2,
            params={
                "path": src,
                "dest_folder_path": dest,
                "overwrite": "true",
                "remove_src": "false",
            },
        )
        return str(data["taskid"])

    async def finished_unread(taskid: str) -> None:
        deadline = time.monotonic() + 30
        while True:
            listed = await client.request("SYNO.FileStation.BackgroundTask", "list", version=2)
            task = next((t for t in listed["tasks"] if t.get("taskid") == taskid), None)
            assert task is not None, listed
            if task.get("finished"):
                return
            assert time.monotonic() < deadline, f"the small copy never finished: {task}"
            await asyncio.sleep(1)

    async def raw_stop(api: str, taskid: str) -> object:
        try:
            return await client.request(api, "stop", version=2, params={"taskid": dsm_str(taskid)})
        except SynologyError as e:
            return e.code

    # DSM behavior: stop answers success for a finished, unread CopyMove task...
    taskid = await start()
    await finished_unread(taskid)
    assert await raw_stop(copymove, taskid) == {}
    # ...for one it has forgotten, and for a made-up ID; Delete answers 401.
    assert await raw_stop(copymove, taskid) == {}
    assert await raw_stop(copymove, made_up) == {}
    assert await raw_stop("SYNO.FileStation.Delete", made_up) == 401

    # file_task: a finished, unread copy gives its result and stops nothing.
    records = TaskRecords()
    taskid = await start()
    await finished_unread(taskid)
    stop = await file_task(client, records=records, handle=f"copy:{taskid}", action="stop")
    assert stop.startswith(f"{_NOT_STOPPED}\nCopy finished: "), stop
    assert nas.count(f"{dest}/cp245c") == 10
    # Forgotten by DSM now; the record still has the result.
    again = await file_task(client, records=records, handle=f"copy:{taskid}", action="stop")
    assert again == stop
    # Forgotten, with no record (a new server process), and made up: a stop goes, unconfirmed.
    for handle in (f"copy:{taskid}", f"copy:{made_up}", f"delete:{made_up}"):
        reply = await file_task(client, records=TaskRecords(), handle=handle, action="stop")
        assert reply.startswith(_NO_RUNNING), (handle, reply)
        assert "A stop was sent" in reply, (handle, reply)


async def test_a_skip_before_a_hand_off_gets_its_own_line(admin_client: Any, nas: Nas) -> None:
    """#585: a skipped file and a partly skipped folder, then a task that outlives the wait."""
    client = _admin(admin_client)
    base = nas.folder("/writable/p585")
    nas.run(
        "cd /volume1/writable/p585 && mkdir -p f/n d/n && echo s > f/x.txt && echo d > d/x.txt "
        "&& echo s > f/n/same.txt && echo d > d/n/same.txt && echo o > f/n/only.txt "
        "&& chmod -R 777 /volume1/writable/p585"
    )
    src = nas.tree("/writable/p585big", dirs=COPY_DIRS)
    dest = f"{base}/d"
    records = TaskRecords()
    async with _stopped_at_exit(client, records) as handles:
        reply = await copy_files(
            client,
            paths=[f"{base}/f/x.txt", f"{base}/f/n", src],
            dest_folder=dest,
            timeout=WAIT,
            records=records,
        )
        handles.append(_handle(reply))
        assert (
            "Skipped in whole or in part, as an item of that name is already at the destination "
            f"(not compared):\n  {base}/f/x.txt\n  {base}/f/n\n" in reply
        )
        assert "Already copied" not in reply
        # DSM's skip on a folder means only some of its items: the rest landed.
        assert nas.exists(f"{dest}/n/only.txt")

    # A move's skip leaves a file at its source, and only the skipped items of a folder. The copy
    # above landed only.txt, so it goes first, or it's skipped too.
    nas.run("rm -f /volume1/writable/p585/d/n/only.txt")
    moved = await move_files(
        client, paths=[f"{base}/f/x.txt", f"{base}/f/n"], dest_folder=dest, records=records
    )
    assert f"Skipped:\n  {base}/f/x.txt" in moved, moved
    assert f"{base}/f/n" in moved, moved
    assert nas.exists(f"{base}/f/x.txt")
    assert nas.exists(f"{base}/f/n/same.txt")
    assert not nas.exists(f"{base}/f/n/only.txt")


async def test_overwrite_is_refused_while_a_task_lands_the_same_name(
    admin_client: Any, nas: Nas
) -> None:
    """#587: DSM's task list shows the running copy's destination and source, on every version."""
    client = _admin(admin_client)
    nas.folder("/writable/cp587")
    src = nas.tree("/writable/cp587/a/x", dirs=COPY_DIRS)
    other = nas.folder("/writable/cp587/b/x")
    dest = nas.folder("/writable/cp587_dst")
    records = TaskRecords()

    async with _stopped_at_exit(client, records) as handles:
        reply = await copy_files(
            client, paths=[src], dest_folder=dest, overwrite=True, timeout=WAIT, records=records
        )
        handle = _handle(reply)
        handles.append(handle)
        with pytest.raises(ToolError) as refused:
            await copy_files(client, paths=[other], dest_folder=dest, overwrite=True)
        body = json.loads(str(refused.value))["error"]
        assert f"a running copy of {src!r} is landing in {dest!r}" in (body["message"])
        assert f"`{handle}`" in body["suggestion"]
        # Theirs replaces, so ours is refused without replacing: DSM's list says `overwrite` too.
        with pytest.raises(ToolError, match="is landing in"):
            await copy_files(client, paths=[other], dest_folder=dest, overwrite=False)


async def test_what_a_running_copy_writes_is_refused_until_it_ends(
    admin_client: Any, admin_session: Any, nas: Nas
) -> None:
    """#861 (0.13.0rc2 live test, 4m.5): a delete of a running copy's destination went ahead.
    DSM's task list decides: while it shows the copy running, a delete of its destination, a
    move of that folder and a rename of what's landing there are refused with nothing changed;
    once a stop has taken effect, the delete goes ahead."""
    client = _admin(admin_client)
    src = nas.tree("/writable/cp861", dirs=COPY_DIRS)
    dest = nas.folder("/writable/cp861_dst")
    away = nas.folder("/writable/cp861_away")
    records = TaskRecords()

    async with _stopped_at_exit(client, records) as handles:
        reply = await copy_files(
            client, paths=[src], dest_folder=dest, timeout=WAIT, records=records
        )
        handle = _handle(reply)
        handles.append(handle)
        landing = f"{dest}/cp861"
        for call, expected in [
            (
                lambda: delete_files(client, paths=[dest], recycle_bin_status={}),
                f"Delete refused: {dest!r} holds {landing!r}, which is where a running copy",
            ),
            (
                lambda: move_files(client, paths=[dest], dest_folder=away),
                f"Move refused: {dest!r} holds {landing!r}, which is where a running copy",
            ),
            (
                lambda: rename(client, path=landing, new_name="renamed"),
                f"Rename refused: {landing!r} is where a running copy",
            ),
        ]:
            with pytest.raises(ToolError) as refused:
                await call()
            body = json.loads(str(refused.value))["error"]
            assert body["message"].startswith(expected), body
            assert f"`{handle}`" in body["suggestion"], body
        assert nas.exists(landing)
        assert not nas.exists(f"{dest}/renamed")
        assert not nas.exists(f"{away}/cp861_dst")

        async with admin_session() as other:
            await _stop(other, records, handle, f"Stopped copy of {src}; it may be partly done.")
            await _gone(other, records, handle)
        deleted = await delete_files(client, paths=[dest], recycle_bin_status={})
        assert "deleted" in deleted.lower(), deleted
        assert not nas.exists(dest)


async def test_what_a_running_move_takes_away_is_refused_until_it_ends(
    admin_client: Any, admin_session: Any, nas: Nas
) -> None:
    """#658 (maintainer decision 2026-12-10, option A): a delete of a running move's source went
    ahead (reproduced by QA on #863). While DSM's task list shows the move running (to another
    share, so it copies, as test_move_handoff_then_status_until_finished's does), a delete of the
    source, a move of the folder holding it and a rename inside it are refused with nothing
    changed; once a stop has taken effect, the delete goes ahead."""
    client = _admin(admin_client)
    holder = nas.folder("/writable/mv658")
    src = nas.tree("/writable/mv658/mv658src", dirs=COPY_DIRS)
    nas.created.append("/volume1/testshare/mv658src")
    away = nas.folder("/writable/mv658_away")
    inside = f"{src}/d{COPY_DIRS}"
    records = TaskRecords()

    async with _stopped_at_exit(client, records) as handles:
        reply = await move_files(
            client, paths=[src], dest_folder="/testshare", timeout=WAIT, records=records
        )
        handle = _handle(reply)
        handles.append(handle)
        for call, expected in [
            (
                lambda: delete_files(client, paths=[src], recycle_bin_status={}),
                f"Delete refused: {src!r} is what a running move (`{handle}`) is still moving.",
            ),
            (
                lambda: move_files(client, paths=[holder], dest_folder=away),
                f"Move refused: {holder!r} holds {src!r}, which a running move (`{handle}`) is "
                "still moving.",
            ),
            (
                lambda: rename(client, path=inside, new_name="renamed"),
                f"Rename refused: {inside!r} is inside {src!r}, which a running move "
                f"(`{handle}`) is still moving.",
            ),
        ]:
            with pytest.raises(ToolError) as refused:
                await call()
            body = json.loads(str(refused.value))["error"]
            assert body["message"].startswith(expected), body
            assert f"`{handle}`" in body["suggestion"], body
        assert nas.exists(holder)
        assert not nas.exists(f"{src}/renamed")
        assert not nas.exists(f"{away}/mv658")

        async with admin_session() as other:
            await _stop(other, records, handle, f"Stopped move of {src}; it may be partly done.")
            await _gone(other, records, handle)
        deleted = await delete_files(client, paths=[src], recycle_bin_status={})
        assert "deleted" in deleted.lower(), deleted
        assert not nas.exists(src)


async def test_a_started_task_is_listed_straight_away(admin_client: Any, nas: Nas) -> None:
    """The destination lock (#587) relies on this: a task is in DSM's list once its start returns,
    with what the check reads. The lock holds a parallel call only that long."""
    client = _admin(admin_client)
    src = nas.tree("/writable/ls587", dirs=COPY_DIRS)
    dest = nas.folder("/writable/ls587_dst")
    data = await client.request(
        "SYNO.FileStation.CopyMove",
        "start",
        version=2,
        params={"path": src, "dest_folder_path": dest, "overwrite": "true", "remove_src": "false"},
    )
    taskid = data["taskid"]
    try:
        tasks = await _list_running(client)
        listed = [t for t in tasks if t.handle.taskid == taskid]
        assert listed, "the task wasn't in the first list after its start"
        assert listed[0].paths == [src]
        assert listed[0].dest == dest
        assert listed[0].params.get("overwrite") is True
    finally:
        await client.request(
            "SYNO.FileStation.CopyMove", "stop", version=2, params={"taskid": dsm_str(taskid)}
        )


async def test_two_parallel_calls_give_one_task_and_one_refusal(
    admin_client: Any, nas: Nas
) -> None:
    """QA round 1 on #597: both started, and one replaced the other."""
    client = _admin(admin_client)
    nas.folder("/writable/par587")
    first = nas.tree("/writable/par587/a/x", dirs=COPY_DIRS)
    second = nas.tree("/writable/par587/b/x", dirs=COPY_DIRS)
    dest = nas.folder("/writable/par587_dst")
    records = TaskRecords()

    async with _stopped_at_exit(client, records) as handles:
        results = await asyncio.gather(
            *(
                copy_files(
                    client,
                    paths=[src],
                    dest_folder=dest,
                    overwrite=True,
                    timeout=WAIT,
                    records=records,
                )
                for src in (first, second)
            ),
            return_exceptions=True,
        )
        refused = [r for r in results if isinstance(r, ToolError)]
        replies = [r for r in results if isinstance(r, str)]
        assert len(refused) == 1, results
        assert "is landing in" in str(refused[0])
        assert len(replies) == 1, results
        handles.append(_handle(replies[0]))


async def test_two_parallel_small_moves_give_one_move_and_one_refusal(
    admin_client: Any, nas: Nas
) -> None:
    """The maintainer's option A on #597: a small move has usually finished by the second call's
    list, so it took the server's own record of what parallel calls started. Without it both ran,
    both said Moved, and one file was gone (38 of 40 on these four versions)."""
    client = _admin(admin_client)
    for i in range(3):
        base = f"/writable/small587{i}"
        dest = nas.folder(f"{base}/d")
        vol = f"/volume1{base}"
        nas.run(
            f"mkdir -p {vol}/a {vol}/b && echo A > {vol}/a/x && echo B > {vol}/b/x && "
            f"chmod -R 777 {vol} && sync"
        )
        results = await asyncio.gather(
            move_files(client, paths=[f"{base}/a/x"], dest_folder=dest, overwrite=True),
            move_files(client, paths=[f"{base}/b/x"], dest_folder=dest, overwrite=True),
            return_exceptions=True,
        )
        refused = [r for r in results if isinstance(r, ToolError)]
        assert len(refused) == 1, results
        assert "is landing in" in str(refused[0])
        assert nas.exists(f"{base}/d/x")
        assert nas.exists(f"{base}/a/x") != nas.exists(f"{base}/b/x")


# --- Move and restore -----------------------------------------------------


async def test_move_handoff_then_status_until_finished(
    admin_client: Any, admin_session: Any, nas: Nas
) -> None:
    """A move to another share copies across btrfs subvolumes, so it takes a while."""
    client = _admin(admin_client)
    src = nas.tree("/writable/mv245", dirs=COPY_DIRS)
    nas.created.append("/volume1/testshare/mv245")
    dest = "/testshare"
    records = TaskRecords()

    async with _stopped_at_exit(client, records) as handles:
        reply = await move_files(
            client, paths=[src], dest_folder=dest, timeout=WAIT, records=records
        )
        assert reply.startswith(f"Still moving on the NAS: {src} ("), reply
        handle = _handle(reply)
        handles.append(handle)
        assert handle.startswith("move:")

        async with admin_session() as other:
            listing = await file_task(other, records=records)
            assert f"`{handle}`" in listing
            assert "move" in listing

            final, _ = await _until_finished(
                lambda: file_task(other, records=records, handle=handle),
                still="Still moving",
            )
            assert f"Moved 1 item(s) to {dest}/:" in final, final
            assert "Moved sources removed from /writable/:" in final

    assert not nas.exists(src)
    assert nas.count("/testshare/mv245") == COPY_FILES


async def test_restore_handoff_then_status_until_finished(
    admin_client: Any, admin_session: Any, nas: Nas
) -> None:
    """A restore to another share; the item sits in /writable/#recycle (made over SSH)."""
    client = _admin(admin_client)
    nas.tree("/writable/#recycle/rs245", dirs=COPY_DIRS)
    nas.created.append("/volume1/testshare/rs245")
    dest = "/testshare"
    records = TaskRecords()

    async with _stopped_at_exit(client, records) as handles:
        reply = await restore_from_recycle_bin(
            client,
            share="writable",
            paths=["rs245"],
            dest_folder=dest,
            timeout=WAIT,
            records=records,
        )
        assert reply.startswith("Still restoring on the NAS: /writable/#recycle/rs245 ("), reply
        handle = _handle(reply)
        handles.append(handle)
        assert handle.startswith("restore:")

        async with admin_session() as other:
            listing = await file_task(other, records=records)
            assert f"`{handle}`" in listing
            assert "restore" in listing

            final, _ = await _until_finished(
                lambda: file_task(other, records=records, handle=handle),
                still="Still restoring",
            )
            assert "Restored from /writable recycle bin: 1 item(s)" in final, final

    assert not nas.exists("/writable/#recycle/rs245")
    assert nas.count("/testshare/rs245") == COPY_FILES
