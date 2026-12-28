"""share_snapshot, delete_snapshots, set_snapshot_schedule: change a shared folder's snapshots.

Phase 2, part 1 (#1024), written from captures on all four vdsm versions
(docs/specs/storage-module-spec.md, tools 12-14). What DSM doesn't check, these tools do:
``set`` on a snapshot that doesn't exist and ``get_schedule`` on a share that doesn't exist
both answer success, ``set_schedule`` stores hour 25 as given, and ``set_schedule`` with
``task_id`` -1 adds a Task Scheduler task each time and leaves the old one enabled.
"""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any

import httpx

from mcp_synology.core.dsm_values import dsm_str
from mcp_synology.core.errors import ErrorCode
from mcp_synology.core.formatting import error_response, forges, format_key_value
from mcp_synology.modules.storage.helpers import NOT_SENT, call, yes_no
from mcp_synology.modules.storage.snapshots import (
    find_share,
    require_snapshot_api,
    schedule_text,
    shares,
    snapshot_time,
    snapshots_of,
)

if TYPE_CHECKING:
    from mcp_synology.core.client import DsmClient

_SNAPSHOT = "SYNO.Core.Share.Snapshot"
ACTIONS = ("create", "edit")
# DSM's own UI allows 2 s a snapshot for a delete; a call ends well inside a client's 60 s.
MAX_DELETE = 20
# Admin Center's choices for a repeating schedule (admin_center.js, MinInterval and
# HourInterval).
REPEAT_MINUTES = (5, 15, 30)
REPEAT_HOURS = (1, 2, 3, 4, 6, 8, 12)
REPEATS = (
    "none",
    *(f"{m}m" for m in REPEAT_MINUTES),
    *(f"{h}h" for h in REPEAT_HOURS),
)
# week_name is DSM's day numbers, Sunday first: "0,6" next ran on a Saturday.
DAYS = ("sun", "mon", "tue", "wed", "thu", "fri", "sat")
_TIME = re.compile(r"(\d{1,2}):(\d{2})")
# create answers 3300 when a snapshot of the shared folder was taken in the same second
# (a snapshot's name is its time to the second): captured on all four versions.
_SAME_SECOND = {
    3300: (
        "DSM refused the snapshot. It answers this when a snapshot of this shared folder was "
        "taken in the same second.",
        "Wait a second, then try again.",
        True,
    )
}


def _invalid(operation: str, message: str, param: str, value: object, suggestion: str) -> None:
    error_response(
        ErrorCode.INVALID_PARAMETER,
        f"{operation} failed: {message}",
        retryable=False,
        param=param,
        value=value,
        suggestion=suggestion,
    )


def _check_description(operation: str, description: str | None) -> None:
    # `description` is free text in every module (Photos' may hold a line break), so the
    # server's own check skips it. DSM keeps only what comes before a line break ("a\nb" is
    # stored as "a"), and a reply would show the others escaped: all are refused here, and the
    # value isn't echoed.
    if description is not None and forges(description):
        error_response(
            ErrorCode.INVALID_PARAMETER,
            f"{operation} failed: the description has a line break, control character, line "
            "or paragraph separator, bidi control or tag character. DSM keeps only the text "
            "before a line break, and the others can't be shown as they are.",
            retryable=False,
            param="description",
            suggestion="Pass the description on one line, without such characters.",
        )


def _row(name: str, snaps: list[dict[str, Any]]) -> dict[str, Any] | None:
    return next((x for x in snaps if str(x.get("time")) == name), None)


def _described(snap: dict[str, Any]) -> list[tuple[str, str]]:
    name = str(snap.get("time"))
    pairs = [
        ("Name", name),
        ("Taken", snapshot_time(name)),
        ("Description", str(snap.get("desc") or "—")),
        ("Locked", yes_no(snap.get("lock"))),
    ]
    if "worm_lock" in snap:
        pairs.append(("Immutable", yes_no(snap.get("worm_lock"))))
    return pairs


async def _setup(client: DsmClient, operation: str, share: str) -> tuple[str, int]:
    version = require_snapshot_api(client, operation)
    return find_share(operation, share, await shares(client, operation)), version


def _missing_snapshot(operation: str, share: str, snapshot: str) -> None:
    error_response(
        ErrorCode.NOT_FOUND,
        f"{operation} failed: {share} has no snapshot {snapshot!r}.",
        retryable=False,
        param="snapshot",
        value=snapshot,
        suggestion=f"list_snapshots share={share} lists its snapshots by name.",
    )


# --- share_snapshot ---------------------------------------------------------------


async def share_snapshot(
    client: DsmClient,
    action: str,
    share: str,
    snapshot: str | None = None,
    description: str | None = None,
    lock: bool | None = None,
) -> str:
    """Take a snapshot of a shared folder, or change one's description or lock."""
    operation = "Snapshot" if action == "create" else "Edit snapshot"
    if action not in ACTIONS:
        _invalid(
            "Snapshot",
            f"action must be one of {', '.join(ACTIONS)}.",
            "action",
            action,
            "Use create to take a snapshot, or edit to change one.",
        )
    _check_description(operation, description)
    if action == "create":
        if snapshot is not None:
            _invalid(
                operation,
                "create takes no snapshot name: DSM names the snapshot by its time.",
                "snapshot",
                snapshot,
                "Leave snapshot out, or use action=edit to change that snapshot.",
            )
        return await _create(client, operation, share, description or "", bool(lock))
    if not snapshot:
        _invalid(
            operation,
            "edit needs the snapshot's name.",
            "snapshot",
            snapshot,
            "Pass a name list_snapshots shows (GMT+00-2026.10.28-15.04.00).",
        )
    if description is None and lock is None:
        _invalid(
            operation,
            "nothing to change: pass description, lock or both.",
            "description",
            None,
            "Pass the new description, or lock=true or lock=false.",
        )
    return await _edit(client, operation, share, str(snapshot), description, lock)


async def _create(
    client: DsmClient, operation: str, share: str, description: str, lock: bool
) -> str:
    name, version = await _setup(client, operation, share)
    # lock is always sent: DSM's default, with no lock given, is a locked snapshot.
    snapinfo = json.dumps({"desc": description, "lock": lock})
    try:
        taken = await call(
            client,
            operation,
            _SNAPSHOT,
            "create",
            {"name": dsm_str(name), "snapinfo": snapinfo},
            known=_SAME_SECOND,
        )
    except httpx.TransportError as e:
        if isinstance(e, NOT_SENT):
            raise  # never reached DSM: nothing was taken
        # Sent again blindly, a create that did happen takes a second snapshot.
        error_response(
            ErrorCode.TIMEOUT,
            f"{operation} failed: DSM didn't answer ({type(e).__name__}), so whether the "
            f"snapshot of {name} was taken isn't known.",
            retryable=False,
            suggestion=f"list_snapshots share={name} shows whether it was, before trying again.",
        )
    snap = _row(str(taken), await snapshots_of(client, operation, name, version))
    if snap is None:
        return (
            f"DSM took snapshot {taken} of {name}, but its list doesn't show it yet: "
            f"list_snapshots share={name} shows it once it does."
        )
    return format_key_value(_described(snap), title=f"Took a snapshot of {name}")


async def _edit(
    client: DsmClient,
    operation: str,
    share: str,
    snapshot: str,
    description: str | None,
    lock: bool | None,
) -> str:
    name, version = await _setup(client, operation, share)
    # set answers success for a snapshot that doesn't exist, and changes nothing.
    before = _row(snapshot, await snapshots_of(client, operation, name, version))
    if before is None:
        _missing_snapshot(operation, name, snapshot)
        raise AssertionError  # _missing_snapshot raises
    change: dict[str, Any] = {}  # DSM keeps what isn't sent
    if description is not None:
        change["desc"] = description
    if lock is not None:
        change["lock"] = lock
    await call(
        client,
        operation,
        _SNAPSHOT,
        "set",
        {"name": dsm_str(name), "snapshot": dsm_str(snapshot), "snapinfo": json.dumps(change)},
    )
    after = _row(snapshot, await snapshots_of(client, operation, name, version))
    if after is None:
        return f"DSM changed snapshot {snapshot} of {name}, but its list no longer shows it."
    return format_key_value(_described(after), title=f"Changed snapshot {snapshot} of {name}")


# --- delete_snapshots ---------------------------------------------------------------


async def delete_snapshots(
    client: DsmClient, share: str, snapshots: list[str], include_locked: bool = False
) -> str:
    """Delete snapshots of a shared folder by name; locked ones only with include_locked."""
    operation = "Delete snapshots"
    wanted = list(dict.fromkeys(snapshots))
    if not wanted or len(wanted) > MAX_DELETE:
        _invalid(
            operation,
            f"pass 1 to {MAX_DELETE} snapshot names.",
            "snapshots",
            len(wanted),
            "Pass names list_snapshots shows; delete more in further calls.",
        )
    name, version = await _setup(client, operation, share)
    snaps = await snapshots_of(client, operation, name, version)
    rows = {str(x.get("time")): x for x in snaps}
    missing = [w for w in wanted if w not in rows]
    if missing:
        error_response(
            ErrorCode.NOT_FOUND,
            f"{operation} failed: {name} has no snapshot named {', '.join(missing)}. "
            "Nothing was deleted.",
            retryable=False,
            param="snapshots",
            value=missing,
            suggestion=f"list_snapshots share={name} lists its snapshots by name.",
        )
    locked = [w for w in wanted if rows[w].get("lock")]
    if locked and not include_locked:
        _invalid(
            operation,
            f"{', '.join(locked)} {'is' if len(locked) == 1 else 'are'} locked. Someone locked "
            "it to keep it, so it isn't deleted without include_locked=true. Nothing was "
            "deleted.",
            "include_locked",
            False,
            "Ask the user before deleting a locked snapshot; then pass include_locked=true.",
        )
    reply = await call(
        client,
        operation,
        _SNAPSHOT,
        "delete",
        {"name": dsm_str(name), "snapshots": json.dumps(wanted)},
    )
    left = {str(x.get("time")) for x in await snapshots_of(client, operation, name, version)}
    return _deleted_text(name, wanted, locked, _refused(reply), left)


def _refused(reply: Any) -> dict[str, object]:
    """DSM's per-snapshot errors: [{"<name>": 3351}] (3300 on DSM 7.1 and 7.2.2)."""
    out: dict[str, object] = {}
    for item in reply if isinstance(reply, list) else []:
        if isinstance(item, dict):
            out.update({str(k): v for k, v in item.items()})
    return out


def _deleted_text(
    share: str,
    wanted: list[str],
    locked: list[str],
    refused: dict[str, object],
    left: set[str],
) -> str:
    gone = [w for w in wanted if w not in left]
    kept = [w for w in wanted if w in left]
    lines = []
    if gone:
        lines.append(f"Deleted {len(gone)} snapshot{'s' if len(gone) != 1 else ''} of {share}:")
        lines.extend(
            f"  {w} (taken {snapshot_time(w)}){', was locked' if w in locked else ''}" for w in gone
        )
    if kept:
        lines.append("Still there after the delete:")
        lines.extend(
            f"  {w}" + (f" (DSM error {refused[w]})" if w in refused else "") for w in kept
        )
    return "\n".join(lines)


# --- set_snapshot_schedule ------------------------------------------------------------


def _hour_minute(operation: str, value: str) -> tuple[int, int]:
    m = _TIME.fullmatch(value.strip())
    hour, minute = (int(m.group(1)), int(m.group(2))) if m else (-1, -1)
    # DSM stores hour 25 or minute 75 as given, and the task never runs then.
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        _invalid(
            operation,
            f"start_time must be HH:MM, 00:00 to 23:59 (got {value!r}).",
            "start_time",
            value,
            "Pass the time in the NAS's 24-hour clock, such as 02:30.",
        )
    return hour, minute


def _week(operation: str, days: list[str]) -> str:
    try:
        numbers = sorted({DAYS.index(d.strip().casefold()[:3]) for d in days})
    except ValueError:
        numbers = []
    if not numbers:
        _invalid(
            operation,
            f"days must name days of the week: {', '.join(DAYS)} (got {days!r}).",
            "days",
            days,
            'Pass days such as ["mon", "wed", "fri"], or leave days out for every day.',
        )
    return ",".join(str(n) for n in numbers)


def _repeat(operation: str, repeat: str) -> tuple[int, int]:
    """(repeat_hour, repeat_min) for DSM."""
    value = repeat.strip().casefold()
    if value not in REPEATS:
        _invalid(
            operation,
            f"repeat must be one of {', '.join(REPEATS)} (got {repeat!r}).",
            "repeat",
            repeat,
            "Use none for once a day, or one of the intervals listed.",
        )
    if value == "none":
        return 0, 0
    number = int(value[:-1])
    return (number, 0) if value.endswith("h") else (0, number)


def _new_schedule(
    operation: str,
    current: dict[str, Any],
    days: list[str] | None,
    start_time: str | None,
    repeat: str | None,
    until_hour: int | None,
) -> dict[str, Any]:
    """The schedule DSM has, with what was passed changed. Only what's passed changes."""
    sched = dict(current)
    if days is not None:
        sched["week_name"] = _week(operation, days)
    if start_time is not None:
        sched["hour"], sched["min"] = _hour_minute(operation, start_time)
    if repeat is not None:
        sched["repeat_hour"], sched["repeat_min"] = _repeat(operation, repeat)
    repeating = bool(sched.get("repeat_hour") or sched.get("repeat_min"))
    if until_hour is not None:
        hour = int(sched.get("hour") or 0)
        if not repeating or not (hour <= until_hour <= 23) or isinstance(until_hour, bool):
            _invalid(
                operation,
                f"until_hour must be from the start hour ({hour}) to 23, with a repeat.",
                "until_hour",
                until_hour,
                "Pass until_hour only with repeat, as the hour of the last snapshot of the day.",
            )
        sched["last_work_hour"] = until_hour
    elif not repeating:
        sched["last_work_hour"] = sched.get("hour", 0)
    elif int(sched.get("last_work_hour") or 0) < int(sched.get("hour") or 0):
        sched["last_work_hour"] = 23  # a repeat runs to the end of the day unless told
    return sched


async def set_snapshot_schedule(
    client: DsmClient,
    share: str,
    enabled: bool,
    days: list[str] | None = None,
    start_time: str | None = None,
    repeat: str | None = None,
    until_hour: int | None = None,
) -> str:
    """Turn a shared folder's snapshot schedule on or off, or change when it runs."""
    operation = "Set snapshot schedule"
    name, _ = await _setup(client, operation, share)
    # Read first: its task_id. Sending -1 when the share has a task adds another and
    # leaves the old one running, one that DSM 7.2.2 and later won't let the user delete.
    current = await call(client, operation, _SNAPSHOT, "get_schedule", {"name": dsm_str(name)})
    if not isinstance(current, dict) or "task_id" not in current:
        error_response(
            ErrorCode.DSM_ERROR,
            f"{operation} failed: DSM's reply to get_schedule for {name} has no task_id.",
            retryable=False,
            suggestion="Check Snapshot Replication in DSM (Package Center), then try again.",
        )
    sched = _new_schedule(
        operation, dict(current.get("schedule") or {}), days, start_time, repeat, until_hour
    )
    await call(
        client,
        operation,
        _SNAPSHOT,
        "set_schedule",
        {
            "name": dsm_str(name),
            "enable_snapshot_schedule": json.dumps(bool(enabled)),
            "schedule": json.dumps(sched),
            "task_id": json.dumps(current["task_id"]),
        },
    )
    after = await call(client, operation, _SNAPSHOT, "get_schedule", {"name": dsm_str(name)})
    return format_key_value(schedule_text(after), title=f"Snapshot schedule of {name}")
