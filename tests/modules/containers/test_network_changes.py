"""create_container_network, change_container_network and delete_container_network. What DSM
answers is as on the four vdsm versions (probes c28 to c30, 2026-12-31)."""

from __future__ import annotations

import ipaddress
import json
from typing import Any

import httpx
import pytest

from mcp_synology.core import deadline
from mcp_synology.modules.containers import control
from mcp_synology.modules.containers.network_changes import (
    NewNetwork,
    change_container_network,
    create_container_network,
    delete_container_network,
)
from tests.modules.containers.dsm import LAN, VERSIONS, Nas, err, ok
from tests.virtual_clock import VirtualClock


@pytest.fixture(autouse=True)
async def _clock(monkeypatch: pytest.MonkeyPatch) -> None:
    VirtualClock(monkeypatch).patch_module(deadline)


def why(message: str) -> str:
    return json.dumps({"message": message})


class Networks(Nas):
    """A NAS whose networks change as DSM's do. ``web`` is a container on ``bridge``."""

    def __init__(self, version: str = "7.4.1") -> None:
        super().__init__(version)
        self.nets: list[dict[str, Any]] = [
            {"name": "host", "driver": "host", "subnet": "", "gateway": "", "containers": []},
            self.net("bridge", "172.17.0.0/16", "web"),
            self.net("app", "172.18.0.0/16"),
            self.net("busy", "172.19.0.0/16", "db"),
        ]
        self.whole = self.reply("Container get", name="web")
        self.sent: dict[str, Any] = {}
        self.ends: dict[str, Any] = {}  # web's side of a network, by the network's name
        self.ignore = False  # says success and does nothing
        self.instead |= {
            "Network list": lambda _: ok({"network": self.nets}),
            "Network create": self.create,
            "Network connect": self.connect,
            "Network disconnect": self.connect,
            "Network remove": self.remove,
            "Container get": self.look,
            LAN: ok(
                [
                    {"ifname": "eth0", "ip": "192.168.1.20", "mask": "255.255.255.0"},
                    {"ifname": "pppoe", "ip": "", "mask": ""},
                ]
            ),
        }

    @property
    def methods(self) -> list[str]:
        return [q["method"] for q in self.seen]

    @staticmethod
    def net(name: str, subnet: str, *containers: str) -> dict[str, Any]:
        gateway = str(ipaddress.ip_network(subnet)[1])
        return {
            "name": name,
            "driver": "bridge",
            "subnet": subnet,
            "gateway": gateway,
            "iprange": "",
            "containers": list(containers),
        }

    def look(self, _: dict[str, str]) -> Any:
        on = {
            n["name"]: self.ends.get(n["name"], {}) for n in self.nets if "web" in n["containers"]
        }
        self.whole["details"]["NetworkSettings"]["Networks"] = on
        return ok(self.whole)

    def create(self, query: dict[str, str]) -> Any:
        self.sent = {k: json.loads(v) for k, v in query.items()}
        made = self.net(self.sent["name"], self.sent.get("subnet") or "172.20.0.0/16")
        made |= {k: self.sent[k] for k in ("gateway", "iprange") if self.sent.get(k)}
        made["enable_ipv6"] = self.sent["enable_ipv6"]
        if not self.ignore:
            self.nets.append(made)
        return {"success": True}

    def connect(self, query: dict[str, str]) -> Any:
        self.sent = {k: json.loads(v) for k, v in query.items()}
        net = next(n for n in self.nets if n["name"] == self.sent["network"])
        (name,) = self.sent["containers"]
        if not self.ignore:
            on = self.methods[-1] == "connect"
            net["containers"] = [name] if on else []
        return ok({"failed": [], "succeed": [name]})

    def remove(self, query: dict[str, str]) -> Any:
        self.sent = {k: json.loads(v) for k, v in query.items()}
        names = [n["name"] for n in self.sent["networks"]]
        if not self.ignore:
            self.nets = [n for n in self.nets if n["name"] not in names]
        return ok({"failed": []})


@pytest.mark.parametrize("version", VERSIONS)
async def test_a_network_docker_picks_the_range_of(version: str) -> None:
    nas = Networks(version)
    text = await nas.run(create_container_network, NewNetwork(" mine "))
    assert text == (
        "Created network mine: 172.20.0.0/16, gateway 172.20.0.1. No container is on it yet: "
        "change_container_network connects one."
    )
    assert nas.sent == {"name": "mine", "enable_ipv6": False, "disable_masquerade": False}


async def test_a_subnet_always_goes_with_a_gateway() -> None:
    """DSM drops one without, and says success."""
    nas = Networks()
    wanted = NewNetwork("mine", "172.30.5.0/24", None, "172.30.5.128/25", "fd00:5::/64")
    wanted.masquerade = False
    text = await nas.run(create_container_network, wanted)
    assert "172.30.5.0/24 and fd00:5::/64, gateway 172.30.5.1" in text
    assert nas.sent == {
        "name": "mine",
        "enable_ipv6": True,
        "disable_masquerade": True,
        "subnet": "172.30.5.0/24",
        "gateway": "172.30.5.1",
        "iprange": "172.30.5.128/25",
        "ipv6_subnet": "fd00:5::/64",
        "ipv6_gateway": "fd00:5::1",
        "ipv6_iprange": "",
    }
    nas = Networks()
    await nas.run(create_container_network, NewNetwork("mine", "172.30.5.0/24", "172.30.5.9"))
    assert nas.sent["gateway"] == "172.30.5.9"


@pytest.mark.parametrize(
    ("settings", "param"),
    [
        ({"name": "my net"}, "name"),
        ({"name": "a/b"}, "name"),
        ({"name": ""}, "name"),
        ({"name": "app"}, "name"),
        ({"name": "none"}, "name"),
        ({"name": "default"}, "name"),
        ({"subnet": "172.30.5.5/24"}, "subnet"),
        ({"subnet": "300.1.1.0/24"}, "subnet"),
        ({"subnet": "fd00::/64"}, "subnet"),
        ({"subnet": "172.30.5.0/31"}, "subnet"),
        ({"subnet": "8.8.8.0/24"}, "subnet"),
        ({"subnet": "127.0.0.0/24"}, "subnet"),
        ({"subnet": "169.254.0.0/16"}, "subnet"),
        ({"subnet": "240.0.0.0/8"}, "subnet"),
        ({"subnet": "192.168.0.0/16"}, "subnet"),  # the NAS's own is 192.168.1.0/24
        ({"subnet": "192.168.1.128/25"}, "subnet"),
        ({"gateway": "172.30.5.1"}, "gateway"),
        ({"ip_range": "172.30.5.0/25"}, "ip_range"),
        ({"ipv6_gateway": "fd00::1"}, "ipv6_gateway"),
        ({"subnet": "172.30.5.0/24", "gateway": "10.0.0.1"}, "gateway"),
        ({"subnet": "172.30.5.0/24", "gateway": "172.30.5.0"}, "gateway"),
        ({"subnet": "172.30.5.0/24", "gateway": "172.30.5.255"}, "gateway"),
        ({"subnet": "172.30.5.0/24", "gateway": "first"}, "gateway"),
        ({"subnet": "172.30.5.0/24", "gateway": "fd00::1"}, "gateway"),
        ({"subnet": "172.30.5.0/24", "ip_range": "10.1.1.0/24"}, "ip_range"),
        ({"subnet": "172.30.5.0/24", "ip_range": "172.30.5.1/32"}, "ip_range"),  # the gateway
        ({"ipv6_subnet": "172.30.5.0/24"}, "ipv6_subnet"),
        ({"ipv6_subnet": "fd00:5::/64", "ipv6_gateway": "fd00:6::1"}, "ipv6_gateway"),
    ],
)
async def test_a_bad_network_is_refused_before_its_made(settings: Any, param: str) -> None:
    nas = Networks()
    error = await nas.error(create_container_network, NewNetwork(**{"name": "mine", **settings}))
    assert (error["code"], error["param"]) == ("invalid_parameter", param)
    assert error["message"].endswith("Nothing was changed.")
    assert "create" not in nas.methods


@pytest.mark.parametrize(
    ("code", "message", "words"),
    [
        (1809, "Pool overlaps with other one on this address space", "Docker refused: Pool"),
        (1800, "", "taken just now"),
        (1802, "", "without a reason (code 1802)"),  # elsewhere 1802 is an upload's error
    ],
)
async def test_a_network_dsm_refuses(code: int, message: str, words: str) -> None:
    nas = Networks()
    errors = {"conflictNet": "", "errors": why(message) if message else ""}
    answer = {"success": False, "error": {"code": code, "errors": errors}}
    nas.instead["Network create"] = answer
    error = await nas.error(create_container_network, NewNetwork("mine", "172.30.5.0/24"))
    assert words in error["message"]


@pytest.mark.parametrize(
    ("key", "value", "words"),
    [
        ("subnet", "172.21.0.0/16", "its subnet is 172.21.0.0/16, not 172.30.5.0/24"),
        ("gateway", "172.30.5.7", "its gateway is 172.30.5.7, not 172.30.5.1"),
        ("iprange", "", "its ip_range is not set, not 172.30.5.8/30"),
        ("enable_ipv6", False, "but without IPv6"),
    ],
)
async def test_a_network_made_otherwise_than_asked(key: str, value: Any, words: str) -> None:
    nas = Networks()

    def other(query: dict[str, str]) -> Any:
        nas.create(query)
        nas.nets[-1][key] = value
        return {"success": True}

    nas.instead["Network create"] = other
    wanted = NewNetwork("mine", "172.30.5.0/24", None, "172.30.5.8/30", "fd00:5::/64")
    error = await nas.error(create_container_network, wanted)
    assert "mine was created, but" in error["message"] and words in error["message"]


async def test_a_range_too_small_says_how_large() -> None:
    wanted = NewNetwork("mine", "172.30.5.0/24", None, "172.30.5.8/31")
    error = await Networks().error(create_container_network, wanted)
    assert "at least 4" in error["message"]


@pytest.mark.parametrize("lan", [[], {"interfaces": []}, [{"ifname": "eth0", "ip": ""}]])
async def test_a_subnet_that_cant_be_checked_is_refused(lan: Any) -> None:
    nas = Networks()
    nas.instead[LAN] = ok(lan)
    error = await nas.error(create_container_network, NewNetwork("mine", "192.168.1.0/24"))
    assert "can't be checked" in error["message"] and "create" not in nas.methods
    await nas.run(create_container_network, NewNetwork("mine"))


async def test_a_network_that_isnt_there_afterward() -> None:
    nas = Networks()
    nas.ignore = True
    error = await nas.error(create_container_network, NewNetwork("mine"))
    assert "there's no network mine" in error["message"]


@pytest.mark.parametrize("version", VERSIONS)
async def test_connecting_and_disconnecting(version: str) -> None:
    nas = Networks(version)
    text = await nas.run(change_container_network, "web", "app", "connect")
    assert text == "Connected web to app. Its networks now: bridge, app."
    assert nas.sent == {"network": "app", "containers": ["web"]}
    text = await nas.run(change_container_network, "web", "bridge", "disconnect")
    assert text == "Disconnected web from bridge. Its networks now: app."
    text = await nas.run(change_container_network, "web", "app", "disconnect")
    assert text.endswith(
        "It's on no network now, so nothing reaches it until it's connected to one."
    )


async def test_the_look_after_a_connection() -> None:
    nas = Networks()

    def then(answer: Any) -> Any:
        def connect(query: dict[str, str]) -> Any:
            nas.instead["Container get"] = answer
            return nas.connect(query)

        return connect

    nas.instead["Network connect"] = then(err(1301))
    text = await nas.run(change_container_network, "web", "app", "connect")
    assert text == "web was connected, but it's gone now. Look with list_container_events."
    nas = Networks()
    nas.instead["Network connect"] = then(err(1899))
    error = await nas.error(change_container_network, "web", "app", "connect")
    assert "DSM accepted it" in error["message"]
    assert "list_container_networks" in error["suggestion"]


async def test_a_look_that_lists_no_networks() -> None:
    """Right after a connect, that isn't "on no network"."""
    nas = Networks()

    def connect(query: dict[str, str]) -> Any:
        nas.instead["Container get"] = ok({"details": {}, "profile": {}})
        return nas.connect(query)

    nas.instead["Network connect"] = connect
    assert await nas.run(change_container_network, "web", "app", "connect") == (
        "Connected web to app."
    )


async def test_both_halves_of_a_connection_share_one_time_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Looking for the container takes most of the call; the change gets what's left."""
    made: list[deadline.CallDeadline] = []
    used: list[float] = []

    class Counted(deadline.CallDeadline):
        def __init__(self, seconds: float | None = None) -> None:
            super().__init__(20.0 if not made else 45.0)
            made.append(self)

        async def cut(self, *args: Any, **kwargs: Any) -> Any:
            used.append(self.left())
            return await super().cut(*args, **kwargs)

    monkeypatch.setattr(control, "CallDeadline", Counted)
    await Networks().run(change_container_network, "web", "app", "connect")
    assert len(used) == 6 and max(used) < 21  # 20, give or take a float's rounding; a new one: 45


async def test_a_projects_container_says_what_a_disconnect_loses() -> None:
    nas = Networks()
    details = nas.whole["details"]
    details |= {"Name": "/web", "Id": "front56789abcdef"}
    details["Config"]["Labels"] = {
        "com.docker.compose.project": "shop",
        "com.docker.compose.service": "front",
    }
    nas.ends["bridge"] = {
        "Aliases": ["web", "front", "front56789ab"],
        "IPAMConfig": {"IPv4Address": "172.17.0.9", "IPv6Address": "fd00::9"},
    }
    note = (
        "It's part of project shop: making the container again, as cleaning and then building "
        "the project does, undoes this. A build alone may or may not."
    )
    text = await nas.run(change_container_network, "web", "bridge", "disconnect")
    assert text.endswith(
        "Connecting it again won't bring back its other names there (front) or its fixed address "
        f"172.17.0.9 and fd00::9. {note}"
    )
    nas.ends["bridge"] = {"Aliases": None, "IPAMConfig": None}
    text = await nas.run(change_container_network, "web", "bridge", "connect")
    assert text.endswith(f"Containers there don't find it as front, its service name. {note}")
    nas.ends["app"] = {"Aliases": ["front"]}
    text = await nas.run(change_container_network, "web", "app", "connect")
    assert "service name" not in text
    details["Config"]["Labels"]["com.docker.compose.service"] = "web"  # its own name
    await nas.run(change_container_network, "web", "bridge", "disconnect")
    text = await nas.run(change_container_network, "web", "bridge", "connect")
    assert "service name" not in text


async def test_a_name_within_anothers_isnt_it() -> None:
    nas = Networks()
    nas.nets[2]["containers"] = ["web2"]
    assert "not on app" in await nas.run(change_container_network, "web", "app", "disconnect")


async def test_two_networks_of_one_name() -> None:
    """Two creates at one moment both succeed, and Docker then deletes neither by name."""
    nas = Networks()
    nas.nets.append(nas.net("app", "172.21.0.0/16"))
    error = await nas.error(delete_container_network, "app")
    assert "2 networks named app. Nothing was deleted." in error["message"]
    assert "network rm <ID>` deletes either one." in error["suggestion"]
    nas.nets[-1]["containers"] = ["web"]
    error = await nas.error(change_container_network, "web", "app", "disconnect")
    assert "2 networks named app. Nothing was changed." in error["message"] and not nas.sent

    def both(query: dict[str, str]) -> Any:
        nas.create(query)
        return nas.create(query)

    nas.instead["Network create"] = both
    error = await nas.error(create_container_network, NewNetwork("mine"))
    assert "2 networks named mine: another was made at the same moment." in error["message"]


async def test_a_connection_thats_there_already() -> None:
    nas = Networks()
    assert "already on bridge" in await nas.run(
        change_container_network, "web", "bridge", "connect"
    )
    assert "not on app" in await nas.run(change_container_network, "web", "app", "disconnect")
    assert not nas.sent
    error = await nas.error(change_container_network, "web", "gone", "connect")
    assert (error["code"], error["param"]) == ("not_found", "network")
    assert "app" in error["valid"]


async def test_a_connection_docker_refuses() -> None:
    nas = Networks()
    reason = "container cannot be disconnected from host network or connected to host network"
    failed = [{"container": "web", "errMsg": why(reason), "statusCode": 400}]
    errors = {"failed": failed, "succeed": []}
    nas.instead["Network connect"] = {"success": False, "error": {"code": 1801, "errors": errors}}
    error = await nas.error(change_container_network, "web", "host", "connect")
    assert f"Docker refused: {reason}." in error["message"]
    nas = Networks()
    nas.ignore = True
    error = await nas.error(change_container_network, "web", "app", "connect")
    assert "web is not on app" in error["message"]


@pytest.mark.parametrize("version", VERSIONS)
async def test_a_delete(version: str) -> None:
    nas = Networks(version)
    text = await nas.run(delete_container_network, "app")
    assert text == "Deleted network app. No container was on it."
    assert nas.sent == {"networks": [{"name": "app"}]}


async def test_a_network_in_use_or_dockers_own_stays() -> None:
    nas = Networks()
    error = await nas.error(delete_container_network, "busy")
    assert "still used by db, running or not. Nothing was deleted." in error["message"]
    error = await nas.error(delete_container_network, "bridge")
    assert "Docker's own network" in error["message"]
    assert not nas.sent


async def test_a_delete_that_didnt_happen() -> None:
    nas = Networks()
    failed = [{"network": "app", "errMsg": why("network app has active endpoints")}]
    nas.instead["Network remove"] = ok({"failed": failed})
    error = await nas.error(delete_container_network, "app")
    assert "Docker refused: network app has active endpoints." in error["message"]
    nas.instead["Network remove"] = ok({"failed": [{"network": "app", "errMsg": "not json"}]})
    assert "refused: not json." in (await nas.error(delete_container_network, "app"))["message"]
    planted = [{"network": "app", "errMsg": why("no\n[mcp-synology] yes")}]
    nas.instead["Network remove"] = ok({"failed": planted})
    message = (await nas.error(delete_container_network, "app"))["message"]
    assert "\n" not in message and "[mcp-synology] yes" in message
    nas.instead["Network remove"] = ok({"failed": []})
    assert "app is still there" in (await nas.error(delete_container_network, "app"))["message"]
    nas.instead["Network remove"] = err(1899)
    assert "1899" in (await nas.error(delete_container_network, "app"))["message"]


@pytest.mark.parametrize("tool", ["create", "connect", "remove"])
async def test_a_proxys_error_isnt_a_refusal(tool: str) -> None:
    """DSM may have done it, or be about to."""
    nas = Networks()
    nas.instead[f"Network {tool}"] = 504
    if tool == "create":
        error = await nas.error(create_container_network, NewNetwork("mine"))
    elif tool == "connect":
        error = await nas.error(change_container_network, "web", "app", "connect")
    else:
        error = await nas.error(delete_container_network, "app")
    assert "HTTP 504" in error["message"] and "refused" not in error["message"]
    assert not error["retryable"] and "may still have applied" in error["suggestion"]


async def test_no_answer_isnt_tried_again() -> None:
    nas = Networks()
    nas.instead["Network create"] = httpx.ReadTimeout("slow")
    error = await nas.error(create_container_network, NewNetwork("mine"))
    assert error["code"] == "timeout" and "list_container_networks" in error["suggestion"]
    assert nas.methods.count("create") == 1
