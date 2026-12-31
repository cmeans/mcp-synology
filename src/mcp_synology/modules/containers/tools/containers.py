"""The tools of ``containers/containers.py``."""

from typing import TYPE_CHECKING, Annotated

from pydantic import Field

from mcp_synology.modules.containers.containers import Show, get_container, list_containers
from mcp_synology.modules.containers.tools.params import ContainerName

if TYPE_CHECKING:
    from mcp_synology.modules.registrar import ToolRegistrar
    from mcp_synology.modules.runtime import ModuleRuntime


def register(rt: "ModuleRuntime[None]", registrar: "ToolRegistrar") -> None:
    @registrar.tool("list_containers")
    async def tool_list_containers(
        show: Annotated[
            Show,
            Field(
                description=(
                    "`all`, only `running`, or only those that are stopped, paused or "
                    "restarting (`not_running`)."
                )
            ),
        ] = "all",
    ) -> str:
        return await list_containers(await rt.client(), show)

    @registrar.tool("get_container")
    async def tool_get_container(container: ContainerName) -> str:
        return await get_container(await rt.client(), container)
