"""get_package: one package, installed or not."""

from __future__ import annotations

import difflib
from typing import TYPE_CHECKING, Any, NoReturn

from mcp_synology.core.dsm_values import as_dict
from mcp_synology.core.errors import ErrorCode
from mcp_synology.core.formatting import error_response, format_key_value, format_size
from mcp_synology.modules.packages.helpers import (
    SAVED,
    Catalog,
    CatalogAnswer,
    Installed,
    constraint,
    html_lines,
    installed_packages,
    try_catalog,
)

if TYPE_CHECKING:
    from mcp_synology.core.client import DsmClient

OPERATION = "Get package"
_NEWS_LIMIT = 3000
_DESCRIPTION_LIMIT = 2000


def _names(installed: list[Installed], catalog: Catalog) -> dict[str, str]:
    """Every package's ID and displayed name, the installed one's name first."""
    offered = {i: str(p.get("dname") or i) for i, p in (catalog.beta | catalog.stable).items()}
    return offered | {p.id: p.name for p in installed}


def _refuse_unknown(package: str, names: dict[str, str], answer: CatalogAnswer) -> NoReturn:
    by_text = {t.casefold(): i for i, name in names.items() for t in (name, i)}
    close = difflib.get_close_matches(package.casefold(), by_text, n=6, cutoff=0.6)
    held = [t for t in by_text if len(package) > 2 and package.casefold() in t]
    valid = list(dict.fromkeys(by_text[t] for t in [*held[:6], *close]))[:6]
    if answer.catalog:
        why = "no installed package and none in Synology's catalog has that ID or name"
    elif answer.admin is False:
        why = (
            "this account sees no installed package with that ID or name, and only an "
            "administrator sees every one"
        )
    else:
        why = (
            "no installed package this account sees has that ID or name, and the catalog "
            f"wasn't searched: {answer.problem}"
        )
    advice = "Use the ID or the exact name from list_packages or search_packages."
    if answer.catalog and answer.catalog.saved:
        advice += f" {SAVED}"
    if answer.advice:
        advice = (
            "If it's installed, use its ID or exact name from list_packages. To look in the "
            f"catalog: {answer.advice}"
        )
    error_response(
        ErrorCode.NOT_FOUND,
        f"{OPERATION} failed: {why}.",
        # The same name can work once the catalog answers, unless it's an installed one's typo.
        retryable=bool(answer.advice) and not valid,
        param="package",
        value=package,
        valid=valid or None,
        suggestion=advice,
    )


def _resolve(package: str, names: dict[str, str], answer: CatalogAnswer) -> str:
    """The ID of the package with this ID, or else with this name; case doesn't matter."""
    wanted = package.strip().casefold()
    for matches in (
        [i for i in names if i.casefold() == wanted],
        [i for i, name in names.items() if name.casefold() == wanted],
    ):
        if len(matches) == 1:
            return matches[0]
        if matches:
            error_response(
                ErrorCode.INVALID_PARAMETER,
                f"{OPERATION} failed: {len(matches)} packages have that name.",
                retryable=False,
                param="package",
                value=package,
                valid=matches,
                suggestion="Pass the ID of the one you mean.",
            )
    _refuse_unknown(package, names, answer)


def _related(
    rules: object, names: dict[str, str], states: dict[str, str] | None = None, unseen: str = ""
) -> list[str]:
    """``Synology Application Service (1.7.0-10453 or later; running)`` for each package."""
    out = []
    for other, rule in as_dict(rules).items():
        notes = [constraint(rule)] if constraint(rule) else []
        if states is not None:
            notes.append(states.get(other, unseen))
        name = names.get(other, other)
        out.append(f"{name} ({'; '.join(notes)})" if notes else name)
    return out


def _catalog_rows(offer: dict[str, Any]) -> list[tuple[str, str]]:
    size = offer.get("size")
    rows = [("Download size", format_size(size))] if isinstance(size, int) and size > 0 else []
    if offer.get("is_security_version"):
        rows.append(("Security", "Synology marks this as a security version"))
    return rows


def _update_text(mine: Installed, update: dict[str, Any] | None, answer: CatalogAnswer) -> str:
    if answer.catalog is None:
        return f"not checked: {answer.problem}"
    if update:
        return f"version {update.get('version')} is available"
    if answer.catalog.get(mine.id) is None:
        return "unknown: it isn't in Synology's catalog"
    return "none"


def _beta_rows(offer: dict[str, Any], beta: dict[str, Any] | None) -> list[tuple[str, str]]:
    if not beta:
        return []
    return [("Beta", "yes")] if beta is offer else [("Beta version", str(beta.get("version")))]


def _publisher_rows(about: dict[str, Any]) -> list[tuple[str, str]]:
    rows = [("Publisher", str(about.get("maintainer") or "—"))]
    if about.get("distributor") and about["distributor"] != about.get("maintainer"):
        rows.append(("Distributor", str(about["distributor"])))
    return rows


def _install_rows(mine: Installed) -> list[tuple[str, str]]:
    path = as_dict(mine.more.get("installed_info")).get("path")
    rows = [("Last updated", mine.more.get("updated_at")), ("Installed at", path)]
    if mine.more.get("ctl_uninstall") is False:
        rows.append(("Can be uninstalled", "no"))
    return [(label, str(value)) for label, value in rows if value]


def _whats_new(update: dict[str, Any]) -> tuple[str, list[str]]:
    news = html_lines(update.get("changelog"), _NEWS_LIMIT)
    news = news or ["Synology gives no change log for it."]
    return f"What's new in {update.get('version')}", news


def _reply(title: str, pairs: list[tuple[str, str]], sections: list[tuple[str, list[str]]]) -> str:
    parts = [format_key_value(pairs, title=title)]
    parts += ["\n".join([head, *(f"  {x}" for x in body)]) for head, body in sections if body]
    return "\n\n".join(parts)


def _installed_reply(
    mine: Installed, installed: list[Installed], names: dict[str, str], answer: CatalogAnswer
) -> str:
    update = answer.catalog.update_for(mine) if answer.catalog else None
    # An ordinary account doesn't see every package, so one it doesn't see may be there.
    unseen = "not installed" if answer.admin else "not installed, or not visible to this account"
    beta = answer.catalog.beta.get(mine.id) if answer.catalog else None
    pairs = [
        ("Name", mine.name),
        ("ID", mine.id),
        ("Installed", f"version {mine.version}" + (" (beta)" if mine.more.get("beta") else "")),
        ("State", mine.state),
        ("Update", _update_text(mine, update, answer)),
        *([] if beta is update else _beta_rows({}, beta)),
        *_publisher_rows(mine.more),
        *(_catalog_rows(update) if update else []),
        *_install_rows(mine),
    ]
    states = {p.id: p.state for p in installed}
    needed_by = [p for p in installed if mine.id in as_dict(p.more.get("dependent_packages"))]
    return _reply(
        mine.name,
        pairs,
        [
            ("Needs", _related(mine.more.get("dependent_packages"), names, states, unseen)),
            ("Needed by", [f"{p.name} ({p.state})" for p in needed_by]),
            ("Description", html_lines(mine.more.get("description"), _DESCRIPTION_LIMIT)),
            *([_whats_new(update)] if update else []),
        ],
    )


def _offered_reply(
    package: str, installed: list[Installed], names: dict[str, str], catalog: Catalog
) -> str:
    """A package in the catalog only: the catalog answered, so ``installed`` is complete."""
    offer = catalog.get(package) or {}
    pairs = [
        ("Name", names[package]),
        ("ID", package),
        ("Installed", "no"),
        ("Catalog version", str(offer.get("version"))),
        *_beta_rows(offer, catalog.beta.get(package)),
        *_publisher_rows(offer),
        *_catalog_rows(offer),
    ]
    states = {p.id: p.state for p in installed}
    return _reply(
        names[package],
        pairs,
        [
            ("Needs", _related(offer.get("deppkgs"), names, states, "not installed")),
            ("Conflicts with", _related(offer.get("conflictpkgs"), names)),
            ("Description", html_lines(offer.get("desc"), _DESCRIPTION_LIMIT)),
        ],
    )


async def get_package(client: DsmClient, package: str) -> str:
    if not package.strip():
        error_response(
            ErrorCode.INVALID_PARAMETER,
            f"{OPERATION} failed: package is empty.",
            retryable=False,
            param="package",
            suggestion="Pass a package's ID or name, from list_packages or search_packages.",
        )
    installed = await installed_packages(client, OPERATION)
    answer = await try_catalog(client, OPERATION)
    catalog = answer.catalog or Catalog()
    names = _names(installed, catalog)
    found = _resolve(package, names, answer)
    mine = next((p for p in installed if p.id == found), None)
    if mine is None:
        text = _offered_reply(found, installed, names, catalog)
    else:
        text = _installed_reply(mine, installed, names, answer)
    if catalog.saved:
        text += f"\n\n{SAVED}"
    if not answer.admin:
        text += (
            "\n\nUnless this connection's account is a DSM administrator, DSM shows only some of "
            "the installed packages: others that need this one may be missing here."
        )
    return text
