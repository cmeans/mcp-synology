"""The tools of ``containers/images.py``."""

from typing import TYPE_CHECKING, Annotated

from pydantic import Field

from mcp_synology.modules.containers.images import (
    get_container_image,
    list_container_images,
    list_image_tags,
    search_image_registry,
)
from mcp_synology.modules.params import NumberIsText

if TYPE_CHECKING:
    from mcp_synology.modules.registrar import ToolRegistrar
    from mcp_synology.modules.runtime import ModuleRuntime


def register(rt: "ModuleRuntime[None]", registrar: "ToolRegistrar") -> None:
    @registrar.tool("list_container_images")
    async def tool_list_container_images() -> str:
        return await list_container_images(await rt.client())

    @registrar.tool("get_container_image")
    async def tool_get_container_image(
        image: Annotated[
            NumberIsText,
            Field(
                description=(
                    "The image as `repository:tag`, or its ID, as list_container_images shows them."
                )
            ),
        ],
    ) -> str:
        return await get_container_image(await rt.client(), image)

    @registrar.tool("search_image_registry")
    async def tool_search_image_registry(
        query: Annotated[NumberIsText, Field(description="Words to look for, such as `nginx`.")],
        limit: Annotated[int, Field(description="Show at most this many images (1–50).")] = 20,
    ) -> str:
        return await search_image_registry(await rt.client(), query, limit)

    @registrar.tool("list_image_tags")
    async def tool_list_image_tags(
        image: Annotated[
            NumberIsText,
            Field(
                description=(
                    "The image's name without a tag or registry address, such as `mariadb` or "
                    "`nginx/nginx-ingress`."
                )
            ),
        ],
        contains: Annotated[
            NumberIsText | None, Field(description="Only tags that hold this text.")
        ] = None,
        limit: Annotated[int, Field(description="Show at most this many tags (1–500).")] = 50,
    ) -> str:
        return await list_image_tags(await rt.client(), image, contains, limit)
