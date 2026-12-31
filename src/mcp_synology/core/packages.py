"""Which DSM packages are installed and running, read from ``SYNO.Core.Package list`` v2, for
every module (#1035): modules never import each other, and several need a package of their own.

Each module makes the call itself, with its own error handling, and passes the reply here.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from mcp_synology.core.dsm_values import as_dict, dicts

if TYPE_CHECKING:
    from collections.abc import Iterable

# ``status`` as DSM sends it. After a boot, packages stay ``starting`` for a while, those with
# dependencies longest (vdsm, all four versions, 2026-12-30).
RUNNING = "running"
STARTING = "starting"
_STATES = {RUNNING: "running", STARTING: "starting", "stop": "stopped"}


def package_state(package: dict[str, Any]) -> str:
    """``running``, ``starting`` or ``stopped``; any other value as DSM gives it."""
    status = str(as_dict(package.get("additional")).get("status") or "unknown")
    return _STATES.get(status, status)


@dataclass(frozen=True)
class PackageProblem:
    """Why a package something needs isn't there to use, and what to do about it."""

    text: str
    suggestion: str
    retryable: bool = False


def package_problem(reply: Any, needed: Iterable[tuple[str, str]]) -> PackageProblem | None:
    """Why something that needs the packages in ``needed`` (each an ID and the name Package
    Center shows) can't work, or None: one that isn't installed or running, before one that's
    still starting, which only takes waiting.

    ``reply`` is an administrator's: DSM leaves packages out of an ordinary user's without
    saying so, and one left out would read as not installed."""
    installed = {str(p.get("id")): p for p in dicts(as_dict(reply).get("packages"))}
    starting: PackageProblem | None = None
    for package_id, name in needed:
        package = installed.get(package_id)
        if package is None:
            return PackageProblem(
                f"{name} isn't installed",
                "Ask the user to install it in Package Center, then try again.",
            )
        state = package_state(package)
        if state == STARTING:
            starting = starting or PackageProblem(
                f"{name} is still starting",
                "Packages can take a few minutes to start after the NAS boots: try again shortly.",
                retryable=True,
            )
        elif state != RUNNING:
            return PackageProblem(
                f"{name} isn't running",
                "Ask the user to start it in Package Center, then try again.",
            )
    return starting
