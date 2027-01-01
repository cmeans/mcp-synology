"""The tools of ``containers/registries.py``."""

from typing import TYPE_CHECKING, Annotated

from pydantic import Field

from mcp_synology.modules.containers.registries import (
    add_image_registry,
    choose_image_registry,
    delete_image_registry,
    list_image_registries,
)
from mcp_synology.modules.params import NumberIsText

if TYPE_CHECKING:
    from mcp_synology.modules.registrar import ToolRegistrar
    from mcp_synology.modules.runtime import ModuleRuntime

RegistryName = Annotated[
    NumberIsText, Field(description="The registry's name, from list_image_registries.")
]


def register(rt: "ModuleRuntime[None]", registrar: "ToolRegistrar") -> None:
    @registrar.tool("list_image_registries")
    async def tool_list_image_registries() -> str:
        return await list_image_registries(await rt.client())

    @registrar.tool("add_image_registry")
    async def tool_add_image_registry(
        name: Annotated[NumberIsText, Field(description="A name for it, such as `Quay`.")],
        url: Annotated[
            str, Field(description="Its address, such as `https://quay.io`, without a login.")
        ],
        trust_self_signed: Annotated[
            bool,
            Field(description="Accept a certificate nobody vouches for. Only if the user asks."),
        ] = False,
    ) -> str:
        return await add_image_registry(await rt.client(), name, url, trust_self_signed)

    @registrar.tool("choose_image_registry")
    async def tool_choose_image_registry(registry: RegistryName) -> str:
        return await choose_image_registry(await rt.client(), registry)

    @registrar.tool("delete_image_registry")
    async def tool_delete_image_registry(registry: RegistryName) -> str:
        return await delete_image_registry(await rt.client(), registry)
