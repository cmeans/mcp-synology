"""Every certificate failure met during a tool call, for the server to explain (#886).

A certificate the connection doesn't trust is a setting to fix, but it reaches a module as an
`httpx.ConnectError`, which many places catch to report what was done, hand a task off or
leave a section out: each read as a network blip. They keep doing that, and the server adds
what's wrong with the certificate to the reply (`server/errors.py` `with_certificate_failure`).
"""

from __future__ import annotations

import contextlib
from contextvars import ContextVar
from typing import TYPE_CHECKING, Any

import httpx

from mcp_synology.core.tls import tls_failure
from mcp_synology.core.tunnel import tunnel_limit

if TYPE_CHECKING:
    from collections.abc import Iterator


class CertificateWatch:
    """The last certificate failure of one tool call, and whether its error already says so."""

    def __init__(self) -> None:
        self.failure: httpx.TransportError | None = None
        self.told = False


_WATCH: ContextVar[CertificateWatch | None] = ContextVar("mcp_synology_certificates", default=None)


@contextlib.contextmanager
def watch_certificates() -> Iterator[CertificateWatch]:
    """Note the certificate failures met inside the block, in the tasks it starts too."""
    watch = CertificateWatch()
    token = _WATCH.set(watch)
    try:
        yield watch
    finally:
        _WATCH.reset(token)


def note_certificate_failure(exc: BaseException) -> None:
    """Note ``exc`` if a certificate is what failed."""
    watch = _WATCH.get()
    if watch is not None and isinstance(exc, httpx.TransportError) and tls_failure(exc) is not None:
        watch.failure = exc


def certificate_failure_told() -> None:
    """This call's error explains the certificate itself."""
    if (watch := _WATCH.get()) is not None:
        watch.told = True


class WatchedHttpClient(httpx.AsyncClient):
    """The HTTP client `DsmClient` sends everything with: ``send`` is what ``get``, ``post`` and
    ``stream`` all call. A proxy's tunnel gets the connect timeout to open (#928)."""

    async def send(self, request: httpx.Request, **kwargs: Any) -> httpx.Response:
        try:
            async with tunnel_limit(request):
                return await super().send(request, **kwargs)
        except httpx.TransportError as e:
            note_certificate_failure(e)
            raise
