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

from mcp_synology.core.dsm_values import as_dict, dicts, dsm_str
from mcp_synology.core.errors import ErrorCode, SynologyError
from mcp_synology.core.formatting import synology_error_response
from mcp_synology.modules.containers.control import GONE, labels_of, unnamed_volumes
from mcp_synology.modules.containers.helpers import (
    CONTAINER,
    HUB,
    IMAGE,
    is_running,
    program,
    raw_ask,
    split_host,
    why,
)
from mcp_synology.modules.containers.image_changes import ImageCall, image_names
from mcp_synology.modules.containers.images import short_id, users_of
from mcp_synology.modules.containers.ports import PORT_LIST, ports_of, taken

if TYPE_CHECKING:
    from collections.abc import Iterable

    from mcp_synology.core.client import DsmClient

_POLL = 1.0
_RESERVE = 10.0  # kept back for the reads after the update
_NO_TASK = 117
# DSM leaves a container made again under its old name out of its list for about 0.3 seconds.
_RELISTED = 2.0

# Docker's own names for what DSM keeps, whatever it's set to; a setting with a rule of its own
# (`_losses`) is here too. Add one only after measuring it, and seeing that it was really set
# before the update: vdsm's kernel drops some, such as BlkioWeight, with only a warning.
_HOST = (
    "Annotations AutoRemove Binds CapAdd CapDrop CgroupParent CgroupnsMode ConsoleSize "
    "CpuShares CpusetCpus DeviceCgroupRules Devices Dns DnsOptions DnsSearch ExtraHosts GroupAdd "
    "Init IpcMode Links LogConfig MaskedPaths Memory MemoryReservation MemorySwap MemorySwappiness "
    "Mounts NetworkMode OomKillDisable OomScoreAdj PidMode PortBindings Privileged "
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
# Of a container's connection to a network: what Docker fills in, and what `_network_losses` checks.
_CONNECTED = frozenset(
    {
        *("Aliases", "DNSNames", "EndpointID", "Gateway", "GlobalIPv6Address"),
        *("GlobalIPv6PrefixLen", "IPAMConfig", "IPAddress", "IPPrefixLen"),
        *("IPv6Gateway", "Links", "MacAddress", "NetworkID"),
    }
)
_FOR_A_NOTE = 5.0  # seconds at most for a read that only a note needs
_SHORT_ID = re.compile(r"[0-9a-f]{12}")  # an update leaves the old container's as a name
_COPY = ".syno.bak"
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


def _network_losses(name: str, details: dict[str, Any]) -> list[str]:
    config = as_dict(details.get("Config"))
    networks = as_dict(as_dict(details.get("NetworkSettings")).get("Networks"))
    found = []
    if len(networks) > 1:
        found.append(f"{name} is on more than one network, which DSM's update fails on")
    own = {str(config.get("Hostname")), name}
    ends = [as_dict(n) for n in networks.values()]
    names = {str(a) for end in ends for a in end.get("Aliases") or []} - own
    others = sorted(n for n in names if not _SHORT_ID.fullmatch(n))
    if others:
        found.append(f"{name} would lose its other names on its network ({', '.join(others)})")
    if links := [str(x) for end in ends for x in end.get("Links") or []]:
        found.append(f"{name} would lose its links on its network ({', '.join(links)})")
    unknown = [k for end in ends for k in _unknown(as_dict(end.get("IPAMConfig")), _FIXED_IP)]
    unknown += [k for end in ends for k in _unknown(end, _CONNECTED)]
    if unknown:
        found.append(_not_measured(name, unknown))
    return found


def _project(details: dict[str, Any]) -> str:
    return str(labels_of(details).get("com.docker.compose.project") or "")


def _picks_a_port(details: dict[str, Any]) -> bool:
    """Whether Docker picks one of its ports on the NAS, which it does anew at each start."""
    host = as_dict(details.get("HostConfig"))
    bound = [b for ports in as_dict(host.get("PortBindings")).values() for b in dicts(ports)]
    if host.get("NetworkMode") == "host":
        return False
    return bool(host.get("PublishAllPorts")) or any(
        str(b.get("HostPort") or "0") == "0" or "-" in str(b["HostPort"]) for b in bound
    )


def _not_measured(name: str, settings: list[str]) -> str:
    return f"{name} has settings DSM isn't known to keep ({', '.join(settings)})"


def _lost(details: dict[str, Any], host: dict[str, Any], config: dict[str, Any]) -> list[str]:
    """What DSM was seen to drop of a container, or to fail on."""
    links, volumes = host.get("Links") or [], unnamed_volumes(details)
    memory, swap = host.get("Memory") or 0, host.get("MemorySwap") or 0
    checks = {
        "is paused, and would run again": as_dict(details.get("State")).get("Paused"),
        f"is linked to other containers ({len(links)}), and wouldn't start": links,
        "is set up to be removed once it stops, so it would be gone": host.get("AutoRemove"),
        f"keeps data in a volume without a name ({', '.join(volumes)}), and would start with an "
        "empty one": volumes,
        "uses the NAS's own hostname, and would stay on the old image": host.get("UTSMode"),
        "would lose its fixed MAC address": config.get("MacAddress"),
        "would get another swap limit, twice its memory limit": swap not in (0, 2 * memory),
    }
    return [what for what, applies in checks.items() if applies]


def _losses(name: str, details: dict[str, Any]) -> list[str]:
    """Why DSM can't be trusted to make this container again as it is."""
    host, config = as_dict(details.get("HostConfig")), as_dict(details.get("Config"))
    found = [f"{name} {what}" for what in _lost(details, host, config)]
    found += _network_losses(name, details)
    unknown = _unknown(host, _KEPT_HOST) + _unknown(config, _KEPT_CONFIG | _IMAGES_OWN)
    if unknown:
        found.append(_not_measured(name, unknown))
    return found


_PACKAGE = "A package's container is updated with the package, in Package Center."
_PROJECT = (
    "For a project's container, use pull_container_image and then build_container_project (it "
    "needs allow_create). Containers outside the project then stay on the old image, and this "
    "tool can't update them any more. Container Manager may go on showing an update until DSM "
    "looks again, within a day: don't call this again for it."
)
_LEFT_COPY = (
    "For DSM's copy of a container, look at it with get_container. Once the user says nothing in "
    "it is needed, delete_container deletes it, and the update can be tried again."
)
_RESTART = (
    "For a restart rule, the user can take always instead, which an update keeps: edit_container "
    "with auto_restart false and then true sets it while the container runs (it needs "
    "allow_create)."
)
_OTHER = (
    "The user can change what's named here first: start a paused container again, or make one "
    "again without that setting, keeping its data. Or they press Update in Container Manager and "
    "accept what's named here."
)


_Start = tuple[list[str], list[str]]  # an entry point, and the command it gets


def _start(entry: object, command: object) -> _Start:
    first, rest = ([str(w) for w in x] if isinstance(x, list) else [] for x in (entry, command))
    return first, rest


_OPTIONS = "options"


def _shown(words: list[str]) -> str:
    """A command's first word, unless it's an option, which can hold a password."""
    if not words:
        return "none"
    return _OPTIONS if words[0].startswith("-") else program(words[0])


class _Update(ImageCall):
    """One update: ``users`` are the image's containers, ``before`` every container there is."""

    def __init__(self, client: DsmClient) -> None:
        super().__init__(client, "Update container image")
        self.users: list[str] = []
        self.before: dict[str, dict[str, Any]] = {}
        self.old = ""
        self.tags: list[str] = []  # the old image's other names
        self.ports: list[str] = []  # the containers that may get another port
        self.starts: dict[str, _Start] = {}  # each container's command
        self.first: _Start | None = None  # the old image's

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
        # Reading each one is needed for more than this check: it also has DSM write its file of
        # the container anew. With that of an earlier one of the name, the update leaves it behind.
        read = await asyncio.gather(*map(self._read, names))
        replies = {n: r for n, r in zip(names, read, strict=True) if r is not None}
        self.users = [u for u in self.users if u in replies]
        ids = {str(as_dict(replies[u].get("details")).get("Id")): u for u in self.users}
        for user in self.users:
            config = as_dict(as_dict(replies[user].get("details")).get("Config"))
            self.starts[user] = _start(config.get("Entrypoint"), config.get("Cmd"))
        found = self._in_the_way(replies, ids) | await self._taken_ports(replies)
        if any(found.values()):
            said = "; ".join(reason for reasons in found.values() for reason in reasons)
            advice = [what for what, reasons in found.items() if reasons]
            self.refuse(
                f"DSM makes every container of the image again, and {said}. Nothing was changed.",
                " ".join(["Tell the user what stands in the way.", *advice]),
                ErrorCode.NOT_SUPPORTED,
            )

    async def _taken_ports(self, replies: dict[str, dict[str, Any]]) -> dict[str, list[str]]:
        """The containers DSM couldn't make again, or start again, for their ports. A project's
        or a package's is refused anyway."""
        details = {
            u: as_dict(replies[u].get("details"))
            for u in self.users
            if not as_dict(replies[u].get("profile")).get("is_package")
        }
        wanted = {
            u: ports for u, d in details.items() if not _project(d) and (ports := ports_of(d))
        }
        if not wanted:
            return {}
        failed = "DSM gave none"  # it always has its own services
        listed = []
        try:
            ask = raw_ask(self.client, self.operation, PORT_LIST, "load")
            listed = dicts(as_dict(await self.deadline.cut(ask)).get("port_info"))
        except (SynologyError, httpx.TransportError) as e:
            failed = why(e).rstrip(".")
        if not listed:
            self.refuse(
                f"DSM's list of the ports in use couldn't be read ({failed}), and a "
                "container whose port is taken would be left stopped. Nothing was changed.",
                "Try again.",
            )
        return taken(wanted, listed, self.before)

    def _in_the_way(
        self, replies: dict[str, dict[str, Any]], ids: dict[str, str]
    ) -> dict[str, list[str]]:
        """What stops the update, by the advice that fits it."""
        found: dict[str, list[str]] = {
            advice: [] for advice in (_PACKAGE, _PROJECT, _LEFT_COPY, _RESTART, _OTHER)
        }
        for name, reply in replies.items():
            details = as_dict(reply.get("details"))
            found[_OTHER] += self._leans_on(name, details, ids)
            if name not in self.users:
                continue
            if as_dict(reply.get("profile")).get("is_package"):
                found[_PACKAGE].append(f"{name} belongs to a DSM package, which looks after it")
                continue
            if project := _project(details):  # a build makes it again with all its settings
                found[_PROJECT].append(
                    f"{name} is part of project {project}, and would lose its name there"
                )
                continue
            if f"{name}{_COPY}" in replies:
                found[_LEFT_COPY].append(
                    f"{name}{_COPY}, DSM's copy of {name} from an update that failed, is still "
                    f"there, so {name} would be left stopped"
                )
            rule = as_dict(as_dict(details.get("HostConfig")).get("RestartPolicy")).get("Name")
            if rule not in _NO_RESTART:
                found[_RESTART].append(f"{name} would lose its restart rule ({rule})")
            self.ports += [name] * _picks_a_port(details)
            image = str(self.before[name].get("image"))
            if _full(image) != _full(self.name):
                found[_OTHER].append(f"{name} was made from {image}, and would stay on the old one")
            found[_OTHER] += _losses(name, details)
        return found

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
            elif name in self.users and not _project(details):
                found.append(_not_measured(name, [f"another container's {what}"]))
        for link in host.get("Links") or [] if name not in self.users else []:
            if user := self._named(str(link).partition(":")[0].strip("/")):
                found.append(f"{name} is linked to {user}, and couldn't start again")
        return found

    def _named(self, name: str) -> str:
        return name if name in self.users else ""

    async def start_of(self, image: str) -> _Start | None:
        """How an image starts, or None when that can't be read: it's only for a note."""
        try:
            ask = raw_ask(self.client, self.operation, IMAGE, "get", {"identity": dsm_str(image)})
            found = as_dict(await self.deadline.cut(ask, _FOR_A_NOTE))
        except (SynologyError, httpx.TransportError, ToolError):
            return None
        return _start(found.get("entrypoint"), found.get("cmd"))

    def _old_starts(self, done: list[str], new: _Start | None) -> tuple[list[str], str]:
        """The containers that start as the old image did, where the new one starts another way;
        and a note of it. DSM keeps what the old image set. An entry point it left empty comes
        from the new one, and a command only when there was no entry point either."""
        old = self.first
        if old is None or new is None:
            return [], " Whether the new image starts with another command couldn't be read."
        entry = bool(old[0]) and old[0] != new[0]
        command = any(old) and old[1] != new[1]
        names = [
            u
            for u in done
            if self.starts[u][0] == old[0] and (entry or (command and self.starts[u][1] == old[1]))
        ]
        if not names:
            return [], ""
        part = 0 if entry else 1  # mariadb's entry point is the same, and what it runs isn't
        before, now = _shown(old[part]), _shown(new[part])
        if before == now:
            now = "other options" if now == _OPTIONS else f"{now} with other arguments"
        return names, (
            f" Still with the old image's command ({before}), where the new image has {now}: "
            f"{', '.join(names)}. One may stop because of it: list_containers shows whether it "
            "still runs."
        )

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
                "have failed, there was nothing newer, or an earlier update is still at work on "
                "its containers. They may have been restarted.",
                "list_container_events may show the reason.",
            )
        try:
            after = {str(c.get("name")): c for c in await self.containers()}
            if set(self.users) - set(after):  # left out of the list for a moment, or gone
                await asyncio.sleep(_RELISTED)
                after = {str(c.get("name")): c for c in await self.containers()}
        except (httpx.TransportError, ToolError):
            self.refuse(
                f"{self.name} was updated, but its containers couldn't be read afterward.",
                "Look at them with list_containers.",
            )
        new = await self.start_of(str(now.get("id"))) if self.users else None
        left = {n for i in images for n in image_names(i)}
        self.tags = [t for t in self.tags if t not in left]  # those that went with it
        return self._told(now, after, any(i.get("id") == self.old for i in images), new)

    def _told(
        self,
        now: dict[str, Any],
        after: dict[str, dict[str, Any]],
        there: bool,
        new: _Start | None,
    ) -> str:
        gone = [u for u in self.users if u not in after]
        done = [u for u in self.users if u in after and after[u].get("ImageID") != self.old]
        kept = [u for u in self.users if u in after and u not in done]
        down = [
            u for u in [*done, *kept] if is_running(self.before[u]) and not is_running(after[u])
        ]
        left = [n for n in after if n.endswith(_COPY) and n not in self.before]
        wrong = {
            "still on the old image": kept,
            "gone": gone,
            "not running any more": down,
            "DSM's copy from before the update is still there": left,
        }
        bad = [f"{what}: {', '.join(names)}" for what, names in wrong.items() if names]
        notes, helps = "" if self.users else " No container uses it.", ""
        if done:
            notes = (
                f" Made again from it: {', '.join(done)}. Files changed inside them are gone; "
                "folders and named volumes stay. They keep what the old image set, such as its "
                "command, variables (a version number, say) and labels. One without a CPU "
                "priority now has medium."
            )
            olds, note = self._old_starts(done, new)
            notes += note
            if stopped := [u for u in down if u in olds]:
                helps = (
                    f" The old command is the likely reason {', '.join(stopped)} isn't running: "
                    "get_container shows Docker's error, and get_container_log the program's. A "
                    "container made again from the new image, with the same settings but no "
                    "command, gets the new one (create_container, which needs allow_create)."
                )
        if ports := [u for u in self.ports if u in done and is_running(after[u])]:
            notes += f" Docker picked a port of {', '.join(ports)} anew: get_container shows it."
        if not there and not kept:
            notes += " The old image was deleted."
        if self.tags:
            notes += (
                f" Its other tag went with it: {', '.join(self.tags)}. pull_container_image "
                "downloads it again, if the registry has it."
            )
        if bad:
            self.refuse(
                f"the image {self.name} was updated, but not every container followed: "
                f"{'; '.join(bad)}.{notes}",
                f"Tell the user. list_container_events and get_container show more.{helps}",
            )
        return f"Updated {self.name} (now {short_id(now)}).{notes}"


async def update_container_image(client: DsmClient, image: str) -> str:
    call = _Update(client)
    call.needs_72()
    images = await call.images()
    found, tag = await call.choose(image, images)
    call.old = str(found.get("id"))
    # Docker deletes an image by its ID with one more tag, and not with two, nor with another
    # repository's name for it.
    same = [n for i in images if i.get("id") == call.old for n in image_names(i)]
    call.tags = [n for n in same if n != call.name]
    if tag != "latest":
        call.refuse(
            f"DSM only updates images with the tag latest, not {call.name}. Nothing was changed.",
            "pull_container_image downloads a newer build of this tag, or another tag. Containers "
            "stay on their image until they're made again.",
            ErrorCode.NOT_SUPPORTED,
            param="image",
            value=image,
        )
    if not found.get("upgradable"):
        host, _ = split_host(str(found.get("repository")))
        looks = f"It isn't known to look for images from {host}" if host else "It looks once a day"
        return (
            f"Container Manager has found no update for {call.name}, so nothing was changed. "
            f"{looks}. pull_container_image gets the newest image now, but its containers stay on "
            "the old one, and after that this tool can't update them: only building a project "
            "moves the project's own."
        )
    await call.find_users(found)
    await call.refuse_a_loss()
    call.first = await call.start_of(call.old) if call.users else None
    try:
        params = {"repository": dsm_str(str(found.get("repository")))}
        started = as_dict(await call.send("upgrade_start", params))
    except SynologyError as e:
        synology_error_response(call.operation, e)
    if not await call.follow(str(started.get("task_id") or "")):
        one = call.tags if len(call.tags) == 1 and call.tags[0] in image_names(found) else []
        tag = "".join(f" The old image's other tag may go too: {t}." for t in one)
        return (
            f"The NAS is still updating {call.name}: it downloads the image, then makes these "
            f"containers again: {', '.join(call.users) or 'none'}. It goes on without this call, "
            "and can't be stopped from here. They keep the old image's command, so one may not "
            f"start on the new image.{tag} When the user asks, "
            "list_container_images shows which containers use the new image, list_containers "
            "whether they run, and get_container why one doesn't; don't start it again before."
        )
    return await call.result()
