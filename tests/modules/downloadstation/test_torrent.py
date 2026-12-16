"""Tests for modules/downloadstation/torrent.py."""

from __future__ import annotations

from typing import TYPE_CHECKING

import httpx
import pytest
import respx

from mcp_synology.core.errors import ApiNotFoundError, SynologyError
from mcp_synology.modules.downloadstation.torrent import create_with_file
from tests.conftest import BASE_URL, make_api_cache, make_client

if TYPE_CHECKING:
    from pathlib import Path


class TestCreateWithFile:
    """Multipart torrent upload via SYNO.DownloadStation2.Task.create (#123 bug 6:
    the v1 multipart path returns 101 on DSM 7.2.2 in every variant)."""

    @pytest.mark.parametrize(
        ("failure", "code"),
        [
            (httpx.ReadTimeout("slow"), "timeout"),
            (httpx.ConnectTimeout(""), "timeout"),
            (httpx.ConnectError(""), "unavailable"),
        ],
    )
    @respx.mock
    async def test_transport_failure_raises_structured_non_retryable_error(
        self, tmp_path: Path, failure: Exception, code: str
    ) -> None:
        """#154: like URI create, a torrent upload that fails in transport must
        not escape as a raw (possibly empty) httpx error or invite a retry."""
        client = make_client(make_api_cache())
        torrent = tmp_path / "x.torrent"
        torrent.write_bytes(b"x")
        respx.post(f"{BASE_URL}/webapi/entry.cgi").mock(side_effect=failure)
        async with client:
            with pytest.raises(SynologyError) as exc:
                await create_with_file(client, torrent)
        assert exc.value.error_code.value == code
        assert exc.value.retryable is False
        assert str(exc.value)  # never empty, unlike ConnectTimeout('')
        assert "check" in (exc.value.suggestion or "")

    @respx.mock
    async def test_http_5xx_raises_structured_non_retryable_error(self, tmp_path: Path) -> None:
        client = make_client(make_api_cache())
        torrent = tmp_path / "x.torrent"
        torrent.write_bytes(b"x")
        respx.post(f"{BASE_URL}/webapi/entry.cgi").respond(status_code=502)
        async with client:
            with pytest.raises(SynologyError) as exc:
                await create_with_file(client, torrent)
        assert exc.value.error_code.value == "unavailable"
        assert exc.value.retryable is False
        assert "502" in str(exc.value)

    @respx.mock
    async def test_ds2_multipart_shape(self, tmp_path: Path) -> None:
        client = make_client(make_api_cache())
        client.sid = "the-sid"
        torrent = tmp_path / "ubuntu.torrent"
        torrent.write_bytes(b"d4:infod6:lengthi100eee")
        route = respx.post(f"{BASE_URL}/webapi/entry.cgi").respond(
            json={"success": True, "data": {"list_id": [], "task_id": ["dbid_1"]}}
        )
        async with client:
            data = await create_with_file(client, torrent, destination="writable")
        assert data == {"list_id": [], "task_id": ["dbid_1"]}
        request = route.calls.last.request
        assert not request.url.params
        assert request.headers["cookie"] == "id=the-sid"
        body = request.content
        for name, value in [
            ("api", b"SYNO.DownloadStation2.Task"),
            ("version", b"2"),
            ("method", b"create"),
            ("type", b'"file"'),
            ("file", b'["torrent"]'),
            ("destination", b'"writable"'),
            ("create_list", b"false"),
            ("size", str(torrent.stat().st_size).encode()),
        ]:
            assert f'name="{name}"\r\n\r\n'.encode() + value in body, name
        assert b'name="torrent"; filename="ubuntu.torrent"' in body
        # DSM reads multipart fields in order; the file part must be last.
        assert body.rindex(b'name="torrent"') > body.rindex(b'name="size"')

    @respx.mock
    async def test_destination_omitted_when_not_given(self, tmp_path: Path) -> None:
        client = make_client(make_api_cache())
        torrent = tmp_path / "x.torrent"
        torrent.write_bytes(b"x")
        route = respx.post(f"{BASE_URL}/webapi/entry.cgi").respond(
            json={"success": True, "data": {"list_id": [], "task_id": ["dbid_2"]}}
        )
        async with client:
            await create_with_file(client, torrent)
        assert b'name="destination"' not in route.calls.last.request.content

    async def test_ds2_task_absent_raises_api_not_found(self, tmp_path: Path) -> None:
        cache = make_api_cache()
        del cache["SYNO.DownloadStation2.Task"]
        client = make_client(cache)
        torrent = tmp_path / "x.torrent"
        torrent.write_bytes(b"x")
        async with client:
            with pytest.raises(ApiNotFoundError):
                await create_with_file(client, torrent)

    @respx.mock
    async def test_dsm_error_raises_typed_exception(self, tmp_path: Path) -> None:
        from mcp_synology.core.downloadstation_errors import DownloadStationError

        client = make_client(make_api_cache())
        torrent = tmp_path / "bad.torrent"
        torrent.write_bytes(b"not a torrent")
        respx.post(f"{BASE_URL}/webapi/entry.cgi").respond(
            json={"success": False, "error": {"code": 400}}
        )
        async with client:
            with pytest.raises(DownloadStationError, match="upload"):
                await create_with_file(client, torrent)

    @respx.mock
    async def test_session_error_triggers_one_reauth_retry(self, tmp_path: Path) -> None:
        client = make_client(make_api_cache())
        torrent = tmp_path / "fine.torrent"
        torrent.write_bytes(b"d4:infod6:lengthi100eee")
        reauths = 0

        async def fake_reauth() -> None:
            nonlocal reauths
            reauths += 1
            client.sid = "new_sid"

        client.set_re_auth_callback(fake_reauth)
        respx.post(f"{BASE_URL}/webapi/entry.cgi").mock(
            side_effect=[
                httpx.Response(200, json={"success": False, "error": {"code": 106}}),
                httpx.Response(200, json={"success": True, "data": {"task_id": ["dbid_3"]}}),
            ]
        )
        async with client:
            data = await create_with_file(client, torrent)
        assert data == {"task_id": ["dbid_3"]}
        assert reauths == 1
