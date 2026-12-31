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
from mcp_synology.modules.containers.images import list_image_tags, search_image_registry
from mcp_synology.modules.containers.logs import get_container_log, list_container_events
from mcp_synology.modules.downloadstation.tasks import list_downloads
from mcp_synology.modules.packages.search import search_packages
from mcp_synology.modules.photos.browse import list_photo_collections, list_photos
from mcp_synology.modules.storage.disks import get_disk
from mcp_synology.modules.storage.snapshots import list_snapshots
from mcp_synology.modules.surveillance.logs import list_surveillance_logs
from mcp_synology.modules.surveillance.recordings import list_camera_snapshots, list_recordings

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src" / "mcp_synology"
SNAPSHOTS = ROOT / "tests" / "snapshots" / "list_tools"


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


_LATEST = "For the newest tasks, use sort_by='created' with offset=0."
_PAGE = "Page through the queue with offset; the footer gives the next offset."

# Each tool that refuses a paging value: its handler, the arguments it can't do without, its
# operation's name, and each ranged argument's accepted range as the refusal writes it, the
# values just outside it, and the suggestion.
REFUSES: dict[str, tuple[Any, dict[str, Any], str, dict[str, tuple[str, list[int], Any]]]] = {
    "get_disk": (
        get_disk,
        {"disk": "sda"},
        "Get disk",
        {"history_limit": ("1–100", [0, 101], None)},
    ),
    "list_camera_snapshots": (
        list_camera_snapshots,
        {},
        "List camera snapshots",
        {"offset": ("0 or more", [-1], None), "limit": ("1–500", [0, 501], None)},
    ),
    "list_downloads": (
        list_downloads,
        {},
        "List downloads",
        {"offset": ("0 or more", [-1], _LATEST), "limit": ("1 or more", [0], _PAGE)},
    ),
    "list_photo_collections": (
        list_photo_collections,
        {"type": "album"},
        "List photo collections",
        {"offset": ("0 or more", [-1], None), "limit": ("1–1,000", [0, 1_001], None)},
    ),
    "list_photos": (
        list_photos,
        {},
        "List photos",
        {"offset": ("0 or more", [-1], None), "limit": ("1–500", [0, 501], None)},
    ),
    "list_recordings": (
        list_recordings,
        {},
        "List recordings",
        {"offset": ("0 or more", [-1], None), "limit": ("1–500", [0, 501], None)},
    ),
    "list_snapshots": (
        list_snapshots,
        {},
        "List snapshots",
        {"offset": ("0 or more", [-1], None), "limit": ("1–500", [0, 501], None)},
    ),
    "list_surveillance_logs": (
        list_surveillance_logs,
        {},
        "List Surveillance Station logs",
        {"offset": ("0 or more", [-1], None), "limit": ("1–500", [0, 501], None)},
    ),
    "search_packages": (
        search_packages,
        {},
        "Search packages",
        {"offset": ("0 or more", [-1], None), "limit": ("1–200", [0, 201], None)},
    ),
    "get_container_log": (
        get_container_log,
        {"container": "c"},
        "Get container log",
        {"offset": ("0 or more", [-1], None), "limit": ("1–500", [0, 501], None)},
    ),
    "list_container_events": (
        list_container_events,
        {},
        "List container events",
        {"offset": ("0 or more", [-1], None), "limit": ("1–500", [0, 501], None)},
    ),
    "search_image_registry": (
        search_image_registry,
        {"query": "q"},
        "Search image registry",
        {"limit": ("1–50", [0, 51], None)},
    ),
    "list_image_tags": (
        list_image_tags,
        {"image": "i"},
        "List image tags",
        {"limit": ("1–500", [0, 501], None)},
    ),
}

# File Station refuses none: a negative offset is read as 0 (#389) and `limit=0` as all.
REFUSES_NONE = {
    ("list_files", "offset"),
    ("list_files", "limit"),
    ("list_recycle_bin", "offset"),
    ("list_recycle_bin", "limit"),
    ("search_files", "limit"),
}


@pytest.mark.parametrize(
    ("tool", "param", "value"),
    [
        (tool, param, value)
        for tool, (_, _, _, ranged) in REFUSES.items()
        for param, (_, values, _) in ranged.items()
        for value in values
    ],
)
async def test_each_tool_refuses_through_the_shared_check(
    tool: str, param: str, value: int
) -> None:
    """Refused, in the shared wording, before the tool sends a request of its own."""
    handler, required, operation, ranged = REFUSES[tool]
    accepted, _, suggestion = ranged[param]
    client = MagicMock()
    with pytest.raises(ToolError) as exc:
        await handler(client, **required, **{param: value})
    error = _error(exc)
    assert error["message"] == f"{operation} failed: {param} must be {accepted}."
    assert (error["param"], error["value"]) == (param, value)
    assert error.get("suggestion") == suggestion
    assert client.mock_calls == []


_RANGED = {"offset", "limit", "history_limit"}


def test_every_paging_argument_is_covered() -> None:
    """Every `offset`, `limit` or `history_limit` a tool serves is in `REFUSES`, whose test then
    needs the shared check, or in `REFUSES_NONE`: a new tool's can't go unchecked unnoticed."""
    served = json.loads(
        (SNAPSHOTS / "all-modules-write.json").read_text(encoding="utf-8"),
    )
    tools = served["tools"] if isinstance(served, dict) else served
    arguments = {
        (tool["name"], param)
        for tool in tools
        for param in tool["inputSchema"].get("properties", {})
        if param in _RANGED
    }
    refuses = {(tool, param) for tool, (_, _, _, ranged) in REFUSES.items() for param in ranged}
    assert arguments == refuses | REFUSES_NONE


def test_no_module_writes_its_own_paging_refusal() -> None:
    """No code under `modules/` defines a `check_range` or `check_paging` of its own, or builds a
    refusal naming a paging argument as a literal (``param="offset"``)."""
    found = []
    for path in sorted((SRC / "modules").rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            where = f"{path.relative_to(SRC)}:{getattr(node, 'lineno', 0)}"
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and (
                node.name.strip("_") in {"check_range", "check_paging"}
            ):
                found.append(f"{where} def {node.name}")
            if isinstance(node, ast.Call):
                found += [
                    f"{where} param={kw.value.value!r}"
                    for kw in node.keywords
                    if kw.arg == "param"
                    and isinstance(kw.value, ast.Constant)
                    and kw.value.value in _RANGED
                ]
    assert not found, f"Use core.paging.check_range instead: {found}"
