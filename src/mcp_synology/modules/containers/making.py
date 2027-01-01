"""create_container and edit_container, which `allow_create` turns on.

DSM says success of settings it left out: a folder it can't map is dropped and the container
starts without it. So a container is made without starting it, read back, and only then started
(docs/specs/containers-module-spec.md, "Making a container")."""

from __future__ import annotations

import json
import posixpath
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal, NoReturn

import httpx
from mcp.server.mcpserver.exceptions import ToolError

from mcp_synology.core.dsm_values import as_dict, dicts, dsm_str
from mcp_synology.core.errors import ErrorCode, SynologyError
from mcp_synology.core.formatting import error_response, format_size, synology_error_response
from mcp_synology.core.nas_paths import check_parts
from mcp_synology.core.sizes import parse_human_size
from mcp_synology.modules.containers.control import (
    DOWN,
    ContainerCall,
    container_code,
    docker_message,
    refused,
    started_reply,
)
from mcp_synology.modules.containers.helpers import (
    NETWORK,
    ask,
    docker_state,
    is_71,
    names_of,
    not_found,
    refuse_empty,
    state_word,
    why,
)
from mcp_synology.modules.containers.images import UNTAGGED, pick_image, read_images

if TYPE_CHECKING:
    from collections.abc import Sequence

    from mcp_synology.core.client import DsmClient

Priority = Literal["low", "medium", "high"]
# Container Manager's own three choices, as Docker's CPU shares.
_SHARES: dict[str, int] = {"low": 10, "medium": 50, "high": 90}
_CREATE, _EDIT = "Create container", "Edit container"
_FILES = "SYNO.FileStation.List"
# Docker's own rule. DSM's web server answers 502 to a space in the name.
_NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]+")
_PORT = re.compile(r"(\d{1,5}):(\d{1,5})(?:/(tcp|udp))?")
_VARIABLE = re.compile(r"[^\s=\x00]+")
_ON_A_VOLUME = re.compile(r"/volume\d+(/.+)")
_HOME = re.compile(r"/home(?:/|$)", re.IGNORECASE)
_LEAST_MEMORY = 6 * 1024**2  # Docker's; DSM 7.2 and later raise a lower one without saying so
_NO_RESTART = (None, "", "no")
_WORDS = {
    "memory_limit": "memory limit",
    "cpu_priority": "CPU priority",
    "enable_restart_policy": "restart setting",
}
_DONE = {_CREATE: "created", _EDIT: "changed"}
_NAME_TAKEN, _PORT_TAKEN, _NO_IMAGE = (1000, 1306), 1303, 1401


def _refuse(
    param: str, value: object, reason: str, suggestion: str, operation: str = _CREATE
) -> NoReturn:
    error_response(
        ErrorCode.INVALID_PARAMETER,
        f"{operation} failed: {reason} Nothing was {_DONE[operation]}.",
        retryable=False,
        param=param,
        value=value,
        suggestion=suggestion,
    )


def _name(name: str, param: str, operation: str = _CREATE) -> str:
    if not _NAME.fullmatch(name):
        _refuse(
            param,
            name,
            "Docker doesn't take that name.",
            "Use two or more letters (a to z), digits, `_`, `.` and `-`, starting with a letter "
            "or digit.",
            operation,
        )
    return name


def _environment(given: Sequence[str]) -> list[dict[str, str]]:
    """``NAME=value`` entries. A refusal gives the entry's place, never the entry: its value may
    be a password."""
    found: dict[str, str] = {}
    for place, entry in enumerate(given, 1):
        name, equals, value = entry.partition("=")
        if not equals or not _VARIABLE.fullmatch(name) or "\x00" in value or name in found:
            _refuse(
                "environment",
                f"entry {place}",
                f"entry {place} isn't NAME=value, or names a variable a second time.",
                "Give each variable once, as NAME=value, with no space in the name.",
            )
        found[name] = value
    return [{"key": k, "value": v} for k, v in found.items()]


def _ports(given: Sequence[str]) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for entry in given:
        match = _PORT.fullmatch(entry.strip())
        numbers = [int(n) for n in match.groups()[:2]] if match else [0]
        if match is None or not all(0 < n < 65536 for n in numbers):
            _refuse(
                "ports",
                entry,
                "that isn't a pair of ports.",
                "Give the NAS's port, a colon and the container's port, such as `8080:80`, with "
                "`/udp` after it for UDP.",
            )
        kind = match[3] or "tcp"
        # DSM keeps only the last NAS port of a container's, and Docker can't open one twice.
        sides = (("host_port", "NAS"), ("container_port", "container"))
        for (side, whose), number in zip(sides, numbers, strict=True):
            if any(p[side] == number and p["type"] == kind for p in found):
                _refuse(
                    "ports",
                    entry,
                    f"the {whose}'s port {number}/{kind} is there twice.",
                    "Give each port of the NAS and each port of the container once.",
                )
        found.append({"host_port": numbers[0], "container_port": numbers[1], "type": kind})
    return found


@dataclass
class _Volume:
    """One of ``volumes``: a shared folder's path, or the name of a Docker volume."""

    source: str
    inside: str
    mode: str

    @property
    def binding(self) -> dict[str, str]:
        key = "host_volume_file" if self.source.startswith("/") else "host_absolute_path"
        return {key: self.source, "mount_point": self.inside, "type": self.mode}

    def is_in(self, mount: dict[str, Any]) -> bool:
        """Not a volume of the image's own, which Docker puts there when DSM leaves this out."""
        right = (
            mount.get("Type") == "bind"
            if self.source.startswith("/")
            else mount.get("Name") == self.source
        )
        return right and bool(mount.get("RW")) == (self.mode == "rw")


def _volume(entry: str) -> _Volume:
    source, _, rest = entry.partition(":")
    inside, colon, mode = rest.partition(":")
    # As Docker writes it, for the comparison with what it mounted.
    where = "/" + posixpath.normpath(inside).lstrip("/")
    if not inside.startswith("/") or where == "/" or (colon and mode not in _MODES):
        _refuse(
            "volumes",
            entry,
            "that isn't a folder and where the container sees it.",
            "Give the NAS folder, a colon and the path in the container, such as "
            "`/docker/app:/config`, with `:ro` after it for read only. Docker can't take a "
            "folder with a colon in its name.",
        )
    if source.startswith("/"):
        path = check_parts(source, "volumes", "Write it out from the shared folder: /docker/app.")
        if on_volume := _ON_A_VOLUME.fullmatch(path):
            _refuse(
                "volumes",
                entry,
                "DSM takes a folder by its shared folder, not by its volume, and leaves out any "
                "other.",
                f"Start it with the shared folder, probably {on_volume[1]}.",
            )
        if _HOME.match(path):
            _refuse(
                "volumes",
                entry,
                "DSM leaves /home out of a container: each user sees their own folder under "
                "that name.",
                "Use the folder's place in the homes share, /homes/<user name>/... (ask the user "
                "for the name).",
            )
        source = path
    elif not _NAME.fullmatch(source):
        _refuse(
            "volumes",
            entry,
            "that is neither a NAS folder nor a volume's name.",
            "A NAS folder starts with a slash and its shared folder, such as /docker/app.",
        )
    return _Volume(source, where, mode or "rw")


_MODES = ("ro", "rw")


def _memory(text: str, operation: str) -> int:
    """The limit in bytes; 0 for none."""
    try:
        size = parse_human_size(text)
    except ValueError:
        size = -1
    if size == 0 and re.search("[1-9]", text):  # "0.5B": a limit, not the lack of one
        size = -1
    if size == 0 or _LEAST_MEMORY <= size < 2**63:
        return size
    error_response(
        ErrorCode.INVALID_PARAMETER,
        f"{operation} failed: that isn't a memory limit Docker takes. Nothing was "
        f"{_DONE[operation]}.",
        retryable=False,
        param="memory_limit",
        value=text,
        suggestion="Give at least 6MiB, such as `512MiB` or `2GiB`, or `0` for no limit.",
    )


def _quoted(argument: str) -> str:
    """For ``cmd``, which DSM splits as a shell does. Always quoted: `shlex.quote` leaves an `=`
    bare, and DSM 7.1 refuses that. Not `cmd_v2`, which Container Manager's page sends too: with
    it, DSM 7.2 and later split inside quotes."""
    return "'" + argument.replace("'", "'\"'\"'") + "'"


@dataclass
class Wanted:
    """A container to make, as the caller described it."""

    image: str
    name: str
    command: Sequence[str] = ()
    environment: Sequence[str] = ()
    ports: Sequence[str] = ()
    volumes: Sequence[str] = ()
    network: str = "bridge"
    memory_limit: str = "0"
    cpu_priority: Priority = "medium"
    auto_restart: bool = False
    start: bool = True


@dataclass
class _Making:
    """The checked settings, and DSM's form of them."""

    call: ContainerCall
    wanted: Wanted
    volumes: list[_Volume] = field(default_factory=list)
    profile: dict[str, Any] = field(default_factory=dict)

    async def check(self) -> None:
        """Everything that can be refused before DSM is asked to make it."""
        wanted = self.wanted
        self.call.name = _name(refuse_empty(_CREATE, "name", wanted.name), "name")
        self.volumes = [_volume(v) for v in wanted.volumes]
        self.profile = {
            "name": self.call.name,
            "cmd": " ".join(map(_quoted, wanted.command)),
            "env_variables": _environment(wanted.environment),
            "port_bindings": _ports(wanted.ports),
            "volume_bindings": [v.binding for v in self.volumes],
            "memory_limit": _memory(wanted.memory_limit, _CREATE),
            "cpu_priority": _SHARES[wanted.cpu_priority],
            "enable_restart_policy": wanted.auto_restart,
            "enable_publish_all_ports": False,
            "privileged": False,
            "CapAdd": [],
            "CapDrop": [],
            "links": [],
        }
        self.profile["image"] = await self._image()
        self.profile |= await self._network()
        for volume in self.volumes:
            if volume.source.startswith("/"):
                await self._folder(volume.source)

    async def _image(self) -> str:
        images = await self.call.deadline.cut(read_images(self.call.client, _CREATE))
        wanted = refuse_empty(_CREATE, "image", self.wanted.image)
        download = " Or download it first with pull_container_image."
        found, tag = pick_image(_CREATE, wanted, images, download)
        return str(found.get("id")) if tag == UNTAGGED else f"{found.get('repository')}:{tag}"

    async def _network(self) -> dict[str, Any]:
        operation, wanted = _CREATE, refuse_empty(_CREATE, "network", self.wanted.network)
        if wanted in ("host", "none"):
            if self.wanted.ports:
                _refuse(
                    "ports",
                    list(self.wanted.ports),
                    f"with network {wanted!r}, Docker opens none of them.",
                    "Leave ports out: on `host` the program's own ports are open on the NAS as "
                    "they are. Or use another network.",
                )
            return {"network": [], "network_mode": wanted, "use_host_network": wanted == "host"}
        reply = await self.call.deadline.cut(ask(self.call.client, operation, NETWORK, "list"))
        networks = dicts(as_dict(reply).get("network"))
        found = next((n for n in networks if n.get("name") == wanted), None)
        if found is None:
            names = [str(n.get("name")) for n in networks]
            not_found(operation, "network", "network", wanted, names)
        return {
            "network": [{"driver": found.get("driver"), "name": wanted}],
            "network_mode": "default" if wanted == "bridge" else wanted,
            "use_host_network": False,
        }

    async def _folder(self, path: str) -> None:
        """DSM leaves out a folder in a share it doesn't know, and says nothing."""
        client = self.call.client
        version = client.apis.negotiate_version(_FILES, max_version=2)
        params = {"path": dsm_str(path)}
        try:
            reply = await self.call.deadline.cut(
                client.request(_FILES, "getinfo", version=version, params=params)
            )
        except SynologyError as e:
            synology_error_response(_CREATE, e)
        if any(isinstance(f.get("isdir"), bool) for f in dicts(as_dict(reply).get("files"))):
            return
        error_response(
            ErrorCode.NOT_FOUND,
            f"{_CREATE} failed: DSM doesn't find the folder {path!r} on the NAS. Nothing was "
            "created.",
            retryable=False,
            param="volumes",
            value=path,
            suggestion=(
                "Start with a shared folder, such as /docker/app. If the folder isn't there yet, "
                "ask the user whether to make it (File Station's create_folder, or DSM)."
            ),
        )

    async def create(self) -> None:
        params = {"is_run_instantly": "false", "profile": json.dumps(self.profile)}
        try:
            await self.call.send("create", params, post_form=True)
        except SynologyError as e:
            self._refused(e)

    def _refused(self, error: SynologyError) -> NoReturn:
        name = self.call.name
        if error.code in _NAME_TAKEN:
            _refuse(
                "name",
                name,
                f"there's already a container named {name}.",
                "Use another name. To replace that one, ask the user, then delete it first with "
                "delete_container.",
            )
        said = docker_message(error)
        if error.code == _PORT_TAKEN:
            taken = str(as_dict(error.details).get("errors") or "")
            port = f" {taken}" if taken.isdigit() else ""
            _refuse(
                "ports",
                list(self.wanted.ports),
                f"the NAS's port{port} is already used, by DSM or another container.",
                "Choose another port on the NAS: the number before the colon.",
            )
        if error.code == _NO_IMAGE:
            self.call.refuse(
                "the image isn't on the NAS any more. Nothing was created.",
                "Download it again with pull_container_image.",
                ErrorCode.NOT_FOUND,
            )
        if not said:
            synology_error_response(_CREATE, error)
        self.call.refuse(f"Docker refused: {said.rstrip('.')}.", "Tell the user Docker's reason.")

    def left_out(self, details: dict[str, Any]) -> list[str]:
        """What DSM didn't put into the container, though it said success."""
        config, host = as_dict(details.get("Config")), as_dict(details.get("HostConfig"))
        mounts = {m.get("Destination"): m for m in dicts(details.get("Mounts"))}
        missing = [
            f"{v.source} at {v.inside}"
            for v in self.volumes
            if not v.is_in(mounts.get(v.inside, {}))
        ]
        opened = as_dict(host.get("PortBindings"))
        for p in self.profile["port_bindings"]:
            bound = dicts(opened.get(f"{p['container_port']}/{p['type']}"))
            if str(p["host_port"]) not in [str(b.get("HostPort")) for b in bound]:
                missing.append(f"port {p['host_port']}")
        there = names_of(config.get("Env"))
        asked = [v["key"] for v in self.profile["env_variables"]]
        missing += [f"variable {name}" for name in asked if name not in there]
        if self.wanted.command and config.get("Cmd") != list(self.wanted.command):
            missing.append("part of the command")
        return missing


async def create_container(client: DsmClient, wanted: Wanted) -> str:
    call = ContainerCall(client, _CREATE)
    making = _Making(call, wanted)
    await making.check()
    await making.create()
    # What a failure from here on is a failure of, and that there's a container by now.
    made = f"{_CREATE}: {call.name} was created (don't create it again)"
    call.operation = f"{made} but not started, and the check of it"
    now = await call.after()
    call.operation = _CREATE
    if now is None:
        call.refuse(
            f"DSM accepted it, but there's no container {call.name}.",
            "Look with list_containers and list_container_events.",
        )
    call.details = now
    if missing := making.left_out(now):
        call.refuse(
            f"{call.name} was created but not started, since DSM left out {', '.join(missing)}.",
            "Tell the user. Delete it with delete_container before trying again.",
        )
    done = f"Created {call.name} from {making.profile['image']}"
    if not wanted.start:
        return f"{done}. It isn't started: control_container starts it."
    call.operation = f"{made}, but its start"
    try:
        await call.send("start", {"name": dsm_str(call.name)})
    except SynologyError as e:
        await refused(call, e, starts=True)
    except httpx.TransportError as e:  # never sent: `send` answers for the rest
        call.refuse(
            f"the NAS couldn't be reached ({why(e)}). It isn't started.",
            "Start it with control_container.",
        )
    call.operation = f"{made} and started, but the check of it"
    return await started_reply(call, f"{done} and started it")


@dataclass
class Edit:
    """What to change; None leaves it as it is."""

    new_name: str | None = None
    memory_limit: str | None = None
    cpu_priority: Priority | None = None
    auto_restart: bool | None = None


def _exact(size: int) -> str:
    """``format_size`` rounds, so two limits can read the same: then with the bytes."""
    text = format_size(size)
    return text if parse_human_size(text) == size else f"{text} ({size} bytes)"


def _limits(details: dict[str, Any]) -> dict[str, str]:
    """The settings an edit changes, as a reply shows them."""
    host = as_dict(details.get("HostConfig"))
    memory, shares = host.get("Memory") or 0, host.get("CpuShares") or 0
    named = next((word for word, n in _SHARES.items() if n == shares), None)
    policy = as_dict(host.get("RestartPolicy")).get("Name")
    return {
        "Memory limit": _exact(memory) if memory else "none",
        "CPU priority": named or (f"{shares} shares" if shares else "Docker's default"),
        "Restarts by itself": "no" if policy in _NO_RESTART else str(policy),
    }


def _changes(call: ContainerCall, edit: Edit) -> dict[str, Any]:
    """Only the settings that change, in DSM's form: given the rest too, DSM 7.2 and later take
    a container's own ports for another's, and DSM 7.1 sets its CPU priority."""
    host = as_dict(call.details.get("HostConfig"))
    changes: dict[str, Any] = {}
    if edit.memory_limit is not None:
        size = _memory(edit.memory_limit, _EDIT)
        if size != (host.get("Memory") or 0):
            changes["memory_limit"] = size
    if edit.cpu_priority is not None and _SHARES[edit.cpu_priority] != host.get("CpuShares"):
        changes["cpu_priority"] = _SHARES[edit.cpu_priority]
    on = as_dict(host.get("RestartPolicy")).get("Name") not in _NO_RESTART
    if edit.auto_restart is not None and edit.auto_restart != on:
        changes["enable_restart_policy"] = edit.auto_restart
    return changes


def _name_taken(call: ContainerCall, name: str, changed: str) -> NoReturn:
    call.refuse(
        f"there's already a container named {name}. {changed}",
        "Use another name.",
        ErrorCode.INVALID_PARAMETER,
        param="new_name",
        value=name,
    )


async def _changed_anyway(call: ContainerCall, before: dict[str, str]) -> str:
    """What a refused edit changed: DSM applies the other settings before it tries the name."""
    try:
        now = await call.now()
    except (SynologyError, ToolError, httpx.TransportError):
        now = None
    if now is None:
        return (
            f"Other settings may have changed: {call.name} couldn't be read afterward. Look at "
            "it with get_container."
        )
    if lines := _differences(before, _limits(now)):
        return f"DSM changed the rest of {call.name} all the same: {'; '.join(lines)}."
    return "Nothing was changed."


async def _edit_refused(
    call: ContainerCall, error: SynologyError, name: str, before: dict[str, str]
) -> NoReturn:
    if not container_code(error):
        synology_error_response(call.operation, error)
    changed = await _changed_anyway(call, before)
    if error.code in _NAME_TAKEN:
        _name_taken(call, name, changed)
    if said := docker_message(error):
        call.refuse(
            f"Docker refused: {said.rstrip('.')}. {changed}",
            "Tell the user Docker's reason. get_container shows the container's settings.",
        )
    call.refuse(
        f"DSM refused it without a reason (code {error.code}). {changed}",
        "Look at the container with get_container, and at list_container_events for a reason.",
    )


async def edit_container(client: DsmClient, container: str, edit: Edit) -> str:
    call = ContainerCall(client, _EDIT)
    if edit == Edit():
        error_response(
            ErrorCode.INVALID_PARAMETER,
            f"{_EDIT} failed: nothing to change was given.",
            retryable=False,
            param="new_name",
            value=None,
            suggestion="Give at least one of new_name, memory_limit, cpu_priority, auto_restart.",
        )
    await call.find(container)
    old = call.name
    new = _name(edit.new_name.strip(), "new_name", _EDIT) if edit.new_name is not None else old
    if new != old and new in call.names:
        _name_taken(call, new, "Nothing was changed.")
    changes, before = _changes(call, edit), _limits(call.details)
    if new == old and not changes:
        return f"{old} already has those settings. Nothing was changed."
    if changes.get("memory_limit") == 0 and not is_71(client):
        _refuse(
            "memory_limit",
            edit.memory_limit,
            f"from DSM 7.2 on, DSM can't take a memory limit off, and {old} has one.",
            "Give a higher limit instead, such as the NAS's own memory.",
            _EDIT,
        )
    if is_71(client):
        if state_word(call.details) not in DOWN:
            call.refuse(
                f"DSM 7.1 changes only a stopped container, and {old} is "
                f"{docker_state(call.details)}. Nothing was changed.",
                "Ask the user whether to stop it with control_container first.",
            )
        # With nothing but the name, DSM 7.1 fails: "EOF".
        memory = as_dict(call.details.get("HostConfig")).get("Memory") or 0
        changes = changes or {"memory_limit": memory}
    params = {
        "name": dsm_str(old),
        "edit_name": dsm_str(new),
        "profile": json.dumps({"name": new, **changes}),
    }
    try:
        await call.send("set", params, post_form=True)
    except SynologyError as e:
        await _edit_refused(call, e, new, before)
    call.name = new
    now = await call.after()
    if now is None:
        call.refuse(
            f"DSM accepted it, but there's no container {new}.",
            "Look with list_containers and list_container_events.",
        )
    if kept := _changes(ContainerCall(client, _EDIT, now), edit):
        what = ", ".join(_WORDS[k] for k in kept)
        call.refuse(
            f"DSM accepted it, but {new} still has its old {what}.",
            "Tell the user. They can change it in Container Manager.",
        )
    return _edited(old, new, before, now)


def _differences(before: dict[str, str], after: dict[str, str]) -> list[str]:
    return [f"{k}: {before[k]} -> {after[k]}" for k in after if after[k] != before[k]]


def _edited(old: str, new: str, before: dict[str, str], now: dict[str, Any]) -> str:
    lines = [f"Name: {old} -> {new}"] if new != old else []
    lines += _differences(before, _limits(now))
    labels = as_dict(as_dict(now.get("Config")).get("Labels"))
    if project := labels.get("com.docker.compose.project"):
        lines.append(f"It's part of project {project}, whose next build undoes this.")
    return "\n".join([f"Changed {new}, which is {docker_state(now)}.", *lines])
