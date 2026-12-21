"""list_surveillance_logs: Surveillance Station's log, filtered by the tool.

``Log List``'s own filters (``level``, ``cameraIds`` with ``filterCamera``, ``keyword``,
``from``, ``to``) aren't captured, and the guide doesn't give ``from``/``to``'s units, so
the tool reads DSM's pages (newest first) and filters them itself (spec, list_surveillance_
logs): until it has ``limit`` matching entries, reaches an entry more than ``CLOCK_MARGIN``
older than ``start``, has read ``MAX_READ`` entries in this call, or has read for
``SCAN_SECONDS`` (or the NAS stops answering after the first page: what was found is kept).
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

import httpx

from mcp_synology.core.dsm_values import as_dict, dicts
from mcp_synology.core.errors import ErrorCode, SynologyError
from mcp_synology.core.formatting import NoSuggestion, error_response, format_table
from mcp_synology.core.paging import check_range
from mcp_synology.core.transport_errors import failure
from mcp_synology.modules.surveillance.helpers import (
    LOG_TIME,
    call,
    check_order,
    mask_reply,
    masked,
    parse_nas_clock,
    resolve_cameras,
    text,
)

if TYPE_CHECKING:
    from mcp_synology.core.client import DsmClient

MAX_READ = 5000
PAGE = 500
# Reading the log stops starting pages this long after the call began (the camera check
# included), so a long read ends with what was found and the offset to go on from (pre-QA
# r8). A page started just before it can still wait up to connection.timeout (pre-QA r9).
SCAN_SECONDS = 40.0
# The NAS's clock can run back: an hour on a daylight-saving night, less after an NTP
# correction. Reading stops only past an entry this much older than `start`, so entries
# written after the clock went back are still read (pre-QA r3 on the module PR).
CLOCK_MARGIN = timedelta(hours=1)
# Log entry `type` (guide, Log CountByCategory's log_type and List's `level`).
LEVELS = {"info": 1, "warning": 2, "error": 3}
LEVEL_NAMES = {v: k for k, v in LEVELS.items()}
# logGrp 2 marks a camera's entries, with the camera's id in item_id (inferred from the
# captures: "Camera [<name>] was viewed." is logGrp 2, item_id 4 for camera 4).
CAMERA_GROUP = 2


def _level_name(value: object) -> str:
    if isinstance(value, int) and not isinstance(value, bool):
        return LEVEL_NAMES.get(value, f"type {value}")
    return "—"


def _entry_time(entry: dict[str, Any]) -> datetime | None:
    try:
        return datetime.strptime(str(entry.get("time")), LOG_TIME)  # noqa: DTZ007 - NAS clock
    except ValueError:
        return None


def _matches(
    entry: dict[str, Any], level: int | None, cameras: set[int], keyword: str | None
) -> bool:
    if level is not None and entry.get("type") != level:
        return False
    item = str(entry.get("item_id"))  # a number or its digits (pre-QA r32)
    if cameras and not (entry.get("logGrp") == CAMERA_GROUP and item in {str(c) for c in cameras}):
        return False
    # Matched as shown: on raw text, a keyword could find a masked credential (pre-QA r14).
    return not keyword or keyword.casefold() in _shown_desc(entry).casefold()


def _shown_desc(entry: dict[str, Any]) -> str:
    """The log text as its row shows it: masked with the user column before it, since the
    whole row is masked (user `pin`, text `=4321` shows `pin =***`; pre-QA r38). Text the
    row's masking reaches into from the user column counts as hidden."""
    desc = entry.get("desc")
    if not desc:
        return ""
    lead = f"{text(entry.get('user_name'))}  "
    row = mask_reply(lead + text(desc))
    return row[len(lead) :] if row.startswith(lead) else ""


@masked
async def list_surveillance_logs(
    client: DsmClient,
    level: str | None = None,
    camera_ids: list[int] | None = None,
    keyword: str | None = None,
    start: str | None = None,
    end: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> str:
    op = "List Surveillance Station logs"
    check_range(op, "limit", limit, 1, 500)
    check_range(op, "offset", offset, 0, None)
    want_level = None
    if level:
        if level not in LEVELS:
            error_response(
                ErrorCode.INVALID_PARAMETER,
                f"{op} failed: level must be info, warning or error.",
                retryable=False,
                param="level",
                value=level,
                valid=list(LEVELS),
                suggestion=NoSuggestion("valid lists the levels"),
            )
        want_level = LEVELS[level]
    t_from = parse_nas_clock(op, start, param="start")
    t_to = parse_nas_clock(op, end, param="end", end=True)
    check_order(op, t_from, t_to)
    began = time.monotonic()
    ids = list(dict.fromkeys(camera_ids or []))
    if ids:
        await resolve_cameras(client, op, "camera_ids", ids)
    cams = set(ids)

    found: list[dict[str, Any]] = []
    position, read, total = offset, 0, None
    reached_start = bounded = False
    untimed = 0  # entries a time range can't place: left out and counted (pre-QA r2)
    repeats = 0  # entries DSM sent again, read once: no filter left them out (#816)
    short_page = False
    page_end = offset  # where DSM's last page ended: entries before it not yet listed
    # After the first page, a stall or this call's time ends the read with what was found
    # and where to go on (pre-QA r8): never a failed call that loses the pages read.
    interrupted: str | None = None
    repeated = False
    seen_ids: set[object] = set()  # entries pushed down a page by new ones (pre-QA r8)
    while len(found) < limit:
        if read >= MAX_READ:
            bounded = True
            break
        if read and time.monotonic() - began >= SCAN_SECONDS:
            interrupted = f"this call's {SCAN_SECONDS:.0f} s for reading the log ran out"
            break
        page = min(PAGE, MAX_READ - read)
        page_start = position
        try:
            reply = await call(
                client, op, "Log", "List", {"start": position, "limit": page},
                stall_raises=bool(read),
            )  # fmt: skip
        except httpx.TransportError as e:
            if not read:
                raise
            interrupted = f"no answer from the NAS ({type(e).__name__})"
            break
        except SynologyError as e:  # only a proxy's stall after the first page
            interrupted = f"the NAS didn't answer ({failure(e)})"
            break
        data = as_dict(reply)
        if isinstance(data.get("total"), int):
            total = data["total"]
        entries = dicts(data.get("log"))[:page]  # never past MAX_READ (pre-QA r9)
        if not entries:
            short_page = True
            break
        new_in_page = 0
        for entry in entries:
            position += 1
            read += 1
            entry_id = entry.get("id")
            if isinstance(entry_id, (int, str)):  # a list or dict can't be one (pre-QA r32)
                if entry_id in seen_ids:
                    repeats += 1
                    continue
                seen_ids.add(entry_id)
            new_in_page += 1
            when = _entry_time(entry)
            if when is None and (t_from is not None or t_to is not None):
                untimed += 1
                continue
            if when is not None and t_from is not None and when < t_from:
                if when < t_from - CLOCK_MARGIN:
                    reached_start = True
                    break
                continue
            if when is not None and t_to is not None and when > t_to:
                continue
            if _matches(entry, want_level, cams, keyword):
                found.append(entry)
                if len(found) >= limit:
                    break
        page_end = page_start + len(entries)
        if not new_in_page and len(found) < limit:
            # DSM sent only entries this call already read: reading on may only repeat them
            # up to MAX_READ (pre-QA r9).
            repeated = True
            break
        if len(entries) < page:
            short_page = True
        if reached_start or short_page:
            break
    # Without DSM's total, a page that came back full may have more after it (pre-QA r4).
    more = (
        not reached_start
        and position > offset
        and (position < total if total is not None else not short_page or position < page_end)
    ) or (interrupted is not None and (total is None or position < total))
    # A page of entries already read: new ones pushed them down. Older entries may still
    # be unread, so DSM's total, when it sent one, still says whether to go on (pre-QA r10).
    more = more and (not repeated or (total is not None and position < total))
    filters = []
    if level:
        filters.append(f"level {level}")
    if ids:
        filters.append(f"camera{'s' if len(ids) > 1 else ''} " + ", ".join(str(i) for i in ids))
    if keyword:
        filters.append(f"text {keyword!r}")
    if start:
        filters.append(f"from {t_from:%Y/%m/%d %H:%M:%S}" if t_from else "")
    if end:
        filters.append(f"to {t_to:%Y/%m/%d %H:%M:%S}" if t_to else "")
    shown = ", ".join(f for f in filters if f)
    lines = []
    if found:
        rows = [
            [
                text(e.get("time")),
                _level_name(e.get("type")),
                text(e.get("user_name")),
                text(e.get("desc")),
            ]
            for e in found
        ]
        count = f"{len(found)} {'entry' if len(found) == 1 else 'entries'}"
        title = f"Surveillance Station log ({count}, newest first, NAS time)"
        lines.append(
            format_table(
                ["Time", "Level", "User", "What happened"],
                rows,
                title=title + (f", {shown}" if shown else ""),
            )
        )
    elif read == 0 and total is not None and offset > 0 and offset >= total:
        return f"No log entries at offset {offset} (there are {total:,})."
    elif read == 0 and total:
        # DSM reports entries here but sent none: never offer this offset again (pre-QA r4).
        return (
            f"Surveillance Station sent no log entries at offset {offset}, though it reports "
            f"{total:,}. Try a smaller offset."
        )
    elif read == 0 and offset == 0:
        return "The log is empty."
    else:
        lines.append(f"No log entries{f' ({shown})' if shown else ''} in the entries read.")
    if untimed:
        lines.append(
            f"Left out {untimed:,} {'entry' if untimed == 1 else 'entries'} whose time this "
            "tool couldn't read, so it can't tell whether "
            f"{'it is' if untimed == 1 else 'they are'} in the time range."
        )
    read_note = f"Read {read:,} {'entry' if read == 1 else 'entries'} from offset {offset}" + (
        f" of {total:,}" if total is not None else ""
    )
    if bounded:
        lines.append(
            f"{read_note}: stopped at this call's limit of {MAX_READ:,} entries read, so older "
            "entries weren't checked."
        )
    if interrupted:
        lines.append(f"{read_note}: reading stopped at offset {position}, {interrupted}.")
    if repeated:
        lines.append(
            f"{read_note}: reading stopped at offset {position}: Surveillance Station sent "
            "only entries already read (new entries may have pushed older ones down)."
        )
    if reached_start and not found:
        lines.append(
            f"Reading stopped at offset {position - 1}: an entry more than an hour older than "
            "start. Older entries follow it, unless the NAS's clock was set back further."
        )
    if more:
        # With filters, the offset is DSM's position in the whole log, not a count of what
        # was listed: say so, or `offset=20` after 10 entries reads as a skipped page (#816).
        # Neither entries DSM sent again nor those whose time can't be read (said above) were
        # left out by a filter (pre-QA r1).
        left_out = read - len(found) - repeats - untimed
        reasons = []
        if left_out:  # only a filter leaves an entry out once repeats and untimed are taken off
            reasons.append(
                "the filters left out the one entry read"
                if read == 1
                else f"the filters left out {left_out:,} of the {read:,} entries read"
            )
        if repeats:
            reasons.append(
                f"DSM sent {repeats:,} {'entry' if repeats == 1 else 'entries'} a second time"
            )
        why = f" (a position in the whole log: {'; '.join(reasons)})" if reasons else ""
        lines.append(f"Next page: offset={position}{why}")
    elif shown and not (repeated or interrupted or bounded):
        lines.append(f"{read_note}.")
    return "\n\n".join(lines)
