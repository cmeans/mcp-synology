"""How a failed request is named in a reply (`core/transport_errors.py`, #910)."""

from __future__ import annotations


def test_a_414_is_named_by_its_status() -> None:
    """A proxy's 414 has no DSM code and isn't a DsmHttpError: it read "RequestTooLongError"
    (pre-QA r1 on the #851 PR)."""
    from mcp_synology.core.errors import RequestTooLongError
    from mcp_synology.core.transport_errors import failure

    assert failure(RequestTooLongError("x")) == "HTTP 414"
