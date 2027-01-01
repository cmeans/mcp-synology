"""The modules this server knows, and the ones a config enables."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from mcp_synology.modules import PermissionTier, filter_tools_by_permission
from mcp_synology.modules import containers as _containers_mod
from mcp_synology.modules import downloadstation as _downloadstation_mod
from mcp_synology.modules import filestation as _filestation_mod
from mcp_synology.modules import packages as _packages_mod
from mcp_synology.modules import photos as _photos_mod
from mcp_synology.modules import storage as _storage_mod
from mcp_synology.modules import surveillance as _surveillance_mod
from mcp_synology.modules import system as _system_mod

if TYPE_CHECKING:
    from collections.abc import Mapping
    from types import ModuleType

    from mcp_synology.core.config.models import AppConfig, ModuleConfig
    from mcp_synology.core.state import ApiInfoEntry

    _ModulePlan = list[tuple[str, ModuleType, ModuleConfig, set[str]]]

logger = logging.getLogger(__name__)

# The known modules, and the one place in server/ that names them: each exposes MODULE_INFO and
# register(). The instructions' sections come in this order.
_MODULE_REGISTRY: dict[str, ModuleType] = {
    "system": _system_mod,
    "filestation": _filestation_mod,
    "photos": _photos_mod,
    "downloadstation": _downloadstation_mod,
    "storage": _storage_mod,
    "surveillance": _surveillance_mod,
    "packages": _packages_mod,
    "containers": _containers_mod,
}


def _writes_registered(module: ModuleType, allowed: set[str]) -> bool:
    """Whether this connection registers any of the module's WRITE tools (#318)."""
    return any(
        t.name in allowed and t.permission_tier is PermissionTier.WRITE
        for t in module.MODULE_INFO.tools
    )


def _module_plan(config: AppConfig) -> _ModulePlan:
    """Each enabled, known module with its config and the tools its tier and settings allow."""
    plan: _ModulePlan = []
    for mod_name, mod_config in config.modules.items():
        if not mod_config.enabled:
            logger.debug("Module %r is disabled, skipping", mod_name)
            continue
        module = _MODULE_REGISTRY.get(mod_name)
        if module is None:  # named by _unknown_keys
            continue
        tier = PermissionTier(mod_config.permission)
        plan.append(
            (
                mod_name,
                module,
                mod_config,
                filter_tools_by_permission(module.MODULE_INFO.tools, tier, mod_config.settings),
            )
        )
    return plan


def api_requirement_notices(config: AppConfig, apis: Mapping[str, ApiInfoEntry]) -> list[str]:
    """What each enabled module's ``required_apis`` lacks on this NAS, for `check` (#910): an
    API DSM doesn't list, or lists only below the version the module sends. ``SYNO.API.Info``
    is the same for every account, so this can't say whether this account may use one."""
    from mcp_synology.modules import api_notices

    return [
        f"{name}: {issue}"
        for name, module, *_ in _module_plan(config)
        for issue in api_notices(module.MODULE_INFO, apis)
    ]


def module_api_names(config: AppConfig) -> list[str]:
    """Every DSM API the enabled modules call, for the client's debug list of them."""
    return sorted(
        {
            r.api_name
            for _, module, *_ in _module_plan(config)
            for r in module.MODULE_INFO.required_apis
        }
    )
