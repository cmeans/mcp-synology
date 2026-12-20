"""Surveillance Station module: MODULE_INFO, register().

9 READ tools over Surveillance Station's legacy API: cameras, recordings and their video,
live images, saved snapshots, the log and Home Mode; 1 WRITE tool, move_camera, which points a
pan/tilt camera (docs/specs/surveillance-module-spec.md).
list_camera_alerts is held until an alert is captured.
"""

from typing import TYPE_CHECKING

from mcp.types import ToolAnnotations
from pydantic import Field, field_validator

from mcp_synology.core.local_paths import (
    check_local_path_entries,
)
from mcp_synology.modules import (
    ApiRequirement,
    LocalFiles,
    ModuleInfo,
    ModuleSettings,
    PermissionTier,
    ToolInfo,
    only,
)
from mcp_synology.modules.registrar import ToolRegistrar
from mcp_synology.modules.runtime import local_files_runtime
from mcp_synology.modules.surveillance import instructions
from mcp_synology.modules.surveillance.export import DEFAULT_MAX_SECONDS, MAX_SECONDS_LIMIT

if TYPE_CHECKING:
    from mcp_synology.modules import RegisterContext


class SurveillanceSettings(ModuleSettings):
    """Surveillance Station module settings."""

    # Local folders get_camera_image and download_recording may write to, added to the top-level
    # allowed_local_paths, as PhotosSettings' field (#257). Unset with no top-level list:
    # Downloads.
    allowed_local_paths: list[str] | None = Field(default=None, min_length=1)

    # The longest stretch download_recording saves in one call, in seconds (spec, D3): a
    # slower link to the NAS wants a lower one.
    max_recording_seconds: int = Field(default=DEFAULT_MAX_SECONDS, ge=1, le=MAX_SECONDS_LIMIT)

    @field_validator("allowed_local_paths")
    @classmethod
    def _absolute_local_paths(cls, value: list[str] | None) -> list[str] | None:
        return check_local_path_entries("allowed_local_paths", value)


# It only reads the NAS, but it writes a file on this machine (as download_file).
_ANNO_LOCAL_WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=True)

# What the camera pointed at before the move is lost (spec): Home or a preset points it
# somewhere known, not back, and each step moves it again.
_ANNO_MOVE = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=False)

MODULE_INFO = ModuleInfo(
    name="surveillance",
    description="Surveillance Station: cameras, recordings, snapshots, logs, Home Mode",
    package="Surveillance Station",
    instructions=instructions.section,
    local_files=LocalFiles(("get_camera_image", "download_recording"), only("save")),
    required_apis=[
        ApiRequirement(api_name="SYNO.SurveillanceStation.Info", min_version=8),
        ApiRequirement(api_name="SYNO.SurveillanceStation.Camera", min_version=9),
        ApiRequirement(api_name="SYNO.SurveillanceStation.Recording", min_version=6, optional=True),
        ApiRequirement(
            api_name="SYNO.SurveillanceStation.Camera.Status", min_version=1, optional=True
        ),
        ApiRequirement(
            api_name="SYNO.SurveillanceStation.Camera.Event", min_version=1, optional=True
        ),
        ApiRequirement(api_name="SYNO.SurveillanceStation.PTZ", min_version=6, optional=True),
        ApiRequirement(api_name="SYNO.SurveillanceStation.License", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.SurveillanceStation.SnapShot", min_version=1, optional=True),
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
                "account with no Surveillance Station privilege profile sees none."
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
            name="get_home_mode",
            description=(
                "Get Surveillance Station's Home Mode: whether it's on, its schedule and next "
                "switch, what it changes while on (recording schedule, notifications, "
                "streaming, action rules, which cameras), and the home location, geofence and "
                "Wi-Fi network used to switch it by location."
            ),
            permission_tier=PermissionTier.READ,
        ),
        ToolInfo(
            name="get_camera",
            description=(
                "Get everything about one camera: what list_cameras shows plus its live "
                "connection state, stream settings (resolution, frame rate, bitrate), recording "
                "file length, motion detection settings (who detects it, sensitivity, "
                "threshold), recording schedule, and its PTZ capability and presets. Hides "
                "the camera's password and masks stream credentials."
            ),
            permission_tier=PermissionTier.READ,
        ),
        ToolInfo(
            name="list_recordings",
            description=(
                "List Surveillance Station recordings, newest first: camera, start and end time "
                "(UTC), length, size, resolution, and whether it's still recording. Filter by "
                "camera and by a time range (ISO 8601, e.g. 2026-12-01T22:00±HH:MM; no zone "
                "means UTC). Long lists are paged."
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
            name="download_recording",
            description=(
                "Save a stretch of a camera's recorded video as an MP4 (a .zip if it mixes "
                "resolutions or codecs) in a folder on this machine: a recording by its ID from "
                "list_recordings, or a camera and a time range (ISO 8601, e.g. "
                "2026-12-01T22:00±HH:MM; no zone means UTC). At "
                f"most {DEFAULT_MAX_SECONDS} seconds per call: for a longer recording, give "
                "start and end inside it, one call at a time. Only writes inside the allowed "
                "local folders, and never replaces an existing file unless overwrite=true."
            ),
            permission_tier=PermissionTier.READ,
            annotations=_ANNO_LOCAL_WRITE,
        ),
        ToolInfo(
            name="move_camera",
            description=(
                "Point a pan/tilt (PTZ) camera somewhere else: move it a few steps in a "
                "direction, send it to its Home position, or to a saved preset (presets as "
                "get_camera shows them). The camera stays where it's left, recording that view, "
                "until it's moved again: when the user no longer needs that view, offer to send "
                "it Home. Its position can't be read, so it can't be put back exactly where it "
                "was."
            ),
            permission_tier=PermissionTier.WRITE,
            annotations=_ANNO_MOVE,
        ),
    ],
    settings_schema=SurveillanceSettings,
    discovery_tools=("list_cameras",),
)


def register(ctx: "RegisterContext") -> None:
    """Register the Surveillance Station tools allowed for this connection."""
    from mcp_synology.modules.surveillance.tools import cameras, export, info, logs, ptz, recordings

    rt = local_files_runtime(ctx, ctx.settings_as(SurveillanceSettings), MODULE_INFO.name)
    # The configured limit, in place of the default's text (spec).
    recording = next(t.description for t in MODULE_INFO.tools if t.name == "download_recording")
    registrar = ToolRegistrar(
        ctx,
        MODULE_INFO,
        descriptions={
            "download_recording": recording.replace(
                f"most {DEFAULT_MAX_SECONDS} seconds",
                f"most {rt.settings.max_recording_seconds} seconds",
            )
        },
    )
    for area in (cameras, info, recordings, logs, export, ptz):
        area.register(rt, registrar)
    registrar.serve()
