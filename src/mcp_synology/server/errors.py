"""What a tool's reply says after a network failure, an untrusted certificate or a failed
transfer."""

from __future__ import annotations

from typing import NoReturn

import httpx

from mcp_synology.core.client import dsm_call_of, may_repeat, transfer_timeout_of
from mcp_synology.core.errors import CHECK_COMMAND, CLI, ErrorCode
from mcp_synology.core.formatting import error_response
from mcp_synology.core.redaction import redact_urls


def _unreachable_error(base_url: str, timeout: float, exc: httpx.TransportError) -> NoReturn:
    """Raise a structured error for a first connection (API info + login) that failed (#138).

    httpx's connect errors often stringify to ``''``, which used to reach the
    model as "Error executing tool list_shares: " with nothing to act on.
    Only a failure to connect is "can't reach" (#254): a NAS that accepted the connection
    and then didn't answer in time, or dropped it, is there but busy (e.g. a large
    delete), and a pool timeout never sent anything. Any URL in the text is redacted.
    """
    _refuse_certificate(base_url, exc)
    text = redact_urls(str(exc))
    detail = f" ({type(exc).__name__}: {text})" if text else f" ({type(exc).__name__})"
    busy = (
        "Try again shortly. If the NAS is often this slow, raise connection.timeout "
        f"in the config (now {timeout:g} s). "
        f"`{CLI} check --config <file>` tests the connection and login."
    )
    if isinstance(exc, httpx.ReadTimeout | httpx.WriteTimeout):
        error_response(
            ErrorCode.TIMEOUT,
            f"The NAS at {base_url} accepted the connection but didn't answer within "
            f"{timeout:g} s{detail}. It may be busy (heavy load, or a large delete or copy).",
            retryable=True,
            suggestion=busy,
        )
    if isinstance(exc, httpx.ReadError | httpx.WriteError | httpx.RemoteProtocolError):
        error_response(
            ErrorCode.UNAVAILABLE,
            f"The NAS at {base_url} accepted the connection but dropped it{detail}. It may "
            "be busy or restarting.",
            retryable=True,
            suggestion=busy,
        )
    if isinstance(exc, httpx.PoolTimeout):
        error_response(
            ErrorCode.TIMEOUT,
            f"No connection to the NAS at {base_url} was free within {timeout:g} s{detail}, "
            "so the request wasn't sent.",
            retryable=True,
            suggestion="Try again shortly.",
        )
    timed_out = isinstance(exc, httpx.TimeoutException)
    what = f"timed out after {timeout:g} s" if timed_out else "could not connect"
    error_response(
        ErrorCode.TIMEOUT if timed_out else ErrorCode.UNAVAILABLE,
        f"Can't reach the NAS at {base_url}: {what}{detail}.",
        retryable=True,
        suggestion=(
            "Check that the NAS is powered on and reachable from this machine (LAN or VPN), "
            "and that connection host, port and https in the config are right. "
            f"`{CLI} check --config <file>` tests the connection and login."
        ),
    )


def _refuse_certificate(where: str | None, exc: httpx.TransportError) -> None:
    """See below; ``where`` is the base URL, or None after connecting, when the port is read
    from the failed request, if it has one."""
    host = httpx.URL(where).host if where else None
    _refuse_certificate_at(host or None, _port_of(where, exc), exc)


def _port_of(where: str | None, exc: httpx.TransportError) -> int | None:
    try:
        url = httpx.URL(where) if where else exc.request.url
    except RuntimeError:  # an error raised outside a request carries none
        return None
    return url.port or (443 if url.scheme == "https" else 80)  # None for the scheme's default


def _refuse_certificate_at(where: str | None, port: int | None, exc: httpx.TransportError) -> None:
    """A certificate the connection doesn't trust is a setting to fix, not a network blip:
    not retryable, with what to check (#577)."""
    from mcp_synology.core.tls import (
        CertificateChanged,
        failure_advice,
        tls_failure,
        untrusted_signer,
    )

    if (failure := tls_failure(exc)) is None:
        return
    what = (
        "the certificate presented at the NAS's address isn't the one this config pins"
        if isinstance(failure, CertificateChanged)
        else "the certificate presented at the NAS's address didn't verify against "
        "connection.tls_ca_file"
    )
    error_response(
        ErrorCode.UNAVAILABLE,
        failure_advice(where, failure, port=port),
        retryable=False,
        suggestion=(
            f"Tell the user: {what}, and only they can say whether that's expected. Don't retry."
            if untrusted_signer(failure)
            else f"Tell the user. {CHECK_COMMAND} shows the same error."
        ),
    )


def _transport_error_response(exc: httpx.TransportError) -> NoReturn:
    """Raise a structured error for a network failure after the client connected (#237)."""
    # A new connection after DSM renewed its certificate (#577).
    _refuse_certificate(None, exc)
    timed_out = isinstance(exc, httpx.TimeoutException)
    text = redact_urls(str(exc))
    detail = f"{type(exc).__name__}: {text}" if text else type(exc).__name__
    call = dsm_call_of(exc)
    # Retryable only when repeating can't do anything twice (#452): nothing was sent (no
    # connection was made or free, a proxy refused it, or httpx refused to send it: the
    # never-sent errors Surveillance Station's NOT_SENT names; #442 makes them one test),
    # or the call only reads. A write DSM may already have done; an unnamed call may be one.
    sent = not isinstance(
        exc,
        httpx.ConnectError
        | httpx.ConnectTimeout
        | httpx.PoolTimeout
        | httpx.ProxyError
        | httpx.UnsupportedProtocol
        | httpx.LocalProtocolError,
    )
    repeatable = not sent or (call is not None and may_repeat(call))
    if timed_out:
        what = f"DSM didn't answer {call} in time" if call else "DSM didn't answer in time"
    else:
        what = (
            f"The connection to DSM failed during {call}"
            if call
            else "The connection to DSM failed"
        )
    error_response(
        ErrorCode.TIMEOUT if timed_out else ErrorCode.UNAVAILABLE,
        f"{what} ({detail}).",
        retryable=repeatable,
        suggestion=(
            _transfer_advice(call or "", exc, transfer_wait)
            if (transfer_wait := transfer_timeout_of(exc)) is not None
            else (
                "DSM may be busy (e.g. with a very large delete or copy). Try again shortly. "
                "connection.timeout in the config gives DSM longer to answer."
            )
            if repeatable
            else (
                "DSM may already have made this change: check whether it applied before "
                "trying again, since repeating it could do it twice. DSM may be busy (e.g. "
                "with a very large delete or copy); connection.timeout in the config gives "
                "DSM longer to answer."
            )
        ),
    )


# File Station transfers with a setting of their own for each wait (#784). These and
# Surveillance Station's get_camera_image (its live image's wait is fixed, not a setting) are
# the transfer errors that reach a reply: Photos' upload_photos and download_photos report a
# network error on the item's own row and stop the call, and a Download Station .torrent
# upload isn't marked as a transfer (`_guarded_post` reports it as DsmTimeoutError or
# DsmUnavailableError, saying DSM may still have applied it).
_TRANSFER_SETTINGS = {
    "SYNO.FileStation.Upload/upload": "upload_timeout",
    "SYNO.FileStation.Download/download": "download_timeout",
}


def _transfer_advice(call: str, exc: httpx.TransportError, wait: float) -> str:
    """Advice for a network error on a file transfer (#784): it waits per step (connecting,
    sending, receiving, DSM's answer) on its own timeout (``wait``), never
    ``connection.timeout``, and an upload may have left part of the file behind."""
    # No connection was made, so nothing was sent (#784 pre-QA r1-r3), each with its own
    # action: a pool timeout means every connection was busy, not that the NAS is down (#442).
    nothing = "No connection to DSM was made, so nothing was transferred."
    if isinstance(exc, httpx.PoolTimeout):
        return f"{nothing} No connection was free in time: try again shortly."
    if isinstance(exc, httpx.ProxyError):
        # Any answer to CONNECT outside 2xx: 407 (the proxy's credentials), 502/504 (the
        # proxy couldn't reach the NAS). Its status is in the message (pre-QA r4).
        return (
            f"{nothing} The proxy between this machine and the NAS didn't open a connection "
            "to it (its answer is in the message): try again shortly; if it keeps happening, "
            "check that the proxy can reach the NAS, and the proxy settings (HTTPS_PROXY, "
            "ALL_PROXY or the system's); to reach the NAS directly, add the entry the server's "
            "startup warning names to NO_PROXY (a system bypass list isn't used, and on macOS "
            "and Windows setting NO_PROXY also stops the system's proxy being used)."
        )
    if isinstance(exc, httpx.ConnectError | httpx.ConnectTimeout):
        return (
            f"{nothing} Check that the NAS (or the proxy, if one is set) is reachable from "
            "this machine, then try again."
        )
    # list_files is File Station's: only its upload names it.
    upload = call == "SYNO.FileStation.Upload/upload"
    check = (
        "Before retrying, check what's in the destination folder (list_files): part of "
        "the file may be there. "
        if upload
        else (
            "Before retrying, check what's in the destination: part of the file may be there. "
            if ".Upload" in call
            else ""
        )
    )
    if not isinstance(exc, httpx.TimeoutException):
        return f"The connection dropped during the transfer. {check}Try again shortly."
    setting = _TRANSFER_SETTINGS.get(call)
    if setting:
        limit = (
            f"File Station's {setting} setting (now {wait:g} s; 300 s by default) bounds each "
            "wait of the transfer, not the whole transfer: raise it if the NAS is often this "
            "slow to answer."
        )
    else:
        # A transfer with no setting: get_camera_image's live image (see above).
        limit = (
            f"Each wait of this transfer is bounded at {wait:g} s, which isn't a setting. "
            "Try again shortly; if it keeps happening, the NAS may be busy."
        )
    return f"{check}{limit}"
