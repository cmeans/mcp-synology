"""Golden snapshot of the tools every module serves, at every permission tier, and of the
server instructions served with them (#910, Phase 0).

The refactor moves code without changing behavior: what a client receives from `list_tools`
(names, titles, descriptions, compacted input schemas, annotations, icons, `_meta`) must stay
byte-identical across a move PR. A change that's meant to alter it regenerates the snapshot in
the same PR, so the diff shows exactly what clients will see. The instructions are kept beside
each case's tools as ``<case>.instructions.txt``: the PERMISSIONS block they carry is built from
the same tiers.

    UPDATE_SNAPSHOTS=1 uv run pytest --no-cov tests/test_list_tools_snapshot.py

The home folder is pinned to ``/home/snapshot`` (over conftest's temporary one) and the platform
label to Linux; the snapshots hold POSIX paths, so the file skips on Windows. They cover the
default settings, plus one case with the other modules at ``enabled: false`` and one with
changed settings (``CHANGED`` and ``CHANGED_SERVER``).
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest
from mcp.client import Client

from mcp_synology.server import create_server
from mcp_synology.server.registry import _MODULE_REGISTRY
from tests.conftest import make_test_config
from tests.test_hidden_characters import _HIDDEN, _in_ci

SNAPSHOTS = Path(__file__).parent / "snapshots" / "list_tools"
TIERS = ("read", "write", "admin")
CASES = [(module, tier) for module in sorted(_MODULE_REGISTRY) for tier in TIERS]
# Every module at once, as a full config serves them: the order across modules counts too.
ALL = "all-modules"
# One module served, every other one listed with `enabled: false`: the instructions then say
# how to turn each on, text no default case shows.
DISABLED = "disabled-modules"
# Every module, with the settings below changed.
SETTINGS = "all-modules-settings"
HOME = "/home/snapshot"
UPDATE = "UPDATE_SNAPSHOTS=1 uv run pytest --no-cov tests/test_list_tools_snapshot.py"


# On Windows the pinned home is written with backslashes and resolves under a drive, so the
# text differs: the snapshots are for Linux and macOS (QA r1 on #914). CI runs Linux.
pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="the snapshots hold POSIX paths (Linux and macOS)"
)


def _updating() -> bool:
    """`UPDATE_SNAPSHOTS=1` rewrites the snapshots, which would make CI pass anything."""
    if os.environ.get("UPDATE_SNAPSHOTS") != "1":
        return False
    assert not _in_ci(), "UPDATE_SNAPSHOTS=1 is refused in CI: rewrite the snapshots locally"
    return True


@pytest.fixture(autouse=True)
def _pinned_home(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", HOME)
    monkeypatch.setenv("USERPROFILE", HOME)
    monkeypatch.setattr("mcp_synology.server._platform_label", lambda: "Linux")


async def _served(modules: dict[str, Any], **top_level: Any) -> tuple[str, str]:
    """The tools as an MCP client receives them, in the order the server lists them, as JSON,
    and the server's instructions."""
    config = make_test_config(modules=modules, check_for_updates=False, **top_level)
    server = create_server(config)
    async with Client(server) as client:
        tools = (await client.list_tools()).tools
    dumped = [t.model_dump(mode="json", by_alias=True, exclude_none=True) for t in tools]
    # Keys keep the order the server sends: clients show parameters in that order.
    text = json.dumps(dumped, indent=2, ensure_ascii=False) + "\n"
    instructions = (server.instructions or "") + "\n"
    # Allowed local folders are shown resolved: where /home is a link (Fedora Atomic's
    # /var/home), the pinned home would read differently.
    resolved = str(Path(HOME).resolve())
    return _visible(text.replace(resolved, HOME)), _visible(instructions.replace(resolved, HOME))


def _visible(text: str) -> str:
    """Each character the hidden-character guard refuses in a tracked file, written as the
    placeholder ``<U+XXXX>``, so the snapshot can be committed. A placeholder can't be confused
    with served text: the served text never holds ``<U+`` itself."""
    assert "<U+" not in text, (
        "served text holds '<U+': the snapshot's placeholders would be unclear"
    )
    return _HIDDEN.sub(lambda m: "".join(f"<U+{ord(c):04X}>" for c in m[0]), text)


def _modules(module: str, tier: str) -> dict[str, Any]:
    if module == DISABLED:
        return {
            name: {"enabled": name == "system", "permission": tier}
            for name in sorted(_MODULE_REGISTRY)
        }
    names = sorted(_MODULE_REGISTRY) if module in (ALL, SETTINGS) else [module]
    served: dict[str, Any] = {name: {"enabled": True, "permission": tier} for name in names}
    if module == SETTINGS:
        for name, settings in CHANGED.items():
            served[name]["settings"] = settings
    return served


# The module settings the served text depends on. Each module that uses local files has folders
# of its own, so one shown for another module's tool can't pass.
CHANGED: dict[str, dict[str, Any]] = {
    "containers": {"allow_create": True},
    "downloadstation": {"allowed_local_paths": [f"{HOME}/torrents"]},
    "filestation": {
        "allowed_local_paths": [f"{HOME}/files", f"{HOME}/more files"],
        "default_download_dir": f"{HOME}/incoming",
    },
    "photos": {"allowed_local_paths": [f"{HOME}/pictures"]},
    "surveillance": {
        "allowed_local_paths": [f"{HOME}/cameras"],
        "max_recording_seconds": 60,
    },
}
# The same for the settings above the modules. Not here: `instructions_file`, which replaces the
# whole text; the host and port, the same in every case; and the update notice, off in these tests.
CHANGED_SERVER: dict[str, Any] = {
    "alias": "Snapshot NAS",
    "custom_instructions": "Ask before deleting anything.",
    "allowed_local_paths": [f"{HOME}/shared"],
}
EXTRA = [(ALL, "write"), (DISABLED, "read"), (SETTINGS, "write")]


@pytest.mark.parametrize(
    ("module", "tier"),
    [*CASES, *EXTRA],
    ids=[f"{m}-{t}" for m, t in (*CASES, *EXTRA)],
)
async def test_served_tools_match_the_snapshot(module: str, tier: str) -> None:
    tools, instructions = await _served(
        _modules(module, tier), **(CHANGED_SERVER if module == SETTINGS else {})
    )
    for text, path in (
        (tools, SNAPSHOTS / f"{module}-{tier}.json"),
        (instructions, SNAPSHOTS / f"{module}-{tier}.instructions.txt"),
    ):
        if _updating():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8", newline="\n")
        assert path.exists(), f"No snapshot {path.name}: run {UPDATE}"
        assert text == path.read_text(encoding="utf-8"), (
            f"{module} at {tier} serves something other than {path.name}. If that's intended, "
            f"regenerate it ({UPDATE}) and keep the diff in the PR."
        )


def test_each_module_with_local_folders_has_its_own_in_the_settings_case() -> None:
    for name, module in _MODULE_REGISTRY.items():
        schema = module.MODULE_INFO.settings_schema
        if schema is not None and "allowed_local_paths" in schema.model_fields:
            assert "allowed_local_paths" in CHANGED.get(name, {}), f"add {name} to CHANGED"


def test_every_snapshot_is_a_case() -> None:
    """A snapshot left behind for a module or tier that's gone would pass unnoticed."""
    names = [f"{m}-{t}" for m, t in (*CASES, *EXTRA)]
    expected = {f"{n}{suffix}" for n in names for suffix in (".json", ".instructions.txt")}
    found = {p.name for p in SNAPSHOTS.iterdir()}
    stale, missing = sorted(found - expected), sorted(expected - found)
    assert not stale, f"Delete the snapshots for cases that are gone: {stale}"
    assert not missing, f"Run {UPDATE} for the missing ones: {missing}"
