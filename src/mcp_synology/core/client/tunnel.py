"""A limit on a proxy's answer to CONNECT, for file transfers (#928)."""

from __future__ import annotations

import contextlib
import math
from typing import TYPE_CHECKING, Any

import anyio
import httpx

if TYPE_CHECKING:
    from collections.abc import AsyncIterator


@contextlib.asynccontextmanager
async def tunnel_limit(timeouts: httpx.Timeout) -> AsyncIterator[dict[str, Any]]:
    """Give a proxy the connect timeout to open its tunnel, for a request sent inside with
    ``timeouts`` and the yielded ``extensions``. httpcore waits for the answer to CONNECT on the
    read timeout, a transfer's whole limit (#928), and has no setting for it, but its ``trace``
    extension says when that wait starts and ends. Past the limit, ``httpx.ConnectTimeout``:
    nothing was sent. Nothing else is limited here."""
    seconds = math.inf if timeouts.connect is None else timeouts.connect
    with anyio.move_on_after(math.inf) as scope:

        async def trace(event: str, info: dict[str, Any]) -> None:
            if event == "http11.send_request_headers.started":
                if info["request"].method == b"CONNECT":
                    scope.deadline = anyio.current_time() + seconds
            elif event == "http11.receive_response_headers.complete":
                scope.deadline = math.inf

        yield {"trace": trace}
    if scope.cancelled_caught:
        raise httpx.ConnectTimeout(f"the proxy didn't open a tunnel within {seconds:g} s")
