"""list_recordings and list_camera_snapshots."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from mcp_synology.core.formatting import format_table
from mcp_synology.modules.surveillance.helpers import (
    as_dict,
    call,
    check_order,
    check_range,
    dicts,
    duration,
    parse_utc,
    refuse_no_profile,
    resolve_cameras,
    size,
    user_priv,
    utc,
)

if TYPE_CHECKING:
    from mcp_synology.core.client import DsmClient


def _filters(camera_ids: list[int], start: int | None, end: int | None) -> str:
    parts = []
    if camera_ids:
        parts.append(f"camera{'s' if len(camera_ids) > 1 else ''} "
                     + ", ".join(str(i) for i in camera_ids))  # fmt: skip
    if start is not None:
        parts.append(f"from {utc(start)} UTC")
    if end is not None:
        parts.append(f"to {utc(end)} UTC")
    return ", ".join(parts)


async def _empty_check(client: DsmClient, operation: str, camera_ids: list[int]) -> None:
    """An empty list with no camera filter may be the account having no profile."""
    if not camera_ids and await user_priv(client) == 0:
        refuse_no_profile(operation)


def _recording_row(rec: dict[str, Any]) -> list[str]:
    running = bool(rec.get("recording")) or rec.get("is_complete") is False
    start, stop = rec.get("startTime"), rec.get("stopTime")
    length = (
        stop - start if isinstance(start, int) and isinstance(stop, int) and stop >= start else None
    )
    w, h = rec.get("resoW") or rec.get("imgWidth"), rec.get("resoH") or rec.get("imgHeight")
    return [
        str(rec.get("id", "—")),
        str(rec.get("camera_name") or rec.get("cameraId") or "—"),
        utc(start),
        "—" if running else utc(stop),
        duration(length) + (" so far" if running and length is not None else ""),
        size(rec.get("event_size_bytes")),
        f"{w}×{h}" if w and h else "—",
        "recording" if running else "done",
    ]


def _page_lines(title: str, offset: int, count: int, total: int, limit: int) -> str:
    more = offset + count < total
    hint = f" Use offset={offset + limit} for more." if more else ""
    return f"{title}{hint}"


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
    t_from, t_to = parse_utc(op, start, param="start"), parse_utc(op, end, param="end")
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
    recs = dicts(data.get("events"))
    raw_total = data.get("total")
    total = raw_total if isinstance(raw_total, int) else len(recs)
    filters = _filters(ids, t_from, t_to)
    if not recs:
        if total == 0:
            await _empty_check(client, op, ids)
            return f"No recordings{f' ({filters})' if filters else ''}."
        return f"No recordings at offset {offset} (there are {total})."
    title = f"Recordings {offset + 1}–{offset + len(recs)} of {total} (newest first)" + (
        f", {filters}" if filters else ""
    )
    table = format_table(
        ["ID", "Camera", "Start (UTC)", "End (UTC)", "Length", "Size", "Resolution", "State"],
        [_recording_row(r) for r in recs],
        title=title,
    )
    if offset + len(recs) < total:
        table += f"\n\nUse offset={offset + len(recs)} for more."
    return table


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
    t_from, t_to = parse_utc(op, start, param="start"), parse_utc(op, end, param="end")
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
    snaps = dicts(data.get("data"))
    raw_total = data.get("total")
    total = raw_total if isinstance(raw_total, int) else len(snaps)
    filters = _filters(ids, t_from, t_to)
    if not snaps:
        if total == 0:
            await _empty_check(client, op, ids)
            return f"No saved snapshots{f' ({filters})' if filters else ''}."
        return f"No saved snapshots at offset {offset} (there are {total})."
    rows = [
        [
            str(s.get("id", "—")),
            str(s.get("camName") or s.get("camId") or "—"),
            utc(s.get("createdTm")),
            size(s.get("byteSize")),
            f"{s.get('width')}×{s.get('height')}" if s.get("width") else "—",
            "yes" if s.get("locked") else "no",
            str(s.get("fileName") or "—"),
        ]
        for s in snaps
    ]
    title = f"Saved snapshots {offset + 1}–{offset + len(snaps)} of {total}" + (
        f", {filters}" if filters else ""
    )
    table = format_table(
        ["ID", "Camera", "Taken (UTC)", "Size", "Resolution", "Locked", "File"], rows, title=title
    )
    if offset + len(snaps) < total:
        table += f"\n\nUse offset={offset + len(snaps)} for more."
    return table
