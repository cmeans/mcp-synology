"""control_container (start, stop, restart) and delete_container.

DSM answers a start or stop once Docker has done it, and says success of a program that ended
at once, so the state is read back (docs/specs/containers-module-spec.md, "What DSM doesn't
say")."""

from __future__ import annotations

import asyncio
import json
import re
from typing import TYPE_CHECKING, Any, Literal, NoReturn

import httpx
from mcp.server.mcpserver.exceptions import ToolError

from mcp_synology.core.deadline import CallDeadline, during_relogin
from mcp_synology.core.dsm_values import as_dict, dicts, dsm_str
from mcp_synology.core.errors import ErrorCode, SynologyError
from mcp_synology.core.formatting import error_response, escape_nas_text, synology_error_response
from mcp_synology.modules.containers.helpers import (
    CONTAINER,
    ask,
    docker_error,
    docker_state,
    pick,
    raw_ask,
    read_containers,
    state_word,
    why,
)

if TYPE_CHECKING:
    from mcp_synology.core.client import DsmClient

Action = Literal["start", "stop", "restart"]
_DONE = {"start": "Started", "stop": "Stopped", "restart": "Restarted"}
_GONE = (117, 1301)  # DSM's codes for a container it doesn't know
_OTHERS_NETWORK = 1307
# A start Docker refused: a missing network is 1301 or 1810, without its reason.
_NOT_STARTED = (1004, 1301, 1810)
DOWN = frozenset({"exited", "created", "dead"})
# Kept back from the call for the read after it.
_RESERVE = 8.0
# How long a program gets to fail before its state is read.
_SETTLE = 2.0
_UNNAMED = re.compile(r"[0-9a-f]{64}")  # Docker's name for a volume that was given none
# Raised before anything reached DSM (as Storage's `NOT_SENT`; #442 tracks one for every module).
_NOT_SENT = (
    httpx.ConnectError,
    httpx.ConnectTimeout,
    httpx.PoolTimeout,
    httpx.ProxyError,
    httpx.UnsupportedProtocol,
    httpx.LocalProtocolError,
)


def never_sent(error: httpx.TransportError) -> bool:
    return isinstance(error, _NOT_SENT) or during_relogin(error)


def container_code(error: SynologyError) -> bool:
    """Whether DSM refused the change with a code of its container APIs, which start at 1000. An
    HTTP error or an expired session may not be a refusal, and DSM's common codes (under 1000)
    have their text in ``core/errors.py``."""
    return error.code is not None and error.code >= 1000


def docker_message(error: SynologyError) -> str:
    """Docker's own words: DSM gives them as JSON in a string."""
    text = as_dict(error.details).get("errors")
    try:
        said = escape_nas_text(json.loads(str(text)))
        return str(as_dict(said).get("message") or "")
    except ValueError:  # core had escaped a character JSON has no such escape for
        return ""


def labels_of(details: dict[str, Any]) -> dict[str, Any]:
    return as_dict(as_dict(details.get("Config")).get("Labels"))


def project_note(details: dict[str, Any]) -> list[str]:
    """How long a change to a project's container lasts. Whether a build alone undoes it depends
    on the change, the compose file, the image and the version of Compose."""
    project = labels_of(details).get("com.docker.compose.project")
    if not project:
        return []
    return [
        f"It's part of project {project}: making the container again, as cleaning and then "
        "building the project does, undoes this. A build alone may or may not."
    ]


class ContainerCall:
    """One write tool's call on one container."""

    api = CONTAINER
    look = "get_container"  # the tool that shows what the call is on

    def __init__(
        self, client: DsmClient, operation: str, details: dict[str, Any] | None = None
    ) -> None:
        self.client = client
        self.operation = operation
        self.deadline = CallDeadline()
        self.name = ""
        self.details = details or {}
        self.names: set[str] = set()  # every container's, once one is found

    def refuse(
        self,
        reason: str,
        suggestion: str,
        code: ErrorCode = ErrorCode.UNAVAILABLE,
        **more: Any,
    ) -> NoReturn:
        error_response(
            code,
            f"{self.operation} failed: {reason}",
            retryable=False,
            suggestion=suggestion,
            **more,
        )

    async def find(self, container: str) -> None:
        """The container the caller means, as it is now."""
        listed = await self.deadline.cut(read_containers(self.client, self.operation))
        found = pick(self.operation, "container", "container", container, listed)
        self.names = {str(c.get("name")) for c in listed}
        self.name = str(found.get("name"))
        params = {"name": dsm_str(self.name)}
        reply = as_dict(
            await self.deadline.cut(ask(self.client, self.operation, CONTAINER, "get", params))
        )
        self.details = as_dict(reply.get("details"))
        if as_dict(reply.get("profile")).get("is_package"):
            self.refuse(
                f"{self.name} belongs to a DSM package, which looks after it. Nothing was changed.",
                "Ask the user to manage that package in Package Center instead.",
                ErrorCode.NOT_SUPPORTED,
            )

    async def after(self) -> dict[str, Any] | None:
        """``now``, once DSM accepted a change: a failed read isn't the change's own failure."""
        try:
            return await self.now()
        except (SynologyError, httpx.TransportError) as e:
            self._unread(why(e), isinstance(e, httpx.TransportError))
        except ToolError:  # raw_ask's own, for the package's state or the account's
            self._unread("Container Manager stopped answering", False)

    async def now(self) -> dict[str, Any] | None:
        """The container's details, or None once it's gone. Errors are raised."""
        params = {"name": dsm_str(self.name)}
        try:
            reply = await self.deadline.cut(
                raw_ask(self.client, self.operation, CONTAINER, "get", params)
            )
        except SynologyError as e:
            if e.code in _GONE:
                return None
            raise
        return as_dict(as_dict(reply).get("details"))

    async def send(self, method: str, params: dict[str, Any], *, post_form: bool = False) -> Any:
        """The change itself, and DSM's answer. Its refusals are raised."""
        wait = self.deadline.left() - _RESERVE
        call = raw_ask(
            self.client,
            self.operation,
            self.api,
            method,
            params,
            read_timeout=wait,
            post_form=post_form,
        )
        try:
            return await self.deadline.cut(call, wait)
        except httpx.TransportError as e:
            if never_sent(e):
                raise  # the server's own "unavailable"
            stop = as_dict(self.details.get("Config")).get("StopTimeout")
            slow = stop and method in ("stop", "restart")
            allowed = f" {self.name} may take {stop} s to stop." if slow else ""
            self.refuse(
                f"the NAS hasn't answered yet ({why(e)}). It goes on without this call, so it may "
                f"still be at work on {self.name}, or be done.{allowed}",
                f"Look at it with {self.look} in a minute, before trying again.",
                ErrorCode.TIMEOUT,
            )

    def removes_itself(self) -> bool:
        """Whether Docker was told to remove it once it stops (``--rm``)."""
        return bool(as_dict(self.details.get("HostConfig")).get("AutoRemove"))

    def _unread(self, reason: str, timeout: bool) -> NoReturn:
        self.refuse(
            f"DSM accepted it, but {self.name} couldn't be read afterward "
            f"({reason.rstrip('.')}), so how it ended isn't known.",
            f"Look at it with {self.look} before trying again.",
            ErrorCode.TIMEOUT if timeout else ErrorCode.UNAVAILABLE,
        )


async def refused(call: ContainerCall, error: SynologyError, starts: bool = False) -> NoReturn:
    if error.code == _OTHERS_NETWORK:
        call.refuse(
            f"{call.name} uses another container's network, and that one isn't running or is gone.",
            "get_container names it under Networks. Start that one first, then this one. "
            "If it's gone, this one has to be made again in Container Manager.",
        )
    said, state = docker_message(error), ""
    try:
        now = await call.now()
    except (SynologyError, httpx.TransportError, ToolError):
        pass  # Docker's reason matters more
    else:
        if now is None:
            call.refuse(
                f"{call.name} isn't there any more.",
                "Look with list_containers.",
                ErrorCode.NOT_FOUND,
            )
        state = f" {call.name} is now: {docker_state(now)}."
        if starts and error.code in _NOT_STARTED:  # else it's an earlier start's
            said = said or docker_error(now)
    if not said:
        synology_error_response(call.operation, error)
    call.refuse(
        f"Docker refused: {docker_error(call.details, said).rstrip('.')}.{state}",
        "Tell the user Docker's reason. get_container shows the container's settings.",
    )


def _keep_if_a_stop_deletes(call: ContainerCall) -> None:
    """Refuses the stop of a container Docker would then remove."""
    if call.removes_itself():
        volumes = _unnamed_volumes(call.details)
        lost = f" and the data in its unnamed volumes ({', '.join(volumes)})" if volumes else ""
        call.refuse(
            f"{call.name} was set up to be removed once it stops: a stop deletes it{lost}. "
            "Nothing was changed.",
            "Tell the user. They can stop it in Container Manager if they agree to lose it.",
            ErrorCode.NOT_SUPPORTED,
        )


def _already(call: ContainerCall, action: Action) -> str:
    """What to say when there's nothing to do. A paused container can't be started: refused."""
    before, state = state_word(call.details), docker_state(call.details)
    if action == "stop" and before in DOWN:
        return f"{call.name} is already stopped: {state}. Nothing was changed."
    if action == "stop":
        _keep_if_a_stop_deletes(call)
    if action != "start":
        return ""
    if before in ("running", "restarting"):
        return f"{call.name} is already started: {state}. Nothing was changed."
    if before == "paused":
        # DSM 7.1 answers success and changes nothing; no DSM version has a call to resume one.
        call.refuse(
            f"{call.name} is paused, not stopped, and DSM can't resume it. Nothing was changed.",
            "restart starts its program again from the beginning: ask the user first.",
            ErrorCode.NOT_SUPPORTED,
        )
    return ""


def _stopped(call: ContainerCall, now: dict[str, Any]) -> str:
    if state_word(now) not in DOWN:
        call.refuse(
            f"DSM accepted it, but {call.name} is {docker_state(now)}.",
            "Something may have started it again: ask the user, or look with "
            "list_container_events.",
        )
    return f"Stopped {call.name}: {docker_state(now)}."


def _started(done: str, now: dict[str, Any]) -> str:
    state, after = docker_state(now), state_word(now)
    if after == "running":
        return f"{done}: {state}."
    if after == "exited" and as_dict(now.get("State")).get("ExitCode") == 0:
        return (
            f"{done}, and its program has already ended without an error: {state}. That's usual "
            "for one that does a job and stops."
        )
    return (
        f"{done}, but its program doesn't keep running: {state}. get_container_log shows what it "
        "printed."
    )


def _gone(call: ContainerCall, done: str) -> str:
    reason = ": it was set up to be removed once it stops" if call.removes_itself() else ""
    return f"{done}. It's gone now{reason}."


async def started_reply(call: ContainerCall, done: str) -> str:
    """How it is a moment after a start."""
    await asyncio.sleep(_SETTLE)
    now = await call.after()
    return _gone(call, done) if now is None else _started(done, now)


async def control_container(client: DsmClient, container: str, action: Action) -> str:
    call = ContainerCall(client, f"{action.capitalize()} container")
    await call.find(container)
    if text := _already(call, action):
        return text
    try:
        await call.send(action, {"name": dsm_str(call.name)})
    except SynologyError as e:
        await refused(call, e, starts=action != "stop")
    done = f"{_DONE[action]} {call.name}"
    if action != "stop":
        return await started_reply(call, done)
    now = await call.after()
    return _gone(call, done) if now is None else _stopped(call, now)


def _unnamed_volumes(details: dict[str, Any]) -> list[str]:
    """Where the container has volumes without a name of their own: Docker deletes those with it,
    though DSM doesn't say so."""
    return [
        str(m.get("Destination"))
        for m in dicts(details.get("Mounts"))
        if m.get("Type") == "volume" and _UNNAMED.fullmatch(str(m.get("Name")))
    ]


async def delete_container(client: DsmClient, container: str, delete_volumes: bool = False) -> str:
    call = ContainerCall(client, "Delete container")
    await call.find(container)
    name, state = call.name, docker_state(call.details)
    if state_word(call.details) not in DOWN:
        _keep_if_a_stop_deletes(call)  # rather than advise a stop
        call.refuse(
            f"{name} isn't stopped: {state}. Nothing was deleted.",
            "Ask the user whether to stop it with control_container, then delete it.",
        )
    volumes = _unnamed_volumes(call.details)
    if volumes and not delete_volumes:
        call.refuse(
            f"{name} keeps data in volumes that have no name, which are deleted with it: "
            f"{', '.join(volumes)}. Nothing was deleted.",
            "Tell the user. Once they agree to lose that data, call again with "
            "delete_volumes=true.",
            ErrorCode.INVALID_PARAMETER,
            param="delete_volumes",
            value=False,
        )
    try:
        # As Container Manager's own page sends it, which never forces one that runs.
        params = {"name": dsm_str(name), "force": "false", "preserve_profile": "false"}
        await call.send("delete", params)
    except SynologyError as e:
        await refused(call, e)
    now = await call.after()
    if now is not None and state_word(now) != "removing":
        call.refuse(
            f"DSM accepted it, but {name} is still there: {docker_state(now)}.",
            "Something may have made it again: look with list_container_events.",
        )
    # Not one another container uses, or that was mounted by its 64-digit name.
    lost = f" Docker usually deletes its unnamed volumes too ({', '.join(volumes)})."
    lost = lost if volumes else ""
    project = labels_of(call.details).get("com.docker.compose.project")
    again = f" It was part of project {project}, which makes it again when it's built."
    return (
        f"Deleted {name}.{lost} Its image, its named volumes and the NAS's folders it used are "
        f"still there.{again if project else ''}"
    )
