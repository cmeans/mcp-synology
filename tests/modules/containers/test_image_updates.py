"""Updating an image and its containers. What DSM does is as measured on vdsm 7.2.2, 7.3.2 and
7.4.1 (probes c36, c40 to c43, and c65 to c74, 2027-01-01 and 02)."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest

from mcp_synology.core import deadline
from mcp_synology.modules.containers import image_updates
from mcp_synology.modules.containers.image_updates import update_container_image
from tests.modules.containers.dsm import NEWER, PORTS, err, ok
from tests.modules.containers.test_image_changes import NEW, OLD, TASK, Images
from tests.virtual_clock import VirtualClock


@pytest.fixture(autouse=True)
async def clock(monkeypatch: pytest.MonkeyPatch) -> VirtualClock:
    virtual = VirtualClock(monkeypatch)
    virtual.patch_module(deadline)
    return virtual


# What Docker gives for a container with nothing set (7.4.1).
PLAIN_HOST: dict[str, Any] = {
    "AutoRemove": False,
    "Binds": None,
    "BlkioDeviceReadBps": [],
    "ConsoleSize": [0, 0],
    "CgroupnsMode": "host",
    "CpuShares": 0,
    "IpcMode": "private",
    "LogConfig": {"Type": "db", "Config": {}},
    "MaskedPaths": ["/proc/kcore"],
    "NanoCpus": 0,
    "NetworkMode": "default",
    "ReadonlyPaths": ["/proc/sys"],
    "RestartPolicy": {"Name": "no", "MaximumRetryCount": 0},
    "Runtime": "runc",
    "ShmSize": 67108864,
    "UTSMode": "",
    "VolumeDriver": "",
}
PLAIN_CONFIG: dict[str, Any] = {
    "Cmd": ["sleep", "9"],
    "Env": ["A=b"],
    "Hostname": "h",
    "Image": "app:latest",
    "Labels": {},
    "OnBuild": ["RUN x"],
    "WorkingDir": "/",
}


# A running container's connection to a network with IPv6, as captured on 7.4.1.
CONNECTION: dict[str, Any] = {
    "IPAMConfig": None,
    "Links": None,
    "Aliases": None,
    "NetworkID": "9" * 64,
    "EndpointID": "e" * 64,
    "Gateway": "172.31.77.1",
    "IPAddress": "172.31.77.2",
    "IPPrefixLen": 24,
    "IPv6Gateway": "fd00:77::1",
    "GlobalIPv6Address": "fd00:77::9",
    "GlobalIPv6PrefixLen": 64,
    "MacAddress": "02:42:ac:1f:4d:02",
    "DriverOpts": None,
}


def listed(name: str, port_id: str, *ports: str, protocol: str = "tcp") -> dict[str, Any]:
    """An entry of DSM's list of ports, as captured."""
    return {"name": name, "port_id": port_id, "dst_port": list(ports), "protocol": protocol}


def held(container: str, port: str, protocol: str = "tcp") -> dict[str, Any]:
    return listed(f"Docker({protocol.upper()})", f"{container}_{protocol}", port, protocol=protocol)


def opens(*ports: str, inside: str = "80/tcp") -> dict[str, Any]:
    bound = [{"HostIp": "", "HostPort": p} for p in ports]
    return {"HostConfig": {"PortBindings": {inside: bound}}}


class Updating(Images):
    """``Images``, whose ``app:latest`` DSM has marked; each container's settings are editable."""

    def __init__(self, version: str = "7.4.1") -> None:
        super().__init__(version)
        self.images[0]["upgradable"] = True
        self.details: dict[str, dict[str, Any]] = {}
        self.packaged = ""
        # How each image starts, by its ID.
        self.starts: dict[str, Any] = {i: {"entrypoint": [], "cmd": ["sh"]} for i in (OLD, NEW)}
        self.ports: Any = [
            listed("DSM (HTTPS)", "dms_https", "5001"),
            listed("FTP", "ftp", "21", "55536-55899"),
            listed("NFS", "nfs", "2049", protocol="all"),
        ]
        self.instead |= {
            "Container get": self._details,
            "Image get": lambda q: ok(self.starts[json.loads(q["identity"])]),
            "Image upgrade_start": self._keep("upgrade_start", ok({"task_id": TASK})),
            "Image upgrade_status": self._status,
            PORTS: lambda _: ok({"port_info": self.ports}),
        }

    def _details(self, query: dict[str, str]) -> Any:
        name = json.loads(query["name"])
        given = self.details.get(name, {})
        details = {
            "Id": name[0] * 64,
            **given,
            "HostConfig": PLAIN_HOST | given.get("HostConfig", {}),
            "Config": PLAIN_CONFIG | given.get("Config", {}),
        }
        return ok({"details": details, "profile": {"is_package": name == self.packaged}})

    def updates(self, *, leave: tuple[str, ...] = (), lose: tuple[str, ...] = ()) -> None:
        """The task's last step then does the update, but for these containers."""

        def done() -> Any:
            self.images[0] = {"repository": "app", "tags": ["latest"], "id": NEW}
            self.containers = [
                c if c["name"] in leave else c | {"ImageID": NEW}
                for c in self.containers
                if c["name"] not in lose
            ]
            return ok({"finished": None})

        self.steps = [ok({"finished": False, "state": "PULLING_IMAGE"}), done]

    async def refusal(self) -> str:
        """The error's text, after which nothing was changed."""
        error = await self.error(update_container_image, "app")
        assert "Nothing was changed" in error["message"] and self.sent == {}, error
        assert not error["retryable"]
        return str(error["message"])


@pytest.mark.parametrize("version", NEWER)
async def test_an_update(version: str) -> None:
    nas = Updating(version)
    nas.updates()
    text = await nas.run(update_container_image, "app:latest")
    assert text.startswith(f"Updated app:latest (now {'b' * 12}). Made again from it: one, two.")
    assert "keep what the old image set, such as its command" in text and text.endswith(
        "The old image was deleted."
    )
    assert nas.sent["upgrade_start"] == {"repository": "app"}
    nas = Updating(version)
    nas.containers = []
    nas.images += [
        {"repository": "app", "tags": ["1"], "id": OLD},
        {"repository": "mine", "tags": ["keep"], "id": OLD},
    ]
    nas.updates()
    text = await nas.run(update_container_image, "app")
    assert text == f"Updated app:latest (now {'b' * 12}). No container uses it."
    assert not [q for q in nas.seen if q["method"] == "get"]  # no note, so nothing to read for it


@pytest.mark.parametrize(
    "details",
    [
        {"HostConfig": {"NetworkMode": "host", "Privileged": True}},
        {"HostConfig": {"RestartPolicy": {"Name": "always"}, "Devices": [{"PathOnHost": "/d"}]}},
        {"HostConfig": {"Memory": 64, "MemorySwap": 128, "CpuShares": 10}},
        {"HostConfig": {"IpcMode": "host", "PidMode": "host"}},
        {"Mounts": [{"Type": "volume", "Name": "named"}, {"Type": "bind", "Name": ""}]},
        {
            "NetworkSettings": {
                "Networks": {
                    "n": {
                        # Its own ID, and the one it had before an earlier update.
                        "Aliases": ["two", "h", "d" * 12, "0123456789ab"],
                        "IPAMConfig": {"IPv4Address": "172.30.0.9", "IPv6Address": "fd00::9"},
                    }
                }
            }
        },
        {"NetworkSettings": {"Networks": {"n": {"Aliases": None, "IPAMConfig": None}}}},
        {"NetworkSettings": {"Networks": {"bridge": CONNECTION}}},
    ],
)
async def test_settings_dsm_keeps(details: dict[str, Any]) -> None:
    nas = Updating()
    nas.details["two"] = details
    nas.updates()
    assert "Updated" in await nas.run(update_container_image, "app")


@pytest.mark.parametrize(
    ("details", "reason"),
    [
        ({"HostConfig": {"AutoRemove": True}}, "two is set up to be removed"),
        (
            {"Mounts": [{"Type": "volume", "Name": "d" * 64, "Destination": "/data"}]},
            "two keeps data in a volume without a name (/data)",
        ),
        ({"NetworkSettings": {"Networks": {"a": {}, "b": {}}}}, "two is on more than one network"),
        ({"HostConfig": {"RestartPolicy": {"Name": "unless-stopped"}}}, "restart rule (unless-"),
        ({"HostConfig": {"RestartPolicy": {"Name": "on-failure"}}}, "restart rule (on-failure)"),
        ({"HostConfig": {"Links": ["/a:/two/b"]}}, "two is linked to other containers (1)"),
        ({"State": {"Paused": True}}, "two is paused, and would run again"),
        ({"Config": {"Labels": {"com.docker.compose.project": "p"}}}, "two is part of project p"),
        (
            {"NetworkSettings": {"Networks": {"n": {"Aliases": ["db", "two", "h"]}}}},
            "other names on its network (db)",
        ),
        ({"Config": {"MacAddress": "02:42:ac:11:00:99"}}, "two would lose its fixed MAC address"),
        ({"HostConfig": {"UTSMode": "host"}}, "two uses the NAS's own hostname"),
        ({"HostConfig": {"Memory": 64, "MemorySwap": -1}}, "two would get another swap limit"),
        ({"HostConfig": {"Memory": 64, "MemorySwap": 80}}, "two would get another swap limit"),
        # Never measured, so never assumed.
        ({"HostConfig": {"NanoCpus": 5, "CpuQuota": 1}}, "known to keep (CpuQuota, NanoCpus)"),
        ({"Config": {"NetworkDisabled": True}}, "known to keep (NetworkDisabled)"),
        ({"HostConfig": {"BlkioWeight": 300, "PidsLimit": 9}}, "keep (BlkioWeight, PidsLimit)"),
        ({"HostConfig": {"SomethingNew": "x"}}, "known to keep (SomethingNew)"),
        (
            {"NetworkSettings": {"Networks": {"n": {"IPAMConfig": {"LinkLocalIPs": ["1"]}}}}},
            "known to keep (LinkLocalIPs)",
        ),
        ({"NetworkSettings": {"Networks": {"n": {"DriverOpts": {"a": "b"}}}}}, "(DriverOpts)"),
        (
            {"NetworkSettings": {"Networks": {"n": {"Links": ["db:database"]}}}},
            "links on its network (db:database)",
        ),
        (
            {"NetworkSettings": {"Networks": {"n": {"New": 1, "GwPriority": 1}}}},
            "(GwPriority, New)",
        ),
        ({"HostConfig": {"PidMode": "container:zz"}}, "(another container's processes)"),
    ],
)
async def test_an_update_that_would_lose_something(details: dict[str, Any], reason: str) -> None:
    nas = Updating()
    nas.details["two"] = details
    said = await nas.refusal()
    assert reason in said and "and one " not in said and "; one " not in said


async def test_a_projects_container_is_refused_for_that_alone() -> None:
    nas = Updating()
    nas.details["two"] = {
        "Config": {"Labels": {"com.docker.compose.project": "p"}},
        "HostConfig": {"RestartPolicy": {"Name": "unless-stopped"}, "PidMode": "container:zz"},
        "NetworkSettings": {"Networks": {"n": {"Aliases": ["web"], "Links": ["db:x"]}}},
    }
    nas.containers[1]["image"] = "app:1"
    assert (await nas.refusal()).endswith(
        "again, and two is part of project p, and would lose its name there. Nothing was changed."
    )


@pytest.mark.parametrize("name", ["child", "two"])
@pytest.mark.parametrize("whose", ["o" * 64, "one"])
async def test_others_an_update_would_hurt(name: str, whose: str) -> None:
    nas = Updating()
    nas.containers.append({"name": "child", "image": "x:1", "ImageID": "other"})
    for mode, what in (("Network", "network"), ("Pid", "processes"), ("Ipc", "memory (IPC)")):
        nas.details[name] = {"HostConfig": {f"{mode}Mode": f"container:{whose}"}}
        assert f"{name} shares one's {what}, and would stop working" in await nas.refusal()


async def test_others_linked_to_it_or_odd_by_themselves() -> None:
    nas = Updating()
    nas.containers.append({"name": "child", "image": "x:1", "ImageID": "other"})
    nas.details["child"] = {"HostConfig": {"Links": ["/one:/child/db"]}}
    assert "child is linked to one, and couldn't start again" in await nas.refusal()
    nas.details["child"] = {
        "HostConfig": {"Links": ["/y:/child/db"], "PidMode": "container:y", "NanoCpus": 5}
    }
    nas.updates()
    assert "Updated" in await nas.run(update_container_image, "app")


async def test_a_packages_container() -> None:
    nas = Updating()
    nas.packaged = "two"
    assert "two belongs to a DSM package" in await nas.refusal()


@pytest.mark.parametrize(
    ("image", "follows"),
    [
        ("app", True),
        ("docker.io/library/app:latest", True),
        ("app:1.0", False),
        ("a" * 12, False),
        ("ghcr.io/app:latest", False),
    ],
)
async def test_containers_made_under_another_name(image: str, follows: bool) -> None:
    nas = Updating()
    nas.containers[1]["image"] = image
    nas.images.append({"repository": "app", "tags": ["1.0"], "id": OLD})
    if not follows:
        assert f"two was made from {image}, and would stay on the old" in await nas.refusal()
        return
    nas.updates()
    assert "one, two" in await nas.run(update_container_image, "app:latest")


async def test_one_that_cant_be_read() -> None:
    nas = Updating()
    nas.containers.append({"name": "child", "image": "x:1", "ImageID": "other"})
    answer: Any = err(1202)

    def get(query: dict[str, str]) -> Any:
        return answer if json.loads(query["name"]) in gone else nas._details(query)

    gone = ["child"]
    nas.instead["Container get"] = get
    assert "child couldn't be read" in await nas.refusal()
    answer = httpx.ReadTimeout("")
    assert "child couldn't be read" in await nas.refusal()
    answer, gone = err(1301), ["child", "two"]  # deleted since the list was read
    nas.updates(lose=("two",))
    assert "again from it: one. " in await nas.run(update_container_image, "app")


async def test_one_dsm_leaves_out_of_its_list_at_first(clock: VirtualClock) -> None:
    nas = Updating()
    nas.details["two"] = {"HostConfig": {"AutoRemove": True}}
    started = clock.now()

    def listed(_: dict[str, str]) -> Any:
        late = clock.now() - started > 0.3
        return ok({"containers": nas.containers[: 2 if late else 1]})

    nas.instead["Container list"] = listed
    assert "two is set up to be removed" in await nas.refusal()


async def test_an_update_that_failed() -> None:
    nas = Updating()
    error = await nas.error(update_container_image, "app")
    assert "app:latest is still the same image, and DSM doesn't say why" in error["message"]
    nas = Updating()
    nas.updates(leave=("two",), lose=("one",))
    message = (await nas.error(update_container_image, "app"))["message"]
    assert message.endswith("still on the old image: two; gone: one.")
    nas = Updating()
    nas.steps = [lambda: nas.images.pop(0) and ok({"finished": None})]
    message = (await nas.error(update_container_image, "app"))["message"]
    assert "lists no app:latest now" in message
    nas = Updating()
    nas.instead["Image upgrade_start"] = err(117)
    assert "117" in (await nas.error(update_container_image, "app"))["message"]


async def test_one_dsm_leaves_out_of_its_list_afterward(clock: VirtualClock) -> None:
    nas = Updating()
    nas.updates()
    update = nas.steps[-1]
    done: list[float] = []

    def then() -> Any:
        reply = update()
        done.append(clock.now())
        return reply

    def listed(_: dict[str, str]) -> Any:
        early = done and clock.now() - done[0] < 0.3
        return ok({"containers": nas.containers[: 1 if early else 2]})

    nas.steps[-1], nas.instead["Container list"] = then, listed
    assert "again from it: one, two." in await nas.run(update_container_image, "app")


@pytest.mark.parametrize(
    "host",
    [
        {"PublishAllPorts": True},
        {"PortBindings": {"80/tcp": [{"HostIp": "", "HostPort": ""}]}},
        {"PortBindings": {"80/tcp": [{"HostPort": "8080"}], "81/tcp": [{"HostPort": "0"}]}},
        {"PortBindings": {"80/tcp": [{"HostPort": "8000-8010"}]}},
    ],
)
async def test_a_port_docker_picks_is_named(host: dict[str, Any]) -> None:
    nas = Updating()
    fixed, picked = opens("9090"), {"HostConfig": {"PublishAllPorts": True}}
    nas.containers.append(nas.made("three", "running"))
    nas.details = {"one": {"HostConfig": host}, "two": picked, "three": fixed}
    nas.updates()
    text = await nas.run(update_container_image, "app")
    assert "picked a port of one anew" in text  # two isn't running, so it has none yet
    nas = Updating()
    nas.details["one"] = {"HostConfig": host | {"NetworkMode": "host"}}
    nas.updates()
    assert "picked a port" not in await nas.run(update_container_image, "app")
    nas = Updating()
    nas.details["one"] = {"HostConfig": host}
    nas.updates(leave=("one",))
    error = await nas.error(update_container_image, "app")
    assert "picked a port" not in error["message"]


async def test_the_advice_fits_what_stands_in_the_way() -> None:
    def advice(error: dict[str, Any]) -> tuple[bool, ...]:
        words = ("Package Center", "build_container_project", "DSM's copy", "press Update")
        assert "auto_restart" not in error["suggestion"]
        return tuple(w in error["suggestion"] for w in words)

    nas = Updating()
    nas.packaged = "two"
    nas.details["two"] = {"HostConfig": {"AutoRemove": True}}
    assert advice(await nas.error(update_container_image, "app")) == (True, False, False, False)
    nas.details["one"] = {"Config": {"Labels": {"com.docker.compose.project": "p"}}}
    assert advice(await nas.error(update_container_image, "app")) == (True, True, False, False)
    nas.packaged = ""
    assert advice(await nas.error(update_container_image, "app")) == (False, True, False, True)


@pytest.mark.parametrize("rule", ["unless-stopped", "on-failure"])
async def test_a_restart_rule_can_be_changed_first(rule: str) -> None:
    nas = Updating()
    nas.details["one"] = {"HostConfig": {"RestartPolicy": {"Name": rule}}}
    error = await nas.error(update_container_image, "app")
    assert "auto_restart false and then true" in error["suggestion"]
    assert "press Update" not in error["suggestion"]


async def test_the_old_images_other_tag_goes_with_it() -> None:
    nas = Updating()
    nas.images[0]["tags"] = ["latest", "1"]
    nas.updates()
    text = await nas.run(update_container_image, "app")
    assert "old image was deleted. Its other tag went with it: app:1. pull_co" in text


@pytest.mark.parametrize(
    ("tags", "elsewhere", "warned"),
    [(["1"], False, True), (["1", "1.0"], False, False), (["1"], True, False), ([], True, False)],
)
async def test_a_slow_update_names_the_tag_that_may_go(
    tags: list[str], elsewhere: bool, warned: bool
) -> None:
    nas = Updating()
    nas.images[0]["tags"] = ["latest", *tags]
    if elsewhere:
        nas.images.append({"repository": "mine", "tags": ["keep"], "id": OLD})
    nas.steps = [ok({"finished": False})]
    text = await nas.run(update_container_image, "app")
    assert ("other tag may go too: app:1. When the user asks" in text) is warned
    assert ("may go too" in text) is warned


# mariadb 10.5's and traefik 1.7's, and the ones their images have now (QA r1 on #1062).
MARIADB = (["docker-entrypoint.sh"], ["mysqld"]), (["docker-entrypoint.sh"], ["mariadbd"])
TRAEFIK = (["/traefik"], []), (["/entrypoint.sh"], ["traefik"])


@pytest.mark.parametrize(
    ("old", "new", "said"),
    [
        (*MARIADB, "(mysqld), where the new image has mariadbd: one, two."),
        (*TRAEFIK, "(/traefik), where the new image has /entrypoint.sh: one, two."),
        (([], ["a", "1"]), ([], ["a", "2"]), "(a), where the new image has a with other arg"),
        ((["a"], ["b"]), (["a"], []), "(b), where the new image has none: one, two."),
        (
            (["a"], ["-p=pw1"]),
            (["a"], ["--p=pw1"]),
            "(options), where the new image has other options: o",
        ),
        ((["a"], ["-p=pw1"]), (["a"], ["serve"]), "(options), where the new image has serve: one"),
        ((["a"], ["serve"]), (["a"], ["-p=pw1"]), "(serve), where the new image has options: one"),
        ((["a"], ["-p=pw1"]), (["a"], []), "(options), where the new image has none: one, two."),
        # With an entry point, a container doesn't get a command the new image has added.
        ((["a"], []), (["a"], ["serve"]), "(none), where the new image has serve: one, two."),
        ((["a"], ["b"]), (["c"], ["d"]), "(a), where the new image has c: one, two."),
    ],
)
async def test_an_old_command_on_a_new_image(old: Any, new: Any, said: str) -> None:
    def start(image: str, parts: Any) -> None:
        nas.starts[image] = {"entrypoint": parts[0] or None, "cmd": parts[1] or None}

    nas = Updating()
    start(OLD, old)
    start(NEW, new)
    inherited = {"Config": {"Entrypoint": old[0] or None, "Cmd": old[1] or None}}
    nas.details = {"one": inherited, "two": inherited}
    nas.updates()
    text = await nas.run(update_container_image, "app")
    assert "keep what the old image set, such as its command" in text and said in text, text
    assert "pw1" not in text

    nas = Updating()
    start(OLD, old)
    start(NEW, new)
    own = {"Config": {"Entrypoint": ["/mine"], "Cmd": old[1] or None}}
    nas.details = {"one": inherited, "two": own if old[0] else {"Config": {"Cmd": ["mine"]}}}
    nas.containers[1]["State"] = {"Status": "running"}
    nas.updates()
    update = nas.steps[-1]

    def stops() -> Any:
        reply = update()
        for container in nas.containers:
            container["State"] = {"Status": "exited"}
        return reply

    nas.steps[-1] = stops
    error = await nas.error(update_container_image, "app")
    assert (
        "not running any more: one, two." in error["message"]
        and ": one. One may" in error["message"]
    )
    assert "likely reason one isn't running" in error["suggestion"]


async def test_what_the_old_image_left_empty_is_the_new_ones() -> None:
    nas = Updating()  # nginx 1.17 had no entry point, and its containers get the new one
    nas.starts = {OLD: {"cmd": ["nginx"]}, NEW: {"entrypoint": ["/e.sh"], "cmd": ["nginx"]}}
    nas.details = {n: {"Config": {"Entrypoint": None, "Cmd": ["nginx"]}} for n in ("one", "two")}
    nas.updates()
    assert "Still with the old" not in await nas.run(update_container_image, "app")


async def test_a_command_of_the_users_own_isnt_named() -> None:
    nas = Updating()
    nas.starts[NEW] = {"entrypoint": [], "cmd": ["ash"]}  # both have `sleep 9`
    nas.updates()
    assert "Still with the old" not in await nas.run(update_container_image, "app")


@pytest.mark.parametrize("which", [OLD, NEW])
@pytest.mark.parametrize("answer", [err(117), err(102), httpx.ReadTimeout("")])
async def test_an_image_whose_command_isnt_read(which: str, answer: Any) -> None:
    nas = Updating()
    nas.updates()
    nas.instead["Image get"] = lambda q: answer if which in q["identity"] else ok({})
    nas.packages(ContainerManager="stop")  # asked after a 102
    text = await nas.run(update_container_image, "app")
    assert text.startswith("Updated app") and "another command couldn't be read" in text


async def test_an_image_read_that_hangs_leaves_time_for_the_update(
    clock: VirtualClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    ask = image_updates.raw_ask

    async def hangs(client: Any, operation: str, api: str, method: str, params: Any) -> Any:
        if (api, method) == (image_updates.IMAGE, "get"):
            await asyncio.sleep(60)
        return await ask(client, operation, api, method, params)

    monkeypatch.setattr(image_updates, "raw_ask", hangs)
    nas = Updating()
    nas.updates()
    nas.steps = [ok({"finished": False})] * 10 + nas.steps
    started = clock.now()
    text = await nas.run(update_container_image, "app")
    assert text.startswith("Updated app") and "another command couldn't be read" in text
    assert 20 < clock.now() - started < deadline.CALL_DEADLINE


@pytest.mark.parametrize("first", [True, False])
async def test_one_only_one_look_at_the_list_has(first: bool) -> None:
    nas = Updating()
    nas.details["two"] = {"HostConfig": {"AutoRemove": True}}
    looks: list[int] = []

    def listed(_: dict[str, str]) -> Any:
        looks.append(1)
        return ok({"containers": nas.containers[: 2 if (len(looks) == 1) is first else 1]})

    nas.instead["Container list"] = listed
    assert "two is set up to be removed" in await nas.refusal()


async def test_a_link_between_two_of_them_is_said_once() -> None:
    nas = Updating()
    nas.details["two"] = {"HostConfig": {"Links": ["/one:/two/db"]}}
    said = await nas.refusal()
    assert "two is linked to other containers (1)" in said and said.count("linked") == 1


async def test_what_an_update_leaves_behind() -> None:
    bak = {"name": "one.syno.bak", "image": "x:1", "ImageID": "other"}
    nas = Updating()
    nas.containers.append(bak)
    error = await nas.error(update_container_image, "app")
    assert "is still there, so one would be left stopped" in error["message"]
    assert "delete_container" in error["suggestion"] and "press Update" not in error["suggestion"]
    nas.instead["Container get"] = lambda q: (
        err(1301) if "bak" in q["name"] else nas._details(q)  # deleted since the list was read
    )
    nas.updates()
    assert (await nas.run(update_container_image, "app")).startswith("Updated app:latest")
    nas = Updating()
    nas.updates()
    nas.containers.append(bak | {"name": "another.syno.bak"})
    assert (await nas.run(update_container_image, "app")).startswith("Updated app:latest")
    nas = Updating()
    nas.updates()
    update = nas.steps[-1]

    def leaves() -> Any:
        reply = update()
        nas.containers[0]["State"] = {"Status": "exited"}
        nas.containers.append(bak)
        return reply

    nas.steps[-1] = leaves
    message = (await nas.error(update_container_image, "app"))["message"]
    assert "not running any more: one; DSM's copy from before the update" in message
    assert "still there: one.syno.bak. Made again from it: one, two." in message


async def test_nothing_to_update() -> None:
    nas = Updating()
    nas.images[0]["upgradable"] = False
    text = await nas.run(update_container_image, "app")
    assert "has found no update for app:latest" in text and "It looks once a day." in text
    nas.images.append({"repository": "ghcr.io/a/b", "tags": ["latest"], "id": NEW})
    text = await nas.run(update_container_image, "ghcr.io/a/b")
    assert "It isn't known to look for images from ghcr.io." in text
    error = await nas.error(update_container_image, "free:1")
    assert "only updates images with the tag latest, not free:1" in error["message"]
    nas = Updating("7.1")
    error = await nas.error(update_container_image, "app")
    assert error["code"] == "not_supported" and nas.seen == []


async def test_an_update_that_outlasts_the_call(clock: VirtualClock) -> None:
    started = clock.now()
    nas = Updating()
    nas.steps = [ok({"finished": False})]
    text = await nas.run(update_container_image, "app")
    assert "still updating app:latest" in text and "again: one, two. It goes on" in text
    assert "other tag" not in text
    assert "keep the old image's command" in text and "list_containers whether they run" in text
    # 10 s are kept for the last reads. Half a second more, as a sum of seconds isn't exact.
    assert 30 < clock.now() - started < deadline.CALL_DEADLINE - 9.5


@pytest.mark.parametrize(
    ("answer", "code"),
    [
        (err(117), ""),
        (err(119), "unavailable"),
        (err(1202), "unavailable"),
        (err(102), "unavailable"),  # the package stopped
        (httpx.ReadTimeout(""), "timeout"),
        (502, "unavailable"),
    ],
)
async def test_a_task_that_cant_be_followed(answer: Any, code: str) -> None:
    nas = Updating()
    nas.updates()
    nas.steps[-1]()  # the update itself worked
    nas.images[0], nas.containers = (
        {"repository": "app", "tags": ["latest"], "id": OLD, "upgradable": True},
        [nas.made("one", "running")],
    )
    nas.instead["Image upgrade_status"] = answer
    nas.packages(ContainerManager="stop")  # asked about only after a 102
    error = await nas.error(update_container_image, "app")
    if not code:
        assert "still the same image" in error["message"]
        return
    assert "DSM accepted it, but app:latest couldn't be read afterward" in error["message"]
    assert error["code"] == code and not error["retryable"]


async def test_the_containers_cant_be_read_afterward() -> None:
    nas = Updating()
    nas.updates()
    update = nas.steps[-1]

    def then_silent() -> Any:
        reply = update()
        nas.instead["Container list"] = httpx.ReadTimeout("")
        return reply

    nas.steps[-1] = then_silent
    message = (await nas.error(update_container_image, "app"))["message"]
    assert "was updated, but its containers couldn't be read afterward" in message


@pytest.mark.parametrize(
    ("details", "said", "stopped"),
    [
        (opens("5001"), "port 5001 of one for the NAS's own DSM (HTTPS), so one", False),
        (opens("55600"), "port 55600 of one for the NAS's own FTP (Files)", False),
        (opens("2049", inside="80/udp"), "port 2049 of one for the NAS's own NFS", False),
        (opens("81", "5001"), "has port 5001 of one", False),
        (opens("18080-18090"), "port 18080-18090 of one for free, so one", True),
        (opens("7000"), "for old, a container that's gone or has another name now", False),
        (opens(*map(str, range(55601, 55608))), "55604, 55605 and 2 more of one for", False),
    ],
)
async def test_a_port_dsm_has_on_its_list(
    details: dict[str, Any], said: str, stopped: bool
) -> None:
    nas = Updating()
    nas.containers.append(nas.made("free", "exited", "sha256:" + "c" * 64))
    nas.ports += [held("free", "18085"), held("old", "7000"), held("free", "18099", "udp")]
    nas.ports[1]["desc"] = "Files"
    nas.details["one"] = details
    error = await nas.error(update_container_image, "app")
    assert said in error["message"] and "would be left stopped" in error["message"], error
    assert nas.sent == {} and "another port" in error["suggestion"]
    assert ("delete_container" in error["suggestion"]) is stopped
    assert "press Update" not in error["suggestion"]


async def test_ports_that_dont_stop_an_update() -> None:
    nas = Updating()
    nas.ports += [held("one", "8080"), held("free", "18099", "udp"), held("x", "odd")]
    nas.ports += [held("two", "53", "udp"), listed("New", "new") | {"dst_port": None}]
    nas.details = {
        "one": opens("8080", "18099", "5002", "0", ""),  # its own, another protocol's, free ones
        "two": {
            "HostConfig": {
                "PortBindings": {
                    "53/udp": [{"HostPort": "53"}],
                    "80/udp": [{"HostPort": "8080"}],
                    "81/tcp": [{"HostPort": "0"}],  # Docker picks one's and two's
                }
            }
        },
    }
    nas.updates()
    assert (await nas.run(update_container_image, "app")).startswith("Updated app:latest")


async def test_two_containers_with_one_port() -> None:
    nas = Updating()
    nas.ports.append(held("two", "8080"))  # only said once
    nas.details = {"one": opens("8080", "8080"), "two": opens("8000-8100")}  # on two addresses
    assert (await nas.refusal()).endswith(
        "again, and one and two both use port 8080, so DSM would make only one again. Nothing was "
        "changed."
    )
    nas.details["two"] = opens("9090")  # DSM's list still has its older port
    assert "has port 8080 of one for two, so one" in await nas.refusal()
    nas.details["two"] = opens("8080") | {"Config": {"Labels": {"com.docker.compose.project": "p"}}}
    assert "both use" not in (said := await nas.refusal()) and "port 8080 of one for two" in said
    nas.packaged, nas.details["two"] = "two", opens("8080")
    assert "both use" not in await nas.refusal()


@pytest.mark.parametrize(
    "failure",
    [err(100), httpx.ConnectError("no route")]
    + [ok(d) for d in ({}, [], {"port_info": None}, {"port_info": []}, {"port_info": {"a": 1}})],
)
async def test_dsms_list_of_ports_not_read(failure: Any) -> None:
    nas = Updating()
    nas.instead[PORTS] = failure
    nas.details["one"] = opens("8080")
    assert "list of the ports in use couldn't be read" in await nas.refusal()
    nas.details = {}  # no ports, so it isn't asked
    nas.updates()
    assert (await nas.run(update_container_image, "app")).startswith("Updated app:latest")
