"""Tools that copy photos to or from this machine."""

# No `from __future__ import annotations` here: a description names this config's allowed local
# folders, known only inside register(), so each Annotated[..., Field(description=...)] has to be
# built when its function is defined; the SDK reads it later, in registrar.serve().

from typing import TYPE_CHECKING, Annotated

from pydantic import Field

from mcp_synology.core.local_paths import roots_for_description
from mcp_synology.modules.params import local_dest_folder
from mcp_synology.modules.photos.tools.params import (
    ALBUM_ID,
    ALBUM_NAME,
    SPACE,
    FolderPath,
    Name,
    PhotoId,
)
from mcp_synology.modules.photos.transfer import download_photos, upload_photos

if TYPE_CHECKING:
    from mcp_synology.modules.photos import PhotosSettings
    from mcp_synology.modules.registrar import ToolRegistrar
    from mcp_synology.modules.runtime import ModuleRuntime


def register(rt: "ModuleRuntime[PhotosSettings]", registrar: "ToolRegistrar") -> None:
    @registrar.tool("download_photos")
    async def tool_download_photos(
        ids: Annotated[list[PhotoId], Field(description=("1-50 item IDs from list_photos."))],
        dest_folder: Annotated[
            str | None,
            Field(description=local_dest_folder(rt.local_roots)),
        ] = None,
        size: Annotated[
            str,
            Field(
                description=(
                    "`original` (default), or a JPEG preview saved as `<name>_<size>.jpg`: "
                    "`xl`, `m` or `sm`: 1280, 320 or 240 px on the short side, never "
                    "larger than the original."
                )
            ),
        ] = "original",
        space: Annotated[str, Field(description=(SPACE))] = "personal",
        overwrite: Annotated[
            bool,
            Field(
                description=(
                    "Replace a local file with the same name; otherwise that item is skipped."
                )
            ),
        ] = False,
    ) -> str:
        client = await rt.client()
        return await download_photos(
            client,
            ids=ids,
            dest_folder=dest_folder,
            size=size,
            space=space,
            overwrite=overwrite,
            allowed_roots=rt.local_roots,
        )

    @registrar.tool("upload_photos")
    async def tool_upload_photos(
        local_paths: Annotated[
            list[str],
            Field(
                description=(
                    f"1-50 local files inside {roots_for_description(rt.local_roots)}, or below it."
                )
            ),
        ],
        folder_id: Annotated[
            PhotoId | None,
            Field(description=("The existing folder's ID; this or folder_path is required.")),
        ] = None,
        folder_path: Annotated[
            FolderPath | None,
            Field(description=("Or its path, such as `/Trips` (`/`: the space root).")),
        ] = None,
        space: Annotated[str, Field(description=(SPACE))] = "personal",
        on_duplicate: Annotated[
            str,
            Field(
                description=(
                    "A file with that name already there: `rename` (default) keeps both, "
                    "`skip` leaves the existing one and skips that file."
                )
            ),
        ] = "rename",
        album_id: Annotated[
            PhotoId | None,
            Field(
                description=(
                    "An existing album to add them to (personal space; create one with "
                    f"photo_album). {ALBUM_ID}"
                )
            ),
        ] = None,
        album_name: Annotated[Name | None, Field(description=(ALBUM_NAME))] = None,
    ) -> str:
        client = await rt.client()
        return await upload_photos(
            client,
            local_paths=local_paths,
            folder_id=folder_id,
            folder_path=folder_path,
            space=space,
            on_duplicate=on_duplicate,
            album_id=album_id,
            album_name=album_name,
            allowed_roots=rt.local_roots,
            budget=rt.settings.task_timeout,
        )
