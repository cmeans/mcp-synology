"""The ``setup`` command: which of its flows runs."""

from __future__ import annotations

import os
import sys

import click

from mcp_synology.cli.logging_ import _init_early_logging
from mcp_synology.cli.output import say
from mcp_synology.cli.setup.credentials import _setup_credential_flow
from mcp_synology.cli.setup.folder import _list_configurations
from mcp_synology.cli.setup.interactive import _setup_interactive
from mcp_synology.cli.startup import escape_what_stdout_cant_encode, load_or_exit


@click.command()
@click.option("-c", "--config", type=click.Path(), help="Path to config file")
@click.option("-l", "--list", "list_configs", is_flag=True, help="List existing configurations")
@click.option("-v", "--verbose", is_flag=True, help="Enable debug logging")
def setup(config: str | None, list_configs: bool, verbose: bool) -> None:
    """Interactive credential setup and 2FA bootstrap."""
    escape_what_stdout_cant_encode()
    _init_early_logging(verbose=verbose)

    if list_configs:
        _list_configurations()
        return

    # Every path below asks something. A pipe can answer, but with stdin closed, as under cron,
    # the first question was a traceback (pre-QA on #559).
    if sys.stdin is None:
        say(
            "Error: setup asks questions, and stdin is closed. Run it at a terminal.",
            fg="red",
            err=True,
        )
        sys.exit(1)

    # If --config is given, use the existing config-file flow
    if config is not None:  # an empty --config is an error there, not "no flag"
        _setup_with_config(config, verbose)
        return

    # Try to load an existing config via discovery
    try:
        app_config = load_or_exit(None, configure_logging=False, missing_raises=True)
    except FileNotFoundError as e:
        # A file named by MCP_SYNOLOGY_CONFIG must exist: creating a config elsewhere
        # would ignore the variable without a word (#499).
        if os.environ.get("MCP_SYNOLOGY_CONFIG") is not None:
            say(f"Error: {e}", fg="red", err=True)
            sys.exit(1)
        # No config file found — enter interactive creation mode. One that's there and isn't
        # loaded is named, since "no file found" would be false (#552). Imported here: no command,
        # `--version` included, loads the config code at import (`test_config_parity.py`).
        from mcp_synology.core.config.discovery import WorkingFolderConfigNotLoadedError

        _setup_interactive(
            verbose, str(e) if isinstance(e, WorkingFolderConfigNotLoadedError) else None
        )
        return

    # Config file exists — do credential setup against it
    _setup_credential_flow(app_config, verbose)


def _setup_with_config(config_path_str: str, verbose: bool) -> None:
    """Setup using an explicit config file path."""
    app_config = load_or_exit(config_path_str, configure_logging=False)

    _setup_credential_flow(app_config, verbose)
