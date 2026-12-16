"""Environment variables over the config file's values."""

from __future__ import annotations

import contextlib
import ipaddress
import logging
import os
import re
from typing import Annotated, Any, Literal, get_args, get_origin

import httpx
from pydantic import BaseModel, TypeAdapter, ValidationError

from mcp_synology.core.config.host import host_message, host_problems
from mcp_synology.core.config.models import (
    _SECTION_MODELS,
    AppConfig,
    _derive_instance_id,
    instance_id_problem,
)
from mcp_synology.core.config.warnings import _warn_always
from mcp_synology.core.errors import SETUP_NEW_CONFIG

logger = logging.getLogger(__name__)

# Environment variable mapping: env var name -> dotted config path
ENV_VAR_MAP: dict[str, str] = {
    "SYNOLOGY_HOST": "connection.host",
    "SYNOLOGY_PORT": "connection.port",
    "SYNOLOGY_HTTPS": "connection.https",
    "SYNOLOGY_USERNAME": "auth.username",
    "SYNOLOGY_PASSWORD": "auth.password",
    "SYNOLOGY_DEVICE_ID": "auth.device_id",
    "SYNOLOGY_INSTANCE_ID": "instance_id",
    "SYNOLOGY_LOG_LEVEL": "logging.level",
    "SYNOLOGY_UPDATE_NOTICES": "update_notices",
}


class EnvVarError(ValueError):
    """An environment variable's value isn't one its config field takes (#501).

    The message names the variable and what it takes, never the value: it may be a
    password (a value pasted into the wrong variable).
    """


def _env_field_bounds(dotted_path: str) -> tuple[Any, ...]:
    """The config field's range constraints (`port`'s 1 to 65535), as pydantic metadata."""
    section, _, name = dotted_path.rpartition(".")
    model: Any = _SECTION_MODELS[section] if section else AppConfig
    return tuple(
        m
        for m in model.model_fields[name].metadata
        if getattr(m, "ge", None) is not None or getattr(m, "le", None) is not None
    )


def _env_field_annotation(dotted_path: str) -> Any:
    """The type of the config field at ``dotted_path`` (``connection.https``)."""
    model: Any = AppConfig
    annotation: Any = None
    for part in dotted_path.split("."):
        annotation = model.model_fields[part].annotation
        # A section (`connection: ConnectionConfig | None`): step into its model.
        model = next(
            (
                a
                for a in (annotation, *get_args(annotation))
                if isinstance(a, type) and issubclass(a, BaseModel)
            ),
            None,
        )
    return annotation


def _env_expected(annotation: Any, bounds: tuple[Any, ...] = ()) -> str:
    """What a field of ``annotation`` takes, for an env var's error."""
    if get_origin(annotation) is Literal:
        kind = annotation
    else:
        kind = next((a for a in get_args(annotation) if a is not type(None)), annotation)
    if kind is bool:
        return "true or false (also 1/0, yes/no, on/off)"
    if kind is int:
        low = next((m.ge for m in bounds if getattr(m, "ge", None) is not None), None)
        high = next((m.le for m in bounds if getattr(m, "le", None) is not None), None)
        bounded = low is not None and high is not None
        return "a whole number" + (f" from {low} to {high}" if bounded else "")
    if get_origin(kind) is Literal:
        return "one of " + ", ".join(str(v) for v in get_args(kind))
    # A text field takes any value, so it never fails to parse and never gets here.
    return "a valid value"  # pragma: no cover


# The boolean words an env var takes, exactly the documented ones.
_ENV_BOOLS = {
    "true": True,
    "1": True,
    "yes": True,
    "on": True,
    "false": False,
    "0": False,
    "no": False,
    "off": False,
}


def parse_env_value(env_var: str, dotted_path: str, value: str) -> Any:
    """``value``, read from ``env_var``, as its config field's type (#501).

    Booleans take only the documented words, `true`/`false`, `1`/`0`, `yes`/`no`,
    `on`/`off`, in any case (not pydantic's one-letter `t`/`f`/`y`/`n`: `SYNOLOGY_HTTPS=n`
    would turn HTTPS off; QA round 1 on #529). Whole numbers and choices are parsed by
    pydantic with the field's own type, choices in any case (`SYNOLOGY_LOG_LEVEL=DEBUG`;
    the config file's are lower-case), with `update_notices` also taking the words the
    file's YAML reads as booleans (`no` is off). Typed values are stripped; text values
    (host, credentials, `instance_id`) are taken as given, as in the file. A value of the
    wrong type, or one that breaks its field's own rule (the port's range, a bare host, an
    `instance_id`'s characters; #511 PR 2), is an error naming the variable, never quoting
    the value.

    `SYNOLOGY_HTTPS` used to be true for `true`, `1` or `yes` and false for anything
    else, so `on` (or a typo) turned HTTPS off even over `https: true` in the config, and
    the password went in cleartext.
    """
    annotation = _env_field_annotation(dotted_path)
    kinds = [a for a in get_args(annotation) if a is not type(None)] or [annotation]
    if kinds == [str]:
        # Text: taken as given, then held to the field's own rule.
        if dotted_path == "connection.host" and (
            problems := host_problems(
                value,
                port_setting="set SYNOLOGY_PORT",
                https_setting="set SYNOLOGY_HTTPS=true",
                ipv6_form="[fd00::1]",
                credentials_setting=(
                    "go in SYNOLOGY_USERNAME and SYNOLOGY_PASSWORD or in the keyring "
                    f"({SETUP_NEW_CONFIG}, with --config <your config file> if you have one)"
                ),
            )
        ):
            raise EnvVarError(f"{env_var} (it sets {dotted_path}) {host_message(problems)}")
        if dotted_path == "instance_id" and (problem := instance_id_problem(value)):
            raise EnvVarError(f"{env_var} {problem} (it sets {dotted_path}).")
        return value
    text = value.strip()
    if kinds == [bool]:
        word = _ENV_BOOLS.get(text.lower())
        if word is None:
            raise EnvVarError(
                f"{env_var} must be {_env_expected(annotation)} (it sets {dotted_path})."
            )
        return word
    if dotted_path == "update_notices":
        # As in the file, where YAML reads `no`/`false`/`off` as false and `yes`/`true`/
        # `on` as true, and `_yaml_bool_notices` maps them to off and all. A word list,
        # not a YAML parse: any other text must reach the choice check below, so it's
        # an EnvVarError naming the variable (pre-QA on #511).
        text = {"yes": "all", "true": "all", "on": "all", "no": "off", "false": "off"}.get(
            text.lower(), text
        )
    if get_origin(annotation) is Literal or any(
        get_origin(a) is Literal for a in get_args(annotation)
    ):
        text = text.lower()
    bounds = _env_field_bounds(dotted_path)
    field_type: Any = Annotated[annotation, *bounds] if bounds else annotation
    try:
        return TypeAdapter(field_type).validate_python(text)
    except ValidationError:
        raise EnvVarError(
            f"{env_var} must be {_env_expected(annotation, bounds)} (it sets {dotted_path})."
        ) from None


# Settings an env var mustn't change silently over the config file's own value: they
# say which NAS the credentials go to, how, and which keyring entry holds them (#533).
_WATCHED_OVERRIDES = ("connection.host", "connection.port", "connection.https", "instance_id")


def _file_value(raw: dict[str, Any], dotted_path: str) -> Any:
    """The value the config file sets at ``dotted_path``, or None."""
    target: Any = raw
    for part in dotted_path.split("."):
        if not isinstance(target, dict):
            return None
        target = target.get(part)
    return target


# Only an address: `[::1]/x`, `[a:b]@nas` or a zone (`[fe80::1%eth0]`) can differ by case.
_BRACKETED_ADDRESS = re.compile(r"\[[0-9A-Fa-f:.]+\]")


def _as_field_reads(dotted_path: str, value: Any) -> Any:
    """``value`` through the field's own type, or as written if the field refuses it."""
    try:
        return TypeAdapter(_env_field_annotation(dotted_path)).validate_python(value)
    except ValidationError:
        return value


def _as_compared(dotted_path: str, value: Any) -> Any:
    """``value`` as the loaded config would use it, for the override check.

    It goes through the field's own type, so every spelling pydantic accepts in the file
    compares equal (`https: 'on'`, `port: "5001"`; QA round 1 on #535). A value the field
    refuses stays as written, so it differs: validation reports it unless the variable
    replaces it. An instance ID is lowered, as the config does.

    A host name is compared as httpx sends it: lower-case, IDNA-mapped (`bücher.example`
    is `xn--bcher-kva.example`). A bracketed IPv6 address only ignores case, unless it has
    a zone, which names an interface. Any other host with a `:` stays as written, so it
    differs: httpx's `URL(host=)` would bracket a bare `::1`. Only the file's value can be
    such a host, or have `@` or `/`, which httpx escapes: the variable must be bare
    (`parse_env_value`), so neither form can equal it.
    Never read a host from a URL string, where `admin@nas` or `nas:5001` is just `nas`,
    which would hide the change.
    """
    typed = _as_field_reads(dotted_path, value)
    if not isinstance(typed, str):
        return typed
    if dotted_path == "connection.host":
        if ":" in typed:
            return typed.lower() if _BRACKETED_ADDRESS.fullmatch(typed) else typed
        try:
            return httpx.URL(scheme="https", host=typed).raw_host.decode("ascii")
        except httpx.InvalidURL:
            return typed
    return typed.lower() if dotted_path == "instance_id" else typed


def comparable_host(host: str) -> str:
    """A host as a keyring entry records it and is compared with it (#536): `NAS.home`, an IDN's
    `xn--` form, `nas.home.` and `[fd00:0::1]` aren't different hosts, and treating them as
    different would cost a 2FA token (QA round 3 on #559). Always a string: `connection.host` is
    one."""
    compared = str(_as_compared("connection.host", host))
    if compared.startswith("[") and compared.endswith("]"):
        with contextlib.suppress(ValueError):
            return f"[{ipaddress.IPv6Address(compared[1:-1]).compressed}]"
        return compared
    return compared[:-1] if compared.endswith(".") else compared


def comparable_target(host: str, port: int | None) -> str:
    """What a keyring entry records: the host and port it's for (#562). Two NAS behind one name on
    different ports share a derived instance ID. The port is always written out, so a config that
    leaves it to the default compares equal with one that names the same port."""
    return f"{comparable_host(host)}:{port}"


def _merge_env_overrides(raw: dict[str, Any], *, from_file: bool = False) -> dict[str, Any]:
    """Merge environment variable overrides into the raw config dict.

    An empty (or blank) variable counts as unset, as the credentials already did
    (`auth.resolve_credentials`): `SYNOLOGY_HTTPS=` leaves the config's `https` alone
    instead of turning it off.

    With ``from_file``, a variable that changes a connection setting or the instance
    ID the file sets (or, for the instance ID, derives from its host) gets a WARNING
    that a log level can't hide, naming the variable, never the value (#533). It used
    to be DEBUG only, so `SYNOLOGY_HOST` sent the file's keyring credentials to another
    host without a word.
    """
    before: dict[str, Any] = {}
    id_is_derived = False
    if from_file:
        before = {path: _file_value(raw, path) for path in _WATCHED_OVERRIDES}
        # As the field reads it: `host: !!binary bmFz` is `nas`, and derives its ID.
        file_host = _as_field_reads("connection.host", before["connection.host"])
        if before["instance_id"] is None and isinstance(file_host, str) and file_host:
            before["instance_id"] = _derive_instance_id(file_host)
            id_is_derived = True

    for env_var, dotted_path in ENV_VAR_MAP.items():
        value = os.environ.get(env_var)
        if value is None or not value.strip():
            continue

        logger.debug("Env override: %s -> %s", env_var, dotted_path)
        parsed = parse_env_value(env_var, dotted_path, value)
        file_value = before.get(dotted_path)
        if file_value is not None and _as_compared(dotted_path, file_value) != _as_compared(
            dotted_path, parsed
        ):
            # A file with no `instance_id` key: someone checking it would find no such
            # setting (pre-QA r4 on #535).
            overridden = (
                "the instance_id the config file's host gives"
                if id_is_derived and dotted_path == "instance_id"
                else f"{dotted_path} from the config file"
            )
            _warn_always(
                f"{env_var} overrides {overridden}. Unset {env_var} if that isn't intended."
            )
        parts = dotted_path.split(".")
        target = raw
        for part in parts[:-1]:
            if target.get(part) is None:
                target[part] = {}
            if not isinstance(target[part], dict):
                raise ValueError(f"Config section '{part}' must be a YAML mapping of settings")
            target = target[part]
        target[parts[-1]] = parsed

    return raw
