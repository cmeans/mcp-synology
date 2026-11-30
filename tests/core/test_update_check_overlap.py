"""The update check overlapping a tool call or a stuck state lock (#787 pre-QA r5)."""

from __future__ import annotations

import asyncio
import threading
from typing import TYPE_CHECKING
from unittest.mock import patch

import mcp_synology.server as srv
from mcp_synology.server import SharedClientManager
from tests.conftest import make_test_config

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


async def test_a_notice_delivered_during_a_check_is_not_queued_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The lifespan check queues a security notice and no tool is called for two days. The
    first call starts a re-check and is handed the old notice before the re-check ends;
    the re-check must count that delivery, or the next call says it again."""
    clock = [1_800_000_000.0]
    monkeypatch.setattr(srv.time, "time", lambda: clock[0])
    manager = SharedClientManager(make_test_config(check_for_updates=True, update_notices="all"))
    gate = threading.Event()
    n = [0]

    def fake_refresh() -> tuple[str, bool, dict[str, object]]:
        n[0] += 1
        if n[0] > 1:
            gate.wait(5)  # PyPI round trip slower than the tool's DSM call
        return (
            "9.9.9",
            True,
            {
                "latest_known_version": "9.9.9",
                "latest_is_security": True,
                "last_version_check": srv._iso(clock[0]),
            },
        )

    delivered: list[object] = []
    with (
        patch("mcp_synology.cli.version.refresh_update_check", side_effect=fake_refresh),
        patch("mcp_synology.cli.version.claim_announcement", return_value=True),
    ):
        manager.start_update_check()
        await manager._bg_task
        assert manager._update_notice
        clock[0] += 2 * 86400  # client idle two days, then a chat
        # tool call 1
        manager.recheck_if_stale()
        await asyncio.sleep(0.05)  # the tool's DSM call
        delivered.append(await manager.take_update_notice())
        gate.set()
        await manager._bg_task
        # tool call 2, a minute later
        clock[0] += 60
        manager.recheck_if_stale()
        await asyncio.sleep(0)
        delivered.append(await manager.take_update_notice())
    assert [bool(d) for d in delivered] == [True, False], "said on two calls a minute apart"


async def test_a_check_stuck_on_the_state_lock_doesnt_pile_up_threads(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """global.yaml.lock held by another process that never lets go: a check gives up after
    its timeout but its thread stays blocked, so hourly re-checks must not start more."""
    import fcntl

    import mcp_synology.cli.version as ver

    monkeypatch.setattr(ver, "_global_state_path", lambda: tmp_path / "global.yaml")
    clock = [1_800_000_000.0]
    monkeypatch.setattr(srv.time, "time", lambda: clock[0])
    import concurrent.futures as cf

    ex = cf.ThreadPoolExecutor(max_workers=4)
    asyncio.get_running_loop().set_default_executor(ex)

    real_timeout = asyncio.timeout
    monkeypatch.setattr(srv.asyncio, "timeout", lambda s: real_timeout(0.2))
    # Another process holds the lock: emulate with a separate fd in a thread-owned flock.
    held = threading.Event()
    release = threading.Event()

    def holder() -> None:
        fh = (tmp_path / "global.yaml.lock").open("a+")
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        held.set()
        release.wait(30)
        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)

    t = threading.Thread(target=holder, daemon=True)
    t.start()
    held.wait()
    manager = SharedClientManager(make_test_config(check_for_updates=True))
    manager.start_update_check()
    await manager._bg_task
    for _ in range(6):
        clock[0] += 3601
        await asyncio.sleep(0.3)
        manager.recheck_if_stale()
        await manager._bg_task
    busy = ex._work_queue.qsize(), len(ex._threads)
    # Can a tool's to_thread still run?
    try:
        await asyncio.wait_for(asyncio.get_running_loop().getaddrinfo("localhost", 80), 1)
        ok = True
    except TimeoutError:
        ok = False
    release.set()
    assert ok, f"default executor saturated by checks stuck on the lock: {busy}"
    assert busy[1] <= 1, busy
