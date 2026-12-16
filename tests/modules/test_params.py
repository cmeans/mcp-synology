"""modules/params.py: the tool parameter types and texts modules share (#910)."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

import pytest
from pydantic import TypeAdapter, ValidationError

import mcp_synology
from mcp_synology.core.local_paths import roots_for_description
from mcp_synology.modules.params import NumberIsText, WholeCount, WholeId, local_dest_folder

MODULES = Path(mcp_synology.__file__).parent / "modules"


@pytest.mark.parametrize("kind", [WholeId, WholeCount], ids=["id", "count"])
class TestWholeNumber:
    @pytest.mark.parametrize(("value", "read"), [(5, 5), (-5, -5), ("5", 5), (" 007 ", 7)])
    def test_a_whole_number_or_its_digits(self, kind: Any, value: object, read: int) -> None:
        assert TypeAdapter(kind).validate_python(value) == read

    @pytest.mark.parametrize(
        "value", [True, False, 5.0, "5.0", "+5", "-5", "1_000", "", "five", "٥", None, [5]]
    )
    def test_anything_else_is_refused(self, kind: Any, value: object) -> None:
        with pytest.raises(ValidationError):
            TypeAdapter(kind).validate_python(value)

    def test_the_schema_is_a_plain_integer(self, kind: Any) -> None:
        assert TypeAdapter(kind).json_schema() == {"type": "integer"}


class TestNumberIsText:
    @pytest.mark.parametrize(
        ("value", "read"), [("Trips", "Trips"), ("2024", "2024"), (2024, "2024")]
    )
    def test_a_number_is_that_name(self, value: object, read: str) -> None:
        assert TypeAdapter(NumberIsText).validate_python(value) == read

    @pytest.mark.parametrize("value", [True, 5.0, None, ["a"]])
    def test_anything_else_is_refused(self, value: object) -> None:
        with pytest.raises(ValidationError):
            TypeAdapter(NumberIsText).validate_python(value)

    def test_the_schema_is_plain_text(self) -> None:
        """No union type: strict clients reject one (#615)."""
        assert TypeAdapter(NumberIsText).json_schema() == {"type": "string"}


def test_a_dest_folder_names_the_allowed_folders(tmp_path: Path) -> None:
    assert local_dest_folder([tmp_path]) == (
        f"An existing local folder: {roots_for_description([tmp_path])}, or one below it; "
        "default the allowed folder, when there's only one."
    )
    assert str(tmp_path) in local_dest_folder([tmp_path])


def test_no_module_makes_its_own_copy() -> None:
    """The guard: under `modules/`, only `params.py` uses `BeforeValidator` or writes out the
    `dest_folder` description."""
    found = []
    for path in sorted(MODULES.rglob("*.py")):
        if path == MODULES / "params.py":
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom) and any(
                alias.name == "BeforeValidator" for alias in node.names
            ):
                found.append(f"{path.relative_to(MODULES)}:{node.lineno} BeforeValidator")
            if isinstance(node, ast.Attribute) and node.attr == "BeforeValidator":
                found.append(f"{path.relative_to(MODULES)}:{node.lineno} BeforeValidator")
            if isinstance(node, ast.Constant) and "An existing local folder: " in str(node.value):
                found.append(f"{path.relative_to(MODULES)}:{node.lineno} dest_folder's text")
    assert not found, f"Use modules/params.py: {found}"


@pytest.mark.parametrize("value", [True, 5.0, "+5", "Ada", "9" * 5_000])
def test_a_condition_id_follows_the_same_rule(value: object) -> None:
    from mcp.server.mcpserver.exceptions import ToolError

    from mcp_synology.modules.photos.albums import condition_id

    assert condition_id("Create album", " 12 ", "person_ids").id == 12
    with pytest.raises(ToolError, match="condition person_ids are IDs, not"):
        condition_id("Create album", value, "person_ids")
