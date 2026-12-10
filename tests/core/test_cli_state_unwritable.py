"""#455: a state file that can't be written never stops a command from starting.

The version tracking for ``--revert`` and the auto-upgrade check write
``~/.local/state/mcp-synology/global.yaml`` under a lock before every command. With a home
that can't be written (a read-only container, a sandboxed client), the lock's ``mkdir`` or
the save raised and every command, ``serve`` included, ended in a traceback. The state
folder here sits under a regular file, so ``mkdir`` raises ``NotADirectoryError`` whoever
runs the tests (root ignores a mode-555 folder).
"""

from __future__ import annotations

import os
import sys
from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest
from click.testing import CliRunner

from mcp_synology.cli import version as v
from mcp_synology.cli.main import main

if TYPE_CHECKING:
    from pathlib import Path

NOTE = "Note: couldn't record the running version for --revert"


@pytest.fixture
def unwritable_state(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    blocker = tmp_path / "not-a-folder"
    blocker.write_text("a file where the state folder would go")
    path = blocker / "state" / "global.yaml"
    monkeypatch.setattr(v, "_global_state_path", lambda: path)
    return path


def _run(*args: str) -> object:
    return CliRunner().invoke(main, list(args), catch_exceptions=False)


def test_a_command_starts_and_says_what_wasn_t_recorded(unwritable_state: Path) -> None:
    result = _run()
    assert result.exit_code == 0, result.output  # type: ignore[attr-defined]
    assert "Usage:" in result.stdout  # type: ignore[attr-defined]
    note = [line for line in result.stderr.splitlines() if line.startswith(NOTE)]  # type: ignore[attr-defined]
    assert len(note) == 1, result.stderr  # type: ignore[attr-defined]
    assert "global.yaml" in note[0]
    assert "Traceback" not in result.output  # type: ignore[attr-defined]


def test_serve_starts_and_writes_nothing_to_its_streams(unwritable_state: Path) -> None:
    """serve's stdout is the MCP stream and its stderr the client's log: nothing is written
    there for bookkeeping. ``serve --help`` runs the group's bookkeeping, then serve's
    option parsing, without starting a server."""
    result = _run("serve", "--help")
    assert result.exit_code == 0, result.output  # type: ignore[attr-defined]
    assert "Start the MCP server" in result.stdout  # type: ignore[attr-defined]
    assert result.stderr == ""  # type: ignore[attr-defined]


def test_the_auto_upgrade_check_is_skipped(
    unwritable_state: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With auto-upgrade on (read from a state file that can be read but not written), the
    check is skipped with a note, not run."""
    monkeypatch.setattr(v, "_load_global_state", lambda: {"auto_upgrade": True})
    with (
        patch("mcp_synology.cli.main.detect_installer", return_value="uv"),
        patch("mcp_synology.cli.main._check_for_update") as check,
        patch("mcp_synology.cli.main._do_auto_upgrade") as upgrade,
    ):
        result = _run()
    assert result.exit_code == 0, result.output  # type: ignore[attr-defined]
    assert "Note: couldn't check for an automatic upgrade" in result.stderr  # type: ignore[attr-defined]
    check.assert_not_called()
    upgrade.assert_not_called()


def test_a_setting_that_can_t_be_saved_is_an_error(unwritable_state: Path) -> None:
    result = _run("--auto-upgrade", "enable")
    assert result.exit_code == 1, result.output  # type: ignore[attr-defined]
    assert result.stderr.startswith("Couldn't save the auto-upgrade setting: ")  # type: ignore[attr-defined]
    assert "Auto-upgrade enabled" not in result.output  # type: ignore[attr-defined]


def test_check_update_says_why_it_couldn_t(unwritable_state: Path) -> None:
    with patch.object(v, "_get_latest_pypi_version", return_value="99.0.0"):
        result = _run("--check-update")
    assert result.exit_code == 1, result.output  # type: ignore[attr-defined]
    assert result.stderr.startswith("Couldn't check for updates: ")  # type: ignore[attr-defined]


def test_a_revert_that_can_t_turn_auto_upgrade_off_says_so(
    unwritable_state: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        v, "_load_global_state", lambda: {"auto_upgrade": True, "previous_version": "0.1.0"}
    )
    done = type("Done", (), {"returncode": 0, "stderr": ""})()
    with (
        patch.object(v, "_detect_installer", return_value="uv"),
        patch.object(v.subprocess, "run", return_value=done),
    ):
        result = _run("--revert")
    assert result.exit_code == 0, result.output  # type: ignore[attr-defined]
    assert "Reverted to 0.1.0" in result.stdout  # type: ignore[attr-defined]
    assert "Note: couldn't turn auto-upgrade off after the revert" in result.stderr  # type: ignore[attr-defined]
    assert "--auto-upgrade disable turns it off" in result.stderr  # type: ignore[attr-defined]
    assert "Auto-upgrade has been disabled" not in result.output  # type: ignore[attr-defined]


@pytest.mark.skipif(
    sys.platform == "win32" or os.geteuid() == 0, reason="a mode-555 home binds only non-root"
)
def test_a_read_only_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The case #455 reports: HOME at mode 555, through Path.home()."""
    home = tmp_path / "home"
    home.mkdir()
    home.chmod(0o555)
    monkeypatch.setenv("HOME", str(home))
    try:
        result = _run()
    finally:
        home.chmod(0o755)
    assert result.exit_code == 0, result.output  # type: ignore[attr-defined]
    assert NOTE in result.stderr  # type: ignore[attr-defined]
    assert "Permission denied" in result.stderr  # type: ignore[attr-defined]
