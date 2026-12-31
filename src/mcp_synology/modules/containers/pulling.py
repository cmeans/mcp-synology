"""pull_container_image.

DSM downloads in the background under a task ID, and has no call that stops it. A task's status
can be read until it's said to be finished, and then it's gone. So the task isn't kept: the
list of images says whether the image is there (docs/specs/containers-module-spec.md,
"Downloading an image")."""

from __future__ import annotations

import asyncio
import json
import re
from typing import TYPE_CHECKING, Any, NoReturn

import httpx
from mcp.server.mcpserver.exceptions import ToolError

from mcp_synology.core.deadline import CallDeadline
from mcp_synology.core.dsm_values import as_dict, dicts, dsm_str
from mcp_synology.core.errors import ErrorCode, SynologyError
from mcp_synology.core.formatting import error_response, synology_error_response
from mcp_synology.modules.containers.control import never_sent
from mcp_synology.modules.containers.helpers import (
    EVENT_LOG,
    IMAGE,
    plain,
    raw_ask,
    read_containers,
    refuse_empty,
    why,
)
from mcp_synology.modules.containers.images import CHECK_ONLINE, read_images, tags_of, users_of

if TYPE_CHECKING:
    from mcp_synology.core.client import DsmClient

_OPERATION = "Pull container image"
_POLL = 1.0
_RESERVE = 6.0  # kept back for the last reads
_NO_TASK = 117
_BAD_REGISTRY = 1050
_FAILED = "Failed to pull image"
_HUB = ("docker.io", "index.docker.io", "registry-1.docker.io")
# Docker's own rules for a repository's name and a tag.
_NAME = re.compile(
    r"[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*(?:/[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*)*"
)
_TAG = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}")
_HOST = re.compile(r"[A-Za-z0-9.-]+(?::\d{1,5})?")


def _refuse(param: str, value: str, reason: str, suggestion: str) -> NoReturn:
    error_response(
        ErrorCode.INVALID_PARAMETER,
        f"{_OPERATION} failed: {reason} Nothing was downloaded.",
        retryable=False,
        param=param,
        value=value,
        suggestion=suggestion,
    )


def _split(image: str) -> tuple[str, str]:
    """The registry's host, empty for the one chosen in Container Manager, and the name there.
    DSM takes a host in the name for a part of the name, and looks on Docker Hub."""
    name = refuse_empty(_OPERATION, "image", image)
    host, slash, rest = name.partition("/")
    if slash and ("." in host or ":" in host or host == "localhost"):
        name = rest
        host = "" if host.lower() in _HUB else host
    else:
        host = ""
    if "@" in name or ":" in name:
        _refuse(
            "image",
            image,
            "image is a name without a tag or digest.",
            "Give what follows the colon as tag. DSM can't download by digest (`@sha256:...`).",
        )
    if not _NAME.fullmatch(name) or (host and not _HOST.fullmatch(host)):
        _refuse(
            "image",
            image,
            "that isn't an image's name.",
            "Give it as search_image_registry shows it, in lowercase, such as linuxserver/plex.",
        )
    return host, name


def _found(images: list[dict[str, Any]], repository: str, tag: str) -> dict[str, Any] | None:
    return next(
        (i for i in images if i.get("repository") == repository and tag in tags_of(i)), None
    )


async def _last_failure(client: DsmClient) -> tuple[str, str] | None:
    """When the newest failed download was, and its reason: DSM gives those only in Container
    Manager's events, and DSM 7.1 not for every one."""
    if EVENT_LOG not in client.apis:
        return None
    params = {
        "action": json.dumps("load"),
        "limit": "1",
        "offset": "0",
        "sort_by": json.dumps("time"),
        "sort_dir": json.dumps("DESC"),
        "loglevel": json.dumps(""),
        "filter_content": dsm_str(_FAILED),
        "datefrom": "0",
        "dateto": "0",
    }
    try:
        reply = as_dict(await raw_ask(client, _OPERATION, EVENT_LOG, "list", params))
    except (SynologyError, httpx.TransportError):
        return None
    for event in dicts(reply.get("logs")):
        text = str(event.get("event") or "")
        if text.startswith(_FAILED):
            reason = text.removeprefix(_FAILED).strip(" .").removeprefix("[").removesuffix("]")
            return str(event.get("time")), plain(reason, 400)
    return None


def _failed(what: str, reason: str) -> NoReturn:
    low = reason.lower()
    code, retryable = ErrorCode.UNAVAILABLE, True
    if not reason:
        text = "DSM gave no reason: there may be no such image or tag, or no way to the registry."
        advice = "Check the name and tag with search_image_registry and list_image_tags."
    elif "toomanyrequests" in low:
        text = reason
        advice = (
            "The registry limits how much can be downloaded without an account. Tell the user, "
            "and try again in a few hours."
        )
        retryable = False
    elif any(x in low for x in ("denied", "manifest unknown", "not found", "not exist")):
        text = reason
        advice = (
            "Check the name and tag with search_image_registry and list_image_tags. An image that "
            "needs a login can only be downloaded in Container Manager."
        )
        code, retryable = ErrorCode.NOT_FOUND, False
    else:
        text, advice = reason, CHECK_ONLINE
    error_response(
        code,
        f"{_OPERATION} failed: {what} wasn't downloaded: {text.rstrip('.')}.",
        retryable=retryable,
        suggestion=advice,
    )


def _going(what: str, progress: str) -> str:
    return (
        f"The NAS is still downloading {what}{progress}. It goes on without this call, and can't "
        "be stopped from here. list_container_images shows the image once it's done: look there "
        "when the user asks, and don't start the download again."
    )


async def _follow(client: DsmClient, task: str, deadline: CallDeadline) -> str | None:
    """How far the task got when time ran out, or None once it has ended well, or is gone. DSM's
    errors are raised."""
    progress = ""
    params = {"task_id": dsm_str(task)}
    while deadline.has(_RESERVE + _POLL):
        try:
            status = as_dict(
                await deadline.cut(raw_ask(client, _OPERATION, IMAGE, "pull_status", params))
            )
        except SynologyError as e:
            if e.code == _NO_TASK:
                return None
            raise
        except httpx.TransportError:
            return progress
        if status.get("finished"):
            return None
        done = status.get("downloaded")
        progress = f" ({done}% so far)" if isinstance(done, int) and done else progress
        await asyncio.sleep(_POLL)
    return progress


async def _start(client: DsmClient, deadline: CallDeadline, host: str, name: str, tag: str) -> str:
    """The download's task ID."""
    params = {"repository": dsm_str(name), "tag": dsm_str(tag)}
    if host:
        params["registry"] = dsm_str(f"https://{host}")
    try:
        started = as_dict(
            await deadline.cut(raw_ask(client, _OPERATION, IMAGE, "pull_start", params))
        )
    except SynologyError as e:
        synology_error_response(_OPERATION, e)
    except httpx.TransportError as e:
        if never_sent(e):
            raise
        error_response(
            ErrorCode.TIMEOUT,
            f"{_OPERATION} failed: the NAS hasn't answered ({why(e)}). It may be downloading "
            f"{name}:{tag}.",
            retryable=False,
            suggestion="Look with list_container_images in a minute, before trying again.",
        )
    return str(started.get("task_id") or "")


async def pull_container_image(client: DsmClient, image: str, tag: str = "latest") -> str:
    deadline = CallDeadline()
    host, name = _split(image)
    if not _TAG.fullmatch(tag):
        # DSM downloads every tag there is when it's given an empty one.
        _refuse("tag", tag, "that isn't a tag.", "list_image_tags shows the tags an image has.")
    # As DSM lists it: Docker Hub's own images without `library/`, another registry's with its host.
    repository = f"{host}/{name}" if host else name.removeprefix("library/")
    what = f"{repository}:{tag}"
    before = _found(await deadline.cut(read_images(client, _OPERATION)), repository, tag)
    # Which containers have the old one is asked now: DSM 7.1 only tells by the tag, which moves.
    users = (
        users_of(before, await deadline.cut(read_containers(client, _OPERATION))) if before else []
    )
    earlier = await deadline.cut(_last_failure(client))
    task = await _start(client, deadline, host, name, tag)
    try:
        progress = await _follow(client, task, deadline)
    except SynologyError as e:
        if e.code == _BAD_REGISTRY:
            _refuse(
                "image",
                image,
                f"DSM couldn't use {host or 'the registry'} as a registry.",
                "Check the registry's name with the user.",
            )
        latest = await deadline.cut(_last_failure(client))
        _failed(what, latest[1] if latest and latest != earlier else "")
    if progress is not None:
        return _going(what, progress)
    try:
        images = await deadline.cut(read_images(client, _OPERATION))
    except (ToolError, httpx.TransportError):
        # The download's own end was fine, or unknown: never reported as its failure (#788).
        return (
            f"The download of {what} has ended, but the images on the NAS couldn't be read "
            "afterward, so how it ended isn't known. Look with list_container_images."
        )
    now = _found(images, repository, tag)
    if now is None:
        _failed(what, "")
    if before is None:
        return f"Downloaded {what}. No container was made from it."
    if before.get("id") == now.get("id"):
        return f"{what} was already the newest there is. Nothing changed."
    old = f" Still on the old one until they're made again: {', '.join(users)}." if users else ""
    return f"Downloaded a newer {what}.{old}"
