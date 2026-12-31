"""The container module (#268) on virtual-dsm, every DSM version.

The containers are made from the image the bake puts there; only the registry's and the downloads'
tests need the NAS to reach the internet.

Run with: uv run pytest -m vdsm -v tests/vdsm/test_vdsm_containers.py --dsm-version 7.2.2
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from mcp_synology.modules.containers.containers import get_container, list_containers
from mcp_synology.modules.containers.control import control_container, delete_container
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
from mcp_synology.modules.containers.pulling import pull_container_image
from tests.vdsm.golden_image import load_golden_meta
from tests.vdsm.ssh import ssh_exec

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from tests.vdsm.container import VirtualDsmContainer

pytestmark = [pytest.mark.vdsm, pytest.mark.usefixtures("container_apis")]

_NAME = "mcp-reads"
_DOCKER = "/usr/local/bin/docker"


@pytest.fixture(scope="module")
def docker(
    vdsm_container: VirtualDsmContainer, dsm_version: str, containers_ready: None
) -> Callable[[str], tuple[int, str]]:
    """Runs a docker command on the NAS: its exit code and output."""
    password = str(load_golden_meta(dsm_version).get("admin_password", ""))

    def run(command: str) -> tuple[int, str]:
        return ssh_exec(
            vdsm_container.host,
            vdsm_container.ssh_port,
            password,
            f"{_DOCKER} {command}",
            sudo=True,
            timeout=60,
        )

    return run


@pytest.fixture(scope="module")
def vdsm_containers(docker: Callable[[str], tuple[int, str]]) -> Iterator[str]:
    """A container that prints three lines and stops with code 3: its name."""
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


async def test_a_container_is_changed(
    admin_client: Any, docker: Callable[[str], tuple[int, str]]
) -> None:
    client, name = admin_client[0], "mcp-writes"
    code, text = docker(f"run -d --name {name} -v /data -v kept:/kept busybox:1.37.0 sleep 9999")
    assert code == 0, text
    try:
        assert "already started" in await control_container(client, name, "start")
        with pytest.raises(ToolError) as exc:
            await delete_container(client, name, True)
        assert "isn't stopped" in _error(exc)["message"]
        assert docker(f"pause {name}")[0] == 0
        with pytest.raises(ToolError) as exc:
            await control_container(client, name, "start")
        assert _error(exc)["code"] == "not_supported"
        assert f"Restarted {name}: running" in await control_container(client, name, "restart")
        assert f"Stopped {name}: exited" in await control_container(client, name, "stop")
        assert "already stopped" in await control_container(client, name, "stop")
        assert f"Started {name}: running" in await control_container(client, name, "start")
        await control_container(client, name, "stop")
        with pytest.raises(ToolError) as exc:
            await delete_container(client, name)
        assert _error(exc)["param"] == "delete_volumes" and "/data." in _error(exc)["message"]
        assert "/data" in await delete_container(client, name, True)
        assert docker(f"inspect {name}")[0] != 0
        # The spec's claim: the volume with a name stays, the one without is gone.
        volumes = docker("volume ls -q")[1].split()
        assert "kept" in volumes and not [v for v in volumes if len(v) == 64], volumes
    finally:
        docker(f"rm -f -v {name}")
        docker("volume rm kept")


async def test_a_container_that_removes_itself(
    admin_client: Any, docker: Callable[[str], tuple[int, str]]
) -> None:
    client, name = admin_client[0], "mcp-rm"
    assert docker(f"run -d --rm --name {name} -v /data busybox:1.37.0 sleep 9999")[0] == 0
    try:
        with pytest.raises(ToolError) as exc:
            await control_container(client, name, "stop")
        assert _error(exc)["code"] == "not_supported" and "(/data)" in _error(exc)["message"]
        # The spec's claims: a restart keeps it, and a stop takes the volume too.
        assert f"Restarted {name}: running" in await control_container(client, name, "restart")
        assert docker(f"stop -t 1 {name}")[0] == 0
        volumes = docker("volume ls -q")[1].split()
        assert not [v for v in volumes if len(v) == 64], volumes
    finally:
        docker(f"rm -f -v {name}")


async def test_a_missing_network(
    admin_client: Any, docker: Callable[[str], tuple[int, str]]
) -> None:
    client, name = admin_client[0], "mcp-net"
    assert docker("network create mcp-gone")[0] == 0
    try:
        assert docker(f"create --name {name} --network mcp-gone busybox:1.37.0 true")[0] == 0
        assert docker("network rm mcp-gone")[0] == 0
        with pytest.raises(ToolError) as exc:
            await control_container(client, name, "start")
        assert "not found" in _error(exc)["message"], exc.value
        assert "isn't there" not in _error(exc)["message"], exc.value
    finally:
        docker(f"rm -f {name}")


async def test_a_start_that_fails(
    admin_client: Any, docker: Callable[[str], tuple[int, str]]
) -> None:
    client, name = admin_client[0], "mcp-broken"
    assert docker(f"create --name {name} busybox:1.37.0 nosuch --password hunter2")[0] == 0
    try:
        with pytest.raises(ToolError) as exc:
            await control_container(client, name, "start")
        message = _error(exc)["message"]
        assert "executable file not found" in message and "hunter2" not in message
        assert f"Deleted {name}." in await delete_container(client, name)
    finally:
        docker(f"rm -f {name}")


async def test_downloads(admin_client: Any, docker: Callable[[str], tuple[int, str]]) -> None:
    """From GitHub's registry: Docker Hub limits how much is downloaded without an account."""
    client, image = admin_client[0], "ghcr.io/linuxcontainers/alpine"
    try:
        text = await pull_container_image(client, image)
        assert f"Downloaded {image}:latest." in text
        assert image in await list_container_images(client)
        assert f"No newer {image}:latest arrived" in await pull_container_image(client, image)
        with pytest.raises(ToolError) as exc:
            await pull_container_image(client, image, "nosuch-tag")
        assert "wasn't downloaded" in _error(exc)["message"], exc.value
        # DSM says finished of this one, with an older image of that name there.
        windows = "mcr.microsoft.com/windows/nanoserver"
        assert docker(f"tag busybox:1.37.0 {windows}:ltsc2022")[0] == 0
        with pytest.raises(ToolError) as exc:
            await pull_container_image(client, windows, "ltsc2022")
        assert "no matching manifest" in _error(exc)["message"], exc.value
    finally:
        docker(f"rmi {image}:latest mcr.microsoft.com/windows/nanoserver:ltsc2022")
