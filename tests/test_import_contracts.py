"""The import contracts in `.importlinter` hold (#910, Phase 0): core never imports a module,
modules never import each other, and the server reaches a module only through its package."""

from __future__ import annotations

import ast
import configparser
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from mcp_synology.server.registry import _MODULE_REGISTRY

ROOT = Path(__file__).resolve().parent.parent


def test_import_contracts_hold() -> None:
    # Beside this interpreter, not on PATH: CI's floor job runs `.venv/bin/python -m pytest`
    # without the virtualenv's scripts on PATH (pre-QA r1 on #910's Phase 0).
    lint_imports = shutil.which("lint-imports", path=str(Path(sys.executable).parent))
    assert lint_imports, "import-linter isn't installed: uv sync --extra dev"
    run = subprocess.run(
        [lint_imports, "--no-cache"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    assert run.returncode == 0, run.stdout + run.stderr


def _config() -> configparser.ConfigParser:
    config = configparser.ConfigParser()
    config.read(ROOT / ".importlinter", encoding="utf-8")
    return config


def test_no_import_exceptions() -> None:
    """`.importlinter` has no exceptions: Phase 1 moved the shared helpers into core (#910). An
    exception added with its import would hide it, so the shared code goes into core instead."""
    config = _config()
    found = sorted(
        line.strip()
        for section in config.sections()
        for line in config[section].get("ignore_imports", "").splitlines()
        if line.strip()
    )
    assert not found, f"Import exceptions: {found}. Move the shared code into core instead."


def test_every_module_is_in_the_independence_contract() -> None:
    """A module left out of the list could import any other one and the contract would hold:
    the list is every module the server registers."""
    listed = set(_config()["importlinter:contract:modules-independent"]["modules"].split())
    assert listed == {f"mcp_synology.modules.{name}" for name in _MODULE_REGISTRY}


# An example of the config to write, in an error about `modules:`. The rest of its text is checked.
_MAY_NAME = "(filestation: {enabled: true})"


def _module_names(source: str) -> list[str]:
    """Where ``source`` names a module, one of its tools or its DSM APIs, in its text, imports or
    names; not in comments or docstrings."""
    infos = [m.MODULE_INFO for m in _MODULE_REGISTRY.values()]
    # "system" and "storage" are also plain words (`platform.system()`), and so is `rename`:
    # only as a whole text, an import, or beside "module".
    names = sorted(set(_MODULE_REGISTRY) - {"system", "storage"})
    tools = sorted({t.name for i in infos for t in i.tools} - {"rename"})
    phrases = [re.escape(str(i.package)) for i in infos if i.package]
    phrases += ["File Station", "Storage Manager", r"\b(?:system|storage) module"]
    apis = sorted({re.escape(r.api_name) for i in infos for r in i.required_apis})
    words = re.compile(
        "|".join([*names, *(rf"\b{t}\b" for t in tools), *phrases, *(rf"{a}\b" for a in apis)])
        + r"|SYNO\.\w+Station|SYNO\.Foto",
        re.IGNORECASE,
    )
    tree = ast.parse(source)
    docs = {
        id(n.body[0].value)
        for n in ast.walk(tree)
        if isinstance(n, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef)
        and n.body
        and isinstance(n.body[0], ast.Expr)
    }
    found = []
    for node in ast.walk(tree):
        texts: list[str] = []
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs:
            text = node.value.replace(_MAY_NAME, "")
            if words.search(text) or text in _MODULE_REGISTRY:
                texts = [text]
        elif isinstance(node, ast.Import | ast.ImportFrom):
            base = f"{node.module}." if isinstance(node, ast.ImportFrom) else ""
            parts = [f"{base}{a.name}" for a in node.names]
            texts = [
                t for t in parts if re.search(rf"modules\.({'|'.join(_MODULE_REGISTRY)})\b", t)
            ]
        else:
            given = [getattr(node, a, None) for a in ("id", "attr", "name", "arg")]
            texts = [g for g in given if isinstance(g, str) and any(n in g.lower() for n in names)]
        found += [f"{getattr(node, 'lineno', '?')} {t[:60]!r}" for t in texts]
    return found


def test_the_server_names_no_module() -> None:
    """What the server needs to know of a module is on its `ModuleInfo` (instructions, local-file
    tools, transfers, parameter names), so adding a module changes only the registry (#910, Phase
    3)."""
    found = [
        f"{path.name}:{where}"
        for path in sorted((ROOT / "src/mcp_synology/server").rglob("*.py"))
        if path.name != "registry.py"
        for where in _module_names(path.read_text(encoding="utf-8"))
    ]
    assert not found, f"Put it on the module's ModuleInfo instead: {found}"


@pytest.mark.parametrize(
    "line",
    [
        "from mcp_synology.modules.photos import MODULE_INFO as _M",
        "from mcp_synology.modules import storage",
        "import mcp_synology.modules.system",
        "def _photos_notice(): ...",
        "def f(photos): ...",
        "dict(photos=1)",
        "x = 'photos_write'",
        "x = 'storage'",
        "x = 'SYNO.Storage.CGI.Storage'",
        "x = 'SYNO.Core.System'",
        "x = 'SYNO.FileStation.Upload/upload'",
        "x = 'the storage module needs an administrator'",
        "x = f'SURVEILLANCE STATION: {y}'",
        "x = 'Photos keeps its own library'",
        "x = 'use list_files first'",
        "x = 'use photos (filestation: {enabled: true}).'",
    ],
)
def test_a_module_named_in_the_server_is_found(line: str) -> None:
    assert _module_names(line), line
