"""download_recording (#812): a stretch of a camera's recorded video, saved as an MP4.

Surveillance Station's ``Recording RangeExport`` prepares the file on the NAS,
``GetRangeExportProgress`` says when it's ready and ``OnRangeExportDone`` sends it
(spec, ``download_recording``).
"""

from __future__ import annotations

import errno
import logging
import math
import os
import re
import stat
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, BinaryIO, NoReturn

import anyio
import httpx

from mcp_synology.core.client.calls import trace_calls
from mcp_synology.core.client.disk import off_the_loop
from mcp_synology.core.display import shown_local, shown_local_beside
from mcp_synology.core.dsm_values import as_dict, dicts, dsm_str
from mcp_synology.core.errors import (
    DsmHttpError,
    DsmReplyError,
    DsmShortBodyError,
    ErrorCode,
    RequestTooLongError,
    SynologyError,
)
from mcp_synology.core.formatting import (
    SAVED_FILE_NOTES,
    NoSuggestion,
    error_response,
    format_size,
    synology_error_response,
)
from mcp_synology.core.transport_errors import SHORT_REQUEST_414, failure
from mcp_synology.modules.params import NO_ZONE_MEANS_UTC
from mcp_synology.modules.surveillance import cutoff
from mcp_synology.modules.surveillance.cameras import local_folder, local_name, refuse_existing
from mcp_synology.modules.surveillance.cutoff import (
    CutOffError,
    LoginFailedError,
    bounded_call,
    lost_code,
    refuse_permission_within,
)
from mcp_synology.modules.surveillance.helpers import (
    NOT_SENT,
    VERSIONS,
    api_name,
    call,
    camera_label,
    cameras_or_refuse,
    check_camera_id,
    duration,
    parse_utc,
    require_installed,
    resolve_cameras_and_list,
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
# each progress read are cut off at cutoff.REQUEST_CUTOFF (#845). claude.ai stops waiting for
# a tool call at 60 s.
PREPARE_DEADLINE = 30.0
PROGRESS_DEADLINE = 45.0
# The guide asks for a progress read at least every 20 s to keep the export alive.
POLL_INTERVAL = 2.0
# Exports Surveillance Station reported failed, or whose file came back empty, by camera and
# stretch, with when (time.monotonic(), which may not count time the machine sleeps, depending
# on the OS). Another failure of the same camera, of a stretch overlapping one of them, within
# this long isn't retryable, since the flag can't count tries (0.13.0rc5 live test). Kept in
# memory, per server process.
NAS_FAILED_MEMORY = 600.0
_nas_failed: dict[tuple[int, int, int], float] = {}
# Replies that offered one more try, by camera and stretch, with when (#902, `_retried`).
_retry_offered: dict[tuple[int, int, int], float] = {}
# Each read while the file streams, and connecting unless connection.timeout is shorter, as
# get_camera_image's image: nothing bounds the whole transfer.
FETCH_TIMEOUT = 30.0

# Recording List pages read to find a recording by ID (newest first, IDs grow with time).
LOOKUP_PAGE = 500
LOOKUP_PAGES = 4

# The export's name on the NAS: the saved file is named locally, never by it. JSON-quoted,
# as the module's APIs parse values as JSON (#121).
EXPORT_NAME = dsm_str("mcp-export")

_CLEARS = "Surveillance Station clears an unfinished export itself."
# After the start, a suggestion never opens with "Try again" (#894); one that offers another
# try says what a new call does, then that one more try is reasonable, and only such a
# reply is retryable (`_after_export`, spec step 3).
_NEW_EXPORT = "A new call starts a new export on the NAS; one more try is reasonable"
_NEW_LOGIN = "A new call logs in and starts a new export; one more try is reasonable"
# For a DSM error after the start: the NAS did answer (pre-QA r5).
_AGAIN = f"{_NEW_EXPORT}."
# Advice passed through from the client or a login error ("Try again shortly; if it keeps
# happening, run …", the keyring's "Try again shortly. If it keeps happening, …") loses its
# opening retry signal; the rest stays. Advice that asks for a fix first ("Try again with a
# fresh code", "… unlocked and try again") isn't a bare retry signal and is kept.
_TRY_AGAIN = re.compile(r"Try again(?: shortly)?[;.] [Ii]f it keeps happening, ")


def _no_retry_signal(advice: str) -> str:
    return _TRY_AGAIN.sub("If it keeps happening, ", advice)


# The export's padding may hold a few non-zero bytes in its last 512 (spec, step 5).
PADDING_TAIL = 512


@dataclass
class _Job:
    """The export a failure names, in its reply and its log line (QA r1 on #842)."""

    label: str
    start: int
    end: int
    cam_id: int
    dlid: int | None = None
    looked_up: bool = False  # found by recording_id: the lookup used some of the 45 s

    def __str__(self) -> str:
        where = f"camera {self.label} from {utc(self.start)} to {utc(self.end)}"
        return where + ("" if self.dlid is None else f" (export {self.dlid} on the NAS)")


def _refuse(message: str, *, param: str | None = None, suggestion: str | None = None) -> NoReturn:
    error_response(
        ErrorCode.INVALID_PARAMETER,
        f"{OP} failed: {message}",
        retryable=False,
        param=param,
        suggestion=suggestion or NoSuggestion("the message says what to pass"),
    )


def _after_export(
    job: _Job,
    cause: str,
    code: ErrorCode,
    *,
    suggestion: str | None = None,
    finished: bool = False,
) -> NoReturn:
    """A failure once an export may have started, logged at WARNING. Retryable exactly when
    its suggestion offers one more try without a fix first (`_offers_retry`; spec, step 3):
    `download_recording` only reads, and what a new call repeats is an export on the NAS,
    not a change to anything of the user's (error-codes.md, `timeout` note 6). The rest
    (the 45 s limit, a login to fix, a local file in the way) say what to change first.
    ``finished``: the export reached 100, and whether Surveillance Station clears a
    finished export isn't captured, so the reply doesn't say it does."""
    logger.warning("%s failed for %s: %s", OP, job, cause)
    clears = "" if finished else f" {_CLEARS}"
    # None means the default; an empty suggestion (none to pass on) must not become the
    # default's retry offer (pre-QA r5).
    suggestion = (
        f"{_NEW_EXPORT} once the NAS answers."
        if suggestion is None
        else _no_retry_signal(suggestion) or "Check what's in front of the NAS."
    )
    if _offers_retry(suggestion) and _retried(job):
        # The offer, "if that fails too" and "if it keeps happening" (it has) go (pre-QA r1, r2).
        rest = _KEEPS.sub("Now ", _OFFER_SENTENCES.sub("", suggestion)).strip()
        suggestion = f"{_REPEAT} " + (rest or _CHECK_THE_NAS)
    error_response(
        code,
        f"{OP} failed: {cause}. Nothing was saved of {job}.{clears}",
        retryable=_offers_retry(suggestion),
        suggestion=suggestion,
    )


def _lost(what: str, e: httpx.TransportError) -> str:
    """No answer, or a ``RemoteProtocolError``: a dropped connection or a broken reply (#902)."""
    name = type(e).__name__
    if isinstance(e, httpx.RemoteProtocolError):
        return f"{what} failed: the connection dropped or the reply wasn't valid HTTP ({name})"
    return f"{what} got no answer ({name})"


def _forget_saved(job: _Job) -> None:
    """Saved: a remembered failure inside this stretch is forgotten. Not at 100% (pre-QA r3)."""
    for memory in (_nas_failed, _retry_offered):
        for key in _overlapping(job, memory):
            if job.start <= key[1] and key[2] <= job.end:
                del memory[key]
                logger.debug(
                    "Saved %s: %s to %s no longer counts as failed", job, utc(key[1]), utc(key[2])
                )


def _retried(job: _Job) -> bool:
    """Whether a reply offered one more try for an overlapping stretch of this camera within
    ``NAS_FAILED_MEMORY`` (#902: the flag can't count tries); records this one if not."""
    now = time.monotonic()
    for key in [k for k, at in _retry_offered.items() if now - at >= NAS_FAILED_MEMORY]:
        del _retry_offered[key]
    if _overlapping(job, _retry_offered):
        logger.debug("A repeat for %s: an overlapping export failed recently", job)
        return True
    _retry_offered[(job.cam_id, job.start, job.end)] = now
    return False


# "one more try is reasonable", but not "... once that's fixed": the flag and the advice
# agree (0.13.0rc3 and rc4 live tests: false beside "one more try" read as a contradiction).
_RETRY_OFFER = re.compile(r"one more try is reasonable(?! once that's fixed)")


_OFFER_SENTENCES = re.compile(r"[^.]*(?:one more try is reasonable|If that fails too,)[^.]*\.\s*")
_KEEPS = re.compile(r"If it keeps happening, (?:or [^,]*, )?")
_REPEAT = (
    "An export of this camera overlapping this stretch failed recently too, after a reply "
    "that offered one more try: one more now will likely fail the same way."
)
_CHECK_THE_NAS = "Check the NAS (Surveillance Station, how busy it is) before asking again."


def _offers_retry(suggestion: str) -> bool:
    return _RETRY_OFFER.search(suggestion) is not None


async def _refuse_105(client: DsmClient, job: _Job | None, during: str) -> NoReturn:
    """A 105: ``refuse_permission``'s own text, its ``Info GetInfo`` cut off at
    ``REQUEST_CUTOFF`` (QA r2 on #842: unbounded, it could wait as long as the NAS took),
    then a plain 105 refusal. This limits that wait; it doesn't keep the call within
    claude.ai's 60 s, which a 105 after a progress read started near 45 s can pass.
    After the start it's logged as any later failure."""
    if job is not None:
        logger.warning("%s failed for %s: %s got DSM error 105", OP, job, during)
    await refuse_permission_within(client, OP, math.inf)
    error_response(
        ErrorCode.PERMISSION_DENIED,
        f"{OP} failed: {during} got DSM error 105 (permission denied)"
        + ("." if job is None else f". Nothing was saved of {job}."),
        retryable=False,
        suggestion=(
            "An administrator can check the account's Surveillance Station privilege "
            "profile: User > Edit > Privilege profile."
        ),
    )


def _why(e: BaseException) -> str:
    return failure(e) if isinstance(e, SynologyError) else type(e).__name__


def _relogin_failed(job: _Job, during: str, cause: BaseException, *, finished: bool) -> NoReturn:
    """The session expired ``during`` a request after the start, and logging in again
    failed: reported as the login's failure, not the request's (QA r1 on #842)."""
    if not isinstance(cause, (SynologyError, httpx.TransportError)):
        raise cause from None  # anything else stays as it was raised
    # The login error's own advice first, as file_task's and photo_task's are (#851): a
    # 402's application privilege, a 407's Auto Block, a proxy's `mcp-synology check`, a
    # 414's URL length limit (#929). Advice that says when to try
    # again (an Auto Block, a privilege) is followed by what a new call does; advice whose
    # "Try again shortly" opening `_no_retry_signal` drops (a proxy's 5xx or page, the
    # keyring) gets the new call and one more try first, as the fetch's does (#894 pre-QA
    # r3). Retryable as its suggestion says (`_after_export`): not after advice to fix
    # something first.
    hint = cause.suggestion if isinstance(cause, SynologyError) else None
    # Every DsmHttpError carries advice of its own (`_check_status`), so with none, only no
    # answer at all reads as a busy NAS.
    busy = isinstance(cause, httpx.TransportError)
    stripped = _no_retry_signal(hint) if hint else None
    if hint and stripped != hint:
        hint, then = f"{_NEW_LOGIN}.", stripped
    elif hint:
        then = "A new call logs in and starts a new export."
    elif busy:
        then = f"{_NEW_LOGIN} once the NAS answers."
    else:
        then = f"{_NEW_LOGIN} once that's fixed."
    _after_export(
        job,
        f"the session expired {during}, and logging in again failed ({_why(cause)})",
        cause.error_code if isinstance(cause, SynologyError) else lost_code(cause),
        suggestion=" ".join(part for part in (hint, then) if part),
        finished=finished,
    )


def _http_advice(e: SynologyError) -> str | None:
    """The suggestion after the start for an error with no DSM code (an HTTP status, a
    proxy's refusal): None (the default new-call advice) when the client marks it
    retryable (a 5xx); otherwise the client's own advice, which offers no new try, so the
    reply isn't retryable either (a 4xx: docs/error-codes.md, pre-QA r3)."""
    if e.retryable:
        return None
    # A download's 414 is a DsmHttpError, a request()'s a RequestTooLongError.
    if isinstance(e, RequestTooLongError) or (isinstance(e, DsmHttpError) and e.status == 414):
        return SHORT_REQUEST_414
    return (
        e.suggestion
        or "Check what's in front of the NAS (a reverse proxy): it refused the request."
    )


def _nas_failure_advice(job: _Job, first: str = "") -> str:
    """The advice for an export Surveillance Station reports failed, or whose file came back
    empty (pre-QA r4: the same loop): ``first``, offering one more try, the first time;
    not after a failure of the same camera overlapping this stretch within
    ``NAS_FAILED_MEMORY``, so the reply isn't retryable then (`_offers_retry`) and a client
    following the flag stops (0.13.0rc5 live test: the flag can't count tries). Overlap, not
    an exact match: a recording still being written, given by ID, ends later on each call
    (pre-QA r2), and a stretch shifted by a second covers the same damage."""
    now = time.monotonic()
    for key in [k for k, at in _nas_failed.items() if now - at >= NAS_FAILED_MEMORY]:
        del _nas_failed[key]
    before = _overlapping(job, _nas_failed)
    # Named in the reply so "before or after it" points at the damage (pre-QA r5): the
    # narrowest, the latest of those, so a longer stretch that failed later doesn't steer a
    # retry back inside a shorter one (pre-QA r6).
    named = min(before, key=lambda k: (k[2] - k[1], -_nas_failed[k])) if before else None
    _nas_failed[(job.cam_id, job.start, job.end)] = now
    if named:
        _, start, end = named
        logger.debug("A repeat for %s: %s to %s failed recently", job, utc(start), utc(end))
        return (
            f"An export of this camera from {utc(start)} to {utc(end)}, overlapping this "
            "stretch, already failed recently, so the recording there is likely damaged: "
            "list_recordings and Surveillance Station show it. Another export overlapping "
            "it won't help; a stretch before or after it, not overlapping it, may still export."
        )
    return first or (
        f"{_NEW_EXPORT}. If that fails too, the recording may be damaged: "
        "list_recordings and Surveillance Station show it."
    )


def _overlapping(
    job: _Job, memory: dict[tuple[int, int, int], float]
) -> list[tuple[int, int, int]]:
    """The remembered failures of this camera whose stretch overlaps the job's."""
    return [
        key for key in memory if key[0] == job.cam_id and key[1] < job.end and job.start < key[2]
    ]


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


def _printable(kind: bytes) -> bool:
    return all(0x20 <= b <= 0x7E for b in kind)


def _is_padding(f: BinaryIO, pos: int, size: int) -> bool:
    """The export's padding from ``pos``: its first 8 bytes zero (where a box's header would
    be), and every byte zero up to the body's last ``PADDING_TAIL`` (spec, step 5)."""
    f.seek(pos)
    head = f.read(8)
    if head.count(0) != len(head):
        return False
    left = max(0, size - PADDING_TAIL - pos)
    f.seek(pos)
    while left > 0:
        chunk = f.read(min(1 << 20, left))
        if not chunk or chunk.count(0) != len(chunk):
            return False
        left -= len(chunk)
    return True


def mp4_end(f: BinaryIO, size: int) -> int | None:
    """Where the MP4 in ``f`` (``size`` bytes) ends, from its top-level boxes (spec, step 5):
    the start of the export's padding, or ``size`` when there's none. None when it can't be
    trimmed safely: no ``ftyp`` first, no ``moov``, a box with a printable type that runs past
    the end or is shorter than its header, or something after the last box that isn't the
    padding (QA r1 on #842: a cut there would drop video). A size of 0 with a printable type
    is a box running to the end of the file (ISO/IEC 14496-12)."""
    pos = 0
    first = True
    moov = False
    while pos + 8 <= size:
        f.seek(pos)
        head = f.read(16)
        kind = head[4:8]
        if not _printable(kind):
            break  # the padding's header is all zeros; anything else isn't padding (below)
        if first and kind != b"ftyp":
            return None
        first = False
        length = int.from_bytes(head[:4], "big")
        header = 8
        if length == 1:  # a 64-bit largesize follows the type
            if len(head) < 16:
                return None
            length = int.from_bytes(head[8:16], "big")
            header = 16
        moov = moov or kind == b"moov"
        if length == 0:  # runs to the end of the file
            return size if moov else None
        if length < header or pos + length > size:
            return None
        pos += length
    if not moov:
        return None
    if pos >= size:
        return size
    return pos if _is_padding(f, pos, size) else None


class _ChangedError(OSError):
    """The saved file isn't the one the fetch wrote (a link, another type or size)."""


def _trim(dest: Path, written: int) -> int | None:
    """Walk and truncate the saved file through one descriptor, opened without following a
    link or blocking, and only when it's still the regular file the fetch wrote (QA r1 on
    #842: reopening by path could truncate a file swapped in). Returns the new length, or
    None when ``mp4_end`` says it can't be trimmed (nothing is changed)."""
    flags = os.O_RDWR | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(dest, flags | getattr(os, "O_BINARY", 0))
    except OSError as e:
        # Gone, a link in its place, or a device: not the file the fetch wrote (pre-QA r6).
        if e.errno in (errno.ENOENT, errno.ELOOP, errno.ENXIO):
            raise _ChangedError(errno.ESTALE, "the saved file changed before it was trimmed") from e
        raise
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_size != written:
            raise _ChangedError(errno.ESTALE, "the saved file changed before it was trimmed")
        with os.fdopen(fd, "rb", closefd=False) as f:
            end_at = mp4_end(f, written)
        if end_at is not None and end_at < written:
            os.ftruncate(fd, end_at)
        return end_at
    finally:
        os.close(fd)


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
                suggestion=f"Give the stretch's start and end, ISO 8601. {NO_ZONE_MEANS_UTC}",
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
            cam, cams = await _recording_camera(client, recording_id, cam_id)
        else:
            cam_id = camera_id  # type: ignore[assignment]
            (cam,), cams = await resolve_cameras_and_list(client, OP, "camera_id", [cam_id])
    if prep.cancelled_caught or anyio.current_time() - began >= PREPARE_DEADLINE:
        error_response(
            ErrorCode.TIMEOUT,
            f"{OP} failed: Surveillance Station didn't answer the checks before the export "
            f"within {PREPARE_DEADLINE:.0f} s; nothing was started.",
            retryable=True,
            suggestion="Try again; if it keeps happening, the NAS may be busy.",
        )
    assert t_start is not None and t_end is not None
    job = _Job(camera_label(cam), t_start, t_end, cam_id=cam_id, looked_up=recording_id is not None)
    stem = f"-{utc_stamp(t_start)}-{utc_stamp(t_end)}"
    dest = local_dir / local_name(cam.get("newName"), cam_id, f"{stem}.mp4", cams)
    _refuse_existing(dest, overwrite)

    job.dlid = await _start_export(client, job, cam_id)
    ext = await _wait_for_export(client, job, began)
    if ext == "zip":
        dest = dest.with_name(local_name(cam.get("newName"), cam_id, f"{stem}.zip", cams))
        if not overwrite and os.path.lexists(dest):
            _after_export(
                job,
                "Surveillance Station reported a .zip (it sends one when the stretch mixes "
                "resolutions or codecs), and a file with its name is already there: "
                f"{shown_local(dest)}",
                ErrorCode.ALREADY_EXISTS,
                suggestion="Pass overwrite=true to replace it, or choose another folder.",
                finished=True,
            )
    replaced = os.path.lexists(dest)
    written = await _fetch(client, job, dest, overwrite)

    note = ""
    if ext == "zip":
        # QA r2 on #842: what the NAS reported, not a fact; an archive is data to inspect.
        note = (
            "\nSurveillance Station reported a .zip (it sends one when the stretch mixes "
            "resolutions or codecs), so it's saved as it came. It's an archive from the NAS: "
            "list what's in it before extracting anything."
        )
    else:
        try:
            # Off the event loop: a body of many tiny boxes takes a while (pre-QA r2).
            end_at = await off_the_loop(_trim, dest, written)
        except OSError as e:
            logger.warning("Couldn't trim the saved export %s: %s", dest, e)
            if isinstance(e, _ChangedError):  # QA r2 on #842
                note = (
                    "\nThe file at that path was changed by something else after it was saved "
                    "(it's no longer the file this call wrote), so it may not be the recording. "
                    "It wasn't trimmed."
                )
            else:
                note = (
                    "\nSaved as Surveillance Station sent it: trimming its padding failed on "
                    f"this machine ({type(e).__name__}), so it may end in padding."
                )
        else:
            if end_at is None:
                note = (
                    "\nSaved as Surveillance Station sent it: it didn't read as an MP4 this "
                    "tool can trim safely (no ftyp box first, no moov box, a box running past "
                    "the end, or something other than padding after the last box), so it may "
                    "end in padding."
                )
            else:
                written = end_at
    if replaced:
        note += "\nIt replaced the file that was there."
    # DEBUG, as get_camera_image's: INFO is for lifecycle events (CLAUDE.md, Logging).
    logger.debug("Saved %s to %s", job, dest)
    _forget_saved(job)
    return "\n".join(
        [
            f"Saved camera {camera_label(cam)} from {utc(t_start)} to {utc(t_end)} "
            f"({duration(t_end - t_start)} asked for; the file holds what was recorded in "
            f"that stretch), as\n{shown_local_beside(dest, ' (')} ({format_size(written)})." + note,
            SAVED_FILE_NOTES,
        ]
    )


async def _recording_camera(
    client: DsmClient, recording_id: int, cam_id: int
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """The recording's camera from Camera List, with the whole list; one it no longer lists
    is named as the recording's (pre-QA r3: a camera error under recording_id read as an ID
    to retry)."""
    cams = await cameras_or_refuse(client, OP)
    for cam in cams:
        if str(cam.get("id")) == str(cam_id):
            return cam, cams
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


async def _start_export(client: DsmClient, job: _Job, cam_id: int) -> int:
    """``RangeExport``, and its ``dlid`` (spec, step 3)."""
    t_start, t_end = job.start, job.end
    params = {"camId": cam_id, "fromTime": t_start, "toTime": t_end, "fileName": EXPORT_NAME}
    may_have = "it may have started an export"
    try:
        data = await bounded_call(client, "Recording", "RangeExport", params)
    except LoginFailedError as e:
        cause = e.__cause__
        assert cause is not None  # always raised from the login's error
        if isinstance(cause, SynologyError) and cause.code is not None:
            synology_error_response(OP, cause)  # the login's own answer
        if not isinstance(cause, (SynologyError, httpx.TransportError)):
            raise cause from None  # anything else stays as it was raised
        why = failure(cause) if isinstance(cause, SynologyError) else type(cause).__name__
        error_response(
            lost_code(cause),
            f"{OP} failed: the session had expired, and logging in again failed ({why}); "
            "the export wasn't started.",
            retryable=True,
            suggestion="Try again.",
        )
    except CutOffError as e:
        if not e.sent:
            error_response(
                ErrorCode.TIMEOUT,
                f"{OP} failed: logging in again took longer than {cutoff.REQUEST_CUTOFF:.0f} s; "
                "the export wasn't started.",
                retryable=True,
                suggestion="Try again.",
            )
        _after_export(
            job,
            f"Surveillance Station didn't answer the request to start the export within "
            f"{cutoff.REQUEST_CUTOFF:.0f} s; {may_have}",
            ErrorCode.TIMEOUT,
        )
    except SynologyError as e:
        if e.code == 550:
            # On a known camera (checked first), 550 is an empty range (verified).
            error_response(
                ErrorCode.NOT_FOUND,
                f"{OP} failed: camera {job.label} has no recording from {utc(t_start)} "
                f"to {utc(t_end)}.",
                retryable=False,
                suggestion=f"list_recordings (camera_ids=[{cam_id}]) shows what's recorded.",
            )
        if e.code == 105:
            await _refuse_105(client, None, "the request to start the export")
        if e.code is not None:
            synology_error_response(OP, e)
        _after_export(
            job,
            f"{failure(e)} answered the request to start the export; {may_have}",
            ErrorCode.UNAVAILABLE,
            suggestion=_http_advice(e),
        )
    except httpx.TransportError as e:
        if isinstance(e, NOT_SENT):
            raise  # never sent: the server reports it (retryable)
        _after_export(
            job,
            f"no answer to the request to start the export ({type(e).__name__}); {may_have}",
            lost_code(e),
        )
    dlid = as_dict(data).get("dlid")
    if type(dlid) is not int:
        _after_export(
            job,
            f"Surveillance Station's answer to the request to start the export has no export "
            f"ID this tool can read; {may_have}",
            ErrorCode.UNAVAILABLE,
        )
    return dlid


async def _wait_for_export(client: DsmClient, job: _Job, began: float) -> str:
    """Progress reads until 100; the file's extension (spec, steps 3 and 6)."""
    last = 0
    while True:
        if anyio.current_time() - began > PROGRESS_DEADLINE:
            half = job.start + max(1, (job.end - job.start) // 2)
            # The 45 s count from the call's start, the checks before the export included
            # (QA r1 on #842).
            _after_export(
                job,
                f"this call had waited {PROGRESS_DEADLINE:.0f} s, the checks before the export "
                f"included, and Surveillance Station was still preparing it ({last}% done)",
                ErrorCode.TIMEOUT,
                suggestion=f"Ask for a shorter stretch, e.g. {_range_text(job.start, half)}."
                + (
                    " Or pass camera_id with start and end as list_recordings shows them, "
                    "which skips the recording's lookup."
                    if job.looked_up
                    else ""
                ),
            )
        data = await _progress(client, job)
        progress = data.get("progress")
        if type(progress) is not int:
            _after_export(
                job,
                "Surveillance Station's progress answer has no progress this tool can read",
                ErrorCode.UNAVAILABLE,
            )
        if progress < 0:
            _after_export(
                job,
                "Surveillance Station reports the export failed on the NAS",
                ErrorCode.UNAVAILABLE,
                suggestion=_nas_failure_advice(job),
            )
        if progress >= 100:
            # Not captured (open item 11): `.zip` or `ZIP` would mean the same.
            ext = data.get("fileExt")
            return "zip" if isinstance(ext, str) and ext.lower().lstrip(".") == "zip" else "mp4"
        last = progress
        await anyio.sleep(POLL_INTERVAL)


async def _progress(client: DsmClient, job: _Job) -> dict[str, Any]:
    params = {"dlid": job.dlid}
    during = "during a progress read"
    try:
        return as_dict(await bounded_call(client, "Recording", "GetRangeExportProgress", params))
    except LoginFailedError as e:
        assert e.__cause__ is not None  # always raised from the login's error
        _relogin_failed(job, during, e.__cause__, finished=False)
    except CutOffError as e:
        if not e.sent:
            _after_export(
                job,
                f"the session expired {during}, and logging in again took longer than "
                f"{cutoff.REQUEST_CUTOFF:.0f} s",
                ErrorCode.TIMEOUT,
                suggestion=f"{_NEW_LOGIN}.",
            )
        _after_export(
            job,
            "Surveillance Station didn't answer a progress read within "
            f"{cutoff.REQUEST_CUTOFF:.0f} s",
            ErrorCode.TIMEOUT,
        )
    except SynologyError as e:
        if e.code == 105:  # as RangeExport's (QA r1 on #842)
            await _refuse_105(client, job, "a progress read")
        _after_export(
            job,
            f"a progress read got {failure(e)}",
            e.error_code,
            suggestion=_AGAIN if e.code is not None else _http_advice(e),
        )
    except httpx.TransportError as e:
        _after_export(
            job,
            _lost("a progress read", e),
            lost_code(e),
        )


async def _fetch(client: DsmClient, job: _Job, dest: Path, overwrite: bool) -> int:
    """``OnRangeExportDone``: the file, streamed to ``dest`` (spec, step 4). The export
    finished, so no failure says Surveillance Station clears it."""
    with trace_calls() as trace:
        try:
            return await client.download_binary(
                api_name("Recording"),
                "OnRangeExportDone",
                VERSIONS[("Recording", "OnRangeExportDone")],
                {"dlid": str(job.dlid), "fileName": EXPORT_NAME},
                dest,
                timeout=FETCH_TIMEOUT,
                overwrite=overwrite,
                expected_size=1,  # an empty body isn't a recording
            )
        except FileExistsError:
            _after_export(
                job,
                "a file with the recording's name appeared while saving, written by something "
                f"else: {shown_local(dest)}",
                ErrorCode.ALREADY_EXISTS,
                # Not overwrite=true: it would replace another program's file (QA r1 on #842).
                suggestion=(
                    "Ask the user what that file is before replacing it, or choose another "
                    "folder; a new call exports the stretch again."
                ),
                finished=True,
            )
        except (SynologyError, httpx.TransportError) as e:
            if trace.relogin:
                _relogin_failed(job, "while fetching the file", e, finished=True)
            if isinstance(e, DsmShortBodyError) and e.written == 0:
                # expected_size=1 is this tool's own "not empty", not a size DSM reported.
                _after_export(
                    job,
                    "Surveillance Station sent an empty file",
                    e.error_code,
                    suggestion=_nas_failure_advice(
                        job,
                        "A new call exports the stretch again; one more try is reasonable. If "
                        "that fails too, the recording may be damaged: list_recordings and "
                        "Surveillance Station show it.",
                    ),
                    finished=True,
                )
            if isinstance(e, DsmReplyError):
                # The client's own text and advice: an empty body, one short of its
                # Content-Length, a page that isn't DSM's (never the page itself).
                _after_export(
                    job,
                    f"fetching the file failed ({str(e).rstrip('.')})",
                    e.error_code,
                    # The new-call sentence only where the client's own error is retryable:
                    # one that isn't says a retry won't help (pre-QA r2).
                    suggestion=" ".join(
                        part for part in (_AGAIN if e.retryable else None, e.suggestion) if part
                    ),
                    finished=True,
                )
            if isinstance(e, SynologyError):
                if e.code == 105:  # as a progress read's (pre-QA r5)
                    await _refuse_105(client, job, "fetching the file")
                _after_export(
                    job,
                    f"fetching the file got {failure(e)}",
                    e.error_code,
                    suggestion=_AGAIN if e.code is not None else _http_advice(e),
                    finished=True,
                )
            _after_export(
                job,
                _lost("fetching the file", e),
                lost_code(e),
                finished=True,
            )
        except OSError as e:
            if trace.relogin:  # raised by the re-login, not by the write (QA r2 on #842)
                _after_export(
                    job,
                    "the session expired while fetching the file, and logging in again "
                    f"failed ({type(e).__name__})",
                    ErrorCode.UNAVAILABLE,
                    suggestion=f"{_NEW_LOGIN}.",
                    finished=True,
                )
            full = e.errno == errno.ENOSPC
            # The client's "file is X but only Y free" when it checked first (QA r1 on #842).
            why = (
                e.strerror
                if full and e.strerror and e.strerror.startswith("Insufficient")
                else "no space left on the local disk"
                if full
                else e.strerror or type(e).__name__
            )
            logger.warning("%s failed for %s: couldn't write %s: %s", OP, job, dest, why)
            error_response(
                ErrorCode.DISK_FULL if full else ErrorCode.FILESYSTEM_ERROR,
                f"{OP} failed: couldn't write {shown_local_beside(dest, ' (')} ({why}). Nothing "
                f"was saved of {job}.",
                retryable=False,
                suggestion=(
                    "Free space on the local disk or choose a different destination."
                    if full
                    else "Check that the folder exists and is writable, or choose another one."
                ),
            )
