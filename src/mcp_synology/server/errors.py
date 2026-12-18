"""What a tool's reply says after a network failure, an untrusted certificate or a failed
transfer."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, NoReturn

import httpx

from mcp_synology.core.certificate_watch import certificate_failure_told
from mcp_synology.core.client.calls import dsm_call_of, may_repeat, transfer_timeout_of
from mcp_synology.core.errors import CHECK_COMMAND, CLI, ErrorCode
from mcp_synology.core.formatting import error_response, rewrapped_error
from mcp_synology.core.keyring_threads import KEYRING_ADVICE, KeyringTimeout
from mcp_synology.core.redaction import redact_urls
from mcp_synology.server.registry import _MODULE_REGISTRY

if TYPE_CHECKING:
    from mcp.server.mcpserver.exceptions import ToolError

    from mcp_synology.core.certificate_watch import CertificateWatch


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
    if (explained := _certificate_advice(where, port, exc)) is None:
        return
    certificate_failure_told()
    message, suggestion = explained
    error_response(ErrorCode.UNAVAILABLE, message, retryable=False, suggestion=suggestion)


def _certificate_advice(
    where: str | None, port: int | None, exc: httpx.TransportError
) -> tuple[str, str] | None:
    """What's wrong with the certificate and what the model should do, or None when the
    certificate isn't what failed."""
    from mcp_synology.core.tls import (
        CertificateChanged,
        failure_advice,
        tls_failure,
        untrusted_signer,
    )

    if (failure := tls_failure(exc)) is None:
        return None
    what = (
        "the certificate presented at the NAS's address isn't the one this config pins"
        if isinstance(failure, CertificateChanged)
        else "the certificate presented at the NAS's address didn't verify against "
        "connection.tls_ca_file"
    )
    return (
        failure_advice(where, failure, port=port),
        f"Tell the user: {what}, and only they can say whether that's expected. Don't retry."
        if untrusted_signer(failure)
        else f"Tell the user. {CHECK_COMMAND} shows the same error.",
    )


def _unexplained(watch: CertificateWatch) -> tuple[str, str] | None:
    """The advice for a certificate failure a module caught and reported in its own words."""
    if watch.failure is None or watch.told:
        return None
    return _certificate_advice(None, _port_of(None, watch.failure), watch.failure)


def certificate_note(watch: CertificateWatch) -> str:
    """For a reply that worked in part (a section left out, a task handed off), or empty (#886)."""
    if (explained := _unexplained(watch)) is None:
        return ""
    return f"\n\nA request in this call didn't reach the NAS: {' '.join(explained)}"


def with_certificate_failure(error: ToolError, watch: CertificateWatch) -> ToolError:
    """``error`` with the certificate failure behind it explained (#886). What the module says
    stays, such as the items done before it; its advice, often to retry, comes after, and the
    error isn't retryable until the certificate is settled."""
    if (explained := _unexplained(watch)) is None:
        return error
    advice = " ".join(explained)
    text = str(error)
    start = max(text.find("{"), 0)
    prefix = text[:start]
    try:
        body = json.loads(text[start:])  # this server's own error envelope
        details = body["error"]
        details["retryable"] = False
        own = details.get("suggestion")
    except (ValueError, KeyError, TypeError):  # not a structured error
        return type(error)(f"{error}\n\n{advice}")
    details["suggestion"] = f"{advice} Once that's settled: {own}" if own else advice
    return type(error)(f"{prefix}{rewrapped_error(body)}")


def _transport_error_response(exc: httpx.TransportError) -> NoReturn:
    """Raise a structured error for a network failure after the client connected (#237)."""
    # A new connection after DSM renewed its certificate (#577).
    _refuse_certificate(None, exc)
    if isinstance(exc, KeyringTimeout):
        # DSM refused the request's expired session, so it wasn't done: safe to repeat.
        # (It was sent, so not "wasn't sent": pre-QA r5.)
        call = dsm_call_of(exc)
        error_response(
            ErrorCode.TIMEOUT,
            f"{f'{call} wasn' if call else 'The request wasn'}'t done: DSM had ended the session, "
            f"and {exc}.",
            retryable=True,
            suggestion=KEYRING_ADVICE,
        )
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


# The transfers whose network error reaches a reply, with what each module says about its own
# (#784). One that isn't here has no setting: Surveillance Station's live image waits a fixed time.
# Photos' uploads and downloads report a network error on the item's own row and stop the call, and
# a Download Station .torrent upload isn't marked as a transfer, except a certificate failure,
# which is refused before this table is read (`_guarded_post` reports any other as
# DsmTimeoutError or DsmUnavailableError, saying DSM may still have applied it).
_TRANSFERS = {
    call: transfer
    for m in _MODULE_REGISTRY.values()
    for call, transfer in m.MODULE_INFO.transfers.items()
}


def _transfer_advice(call: str, exc: httpx.TransportError, wait: float) -> str:
    """Advice for a network error on a file transfer (#784): it waits per step (sending,
    receiving, DSM's answer) on its own timeout (``wait``), and ``connection.timeout`` only
    bounds connecting (#874); an upload may have left part of the file behind."""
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
    transfer = _TRANSFERS.get(call)
    what = (transfer and transfer.check) or (
        "check what's in the destination: part of the file may be there."
        if ".Upload" in call
        else ""
    )
    check = f"Before retrying, {what} " if what else ""
    if not isinstance(exc, httpx.TimeoutException):
        return f"The connection dropped during the transfer. {check}Try again shortly."
    if transfer:
        limit = (
            f"{transfer.setting} (now {wait:g} s; {transfer.default} s by default) bounds each "
            "wait of the transfer, not the whole transfer: raise it if the NAS is often this "
            "slow to answer."
        )
    else:
        limit = (
            f"Each wait of this transfer is bounded at {wait:g} s, which isn't a setting. "
            "Try again shortly; if it keeps happening, the NAS may be busy."
        )
    return f"{check}{limit}"
