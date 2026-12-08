"""One tool call's time budget (#638).

An MCP client stops waiting for a tool call after about 60 s (claude.ai through the desktop
app cuts the reply off then, and the user gets nothing). A call whose DSM requests each wait
the client's default timeout (30 s) can add up past that, so a call that sends several gives
them a ``CallDeadline``: each request waits at most what's left (``read_timeout``), and the
reads that only add detail to a reply are skipped once too little is left (``has``) or are
cut off at the deadline (``within``), the reply saying what wasn't read.

The long waits a caller configures (``delete_timeout``, ``copy_move_timeout``,
``task_timeout``, up to 600 s) hand a task off on purpose and don't use this.
"""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING, TypeVar

if TYPE_CHECKING:
    from collections.abc import Awaitable

T = TypeVar("T")

# A call ends by this many seconds from its start, under the 60 s limit with time to spare
# for connecting, the reply and the client's own overhead (#630).
CALL_DEADLINE = 45.0
# One request of such a call waits at most this long for DSM's answer. DSM 7.1 sometimes
# answers a stop only after ~60 s although the stop takes effect at once (#630).
REQUEST_WAIT = 15.0
# The shortest read timeout a request is given: one sent with less would fail before DSM
# could answer.
MIN_READ = 1.0


class CallDeadline:
    """A deadline ``seconds`` from now, read with ``time.monotonic``."""

    def __init__(self, seconds: float = CALL_DEADLINE) -> None:
        self._end = time.monotonic() + seconds

    def left(self) -> float:
        """Seconds left; negative once it's passed."""
        return self._end - time.monotonic()

    def has(self, seconds: float = MIN_READ) -> bool:
        """Whether at least ``seconds`` are left: enough to send another request."""
        return self.left() >= seconds

    def read_timeout(self, cap: float = REQUEST_WAIT) -> float:
        """A request's read timeout: ``cap``, or what's left when that's less (never under
        ``MIN_READ``)."""
        return max(MIN_READ, min(cap, self.left()))

    async def within(self, awaitable: Awaitable[T]) -> T:
        """``awaitable``'s result, or ``TimeoutError`` once the deadline passes.

        Always tried, even with no time left: one that sends no request still finishes (not 0:
        ``wait_for(coro, 0)`` times out before the coroutine runs). Only for reads: a write cut
        off here may or may not have happened.
        """
        return await asyncio.wait_for(awaitable, max(self.left(), 0.05))
