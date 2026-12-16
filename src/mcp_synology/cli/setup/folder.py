"""The folder setup writes configs to, and ``setup --list``."""

from __future__ import annotations

import fnmatch
import os
from pathlib import Path

import yaml

from mcp_synology.cli.output import say

_CONFIG_DIR = Path.home() / ".config" / "mcp-synology"


def _shown_name(name: str | Path) -> str:
    """A name from the disk, quoted if it could forge a line or move the terminal (#541)."""
    text = str(name)
    return text if text.isprintable() else repr(text)


def _list_configurations() -> None:
    """List existing configuration files in the config directory."""
    from mcp_synology.core.config.errors import format_yaml_error
    from mcp_synology.core.config.host import host_problems
    from mcp_synology.core.config.models import alias_problem, instance_id_problem
    from mcp_synology.core.config.parsing import parse_config_text

    # By scandir: `Path.exists` swallows every OSError on Python 3.14, and `glob` on all of them,
    # which would read as no configurations (QA round 2 on #541).
    try:
        with os.scandir(_CONFIG_DIR) as entries:
            yaml_files = sorted(
                _CONFIG_DIR / entry.name
                for entry in entries
                if fnmatch.fnmatch(entry.name, "*.yaml")
            )
    except (FileNotFoundError, NotADirectoryError):
        yaml_files = []
    except OSError as e:
        say(f"Config directory can't be read: {_shown_name(_CONFIG_DIR)}: {e.strerror}")
        return
    if not yaml_files:
        say("No configurations found.")
        say(f"Config directory: {_shown_name(_CONFIG_DIR)}")
        return

    say(f"Configurations in {_shown_name(_CONFIG_DIR)}:\n")
    for f in yaml_files:
        shown = _shown_name(f.name)
        try:
            # A named pipe would wait for a writer, and the later files would go unlisted.
            if not f.is_file():
                say(f"  {shown}  (could not parse)")
                continue
            raw = parse_config_text(f.read_text(encoding="utf-8")) or {}
            # An empty `connection:` is no connection settings (#492).
            host = (raw.get("connection") or {}).get("host")
            # Shown only when it's a bare host the server would accept: one written as a
            # URL can hold a password (#476, #471).
            if host is None:
                host = "?"
            elif not isinstance(host, str) or host_problems(host):
                host = "(not shown: not a bare host name or IP address)"
            # Only text the server would accept: `alias: {password: …}` printed the
            # mapping (#476).
            alias = raw.get("alias")
            instance_id = raw.get("instance_id")
            if isinstance(alias, str) and not alias_problem(alias):
                label = alias
            elif isinstance(instance_id, str) and not instance_id_problem(instance_id):
                label = instance_id.lower()  # as the server uses it
            else:
                label = _shown_name(f.stem)
            say(f"  {shown}")
            say(f"    Name: {label}")
            say(f"    Host: {host}")
            say()
        except yaml.YAMLError as e:
            # The reason `check` gives; format_yaml_error never quotes the file (QA round 2
            # on #532).
            say(f"  {shown}  (could not parse)")
            for line in format_yaml_error(e).splitlines():
                say(f"    {line}")
        except (OSError, ValueError, AttributeError):
            say(f"  {shown}  (could not parse)")
