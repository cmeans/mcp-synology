"""Package Center module: MODULE_INFO, register().

3 READ tools (the installed packages, one package, and Synology's catalog) and 4 WRITE tools
(docs/specs/packages-module-spec.md).
"""

from typing import TYPE_CHECKING

from mcp_types import ToolAnnotations

from mcp_synology.modules import ApiRequirement, ModuleInfo, PermissionTier, ToolInfo
from mcp_synology.modules.packages import instructions
from mcp_synology.modules.registrar import ToolRegistrar

if TYPE_CHECKING:
    from mcp_synology.modules import RegisterContext

# Clients may auto-approve tools that don't claim destructiveHint. A stop takes a service away
# from everyone using it, an update can't be undone, and an uninstall removes the package.
_ANNO_DESTRUCTIVE = ToolAnnotations(read_only_hint=False, destructive_hint=True)
_ANNO_DESTRUCTIVE_IDEMPOTENT = ToolAnnotations(
    read_only_hint=False, destructive_hint=True, idempotent_hint=True
)
_ANNO_WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True)

MODULE_INFO = ModuleInfo(
    name="packages",
    description="Package Center: installed packages, their state and updates, Synology's catalog",
    needs="a DSM administrator account for changes, updates, the catalog and the full list",
    instructions=instructions.section,
    required_apis=[
        ApiRequirement(api_name="SYNO.Core.Package", min_version=2),
        ApiRequirement(api_name="SYNO.Core.Package.Server", min_version=2, optional=True),
        ApiRequirement(api_name="SYNO.Core.Package.Control", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.Core.Package.Installation", min_version=2, optional=True),
        ApiRequirement(api_name="SYNO.Core.Package.Uninstallation", min_version=1, optional=True),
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
        ToolInfo(
            name="control_package",
            description=(
                "Start or stop an installed package. Stopping one stops everything it does, for "
                "everyone using the NAS (Container Manager's containers, Synology Photos' app): "
                "ask the user first. Refuses to stop a package that belongs to DSM, or one that "
                "running packages need, and names them. Replies once DSM shows the new state. "
                "Needs a DSM administrator account."
            ),
            permission_tier=PermissionTier.WRITE,
            annotations=_ANNO_DESTRUCTIVE_IDEMPOTENT,
        ),
        ToolInfo(
            name="install_package",
            description=(
                "Install a package from Synology's catalog and start it. If it needs other "
                "packages installed, updated or stopped, it names them and does nothing until "
                "called with include_others. Refuses betas and packages with setup questions: "
                "the user installs those in Package Center. A long download carries on after "
                "the reply; the same call again follows it. For a package that's already "
                "installed, use update_package. Needs a DSM administrator account."
            ),
            permission_tier=PermissionTier.WRITE,
            annotations=_ANNO_WRITE,
        ),
        ToolInfo(
            name="update_package",
            description=(
                "Update one installed package to the version in Synology's catalog. The package "
                "stops while it's updated, and the old version can't be put back: ask the user "
                "first. get_package shows what's new. If other packages would be updated or "
                "stopped too, it names them and does nothing until called with include_others. A "
                "long download carries on after the reply; the same call again follows it. Needs "
                "a DSM administrator account."
            ),
            permission_tier=PermissionTier.WRITE,
            annotations=_ANNO_DESTRUCTIVE_IDEMPOTENT,
        ),
        ToolInfo(
            name="uninstall_package",
            description=(
                "Uninstall a package. Ask the user first, naming the package. Refuses one that "
                "belongs to DSM, or that other packages need, and names them. Package Center's "
                "own questions, such as whether to delete the package's data, aren't asked; the "
                "data is normally kept. Needs a DSM administrator account."
            ),
            permission_tier=PermissionTier.WRITE,
            annotations=_ANNO_DESTRUCTIVE,
        ),
    ],
    discovery_tools=("list_packages", "search_packages"),
)


def register(ctx: "RegisterContext") -> None:
    """Register the package tools allowed for this connection."""
    from mcp_synology.modules.packages.tools import reads, writes
    from mcp_synology.modules.runtime import ModuleRuntime

    registrar = ToolRegistrar(ctx, MODULE_INFO)
    rt = ModuleRuntime(ctx, None)
    reads.register(rt, registrar)
    writes.register(rt, registrar)
    registrar.serve()
