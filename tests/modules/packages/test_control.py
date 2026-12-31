"""control_package and uninstall_package, against DSM's behavior on the four vdsm versions."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from mcp_synology.modules.packages.control import control_package, uninstall_package
from tests.modules.packages.center import (
    UNINSTALLATION,
    Center,
    on_the_clock,
    refused,
    unread_after,
)
from tests.modules.packages.dsm import VERSIONS, err


@pytest.fixture(autouse=True)
async def _clock(monkeypatch: pytest.MonkeyPatch) -> None:
    on_the_clock(monkeypatch)


@pytest.mark.parametrize("version", VERSIONS)
async def test_stop_and_start(version: str) -> None:
    nas = Center(version)
    text = await nas.run(control_package, package="download station", action="stop")
    assert text.startswith("Stopped Download Station (DownloadStation), version ")
    assert json.loads(nas.sent("stop")[0]["id"]) == "DownloadStation"
    text = await nas.run(control_package, package="DownloadStation", action="start")
    assert text.startswith("Started Download Station (DownloadStation)")


@pytest.mark.parametrize(("action", "word"), [("stop", "stopped"), ("start", "running")])
async def test_already_so(action: str, word: str) -> None:
    nas = Center()
    nas.package("DownloadStation")["additional"]["status"] = "stop" if action == "stop" else word
    text = await nas.run(control_package, package="DownloadStation", action=action)
    assert text == f"Download Station is already {word}. Nothing was changed."
    assert not nas.sent(action)


async def test_dsms_own_packages_arent_stopped_or_uninstalled() -> None:
    """DSM's API does both, and answers success."""
    nas = Center()
    error = await nas.error(control_package, package="Python2", action="stop")
    assert error["code"] == "not_supported" and "doesn't let Python2 be stopped" in error["message"]
    error = await nas.error(uninstall_package, package="Python2")
    assert error["code"] == "not_supported" and "part of DSM" in error["message"]
    assert not nas.sent("stop") and not nas.sent("uninstall")


async def test_a_package_that_isnt_there() -> None:
    """DSM answers success for one."""
    nas = Center()
    for error in (
        await nas.error(control_package, package="nosuch", action="stop"),
        await nas.error(uninstall_package, package="nosuch"),
    ):
        assert error["code"] == "not_found" and error["retryable"] is False
    assert (await nas.error(uninstall_package, package=" "))["param"] == "package"
    assert {q["method"] for q in nas.seen} == {"list"}


async def test_needed_by_others() -> None:
    nas = Center()
    package = "SynologyApplicationService"
    error = await nas.error(control_package, package=package, action="stop")
    assert "Synology Application Service is needed by Synology Photos." in error["message"]
    assert "Nothing was changed" in error["message"]
    error = await nas.error(uninstall_package, package=package)
    assert "Synology Application Service is needed by Synology Photos." in error["message"]
    # A name is a publisher's text: never in the advice a model may follow.
    assert "Photos" not in error["suggestion"] and "uninstall" in error["suggestion"]


async def test_a_stop_names_only_the_running_ones() -> None:
    nas = Center()
    for name, status in (("One", "running"), ("Two", "stop"), ("Three", "running")):
        nas.add(name, dependent_packages={"DownloadStation": ""}, status=status)
    error = await nas.error(control_package, package="DownloadStation", action="stop")
    assert "Download Station is needed by One, Three." in error["message"]
    error = await nas.error(uninstall_package, package="DownloadStation")
    assert "Download Station is needed by One, Three" in error["message"]


@pytest.mark.parametrize("details", [{}, {"errors": "odd"}, {"errors": {"packages": None}}])
async def test_a_refusal_without_names(details: dict[str, object]) -> None:
    """Then the installed list says who needs it."""
    nas = Center()
    for method, code in (("stop", 4582), ("uninstall", 4562), ("start", 4584)):
        nas.replies = {method: {"success": False, "error": {"code": code, **details}}}
        tool = uninstall_package if method == "uninstall" else control_package
        action = {} if method == "uninstall" else {"action": method}
        package = "SynologyApplicationService"
        if method == "start":
            package = "SynologyPhotos"
            for each in ("SynologyPhotos", "SynologyApplicationService"):
                nas.package(each)["additional"]["status"] = "stop"
        error = await nas.error(tool, package=package, **action)
        other = "Application Service" if method == "start" else "needed by Synology Photos"
        assert other in error["message"]


async def test_without_names_a_stopped_one_isnt_in_the_way_of_a_stop() -> None:
    nas = Center()
    for name, status in (("One", "running"), ("Two", "stop")):
        nas.add(name, dependent_packages={"DownloadStation": ""}, status=status)
    nas.replies = {"stop": refused(4582), "uninstall": refused(4562)}
    error = await nas.error(control_package, package="DownloadStation", action="stop")
    assert "is needed by One. " in error["message"]
    error = await nas.error(uninstall_package, package="DownloadStation")
    assert "is needed by One, Two. " in error["message"]


async def test_two_more_of_dsms_refusals() -> None:
    nas = Center()
    nas.replies = {"uninstall": refused(4530), "start": refused(4580)}
    error = await nas.error(uninstall_package, package="DownloadStation")
    assert "already uninstalling Download Station" in error["message"] and error["retryable"]
    nas.package("DownloadStation")["additional"]["status"] = "stop"
    error = await nas.error(control_package, package="DownloadStation", action="start")
    assert "doesn't run Download Station" in error["message"]
    assert "update_package" in error["suggestion"] and error["retryable"] is False


@pytest.mark.parametrize("value", [None, "no", 0])
async def test_only_true_lets_a_package_be_stopped_or_uninstalled(value: object) -> None:
    nas = Center()
    nas.package("DownloadStation")["additional"] |= {"startable": value, "ctl_uninstall": value}
    error = await nas.error(control_package, package="DownloadStation", action="stop")
    assert error["code"] == "not_supported"
    error = await nas.error(uninstall_package, package="DownloadStation")
    assert error["code"] == "not_supported" and not nas.sent("uninstall")


async def test_dsm_refuses_the_account_at_the_change() -> None:
    nas = Center()
    nas.replies = {"stop": err(105)}
    error = await nas.error(control_package, package="DownloadStation", action="stop")
    assert "changing packages needs a DSM administrator account" in error["message"]


async def test_a_start_without_what_it_needs() -> None:
    nas = Center()
    for package in ("SynologyPhotos", "SynologyApplicationService"):
        nas.package(package)["additional"]["status"] = "stop"
    error = await nas.error(control_package, package="SynologyPhotos", action="start")
    assert "needs Synology Application Service running first" in error["message"]


async def test_dsms_own_names_come_first() -> None:
    """They can differ from the names this account's list has."""
    nas = Center()
    named = {"packages": "Named By DSM", "unstart_packages": "Named By DSM"}
    nas.replies = {
        m: refused(c, **named) for m, c in (("stop", 4582), ("uninstall", 4562), ("start", 4584))
    }
    package = "SynologyApplicationService"
    errors = [
        await nas.error(control_package, package=package, action="stop"),
        await nas.error(uninstall_package, package=package),
    ]
    nas.package("SynologyPhotos")["additional"]["status"] = "stop"
    errors.append(await nas.error(control_package, package="SynologyPhotos", action="start"))
    for error in errors:
        assert "Named By DSM" in error["message"]
        assert "Synology Photos." not in error["message"]


@pytest.mark.parametrize(
    ("failure", "code", "why"),
    [
        (httpx.ReadTimeout("x"), "timeout", "ReadTimeout"),
        (httpx.ConnectError("x"), "timeout", "ConnectError"),
        (httpx.Response(502, text="<html>"), "unavailable", "502"),
        (err(100), "unavailable", "Unknown error"),
    ],
)
@pytest.mark.parametrize("method", ["stop", "start", "uninstall"])
async def test_accepted_but_the_list_cant_be_read(
    method: str, failure: Any, code: str, why: str
) -> None:
    """The change is done: a failed read isn't its failure, nor a reason to send it again."""
    nas = Center()
    if method == "start":
        nas.package("DownloadStation")["additional"]["status"] = "stop"
    unread_after(nas, method, failure)
    error = await nas.error(
        uninstall_package if method == "uninstall" else control_package,
        package="DownloadStation",
        **({} if method == "uninstall" else {"action": method}),
    )
    assert "DSM accepted it, but the installed packages couldn't be read" in error["message"]
    assert ".)" not in error["message"]
    assert why in error["message"] and "isn't known whether Download Station" in error["message"]
    assert (error["code"], error["retryable"]) == (code, False)


async def test_a_settling_state_is_waited_for() -> None:
    nas = Center()
    nas.ignores = {"stop"}
    seen = 0
    real = nas._handler

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal seen
        if nas.sent("stop") and request.url.params["method"] == "list":
            seen += 1
            nas.package("DownloadStation")["additional"]["status"] = (
                "stopping" if seen < 4 else "stop"
            )
        return real(request)

    nas._handler = handler  # type: ignore[method-assign]
    text = await nas.run(control_package, package="DownloadStation", action="stop")
    assert text.startswith("Stopped") and seen == 4


@pytest.mark.parametrize(
    "status", ["starting", "upgrading", "installing", "stopping", "uninstalling"]
)
async def test_a_busy_package_is_left_alone(status: str) -> None:
    """Right after a boot, DSM answers success to a stop and changes nothing."""
    nas = Center()
    nas.package("DownloadStation")["additional"]["status"] = status
    for error in (
        await nas.error(control_package, package="DownloadStation", action="stop"),
        await nas.error(uninstall_package, package="DownloadStation"),
    ):
        assert f"is {status}" in error["message"] and error["retryable"] is True
    assert not nas.sent("stop") and not nas.sent("uninstall")


async def test_success_that_changed_nothing() -> None:
    nas = Center()
    nas.ignores = {"stop", "uninstall"}
    error = await nas.error(control_package, package="DownloadStation", action="stop")
    assert "DSM accepted it, but Download Station is running" in error["message"]
    assert len(nas.sent("list")) == 7
    error = await nas.error(uninstall_package, package="DownloadStation")
    assert "still installed" in error["message"]


async def test_uninstall() -> None:
    nas = Center()
    nas.package("DownloadStation")["additional"]["is_uninstall_pages"] = True  # as captured
    text = await nas.run(uninstall_package, package="Download Station")
    assert text.startswith("Uninstalled Download Station (DownloadStation), version 4.1.2-5012.")
    assert "Package Center asks questions" in text and "data is normally kept" in text
    assert not nas.has("DownloadStation")
    nas.add("Plain", is_uninstall_pages=False)
    assert "asks questions" not in await nas.run(uninstall_package, package="Plain")


async def test_an_ordinary_account() -> None:
    nas = Center(user=True)
    error = await nas.error(control_package, package="SynologyPhotos", action="stop")
    assert error["code"] == "permission_denied"
    error = await nas.error(uninstall_package, package="SynologyPhotos")
    assert error["code"] == "permission_denied" and "administrator" in error["suggestion"]
    # Its list has no `startable`, so a stop isn't sent; a start is, and DSM refuses it.
    assert not nas.sent("stop") and not nas.sent("uninstall")
    nas.package("SynologyPhotos")["additional"]["status"] = "stop"
    error = await nas.error(control_package, package="SynologyPhotos", action="start")
    assert error["code"] == "permission_denied" and nas.sent("start")


async def test_no_answer() -> None:
    nas = Center()
    nas.replies = {"stop": httpx.ReadTimeout("x"), "uninstall": httpx.ReadTimeout("x")}
    for error in (
        await nas.error(control_package, package="DownloadStation", action="stop"),
        await nas.error(uninstall_package, package="DownloadStation"),
    ):
        assert error["code"] == "timeout" and error["retryable"] is False
        assert "It may still be at work on Download Station" in error["message"]
    # A request that never left is the server's to report, as retryable.
    nas.replies = {"stop": httpx.ConnectError("x")}
    with pytest.raises(httpx.ConnectError):
        await nas.run(control_package, package="DownloadStation", action="stop")


async def test_no_such_api() -> None:
    nas = Center()
    del nas.apis[UNINSTALLATION]
    assert (await nas.error(uninstall_package, package="DownloadStation"))["code"] == (
        "api_not_found"
    )
