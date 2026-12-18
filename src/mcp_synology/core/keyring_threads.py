"""Keyring work off the event loop (#973)."""

from __future__ import annotations

import asyncio
import contextlib
import threading
import weakref
from typing import TYPE_CHECKING, Any, TypeVar

import httpx

if TYPE_CHECKING:
    from collections.abc import Callable

_T = TypeVar("_T")

# What to do about a keyring that doesn't answer: core.auth's KEYRING_HOST_ADVICE, and the
# re-login's time limit when it ran out in the keyring.
KEYRING_ADVICE = (
    "Check that the OS keyring is unlocked and try again, or set the credentials in "
    "SYNOLOGY_USERNAME and SYNOLOGY_PASSWORD."
)

# At most this many keyring calls run at once, per event loop. A call holds its slot until its
# thread ends, even when its caller has given up on it, so a keyring that stops answering (a
# hung D-Bus call) ties up at most this many threads; later calls wait for a slot, and a caller
# canceled while it waits starts nothing.
WORKERS = 4
_slots: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = (
    weakref.WeakKeyDictionary()
)


class KeyringTimeout(httpx.ReadTimeout):  # noqa: N818 - httpx's naming: what it is
    """A re-login's time limit ran out while it waited on the keyring, not on DSM (#973). An
    httpx timeout, so a task poll hands its task off as for any login with no answer (#321),
    never stopping it; the reply names the keyring (`server/errors.py`)."""


# Tasks that stopped waiting for the keyring because they were canceled (a time limit around a
# re-login, say), so the one that set the limit can say it was the keyring, not DSM.
_gave_up: weakref.WeakSet[asyncio.Task[Any]] = weakref.WeakSet()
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
    try:
        return await _in_a_thread(work, args)
    except asyncio.CancelledError:
        _note_gave_up()
        raise


async def _in_a_thread(work: Callable[..., _T], args: tuple[Any, ...]) -> _T:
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
        except StopIteration as e:  # a Future refuses it, which would leave the caller waiting
            error = RuntimeError(f"keyring work raised StopIteration: {e}")
            error.__cause__ = e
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


def _note_gave_up() -> None:
    task = asyncio.current_task()
    if task is not None:
        _gave_up.add(task)


def gave_up_on_keyring() -> bool:
    """Whether this task was canceled while it waited for the keyring, since it last asked: a
    time limit that fired then was spent on the keyring (a locked one waiting for an unlock
    prompt, say), not on DSM."""
    task = asyncio.current_task()
    if task is None or task not in _gave_up:
        return False
    _gave_up.discard(task)
    return True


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
