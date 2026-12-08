"""core/deadline.py: one tool call's time budget (#638)."""

from __future__ import annotations

import asyncio

import pytest

from mcp_synology.core import deadline
from mcp_synology.core.deadline import MIN_READ, REQUEST_WAIT, CallDeadline


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    now = [100.0]
    monkeypatch.setattr(deadline.time, "monotonic", lambda: now[0])
    return now


def test_left_counts_down_and_goes_negative(clock: list[float]) -> None:
    call = CallDeadline(45)
    assert call.left() == 45
    clock[0] += 50
    assert call.left() == -5


def test_read_timeout_is_the_cap_or_whats_left_never_under_min_read(clock: list[float]) -> None:
    call = CallDeadline(45)
    assert call.read_timeout() == REQUEST_WAIT
    assert call.read_timeout(30) == 30
    clock[0] += 40
    assert call.read_timeout() == 5
    clock[0] += 4.5
    assert call.read_timeout() == MIN_READ
    clock[0] += 100
    assert call.read_timeout() == MIN_READ


def test_has_means_enough_for_another_request(clock: list[float]) -> None:
    call = CallDeadline(45)
    clock[0] += 44
    assert call.has()
    assert not call.has(2)
    clock[0] += 0.5
    assert not call.has()


async def test_within_cuts_a_slow_read_off_at_the_deadline() -> None:
    call = CallDeadline(0.05)
    with pytest.raises(TimeoutError):
        await call.within(asyncio.sleep(10))


async def test_within_runs_one_that_needs_no_wait_even_when_time_is_up() -> None:
    """Not 0: wait_for(coro, 0) times out before the coroutine runs."""
    call = CallDeadline(-1)

    async def quick() -> str:
        return "whole"

    assert await call.within(quick()) == "whole"
