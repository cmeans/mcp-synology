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

from mcp_synology.core.client import trace_calls

if TYPE_CHECKING:
    from collections.abc import Awaitable

T = TypeVar("T")

# A call ends by this many seconds from its start, under the 60 s limit with time to spare
# for the reply and the client's own overhead (#630).
CALL_DEADLINE = 45.0
# file_task's stop requests wait at most this long (STOP_WAIT). DSM 7.1 sometimes answers a
# stop only after ~60 s although the stop takes effect at once (#630). photo_task sets its own
# caps (photos/tasks.py REQUEST_CAP, COUNT_WAIT).
REQUEST_WAIT = 15.0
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
        ``_bounded`` tells them apart).
        """
        left = self.left()
        limit = max(MIN_READ, left if cap is None else min(cap, left))
        with trace_calls() as trace, anyio.move_on_after(limit):
            return await awaitable
        if trace.relogin:
            raise httpx.ConnectTimeout(f"logging in again took over {limit:.0f} s")
        raise httpx.ReadTimeout(f"no answer within {limit:.0f} s")

    async def within(self, awaitable: Awaitable[T]) -> T:
        """``awaitable``'s result, or ``TimeoutError`` once the deadline passes.

        Always tried, even with no time left: one that sends no request still finishes (not 0:
        ``wait_for(coro, 0)`` times out before the coroutine runs). Only for reads: a write cut
        off here may or may not have happened.
        """
        return await asyncio.wait_for(awaitable, max(self.left(), 0.05))
