"""One growth guard for code that must take linear time (#546, #920)."""

from __future__ import annotations

import gc
import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

LIMIT = 8.0  # halfway, as a factor, between linear's 4x and quadratic's 16x (a linear case can
# measure over 4x: one long URI in `redact_uri_list` grows over 5x at its sizes)
MIN_ROUNDS = 3
MAX_ROUNDS = 12
MAX_CPU = 30.0  # seconds: quadratic code is slow, so it fails without all the rounds


def cpu_time(run: Callable[[], object]) -> float:
    """This process's CPU time for one ``run``, with the garbage collector off: the larger
    input allocates more, so it would also pay for more collections."""
    gc.collect()
    was_on = gc.isenabled()
    gc.disable()
    try:
        started = time.process_time()
        run()
        return time.process_time() - started
    finally:
        if was_on:
            gc.enable()


def assert_linear(small: Callable[[], object], large: Callable[[], object]) -> None:
    """``large``, the same work on four times the input, takes under ``LIMIT`` times as long
    as ``small``.

    Each size's time is its least over the rounds, the sizes taken in turn: load can only make
    a run slower. At least ``MIN_ROUNDS``, so one slow small run can't let quadratic code
    through; then more, up to ``MAX_ROUNDS``, only while the ratio is over the limit and
    ``MAX_CPU`` isn't spent. Linear
    code gets under it at the first quiet moment (a shared CI runner took best-of-three past
    8x); quadratic code stays at 16x however often it's timed. No fixed allowance is added
    (#865), so the small run should take 10 ms or more."""
    least_small = least_large = float("inf")
    spent = 0.0
    for round_ in range(1, MAX_ROUNDS + 1):
        took_small, took_large = cpu_time(small), cpu_time(large)
        least_small, least_large = min(least_small, took_small), min(least_large, took_large)
        spent += took_small + took_large
        if round_ < MIN_ROUNDS:
            continue
        if least_large < LIMIT * least_small:
            return
        if spent > MAX_CPU:
            break
    raise AssertionError(
        f"4x the input took {least_large:.3f} s against {least_small:.3f} s: "
        f"{least_large / least_small:.1f}x, limit {LIMIT:.0f}x (CPU time, best of {round_})"
    )
