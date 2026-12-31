"""install_package and update_package.

DSM installs in the background, one package at a time, under a task ID made from the package's
own (``@SYNOPKG_DOWNLOAD_<id>``), so a later call finds the same task again and nothing is kept
here. That task isn't stopped when a call ends or is canceled: it ends by itself, and stopping
an update halfway could leave the package broken. A task's end says nothing about how it went
(``{"finished": true}`` for one that failed or never was), so the installed list decides
(docs/specs/packages-module-spec.md, "Installing and updating")."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, NoReturn

import httpx

from mcp_synology.core.dsm_values import as_dict, dicts, dsm_str
from mcp_synology.core.errors import ErrorCode, SynologyError
from mcp_synology.core.formatting import format_size
from mcp_synology.modules.packages.helpers import (
    CatalogAnswer,
    Installed,
    need_catalog,
    version_key,
)
from mcp_synology.modules.packages.names import package_names, refuse_empty, resolve
from mcp_synology.modules.packages.writes import BUSY, PackageCall

if TYPE_CHECKING:
    from mcp_synology.core.client import DsmClient
    from mcp_synology.modules.packages.helpers import Catalog

_INSTALLATION = "SYNO.Core.Package.Installation"
_POLL = 1.0
# Kept back from the call for the last read of the installed list and the reply.
_RESERVE = 5.0
_IN_PACKAGE_CENTER = "Ask the user to do it in Package Center in DSM."


@dataclass
class _Outcome:
    """How far one package got: installed, or still going (``progress``)."""

    package: Installed | None
    progress: str = ""


def _task(package: str) -> dict[str, str]:
    return {"task_id": dsm_str(f"@SYNOPKG_DOWNLOAD_{package}")}


def _title(offer: dict[str, Any]) -> str:
    return str(offer.get("dname") or offer.get("id"))


def _home(package: Installed | None) -> str:
    """The volume an installed package is on (``/volume1/@appstore/…``), or nothing."""
    path = str(as_dict(package.more.get("installed_info")).get("path")) if package else ""
    first = path.split("/")[1:2]
    return f"/{first[0]}" if first and first[0].startswith("volume") else ""


def _going(status: dict[str, Any]) -> bool:
    """Whether the task is at work. One that ended, or never was, is only ``finished``;
    ``finished`` with ``installing`` is a stage near the end."""
    return bool(status.get("installing")) or (bool(status) and not status.get("finished"))


def _progress(status: dict[str, Any]) -> str:
    done = status.get("progress")
    if status.get("installing") or not isinstance(done, (int, float)):
        return "downloaded, and being installed"
    return f"{done:.0%} downloaded"


class _Installer:
    def __init__(
        self,
        call: PackageCall,
        catalog: Catalog,
        installed: list[Installed],
        arriving: str = "",
    ) -> None:
        self.call = call
        self.catalog = catalog
        self.installed = {p.id: p for p in installed}
        # A package the list already shows as installing: never started again.
        self.arriving = arriving

    def name(self, package: str) -> str:
        if package in self.installed:
            return self.installed[package].name
        return _title(self.catalog.stable.get(package) or {"id": package})

    def names(self, packages: Any) -> str:
        """The packages in one of ``get_queue``'s lists, by name."""
        ids = [str(p.get("pkg") or p.get("id") or p) if isinstance(p, dict) else str(p)
               for p in packages]  # fmt: skip
        return ", ".join(self.name(i) for i in ids)

    async def queue(self, offer: dict[str, Any], include_others: bool) -> list[dict[str, Any]]:
        """The catalog entries to install, in order, ``offer`` last. Changes nothing."""
        package = str(offer["id"])
        wanted = {
            "pkg": package,
            "operation": "install",
            "version": str(offer.get("version")),
            "beta": False,
        }
        try:
            plan = await self.call.send(_INSTALLATION, "get_queue", {"pkgs": json.dumps([wanted])})
        except SynologyError as e:
            self.call.fail(e)
        for key, why in (
            ("non_exist_pkgs", "it needs packages the catalog doesn't have"),
            ("conflicted_pkgs", "it can't be installed along with"),
            ("broken_pkgs", "it would break"),
            ("replaced_pkgs", "it would replace"),
        ):
            if plan.get(key):
                self.call.refuse(
                    f"{why}: {self.names(plan[key])}. Nothing was changed.",
                    _IN_PACKAGE_CENTER,
                    code=ErrorCode.UNAVAILABLE,
                )
        ids = [str(q.get("pkg")) for q in dicts(plan.get("queue"))]
        others = [i for i in ids if i != package]
        self._refuse_others(offer, others, plan.get("paused_pkgs") or [], include_others)
        if package not in ids or any(i not in self.catalog.stable for i in others):
            self.call.refuse(
                "DSM's list of what to install doesn't match the catalog. Nothing was changed.",
                "Try again shortly. If it stays so, " + _IN_PACKAGE_CENTER[0].lower()
                + _IN_PACKAGE_CENTER[1:],
                code=ErrorCode.UNAVAILABLE,
            )  # fmt: skip
        offers = [offer if i == package else self.catalog.stable[i] for i in ids]
        for each in offers:
            self._refuse_questions(each)
        return offers

    def _refuse_others(
        self, offer: dict[str, Any], others: list[str], paused: list[Any], include: bool
    ) -> None:
        if include or not (others or paused):
            return
        parts = (
            [f"it needs these installed or updated first: {self.names(others)}"] if others else []
        )
        if paused:
            parts.append(f"these stop while it's done: {self.names(paused)}")
        self.call.refuse(
            f"{_title(offer)} affects other packages: {'; '.join(parts)}. Nothing was changed.",
            "Tell the user which ones. Once they agree, call again with include_others=true.",
            param="include_others",
            value=False,
        )

    def _refuse_questions(self, offer: dict[str, Any]) -> None:
        update = str(offer["id"]) in self.installed
        # Package Center skips its pages when the first is true; the second is the publisher's
        # word that the package works without them.
        marks = ("qupgrade", "silent_upgrade") if update else ("qinst", "silent_install")
        if not any(offer.get(m) is True for m in marks):
            self.call.refuse(
                f"{_title(offer)} can't be {'updated' if update else 'installed'} from here: "
                "Package Center shows pages of its own first, and DSM would skip them. Nothing "
                "was changed.",
                _IN_PACKAGE_CENTER,
                code=ErrorCode.NOT_SUPPORTED,
            )

    async def volume(self, offer: dict[str, Any], volume: str | None) -> str:
        """The volume to install on: an installed package's own, else the caller's, or the only
        one there is."""
        try:
            check = await self.call.send(
                _INSTALLATION,
                "check",
                {
                    "id": dsm_str(str(offer["id"])),
                    "install_type": dsm_str(str(offer.get("install_type") or "")),
                    "install_on_cold_storage": "false",
                    "blCheckDep": "false",
                },
                version=2,
            )
        except SynologyError as e:
            self.call.fail(e)
        if check.get("volume_path"):
            return str(check["volume_path"])
        found = {str(v.get("mount_point")): v for v in dicts(check.get("volume_list"))}
        wanted = f"/{volume.strip().strip('/')}" if volume else None
        if wanted in found:
            return str(wanted)
        if wanted is None and len(found) == 1:
            return next(iter(found))
        if not found:
            self.call.refuse(
                "the NAS has no volume to install packages on.",
                "Ask the user to create a volume in Storage Manager first.",
                code=ErrorCode.UNAVAILABLE,
            )
        free = [
            f"{path} ({format_size(int(size))} free)"
            if (size := str(v.get("size_free"))).isdigit()
            else path
            for path, v in found.items()
        ]
        self.call.refuse(
            f"the NAS has no volume {volume!r}." if volume else "the NAS has several volumes.",
            f"Ask the user which one, and pass it as volume: {', '.join(free)}.",
            param="volume",
            value=volume,
            valid=list(found),
        )

    async def _status(self, package: str) -> dict[str, Any]:
        return await self.call.send("SYNO.Core.Package.Installation", "status", _task(package))

    async def _start(self, offer: dict[str, Any], volume: str) -> None:
        package = str(offer["id"])
        mine = self.installed.get(package)
        method = "upgrade" if mine else "install"
        await self.call.send(
            _INSTALLATION,
            method,
            {
                "name": dsm_str(package),
                # The catalog's own link and checksum, just read by the NAS: DSM 7.3.2 and
                # 7.4.1 install a package whose checksum doesn't match, so neither is ever a
                # caller's. Quoted: DSM reads an all-digit checksum as a number (120).
                "url": dsm_str(str(offer.get("link") or "")),
                "checksum": dsm_str(str(offer.get("md5") or "")),
                "filesize": json.dumps(offer.get("size") or 0),
                "type": json.dumps(offer.get("type") or 0),
                "operation": dsm_str(method),
                "is_syno": "true",
                "beta": "false",
                "blqinst": "true",
                # A package that was stopped stays stopped after its update.
                "installrunpackage": json.dumps(mine is None or mine.state != "stopped"),
                "volume_path": dsm_str(_home(mine) or volume),
            },
        )

    async def install(self, offer: dict[str, Any], volume: str) -> _Outcome:
        """Start ``offer``, or join it if DSM is already at it, and follow it to its end or to
        the call's."""
        package = str(offer["id"])
        try:
            status = await self._status(package)
            if not _going(status) and package != self.arriving:
                await self._start(offer, volume)
                status = await self._status(package)
        except SynologyError as e:
            self.call.fail(e)
        while _going(status):
            if not self.call.deadline.has(_RESERVE + _POLL):
                return _Outcome(None, _progress(status))
            await asyncio.sleep(_POLL)
            try:
                status = await self._status(package)
            except (SynologyError, httpx.TransportError):
                # The install goes on without us: its end is read from the installed list.
                return _Outcome(None, "not known: DSM stopped answering")
        while True:
            now = await self.call.again(package)
            busy = now is not None and now.state.partition(",")[0] in BUSY
            if not busy or not self.call.deadline.has(_RESERVE):
                break
            await asyncio.sleep(_POLL)
        done = now is not None and version_key(now.raw.get("version")) >= version_key(
            offer.get("version")
        )
        return _Outcome(now if done else None)

    async def run(self, offers: list[dict[str, Any]], volume: str) -> str:
        lines: list[str] = []
        for n, offer in enumerate(offers):
            if n and not self.call.deadline.has(_RESERVE * 2):
                return self._unfinished(lines, offers[n:], "not started")
            outcome = await self.install(offer, volume)
            if outcome.progress:
                return self._unfinished(lines, offers[n:], outcome.progress)
            if outcome.package is None:
                self._failed(lines, offer)
            now = outcome.package
            before = self.installed.get(now.id)
            was = f", from {before.version}" if before else ""
            lines.append(
                f"{'Updated' if before else 'Installed'} {now.name} ({now.id}), version "
                f"{now.version}{was}: {now.state}."
            )
        return "\n".join(lines)

    def _failed(self, lines: list[str], offer: dict[str, Any]) -> NoReturn:
        done = f" Done before that: {' '.join(lines)}" if lines else ""
        self.call.refuse(
            f"DSM ended it without {_title(offer)} version {offer.get('version')} being "
            f"installed, and doesn't say why.{done}",
            "Check the NAS's free space and internet connection. Package Center shows the "
            "reason when the user installs it there.",
            code=ErrorCode.UNAVAILABLE,
        )

    def _unfinished(self, lines: list[str], left: list[dict[str, Any]], progress: str) -> str:
        name = _title(left[0])
        more = [f"Not started yet: {', '.join(_title(o) for o in left[1:])}."] if left[1:] else []
        return "\n".join(
            [
                *lines,
                f"Still going: {name} ({progress}). The NAS carries on with {name} by itself."
                if progress != "not started"
                else f"Not started yet: {name}.",
                *more,
                "Call this tool again with the same arguments, when the user asks, to follow it"
                + (" and start the rest." if more or progress == "not started" else "."),
            ]
        )


async def install_package(
    client: DsmClient, package: str, volume: str | None = None, include_others: bool = False
) -> str:
    call = PackageCall(client, "Install package")
    refuse_empty(call.operation, package)
    installed = await call.installed()
    catalog = await call.deadline.cut(need_catalog(client, call.operation))
    names = package_names(installed, catalog)
    found = resolve(call.operation, package, names, CatalogAnswer(catalog, True))
    mine = next((p for p in installed if p.id == found), None)
    if mine and mine.state.partition(",")[0] != "installing":
        newer = " update_package updates it." if catalog.update_for(mine) else ""
        return (
            f"{mine.name} is already installed: version {mine.version}, {mine.state}. Nothing was "
            f"changed.{newer}"
        )
    offer = catalog.stable.get(found)
    if offer is None:
        call.refuse(
            f"{names[found]} is only in the catalog as a beta.",
            "Betas have terms of their own: ask the user to install it in Package Center.",
            code=ErrorCode.NOT_SUPPORTED,
        )
    # One DSM is installing right now is in the list already, and is still an install here.
    others = [p for p in installed if p is not mine]
    installer = _Installer(call, catalog, others, mine.id if mine else "")
    offers = await installer.queue(offer, include_others)
    return await installer.run(offers, await installer.volume(offer, volume))


async def update_package(client: DsmClient, package: str, include_others: bool = False) -> str:
    call = PackageCall(client, "Update package")
    mine, installed = await call.find(package)
    catalog = await call.deadline.cut(need_catalog(client, call.operation))
    offer = catalog.stable.get(mine.id)
    if catalog.get(mine.id) is None:
        call.refuse(
            f"{mine.name} isn't in Synology's catalog, so this can't tell whether it has an "
            "update.",
            "Ask the user to check Package Center, or the package's own publisher.",
            code=ErrorCode.NOT_SUPPORTED,
        )
    if not offer or version_key(offer.get("version")) <= version_key(mine.raw.get("version")):
        beta = " A newer beta is in Package Center." if catalog.update_for(mine) else ""
        return f"{mine.name} is up to date: version {mine.version}. Nothing was changed.{beta}"
    if mine.state.partition(",")[0] == "starting":
        call.refuse_busy(mine)
    installer = _Installer(call, catalog, installed)
    offers = await installer.queue(offer, include_others)
    return await installer.run(offers, await installer.volume(offer, None))
