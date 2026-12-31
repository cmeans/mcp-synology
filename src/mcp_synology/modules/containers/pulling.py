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
from mcp_synology.modules.containers.images import (
    CHECK_ONLINE,
    read_images,
    short_id,
    tags_of,
    users_of,
)

if TYPE_CHECKING:
    from mcp_synology.core.client import DsmClient

_OPERATION = "Pull container image"
_POLL = 1.0
_RESERVE = 6.0  # kept back for the last reads
_NO_TASK = 117
_PULL_FAILED = 1202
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
    except (SynologyError, httpx.TransportError, ToolError):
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
    elif any(x in low for x in ("denied", "unauthorized", "manifest unknown", "not found")):
        text = reason
        advice = (
            "Check the name and tag with search_image_registry and list_image_tags. An image that "
            "needs a login can only be downloaded in Container Manager."
        )
        code, retryable = ErrorCode.NOT_FOUND, False
    elif "no matching manifest" in low:
        text = reason
        advice = "This tag has no build for the NAS's processor. Look for another tag or image."
        code, retryable = ErrorCode.NOT_SUPPORTED, False
    elif "no space left" in low:
        text = reason
        advice = "The NAS's volume is full. Tell the user: space has to be freed first."
        retryable = False
    else:
        text, advice = reason, CHECK_ONLINE
    error_response(
        code,
        f"{_OPERATION} failed: {what} wasn't downloaded: {text.rstrip('.')}.",
        retryable=retryable,
        suggestion=advice,
    )


def _look(before: dict[str, Any] | None) -> str:
    """How to learn later what became of a download."""
    shows = "shows the image once it's done"
    if before:
        shows = f"shows a new ID for it once a newer one is there (now {short_id(before)})"
    return (
        f"list_container_images {shows}, and list_container_events may show why it failed. Look "
        "there when the user asks, before starting it again."
    )


async def _follow(client: DsmClient, task: str, deadline: CallDeadline) -> tuple[str, str]:
    """How the download stands when it ends or time runs out: ``finished``, ``failed``,
    ``gone`` (someone else read its end), ``unanswered``, or ``running`` with its progress."""
    progress = ""
    params = {"task_id": dsm_str(task)}
    while deadline.has(_RESERVE + _POLL):
        try:
            status = as_dict(
                await deadline.cut(raw_ask(client, _OPERATION, IMAGE, "pull_status", params))
            )
        except SynologyError as e:
            ends = {_NO_TASK: "gone", _PULL_FAILED: "failed", _BAD_REGISTRY: "no registry"}
            return ends.get(e.code or 0, "unanswered"), ""
        except (httpx.TransportError, ToolError):
            return "unanswered", ""
        if status.get("finished"):
            return "finished", ""
        done = status.get("downloaded")
        progress = f" ({done}% so far)" if isinstance(done, int) and done else progress
        await asyncio.sleep(_POLL)
    return "running", progress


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


class _Pull:
    """One image's download: what the NAS had before, and what to say of what it has after."""

    def __init__(self, client: DsmClient, repository: str, tag: str) -> None:
        self.client = client
        self.repository, self.tag = repository, tag
        self.what = f"{repository}:{tag}"
        self.deadline = CallDeadline()
        self.before: dict[str, Any] | None = None
        self.users: list[str] = []
        self.earlier: tuple[str, str] | None = None

    async def _image(self) -> dict[str, Any] | None:
        images = await self.deadline.cut(read_images(self.client, _OPERATION))
        return _found(images, self.repository, self.tag)

    async def prepare(self) -> None:
        self.before = await self._image()
        if self.before:
            # Asked now: DSM 7.1 only tells by the tag, which moves.
            listed = await self.deadline.cut(read_containers(self.client, _OPERATION))
            self.users = users_of(self.before, listed)
        self.earlier = await self.deadline.cut(_last_failure(self.client))

    async def _new_failure(self) -> str:
        """Why it failed, empty when no failure was recorded since the start."""
        try:
            latest = await self.deadline.cut(_last_failure(self.client))
        except httpx.TransportError:  # no time left: the failure itself is known
            return ""
        return latest[1] if latest and latest != self.earlier else ""

    def _unknown(self) -> str:
        return (
            f"The NAS was told to download {self.what}, but how that ended isn't known. "
            f"{_look(self.before)}"
        )

    async def ended(self, how: str, progress: str) -> str:
        if how == "running":
            return (
                f"The NAS is still downloading {self.what}{progress}. It goes on without this "
                f"call, and can't be stopped from here. {_look(self.before)}"
            )
        if how == "failed":
            _failed(self.what, await self._new_failure())
        if how == "unanswered":
            return self._unknown()
        try:
            now = await self._image()
        except (ToolError, httpx.TransportError):
            # The download's own end isn't the read's failure (#788).
            return self._unknown()
        if now and (self.before is None or self.before.get("id") != now.get("id")):
            return self._downloaded()
        if how == "gone":  # a new failure event may be another image's: it doesn't name one
            return self._unknown()
        if now is None:
            return (
                f"DSM says the download of {self.what} is done, but lists no image by that name. "
                "Look with list_container_images: it may have another registry's name in front."
            )
        return f"{self.what} was already the newest there is. Nothing changed."

    def _downloaded(self) -> str:
        if self.before is None:
            return f"Downloaded {self.what}. No container was made from it."
        old = (
            f" Still on the old one until they're made again: {', '.join(self.users)}."
            if self.users
            else ""
        )
        return f"Downloaded a newer {self.what}.{old}"


async def pull_container_image(client: DsmClient, image: str, tag: str = "latest") -> str:
    host, name = _split(image)
    if not _TAG.fullmatch(tag):
        # DSM downloads every tag there is when it's given an empty one.
        _refuse("tag", tag, "that isn't a tag.", "list_image_tags shows the tags an image has.")
    # As DSM lists it: Docker Hub's own images without `library/`, another registry's with its host.
    pull = _Pull(client, f"{host}/{name}" if host else name.removeprefix("library/"), tag)
    await pull.prepare()
    task = await _start(client, pull.deadline, host, name, tag)
    how, progress = await _follow(client, task, pull.deadline)
    if how == "no registry":
        _refuse(
            "image",
            image,
            f"DSM couldn't use {host or 'the registry'} as a registry.",
            "Check the registry's name with the user.",
        )
    return await pull.ended(how, progress)
