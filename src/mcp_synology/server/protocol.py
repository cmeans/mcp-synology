"""The MCP server class: how tools are listed and called."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, cast

import httpx
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError, UnexpectedToolError
from mcp.shared.exceptions import MCPError, UrlElicitationRequiredError
from mcp.types import CallToolResult, Icon, TextContent
from pydantic import ValidationError

from mcp_synology.core.certificate_watch import watch_certificates
from mcp_synology.core.errors import SynologyError
from mcp_synology.core.formatting import forges, synology_error_response
from mcp_synology.core.redaction import redact_urls
from mcp_synology.server.arguments import (
    _compact_schema,
    _parsed_parameters,
    _refuse_forging_arguments,
    _refuse_text_the_sdk_would_parse,
    _refuse_unknown_arguments,
    _validation_error_response,
)
from mcp_synology.server.errors import (
    _transport_error_response,
    certificate_note,
    with_certificate_failure,
)
from mcp_synology.server.replies import (
    REPLY_LABEL,
    _labeled,
    _redacted_strings,
    _scrubbed,
    _scrubbed_model,
    _scrubbed_result,
    _warn_masked,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from mcp.server.mcpserver import Context
    from mcp.types import InputRequiredResult, ToolAnnotations
    from mcp.types import Tool as MCPTool

    from mcp_synology.server.updates import UpdateNotifier

logger = logging.getLogger(__name__)


class _SynologyServer(MCPServer):
    """MCPServer with compacted tool schemas, text-only results and error details kept.

    mcp 2.x documents ``list_tools()`` and ``call_tool()`` as what the protocol handlers
    call, and ``add_tool()`` as what the ``tool()`` decorator calls, so these overrides
    take effect without touching SDK internals.
    """

    # Set by create_server: the update notice goes on the session's first tool result,
    # whichever module the tool belongs to (#314).
    update_notices: UpdateNotifier | None = None

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        # Tools come only through ``add_tool``, which records which of their parameters the
        # SDK parses (#994). The SDK takes ``tools=`` without calling it, and keeps the last of
        # two with one name where ``add_tool`` keeps the first; ``extensions=`` mixes the two.
        # Neither is used here, so both are refused rather than tracked.
        if kwargs.get("tools") or kwargs.get("extensions"):
            raise TypeError("_SynologyServer registers its tools through add_tool only (#994)")
        # Each tool's parameters and whether the SDK reads a string argument for each as JSON
        # first (``_parsed_parameters``), set by ``add_tool``.
        self._synology_parsed: dict[str, dict[str, bool]] = {}
        super().__init__(*args, **kwargs)

    def add_tool(
        self,
        fn: Callable[..., Any],
        name: str | None = None,
        title: str | None = None,
        description: str | None = None,
        annotations: ToolAnnotations | None = None,
        icons: list[Icon] | None = None,
        meta: dict[str, Any] | None = None,
        structured_output: bool | None = None,
    ) -> None:
        """Register every tool as unstructured (#377).

        Every tool returns text written for the model. Left to auto-detect, the SDK
        treats ``-> str`` as structured: it gives each tool an ``outputSchema`` of
        ``{"result": string}`` (about 7,000 characters across the tool list) and sends
        each reply twice, as ``content`` and again as ``structuredContent``. Only an
        explicit ``structured_output=True`` keeps it.
        """
        super().add_tool(
            fn,
            name=name,
            title=title,
            description=description,
            annotations=annotations,
            icons=icons,
            meta=meta,
            structured_output=structured_output is True,
        )
        # Read from the function itself: the served schema can't tell text the SDK keeps
        # from text it parses (#994). After the SDK has taken the tool; the first one
        # registered under a name is the one it keeps, so the first record stays too.
        self._synology_parsed.setdefault(name or fn.__name__, _parsed_parameters(fn))

    def remove_tool(self, name: str) -> None:
        """Remove the tool and its record of parsed parameters (#994), so a tool added
        later under the same name gets its own."""
        super().remove_tool(name)
        self._synology_parsed.pop(name, None)

    async def list_tools(self) -> list[MCPTool]:
        """Serve each tool's input schema compacted (#163)."""
        return [
            tool.model_copy(update={"input_schema": _compact_schema(tool.input_schema)})
            for tool in await super().list_tools()
        ]

    async def call_tool(
        self, name: str, arguments: dict[str, Any], context: Context[Any, Any] | None = None
    ) -> CallToolResult | InputRequiredResult:
        """Run the tool (``_call_tool``), then add a pending update notice to its result.

        A certificate failure the tool met and reported in its own words is explained too (#886).

        The notice goes on the first result after the background check finds a version
        to announce, for any module's tool and for an error too (#314). Before, only File
        Station's tools carried it. It's taken only for a result that can carry it (not an
        input request), and taking it can't fail the tool.
        """
        self._recheck_updates()
        try:
            with watch_certificates() as watch:
                result = await self._call_tool(name, arguments, context)
        except ToolError as exc:
            notice = await self._take_update_notice()
            told = str(with_certificate_failure(exc, watch))
            text = _scrubbed(told, "error", name) + _scrubbed(notice, "error", name)
            raise type(exc)(f"{REPLY_LABEL}\n{text}") from exc.__cause__
        except MCPError as exc:
            # A protocol error a tool raised goes to the client as it is: its message and data
            # are scrubbed here (QA round 1 on #681). No tool raises one today.
            message = f"{REPLY_LABEL}\n{_scrubbed(exc.error.message, 'error', name)}"
            # A URL elicitation's data is the link the user must open: kept as it is.
            data = (
                exc.error.data
                if isinstance(exc, UrlElicitationRequiredError)
                else _redacted_strings(exc.error.data)
            )
            if data != exc.error.data:
                _warn_masked("error data", name)
            exc.error = exc.error.model_copy(update={"message": message, "data": data})
            exc.args = (exc.error.code, message, data)
            raise
        if not isinstance(result, CallToolResult):
            # An input request (elicitation): its messages are text the client shows.
            return cast("InputRequiredResult", _scrubbed_model(result, name, "input request"))
        notice = certificate_note(watch) + await self._take_update_notice()
        if notice:
            texts = [i for i, c in enumerate(result.content) if isinstance(c, TextContent)]
            if texts:
                content = list(result.content)
                last = content[texts[-1]]
                assert isinstance(last, TextContent)
                content[texts[-1]] = last.model_copy(update={"text": last.text + notice})
                result = result.model_copy(update={"content": content})
            else:
                result = result.model_copy(
                    update={"content": [*result.content, TextContent(type="text", text=notice)]}
                )
        # After the notice, so the reply's every text, the notice's too, is scrubbed (#514).
        return _labeled(_scrubbed_result(result, name))

    async def _parameters(self, name: str) -> tuple[dict[str, Any], set[str]] | None:
        """Tool ``name``'s parameters and their schemas as served (compacted), from the
        documented ``list_tools()``, and the ones whose string arguments the SDK reads as JSON
        first (recorded by ``add_tool``; one not recorded counts as parsed); None for an
        unknown tool."""
        for tool in await super().list_tools():
            if tool.name == name:
                schema = _compact_schema(tool.input_schema or {})
                properties = schema.get("properties", {})
                compact = dict(properties) if isinstance(properties, dict) else {}
                parsed = self._synology_parsed.get(name, {})
                return compact, {k for k in compact if parsed.get(k, True)}
        return None

    def _recheck_updates(self) -> None:
        """Start a stale update check again, in the background (#785); never fails a tool."""
        if self.update_notices is None:
            return
        try:
            self.update_notices.recheck_if_stale()
        except Exception:  # noqa: BLE001 - an update check must never fail a tool
            logger.debug("Couldn't start the update check again", exc_info=True)

    async def _take_update_notice(self) -> str:
        if self.update_notices is None:
            return ""
        try:
            return await self.update_notices.take_update_notice()
        except Exception:  # noqa: BLE001 - a notice must never fail a tool that worked
            logger.debug("Couldn't deliver the update notice", exc_info=True)
            return ""

    async def _call_tool(
        self, name: str, arguments: dict[str, Any], context: Context[Any, Any] | None = None
    ) -> CallToolResult | InputRequiredResult:
        """Keep the message of an exception that isn't a ``ToolError``.

        mcp 2.x sends the model only "Error executing tool <name>" for one, where 1.x
        added the message. Login failures reach here as ``AuthenticationError`` (from
        ``SharedClientManager.get_client()``), so without this the model loses hints
        like "run mcp-synology setup". A ``SynologyError`` becomes the usual structured
        error; anything else keeps 1.x's text, with any URL in it redacted (#232).

        Both get the "Error executing tool <name>: " prefix the SDK puts on a
        ``ToolError`` raised inside a handler, so every error reads the same. A
        ``SynologyError`` stays a plain ``ToolError`` (logged at INFO, no traceback);
        anything else stays an ``UnexpectedToolError``, which the SDK logs at ERROR
        with the traceback.

        A network error talking to DSM (httpx ``TransportError``, e.g. a ``ReadTimeout``
        while DSM is busy) is anticipated too: a structured ``timeout`` or
        ``unavailable`` error. httpx timeouts stringify to ``''``, which reached the
        model as "Error executing tool delete_files: " (#237).
        """
        prefix = f"Error executing tool {name}: "
        if forges(name):
            # The SDK echoes an unknown tool's name ("Unknown tool: ..."), raw.
            raise ToolError("Unknown tool: its name has a character a reply can't show as is.")
        parameters = await self._parameters(name)
        if parameters is None:
            # The SDK's "Unknown tool: <name>" quotes the caller's text (#619).
            raise ToolError("Unknown tool: no tool has that name. List the tools again.")
        accepted, parsed_text = parameters
        try:
            # First, so the forging check below names only the tool's own parameters.
            _refuse_unknown_arguments(name, arguments, set(accepted))
            _refuse_text_the_sdk_would_parse(name, arguments, accepted, parsed_text)
            _refuse_forging_arguments(arguments)
        except ToolError as refused:
            raise ToolError(f"{prefix}{refused}") from None
        try:
            return await super().call_tool(name, arguments, context)
        except UnexpectedToolError as exc:
            cause = exc.__cause__
            if isinstance(cause, SynologyError):
                try:
                    synology_error_response(name, cause)
                except ToolError as structured:
                    raise ToolError(f"{prefix}{structured}") from cause
            # Backstop for #232: a crash naming a DSM URL mustn't hand the model its
            # passwd or _sid. Known DSM HTTP failures never carry the URL (DsmHttpError).
            if isinstance(cause, httpx.TransportError):
                try:
                    _transport_error_response(cause)
                except ToolError as structured:
                    raise ToolError(f"{prefix}{structured}") from cause
            # Never an empty message: httpx-style errors stringify to '' (#237).
            text = redact_urls(str(cause)) if cause is not None else ""
            # Deliberately against UnexpectedToolError's docstring ("the SDK raises this
            # itself... you never raise it"): re-raising it with the message restored keeps
            # the SDK's ERROR-level log with the traceback, which a plain ToolError (logged
            # at INFO) would lose (#114).
            raise UnexpectedToolError(f"{prefix}{text or type(cause).__name__}") from cause
        except ToolError as exc:
            if not isinstance(exc.__cause__, ValidationError):
                raise
            # pydantic's message quotes the arguments, values included: a password came
            # back in the reply (#619). Rewritten with the fields and what's wrong only; the
            # cause stays, so the SDK still logs just the field names.
            try:
                _validation_error_response(name, exc.__cause__, set(accepted))
            except ToolError as structured:
                raise ToolError(f"{prefix}{structured}") from exc.__cause__
