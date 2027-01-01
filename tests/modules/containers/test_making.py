"""create_container and edit_container. What DSM answers is as on the four vdsm versions
(probes c18 to c22, 2026-12-31)."""

from __future__ import annotations

import json
import logging
import shlex
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from pydantic import ValidationError

from mcp_synology.core import deadline
from mcp_synology.modules.containers import ContainersSettings
from mcp_synology.modules.containers.making import (
    Edit,
    Wanted,
    create_container,
    edit_container,
)
from tests.modules.containers.dsm import FILES, VERSIONS, Nas, err, ok
from tests.modules.containers.test_control import refused
from tests.virtual_clock import VirtualClock

if TYPE_CHECKING:
    from collections.abc import Callable

IMAGE = "busybox:1.37.0"
MIB = 1024**2


@pytest.fixture(autouse=True)
async def _clock(monkeypatch: pytest.MonkeyPatch) -> None:
    VirtualClock(monkeypatch).patch_module(deadline)


def wanted(**settings: Any) -> Wanted:
    return Wanted(**{"image": IMAGE, "name": "new", **settings})


class Maker(Nas):
    """A NAS that makes what it's sent, as DSM does: ``drop`` leaves out folders it can't map,
    and still says success. ``state``: the program's, once it's started."""

    def __init__(self, version: str = "7.4.1", state: dict[str, Any] | None = None) -> None:
        super().__init__(version)
        self.state = state or {"Status": "running", "ExitCode": 0}
        self.made: dict[str, Any] | None = None
        self.profile: dict[str, Any] = {}
        self.instant = ""
        self.drop: tuple[str, ...] = ()
        self.words: int | None = None  # how much of the command it keeps
        self.spoil: Callable[[dict[str, Any]], object] = lambda made: None
        self.folders = ["/docker/app", "/docker/two"]
        self.instead |= {
            "Container create": self.create,
            "Container get": lambda _: (
                ok({"details": self.made, "profile": {}}) if self.made else err(117)
            ),
            "Container start": self.start,
            FILES: self.look,
        }

    def look(self, query: dict[str, str]) -> Any:
        path = json.loads(query["path"])
        found = path in self.folders
        return ok({"files": [{"path": path, **({"isdir": True} if found else {"code": 408})}]})

    def create(self, query: dict[str, str]) -> Any:
        self.profile, self.instant = json.loads(query["profile"]), query["is_run_instantly"]
        p = self.profile
        words = shlex.split(p["cmd"])[: self.words] or ["sh"]
        mounts = [
            {
                "Type": "bind" if "host_volume_file" in v else "volume",
                "Name": v.get("host_absolute_path"),
                "Destination": v["mount_point"],
                "RW": v["type"] == "rw",
            }
            for v in p["volume_bindings"]
            if v["mount_point"] not in self.drop
        ]
        ports: dict[str, Any] = {}
        for b in p["port_bindings"]:
            inside = f"{b['container_port']}/{b['type']}"
            ports.setdefault(inside, []).append({"HostIp": "", "HostPort": str(b["host_port"])})
        self.made = {
            "Path": words[0],
            "Config": {"Cmd": words, "Env": [f"{e['key']}=x" for e in p["env_variables"]]},
            "HostConfig": {"PortBindings": ports},
            "Mounts": mounts,
            "State": {"Status": "created", "ExitCode": 0},
        }
        self.spoil(self.made)
        return ok({"services": None})

    def start(self, _: dict[str, str]) -> Any:
        assert self.made is not None
        self.made["State"] = self.state
        return ok({"start_dependent_container": False})

    @property
    def methods(self) -> list[str]:
        return [s["method"] for s in self.seen]


@pytest.mark.parametrize("version", VERSIONS)
async def test_a_container_is_made_then_read_then_started(version: str) -> None:
    nas = Maker(version)
    text = await nas.run(
        create_container,
        wanted(
            ports=["18080:80", "53:5353/udp"],
            volumes=["/docker/app:/config", "/docker/two/:/two:ro", "appdata:/data"],
            environment=["PASSWORD=hunter2=x", "EMPTY="],
            command=["sh", "-c", "echo $A  'b'; sleep 99"],
            memory_limit="512MiB",
            cpu_priority="high",
            auto_restart=True,
        ),
    )
    assert text == f"Created new from {IMAGE} and started it: running."
    assert nas.instant == "false"
    assert nas.methods[-4:] == ["create", "get", "start", "get"]
    assert nas.posted == ["create"]
    p = nas.profile
    assert (p["name"], p["image"]) == ("new", IMAGE)
    # Every argument in quotes: DSM 7.1 refuses a bare `=`, `$` or `;`.
    assert p["cmd"] == """'sh' '-c' 'echo $A  '"'"'b'"'"'; sleep 99'"""
    assert "cmd_v2" not in p, "with it DSM 7.2 and later split inside quotes"
    assert p["port_bindings"] == [
        {"host_port": 18080, "container_port": 80, "type": "tcp"},
        {"host_port": 53, "container_port": 5353, "type": "udp"},
    ]
    assert p["volume_bindings"] == [
        {"host_volume_file": "/docker/app", "mount_point": "/config", "type": "rw"},
        {"host_volume_file": "/docker/two", "mount_point": "/two", "type": "ro"},
        {"host_absolute_path": "appdata", "mount_point": "/data", "type": "rw"},
    ]
    assert p["env_variables"] == [
        {"key": "PASSWORD", "value": "hunter2=x"},
        {"key": "EMPTY", "value": ""},
    ]
    assert (p["memory_limit"], p["cpu_priority"]) == (512 * MIB, 90)
    assert p["enable_restart_policy"] is True
    assert (p["privileged"], p["CapAdd"]) == (False, [])
    assert p["network"] == [{"driver": "bridge", "name": "bridge"}]
    assert p["network_mode"] == "default"
    assert (p["use_host_network"], p["enable_publish_all_ports"]) == (False, False)


async def test_a_password_is_neither_logged_nor_shown(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    text = await Maker().run(create_container, wanted(environment=["PASSWORD=hunter2"]))
    error = await Maker().error(create_container, wanted(environment=["PASSWORD hunter2"]))
    shown = text + json.dumps(error) + caplog.text
    assert "create" in caplog.text
    assert "hunter2" not in shown
    assert error["value"] == "entry 1"


async def test_it_can_be_left_stopped() -> None:
    nas = Maker()
    text = await nas.run(create_container, wanted(start=False))
    assert text == f"Created new from {IMAGE}. It isn't started: control_container starts it."
    assert "start" not in nas.methods


async def test_a_program_that_ends_at_once_shows() -> None:
    nas = Maker(state={"Status": "exited", "ExitCode": 1})
    text = await nas.run(create_container, wanted())
    assert "started it, but its program doesn't keep running: exited (code 1)" in text


@pytest.mark.parametrize(
    ("network", "sent"),
    [
        ("host", {"network": [], "network_mode": "host", "use_host_network": True}),
        ("none", {"network": [], "network_mode": "none", "use_host_network": False}),
    ],
)
async def test_the_nas_network_and_none(network: str, sent: dict[str, Any]) -> None:
    nas = Maker()
    await nas.run(create_container, wanted(network=network))
    assert {k: nas.profile[k] for k in sent} == sent
    error = await nas.error(create_container, wanted(network=network, ports=["80:80"]))
    assert error["param"] == "ports"


async def test_a_network_of_the_users() -> None:
    nas = Maker()
    nas.reply("Network list")["network"].append({"name": "mine", "driver": "bridge"})
    await nas.run(create_container, wanted(network="mine"))
    assert nas.profile["network"] == [{"driver": "bridge", "name": "mine"}]
    assert nas.profile["network_mode"] == "mine"
    error = await nas.error(create_container, wanted(network="gone"))
    assert (error["code"], error["param"]) == ("not_found", "network")
    assert "mine" in error["valid"]


@pytest.mark.parametrize(
    ("settings", "param"),
    [
        ({"name": "my app"}, "name"),
        ({"name": "x"}, "name"),
        ({"name": "-x1"}, "name"),
        ({"name": "ünï"}, "name"),
        ({"name": "new\n"}, "image"),  # the break is taken off, so the next check is reached
        ({"ports": ["80"]}, "ports"),
        ({"ports": ["70000:80"]}, "ports"),
        ({"ports": ["0:80"]}, "ports"),
        ({"ports": ["65536:80"]}, "ports"),
        ({"ports": ["80:65536"]}, "ports"),
        ({"ports": ["80:80/sctp"]}, "ports"),
        ({"ports": ["8081:80", "8082:80"]}, "ports"),  # DSM keeps the last
        ({"ports": ["8080:80", "8080:81/tcp"]}, "ports"),
        ({"volumes": ["/docker/app"]}, "volumes"),
        ({"volumes": ["/docker/app:config"]}, "volumes"),
        ({"volumes": ["/docker/app:/"]}, "volumes"),
        ({"volumes": ["/docker/app:/a/.."]}, "volumes"),
        ({"volumes": ["/docker/app:/c:rx"]}, "volumes"),
        ({"volumes": ["/docker/../etc:/c"]}, "volumes"),
        ({"volumes": ["./app:/c"]}, "volumes"),
        ({"volumes": ["app/data:/c"]}, "volumes"),
        ({"environment": ["A"]}, "environment"),
        ({"environment": ["=1"]}, "environment"),
        ({"environment": ["A B=1"]}, "environment"),
        ({"environment": ["A=1", "A=2"]}, "environment"),
        ({"environment": ["A=1\x002"]}, "environment"),
        ({"memory_limit": "1MiB"}, "memory_limit"),
        ({"memory_limit": "lots"}, "memory_limit"),
        ({"memory_limit": "0.5B"}, "memory_limit"),  # no limit, were it rounded
        ({"memory_limit": "9" * 400 + "MiB"}, "memory_limit"),
        ({"image": "  "}, "image"),
    ],
)
async def test_a_bad_setting_is_refused_before_anything_is_made(
    settings: dict[str, Any], param: str
) -> None:
    nas = Maker()
    if param == "image":
        settings = {"image": "", **settings}
    error = await nas.error(create_container, wanted(**settings))
    assert (error["code"], error["param"]) == ("invalid_parameter", param)
    assert error["retryable"] is False
    assert "create" not in nas.methods


async def test_a_port_for_tcp_and_udp() -> None:
    nas = Maker()
    await nas.run(create_container, wanted(ports=["53:65535", "53:65535/udp"]))
    assert [p["type"] for p in nas.profile["port_bindings"]] == ["tcp", "udp"]


async def test_a_path_on_a_volume_names_the_shared_folder() -> None:
    """DSM leaves such a folder out without a word."""
    error = await Maker().error(create_container, wanted(volumes=["/volume1/docker/app:/c"]))
    assert error["suggestion"].endswith("probably /docker/app.")


@pytest.mark.parametrize("folder", ["/home", "/home/app", "/Home/app"])
async def test_the_users_own_home_folder(folder: str) -> None:
    """File Station finds it, and DSM leaves it out of the container."""
    nas = Maker()
    nas.folders.append(folder)
    error = await nas.error(create_container, wanted(volumes=[f"{folder}:/c"]))
    assert "/homes/<user name>/" in error["suggestion"]
    assert "create" not in nas.methods
    nas.folders.append("/homes/ann/app")
    await nas.run(create_container, wanted(volumes=["/homes/ann/app:/c"]))


@pytest.mark.parametrize("inside", ["/a//b", "//a/b/", "/a/./b", "/x/../a/b"])
async def test_a_path_in_the_container_is_written_as_docker_does(inside: str) -> None:
    nas = Maker()
    await nas.run(create_container, wanted(volumes=[f"/docker/app:{inside}"]))
    assert nas.profile["volume_bindings"][0]["mount_point"] == "/a/b"


async def test_a_folder_dsm_doesnt_find() -> None:
    nas = Maker()
    error = await nas.error(create_container, wanted(volumes=["/docker/gone:/c"]))
    assert (error["code"], error["value"]) == ("not_found", "/docker/gone")
    assert "create" not in nas.methods


async def test_an_untagged_image_goes_by_its_id() -> None:
    """DSM 7.1 lists those."""
    nas = Maker("7.1")
    images = nas.reply("Image list")
    image = images["images"][0]
    image |= {"repository": "<none>", "tags": ["<none>"]}
    nas.instead["Image list"] = ok(images)
    await nas.run(create_container, wanted(image=image["id"]))
    assert nas.profile["image"] == image["id"]


async def test_an_image_the_nas_doesnt_have() -> None:
    error = await Maker().error(create_container, wanted(image="postgres:16"))
    assert error["code"] == "not_found"
    assert IMAGE in error["valid"]
    assert "pull_container_image" in error["suggestion"]


async def test_a_folder_dsm_left_out_keeps_it_from_starting() -> None:
    nas = Maker()
    nas.drop = ("/b",)
    error = await nas.error(create_container, wanted(volumes=["/docker/app:/a", "/docker/two:/b"]))
    assert "created but not started, since DSM left out /docker/two at /b" in error["message"]
    assert "start" not in nas.methods


def _mounts(**change: Any) -> Callable[[dict[str, Any]], object]:
    return lambda made: made["Mounts"][0].update(change)


@pytest.mark.parametrize(
    ("spoil", "words"),
    [
        (_mounts(RW=False), "/docker/app at /config"),
        # The image's own volume at that path, when DSM leaves the folder out.
        (_mounts(Type="volume", Name="a" * 64), "/docker/app at /config"),
        (lambda made: made["Mounts"][1].update(Name="a" * 64), "appdata at /data"),
        (lambda made: made["HostConfig"].update(PortBindings={}), "port 18080"),
        (lambda made: made["Config"].update(Env=["PATH=/bin"]), "variable PASSWORD"),
    ],
)
async def test_what_dsm_left_out_is_named(
    spoil: Callable[[dict[str, Any]], object], words: str
) -> None:
    nas = Maker()
    nas.spoil = spoil
    settings = wanted(
        ports=["18080:80"],
        volumes=["/docker/app:/config", "appdata:/data"],
        environment=["PASSWORD=hunter2"],
    )
    error = await nas.error(create_container, settings)
    assert f"created but not started, since DSM left out {words}." in error["message"]
    assert "start" not in nas.methods


@pytest.mark.parametrize("value", ["true", 1, None])
def test_only_true_allows_it(value: Any) -> None:
    with pytest.raises(ValidationError):
        ContainersSettings(allow_create=value)


async def test_a_share_named_like_a_volume() -> None:
    nas = Maker()
    nas.folders = ["/volumes/app", "/volume_backup"]
    volumes = ["/volumes/app:/a", "/volume_backup:/b"]
    assert "started it" in await nas.run(create_container, wanted(volumes=volumes))


async def test_a_start_never_sent_says_it_was_created() -> None:
    nas = Maker()
    nas.instead["Container start"] = httpx.ConnectError("refused")
    error = await nas.error(create_container, wanted())
    assert "new was created (don't create it again), but its start failed" in error["message"]
    assert "It isn't started." in error["message"]
    assert error["retryable"] is False


@pytest.mark.parametrize(
    ("reads", "words"),
    [(0, "but not started, and the check of it failed"), (1, "and started, but the check of it")],
)
async def test_a_failed_look_says_how_far_it_got(reads: int, words: str) -> None:
    nas = Maker()
    answers = [*[nas.instead["Container get"]] * reads, httpx.ReadTimeout("")]

    def look(query: dict[str, str]) -> Any:
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer(query)

    nas.instead["Container get"] = look
    error = await nas.error(create_container, wanted())
    assert f"new was created (don't create it again) {words}" in error["message"]
    assert ("start" in nas.methods) is bool(reads)


async def test_a_command_cut_short_keeps_it_from_starting() -> None:
    nas = Maker()
    nas.words = 1
    error = await nas.error(create_container, wanted(command=["sleep", "99"]))
    assert "DSM left out part of the command" in error["message"]


@pytest.mark.parametrize(
    ("answer", "code", "param", "words"),
    [
        (
            {"success": False, "error": {"code": 1000, "errors": {"errors": "new"}}},
            "invalid_parameter",
            "name",
            "already a container named new",
        ),
        (
            {"success": False, "error": {"code": 1303, "errors": {"errors": "5000"}}},
            "invalid_parameter",
            "ports",
            "port 5000 is already used",
        ),
        (err(1401), "not_found", None, "isn't on the NAS any more"),
        (refused(1004, "Duplicate mount point: /d"), "unavailable", None, "Duplicate mount point"),
    ],
)
async def test_what_dsm_refuses(answer: Any, code: str, param: str | None, words: str) -> None:
    nas = Maker()
    nas.instead["Container create"] = answer
    error = await nas.error(create_container, wanted())
    assert (error["code"], error.get("param")) == (code, param)
    assert words in error["message"]


async def test_a_start_that_fails_says_it_was_created() -> None:
    nas = Maker()
    nas.instead["Container start"] = refused(1004, 'exec: "x": executable file not found in $PATH')
    error = await nas.error(create_container, wanted())
    assert "again), but its start failed: Docker refused: exec" in error["message"]
    assert error["message"].endswith("new is now: created.")


async def test_no_answer_to_a_create_isnt_tried_again() -> None:
    nas = Maker()
    nas.instead["Container create"] = httpx.ReadTimeout("")
    error = await nas.error(create_container, wanted())
    assert (error["code"], error["retryable"]) == ("timeout", False)
    assert nas.methods.count("create") == 1


class Editor(Nas):
    """``web``, changed as DSM does: ``keeps`` are the settings it says success of and leaves."""

    def __init__(self, version: str = "7.4.1", status: str = "exited", **host: Any) -> None:
        super().__init__(version)
        self.whole = self.reply("Container get", name="web")
        self.details = self.whole["details"]
        self.details["State"] |= {"Status": status, "ExitCode": 0}
        policy = {"Name": "no", "MaximumRetryCount": 0}
        self.details["HostConfig"] |= {
            "Memory": 0,
            "CpuShares": 0,
            "RestartPolicy": policy,
            **host,
        }
        self.sent: dict[str, str] = {}
        self.profile: dict[str, Any] = {}
        self.keeps = False
        self.name = "web"
        names = [c["name"] for c in self.reply("Container list")["containers"]]
        self.others = [n for n in names if n != "web"]
        self.instead |= {
            "Container set": self.change,
            "Container get": lambda q: (
                ok(self.whole) if json.loads(q["name"]) == self.name else err(117)
            ),
        }

    def change(self, query: dict[str, str]) -> Any:
        self.sent, self.profile = query, json.loads(query["profile"])
        self.name = json.loads(query["edit_name"])
        host = self.details["HostConfig"]
        if not self.keeps:
            host["Memory"] = self.profile.get("memory_limit", host["Memory"])
            host["CpuShares"] = self.profile.get("cpu_priority", host["CpuShares"])
            if "enable_restart_policy" in self.profile:
                on = self.profile["enable_restart_policy"]
                host["RestartPolicy"] = {"Name": "always" if on else "no"}
        return ok({"task_id": "legendsareborninmarch"})


@pytest.mark.parametrize("version", VERSIONS)
async def test_an_edit_sends_only_what_changes(version: str) -> None:
    nas = Editor(version)
    text = await nas.run(edit_container, "web", Edit("site", "1GiB", "low", True))
    assert text.splitlines() == [
        "Changed site, which is exited (code 0).",
        "Name: web -> site",
        "Memory limit: none -> 1 GiB",
        "CPU priority: Docker's default -> low",
        "Restarts by itself: no -> always",
    ]
    assert nas.profile == {
        "name": "site",
        "memory_limit": 1024 * MIB,
        "cpu_priority": 10,
        "enable_restart_policy": True,
    }
    assert nas.posted == ["set"]


async def test_a_new_name_alone() -> None:
    nas = Editor()
    await nas.run(edit_container, "web", Edit("site"))
    assert nas.profile == {"name": "site"}
    nas = Editor("7.1", Memory=64 * MIB)  # which fails with a name and nothing else
    await nas.run(edit_container, "web", Edit("site"))
    assert nas.profile == {"name": "site", "memory_limit": 64 * MIB}
    nas = Editor("7.1", Memory=64 * MIB)  # not otherwise: it sets the swap limit too
    await nas.run(edit_container, "web", Edit(cpu_priority="low"))
    assert nas.profile == {"name": "web", "cpu_priority": 10}


async def test_a_running_container_on_7_1_has_to_be_stopped() -> None:
    nas = Editor("7.1", "running")
    error = await nas.error(edit_container, "web", Edit(auto_restart=True))
    assert "DSM 7.1 changes only a stopped container" in error["message"]
    assert not nas.sent
    assert "running" in await Editor("7.4.1", "running").run(
        edit_container, "web", Edit(auto_restart=True)
    )


async def test_a_memory_limit_comes_off_on_7_1_only() -> None:
    """From 7.2 DSM says success and keeps it."""
    nas = Editor("7.4.1", Memory=64 * MIB)
    error = await nas.error(edit_container, "web", Edit("site", memory_limit="0"))
    assert (error["code"], error["param"]) == ("invalid_parameter", "memory_limit")
    assert not nas.sent
    nas = Editor("7.1", Memory=64 * MIB)
    text = await nas.run(edit_container, "web", Edit(memory_limit="0"))
    assert "Memory limit: 64 MiB -> none" in text


async def test_nothing_to_change() -> None:
    policy = {"Name": "unless-stopped"}
    nas = Editor(CpuShares=50, Memory=64 * MIB, RestartPolicy=policy)
    text = await nas.run(edit_container, "web", Edit("web", "64MiB", "medium", True))
    assert text == "web already has those settings. Nothing was changed."
    assert not nas.sent
    error = await nas.error(edit_container, "web", Edit())
    assert error["code"] == "invalid_parameter"


async def test_a_setting_dsm_didnt_change_is_said() -> None:
    nas = Editor()
    nas.keeps = True
    error = await nas.error(edit_container, "web", Edit(memory_limit="64MiB", auto_restart=True))
    assert "web still has its old memory limit, restart setting" in error["message"]


async def test_a_name_thats_taken() -> None:
    nas = Editor()
    taken = nas.others[0]
    for name in (taken, f" {taken} ", "my app"):
        error = await nas.error(edit_container, "web", Edit(name, "64MiB"))
        assert (error["code"], error["param"]) == ("invalid_parameter", "new_name")
        assert "Nothing was changed" in error["message"]
        assert ("already a container named" in error["message"]) == (taken in name)
    assert not nas.sent


@pytest.mark.parametrize(
    ("answer", "code", "words"),
    [
        (504, "unavailable", "HTTP 504"),
        (502, "unavailable", "HTTP 502"),
        (err(119), "session_expired", ""),
        (err(117), "dsm_error", "117"),
    ],
)
async def test_a_failure_without_a_container_code_isnt_called_a_refusal(
    answer: Any, code: str, words: str
) -> None:
    """A proxy's 504: DSM may have done it, or be about to."""
    nas = Editor()
    nas.instead["Container set"] = answer
    error = await nas.error(edit_container, "web", Edit(memory_limit="64MiB"))
    assert error["code"] == code and words in error["message"]
    assert "refused" not in error["message"] and "Nothing was changed" not in error["message"]
    if isinstance(answer, int):
        assert not error["retryable"]
        assert "may still have applied" in error["suggestion"]


@pytest.mark.parametrize(
    "answer",
    [
        refused(1306, "Conflict. The container name is in use"),
        refused(1000, "Conflict"),
        refused(1202, "Some other reason"),
        refused(1201),
    ],
)
async def test_a_refused_edit_says_what_dsm_changed(answer: dict[str, Any]) -> None:
    """A name taken since the look: DSM applies the other settings first, then refuses it."""

    def change(query: dict[str, str]) -> Any:
        nas.change(query)
        nas.name = "web"
        return answer

    nas = Editor()
    nas.instead["Container set"] = change
    error = await nas.error(edit_container, "web", Edit("late", "64MiB", auto_restart=True))
    assert error["message"].endswith(
        "DSM changed the rest of web all the same: Memory limit: none -> 64 MiB; "
        "Restarts by itself: no -> always."
    )
    nas = Editor()
    nas.instead["Container set"] = change
    error = await nas.error(edit_container, "web", Edit("late"))
    assert error["message"].endswith("Nothing was changed.")
    nas = Editor()
    nas.instead["Container set"] = lambda query: (change(query), setattr(nas, "name", ""))[0]
    error = await nas.error(edit_container, "web", Edit("late", "64MiB"))
    assert "Other settings may have changed" in error["message"]
    nas = Editor()

    def unread(query: dict[str, str]) -> Any:
        nas.instead["Container get"] = httpx.ReadTimeout("slow")
        return change(query)

    nas.instead["Container set"] = unread
    error = await nas.error(edit_container, "web", Edit("late", "64MiB"))
    assert "Other settings may have changed" in error["message"]
    nas = Editor()
    nas.instead["Container set"] = lambda _: (
        nas.instead.update({"Container get": err(105)}),
        answer,
    )[1]
    error = await nas.error(edit_container, "web", Edit("late", "64MiB"))
    assert "Other settings may have changed" in error["message"]


async def test_a_refusal_without_a_reason_gives_its_code() -> None:
    nas = Editor()
    nas.instead["Container set"] = refused(1201)
    error = await nas.error(edit_container, "web", Edit(memory_limit="64MiB"))
    assert "without a reason (code 1201). Nothing was changed." in error["message"]


async def test_two_limits_that_round_to_the_same_text() -> None:
    nas = Editor(Memory=1500 * MIB)
    text = await nas.run(edit_container, "web", Edit(memory_limit="1536MiB"))
    assert "Memory limit: 1.5 GiB (1572864000 bytes) -> 1.5 GiB" in text.splitlines()


async def test_a_projects_container_says_how_long_it_lasts() -> None:
    nas = Editor()
    nas.details["Config"]["Labels"] = {"com.docker.compose.project": "shop"}
    text = await nas.run(edit_container, "web", Edit(auto_restart=True))
    assert text.endswith(
        "It's part of project shop: this lasts until the project makes the container again as its "
        "compose file says. A build does that only once the project was cleaned or the service "
        "changed."
    )
