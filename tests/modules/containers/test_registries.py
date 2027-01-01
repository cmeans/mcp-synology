"""The registry tools. What DSM answers is as on the four vdsm versions (probes c28 and c29,
2026-12-31, and the chosen registry's, 2027-01-01)."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from mcp_synology.core import deadline
from mcp_synology.modules.containers.images import list_image_tags, search_image_registry
from mcp_synology.modules.containers.registries import (
    add_image_registry,
    choose_image_registry,
    delete_image_registry,
    list_image_registries,
)
from tests.modules.containers.dsm import Nas, err, ok
from tests.virtual_clock import VirtualClock

HUB = {
    "name": "Docker Hub",
    "url": "https://registry.hub.docker.com",
    "syno": True,
    "enable_trust_SSC": True,
}


@pytest.fixture(autouse=True)
async def _clock(monkeypatch: pytest.MonkeyPatch) -> None:
    VirtualClock(monkeypatch).patch_module(deadline)


class Registries(Nas):
    """A NAS whose registries change as DSM's do."""

    def __init__(self) -> None:
        super().__init__()
        self.known: list[dict[str, Any]] = [
            dict(HUB),
            {"name": "Quay", "url": "https://quay.io", "syno": False, "username": ""},
            {"name": "mine", "url": "https://r.example.com", "syno": False, "username": "bob"},
        ]
        self.using = "Docker Hub"
        self.sent: dict[str, Any] = {}
        self.ignore = False  # says success and does nothing
        self.instead |= {
            "Registry get": lambda _: ok({"registries": self.known, "using": self.using}),
            "Registry create": self.create,
            "Registry using": self.use,
            "Registry delete": self.delete,
            "Registry search": ok({"data": [{"name": "alpine"}], "total": 1}),
        }

    @property
    def methods(self) -> list[str]:
        return [q["method"] for q in self.seen]

    def create(self, query: dict[str, str]) -> Any:
        self.sent = {k: json.loads(v) for k, v in query.items()}
        if not self.ignore:
            self.known.append(
                {k: self.sent[k] for k in ("name", "url", "enable_trust_SSC")} | {"syno": False}
            )
        return {"success": True}

    def use(self, query: dict[str, str]) -> Any:
        if not self.ignore:
            self.using = json.loads(query["name"])
        return {"success": True}

    def delete(self, query: dict[str, str]) -> Any:
        if not self.ignore:
            self.known = [r for r in self.known if r["name"] != json.loads(query["name"])]
        return {"success": True}


async def test_listing() -> None:
    nas = Registries()
    text = await nas.run(list_image_registries)
    assert text.startswith("3 registries.")
    rows = {line.split("  ")[1].strip(): line for line in text.splitlines()[4:]}
    assert "yes" in rows["Docker Hub"] and "yes" not in rows["Quay"]
    assert "bob" in rows["mine"]
    nas.known = nas.known[:1]
    assert (await nas.run(list_image_registries)).startswith("1 registry.")
    nas.known = []
    assert "no registries" in await nas.run(list_image_registries)


async def test_adding() -> None:
    nas = Registries()
    text = await nas.run(add_image_registry, " Red Hat ", "https://registry.access.redhat.com/")
    assert "Added registry Red Hat (https://registry.access.redhat.com)." in text
    assert "Images still come from Docker Hub" in text and "encrypted" not in text
    assert nas.sent == {
        "name": "Red Hat",
        "url": "https://registry.access.redhat.com",
        "username": "",
        "password": "",
        "enable_trust_SSC": False,
        "enable_registry_mirror": False,
        "mirror_urls": [],
    }
    text = await nas.run(add_image_registry, "own", "https://10.0.0.5", trust_self_signed=True)
    assert "nobody vouches for" in text and nas.sent["enable_trust_SSC"] is True
    text = await nas.run(add_image_registry, "lan", "http://10.0.0.5:5000", trust_self_signed=True)
    assert "isn't encrypted" in text and "vouches" not in text
    text = await nas.run(add_image_registry, "caps", "HTTP://Reg.example.com/docker/hub/")
    assert "(http://Reg.example.com/docker/hub)" in text and "isn't encrypted" in text
    assert "isn't encrypted" in await nas.run(choose_image_registry, "lan")


@pytest.mark.parametrize(
    "url",
    [
        "quay.io",
        "ftp://quay.io",
        "https://",
        "https://quay.io:x",
        "https://a b",
        "https://[",
        "https://quay.io?x=1",
        "https://quay.io#x",
        "https://quay.io?",
        "https://quay..io",
        "https://quay.io:0",
        "https://quay.io:70000",
    ],
)
async def test_an_address_that_isnt_one(url: str) -> None:
    nas = Registries()
    error = await nas.error(add_image_registry, "new", url)
    assert error["code"] == "invalid_parameter" and error["param"] == "url"
    assert "create" not in nas.methods


@pytest.mark.parametrize(
    "url",
    [
        "https://bob:s3cr3t@quay.io",
        "https://bob:s3cr3t/@quay.io",
        "https://bob:s3cr3t%40quay.io",
        "https://bob%3As3cr3t%40quay.io",
        "https://bob:s3cr3t\uff20quay.io",
        "bob:s3cr3t:quay.io",
        "https:bob:s3cr3t",
        "https://quay.io?s3cr3t",
        "https://quay.io#s3cr3t",
        "https://quay.io\\s3cr3t",
    ],
)
async def test_an_address_with_a_login_isnt_repeated(
    url: str, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("DEBUG")
    nas = Registries()
    error = await nas.error(add_image_registry, "new", url)
    assert "s3cr3t" not in json.dumps(error) + caplog.text
    assert "Container Manager" in error["suggestion"] and not error["retryable"]
    assert nas.methods == []


@pytest.mark.parametrize(
    "login",
    ["bob:s3cr3t", "bob:s3cr3t@quay.io", "https://bob:s3cr3t%40quay.io", "bob\uff20s3cr3t"],
)
async def test_a_name_with_a_login_isnt_repeated(
    login: str, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("DEBUG")
    nas = Registries()
    for tool, arguments, code in (
        (add_image_registry, (login, "https://quay.io"), "invalid_parameter"),
        (choose_image_registry, (login,), "not_found"),
        (delete_image_registry, (login,), "not_found"),
    ):
        error = await nas.error(tool, *arguments)
        assert error["code"] == code
        assert "s3cr3t" not in json.dumps(error) + caplog.text
    nas.known.append({"name": "Me@Home", "url": "https://a.example.com", "syno": False})
    assert "Deleted registry Me@Home" in await nas.run(delete_image_registry, "me@home")


@pytest.mark.parametrize(
    "url",
    [
        "http://[fd00::1]:5000",
        "https://localhost:5000",
        "https://r.local:443/docker/my_hub",
        "https://10.0.0.5",
    ],
)
async def test_addresses_a_registry_can_have(url: str) -> None:
    for name in ("quay.io", "GitHub (ghcr)", "B\u00fcro 2"):
        assert f"Added registry {name} ({url})" in await Registries().run(
            add_image_registry, name, url
        )


@pytest.mark.parametrize("registry", ["Docker Hub", "Aliyun Hub", "Quay"])
async def test_every_registry_gets_the_same_advice(registry: str) -> None:
    nas = Registries()
    nas.known.append({"name": "Aliyun Hub", "url": "https://dev.aliyun.com", "syno": True})
    nas.using = "mine"
    nas.instead["Registry search"] = err(1052)
    text = await nas.run(choose_image_registry, registry)
    assert text.endswith(
        "But a search there failed. Check its address and the NAS's internet connection. "
        "choose_image_registry goes back to mine."
    )
    assert "vouches" not in text


@pytest.mark.parametrize(
    ("name", "param"), [("quay", "name"), ("DOCKER HUB", "name"), (" ", "name")]
)
async def test_a_name_that_cant_be_used(name: str, param: str) -> None:
    nas = Registries()
    error = await nas.error(add_image_registry, name, "https://x.example.com")
    assert error["code"] == "invalid_parameter" and error["param"] == param
    assert "create" not in nas.methods


async def test_choosing() -> None:
    nas = Registries()
    text = await nas.run(choose_image_registry, "quay")
    assert text.startswith("Images now come from Quay (https://quay.io)")
    assert text.endswith("Before, it was Docker Hub.")
    assert "already" in await nas.run(choose_image_registry, "Quay")
    assert nas.methods.count("using") == 1


@pytest.mark.parametrize(
    ("answer", "said"),
    [
        (err(1053), "whether it needs a login"),
        (err(1053), "choose_image_registry goes back to Docker Hub."),
        (err(117), "isn't known"),
        (err(105), "isn't known"),
        (502, "answered HTTP 502)."),
        (httpx.ConnectError("no route."), "no route)."),
        (httpx.ReadTimeout("x"), "isn't known"),
        (ok({"data": [], "total": 0}), "exact name"),
    ],
)
async def test_choosing_one_that_may_not_work(answer: Any, said: str) -> None:
    nas = Registries()
    nas.instead["Registry search"] = answer
    text = await nas.run(choose_image_registry, "Quay")
    assert text.startswith("Images now come from Quay") and said in text


async def test_deleting() -> None:
    nas = Registries()
    text = await nas.run(delete_image_registry, "mine")
    assert "Deleted registry mine (https://r.example.com), with the login" in text
    assert "login" not in await nas.run(delete_image_registry, "Quay")
    assert [r["name"] for r in nas.known] == ["Docker Hub"]


async def test_what_cant_be_deleted() -> None:
    nas = Registries()
    nas.using = "Quay"
    error = await nas.error(delete_image_registry, "Quay")
    assert "choose_image_registry" in error["suggestion"]
    assert (await nas.error(delete_image_registry, "Docker Hub"))["code"] == "invalid_parameter"
    error = await nas.error(delete_image_registry, "nosuch")
    assert error["code"] == "not_found" and "Quay" in error["valid"]
    assert error["suggestion"] == "Use one of the valid registries."
    nas.known = []
    error = await nas.error(delete_image_registry, "nosuch")
    assert error["suggestion"] == "Container Manager has no registries."
    assert "delete" not in nas.methods


@pytest.mark.parametrize(
    ("tool", "arguments", "method"),
    [
        (add_image_registry, ("new", "https://x.example.com"), "create"),
        (choose_image_registry, ("Quay",), "using"),
        (delete_image_registry, ("Quay",), "delete"),
    ],
)
async def test_what_dsm_didnt_do(tool: Any, arguments: tuple[str, ...], method: str) -> None:
    nas = Registries()
    nas.ignore = True
    assert "DSM accepted it, but" in (await nas.error(tool, *arguments))["message"]
    nas.instead[f"Registry {method}"] = err(1051)
    assert "DSM refused it" in (await nas.error(tool, *arguments))["message"]
    nas.instead[f"Registry {method}"] = err(105)
    assert (await nas.error(tool, *arguments))["code"] == "permission_denied"
    nas.instead[f"Registry {method}"] = err(101)
    assert "DSM error 101" in (await nas.error(tool, *arguments))["message"]
    nas.instead[f"Registry {method}"] = httpx.ReadTimeout("x")
    error = await nas.error(tool, *arguments)
    assert error["code"] == "timeout" and "list_image_registries" in error["suggestion"]


async def test_dsm_kept_another_address() -> None:
    nas = Registries()
    nas.instead["Registry create"] = lambda _: (
        nas.known.append({"name": "new", "url": "https://other.example.com", "syno": False})
        or {"success": True}
    )
    error = await nas.error(add_image_registry, "new", "https://x.example.com")
    assert "doesn't list new with that address" in error["message"]


async def test_a_chosen_registry_dsm_cant_use() -> None:
    nas = Registries()
    nas.instead |= {"Registry search": err(1053), "Registry tags": err(1053)}
    for tool in (search_image_registry, list_image_tags):
        error = await nas.error(tool, "a/b")
        assert error["code"] == "unavailable" and not error["retryable"]
        assert "whether it needs a login" in error["suggestion"]
