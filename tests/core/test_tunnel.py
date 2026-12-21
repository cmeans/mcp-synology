"""A proxy that never opens its tunnel fails a transfer at the connect timeout (#928)."""

from __future__ import annotations

import asyncio
import contextlib
import time
from typing import TYPE_CHECKING, Any

import httpx
import pytest

from mcp_synology.core.client import DsmClient
from mcp_synology.core.client.calls import dsm_call_of, transfer_timeout_of
from mcp_synology.core.client.catalog import ApiCatalog
from mcp_synology.core.client.tunnel import tunnel_limit
from mcp_synology.core.errors import DsmTimeoutError
from mcp_synology.core.state import ApiInfoEntry
from tests.core import test_tls
from tests.virtual_clock import VirtualClock

if TYPE_CHECKING:
    from collections.abc import AsyncIterator
    from pathlib import Path

nas = test_tls.nas  # a local HTTPS server

_APIS = {
    api: ApiInfoEntry(path="entry.cgi", min_version=1, max_version=2)
    for api in ("SYNO.Foto.Upload.Item", "SYNO.DownloadStation2.Task", "SYNO.Foto.Thumbnail")
}


@pytest.fixture(autouse=True)
def _only_our_proxy(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"):
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.lower(), raising=False)


@contextlib.asynccontextmanager
async def _proxy(answer: Any, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[None]:
    """A local proxy, set as HTTPS_PROXY, that hands each connection to ``answer`` once it has
    read the CONNECT."""

    async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            head = await reader.readuntil(b"\r\n\r\n")
            assert head.startswith(b"CONNECT "), head
            await answer(reader, writer)
        finally:
            writer.close()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    monkeypatch.setenv("HTTPS_PROXY", f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}")
    try:
        yield
    finally:
        server.close()


async def _transfer(client: DsmClient, call: str, tmp_path: Path, timeout: float) -> Any:
    local = tmp_path / "a.torrent"
    local.write_bytes(b"a")
    if call == "download":
        return await client.download_binary(
            "SYNO.Foto.Thumbnail", "get", 2, {}, tmp_path / "t", timeout=timeout
        )
    api, method = {
        "upload": ("SYNO.Foto.Upload.Item", "upload_to_folder"),
        "torrent": ("SYNO.DownloadStation2.Task", "create"),
    }[call]
    return await client.upload_multipart(
        api, method, 1, {}, file_path=local, filename="a", creates=call == "torrent",
        timeout=timeout,
    )  # fmt: skip


@pytest.mark.parametrize("call", ["upload", "torrent", "download"])
async def test_a_proxy_that_never_answers(
    call: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ConnectTimeout, which callers read as nothing sent, not the transfer's ReadTimeout. The
    transfer's own limit is long enough to tell the two apart, and short if this regresses."""

    async def silent(reader: asyncio.StreamReader, _: asyncio.StreamWriter) -> None:
        assert await reader.read() == b"", "the client sent something before the tunnel opened"

    async with (
        _proxy(silent, monkeypatch),
        DsmClient("https://nas.invalid:5001", timeout=1) as client,
    ):
        client.apis = ApiCatalog(_APIS)
        with pytest.raises((httpx.ConnectTimeout, DsmTimeoutError)) as raised:
            await _transfer(client, call, tmp_path, 10)
    error = raised.value
    if call == "torrent":  # a create words any failed connection itself (#154)
        assert isinstance(error, DsmTimeoutError) and "(ConnectTimeout)" in str(error)
    else:
        assert type(error) is httpx.ConnectTimeout
        assert str(error) == "the proxy didn't open a tunnel within 1 s"
        assert transfer_timeout_of(error) == 10.0
        assert dsm_call_of(error) is not None


async def test_the_limit_ends_when_the_tunnel_opens(
    nas: test_tls.Nas, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A NAS slower than the connect timeout, behind a proxy that opened its tunnel, still gets
    the transfer's own limit."""
    respond = test_tls._Handler.do_GET

    def slow(handler: test_tls._Handler) -> None:
        time.sleep(1.5)
        respond(handler)

    monkeypatch.setattr(test_tls._Handler, "do_POST", slow, raising=False)

    async def relay(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        up_reader, up_writer = await asyncio.open_connection("127.0.0.1", nas.port)
        writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")

        async def copy(source: asyncio.StreamReader, to: asyncio.StreamWriter) -> None:
            with contextlib.suppress(ConnectionError):
                while data := await source.read(65536):
                    to.write(data)
                    await to.drain()

        back = asyncio.create_task(copy(up_reader, writer))
        await copy(reader, up_writer)
        up_writer.close()
        await back

    nas_url = f"https://127.0.0.1:{nas.port}"
    async with (
        _proxy(relay, monkeypatch),
        DsmClient(nas_url, verify_ssl=False, timeout=1) as client,
    ):
        client.apis = ApiCatalog(_APIS)
        assert await _transfer(client, "upload", tmp_path, 30) == {}


async def test_only_connect_is_limited(monkeypatch: pytest.MonkeyPatch) -> None:
    """A request with no tunnel to open has no limit from here, however slow."""
    VirtualClock(monkeypatch)
    async with tunnel_limit(httpx.Timeout(300, connect=30)) as extensions:
        request = httpx.Request("POST", "https://nas.invalid/")
        await extensions["trace"]("http11.send_request_headers.started", {"request": request})
        await asyncio.sleep(290)
