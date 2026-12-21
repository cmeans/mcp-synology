"""Tests for cli/version.py — version checking, PyPI queries, auto-upgrade, revert.

This file targets the largest single coverage gap remaining after PR #16:
cli/version.py was at 27% (93/127 statements missing). The module has no
direct unit tests because it talks to PyPI via stdlib `urllib.request`
(not httpx), reads/writes a YAML file under `~/.local/state`, and shells
out to `uv` or `pipx` for upgrade and revert. Each of those external
boundaries is mockable with `monkeypatch` + `unittest.mock.patch`.

Coverage target per #14: cli/version.py 27% → 90%+.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import MagicMock, patch

import click
import pytest
import yaml

from mcp_synology.cli import version as v

if TYPE_CHECKING:
    from pathlib import Path


# ---------- _get_current_version ----------


class TestGetCurrentVersion:
    def test_returns_importlib_version_when_package_installed(self) -> None:
        with patch("importlib.metadata.version", return_value="9.9.9"):
            assert v._get_current_version() == "9.9.9"

    def test_falls_back_to_module_version_on_package_not_found(self) -> None:
        from importlib.metadata import PackageNotFoundError

        with patch("importlib.metadata.version", side_effect=PackageNotFoundError("nope")):
            result = v._get_current_version()
        # Falls back to mcp_synology.__version__
        from mcp_synology import __version__

        assert result == __version__


# ---------- _get_latest_pypi_version ----------


class TestGetLatestPypiVersion:
    @staticmethod
    def _fake_response(payload: dict[str, Any]) -> MagicMock:
        body = json.dumps(payload).encode("utf-8")
        resp = MagicMock()
        resp.read.return_value = body
        resp.__enter__.return_value = resp
        resp.__exit__.return_value = None
        return resp

    def test_returns_version_on_success(self) -> None:
        resp = self._fake_response({"info": {"version": "1.2.3"}})
        with patch("mcp_synology.cli.version.urlopen", return_value=resp):
            assert v._get_latest_pypi_version() == "1.2.3"

    def test_returns_none_on_oserror(self) -> None:
        with patch("mcp_synology.cli.version.urlopen", side_effect=OSError("network down")):
            assert v._get_latest_pypi_version() is None

    def test_returns_none_on_keyerror_in_response(self) -> None:
        resp = self._fake_response({"unexpected": "shape"})
        with patch("mcp_synology.cli.version.urlopen", return_value=resp):
            assert v._get_latest_pypi_version() is None

    def test_returns_none_on_invalid_json(self) -> None:
        resp = MagicMock()
        resp.read.return_value = b"not json at all"
        resp.__enter__.return_value = resp
        resp.__exit__.return_value = None
        with patch("mcp_synology.cli.version.urlopen", return_value=resp):
            assert v._get_latest_pypi_version() is None


# ---------- _version_tuple ----------


class TestVersionTuple:
    def test_simple_versions_order_numerically(self) -> None:
        assert v._version_tuple("0.9.0") < v._version_tuple("0.10.0")  # type: ignore[operator]
        assert v._version_tuple("1.2.3") == v._version_tuple("1.2.3")

    @pytest.mark.parametrize(
        ("older", "newer"),
        [
            # #411: an rc install must see the final release as newer.
            ("0.10.0rc11", "0.10.0"),
            ("0.10.0rc9", "0.10.0rc11"),
            ("0.10.0a1", "0.10.0b1"),
            ("0.10.0b2", "0.10.0rc1"),
            ("0.11.0.dev3", "0.11.0a1"),
            ("0.10.0", "0.10.0.post1"),
            ("0.10.0.post1", "0.10.1"),
            ("0.9.9", "0.10.0rc1"),
        ],
    )
    def test_pep440_ordering(self, older: str, newer: str) -> None:
        assert v._is_newer(newer, older)
        assert not v._is_newer(older, newer)

    def test_two_part_is_not_a_version(self) -> None:
        assert v._version_tuple("0.5") is None

    def test_is_newer_false_when_either_does_not_parse(self) -> None:
        assert not v._is_newer("latest", "0.10.0")
        assert not v._is_newer("0.10.0", "dev")
        assert not v._is_newer(None, "0.10.0")

    def test_invalid_returns_none(self) -> None:
        # Pre-#45 returned `(0,)` sentinel, which silently compared less than
        # every real version. Now returns None so callers must handle parse
        # failure explicitly (see _check_for_update).
        assert v._version_tuple("not.a.version") is None

    def test_empty_returns_none(self) -> None:
        # int("") raises ValueError
        assert v._version_tuple("") is None


class TestUpgradeHint:
    @pytest.mark.parametrize(
        ("installer", "expected"),
        [
            ("uv", "run `uv tool upgrade mcp-synology`, then restart your MCP client"),
            ("pipx", "run `pipx upgrade mcp-synology`, then restart your MCP client"),
            ("uvx", "restart your MCP client (uvx checks PyPI again once its cached index"),
        ],
    )
    def test_per_installer(self, installer: str, expected: str) -> None:
        with patch("mcp_synology.cli.version._detect_installer", return_value=installer):
            assert v._upgrade_hint().startswith(expected)

    def test_a_uv_made_venv_gets_uv_pip(self, tmp_path: Path) -> None:
        # uv venvs have no pip.
        (tmp_path / "pyvenv.cfg").write_text("home = /usr/bin\nuv = 0.9.2\n")
        with (
            patch("mcp_synology.cli.version._detect_installer", return_value=None),
            patch("sys.prefix", str(tmp_path)),
            patch("sys.executable", "/opt/venv/bin/python"),
        ):
            assert v._upgrade_hint() == (
                "run `uv pip install -U mcp-synology --python /opt/venv/bin/python`, "
                "then restart your MCP client"
            )

    def test_otherwise_pip_in_this_interpreter(self, tmp_path: Path) -> None:
        (tmp_path / "pyvenv.cfg").write_text("home = /usr/bin\n")
        with (
            patch("mcp_synology.cli.version._detect_installer", return_value=None),
            patch("sys.prefix", str(tmp_path)),
            patch("sys.executable", "/opt/venv/bin/python"),
        ):
            assert v._upgrade_hint() == (
                "run `/opt/venv/bin/python -m pip install -U mcp-synology`, "
                "then restart your MCP client"
            )


class TestUpdateNotice:
    def test_for_the_model_says_to_mention_it_once(self) -> None:
        with (
            patch("mcp_synology.cli.version._get_current_version", return_value="0.8.0"),
            patch("mcp_synology.cli.version._detect_installer", return_value="uv"),
        ):
            text = v.update_notice("0.10.0")
        assert text == (
            "A new version of mcp-synology is available: 0.10.0 (running 0.8.0). "
            "To upgrade, run `uv tool upgrade mcp-synology`, then restart your MCP client. "
            "What's new: https://github.com/cmeans/mcp-synology/releases/tag/v0.10.0. "
            "To stop these notices, set `update_notices: security` or `off` in this "
            "connection's config. Mention this to the user once; don't repeat it."
        )

    def test_security_and_person_facing(self) -> None:
        with patch("mcp_synology.cli.version._detect_installer", return_value="uv"):
            text = v.update_notice("0.10.1", security=True, for_model=False)
        assert text.startswith("A security release of mcp-synology is available: 0.10.1")
        assert "Mention this" not in text
        assert "update_notices" not in text


class TestIsSecurityRelease:
    def _resp(self, body: object) -> MagicMock:
        resp = MagicMock()
        resp.read.return_value = json.dumps(body).encode()
        resp.__enter__ = MagicMock(return_value=resp)
        resp.__exit__ = MagicMock(return_value=False)
        return resp

    def test_marked_in_the_release_body(self) -> None:
        body = {"body": "**Security release:** fixes a token leak.\n\n### Fixed\n- ..."}
        with patch("mcp_synology.cli.version.urlopen", return_value=self._resp(body)) as op:
            assert v._is_security_release("0.10.1") is True
        assert op.call_args.args[0].full_url.endswith("/releases/tags/v0.10.1")

    def test_ordinary_release(self) -> None:
        with patch("mcp_synology.cli.version.urlopen", return_value=self._resp({"body": "x"})):
            assert v._is_security_release("0.10.1") is False

    def test_unreachable_is_unknown(self) -> None:
        # The conftest makes urlopen raise OSError in every unit test.
        assert v._is_security_release("0.10.1") is None


_C = "/home/u/.config/mcp-synology/config.yaml"  # a connection: its config file (#785)


class TestAnnounceCooldown:
    def test_new_version_announces(self) -> None:
        assert v._should_announce({}, "0.10.0", connection=_C)
        state: dict[str, Any] = {}
        v._mark_announced(state, "0.9.0", _C)
        assert v._should_announce(state, "0.10.0", connection=_C)

    def test_same_version_within_a_week_does_not(self) -> None:
        state: dict[str, Any] = {}
        v._mark_announced(state, "0.10.0", _C)
        assert not v._should_announce(state, "0.10.0", connection=_C)
        now = datetime.fromisoformat(state["announced"][v._install_key(_C)]["at"]).timestamp()
        assert not v._should_announce(state, "0.10.0", connection=_C, now=now + 6 * 86400)
        assert v._should_announce(state, "0.10.0", connection=_C, now=now + 7 * 86400)

    def test_recorded_per_install(self) -> None:
        # Configs may run different installs at different versions (maintainer, 2026-10-28).
        state: dict[str, Any] = {}
        with patch("sys.prefix", "/opt/install-a"):
            v._mark_announced(state, "0.10.0", _C)
            assert not v._should_announce(state, "0.10.0", connection=_C)
        with patch("sys.prefix", "/opt/install-b"):
            assert v._should_announce(state, "0.10.0", connection=_C)

    def test_an_old_per_install_record_holds_nothing_back(self) -> None:
        # Up to 0.12.1 the record was keyed by the install alone: after the upgrade, each
        # connection may announce that version once more (#785).
        state = {"announced": {sys.prefix: {"version": "0.10.0", "at": "2999-01-01T00:00:00"}}}
        assert v._should_announce(state, "0.10.0", connection=_C)

    def test_security_release_always(self) -> None:
        state: dict[str, Any] = {"latest_known_version": "0.10.1", "latest_is_security": True}
        v._mark_announced(state, "0.10.1", _C)
        assert v._should_announce(state, "0.10.1", connection=_C)

    def test_unreadable_record_announces(self) -> None:
        bad = {"announced": {v._install_key(_C): {"version": "0.10.0", "at": "x"}}}
        assert v._should_announce(bad, "0.10.0", connection=_C)
        assert v._should_announce({"announced": "junk"}, "0.10.0", connection=_C)


class TestClaimAnnouncement:
    def test_first_claim_wins_for_an_ordinary_release(self) -> None:
        assert v.claim_announcement("0.10.0", _C) is True
        assert v.claim_announcement("0.10.0", _C) is False  # another process, same connection
        assert v._load_global_state()["announced"][v._install_key(_C)]["version"] == "0.10.0"

    def test_each_connection_claims_its_own_weekly_notice(self) -> None:
        # #785: one connection's claim used to silence every other connection on the install.
        assert v.claim_announcement("0.10.0", connection="home") is True
        assert v.claim_announcement("0.10.0", connection="home") is False
        assert v.claim_announcement("0.10.0", connection="office") is True
        assert v.claim_announcement("0.10.0", connection="office") is False
        announced = v._load_global_state()["announced"]
        assert announced[v._install_key("home")]["version"] == "0.10.0"
        assert announced[v._install_key("office")]["version"] == "0.10.0"

    def test_connections_on_different_installs_are_separate(self) -> None:
        with patch("sys.prefix", "/opt/install-a"):
            assert v.claim_announcement("0.10.0", connection="home") is True
        with patch("sys.prefix", "/opt/install-b"):
            assert v.claim_announcement("0.10.0", connection="home") is True

    def test_a_security_release_is_always_claimed(self) -> None:
        v._save_global_state({"latest_known_version": "0.10.1", "latest_is_security": True})
        assert v.claim_announcement("0.10.1", _C) is True
        assert v.claim_announcement("0.10.1", _C) is True


# ---------- _load_global_state / _save_global_state ----------


class TestGlobalState:
    def test_load_returns_empty_when_file_missing(self, tmp_path: Path) -> None:
        with patch("pathlib.Path.home", return_value=tmp_path):
            assert v._load_global_state() == {}

    def test_load_returns_yaml_contents(self, tmp_path: Path) -> None:
        state_dir = tmp_path / ".local" / "state" / "mcp-synology"
        state_dir.mkdir(parents=True)
        (state_dir / "global.yaml").write_text("auto_upgrade: true\nrunning_version: 0.5.0\n")
        with patch("pathlib.Path.home", return_value=tmp_path):
            assert v._load_global_state() == {
                "auto_upgrade": True,
                "running_version": "0.5.0",
            }

    def test_load_returns_empty_on_yaml_error(self, tmp_path: Path) -> None:
        state_dir = tmp_path / ".local" / "state" / "mcp-synology"
        state_dir.mkdir(parents=True)
        (state_dir / "global.yaml").write_text("not: valid: yaml: at: all")
        with patch("pathlib.Path.home", return_value=tmp_path):
            assert v._load_global_state() == {}

    def test_load_returns_empty_when_yaml_is_null(self, tmp_path: Path) -> None:
        """Empty YAML file (yaml.safe_load returns None) → {}."""
        state_dir = tmp_path / ".local" / "state" / "mcp-synology"
        state_dir.mkdir(parents=True)
        (state_dir / "global.yaml").write_text("")
        with patch("pathlib.Path.home", return_value=tmp_path):
            assert v._load_global_state() == {}

    @pytest.mark.parametrize(
        "content",
        [
            b"- a\n- b\n",
            b"just a string\n",
            b"42\n",
            b"\xff\xfe not utf-8\n",
            # A tag that doesn't fit its value: KeyError / AttributeError from PyYAML,
            # which crashed every command (#475, pre-QA r1 on #511 PR 2).
            b"last_seen_version: !!bool Hunter2x\n",
            b"last_seen_version: !!timestamp Hunter2x\n",
        ],
    )
    def test_load_returns_empty_for_anything_but_a_mapping(
        self, tmp_path: Path, content: bytes
    ) -> None:
        # A bad write to the shared file mustn't stop every connection from starting
        # (QA round 1 on #433).
        state_dir = tmp_path / ".local" / "state" / "mcp-synology"
        state_dir.mkdir(parents=True)
        (state_dir / "global.yaml").write_bytes(content)
        with patch("pathlib.Path.home", return_value=tmp_path):
            assert v._load_global_state() == {}

    def test_a_repeated_key_keeps_the_rest_of_the_state(self, tmp_path: Path) -> None:
        """QA round 1 on #532: the config's repeated-key check made the whole file no
        state, and the next save dropped auto_upgrade and the previous_version that
        --revert needs. The program writes this file, so last-wins is kept."""
        state_dir = tmp_path / ".local" / "state" / "mcp-synology"
        state_dir.mkdir(parents=True)
        (state_dir / "global.yaml").write_text(
            "auto_upgrade: true\nprevious_version: 0.9.0\n"
            "latest_known_version: 0.10.0\nlatest_known_version: 0.10.1\n"
        )
        with patch("pathlib.Path.home", return_value=tmp_path):
            assert v._load_global_state() == {
                "auto_upgrade": True,
                "previous_version": "0.9.0",
                "latest_known_version": "0.10.1",
            }

    def test_save_creates_directory_and_file(self, tmp_path: Path) -> None:
        with patch("pathlib.Path.home", return_value=tmp_path):
            v._save_global_state({"running_version": "1.0.0", "auto_upgrade": True})

        state_file = tmp_path / ".local" / "state" / "mcp-synology" / "global.yaml"
        assert state_file.exists()
        loaded = yaml.safe_load(state_file.read_text())
        assert loaded == {"running_version": "1.0.0", "auto_upgrade": True}
        assert state_file.read_text().startswith("# Auto-generated by mcp-synology.\n")

    def test_save_then_load_round_trips(self, tmp_path: Path) -> None:
        original = {"latest_known_version": "0.6.0", "previous_version": "0.5.0"}
        with patch("pathlib.Path.home", return_value=tmp_path):
            v._save_global_state(original)
            assert v._load_global_state() == original


# ---------- _with_global_state_lock ----------


class TestGlobalStateLock:
    def test_concurrent_writers_preserve_both_updates(self, tmp_path: Path) -> None:
        """Regression test for #93 — load/mutate/save under the lock prevents lost updates.

        Two threads each increment a distinct counter 50 times. Without the lock,
        interleaved load/save sequences cause lost updates and at least one
        counter ends below 50. With the lock, both counters reach exactly 50.
        """
        import threading

        with patch("pathlib.Path.home", return_value=tmp_path):
            v._save_global_state({"counter_a": 0, "counter_b": 0})

            def writer(key: str) -> None:
                for _ in range(50):
                    with v._with_global_state_lock():
                        state = v._load_global_state()
                        state[key] = state.get(key, 0) + 1
                        v._save_global_state(state)

            t1 = threading.Thread(target=writer, args=("counter_a",))
            t2 = threading.Thread(target=writer, args=("counter_b",))
            t1.start()
            t2.start()
            t1.join()
            t2.join()

            final = v._load_global_state()

        assert final["counter_a"] == 50
        assert final["counter_b"] == 50

    def test_lock_creates_state_dir_if_missing(self, tmp_path: Path) -> None:
        """Lockfile location is `.../mcp-synology/global.yaml.lock`; the parent
        dir must be created on first use even if no save has happened yet."""
        with patch("pathlib.Path.home", return_value=tmp_path), v._with_global_state_lock():
            pass
        lock_dir = tmp_path / ".local" / "state" / "mcp-synology"
        assert lock_dir.is_dir()
        assert (lock_dir / "global.yaml.lock").exists()

    @pytest.mark.skipif(sys.platform == "win32", reason="no fcntl: there's no lock to wait for")
    def test_a_lock_another_process_keeps_is_given_up_on(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """#875: it waited with no limit, and so did a tool's reply, behind the claim."""
        import fcntl

        now = [100.0]  # simulated: no real waiting
        monkeypatch.setattr(
            v,
            "time",
            SimpleNamespace(
                monotonic=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s)
            ),
        )
        monkeypatch.setattr(v, "_global_state_path", lambda: tmp_path / "global.yaml")
        ran: list[str] = []
        with (tmp_path / "global.yaml.lock").open("a+") as held:
            fcntl.flock(held.fileno(), fcntl.LOCK_EX)
            with pytest.raises(TimeoutError, match="another mcp-synology process") as stuck:
                v.claim_announcement("9.9.9", _C)
            assert stuck.value.filename == str(tmp_path / "global.yaml.lock")
            assert now[0] - 100 == pytest.approx(1, abs=0.1)
            now[0] = 100.0
            saved, _ = v.update_state("x", lambda _: ran.append("x"), tell=False)
            assert (saved, ran) == (False, [])
            assert now[0] - 100 == pytest.approx(5, abs=0.1)
        assert v.claim_announcement("9.9.9", _C) is True  # free again

    @pytest.mark.skipif(sys.platform == "win32", reason="Windows has no such lock")
    def test_a_taken_lock_answered_with_eacces_is_waited_for(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(v, "_global_state_path", lambda: tmp_path / "global.yaml")
        answers = [PermissionError(13, "Permission denied"), None, None]
        with patch("fcntl.flock", side_effect=answers):
            assert v.claim_announcement("9.9.9", _C) is True
        monkeypatch.setattr(v, "CLAIM_WAIT", 0)  # one that lasts may be a real refusal
        with (
            patch("fcntl.flock", side_effect=PermissionError(13, "Permission denied")),
            pytest.raises(PermissionError, match="Permission denied"),
        ):
            v.claim_announcement("9.9.9", _C)


class TestRefreshUpdateCheck:
    def test_newer_version_and_its_security_flag(self) -> None:
        with (
            patch("mcp_synology.cli.version._get_latest_pypi_version", return_value="9.9.9"),
            patch("mcp_synology.cli.version._get_current_version", return_value="0.5.0"),
            patch("mcp_synology.cli.version._is_security_release", return_value=True) as sec,
        ):
            assert v.refresh_update_check()[:2] == ("9.9.9", True)
            assert v.refresh_update_check(force=True)[:2] == ("9.9.9", True)
        sec.assert_called_once_with("9.9.9")  # asked once per version
        assert v._load_global_state()["latest_is_security"] is True

    def test_flag_resolved_even_by_an_install_that_is_current(self) -> None:
        # An older install sharing the cache mustn't miss it (pre-QA round 2).
        with (
            patch("mcp_synology.cli.version._get_latest_pypi_version", return_value="9.9.9"),
            patch("mcp_synology.cli.version._get_current_version", return_value="9.9.9"),
            patch("mcp_synology.cli.version._is_security_release", return_value=True),
        ):
            assert v.refresh_update_check()[:2] == (None, False)
        with patch("mcp_synology.cli.version._get_current_version", return_value="0.5.0"):
            assert v.refresh_update_check()[:2] == ("9.9.9", True)  # from the cache

    def test_unreachable_github_is_asked_again_hourly(self) -> None:
        with (
            patch("mcp_synology.cli.version._get_latest_pypi_version", return_value="9.9.9"),
            patch("mcp_synology.cli.version._get_current_version", return_value="0.5.0"),
        ):
            assert v.refresh_update_check()[:2] == ("9.9.9", False)
            state = v._load_global_state()
            assert "latest_is_security" not in state
            assert "security_checked_at" in state
            with patch("mcp_synology.cli.version._is_security_release") as sec:
                v.refresh_update_check()  # within the hour: not asked
            sec.assert_not_called()
            state["security_checked_at"] = "2000-01-01T00:00:00+00:00"
            v._save_global_state(state)
            with patch("mcp_synology.cli.version._is_security_release", return_value=True) as sec:
                assert v.refresh_update_check()[:2] == ("9.9.9", True)
            sec.assert_called_once_with("9.9.9")
        assert "security_checked_at" not in v._load_global_state()

    def test_unreachable_pypi_is_asked_again_hourly(self) -> None:
        # Offline at start mustn't skip PyPI for a day (QA round 1 on #433).
        with patch("mcp_synology.cli.version._get_latest_pypi_version", return_value=None):
            assert v.refresh_update_check()[:2] == (None, False)
        state = v._load_global_state()
        assert "last_version_check" not in state
        assert "version_check_failed_at" in state
        with patch("mcp_synology.cli.version._get_latest_pypi_version") as pypi:
            v.refresh_update_check()  # within the hour: not asked
        pypi.assert_not_called()
        state["version_check_failed_at"] = "2000-01-01T00:00:00+00:00"
        v._save_global_state(state)
        with (
            patch("mcp_synology.cli.version._get_latest_pypi_version", return_value="9.9.9"),
            patch("mcp_synology.cli.version._get_current_version", return_value="0.5.0"),
            patch("mcp_synology.cli.version._is_security_release", return_value=False),
        ):
            assert v.refresh_update_check()[:2] == ("9.9.9", False)
        state = v._load_global_state()
        assert "version_check_failed_at" not in state
        assert "last_version_check" in state
        with patch("mcp_synology.cli.version._get_latest_pypi_version") as pypi:
            v.refresh_update_check()  # checked today: not asked
        pypi.assert_not_called()

    def test_never_moves_the_cached_version_backwards(self) -> None:
        # Another process stored 9.9.9 (and its flag) between this one's lock sections,
        # while this one's PyPI CDN node still said 9.9.8 (pre-QA round 3).
        real_load = v._load_global_state
        calls = {"n": 0}

        def _load() -> dict[str, Any]:
            calls["n"] += 1
            if calls["n"] == 2:
                v._save_global_state({"latest_known_version": "9.9.9", "latest_is_security": True})
            return real_load()

        with (
            patch("mcp_synology.cli.version._load_global_state", side_effect=_load),
            patch("mcp_synology.cli.version._get_latest_pypi_version", return_value="9.9.8"),
            patch("mcp_synology.cli.version._get_current_version", return_value="0.5.0"),
            patch("mcp_synology.cli.version._is_security_release", return_value=False),
        ):
            assert v.refresh_update_check(force=True)[:2] == ("9.9.9", True)
        state = real_load()
        assert (state["latest_known_version"], state["latest_is_security"]) == ("9.9.9", True)

    def test_a_newer_latest_resets_the_security_flag(self) -> None:
        v._save_global_state({"latest_known_version": "9.9.8", "latest_is_security": True})
        with (
            patch("mcp_synology.cli.version._get_latest_pypi_version", return_value="9.9.9"),
            patch("mcp_synology.cli.version._get_current_version", return_value="0.5.0"),
            patch("mcp_synology.cli.version._is_security_release", return_value=False),
        ):
            assert v.refresh_update_check(force=True)[:2] == ("9.9.9", False)

    @pytest.mark.parametrize(
        ("state", "pypi", "current", "expected"),
        [
            ({"last_version_check": "2000-01-01T00:00:00+00:00"}, "0.6.0", "0.5.0", "0.6.0"),
            ({"last_version_check": "not a timestamp"}, "0.6.0", "0.5.0", "0.6.0"),
            ({}, "0.5.0", "0.5.0", None),
            # #411: an rc install never heard of the final release.
            ({}, "0.10.0", "0.10.0rc11", "0.10.0"),
        ],
    )
    def test_asks_when_due_and_compares_with_this_install(
        self, state: dict[str, Any], pypi: str, current: str, expected: str | None
    ) -> None:
        v._save_global_state({"latest_known_version": "0.0.1", **state})
        with (
            patch("mcp_synology.cli.version._get_latest_pypi_version", return_value=pypi),
            patch("mcp_synology.cli.version._get_current_version", return_value=current),
            patch("mcp_synology.cli.version._is_security_release", return_value=False),
        ):
            assert v.refresh_update_check()[0] == expected
        assert v._load_global_state()["latest_known_version"] == pypi

    def test_an_automatic_upgrade_goes_by_pypis_last_answer(self) -> None:
        """Pre-QA r1 on #875: with the newest version ever seen, a release withdrawn from PyPI
        was installed again by every command, and an offline command ran the installer."""
        ask = patch("mcp_synology.cli.version._get_latest_pypi_version")
        with (
            ask as pypi,
            patch("mcp_synology.cli.version._get_current_version", return_value="0.13.0"),
            patch("mcp_synology.cli.version._is_security_release", return_value=False),
        ):

            def answer(version: str | None) -> str | None:
                state = v._load_global_state()
                state.pop("last_version_check", None)
                state.pop("version_check_failed_at", None)
                v._save_global_state(state)
                pypi.return_value = version
                return v.upgrade_to()

            assert answer("0.13.1") == "0.13.1"
            assert v.upgrade_to() == "0.13.1"
            assert pypi.call_count == 1  # within the day: not asked again
            assert answer(None) is None
            assert v.upgrade_to() is None  # nor within the hour, from the cache
            assert answer("0.13.0") is None  # 0.13.1 withdrawn
            assert v.refresh_update_check()[0] == "0.13.1"  # the notices never go backwards
            assert answer("0.13.2") == "0.13.2"

    @pytest.mark.parametrize(
        ("state", "expected"),
        [
            # 0.13.2 was seen and withdrawn: PyPI's answer is still newer than this install.
            ({"pypi_answer": {"version": "0.13.1", "at": "{now}"}}, "0.13.1"),
            ({"pypi_answer": {"version": "0.13.0", "at": "{now}"}}, None),
            # An older mcp-synology sharing the file asked since: it records no answer.
            ({"pypi_answer": {"version": "0.13.1", "at": "2026-01-01T00:00:00+00:00"}}, "0.13.2"),
            ({}, "0.13.2"),
            ({"pypi_answer": "not a mapping"}, "0.13.2"),
            # 0.12.1 and older stamped a failure beside a fresh answer.
            ({"version_check_failed_at": "{now}"}, "0.13.2"),
        ],
    )
    def test_an_automatic_upgrade_reads_the_state_it_finds(
        self, state: dict[str, Any], expected: str | None
    ) -> None:
        """Pre-QA r2 on #875: three of these left automatic upgrade off."""
        now = datetime.now(tz=UTC).isoformat()
        state = {k: now if x == "{now}" else x for k, x in state.items()}
        if isinstance(answer := state.get("pypi_answer"), dict) and answer["at"] == "{now}":
            state["pypi_answer"] = {**answer, "at": now}
        v._save_global_state(
            {
                "latest_known_version": "0.13.2",
                "latest_is_security": False,
                "last_version_check": now,
                **state,
            }
        )
        with (
            patch("mcp_synology.cli.version._get_latest_pypi_version") as pypi,
            patch("mcp_synology.cli.version._get_current_version", return_value="0.13.0"),
        ):
            assert v.upgrade_to() == expected
        pypi.assert_not_called()  # within the day

    def test_network_runs_outside_the_lock(self) -> None:
        # A connection claiming an announcement mustn't wait on another's PyPI or GitHub
        # round trip: while each network call runs, the lock can be taken (pre-QA round 2).
        import fcntl

        held: list[bool] = []

        def _probe(*_args: Any, **_kwargs: Any) -> str:
            path = v._global_state_path().parent / "global.yaml.lock"
            with path.open("a+") as fh:
                try:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                    held.append(False)
                except BlockingIOError:
                    held.append(True)
            return "9.9.9"

        with (
            patch("mcp_synology.cli.version._get_latest_pypi_version", side_effect=_probe),
            patch("mcp_synology.cli.version._get_current_version", return_value="0.5.0"),
            patch("mcp_synology.cli.version._is_security_release", side_effect=_probe),
        ):
            v.refresh_update_check()
        assert held == [False, False]


class TestCheckAndDescribeUpdate:
    def test_person_facing_notice(self) -> None:
        with (
            patch("mcp_synology.cli.version._get_latest_pypi_version", return_value="9.9.9"),
            patch("mcp_synology.cli.version._get_current_version", return_value="0.5.0"),
            patch("mcp_synology.cli.version._detect_installer", return_value="uv"),
        ):
            text = v._check_and_describe_update()
        assert text is not None
        assert text.startswith("A new version of mcp-synology is available: 9.9.9 (running 0.5.0)")
        assert "Mention this" not in text

    def test_none_when_up_to_date(self) -> None:
        with (
            patch("mcp_synology.cli.version._get_latest_pypi_version", return_value="0.5.0"),
            patch("mcp_synology.cli.version._get_current_version", return_value="0.5.0"),
        ):
            assert v._check_and_describe_update() is None


# ---------- _do_auto_upgrade ----------


class TestDoAutoUpgrade:
    @staticmethod
    def _fake_completed(returncode: int, stderr: str = "") -> tuple[int, str]:
        return returncode, stderr

    def test_under_uvx_it_says_a_restart_upgrades(self, capsys: pytest.CaptureFixture[str]) -> None:
        # uvx has nothing installed to upgrade (#635 pre-QA r1).
        with (
            patch("mcp_synology.cli.version._get_current_version", return_value="0.5.0"),
            patch("mcp_synology.cli.version._detect_installer", return_value="uvx"),
            patch("mcp_synology.cli.version._run_limited") as run,
        ):
            assert v._do_auto_upgrade() is False
        run.assert_not_called()
        out = capsys.readouterr().out
        assert "nothing installed to upgrade" in out
        assert "restart your MCP client" in out

    def test_uv_installer_success(self, tmp_path: Path) -> None:
        with (
            patch("pathlib.Path.home", return_value=tmp_path),
            patch("mcp_synology.cli.version._detect_installer", return_value="uv"),
            patch("mcp_synology.cli.version._get_current_version", return_value="0.5.0"),
            patch(
                "mcp_synology.cli.version._run_limited", return_value=self._fake_completed(0)
            ) as run,
        ):
            assert v._do_auto_upgrade() is True
            saved = v._load_global_state()
        cmd = run.call_args.args[0]
        assert cmd[:3] == ["uv", "tool", "install"]
        assert "mcp-synology@latest" in cmd
        assert saved["previous_version"] == "0.5.0"

    def test_pipx_installer_success(self, tmp_path: Path) -> None:
        with (
            patch("pathlib.Path.home", return_value=tmp_path),
            patch("mcp_synology.cli.version._detect_installer", return_value="pipx"),
            patch("mcp_synology.cli.version._get_current_version", return_value="0.5.0"),
            patch("mcp_synology.cli.version._run_limited", return_value=self._fake_completed(0)),
        ):
            assert v._do_auto_upgrade() is True
            saved = v._load_global_state()
        assert saved["previous_version"] == "0.5.0"

    def test_unknown_installer_returns_false(self, tmp_path: Path) -> None:
        with (
            patch("pathlib.Path.home", return_value=tmp_path),
            patch("mcp_synology.cli.version._detect_installer", return_value=None),
            patch("mcp_synology.cli.version._get_current_version", return_value="0.5.0"),
        ):
            assert v._do_auto_upgrade() is False
            assert "previous_version" not in v._load_global_state()

    def test_subprocess_failure_returns_false(self, tmp_path: Path) -> None:
        with (
            patch("pathlib.Path.home", return_value=tmp_path),
            patch("mcp_synology.cli.version._detect_installer", return_value="uv"),
            patch("mcp_synology.cli.version._get_current_version", return_value="0.5.0"),
            patch(
                "mcp_synology.cli.version._run_limited",
                return_value=self._fake_completed(1, stderr="boom"),
            ),
        ):
            assert v._do_auto_upgrade() is False
            assert "previous_version" not in v._load_global_state()

    def test_a_hung_installer_is_stopped(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """#934: uv or pipx that never finishes is stopped after INSTALLER_TIMEOUT; nothing
        is recorded, and the message says it may be partway and how to finish by hand."""
        hung = subprocess.TimeoutExpired(cmd=["uv"], timeout=v.INSTALLER_TIMEOUT)
        with (
            patch("pathlib.Path.home", return_value=tmp_path),
            patch("mcp_synology.cli.version._detect_installer", return_value="uv"),
            patch("mcp_synology.cli.version._get_current_version", return_value="0.5.0"),
            patch("mcp_synology.cli.version._run_limited", side_effect=hung),
        ):
            assert v._do_auto_upgrade() is False
            assert "previous_version" not in v._load_global_state()
        err = capsys.readouterr().err
        assert "Upgrade stopped: uv didn't finish in 10 minutes" in err
        assert "cut off partway" in err
        assert "To finish by hand: uv tool install mcp-synology@latest" in err

    @pytest.mark.parametrize("what", ["Upgrade", "Revert"])
    def test_a_failure_says_what_the_installer_said(
        self, what: str, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """The installer's stderr is shown, read as UTF-8 with bad bytes replaced (#733)."""
        script = r"import sys; sys.stderr.buffer.write(b'caf\xc3\xa9 \xff'); sys.exit(2)"
        assert v._run_installer([sys.executable, "-c", script], what) is False
        assert f"{what} failed: café \ufffd" in capsys.readouterr().err

    def test_a_run_that_works_says_nothing(self, capsys: pytest.CaptureFixture[str]) -> None:
        script = "import sys; print('out'); print('note', file=sys.stderr)"
        assert v._run_installer([sys.executable, "-c", script], "Upgrade") is True
        captured = capsys.readouterr()
        assert captured.out == captured.err == ""

    def test_a_real_hang_is_stopped(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """A real child that sleeps past the limit is stopped (no wall-clock assertion)."""
        monkeypatch.setattr(v, "INSTALLER_TIMEOUT", 0.2)
        sleeper = [sys.executable, "-c", "import time; time.sleep(60)"]
        assert v._run_installer(sleeper, "Revert") is False
        assert "Revert stopped" in capsys.readouterr().err

    @pytest.mark.skipif(sys.platform == "win32", reason="POSIX process groups and FIFOs")
    @pytest.mark.usefixtures("_pipe_timeout")
    @pytest.mark.parametrize("stop", [subprocess.TimeoutExpired("x", 1), KeyboardInterrupt()])
    def test_what_the_installer_started_is_killed_too(
        self, stop: BaseException, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """pipx runs pip as a child of its own (#934): at the limit or on Ctrl-C it's killed
        too. The grandchild holds a FIFO open and writes to it if it outlives the kill."""
        fifo = tmp_path / "fifo"
        os.mkfifo(fifo)
        inner = f"import time; f = open({str(fifo)!r}, 'wb'); time.sleep(20); f.write(b'alive')"
        outer = f"import subprocess, sys; subprocess.run([sys.executable, '-c', {inner!r}])"
        opened = []
        real_wait = subprocess.Popen.wait

        def wait(proc: subprocess.Popen[bytes], timeout: float | None = None) -> int:
            if timeout is None:
                return real_wait(proc)
            opened.append(fifo.open("rb"))  # returns once the grandchild has it open
            raise stop

        monkeypatch.setattr(subprocess.Popen, "wait", wait)
        with pytest.raises(type(stop)):
            v._run_limited([sys.executable, "-c", outer])
        with opened[0] as reader:
            assert reader.read() == b""

    def test_the_limit_outlasts_uvs_own(self) -> None:
        """uv gives up on a held lock after 300 s with a clear error; ours must not win."""
        assert v.INSTALLER_TIMEOUT > 300


# ---------- _validate_version_string ----------


class TestValidateVersionString:
    @pytest.mark.parametrize(
        "value",
        [
            "0.5.0",
            "0.5.1",
            "0.5.1-rc1",
            "0.5.0a1",
            "1.2.3.post4",
            "0.5.1.dev1",
            "1.2.3-alpha.1",
            "10.20.30",
            "0.6.0rc1",
            "0.7.0.dev1",
            "1.2.3a1.post2.dev3",
        ],
    )
    def test_accepts_valid_versions(self, value: str) -> None:
        v._validate_version_string(value)  # no exception

    @pytest.mark.parametrize(
        "value",
        [
            "latest",
            "1.2",  # too few segments
            "",
            " ",
            "   ",
            "1.0.0; whatever",
            "1.0.0 --extra",
            "1.2.3 ",  # trailing whitespace
            " 1.2.3",  # leading whitespace
            "1.2.3-",  # trailing separator with no suffix
            "v1.2.3",  # leading letter prefix
            "1.2.3/../etc/passwd",
            "==1.2.3",
            "1.2.3\n",  # `$` would allow a trailing newline; fullmatch doesn't
            "1.2.3--rc1",  # two separators in a row
            "1.2.3..",
        ],
    )
    def test_rejects_invalid_versions(self, value: str) -> None:
        with pytest.raises(click.ClickException) as exc:
            v._validate_version_string(value)
        # Exception message names the bad value and the expected shape
        assert "Invalid version string" in exc.value.message
        assert "MAJOR.MINOR.PATCH" in exc.value.message


# ---------- _do_revert ----------


class TestDoRevert:
    @staticmethod
    def _fake_completed(returncode: int, stderr: str = "") -> tuple[int, str]:
        return returncode, stderr

    def test_revert_with_no_state_and_no_explicit(self, tmp_path: Path) -> None:
        """No previous_version recorded and no explicit version → message + return."""
        with (
            patch("pathlib.Path.home", return_value=tmp_path),
            patch("mcp_synology.cli.version._get_current_version", return_value="0.5.0"),
            patch("mcp_synology.cli.version._run_limited") as run,
        ):
            v._do_revert(None)
        run.assert_not_called()

    def test_revert_with_target_version_uv_installer(self, tmp_path: Path) -> None:
        with (
            patch("pathlib.Path.home", return_value=tmp_path),
            patch("mcp_synology.cli.version._get_current_version", return_value="0.5.0"),
            patch("mcp_synology.cli.version._detect_installer", return_value="uv"),
            patch(
                "mcp_synology.cli.version._run_limited", return_value=self._fake_completed(0)
            ) as run,
        ):
            v._do_revert("0.4.1")
        cmd = run.call_args.args[0]
        assert cmd[:4] == ["uv", "tool", "install", "--force"]
        assert any("==0.4.1" in arg for arg in cmd)

    def test_revert_with_target_version_pipx_installer(self, tmp_path: Path) -> None:
        with (
            patch("pathlib.Path.home", return_value=tmp_path),
            patch("mcp_synology.cli.version._get_current_version", return_value="0.5.0"),
            patch("mcp_synology.cli.version._detect_installer", return_value="pipx"),
            patch(
                "mcp_synology.cli.version._run_limited", return_value=self._fake_completed(0)
            ) as run,
        ):
            v._do_revert("0.4.1")
        cmd = run.call_args.args[0]
        assert cmd[:3] == ["pipx", "install", "--force"]
        assert any("==0.4.1" in arg for arg in cmd)

    def test_revert_under_uvx_says_there_is_nothing_to_revert(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        # uvx has nothing installed; the client's config names what it runs (#635 pre-QA r1).
        with (
            patch("pathlib.Path.home", return_value=tmp_path),
            patch("mcp_synology.cli.version._get_current_version", return_value="0.5.0"),
            patch("mcp_synology.cli.version._detect_installer", return_value="uvx"),
            patch("mcp_synology.cli.version._run_limited") as run,
        ):
            v._do_revert("0.4.1")
        run.assert_not_called()
        out = capsys.readouterr().out
        assert "This copy runs through uvx, so there's nothing installed to revert" in out
        assert "uvx mcp-synology@0.4.1 serve" in out  # the version given (pre-QA r2)

    def test_revert_under_uvx_with_no_version_names_the_placeholder(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        with (
            patch("pathlib.Path.home", return_value=tmp_path),
            patch("mcp_synology.cli.version._detect_installer", return_value="uvx"),
            patch("mcp_synology.cli.version._run_limited") as run,
        ):
            v._do_revert(None)
        run.assert_not_called()
        assert "uvx mcp-synology@<version> serve" in capsys.readouterr().out

    def test_revert_under_uvx_checks_the_version_given(self, tmp_path: Path) -> None:
        # As for any version given (#635 pre-QA r3).
        with (
            patch("pathlib.Path.home", return_value=tmp_path),
            patch("mcp_synology.cli.version._detect_installer", return_value="uvx"),
            patch("mcp_synology.cli.version._run_limited") as run,
            pytest.raises(click.ClickException),
        ):
            v._do_revert("latest")
        run.assert_not_called()

    def test_revert_with_unknown_installer(self, tmp_path: Path) -> None:
        with (
            patch("pathlib.Path.home", return_value=tmp_path),
            patch("mcp_synology.cli.version._get_current_version", return_value="0.5.0"),
            patch("mcp_synology.cli.version._detect_installer", return_value=None),
            patch("mcp_synology.cli.version._run_limited") as run,
        ):
            v._do_revert("0.4.1")
        run.assert_not_called()

    def test_revert_uses_previous_version_from_state(self, tmp_path: Path) -> None:
        # Pre-populate state with a previous_version
        state_dir = tmp_path / ".local" / "state" / "mcp-synology"
        state_dir.mkdir(parents=True)
        (state_dir / "global.yaml").write_text("previous_version: 0.4.1\n")

        with (
            patch("pathlib.Path.home", return_value=tmp_path),
            patch("mcp_synology.cli.version._get_current_version", return_value="0.5.0"),
            patch("mcp_synology.cli.version._detect_installer", return_value="uv"),
            patch(
                "mcp_synology.cli.version._run_limited", return_value=self._fake_completed(0)
            ) as run,
        ):
            v._do_revert(None)
        cmd = run.call_args.args[0]
        assert any("==0.4.1" in arg for arg in cmd)

    def test_revert_to_current_version_is_noop(self, tmp_path: Path) -> None:
        with (
            patch("pathlib.Path.home", return_value=tmp_path),
            patch("mcp_synology.cli.version._get_current_version", return_value="0.4.1"),
            patch("mcp_synology.cli.version._run_limited") as run,
        ):
            v._do_revert("0.4.1")
        run.assert_not_called()

    def test_revert_subprocess_failure(self, tmp_path: Path) -> None:
        with (
            patch("pathlib.Path.home", return_value=tmp_path),
            patch("mcp_synology.cli.version._get_current_version", return_value="0.5.0"),
            patch("mcp_synology.cli.version._detect_installer", return_value="uv"),
            patch(
                "mcp_synology.cli.version._run_limited",
                return_value=self._fake_completed(1, stderr="bad"),
            ),
        ):
            # Just verify it doesn't crash; the function returns None either way
            v._do_revert("0.4.1")

    def test_a_hung_revert_is_stopped(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """#934: nothing is recorded (auto-upgrade stays as it was), and it says how to
        finish by hand."""
        hung = subprocess.TimeoutExpired(cmd=["pipx"], timeout=v.INSTALLER_TIMEOUT)
        with (
            patch("pathlib.Path.home", return_value=tmp_path),
            patch("mcp_synology.cli.version._get_current_version", return_value="0.5.0"),
            patch("mcp_synology.cli.version._detect_installer", return_value="pipx"),
            patch("mcp_synology.cli.version._run_limited", side_effect=hung),
        ):
            v._save_global_state({"auto_upgrade": True, "previous_version": "0.4.1"})
            v._do_revert(None)
            state = v._load_global_state()
        assert state.get("auto_upgrade") is True and state.get("previous_version") == "0.4.1"
        err = capsys.readouterr().err
        assert "Revert stopped: pipx didn't finish" in err
        assert "pipx install --force mcp-synology==0.4.1" in err

    def test_revert_rejects_invalid_explicit_version(self, tmp_path: Path) -> None:
        """Malformed --revert <VER> raises ClickException and never shells out."""
        with (
            patch("pathlib.Path.home", return_value=tmp_path),
            patch("mcp_synology.cli.version._get_current_version", return_value="0.5.0"),
            patch("mcp_synology.cli.version._run_limited") as run,
            pytest.raises(click.ClickException),
        ):
            v._do_revert("latest")
        run.assert_not_called()

    def test_revert_rejects_invalid_state_previous_version(self, tmp_path: Path) -> None:
        """Corrupt previous_version in global state is rejected, not handed to pip."""
        state_dir = tmp_path / ".local" / "state" / "mcp-synology"
        state_dir.mkdir(parents=True)
        (state_dir / "global.yaml").write_text("previous_version: '1.0.0; rm -rf /'\n")

        with (
            patch("pathlib.Path.home", return_value=tmp_path),
            patch("mcp_synology.cli.version._get_current_version", return_value="0.5.0"),
            patch("mcp_synology.cli.version._run_limited") as run,
            pytest.raises(click.ClickException),
        ):
            v._do_revert(None)
        run.assert_not_called()

    def test_revert_success_clears_previous_and_disables_auto_upgrade(self, tmp_path: Path) -> None:
        state_dir = tmp_path / ".local" / "state" / "mcp-synology"
        state_dir.mkdir(parents=True)
        (state_dir / "global.yaml").write_text("previous_version: 0.4.1\nauto_upgrade: true\n")

        with (
            patch("pathlib.Path.home", return_value=tmp_path),
            patch("mcp_synology.cli.version._get_current_version", return_value="0.5.0"),
            patch("mcp_synology.cli.version._detect_installer", return_value="uv"),
            patch("mcp_synology.cli.version._run_limited", return_value=self._fake_completed(0)),
        ):
            v._do_revert(None)

        loaded = yaml.safe_load((state_dir / "global.yaml").read_text())
        assert loaded["previous_version"] is None
        assert loaded["auto_upgrade"] is False

    @pytest.mark.parametrize(
        "value",
        [
            "0.0.0" + "a" * 5000 + "!",
            "0.0.0" + "0" * 5000 + "!",
            "0.0.0a" + ".a1" * 3000 + "!",
            "0.0.0" + "-a" * 3000 + "-",
        ],
    )
    def test_long_invalid_input_fails_fast(self, value: str) -> None:
        """#206 (CodeQL py/redos): the old pattern took ~5 s at 26 characters and
        doubled with each one; these are thousands of characters long."""
        import time

        start = time.process_time()
        with pytest.raises(click.ClickException):
            v._validate_version_string(value)
        assert time.process_time() - start < 0.1


def test_a_failed_check_isnt_stamped_beside_another_process_fresh_answer(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Process A's due check waits on PyPI while B's succeeds; A's failure, recorded after,
    must not sit beside B's fresh answer, or every server re-checks hourly for a day
    (#787 pre-QA r5)."""
    import threading
    from datetime import UTC, timedelta

    monkeypatch.setattr(v, "_global_state_path", lambda: tmp_path / "global.yaml")
    old = (datetime.now(tz=UTC) - timedelta(days=2)).isoformat()
    v._save_global_state(
        {"last_version_check": old, "latest_known_version": "0.0.1", "latest_is_security": False}
    )
    a_in, a_go = threading.Event(), threading.Event()

    def pypi() -> str | None:
        if threading.current_thread().name == "A":
            a_in.set()
            a_go.wait(5)
            return None  # A: PyPI didn't answer
        return "99.0.0"

    with (
        patch.object(v, "_get_latest_pypi_version", side_effect=pypi),
        patch.object(v, "_is_security_release", return_value=False),
    ):
        a = threading.Thread(target=v.refresh_update_check, name="A")
        a.start()
        a_in.wait()
        v.refresh_update_check()  # B gets PyPI's answer meanwhile
        a_go.set()
        a.join()
    state = v._load_global_state()
    assert state["last_version_check"] != old
    assert "version_check_failed_at" not in state


def test_a_forced_check_that_fails_isnt_stamped_beside_a_fresh_answer(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """`mcp-synology --check-update` offline, an hour after a check that got PyPI's answer:
    no failure stamp, which would put every running server on hourly re-checks
    (#787 pre-QA r6)."""
    from datetime import UTC, timedelta

    monkeypatch.setattr(v, "_global_state_path", lambda: tmp_path / "global.yaml")
    fresh = (datetime.now(tz=UTC) - timedelta(hours=1)).isoformat()
    v._save_global_state({"last_version_check": fresh, "latest_known_version": "0.0.1"})
    with patch.object(v, "_get_latest_pypi_version", return_value=None):
        v.refresh_update_check(force=True)
    assert "version_check_failed_at" not in v._load_global_state()


def test_a_forced_check_that_fails_after_a_stale_one_is_stamped(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from datetime import UTC, timedelta

    monkeypatch.setattr(v, "_global_state_path", lambda: tmp_path / "global.yaml")
    stale = (datetime.now(tz=UTC) - timedelta(days=2)).isoformat()
    v._save_global_state({"last_version_check": stale, "latest_known_version": "0.0.1"})
    with patch.object(v, "_get_latest_pypi_version", return_value=None):
        v.refresh_update_check(force=True)
    assert "version_check_failed_at" in v._load_global_state()
