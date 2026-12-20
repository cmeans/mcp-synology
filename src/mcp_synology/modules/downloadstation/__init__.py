"""Download Station module: MODULE_INFO, register(), DownloadStationSettings.

READ tools: list_downloads, get_download_info, get_download_stats,
get_download_config, get_schedule. WRITE tools: task create/delete/pause/
resume/edit, set_download_config, set_schedule. BT search + RSS are planned.
"""

from typing import TYPE_CHECKING

from mcp.types import ToolAnnotations
from pydantic import Field, StrictBool, field_validator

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
)
from mcp_synology.modules.downloadstation import instructions
from mcp_synology.modules.registrar import ToolRegistrar
from mcp_synology.modules.runtime import local_files_runtime

if TYPE_CHECKING:
    from mcp_synology.modules import RegisterContext

# Clients may auto-approve tools that don't claim destructiveHint. Deleting a task loses
# it (and an unfinished task's partial data). The setters and edit_download replace a
# stored value (NAS-wide settings, a task's destination), so the previous one is lost,
# but repeating a call changes nothing more. pause/resume only toggle a task's state.
_ANNO_DESTRUCTIVE = ToolAnnotations(read_only_hint=False, destructive_hint=True)
_ANNO_DESTRUCTIVE_IDEMPOTENT = ToolAnnotations(
    read_only_hint=False, destructive_hint=True, idempotent_hint=True
)
# create_download makes the NAS fetch from the sources it's given, outside this server
# (#648).
_ANNO_OPEN_WORLD = ToolAnnotations(
    read_only_hint=False, destructive_hint=False, open_world_hint=True
)


class DownloadStationSettings(ModuleSettings):
    """Download Station module settings."""

    # Local folders create_download may read torrent files from, added to the top-level
    # allowed_local_paths (#257). Unset with no top-level list: the Downloads folder.
    allowed_local_paths: list[str] | None = Field(default=None, min_length=1)
    # Let create_download send URIs on the NAS itself or its local network (loopback,
    # private and link-local addresses, `.local` and dotless names); refused by default,
    # since the NAS fetches them (#648).
    # Strict: a security switch is only ever `true` or `false`, never `1` or `"yes"`.
    allow_local_addresses: StrictBool = False

    @field_validator("allowed_local_paths")
    @classmethod
    def _absolute_local_paths(cls, value: list[str] | None) -> list[str] | None:
        return check_local_path_entries("allowed_local_paths", value)


MODULE_INFO = ModuleInfo(
    name="downloadstation",
    description=("Manage Synology Download Station tasks, schedule, and configuration"),
    package="Download Station",
    instructions=instructions.section,
    local_files=LocalFiles(
        ("create_download",),
        lambda _: "create_download's torrent_file_path only reads .torrent and .nzb files",
    ),
    # The URI list, which no reply echoes.
    free_text_parameters=frozenset({"uri"}),
    # Renamed in 0.14.0 (#998): get_download_info takes task_ids, one or more, as the other task
    # tools do.
    renamed_parameters={"task_id": ("task_ids",)},
    required_apis=[
        # Task.edit is v2 only; everything else is v1.
        ApiRequirement(api_name="SYNO.DownloadStation.Task", min_version=2),
        ApiRequirement(api_name="SYNO.DownloadStation.Info", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.DownloadStation.Schedule", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.DownloadStation.Statistic", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.DownloadStation2.Task", min_version=2, optional=True),
        ApiRequirement(
            api_name="SYNO.DownloadStation2.Settings.Scheduler", min_version=1, optional=True
        ),
    ],
    tools=[
        ToolInfo(
            name="list_downloads",
            description=(
                "List download tasks in the Download Station queue. Returns a table with id, "
                "title, type (bt/http/ftp/nzb), status, size, progress%, download and upload "
                "speed, ETA, and completion time. Paged (25 by default); the footer gives the "
                "true total and the next offset. A status filter or sort covers the whole "
                "queue, not just one page: sort_by=completed with limit=1 gives the most "
                "recently finished task. "
                "Accounts that are not Download Station managers see only their own tasks "
                "(the output says so), so an empty list does not mean the NAS is idle."
            ),
            permission_tier=PermissionTier.READ,
        ),
        ToolInfo(
            name="get_download_info",
            description=(
                "Get detailed information for one or more download tasks: detail (status, "
                "destination, URI), transfer (size downloaded/uploaded, speed, peers), "
                "files (per-file selection for BT), trackers (BT only), peers (BT only). "
                "Use list_downloads first to find the task IDs. For totals across all tasks, "
                "use get_download_stats; for settings, use get_download_config."
            ),
            permission_tier=PermissionTier.READ,
        ),
        ToolInfo(
            name="get_download_stats",
            description=(
                "Get current Download Station throughput statistics: total download and "
                "upload speed across all tasks, plus eMule download/upload speed when the "
                "eMule service is enabled. For per-task speeds use list_downloads."
            ),
            permission_tier=PermissionTier.READ,
        ),
        ToolInfo(
            name="get_download_config",
            description=(
                "Get Download Station global configuration: default destination, BT/HTTP/"
                "FTP/NZB/eMule max speeds, eMule and auto-unzip state. For accounts that are "
                "not Download Station managers DSM returns a per-user view (labeled as "
                "such), not the NAS-wide settings. Use get_schedule for the weekly plan."
            ),
            permission_tier=PermissionTier.READ,
        ),
        ToolInfo(
            name="get_schedule",
            description=(
                "Get the Download Station schedule: whether it is enabled, the limited-speed "
                "(alt) download/upload rates, and the weekly plan as a 7-day × 24-hour grid "
                "where each hour is full speed, limited, or no download. The weekly plan "
                "needs a Download Station manager/admin account; otherwise only the flags "
                "are shown."
            ),
            permission_tier=PermissionTier.READ,
        ),
        # Phase 2 WRITE tools
        ToolInfo(
            name="create_download",
            description=(
                "Create one or more download tasks, from URIs or from a local .torrent / .nzb "
                "file. The NAS fetches each URI, so one on the NAS or its local network "
                "(magnet trackers and wrapped links too) is refused unless the config sets "
                "`allow_local_addresses`. `destination` must be an "
                "existing folder, share-relative (DS doesn't create folders; make a new one "
                "first with File Station's `create_folder` when File Station write is enabled, "
                "or ask the user to create it in "
                "DSM). Omit it to use your default destination (a "
                "non-manager who has none must set it first with `set_download_config`, "
                "because DS won't start their tasks until then). "
                "Returns the new task IDs when DSM provides them (not "
                "for URLs with `username` / `password`); long magnet links and URI "
                "lists are supported."
            ),
            permission_tier=PermissionTier.WRITE,
            annotations=_ANNO_OPEN_WORLD,
        ),
        ToolInfo(
            name="delete_download",
            description=(
                "Remove one or more download tasks. A deleted "
                "task can't be restored (its source URL is gone with it), so name the "
                "tasks and confirm with the user before deleting. Files from "
                "finished tasks are always kept. For unfinished tasks the partial data "
                "is discarded (irreversible); don't rely on `force_complete` to keep it."
            ),
            permission_tier=PermissionTier.WRITE,
            annotations=_ANNO_DESTRUCTIVE,
        ),
        ToolInfo(
            name="pause_download",
            description=(
                "Pause one or more download tasks. When some of the tasks can be paused, an "
                "already-paused or finished one is refused for its id (error 405) or shown as "
                "`not paused: already finished`, and the others are paused. When none can be "
                "paused (one finished or already-paused task alone, a missing id, or another "
                "user's task), the whole call fails with invalid_parameter; list_downloads "
                "shows each task's status. A pause takes about 3 s, or longer on a slow NAS, since "
                "Download Station can undo one while tasks start: it checks, and pauses again "
                "once. A row saying `pause it again` means call this once more: if it still "
                "doesn't hold, tell the user, and invalid_parameter then means there's nothing "
                "left to pause; list_downloads shows its state. "
                "`see list_downloads` means check the task there."
            ),
            permission_tier=PermissionTier.WRITE,
        ),
        ToolInfo(
            name="resume_download",
            description=(
                "Resume one or more paused download tasks. An "
                "active or finished task is refused for that id (error 405), while "
                "the others are resumed. list_downloads with status_filter=`paused` "
                "finds the paused tasks."
            ),
            permission_tier=PermissionTier.WRITE,
        ),
        ToolInfo(
            name="edit_download",
            description=(
                "Edit task parameters. Currently supports "
                "`destination` (change the task's output share). Requires a newer "
                "Download Station (Task API v2); older versions get a clear error. This "
                "changes only the listed tasks; for global settings, use set_download_config. "
                "A finished task's file isn't moved: the reply says `not changed` for it."
            ),
            permission_tier=PermissionTier.WRITE,
            annotations=_ANNO_DESTRUCTIVE_IDEMPOTENT,
        ),
        ToolInfo(
            name="set_download_config",
            description=(
                "Set Download Station global configuration. All parameters are "
                "optional: only the fields you pass are updated. The rate fields require a "
                "Download Station "
                "manager/admin account: DSM silently ignores them from other accounts, so "
                "the tool refuses them. Any user can set `default_destination`: DSM "
                "applies it per user, and DS won't start a non-manager's tasks until it "
                "is set."
            ),
            permission_tier=PermissionTier.WRITE,
            annotations=_ANNO_DESTRUCTIVE_IDEMPOTENT,
        ),
        ToolInfo(
            name="set_schedule",
            description=(
                "Set the Download Station schedule; get_schedule shows the current one. All "
                "parameters are optional: only what you pass is updated. `enabled` / "
                "`emule_enabled` toggle whether the "
                "schedule applies (DSM lets any Download Station user toggle this NAS-wide "
                "flag). `schedule_plan` is in the NAS's local hours, and `download_rate` / "
                "`upload_rate` are the limited speed. The plan and rates need a Download "
                "Station manager/admin "
                "account; if that write is refused, nothing is applied."
            ),
            permission_tier=PermissionTier.WRITE,
            annotations=_ANNO_DESTRUCTIVE_IDEMPOTENT,
        ),
    ],
    settings_schema=DownloadStationSettings,
    discovery_tools=("list_downloads",),
)


def register(ctx: "RegisterContext") -> None:
    """Register Download Station tools with the MCP server."""
    from mcp_synology.modules.downloadstation.tools import config, stats, tasks

    rt = local_files_runtime(ctx, ctx.settings_as(DownloadStationSettings), MODULE_INFO.name)
    registrar = ToolRegistrar(ctx, MODULE_INFO)
    for area in (tasks, stats, config):
        area.register(rt, registrar)
    registrar.serve()
