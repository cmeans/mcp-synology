"""list_packages against the vdsm captures."""

from __future__ import annotations

import json

import httpx
import pytest

from mcp_synology.modules.packages.installed import list_packages
from tests.modules.packages.dsm import PACKAGE, SERVER, VERSIONS, Nas, err


def row(text: str, package: str) -> list[str]:
    """The cells of ``package``'s row, by its ID."""
    rows = [[c.strip() for c in line.split("  ") if c.strip()] for line in text.splitlines()]
    return next(r for r in rows if len(r) > 1 and r[1] == package)


@pytest.mark.parametrize("version", VERSIONS)
async def test_every_version(version: str) -> None:
    nas = Nas(version)
    text = await nas.run(list_packages)
    count = len(nas.installed["data"]["packages"])
    assert text.startswith(f"{count} installed, {count - 2} running, ")
    # Captured right after the boot, while Photos was still starting.
    assert row(text, "SynologyPhotos")[3] == "starting"
    assert "incomplete" not in text
    assert "status" in json.loads(nas.seen[0]["additional"])
    assert {k: nas.seen[1][k] for k in ("api", "blforcereload", "blloadothers")} == {
        "api": SERVER,
        "blforcereload": "false",
        "blloadothers": "false",
    }


async def test_an_update_is_shown() -> None:
    text = await Nas("7.2.2").run(list_packages)
    assert "1 with an update" in text
    assert row(text, "ScsiTarget") == [
        "SAN Manager", "ScsiTarget", "1.0.10-0314", "running", "1.0.12-0338",
    ]  # fmt: skip


async def test_only_updates() -> None:
    text = await Nas("7.2.2").run(list_packages, show="updates")
    assert "ScsiTarget" in text and "SynologyPhotos" not in text
    text = await Nas("7.4.1").run(list_packages, show="updates")
    assert "has no newer version" in text and "Not in Synology's catalog" in text


async def test_only_those_not_running() -> None:
    nas = Nas()
    nas.package("DownloadStation")["additional"]["status"] = "stop"
    nas.package("Python2")["additional"]["installed_info"]["is_broken"] = True
    text = await nas.run(list_packages, show="not_running")
    assert row(text, "DownloadStation")[3] == "stopped"
    assert row(text, "Python2")[3] == "running, broken"
    assert "ScsiTarget" not in text


async def test_none_stopped() -> None:
    nas = Nas()
    for package in nas.installed["data"]["packages"]:
        package["additional"]["status"] = "running"
    assert "Every one of them is running." in await nas.run(list_packages, show="not_running")


async def test_a_package_from_elsewhere_isnt_called_up_to_date() -> None:
    nas = Nas()
    nas.package("DownloadStation")["id"] = "homemade"
    assert row(await nas.run(list_packages), "homemade")[4] == "not in the catalog"


@pytest.mark.parametrize(
    ("installed", "offered", "newer"),
    [
        ("1.0.9-0001", "1.0.10-0001", True),
        ("1.0.10-0001", "1.0.9-0002", False),
        ("1.0.9-0999", "1.0.9-1000", True),
        ("1.0.9-1000", "1.0.9-1000", False),
        ("1.0", "1.0-0001", True),
        ("1.0.b-1", "1.0.1-1", True),
    ],
)
async def test_versions_compare_by_number(installed: str, offered: str, newer: bool) -> None:
    nas = Nas("7.4.1")
    nas.package("DownloadStation")["version"] = installed
    nas.offer("DownloadStation")["version"] = offered
    update = row(await nas.run(list_packages), "DownloadStation")[4]
    assert update == (offered if newer else "—")


@pytest.mark.parametrize("beta", [False, True])
async def test_a_beta_updates_only_a_beta(beta: bool) -> None:
    """The catalog has Calendar as a stable package and as a newer beta, under one ID."""
    nas = Nas("7.4.1")
    calendar = nas.package("DownloadStation")
    calendar.update(id="Calendar", version=nas.offer("Calendar")["version"])
    calendar["additional"]["beta"] = beta
    offered = nas.offer("Calendar", beta=True)["version"]
    assert row(await nas.run(list_packages), "Calendar")[4] == (offered if beta else "—")


@pytest.mark.parametrize("version", ["7.1", "7.4.1"])
async def test_an_ordinary_user_is_told_the_list_may_be_incomplete(version: str) -> None:
    text = await Nas(version, user=True).run(list_packages)
    assert text.startswith("6 installed that this account can see")
    assert "This list may be incomplete" in text
    assert "Updates weren't checked: Synology's catalog needs a DSM administrator" in text
    assert "Update " not in text.splitlines()[2]


@pytest.mark.parametrize(
    ("failure", "says"),
    [
        (err(117), "the NAS couldn't get the catalog from Synology"),
        (err(100), "the catalog couldn't be read (DSM error 100)"),
        (502, "the catalog couldn't be read (HTTP 502)"),
        (httpx.ConnectError("secret text"), "the catalog got no answer (ConnectError)"),
    ],
)
async def test_the_list_survives_a_catalog_failure(failure: object, says: str) -> None:
    nas = Nas()
    nas.catalog = failure
    text = await nas.run(list_packages)
    assert "SynologyPhotos" in text and says in text
    assert "secret text" not in text
    # Whether the account is an administrator isn't known, so the list may be partial.
    assert text.startswith("17 installed that this account can see, 15 running.")
    assert "This list may be incomplete" in text


async def test_only_updates_names_what_wasnt_checked() -> None:
    nas = Nas("7.4.1")
    packages = nas.installed["data"]["packages"]
    packages[:] = [p for p in packages if p["id"] in ("Python2", "DownloadStation")]
    assert "not checked" not in await nas.run(list_packages, show="updates")
    nas.package("Python2").update(id="homemade", name="My package")
    text = await nas.run(list_packages, show="updates")
    assert text.endswith("Not in Synology's catalog, so not checked: My package.")


async def test_sorted_by_name() -> None:
    nas = Nas("7.4.1")
    nas.package("ContainerManager")["name"] = "zebra"
    assert "zebra" in (await nas.run(list_packages)).splitlines()[-1]


async def test_no_catalog_api() -> None:
    nas = Nas()
    del nas.apis[SERVER]
    assert "Updates weren't checked: this NAS doesn't offer" in await nas.run(list_packages)
    error = await nas.error(list_packages, show="updates")
    assert error["code"] == "api_not_found"


async def test_updates_need_the_catalog() -> None:
    error = await Nas("7.1", user=True).error(list_packages, show="updates")
    assert error["code"] == "permission_denied"
    nas = Nas()
    nas.catalog = err(117)
    error = await nas.error(list_packages, show="updates")
    assert (error["code"], error["retryable"]) == ("unavailable", True)
    assert "internet connection and DNS" in error["suggestion"]


async def test_the_installed_list_is_required() -> None:
    nas = Nas()
    nas.installed = err(105)
    assert (await nas.error(list_packages))["code"] == "permission_denied"
    del nas.apis[PACKAGE]
    assert (await nas.error(list_packages))["code"] == "api_not_found"
