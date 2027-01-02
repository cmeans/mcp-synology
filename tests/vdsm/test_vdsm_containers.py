"""The container module (#268) on virtual-dsm, every DSM version.

The containers are made from the image the bake puts there; only the registry's and the downloads'
tests need the NAS to reach the internet.

Run with: uv run pytest -m vdsm -v tests/vdsm/test_vdsm_containers.py --dsm-version 7.2.2
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import ipaddress
import json
from typing import TYPE_CHECKING, Any

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from mcp_synology.modules.containers.containers import get_container, list_containers
from mcp_synology.modules.containers.control import (
    ContainerCall,
    control_container,
    delete_container,
)
from mcp_synology.modules.containers.image_changes import (
    delete_container_image,
    delete_unused_images,
    export_container_image,
    import_container_image,
)
from mcp_synology.modules.containers.image_updates import update_container_image
from mcp_synology.modules.containers.images import (
    get_container_image,
    list_container_images,
    list_image_tags,
    search_image_registry,
)
from mcp_synology.modules.containers.logs import get_container_log, list_container_events
from mcp_synology.modules.containers.making import (
    Edit,
    Wanted,
    create_container,
    edit_container,
)
from mcp_synology.modules.containers.network_changes import (
    NewNetwork,
    change_container_network,
    create_container_network,
    delete_container_network,
)
from mcp_synology.modules.containers.networks import list_container_networks
from mcp_synology.modules.containers.project_changes import (
    build_container_project,
    control_compose_project,
    create_container_project,
    delete_container_project,
    edit_container_project,
)
from mcp_synology.modules.containers.projects import (
    get_container_project,
    list_container_projects,
)
from mcp_synology.modules.containers.pulling import pull_container_image
from mcp_synology.modules.containers.registries import (
    add_image_registry,
    choose_image_registry,
    delete_image_registry,
    list_image_registries,
)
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
def script(
    vdsm_container: VirtualDsmContainer, dsm_version: str, containers_ready: None
) -> Callable[[str], tuple[int, str]]:
    """Runs a shell script on the NAS as root, whatever its quotes: its exit code and output."""
    password = str(load_golden_meta(dsm_version).get("admin_password", ""))

    def run(text: str) -> tuple[int, str]:
        packed = base64.b64encode(f"PATH=$PATH:/usr/local/bin; {text}".encode()).decode()
        return ssh_exec(
            vdsm_container.host,
            vdsm_container.ssh_port,
            password,
            f"sh -c 'echo {packed} | base64 -d | sh'",
            sudo=True,
            timeout=120,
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
    assert "There may be no such image" in _error(exc)["message"]
    for name in ("ghcr.io/linuxcontainers/alpine", "localhost/a", "a.b:5000/c"):
        with pytest.raises(ToolError, match="is the registry chosen there, use "):
            await list_image_tags(client, name)
    with pytest.raises(ToolError, match="the default registry, use library/hello-world"):
        await list_image_tags(client, "docker.io/library/hello-world")
    assert "latest" in await list_image_tags(client, "library/hello-world")
    # Whether or not the search shows nginx, which Docker Hub's often doesn't. It's DSM's own limit:
    # if this starts to work, the description and the spec can drop it.
    with pytest.raises(ToolError) as exc:
        await list_image_tags(client, "nginx")
    assert _error(exc)["code"] == "unavailable" and "1,000" in str(exc.value), exc.value


async def test_another_registry(
    admin_client: Any, docker: Callable[[str], tuple[int, str]]
) -> None:
    client = admin_client[0]
    made = {
        "vt-quay": "https://quay.io/",
        "vt-ghcr": "https://ghcr.io",
        "vt-none": "https://x.invalid",
    }
    try:
        for name, url in made.items():
            text = await add_image_registry(client, name, url)
            assert text.startswith(f"Added registry {name} ({url.rstrip('/')})"), text
            assert "still come from Docker Hub" in text
        with pytest.raises(ToolError, match="a registry has that name"):
            await add_image_registry(client, "VT-QUAY", "https://quay.io")
        text = await choose_image_registry(client, "vt-quay")
        assert "Before, it was Docker Hub." in text and "found nothing" in text, text
        assert "glibc" in await list_image_tags(client, "prometheus/busybox")
        with pytest.raises(ToolError, match="choose_image_registry"):
            await delete_image_registry(client, "vt-quay")
        text = await choose_image_registry(client, "vt-ghcr")
        assert "can't search it" in text and "goes back to vt-quay" in text, text
        image = "ghcr.io/linuxcontainers/alpine"  # the advice: its full name works all the same
        assert f"Downloaded {image}:latest." in await pull_container_image(client, image)
        for tool in (search_image_registry, list_image_tags):
            with pytest.raises(ToolError, match="can't use the registry chosen"):
                await tool(client, "linuxserver/plex")
        assert "Check its address" in await choose_image_registry(client, "vt-none")
        text = await choose_image_registry(client, "Docker Hub")
        assert text.endswith("Before, it was vt-none."), text
        for name in made:
            assert f"Deleted registry {name}" in await delete_image_registry(client, name)
        assert "vt-" not in await list_image_registries(client)
        with pytest.raises(ToolError, match="Container Manager's own"):
            await delete_image_registry(client, "Docker Hub")
    finally:
        # Whatever failed above: the other tests need Docker Hub.
        for method, name in [("using", "Docker Hub"), *(("delete", n) for n in made)]:
            await client.request("SYNO.Docker.Registry", method, 1, {"name": json.dumps(name)})
        docker("rmi ghcr.io/linuxcontainers/alpine:latest")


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


async def test_a_project_is_made_changed_and_deleted(
    admin_client: Any,
    dsm_version: str,
    docker: Callable[[str], tuple[int, str]],
    script: Callable[[str], tuple[int, str]],
) -> None:
    client, name = admin_client[0], "mcpmade"
    where, folder = f"/testshare/{name}", f"/volume1/testshare/{name}"

    def compose(seconds: int, more: str = "") -> str:
        return (
            "# kept\nservices:\n  a:\n    image: busybox:1.37.0\n"
            f"    command: sleep {seconds}\n    stop_grace_period: 1s\n"
            f"    volumes: ['kept:/kept']\n{more}volumes:\n  kept:\n"
        )

    other = "  b:\n    image: busybox:1.37.0\n    command: sleep 98\n    stop_grace_period: 1s\n"
    if dsm_version == "7.1":
        with pytest.raises(ToolError) as exc:
            await create_container_project(client, name, where, compose(99))
        assert _error(exc)["code"] == "not_supported"
        return
    with pytest.raises(ToolError) as exc:
        await create_container_project(client, name, where, compose(99))
    assert _error(exc)["code"] == "not_found", exc.value
    assert script(f"mkdir -p {folder}/slow")[0] == 0
    try:
        text = await create_container_project(client, name, where, compose(99, other))
        assert "and built it. Status: running." in text, text
        with pytest.raises(ToolError) as exc:
            await create_container_project(client, f"{name}2", where, compose(1))
        assert "already has a project" in _error(exc)["message"], exc.value
        assert "sleep 99" in script(f"echo; cat {folder}/compose.yaml")[1]

        text = await edit_container_project(client, name, compose(97))
        assert f"still there: {name}-b-1." in text, text
        assert _inspect(docker, f"{name}-a-1")["Config"]["Cmd"] == ["sleep", "97"]
        text = await control_compose_project(client, name, "stop")
        assert "exited" in text and "running" not in text, text
        assert "Status: running" in await control_compose_project(client, name, "restart")

        with pytest.raises(ToolError) as exc:
            await edit_container_project(client, name, "services:\n  a:\n    imagee: x\n")
        assert "imagee" in _error(exc)["message"], exc.value
        # After one good build, a stop still works.
        assert "Stopped" in await control_compose_project(client, name, "stop")
        with pytest.raises(ToolError) as exc:
            await edit_container_project(
                client, name, compose(95).replace("sleep 95", '"sleep hunter2${x"')
            )
        assert "invalid interpolation format" in _error(exc)["message"], exc.value
        assert "hunter2" not in str(exc.value) + await get_container_project(client, name)
        assert script(f"echo 'DB+PASS=hunter2' > {folder}/.env")[0] == 0
        with pytest.raises(ToolError) as exc:
            await edit_container_project(client, name, compose(95))
        assert "(value hidden)" in _error(exc)["message"], exc.value
        assert "hunter2" not in str(exc.value) + await get_container_project(client, name)
        assert script(f"echo 'OK=1' > {folder}/.env")[0] == 0
        unset = compose(95).replace("sleep 95", '"sleep 95$hunter2"')
        text = await edit_container_project(client, name, unset)
        assert "it was left blank" in text and "hunter2" not in text, text
        await edit_container_project(client, name, compose(96), build=False)
        before = _inspect(docker, f"{name}-a-1")["Id"]
        assert "Status: running" in await build_container_project(client, name, remake=True)
        assert _inspect(docker, f"{name}-a-1")["Id"] != before

        text = await delete_container_project(client, name)
        assert f"no tool here can delete: {name}_kept." in text, text
        await _until_gone(docker, f"{name}-a-1", "container")
        assert docker(f"volume inspect {name}_kept")[0] == 0
        # The file that's there, kept unless it's to be replaced, then used as it is.
        with pytest.raises(ToolError) as exc:
            await create_container_project(client, name, where, compose(1))
        assert "compose.yaml" in _error(exc)["message"], exc.value
        text = await create_container_project(client, name, where)
        assert "Status: running" in text, text
        assert script(f"grep -c '# kept' {folder}/compose.yaml")[0] == 0
    finally:
        for project in (name, f"{name}2"):
            with contextlib.suppress(ToolError):
                await delete_container_project(client, project)
        docker(f"volume rm {name}_kept")


async def test_a_project_dsm_miscounts(
    admin_client: Any,
    dsm_version: str,
    docker: Callable[[str], tuple[int, str]],
    script: Callable[[str], tuple[int, str]],
) -> None:
    """A build that adds a service answers 1202 though it works, and a delete after a first build
    that failed leaves the containers (QA r1 on #1060)."""
    if dsm_version == "7.1":
        pytest.skip("DSM 7.1 has no projects")
    client, name = admin_client[0], "mcpcount"
    service = "    image: busybox:1.37.0\n    command: sleep 99\n    stop_grace_period: 1s\n"
    one, two = f"services:\n  a:\n{service}", f"services:\n  a:\n{service}  b:\n{service}"
    assert script(f"mkdir -p /volume1/testshare/{name}/b")[0] == 0
    taken = docker(f"run -d --name {name}-holder -p 18098:80 busybox:1.37.0 sleep 999")
    assert taken[0] == 0, taken[1]
    try:
        await create_container_project(client, name, f"/testshare/{name}", one)
        text = await edit_container_project(client, name, two)
        assert "and built it. Status: running." in text and f"{name}-b-1" in text, text
        assert "counts" not in text, text
        assert "Stopped" in await control_compose_project(client, name, "stop")
        assert "DSM left" not in await delete_container_project(client, name)

        port = f"{two}    ports: ['18098:80']\n"
        with pytest.raises(ToolError) as exc:
            await create_container_project(client, f"{name}b", f"/testshare/{name}/b", port)
        assert "allocated" in _error(exc)["message"], exc.value
        assert _inspect(docker, f"{name}b-a-1")["State"]["Running"]
        with pytest.raises(ToolError) as exc:
            await control_compose_project(client, f"{name}b", "stop")
        assert "counts as good" in _error(exc)["message"], exc.value
        text = await delete_container_project(client, f"{name}b")
        assert "and its 2 containers." in text and f"it used: {name}b_default." in text, text
        for service in ("a", "b"):
            await _until_gone(docker, f"{name}b-{service}-1", "container")
        assert "Deleted" in await delete_container_network(client, f"{name}b_default")

        variable = one.replace("sleep 99", "PW=hunter2 /bin/x")
        with pytest.raises(ToolError) as exc:
            await create_container_project(
                client, f"{name}b", f"/testshare/{name}/b", variable, replace_file=True
            )
        assert 'exec: "(hidden)"' in _error(exc)["message"], exc.value
        assert "hunter2" not in str(exc.value) + await get_container(client, f"{name}b-a-1")
        await delete_container_project(client, f"{name}b")
        docker(f"network rm {name}b_default")

        program = one.replace("command: sleep 99", "entrypoint: ['/bin/x --pw=\"hunter2\"']")
        with pytest.raises(ToolError) as exc:
            await create_container_project(
                client, f"{name}b", f"/testshare/{name}/b", program, replace_file=True
            )
        assert 'exec: "/bin/x": stat /bin/x: no such file' in _error(exc)["message"], exc.value
        assert "hunter2" not in str(exc.value) + await get_container_project(client, f"{name}b")
    finally:
        for project in (name, f"{name}b"):
            with contextlib.suppress(ToolError):
                await delete_container_project(client, project)
        docker(f"rm -f {name}-holder")
        docker(f"network rm {name}b_default")  # DSM leaves it after a build that failed


async def test_a_project_build_that_outlasts_the_call(
    admin_client: Any,
    dsm_version: str,
    script: Callable[[str], tuple[int, str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if dsm_version == "7.1":
        pytest.skip("DSM 7.1 has no projects")
    client, name = admin_client[0], "mcpslow"
    folder = f"/volume1/testshare/{name}"
    lines = "FROM busybox:1.37.0\\nRUN sleep 15\\n"
    assert script(f"mkdir -p {folder} && printf '{lines}' > {folder}/Dockerfile")[0] == 0
    compose = (
        f"services:\n  a:\n    build: .\n    image: {name}:1\n    command: sleep 99\n"
        "    stop_grace_period: 1s\n"
    )
    try:
        await create_container_project(client, name, f"/testshare/{name}", compose, build=False)
        with monkeypatch.context() as short:
            short.setattr("mcp_synology.core.deadline.CALL_DEADLINE", 12.0)
            text = await build_container_project(client, name)
        assert "hasn't finished building" in text and "being built" in text, text
        with pytest.raises(ToolError) as exc:
            await delete_container_project(client, name)
        assert "is being built" in _error(exc)["message"]
        for _ in range(60):
            if "being built" not in (text := await get_container_project(client, name)):
                break
            await asyncio.sleep(1)
        assert "running" in text, text
    finally:
        with contextlib.suppress(ToolError):
            await delete_container_project(client, name)


async def _until_gone(docker: Callable[[str], tuple[int, str]], name: str, kind: str) -> None:
    """Docker can still be removing it when it has answered. Its own words, not only a failure,
    which a lost connection is too."""
    for _ in range(30):
        said = docker(f"{kind} inspect {name}")[1].lower()
        if "no such" in said or "not found" in said:
            return
        await asyncio.sleep(1)
    pytest.fail(f"{kind} {name} is still there: {said}")


async def test_a_container_is_changed(
    admin_client: Any, docker: Callable[[str], tuple[int, str]]
) -> None:
    client, name = admin_client[0], "mcp-writes"
    code, text = docker(f"run -d --name {name} -v /data -v kept:/kept busybox:1.37.0 sleep 9999")
    assert code == 0, text
    volumes = {m["Destination"]: m["Name"] for m in _inspect(docker, name)["Mounts"]}
    try:
        assert "already started" in await control_container(client, name, "start")
        with pytest.raises(ToolError) as exc:
            await delete_container(client, name)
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
        assert f"{volumes['/data']} (was /data)." in await delete_container(client, name)
        await _until_gone(docker, name, "container")
        # The reply's claim (#1053): both volumes stay.
        for volume in volumes.values():
            assert _inspect(docker, volume, "volume")
    finally:
        docker(f"rm -f -v {name}")
        docker(f"volume rm {' '.join(volumes.values())}")


async def test_a_container_that_removes_itself(
    admin_client: Any, docker: Callable[[str], tuple[int, str]]
) -> None:
    client, name = admin_client[0], "mcp-rm"
    assert docker(f"run -d --rm --name {name} -v /data busybox:1.37.0 sleep 9999")[0] == 0
    volume = _inspect(docker, name)["Mounts"][0]["Name"]
    try:
        with pytest.raises(ToolError) as exc:
            await control_container(client, name, "stop")
        assert _error(exc)["code"] == "not_supported" and "(/data)" in _error(exc)["message"]
        # The spec's claims: a restart keeps it, and a stop takes the volume too.
        assert f"Restarted {name}: running" in await control_container(client, name, "restart")
        assert docker(f"stop -t 1 {name}")[0] == 0
        await _until_gone(docker, volume, "volume")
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


def _inspect(
    docker: Callable[[str], tuple[int, str]], name: str, kind: str = "container"
) -> dict[str, Any]:
    code, text = docker(f"{kind} inspect {name}")
    assert code == 0, text
    found: dict[str, Any] = json.loads(text[text.index("{") : text.rindex("}") + 1])
    return found


async def test_a_container_is_made(
    admin_client: Any, docker: Callable[[str], tuple[int, str]]
) -> None:
    client, name = admin_client[0], "mcp-made"
    wanted = Wanted(
        image="busybox:1.37.0",
        name=name,
        command=["sh", "-c", """echo "a  b" 'c' $GREETING > /new/said; sleep 9999"""],
        environment=["GREETING=héllo wörld=1", "EMPTY="],
        ports=["18210:80", "18211:80/udp"],
        volumes=["/writable:/data:ro", "/Writable/:/x//../new/", "mcp-kept:/kept"],
        memory_limit="64MiB",
        cpu_priority="low",
        auto_restart=True,
    )
    try:
        text = await create_container(client, wanted)
        assert text == f"Created {name} from busybox:1.37.0 and started it: running."
        for _ in range(30):  # the container's own shell writes it once it runs
            # Twice: the first line follows sudo's prompt, and ssh_exec drops it.
            said = docker(f"exec {name} cat /data/said /data/said")[1]
            if "a  b c héllo wörld=1" in said:
                break
            await asyncio.sleep(1)
        else:
            pytest.fail(said)
        host = _inspect(docker, name)["HostConfig"]
        assert (host["Memory"], host["CpuShares"]) == (64 * 1024**2, 10)
        assert host["RestartPolicy"]["Name"] == "always"
        assert not host["Privileged"] and not host["CapAdd"]
        assert set(host["PortBindings"]) == {"80/tcp", "80/udp"}
        # The spec's codes for a name and a port that are taken.
        for again, param in (
            (Wanted(image="busybox:1.37.0", name=name), "name"),
            (Wanted(image="busybox:1.37.0", name="mcp-two", ports=["18210:80"]), "ports"),
            (Wanted(image="busybox:1.37.0", name="mcp-two", ports=["5000:80"]), "ports"),
        ):
            with pytest.raises(ToolError) as exc:
                await create_container(client, again)
            assert _error(exc)["param"] == param, exc.value
        await _until_gone(docker, "mcp-two", "container")
    finally:
        docker(f"exec {name} rm -f /new/said")
        docker(f"rm -f {name} mcp-two")
        docker("volume rm mcp-kept")


async def test_a_container_that_isnt_made(
    admin_client: Any, docker: Callable[[str], tuple[int, str]]
) -> None:
    client, name = admin_client[0], "mcp-refused"
    folders = [
        "/home:/h",
        "/writable/nosuch:/d",
        "/var/run/docker.sock:/s",
        "/etc:/e",
        "/volume1/writable:/v",
    ]
    try:
        for volume in folders:
            wanted = Wanted(image="busybox:1.37.0", name=name, volumes=[volume])
            with pytest.raises(ToolError) as exc:
                await create_container(client, wanted)
            assert _error(exc)["param"] == "volumes", exc.value
        assert docker(f"inspect {name}")[0] != 0
        # Made, but its program isn't there.
        wanted = Wanted(
            image="busybox:1.37.0", name=name, command=["nosuch", "--password", "hunter2"]
        )
        with pytest.raises(ToolError) as exc:
            await create_container(client, wanted)
        message = _error(exc)["message"]
        assert f"{name} was created (don't create it again), but its start failed" in message, (
            message
        )
        assert "hunter2" not in message
    finally:
        docker(f"rm -f {name}")


async def test_a_container_on_the_nas_network(
    admin_client: Any, docker: Callable[[str], tuple[int, str]]
) -> None:
    client = admin_client[0]
    assert docker("network create mcp-mine")[0] == 0
    try:
        for network in ("host", "none", "mcp-mine"):
            wanted = Wanted(
                image="busybox:1.37.0", name="mcp-on", command=["sleep", "9999"], network=network
            )
            assert "running" in await create_container(client, wanted)
            assert set(_inspect(docker, "mcp-on")["NetworkSettings"]["Networks"]) == {network}
            # With our own tools: DSM remembers the name of one that docker itself deletes.
            await control_container(client, "mcp-on", "stop")
            assert "Deleted mcp-on" in await delete_container(client, "mcp-on")
    finally:
        docker("rm -f mcp-on")
        docker("network rm mcp-mine")


async def test_a_network(admin_client: Any, docker: Callable[[str], tuple[int, str]]) -> None:
    client = admin_client[0]
    sleep = Wanted(image="busybox:1.37.0", name="mcp-net-c", command=["sleep", "9999"])
    six = "fd00:5::/64"
    try:
        assert "Created network mcp-net-a" in await create_container_network(
            client, NewNetwork("mcp-net-a")
        )
        wanted = NewNetwork("mcp-net-b", "172.30.5.0/24", None, "172.30.5.128/25", six)
        wanted.masquerade = False
        assert "gateway 172.30.5.1" in await create_container_network(client, wanted)
        made = _inspect(docker, "mcp-net-b", "network")
        ranges = {c["Subnet"]: c for c in made["IPAM"]["Config"]}
        assert ranges["172.30.5.0/24"]["IPRange"] == "172.30.5.128/25"
        assert ranges[six]["Gateway"] == "fd00:5::1" and made["EnableIPv6"]
        assert made["Options"]["com.docker.network.bridge.enable_ip_masquerade"] == "false"

        with pytest.raises(ToolError, match="Docker refused"):  # another Docker network's range
            await create_container_network(client, NewNetwork("mcp-net-d", "172.30.5.0/25"))
        lan = (await client.request("SYNO.Core.Network.Interface", "list", version=1))[0]
        own = str(ipaddress.ip_network(f"{lan['ip']}/{lan['mask']}", strict=False))
        with pytest.raises(ToolError, match="overlaps the NAS's own network"):
            await create_container_network(client, NewNetwork("mcp-net-d", own))

        await create_container(client, sleep)
        text = await change_container_network(client, "mcp-net-c", "mcp-net-b", "connect")
        assert text.startswith("Connected mcp-net-c to mcp-net-b.")
        text = await change_container_network(client, "mcp-net-c", "bridge", "disconnect")
        assert text.endswith("Its networks now: mcp-net-b.")
        networks = _inspect(docker, "mcp-net-c")["NetworkSettings"]["Networks"]
        assert set(networks) == {"mcp-net-b"}
        assert networks["mcp-net-b"]["IPAddress"].startswith("172.30.5.1")
        with pytest.raises(ToolError, match="Docker refused"):
            await change_container_network(client, "mcp-net-c", "host", "connect")

        await control_container(client, "mcp-net-c", "stop")
        with pytest.raises(ToolError, match="still used by mcp-net-c"):
            await delete_container_network(client, "mcp-net-b")
        await change_container_network(client, "mcp-net-c", "mcp-net-b", "disconnect")
        for name in ("mcp-net-a", "mcp-net-b"):
            assert f"Deleted network {name}" in await delete_container_network(client, name)
            await _until_gone(docker, name, "network")
        await delete_container(client, "mcp-net-c")
    finally:
        docker("rm -f mcp-net-c")
        docker("network rm mcp-net-a mcp-net-b mcp-net-d")


_SHOP = """\
version: '3'
services:
  db:
    image: busybox:1.37.0
    command: sleep 9999
    container_name: mcpshop-db
    networks: {default: {ipv4_address: 172.31.9.77}}
  web:
    image: busybox:1.37.0
    command: sleep 9999
    container_name: mcpshop-web
networks: {default: {ipam: {config: [{subnet: 172.31.9.0/24}]}}}
"""


async def test_a_projects_container_off_its_network_and_back(
    admin_client: Any,
    docker: Callable[[str], tuple[int, str]],
    script: Callable[[str], tuple[int, str]],
) -> None:
    """What the replies say of it: Docker forgets the service name and the fixed address, an
    ordinary build leaves the running container alone, and a cleaned project's makes it again."""
    client, db, net = admin_client[0], "mcpshop-db", "mcpshop_default"
    folder = "/volume1/testshare/mcpshop"
    compose = f"docker-compose -p mcpshop -f {folder}/docker-compose.yml"

    def shell(command: str) -> None:
        code, out = script(command)
        assert code == 0, out

    def found() -> bool:
        return docker("exec mcpshop-web ping -c 1 -W 2 db")[0] == 0

    shell(f"mkdir -p {folder} && cat > {folder}/docker-compose.yml <<'END'\n{_SHOP}END")
    try:
        shell(f"{compose} up -d")
        made = _inspect(docker, db)["Id"]
        assert found()
        reply = await change_container_network(client, db, net, "disconnect")
        lost = "won't bring back its other names there (db) or its fixed address 172.31.9.77."
        assert lost in reply, reply
        assert "part of project mcpshop: making the container again" in reply
        reply = await change_container_network(client, db, net, "connect")
        assert "Containers there don't find it as db, its service name." in reply, reply
        assert not found()
        shell(f"{compose} up -d")
        assert _inspect(docker, db)["Id"] == made and not found()
        shell(f"{compose} down && {compose} up -d")
        assert _inspect(docker, db)["Id"] != made and found()
    finally:
        script(f"{compose} down; rm -rf {folder}")


async def test_two_networks_of_one_name(
    admin_client: Any, script: Callable[[str], tuple[int, str]]
) -> None:
    name = "mcp-net-twin"
    params = {"name": f'"{name}"', "enable_ipv6": "false", "disable_masquerade": "false"}
    listed = f"docker network ls -q -f name={name}"
    try:
        for _ in range(10):  # until two are at one moment, as two calls of the tool could be
            both = (
                admin_client[0].request("SYNO.Docker.Network", "create", 1, params)
                for _ in range(2)
            )
            await asyncio.gather(*both, return_exceptions=True)
            if f"{name}: 2" in script(f"echo; echo {name}: $({listed} | wc -l)")[1]:
                break
            script(f"{listed} | xargs -r docker network rm")
        else:
            pytest.fail("DSM never made two")
        with pytest.raises(ToolError, match=f"2 networks named {name}. Nothing was deleted"):
            await delete_container_network(admin_client[0], name)
        # The advice: by its ID, and then the other goes as usual.
        code, text = script(f"docker network rm $({listed} | head -1)")
        assert code == 0, text
        assert f"Deleted network {name}." in await delete_container_network(admin_client[0], name)
    finally:
        script(f"docker network ls -q -f name={name} | xargs -r docker network rm")


async def test_a_container_is_edited(
    admin_client: Any,
    docker: Callable[[str], tuple[int, str]],
    dsm_version: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, name, new = admin_client[0], "mcp-edit", "mcp-edited"
    code, text = docker(
        f"run -d --name {name} --restart on-failure:3 --user 1000 -e A=b -p 18212:80 "
        "busybox:1.37.0 sleep 9999"
    )
    assert code == 0, text
    try:
        if dsm_version == "7.1":
            with pytest.raises(ToolError) as exc:
                await edit_container(client, name, Edit(new))
            assert "only a stopped container" in _error(exc)["message"]
            await control_container(client, name, "stop")
        text = await edit_container(client, name, Edit(new, "64MiB", "high", True))
        assert f"Name: {name} -> {new}" in text and "Memory limit: none -> 64 MiB" in text
        assert "restarts" not in text.lower(), "on-failure is left alone"
        now = _inspect(docker, new)
        host = now["HostConfig"]
        assert (host["Memory"], host["CpuShares"]) == (64 * 1024**2, 90)
        assert host["RestartPolicy"] == {"Name": "on-failure", "MaximumRetryCount": 3}
        assert now["Config"]["User"] == "1000" and "A=b" in now["Config"]["Env"]
        assert "80/tcp" in host["PortBindings"]
        assert "always" in await _policy(client, new)
        if dsm_version == "7.1":
            assert "64 MiB -> none" in await edit_container(client, new, Edit(memory_limit="0"))
        else:
            with pytest.raises(ToolError) as exc:
                await edit_container(client, new, Edit(memory_limit="0"))
            assert _error(exc)["param"] == "memory_limit"
        await edit_container(client, new, Edit(name))  # the name alone
        assert docker(f"create --name {new} busybox:1.37.0 true")[0] == 0
        before = _inspect(docker, name)["HostConfig"]
        with pytest.raises(ToolError) as exc:
            await edit_container(client, name, Edit(new, "128MiB"))
        assert _error(exc)["param"] == "new_name", exc.value
        assert "Nothing was changed" in _error(exc)["message"]
        assert _inspect(docker, name)["HostConfig"] == before
        find = ContainerCall.find

        async def too_early(call: ContainerCall, container: str) -> None:
            await find(call, container)
            call.names.clear()

        # As when the name is taken in between: DSM applies the rest, then refuses the name.
        monkeypatch.setattr(ContainerCall, "find", too_early)
        with pytest.raises(ToolError) as exc:
            await edit_container(client, name, Edit(new, "128MiB"))
        assert _error(exc)["param"] == "new_name", exc.value
        assert "-> 128 MiB" in _error(exc)["message"], exc.value
        assert _inspect(docker, name)["HostConfig"]["Memory"] == 128 * 1024**2
    finally:
        docker(f"rm -f {name} {new}")


async def _policy(client: Any, name: str) -> str:
    """Off, then on again, which DSM makes `always`."""
    assert "on-failure -> no" in await edit_container(client, name, Edit(auto_restart=False))
    return await edit_container(client, name, Edit(auto_restart=True))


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
        try:
            said = await pull_container_image(client, windows, "ltsc2022")
        except ToolError as e:
            assert "no matching manifest" in str(e), e
        else:
            pytest.fail(said)  # #1052: the reply says what DSM told of it
    finally:
        docker(f"rmi {image}:latest mcr.microsoft.com/windows/nanoserver:ltsc2022")


_OTHER = "vt-other:1"


def _make_other(docker: Callable[[str], tuple[int, str]]) -> None:
    """A second image, made on the NAS: a download can take longer than a test waits."""
    docker("rm -f vt-maker")
    assert docker("run --name vt-maker busybox:1.37.0 touch /other")[0] == 0
    assert docker(f"commit vt-maker {_OTHER}")[0] == 0
    assert docker("rm vt-maker")[0] == 0


async def test_images_deleted_exported_imported(
    admin_client: Any,
    docker: Callable[[str], tuple[int, str]],
    script: Callable[[str], tuple[int, str]],
) -> None:
    client, folder = admin_client[0], "/volume1/docker/vt-images"
    assert script(f"mkdir -p {folder} && echo junk > {folder}/junk.tar")[0] == 0
    assert docker("tag busybox:1.37.0 ghcr.io/vt/app:1.0")[0] == 0
    long = f"vt/{'a' * 200}:{'b' * 100}"  # too long for a file's name
    try:
        text = await export_container_image(client, "ghcr.io/vt/app:1.0", "/docker/vt-images")
        file = "/docker/vt-images/ghcr-io-vt-app(1-0).syno.tar"
        assert file in text, text
        text = await export_container_image(client, "ghcr.io/vt/app:1.0", "/docker/vt-images")
        assert "(1-0)-1.syno.tar" in text, text
        assert docker(f"tag busybox:1.37.0 {long}")[0] == 0
        with pytest.raises(ToolError) as exc:
            await export_container_image(client, long, "/docker/vt-images")
        assert "couldn't finish the export" in _error(exc)["message"], exc.value
        assert docker("tag busybox:1.37.0 localhost:5000/vt_a:1")[0] == 0
        text = await export_container_image(client, "localhost:5000/vt_a:1", "/docker/vt-images")
        assert text.endswith(": /docker/vt-images/localhost(5000-vt_a(1).syno.tar."), text
        text = await delete_container_image(client, "ghcr.io/vt/app:1.0")
        assert "still there as" in text and "busybox:1.37.0" in text, text
        text = await import_container_image(client, file)
        assert text == "Imported: ghcr.io/vt/app:1.0.", text
        assert "had its image already" in await import_container_image(client, file)
        # A name that's taken moves to the file's image.
        _make_other(docker)
        assert docker(f"tag {_OTHER} ghcr.io/vt/app:1.0")[0] == 0
        moved = await import_container_image(client, file)
        assert moved.startswith("Now the file's image") and "vt/app:1.0" in moved, moved
        for path in ("junk.tar", "gone.tar"):
            with pytest.raises(ToolError) as exc:
                await import_container_image(client, f"/docker/vt-images/{path}")
            assert _error(exc)["code"] == "not_found", exc.value
        with pytest.raises(ToolError) as exc:
            await export_container_image(client, "busybox:1.37.0", "/docker/vt-nofolder")
        assert _error(exc)["param"] == "folder", exc.value
        assert docker(f"create --name vt-uses {_OTHER} true")[0] == 0
        with pytest.raises(ToolError) as exc:
            await delete_container_image(client, _OTHER)
        assert "is used by vt-uses" in _error(exc)["message"], exc.value
        docker("rm vt-uses")
        # Made with another name of the image, which is gone since. The container's name is a new
        # one: DSM's list leaves out a name used again right away, for a moment.
        assert docker(f"tag {_OTHER} vt-alias:1")[0] == 0
        assert docker("create --name vt-second vt-alias:1 true")[0] == 0
        assert docker("rmi vt-alias:1")[0] == 0
        with pytest.raises(ToolError) as exc:
            await delete_container_image(client, _OTHER)
        assert "is used by vt-second" in _error(exc)["message"], exc.value
        docker("rm vt-second")
        text = await delete_container_image(client, _OTHER)
        assert text == f"Deleted {_OTHER}.", text
    finally:
        docker("rm -f vt-uses vt-second vt-maker")
        docker(f"rmi {_OTHER} vt-alias:1 ghcr.io/vt/app:1.0 localhost:5000/vt_a:1 {long}")
        script(f"rm -r {folder}")


# What DSM runs once a day to mark the images that have an update.
_CHECKER = "/var/packages/ContainerManager/target/tool/image_upgradable_checker"


async def test_an_image_updated_with_its_containers(
    admin_client: Any,
    dsm_version: str,
    docker: Callable[[str], tuple[int, str]],
    script: Callable[[str], tuple[int, str]],
) -> None:
    client, latest, name = admin_client[0], "busybox:latest", "vt-upd"
    if dsm_version == "7.1":
        with pytest.raises(ToolError) as exc:
            await update_container_image(client, latest)
        assert _error(exc)["code"] == "not_supported"
        return

    def image_of(container: str) -> str:
        found = script(f"echo; docker inspect -f '{{{{.Image}}}}' {container}")[1].split()
        return found[-1]

    async def refused(what: str) -> None:
        with pytest.raises(ToolError) as exc:
            await update_container_image(client, latest)
        said = _error(exc)["message"]
        assert what in said and "Nothing was changed" in said, said

    project = ""
    try:
        assert docker("pull -q busybox:1.36.0")[0] == 0
        assert docker(f"tag busybox:1.36.0 {latest}")[0] == 0
        kept = "--network host --restart always --privileged -e A=b -v /volume1/docker:/d:ro"
        assert docker(f"run -d --name vt-on {kept} {latest} sleep 9999")[0] == 0
        assert docker("create --name vt-off -m 64m -p 18095:80 busybox true")[0] == 0
        old = image_of("vt-on")
        assert "has found no update" in await update_container_image(client, latest)
        assert script(_CHECKER)[0] == 0
        # A project's container is refused, and gets the image by a download and a build.
        project = f"{name}-p"
        compose = f"services:\n  a:\n    image: {latest}\n    command: sleep 9999\n"
        compose += "    stop_grace_period: 1s\n"
        assert script(f"mkdir -p /volume1/testshare/{project}")[0] == 0
        await create_container_project(client, project, f"/testshare/{project}", compose)
        await refused(f"{project}-a-1 is part of project {project}")
        await pull_container_image(client, "busybox", "latest")
        await build_container_project(client, project)
        assert image_of(f"{project}-a-1") != old == image_of("vt-on")
        await delete_container_project(client, project)
        project = ""
        # Back to the older image, which the others were made from.
        assert docker(f"tag busybox:1.36.0 {latest}")[0] == 0
        assert script(_CHECKER)[0] == 0
        assert docker("network create vt-net")[0] == 0
        # DSM keeps the port of one it made on its list, started or not.
        held = Wanted(image="busybox:1.37.0", name="vt-held", ports=["18096:80"], start=False)
        await create_container(client, held)
        for options, what in (
            ("--network vt-net --link vt-on:db", "vt-odd would lose its links on its network"),
            ("--restart unless-stopped", "vt-odd would lose its restart rule"),
            ("-v /data", "vt-odd keeps data in a volume without a name (/data)"),
            ("--mac-address 02:42:ac:11:00:99", "vt-odd would lose its fixed MAC address"),
            ("--uts host", "vt-odd uses the NAS's own hostname"),
            ("--cpuset-mems 0", "DSM isn't known to keep (CpusetMems)"),
            ("-p 5001:80", "port 5001 of vt-odd for the NAS's own DSM"),
            ("-p 18095:80", "vt-off and vt-odd both use port 18095"),
            ("-p 18096:80", "port 18096 of vt-odd for vt-held, so vt-odd"),
        ):
            assert docker(f"create --name vt-odd {options} {latest} true")[0] == 0
            await refused(what)
            assert docker("rm -v vt-odd")[0] == 0
        await delete_container(client, "vt-held")  # by DSM, so its port goes off the list
        assert docker("run -d --name vt-pid --pid container:vt-on busybox:1.36.0 sleep 99")[0] == 0
        await refused("vt-pid shares vt-on's processes")
        docker("rm -f vt-pid")
        # An ordinary one on a user's network, with a port from a range; another links to it.
        run = f"--init --network vt-net -p 18100-18105:80 {latest} sleep 9999"
        assert docker(f"run -d --name vt-run {run}")[0] == 0
        links = "--network vt-net --link vt-run:db busybox:1.37.0 sleep 9999"
        assert docker(f"run -d --name vt-else {links}")[0] == 0
        assert docker("exec vt-else ping -c1 db")[0] == 0
        assert docker("create --name vt-off.syno.bak busybox:1.37.0 true")[0] == 0
        await refused("vt-off would be left stopped")
        docker("rm vt-off.syno.bak")
        # DSM keeps a file for the name of one Docker removed, with its ID. The tool's look at the
        # next one with that name sets it right, or the update would leave it behind. --init, so
        # that it stops at once: the update has to end within the call.
        once = Wanted(image="busybox:1.37.0", name="vt-again", start=False)
        await create_container(client, once)
        assert docker("rm vt-again")[0] == 0
        assert docker(f"run -d --init --name vt-again {latest} sleep 9999")[0] == 0
        text = await update_container_image(client, latest)
        assert text.startswith(f"Updated {latest} (now ") and "again from it: " in text, text
        assert image_of("vt-on") == image_of("vt-off") == image_of("vt-again") != old
        seen = await get_container(client, "vt-on")
        assert "always" in seen and "privileged" in seen and "host" in seen, seen
        assert docker("exec vt-on env")[1].count("A=b") == 1
        assert "picked a port of vt-run anew" in text, text
        assert "Its other tag went with it: busybox:1.36.0." in text, text
        assert docker("restart -t 1 vt-else")[0] == 0
        assert docker("exec vt-else ping -c1 db")[0] == 0
        assert "has found no update" in await update_container_image(client, latest)
    finally:
        if project:
            await delete_container_project(client, project)
        docker("rm -fv vt-on vt-off vt-odd vt-pid vt-run vt-else vt-held vt-again vt-off.syno.bak")
        docker("network rm vt-net")
        docker(f"rmi {latest} busybox:1.36.0")
        script(f"rm -r /volume1/testshare/{name}-p")


async def test_an_update_to_an_image_with_another_command(
    admin_client: Any,
    dsm_version: str,
    docker: Callable[[str], tuple[int, str]],
    script: Callable[[str], tuple[int, str]],
) -> None:
    """registry 2 starts with a settings file that registry 3 keeps elsewhere, so a container made
    from the first can't run on the second (QA r1 on #1062)."""
    if dsm_version == "7.1":
        pytest.skip("DSM 7.1's Docker can't update an image")
    client, latest = admin_client[0], "registry:latest"
    data = "-v vt-data:/var/lib/registry"  # in a volume without a name, it would be lost
    try:
        assert docker("pull -q registry:2")[0] == 0
        assert docker(f"tag registry:2 {latest}")[0] == 0
        assert docker("tag registry:2 vt-mine:1")[0] == 0  # so the old image stays, tags and all
        assert docker(f"run -d --name vt-cmd {data} {latest}")[0] == 0
        assert docker(f"create --name vt-own {data} {latest} /mine.yml")[0] == 0
        assert script(_CHECKER)[0] == 0
        try:
            said = await update_container_image(client, latest)
        except ToolError as e:  # once Docker has seen it stop
            said = str(e)
            assert "The old command is the likely reason vt-cmd isn't running" in said, said
        was, now = "/etc/docker/registry/config.yml", "/etc/distribution/config.yml"
        assert f"command ({was}), where the new image has {now}: vt-cmd." in said, said
        assert "other tag" not in said and "was deleted" not in said, said
        assert docker("image inspect registry:2 vt-mine:1")[0] == 0
        seen = script("echo; docker inspect -f '{{json .Config.Cmd}}' vt-cmd vt-own")[1]
        assert was in seen and "/mine.yml" in seen, seen
    finally:
        docker("rm -fv vt-cmd vt-own")
        docker("volume rm vt-data")
        docker(f"rmi {latest} registry:2 vt-mine:1")


async def test_unused_images_deleted(
    admin_client: Any,
    dsm_version: str,
    docker: Callable[[str], tuple[int, str]],
    script: Callable[[str], tuple[int, str]],
) -> None:
    client = admin_client[0]
    # The empty line first: sudo's prompt takes the first one with it.
    listed = "echo; docker images --format '{{.Repository}}:{{.Tag}}'"
    if dsm_version == "7.1":
        with pytest.raises(ToolError) as exc:
            await delete_unused_images(client)
        assert _error(exc)["code"] == "not_supported"
        return
    try:
        # The NAS's other images are kept by a container each.
        kept = script(listed)[1].split()
        assert "busybox:1.37.0" in kept, kept
        for n, image in enumerate(i for i in kept if "<none>" not in i):
            assert docker(f"create --name vt-keep{n} {image} true")[0] == 0
        _make_other(docker)
        assert docker(f"tag {_OTHER} vt-unused:1")[0] == 0
        text = await delete_unused_images(client)
        assert "vt-unused:1" in text and _OTHER in text, text
        assert "busybox:1.37.0" not in text, text
        assert "busybox:1.37.0" in script(listed)[1]
        assert "no unused image" in await delete_unused_images(client)
    finally:
        names = script("echo; docker ps -a --format '{{.Names}}'")[1].split()
        docker("rm -fv " + " ".join(n for n in names if n.startswith("vt-keep")))
        docker("rm -f vt-maker")
        docker(f"rmi {_OTHER} vt-unused:1")
