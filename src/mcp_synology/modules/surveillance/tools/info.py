"""Tools about Surveillance Station itself."""

from typing import TYPE_CHECKING

from mcp_synology.modules.surveillance.info import get_home_mode, get_surveillance_info

if TYPE_CHECKING:
    from mcp_synology.modules.registrar import ToolRegistrar
    from mcp_synology.modules.runtime import ModuleRuntime
    from mcp_synology.modules.surveillance import SurveillanceSettings


def register(rt: "ModuleRuntime[SurveillanceSettings]", registrar: "ToolRegistrar") -> None:
    registrar.without_parameters("get_surveillance_info", rt.client, get_surveillance_info)

    registrar.without_parameters("get_home_mode", rt.client, get_home_mode)
