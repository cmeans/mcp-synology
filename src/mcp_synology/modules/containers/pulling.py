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
# Docker Hub's names; `registry.hub.docker.com` is what Container Manager calls it.
_HUB = (
    "docker.io",
    "registry.hub.docker.com",
    "hub.docker.com",
    "index.docker.io",
    "registry-1.docker.io",
)
# Docker's own rules for a repository's name and a tag.
_NAME = re.compile(
    r"[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*(?:/[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*)*"
)
# In Go's words, for a registry the NAS can't reach.
_NO_WAY_THERE = (
    "dial ",
    "lookup ",
    "connection",
    "timeout",
    "timed out",
    "eof",
    "tls: ",
    "x509",
    "deadline exceeded",
    "http status: 5",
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
    DSM takes a host in the name for a part of the name, and looks in the chosen registry."""
    name = refuse_empty(_OPERATION, "image", image)
    host, slash, rest = name.partition("/")
    if slash and ("." in host or ":" in host or host == "localhost"):
        name = rest
        host = _HUB[0] if host.lower() in _HUB else host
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


def _listed_as(repository: str) -> str:
    """How DSM lists an image it downloads from ``repository``: without Docker Hub's host and
    without its own ``library/``, but with any other registry's host."""
    if repository.startswith(f"{_HUB[0]}/"):
        return repository.removeprefix(f"{_HUB[0]}/").removeprefix("library/")
    return repository


def _found(images: list[dict[str, Any]], repository: str, tag: str) -> dict[str, Any] | None:
    return next(
        (i for i in images if i.get("repository") == repository and tag in tags_of(i)), None
    )


async def _last_failure(client: DsmClient) -> tuple[str, str] | None:
    """When the newest failed download was, and its reason, both empty when there's none: DSM
    gives those only in Container Manager's events, and DSM 7.1 not for every one. None when they
    couldn't be read."""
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
            return str(event.get("time")), plain("" if reason == "null" else reason, 400)
    return "", ""


def _failed(what: str, reason: str, certain: bool = True) -> NoReturn:
    """``certain``: DSM said this download failed, and not only that one did."""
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
    elif any(x in low for x in _NO_WAY_THERE):
        text, advice = reason, CHECK_ONLINE
    else:
        text, retryable = reason, False
        advice = "Tell the user the reason. Another tag of the image may work."
    error_response(
        code,
        f"{_OPERATION} failed: {what} wasn't downloaded: {text.rstrip('.')}.",
        retryable=retryable,
        suggestion=advice
        if certain
        else f"{advice} If another download was running, the failure may be that one's: "
        "list_container_events shows both.",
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
            f"{_listed_as(f'{host}/{name}' if host else name)}:{tag}.",
            retryable=False,
            suggestion="Look with list_container_images in a minute, before trying again.",
        )
    return str(started.get("task_id") or "")


class _Pull:
    """One image's download: what the NAS had before, and what to say of what it has after."""

    def __init__(self, client: DsmClient, repository: str, tag: str, sourced: bool) -> None:
        self.client = client
        self.repository, self.tag = _listed_as(repository), tag
        self.deadline = CallDeadline()
        self.images: list[dict[str, Any]] = []
        self.containers: list[dict[str, Any]] = []
        self.earlier: tuple[str, str] | None = None
        self.progress = ""
        self.sourced = sourced  # whether the registry is known, not Docker Hub by guess
        self.blind = False  # whether a failure could have been recorded unseen

    @property
    def what(self) -> str:
        return f"{self.repository}:{self.tag}"

    @property
    def before(self) -> dict[str, Any] | None:
        return _found(self.images, self.repository, self.tag)

    async def prepare(self) -> None:
        self.images = await self.deadline.cut(read_images(self.client, _OPERATION))
        # Asked now: DSM 7.1 only tells which image one has by the tag, which moves.
        self.containers = await self.deadline.cut(read_containers(self.client, _OPERATION))
        self.earlier = await self.deadline.cut(_last_failure(self.client))

    async def follow(self, task: str) -> str:
        """How the download stands when it ends or time runs out: ``finished`` (well or not),
        ``failed``, ``gone`` (someone else read its end), ``unanswered`` or ``running``."""
        params = {"task_id": dsm_str(task)}
        while self.deadline.has(_RESERVE + _POLL):
            call = raw_ask(self.client, _OPERATION, IMAGE, "pull_status", params)
            try:
                status = as_dict(await self.deadline.cut(call))
            except SynologyError as e:
                ends = {_NO_TASK: "gone", _PULL_FAILED: "failed", _BAD_REGISTRY: "no registry"}
                return ends.get(e.code or 0, "unanswered")
            except (httpx.TransportError, ToolError):
                return "unanswered"
            if source := status.get("repository"):
                # With the host of the registry chosen in Container Manager, which it may be from.
                self.repository, self.sourced = _listed_as(str(source)), True
            if status.get("finished"):
                return "finished"
            done = status.get("downloaded")  # MiB
            if isinstance(done, int) and done:
                self.progress = f" ({done} MiB so far)"
            await asyncio.sleep(_POLL)
        return "running"

    async def _new_failure(self) -> str | None:
        """The reason of a failure recorded since the start, empty when DSM gave none; None when
        none was seen."""
        try:
            latest = await self.deadline.cut(_last_failure(self.client))
        except httpx.TransportError:  # no time left
            latest = None
        self.blind = latest is None or self.earlier is None
        return None if self.blind or not latest or latest == self.earlier else latest[1]

    def _unknown(self) -> str:
        return (
            f"The NAS was told to download {self.what}, but how that ended isn't known. "
            f"{_look(self.before if self.sourced else None)}"
        )

    async def ended(self, how: str) -> str:
        if how == "running":
            return (
                f"The NAS is still downloading {self.what}{self.progress}. It goes on without "
                f"this call, and can't be stopped from here. {_look(self.before)}"
            )
        if how == "failed":
            _failed(self.what, await self._new_failure() or "")
        if how == "unanswered":
            return self._unknown()
        try:
            images = await self.deadline.cut(read_images(self.client, _OPERATION))
        except (ToolError, httpx.TransportError):
            # The download's own end isn't the read's failure (#788).
            return self._unknown()
        before, now = self.before, _found(images, self.repository, self.tag)
        if now and (before is None or before.get("id") != now.get("id")):
            return self._downloaded(before)
        if how == "gone":  # a new failure event may be another image's: it doesn't name one
            return self._unknown()
        return await self._nothing_new(now)

    async def _nothing_new(self, now: dict[str, Any] | None) -> str:
        """DSM says ``finished`` of some failed downloads too: only the event tells."""
        for wait in (0.0, _POLL):  # it can come a moment later
            await asyncio.sleep(wait)
            if (reason := await self._new_failure()) is not None:
                _failed(self.what, reason, certain=False)
        if self.blind:
            return self._unknown()
        if now is None:
            return (
                f"DSM says the download of {self.what} is done, but lists no such image and gave "
                "no reason. Look with list_container_images and list_container_events."
            )
        return (
            f"No newer {self.what} arrived, and DSM reported no error: the NAS still has the one "
            f"it had ({short_id(now)})."
        )

    def _downloaded(self, before: dict[str, Any] | None) -> str:
        if before is None:
            return f"Downloaded {self.what}. No container was made from it."
        users = users_of(before, self.containers)
        old = f" Still on the old one until they're made again: {', '.join(users)}."
        return f"Downloaded a newer {self.what}.{old if users else ''}"


async def pull_container_image(client: DsmClient, image: str, tag: str = "latest") -> str:
    host, name = _split(image)
    if not _TAG.fullmatch(tag):
        # DSM downloads every tag there is when it's given an empty one.
        _refuse("tag", tag, "that isn't a tag.", "list_image_tags shows the tags an image has.")
    pull = _Pull(client, f"{host or _HUB[0]}/{name}", tag, sourced=bool(host))
    await pull.prepare()
    task = await _start(client, pull.deadline, host, name, tag)
    how = await pull.follow(task)
    if how == "no registry":
        _refuse(
            "image",
            image,
            f"DSM couldn't use {host or 'the registry'} as a registry.",
            "Check the registry's name with the user.",
        )
    return await pull.ended(how)
