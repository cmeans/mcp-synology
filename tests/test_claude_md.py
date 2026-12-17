"""CLAUDE.md is loaded into every session, so it stays short and the detail is kept beside the code
(#910, Phase 8)."""

from __future__ import annotations

import re
import zipfile
from pathlib import Path
from typing import TYPE_CHECKING

from tests.test_hidden_characters import _tracked_files

if TYPE_CHECKING:
    import pytest

ROOT = Path(__file__).resolve().parent.parent
LIMIT = 16 * 1024
# A folder's file stays small enough to read whole alongside the code it's about.
FOLDER_LIMIT = 40_000


def _folder_notes() -> set[str]:
    """Each folder with a CLAUDE.md of its own, as the root's table writes it: every tracked one
    but the root's, wherever it is (pre-QA r2: `src/` and `tests/` only missed `scripts/`). Git's
    list, not the file system's, which in a checkout holds worktrees' copies too; outside a
    checkout the tests that use it skip, as the hidden-character guard does."""
    return {
        f"{path.parent.relative_to(ROOT).as_posix()}/"
        for path in _tracked_files()
        if path.name == "CLAUDE.md" and path.parent != ROOT
    }


def test_the_root_file_stays_short() -> None:
    size = len((ROOT / "CLAUDE.md").read_bytes())
    assert size <= LIMIT, f"{size} bytes: put a rule for one folder in that folder's CLAUDE.md"


def test_no_folder_s_file_is_cut_short() -> None:
    sizes = {
        folder: len((ROOT / folder / "CLAUDE.md").read_text("utf-8")) for folder in _folder_notes()
    }
    assert {folder: size for folder, size in sizes.items() if size > FOLDER_LIMIT} == {}


def test_the_root_file_lists_every_folder_s_notes() -> None:
    table = re.findall(r"^\| `([^`]+/)` \|", (ROOT / "CLAUDE.md").read_text("utf-8"), re.M)
    assert len(table) == len(set(table))
    assert set(table) == _folder_notes()


def test_the_wheel_leaves_them_out(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from hatchling.build import build_wheel

    monkeypatch.chdir(ROOT)
    with zipfile.ZipFile(tmp_path / build_wheel(str(tmp_path))) as wheel:
        names = wheel.namelist()
    assert "mcp_synology/core/client/calls.py" in names
    assert [n for n in names if n.endswith("CLAUDE.md")] == []
