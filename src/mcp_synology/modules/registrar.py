"""How a module registers its tools (#910): name, description, annotations and title come from
its ``MODULE_INFO``, and a tool the connection's tier doesn't allow isn't registered."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, TypeVar

from mcp_synology.modules import default_annotations

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Mapping

    from mcp_synology.core.client import DsmClient
    from mcp_synology.modules import ModuleInfo, RegisterContext

_Tool = TypeVar("_Tool", bound="Callable[..., Any]")


class ToolRegistrar:
    """Registers one module's tools on ``ctx.server``.

    ``descriptions`` replaces ``MODULE_INFO``'s text for a tool whose description depends on
    the settings."""

    def __init__(
        self,
        ctx: RegisterContext,
        info: ModuleInfo,
        *,
        descriptions: Mapping[str, str] | None = None,
    ) -> None:
        self._ctx = ctx
        self._tools = {tool.name: tool for tool in info.tools}
        self._descriptions = dict(descriptions or {})

    def tool(self, name: str) -> Callable[[_Tool], _Tool]:
        """Decorator: serve the function as the tool ``name``, or leave it unregistered when the
        tier doesn't allow it. A name ``MODULE_INFO`` doesn't list is a ``KeyError``, allowed
        or not."""
        info = self._tools[name]
        if name not in self._ctx.allowed_tools:
            return lambda function: function
        return self._ctx.server.tool(
            name=name,
            title=info.title,
            description=self._descriptions.get(name, info.description),
            annotations=info.annotations or default_annotations(info.permission_tier),
        )

    def without_parameters(
        self,
        name: str,
        client: Callable[[], Awaitable[DsmClient]],
        handler: Callable[[DsmClient], Awaitable[str]],
    ) -> None:
        """Serve ``handler``, which needs only the client, as the tool ``name``. ``client`` is
        the runtime's ``ModuleRuntime.client``."""

        async def tool() -> str:
            return await handler(await client())

        tool.__name__ = f"tool_{name}"
        self.tool(name)(tool)
