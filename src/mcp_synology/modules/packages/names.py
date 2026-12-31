"""Which package the caller means: by its ID, or by the name Package Center shows."""

from __future__ import annotations

import difflib
from typing import TYPE_CHECKING, NoReturn

from mcp_synology.core.errors import ErrorCode
from mcp_synology.core.formatting import error_response

if TYPE_CHECKING:
    from mcp_synology.modules.packages.helpers import Catalog, CatalogAnswer, Installed


def refuse_empty(operation: str, package: str) -> None:
    if not package.strip():
        error_response(
            ErrorCode.INVALID_PARAMETER,
            f"{operation} failed: package is empty.",
            retryable=False,
            param="package",
            suggestion="Pass a package's ID or name, from list_packages or search_packages.",
        )


def package_names(installed: list[Installed], catalog: Catalog) -> dict[str, str]:
    """Every package's ID and displayed name, the installed one's name first."""
    offered = {i: str(p.get("dname") or i) for i, p in (catalog.beta | catalog.stable).items()}
    return offered | {p.id: p.name for p in installed}


def _refuse_unknown(
    operation: str, package: str, names: dict[str, str], answer: CatalogAnswer
) -> NoReturn:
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
    if answer.advice:
        advice = (
            "If it's installed, use its ID or exact name from list_packages. To look in the "
            f"catalog: {answer.advice}"
        )
    error_response(
        ErrorCode.NOT_FOUND,
        f"{operation} failed: {why}.",
        # The same name can work once the catalog answers, unless it's an installed one's typo.
        retryable=bool(answer.advice) and not valid,
        param="package",
        value=package,
        valid=valid or None,
        suggestion=advice,
    )


def resolve(operation: str, package: str, names: dict[str, str], answer: CatalogAnswer) -> str:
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
                f"{operation} failed: {len(matches)} packages have that name.",
                retryable=False,
                param="package",
                value=package,
                valid=matches,
                suggestion="Pass the ID of the one you mean.",
            )
    _refuse_unknown(operation, package, names, answer)
