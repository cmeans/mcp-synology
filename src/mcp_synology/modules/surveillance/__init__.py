"""Surveillance Station module: MODULE_INFO, register().

Phase 1 is 8 READ tools over Surveillance Station's legacy API: cameras, recordings, live
images, saved snapshots, the log and Home Mode (docs/specs/surveillance-module-spec.md).
list_camera_alerts is held until an alert is captured.
"""

# No `from __future__ import annotations` here: get_camera_image's folder description names
# this config's allowed local folders, known only inside register(), and the SDK reads the
# Annotated[..., Field(description=...)] metadata when each handler is defined.

from collections.abc import Callable
from typing import TYPE_CHECKING, Annotated, Any

from mcp.types import ToolAnnotations
from pydantic import BeforeValidator, Field, field_validator

from mcp_synology.core.local_paths import (
    allowed_local_roots,
    check_local_path_entries,
    roots_for_description,
)
from mcp_synology.modules import (
    ApiRequirement,
    ModuleInfo,
    ModuleSettings,
    PermissionTier,
    ToolInfo,
    default_annotations,
)

if TYPE_CHECKING:
    from mcp_synology.modules import RegisterContext


class SurveillanceSettings(ModuleSettings):
    """Surveillance Station module settings."""

    # Local folders get_camera_image may write to, added to the top-level
    # allowed_local_paths, as PhotosSettings' field (#257). Unset with no top-level list:
    # Downloads.
    allowed_local_paths: list[str] | None = Field(default=None, min_length=1)

    @field_validator("allowed_local_paths")
    @classmethod
    def _absolute_local_paths(cls, value: list[str] | None) -> list[str] | None:
        return check_local_path_entries("allowed_local_paths", value)


# It only reads the NAS, but it writes a file on this machine (as download_file).
_ANNO_LOCAL_WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=True)

MODULE_INFO = ModuleInfo(
    name="surveillance",
    description="Surveillance Station: cameras, recordings, snapshots, alerts, logs, Home Mode",
    required_apis=[
        ApiRequirement(api_name="SYNO.SurveillanceStation.Info", min_version=8),
        ApiRequirement(api_name="SYNO.SurveillanceStation.Camera", min_version=9),
        ApiRequirement(api_name="SYNO.SurveillanceStation.Recording", min_version=5),
        ApiRequirement(
            api_name="SYNO.SurveillanceStation.Camera.Status", min_version=1, optional=True
        ),
        ApiRequirement(
            api_name="SYNO.SurveillanceStation.Camera.Event", min_version=1, optional=True
        ),
        ApiRequirement(api_name="SYNO.SurveillanceStation.PTZ", min_version=6, optional=True),
        ApiRequirement(api_name="SYNO.SurveillanceStation.License", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.SurveillanceStation.SnapShot", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.SurveillanceStation.Alert", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.SurveillanceStation.Log", min_version=3, optional=True),
        ApiRequirement(api_name="SYNO.SurveillanceStation.HomeMode", min_version=1, optional=True),
    ],
    tools=[
        ToolInfo(
            name="get_surveillance_info",
            description=(
                "Get Surveillance Station's version, how many cameras are added and how many "
                "the NAS and its licenses allow, and what this account may do in Surveillance "
                "Station (its privilege level). Start here when cameras seem to be missing: an "
                "account with no Surveillance Station privilege sees none."
            ),
            permission_tier=PermissionTier.READ,
        ),
        ToolInfo(
            name="list_cameras",
            description=(
                "List the cameras in Surveillance Station: id, name, status (normal, "
                "disconnected, disabled, …), brand and model, IP address and port, video codec, "
                "and recording settings (pre- and post-record time, retention). Use the id with "
                "get_camera, list_recordings and get_camera_image."
            ),
            permission_tier=PermissionTier.READ,
        ),
        ToolInfo(
            name="get_camera",
            description=(
                "Get everything about one camera: what list_cameras shows plus its live "
                "connection state, stream settings (resolution, frame rate, bitrate), recording "
                "file length, motion detection settings (who detects it, sensitivity, "
                "threshold), recording schedule, and PTZ presets if it can pan and tilt. Never "
                "shows the camera's password or stream address."
            ),
            permission_tier=PermissionTier.READ,
        ),
        ToolInfo(
            name="list_recordings",
            description=(
                "List Surveillance Station recordings, newest first: camera, start and end time "
                "(UTC), length, size, resolution, and whether it's still recording. Filter by "
                "camera and by a time range (ISO 8601, e.g. 2026-12-01T22:00; no zone means "
                "UTC). Long lists are paged."
            ),
            permission_tier=PermissionTier.READ,
        ),
        ToolInfo(
            name="get_camera_image",
            description=(
                "Save what one camera sees right now as a JPEG in a folder on this machine. "
                "Surveillance Station doesn't keep the image (this isn't a saved snapshot). "
                "Only writes inside the allowed local folders, and never replaces an existing "
                "file unless overwrite=true."
            ),
            permission_tier=PermissionTier.READ,
            annotations=_ANNO_LOCAL_WRITE,
        ),
        ToolInfo(
            name="list_camera_snapshots",
            description=(
                "List snapshots saved in Surveillance Station: id, camera, time taken (UTC), "
                "size and resolution. Filter by camera and time range. To see what a camera "
                "sees now, use get_camera_image."
            ),
            permission_tier=PermissionTier.READ,
        ),
        ToolInfo(
            name="list_surveillance_logs",
            description=(
                "List Surveillance Station's log, newest first: time (the NAS's clock), level, "
                "and what happened (cameras connecting and disconnecting, recordings, settings "
                "changes, sign-ins). Filter by level, camera, text and time range (the NAS's "
                "clock, no zone). Needs a Surveillance Station privilege profile."
            ),
            permission_tier=PermissionTier.READ,
        ),
        ToolInfo(
            name="get_home_mode",
            description=(
                "Get Surveillance Station's Home Mode: whether it's on, its schedule and next "
                "switch, what it changes while on (recording schedule, notifications, "
                "streaming, action rules, which cameras), and the home location, geofence and "
                "Wi-Fi network used to switch it by location."
            ),
            permission_tier=PermissionTier.READ,
        ),
    ],
    settings_schema=SurveillanceSettings,
)


# A camera ID: a whole number, or its digits as text. Anything else is refused before the
# handler runs: pydantic would read true as camera 1 (pre-QA r1 on PR B), as Photos' PhotoId
# refuses for the same reason.
def _camera_id(value: object) -> object:
    if type(value) is int:
        return value
    if isinstance(value, str) and value.strip().isascii() and value.strip().isdigit():
        return int(value.strip())
    raise ValueError("an ID is a whole number, or its digits")


CameraId = Annotated[int, BeforeValidator(_camera_id)]

_CAMERA_ID = "The camera's ID, as list_cameras shows it."
_CAMERA_IDS = "Cameras to include, by ID from list_cameras. Omitted or empty: every camera."
_UTC_START = "Beginning of the time range (ISO 8601; no zone means UTC)."
_UTC_END = "End of the time range (ISO 8601; no zone means UTC)."


def register(ctx: "RegisterContext") -> None:
    """Register the Surveillance Station tools allowed for this connection."""
    from mcp_synology.modules.surveillance.cameras import (
        get_camera,
        get_camera_image,
        list_cameras,
    )
    from mcp_synology.modules.surveillance.info import get_home_mode, get_surveillance_info
    from mcp_synology.modules.surveillance.logs import list_surveillance_logs
    from mcp_synology.modules.surveillance.recordings import (
        list_camera_snapshots,
        list_recordings,
    )

    settings = ctx.settings_as(SurveillanceSettings)
    local_roots = allowed_local_roots(
        settings.allowed_local_paths,
        shared_paths=ctx.allowed_local_paths,
        module="surveillance",
    )
    server = ctx.server
    manager = ctx.manager
    annotations = {
        t.name: t.annotations or default_annotations(t.permission_tier) for t in MODULE_INFO.tools
    }

    def _desc(name: str) -> str:
        return next(t.description for t in MODULE_INFO.tools if t.name == name)

    def _tool(name: str) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        return server.tool(name=name, description=_desc(name), annotations=annotations[name])

    simple = {
        "get_surveillance_info": get_surveillance_info,
        "list_cameras": list_cameras,
        "get_home_mode": get_home_mode,
    }
    for name, handler in simple.items():
        if name in ctx.allowed_tools:
            _register_simple(_tool(name), manager, handler)

    if "get_camera" in ctx.allowed_tools:

        @_tool("get_camera")
        async def tool_get_camera(
            camera_id: Annotated[CameraId, Field(description=_CAMERA_ID)],
        ) -> str:
            client = await manager.get_client()
            return await get_camera(client, camera_id)

    if "list_recordings" in ctx.allowed_tools:

        @_tool("list_recordings")
        async def tool_list_recordings(
            camera_ids: Annotated[list[CameraId] | None, Field(description=_CAMERA_IDS)] = None,
            start: Annotated[str | None, Field(description=_UTC_START)] = None,
            end: Annotated[str | None, Field(description=_UTC_END)] = None,
            limit: Annotated[int, Field(description="Most recordings to return (1–500).")] = 50,
            offset: Annotated[int, Field(description="Recordings to skip, for the next page.")] = 0,
        ) -> str:
            client = await manager.get_client()
            return await list_recordings(client, camera_ids, start, end, limit, offset)

    if "get_camera_image" in ctx.allowed_tools:

        @_tool("get_camera_image")
        async def tool_get_camera_image(
            camera_id: Annotated[CameraId, Field(description=_CAMERA_ID)],
            dest_folder: Annotated[
                str | None,
                Field(
                    description=(
                        f"An existing local folder: {roots_for_description(local_roots)}, or "
                        "one below it; default the allowed folder, when there's only one."
                    )
                ),
            ] = None,
            quality: Annotated[
                str, Field(description="`high`, `balanced` (default) or `low`.")
            ] = "balanced",
            overwrite: Annotated[
                bool, Field(description="Replace a local file with the same name.")
            ] = False,
        ) -> str:
            client = await manager.get_client()
            return await get_camera_image(
                client,
                camera_id,
                dest_folder=dest_folder,
                quality=quality,
                overwrite=overwrite,
                allowed_roots=local_roots,
            )

    if "list_camera_snapshots" in ctx.allowed_tools:

        @_tool("list_camera_snapshots")
        async def tool_list_camera_snapshots(
            camera_id: Annotated[
                CameraId | None,
                Field(description="One camera, by ID from list_cameras. Omitted: every camera."),
            ] = None,
            start: Annotated[str | None, Field(description=_UTC_START)] = None,
            end: Annotated[str | None, Field(description=_UTC_END)] = None,
            limit: Annotated[int, Field(description="Most snapshots to return (1–500).")] = 50,
            offset: Annotated[int, Field(description="Snapshots to skip, for the next page.")] = 0,
        ) -> str:
            client = await manager.get_client()
            return await list_camera_snapshots(client, camera_id, start, end, limit, offset)

    if "list_surveillance_logs" in ctx.allowed_tools:

        @_tool("list_surveillance_logs")
        async def tool_list_surveillance_logs(
            level: Annotated[
                str | None,
                Field(description="`info`, `warning` or `error`. Omitted: every level."),
            ] = None,
            camera_ids: Annotated[list[CameraId] | None, Field(description=_CAMERA_IDS)] = None,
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
                Field(description="End of the time range, in the NAS's clock, no zone."),
            ] = None,
            limit: Annotated[int, Field(description="Most entries to return (1–500).")] = 50,
            offset: Annotated[
                int,
                Field(
                    description=(
                        "Where to continue: the value the previous reply's `Next page` gave."
                    )
                ),
            ] = 0,
        ) -> str:
            client = await manager.get_client()
            return await list_surveillance_logs(
                client, level, camera_ids, keyword, start, end, limit, offset
            )


def _register_simple(decorator: Any, manager: Any, handler: Any) -> None:
    """A tool with no parameters (its own function, so each closure keeps its handler)."""

    async def tool() -> str:
        client = await manager.get_client()
        result: str = await handler(client)
        return result

    tool.__name__ = f"tool_{handler.__name__}"
    decorator(tool)
