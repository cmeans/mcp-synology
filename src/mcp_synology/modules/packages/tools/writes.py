"""Package Center's WRITE tools (#1035)."""

from typing import TYPE_CHECKING, Annotated, Literal

from pydantic import Field

from mcp_synology.modules.packages.control import control_package, uninstall_package
from mcp_synology.modules.packages.installing import install_package, update_package

if TYPE_CHECKING:
    from mcp_synology.modules.registrar import ToolRegistrar
    from mcp_synology.modules.runtime import ModuleRuntime

_INSTALLED = "The installed package's ID or exact name, as list_packages shows it."
_OTHERS = (
    "Also install, update or stop the other packages this affects. Pass true only once the user "
    "has agreed to the ones a first call named."
)


def register(rt: "ModuleRuntime[None]", registrar: "ToolRegistrar") -> None:
    @registrar.tool("control_package")
    async def tool_control_package(
        package: Annotated[str, Field(description=_INSTALLED)],
        action: Annotated[
            Literal["start", "stop"], Field(description="`start` or `stop` the package.")
        ],
    ) -> str:
        return await control_package(await rt.client(), package, action)

    @registrar.tool("install_package")
    async def tool_install_package(
        package: Annotated[
            str, Field(description="The package's ID or exact name, as search_packages shows it.")
        ],
        volume: Annotated[
            str | None,
            Field(
                description=(
                    "Which volume to install on (`volume1`). Needed only when the NAS has more "
                    "than one: a call without it lists them."
                )
            ),
        ] = None,
        include_others: Annotated[bool, Field(description=_OTHERS)] = False,
    ) -> str:
        return await install_package(await rt.client(), package, volume, include_others)

    @registrar.tool("update_package")
    async def tool_update_package(
        package: Annotated[str, Field(description=_INSTALLED)],
        include_others: Annotated[bool, Field(description=_OTHERS)] = False,
    ) -> str:
        return await update_package(await rt.client(), package, include_others)

    @registrar.tool("uninstall_package")
    async def tool_uninstall_package(
        package: Annotated[str, Field(description=_INSTALLED)],
    ) -> str:
        return await uninstall_package(await rt.client(), package)
