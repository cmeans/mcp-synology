"""The container module's WRITE tools (#268)."""

from typing import TYPE_CHECKING, Annotated

from pydantic import Field

from mcp_synology.modules.containers.control import Action, control_container, delete_container
from mcp_synology.modules.containers.pulling import pull_container_image
from mcp_synology.modules.containers.tools.params import ContainerName
from mcp_synology.modules.params import NumberIsText

if TYPE_CHECKING:
    from mcp_synology.modules.registrar import ToolRegistrar
    from mcp_synology.modules.runtime import ModuleRuntime


def register(rt: "ModuleRuntime[None]", registrar: "ToolRegistrar") -> None:
    @registrar.tool("control_container")
    async def tool_control_container(
        container: ContainerName,
        action: Annotated[Action, Field(description="`start`, `stop` or `restart` it.")],
    ) -> str:
        return await control_container(await rt.client(), container, action)

    @registrar.tool("delete_container")
    async def tool_delete_container(
        container: ContainerName,
        delete_volumes: Annotated[
            bool,
            Field(
                description=(
                    "Also delete its volumes without a name, and the data in them. Pass true only "
                    "once the user has agreed to lose the ones a first call named."
                )
            ),
        ] = False,
    ) -> str:
        return await delete_container(await rt.client(), container, delete_volumes)

    @registrar.tool("pull_container_image")
    async def tool_pull_container_image(
        image: Annotated[
            NumberIsText,
            Field(
                description=(
                    "The image's name without a tag, such as `mariadb` or `linuxserver/plex`. For "
                    "another registry, put its host first: `ghcr.io/linuxserver/plex`."
                )
            ),
        ],
        tag: Annotated[NumberIsText, Field(description="The version to download.")] = "latest",
    ) -> str:
        return await pull_container_image(await rt.client(), image, tag)
