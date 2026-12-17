"""``file_task``: lists the tasks running, or answers for one by its handle."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal

from mcp_synology.core.display import shown, shown_beside
from mcp_synology.core.errors import ErrorCode, SynologyError
from mcp_synology.core.formatting import (
    error_response,
    format_table,
    format_timestamp,
    path_list,
    synology_error_response,
)
from mcp_synology.modules.filestation.tasks.follow_up import TaskFollowUp
from mcp_synology.modules.filestation.tasks.progress import progress_text, taskid_started
from mcp_synology.modules.filestation.tasks.records import Handle, TaskRecords, parse_handle
from mcp_synology.modules.filestation.tasks.running import _list_running
from mcp_synology.modules.filestation.tasks.stopping import TaskStop

if TYPE_CHECKING:
    from mcp_synology.core.client import DsmClient

_UNAVAILABLE_CODES = (102, 103, 104)


async def _list_reply(client: DsmClient, records: TaskRecords) -> str:
    try:
        tasks = await _list_running(client)
    except SynologyError as e:
        if e.code in _UNAVAILABLE_CODES:
            return (
                "Listing running tasks isn't available on this DSM version. Use the handle "
                "from the delete, copy, move or restore reply to check on a task."
            )
        synology_error_response("List running tasks", e)
    if not tasks:
        return "No File Station delete, copy or move tasks are running for this user."
    rows = []
    for task in tasks:
        start = taskid_started(task.handle.taskid)
        started = format_timestamp(start) if start is not None else "unknown"
        to = f" -> {shown(task.dest)}/" if task.dest and task.handle.kind != "delete" else ""
        rows.append(
            [
                f"`{task.handle}`",
                task.handle.kind,
                ", ".join(map(shown, task.paths)) + to,
                started,
                progress_text(task.task) + _stop_note(records, task.handle, task.task),
            ]
        )
    return format_table(
        ["Handle", "Operation", "Path(s)", "Started", "Progress"],
        rows,
        title=f"Running File Station tasks ({len(rows)})",
    )


def _stop_note(records: TaskRecords, handle: Handle, status: dict[str, Any] | None = None) -> str:
    """A list row's note for a task a stop was sent to, unconfirmed (#657). ``status``: the
    task's status in the list, so the row says what a status call would."""
    record = records.get(handle)
    if record is None or record.stop is None:
        return ""
    sent = f"; stop sent {format_timestamp(record.stop.sent)}"
    if records.stop_verdict(record, status) != "pending":
        return f"{sent}, doesn't look like it took effect"
    return f"{sent}, not confirmed yet"


async def file_task(
    client: DsmClient,
    *,
    records: TaskRecords,
    handle: str | None = None,
    action: Literal["status", "stop"] = "status",
) -> str:
    """List, follow up on, or stop a handed-off delete/copy/move/restore (#245).

    Without a handle: this user's running Delete/CopyMove tasks. With one: its
    progress or final result (``status``), or stop it (``stop``). The handle is
    validated before any DSM call; its prefix picks the API. ``stop`` without a handle
    is ``invalid_parameter`` (it never lists or stops anything). ``stop`` reads the status
    first and stops only a task that is still running, one DSM keeps answering 599 for, or one
    whose status read gets no answer, a 500/502/503/504 or unreadable data (#643), the last
    two unconfirmed (never after a failed re-login, QA r1 on #847):
    CopyMove ``stop`` answers success for any taskid, so its answer alone can't say whether
    anything was stopped.
    """
    if action == "stop" and (handle is None or not handle.strip()):
        error_response(
            ErrorCode.INVALID_PARAMETER,
            "Stopping needs a handle; nothing was stopped.",
            retryable=False,
            param="handle",
            value=handle,
            suggestion=(
                "Call file_task without a handle to list the running operations and their "
                'handles, then call it again with the handle and action="stop".'
            ),
        )
    if handle is None:
        return await _list_reply(client, records)
    parsed = parse_handle(handle)
    record = records.get(parsed)
    paths = record.paths if record is not None else []
    # A task of several paths is named by its count, and its paths listed last, one a line
    # (#693), so no separator inside a name can read as another path.
    many = len(paths) > 1
    what = (
        f"{len(paths)} items (listed last)"
        if many
        # Its lost-task line puts ": " after it (pre-QA r2 on #706).
        else shown_beside(paths[0], ": ")
        if paths
        else f"`{parsed}`"
    )
    task = (TaskStop if action == "stop" else TaskFollowUp)(client, records, parsed, record, what)
    reply = await task.reply()
    if many:
        reply = f"{reply}\n{path_list('Its items', [shown(p) for p in paths])}"
    return reply
