"""Keyring work off the event loop (#973)."""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING, Any, TypeVar

import anyio
import anyio.to_thread

if TYPE_CHECKING:
    from collections.abc import Callable

_T = TypeVar("_T")
# The keyring's own threads (#973): a backend that stops answering (a hung D-Bus call) holds
# one of these, never one of anyio's default threads, which the server reads calls and writes
# replies through.
_KEYRING_THREADS = anyio.CapacityLimiter(4)


async def keyring_off_the_loop(work: Callable[..., _T], *args: Any) -> _T:
    """``work``'s result, run in a worker thread (#973). Keyring reads and writes, and the
    re-read's sleep (#674), are synchronous: on the event loop every tool call shares they held
    every other call, and a time limit around the call couldn't fire. A canceled caller doesn't
    wait for the thread, which finishes on its own; keyring work changes nothing a later call
    reads but the entry's recorded host, which the next login records again if this one didn't.
    """
    return await anyio.to_thread.run_sync(
        partial(work, *args), abandon_on_cancel=True, limiter=_KEYRING_THREADS
    )
