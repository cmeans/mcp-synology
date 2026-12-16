"""A canceled search_files or get_dir_size stops its task on virtual-dsm.

The MCP SDK cancels a call through a level-triggered anyio scope. Without a shield, the
cleanup's stop and clean requests were canceled at their first await, so a canceled call
left its Search or DirSize task running on the NAS. Each test starts a real task and
cancels the call while its own first poll is in flight and unanswered, so the task still
exists on DSM (the Search test first reads the task directly until it lists files, #829).
Each checks that DSM answered the cleanup's requests (stop, and
clean for Search) despite the cancellation, then asks DSM about the task: a cleaned Search
task gets DSM's answer for a task it no longer holds (a bare ``{"finished": true}``, an
empty, finished, total-0 list (#829), or error 600 when DSM is slow to drop it: #820), and a
stopped DirSize task answers ``status`` with error 599.

Run with: uv run pytest -m vdsm -v --no-cov tests/vdsm/test_vdsm_cancel_cleanup.py
"""

from __future__ import annotations

import asyncio
from typing import Any

import anyio
import pytest

from mcp_synology.core.errors import SynologyError

pytestmark = pytest.mark.vdsm


async def _cancel_during_first_poll(
    module: Any,
    poll_method: str,
    run: Any,
    monkeypatch: pytest.MonkeyPatch,
    *,
    hold: float = 0.0,
    ready: Any = None,
) -> tuple[list[str], list[tuple[str, str]]]:
    """Run ``run()``, hold its first ``poll_method`` request, and cancel it like the SDK.

    ``ready(taskid)``, if given, is awaited after the ``hold`` sleep and before the first
    poll is held, so a test can wait until the task is in the state its checks assume (#829).

    Returns the task IDs the call used, and each request DSM answered (not canceled) as a
    (method, task ID) pair; one DSM refused with an error has ``(error <code>)`` after its
    method. The held poll never reaches
    DSM, so the task is still there for the cleanup to stop, however fast DSM would have
    finished it.
    """
    seen: list[str] = []
    answered: list[tuple[str, str]] = []
    polling = asyncio.Event()
    real = module.task_request

    async def spy(client: Any, api: str, method: str, taskid: str, **kwargs: Any) -> Any:
        seen.append(taskid)
        if method == poll_method and not polling.is_set():
            # `hold` lets the task run a moment first (Search, #730): DSM 7.1 can keep the
            # record of a Search task stopped and cleaned within ~50 ms of its start (5 of 80
            # local runs at 0-50 ms, none of 80 at 200 ms or 1 s), and a task stopped that
            # early may have found nothing (1 run in 30), so a clean that didn't happen
            # couldn't be told from a kept record. The hold keeps the cancel past that
            # window; `ready` then confirms the task has found files (#829: on a slow CI
            # runner it may not have by 300 ms). DirSize takes none: on /testshare it has
            # finished by about 340 ms, so with a hold the test would only ever stop a
            # finished task.
            await anyio.sleep(hold)
            if ready is not None:
                await ready(taskid)
            polling.set()
            await anyio.sleep_forever()
        try:
            result = await real(client, api, method, taskid, **kwargs)
        except SynologyError as e:
            # Recorded, so an assertion's message shows it, but never as the plain method:
            # a refused stop or clean doesn't pass the tests' checks.
            answered.append((f"{method} (error {e.code})", taskid))
            raise
        answered.append((method, taskid))
        return result

    monkeypatch.setattr(module, "task_request", spy)
    with anyio.fail_after(120):
        async with anyio.create_task_group() as tg:
            tg.start_soon(run)
            await polling.wait()
            tg.cancel_scope.cancel()
    monkeypatch.setattr(module, "task_request", real)
    assert seen, "the call never polled its task"
    return seen, answered


async def _search_list(client: Any, taskid: str) -> dict[str, Any]:
    """A Search task's ``list`` reply, or ``{"error": code}`` for a DSM error.

    Sent directly, with the task ID quoted, so a DSM error comes back as ``{"error": code}``
    rather than a ToolError. (Before #821, `task_request` resent a 599 or 600 with the ID
    unquoted, which DSM can misread and answer with the bare ``{"finished": true}`` this test
    takes as "cleaned", #121.)
    """
    from mcp_synology.core.dsm_values import dsm_str

    try:
        reply = await client.request(
            "SYNO.FileStation.Search", "list", version=2, params={"taskid": dsm_str(taskid)}
        )
    except SynologyError as e:
        return {"error": e.code}
    return dict(reply)


async def _until_it_found_files(client: Any, taskid: str) -> None:
    """Wait until a Search task lists at least one file (#829).

    The canceled-search test tells a cleaned task from an uncleaned one by its files: an
    uncleaned task lists what it found. That holds only if it had found something before the
    cancel; on a slow CI runner it may not have by the 300 ms hold (#829: DSM 7.1 answered
    an empty, finished, total-0 list after a clean DSM had accepted, twice in a day, and the
    test couldn't tell whether DSM had kept the cleaned task's record or the task had found
    nothing). On vdsm the task has usually finished by then (every probe run in #829), so
    the test mostly stops a finished task: its point is that the shielded stop and clean
    are answered. This reads the task directly, outside the call being tested, so the call's
    own first poll stays held. A 600 is read again: a slow DSM answers it for a live task
    too (#821). Any other error, or a finished task with no files, fails at once.
    """
    reply: dict[str, Any] = {}
    try:
        with anyio.fail_after(30):
            while True:
                reply = await _search_list(client, taskid)
                if reply.get("files"):
                    return
                if reply != {"error": 600}:
                    assert reply != {"finished": True}, f"DSM lost the search task: {reply}"
                    assert "error" not in reply, f"the search task failed: {reply}"
                    assert not reply.get("finished"), f"the search found nothing: {reply}"
                await anyio.sleep(0.1)
    except TimeoutError:
        raise AssertionError(f"the search listed no files within 30 s: {reply}") from None


def _gone(reply: dict[str, Any]) -> bool:
    """DSM's answer for a Search task it no longer holds.

    Usually the bare ``{"finished": true}``: finished, with no results list, no total and
    no error (#121). On a CI runner DSM sometimes answers error 600 instead, after about
    5 s, probably because it's slow to drop a record it was told to clean (inferred in
    #730; seen on DSM 7.1, and on 7.3.2 in #820). #820's local probe on 7.3.2, with the
    test's 300 ms hold, never got it (60 of 60 runs, some on a fresh boot or with the VM
    held to 0.3 CPU). A 600 alone counts as gone. It can't hide a missing clean: the test
    first checks that DSM accepted a ``clean`` for this task's own ID, and a task stopped
    but not cleaned lists its files locally. A made-up task ID gets the bare answer.

    A kept record counts as gone too: DSM 7.1 can keep a cleaned task's record for a while
    and answer it as an empty, finished list (``{"files": [], "finished": true, "total":
    0}``; #730's probe). CI got that shape, with ``"offset": 0``, twice in #829, where the
    test couldn't tell a kept record from a task that had found nothing. The test has now
    seen this task list files before the cancel (`_until_it_found_files`), so an uncleaned
    one would list them: an empty list here means DSM cleaned it, and a total-0 reply can't
    hide a missing clean.
    (The probes behind that, a task stopped and not cleaned keeping its files on all four
    versions, were all of searches that had finished before the stop; one stopped while
    still running wasn't probed, #829.)
    """
    if reply == {"error": 600}:
        return True
    if reply.get("finished") and reply.get("files") == [] and reply.get("total") == 0:
        return "error" not in reply
    return bool(reply.get("finished")) and not ({"files", "total", "error"} & reply.keys())


async def test_canceled_search_is_stopped_and_cleaned(
    nas_client: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mcp_synology.modules.filestation import search

    client = nas_client[0]

    async def run() -> None:
        await search.search_files(client, folder_path="/testshare", pattern="*")

    async def ready(taskid: str) -> None:
        await _until_it_found_files(client, taskid)

    seen, answered = await _cancel_during_first_poll(
        search, "list", run, monkeypatch, hold=0.3, ready=ready
    )
    # The cleanup ran to the end despite the cancellation: without the shield, the stop
    # request is canceled at its first await and neither is answered. DSM accepted both, for
    # this task's own ID: with a 600 counted as gone (#820), a refused clean or a clean of
    # another task would otherwise pass wherever DSM answers 600.
    assert ("stop", seen[0]) in answered and ("clean", seen[0]) in answered, answered
    # A cleaned task is gone: DSM answers a bare {"finished": true}, an empty, finished,
    # total-0 list for a record it kept (#829), or on a slow CI runner error 600 (#820, see
    # `_gone`). A task left uncleaned lists what it found (`ready` saw it list files before
    # the cancel), so the files check comes first. DSM 7.2.2 can still list them for a
    # moment after it has accepted the clean (#829: 1 of 20 local runs right after the
    # clean, gone 0.5 s later), so the task is read again for up to 10 s; a task stopped
    # and not cleaned kept its files for all 75 s watched (2 of 2 on each of the four
    # versions, every one a search that had finished before the stop).
    reply = await _search_list(client, seen[0])
    with anyio.move_on_after(10):
        while reply.get("files"):
            await anyio.sleep(0.5)
            reply = await _search_list(client, seen[0])
    assert not reply.get("files"), f"the task wasn't cleaned within 10 s: {reply}"
    assert _gone(reply), reply


async def test_canceled_dir_size_is_stopped(
    nas_client: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mcp_synology.modules.filestation import metadata
    from mcp_synology.modules.filestation.helpers import task_request

    client = nas_client[0]

    async def run() -> None:
        await metadata.get_dir_size(client, path="/testshare")

    seen, answered = await _cancel_during_first_poll(metadata, "status", run, monkeypatch)
    assert ("stop", seen[0]) in answered, answered
    with pytest.raises(SynologyError) as exc:
        await task_request(client, "SYNO.FileStation.DirSize", "status", seen[0])
    assert exc.value.code == 599


@pytest.mark.parametrize(
    ("api", "cleanup"),
    [
        ("SYNO.FileStation.Search", ["stop", "clean"]),
        ("SYNO.FileStation.DirSize", ["stop"]),
    ],
)
async def test_a_call_canceled_during_its_start_stops_the_task(
    nas_client: Any, monkeypatch: pytest.MonkeyPatch, api: str, cleanup: list[str]
) -> None:
    """#394: DSM has started the task, but the call is canceled before its ID arrives. The
    answer is held until after the cancel, then the task it names is stopped."""
    from mcp_synology.core.dsm_values import dsm_str
    from mcp_synology.modules.filestation import metadata, search

    client = nas_client[0]
    started, release = asyncio.Event(), asyncio.Event()
    taskids: list[str] = []
    accepted: list[tuple[str, str]] = []
    real = client.request

    async def spy(called: str, method: str, *args: Any, **kwargs: Any) -> Any:
        answer = await real(called, method, *args, **kwargs)
        if called == api and method == "start":
            taskids.append(answer["taskid"])
            started.set()
            await release.wait()
        elif called == api:
            accepted.append((method, kwargs["params"]["taskid"]))
        return answer

    monkeypatch.setattr(client, "request", spy)

    async def run() -> None:
        if api == "SYNO.FileStation.Search":
            await search.search_files(client, folder_path="/testshare", pattern="*")
        else:
            await metadata.get_dir_size(client, path="/testshare")

    async def answer_later() -> None:
        await asyncio.sleep(0.3)
        release.set()

    with anyio.fail_after(120):
        async with anyio.create_task_group() as tg:
            tg.start_soon(run)
            await started.wait()
            later = asyncio.ensure_future(answer_later())
            tg.cancel_scope.cancel()
        await later
    assert accepted == [(method, dsm_str(taskids[0])) for method in cleanup]
