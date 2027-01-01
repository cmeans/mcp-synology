"""The instructions clients get: the built-in text, each module's section and the notices."""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING

from mcp_synology.core.builtin_text import load_instruction
from mcp_synology.core.config.discovery import _shown_path
from mcp_synology.core.display import shown_local
from mcp_synology.core.formatting import path_list
from mcp_synology.modules import PermissionTier
from mcp_synology.modules.runtime import module_local_roots
from mcp_synology.server.registry import _MODULE_REGISTRY, _writes_registered

if TYPE_CHECKING:
    from collections.abc import Mapping
    from types import ModuleType

    from pydantic import BaseModel

    from mcp_synology.core.config.models import AppConfig
    from mcp_synology.server.registry import _ModulePlan


# On every connection; each module's own section is its `ModuleInfo.instructions` (#169).
_BASE_INSTRUCTIONS = load_instruction("server.md")

# Only when a tool reads or writes local files.
_LOCAL_MACHINE_INSTRUCTIONS = load_instruction("local.md")

# A comment that fills its whole line (allowing indentation) goes with its line break;
# anywhere else only the comment goes, so the text around it keeps its line breaks.
# The whole-line alternative must not cross a "-->": with DOTALL a lazy ".*?" would
# otherwise run on past a comment that has text after it, to a later "-->", and
# delete the instruction text between them (QA round 1, #164).
_HTML_COMMENT = re.compile(
    r"^[ \t]*<!--(?:(?!-->).)*-->[ \t]*\n|<!--.*?-->", re.DOTALL | re.MULTILINE
)

_TEMPLATE_VAR = re.compile(r"\{([a-z_]+)\}")


def _fill_template(text: str, template_vars: Mapping[str, str | None]) -> str:
    """Replace the documented ``{name}`` template variables and nothing else.

    ``str.format_map`` read every brace as a field, so a custom instruction such as
    ``Use JSON like {"a": 1}`` raised ``KeyError`` and ``serve`` failed to start. Any
    other brace, including an unknown ``{name}``, is left as written.
    """

    def fill(m: re.Match[str]) -> str:
        name = m.group(1)
        # str() as format_map did: a value typed Optional (instance_id) reads "None", not "".
        return str(template_vars[name]) if name in template_vars else m.group(0)

    return _TEMPLATE_VAR.sub(fill, text)


def _strip_html_comments(text: str) -> str:
    """Remove ``<!-- ... -->`` blocks from instruction text.

    A comment on a line of its own is removed with that line; elsewhere only the comment
    is removed, so it never joins the lines around it.

    Comments are notes for whoever edits the file. Stripping happens before the template
    variables are filled in (``_fill_template``), so a comment's ``{placeholders}`` are
    never filled in and sent to the model. An unclosed ``<!--`` is left as written (#163).
    """
    return _HTML_COMMENT.sub("", text)


def _module_sections(plan: _ModulePlan) -> list[str]:
    """Each enabled module's own section, in the registry's order whatever the config's (#169)."""
    enabled = {name: (module, allowed) for name, module, _, allowed in plan}
    sections = []
    for name in _MODULE_REGISTRY:
        module, allowed = enabled.get(name, (None, set()))
        if module is not None and module.MODULE_INFO.instructions is not None:
            writes = _writes_registered(module, allowed)
            sections.append(module.MODULE_INFO.instructions(writes=writes))
    return [s for s in sections if s]


def _withheld_line(mod_name: str, module: ModuleType, permission: str, allowed: set[str]) -> str:
    """The module's tools this connection doesn't serve, and how to turn them on, or ''."""
    withheld = [t for t in module.MODULE_INFO.tools if t.name not in allowed]
    if not withheld:
        return ""
    names = ", ".join(t.name for t in withheld)
    switches: dict[str, list[str]] = {}
    for tool in withheld:
        if tool.setting:
            switches.setdefault(tool.setting, []).append(tool.name)
    if PermissionTier(permission) < PermissionTier.WRITE:
        also = "".join(
            f" {' and '.join(tools)} also need{'s' * (len(tools) == 1)} `{switch}: true` under "
            "its `settings:`."
            for switch, tools in switches.items()
        )
        return (
            f"{mod_name} is {permission}-only here. Withheld: {names}. To enable them, the user "
            f"sets `permission: write` for {mod_name} in the mcp-synology config.{also}"
        )
    keys = " and ".join(f"`{switch}: true`" for switch in switches)
    return (
        f"{mod_name} withholds {names} here. To enable them, the user sets {keys} under "
        f"`settings:` for {mod_name} in the mcp-synology config."
    )


# The rules a model needs before its first call on a connection, which the server instructions'
# SERVER IDENTITY and PERMISSIONS give. Claude Desktop's chat never delivers a local server's
# instructions, and Claude Code cuts them, and each tool description, after 4,096 characters;
# both deliver tool descriptions within that (#904, measured with mcp-instructions-canary), so
# each module's discovery tools carry them too. Only those tools do: a request whose first call
# is another tool gets the rules only from the instructions.
_CONNECTION_RULE = (
    "This is the '{name}' NAS connection: when the user names one, use these tools only if it's "
    "this one. When a request names none, follow whatever the user has set or said that makes "
    "one connection the default, or that names which to use for it; otherwise use this one only "
    "if it's the only NAS connection, and ask which if there are several. If a call fails, ask "
    "the user: don't retry it on another connection."
)
_WITHHELD_RULE = "If the user asks for a withheld tool, say it exists and how to enable it."


def _description_notes(config: AppConfig, plan: _ModulePlan) -> dict[str, str]:
    """What each enabled module's discovery tools add to their descriptions (#904)."""
    notes: dict[str, str] = {}
    for mod_name, module, mod_config, allowed in plan:
        rule = _CONNECTION_RULE.format(name=config.display_name)
        if withheld := _withheld_line(mod_name, module, mod_config.permission, allowed):
            rule += f" {withheld} {_WITHHELD_RULE}"
        for tool in module.MODULE_INFO.discovery_tools:
            if tool in allowed:
                notes[tool] = rule
    return notes


def _withheld_tools_notice(config: AppConfig, plan: _ModulePlan) -> str:
    """Say which tools this connection doesn't register, and how to enable them.

    A read-only connection hides its WRITE tools, so a model (or a directory's
    scorer) couldn't tell they exist and might say the server can't move or
    delete files. Registration itself is unchanged.
    """
    lines: list[str] = []
    for mod_name, module, mod_config, allowed in plan:
        if withheld := _withheld_line(mod_name, module, mod_config.permission, allowed):
            lines.append(f"- {withheld}")
    enabled = {name for name, _, _, _ in plan}
    for mod_name in sorted(set(_MODULE_REGISTRY) - enabled):
        info = _MODULE_REGISTRY[mod_name].MODULE_INFO
        if mod_name in config.modules:
            # Listed but `enabled: false`: adding it again wouldn't help.
            fix = f"set `enabled: true` for `{mod_name}`"
        else:
            fix = f"add `{mod_name}` under `modules:`"
        needs = f" (it needs {info.needs})" if info.needs else ""
        lines.append(
            f"- The {mod_name} module ({len(info.tools)} tools) is not enabled. The user can "
            f"{fix} in the mcp-synology config{needs}."
        )
    if not lines:
        return ""
    return (
        "\n\nPERMISSIONS:\n"
        "Some mcp-synology tools aren't available on this connection. If the user "
        "asks for one, say it exists but isn't enabled, and how to enable it; don't "
        "say the server can't do it.\n" + "\n".join(lines)
    )


def _local_paths_notice(
    config: AppConfig, plan: _ModulePlan, settings: dict[str, BaseModel | None]
) -> str:
    """Name the local folders each module's tools may use (allowed_local_paths, #257)."""
    lines: list[str] = []
    for mod_name, module, _, allowed in plan:
        local_files = module.MODULE_INFO.local_files
        tools = [t for t in local_files.tools if t in allowed] if local_files else []
        if not tools:  # name only the registered tools: no upload tool at permission: read (#318)
            continue
        roots = module_local_roots(mod_name, settings[mod_name], config.allowed_local_paths)
        # As replies write a local path (#697), one a line when there are two or more (#693).
        lines.append(
            path_list(
                f"{local_files.says(tools)} inside these folders (or below them)",
                [shown_local(r) for r in roots],
            )
        )
    if not lines:
        return ""
    return (
        "\n\nLOCAL PATHS:\n"
        + "\n".join(lines)
        + "\nAnything else is refused; the user can add folders with allowed_local_paths, "
        "at the top level of the config for every module or in a module's settings "
        "(without a top-level list, a module's list replaces the Downloads default)."
    )


def _read_instructions_file(config: AppConfig) -> tuple[str | None, str | None]:
    """The instructions file's text, or why it can't be used (never its bytes)."""
    if not config.instructions_file:
        return None, None
    path = Path(config.instructions_file)
    try:
        path = path.expanduser()
        # A named pipe would hang the server here, and a device could read forever.
        if path.exists() and not path.is_file():
            reason = "it isn't a regular file"
        else:
            return path.read_text(encoding="utf-8"), None
    except UnicodeDecodeError:
        reason = "it isn't valid UTF-8"
    except OSError as e:
        reason = e.strerror or type(e).__name__
    except (RuntimeError, ValueError):  # an unknown ~user; a path this locale can't encode
        # As written: made absolute, `~nosuchuser/x` names a folder nobody asked for.
        return (
            None,
            f"instructions_file {config.instructions_file!r} can't be read (the path isn't "
            "usable): using the built-in text.",
        )
    return (
        None,
        f"instructions_file {_shown_path(path)!r} can't be read ({reason}): using the built-in "
        "text.",
    )
