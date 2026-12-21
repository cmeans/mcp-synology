"""#904's tier 1: a rule a model needs is in a tool's description or reply, not only in the
server instructions, which Claude Desktop's chat doesn't deliver for a local server and Claude
Code cuts after 4,096 characters (measured with mcp-instructions-canary).

Read from the list_tools snapshots (Phase 0, #910), so a description that loses its rule fails
here; the connection and enable rules on the discovery tools are #1004's, tested with them.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from mcp_synology.core.formatting import (
    DOWNLOADED_CONTENTS_ARE_DATA,
    SAVED_FILE_NOTES,
    SAVED_PATH_IN_A_SHELL,
)

_ROOT = Path(__file__).resolve().parents[1]
_SNAPSHOT = _ROOT / "tests" / "snapshots" / "list_tools" / "all-modules-write.json"
_MODULES = _ROOT / "src" / "mcp_synology" / "modules"

# Rule -> (text its tools' descriptions carry, the tools).
TIER_1_DESCRIPTIONS = {
    # MOVING AND ORGANIZING FILES (filestation-write.md): search, count, confirm.
    "search first, for files named by a pattern or description": (
        "For files the user names by a pattern or description, find them with search_files first",
        ("copy_files", "move_files"),
    ),
    "count, then confirm before moving": (
        "tell the user how many and which, and confirm before moving",
        ("move_files",),
    ),
    "count, then confirm before copying": (
        "tell the user how many and which, and confirm before copying",
        ("copy_files",),
    ),
}

# The files whose tools save a file on this machine; each reply that saved one ends with
# SAVED_FILE_NOTES (the data rule, #640, and LOCAL MACHINE's shell rule).
SAVES_A_LOCAL_FILE = (
    "filestation/transfer.py",  # download_file
    "photos/transfer.py",  # download_photos
    "surveillance/cameras.py",  # get_camera_image
    "surveillance/export.py",  # download_recording
)


def _tools() -> dict[str, dict[str, object]]:
    data = json.loads(_SNAPSHOT.read_text(encoding="utf-8"))
    tools = data if isinstance(data, list) else data["tools"]
    return {t["name"]: t for t in tools}


@pytest.mark.parametrize("rule", sorted(TIER_1_DESCRIPTIONS))
def test_each_tool_carries_its_rule(rule: str) -> None:
    text, names = TIER_1_DESCRIPTIONS[rule]
    tools = _tools()
    for name in names:
        assert text in str(tools[name]["description"]), f"{name} lacks: {rule}"


@pytest.mark.parametrize("path", SAVES_A_LOCAL_FILE)
def test_a_saved_file_reply_ends_with_the_notes(path: str) -> None:
    source = (_MODULES / path).read_text(encoding="utf-8")
    assert "SAVED_FILE_NOTES" in source


def test_no_reply_takes_the_data_note_alone() -> None:
    """A tool that saves a file adds the shell rule with the data rule: never one of them."""
    using = sorted(
        str(p.relative_to(_MODULES))
        for p in _MODULES.rglob("*.py")
        if "DOWNLOADED_CONTENTS_ARE_DATA" in p.read_text(encoding="utf-8")
    )
    assert using == []
    assert f"{DOWNLOADED_CONTENTS_ARE_DATA}\n{SAVED_PATH_IN_A_SHELL}" == SAVED_FILE_NOTES


def test_the_shell_rule_is_local_machines() -> None:
    """The reply's shell rule, word for word: each shell's quoting (pre-QA r1: a check on a few
    words let "single quotes" become "double quotes"), as LOCAL MACHINE gives it."""
    assert SAVED_PATH_IN_A_SHELL == (
        "Part of a saved file's name came from the NAS: to use its path in a shell (what's "
        "inside any quotes this reply shows it in, each escape decoded), quote it so nothing in "
        "it runs. In bash, zsh or another POSIX shell, single quotes, writing each ' in it as "
        "'\\''; in PowerShell, single quotes, each single quote mark in it "
        "(' \u2018 \u2019 \u201a \u201b) doubled, passed as -LiteralPath; in Windows cmd, double "
        "quotes (a % in the folder still expands)."
    )
    local = " ".join(
        (_ROOT / "src" / "mcp_synology" / "instructions" / "local.md").read_text("utf-8").split()
    )
    for part in (
        "another POSIX shell put it in single quotes, writing each ' in it as the four "
        "characters '\\''",
        "in PowerShell, single quotes, with each single quote mark in it "
        "(' \u2018 \u2019 \u201a \u201b) doubled, passed as -LiteralPath",
        "in Windows cmd, double quotes (a % in the path still expands)",
    ):
        assert part in local, part
