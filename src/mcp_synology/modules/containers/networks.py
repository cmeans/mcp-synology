"""list_container_networks."""

from __future__ import annotations

from typing import TYPE_CHECKING

from mcp_synology.core.dsm_values import as_dict, dicts
from mcp_synology.core.formatting import format_table
from mcp_synology.modules.containers.helpers import NETWORK, ask

if TYPE_CHECKING:
    from mcp_synology.core.client import DsmClient


async def list_container_networks(client: DsmClient) -> str:
    reply = as_dict(await ask(client, "List container networks", NETWORK, "list"))
    networks = sorted(dicts(reply.get("network")), key=lambda n: str(n.get("name")).casefold())
    if not networks:
        return "There are no container networks on this NAS."
    rows = []
    for n in networks:
        names = n.get("containers")
        rows.append(
            [
                str(n.get("name")),
                str(n.get("driver") or "—"),
                str(n.get("subnet") or "—"),
                str(n.get("gateway") or "—"),
                ", ".join(map(str, names)) if isinstance(names, list) and names else "—",
            ]
        )
    count = f"{len(rows)} network{'s' * (len(rows) != 1)}."
    table = format_table(["Name", "Driver", "Subnet", "Gateway", "Containers"], rows)
    return "\n".join([count, "", table])
