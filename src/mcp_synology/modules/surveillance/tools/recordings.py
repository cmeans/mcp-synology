"""Tools that list recordings and saved snapshots."""

from typing import TYPE_CHECKING, Annotated

from pydantic import Field

from mcp_synology.modules.surveillance.recordings import list_camera_snapshots, list_recordings
from mcp_synology.modules.surveillance.tools.params import CAMERA_IDS, UTC_END, UTC_START, CameraId

if TYPE_CHECKING:
    from mcp_synology.modules.registrar import ToolRegistrar
    from mcp_synology.modules.runtime import ModuleRuntime
    from mcp_synology.modules.surveillance import SurveillanceSettings


def register(rt: "ModuleRuntime[SurveillanceSettings]", registrar: "ToolRegistrar") -> None:
    @registrar.tool("list_recordings")
    async def tool_list_recordings(
        camera_ids: Annotated[list[CameraId] | None, Field(description=CAMERA_IDS)] = None,
        start: Annotated[str | None, Field(description=UTC_START)] = None,
        end: Annotated[str | None, Field(description=UTC_END)] = None,
        limit: Annotated[int, Field(description="Most recordings to return (1–500).")] = 50,
        offset: Annotated[int, Field(description="Recordings to skip, for the next page.")] = 0,
    ) -> str:
        client = await rt.client()
        return await list_recordings(client, camera_ids, start, end, limit, offset)

    @registrar.tool("list_camera_snapshots")
    async def tool_list_camera_snapshots(
        camera_id: Annotated[
            CameraId | None,
            Field(description="One camera, by ID from list_cameras. Omitted: every camera."),
        ] = None,
        start: Annotated[str | None, Field(description=UTC_START)] = None,
        end: Annotated[str | None, Field(description=UTC_END)] = None,
        limit: Annotated[int, Field(description="Most snapshots to return (1–500).")] = 50,
        offset: Annotated[int, Field(description="Snapshots to skip, for the next page.")] = 0,
    ) -> str:
        client = await rt.client()
        return await list_camera_snapshots(client, camera_id, start, end, limit, offset)
