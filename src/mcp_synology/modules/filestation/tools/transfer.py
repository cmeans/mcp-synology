"""Tools that copy a file to or from this machine."""

# No `from __future__ import annotations` here: a description names this config's allowed local
# folders, known only inside register(), so each Annotated[..., Field(description=...)] has to be
# built when its function is defined; the SDK reads it later, in registrar.serve().

from typing import TYPE_CHECKING, Annotated

from mcp.server.mcpserver import (
    Context,  # noqa: TC002 — runtime import needed for MCPServer context injection
)
from pydantic import Field

from mcp_synology.core.errors import ErrorCode
from mcp_synology.core.formatting import error_response, report_progress
from mcp_synology.core.local_paths import roots_for_description
from mcp_synology.modules.filestation.paths import resolve_paths
from mcp_synology.modules.filestation.transfer import download_file, upload_file

if TYPE_CHECKING:
    from mcp_synology.modules.filestation.runtime import FileStationRuntime
    from mcp_synology.modules.registrar import ToolRegistrar


def register(rt: "FileStationRuntime", registrar: "ToolRegistrar") -> None:
    local_folders = roots_for_description(rt.local_roots)

    @registrar.tool("download_file")
    async def tool_download_file(
        ctx: Context,
        path: Annotated[
            str,
            Field(description="The NAS file or folder (`/video/Movies/Dune.mkv`)."),
        ],
        dest_folder: Annotated[
            str | None,
            Field(
                description=(
                    f"Local folder to save into: {local_folders}, or a folder below it. "
                    "Optional when a default download folder is configured."
                )
            ),
        ] = None,
        filename: Annotated[
            str | None,
            Field(
                description=(
                    "Name to save as, a plain file name with no folders (default: the NAS "
                    "name, or `<folder>.zip` for a folder)."
                )
            ),
        ] = None,
        overwrite: Annotated[
            bool,
            Field(
                description=(
                    "Replace a local file of the same name (default false: the call fails and "
                    "the local file is kept)."
                )
            ),
        ] = False,
    ) -> str:
        effective_dest = dest_folder or rt.default_download_dir
        if not effective_dest:
            # A structured error, so a client checking isError doesn't read it as success
            # (#194).
            error_response(
                ErrorCode.INVALID_PARAMETER,
                "Download failed: No destination folder specified and no "
                "default_download_dir configured.",
                retryable=False,
                param="dest_folder",
                suggestion=(
                    "Provide dest_folder (a local folder), or set default_download_dir "
                    "in filestation module settings."
                ),
            )

        client = await rt.client()
        [path] = await resolve_paths(client, rt.known_shares, "download_file", "path", [path])

        async def _progress(current: int, total: int | None) -> None:
            await report_progress(ctx, float(current), float(total) if total else None)

        return rt.reply(
            await download_file(
                client,
                path=path,
                dest_folder=effective_dest,
                filename=filename,
                overwrite=overwrite,
                timeout=rt.download_timeout,
                progress_callback=_progress,
                allowed_roots=rt.local_roots,
            )
        )

    # WRITE tools

    @registrar.tool("upload_file")
    async def tool_upload_file(
        ctx: Context,
        local_path: Annotated[
            str,
            Field(description=(f"The file on this machine, inside {local_folders}, or below it.")),
        ],
        dest_folder: Annotated[
            str | None,
            Field(
                description=(
                    "NAS folder to upload into (`/video/Uploads`). Optional when a default "
                    "upload folder is configured."
                )
            ),
        ] = None,
        filename: Annotated[
            str | None,
            Field(
                description="Name for the file on the NAS, not a path (default: the local "
                "file's name); no whitespace at its ends, no invisible character where "
                "Unicode doesn't use one, no control or direction-changing characters, and "
                "not `#recycle` at a shared or home folder's top."
            ),
        ] = None,
        overwrite: Annotated[
            bool,
            Field(
                description=(
                    "Replace a NAS file of the same name (default false: the call fails and "
                    "the NAS file is kept)."
                )
            ),
        ] = False,
        create_parents: Annotated[
            bool,
            Field(
                description=(
                    "Create `dest_folder` and any missing folders above it (default true); "
                    "with `false`, `dest_folder` must already exist."
                )
            ),
        ] = True,
    ) -> str:
        effective_dest = dest_folder or rt.settings.default_upload_dir
        if not effective_dest:
            # Structured, like every other refusal from this tool (#194).
            error_response(
                ErrorCode.INVALID_PARAMETER,
                "Upload failed: No NAS destination folder specified and no "
                "default_upload_dir configured.",
                retryable=False,
                param="dest_folder",
                suggestion=(
                    "Provide dest_folder (a NAS folder such as /video), or set "
                    "default_upload_dir in filestation module settings."
                ),
            )

        client = await rt.client()
        # Name the setting when the path came from it, not an argument the caller
        # never passed (QA round 1 on #470).
        [upload_dest] = await resolve_paths(
            client,
            rt.known_shares,
            "upload_file",
            "dest_folder",
            [effective_dest],
            error_param="dest_folder" if dest_folder else "default_upload_dir",
            suggestion=None
            if dest_folder
            else "Fix default_upload_dir in the filestation settings, or pass dest_folder.",
            creates_parents=create_parents,
        )

        async def _progress(current: int, total: int | None) -> None:
            await report_progress(ctx, float(current), float(total) if total else None)

        return rt.reply(
            await upload_file(
                client,
                local_path=local_path,
                dest_folder=upload_dest,
                filename=filename,
                overwrite=overwrite,
                create_parents=create_parents,
                timeout=rt.upload_timeout,
                progress_callback=_progress,
                allowed_roots=rt.local_roots,
            )
        )
