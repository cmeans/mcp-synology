"""The API versions File Station asks for."""

from __future__ import annotations

import ast
from pathlib import Path

from mcp_synology.modules import filestation

# Functions whose call takes the highest version the NAS offers.
UNCAPPED: set[str] = set()


def test_every_negotiated_version_stops_at_2() -> None:
    """v3 reads its parameters as JSON, and losing one of these caps has failed silently on DSM
    7.x (CLAUDE.md, Version pinning). The mocked NAS offers some of the APIs only up to v2, so
    the tools' own tests can't show a lost one."""
    calls, uncapped = 0, set()
    for file in sorted(Path(filestation.__file__).parent.rglob("*.py")):
        for function in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
            if not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            for node in ast.walk(function):
                if not (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "negotiate_version"
                ):
                    continue
                calls += 1
                caps = [k.value for k in node.keywords if k.arg == "max_version"]
                if [ast.unparse(c) for c in caps] != ["2"]:
                    uncapped.add(function.name)
    assert calls >= 12
    assert uncapped == UNCAPPED
