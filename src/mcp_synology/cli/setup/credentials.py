"""Storing the credentials for a config that exists, and what both flows ask and say."""

from __future__ import annotations

import asyncio
import os
import sys
from typing import TYPE_CHECKING, Any, NoReturn

import click

from mcp_synology.cli.logging_ import _configure_logging
from mcp_synology.cli.output import say
from mcp_synology.cli.setup.keyring_entry import _may_replace_entry, _store_keyring
from mcp_synology.cli.setup.login import Login, log_in
from mcp_synology.core.errors import CLI

if TYPE_CHECKING:
    from mcp_synology.core.config.models import AppConfig


def _setup_credential_flow(app_config: Any, verbose: bool) -> None:
    """Credential setup flow for an existing config."""
    from mcp_synology.core.config.models import AppConfig

    if not isinstance(app_config, AppConfig):
        raise RuntimeError("Expected AppConfig instance")

    if not verbose:
        _configure_logging(app_config.logging.level, app_config.logging.file)

    if app_config.connection is None:
        raise RuntimeError("Config missing connection settings")
    say(f"Setting up credentials for {app_config.display_name}")
    say(f"  Host: {app_config.connection.host}:{app_config.connection.port}")
    say(f"  Instance: {app_config.instance_id}")
    say()

    service = f"mcp-synology/{app_config.instance_id}"
    instance = str(app_config.instance_id)
    connection = app_config.connection
    if not _may_replace_entry(service, connection.host, connection.port, instance, app_config):
        return

    username = _ask_username(app_config.auth.username)
    password = click.prompt("DSM password", hide_input=True)

    login = _log_in_first(app_config, username, password, "Attempting login...")
    if not _store_keyring(
        service, username, password, connection.host, connection.port, login.device_id
    ):
        from mcp_synology.core.config.discovery import quoted_path
        from mcp_synology.core.errors import CHECK_NO_FILE

        # On variables alone (the Docker path) there's no file, and the bare command finds them.
        path = app_config._source_path
        if path:
            say(f"With those variables set, test it: {CLI} check --config {quoted_path(path)}")
        else:
            say(
                "With those variables and the server's SYNOLOGY_HOST, SYNOLOGY_HTTPS and "
                f"SYNOLOGY_PORT set, test it: {CHECK_NO_FILE}"
            )
        _echo_two_fa_advice()


def _log_in_first(
    config: AppConfig, username: str, password: str, lead: str, *, hostname: bool = False
) -> Login:
    """Check the credentials before they're stored, so a mistyped password can't replace a working
    one (#454): what the login gave. Exits when DSM refuses them. With no keyring there's nowhere
    to keep the result, so nothing is sent."""
    from mcp_synology.core.auth import no_keyring_here

    if no_keyring_here():
        return Login()
    say(f"\n{lead}")
    login = asyncio.run(log_in(config, username, password, hostname=hostname))
    if login is None:
        _exit_nothing_changed()
    return login


def _echo_two_fa_advice() -> None:
    """After the file exists: the advice says to copy it (pre-QA)."""
    from mcp_synology.core.auth import no_keyring_2fa_advice, no_keyring_here

    if no_keyring_here():
        say(f"\nIf this account uses 2FA: {no_keyring_2fa_advice(cli=True)}.")


def _ask_username(config_username: str | None) -> str:
    """The DSM username, asked for; the one the server will use when the config sets it (#624).

    ``config_username`` is the loaded config's ``auth.username``, ``SYNOLOGY_USERNAME``
    already applied and checked by the config's validation. The server takes it before the
    keyring's (``core/auth.py``), so a different answer here would store one account's password
    for another account's login: the server's first login would fail, counting toward DSM's
    Auto Block, with nothing saying why. That name is offered as the default, and any other
    answer is refused and asked again, before anything is sent or stored. A new config (None
    here) has no username, so any answer goes, as before: the terminal's variables aren't
    necessarily the MCP client's (``docs/credentials.md``).
    """

    def present(value: str | None) -> str | None:
        # As the server reads each credential (core/auth.py): a blank one is unset.
        return value if value and value.strip() else None

    fixed = present(config_username)
    if fixed is None:
        return str(click.prompt("DSM username")).strip()
    from_env = present(os.environ.get("SYNOLOGY_USERNAME")) is not None
    where = "SYNOLOGY_USERNAME is set to" if from_env else "The config's auth.username is"
    # The name exactly as the server sends it, escaped when it's padded or could move the
    # terminal or forge a line (#541), the same in the prompt and the refusal.
    shown = fixed if fixed.isprintable() and fixed == fixed.strip() else repr(fixed)
    while True:
        answer = str(
            click.prompt(f"DSM username [{shown}]", default=fixed.strip(), show_default=False)
        ).strip()
        if answer == fixed.strip():
            return fixed
        say(
            f"{where} {shown}, and that's the account the server logs in as, so its password "
            "is the one to store here. Answer that name exactly, or stop (Ctrl-C) and change "
            "that setting first to use another account. Nothing was sent or stored.",
            err=True,
        )


def _exit_nothing_changed() -> NoReturn:
    """After a failed login, which has said why: nothing was written, and a script can tell."""
    say("Nothing was changed.", err=True)
    sys.exit(1)
