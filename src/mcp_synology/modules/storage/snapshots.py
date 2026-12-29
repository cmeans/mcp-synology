"""list_snapshots: a shared folder's snapshots, or every folder's count."""

from __future__ import annotations

import asyncio
import re
from datetime import UTC, datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any

from mcp_synology.core.dsm_values import as_dict, dsm_str
from mcp_synology.core.errors import ErrorCode, SynologyError
from mcp_synology.core.formatting import error_response, format_key_value, format_table, notes_block
from mcp_synology.core.paging import check_range
from mcp_synology.modules.storage.helpers import (
    Sections,
    call,
    json_list,
    not_found,
    value_text,
    yes_no,
)

if TYPE_CHECKING:
    from mcp_synology.core.client import DsmClient

OPERATION = "List snapshots"
_SNAPSHOT = "SYNO.Core.Share.Snapshot"
_SHARE_ADDITIONAL = json_list(["vol_path", "enable_snapshot", "snapshot_count"])
_SNAPSHOT_ADDITIONAL = json_list(["desc", "lock", "worm_lock", "schedule_snapshot"])
_KNOWN = {"time", "desc", "lock", "worm_lock", "schedule_snapshot"}
PACKAGE = "SYNO.Core.Package"
PACKAGE_PARAMS = {"additional": json_list(["status"])}
# The packages a snapshot schedule's task needs running, with the names Package Center shows.
_SCHEDULE_NEEDS = (("SnapshotReplication", "Snapshot Replication"), ("ScsiTarget", "SAN Manager"))


def replication_problem(reply: Any) -> str | None:
    """Why a share's snapshot schedule takes no snapshots, from Package ``list`` v2, or None.

    DSM stores a schedule without Snapshot Replication and shows it on, but the task it runs
    (``synosnapschedtask.sh``) exits unless Snapshot Replication and SAN Manager
    (``ScsiTarget``, one of its dependencies) are both enabled. On vdsm 7.1 our schedule took
    no snapshot with only Replication Service installed, and fired once Snapshot Replication
    was (2026-12-28); a real DSM 7.1.1 without it took none either."""
    status = {
        p.get("id"): as_dict(p.get("additional")).get("status")
        for p in as_dict(reply).get("packages") or []
        if isinstance(p, dict)
    }
    for package, name in _SCHEDULE_NEEDS:
        if package not in status:
            return f"{name} isn't installed"
        if status[package] != "running":
            return f"{name} isn't running"
    return None


# "GMT+00-2026.10.28-15.04.00": DSM names a snapshot by its time, with the UTC offset.
_NAME = re.compile(
    r"GMT([+-])(\d{2}):?(\d{2})?-(\d{4})\.(\d{2})\.(\d{2})-(\d{2})\.(\d{2})\.(\d{2})"
)


def snapshot_time(name: str) -> str:
    m = _NAME.fullmatch(name)
    if not m:
        return name
    sign, oh, om, *parts = m.groups()
    year, month, day, hour, minute, second = (int(p) for p in parts)
    try:
        offset = timedelta(hours=int(oh), minutes=int(om or 0)) * (1 if sign == "+" else -1)
        local = datetime(year, month, day, hour, minute, second, tzinfo=timezone(offset))
    except ValueError:  # the shape of a time, not a real one (month 13, offset 25 h)
        return name
    return local.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")


def require_snapshot_api(client: DsmClient, operation: str = OPERATION) -> int:
    if _SNAPSHOT not in client.apis:
        error_response(
            ErrorCode.API_NOT_FOUND,
            f"{operation} failed: snapshots need the Snapshot Replication package.",
            retryable=False,
            suggestion=(
                "Install Snapshot Replication from Package Center, then restart mcp-synology: "
                "it reads the NAS's list of APIs when it starts."
            ),
        )
    # v1 answers an empty list even when the share has snapshots; v2 lists them. Pinned to
    # exactly v2, the version verified on all four DSM versions.
    try:
        return client.apis.negotiate_version(_SNAPSHOT, min_version=2, max_version=2)
    except SynologyError:
        error_response(
            ErrorCode.NOT_SUPPORTED,
            f"{operation} failed: this NAS's Snapshot Replication doesn't offer the snapshot "
            "list (version 2) these tools need.",
            retryable=False,
            suggestion=(
                "Update Snapshot Replication (and DSM) on the NAS, then restart mcp-synology: "
                "it reads the NAS's list of APIs when it starts."
            ),
        )


async def shares(client: DsmClient, operation: str = OPERATION) -> list[dict[str, Any]]:
    data = await call(
        client, operation, "SYNO.Core.Share", "list", {"additional": _SHARE_ADDITIONAL}
    )
    return [s for s in (data or {}).get("shares") or [] if isinstance(s, dict)]


def find_share(operation: str, share: str, all_shares: list[dict[str, Any]]) -> str:
    """DSM's own spelling of the shared folder ``share`` names, in any case; not_found if none."""
    wanted = share.strip().strip("/").casefold()
    match = next((s for s in all_shares if str(s.get("name")).casefold() == wanted), None)
    if match is None:
        not_found(
            operation, "shared folder", "share", share, [str(s.get("name")) for s in all_shares]
        )
        raise AssertionError  # not_found raises
    return str(match.get("name"))


async def snapshots_of(
    client: DsmClient, operation: str, name: str, version: int
) -> list[dict[str, Any]]:
    """Every snapshot of the shared folder ``name`` (DSM's spelling), as DSM lists them."""
    reply = await call(client, operation, _SNAPSHOT, "list", list_params(name), version=version)
    return snapshot_rows(reply)


def list_params(name: str) -> dict[str, Any]:
    return {"name": dsm_str(name), "additional": _SNAPSHOT_ADDITIONAL, "offset": 0, "limit": -1}


def snapshot_rows(reply: Any) -> list[dict[str, Any]]:
    return [x for x in (reply or {}).get("snapshots") or [] if isinstance(x, dict)]


def schedule_text(reply: Any, problem: str | None = None) -> list[tuple[str, str]]:
    """``problem`` is ``replication_problem``'s answer, for a schedule that's on."""
    if not isinstance(reply, dict):
        return []
    if not reply.get("enable_snapshot_schedule"):
        return [("Schedule", "off")]
    sched = reply.get("schedule") or {}
    on = f"on, next {sched.get('next_trigger_time') or '—'} (NAS time)"
    if problem:
        on += f", but it takes no snapshots: {problem} on this NAS"
    pairs = [("Schedule", on)]
    pairs.extend((f"  {k}", value_text(v)) for k, v in sched.items() if k != "next_trigger_time")
    return pairs


async def _schedule(client: DsmClient, optional: Sections, name: str) -> Any:
    return await optional.get(
        client, f"{name} schedule", _SNAPSHOT, "get_schedule", {"name": dsm_str(name)}
    )


async def _replication(client: DsmClient, optional: Sections, schedules: list[Any]) -> str | None:
    """Why the schedules that are on take no snapshots; asked only when one is on."""
    if not any(isinstance(s, dict) and s.get("enable_snapshot_schedule") for s in schedules):
        return None
    reply = await optional.get(
        client, "Snapshot Replication's status", PACKAGE, "list", PACKAGE_PARAMS, version=2
    )
    return None if reply is None else replication_problem(reply)


async def list_snapshots(
    client: DsmClient, share: str | None = None, offset: int = 0, limit: int = 50
) -> str:
    check_range(OPERATION, "offset", offset, 0, None)
    check_range(OPERATION, "limit", limit, 1, 500)
    version = require_snapshot_api(client)
    all_shares = await shares(client)
    optional = Sections(OPERATION)

    if not share:
        # One get_schedule per share: a few at a time, so a NAS with many shares answers
        # well inside a client's time limit.
        limit_calls = asyncio.Semaphore(4)

        async def schedule(name: str) -> Any:
            async with limit_calls:
                return await _schedule(client, optional, name)

        shown = all_shares[offset : offset + limit]
        if not all_shares:
            return "No shared folders."
        if not shown:
            return f"No shared folders at offset {offset} (there are {len(all_shares)})."
        names = [str(s.get("name")) for s in shown]
        schedules = await asyncio.gather(*(schedule(n) for n in names))
        problem = await _replication(client, optional, schedules)
        rows = []
        for s, name, sched in zip(shown, names, schedules, strict=True):
            count = as_dict(s.get("snapshot_info")).get("snapshot_count", "—")
            on = (
                "—"
                if not isinstance(sched, dict)
                else yes_no(sched.get("enable_snapshot_schedule"))
            )
            rows.append([name, str(s.get("vol_path") or "—"), str(count), on])
        table = format_table(
            ["Shared folder", "Volume", "Snapshots", "Schedule on"],
            rows,
            title="Snapshots per shared folder",
        )
        table += f"\n\nNo schedule takes snapshots: {problem} on this NAS." if problem else ""
        if offset + limit < len(all_shares):
            table += (
                f"\n\nShowing {offset + 1}–{offset + len(shown)} of {len(all_shares)} shared "
                f"folders. Use offset={offset + limit} for more."
            )
        return table + notes_block(optional.notes)

    name = find_share(OPERATION, share, all_shares)
    snaps = await snapshots_of(client, OPERATION, name, version)

    # Newest first; a name that isn't a readable time goes last, under its own name.
    def newest(x: dict[str, Any]) -> tuple[bool, str]:
        name = str(x.get("time"))
        taken = snapshot_time(name)
        return taken != name, taken

    snaps.sort(key=newest, reverse=True)
    page = snaps[offset : offset + limit]

    pairs: list[tuple[str, str]] = [("Snapshots", str(len(snaps)))]
    sched = await _schedule(client, optional, name)
    pairs.extend(schedule_text(sched, await _replication(client, optional, [sched])))
    parts = [format_key_value(pairs, title=f"Snapshots of {name}")]
    if page:
        rows = []
        for snap in page:
            extra = {k: v for k, v in snap.items() if k not in _KNOWN}
            rows.append(
                [
                    snapshot_time(str(snap.get("time"))),
                    str(snap.get("time")),
                    str(snap.get("desc") or "—"),
                    yes_no(snap.get("lock")) if "lock" in snap else "—",
                    yes_no(snap.get("worm_lock")) if "worm_lock" in snap else "—",
                    "scheduled" if snap.get("schedule_snapshot") else "manual",
                    ", ".join(f"{k}: {value_text(v)}" for k, v in extra.items()) or "",
                ]
            )
        parts.append(
            format_table(
                ["Taken", "Name", "Description", "Locked", "Immutable", "Made", "Other"], rows
            )
        )
        if offset + limit < len(snaps):
            parts.append(
                f"Showing {offset + 1}–{offset + len(page)} of {len(snaps)}, newest "
                f"first. Use offset={offset + limit} for more."
            )
    elif snaps:
        parts.append(f"No snapshots at offset {offset} (there are {len(snaps)}).")
    return "\n\n".join(parts) + notes_block(optional.notes)
