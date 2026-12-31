"""The tools of ``containers/networks.py``."""

from typing import TYPE_CHECKING

from mcp_synology.modules.containers.networks import list_container_networks

if TYPE_CHECKING:
    from mcp_synology.modules.registrar import ToolRegistrar
    from mcp_synology.modules.runtime import ModuleRuntime


def register(rt: "ModuleRuntime[None]", registrar: "ToolRegistrar") -> None:
    @registrar.tool("list_container_networks")
    async def tool_list_container_networks() -> str:
        return await list_container_networks(await rt.client())
