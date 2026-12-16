"""Tests for server/updates.py: the background update check and the notice it hands over."""

from __future__ import annotations

import asyncio
import logging
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from mcp.client import Client

from mcp_synology.server import create_server
from mcp_synology.server.manager import SharedClientManager
from mcp_synology.server.protocol import _SynologyServer
from mcp_synology.server.replies import REPLY_LABEL
from mcp_synology.server.updates import UpdateNotifier
from tests.conftest import make_test_config
from tests.core.test_server import _reply


class TestUpdateNotifier:
    async def test_take_update_notice_once_and_claims_it(self) -> None:
        notifier = UpdateNotifier(make_test_config())
        notifier._update_notice, notifier._pending_version = "Update!", "9.9.9"
        with patch("mcp_synology.cli.version.claim_announcement", return_value=True) as claim:
            assert await notifier.take_update_notice() == "\n\n---\nUpdate!"
            assert await notifier.take_update_notice() == ""
        claim.assert_called_once_with("9.9.9", notifier._connection_key())
        assert notifier._security_said is None  # an ordinary release isn't a security notice

    def test_the_connection_is_its_config_file(self, tmp_path: Path) -> None:
        # #785: configs for one account at different permission tiers share an instance_id
        # (it names the keyring entry), so the key is the config file, not instance_id.
        admin, read = (make_test_config(instance_id="seska") for _ in range(2))
        admin._source_path = tmp_path / "admin.yaml"
        read._source_path = tmp_path / "read.yaml"
        keys = {UpdateNotifier(c)._connection_key() for c in (admin, read)}
        base = tmp_path.resolve()
        assert keys == {f"{base / 'admin.yaml'}#seska", f"{base / 'read.yaml'}#seska"}
        # One file reached through `..` or a symbolic link is one connection (pre-QA r6).
        (tmp_path / "real").mkdir()
        (tmp_path / "x").mkdir()  # a `..` spelling a config could really be opened by
        (tmp_path / "real" / "s.yaml").write_text("")
        (tmp_path / "link").symlink_to(tmp_path / "real")
        spellings = (tmp_path / "real" / "s.yaml", tmp_path / "x" / ".." / "link" / "s.yaml")
        same = set()
        for spelling in spellings:
            config = make_test_config(instance_id="seska")
            config._source_path = spelling
            same.add(UpdateNotifier(config)._connection_key())
        assert len(same) == 1, same
        # A pipe (`--config <(...)`) keeps its spelling: resolving /dev/fd/N gives a new
        # /proc/<pid>/fd/pipe:[...] each launch (pre-QA r7).
        import os

        fifo = tmp_path / "pipe.yaml"
        os.mkfifo(fifo)
        piped = make_test_config(instance_id="seska")
        piped._source_path = tmp_path / "link" / ".." / "pipe.yaml"
        assert UpdateNotifier(piped)._connection_key() == (
            f"{(tmp_path / 'link' / '..' / 'pipe.yaml').absolute()}#seska"
        )
        # One file told apart by SYNOLOGY_INSTANCE_ID (pre-QA r3): two connections.
        home, office = (make_test_config(instance_id=i) for i in ("home", "office"))
        home._source_path = office._source_path = tmp_path / "shared.yaml"
        assert UpdateNotifier(home)._connection_key() != (UpdateNotifier(office)._connection_key())
        # Environment variables only: instance_id and the alias.
        env_only = make_test_config(instance_id="seska", alias="Seska-RO")
        assert UpdateNotifier(env_only)._connection_key() == "seska/Seska-RO"

    async def test_two_processes_of_one_connection_announce_once(self) -> None:
        # Each process's check queues it; the first to deliver claims it (#314).
        first, second = (UpdateNotifier(make_test_config()) for _ in range(2))
        for m in (first, second):
            m._update_notice, m._pending_version = "Update!", "9.9.9"
        assert await first.take_update_notice() == "\n\n---\nUpdate!"
        assert await second.take_update_notice() == ""

    async def test_each_connection_announces_its_own_week(self, tmp_path: Path) -> None:
        # #785: the weekly claim was per install, so one connection silenced the others,
        # even two configs sharing an instance_id.
        notifiers = []
        for name in ("Seska-CMeans", "test-read"):
            config = make_test_config(instance_id="seska-cmeans", alias=name)
            config._source_path = tmp_path / f"{name}.yaml"
            notifiers.append(UpdateNotifier(config))
        for m in notifiers:
            m._update_notice, m._pending_version = "Update!", "9.9.9"
        for m in notifiers:
            assert await m.take_update_notice() == "\n\n---\nUpdate!"

    async def test_a_stale_check_runs_again_on_a_tool_call(self) -> None:
        # #785: one check per process, and a client keeps the process for days.
        calls = 0

        async def _count(self: UpdateNotifier) -> None:
            nonlocal calls
            calls += 1
            self._check_failed = False

        notifier = UpdateNotifier(make_test_config(check_for_updates=True))
        with patch.object(UpdateNotifier, "_update_check_once", _count):
            notifier.recheck_if_stale()  # before the lifespan's check: nothing
            assert notifier._bg_task is None
            notifier.start_update_check()
            assert notifier._bg_task is not None
            await notifier._bg_task
            notifier.recheck_if_stale()  # finished, but less than a day ago
            await asyncio.sleep(0)
            assert calls == 1
            assert notifier._check_finished is not None
            notifier._check_finished -= 86400 - 60  # a minute short of a day
            notifier.recheck_if_stale()
            await asyncio.sleep(0)
            assert calls == 1
            notifier._check_finished -= 60
            notifier.recheck_if_stale()
            assert notifier._bg_task is not None
            await notifier._bg_task
            assert calls == 2
            notifier.recheck_if_stale()  # just ran again
            await asyncio.sleep(0)
            assert calls == 2

    async def test_a_failed_check_is_tried_again_after_an_hour(self) -> None:
        # #785 pre-QA: PyPI unreachable at startup (a client launched before the network)
        # waited a whole day; the state file allows an hourly retry.
        calls = 0

        async def _fail(self: UpdateNotifier) -> None:
            nonlocal calls
            calls += 1
            self._check_failed = True

        notifier = UpdateNotifier(make_test_config(check_for_updates=True))
        with patch.object(UpdateNotifier, "_update_check_once", _fail):
            notifier.start_update_check()
            assert notifier._bg_task is not None
            await notifier._bg_task
            assert notifier._check_finished is not None
            notifier._check_finished -= 3599
            notifier.recheck_if_stale()
            await asyncio.sleep(0)
            assert calls == 1
            notifier._check_finished -= 1
            notifier.recheck_if_stale()
            await notifier._bg_task
            assert calls == 2

    async def test_a_check_that_raises_counts_as_failed(self) -> None:
        notifier = UpdateNotifier(make_test_config(check_for_updates=True))
        with patch(
            "mcp_synology.cli.version.refresh_update_check", side_effect=OSError("no network")
        ):
            await notifier._bg_update_check()
        assert notifier._check_failed is True
        assert notifier._check_finished is not None

    async def test_a_running_check_is_not_started_twice(self) -> None:
        gate = asyncio.Event()

        async def _wait(self: UpdateNotifier) -> None:
            await gate.wait()

        notifier = UpdateNotifier(make_test_config(check_for_updates=True))
        with patch.object(UpdateNotifier, "_update_check_once", _wait):
            notifier.start_update_check()
            task = notifier._bg_task
            notifier._check_finished = 0.0  # as if a check finished long ago
            notifier.recheck_if_stale()
            assert notifier._bg_task is task
            gate.set()
            assert task is not None
            await task

    async def test_a_failing_recheck_never_fails_the_tool(self) -> None:
        # #785 pre-QA: the guard around recheck_if_stale had no test.
        with patch.object(UpdateNotifier, "recheck_if_stale", side_effect=RuntimeError("boom")):
            server = create_server(make_test_config(check_for_updates=False))
            async with Client(server) as client:
                result = await client.call_tool("list_shares", {})
        text = " ".join(getattr(c, "text", "") for c in result.content)
        assert "boom" not in text

    async def test_no_recheck_when_the_check_is_off(self) -> None:
        notifier = UpdateNotifier(make_test_config(check_for_updates=False))
        notifier.start_update_check()
        notifier.recheck_if_stale()
        assert notifier._bg_task is None

    async def test_a_tool_call_rechecks_a_stale_check(self) -> None:
        with patch.object(UpdateNotifier, "recheck_if_stale") as recheck:
            server = create_server(make_test_config(check_for_updates=False))
            async with Client(server) as client:
                await client.call_tool("get_system_info", {})
        recheck.assert_called()

    async def test_take_update_notice_without_one(self) -> None:
        assert await UpdateNotifier(make_test_config()).take_update_notice() == ""

    async def test_start_update_check_once_and_only_when_enabled(self) -> None:
        async def _no_op() -> None:
            return None

        off = UpdateNotifier(make_test_config(check_for_updates=False))
        off.start_update_check()
        assert off._bg_task is None
        on = UpdateNotifier(make_test_config(check_for_updates=True))
        with patch.object(UpdateNotifier, "_bg_update_check", side_effect=_no_op):
            on.start_update_check()
            task = on._bg_task
            on.start_update_check()
            assert on._bg_task is task
            assert task is not None
            await task

    async def test_a_running_check_is_canceled_when_the_server_stops(self) -> None:
        tasks: list[asyncio.Task[None]] = []

        async def forever(self: UpdateNotifier) -> None:
            assert self._bg_task is not None
            tasks.append(self._bg_task)
            await asyncio.sleep(60)

        server = create_server(make_test_config(check_for_updates=True))
        with patch.object(UpdateNotifier, "_update_check_once", forever):
            async with Client(server):
                await asyncio.sleep(0)
        await asyncio.sleep(0)
        assert [t.cancelled() for t in tasks] == [True]

    async def test_the_check_stops_before_dsms_session_is_closed(self) -> None:
        """Logging out of DSM can take its 5 s, or fail: the check must be gone by then."""
        order: list[str] = []

        async def aclose(self: SharedClientManager) -> None:
            order.append("aclose")

        with (
            patch.object(UpdateNotifier, "stop", lambda self: order.append("stop")),
            patch.object(SharedClientManager, "aclose", aclose),
        ):
            async with Client(create_server(make_test_config())):
                pass
        assert order == ["stop", "aclose"]

    def test_stop_without_a_check_does_nothing(self) -> None:
        UpdateNotifier(make_test_config()).stop()

    async def test_bg_update_check_with_newer_version(self) -> None:
        config = make_test_config(check_for_updates=True)
        notifier = UpdateNotifier(config)

        with (
            patch(
                "mcp_synology.cli.version.refresh_update_check",
                return_value=("9.9.9", False, {}),
            ),
        ):
            await notifier._bg_update_check()
        assert notifier._update_notice is not None
        assert "9.9.9" in notifier._update_notice
        assert notifier._pending_version == "9.9.9"

    async def test_bg_update_check_logs_a_warning(self, caplog: pytest.LogCaptureFixture) -> None:
        notifier = UpdateNotifier(make_test_config(check_for_updates=True))
        state = {"latest_is_security": True}
        caplog.set_level(logging.WARNING, logger="mcp_synology.server")
        with (
            patch(
                "mcp_synology.cli.version.refresh_update_check",
                return_value=("9.9.9", bool(state.get("latest_is_security")), state),
            ),
        ):
            await notifier._bg_update_check()
        assert "mcp-synology 9.9.9 is available, a security release" in caplog.text
        assert notifier._update_notice is not None
        assert notifier._update_notice.startswith("A security release of mcp-synology")

    @pytest.mark.parametrize(
        ("recorded", "security", "announced_here"),
        [
            # An ordinary release announced within the week, by any process of this
            # connection (#785).
            (True, False, None),
            # A security release this process already announced (in its instructions).
            (False, True, "9.9.9"),
        ],
    )
    async def test_bg_update_check_holds_back_an_announced_version(
        self, recorded: bool, security: bool, announced_here: str | None
    ) -> None:
        notifier = UpdateNotifier(make_test_config(check_for_updates=True))
        if announced_here:
            notifier._security_said = (announced_here, time.time())
        state: dict[str, Any] = {}
        if recorded:
            key = f"{sys.prefix}#{notifier._connection_key()}"
            state["announced"] = {key: {"version": "9.9.9", "at": "2999-01-01T00:00:00+00:00"}}
        if security:
            state.update(latest_known_version="9.9.9", latest_is_security=True)
        with (
            patch(
                "mcp_synology.cli.version.refresh_update_check",
                return_value=("9.9.9", bool(state.get("latest_is_security")), state),
            ),
        ):
            await notifier._bg_update_check()
        assert notifier._update_notice is None

    async def test_a_long_running_process_repeats_an_ordinary_release_weekly(self) -> None:
        # #785 pre-QA: "once a week per connection" held only across restarts; one process
        # announced a version once and never again.
        notifier = UpdateNotifier(make_test_config(check_for_updates=True))
        key = f"{sys.prefix}#{notifier._connection_key()}"  # this process said it a week ago
        state = {"announced": {key: {"version": "9.9.9", "at": "2000-01-01T00:00:00+00:00"}}}
        with patch(
            "mcp_synology.cli.version.refresh_update_check",
            return_value=("9.9.9", False, state),
        ):
            await notifier._bg_update_check()
        assert notifier._update_notice is not None

    async def test_a_security_release_first_said_as_ordinary_is_said_again(self) -> None:
        # #785 pre-QA r2: GitHub hadn't confirmed it at the first check, so it went out as
        # "A new version"; a later check that learns it's a security release says so.
        notifier = UpdateNotifier(make_test_config(check_for_updates=True))
        notifier._update_notice, notifier._pending_version = "New!", "9.9.9"
        with patch("mcp_synology.cli.version.claim_announcement", return_value=True):
            await notifier.take_update_notice()
        state = {"latest_known_version": "9.9.9", "latest_is_security": True}
        with patch(
            "mcp_synology.cli.version.refresh_update_check",
            return_value=("9.9.9", True, state),
        ):
            await notifier._bg_update_check()
        assert notifier._update_notice is not None
        assert notifier._update_notice.startswith("A security release")

    async def test_a_security_release_repeats_daily_in_a_long_running_process(self) -> None:
        notifier = UpdateNotifier(make_test_config(check_for_updates=True))
        state = {"latest_known_version": "9.9.9", "latest_is_security": True}
        notifier._security_said = ("9.9.9", time.time() - 86400 + 60)  # under a day ago
        with patch(
            "mcp_synology.cli.version.refresh_update_check",
            return_value=("9.9.9", True, state),
        ):
            await notifier._bg_update_check()
            assert notifier._update_notice is None
            notifier._security_said = ("9.9.9", time.time() - 86400)
            await notifier._bg_update_check()
        assert notifier._update_notice is not None

    @pytest.mark.parametrize(("failed_at", "failed"), [(None, False), ("2026-11-30T00:00", True)])
    async def test_the_check_reads_whether_pypi_answered(
        self, failed_at: str | None, failed: bool
    ) -> None:
        # #785 pre-QA r2: the real failure detection, not a patched one.
        state: dict[str, Any] = {"last_version_check": "2026-11-29T12:00:00+00:00"}
        if failed_at:
            state["version_check_failed_at"] = failed_at
        notifier = UpdateNotifier(make_test_config(check_for_updates=True))
        with patch(
            "mcp_synology.cli.version.refresh_update_check", return_value=(None, False, state)
        ):
            await notifier._bg_update_check()
        assert notifier._check_failed is failed
        assert (
            notifier._pypi_checked
            == datetime.fromisoformat("2026-11-29T12:00:00+00:00").timestamp()
        )

    async def test_a_day_after_pypi_last_answered_rechecks_early(self) -> None:
        # #785 pre-QA r2: another process asked PyPI 23 h before this one's check, which
        # read the cache; waiting a day from this one's check left it ~2 days behind.
        notifier = UpdateNotifier(make_test_config(check_for_updates=True))
        calls = 0

        async def _count(self: UpdateNotifier) -> None:
            nonlocal calls
            calls += 1
            self._check_failed = False

        with patch.object(UpdateNotifier, "_update_check_once", _count):
            notifier.start_update_check()
            assert notifier._bg_task is not None
            await notifier._bg_task
            assert notifier._check_finished is not None
            notifier._check_finished -= 3600  # this process checked an hour ago
            notifier._pypi_checked = time.time() - 86400  # PyPI last answered a day ago
            notifier.recheck_if_stale()
            await notifier._bg_task
        assert calls == 2

    def test_a_relative_config_path_is_made_absolute(self, tmp_path: Path) -> None:
        config = make_test_config()
        config._source_path = Path("synology.yaml")
        key = UpdateNotifier(config)._connection_key()
        assert key == f"{Path('synology.yaml').absolute()}#test"

    async def test_a_security_release_is_timed_from_its_check_not_its_delivery(self) -> None:
        # #785 pre-QA r3: a late first tool call pushed the "said" time past the next
        # day's check, which then stayed silent, and the release skipped a day.
        notifier = UpdateNotifier(make_test_config(check_for_updates=True))
        state = {"latest_known_version": "9.9.9", "latest_is_security": True}
        with patch(
            "mcp_synology.cli.version.refresh_update_check",
            return_value=("9.9.9", True, state),
        ):
            await notifier._bg_update_check()
            queued_at = notifier._pending_at
            with patch("mcp_synology.cli.version.claim_announcement", return_value=True):
                await notifier.take_update_notice()  # delivered later than it was queued
        said = notifier._security_said
        assert said is not None and said[1] == queued_at

    async def test_a_security_notice_on_a_result_holds_back_the_hourly_retry(self) -> None:
        # #785 pre-QA r3 (a surviving mutant): with the security flag not kept, a security
        # notice delivered on a result didn't count, and a failed check an hour later
        # (the cache still saying security) announced it again.
        notifier = UpdateNotifier(make_test_config(check_for_updates=True))
        state: dict[str, Any] = {"latest_known_version": "9.9.9", "latest_is_security": True}
        with patch(
            "mcp_synology.cli.version.refresh_update_check",
            return_value=("9.9.9", True, state),
        ):
            await notifier._bg_update_check()
            with patch("mcp_synology.cli.version.claim_announcement", return_value=True):
                assert await notifier.take_update_notice()
            state["version_check_failed_at"] = "2026-11-30T00:00:00+00:00"
            await notifier._bg_update_check()
        assert notifier._update_notice is None

    def test_the_next_check_comes_a_day_after_the_last_security_notice(self) -> None:
        # #785 pre-QA r4: another process refreshed the cache 12 h before this one's check,
        # so the re-check came 12 h after the notice and held it back; the next waited a
        # whole day more (a 36 h gap).
        notifier = UpdateNotifier(make_test_config(check_for_updates=True))
        now = time.time()
        notifier._check_finished = now - 12 * 3600
        notifier._pypi_checked = now - 24 * 3600 - 60  # already due, but too early to repeat
        notifier._security_said = ("9.9.9", now - 12 * 3600)
        assert notifier._next_check_at(86400) <= now  # due now
        # The early check ran, asked PyPI (a fresh stamp) and held the notice back: the
        # next check comes a day after the notice, not a day after this check.
        notifier._check_finished = notifier._pypi_checked = now
        assert notifier._next_check_at(86400) == pytest.approx(now + 12 * 3600)

    async def test_a_stale_security_notice_doesnt_make_every_call_check(self) -> None:
        # QA r1: security 9.9.9 said, then an ordinary 10.0.0 two days later; the old
        # notice's "a day after" was in the past, so every tool call started a check.
        calls = 0

        async def _check(self: UpdateNotifier) -> None:
            nonlocal calls
            calls += 1
            self._check_failed = False
            self._pypi_checked = time.time()

        notifier = UpdateNotifier(make_test_config(check_for_updates=True))
        notifier._security_said = ("9.9.9", time.time() - 2 * 86400)
        with patch.object(UpdateNotifier, "_update_check_once", _check):
            notifier.start_update_check()
            assert notifier._bg_task is not None
            await notifier._bg_task
            for _ in range(10):
                notifier.recheck_if_stale()
                await asyncio.sleep(0)
            assert notifier._bg_task is not None
            await notifier._bg_task
        assert calls == 1
        assert notifier._check_finished is not None
        assert notifier._next_check_at(86400) == pytest.approx(notifier._check_finished + 86400)

    async def test_a_clock_set_back_does_not_hold_a_security_notice(self) -> None:
        notifier = UpdateNotifier(make_test_config(check_for_updates=True))
        notifier._security_said = ("9.9.9", time.time() + 30 * 86400)  # "said" in the future
        state = {"latest_known_version": "9.9.9", "latest_is_security": True}
        with patch(
            "mcp_synology.cli.version.refresh_update_check",
            return_value=("9.9.9", True, state),
        ):
            await notifier._bg_update_check()
        assert notifier._update_notice is not None

    async def test_any_exception_in_the_check_is_logged_not_left(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        # #785 pre-QA r4: one left unretrieved in a replaced task logs an ERROR hourly.
        notifier = UpdateNotifier(make_test_config(check_for_updates=True))
        caplog.set_level(logging.DEBUG, logger="mcp_synology.server")
        with patch(
            "mcp_synology.cli.version.refresh_update_check", side_effect=RuntimeError("odd")
        ):
            notifier.start_update_check()
            assert notifier._bg_task is not None
            await notifier._bg_task
        assert notifier._bg_task.exception() is None
        assert "Update check failed" in caplog.text

    async def test_the_debug_line_names_the_next_check(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        notifier = UpdateNotifier(make_test_config(check_for_updates=True))
        state = {"last_version_check": "2026-11-29T12:00:00+00:00"}
        caplog.set_level(logging.DEBUG, logger="mcp_synology.server")
        with patch(
            "mcp_synology.cli.version.refresh_update_check", return_value=(None, False, state)
        ):
            await notifier._bg_update_check()
        # A day after PyPI's last answer comes before a day after this check.
        assert "next check on a tool call from 2026-11-30T12:00:00+00:00" in caplog.text

    def test_a_corrupt_timestamp_reads_as_unknown(self) -> None:
        from mcp_synology.server.updates import _iso

        assert _iso(253402351199 + 86400) == "unknown"

    async def test_a_clock_set_back_does_not_stop_rechecks(self) -> None:
        calls = 0

        async def _count(self: UpdateNotifier) -> None:
            nonlocal calls
            calls += 1
            self._check_failed = False

        notifier = UpdateNotifier(make_test_config(check_for_updates=True))
        with patch.object(UpdateNotifier, "_update_check_once", _count):
            notifier.start_update_check()
            assert notifier._bg_task is not None
            await notifier._bg_task
            assert notifier._check_finished is not None
            notifier._check_finished += 86400 * 30  # the clock has since gone back a month
            notifier.recheck_if_stale()
            await notifier._bg_task
        assert calls == 2

    async def test_another_connections_announcement_does_not_hold_this_one_back(self) -> None:
        # #785: the record of another connection on the install (or an older per-install
        # record) leaves this connection's weekly notice alone.
        state = {
            "announced": {
                key: {"version": "9.9.9", "at": "2999-01-01T00:00:00+00:00"}
                for key in (f"{sys.prefix}#office", sys.prefix)
            }
        }
        notifier = UpdateNotifier(make_test_config(check_for_updates=True))
        with patch(
            "mcp_synology.cli.version.refresh_update_check",
            return_value=("9.9.9", False, state),
        ):
            await notifier._bg_update_check()
        assert notifier._update_notice is not None

    async def test_server_lifespan_starts_the_update_check(self) -> None:
        with patch.object(UpdateNotifier, "start_update_check") as start:
            server = create_server(make_test_config(check_for_updates=False))
            start.assert_not_called()
            async with Client(server):
                start.assert_called_once()

    async def test_bg_update_check_no_update(self) -> None:
        config = make_test_config(check_for_updates=True)
        notifier = UpdateNotifier(config)
        with (
            patch(
                "mcp_synology.cli.version.refresh_update_check",
                return_value=(None, False, {}),
            ),
        ):
            await notifier._bg_update_check()
        assert notifier._update_notice is None

    async def test_bg_update_check_swallows_errors(self, caplog: pytest.LogCaptureFixture) -> None:
        """OSError/ValueError/KeyError during update check must not raise,
        AND the actual exception must be logged at DEBUG with exc_info so
        `SYNOLOGY_LOG_LEVEL=debug` surfaces the cause (closes #39, half 1).
        """
        import logging

        config = make_test_config(check_for_updates=True)
        notifier = UpdateNotifier(config)
        with (
            patch(
                "mcp_synology.cli.version.refresh_update_check", side_effect=OSError("disk full")
            ),
            caplog.at_level(logging.DEBUG, logger="mcp_synology.server"),
        ):
            await notifier._bg_update_check()  # must not raise
        assert notifier._update_notice is None
        # The actual exception is logged at DEBUG with exc_info — pre-#39
        # this branch was a bare `pass` and left no breadcrumb.
        matching = [
            r
            for r in caplog.records
            if r.levelname == "DEBUG" and "Update check failed" in r.getMessage()
        ]
        assert matching, (
            f"expected DEBUG log on update-check failure, got: "
            f"{[r.getMessage() for r in caplog.records]}"
        )
        assert matching[0].exc_info is not None, (
            "expected exc_info traceback on the update-check failure log"
        )

    async def test_bg_update_check_timeout_logged_and_swallowed(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A stuck executor task is bounded by asyncio.timeout(10); the
        coroutine returns normally with a DEBUG log noting the timeout.
        Closes #39 (half 2). Pre-fix, an executor that hung after the
        urlopen 5s socket timeout (e.g. pathological YAML parsing, slow
        disk) would keep this coroutine alive indefinitely.
        """
        import logging

        config = make_test_config(check_for_updates=True)
        notifier = UpdateNotifier(config)

        # Simulate a hung executor by patching asyncio.timeout to raise
        # TimeoutError immediately (the inner await still runs but the
        # context manager is what enforces the bound; raising on enter
        # exercises the same except-arm a real timeout would).
        async def _slow_check(*args: object, **kwargs: object) -> None:
            # Use a sleep longer than the 10s timeout. We patch
            # asyncio.timeout to use a tiny window so this test is fast.
            await asyncio.sleep(5)

        # Patch the inner executor call to a slow coroutine, AND tighten
        # the timeout window to make the test fast. Easier path: patch
        # `loop.run_in_executor` to return a never-completing future and
        # reduce the timeout to ~0.05s so the test completes quickly.
        original_timeout = asyncio.timeout

        def _quick_timeout(_seconds: float) -> Any:
            # Force a tight 50ms window regardless of caller's argument so
            # the test isn't waiting 10s of real time.
            return original_timeout(0.05)

        async def _stuck_executor(*args: object, **kwargs: object) -> str:
            await asyncio.sleep(5)
            return "9.9.9"

        async def _stub_run_in_executor(*args: object, **kwargs: object) -> str:
            return await _stuck_executor()

        with (
            patch("asyncio.timeout", side_effect=_quick_timeout),
            patch.object(
                asyncio.get_event_loop(),
                "run_in_executor",
                side_effect=_stub_run_in_executor,
            ),
            caplog.at_level(logging.DEBUG, logger="mcp_synology.server"),
        ):
            await notifier._bg_update_check()  # must not raise

        assert notifier._update_notice is None  # no notice on timeout
        matching = [
            r
            for r in caplog.records
            if r.levelname == "DEBUG" and "Update check timed out" in r.getMessage()
        ]
        assert matching, (
            f"expected DEBUG log on update-check timeout, got: "
            f"{[r.getMessage() for r in caplog.records]}"
        )


class TestUpdateNoticeDelivery:
    """The update notice reaches every module's tools and the instructions (#314)."""

    @staticmethod
    def _server(notice: str | None) -> _SynologyServer:
        from mcp.server.mcpserver.exceptions import ToolError

        server = _SynologyServer("notice-test")
        notifier = UpdateNotifier(make_test_config(check_for_updates=False))
        notifier._update_notice, notifier._pending_version = notice, "9.9.9"
        server.update_notices = notifier

        @server.tool()
        def get_resource_usage() -> str:  # a System tool, not File Station
            return "CPU: 5%"

        @server.tool()
        def broken() -> str:
            raise ToolError("nope")

        return server

    async def test_the_first_result_of_any_tool_carries_it_once(self) -> None:
        server = self._server("Update!")
        async with Client(server) as client:
            first = await client.call_tool("get_resource_usage", {})
            second = await client.call_tool("get_resource_usage", {})
        assert _reply(first) == "CPU: 5%\n\n---\nUpdate!"
        assert _reply(second) == "CPU: 5%"

    async def test_a_failing_notice_never_fails_the_tool(self) -> None:
        server = self._server("Update!")
        with patch("mcp_synology.cli.version.claim_announcement", side_effect=TypeError("bad")):
            async with Client(server) as client:
                result = await client.call_tool("get_resource_usage", {})
        assert not result.is_error
        assert _reply(result) == "CPU: 5%"

    async def test_an_error_result_carries_it_too(self) -> None:
        server = self._server("Update!")
        async with Client(server) as client:
            result = await client.call_tool("broken", {})
        assert result.is_error
        text = _reply(result)
        assert "nope" in text
        assert text.endswith("\n\n---\nUpdate!")

    async def test_no_notice_leaves_results_alone(self) -> None:
        async with Client(self._server(None)) as client:
            result = await client.call_tool("get_resource_usage", {})
        assert _reply(result) == "CPU: 5%"

    @staticmethod
    def _cache(latest: str, **extra: Any) -> None:
        from mcp_synology.cli import _save_global_state

        _save_global_state({"latest_known_version": latest, **extra})

    def test_a_corrupt_global_state_does_not_stop_the_server(self) -> None:
        # Every instance shares the file; a bad write mustn't stop them all (QA round 1).
        from mcp_synology.cli.version import _global_state_path

        path = _global_state_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        for content in (b"- a\n", b"a string\n", b"\xff\xfe\n"):
            path.write_bytes(content)
            create_server(make_test_config(check_for_updates=True))

    def test_instructions_leave_out_an_ordinary_release(self) -> None:
        # An MCP client keeps a server across chats: the instructions reach every chat.
        self._cache("99.0.0")
        text = create_server(make_test_config(check_for_updates=True)).instructions or ""
        assert "UPDATE AVAILABLE" not in text

    def test_instructions_carry_a_security_release_every_time(self) -> None:
        from mcp_synology.cli import _load_global_state

        self._cache("99.0.0", latest_is_security=True)
        for _ in range(2):
            text = create_server(make_test_config(check_for_updates=True)).instructions or ""
            expected = "UPDATE AVAILABLE:\nA security release of mcp-synology is available: 99.0.0"
            assert expected in text
        assert "announced" not in _load_global_state()  # nothing to claim: always said

    @pytest.mark.parametrize(
        ("latest", "overrides"),
        [
            ("0.0.1", {}),
            ("99.0.0", {"check_for_updates": False}),
            ("99.0.0", {"update_notices": "off"}),
        ],
    )
    def test_no_instructions_line(self, latest: str, overrides: dict[str, Any]) -> None:
        self._cache(latest, latest_is_security=True)
        config = make_test_config(**{"check_for_updates": True, **overrides})
        assert "UPDATE AVAILABLE" not in (create_server(config).instructions or "")

    @pytest.mark.parametrize(
        ("setting", "security", "queued"),
        [
            ("all", False, True),
            ("all", True, True),
            ("security", False, False),
            ("security", True, True),
            ("off", True, False),
        ],
    )
    async def test_update_notices_setting(self, setting: str, security: bool, queued: bool) -> None:
        notifier = UpdateNotifier(make_test_config(check_for_updates=True, update_notices=setting))
        with (
            patch(
                "mcp_synology.cli.version.refresh_update_check",
                return_value=("9.9.9", security, {"latest_is_security": security}),
            ),
        ):
            await notifier._bg_update_check()
        assert (notifier._update_notice is not None) is queued

    def test_the_session_does_not_announce_the_same_version_twice(self) -> None:
        self._cache("99.0.0", latest_is_security=True)
        before = time.time()
        server = create_server(make_test_config(check_for_updates=True))
        assert isinstance(server, _SynologyServer)
        assert server.update_notices is not None
        said = server.update_notices._security_said
        assert said is not None and said[0] == "99.0.0"
        assert before <= said[1] <= time.time()  # counted from now: the repeat is a day away


class TestUpdateNoticeEdges:
    """Results that can't carry text, and a claim that fails (pre-QA round 2, #314)."""

    @staticmethod
    def _notifier() -> UpdateNotifier:
        notifier = UpdateNotifier(make_test_config(check_for_updates=False))
        notifier._update_notice, notifier._pending_version = "Update!", "9.9.9"
        return notifier

    async def test_a_result_without_text_gets_its_own_text_block(self) -> None:
        from mcp.types import CallToolResult, ImageContent

        server = _SynologyServer("edges")
        server.update_notices = self._notifier()
        image = ImageContent(type="image", data="aGk=", mime_type="image/png")
        with patch.object(
            _SynologyServer, "_call_tool", return_value=CallToolResult(content=[image])
        ):
            result = await server.call_tool("t", {})
        assert isinstance(result, CallToolResult)
        assert result.content[0].text == REPLY_LABEL  # type: ignore[union-attr]
        assert result.content[1] == image
        assert result.content[2].text == "\n\n---\nUpdate!"  # type: ignore[union-attr]

    async def test_a_non_call_result_leaves_the_notice_for_later(self) -> None:
        server = _SynologyServer("edges")
        notifier = self._notifier()
        server.update_notices = notifier
        other = MagicMock()  # e.g. an InputRequiredResult
        with patch.object(_SynologyServer, "_call_tool", return_value=other):
            assert await server.call_tool("t", {}) is other
        assert notifier._update_notice == "Update!"

    async def test_a_failed_claim_keeps_the_notice(self) -> None:
        notifier = self._notifier()
        with (
            patch("mcp_synology.cli.version.claim_announcement", side_effect=OSError("lock")),
            pytest.raises(OSError),
        ):
            await notifier.take_update_notice()
        assert notifier._update_notice == "Update!"
        assert notifier._security_said is None
