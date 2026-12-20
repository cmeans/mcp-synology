"""The tool that saves recorded video."""

# No `from __future__ import annotations` here: a description names this config's allowed local
# folders, known only inside register(), so each Annotated[..., Field(description=...)] has to be
# built when its function is defined; the SDK reads it later, in registrar.serve().

from typing import TYPE_CHECKING, Annotated

from pydantic import Field

from mcp_synology.modules.params import (
    DATE_IS_UTC,
    NO_ZONE_MEANS_UTC,
    WholeId,
    local_dest_folder,
)
from mcp_synology.modules.surveillance.export import download_recording
from mcp_synology.modules.surveillance.tools.params import CameraId

if TYPE_CHECKING:
    from mcp_synology.modules.registrar import ToolRegistrar
    from mcp_synology.modules.runtime import ModuleRuntime
    from mcp_synology.modules.surveillance import SurveillanceSettings


def register(rt: "ModuleRuntime[SurveillanceSettings]", registrar: "ToolRegistrar") -> None:
    @registrar.tool("download_recording")
    async def tool_download_recording(
        recording_id: Annotated[
            WholeId | None,
            Field(
                description=(
                    "A recording's ID, as list_recordings shows it. Give this or "
                    "camera_id, not both."
                )
            ),
        ] = None,
        camera_id: Annotated[
            CameraId | None,
            Field(description=("A camera's ID, as list_cameras shows it, with start and end.")),
        ] = None,
        start: Annotated[
            str | None,
            Field(
                description=(
                    "Beginning of the stretch, ISO 8601; a date alone means that day's start, "
                    f"UTC ({DATE_IS_UTC}). Required with camera_id; with recording_id, "
                    f"default the recording's start. {NO_ZONE_MEANS_UTC}"
                )
            ),
        ] = None,
        end: Annotated[
            str | None,
            Field(
                description=(
                    "End of the stretch, ISO 8601; a date alone means that day's last second, "
                    f"UTC ({DATE_IS_UTC}). Required with camera_id; with recording_id, "
                    f"default the recording's end. {NO_ZONE_MEANS_UTC}"
                )
            ),
        ] = None,
        dest_folder: Annotated[
            str | None,
            Field(description=local_dest_folder(rt.local_roots)),
        ] = None,
        overwrite: Annotated[
            bool, Field(description="Replace a local file with the same name.")
        ] = False,
    ) -> str:
        client = await rt.client()
        return await download_recording(
            client,
            recording_id=recording_id,
            camera_id=camera_id,
            start=start,
            end=end,
            dest_folder=dest_folder,
            overwrite=overwrite,
            allowed_roots=rt.local_roots,
            max_seconds=rt.settings.max_recording_seconds,
        )
