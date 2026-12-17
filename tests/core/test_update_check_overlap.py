"""The update check overlapping a tool call or a stuck state lock (#787 pre-QA r5, r6)."""

from __future__ import annotations

import asyncio
import contextlib
import gc
import logging
import sys
import threading
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

import pytest

import mcp_synology.server.updates as srv
from mcp_synology.server.updates import UpdateNotifier
from tests.conftest import make_test_config

if TYPE_CHECKING:
    from pathlib import Path


async def test_a_notice_delivered_during_a_check_is_not_queued_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The lifespan check queues a security notice and no tool is called for two days. The
    first call starts a re-check and is handed the old notice before the re-check ends;
    the re-check must count that delivery, or the next call says it again."""
    clock = [1_800_000_000.0]
    monkeypatch.setattr(srv.time, "time", lambda: clock[0])
    notifier = UpdateNotifier(make_test_config(check_for_updates=True, update_notices="all"))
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
        notifier.start_update_check()
        await notifier._bg_task
        assert notifier._update_notice
        clock[0] += 2 * 86400  # client idle two days, then a chat
        # tool call 1
        notifier.recheck_if_stale()
        await asyncio.sleep(0.05)  # the tool's DSM call
        delivered.append(await notifier.take_update_notice())
        gate.set()
        await notifier._bg_task
        # tool call 2, a minute later
        clock[0] += 60
        notifier.recheck_if_stale()
        await asyncio.sleep(0)
        delivered.append(await notifier.take_update_notice())
    assert [bool(d) for d in delivered] == [True, False], "said on two calls a minute apart"


@pytest.mark.skipif(sys.platform == "win32", reason="no flock on Windows: no lock to wait on")
async def test_a_check_stuck_on_the_state_lock_doesnt_pile_up_threads(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """global.yaml.lock held by another process that doesn't let go: a check gives up
    after its timeout but its thread is still waiting, so hourly re-checks must not start more."""
    import fcntl

    import mcp_synology.cli.version as ver

    monkeypatch.setattr(ver, "_global_state_path", lambda: tmp_path / "global.yaml")
    monkeypatch.setattr(ver, "LOCK_WAIT", 600.0)  # longer than any stall of this machine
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
        with (tmp_path / "global.yaml.lock").open("a+") as fh:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            held.set()
            release.wait(30)
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)

    t = threading.Thread(target=holder, daemon=True)
    t.start()
    held.wait()
    notifier = UpdateNotifier(make_test_config(check_for_updates=True))
    notifier.start_update_check()
    await notifier._bg_task
    caplog.set_level(logging.DEBUG, logger="mcp_synology.server")
    for _ in range(6):
        clock[0] += 3601
        await asyncio.sleep(0.3)
        notifier.recheck_if_stale()
        await notifier._bg_task
    busy = ex._work_queue.qsize(), len(ex._threads)
    # Can a tool's to_thread still run?
    try:
        # 5 s: a free executor answers at once; a loaded machine still within it.
        await asyncio.wait_for(asyncio.get_running_loop().getaddrinfo("localhost", 80), 5)
        ok = True
    except TimeoutError:
        ok = False
    release.set()
    # Let the released thread finish while this test's patches (HOME, the state path, the
    # network) are still in place, then shut the executor down (#787 pre-QA r6).
    assert notifier._check_future is not None
    await notifier._check_future
    t.join(5)
    ex.shutdown(wait=True)
    assert ok, f"default executor saturated by checks stuck on the lock: {busy}"
    assert busy[1] <= 1, busy
    assert "Update check skipped: the last one's thread is still running" in caplog.text


async def test_a_check_that_fails_after_its_wait_logs_no_asyncio_error(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The 10 s wait ends, then the check's thread raises (a full disk, say): the error is
    retrieved and logged at DEBUG, never asyncio's "Future exception was never retrieved"
    at ERROR (#787 pre-QA r6)."""
    import gc
    import logging

    real_timeout = asyncio.timeout
    monkeypatch.setattr(srv.asyncio, "timeout", lambda s: real_timeout(0.05))
    go = threading.Event()

    def slow_then_fail() -> tuple[str, bool, dict[str, object]]:
        go.wait(5)
        raise OSError("No space left on device")

    notifier = UpdateNotifier(make_test_config(check_for_updates=True))
    with (
        caplog.at_level(logging.DEBUG),
        patch("mcp_synology.cli.version.refresh_update_check", side_effect=slow_then_fail),
    ):
        notifier.start_update_check()
        await notifier._bg_task
        go.set()
        future = notifier._check_future
        assert future is not None
        while not future.done():
            await asyncio.sleep(0.01)
        await asyncio.sleep(0)  # done callbacks run
        notifier._check_future = None
        del future
        gc.collect()
    assert not [r for r in caplog.records if r.name == "asyncio"], caplog.text
    assert "failed after its wait ended" in caplog.text


async def test_a_security_notice_delivered_is_said_again_a_day_later(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A notice handed over by take_update_notice counts as said only for a check that
    started before the delivery: a check more than a day later queues it again (#787
    pre-QA r6; pins `>= started`)."""
    clock = [1_800_000_000.0]
    monkeypatch.setattr(srv.time, "time", lambda: clock[0])
    notifier = UpdateNotifier(make_test_config(check_for_updates=True, update_notices="all"))

    def refresh() -> tuple[str, bool, dict[str, object]]:
        return (
            "9.9.9",
            True,
            {
                "latest_known_version": "9.9.9",
                "latest_is_security": True,
                "last_version_check": srv._iso(clock[0]),
            },
        )

    said = []
    with (
        patch("mcp_synology.cli.version.refresh_update_check", side_effect=refresh),
        patch("mcp_synology.cli.version.claim_announcement", return_value=True),
    ):
        notifier.start_update_check()
        await notifier._bg_task
        said.append(bool(await notifier.take_update_notice()))
        clock[0] += 86400 + 60
        notifier.recheck_if_stale()
        await notifier._bg_task
        said.append(bool(await notifier.take_update_notice()))
    assert said == [True, True], said


async def test_a_check_canceled_at_shutdown_that_fails_later_logs_no_asyncio_error(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The server shuts down during the check's wait, then the thread raises: no asyncio
    "Future exception was never retrieved" at ERROR either (#787 pre-QA r7)."""
    go = threading.Event()

    def slow_then_fail() -> tuple[str, bool, dict[str, object]]:
        go.wait(5)
        raise OSError("No space left on device")

    notifier = UpdateNotifier(make_test_config(check_for_updates=True))
    with (
        caplog.at_level(logging.DEBUG),
        patch("mcp_synology.cli.version.refresh_update_check", side_effect=slow_then_fail),
    ):
        notifier.start_update_check()
        await asyncio.sleep(0.05)
        notifier.stop()  # the lifespan's teardown
        go.set()
        future = notifier._check_future
        assert future is not None
        while not future.done():
            await asyncio.sleep(0.01)
        await asyncio.sleep(0)
        # Drop every reference, the canceled task's frame included, so the future is
        # collected here, where an unretrieved error would be logged.
        del future, notifier
        gc.collect()
    assert not [r for r in caplog.records if r.name == "asyncio"], caplog.text


async def test_a_notice_of_another_version_delivered_during_a_check_doesnt_count(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A notice delivered while a check runs counts as said only for its own version: a
    newer security release found by that check is still queued (#787 pre-QA r7)."""
    clock = [1_800_000_000.0]
    monkeypatch.setattr(srv.time, "time", lambda: clock[0])
    notifier = UpdateNotifier(make_test_config(check_for_updates=True, update_notices="all"))
    versions = iter(["9.9.8", "9.9.9"])
    gate = threading.Event()
    n = [0]

    def refresh() -> tuple[str, bool, dict[str, object]]:
        n[0] += 1
        if n[0] > 1:
            gate.wait(5)
        version = next(versions)
        state = {
            "latest_known_version": version,
            "latest_is_security": True,
            "last_version_check": srv._iso(clock[0]),
        }
        return version, True, state

    with (
        patch("mcp_synology.cli.version.refresh_update_check", side_effect=refresh),
        patch("mcp_synology.cli.version.claim_announcement", return_value=True),
    ):
        notifier.start_update_check()
        await notifier._bg_task
        clock[0] += 2 * 86400
        notifier.recheck_if_stale()
        await asyncio.sleep(0.05)
        first = await notifier.take_update_notice()  # 9.9.8's, during the 9.9.9 check
        gate.set()
        await notifier._bg_task
        second = await notifier.take_update_notice()
    assert "9.9.8" in first, first
    assert "9.9.9" in second, second


async def test_a_check_that_fails_in_its_wait_logs_it_once(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A check failing inside its 10 s wait is logged once, not also as failing after the
    wait ended (#787 pre-QA r8)."""
    notifier = UpdateNotifier(make_test_config(check_for_updates=True))
    with (
        caplog.at_level(logging.DEBUG, logger="mcp_synology.server"),
        patch("mcp_synology.cli.version.refresh_update_check", side_effect=OSError("disk full")),
    ):
        notifier.start_update_check()
        await notifier._bg_task
        await asyncio.sleep(0)
    assert "Update check failed" in caplog.text
    assert "after its wait ended" not in caplog.text, caplog.text


async def test_the_connection_key_is_worked_out_once_at_startup() -> None:
    """The key reads the file system, so it's worked out when the check starts, not on a
    tool call, and only once (#787 pre-QA r7, r8)."""
    notifier = UpdateNotifier(make_test_config(check_for_updates=True))
    calls: list[int] = []
    real = notifier._work_out_connection_key

    def counted() -> str:
        calls.append(1)
        return real()

    with (
        patch.object(notifier, "_work_out_connection_key", side_effect=counted),
        patch("mcp_synology.cli.version.refresh_update_check", return_value=(None, False, {})),
    ):
        notifier.start_update_check()
        assert calls == [1]  # before any tool call
        await notifier._bg_task
        notifier._connection_key()
        notifier._connection_key()
    assert calls == [1]


@pytest.mark.parametrize("cancel", [False, True], ids=["delivered", "canceled"])
async def test_a_check_finishing_during_a_claim_keeps_its_own_notice(cancel: bool) -> None:
    """An ordinary 9.9.1 notice is being claimed when a check finds security release 9.9.2.
    The 9.9.1 delivery isn't recorded with 9.9.2's fields, and a canceled delivery doesn't
    put the old text over the new notice (#787 pre-QA r9)."""
    notifier = UpdateNotifier(make_test_config(check_for_updates=True, update_notices="all"))
    notifier._update_notice = "ordinary 9.9.1 notice"
    notifier._pending_version, notifier._pending_security, notifier._pending_at = (
        "9.9.1",
        False,
        1.0,
    )
    gate, entered = threading.Event(), threading.Event()

    def claim(_version: str, _connection: str) -> bool:
        entered.set()
        gate.wait(5)
        return True

    state = {
        "latest_is_security": True,
        "latest_known_version": "9.9.2",
        "last_version_check": "2026-11-30T00:00:00+00:00",
    }
    with (
        patch("mcp_synology.cli.version.claim_announcement", side_effect=claim),
        patch("mcp_synology.cli.version.refresh_update_check", return_value=("9.9.2", True, state)),
    ):
        task = asyncio.create_task(notifier.take_update_notice())
        while not entered.is_set():
            await asyncio.sleep(0.01)
        await notifier._update_check_once()  # a check finishing during the claim
        if cancel:
            task.cancel()
        gate.set()
        with contextlib.suppress(asyncio.CancelledError):
            await task
    assert notifier._security_said is None or notifier._security_said[0] != "9.9.1"
    assert notifier._pending_version == "9.9.2"
    assert notifier._update_notice is not None and "9.9.2" in notifier._update_notice


async def test_a_key_that_cant_be_worked_out_doesnt_stop_the_check(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The startup warm-up of the connection's key never stops the server (#787 pre-QA r9)."""
    notifier = UpdateNotifier(make_test_config(check_for_updates=True))
    with (
        caplog.at_level(logging.DEBUG, logger="mcp_synology.server"),
        patch.object(notifier, "_work_out_connection_key", side_effect=ValueError("bad path")),
        patch("mcp_synology.cli.version.refresh_update_check", return_value=(None, False, {})),
    ):
        notifier.start_update_check()
        assert notifier._bg_task is not None
        await notifier._bg_task
    assert "Couldn't work out the connection's key yet" in caplog.text


async def test_an_old_failure_stamp_beside_a_fresh_answer_isnt_a_failure() -> None:
    """0.12.1 and older stamped a failure beside a fresh answer (a forced check offline):
    that state isn't read as failed, so servers don't re-check hourly (#787 pre-QA r9)."""
    import time as real_time

    notifier = UpdateNotifier(make_test_config(check_for_updates=True))
    now = real_time.time()
    state = {
        "last_version_check": srv._iso(now - 2 * 3600),
        "version_check_failed_at": srv._iso(now - 65 * 60),
    }
    with patch("mcp_synology.cli.version.refresh_update_check", return_value=(None, False, state)):
        notifier.start_update_check()
        await notifier._bg_task
    assert notifier._check_failed is False


async def test_a_security_notice_requeued_during_its_claim_is_said_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Security notice 9.9.2, queued a day ago, is being claimed when a due check finds
    9.9.2 again and queues it: it's said once, and timed from its own check (#787 pre-QA
    r10)."""
    clock = [1_800_000_000.0]
    monkeypatch.setattr(srv.time, "time", lambda: clock[0])
    notifier = UpdateNotifier(make_test_config(check_for_updates=True, update_notices="all"))
    notifier._update_notice = "security 9.9.2 notice"
    queued_at = clock[0] - 2 * 86400
    notifier._pending_version, notifier._pending_security = "9.9.2", True
    notifier._pending_at = queued_at
    gate, entered = threading.Event(), threading.Event()

    def claim(_version: str, _connection: str) -> bool:
        entered.set()
        gate.wait(5)
        return True

    state = {
        "latest_is_security": True,
        "latest_known_version": "9.9.2",
        "last_version_check": srv._iso(clock[0]),
    }
    with (
        patch("mcp_synology.cli.version.claim_announcement", side_effect=claim),
        patch("mcp_synology.cli.version.refresh_update_check", return_value=("9.9.2", True, state)),
    ):
        task = asyncio.create_task(notifier.take_update_notice())
        while not entered.is_set():
            await asyncio.sleep(0.01)
        await notifier._update_check_once()  # queues 9.9.2 again, during the claim
        gate.set()
        first = await task
        second = await notifier.take_update_notice()
    assert "9.9.2" in first
    assert second == "", second
    assert notifier._security_said == ("9.9.2", queued_at)


async def test_a_canceled_claim_doesnt_restore_a_notice_another_call_delivered() -> None:
    """Call A is claiming 9.9.2 when a check queues 9.9.2 again; call B delivers that copy;
    then A is canceled. A doesn't put 9.9.2 back for a third call (#787 pre-QA r10)."""
    notifier = UpdateNotifier(make_test_config(check_for_updates=True, update_notices="all"))
    notifier._update_notice = "ordinary 9.9.2 notice"
    notifier._pending_version, notifier._pending_security, notifier._pending_at = (
        "9.9.2",
        False,
        1.0,
    )
    gate, entered = threading.Event(), threading.Event()
    calls = [0]

    def claim(_version: str, _connection: str) -> bool:
        calls[0] += 1
        if calls[0] == 1:  # call A's claim waits
            entered.set()
            gate.wait(5)
        return True

    state = {"latest_known_version": "9.9.2", "last_version_check": "2026-11-30T00:00:00+00:00"}
    with (
        patch("mcp_synology.cli.version.claim_announcement", side_effect=claim),
        patch(
            "mcp_synology.cli.version.refresh_update_check", return_value=("9.9.2", False, state)
        ),
        patch("mcp_synology.cli.version._should_announce", return_value=True),
    ):
        a = asyncio.create_task(notifier.take_update_notice())
        while not entered.is_set():
            await asyncio.sleep(0.01)
        await notifier._update_check_once()  # queues 9.9.2 again
        b = await notifier.take_update_notice()  # call B delivers it
        a.cancel()
        gate.set()
        with contextlib.suppress(asyncio.CancelledError):
            await a
        c = await notifier.take_update_notice()
    assert "9.9.2" in b
    assert c == "", c


def _blocking_claim() -> tuple[threading.Event, threading.Event, Any]:
    """A claim whose first call waits for the gate; later calls answer at once."""
    gate, entered = threading.Event(), threading.Event()
    calls = [0]

    def claim(_version: str, _connection: str) -> bool:
        calls[0] += 1
        if calls[0] == 1:
            entered.set()
            gate.wait(5)
        return True

    return gate, entered, claim


async def test_a_security_notice_being_claimed_isnt_queued_for_another_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Call A is claiming security 9.9.2 when a due check finds it again: the check doesn't
    queue it, so call B can't say it too (#787 pre-QA r11)."""
    clock = [1_800_000_000.0]
    monkeypatch.setattr(srv.time, "time", lambda: clock[0])
    notifier = UpdateNotifier(make_test_config(check_for_updates=True, update_notices="all"))
    notifier._update_notice = "security 9.9.2 notice"
    notifier._pending_version, notifier._pending_security = "9.9.2", True
    notifier._pending_at = clock[0] - 2 * 86400
    gate, entered, claim = _blocking_claim()
    state = {
        "latest_is_security": True,
        "latest_known_version": "9.9.2",
        "last_version_check": srv._iso(clock[0]),
    }
    with (
        patch("mcp_synology.cli.version.claim_announcement", side_effect=claim),
        patch("mcp_synology.cli.version.refresh_update_check", return_value=("9.9.2", True, state)),
    ):
        a = asyncio.create_task(notifier.take_update_notice())
        while not entered.is_set():
            await asyncio.sleep(0.01)
        await notifier._update_check_once()
        b = await notifier.take_update_notice()
        gate.set()
        said_a = await a
    assert "9.9.2" in said_a
    assert b == "", b


async def test_an_older_claim_doesnt_record_over_a_newer_notice(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Call A claims security 9.9.1; a check queues security 9.9.2 and call B says it; then
    A's claim returns. The record stays 9.9.2's, so it isn't said again within the day
    (#787 pre-QA r11)."""
    clock = [1_800_000_000.0]
    monkeypatch.setattr(srv.time, "time", lambda: clock[0])
    notifier = UpdateNotifier(make_test_config(check_for_updates=True, update_notices="all"))
    notifier._update_notice = "security 9.9.1 notice"
    notifier._pending_version, notifier._pending_security = "9.9.1", True
    notifier._pending_at = clock[0] - 86400
    gate, entered, claim = _blocking_claim()
    state = {
        "latest_is_security": True,
        "latest_known_version": "9.9.2",
        "last_version_check": srv._iso(clock[0]),
    }
    with (
        patch("mcp_synology.cli.version.claim_announcement", side_effect=claim),
        patch("mcp_synology.cli.version.refresh_update_check", return_value=("9.9.2", True, state)),
    ):
        a = asyncio.create_task(notifier.take_update_notice())
        while not entered.is_set():
            await asyncio.sleep(0.01)
        await notifier._update_check_once()  # queues 9.9.2
        b = await notifier.take_update_notice()
        gate.set()
        await a
    assert "9.9.2" in b
    assert notifier._security_said is not None and notifier._security_said[0] == "9.9.2"


async def test_a_check_failing_as_its_wait_is_canceled_logs_no_asyncio_error(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The check's thread fails in the same loop turn the server's shutdown cancels the wait:
    the error is still retrieved, so asyncio logs nothing at ERROR (#787 CI fix's review)."""
    loop = asyncio.get_running_loop()
    future: asyncio.Future[Any] = loop.create_future()
    held = [future]  # cleared before collecting, so the patch doesn't keep it alive
    monkeypatch.setattr(loop, "run_in_executor", lambda _executor, _fn: held[0])
    notifier = UpdateNotifier(make_test_config(check_for_updates=True))
    with caplog.at_level(logging.DEBUG):
        notifier.start_update_check()
        for _ in range(5):
            await asyncio.sleep(0)
        task = notifier._bg_task
        assert task is not None and not task.done()
        future.set_exception(OSError("No space left on device"))
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        await asyncio.sleep(0)
        notifier._check_future = None
        held.clear()
        del future, task, notifier
        gc.collect()
    assert not [r for r in caplog.records if r.name == "asyncio"], caplog.text
