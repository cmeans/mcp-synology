"""How a transport error (no answer, a dropped connection) is named in a reply, shared by every
module (#910)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from mcp_synology.core.redaction import redact_urls

if TYPE_CHECKING:
    import httpx


def describe_transport_error(exc: httpx.TransportError) -> str:
    """``ReadTimeout``, or ``ConnectError: [Errno 111] ...``; never empty (#237).

    httpx's timeouts stringify to ``''``. Any URL in the text is redacted.
    """
    text = redact_urls(str(exc))
    return f"{type(exc).__name__}: {text}" if text else type(exc).__name__
