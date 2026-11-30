"""A canceled search_files or get_dir_size stops its task on virtual-dsm.

The MCP SDK cancels a call through a level-triggered anyio scope. Without a shield, the
cleanup's stop and clean requests were canceled at their first await, so a canceled call
left its Search or DirSize task running on the NAS. Each test starts a real task and
cancels the call while its first poll is in flight, so the task exists on DSM and its
result has not been read. Each checks that DSM answered the cleanup's requests (stop, and
clean for Search) despite the cancellation, then asks DSM about the task: a cleaned Search
task lists no results, and a stopped DirSize task answers ``status`` with error 599.

Run with: uv run pytest -m vdsm -v tests/vdsm/test_vdsm_cancel_cleanup.py
"""

from __future__ import annotations

import asyncio
from typing import Any

import anyio
import pytest

from mcp_synology.core.errors import SynologyError

pytestmark = pytest.mark.vdsm


async def _cancel_during_first_poll(
    module: Any, poll_method: str, run: Any, monkeypatch: pytest.MonkeyPatch
) -> tuple[list[str], list[str]]:
    """Run ``run()``, hold its first ``poll_method`` request, and cancel it like the SDK.

    Returns the task IDs the call used, and the methods DSM answered (a reply or a DSM
    error, not a cancellation). The held poll never reaches DSM, so the task is still
    there for the cleanup to stop, however fast DSM would have finished it.
    """
    seen: list[str] = []
    answered: list[str] = []
    polling = asyncio.Event()
    real = module.task_request

    async def spy(client: Any, api: str, method: str, taskid: str, **kwargs: Any) -> Any:
        seen.append(taskid)
        if method == poll_method and not polling.is_set():
            polling.set()
            await anyio.sleep_forever()
        try:
            result = await real(client, api, method, taskid, **kwargs)
        except SynologyError:
            answered.append(method)
            raise
        answered.append(method)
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
    """A Search task's ``list`` reply, or ``{"error": code}`` for a DSM error (#730's 600)."""
    from mcp_synology.modules.filestation.helpers import task_request

    try:
        return await task_request(client, "SYNO.FileStation.Search", "list", taskid, version=2)
    except SynologyError as e:
        return {"error": e.code}


def _gone(reply: dict[str, Any]) -> bool:
    """DSM's answer for a Search task it no longer holds: finished, with no results list,
    no total and no error (the bare ``{"finished": true}``, #121)."""
    return bool(reply.get("finished")) and not ({"files", "total", "error"} & reply.keys())


def _kept(reply: dict[str, Any]) -> bool:
    """A record DSM 7.1 kept after an early stop and clean (#730): finished with no results,
    or error 600."""
    empty = reply.get("finished") is True and reply.get("files") == [] and reply.get("total") == 0
    return empty or reply.get("error") == 600


async def test_canceled_search_is_stopped_and_cleaned(
    nas_client: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mcp_synology.modules.filestation import search
    from mcp_synology.modules.filestation.helpers import task_request

    client = nas_client[0]

    async def run() -> None:
        await search.search_files(client, folder_path="/testshare", pattern="*")

    seen, answered = await _cancel_during_first_poll(search, "list", run, monkeypatch)
    # The cleanup ran to the end despite the cancellation: without the shield, the stop
    # request is canceled at its first await and neither is answered.
    assert "stop" in answered and "clean" in answered, answered
    # A cleaned task is gone: DSM answers a bare {"finished": true}. A task left uncleaned
    # lists whatever it had found, so a listing with files fails here: only that proves a
    # clean didn't happen. DSM 7.1 sometimes keeps the record of a task stopped and cleaned
    # within ~50 ms of its start (#730: 5 of 80 local runs at 0-50 ms, none at 200 ms or
    # later): `list` then answers {"files": [], "finished": true, "total": 0} (#390), or,
    # after ~5 s, error 600. A second `clean` removed it every time, so for those two shapes
    # the test sends one and then requires the bare answer.
    reply = await _search_list(client, seen[0])
    assert not reply.get("files"), reply
    if _kept(reply):
        await task_request(client, "SYNO.FileStation.Search", "clean", seen[0], version=2)
        reply = await _search_list(client, seen[0])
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
    assert "stop" in answered, answered
    with pytest.raises(SynologyError) as exc:
        await task_request(client, "SYNO.FileStation.DirSize", "status", seen[0])
    assert exc.value.code == 599
