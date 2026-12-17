"""DSM API client (async httpx).

Thin wrapper that knows DSM request/response conventions but nothing
about specific APIs (File Station, Download Station, etc.).
"""

from __future__ import annotations

import asyncio
import contextlib
import errno
import json
import logging
import os
import secrets
import shutil
import weakref
import zlib
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine, Iterator
from contextvars import ContextVar
from http.cookiejar import CookieJar
from typing import TYPE_CHECKING, Any, BinaryIO, Self

if TYPE_CHECKING:
    from pathlib import Path

import httpx

from mcp_synology.core.certificate_watch import WatchedHttpClient, note_certificate_failure
from mcp_synology.core.errors import (
    CHECK_COMMAND,
    MAY_HAVE_APPLIED,
    NO_FILE_NOTE,
    DsmHttpError,
    DsmReplyError,
    DsmShortBodyError,
    DsmTimeoutError,
    DsmUnavailableError,
    RememberedRefusalError,
    RequestTooLongError,
    SynologyError,
    detached_copy,
    error_detail,
    error_from_code,
    errors_for_log,
)
from mcp_synology.core.formatting import (
    CollidingKeysError,
    check_first,
    escape_controls,
    escape_nas_text,
    needs_escaping,
)
from mcp_synology.core.redaction import redact_uri_list, redact_urls
from mcp_synology.core.state import ApiInfoEntry
from mcp_synology.core.tls import tls_failure

logger = logging.getLogger(__name__)

# Session error codes that trigger transparent re-auth.
_SESSION_ERROR_CODES = frozenset({106, 107, 119})

# Request params masked as *** in debug logs.
# Parameters known to hold URIs (#824): Download Station's create sends them as one value,
# DS2's `url` as a JSON list, v1's `uri` comma-joined.
_URI_PARAMS = frozenset({"uri", "url"})

# passphrase: a Photos share link's secret (its URL is /mo/sharing/<passphrase>).
_SENSITIVE_PARAMS = frozenset({"passwd", "password", "_sid", "device_id", "otp_code", "passphrase"})


def _log_safe(
    params: dict[str, Any], sensitive: frozenset[str] = _SENSITIVE_PARAMS
) -> dict[str, Any]:
    """Params as they may be logged: sensitive names masked, URL secrets redacted (#143), in a
    list's, set's or dict's items too, with names compared case-insensitively and bytes decoded
    (#458; QA round 1 on #680). Today's callers send URI lists as one string (JSON or
    comma-joined), which was redacted already; the other shapes are for any caller that doesn't."""

    lowered = {name.lower() for name in sensitive}

    def safe(value: Any) -> Any:
        if isinstance(value, bytes):
            value = value.decode("utf-8", "replace")
        if isinstance(value, str):
            return redact_urls(value)
        if isinstance(value, dict):
            return {k: "***" if str(k).lower() in lowered else safe(v) for k, v in value.items()}
        if isinstance(value, list | tuple | set | frozenset):
            return [safe(item) for item in value]
        return value

    def top(name: Any, value: Any) -> Any:
        if str(name).lower() in lowered:
            return "***"
        if str(name).lower() in _URI_PARAMS and isinstance(value, str):
            return redact_uri_list(value)
        return safe(value)

    return {k: top(k, v) for k, v in params.items()}


# Type alias for transfer progress callbacks.
# Called with (bytes_transferred, total_bytes_or_None).
ProgressCallback = Callable[[int, int | None], Coroutine[Any, Any, None]]


_MAY_HAVE_APPLIED = MAY_HAVE_APPLIED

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


_NOT_A_REPLY = (
    "A reverse proxy or captive portal in front of the NAS may be answering instead of "
    "DSM (a login page, say). Try again shortly; if it keeps happening, check what's in "
    f"front of the NAS, and run {CHECK_COMMAND} {NO_FILE_NOTE}."
)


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


def _shown_media_type(media_type: str) -> str:
    """A reply's media type as an error may show it: a proxy writes that header, and one can
    hold a line or paragraph separator that would put a line of its own into a reply, so
    it's escaped as NAS text is (#830, #604)."""
    return escape_controls(media_type) or "none"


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


def _undecodable(
    label: str, e: httpx.DecodingError, *, may_have_applied: bool = False
) -> DsmReplyError:
    """A reply whose body won't decode (a bad gzip body, say) as a reply that isn't DSM's
    (#844). ``httpx.DecodingError`` isn't a ``TransportError``, so it escaped every
    module's handling and reached the model bare; an answer arrived, but it can't be read,
    as a proxy's page can't. The error names the exception's type, never its text."""
    advice = (
        "DSM, or something in front of the NAS such as a reverse proxy, sent a body that "
        "couldn't be decoded. Try again shortly; if it keeps happening, check what's in "
        f"front of the NAS, and run {CHECK_COMMAND} {NO_FILE_NOTE}."
    )
    error = DsmReplyError(
        f"{label}: the answer wasn't a DSM reply (its body couldn't be decoded: "
        f"{type(e).__name__}).",
        retryable=not may_have_applied,
        suggestion=check_first(advice) if may_have_applied else advice,
    )
    # Not retryable already; the flag says why, as `_may_have_applied` does (#452).
    error.may_have_applied = may_have_applied
    return error


def _read_json(resp: httpx.Response, label: str, *, may_have_applied: bool = False) -> Any:
    """The DSM reply envelope, or ``DsmReplyError`` if the answer isn't a JSON object (#282).

    ``resp.json()`` raised a bare ``JSONDecodeError`` for an HTML page, which reached the
    model as "Expecting value: line 1 column 1 (char 0)". The error names ``label`` and
    the Content-Type, never the body.
    """
    body = _loads_or_refuse(resp.content, label)
    if isinstance(body, dict):
        return body
    ctype = _shown_media_type(resp.headers.get("content-type", "").split(";")[0].strip().lower())
    error = DsmReplyError(
        f"{label}: the answer wasn't a DSM reply (Content-Type {ctype}).",
        retryable=not may_have_applied,
        suggestion=check_first(_NOT_A_REPLY) if may_have_applied else _NOT_A_REPLY,
    )
    error.may_have_applied = may_have_applied  # #452, as in `_undecodable`
    raise error


def _loads(content: bytes, label: str) -> Any:
    """``content`` parsed as JSON, or None if it isn't JSON.

    DSM copies binary EXIF fields into its JSON as raw bytes, which aren't UTF-8 (Photos
    get_exif, "Picture Info", DSM 7.1.1), so a strict decode would lose the whole reply.
    Those bytes are read as U+FFFD (replacement characters) instead. Every string is then
    escaped where it could forge a line or reorder text in a reply (``escape_nas_text``, #604):
    a control character, line or paragraph separator, bidi control or tag character. Characters
    that draw nothing otherwise (a zero-width space, a variation selector) are left as they
    are, as names use them.
    """
    try:
        # As parsing the bytes read it (UTF-8, -16 or -32, a BOM, surrogates passed through), so
        # no reply that parsed before is refused or read differently now.
        text = content.decode(json.detect_encoding(content), "surrogatepass")
        text = text.removeprefix("\ufeff")
        value = json.loads(text)
        return escape_nas_text(value) if needs_escaping(text) else value
    except UnicodeDecodeError:
        logger.debug("%s: the reply has bytes that aren't UTF-8; reading them as U+FFFD", label)
        try:
            text = content.decode("utf-8-sig", errors="replace")
            return escape_nas_text(json.loads(text))
        except CollidingKeysError:
            raise
        except (ValueError, RecursionError):
            return None
    except CollidingKeysError:
        raise
    except (ValueError, RecursionError):  # nesting deeper than json.loads takes: not a reply
        return None


def _loads_or_refuse(content: bytes, label: str) -> Any:
    """``_loads``, with a reply whose keys collide once escaped refused as such (#604)."""
    try:
        return _loads(content, label)
    except CollidingKeysError:
        logger.warning("%s: two keys of the reply read the same once escaped", label)
        raise DsmReplyError(
            f"{label}: DSM's reply has two names that read the same once escaped: one holds a "
            "control character, line or paragraph separator, bidi control or tag character, the "
            "other a backslash where that is shown.",
            retryable=False,
            suggestion="Rename one of the two items on the NAS (in DSM). Trying again won't help.",
        ) from None


def _error_envelope(body: bytes) -> dict[str, Any] | None:
    """The ``error`` object of a DSM error envelope in ``body``, or None if it has none."""
    parsed = _loads_or_refuse(body, "download error envelope")
    if not isinstance(parsed, dict) or not isinstance(parsed.get("error"), dict):
        return None
    code = parsed["error"].get("code", 0)
    if isinstance(code, bool) or not isinstance(code, int | float):
        return None  # DSM's codes are numbers; a dict or list here would crash the lookup
    return parsed["error"]  # type: ignore[no-any-return]


async def _guarded_post(
    label: str, send: Callable[[], Awaitable[httpx.Response]]
) -> httpx.Response:
    """Send a non-idempotent POST, mapping transport and HTTP failures to typed errors.

    Shared by URI create (form POST) and torrent/NZB create (multipart, #154).
    DSM may already have created the task, so each of these is non-retryable, and never
    empty (httpx's ``ConnectTimeout('')`` is). A refused certificate is raised as it is (#886).
    """
    try:
        resp = await send()
    except httpx.TimeoutException as e:
        raise DsmTimeoutError(
            f"{label}: request to DSM timed out ({type(e).__name__}).",
            suggestion=_MAY_HAVE_APPLIED,
        ) from e
    except httpx.DecodingError as e:
        raise _undecodable(label, e, may_have_applied=True) from e
    except httpx.TransportError as e:
        if tls_failure(e) is not None:
            raise  # refused in the handshake: nothing was sent, so nothing was applied (#886)
        detail = f": {e}" if str(e) else ""
        raise DsmUnavailableError(
            f"{label}: couldn't reach DSM ({type(e).__name__}{detail}).",
            suggestion=_MAY_HAVE_APPLIED,
        ) from e
    if resp.status_code == 414:
        raise RequestTooLongError(
            f"{label}: DSM rejected the request with HTTP 414 (Request-URI Too Large).",
            suggestion="Reduce the size of the request (e.g. fewer URIs per call).",
        )
    if resp.status_code >= 400:
        raise DsmUnavailableError(
            f"{label}: DSM answered HTTP {resp.status_code}.",
            suggestion=_MAY_HAVE_APPLIED,
        )
    return resp


_DSM_CALL_ATTR = "mcp_synology_dsm_call"

# DSM reloads its nginx whenever its web configuration changes (a package starts, stops or
# updates; a setting or certificate changes): twice in the 13 s after Download Station
# starts on DSM 7.1 (#222). A reload closes idle keep-alive connections, and httpx doesn't
# retry a request sent on one ("Server disconnected without sending a response"). So reads
# keep the pooled connection and are resent once on a fresh one; anything else goes on a
# connection that's never reused. A method not recognized here counts as a write, so a
# wrong guess costs a connection, never a repeated write.
# Keep in sync with CLAUDE.md (DSM API Client) and docs/specs/architecture.md.
_READ_PREFIXES = ("get", "list", "count")
_READ_METHODS = frozenset({"query", "status", "me", "info"})
_STALE_CONNECTION = (httpx.RemoteProtocolError, httpx.ReadError, httpx.WriteError)


def _is_read(method: str) -> bool:
    """True for a DSM method that only reads (safe to send again)."""
    return method in _READ_METHODS or method.startswith(_READ_PREFIXES)


# Methods that only read, for the retry flag of a call that failed (#452), by name, case
# ignored: Surveillance Station's are CamelCase (`GetInfo`, `List`), Storage's `load_info`,
# `*_get`. Wider than `_is_read`, which only decides whether a connection may be reused and
# a request resent on its own; a method missing here only loses `retryable`, never repeats
# a write.
_REPEATABLE_PREFIXES = ("get", "list", "count", "load", "is_")
_REPEATABLE_METHODS = frozenset(
    {
        "info",
        "me",
        "query",
        "status",
        "show",
        "onetime",
        "motionenum",
        "download",
        "peek_item_count",
        "potential_spares_dump",
    }
)


# APIs none of whose methods change anything a user keeps: a login, and Search's and
# DirSize's own task (start, stop, clean), which only read the files.
_REPEATABLE_APIS = frozenset(
    {"SYNO.API.Auth", "SYNO.FileStation.Search", "SYNO.FileStation.DirSize"}
)


def may_repeat(call: str) -> bool:
    """Whether the ``API/method`` ``call`` changes nothing on the NAS, so a failed one can be
    sent again as it is (``retryable``, #452). A login or logout counts, and so does a
    Search or DirSize task's start, stop or clean: none changes the user's data. Anything
    else may have been applied before its answer failed, a write DSM did whose reply a
    proxy or the network lost: repeating it could create a second task, copy or album."""
    api, _, method = call.rpartition("/")
    if api in _REPEATABLE_APIS:
        return True
    name = method.casefold()
    return (
        name in _REPEATABLE_METHODS
        or name.startswith(_REPEATABLE_PREFIXES)
        or name.endswith("_get")
    )


def _may_have_applied(error: SynologyError) -> SynologyError:
    """Mark a retryable failure of a write's answer (a proxy's 5xx, a page that isn't DSM's,
    a body that won't decode) as one DSM may already have carried out (#452): a tool that
    reports it as it is (`synology_error_response`) then says it isn't retryable and to check
    first. Only the flag is set: a module that knows its write is safe to repeat (an existing
    folder isn't an error with ``force_parent``; clearing finished tasks again; a stop) reads
    ``retryable`` and ``suggestion`` as the failure gave them, or clears the flag."""
    if error.retryable:
        error.may_have_applied = True
    return error


def dsm_call_of(exc: BaseException) -> str | None:
    """The ``API/method`` a network error happened on, if ``DsmClient`` recorded it (#237)."""
    call = getattr(exc, _DSM_CALL_ATTR, None)
    return call if isinstance(call, str) else None


class CallTrace:
    """What ``request()`` or ``download_binary()`` was doing when its caller stopped waiting
    (``trace_calls``).

    ``relogin`` is true while a re-login after a session error is under way: the request DSM
    refused isn't sent again until it ends. A caller that cuts a request off reads it to tell a
    request that was never carried out (cut off during the re-login) from one DSM may have
    carried out (cut off after it was sent): Surveillance Station's ``download_recording``
    (spec, "Shared rules for both tools' time limits"). It stays true when the re-login is
    cut off or raises, so a caller can tell a failed login from the request's own failure;
    it's reset only once the re-login returns, before the request is sent again."""

    def __init__(self) -> None:
        self.relogin = False


_CALL_TRACE: ContextVar[CallTrace | None] = ContextVar("mcp_synology_call_trace", default=None)


@contextlib.contextmanager
def trace_calls() -> Iterator[CallTrace]:
    """Trace the requests this task makes inside the block (``CallTrace``)."""
    trace = CallTrace()
    token = _CALL_TRACE.set(trace)
    try:
        yield trace
    finally:
        _CALL_TRACE.reset(token)


_DSM_TRANSFER_ATTR = "mcp_synology_transfer"


def mark_transfer_error(exc: BaseException, call: str, timeout: float) -> None:
    """Record that a network error happened on a file transfer (an upload or a download),
    on which call, and the transfer's own timeout, which bounds each wait to send or receive in
    place of ``connection.timeout`` (#784)."""
    setattr(exc, _DSM_CALL_ATTR, call)
    setattr(exc, _DSM_TRANSFER_ATTR, float(timeout))


def is_transfer_error(exc: BaseException) -> bool:
    """Whether ``mark_transfer_error`` marked this network error (#784)."""
    return transfer_timeout_of(exc) is not None


def transfer_timeout_of(exc: BaseException) -> float | None:
    """The timeout ``mark_transfer_error`` recorded for this transfer's error, if any."""
    value = getattr(exc, _DSM_TRANSFER_ATTR, None)
    return value if isinstance(value, float) else None


def _check_status(resp: httpx.Response, label: str) -> None:
    """Raise ``DsmHttpError`` for a non-2xx answer, in place of ``raise_for_status()``.

    httpx's ``HTTPStatusError`` names the full request URL, which carries ``passwd``
    or ``_sid``, so it reached the model and the server log (#232). Building the
    error from the status means no exception ever holds the URL.
    """
    if resp.is_success:
        return
    status = resp.status_code
    if status >= 500:
        suggestion = (
            "DSM, or a proxy in front of it, had a server error. Try again shortly; "
            f"if it keeps happening, run {CHECK_COMMAND} {NO_FILE_NOTE}."
        )
    else:
        suggestion = (
            f"Run {CHECK_COMMAND} {NO_FILE_NOTE} to verify the host, port and https settings."
        )
    raise DsmHttpError(f"{label}: DSM answered HTTP {status}.", status, suggestion=suggestion)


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


def _reads_plus_literally(path: str) -> bool:
    """Whether the API at ``path`` reads a ``+`` in a query string as a plus, not a space.

    Download Station's v1 CGIs (``DownloadStation/task.cgi``, ``info.cgi``, ...) do: httpx
    writes a space as ``+``, so ``Task.edit`` into ``video/a b`` went to ``video/a+b`` (moved
    the task there when that folder existed, else error 100), and ``Info.setserverconfig``
    stored ``video/a+b`` (else 401). ``%20`` reaches ``video/a b`` exactly (vdsm, DSM 7.1,
    7.2.2, 7.3.2 and 7.4.1; #510). ``entry.cgi`` (File Station, DS2, everything else) reads
    ``+`` as a space, as form encoding says.
    """
    return path.startswith("DownloadStation/")


def _query_with_pct20(params: dict[str, Any]) -> str:
    """``params`` as httpx would encode them, with each space as ``%20`` instead of ``+``.

    httpx writes a literal ``+`` as ``%2B``, so every ``+`` it leaves is a space.
    """
    return str(httpx.QueryParams(params)).replace("+", "%20")


class DsmClient:
    """Async DSM API client.

    Usage as an async context manager:
        async with DsmClient(base_url="http://nas:5000", ...) as client:
            await client.query_api_info()
            data = await client.request("SYNO.FileStation.List", "list_share", ...)
    """

    def __init__(
        self,
        base_url: str,
        verify_ssl: bool = True,
        timeout: int = 30,
        *,
        tls_fingerprint: str | None = None,
        tls_ca_file: str | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._verify_ssl = verify_ssl
        # Which certificate the connection trusts (#577, `core/tls.py`).
        self._tls_fingerprint = tls_fingerprint
        self._tls_ca_file = tls_ca_file
        self._timeout = timeout
        self._http: httpx.AsyncClient | None = None
        self._http_once: httpx.AsyncClient | None = None
        self._api_cache: dict[str, ApiInfoEntry] = {}
        self._sid: str | None = None
        self._re_auth_callback: ReAuthCallback | None = None
        # One re-login at a time; a request that waited on it retries with the new
        # session instead of logging in again (#359).
        self._re_auth_lock = asyncio.Lock()
        self._destination_locks: weakref.WeakValueDictionary[str, asyncio.Lock] = (
            weakref.WeakValueDictionary()
        )
        # Re-logins attempted so far, and how the last one failed: requests that were
        # already waiting when it failed get the same error instead of each logging in.
        self._login_attempts = 0
        self._login_failure: Exception | None = None
        logger.debug(
            "DsmClient created: base_url=%s, verify_ssl=%s, pinned=%s, ca_file=%s, timeout=%d",
            self._base_url,
            verify_ssl,
            tls_fingerprint is not None,
            tls_ca_file is not None,
            timeout,
        )

    @property
    def timeout(self) -> float:
        """The configured per-phase timeout (``connection.timeout``), in seconds."""
        return self._timeout

    @property
    def api_cache(self) -> dict[str, ApiInfoEntry]:
        """The cached API info map."""
        return self._api_cache

    @property
    def sid(self) -> str | None:
        """Current session ID."""
        return self._sid

    @sid.setter
    def sid(self, value: str | None) -> None:
        self._sid = value

    def _session_headers(self) -> dict[str, str]:
        """The session as DSM's ``id`` cookie, never as ``_sid`` (#176).

        JSON-format APIs parse every parameter value as JSON first (#121), and that
        includes ``_sid``: a session ID that begins like a number (``-4Ms…``,
        ``4e70…``, ``8-aZ…``; on vdsm about 1 in 75 on DSM 7.2.2 and 1 in 170 on
        7.1) then matches no session, and every call with it gets 119, re-auth
        included, until a new login happens to draw another shape. Quoting ``_sid``
        fixes those APIs but breaks Download Station's v1 CGIs (105) and ``logout``
        (answers success, session stays). The cookie works for every API on DSM 7.1
        and 7.2.2, and keeps the session out of URLs and logs. Sent as a header, so
        the httpx cookie jar never holds or resends it. An explicit ``Cookie`` header
        replaces the jar's, so any cookie the jar holds (a reverse proxy's own login,
        say) is sent along with it; an ``id`` in the jar never goes beside the session.
        """
        if not self._sid:
            return {}
        jar = list(self._http.cookies.jar) if self._http else []
        cookies = [f"{c.name}={c.value}" for c in jar if c.name != "id"]
        return {"Cookie": "; ".join([f"id={self._sid}", *cookies])}

    def _session(self) -> tuple[str | None, dict[str, str]]:
        """The session a request is about to use, and its headers: a session error on
        that request names this session to ``_re_authenticate`` (#359)."""
        return self._sid, self._session_headers()

    def destination_lock(self, dest: str) -> asyncio.Lock:
        """The lock for starting tasks into ``dest``: one per destination while anyone holds it,
        so the map doesn't grow with every folder used (#587). Within this process only."""
        lock = self._destination_locks.get(dest)
        if lock is None:
            lock = asyncio.Lock()
            self._destination_locks[dest] = lock
        return lock

    def set_re_auth_callback(self, callback: ReAuthCallback) -> None:
        """Set callback for transparent re-authentication on session errors."""
        self._re_auth_callback = callback

    async def _re_authenticate(self, code: int, api: str, failed_sid: str | None) -> None:
        """Log in again after session error ``code`` on session ``failed_sid``; raise if
        the login fails.

        One re-login runs at a time. A request that waited for it finds the session
        already replaced and just retries with the new one: parallel calls that meet the
        same expired session log in once, not once each (#359). If that re-login failed
        (an unreachable NAS, a proxy error, a refusal), the requests that were waiting get
        its error rather than each trying again; a later request tries afresh.

        The login's own error is raised (#448): a changed password, a disabled account
        or a 2FA prompt says so, with its suggestion, rather than reading as the session
        error that led to the login. A proxy's answer to the login (an HTTP error status,
        a page that isn't DSM's, a 414) is raised as it is too: it isn't DSM's verdict,
        and a task poll must hand the task off on it, not stop the task (#321).
        """
        if self._re_auth_callback is None:
            raise error_from_code(code, api)
        attempt = self._login_attempts
        async with self._re_auth_lock:
            if self._sid is not None and self._sid != failed_sid:
                logger.debug("Session already replaced by another request's re-login.")
                return
            if self._login_attempts != attempt and self._login_failure is not None:
                logger.debug("Re-login failed while this request waited; not repeating it.")
                note_certificate_failure(self._login_failure)  # met in another call (#886)
                raise detached_copy(self._login_failure) or self._login_failure
            self._login_failure = None
            try:
                await self._re_auth_callback()
            except Exception as e:
                self._login_failure = detached_copy(e)
                if isinstance(e, SynologyError) and not isinstance(e, RememberedRefusalError):
                    logger.warning(
                        "Session error %d on %s; logging in again failed: %s", code, api, e
                    )
                elif not isinstance(e, SynologyError):
                    # A transport error or anything unexpected: its type only, since its
                    # text can quote the request (QA round 3 on #461).
                    logger.warning(
                        "Session error %d on %s; logging in again failed: %s",
                        code,
                        api,
                        type(e).__name__,
                    )
                raise
            finally:
                self._login_attempts += 1

    async def __aenter__(self) -> Self:
        logger.debug("Opening HTTP client connection to %s", self._base_url)
        # Silence httpx's built-in request logger — it logs full URLs at INFO level,
        # which leaks sensitive query params (passwd, _sid, device_id, otp_code).
        # We do our own request logging with proper masking in request().
        logging.getLogger("httpx").setLevel(logging.WARNING)
        logging.getLogger("httpcore").setLevel(logging.WARNING)
        # One cookie jar for both clients, so a cookie DSM sets on either is sent on both.
        jar = CookieJar()
        from mcp_synology.core.tls import ssl_context

        verify = ssl_context(
            verify_ssl=self._verify_ssl,
            fingerprint=self._tls_fingerprint,
            ca_file=os.path.expanduser(self._tls_ca_file) if self._tls_ca_file else None,
        )
        self._http = WatchedHttpClient(verify=verify, timeout=self._timeout, cookies=jar)
        # Never reuses a connection: writes, downloads and a read's resend (#222).
        self._http_once = WatchedHttpClient(
            verify=verify,
            timeout=self._timeout,
            cookies=jar,
            limits=httpx.Limits(max_connections=100, max_keepalive_connections=0),
        )
        return self

    async def __aexit__(self, *args: object) -> None:
        if self._http:
            logger.debug("Closing HTTP client connection")
            await self._http.aclose()
            self._http = None
        if self._http_once:
            await self._http_once.aclose()
            self._http_once = None

    def _get_http(self) -> httpx.AsyncClient:
        if self._http is None:
            msg = "DsmClient must be used as an async context manager."
            raise RuntimeError(msg)
        return self._http

    def _get_http_once(self) -> httpx.AsyncClient:
        """The client that never reuses a connection (#222)."""
        if self._http_once is None:
            msg = "DsmClient must be used as an async context manager."
            raise RuntimeError(msg)
        return self._http_once

    def _transfer_timeouts(self, seconds: float) -> httpx.Timeout:
        """A file transfer's own limit on each wait to send or receive. Getting a connection
        keeps the client's (unless the transfer's is shorter): an unreachable NAS could
        take the whole ``upload_timeout`` or ``download_timeout`` to fail (#874). A proxy's
        answer to CONNECT isn't covered (#928)."""
        connect = min(self._timeout, seconds)
        return httpx.Timeout(seconds, connect=connect, pool=connect)

    async def _send_read(
        self, label: str, send: Callable[[httpx.AsyncClient], Awaitable[httpx.Response]]
    ) -> httpx.Response:
        """Send a read on the pooled connection; if that connection turns out to be one
        DSM's nginx closed (a reload, #222), send it once more on a fresh connection."""
        try:
            return await send(self._get_http())
        except _STALE_CONNECTION as e:
            logger.debug("%s: %s on a pooled connection; resending once", label, type(e).__name__)
            return await send(self._get_http_once())

    async def query_api_info(self, log_apis: list[str] | None = None) -> dict[str, ApiInfoEntry]:
        """Call SYNO.API.Info with query=ALL and populate the API cache.

        ``log_apis`` are the APIs logged at DEBUG with their versions, beside the login's (the
        enabled modules' list, from the server). Returns the cached mapping of API name ->
        ApiInfoEntry.
        """
        url = f"{self._base_url}/webapi/query.cgi"
        params = {
            "api": "SYNO.API.Info",
            "version": "1",
            "method": "query",
            "query": "ALL",
        }

        logger.debug("Querying API info: GET %s", url)
        try:
            resp = await self._send_read(
                "SYNO.API.Info/query", lambda client: client.get(url, params=params)
            )
        except httpx.DecodingError as e:
            raise _undecodable("SYNO.API.Info/query", e) from e
        _check_status(resp, "SYNO.API.Info/query")
        body = _read_json(resp, "SYNO.API.Info/query")

        if not body.get("success"):
            code = body.get("error", {}).get("code", 0)
            logger.debug("API info query failed with code %d", code)
            raise error_from_code(code, "SYNO.API.Info")

        data: dict[str, Any] = body["data"]
        self._api_cache = {}
        for api_name, info in data.items():
            self._api_cache[api_name] = ApiInfoEntry(
                path=info["path"],
                min_version=info.get("minVersion", 1),
                max_version=info.get("maxVersion", 1),
                request_format=info.get("requestFormat"),
            )

        logger.debug("API info cache populated: %d APIs available", len(self._api_cache))
        # Log only the APIs in use, not all 1,000 or so.
        for name in sorted({"SYNO.API.Auth", *(log_apis or [])}):
            entry = self._api_cache.get(name)
            if entry:
                fmt_tag = f", format={entry.request_format}" if entry.request_format else ""
                logger.debug(
                    "  %s: path=%s, v%d-v%d%s",
                    name,
                    entry.path,
                    entry.min_version,
                    entry.max_version,
                    fmt_tag,
                )
            else:
                logger.debug("  %s: NOT AVAILABLE", name)

        return self._api_cache

    def negotiate_version(
        self,
        api_name: str,
        min_version: int = 1,
        max_version: int | None = None,
    ) -> int:
        """Pick the highest compatible API version.

        Compares the requested version range with the NAS's supported range.
        Returns the highest version supported by both sides.

        Raises ApiNotFoundError if the API is not in the cache.
        """
        if api_name not in self._api_cache:
            from mcp_synology.core.errors import ApiNotFoundError

            raise ApiNotFoundError(
                f"API '{api_name}' not found on this NAS.",
                code=102,
                suggestion="Check that the required Synology package is installed.",
            )

        info = self._api_cache[api_name]
        nas_max = info.max_version
        nas_min = info.min_version

        # Our desired range
        our_max = max_version if max_version is not None else nas_max

        # Negotiated version: highest that both sides support
        negotiated = min(our_max, nas_max)

        if negotiated < max(min_version, nas_min):
            from mcp_synology.core.errors import ApiNotFoundError

            raise ApiNotFoundError(
                f"API '{api_name}': no compatible version. "
                f"NAS supports v{nas_min}-v{nas_max}, we need v{min_version}+.",
                code=104,
                suggestion="Update DSM or use an older version of mcp-synology.",
            )

        logger.debug(
            "Negotiated %s: v%d (NAS v%d-v%d, requested v%d-v%s)",
            api_name,
            negotiated,
            nas_min,
            nas_max,
            min_version,
            max_version or "max",
        )
        return negotiated

    def _reauth_allowed(self, api: str) -> bool:
        """A session error may log in again and retry, except on SYNO.API.Auth itself: a
        logout that meets an expired session would otherwise log in again just to log
        out, and on shutdown that new session could be left open (#402)."""
        return self._re_auth_callback is not None and api != "SYNO.API.Auth"

    async def request(
        self,
        api: str,
        method: str,
        version: int | None = None,
        params: dict[str, Any] | None = None,
        *,
        post_form: bool = False,
        read_timeout: float | None = None,
        _is_retry: bool = False,
    ) -> dict[str, Any]:
        """Make a DSM API request.

        Builds the URL from the API cache, injects session ID, parses the
        response envelope, and handles error codes.

        On session errors (106/107/119), triggers re-auth and retries once.

        The session goes as the ``id`` cookie (``_session_headers()``, #176).
        ``post_form`` sends the parameters as a form-encoded POST body instead of
        the query string. The
        transport is chosen per call (each module spec records its choice):
        ``SYNO.API.Auth`` ``login`` uses it so ``passwd``, ``otp_code`` and
        ``device_id`` never reach a URL, where DSM's and any reverse proxy's access
        logs record it (#235), and the Photos module sends its JSON calls this way
        (``docs/specs/photos-module-spec.md``, Transport). ``api``/``method``/
        ``version`` go in the body too: a POST with them only in the query string and
        an empty body fails with 101. File Station and Download Station stay on GET.

        ``read_timeout`` (seconds) replaces the client's read timeout for this request
        only. Write and pool keep the client's default, and so does connect unless
        ``read_timeout`` is shorter: then it's the connect timeout too, or an unreachable
        NAS would still take the client's default to fail (#545). File Station task stops
        use ``tasks.STOP_WAIT`` (15 s, #630): DSM 7.1 sometimes answers a ``stop`` only after
        ~60 s, although the stop takes effect at once, so the task's status decides.
        """

        # Resolve API path and version
        if api not in self._api_cache:
            from mcp_synology.core.errors import ApiNotFoundError

            raise ApiNotFoundError(
                f"API '{api}' not found. Call query_api_info() first.",
                code=102,
            )

        info = self._api_cache[api]
        resolved_version = version if version is not None else info.max_version
        url = f"{self._base_url}/webapi/{info.path}"

        # Build request params
        req_params: dict[str, Any] = {
            "api": api,
            "version": str(resolved_version),
            "method": method,
        }
        if params:
            req_params.update(params)

        # Log request (mask password)
        log_params = _log_safe(req_params)
        retry_tag = " (retry)" if _is_retry else ""

        # GET with query params unless the caller chose post_form (see the docstring).
        # The requestFormat field in the API info is metadata about how DSM parses
        # values (as JSON, #121), not a mandate to POST.
        logger.debug(
            "DSM %s%s: %s/%s v%d — %s",
            "POST" if post_form else "GET",
            retry_tag,
            api,
            method,
            resolved_version,
            log_params,
        )

        req_timeout = (
            httpx.USE_CLIENT_DEFAULT
            if read_timeout is None
            else httpx.Timeout(
                self._timeout, read=read_timeout, connect=min(self._timeout, read_timeout)
            )
        )
        # Login never sends a session: a re-login keeps the expired one in place
        # until the new one exists (#359).
        sent_sid: str | None
        headers: dict[str, str]
        if api == "SYNO.API.Auth" and method == "login":
            sent_sid, headers = None, {}
        else:
            sent_sid, headers = self._session()

        def send(client: httpx.AsyncClient) -> Awaitable[httpx.Response]:
            if post_form:
                return client.post(url, data=req_params, headers=headers, timeout=req_timeout)
            if _reads_plus_literally(info.path):
                return client.get(
                    f"{url}?{_query_with_pct20(req_params)}", headers=headers, timeout=req_timeout
                )
            return client.get(url, params=req_params, headers=headers, timeout=req_timeout)

        # A write DSM may have done before its answer failed isn't retryable (#452).
        changes = not may_repeat(f"{api}/{method}")
        try:
            if _is_read(method):
                resp = await self._send_read(f"{api}/{method}", send)
            else:
                resp = await send(self._get_http_once())
        except httpx.TransportError as e:
            # Name the call without changing the exception's type: get_client() and
            # `check` rely on httpx.TransportError to report an unreachable NAS (#237).
            setattr(e, _DSM_CALL_ATTR, f"{api}/{method}")
            raise
        except httpx.DecodingError as e:
            error = _undecodable(f"{api}/{method}", e)
            raise (_may_have_applied(error) if changes else error) from e
        if resp.status_code == 414:
            raise RequestTooLongError(
                f"{api}/{method}: DSM rejected the request with HTTP 414 (Request-URI Too Large).",
                suggestion="Reduce the size of the request (e.g. fewer URIs per call).",
            )
        try:
            _check_status(resp, f"{api}/{method}")
            body = _read_json(resp, f"{api}/{method}")
        except (DsmHttpError, DsmReplyError) as e:
            if changes:
                _may_have_applied(e)
            raise

        if body.get("success"):
            data: dict[str, Any] = body.get("data", {})
            if isinstance(data, dict):
                logger.debug(
                    "DSM response: %s/%s — success (keys: %s)", api, method, list(data.keys())
                )
            else:
                # Whatever it is: a reply with `data: null` or a number has no len().
                logger.debug("DSM response: %s/%s — success (%s)", api, method, type(data).__name__)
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

        # Transparent re-auth on session errors (one retry)
        if code in _SESSION_ERROR_CODES and not _is_retry and self._reauth_allowed(api):
            logger.info("Session error %d on %s/%s, attempting re-auth.", code, api, method)
            trace = _CALL_TRACE.get()
            if trace is not None:
                trace.relogin = True
            await self._re_authenticate(code, api, sent_sid)
            if trace is not None:
                # Left true when the re-login is cut off or raises (CallTrace).
                trace.relogin = False
            return await self.request(
                api,
                method,
                version,
                params,
                post_form=post_form,
                read_timeout=read_timeout,
                _is_retry=True,
            )

        raise error_from_code(code, api, error.get("errors"))

    async def request_form_post(
        self,
        api: str,
        method: str,
        version: int,
        params: dict[str, str] | None = None,
        *,
        _is_retry: bool = False,
    ) -> dict[str, Any]:
        """Make a DSM API request as a form-encoded POST.

        A scoped exception to the GET-only rule (see ``request()``), used ONLY
        for Download Station URI ``Task.create``: a magnet with many trackers,
        or a list of URIs, pushes a GET URL past DSM's ~8 KB limit (HTTP 414),
        and GET would also put source-URL credentials in access logs (#123).
        Everything else stays on GET for now (#264). File Station accepts form POSTs
        on DSM 7.1 and 7.2.2. Download Station's v1 CGIs ignore ``_sid`` in the query
        string of a POST and answer 105 (#263), but they read the ``id`` cookie, so this
        method's v1 fallback (DS2 missing) isn't affected.

        Same envelope handling, typed errors, and one-shot re-auth on session
        errors as ``request()``. The session goes as the ``id`` cookie (#176);
        everything else goes in the body. Non-2xx HTTP statuses
        and timeouts raise typed ``SynologyError``s rather than httpx errors.
        """
        http = self._get_http_once()  # never reused (#222)

        if api not in self._api_cache:
            from mcp_synology.core.errors import ApiNotFoundError

            raise ApiNotFoundError(
                f"API '{api}' not found. Call query_api_info() first.",
                code=102,
            )

        url = f"{self._base_url}/webapi/{self._api_cache[api].path}"
        form_data: dict[str, str] = {"api": api, "version": str(version), "method": method}
        if params:
            form_data.update(params)

        log_data = _log_safe(form_data)
        retry_tag = " (retry)" if _is_retry else ""
        logger.debug("DSM POST%s: %s/%s v%d — %s", retry_tag, api, method, version, log_data)

        sent_sid, headers = self._session()
        resp = await _guarded_post(
            f"{api}/{method}",
            lambda: http.post(url, data=form_data, headers=headers),
        )
        body = _read_json(resp, f"{api}/{method}", may_have_applied=True)

        if body.get("success"):
            data: dict[str, Any] = body.get("data", {})
            logger.debug("DSM response: %s/%s — success", api, method)
            return data

        code = body.get("error", {}).get("code", 0)
        logger.debug("DSM response: %s/%s — error code %d", api, method, code)

        if code in _SESSION_ERROR_CODES and not _is_retry and self._reauth_allowed(api):
            logger.info("Session error %d on %s/%s, attempting re-auth.", code, api, method)
            await self._re_authenticate(code, api, sent_sid)
            return await self.request_form_post(api, method, version, params, _is_retry=True)

        raise error_from_code(code, api)

    async def upload(
        self,
        dest_folder: str,
        file_path: Path,
        filename: str,
        *,
        overwrite: bool = False,
        create_parents: bool = True,
        version: int | None = None,
        timeout: float = 300.0,
    ) -> dict[str, Any]:
        """Upload a file to the NAS via SYNO.FileStation.Upload (POST multipart).

        Returns the parsed data dict from the JSON response envelope.
        """
        api = "SYNO.FileStation.Upload"
        if api not in self._api_cache:
            from mcp_synology.core.errors import ApiNotFoundError

            raise ApiNotFoundError(
                f"API '{api}' not found. Call query_api_info() first.",
                code=102,
            )
        # Pin to v2 — v3 uses JSON request format that is incompatible with
        # our multipart POST. Same issue as CopyMove/Delete.
        resolved_version = (
            version if version is not None else min(self._api_cache[api].max_version, 2)
        )
        fields: dict[str, str] = {
            "path": dest_folder,
            "create_parents": str(create_parents).lower(),
        }
        # Only send overwrite=true. DSM reads overwrite=false as "skip": it answers success
        # with data.blSkip=true and leaves the existing file alone. With the parameter
        # omitted it fails with 414 (file exists) instead (#195, DSM 7.1 and 7.2.2).
        if overwrite:
            fields["overwrite"] = "true"
        return await self.upload_multipart(
            api,
            "upload",
            resolved_version,
            fields,
            file_path=file_path,
            filename=filename,
            timeout=timeout,
        )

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
        _is_retry: bool = False,
    ) -> dict[str, Any]:
        """Upload a file as a multipart POST: File Station's Upload, Photos' Upload.Item.

        ``fields`` are sent as form fields, already encoded as the API expects them
        (JSON-format APIs need JSON-encoded strings); ``api``/``method``/``version`` go
        with them. The file part comes last, named ``file_field``.

        The file is opened (or re-opened on retry) within this method so the
        stream is always fresh.

        Returns the parsed data dict from the JSON response envelope.
        """
        http = self._get_http_once()  # never reused (#222)

        if api not in self._api_cache:
            from mcp_synology.core.errors import ApiNotFoundError

            raise ApiNotFoundError(
                f"API '{api}' not found. Call query_api_info() first.",
                code=102,
            )

        url = f"{self._base_url}/webapi/{self._api_cache[api].path}"
        form_data: dict[str, str] = {"api": api, "version": str(version), "method": method}
        form_data.update(fields)
        # The session goes as the id cookie (#176); the Upload API doesn't read
        # _sid from multipart form data.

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

        fh = _open_file()
        sent_sid, headers = self._session()
        try:
            resp = await http.post(
                url,
                headers=headers,
                data=form_data,
                files={file_field: (filename, fh, content_type)},
                timeout=self._transfer_timeouts(timeout),
            )
        except httpx.TransportError as e:
            mark_transfer_error(e, f"{api}/{method}", timeout)
            raise
        except httpx.DecodingError as e:
            # The upload was sent and answered: DSM may have stored it.
            raise _undecodable(f"{api}/{method}", e, may_have_applied=True) from e
        finally:
            fh.close()

        try:
            _check_status(resp, f"{api}/{method}")
            body = _read_json(resp, f"{api}/{method}")
        except (DsmHttpError, DsmReplyError) as e:
            # The upload was sent: DSM may have stored it before a proxy's error (#452).
            _may_have_applied(e)
            raise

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
                _is_retry=True,
            )

        raise error_from_code(code, api, error.get("errors"))

    async def create_download_task_with_file(
        self,
        file_path: Path,
        filename: str,
        *,
        destination: str | None = None,
        timeout: float = 300.0,
        _is_retry: bool = False,
    ) -> dict[str, Any]:
        """Create a Download Station task by uploading a .torrent or .nzb file.

        Multipart POST against ``SYNO.DownloadStation2.Task.create`` v2. The
        v1 ``SYNO.DownloadStation.Task`` multipart path returns DSM 101 on DSM
        7.2.2 in every layout and version tried (#123), so there is no v1
        fallback. DS2 is a JSON-format API: string fields are JSON-encoded,
        the file part is named ``torrent`` (referenced by ``file=["torrent"]``)
        and goes last. Same re-auth-on-session-error retry and session
        cookie as ``upload()``. Returns the ``data`` dict
        (``{"task_id": [...], "list_id": [...]}``).
        """
        api = "SYNO.DownloadStation2.Task"
        http = self._get_http_once()  # never reused (#222)

        # Raises ApiNotFoundError (102 absent / 104 no v2) — no fallback exists.
        resolved_version = self.negotiate_version(api, min_version=2, max_version=2)
        url = f"{self._base_url}/webapi/{self._api_cache[api].path}"

        form_data: dict[str, str] = {
            "api": api,
            "version": str(resolved_version),
            "method": "create",
            "type": json.dumps("file"),
            "file": json.dumps(["torrent"]),
            "create_list": "false",
            "size": str(file_path.stat().st_size),
        }
        if destination is not None:
            form_data["destination"] = json.dumps(destination)

        # The session goes as the id cookie (#176), as for the File Station Upload API.

        log_data = _log_safe(form_data)
        retry_tag = " (retry)" if _is_retry else ""
        logger.debug(
            "DSM POST%s: %s/create v%d — %s, file=%s",
            retry_tag,
            api,
            resolved_version,
            log_data,
            filename,
        )

        def _open_file() -> BinaryIO:
            return open(file_path, "rb")  # noqa: SIM115

        fh = _open_file()
        sent_sid, headers = self._session()
        try:
            resp = await _guarded_post(
                f"{api}/create",
                lambda: http.post(
                    url,
                    headers=headers,
                    data=form_data,
                    files={"torrent": (filename, fh, "application/x-bittorrent")},
                    timeout=self._transfer_timeouts(timeout),
                ),
            )
        finally:
            fh.close()

        body = _read_json(resp, f"{api}/create", may_have_applied=True)

        if body.get("success"):
            logger.debug("DSM response: %s/create — success", api)
            data: dict[str, Any] = body.get("data", {})
            return data

        code = body.get("error", {}).get("code", 0)
        logger.debug("DSM response: %s/create — error code %d", api, code)

        # Re-auth on session errors (file must be re-opened on retry)
        if code in _SESSION_ERROR_CODES and not _is_retry and self._re_auth_callback:
            logger.info("Session error %d on %s/create, attempting re-auth.", code, api)
            await self._re_authenticate(code, api, sent_sid)
            return await self.create_download_task_with_file(
                file_path,
                filename,
                destination=destination,
                timeout=timeout,
                _is_retry=True,
            )

        raise error_from_code(code, api)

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

    async def fetch_dsm_info(self) -> dict[str, Any]:
        """Query SYNO.DSM.Info getinfo and return the data dict.

        Returns an empty dict if the API is unavailable.
        """
        if "SYNO.DSM.Info" not in self._api_cache:
            logger.debug("SYNO.DSM.Info not in API cache, skipping hostname fetch")
            return {}
        try:
            data = await self.request("SYNO.DSM.Info", "getinfo")
            logger.debug("DSM info: %s", {k: v for k, v in data.items() if k != "serial"})
            return data
        except SynologyError as e:
            logger.debug("Failed to fetch DSM info: %s", e)
            return {}

    @staticmethod
    def escape_path_param(paths: list[str]) -> str:
        """Escape and comma-join paths for DSM multi-path parameters.

        Backslashes are escaped to \\\\, commas are escaped to \\,.
        """
        escaped = []
        for p in paths:
            p = p.replace("\\", "\\\\")
            p = p.replace(",", "\\,")
            escaped.append(p)
        return ",".join(escaped)


# Type alias for re-auth callback
ReAuthCallback = Callable[[], Coroutine[Any, Any, None]]
