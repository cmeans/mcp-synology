"""Making a config by asking for it."""

from __future__ import annotations

import os
import sys
from typing import TYPE_CHECKING, Any

import click
import yaml

from mcp_synology.cli.output import say
from mcp_synology.cli.setup import folder
from mcp_synology.cli.setup.certificate import _choose_certificate_trust
from mcp_synology.cli.setup.credentials import (
    _ask_username,
    _echo_two_fa_advice,
    _log_in_first,
)
from mcp_synology.cli.setup.folder import _shown_name
from mcp_synology.cli.setup.keyring_entry import _may_replace_entry, _store_keyring
from mcp_synology.cli.setup.snippet import _emit_claude_desktop_snippet
from mcp_synology.core.errors import CLI

if TYPE_CHECKING:
    from pathlib import Path

    from mcp_synology.core.config.models import AppConfig


def _setup_interactive(not_loaded: str | None = None) -> None:
    """Interactive setup when no config file is loaded. ``not_loaded`` says why one that's there
    isn't.

    Nothing is written until every question is answered and, when there's a keyring, DSM has
    accepted the login (#536, #454). Then the config is written, and the keyring last (#877):
    stopping before that leaves both as they were, and a config with no credentials stored is
    one ``setup --config`` fixes.
    """
    from mcp_synology.core.config.discovery import quoted_path
    from mcp_synology.core.config.warnings import warn_if_proxied

    if not_loaded:
        say(f"{not_loaded}\n\nTo make a new config at the home location instead:\n")
    else:
        say("No configuration file found. Let's create one.\n")

    host = _ask_host()
    use_https, port = _ask_https_and_port()
    permission = click.prompt(
        "File Station permission",
        type=click.Choice(["read", "write"]),
        default="read",
    )
    instance_id = _instance_id_for(host)
    alias = _ask_alias()

    conn: dict[str, Any] = {"host": host}
    if port != _default_port(use_https):
        conn["port"] = port
    if use_https:
        conn["https"] = True
        _choose_certificate_trust(host, port, conn)
    config_dict: dict[str, Any] = {
        "schema_version": 1,
        "instance_id": instance_id,
        "connection": conn,
        "modules": {
            "filestation": {
                "enabled": True,
                "permission": permission,
            }
        },
    }
    if alias:
        config_dict["alias"] = alias
    app_config = _validated(config_dict)
    # This path doesn't go through load_config. Before the password is typed (#558).
    if app_config.connection is None:  # built from `conn` just above
        raise RuntimeError("Config missing connection settings")
    warn_if_proxied(app_config.connection)

    service = f"mcp-synology/{instance_id}"
    if not _may_replace_entry(service, host, port, instance_id):
        return
    config_path = folder._CONFIG_DIR / f"{instance_id}.yaml"
    if config_path.exists() and not click.confirm(
        f"\n{config_path} already exists{_points_at(config_path)}. Overwrite?", default=False
    ):
        say("Aborted.")
        return

    say()
    username = _ask_username(None)
    password = click.prompt("DSM password", hide_input=True)
    login = _log_in_first(app_config, username, password, "Connecting to NAS...", hostname=True)
    if not alias and _takes_hostname_as_alias(config_dict, login.hostname):
        config_dict["alias"] = login.hostname
        app_config = _validated(config_dict)

    _write_config(config_path, config_dict)
    try:
        keyring_ok = _store_keyring(service, username, password, host, port, login.device_id)
    except (SystemExit, KeyboardInterrupt):
        # It has said what's wrong and to run setup again; or Ctrl-C, which may have left the
        # entry partly written (pre-QA r2 on #877).
        say(
            f"The config is written, so run it as: {CLI} setup --config {quoted_path(config_path)}",
            err=True,
        )
        raise
    # Discovery reads config.yaml, not this file, so a bare `check` wouldn't find it.
    lead = "To use it, name it" if keyring_ok else "With those variables set, test it"
    say(f"{lead}: {CLI} check --config {quoted_path(config_path)}")

    _echo_two_fa_advice()

    # Emit Claude Desktop JSON snippet
    _emit_claude_desktop_snippet(
        app_config,
        config_path,
        None
        if keyring_ok
        else {"SYNOLOGY_USERNAME": username, "SYNOLOGY_PASSWORD": "<your password>"},
    )


def _ask_host() -> str:
    """The NAS's host, checked here by the config's own rule, so a URL, port or user name gets
    advice and another try instead of a failure after every other prompt (#471)."""
    from mcp_synology.core.config.host import host_message, host_problems

    while True:
        host = str(click.prompt("NAS host (IP or hostname)"))
        problems = host_problems(
            host,
            port_setting="type the port at the DSM port question",
            https_setting='answer yes to "Use HTTPS?"',
            ipv6_form="[fd00::1]",
            credentials_setting="are asked for after these questions",
        )
        if not problems:
            return host
        say(f"  The host {host_message(problems, hidden_note=False)}", fg="red", err=True)


def _default_port(https: bool) -> int:
    return 5001 if https else 5000


def _ask_https_and_port() -> tuple[bool, int]:
    # HTTPS by default (#193): DSM serves it on 5001 out of the box.
    use_https = click.confirm("Use HTTPS?", default=True)
    if not use_https:
        say(
            "  Plain HTTP: your DSM password and session cross the network unencrypted. "
            "Fine on a network you trust. To switch later: https://github.com/cmeans/mcp-synology/blob/main/docs/https.md",
            fg="yellow",
        )
    # A NAS on a custom port couldn't be set up interactively (#504 item 1): the host
    # takes no port, so it's asked for here, defaulting to DSM's.
    port = click.prompt("DSM port", default=_default_port(use_https), type=click.IntRange(1, 65535))
    return use_https, port


def _instance_id_for(host: str) -> str:
    """The instance ID, which names the file: derived from the host, or asked for."""
    from mcp_synology.core.config.models import _derive_instance_id, instance_id_problem

    instance_id = _derive_instance_id(host)
    if not instance_id_problem(instance_id):
        return instance_id
    # An IPv6 address, or a name with characters outside a-z, 0-9 and hyphens, gives no
    # usable ID: ask for one.
    say(
        "  This host gives no usable instance ID (its first part has characters other "
        "than letters a-z, digits and hyphens)."
    )
    while True:
        instance_id = str(
            click.prompt("Instance ID (names this config; lowercase letters, digits and hyphens)")
        ).lower()
        if not (problem := instance_id_problem(instance_id)):
            return instance_id
        # The file's "leave it out to derive it" advice doesn't apply here: this host
        # gives none (pre-QA r3).
        say(f"  That instance ID {'is empty' if not instance_id.strip() else problem}.")


def _ask_alias() -> str | None:
    from mcp_synology.core.config.models import alias_problem

    while True:
        answer = click.prompt("Alias (friendly name, optional)", default="", show_default=False)
        alias: str | None = answer.strip() or None
        if alias is None or not (problem := alias_problem(alias)):
            return alias
        say(f"  That alias {problem}")


def _validated(config_dict: dict[str, Any]) -> AppConfig:
    """The config, checked before anything is written. Exits when it's refused."""
    from pydantic import ValidationError

    from mcp_synology.core.config.errors import format_validation_error
    from mcp_synology.core.config.models import AppConfig

    try:
        return AppConfig(**config_dict)
    except ValidationError as e:
        # Screened like every config error: pydantic's own text quotes the input (#471).
        say(f"Error: {format_validation_error(e)}", fg="red", err=True)
        sys.exit(1)


def _takes_hostname_as_alias(config_dict: dict[str, Any], hostname: str) -> bool:
    """Offer the NAS's own name as the alias, when it can be one."""
    from mcp_synology.core.config.models import alias_problem

    return bool(
        hostname
        and not alias_problem(hostname)
        and _hostname_alias_fits(config_dict, hostname)
        and click.confirm(f'NAS reports hostname "{hostname}". Use as alias?', default=True)
    )


def _write_config(config_path: Path, config_dict: dict[str, Any]) -> None:
    """Write the config file atomically (closes #70). Exits when it can't."""
    from mcp_synology.core.fs import atomic_write_text

    raw_yaml = yaml.dump(config_dict, default_flow_style=False, sort_keys=False)
    try:
        atomic_write_text(config_path, "# Generated by mcp-synology setup\n" + raw_yaml)
    except OSError as e:
        # This path can now be reached with no login first, as on Docker. An unwritable home
        # stops earlier, at the state lock (#455).
        say(
            f"Couldn't write {_shown_name(config_path)}: {e.strerror}. Nothing was changed. "
            "Fix the folder and run this again.",
            fg="red",
            err=True,
        )
        sys.exit(1)
    say(f"\nConfig written to {config_path}")


# An existing config bigger than this isn't read for the Overwrite question.
_POINTS_AT_LIMIT = 1024 * 1024


def _points_at(config_path: Path) -> str:
    """Which NAS an existing config file points at, for the Overwrite question (#577).

    Only a regular file, read up to ``_POINTS_AT_LIMIT``: a named pipe would wait, a device
    could read forever. The host is shown only when it's a valid one (`host_problems`): a
    prompt is neither redacted nor escaped, and a host holding a login or a control
    character isn't valid."""
    import stat

    from mcp_synology.core.config.host import host_problems
    from mcp_synology.core.config.parsing import parse_config_text

    try:
        with config_path.open("rb") as f:
            if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                return " (it isn't a regular file)"
            raw = f.read(_POINTS_AT_LIMIT + 1)
        if len(raw) > _POINTS_AT_LIMIT:
            return " (it's too big to read)"
        data = parse_config_text(raw.decode("utf-8"))
    except Exception:  # noqa: BLE001 - any unreadable file is just "couldn't be read"
        return " (it couldn't be read)"
    connection = data.get("connection") if isinstance(data, dict) else None
    if not isinstance(connection, dict):
        return " (it names no host)"
    host = connection.get("host")
    if not isinstance(host, str) or not host:
        return " (it names no host)"
    if host_problems(host):
        return " (it names a host that isn't valid)"
    # Port and https as the config reads them (`port: "5443"`, `https: on`).
    from mcp_synology.core.config.models import ConnectionConfig

    try:
        read = ConnectionConfig.model_validate(
            {k: connection[k] for k in ("host", "port", "https") if k in connection}
        )
    except Exception:  # noqa: BLE001 - a value the config would refuse: no port to name
        return f" and points at {host}"
    port = read.port or (5001 if read.https else 5000)
    return f" and points at {host}:{port}"


def _hostname_alias_fits(config_dict: dict[str, Any], hostname: str) -> bool:
    """Whether the NAS's host name, as the alias, keeps the server name `setup` suggests within
    Claude Desktop's limit (#682). If not, it isn't offered, and setup says why: it would be
    offered and then warned about under the snippet."""
    from mcp_synology.core.config.models import AppConfig
    from mcp_synology.server.validation import server_name_problem, suggested_server_name

    candidate = AppConfig(**{**config_dict, "alias": hostname})
    if not server_name_problem(candidate):
        return True
    say(
        f"NAS reports hostname {hostname!r}; not offered as the alias: the server name it "
        f"gives, {suggested_server_name(candidate)!r}, is too long for Claude Desktop."
    )
    return False
