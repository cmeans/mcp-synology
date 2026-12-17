"""The reply for one task: its status or result, and stopping it."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import TYPE_CHECKING, Any, Literal, NoReturn

import httpx

from mcp_synology.core.deadline import (
    CALL_DEADLINE,
    CUT_GRACE,
    MIN_READ,
    CallDeadline,
    during_relogin,
)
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
    format_timestamp,
    path_list,
    synology_error_response,
    then,
)
from mcp_synology.core.relogin import relogin_failure
from mcp_synology.core.transport_errors import (
    SHORT_REQUEST_414,
    STOP_MAY_HAVE_WORKED,
    check_before_another_stop,
    describe_transport_error,
)
from mcp_synology.modules.filestation.tasks.polling import (
    _LOST_TASK_BOUND,
    _LOST_TASK_READS,
    STOP_WAIT,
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

    # The call ends by STOP_DEADLINE from here, however slow DSM is (#630). Each of a stop's
    # requests is capped at STOP_WAIT; a status check's read keeps the client's own timeout,
    # cut off at the deadline (#850), and its summary gets what's left (#638).
    call = CallDeadline(STOP_DEADLINE)
    deadline = call if action == "stop" else None

    def time_left() -> float:
        return float("inf") if deadline is None else deadline.left()

    def wait_left() -> float:
        """A request's read timeout during a stop: STOP_WAIT, or less as the deadline nears.
        The stop always has STOP_WAIT and CUT_GRACE left, so one that can't connect usually ends
        at its connect timeout, as unsent (not after a slow TCP connect and TLS handshake: #850)."""
        return max(MIN_READ, min(STOP_WAIT, time_left()))

    async def ask(method: str, *, login_error: bool = False) -> Any:
        """One request about the task, cut off by the clock, so connecting, a resend and a
        re-login inside it count too (#850): during a stop at ``wait_left()``, in a status call
        at the call's deadline. A re-login that fails is raised as the login's own error;
        with ``login_error`` as ``cut`` marks it (``during_relogin``)."""
        wait = wait_left() if deadline is not None else None
        request = client.request(
            parsed.api, method, version=version, params={"taskid": taskid}, read_timeout=wait
        )
        try:
            return await call.cut(request, None if wait is None else wait + CUT_GRACE)
        except httpx.TransportError as e:
            if during_relogin(e) and e.__cause__ is not None and not login_error:
                # Its own cause kept: a certificate failure is found there (#886).
                raise e.__cause__ from e.__cause__.__cause__
            raise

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
                data: dict[str, Any] = await ask("status", login_error=unread_sends)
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
                if unread_sends and during_relogin(e):
                    # The session expired and logging in again failed (credentials DSM refused
                    # give their own error): a stop would meet the same session and log in
                    # again (QA r1 on #847).
                    _relogin_failed(parsed, e, request="status")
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
            await ask("stop", login_error=True)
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
            if during_relogin(e):
                # DSM refused the stop with a session error and logging in again failed: the
                # stop wasn't carried out, and a login timeout isn't a slow stop (QA r1 on #847).
                # Nothing to note.
                _relogin_failed(parsed, e, request="stop")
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
        within ``_LOST_TASK_BOUND``. Each read waits at most ``STOP_WAIT`` plus ``CUT_GRACE``, so
        the whole stop stays under an MCP client's 60 s limit."""
        now: dict[str, Any] | None = None
        unknown = ""  # why the status couldn't be read, when it couldn't
        cut_short = False  # DSM said no such task, with no time left to read again (#643)
        started = time.monotonic()
        for read in range(_LOST_TASK_READS):
            if time_left() < 1:
                unknown = "there was no time left to check its status"
                break
            try:
                data = await ask("status")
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
