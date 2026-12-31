"""list_containers and get_container."""

from __future__ import annotations

from collections import Counter
from typing import TYPE_CHECKING, Any, Literal

import httpx

from mcp_synology.core.dsm_values import as_dict, dicts, dsm_str
from mcp_synology.core.errors import SynologyError
from mcp_synology.core.formatting import format_key_value, format_size, format_table
from mcp_synology.modules.containers.helpers import (
    CONTAINER,
    HIDDEN,
    RESOURCE,
    ask,
    docker_error,
    docker_state,
    is_running,
    names_of,
    pick,
    program,
    raw_ask,
    read_containers,
    why,
)

if TYPE_CHECKING:
    from mcp_synology.core.client import DsmClient

Show = Literal["all", "running", "not_running"]

_PROJECT_LABEL = "com.docker.compose.project"
_PORTS = 50  # shown of one container's: some publish thousands
_NEVER = "0001-01-01"  # Docker's time for what hasn't happened


def _usage(item: dict[str, Any]) -> tuple[str, str]:
    cpu, memory = item.get("cpu"), item.get("memory")
    return (
        f"{cpu:.1f}%" if isinstance(cpu, int | float) else "—",
        format_size(int(memory)) if isinstance(memory, int | float) else "—",
    )


async def list_containers(client: DsmClient, show: Show = "all") -> str:
    operation = "List containers"
    containers = await read_containers(client, operation)
    if not containers:
        return "There are no containers on this NAS."
    note = ""
    usage: dict[Any, dict[str, Any]] = {}
    try:
        reply = as_dict(await raw_ask(client, operation, RESOURCE, "get"))
        usage = {r.get("name"): r for r in dicts(reply.get("resources"))}
    except (SynologyError, httpx.TransportError) as e:
        note = f"CPU and memory couldn't be read ({why(e)})."

    states = Counter(docker_state(c).split(" (")[0].split(",")[0] for c in containers)
    counts = ", ".join(f"{n} {state}" for state, n in states.most_common())
    lines = [f"{len(containers)} container{'s' * (len(containers) != 1)}: {counts}."]
    wanted = [c for c in containers if show == "all" or is_running(c) == (show == "running")]
    projects = any(as_dict(c.get("Labels")).get(_PROJECT_LABEL) for c in wanted)
    rows = []
    for c in wanted:
        cpu, memory = _usage(usage.get(c.get("name"), {})) if is_running(c) else ("—", "—")
        row = [
            str(c.get("name")),
            str(c.get("image") or "—"),
            docker_state(c),
            str(c.get("up_status") or "—"),
            cpu,
            memory,
        ]
        rows.append(
            [*row, str(as_dict(c.get("Labels")).get(_PROJECT_LABEL) or "—")] if projects else row
        )
    if rows:
        headers = ["Name", "Image", "State", "Docker's status", "CPU", "Memory"]
        lines += ["", format_table([*headers, "Project"] if projects else headers, rows)]
    else:
        lines.append(f"None is {'running' if show == 'running' else 'stopped or paused'}.")
    if note:
        lines += ["", note]
    return "\n".join(lines)


def _time(value: object) -> str:
    """Docker's UTC time to the second, or nothing for one that hasn't come."""
    text = str(value or "")
    if len(text) < 19 or text.startswith(_NEVER):
        return ""
    # An offset only when Docker was given one: its times are UTC.
    return f"{text[:10]} {text[11:19]} UTC" if text.endswith("Z") else text


def _ports(details: dict[str, Any], host: dict[str, Any]) -> str:
    if host.get("NetworkMode") == "host":
        return "the NAS's own: any port the container opens is open on the NAS"
    # What's really open: none on a network that can't publish, whatever the settings say.
    published = as_dict(as_dict(details.get("NetworkSettings")).get("Ports"))
    up = docker_state(details).split(",")[0] in ("running", "paused")
    if not published and not up and host.get("NetworkMode") != "none":
        # Stopped or between restarts, so from its settings. With `-P`, every port it exposes.
        exposed = as_dict(as_dict(details.get("Config")).get("ExposedPorts"))
        every: dict[str, Any] = {p: [{}] for p in exposed} if host.get("PublishAllPorts") else {}
        published = {**every, **as_dict(host.get("PortBindings"))}
    shown = []
    for inside, bindings in published.items():
        for b in dicts(bindings):
            given = str(b.get("HostPort") or "0")
            port = "a port Docker picks at each start," if given == "0" else given
            address = str(b.get("HostIp") or "")
            shown_address = f"[{address}]" if ":" in address else address
            where = f"{shown_address}:" if address not in ("", "0.0.0.0", "::") else ""
            only = " (from the NAS itself only)" if address in ("127.0.0.1", "::1") else ""
            shown.append(f"{where}{port} to the container's {inside}{only}")
    # Docker lists a port once for IPv4 and once for IPv6.
    ports = list(dict.fromkeys(shown))
    more = f"; and {len(ports) - _PORTS} more" if len(ports) > _PORTS else ""
    return ("; ".join(ports[:_PORTS]) or "none open on the NAS") + more


def _restart(host: dict[str, Any]) -> str:
    policy = as_dict(host.get("RestartPolicy"))
    name = str(policy.get("Name") or "no")
    retries = policy.get("MaximumRetryCount")
    return f"{name}, at most {retries} times" if name == "on-failure" and retries else name


def _privileges(host: dict[str, Any]) -> str:
    """What gives it more of the NAS than a container normally has."""
    more = []
    if host.get("Privileged"):
        more.append("privileged (full control of the NAS)")
    if added := host.get("CapAdd"):
        more.append(f"added capabilities {', '.join(map(str, added))}")
    if devices := dicts(host.get("Devices")):
        more.append(f"devices {', '.join(str(d.get('PathOnHost')) for d in devices)}")
    # Not `no-new-privileges`, which takes more away, nor `label=disable`, which Docker sets itself
    # for a privileged container or `--pid host`, and which is for SELinux: DSM has AppArmor.
    options = host.get("SecurityOpt") or []
    if off := [str(o) for o in options if str(o).endswith("unconfined")]:
        more.append(f"without Docker's usual confinement ({', '.join(off)})")
    for mode, what in (("PidMode", "processes"), ("IpcMode", "shared memory")):
        if host.get(mode) == "host":
            more.append(f"the NAS's {what}")
    return "; ".join(more) or "none added"


def _mounts(details: dict[str, Any], profile: dict[str, Any]) -> list[list[str]]:
    # DSM gives a shared folder's path (`/docker/app`), which File Station's tools take.
    shares = {
        b.get("mount_point"): b.get("host_volume_file")
        for b in dicts(profile.get("volume_bindings"))
    }
    return [
        [
            str(
                shares.get(m.get("Destination"))
                or (m.get("Type") == "volume" and f"volume {m.get('Name')}")
                or m.get("Source")
                or m.get("Type")
            ),
            str(m.get("Destination")),
            "read and write" if m.get("RW") else "read only",
        ]
        for m in dicts(details.get("Mounts"))
    ]


async def get_container(client: DsmClient, container: str) -> str:
    operation = "Get container"
    containers = await read_containers(client, operation)
    listed = pick(operation, "container", "container", container, containers)
    name = str(listed.get("name"))
    reply = as_dict(await ask(client, operation, CONTAINER, "get", {"name": dsm_str(name)}))
    details, profile = as_dict(reply.get("details")), as_dict(reply.get("profile"))
    host, config = as_dict(details.get("HostConfig")), as_dict(details.get("Config"))
    state = as_dict(details.get("State"))
    labels = as_dict(config.get("Labels"))
    networks = [
        f"{n} ({address})" if (address := as_dict(v).get("IPAddress")) else str(n)
        for n, v in as_dict(as_dict(details.get("NetworkSettings")).get("Networks")).items()
    ]
    ports, joined = _ports(details, host), ", ".join(networks) or "none"
    mode, _, other = str(host.get("NetworkMode")).partition(":")
    if mode == "container":
        owner = next((c.get("name") for c in containers if c.get("id") == other), other[:12])
        ports = joined = f"{owner}'s: it shares that container's network"
    memory, cpus = host.get("Memory"), host.get("NanoCpus")
    ended = "" if is_running(details) else _time(state.get("FinishedAt"))
    pairs = [
        ("Image", str(config.get("Image") or profile.get("image") or "—")),
        ("State", docker_state(details)),
        (
            "Ran out of memory",
            "yes: Docker stopped a program in it" if state.get("OOMKilled") else "",
        ),
        ("Docker's error", docker_error(details)),
        ("Created", _time(details.get("Created"))),
        ("Last started", _time(state.get("StartedAt"))),
        ("Last stopped", ended),
        ("Restart policy", _restart(host)),
        ("Restarts by Docker", str(details.get("RestartCount") or "")),
        ("Project", str(labels.get(_PROJECT_LABEL) or "")),
        ("Made by a DSM package", "yes" if profile.get("is_package") else ""),
        ("Program", program(details.get("Path"))),
        ("Runs as", str(config.get("User") or "")),
        ("Ports", ports),
        ("Networks", joined),
        ("Memory limit", format_size(memory) if isinstance(memory, int) and memory else "none"),
        ("CPU limit", f"{cpus / 1e9:g} CPUs" if isinstance(cpus, int) and cpus else "none"),
        ("Privileges", _privileges(host)),
        ("Variables", ", ".join(names_of(config.get("Env"))) or "none"),
        ("Labels", ", ".join(k for k in labels if not k.startswith("com.docker.compose."))),
    ]
    lines = [format_key_value([(k, v) for k, v in pairs if v], name)]
    if mounts := _mounts(details, profile):
        table = format_table(["On the NAS", "In the container", "Access"], mounts)
        lines += ["", "Folders and volumes", table]
    if is_running(details):
        try:
            running = as_dict(
                await raw_ask(client, operation, CONTAINER, "get_process", {"name": dsm_str(name)})
            )
            rows = [
                [str(p.get("pid")), program(p.get("command")), *_usage(p)]
                for p in dicts(running.get("processes"))
            ]
            if rows:
                table = format_table(["PID", "Program", "CPU", "Memory"], rows)
                lines += ["", "Processes", table]
        except (SynologyError, httpx.TransportError) as e:
            lines += ["", f"Its processes couldn't be read ({why(e)})."]
    lines += ["", f"Variables and labels are names only, and programs have no arguments. {HIDDEN}"]
    return "\n".join(lines)
