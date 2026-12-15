"""How a failed request is named in a reply, shared by every module (#910): a transport error
(no answer, a dropped connection), or a DSM error or what came back instead of a DSM reply."""

from __future__ import annotations

from typing import TYPE_CHECKING

from mcp_synology.core.errors import (
    DsmHttpError,
    DsmReplyError,
    RequestTooLongError,
    SynologyError,
)
from mcp_synology.core.redaction import redact_urls

if TYPE_CHECKING:
    import httpx


def describe_transport_error(exc: httpx.TransportError) -> str:
    """``ReadTimeout``, or ``ConnectError: [Errno 111] ...``; never empty (#237).

    httpx's timeouts stringify to ``''``. Any URL in the text is redacted.
    """
    text = redact_urls(str(exc))
    return f"{type(exc).__name__}: {text}" if text else type(exc).__name__


def failure(e: SynologyError) -> str:
    """'DSM error 117', or what came back instead of a DSM reply (a proxy's 502)."""
    if e.code is not None:
        return f"DSM error {e.code}"
    if isinstance(e, DsmHttpError):
        return f"HTTP {e.status}"
    if isinstance(e, DsmReplyError):
        return "no DSM reply"
    if isinstance(e, RequestTooLongError):  # no DSM code, and not a DsmHttpError
        return "HTTP 414"
    return type(e).__name__
