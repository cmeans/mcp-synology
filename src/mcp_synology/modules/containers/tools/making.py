"""The tools `allow_create` turns on: create_container and edit_container (#268)."""

from typing import TYPE_CHECKING, Annotated

from pydantic import Field

from mcp_synology.modules.containers.making import (
    Edit,
    Priority,
    Wanted,
    create_container,
    edit_container,
)
from mcp_synology.modules.containers.tools.params import ContainerName
from mcp_synology.modules.params import NumberIsText

if TYPE_CHECKING:
    from mcp_synology.modules.registrar import ToolRegistrar
    from mcp_synology.modules.runtime import ModuleRuntime

_MEMORY = "The most memory it may use, such as `512MiB` or `2GiB`; `0` for no limit."
_NEW_MEMORY = f"{_MEMORY} From DSM 7.2 on, a limit it has can be changed but not taken off."
_CPU = "Its share of the CPU when the NAS is busy."
_RESTART = "Start it again whenever it stops by itself, and after the NAS or Docker restarts."


def register(rt: "ModuleRuntime[None]", registrar: "ToolRegistrar") -> None:
    @registrar.tool("create_container")
    async def tool_create_container(
        image: Annotated[
            NumberIsText,
            Field(
                description=(
                    "An image on the NAS, as list_container_images shows it, with its tag: "
                    "`mariadb:11`."
                )
            ),
        ],
        name: Annotated[NumberIsText, Field(description="The new container's name.")],
        ports: Annotated[
            list[str] | None,
            Field(
                description=(
                    "Ports to open on the NAS, each as `<NAS port>:<container port>`, such as "
                    "`8080:80`; `/udp` after it for UDP. Without one, only other containers "
                    "reach it."
                )
            ),
        ] = None,
        volumes: Annotated[
            list[str] | None,
            Field(
                description=(
                    "NAS folders it may use, each as `<folder>:<path in the container>`, such "
                    "as `/docker/app:/config`; `:ro` after it for read only. The folder starts "
                    "with a shared folder and must exist. A name in place of the folder "
                    "(`appdata:/data`) is a volume Docker keeps."
                )
            ),
        ] = None,
        environment: Annotated[
            list[str] | None,
            Field(
                description=(
                    "Environment variables, each as `NAME=value`, with no line breaks. Which ones "
                    "an image takes is in its documentation."
                )
            ),
        ] = None,
        command: Annotated[
            list[str] | None,
            Field(
                description=(
                    "What to run instead of the image's own command, one item for each "
                    'argument: `["sh", "-c", "echo $HOME"]`, with no line breaks. Usually left out.'
                )
            ),
        ] = None,
        network: Annotated[
            NumberIsText,
            Field(
                description=(
                    "A network from list_container_networks. `host` gives it the NAS's own "
                    "network, with everything on it; `none` gives it none."
                )
            ),
        ] = "bridge",
        memory_limit: Annotated[NumberIsText, Field(description=_MEMORY)] = "0",
        cpu_priority: Annotated[Priority, Field(description=_CPU)] = "medium",
        auto_restart: Annotated[bool, Field(description=_RESTART)] = False,
        start: Annotated[bool, Field(description="Start it once it's made.")] = True,
    ) -> str:
        wanted = Wanted(
            image=image,
            name=name,
            command=command or (),
            environment=environment or (),
            ports=ports or (),
            volumes=volumes or (),
            network=network,
            memory_limit=memory_limit,
            cpu_priority=cpu_priority,
            auto_restart=auto_restart,
            start=start,
        )
        return await create_container(await rt.client(), wanted)

    @registrar.tool("edit_container")
    async def tool_edit_container(
        container: ContainerName,
        new_name: Annotated[NumberIsText | None, Field(description="Its new name.")] = None,
        memory_limit: Annotated[NumberIsText | None, Field(description=_NEW_MEMORY)] = None,
        cpu_priority: Annotated[Priority | None, Field(description=_CPU)] = None,
        auto_restart: Annotated[bool | None, Field(description=_RESTART)] = None,
    ) -> str:
        edit = Edit(new_name, memory_limit, cpu_priority, auto_restart)
        return await edit_container(await rt.client(), container, edit)
