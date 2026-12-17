"""The tool that follows up on handed-off operations."""

from typing import TYPE_CHECKING, Annotated, Literal

from pydantic import Field

from mcp_synology.modules.filestation.tasks.file_task import file_task
from mcp_synology.modules.filestation.tasks.records import parse_handle

if TYPE_CHECKING:
    from mcp_synology.modules.filestation.runtime import FileStationRuntime
    from mcp_synology.modules.registrar import ToolRegistrar


def register(rt: "FileStationRuntime", registrar: "ToolRegistrar") -> None:
    @registrar.tool("file_task")
    async def tool_file_task(
        handle: Annotated[
            str | None,
            Field(
                description=(
                    "The handle from a delete/copy/move/restore reply. Omit it to list "
                    "running operations."
                )
            ),
        ] = None,
        action: Annotated[
            Literal["status", "stop"], Field(description="`status` (default) or `stop`.")
        ] = "status",
    ) -> str:
        client = await rt.client()
        result = await file_task(client, records=rt.records, handle=handle, action=action)
        if handle is None:
            return rt.reply(result, listed=True)
        # file_task has validated the handle by now.
        return rt.reply(result, skip=str(parse_handle(handle)))
