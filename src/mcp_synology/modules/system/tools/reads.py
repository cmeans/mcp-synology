"""System's tools: both read the NAS."""

from typing import TYPE_CHECKING

from mcp_synology.modules.system.info import get_system_info
from mcp_synology.modules.system.utilization import get_resource_usage

if TYPE_CHECKING:
    from mcp_synology.modules.registrar import ToolRegistrar
    from mcp_synology.modules.runtime import ModuleRuntime


def register(rt: "ModuleRuntime[None]", registrar: "ToolRegistrar") -> None:
    @registrar.tool("get_system_info")
    async def tool_get_system_info() -> str:
        client = await rt.client()
        return await get_system_info(client)

    @registrar.tool("get_resource_usage")
    async def tool_get_resource_usage() -> str:
        client = await rt.client()
        return await get_resource_usage(client)
