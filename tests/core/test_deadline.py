"""core/deadline.py: one tool call's time budget (#638)."""

from __future__ import annotations

import asyncio

import httpx
import pytest

from mcp_synology.core import deadline
from mcp_synology.core.deadline import CallDeadline
from tests.virtual_clock import VirtualClock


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


def test_the_default_is_read_when_the_deadline_is_made(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(deadline, "CALL_DEADLINE", 7.0)
    assert 6.5 < CallDeadline().left() <= 7.0


async def test_cut_stops_a_request_at_its_cap() -> None:
    """Wall-clock, whatever phase the request is in (pre-QA r1: a read timeout alone let
    connecting take as long again)."""
    call = CallDeadline(10)
    with pytest.raises(httpx.ReadTimeout, match="no answer within 1.2 s"):
        await call.cut(asyncio.sleep(10), 1.2)


async def test_cut_stops_a_request_at_whats_left(monkeypatch: pytest.MonkeyPatch) -> None:
    virtual = VirtualClock(monkeypatch)
    virtual.patch_module(deadline)
    monkeypatch.setattr(deadline, "MIN_READ", 0.05)
    call = CallDeadline(0.2)
    started = virtual.now()
    with pytest.raises(httpx.ReadTimeout):
        await call.cut(asyncio.sleep(10), 30)
    assert virtual.now() - started == pytest.approx(0.2)


async def test_cut_gives_at_least_min_read(monkeypatch: pytest.MonkeyPatch) -> None:
    virtual = VirtualClock(monkeypatch)
    virtual.patch_module(deadline)
    monkeypatch.setattr(deadline, "MIN_READ", 0.3)
    call = CallDeadline(-5)
    started = virtual.now()
    with pytest.raises(httpx.ReadTimeout):
        await call.cut(asyncio.sleep(10))
    assert virtual.now() - started == pytest.approx(0.3)


async def test_cut_returns_an_answer_in_time() -> None:
    async def quick() -> int:
        return 3

    assert await CallDeadline(5).cut(quick(), 1) == 3


async def test_cut_during_a_relogin_is_a_request_never_sent() -> None:
    """Pre-QA r5 on #638: cut off while logging in again after DSM refused the request, it
    wasn't carried out: ConnectTimeout, which callers read as nothing done."""
    from mcp_synology.core.client.calls import _CALL_TRACE

    async def relogging() -> None:
        trace = _CALL_TRACE.get()
        assert trace is not None
        trace.relogin = True
        await asyncio.sleep(10)

    with pytest.raises(httpx.ConnectTimeout, match="logging in again took over 1 s"):
        await CallDeadline(10).cut(relogging(), 0.05)


async def test_cut_after_a_relogin_ended_is_no_answer() -> None:
    from mcp_synology.core.client.calls import _CALL_TRACE

    async def resent() -> None:
        trace = _CALL_TRACE.get()
        assert trace is not None
        trace.relogin = True
        trace.relogin = False  # the login returned; the request is sent again
        await asyncio.sleep(10)

    with pytest.raises(httpx.ReadTimeout):
        await CallDeadline(10).cut(resent(), 0.05)
