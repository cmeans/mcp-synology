"""File Station task handles and the in-memory records behind them."""

from __future__ import annotations

import asyncio
import contextvars
import itertools
import logging
import re
import time
import weakref
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import TYPE_CHECKING, Any, Literal, NoReturn, get_args

import anyio
import httpx

from mcp_synology.core.client.calls import trace_calls
from mcp_synology.core.deadline import CALL_DEADLINE, MIN_READ, REQUEST_WAIT, CallDeadline
from mcp_synology.core.display import shown, shown_beside
from mcp_synology.core.dsm_values import dsm_str
from mcp_synology.core.errors import (
    AuthenticationError,
    DsmHttpError,
    DsmReplyError,
    ErrorCode,
    RequestTooLongError,
    SynologyError,
)
from mcp_synology.core.formatting import (
    error_response,
    format_size,
    format_table,
    format_timestamp,
    path_list,
    synology_error_response,
    then,
)
from mcp_synology.core.transport_errors import (
    SHORT_REQUEST_414,
    STOP_MAY_HAVE_WORKED,
    check_before_another_stop,
    describe_transport_error,
)
from mcp_synology.modules.filestation.helpers import name_key, never_sent

if TYPE_CHECKING:
    from mcp_synology.core.client import DsmClient

logger = logging.getLogger(__name__)

HandleKind = Literal["delete", "copy", "move", "restore"]

_KINDS: tuple[str, ...] = get_args(HandleKind)
_TASKID_RE = re.compile(r"^[A-Za-z0-9_]{1,80}$")
_DECORATION = " \t\r\n`'\"*.,;:()[]<>"


def monotonic() -> float:
    """This module's clock: poll_task's deadlines and the batch runner's budget read it, so a
    test's fake clock moves both."""
    return time.monotonic()


# How long a stop waits for DSM's answer before the task's status decides (#630). DSM 7.1
# sometimes answers a stop only after ~60 s (a Delete on vdsm; a CopyMove to a USB drive on a
# real NAS: 60.10 s), although the stop takes effect at once, and claude.ai stops waiting for a
# tool call after 60 s. Write and pool keep the client's default; connect is capped at this.
STOP_WAIT = REQUEST_WAIT
# The whole of file_task's stop (status reads before and after the stop, and the stop itself)
# ends by this many seconds from its start, under that 60 s limit with time to spare (#630).
STOP_DEADLINE = CALL_DEADLINE


@dataclass(frozen=True)
class Handle:
    """A follow-up handle for a File Station background task: ``kind:taskid``."""

    kind: HandleKind
    taskid: str

    def __str__(self) -> str:
        return f"{self.kind}:{self.taskid}"

    @property
    def api(self) -> str:
        """The DSM API that owns this task."""
        return "SYNO.FileStation.Delete" if self.kind == "delete" else "SYNO.FileStation.CopyMove"


def parse_handle(text: str) -> Handle:
    """Parse a handle string, tolerating quoting or trailing punctuation around it."""
    cleaned = text.strip(_DECORATION)
    kind, sep, taskid = cleaned.partition(":")
    if not sep or kind not in _KINDS or not _TASKID_RE.match(taskid):
        error_response(
            ErrorCode.INVALID_PARAMETER,
            f"{text!r} isn't a task handle.",
            retryable=False,
            param="handle",
            value=text,
            suggestion="Pass the handle exactly as returned, e.g. delete:FileStation_1234.",
        )
    return Handle(kind=kind, taskid=taskid)  # type: ignore[arg-type]


@dataclass(frozen=True)
class StopNote:
    """A stop sent for a task that DSM hasn't confirmed (#657)."""

    # When it was sent: Unix time, as shown, and the record store's monotonic clock, which
    # times STOP_CONFIRM_LIMIT whatever the wall clock does meanwhile (an NTP step, a resume).
    sent: float
    sent_clock: float
    # The task's progress then, as shown, when a status read gave it.
    progress: str | None = None
    # The raw counts behind it (``processed_num``, ``processed_size``), compared to tell whether
    # the task moved: the shown text rounds (a 4 TiB copy reads the same 10 GiB later).
    mark: tuple[Any, ...] | None = None
    # Whether ``mark`` comes from a read after the stop went. A note taken from the read before
    # it (a stop whose answer was lost) isn't a baseline: the task moves until DSM acts on the
    # stop, so the first read after the note becomes the baseline instead (QA round 1 on #660).
    settled: bool = True
    # A note that settled later: the shown progress of the read that became its baseline. The
    # reply names it as what the counts were compared with, since ``progress`` is the stop's
    # (QA round 2 on #660).
    baseline: str | None = None


@dataclass
class TaskRecord:
    """What the server remembers about a task it started."""

    handle: Handle
    paths: list[str]
    dest: str | None = None
    overwrite: bool | None = None
    recursive: bool | None = None
    recycle: dict[str, bool] = field(default_factory=dict)
    final_status: dict[str, Any] | None = None
    # The sources that landed whole before this one in its call, at the same destination (#580).
    earlier: list[str] = field(default_factory=list)
    # The sources DSM skipped before this one in its call, so the final text can say so (#585).
    skipped_earlier: list[str] = field(default_factory=list)
    # What's reported as already done before this task.
    done_earlier: list[str] = field(default_factory=list)
    # What landed, or is landing, at the call's destination; ``earlier`` isn't that when the task
    # goes elsewhere. A skipped source named like one of these isn't offered overwrite=true.
    landed_earlier: list[str] = field(default_factory=list)
    # Where each of those sources went, when a call has several destinations or a later call met
    # this task: a name only clashes at one destination, and a reply says which it means. One per
    # source: a source skipped at two destinations by two calls keeps the later one.
    dest_of: dict[str, str] = field(default_factory=dict)
    # A stop sent that DSM hasn't confirmed (#657): a status reply then says so instead of
    # offering another stop.
    stop: StopNote | None = None


class TaskRecords:
    """Bounded, expiring in-memory store of task records."""

    def __init__(
        self,
        *,
        max_entries: int = 50,
        ttl: float = 86400.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._max = max_entries
        self._ttl = ttl
        self._clock = clock
        self._items: OrderedDict[str, tuple[float, TaskRecord]] = OrderedDict()

    def _purge(self) -> None:
        now = self._clock()
        for key in [k for k, (created, _) in self._items.items() if now - created > self._ttl]:
            del self._items[key]

    def add(self, record: TaskRecord) -> None:
        self._purge()
        key = str(record.handle)
        known = self._items.pop(key, None)
        if known is not None:
            # A later call that meets the same running task knows less about the first's sources.
            old = known[1]
            record.earlier = list(dict.fromkeys([*old.earlier, *record.earlier]))
            # The later call knows better: a source skipped then may be done now, and the reverse.
            new_skipped, new_done = record.skipped_earlier, record.done_earlier
            record.skipped_earlier = [
                p for p in dict.fromkeys([*old.skipped_earlier, *new_skipped]) if p not in new_done
            ]
            record.done_earlier = [
                p for p in dict.fromkeys([*old.done_earlier, *new_done]) if p not in new_skipped
            ]
            record.landed_earlier = list(
                dict.fromkeys([*old.landed_earlier, *record.landed_earlier])
            )
            record.dest_of = {**old.dest_of, **record.dest_of}
            record.stop = record.stop or old.stop
        self._items[key] = (self._clock(), record)
        while len(self._items) > self._max:
            self._items.popitem(last=False)

    def get(self, handle: Handle) -> TaskRecord | None:
        self._purge()
        entry = self._items.get(str(handle))
        return entry[1] if entry else None

    def now(self) -> float:
        """The store's own clock (monotonic), for a ``StopNote.sent_clock``."""
        return self._clock()

    def note_stop(self, handle: Handle, note: StopNote) -> None:
        """A stop was sent for this task and DSM hasn't confirmed it (#657)."""
        record = self.get(handle)
        if record is None:
            record = TaskRecord(handle=handle, paths=[])
            self.add(record)
        record.stop = note
        logger.debug("Noted an unconfirmed stop of %s (progress then: %s)", handle, note.progress)

    def clear_stop(self, handle: Handle, reason: str) -> None:
        """DSM confirmed a stop, or refused one: an earlier unconfirmed note no longer holds."""
        record = self.get(handle)
        if record is not None and record.stop is not None:
            logger.debug("Cleared the stop note of %s: %s", handle, reason)
            record.stop = None

    def stop_age(self, record: TaskRecord) -> float:
        """Seconds since the record's unconfirmed stop was sent (0 if none)."""
        return 0.0 if record.stop is None else self._clock() - record.stop.sent_clock

    def stop_lapsed(self, record: TaskRecord) -> bool:
        """The noted stop is past ``STOP_CONFIRM_LIMIT``: it doesn't look like it took effect."""
        return record.stop is not None and self.stop_age(record) > STOP_CONFIRM_LIMIT

    def stop_verdict(self, record: TaskRecord, status: dict[str, Any] | None) -> str:
        """For a running task with a noted stop: ``moved`` (its counts changed since),
        ``lapsed`` (past ``STOP_CONFIRM_LIMIT``) or ``pending``. The list and the status reply
        both ask this, so they agree.

        An unsettled note (counts from before the stop) takes this read's counts as its
        baseline and isn't compared yet: movement before DSM acted on the stop isn't a sign
        it failed."""
        now = progress_mark(status) if status is not None else None
        if record.stop is not None and not record.stop.settled:
            if now is not None:
                record.stop = replace(
                    record.stop, mark=now, settled=True, baseline=progress_text(status or {})
                )
                logger.debug("Stop note of %s: baseline counts %s", record.handle, now)
            return "lapsed" if self.stop_lapsed(record) else "pending"
        then = record.stop.mark if record.stop is not None else None
        if then is not None and now is not None and now != then:
            return "moved"
        return "lapsed" if self.stop_lapsed(record) else "pending"

    def compared(self, record: TaskRecord, status: dict[str, Any] | None) -> bool:
        """Whether ``stop_verdict`` will compare this status's counts with a baseline: call it
        first, since the verdict can make an unsettled note's baseline of this read."""
        return (
            record.stop is not None
            and record.stop.settled
            and record.stop.mark is not None
            and status is not None
            and progress_mark(status) is not None
        )

    def set_final(self, handle: Handle, status: dict[str, Any]) -> None:
        record = self.get(handle)
        if record is None:
            record = TaskRecord(handle=handle, paths=[])
            self.add(record)
        record.final_status = status


class StopResult(Enum):
    """How a stop request ended (#512, #497). Only ``CONFIRMED`` means DSM said it stopped;
    ``UNANSWERED`` reached DSM, or may have, and DSM 7.1 often answers a stop only after about
    a minute though it took effect at once (#630); ``REFUSED`` is DSM's error code; ``NOT_SENT``
    never left this machine (its connection couldn't be opened, or the request was too long)."""

    CONFIRMED = "confirmed"
    UNANSWERED = "unanswered"
    REFUSED = "refused"
    NOT_SENT = "not_sent"


async def _stop_background_task(
    client: DsmClient,
    api: str,
    taskid: str,
    version: int,
    task_logger: logging.Logger,
) -> StopResult:
    """Stop a background task (CopyMove, Delete). Logs warnings on failure.

    Says how the stop ended, so an error message never claims a task was stopped when DSM,
    stalled, didn't answer the stop either (QA R1 on #239), and a stop that may have reached
    DSM is told from one that never left (#497)."""
    try:
        await client.request(
            api, "stop", version=version, params={"taskid": taskid}, read_timeout=STOP_WAIT
        )
    except RequestTooLongError as e:
        task_logger.warning("%s task cleanup failed for %s: %s", api, taskid, e)
        return StopResult.NOT_SENT
    except (DsmHttpError, DsmReplyError) as e:
        # A proxy's 502/504 or page: the stop reached it and may have reached DSM.
        task_logger.warning("%s task cleanup unanswered for %s: %s", api, taskid, e)
        return StopResult.UNANSWERED
    except SynologyError as e:
        task_logger.warning("%s task cleanup failed for %s: %s", api, taskid, e)
        # 401 and 599 included: neither shows the task ended (#521; spec), so it may still run.
        return StopResult.REFUSED
    except httpx.TransportError as e:
        task_logger.warning(
            "%s task cleanup %s for %s: %s",
            api,
            "not sent" if never_sent(e) else "unanswered",
            taskid,
            type(e).__name__,
        )
        return StopResult.NOT_SENT if never_sent(e) else StopResult.UNANSWERED
    except Exception:
        task_logger.warning("%s task cleanup failed for %s", api, taskid, exc_info=True)
        return StopResult.UNANSWERED
    return StopResult.CONFIRMED


ProgressCallback = Callable[[float, float | None, str], Awaitable[None]]
# How much a progress value that wouldn't otherwise increase is raised by.
_PROGRESS_STEP = 0.001


class MonotonicProgress:
    """A progress callback whose values always increase, as MCP requires.

    One tool call has one progress token, so a multi-path call wraps its callback once
    and every path's task shares it: a heartbeat, or a count that doesn't exceed the
    last value sent (e.g. path 2 starting near 0), is raised by ``_PROGRESS_STEP`` and
    sent without a total, like a heartbeat, so a client never shows it against the
    wrong total (50.001 of 10); the message still has the real figures.
    Progress is best-effort: a failing callback is logged at DEBUG, never raised.
    """

    def __init__(self, callback: ProgressCallback) -> None:
        self._callback = callback
        self._last: float | None = None

    @classmethod
    def wrap(cls, callback: ProgressCallback | None) -> MonotonicProgress | None:
        """``callback`` as a MonotonicProgress (itself if it already is one)."""
        if callback is None or isinstance(callback, cls):
            return callback
        return cls(callback)

    async def __call__(self, value: float, total: float | None, message: str) -> None:
        if self._last is not None and value <= self._last:
            value = self._last + _PROGRESS_STEP
            total = None
        self._last = value
        try:
            await self._callback(value, total, message)
        except Exception:
            logger.debug("Progress notification failed (%r), ignoring", message, exc_info=True)


@dataclass
class PollResult:
    """How a poll of a background task ended.

    ``stalled``: a status request got no answer (a transport error), an HTTP error
    status (a proxy's 502/504), or an answer that couldn't be read; the task was left
    running, like ``handoff`` (#245, maintainer decision 2026-10-17; #282).

    ``lost``: DSM kept answering that it has no such task (599), so it can't say how the task
    ended. Not stopped: the call asked for this work, and it may still be going, so stopping it is
    the caller's choice, with ``file_task``, unless the call itself is canceled (#521). Handed off
    like ``stalled``, so the call keeps its handle and what it did and didn't do.
    """

    status: dict[str, Any]
    outcome: Literal["finished", "handoff", "poll_error", "stalled", "lost"]
    error: Exception | None = None
    # A ``poll_error``'s stop: how DSM answered it (#497).
    stop: StopResult | None = None


@dataclass
class Handoff:
    """A task left to run on the NAS: its handle, last status, and the stall if any.

    ``stall`` is the status request's error: a ``TransportError`` (no answer), a 599 (DSM has no
    such task, #521) or any other exception (an answer that couldn't be read).
    """

    handle: Handle
    status: dict[str, Any]
    stall: Exception | None = None


def _progress_numbers(status: dict[str, Any]) -> tuple[int, int, str] | None:
    """``(processed, total, "x of y")`` from a status, or None while DSM has no total.

    Delete counts items (``processed_num``); CopyMove counts bytes (``processed_size``;
    vdsm 7.1 and 7.2.2), so a copy of empty files never gets a total.
    """
    total = status.get("total") or 0
    if not isinstance(total, int | float) or total <= 0:
        return None
    if "processed_num" not in status and "processed_size" in status:
        size = int(status.get("processed_size") or 0)
        return size, int(total), f"{format_size(size)} of {format_size(int(total))}"
    processed = int(status.get("processed_num") or 0)
    return processed, int(total), f"{processed:,} of {int(total):,} items"


def progress_mark(status: dict[str, Any]) -> tuple[Any, ...] | None:
    """A status's raw counts (items and bytes processed), to tell whether a task moved; None
    when it has neither."""
    if "processed_num" not in status and "processed_size" not in status:
        return None
    return (status.get("processed_num"), status.get("processed_size"))


def _no_total_text(status: dict[str, Any]) -> str:
    """Progress wording while DSM reports no total (``progress: -1``)."""
    if "processed_num" not in status and "processed_size" in status:
        # CopyMove: no byte total yet, though it may already be copying (vdsm).
        return "no progress figures from DSM yet"
    return "counting items"


# A task ID begins with its start time in epoch seconds: in decimal on the real NAS
# (FileStation_1792248483...), in hex on vdsm 7.1 (FileStation_6AD3911E...).
_TASKID_EPOCH = (
    (re.compile(r"FileStation_(\d{10})"), 10),
    (re.compile(r"FileStation_([0-9A-Fa-f]{8})"), 16),
)
_MAX_TASK_AGE = 30 * 86400.0


def taskid_started(taskid: str, *, now: float | None = None) -> float | None:
    """When a task started, from the epoch seconds its ID begins with (decimal or hex).

    None for any other shape, or a time in the future or over 30 days old, so a
    decimal ID never passes as hex or the other way round. Not ``crtime``:
    ``BackgroundTask.list`` reported a 1 TB delete's ``crtime`` about 9 minutes after
    its start (real NAS, 2026-10-17).
    """
    now = time.time() if now is None else now
    for pattern, base in _TASKID_EPOCH:
        match = pattern.match(taskid)
        if match is not None:
            started = float(int(match.group(1), base))
            if now - _MAX_TASK_AGE <= started <= now + 60:
                return started
    return None


def _elapsed_text(seconds: float) -> str:
    """``under a minute``, ``14 min`` or ``2 h 5 min``."""
    minutes = round(seconds / 60)
    if minutes < 1:
        return "under a minute"
    if minutes < 90:
        return f"{minutes} min"
    return f"{minutes // 60} h {minutes % 60} min"


def progress_text(status: dict[str, Any]) -> str:
    """Human-readable progress of a task status, e.g. ``8 of 342 items, 2%``."""
    numbers = _progress_numbers(status)
    if numbers is None:
        return _no_total_text(status)
    text = numbers[2]
    progress = status.get("progress")
    if isinstance(progress, int | float) and progress >= 0:
        text += f", {round(progress * 100)}%"
    return text


# A task still running this long (seconds) after a stop DSM hasn't confirmed: the stop doesn't
# look like it took effect, so a status reply offers it again (#657). DSM 7.1 has taken about a
# minute to answer a stop that took effect at once (#630).
STOP_CONFIRM_LIMIT = 300.0

# How many 599s in a row before a task counts as lost (#521): about a second at the usual interval.
_LOST_TASK_READS = 3
_LOST_TASK_WAIT = 0.5
# Past this, no more reads, so slow 599s are less likely to outlast a client's reply limit, which
# cancels. It's checked after each read, so a slow read can still run past it.
_LOST_TASK_BOUND = 10.0
# The least a status read waits for its answer when the wait is nearly over (a DSM busy with a
# huge delete can be slow to answer even a status; a read past the wait is a stall, #496).
_MIN_READ = MIN_READ


async def poll_task(
    client: DsmClient,
    *,
    api: str,
    version: int,
    taskid: str,
    wait: float,
    label: str,
    on_progress: ProgressCallback | None = None,
    interval: float = 0.5,
    progress_every: float = 2.0,
    on_cancel_stop: Callable[[StopResult], None] | None = None,
) -> PollResult:
    """Poll a File Station task until it finishes or ``wait`` seconds pass.

    A task still running at the deadline is handed off (left running, not stopped),
    and so is one whose status request gets no answer or an answer that can't be read
    (``stalled``: a transport error, since a DSM stalled by a huge delete is still
    working; an HTTP error status, which is how a reverse proxy reports that same stall
    (504) or a restart (502), #282; or an answer that can't be read; maintainer
    decision 2026-10-17). A DSM error code on a status request stops the task; so does
    cancellation, which then propagates. The exception is 599, "no such task", which isn't a
    verdict on a task this call just started: it's read again a few times, then reported as
    ``lost`` (#521). The deadline is wall-clock (#237), and each status read waits at most what's
    left of it (but at least ``_MIN_READ``), so a slow read can outlast the wait by at most one
    resent read (#496): a read that times out is a stall, handed off. ``on_cancel_stop`` hears
    how a cancel's stop ended, so the runner can record a task that may still run (#512).
    """
    quoted = dsm_str(taskid)
    deadline = monotonic() + wait
    status: dict[str, Any] = {}
    last_progress: float | None = None
    last_numbers: tuple[int, int] | None = None
    report = MonotonicProgress.wrap(on_progress)
    missing_reads = 0
    missing_since = 0.0
    last_missing: SynologyError | None = None

    async def stop() -> StopResult:
        return await _stop_background_task(client, api, quoted, version, logger)

    try:
        while monotonic() < deadline:
            asked = monotonic()
            try:
                reply: Any = await client.request(
                    api,
                    "status",
                    version=version,
                    params={"taskid": quoted},
                    read_timeout=max(deadline - asked, _MIN_READ),
                )
                if not isinstance(reply, dict):
                    raise TypeError("status data is not an object")
                status = reply
                missing_reads = 0
            except (DsmHttpError, DsmReplyError, RequestTooLongError) as e:
                # Not DSM's verdict on the task: a proxy's 502/504 or login page, or a
                # DSM too busy to answer properly. Hand it off like a stall, never stop
                # it; the stop would go through the same broken path anyway (#282). A
                # status URL is short, so a 414 comes from a proxy too (#325).
                logger.warning(
                    "%s status (%r) failed, handing off: %s", api, label, type(e).__name__
                )
                return PollResult(status, "stalled", e)
            except SynologyError as e:
                if e.code != 599:
                    return PollResult(status, "poll_error", e, await stop())
                missing_reads += 1
                last_missing = e
                # At WARNING so CI's logs keep what's needed to find the cause (#521).
                logger.warning(
                    "%s status (%r) answered 599 for %s, read %d of %d, %s",
                    api,
                    label,
                    taskid,
                    missing_reads,
                    _LOST_TASK_READS,
                    "after a status" if status else "with no status yet",
                )
                if missing_reads == 1:
                    missing_since = asked
                if (
                    missing_reads >= _LOST_TASK_READS
                    or monotonic() - missing_since >= _LOST_TASK_BOUND
                ):
                    return PollResult(status, "lost", e)
                await asyncio.sleep(interval)
                continue
            except httpx.TransportError as e:
                # No answer: DSM is probably busy with this very task. Leave it running
                # and hand it off; never stop it (#245, maintainer decision 2026-10-17).
                logger.debug("%s status (%r) unanswered, handing off: %r", api, label, e)
                return PollResult(status, "stalled", e)
            except Exception as e:
                # Any other unexpected answer (a proxy's page is a DsmReplyError, above):
                # the task may well still be running, so hand it off like a stall rather
                # than lose it (QA R1 on #251).
                logger.warning(
                    "%s status (%r) unreadable, handing off: %s", api, label, type(e).__name__
                )
                return PollResult(status, "stalled", e)

            logger.debug("%s status (%r): %s", api, label, status)

            if status.get("finished", False):
                return PollResult(status, "finished")

            if report is not None:
                now = monotonic()
                if last_progress is None or now - last_progress >= progress_every:
                    numbers = _progress_numbers(status)
                    if numbers is not None:
                        processed, total, text = numbers
                        if (processed, total) != last_numbers:
                            last_progress = now
                            last_numbers = (processed, total)
                            await report(processed, total, f"{label}: {text}")
                    elif status.get("progress") == -1:
                        last_progress = now
                        await report(0, None, f"{label}: {_no_total_text(status)}")

            await asyncio.sleep(interval)
    except asyncio.CancelledError:
        # anyio cancel scopes (the MCP SDK's) are level-triggered: shield the stop or
        # it is canceled again at once and the NAS task is orphaned.
        with anyio.CancelScope(shield=True):
            stopped = await stop()
            if on_cancel_stop is not None:
                on_cancel_stop(stopped)
        raise
    # The wait ended during the re-reads: the path check and the reply follow what DSM last said.
    if missing_reads:
        return PollResult(status, "lost", last_missing)
    return PollResult(status, "handoff")


_PAST = {
    "deleting": "deleted",
    "copying": "copied",
    "moving": "moved",
    "restoring": "restored",
}


# This doesn't know what a finished call put there (#580), so this is never said flat.
SKIP_CAUTION = (
    "unless what's there came from this or an earlier call of yours: that would replace it, "
    "possibly with no copy in the recycle bin."
)


def where_it_went(path: str, dest_of: dict[str, str] | None, dest: str | None) -> str:
    """A source as a reply names it, with its destination if that isn't the task's own (#585)."""
    went = (dest_of or {}).get(path, dest)
    # A source named "b (to photos)" can't read as one that went elsewhere (#693): quoted,
    # with or without a marker of its own, since it may stand beside one that has one.
    source = shown_beside(path, " (to ")
    return f"{source} (to {shown(went)})" if went != dest and went else source


def skipped_line(
    removes_source: bool,
    skipped: list[str],
    landed: list[str] | None = None,
    *,
    dest_of: dict[str, str] | None = None,
    dest: str | None = None,
) -> str:
    """A skipped source isn't done, so it's no leftover from a move that worked (#585). DSM's skip
    on a folder means only some of its items: the rest land. So one named like what this call
    landed earlier at that destination, or like a skipped source before it, gets no advice to
    replace it (#580). ``dest_of`` says where each went, ``dest`` where the rest did."""

    def key(path: str) -> tuple[str | None, str]:
        return (dest_of or {}).get(path, dest), name_key(path)

    def named(path: str) -> str:
        return where_it_went(path, dest_of, dest)

    # One a line when two or more (#693); what follows a list starts on its own line.
    line = path_list(
        "Skipped in whole or in part, as an item of that name is already at the destination "
        "(not compared)",
        [named(p) for p in dict.fromkeys(skipped)],
    )
    if removes_source:
        line = then(
            line, "A skipped file is still at the source; a skipped folder keeps the items skipped."
        )
    ran = {key(path) for path in landed or []}
    own: list[str] = []
    others: list[str] = []
    for path in dict.fromkeys(skipped):
        (own if key(path) in ran else others).append(path)
        ran.add(key(path))
    if len(own) == 1:
        line = then(
            line,
            f"Don't retry {named(own[0])} with overwrite=true unless the user asked to replace "
            "that item: what's there may be what this call put there.",
        )
    elif own:
        line = then(
            line,
            path_list(
                "Don't retry these with overwrite=true unless the user asked to replace them, as "
                "what's there may be what this call put there",
                [named(p) for p in own],
            ),
        )
    if others:
        pass_it = "For the others, pass" if own else "Pass"
        line = then(line, f"{pass_it} overwrite=true to replace them, {SKIP_CAUTION}")
    return line


def handoff_reply(
    *,
    verb: str,
    path: str,
    handle: Handle,
    status: dict[str, Any],
    done: list[str],
    not_started: list[str],
    stall: Exception | None = None,
    skipped: list[str] | None = None,
    landed: list[str] | None = None,
    dest: str | None = None,
    dest_of: dict[str, str] | None = None,
) -> str:
    """The reply for a task handed off after the wait: the handle and what to do next.

    ``verb`` is "Still deleting", "Still copying", "Still moving" or "Still restoring".
    ``stall``: the status request's error, for a task handed off because the NAS stopped
    answering, or its answer couldn't be read (#245, maintainer decision 2026-10-17), or it
    kept answering 599 (#521).
    ``dest``: where a copy, move or restore puts it, for a lost task's next step.
    The error's text is never shown, since it may quote the body: a transport error or
    any other exception shows its type, an HTTP error its status, and a non-DSM reply
    a fixed phrase.
    """
    gerund = verb.split()[-1].lower()
    past = _PAST.get(gerund, "done")
    lost = isinstance(stall, SynologyError) and stall.code == 599
    if lost:
        last = f" Last progress: {progress_text(status)}." if status else ""
        first = (
            f"DSM answered that it has no task {gerund} {shown_beside(path, ' (')} (error 599), "
            "so how it ended "
            f"isn't known: it may have finished, failed or still be running.{last} It wasn't "
            f"stopped, so check before starting it again. {_RUNNING_HINT}"
        )
    elif stall is None:
        first = (
            f"{verb} on the NAS: {shown_beside(path, ' (')} ({progress_text(status)}). "
            "This operation keeps "
            "running after this reply, so nothing more needs to be done to finish it."
        )
    else:
        last = f"; last progress: {progress_text(status)}" if status else ""
        if isinstance(stall, httpx.TransportError):
            what, why = "The NAS stopped answering", describe_transport_error(stall)
        elif isinstance(stall, (DsmHttpError, RequestTooLongError)):
            what = "The NAS, or a proxy in front of it, answered a status request with an error"
            why = f"HTTP {stall.status if isinstance(stall, DsmHttpError) else 414}"
        elif isinstance(stall, DsmReplyError):
            what = "The NAS's status reply couldn't be read"
            why = "not a DSM reply; a proxy or captive portal may be answering"
        else:
            what, why = "The NAS's status reply couldn't be read", type(stall).__name__
        first = (
            f"{what} while {gerund} {shown_beside(path, ' (')} ({why}{last}). "
            "It's probably still running "
            "there; don't start it again."
        )
    lines = [
        first,
        f"Handle: `{handle}`",
        "To check on it, call file_task with this handle. To stop it, call file_task with "
        'action="stop" (it may then be partly done).',
    ]
    if done:
        # One a line when two or more (#693).
        lines.append(path_list(f"Already {past}", [where_it_went(p, dest_of, dest) for p in done]))
    if skipped:
        lines.append(
            skipped_line(
                gerund in ("moving", "restoring"), skipped, landed, dest_of=dest_of, dest=dest
            )
        )
    if not_started:
        # A lost task never reports finishing, so "once this one finishes" couldn't be met.
        # Named, not "this one": right after the not-started list, that reads as one of them;
        # and they never ran, so not "again" (#679).
        them = "it" if len(not_started) == 1 else "them"
        advice = f"Run {them} once the task of {shown(path)} finishes."
        if lost and dest:
            # Named: after the list of the lost task's own paths, "run it" read as that task
            # (pre-QA r3 on #693).
            ones = "the one not started" if len(not_started) == 1 else "the ones not started"
            advice = then(f"First: {_where_to_look(gerund, dest, [path])}", f"Then run {ones}.")
        elif lost:
            advice = f"Check {shown(path)} first by listing it, then run {them}."
        # The advice on its own line after a list (#693), so it can't read as part of an item.
        lines.append(then(path_list("Not started", [shown(p) for p in not_started]), advice))
    return "\n".join(lines)


@dataclass
class RunningTask:
    """A running Delete/CopyMove task of this user, as ``BackgroundTask.list`` shows it."""

    handle: Handle
    paths: list[str]
    params: dict[str, Any]
    task: dict[str, Any]

    @property
    def dest(self) -> str | None:
        dest = self.params.get("dest_folder_path")
        return _no_trailing_slash(dest) if isinstance(dest, str) else None

    def record(self) -> TaskRecord:
        """A task record from the task's start ``params``."""
        overwrite = self.params.get("overwrite")
        recursive = self.params.get("recursive")
        return TaskRecord(
            handle=self.handle,
            paths=list(self.paths),
            dest=self.dest,
            overwrite=overwrite if isinstance(overwrite, bool) else None,
            recursive=recursive if isinstance(recursive, bool) else None,
        )


def _no_trailing_slash(path: str) -> str:
    """A path as a task's start params may spell it, for comparing with a normalized one. A second
    guard: ``_list_running`` already strips the slash, and this server's own records are
    normalized, but a record built another way still compares right."""
    return path.rstrip("/") or "/"


def _in_recycle_bin(path: str) -> bool:
    # The one bin rule (#510): /homes/<user>/#recycle is a bin too.
    from mcp_synology.modules.filestation.paths import in_bin

    return in_bin(path)


def _task_kind(api: Any, params: dict[str, Any], paths: list[str]) -> HandleKind | None:
    """The handle kind of a listed task: from its API, ``remove_src`` and source paths."""
    if api == "SYNO.FileStation.Delete":
        return "delete"
    if api != "SYNO.FileStation.CopyMove":
        return None
    if params.get("remove_src") is not True:
        return "copy"
    return "restore" if any(_in_recycle_bin(p) for p in paths) else "move"


async def _list_running(
    client: DsmClient, *, read_timeout: float | None = None
) -> list[RunningTask]:
    """This user's running Delete/CopyMove tasks, from ``SYNO.FileStation.BackgroundTask``
    ``list`` v2, which shows each task's start ``params`` (``path`` as a list; CopyMove
    also ``dest_folder_path``, ``overwrite``, ``remove_src`` as JSON booleans; vdsm 7.1, 7.2.2,
    7.3.2 and 7.4.1). An unexpected reply shape counts as nothing running. Raises DSM and transport
    errors. ``read_timeout``: what's left of a batch call's wait (#512 PR 3).
    """
    data = await client.request(
        "SYNO.FileStation.BackgroundTask", "list", version=2, read_timeout=read_timeout
    )
    tasks = data.get("tasks") if isinstance(data, dict) else None
    if not isinstance(tasks, list):
        logger.debug("BackgroundTask list reply has no task list: %r", data)
        return []
    running: list[RunningTask] = []
    for task in tasks:
        if not isinstance(task, dict) or task.get("finished"):
            continue
        params = task.get("params")
        taskid = task.get("taskid")
        if not isinstance(params, dict) or not isinstance(taskid, str):
            continue
        paths = params.get("path")
        if isinstance(paths, str):
            paths = [paths]
        if not isinstance(paths, list) or not _TASKID_RE.match(taskid):
            continue
        # Another client may send /s/b/, which is the source this server calls /s/b.
        paths = [p.rstrip("/") or "/" for p in paths if isinstance(p, str)]
        dest = params.get("dest_folder_path")
        if isinstance(dest, str):
            # Another client may send /d/, which is the folder this server calls /d.
            params = {**params, "dest_folder_path": dest.rstrip("/") or "/"}
            task = {**task, "params": params}
        kind = _task_kind(task.get("api"), params, paths)
        if kind is None:
            continue
        running.append(RunningTask(Handle(kind, taskid), paths, params, task))
    return running


async def running_task(
    client: DsmClient,
    *,
    api: str,
    path: str,
    params: dict[str, Any] | None = None,
    read_timeout: float | None = None,
) -> dict[str, Any] | None:
    """This user's running (unfinished) task of ``api`` on ``path``, as DSM lists it.

    ``params``, if given, must match the task's start params too. None if there is
    none, or if ``list`` fails (a read past ``read_timeout`` included): the check is a guard,
    never a reason to refuse an operation.
    """
    try:
        tasks = await _list_running(client, read_timeout=read_timeout)
    except (SynologyError, httpx.TransportError) as e:
        # The duplicate-task guard (#245) is down for this call: a WARNING, as for copy's.
        # The type too: an httpx timeout's text is empty (pre-QA r4 on #687).
        logger.warning(
            "BackgroundTask list failed, skipping the running-task check: %s: %s",
            type(e).__name__,
            e,
        )
        return None
    return find_running(tasks, api=api, path=path, params=params)


def find_running(
    tasks: list[RunningTask],
    *,
    api: str,
    path: str,
    params: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """The task of ``api`` on ``path`` among ``tasks``, as ``running_task`` looks for it."""
    for task in tasks:
        if task.handle.api != api or path not in task.paths:
            continue
        if params and any(task.params.get(k) != v for k, v in params.items()):
            continue
        return task.task
    return None


_LANDINGS: weakref.WeakKeyDictionary[DsmClient, dict[str, RunningTask]] = (
    weakref.WeakKeyDictionary()
)


# The tool call this task runs in: its tracker and the taskids it started, so nested calls
# share them and its own tasks aren't a clash for its own later sources.
_TRACKING: contextvars.ContextVar[tuple[Callable[[RunningTask], None], list[str]] | None] = (
    contextvars.ContextVar("tracking", default=None)
)


@contextmanager
def tracked_landings(client: DsmClient) -> Iterator[Callable[[RunningTask], None]]:
    """Keeps the tasks one copy, move or restore call starts where a parallel call on this client
    finds them, until this call returns (#597). DSM's list can't serve for this: a small move has
    usually finished by the time a parallel call reads it (probe on vdsm, 38 of 40 parallel moves
    both ran, on all four versions), and a finished task isn't listed as running. Yields the
    function that records a task, to call with the destination's lock held."""
    outer = _TRACKING.get()
    if outer is not None:
        # Inside a call that tracks already (a restore records its landings before its batch
        # runs): its tasks stay until that call returns.
        yield outer[0]
        return
    landings = _LANDINGS.setdefault(client, {})
    mine: list[str] = []

    def track(task: RunningTask) -> None:
        landings[task.handle.taskid] = task
        mine.append(task.handle.taskid)

    token = _TRACKING.set((track, mine))
    try:
        yield track
    finally:
        _TRACKING.reset(token)
        records = [landings.pop(taskid, None) for taskid in mine]
        # A source this call never started won't land: a parallel call that read the record
        # mid-list mustn't be refused for it (QA round 3 on #597). A started one keeps its
        # record in that snapshot, as its task may have finished just now.
        started = {
            path
            for task in records
            if task is not None and not task.task.get("pending")
            for path in task.paths
        }
        for task in records:
            if task is not None and task.task.get("pending") and not set(task.paths) & started:
                task.task["withdrawn"] = True


_PENDING_IDS = itertools.count(1)


def pending_landing(
    kind: HandleKind, path: str, dest: str, *, overwrite: bool, remove_src: bool
) -> RunningTask:
    """What a call is about to land, recorded before it starts any task (QA round 2 on #597):
    a parallel call that starts first must not land the same name where this one will. Its
    handle names no DSM task."""
    return RunningTask(
        Handle(kind, f"pending-{next(_PENDING_IDS)}"),
        [path],
        {"dest_folder_path": dest, "overwrite": overwrite, "remove_src": remove_src},
        {"local": True, "pending": True},
    )


async def tasks_for_landing_check(
    client: DsmClient, *, read_timeout: float | None = None
) -> tuple[list[RunningTask], list[RunningTask]]:
    """This user's running tasks as DSM lists them, and every task the check should look at: those
    plus the ones parallel calls on this client have started. If ``list`` fails DSM's part is
    empty: a guard never refuses the call (#587), but it did not run on them, so this logs a
    WARNING, and the tool descriptions say it can happen. The parallel calls' tasks are
    read first: one can finish while ``list`` is answered."""
    # This call's own tasks aren't a clash for its own sources: those are refuse_same_names'.
    current = _TRACKING.get()
    own = set(current[1]) if current is not None else set()
    local = [t for t in _LANDINGS.get(client, {}).values() if t.handle.taskid not in own]
    try:
        listed = await _list_running(client, read_timeout=read_timeout)
    except (SynologyError, httpx.TransportError) as e:
        logger.warning(
            "BackgroundTask list failed, leaving DSM's tasks out of the running-task checks "
            "(this server's own calls are still checked): %s: %s",
            type(e).__name__,
            e,
        )
        listed = []
    known = {task.handle.taskid for task in listed}
    local = [task for task in local if not task.task.get("withdrawn")]
    return listed, listed + [task for task in local if task.handle.taskid not in known]


def landings_now(client: DsmClient) -> list[RunningTask]:
    """The landings parallel calls on this client hold right now (not this call's own, nor a
    withdrawn one). #861's check adds them to ``tasks_for_landing_check``'s after DSM's list
    returns: its callers hold no destination lock, so a parallel call can record its landing and
    start while that list is answered, which DSM's answer may predate (pre-QA r1 on #861).
    #587's check doesn't: under the lock, the first of two calls to record would then be refused
    too, by the second's record, and neither would land."""
    current = _TRACKING.get()
    own = set(current[1]) if current is not None else set()
    # A withdrawn record has already left _LANDINGS (tracked_landings pops before it marks):
    # the filter is the same rule as tasks_for_landing_check's, kept should that order change.
    return [
        t
        for t in _LANDINGS.get(client, {}).values()
        if t.handle.taskid not in own and not t.task.get("withdrawn")
    ]


def running_landing(
    tasks: list[RunningTask], *, sources: list[str], dest: str, overwrite: bool, remove_src: bool
) -> tuple[str, str, RunningTask] | None:
    """A source of this call, the path it clashes with and this user's running copy, move or
    restore that would land both in ``dest`` under one name, where either one replaces (#587): the
    later task would replace what the earlier landed, and for a move the original is already gone.
    Names compare as ``refuse_same_names`` does. The same source under the same operation is left
    out: that's a second run of it, which ``find_running`` hands back. A delete has no ``dest``, so
    it never matches. What a finished call put there can't be known here."""
    for task in tasks:
        if task.dest != dest:
            continue
        if not overwrite and task.params.get("overwrite") is not True:
            continue
        same_operation = task.params.get("remove_src") is remove_src
        for source in sources:
            key = name_key(source)
            for path in task.paths:
                if name_key(path) == key and (path != source or not same_operation):
                    return source, path, task
    return None


def _parts(path: str) -> list[str]:
    """A path's parts as ``busy_path`` compares them: case ignored, as ``name_key`` does."""
    return [part.casefold() for part in path.split("/") if part]


def _relation(mine: list[str], theirs: list[str]) -> str | None:
    """How a path (``mine``) relates to a task's path (``theirs``): ``is``, ``holds`` or ``is
    inside``; None when neither holds the other."""
    if theirs == mine:
        return "is"
    if theirs[: len(mine)] == mine:
        return "holds"
    if mine[: len(theirs)] == theirs:
        return "is inside"
    return None


def busy_path(
    tasks: list[RunningTask], path: str, *, moving: bool = False
) -> tuple[str, RunningTask, str, str] | None:
    """What of this user's running copy, move or restore ``path`` is, holds or is inside: where
    the task is landing (#861), or a running move's or restore's source, which it's still taking
    away (#658, maintainer decision 2026-12-10, option A). A delete, a move or a rename of it
    would act on what the task is still writing or moving. Gives that path (the landing, which is
    the destination and the source's name, or the source), the task, how ``path`` relates to it
    (``is``, ``holds`` or ``is inside``), and its role, ``landing`` or ``source``. Landings are
    checked first. A delete task lands nowhere; what lands beside ``path`` in the same folder isn't
    a clash; a copy only reads its sources. ``moving``: the caller is a move or a restore, and a
    source DSM lists as already moving under exactly its own spelling is a second run of it, which
    ``find_running`` hands back (#245), not a clash, and so is a parallel call's own record of
    it. One only a parallel call through this server holds, DSM not listing it yet, isn't handed
    back (``find_running`` reads DSM's list alone), so it's refused (pre-QA r1 on #658: it started
    a second move). Parts compare ignoring case, as ``running_landing``'s
    names do: a refusal costs less than a lost file."""
    mine = _parts(path)
    for task in tasks:
        dest = task.dest
        if task.handle.kind == "delete" or dest is None:
            continue
        for source in task.paths:
            landing = f"{dest.rstrip('/')}/{source.rsplit('/', 1)[-1]}"
            relation = _relation(mine, _parts(landing))
            if relation is not None:
                return landing, task, relation, "landing"
    # What DSM lists as moving: a parallel call's own record of the same source (kept until that
    # call returns) is then that task too, handed back with it (pre-QA r2 on #658).
    listed = {
        source
        for task in tasks
        if task.handle.kind in ("move", "restore") and not task.task.get("local")
        for source in task.paths
    }
    for task in tasks:
        if task.handle.kind not in ("move", "restore"):
            continue
        for source in task.paths:
            relation = _relation(mine, _parts(source))
            if relation is None:
                continue
            if moving and source == path and path in listed:
                continue
            return source, task, relation, "source"
    return None


async def running_task_for(client: DsmClient, *, api: str, path: str) -> str | None:
    """The taskid of this user's running task of ``api`` on ``path``, or None."""
    task = await running_task(client, api=api, path=path)
    return str(task["taskid"]) if task else None


_GERUND: dict[HandleKind, str] = {
    "delete": "deleting",
    "copy": "copying",
    "move": "moving",
    "restore": "restoring",
}
_LIST_HINT = "List the path to see what's left."
_RUNNING_HINT = "Call file_task with no handle to see what's running."
_UNAVAILABLE_CODES = (102, 103, 104)


def _where_to_look(gerund: str, dest: str, sources: list[str]) -> str:
    """Where a lost copy, move or restore can be checked: a folder appears at the destination as
    soon as it starts, so what's there may not be all of it (QA round 3 on #590)."""
    moved = gerund in ("moving", "restoring")
    partly = f"a folder there may be only partly {_PAST.get(gerund, 'done')}"
    look = [*(sources if moved else []), dest]
    if len(look) == 1:
        return f"List {shown(dest)} to see what's there; {partly}."
    # One a line when there are two or more (#693): "List X and Y" read a folder named
    # "a and photos" as two.
    return path_list(f"List these to see what's there ({partly})", [shown(p) for p in look])


def _describe(kind: HandleKind, paths: list[str], dest: str | None) -> str:
    """``deleting /s/a`` or ``moving /s/b to /s/d/``; ``moving 2 items to /s/d/`` for more than
    one path, which the caller lists one a line (#693)."""
    # Its lines put " (<progress>)" right after it (pre-QA r1 on #706).
    where = (
        # " to <dest>" follows it when there's a destination, " (<progress>)" when not (QA r1
        # on #717).
        shown_beside(paths[0], " to " if dest and kind != "delete" else " (")
        if len(paths) == 1
        else f"{len(paths)} items"
        if paths
        else ""
    )
    # The folder quoted, then its slash, as the tools' summaries write it (#688).
    to = f" to {shown_beside(dest, ' (')}/" if dest and kind != "delete" else ""
    return f"{_GERUND[kind]} {where or '(path unknown)'}{to}"


@dataclass
class DiscoveryNote:
    """The one-time note about tasks found running at a process's first connection."""

    lines: dict[str, str]  # handle -> "  deleting /s/a (8 of 342 items, 2%), handle `...`"

    def text(self, *, skip: str | None = None) -> str | None:
        """The note, leaving out ``skip`` (the handle a file_task reply is about); None
        when nothing is left."""
        rest = [line for handle, line in self.lines.items() if handle != skip]
        if not rest:
            return None
        return "\n".join(
            [
                f"Note: {len(rest)} operation(s) still running on the NAS:",
                *rest,
                "Use file_task to check on them or stop them.",
            ]
        )


async def discover_running_tasks(client: DsmClient, records: TaskRecords) -> DiscoveryNote | None:
    """Seed ``records`` from this user's running tasks; the one-time note, or None.

    Run once at the first connection of a server process, so a later file_task status
    after a restart gives the full result. Any failure is logged at DEBUG and ignored.
    """
    try:
        tasks = await _list_running(client)
        if not tasks:
            return None
        lines: dict[str, str] = {}
        for task in tasks:
            records.add(task.record())
            line = (
                f"  {_describe(task.handle.kind, task.paths, task.dest)} "
                f"({progress_text(task.task)}), handle `{task.handle}`"
            )
            if len(task.paths) > 1:
                # Its paths one a line under it (#693).
                line = path_list(f"{line}, its items", [shown(p) for p in task.paths], "    ")
            lines[str(task.handle)] = line
    except Exception as e:
        # Malformed task data included: discovery must never fail a tool call.
        logger.debug("Running-task discovery failed, ignoring: %s", e)
        return None
    return DiscoveryNote(lines)


async def _list_reply(client: DsmClient, records: TaskRecords) -> str:
    try:
        tasks = await _list_running(client)
    except SynologyError as e:
        if e.code in _UNAVAILABLE_CODES:
            return (
                "Listing running tasks isn't available on this DSM version. Use the handle "
                "from the delete, copy, move or restore reply to check on a task."
            )
        synology_error_response("List running tasks", e)
    if not tasks:
        return "No File Station delete, copy or move tasks are running for this user."
    rows = []
    for task in tasks:
        start = taskid_started(task.handle.taskid)
        started = format_timestamp(start) if start is not None else "unknown"
        to = f" -> {shown(task.dest)}/" if task.dest and task.handle.kind != "delete" else ""
        rows.append(
            [
                f"`{task.handle}`",
                task.handle.kind,
                ", ".join(map(shown, task.paths)) + to,
                started,
                progress_text(task.task) + _stop_note(records, task.handle, task.task),
            ]
        )
    return format_table(
        ["Handle", "Operation", "Path(s)", "Started", "Progress"],
        rows,
        title=f"Running File Station tasks ({len(rows)})",
    )


def _stop_note(records: TaskRecords, handle: Handle, status: dict[str, Any] | None = None) -> str:
    """A list row's note for a task a stop was sent to, unconfirmed (#657). ``status``: the
    task's status in the list, so the row says what a status call would."""
    record = records.get(handle)
    if record is None or record.stop is None:
        return ""
    sent = f"; stop sent {format_timestamp(record.stop.sent)}"
    if records.stop_verdict(record, status) != "pending":
        return f"{sent}, doesn't look like it took effect"
    return f"{sent}, not confirmed yet"


async def _final_text(
    client: DsmClient, handle: Handle, status: dict[str, Any], record: TaskRecord | None
) -> str:
    """A finished task's result: the original tool's text when the record allows it."""
    from mcp_synology.modules.filestation.operations import (  # local: operations imports tasks
        _as_restore,
        _copy_move_result,
        _copy_move_summary,
        _delete_result,
        _delete_summary,
    )

    if record is not None and len(record.paths) == 1:
        path = record.paths[0]
        if handle.kind == "delete":
            recursive = record.recursive if record.recursive is not None else True
            _delete_result(status, path, recursive=recursive)
            return await _delete_summary(client, record.paths, record.recycle)
        if record.dest is not None:
            operation = handle.kind.capitalize()
            size, skipped = _copy_move_result(
                status,
                path,
                operation,
                record.done_earlier,
                dest=record.dest,
                skipped_so_far=record.skipped_earlier,
                dest_of=record.dest_of,
                landed=record.landed_earlier,
            )
            text = await _copy_move_summary(
                client,
                record.paths,
                record.dest,
                handle.kind != "copy",
                size,
                [path] if skipped else [],
                # A skipped folder lands its other items, so it warns like one that landed (#585).
                earlier=[
                    *record.earlier,
                    *(
                        p
                        for p in [*record.done_earlier, *record.skipped_earlier]
                        if record.dest_of.get(p, record.dest) == record.dest
                    ),
                ],
                # A record can't know what else the call left in that folder: a source skipped,
                # one not started, or everything before a restart.
                only_named_sources_removed=True,
            )
            if record.done_earlier:
                past = _PAST[_GERUND[handle.kind]]
                earlier_done = path_list(
                    f"Already {past} before this task",
                    [where_it_went(p, record.dest_of, record.dest) for p in record.done_earlier],
                )
                text += f"\n\n{earlier_done}"
            if record.skipped_earlier:
                line = skipped_line(
                    handle.kind != "copy",
                    record.skipped_earlier,
                    record.landed_earlier,
                    dest_of=record.dest_of,
                    dest=record.dest,
                )
                text += f"\n\nBefore this task: {line}"
                # A result with skips starts with [!], as the first line is what gets read.
                if text.startswith("[+]"):
                    text = "[!]" + text.removeprefix("[+]")
            if handle.kind == "restore":
                text = _as_restore(text, path.split("/")[1])
            return text
    return _generic_final(handle, status)


def _generic_final(handle: Handle, status: dict[str, Any]) -> str:
    """A finished task's result without a record: what DSM's final status says."""
    if handle.kind == "delete":
        done = f"{int(status.get('processed_num') or 0):,} items processed"
    else:
        done = f"{format_size(int(status.get('processed_size') or 0))} processed"
    from mcp_synology.modules.filestation.operations import (  # local: operations imports tasks
        _code_text,
        _partial_note,
    )

    lines = [f"{handle.kind.capitalize()} finished: {done}."]
    # Codes kept as DSM sent them: this report has to survive any status (QA r1 on #366).
    failed: list[tuple[str, object]] = []
    error = status.get("error")
    if error:
        code = error.get("code", 0) if isinstance(error, dict) else error
        failed.append((str(status.get("path") or "task"), code))
    errors = status.get("errors")
    if isinstance(errors, list):
        failed.extend(
            (str(e.get("path") or "item"), e.get("code", 0)) for e in errors if isinstance(e, dict)
        )
    if failed:
        # One a line when two or more (#693).
        text = path_list(
            "DSM reported errors", [f"{shown_beside(p, ' (')} ({_code_text(c)})" for p, c in failed]
        )
        if handle.kind != "delete":
            # No record of the source here, so a 408 can't be told apart: say it anyway.
            text = then(text, _partial_note(status, failed, handle.kind.capitalize(), None, None))
        lines.append(text)
    skip = status.get("skipstatus")
    skip_value = (skip.get("status") or "unseen") if isinstance(skip, dict) else skip
    if skip_value not in (None, "", "none"):
        lines.append(
            "Some items were skipped (that name is already at the destination, overwrite=false)."
        )
    lines.append("List the path to see the details.")
    return "\n".join(lines)


_NOT_STOPPED = "That task had already finished, so nothing was stopped."

# A status or stop request that never reached DSM (QA r2 on #847): a connection that couldn't
# be opened, a proxy that refused it (ProxyError), no connection free in the pool, or one httpx
# refused to send. The set Storage and Surveillance Station use (_NOT_SENT); File Station's
# never_sent is narrower, which #442 tracks for its other callers.
_STOP_NOT_SENT = (
    httpx.ConnectError,
    httpx.ConnectTimeout,
    httpx.PoolTimeout,
    httpx.ProxyError,
    httpx.UnsupportedProtocol,
    httpx.LocalProtocolError,
)


def _not_reached(exc: Exception) -> bool:
    return isinstance(exc, _STOP_NOT_SENT)


# The statuses a proxy gives when DSM behind it is busy or down (#643): a status read answered
# with one sends the stop anyway. Any other HTTP error (a 4xx, a 414, a 511 captive portal,
# a 501 or 505) or a page that isn't DSM's would answer the stop the same way.
_BUSY_STATUSES = (500, 502, 503, 504)
# A stop after an unread status is sent only with this much of STOP_DEADLINE left: wait_left()'s
# 1 s floor would otherwise send it past the deadline (QA r1 on #847).
_STOP_FLOOR = 2.0

# After a stop whose effect isn't known, for a handle with no record to note it on: nothing
# holds off another stop, so the reply doesn't promise a hold (pre-QA r1 on #643).
_CHECK_BEFORE_ANOTHER = (
    "Call file_task with this handle to see whether it's still running before sending another stop."
)


class _StatusUnreadError(Exception):
    """A status read before a stop got no answer, or one that couldn't be read (#643): the stop
    is sent anyway. ``failed`` says how the read failed, to end "the status check before it";
    ``http_5xx``: the read got a 5xx."""

    def __init__(self, failed: str, *, http_5xx: bool = False) -> None:
        super().__init__(failed)
        self.failed = failed
        self.http_5xx = http_5xx


def _unanswered(
    handle: Handle, exc: httpx.TransportError, *, operation: str, request: str, note: str
) -> NoReturn:
    """Raise the structured error for a status or stop request DSM didn't answer (#237)."""
    timed_out = isinstance(exc, httpx.TimeoutException)
    what = "didn't answer" if timed_out else "lost the connection during"
    if _not_reached(exc):
        # The request never reached DSM (as Photos says).
        what = "couldn't be reached for"
    error_response(
        ErrorCode.TIMEOUT if timed_out else ErrorCode.UNAVAILABLE,
        f"{operation} failed: DSM {what} the {request} request for `{handle}` "
        f"({describe_transport_error(exc)}).{note}",
        retryable=note != STOP_MAY_HAVE_WORKED,
        param="handle",
        value=str(handle),
        suggestion=(
            "Call file_task with this handle to see whether the task is still running, "
            "or list the path to see what's left."
        ),
    )


def _unreadable(
    handle: Handle,
    exc: DsmHttpError | DsmReplyError | RequestTooLongError,
    *,
    operation: str,
    note: str,
) -> NoReturn:
    """Raise the structured error for a status or stop request answered with an HTTP error
    status or something that isn't a DSM reply (a proxy's 502 or login page, #282). A 414
    comes from a proxy too: a status or stop URL is short, so its own suggestion (make the
    request smaller) doesn't apply (#325)."""
    follow_up = (
        "Call file_task with this handle to see whether the task is still running, or list "
        "the path to see what's left."
    )
    hint = None if isinstance(exc, RequestTooLongError) else exc.suggestion
    if note == STOP_MAY_HAVE_WORKED:
        hint = check_before_another_stop(hint)
    error_response(
        ErrorCode.UNAVAILABLE,
        f"{operation} failed for `{handle}`: {exc}{note}",
        retryable=exc.retryable and note != STOP_MAY_HAVE_WORKED,
        param="handle",
        value=str(handle),
        suggestion=f"{hint} {follow_up}" if hint else follow_up,
    )


def _relogin_failed(
    handle: Handle, exc: httpx.TransportError | SynologyError, *, request: str
) -> NoReturn:
    """Raise the error for a stop whose ``request`` (status or stop) met an expired session and
    whose re-login then failed (QA r1 on #847): DSM refused the request before acting on it, so
    nothing was stopped, and a stop sent now would meet the same expired session and log in
    again, past an MCP client's 60 s."""
    busy = True  # no answer, no connection or a proxy's 5xx: DSM or the path to it is busy
    retryable = True
    advice = getattr(exc, "suggestion", None)
    if isinstance(exc, httpx.TransportError):
        why = describe_transport_error(exc)
    elif isinstance(exc, DsmHttpError):
        why = f"HTTP {exc.status}"
        busy, retryable = exc.status >= 500, exc.retryable
    elif isinstance(exc, DsmReplyError):
        why = "an answer that isn't DSM's"
        busy, retryable = False, exc.retryable
    elif isinstance(exc, RequestTooLongError):
        # No DSM code, and its own advice (make the request smaller) doesn't fit a login (#852).
        why = "HTTP 414"
        busy, retryable, advice = False, False, SHORT_REQUEST_414
    else:
        # A DSM error code from the login other than refused credentials (those raise
        # AuthenticationError, which gives its own error): 402, 407 (QA r2 on #847). DSM's own
        # text for the code, never a value from the request.
        why = f"DSM error {exc.code}: {str(exc).rstrip('.')}"
        busy, retryable = False, exc.retryable
    then = (
        "Try the stop again shortly: DSM may be busy."
        if busy
        else "Try the stop again once that's fixed."
    )
    error_response(
        ErrorCode.TIMEOUT if isinstance(exc, httpx.TimeoutException) else ErrorCode.UNAVAILABLE,
        f"Stop task failed: the session had expired when the {request} request for `{handle}` "
        f"was sent, and logging in again failed ({why}). Nothing was stopped.",
        retryable=retryable,
        param="handle",
        value=str(handle),
        # The login error's own advice first, as _unreadable does (pre-QA r6 on #847): a 402's
        # application privilege, a 407's Auto Block.
        suggestion=" ".join(
            part
            for part in (
                advice,
                then,
                "Call file_task with this handle to see whether the task is still running.",
            )
            if part
        ),
    )


async def file_task(
    client: DsmClient,
    *,
    records: TaskRecords,
    handle: str | None = None,
    action: Literal["status", "stop"] = "status",
) -> str:
    """List, follow up on, or stop a handed-off delete/copy/move/restore (#245).

    Without a handle: this user's running Delete/CopyMove tasks. With one: its
    progress or final result (``status``), or stop it (``stop``). The handle is
    validated before any DSM call; its prefix picks the API. ``stop`` without a handle
    is ``invalid_parameter`` (it never lists or stops anything). ``stop`` reads the status
    first and stops only a task that is still running, one DSM keeps answering 599 for, or one
    whose status read gets no answer, a 500/502/503/504 or unreadable data (#643), the last
    two unconfirmed (never after a failed re-login, QA r1 on #847):
    CopyMove ``stop`` answers success for any taskid, so its answer alone can't say whether
    anything was stopped.
    """
    if action == "stop" and (handle is None or not handle.strip()):
        error_response(
            ErrorCode.INVALID_PARAMETER,
            "Stopping needs a handle; nothing was stopped.",
            retryable=False,
            param="handle",
            value=handle,
            suggestion=(
                "Call file_task without a handle to list the running operations and their "
                'handles, then call it again with the handle and action="stop".'
            ),
        )
    if handle is None:
        return await _list_reply(client, records)
    parsed = parse_handle(handle)
    record = records.get(parsed)
    paths = record.paths if record is not None else []
    # A task of several paths is named by its count, and its paths listed last, one a line
    # (#693), so no separator inside a name can read as another path.
    many = len(paths) > 1
    what = (
        f"{len(paths)} items (listed last)"
        if many
        # Its lost-task line puts ": " after it (pre-QA r2 on #706).
        else shown_beside(paths[0], ": ")
        if paths
        else f"`{parsed}`"
    )
    reply = await _file_task_reply(client, records, parsed, record, action, paths, what)
    if many:
        reply = f"{reply}\n{path_list('Its items', [shown(p) for p in paths])}"
    return reply


async def _file_task_reply(
    client: DsmClient,
    records: TaskRecords,
    parsed: Handle,
    record: TaskRecord | None,
    action: Literal["status", "stop"],
    paths: list[str],
    what: str,
) -> str:
    """`file_task`'s reply for a handle, ``what`` naming its task's paths."""
    version = client.apis.negotiate_version(parsed.api, max_version=2)
    taskid = dsm_str(parsed.taskid)

    # A stop ends by STOP_DEADLINE from here, however slow DSM is (#630); a status check
    # keeps the client's own timeout for its status read, and its summary gets what's left of
    # the same deadline (#638).
    call = CallDeadline(STOP_DEADLINE)
    deadline = call if action == "stop" else None

    def time_left() -> float:
        return float("inf") if deadline is None else deadline.left()

    def wait_left() -> float:
        """A request's read timeout during a stop: STOP_WAIT, or less as the deadline nears."""
        return max(MIN_READ, min(STOP_WAIT, time_left()))

    async def final_in_time(status: dict[str, Any]) -> str:
        """``_final_text`` within what's left of the call's deadline (QA round 1 on #632; a
        status check too, #638): its summary can read the destination or the recycle bin, at
        the client's default timeout. Out of time, the reply is what the status says, and a
        later file_task gives the rest from the record."""
        if record is None or len(record.paths) != 1:
            return await _final_text(client, parsed, status, record)  # no request without one
        # Always tried: a summary that needs no request is whole even with no time left (pre-QA
        # r3 on #632).
        try:
            return await call.within(_final_text(client, parsed, status, record))
        except TimeoutError:
            logger.debug("Final result of %s not read within the call's deadline", parsed)
        return (
            f"{_generic_final(parsed, status)}\n(DSM was too slow to check the details, such as "
            "what's at the destination or in the recycle bin: file_task with this handle shows "
            f"them.){earlier_skip()}"
        )

    async def status_or_none(
        stop_note: str = "", *, unread_sends: bool = False
    ) -> dict[str, Any] | None:
        """The task's status, or None when DSM keeps saying it doesn't have it (599). One 599 isn't
        a verdict (#521): a stop dropped on it would leave a running delete going. Once a final
        result is remembered it is: DSM forgets a task after one read, and the result can't change.
        ``unread_sends``: a stop's status read raises ``_StatusUnreadError`` when it gets no answer,
        a 500/502/503/504 or data from DSM that can't be read, so the stop is sent anyway (#643),
        unless it failed inside a re-login or left under ``_STOP_FLOOR`` (QA r1 on #847): a busy NAS
        that doesn't answer is when a user most wants to cancel, and a task ID is unique. A 4xx,
        a 414 or a page that isn't DSM's stays an error: the proxy would answer the stop the same
        way."""
        reads = 1 if record is not None and record.final_status is not None else _LOST_TASK_READS
        started = time.monotonic()
        for read in range(reads):
            try:
                with trace_calls() as trace:
                    try:
                        data: dict[str, Any] = await client.request(
                            parsed.api,
                            "status",
                            version=version,
                            params={"taskid": taskid},
                            read_timeout=wait_left() if deadline is not None else None,
                        )
                    except (httpx.TransportError, SynologyError) as e:
                        # Credentials DSM refused give their own error (AuthenticationError).
                        if (
                            unread_sends
                            and trace.relogin
                            and not isinstance(e, AuthenticationError)
                        ):
                            # The session expired and logging in again failed: a stop would
                            # meet the same session and log in again (QA r1 on #847).
                            _relogin_failed(parsed, e, request="status")
                        raise
                if not isinstance(data, dict):
                    if unread_sends and time_left() >= _STOP_FLOOR:
                        # DSM itself answered, so a stop reaches it (#643).
                        raise _StatusUnreadError("got data from DSM that couldn't be read")
                    # Not "no such task", which sends a stop: it's a reply that can't be read.
                    raise DsmReplyError(f"{parsed.api} status: the reply's data isn't an object.")
            except (DsmHttpError, DsmReplyError, RequestTooLongError) as e:
                stopping = action == "stop"
                # Only a busy proxy's status sends the stop anyway (#643): a 4xx, 414, 511 or
                # page (a login or captive portal) would answer the stop the same way, so
                # nothing would reach DSM, and "Nothing was stopped." stays true (pre-QA r1, r2,
                # r4 on #643).
                if (
                    unread_sends
                    and isinstance(e, DsmHttpError)
                    and e.status in _BUSY_STATUSES
                    and time_left() >= _STOP_FLOOR
                ):
                    # A fixed phrase, never the error's text.
                    raise _StatusUnreadError(f"got HTTP {e.status}", http_5xx=True) from e
                _unreadable(
                    parsed,
                    e,
                    operation="Stop task" if stopping else "Check task",
                    note=stop_note if stopping else "",
                )
            except SynologyError as e:
                if e.code != 599:
                    synology_error_response("Stop task" if action == "stop" else "Check task", e)
                if (
                    read + 1 >= reads
                    or time.monotonic() - started >= _LOST_TASK_BOUND
                    or time_left() < _LOST_TASK_WAIT + 1
                ):
                    return None
                await asyncio.sleep(_LOST_TASK_WAIT)
                continue
            except httpx.TransportError as e:
                stopping = action == "stop"
                if unread_sends and time_left() >= _STOP_FLOOR:
                    how = "couldn't reach DSM" if _not_reached(e) else "got no answer"
                    raise _StatusUnreadError(f"{how} ({describe_transport_error(e)})") from e
                _unanswered(
                    parsed,
                    e,
                    operation="Stop task" if stopping else "Check task",
                    request="status",
                    note=stop_note if stopping else "",
                )
            return data
        return None

    def gone(*, stop_sent: bool = False) -> str:
        # A stop request must hear that this call can't say it worked ("or been stopped"
        # alone reads as "your stop worked").
        sent = " A stop was sent, but DSM can't confirm it." if stop_sent else ""
        if paths:
            # Ours, but DSM says it doesn't have it: a finished Delete is forgotten unless a status
            # read caught it finishing, and a 599 can pass (#521), so it may still be running.
            hint = _LIST_HINT
            if record is not None and record.dest and parsed.kind != "delete":
                hint = _where_to_look(_GERUND[parsed.kind], record.dest, paths)
            return then(
                f"DSM has no task for the {parsed.kind} of {what}: it may have finished, failed, "
                f"been stopped or still be running.{sent} {_RUNNING_HINT}",
                hint,
            )
        return (
            "DSM has no task with this handle: it may have finished, failed, been stopped or still "
            f"be running, or have been started by a different DSM user.{sent} {_RUNNING_HINT} "
            f"{_LIST_HINT}"
        )

    def earlier_skip() -> str:
        if record is None or not (record.done_earlier or record.skipped_earlier):
            return ""
        lines = []
        if record.done_earlier:
            lines.append(
                path_list(
                    f"Already {_PAST[_GERUND[parsed.kind]]} before this task",
                    [where_it_went(p, record.dest_of, record.dest) for p in record.done_earlier],
                )
            )
        if record.skipped_earlier:
            lines.append(
                skipped_line(
                    parsed.kind != "copy",
                    record.skipped_earlier,
                    record.landed_earlier,
                    dest_of=record.dest_of,
                    dest=record.dest,
                )
            )
        return "\n" + "\n".join(lines)

    def note_unconfirmed(
        sent: tuple[float, float], status: dict[str, Any] | None, *, after: bool = False
    ) -> bool:
        """#657: a later status call says a stop was sent (``sent``: Unix time and the store's
        clock just before it went), with the progress a status read gave. ``after``: that read
        came after the stop, so its counts are the baseline; otherwise the next read's are.

        False, noting nothing, for a handle with no record and no status read showing its task:
        a made-up handle mustn't add records (pre-QA r6 on #660; pre-QA r2 on #643)."""
        if record is None and status is None:
            logger.debug("No record of %s, so its unconfirmed stop isn't noted", parsed)
            return False
        records.note_stop(
            parsed,
            StopNote(
                sent=sent[0],
                sent_clock=sent[1],
                progress=progress_text(status) if status else None,
                mark=progress_mark(status) if status else None,
                settled=after,
            ),
        )
        return True

    def no_resend_before(sent: float) -> str:
        """What a reply about an unconfirmed stop says to do next (QA round 1 on #660): no
        polling, and when another stop becomes the advice."""
        return (
            f"Don't send another stop before {format_timestamp(sent + STOP_CONFIRM_LIMIT)}: if "
            "it still shows as running after that, the stop can be sent again. Check when the "
            "user asks, or before doing anything that depends on the result."
        )

    def partway_line() -> str:
        """After a stop DSM hadn't confirmed (#657), a task that has ended may have stopped
        partway rather than run to the end: the line before its result, or ""."""
        if record is None or record.stop is None:
            return ""
        return (
            f"A stop was sent at {format_timestamp(record.stop.sent)}, and the task has ended "
            "since, so it may have stopped partway: check what's left.\n"
        )

    def ended_first() -> str:
        """The line before a finished task's result in a stop's reply."""
        return partway_line() or f"{_NOT_STOPPED}\n"

    async def send_stop(
        *, before: dict[str, Any] | None, after_5xx: bool = False
    ) -> int | str | None:
        """Send the stop. DSM's code when it says it has no such task (401, 599), the reply
        when DSM didn't answer within ``STOP_WAIT`` (the status decides it, #630), or None.
        ``before``: the running task's status read just before, when there was one.
        ``after_5xx``: the status read before it got a busy proxy's 5xx, so an HTTP error, a
        page, a timeout or a lost connection on the stop too (502 and 504 included) most likely
        came from the same proxy: it isn't read as a slow stop or noted (pre-QA r3, r4 on #643;
        QA r1 and pre-QA r5 on #847), so no later reply holds off another stop."""
        sent = (time.time(), records.now())  # the note's time is when the stop went (#657)
        try:
            with trace_calls() as trace:
                try:
                    await client.request(
                        parsed.api,
                        "stop",
                        version=version,
                        params={"taskid": taskid},
                        read_timeout=wait_left(),
                    )
                except (httpx.TransportError, SynologyError) as e:
                    # Credentials DSM refused give their own error (AuthenticationError), and a
                    # login's 599 isn't the task's (QA r2 on #847).
                    if trace.relogin and not isinstance(e, AuthenticationError):
                        # DSM refused the stop with a session error and logging in again
                        # failed: the stop wasn't carried out, and a login timeout isn't a slow
                        # stop (QA r1 on #847). Nothing to note.
                        _relogin_failed(parsed, e, request="stop")
                    raise
        except httpx.ReadTimeout as e:
            if after_5xx:
                logger.debug("Stop of %s not noted: the status read before it got a 5xx", parsed)
                # A proxy that answered the read with a 5xx holding the stop past STOP_WAIT: the
                # same proxy, not a slow DSM, so not noted (QA r1 on #847).
                _unanswered(
                    parsed,
                    e,
                    operation="Stop task",
                    request="stop",
                    note=STOP_MAY_HAVE_WORKED,
                )
            return await unanswered_stop(before, sent)
        except DsmHttpError as e:
            if e.status in (502, 504) and not after_5xx:
                # A proxy giving up on the stop before DSM answered: the same slow stop (#630).
                # After a status read the proxy answered with a 5xx, it's the same proxy, not
                # a slow DSM (pre-QA r4 on #643).
                return await unanswered_stop(before, sent)
            if not after_5xx:
                note_unconfirmed(sent, before)
            else:
                logger.debug("Stop of %s not noted: the status read before it got a 5xx", parsed)
            _unreadable(parsed, e, operation="Stop task", note=STOP_MAY_HAVE_WORKED)
        except (DsmReplyError, RequestTooLongError) as e:
            # A 414 is rejected before anything acts on it: nothing was stopped.
            reached = not isinstance(e, RequestTooLongError)
            if reached and not after_5xx:
                note_unconfirmed(sent, before)
            elif reached:
                logger.debug("Stop of %s not noted: the status read before it got a 5xx", parsed)
            _unreadable(
                parsed,
                e,
                operation="Stop task",
                note=STOP_MAY_HAVE_WORKED if reached else " Nothing was stopped.",
            )
        except SynologyError as e:
            # A login DSM refused after the stop's session error (an AuthenticationError,
            # code 401 too) isn't DSM refusing the stop (pre-QA r5 on #847), as in
            # listing.py and transfer.py: it's the login's own error, and nothing was stopped.
            # Any other error from a re-login was handled above.
            if e.code in (401, 599) and not isinstance(e, AuthenticationError):
                return e.code
            synology_error_response("Stop task", e)
        except httpx.TransportError as e:
            # A connection that couldn't be opened never carried the stop (as in Photos'
            # photo_task): nothing to note, and nothing was stopped.
            lost = _not_reached(e)
            if not lost and not after_5xx:
                note_unconfirmed(sent, before)
            elif not lost:
                logger.debug("Stop of %s not noted: the status read before it got a 5xx", parsed)
            _unanswered(
                parsed,
                e,
                operation="Stop task",
                request="stop",
                note=" Nothing was stopped." if lost else STOP_MAY_HAVE_WORKED,
            )
        else:
            # Sent while DSM said it had no such task: its "success" says nothing (CopyMove
            # answers that for any task ID), so this stop is the one a later status call should
            # quote, not an older note's (QA round 1 on #660). Only for a task with a record: a
            # success for a made-up handle would otherwise add records, pushing real ones out of
            # the bounded store (pre-QA r6 on #660).
            if before is None and record is not None:
                note_unconfirmed(sent, None)
        return None

    async def unanswered_stop(before: dict[str, Any] | None, sent: tuple[float, float]) -> str:
        """DSM didn't answer the stop in time; the stop usually took effect at once (#630), so the
        task's status says what happened. ``before``: a read just before the stop showed it
        running, so its being gone now is the stop working; otherwise it was gone before.

        As in ``status_or_none``, one 599 isn't a verdict (#521): it's read again, a few times
        within ``_LOST_TASK_BOUND``. Each read waits at most ``STOP_WAIT``, so the whole stop
        stays under an MCP client's 60 s limit."""
        now: dict[str, Any] | None = None
        unknown = ""  # why the status couldn't be read, when it couldn't
        cut_short = False  # DSM said no such task, with no time left to read again (#643)
        started = time.monotonic()
        for read in range(_LOST_TASK_READS):
            if time_left() < 1:
                unknown = "there was no time left to check its status"
                break
            try:
                data = await client.request(
                    parsed.api,
                    "status",
                    version=version,
                    params={"taskid": taskid},
                    read_timeout=wait_left(),
                )
                if not isinstance(data, dict):
                    raise DsmReplyError(f"{parsed.api} status: the reply's data isn't an object.")
                now = data
                break
            except (DsmHttpError, DsmReplyError, RequestTooLongError) as e:
                logger.debug("Status after an unanswered stop of %s: %s", parsed, e)
                unknown = "DSM's answer to a status check couldn't be read"
                break
            except SynologyError as e:
                if e.code != 599:
                    logger.debug("Status after an unanswered stop of %s: %s", parsed, e)
                    unknown = f"a status check got DSM error {e.code}"
                    break
                if read + 1 >= _LOST_TASK_READS or time.monotonic() - started >= _LOST_TASK_BOUND:
                    break
                if time_left() < _LOST_TASK_WAIT + 1:
                    # No time to read again, so this 599 isn't a verdict (#521, #643).
                    cut_short = True
                    break
                await asyncio.sleep(_LOST_TASK_WAIT)
            except httpx.TransportError as e:
                logger.debug("Status after an unanswered stop of %s: %s", parsed, e)
                unknown = "DSM didn't answer a status check either"
                break
        if now is None and cut_short and before is not None:
            note_unconfirmed(sent, before)
            return (
                f"A stop was sent for the {parsed.kind} of {what}, but DSM was slow to answer it; "
                "a status check then got DSM's answer that it has no such task, which can pass, "
                "and there was no time to check again, so whether it stopped isn't known. "
                f"{no_resend_before(sent[0])}{earlier_skip()}"
            )
        if now is None and not unknown:
            # DSM keeps saying it has no such task.
            if before is None:
                # This stop is the latest one sent, as in send_stop (pre-QA r6 on #660).
                if record is not None:
                    note_unconfirmed(sent, None)
                return gone(stop_sent=True) + earlier_skip()
            records.clear_stop(parsed, "the task was gone right after a slow stop")
            return (
                f"Stopped {parsed.kind} of {what}; it may be partly done. DSM was slow to answer "
                f"the stop, but the task is gone. {_LIST_HINT}{earlier_skip()}"
            )
        if now is None:
            noted = note_unconfirmed(sent, before)
            return (
                f"A stop was sent for the {parsed.kind} of {what}, but DSM was slow to answer it "
                f"and {unknown}, so whether it stopped isn't known. "
                f"{no_resend_before(sent[0]) if noted else _CHECK_BEFORE_ANOTHER}"
                f"{earlier_skip()}"
            )
        if now.get("finished"):
            records.set_final(parsed, now)
            final = await final_in_time(now)
            return (
                "A stop was sent and DSM was slow to answer it; the task ended meanwhile, so it "
                f"may have stopped partway: check what's left.\n{final}"
            )
        note_unconfirmed(sent, now, after=True)
        return (
            f"A stop was sent for the {parsed.kind} of {what}, but DSM hasn't confirmed it "
            f"yet: the task still shows as running ({progress_text(now)}). DSM can be slow to "
            f"confirm a stop that already took effect. {no_resend_before(sent[0])}"
            f"{earlier_skip()}"
        )

    async def after_refusal(refused: int) -> str:
        """DSM says it has no such task, which can pass too, so a read says what's known."""
        now = await status_or_none(" The stop wasn't accepted.")
        if now is None:
            # DSM refused this stop, so an older note's time would be quoted as the latest stop
            # (QA round 1 on #660); the reply already says DSM can't confirm one.
            records.clear_stop(parsed, f"DSM refused a stop (error {refused}) of a lost task")
            return gone(stop_sent=True) + earlier_skip()
        if now.get("finished"):
            records.set_final(parsed, now)
            final = await final_in_time(now)
            return ended_first() + final
        # DSM just refused a stop of a running task: an earlier note's "don't send another"
        # would contradict this reply (pre-QA r4 on #660).
        records.clear_stop(parsed, f"DSM refused a stop (error {refused})")
        return (
            f"DSM didn't accept the stop (error {refused}), and the task is still running "
            f"({progress_text(now)}). Try the stop again; if DSM keeps refusing it, stop it in "
            f"DSM's File Station.{earlier_skip()}"
        )

    async def stop_unread(failed: str, *, http_5xx: bool) -> str:
        """#643: a status read before the stop failed (``failed``); a stop is sent anyway, and
        the reply says whether it stopped isn't known."""
        if record is not None and record.final_status is not None:
            final = await final_in_time(record.final_status)
            return ended_first() + final
        logger.warning("Status read before stopping %s %s; sending the stop anyway", parsed, failed)
        refused = await send_stop(before=None, after_5xx=http_5xx)
        if isinstance(refused, str):
            return refused
        if refused is not None:
            return await after_refusal(refused)
        unknown = (
            f"A stop was sent for the {parsed.kind} of {what}, but the status check before it "
            f"{failed}, so whether it stopped (or had already ended) isn't known."
        )
        # The record as it is now: the one read at the start may have expired meanwhile, and
        # the note put on a new one (QA r1 on #847).
        noted = records.get(parsed)
        if noted is None or noted.stop is None:
            # No record to note the stop on (a made-up handle mustn't add one, pre-QA r6 on #660),
            # so a later status call can't hold off another stop: this reply doesn't either.
            return f"{unknown} {_CHECK_BEFORE_ANOTHER}{earlier_skip()}"
        # The note's time, so this reply and later status calls name the same moment.
        return f"{unknown} {no_resend_before(noted.stop.sent)}{earlier_skip()}"

    try:
        # A stop whose read a proxy refuses (4xx) sends nothing: the stop would be refused too.
        status = await status_or_none(" Nothing was stopped.", unread_sends=action == "stop")
    except _StatusUnreadError as unread:
        return await stop_unread(unread.failed, http_5xx=unread.http_5xx)

    if action == "stop":
        # Read the status first: CopyMove stop answers success for any taskid, finished,
        # forgotten or another user's (vdsm 7.1 and 7.2.2), so stop alone can't tell.
        if status is None:
            if record is not None and record.final_status is not None:
                final = await final_in_time(record.final_status)
                return ended_first() + final
            # The reads may be wrong, and a task ID is unique: a stop that's lost costs nothing
            # (another user's task isn't touched, on vdsm), and one that's not sent leaves a delete
            # running (QA round 2 on #590).
            refused = await send_stop(before=None)
            if isinstance(refused, str):
                return refused
            if refused is None:
                return gone(stop_sent=True) + earlier_skip()
            return await after_refusal(refused)
        logger.debug("%s status before stop (%s): %s", parsed.api, parsed, status)
        if status.get("finished"):
            records.set_final(parsed, status)
            final = await final_in_time(status)
            return ended_first() + final
        refused = await send_stop(before=status)
        if isinstance(refused, str):
            return refused
        if refused is not None:
            return await after_refusal(refused)
        records.clear_stop(parsed, "DSM confirmed a stop")
        stopped = f"Stopped {parsed.kind} of {what}; it may be partly done. {_LIST_HINT}"
        return stopped + earlier_skip()

    # A task that ends after a stop DSM hadn't confirmed may have stopped partway (#657).
    partway = partway_line()
    if status is None:
        if record is not None and record.final_status is not None:
            return partway + await final_in_time(record.final_status)
        # A stop DSM hasn't confirmed: the reply says one was sent (QA round 1 on #660).
        return gone(stop_sent=record is not None and record.stop is not None) + earlier_skip()
    logger.debug("%s status (%s): %s", parsed.api, parsed, status)

    if status.get("finished"):
        records.set_final(parsed, status)
        return partway + await final_in_time(status)

    dest = record.dest if record is not None else None
    where = _describe(parsed.kind, paths, dest).partition(" ")[2] if paths else ""
    doing = f"{_GERUND[parsed.kind]} on the NAS" + (f": {where}" if where else "")
    progress = progress_text(status)
    started = taskid_started(parsed.taskid)
    if started is not None:
        progress += f"; running for {_elapsed_text(time.time() - started)}"
    slow = (
        "Progress counts finished items, and one large file can take many minutes on a "
        "busy NAS, so a count that hasn't moved doesn't mean it's stuck."
        if parsed.kind == "delete"
        else "A busy NAS can go minutes without visible progress; that doesn't mean it's stuck."
    )
    if record is not None and record.stop is not None:
        # A stop DSM hasn't confirmed (#657): DSM 7.1 can take a minute to answer one that took
        # effect at once (#630), so another stop would change nothing, unless the progress has
        # moved since or it's been running far longer than that.
        sent = f"A stop was sent at {format_timestamp(record.stop.sent)}"
        then_progress = record.stop.progress
        stop_sent_at = record.stop.sent
        # Before the verdict, which can make this read an unsettled note's baseline.
        compared = records.compared(record, status)
        counts_now = progress_mark(status)
        verdict = records.stop_verdict(record, status)
        logger.debug("Stop note of %s: %s", parsed, verdict)
        # What the counts were compared with, when it isn't the progress shown as "then" (named
        # only when its text differs: two equal points would read as a puzzle).
        baseline = record.stop.baseline if record.stop is not None else None
        if baseline == then_progress:
            baseline = None
        since = f" since the first check after the stop ({baseline})" if baseline else " since"
        if verdict != "pending":
            later = _elapsed_text(records.stop_age(record))
            if verdict == "moved":
                # A note from a stop with no read before it has no progress to show.
                if baseline:
                    why = f"the progress has moved{since}"
                else:
                    why = "the progress has moved since" + (
                        f" (then: {then_progress})" if then_progress else ""
                    )
            elif compared:
                # Frozen counts past the limit: the 300 s is a chosen bound, not a measured
                # one, so this says what's known rather than that the stop failed.
                moved_since = since if baseline else ""
                why = (
                    f"the progress hasn't moved{moved_since}, yet DSM still shows it running "
                    f"{later} later"
                )
            else:
                why = f"it's still running {later} later"
            return (
                f"Still {doing} ({progress}). Handle: `{parsed}`\n"
                f"{sent}, but {why}, so it doesn't look like it took effect. If the user "
                'still wants it canceled, call file_task with action="stop" again (it may '
                f"then be partly done).{earlier_skip()}"
            )
        then_text = f" (progress then: {then_progress})" if then_progress is not None else ""
        # The server compared the counts (pending means unchanged), so it says so; with no
        # counts to compare, it can't. Unchanged counts suggest the stop took effect only for a
        # copy or move that has written something: a delete counts finished items, and a
        # CopyMove can read 0 bytes while it writes (DSM 7.1.1; QA round 1 on #660).
        hint = ""
        if compared:
            hint = f" The progress hasn't moved{since}."
            wrote = any(isinstance(v, int | float) and v > 0 for v in counts_now or ())
            if parsed.kind != "delete" and wrote:
                hint = f" The progress hasn't moved{since}, so it most likely has."
        return (
            f"Still shows as {doing} ({progress}). Handle: `{parsed}`\n"
            f"{sent}{then_text} and DSM hasn't confirmed it yet. DSM can be slow to confirm a "
            f"stop that already took effect.{hint} {no_resend_before(stop_sent_at)}"
            f"{earlier_skip()}"
        )
    return (
        f"Still {doing} ({progress}). Handle: `{parsed}`\n"
        f"{slow} It keeps running without anything more from you; stopping and starting it "
        "again doesn't make it faster. "
        "Check again later, or, if the user wants it canceled, call file_task with "
        f'action="stop" (it may then be partly done).{earlier_skip()}'
    )
