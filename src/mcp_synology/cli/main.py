"""Main click group, global flags, and serve subcommand."""

from __future__ import annotations

import logging
import os
from typing import Any

import click

from mcp_synology import __version__
from mcp_synology.cli.logging_ import _init_early_logging
from mcp_synology.cli.output import say
from mcp_synology.cli.startup import load_or_exit
from mcp_synology.cli.version import (
    _do_auto_upgrade,
    _do_revert,
    _get_current_version,
    _upgrade_hint,
    check_without_cache,
    refresh_update_check,
    set_state,
    state_write_problem,
    update_notice,
    update_state,
    upgrade_to,
)
from mcp_synology.core.installer import detect_installer


def _auto_upgrade_if_newer() -> None:
    """Upgrade when PyPI has a newer version; a state file that can't be used is a note, and
    nothing is upgraded on a check that wasn't recorded (#455). PyPI is asked outside the
    state's lock (#875)."""
    try:
        latest = upgrade_to()
    except OSError as e:
        problem = state_write_problem(e)
        say(f"Note: couldn't check for an automatic upgrade ({problem}).", err=True)
        return
    if latest:
        _do_auto_upgrade()


@click.group(context_settings={"help_option_names": ["-h", "--help"]}, invoke_without_command=True)
@click.version_option(__version__, "-v", "--version", prog_name="mcp-synology")
@click.option("--check-update", is_flag=True, help="Check PyPI for a newer version")
@click.option(
    "--auto-upgrade",
    type=click.Choice(["enable", "disable"]),
    help="Enable or disable automatic upgrades",
)
@click.option(
    "--revert",
    nargs=1,
    required=False,
    default=None,
    metavar="[VERSION]",
    is_flag=False,
    flag_value="__PREVIOUS__",
    help="Revert to previous or specified version",
)
@click.pass_context
def main(
    ctx: click.Context,
    check_update: bool,
    auto_upgrade: str | None,
    revert: str | None,
) -> None:
    """mcp-synology — MCP server for Synology NAS."""
    if check_update:
        current = _get_current_version()
        try:
            latest, security, _ = refresh_update_check(force=True)
        except OSError as e:
            # The check reads and saves its cache under the state lock (#455). Without it,
            # PyPI is still asked: the user asked for a check, not for the cache.
            problem = state_write_problem(e)
            say(f"Note: couldn't use the update check's cache ({problem}).", err=True)
            latest, security = check_without_cache(current)
        if latest:
            # The same text the update notice and `check` give (#314): the upgrade command
            # for this install, and whether it's a security release.
            say(update_notice(latest, security=security, for_model=False))
        else:
            say(f"You are running the latest version ({current}).")
        ctx.exit()

    if auto_upgrade == "enable" and detect_installer() == "uvx":
        # Nothing is installed for it to upgrade (#635 pre-QA r2).
        say(f"This copy runs through uvx, so there's nothing to auto-upgrade: {_upgrade_hint()}.")
        ctx.exit()

    if auto_upgrade is not None:
        # A setting the user asked for: not saving it is an error, not a note (#455).
        try:
            state = set_state(lambda state: state.update(auto_upgrade=auto_upgrade == "enable"))
        except OSError as e:
            say(
                f"Couldn't save the auto-upgrade setting: {state_write_problem(e)}",
                fg="red",
                err=True,
            )
            ctx.exit(1)
        status = "enabled" if state["auto_upgrade"] else "disabled"
        say(f"Auto-upgrade {status}.")
        ctx.exit()

    if revert is not None:
        _do_revert(None if revert == "__PREVIOUS__" else revert)
        ctx.exit()

    # Track version changes for --revert. Best effort (#455): a home that can't be written
    # must not stop serve, or any other command, from starting.
    interactive = ctx.invoked_subcommand != "serve"

    def track(state: dict[str, Any]) -> None:
        current = _get_current_version()
        last_known = state.get("running_version")
        if last_known and last_known != current:
            state["previous_version"] = last_known
        state["running_version"] = current

    # Not saved: what the file holds is still read, so auto-upgrade's own note says it can't run.
    _, state = update_state("record the running version for --revert", track, tell=interactive)

    # Auto-upgrade check — only on interactive commands, not serve
    # (serve is launched by Claude Desktop; upgrading mid-launch is risky). Not under uvx,
    # which has nothing installed: a flag left by a uv tool or pipx copy would only print
    # that on every run (#635 pre-QA r3).
    if (
        state.get("auto_upgrade")
        and ctx.invoked_subcommand != "serve"
        and detect_installer() != "uvx"
    ):
        _auto_upgrade_if_newer()

    if ctx.invoked_subcommand is None:
        say(ctx.get_help())


@main.command()
@click.option("-c", "--config", type=click.Path(), help="Path to config file")
def serve(config: str | None) -> None:
    """Start the MCP server (launched by Claude Desktop)."""
    _init_early_logging()

    from mcp_synology.server import create_server

    app_config = load_or_exit(config)

    server = create_server(app_config)
    try:
        server.run(transport="stdio")
    except SystemExit as e:
        # SIGTERM or SIGINT ended the run (install_signal_handlers). The lifespan has
        # already logged out of DSM, but the stdio reader thread is still blocked on
        # stdin, and joining it at interpreter exit would hang forever (#402). Flush
        # the logs and leave without joining it.
        if e.code is not None and not isinstance(e.code, int):
            say(str(e.code), err=True)
        logging.shutdown()
        os._exit(0 if e.code is None else e.code if isinstance(e.code, int) else 1)


# Import and attach subcommands — avoids circular imports since
# setup/command.py and check.py define standalone @click.command() functions.
from mcp_synology.cli.check import check  # noqa: E402
from mcp_synology.cli.setup.command import setup  # noqa: E402

main.add_command(setup)
main.add_command(check)
