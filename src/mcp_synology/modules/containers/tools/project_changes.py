"""The tools of ``containers/project_changes.py``."""

from typing import TYPE_CHECKING, Annotated

from pydantic import Field

from mcp_synology.modules.containers.project_changes import (
    ProjectAction,
    build_container_project,
    control_compose_project,
    create_container_project,
    delete_container_project,
    edit_container_project,
)
from mcp_synology.modules.params import NumberIsText

if TYPE_CHECKING:
    from mcp_synology.modules.registrar import ToolRegistrar
    from mcp_synology.modules.runtime import ModuleRuntime

_Project = Annotated[
    NumberIsText, Field(description="The project's name, as list_container_projects shows it.")
]
_Build = Annotated[
    bool, Field(description="Build it right away. If false, build_container_project does it later.")
]


def register(rt: "ModuleRuntime[None]", registrar: "ToolRegistrar") -> None:
    @registrar.tool("control_compose_project")
    async def tool_control_compose_project(
        project: _Project,
        action: Annotated[ProjectAction, Field(description="`start`, `stop` or `restart` it.")],
    ) -> str:
        return await control_compose_project(await rt.client(), project, action)

    @registrar.tool("delete_container_project")
    async def tool_delete_container_project(project: _Project) -> str:
        return await delete_container_project(await rt.client(), project)

    @registrar.tool("create_container_project")
    async def tool_create_container_project(
        name: Annotated[
            NumberIsText,
            Field(description="Its name: letters a to z, digits, `-` and `_`, such as `shop`."),
        ],
        folder: Annotated[
            str,
            Field(
                description=(
                    "The NAS folder for the compose file, such as `/docker/shop`. It starts with "
                    "a shared folder, must exist, and can have one project. Paths in the file that "
                    "start with `./` are in it."
                )
            ),
        ],
        compose: Annotated[
            str | None,
            Field(
                description=(
                    "The compose file's whole text (YAML). Leave it out to use the file already in "
                    "the folder."
                )
            ),
        ] = None,
        replace_file: Annotated[
            bool,
            Field(
                description=(
                    "Write over a compose file already in the folder, which can't be undone: only "
                    "after the user agrees."
                )
            ),
        ] = False,
        build: _Build = True,
    ) -> str:
        return await create_container_project(
            await rt.client(), name, folder, compose, replace_file, build
        )

    @registrar.tool("edit_container_project")
    async def tool_edit_container_project(
        project: _Project,
        compose: Annotated[
            str, Field(description="The new compose file's whole text (YAML), not only the change.")
        ],
        build: _Build = True,
    ) -> str:
        return await edit_container_project(await rt.client(), project, compose, build)

    @registrar.tool("build_container_project")
    async def tool_build_container_project(
        project: _Project,
        remake: Annotated[
            bool, Field(description="Stop and delete its containers first, then make all again.")
        ] = False,
    ) -> str:
        return await build_container_project(await rt.client(), project, remake)
