"""The import contracts in `.importlinter` hold (#910, Phase 0): core never imports a module,
modules never import each other, and the server reaches a module only through its package."""

from __future__ import annotations

import configparser
import shutil
import subprocess
import sys
from pathlib import Path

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
