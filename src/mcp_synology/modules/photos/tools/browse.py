"""Tools that find and show photos and collections."""

from typing import TYPE_CHECKING, Annotated

from pydantic import Field

from mcp_synology.modules.photos.browse import get_photo, list_photo_collections, list_photos
from mcp_synology.modules.photos.tools.params import (
    ALBUM_ID,
    ALBUM_NAME,
    FOLDER_ID,
    FOLDER_PATH,
    OFFSET,
    PERSON_ID,
    PERSON_NAME,
    SPACE,
    FolderPath,
    Name,
    PhotoId,
    TagName,
)

if TYPE_CHECKING:
    from mcp_synology.modules.photos import PhotosSettings
    from mcp_synology.modules.registrar import ToolRegistrar
    from mcp_synology.modules.runtime import ModuleRuntime


def register(rt: "ModuleRuntime[PhotosSettings]", registrar: "ToolRegistrar") -> None:
    @registrar.tool("list_photos")
    async def tool_list_photos(
        space: Annotated[str, Field(description=(SPACE))] = "personal",
        folder_id: Annotated[
            PhotoId | None,
            Field(description=(f"Only items directly in this folder, not subfolders. {FOLDER_ID}")),
        ] = None,
        folder_path: Annotated[FolderPath | None, Field(description=(FOLDER_PATH))] = None,
        album_id: Annotated[
            PhotoId | None, Field(description=(f"One album only (personal space). {ALBUM_ID}"))
        ] = None,
        album_name: Annotated[Name | None, Field(description=(ALBUM_NAME))] = None,
        person_id: Annotated[
            PhotoId | None, Field(description=(f"Only items showing this person. {PERSON_ID}"))
        ] = None,
        person_name: Annotated[Name | None, Field(description=(PERSON_NAME))] = None,
        place: Annotated[
            PhotoId | None,
            Field(
                description=("One place only: a place ID from list_photo_collections type=place.")
            ),
        ] = None,
        tag: Annotated[
            TagName | None, Field(description=("Only items with this tag name."))
        ] = None,
        keyword: Annotated[
            str | None,
            Field(
                description=(
                    "Search filenames and tag names; works alone, in search order (no sorting)."
                )
            ),
        ] = None,
        start_date: Annotated[
            str | None,
            Field(
                description=("Taken on or after this date, `YYYY-MM-DD` (the photo's local time).")
            ),
        ] = None,
        end_date: Annotated[
            str | None, Field(description=("Taken on or before this date, `YYYY-MM-DD`."))
        ] = None,
        type: Annotated[  # noqa: A002 - the documented parameter name
            str, Field(description=("`all` (default), `photo` or `video`."))
        ] = "all",
        min_rating: Annotated[int | None, Field(description=("Minimum rating, 1-5."))] = None,
        favorite: Annotated[
            bool | None,
            Field(description=("`true`: favorites only (Photos 1.9.1+). `false` doesn't filter.")),
        ] = None,
        concept: Annotated[
            PhotoId | None,
            Field(
                description=(
                    "One concept only (a thing or scene Photos recognized): an ID from "
                    "list_photo_collections type=concept. Photos 1.9.1+."
                )
            ),
        ] = None,
        sort_by: Annotated[
            str, Field(description=("`taken` (default), `filename`, `size` or `type`."))
        ] = ("taken"),
        sort_direction: Annotated[str, Field(description=("`desc` (default) or `asc`."))] = "desc",
        offset: Annotated[int, Field(description=(OFFSET))] = 0,
        limit: Annotated[int, Field(description=("Most items to return, 1-500."))] = 50,
    ) -> str:
        client = await rt.client()
        return await list_photos(
            client,
            space=space,
            folder_id=folder_id,
            folder_path=folder_path,
            album_id=album_id,
            album_name=album_name,
            person_id=person_id,
            person_name=person_name,
            place=place,
            tag=tag,
            keyword=keyword,
            start_date=start_date,
            end_date=end_date,
            type=type,
            min_rating=min_rating,
            favorite=favorite,
            concept=concept,
            sort_by=sort_by,
            sort_direction=sort_direction,
            offset=offset,
            limit=limit,
        )

    @registrar.tool("list_photo_collections")
    async def tool_list_photo_collections(
        type: Annotated[  # noqa: A002 - the documented parameter name
            str,
            Field(
                description=(
                    "`album` (yours, with sharing status), `shared_with_me` (albums others "
                    "shared with you), `person` (face recognition), `tag`, `place`, `concept` "
                    "(things and scenes Photos recognized; 1.9.1+) or `folder` (subfolders of "
                    "a folder: `parent_id` or `parent_path`)."
                )
            ),
        ],
        space: Annotated[
            str, Field(description=(f"{SPACE} Albums are always personal."))
        ] = "personal",
        name: Annotated[
            str | None,
            Field(description=("Only names containing this text, any case (folders: the path).")),
        ] = None,
        parent_id: Annotated[
            PhotoId | None,
            Field(description=("`type=folder`: the ID of the folder to list (default the root).")),
        ] = None,
        parent_path: Annotated[
            FolderPath | None,
            Field(description=("Or its path, such as `/Trips`; not with parent_id.")),
        ] = None,
        include_hidden: Annotated[
            bool,
            Field(
                description=(
                    "`person`, `concept`: include hidden ones (and people with few photos)."
                )
            ),
        ] = False,
        offset: Annotated[int, Field(description=(OFFSET))] = 0,
        limit: Annotated[int, Field(description=("Most entries to return, 1-1,000."))] = 100,
    ) -> str:
        client = await rt.client()
        return await list_photo_collections(
            client,
            type=type,
            space=space,
            name=name,
            parent_id=parent_id,
            parent_path=parent_path,
            include_hidden=include_hidden,
            offset=offset,
            limit=limit,
        )

    @registrar.tool("get_photo")
    async def tool_get_photo(
        ids: Annotated[list[PhotoId], Field(description=("1-20 item IDs from list_photos."))],
        space: Annotated[str, Field(description=(SPACE))] = "personal",
        exif: Annotated[
            bool, Field(description=("Also show each item's full EXIF table."))
        ] = False,
    ) -> str:
        client = await rt.client()
        return await get_photo(client, ids=ids, space=space, exif=exif)
