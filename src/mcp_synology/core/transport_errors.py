"""How a failed request is named in a reply, shared by every module (#910): a transport error
(no answer, a dropped connection), or a DSM error or what came back instead of a DSM reply.
And what the replies of both modules with tasks say after a stop that failed (#848)."""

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


# A 414 for a short, fixed request (a login, a clear): a proxy's limit, not the request's.
SHORT_REQUEST_414 = (
    "Something in front of the NAS (a reverse proxy) refused this short request: "
    "check its URL length limit."
)

# How a stop request's error ends when DSM may have got it. Never retryable (#848): another stop
# sent at once could reach a task DSM is already stopping.
STOP_MAY_HAVE_WORKED = " The stop may or may not have taken effect."


def check_before_another_stop(hint: str | None) -> str:
    """``hint``, the error's own advice, after a stop DSM got or may have got. It names no time
    to try again: ``file_task`` holds off another stop for a while after one (#657)."""
    return (hint or "").replace("Try again shortly", "Check the task before sending another stop")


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
