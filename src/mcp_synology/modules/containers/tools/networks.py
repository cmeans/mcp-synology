"""The tools of ``containers/networks.py`` and ``containers/network_changes.py``."""

from typing import TYPE_CHECKING, Annotated

from pydantic import Field

from mcp_synology.modules.containers.network_changes import (
    Action,
    NewNetwork,
    change_container_network,
    create_container_network,
    delete_container_network,
)
from mcp_synology.modules.containers.networks import list_container_networks
from mcp_synology.modules.containers.tools.params import ContainerName
from mcp_synology.modules.params import NumberIsText

if TYPE_CHECKING:
    from mcp_synology.modules.registrar import ToolRegistrar
    from mcp_synology.modules.runtime import ModuleRuntime

NetworkName = Annotated[
    NumberIsText, Field(description="The network's name, from list_container_networks.")
]


def register(rt: "ModuleRuntime[None]", registrar: "ToolRegistrar") -> None:
    @registrar.tool("list_container_networks")
    async def tool_list_container_networks() -> str:
        return await list_container_networks(await rt.client())

    @registrar.tool("create_container_network")
    async def tool_create_container_network(
        name: Annotated[NumberIsText, Field(description="The new network's name.")],
        subnet: Annotated[
            str | None,
            Field(
                description=(
                    "Its range of addresses, such as `172.30.5.0/24`, which nothing else on the "
                    "user's network may use. Usually left out: Docker picks a free one."
                )
            ),
        ] = None,
        gateway: Annotated[
            str | None,
            Field(description="The NAS's address in subnet. Left out: the first one."),
        ] = None,
        ip_range: Annotated[
            str | None,
            Field(description="The part of subnet containers get addresses from. Left out: all."),
        ] = None,
        ipv6_subnet: Annotated[
            str | None,
            Field(description="A range of IPv6 addresses too, such as `fd00:5::/64`."),
        ] = None,
        ipv6_gateway: Annotated[
            str | None,
            Field(description="The NAS's address in ipv6_subnet. Left out: the first one."),
        ] = None,
        masquerade: Annotated[
            bool,
            Field(
                description=(
                    "Containers reach other computers under the NAS's address. Without it, they "
                    "usually can't reach the internet."
                )
            ),
        ] = True,
    ) -> str:
        wanted = NewNetwork(
            name=name,
            subnet=subnet,
            gateway=gateway,
            ip_range=ip_range,
            ipv6_subnet=ipv6_subnet,
            ipv6_gateway=ipv6_gateway,
            masquerade=masquerade,
        )
        return await create_container_network(await rt.client(), wanted)

    @registrar.tool("change_container_network")
    async def tool_change_container_network(
        container: ContainerName,
        network: NetworkName,
        action: Annotated[
            Action, Field(description="Put the container on the network, or take it off.")
        ],
    ) -> str:
        return await change_container_network(await rt.client(), container, network, action)

    @registrar.tool("delete_container_network")
    async def tool_delete_container_network(network: NetworkName) -> str:
        return await delete_container_network(await rt.client(), network)
