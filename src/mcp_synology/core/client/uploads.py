"""File uploads, as multipart POSTs."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, BinaryIO

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Iterable
    from pathlib import Path

import httpx

from mcp_synology.core.client.calls import mark_transfer_error
from mcp_synology.core.client.disk import off_the_loop
from mcp_synology.core.client.replies import (
    _check_status,
    _may_have_applied,
    _read_json,
    _undecodable,
)
from mcp_synology.core.client.transport import (
    _SESSION_ERROR_CODES,
    Transport,
    _guarded_post,
    _log_safe,
)
from mcp_synology.core.errors import (
    DsmHttpError,
    DsmReplyError,
    LocalFileChangedError,
    error_detail,
    error_from_code,
    errors_for_log,
)

logger = logging.getLogger(__name__)


class _ReadOffTheLoop(httpx.AsyncByteStream):
    """A multipart body whose file is read in a worker thread: httpx reads it on the event loop,
    so a slow disk or network folder held every other tool call (#910, N5).

    ``length`` is the Content-Length already declared. A file that grew or shrank since gives a
    body of another length: that ends here, before h11 refuses it with an error that names
    neither the file nor the reason (#947). Each chunk waits for the next one, so the multipart
    body's end is never sent after a file that shrank: a server could take it as complete."""

    def __init__(self, body: Iterable[bytes], length: int) -> None:
        self._body = body
        self._length = length

    async def __aiter__(self) -> AsyncIterator[bytes]:
        left = self._length
        held = b""
        chunks = iter(self._body)
        while (chunk := await off_the_loop(next, chunks, None)) is not None:
            left -= len(chunk)
            if left < 0:
                raise LocalFileChangedError
            if held:
                yield held
            held = chunk
        if left:
            raise LocalFileChangedError
        yield held


class Uploads(Transport):
    """Uploading a file."""

    @staticmethod
    def _upload_reply(resp: httpx.Response, label: str, *, creates: bool) -> Any:
        """DSM's answer to an upload. DSM may have stored the file before a proxy's error or a
        page that isn't DSM's (#452)."""
        if creates:  # an HTTP error was refused before this (`_guarded_post`)
            return _read_json(resp, label, may_have_applied=True)
        try:
            _check_status(resp, label)
            return _read_json(resp, label)
        except (DsmHttpError, DsmReplyError) as e:
            _may_have_applied(e)
            raise

    async def upload_multipart(
        self,
        api: str,
        method: str,
        version: int,
        fields: dict[str, str],
        *,
        file_path: Path,
        filename: str,
        file_field: str = "file",
        content_type: str = "application/octet-stream",
        timeout: float = 300.0,
        creates: bool = False,
        _is_retry: bool = False,
    ) -> dict[str, Any]:
        """Upload a file as a multipart POST: File Station's Upload, Photos' Upload.Item,
        Download Station's create from a file.

        ``fields`` are sent as form fields, already encoded as the API expects them
        (JSON-format APIs need JSON-encoded strings); ``api``/``method``/``version`` go
        with them. The file part comes last, named ``file_field``.

        ``creates``: sending it again would make a second item, so a failure to reach DSM (except a
        certificate the connection doesn't trust, #886) or an HTTP error raises a
        ``SynologyError`` that isn't retryable, as ``request_form_post``'s does.

        The file is opened (or re-opened on retry) within this method so the
        stream is always fresh.

        Returns the parsed data dict from the JSON response envelope.
        """
        http = self._get_http_once()  # never reused (#222)

        url = f"{self._base_url}/webapi/{self.apis.require(api).path}"
        form_data: dict[str, str] = {"api": api, "version": str(version), "method": method}
        form_data.update(fields)
        # The session goes as the id cookie (#176); the Upload APIs don't read _sid from
        # multipart form data.

        log_data = _log_safe(form_data)
        retry_tag = " (retry)" if _is_retry else ""
        logger.debug(
            "DSM POST%s: %s/%s v%d — %s, file=%s",
            retry_tag,
            api,
            method,
            version,
            log_data,
            filename,
        )

        def _open_file() -> BinaryIO:
            return open(file_path, "rb")  # noqa: SIM115

        fh = await off_the_loop(_open_file)
        sent_sid, headers = self._session()

        def send() -> Awaitable[httpx.Response]:
            built = http.build_request(
                "POST",
                url,
                headers=headers,
                data=form_data,
                files={file_field: (filename, fh, content_type)},
                timeout=self._transfer_timeouts(timeout),
            )
            assert isinstance(built.stream, httpx.SyncByteStream)  # httpx's multipart body
            return http.send(
                httpx.Request(
                    built.method,
                    built.url,
                    headers=built.headers,
                    stream=_ReadOffTheLoop(built.stream, int(built.headers["Content-Length"])),
                    extensions=built.extensions,
                )
            )

        try:
            resp = await (_guarded_post(f"{api}/{method}", send) if creates else send())
        except httpx.TransportError as e:
            mark_transfer_error(e, f"{api}/{method}", timeout)
            raise
        except httpx.DecodingError as e:
            # The upload was sent and answered: DSM may have stored it.
            raise _undecodable(f"{api}/{method}", e, may_have_applied=True) from e
        finally:
            fh.close()

        body = self._upload_reply(resp, f"{api}/{method}", creates=creates)

        if body.get("success"):
            logger.debug("DSM response: %s/%s — success", api, method)
            data: dict[str, Any] = body.get("data", {})
            return data

        error = body.get("error", {})
        code = error.get("code", 0)
        logger.debug(
            "DSM response: %s/%s — error code %d%s",
            api,
            method,
            code,
            error_detail(error.get("errors")) + errors_for_log(error.get("errors")),
        )

        # Re-auth on session errors (file must be re-opened on retry)
        if code in _SESSION_ERROR_CODES and not _is_retry and self._re_auth_callback:
            logger.info("Session error %d on %s/%s, attempting re-auth.", code, api, method)
            await self._re_authenticate(code, api, sent_sid)
            return await self.upload_multipart(
                api,
                method,
                version,
                fields,
                file_path=file_path,
                filename=filename,
                file_field=file_field,
                content_type=content_type,
                timeout=timeout,
                creates=creates,
                _is_retry=True,
            )

        raise error_from_code(code, api, error.get("errors"))
