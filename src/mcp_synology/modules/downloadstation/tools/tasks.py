"""Tools for download tasks."""

# No `from __future__ import annotations` here: a description names this config's allowed local
# folders, known only inside register(), so each Annotated[..., Field(description=...)] has to be
# built when its function is defined; the SDK reads it later, in registrar.serve().

from typing import TYPE_CHECKING, Annotated

from pydantic import Field

from mcp_synology.core.local_paths import roots_for_description
from mcp_synology.modules.downloadstation.tasks import (
    create_download,
    delete_download,
    edit_download,
    get_download_info,
    list_downloads,
    pause_download,
    resume_download,
)

if TYPE_CHECKING:
    from mcp_synology.modules.downloadstation import DownloadStationSettings
    from mcp_synology.modules.registrar import ToolRegistrar
    from mcp_synology.modules.runtime import ModuleRuntime


def register(rt: "ModuleRuntime[DownloadStationSettings]", registrar: "ToolRegistrar") -> None:
    @registrar.tool("list_downloads")
    async def tool_list_downloads(
        status_filter: Annotated[
            str,
            Field(
                description=(
                    "`all` (default), `downloading` (also waiting, finishing, hash "
                    "checking, waiting for a file host, or extracting), `finished` (also "
                    "seeding), `paused` or `error`."
                )
            ),
        ] = "all",
        sort_by: Annotated[
            str,
            Field(
                description=(
                    "`queue` (default: queue order, oldest first), `created` or "
                    "`completed` (both newest first; never-completed tasks last)."
                )
            ),
        ] = "queue",
        offset: Annotated[
            int,
            Field(description="Tasks to skip, 0 or more; the footer gives the next offset."),
        ] = 0,
        limit: Annotated[int, Field(description="Most tasks to return, 1 or more.")] = 25,
    ) -> str:
        client = await rt.client()
        return await list_downloads(
            client,
            status_filter=status_filter,
            sort_by=sort_by,
            offset=offset,
            limit=limit,
        )

    @registrar.tool("get_download_info")
    async def tool_get_download_info(
        task_ids: Annotated[
            list[str],
            Field(description="IDs of the tasks (`dbid_…`), one or more, from list_downloads."),
        ],
    ) -> str:
        client = await rt.client()
        return await get_download_info(client, task_ids=task_ids)

    @registrar.tool("create_download")
    async def tool_create_download(
        uri: Annotated[
            str | None,
            Field(
                description=(
                    "One or more source URIs, comma-separated: HTTP, HTTPS, FTP, magnet "
                    "and others. Give each its scheme: a comma starts another URI only "
                    "when a scheme (`https://`, `magnet:`) follows it, so commas inside a "
                    "URI are kept. Pass this or `torrent_file_path`, not both."
                )
            ),
        ] = None,
        torrent_file_path: Annotated[
            str | None,
            Field(
                description=(
                    "Path on this machine to a `.torrent` or `.nzb` file, inside "
                    f"{roots_for_description(rt.local_roots)}, or below it. Pass this or `uri`, "
                    "not both."
                )
            ),
        ] = None,
        destination: Annotated[
            str | None,
            Field(
                description=(
                    "Existing folder to download into, share-relative "
                    "(`video/Torrents`). Omit it to use your default destination."
                )
            ),
        ] = None,
        username: Annotated[
            str | None,
            Field(description="User name for a protected `uri`; not for torrent files."),
        ] = None,
        password: Annotated[
            str | None,
            Field(description="Password for a protected `uri`; not for torrent files."),
        ] = None,
    ) -> str:
        client = await rt.client()
        return await create_download(
            client,
            uri=uri,
            torrent_file_path=torrent_file_path,
            destination=destination,
            username=username,
            password=password,
            local_roots=rt.local_roots,
            nas_host=rt.nas_host,
            allow_local_addresses=rt.settings.allow_local_addresses,
        )

    @registrar.tool("delete_download")
    async def tool_delete_download(
        task_ids: Annotated[
            list[str], Field(description="IDs of the tasks to remove, from list_downloads.")
        ],
        force_complete: Annotated[
            bool,
            Field(
                description=(
                    "Ask DSM to keep an unfinished task's partial file instead of "
                    "discarding it (DSM may discard it anyway). Leave false (default) "
                    "for finished tasks: DSM refuses them with it."
                )
            ),
        ] = False,
    ) -> str:
        client = await rt.client()
        return await delete_download(
            client,
            task_ids=task_ids,
            force_complete=force_complete,
        )

    @registrar.tool("pause_download")
    async def tool_pause_download(
        task_ids: Annotated[
            list[str], Field(description="IDs of the tasks to pause, from list_downloads.")
        ],
    ) -> str:
        client = await rt.client()
        return await pause_download(client, task_ids=task_ids)

    @registrar.tool("resume_download")
    async def tool_resume_download(
        task_ids: Annotated[
            list[str],
            Field(description="IDs of the paused tasks to resume, from list_downloads."),
        ],
    ) -> str:
        client = await rt.client()
        return await resume_download(client, task_ids=task_ids)

    @registrar.tool("edit_download")
    async def tool_edit_download(
        task_ids: Annotated[
            list[str], Field(description="IDs of the tasks to change, from list_downloads.")
        ],
        destination: Annotated[
            str | None,
            Field(
                description=(
                    "New destination folder, share-relative (`video/Torrents`); it must "
                    "already exist. The only editable field, so a call needs it."
                )
            ),
        ] = None,
    ) -> str:
        client = await rt.client()
        return await edit_download(client, task_ids=task_ids, destination=destination)
