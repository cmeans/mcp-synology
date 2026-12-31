"""list_packages: what's installed, whether it runs, and what has an update."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal

from mcp_synology.core.formatting import format_table, path_list
from mcp_synology.modules.packages.helpers import (
    INCOMPLETE,
    SAVED,
    Catalog,
    CatalogAnswer,
    Installed,
    installed_packages,
    need_catalog,
    try_catalog,
)

if TYPE_CHECKING:
    from mcp_synology.core.client import DsmClient

OPERATION = "List packages"
Show = Literal["all", "updates", "not_running"]


def _choose(packages: list[Installed], updates: dict[str, Any], show: Show) -> list[Installed]:
    if show == "updates":
        return [p for p in packages if p.id in updates]
    if show == "not_running":
        return [p for p in packages if p.state != "running"]
    return packages


def _update_cell(package: Installed, catalog: Catalog, update: dict[str, Any] | None) -> str:
    if update:
        return str(update.get("version"))
    # A manual or third-party install: its updates can't be told from here.
    return "—" if catalog.get(package.id) else "not in the catalog"


def _table(chosen: list[Installed], catalog: Catalog | None, updates: dict[str, Any]) -> str:
    headers = ["Name", "ID", "Version", "State"]
    rows = [[p.name, p.id, p.version, p.state] for p in chosen]
    if catalog:
        headers.append("Update")
        for row, p in zip(rows, chosen, strict=True):
            row.append(_update_cell(p, catalog, updates.get(p.id)))
    return "\n" + format_table(headers, rows)


def _summary(packages: list[Installed], answer: CatalogAnswer, updates: dict[str, Any]) -> str:
    seen = "" if answer.admin else " that this account can see"
    parts = [
        f"{len(packages)} installed{seen}",
        f"{sum(p.state == 'running' for p in packages)} running",
    ]
    if answer.catalog:
        parts.append(f"{len(updates)} with an update")
    return ", ".join(parts) + "."


_NONE = {
    "all": "None.",
    "updates": "Synology's catalog has no newer version of any package it lists.",
    "not_running": "Every one of them is running.",
}


async def list_packages(client: DsmClient, show: Show = "all") -> str:
    packages = await installed_packages(client, OPERATION)
    if show == "updates":
        # Without the catalog there's nothing to show, so its failure is the tool's.
        answer = CatalogAnswer(await need_catalog(client, OPERATION), True)
    else:
        answer = await try_catalog(client, OPERATION)
    catalog = answer.catalog
    updates = {p.id: u for p in packages if catalog and (u := catalog.update_for(p))}
    chosen = _choose(packages, updates, show)

    lines = [_summary(packages, answer, updates)]
    lines.append(_table(chosen, catalog, updates) if chosen else _NONE[show])
    if answer.problem:
        lines += ["", f"Updates weren't checked: {answer.problem}."]
    if show == "updates" and catalog:
        unknown = [p.name for p in packages if catalog.get(p.id) is None]
        if unknown:
            lines += ["", path_list("Not in Synology's catalog, so not checked", unknown)]
    if catalog and catalog.saved:
        lines += ["", SAVED]
    if not answer.admin:
        lines += ["", INCOMPLETE]
    return "\n".join(lines)
