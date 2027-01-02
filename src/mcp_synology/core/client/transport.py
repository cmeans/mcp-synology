"""The connection to DSM: its HTTP clients, session and JSON calls."""

from __future__ import annotations

import asyncio
import logging
import os
import weakref
from collections.abc import Awaitable, Callable, Coroutine
from http.cookiejar import CookieJar
from typing import Any, Self

import httpx

from mcp_synology.core.certificate_watch import WatchedHttpClient, note_certificate_failure
from mcp_synology.core.client.calls import (
    _CALL_TRACE,
    _DSM_CALL_ATTR,
    _is_read,
    may_repeat,
)
from mcp_synology.core.client.catalog import ApiCatalog
from mcp_synology.core.client.replies import (
    _check_status,
    _may_have_applied,
    _read_json,
    _undecodable,
)
from mcp_synology.core.errors import (
    MAY_HAVE_APPLIED,
    DsmHttpError,
    DsmReplyError,
    DsmTimeoutError,
    DsmUnavailableError,
    ErrorCode,
    RememberedRefusalError,
    RequestTooLongError,
    SynologyError,
    detached_copy,
    error_detail,
    error_from_code,
    errors_for_log,
)
from mcp_synology.core.keyring_threads import KeyringTimeout, gave_up_on_keyring
from mcp_synology.core.redaction import redact_uri_list, redact_urls
from mcp_synology.core.tls import tls_failure
from mcp_synology.core.transport_errors import SHORT_REQUEST_414

logger = logging.getLogger(__name__)

# Session error codes that trigger transparent re-auth.
_SESSION_ERROR_CODES = frozenset({106, 107, 119})


# Request params masked as *** in debug logs.
# Parameters known to hold URIs (#824): Download Station's create sends them as one value,
# DS2's `url` as a JSON list, v1's `uri` comma-joined.
_URI_PARAMS = frozenset({"uri", "url"})


# passphrase: a Photos share link's secret (its URL is /mo/sharing/<passphrase>).
# profile: a container's settings, whose environment variables hold passwords (#268).
# content: a container project's compose file, which can hold them too.
_SENSITIVE_PARAMS = frozenset(
    {"passwd", "password", "_sid", "device_id", "otp_code", "passphrase", "profile", "content"}
)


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


def _too_long(label: str, *, short: bool = False) -> RequestTooLongError:
    """The error for an HTTP 414. ``short``: a request whose URL is short whatever the caller
    sends (a login, the API list read before it), so it met a proxy's limit (#929)."""
    error = RequestTooLongError(
        f"{label}: DSM rejected the request with HTTP 414 (Request-URI Too Large).",
        suggestion="Reduce the size of the request (e.g. fewer URIs per call).",
    )
    if short:
        error.error_code = ErrorCode.UNAVAILABLE
        error.suggestion = SHORT_REQUEST_414
    return error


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
            suggestion=MAY_HAVE_APPLIED,
        ) from e
    except httpx.DecodingError as e:
        raise _undecodable(label, e, may_have_applied=True) from e
    except httpx.TransportError as e:
        if tls_failure(e) is not None:
            raise  # refused in the handshake: nothing was sent, so nothing was applied (#886)
        detail = f": {e}" if str(e) else ""
        raise DsmUnavailableError(
            f"{label}: couldn't reach DSM ({type(e).__name__}{detail}).",
            suggestion=MAY_HAVE_APPLIED,
        ) from e
    if resp.status_code == 414:
        raise _too_long(label)
    if resp.status_code >= 400:
        raise DsmUnavailableError(
            f"{label}: DSM answered HTTP {resp.status_code}.",
            suggestion=MAY_HAVE_APPLIED,
        )
    return resp


_STALE_CONNECTION = (httpx.RemoteProtocolError, httpx.ReadError, httpx.WriteError)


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


# Type alias for re-auth callback
ReAuthCallback = Callable[[], Coroutine[Any, Any, None]]


class Transport:
    """One connection to a NAS and its session; ``apis`` is what the NAS offers."""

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
        self.apis = ApiCatalog()
        self._sid: str | None = None
        self._re_auth_callback: ReAuthCallback | None = None
        # The re-login under way, if any, as a task of its own: every request that meets the
        # expired session waits for it, and one that stops waiting doesn't end it (#359, #850).
        # Its result is how the login failed, or None.
        self._relogin: asyncio.Task[Exception | None] | None = None
        self._destination_locks: weakref.WeakValueDictionary[str, asyncio.Lock] = (
            weakref.WeakValueDictionary()
        )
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

        One re-login runs at a time, as a task the client owns. A request that meets the same
        expired session meanwhile waits for it and retries with the new session: parallel calls
        log in once, not once each (#359). A caller whose time runs out, or that is canceled,
        only stops waiting; the login goes on for the others, and the session it gets is used
        rather than left open on DSM (#850). If it fails (an unreachable NAS, a proxy error, a
        refusal), every request that was waiting gets its error rather than each trying again;
        a later request tries afresh.

        The login's own error is raised (#448): a changed password, a disabled account
        or a 2FA prompt says so, with its suggestion, rather than reading as the session
        error that led to the login. A proxy's answer to the login (an HTTP error status,
        a page that isn't DSM's, a 414) is raised as it is too: it isn't DSM's verdict,
        and a task poll must hand the task off on it, not stop the task (#321).
        """
        if self._re_auth_callback is None:
            raise error_from_code(code, api)
        login = self._relogin
        shared = login is not None and not login.done()
        # A login under way is joined first: the session that replaced this request's may have
        # expired too, and that login is for it (pre-QA r2 on #850).
        if not shared and self._sid is not None and self._sid != failed_sid:
            logger.debug("Session already replaced by another request's re-login.")
            return
        if login is None or not shared:
            login = self._relogin = asyncio.create_task(
                self._log_in_again(self._re_auth_callback, code, api)
            )
        # Not `await login`: canceling this request would cancel the login with it.
        await asyncio.wait({login})
        if login.cancelled():  # the client was closed meanwhile
            raise error_from_code(code, api)
        failure = login.result()
        del login  # its result holds the login's frames, and the password in them (#461)
        if failure is None:
            return
        if shared:
            logger.debug("Re-login failed while this request waited; not repeating it.")
            note_certificate_failure(failure)  # met in another call (#886)
            failure = detached_copy(failure) or failure
        try:
            raise failure
        finally:
            del failure  # a cycle with its own traceback would keep those frames too

    async def _log_in_again(
        self, callback: ReAuthCallback, code: int, api: str
    ) -> Exception | None:
        """The re-login itself; returns how it failed, since whoever started it may be gone.

        It ends within twice the client's timeout (a connect and a read), since every request
        that meets the expired session waits for it, and httpx's read timeout is per chunk: a
        reply that trickles in would otherwise hold them all (pre-QA r2 on #850). The limit covers
        the keyring's wait too (#973), which `KeyringTimeout` reports as the keyring's."""
        limit = 2 * self._timeout
        try:
            timed_out = False
            try:
                async with asyncio.timeout(limit):
                    await callback()
            except TimeoutError:
                timed_out = True
            if timed_out:
                # Raised outside the handler: there, even `from None` sets `__context__`, which
                # leads back to the login's frames and its password (pre-QA r2 on #394).
                if gave_up_on_keyring():
                    # The limit ran out in the keyring, not on DSM (pre-QA r2 and r3 on #973).
                    raise KeyringTimeout(
                        f"the OS keyring didn't answer within {limit:g} s while logging in "
                        "again; it may be locked, or waiting for an unlock prompt"
                    )
                raise httpx.ReadTimeout(f"no answer to the login within {limit:g} s")
        except Exception as e:  # noqa: BLE001 - raised by the requests waiting for it
            # A transport error or anything unexpected: its type only, since its text can quote
            # the request (QA round 3 on #461). A remembered refusal was logged when it was new.
            if not isinstance(e, RememberedRefusalError):
                why = str(e) if isinstance(e, SynologyError) else type(e).__name__
                logger.warning(
                    "Session error %d on %s; logging in again failed: %s", code, api, why
                )
            return e
        finally:
            self._relogin = None  # its result, which may hold the login's frames, isn't kept
        return None

    async def finish_relogin(self) -> None:
        """Wait for a re-login under way, so a logout ends the session it gets (#850)."""
        if self._relogin is not None:
            await asyncio.wait({self._relogin})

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
        if self._relogin is not None:
            self._relogin.cancel()
            await self.finish_relogin()
            self._relogin = None  # one canceled before it ran hasn't cleared itself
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
        answer to CONNECT gets the same limit, from ``core/tunnel.py`` (#928)."""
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

    async def query_api_info(self, log_apis: list[str] | None = None) -> ApiCatalog:
        """Call SYNO.API.Info with query=ALL and fill ``apis``.

        ``log_apis`` are the APIs logged at DEBUG with their versions, beside the login's (the
        enabled modules' list, from the server).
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
        if resp.status_code == 414:
            raise _too_long("SYNO.API.Info/query", short=True)
        _check_status(resp, "SYNO.API.Info/query")
        body = _read_json(resp, "SYNO.API.Info/query")

        if not body.get("success"):
            code = body.get("error", {}).get("code", 0)
            logger.debug("API info query failed with code %d", code)
            raise error_from_code(code, "SYNO.API.Info")

        data: dict[str, Any] = body["data"]
        self.apis = ApiCatalog.from_reply(data)
        logger.debug("API info cache populated: %d APIs available", len(self.apis))
        self.apis.log(["SYNO.API.Auth", *(log_apis or [])])
        return self.apis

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
        use ``polling.STOP_WAIT`` (15 s, #630): DSM 7.1 sometimes answers a ``stop`` only after
        ~60 s, although the stop takes effect at once, so the task's status decides.
        """

        # Resolve API path and version
        info = self.apis.require(api)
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
            raise _too_long(f"{api}/{method}", short=api == "SYNO.API.Auth")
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

        refused = error_from_code(code, api, error.get("errors"))
        refused.details = error.get("errors")
        raise refused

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

        url = f"{self._base_url}/webapi/{self.apis.require(api).path}"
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
