"""create_container_network, change_container_network and delete_container_network.

DSM says success of a network it made otherwise than asked, of one over the NAS's own LAN, and of
a delete that deleted nothing, so each call checks first and reads back
(docs/specs/containers-module-spec.md, "Networks")."""

from __future__ import annotations

import ipaddress
import json
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal, NoReturn

from mcp_synology.core.dsm_values import as_dict, dicts, dsm_str
from mcp_synology.core.errors import ErrorCode, SynologyError
from mcp_synology.core.formatting import error_response, escape_nas_text, synology_error_response
from mcp_synology.modules.containers.control import (
    ContainerCall,
    container_code,
    docker_message,
    labels_of,
    project_note,
)
from mcp_synology.modules.containers.helpers import NETWORK, ask, pick, raw_ask

if TYPE_CHECKING:
    from mcp_synology.core.client import DsmClient

Action = Literal["connect", "disconnect"]
_Range = ipaddress.IPv4Network | ipaddress.IPv6Network
_INTERFACES = "SYNO.Core.Network.Interface"
# Python's `is_private` has more: the NAS's own 127.0.0.0/8, link-local and reserved ranges.
_PRIVATE = tuple(map(ipaddress.IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
_NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*")  # DSM takes any, a slash or a space too
# Docker's own. `none` isn't in DSM's list, and `default` is another word for `bridge`.
_BUILT_IN = ("bridge", "host", "none", "default")
_TAKEN = 1800
_NO_NETWORK = "It's on no network now, so nothing reaches it until it's connected to one."


@dataclass
class NewNetwork:
    """A network to make, as the caller described it."""

    name: str
    subnet: str | None = None
    gateway: str | None = None
    ip_range: str | None = None
    ipv6_subnet: str | None = None
    ipv6_gateway: str | None = None
    masquerade: bool = True


class NetworkCall(ContainerCall):
    """One write tool's call on one network."""

    api = NETWORK
    look = "list_container_networks"
    same = 0  # how many networks have the name: two made at one moment both get it

    async def list(self) -> list[dict[str, Any]]:
        reply = await self.deadline.cut(ask(self.client, self.operation, NETWORK, "list"))
        return dicts(as_dict(reply).get("network"))

    async def choose(self, network: str) -> dict[str, Any]:
        listed = await self.list()
        found = pick(self.operation, "network", "network", network, listed)
        self.name = str(found.get("name"))
        self.same = sum(n.get("name") == self.name for n in listed)
        return found

    async def now(self) -> dict[str, Any] | None:
        reply = await self.deadline.cut(raw_ask(self.client, self.operation, NETWORK, "list"))
        named = [n for n in dicts(as_dict(reply).get("network")) if n.get("name") == self.name]
        self.same = len(named)
        return named[0] if named else None

    def bad(self, param: str, value: object, reason: str, suggestion: str) -> NoReturn:
        error_response(
            ErrorCode.INVALID_PARAMETER,
            f"{self.operation} failed: {reason} Nothing was changed.",
            retryable=False,
            param=param,
            value=value,
            suggestion=suggestion,
        )

    def refuse_twins(self, done: str) -> NoReturn:
        """DSM deletes by name only, and Docker refuses a name two networks have."""
        self.refuse(
            f"there are {self.same} networks named {self.name}{done}.",
            "Tell the user. DSM can't tell them apart, so deleting one takes SSH and its ID: `sudo "
            "/usr/local/bin/docker network ls` shows both, `network inspect <ID>` its range, and "
            "`network rm <ID>` deletes it. First find the one no container uses, stopped ones "
            "too, by its range in list_container_networks: a container can't start without its "
            "network.",
        )

    def docker_refused(self, error: SynologyError) -> NoReturn:
        if not container_code(error):
            synology_error_response(self.operation, error)
        said = docker_message(error) or _failure(as_dict(error.details))
        if not said:  # not the shared table's words: 1800 to 1803 are an upload's there
            self.refuse(
                f"DSM refused it without a reason (code {error.code}).",
                "Look with list_container_networks and list_container_events.",
            )
        self.refuse(
            f"Docker refused: {said.rstrip('.')}.",
            "Tell the user Docker's reason. list_container_networks shows the networks.",
        )


def _failure(reply: dict[str, Any]) -> str:
    """Docker's reason for the first of ``failed``, JSON in a string."""
    for failed in dicts(reply.get("failed")):
        text = str(failed.get("errMsg") or "")
        try:
            return str(as_dict(escape_nas_text(json.loads(text))).get("message") or text)
        except ValueError:
            return text or "no reason given"
    return ""


def _range(call: NetworkCall, param: str, text: str, version: int) -> _Range:
    try:
        found = ipaddress.ip_network(text.strip())
    except ValueError:
        found = None
    if found is None or found.version != version or found.num_addresses < 4:
        example = "172.30.5.0/24" if version == 4 else "fd00:5::/64"
        call.bad(
            param,
            text,
            f"that isn't a range of IPv{version} addresses, at least 4 of them.",
            f"Give its first address and its length, such as {example}.",
        )
    return found


def _gateway(call: NetworkCall, param: str, text: str | None, subnet: _Range) -> str:
    """The one asked for, or the first address, as Docker picks. DSM drops a subnet that comes
    without one, and says success."""
    if text is None:
        return str(subnet[1])
    try:
        found = ipaddress.ip_address(text.strip())
    except ValueError:
        found = None
    if found is None or found not in subnet or found in (subnet[0], subnet[-1]):
        call.bad(
            param,
            text,
            f"that isn't an address in {subnet}.",
            f"Leave it out for {subnet[1]}, or give another address in the subnet.",
        )
    return str(found)


async def _refuse_overlap(call: NetworkCall, wanted: NewNetwork, subnet: _Range) -> None:
    """Docker checks its own networks only: over the NAS's LAN, answers to the computers there
    could go to the containers' network instead."""
    if not any(subnet.subnet_of(p) for p in _PRIVATE):  # type: ignore[arg-type]  # both IPv4
        call.bad(
            "subnet",
            wanted.subnet,
            f"{subnet} isn't within the ranges for private networks.",
            "Use a free range within 172.16.0.0/12, 10.0.0.0/8 or 192.168.0.0/16.",
        )
    reply = await call.deadline.cut(ask(call.client, call.operation, _INTERFACES, "list"))
    checked = False
    for lan in dicts(reply):
        try:
            own = ipaddress.ip_network(f"{lan.get('ip')}/{lan.get('mask')}", strict=False)
        except ValueError:  # not connected: no address
            continue
        checked = True
        if subnet.overlaps(own):
            call.bad(
                "subnet",
                wanted.subnet,
                f"{subnet} overlaps the NAS's own network {own} ({lan.get('ifname')}), which "
                "could cut the NAS off from it.",
                "Use a range nothing else uses, or leave subnet out and Docker picks one.",
            )
    if not checked:
        call.refuse(
            "DSM didn't say which addresses the NAS itself has, so whether the subnet overlaps "
            "its network can't be checked. Nothing was changed.",
            "Leave subnet out, and Docker picks a range.",
        )


async def _settings(call: NetworkCall, wanted: NewNetwork) -> dict[str, Any]:
    """DSM's form of the network, each range checked."""
    sent: dict[str, Any] = {
        "name": wanted.name,
        "enable_ipv6": wanted.ipv6_subnet is not None,
        "disable_masquerade": not wanted.masquerade,
    }
    for param, needs in (
        ("gateway", "subnet"),
        ("ip_range", "subnet"),
        ("ipv6_gateway", "ipv6_subnet"),
    ):
        value = getattr(wanted, param)
        if value is not None and getattr(wanted, needs) is None:
            call.bad(param, value, f"{param} needs {needs}.", f"Give {needs} too, or neither.")
    if wanted.subnet is not None:
        subnet = _range(call, "subnet", wanted.subnet, 4)
        await _refuse_overlap(call, wanted, subnet)
        sent |= {
            "subnet": str(subnet),
            "gateway": _gateway(call, "gateway", wanted.gateway, subnet),
            "iprange": "",
        }
        if wanted.ip_range is not None:
            part = _range(call, "ip_range", wanted.ip_range, 4)
            if not part.subnet_of(subnet):  # type: ignore[arg-type]  # both IPv4
                call.bad(
                    "ip_range",
                    wanted.ip_range,
                    f"it isn't within {subnet}.",
                    "Give a part of the subnet, or leave it out.",
                )
            sent["iprange"] = str(part)
    if wanted.ipv6_subnet is not None:
        six = _range(call, "ipv6_subnet", wanted.ipv6_subnet, 6)
        sent |= {
            "ipv6_subnet": str(six),
            "ipv6_gateway": _gateway(call, "ipv6_gateway", wanted.ipv6_gateway, six),
            "ipv6_iprange": "",
        }
    return sent


async def create_container_network(client: DsmClient, wanted: NewNetwork) -> str:
    call = NetworkCall(client, "Create container network")
    wanted.name = call.name = wanted.name.strip()
    if not _NAME.fullmatch(wanted.name):
        call.bad(
            "name",
            wanted.name,
            "that name can't be used.",
            "Use letters (a to z), digits, `_`, `.` and `-`, starting with a letter or digit.",
        )
    taken = {str(n.get("name")) for n in await call.list()}
    if wanted.name in taken or wanted.name in _BUILT_IN:
        call.bad(
            "name", wanted.name, f"there's already a network {wanted.name}.", "Use another name."
        )
    sent = await _settings(call, wanted)
    try:
        await call.send("create", {k: json.dumps(v) for k, v in sent.items()})
    except SynologyError as e:
        if e.code == _TAKEN:
            call.bad("name", wanted.name, "that name was taken just now.", "Use another name.")
        call.docker_refused(e)
    made = await call.after()
    if made is None:
        call.refuse(
            f"DSM accepted it, but there's no network {call.name}.",
            "Look with list_container_networks and list_container_events.",
        )
    if call.same > 1:
        call.refuse_twins(": another was made at the same moment")
    for key, param in (("subnet", "subnet"), ("gateway", "gateway"), ("iprange", "ip_range")):
        if sent.get(key) and made.get(key) != sent[key]:
            call.refuse(
                f"{call.name} was created, but its {param} is {made.get(key) or 'not set'}, not "
                f"{sent[key]}.",
                "Ask the user whether to keep it, or delete it with delete_container_network.",
            )
    if sent["enable_ipv6"] and not made.get("enable_ipv6"):
        call.refuse(
            f"{call.name} was created, but without IPv6.",
            "Ask the user whether to keep it, or delete it with delete_container_network.",
        )
    six = f" and {sent['ipv6_subnet']}" if wanted.ipv6_subnet else ""
    return (
        f"Created network {call.name}: {made.get('subnet')}{six}, gateway {made.get('gateway')}. "
        "No container is on it yet: change_container_network connects one."
    )


async def change_container_network(
    client: DsmClient, container: str, network: str, action: Action
) -> str:
    operation = f"{action.capitalize()} container"
    found = ContainerCall(client, operation)
    await found.find(container)
    call = NetworkCall(client, operation)
    call.deadline = found.deadline
    name, on = found.name, name_in(await call.choose(network), found.name)
    if call.same > 1:
        call.refuse_twins(". Nothing was changed")
    if on == (action == "connect"):
        return f"{name} is {'already' if on else 'not'} on {call.name}. Nothing was changed."
    try:
        # Not `set`, which takes every other container off the network.
        await call.send(action, {"network": dsm_str(call.name), "containers": json.dumps([name])})
    except SynologyError as e:
        call.docker_refused(e)
    now = await call.after()
    if now is None or name_in(now, name) == on:
        call.refuse(
            f"DSM accepted it, but {name} is {'still' if on else 'not'} on {call.name}.",
            "Look with list_container_networks and list_container_events.",
        )
    found.look = call.look
    details = await found.after()
    if details is None:
        return f"{name} was {action}ed, but it's gone now. Look with list_container_events."
    left = ", ".join(as_dict(as_dict(details.get("NetworkSettings")).get("Networks")))
    done = f"Connected {name} to" if action == "connect" else f"Disconnected {name} from"
    lines = [f"{done} {call.name}."]
    if left:
        lines.append(f"Its networks now: {left}.")
    elif action == "disconnect":
        lines.append(_NO_NETWORK)
    if action == "disconnect":
        lines += _not_coming_back(found.details, call.name)
    else:
        service = str(labels_of(details).get("com.docker.compose.service") or "")
        if service and service != name and service not in _other_names(details, call.name):
            lines.append(f"Containers there don't find it as {service}, its service name.")
    return " ".join(lines + project_note(details))


def _on(details: dict[str, Any], network: str) -> dict[str, Any]:
    """The container's side of one of its networks."""
    networks = as_dict(as_dict(details.get("NetworkSettings")).get("Networks"))
    return as_dict(networks.get(network))


def _other_names(details: dict[str, Any], network: str) -> list[str]:
    """What else other containers there find it as. Docker adds the start of its ID itself."""
    names = _on(details, network).get("Aliases")
    own = str(details.get("Name") or "").strip("/")
    return [
        str(n)
        for n in (names if isinstance(names, list) else [])
        if n != own and n != str(details.get("Id"))[:12]
    ]


def _not_coming_back(before: dict[str, Any], network: str) -> list[str]:
    """DSM connects by name alone, so what else the connection had doesn't come back."""
    lost = []
    if names := _other_names(before, network):
        lost.append(f"its other names there ({', '.join(names)})")
    fixed = as_dict(_on(before, network).get("IPAMConfig"))
    if both := [str(fixed[k]) for k in ("IPv4Address", "IPv6Address") if fixed.get(k)]:
        lost.append(f"its fixed address {' and '.join(both)}")
    return [f"Connecting it again won't bring back {' or '.join(lost)}."] if lost else []


def name_in(network: dict[str, Any], container: str) -> bool:
    names = network.get("containers")
    return isinstance(names, list) and container in names


async def delete_container_network(client: DsmClient, network: str) -> str:
    call = NetworkCall(client, "Delete container network")
    found = await call.choose(network)
    if call.name in _BUILT_IN:
        call.bad("network", network, f"{call.name} is Docker's own network.", "Leave it there.")
    if call.same > 1:
        call.refuse_twins(". Nothing was deleted")
    if users := found.get("containers"):
        # Docker itself refuses only for a running one; a stopped one could never start again.
        call.refuse(
            f"{call.name} is still used by {', '.join(map(str, users))}, running or not. Nothing "
            "was deleted.",
            "Ask the user. change_container_network disconnects each one first.",
        )
    try:
        reply = await call.send("remove", {"networks": json.dumps([{"name": call.name}])})
    except SynologyError as e:
        call.docker_refused(e)
    if said := _failure(as_dict(reply)):
        call.refuse(
            f"Docker refused: {said.rstrip('.')}.",
            "Tell the user Docker's reason. list_container_networks shows who uses it.",
        )
    if await call.after() is not None:
        call.refuse(
            f"DSM accepted it, but {call.name} is still there.",
            "Something may have made it again: look with list_container_events.",
        )
    return f"Deleted network {call.name}. No container was on it."
