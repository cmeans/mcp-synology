"""Shared helpers for Download Station tools."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from mcp_synology.core.errors import ErrorCode, SynologyError
from mcp_synology.core.formatting import (
    SCHEDULE_PLAN_LENGTH,
    error_response,
    format_size,
    weekly_plan_grid,
)
from mcp_synology.core.nas_paths import BIN_IS, bin_index, check_parts

if TYPE_CHECKING:
    from mcp_synology.core.client import DsmClient

# DSM Download Station task statuses. The v1, v2 and v3 Task APIs return these as strings
# (official DS Web API guide, Appendix A; verified live on DSM 7.2.2 / DS 4.1-5012 in #123),
# with one exception: `Task getinfo` for a list of IDs gives a string only to the first entry
# and an integer to the rest (`named_status`). The separate SYNO.DownloadStation2.Task API
# returns integers too, and nothing in this module reads status from it.
TASK_STATUSES: frozenset[str] = frozenset(
    {
        "waiting",
        "downloading",
        "paused",
        "finishing",
        "finished",
        "hash_checking",
        "seeding",
        "filehosting_waiting",
        "extracting",
        "error",
    }
)

# Operator-facing groupings used by list_downloads(status_filter=...).
# "downloading" is interpreted as "in-flight or waiting for a slot, but not
# paused / finished / error" — so transient pre-active states (waiting,
# filehosting_waiting) are bucketed there alongside actively-transferring
# states.
STATUS_GROUPS: dict[str, set[str]] = {
    "downloading": {
        "waiting",
        "downloading",
        "finishing",
        "hash_checking",
        "filehosting_waiting",
        "extracting",
    },
    "finished": {"finished", "seeding"},
    "paused": {"paused"},
    "error": {"error"},
}


def format_task_status(status: object, error_detail: object = None) -> str:
    """Render a DSM task status.

    Known status strings pass through. Anything else (an unrecognized string,
    or an int from an API shape this module doesn't consume) renders as
    ``unknown(<raw>)`` so the original value is preserved in diagnostic
    output; None renders as plain ``unknown``. ``error_detail`` is DSM's
    ``status_extra.error_detail`` (e.g. ``broken_link``), appended when set.
    """
    if status is None:
        text = "unknown"
    elif isinstance(status, str) and status in TASK_STATUSES:
        text = status
    else:
        text = f"unknown({status})"
    return f"{text} ({error_detail})" if error_detail else text


def task_error_detail(task: dict[str, Any]) -> object:
    """DSM's reason for an ``error`` task (``status_extra.error_detail``), or None."""
    extra = task.get("status_extra")
    return extra.get("error_detail") if isinstance(extra, dict) else None


# What `Task getinfo` gives after the first entry of a list, read beside a single read of each
# task on all four DSM versions (#545). Other statuses weren't produced, so they stay unknown.
_LISTED_STATUS: dict[int, str] = {1: "waiting", 2: "downloading", 3: "paused", 5: "finished"}


def named_status(task: dict[str, Any]) -> object:
    """A task's status as a string where it's known: `Task getinfo` for a list of IDs gives only
    the first entry a string. A failed task's integer varies with its reason (101 for
    ``broken_link``), and it has ``status_extra``. An integer not seen stays as it is, so a
    caller reports it as unknown."""
    status = task.get("status")
    if not isinstance(status, int) or isinstance(status, bool):
        return status
    if status in _LISTED_STATUS:
        return _LISTED_STATUS[status]
    return "error" if task_error_detail(task) else status


# Every tool argument that names a NAS folder. Each goes through `normalize_destination`
# (#510); a new one goes here, and tests/modules/downloadstation/test_paths.py fails until
# it does.
DESTINATION_PARAMS: dict[str, str] = {
    "create_download": "destination",
    "edit_download": "destination",
    "set_download_config": "default_destination",
}

_DESTINATION_ADVICE = "Write the path out in full from the shared folder, e.g. 'video/Torrents'."

# What a destination inside a recycle bin leaves undone, per operation (#880).
_NOT_DONE = {
    "Create download": "No download was created.",
    "Edit download": "No download was changed.",
    "Set download config": "The settings weren't changed.",
}

# Every Download Station tool that takes task IDs, and the parameter that holds them: each
# checks them with `refuse_bad_task_ids` before any request (#872).
TASK_ID_PARAMS: dict[str, str] = {
    "get_download_info": "task_ids",
    "delete_download": "task_ids",
    "pause_download": "task_ids",
    "resume_download": "task_ids",
    "edit_download": "task_ids",
}


def refuse_bad_task_ids(
    task_ids: list[str], *, operation: str, param: str = "task_ids", writes: bool = True
) -> None:
    """Refuse an empty list, or a task ID that is empty or holds a comma or whitespace (#872).

    DSM reads ``id`` as a comma-separated list, so one ID holding a comma (``dbid_1,dbid_2``)
    acted on two tasks, one the caller never named, and the reply counted "2 of 1". A task ID
    (``dbid_…``) never holds a comma or whitespace.
    """
    if not task_ids:
        error_response(
            ErrorCode.INVALID_PARAMETER,
            f"{operation} failed: {param} list is empty.",
            retryable=False,
            param=param,
            value=task_ids,
            suggestion="Pass at least one task id from list_downloads.",
        )
    for task_id in task_ids:
        if not task_id:
            problem = "is empty"
        elif "," in task_id:
            problem = (
                "holds a comma, which no task ID does. DSM reads a comma as separating IDs, "
                "so it could reach a task that wasn't named"
            )
        elif any(c.isspace() for c in task_id):
            # DSM trims ASCII whitespace (vdsm DSM 7.2.2: 'dbid_1 ' reached dbid_1) and answers
            # 101 to other spaces: refused so an ID is taken exactly (pre-QA r1 on #872).
            problem = "holds whitespace, which no task ID does"
        else:
            continue
        nothing = " Nothing was changed." if writes else ""
        error_response(
            ErrorCode.INVALID_PARAMETER,
            f"{operation} refused: task ID {task_id!r} {problem}.{nothing}",
            retryable=False,
            param=param,
            value=task_id,
            suggestion=(
                "Give each task ID as its own list item, exactly as list_downloads shows it "
                "(dbid_…)."
            ),
        )


def normalize_destination(destination: str, *, operation: str, param: str = "destination") -> str:
    """Make a destination share-relative, as Download Station requires.

    File Station shows paths as ``/share/...``; DS rejects that form (DSM 403
    "Destination doesn't exist" on create, error 100 on edit), so the ``/`` at either end is
    dropped. Otherwise the path is taken exactly, by the shared part rules (#510):
    `check_parts` drops only whitespace before a leading ``/`` and refuses a NUL (DSM cuts
    the path there: a task created or edited into ``x/foo<NUL>y`` went to ``x/foo``), an
    empty part (``//``) and a ``.`` or ``..`` part, padded too (#449). DS reaches a folder
    whose name starts or ends with whitespace exactly (``x/foo `` and ``x/ foo`` are
    folders beside ``x/foo``; vdsm DSM 7.1, 7.2.2, 7.3.2 and 7.4.1), so stripping sent a
    task to another folder. (``Task.edit`` and ``Info.setserverconfig`` reach it too: the
    client sends their spaces as ``%20``, `_reads_plus_literally`.) ``param`` names the
    caller's argument in errors.

    A destination inside a recycle bin, or a bin itself, is refused as File Station's are
    (#870, #880, `bin_index`): what lands there doesn't show where it was meant to go and
    can go when the bin is emptied, and a default destination there would send every later
    download into it.
    """
    relative = check_parts(destination, param, _DESTINATION_ADVICE)[1:]
    if not relative:
        error_response(
            ErrorCode.INVALID_PARAMETER,
            f"{operation} failed: {param} {destination!r} names no shared folder.",
            retryable=False,
            param=param,
            value=destination,
            suggestion="Pass a share-relative path such as 'video/Torrents'.",
        )
    if bin_index(relative.split("/")) is not None:
        error_response(
            ErrorCode.INVALID_PARAMETER,
            f"{operation} refused: {param} {destination!r} is inside a recycle bin. "
            f"{_NOT_DONE.get(operation, 'Nothing was changed.')}",
            retryable=False,
            param=param,
            value=destination,
            suggestion=f"Give a {param} outside the bin. {BIN_IS}",
        )
    return relative


def task_size_unknown(total: int, downloaded: int, status: object) -> bool:
    """Whether a task's size of 0 means DSM doesn't know the size yet (#345).

    DSM reports 0 while the size is unknown, e.g. an HTTP download whose server sends
    no size (seen on DSM 7.1.1 at 70.1 MiB downloaded). Only a finished (or seeding)
    task with nothing downloaded is taken to be a real 0-byte download.
    """
    if total > 0:
        return False
    return downloaded > 0 or status not in STATUS_GROUPS["finished"]


def format_task_size(total: int, downloaded: int, status: object) -> str:
    """Render a task's size, or ``unknown`` when DSM's 0 means it isn't known (#345)."""
    return "unknown" if task_size_unknown(total, downloaded, status) else format_size(total)


def format_transfer_progress(downloaded: int, total: int, *, size_unknown: bool = False) -> str:
    """Render ``<downloaded> / <total> (<percent>%)``.

    When ``total == 0`` percent is shown as an em dash. When DSM reports
    ``downloaded > total`` (occasionally happens with seed-after-finish),
    percent is clamped to 100. With ``size_unknown`` (see ``task_size_unknown``)
    it renders ``<downloaded> downloaded (size unknown)`` instead.
    """
    down_str = format_size(downloaded)
    if size_unknown:
        return f"{down_str} downloaded (size unknown)"
    total_str = format_size(total)
    if total <= 0:
        return f"{down_str} / {total_str} (—)"
    pct = min(100, int(downloaded * 100 / total))
    return f"{down_str} / {total_str} ({pct}%)"


def format_speed(bytes_per_sec: int) -> str:
    """Render a B/s rate; non-positive values display as an em dash."""
    if bytes_per_sec <= 0:
        return "—"
    return f"{format_size(bytes_per_sec)}/s"


def format_eta(downloaded: int, total: int, speed: int) -> str:
    """Render an estimated time-to-completion string.

    Returns an em dash when the ETA is undefined (zero/negative speed, or
    downloaded already at-or-past total — including DSM's occasional
    seed-after-finish overshoot). Otherwise renders one of:

    - ``Ns`` for under one minute
    - ``Nm`` for under one hour
    - ``NhMm`` for under one day
    - ``NdMh`` for one day or more
    """
    if speed <= 0 or total <= downloaded:
        return "—"
    remaining = total - downloaded
    seconds = remaining // speed
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m"
    if seconds < 86400:
        return f"{seconds // 3600}h{(seconds % 3600) // 60}m"
    return f"{seconds // 86400}d{(seconds % 86400) // 3600}h"


# Weekly plan format, verified from DSM's own SYNO.ux.ScheduleTable widget
# (#123): day-major Sun..Sat, 24 chars per day, one char per hour.
_VALID_PLAN_CHARS = frozenset("012")

_CELL_GLYPHS: dict[str, str] = {
    "0": ".",  # no download
    "1": "#",  # full speed
    "2": "~",  # limited (alt speed)
}


def schedule_plan_problem(plan: str) -> str | None:
    """Describe why ``plan`` is not a valid weekly plan, or None if it is.

    DS2 ``Settings.Scheduler.set`` stores whatever it is given (no server-side
    validation), so this client-side check is the only guard on writes.
    """
    if len(plan) != SCHEDULE_PLAN_LENGTH:
        return (
            f"schedule_plan must be {SCHEDULE_PLAN_LENGTH} chars "
            f"(7 days × 24 hours), got {len(plan)}"
        )
    bad = sorted(set(plan) - _VALID_PLAN_CHARS)
    if bad:
        shown = ", ".join(repr(ch) for ch in bad)
        return (
            f"schedule_plan may only contain '0' (no download), '1' (full speed) "
            f"or '2' (limited); found {shown}"
        )
    return None


def format_schedule_grid(plan: str) -> str:
    """Render a Download Station weekly plan as a 7 × 24 text grid.

    '0' = no download, '1' = full speed, '2' = limited (alt speed). A malformed
    stored plan is rendered rather than rejected (see ``core.formatting``),
    because other clients can store anything and a read must never fail on it.
    """
    return weekly_plan_grid(
        plan,
        _CELL_GLYPHS,
        "Legend: # = full speed   ~ = limited (alt speed)   . = no download",
    )


async def ds_is_manager(client: DsmClient) -> bool | None:
    """Whether the session's user is a Download Station manager.

    From ``SYNO.DownloadStation.Info.getinfo``'s ``is_manager``. Non-managers
    get a sanitized per-user view of the global config, only see their own
    tasks, and have global config writes silently ignored (#123). Returns
    None when it can't be determined (API absent, call failed), so callers
    fall back to their pre-#123 behavior rather than failing.
    """
    if "SYNO.DownloadStation.Info" not in client.apis:
        return None
    try:
        data = await client.request("SYNO.DownloadStation.Info", "getinfo", version=1)
    except SynologyError:
        return None
    value = data.get("is_manager")
    return value if isinstance(value, bool) else None
