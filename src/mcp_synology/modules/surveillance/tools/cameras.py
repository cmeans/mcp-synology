"""Tools for cameras and their live images."""

# No `from __future__ import annotations` here: a description names this config's allowed local
# folders, known only inside register(), so each Annotated[..., Field(description=...)] has to be
# built when its function is defined; the SDK reads it later, in registrar.serve().

from typing import TYPE_CHECKING, Annotated

from pydantic import Field

from mcp_synology.modules.params import local_dest_folder
from mcp_synology.modules.surveillance.cameras import get_camera, get_camera_image, list_cameras
from mcp_synology.modules.surveillance.tools.params import CAMERA_ID, CameraId

if TYPE_CHECKING:
    from mcp_synology.modules.registrar import ToolRegistrar
    from mcp_synology.modules.runtime import ModuleRuntime
    from mcp_synology.modules.surveillance import SurveillanceSettings


def register(rt: "ModuleRuntime[SurveillanceSettings]", registrar: "ToolRegistrar") -> None:
    registrar.without_parameters("list_cameras", rt.client, list_cameras)

    @registrar.tool("get_camera")
    async def tool_get_camera(
        camera_id: Annotated[CameraId, Field(description=CAMERA_ID)],
    ) -> str:
        client = await rt.client()
        return await get_camera(client, camera_id)

    @registrar.tool("get_camera_image")
    async def tool_get_camera_image(
        camera_id: Annotated[CameraId, Field(description=CAMERA_ID)],
        dest_folder: Annotated[
            str | None,
            Field(description=local_dest_folder(rt.local_roots)),
        ] = None,
        quality: Annotated[
            str, Field(description="`high`, `balanced` (default) or `low`.")
        ] = "balanced",
        overwrite: Annotated[
            bool, Field(description="Replace a local file with the same name.")
        ] = False,
    ) -> str:
        client = await rt.client()
        return await get_camera_image(
            client,
            camera_id,
            dest_folder=dest_folder,
            quality=quality,
            overwrite=overwrite,
            allowed_roots=rt.local_roots,
        )
