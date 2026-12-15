"""list_recordings and list_camera_snapshots."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from mcp_synology.core.dsm_values import as_dict, dicts
from mcp_synology.core.formatting import format_table
from mcp_synology.core.paging import check_range
from mcp_synology.modules.surveillance.helpers import (
    call,
    check_order,
    duration,
    masked,
    parse_utc,
    refuse_no_profile,
    resolve_cameras,
    size,
    text,
    user_priv,
    utc,
    value_text,
)

if TYPE_CHECKING:
    from mcp_synology.core.client import DsmClient


def _when(epoch: int) -> str:
    """A filter's time; 1970-01-01 is a time here, not 'unset' as a 0 in DSM's reply is."""
    return "1970-01-01 00:00:00 UTC" if epoch == 0 else utc(epoch)


def _filters(camera_ids: list[int], start: int | None, end: int | None) -> str:
    parts = []
    if camera_ids:
        parts.append(_cameras(camera_ids))
    if start is not None:
        parts.append(f"from {_when(start)}")
    if end is not None:
        parts.append(f"to {_when(end)}")
    return ", ".join(parts)


async def _empty_check(client: DsmClient, operation: str, camera_ids: list[int]) -> None:
    """An empty list with no camera filter may be the account having no profile."""
    if not camera_ids and await user_priv(client, operation) == 0:
        refuse_no_profile(operation)


def _recording_row(rec: dict[str, Any]) -> list[str]:
    running = bool(rec.get("recording")) or rec.get("is_complete") is False
    start, stop = rec.get("startTime"), rec.get("stopTime")
    length = (
        stop - start if isinstance(start, int) and isinstance(stop, int) and stop >= start else None
    )
    w, h = rec.get("resoW") or rec.get("imgWidth"), rec.get("resoH") or rec.get("imgHeight")
    return [
        value_text(rec.get("id")),
        text(rec.get("camera_name") or rec.get("cameraId")),
        utc(start),
        "—" if running else utc(stop),
        duration(length) + (" so far" if running and length is not None else ""),
        size(rec.get("event_size_bytes")),
        f"{text(w)}×{text(h)}" if w and h else "—",
        "recording" if running else "done",
    ]


def _total(raw: object, offset: int, rows: list[Any], limit: int) -> tuple[int, str]:
    """DSM's total and the title's ' of N'. Every capture sends a total; without one, a full
    page may have more after it, so the total is taken as one past it (pre-QA r4), and no
    count is ever claimed (' of N' is empty, and so is an empty page's 'there are N')."""
    if isinstance(raw, int) and not isinstance(raw, bool):
        return raw, f" of {raw}"
    seen = offset + len(rows)
    return (seen + 1 if len(rows) >= limit else seen), ""


@masked
async def list_recordings(
    client: DsmClient,
    camera_ids: list[int] | None = None,
    start: str | None = None,
    end: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> str:
    op = "List recordings"
    check_range(op, "limit", limit, 1, 500)
    check_range(op, "offset", offset, 0, None)
    ids = list(dict.fromkeys(camera_ids or []))
    t_from = parse_utc(op, start, param="start")
    t_to = parse_utc(op, end, param="end", end=True)
    check_order(op, t_from, t_to)
    if ids:
        await resolve_cameras(client, op, "camera_ids", ids)
    params: dict[str, Any] = {"offset": offset, "limit": limit}
    if ids:
        params["cameraIds"] = ",".join(str(i) for i in ids)
    if t_from is not None:
        params["fromTime"] = t_from
    if t_to is not None:
        params["toTime"] = t_to
    data = as_dict(await call(client, op, "Recording", "List", params))
    rows = dicts(data.get("events"))
    total, of = _total(data.get("total"), offset, rows, limit)
    # Several cameras' filter isn't captured (spec open item 4): a row for another camera is
    # left out and counted, as the snapshot and log tools filter (QA r1 on #808).
    recs = [r for r in rows if not ids or _for_cameras(r, ids)]
    other = len(rows) - len(recs)
    more = f" Use offset={offset + len(rows)} for more." if offset + len(rows) < total else ""
    filters = _filters(ids, t_from, t_to)
    if not recs:
        if total == 0:
            await _empty_check(client, op, ids)
            return f"No recordings{f' ({filters})' if filters else ''}."
        if other:
            return (
                f"No recordings for {_cameras(ids)} at offset {offset}: "
                f"{_rows(other)} Surveillance Station returned "
                f"{'is' if other == 1 else 'are'} for other cameras.{more}"
            )
        return f"No recordings at offset {offset}{f' (there are {total})' if of else ''}."
    if other and of:  # DSM counted other cameras' rows too
        of += ", other cameras' included"
    title = f"Recordings {offset + 1}–{offset + len(rows)}{of} (newest first)" + (
        f", {filters}" if filters else ""
    )
    table = format_table(
        ["ID", "Camera", "Start", "End", "Length", "Size", "Resolution", "State"],
        [_recording_row(r) for r in recs],
        title=title,
    )
    if other:
        table += (
            f"\n\n{_rows(other)} Surveillance Station returned "
            f"{'was' if other == 1 else 'were'} for other cameras and "
            f"{'is' if other == 1 else 'are'} left out."
        )
    if more:
        table += f"\n\n{more.strip()}"
    return table


def _for_cameras(rec: dict[str, Any], ids: list[int]) -> bool:
    """A row with no camera ID is kept; any other (a number or its digits) must be one
    asked for."""
    cam = rec.get("cameraId")
    return cam is None or str(cam) in {str(i) for i in ids}


def _dimensions(snap: dict[str, Any]) -> str:
    if not snap.get("width"):
        return "—"
    return f"{value_text(snap.get('width'))}×{value_text(snap.get('height'))}"


def _rows(n: int) -> str:
    return f"{n} row{'' if n == 1 else 's'}"


def _cameras(ids: list[int]) -> str:
    return f"camera{'s' if len(ids) > 1 else ''} {', '.join(str(i) for i in ids)}"


@masked
async def list_camera_snapshots(
    client: DsmClient,
    camera_id: int | None = None,
    start: str | None = None,
    end: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> str:
    op = "List camera snapshots"
    check_range(op, "limit", limit, 1, 500)
    check_range(op, "offset", offset, 0, None)
    t_from = parse_utc(op, start, param="start")
    t_to = parse_utc(op, end, param="end", end=True)
    check_order(op, t_from, t_to)
    ids = [camera_id] if camera_id is not None else []
    if ids:
        await resolve_cameras(client, op, "camera_id", ids)
    # imgSize 0: no image data in the reply (1 an icon, 2 the full image, as base64).
    params: dict[str, Any] = {"start": offset, "limit": limit, "imgSize": 0}
    if camera_id is not None:
        params["camId"] = camera_id
    if t_from is not None:
        params["from"] = t_from
    if t_to is not None:
        params["to"] = t_to
    data = as_dict(await call(client, op, "SnapShot", "List", params))
    sent = dicts(data.get("data"))
    total, of = _total(data.get("total"), offset, sent, limit)
    # SnapShot List's camId, from and to aren't captured (spec): a row DSM sent outside
    # them is left out and counted, never shown under this title (pre-QA r6).
    snaps = [s for s in sent if _snapshot_matches(s, camera_id, t_from, t_to)]
    dropped = len(sent) - len(snaps)
    filters = _filters(ids, t_from, t_to)
    note = (
        f"\n\nLeft out {dropped} {'snapshot' if dropped == 1 else 'snapshots'} Surveillance "
        "Station sent outside the camera or time asked for."
        if dropped
        else ""
    )
    if not sent:
        if total == 0:
            await _empty_check(client, op, ids)
            return f"No saved snapshots{f' ({filters})' if filters else ''}."
        return f"No saved snapshots at offset {offset}{f' (there are {total})' if of else ''}."
    if not snaps:
        more = (
            f"\n\nUse offset={offset + len(sent)} for more." if offset + len(sent) < total else ""
        )
        return f"No saved snapshots{f' ({filters})' if filters else ''} on this page.{note}{more}"
    rows = [
        [
            value_text(s.get("id")),
            text(s.get("camName") or s.get("camId")),
            utc(s.get("createdTm")),
            size(s.get("byteSize")),
            _dimensions(s),
            "yes" if s.get("locked") else "no",
            text(s.get("fileName")),
        ]
        for s in snaps
    ]
    title = f"Saved snapshots {offset + 1}–{offset + len(sent)}{of}" + (
        f", {filters}" if filters else ""
    )
    table = format_table(
        ["ID", "Camera", "Taken", "Size", "Resolution", "Locked", "File"], rows, title=title
    )
    table += note
    if offset + len(sent) < total:
        table += f"\n\nUse offset={offset + len(sent)} for more."
    return table


def _snapshot_matches(
    snap: dict[str, Any], camera_id: int | None, t_from: int | None, t_to: int | None
) -> bool:
    cam = snap.get("camId")  # a number or its digits (as list_recordings, pre-QA r32)
    if camera_id is not None and cam is not None and str(cam) != str(camera_id):
        return False
    taken = snap.get("createdTm")
    if type(taken) is not int:
        # No readable time: shown only when no time range was asked (pre-QA r7, as the
        # logs tool leaves such entries out).
        return t_from is None and t_to is None
    return (t_from is None or taken >= t_from) and (t_to is None or taken <= t_to)
