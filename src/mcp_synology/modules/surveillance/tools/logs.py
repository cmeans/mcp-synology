"""The log tool."""

from typing import TYPE_CHECKING, Annotated

from pydantic import Field

from mcp_synology.modules.surveillance.logs import list_surveillance_logs
from mcp_synology.modules.surveillance.tools.params import CAMERA_IDS, CameraId

if TYPE_CHECKING:
    from mcp_synology.modules.registrar import ToolRegistrar
    from mcp_synology.modules.runtime import ModuleRuntime
    from mcp_synology.modules.surveillance import SurveillanceSettings


def register(rt: "ModuleRuntime[SurveillanceSettings]", registrar: "ToolRegistrar") -> None:
    @registrar.tool("list_surveillance_logs")
    async def tool_list_surveillance_logs(
        level: Annotated[
            str | None,
            Field(description="`info`, `warning` or `error`. Omitted: every level."),
        ] = None,
        camera_ids: Annotated[list[CameraId] | None, Field(description=CAMERA_IDS)] = None,
        keyword: Annotated[
            str | None, Field(description="Only entries whose text contains this.")
        ] = None,
        start: Annotated[
            str | None,
            Field(
                description=(
                    "Beginning of the time range, in the NAS's clock (`2026/12/01 "
                    "22:00:00` or `2026-12-01T22:00`, no zone)."
                )
            ),
        ] = None,
        end: Annotated[
            str | None,
            Field(
                description=(
                    "End of the time range, in the NAS's clock, no zone. A date alone "
                    "means that day's last second."
                )
            ),
        ] = None,
        limit: Annotated[int, Field(description="Most entries to return (1–500).")] = 50,
        offset: Annotated[
            int,
            Field(
                description=("Where to continue: the value the previous reply's `Next page` gave.")
            ),
        ] = 0,
    ) -> str:
        client = await rt.client()
        return await list_surveillance_logs(
            client, level, camera_ids, keyword, start, end, limit, offset
        )
