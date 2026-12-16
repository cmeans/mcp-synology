"""One request sent once and cut off (#845): download_recording's RangeExport and progress reads,
move_camera's moves. The cut-off, its two errors, the bounded 105 wording read and a transport
error's code, shared by both tools."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import anyio
import httpx

from mcp_synology.core.client.calls import trace_calls
from mcp_synology.core.errors import ErrorCode
from mcp_synology.modules.surveillance import helpers

if TYPE_CHECKING:
    from mcp_synology.core.client import DsmClient


# The longest one request may take, its re-login included: File Station's stop wait
# (`filestation/tasks/polling.py` STOP_WAIT), which a test keeps equal. claude.ai stops waiting
# for a tool call at 60 s.
REQUEST_CUTOFF = 15.0


class CutOffError(Exception):
    """A request cut off at ``REQUEST_CUTOFF``; ``sent`` unless the cut came during a
    re-login (spec, shared rules)."""

    def __init__(self, sent: bool) -> None:
        super().__init__("cut off")
        self.sent = sent


class LoginFailedError(Exception):
    """The request met an expired session and logging in again failed: DSM refused the
    request itself, and it wasn't sent again (pre-QA r2 on #842). The login's error is the
    cause."""


async def bounded_call(
    client: DsmClient, short: str, method: str, params: dict[str, Any] | None = None
) -> Any:
    """One request cut off at ``REQUEST_CUTOFF``, its re-login included (`CutOffError`); an
    error raised while logging in again is a `LoginFailedError`. Other errors are raised as
    they are."""
    with trace_calls() as trace:
        try:
            with anyio.move_on_after(REQUEST_CUTOFF) as scope:
                return await helpers.raw_call(client, short, method, params)
        except Exception as e:
            if trace.relogin:
                raise LoginFailedError from e
            raise
        if scope.cancelled_caught:
            raise CutOffError(sent=not trace.relogin)
    raise AssertionError("unreachable")  # pragma: no cover


async def refuse_permission_within(client: DsmClient, operation: str, left: float) -> None:
    """`refuse_permission`'s own text for a 105, its ``Info GetInfo`` given at most
    ``REQUEST_CUTOFF`` and what's ``left`` of the caller's time, none once that's gone (QA r2
    on #842, QA r1 on #843). Returns, for the caller's plain 105 refusal, when the read was
    cut off or skipped."""
    left = min(REQUEST_CUTOFF, left)
    if left > 0:
        with anyio.move_on_after(left):
            await helpers.refuse_permission(client, operation)


def lost_code(e: BaseException) -> ErrorCode:
    """The code for a request that got no usable answer: ``timeout`` for a time-out."""
    return ErrorCode.TIMEOUT if isinstance(e, httpx.TimeoutException) else ErrorCode.UNAVAILABLE
