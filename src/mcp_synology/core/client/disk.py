"""A transfer's work on this machine's disk, off the event loop every tool call shares (#910, N5):
there, a slow disk or a network folder held every other call."""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING, Any, TypeVar

import anyio
import anyio.to_thread

if TYPE_CHECKING:
    from collections.abc import Callable

T = TypeVar("T")

# Threads of the transfers' own: the server reads calls and writes replies through anyio's
# default ones, which transfers stuck on a folder that stopped answering could use up.
_TRANSFER_THREADS = anyio.CapacityLimiter(20)


async def off_the_loop(step: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    """``step``'s result, run in a worker thread. A canceled call waits for it, so nothing
    writes after the cleanup that follows. A signal that ends the server waits only for a write
    or an upload's read, which closing the file waits for."""
    return await anyio.to_thread.run_sync(partial(step, *args, **kwargs), limiter=_TRANSFER_THREADS)
