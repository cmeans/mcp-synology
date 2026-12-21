"""Download Station task tools: listing, info, create/delete/pause/resume/edit."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, NoReturn

import httpx

from mcp_synology.core.display import shown, shown_local
from mcp_synology.core.errors import (
    CHECK_THE_NAS,
    ApiNotFoundError,
    ErrorCode,
    SynologyError,
    names_its_code,
)
from mcp_synology.core.formatting import (
    NoSuggestion,
    error_response,
    format_key_value,
    format_size,
    format_status,
    format_table,
    format_timestamp,
    synology_error_response,
    unescaped_length,
)
from mcp_synology.core.local_paths import refuse_outside_roots
from mcp_synology.core.nas_paths import BIN_IS, bin_index
from mcp_synology.core.paging import check_range
from mcp_synology.core.redaction import redact_title, redact_tracker, redact_uri, redact_urls
from mcp_synology.modules.downloadstation.helpers import (
    STATUS_GROUPS,
    TASK_STATUSES,
    ds_is_manager,
    format_eta,
    format_speed,
    format_task_size,
    format_task_status,
    format_transfer_progress,
    named_status,
    normalize_destination,
    refuse_bad_task_ids,
    task_error_detail,
    task_size_unknown,
)
from mcp_synology.modules.downloadstation.sources import refuse_local_sources
from mcp_synology.modules.downloadstation.torrent import create_with_file

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from mcp_synology.core.client import DsmClient

_VALID_STATUS_FILTERS: set[str] = {"all", *STATUS_GROUPS.keys()}

# sort_by -> the detail timestamp to sort on, newest first (#145). "queue" keeps
# DSM's own order (creation order, oldest first).
_SORT_KEYS: dict[str, str] = {"created": "create_time", "completed": "completed_time"}
_VALID_SORTS: set[str] = {"queue", *_SORT_KEYS}

# How long pause_download watches the tasks it paused (#243): the undo showed within about a
# second of the pause.
_PAUSE_HOLD_CHECKS = 6
_PAUSE_HOLD_INTERVAL = 0.5
_CHECKS_AFTER_SECOND_PAUSE = 2
# Seconds. The checks are 3 s of waiting when reads are quick; slow reads add to that.
_PAUSE_HOLD_BUDGET = 6.0
# Seconds, to connect and to read, for the calls a pause adds. The client's default of 30 s would
# put a stalled or unreachable NAS past the roughly 60 s an MCP client waits (pre-QA on #545).
_PAUSE_READ_TIMEOUT = 5.0
_IDS_SHOWN_IN_A_LOG_LINE = 20
_LOGGABLE_ID = re.compile(r"[\w.-]{1,64}")
_UNDONE = "not paused: it didn't stay paused; pause it again"
_UNCONFIRMED = "not confirmed paused: couldn't check it; see list_downloads"


def _format_epoch(epoch: int | None) -> str:
    """Render an epoch timestamp using the shared formatter; '—' for None/0."""
    if not epoch:
        return "—"
    return format_timestamp(float(epoch))


# Per-task codes for "no such task, or not yours". Probed on DS 3.9 and 4.1
# (#136): another user's task and a missing ID look the same. resume, edit and
# delete answer 544; pause answers 404 in a mixed list, and 101 for the whole
# call when no ID can be paused, which also covers the caller's own finished or
# already-paused task.
_TASK_NOT_FOUND_CODES = frozenset({404, 544})
_NOT_FOUND_RESULT = "not found (no such task, or not yours)"
_NOT_FOUND_SUGGESTION = (
    "Use list_downloads to find task IDs. An account that isn't a Download Station "
    "manager sees only its own tasks."
)


def _per_task_rows(results: list[dict[str, Any]]) -> tuple[list[list[str]], list[int]]:
    """Rows of (task ID, result) and the nonzero per-task error codes."""
    rows: list[list[str]] = []
    errors: list[int] = []
    for r in results:
        err = int(r.get("error", 0))
        if err == 0:
            status = "ok"
        elif err in _TASK_NOT_FOUND_CODES:
            status = _NOT_FOUND_RESULT
        else:
            status = f"error {err}"
        rows.append([r.get("id", "—"), status])
        if err:
            errors.append(err)
    return rows, errors


def _ids_for_log(task_ids: list[str]) -> str:
    """Task IDs for a log line. They're caller text, or DSM's echo of it, and a model may pass a
    URL as one (spec, Secrets in URLs). Redacting that kept missing shapes: a quote or a space, a
    URL inside other text. So only what looks like an ID is shown, and anything else by its length.
    Capped, since a list has no limit of its own."""

    def loggable(task_id: object) -> str:
        text = str(task_id)
        return text if _LOGGABLE_ID.fullmatch(text) else f"<not an ID, {len(text)} chars>"

    listed = repr([loggable(task_id) for task_id in task_ids[:_IDS_SHOWN_IN_A_LOG_LINE]])
    more = len(task_ids) - _IDS_SHOWN_IN_A_LOG_LINE
    return f"{listed} and {more:,} more" if more > 0 else listed


def _why_it_failed(e: Exception) -> str:
    """DSM's own error with its code, for docs/error-codes.md; one with no code, from a reverse
    proxy's reply or a reply that isn't DSM's; both with any URL they echo redacted (spec, Secrets
    in URLs). Or only the type of any other: a transport error's text can quote the request, session
    cookie included, as `_re_authenticate` in the client also allows for. Anything that's neither is
    likely a bug, not the NAS, so its traceback goes to the debug log."""
    if not isinstance(e, SynologyError):
        if not isinstance(e, httpx.HTTPError):
            logger.debug("Unexpected error in a task read or second pause", exc_info=e)
        return type(e).__name__
    text = redact_urls(repr(e))
    return f"DSM error {e.code}: {text}" if e.code is not None and not names_its_code(e) else text


async def _read_tasks(
    client: DsmClient,
    task_ids: list[str],
    *,
    read_timeout: float | None = None,
    deadline: float | None = None,
) -> dict[str, dict[str, Any]] | None:
    """The tasks as DSM now reports them (with ``detail``), by ID; None if unreadable.

    Used to check what a pause or edit actually did: DS 3.9.5 answers a pause of a
    finished task with a per-task ``ok`` (#413), and an edit of one with no per-task
    result at all, changing nothing (#412). ``getinfo`` fails the whole call when one ID
    is missing or another user's (spec: non-manager semantics), so then each ID is read
    on its own and the missing ones are left out. Past ``deadline`` (``time.monotonic()``),
    reading each ID on its own stops, and that's None: with many IDs, those reads alone could
    outlast the client's time limit. Statuses are strings here, whatever list position they
    were in (``named_status``).
    """

    async def read(ids: list[str]) -> dict[str, dict[str, Any]]:
        data = await client.request(
            "SYNO.DownloadStation.Task",
            "getinfo",
            version=1,
            params={"id": ",".join(ids), "additional": "detail"},
            read_timeout=read_timeout,
        )
        entries = data.get("tasks") if isinstance(data, dict) else None
        if not isinstance(entries, list):
            msg = "getinfo gave no task list"
            raise ValueError(msg)
        return {
            str(t.get("id")): {**t, "status": named_status(t)}
            for t in entries
            if isinstance(t, dict)
        }

    try:
        try:
            return await read(task_ids)
        except SynologyError as e:
            if e.code not in _TASK_NOT_FOUND_CODES:
                raise
            if len(task_ids) == 1:
                return {}  # left out, as for a longer list: a missing task isn't a failed read
        found: dict[str, dict[str, Any]] = {}
        for task_id in task_ids:
            if deadline is not None and time.monotonic() > deadline:
                logger.warning(
                    "Couldn't read tasks %s: out of time reading them one by one",
                    _ids_for_log(task_ids),
                )
                return None
            try:
                found.update(await read([task_id]))
            except SynologyError as e:
                if e.code not in _TASK_NOT_FOUND_CODES:
                    raise
        return found
    except Exception as e:
        # Anything: when pausing, the pause has been sent by then, so the rows must still come
        # back, or a model retries and gets 101. The client's own reply handling alone raises
        # TypeError, AttributeError and RecursionError on odd replies. As File Station and Photos
        # do for a task's status (pre-QA on #545).
        logger.warning("Couldn't read tasks %s: %s", _ids_for_log(task_ids), _why_it_failed(e))
        return None


def _not_found_hint(errors: list[int]) -> str:
    missing = sum(1 for e in errors if e in _TASK_NOT_FOUND_CODES)
    if not missing:
        return ""
    return "\n\n" + format_status(
        f"{missing:,} task(s) not found: no such task, or it belongs to another user. "
        + _NOT_FOUND_SUGGESTION,
        success=False,
    )


async def list_downloads(
    client: DsmClient,
    *,
    status_filter: str = "all",
    sort_by: str = "queue",
    offset: int = 0,
    limit: int = 25,
) -> str:
    """List download tasks in the Download Station queue.

    DSM v1 ``Task.list`` reports ``total`` as the number of tasks it returned,
    not the queue size (#140), and it can't filter by status. So:

    - Unfiltered, one v1 page is fetched. A short page gives the total
      directly; a full page takes it from DS2 ``Task.list`` (``limit=1``),
      falling back to a v1 count without ``additional`` groups.
    - Filtered or sorted (``sort_by`` ``created`` / ``completed``, newest
      first, never-completed last; #145), every task is fetched
      (``limit=-1``), filtered and sorted here, then the requested page is shown.

    Only the ``detail`` and ``transfer`` groups are requested, to keep rows
    cheap; ``get_download_info`` fetches the full set for a single task.
    """
    if status_filter not in _VALID_STATUS_FILTERS:
        error_response(
            ErrorCode.INVALID_PARAMETER,
            f"List downloads failed: unknown status_filter {status_filter!r}.",
            retryable=False,
            param="status_filter",
            value=status_filter,
            valid=sorted(_VALID_STATUS_FILTERS),
            suggestion=NoSuggestion("valid lists the filters"),
        )
    if sort_by not in _VALID_SORTS:
        error_response(
            ErrorCode.INVALID_PARAMETER,
            f"List downloads failed: unknown sort_by {sort_by!r}.",
            retryable=False,
            param="sort_by",
            value=sort_by,
            valid=sorted(_VALID_SORTS),
            suggestion=NoSuggestion("valid lists the sorts"),
        )
    # Checked here because the filtered/sorted path pages with a Python slice
    # (where -1 drops a row and a negative offset counts from the end) while
    # DSM clamps a negative offset to 0. Rejecting both keeps every path alike.
    check_range(
        "List downloads",
        "offset",
        offset,
        0,
        None,
        suggestion="For the newest tasks, use sort_by='created' with offset=0.",
    )
    check_range(
        "List downloads",
        "limit",
        limit,
        1,
        None,
        suggestion="Page through the queue with offset; the footer gives the next offset.",
    )

    try:
        if status_filter == "all" and sort_by == "queue":
            tasks = await _list_tasks(client, offset=offset, limit=limit)
            # A short page ends the queue, so it gives the total, unless it's
            # empty past offset 0 (offset beyond the end: count instead).
            if len(tasks) < limit and (tasks or offset == 0):
                total = offset + len(tasks)
            else:
                total = await _count_tasks(client)
        else:
            matching = await _list_tasks(client)
            if status_filter != "all":
                wanted = STATUS_GROUPS[status_filter]
                matching = [t for t in matching if t.get("status") in wanted]
            if sort_by in _SORT_KEYS:
                key = _SORT_KEYS[sort_by]
                # Newest first; a 0/absent time (never completed) sorts last. DSM
                # records times to the second, so a batch ties: break ties by queue
                # position, newest first too (matching is in queue order).
                order = {id(t): i for i, t in enumerate(matching)}
                matching.sort(
                    key=lambda t: (int(_detail(t).get(key) or 0), order[id(t)]), reverse=True
                )
            total = len(matching)
            tasks = matching[offset : offset + limit]
    except SynologyError as e:
        synology_error_response("List downloads", e)

    # Non-managers only ever see their own tasks (#123), so an empty or short
    # list must not read as "nothing is downloading on the NAS".
    own_tasks_only = await ds_is_manager(client) is False
    scope = status_filter
    if sort_by != "queue":
        scope += f"; newest {sort_by} first"
    if own_tasks_only:
        scope += "; your tasks only"
    heading = f"Download Station queue ({scope})"
    headers = [
        "ID",
        "Title",
        "Type",
        "Status",
        "Size",
        "Progress",
        "Down",
        "Up",
        "ETA",
        "Completed",
    ]

    if not tasks:
        result = format_table(headers=headers, rows=[], title=heading)
        if offset > 0 and total > 0:
            result += f"\n\n{total:,} task(s) total; offset {offset:,} is past the end."
        return result

    rows: list[list[str]] = []
    for t in tasks:
        size_total = int(t.get("size", 0))
        transfer = t.get("additional", {}).get("transfer", {})
        size_down = int(transfer.get("size_downloaded", 0))
        speed_down = int(transfer.get("speed_download", 0))
        speed_up = int(transfer.get("speed_upload", 0))
        size_unknown = task_size_unknown(size_total, size_down, t.get("status"))
        rows.append(
            [
                t.get("id", "—"),
                _title(t),
                t.get("type", "—"),
                format_task_status(t.get("status"), task_error_detail(t)),
                "unknown" if size_unknown else format_size(size_total),
                format_transfer_progress(size_down, size_total, size_unknown=size_unknown),
                format_speed(speed_down),
                format_speed(speed_up),
                format_eta(size_down, size_total, speed_down),
                _format_epoch(_detail(t).get("completed_time")),
            ]
        )

    last = offset + len(rows)
    result = format_table(headers=headers, rows=rows, title=heading)
    result += f"\n\n{total:,} task(s) total; showing {offset + 1:,}–{last:,}."
    if last < total:
        result += f" Pass offset={last} for the next page."
    return result


def _detail(task: dict[str, Any]) -> dict[str, Any]:
    detail: dict[str, Any] = (task.get("additional") or {}).get("detail") or {}
    return detail


def _title(task: dict[str, Any]) -> str:
    # Only a BT title is the torrent's name; every other type (http, ftp, nzb, emule)
    # is titled with the URL's last segment, which can be a tracker passkey (#144).
    return redact_title(str(task.get("title", "—")), url_derived=task.get("type") != "bt")


async def _list_tasks(
    client: DsmClient, *, offset: int = 0, limit: int = -1
) -> list[dict[str, Any]]:
    """One v1 ``Task.list`` call with ``detail,transfer``; ``limit=-1`` means every task."""
    data = await client.request(
        "SYNO.DownloadStation.Task",
        "list",
        version=1,
        params={
            "offset": str(offset),
            "limit": str(limit),
            # DS Task API uses comma-separated additional groups, not the
            # JSON-array format FileStation v2 uses.
            "additional": "detail,transfer",
        },
    )
    tasks: list[dict[str, Any]] = data.get("tasks", [])
    return tasks


async def _count_tasks(client: DsmClient) -> int:
    """The number of tasks this account can see.

    DS2 ``Task.list`` reports the true total even at ``limit=1``. Without DS2,
    or if it refuses, count a v1 listing without ``additional`` groups (about
    190 KB for 1,214 tasks, measured in #140).
    """
    try:
        version = client.apis.negotiate_version(
            "SYNO.DownloadStation2.Task", min_version=2, max_version=2
        )
        data = await client.request(
            "SYNO.DownloadStation2.Task",
            "list",
            version=version,
            params={"offset": "0", "limit": "1"},
        )
        return int(data["total"])
    except (SynologyError, KeyError, TypeError, ValueError) as e:
        logger.debug("DS2 Task.list total unavailable (%s); counting with v1", e)
    data = await client.request(
        "SYNO.DownloadStation.Task",
        "list",
        version=1,
        params={"offset": "0", "limit": "-1"},
    )
    return len(data.get("tasks", []))


_INFO_ADDITIONAL = "detail,transfer,file,tracker,peer"


async def get_download_info(
    client: DsmClient,
    *,
    task_ids: list[str],
) -> str:
    """Get detailed information for one or more download tasks (#998: `task_ids`, as the other
    task tools take).

    Requests all ``additional`` groups and renders each task as distinct sections. Each ID is
    read with its own ``getinfo``: in a list, DSM gives every entry after the first its status
    and error detail as numbers (#545), and one missing or other user's ID fails the whole call
    (spec: non-manager semantics). With several IDs the missing ones are named after the tasks
    found; a single ID keeps DSM's own error.
    """
    refuse_bad_task_ids(task_ids, operation="Get download info", writes=False)
    ids = list(dict.fromkeys(task_ids))
    label = ", ".join(ids)
    tasks: list[dict[str, Any]] = []
    missing: list[str] = []
    try:
        for task_id in ids:
            try:
                data = await client.request(
                    "SYNO.DownloadStation.Task",
                    "getinfo",
                    version=1,
                    # DS Task API uses comma-separated additional groups, not the
                    # JSON-array format FileStation v2 uses.
                    params={"id": task_id, "additional": _INFO_ADDITIONAL},
                )
            except SynologyError as e:
                if len(ids) == 1 or e.code not in _TASK_NOT_FOUND_CODES:
                    raise
                missing.append(task_id)
                continue
            entries = data.get("tasks", []) if isinstance(data, dict) else []
            found = [t for t in entries if isinstance(t, dict)]
            if found:
                tasks += found
            else:
                missing.append(task_id)
    except SynologyError as e:
        synology_error_response(f"Get download info ({label})", e)

    if not tasks:
        error_response(
            ErrorCode.NOT_FOUND,
            f"Task {ids[0]!r} not found."
            if len(ids) == 1
            else f"None of the tasks were found: {label}.",
            retryable=False,
            param="task_ids",
            value=task_ids,
            suggestion=_NOT_FOUND_SUGGESTION,
        )
    blocks = [_task_info(task) for task in tasks]
    if missing:
        blocks.append(f"{', '.join(missing)}: {_NOT_FOUND_RESULT}.")
    return "\n\n".join(blocks)


def _task_info(task: dict[str, Any]) -> str:
    """One task's sections: the task, its detail and transfer, and a BT task's tables."""
    add = task.get("additional", {}) or {}
    transfer = add.get("transfer", {}) or {}
    size_total = int(task.get("size", 0))
    size_down = int(transfer.get("size_downloaded", 0))

    sections: list[str] = []

    # Header block
    header_pairs = [
        ("ID", task.get("id", "—")),
        ("Title", _title(task)),
        ("Type", task.get("type", "—")),
        ("Status", format_task_status(task.get("status"), task_error_detail(task))),
        ("Size", format_task_size(size_total, size_down, task.get("status"))),
    ]
    sections.append(format_key_value(header_pairs, title="Task"))

    # Detail block
    detail = add.get("detail", {}) or {}
    if detail:
        detail_pairs = [
            ("Destination", detail.get("destination", "—")),
            ("URI", redact_uri(str(detail.get("uri", "—")))),
            ("Priority", detail.get("priority", "—")),
            ("Created", _format_epoch(detail.get("create_time"))),
            ("Started", _format_epoch(detail.get("started_time"))),
            ("Completed", _format_epoch(detail.get("completed_time"))),
        ]
        sections.append(format_key_value(detail_pairs, title="Detail"))

    # Transfer block
    if transfer:
        size_up = int(transfer.get("size_uploaded", 0))
        size_unknown = task_size_unknown(size_total, size_down, task.get("status"))
        transfer_pairs = [
            (
                "Downloaded",
                format_transfer_progress(size_down, size_total, size_unknown=size_unknown),
            ),
            ("Uploaded", format_size(size_up)),
            ("Speed (down)", format_speed(int(transfer.get("speed_download", 0)))),
            ("Speed (up)", format_speed(int(transfer.get("speed_upload", 0)))),
        ]
        sections.append(format_key_value(transfer_pairs, title="Transfer"))

    # File table (BT)
    files = add.get("file", []) or []
    if files:
        file_rows = [
            [
                f.get("filename", "—"),
                format_size(int(f.get("size", 0))),
                format_transfer_progress(int(f.get("size_downloaded", 0)), int(f.get("size", 0))),
                f.get("priority", "—"),
            ]
            for f in files
        ]
        sections.append(
            format_table(
                headers=["File", "Size", "Progress", "Priority"],
                rows=file_rows,
                title="Files",
            )
        )

    # Tracker table (BT)
    trackers = add.get("tracker", []) or []
    if trackers:
        tracker_rows = [
            [
                redact_tracker(str(tr.get("url", "—"))),
                tr.get("status", "—"),
                str(tr.get("peers", 0)),
                str(tr.get("seeds", 0)),
            ]
            for tr in trackers
        ]
        sections.append(
            format_table(
                headers=["Tracker", "Status", "Peers", "Seeds"],
                rows=tracker_rows,
                title="Trackers",
            )
        )

    # Peer table (BT)
    peers = add.get("peer", []) or []
    if peers:
        peer_rows = [
            [
                p.get("address", "—"),
                p.get("agent", "—"),
                f"{int(float(p.get('progress', 0)) * 100)}%",
                format_speed(int(p.get("speed_download", 0))),
                format_speed(int(p.get("speed_upload", 0))),
            ]
            for p in peers
        ]
        sections.append(
            format_table(
                headers=["Peer", "Client", "Progress", "Down", "Up"],
                rows=peer_rows,
                title="Peers",
            )
        )

    return "\n\n".join(sections)


# DS2 Task.create answers these when it can't serve the request at all; only
# then is a v1 retry safe. Any other failure may have happened after DSM
# committed the task, so retrying could create duplicate downloads (#123).
_DS2_NOT_AVAILABLE_CODES = frozenset({102, 103, 104})


def _create_failed(operation: str, e: SynologyError, destination: str | None) -> NoReturn:
    """Raise a failed create as a structured error; a missing destination names it (#334)."""
    if e.code == 403:  # "Destination doesn't exist": not_found, from error_from_code
        error_response(
            e.error_code,
            f"{operation} failed (DSM error 403): {e}",
            retryable=False,
            param="destination",
            value=destination,
            suggestion=e.suggestion or CHECK_THE_NAS,
            help_url=e.help_url,
        )
    synology_error_response(operation, e)


def _created_message(task_ids: list[str], n_uris: int) -> str:
    if task_ids:
        return f"Created {len(task_ids):,} download task(s): {', '.join(task_ids)}."
    return (
        f"Created download task(s) for {n_uris:,} URI(s); DSM did not return task IDs "
        "— use list_downloads to find them."
    )


async def _resolve_destination(
    client: DsmClient, destination: str | None
) -> tuple[str | None, str]:
    """Fill in the user's default destination; return it and a note for the result.

    Verified on DS 3.9 and 4.1 (#133): DS2 ``Task.create`` answers 120 to any
    user who omits ``destination``, even an admin with a default set, so the
    default is always passed explicitly. With no default and no destination
    the task is refused before anything is sent. DS also never starts a
    non-manager's tasks (they stay ``waiting``) until that user's default
    destination is set; then the result says so. When the config can't be
    read, the request goes out unchanged.
    """
    if "SYNO.DownloadStation.Info" not in client.apis:
        return destination, ""
    try:
        config = await client.request("SYNO.DownloadStation.Info", "getconfig", version=1)
    except SynologyError as e:
        logger.debug("Info.getconfig failed (%s); creating without a resolved destination", e)
        return destination, ""
    default = config.get("default_destination") or None
    if default is not None:
        if destination is None and unescaped_length(str(default)) != len(str(default)):
            # It came escaped (#604): sent back, it would name another folder, or none.
            error_response(
                ErrorCode.INVALID_PARAMETER,
                f"Your default destination ({default}) may hold a character replies show "
                "escaped, so it can't be sent back as it is.",
                retryable=False,
                param="destination",
                suggestion="Pass `destination`, written plainly, without the backslash escapes "
                "shown here (they'd become part of the name); or rename that folder in DSM, or "
                "set another default with set_download_config.",
            )
        if destination is None and bin_index(str(default).strip("/").split("/")) is not None:
            # Set in DSM, or before #880: every new task would land in the bin.
            error_response(
                ErrorCode.INVALID_PARAMETER,
                f"Create download refused: your default destination ({shown(str(default))}) "
                "is inside a "
                "recycle bin. No download was created.",
                retryable=False,
                param="destination",
                suggestion="Pass a `destination` outside the bin, or set another default "
                f"with set_download_config. {BIN_IS}",
            )
        return (destination if destination is not None else str(default)), ""

    non_manager = await ds_is_manager(client) is False
    setup = (
        "Set your default destination first, e.g. "
        'set_download_config(default_destination="<share>").'
    )
    if destination is None:
        error_response(
            ErrorCode.INVALID_PARAMETER,
            "Create download failed: no `destination` given and there is no default "
            "destination to use, so DSM would reject the task."
            + (
                " Download Station also won't start your tasks until a default destination is set."
                if non_manager
                else ""
            ),
            retryable=False,
            param="destination",
            suggestion=setup if non_manager else "Pass `destination` (a share name).",
        )
    if not non_manager:
        return destination, ""
    return destination, (
        " Note: Download Station won't start your tasks until your default destination "
        f"is set; they stay waiting. {setup}"
    )


# The only files create_download uploads (#257).
_TORRENT_SUFFIXES = (".torrent", ".nzb")

# Where a new URI starts in create_download's comma-separated list: a scheme with
# "//" (http, https, ftp, ...) or one of the link schemes without it.
_URI_START = re.compile(
    r"\s*(?:[a-z][a-z0-9+.-]*://|(?:magnet|ed2k|thunder|flashget|qqdl):)", re.IGNORECASE
)


def _trim_edges(piece: str) -> str:
    """Drop whitespace and commas, interleaved, from both ends, in linear time: an
    end-anchored regex backtracks quadratically on a long run of them mid-string."""
    start, end = 0, len(piece)
    while start < end and (piece[start].isspace() or piece[start] == ","):
        start += 1
    while end > start and (piece[end - 1].isspace() or piece[end - 1] == ","):
        end -= 1
    return piece[start:end]


def split_uris(text: str) -> list[str]:
    """Split create_download's ``uri`` on the commas that start another URI (#397).

    A comma is legal inside a URL (``https://h/a,b.iso``) and common in a magnet's
    ``dn`` name, so only a comma followed by a scheme separates two URIs; any other
    comma stays in the URI it's in. Blank entries and stray commas at either end of
    an entry are dropped.
    """
    pieces: list[str] = []
    for piece in text.split(","):
        if pieces and not _URI_START.match(piece):
            pieces[-1] += "," + piece
        else:
            pieces.append(piece)
    # Any whitespace, a pasted no-break space included, and commas between it (QA rounds
    # 2 and 3 on #459).
    return [u for u in (_trim_edges(p) for p in pieces) if u]


async def create_download(
    client: DsmClient,
    *,
    uri: str | None = None,
    torrent_file_path: str | None = None,
    destination: str | None = None,
    username: str | None = None,
    password: str | None = None,
    local_roots: list[Path] | None = None,
    nas_host: str | None = None,
    allow_local_addresses: bool = False,
) -> str:
    """Create one or more download tasks.

    Pass exactly one of:
    - ``uri``: comma-separated URIs (HTTP, FTP, magnet, etc.)
    - ``torrent_file_path``: local path to a .torrent or .nzb file (multipart upload)

    URIs go to ``SYNO.DownloadStation2.Task.create`` as a form POST (a GET URL
    past ~8 KB gets HTTP 414, #123), which returns the new task IDs. v1
    ``Task.create`` (also POST) is the fallback when DS2 is unavailable, and
    the path for ``username``/``password`` sources, whose DS2 fields are
    unverified. Files go to DS2 only (v1 file upload is broken on DSM 7.2.2).

    A ``torrent_file_path`` must end in ``.torrent`` or ``.nzb`` and lie inside
    ``local_roots`` (the allowed local folders, #257); both are checked before the file
    is read or its existence checked. ``local_roots`` of ``None`` is unconfined (direct
    callers); the tool always passes them.

    Every URI goes through ``sources.refuse_local_sources`` before any DSM request (#648):
    one naming the NAS (``nas_host``) or its local network is refused unless
    ``allow_local_addresses`` (the module setting) is on. Direct callers get the
    refusal too unless they pass it.
    """
    if uri is None and torrent_file_path is None:
        error_response(
            ErrorCode.INVALID_PARAMETER,
            "Create download failed: must supply either `uri` or `torrent_file_path`.",
            retryable=False,
            valid=["uri", "torrent_file_path"],
            suggestion=NoSuggestion("the message says what to pass"),
        )
    if uri is not None and torrent_file_path is not None:
        error_response(
            ErrorCode.INVALID_PARAMETER,
            "Create download failed: supply exactly one of `uri` or `torrent_file_path`, not both.",
            retryable=False,
            suggestion=NoSuggestion("the message says what to pass"),
        )
    if destination is not None:
        destination = normalize_destination(destination, operation="Create download")

    if torrent_file_path is not None:
        if username is not None or password is not None:
            error_response(
                ErrorCode.INVALID_PARAMETER,
                "Create download failed: `username`/`password` only apply to `uri` "
                "sources (HTTP/FTP authentication), not to torrent files.",
                retryable=False,
                param="username" if username is not None else "password",
                suggestion="Leave username and password out for a torrent file.",
            )
        raw = Path(torrent_file_path)
        if raw.suffix.lower() not in _TORRENT_SUFFIXES:
            error_response(
                ErrorCode.INVALID_PARAMETER,
                f"Create download refused: {shown_local(torrent_file_path)} isn't a .torrent "
                "or .nzb file.",
                retryable=False,
                param="torrent_file_path",
                value=torrent_file_path,
                suggestion="Pass a local .torrent or .nzb file, or a magnet or URL as `uri`.",
            )
        # Unexpanded: an unknown ~user is refused like any path outside (#257 review).
        refuse_outside_roots(
            "Create download",
            "torrent_file_path",
            torrent_file_path,
            raw,
            local_roots,
            module="downloadstation",
            hide_unknown_users=True,
        )
        try:
            path = raw.expanduser()
        except RuntimeError as e:  # only reachable unconfined (local_roots=None)
            error_response(
                ErrorCode.INVALID_PARAMETER,
                f"Create download refused: {shown_local(torrent_file_path)} can't be expanded: {e}",
                retryable=False,
                param="torrent_file_path",
                value=torrent_file_path,
                suggestion="Pass an absolute local path, or one starting with ~/.",
            )
        # The rule is about the file that's sent: a .torrent link to another file type
        # inside the folders is refused too (#257 review).
        if path.resolve().suffix.lower() not in _TORRENT_SUFFIXES:
            error_response(
                ErrorCode.INVALID_PARAMETER,
                f"Create download refused: {shown_local(torrent_file_path)} links to a file "
                "that isn't a .torrent or .nzb file.",
                retryable=False,
                param="torrent_file_path",
                value=torrent_file_path,
                suggestion="Pass the .torrent or .nzb file itself.",
            )
        if not path.is_file():
            error_response(
                ErrorCode.NOT_FOUND,
                "Create download failed: torrent file not found at "
                f"{shown_local(torrent_file_path)}.",
                retryable=False,
                param="torrent_file_path",
                value=torrent_file_path,
                suggestion="Pass the path of a file on the computer this server runs on.",
            )
        destination, note = await _resolve_destination(client, destination)
        try:
            data = await create_with_file(client, path, destination=destination)
        except SynologyError as e:
            _create_failed(f"Create download ({shown(path.name)})", e, destination)
        task_ids = [str(t) for t in data.get("task_id", [])]
        return f"{_created_message(task_ids, 1)} Source: file {shown(path.name)}.{note}"

    uris = split_uris(uri or "")
    if not uris:
        error_response(
            ErrorCode.INVALID_PARAMETER,
            "Create download failed: `uri` is empty.",
            retryable=False,
            param="uri",
            suggestion="Pass a download link, or torrent_file_path for a local file.",
        )
    refuse_local_sources(uris, nas_host=nas_host, allow_local_addresses=allow_local_addresses)

    destination, note = await _resolve_destination(client, destination)

    if username is None and password is None:
        try:
            ds2_version = client.apis.negotiate_version(
                "SYNO.DownloadStation2.Task", min_version=2, max_version=2
            )
        except ApiNotFoundError as e:
            logger.debug("DS2 Task.create unavailable (%s); using v1 Task.create", e)
        else:
            ds2_params = {
                "type": json.dumps("url"),
                "url": json.dumps(uris),
                "create_list": "false",
            }
            if destination is not None:
                ds2_params["destination"] = json.dumps(destination)
            try:
                data = await client.request_form_post(
                    "SYNO.DownloadStation2.Task", "create", ds2_version, ds2_params
                )
            except SynologyError as e:
                if e.code not in _DS2_NOT_AVAILABLE_CODES:
                    _create_failed("Create download", e, destination)
                logger.debug("DS2 Task.create answered %s; using v1 Task.create", e.code)
            else:
                task_ids = [str(t) for t in data.get("task_id", [])]
                return _created_message(task_ids, len(uris)) + note

    # v1 takes one comma-separated string: a comma inside a URI goes as "\," (DSM keeps
    # it as a plain comma; unescaped, the create fails; #397). Whether DSM also reads
    # "\\" as a backslash is unverified, so backslashes are sent as they are.
    v1_params: dict[str, str] = {"uri": ",".join(u.replace(",", "\\,") for u in uris)}
    if destination is not None:
        v1_params["destination"] = destination
    if username is not None:
        v1_params["username"] = username
    if password is not None:
        v1_params["password"] = password
    try:
        await client.request_form_post("SYNO.DownloadStation.Task", "create", 1, v1_params)
    except SynologyError as e:
        _create_failed("Create download", e, destination)
    return _created_message([], len(uris)) + note


async def delete_download(
    client: DsmClient,
    *,
    task_ids: list[str],
    force_complete: bool = False,
) -> str:
    """Remove one or more download tasks.

    Behavior verified live on DSM 7.2.2 (DS 4.1) and DSM 7.1 (DS 3.9): files
    from **finished** tasks are always kept, and an **unfinished** HTTP task's
    partial data is discarded. ``force_complete`` is passed through to DSM,
    whose API guide says it moves the incomplete file into the destination.
    Whether it does depends on the source: from the NAS's own File Station
    URL both DS versions discarded it anyway, downloading or paused (#128);
    from a sized download served inside the vdsm guest, DSM 7.1 to 7.4.1
    moved it (#208). The result therefore claims neither.
    On a **finished** task, ``force_complete=True`` is refused per task with
    error 405 and the task stays listed (both DS versions; #130), so the title
    counts only the tasks DSM actually removed and the result says to retry
    those with ``force_complete=False``.
    """
    refuse_bad_task_ids(task_ids, operation="Delete download")

    ids_joined = ",".join(task_ids)

    try:
        data = await client.request(
            "SYNO.DownloadStation.Task",
            "delete",
            version=1,
            params={
                "id": ids_joined,
                "force_complete": str(force_complete).lower(),
            },
        )
    except SynologyError as e:
        synology_error_response("Delete download", e)

    results = data if isinstance(data, list) else data.get("results", [])
    rows, errors = _per_task_rows(results)

    unfinished = (
        "force_complete requested, but DSM may still discard partial data; check the destination"
        if force_complete
        else "partial data of unfinished tasks discarded"
    )
    if results and len(errors) == len(results):
        title = f"Delete download — 0 of {len(task_ids):,} task(s) removed; nothing was deleted"
    else:
        removed = (
            f"{len(results) - len(errors):,} of {len(task_ids):,} task(s) removed"
            if results
            else f"{len(task_ids):,} task(s) removed"
        )
        title = f"Delete download — {removed}; completed files kept; {unfinished}"
    table = format_table(headers=["Task ID", "Result"], rows=rows, title=title) + _not_found_hint(
        errors
    )
    if force_complete and 405 in errors:
        # Live on DS 3.9 and 4.1 (#130): force_complete on a finished task is
        # refused per task with 405 and the task stays listed.
        hint = format_status(
            "DSM refuses force_complete for finished tasks (error 405); those tasks "
            "are still listed: retry them with force_complete=false.",
            success=False,
        )
        return f"{table}\n\n{hint}"
    return table


async def _pause_again(client: DsmClient, task_ids: list[str]) -> None:
    """The second pause. The read before the reply decides each row, so a failure here is only
    logged."""
    try:
        data = await client.request(
            "SYNO.DownloadStation.Task",
            "pause",
            version=1,
            params={"id": ",".join(task_ids)},
            read_timeout=_PAUSE_READ_TIMEOUT,
        )
        results = data if isinstance(data, list) else data.get("results", [])
        for result in results:
            if error := result.get("error"):
                # A code, or only the type of anything else, which could echo a URL.
                logger.warning(
                    "Second pause of %s: DSM error %s",
                    _ids_for_log([str(result.get("id"))]),
                    error if isinstance(error, int) else type(error).__name__,
                )
    except Exception as e:  # The rows still come back, as in `_read_tasks`.
        logger.warning(
            "Couldn't pause %s a second time: %s", _ids_for_log(task_ids), _why_it_failed(e)
        )


async def _hold_pause(client: DsmClient, task_ids: list[str]) -> bool:
    """Watch tasks just paused; False if a read failed, so nothing is known.

    DS can undo a pause: `pause` answers ok, then the task goes to `downloading` and stays
    there, usually after reading `paused` for a moment (#243; the spec has the numbers per
    version). That's a task still starting, or one that's left `waiting` with others starting
    nearby, so every task is watched. A task that goes to `downloading` gets one more pause, and
    any other status gets none. The watch stops at the first failed read, and past
    _PAUSE_HOLD_BUDGET: on a stalled or slow NAS, each further read adds to the wait, and the reply
    would miss the client's time limit. By the budget the 3 s have gone by, so the read before the
    reply still says what's known.
    """
    start = time.monotonic()
    deadline = start + _PAUSE_HOLD_BUDGET
    remaining = task_ids
    paused_again: set[str] = set()
    check = 0
    last_check = _PAUSE_HOLD_CHECKS
    owed_until = 0
    while check < last_check:
        check += 1
        await asyncio.sleep(_PAUSE_HOLD_INTERVAL)
        tasks = await _read_tasks(
            client, remaining, read_timeout=_PAUSE_READ_TIMEOUT, deadline=deadline
        )
        if tasks is None:
            logger.warning(
                "Stopped watching paused tasks %s: couldn't read them", _ids_for_log(remaining)
            )
            return False
        # A task the read leaves out would cost one read per ID on every later check.
        remaining = [t for t in remaining if t in tasks]
        again = [
            t
            for t in remaining
            if t not in paused_again and tasks[t].get("status") == "downloading"
        ]
        if again:
            logger.info(
                "Pause undone for %s (reads downloading): pausing again", _ids_for_log(again)
            )
            paused_again.update(again)
            await _pause_again(client, again)
            # A second pause gets its own time to be undone in: these checks, or past the budget,
            # at least the same wait before the read before the reply.
            owed_until = check + _CHECKS_AFTER_SECOND_PAUSE
            last_check = max(last_check, owed_until)
        if not remaining:
            return True
        elapsed = time.monotonic() - start
        if elapsed > _PAUSE_HOLD_BUDGET:
            logger.info(
                "Stopped watching paused tasks %s: past the time budget, %.1f s after %d check(s)",
                _ids_for_log(remaining),
                elapsed,
                check,
            )
            if owed_until > check:
                await asyncio.sleep(_PAUSE_HOLD_INTERVAL * (owed_until - check))
            return True
    return True


def _not_paused_row(status: object, task_id: str) -> str | None:
    """The reply row for a task DSM said ok to pause, if its status says otherwise."""
    if status == "paused":
        return None
    if not isinstance(status, str) or status not in TASK_STATUSES:
        # A reply goes to the model, so only a status Download Station has goes into it. The log
        # is how a real NAS would show an integer not seen yet (the spec's list read).
        logger.info(
            "Task %s reads an unknown status after the pause: %s",
            _ids_for_log([task_id]),
            status if isinstance(status, int) else type(status).__name__,
        )
        return "not confirmed paused: it reads an unknown status; see list_downloads"
    return {
        # DS 3.9.5 answers ok for a finished task, which stays finished (#413).
        "finished": "not paused: already finished",
        "error": "not paused: the task is in error; see list_downloads",
        "waiting": "not paused: it still reads waiting; pause it again",
        "downloading": _UNDONE,
    }.get(str(status), f"not confirmed paused: it reads {status}; see list_downloads")


async def _check_pause_rows(client: DsmClient, rows: list[list[str]], done: list[str]) -> None:
    """Watch the tasks DSM said ok to pause, and set each one's row from the last read."""
    # Each ID once, since getinfo gives a repeated ID a second entry.
    unique = list(dict.fromkeys(done))
    watched = await _hold_pause(client, unique)
    tasks = (
        await _read_tasks(
            client,
            unique,
            read_timeout=_PAUSE_READ_TIMEOUT,
            deadline=time.monotonic() + _PAUSE_HOLD_BUDGET,
        )
        if watched
        else None
    )
    for row in rows:
        if row[0] not in done:
            continue
        status = (tasks or {}).get(row[0], {}).get("status")
        if status is not None:
            row[1] = _not_paused_row(status, row[0]) or row[1]
            if row[1] == _UNDONE:
                # The signal that a NAS undoes a pause later than the watch looks.
                logger.warning("Pause of %s didn't hold, after the watch", _ids_for_log([row[0]]))
        else:
            # It may have been undone or gone, with nothing left to say so: not DSM's plain ok.
            row[1] = _UNCONFIRMED
            if tasks is not None:
                logger.info(
                    "Task %s %s after the pause",
                    _ids_for_log([row[0]]),
                    "reads no status" if row[0] in tasks else "was left out of the read",
                )


async def _task_state_change(
    client: DsmClient,
    *,
    task_ids: list[str],
    method: str,
    operation_label: str,
) -> str:
    """Shared shape for pause / resume / future state-toggle handlers."""
    refuse_bad_task_ids(task_ids, operation=operation_label)

    ids_joined = ",".join(task_ids)

    try:
        data = await client.request(
            "SYNO.DownloadStation.Task",
            method,
            version=1,
            params={"id": ids_joined},
        )
    except SynologyError as e:
        if method == "pause" and e.code == 101:
            # Pause fails the whole call with 101 when no ID can be paused (#136):
            # a missing ID, another user's task, or an own task that is finished or
            # already paused all look the same.
            error_response(
                ErrorCode.INVALID_PARAMETER,
                f"{operation_label} failed: none of the tasks ({ids_joined}) could be paused: "
                "no such task, it belongs to another user, or it can't be paused "
                "(finished, or already paused) (DSM error 101).",
                retryable=False,
                param="task_ids",
                value=task_ids,
                suggestion=(
                    "Check each task's status with list_downloads; only an active task "
                    "can be paused. An account that isn't a Download Station manager "
                    "sees only its own tasks."
                ),
            )
        synology_error_response(operation_label, e)

    results = data if isinstance(data, list) else data.get("results", [])
    rows, errors = _per_task_rows(results)
    done = [row[0] for row in rows if row[1] == "ok"]
    if method == "pause" and done:
        await _check_pause_rows(client, rows, done)
    return format_table(
        headers=["Task ID", "Result"],
        rows=rows,
        title=f"{operation_label} — {len(task_ids):,} task(s)",
    ) + _not_found_hint(errors)


async def pause_download(
    client: DsmClient,
    *,
    task_ids: list[str],
) -> str:
    """Pause one or more download tasks."""
    return await _task_state_change(
        client, task_ids=task_ids, method="pause", operation_label="Pause download"
    )


async def resume_download(
    client: DsmClient,
    *,
    task_ids: list[str],
) -> str:
    """Resume one or more paused download tasks."""
    return await _task_state_change(
        client, task_ids=task_ids, method="resume", operation_label="Resume download"
    )


async def edit_download(
    client: DsmClient,
    *,
    task_ids: list[str],
    destination: str | None = None,
) -> str:
    """Edit task parameters. Currently supports ``destination`` only.

    The guide documents only ``destination`` for ``Task.edit`` (v2+); other
    fields are follow-up work once verified against a live NAS.
    """
    refuse_bad_task_ids(task_ids, operation="Edit download")
    if destination is None:
        error_response(
            ErrorCode.INVALID_PARAMETER,
            "Edit download failed: no editable fields supplied "
            "(destination is the only currently-supported field).",
            retryable=False,
            valid=["destination"],
            suggestion=NoSuggestion("the message names the field"),
        )
    destination = normalize_destination(destination, operation="Edit download")

    ids_joined = ",".join(task_ids)

    # Task.edit is "2 and later" (v1 answers 103, #123). Pinned to exactly v2
    # like the other version pins; a NAS whose Task API tops out at v1 gets
    # negotiate_version's clean 104 instead of a raw "method does not exist".
    try:
        version = client.apis.negotiate_version(
            "SYNO.DownloadStation.Task", min_version=2, max_version=2
        )
    except ApiNotFoundError as e:
        error_response(
            ErrorCode.API_NOT_FOUND,
            f"Edit download failed: editing a task requires a newer Download Station "
            f"(SYNO.DownloadStation.Task v2). {e}",
            retryable=False,
            suggestion="Update Download Station in Package Center.",
        )

    try:
        data = await client.request(
            "SYNO.DownloadStation.Task",
            "edit",
            version=version,
            params={"id": ids_joined, "destination": destination},
        )
    except SynologyError as e:
        if e.code == 100:
            # Task.edit's answer to a destination that doesn't exist (vdsm 7.1 and
            # 7.2.2), where create says 403. 100 isn't specific, so keep its code.
            error_response(
                e.error_code,
                f"Edit download failed (DSM error 100): {e}. This is usually a "
                f"destination folder that doesn't exist ({destination!r}).",
                retryable=False,
                suggestion=(
                    "Pass a share-relative path such as 'video/Torrents' (not "
                    "'/volume1/video/Torrents') and check the folder exists with File "
                    "Station's list_files. If the folder is new: Download Station doesn't "
                    "create missing folders, so create it first with File Station's "
                    "create_folder or, without that, ask the user to create it in DSM, then "
                    "retry."
                ),
                help_url=e.help_url,
            )
        synology_error_response("Edit download", e)

    results = data if isinstance(data, list) else data.get("results", [])
    rows, errors = _per_task_rows(results)
    title = f"Edit download — {len(task_ids):,} task(s), destination={destination}"
    unreported = [t for t in dict.fromkeys(task_ids) if t not in {row[0] for row in rows}]
    if unreported:
        # DS 3.9.5 answers an edit of a finished task with success and no per-task
        # result, and changes nothing (#412): read those tasks back to say what happened.
        tasks = await _read_tasks(client, unreported)
        if tasks is None and not rows:
            return format_status(
                f"{title}: DSM accepted the request but reported no per-task result, and "
                "the tasks couldn't be read back. Check each with get_download_info.",
                success=False,
            )
        rows += [
            [
                task_id,
                _edit_result(tasks.get(task_id), destination)
                if tasks is not None
                else "no result from DSM; check with get_download_info",
            ]
            for task_id in unreported
        ]
    return format_table(headers=["Task ID", "Result"], rows=rows, title=title) + _not_found_hint(
        errors
    )


def _same_destination(a: str, b: str) -> bool:
    """Whether two share-relative destinations name the same folder.

    DSM takes a share name in any case and stores it as typed, but folder names below it
    are case-sensitive (vdsm: ``QaCase418`` and ``qacase418`` are two folders; QA on #418).
    """
    share_a, _, rest_a = a.strip("/").partition("/")
    share_b, _, rest_b = b.strip("/").partition("/")
    return share_a.casefold() == share_b.casefold() and rest_a == rest_b


def _edit_result(task: dict[str, Any] | None, destination: str) -> str:
    """One task's edit result, from the task read back after an edit with no results."""
    if task is None:
        return _NOT_FOUND_RESULT
    now = str(((task.get("additional") or {}).get("detail") or {}).get("destination", ""))
    if _same_destination(now, destination):
        return "ok"
    if task.get("status") == "finished":
        return "not changed: finished (Download Station doesn't move a finished task's file)"
    # Quoted when padded (`shown`): destinations are taken exactly now (#510), so a stray
    # space is the difference between the asked-for folder and this one.
    return f"not changed: destination is still {shown(now) if now else '—'}"
