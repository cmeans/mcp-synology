"""list_containers, get_container, networks and projects against the vdsm captures."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from mcp_synology.modules.containers.containers import get_container, list_containers
from mcp_synology.modules.containers.networks import list_container_networks
from mcp_synology.modules.containers.projects import (
    get_container_project,
    list_container_projects,
)
from tests.modules.containers.dsm import NEWER, PACKAGES, VERSIONS, Nas, err, ok


def row(text: str, name: str) -> list[str]:
    """The cells of the table row that starts with ``name``."""
    rows = [[c.strip() for c in line.split("  ") if c.strip()] for line in text.splitlines()]
    return next(r for r in rows if len(r) > 1 and r[0] == name)


def field(text: str, name: str) -> str:
    line = next(x for x in text.splitlines() if x.startswith(f"  {name}:"))
    return line.partition(":")[2].strip()


@pytest.mark.parametrize("version", VERSIONS)
async def test_the_list(version: str) -> None:
    text = await Nas(version).run(list_containers)
    count = 5 if version == "7.1" else 7
    assert text.startswith(f"{count} containers: ")
    # DSM itself calls a paused container stopped.
    assert row(text, "idle")[2] == "paused"
    assert row(text, "job")[2:4] == ["exited (code 3)", "Exited (3) " + row(text, "job")[3][11:]]
    assert row(text, "loop")[2] == "restarting (last exit code 7)"
    assert row(text, "web")[4:6] == ["0.0%", "4.2 MiB"]
    assert row(text, "job")[4:6] == ["—", "—"]
    if version != "7.1":
        assert row(text, "shop-a-1")[-1] == "shop"
    assert ("Project" in text) == (version != "7.1")


async def test_show_narrows_the_list() -> None:
    nas = Nas()
    text = await nas.run(list_containers, "running")
    assert "web" in text and "idle" not in text and text.startswith("7 containers: 3 running")
    text = await nas.run(list_containers, "not_running")
    assert "idle" in text and "loop" in text and "web" not in text
    nas.reply("Container list")["containers"][:] = [nas.container("job")]
    assert (await nas.run(list_containers, "running")).endswith("None is running.")


async def test_no_containers() -> None:
    nas = Nas()
    nas.reply("Container list")["containers"].clear()
    assert await nas.run(list_containers) == "There are no containers on this NAS."


async def test_the_list_without_cpu_and_memory() -> None:
    nas = Nas()
    nas.instead["Container.Resource get"] = err(117)
    text = await nas.run(list_containers)
    assert "CPU and memory couldn't be read" in text and row(text, "web")[4] == "—"


@pytest.mark.parametrize("version", VERSIONS)
async def test_one_container(version: str) -> None:
    text = await Nas(version).run(get_container, "web")
    assert field(text, "State") == "running"
    assert field(text, "Restart policy") == "unless-stopped"
    assert "127.0.0.1:18053 to the container's 53/udp (from the NAS itself only)" in text
    assert "18080 to the container's 80/tcp" in text
    assert field(text, "Networks") == "backend (10.77.0.2)"
    assert field(text, "Memory limit") == "64 MiB"
    assert field(text, "Privileges") == "added capabilities NET_ADMIN; devices /dev/null"
    assert row(text, "/writable/site") == ["/writable/site", "/site", "read only"]
    assert row(text, "volume appdata") == ["volume appdata", "/data", "read and write"]
    assert "sleep" in text and "9999" not in text


@pytest.mark.parametrize("version", VERSIONS)
async def test_no_secret_is_shown(version: str) -> None:
    """Values of variables and labels, and arguments: the captures hold one of each."""
    nas = Nas(version)
    captured = json.dumps(nas.calls)
    assert "hunter2" in captured and "secretlabel" in captured and "hunter3" in captured
    text = await nas.run(get_container, "web")
    assert "DB_PASSWORD" in text and field(text, "Labels") == "team"
    if version != "7.1":
        assert "hunter4" in captured
        text += await nas.run(get_container_project, "shop") + await nas.run(list_containers)
    for secret in ("hunter", "secretlabel", "--password"):
        assert secret not in text


async def test_a_privileged_container_on_the_nas_network() -> None:
    text = await Nas().run(get_container, "idle")
    assert field(text, "Privileges") == "privileged (full control of the NAS)"
    assert "any port the container opens is open on the NAS" in text


async def test_a_stopped_container() -> None:
    nas = Nas()
    text = await nas.run(get_container, "job")
    assert field(text, "State") == "exited (code 3)" and "UTC" in field(text, "Last stopped")
    assert "Processes" not in text
    assert "Container get_process" not in [f"{q['api'][12:]} {q['method']}" for q in nas.seen]


async def test_what_docker_says_of_a_container() -> None:
    """Fields no capture has: their names are Docker's own."""
    nas = Nas()
    details = nas.reply("Container get", name="web")["details"]
    host = details["HostConfig"]
    details["State"] |= {"Health": {"Status": "unhealthy"}, "Error": "bad mount"}
    host |= {"NanoCpus": 1_500_000_000, "PidMode": "host"}
    host["RestartPolicy"] = {"Name": "on-failure", "MaximumRetryCount": 3}
    host["PortBindings"] = {"80/tcp": [{"HostIp": "", "HostPort": ""}], "81/tcp": None}
    details["NetworkSettings"]["Ports"] = {"80/tcp": [{"HostIp": "::", "HostPort": "49153"}]}
    nas.reply("Container get", name="web")["profile"]["is_package"] = True
    text = await nas.run(get_container, "web")
    assert field(text, "State") == "running, unhealthy"
    assert field(text, "Docker's error") == "bad mount"
    assert field(text, "CPU limit") == "1.5 CPUs"
    assert field(text, "Restart policy") == "on-failure, at most 3 times"
    assert field(text, "Ports") == "49153 to the container's 80/tcp"
    assert field(text, "Privileges").endswith("the NAS's processes")
    assert field(text, "Made by a DSM package") == "yes"
    details["State"] |= {"Status": "exited", "ExitCode": 137, "OOMKilled": True}
    assert "Docker stopped a program" in field(
        await nas.run(get_container, "web"), "Ran out of memory"
    )


# The edited fields below, up to "reads that may fail", have the shapes Docker gave on the four
# vdsm versions (probes c8 to c10, 2026-12-30), combined here.


@pytest.mark.parametrize(
    "path",
    [
        "myapp --password hunter9",
        'my"app --password hunter9',
        'sh "a"\n--password hunter9',
        "myapp\n--password=hunter9",
        "myapp\t--password hunter9",
        "myapp\u00a0--password\u200bhunter9",
        "myapp\u2028--password=hunter9",
        "myapp\x0b--password=hunter9",
        "myapp\U000e0041--password=hunter9",
    ],
)
async def test_a_start_error_doesnt_show_the_command(path: str) -> None:
    nas = Nas()
    details = nas.reply("Container get", name="job")["details"]
    # Docker gives `executable file not found` for a name and `stat` for a path; both at once here.
    error = f"exec: {json.dumps(path)}: stat {path}: no such file or directory: unknown"
    details |= {"Path": path, "State": {"Status": "created", "ExitCode": 127, "Error": error}}
    text = await nas.run(get_container, "job")
    assert "no such file" in field(text, "Docker's error") and field(text, "State") == "created"
    assert "hunter9" not in text


@pytest.mark.parametrize("path", ["", " ", "nosuch", "nosuch ", " nosuch"])
async def test_a_start_error_without_arguments_is_shown_whole(path: str) -> None:
    nas = Nas()
    details = nas.reply("Container get", name="job")["details"]
    error = f'exec: "{path}": executable file not found in $PATH: unknown'
    details |= {"Path": path, "State": {"Status": "created", "ExitCode": 127, "Error": error}}
    assert field(await nas.run(get_container, "job"), "Docker's error") == error


_MOUNT = (
    "error while mounting volume '/volume1/@docker/volumes/v/_data': failed to mount local volume: "
    "mount //127.0.0.1/x:/volume1/@docker/volumes/v/_data, data: "
)


@pytest.mark.parametrize(
    "options",
    [
        "addr=127.0.0.1,password=hunter3",
        "username=joe,password=hun: hunter=3,vers=3.0",
        "user=joe%hunter5,pass=hunter4",
        "password=a\nhunter3",
    ],
)
async def test_a_mount_error_doesnt_show_its_options(options: str) -> None:
    nas = Nas()
    details = nas.reply("Container get", name="job")["details"]
    details["State"]["Error"] = f"{_MOUNT}{options}: permission denied"
    text = await nas.run(get_container, "job")
    assert field(text, "Docker's error") == f"{_MOUNT}(hidden): permission denied"
    details["State"]["Error"] = f"{_MOUNT}{options}"  # cut short
    assert "hunter" not in await nas.run(get_container, "job")


async def test_labels_and_health_that_say_nothing() -> None:
    nas = Nas()
    details = nas.reply("Container get", name="web")["details"]
    details["State"]["Health"] = {"Status": "none"}
    details["Config"]["Labels"] = {"com.docker.compose.version": "2", "mine": "x"}
    text = await nas.run(get_container, "web")
    assert field(text, "State") == "running" and field(text, "Labels") == "mine"


_PICKED = "a port Docker picks at each start, to the container's 80/tcp"
_LIVE = [{"HostIp": "0.0.0.0", "HostPort": "32768"}, {"HostIp": "::", "HostPort": "32768"}]
_OPEN = "32768 to the container's 80/tcp"
_BOTH = f"{_PICKED}; 18099 to the container's 81/tcp"
_LOOP = "[::1]:18081 to the container's 81/tcp (from the NAS itself only)"
_BOUND = [{"HostIp": "", "HostPort": "18099"}]


@pytest.mark.parametrize(
    ("status", "every", "bindings", "live", "mode", "text"),
    [
        ("running", True, {}, {"80/tcp": _LIVE, "81/tcp": None}, "", _OPEN),
        ("running", False, {"80/tcp": [{"HostPort": "0"}]}, {"80/tcp": _LIVE}, "", _OPEN),
        # A macvlan network publishes nothing.
        ("running", True, {}, {}, "lan", "none open on the NAS"),
        ("running", False, {"80/tcp": _BOUND}, {}, "none", "none open on the NAS"),
        ("exited", False, {"80/tcp": _BOUND}, {}, "none", "none open on the NAS"),
        ("exited", False, {"80/tcp": _BOUND}, {}, "", "18099 to the container's 80/tcp"),
        ("exited", False, {}, {}, "", "none open on the NAS"),
        ("exited", False, {"80/tcp": [{"HostPort": "0"}]}, {}, "", _PICKED),
        ("exited", True, {}, {}, "", _PICKED),
        ("running", False, {}, {"81/tcp": [{"HostIp": "::1", "HostPort": "18081"}]}, "", _LOOP),
        ("restarting", True, {"80/tcp": _BOUND}, {}, "", "18099 to the container's 80/tcp"),
        ("restarting", True, {"81/tcp": _BOUND}, {}, "", _BOTH),
        ("paused", True, {}, {}, "lan", "none open on the NAS"),
        ("paused", True, {}, {"80/tcp": _LIVE}, "", _OPEN),
    ],
)  # fmt: skip
async def test_ports(
    status: str, every: bool, bindings: Any, live: Any, mode: str, text: str
) -> None:
    nas = Nas()
    details = nas.reply("Container get", name="web")["details"]
    details["State"] |= {"Status": status}
    details["HostConfig"] |= {"PublishAllPorts": every, "PortBindings": bindings}
    details["HostConfig"]["NetworkMode"] = mode or "default"
    details["Config"]["ExposedPorts"] = {"80/tcp": {}}
    details["NetworkSettings"]["Ports"] = live
    assert field(await nas.run(get_container, "web"), "Ports") == text


async def test_a_range_of_ports_is_cut() -> None:
    nas = Nas()
    details = nas.reply("Container get", name="web")["details"]
    details["NetworkSettings"]["Ports"] = {
        f"{n}/udp": [{"HostIp": "", "HostPort": str(n)}] for n in range(10_000, 20_001)
    }
    text = field(await nas.run(get_container, "web"), "Ports")
    assert text.count("to the container's") == 50 and text.endswith("; and 9951 more")


async def test_another_containers_network() -> None:
    nas = Nas()
    details = nas.reply("Container get", name="job")["details"]
    details["NetworkSettings"] |= {"Ports": {}, "Networks": {}}
    details["HostConfig"]["NetworkMode"] = f"container:{nas.container('web')['id']}"
    text = await nas.run(get_container, "job")
    assert field(text, "Ports") == field(text, "Networks")
    assert field(text, "Ports") == "web's: it shares that container's network"
    details["HostConfig"]["NetworkMode"] = "container:" + "9" * 64  # it's been removed
    assert field(await nas.run(get_container, "job"), "Ports").startswith("9" * 12 + "'s")


async def test_confinement_turned_off() -> None:
    nas = Nas()
    host = nas.reply("Container get", name="job")["details"]["HostConfig"]
    host["SecurityOpt"] = ["no-new-privileges", "label=disable"]
    assert field(await nas.run(get_container, "job"), "Privileges") == "none added"
    host["SecurityOpt"] += ["seccomp=unconfined", "apparmor=unconfined"]
    text = field(await nas.run(get_container, "job"), "Privileges")
    assert text.endswith("(seccomp=unconfined, apparmor=unconfined)")


async def test_a_paused_container_and_a_socket() -> None:
    nas = Nas()
    details = nas.reply("Container get", name="idle")["details"]
    sock = "/var/run/docker.sock"
    details["Mounts"] = [{"Type": "bind", "Source": sock, "Destination": sock, "RW": True}]
    text = await nas.run(get_container, "idle")
    assert field(text, "State") == "paused" and "0001" not in text and "Last stopped" not in text
    assert row(text, sock) == [sock, sock, "read and write"]


# --- reads that may fail -----------------------------------------------------------


async def test_a_timeout_leaves_a_note() -> None:
    nas = Nas()
    for call in ("Container.Resource get", "Container get_process", "Project log"):
        nas.instead[call] = httpx.ReadTimeout("")
    text = await nas.run(list_containers)
    assert "couldn't be read (ReadTimeout)" in text and row(text, "web")
    assert "processes couldn't be read (ReadTimeout)" in await nas.run(get_container, "web")
    assert "couldn't be read (ReadTimeout)" in await nas.run(get_container_project, "shop")


async def test_a_container_whose_processes_cant_be_read() -> None:
    nas = Nas()
    nas.instead["Container get_process"] = err(1301)
    text = await nas.run(get_container, "web")
    assert "Its processes couldn't be read" in text and "Folders and volumes" in text


async def test_how_a_container_is_named() -> None:
    nas = Nas()
    full = nas.container("web")["id"]
    for name in ("web", " web ", "WEB", full, full[:12], full[:12].upper()):
        assert (await nas.run(get_container, name)).startswith("web\n")
    assert (await nas.error(get_container, f"sha256:{full[:11]}"))["code"] == "not_found"
    error = await nas.error(get_container, full[:11])
    assert error["code"] == "not_found" and "web" in error["valid"]
    # A name in another case that two containers have names neither.
    nas.container("job")["name"] = "Web"
    assert (await nas.run(get_container, "web")).startswith("web\n")
    assert (await nas.error(get_container, "WEB"))["code"] == "not_found"
    assert (await nas.error(get_container, " "))["code"] == "invalid_parameter"


# --- the package and the account ---------------------------------------------------


async def test_docker_that_doesnt_answer_yet() -> None:
    """What the lists answer in the first seconds of the package's start (probe c11)."""
    nas = Nas()
    nas.instead["Container list"] = err(1202)
    error = await nas.error(list_containers)
    assert error["code"] == "unavailable" and error["retryable"] is True


async def test_an_ordinary_account() -> None:
    nas = Nas()
    nas.instead["Container list"] = err(105)
    error = await nas.error(list_containers)
    assert error["code"] == "permission_denied" and "administrator" in error["suggestion"]


@pytest.mark.parametrize(
    ("packages", "code", "text", "retryable"),
    [
        ({"ContainerManager": "stop"}, "unavailable", "Container Manager isn't running", False),
        ({"Docker": "stop"}, "unavailable", "Docker isn't running", False),
        ({"Docker": "starting"}, "unavailable", "Docker is still starting", True),
        ({"ContainerManager": "running"}, "unavailable", "didn't offer what this needs", False),
        ({"SynologyPhotos": "running"}, "api_not_found", "isn't installed", False),
    ],
)
@pytest.mark.parametrize("listed", [True, False])
async def test_the_package_isnt_there_to_use(
    packages: dict[str, str], code: str, text: str, retryable: bool, listed: bool
) -> None:
    nas = Nas()
    nas.packages(**packages)
    if listed:
        nas.instead["Container list"] = err(102)
    else:
        nas.apis = {PACKAGES: nas.apis[PACKAGES]}
    error = await nas.error(list_containers)
    assert error["code"] == code and text in error["message"]
    assert error["retryable"] is retryable
    stopped = "isn't running" in text
    assert ("just started, try again" in error["suggestion"]) is stopped


async def test_the_package_state_cant_be_read() -> None:
    nas = Nas()
    nas.instead = {"Container list": err(102), PACKAGES: err(117)}
    assert (await nas.error(list_containers))["code"] == "dsm_error"


async def test_another_error_is_dsms_own() -> None:
    nas = Nas()
    nas.instead["Network list"] = err(114)
    assert "List container networks failed" in (await nas.error(list_container_networks))["message"]


# --- networks and projects ---------------------------------------------------------


@pytest.mark.parametrize("version", VERSIONS)
async def test_networks(version: str) -> None:
    text = await Nas(version).run(list_container_networks)
    assert row(text, "backend") == ["backend", "bridge", "10.77.0.0/24", "—", "web"]
    assert row(text, "host") == ["host", "host", "—", "—", "idle"]


async def test_no_networks() -> None:
    nas = Nas()
    nas.reply("Network list")["network"].clear()
    assert "no container networks" in await nas.run(list_container_networks)


@pytest.mark.parametrize("version", NEWER)
async def test_projects(version: str) -> None:
    nas = Nas(version)
    text = await nas.run(list_container_projects)
    assert row(text, "shop") == ["shop", "partly running", "2", "/writable/shop"]
    text = await nas.run(get_container_project, "Shop")
    assert field(text, "Compose file") == "/volume1/writable/shop/compose.yaml"
    assert row(text, "shop-b-1") == ["shop-b-1", "b", "busybox:1.37.0", "exited (code 1)"]
    assert "\n  Container shop-a-1  Started\n" in text
    assert "compose file's text isn't shown" in text


async def test_no_projects() -> None:
    nas = Nas()
    nas.instead["Project list"] = ok({})
    assert "no container projects" in await nas.run(list_container_projects)
    error = await nas.error(get_container_project, "shop")
    assert error["code"] == "not_found" and error["suggestion"] == "The NAS has no projects."


@pytest.mark.parametrize("tool", [list_container_projects, get_container_project])
async def test_dsm_71_has_no_projects(tool: Any) -> None:
    arguments = () if tool is list_container_projects else ("shop",)
    nas = Nas("7.1")
    error = await nas.error(tool, *arguments)
    assert error["code"] == "not_supported" and "DSM 7.2" in error["suggestion"]
    assert not nas.seen


async def test_a_project_never_built_and_a_long_log() -> None:
    nas = Nas()
    project = nas.reply("Project get")
    project |= {"containers": [], "status": "CREATED"}
    nas.instead["Project log"] = ok("\n".join(f"step {i}" for i in range(50)))
    text = await nas.run(get_container_project, "shop")
    assert "It has no containers." in text and field(text, "Status").startswith("created")
    assert "the last 40 lines" in text and "  step 10\n" in text and "step 9\n" not in text
    for options in ("pass=hunter4", "user=CORP\\nancy,pass=hunter4", "pass=a\nhunter4,uid=1"):
        nas.instead["Project log"] = ok(f"up: 1\n{_MOUNT}{options}: permission denied\ndone: 2")
        text = await nas.run(get_container_project, "shop")
        assert "hunter4" not in text and "  up: 1\n" in text
        assert "(hidden): permission denied\n  done: 2" in text
    nas.instead["Project log"] = ok(f"{_MOUNT}pass=hunter4")  # cut short
    assert "hunter4" not in await nas.run(get_container_project, "shop")
    nas.instead["Project log"] = ok("x, data: 1\nmount y\nz, data: 2")
    assert "  x, data: 1\n  mount y\n  z, data: 2" in await nas.run(get_container_project, "shop")
    nas.instead["Project log"] = err(2104)
    assert "couldn't be read" in await nas.run(get_container_project, "shop")


async def test_a_failed_connection_is_the_servers_to_explain() -> None:
    nas = Nas()
    nas.instead["Container list"] = httpx.ConnectError("x")
    with pytest.raises(httpx.ConnectError):
        await nas.run(list_containers)
