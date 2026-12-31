"""get_container_log (what a container printed) and list_container_events (Container Manager's
own log)."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, Literal

from mcp_synology.core.dsm_values import as_dict, dicts, dsm_str
from mcp_synology.core.errors import ErrorCode
from mcp_synology.core.formatting import error_response, format_table
from mcp_synology.core.paging import check_range
from mcp_synology.modules.containers.helpers import (
    CONTAINER_LOG,
    EVENT_LOG,
    ask,
    is_71,
    pick,
    plain,
    read_containers,
    without_mount_options,
)

if TYPE_CHECKING:
    from mcp_synology.core.client import DsmClient

Stream = Literal["all", "stdout", "stderr"]
MAX_LINES = 500
_LINE = 500  # characters of a line shown; DSM splits one over 16 KiB
_REPLY = 40_000  # characters of a reply's lines
# DSM 7.1 gives one day's lines at a time: a container that prints little would take many calls.
_DAYS = 14


async def _by_day(
    client: DsmClient, operation: str, name: str, offset: int, limit: int
) -> tuple[list[dict[str, Any]], bool]:
    """DSM 7.1's newest lines, read a day at a time, and whether older days weren't read."""
    params = {"name": dsm_str(name)}
    reply = as_dict(await ask(client, operation, CONTAINER_LOG, "get_date_list", params))
    dates = reply.get("dates")
    days = sorted((str(d) for d in dates), reverse=True) if isinstance(dates, list) else []
    lines: list[dict[str, Any]] = []
    read = 0
    for day in days:
        if len(lines) > offset + limit or read == _DAYS:
            return lines[offset : offset + limit], True
        # Days that only hold skipped lines don't count, or an offset past them would show none.
        read += len(lines) >= offset
        page = {
            **params,
            "date": dsm_str(day),
            "sort_dir": json.dumps("DESC"),
            # One more than shown, to know whether there are older ones.
            "limit": str(offset + limit + 1 - len(lines)),
            "offset": "0",
        }
        reply = as_dict(await ask(client, operation, CONTAINER_LOG, "get", page))
        lines += dicts(reply.get("logs"))
    return lines[offset : offset + limit], len(lines) > offset + limit


async def get_container_log(
    client: DsmClient,
    container: str,
    contains: str | None = None,
    stream: Stream = "all",
    offset: int = 0,
    limit: int = 100,
) -> str:
    operation = "Get container log"
    check_range(operation, "offset", offset, 0, None)
    check_range(operation, "limit", limit, 1, MAX_LINES)
    old = is_71(client)
    listed = pick(
        operation, "container", "container", container, await read_containers(client, operation)
    )
    name = str(listed.get("name"))
    if old and (contains or stream != "all"):
        error_response(
            ErrorCode.NOT_SUPPORTED,
            f"{operation} failed: DSM 7.1's Docker can't filter a container's log.",
            retryable=False,
            param="contains" if contains else "stream",
            value=contains or stream,
            suggestion="Leave out contains and stream, and look through the lines instead.",
        )
    if old:
        logs, more = await _by_day(client, operation, name, offset, limit)
        total = None
    else:
        params = {
            "name": dsm_str(name),
            # DSM refuses the call without any of these (114): empty means no filter.
            "from": json.dumps(""),
            "to": json.dumps(""),
            "level": json.dumps("" if stream == "all" else stream),
            "keyword": dsm_str(contains or ""),
            "sort_dir": json.dumps("DESC"),
            "limit": str(limit),
            "offset": str(offset),
        }
        reply = as_dict(await ask(client, operation, CONTAINER_LOG, "get", params))
        logs = dicts(reply.get("logs"))
        total = reply.get("total")
        more = isinstance(total, int) and offset + len(logs) < total
    if not logs:
        filtered = " that match" if contains or stream != "all" else ""
        past = f" past offset {offset}" if offset else ""
        older = f" in its last {_DAYS} days with any" if more else ""
        return f"{name}'s log has no lines{filtered}{past}{older}."

    # DSM gives the newest first, so what doesn't fit is the oldest.
    shown: list[str] = []
    size = 0
    for entry in logs:
        when = str(entry.get("created") or "")
        mark = " [stderr]" if entry.get("stream") == "stderr" else ""
        line = f"{when[:10]} {when[11:19]}{mark} {plain(entry.get('text'), _LINE)}"
        size += len(line)
        if shown and size > _REPLY:
            more = True
            break
        shown.append(line)
    of = f" of {total}" if isinstance(total, int) else ""
    count = f"{len(shown)}{of} line{'s' * (len(shown) != 1 or bool(of))}"
    match = " that match" if contains or stream != "all" else ""
    start = f", {offset} back from the newest" if offset else ""
    head = f"{name}'s log: {count}{match}{start}, newest last. Times are UTC."
    tail = ["", f"Older lines: offset={offset + len(shown)}."] if more else []
    return "\n".join([head, "", *reversed(shown), *tail])


async def list_container_events(
    client: DsmClient, contains: str | None = None, offset: int = 0, limit: int = 50
) -> str:
    operation = "List container events"
    check_range(operation, "offset", offset, 0, None)
    check_range(operation, "limit", limit, 1, MAX_LINES)
    params = {
        "action": json.dumps("load"),
        "limit": str(limit),
        "offset": str(offset),
        "sort_by": json.dumps("time"),
        "sort_dir": json.dumps("DESC"),
        # Every value tried but the empty one gave nothing (all four vdsm versions).
        "loglevel": json.dumps(""),
        "filter_content": dsm_str(contains or ""),
        "datefrom": "0",
        "dateto": "0",
    }
    reply = as_dict(await ask(client, operation, EVENT_LOG, "list", params))
    events = dicts(reply.get("logs"))
    total = reply.get("total")
    if not events:
        filtered = " that match" if contains else ""
        past = f" past offset {offset}" if offset else ""
        return f"Container Manager's log has no events{filtered}{past}."
    rows = [
        [
            str(e.get("time") or "—").replace("/", "-"),
            str(e.get("level") or "—"),
            str(e.get("user") or "—"),
            plain(without_mount_options(e.get("event")), _LINE),
        ]
        for e in events
    ]
    end = offset + len(events)
    head = f"{len(events)} of {total} events, newest first. Times are the NAS's local time."
    lines = [head, "", format_table(["Time", "Level", "By", "Event"], rows)]
    if isinstance(total, int) and end < total:
        lines += ["", f"offset={end} shows more."]
    return "\n".join(lines)
