"""Tests for core/client/catalog.py: what the NAS's API list says, and the versions taken from it
(negotiating one is tested in test_client.py too)."""

from __future__ import annotations

import logging

import pytest

from mcp_synology.core.client.catalog import ApiCatalog
from mcp_synology.core.errors import ApiNotFoundError

REPLY = {
    "SYNO.A": {"path": "entry.cgi", "minVersion": 3, "maxVersion": 6, "requestFormat": "JSON"},
    "SYNO.B": {"path": "b.cgi"},
}


def test_the_entries_from_a_reply_and_their_log_lines(caplog: pytest.LogCaptureFixture) -> None:
    apis = ApiCatalog.from_reply(REPLY)
    with caplog.at_level(logging.DEBUG, logger="mcp_synology.core.client.catalog"):
        apis.log(["SYNO.C", "SYNO.B", "SYNO.A", "SYNO.B"])
    assert caplog.messages == [
        "  SYNO.A: path=entry.cgi, v3-v6, format=JSON",
        "  SYNO.B: path=b.cgi, v1-v1",
        "  SYNO.C: NOT AVAILABLE",
    ]


def test_an_api_the_nas_doesnt_list() -> None:
    with pytest.raises(ApiNotFoundError) as exc:
        ApiCatalog.from_reply(REPLY).require("SYNO.C")
    assert str(exc.value) == "API 'SYNO.C' not found. Call query_api_info() first."
    assert exc.value.code == 102


@pytest.mark.parametrize(
    ("limits", "needs"), [({"max_version": 2}, "v1+"), ({"min_version": 7}, "v7+")]
)
def test_no_version_both_sides_have(limits: dict[str, int], needs: str) -> None:
    with pytest.raises(ApiNotFoundError) as exc:
        ApiCatalog.from_reply(REPLY).negotiate_version("SYNO.A", **limits)
    assert str(exc.value) == (
        f"API 'SYNO.A': no compatible version. NAS supports v3-v6, we need {needs}."
    )
    assert exc.value.code == 104
    assert exc.value.suggestion == "Update DSM or use an older version of mcp-synology."


def test_no_version_of_an_api_the_nas_lacks() -> None:
    with pytest.raises(ApiNotFoundError) as exc:
        ApiCatalog.from_reply(REPLY).negotiate_version("SYNO.C")
    assert str(exc.value) == "API 'SYNO.C' not found on this NAS."
    assert exc.value.code == 102
    assert exc.value.suggestion == "Check that the required Synology package is installed."


def test_the_version_taken_is_logged(caplog: pytest.LogCaptureFixture) -> None:
    apis = ApiCatalog.from_reply(REPLY)
    with caplog.at_level(logging.DEBUG, logger="mcp_synology.core.client.catalog"):
        assert apis.negotiate_version("SYNO.A", max_version=5) == 5
        assert apis.negotiate_version("SYNO.B") == 1
    assert caplog.messages == [
        "Negotiated SYNO.A: v5 (NAS v3-v6, requested v1-v5)",
        "Negotiated SYNO.B: v1 (NAS v1-v1, requested v1-vmax)",
    ]
