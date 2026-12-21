"""Tests for scripts/release_notes.py, the GitHub Release's notes in publish.yml (#1005)."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from types import ModuleType

_SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
_LINK = "Full changelog, with maintenance updates: "
_CHANGELOG = """# Changelog

## Unreleased

<!-- towncrier release notes start -->

## 1.2.3 (2026-12-21)

**Security release:** a fix.

**Highlights:** what it means.

### Added

- **New** (#10): a thing.

### Fixed

- **Bug** (#11): fixed.

### Maintenance

- **CI** (#12): a job.
- **Bump** (#13): a dependency.

## 1.2.2 (2026-12-01)

### Fixed

- **Old** (#9): earlier.

### Maintenance

- **Older CI** (#8): earlier.
"""


def _load() -> ModuleType:
    # publish.yml runs it as `python scripts/release_notes.py`, which puts scripts/ on the path
    # for its `from check_release import ...`.
    if str(_SCRIPTS) not in sys.path:
        sys.path.insert(0, str(_SCRIPTS))
    spec = importlib.util.spec_from_file_location("release_notes", _SCRIPTS / "release_notes.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


script = _load()


def test_the_notes_leave_maintenance_out_and_link_the_full_changelog() -> None:
    notes = script.release_notes(_CHANGELOG, "v1.2.3", "owner/repo")
    assert notes == (
        "**Security release:** a fix.\n\n**Highlights:** what it means.\n\n### Added\n\n"
        "- **New** (#10): a thing.\n\n### Fixed\n\n- **Bug** (#11): fixed.\n\n"
        f"{_LINK}https://github.com/owner/repo/blob/v1.2.3/CHANGELOG.md\n"
    )


def test_only_the_versions_own_section_is_read() -> None:
    notes = script.release_notes(_CHANGELOG, "v1.2.2", "owner/repo")
    assert notes == (
        "### Fixed\n\n- **Old** (#9): earlier.\n\n"
        f"{_LINK}https://github.com/owner/repo/blob/v1.2.2/CHANGELOG.md\n"
    )


def test_a_category_after_maintenance_is_kept() -> None:
    """Maintenance is towncrier's last type, but a hand-edited section might add one after it."""
    changelog = _CHANGELOG.replace(
        "- **Bump** (#13): a dependency.\n",
        "- **Bump** (#13): x.\n\n### Security\n\n- **Dep** (#14): y.\n",
    )
    notes = script.release_notes(changelog, "v1.2.3", "o/r")
    assert notes is not None
    assert "### Maintenance" not in notes and "(#12)" not in notes and "(#13)" not in notes
    assert "### Security\n\n- **Dep** (#14): y." in notes


def test_crlf_line_ends_read_as_lf() -> None:
    notes = script.release_notes(_CHANGELOG.replace("\n", "\r\n"), "v1.2.3", "o/r")
    assert notes == script.release_notes(_CHANGELOG, "v1.2.3", "o/r")


def test_no_section_gives_none() -> None:
    assert script.release_notes(_CHANGELOG, "v9.9.9", "o/r") is None
    # A prefix of another version isn't its section.
    assert script.release_notes(_CHANGELOG, "v1.2", "o/r") is None


def test_it_runs_as_publish_yml_runs_it(tmp_path: Path) -> None:
    (tmp_path / "CHANGELOG.md").write_text(_CHANGELOG, encoding="utf-8")
    run = [sys.executable, str(_SCRIPTS / "release_notes.py")]
    done = subprocess.run(
        [*run, "v1.2.3", "o/r", "notes.md"], cwd=tmp_path, capture_output=True, text=True
    )
    assert done.returncode == 0, done.stdout + done.stderr
    assert (tmp_path / "notes.md").read_text(encoding="utf-8").startswith("**Security release:**")
    missing = subprocess.run(
        [*run, "v9.9.9", "o/r", "notes.md"], cwd=tmp_path, capture_output=True, text=True
    )
    assert missing.returncode == script.NO_SECTION and "::error::" in missing.stdout
    usage = subprocess.run(run, cwd=tmp_path, capture_output=True, text=True)
    assert usage.returncode == 2
