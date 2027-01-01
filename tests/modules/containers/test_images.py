"""The images on the NAS, and the registry, against the vdsm captures."""

from __future__ import annotations

import json

import httpx
import pytest

from mcp_synology.modules.containers.images import (
    get_container_image,
    list_container_images,
    list_image_tags,
    search_image_registry,
)
from tests.modules.containers.dsm import VERSIONS, Nas, err, ok
from tests.modules.containers.test_containers import field, row


@pytest.mark.parametrize("version", VERSIONS)
async def test_the_images(version: str) -> None:
    nas = Nas(version)
    text = await nas.run(list_container_images)
    assert text.startswith("4 images.")
    tool = row(text, "example/tool")
    assert tool[1] == "2.0" and tool[3] == "4.2 MiB" and tool[5] == "tool"
    assert row(text, "busybox")[1] == "1.36.0, latest"
    used = next(x for x in text.splitlines() if "1.37.0" in x)
    assert "idle, job, loop" in used
    assert ("Update" in text) == (version != "7.1")


async def test_an_update_and_a_shared_id() -> None:
    nas = Nas()
    images = nas.reply("Image list")["images"]
    images[0]["upgradable"] = True
    images.append({**images[0], "repository": "again", "upgradable": False})
    text = await nas.run(list_container_images)
    assert row(text, "alpine")[-1] == "yes" and row(text, "again")[-1] == "—"
    assert text.startswith("4 images.")
    images.clear()
    assert "no container images" in await nas.run(list_container_images)


@pytest.mark.parametrize("version", VERSIONS)
async def test_one_image(version: str) -> None:
    nas = Nas(version)
    assert "hunter1" in json.dumps(nas.calls)
    text = await nas.run(get_container_image, "example/tool:2.0")
    assert field(text, "Program") == "sh"
    assert field(text, "Ports it uses") == "53/udp, 80/tcp"
    assert field(text, "Volumes it uses") == "/cache"
    assert field(text, "Used by") == "tool"
    assert "API_KEY" in text and "hunter" not in text and "9999" not in text


async def test_how_an_image_is_named() -> None:
    nas = Nas()
    full = next(
        i["id"] for i in nas.reply("Image list")["images"] if i["repository"] == "example/tool"
    )
    for name in ("example/tool", full, full.removeprefix("sha256:")[:12]):
        assert (await nas.run(get_container_image, name)).startswith("example/tool\n")
    # Of a repository's several tags, `latest`.
    assert field(await nas.run(get_container_image, "busybox"), "Tags") == "1.36.0, latest"
    error = await nas.error(get_container_image, "busybox:9")
    assert error["code"] == "not_found" and "busybox:1.37.0" in error["valid"]
    for image in nas.reply("Image list")["images"]:
        image["tags"] = [t for t in image["tags"] if t != "latest"]
    error = await nas.error(get_container_image, "busybox")
    assert error["valid"] == ["busybox:1.36.0", "busybox:1.37.0"]


async def test_dsm_71_cant_show_an_image_without_a_tag() -> None:
    nas = Nas("7.1")
    image = nas.reply("Image list")["images"][0]
    image |= {"repository": "<none>", "tags": ["<none>"]}
    error = await nas.error(get_container_image, image["id"])
    assert error["code"] == "not_supported" and "no tag" in error["message"]


async def test_searching_the_registry() -> None:
    text = await Nas().run(search_image_registry, "nginx", limit=50)
    assert text.startswith("The first 6 of 298,267 images")
    assert row(text, "nginx")[1] == "yes" and row(text, "linuxserver/nginx")[1] == "—"
    nas = Nas()
    nas.instead["Registry search"] = ok(nas.reply("Registry search"))
    assert "linuxserver/nginx" not in await nas.run(search_image_registry, "nginx", limit=1)
    nas.instead["Registry search"] = ok(nas.reply("Registry search"))
    assert "None of these" not in await nas.run(search_image_registry, "library/NGINX", limit=50)
    assert "None of these" not in await nas.run(search_image_registry, "web server", limit=50)
    found = nas.reply("Registry search")
    found["data"] = [i for i in found["data"] if i["name"] != "nginx"]
    nas.instead["Registry search"] = ok(found)
    text = await nas.run(search_image_registry, "nginx", limit=50)
    assert "None of these is named exactly 'nginx', but it may still be in the registry" in text
    assert text.endswith("the search can miss an image that's there.")
    nas.instead["Registry search"] = ok(nas.reply("Registry search"))
    text = await nas.run(search_image_registry, "bitnami/nginx", limit=1)
    assert text.endswith("that's there. A higher limit shows more of them.")
    nas.instead["Registry search"] = ok({"data": found["data"][:3], "total": 3})
    text = await nas.run(search_image_registry, "nginx")  # all there are
    assert text.endswith("the search can miss an image that's there.")
    nas.instead["Registry search"] = ok({"data": [], "total": 0})
    assert "no image that matches. It can leave out" in await nas.run(search_image_registry, "zz")
    assert (await nas.error(search_image_registry, " "))["code"] == "invalid_parameter"


@pytest.mark.parametrize("failure", [err(1052), httpx.ReadTimeout("x")])
async def test_no_answer_from_the_registry(failure: object) -> None:
    nas = Nas()
    nas.instead = {"Registry search": failure, "Registry tags": failure}
    for tool in (search_image_registry, list_image_tags):
        error = await nas.error(tool, "nginx")
        assert error["code"] == "unavailable" and error["retryable"] is True
        assert "internet connection" in error["suggestion"]


async def test_tags() -> None:
    nas = Nas()
    nas.instead["Registry tags"] = ok([{"tag": t} for t in ("latest", "11", "11-Alpine")])
    text = await nas.run(list_image_tags, "mariadb")
    assert text == "mariadb has 3 tags: latest, 11, 11-Alpine"
    text = await nas.run(list_image_tags, "mariadb", contains="alpine")
    assert text == "mariadb has 1 tag that hold 'alpine': 11-Alpine"
    text = await nas.run(list_image_tags, "mariadb", limit=2)
    assert text == "mariadb has 3 tags; the first 2: latest, 11"
    text = await nas.run(list_image_tags, "mariadb", contains="zz")
    assert text == "None of mariadb's 3 tags holds 'zz'."
    nas.instead["Registry tags"] = ok([])
    assert "no tags for mariadb" in await nas.run(list_image_tags, "mariadb")


@pytest.mark.parametrize("name", ["nginx", "library/nginx"])
async def test_an_image_with_too_many_tags_for_dsm(name: str) -> None:
    nas = Nas()
    nas.instead["Registry tags"] = err(1052)
    nas.instead["Registry search"] = ok(nas.reply("Registry search"))
    error = await nas.error(list_image_tags, name)
    assert error["code"] == "unavailable" and "1,000" in error["message"]
    assert not error["retryable"] and "try again" in error["suggestion"]


@pytest.mark.parametrize("name", ["nosuch/zzzq", "postgres"])
async def test_an_image_the_registrys_search_doesnt_show(name: str) -> None:
    """Docker Hub's search leaves out images that are there, postgres among them."""
    nas = Nas()
    nas.instead["Registry tags"] = err(1052)
    nas.instead["Registry search"] = ok(nas.reply("Registry search"))
    error = await nas.error(list_image_tags, name)
    assert error["code"] == "unavailable" and not error["retryable"]
    assert "There may be no such image, or it has more than about 1,000 tags" in error["message"]
    assert "can leave out one that's there." in error["message"]
    assert "the registry has" not in error["message"]
    assert "website" in error["suggestion"] and "try again" in error["suggestion"]
    assert "search_image_registry" not in error["suggestion"]


async def test_a_name_with_a_tag() -> None:
    nas = Nas()
    error = await nas.error(list_image_tags, "nginx:1.27")
    assert error["code"] == "invalid_parameter"


@pytest.mark.parametrize("code", [1052, 101])
@pytest.mark.parametrize(
    ("name", "advice"),
    [
        (
            "docker.io/library/hello-world",
            "For Docker Hub (docker.io), the default registry, use library/hello-world.",
        ),
        ("https://Docker.io/a/b", "For Docker Hub (docker.io), the default registry, use a/b."),
        ("http://docker.io/a/b", "For Docker Hub (docker.io), the default registry, use a/b."),
        (
            "https://hub.docker.com/r/linuxserver/plex",
            "For Docker Hub (docker.io), the default registry, use linuxserver/plex.",
        ),
        (
            "hub.docker.com/_/nginx",
            "For Docker Hub (docker.io), the default registry, use nginx.",
        ),
        ("ghcr.io/a/b", "If ghcr.io is the registry chosen there, use a/b. Otherwise"),
        ("localhost/a", "If localhost is the registry chosen there, use a. Otherwise"),
        ("localhost:5000/a", "If localhost:5000 is the registry chosen there, use a. Otherwise"),
    ],
)
async def test_tags_of_a_name_with_a_registrys_address(name: str, advice: str, code: int) -> None:
    nas = Nas()
    nas.instead["Registry tags"] = err(code)
    error = await nas.error(list_image_tags, name)
    assert error["code"] == "invalid_parameter" and error["suggestion"].startswith(advice)


@pytest.mark.parametrize("name", ["docker.io/", "https://", "HTTPS://docker.io/"])
async def test_an_address_without_a_name(name: str) -> None:
    nas = Nas()
    error = await nas.error(list_image_tags, name)
    assert error["code"] == "invalid_parameter" and "use ." not in str(error)


async def test_a_name_that_only_looks_like_an_address() -> None:
    nas = Nas()
    nas.instead["Registry tags"] = ok([{"tag": "1.0"}])
    assert "1.0" in await nas.run(list_image_tags, "a.b/c")  # listed, so nothing to refuse
    nas.instead["Registry tags"] = err(1052)
    nas.instead["Registry search"] = ok(nas.reply("Registry search"))
    assert (await nas.error(list_image_tags, "my.image"))["code"] == "unavailable"


async def test_another_registry_error_is_dsms_own() -> None:
    nas = Nas()
    nas.instead["Registry tags"] = err(101)
    assert (await nas.error(list_image_tags, "a/b/c"))["code"] == "dsm_error"
