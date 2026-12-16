"""Loading a config.

Five steps:
1. Discover config file path
2. Parse YAML
3. Merge environment variable overrides
4. Apply defaults and validate with Pydantic
5. Resolve relative local paths against the config file's folder
"""

from __future__ import annotations

import contextlib
import logging
import os
from pathlib import Path
from typing import Any

import yaml

from mcp_synology.core.config.discovery import (
    WorkingFolderConfigNotLoadedError,
    _config_has_a_folder,
    _shown_path,
    config_file_note,
    discover_config_path,
)
from mcp_synology.core.config.environment import EnvVarError, _merge_env_overrides
from mcp_synology.core.config.models import CURRENT_SCHEMA_VERSION, AppConfig
from mcp_synology.core.config.parsing import parse_config_text
from mcp_synology.core.config.warnings import _emit_warnings

logger = logging.getLogger(__name__)


def _synthesize_env_config() -> AppConfig | None:
    """Synthesize a config from environment variables when no config file exists.

    Returns an AppConfig if SYNOLOGY_HOST is set, otherwise None.
    """
    # Blank counts as unset, as in _merge_env_overrides.
    host = (os.environ.get("SYNOLOGY_HOST") or "").strip()
    if not host:
        return None

    logger.info("Config: environment variables only (no config file; SYNOLOGY_HOST is set)")
    raw: dict[str, Any] = {
        "schema_version": CURRENT_SCHEMA_VERSION,
        "connection": {"host": host},
        "modules": {"filestation": {"enabled": True, "permission": "read"}},
    }
    raw = _merge_env_overrides(raw)
    config = AppConfig(**raw)
    _emit_warnings(config)
    return config


def load_config(path: str | Path | None = None) -> AppConfig:
    """Load, merge, validate, and return the application config.

    Args:
        path: Explicit config file path, or None for auto-discovery.

    Falls back to env-var-only mode if no config file is found but
    SYNOLOGY_HOST is set, unless --config or MCP_SYNOLOGY_CONFIG names a file, which must
    exist (#499), or a ./mcp-synology.yaml is there, which has to be named or moved (#552).
    """
    try:
        config_path = discover_config_path(None if path is None else str(path))
    except WorkingFolderConfigNotLoadedError:
        raise  # never env-only mode: see the class
    except FileNotFoundError:
        # A file named by --config or MCP_SYNOLOGY_CONFIG must exist: never fall back
        # to env-only mode (#499).
        if path is not None or os.environ.get("MCP_SYNOLOGY_CONFIG") is not None:
            raise
        # Try env-var-only mode
        env_config = _synthesize_env_config()
        if env_config:
            return env_config
        raise

    logger.debug("Loading config from %r", str(config_path))  # quoted, as the INFO line
    # Before reading it: a pipe's writer can remove it once it's been read.
    has_a_folder = _config_has_a_folder(config_path)
    try:
        config = _load_file(config_path)
        config._source_path = config_path
        _resolve_paths_against_the_file(config, config_path, has_a_folder)
    except EnvVarError:
        raise  # names the variable; nothing in the file to look at
    except (ValueError, yaml.YAMLError) as e:
        e.add_note(config_file_note(config_path))
        raise
    # Only --config: an `env` block can name a file with MCP_SYNOLOGY_CONFIG, or supply the default
    # location's through HOME (maintainer, 2026-11-05), and a `~/...` value's the same way (no
    # shell expands it in an MCP client's args). Only a full path: a relative one is whatever the
    # client's working folder holds, such as a cloned repo (QA round 1 on #559). So is the absolute
    # `/proc/self/cwd/...`, though whoever can write that could name any path of their own. Any
    # value in the two variables counts, even an equal one, since only `setup` should settle a
    # doubt.
    config._host_may_be_recorded = (
        path is not None
        and Path(path).is_absolute()
        and not any(
            os.environ.get(v, "").strip()
            for v in ("SYNOLOGY_HOST", "SYNOLOGY_PORT", "SYNOLOGY_INSTANCE_ID")
        )
    )

    logger.debug(
        "Config loaded: instance_id=%s, host=%s, port=%s, https=%s, modules=%s",
        config.instance_id,
        config.connection.host if config.connection else None,
        config.connection.port if config.connection else None,
        config.connection.https if config.connection else None,
        list(config.modules.keys()),
    )
    for name, mod in config.modules.items():
        logger.debug("  Module %r: enabled=%s, permission=%s", name, mod.enabled, mod.permission)

    _emit_warnings(config)
    return config


def _resolve_paths_against_the_file(
    config: AppConfig, config_path: Path, has_a_folder: bool
) -> None:
    """A relative local path in the config is from the config file's folder (#553; maintainer,
    2026-11-05), not the working folder: `instructions_file`, `logging.file` and File Station's
    `default_download_dir`, which also becomes an allowed local folder. From the working folder,
    a folder someone merely opened could supply text that reaches the model, or become where the
    file tools may write, and the result depended on how an MCP client started the server.

    `~` isn't relative, and a `~user` that doesn't exist keeps its own error. No environment
    variable sets these, so env-only mode has none. The folder has its links followed, as the
    kernel did to open `link/../c.yaml`; a link to the config file itself is that link's folder.
    With no folder (`_config_has_a_folder`), a relative path is an error. Only an enabled File
    Station's setting counts: another module's isn't read, and only gets its usual warning.
    """
    try:
        folder = os.path.realpath(os.path.dirname(_shown_path(config_path)))
    except OSError:  # a working folder with no name
        folder = os.path.dirname(_shown_path(config_path))

    problems: list[str] = []

    def resolved(setting: str, value: str) -> str:
        if value.startswith("~") or os.path.isabs(value):
            return value
        if not has_a_folder:
            problems.append(
                f"{setting} {value!r} is relative, and this config has no folder to find it from: "
                "it was read from a pipe or a redirect. Use an absolute path or ~/..."
            )
            return value
        return os.path.join(folder, value)

    if config.instructions_file:
        config.instructions_file = resolved("instructions_file", config.instructions_file)
    if config.connection is not None and config.connection.tls_ca_file:
        config.connection.tls_ca_file = resolved(
            "connection.tls_ca_file", config.connection.tls_ca_file
        )
    if config.logging.file:
        config.logging.file = resolved("logging.file", config.logging.file)
    filestation = config.modules.get("filestation")
    if filestation is not None and filestation.enabled:
        value = filestation.settings.get("default_download_dir")
        if isinstance(value, bytes):  # YAML's !!binary, which the settings schema would decode
            with contextlib.suppress(UnicodeDecodeError):  # left for the schema to refuse
                value = value.decode()
        if isinstance(value, str) and value.strip():
            filestation.settings["default_download_dir"] = resolved("default_download_dir", value)
    if problems:
        raise ValueError("\n".join(problems))


def _load_file(config_path: Path) -> AppConfig:
    """Read, parse, merge the environment over, and validate one config file."""
    try:
        # `/dev/zero` would read until memory ran out. A pipe stays allowed: `--config <(generate)`.
        if config_path.is_char_device() or config_path.is_block_device():
            raise ValueError("The config file can't be read: it's a device, not a file.")
        raw_text = config_path.read_text(encoding="utf-8")
    except UnicodeDecodeError as e:
        # Its message quotes the byte, which may be one of a password's (QA round 2 on #469).
        line = e.object[: e.start].count(b"\n") + 1
        raise ValueError(
            f"The config file isn't valid UTF-8 (line {line}). Save it as UTF-8 (in Notepad: "
            "File > Save as, Encoding: UTF-8)."
        ) from None
    except FileNotFoundError:
        raise  # removed since discovery: the callers' own "not found" handling
    except OSError as e:
        # A directory, or no permission (#483). ValueError: every command prints it.
        raise ValueError(f"The config file can't be read: {e.strerror or type(e).__name__}.") from e
    raw = parse_config_text(raw_text)
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError(
            "The config file must be a YAML mapping of settings "
            "(schema_version: 1, connection: ...)"
        )

    raw = _merge_env_overrides(raw, from_file=True)

    return AppConfig.model_validate(raw)
