"""Making, changing, building, starting, stopping and deleting a project. What DSM answers is as on
vdsm 7.2.2, 7.3.2 and 7.4.1 (probes c47 to c52, 2027-01-01)."""

from __future__ import annotations

import json
import logging
from typing import Any

import httpx
import pytest
from mcp.server.mcpserver.exceptions import ToolError

from mcp_synology.core import deadline
from mcp_synology.core.client import DsmClient
from mcp_synology.modules.containers import project_changes
from mcp_synology.modules.containers.helpers import docker_error, program
from mcp_synology.modules.containers.project_changes import (
    build_container_project,
    control_compose_project,
    create_container_project,
    delete_container_project,
    edit_container_project,
)
from mcp_synology.modules.containers.projects import get_container_project
from mcp_synology.server.arguments import _refuse_forging_arguments
from tests.modules.containers.dsm import NEWER, Nas, err, ok
from tests.virtual_clock import VirtualClock

COMPOSE = "services:\n  web:\n    image: nginx:1\n    environment:\n      PW: hunter2\n"
ID = "73132e7a-2666-46ce-b4fe-0f1f30d54900"  # starts as a number does
UP = " Container shop-web-1  Started\nExit Code: 0\n"
VOLUME = "ab" * 32


@pytest.fixture(autouse=True)
async def _clock(monkeypatch: pytest.MonkeyPatch) -> None:
    VirtualClock(monkeypatch).patch_module(deadline)


def box(name: str, status: str = "running", code: int = 0) -> dict[str, Any]:
    return {
        "Id": f"id-{name}",
        "Name": f"/shop-{name}-1",
        "Config": {"Image": "nginx:1", "Labels": {"com.docker.compose.service": name}},
        "State": {"Status": status, "ExitCode": code},
        "Mounts": [
            {"Type": "volume", "Name": "shop_data", "Destination": "/d"},
            {"Type": "volume", "Name": VOLUME, "Destination": "/anon"},
            {"Type": "bind", "Source": "/volume1/docker/shop", "Destination": "/b"},
        ],
    }


class Projects(Nas):
    """A NAS with one project, ``shop``, or none (``project`` is None)."""

    def __init__(self, version: str = "7.4.1") -> None:
        super().__init__(version)
        self.project: dict[str, Any] | None = {
            "id": ID,
            "name": "shop",
            "status": "RUNNING",
            "share_path": "/docker/shop",
            "containers": [box("web")],
        }
        self.file = ""  # the compose file already in the folder
        self.log = UP
        self.sent: dict[str, str] = {}
        self.left: list[dict[str, Any]] = []  # the containers the NAS lists
        for method in ("build", "start", "restart"):
            self.instead[f"Project {method}"] = self.up
        self.instead |= {
            "Project list": lambda _: ok({ID: self.project} if self.project else {}),
            "Project get": self.get,
            "Project log": lambda _: ok(self.log),
            "Project get_share_info": lambda _: ok(
                {
                    "is_docker_compose_yml_exist": bool(self.file),
                    "compose_path": f"/volume1/docker/shop/{self.file}" if self.file else "",
                    "content": "services: {}\n" if self.file else "",
                }
            ),
            "Project create": self.create,
            "Project update": self.update,
            "Project stop": self.stop,
            "Project clean": self.clean,
            "Project delete": self.delete,
            "Container list": lambda _: ok({"containers": self.left}),
            "Container stop": self.stop_one,
            "Container delete": self.delete_one,
        }

    def get(self, query: dict[str, str]) -> Any:
        assert query["id"] == json.dumps(ID)
        return ok(self.project) if self.project else err(2104)

    def create(self, query: dict[str, str]) -> Any:
        self.sent = query
        self.project = {
            "id": ID,
            "name": json.loads(query["name"]),
            "status": "CREATED",
            "share_path": json.loads(query["share_path"]),
            "containers": [],
        }
        return ok(self.project)

    def update(self, query: dict[str, str]) -> Any:
        self.sent = query
        return ok(self.project)

    def up(self, _: dict[str, str]) -> Any:
        assert self.project is not None
        self.project |= {"status": "RUNNING", "containers": [box("web")]}
        return ok({"log": self.log})

    def stop(self, _: dict[str, str]) -> Any:
        assert self.project is not None
        self.project |= {"status": "STOPPED", "containers": [box("web", "exited")]}
        return ok({"log": UP})

    def clean(self, _: dict[str, str]) -> Any:
        assert self.project is not None
        self.project |= {"status": "STOPPED", "containers": []}
        return ok({"log": UP})

    def delete(self, _: dict[str, str]) -> Any:
        self.project = None
        return {"success": True}

    def stop_one(self, query: dict[str, str]) -> Any:
        row = next(c for c in self.left if c["name"] == json.loads(query["name"]))
        row["status"] = "exited"
        return ok({})

    def delete_one(self, query: dict[str, str]) -> Any:
        row = next(c for c in self.left if c["name"] == json.loads(query["name"]))
        if row["status"] == "running":
            return err(1005)
        self.left.remove(row)
        return ok({})

    def fails(self, method: str, code: int, log: str, *containers: dict[str, Any]) -> None:
        def answer(_: dict[str, str]) -> Any:
            assert self.project is not None
            self.project |= {"status": "BUILD_FAILED", "containers": list(containers)}
            self.log = log
            return err(code)

        self.instead[f"Project {method}"] = answer

    @property
    def methods(self) -> list[str]:
        return [s["method"] for s in self.seen]


# --- create -----------------------------------------------------------------------


@pytest.mark.parametrize("version", NEWER)
async def test_a_project_is_made_and_built(version: str) -> None:
    nas = Projects(version)
    nas.project = None
    text = await nas.run(create_container_project, "shop", "/docker/shop", COMPOSE)
    assert text.startswith("Created project shop in /docker/shop and built it. Status: running.")
    assert "shop-web-1" in text and "hunter2" not in text
    assert json.loads(nas.sent["content"]) == COMPOSE
    assert nas.methods == ["list", "get_share_info", "create", "build", "get"]
    sent = {k: v for k, v in nas.sent.items() if k not in ("name", "share_path", "content")}
    assert sent == {
        "enable_service_portal": "false",
        "service_portal_name": '""',
        "service_portal_port": "0",
        "service_portal_protocol": '"http"',
    }
    assert nas.posted == ["create"]  # a URL would put the file's passwords in the NAS's log


async def test_the_file_in_the_folder_is_used_as_it_is() -> None:
    nas = Projects()
    nas.project, nas.file = None, "docker-compose.yml"
    await nas.run(create_container_project, "shop", "/docker/shop")
    assert "content" not in nas.sent  # DSM leaves the file alone then


async def test_a_file_is_replaced_only_when_told() -> None:
    nas = Projects()
    nas.project, nas.file = None, "compose.yaml"
    error = await nas.error(create_container_project, "shop", "/docker/shop", COMPOSE)
    assert error["code"] == "already_exists" and "compose.yaml" in error["message"]
    assert "create" not in nas.methods
    await nas.run(create_container_project, "shop", "/docker/shop", COMPOSE, True)
    assert json.loads(nas.sent["content"]) == COMPOSE


async def test_made_but_not_built() -> None:
    nas = Projects()
    nas.project = None
    text = await nas.run(
        create_container_project, "shop", "/docker/shop", COMPOSE, False, build=False
    )
    assert "isn't built yet" in text and "build" not in nas.methods


@pytest.mark.parametrize("name", ["", " ", "Shop", "-a", "_a", "a.b", "é", "a b"])
async def test_a_name_dsm_refuses_and_an_empty_one(name: str) -> None:
    nas = Projects()
    error = await nas.error(create_container_project, name, "/docker/shop", COMPOSE)
    assert (error["code"], error["param"]) == ("invalid_parameter", "name") and not nas.seen


@pytest.mark.parametrize("folder", ["", "docker/shop", "/home/shop", "/docker/../x"])
async def test_a_folder_that_isnt_one(folder: str) -> None:
    nas = Projects()
    error = await nas.error(create_container_project, "shop", folder, COMPOSE)
    assert (error["code"], error["param"]) == ("invalid_parameter", "folder") and not nas.seen


@pytest.mark.parametrize("compose", ["", " \n", "a\x00hunter2"])
async def test_no_compose_text(compose: str) -> None:
    for tool, where in (
        (create_container_project, ("shop", "/docker/shop")),
        (edit_container_project, ("shop",)),
    ):
        nas = Projects()
        error = await nas.error(tool, *where, compose)
        assert error["param"] == "compose" and "hunter2" not in json.dumps(error)
        assert not nas.seen


async def test_neither_a_text_nor_a_file() -> None:
    nas = Projects()
    nas.project = None
    error = await nas.error(create_container_project, "shop", "/docker/shop")
    assert error["param"] == "compose" and "create" not in nas.methods


@pytest.mark.parametrize(
    ("code", "kind", "param"),
    [(2100, "not_found", "folder"), (2101, "not_found", "folder"), (2102, "already_exists", "name")]
    + [(2103, "already_exists", "folder")],
)
async def test_a_refused_create(code: int, kind: str, param: str) -> None:
    nas = Projects()
    nas.project = None
    nas.instead["Project create"] = err(code)
    error = await nas.error(create_container_project, "shop", "/docker/shop", COMPOSE)
    assert (error["code"], error["param"]) == (kind, param)
    assert "Nothing was created" in error["message"] and "build" not in nas.methods


async def test_other_refusals_keep_their_own_error() -> None:
    nas = Projects()
    nas.project = None
    nas.instead["Project create"] = err(2206)
    assert "2206" in (await nas.error(create_container_project, "a", "/docker/a", "x"))["message"]
    nas.instead["Project get_share_info"] = err(117)
    assert "117" in (await nas.error(create_container_project, "a", "/docker/a", "x"))["message"]
    for tool, call, more in (
        (edit_container_project, "update", ("x",)),
        (delete_container_project, "delete", ()),
        (build_container_project, "build", ()),
    ):
        nas = Projects()
        nas.instead[f"Project {call}"] = err(117)
        message = (await nas.error(tool, "shop", *more))["message"]
        assert "117" in message and "couldn't" not in message


def test_a_compose_file_may_have_line_breaks() -> None:
    """Every other argument with one is refused before its tool is called (#604)."""
    _refuse_forging_arguments({"project": "shop", "compose": COMPOSE})
    with pytest.raises(ToolError):
        _refuse_forging_arguments({"project": "shop\n"})


async def test_a_failed_build_says_the_project_was_made() -> None:
    nas = Projects()
    nas.project = None
    nas.fails("build", 2201, " bad Pulling \\n bad Error \nno such host\n")
    error = await nas.error(create_container_project, "shop", "/docker/shop", COMPOSE)
    assert "shop was created (don't create it again), but its build" in error["message"]
    assert "DSM couldn't build shop: no such host." in error["message"]


@pytest.mark.parametrize(
    ("name", "folder", "param"),
    [("shop", "/docker/other", "name"), ("other", "/docker/shop/", "folder")],
)
async def test_another_projects_name_or_folder(name: str, folder: str, param: str) -> None:
    """Before the file's check, whose advice would be to write over that project's file."""
    nas = Projects()
    nas.file = "compose.yaml"
    error = await nas.error(create_container_project, name, folder, COMPOSE, True)
    assert (error["code"], error["param"]) == ("already_exists", param)
    assert nas.methods == ["list"]


PARSING = "parsing /volume1/docker/shop/compose.yaml: "
ENV = "failed to read /volume1/docker/shop/.env: "


@pytest.mark.parametrize(
    ("log", "reason"),
    [
        (
            f"{PARSING}invalid interpolation format for services.web.environment.PW.\n"
            "You may need to escape any $ with another $.\nhunter2${x\nhunter3\n",
            "invalid interpolation format for services.web.environment.PW",
        ),
        (f"{PARSING}yaml: unknown anchor 'hunter2' referenced\n", "unknown anchor (value hidden)"),
        (
            f"up\n{ENV}line 3: unterminated quoted value 'hunter2\nB=hunter3\n",
            "line 3: unterminated quoted value (value hidden)",
        ),
        (f'{ENV}Invalid template: "${{hunter2"\n', "Invalid template: (value hidden)"),
        (
            f'{ENV}line 2: unexpected character "/" in variable name "hunter2/abc+def"\n',
            'line 2: unexpected character "/" in variable name (value hidden)',
        ),
    ],
)
async def test_a_broken_value_isnt_quoted(log: str, reason: str) -> None:
    """As Compose prints them on vdsm (probes c55, c56)."""
    nas = Projects()
    nas.fails("build", 2201, log)
    error = await nas.error(build_container_project, "shop")
    assert f"{reason}." in error["message"] and "hunter" not in json.dumps(error)
    text = await nas.run(get_container_project, "shop")
    assert "hunter" not in text and "(value hidden)" in text


async def test_a_program_cant_hide_the_rest_of_the_output() -> None:
    nas = Projects()
    for line in ("You may need to escape any $ with another $.", "parsing /x unknown anchor"):
        nas.fails("build", 2201, f"#5 {line}\nno such host\n")
        assert "no such host" in (await nas.error(build_container_project, "shop"))["message"]


async def test_a_variable_that_isnt_set() -> None:
    """As DSM logs it for ``pa$hunter2`` in a value (probe c58). The name can be a password's."""
    nas = Projects()
    nas.log = (
        'time="2027-01-02T01:47:39Z" level=warning msg="The \\"hunter2\\" variable is not set. '
        f'Defaulting to a blank string."\n{UP}'
    )
    text = await nas.run(build_container_project, "shop")
    assert "it was left blank" in text and "written $$" in text and "hunter2" not in text


async def test_a_start_after_a_failed_build() -> None:
    """DSM leaves the status at the failure, though every container runs (probe c54)."""
    nas = Projects()
    assert nas.project is not None
    nas.project["containers"] = [box("web", "exited")]

    def start(_: dict[str, str]) -> Any:
        assert nas.project is not None
        nas.project |= {"status": "BUILD_FAILED", "containers": [box("web")]}
        return ok({"log": UP})

    nas.instead["Project start"] = start
    text = await nas.run(control_compose_project, "shop", "start")
    assert "last build failed" in text and "get_container_log" not in text


async def test_a_restart_that_failed() -> None:
    nas = Projects()
    nas.fails("restart", 2203, "port is already allocated\n")
    error = await nas.error(control_compose_project, "shop", "restart")
    assert "DSM couldn't restart shop: port is already allocated." in error["message"]


@pytest.mark.parametrize("state", ["restarting", "paused"])
async def test_a_stop_that_left_one_up(state: str) -> None:
    nas = Projects()

    def stop(_: dict[str, str]) -> Any:
        assert nas.project is not None
        nas.project["containers"] = [box("web", state)]
        return ok({"log": UP})

    nas.instead["Project stop"] = stop
    error = await nas.error(control_compose_project, "shop", "stop")
    assert "these aren't stopped: shop-web-1" in error["message"]


async def test_the_debug_log_masks_the_file(caplog: pytest.LogCaptureFixture) -> None:
    nas = Projects()
    with caplog.at_level(logging.DEBUG):
        await nas.run(edit_container_project, "shop", COMPOSE)
    assert "hunter2" not in caplog.text


# --- edit and build ---------------------------------------------------------------


async def test_the_file_is_replaced_and_built() -> None:
    nas = Projects()
    text = await nas.run(edit_container_project, "Shop", COMPOSE)
    assert text.startswith("Replaced the compose file of shop and built it. Status: running.")
    assert nas.sent["id"] == json.dumps(ID) and json.loads(nas.sent["content"]) == COMPOSE
    assert nas.posted == ["update"]
    text = await nas.run(edit_container_project, "shop", COMPOSE, build=False)
    assert "until build_container_project applies it" in text


async def test_a_container_that_couldnt_start() -> None:
    nas = Projects()
    log = f" Container a  Starting\nError: port is already allocated.\n{UP[-13:]}"
    nas.fails("build", 2202, log, box("ok"), box("bad", "created"))
    error = await nas.error(build_container_project, "shop")
    assert "DSM couldn't build shop: Error: port is already allocated.\n" in error["message"]
    assert "shop-ok-1" in error["message"] and "created" in error["message"]


@pytest.mark.parametrize("log", [err(117), httpx.ReadTimeout("")])
async def test_a_failure_without_a_reason(log: Any) -> None:
    nas = Projects()
    nas.instead |= {"Project build": err(2201), "Project log": log}
    assert (
        "gives no reason (code 2201)"
        in (await nas.error(build_container_project, "shop"))["message"]
    )
    nas.fails("build", 2201, "")
    nas.instead["Project log"] = ok("")
    assert "no reason" in (await nas.error(build_container_project, "shop"))["message"]


async def test_a_failure_whose_state_cant_be_read() -> None:
    nas = Projects()

    def build(_: dict[str, str]) -> Any:
        nas.instead["Project get"] = err(117)
        return err(2201)

    nas.instead["Project build"] = build
    assert "containers now" not in (await nas.error(build_container_project, "shop"))["message"]


async def test_a_service_no_longer_in_the_file_is_named() -> None:
    nas = Projects()
    # The second line is a program's own, as a Dockerfile's `echo` prints it.
    nas.log = (
        'msg="Found orphan containers ([shop-b-1 shop-c-1]) for this project."\n'
        f"#5 Found orphan containers ([prod-db vault]) for this project\n{UP}"
    )

    def build(_: dict[str, str]) -> Any:
        assert nas.project is not None
        nas.project["containers"] = [box("web"), box("b"), box("c")]
        return ok({"log": nas.log})

    nas.instead["Project build"] = build
    text = await nas.run(build_container_project, "shop")
    assert "No longer in the compose file, but still there: shop-b-1, shop-c-1." in text
    assert "prod-db" not in text and "vault" not in text


async def test_a_build_that_outlasts_the_call() -> None:
    nas = Projects()

    def build(_: dict[str, str]) -> Any:
        assert nas.project is not None
        nas.project["status"] = "BUILDING"
        return httpx.ReadTimeout("")

    nas.instead["Project build"] = build
    text = await nas.run(build_container_project, "shop")
    assert "hasn't finished building shop yet; its status is: being built" in text
    assert nas.methods.count("build") == 1


async def test_a_build_that_outlasts_the_call_and_cant_be_read() -> None:
    nas = Projects()

    def build(_: dict[str, str]) -> Any:
        nas.instead["Project get"] = httpx.ReadTimeout("")
        return httpx.ReadTimeout("")

    nas.instead["Project build"] = build
    text = await nas.run(build_container_project, "shop")
    assert "hasn't finished building shop yet; its status couldn't be read" in text


async def test_a_build_leaves_time_for_the_read_after_it() -> None:
    """A build the NAS never answers is given up with time left for the rest."""
    nas = Projects()
    given: list[float] = []
    request = DsmClient.request

    async def noted(self: DsmClient, api: str, method: str, *args: Any, **named: Any) -> Any:
        if method == "build":
            given.append(named["read_timeout"])
        return await request(self, api, method, *args, **named)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(DsmClient, "request", noted)
        await nas.run(build_container_project, "shop")
    assert given == [pytest.approx(deadline.CALL_DEADLINE - 8.0, abs=0.5)]


async def test_a_program_that_ends_within_two_seconds(monkeypatch: pytest.MonkeyPatch) -> None:
    nas = Projects()

    async def pause(seconds: float) -> None:
        assert seconds == 2.0 and nas.project is not None
        nas.project |= {"status": "STOPPED", "containers": [box("web", "exited", 1)]}

    monkeypatch.setattr(project_changes.asyncio, "sleep", pause)
    assert "exited (code 1)" in await nas.run(build_container_project, "shop")


async def test_a_build_that_was_never_sent_is_an_error() -> None:
    nas = Projects()
    nas.instead["Project build"] = httpx.ConnectError("no route")
    with pytest.raises(httpx.ConnectError):
        await nas.run(build_container_project, "shop")


async def test_remake_deletes_the_containers_first() -> None:
    nas = Projects()
    await nas.run(build_container_project, "shop", remake=True)
    assert [m for m in nas.methods if m in ("clean", "build")] == ["clean", "build"]


async def test_remake_out_of_time() -> None:
    nas = Projects()
    nas.instead["Project clean"] = httpx.ReadTimeout("")
    text = await nas.run(build_container_project, "shop", remake=True)
    assert "hasn't finished removing the containers of shop" in text and "build" not in nas.methods


# A step before the build, and what each tool then says was done.
STEPS: list[tuple[Any, tuple[Any, ...], str]] = [
    (create_container_project, ("shop", "/docker/shop", COMPOSE), "Created project shop"),
    (edit_container_project, ("shop", COMPOSE), "Replaced the compose file of shop"),
    (build_container_project, ("shop", True), "Removed the containers of shop"),
]


def before(tool: Any) -> Projects:
    nas = Projects()
    if tool is create_container_project:
        nas.project = None
    return nas


@pytest.mark.parametrize(("tool", "arguments", "done"), STEPS)
async def test_no_time_left_to_build(
    tool: Any, arguments: tuple[Any, ...], done: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(project_changes, "_LEAST_BUILD", 1000.0)
    nas = before(tool)
    text = await nas.run(tool, *arguments)
    assert text.startswith(done) and "isn't built yet" in text and "build" not in nas.methods


@pytest.mark.parametrize(("tool", "arguments", "done"), STEPS)
async def test_the_build_after_a_step_never_reaches_the_nas(
    tool: Any, arguments: tuple[Any, ...], done: str
) -> None:
    nas = before(tool)
    nas.instead["Project build"] = httpx.ConnectError("no route")
    error = await nas.error(tool, *arguments)
    assert "but its build failed: the NAS couldn't be reached (no route)" in error["message"]
    assert error["retryable"] is False and "build_container_project" in error["suggestion"]


@pytest.mark.parametrize(("tool", "arguments", "done"), STEPS)
async def test_the_build_after_a_step_outlasts_the_call(
    tool: Any, arguments: tuple[Any, ...], done: str
) -> None:
    nas = before(tool)
    nas.instead["Project build"] = httpx.ReadTimeout("")
    text = await nas.run(tool, *arguments)
    assert text.startswith(done) and "hasn't finished building" in text


@pytest.mark.parametrize(("tool", "arguments", "done"), STEPS)
async def test_another_build_after_a_step(tool: Any, arguments: tuple[Any, ...], done: str) -> None:
    nas = before(tool)
    nas.instead["Project build"] = err(2101)
    message = (await nas.error(tool, *arguments))["message"]
    assert "is being built" in message and "Nothing was changed" not in message


async def test_remake_refused() -> None:
    nas = Projects()
    nas.instead["Project clean"] = err(2202)
    assert (
        "couldn't clean shop" in (await nas.error(build_container_project, "shop", True))["message"]
    )


# --- start, stop, restart, delete -------------------------------------------------


@pytest.mark.parametrize(("action", "done"), [("start", "Started"), ("restart", "Restarted")])
async def test_started(action: Any, done: str) -> None:
    nas = Projects()
    assert nas.project is not None
    nas.project["containers"] = [box("web"), box("db", "exited")]
    text = await nas.run(control_compose_project, "shop", action)
    assert text.startswith(f"{done} shop. Status: running.")


@pytest.mark.parametrize(
    ("action", "states", "word"),
    [("start", ("running", "running"), "started"), ("stop", ("exited", "created"), "stopped")],
)
async def test_nothing_to_do(action: Any, states: tuple[str, ...], word: str) -> None:
    nas = Projects()
    assert nas.project is not None
    nas.project["containers"] = [box(f"c{k}", s) for k, s in enumerate(states)]
    text = await nas.run(control_compose_project, "shop", action)
    assert text == f"shop is already {word}. Nothing was changed." and action not in nas.methods


async def test_a_stop_that_didnt() -> None:
    nas = Projects()
    nas.instead["Project stop"] = ok({"log": UP})
    error = await nas.error(control_compose_project, "shop", "stop")
    assert "these aren't stopped: shop-web-1 (running)" in error["message"]


async def test_a_program_that_ends_at_once() -> None:
    nas = Projects()
    assert nas.project is not None
    nas.project["containers"] = [box("web", "exited")]

    def start(_: dict[str, str]) -> Any:
        assert nas.project is not None
        nas.project |= {"status": "STOPPED", "containers": [box("web", "exited", 1)]}
        return ok({"log": UP})

    nas.instead["Project start"] = start
    text = await nas.run(control_compose_project, "shop", "start")
    assert "Status: stopped." in text and "get_container_log" in text and "exited (code 1)" in text


async def test_stopped() -> None:
    nas = Projects()
    text = await nas.run(control_compose_project, "shop", "stop")
    assert text.startswith("Stopped shop.") and "exited (code 0)" in text


async def test_a_stop_that_outlasts_the_call() -> None:
    nas = Projects()
    nas.instead["Project stop"] = httpx.ReadTimeout("")
    text = await nas.run(control_compose_project, "shop", "stop")
    assert "hasn't finished stopping shop yet; its status is: running" in text


async def test_dsm_wont_stop_one_it_miscounts() -> None:
    nas = Projects()
    nas.instead["Project stop"] = err(1202)
    error = await nas.error(control_compose_project, "shop", "stop")
    assert "no build that DSM counts as good since" in error["message"]
    assert "shop-web-1" in error["message"] and "control_container" in error["suggestion"]


async def test_nothing_to_start() -> None:
    nas = Projects()
    assert nas.project is not None
    nas.project["containers"] = []
    error = await nas.error(control_compose_project, "shop", "start")
    assert "no containers to start" in error["message"] and "start" not in nas.methods


async def test_deleted() -> None:
    text = await Projects().run(delete_container_project, "shop")
    assert text.startswith("Deleted project shop and its 1 container. /docker/shop is still there")
    assert text.endswith(f"which no tool here can delete: shop_data, {VOLUME}.")


async def test_deleted_before_it_was_built() -> None:
    nas = Projects()
    assert nas.project is not None
    nas.project["containers"] = []
    text = await nas.run(delete_container_project, "shop")
    assert text.startswith("Deleted project shop. ") and "volumes" not in text


async def test_still_there_after_a_delete() -> None:
    nas = Projects()
    nas.instead["Project delete"] = {"success": True}
    assert "still there" in (await nas.error(delete_container_project, "shop"))["message"]


# --- every one --------------------------------------------------------------------

CHANGES: list[tuple[Any, tuple[Any, ...], str]] = [
    (edit_container_project, (COMPOSE,), "update"),
    (build_container_project, (), "build"),
    (control_compose_project, ("stop",), "stop"),
    (delete_container_project, (), "delete"),
]


@pytest.mark.parametrize(("tool", "more", "call"), CHANGES)
async def test_while_its_being_built(tool: Any, more: tuple[Any, ...], call: str) -> None:
    nas = Projects()
    assert nas.project is not None
    nas.project["status"] = "BUILDING"
    assert "is being built" in (await nas.error(tool, "shop", *more))["message"]
    assert call not in nas.methods
    nas = Projects()  # a build that starts in between
    nas.instead[f"Project {call}"] = err(2101)
    assert "is being built" in (await nas.error(tool, "shop", *more))["message"]


@pytest.mark.parametrize(("tool", "more", "call"), CHANGES)
async def test_a_packages_project(tool: Any, more: tuple[Any, ...], call: str) -> None:
    nas = Projects()
    assert nas.project is not None
    nas.project["is_package"] = True
    assert (await nas.error(tool, "shop", *more))["code"] == "not_supported"
    assert call not in nas.methods


@pytest.mark.parametrize(("tool", "more", "call"), CHANGES)
async def test_gone_in_between(tool: Any, more: tuple[Any, ...], call: str) -> None:
    nas = Projects()
    nas.instead[f"Project {call}"] = err(2104)
    assert (await nas.error(tool, "shop", *more))["code"] == "not_found"


@pytest.mark.parametrize("reply", [{"log": UP}, httpx.ReadTimeout("")])
@pytest.mark.parametrize("action", ["start", "stop"])
async def test_gone_afterward(reply: Any, action: Any) -> None:
    nas = Projects()
    assert nas.project is not None
    nas.project["containers"] = [box("web"), box("db", "exited")]

    def answer(_: dict[str, str]) -> Any:
        nas.project = None
        return ok(reply) if isinstance(reply, dict) else reply

    nas.instead[f"Project {action}"] = answer
    error = await nas.error(control_compose_project, "shop", action)
    assert error["code"] == "not_found"


async def test_gone_before_the_change() -> None:
    nas = Projects()
    nas.instead["Project get"] = err(2104)
    assert (await nas.error(build_container_project, "shop"))["code"] == "not_found"
    assert "build" not in nas.methods


async def test_a_project_that_cant_be_read() -> None:
    nas = Projects()
    nas.instead["Project get"] = err(117)
    assert "117" in (await nas.error(build_container_project, "shop"))["message"]


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [(t, ("shop", *m)) for t, m, _ in CHANGES]
    + [(create_container_project, ("shop", "/docker/shop", COMPOSE))],
)
async def test_dsm_71_has_none(tool: Any, arguments: tuple[Any, ...]) -> None:
    assert (await Nas("7.1").error(tool, *arguments))["code"] == "not_supported"


# --- DSM's count is off (QA r1; probes c59 to c63) ------------------------------------


def listed(name: str, status: str = "running", kind: str = "") -> dict[str, Any]:
    return {"id": kind or f"id-{name}", "name": f"shop-{name}-1", "status": status}


async def test_containers_dsm_left_after_a_delete() -> None:
    nas = Projects()
    assert nas.project is not None
    web = box("web") | {
        "NetworkSettings": {"Networks": {"shop_default": {}, "proxy": {}, "shopping": {}}}
    }
    nas.project["containers"] = [web, box("db", "created")]
    # Another project's.
    others = [listed("x", kind="other")]
    nas.left = [listed("db", "created"), listed("web"), *others]
    text = await nas.run(delete_container_project, "shop")
    assert text.startswith("Deleted project shop and its 2 containers.")
    assert "DSM left the network it used: shop_default. If nothing else" in text
    assert nas.left == others
    sent = next(s for s in nas.seen if s["api"].endswith("Container") and s["method"] == "delete")
    assert (sent["force"], sent["preserve_profile"]) == ("false", "false")
    assert sorted(m for m in nas.methods if m in ("stop", "delete")) == ["delete"] * 3 + ["stop"]


async def test_nothing_is_left_after_a_delete() -> None:
    nas = Projects()
    nas.left = [listed("web", "removing"), listed("x", kind="other")]
    text = await nas.run(delete_container_project, "shop")
    assert "network" not in text and nas.methods.count("delete") == 1 and len(nas.left) == 2


async def test_a_container_made_again_with_the_same_name_is_kept() -> None:
    nas = Projects()
    nas.left = [listed("web", kind="newer")]
    await nas.run(delete_container_project, "shop")
    assert len(nas.left) == 1 and "stop" not in nas.methods


@pytest.mark.parametrize("answer", [err(1005), httpx.ReadTimeout("")])
@pytest.mark.parametrize("step", ["stop", "delete"])
async def test_a_container_that_cant_be_deleted(step: str, answer: Any) -> None:
    nas = Projects()
    nas.left = [listed("web")]
    nas.instead[f"Container {step}"] = answer
    message = (await nas.error(delete_container_project, "shop"))["message"]
    assert "shop is deleted, but these containers of it are still there: shop-web-1" in message


async def test_a_delete_without_an_answer_says_where_to_look() -> None:
    nas = Projects()
    nas.instead["Project delete"] = httpx.ReadTimeout("")
    error = await nas.error(delete_container_project, "shop")
    assert "list_containers for its containers (shop-web-1)" in error["suggestion"]


@pytest.mark.parametrize("answer", [err(117), httpx.ReadTimeout("")])
async def test_whats_left_cant_be_read(answer: Any) -> None:
    nas = Projects()
    nas.instead["Container list"] = answer
    message = (await nas.error(delete_container_project, "shop"))["message"]
    assert "shop is deleted, but" in message and "shop-web-1. They may still be" in message


def miscounts(nas: Projects, times: int, *containers: dict[str, Any], log: str = UP) -> None:
    """The next ``times`` builds work, but DSM answers 1202."""
    answers = [err(1202)] * times

    def build(_: dict[str, str]) -> Any:
        assert nas.project is not None
        nas.project |= {"status": "RUNNING", "containers": list(containers)}
        nas.log = log
        return answers.pop() if answers else ok({"log": " Container shop-web-1  Running\n"})

    nas.instead["Project build"] = build


async def test_a_service_added() -> None:
    nas = Projects()
    miscounts(nas, 1, box("web"), box("db"))
    text = await nas.run(edit_container_project, "shop", COMPOSE)
    assert text.startswith("Replaced the compose file of shop and built it. Status: running.")
    assert "shop-db-1" in text and "counts" not in text and nas.methods.count("build") == 2


async def test_a_build_dsm_never_counts() -> None:
    nas = Projects()
    miscounts(nas, 9, box("web"))
    text = await nas.run(build_container_project, "shop")
    assert text.startswith("Built shop. Status: running.") and "two compose files" in text
    assert nas.methods.count("build") == 2


async def test_a_program_that_ended_isnt_started_again() -> None:
    nas = Projects()
    miscounts(nas, 1, box("web"), box("job", "exited"))
    text = await nas.run(build_container_project, "shop")
    assert "DSM counts this build as failed, though it worked" in text
    assert "starts the programs again that have ended" in text and "ask the user" in text
    assert nas.methods.count("build") == 1


async def test_a_worked_build_that_cant_be_read_at_first() -> None:
    nas = Projects()
    miscounts(nas, 1, box("web"))
    reads: list[str] = []

    def get(query: dict[str, str]) -> Any:
        reads.append("get")
        return httpx.ReadTimeout("") if len(reads) == 2 else nas.get(query)

    nas.instead["Project get"] = get
    text = await nas.run(build_container_project, "shop")
    assert "ask the user first. If that doesn't help" in text and nas.methods.count("build") == 1


async def test_a_second_build_needs_time(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(project_changes, "_LEAST_BUILD", 1000.0)
    nas = Projects()
    miscounts(nas, 1, box("web"))
    text = await nas.run(build_container_project, "shop")
    assert "though it worked" in text and nas.methods.count("build") == 1


async def test_a_miscounted_build_that_did_fail() -> None:
    nas = Projects()
    miscounts(nas, 1, box("web"), log="Exit Code: 0\nno such host\nExit Code: 1\n")
    message = (await nas.error(build_container_project, "shop"))["message"]
    assert "couldn't build shop: no such host." in message and nas.methods.count("build") == 1


async def test_a_moved_folder() -> None:
    for tool, more in (
        (get_container_project, ()),
        (build_container_project, ()),
        (delete_container_project, ()),
    ):
        nas = Projects()
        nas.instead["Project get"] = err(2105)
        error = await nas.error(tool, "shop", *more)
        assert (
            error["code"] == "not_found"
            and "isn't there any more: /docker/shop" in error["message"]
        )


async def test_a_paused_container_isnt_started() -> None:
    nas = Projects()
    assert nas.project is not None
    nas.project["containers"] = [box("web"), box("db", "paused")]
    error = await nas.error(control_compose_project, "shop", "start")
    assert "shop-db-1 is paused" in error["message"] and "start" not in nas.methods
    for action in ("stop", "restart"):  # DSM does both
        await nas.run(control_compose_project, "shop", action)
        nas.project["containers"] = [box("web"), box("db", "paused")]


@pytest.mark.parametrize(
    ("said", "shown"),
    [
        ('exec: "/bin/x --p=hunter2": stat /bin/x --p=hunter2', 'exec: "/bin/x": stat /bin/x'),
        (r'exec: "/bin/x --p=\"hunter2\"": stat /bin/x --p="hunter2"', "stat /bin/x"),
        (r'exec: "/bin/x --p=hun\\ter2": stat /bin/x --p=hun\ter2', "stat /bin/x"),
        ('exec: "/bin/x\\t--p=hunter2": stat /bin/x\t--p=hunter2', "stat /bin/x"),
        ('exec: "/bin/x a\\nhunter2": stat /bin/x a\nhunter2', "stat /bin/x"),
        ('exec: "PW=hunter2 /bin/x"', 'exec: "(hidden)"'),
        ('exec: "PW=hunter2"', 'exec: "(hidden)"'),
        ('exec: "/bin/a=b": stat /bin/a=b', 'exec: "/bin/a=b": stat /bin/a=b'),
        # A stray character may be the cause, so it stays.
        ('exec: " /bin/x": stat  /bin/x', 'exec: " /bin/x": stat  /bin/x'),
        (r'exec: "/bin/x\r": stat /bin/x', r'exec: "/bin/x\r": stat /bin/x'),
        ('exec: "/bin/no": stat /bin/no', 'exec: "/bin/no": stat /bin/no'),
    ],
)
async def test_a_programs_arguments_arent_quoted(said: str, shown: str) -> None:
    """As Docker writes them on vdsm (probe c64)."""
    nas = Projects()
    nas.fails("build", 2202, f"process: {said}: no such file or directory: unknown\nExit Code: 1\n")
    error = await nas.error(build_container_project, "shop")
    assert f"{shown}: no such file or directory: unknown." in error["message"]
    assert "ter2" not in error["message"]
    text = await nas.run(get_container_project, "shop")
    assert "ter2" not in text and "no such file" in text


async def test_a_program_without_a_reason_hides_the_rest() -> None:
    nas = Projects()
    nas.fails("build", 2202, 'exec: "/bin/x a": stat /bin/x a hunter2\nhunter3\n')
    error = await nas.error(build_container_project, "shop")
    assert 'exec: "/bin/x": stat /bin/x.' in error["message"] and "hunter" not in error["message"]


async def test_an_ended_container_while_its_built_again() -> None:
    nas = Projects()

    def build(_: dict[str, str]) -> Any:
        assert nas.project is not None
        nas.project |= {"status": "BUILDING", "containers": [box("web", "exited")]}
        return ok({"log": UP})

    nas.instead["Project build"] = build
    assert "why a container ended" not in await nas.run(build_container_project, "shop")


async def test_a_second_build_that_outlasts_the_call() -> None:
    nas = Projects()
    answers: list[Any] = [httpx.ReadTimeout(""), err(1202)]
    nas.instead["Project build"] = lambda _: answers.pop()
    text = await nas.run(build_container_project, "shop")
    assert text.startswith("Built shop.") and "though it worked" in text and not answers


async def test_containers_left_without_a_network_of_the_project() -> None:
    nas = Projects()
    nas.left = [listed("web")]
    text = await nas.run(delete_container_project, "shop")
    assert "network" not in text and not nas.left


@pytest.mark.parametrize(
    ("status", "said", "unsaid"),
    [("BUILD_FAILED", "Once that's fixed", "two compose"), ("RUNNING", "two compose", "fixed")],
)
async def test_what_to_do_about_a_miscount(status: str, said: str, unsaid: str) -> None:
    nas = Projects()
    assert nas.project is not None
    nas.project["status"] = status
    nas.instead["Project stop"] = err(1202)
    advice = (await nas.error(control_compose_project, "shop", "stop"))["suggestion"]
    assert said in advice and unsaid not in advice and advice.startswith("control_container stops")


@pytest.mark.parametrize("command", ["PW=hunter2", "PW=hunter2 /bin/x --go"])
def test_a_variable_before_a_containers_program_is_hidden(command: str) -> None:
    """Docker takes it for the program, and names it in a container's error too."""
    error = docker_error({"Path": command}, f'exec: "{command}": stat {command}: no such file')
    assert error == 'exec: "(hidden)": stat (hidden): no such file'
    assert program(command) == "(hidden)" and program("/bin/a=b c") == "/bin/a=b"
