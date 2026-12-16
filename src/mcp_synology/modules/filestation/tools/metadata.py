"""Tools that tell about files and folders."""

from typing import TYPE_CHECKING, Annotated

from pydantic import Field

from mcp_synology.modules.filestation.metadata import get_dir_size, get_file_info
from mcp_synology.modules.filestation.paths import resolve_paths

if TYPE_CHECKING:
    from mcp_synology.modules.filestation.runtime import FileStationRuntime
    from mcp_synology.modules.registrar import ToolRegistrar


def register(rt: "FileStationRuntime", registrar: "ToolRegistrar") -> None:
    @registrar.tool("get_file_info")
    async def tool_get_file_info(
        paths: Annotated[
            list[str],
            Field(description="One or more full paths (`/video/Movies/Dune.mkv`)."),
        ],
        additional: Annotated[
            list[str] | None,
            Field(
                description=(
                    "Fields to fetch: `real_path`, `size`, `owner`, `time`, `perm`, `type` "
                    "(DSM's extension type) and `mount_point_type` (shown only for a mount "
                    "point). Default: the first five. Unknown values are rejected."
                )
            ),
        ] = None,
    ) -> str:
        client = await rt.client()
        resolved = await resolve_paths(client, rt.known_shares, "get_file_info", "paths", paths)
        return rt.reply(await get_file_info(client, paths=resolved, additional=additional))

    @registrar.tool("get_dir_size")
    async def tool_get_dir_size(
        path: Annotated[
            str,
            Field(description="The folder to measure (`/video/TV Shows`)."),
        ],
    ) -> str:
        client = await rt.client()
        [path] = await resolve_paths(client, rt.known_shares, "get_dir_size", "path", [path])
        result = await get_dir_size(client, path=path, timeout=rt.dir_size_timeout)
        return rt.reply(result)
