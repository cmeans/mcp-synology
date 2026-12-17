"""Tools that change files and folders on the NAS."""

from typing import TYPE_CHECKING, Annotated

from mcp.server.mcpserver import (
    Context,  # noqa: TC002 — runtime import needed for MCPServer context injection
)
from pydantic import Field

from mcp_synology.core.formatting import report_progress
from mcp_synology.modules.filestation.operations.copy_move import copy_files, move_files
from mcp_synology.modules.filestation.operations.create import create_folder
from mcp_synology.modules.filestation.operations.delete import delete_files
from mcp_synology.modules.filestation.operations.rename import rename
from mcp_synology.modules.filestation.operations.restore import restore_from_recycle_bin
from mcp_synology.modules.filestation.paths import (
    refuse_restore_into_a_bin,
    resolve_bin_items,
    resolve_paths,
)
from mcp_synology.modules.filestation.tasks.progress import ProgressCallback

if TYPE_CHECKING:
    from mcp_synology.modules.filestation.runtime import FileStationRuntime
    from mcp_synology.modules.registrar import ToolRegistrar


def _progress_cb(mcp_ctx: Context) -> ProgressCallback:
    """Forward a task's progress (with its message) to the client."""
    return lambda p, t, m: report_progress(mcp_ctx, p, t, m)


def register(rt: "FileStationRuntime", registrar: "ToolRegistrar") -> None:
    @registrar.tool("create_folder")
    async def tool_create_folder(
        paths: Annotated[
            list[str],
            Field(
                description=(
                    'Full paths of the folders to create (`["/video/TV Shows/New Show"]`).'
                )
            ),
        ],
        force_parent: Annotated[
            bool,
            Field(
                description=(
                    "Create missing parent folders too (default true); with `false`, each "
                    "parent must already exist."
                )
            ),
        ] = True,
    ) -> str:
        client = await rt.client()
        folders = await resolve_paths(
            client, rt.known_shares, "create_folder", "paths", paths, creates_parents=force_parent
        )
        result = await create_folder(client, paths=folders, force_parent=force_parent)
        return rt.reply(result)

    @registrar.tool("rename")
    async def tool_rename(
        path: Annotated[
            str,
            Field(description="The file or folder to rename (`/video/TV Shows/Severence`)."),
        ],
        new_name: Annotated[
            str,
            Field(
                description=(
                    "The new name only, not a path, `.` or `..` (`Severance`); no whitespace "
                    "at its ends, no invisible character where Unicode doesn't use one, no "
                    "control or direction-changing characters, and not `#recycle` at a "
                    "shared or home folder's top."
                )
            ),
        ],
    ) -> str:
        client = await rt.client()
        [target] = await resolve_paths(client, rt.known_shares, "rename", "path", [path])
        return rt.reply(await rename(client, path=target, new_name=new_name))

    @registrar.tool("copy_files")
    async def tool_copy_files(
        ctx: Context,
        paths: Annotated[
            list[str],
            Field(description="Files or folders to copy (`/video/Downloads/clip.mkv`)."),
        ],
        dest_folder: Annotated[
            str, Field(description="The existing folder to copy into (`/video/Archive`).")
        ],
        overwrite: Annotated[
            bool,
            Field(
                description=(
                    "Replace items already at the destination; a replaced file may not be in "
                    "the recycle bin (default false: they're skipped and listed)."
                )
            ),
        ] = False,
    ) -> str:
        client = await rt.client()
        sources = await resolve_paths(client, rt.known_shares, "copy_files", "paths", paths)
        [dest] = await resolve_paths(
            client, rt.known_shares, "copy_files", "dest_folder", [dest_folder]
        )
        # The landing checks run first thing in the operation, on the same lists (#684).
        return rt.reply(
            await copy_files(
                client,
                paths=sources,
                paths_arg=paths,
                dest_folder=dest,
                overwrite=overwrite,
                timeout=rt.copy_move_wait,
                records=rt.records,
                on_progress=_progress_cb(ctx),
            )
        )

    @registrar.tool("move_files")
    async def tool_move_files(
        ctx: Context,
        paths: Annotated[
            list[str],
            Field(description="Files or folders to move (`/video/Downloads/clip.mkv`)."),
        ],
        dest_folder: Annotated[
            str, Field(description="The existing folder to move into (`/video/Archive`).")
        ],
        overwrite: Annotated[
            bool,
            Field(
                description=(
                    "Replace items already at the destination; a replaced file may not be in "
                    "the recycle bin (default false: they're skipped and listed)."
                )
            ),
        ] = False,
    ) -> str:
        client = await rt.client()
        sources = await resolve_paths(client, rt.known_shares, "move_files", "paths", paths)
        [dest] = await resolve_paths(
            client, rt.known_shares, "move_files", "dest_folder", [dest_folder]
        )
        # The landing checks run first thing in the operation, on the same lists (#684).
        return rt.reply(
            await move_files(
                client,
                paths=sources,
                paths_arg=paths,
                dest_folder=dest,
                overwrite=overwrite,
                timeout=rt.copy_move_wait,
                records=rt.records,
                on_progress=_progress_cb(ctx),
            )
        )

    @registrar.tool("delete_files")
    async def tool_delete_files(
        ctx: Context,
        paths: Annotated[
            list[str],
            Field(
                description=(
                    "Exact paths of the files or folders to delete "
                    "(`/video/Downloads/old.mkv`); wildcards aren't expanded."
                )
            ),
        ],
        recursive: Annotated[
            bool,
            Field(
                description=(
                    "Delete a folder with everything in it (default true); with `false`, a "
                    "folder that isn't empty is refused and kept."
                )
            ),
        ] = True,
    ) -> str:
        client = await rt.client()
        targets = await resolve_paths(client, rt.known_shares, "delete_files", "paths", paths)
        return rt.reply(
            await delete_files(
                client,
                paths=targets,
                recursive=recursive,
                recycle_bin_status=rt.recycle_status,
                timeout=rt.delete_wait,
                records=rt.records,
                on_progress=_progress_cb(ctx),
            )
        )

    @registrar.tool("restore_from_recycle_bin")
    async def tool_restore_from_recycle_bin(
        ctx: Context,
        share: Annotated[
            str,
            Field(
                description=(
                    "The shared folder whose bin holds the items, as a name (`video`) or path "
                    "(`/video`)."
                )
            ),
        ],
        paths: Annotated[
            list[str],
            Field(
                description=(
                    "Items to restore, as paths in the bin the way list_recycle_bin shows them "
                    "(`Shows/Ep1.mkv`); full paths such as `/video/#recycle/Shows/Ep1.mkv` "
                    "work too."
                )
            ),
        ],
        dest_folder: Annotated[
            str | None,
            Field(
                description=(
                    "An existing folder to restore everything into, flat (default: each "
                    "item's original folder)."
                )
            ),
        ] = None,
        overwrite: Annotated[
            bool,
            Field(
                description=(
                    "Replace an item already at the destination; a replaced file may not be in "
                    "the recycle bin (default false: it's skipped and stays in the bin)."
                )
            ),
        ] = False,
    ) -> str:
        # The items are relative to the bin (or full paths into it), so the operation
        # resolves them on the checked share (`resolve_bin_items`, #510).
        client = await rt.client()
        [bin_share] = await resolve_paths(
            client, rt.known_shares, "restore_from_recycle_bin", "share", [share]
        )
        # Before any other request; the operation resolves them the same way.
        items = resolve_bin_items(bin_share, paths)
        dest = (
            (
                await resolve_paths(
                    client,
                    rt.known_shares,
                    "restore_from_recycle_bin",
                    "dest_folder",
                    [dest_folder],
                )
            )[0]
            if dest_folder
            else None
        )
        if dest is None:
            refuse_restore_into_a_bin(paths, items, bin_share.strip("/"))
        # The landing checks run first thing in the operation, each item to dest or back to
        # the folder it was deleted from (#684).
        return rt.reply(
            await restore_from_recycle_bin(
                client,
                share=bin_share,
                paths=paths,
                dest_folder=dest,
                overwrite=overwrite,
                timeout=rt.copy_move_wait,
                records=rt.records,
                on_progress=_progress_cb(ctx),
            )
        )
