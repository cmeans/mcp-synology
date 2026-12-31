"""install_package and update_package, against DSM's behavior on the four vdsm versions."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from mcp_synology.modules.packages.installing import install_package, update_package
from tests.modules.packages.center import Center, ok, on_the_clock, unread_after
from tests.modules.packages.dsm import PACKAGE, err


@pytest.fixture(autouse=True)
async def _clock(monkeypatch: pytest.MonkeyPatch) -> None:
    on_the_clock(monkeypatch)


def changed(nas: Center) -> list[str]:
    return [json.loads(q["name"]) for q in nas.seen if q["method"] in ("install", "upgrade")]


async def test_install() -> None:
    nas = Center()
    nas.sell("TextEditor", dname="Text Editor")
    text = await nas.run(install_package, package="text editor")
    assert text == "Installed Text Editor (TextEditor), version 2.0-1: running."
    (sent,) = nas.sent("install")
    assert json.loads(sent["checksum"]) == "12345678901234567890123456789012"
    assert json.loads(sent["volume_path"]) == "/volume1"
    assert (sent["beta"], sent["is_syno"], sent["installrunpackage"]) == ("false", "true", "true")


async def test_already_installed() -> None:
    nas = Center("7.2.2")
    text = await nas.run(install_package, package="SAN Manager")
    assert "SAN Manager is already installed: version 1.0.10-0314" in text
    assert "update_package updates it" in text
    text = await nas.run(install_package, package="DownloadStation")
    assert "Nothing was changed." in text and "update_package" not in text
    assert changed(nas) == []


async def test_dsm_says_it_finished_but_nothing_is_installed() -> None:
    nas = Center()
    nas.sell("NoteStation", dname="Note Station")
    nas.fails = {"NoteStation"}
    error = await nas.error(install_package, package="NoteStation")
    assert "without Note Station version 2.0-1 being installed" in error["message"]
    assert error["retryable"] is False


async def test_what_it_needs_is_named_first_then_installed_in_order() -> None:
    nas = Center()
    nas.sell("PHP8.2", dname="PHP 8.2")
    nas.sell("NoteStation", dname="Note Station", deppkgs={"PHP8.2": {">=": "8.2.5"}})
    error = await nas.error(install_package, package="NoteStation")
    assert "needs these installed or updated first: PHP 8.2. Nothing was" in error["message"]
    assert error["param"] == "include_others" and changed(nas) == []
    text = await nas.run(install_package, package="NoteStation", include_others=True)
    assert text.splitlines() == [
        "Installed PHP 8.2 (PHP8.2), version 2.0-1: running.",
        "Installed Note Station (NoteStation), version 2.0-1: running.",
    ]
    assert changed(nas) == ["PHP8.2", "NoteStation"]


async def test_a_dependency_that_fails_ends_it() -> None:
    nas = Center()
    nas.sell("A")
    nas.sell("B")
    nas.sell("C", deppkgs={"A": "", "B": ""})
    nas.fails = {"B"}
    error = await nas.error(install_package, package="C", include_others=True)
    assert "without B version" in error["message"]
    assert "Done before that: Installed A (A)" in error["message"]
    assert changed(nas) == ["A", "B"]


async def test_other_packages_that_stop_are_named() -> None:
    nas = Center("7.2.2")
    nas.offer("ScsiTarget")["qupgrade"] = True
    nas.plan = {"paused_pkgs": ["SynologyPhotos"]}
    error = await nas.error(update_package, package="ScsiTarget")
    assert "these stop while it's done: Synology Photos" in error["message"]
    text = await nas.run(update_package, package="ScsiTarget", include_others=True)
    assert text.startswith("Updated SAN Manager")
    assert "DSM said these would stop while it's done: Synology Photos." in text


@pytest.mark.parametrize("shape", ["DownloadStation", {"pkg": "DownloadStation"}])
@pytest.mark.parametrize(
    ("key", "why"),
    [
        ("conflicted_pkgs", "can't be installed along with: Download Station"),
        ("broken_pkgs", "would break: Download Station"),
        ("replaced_pkgs", "would replace: Download Station"),
        ("non_exist_pkgs", "the catalog doesn't have: Download Station"),
    ],
)
async def test_a_plan_with_a_problem(key: str, why: str, shape: Any) -> None:
    nas = Center()
    nas.sell("X")
    nas.plan = {key: [shape]}
    error = await nas.error(install_package, package="X", include_others=True)
    assert why in error["message"] and "Package Center" in error["suggestion"]
    assert changed(nas) == []


@pytest.mark.parametrize("queue", [[], [{"pkg": "Unknown"}, {"pkg": "X"}]])
async def test_a_plan_that_doesnt_fit_the_catalog(queue: list[dict[str, str]]) -> None:
    nas = Center()
    nas.sell("X")
    nas.plan = {"queue": queue}
    error = await nas.error(install_package, package="X", include_others=True)
    assert "doesn't match the catalog" in error["message"] and changed(nas) == []
    assert error["retryable"] is True


async def test_a_package_with_setup_pages_is_left_to_package_center() -> None:
    """DSM installs MariaDB 10 without asking anything."""
    nas = Center()
    nas.sell("MariaDB10", dname="MariaDB 10", qinst=None)
    error = await nas.error(install_package, package="MariaDB10")
    assert error["code"] == "not_supported" and "MariaDB 10 can't be installed" in error["message"]
    # One of the packages it needs, too.
    nas.sell("App", deppkgs={"MariaDB10": ""})
    for agreed in (False, True):  # said before the user is asked to agree to it
        error = await nas.error(install_package, package="App", include_others=agreed)
        assert "App needs MariaDB 10, and MariaDB 10 can't be installed" in error["message"]
        assert "do that one in Package Center" in error["suggestion"] and changed(nas) == []
    # The publisher's own word that it works without them.
    nas.offer("MariaDB10")["silent_install"] = True
    text = await nas.run(install_package, package="MariaDB10")
    assert "Installed MariaDB 10" in text
    assert "The pages Package Center shows for it were skipped." in text


async def test_an_update_has_its_own_marks() -> None:
    nas = Center("7.2.2")
    offer = nas.offer("ScsiTarget")
    offer.update(qinst=True, silent_install=True, qupgrade=None, silent_upgrade=None)
    error = await nas.error(update_package, package="ScsiTarget")
    assert "SAN Manager can't be updated from here" in error["message"]
    offer["silent_upgrade"] = True
    assert "Updated" in await nas.run(update_package, package="ScsiTarget")


@pytest.mark.parametrize(("status", "run"), [("running", "true"), ("stop", "false")])
async def test_update(status: str, run: str) -> None:
    """A package that was stopped stays stopped."""
    nas = Center("7.2.2")
    nas.offer("ScsiTarget")["qupgrade"] = True
    nas.package("ScsiTarget")["additional"]["status"] = status
    text = await nas.run(update_package, package="SAN Manager")
    state = {"running": "running", "stop": "stopped"}[status]
    assert text == (
        f"Updated SAN Manager (ScsiTarget), version 1.0.12-0338, from 1.0.10-0314: {state}."
    )
    (sent,) = nas.sent("upgrade")
    assert sent["installrunpackage"] == run and json.loads(sent["operation"]) == "upgrade"


async def test_a_stopped_and_broken_package_stays_stopped() -> None:
    nas = Center()
    nas.sell("U")
    nas.add("U", status="stop", installed_info={"is_broken": True})
    await nas.run(update_package, package="U")
    assert nas.sent("upgrade")[0]["installrunpackage"] == "false"


async def test_an_update_stays_on_its_volume() -> None:
    nas = Center()
    nas.volumes = [{"mount_point": "/volume1"}, {"mount_point": "/volume2"}]
    nas.add("Old", installed_info={"path": "/volume2/@appstore/Old"})
    nas.sell("Old")
    await nas.run(update_package, package="Old")
    assert json.loads(nas.sent("upgrade")[0]["volume_path"]) == "/volume2"


async def test_nothing_to_update() -> None:
    nas = Center()
    text = await nas.run(update_package, package="DownloadStation")
    assert "Download Station is up to date" in text and "Nothing was changed." in text
    nas.add("homemade")
    error = await nas.error(update_package, package="homemade")
    assert "isn't in Synology's catalog" in error["message"]
    error = await nas.error(update_package, package="nosuch")
    assert error["code"] == "not_found" and changed(nas) == []


async def test_betas_are_left_to_package_center() -> None:
    nas = Center()
    beta = nas.sell("Beta")
    nas.catalog["data"]["packages"].remove(beta)
    nas.catalog["data"]["beta_packages"].append(beta)
    error = await nas.error(install_package, package="Beta")
    assert "only in the catalog as a beta" in error["message"]
    nas.add("Beta", beta=True)
    text = await nas.run(update_package, package="Beta")
    assert "A newer beta is in Package Center." in text and changed(nas) == []


async def test_several_volumes() -> None:
    nas = Center()
    nas.sell("X")
    nas.volumes = [
        {"mount_point": "/volume1", "size_free": "15289761792"},
        {"mount_point": "/volume2", "size_free": "?"},
    ]
    error = await nas.error(install_package, package="X")
    assert "several volumes" in error["message"] and error["valid"] == ["/volume1", "/volume2"]
    assert "/volume1 (14.2 GiB free), /volume2." in error["suggestion"]
    error = await nas.error(install_package, package="X", volume="volume3")
    assert "no volume 'volume3'" in error["message"]
    await nas.run(install_package, package="X", volume="volume2")
    assert json.loads(nas.sent("install")[0]["volume_path"]) == "/volume2"
    nas.sell("Y")
    nas.volumes = []
    assert "no volume to install" in (await nas.error(install_package, package="Y"))["message"]


async def test_a_long_download_is_handed_off_and_picked_up() -> None:
    nas = Center()
    nas.sell("Big")
    nas.steps = 60
    text = await nas.run(install_package, package="Big")
    assert text.startswith("Still going: Big (43% downloaded). The NAS carries on with Big")
    assert text.endswith("to follow it.")
    text = await nas.run(install_package, package="Big")
    assert text == "Installed Big (Big), version 2.0-1: running."
    assert changed(nas) == ["Big"]  # joined, not started again


async def test_a_handoff_says_what_hasnt_started() -> None:
    nas = Center()
    nas.sell("A")
    nas.sell("B")
    nas.sell("C", deppkgs={"A": "", "B": ""})
    nas.steps = 37
    lines = (await nas.run(install_package, package="C", include_others=True)).splitlines()
    assert lines[0].startswith("Installed A")
    assert lines[1] == "Not started yet: B."
    assert lines[2] == "Not started yet: C." and lines[3].endswith("and start the rest.")
    assert changed(nas) == ["A"]


async def test_dsm_stops_answering_meanwhile() -> None:
    nas = Center()
    nas.sell("X")
    real = nas._status
    calls = 0

    def status(query: dict[str, str]) -> Any:
        nonlocal calls
        calls += 1
        if calls == 3:
            raise httpx.ReadTimeout("x")
        return real(query)

    nas._status = status  # type: ignore[method-assign]
    text = await nas.run(install_package, package="X")
    assert text.startswith("Still going: X (progress not known: DSM didn't say). The NAS may")


async def test_one_the_list_shows_as_installing_isnt_started_again() -> None:
    nas = Center()
    nas.sell("X")
    nas.add("X", "2.0-1", status="installing")
    text = await nas.run(install_package, package="X")
    assert text.startswith("Still going: X (installing, says DSM).") and changed(nas) == []
    nas.package("X")["additional"]["status"] = "running"
    assert "already installed" in await nas.run(install_package, package="X")


async def test_an_update_dsm_is_still_at_when_the_call_ends() -> None:
    """The task has ended, and the list still shows it at work."""
    nas = Center()
    nas.sell("U2")
    nas.add("U2", "1.0-1")
    real = nas._status

    def status(query: dict[str, str]) -> Any:
        reply = real(query)
        nas.package("U2")["additional"]["status"] = "upgrading"
        return reply

    nas._status = status  # type: ignore[method-assign]
    text = await nas.run(update_package, package="U2")
    assert text.startswith("Still going: U2 (upgrading, says DSM).")
    assert "Installed" not in text and "Updated" not in text


@pytest.mark.parametrize("status", ["starting", "stopping", "uninstalling"])
async def test_a_busy_package_isnt_updated(status: str) -> None:
    nas = Center()
    nas.sell("U")
    nas.add("U", status=status)
    error = await nas.error(update_package, package="U")
    assert f"U is {status}" in error["message"] and error["retryable"] is True
    assert changed(nas) == []


async def test_what_was_done_before_a_failure_is_named() -> None:
    failures: list[tuple[Any, str]] = [
        (err(4501), "dsm_error"),
        (httpx.ReadTimeout("x"), "timeout"),
        (httpx.ConnectError("x"), "timeout"),
        (err(105), "permission_denied"),
    ]
    for failure, code in failures:
        nas = Center()
        nas.sell("A")
        nas.sell("B", deppkgs={"A": ""})
        real = nas._install

        def install(query: dict[str, str], real: Any = real, failure: Any = failure) -> Any:
            if json.loads(query["name"]) == "A":
                return real(query)
            if isinstance(failure, Exception):
                raise failure
            return failure

        nas._install = install  # type: ignore[method-assign]
        error = await nas.error(install_package, package="B", include_others=True)
        assert "Done before that: Installed A (A), version 2.0-1" in error["message"]
        assert error["code"] == code


async def test_waits_for_what_it_needs() -> None:
    """DSM leaves a package out of its queue once unpacked, before it's installed."""
    nas = Center()
    nas.sell("A")
    nas.sell("B", deppkgs={"A": ""})
    nas.tasks = {"A": 4}
    nas.seen.append({"method": "install", "installrunpackage": "true"})
    nas.plan = {"queue": [{"pkg": "B"}]}
    text = await nas.run(install_package, package="B")
    assert text.startswith("Installed B") and nas.has("A")
    # Still at it when the call ends: B isn't started.
    nas = Center()
    nas.sell("A")
    nas.sell("B", deppkgs={"A": ""})
    nas.add("A", "2.0-1", status="installing")
    nas.plan = {"queue": [{"pkg": "A"}, {"pkg": "B"}]}
    text = await nas.run(install_package, package="B", include_others=True)
    assert text.startswith("Still going: A (installing, says DSM)") and changed(nas) == []
    nas.plan = {"queue": [{"pkg": "B"}]}
    text = await nas.run(install_package, package="B", include_others=True)
    assert text.startswith("Not started yet: B (waiting for A, which is installing).")
    assert changed(nas) == []
    # One that is only starting, as after a boot, is waited for too.
    nas.package("A")["additional"]["status"] = "starting"
    text = await nas.run(install_package, package="B", include_others=True)
    assert "waiting for A, which is starting" in text and changed(nas) == []


async def test_errors() -> None:
    nas = Center()
    nas.sell("X")
    for method in ("get_queue", "check", "install", "status"):
        nas.replies = {method: err(105)}
        error = await nas.error(install_package, package="X")
        assert error["code"] == "permission_denied", method
        nas.replies = {method: err(4501)}
        assert "4501" in (await nas.error(install_package, package="X"))["message"]
    nas.replies = {}
    nas.catalog = err(117)
    error = await nas.error(install_package, package="X")
    assert error["code"] == "unavailable" and "internet connection" in error["suggestion"]
    assert (await nas.error(install_package, package=""))["param"] == "package"


async def test_an_ordinary_account() -> None:
    nas = Center(user=True)
    assert (await nas.error(install_package, package="X"))["code"] == "permission_denied"
    error = await nas.error(update_package, package="SynologyPhotos")
    assert error["code"] == "permission_denied"


async def test_an_odd_reply_from_the_volume_check() -> None:
    nas = Center()
    nas.sell("X")
    nas.replies = {"check": ok({"volume_list": None})}
    assert "no volume" in (await nas.error(install_package, package="X"))["message"]


async def test_the_saved_catalog_isnt_enough() -> None:
    """Cut off from Synology, "up to date" can't be known."""
    nas = Center("7.2.2")
    nas.cut_off()
    for tool, package in ((update_package, "DownloadStation"), (install_package, "Calendar")):
        error = await nas.error(tool, package=package)
        assert (error["code"], error["retryable"]) == ("unavailable", True)
        assert "Nothing was changed" in error["message"]
    assert changed(nas) == []


async def test_an_install_that_ends_meanwhile_isnt_started_again() -> None:
    """It ends between this call's read of the list and its start (vdsm 7.3.2, 2026-12-30)."""
    nas = Center()
    nas.sell("X")
    real = nas._status

    def status(query: dict[str, str]) -> Any:
        if not nas.has("X"):
            nas.add("X", "2.0-1")
        return real(query)

    nas._status = status  # type: ignore[method-assign]
    text = await nas.run(install_package, package="X")
    assert text == "Installed X (X), version 2.0-1: running." and changed(nas) == []


@pytest.mark.parametrize("ends", [False, True])
async def test_an_update_dsm_is_finishing_isnt_started_again(ends: bool) -> None:
    """Its task has ended, and the list still says `upgrading` for up to about a second."""
    nas = Center()
    nas.sell("U")
    nas.add("U", "1.0-1", status="upgrading")
    real = nas._status
    calls = 0

    def status(query: dict[str, str]) -> Any:
        nonlocal calls
        calls += 1
        if ends and calls == 2:
            nas.package("U")["version"] = "2.0-1"
            nas.package("U")["additional"]["status"] = "running"
        return real(query)

    nas._status = status  # type: ignore[method-assign]
    text = await nas.run(update_package, package="U")
    assert text.startswith(
        "Updated U (U), version 2.0-1, from 1.0-1" if ends else "Still going: U (upgrading"
    )
    assert changed(nas) == []


async def test_a_dependency_dsm_is_updating_isnt_started_again() -> None:
    nas = Center()
    nas.sell("A")
    nas.sell("B", deppkgs={"A": ""})
    nas.add("A", "1.0-1", status="upgrading")
    nas.plan = {"queue": [{"pkg": "A"}, {"pkg": "B"}]}
    text = await nas.run(install_package, package="B", include_others=True)
    assert text.startswith("Still going: A (upgrading, says DSM)") and changed(nas) == []


@pytest.mark.parametrize(
    "failure",
    [
        httpx.ReadTimeout("x"),
        httpx.ConnectError("x"),
        httpx.Response(502, text="<html>"),
        err(100),
    ],
)
async def test_started_but_the_list_cant_be_read(failure: Any) -> None:
    """DSM is at it: not a failure, and what was done before is still said."""
    nas = Center()
    nas.sell("A")
    nas.sell("B", deppkgs={"A": ""})
    unread_after(nas, "install", failure, "B")
    text = await nas.run(install_package, package="B", include_others=True)
    assert text.startswith("Installed A (A), version 2.0-1")
    assert "Still going: B (progress not known: DSM didn't say)" in text
    nas = Center()
    nas.sell("U")
    nas.add("U", "1.0-1")
    unread_after(nas, "upgrade", failure)
    text = await nas.run(update_package, package="U")
    assert text.startswith("Still going: U (progress not known")


async def test_no_answer_before_anything_was_sent() -> None:
    nas = Center()
    nas.sell("X")
    nas.replies = {"status": httpx.ReadTimeout("x")}
    with pytest.raises(httpx.ReadTimeout):
        await nas.run(install_package, package="X")
    # After a first package, what was done is named, and that the second wasn't started.
    nas = Center()
    nas.sell("A")
    nas.sell("B", deppkgs={"A": ""})
    real = nas._status

    def status(query: dict[str, str]) -> Any:
        if query["task_id"].endswith('_B"'):
            raise httpx.ReadTimeout("x")
        return real(query)

    nas._status = status  # type: ignore[method-assign]
    error = await nas.error(install_package, package="B", include_others=True)
    assert "and B wasn't started. Done before that: Installed A" in error["message"]
    assert error["retryable"] is True and changed(nas) == ["A"]


async def test_skipped_pages_are_told_of_what_this_call_started() -> None:
    nas = Center()
    nas.sell("P", qinst=None, silent_install=True)
    nas.steps = 60
    text = await nas.run(install_package, package="P")
    assert text.startswith("Still going: P (43% downloaded)")
    assert "The pages Package Center shows for it were skipped." in text
    # Joined: whoever started it may have seen them.
    assert "pages" not in await nas.run(install_package, package="P")
    # One the list shows as arriving isn't refused for its pages: it's under way already.
    nas = Center()
    nas.sell("Q", qinst=None)
    nas.add("Q", "2.0-1", status="installing")
    assert (await nas.run(install_package, package="Q")).startswith("Still going: Q")


async def test_what_stops_is_named_however_it_ends() -> None:
    says = "DSM said these would stop while it's done: Synology Photos."
    nas = Center()
    nas.plan = {"paused_pkgs": ["SynologyPhotos"]}
    nas.sell("F")
    nas.fails = {"F"}
    error = await nas.error(install_package, package="F", include_others=True)
    assert "doesn't say why" in error["message"] and says in error["message"]
    nas.sell("Slow")
    nas.steps = 60
    assert says in await nas.run(install_package, package="Slow", include_others=True)
    # Refused by DSM: nothing was stopped.
    nas.sell("R")
    nas.replies = {"install": err(4501)}
    error = await nas.error(install_package, package="R", include_others=True)
    assert "would stop" not in error["message"]


async def test_updating_one_that_isnt_installed() -> None:
    error = await Center().error(update_package, package="nosuch")
    assert "no installed package this account sees" in error["message"]
    assert "install_package installs one" in error["suggestion"]


@pytest.mark.parametrize("version", ["1.9-1", "2.0-1"])
async def test_one_that_was_arriving_is_reported_as_installed(version: str) -> None:
    """At the version the catalog has by now, or at the one before."""
    nas = Center()
    nas.sell("X")
    nas.add("X", version, status="installing")
    real = nas._status
    calls = 0

    def status(query: dict[str, str]) -> Any:
        nonlocal calls
        calls += 1
        if calls == 2:
            nas.package("X")["version"] = "2.0-1"
            nas.package("X")["additional"]["status"] = "running"
        return real(query)

    nas._status = status  # type: ignore[method-assign]
    text = await nas.run(install_package, package="X")
    assert text == "Installed X (X), version 2.0-1: running." and changed(nas) == []


@pytest.mark.parametrize("joined", [False, True])
async def test_the_list_is_behind_the_task(joined: bool) -> None:
    """DSM 7.2.2 and later list a package up to 0.4 s after its task ends."""
    nas = Center()
    nas.sell("X")
    arrive = nas._arrive
    ended = False

    def ends(package: str) -> None:
        nonlocal ended
        ended = True

    def handler(request: httpx.Request, real: Any = nas._handler) -> httpx.Response:
        nonlocal ended
        reply: httpx.Response = real(request)
        if ended and request.url.params["api"] == PACKAGE:  # one read, then it's listed
            ended = False
            arrive("X")
        return reply

    nas._arrive = ends  # type: ignore[method-assign]
    if joined:
        nas.tasks = {"X": 0}
        nas.seen.append({"method": "install", "installrunpackage": "true"})
    nas._handler = handler  # type: ignore[method-assign]
    text = await nas.run(install_package, package="X")
    assert text == "Installed X (X), version 2.0-1: running."
    assert len([q for q in nas.sent("install") if "name" in q]) == (0 if joined else 1)


async def test_a_call_that_ends_before_its_listed() -> None:
    """Too little time left to tell a late listing from a failure: neither is claimed."""
    nas = Center()
    nas.sell("X")
    nas.fails = {"X"}
    nas.steps = 38
    text = await nas.run(install_package, package="X")
    assert text.startswith("Still going: X (its task has ended, and DSM doesn't list"), text
    assert "The NAS may carry on with X" in text


async def test_what_it_needs_is_listed_a_moment_late() -> None:
    """A dependency whose task just ended isn't in the list yet: B alone would come to nothing."""
    nas = Center()
    nas.sell("A")
    nas.sell("B", deppkgs={"A": ""})
    nas.plan = {"queue": [{"pkg": "B"}]}
    nas.tasks = {"A": 1}
    nas.seen.append({"method": "install", "installrunpackage": "true"})
    arrive, ended = nas._arrive, False

    def arrives(package: str) -> None:
        nonlocal ended
        if package == "A":
            ended = True
        else:
            arrive(package)

    def handler(request: httpx.Request, real: Any = nas._handler) -> httpx.Response:
        nonlocal ended
        if ended and request.url.params["method"] == "status":  # asked again, a second later
            ended = False
            arrive("A")
        if request.url.params["method"] == "install":
            assert nas.has("A")
        reply: httpx.Response = real(request)
        return reply

    nas._arrive = arrives  # type: ignore[method-assign]
    nas._handler = handler  # type: ignore[method-assign]
    assert (await nas.run(install_package, package="B")).startswith("Installed B")


async def test_a_start_that_never_reached_dsm() -> None:
    nas = Center()
    nas.sell("X")
    nas.plan = {"paused_pkgs": ["SynologyPhotos"]}
    nas.replies = {"install": httpx.ConnectError("x")}
    with pytest.raises(httpx.ConnectError):  # nothing was sent, so nothing stops
        await nas.run(install_package, package="X", include_others=True)
    nas = Center()
    nas.sell("A")
    nas.sell("B", deppkgs={"A": ""})
    real = nas._install

    def install(query: dict[str, str]) -> Any:
        if json.loads(query["name"]) == "B":
            raise httpx.ConnectError("x")
        return real(query)

    nas._install = install  # type: ignore[method-assign]
    error = await nas.error(install_package, package="B", include_others=True)
    assert "and B wasn't started. Done before that: Installed A" in error["message"]
    assert error["retryable"] is True


@pytest.mark.parametrize("first", [True, False])
async def test_a_proxys_error_on_a_start_may_have_applied(first: bool) -> None:
    nas = Center()
    nas.sell("A")
    nas.sell("B", deppkgs={} if first else {"A": ""})
    nas.plan = {"paused_pkgs": ["SynologyPhotos"]}
    real = nas._handler

    def handler(request: httpx.Request) -> httpx.Response:
        query = request.url.params
        if query["method"] == "install" and query["name"] == '"B"':
            return httpx.Response(502, text="<html>")
        return real(request)

    nas._handler = handler  # type: ignore[method-assign]
    error = await nas.error(install_package, package="B", include_others=True)
    assert "HTTP 502. " in error["message"] and ".." not in error["message"]
    assert "would stop while it's done: Synology Photos" in error["message"]
    assert "DSM may still have applied the request" in error["suggestion"]
    assert error["retryable"] is False
