"""Checks on a tool call's arguments, and the served schemas they're read from."""

from __future__ import annotations

import contextlib
import inspect
import json
from types import NoneType, UnionType
from typing import (
    TYPE_CHECKING,
    Annotated,
    Any,
    NoReturn,
    Union,
    get_args,
    get_origin,
    get_type_hints,
)

from pydantic import AfterValidator
from pydantic.fields import FieldInfo

from mcp_synology.core.errors import ErrorCode
from mcp_synology.core.formatting import error_response, forges
from mcp_synology.server.registry import _MODULE_REGISTRY

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from pydantic import ValidationError

_NULL_SCHEMA = {"type": "null"}


def _compact_schema(node: Any) -> Any:
    """Return a copy of a JSON schema without what a model can't use (#163).

    Drops every ``title`` (pydantic's restatement of the parameter name) and
    collapses ``{"anyOf": [T, {"type": "null"}], "default": null}`` into ``T``:
    the parameter stays out of ``required``, so leaving it out still means "not
    set". Everything else is kept, including ``description``/``enum``/``examples``.
    MCPServer validates arguments against each function's pydantic model, not this
    advertised schema, so what the server accepts doesn't change.
    """
    if isinstance(node, list):
        return [_compact_schema(item) for item in node]
    if not isinstance(node, dict):
        return node
    out = {key: _compact_schema(value) for key, value in node.items() if key != "title"}
    any_of = out.get("anyOf")
    if (
        isinstance(any_of, list)
        and len(any_of) == 2
        and _NULL_SCHEMA in any_of
        and "default" in out
        and out["default"] is None
    ):
        branches = [branch for branch in any_of if branch != _NULL_SCHEMA]
        if len(branches) == 1 and isinstance(branches[0], dict):
            rest = {k: v for k, v in out.items() if k not in ("anyOf", "default")}
            return {**branches[0], **rest}
    return out


# Arguments a line break may be part of, and parameters renamed since a release: a call with an old
# name is refused with its replacements, from this table, never the caller's text (#615). Every
# module's, enabled or not.
_FREE_TEXT_ARGUMENTS = frozenset[str]().union(
    *(m.MODULE_INFO.free_text_parameters for m in _MODULE_REGISTRY.values())
)

_RENAMED = {
    old: new
    for m in _MODULE_REGISTRY.values()
    for old, new in m.MODULE_INFO.renamed_parameters.items()
}


def _refuse_forging_arguments(arguments: dict[str, Any]) -> None:
    """Refuse an argument holding a character a reply may not carry as it is (#604): a tool
    could echo it into a line of its own, which reads as the server's. Replies show such
    characters escaped, so a name the server showed never holds one. One check for every
    tool's arguments, names, paths and tags alike, checked as given: a tool may echo a value
    before or without dropping its padding (a search pattern). The refusal names the argument
    only: its value may be a password."""
    stack: list[tuple[str, Any]] = [
        (key, value) for key, value in arguments.items() if key not in _FREE_TEXT_ARGUMENTS
    ]
    for key, value in list(stack):
        if isinstance(value, str) and value.lstrip()[:1] in ("[", "{"):
            # The SDK parses a top-level list or dict sent as a JSON string
            # (FuncMetadata.pre_parse_json, for Claude Desktop): check what the tool will get as
            # well. A `str` parameter holding such text gets the same check, which is cautious.
            with contextlib.suppress(ValueError, RecursionError):
                stack.append((key, json.loads(value)))
    while stack:
        key, value = stack.pop()
        if isinstance(value, str) and forges(value):
            error_response(
                ErrorCode.INVALID_PARAMETER,
                f"`{key}` has a control character, line or paragraph separator, bidi control or "
                "tag character, which isn't allowed: replies show them escaped, so a name that "
                "holds one can't be used here.",
                retryable=False,
                param=key,
                suggestion="Pass it without such characters. For an item on the NAS whose name "
                "holds one, pass its ID where the tool takes one, or rename it there (in DSM) "
                "and use its new name. For a local path, "
                "retype it (a path copied from Windows may begin with an invisible mark), with "
                "a Windows path's backslashes doubled in JSON (`C:\\\\new`, or `\\n` is a "
                "line break).",
            )
        if isinstance(value, list):
            stack.extend((key, v) for v in value)
        elif isinstance(value, dict):
            stack.extend((key, k) for k in value)  # a key could be echoed as a value is
            stack.extend((key, v) for v in value.values())


def _input_types(
    annotation: Any, metadata: Sequence[Any] = (), seen: tuple[Any, ...] = ()
) -> list[Any]:
    """The types an annotation accepts, through ``Annotated``, type aliases and unions: mcp
    2.4's own reading (``func_metadata._input_types``), which ``_takes_text`` follows. Metadata
    that gets the raw input (a before, wrap or plain validator, such as ``NumberIsText``'s) may
    accept anything."""
    if any(
        hasattr(m, "__get_pydantic_core_schema__") and not isinstance(m, AfterValidator)
        for m in metadata
    ):
        return [Any]
    value = getattr(annotation, "__value__", None)
    if type(annotation).__name__ == "TypeAliasType" and annotation not in seen:
        return _input_types(value, seen=(*seen, annotation))
    origin, args = get_origin(annotation), get_args(annotation)
    if origin is Annotated:
        return _input_types(args[0], args[1:], seen)
    if origin is Union or origin is UnionType:
        return [t for arg in args for t in _input_types(arg, seen=seen)]
    return [annotation]


def _takes_text(annotation: Any) -> bool:
    """Whether the SDK hands a string argument for a parameter of this type to the tool as
    sent (#994). mcp 2.4 reads a string as JSON first (``FuncMetadata.pre_parse_json``, for
    clients that send a list as a JSON string) unless the parameter is ``str`` (with any
    validator), or a union of text, numbers, booleans and None, text among them, with no
    validator that sees the raw input. 2.3 kept the text only for a plain ``str``. The
    served schema can't tell these apart: ``str | None`` and ``NumberIsText | None`` are both
    ``anyOf`` string and null. ``tests/core/test_server.py`` checks this against the SDK for
    every tool."""
    field = FieldInfo.from_annotation(annotation)
    if field.annotation is str:  # a validator on a bare `str` too, as the SDK reads it
        return True
    types = _input_types(field.annotation, field.metadata)
    return str in types and all(t in (str, int, float, bool, NoneType) for t in types)


def _parsed_parameters(fn: Callable[..., Any]) -> dict[str, bool]:
    """Each parameter of tool function ``fn`` and whether the SDK reads a string argument
    for it as JSON first (not ``_takes_text``). A function whose annotations can't be read
    gives {}: every parameter then counts as parsed, which only refuses more."""
    try:
        hints = get_type_hints(fn, include_extras=True)
    except Exception:  # noqa: BLE001 - a name the annotations can't resolve: be cautious
        return {}
    return {
        name: not _takes_text(hints[name])
        for name in inspect.signature(fn).parameters
        if name in hints
    }


def _refuse_text_the_sdk_would_parse(
    tool: str, arguments: dict[str, Any], schemas: dict[str, Any], parsed_text: set[str]
) -> None:
    """Refuse text for a text parameter that the SDK would read as JSON and replace (#621).

    The SDK parses a string argument as JSON for a parameter that doesn't take text as sent
    (``_takes_text``), for clients that send a list as a JSON string, and keeps the result in
    place of the text unless it's a string or a number (``true`` and ``false`` count: a bool is
    an int): so `"null"` became None and the argument was dropped (`album_name="null"` listed
    everything), and `"[1]"` or `"{}"` became a list or a dict, which then failed as the wrong
    type. For such a parameter that the schema says is text (``parsed_text``), neither is what
    the caller meant, so it's refused, without quoting the text. A parameter that takes text as
    sent (a plain ``str``, or ``str | None`` since mcp 2.4: `rename new_name="[2024]"`,
    `pattern="null"`) is left alone. Keeping the text instead isn't possible through the SDK's
    documented API: it parses before any tool code runs."""
    for key, value in arguments.items():
        schema = schemas.get(key)
        if not isinstance(value, str) or not isinstance(schema, dict):
            continue
        if key not in parsed_text or schema.get("type") != "string":
            continue
        try:
            parsed = json.loads(value)  # a tool argument, as the SDK would parse it
        except (ValueError, RecursionError):
            continue
        # The SDK's own rule (pre_parse_json): it keeps a string or a number (bool included).
        if not isinstance(parsed, str | int | float):
            error_response(
                ErrorCode.INVALID_PARAMETER,
                f"{tool} failed: `{key}` can't be this text as it is: it reads as JSON (null, "
                "a list or an object), which the MCP layer would turn into something other "
                "than text. Nothing was done.",
                retryable=False,
                param=key,
                suggestion="This exact text can't be passed here. For a name on the NAS, use "
                "the item's ID where the tool takes one, or rename it in DSM; for a new name "
                "or a password, choose another; otherwise check the value is the one you meant.",
            )


def _refuse_unknown_arguments(tool: str, arguments: dict[str, Any], accepted: set[str]) -> None:
    """Refuse an argument the tool doesn't take (#615). The SDK drops one silently, and the
    call then runs on defaults: `upload_photos folder=...` uploaded into the root. The
    refusal is the server's own text only: a renamed parameter's replacements (`_RENAMED`)
    or the tool's parameter list, never the unknown name, which the caller wrote and could
    carry an instruction or forge a line (OWASP: tool output is an injection path)."""
    unknown = [key for key in arguments if key not in accepted]
    if not unknown:
        return
    renamed = [
        (old, [n for n in _RENAMED[old] if n in accepted])
        for old in sorted(set(unknown) & set(_RENAMED))
        if any(n in accepted for n in _RENAMED[old])
    ]
    others = len(unknown) - len(renamed)
    parts = [f"`{old}` is now {' or '.join(f'`{n}`' for n in new)}." for old, new in renamed]
    if others:
        parts.append(
            f"{others} other argument(s) aren't parameters of {tool}."
            if renamed
            else f"{others} argument(s) aren't parameters of {tool}."
        )
    error_response(
        ErrorCode.INVALID_PARAMETER,
        f"{tool} failed: " + " ".join(parts) + " Nothing was done.",
        retryable=False,
        param=renamed[0][0] if renamed and not others else None,
        valid=sorted(accepted),
        suggestion=(
            f"Pass only {tool}'s own parameters, listed in valid."
            if accepted
            else f"{tool} takes no parameters: call it with none."
        ),
    )


def _validation_error_response(tool: str, error: ValidationError, accepted: set[str]) -> NoReturn:
    """``error`` (the SDK's argument validation) as a structured error that names each field
    and what's wrong with it, never the value: pydantic's own text quotes the input, a
    password included (#619). Only the top-level field is named: it's one of the tool's own
    parameters (unknown ones are refused before this), while a deeper location could hold a
    key the caller wrote."""
    problems: dict[str, str] = {}
    for err in error.errors(include_url=False, include_input=False, include_context=False):
        field = str(err["loc"][0]) if err["loc"] else "arguments"
        message = (
            "is required"
            if err["type"] == "missing"
            else _VALIDATION_MESSAGES.get(err["type"], "has a value of the wrong type or form")
        )
        if err["type"] == "value_error" and field.endswith(("_id", "_ids")):
            # Only `whole_number`'s refusal (`modules/params.py`: a value that isn't an ID); "must
            # be a list" and "must be text" stay as they are (pre-QA r6 on #615: a bare ID for an
            # ID list was told to go in the name list).
            # The likeliest mistake since #615's split: a name in an ID field. Name its twin
            # (QA round 1 on #615).
            plural = field.endswith("_ids")
            base = field.removesuffix("_ids" if plural else "_id")
            twins = [f"{base}_{kind}{'s' if plural else ''}" for kind in ("name", "path")]
            twin = next((t for t in twins if t in accepted), None)
            kind = "name" if twin and "_name" in twin else "path"
            message = "must be an ID, a whole number" + (
                f" (a {kind} goes in `{twin}`)" if twin else ""
            )
        problems.setdefault(field, message)
    text = "; ".join(f"`{field}` {message}" for field, message in problems.items())
    error_response(
        ErrorCode.INVALID_PARAMETER,
        f"{tool} failed: {text}. Nothing was done.",
        retryable=False,
        param=next(iter(problems), None),
        suggestion="Check those parameters against the tool's input schema and try again.",
    )


# pydantic error types the reply explains in words of its own, never pydantic's message (which
# can quote the input).
_VALIDATION_MESSAGES = {
    "int_type": "must be a whole number",
    "int_parsing": "must be a whole number",
    "int_from_float": "must be a whole number",
    "string_type": "must be text",
    "bool_type": "must be true or false",
    "bool_parsing": "must be true or false",
    "list_type": "must be a list",
    "dict_type": "must be an object",
    "float_type": "must be a number",
    "float_parsing": "must be a number",
    "value_error": "has a value it doesn't take",
}
