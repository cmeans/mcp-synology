"""The transfer statistics tool."""

from typing import TYPE_CHECKING

from mcp_synology.modules.downloadstation.stats import get_download_stats

if TYPE_CHECKING:
    from mcp_synology.modules.downloadstation import DownloadStationSettings
    from mcp_synology.modules.registrar import ToolRegistrar
    from mcp_synology.modules.runtime import ModuleRuntime


def register(rt: "ModuleRuntime[DownloadStationSettings]", registrar: "ToolRegistrar") -> None:
    @registrar.tool("get_download_stats")
    async def tool_get_download_stats() -> str:
        client = await rt.client()
        return await get_download_stats(client)
