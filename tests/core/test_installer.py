"""The command advice names is the one that runs this copy (#635)."""

from __future__ import annotations

import subprocess
import sys
from unittest.mock import patch

import pytest

from mcp_synology.core.installer import cli_command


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
