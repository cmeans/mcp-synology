"""Making, changing, building, starting, stopping and deleting a project (Docker Compose).

DSM takes any text as a compose file and says what's wrong with it only in the log of the build
that fails, and a build goes on without the call that started it. So each tool reads the project
again afterward (docs/specs/containers-module-spec.md, "Changing projects")."""

from __future__ import annotations

import asyncio
import contextlib
import re
from typing import TYPE_CHECKING, Any, Literal, NoReturn

import httpx
from mcp.server.mcpserver.exceptions import ToolError

from mcp_synology.core.display import shown
from mcp_synology.core.dsm_values import as_dict, dicts, dsm_str
from mcp_synology.core.errors import ErrorCode, SynologyError
from mcp_synology.core.formatting import synology_error_response
from mcp_synology.modules.containers.control import DOWN, ContainerCall, never_sent
from mcp_synology.modules.containers.helpers import (
    CONTAINER,
    PROJECT,
    docker_state,
    is_running,
    pick,
    raw_ask,
    read_containers,
    state_word,
    why,
)
from mcp_synology.modules.containers.image_changes import nas_path
from mcp_synology.modules.containers.projects import (
    containers_table,
    output_lines,
    read_projects,
    status_of,
    unreadable,
)

if TYPE_CHECKING:
    from mcp_synology.core.client import DsmClient

ProjectAction = Literal["start", "stop", "restart"]
_DONE = {"start": "Started", "stop": "Stopped", "restart": "Restarted"}
_RESERVE = 8.0  # kept back for the reads after the work
_LEAST_BUILD = 5.0  # a build is only started with this long for DSM to take it
_SETTLE = 2.0  # how long a program gets to fail before its state is read
_NAME = re.compile(r"[a-z0-9][a-z0-9_-]*")
_NO_FOLDER, _BUSY, _NAME_TAKEN, _FOLDER_TAKEN, _UNKNOWN = 2100, 2101, 2102, 2103, 2104
_FAILED = (2201, 2202, 2203)
_BLANK = "variable is not set. Defaulting to a blank string"
# DSM's count of the project's containers is off: a stop, restart or clean is refused, a delete
# leaves them, and a build that added one answers this though it worked.
_MISCOUNTED = 1202
_LEFT_RUNNING = re.compile(r"Found orphan containers \(\[([^\]]*)\]\)")
_TWO_FILES = (
    "If that doesn't help, its folder may hold two compose files: DSM counts no build then."
)
_UNNAMED = re.compile(r"[0-9a-f]{64}")
_EXAMPLE = "/docker/shop"


def _name(container: dict[str, Any]) -> str:
    return str(container.get("Name") or container.get("name")).removeprefix("/")


class ProjectCall(ContainerCall):
    """One write tool's call on one project; ``details`` is what ``Project get`` says of it."""

    api = PROJECT
    look = "get_container_project"

    def __init__(self, client: DsmClient, operation: str) -> None:
        super().__init__(client, operation)
        self.params: dict[str, Any] = {}
        self.step = ""  # what this call did already, before the build
        self.note = ""  # what to say after a build that worked

    async def projects(self) -> list[dict[str, Any]]:
        return await self.deadline.cut(read_projects(self.client, self.operation))

    async def find(self, project: str) -> None:
        found = pick(self.operation, "project", "project", project, await self.projects())
        self.take(found)
        try:
            now = await self.now()
        except SynologyError as e:
            unreadable(self.operation, found, e)
        if now is None:
            self.gone()
        self.details = now
        if self.details.get("is_package"):
            self.refuse(
                f"{self.name} belongs to a DSM package, which looks after it. Nothing was changed.",
                "Ask the user to manage that package in Package Center instead.",
                ErrorCode.NOT_SUPPORTED,
            )
        if self.details.get("status") == "BUILDING":
            self.busy()

    def take(self, project: dict[str, Any]) -> None:
        self.name = str(project.get("name"))
        # Quoted: DSM reads an ID that starts with digits as a number otherwise.
        self.params = {"id": dsm_str(str(project.get("id")))}

    async def now(self) -> dict[str, Any] | None:
        try:
            reply = await self.deadline.cut(
                raw_ask(self.client, self.operation, PROJECT, "get", self.params)
            )
        except SynologyError as e:
            if e.code == _UNKNOWN:
                return None
            raise
        return as_dict(reply)

    def busy(self) -> NoReturn:
        nothing = "" if self.step else " Nothing was changed."
        self.refuse(
            f"{self.name} is being built, and DSM takes no other change until that's done."
            f"{nothing}",
            "Look at it with get_container_project, and try again once it's built.",
        )

    def gone(self) -> NoReturn:
        self.refuse(
            f"{self.name} isn't there any more.",
            "Look with list_container_projects.",
            ErrorCode.NOT_FOUND,
        )

    async def work(self, method: str) -> str | None:
        """A build, start, stop or clean, and what it printed; None when the NAS hasn't answered
        in time. It goes on by itself then."""
        wait = self.deadline.left() - _RESERVE
        call = raw_ask(self.client, self.operation, PROJECT, method, self.params, read_timeout=wait)
        try:
            reply = await self.deadline.cut(call, wait)
        except httpx.TransportError as e:
            if never_sent(e):
                raise
            return None
        except SynologyError as e:
            if e.code == _BUSY:
                self.busy()
            if e.code == _UNKNOWN:
                self.gone()
            raise
        return str(as_dict(reply).get("log") or "")

    async def printed(self) -> str:
        """What the last work printed, or nothing when that can't be read."""
        try:
            log = await self.deadline.cut(
                raw_ask(self.client, self.operation, PROJECT, "log", self.params)
            )
        except (SynologyError, httpx.TransportError, ToolError):
            return ""
        return str(log or "")

    async def reason(self) -> str:
        """The last thing the work printed, which is why it failed."""
        skip = ("Exit Code:", "You may need to escape any $")
        lines = [x for x in output_lines(await self.printed()) if not x.startswith(skip)]
        return lines[-1].rstrip(".") if lines else ""

    async def failed(self, error: SynologyError, what: str) -> NoReturn:
        """A refused build, start, stop or restart: why, and what runs all the same."""
        if error.code not in (*_FAILED, _MISCOUNTED):
            synology_error_response(self.operation, error)
        reason = "" if error.code == _MISCOUNTED and what != "build" else await self.reason()
        try:
            now = await self.now()
        except (SynologyError, httpx.TransportError, ToolError):
            now = None
        table = containers_table(now or {})
        state = f"\n\nIts containers now:\n{table}" if table else ""
        if error.code == _MISCOUNTED and what != "build":
            bad = as_dict(now).get("status") == "BUILD_FAILED"
            cause = (
                "Its last build failed: get_container_project shows why. Once that's fixed,"
                if bad
                else "For all of them,"
            )
            more = "" if bad else f" {_TWO_FILES}"
            self.refuse(
                f"DSM doesn't {what} {self.name} as a whole: it has had no build that DSM counts "
                f"as good since its containers changed.{state}",
                f"control_container stops or starts one container at a time. {cause} build it with "
                f"build_container_project (without remake), which starts it, then try again.{more}",
            )
        self.refuse(
            f"DSM couldn't {what} {self.name}: "
            f"{reason or f'it gives no reason (code {error.code})'}.{state}",
            "Tell the user the reason. get_container_project shows all that was printed. A "
            "problem in the compose file is fixed with edit_container_project.",
        )

    async def still_at_it(self, what: str) -> str:
        """The reply when time ran out. DSM has no call that stops the work."""
        try:
            now = await self.now()
        except (SynologyError, httpx.TransportError, ToolError):
            status = "its status couldn't be read"
        else:
            if now is None:
                self.gone()
            status = f"its status is: {status_of(now)}"
        return (
            f"{self.step}The NAS hasn't finished {what} {self.name} yet; {status}. It goes on "
            "without this call and can't be stopped from here. Don't start it again: look with "
            "get_container_project in a minute."
        )

    async def outcome(self, done: str) -> str:
        """How the containers are a moment after a start, kept in ``details``."""
        await asyncio.sleep(_SETTLE)
        now = await self.after()
        if now is None:
            self.gone()
        self.details = now
        table = containers_table(now)
        lines = [f"{done}. Status: {status_of(now)}."]
        # By the containers: after a failed build, a good start leaves the status at that failure.
        ended = any(state_word(c) != "running" for c in dicts(now.get("containers")))
        if ended and now.get("status") != "BUILDING":
            lines.append("get_container_log shows why a container ended.")
        return "\n".join([*lines, "", table] if table else lines)

    async def worked_anyway(self) -> str | None:
        """What a build printed that DSM answered with an error though Compose had none, or None
        when it did fail. A second build sets DSM's count right. It's only sent when it changes
        nothing else: it would start a program again that has done its job and ended."""
        log = await self.printed()
        if output_lines(log)[-1:] != ["Exit Code: 0"]:
            return None
        self.note = (
            "\n\nDSM counts this build as failed, though it worked. Until a build counts, it "
            "doesn't stop, restart or remake the project as a whole. build_container_project "
            "usually sets that right"
        )
        two = f". {_TWO_FILES}"
        await asyncio.sleep(_SETTLE)
        try:
            containers = dicts(as_dict(await self.now()).get("containers"))
            if not all(map(is_running, containers)):
                self.note += (
                    ", but starts the programs again that have ended, such as one that does a job "
                    f"once: ask the user first{two}"
                )
                return log
            self.note += two
            if not self.deadline.has(_RESERVE + _LEAST_BUILD):
                return log
            if await self.work("build") is not None:
                self.note = ""
        except (SynologyError, httpx.TransportError, ToolError):
            pass  # the first build worked all the same
        return log

    async def build(self, done: str) -> str:
        if self.step and not self.deadline.has(_RESERVE + _LEAST_BUILD):
            return (
                f"{self.step}That took most of this call's time, so it isn't built yet: "
                "build_container_project does it."
            )
        try:
            log = await self.work("build")
        except httpx.TransportError as e:  # never sent
            if not self.step:
                raise  # the server's own "unavailable"
            self.refuse(
                f"the NAS couldn't be reached ({why(e)}). It isn't built.",
                "Build it with build_container_project.",
            )
        except SynologyError as e:
            log = await self.worked_anyway() if e.code == _MISCOUNTED else None
            if log is None:
                await self.failed(e, "build")
        if log is None:
            return await self.still_at_it("building")
        text = await self.outcome(done) + self.note
        if _BLANK in log:
            text += (
                "\n\nA variable the compose file uses isn't set, so it was left blank. If a $ is "
                "part of a value, such as a password, it's written $$ there. "
                "get_container_project names the variable."
            )
        # A program can print such a line too, so only the project's own containers count.
        said = {n for found in _LEFT_RUNNING.findall(log) for n in found.split()}
        own = [_name(c) for c in dicts(self.details.get("containers"))]
        if left := sorted(said.intersection(own)):
            text += (
                f"\n\nNo longer in the compose file, but still there: {', '.join(left)}. Ask the "
                "user whether to stop and delete them (control_container, delete_container)."
            )
        return text


def _check_compose(call: ProjectCall, compose: str) -> None:
    """Only that there is one: DSM's Compose is what reads it, at the build. Never echoed, since
    it can hold passwords."""
    if not compose.strip() or "\x00" in compose:
        call.refuse(
            "compose is empty, or holds a NUL character. Nothing was changed.",
            "Give the whole text of the compose file.",
            ErrorCode.INVALID_PARAMETER,
            param="compose",
        )


async def _file_there(call: ProjectCall, folder: str) -> str:
    """The compose file that's in the folder already, or nothing."""
    params = {"path": dsm_str(folder)}
    try:
        reply = as_dict(
            await call.deadline.cut(
                raw_ask(call.client, call.operation, PROJECT, "get_share_info", params)
            )
        )
    except SynologyError as e:
        synology_error_response(call.operation, e)
    if not reply.get("is_docker_compose_yml_exist"):
        return ""
    return str(reply.get("compose_path") or "").rpartition("/")[2] or "a compose file"


def _name_taken(call: ProjectCall) -> NoReturn:
    call.refuse(
        f"there's already a project named {call.name}. Nothing was created.",
        "Use another name, or change that one with edit_container_project.",
        ErrorCode.ALREADY_EXISTS,
        param="name",
        value=call.name,
    )


def _folder_taken(call: ProjectCall, folder: str) -> NoReturn:
    call.refuse(
        f"the folder {shown(folder)} already has a project. Nothing was created.",
        "Use another folder. list_container_projects shows which project has it.",
        ErrorCode.ALREADY_EXISTS,
        param="folder",
        value=folder,
    )


def _create_refused(call: ProjectCall, error: SynologyError, folder: str) -> NoReturn:
    # 2101 until the NAS has its first project. Nothing else could be busy: it's a new one.
    if error.code in (_NO_FOLDER, _BUSY):
        call.refuse(
            f"DSM doesn't find the folder {shown(folder)} on the NAS. Nothing was created.",
            "Start with a shared folder, such as /docker/shop. If the folder isn't there yet, ask "
            "the user whether to make it (File Station's create_folder, or DSM).",
            ErrorCode.NOT_FOUND,
            param="folder",
            value=folder,
        )
    if error.code == _NAME_TAKEN:
        _name_taken(call)
    if error.code == _FOLDER_TAKEN:
        _folder_taken(call, folder)
    synology_error_response(call.operation, error)


async def create_container_project(
    client: DsmClient,
    name: str,
    folder: str,
    compose: str | None = None,
    replace_file: bool = False,
    build: bool = True,
) -> str:
    call = ProjectCall(client, "Create container project")
    call.name = name.strip()
    if not _NAME.fullmatch(call.name):  # DSM takes an empty one
        call.refuse(
            "DSM doesn't take that name. Nothing was created.",
            "Use letters (a to z), digits, `-` and `_`, starting with a letter or digit.",
            ErrorCode.INVALID_PARAMETER,
            param="name",
            value=name,
        )
    path = nas_path(call, folder, "folder", _EXAMPLE)
    if compose is not None:
        _check_compose(call, compose)
    listed = await call.projects()  # DSM 7.1 has none: refused here
    if any(p.get("name") == call.name for p in listed):
        _name_taken(call)
    # Before the file's check, which would offer to write over the other project's file.
    if any(str(p.get("share_path")).rstrip("/") == path.rstrip("/") for p in listed):
        _folder_taken(call, path)
    there = await _file_there(call, path)
    if compose is None and not there:
        call.refuse(
            f"there's no compose file in {shown(path)}, or no such folder. Nothing was created.",
            "Give its text in compose.",
            ErrorCode.INVALID_PARAMETER,
            param="compose",
        )
    if compose is not None and there and not replace_file:
        call.refuse(
            f"{shown(path)} already has {there}, which this would write over. Nothing was created.",
            "Ask the user: leave compose out to use that file, set replace_file to replace it, "
            "or choose another folder.",
            ErrorCode.ALREADY_EXISTS,
            param="folder",
            value=folder,
        )
    params = {
        "name": dsm_str(call.name),
        "share_path": dsm_str(path),
        "enable_service_portal": "false",
        "service_portal_name": dsm_str(""),
        "service_portal_port": "0",
        "service_portal_protocol": dsm_str("http"),
    }
    if compose is not None:
        params["content"] = dsm_str(compose)
    try:
        made = as_dict(await call.send("create", params, post_form=True))
    except SynologyError as e:
        _create_refused(call, e, path)
    call.take({"name": call.name, "id": made.get("id")})
    done = f"Created project {call.name} in {shown(path)}"
    if not build:
        return f"{done}. It isn't built yet: build_container_project makes its containers."
    call.operation = (
        f"Create container project: {call.name} was created (don't create it again), but its build"
    )
    call.step = f"{done}. "
    return await call.build(f"{done} and built it")


async def edit_container_project(
    client: DsmClient, project: str, compose: str, build: bool = True
) -> str:
    call = ProjectCall(client, "Edit container project")
    _check_compose(call, compose)
    await call.find(project)
    try:
        await call.send("update", {**call.params, "content": dsm_str(compose)}, post_form=True)
    except SynologyError as e:
        if e.code == _BUSY:
            call.busy()
        if e.code == _UNKNOWN:
            call.gone()
        synology_error_response(call.operation, e)
    done = f"Replaced the compose file of {call.name}"
    if not build:
        return f"{done}. Its containers are as they were until build_container_project applies it."
    call.operation = (
        f"Edit container project: the compose file of {call.name} was replaced, but its build"
    )
    call.step = f"{done}. "
    return await call.build(f"{done} and built it")


async def build_container_project(client: DsmClient, project: str, remake: bool = False) -> str:
    call = ProjectCall(client, "Build container project")
    await call.find(project)
    if remake:
        try:
            cleaned = await call.work("clean")
        except SynologyError as e:
            await call.failed(e, "clean")
        if cleaned is None:
            text = await call.still_at_it("removing the containers of")
            return f"{text} Build it once they're gone."
        call.step = f"Removed the containers of {call.name}. "
        call.operation = (
            f"Build container project: the containers of {call.name} were removed, but its build"
        )
    return await call.build(f"Built {call.name}")


async def control_compose_project(client: DsmClient, project: str, action: ProjectAction) -> str:
    call = ProjectCall(client, f"{action.capitalize()} container project")
    await call.find(project)
    containers = dicts(call.details.get("containers"))
    states = {state_word(c) for c in containers}
    if not containers:
        call.refuse(
            f"{call.name} has no containers to {action}. Nothing was changed.",
            "build_container_project makes them, and starts them.",
        )
    if action == "start" and states == {"running"}:
        return f"{call.name} is already started. Nothing was changed."
    if action == "stop" and states <= DOWN:
        return f"{call.name} is already stopped. Nothing was changed."
    if action == "start" and "paused" in states:
        names = ", ".join(_name(c) for c in containers if state_word(c) == "paused")
        call.refuse(
            f"{names} is paused, not stopped, and DSM can't resume it. Nothing was changed.",
            "control_container with restart starts that one's program again from the beginning: "
            "ask the user first.",
            ErrorCode.NOT_SUPPORTED,
        )
    try:
        log = await call.work(action)
    except SynologyError as e:
        await call.failed(e, action)
    if log is None:
        return await call.still_at_it({"stop": "stopping"}.get(action, f"{action}ing"))
    if action != "stop":
        return await call.outcome(f"{_DONE[action]} {call.name}")
    now = await call.after()
    if now is None:
        call.gone()
    up = [c for c in dicts(now.get("containers")) if state_word(c) not in DOWN]
    if up:
        names = ", ".join(f"{_name(c)} ({docker_state(c)})" for c in up)
        call.refuse(
            f"DSM accepted it, but these aren't stopped: {names}.",
            "Something may have started them again: ask the user, or look with "
            "list_container_events.",
        )
    return f"Stopped {call.name}. Its containers now:\n\n{containers_table(now)}"


async def _left(
    call: ProjectCall, containers: list[dict[str, Any]], names: str
) -> list[dict[str, Any]]:
    """Those of a deleted project's containers that are still there, as the NAS lists them."""
    try:
        listed = await call.deadline.cut(read_containers(call.client, call.operation))
    except (httpx.TransportError, ToolError):
        call.refuse(
            f"{call.name} is deleted, but whether its containers are too couldn't be read: "
            f"{names}. They may still be running.",
            "Look with list_containers. control_container stops one, and delete_container "
            "deletes it.",
        )
    ids = {c.get("Id") or c.get("id") for c in containers}
    return [c for c in listed if c.get("id") in ids and state_word(c) != "removing"]


async def _remove(call: ProjectCall, container: dict[str, Any]) -> None:
    """Stops and deletes one. Whether it's gone is read afterward, so an error isn't raised."""
    name = {"name": dsm_str(_name(container))}
    steps = [("delete", {**name, "force": "false", "preserve_profile": "false"})]
    if state_word(container) not in DOWN:
        steps.insert(0, ("stop", name))
    with contextlib.suppress(SynologyError, httpx.TransportError, ToolError):
        for method, params in steps:
            wait = call.deadline.left() - _RESERVE
            ask = raw_ask(call.client, call.operation, CONTAINER, method, params, read_timeout=wait)
            await call.deadline.cut(ask, wait)


async def _remove_what_dsm_left(call: ProjectCall, containers: list[dict[str, Any]]) -> str:
    """After some builds DSM deletes only the project, and its containers go on running. Gives
    what to say of the network, which stays then."""
    if not containers:
        return ""
    left = await _left(call, containers, ", ".join(map(_name, containers)))
    if not left:
        return ""
    await asyncio.gather(*(_remove(call, c) for c in left))
    if still := await _left(call, left, ", ".join(map(_name, left))):
        names = ", ".join(f"{_name(c)} ({docker_state(c)})" for c in still)
        call.refuse(
            f"{call.name} is deleted, but these containers of it are still there: {names}.",
            "Tell the user. control_container stops one, and delete_container deletes it.",
        )
    networks = sorted(
        {
            str(n)
            for c in containers
            for n in as_dict(as_dict(c.get("NetworkSettings")).get("Networks"))
            if str(n).startswith(f"{call.name}_")
        }
    )
    if not networks:
        return ""
    return (
        f" DSM left the network it used: {', '.join(networks)}. If nothing else needs it, ask the "
        "user whether to delete it (delete_container_network)."
    )


async def delete_container_project(client: DsmClient, project: str) -> str:
    call = ProjectCall(client, "Delete container project")
    await call.find(project)
    containers = dicts(call.details.get("containers"))
    if containers:  # where to look when DSM doesn't answer: it may delete only the project
        names = ", ".join(map(_name, containers))
        call.look = f"list_container_projects, and list_containers for its containers ({names}),"
    try:
        await call.send("delete", call.params)
    except SynologyError as e:
        if e.code == _BUSY:
            call.busy()
        if e.code == _UNKNOWN:
            call.gone()
        synology_error_response(call.operation, e)
    if await call.after() is not None:
        call.refuse(
            f"DSM accepted it, but {call.name} is still there.",
            "Look with get_container_project and list_container_events.",
        )
    network = await _remove_what_dsm_left(call, containers)
    folder = str(call.details.get("share_path") or call.details.get("path") or "its folder")
    removed = f" and its {len(containers)} container{'s' * (len(containers) != 1)}"
    volumes = sorted(
        {
            str(m.get("Name"))
            for c in containers
            for m in dicts(c.get("Mounts"))
            if m.get("Type") == "volume"
        },
        key=lambda n: (bool(_UNNAMED.fullmatch(n)), n),
    )
    kept = (
        " So are its Docker volumes with their data, which no tool here can delete: "
        f"{', '.join(volumes)}."
        if volumes
        else ""
    )
    return (
        f"Deleted project {call.name}{removed if containers else ''}. {shown(folder)} is still "
        f"there, with the compose file and everything else in it, and so are its images.{kept}"
        f"{network}"
    )
