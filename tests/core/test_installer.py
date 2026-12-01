"""The command advice names is the one that runs this copy (#635)."""

from __future__ import annotations

import subprocess
import sys
from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest

from mcp_synology.core.installer import cli_command, detect_installer

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize(
    ("installer", "command"),
    [
        ("uvx", "uvx mcp-synology"),
        ("uv", "mcp-synology"),
        ("pipx", "mcp-synology"),
        (None, "mcp-synology"),
    ],
)
def test_the_command_follows_the_installer(installer: str | None, command: str) -> None:
    with patch("mcp_synology.core.installer.detect_installer", return_value=installer):
        assert cli_command() == command


@pytest.mark.parametrize(
    ("prefix", "command"),
    [
        ("/home/me/.cache/uv/archive-v0/AbCdEf", "uvx mcp-synology"),
        ("C:\\Users\\me\\AppData\\Local\\uv\\cache\\archive-v0\\AbCd", "uvx mcp-synology"),
        ("/home/me/.local/share/uv/tools/mcp-synology", "mcp-synology"),
    ],
)
def test_advice_built_at_import_names_the_command(prefix: str, command: str) -> None:
    """Run as uvx runs it: the messages built when the package is imported, the server's and
    `setup`'s, name `uvx mcp-synology` (#635). A fresh interpreter, so the import happens
    under that prefix."""
    code = "\n".join(
        [
            "import sys",
            f"sys.prefix = {prefix!r}",
            "from mcp_synology.core.errors import CHECK_COMMAND, CHECK_NO_FILE, SETUP_COMMAND",
            "from mcp_synology.core.auth import _RECORD_HOST",
            "print(SETUP_COMMAND); print(CHECK_COMMAND); print(CHECK_NO_FILE); print(_RECORD_HOST)",
        ]
    )
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    ).stdout.splitlines()
    assert out == [
        f"'{command} setup --config <your config file>'",
        f"'{command} check --config <your config file>'",
        f"{command} check",
        f"'{command} check --config <full path to your config file>'",
    ]


# ---------- detect_installer (moved from cli/version.py, #635) ----------


@pytest.fixture
def _no_venv(monkeypatch: pytest.MonkeyPatch) -> None:
    """Run as a system interpreter (not a venv), so detect_installer consults PATH."""
    monkeypatch.setattr("sys.prefix", "/usr")
    monkeypatch.setattr("sys.base_prefix", "/usr")


@pytest.mark.usefixtures("_no_venv")
class TestDetectInstaller:
    def test_uv_path(self) -> None:
        with patch("shutil.which", return_value="/home/me/.local/share/uv/tools/mcp-synology"):
            assert detect_installer() == "uv"

    def test_pipx_path(self) -> None:
        with patch("shutil.which", return_value="/home/me/.local/pipx/venvs/mcp-synology/bin/x"):
            assert detect_installer() == "pipx"

    def test_unknown_path(self) -> None:
        with patch("shutil.which", return_value="/usr/local/bin/mcp-synology"):
            assert detect_installer() is None

    def test_not_on_path(self) -> None:
        with patch("shutil.which", return_value=None):
            assert detect_installer() is None

    @pytest.mark.parametrize(
        ("prefix", "installer"),
        [
            ("/home/me/.local/share/uv/tools/mcp-synology", "uv"),
            ("/home/me/.cache/uv/archive-v0/AbCdEf", "uvx"),
            ("/home/me/.local/pipx/venvs/mcp-synology", "pipx"),
        ],
    )
    def test_running_interpreter_wins_over_path(self, prefix: str, installer: str) -> None:
        # An MCP client may start the server by full path; PATH can hold another copy.
        with (
            patch("sys.prefix", prefix),
            patch("shutil.which", return_value="/usr/local/bin/mcp-synology"),
        ):
            assert detect_installer() == installer

    def test_windows_uvx_cache(self) -> None:
        prefix = "C:\\Users\\me\\AppData\\Local\\uv\\cache\\archive-v0\\AbCd"
        with patch("sys.prefix", prefix):
            assert detect_installer() == "uvx"

    def test_a_plain_venv_ignores_path(self) -> None:
        # A venv isn't the uv tool copy that happens to be on PATH.
        with (
            patch("sys.prefix", "/home/me/project/.venv"),
            patch("shutil.which", return_value="/home/me/.local/share/uv/tools/mcp-synology/x"),
        ):
            assert detect_installer() is None

    def test_a_uvx_cache_moved_elsewhere_is_still_uvx(self, tmp_path: Path) -> None:
        # UV_CACHE_DIR or --cache-dir: no /uv/ in the path, but uv's cache layout
        # (#635 pre-QA r1).
        (tmp_path / "CACHEDIR.TAG").write_text("Signature: 8a477f597d28d172789f06886806bc55\n")
        env = tmp_path / "archive-v0" / "AbCdEf"
        env.mkdir(parents=True)
        with patch("sys.prefix", str(env)):
            assert detect_installer() == "uvx"

    def test_an_archive_folder_without_uvs_tag_isnt_uvx(self, tmp_path: Path) -> None:
        env = tmp_path / "archive-v0" / "AbCdEf"
        env.mkdir(parents=True)
        with (
            patch("sys.prefix", str(env)),
            patch("shutil.which", return_value=None),
        ):
            assert detect_installer() is None
