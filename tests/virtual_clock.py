"""A simulated clock for tests of time limits (#546): waits take no real time, and nothing the
machine is busy with counts."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

import anyio.to_thread

if TYPE_CHECKING:
    import pytest


class VirtualClock:
    """Runs the current event loop on simulated time: when nothing is ready to run, the clock
    jumps to the next timer instead of waiting for it. ``now`` is the time the loop's timers
    use; a module that reads ``time.monotonic`` gets it through ``patch_module``.

    For tests whose only waits are the loop's own timers (``asyncio.sleep``, anyio's cancel
    scopes). Real I/O or a thread would look like nothing to wait for, and the clock would jump
    past a time limit while it ran: so work handed to anyio's worker threads (the keyring's,
    #973, and a transfer's disk work) runs inline, on the loop, which is fine for a fake keyring
    and a local disk that answer at once."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._monkeypatch = monkeypatch
        loop: Any = asyncio.get_running_loop()
        self._now: float = loop.time()  # so a timer set earlier keeps its delay
        select = loop._selector.select

        def jump(timeout: float | None = None) -> Any:
            if timeout is None:  # no timer: only a real event can wake the loop
                return select(None)
            events = select(0)
            if not events and timeout > 0:
                self._now += timeout
            return events

        async def inline(func: Any, *args: Any, **_options: Any) -> Any:
            return func(*args)

        monkeypatch.setattr(loop, "time", self.now)
        monkeypatch.setattr(loop._selector, "select", jump)
        monkeypatch.setattr(anyio.to_thread, "run_sync", inline)

    def now(self) -> float:
        return self._now

    def patch_module(self, module: Any) -> None:
        """Gives ``module``'s ``time.monotonic()`` this clock; its other ``time`` functions stay."""
        real = module.time
        clock = self

        class _Time:
            monotonic = staticmethod(clock.now)

            def __getattr__(self, name: str) -> Any:
                return getattr(real, name)

        self._monkeypatch.setattr(module, "time", _Time())
