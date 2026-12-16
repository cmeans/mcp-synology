"""Tools that run as tasks on the NAS, and the one that follows up on them."""

from typing import TYPE_CHECKING, Annotated, Any

from pydantic import Field

from mcp_synology.modules.photos.tasks import (
    copy_or_move,
    delete_photo_folders,
    delete_photos,
    photo_task,
)
from mcp_synology.modules.photos.tools.params import ITEM_IDS, SPACE, FolderPath, PhotoId

if TYPE_CHECKING:
    from mcp_synology.modules.photos import PhotosSettings
    from mcp_synology.modules.registrar import ToolRegistrar
    from mcp_synology.modules.runtime import ModuleRuntime


def register(rt: "ModuleRuntime[PhotosSettings]", registrar: "ToolRegistrar") -> None:
    for operation in ("copy", "move"):
        name = f"{operation}_photos"

        def _make(operation: str) -> Any:
            async def tool_copy_or_move(
                destination_id: Annotated[
                    PhotoId | None,
                    Field(description=("The existing target folder's ID, in `dest_space`.")),
                ] = None,
                destination_path: Annotated[
                    FolderPath | None,
                    Field(description=("Or its path, such as `/Trips`; not with destination_id.")),
                ] = None,
                ids: Annotated[
                    list[PhotoId] | None,
                    Field(
                        description=(
                            "Item IDs from list_photos, in `space`, at most 1,000. Pass `ids`, "
                            "`folder_ids` / `folder_paths`, or both."
                        )
                    ),
                ] = None,
                folder_ids: Annotated[
                    list[PhotoId] | None,
                    Field(
                        description=(
                            "IDs of folders, with everything in them; not the space root. At "
                            "most 1,000 in all."
                        )
                    ),
                ] = None,
                folder_paths: Annotated[
                    list[FolderPath] | None,
                    Field(description=("Paths of folders, such as `/Trips`.")),
                ] = None,
                space: Annotated[
                    str,
                    Field(
                        description=(
                            "Source space: `personal` (default) or `shared` (Shared Space)."
                        )
                    ),
                ] = "personal",
                dest_space: Annotated[
                    str | None,
                    Field(
                        description=(
                            "Space of the destination, if not `space`: `personal` or `shared`."
                        )
                    ),
                ] = None,
                on_conflict: Annotated[
                    str,
                    Field(
                        description=(
                            "A file with that name already at the destination: `skip` (default) or "
                            "`overwrite` (replaces it)."
                        )
                    ),
                ] = "skip",
            ) -> str:
                client = await rt.client()
                return await copy_or_move(
                    client,
                    operation=operation,
                    ids=ids,
                    folder_ids=folder_ids,
                    folder_paths=folder_paths,
                    destination_id=destination_id,
                    destination_path=destination_path,
                    space=space,
                    dest_space=dest_space,
                    on_conflict=on_conflict,
                    timeout=rt.settings.task_timeout,
                )

            return tool_copy_or_move

        registrar.tool(name)(_make(operation))

    @registrar.tool("photo_task")
    async def tool_photo_task(
        handle: Annotated[
            str | None,
            Field(
                description=(
                    "The handle a reply gave, such as `photos:14`; omit to list the tasks."
                )
            ),
        ] = None,
        action: Annotated[
            str,
            Field(
                description=(
                    "`status` (default; progress, or the task list), `stop` (needs `handle`; "
                    "what's done stays done) or `clear` (removes every finished task from the "
                    "list)."
                )
            ),
        ] = "status",
    ) -> str:
        client = await rt.client()
        return await photo_task(client, handle=handle, action=action)

    @registrar.tool("delete_photos")
    async def tool_delete_photos(
        ids: Annotated[list[PhotoId], Field(description=(ITEM_IDS))],
        space: Annotated[str, Field(description=(SPACE))] = "personal",
    ) -> str:
        client = await rt.client()
        return await delete_photos(client, ids=ids, space=space, timeout=rt.settings.task_timeout)

    @registrar.tool("delete_photo_folders")
    async def tool_delete_photo_folders(
        folder_ids: Annotated[
            list[PhotoId] | None,
            Field(
                description=(
                    "IDs of the folders (list_photo_collections type=folder); not the space "
                    "root; at most 1,000 in all."
                )
            ),
        ] = None,
        folder_paths: Annotated[
            list[FolderPath] | None,
            Field(description=("Paths of the folders, such as `/Trips/2024`.")),
        ] = None,
        space: Annotated[str, Field(description=(SPACE))] = "personal",
    ) -> str:
        client = await rt.client()
        return await delete_photo_folders(
            client,
            folder_ids=folder_ids,
            folder_paths=folder_paths,
            space=space,
            timeout=rt.settings.task_timeout,
        )
