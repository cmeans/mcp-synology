"""Synology Photos module: MODULE_INFO, register(), PhotosSettings."""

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
from mcp_synology.modules.photos import instructions
from mcp_synology.modules.registrar import ToolRegistrar
from mcp_synology.modules.runtime import local_files_runtime

if TYPE_CHECKING:
    from mcp_synology.modules import RegisterContext

# download_photos only reads the NAS, but it writes (and with overwrite=true replaces)
# files on this machine, as File Station's download_file.
_ANNO_LOCAL_WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=True)
# Clients may auto-approve tools that don't claim destructiveHint. Every Photos write
# can lose something: a replaced name, rating, description, cover or share setting, a
# removed tag or album member, merged people, a deleted request or album. Annotations
# can't depend on action (#183). The setters that only set absolute values are
# idempotent: repeating one changes nothing more. edit_photo isn't: shift_hours and
# rotate are relative, so a client's retry would shift or rotate again.
_ANNO_DESTRUCTIVE = ToolAnnotations(read_only_hint=False, destructive_hint=True)
_ANNO_DESTRUCTIVE_IDEMPOTENT = ToolAnnotations(
    read_only_hint=False, destructive_hint=True, idempotent_hint=True
)


class PhotosSettings(ModuleSettings):
    """Photos module settings."""

    # Local folders download_photos may write to and upload_photos read from, added to
    # the top-level allowed_local_paths (#257). Unset with no top-level list: Downloads.
    allowed_local_paths: list[str] | None = Field(default=None, min_length=1)

    # Seconds copy_photos, move_photos and the deletes wait before handing a task off
    # with a photos:<id> handle (default 30, cap 600), as File Station's
    # copy_move_timeout (#245). upload_photos starts no new file after it, or after
    # 45 s if it's longer, to stay under clients' tool-call timeouts (#416).
    task_timeout: int = Field(default=30, ge=1, le=600)

    @field_validator("allowed_local_paths")
    @classmethod
    def _absolute_local_paths(cls, value: list[str] | None) -> list[str] | None:
        return check_local_path_entries("allowed_local_paths", value)


MODULE_INFO = ModuleInfo(
    name="photos",
    description="Browse, search, organize and share a Synology Photos library",
    package="Synology Photos",
    instructions=instructions.section,
    local_files=LocalFiles(("upload_photos", "download_photos"), only("use", " local paths")),
    # A description is escaped wherever a reply shows it.
    free_text_parameters=frozenset({"description"}),
    # Renamed in 0.11.0 (#615): an ID and a name or path in separate parameters.
    renamed_parameters={
        "album": ("album_id", "album_name"),
        "albums": ("album_ids", "album_names"),
        "person": ("person_id", "person_name"),
        "target": ("target_id", "target_name"),
        "merge": ("merge_ids", "merge_names"),
        "folder": ("folder_id", "folder_path"),
        "folders": ("folder_ids", "folder_paths"),
        "parent": ("parent_id", "parent_path"),
        "destination": ("destination_id", "destination_path"),
    },
    required_apis=[
        # Browse.Concept and Browse.Item v7 aren't listed: they're used only where the NAS
        # offers them (Photos 1.9), and refused as not supported otherwise.
        ApiRequirement(api_name="SYNO.Foto.Browse.Item", min_version=2),
        ApiRequirement(api_name="SYNO.Foto.Browse.Folder", min_version=2),
        ApiRequirement(api_name="SYNO.Foto.Browse.Album", min_version=2, optional=True),
        ApiRequirement(api_name="SYNO.Foto.Browse.NormalAlbum", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.Foto.Browse.ConditionAlbum", min_version=2, optional=True),
        ApiRequirement(api_name="SYNO.Foto.Browse.Person", min_version=2, optional=True),
        ApiRequirement(api_name="SYNO.Foto.Browse.GeneralTag", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.Foto.Browse.Geocoding", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.Foto.Search.Search", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.Foto.Search.Filter", min_version=2, optional=True),
        ApiRequirement(api_name="SYNO.Foto.Thumbnail", min_version=2, optional=True),
        ApiRequirement(api_name="SYNO.Foto.Download", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.Foto.Upload.Item", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.Foto.BackgroundTask.File", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.Foto.BackgroundTask.Info", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.Foto.Sharing.Passphrase", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.Foto.Sharing.Misc", min_version=2, optional=True),
        ApiRequirement(api_name="SYNO.Foto.PhotoRequest", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.Foto.UserInfo", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.Foto.Setting.Admin", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.Foto.Setting.TeamSpace", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.Foto.Setting.User", min_version=1, optional=True),
        # Shared Space: the calls that take `space` reach the same API under SYNO.FotoTeam.
        ApiRequirement(api_name="SYNO.FotoTeam.Browse.Item", min_version=2, optional=True),
        ApiRequirement(api_name="SYNO.FotoTeam.Browse.Folder", min_version=2, optional=True),
        ApiRequirement(api_name="SYNO.FotoTeam.Browse.Person", min_version=2, optional=True),
        ApiRequirement(api_name="SYNO.FotoTeam.Browse.GeneralTag", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.FotoTeam.Browse.Geocoding", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.FotoTeam.Search.Search", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.FotoTeam.Search.Filter", min_version=2, optional=True),
        ApiRequirement(api_name="SYNO.FotoTeam.Thumbnail", min_version=2, optional=True),
        ApiRequirement(api_name="SYNO.FotoTeam.Download", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.FotoTeam.Upload.Item", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.FotoTeam.BackgroundTask.File", min_version=1, optional=True),
    ],
    tools=[
        ToolInfo(
            name="list_photos",
            description=(
                "List or search photos and videos in Synology Photos, newest first by default, "
                "with the total. folder, person and tag combine with the date, type, rating and "
                "favorite filters; album, place, concept and keyword each work alone. Each row "
                "has the item's id, filename, taken time, type, size and folder; pass the ids to "
                "get_photo for full details or to download_photos to save the files. For files "
                "outside Photos, use File Station's list_files when that module is enabled."
            ),
            permission_tier=PermissionTier.READ,
        ),
        ToolInfo(
            name="list_photo_collections",
            description=(
                "List one type of Synology Photos collection with ids and item counts: albums, "
                "albums shared with you, people, tags, places, concepts or folders. Use it to "
                "find the ids and names that list_photos filters by. Paged; name narrows the "
                "list by substring."
            ),
            permission_tier=PermissionTier.READ,
        ),
        ToolInfo(
            name="get_photo",
            description=(
                "Get full details for Synology Photos items by id: filename, folder, taken "
                "time, size, resolution, rating, favorite (Photos 1.9.1+), description, tags, "
                "people, GPS location and address, and camera details, plus the full EXIF "
                "table with exif=true. Use it when list_photos' one-line rows aren't enough. "
                "IDs that don't exist are listed as not found."
            ),
            permission_tier=PermissionTier.READ,
        ),
        ToolInfo(
            name="download_photos",
            description=(
                "Download Synology Photos items by id to a folder on this machine: the original "
                "files or JPEG previews, one file per item, named after the original. Only "
                "writes inside the allowed local folders, and never replaces an existing file "
                "unless overwrite=true. Items that share a name get their id added; to retry "
                "part of a call, repeat it with the same ids in the same order, since names "
                "depend on all of them. For files outside Photos, use File Station's "
                "download_file when that module is enabled."
            ),
            permission_tier=PermissionTier.READ,
            annotations=_ANNO_LOCAL_WRITE,
            title="Photos: Download",
        ),
        ToolInfo(
            name="photo_album",
            description=(
                "Create or change a Synology Photos album: create one (normal, or smart: filled "
                "automatically from a condition), rename it, add or remove items, set its "
                "cover, copy it, or replace a smart album's condition. The photos themselves "
                "never move. Personal space albums only. To delete albums use "
                "delete_photo_albums; to share one, photo_share_link."
            ),
            permission_tier=PermissionTier.WRITE,
            annotations=_ANNO_DESTRUCTIVE,
        ),
        ToolInfo(
            name="photo_share_link",
            description=(
                "Share a Synology Photos album by link, change the link's public access, "
                "password, expiry and members, or stop sharing. A password or an expiry needs "
                "public view or download: Photos drops them on a link without public access, so "
                "they're refused there. Ask before turning on public access the user didn't ask "
                "for. Stopping keeps the link, and sharing again brings it back with its "
                "settings reset. Personal space albums only. update works only on an album "
                "that's shared: share one that isn't. To see whether an album is shared, use "
                "list_photo_collections type=album (its Shared column)."
            ),
            permission_tier=PermissionTier.WRITE,
            annotations=_ANNO_DESTRUCTIVE,
        ),
        ToolInfo(
            name="photo_folder",
            description=(
                "Create or rename a folder in Synology Photos, or set its cover photo. A name "
                "the parent folder already has is refused. To copy or move folders use "
                "copy_photos / move_photos; to delete, delete_photo_folders. For folders "
                "outside Photos, use File Station's create_folder and rename when File Station "
                "write is enabled, or ask the user to do it in DSM."
            ),
            permission_tier=PermissionTier.WRITE,
            annotations=_ANNO_DESTRUCTIVE_IDEMPOTENT,
            title="Photos: Folder",
        ),
        ToolInfo(
            name="tag_photos",
            description=(
                "Add or remove tags on Synology Photos items. Photos writes tags into the "
                "original files and re-indexes them, so file dates and sizes change. A tag "
                "disappears once no item has it, so to delete a tag remove it from every item "
                "that has it (list_photos tag=...); to rename, add the new name to those items, "
                "then remove the old one."
            ),
            permission_tier=PermissionTier.WRITE,
            annotations=_ANNO_DESTRUCTIVE,
        ),
        ToolInfo(
            name="edit_photo",
            description=(
                "Edit Synology Photos items: rating, description, taken time (set or shift), "
                "rotation and favorite (Photos 1.9.1+). Pass only the fields to change; they "
                "apply to every id given. Photos writes these into the original files, so file "
                "dates and sizes change. Location can't be edited; for tags use tag_photos."
            ),
            permission_tier=PermissionTier.WRITE,
            annotations=_ANNO_DESTRUCTIVE,
        ),
        ToolInfo(
            name="edit_person",
            description=(
                "Change one person (a face-recognition group) in Synology Photos: rename them, "
                "hide or unhide them in the people list, or set their cover photo. To combine "
                "groups that are the same person, use merge_people."
            ),
            permission_tier=PermissionTier.WRITE,
            annotations=_ANNO_DESTRUCTIVE_IDEMPOTENT,
        ),
        ToolInfo(
            name="photo_request",
            description=(
                "Manage Synology Photos photo requests: links that let anyone with the link "
                "upload files into one of your Photos folders. action: create (returns the "
                "link), list (every request with its passphrase and link), update, or delete "
                "(its link stops working). To let people view an album, use photo_share_link."
            ),
            permission_tier=PermissionTier.WRITE,
            annotations=_ANNO_DESTRUCTIVE,
        ),
        ToolInfo(
            name="merge_people",
            description=(
                "Merge people (face-recognition groups) in Synology Photos that are the same "
                "person: every person in merge_ids and merge_names joins the target, which "
                "keeps its id, and the merged people are gone. If any person isn't found, "
                "nothing is merged. This can't be "
                "undone, so confirm with the user first. To rename or hide one person, use "
                "edit_person."
            ),
            permission_tier=PermissionTier.WRITE,
            annotations=_ANNO_DESTRUCTIVE,
        ),
        ToolInfo(
            name="delete_photo_albums",
            description=(
                "Delete Synology Photos albums (normal or smart) and their share links. The "
                "photos in them stay where they are, but the albums' selections, conditions and "
                "links can't be recovered. Confirm with the user first. To only take items out "
                "of an album, use photo_album action=remove; to delete the photos themselves, "
                "delete_photos."
            ),
            permission_tier=PermissionTier.WRITE,
            annotations=_ANNO_DESTRUCTIVE,
        ),
        ToolInfo(
            name="upload_photos",
            description=(
                "Upload photos or videos from this machine into a Synology Photos folder, "
                "optionally adding them to an existing album. Only reads files inside the "
                "allowed local folders. Starts no new file after the configured task timeout "
                "(30 s by default, at most 45 s) and lists the files not tried, to pass to "
                "another call. "
                "Photos indexes new items over the next seconds to minutes; until then their "
                "taken dates and previews may be missing."
            ),
            permission_tier=PermissionTier.WRITE,
            title="Photos: Upload",
        ),
        ToolInfo(
            name="copy_photos",
            description=(
                "Copy Synology Photos items and/or whole folders into another folder, in the "
                "same space or the other one. Waits up to the configured task timeout (30 s by "
                "default); a longer copy keeps running on the NAS and the reply gives a handle "
                "for photo_task. With on_conflict=overwrite it replaces files at the "
                "destination. To remove the sources, use move_photos; from Shared "
                "Space into the personal space, which move_photos refuses, copy, then delete."
            ),
            permission_tier=PermissionTier.WRITE,
            annotations=_ANNO_DESTRUCTIVE,
            title="Photos: Copy",
        ),
        ToolInfo(
            name="move_photos",
            description=(
                "Move Synology Photos items and/or whole folders into another folder of the "
                "same space, or from the personal space into Shared Space (Photos can't move "
                "out of Shared Space: copy, then delete). Waits up to the configured task "
                "timeout (30 s by default); a longer move keeps running on the NAS and the "
                "reply gives a handle for photo_task. With on_conflict=overwrite it replaces "
                "files at the destination."
            ),
            permission_tier=PermissionTier.WRITE,
            annotations=_ANNO_DESTRUCTIVE,
            title="Photos: Move",
        ),
        ToolInfo(
            name="photo_task",
            description=(
                "Follow up on a Synology Photos copy, move or delete that is still running. "
                "With a handle (photos:<id>): action=status shows progress; action=stop stops "
                "it (it may then be partly done). Without a handle: lists this user's copy, "
                "move and delete tasks. action=clear removes finished tasks from that list. "
                "Don't poll in a loop: check when the user asks, or before doing something "
                "that depends on the result."
            ),
            permission_tier=PermissionTier.WRITE,
            annotations=_ANNO_DESTRUCTIVE,
        ),
        ToolInfo(
            name="delete_photos",
            description=(
                "Delete Synology Photos items (the files themselves) by id. They go to the "
                "recycle bin of the share that holds the space if it has one, otherwise they're"
                " gone. A large delete keeps running on the NAS and the reply gives a handle "
                "for photo_task. Confirm with the user first. To only take items out of an "
                "album, use photo_album remove."
            ),
            permission_tier=PermissionTier.WRITE,
            annotations=_ANNO_DESTRUCTIVE,
            title="Photos: Delete items",
        ),
        ToolInfo(
            name="delete_photo_folders",
            description=(
                "Delete folders in Synology Photos with everything in them (files and "
                "subfolders). They go to the recycle bin of the share that holds the space if "
                "it has one, otherwise they're gone. A large delete keeps running on the NAS "
                "and the reply gives a handle for photo_task. Confirm with the user first."
            ),
            permission_tier=PermissionTier.WRITE,
            annotations=_ANNO_DESTRUCTIVE,
            title="Photos: Delete folders",
        ),
    ],
    settings_schema=PhotosSettings,
    discovery_tools=("list_photos", "list_photo_collections"),
)


def register(ctx: "RegisterContext") -> None:
    """Register Photos tools with the MCP server."""
    from mcp_synology.modules.photos.tools import albums, browse, organize, tasks, transfer

    rt = local_files_runtime(ctx, ctx.settings_as(PhotosSettings), MODULE_INFO.name)
    registrar = ToolRegistrar(ctx, MODULE_INFO)
    for area in (browse, transfer, albums, organize, tasks):
        area.register(rt, registrar)
    registrar.serve()
