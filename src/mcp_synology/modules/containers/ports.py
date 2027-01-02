"""The NAS's ports as DSM's own list has them, which decides whether an image update can make a
container again (docs/specs/containers-module-spec.md, "Updating an image")."""

from __future__ import annotations

import re
from itertools import combinations
from typing import TYPE_CHECKING, Any, NamedTuple

from mcp_synology.core.dsm_values import as_dict, dicts

if TYPE_CHECKING:
    from collections.abc import Container

PORT_LIST = "SYNO.Core.Service.PortInfo"
_SPAN = re.compile(r"(\d+)(?:-(\d+))?")


class Port(NamedTuple):
    """A port of the NAS, or a range of them (``8000-8010``), as it's written."""

    protocol: str
    text: str

    def meets(self, other: Port) -> bool:
        """Whether both take a same port. DSM writes ``all`` for TCP and UDP."""
        if self.protocol != other.protocol and "all" not in (self.protocol, other.protocol):
            return False
        mine, theirs = _span(self.text), _span(other.text)
        return mine[0] <= theirs[1] and theirs[0] <= mine[1]


def _span(text: str) -> tuple[int, int]:
    match = _SPAN.fullmatch(text)
    if match is None:
        return (0, -1)
    return int(match[1]), int(match[2] or match[1])


def ports_of(details: dict[str, Any]) -> list[Port]:
    """The ports a container is set up to have, whether it runs or not; not those Docker picks."""
    bindings = as_dict(as_dict(details.get("HostConfig")).get("PortBindings"))
    return [
        Port(inside.partition("/")[2] or "tcp", str(b["HostPort"]))
        for inside, bound in bindings.items()
        for b in dicts(bound)
        if b.get("HostPort") not in (None, "", "0")
    ]


def taken(wanted: dict[str, list[Port]], listed: object, there: Container[str]) -> list[str]:
    """Which of these containers' ports stop DSM from making one again. It doesn't look at who has
    a port open, only at its list, where a container started or made by DSM stays while it's
    stopped. ``there``: the containers the NAS has now."""
    found = []
    for (one, its), (two, others) in combinations(wanted.items(), 2):
        if shared := ", ".join(p.text for p in its if any(p.meets(o) for o in others)):
            found.append(
                f"{one} and {two} both use port {shared}, so DSM would make only one again"
            )
    for entry in dicts(listed):
        owner, who = _owner(entry, there)
        ports = [Port(str(entry.get("protocol")), str(p)) for p in entry.get("dst_port") or []]
        said = wanted.get(owner, [])  # above, when the container still has the port
        for name, its in wanted.items():
            found += [
                f"{name}'s port {p.text} is taken on DSM's list by {who}, so {name} would be left "
                "stopped"
                for p in its
                if name != owner
                and any(p.meets(o) for o in ports)
                and not any(p.meets(o) for o in said)
            ]
    return found


def _owner(entry: dict[str, Any], there: Container[str]) -> tuple[str, str]:
    """The container an entry is for, if it's one, and how to say whose it is."""
    name = str(entry.get("name"))
    if not name.startswith("Docker("):
        return "", f"the NAS's own {name}"
    owner = str(entry.get("port_id")).removesuffix(f"_{entry.get('protocol')}")
    return owner, owner if owner in there else f"{owner}, a container that's gone"
