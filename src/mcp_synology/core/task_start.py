"""Starting a background task on the NAS so that a canceled call never loses it."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, TypeVar

import anyio
import anyio.lowlevel

from mcp_synology.core.client.calls import trace_calls
from mcp_synology.core.deadline import REQUEST_WAIT

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Coroutine
    from typing import Any

logger = logging.getLogger(__name__)

T = TypeVar("T")


async def start_task(
    request: Coroutine[Any, Any, T],
    stop: Callable[[T], Awaitable[None]],
    *,
    what: str,
    wait: float = REQUEST_WAIT,
) -> T:
    """``request``'s answer: the one that starts a background task on the NAS.

    A call canceled while it's in flight may still have started the task (#394 C3). So the
    request goes on, its answer is awaited for up to ``wait`` seconds more, and ``stop`` is
    called with it; then the cancellation goes on. ``what`` names the request in the log.

    A start DSM can't have accepted isn't sent after the cancel: one not begun yet, or one DSM
    refused for an expired session, while logging in again. A request still connecting can't be
    told from one DSM already has, so it goes on, and what it starts is stopped."""
    try:
        await anyio.lowlevel.checkpoint()  # raises a cancel already on its way
    except asyncio.CancelledError:
        request.close()
        raise
    # A task of its own, waited on with asyncio.wait, which leaves it running when the wait is
    # canceled. Not asyncio.shield, which some Python versions have log a failure after that
    # (server/updates.py).
    with trace_calls() as trace:
        start = asyncio.ensure_future(request)
    try:
        await asyncio.wait({start})
        return start.result()
    except asyncio.CancelledError:
        if trace.relogin and not start.done():
            start.cancel()
            raise
        # anyio cancel scopes (the MCP SDK's) are level-triggered: shield the cleanup, or it is
        # canceled again at once and the NAS task is orphaned.
        with anyio.CancelScope(shield=True):
            await _stop_what_started(start, stop, what=what, wait=wait)
        raise
    finally:
        # A failed start's error holds this frame: with `start` still here, a cycle would keep
        # a failed login's password in memory until a garbage collection (#461).
        del start


async def _stop_what_started(
    start: asyncio.Future[T], stop: Callable[[T], Awaitable[None]], *, what: str, wait: float
) -> None:
    try:
        await asyncio.wait({start}, timeout=wait)
    except asyncio.CancelledError:
        # Another cancel (a plain asyncio one: an anyio scope's shield keeps it out).
        start.cancel()
        logger.warning(
            "%s: a second cancel ended the wait for its answer: a task it started can't be "
            "stopped or followed",
            what,
        )
        return
    if not start.done():
        start.cancel()
        logger.warning(
            "%s unanswered after a cancel: a task it started can't be stopped or followed "
            "(no task ID)",
            what,
        )
        return
    if start.cancelled() or start.exception() is not None:
        return  # no task started, or none DSM said it started
    try:
        await stop(start.result())
    except asyncio.CancelledError:
        logger.warning("%s: a second cancel ended its stop: the task may still be running", what)
        raise
    except Exception as e:  # never in place of the cancellation
        logger.warning("%s: stopping what it started failed: %s", what, type(e).__name__)
