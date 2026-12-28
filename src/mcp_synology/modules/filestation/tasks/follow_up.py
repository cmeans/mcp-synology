"""The reply for one task: its status or result. stopping.py stops it."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import TYPE_CHECKING, Any, NoReturn

import httpx

from mcp_synology.core.deadline import (
    CALL_DEADLINE,
    CUT_GRACE,
    CallDeadline,
    during_relogin,
)
from mcp_synology.core.dsm_values import dsm_str
from mcp_synology.core.errors import (
    DsmHttpError,
    DsmReplyError,
    ErrorCode,
    RequestTooLongError,
    SynologyError,
)
from mcp_synology.core.formatting import (
    error_response,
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
from mcp_synology.modules.filestation.tasks.polling import (
    _LOST_TASK_BOUND,
    _LOST_TASK_READS,
)
from mcp_synology.modules.filestation.tasks.progress import (
    _elapsed_text,
    progress_mark,
    progress_text,
    taskid_started,
)
from mcp_synology.modules.filestation.tasks.records import (
    STOP_CONFIRM_LIMIT,
    Handle,
    StopNote,
    TaskRecord,
    TaskRecords,
)
from mcp_synology.modules.filestation.tasks.replies import (
    _GERUND,
    _LIST_HINT,
    _PAST,
    _RUNNING_HINT,
    _describe,
    _where_to_look,
    skipped_line,
    where_it_went,
)
from mcp_synology.modules.filestation.tasks.results import _final_text, _generic_final

if TYPE_CHECKING:
    from mcp_synology.core.client import DsmClient

logger = logging.getLogger(__name__)

# The whole of file_task's stop (status reads before and after the stop, and the stop itself)
# ends by this many seconds from its start, under claude.ai's 60 s limit with time to spare (#630).
STOP_DEADLINE = CALL_DEADLINE
# Between two status reads after a 599 (polling.py's _LOST_TASK_READS).
_LOST_TASK_WAIT = 0.5


# A status or stop request that never reached DSM (QA r2 on #847): a connection that couldn't
# be opened, a proxy that refused it (ProxyError), no connection free in the pool, or one httpx
# refused to send. The set Storage (`storage/helpers.py` NOT_SENT) and Surveillance Station
# use; File Station's never_sent is narrower, which #442 tracks for its other callers.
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


class NotAnObjectError(DsmReplyError):
    """DSM itself answered a status read, with data that can't be read."""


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
    status or something that isn't a DSM reply (a proxy's 502 or login page, #282). A 414 is
    a proxy's limit too: a status or stop URL is short (#325, #929)."""
    follow_up = (
        "Call file_task with this handle to see whether the task is still running, or list "
        "the path to see what's left."
    )
    hint = SHORT_REQUEST_414 if isinstance(exc, RequestTooLongError) else exc.suggestion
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


class TaskFollowUp:
    """One `file_task` call about one task: its status or result. `stopping.TaskStop` stops it."""

    operation = "Check task"
    # What an error says about the task, after the request that failed.
    failed_read_note = ""

    def __init__(
        self,
        client: DsmClient,
        records: TaskRecords,
        handle: Handle,
        record: TaskRecord | None,
        what: str,
    ) -> None:
        """``what`` names the task's paths, as replies do."""
        self.client = client
        self.records = records
        self.handle = handle
        self.record = record
        self.paths = record.paths if record is not None else []
        self.what = what
        # The call ends by STOP_DEADLINE from here, however slow DSM is (#630).
        self.call = CallDeadline(STOP_DEADLINE)
        # The last status read answered 599 with no time left to read it again.
        self.cut_short = False
        self.version = client.apis.negotiate_version(handle.api, max_version=2)

    async def reply(self) -> str:
        try:
            status = await self.read_status()
        except (httpx.TransportError, SynologyError) as e:
            self.read_failed(e)
        # A task that ends after a stop, confirmed (#950) or not (#657), may have stopped partway.
        partway = self.partway_line()
        if status is None:
            if self.remembered is not None:
                return partway + await self.final_in_time(self.remembered)
            # A stop DSM hasn't confirmed: the reply says one was sent (QA round 1 on #660).
            return self.gone(stop_sent=self.noted_stop is not None)
        logger.debug("%s status (%s): %s", self.handle.api, self.handle, status)
        if status.get("finished"):
            self.records.set_final(self.handle, status)
            return partway + await self.final_in_time(status)
        return f"{self.running(status)}{self.earlier_skip()}"

    @property
    def remembered(self) -> dict[str, Any] | None:
        """The task's final status, when an earlier read gave it."""
        return self.record.final_status if self.record is not None else None

    @property
    def noted_stop(self) -> StopNote | None:
        """A stop sent that DSM hasn't confirmed (#657)."""
        return self.record.stop if self.record is not None else None

    # Requests

    def request_wait(self) -> float | None:
        """A request's read timeout: None for the client's own, cut off at the deadline."""
        return None

    async def ask(self, method: str, *, login_error: bool = False) -> Any:
        """One request about the task, cut off by the clock, so connecting, a resend and a
        re-login inside it count too (#850): ``CUT_GRACE`` after ``request_wait()``, or at the
        call's deadline. A re-login that fails is raised as the login's own error; with
        ``login_error`` as ``cut`` marks it (``during_relogin``)."""
        wait = self.request_wait()
        request = self.client.request(
            self.handle.api,
            method,
            version=self.version,
            params={"taskid": dsm_str(self.handle.taskid)},
            read_timeout=wait,
        )
        try:
            return await self.call.cut(request, None if wait is None else wait + CUT_GRACE)
        except httpx.TransportError as e:
            if during_relogin(e) and e.__cause__ is not None and not login_error:
                # Its own cause kept: a certificate failure is found there (#886).
                raise e.__cause__ from e.__cause__.__cause__
            raise

    async def read_status(
        self, *, login_error: bool = False, reads: int | None = None
    ) -> dict[str, Any] | None:
        """The task's status, or None when DSM keeps saying it doesn't have it (599). One 599 isn't
        a verdict (#521): a stop dropped on it would leave a running delete going. Once a final
        result is remembered it is: DSM forgets a task after one read, and the result can't change.
        ``reads`` sets how many 599s in a row are a verdict. Data that isn't an object raises
        ``NotAnObjectError``; any other failure is raised as it came."""
        self.cut_short = False
        if reads is None:
            reads = 1 if self.remembered is not None else _LOST_TASK_READS
        started = time.monotonic()
        while True:
            try:
                data = await self.ask("status", login_error=login_error)
            except SynologyError as e:
                if e.code != 599:
                    raise
            else:
                if not isinstance(data, dict):
                    # Not "no such task", which sends a stop: it's a reply that can't be read.
                    raise NotAnObjectError(
                        f"{self.handle.api} status: the reply's data isn't an object."
                    )
                return data
            reads -= 1
            if reads == 0 or time.monotonic() - started >= _LOST_TASK_BOUND:
                return None
            if not self.time_for(_LOST_TASK_WAIT + 1):
                self.cut_short = True
                return None
            await asyncio.sleep(_LOST_TASK_WAIT)

    def time_for(self, seconds: float) -> bool:
        """Whether there's time left for another read after a 599. A status call doesn't ask:
        ``_LOST_TASK_BOUND`` limits the reads, and each is cut off at the deadline. ``TaskStop``
        does, since it has more to do."""
        return True

    def read_failed(self, exc: httpx.TransportError | SynologyError) -> NoReturn:
        """The error for a status read that failed."""
        self.failed(exc, request="status", note=self.failed_read_note)

    def failed(
        self, exc: httpx.TransportError | SynologyError, *, request: str, note: str
    ) -> NoReturn:
        """The error for a ``request`` (status or stop) that failed, ``note`` saying what that
        means for the task."""
        if isinstance(exc, httpx.TransportError):
            _unanswered(self.handle, exc, operation=self.operation, request=request, note=note)
        if isinstance(exc, (DsmHttpError, DsmReplyError, RequestTooLongError)):
            _unreadable(self.handle, exc, operation=self.operation, note=note)
        synology_error_response(self.operation, exc)

    # Replies

    async def final_in_time(self, status: dict[str, Any]) -> str:
        """``_final_text`` within what's left of the call's deadline (QA round 1 on #632; a
        status check too, #638): its summary can read the destination or the recycle bin, at
        the client's default timeout. Out of time, the reply is what the status says, and a
        later file_task gives the rest from the record."""
        if self.record is None or len(self.paths) != 1:
            # No request without one.
            return await _final_text(self.client, self.handle, status, self.record)
        # Always tried: a summary that needs no request is whole even with no time left (pre-QA
        # r3 on #632).
        whole = _final_text(self.client, self.handle, status, self.record)
        try:
            return await self.call.within(whole)
        except TimeoutError:
            logger.debug("Final result of %s not read within the call's deadline", self.handle)
        return (
            f"{_generic_final(self.handle, status)}\n(DSM was too slow to check the details, such "
            "as what's at the destination or in the recycle bin: file_task with this handle shows "
            f"them.){self.earlier_skip()}"
        )

    def gone(self, *, stop_sent: bool) -> str:
        """DSM doesn't have the task."""
        # A stop request must hear that this call can't say it worked ("or been stopped"
        # alone reads as "your stop worked").
        sent = " A stop was sent, but DSM can't confirm it." if stop_sent else ""
        if self.paths:
            # Ours, but DSM says it doesn't have it: a finished Delete is forgotten unless a status
            # read caught it finishing, and a 599 can pass (#521), so it may still be running.
            hint = _LIST_HINT
            if self.record is not None and self.record.dest and self.handle.kind != "delete":
                hint = _where_to_look(_GERUND[self.handle.kind], self.record.dest, self.paths)
            lost = then(
                f"DSM has no task for the {self.handle.kind} of {self.what}: it may have finished, "
                f"failed, been stopped or still be running.{sent} {_RUNNING_HINT}",
                hint,
            )
            return f"{lost}{self.earlier_skip()}"
        return (
            "DSM has no task with this handle: it may have finished, failed, been stopped or still "
            f"be running, or have been started by a different DSM user.{sent} {_RUNNING_HINT} "
            f"{_LIST_HINT}{self.earlier_skip()}"
        )

    def earlier_skip(self) -> str:
        """What the call that started the task did before it, on lines of its own, or ""."""
        record = self.record
        if record is None or not (record.done_earlier or record.skipped_earlier):
            return ""
        lines = []
        if record.done_earlier:
            lines.append(
                path_list(
                    f"Already {_PAST[_GERUND[self.handle.kind]]} before this task",
                    [where_it_went(p, record.dest_of, record.dest) for p in record.done_earlier],
                )
            )
        if record.skipped_earlier:
            lines.append(
                skipped_line(
                    self.handle.kind != "copy",
                    record.skipped_earlier,
                    record.landed_earlier,
                    dest_of=record.dest_of,
                    dest=record.dest,
                )
            )
        return "\n" + "\n".join(lines)

    def partway_line(self) -> str:
        """After a stop, confirmed (#950) or not (#657), a task that has ended may have stopped
        partway rather than run to the end: the line before its result, or ""."""
        if self.noted_stop is None:
            if self.record is None or self.record.stop_confirmed is None:
                return ""
            return "An earlier stop may have ended it partway: check what's left.\n"
        return (
            f"A stop was sent at {format_timestamp(self.noted_stop.sent)}, and the task has ended "
            "since, so it may have stopped partway: check what's left.\n"
        )

    def no_resend_before(self, sent: float) -> str:
        """What a reply about an unconfirmed stop says to do next (QA round 1 on #660): no
        polling, and when another stop becomes the advice."""
        return (
            f"Don't send another stop before {format_timestamp(sent + STOP_CONFIRM_LIMIT)}: if "
            "it still shows as running after that, the stop can be sent again. Check when the "
            "user asks, or before doing anything that depends on the result."
        )

    def running(self, status: dict[str, Any]) -> str:
        """The task is still running: its progress, and what to do next."""
        dest = self.record.dest if self.record is not None else None
        # What it works on, without the operation _describe starts with.
        where = _describe(self.handle.kind, self.paths, dest).partition(" ")[2]
        doing = f"{_GERUND[self.handle.kind]} on the NAS"
        if self.paths and where:
            doing += f": {where}"
        progress = progress_text(status)
        started = taskid_started(self.handle.taskid)
        if started is not None:
            progress += f"; running for {_elapsed_text(time.time() - started)}"
        now = f"{doing} ({progress}). Handle: `{self.handle}`"
        if self.record is not None and self.record.stop is not None:
            return self.running_after_a_stop(now, self.record, self.record.stop, status)
        slow = (
            "Progress counts finished items, and one large file can take many minutes on a "
            "busy NAS, so a count that hasn't moved doesn't mean it's stuck."
            if self.handle.kind == "delete"
            else "A busy NAS can go minutes without visible progress; that doesn't mean it's stuck."
        )
        return (
            f"Still {now}\n"
            f"{slow} It keeps running without anything more from you; stopping and starting it "
            "again doesn't make it faster. "
            "Check again later, or, if the user wants it canceled, call file_task with "
            'action="stop" (it may then be partly done).'
        )

    def running_after_a_stop(
        self, now: str, record: TaskRecord, stop: StopNote, status: dict[str, Any]
    ) -> str:
        """Still running, after a stop DSM hasn't confirmed (#657): DSM 7.1 can take a minute to
        answer one that took effect at once (#630), so another stop would change nothing, unless
        the progress has moved since or it's been running far longer than that."""
        # Before the verdict, which can make this read an unsettled note's baseline.
        compared = self.records.compared(record, status)
        verdict = self.records.stop_verdict(record, status)
        logger.debug("Stop note of %s: %s", self.handle, verdict)
        # What the counts were compared with, when it isn't the progress shown as "then" (named
        # only when its text differs: two equal points would read as a puzzle).
        baseline = record.stop.baseline if record.stop is not None else None
        if baseline == stop.progress:
            baseline = None
        since = f" since the first check after the stop ({baseline})" if baseline else " since"
        sent = f"A stop was sent at {format_timestamp(stop.sent)}"
        if verdict == "pending":
            then_text = f" (progress then: {stop.progress})" if stop.progress is not None else ""
            # The server compared the counts (pending means unchanged), so it says so; with no
            # counts to compare, it can't.
            hint = ""
            if compared:
                worked = ", so it most likely has" if self.wrote_something(status) else ""
                hint = f" The progress hasn't moved{since}{worked}."
            return (
                f"Still shows as {now}\n"
                f"{sent}{then_text} and DSM hasn't confirmed it yet. DSM can be slow to confirm a "
                f"stop that already took effect.{hint} {self.no_resend_before(stop.sent)}"
            )
        later = _elapsed_text(self.records.stop_age(record))
        if verdict == "moved":
            # A note from a stop with no read before it has no progress to show.
            then_text = f" (then: {stop.progress})" if stop.progress and not baseline else ""
            why = f"the progress has moved{since}{then_text}"
        elif compared:
            # Frozen counts past the limit: the 300 s is a chosen bound, not a measured
            # one, so this says what's known rather than that the stop failed.
            why = (
                f"the progress hasn't moved{since if baseline else ''}, yet DSM still shows it "
                f"running {later} later"
            )
        else:
            why = f"it's still running {later} later"
        return (
            f"Still {now}\n"
            f"{sent}, but {why}, so it doesn't look like it took effect. If the user "
            'still wants it canceled, call file_task with action="stop" again (it may '
            "then be partly done)."
        )

    def wrote_something(self, status: dict[str, Any]) -> bool:
        """Whether unchanged counts suggest a stop took effect: only for a copy, move or restore
        that has written something. A delete counts finished items, and a CopyMove can read 0 bytes
        while it writes (DSM 7.1.1; QA round 1 on #660)."""
        counts = progress_mark(status) or ()
        return self.handle.kind != "delete" and any(
            isinstance(v, int | float) and v > 0 for v in counts
        )
