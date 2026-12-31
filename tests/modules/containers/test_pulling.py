"""pull_container_image. What DSM answers is as captured on the four vdsm versions (probes c14
and c15, 2026-12-31)."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from mcp_synology.core import deadline
from mcp_synology.modules.containers import pulling
from mcp_synology.modules.containers.pulling import pull_container_image
from tests.modules.containers.dsm import VERSIONS, Nas, err, ok
from tests.virtual_clock import VirtualClock


@pytest.fixture(autouse=True)
async def _clock(monkeypatch: pytest.MonkeyPatch) -> None:
    VirtualClock(monkeypatch).patch_module(deadline)


def event(text: str, time: str = "2026/12/31 07:00:00") -> dict[str, Any]:
    return {"event": text, "level": "err", "time": time, "user": "mcpadmin"}


class Hub(Nas):
    """A NAS that gets ``repository:tag`` as image ``new`` when the task ends as ``statuses``
    say, the last one repeated."""

    def __init__(
        self,
        *statuses: Any,
        repository: str = "mariadb",
        tag: str = "latest",
        new: str = "sha256:" + "1" * 64,
        reason: str = "",
        version: str = "7.4.1",
    ) -> None:
        super().__init__(version)
        self.started: list[dict[str, str]] = []
        images = self.reply("Image list")["images"]
        steps = list(
            statuses or [ok({"downloaded": 40, "finished": False}), ok({"finished": True})]
        )
        self.events = [event("Failed to pull image [an older one].", "2026/12/30 01:00:00")]

        def start(query: dict[str, str]) -> Any:
            self.started.append(query)
            return ok({"task_id": "@administrators/PULL1"})

        def status(query: dict[str, str]) -> Any:
            assert query == {"task_id": '"@administrators/PULL1"'}
            step = steps.pop(0) if len(steps) > 1 else steps[0]
            if not isinstance(step, dict):
                return step
            if step.get("data", {}).get("finished"):
                for i in images:
                    if i["repository"] == repository:
                        i["tags"] = [t for t in i["tags"] if t != tag]
                images.append({"repository": repository, "tags": [tag], "id": new})
            elif not step["success"] and reason:
                self.events.insert(0, event(f"Failed to pull image [{reason}]."))
            return step

        self.instead |= {
            "Image pull_start": start,
            "Image pull_status": status,
            "Log list": lambda query: ok({"logs": self.events[:1], "total": len(self.events)}),
        }


@pytest.mark.parametrize("version", VERSIONS)
async def test_a_new_image(version: str) -> None:
    nas = Hub(version=version)
    text = await nas.run(pull_container_image, "mariadb")
    assert text == "Downloaded mariadb:latest. No container was made from it."
    assert nas.started == [{"repository": '"mariadb"', "tag": '"latest"'}]


@pytest.mark.parametrize("version", VERSIONS)
async def test_a_tag_that_moved(version: str) -> None:
    nas = Hub(repository="busybox", tag="1.37.0", version=version)
    text = await nas.run(pull_container_image, "docker.io/library/busybox", "1.37.0")
    assert text.startswith("Downloaded a newer busybox:1.37.0. Still on the old one")
    assert "idle, job, loop" in text
    assert nas.started[0]["repository"] == '"library/busybox"'


async def test_already_the_newest() -> None:
    old = next(i for i in Nas().reply("Image list")["images"] if "1.37.0" in i["tags"])
    nas = Hub(repository="busybox", tag="1.37.0", new=old["id"])
    assert "already the newest" in await nas.run(pull_container_image, "busybox", "1.37.0")


async def test_another_registry() -> None:
    nas = Hub(repository="ghcr.io/linuxserver/plex")
    text = await nas.run(pull_container_image, "ghcr.io/linuxserver/plex")
    assert text.startswith("Downloaded ghcr.io/linuxserver/plex:latest.")
    assert nas.started[0]["registry"] == '"https://ghcr.io"'
    assert nas.started[0]["repository"] == '"linuxserver/plex"'
    error = await Hub(err(1050)).error(pull_container_image, "nope.example:5000/a/b")
    assert "nope.example:5000" in error["message"] and error["param"] == "image"


@pytest.mark.parametrize(
    ("image", "tag", "param"),
    [
        ("mariadb", "", "tag"),  # DSM would download every tag
        ("mariadb", " ", "tag"),
        ("mariadb", "a b", "tag"),
        ("mariadb:11", "latest", "image"),
        ("ghcr.io/a/b:11", "latest", "image"),
        ("mariadb@sha256:" + "1" * 64, "latest", "image"),
        ("MariaDB", "latest", "image"),
        ("a//b", "latest", "image"),
        ("ghcr.io/", "latest", "image"),
        ("evil.example?x/a", "latest", "image"),
        ("", "latest", "image"),
    ],
)
async def test_what_isnt_an_image(image: str, tag: str, param: str) -> None:
    nas = Hub()
    error = await nas.error(pull_container_image, image, tag)
    assert error["code"] == "invalid_parameter" and error["param"] == param
    assert nas.started == [] and nas.seen == []


@pytest.mark.parametrize(
    ("reason", "code", "retryable", "text"),
    [
        ("pull access denied for x, repository does not exist", "not_found", False, "denied"),
        ("manifest for x:y not found: manifest unknown", "not_found", False, "manifest"),
        ("unauthorized: authentication required", "not_found", False, "unauthorized"),
        ("no matching manifest for linux/arm64/v8", "not_supported", False, "matching"),
        ("write /x: no space left on device", "unavailable", False, "no space"),
        ("toomanyrequests: You have reached your limit.", "unavailable", False, "toomany"),
        ('Get "https://r/v2/": connection refused', "unavailable", True, "connection refused"),
        ("", "unavailable", True, "DSM gave no reason"),
    ],
)
async def test_a_failed_download(reason: str, code: str, retryable: bool, text: str) -> None:
    error = await Hub(err(1202), reason=reason).error(pull_container_image, "mariadb")
    assert (error["code"], error["retryable"]) == (code, retryable)
    assert text in error["message"] and "older one" not in error["message"]


async def test_no_events_to_read_the_reason_from() -> None:
    for broken in (err(105), err(1202), httpx.ReadTimeout("")):
        nas = Hub(err(1202))
        nas.instead["Log list"] = broken
        assert "no reason" in (await nas.error(pull_container_image, "mariadb"))["message"]
    nas = Hub(err(1202))
    del nas.apis["SYNO.Docker.Log"]
    assert "no reason" in (await nas.error(pull_container_image, "mariadb"))["message"]


@pytest.mark.parametrize(
    ("status", "text"),
    [
        (ok({"downloaded": 40, "finished": False}), "mariadb:latest (40% so far)."),
        ({"success": True}, "mariadb:latest."),
    ],
)
async def test_a_long_download_goes_on(status: Any, text: str) -> None:
    said = await Hub(status).run(pull_container_image, "mariadb")
    assert f"still downloading {text} It goes on" in said


async def test_what_to_look_for_when_an_update_goes_on() -> None:
    old = next(i for i in Nas().reply("Image list")["images"] if "1.37.0" in i["tags"])
    nas = Hub(ok({"downloaded": 40, "finished": False}))
    text = await nas.run(pull_container_image, "busybox", "1.37.0")
    assert old["id"].removeprefix("sha256:")[:12] in text and "list_container_events" in text


@pytest.mark.parametrize("broken", [502, 504, err(102), err(105), err(100), httpx.ReadTimeout("")])
async def test_a_status_that_cant_be_read_isnt_a_failure(broken: Any) -> None:
    nas = Hub(broken)
    nas.packages(ContainerManager="stop")  # asked after a 102
    text = await nas.run(pull_container_image, "mariadb")
    assert "how that ended isn't known" in text and "before starting it again" in text


async def test_a_task_someone_else_read_the_end_of() -> None:
    """DSM forgets a task once its end was read: only the image tells. A new failure may be
    another download's."""
    for image, tag in (("mariadb", "latest"), ("busybox", "1.37.0")):
        nas = Hub(err(117), reason="pull access denied for other/image")
        text = await nas.run(pull_container_image, image, tag)
        assert "how that ended isn't known" in text and "other/image" not in text


async def test_a_failure_whose_reason_comes_too_late() -> None:
    nas = Hub(err(1202))

    async def hangs(client: Any) -> Any:
        if nas.started:
            raise httpx.ReadTimeout("no answer within 20 s")
        return None

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(pulling, "_last_failure", hangs)
        error = await nas.error(pull_container_image, "mariadb")
    assert "DSM gave no reason" in error["message"]


async def test_an_image_listed_by_another_name() -> None:
    nas = Hub(repository="quay.io/a/b")
    text = await nas.run(pull_container_image, "a/b")
    assert "is done, but lists no image by that name" in text


async def test_the_images_cant_be_read_afterward() -> None:
    for broken in (err(1202), httpx.ReadTimeout("")):
        nas = Hub()
        first = [ok(nas.reply("Image list"))]
        nas.instead["Image list"] = lambda q, first=first, b=broken: first.pop() if first else b
        assert "how that ended isn't known" in await nas.run(pull_container_image, "mariadb")


async def test_a_start_without_an_answer() -> None:
    nas = Hub()
    nas.instead["Image pull_start"] = httpx.ReadTimeout("")
    error = await nas.error(pull_container_image, "mariadb")
    assert error["code"] == "timeout" and error["retryable"] is False
    nas.instead["Image pull_start"] = httpx.ConnectError("")
    with pytest.raises(httpx.ConnectError):
        await nas.run(pull_container_image, "mariadb")
    nas.instead["Image pull_start"] = err(1202)
    assert "1202" in (await nas.error(pull_container_image, "mariadb"))["message"]
