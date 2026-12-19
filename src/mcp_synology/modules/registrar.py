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


def _with_note(description: str, note: str | None) -> str:
    return f"{description}\n\n{note}" if note else description


class ToolRegistrar:
    """Registers one module's tools on ``ctx.server``, in ``MODULE_INFO``'s order, once
    ``register()`` calls ``serve()``: the order clients list them in, whichever of the module's
    files each is written in.

    ``descriptions`` replaces ``MODULE_INFO``'s text for a tool whose description depends on
    the settings: a name there that ``MODULE_INFO`` doesn't list is an error. So is a tool
    ``MODULE_INFO`` lists twice."""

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
        self._added: dict[str, Callable[..., Any]] = {}
        self._served = False
        if len(self._tools) < len(info.tools):
            names = [tool.name for tool in info.tools]
            twice = sorted({name for name in names if names.count(name) > 1})
            msg = f"in MODULE_INFO more than once: {', '.join(twice)}"
            raise ValueError(msg)
        if unknown := self._descriptions.keys() - self._tools.keys():
            msg = f"a description for a tool not in MODULE_INFO: {', '.join(sorted(unknown))}"
            raise ValueError(msg)

    def tool(self, name: str) -> Callable[[_Tool], _Tool]:
        """Decorator: the function is the tool ``name``. A name ``MODULE_INFO`` doesn't list,
        or one added before, is an error, allowed by the tier or not."""
        if name not in self._tools or name in self._added:
            msg = f"{name} is not in MODULE_INFO, or is registered twice"
            raise ValueError(msg)

        def add(function: _Tool) -> _Tool:
            self._added[name] = function
            return function

        return add

    def serve(self) -> None:
        """Serve the tools added, leaving out those the tier doesn't allow. A tool of
        ``MODULE_INFO`` that none of them is, is an error; so is a second call."""
        if self._served:
            msg = "serve() was already called"
            raise ValueError(msg)
        if missing := self._tools.keys() - self._added.keys():
            msg = f"in MODULE_INFO but not registered: {', '.join(sorted(missing))}"
            raise ValueError(msg)
        for name, info in self._tools.items():
            if name in self._ctx.allowed_tools:
                self._ctx.server.tool(
                    name=name,
                    title=info.title,
                    description=_with_note(
                        self._descriptions.get(name, info.description),
                        self._ctx.description_notes.get(name),
                    ),
                    annotations=info.annotations or default_annotations(info.permission_tier),
                )(self._added[name])
        self._served = True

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
