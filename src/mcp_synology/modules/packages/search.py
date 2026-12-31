"""search_packages: Synology's catalog."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from mcp_synology.core.errors import ErrorCode
from mcp_synology.core.formatting import error_response, format_size, format_table
from mcp_synology.core.paging import check_range
from mcp_synology.modules.packages.helpers import (
    SAVED,
    Catalog,
    installed_packages,
    need_catalog,
    package_id,
)

if TYPE_CHECKING:
    from mcp_synology.core.client import DsmClient

OPERATION = "Search packages"
MAX_LIMIT = 200

# How well it matches (`_rank`), its displayed name, whether it's a beta, and DSM's own entry.
_Found = tuple[int, str, bool, dict[str, Any]]


def _category(catalog: Catalog, category: str) -> str:
    wanted = category.strip().casefold()
    for key, name in catalog.categories.items():
        if wanted in (key.casefold(), name.casefold()):
            return key
    error_response(
        ErrorCode.INVALID_PARAMETER,
        f"{OPERATION} failed: the catalog has no category {category!r}.",
        retryable=False,
        param="category",
        value=category,
        valid=list(catalog.categories.values()),
        suggestion="Use one of the valid categories, or leave category out."
        + (f" {SAVED}" if catalog.saved else ""),
    )


def _rank(package: dict[str, Any], words: list[str]) -> int | None:
    """0 when the name or ID holds every word, 1 when it takes the description too, or None."""
    name = f"{package.get('dname')} {package_id(package)}".casefold()
    if all(w in name for w in words):
        return 0
    text = f"{name} {package.get('desc')}".casefold()
    return 1 if all(w in text for w in words) else None


def _table(page: list[_Found], installed: dict[str, str], include_beta: bool) -> str:
    headers = ["Name", "ID", "Version", "Publisher", "Size", "Installed"]
    if include_beta:
        headers.append("Beta")
    rows = []
    for _, name, beta, package in page:
        size = package.get("size")
        row = [
            name,
            package_id(package),
            str(package.get("version") or "—"),
            str(package.get("maintainer") or "—"),
            format_size(size) if isinstance(size, int) else "—",
            installed.get(package_id(package), "—"),
        ]
        rows.append([*row, "yes" if beta else "—"] if include_beta else row)
    return format_table(headers, rows)


async def search_packages(
    client: DsmClient,
    query: str | None = None,
    category: str | None = None,
    include_beta: bool = False,
    offset: int = 0,
    limit: int = 50,
) -> str:
    check_range(OPERATION, "offset", offset, 0, None)
    check_range(OPERATION, "limit", limit, 1, MAX_LIMIT)
    catalog = await need_catalog(client, OPERATION)
    # The catalog answered, so the account is an administrator and this list is complete.
    installed = {p.id: p.version for p in await installed_packages(client, OPERATION)}
    key = _category(catalog, category) if category and category.strip() else None
    words = (query or "").casefold().split()

    offers = [(p, False) for p in catalog.stable.values()]
    if include_beta:
        offers += [(p, True) for p in catalog.beta.values()]
    found: list[_Found] = []
    for package, beta in offers:
        categories = package.get("category")
        if key and not (isinstance(categories, list) and key in categories):
            continue
        rank = _rank(package, words)
        if rank is not None:
            found.append((rank, str(package.get("dname") or package_id(package)), beta, package))
    found.sort(key=lambda f: (f[0], f[1].casefold(), f[2]))

    what = f"{len(found)} of the {len(offers)} packages in Synology's catalog"
    hidden = len(catalog.beta) if not include_beta else 0
    notes = [f"{hidden} beta packages weren't searched (include_beta)."] if hidden else []
    if catalog.saved:
        notes.append(SAVED)
    if not found:
        lines = [f"No package in Synology's catalog matches ({len(offers)} searched)."]
        return "\n".join([*lines, *notes])
    page = found[offset : offset + limit]
    if not page:
        past = f"{what} match, and offset {offset} is past the last one."
        return "\n".join([past, *notes])
    lines = [f"{what} match." if words or key else f"{len(found)} packages in Synology's catalog."]
    lines += ["", _table(page, installed, include_beta)]
    end = offset + len(page)
    if offset or end < len(found):
        more = f"; offset={end} shows more" if end < len(found) else ""
        lines += ["", f"Showing {offset + 1}–{end} of {len(found)}{more}."]
    for note in notes:
        lines += ["", note]
    return "\n".join(lines)
