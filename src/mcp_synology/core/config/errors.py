"""What's wrong with a config, in words that never hold a credential's value."""

from __future__ import annotations

import difflib
import re
from typing import Any

import yaml
from pydantic import BaseModel, ValidationError

from mcp_synology.core.config.models import _SECTION_MODELS, AppConfig, ModuleConfig, _printable
from mcp_synology.core.config.parsing import (
    _MAX_KEY_PROBLEMS,
    _SPLIT_HINT,
    ConfigKeyError,
    ConfigValueError,
    _config_keys,
)


def _may_show(err: Any, loc_parts: list[str]) -> bool:
    """Whether an error's rejected value may be shown: only a plain value (text, a number,
    true or false) outside `auth:`, and never an unknown key's (`pasword:` holds the
    password wherever it's misplaced, #386). A section or the whole config, which a root or
    missing-field error carries as its input (`auth` and env-var overrides included), is
    never shown."""
    if not isinstance(err.get("input"), str | int | float | bool):
        return False
    # Text of any length, and its message says what's wrong.
    if loc_parts[:1] == ["custom_instructions"]:
        return False
    # A mapping key that failed (`settings.2024.[key]`): the input is the key itself.
    if "[key]" in err.get("loc", ()):
        return False
    # An unknown key's value, or a section given a plain value (`connection: https://
    # admin:…@nas` is a "should be a dictionary" error carrying that text).
    if err.get("type") in (
        "extra_forbidden",
        "invalid_key",
        "model_type",
        "dict_type",
        "model_attributes_type",
    ):
        return False
    # The host can hold a password (`admin:…@nas`, #476); its own error says what's wrong.
    if loc_parts[:2] == ["connection", "host"]:
        return False
    # Nor a fingerprint that isn't one: anything may be pasted there, and its error says what
    # one looks like (#577).
    if loc_parts[:2] == ["connection", "tls_fingerprint"]:
        return False
    # Nor the instance ID, whatever its type (`instance_id: 123`): anything may be pasted
    # there (#511 PR 2, decision 4; pre-QA on #532).
    if loc_parts[:1] == ["instance_id"]:
        return False
    return not (loc_parts and loc_parts[0] == "auth")


_NOT_TEXT_KEY = f"<a key that isn't text, not shown: it may be part of a password; {_SPLIT_HINT}>"


def _section_keys(loc_parts: list[str]) -> list[str]:
    """The keys the config section holding this location defines."""
    if len(loc_parts) == 1:
        model: type[BaseModel] = AppConfig
    elif loc_parts[0] == "modules" and len(loc_parts) == 3:
        model = ModuleConfig
    else:
        model = _SECTION_MODELS.get(loc_parts[0], AppConfig)
    return list(model.model_fields)


def _non_text_keys(errors: list[Any]) -> set[tuple[Any, ...]]:
    """The mappings' keys pydantic reported as not text (`modules.7319.[key]`), as the
    location of the key itself (`("modules", 7319)`)."""
    return {
        tuple(raw[: raw.index("[key]")])
        for raw in (tuple(err.get("loc", ())) for err in errors)
        if "[key]" in raw
    }


def _shown_location(
    err: Any, loc_parts: list[str], non_text_keys: set[tuple[Any, ...]] | None = None
) -> str:
    """The error's location, except an unknown key that may be part of a password.

    YAML splits a value with a comma inside a flow mapping (`{password: a,Hunter2x}`): the
    second half arrives as a key with no value, in any section (#386). So an unknown key
    isn't named when it has no value, or when it's under `auth`; a near-miss of a key its
    section defines names that key instead (`pasword` reads `<an unknown key close to
    "password", …>`), since `Spring,Password1` splits off `Password1`. An unknown key with a
    value elsewhere (`totally_unknown: x`) is named, as before. A near-miss is matched in
    any case (`USERNAME`). A key YAML read as something other than text (`{password:
    Summer,2024}` splits off a key 2024), anywhere, module settings included, is never
    named: only the mapping it's in.
    """
    loc = ".".join(loc_parts) if loc_parts else "<root>"
    raw_loc = err.get("loc", ())
    if "[key]" in raw_loc:
        # A key of a free-form mapping (module settings) that isn't text: `{x: Hunter,2024}`
        # fails as `<settings>.2024.[key]`. Name the mapping, not the key.
        cut = raw_loc.index("[key]") - 1
        where = ".".join(str(p) for p in raw_loc[:cut])
        return (f"{where}." if where else "") + _NOT_TEXT_KEY
    for hidden in non_text_keys or ():
        if tuple(raw_loc[: len(hidden)]) == hidden:
            # Another error about that same key (`modules: {…, 7319}` also fails as
            # `modules.7319`, "should be a dictionary"): it isn't named there either (#469
            # QA round 4). The path below it still says which field failed.
            where = ".".join(str(p) for p in hidden[:-1])
            below = "".join(f".{p}" for p in raw_loc[len(hidden) :])
            return (f"{where}." if where else "") + _NOT_TEXT_KEY + below
    if err.get("type") == "invalid_key" and loc_parts:
        # A key YAML read as a number or a date (`{password: Summer,2024}` splits into a
        # key 2024): never a real config key, and possibly part of a password (#469 QA
        # round 1).
        where = ".".join(loc_parts[:-1])
        return (f"{where}." if where else "") + _NOT_TEXT_KEY
    if err.get("type") == "extra_forbidden" and loc_parts:
        key = loc_parts[-1]
        suspect = err.get("input") is None or loc_parts[0] == "auth"
        valid = _section_keys(loc_parts)
        if suspect:
            # A comma split can leave a fragment with a value too (`{password: a,B: x}` gives
            # `B: x`), so the hint is conditional, never left out (QA rounds 4 and 5 on #469).
            split = _SPLIT_HINT
            where = ".".join(loc_parts[:-1])
            by_lower = {k.lower(): k for k in valid}
            close = difflib.get_close_matches(key.lower(), list(by_lower), n=1, cutoff=0.75)
            if close:
                # A typo's help without its text: `Spring,Password1` splits off a key
                # `Password1`, close to `password` (QA round 2 on #469).
                return (f"{where}." if where else "") + (
                    f'<an unknown key close to "{by_lower[close[0]]}", not shown since it may '
                    f"be, or hold, part of a password: fix its spelling, or, {split}>"
                )
            return (
                (f"{where}." if where else "")
                + "<an unknown key, not shown since it may be, or hold, part of a password; "
                + f"{split}; valid keys here: {', '.join(sorted(valid))}>"
            )
    return loc


_YAML_KEY = re.compile(r"\s*-?\s*[\"']?([A-Za-z_][A-Za-z0-9_]*)[\"']?\s*:")


def _key_on_line(mark: Any) -> str | None:
    buffer = getattr(mark, "buffer", None)
    if not isinstance(buffer, str):
        return None
    lines = buffer.splitlines()
    if mark.line >= len(lines):
        return None
    # A BOM (Windows Notepad's default) starts the first line.
    key = _YAML_KEY.match(lines[mark.line].lstrip("\ufeff"))
    return key.group(1) if key and key.group(1) in _config_keys() else None


def format_yaml_error(exc: yaml.YAMLError) -> str:
    """Say where a config file isn't valid YAML, without quoting it (#386).

    PyYAML's own message quotes the offending line, and its problem text can quote the
    value (`found undefined alias 'Hunter2x'` for `password: *Hunter2x`), so a password
    with a YAML-special character would be printed. This names the line and column, where
    the broken value starts when PyYAML only notices at the end of the file (an
    unterminated quote or bracket), and the config key on that line, never the text.
    """
    hint = (
        "The text there isn't shown, since it may be a password: check its quoting (a "
        "value starting with a YAML special character, such as * ! @ % & ` | > [ { or a "
        "quote, or containing ': ' or ' #', needs quotes; inside double quotes a backslash "
        "starts an escape, so write a Windows path in single quotes, 'C:\\Users\\me', or "
        "double each backslash) and indentation."
    )
    if isinstance(exc, ConfigKeyError):
        return exc.message
    if isinstance(exc, ConfigValueError) and exc.kind == "RecursionError":
        return (
            "The config file is nested too deeply for YAML to read. Check its brackets and "
            "indentation."
        )
    if isinstance(exc, ConfigValueError):
        return (
            "The config file has a value YAML can't build, such as one tagged !!int or "
            f"!!timestamp that doesn't fit the tag. {hint}"
        )
    mark = getattr(exc, "problem_mark", None)
    if mark is None:
        position = getattr(exc, "position", None)  # a ReaderError: a character YAML refuses
        if isinstance(exc, yaml.reader.ReaderError) and isinstance(position, int):
            return (
                f"The config file has a character YAML doesn't accept (character "
                f"{position + 1} of the file). {hint}"
            )
        return f"The config file isn't valid YAML. {hint}"
    where = f"line {mark.line + 1}, column {mark.column + 1}"
    start = getattr(exc, "context_mark", None)
    context = str(getattr(exc, "context", "") or "")
    # PyYAML notices an unclosed quote or bracket only at the end of the file; its context
    # then marks where that value starts. A block context marks the whole document.
    if start is not None and start.line != mark.line and ("quoted" in context or "flow" in context):
        where += f" (in the value that starts at line {start.line + 1})"
        mark = start
    if key := _key_on_line(mark):
        where += f", on the `{key}` line"
    return f"The config file isn't valid YAML at {where}. {hint}"


def format_validation_error(exc: Any) -> str:
    """Render a pydantic.ValidationError as a multi-line user-friendly block.

    Replaces pydantic's default multi-line traceback-style block with a
    list of `<dotted.location>: <message>` lines under a one-line header.
    Caller still wraps in a `say(..., fg='red', err=True)` + `sys.exit(1)` to
    match the project's standard CLI error envelope.
    """
    errors = exc.errors()
    if not errors:
        return f"Configuration validation failed: {exc}"
    return format_config_errors(errors)


def format_config_errors(errors: list[Any]) -> str:
    """The block `format_validation_error` prints, for pydantic's error dicts.

    A model-level error holds one problem per line (`AppConfig._validate_config`), each
    listed and counted as its own.
    """
    lines: list[str] = []
    non_text_keys = _non_text_keys(errors)
    for err in errors:
        loc_parts = [str(p) for p in err.get("loc", ())]
        loc = _printable(_shown_location(err, loc_parts, non_text_keys))
        msg = str(err.get("msg", "validation error"))
        input_value = err.get("input")
        suffix = ""
        if _may_show(err, loc_parts):
            suffix = f" (got {input_value!r})" if input_value not in (None, "") else ""
        if not loc_parts:  # one wording for a model-level problem, alone or among several
            msg = msg.removeprefix("Value error, ")
        lines.extend(f"  - {loc}: {part}{suffix}" for part in msg.split("\n"))
    head = f"Configuration validation failed ({len(lines)} error(s)):"
    more = len(lines) - _MAX_KEY_PROBLEMS
    if more > 0:
        lines = [*lines[:_MAX_KEY_PROBLEMS], f"  … and {more} more like these."]
    return "\n".join([head, *lines])


def config_error_text(exc: Exception) -> str:
    """What `serve`, `check` and `setup` print for an error from loading a config.

    Line numbers point nowhere without the file, and at SYNOLOGY_LOG_LEVEL=warning the
    `Config:` line doesn't show (QA round 2 on #532), so the path is part of the error.
    """
    if isinstance(exc, ValidationError):
        text = format_validation_error(exc)
    elif isinstance(exc, yaml.YAMLError):
        text = format_yaml_error(exc)
    else:
        text = str(exc)
    return "\n".join([text, *getattr(exc, "__notes__", [])])
