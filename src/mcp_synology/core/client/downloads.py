"""File downloads: streamed to a temp file, checked, then renamed into place."""

from __future__ import annotations

import contextlib
import errno
import logging
import os
import secrets
import shutil
import zlib
from collections.abc import AsyncIterator, Callable, Coroutine
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from pathlib import Path

import httpx

from mcp_synology.core.client.calls import _CALL_TRACE, dsm_call_of, mark_transfer_error
from mcp_synology.core.client.replies import (
    _NOT_A_REPLY,
    _check_status,
    _error_envelope,
    _shown_media_type,
    _undecodable,
)
from mcp_synology.core.client.transport import _SESSION_ERROR_CODES, Transport, _log_safe
from mcp_synology.core.errors import (
    CHECK_COMMAND,
    NO_FILE_NOTE,
    DsmReplyError,
    DsmShortBodyError,
    error_from_code,
)

logger = logging.getLogger(__name__)

# Type alias for transfer progress callbacks.
# Called with (bytes_transferred, total_bytes_or_None).
ProgressCallback = Callable[[int, int | None], Coroutine[Any, Any, None]]


# What DSM sends a file as (#292, #642): File Station application/octet-stream for every file
# and a folder's ZIP, Photos application/force-download or the image's own type (verified on
# DSM 7.1 and 7.2.2). application/zip, video/* and audio/* aren't captured from DSM: they're
# a precaution, types a proxy might send a file as. A body of any other type that's small
# enough to be DSM's error envelope is checked for one before it's kept.
_DOWNLOAD_TYPES = ("application/octet-stream", "application/force-download", "application/zip")


_DOWNLOAD_TYPE_PREFIXES = ("image/", "video/", "audio/")


_ENVELOPE_SNIFF_LIMIT = 4096


# Content-Encodings a download decodes itself (#857); any other is refused. The value is
# zlib's wbits: gzip's header, or deflate's zlib wrapper (RFC 9110).
_CHECKED_ENCODINGS = {
    "gzip": 16 + zlib.MAX_WBITS,
    "x-gzip": 16 + zlib.MAX_WBITS,
    "deflate": zlib.MAX_WBITS,
}


class _TruncatedEncodingError(Exception):
    """A compressed download body that ended before its stream did (#857)."""


# A gzip member's first two bytes (RFC 1952 2.3.1).
_GZIP_MAGIC = b"\x1f\x8b"


def _is_zlib_header(head: bytes) -> bool:
    """Whether ``head`` starts a zlib stream (RFC 1950: deflate method, header check)."""
    return len(head) >= 2 and head[0] & 0x0F == 8 and (head[0] << 8 | head[1]) % 31 == 0


async def _checked_decode(raw: AsyncIterator[bytes], encoding: str) -> AsyncIterator[bytes]:
    """Decode a gzip or deflate download body and require the stream's own end (#857).

    httpx's decoders don't check that a gzip stream reached its end, and Content-Length
    counts the compressed bytes, so a body cut inside its compressed stream was saved as
    the file, shorter, with no error. Concatenated gzip members are each decoded, and zero
    bytes after the last one (padding some servers add) are dropped, as gzip(1) does. Deflate
    is read zlib-wrapped, as RFC 9110 says, or raw when it doesn't start with a zlib header,
    as httpx reads it. A body that doesn't decode raises ``zlib.error``; one that ends early
    or is empty, ``_TruncatedEncodingError``."""
    wbits = _CHECKED_ENCODINGS[encoding]
    decoder: Any = None
    head = b""
    started = ended = padding = False
    async for chunk in raw:
        if decoder is None:
            head += chunk
            if encoding == "deflate" and len(head) < 2:
                continue
            if encoding == "deflate" and not _is_zlib_header(head):
                wbits = -zlib.MAX_WBITS
            decoder = zlib.decompressobj(wbits)
            chunk, head = head, b""
        while chunk:
            if ended and not started and not chunk.strip(b"\0"):
                padding = True  # after a member that ended with its chunk
            if padding:
                if chunk.strip(b"\0"):
                    raise zlib.error("data after the end of the compressed stream")
                break
            if ended and not started and not _GZIP_MAGIC.startswith(chunk[:2]):
                # Not zero padding and not another member's start: data after the body, which
                # a member decoder would wait on and report as a cut (pre-QA r9).
                raise zlib.error("data after the end of the compressed stream")
            started = True
            out = decoder.decompress(chunk)
            if out:
                yield out
            if not decoder.eof:
                break
            ended, started = True, False
            # A gzip body may hold several members: the next one starts in unused_data.
            # Deflate is one stream: anything after it but zero bytes is refused. Zero bytes
            # after a gzip member are read as padding at the loop's top.
            chunk = decoder.unused_data
            if encoding == "deflate":
                if chunk.strip(b"\0"):
                    raise zlib.error("data after the end of the compressed stream")
                break
            decoder = zlib.decompressobj(wbits)
    if started or not ended:
        # Ended inside a member, or no member at all (an empty body: `gzip -t` refuses it).
        raise _TruncatedEncodingError


_UNCHECKED_ENCODING = (
    "Something in front of the NAS, such as a reverse proxy, compressed the download in a way "
    "this server can't check, and will again. Turn off its compression for the NAS's "
    f"downloads, or connect to the NAS directly, and run {CHECK_COMMAND} {NO_FILE_NOTE}."
)


_COMPRESSED_BODY = (
    "The download asks for the file's own bytes, so something in front of the NAS, such as a "
    "reverse proxy, may be compressing it, or the connection was cut. Try again shortly; if it "
    f"keeps happening, check what's in front of the NAS, and run {CHECK_COMMAND} {NO_FILE_NOTE}."
)


# The codings a refusal names (IANA's HTTP Content Coding Registry, less the ones the download
# checks): any other text in the header is the proxy's own, never repeated (pre-QA r10).
_KNOWN_CODINGS = frozenset(
    {"br", "zstd", "compress", "x-compress", "aes128gcm", "exi", "pack200-gzip", "dcb", "dcz"}
)


def _shown_encoding(encoding: str) -> str:
    """A download's Content-Encoding as its refusal shows it: the first coding it can't check,
    by name when it's a registered one (``br``, ``zstd``), else "one it can't name"; a list of
    codings it checks each of (``gzip, deflate``, ``gzip,``) is "a list of codings". A proxy
    writes that header, and the whole of it could carry prose of any length into the reply
    (QA r1 on #858)."""
    codings = [c.strip() for c in encoding.split(",")]
    unchecked = [c for c in codings if c not in ("", "identity", *_CHECKED_ENCODINGS)]
    if not unchecked:
        return "a list of codings"
    return unchecked[0] if unchecked[0] in _KNOWN_CODINGS else "one it can't name"


def _publish_download(tmp_file: Path, dest_file: Path, *, overwrite: bool) -> None:
    """Move a finished download from ``tmp_file`` onto ``dest_file``.

    With ``overwrite`` the destination is replaced, keeping its permission bits.
    Without it, a ``dest_file`` that appeared while the download streamed is never
    replaced: a hard link fails if the name exists (POSIX and NTFS alike), and where
    links aren't supported (FAT, some network mounts) a final existence check
    stands in. Either way an existing file raises ``FileExistsError``.
    """
    if overwrite:
        with contextlib.suppress(OSError):
            shutil.copymode(dest_file, tmp_file)  # best effort; dest may not exist
        os.replace(tmp_file, dest_file)
        return
    try:
        os.link(tmp_file, dest_file)
    except FileExistsError:
        raise
    except OSError:
        if dest_file.exists():
            raise FileExistsError(errno.EEXIST, "File exists", str(dest_file)) from None
        os.replace(tmp_file, dest_file)
        return
    tmp_file.unlink()


class Downloads(Transport):
    """Downloading a file."""

    async def download(
        self,
        path: str,
        dest_file: Path,
        *,
        version: int | None = None,
        timeout: float = 300.0,
        chunk_size: int = 65536,
        progress_callback: ProgressCallback | None = None,
        overwrite: bool = True,
        expected_size: int | None = None,
    ) -> int:
        """Download a file from the NAS via SYNO.FileStation.Download (GET, binary).

        See ``download_binary()``. Returns total bytes written.
        """
        api = "SYNO.FileStation.Download"
        if api not in self._api_cache:
            from mcp_synology.core.errors import ApiNotFoundError

            raise ApiNotFoundError(
                f"API '{api}' not found. Call query_api_info() first.",
                code=102,
            )
        resolved_version = version if version is not None else self._api_cache[api].max_version
        return await self.download_binary(
            api,
            "download",
            resolved_version,
            {"path": path, "mode": "download"},
            dest_file,
            timeout=timeout,
            chunk_size=chunk_size,
            progress_callback=progress_callback,
            overwrite=overwrite,
            expected_size=expected_size,
        )

    async def download_binary(
        self,
        api: str,
        method: str,
        version: int,
        params: dict[str, str],
        dest_file: Path,
        *,
        timeout: float = 300.0,
        chunk_size: int = 65536,
        progress_callback: ProgressCallback | None = None,
        overwrite: bool = True,
        expected_size: int | None = None,
        _is_retry: bool = False,
    ) -> int:
        """``_download_binary``, with a network error marked as a transfer's (#784): its
        timeout is ``timeout`` (a module's download setting); ``connection.timeout`` only bounds
        connecting (#874)."""
        try:
            return await self._download_binary(
                api,
                method,
                version,
                params,
                dest_file,
                timeout=timeout,
                chunk_size=chunk_size,
                progress_callback=progress_callback,
                overwrite=overwrite,
                expected_size=expected_size,
                _is_retry=_is_retry,
            )
        except httpx.TransportError as e:
            # Only an error with no call recorded is the stream's own: one from a request
            # made on the way (the re-login after a session error) already names its call,
            # and its timeout is connection.timeout (#784 pre-QA r1).
            if dsm_call_of(e) is None:
                mark_transfer_error(e, f"{api}/{method}", timeout)
            raise
        except httpx.DecodingError as e:
            # The partial file is already removed (`_download_binary`).
            raise _undecodable(f"{api}/{method}", e) from e

    async def _download_binary(
        self,
        api: str,
        method: str,
        version: int,
        params: dict[str, str],
        dest_file: Path,
        *,
        timeout: float = 300.0,
        chunk_size: int = 65536,
        progress_callback: ProgressCallback | None = None,
        overwrite: bool = True,
        expected_size: int | None = None,
        _is_retry: bool = False,
    ) -> int:
        """Stream a binary DSM reply (GET) to ``dest_file``: File Station's Download,
        Photos' Download and Thumbnail.

        Streams the response to a temp file (``.mcp-synology-*.part``) next to ``dest_file`` and
        renames it onto ``dest_file`` only after the whole body is written, so
        a failed or interrupted download never truncates or removes an
        existing file at ``dest_file``. The temp file is removed on any
        failure. With ``overwrite=False`` the finished file is published so that it
        never replaces a ``dest_file`` that appeared during the download: that
        raises ``FileExistsError``. Returns total bytes written.

        Checks Content-Length against local disk free space before writing.
        If the NAS returns a JSON error envelope (Content-Type: application/json)
        instead of binary data, parses and raises the appropriate exception. A text/html
        200, or JSON that isn't an envelope, raises ``DsmReplyError`` before anything is
        written: DSM never sends a file as text/html (#292). An HTTP
        error status without one raises ``DownloadHttpError`` (a ``FileStationError``)
        for File Station and ``DsmHttpError`` for any other API (Photos answers a thumbnail
        that isn't generated yet with a 404 HTML page).

        Only a 200 is a file (#642): any other status below 400 (a proxy's 3xx, a 204) raises
        ``DsmReplyError`` before anything is written, as httpx doesn't follow redirects. Before
        the file is published, a body that isn't the ``Content-Length`` it announced, or is
        shorter than ``expected_size`` (the size DSM reported for the file: File Station's
        ``getinfo``, a Photos item's ``filesize``; a file that grew while it downloaded is
        kept), raises ``DsmReplyError``, and a small body of a type DSM doesn't
        send files as is checked for DSM's error envelope, handled as the JSON one is. In
        every case the temp file is removed and ``dest_file`` is untouched.
        """
        http = self._get_http_once()  # never reused (#222)

        if api not in self._api_cache:
            from mcp_synology.core.errors import ApiNotFoundError

            raise ApiNotFoundError(
                f"API '{api}' not found. Call query_api_info() first.",
                code=102,
            )

        url = f"{self._base_url}/webapi/{self._api_cache[api].path}"
        req_params: dict[str, str] = {"api": api, "version": str(version), "method": method}
        req_params.update(params)

        log_params = _log_safe(req_params)
        retry_tag = " (retry)" if _is_retry else ""
        logger.debug(
            "DSM GET%s: %s/%s v%d — %s",
            retry_tag,
            api,
            method,
            version,
            log_params,
        )

        sent_sid, headers = self._session()

        async def on_envelope(error: dict[str, Any]) -> int:
            """DSM's error envelope instead of the file: a session code logs in again and
            retries once; any other code raises its error."""
            code = error.get("code", 0)
            logger.debug("DSM response: %s/%s — error code %s", api, method, code)
            if code in _SESSION_ERROR_CODES and not _is_retry and self._re_auth_callback:
                logger.info("Session error %d on %s/%s, attempting re-auth.", code, api, method)
                trace = _CALL_TRACE.get()
                if trace is not None:
                    trace.relogin = True
                await self._re_authenticate(code, api, sent_sid)
                if trace is not None:
                    # Left true when the re-login is cut off or raises (CallTrace).
                    trace.relogin = False
                return await self.download_binary(
                    api,
                    method,
                    version,
                    params,
                    dest_file,
                    timeout=timeout,
                    chunk_size=chunk_size,
                    progress_callback=progress_callback,
                    overwrite=overwrite,
                    expected_size=expected_size,
                    _is_retry=True,
                )
            raise error_from_code(code, api, error.get("errors"))

        # The file's own bytes (#857): with a compressed body, Content-Length counts the
        # compressed bytes, so neither it nor the free-space check measures the file.
        async with http.stream(
            "GET",
            url,
            params=req_params,
            headers={**headers, "Accept-Encoding": "identity"},
            timeout=self._transfer_timeouts(timeout),
        ) as resp:
            # Check for HTTP-level errors (502, 404, etc.) before reading body.
            # Some DSM errors come back as HTTP errors rather than JSON envelopes.
            if resp.status_code >= 400:
                # Try to read the body for a DSM error envelope
                error = _error_envelope(await resp.aread())
                if error is not None:
                    raise error_from_code(error.get("code", 0), api, error.get("errors"))
                if "FileStation" not in api:
                    _check_status(resp, f"{api}/{method}")
                from mcp_synology.core.errors import DownloadHttpError

                raise DownloadHttpError(
                    f"HTTP {resp.status_code} from download API",
                    resp.status_code,
                    suggestion="Check that the file path exists on the NAS.",
                )
            if resp.status_code != 200:
                # A redirect (not followed) or a 204 is never the file (#642): a typeless
                # 302 was saved as an empty file, replacing a good one with overwrite=true.
                raise DsmReplyError(
                    f"{api}/{method}: the answer wasn't a DSM reply (HTTP "
                    f"{resp.status_code}); nothing was written.",
                    suggestion=_NOT_A_REPLY,
                )

            content_type = resp.headers.get("content-type", "")
            media_type = content_type.split(";")[0].strip().lower()

            # JSON means DSM's error envelope. An HTML page on a 200 is never the file
            # (DSM sends application/octet-stream for every File Station download, even
            # a real .html file, and application/force-download or image/* for Photos,
            # on 7.1 and 7.2.2): it's a reverse proxy's or captive portal's page, so
            # raise before anything is written (#292).
            if media_type in ("application/json", "text/html", "application/xhtml+xml"):
                body_bytes = await resp.aread()
                error = _error_envelope(body_bytes)
                if error is None:  # a page, or JSON that isn't DSM's error envelope
                    raise DsmReplyError(
                        f"{api}/{method}: the answer wasn't a DSM reply (Content-Type "
                        f"{_shown_media_type(media_type)}).",
                        suggestion=_NOT_A_REPLY,
                    )
                return await on_envelope(error)

            encoding = resp.headers.get("content-encoding", "").strip().lower()
            if encoding not in ("", "identity", *_CHECKED_ENCODINGS):
                # httpx passes an encoding it can't decode through as it is, which would be
                # saved as the file (#857).
                logger.debug("%s/%s: refused Content-Encoding %r", api, method, encoding)
                raise DsmReplyError(
                    f"{api}/{method}: the answer was sent with a content encoding the "
                    f"download can't check ({_shown_encoding(encoding)}); nothing was "
                    "saved.",
                    retryable=False,
                    suggestion=_UNCHECKED_ENCODING,
                )

            # Check disk space before writing
            content_length = resp.headers.get("content-length")
            total_size: int | None = int(content_length) if content_length else None
            if total_size:
                free_space = shutil.disk_usage(dest_file.parent).free
                if total_size > free_space:
                    from mcp_synology.core.formatting import format_size

                    msg = (
                        f"Insufficient local disk space: file is {format_size(total_size)} "
                        f"but only {format_size(free_space)} free."
                    )
                    # ENOSPC, as a write that runs out would raise, so callers treat both
                    # the same (QA round 3 on #462).
                    raise OSError(errno.ENOSPC, msg)

            # Binary response — stream to a temp file, then rename onto dest.
            # The temp name doesn't embed the target name, so a long target
            # name can't push it past the filesystem's name-length limit.
            tmp_file = dest_file.with_name(f".mcp-synology-{secrets.token_hex(8)}.part")
            bytes_written = 0
            sniff = media_type not in _DOWNLOAD_TYPES and not media_type.startswith(
                _DOWNLOAD_TYPE_PREFIXES
            )
            envelope: dict[str, Any] | None = None
            # Opened before the try: if the name somehow exists already, that isn't ours
            # to delete.
            fh = open(tmp_file, "xb")  # noqa: SIM115 - closed below, before publishing
            try:
                with fh:
                    chunks = (
                        _checked_decode(resp.aiter_raw(chunk_size=chunk_size), encoding)
                        if encoding in _CHECKED_ENCODINGS
                        else resp.aiter_bytes(chunk_size=chunk_size)
                    )
                    async for chunk in chunks:
                        fh.write(chunk)
                        bytes_written += len(chunk)
                        if progress_callback:
                            await progress_callback(bytes_written, total_size)
                    # On disk before the rename, so a power loss can't leave an empty file.
                    fh.flush()
                    os.fsync(fh.fileno())
                if sniff and bytes_written <= _ENVELOPE_SNIFF_LIMIT:
                    envelope = _error_envelope(tmp_file.read_bytes())
                if envelope is not None:
                    tmp_file.unlink()  # DSM's error, not the file (#642)
                else:
                    self._check_download_size(
                        api,
                        method,
                        bytes_written,
                        resp.num_bytes_downloaded,
                        total_size,
                        expected_size,
                    )
                    _publish_download(tmp_file, dest_file, overwrite=overwrite)
            except BaseException as e:
                try:
                    tmp_file.unlink()
                except FileNotFoundError:
                    pass
                except OSError as cleanup_err:
                    logger.warning(
                        "Failed to clean up partial download %s: %s", tmp_file, cleanup_err
                    )
                if isinstance(e, (_TruncatedEncodingError, zlib.error)):
                    why = (
                        "ended inside its compressed stream"
                        if isinstance(e, _TruncatedEncodingError)
                        else "couldn't be decoded"
                    )
                    logger.debug("%s/%s: %s body %s: %r", api, method, encoding, why, e)
                    raise DsmReplyError(
                        f"{api}/{method}: the answer's {encoding} body {why}; nothing was saved.",
                        suggestion=_COMPRESSED_BODY,
                    ) from None
                raise

            if envelope is not None:
                return await on_envelope(envelope)
            logger.debug(
                "DSM response: %s/%s — success (%d bytes written)", api, method, bytes_written
            )
            return bytes_written

    @staticmethod
    def _check_download_size(
        api: str,
        method: str,
        written: int,
        received: int,
        announced: int | None,
        expected: int | None,
    ) -> None:
        """Refuse a body that isn't the file (#642): not the length its own Content-Length
        announced, or shorter than the size DSM reported for the file before the download.
        Longer than that is kept: the file may have grown while it downloaded.

        ``Content-Length`` counts the bytes as sent, so ``received`` is the raw count
        (``num_bytes_downloaded``): a gzipped body decodes to more than its length (pre-QA on
        #656). ``written``, the decoded size, is what's checked against ``expected``."""
        if announced is not None and received != announced:
            raise DsmReplyError(
                f"{api}/{method}: the answer ended at {received:,} of the {announced:,} bytes "
                "it announced; nothing was saved.",
                suggestion=_NOT_A_REPLY,
            )
        if expected is not None and written < expected:
            raise DsmShortBodyError(
                f"{api}/{method}: the answer was {written:,} bytes for a file DSM reported as "
                f"{expected:,} bytes; nothing was saved.",
                written=written,
                expected=expected,
                suggestion=(
                    "The file may have changed on the NAS while it downloaded, or something in "
                    "front of the NAS answered instead of DSM. Try again; if it keeps "
                    f"happening, run {CHECK_COMMAND} {NO_FILE_NOTE}."
                ),
            )
