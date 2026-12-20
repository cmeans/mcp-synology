"""Tools that list shared folders, folders and recycle bins."""

from typing import TYPE_CHECKING, Annotated

from pydantic import Field

from mcp_synology.modules.filestation.listing import list_files, list_recycle_bin, list_shares
from mcp_synology.modules.filestation.paths import resolve_paths

if TYPE_CHECKING:
    from mcp_synology.modules.filestation.runtime import FileStationRuntime
    from mcp_synology.modules.registrar import ToolRegistrar


def register(rt: "FileStationRuntime", registrar: "ToolRegistrar") -> None:
    @registrar.tool("list_shares")
    async def tool_list_shares(
        sort_by: Annotated[
            str,
            Field(
                description=(
                    "`name` (default), `user` (the owner), `mtime` (modified) or `crtime` "
                    "(created)."
                )
            ),
        ] = "name",
        sort_direction: Annotated[str, Field(description="`asc` (default) or `desc`.")] = "asc",
    ) -> str:
        client = await rt.client()
        return rt.reply(
            await list_shares(
                client,
                sort_by=sort_by,
                sort_direction=sort_direction,
                recycle_bin_status=rt.recycle_status,
                hostname=rt.display_name,
                file_type_indicator=rt.settings.file_type_indicator,
            )
        )

    @registrar.tool("list_files")
    async def tool_list_files(
        path: Annotated[
            str,
            Field(description="The folder to list (`/video/TV Shows`)."),
        ],
        pattern: Annotated[
            str | None,
            Field(
                description=(
                    "Name filter, case-insensitive: a bare word matches anywhere in the name; "
                    "with `*` or `?` the whole name must match (`*.mkv`); commas separate "
                    "alternatives (`*.mkv,*.mp4`)."
                )
            ),
        ] = None,
        filetype: Annotated[str, Field(description="`all` (default), `file` or `dir`.")] = "all",
        sort_by: Annotated[
            str,
            Field(
                description=(
                    "`name` (default), `size`, `mtime` (modified), `crtime` (created), `atime` "
                    "(accessed), `ctime` (changed), `user` (the owner) or `type`."
                )
            ),
        ] = "name",
        sort_direction: Annotated[str, Field(description="`asc` (default) or `desc`.")] = "asc",
        offset: Annotated[
            int,
            Field(description="Items to skip; a reply with more says which offset is next."),
        ] = 0,
        limit: Annotated[
            int, Field(description="Most items to return; `0` returns them all.")
        ] = 200,
    ) -> str:
        client = await rt.client()
        [path] = await resolve_paths(client, rt.known_shares, "list_files", "path", [path])
        return rt.reply(
            await list_files(
                client,
                path=path,
                pattern=pattern,
                filetype=filetype,
                sort_by=sort_by,
                sort_direction=sort_direction,
                offset=offset,
                limit=limit,
                hide_recycle=rt.settings.hide_recycle_in_listings,
                file_type_indicator=rt.settings.file_type_indicator,
            )
        )

    @registrar.tool("list_recycle_bin")
    async def tool_list_recycle_bin(
        share: Annotated[
            str,
            Field(
                description=(
                    "The shared folder whose bin to list, as a name (`video`) or path "
                    "(`/video`). Your own home folder's bin is `home`."
                )
            ),
        ],
        pattern: Annotated[
            str | None,
            Field(
                description=(
                    "Name filter, as in list_files (case-insensitive; `*` and `?`; a bare "
                    "word matches anywhere), applied across the bin, subfolders included "
                    "(up to 200 folders and 5,000 items; the reply says when it stops early)."
                )
            ),
        ] = None,
        sort_by: Annotated[
            str,
            Field(
                description=(
                    "`mtime` (default: the file's own modified time), `ctime` (closest to "
                    "when it was deleted), `name`, `size`, `crtime` or `atime`."
                )
            ),
        ] = "mtime",
        sort_direction: Annotated[str, Field(description="`desc` (default) or `asc`.")] = "desc",
        limit: Annotated[
            int, Field(description="Most items to return; `0` returns them all.")
        ] = 100,
        offset: Annotated[
            int,
            Field(description="Items to skip; a reply with more says which offset is next."),
        ] = 0,
    ) -> str:
        client = await rt.client()
        [share] = await resolve_paths(client, rt.known_shares, "list_recycle_bin", "share", [share])
        return rt.reply(
            await list_recycle_bin(
                client,
                share=share,
                pattern=pattern,
                sort_by=sort_by,
                sort_direction=sort_direction,
                limit=limit,
                offset=offset,
                file_type_indicator=rt.settings.file_type_indicator,
                recycle_bin_status=rt.recycle_status,
            )
        )
