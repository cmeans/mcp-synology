"""A limit on a proxy's answer to CONNECT (#928)."""

from __future__ import annotations

import contextlib
import math
from typing import TYPE_CHECKING, Any

import anyio
import httpx

if TYPE_CHECKING:
    from collections.abc import AsyncIterator


@contextlib.asynccontextmanager
async def tunnel_limit(request: httpx.Request) -> AsyncIterator[None]:
    """Give a proxy ``request``'s connect timeout to open its tunnel, while it's sent inside.

    httpcore waits for the answer to CONNECT on the read timeout, for a transfer its whole limit
    (#928), and has no setting for it. Its ``trace`` extension reports each step as it starts:
    the limit runs from the CONNECT's first step to the next step that isn't the CONNECT's. Past
    it, ``httpx.ConnectTimeout``: the request wasn't sent. Nothing else is limited here."""
    seconds = request.extensions.get("timeout", {}).get("connect")
    with anyio.move_on_after(math.inf) as scope:

        async def trace(event: str, info: dict[str, Any]) -> None:
            if seconds is None or not event.endswith(".started"):
                return
            if getattr(info.get("request"), "method", None) != b"CONNECT":
                scope.deadline = math.inf
            elif scope.deadline == math.inf:
                scope.deadline = anyio.current_time() + seconds

        request.extensions["trace"] = trace
        yield
    if scope.cancelled_caught:
        raise httpx.ConnectTimeout(f"the proxy didn't open a tunnel within {seconds:g} s")
