"""Tools for Download Station's settings and weekly schedule."""

from typing import TYPE_CHECKING, Annotated

from pydantic import Field

from mcp_synology.modules.downloadstation.config import (
    get_download_config,
    get_schedule,
    set_download_config,
    set_schedule,
)

if TYPE_CHECKING:
    from mcp_synology.modules.downloadstation import DownloadStationSettings
    from mcp_synology.modules.registrar import ToolRegistrar
    from mcp_synology.modules.runtime import ModuleRuntime


def register(rt: "ModuleRuntime[DownloadStationSettings]", registrar: "ToolRegistrar") -> None:
    @registrar.tool("get_download_config")
    async def tool_get_download_config() -> str:
        client = await rt.client()
        return await get_download_config(client)

    @registrar.tool("get_schedule")
    async def tool_get_schedule() -> str:
        client = await rt.client()
        return await get_schedule(client)

    @registrar.tool("set_download_config")
    async def tool_set_download_config(
        bt_max_download: Annotated[
            int | None,
            Field(
                description=(
                    "NAS-wide BitTorrent download limit in KB/s; `0` means unlimited. "
                    "Manager/admin accounts only."
                )
            ),
        ] = None,
        bt_max_upload: Annotated[
            int | None,
            Field(
                description=(
                    "NAS-wide BitTorrent upload limit in KB/s; `0` means unlimited. "
                    "Manager/admin accounts only."
                )
            ),
        ] = None,
        emule_max_download: Annotated[
            int | None,
            Field(
                description=(
                    "NAS-wide eMule download limit in KB/s; `0` means unlimited. "
                    "Manager/admin accounts only."
                )
            ),
        ] = None,
        emule_max_upload: Annotated[
            int | None,
            Field(
                description=(
                    "NAS-wide eMule upload limit in KB/s; `0` means unlimited. "
                    "Manager/admin accounts only."
                )
            ),
        ] = None,
        default_destination: Annotated[
            str | None,
            Field(
                description=(
                    "Folder new tasks go to when create_download gets no destination, "
                    "share-relative (`video/Torrents`). A non-manager sets only their own."
                )
            ),
        ] = None,
    ) -> str:
        client = await rt.client()
        return await set_download_config(
            client,
            bt_max_download=bt_max_download,
            bt_max_upload=bt_max_upload,
            emule_max_download=emule_max_download,
            emule_max_upload=emule_max_upload,
            default_destination=default_destination,
        )

    @registrar.tool("set_schedule")
    async def tool_set_schedule(
        enabled: Annotated[
            bool | None,
            Field(description="Turn the schedule on or off, for the whole NAS."),
        ] = None,
        emule_enabled: Annotated[
            bool | None,
            Field(description="Turn the eMule schedule on or off, for the whole NAS."),
        ] = None,
        schedule_plan: Annotated[
            str | None,
            Field(
                description=(
                    "168 characters, one per hour from Sunday 00:00 to Saturday 23:00 in "
                    "NAS local time: `0` no download, `1` full speed, `2` limited speed."
                )
            ),
        ] = None,
        download_rate: Annotated[
            int | None,
            Field(
                description=("Download speed in KB/s for hours marked `2`; `0` means unlimited.")
            ),
        ] = None,
        upload_rate: Annotated[
            int | None,
            Field(description="Upload speed in KB/s for hours marked `2`; `0` means unlimited."),
        ] = None,
    ) -> str:
        client = await rt.client()
        return await set_schedule(
            client,
            enabled=enabled,
            emule_enabled=emule_enabled,
            schedule_plan=schedule_plan,
            download_rate=download_rate,
            upload_rate=upload_rate,
        )
