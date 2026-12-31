"""Container Manager's projects (Docker Compose), on DSM 7.2 and later."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import httpx

from mcp_synology.core.dsm_values import as_dict, dicts, dsm_str
from mcp_synology.core.errors import ErrorCode, SynologyError
from mcp_synology.core.formatting import error_response, format_key_value, format_table
from mcp_synology.modules.containers.helpers import (
    CONTAINER,
    PROJECT,
    ask,
    docker_state,
    is_71,
    pick,
    plain,
    raw_ask,
    why,
    without_mount_options,
)

if TYPE_CHECKING:
    from mcp_synology.core.client import DsmClient

_LOG_LINES = 40
_LINE = 300
_MEANS = {
    "RUNNING": "running",
    "STOPPED": "stopped",
    "WARNING": "partly running",
    "CREATED": "created, not built yet",
    "BUILD_FAILED": "its last build failed",
}


def _status(project: dict[str, Any]) -> str:
    status = str(project.get("status") or "unknown")
    return _MEANS.get(status, status)


async def _read(client: DsmClient, operation: str) -> list[dict[str, Any]]:
    if CONTAINER in client.apis and is_71(client):
        error_response(
            ErrorCode.NOT_SUPPORTED,
            f"{operation} failed: DSM 7.1's Docker package has no projects.",
            retryable=False,
            suggestion="They need DSM 7.2 or later. list_containers works on 7.1.",
        )
    reply = as_dict(await ask(client, operation, PROJECT, "list"))
    found = dicts(list(reply.values()))
    return sorted(found, key=lambda p: str(p.get("name")).casefold())


async def list_container_projects(client: DsmClient) -> str:
    projects = await _read(client, "List container projects")
    if not projects:
        return "There are no container projects on this NAS."
    rows = []
    for p in projects:
        ids = p.get("containerIds")
        rows.append(
            [
                str(p.get("name")),
                _status(p),
                str(len(ids)) if isinstance(ids, list) else "—",
                str(p.get("share_path") or p.get("path") or "—"),
            ]
        )
    count = f"{len(rows)} project{'s' * (len(rows) != 1)}."
    return "\n".join([count, "", format_table(["Name", "Status", "Containers", "Folder"], rows)])


async def get_container_project(client: DsmClient, project: str) -> str:
    operation = "Get container project"
    listed = pick(operation, "project", "project", project, await _read(client, operation))
    params = {"id": dsm_str(str(listed.get("id")))}
    more = as_dict(await ask(client, operation, PROJECT, "get", params))
    containers = dicts(more.get("containers"))
    labels = [as_dict(as_dict(c.get("Config")).get("Labels")) for c in containers]
    files = {str(f) for x in labels if (f := x.get("com.docker.compose.project.config_files"))}
    pairs = [
        ("Status", _status(more)),
        ("Folder", str(more.get("share_path") or more.get("path") or "—")),
        ("Compose file", ", ".join(sorted(files))),
        ("Made by a DSM package", "yes" if more.get("is_package") else ""),
    ]
    lines = [format_key_value([(k, v) for k, v in pairs if v], str(more.get("name")))]
    if containers:
        rows = [
            [
                str(c.get("Name") or "—").removeprefix("/"),
                str(x.get("com.docker.compose.service") or "—"),
                str(as_dict(c.get("Config")).get("Image") or "—"),
                docker_state(c),
            ]
            for c, x in zip(containers, labels, strict=True)
        ]
        lines += ["", format_table(["Container", "Service", "Image", "State"], sorted(rows))]
    else:
        lines += ["", "It has no containers."]
    try:
        log = str(await raw_ask(client, operation, PROJECT, "log", params) or "")
        # Core writes a line break in a reply as the two characters `\n` (#604), as a
        # program can: both split the line here.
        output = [
            text
            for x in log.split("\\n")
            if (text := plain(without_mount_options(x), _LINE).strip())
        ]
        if output:
            cut = f", the last {_LOG_LINES} lines" if len(output) > _LOG_LINES else ""
            lines += ["", f"Output of its last build, start or stop{cut}:"]
            lines += [f"  {x}" for x in output[-_LOG_LINES:]]
    except (SynologyError, httpx.TransportError) as e:
        lines += ["", f"The output of its last build couldn't be read ({why(e)})."]
    lines += ["", "The compose file's text isn't shown: it can hold passwords."]
    return "\n".join(lines)
