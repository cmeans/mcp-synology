"""One tool call's time budget (#638).

An MCP client stops waiting for a tool call after about 60 s (claude.ai through the desktop
app cuts the reply off then, and the user gets nothing). A call whose DSM requests each wait
the client's default timeout (30 s) can add up past that, so a call that sends several gives
them a ``CallDeadline``: each request is cut off at what's left, or sooner (``cut``), the reads
that only add detail to a reply are skipped once too little is left (``has``), and a summary
built from several reads is cut off at the deadline (``within``), the reply saying what wasn't
read.

The long waits a caller configures (``delete_timeout``, ``copy_move_timeout``,
``task_timeout``, up to 600 s) hand a task off on purpose and don't use this.
"""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING, TypeVar

import anyio
import httpx

from mcp_synology.core.client.calls import trace_calls
from mcp_synology.core.errors import AuthenticationError, SynologyError

if TYPE_CHECKING:
    from collections.abc import Awaitable

T = TypeVar("T")

_RELOGIN_ATTR = "mcp_synology_relogin"


def _seconds(limit: float) -> str:
    """``30.5``, ``14.5``, ``1``: a limit as a reply writes it (pre-QA r9 on #638: ``.0f``
    rounded 30.5 to 30 and 14.5 to 14)."""
    return f"{limit:.1f}".removesuffix(".0")


def during_relogin(exc: BaseException) -> bool:
    """Whether ``CallDeadline.cut`` raised ``exc`` for a re-login that was cut off or failed:
    DSM refused the request with an expired session, so it wasn't carried out (pre-QA r5 and
    r6 on #638)."""
    return bool(getattr(exc, _RELOGIN_ATTR, False))


def _relogin_error(exc: httpx.TransportError) -> httpx.TransportError:
    setattr(exc, _RELOGIN_ATTR, True)
    return exc


# A call ends by this many seconds from its start, under the 60 s limit with time to spare
# for the reply and the client's own overhead (#630).
CALL_DEADLINE = 45.0
# file_task's stop requests wait at most this long (STOP_WAIT). DSM 7.1 sometimes answers a
# stop only after ~60 s although the stop takes effect at once (#630). photo_task sets its own
# caps (photos/tasks.py REQUEST_CAP, COUNT_WAIT).
REQUEST_WAIT = 15.0
# The clock's cut-off waits this much past a request's own timeout, so httpx's connect timeout
# usually fires first, and a connection that couldn't be opened is still told apart from a
# request DSM didn't answer ("Nothing was stopped."; pre-QA r4 on #638).
CUT_GRACE = 0.5
# The shortest time a request is given: one cut off sooner would fail before DSM could answer.
MIN_READ = 1.0


class CallDeadline:
    """A deadline ``seconds`` from now (``CALL_DEADLINE`` by default), read with
    ``time.monotonic``."""

    def __init__(self, seconds: float | None = None) -> None:
        self._end = time.monotonic() + (CALL_DEADLINE if seconds is None else seconds)

    def left(self) -> float:
        """Seconds left; negative once it's passed."""
        return self._end - time.monotonic()

    def has(self, seconds: float | None = None) -> bool:
        """Whether at least ``seconds`` (``MIN_READ`` by default) are left: enough to send
        another request."""
        return self.left() >= (MIN_READ if seconds is None else seconds)

    async def cut(self, awaitable: Awaitable[T], cap: float | None = None) -> T:
        """``awaitable`` (one request), cut off after ``cap`` seconds or what's left, whichever
        is less (never under ``MIN_READ``).

        The bound is on the clock, not a timeout httpx applies per phase, so connecting, a
        resend on a fresh connection and a re-login inside the request count too (pre-QA r1 on
        #638: a read timeout alone let connect take as long again). Cut off, it raises
        ``httpx.ReadTimeout``, so the caller's "no answer" handling applies: for a write, it may
        or may not have taken effect. Cut off while logging in again after DSM refused the
        request with an expired session (``trace_calls``), the request wasn't carried out and
        hasn't been sent again, so it raises ``httpx.ConnectTimeout``: the caller's "couldn't be
        reached" handling applies, nothing done (pre-QA r5 on #638, as Surveillance Station's
        ``cutoff.bounded_call`` tells them apart). A re-login that fails with no answer, a dropped
        connection, a proxy's error or a page that isn't DSM's raises ``httpx.ConnectError`` the
        same way (pre-QA r6: at the default timeout httpx's own read timeout usually ends a hung
        login before the clock does), and so does a DSM error code from the login (402, 407:
        pre-QA r9); a login DSM refuses (``AuthenticationError``) and any other error stay as
        they were raised. ``during_relogin`` tells both apart; the login's own error is the
        raised error's ``__cause__``.
        """
        left = self.left()
        limit = max(MIN_READ, left if cap is None else min(cap, left))
        with trace_calls() as trace:
            try:
                with anyio.move_on_after(limit):
                    return await awaitable
            except (httpx.TransportError, SynologyError) as e:
                # A login DSM refuses stays its own error; any other failure of the re-login
                # (no answer, a dropped connection, a proxy's error or page, a DSM error code
                # such as 402 or 407: pre-QA r9, as file_task's #847) is a request not sent.
                if trace.relogin and not isinstance(e, AuthenticationError):
                    raise _relogin_error(
                        httpx.ConnectError(f"logging in again failed ({type(e).__name__})")
                    ) from e
                raise
            if trace.relogin:
                raise _relogin_error(
                    httpx.ConnectTimeout(f"logging in again took over {_seconds(limit)} s")
                )
        raise httpx.ReadTimeout(f"no answer within {_seconds(limit)} s")

    async def within(self, awaitable: Awaitable[T]) -> T:
        """``awaitable``'s result, or ``TimeoutError`` once the deadline passes.

        Always tried, even with no time left: one that sends no request still finishes (not 0:
        ``wait_for(coro, 0)`` times out before the coroutine runs). Only for reads: a write cut
        off here may or may not have happened.
        """
        return await asyncio.wait_for(awaitable, max(self.left(), 0.05))
