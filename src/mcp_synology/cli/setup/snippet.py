"""The Claude Desktop config snippet."""

from __future__ import annotations

import json
import os
import shutil
import sys
from typing import TYPE_CHECKING, Any

from mcp_synology.cli.output import say

if TYPE_CHECKING:
    from pathlib import Path


def _emit_claude_desktop_snippet(
    config: Any, config_path: Path, credentials_env: dict[str, str] | None = None
) -> None:
    """Print a Claude Desktop JSON snippet for the user to copy. ``credentials_env``: the
    variables to set when there's no keyring to read them from, with a placeholder for
    the password."""
    uvx_path = shutil.which("uvx") or "<path-to-uvx>"

    server_entry: dict[str, Any] = {
        "command": uvx_path,
        "args": [
            "mcp-synology",
            "serve",
            "--config",
            str(config_path),
        ],
    }

    # On Linux, include DBUS_SESSION_BUS_ADDRESS so the server process
    # can access the OS keyring (GNOME Keyring / KWallet via D-Bus).
    # Use the env var if set, otherwise construct the standard systemd path.
    if sys.platform == "linux":
        dbus_addr = os.environ.get("DBUS_SESSION_BUS_ADDRESS")
        if not dbus_addr:
            dbus_addr = f"unix:path=/run/user/{os.getuid()}/bus"
        server_entry["env"] = {"DBUS_SESSION_BUS_ADDRESS": dbus_addr}
    if credentials_env:
        server_entry.setdefault("env", {}).update(credentials_env)

    from mcp_synology.server.validation import server_name_problem, suggested_server_name

    snippet = {"mcpServers": {suggested_server_name(config): server_entry}}
    say("\nAdd this to your Claude Desktop config (claude_desktop_config.json):\n")
    say(json.dumps(snippet, indent=2))
    problem = server_name_problem(config)
    if problem:
        say(f"\nWarning: {problem}", fg="yellow", err=True)
