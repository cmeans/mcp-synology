"""Tools for albums and sharing links."""

from typing import TYPE_CHECKING, Annotated, Any

from pydantic import Field

from mcp_synology.modules.photos.albums import delete_photo_albums, photo_album, photo_share_link
from mcp_synology.modules.photos.tools.params import ALBUM_ID, ALBUM_NAME, EXPIRES, Name, PhotoId

if TYPE_CHECKING:
    from mcp_synology.modules.photos import PhotosSettings
    from mcp_synology.modules.registrar import ToolRegistrar
    from mcp_synology.modules.runtime import ModuleRuntime


def register(rt: "ModuleRuntime[PhotosSettings]", registrar: "ToolRegistrar") -> None:
    @registrar.tool("photo_album")
    async def tool_photo_album(
        action: Annotated[
            str,
            Field(
                description=(
                    "`create` (`name`, optional `ids`), `create_smart` (`name`, `condition`), "
                    "`rename` (`name`), `add` / `remove` (`ids`; normal albums), `set_cover` "
                    "(one id in `ids`), `copy` (a normal album, into a new one named `name`) "
                    "or `set_condition` (replaces a smart album's)."
                )
            ),
        ],
        album_id: Annotated[
            PhotoId | None,
            Field(description=(f"The album to change; not for creates. {ALBUM_ID}")),
        ] = None,
        album_name: Annotated[Name | None, Field(description=(ALBUM_NAME))] = None,
        name: Annotated[
            str | None,
            Field(description=("Album name for `create`, `create_smart`, `rename` and `copy`.")),
        ] = None,
        ids: Annotated[
            list[PhotoId] | None,
            Field(
                description=(
                    "Personal space item IDs from list_photos, at most 1,000; exactly one "
                    "for `set_cover`."
                )
            ),
        ] = None,
        condition: Annotated[
            dict[str, Any] | None,
            Field(
                description=(
                    "At least one of `folder_ids`, `folder_paths`, `person_ids`, "
                    "`person_names`, `tags` (names), `places` (place IDs), `start_date` / "
                    "`end_date` "
                    "(`YYYY-MM-DD`), `type` (`all`, `photo`, `video`), `ratings` (list of "
                    "0-5), `keywords`; `people_match` (for both person keys), `tags_match`, "
                    "`keywords_match`: `any` (default) or `all`. "
                    'Example: `{"tags": ["beach"], "start_date": "2024-01-01"}`.'
                )
            ),
        ] = None,
    ) -> str:
        client = await rt.client()
        return await photo_album(
            client,
            action=action,
            album_id=album_id,
            album_name=album_name,
            name=name,
            ids=ids,
            condition=condition,
        )

    @registrar.tool("photo_share_link")
    async def tool_photo_share_link(
        action: Annotated[
            str,
            Field(
                description=(
                    "`share` (turns the link on, public access `none` unless given; returns "
                    "the link), `update` (an album already shared) or `stop` (turns it off; "
                    "no settings)."
                )
            ),
        ],
        album_id: Annotated[PhotoId | None, Field(description=(ALBUM_ID))] = None,
        album_name: Annotated[Name | None, Field(description=(ALBUM_NAME))] = None,
        public: Annotated[
            str | None,
            Field(
                description=(
                    "What anyone with the link can do: `none` (invited members only), `view` "
                    "or `download`. `none` also clears the password and expiry."
                )
            ),
        ] = None,
        password: Annotated[
            str | None,
            Field(
                description=('Link password; `""` removes it. Needs public `view` or `download`.')
            ),
        ] = None,
        expires: Annotated[
            str | None,
            Field(
                description=(
                    f"Link expiry: {EXPIRES}. Except `never`, needs public `view` or `download`."
                )
            ),
        ] = None,
        members: Annotated[
            list[dict[str, Any]] | None,
            Field(
                description=(
                    'DSM users or groups, each `{"name": ..., "type": "user" (default) or '
                    '"group", "role": "view" (default), "download", "upload" or "none" '
                    "(removes)}`."
                )
            ),
        ] = None,
    ) -> str:
        client = await rt.client()
        return await photo_share_link(
            client,
            action=action,
            album_id=album_id,
            album_name=album_name,
            public=public,
            password=password,
            expires=expires,
            members=members,
        )

    @registrar.tool("delete_photo_albums")
    async def tool_delete_photo_albums(
        album_ids: Annotated[
            list[PhotoId] | None,
            Field(description=("Album IDs (list_photo_collections type=album).")),
        ] = None,
        album_names: Annotated[
            list[Name] | None,
            Field(
                description=(
                    "Album names, case ignored; a name several albums share deletes nothing."
                )
            ),
        ] = None,
    ) -> str:
        client = await rt.client()
        return await delete_photo_albums(client, album_ids=album_ids, album_names=album_names)
