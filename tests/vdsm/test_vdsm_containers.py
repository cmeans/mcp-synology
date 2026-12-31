"""The container module (#268) on virtual-dsm, every DSM version.

The container is made from the image the bake puts there; only the registry's test needs the NAS
to reach the internet.

Run with: uv run pytest -m vdsm -v tests/vdsm/test_vdsm_containers.py --dsm-version 7.2.2
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from mcp_synology.modules.containers.containers import get_container, list_containers
from mcp_synology.modules.containers.images import (
    get_container_image,
    list_container_images,
    list_image_tags,
    search_image_registry,
)
from mcp_synology.modules.containers.logs import get_container_log, list_container_events
from mcp_synology.modules.containers.networks import list_container_networks
from mcp_synology.modules.containers.projects import (
    get_container_project,
    list_container_projects,
)
from tests.vdsm.golden_image import load_golden_meta
from tests.vdsm.ssh import ssh_exec

if TYPE_CHECKING:
    from collections.abc import Iterator

    from tests.vdsm.container import VirtualDsmContainer

pytestmark = [pytest.mark.vdsm, pytest.mark.usefixtures("container_apis")]

_NAME = "mcp-reads"
_DOCKER = "/usr/local/bin/docker"


@pytest.fixture(scope="module")
def vdsm_containers(
    vdsm_container: VirtualDsmContainer, dsm_version: str, containers_ready: None
) -> Iterator[str]:
    """A container that prints three lines and stops with code 3: its name."""
    password = str(load_golden_meta(dsm_version).get("admin_password", ""))

    def docker(command: str) -> tuple[int, str]:
        return ssh_exec(
            vdsm_container.host,
            vdsm_container.ssh_port,
            password,
            f"{_DOCKER} {command}",
            sudo=True,
            timeout=60,
        )

    code, text = docker(
        f"run --name {_NAME} -e SECRET=hunter2 -p 127.0.0.1:18099:80 busybox:1.37.0 "
        "sh -c 'echo one; sleep 1; echo oops >&2; sleep 1; echo two; exit 3'"
    )
    assert code == 3, text
    yield _NAME
    docker(f"rm -f {_NAME}")


_READS = [
    list_containers,
    list_container_events,
    list_container_images,
    list_container_networks,
]


def _error(exc: pytest.ExceptionInfo[ToolError]) -> dict[str, Any]:
    error: dict[str, Any] = json.loads(str(exc.value))["error"]
    return error


async def test_an_ordinary_user_is_refused(nas_client: Any) -> None:
    for tool in _READS:
        with pytest.raises(ToolError) as exc:
            await tool(nas_client[0])
        assert _error(exc)["code"] == "permission_denied"


async def test_the_registry(admin_client: Any) -> None:
    client = admin_client[0]
    assert "nginx" in await search_image_registry(client, "nginx")
    assert "latest" in await list_image_tags(client, "hello-world")
    with pytest.raises(ToolError) as exc:
        await list_image_tags(client, "nosuch/zzzq")
    assert _error(exc)["code"] == "not_found"
    # DSM's own limit: if this starts to work, the description and the spec can drop it.
    with pytest.raises(ToolError) as exc:
        await list_image_tags(client, "nginx")
    assert _error(exc)["code"] == "not_supported", exc.value


async def test_a_container(admin_client: Any, vdsm_containers: str) -> None:
    client = admin_client[0]
    text = await list_containers(client)
    assert vdsm_containers in text and "exited (code 3)" in text
    text = await get_container(client, vdsm_containers)
    assert "SECRET" in text and "hunter" not in text
    assert "127.0.0.1:18099 to the container's 80/tcp" in text
    text = await get_container_log(client, vdsm_containers)
    assert "] oops" in text and text.index("one") < text.index("two")
    assert "busybox" in await list_container_images(client)
    assert "PATH" in await get_container_image(client, "busybox:1.37.0")
    assert "bridge" in await list_container_networks(client)
    assert await list_container_events(client)


async def test_a_log_is_filtered(admin_client: Any, vdsm_containers: str, dsm_version: str) -> None:
    client = admin_client[0]
    if dsm_version == "7.1":
        with pytest.raises(ToolError) as exc:
            await get_container_log(client, vdsm_containers, contains="two")
        assert _error(exc)["code"] == "not_supported", exc.value
        return
    assert "one" not in await get_container_log(client, vdsm_containers, contains="TWO")
    text = await get_container_log(client, vdsm_containers, stream="stderr")
    assert "oops" in text and "two" not in text


async def test_projects(admin_client: Any, dsm_version: str) -> None:
    client = admin_client[0]
    if dsm_version == "7.1":
        with pytest.raises(ToolError) as exc:
            await list_container_projects(client)
        assert _error(exc)["code"] == "not_supported", exc.value
        return
    assert "no container projects" in await list_container_projects(client)
    with pytest.raises(ToolError) as exc:
        await get_container_project(client, "nosuch")
    assert _error(exc)["code"] == "not_found"
