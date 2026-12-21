"""File Station module: MODULE_INFO, register(), FileStationSettings."""

from typing import TYPE_CHECKING, Literal

from mcp.types import ToolAnnotations
from pydantic import Field, field_validator

from mcp_synology.core.local_paths import (
    check_local_path_entries,
    check_resolvable,
    has_control_character,
)
from mcp_synology.modules import (
    ApiRequirement,
    LocalFiles,
    ModuleInfo,
    ModuleSettings,
    PermissionTier,
    ToolInfo,
    Transfer,
    only,
)
from mcp_synology.modules.filestation import instructions
from mcp_synology.modules.registrar import ToolRegistrar

if TYPE_CHECKING:
    from mcp_synology.modules import RegisterContext

# Annotations for tools that need explicit overrides
_ANNO_IDEMPOTENT = ToolAnnotations(
    read_only_hint=False,
    destructive_hint=False,
    idempotent_hint=True,
)
# move/delete remove files; copy_files, upload_file and restore_from_recycle_bin replace
# NAS files with overwrite=true. Annotations are static, so they can't depend on
# overwrite, and clients may auto-approve tools that aren't destructive (#183).
_ANNO_DESTRUCTIVE = ToolAnnotations(read_only_hint=False, destructive_hint=True)
# download_file is READ on the NAS but writes to this machine, and with
# overwrite=True it replaces a local file. MCP's readOnlyHint means "does not
# modify its environment", and clients may auto-approve tools that claim it.
_ANNO_LOCAL_WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=True)


# upload_timeout's and download_timeout's value, in seconds, when they aren't set (#784).
TRANSFER_TIMEOUT = 300


class FileStationSettings(ModuleSettings):
    """File Station module settings."""

    hide_recycle_in_listings: bool = False
    file_type_indicator: Literal["emoji", "text"] = "emoji"
    async_timeout: int = Field(default=120, ge=10, le=3600)
    search_timeout: int | None = Field(default=None, ge=10, le=3600)
    copy_move_timeout: int | None = Field(default=None, ge=10, le=3600)
    delete_timeout: int | None = Field(default=None, ge=10, le=3600)
    dir_size_timeout: int | None = Field(default=None, ge=10, le=3600)
    upload_timeout: int | None = Field(default=None, ge=10, le=3600)
    download_timeout: int | None = Field(default=None, ge=10, le=3600)
    default_download_dir: str | None = None
    default_upload_dir: str | None = None
    # Local folders upload_file/download_file may use (see local_paths.py). None means
    # the user's Downloads folder; default_download_dir is always allowed too.
    allowed_local_paths: list[str] | None = Field(default=None, min_length=1)

    @field_validator("allowed_local_paths")
    @classmethod
    def _absolute_local_paths(cls, value: list[str] | None) -> list[str] | None:
        return check_local_path_entries("allowed_local_paths", value)

    @field_validator("default_upload_dir")
    @classmethod
    def _upload_dir_on_one_line(cls, value: str | None) -> str | None:
        if value and has_control_character(value):
            raise ValueError(
                "has a control character, line break or lone surrogate: give a NAS path on one "
                "line."
            )
        return value

    @field_validator("default_download_dir")
    @classmethod
    def _expandable_download_dir(cls, value: str | None) -> str | None:
        if value:
            check_resolvable("default_download_dir", value)
        return value

    search_poll_interval: float = Field(default=1.0, ge=0.5, le=10.0)


MODULE_INFO = ModuleInfo(
    name="filestation",
    description="Manage files and folders on the Synology NAS via File Station",
    instructions=instructions.section,
    local_files=LocalFiles(("upload_file", "download_file"), only("use", " local paths")),
    transfers={
        "SYNO.FileStation.Upload/upload": Transfer(
            setting="File Station's upload_timeout setting",
            default=TRANSFER_TIMEOUT,
            check="check what's in the destination folder (list_files): part of the file may be "
            "there.",
        ),
        "SYNO.FileStation.Download/download": Transfer(
            setting="File Station's download_timeout setting", default=TRANSFER_TIMEOUT
        ),
    },
    required_apis=[
        ApiRequirement(api_name="SYNO.FileStation.List", min_version=1),
        ApiRequirement(api_name="SYNO.FileStation.Search", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.FileStation.DirSize", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.FileStation.CreateFolder", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.FileStation.Rename", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.FileStation.CopyMove", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.FileStation.Delete", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.FileStation.Upload", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.FileStation.Download", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.FileStation.BackgroundTask", min_version=2, optional=True),
        # Only for the recycle bin's setting when List doesn't say (administrators).
        ApiRequirement(api_name="SYNO.Core.Share", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.Core.User.Home", min_version=1, optional=True),
    ],
    tools=[
        # READ tools (7)
        ToolInfo(
            name="list_shares",
            description=(
                "List all shared folders on the NAS: the top-level folders every file path starts"
                " with (`/video`). Call this first to discover paths. Shows each share's volume, "
                "that volume's free space (shared by every share on it) and whether its recycle "
                "bin is on; for how much space a share uses, call get_dir_size."
            ),
            permission_tier=PermissionTier.READ,
        ),
        ToolInfo(
            name="list_files",
            description=(
                "List the files and folders directly inside one folder (one level; subfolders' "
                "contents aren't listed). To find files anywhere below a folder by name, "
                "extension, size or date, use search_files. Folders show no size; for a folder's "
                "total, use get_dir_size. DSM sorts folders and files separately: ascending lists"
                " folders first, descending files first. A long listing is paged, and the reply "
                "says which offset is next."
            ),
            permission_tier=PermissionTier.READ,
        ),
        ToolInfo(
            name="list_recycle_bin",
            description=(
                "List what's in one shared folder's recycle bin: the files and folders deleted "
                "from that share. list_shares shows which shares have a bin; for files that "
                "weren't deleted, use list_files. Without pattern, only the bin's top level is "
                "listed, and DSM sorts folders and files separately, as in list_files. With "
                "pattern, the bin is searched, subfolders included (up to 200 folders and 5,000 "
                "items; the reply says when it stops early), and each match shows its path in "
                "the bin. "
                "Modified is the file's own time, not when it was deleted."
            ),
            permission_tier=PermissionTier.READ,
        ),
        ToolInfo(
            name="search_files",
            description=(
                "Search a folder and everything below it for files and folders by name, "
                "extension, size or modified date. For what's in one known folder, use "
                "list_files; for how much space a folder uses, use get_dir_size, not a search. "
                "With no filter, it returns everything under the folder, up to `limit`. A search "
                "that runs out of time returns what it found so far and says so."
            ),
            permission_tier=PermissionTier.READ,
        ),
        ToolInfo(
            name="get_file_info",
            description=(
                "Get detailed metadata for files or folders whose paths you know: size, owner, "
                "timestamps, permissions and real path on the volume. To see what's in a folder, "
                "use list_files; for a folder's total size, use get_dir_size. A path that doesn't"
                " exist is reported as not found."
            ),
            permission_tier=PermissionTier.READ,
        ),
        ToolInfo(
            name="get_dir_size",
            description=(
                "Calculate the total size of a folder, including everything below it: total size,"
                " file count and folder count. This is the tool for 'how much space does X use' "
                "questions. Counts only what this DSM user can read: a subfolder it can't read is"
                " left out without notice. A very large tree can take minutes, and the call gives"
                " up after a timeout (120 s unless the server is configured otherwise)."
            ),
            permission_tier=PermissionTier.READ,
        ),
        ToolInfo(
            name="download_file",
            description=(
                "Download a NAS file to a folder on this machine (where this server runs). A "
                "folder downloads as a ZIP of it, saved as `<folder>.zip`; a whole shared folder "
                "can't be downloaded. An existing local file is not replaced unless `overwrite` "
                "is true."
            ),
            permission_tier=PermissionTier.READ,
            annotations=_ANNO_LOCAL_WRITE,
        ),
        # WRITE tools (8)
        ToolInfo(
            name="create_folder",
            description=(
                "Create one or more folders, each given as a full path starting with its shared "
                "folder (`/video/TV Shows/New Show`). By default (`force_parent=true`), missing "
                "folders above it are created too, and a folder that already exists is not an "
                "error. A new folder's name can't have whitespace at its ends, an invisible "
                "character where Unicode doesn't use one (a zero-width space, a soft hyphen), "
                "control or direction-changing characters, or be `#recycle` at a shared or "
                "home folder's top. copy_files, move_files and restore_from_recycle_bin "
                "need a `dest_folder` they're given to exist; upload_file creates its own by "
                "default."
            ),
            permission_tier=PermissionTier.WRITE,
            annotations=_ANNO_IDEMPOTENT,
        ),
        ToolInfo(
            name="rename",
            description=(
                "Rename a file or folder in place. If the new name is already taken in that "
                "folder, DSM refuses and nothing is replaced. To move something to another "
                "folder, use move_files. A whole shared folder (`/video`), recycle bin or user's "
                "home folder (`/homes/<user>`) is refused. "
                "So is a path that is, holds or is inside what this user's running copy, move "
                "or restore is still writing, or a running move or restore is still taking away, "
                "until it ends (file_task shows it)."
            ),
            permission_tier=PermissionTier.WRITE,
        ),
        ToolInfo(
            name="copy_files",
            description=(
                "Copy files or folders into a destination folder; a folder is copied with "
                "everything in it, and the sources stay in place. To move instead, use "
                "move_files. For files the user names by a pattern or description, find them "
                "with search_files first (exclude_pattern leaves out types to skip), tell the "
                "user how many and which, and confirm before copying. "
                "`dest_folder` must already exist; it isn't created. With "
                "`overwrite=false` (default), items whose name is already at the destination are "
                "skipped and listed, and the rest are copied. With `overwrite=true`, two sources "
                "that would replace each other are refused, and a replaced file may not be in the "
                "recycle bin. If any source is missing, nothing is copied. A long copy keeps "
                "running on the NAS and returns a handle for file_task. "
                "While this user's running task is landing the same name there, the call is "
                "refused if either one replaces. That can miss another account's task or a start "
                "at the same moment from another server process, and DSM's tasks if its task "
                "list fails; overwrite=false never replaces."
            ),
            permission_tier=PermissionTier.WRITE,
            annotations=_ANNO_DESTRUCTIVE,
        ),
        ToolInfo(
            name="move_files",
            description=(
                "Move files or folders into a destination folder; a folder moves with everything "
                "in it, and the sources are removed. To keep the sources, use copy_files. "
                "For files the user names by a pattern or description, find them with "
                "search_files first (exclude_pattern leaves out types to skip), tell the user how "
                "many and which, and confirm before moving. "
                "`dest_folder` must already exist; it isn't created. With `overwrite=false` "
                "(default), items whose name is already at the destination are skipped, listed and "
                "left at the source. With `overwrite=true`, two sources that would replace each "
                "other are refused, and a replaced file may not be in the recycle bin. If any "
                "source is missing, nothing is moved. A whole shared folder "
                "(`/video`), recycle bin or user's home folder (`/homes/<user>`) is refused as a "
                "source: move its items by path. A long move keeps "
                "running on the NAS and returns a handle for file_task. "
                "While this user's running task is landing the same name there, the call is "
                "refused if either one replaces. That can miss another account's task or a start "
                "at the same moment from another server process, and DSM's tasks if its task "
                "list fails; overwrite=false never replaces. "
                "A source that is, holds or is inside what this user's running copy, move or "
                "restore is still writing, or a running move or restore is still taking away, is "
                "refused until it ends (file_task shows it)."
            ),
            permission_tier=PermissionTier.WRITE,
            annotations=_ANNO_DESTRUCTIVE,
        ),
        ToolInfo(
            name="delete_files",
            description=(
                "Delete files or folders. A folder is deleted with everything in it (`recursive`,"
                " default true). On a share with a recycle bin, deleted items go to the bin "
                "(empty folders aren't kept): "
                "list_recycle_bin shows them and restore_from_recycle_bin brings them back. "
                "Without a bin, and for anything inside a bin (`/<share>/#recycle/…`), deletion "
                "is permanent. Paths are exact, not wildcard patterns, and if any path is missing "
                "nothing is deleted. A whole shared folder (`/video`), recycle bin "
                "(`/video/#recycle`) or user's home folder (`/homes/<user>`) is refused: delete "
                "its items by path. So is a path with a "
                "`.`, `..` or empty part, or a NUL. "
                "A long delete keeps running on the NAS and returns a handle for file_task. "
                "A path that is, holds or is inside what this user's running copy, move or "
                "restore is still writing, or a running move or restore is still taking away, is "
                "refused until it ends (file_task shows it)."
            ),
            permission_tier=PermissionTier.WRITE,
            annotations=_ANNO_DESTRUCTIVE,
        ),
        ToolInfo(
            name="upload_file",
            description=(
                "Upload one file from this machine (where this server runs) to a NAS folder; a "
                "local folder can't be uploaded. Missing folders, `dest_folder` included, are "
                "created (`create_parents`, default true). An existing NAS file of the same name "
                "is not replaced unless `overwrite` is true. It fails if the transfer stalls "
                "longer than the configured upload_timeout (300 s by default; it bounds each "
                "wait, not the whole upload); then check what's in the folder with list_files "
                "before retrying. For files already on the NAS use copy_files or move_files; "
                "for the Synology Photos library, upload_photos."
            ),
            permission_tier=PermissionTier.WRITE,
            annotations=_ANNO_DESTRUCTIVE,
        ),
        ToolInfo(
            name="restore_from_recycle_bin",
            description=(
                "Restore deleted files or folders from one shared folder's recycle bin. Check "
                "what's there first with list_recycle_bin: every path must be in that share's "
                "bin, or nothing is restored; an empty item, naming the whole bin, is refused. "
                "Without `dest_folder`, each item goes back to its "
                "original folder, which is re-created if it's gone. An item whose name is already "
                "at the destination is skipped and stays in the bin, unless `overwrite=true`, "
                "which replaces the existing one, which may then not be in the recycle bin; two "
                "items that would replace each other are refused. A long restore keeps running on "
                "the NAS and returns a handle for file_task. "
                "While this user's running task is landing the same name there, the call is "
                "refused if either one replaces. That can miss another account's task or a start "
                "at the same moment from another server process, and DSM's tasks if its task "
                "list fails; overwrite=false never replaces."
            ),
            permission_tier=PermissionTier.WRITE,
            annotations=_ANNO_DESTRUCTIVE,
        ),
        ToolInfo(
            name="file_task",
            description=(
                "Follow up on a delete, copy, move or restore handed off to the "
                "NAS. Those tools hand off long operations and return a handle such as "
                "`delete:FileStation_…`, because the NAS keeps working after the reply. "
                'With a handle: `action="status"` shows progress, or the final result if DSM '
                'still has it; `action="stop"` stops it, and the operation may then be partly '
                "done; a stop DSM is slow to confirm shows on later status calls. Without a "
                "handle: lists this user's running operations, which is "
                "useful in a new chat or after a restart. Handles only work for the same "
                "NAS user. Don't poll in a loop: check when the user asks, or before doing "
                "something that depends on the result."
            ),
            permission_tier=PermissionTier.WRITE,
            # Worst case (#183): action="stop" can leave a move or delete half done.
            annotations=_ANNO_DESTRUCTIVE,
        ),
    ],
    settings_schema=FileStationSettings,
    discovery_tools=("list_shares",),
)


def register(ctx: "RegisterContext") -> None:
    """Register File Station tools with the MCP server."""
    from mcp_synology.modules.filestation.runtime import FileStationRuntime
    from mcp_synology.modules.filestation.tools import (
        listing,
        metadata,
        operations,
        search,
        tasks,
        transfer,
    )

    rt = FileStationRuntime(ctx, ctx.settings_as(FileStationSettings))
    registrar = ToolRegistrar(ctx, MODULE_INFO)
    for area in (listing, search, metadata, transfer, operations, tasks):
        area.register(rt, registrar)
    registrar.serve()
