"""Container Manager's projects (Docker Compose), on DSM 7.2 and later."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, NoReturn

import httpx

from mcp_synology.core.display import shown
from mcp_synology.core.dsm_values import as_dict, dicts, dsm_str
from mcp_synology.core.errors import ErrorCode, SynologyError
from mcp_synology.core.formatting import (
    error_response,
    format_key_value,
    format_table,
    synology_error_response,
)
from mcp_synology.modules.containers.helpers import (
    CONTAINER,
    PROJECT,
    ask,
    docker_state,
    is_71,
    log_without_arguments,
    log_without_mount_options,
    log_without_values,
    pick,
    plain,
    raw_ask,
    why,
)

if TYPE_CHECKING:
    from mcp_synology.core.client import DsmClient

_LOG_LINES = 40
_LINE = 300
_FOLDER_GONE = 2105
_MEANS = {
    "RUNNING": "running",
    "STOPPED": "stopped",
    "WARNING": "partly running",
    "BUILDING": "being built",
    "CREATED": "created, not built yet",
    "BUILD_FAILED": "its last build failed",
}


def unreadable(operation: str, project: dict[str, Any], error: SynologyError) -> NoReturn:
    """``Project get``'s refusal of a project that's in the list (``project`` is its row there)."""
    if error.code != _FOLDER_GONE:
        synology_error_response(operation, error)
    folder = shown(str(project.get("share_path") or project.get("path") or "—"))
    error_response(
        ErrorCode.NOT_FOUND,
        f"{operation} failed: the folder of {project.get('name')} isn't there any more: {folder}. "
        "It may have been moved, renamed or deleted.",
        retryable=False,
        suggestion="Ask the user: with the folder back in its place the project works again, and "
        "Container Manager can delete the project without it. Its containers are still there: "
        "list_containers shows them, and control_container stops one.",
    )


def status_of(project: dict[str, Any]) -> str:
    status = str(project.get("status") or "unknown")
    return _MEANS.get(status, status)


def containers_table(project: dict[str, Any]) -> str:
    """The project's containers and their states, as ``Project get`` has them; empty for none."""
    rows = []
    for c in dicts(project.get("containers")):
        config = as_dict(c.get("Config"))
        service = as_dict(config.get("Labels")).get("com.docker.compose.service")
        rows.append(
            [
                str(c.get("Name") or "—").removeprefix("/"),
                str(service or "—"),
                str(config.get("Image") or "—"),
                docker_state(c),
            ]
        )
    return format_table(["Container", "Service", "Image", "State"], sorted(rows)) if rows else ""


def output_lines(log: str) -> list[str]:
    """What a build, start or stop printed, without the passwords Docker and Compose quote."""
    # Core writes a line break in a reply as the two characters `\\n` (#604), as a program can:
    # both split the line here.
    log = log_without_arguments(log_without_values(log_without_mount_options(log)))
    lines = log.split("\\n")
    return [text for x in lines if (text := plain(x, _LINE).strip())]


async def read_projects(client: DsmClient, operation: str) -> list[dict[str, Any]]:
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
    projects = await read_projects(client, "List container projects")
    if not projects:
        return "There are no container projects on this NAS."
    rows = []
    for p in projects:
        ids = p.get("containerIds")
        rows.append(
            [
                str(p.get("name")),
                status_of(p),
                str(len(ids)) if isinstance(ids, list) else "—",
                str(p.get("share_path") or p.get("path") or "—"),
            ]
        )
    count = f"{len(rows)} project{'s' * (len(rows) != 1)}."
    return "\n".join([count, "", format_table(["Name", "Status", "Containers", "Folder"], rows)])


async def get_container_project(client: DsmClient, project: str) -> str:
    operation = "Get container project"
    listed = pick(operation, "project", "project", project, await read_projects(client, operation))
    params = {"id": dsm_str(str(listed.get("id")))}
    try:
        more = as_dict(await raw_ask(client, operation, PROJECT, "get", params))
    except SynologyError as e:
        unreadable(operation, listed, e)
    containers = dicts(more.get("containers"))
    labels = [as_dict(as_dict(c.get("Config")).get("Labels")) for c in containers]
    files = {str(f) for x in labels if (f := x.get("com.docker.compose.project.config_files"))}
    pairs = [
        ("Status", status_of(more)),
        ("Folder", str(more.get("share_path") or more.get("path") or "—")),
        ("Compose file", ", ".join(sorted(files))),
        ("Made by a DSM package", "yes" if more.get("is_package") else ""),
    ]
    lines = [format_key_value([(k, v) for k, v in pairs if v], str(more.get("name")))]
    lines += ["", containers_table(more) or "It has no containers."]
    try:
        log = str(await raw_ask(client, operation, PROJECT, "log", params) or "")
        output = output_lines(log)
        if output:
            cut = f", the last {_LOG_LINES} lines" if len(output) > _LOG_LINES else ""
            lines += ["", f"Output of its last build, start or stop{cut}:"]
            lines += [f"  {x}" for x in output[-_LOG_LINES:]]
    except (SynologyError, httpx.TransportError) as e:
        lines += ["", f"The output of its last build couldn't be read ({why(e)})."]
    lines += ["", "The compose file's text isn't shown: it can hold passwords."]
    return "\n".join(lines)
