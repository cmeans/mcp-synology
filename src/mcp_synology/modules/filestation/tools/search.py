"""The search tool."""

from typing import TYPE_CHECKING, Annotated

from pydantic import Field

from mcp_synology.modules.filestation.paths import resolve_paths
from mcp_synology.modules.filestation.search import search_files
from mcp_synology.modules.params import DATE_IS_UTC, NO_ZONE_MEANS_UTC, ZONED_EXAMPLE

if TYPE_CHECKING:
    from mcp_synology.modules.filestation.runtime import FileStationRuntime
    from mcp_synology.modules.registrar import ToolRegistrar


def register(rt: "FileStationRuntime", registrar: "ToolRegistrar") -> None:
    @registrar.tool("search_files")
    async def tool_search_files(
        folder_path: Annotated[
            str,
            Field(description="The folder to search (`/video`)."),
        ],
        pattern: Annotated[
            str | None,
            Field(
                description=(
                    "Name to look for: a bare word matches anywhere in the name (`Severance` "
                    "finds `Severance.S02E10.mkv`); with `*` or `?` it's a wildcard pattern. "
                    '`*.mkv` is treated as `extension="mkv"`.'
                )
            ),
        ] = None,
        extension: Annotated[
            str | None, Field(description="File extension, without the dot (`mkv`).")
        ] = None,
        filetype: Annotated[
            str, Field(description="`all` (default: files and folders), `file` or `dir`.")
        ] = "all",
        size_from: Annotated[
            str | None,
            Field(
                description=("Smallest size to match, in bytes or with a unit (`500MiB`, `2GiB`).")
            ),
        ] = None,
        size_to: Annotated[
            str | None,
            Field(description="Largest size to match, in the same format as `size_from`."),
        ] = None,
        mtime_from: Annotated[
            str | None,
            Field(
                description=(
                    f"Modified at or after this time: ISO 8601 (`{ZONED_EXAMPLE}`), a "
                    f"date (`2026-04-01`, its start, UTC: {DATE_IS_UTC}) or Unix epoch seconds. "
                    f"{NO_ZONE_MEANS_UTC}"
                )
            ),
        ] = None,
        mtime_to: Annotated[
            str | None,
            Field(
                description=(
                    "Modified before this time (a file modified at exactly this time doesn't "
                    "match), in the same formats and zones as `mtime_from`."
                )
            ),
        ] = None,
        exclude_pattern: Annotated[
            str | None,
            Field(
                description=(
                    "Wildcard pattern for names to leave out (`*.torrent`), case-insensitive. "
                    "Only `*` and `?` are wildcards: a bare word (`sample`) matches only that "
                    "exact name, unlike `pattern`, and `[...]` and commas match themselves "
                    "(`*.nfo,*.txt` is one pattern). Applied to the results DSM returns, so "
                    "a reply can hold fewer than `limit`."
                )
            ),
        ] = None,
        recursive: Annotated[
            bool,
            Field(
                description=(
                    "Search subfolders too (default true); `false` searches only `folder_path` "
                    "itself."
                )
            ),
        ] = True,
        limit: Annotated[
            int,
            Field(description="Most results to return; the reply says when there are more."),
        ] = 500,
    ) -> str:
        client = await rt.client()
        [folder_path] = await resolve_paths(
            client, rt.known_shares, "search_files", "folder_path", [folder_path]
        )
        return rt.reply(
            await search_files(
                client,
                folder_path=folder_path,
                pattern=pattern,
                extension=extension,
                filetype=filetype,
                size_from=size_from,
                size_to=size_to,
                mtime_from=mtime_from,
                mtime_to=mtime_to,
                exclude_pattern=exclude_pattern,
                recursive=recursive,
                limit=limit,
                file_type_indicator=rt.settings.file_type_indicator,
                timeout=rt.search_timeout,
                poll_interval=rt.settings.search_poll_interval,
            )
        )
