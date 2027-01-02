"""Deleting, exporting and importing the images on the NAS.

DSM's answers say little: a refused delete gives no reason, and an export doesn't name its file.
So each tool reads the NAS again afterward (docs/specs/containers-module-spec.md, "Changing
images")."""

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING, Any

import httpx
from mcp.server.mcpserver.exceptions import ToolError

from mcp_synology.core.display import shown
from mcp_synology.core.dsm_values import as_dict, dicts, dsm_str
from mcp_synology.core.errors import ErrorCode, SynologyError
from mcp_synology.core.formatting import format_size, path_list, synology_error_response
from mcp_synology.core.nas_paths import check_parts
from mcp_synology.modules.containers.control import ContainerCall, docker_message
from mcp_synology.modules.containers.helpers import (
    IMAGE,
    is_71,
    is_id,
    raw_ask,
    read_containers,
    refuse_empty,
    why,
)
from mcp_synology.modules.containers.images import (
    UNTAGGED,
    pick_image,
    read_images,
    short_id,
    tags_of,
    users_of,
)
from mcp_synology.modules.containers.making import HOME, HOME_ADVICE

if TYPE_CHECKING:
    from mcp_synology.core.client import DsmClient

FILES = "SYNO.FileStation.List"
_POLL = 1.0
_RESERVE = 10.0  # kept back for the read after an export
_NO_TASK = 117
_EXPORT_FAILED = 1004
_IN_USE = 1400  # DSM 7.1's, for a tag
_BAD_FILE = 1403
_NO_SPACE = 3320
_NO_FILE = 408  # File Station's
_SUFFIX = ".syno.tar"
_IN_A_FILE = str.maketrans("/.:", "--(")  # DSM's file name for repository:tag, before a ")"


def image_names(image: dict[str, Any]) -> list[str]:
    return [f"{image.get('repository')}:{t}" for t in tags_of(image) if t != UNTAGGED]


def _every_name(images: list[dict[str, Any]]) -> dict[str, str]:
    """Each name on the NAS and the ID it stands for."""
    return {n: str(i.get("id")) for i in images for n in image_names(i)}


class ImageCall(ContainerCall):
    """One write tool's call on the images."""

    api = IMAGE
    look = "list_container_images"

    async def images(self) -> list[dict[str, Any]]:
        return await self.deadline.cut(read_images(self.client, self.operation))

    async def containers(self) -> list[dict[str, Any]]:
        return await self.deadline.cut(read_containers(self.client, self.operation))

    async def choose(
        self, image: str, images: list[dict[str, Any]], nameless: bool = False
    ) -> tuple[dict[str, Any], str]:
        """The image the caller means, and its tag; ``name`` is then ``repository:tag``.
        ``nameless``: one without a tag will do, by its ID, where DSM takes that."""
        wanted = refuse_empty(self.operation, "image", image)
        found, tag = pick_image(self.operation, wanted, images)
        same = [n for i in images if i.get("id") == found.get("id") for n in image_names(i)]
        if tag == UNTAGGED and nameless and not is_71(self.client):
            if not is_id(wanted, found.get("id")):
                self.refuse(
                    "an image without a tag goes by its ID. Nothing was changed.",
                    "Give the ID that's meant.",
                    ErrorCode.INVALID_PARAMETER,
                    param="image",
                    value=image,
                    valid=[short_id(i) for i in images if UNTAGGED in (tags_of(i) or [UNTAGGED])],
                )
            self.name = f"the image {short_id(found)}"
            return found, tag
        if tag == UNTAGGED:
            self.refuse(
                "that image has no tag, which this needs. Nothing was changed.",
                "Tell the user: DSM does this by an image's tag.",
                ErrorCode.NOT_SUPPORTED,
                param="image",
                value=image,
            )
        if is_id(wanted, found.get("id")) and len(same) > 1:
            self.refuse(
                "that image has more than one name. Nothing was changed.",
                "Give the one that's meant.",
                ErrorCode.INVALID_PARAMETER,
                param="image",
                value=image,
                valid=same,
            )
        self.name = f"{found.get('repository')}:{tag}"
        return found, tag

    def needs_72(self) -> None:
        if is_71(self.client):
            self.refuse(
                "DSM 7.1's Docker package can't do that.",
                "It needs DSM 7.2 or later, which has Container Manager.",
                ErrorCode.NOT_SUPPORTED,
            )

    async def read(self) -> list[dict[str, Any]]:
        """The images after a change DSM accepted."""
        try:
            return await self.images()
        except httpx.TransportError as e:
            self._unread(why(e), True)
        except ToolError:
            self._unread("Container Manager stopped answering", False)

    async def follow_export(self, task: str) -> bool:
        """Waits for an export; False when it's still at work and time has run out. One that failed
        is refused, unless DSM has forgotten it: it does soon after the end, whatever that was."""
        while self.deadline.has(_RESERVE + _POLL):
            params = {"task_id": dsm_str(task)}
            call = raw_ask(self.client, self.operation, IMAGE, "pull_status", params)
            try:
                status = as_dict(await self.deadline.cut(call))
            except SynologyError as e:
                if e.code == _NO_TASK:
                    return True
                if e.code == _EXPORT_FAILED:
                    self.refuse(
                        f"DSM couldn't finish {self.name} (code {e.code}).",
                        "list_container_events may show why. DSM may not be able to write in the "
                        "folder, or the image's name may be too long for a file.",
                    )
                self._unread(why(e), False)
            except httpx.TransportError as e:
                self._unread(why(e), True)
            except ToolError:
                self._unread("Container Manager stopped answering", False)
            if status.get("finished") is not False:
                return True
            await asyncio.sleep(_POLL)
        return False

    async def files(self, folder: str, param: str) -> set[str]:
        """The names of the image files in a NAS folder."""
        version = self.client.apis.negotiate_version(FILES, max_version=2)
        params = {
            "folder_path": dsm_str(folder),
            "pattern": json.dumps(f"*{_SUFFIX}"),
            "filetype": json.dumps("file"),
            "limit": "0",
        }
        try:
            reply = await self.deadline.cut(
                self.client.request(FILES, "list", version=version, params=params)
            )
        except SynologyError as e:
            if e.code != _NO_FILE:
                synology_error_response(self.operation, e)
            self.refuse(
                f"DSM doesn't find the folder {folder!r} on the NAS.",
                "Start with a shared folder, such as /docker. list_shares names them.",
                ErrorCode.NOT_FOUND,
                param=param,
                value=folder,
            )
        return {str(f.get("name")) for f in dicts(as_dict(reply).get("files"))}


# --- delete ------------------------------------------------------------------------


async def delete_container_image(client: DsmClient, image: str) -> str:
    call = ImageCall(client, "Delete container image")
    images = await call.images()
    found, tag = await call.choose(image, images, nameless=True)
    users = users_of(found, await call.containers())
    wanted = [{"repository": found.get("repository"), "tags": [tag]}]
    if tag == UNTAGGED:
        wanted = [{"identity": found.get("id")}]
    code: object = None
    try:
        reply = as_dict(await call.send("delete", {"images": json.dumps(wanted)}))
    except SynologyError as e:
        if e.code is None or e.code < 1000:
            synology_error_response(call.operation, e)
        code = e.code
    else:
        # DSM 7.1 answers success, with a code for each tag, and the containers that use it.
        tags = as_dict(as_dict(reply.get("image_objects")).get(str(found.get("repository"))))
        answer = as_dict(tags.get(tag))
        code = answer.get("error")
        users = list(dict.fromkeys([*users, *map(str, answer.get("containers") or [])]))
    images = await call.read()
    left = _every_name(images)
    if call.name in left or (
        tag == UNTAGGED and any(i.get("id") == found.get("id") for i in images)
    ):
        if users or code == _IN_USE:
            call.refuse(
                f"{call.name} is used by {', '.join(users) or 'a container'}, and a stopped "
                "container counts too. Nothing was deleted.",
                "It can go once no container uses it. delete_container deletes one: ask the user "
                "first.",
            )
        given = f" (code {code})" if code else ""
        call.refuse(
            f"DSM didn't delete {call.name}, and gives no reason{given}.",
            "list_container_events may show it.",
        )
    others = [n for n, i in left.items() if i == str(found.get("id"))]
    if others:
        return (
            f"Deleted the name {call.name}. The image is still there as {', '.join(others)}, so "
            "no space was freed."
        )
    return f"Deleted {call.name}."


async def delete_unused_images(client: DsmClient) -> str:
    call = ImageCall(client, "Delete unused images")
    call.needs_72()
    call.name = "the unused images"
    try:
        reply = as_dict(await call.send("prune", {}))
    except SynologyError as e:
        synology_error_response(call.operation, e)
    removed = dicts(reply.get("ImagesDeleted"))
    names = [str(r["Untagged"]) for r in removed if r.get("Untagged")]
    names = [n for n in names if "@" not in n]
    if not removed:
        return "There was no unused image. Nothing was deleted."
    size = reply.get("SpaceReclaimed")
    freed = f", which freed {format_size(size)}" if isinstance(size, int) else ""
    if not names:
        return f"Deleted images without a name{freed}."
    return path_list(f"Deleted these names, and any unused image without one{freed}", names)


# --- export and import -------------------------------------------------------------


def nas_path(call: ContainerCall, path: str, param: str, example: str) -> str:
    refuse_empty(call.operation, param, path)  # a path is taken exactly, spaces and all
    if not path.startswith("/"):
        call.refuse(
            f"{param} isn't a path on the NAS.",
            f"Write it out from the shared folder: {example}.",
            ErrorCode.INVALID_PARAMETER,
            param=param,
            value=path,
        )
    if HOME.match(path):
        call.refuse(
            "Container Manager doesn't take /home: each user sees their own folder under that "
            "name.",
            HOME_ADVICE,
            ErrorCode.INVALID_PARAMETER,
            param=param,
            value=path,
        )
    return check_parts(path, param, f"Write it out from the shared folder: {example}.")


async def export_container_image(client: DsmClient, image: str, folder: str) -> str:
    call = ImageCall(client, "Export container image")
    path = nas_path(call, folder, "folder", "/docker/images")
    found, tag = await call.choose(image, await call.images())
    before = await call.files(path, "folder")
    what, where = call.name, shown(path)
    call.name, call.look = f"the export of {what}", "list_container_events"
    params = {
        "repo": dsm_str(str(found.get("repository"))),
        "tag": dsm_str(tag),
        "path": dsm_str(path),
    }
    try:
        started = as_dict(await call.send("export", params))
    except SynologyError as e:
        if e.code == _NO_SPACE:
            size = as_dict(e.details).get("minSize")
            needs = f" It needs {format_size(size)}." if isinstance(size, int) else ""
            call.refuse(
                f"there isn't enough space for it in {where}.{needs} Nothing was written.",
                "Ask the user for a folder on another volume, or to make room.",
                ErrorCode.DISK_FULL,
            )
        if not (said := docker_message(e)):
            synology_error_response(call.operation, e)
        call.refuse(f"Docker refused: {said.rstrip('.')}.", "Tell the user Docker's reason.")
    if not await call.follow_export(str(started.get("task_id") or "")):
        return (
            f"The NAS is still writing {what} to a {_SUFFIX} file in {where}. It goes on "
            "without this call, and can't be stopped from here. The file is there before it's "
            "whole: don't use it before list_container_events shows this export."
        )
    try:
        new = sorted(await call.files(path, "folder") - before)
    except (httpx.TransportError, ToolError):
        call.refuse(
            f"The export has ended, but {where} couldn't be read afterward.",
            "Look there for the file before trying again.",
        )
    if not new:
        call.refuse(
            f"The export has ended, but there's no new {_SUFFIX} file in {where}.",
            "list_container_events may show why.",
        )
    # Another export into the folder may have made one at the same time.
    name = what.translate(_IN_A_FILE) + ")"
    mine = [shown(f"{path}/{n}") for n in new if n.startswith(name)]
    if not mine:
        call.refuse(
            f"The export has ended, but none of the new files in {where} has the image's name.",
            "Another export may have made them. list_container_events may show what happened.",
            valid=[shown(f"{path}/{n}") for n in new],
        )
    if len(mine) > 1:
        return path_list(
            f"Exported {what}. One of these files is this export. Another export may still be "
            "writing the rest",
            mine,
        )
    return path_list(f"Exported {what} to", mine)


async def import_container_image(client: DsmClient, file: str) -> str:
    call = ImageCall(client, "Import container image")
    path = nas_path(call, file, "file", "/docker/images/app.tar")
    call.name = "the import"
    had = await call.images()
    before = _every_name(had)
    try:
        await call.send("import", {"path": dsm_str(path)})
    except SynologyError as e:
        if e.code not in (_BAD_FILE, _NO_TASK):
            synology_error_response(call.operation, e)
        call.refuse(
            f"DSM finds no image in {path!r}: there's no such file, or it isn't one Docker or "
            "Container Manager exported.",
            "Check the path with list_files. It's a file on the NAS: upload_file puts one there.",
            ErrorCode.NOT_FOUND,
            param="file",
            value=file,
        )
    images = await call.read()
    after = _every_name(images)
    new = [n for n in after if n not in before]
    moved = [n for n, i in after.items() if before.get(n, i) != i]
    parts = [path_list("Imported", new)] if new else []
    if moved:
        parts.append(path_list("Now the file's image, not the one it was before", moved))
        parts.append(
            "What a name stood for before is still on the NAS, and containers made from it stay "
            "on it."
        )
    ids = {str(i.get("id")) for i in had}
    if not parts and any(str(i.get("id")) not in ids for i in images):
        return "Imported an image without a name. list_container_images shows its ID."
    return "\n".join(parts) or (
        "DSM imported the file, but no image name is new. The NAS had its image already, or it "
        "has no name, and then Container Manager may not list it."
    )
