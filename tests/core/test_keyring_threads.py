"""Tests for core/keyring_threads.py: keyring work off the event loop (#973)."""

from __future__ import annotations

import asyncio
import threading
from unittest.mock import patch

import anyio
import pytest

from mcp_synology.core import keyring_threads
from mcp_synology.core.keyring_threads import KeyringWrites, keyring_off_the_loop


async def _until(event: threading.Event) -> None:
    """Wait for ``event`` without holding the loop (a hang guard of 30 s)."""
    assert await asyncio.to_thread(event.wait, 30)


async def test_a_keyring_that_never_answers_ties_up_at_most_workers_threads() -> None:
    """A canceled call keeps its slot until its thread ends, so hung calls can't pile up
    threads; a call waiting for a slot starts nothing, and canceling it is immediate."""
    release = threading.Event()
    started: list[int] = []
    lock = threading.Lock()
    all_started = threading.Event()

    loop_thread = threading.get_ident()

    def hang(n: int) -> int:
        if threading.get_ident() == loop_thread:  # waiting here would hang the test
            raise AssertionError("keyring work on the event loop")
        with lock:
            started.append(n)
            if len(started) == keyring_threads.WORKERS:
                all_started.set()
        release.wait(30)
        return n

    try:
        hung = [asyncio.create_task(keyring_off_the_loop(hang, n)) for n in range(10)]
        await _until(all_started)
        for _ in range(5):
            await asyncio.sleep(0)
        assert len(started) == keyring_threads.WORKERS
        for task in hung:  # every caller gives up
            task.cancel()
        await asyncio.gather(*hung, return_exceptions=True)
        assert len(started) == keyring_threads.WORKERS  # the waiting ones never started
        threads = [t for t in threading.enumerate() if t.name == "mcp-synology-keyring"]
        assert len(threads) == keyring_threads.WORKERS
        assert all(t.daemon for t in threads)  # one that never returns can't hold the exit
        # A new call waits for a slot, and an anyio scope (the MCP SDK's) cancels the wait.
        with anyio.CancelScope() as scope:
            waiting = asyncio.ensure_future(keyring_off_the_loop(hang, 99))
            for _ in range(5):
                await asyncio.sleep(0)
            assert not waiting.done() and 99 not in started
            scope.cancel()
            await asyncio.gather(waiting, return_exceptions=True)
        assert 99 not in started
    finally:
        release.set()
    # Once the threads end, their slots come back (30 s: a hang guard, not a time limit).
    assert await asyncio.wait_for(keyring_off_the_loop(lambda: "free"), 30) == "free"


async def test_the_works_exception_reaches_the_caller() -> None:
    def fail() -> None:
        raise LookupError("no entry")

    try:
        await keyring_off_the_loop(fail)
    except LookupError as e:
        assert str(e) == "no entry"
    else:
        raise AssertionError("no exception")


async def test_keyring_writes_wait_for_what_was_started() -> None:
    release = threading.Event()
    done: list[str] = []

    loop_thread = threading.get_ident()

    def write() -> None:
        if threading.get_ident() == loop_thread:  # waiting here would hang the test
            raise AssertionError("keyring work on the event loop")
        release.wait(30)
        done.append("written")

    writes = KeyringWrites()
    writes.start(write)
    await asyncio.sleep(0)
    assert done == []
    release.set()
    await writes.wait()
    assert done == ["written"]
    await writes.wait()  # nothing running: returns at once


async def test_a_thread_that_cannot_start_gives_its_slot_back() -> None:
    with patch.object(threading.Thread, "start", side_effect=RuntimeError("can't start")):
        for _ in range(keyring_threads.WORKERS + 1):  # a leaked slot would hang the last
            with pytest.raises(RuntimeError, match="can't start"):
                await asyncio.wait_for(keyring_off_the_loop(lambda: None), 30)
    # Every slot came back: as many calls as there are slots run at once.
    gate = threading.Event()
    calls = [
        asyncio.create_task(keyring_off_the_loop(gate.wait, 30))
        for _ in range(keyring_threads.WORKERS)
    ]
    await asyncio.sleep(0)
    gate.set()
    assert await asyncio.wait_for(asyncio.gather(*calls), 30) == [True] * keyring_threads.WORKERS


async def test_stop_iteration_reaches_the_caller() -> None:
    """A Future refuses StopIteration, which would leave the caller waiting (pre-QA r6)."""

    def stops() -> None:
        raise StopIteration

    with pytest.raises(RuntimeError, match="StopIteration"):
        await asyncio.wait_for(keyring_off_the_loop(stops), 30)  # 30 s: a hang guard
