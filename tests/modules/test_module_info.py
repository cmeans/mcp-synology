"""What each `ModuleInfo` tells the server matches the module (#910, Phase 3): a name that's wrong
here would otherwise leave a line out of the instructions or a refusal, with nothing failing."""

from __future__ import annotations

import importlib
import inspect
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from mcp_synology.modules.runtime import module_local_roots
from mcp_synology.server import create_server
from mcp_synology.server.registry import _MODULE_REGISTRY
from tests.conftest import make_test_config

INFOS = {name: module.MODULE_INFO for name, module in _MODULE_REGISTRY.items()}


def _parameters(module: str) -> set[str]:
    """Every parameter of the module's tools."""
    settings = {t.setting: True for t in INFOS[module].tools if t.setting}
    config = make_test_config(
        modules={module: {"enabled": True, "permission": "admin", "settings": settings}}
    )
    tools: Any = create_server(config)._tool_manager  # type: ignore[attr-defined]
    return {p for t in tools.list_tools() for p in inspect.signature(t.fn).parameters}


@pytest.mark.parametrize("module", INFOS)
def test_names_are_the_modules_own(module: str) -> None:
    info = INFOS[module]
    tools = {t.name for t in info.tools}
    if info.local_files:
        assert set(info.local_files.tools) <= tools
    apis = {r.api_name for r in info.required_apis}
    assert {call.split("/")[0] for call in info.transfers} <= apis
    if info.free_text_parameters or info.renamed_parameters:
        parameters = _parameters(module)
        assert info.free_text_parameters <= parameters
        for old, new in info.renamed_parameters.items():
            assert old not in parameters
            assert set(new) <= parameters


def test_local_file_modules_say_so() -> None:
    """A module whose settings take local folders has the tools that use them in LOCAL PATHS."""
    with_folders = {
        name
        for name, info in INFOS.items()
        if info.settings_schema and "allowed_local_paths" in info.settings_schema.model_fields
    }
    assert with_folders == {name for name, info in INFOS.items() if info.local_files}


def test_no_renamed_parameter_is_in_two_modules() -> None:
    """The server merges them into one table, where the later module's would win."""
    renamed = [old for info in INFOS.values() for old in info.renamed_parameters]
    assert len(renamed) == len(set(renamed))


def test_every_replaced_photos_parameter_is_named() -> None:
    """The old names, written out: a misspelled one would only lose its refusal's advice."""
    assert set(INFOS["photos"].renamed_parameters) == {
        "album",
        "albums",
        "person",
        "target",
        "merge",
        "folder",
        "folders",
        "parent",
        "destination",
    }


@pytest.mark.parametrize("module", ["storage", "surveillance", "packages", "containers"])
def test_a_spec_quotes_the_section_as_sent(module: str) -> None:
    instructions = importlib.import_module(f"mcp_synology.modules.{module}.instructions")
    spec = Path(__file__).parents[2] / f"docs/specs/{module}-module-spec.md"
    text = instructions.section(writes=True)
    assert text in spec.read_text(encoding="utf-8")


@pytest.mark.parametrize("module", ["photos", "filestation"])
def test_a_local_folder_that_cant_be_used_names_its_module(module: str) -> None:
    settings = SimpleNamespace(allowed_local_paths=["~no-such-user-here/x"])
    with pytest.raises(ValueError, match=f"{module} setting allowed_local_paths"):
        module_local_roots(module, settings, None)
