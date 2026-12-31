"""control_container and delete_container. What DSM answers is as captured on the four vdsm
versions (probes c14 and c15, 2026-12-31)."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest

from mcp_synology.core import deadline
from mcp_synology.modules.containers.control import control_container, delete_container
from tests.modules.containers.dsm import VERSIONS, Nas, err, ok
from tests.virtual_clock import VirtualClock


@pytest.fixture(autouse=True)
async def _clock(monkeypatch: pytest.MonkeyPatch) -> None:
    VirtualClock(monkeypatch).patch_module(deadline)


def refused(code: int, message: str = "") -> dict[str, Any]:
    """DSM's refusal with Docker's reason, JSON in a string."""
    errors = {"errors": json.dumps({"message": message}) if message else ""}
    return {"success": False, "error": {"code": code, "errors": errors}}


class Box(Nas):
    """A NAS on which ``web``'s state is ``before``, and ``after`` once ``method`` was sent.
    ``after`` None: it's gone."""

    def __init__(
        self,
        method: str,
        before: dict[str, Any],
        after: dict[str, Any] | None = None,
        *,
        answer: Any = None,
        version: str = "7.4.1",
    ) -> None:
        super().__init__(version)
        self.sent: list[dict[str, str]] = []
        self.details = self.reply("Container get", name="web")["details"]
        self.details["State"] |= before
        self.whole = self.reply("Container get", name="web")

        def act(query: dict[str, str]) -> Any:
            self.sent.append(query)
            if after is None:
                self.instead["Container get"] = err(1301)
            else:
                self.details["State"] |= after
            return ok({}) if answer is None else answer

        self.instead |= {
            f"Container {method}": act,
            "Container get": lambda query: ok(self.whole),
        }


RUNNING = {"Status": "running", "ExitCode": 0}
EXITED = {"Status": "exited", "ExitCode": 137}
PAUSED = {"Status": "paused"}
LOOPING = {"Status": "restarting", "ExitCode": 7}


@pytest.mark.parametrize("version", VERSIONS)
@pytest.mark.parametrize(
    ("action", "before", "after", "text"),
    [
        ("stop", RUNNING, EXITED, "Stopped web: exited (code 137)."),
        ("stop", PAUSED, EXITED, "Stopped web: exited (code 137)."),
        ("stop", LOOPING, {"Status": "exited"}, "Stopped web: exited (code 7)."),
        ("stop", RUNNING, None, "Stopped web. It's gone now."),
        ("start", EXITED, None, "Started web. It's gone now."),
        ("start", EXITED, RUNNING, "Started web: running."),
        ("start", {"Status": "created"}, RUNNING, "Started web: running."),
        ("start", EXITED, {"Status": "exited", "ExitCode": 0}, "ended without an error"),
        ("start", EXITED, {"Status": "exited", "ExitCode": 3}, "doesn't keep running: exited"),
        ("start", EXITED, LOOPING, "doesn't keep running: restarting (last exit code 7)"),
        ("restart", PAUSED, RUNNING, "Restarted web: running."),
        ("restart", RUNNING, RUNNING, "Restarted web: running."),
    ],
)
async def test_an_action(version: str, action: Any, before: Any, after: Any, text: str) -> None:
    nas = Box(action, before, after, version=version)
    assert text in await nas.run(control_container, "web", action)
    assert nas.sent == [{"name": '"web"'}]


@pytest.mark.parametrize(
    ("action", "before", "text"),
    [
        ("stop", EXITED, "already stopped"),
        ("stop", {"Status": "created"}, "already stopped"),
        ("start", RUNNING, "already started"),
        ("start", LOOPING, "already started: restarting"),
    ],
)
async def test_nothing_to_do(action: Any, before: Any, text: str) -> None:
    nas = Box(action, before)
    assert text in await nas.run(control_container, "web", action)
    assert nas.sent == []


async def test_a_paused_container_cant_be_started() -> None:
    nas = Box("start", PAUSED)
    error = await nas.error(control_container, "web", "start")
    assert error["code"] == "not_supported" and "paused" in error["message"] and nas.sent == []


async def test_a_packages_container_is_left_alone() -> None:
    for tool, more in ((control_container, ("stop",)), (delete_container, ())):
        nas = Box("stop", RUNNING)
        nas.whole["profile"]["is_package"] = True
        error = await nas.error(tool, "web", *more)
        assert error["code"] == "not_supported" and "Package Center" in error["suggestion"]
        assert nas.sent == []


async def test_dockers_reason_without_the_command() -> None:
    path = "myapp --password hunter9\n-x"
    said = f"failed to create task: exec: {json.dumps(path)}: executable file not found in $PATH"
    nas = Box("start", {"Status": "created"}, {"ExitCode": 127}, answer=refused(1004, said))
    nas.details["Path"] = path
    error = await nas.error(control_container, "web", "start")
    assert "executable file not found" in error["message"] and "hunter9" not in str(error)
    assert "web is now: created" in error["message"] and error["retryable"] is False


async def test_a_reason_that_isnt_json_is_read_from_the_container() -> None:
    answer = {"success": False, "error": {"code": 1004, "errors": {"errors": "{no"}}}
    after = {"Status": "created", "Error": "port is already allocated"}
    nas = Box("start", {"Status": "created"}, after, answer=answer)
    message = (await nas.error(control_container, "web", "start"))["message"]
    assert "Docker refused: port is already allocated." in message


async def test_a_refusal_without_a_reason() -> None:
    nas = Box("start", EXITED, EXITED, answer=refused(1202))
    assert "1202" in (await nas.error(control_container, "web", "start"))["message"]
    nas = Box("start", EXITED, EXITED, answer=refused(1307))
    assert (
        "another container's network"
        in (await nas.error(control_container, "web", "start"))["message"]
    )
    nas = Box("start", EXITED, None, answer=err(117))
    assert (await nas.error(control_container, "web", "start"))["code"] == "not_found"


@pytest.mark.parametrize("code", [1301, 1810])
async def test_a_missing_network_isnt_a_missing_container(code: int) -> None:
    after = {**EXITED, "Error": "network nn not found"}
    error = await Box("start", EXITED, after, answer=refused(code)).error(
        control_container, "web", "start"
    )
    assert "Docker refused: network nn not found." in error["message"]
    assert "isn't there" not in error["message"]


async def test_a_change_may_take_nearly_the_whole_call() -> None:
    """The client's usual read timeout is shorter than many programs take to stop."""
    nas, waits = Box("stop", RUNNING, EXITED), []
    usual = nas._handler

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params["method"] == "stop":
            waits.append(request.extensions["timeout"]["read"])
        return usual(request)

    nas._handler = handler  # type: ignore[method-assign]
    await nas.run(control_container, "web", "stop")
    assert waits and 36 < waits[0] < 37.1  # 45 s, but for the 8 the last read may need


async def test_a_refused_stop_doesnt_give_an_old_starts_error() -> None:
    nas = Box("stop", {**RUNNING, "Error": "port is already allocated"}, {}, answer=refused(1301))
    assert "port" not in (await nas.error(control_container, "web", "stop"))["message"]


async def test_a_stop_that_didnt_hold() -> None:
    error = await Box("stop", RUNNING, RUNNING).error(control_container, "web", "stop")
    assert "is running" in error["message"] and error["retryable"] is False


async def test_a_stop_that_outlasts_the_call() -> None:
    nas = Box("stop", RUNNING, RUNNING, answer=httpx.ReadTimeout(""))
    nas.details["Config"]["StopTimeout"] = 120
    error = await nas.error(control_container, "web", "stop")
    assert error["code"] == "timeout" and error["retryable"] is False
    assert "goes on without this call" in error["message"] and "120 s" in error["message"]
    nas = Box("start", EXITED, RUNNING, answer=httpx.ReadTimeout(""))
    nas.details["Config"]["StopTimeout"] = 120
    assert "120 s" not in (await nas.error(control_container, "web", "start"))["message"]


async def test_a_program_that_ends_a_moment_later() -> None:
    """DSM's own answer comes while it still runs: the state is read after a wait."""
    nas = Box("start", EXITED, RUNNING)
    loop = asyncio.get_running_loop()

    def get(query: dict[str, str]) -> Any:
        if nas.sent and loop.time() >= began + 1:
            nas.details["State"] |= {"Status": "exited", "ExitCode": 3}
        return ok(nas.whole)

    began = loop.time()
    nas.instead["Container get"] = get
    assert "doesn't keep running" in await nas.run(control_container, "web", "start")


async def test_a_container_that_removes_itself_isnt_stopped() -> None:
    nas = Box("stop", RUNNING)
    nas.details["HostConfig"]["AutoRemove"] = True
    nas.details["Mounts"] = [{"Type": "volume", "Name": "a" * 64, "Destination": "/data"}]
    error = await nas.error(control_container, "web", "stop")
    assert error["code"] == "not_supported" and "(/data)" in error["message"] and nas.sent == []
    error = await nas.error(delete_container, "web")
    assert "(/data)" in error["message"] and "control_container" not in error["suggestion"]
    nas = Box("restart", RUNNING, RUNNING)
    nas.details["HostConfig"]["AutoRemove"] = True
    assert "Restarted web" in await nas.run(control_container, "web", "restart")
    nas = Box("start", EXITED)
    nas.details["HostConfig"]["AutoRemove"] = True
    assert "set up to be removed" in await nas.run(control_container, "web", "start")


@pytest.mark.parametrize("answer", [504, refused(1202), refused(114), refused(1004)])
async def test_an_earlier_starts_error_isnt_this_ones(answer: Any) -> None:
    nas = Box("delete", {**EXITED, "Error": "port is already allocated"}, {}, answer=answer)
    message = (await nas.error(delete_container, "web"))["message"]
    assert "Docker refused" not in message and "port" not in message


async def test_a_change_that_never_reached_the_nas() -> None:
    with pytest.raises(httpx.ConnectError):
        await Box("stop", RUNNING, RUNNING, answer=httpx.ConnectError("")).run(
            control_container, "web", "stop"
        )


@pytest.mark.parametrize("broken", [err(1202), err(102), err(105), httpx.ReadTimeout("")])
async def test_a_failed_look_afterward_isnt_the_changes_failure(broken: Any) -> None:
    for method, tool, more in (
        ("stop", control_container, ("stop",)),
        ("delete", delete_container, ()),
    ):
        nas = Box(method, RUNNING if method == "stop" else EXITED, EXITED)
        nas.packages(ContainerManager="stop")  # asked after a 102
        reads = [ok(nas.whole)]
        nas.instead["Container get"] = lambda query, reads=reads: reads.pop() if reads else broken
        error = await nas.error(tool, "web", *more)
        assert "DSM accepted it" in error["message"] and error["retryable"] is False


# --- delete_container -------------------------------------------------------------


@pytest.mark.parametrize("version", VERSIONS)
async def test_a_delete(version: str) -> None:
    nas = Box("delete", EXITED, version=version)
    nas.details["Mounts"] = [{"Type": "volume", "Name": "keep", "Destination": "/k"}]
    nas.details["Config"]["Labels"] = {}
    text = await nas.run(delete_container, "web")
    assert text.startswith("Deleted web.") and "unnamed" not in text and "project" not in text
    assert nas.sent == [{"name": '"web"', "force": "false", "preserve_profile": "false"}]


@pytest.mark.parametrize("state", [RUNNING, PAUSED, LOOPING])
async def test_only_a_stopped_one_is_deleted(state: Any) -> None:
    nas = Box("delete", state)
    error = await nas.error(delete_container, "web", True)
    assert "isn't stopped" in error["message"] and nas.sent == []


async def test_unnamed_volumes_are_asked_about() -> None:
    nas = Box("delete", EXITED)
    nas.details["Mounts"] = [
        {"Type": "volume", "Name": "a" * 64, "Destination": "/data"},
        {"Type": "volume", "Name": "keep", "Destination": "/kept"},
        {"Type": "bind", "Source": "/volume1/x", "Destination": "/bound"},
    ]
    nas.details["Config"]["Labels"] = {"com.docker.compose.project": "shop"}
    error = await nas.error(delete_container, "web")
    assert error["param"] == "delete_volumes" and "/data." in error["message"]
    assert "/kept" not in error["message"] and nas.sent == []
    text = await nas.run(delete_container, "web", True)
    assert "unnamed volumes too (/data)" in text and "project shop" in text


async def test_a_delete_that_didnt_hold() -> None:
    error = await Box("delete", EXITED, EXITED).error(delete_container, "web")
    assert "is still there" in error["message"]
