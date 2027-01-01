"""Deleting, exporting and importing images. What DSM answers is as captured on the
vdsm versions (probes c32 to c46, 2027-01-01)."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from mcp_synology.core import deadline
from mcp_synology.modules.containers.image_changes import (
    delete_container_image,
    delete_unused_images,
    export_container_image,
    import_container_image,
)
from tests.modules.containers.dsm import FILES, VERSIONS, Nas, err, ok
from tests.virtual_clock import VirtualClock

OLD, NEW = "sha256:" + "a" * 64, "sha256:" + "b" * 64
TASK = "@administrators/TASK1"


@pytest.fixture(autouse=True)
async def _clock(monkeypatch: pytest.MonkeyPatch) -> None:
    VirtualClock(monkeypatch).patch_module(deadline)


class Images(Nas):
    """A NAS with image ``app:latest``, used by ``one`` (running) and ``two``, and ``free:1``."""

    def __init__(self, version: str = "7.4.1") -> None:
        super().__init__(version)
        self.old = version == "7.1"
        self.images = [
            {"repository": "app", "tags": ["latest"], "id": OLD},
            {"repository": "free", "tags": ["1"], "id": "sha256:" + "c" * 64},
        ]
        self.containers = [self.made("one", "running"), self.made("two", "created")]
        self.sent: dict[str, Any] = {}
        self.files = ["app(latest).syno.tar"]
        self.steps: list[Any] = [ok({"finished": False}), ok({"finished": None})]
        self.instead |= {
            "Image list": lambda _: ok({"images": self.images}),
            "Container list": lambda _: ok({"containers": self.containers}),
            "Image delete": self._delete,
            "Image export": self._keep("export", ok({"task_id": TASK})),
            "Image pull_status": self._status,
            FILES: self._files,
        }

    def made(self, name: str, status: str, image: str = OLD) -> dict[str, Any]:
        made = {"name": name, "image": "app:latest", "State": {"Status": status}}
        return made if self.old else made | {"ImageID": image}

    def _keep(self, method: str, reply: Any) -> Any:
        def answer(query: dict[str, str]) -> Any:
            self.sent[method] = {k: json.loads(v) for k, v in query.items()}
            return reply

        return answer

    def _status(self, query: dict[str, str]) -> Any:
        assert json.loads(query["task_id"]) == TASK
        step = self.steps.pop(0) if len(self.steps) > 1 else self.steps[0]
        return step() if callable(step) else step

    def _files(self, query: dict[str, str]) -> Any:
        assert json.loads(query["pattern"]) == "*.syno.tar"
        assert json.loads(query["filetype"]) == "file" and query["limit"] == "0"
        return ok({"files": [{"name": f} for f in self.files]})

    def _delete(self, query: dict[str, str]) -> Any:
        ((wanted),) = json.loads(query["images"])
        self.sent["delete"] = wanted
        if "identity" in wanted:
            self.images = [i for i in self.images if i["id"] != wanted["identity"]]
            return ok({})
        repository, (tag,) = wanted["repository"], wanted["tags"]
        image = next(i for i in self.images if i["repository"] == repository)
        used = image["id"] == OLD and sum(i["id"] == OLD for i in self.images) == 1
        if not used:
            self.images.remove(image)
        if self.old:
            result = {"error": 1400, "containers": ["one"]} if used else {"error": 1200}
            return ok({"image_objects": {repository: {tag: result}}})
        return err(1004) if used else ok({})


# --- delete ------------------------------------------------------------------------


@pytest.mark.parametrize("version", VERSIONS)
async def test_deleting(version: str) -> None:
    nas = Images(version)
    assert await nas.run(delete_container_image, "free:1") == "Deleted free:1."
    assert nas.sent["delete"] == {"repository": "free", "tags": ["1"]}
    error = await nas.error(delete_container_image, "app:latest")
    assert "app:latest is used by one, two" in error["message"]
    nas.images.append({"repository": "other", "tags": ["x"], "id": OLD})
    text = await nas.run(delete_container_image, "app:latest")
    assert text.startswith("Deleted the name app:latest. The image is still there as other:x")


async def test_which_image_to_delete() -> None:
    nas = Images()
    nas.images.append({"repository": "other", "tags": ["x"], "id": OLD})
    error = await nas.error(delete_container_image, "a" * 12)
    assert error["valid"] == ["app:latest", "other:x"] and nas.sent == {}
    assert "Deleted free:1" in await nas.run(delete_container_image, "c" * 12)
    assert (await nas.error(delete_container_image, "nosuch"))["code"] == "not_found"
    nameless = {"repository": "app", "tags": ["<none>"], "id": "sha256:" + "e" * 64}
    nas.images.append(nameless)
    assert (await nas.error(export_container_image, "e" * 12, "/docker"))["code"] == "not_supported"
    error = await nas.error(delete_container_image, "app:<none>")
    assert "goes by its ID" in error["message"] and error["valid"] == ["e" * 12]
    assert await nas.run(delete_container_image, "e" * 12) == f"Deleted the image {'e' * 12}."
    assert nas.sent["delete"] == {"identity": "sha256:" + "e" * 64}
    nas.images.append(nameless)
    nas.instead["Image delete"] = ok({})
    error = await nas.error(delete_container_image, "e" * 12)
    assert error["message"].endswith("gives no reason.")
    nas = Images("7.1")
    nas.images.append({"repository": "<none>", "tags": ["<none>"], "id": "sha256:" + "e" * 64})
    error = await nas.error(delete_container_image, "e" * 12)
    assert error["code"] == "not_supported" and nas.sent == {}


async def test_a_delete_dsm_doesnt_do() -> None:
    nas = Images("7.1")
    in_use = {"image_objects": {"free": {"1": {"error": 1400}}}}
    nas.instead["Image delete"] = ok(in_use)
    assert "used by a container" in (await nas.error(delete_container_image, "free:1"))["message"]
    # One made with another name of the image: only DSM's answer has it.
    in_use["image_objects"]["free"]["1"]["containers"] = ["three"]
    assert "used by three, and" in (await nas.error(delete_container_image, "free:1"))["message"]
    nas = Images()
    nas.instead["Image delete"] = err(1004)
    error = await nas.error(delete_container_image, "free:1")
    assert "DSM didn't delete free:1, and gives no reason (code 1004)" in error["message"]
    nas.instead["Image delete"] = err(101)
    assert "DSM error 101" in (await nas.error(delete_container_image, "free:1"))["message"]


async def test_deleting_the_unused_needs_dsm_72() -> None:
    nas = Images("7.1")
    error = await nas.error(delete_unused_images)
    assert error["code"] == "not_supported" and nas.seen == []


async def test_deleting_the_unused() -> None:
    nas = Images()
    removed = [{"Untagged": "a:1"}, {"Untagged": "a@sha256:1"}, {"Deleted": "sha256:1"}]
    nas.instead["Image prune"] = ok({"ImagesDeleted": removed, "SpaceReclaimed": 1048576})
    assert await nas.run(delete_unused_images) == (
        "Deleted these names, and any unused image without one, which freed 1 MiB: a:1."
    )
    removed.append({"Untagged": "b:2"})
    assert "1 MiB:\n  a:1\n  b:2" in await nas.run(delete_unused_images)
    nas.instead["Image prune"] = ok({"ImagesDeleted": [{"Deleted": "sha256:1"}]})
    assert await nas.run(delete_unused_images) == "Deleted images without a name."
    nas.instead["Image prune"] = ok({"ImagesDeleted": None, "SpaceReclaimed": 0})
    assert "no unused image" in await nas.run(delete_unused_images)
    nas.instead["Image prune"] = err(117)
    assert "117" in (await nas.error(delete_unused_images))["message"]


# --- export and import -------------------------------------------------------------


async def test_an_export_that_outlasts_the_call() -> None:
    nas = Images()
    nas.steps = [ok({"finished": False})]
    text = await nas.run(export_container_image, "app", "/docker")
    assert "still writing app:latest" in text


@pytest.mark.parametrize("version", VERSIONS)
async def test_exporting(version: str) -> None:
    nas = Images(version)

    def done() -> Any:
        nas.files.append("app(latest)-1.syno.tar")
        return ok({"finished": True})

    nas.steps = [ok({"finished": False}), done]
    text = await nas.run(export_container_image, "app", "/docker/")
    assert text == "Exported app:latest to: /docker/app(latest)-1.syno.tar."
    assert nas.sent["export"] == {"repo": "app", "tag": "latest", "path": "/docker"}


async def test_two_exports_at_once() -> None:
    nas = Images()
    nas.images[0]["repository"] = "ghcr.io/vt/app"
    mine, other = "ghcr-io-vt-app(latest).syno.tar", "free(1).syno.tar"

    def done() -> Any:
        nas.files += [other, mine]
        return ok({"finished": None})

    nas.steps = [done]
    text = await nas.run(export_container_image, "ghcr.io/vt/app", "/docker")
    assert text == f"Exported ghcr.io/vt/app:latest to: /docker/{mine}."
    again = "ghcr-io-vt-app(latest)-1.syno.tar"
    nas.files, nas.steps = [], [lambda: nas.files.extend([mine, again]) or ok({})]
    text = await nas.run(export_container_image, "ghcr.io/vt/app", "/docker")
    assert "One of these files is this export" in text and mine in text and again in text


@pytest.mark.parametrize(
    ("repository", "tag", "file"),  # as DSM wrote them
    [
        ("ghcr.io/some/thing", "1.0_x", "ghcr-io-some-thing(1-0_x).syno.tar"),
        ("localhost:5000/vt_a", "1", "localhost(5000-vt_a(1).syno.tar"),
    ],
)
async def test_an_exports_file_name(repository: str, tag: str, file: str) -> None:
    nas = Images()
    nas.images[0] |= {"repository": repository, "tags": [tag]}
    nas.steps = [lambda: nas.files.append(file) or ok({})]
    text = await nas.run(export_container_image, f"{repository}:{tag}", "/docker")
    assert text == f"Exported {repository}:{tag} to: /docker/{file}."


@pytest.mark.parametrize(
    "other", ["free(1).syno.tar", "app-latest-x(2).syno.tar", "app(latest-2).syno.tar"]
)
async def test_a_failed_export_isnt_another_ones_file(other: str) -> None:
    nas = Images()
    nas.steps = [lambda: nas.files.append(other) or err(117)]
    error = await nas.error(export_container_image, "app", "/docker")
    assert "none of the new files in /docker has the image's name" in error["message"]
    assert error["valid"] == [f"/docker/{other}"]


async def test_an_export_that_failed() -> None:
    nas = Images()
    nas.steps = [err(117)]  # the task is gone
    error = await nas.error(export_container_image, "app", "/docker")
    assert "no new .syno.tar file in /docker" in error["message"]
    nas.steps = [err(1004)]
    error = await nas.error(export_container_image, "app", "/docker")
    assert "couldn't finish the export of app:latest" in error["message"]
    assert error["code"] == "unavailable" and "list_container_events" in error["suggestion"]
    said = json.dumps({"message": "No such image: app:latest"})
    nas.instead["Image export"] = err(1202)
    nas.instead["Image export"]["error"]["errors"] = {"errors": said}
    error = await nas.error(export_container_image, "app", "/docker")
    assert "Docker refused: No such image: app:latest." in error["message"]
    nas.instead["Image export"] = err(3320)
    nas.instead["Image export"]["error"]["errors"] = {"errors": "", "minSize": 1048576}
    error = await nas.error(export_container_image, "app", "/docker")
    assert "enough space for it in /docker. It needs 1 MiB. Nothing was" in error["message"]
    assert error["code"] == "disk_full"
    nas.instead["Image export"]["error"]["errors"] = {"errors": ""}
    error = await nas.error(export_container_image, "app", "/docker")
    assert "enough space for it in /docker. Nothing was" in error["message"]
    nas.instead["Image export"] = err(117)
    assert "117" in (await nas.error(export_container_image, "app", "/docker"))["message"]
    nas.instead[FILES] = err(408)
    error = await nas.error(export_container_image, "app", "/nosuch")
    assert error["code"] == "not_found" and error["param"] == "folder"
    nas.instead[FILES] = err(105)
    assert (await nas.error(export_container_image, "app", "/docker"))["code"] != "not_found"


@pytest.mark.parametrize("version", VERSIONS)
async def test_importing(version: str) -> None:
    nas = Images(version)

    def load(query: dict[str, str]) -> Any:
        nas.sent["import"] = json.loads(query["path"])
        nas.images.append({"repository": "new", "tags": ["1", "2"], "id": NEW})
        nas.images[1]["id"] = NEW
        return {"success": True}

    nas.instead["Image import"] = load
    text = await nas.run(import_container_image, "/docker/a.tar")
    assert text == (
        "Imported:\n  new:1\n  new:2\nNow the file's image, not the one it was before: free:1.\n"
        "What a name stood for before is still on the NAS, and containers made from it stay on it."
    )
    assert nas.sent["import"] == "/docker/a.tar"
    nas.instead["Image import"] = {"success": True}
    assert "had its image already" in await nas.run(import_container_image, "/docker/a.tar")

    def untagged(_: dict[str, str]) -> Any:
        nas.images.append({"repository": "<none>", "tags": ["<none>"], "id": "sha256:9"})
        return {"success": True}

    nas.instead["Image import"] = untagged
    text = await nas.run(import_container_image, "/docker/a.tar")
    assert text.startswith("Imported an image without a name.")
    for code in (1403, 117):
        nas.instead["Image import"] = err(code)
        error = await nas.error(import_container_image, "/docker/a.tar")
        assert error["code"] == "not_found" and error["param"] == "file"
    nas.instead["Image import"] = err(101)
    assert "101" in (await nas.error(import_container_image, "/docker/a.tar"))["message"]


@pytest.mark.parametrize(
    "path", ["", "docker/a", "/home", "/Home/a", "/docker/../a", "/docker//a", "/docker/a\n"]
)
async def test_paths_that_arent(path: str) -> None:
    nas = Images()
    for tool, arguments in (
        (export_container_image, ("app", path)),
        (import_container_image, (path,)),
    ):
        error = await nas.error(tool, *arguments)
        assert error["code"] == "invalid_parameter" and nas.seen == []


async def test_a_folder_in_the_homes_share() -> None:
    nas = Images()
    nas.instead["Image import"] = lambda q: nas.sent.update(q) or {"success": True}
    await nas.run(import_container_image, "/homes/jane/a.tar")
    assert json.loads(nas.sent["path"]) == "/homes/jane/a.tar"


# --- what every one does when DSM stops answering ----------------------------------

ALL: list[tuple[Any, tuple[str, ...], str]] = [
    (delete_container_image, ("free:1",), "delete"),
    (delete_unused_images, (), "prune"),
    (export_container_image, ("app", "/docker"), "export"),
    (import_container_image, ("/docker/a.tar",), "import"),
]


@pytest.mark.parametrize(("tool", "arguments", "method"), ALL)
async def test_no_answer(tool: Any, arguments: tuple[str, ...], method: str) -> None:
    nas = Images()
    nas.instead[f"Image {method}"] = httpx.ReadTimeout("x")
    error = await nas.error(tool, *arguments)
    assert error["code"] == "timeout" and "goes on without this call" in error["message"]
    assert ("list_container_events" in error["suggestion"]) == (method == "export")
    nas.instead[f"Image {method}"] = err(105)
    assert (await nas.error(tool, *arguments))["code"] == "permission_denied"


@pytest.mark.parametrize("answer", [httpx.ReadTimeout("x"), err(1202), 502])
@pytest.mark.parametrize(("tool", "arguments", "method"), [ALL[0], ALL[3]])
async def test_unread_afterward(
    answer: Any, tool: Any, arguments: tuple[str, ...], method: str
) -> None:
    nas = Images()

    def then(_: dict[str, str]) -> Any:
        nas.instead["Image list"] = answer
        return ok({"task_id": TASK})

    nas.instead[f"Image {method}"] = then
    error = await nas.error(tool, *arguments)
    assert "couldn't be read afterward" in error["message"], error
    assert (error["code"] == "timeout") == isinstance(answer, httpx.ReadTimeout), error


@pytest.mark.parametrize("answer", [httpx.ReadTimeout("x"), err(1202), 502, err(105)])
async def test_a_task_that_cant_be_followed(answer: Any) -> None:
    nas = Images()
    nas.steps = [answer]
    error = await nas.error(export_container_image, "app", "/docker")
    assert "couldn't be read afterward" in error["message"]


async def test_the_last_read_fails() -> None:
    nas = Images()
    nas.steps = [lambda: nas.instead.update({FILES: err(105)}) or ok({"finished": True})]
    error = await nas.error(export_container_image, "app", "/docker")
    assert "/docker couldn't be read afterward" in error["message"]
