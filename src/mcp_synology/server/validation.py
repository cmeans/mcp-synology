"""The checks on a config beyond its own fields: module settings, names, files and folders."""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError

from mcp_synology.core.config import (
    _shown_path,
    config_file_note,
    format_config_errors,
    load_config,
)
from mcp_synology.core.display import shown_local
from mcp_synology.core.local_paths import has_control_character
from mcp_synology.server.instructions import _read_instructions_file
from mcp_synology.server.registry import _MODULE_REGISTRY, _module_plan

if TYPE_CHECKING:
    from pydantic import BaseModel

    from mcp_synology.core.config import AppConfig
    from mcp_synology.server.registry import _ModulePlan

# Claude loads a server's tools through tool search, which refuses a tool whose full name is
# over 64 characters (the API's own limit is 128). Claude Desktop names a local server's tools
# `mcp__remote-devices__<server>__<tool>`, the longest prefix of the clients (#682; confirmed on
# claude.ai, 2026-11-11). `tests/test_tool_names.py` computes the README's limits from these.
TOOL_SEARCH_LIMIT = 64

DESKTOP_PREFIX = "mcp__remote-devices__"


def suggested_server_name(config: AppConfig) -> str:
    """The name `setup` gives the server in its client snippet, and the server gives itself."""
    return f"synology-{config.display_name}"


def server_name_problem(config: AppConfig, plan: _ModulePlan | None = None) -> str | None:
    """A warning when the suggested server name leaves a tool's full name in Claude Desktop
    over Claude's 64-character limit, which fails the conversation (#682); None when it fits.
    Counts only the tools this config serves."""
    tools = [tool for *_, allowed in (plan or _module_plan(config)) for tool in allowed]
    if not tools:
        return None
    name = suggested_server_name(config)
    longest = max(tools, key=len)
    budget = TOOL_SEARCH_LIMIT - len(DESKTOP_PREFIX) - len("__") - len(longest)
    if len(name) <= budget:
        return None
    room = budget - len("synology-")
    code_budget = TOOL_SEARCH_LIMIT - len("mcp__") - len("__") - len(longest)
    # The client's own name for the server isn't in the config: this is about the name `setup`
    # suggests, and says when it doesn't apply (pre-QA r2 on #682).
    return (
        f"the server name setup suggests, {name!r} ({len(name)} characters), is too long for "
        f"Claude Desktop: with {longest} ({len(longest)} characters), a tool's full name would "
        f"be over Claude's {TOOL_SEARCH_LIMIT}-character limit, and a conversation fails once "
        f"Claude loads that tool. Set an alias of up to {room} characters in the config (e.g. "
        f"alias: nas), or name the server {budget} characters or fewer in your MCP client's "
        f"config. If it already is, or you use only Claude Code (where {code_budget} "
        "characters fit), this doesn't apply."
    )


def config_notices(config: AppConfig) -> list[str]:
    """Warnings for what the config asks for and the server will do without: keys this
    version doesn't know (misspelled or newer), an instructions file it can't read, and a
    server name too long for Claude Desktop (`server_name_problem`, #682).

    An unknown module name, or an unknown key in a module's `settings`, would otherwise
    be ignored without a word (an `allowed_local_paths` typo left the Downloads default in
    force). They're warnings, not errors, so a config written for a newer version still
    starts, unless no known module is enabled (`_no_known_module_problem`); `serve` logs them
    and `check` prints them. Unknown keys directly under a
    module are errors (`ModuleConfig`, extra="forbid").
    """
    _, instructions_problem = _read_instructions_file(config)
    name_problem = server_name_problem(config)
    return [
        *([instructions_problem] if instructions_problem else []),
        *_unknown_keys(config),
        *([name_problem] if name_problem else []),
    ]


def _unknown_keys(config: AppConfig) -> list[str]:
    """`config_notices`' warnings about module names and settings keys."""
    notices = []
    known = ", ".join(sorted(_MODULE_REGISTRY))
    for mod_name, mod_config in config.modules.items():
        module = _MODULE_REGISTRY.get(mod_name)
        if module is None:
            notices.append(f"Unknown module {mod_name!r} in modules: skipped. Known: {known}.")
            continue
        schema = module.MODULE_INFO.settings_schema
        valid = sorted(schema.model_fields) if schema else []
        for key in sorted(set(mod_config.settings) - set(valid)):
            where = f"modules.{mod_name}.settings"
            notices.append(
                f"Unknown setting {key!r} in {where}: ignored. Valid: {', '.join(valid)}."
                if valid
                else f"Unknown setting {key!r} in {where}: ignored ({mod_name} has no settings)."
            )
    return notices


def module_settings(config: AppConfig) -> dict[str, BaseModel | None]:
    """Each enabled module's settings, validated, by module name (#511 PR 3, #498).

    Raises ValueError listing every problem in every module, through the same formatter
    as the rest of the config, so no value it may not show gets printed. A module that's
    disabled or unknown isn't loaded, so its settings aren't looked at.
    """
    settings, errors = _module_settings(config)
    if errors:
        raise ValueError(format_config_errors(errors))
    return settings


def _module_settings(config: AppConfig) -> tuple[dict[str, BaseModel | None], list[Any]]:
    """`module_settings`' result, and its problems as pydantic's error dicts."""
    settings: dict[str, BaseModel | None] = {}
    errors: list[Any] = []
    for name, mod_config in config.modules.items():
        module = _MODULE_REGISTRY.get(name)
        if module is None or not mod_config.enabled:
            continue
        schema = module.MODULE_INFO.settings_schema
        if schema is None:
            settings[name] = None
            continue
        try:
            settings[name] = schema.model_validate(mod_config.settings)
        except ValidationError as e:
            errors.extend(
                {**err, "loc": ("modules", name, "settings", *err["loc"])} for err in e.errors()
            )
    return settings, errors


def _no_known_module_problem(config: AppConfig) -> list[Any]:
    """`modules: {filestaton: {}}` has a module listed, so `load_config` passes it, and the server
    would start with no tools (#538). An unknown name beside a known one stays a warning, so a
    config written for a newer version still starts."""
    if any(name in _MODULE_REGISTRY and mod.enabled for name, mod in config.modules.items()):
        return []
    listed = ", ".join(repr(name) for name in sorted(config.modules))
    return [
        {
            "loc": ("modules",),
            "msg": (
                f"No known module is enabled (listed: {listed}). This version's modules are "
                f"{', '.join(sorted(_MODULE_REGISTRY))}. Fix the name, or enable one "
                "(filestation: {enabled: true})."
            ),
            "type": "value_error",
        }
    ]


def _is_this_stderr(path: Path) -> bool:
    """Whether a path is this process's own stderr. `/dev/stderr` is the usual spelling. If it's
    a pipe, it has a reader, so opening it doesn't wait. An MCP client on Node gives a socket
    instead, which can't be opened by name (_log_file_problem says so)."""
    try:
        return bool(os.path.samestat(path.stat(), os.fstat(2)))
    except OSError:  # stderr is closed
        return False


def _is_same_file(path: Path, other: str | Path | None) -> bool:
    """By `samefile`, which sees hard links, then by resolved path: neither may exist yet, and
    opening the log file would create what the same run then reads as its instructions (pre-QA
    r4 on #541). `samefile` goes first because `resolve` needs the working folder's name, which
    a folder outside this process's root doesn't have (QA round 4)."""
    if other is None:
        return False
    try:
        other_path = Path(other).expanduser()
    except (RuntimeError, ValueError):  # an unknown ~user
        return False
    try:
        if path.samefile(other_path):
            return True
    except (OSError, ValueError):  # no such file yet
        pass
    try:
        return path.resolve() == other_path.resolve()
    except (OSError, RuntimeError, ValueError):
        return False


def _ca_file_problem(config: AppConfig) -> str | None:
    """Why `connection.tls_ca_file` can't be used, or None (#577; `core.tls.ca_file_problem`)."""
    conn = config.connection
    if conn is None or not conn.tls_ca_file:
        return None
    from mcp_synology.core.tls import ca_file_problem

    return ca_file_problem(os.path.expanduser(conn.tls_ca_file))


def _log_file_problem(config: AppConfig) -> str | None:
    """Why `logging.file` can't be opened, or None, after creating its folder (#498).

    `examples/config-power-user.yaml` names a folder a fresh machine doesn't have, and
    `FileHandler` raised a traceback there.
    """
    if not config.logging.file:
        return None
    path = Path(config.logging.file)
    try:
        # What `FileHandler` will open, the way `_configure_logging` gives it: it collapses `..`
        # without following links, so `link/../pipe` is another file to it than to the kernel
        # (pre-QA r7 on #541).
        expanded = os.path.expanduser(config.logging.file)
        if expanded.startswith("~"):  # an unknown ~user, which os.path leaves as is
            raise RuntimeError(expanded)
        path = Path(os.path.abspath(expanded))
        # Every command appends to it, so these would break the next run, or reach the model.
        if _is_same_file(path, config._source_path):
            reason = "it's the config file"
        elif _is_same_file(path, config.instructions_file):
            reason = "it's the instructions file"
        # Opening one waits for a reader, forever. There's no way to test for a reader: opening
        # one to look gives that reader end-of-file, and the next open waits.
        elif path.is_fifo() and not _is_this_stderr(path):
            reason = "it's a named pipe"
        elif path.is_socket():
            reason = (
                "it's a socket, which can't be opened by name; "
                "without logging.file, logs go to stderr"
            )
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8"):
                return None
    except FileExistsError:  # from mkdir: a file or a dead link where a folder belongs
        reason = "a part of its folder path is a file or a broken link"
    except OSError as e:
        reason = e.strerror or type(e).__name__
    except (RuntimeError, ValueError):  # an unknown ~user; a path this locale can't encode
        # As written: made absolute, `~nosuchuser/x` names a folder nobody asked for.
        return (
            f"{config.logging.file!r} can't be opened: the path isn't usable. "
            "Fix the path, or leave it out."
        )
    return f"{_shown_path(path)!r} can't be opened: {reason}. Fix the path, or leave it out."


def _local_root_problems(config: AppConfig, settings: dict[str, BaseModel | None]) -> list[Any]:
    """What `create_server` would crash on or print raw in resolving each module's local
    folders, including the Downloads default, which no setting names (QA round 1 on #541)."""
    from mcp_synology.core.local_paths import allowed_local_roots

    problems: list[Any] = []
    for name, given in settings.items():
        if not hasattr(given, "allowed_local_paths"):
            continue
        where = ("modules", name, "settings", "allowed_local_paths")
        download_dir = getattr(given, "default_download_dir", None)
        try:
            roots = allowed_local_roots(
                given.allowed_local_paths,  # type: ignore[union-attr]
                str(Path(download_dir).expanduser()) if download_dir else None,
                shared_paths=config.allowed_local_paths,
                module=name,
            )
        except ValueError as e:
            problems.append({"loc": where, "msg": str(e), "type": "value_error"})
            continue
        for root in roots:
            if has_control_character(str(root)):
                msg = (
                    f"the folder {shown_local(root)} has a control character, line break or lone "
                    "surrogate in its path. If no setting names it, it's the Downloads default: "
                    "set allowed_local_paths to another folder"
                )
                problems.append({"loc": where, "msg": msg, "type": "value_error"})
    return problems


def validate_config(path: str | Path | None = None) -> AppConfig:
    """The fully validated config: the one way `serve`, `check` and `setup` get a config
    (#511), so what one accepts the others accept.

    Everything `load_config` checks, plus each enabled module's settings and the log file,
    reported together. An instructions file that can't be read isn't an error, as
    documented: it's in `config_notices`.
    """
    config = load_config(path)
    settings, errors = _module_settings(config)
    errors.extend(_no_known_module_problem(config))
    errors.extend(_local_root_problems(config, settings))
    if log_problem := _log_file_problem(config):
        errors.append({"loc": ("logging", "file"), "msg": log_problem, "type": "value_error"})
    if ca_problem := _ca_file_problem(config):
        errors.append(
            {"loc": ("connection", "tls_ca_file"), "msg": ca_problem, "type": "value_error"}
        )
    if errors:
        error = ValueError(format_config_errors(errors))
        if config._source_path is not None:
            error.add_note(config_file_note(config._source_path))
        raise error
    return config
