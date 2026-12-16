"""Storage's tools: all read the NAS, each once per call."""

from typing import TYPE_CHECKING, Annotated

from pydantic import Field

from mcp_synology.modules.storage.caches import list_ssd_caches
from mcp_synology.modules.storage.disks import get_disk, list_disks
from mcp_synology.modules.storage.external import list_external_storage
from mcp_synology.modules.storage.overview import get_storage_overview
from mcp_synology.modules.storage.pools import list_storage_pools
from mcp_synology.modules.storage.schedules import get_storage_schedules
from mcp_synology.modules.storage.settings import get_storage_settings
from mcp_synology.modules.storage.snapshots import list_snapshots
from mcp_synology.modules.storage.volumes import get_volume, list_volumes

if TYPE_CHECKING:
    from mcp_synology.modules.registrar import ToolRegistrar
    from mcp_synology.modules.runtime import ModuleRuntime


def register(rt: "ModuleRuntime[None]", registrar: "ToolRegistrar") -> None:
    # Tools without parameters: each reads the NAS once per call.
    simple = {
        "get_storage_overview": get_storage_overview,
        "list_storage_pools": list_storage_pools,
        "list_volumes": list_volumes,
        "list_disks": list_disks,
        "list_ssd_caches": list_ssd_caches,
        "get_storage_schedules": get_storage_schedules,
        "get_storage_settings": get_storage_settings,
        "list_external_storage": list_external_storage,
    }
    for name, handler in simple.items():
        registrar.without_parameters(name, rt.client, handler)

    @registrar.tool("get_volume")
    async def tool_get_volume(
        volume: Annotated[
            str,
            Field(
                description=(
                    "The volume's path (`/volume1`) or ID (`volume_1`), as list_volumes shows it."
                )
            ),
        ],
    ) -> str:
        client = await rt.client()
        return await get_volume(client, volume)

    @registrar.tool("get_disk")
    async def tool_get_disk(
        disk: Annotated[
            str,
            Field(
                description=(
                    "The disk's ID (`sda`), device (`/dev/sda`) or bay name (`Drive 1`), "
                    "as list_disks shows it."
                )
            ),
        ],
        history_limit: Annotated[
            int, Field(description="How many recent test-history entries to show (1–100).")
        ] = 10,
    ) -> str:
        client = await rt.client()
        return await get_disk(client, disk, history_limit)

    @registrar.tool("list_snapshots")
    async def tool_list_snapshots(
        share: Annotated[
            str | None,
            Field(
                description=(
                    "The shared folder's name (`media`, not a path). Leave empty for a "
                    "count per shared folder."
                )
            ),
        ] = None,
        offset: Annotated[
            int,
            Field(
                description=(
                    "Skip this many: snapshots (newest first), or shared folders without `share`."
                )
            ),
        ] = 0,
        limit: Annotated[
            int,
            Field(
                description=(
                    "Show at most this many (1–500): snapshots, or shared folders without `share`."
                )
            ),
        ] = 50,
    ) -> str:
        client = await rt.client()
        return await list_snapshots(client, share, offset, limit)
