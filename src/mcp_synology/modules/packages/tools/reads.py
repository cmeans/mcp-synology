"""Package Center's tools: all only read the NAS."""

from typing import TYPE_CHECKING, Annotated

from pydantic import Field

from mcp_synology.modules.packages.details import get_package
from mcp_synology.modules.packages.installed import Show, list_packages
from mcp_synology.modules.packages.search import search_packages

if TYPE_CHECKING:
    from mcp_synology.modules.registrar import ToolRegistrar
    from mcp_synology.modules.runtime import ModuleRuntime


def register(rt: "ModuleRuntime[None]", registrar: "ToolRegistrar") -> None:
    @registrar.tool("list_packages")
    async def tool_list_packages(
        show: Annotated[
            Show,
            Field(
                description=(
                    "`all`, only those with an update waiting (`updates`), or only those that "
                    "are stopped, starting or broken (`not_running`)."
                )
            ),
        ] = "all",
    ) -> str:
        return await list_packages(await rt.client(), show)

    @registrar.tool("get_package")
    async def tool_get_package(
        package: Annotated[
            str,
            Field(
                description=(
                    "The package's ID (`SynologyPhotos`) or its exact name (`Synology Photos`), "
                    "as list_packages or search_packages shows it. Case doesn't matter."
                )
            ),
        ],
    ) -> str:
        return await get_package(await rt.client(), package)

    @registrar.tool("search_packages")
    async def tool_search_packages(
        query: Annotated[
            str | None,
            Field(
                description=(
                    "Words to look for in names, IDs and descriptions; a package must have them "
                    "all. Leave empty to list the whole catalog."
                )
            ),
        ] = None,
        category: Annotated[
            str | None,
            Field(
                description=(
                    "Only this category of the catalog, such as `Backup`, `Multimedia`, "
                    "`Business`, `Security`, `Productivity`, `Development Tools`, `Management` "
                    "or `Utilities`."
                )
            ),
        ] = None,
        include_beta: Annotated[
            bool, Field(description="Also search the catalog's beta packages.")
        ] = False,
        offset: Annotated[int, Field(description="Skip this many packages.")] = 0,
        limit: Annotated[int, Field(description="Show at most this many packages (1–200).")] = 50,
    ) -> str:
        client = await rt.client()
        return await search_packages(client, query, category, include_beta, offset, limit)
