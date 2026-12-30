"""The vdsm container's network, per container engine (no container is started)."""

from __future__ import annotations

import ipaddress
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
