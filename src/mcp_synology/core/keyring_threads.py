"""Keyring work off the event loop (#973)."""

from __future__ import annotations

import asyncio
import contextlib
import threading
import weakref
from typing import TYPE_CHECKING, Any, TypeVar

if TYPE_CHECKING:
    from collections.abc import Callable

_T = TypeVar("_T")

# At most this many keyring calls run at once, per event loop. A call holds its slot until its
# thread ends, even when its caller has given up on it, so a keyring that stops answering (a
# hung D-Bus call) ties up at most this many threads; later calls wait for a slot, and a caller
# canceled while it waits starts nothing.
WORKERS = 4
_slots: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = (
    weakref.WeakKeyDictionary()
)
# The tests' VirtualClock sets this: a thread would let its simulated clock jump past a time
# limit while the keyring answers, which a fake keyring does at once.
_INLINE = False


async def keyring_off_the_loop(work: Callable[..., _T], *args: Any) -> _T:
    """``work(*args)``, run in a thread of its own (#973). Keyring reads and writes, and the
    re-read's sleep (#674), are synchronous: on the event loop every tool call shares they held
    every other call, and a time limit around the call couldn't fire.

    A canceled caller doesn't wait for the thread, which finishes on its own and keeps its slot
    until then. What an abandoned call can still change: the config's host to record and its
    warn-once flags, and ``DBUS_SESSION_BUS_ADDRESS``, all of which a later login sets again
    the same way; the host itself is written only after a read shows the entry has none. The
    threads are daemon threads, so one that never returns doesn't keep the process alive.
    """
    if _INLINE:
        return work(*args)
    loop = asyncio.get_running_loop()
    slots = _slots.get(loop)
    if slots is None:
        slots = _slots[loop] = asyncio.Semaphore(WORKERS)
    await slots.acquire()
    done: asyncio.Future[_T] = loop.create_future()

    def finish(result: Any, error: BaseException | None) -> None:
        slots.release()
        if done.done():  # the caller gave up on it
            return
        if error is not None:
            done.set_exception(error)
        else:
            done.set_result(result)

    def run() -> None:
        result: Any = None
        error: BaseException | None = None
        try:
            result = work(*args)
        except BaseException as e:  # handed to the caller, as a direct call would raise it
            error = e
        with contextlib.suppress(RuntimeError):  # the loop has closed: nobody is waiting
            loop.call_soon_threadsafe(finish, result, error)

    try:
        threading.Thread(target=run, name="mcp-synology-keyring", daemon=True).start()
    except BaseException:
        slots.release()
        raise
    return await done


class KeyringWrites:
    """Keyring writes left to finish in the background (#973), such as recording a keyring
    entry's host after a login: a slow keyring must not hold the login, or a time limit around
    a re-login would report one DSM accepted as failed. Each write handles its own failure."""

    def __init__(self) -> None:
        self._running: set[asyncio.Future[None]] = set()

    def start(self, work: Callable[[], None]) -> None:
        task = asyncio.ensure_future(keyring_off_the_loop(work))
        self._running.add(task)
        task.add_done_callback(self._running.discard)

    async def wait(self) -> None:
        """Wait for those started so far: for `check`, which reports what one wrote."""
        if self._running:
            await asyncio.gather(*self._running, return_exceptions=True)
