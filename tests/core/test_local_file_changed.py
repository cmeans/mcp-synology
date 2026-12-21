"""A local file that grows or shrinks while it's being uploaded (#947)."""

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING, Any

import pytest
import respx
from mcp.server.mcpserver.exceptions import ToolError

from mcp_synology.core.client import DsmClient, uploads
from mcp_synology.core.client.catalog import ApiCatalog
from mcp_synology.core.errors import LocalFileChangedError
from mcp_synology.modules.downloadstation.tasks import create_download
from mcp_synology.modules.filestation.transfer import upload_file
from mcp_synology.modules.photos.transfer import upload_photos
from tests.conftest import BASE_URL, make_api_cache
from tests.modules.photos import dsm as photos

if TYPE_CHECKING:
    from pathlib import Path

SIZE = 300_000


def _change_while_read(monkeypatch: pytest.MonkeyPatch, size: int) -> None:
    """The next upload's file becomes ``size`` bytes long after its first read."""

    class Changing:
        def __init__(self, path: Path) -> None:
            self._path = path
            self._fh = open(path, "rb")  # noqa: SIM115 - the code under test closes it
            self._changed = False

        def __getattr__(self, name: str) -> Any:
            return getattr(self._fh, name)

        def read(self, n: int = -1) -> bytes:
            data = self._fh.read(n)
            if not self._changed:
                self._changed = True
                with open(self._path, "r+b") as other:
                    other.truncate(size)
            return data

    monkeypatch.setattr(uploads, "open", lambda path, _mode: Changing(path), raising=False)


CHANGES = pytest.mark.parametrize("size", [SIZE + 100_000, SIZE + 1, 100_000, SIZE - 1])


@CHANGES
@pytest.mark.parametrize("creates", [True, False])
async def test_the_upload_stops_before_its_end(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, size: int, creates: bool
) -> None:
    """Over a real connection: h11 refuses a body that doesn't fit its Content-Length."""
    got = asyncio.get_running_loop().create_future()

    async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        head = await reader.readuntil(b"\r\n\r\n")
        length = int(head.lower().split(b"content-length:")[1].split(b"\r\n")[0])
        got.set_result((length, await reader.read()))  # until the client closes it
        writer.close()

    server = await asyncio.start_server(serve, "127.0.0.1", 0, limit=2**20)
    local = tmp_path / "log.txt"
    local.write_bytes(b"x" * SIZE)
    _change_while_read(monkeypatch, size)
    client = DsmClient(base_url=f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}")
    client.apis = ApiCatalog(make_api_cache())
    try:
        async with client:
            with pytest.raises(LocalFileChangedError):
                await client.upload_multipart(
                    "SYNO.FileStation.Upload", "upload", 2, {}, file_path=local,
                    filename="log.txt", creates=creates,
                )  # fmt: skip
            length, body = await asyncio.wait_for(got, 10)
    finally:
        server.close()
    assert len(body) < length
    assert not body.endswith(b"--\r\n")  # the multipart body's end


def _envelope(error: ToolError) -> dict[str, Any]:
    text = str(error)
    return json.loads(text[text.index("{") :])["error"]  # type: ignore[no-any-return]


@CHANGES
@pytest.mark.parametrize("tool", ["upload_file", "create_download"])
@respx.mock
async def test_the_reply_says_the_file_changed(
    tool: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mock_client: DsmClient, size: int
) -> None:
    respx.get(url__startswith=f"{BASE_URL}/webapi/").respond(
        json={"success": True, "data": {"default_destination": "downloads"}}
    )
    respx.post(f"{BASE_URL}/webapi/entry.cgi").respond(json={"success": True, "data": {}})
    local = tmp_path / "a.torrent"
    local.write_bytes(b"x" * SIZE)
    _change_while_read(monkeypatch, size)
    with pytest.raises(ToolError) as exc:
        if tool == "upload_file":
            await upload_file(mock_client, local_path=str(local), dest_folder="/video")  # type: ignore[arg-type]
        else:
            await create_download(mock_client, torrent_file_path=str(local))
    error = _envelope(exc.value)
    assert (error["code"], error["retryable"]) == ("filesystem_error", True)
    assert "the local file didn't match the size it had" in error["message"]
    assert error["suggestion"] == (
        "Try again once nothing is writing to the file, or upload a copy of it."
    )


@respx.mock
async def test_the_other_photos_are_still_uploaded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = photos.FakePhotos().on(
        "SYNO.Foto.Browse.Folder", "get", 2, photos.captured("folder-get-root")
    )
    fake.multipart = lambda _r: photos.httpx.Response(
        200, json={"success": True, "data": {"action": "new", "id": 41}}
    )
    photos.install(fake)
    paths = [tmp_path / "a.jpg", tmp_path / "b.jpg"]
    for path in paths:
        path.write_bytes(b"x" * SIZE)
    _change_while_read(monkeypatch, SIZE + 1)
    changing = uploads.open  # type: ignore[attr-defined]
    monkeypatch.setattr(
        uploads,
        "open",
        lambda p, mode: changing(p, mode) if p.name == "a.jpg" else open(p, mode),  # noqa: SIM115
    )
    client = photos.make_client()
    async with client:
        out = await upload_photos(
            client, local_paths=[str(p) for p in paths], allowed_roots=[tmp_path], folder_path="/"
        )
    assert out.splitlines()[1:3] == [
        "  a.jpg  failed   the local file didn't match the size it had when the upload started, so "
        "the upload was stopped. Try again once nothing is writing to the file, or upload a copy "
        "of it.",
        "  b.jpg  new      id 41",
    ]
