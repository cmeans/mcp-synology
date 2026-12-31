"""The tools of ``containers/projects.py``."""

from typing import TYPE_CHECKING, Annotated

from pydantic import Field

from mcp_synology.modules.containers.projects import get_container_project, list_container_projects
from mcp_synology.modules.params import NumberIsText

if TYPE_CHECKING:
    from mcp_synology.modules.registrar import ToolRegistrar
    from mcp_synology.modules.runtime import ModuleRuntime


def register(rt: "ModuleRuntime[None]", registrar: "ToolRegistrar") -> None:
    @registrar.tool("list_container_projects")
    async def tool_list_container_projects() -> str:
        return await list_container_projects(await rt.client())

    @registrar.tool("get_container_project")
    async def tool_get_container_project(
        project: Annotated[
            NumberIsText,
            Field(description="The project's name, as list_container_projects shows it."),
        ],
    ) -> str:
        return await get_container_project(await rt.client(), project)
