"""download_recording (#812): a stretch of a camera's recorded video, saved as an MP4.

Surveillance Station's ``Recording RangeExport`` prepares the file on the NAS,
``GetRangeExportProgress`` says when it's ready and ``OnRangeExportDone`` sends it
(spec, ``download_recording``).
"""

from __future__ import annotations

import errno
import logging
import os
from typing import TYPE_CHECKING, Any, NoReturn

import anyio
import anyio.to_thread
import httpx

from mcp_synology.core.client import trace_calls
from mcp_synology.core.display import shown_local, shown_local_beside
from mcp_synology.core.errors import DsmReplyError, ErrorCode, SynologyError
from mcp_synology.core.formatting import (
    DOWNLOADED_CONTENTS_ARE_DATA,
    error_response,
    format_size,
    synology_error_response,
)
from mcp_synology.modules.filestation.helpers import dsm_str
from mcp_synology.modules.surveillance.cameras import local_folder, local_name, refuse_existing
from mcp_synology.modules.surveillance.helpers import (
    NOT_SENT,
    VERSIONS,
    api_name,
    as_dict,
    call,
    camera_label,
    cameras_or_refuse,
    check_camera_id,
    dicts,
    duration,
    failure,
    parse_utc,
    raw_call,
    refuse_permission,
    require_installed,
    resolve_cameras,
    utc,
    utc_stamp,
)

if TYPE_CHECKING:
    from pathlib import Path

    from mcp_synology.core.client import DsmClient

logger = logging.getLogger(__name__)

OP = "Download recording"

# The module setting's default and range (spec, D3): 900 s is the longest export captured.
DEFAULT_MAX_SECONDS = 300
MAX_SECONDS_LIMIT = 900

# Time limits (spec, step 3), from the call's start: the camera check, the lookup pages and
# RangeExport start within PREPARE; no progress read starts after PROGRESS; RangeExport and
# each progress read are cut off at REQUEST_CUTOFF. claude.ai stops waiting for a tool call
# at 60 s.
PREPARE_DEADLINE = 30.0
PROGRESS_DEADLINE = 45.0
REQUEST_CUTOFF = 15.0
# The guide asks for a progress read at least every 20 s to keep the export alive.
POLL_INTERVAL = 2.0
# Each wait while the file streams (connecting, each read of its body), as get_camera_image's
# image: nothing bounds the whole transfer.
FETCH_TIMEOUT = 30.0

# Recording List pages read to find a recording by ID (newest first, IDs grow with time).
LOOKUP_PAGE = 500
LOOKUP_PAGES = 4

# The export's name on the NAS: the saved file is named locally, never by it. JSON-quoted,
# as the module's APIs parse values as JSON (#121).
EXPORT_NAME = dsm_str("mcp-export")

_CLEARS = "Surveillance Station clears an unfinished export itself."


class _CutOffError(Exception):
    """A request cut off by its time limit; ``sent`` unless the cut came during a
    re-login (spec, shared rules)."""

    def __init__(self, sent: bool) -> None:
        super().__init__("cut off")
        self.sent = sent


class _LoginFailedError(Exception):
    """The request met an expired session and logging in again failed: DSM refused the
    request itself, and it wasn't sent again (pre-QA r2). The login's error is the cause."""


async def _bounded(
    client: DsmClient,
    short: str,
    method: str,
    params: dict[str, Any],
    *,
    login_failures: bool = False,
) -> Any:
    """One request cut off at ``REQUEST_CUTOFF``, its re-login included (``_CutOffError``).
    With ``login_failures``, an error raised while logging in again is a
    ``_LoginFailedError``."""
    with trace_calls() as trace:
        try:
            with anyio.move_on_after(REQUEST_CUTOFF) as scope:
                return await raw_call(client, short, method, params)
        except Exception as e:
            if login_failures and trace.relogin:
                raise _LoginFailedError from e
            raise
        if scope.cancelled_caught:
            raise _CutOffError(sent=not trace.relogin)
    raise AssertionError("unreachable")  # pragma: no cover


def _refuse(message: str, *, param: str | None = None, suggestion: str | None = None) -> NoReturn:
    error_response(
        ErrorCode.INVALID_PARAMETER,
        f"{OP} failed: {message}",
        retryable=False,
        param=param,
        suggestion=suggestion,
    )


def _after_export(cause: str, code: ErrorCode, *, suggestion: str | None = None) -> NoReturn:
    """A failure once an export may have started: never retryable (spec, step 3)."""
    error_response(
        code,
        f"{OP} failed: {cause}. Nothing was saved. {_CLEARS}",
        retryable=False,
        suggestion=suggestion or "Try again once the NAS answers: a new call starts a new export.",
    )


def _lost_code(e: BaseException) -> ErrorCode:
    """The code for a request that got no usable answer: ``timeout`` for a time-out."""
    return ErrorCode.TIMEOUT if isinstance(e, httpx.TimeoutException) else ErrorCode.UNAVAILABLE


def _range_text(start: int, end: int) -> str:
    return f"start={utc(start)}, end={utc(end)}"


def _check_stretch(
    start: int, end: int, limit: int, fits: tuple[int, int], *, param: str = "end"
) -> None:
    """The range checks (spec, step 2): ``end`` after ``start``, and no longer than the
    limit, with ``fits`` the range the refusal suggests; ``param`` is the argument a
    too-long refusal names (one the caller gave: live run, 2026-12-07)."""
    if end <= start:
        # DSM answers 401 for a reversed range (verified).
        _refuse("end must be after start.", param="end")
    if end - start > limit:
        _refuse(
            f"the stretch is {duration(end - start)}, longer than the {duration(limit)} "
            f"({limit} s) one call may save.",
            param=param,
            suggestion=f"Ask for {_range_text(*fits)}, or another stretch of at most {limit} s.",
        )


async def _find_recording(client: DsmClient, recording_id: int) -> dict[str, Any]:
    """The recording's row, paging Recording List newest first (spec, step 1)."""
    if recording_id <= 0:  # IDs start at 1: no page would hold it
        _no_recording(recording_id)
    for page in range(LOOKUP_PAGES):
        offset = page * LOOKUP_PAGE
        data = as_dict(
            await call(client, OP, "Recording", "List", {"offset": offset, "limit": LOOKUP_PAGE})
        )
        rows = dicts(data.get("events"))
        for row in rows:
            rid = row.get("id")
            if str(rid) == str(recording_id):
                return row
            if type(rid) is int and rid < recording_id:
                _no_recording(recording_id)
        total = data.get("total")
        seen = offset + len(rows)
        if len(rows) < LOOKUP_PAGE or (type(total) is int and seen >= total):
            _no_recording(recording_id)
    _refuse(
        f"recording {recording_id} is older than the newest {LOOKUP_PAGE * LOOKUP_PAGES:,} "
        "recordings, which is as far back as this tool looks for an ID.",
        param="recording_id",
        suggestion="Pass camera_id with start and end as list_recordings shows them.",
    )


def _no_recording(recording_id: int) -> NoReturn:
    error_response(
        ErrorCode.NOT_FOUND,
        f"{OP} failed: there's no recording {recording_id} (it may have been deleted).",
        retryable=False,
        param="recording_id",
        value=recording_id,
        suggestion="Use an ID from list_recordings.",
    )


def _epoch(row: dict[str, Any], key: str) -> int:
    value = row.get(key)
    if type(value) is not int or value <= 0:
        error_response(
            ErrorCode.UNAVAILABLE,
            f"{OP} failed: Surveillance Station's row for the recording has no {key} this "
            "tool can read.",
            retryable=False,
            suggestion="Pass camera_id with start and end as list_recordings shows them.",
        )
    return value


def _recording_stretch(
    row: dict[str, Any], start: int | None, end: int | None, limit: int
) -> tuple[int, int]:
    """``start`` and ``end`` within the recording, its own times filling in what's missing
    (spec, step 2)."""
    r_start, r_end = _epoch(row, "startTime"), _epoch(row, "stopTime")
    inside = f"recording {row.get('id')} runs from {utc(r_start)} to {utc(r_end)}"
    for name, value in (("start", start), ("end", end)):
        if value is not None and not r_start <= value <= r_end:
            _refuse(
                f"{name} is outside the recording: {inside}.",
                param=name,
                suggestion="Give start and end inside the recording, or leave them out.",
            )
    s = r_start if start is None else start
    e = r_end if end is None else end
    if e <= s and end is None:  # end filled in from the recording
        _refuse(f"start must be before the recording's end ({utc(r_end)}).", param="start")
    if e <= s and start is None:
        _refuse(f"end must be after the recording's start ({utc(r_start)}).", param="end")
    # Used only when e - s > limit, so either stretch lies inside the recording.
    fits = (e - limit, e) if start is None and end is not None else (s, s + limit)
    given = "end" if end is not None else "start" if start is not None else "recording_id"
    _check_stretch(s, e, limit, fits, param=given)
    return s, e


def mp4_end(path: Path) -> int | None:
    """Where the MP4 at ``path`` ends, from its top-level boxes (spec, step 5); None when it
    doesn't start with ``ftyp`` or has no ``moov`` before the walk stops.

    The walk stops at a header whose type isn't four printable ASCII characters, or whose
    size is below its header's length or past the file's end: the export's zero padding
    (type and size all zeros) stops it at once. A size of 0 with a printable type is a box
    running to the end of the file (ISO/IEC 14496-12), so nothing after it is padding."""
    size = path.stat().st_size
    pos = 0
    first = True
    moov = False
    with path.open("rb") as f:
        while pos + 8 <= size:
            f.seek(pos)
            head = f.read(16)
            length = int.from_bytes(head[:4], "big")
            kind = head[4:8]
            header = 8
            if length == 1:  # a 64-bit largesize follows the type
                if len(head) < 16:
                    break
                length = int.from_bytes(head[8:16], "big")
                header = 16
            if not all(0x20 <= b <= 0x7E for b in kind):
                break
            if first and kind != b"ftyp":
                return None
            first = False
            if length == 0:  # runs to the end of the file
                moov = moov or kind == b"moov"
                pos = size
                break
            if length < header or pos + length > size:
                break
            moov = moov or kind == b"moov"
            pos += length
    return pos if moov else None


async def download_recording(
    client: DsmClient,
    recording_id: int | None = None,
    camera_id: int | None = None,
    start: str | None = None,
    end: str | None = None,
    dest_folder: str | None = None,
    overwrite: bool = False,
    allowed_roots: list[Path] | None = None,
    max_seconds: int = DEFAULT_MAX_SECONDS,
) -> str:
    began = anyio.current_time()

    # Step 2: refused before anything is sent.
    if (recording_id is None) == (camera_id is None):
        _refuse(
            "give recording_id or camera_id, not both."
            if recording_id is not None
            else "give recording_id (from list_recordings) or camera_id with start and end.",
            param="recording_id",
        )
    t_start = parse_utc(OP, start, param="start")
    t_end = parse_utc(OP, end, param="end", end=True)
    for name, value in (("start", t_start), ("end", t_end)):
        if value is not None and value <= 0:
            _refuse(f"{name} must be after 1970-01-01 00:00:00 UTC.", param=name)
    if camera_id is not None:
        check_camera_id(OP, "camera_id", camera_id)
        missing = [n for n, v in (("start", t_start), ("end", t_end)) if v is None]
        if missing:
            _refuse(
                f"with camera_id, {' and '.join(missing)} {'is' if len(missing) == 1 else 'are'}"
                " required.",
                param=missing[0],
                suggestion="Give the stretch's start and end (ISO 8601; no zone means UTC).",
            )
        assert t_start is not None and t_end is not None
        _check_stretch(t_start, t_end, max_seconds, (t_start, t_start + max_seconds))
    elif isinstance(recording_id, bool) or not isinstance(recording_id, int):
        _refuse("recording_id must be a recording ID (a whole number) from list_recordings.")
    local_dir = local_folder(OP, dest_folder, allowed_roots)
    for short in ("Camera", "Recording"):
        require_installed(client, OP, api_name(short))

    # Steps 1 and 2: the recording and the camera, within PREPARE_DEADLINE.
    with anyio.move_on_after(PREPARE_DEADLINE - (anyio.current_time() - began)) as prep:
        if recording_id is not None:
            row = await _find_recording(client, recording_id)
            t_start, t_end = _recording_stretch(row, t_start, t_end, max_seconds)
            cam_id = _camera_of(row)
            cam = await _recording_camera(client, recording_id, cam_id)
        else:
            cam_id = camera_id  # type: ignore[assignment]
            (cam,) = await resolve_cameras(client, OP, "camera_id", [cam_id])
    if prep.cancelled_caught or anyio.current_time() - began >= PREPARE_DEADLINE:
        error_response(
            ErrorCode.TIMEOUT,
            f"{OP} failed: Surveillance Station didn't answer the checks before the export "
            f"within {PREPARE_DEADLINE:.0f} s; nothing was started.",
            retryable=True,
            suggestion="Try again; if it keeps happening, the NAS may be busy.",
        )
    assert t_start is not None and t_end is not None
    stem = f"-{utc_stamp(t_start)}-{utc_stamp(t_end)}"
    dest = local_dir / local_name(cam.get("newName"), cam_id, f"{stem}.mp4")
    _refuse_existing(dest, overwrite)

    dlid = await _start_export(client, cam, cam_id, t_start, t_end)
    ext = await _wait_for_export(client, dlid, began, t_start, t_end)
    if ext == "zip":
        dest = dest.with_name(local_name(cam.get("newName"), cam_id, f"{stem}.zip"))
        if not overwrite and os.path.lexists(dest):
            _after_export(
                f"Surveillance Station sent a .zip (the stretch mixes resolutions or codecs), "
                f"and a file with its name is already there: {shown_local(dest)}",
                ErrorCode.ALREADY_EXISTS,
                suggestion="Pass overwrite=true to replace it, or choose another folder.",
            )
    replaced = os.path.lexists(dest)
    written = await _fetch(client, dlid, dest, overwrite)

    note = ""
    if ext == "zip":
        note = (
            "\nSurveillance Station sent a .zip: the stretch mixes resolutions or codecs, so "
            "it's saved as it came."
        )
    else:
        try:
            # Off the event loop: a body of many tiny boxes takes a while (pre-QA r2).
            end_at = await anyio.to_thread.run_sync(mp4_end, dest)
            if end_at is not None and end_at < written:
                fd = os.open(dest, os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0))
                try:
                    os.ftruncate(fd, end_at)
                finally:
                    os.close(fd)
                written = end_at
        except OSError as e:
            logger.warning("Couldn't trim the saved export %s: %s", dest, e)
            note = (
                "\nSaved as Surveillance Station sent it: trimming its padding failed on this "
                f"machine ({type(e).__name__}), so it may end in padding."
            )
        else:
            if end_at is None:
                note = (
                    "\nSaved as Surveillance Station sent it: it didn't read as an MP4 this "
                    "tool can trim (no ftyp box first, or no moov box), so it may end in "
                    "padding."
                )
    if replaced:
        note += "\nIt replaced the file that was there."
    logger.debug("Saved recording export %s to %s", dlid, dest)
    return "\n".join(
        [
            f"Saved camera {camera_label(cam)} from {utc(t_start)} to {utc(t_end)} "
            f"({duration(t_end - t_start)} asked for; the file holds what was recorded in "
            f"that stretch), as\n{shown_local_beside(dest, ' (')} ({format_size(written)})." + note,
            DOWNLOADED_CONTENTS_ARE_DATA,
        ]
    )


async def _recording_camera(client: DsmClient, recording_id: int, cam_id: int) -> dict[str, Any]:
    """The recording's camera from Camera List; one it no longer lists is named as the
    recording's (pre-QA r3: a camera error under recording_id read as an ID to retry)."""
    for cam in await cameras_or_refuse(client, OP):
        if str(cam.get("id")) == str(cam_id):
            return cam
    error_response(
        ErrorCode.NOT_FOUND,
        f"{OP} failed: recording {recording_id} belongs to camera {cam_id}, which Surveillance "
        "Station no longer lists.",
        retryable=False,
        param="recording_id",
        value=recording_id,
        suggestion="Use a recording of a camera list_cameras shows.",
    )


def _camera_of(row: dict[str, Any]) -> int:
    cam = row.get("cameraId")
    if type(cam) is int:
        return cam
    if isinstance(cam, str) and cam.isascii() and cam.isdigit():
        return int(cam)
    error_response(
        ErrorCode.UNAVAILABLE,
        f"{OP} failed: Surveillance Station's row for the recording names no camera this tool "
        "can read.",
        retryable=False,
        suggestion="Pass camera_id with start and end as list_recordings shows them.",
    )


def _refuse_existing(dest: Path, overwrite: bool) -> None:
    refuse_existing(
        OP,
        dest,
        "the recording",
        overwrite,
        retry="Pass overwrite=true to replace it, or choose another folder.",
        retryable=False,
    )


async def _start_export(
    client: DsmClient, cam: dict[str, Any], cam_id: int, t_start: int, t_end: int
) -> int:
    """``RangeExport``, and its ``dlid`` (spec, step 3)."""
    params = {"camId": cam_id, "fromTime": t_start, "toTime": t_end, "fileName": EXPORT_NAME}
    may_have = "it may have started an export"
    try:
        data = await _bounded(client, "Recording", "RangeExport", params, login_failures=True)
    except _LoginFailedError as e:
        cause = e.__cause__
        assert cause is not None  # always raised from the login's error
        if isinstance(cause, SynologyError) and cause.code is not None:
            synology_error_response(OP, cause)  # the login's own answer
        if not isinstance(cause, (SynologyError, httpx.TransportError)):
            raise cause from None  # anything else stays as it was raised
        why = failure(cause) if isinstance(cause, SynologyError) else type(cause).__name__
        error_response(
            _lost_code(cause),
            f"{OP} failed: the session had expired, and logging in again failed ({why}); "
            "the export wasn't started.",
            retryable=True,
            suggestion="Try again.",
        )
    except _CutOffError as e:
        if not e.sent:
            error_response(
                ErrorCode.TIMEOUT,
                f"{OP} failed: logging in again took longer than {REQUEST_CUTOFF:.0f} s; "
                "the export wasn't started.",
                retryable=True,
                suggestion="Try again.",
            )
        _after_export(
            f"Surveillance Station didn't answer the request to start the export within "
            f"{REQUEST_CUTOFF:.0f} s; {may_have}",
            ErrorCode.TIMEOUT,
        )
    except SynologyError as e:
        if e.code == 550:
            # On a known camera (checked first), 550 is an empty range (verified).
            error_response(
                ErrorCode.NOT_FOUND,
                f"{OP} failed: camera {camera_label(cam)} has no recording from {utc(t_start)} "
                f"to {utc(t_end)}.",
                retryable=False,
                suggestion=f"list_recordings (camera_ids=[{cam_id}]) shows what's recorded.",
            )
        if e.code == 105:
            await refuse_permission(client, OP)
        if e.code is not None:
            synology_error_response(OP, e)
        _after_export(
            f"{failure(e)} answered the request to start the export; {may_have}",
            ErrorCode.UNAVAILABLE,
        )
    except httpx.TransportError as e:
        if isinstance(e, NOT_SENT):
            raise  # never sent: the server reports it (retryable)
        _after_export(
            f"no answer to the request to start the export ({type(e).__name__}); {may_have}",
            _lost_code(e),
        )
    dlid = as_dict(data).get("dlid")
    if type(dlid) is not int:
        _after_export(
            f"Surveillance Station's answer to the request to start the export has no export "
            f"ID this tool can read; {may_have}",
            ErrorCode.UNAVAILABLE,
        )
    return dlid


async def _wait_for_export(
    client: DsmClient, dlid: int, began: float, t_start: int, t_end: int
) -> str:
    """Progress reads until 100; the file's extension (spec, steps 3 and 6)."""
    last = 0
    while True:
        if anyio.current_time() - began > PROGRESS_DEADLINE:
            half = t_start + max(1, (t_end - t_start) // 2)
            _after_export(
                f"Surveillance Station was still preparing the export after "
                f"{PROGRESS_DEADLINE:.0f} s ({last}% done), so this call stopped waiting",
                ErrorCode.TIMEOUT,
                suggestion=f"Ask for a shorter stretch, e.g. {_range_text(t_start, half)}.",
            )
        data = await _progress(client, dlid)
        progress = data.get("progress")
        if type(progress) is not int:
            _after_export(
                "Surveillance Station's progress answer has no progress this tool can read",
                ErrorCode.UNAVAILABLE,
            )
        if progress < 0:
            _after_export(
                "Surveillance Station reports the export failed on the NAS",
                ErrorCode.UNAVAILABLE,
            )
        if progress >= 100:
            return "zip" if data.get("fileExt") == "zip" else "mp4"
        last = progress
        await anyio.sleep(POLL_INTERVAL)


async def _progress(client: DsmClient, dlid: int) -> dict[str, Any]:
    params = {"dlid": dlid}
    try:
        return as_dict(await _bounded(client, "Recording", "GetRangeExportProgress", params))
    except _CutOffError:
        _after_export(
            f"Surveillance Station didn't answer a progress read within {REQUEST_CUTOFF:.0f} s",
            ErrorCode.TIMEOUT,
        )
    except SynologyError as e:
        _after_export(f"a progress read got {failure(e)}", e.error_code)
    except httpx.TransportError as e:
        _after_export(
            f"a progress read got no answer ({type(e).__name__})",
            _lost_code(e),
        )


async def _fetch(client: DsmClient, dlid: int, dest: Path, overwrite: bool) -> int:
    """``OnRangeExportDone``: the file, streamed to ``dest`` (spec, step 4)."""
    try:
        return await client.download_binary(
            api_name("Recording"),
            "OnRangeExportDone",
            VERSIONS[("Recording", "OnRangeExportDone")],
            {"dlid": str(dlid), "fileName": EXPORT_NAME},
            dest,
            timeout=FETCH_TIMEOUT,
            overwrite=overwrite,
            expected_size=1,  # an empty body isn't a recording
        )
    except FileExistsError:
        _after_export(
            "a file with the recording's name appeared while saving, written by something "
            f"else: {shown_local(dest)}",
            ErrorCode.ALREADY_EXISTS,
            suggestion="Call again with overwrite=true to replace it, or choose another folder.",
        )
    except DsmReplyError as e:
        # The client's own text: an empty body, one short of its Content-Length, a page
        # that isn't DSM's (never the page itself).
        _after_export(f"fetching the file failed ({str(e).rstrip('.')})", e.error_code)
    except SynologyError as e:
        _after_export(f"fetching the file got {failure(e)}", e.error_code)
    except httpx.TransportError as e:
        _after_export(
            f"fetching the file got no answer ({type(e).__name__})",
            _lost_code(e),
        )
    except OSError as e:
        full = e.errno == errno.ENOSPC
        error_response(
            ErrorCode.DISK_FULL if full else ErrorCode.FILESYSTEM_ERROR,
            f"{OP} failed: couldn't write {shown_local_beside(dest, ' (')} "
            f"({'no space left on the local disk' if full else e.strerror or type(e).__name__})."
            f" Nothing was saved. {_CLEARS}",
            retryable=False,
            suggestion=(
                "Free space on the local disk or choose a different destination."
                if full
                else "Check that the folder exists and is writable, or choose another one."
            ),
        )
