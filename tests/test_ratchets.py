"""Ratchets that only tighten: function complexity and file length in `src/` (#910, Phase 0).

`tests/ratchets.json` lists every function over `MAX_COMPLEXITY` (ruff's C901, mccabe) and
every file over `MAX_LINES`, each at its current value. A function is keyed by its qualified
name (``path::Class.method``, ``path::outer.<locals>.inner``), so two methods of one name in a
file are told apart. A new one over the limit fails, and so
does one that grows. One that shrinks or drops under the limit fails too, until its entry is
lowered or removed, so the baseline only ever tightens:

    UPDATE_RATCHETS=1 uv run pytest --no-cov tests/test_ratchets.py

That rewrite takes any value as it is, a grown one too: the diff of `tests/ratchets.json` is
what review reads, and a line that goes up needs a reason in the PR.
"""

from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASELINE = ROOT / "tests" / "ratchets.json"
MAX_COMPLEXITY = 10
MAX_LINES = 1000
_NAME = re.compile(r"`(?P<name>.+?)` is too complex \((?P<value>\d+) > \d+\)")


def _qualified_names(path: Path) -> dict[int, str]:
    """Each function in ``path`` by the line of its name, as its qualified name."""
    names: dict[int, str] = {}
    seen: dict[str, int] = {}

    def walk(node: ast.AST, prefix: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef):
                name = f"{prefix}{child.name}"
                # A property's setter or deleter is named by its decorator, which stays put
                # whatever else is added. Any other repeat (an @overload, a conditional def)
                # is told apart by its place among them, and `_problems` compares those as a
                # group, so a renumbering can't hide growth.
                for decorator in child.decorator_list:
                    if (
                        isinstance(decorator, ast.Attribute)
                        and isinstance(decorator.value, ast.Name)
                        and decorator.value.id == child.name
                        and decorator.attr in ("setter", "deleter")
                    ):
                        name = f"{name}.{decorator.attr}"
                seen[name] = seen.get(name, 0) + 1
                if seen[name] > 1:
                    name = f"{name}#{seen[name]}"
                names[child.lineno] = name
                walk(child, f"{name}.<locals>.")
            elif isinstance(child, ast.ClassDef):
                walk(child, f"{prefix}{child.name}.")
            else:
                walk(child, prefix)

    walk(ast.parse(path.read_text(encoding="utf-8")), "")
    return names


def _complexity() -> dict[str, int]:
    """Each function in `src/` over the limit, as ``path::qualified name``, with its complexity."""
    run = subprocess.run(
        [
            sys.executable,
            "-m",
            "ruff",
            "check",
            "src",
            "--select",
            "C901",
            "--config",
            f"lint.mccabe.max-complexity={MAX_COMPLEXITY}",
            "--output-format",
            "json",
            "--exit-zero",
            "--quiet",
            # A C901 noqa comment, a per-file ignore or an exclude in the project's ruff config
            # would hide a function from the ratchet, which then asks for its entry's removal
            # and stops guarding it (pre-QA r1 and r2 on #910's Phase 0).
            "--ignore-noqa",
            "--isolated",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    found: dict[str, int] = {}
    names: dict[Path, dict[int, str]] = {}
    for item in json.loads(run.stdout):
        match = _NAME.fullmatch(item["message"])
        assert match, item["message"]
        file = Path(item["filename"]).resolve()
        if file not in names:
            names[file] = _qualified_names(file)
        name = names[file].get(item["location"]["row"])
        bare = name.split("#")[0].removesuffix(".setter").removesuffix(".deleter") if name else ""
        assert bare.rsplit(".", 1)[-1] == match["name"], (item, name)
        key = f"{file.relative_to(ROOT).as_posix()}::{name}"
        assert key not in found, f"Two functions named {key}: the ratchet can't tell them apart"
        found[key] = int(match["value"])
    return found


def _lengths() -> dict[str, int]:
    """Each file in `src/` over the limit, with its line count."""
    found: dict[str, int] = {}
    for path in sorted((ROOT / "src").rglob("*.py")):
        lines = len(path.read_text(encoding="utf-8").splitlines())
        if lines > MAX_LINES:
            found[path.relative_to(ROOT).as_posix()] = lines
    return found


def _repeats(kind: str, now: dict[str, int], allowed: dict[str, int]) -> tuple[list[str], set[str]]:
    """Problems with names repeated in one file (``f``, ``f#2``...), compared as a group:
    their numbers follow their order, so adding or removing one renumbers the rest. The group's
    values are compared largest first; which def holds which value can't be known, so removing
    one def while another grows to its old value reads as the removal alone (none exist today
    but the property accessors, which are named by their decorator)."""
    bases = {key.split("#")[0] for key in (*now, *allowed) if "#" in key}
    problems: list[str] = []
    keys: set[str] = set()
    for base in sorted(bases):
        group = {key for key in (*now, *allowed) if key.split("#")[0] == base}
        keys |= group
        was = sorted((allowed[k] for k in group if k in allowed), reverse=True)
        is_ = sorted((now[k] for k in group if k in now), reverse=True)
        if len(is_) > len(was) or any(a > b for a, b in zip(is_, was, strict=False)):
            problems.append(f"{base} (repeated name): {kind} grew from {was} to {is_}")
        elif is_ != was:
            problems.append(f"{base} (repeated name): {kind} fell from {was} to {is_}: rewrite")
    return problems, keys


def _problems(kind: str, limit: int, now: dict[str, int], allowed: dict[str, int]) -> list[str]:
    problems, repeated = _repeats(kind, now, allowed)
    now = {k: v for k, v in now.items() if k not in repeated}
    allowed = {k: v for k, v in allowed.items() if k not in repeated}
    gone = allowed.keys() - now
    new = now.keys() - allowed.keys()

    def name(key: str) -> str:
        """A function's qualified name, or a file's name: what stays the same when it moves."""
        return key.rsplit("::", 1)[-1] if "::" in key else key.rsplit("/", 1)[-1]

    for key, value in sorted(now.items()):
        if key not in allowed:
            # A function or file that moved (Phases 3-6) shows as gone in one place and new in
            # another: name where it was, and whether it grew on the way. Only a one-to-one
            # match is named as the origin; otherwise every candidate is listed.
            moved = [old for old in sorted(gone) if name(old) == name(key)]
            claims = [other for other in new if name(other) == name(key)]
            if len(moved) == 1 and len(claims) == 1:
                was = allowed[moved[0]]
                change = "grew" if value > was else "kept" if value == was else "fell"
                problems.append(f"{key}: {kind} {value}, moved from {moved[0]} ({was}): {change}")
            elif len(moved) == 1:
                problems.append(
                    f"{key}: {kind} {value}, not in the baseline; possibly moved from "
                    f"{moved[0]} ({allowed[moved[0]]}), as {len(claims)} new entries share its name"
                )
            elif moved:
                problems.append(
                    f"{key}: {kind} {value}, not in the baseline; moved from one of "
                    + ", ".join(f"{old} ({allowed[old]})" for old in moved)
                    + "?"
                )
            else:
                problems.append(f"{key}: {kind} {value}, over {limit} and not in the baseline")
        elif value > allowed[key]:
            problems.append(f"{key}: {kind} grew from {allowed[key]} to {value}")
        elif value < allowed[key]:
            problems.append(f"{key}: {kind} fell from {allowed[key]} to {value}: lower its entry")
    problems += [f"{key}: gone, or now within {limit}: remove its entry" for key in sorted(gone)]
    return problems


def test_complexity_and_file_length_only_tighten() -> None:
    now = {"complexity": _complexity(), "lines": _lengths()}
    if os.environ.get("UPDATE_RATCHETS") == "1":
        BASELINE.write_text(json.dumps(now, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    problems = _problems(
        "complexity", MAX_COMPLEXITY, now["complexity"], baseline["complexity"]
    ) + _problems("lines", MAX_LINES, now["lines"], baseline["lines"])
    assert not problems, "\n".join(
        [
            *problems,
            "To rewrite tests/ratchets.json: "
            "UPDATE_RATCHETS=1 uv run pytest --no-cov tests/test_ratchets.py",
        ]
    )
