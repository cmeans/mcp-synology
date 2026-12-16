"""Reading a config file's YAML: SafeLoader, refusing a repeated key and one with no colon."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

import yaml

from mcp_synology.core.config.models import _SECTION_MODELS, AppConfig, ModuleConfig

if TYPE_CHECKING:
    from pydantic import BaseModel

# Conditional: a comma split can leave a key with or without a value (`a,B: x` gives `B: x`),
# so the hint says when it applies (QA rounds 4 and 5 on #469). One wording for every message.
# Which comma: every flow mapping has commas between its entries (QA round 6 on #469).
_SPLIT_HINT = (
    "if a value inside {…} has a comma of its own (not the one between entries), quote that value"
)


class ConfigValueError(yaml.YAMLError):
    """A value PyYAML parsed but couldn't build: a tag that doesn't fit it, such as
    `!!int Hunter2x`. PyYAML raises ValueError or AttributeError there, with the value in
    the message (#386). ``kind`` names the error PyYAML raised (``RecursionError`` for a
    file nested too deeply)."""

    kind: str = ""


class ConfigKeyError(yaml.YAMLError):
    """A mapping in the config file repeats a key, or has a key with no value inside
    `{…}` (#464). ``message`` is the whole user-facing text, with line numbers and only
    the config's own key names, module names and keys in a module's settings, never a
    value."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


_MERGE_TAG = "tag:yaml.org,2002:merge"
# A plain `=` key. SafeLoader rewrites this tag to text only while flattening, which comes
# after the checks, and has no constructor for it (QA round 2 on #532).
_VALUE_TAG = "tag:yaml.org,2002:value"
# A repeated module or settings key is named only in this form, so it can't forge a line
# of the error (QA round 2 on #532).
_NAMEABLE_KEY = re.compile(r"[\w.-]+")
# A pasted or generated file could repeat thousands of keys; nobody fixes those one by one.
_MAX_KEY_PROBLEMS = 50


class _ConfigLoader(yaml.SafeLoader):
    """SafeLoader that refuses a repeated key and a valueless key in a flow mapping (#464).

    PyYAML keeps the last of two equal keys without a word, so `https: true` then
    `https: false`, two `password:` lines, or a second, empty `connection:` silently
    replaced what the user wrote. And YAML splits `{password: Spring,device_id}` at the
    comma: the fragment `device_id` became a key with no value, and the password was cut
    short with no error. A key with a colon and nothing after it (`{device_id: }`) is
    still a key set to null; only the colon-less form is refused.
    """

    def construct_document(self, node: yaml.Node) -> Any:
        # Every mapping is checked as written, before anything is built: SafeLoader
        # flattens `<<: *base` merges in place (merged keys put in front of the node's
        # own), so a check while building would see an override as a repeat, both in the
        # merging mapping and in an anchor reused by alias after it was flattened.
        self._check_written_keys(node)
        # Only some types-PyYAML versions type this call, and mypy's strict mode fails on an ignore
        # it doesn't need, hence `unused-ignore` (#551). Its arguments are still checked.
        return super().construct_document(node)  # type: ignore[no-untyped-call,unused-ignore]

    def _check_written_keys(self, root: yaml.Node) -> None:
        # Every problem together, in file order (#511 PR 3): through an MCP client, each
        # round of fixing one and rerunning is a client restart.
        # Each node with the keys leading to it, so a repeat under `modules` or a module's
        # `settings` can be named (pre-QA on #532); a node shared by alias is checked once,
        # at the first path reached.
        problems: list[tuple[int, int, str]] = []
        stack: list[tuple[yaml.Node, tuple[str, ...]]] = [(root, ())]
        visited: set[int] = set()
        while stack:  # a loop, not recursion: an alias can make the graph share nodes
            node, path = stack.pop()
            if id(node) in visited:
                continue
            visited.add(id(node))
            if isinstance(node, yaml.MappingNode):
                problems.extend(self._check_mapping(node, path))
                # Reversed, so nodes pop in file order, and a node shared by alias is checked
                # where it's written: under `auth`, its keys stay hidden (QA round 3 on #532).
                for key_node, value_node in reversed(node.value):
                    name = key_node.value if isinstance(key_node, yaml.ScalarNode) else ""
                    stack.append((value_node, (*path, str(name))))
                    stack.append((key_node, path))
            elif isinstance(node, yaml.SequenceNode):
                stack.extend((item, path) for item in reversed(node.value))
        if problems:
            texts = [text for *_, text in sorted(problems)]
            more = len(texts) - _MAX_KEY_PROBLEMS
            if more > 0:
                texts = [*texts[:_MAX_KEY_PROBLEMS], f"… and {more} more like these."]
            raise ConfigKeyError("\n".join(texts))

    def _check_mapping(
        self, node: yaml.MappingNode, path: tuple[str, ...] = ()
    ) -> list[tuple[int, int, str]]:
        """This mapping's problems, each with the line and column it's on."""
        problems: list[tuple[int, int, str]] = []
        seen: dict[Any, tuple[int, int, bool]] = {}
        merge_at: tuple[int, int, bool] | None = None
        furthest = -1
        for key_node, value_node in node.value:
            # A key given by alias (`{*k: …}`) has its anchor's marks, from before this
            # mapping (pre-QA r4), in an earlier key or inside an earlier value (QA round 2
            # on #532): `_repeat_place` reports the mapping's own place then. A key written
            # here always comes after the last entry. A block value's end mark is the next
            # key's start.
            mark = key_node.start_mark
            clamped = mark.index < node.start_mark.index or mark.index <= furthest
            furthest = max(furthest, mark.index, value_node.end_mark.index - 1)
            line, column = mark.line + 1, mark.column + 1
            if key_node.tag == _MERGE_TAG:
                # Its keys may be overridden: YAML's own rule, not a repeat. A second `<<`
                # is a repeated key like any other (QA round 1 on #532). The first in a
                # list wins, so the later one goes first to keep the result (QA round 2).
                if merge_at is not None:
                    where = _repeat_place(node, merge_at, line, column, clamped)
                    problems.append(
                        (
                            line,
                            column,
                            f"The config file has `<<` twice in one section ({where}), and YAML "
                            "would silently let the later one win. Merge both in one, later one "
                            "first, since the first in a list wins: `<<: [*later, *earlier]`.",
                        )
                    )
                merge_at = (line, column, clamped)
                continue
            if node.flow_style and _has_no_colon(node, key_node, value_node):
                # Directly under `modules`, leaving it out would drop the module (QA round
                # 2 on #532).
                empty_advice = (
                    "to list a module with its defaults, give it a colon: "
                    "`{filestation: , photos: }`"
                    if path == ("modules",)
                    else "to leave a setting empty, leave it out"
                )
                problems.append(
                    (
                        line,
                        column,
                        f"The config file has a key with no value inside {{…}} (line {line}). "
                        "It isn't shown, since it may be part of a password. A colon needs a "
                        f"space after it (`host: nas`, not `host:nas`); {_SPLIT_HINT}; "
                        f"{empty_advice}.",
                    )
                )
                continue
            if not isinstance(key_node, yaml.ScalarNode):
                continue  # a list or mapping as a key: SafeLoader's own error follows
            key = (
                key_node.value if key_node.tag == _VALUE_TAG else self.construct_object(key_node)  # type: ignore[no-untyped-call,unused-ignore]
            )
            first = seen.get(key)
            if first is not None:
                # A module's name, and a key in its settings, can be named too: the
                # warnings already name them, since settings hold no credentials (pre-QA
                # on #532: a pasted second `filestation:` was "a key … isn't shown").
                known = isinstance(key, str) and (
                    key in _config_keys()
                    or (
                        _NAMEABLE_KEY.fullmatch(key) is not None
                        and (
                            path == ("modules",)
                            or (len(path) == 3 and path[0] == "modules" and path[2] == "settings")
                        )
                    )
                )
                where = _repeat_place(node, first, line, column, clamped)
                problems.append(
                    (
                        line,
                        column,
                        f"The config file has {f'`{key}`' if known else 'a key'} twice in one "
                        f"section ({where}), and YAML would silently keep only the last. "
                        "Remove one."
                        + ("" if known else " The key isn't shown: it may be part of a password."),
                    )
                )
                continue
            seen[key] = (line, column, clamped)
        return problems


def _repeat_place(
    node: yaml.MappingNode, first: tuple[int, int, bool], line: int, column: int, clamped: bool
) -> str:
    """Where a repeated key is: both lines, or on one line (`{k: 1, k: 2}`) the columns
    (pre-QA r3). If either came by alias, its marks are the mapping's, so "columns 4 and 4"
    (QA round 1 on #532); the mapping's own line is all there is."""
    if first[2] or clamped:
        start = node.start_mark.line + 1
        if node.flow_style:
            return f"in the {{…}} at line {start}"
        return f"in the section that starts at line {start}"
    if first[0] == line:
        return f"line {line}, columns {first[1]} and {column}"
    return f"lines {first[0]} and {line}"


def _has_no_colon(mapping: yaml.MappingNode, key_node: yaml.Node, value_node: yaml.Node) -> bool:
    """Whether a flow mapping's entry was written without a colon (`{a: 1, b}`)."""
    if not (isinstance(value_node, yaml.ScalarNode) and value_node.value == ""):
        return False
    if value_node.tag != "tag:yaml.org,2002:null":
        return False
    # An alias (`{a: *empty}`, `{*k: }`) reuses its anchor's node, written before this
    # mapping, so the marks don't describe this entry (pre-QA r3 on #511 PR 2).
    start = mapping.start_mark.index
    if key_node.start_mark.index < start or value_node.start_mark.index < start:
        return False
    if value_node.start_mark.index < key_node.end_mark.index:
        return False  # `{a: &z , b: *z}`: an anchor earlier in this same mapping
    buffer = getattr(key_node.end_mark, "buffer", None)
    if not isinstance(buffer, str):
        return False  # pragma: no cover - text input always keeps its buffer
    between = buffer[key_node.end_mark.index : value_node.start_mark.index]
    # The colon must come right after the key (spaces aside): a comment holding one
    # (`{password: Spr,ing # x: y`) doesn't count (pre-QA r1 on #511 PR 2).
    return not between.lstrip().startswith(":")


def parse_config_text(text: str, *, check_keys: bool = True) -> Any:
    """Load a config file's YAML: `yaml.safe_load` refusing repeated keys and valueless
    flow keys (`ConfigKeyError`, #464), with any error building a value raised as
    `ConfigValueError`.

    A tag that doesn't fit its value makes PyYAML raise ValueError (`!!int Hunter2x`),
    KeyError (`!!bool Hunter2x`), AttributeError (`!!timestamp Hunter2x`) and so on, each
    naming the value (#386). Every loader of a config file goes through here.

    ``check_keys=False`` skips the key checks, for a file the program writes (the shared
    `global.yaml`): there a repeated key keeps the last, as before, rather than making
    the whole file unreadable (QA round 1 on #532).
    """
    loader = _ConfigLoader if check_keys else yaml.SafeLoader
    try:
        return yaml.load(text, Loader=loader)  # noqa: S506 - SafeLoader or its subclass
    except yaml.YAMLError:
        raise
    except Exception as e:  # noqa: BLE001 - any constructor error; its text names the value
        error = ConfigValueError(type(e).__name__)
        error.kind = type(e).__name__
        raise error from None


def _config_keys() -> set[str]:
    """Every key the config's own sections define: the only ones a YAML error may name,
    so a password's text on its own line is never mistaken for a key (#386)."""
    models: list[type[BaseModel]] = [AppConfig, ModuleConfig, *_SECTION_MODELS.values()]
    return {name for model in models for name in model.model_fields}
