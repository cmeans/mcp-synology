"""The tests' own timing helpers (#546, #920)."""

from __future__ import annotations

import asyncio
import re
import time
from pathlib import Path

import anyio
import pytest

from tests import linear_time, virtual_clock
from tests.linear_time import MAX_ROUNDS, MIN_ROUNDS, assert_linear
from tests.virtual_clock import VirtualClock

TESTS = Path(__file__).resolve().parent


class TestAssertLinear:
    @staticmethod
    def _times(
        monkeypatch: pytest.MonkeyPatch, small: list[float], large: list[float]
    ) -> list[str]:
        """Each size's CPU times, in order; the last repeats. Returns the runs made."""
        left = {"small": list(small), "large": list(large)}
        runs: list[str] = []

        def cpu_time(run: object) -> float:
            size = run()  # type: ignore[operator]
            runs.append(size)
            times = left[size]
            return times.pop(0) if len(times) > 1 else times[0]

        monkeypatch.setattr(linear_time, "cpu_time", cpu_time)
        return runs

    def test_linear_passes_in_the_fewest_rounds(self, monkeypatch: pytest.MonkeyPatch) -> None:
        runs = self._times(monkeypatch, [0.1], [0.4])
        assert_linear(lambda: "small", lambda: "large")
        assert runs == ["small", "large"] * MIN_ROUNDS

    def test_a_busy_spell_is_waited_out(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """#920: 1.034 s against 0.112 s, 9.2x, was the best of three on a busy runner."""
        runs = self._times(monkeypatch, [0.112], [1.034, 1.1, 1.2, 1.05, 0.46])
        assert_linear(lambda: "small", lambda: "large")
        assert len(runs) == 10

    def test_quadratic_fails_however_often(self, monkeypatch: pytest.MonkeyPatch) -> None:
        runs = self._times(monkeypatch, [0.1], [1.6])
        with pytest.raises(AssertionError, match=r"16\.0x, limit 8x"):
            assert_linear(lambda: "small", lambda: "large")
        assert len(runs) == 2 * MAX_ROUNDS

    def test_slow_quadratic_code_fails_early(self, monkeypatch: pytest.MonkeyPatch) -> None:
        runs = self._times(monkeypatch, [1.0], [16.0])
        with pytest.raises(AssertionError, match="best of 3"):
            assert_linear(lambda: "small", lambda: "large")
        assert len(runs) == 2 * MIN_ROUNDS

    def test_one_slow_small_run_does_not_pass_quadratic(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._times(monkeypatch, [0.5, 0.1], [1.6])
        with pytest.raises(AssertionError):
            assert_linear(lambda: "small", lambda: "large")

    def test_really_quadratic_code_fails(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """The small run takes 10 ms or more, as `assert_linear` asks: at 2 ms, quadratic code got
        through on a busy runner (#944)."""
        monkeypatch.setattr(linear_time, "MAX_ROUNDS", MIN_ROUNDS)  # quick: it fails anyway

        def pairs(n: int) -> int:
            return sum(1 for a in range(n) for b in range(n) if a == b)

        with pytest.raises(AssertionError, match="limit 8x"):
            assert_linear(lambda: pairs(1_000), lambda: pairs(4_000))


class TestVirtualClock:
    async def test_waits_take_no_real_time(self, monkeypatch: pytest.MonkeyPatch) -> None:
        clock = VirtualClock(monkeypatch)
        began, started = time.process_time(), clock.now()
        await asyncio.sleep(3_600)
        with anyio.move_on_after(600) as scope:
            await asyncio.sleep(10_000)
        assert scope.cancelled_caught
        assert clock.now() - started == pytest.approx(4_200)
        assert time.process_time() - began < 5

    async def test_a_timer_set_before_it_keeps_its_delay(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        early = asyncio.ensure_future(asyncio.sleep(5))
        await asyncio.sleep(0)  # its timer is set on the real clock
        clock = VirtualClock(monkeypatch)
        started = clock.now()
        await early
        assert clock.now() - started == pytest.approx(5, abs=0.5)

    async def test_timers_fire_in_order(self, monkeypatch: pytest.MonkeyPatch) -> None:
        VirtualClock(monkeypatch)
        order: list[int] = []

        async def after(delay: int) -> None:
            await asyncio.sleep(delay)
            order.append(delay)

        await asyncio.gather(after(30), after(10), after(20))
        assert order == [10, 20, 30]

    async def test_a_module_reads_it(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from mcp_synology.core import deadline

        clock = VirtualClock(monkeypatch)
        clock.patch_module(deadline)
        call = deadline.CallDeadline(45)
        await asyncio.sleep(40)
        assert call.left() == pytest.approx(5)


def test_no_test_limits_wall_clock_time() -> None:
    """A limit on elapsed wall-clock time fails on a busy machine (#546). Work is timed with
    `time.process_time()` or `assert_linear`, waits with `VirtualClock`. The vdsm and integration
    tests wait on a real NAS."""
    elapsed = re.compile(r"\b(?:monotonic|perf_counter|current_time)\(\)\s*-")
    helpers = {Path(linear_time.__file__), Path(virtual_clock.__file__), Path(__file__)}
    found = [
        f"{path.relative_to(TESTS)}:{number}"
        for path in sorted(TESTS.rglob("*.py"))
        if path.resolve() not in helpers
        and "vdsm" not in path.relative_to(TESTS).parts
        and "integration" not in path.name
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if elapsed.search(line)
    ]
    assert not found, found
