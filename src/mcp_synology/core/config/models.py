"""What a config file may hold: a pydantic model for each section, and the whole config."""

from __future__ import annotations

import os
import re
import unicodedata
from datetime import date
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, Field, PrivateAttr, field_validator, model_validator

from mcp_synology.core.config.host import _IDNA_DOTS, host_message, host_problems
from mcp_synology.core.local_paths import (
    CONTROL_CHARACTER_ADVICE,
    check_local_path_entries,
    has_control_character,
)

if TYPE_CHECKING:
    from pathlib import Path

CURRENT_SCHEMA_VERSION = 1


_INSTANCE_ID_RULE = "lowercase letters, digits and hyphens; capitals are lowered"


def instance_id_problem(value: str) -> str | None:
    """Why ``value`` can't be an `instance_id`, or None. An empty one gave every such
    instance one keyring entry (`mcp-synology/default`) and session name prefix (#485).
    The limit is a host part's: a config file and a keyring entry are named after it, and
    a very long one crashed `setup` with the keyring already written (QA round 2 on #532).
    """
    if not value.strip():
        return (
            "is empty: leave instance_id out to derive it from the host, or set it to "
            f"{_INSTANCE_ID_RULE}"
        )
    if len(value) > 63:
        return "is longer than 63 characters"
    if not re.fullmatch(r"[a-z0-9-]+", value.lower()):
        return f"may hold only {_INSTANCE_ID_RULE}"
    return None


def _unquoted_text_problem(value: object) -> None:
    """Say why a text setting got a number, date or boolean, without showing it: the value
    is hidden there, and `123` looks like text in the file (QA round 2 on #532)."""
    if isinstance(value, bool | int | float | date):
        msg = "isn't text: YAML read it as a number, date or true/false, so put it in quotes."
        raise ValueError(msg)


def _not_a_bool(value: object) -> object:
    """Refuse true/false for a number: pydantic reads it as 1 or 0, so `port: yes` loaded
    as port 1 and `timeout: on` as one second (pre-QA r3 on #511 PR 2)."""
    if isinstance(value, bool):
        msg = "must be a whole number, not true or false (YAML reads yes/no/on/off as those)."
        raise ValueError(msg)
    return value


class ConnectionConfig(BaseModel, extra="forbid"):
    """NAS connection settings.

    extra="forbid", as for every config section but module settings (#386): a typo
    here is an error, not a dropped key. `htps: true` used to load with `https` false,
    so the server logged in, password included, over plain HTTP.
    """

    host: str
    port: int | None = Field(default=None, ge=1, le=65535)
    https: bool = False
    verify_ssl: bool = True
    # Trust exactly this certificate (its SHA-256), or the CAs in this file (#577,
    # `core/tls.py`).
    tls_fingerprint: str | None = None
    tls_ca_file: str | None = None
    timeout: int = Field(default=30, ge=1, le=600)

    @field_validator("tls_fingerprint", mode="before")
    @classmethod
    def _fingerprint_as_text(cls, value: object) -> object:
        _unquoted_text_problem(value)
        return value

    @field_validator("tls_fingerprint")
    @classmethod
    def _fingerprint(cls, value: str | None) -> str | None:
        from mcp_synology.core.tls import fingerprint_problem, normalized

        if value is None:
            return None
        if problem := fingerprint_problem(value):
            raise ValueError(problem)
        return normalized(value)

    @field_validator("tls_ca_file")
    @classmethod
    def _ca_file_not_empty(cls, value: str | None) -> str | None:
        return _no_empty_path("tls_ca_file", value)

    @field_validator("port", "timeout", mode="before")
    @classmethod
    def _no_bool_number(cls, value: object) -> object:
        return _not_a_bool(value)

    @field_validator("host", mode="before")
    @classmethod
    def _host_as_yaml_read_it(cls, value: object) -> object:
        # `host: [fd00::1]` unquoted is a YAML list holding the address.
        if isinstance(value, list) and len(value) == 1 and isinstance(value[0], str):
            msg = (
                "is a YAML list, not text: an IPv6 address in square brackets needs quotes, "
                '"[fd00::1]".'
            )
            raise ValueError(msg)
        # Left blank, as `host: ""` says it (QA round 2 on #532).
        if value is None:
            raise ValueError(host_message(["is empty"]))
        _unquoted_text_problem(value)
        return value

    @field_validator("host")
    @classmethod
    def _bare_host(cls, value: str) -> str:
        if problems := host_problems(value):
            raise ValueError(host_message(problems))
        return value


class AuthConfig(BaseModel, extra="forbid"):
    """Credentials that override the keyring; a password here is plaintext on disk.

    extra="forbid" (#386): `pasword:` used to be dropped without a word.
    """

    username: str | None = None
    password: str | None = None
    device_id: str | None = None

    @field_validator("username", "password", "device_id", mode="before")
    @classmethod
    def _credential_as_yaml_read_it(cls, value: object) -> object:
        # `password: 123456` looks like text, and these values are never shown (pre-QA r6
        # on #532).
        _unquoted_text_problem(value)
        # A lone surrogate, also from a variable with bytes that aren't UTF-8, ended in a
        # traceback hashing the credentials (pre-QA r4 on #541).
        if isinstance(value, str) and any(unicodedata.category(c) == "Cs" for c in value):
            raise ValueError("has a lone surrogate or bytes that aren't UTF-8.")
        return value


class ModuleConfig(BaseModel, extra="forbid"):
    """Per-module configuration.

    extra="forbid": only these three keys exist, so any other is a typo (`permision:
    write` used to be dropped, leaving the module read-only). Unknown keys in
    `settings` and unknown module names are warnings instead (`server.validation.config_notices`),
    so a config written for a newer version still loads, unless no known module is enabled.
    """

    enabled: bool = True
    permission: Literal["read", "write", "admin"] = "read"
    settings: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _empty_is_defaults(cls, value: object) -> object:
        # `filestation:` with nothing under it is `filestation: {}` (#492).
        return {} if value is None else value

    @field_validator("settings", mode="before")
    @classmethod
    def _empty_settings(cls, value: object) -> object:
        return {} if value is None else value


def _no_empty_path(name: str, value: str | None) -> str | None:
    """An empty or blank file path names no file: an error, not "none" (#511; the same
    class as `--config ''`), so a log file or instructions file the user meant to set
    isn't dropped without a word."""
    if value is not None and not value.strip():
        msg = f"is empty: give a file's path, or leave {name} out."
        raise ValueError(msg)
    if value is not None and has_control_character(value):
        raise ValueError(CONTROL_CHARACTER_ADVICE)
    return value


def alias_problem(value: str) -> str | None:
    """Why ``value`` can't be an alias, or None. `setup` asks with the same rule, and
    `setup --list` shows only an alias that passes."""
    if not value.strip():
        return "is empty: give a name, or leave alias out."
    if has_control_character(value):
        return "has a control character, line break or lone surrogate: give a name on one line."
    return None


class LoggingConfig(BaseModel, extra="forbid"):
    """Logging configuration. extra="forbid" (#386): `levle: debug` is an error."""

    level: Literal["debug", "info", "warning", "error"] = "info"
    file: str | None = None

    @field_validator("file")
    @classmethod
    def _file_not_empty(cls, value: str | None) -> str | None:
        return _no_empty_path("logging.file", value)


class AppConfig(BaseModel, extra="forbid"):
    """Top-level application configuration.

    extra="forbid" catches typos in top-level keys.
    """

    schema_version: int
    instance_id: str | None = None
    alias: str | None = None
    check_for_updates: bool = True
    # Which update notices reach the model for this connection (#314): every new version
    # (ordinary ones once a week, security releases every session), only security
    # releases, or none. The log line and `mcp-synology check` report either way.
    update_notices: Literal["all", "security", "off"] = "all"
    custom_instructions: str | None = None
    instructions_file: str | None = None
    connection: ConnectionConfig | None = None
    auth: AuthConfig = Field(default_factory=AuthConfig)
    modules: dict[str, ModuleConfig]
    logging: LoggingConfig = Field(default_factory=LoggingConfig)
    # Local folders every module's tools may use; each module's own allowed_local_paths
    # adds to it (#257). Unset keeps the per-module rule from before #257.
    allowed_local_paths: list[str] | None = Field(default=None, min_length=1)
    # The file this came from, for errors found after loading; None in env-var-only mode.
    _source_path: Path | None = PrivateAttr(default=None)
    # Whether a keyring entry with no recorded host may record this config's host (#536): only
    # from --config by a full path, with no variable changing the host, port or entry.
    _host_may_be_recorded: bool = PrivateAttr(default=False)
    # Credentials are resolved for each call while a refused login is remembered.
    _device_token_warned: bool = PrivateAttr(default=False)
    _device_token_read_warned: bool = PrivateAttr(default=False)
    _device_token_user_warned: bool = PrivateAttr(default=False)
    # The host and port a keyring entry with no record takes once DSM accepts its password
    # (#536, #562).
    _host_to_record: str | None = PrivateAttr(default=None)

    @property
    def host_may_be_recorded(self) -> bool:
        return self._host_may_be_recorded

    @field_validator("schema_version", mode="before")
    @classmethod
    def _no_bool_schema_version(cls, value: object) -> object:
        return _not_a_bool(value)

    @field_validator("update_notices", mode="before")
    @classmethod
    def _yaml_bool_notices(cls, value: object) -> object:
        # YAML 1.1 reads an unquoted `off` as false (and `on` as true), so
        # `update_notices: off` arrives as a bool.
        if value is False:
            return "off"
        if value is True:
            return "all"
        return value

    @field_validator("allowed_local_paths")
    @classmethod
    def _absolute_local_paths(cls, value: list[str] | None) -> list[str] | None:
        return check_local_path_entries("allowed_local_paths", value)

    @field_validator("auth", "logging", "modules", mode="before")
    @classmethod
    def _empty_section(cls, value: object) -> object:
        # An empty section (`auth:`, which YAML reads as null) is the same as one left
        # out, whatever the environment sets (#492, #475). An empty `modules:` then gets
        # the "at least one module" error. `connection:` stays None: its own error says
        # the host is needed.
        return {} if value is None else value

    @field_validator("instance_id", mode="before")
    @classmethod
    def _instance_id_as_yaml_read_it(cls, value: object) -> object:
        _unquoted_text_problem(value)  # left blank (None) is still "not set"
        return value

    @field_validator("alias")
    @classmethod
    def _alias_has_no_control_character(cls, value: str | None) -> str | None:
        # It names the server and a line of `setup --list`: `x\n    Host: evil.example` forged
        # a Host line, and an escape sequence reached the terminal (QA round 3 on #532).
        if value is not None and (problem := alias_problem(value)):
            raise ValueError(problem)
        return value

    @field_validator("custom_instructions")
    @classmethod
    def _instructions_can_be_sent(cls, value: str | None) -> str | None:
        # A lone surrogate crashes the server's first reply, where `check` can't see it.
        if value is not None and any(unicodedata.category(c) == "Cs" for c in value):
            raise ValueError("has a lone surrogate, which can't be sent to a client.")
        return value

    @field_validator("instructions_file")
    @classmethod
    def _instructions_file_not_empty(cls, value: str | None) -> str | None:
        return _no_empty_path("instructions_file", value)

    @property
    def display_name(self) -> str:
        """Human-friendly name: alias > instance_id > host."""
        if self.alias:
            return self.alias
        if self.instance_id:
            return self.instance_id
        if self.connection:
            return self.connection.host
        return "synology"

    @model_validator(mode="after")
    def _validate_config(self) -> AppConfig:
        # Every problem together (#511 PR 3). One line each: format_validation_error lists
        # them as separate errors.
        problems: list[str] = []
        if self.schema_version != CURRENT_SCHEMA_VERSION:
            problems.append(
                f"Config schema_version is {self.schema_version}, "
                f"but this server expects {CURRENT_SCHEMA_VERSION}."
            )

        if self.connection is None:
            problems.append(
                "connection.host is required. "
                "Set it in the config file or via the SYNOLOGY_HOST environment variable."
            )

        if not self.modules:
            problems.append(
                "At least one module must be configured, "
                "e.g. modules: {filestation: {enabled: true}}."
            )
        elif not any(mod.enabled for mod in self.modules.values()):
            # A server with no enabled module has 0 tools: almost certainly a config mistake.
            listed = ", ".join(_printable(name) for name in sorted(self.modules))
            problems.append(
                f"No module is enabled (listed with enabled: false: {listed}). "
                "Enable at least one, e.g. filestation: {enabled: true}."
            )

        if (conn := self.connection) is not None and (conn.tls_fingerprint or conn.tls_ca_file):
            # One way to trust the NAS's certificate, over HTTPS (#577).
            given = (
                "connection.tls_fingerprint" if conn.tls_fingerprint else "connection.tls_ca_file"
            )
            if conn.tls_fingerprint and conn.tls_ca_file:
                problems.append(
                    "connection.tls_fingerprint and connection.tls_ca_file are both set: "
                    "keep one (the fingerprint trusts one certificate, the CA file what it signs)."
                )
            elif not conn.https:
                if (os.environ.get("SYNOLOGY_HTTPS") or "").strip():
                    problems.append(
                        f"{given} is set, but SYNOLOGY_HTTPS turns https off: set it to true "
                        "(or unset it, if the config file sets https: true)."
                    )
                else:
                    problems.append(f"{given} is set, but https isn't: set https: true.")
            elif not conn.verify_ssl:
                problems.append(
                    f"{given} is set, and so is verify_ssl: false, which would trust any "
                    "certificate: remove verify_ssl: false."
                )

        derived = self.instance_id is None
        if self.connection is not None:
            # Apply default port from https setting
            if self.connection.port is None:
                self.connection.port = 5001 if self.connection.https else 5000

            # Derive instance_id from host if not set
            if derived:
                self.instance_id = _derive_instance_id(self.connection.host)

        # Normalize and validate instance_id format. `is not None`: an empty one is
        # refused too (#485).
        if self.instance_id is not None:
            problem = instance_id_problem(self.instance_id)
            if derived and problem:
                # The host is already a bare name or address; what's left is an IPv6
                # address, or a name with characters outside a-z, 0-9 and hyphens. Name
                # where it came from: the file may look fine (QA round 2 on #532).
                from_env = (os.environ.get("SYNOLOGY_HOST") or "").strip()
                source = "SYNOLOGY_HOST" if from_env else "connection.host"
                problems.append(
                    f"{source} gives no usable instance_id: its first part has "
                    "characters other than letters a-z, digits and hyphens (an IPv6 address, "
                    "an underscore, or a letter outside a-z). Set instance_id, or the "
                    f"SYNOLOGY_INSTANCE_ID environment variable ({_INSTANCE_ID_RULE})."
                )
            elif problem:
                problems.append(f"instance_id {problem}.")
            else:
                self.instance_id = self.instance_id.lower()

        if problems:
            raise ValueError("\n".join(problems))
        return self


def _derive_instance_id(host: str) -> str:
    """Derive an instance ID from the host.

    IP addresses: dots -> hyphens (192.168.1.100 -> 192-168-1-100)
    Hostnames: first component (nas.local -> nas)
    """
    # IDNA reads `。`, `．` and `｡` as dots, and host_problems accepts them, so they split
    # here too: `nas．local` is `nas` (QA round 1 on #532).
    host = host.translate(_IDNA_DOTS)
    # IP address pattern
    if re.match(r"^\d+\.\d+\.\d+\.\d+$", host):
        return host.replace(".", "-")
    # Hostname: take first component
    return host.split(".")[0].lower()


def _printable(name: str) -> str:
    """A name from the config as is, or quoted if it could forge a line (QA round 1 on #541)."""
    return name if name.isprintable() else repr(name)


# The sections whose keys are checked: both the near-miss rule and the YAML-error key names
# read them from here.
_SECTION_MODELS: dict[str, type[BaseModel]] = {
    "connection": ConnectionConfig,
    "auth": AuthConfig,
    "logging": LoggingConfig,
}
