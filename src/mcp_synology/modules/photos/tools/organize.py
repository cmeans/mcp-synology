"""Tools for folders, tags, people, photo requests and a photo's own details."""

from typing import TYPE_CHECKING, Annotated

from pydantic import Field

from mcp_synology.modules.photos.organize import (
    edit_person,
    edit_photo,
    merge_people,
    photo_folder,
    photo_request,
    tag_photos,
)
from mcp_synology.modules.photos.tools.params import (
    EXPIRES,
    FOLDER_ID,
    FOLDER_PATH,
    ITEM_IDS,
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
    @registrar.tool("photo_folder")
    async def tool_photo_folder(
        action: Annotated[
            str,
            Field(
                description=(
                    "`create` (`name` inside the parent folder), `rename` (the folder to "
                    "`name`) or `set_cover` (the folder, `item_id`)."
                )
            ),
        ],
        folder_id: Annotated[
            PhotoId | None,
            Field(description=(f"For `rename` and `set_cover`; not the space root. {FOLDER_ID}")),
        ] = None,
        folder_path: Annotated[FolderPath | None, Field(description=(FOLDER_PATH))] = None,
        parent_id: Annotated[
            PhotoId | None,
            Field(description=("`create`: the parent folder's ID, or parent_path.")),
        ] = None,
        parent_path: Annotated[
            FolderPath | None,
            Field(description=("Or its path, such as `/Trips` (`/`: the space root).")),
        ] = None,
        name: Annotated[str | None, Field(description=("One folder name, without `/`."))] = None,
        item_id: Annotated[
            PhotoId | None, Field(description=("`set_cover`: an item ID from list_photos."))
        ] = None,
        space: Annotated[str, Field(description=(SPACE))] = "personal",
    ) -> str:
        client = await rt.client()
        return await photo_folder(
            client,
            action=action,
            folder_id=folder_id,
            folder_path=folder_path,
            parent_id=parent_id,
            parent_path=parent_path,
            name=name,
            item_id=item_id,
            space=space,
        )

    @registrar.tool("tag_photos")
    async def tool_tag_photos(
        action: Annotated[
            str, Field(description=("`add` (creates tags that don't exist) or `remove`."))
        ],
        ids: Annotated[list[PhotoId], Field(description=(ITEM_IDS))],
        tags: Annotated[
            list[TagName],
            Field(description=('Tag names, any case, such as `["beach", "2024"]`.')),
        ],
        space: Annotated[str, Field(description=(SPACE))] = "personal",
    ) -> str:
        client = await rt.client()
        return await tag_photos(client, action=action, ids=ids, tags=tags, space=space)

    @registrar.tool("edit_photo")
    async def tool_edit_photo(
        ids: Annotated[list[PhotoId], Field(description=(ITEM_IDS))],
        space: Annotated[str, Field(description=(SPACE))] = "personal",
        rating: Annotated[int | None, Field(description=("0-5; `0` clears the rating."))] = None,
        description: Annotated[
            str | None,
            Field(
                description=(
                    'New description; `""` clears it, and one of only spaces shows as `—`, '
                    "like none."
                )
            ),
        ] = None,
        taken_time: Annotated[
            str | None,
            Field(
                description=(
                    "Local date-time such as `2024-07-04T19:30:00`; an offset is dropped, not "
                    "converted. Not with `shift_hours`."
                )
            ),
        ] = None,
        shift_hours: Annotated[
            float | None,
            Field(
                description=("Shifts the taken time by hours (`-6`, `1.5`); a repeat shifts again.")
            ),
        ] = None,
        rotate: Annotated[
            str | None, Field(description=("`left` or `right`; a repeat rotates again."))
        ] = None,
        favorite: Annotated[
            bool | None,
            Field(description=("`true` marks favorite, `false` unmarks (Photos 1.9.1+).")),
        ] = None,
    ) -> str:
        client = await rt.client()
        return await edit_photo(
            client,
            ids=ids,
            space=space,
            rating=rating,
            description=description,
            taken_time=taken_time,
            shift_hours=shift_hours,
            rotate=rotate,
            favorite=favorite,
        )

    @registrar.tool("edit_person")
    async def tool_edit_person(
        action: Annotated[
            str,
            Field(description=("`rename` (`name`), `hide`, `unhide` or `set_cover` (`item_id`).")),
        ],
        person_id: Annotated[
            PhotoId | None,
            Field(description=(f"{PERSON_ID} Hidden ones need include_hidden=true there.")),
        ] = None,
        person_name: Annotated[Name | None, Field(description=(PERSON_NAME))] = None,
        name: Annotated[
            str | None, Field(description=('The new name; `""` makes them unnamed.'))
        ] = None,
        item_id: Annotated[
            PhotoId | None,
            Field(description=("An item ID from list_photos of a photo showing this person.")),
        ] = None,
        space: Annotated[str, Field(description=(SPACE))] = "personal",
    ) -> str:
        client = await rt.client()
        return await edit_person(
            client,
            action=action,
            person_id=person_id,
            person_name=person_name,
            name=name,
            item_id=item_id,
            space=space,
        )

    @registrar.tool("photo_request")
    async def tool_photo_request(
        action: Annotated[
            str,
            Field(
                description=(
                    "`create` (`subject`, `folder_path`), `list`, `update` (the fields "
                    "given) or `delete`."
                )
            ),
        ],
        request: Annotated[
            str | None,
            Field(description=("`update`, `delete`: the request's passphrase from action=list.")),
        ] = None,
        subject: Annotated[
            str | None, Field(description=("The subject; required for `create`."))
        ] = None,
        description: Annotated[str | None, Field(description=("An optional note."))] = None,
        folder_path: Annotated[
            FolderPath | None,
            Field(
                description=(
                    "The existing folder uploads go into, as a path in `space` such as "
                    "`/Inbox`; required for `create`."
                )
            ),
        ] = None,
        space: Annotated[
            str,
            Field(description=("Library of `folder_path`: `personal` (default) or `shared`.")),
        ] = "personal",
        max_file_mib: Annotated[
            int | None,
            Field(description=("Largest file accepted, in MiB; `0` (create's default): no limit.")),
        ] = None,
        expires: Annotated[
            str | None,
            Field(description=(f"Request expiry: {EXPIRES} Default on create: `never`.")),
        ] = None,
    ) -> str:
        client = await rt.client()
        return await photo_request(
            client,
            action=action,
            request=request,
            subject=subject,
            description=description,
            folder_path=folder_path,
            space=space,
            max_file_mib=max_file_mib,
            expires=expires,
        )

    @registrar.tool("merge_people")
    async def tool_merge_people(
        target_id: Annotated[
            PhotoId | None, Field(description=(f"The person to keep. {PERSON_ID}"))
        ] = None,
        target_name: Annotated[
            Name | None,
            Field(description=("Or that person's name, case ignored; not with target_id.")),
        ] = None,
        merge_ids: Annotated[
            list[PhotoId] | None,
            Field(description=("IDs of the people merged into the target.")),
        ] = None,
        merge_names: Annotated[
            list[Name] | None,
            Field(description=("Names of the people merged into it, case ignored.")),
        ] = None,
        name: Annotated[
            str | None, Field(description=("The name after the merge; default the target's."))
        ] = None,
        space: Annotated[str, Field(description=(SPACE))] = "personal",
    ) -> str:
        client = await rt.client()
        return await merge_people(
            client,
            target_id=target_id,
            target_name=target_name,
            merge_ids=merge_ids,
            merge_names=merge_names,
            name=name,
            space=space,
        )
