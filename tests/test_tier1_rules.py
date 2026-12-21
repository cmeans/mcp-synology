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
    "search, count and confirm before moving or copying": (
        "find them with search_files first",
        ("copy_files", "move_files"),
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

# Claude Code cuts a tool description after this many characters.
_DESCRIPTION_CUT = 4096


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


def test_every_description_is_within_claude_codes_cut() -> None:
    long = {n: len(str(t["description"])) for n, t in _tools().items()}
    assert {n: c for n, c in long.items() if c >= _DESCRIPTION_CUT} == {}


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


def test_the_shell_rule_matches_local_machines() -> None:
    """The reply's shell rule says what LOCAL MACHINE says, for each shell."""
    local = (_ROOT / "src" / "mcp_synology" / "instructions" / "local.md").read_text("utf-8")
    for part in ("'\\''", "-LiteralPath", "' ‘ ’ ‚ ‛", "Windows cmd, double quotes"):
        assert part in local
        assert part in SAVED_PATH_IN_A_SHELL
