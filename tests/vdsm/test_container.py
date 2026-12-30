"""The vdsm container's network, per container engine (no container is started)."""

from __future__ import annotations

import ipaddress
import sys
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

from tests.vdsm import container as container_module
from tests.vdsm.config import VDSM_NETWORK, VDSM_NETWORK_SUBNET


class _FakeContainer:
    """Records what VirtualDsmContainer.start() asks for."""

    last_kwargs: dict[str, Any]

    def __init__(self, image: str) -> None:
        self.image = image

    def with_env(self, *_: Any) -> None:
        pass

    def with_exposed_ports(self, *_: Any) -> None:
        pass

    def with_volume_mapping(self, *_: Any, **__: Any) -> None:
        pass

    def with_kwargs(self, **kwargs: Any) -> None:
        type(self).last_kwargs = kwargs

    def start(self) -> None:
        pass


@pytest.mark.parametrize(
    "docker_host",
    ["unix:///run/user/1000/podman/podman.sock", "unix:///var/run/docker.sock"],
)
def test_every_engine_gets_the_vdsm_network(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any, docker_host: str
) -> None:
    """Podman 6 refuses the slirp4netns this used to ask for (#537), and pasta, which a
    containers.conf could make the default, never became reachable through localhost (#540)."""
    monkeypatch.setenv("DOCKER_HOST", docker_host)
    monkeypatch.setenv("TESTCONTAINERS_RYUK_DISABLED", "true")  # start() would set it for good
    monkeypatch.setattr(container_module, "DockerContainer", _FakeContainer)
    monkeypatch.setattr(container_module.VirtualDsmContainer, "_wait_for_dsm", lambda _self: None)
    monkeypatch.setattr(container_module, "_ensure_network", lambda: VDSM_NETWORK)
    _FakeContainer.last_kwargs = {}

    version = next(iter(container_module.DSM_VERSIONS))
    container_module.VirtualDsmContainer(version, tmp_path / "storage").start()

    assert _FakeContainer.last_kwargs["network_mode"] == VDSM_NETWORK


def test_the_vdsm_network_is_outside_docker_s_default_ranges() -> None:
    # The Docker inside DSM picks 172.17.0.0/16 first, then the rest of these; on the same
    # range the guest can't answer the host any more (#1045).
    subnet = ipaddress.ip_network(VDSM_NETWORK_SUBNET)
    for used in ("172.16.0.0/12", "192.168.0.0/16"):
        assert not subnet.overlaps(ipaddress.ip_network(used))


class _ApiError(Exception):
    pass


class _FakeNetworks:
    """docker-py's ``client.networks``; ``on_create`` stands in for what the engine does."""

    def __init__(self, subnet: str | None, on_create: str = "works") -> None:
        self.subnet = subnet
        self.on_create = on_create
        self.created: list[dict[str, Any]] = []

    def list(self, names: list[str]) -> list[Any]:
        # The engine matches part of a name.
        other = SimpleNamespace(name=f"{names[0]}-old", attrs={"IPAM": {"Config": []}})
        if self.subnet is None:
            return [other]
        ipam = {"IPAM": {"Config": [{"Subnet": self.subnet}]}}
        return [other, SimpleNamespace(name=names[0], attrs=ipam)]

    def create(self, name: str, *, driver: str, ipam: Any) -> None:
        self.created.append({"name": name, "driver": driver, "ipam": ipam})
        if self.on_create != "taken":
            self.subnet = ipam["pools"][0]["subnet"]
        if self.on_create != "works":
            raise _ApiError(self.on_create)


@pytest.fixture
def docker_networks(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Serve a _FakeNetworks as docker-py, which only the vdsm extra installs."""

    def serve(networks: _FakeNetworks) -> _FakeNetworks:
        docker, errors, types = (
            ModuleType(name) for name in ("docker", "docker.errors", "docker.types")
        )
        vars(docker)["from_env"] = lambda: SimpleNamespace(networks=networks)
        vars(errors)["APIError"] = _ApiError
        vars(types)["IPAMPool"] = lambda subnet: {"subnet": subnet}
        vars(types)["IPAMConfig"] = lambda pool_configs: {"pools": pool_configs}
        for module in (docker, errors, types):
            monkeypatch.setitem(sys.modules, module.__name__, module)
        return networks

    return serve


# "raced": another run made it between our look and our create.
@pytest.mark.parametrize("on_create", ["works", "raced"])
def test_the_network_is_created_with_its_subnet(docker_networks: Any, on_create: str) -> None:
    networks = docker_networks(_FakeNetworks(None, on_create))
    assert container_module._ensure_network() == VDSM_NETWORK
    pools = {"pools": [{"subnet": VDSM_NETWORK_SUBNET}]}
    assert networks.created == [{"name": VDSM_NETWORK, "driver": "bridge", "ipam": pools}]


def test_an_existing_network_is_reused(docker_networks: Any) -> None:
    networks = docker_networks(_FakeNetworks(VDSM_NETWORK_SUBNET))
    assert container_module._ensure_network() == VDSM_NETWORK
    assert networks.created == []


def test_a_network_on_another_subnet_is_refused(docker_networks: Any) -> None:
    docker_networks(_FakeNetworks("172.18.0.0/16"))
    with pytest.raises(RuntimeError, match="Remove it"):
        container_module._ensure_network()


def test_a_subnet_already_in_use_says_what_to_change(docker_networks: Any) -> None:
    docker_networks(_FakeNetworks(None, "taken"))
    with pytest.raises(RuntimeError, match="change VDSM_NETWORK_SUBNET"):
        container_module._ensure_network()
