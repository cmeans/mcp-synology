"""A NAS cut off from Synology: DSM answers from its saved copy of the catalog, without saying so
(vdsm 7.1, 7.2.2, 7.3.2 and 7.4.1, 2026-12-30; QA round 1 on #1046)."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
import respx

from mcp_synology.core.client import DsmClient
from mcp_synology.core.client.catalog import ApiCatalog
from mcp_synology.core.keyring_threads import KeyringTimeout
from mcp_synology.modules.packages.details import get_package
from mcp_synology.modules.packages.installed import list_packages
from mcp_synology.modules.packages.search import search_packages
from tests.conftest import BASE_URL
from tests.modules.packages.dsm import SERVER, Nas, err

SAYS = "comes from the NAS's saved copy: newer versions and packages may be missing"


def reloads(nas: Nas) -> list[str]:
    return [q["blforcereload"] for q in nas.seen if q["api"] == SERVER]


# 117 when the network refuses the connection; no answer in time when a firewall drops it.
@pytest.mark.parametrize("failure", [err(117), httpx.ReadTimeout("x")])
@pytest.mark.parametrize(
    ("tool", "arguments", "still"),
    [
        (list_packages, {}, "1 with an update"),
        (list_packages, {"show": "updates"}, "SAN Manager"),
        (get_package, {"package": "ScsiTarget"}, "version 1.0.12-0338 is available"),
        (get_package, {"package": "SynologyPhotos"}, "Update"),
        (search_packages, {"query": "photos"}, "SynologyPhotos"),
        (search_packages, {"query": "nosuchthing"}, "No package in Synology's catalog matches"),
    ],
)
async def test_the_saved_copy_is_used_and_named(
    failure: Any, tool: Any, arguments: dict[str, Any], still: str
) -> None:
    nas = Nas("7.2.2")
    assert SAYS not in await nas.run(tool, **arguments)
    assert reloads(nas) == ["true"]
    nas.cut_off(failure)
    text = await nas.run(tool, **arguments)
    assert still in text and text.count(SAYS) == 1
    assert reloads(nas) == ["true", "true", "false"]


async def test_no_updates_in_the_saved_copy_says_so_too() -> None:
    nas = Nas("7.4.1")
    nas.cut_off()
    text = await nas.run(list_packages, show="updates")
    assert "no newer version" in text and SAYS in text


async def test_a_package_only_in_the_catalog_and_an_unknown_one() -> None:
    nas = Nas("7.4.1")
    offered = next(
        p["id"]
        for p in nas.catalog["data"]["packages"]
        if p["id"] not in {i["id"] for i in nas.installed["data"]["packages"]}
    )
    nas.cut_off()
    assert SAYS in await nas.run(get_package, package=offered)
    error = await nas.error(get_package, package="nosuchthing")
    assert SAYS in error["suggestion"]


async def test_no_saved_copy() -> None:
    nas = Nas()
    for failure in (err(117), httpx.ReadTimeout("x")):
        nas.catalog = failure
        error = await nas.error(search_packages)
        assert (error["code"], error["retryable"]) == ("unavailable", True)
        assert "internet connection and DNS" in error["suggestion"]
        text = await nas.run(list_packages)
        assert "Updates weren't checked: the NAS couldn't get the catalog from Synology" in text


@pytest.mark.parametrize("failure", [err(105), err(100), 502, httpx.ConnectError("x")])
async def test_another_failure_doesnt_reach_for_the_saved_copy(failure: Any) -> None:
    nas = Nas()
    nas.cut_off(failure)
    assert "Updates weren't checked" in await nas.run(list_packages)
    assert reloads(nas) == ["true"]


async def test_every_answer_of_the_search_says_so() -> None:
    nas = Nas()
    nas.cut_off()
    text = await nas.run(search_packages, offset=500)
    assert "is past the last one." in text and SAYS in text
    assert SAYS in (await nas.error(search_packages, category="nosuch"))["suggestion"]


@pytest.mark.parametrize("failure", [KeyringTimeout("keyring"), httpx.ReadTimeout("login")])
@pytest.mark.parametrize("expires", ["true", "false"])
async def test_a_login_without_an_answer_isnt_synologys_fault(
    failure: Exception, expires: str
) -> None:
    """The session expires on the reload, or on the call for the saved copy."""
    nas = Nas()
    logins = 0

    async def login() -> None:
        nonlocal logins
        logins += 1
        raise failure

    def answer(request: httpx.Request) -> httpx.Response:
        code = 119 if request.url.params["blforcereload"] == expires else 117
        return httpx.Response(200, json=err(code))

    with respx.mock:
        respx.get(f"{BASE_URL}/webapi/entry.cgi").mock(side_effect=answer)
        client = DsmClient(base_url=BASE_URL)
        client.apis = ApiCatalog(nas.apis)
        client.sid = "old"
        client.set_re_auth_callback(login)
        async with client:
            with pytest.raises(type(failure), match=str(failure)):
                await search_packages(client)
    assert logins == 1
