"""Ratchets that only tighten: function complexity and file length in `src/` (#910, Phase 0).

`tests/ratchets.json` lists every function over `MAX_COMPLEXITY` (ruff's C901, mccabe) and
every file over `MAX_LINES`, each at its current value. A function is keyed by its qualified
name (``path::Class.method``, ``path::outer.<locals>.inner``, a property's setter as
``path::Class.x.setter``), so two methods of one name in a file are told apart. A new one
over the limit fails, and so does one that grows. One that shrinks or drops under the limit
fails too, until its entry is lowered or removed, so the baseline only ever tightens:

    UPDATE_RATCHETS=1 uv run pytest --no-cov tests/test_ratchets.py

It also holds how many errors give no advice (`NoSuggestion`, #1022): `error_response` requires
a suggestion or that marker, and the count only goes down too.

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

from tests.test_hidden_characters import _in_ci

ROOT = Path(__file__).resolve().parent.parent
BASELINE = ROOT / "tests" / "ratchets.json"
MAX_COMPLEXITY = 10
MAX_LINES = 1000
_NAME = re.compile(r"`(?P<name>.+?)` is too complex \((?P<value>\d+) > \d+\)")


def _qualified_names(path: Path) -> dict[int, tuple[str, str]]:
    """Each function in ``path`` by the line of its name: its qualified name, and its own."""
    names: dict[int, tuple[str, str]] = {}

    def walk(node: ast.AST, prefix: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef):
                name = f"{prefix}{child.name}"
                # A property's setter or deleter repeats the getter's name: it's named by its
                # decorator, which stays put whatever else is added.
                for decorator in child.decorator_list:
                    if (
                        isinstance(decorator, ast.Attribute)
                        and isinstance(decorator.value, ast.Name)
                        and decorator.value.id == child.name
                        and decorator.attr in ("setter", "deleter")
                    ):
                        name = f"{name}.{decorator.attr}"
                names[child.lineno] = (name, child.name)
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
        encoding="utf-8",
        check=False,
    )
    assert run.returncode == 0, run.stdout + run.stderr
    found: dict[str, int] = {}
    names: dict[Path, dict[int, tuple[str, str]]] = {}
    for item in json.loads(run.stdout):
        match = _NAME.fullmatch(item["message"])
        assert match, item["message"]
        file = Path(item["filename"]).resolve()
        if file not in names:
            names[file] = _qualified_names(file)
        name, own = names[file].get(item["location"]["row"], ("", ""))
        assert own == match["name"], (item, name)
        key = f"{file.relative_to(ROOT).as_posix()}::{name}"
        # Only a def repeated at one level (an `if`/`else` pair, an @overload's implementation)
        # can share a qualified name; numbering them by place would let a renumbering hide
        # growth (pre-QA r5, r6 on #910's Phase 0).
        assert key not in found, (
            f"Two functions over {MAX_COMPLEXITY} share the name {key}: give one another name, "
            "or the ratchet can't tell them apart"
        )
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


def _no_suggestions() -> int:
    """How many `NoSuggestion(...)` markers `src/` has: errors that give no advice."""
    return sum(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name | ast.Attribute)
        and (node.func.id if isinstance(node.func, ast.Name) else node.func.attr) == "NoSuggestion"
        for path in (ROOT / "src").rglob("*.py")
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
    )


def _problems(kind: str, limit: int, now: dict[str, int], allowed: dict[str, int]) -> list[str]:
    problems: list[str] = []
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
                problems.append(
                    f"{key}: {kind} {value}, possibly moved from {moved[0]} ({was}): {change}"
                )
            elif len(moved) == 1:
                problems.append(
                    f"{key}: {kind} {value}, not in the baseline; possibly moved from "
                    f"{moved[0]} ({allowed[moved[0]]}), as {len(claims)} new entries share its name"
                )
            elif moved:
                problems.append(
                    f"{key}: {kind} {value}, not in the baseline; possibly moved from one of "
                    + ", ".join(f"{old} ({allowed[old]})" for old in moved)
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
    now = {"complexity": _complexity(), "lines": _lengths(), "no_suggestion": _no_suggestions()}
    if os.environ.get("UPDATE_RATCHETS") == "1":
        assert not _in_ci(), "UPDATE_RATCHETS=1 is refused in CI: rewrite the baseline locally"
        BASELINE.write_text(
            json.dumps(now, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
        )
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    problems = _problems(
        "complexity", MAX_COMPLEXITY, now["complexity"], baseline["complexity"]
    ) + _problems("lines", MAX_LINES, now["lines"], baseline["lines"])
    if now["no_suggestion"] > baseline["no_suggestion"]:
        problems.append(
            f"NoSuggestion markers grew from {baseline['no_suggestion']} to "
            f"{now['no_suggestion']}: give the new error a suggestion"
        )
    elif now["no_suggestion"] < baseline["no_suggestion"]:
        problems.append(
            f"NoSuggestion markers fell from {baseline['no_suggestion']} to "
            f"{now['no_suggestion']}: lower no_suggestion"
        )
    assert not problems, "\n".join(
        [
            *problems,
            "To rewrite tests/ratchets.json: "
            "UPDATE_RATCHETS=1 uv run pytest --no-cov tests/test_ratchets.py",
        ]
    )
