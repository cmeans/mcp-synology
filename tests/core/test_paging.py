"""The one check of a paging or other ranged argument (`core/paging.py`, #910)."""

from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from mcp_synology.core.paging import check_range
from mcp_synology.modules.downloadstation.tasks import list_downloads
from mcp_synology.modules.photos.browse import list_photo_collections, list_photos

SRC = Path(__file__).resolve().parents[2] / "src" / "mcp_synology"


def _error(exc: pytest.ExceptionInfo[ToolError]) -> dict[str, Any]:
    return json.loads(str(exc.value))["error"]  # type: ignore[no-any-return]


class TestCheckRange:
    def test_in_range_passes(self) -> None:
        check_range("List things", "limit", 1, 1, 500)
        check_range("List things", "limit", 500, 1, 500)
        check_range("List things", "offset", 10**9, 0, None)

    @pytest.mark.parametrize(
        ("param", "value", "low", "high", "message"),
        [
            ("limit", 0, 1, 500, "List things failed: limit must be 1–500."),
            ("limit", 501, 1, 500, "List things failed: limit must be 1–500."),
            ("limit", 5_000, 1, 1_000, "List things failed: limit must be 1–1,000."),
            ("offset", -1, 0, None, "List things failed: offset must be 0 or more."),
        ],
    )
    def test_out_of_range_is_refused(
        self, param: str, value: int, low: int, high: int | None, message: str
    ) -> None:
        with pytest.raises(ToolError) as exc:
            check_range("List things", param, value, low, high)
        error = _error(exc)
        assert error["code"] == "invalid_parameter"
        assert error["message"] == message
        assert error["param"] == param
        assert error["value"] == value
        assert error["retryable"] is False

    def test_a_boolean_is_refused_in_a_direct_call(self) -> None:
        with pytest.raises(ToolError):
            check_range("List things", "limit", True, 1, 500)

    def test_the_suggestion_is_kept(self) -> None:
        with pytest.raises(ToolError) as exc:
            check_range("List things", "offset", -1, 0, None, suggestion="Start at 0.")
        assert _error(exc)["suggestion"] == "Start at 0."


@pytest.mark.parametrize(
    ("call", "message", "suggestion"),
    [
        (
            lambda c: list_downloads(c, offset=-1),
            "List downloads failed: offset must be 0 or more.",
            "For the newest tasks, use sort_by='created' with offset=0.",
        ),
        (
            lambda c: list_downloads(c, limit=0),
            "List downloads failed: limit must be 1 or more.",
            "Page through the queue with offset; the footer gives the next offset.",
        ),
        (
            lambda c: list_photos(c, offset=-1),
            "List photos failed: offset must be 0 or more.",
            None,
        ),
        (lambda c: list_photos(c, limit=501), "List photos failed: limit must be 1–500.", None),
        (
            lambda c: list_photo_collections(c, type="album", limit=0),
            "List photo collections failed: limit must be 1–1,000.",
            None,
        ),
    ],
)
async def test_each_module_refuses_through_the_shared_check(
    call: Any, message: str, suggestion: str | None
) -> None:
    """Refused before any request: the client is a mock that fails on any use."""
    client = MagicMock(side_effect=AssertionError("no request expected"))
    with pytest.raises(ToolError) as exc:
        await call(client)
    error = _error(exc)
    assert error["message"] == message
    assert error.get("suggestion") == suggestion
    client.request.assert_not_called()


_RANGED = {"offset", "limit", "history_limit"}


def test_no_module_writes_its_own_paging_refusal() -> None:
    """The guard: a refusal naming a paging argument (``param="offset"``, ``"limit"``,
    ``"history_limit"``) is built only in `core/paging.py`. File Station clamps a negative
    offset and reads ``limit=0`` as all (#389), so it refuses none."""
    found = []
    for path in sorted((SRC / "modules").rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call):
                continue
            for kw in node.keywords:
                if (
                    kw.arg == "param"
                    and isinstance(kw.value, ast.Constant)
                    and kw.value.value in _RANGED
                ):
                    found.append(f"{path.relative_to(SRC)}:{node.lineno} {kw.value.value}")
    assert not found, f"Use core.paging.check_range instead: {found}"
