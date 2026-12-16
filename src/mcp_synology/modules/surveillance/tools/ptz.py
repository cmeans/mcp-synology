"""The tool that points a pan/tilt camera."""

from typing import TYPE_CHECKING, Annotated, Literal

from pydantic import Field

from mcp_synology.modules.params import WholeCount, WholeId
from mcp_synology.modules.surveillance.ptz import MAX_STEPS, move_camera
from mcp_synology.modules.surveillance.tools.params import CAMERA_ID, CameraId

if TYPE_CHECKING:
    from mcp_synology.modules.registrar import ToolRegistrar
    from mcp_synology.modules.runtime import ModuleRuntime
    from mcp_synology.modules.surveillance import SurveillanceSettings


def register(rt: "ModuleRuntime[SurveillanceSettings]", registrar: "ToolRegistrar") -> None:
    @registrar.tool("move_camera")
    async def tool_move_camera(
        camera_id: Annotated[CameraId, Field(description=CAMERA_ID)],
        action: Annotated[
            Literal["step", "home", "preset"],
            Field(description="step, home or preset."),
        ],
        direction: Annotated[
            Literal["left", "right", "up", "down"] | None,
            Field(description="For step: left, right, up or down."),
        ] = None,
        steps: Annotated[
            WholeCount | None,
            Field(description=f"For step: how many steps (1–{MAX_STEPS}); omitted means 1."),
        ] = None,
        preset_id: Annotated[
            WholeId | None,
            Field(description="For preset: a preset's ID, as get_camera shows it."),
        ] = None,
    ) -> str:
        client = await rt.client()
        return await move_camera(client, camera_id, action, direction, steps, preset_id)
