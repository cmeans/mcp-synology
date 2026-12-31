"""control_package and uninstall_package.

DSM's API stops and uninstalls parts of DSM itself, and answers success for a package that
isn't there, so these tools refuse what Package Center has no button for, and read the list
back (docs/specs/packages-module-spec.md, "What DSM doesn't check")."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, NoReturn

import httpx

from mcp_synology.core.dsm_values import as_dict, dsm_str
from mcp_synology.core.errors import ErrorCode, SynologyError
from mcp_synology.modules.packages.writes import PackageCall

if TYPE_CHECKING:
    from mcp_synology.core.client import DsmClient
    from mcp_synology.modules.packages.helpers import Installed

_CONTROL = "SYNO.Core.Package.Control"
_UNINSTALL = "SYNO.Core.Package.Uninstallation"
# DSM's refusals: a stop and an uninstall of a package others need, and a start of one whose
# own dependency is stopped.
_STOP_NEEDED = 4582
_UNINSTALL_NEEDED = 4562
_START_NEEDS = 4584
# How often, and how far apart, a start or stop is read back until the state has settled.
_READS = 5
_READ_GAP = 1.0


def _state(package: Installed) -> str:
    return package.state.partition(",")[0]


def _users(package: Installed, installed: list[Installed], *, running: bool) -> list[str]:
    """The installed packages that need ``package``; for a stop, those that run."""
    return [
        p.name
        for p in installed
        if package.id in as_dict(p.more.get("dependent_packages"))
        and not (running and _state(p) == "stopped")
    ]


def _needed_by(call: PackageCall, package: Installed, names: list[str], verb: str) -> NoReturn:
    who = ", ".join(names) or "other packages"
    call.refuse(
        f"{who} {'needs' if len(names) == 1 else 'need'} {package.name}. Nothing was changed.",
        f"Ask the user whether to {verb} {who} first.",
        code=ErrorCode.UNAVAILABLE,
    )


def _refused(
    call: PackageCall, error: SynologyError, package: Installed, installed: list[Installed]
) -> NoReturn:
    if error.code == _STOP_NEEDED:
        _needed_by(call, package, _users(package, installed, running=True), "stop")
    if error.code == _UNINSTALL_NEEDED:
        _needed_by(call, package, _users(package, installed, running=False), "uninstall")
    if error.code == _START_NEEDS:
        needs = as_dict(package.more.get("dependent_packages"))
        off = [p.name for p in installed if p.id in needs and _state(p) != "running"]
        call.refuse(
            f"{package.name} needs {', '.join(off) or 'a package'}, which isn't running.",
            "Start that first, then this one.",
            code=ErrorCode.UNAVAILABLE,
        )
    call.fail(error)


async def _settled(call: PackageCall, package: Installed, wanted: str) -> Installed | None:
    now = await call.again(package.id)
    for _ in range(_READS):
        if now is None or _state(now) == wanted or not call.deadline.has(_READ_GAP * 3):
            break
        await asyncio.sleep(_READ_GAP)
        now = await call.again(package.id)
    return now


async def control_package(client: DsmClient, package: str, action: str) -> str:
    stop = action == "stop"
    call = PackageCall(client, "Stop package" if stop else "Start package")
    mine, installed = await call.find(package)
    wanted = "stopped" if stop else "running"
    if _state(mine) == wanted:
        return f"{mine.name} is already {wanted}. Nothing was changed."
    call.refuse_busy(mine)
    if stop and mine.more.get("startable") is not True:
        call.refuse(
            f"Package Center doesn't let {mine.name} be stopped: it belongs to DSM, or only "
            "serves other packages.",
            "Tell the user that this one can't be stopped.",
            code=ErrorCode.NOT_SUPPORTED,
        )
    try:
        await call.send(_CONTROL, action, {"id": dsm_str(mine.id)})
    except SynologyError as e:
        _refused(call, e, mine, installed)
    except httpx.TransportError as e:
        call.unanswered(e, mine.name)
    now = await _settled(call, mine, wanted)
    if now is None or _state(now) != wanted:
        call.refuse(
            f"DSM accepted it, but {mine.name} is "
            f"{_state(now) if now else 'no longer in the installed list'}.",
            "Look again with get_package in a minute. If it stays so, Package Center shows why.",
            code=ErrorCode.UNAVAILABLE,
        )
    return f"{'Stopped' if stop else 'Started'} {now.name} ({now.id}), version {now.version}."


async def uninstall_package(client: DsmClient, package: str) -> str:
    call = PackageCall(client, "Uninstall package")
    mine, installed = await call.find(package)
    call.refuse_busy(mine)
    if mine.more.get("ctl_uninstall") is not True:
        call.refuse(
            f"Package Center doesn't let {mine.name} be uninstalled: it's part of DSM.",
            "Tell the user that this one can't be uninstalled.",
            code=ErrorCode.NOT_SUPPORTED,
        )
    try:
        # `extra_values` holds the answers to the package's own questions: none, which left the
        # data of every package tried in place. DSM wants the object as a string.
        await call.send(
            _UNINSTALL, "uninstall", {"id": dsm_str(mine.id), "extra_values": dsm_str("{}")}
        )
    except SynologyError as e:
        _refused(call, e, mine, installed)
    except httpx.TransportError as e:
        call.unanswered(e, mine.name)
    if await call.again(mine.id) is not None:
        call.refuse(
            f"DSM accepted it, but {mine.name} is still installed.",
            "Look again with get_package in a minute. If it's still there, uninstall it in "
            "Package Center, which shows why.",
            code=ErrorCode.UNAVAILABLE,
        )
    pages = (
        " Package Center asks questions when it uninstalls this one; none were asked or answered."
        if mine.more.get("is_uninstall_pages")
        else ""
    )
    return (
        f"Uninstalled {mine.name} ({mine.id}), version {mine.version}.{pages}\n\n"
        "A package's data is normally kept, and is there again after a reinstall. This one's "
        "wasn't checked."
    )
