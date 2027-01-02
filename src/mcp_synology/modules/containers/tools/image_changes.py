"""The tools of ``containers/image_changes.py`` and ``image_updates.py``."""

from typing import TYPE_CHECKING, Annotated

from pydantic import Field

from mcp_synology.modules.containers.image_changes import (
    delete_container_image,
    delete_unused_images,
    export_container_image,
    import_container_image,
)
from mcp_synology.modules.containers.image_updates import update_container_image
from mcp_synology.modules.params import NumberIsText

if TYPE_CHECKING:
    from mcp_synology.modules.registrar import ToolRegistrar
    from mcp_synology.modules.runtime import ModuleRuntime

ImageName = Annotated[
    NumberIsText,
    Field(description="The image as `repository:tag`, as list_container_images shows it."),
]


def register(rt: "ModuleRuntime[None]", registrar: "ToolRegistrar") -> None:
    @registrar.tool("update_container_image")
    async def tool_update_container_image(image: ImageName) -> str:
        return await update_container_image(await rt.client(), image)

    @registrar.tool("delete_container_image")
    async def tool_delete_container_image(
        image: Annotated[
            NumberIsText,
            Field(description="The image as `repository:tag`, or the ID of one without a tag."),
        ],
    ) -> str:
        return await delete_container_image(await rt.client(), image)

    @registrar.tool("delete_unused_images")
    async def tool_delete_unused_images() -> str:
        return await delete_unused_images(await rt.client())

    @registrar.tool("export_container_image")
    async def tool_export_container_image(
        image: ImageName,
        folder: Annotated[
            str, Field(description="The NAS folder for the file, such as `/docker/images`.")
        ],
    ) -> str:
        return await export_container_image(await rt.client(), image, folder)

    @registrar.tool("import_container_image")
    async def tool_import_container_image(
        file: Annotated[
            str, Field(description="The file on the NAS, such as `/docker/images/app.tar`.")
        ],
    ) -> str:
        return await import_container_image(await rt.client(), file)
