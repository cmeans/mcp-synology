"""Stopping a task, and saying what's known about whether it stopped."""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING, Any, NoReturn

import httpx

from mcp_synology.core.deadline import MIN_READ, during_relogin
from mcp_synology.core.errors import (
    AuthenticationError,
    DsmHttpError,
    DsmReplyError,
    RequestTooLongError,
    SynologyError,
)
from mcp_synology.core.formatting import error_response
from mcp_synology.core.relogin import relogin_failure
from mcp_synology.core.transport_errors import STOP_MAY_HAVE_WORKED, describe_transport_error
from mcp_synology.modules.filestation.tasks.follow_up import (
    NotAnObjectError,
    TaskFollowUp,
    _not_reached,
)
from mcp_synology.modules.filestation.tasks.polling import (
    _LOST_TASK_READS,
    STOP_WAIT,
)
from mcp_synology.modules.filestation.tasks.progress import progress_mark, progress_text
from mcp_synology.modules.filestation.tasks.records import StopNote
from mcp_synology.modules.filestation.tasks.replies import _LIST_HINT

if TYPE_CHECKING:
    from mcp_synology.core.client import DsmClient
    from mcp_synology.modules.filestation.tasks.records import Handle, TaskRecord, TaskRecords

logger = logging.getLogger(__name__)

_NOT_STOPPED = "That task had already finished, so nothing was stopped."

# The statuses a proxy gives when DSM behind it is busy or down (#643): a status read answered
# with one sends the stop anyway. Any other HTTP error (a 4xx, a 414, a 511 captive portal,
# a 501 or 505) or a page that isn't DSM's would answer the stop the same way.
_BUSY_STATUSES = (500, 502, 503, 504)
# A stop after an unread status is sent only with this much of STOP_DEADLINE left: request_wait()'s
# 1 s floor would otherwise send it past the deadline (QA r1 on #847).
_STOP_FLOOR = 2.0

# After a stop whose effect isn't known, for a handle with no record to note it on: nothing
# holds off another stop, so the reply doesn't promise a hold (pre-QA r1 on #643).
_CHECK_BEFORE_ANOTHER = (
    "Call file_task with this handle to see whether it's still running before sending another stop."
)


def _relogin_failed(handle: Handle, exc: httpx.TransportError, *, request: str) -> NoReturn:
    """Raise the error for a stop whose ``request`` (status or stop) met an expired session and
    whose re-login then failed (QA r1 on #847): DSM refused the request before acting on it, so
    nothing was stopped, and a stop sent now would meet the same expired session and log in
    again, past an MCP client's 60 s."""
    failure = relogin_failure(exc)
    then = (
        "Try the stop again shortly: DSM may be busy."
        if failure.busy
        else "Try the stop again once that's fixed."
    )
    error_response(
        failure.code,
        f"Stop task failed: the session had expired when the {request} request for `{handle}` "
        f"was sent, and logging in again failed ({failure.why}). Nothing was stopped.",
        retryable=failure.retryable,
        param="handle",
        value=str(handle),
        # The login error's own advice first, as _unreadable does (pre-QA r6 on #847): a 402's
        # application privilege, a 407's Auto Block.
        suggestion=" ".join(
            part
            for part in (
                failure.hint,
                then,
                "Call file_task with this handle to see whether the task is still running.",
            )
            if part
        ),
    )


class TaskStop(TaskFollowUp):
    """One `file_task` stop: the task's status, the stop, and, when DSM doesn't confirm it, the
    status again. The whole of it ends by STOP_DEADLINE (#630)."""

    operation = "Stop task"
    # A status read a proxy refuses (4xx) before the stop: the stop would be refused too, so
    # it isn't sent.
    failed_read_note = " Nothing was stopped."

    def __init__(
        self,
        client: DsmClient,
        records: TaskRecords,
        handle: Handle,
        record: TaskRecord | None,
        what: str,
    ) -> None:
        super().__init__(client, records, handle, record, what)
        # The running task's status read just before the stop, when there was one.
        self.before: dict[str, Any] | None = None
        # That read got a busy proxy's 5xx, so an HTTP error, a page, a timeout or a lost
        # connection on the stop too (502 and 504 included) most likely came from the same proxy:
        # it isn't read as a slow stop or noted (pre-QA r3, r4 on #643; QA r1 and pre-QA r5 on
        # #847), so no later reply holds off another stop.
        self.after_5xx = False
        # When the stop went: Unix time, and the store's clock (#657).
        self.sent = (0.0, 0.0)

    async def reply(self) -> str:
        # Read the status first: CopyMove stop answers success for any taskid, finished,
        # forgotten or another user's (vdsm 7.1 and 7.2.2), so stop alone can't tell.
        try:
            status = await self.read_status(login_error=True)
        except (httpx.TransportError, SynologyError) as e:
            if isinstance(e, httpx.TransportError) and during_relogin(e):
                # The session expired and logging in again failed (credentials DSM refused
                # give their own error): a stop would meet the same session and log in
                # again (QA r1 on #847).
                _relogin_failed(self.handle, e, request="status")
            failed = self.stops_anyway(e)
            if failed is None:
                self.read_failed(e)
            # A busy proxy: see __init__.
            self.after_5xx = isinstance(e, DsmHttpError)
            return await self.stop_unread(failed)
        if status is None:
            if self.remembered is not None:
                return await self.already_ended(self.remembered)
            # The reads may be wrong, and a task ID is unique: a stop that's lost costs nothing
            # (another user's task isn't touched, on vdsm), and one that's not sent leaves a delete
            # running (QA round 2 on #590).
            return await self.send() or self.gone(stop_sent=True)
        logger.debug("%s status before stop (%s): %s", self.handle.api, self.handle, status)
        if status.get("finished"):
            return await self.finished(status)
        self.before = status
        if (reply := await self.send()) is not None:
            return reply
        self.records.clear_stop(self.handle, "DSM confirmed a stop", confirmed=True)
        return (
            f"Stopped {self.handle.kind} of {self.what}; it may be partly done. "
            f"{_LIST_HINT}{self.earlier_skip()}"
        )

    # Requests

    def request_wait(self) -> float:
        """STOP_WAIT, or less as the deadline nears. The stop always has STOP_WAIT and CUT_GRACE
        left, so one that can't connect usually ends at its connect timeout, as unsent (not after
        a slow TCP connect and TLS handshake: #850)."""
        return max(MIN_READ, min(STOP_WAIT, self.call.left()))

    def time_for(self, seconds: float) -> bool:
        return self.call.left() >= seconds

    def stops_anyway(self, exc: httpx.TransportError | SynologyError) -> str | None:
        """How the status read before the stop failed, when the stop is sent all the same (#643):
        no answer, a 500/502/503/504, or data from DSM that can't be read. A busy NAS that
        doesn't answer is when a user most wants to cancel, and a task ID is unique. None when
        nothing is sent, and the read's failure is the reply."""
        if not self.time_for(_STOP_FLOOR):
            return None
        if isinstance(exc, httpx.TransportError):
            how = "couldn't reach DSM" if _not_reached(exc) else "got no answer"
            return f"{how} ({describe_transport_error(exc)})"
        if isinstance(exc, NotAnObjectError):
            # DSM itself answered, so a stop reaches it (#643).
            return "got data from DSM that couldn't be read"
        # Only a busy proxy's status: a 4xx, 414, 511 or page (a login or captive portal) would
        # answer the stop the same way, so nothing would reach DSM, and "Nothing was stopped."
        # stays true (pre-QA r1, r2, r4 on #643).
        if isinstance(exc, DsmHttpError) and exc.status in _BUSY_STATUSES:
            return f"got HTTP {exc.status}"  # a fixed phrase, never the error's text
        return None

    async def send(self) -> str | None:
        """Send the stop: None when DSM accepted it, else the reply."""
        self.sent = (time.time(), self.records.now())
        try:
            await self.ask("stop", login_error=True)
        except (httpx.TransportError, SynologyError) as e:
            # A login DSM refused after the stop's session error (an AuthenticationError,
            # code 401 too) isn't DSM refusing the stop (pre-QA r5 on #847), as in
            # listing.py and transfer.py: it's the login's own error, and nothing was stopped.
            if (
                isinstance(e, SynologyError)
                and e.code in (401, 599)
                and not isinstance(e, AuthenticationError)
            ):
                return await self.refused(e.code)
            if self.is_slow(e):
                return await self.unanswered()
            self.stop_failed(e)
        # Sent while DSM said it had no such task: its "success" says nothing (CopyMove
        # answers that for any task ID), so this stop is the one a later status call should
        # quote, not an older note's (QA round 1 on #660). Only for a task with a record: a
        # success for a made-up handle would otherwise add records, pushing real ones out of
        # the bounded store (pre-QA r6 on #660).
        if self.before is None:
            self.note_unconfirmed(None)
        return None

    def is_slow(self, exc: httpx.TransportError | SynologyError) -> bool:
        """DSM didn't answer the stop in time, so the task's status decides it (#630): no answer
        within ``STOP_WAIT``, or a proxy giving up on it first."""
        return not self.after_5xx and (
            isinstance(exc, httpx.ReadTimeout)
            or (isinstance(exc, DsmHttpError) and exc.status in (502, 504))
        )

    def stop_failed(self, exc: httpx.TransportError | SynologyError) -> NoReturn:
        """The error for a stop that failed, noted first if it may have reached DSM."""
        if isinstance(exc, httpx.TransportError):
            if during_relogin(exc):
                # DSM refused the stop with a session error and logging in again failed: the
                # stop wasn't carried out, and a login timeout isn't a slow stop (QA r1 on #847).
                # Nothing to note.
                _relogin_failed(self.handle, exc, request="stop")
            # A connection that couldn't be opened never carried the stop (as in Photos'
            # photo_task).
            reached = not _not_reached(exc)
        else:
            # A proxy's error or page. A 414 is rejected before anything acts on it, and a DSM
            # error code is DSM's own answer.
            reached = isinstance(exc, (DsmHttpError, DsmReplyError))
        if reached and self.after_5xx:
            logger.debug("Stop of %s not noted: the status read before it got a 5xx", self.handle)
        elif reached:
            self.note_unconfirmed(self.before)
        note = STOP_MAY_HAVE_WORKED if reached else " Nothing was stopped."
        self.failed(exc, request="stop", note=note)

    # Replies

    async def already_ended(self, status: dict[str, Any]) -> str:
        """A finished task's result, after a line saying whether a stop could have cut it short."""
        final = await self.final_in_time(status)
        # After the result is read: another call may have sent a stop, or cleared one, meanwhile.
        return (self.partway_line() or f"{_NOT_STOPPED}\n") + final

    async def finished(self, status: dict[str, Any]) -> str:
        """The task ended before the stop could do anything."""
        self.records.set_final(self.handle, status)
        return await self.already_ended(status)

    async def unanswered(self) -> str:
        """DSM didn't answer the stop in time; the stop usually took effect at once (#630), so the
        task's status says what happened. If the read just before the stop showed it running, its
        being gone now is the stop working; otherwise it was gone before."""
        sent = f"A stop was sent for the {self.handle.kind} of {self.what}, but DSM"
        try:
            if not self.time_for(1):
                return self.unknown(
                    f"{sent} was slow to answer it and there was no time left to check its status"
                )
            now = await self.read_status(reads=_LOST_TASK_READS)
        except (httpx.TransportError, SynologyError) as e:
            logger.debug("Status after an unanswered stop of %s: %s", self.handle, e)
            return self.unknown(f"{sent} was slow to answer it and {_read_after(e)}")
        if now is None:
            return self.gone_after(sent)
        if now.get("finished"):
            self.records.set_final(self.handle, now)
            return (
                "A stop was sent and DSM was slow to answer it; the task ended meanwhile, so it "
                f"may have stopped partway: check what's left.\n{await self.final_in_time(now)}"
            )
        advice = self.before_another(self.note_unconfirmed(now, after=True))
        return (
            f"{sent} hasn't confirmed it yet: the task still shows as running "
            f"({progress_text(now)}). DSM can be slow to confirm a stop that already took effect. "
            f"{advice}{self.earlier_skip()}"
        )

    def before_another(self, noted: bool) -> str:
        """The advice on another stop, matching what a later status call says."""
        return self.no_resend_before(self.sent[0]) if noted else _CHECK_BEFORE_ANOTHER

    def gone_after(self, sent: str) -> str:
        """DSM has no such task after a stop it was slow to answer."""
        if self.before is None:
            # This stop is the latest one sent, as in send (pre-QA r6 on #660).
            self.note_unconfirmed(None)
            return self.gone(stop_sent=True)
        if self.cut_short:
            # No time to read again, so this 599 isn't a verdict (#521, #643).
            return self.unknown(
                f"{sent} was slow to answer it; a status check then got DSM's answer that it has "
                "no such task, which can pass, and there was no time to check again"
            )
        self.records.clear_stop(
            self.handle, "the task was gone right after a slow stop", confirmed=True
        )
        return (
            f"Stopped {self.handle.kind} of {self.what}; it may be partly done. DSM was slow to "
            f"answer the stop, but the task is gone. {_LIST_HINT}{self.earlier_skip()}"
        )

    def unknown(self, why: str) -> str:
        """Whether the stop worked isn't known."""
        advice = self.before_another(self.note_unconfirmed(self.before))
        return f"{why}, so whether it stopped isn't known. {advice}{self.earlier_skip()}"

    async def refused(self, code: int) -> str:
        """DSM says it has no such task, which can pass too, so a read says what's known."""
        try:
            now = await self.read_status()
        except (httpx.TransportError, SynologyError) as e:
            self.failed(e, request="status", note=" The stop wasn't accepted.")
        if now is None:
            # DSM refused this stop, so an older note's time would be quoted as the latest stop
            # (QA round 1 on #660); the reply already says DSM can't confirm one.
            self.records.clear_stop(
                self.handle, f"DSM refused a stop (error {code}) of a lost task"
            )
            return self.gone(stop_sent=True)
        if now.get("finished"):
            return await self.finished(now)
        # DSM just refused a stop of a running task: an earlier note's "don't send another"
        # would contradict this reply (pre-QA r4 on #660).
        self.records.clear_stop(self.handle, f"DSM refused a stop (error {code})")
        return (
            f"DSM didn't accept the stop (error {code}), and the task is still running "
            f"({progress_text(now)}). Try the stop again; if DSM keeps refusing it, stop it in "
            f"DSM's File Station.{self.earlier_skip()}"
        )

    async def stop_unread(self, failed: str) -> str:
        """#643: the status read before the stop ``failed``; the stop is sent anyway, and the
        reply says whether it stopped isn't known."""
        if self.remembered is not None:
            return await self.already_ended(self.remembered)
        logger.warning(
            "Status read before stopping %s %s; sending the stop anyway", self.handle, failed
        )
        if (reply := await self.send()) is not None:
            return reply
        # The record as it is now: the one read at the start may have expired meanwhile, and
        # the note put on a new one (QA r1 on #847).
        noted = self.records.get(self.handle)
        # With no record to note the stop on (a made-up handle mustn't add one, pre-QA r6 on
        # #660), a later status call can't hold off another stop: this reply doesn't either.
        # Otherwise the note's time, so this reply and later status calls name the same moment.
        advice = (
            _CHECK_BEFORE_ANOTHER
            if noted is None or noted.stop is None
            else self.no_resend_before(noted.stop.sent)
        )
        return (
            f"A stop was sent for the {self.handle.kind} of {self.what}, but the status check "
            f"before it {failed}, so whether it stopped (or had already ended) isn't known. "
            f"{advice}{self.earlier_skip()}"
        )

    def note_unconfirmed(self, status: dict[str, Any] | None, *, after: bool = False) -> bool:
        """#657: a later status call says this stop was sent, with the progress a status read
        gave. ``after``: that read came after the stop, so its counts are the baseline;
        otherwise the next read's are.

        False, noting nothing, for a handle with no record and no status read showing its task:
        a made-up handle mustn't add records (pre-QA r6 on #660; pre-QA r2 on #643). False too
        when DSM has confirmed another stop since this one was sent (#950)."""
        if self.record is None and status is None:
            logger.debug("No record of %s, so its unconfirmed stop isn't noted", self.handle)
            return False
        return self.records.note_stop(
            self.handle,
            StopNote(
                sent=self.sent[0],
                sent_clock=self.sent[1],
                progress=progress_text(status) if status else None,
                mark=progress_mark(status) if status else None,
                settled=after,
            ),
        )


def _read_after(exc: httpx.TransportError | SynologyError) -> str:
    """How the status read after an unanswered stop failed."""
    if isinstance(exc, httpx.TransportError):
        return "DSM didn't answer a status check either"
    if isinstance(exc, (DsmHttpError, DsmReplyError, RequestTooLongError)):
        return "DSM's answer to a status check couldn't be read"
    return f"a status check got DSM error {exc.code}"
