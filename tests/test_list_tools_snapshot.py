"""Golden snapshot of the tools every module serves, at every permission tier (#910, Phase 0).

The refactor moves code without changing behavior: what a client receives from `list_tools`
(names, titles, descriptions, compacted input schemas, annotations, icons, `_meta`) must stay
byte-identical across a move PR. A change that's meant to alter it regenerates the snapshot in
the same PR, so the diff shows exactly what clients will see:

    UPDATE_SNAPSHOTS=1 uv run pytest tests/test_list_tools_snapshot.py
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest
from mcp.client import Client

from mcp_synology.server import _MODULE_REGISTRY, create_server
from tests.conftest import make_test_config

SNAPSHOTS = Path(__file__).parent / "snapshots" / "list_tools"
TIERS = ("read", "write", "admin")
CASES = [(module, tier) for module in sorted(_MODULE_REGISTRY) for tier in TIERS]
# Every module at once, as a full config serves them: the order across modules counts too.
ALL = "all-modules"


async def _served_tools(modules: dict[str, Any]) -> list[dict[str, Any]]:
    """The tools as an MCP client receives them, in the order the server lists them."""
    server = create_server(make_test_config(modules=modules, check_for_updates=False))
    async with Client(server) as client:
        tools = (await client.list_tools()).tools
    return [t.model_dump(mode="json", by_alias=True, exclude_none=True) for t in tools]


def _text(tools: list[dict[str, Any]]) -> str:
    """The tools as JSON, with this run's home folder (the default local folders' parent, a
    temporary folder under pytest) written as ``<HOME>``."""
    text = json.dumps(tools, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
    return text.replace(json.dumps(str(Path.home()), ensure_ascii=False)[1:-1], "<HOME>")


def _modules(module: str, tier: str) -> dict[str, Any]:
    names = sorted(_MODULE_REGISTRY) if module == ALL else [module]
    return {name: {"enabled": True, "permission": tier} for name in names}


@pytest.mark.parametrize(
    ("module", "tier"),
    [*CASES, (ALL, "write")],
    ids=[*(f"{m}-{t}" for m, t in CASES), f"{ALL}-write"],
)
async def test_served_tools_match_the_snapshot(module: str, tier: str) -> None:
    text = _text(await _served_tools(_modules(module, tier)))
    path = SNAPSHOTS / f"{module}-{tier}.json"
    if os.environ.get("UPDATE_SNAPSHOTS") == "1":
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    assert path.exists(), f"No snapshot {path.name}: run with UPDATE_SNAPSHOTS=1"
    assert text == path.read_text(encoding="utf-8"), (
        f"{module} at {tier} serves different tools than {path.name}. If that's intended, "
        "regenerate it with UPDATE_SNAPSHOTS=1 and keep the diff in the PR."
    )


def test_every_snapshot_is_a_case() -> None:
    """A snapshot left behind for a module or tier that's gone would pass unnoticed."""
    expected = {f"{m}-{t}.json" for m, t in CASES} | {f"{ALL}-write.json"}
    assert {p.name for p in SNAPSHOTS.glob("*.json")} == expected
