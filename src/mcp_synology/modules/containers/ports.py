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
# The advice for a port another container has, and for any other.
HELD = (
    "A container keeps its port on DSM's list while it's stopped. The user can delete the one they "
    "don't need with delete_container, or make one again with another port."
)
USED = (
    "For a port the list has for something else, the user can make the container again with "
    "another port."
)
_MOST = 5  # ports named in one sentence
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
    """The ports a container is set up to have, whether it runs or not; not those Docker picks.
    One it has on two addresses is there once."""
    bindings = as_dict(as_dict(details.get("HostConfig")).get("PortBindings"))
    found = [
        Port(inside.partition("/")[2], str(b["HostPort"]))
        for inside, bound in bindings.items()
        for b in dicts(bound)
        if b.get("HostPort") not in (None, "", "0")
    ]
    return list(dict.fromkeys(found))


def taken(
    wanted: dict[str, list[Port]], listed: list[dict[str, Any]], there: Container[str]
) -> dict[str, list[str]]:
    """Which of these containers' ports stop DSM from making one again, by the advice that fits.
    It doesn't look at who has a port open, only at its list, where a container started or made
    by DSM stays while it's stopped. ``there``: the containers the NAS has now."""
    found: dict[str, list[str]] = {HELD: [], USED: []}
    for (one, its), (two, others) in combinations(wanted.items(), 2):
        if shared := [p for p in its if any(p.meets(o) for o in others)]:
            found[HELD].append(
                f"{one} and {two} both use {_shown(shared)}, so DSM would make only one again"
            )
    for entry in listed:
        owner = _container(entry)
        ports = [Port(str(entry.get("protocol")), str(p)) for p in entry.get("dst_port") or []]
        said = wanted.get(owner, [])  # above, when the container still has the port
        for name, its in wanted.items():
            hit = [
                p
                for p in its
                if any(p.meets(o) for o in ports) and not any(p.meets(o) for o in said)
            ]
            if hit:
                found[HELD if owner in there else USED].append(
                    f"DSM's list of ports has {_shown(hit)} of {name} for {_who(entry, there)}, "
                    f"so {name} would be left stopped"
                )
    return found


def _shown(ports: list[Port]) -> str:
    texts = [p.text for p in ports]
    more = f" and {len(texts) - _MOST} more" if len(texts) > _MOST else ""
    return f"port{'s' * (len(texts) > 1)} {', '.join(texts[:_MOST])}{more}"


def _container(entry: dict[str, Any]) -> str:
    """The name of the container an entry is for, or nothing."""
    if not str(entry.get("name")).startswith("Docker("):
        return ""
    return str(entry.get("port_id")).removesuffix(f"_{entry.get('protocol')}")


def _who(entry: dict[str, Any], there: Container[str]) -> str:
    if owner := _container(entry):
        gone = "" if owner in there else ", a container that's gone or has another name now"
        return f"{owner}{gone}"
    # Download Station's are called only "TCP Port", with "BT" or "eMule" here.
    about = str(entry.get("desc") or "")
    return f"the NAS's own {entry.get('name')}{f' ({about})' if about else ''}"
