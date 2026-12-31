"""The tools of ``containers/logs.py``."""

from typing import TYPE_CHECKING, Annotated

from pydantic import Field

from mcp_synology.modules.containers.logs import Stream, get_container_log, list_container_events
from mcp_synology.modules.containers.tools.params import ContainerName
from mcp_synology.modules.params import NumberIsText

if TYPE_CHECKING:
    from mcp_synology.modules.registrar import ToolRegistrar
    from mcp_synology.modules.runtime import ModuleRuntime


def register(rt: "ModuleRuntime[None]", registrar: "ToolRegistrar") -> None:
    @registrar.tool("get_container_log")
    async def tool_get_container_log(
        container: ContainerName,
        contains: Annotated[
            NumberIsText | None,
            Field(
                description=(
                    "Only lines that hold this text, in any case for A to Z but not for other "
                    "letters (é, Ж); in it `%` stands for any text and `_` for any one "
                    "character. Not on DSM 7.1."
                )
            ),
        ] = None,
        stream: Annotated[
            Stream,
            Field(
                description=(
                    "Only what it wrote to `stdout`, or to `stderr`, where many programs write "
                    "errors. Not on DSM 7.1."
                )
            ),
        ] = "all",
        offset: Annotated[
            int, Field(description="Skip this many of the newest lines, to see older ones.")
        ] = 0,
        limit: Annotated[int, Field(description="Show at most this many lines (1–500).")] = 100,
    ) -> str:
        client = await rt.client()
        return await get_container_log(client, container, contains, stream, offset, limit)

    @registrar.tool("list_container_events")
    async def tool_list_container_events(
        contains: Annotated[
            NumberIsText | None,
            Field(description="Only events that hold this text, such as a container's name."),
        ] = None,
        offset: Annotated[int, Field(description="Skip this many events.")] = 0,
        limit: Annotated[int, Field(description="Show at most this many events (1–500).")] = 50,
    ) -> str:
        return await list_container_events(await rt.client(), contains, offset, limit)
