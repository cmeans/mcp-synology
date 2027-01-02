"""Updating an image and its containers, as Container Manager's Update button does.

DSM makes every container of the image again, drops some of their settings and doesn't say so. So
a container is only updated when each setting it has is one DSM was seen to keep: a setting nobody
measured stops the update, as a known loss does (docs/specs/containers-module-spec.md, "Updating
an image")."""

from __future__ import annotations

import asyncio
import re
from typing import TYPE_CHECKING, Any

import httpx
from mcp.server.mcpserver.exceptions import ToolError

from mcp_synology.core.dsm_values import as_dict, dsm_str
from mcp_synology.core.errors import ErrorCode, SynologyError
from mcp_synology.core.formatting import synology_error_response
from mcp_synology.modules.containers.control import GONE, labels_of, unnamed_volumes
from mcp_synology.modules.containers.helpers import (
    CONTAINER,
    HUB,
    IMAGE,
    is_running,
    raw_ask,
    split_host,
    why,
)
from mcp_synology.modules.containers.image_changes import ImageCall, image_names
from mcp_synology.modules.containers.images import short_id, users_of

if TYPE_CHECKING:
    from collections.abc import Iterable

    from mcp_synology.core.client import DsmClient

_POLL = 1.0
_RESERVE = 10.0  # kept back for the reads after the update
_NO_TASK = 117
# DSM leaves a container made again under its old name out of its list for about 0.3 seconds.
_RELISTED = 2.0

# Docker's own names for what DSM keeps, whatever it's set to; a setting with a rule of its own
# (`_losses`) is here too. Add one only after measuring it.
_HOST = (
    "Annotations AutoRemove Binds BlkioWeight CapAdd CapDrop CgroupParent CgroupnsMode ConsoleSize "
    "CpuShares CpusetCpus DeviceCgroupRules Devices Dns DnsOptions DnsSearch ExtraHosts GroupAdd "
    "Init IpcMode Links LogConfig MaskedPaths Memory MemoryReservation MemorySwap MemorySwappiness "
    "Mounts NetworkMode OomKillDisable OomScoreAdj PidMode PidsLimit PortBindings Privileged "
    "PublishAllPorts ReadonlyPaths ReadonlyRootfs RestartPolicy Runtime SecurityOpt ShmSize "
    "StorageOpt Sysctls Tmpfs UTSMode Ulimits UsernsMode VolumesFrom"
)
_CONFIG = (
    "AttachStderr AttachStdin AttachStdout Cmd Domainname Entrypoint Env ExposedPorts Healthcheck "
    "Hostname Image Labels MacAddress OpenStdin StdinOnce StopSignal StopTimeout Tty User Volumes "
    "WorkingDir"
)
_KEPT_HOST, _KEPT_CONFIG = frozenset(_HOST.split()), frozenset(_CONFIG.split())
# What an image sets by itself, which a container only repeats.
_IMAGES_OWN = frozenset({"OnBuild", "Shell", "ArgsEscaped"})
_FIXED_IP = frozenset({"IPv4Address", "IPv6Address"})
_SHORT_ID = re.compile(r"[0-9a-f]{12}")  # an update leaves the old container's as a name
_NO_RESTART = (None, "", "no", "always")
_SHARED = {"NetworkMode": "network", "PidMode": "processes", "IpcMode": "memory (IPC)"}


def _full(name: str) -> str:
    """An image's name as Docker reads it: without Docker Hub's address, and with its tag."""
    host, rest = split_host(name)
    full = rest.removeprefix("library/") if host in HUB or not host else f"{host}/{rest}"
    return full if ":" in full.rpartition("/")[2] else f"{full}:latest"


def _unknown(settings: dict[str, Any], kept: Iterable[str]) -> list[str]:
    """The settings that have a value and aren't among those DSM is known to keep."""
    return sorted(k for k, v in settings.items() if v and k not in kept)


def _network_losses(name: str, details: dict[str, Any], project: object) -> list[str]:
    config = as_dict(details.get("Config"))
    networks = as_dict(as_dict(details.get("NetworkSettings")).get("Networks"))
    found = []
    if len(networks) > 1:
        found.append(f"{name} is on more than one network, which DSM's update fails on")
    own = {str(config.get("Hostname")), name}
    ends = [as_dict(n) for n in networks.values()]
    names = {str(a) for end in ends for a in end.get("Aliases") or []} - own
    others = sorted(n for n in names if not _SHORT_ID.fullmatch(n))
    if others and not project:
        found.append(f"{name} would lose its other names on its network ({', '.join(others)})")
    unknown = [k for end in ends for k in _unknown(as_dict(end.get("IPAMConfig")), _FIXED_IP)]
    unknown += ["DriverOpts" for end in ends if end.get("DriverOpts")]
    if unknown:
        found.append(_not_measured(name, unknown))
    return found


def _not_measured(name: str, settings: list[str]) -> str:
    return f"{name} has settings DSM isn't known to keep ({', '.join(settings)})"


def _lost(details: dict[str, Any], host: dict[str, Any], config: dict[str, Any]) -> list[str]:
    """What DSM was seen to drop of a container, or to fail on."""
    links, volumes = host.get("Links") or [], unnamed_volumes(details)
    rule = as_dict(host.get("RestartPolicy")).get("Name")
    memory, swap = host.get("Memory") or 0, host.get("MemorySwap") or 0
    checks = {
        "is paused, and would run again": as_dict(details.get("State")).get("Paused"),
        f"is linked to other containers ({len(links)}), and wouldn't start": links,
        "is set up to be removed once it stops, so it would be gone": host.get("AutoRemove"),
        f"keeps data in a volume without a name ({', '.join(volumes)}), and would start with an "
        "empty one": volumes,
        f"would lose its restart rule ({rule})": rule not in _NO_RESTART,
        "uses the NAS's own hostname, and would stay on the old image": host.get("UTSMode"),
        "would lose its fixed MAC address": config.get("MacAddress"),
        "would get another swap limit, twice its memory limit": swap not in (0, 2 * memory),
    }
    return [what for what, applies in checks.items() if applies]


def _losses(name: str, reply: dict[str, Any]) -> list[str]:
    """Why DSM can't be trusted to make this container again as it is."""
    details = as_dict(reply.get("details"))
    host, config = as_dict(details.get("HostConfig")), as_dict(details.get("Config"))
    if as_dict(reply.get("profile")).get("is_package"):
        return [f"{name} belongs to a DSM package, which looks after it"]
    project = labels_of(details).get("com.docker.compose.project")
    found = [f"{name} is part of project {project}, and would lose its name there"] * bool(project)
    found += [f"{name} {what}" for what in _lost(details, host, config)]
    found += _network_losses(name, details, project)
    unknown = _unknown(host, _KEPT_HOST) + _unknown(config, _KEPT_CONFIG | _IMAGES_OWN)
    if unknown:
        found.append(_not_measured(name, unknown))
    return found


class _Update(ImageCall):
    """One update: ``users`` are the image's containers, ``before`` every container there is."""

    def __init__(self, client: DsmClient) -> None:
        super().__init__(client, "Update container image")
        self.users: list[str] = []
        self.before: dict[str, dict[str, Any]] = {}
        self.old = ""

    async def _read(self, name: str) -> dict[str, Any] | None:
        """A container's details, or None when it's gone by now."""
        params = {"name": dsm_str(name)}
        try:
            ask = raw_ask(self.client, self.operation, CONTAINER, "get", params)
            return as_dict(await self.deadline.cut(ask))
        except SynologyError as e:
            if e.code in GONE:
                return None
            reason = why(e)
        except httpx.TransportError as e:
            reason = why(e)
        self.refuse(
            f"{name} couldn't be read ({reason.rstrip('.')}), and an update may break it. Nothing "
            "was changed.",
            f"Look at it with get_container {name}, then try again.",
        )

    async def find_users(self, image: dict[str, Any]) -> None:
        """Every container there is, and the image's. DSM's update takes one its list leaves out
        too, so the list is read twice."""
        listed = await self.containers()
        await asyncio.sleep(_RELISTED)
        self.before = {str(c.get("name")): c for c in [*listed, *await self.containers()]}
        self.users = users_of(image, list(self.before.values()))

    async def refuse_a_loss(self) -> None:
        names = list(self.before)
        read = await asyncio.gather(*map(self._read, names))
        replies = {n: r for n, r in zip(names, read, strict=True) if r is not None}
        self.users = [u for u in self.users if u in replies]
        ids = {str(as_dict(replies[u].get("details")).get("Id")): u for u in self.users}
        problems: list[str] = []
        for name, reply in replies.items():
            if name in self.users:
                image = str(self.before[name].get("image"))
                if _full(image) != _full(self.name):
                    problems.append(f"{name} was made from {image}, and would stay on the old one")
                problems += _losses(name, reply)
            problems += self._leans_on(name, as_dict(reply.get("details")), ids)
        if problems:
            self.refuse(
                f"DSM makes every container of the image again, and {'; '.join(problems)}. "
                "Nothing was changed.",
                "Tell the user what stands in the way. A project's container gets the new image "
                "from pull_container_image and then build_container_project; the image's other "
                "containers stay on the old one. For the rest, the user can change or remake the "
                "container first, or press Update in Container Manager and lose those settings.",
                ErrorCode.NOT_SUPPORTED,
            )

    def _leans_on(self, name: str, details: dict[str, Any], ids: dict[str, str]) -> list[str]:
        """How another container of any image needs one that's made again."""
        host = as_dict(details.get("HostConfig"))
        found = []
        for mode, what in _SHARED.items():
            kind, _, whose = str(host.get(mode) or "").partition(":")
            if kind != "container":
                continue
            if user := ids.get(whose) or self._named(whose):
                found.append(f"{name} shares {user}'s {what}, and would stop working")
            elif name in self.users:
                found.append(_not_measured(name, [f"another container's {what}"]))
        for link in host.get("Links") or [] if name not in self.users else []:
            if user := self._named(str(link).partition(":")[0].strip("/")):
                found.append(f"{name} is linked to {user}, and couldn't start again")
        return found

    def _named(self, name: str) -> str:
        return name if name in self.users else ""

    async def follow(self, task: str) -> bool:
        """Waits for the update; False when it's still at work and time has run out. Its end says
        nothing of how it went, and DSM forgets it soon after."""
        params = {"task_id": dsm_str(task)}
        while self.deadline.has(_RESERVE + _POLL):
            call = raw_ask(self.client, self.operation, IMAGE, "upgrade_status", params)
            try:
                status = as_dict(await self.deadline.cut(call))
            except SynologyError as e:
                if e.code == _NO_TASK:
                    return True
                self._unread(why(e), False)
            except httpx.TransportError as e:
                self._unread(why(e), True)
            except ToolError:
                self._unread("Container Manager stopped answering", False)
            if status.get("finished") is not False:
                return True
            await asyncio.sleep(_POLL)
        return False

    async def result(self) -> str:
        """What became of the image and its containers, from their IDs."""
        images = await self.read()
        now = next((i for i in images if self.name in image_names(i)), None)
        if now is None:
            self.refuse(
                f"DSM ended the update, but lists no {self.name} now.",
                "Look with list_container_images and list_containers.",
            )
        if now.get("id") == self.old:
            self.refuse(
                f"{self.name} is still the same image, and DSM doesn't say why: the download may "
                "have failed, or there was nothing newer. Its containers may have been restarted.",
                "list_container_events may show the reason.",
            )
        try:
            after = {str(c.get("name")): c for c in await self.containers()}
        except (httpx.TransportError, ToolError):
            self.refuse(
                f"{self.name} was updated, but its containers couldn't be read afterward.",
                "Look at them with list_containers.",
            )
        return self._told(now, after, any(i.get("id") == self.old for i in images))

    def _told(self, now: dict[str, Any], after: dict[str, dict[str, Any]], there: bool) -> str:
        gone = [u for u in self.users if u not in after]
        done = [u for u in self.users if u in after and after[u].get("ImageID") != self.old]
        kept = [u for u in self.users if u in after and u not in done]
        down = [
            u for u in [*done, *kept] if is_running(self.before[u]) and not is_running(after[u])
        ]
        left = [n for n in after if n.endswith(".syno.bak") and n not in self.before]
        wrong = {
            "still on the old image": kept,
            "gone": gone,
            "not running any more": down,
            "DSM's copy from before the update is still there": left,
        }
        bad = [f"{what}: {', '.join(names)}" for what, names in wrong.items() if names]
        notes = "" if self.users else " No container uses it."
        if done:
            notes = (
                f" Made again from it: {', '.join(done)}. Files changed inside them are gone; "
                "folders and named volumes stay. They keep the variables the old image set, such "
                "as a version number. One without a CPU priority now has medium."
            )
        if not there and not kept:
            notes += " The old image was deleted."
        if bad:
            self.refuse(
                f"the image {self.name} was updated, but not every container followed: "
                f"{'; '.join(bad)}.{notes}",
                "Tell the user. list_container_events and get_container show more.",
            )
        return f"Updated {self.name} (now {short_id(now)}).{notes}"


async def update_container_image(client: DsmClient, image: str) -> str:
    call = _Update(client)
    call.needs_72()
    found, tag = await call.choose(image, await call.images())
    call.old = str(found.get("id"))
    if tag != "latest":
        call.refuse(
            f"DSM only updates images with the tag latest, not {call.name}. Nothing was changed.",
            "pull_container_image downloads a newer build of this tag, or another tag.",
            ErrorCode.NOT_SUPPORTED,
            param="image",
            value=image,
        )
    if not found.get("upgradable"):
        host, _ = split_host(str(found.get("repository")))
        looks = f"It doesn't look for images from {host}" if host else "It looks once a day"
        return (
            f"Container Manager has found no update for {call.name}, so nothing was changed. "
            f"{looks}. pull_container_image looks now, and leaves containers on the old image."
        )
    await call.find_users(found)
    await call.refuse_a_loss()
    try:
        params = {"repository": dsm_str(str(found.get("repository")))}
        started = as_dict(await call.send("upgrade_start", params))
    except SynologyError as e:
        synology_error_response(call.operation, e)
    if not await call.follow(str(started.get("task_id") or "")):
        return (
            f"The NAS is still updating {call.name}: it downloads the image, then makes these "
            f"containers again: {', '.join(call.users) or 'none'}. It goes on without this call, "
            "and can't be stopped from here. When the user asks, list_container_images shows "
            "which containers use the new image; don't start it again before."
        )
    return await call.result()
