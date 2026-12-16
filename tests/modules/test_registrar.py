"""modules/registrar.py: every module registers its tools through `ToolRegistrar` (#910)."""

from __future__ import annotations

import ast
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

import mcp_synology
from mcp_synology.modules import ModuleInfo, PermissionTier, RegisterContext, ToolInfo
from mcp_synology.modules.registrar import ToolRegistrar

MODULES = Path(mcp_synology.__file__).parent / "modules"

INFO = ModuleInfo(
    name="things",
    description="Things.",
    tools=[
        ToolInfo("list_things", "List things."),
        ToolInfo("make_thing", "Make one.", PermissionTier.WRITE, title="Make a thing"),
        ToolInfo(
            "drop_thing",
            "Drop one.",
            PermissionTier.WRITE,
            annotations=ToolAnnotations(destructive_hint=True),
        ),
    ],
)


def _ctx(*allowed: str) -> RegisterContext:
    manager = MagicMock()
    manager.get_client = AsyncMock(return_value="the client")
    return RegisterContext(MCPServer("test"), manager, set(allowed), "nas")


async def _noop() -> str:
    return "ok"


async def test_a_tool_is_served_as_module_info_describes_it() -> None:
    ctx = _ctx("list_things", "make_thing", "drop_thing")
    registrar = ToolRegistrar(ctx, INFO)
    for name in ("drop_thing", "list_things", "make_thing"):  # served in MODULE_INFO's order
        registrar.tool(name)(_noop)
    registrar.serve()
    served = {tool.name: tool for tool in await ctx.server.list_tools()}
    assert list(served) == ["list_things", "make_thing", "drop_thing"]
    assert served["list_things"].description == "List things."
    assert served["list_things"].title is None
    assert served["make_thing"].title == "Make a thing"
    hints = {
        name: (tool.annotations.read_only_hint, tool.annotations.destructive_hint)
        for name, tool in served.items()
        if tool.annotations
    }
    assert hints == {
        "list_things": (True, False),  # the tier's defaults
        "make_thing": (False, False),
        "drop_thing": (None, True),  # its own
    }


async def test_a_tool_the_tier_doesnt_allow_isnt_served() -> None:
    ctx = _ctx("list_things")
    registrar = ToolRegistrar(ctx, INFO)
    assert registrar.tool("make_thing")(_noop) is _noop
    registrar.without_parameters("drop_thing", AsyncMock(), AsyncMock())
    registrar.tool("list_things")(_noop)
    registrar.serve()
    assert [tool.name for tool in await ctx.server.list_tools()] == ["list_things"]


@pytest.mark.parametrize("allowed", [(), ("lost_thing",)])
def test_a_name_module_info_doesnt_list_is_an_error(allowed: tuple[str, ...]) -> None:
    with pytest.raises(ValueError, match="lost_thing is not in MODULE_INFO"):
        ToolRegistrar(_ctx(*allowed), INFO).tool("lost_thing")


def test_a_tool_registered_twice_is_an_error() -> None:
    registrar = ToolRegistrar(_ctx(), INFO)
    registrar.tool("make_thing")(_noop)
    with pytest.raises(ValueError, match="make_thing .*is registered twice"):
        registrar.tool("make_thing")


def test_a_tool_left_out_is_an_error() -> None:
    """Whatever the tier allows, so a module that forgets one fails at once."""
    registrar = ToolRegistrar(_ctx("list_things"), INFO)
    registrar.tool("list_things")(_noop)
    with pytest.raises(ValueError, match="not registered: drop_thing, make_thing$"):
        registrar.serve()


async def test_a_description_can_depend_on_the_settings() -> None:
    ctx = _ctx("list_things", "make_thing")
    registrar = ToolRegistrar(ctx, INFO, descriptions={"list_things": "List up to 5 things."})
    registrar.tool("list_things")(_noop)
    registrar.tool("make_thing")(_noop)
    registrar.tool("drop_thing")(_noop)
    registrar.serve()
    served = {tool.name: tool.description for tool in await ctx.server.list_tools()}
    assert served == {"list_things": "List up to 5 things.", "make_thing": "Make one."}


def test_a_description_for_an_unknown_tool_is_an_error() -> None:
    with pytest.raises(ValueError, match="a tool not in MODULE_INFO: list_thing$"):
        ToolRegistrar(_ctx(), INFO, descriptions={"list_thing": "x", "make_thing": "y"})


def test_a_tool_listed_twice_in_module_info_is_an_error() -> None:
    """The second entry would replace the first, its tier included."""
    info = ModuleInfo("things", "Things.", tools=[*INFO.tools, ToolInfo("make_thing", "Again.")])
    with pytest.raises(ValueError, match="in MODULE_INFO more than once: make_thing$"):
        ToolRegistrar(_ctx(), info)


def test_serving_twice_is_an_error() -> None:
    registrar = ToolRegistrar(_ctx("list_things"), INFO)
    for name in ("list_things", "make_thing", "drop_thing"):
        registrar.tool(name)(_noop)
    registrar.serve()
    with pytest.raises(ValueError, match="already called"):
        registrar.serve()


async def test_without_parameters_passes_the_client() -> None:
    ctx = _ctx("list_things", "make_thing")
    registrar = ToolRegistrar(ctx, INFO)
    first, second = AsyncMock(return_value="first"), AsyncMock(return_value="second")
    client = AsyncMock(return_value="the client")
    registrar.without_parameters("list_things", client, first)
    registrar.without_parameters("make_thing", client, second)
    registrar.tool("drop_thing")(_noop)
    registrar.serve()
    assert "first" in str(await ctx.server.call_tool("list_things", {}))
    first.assert_awaited_once_with("the client")
    second.assert_not_awaited()
    tools = await ctx.server.list_tools()
    assert [tool.input_schema.get("properties") for tool in tools] == [{}, {}]


def test_every_module_registers_through_the_registrar() -> None:
    """The guard: under `modules/`, only `registrar.py` uses a `.server`, a
    ``.tool(...)`` of anything but a `registrar`, or `default_annotations`; `allowed_tools` is
    read elsewhere only where File Station asks whether `file_task` is served (its discovery
    note)."""
    found = []
    for path in sorted(MODULES.rglob("*.py")):
        name = str(path.relative_to(MODULES))
        if name in ("registrar.py", "__init__.py"):
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Attribute):
                owner = ast.unparse(node.value)
                if node.attr in ("allowed_tools", "add_tool", "server", "default_annotations") or (
                    node.attr == "tool" and owner != "registrar"
                ):
                    found.append(f"{name} {owner}.{node.attr}")
            if isinstance(node, ast.Name) and node.id == "default_annotations":
                found.append(f"{name} {node.id}")
    assert found == ["filestation/runtime.py ctx.allowed_tools"]


def test_a_module_gets_its_client_only_from_its_runtime() -> None:
    """The guard: under `modules/`, only `runtime.py` uses a `.manager` or `.get_client`, apart
    from File Station's runtime, which has its caches cleared on a re-login. A tool that went
    around its runtime would skip what `client()` adds, as File Station's search for running
    tasks."""
    found = [
        f"{path.relative_to(MODULES)} {ast.unparse(node)}"
        for path in sorted(MODULES.rglob("*.py"))
        if path != MODULES / "runtime.py"
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.Attribute) and node.attr in ("manager", "get_client")
    ]
    assert found == ["filestation/runtime.py ctx.manager"] * 2
