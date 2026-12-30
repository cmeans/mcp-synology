"""Package Center module: MODULE_INFO, register().

Phase 1 is 3 READ tools: the installed packages, one package, and Synology's catalog
(docs/specs/packages-module-spec.md).
"""

from typing import TYPE_CHECKING

from mcp_synology.modules import ApiRequirement, ModuleInfo, PermissionTier, ToolInfo
from mcp_synology.modules.packages import instructions
from mcp_synology.modules.registrar import ToolRegistrar

if TYPE_CHECKING:
    from mcp_synology.modules import RegisterContext

MODULE_INFO = ModuleInfo(
    name="packages",
    description="Package Center: installed packages, their state and updates, Synology's catalog",
    needs="a DSM administrator account for updates, the catalog and the full list",
    instructions=instructions.section,
    required_apis=[
        ApiRequirement(api_name="SYNO.Core.Package", min_version=2),
        ApiRequirement(api_name="SYNO.Core.Package.Server", min_version=2, optional=True),
    ],
    tools=[
        ToolInfo(
            name="list_packages",
            description=(
                "List the packages installed on the NAS (Package Center): name, ID, version, "
                "whether each is running, stopped or starting, and any update waiting in "
                "Synology's catalog. Use show to list only the packages with an update, or only "
                "those not running. Needs a DSM administrator account for the full list and for "
                "updates: any other account sees only some of the packages, and the reply says "
                "so. For one package's dependencies and what's new in its update, use "
                "get_package; for packages that aren't installed, use search_packages. DSM's own "
                "updates aren't packages and aren't shown."
            ),
            permission_tier=PermissionTier.READ,
        ),
        ToolInfo(
            name="get_package",
            description=(
                "Get one package's details, installed or not: version, state, publisher, "
                "description, the packages it needs, the installed packages that need it, and, "
                "when Synology's catalog has a newer version, that version and what's new in it. "
                "Updates, and packages that aren't installed, need a DSM administrator account."
            ),
            permission_tier=PermissionTier.READ,
        ),
        ToolInfo(
            name="search_packages",
            description=(
                "Search Synology's package catalog (Package Center) by name, ID or description, "
                "or list a category. Shows each package's name, ID, version, publisher, size and "
                "the version installed, if any. Needs a DSM administrator account and a NAS that "
                "can reach the internet. This only looks: it installs nothing. Packages from "
                "other sources added to Package Center aren't searched. For a package's "
                "description and what it needs, use get_package."
            ),
            permission_tier=PermissionTier.READ,
        ),
    ],
    discovery_tools=("list_packages", "search_packages"),
)


def register(ctx: "RegisterContext") -> None:
    """Register the package tools allowed for this connection."""
    from mcp_synology.modules.packages.tools import reads
    from mcp_synology.modules.runtime import ModuleRuntime

    registrar = ToolRegistrar(ctx, MODULE_INFO)
    reads.register(ModuleRuntime(ctx, None), registrar)
    registrar.serve()
