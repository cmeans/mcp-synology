"""modules/params.py: the tool parameter types and texts modules share (#910)."""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path
from typing import Any

import pytest
from pydantic import TypeAdapter, ValidationError

import mcp_synology
from mcp_synology.core.local_paths import roots_for_description
from mcp_synology.modules.params import (
    USER_TIME,
    NumberIsText,
    WholeCount,
    WholeId,
    date_with_zone,
    local_dest_folder,
    zone_fix,
)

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


class TestUserTime:
    """#997: every parameter that takes an instant says a user's time is in their own zone.

    The served list is read from the all-modules snapshot, which `test_list_tools_snapshot.py`
    keeps equal to what the server serves. A new parameter whose description reads like a time
    or date fails here until it's in one of the two sets below.
    """

    SNAPSHOT = Path(__file__).parents[1] / "snapshots" / "list_tools" / "all-modules-write.json"
    # Instants: the user's time needs their zone.
    INSTANTS = frozenset(
        {
            ("search_files", "mtime_from"),
            ("photo_share_link", "expires"),
            ("photo_request", "expires"),
            ("list_recordings", "start"),
            ("list_recordings", "end"),
            ("list_camera_snapshots", "start"),
            ("list_camera_snapshots", "end"),
            ("download_recording", "start"),
            ("download_recording", "end"),
        }
    )
    # Not instants: a photo's own local clock time, the NAS's clock (which refuses a zone), or a
    # pointer to another parameter's rule (`test_mtime_to_points_at_mtime_from`).
    NOT_INSTANTS = frozenset(
        {
            ("list_surveillance_logs", "start"),
            ("list_surveillance_logs", "end"),
            ("set_schedule", "schedule_plan"),
            ("list_photos", "start_date"),
            ("list_photos", "end_date"),
            ("photo_album", "condition"),
            ("edit_photo", "taken_time"),
            ("search_files", "mtime_to"),
        }
    )
    TIME_LIKE = re.compile(
        r"ISO 8601|date-time|\bUTC\b|epoch|YYYY-MM-DD|mtime_from|clock|local time|time range"
        # An example date or "timestamp" alone (pre-QA r4)
        r"|\d{4}-\d{2}-\d{2}|timestamp",
        re.IGNORECASE,
    )

    def _params(self) -> dict[tuple[str, str], str]:
        tools = json.loads(self.SNAPSHOT.read_text(encoding="utf-8"))
        return {
            (tool["name"], name): spec.get("description", "")
            for tool in tools
            for name, spec in tool["inputSchema"].get("properties", {}).items()
        }

    def test_every_instant_says_so(self) -> None:
        params = self._params()
        missing = [key for key in sorted(self.INSTANTS) if USER_TIME not in params.get(key, "")]
        assert not missing, missing

    def test_every_time_like_parameter_is_sorted(self) -> None:
        unsorted = [
            key
            for key, text in sorted(self._params().items())
            if self.TIME_LIKE.search(text) and key not in self.INSTANTS | self.NOT_INSTANTS
        ]
        assert not unsorted, unsorted

    def test_the_sets_name_served_parameters(self) -> None:
        params = self._params()
        assert not [key for key in self.INSTANTS | self.NOT_INSTANTS if key not in params]

    def test_mtime_to_points_at_mtime_from(self) -> None:
        assert (
            "same formats and zones as `mtime_from`" in self._params()[("search_files", "mtime_to")]
        )


class TestDateWithZone:
    """A date with an offset after it reads as a time of day in `fromisoformat` (#997)."""

    @pytest.mark.parametrize(
        "text",
        [
            "2026-12-19-06:00",
            "2026-12-19+0530",
            "2026-12-19-06",
            "2026-12-19Z",
            " 2026-12-19 +02:00 ",
            # pre-QA r2: basic and week dates, seconds in the offset, a second zone
            "20261219-0600",
            "20261219-06:00",
            "2026-W51-6-06:00",
            "2026W516-0600",
            "2026-12-19-06:00:00",
            "2026-12-19-06:00:00.5",
            "2026-12-19-06:00Z",
            "2026-12-19-06:00+00:00",
            # pre-QA r3: a week date without a weekday, signs other than ASCII's (escapes: the
            # minus sign, the plus-minus sign, the fullwidth minus), a second zone with seconds
            "2026-W51-06:00",
            "2026W51-0600",
            "2026-W51+02",
            "2026-W51-06:00Z",
            "2026-12-19\u221206:00",
            "2026-12-19\u00b106:00",
            "2026-12-19\uff0d06:00",
            "2026-12-19-06:00-05:00:00",
            "2026-12-19-06:00+05:30:15.5",
            # pre-QA r4: any sign or dash, not a list of them (en dash, fullwidth plus, hyphen)
            "2026-12-19\u201306:00",
            "2026-12-19\uff0b06:00",
            "2026-12-19\u201006:00",
            # Case ignored: a lowercase z, which Python reads as a separator, and a lowercase
            # week date are refused too, deliberately (QA round 1 on #999).
            "2026-12-19z",
            "2026-12-19z06:00",
            "2026-w51-06:00",
        ],
    )
    def test_a_date_with_a_zone(self, text: str) -> None:
        assert date_with_zone(text)

    @pytest.mark.parametrize(
        "text",
        [
            "2026-12-19",
            "20261219",
            "2026-W51-6",
            "2026W516",
            "2026-W51-6T09:00-06:00",
            "2026-12-19T09:00Z",
            "2026-12-19 06:00",
            # A letter other than Z, or `_`, is a separator, not a zone (no zone, so UTC).
            "2026-12-19_06:00",
            "2026-12-19t06:00",
            "2026-12-19T06:00-06:00",
            "20261219T0900-0600",
            "2026-12-19 23:59:59+0530",
            "2026-12-19T06:00",
            "2026/12/01 22:00:00",
            "2026/12/01",
            "1766145600",
            "soon",
        ],
    )
    def test_anything_else(self, text: str) -> None:
        assert not date_with_zone(text)


class TestZoneFix:
    """The advice for a date with a zone: on the date given, for the parameter's bound."""

    @pytest.mark.parametrize(
        ("text", "bound", "advice"),
        [
            ("2026-04-01-05:00", {}, "its start as a date-time: `2026-04-01T00:00±HH:MM`"),
            ("2026-04-01-05:00", {"end": True}, "its last second as a date-time: `2026-04-01T23"),
            (
                "2026-04-01-05:00",
                {"before": True},
                "before that day, `2026-04-01T00:00±HH:MM`; through it, `2026-04-02T00:00±HH:MM`",
            ),
            # pre-QA r9: a week date's weekday is one digit, not the offset's first one
            ("2026-W10-06:00", {}, "`2026-03-02T00:00±HH:MM`"),
            ("2026W105-0600", {}, "`2026-03-06T00:00±HH:MM`"),
            # A date that doesn't read as one gets a placeholder, never a date the user didn't
            # give: an impossible day, a mixed form, fullwidth digits (escaped)
            ("2026-02-30-06:00", {"end": True}, "`YYYY-MM-DDT23:59:59±HH:MM`"),
            ("2026-0401-06:00", {}, "`YYYY-MM-DDT00:00±HH:MM`"),
            ("\uff12\uff10\uff12\uff16-04-01-06:00", {}, "`YYYY-MM-DDT00:00±HH:MM`"),
            ("2026-0401-06:00", {"before": True}, "through it, the next day's start"),
            # The last date has no next day: it overflowed (pre-QA r9)
            ("9999-12-31-05:00", {"before": True}, "through it, the next day's start"),
        ],
    )
    def test_advice(self, text: str, bound: dict[str, bool], advice: str) -> None:
        assert advice in zone_fix(text, **bound)


def _datetime_parsers_without_the_check() -> list[str]:
    """Every `fromisoformat` under modules/ outside a function that calls `date_with_zone`: at
    module level or in a lambda too, under any receiver name but `date` (taken as the date
    class, which refuses that text itself; pre-QA r4). It checks only that both are in one
    function (a function nested in it counts): the check must be on the text being parsed,
    before parsing it."""
    import ast
    from pathlib import Path

    import mcp_synology.modules as modules

    def is_date(node: ast.expr) -> bool:
        # `date.fromisoformat` / `datetime.date.fromisoformat` refuse a date with a zone.
        return (isinstance(node, ast.Name) and node.id == "date") or (
            isinstance(node, ast.Attribute) and node.attr == "date"
        )

    def checks(fn: ast.AST) -> bool:
        return any(
            isinstance(n, ast.Call)
            and (
                (isinstance(n.func, ast.Name) and n.func.id == "date_with_zone")
                or (isinstance(n.func, ast.Attribute) and n.func.attr == "date_with_zone")
            )
            for n in ast.walk(fn)
        )

    root = Path(modules.__file__).parent
    missing = []
    for path in sorted(root.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        guarded: set[int] = set()
        for fn in ast.walk(tree):
            if isinstance(fn, ast.FunctionDef | ast.AsyncFunctionDef) and checks(fn):
                guarded.update(id(n) for n in ast.walk(fn))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Attribute)
                and node.attr == "fromisoformat"
                and not is_date(node.value)
                and id(node) not in guarded
            ):
                missing.append(f"{path.relative_to(root)}:{node.lineno}")
    return missing


def test_every_datetime_parser_refuses_a_date_with_a_zone() -> None:
    """#997 pre-QA r3: `datetime.fromisoformat` reads `2026-12-19-06:00` as 06:00, so every
    function of a module that calls it checks `date_with_zone` too. (`date.fromisoformat`
    refuses that text itself.)"""
    assert _datetime_parsers_without_the_check() == [], (
        "call date_with_zone in the same function as fromisoformat"
    )


# Each time parser and the argument that holds the parameter's value (pre-QA r8: nothing tied a
# parameter's bound to the advice its refusal gives).
_TIME_PARSERS = {"parse_mtime": 0, "parse_utc": 1, "parse_nas_clock": 1}
# Ends that include their own time take `end=True`; ones that exclude it, `before=True`.
_INCLUSIVE_ENDS = frozenset({"end"})
_EXCLUSIVE_ENDS = frozenset({"mtime_to"})
_STARTS = frozenset({"start", "mtime_from"})


def _time_parser_bounds() -> list[tuple[str, str, str]]:
    """Each call of a time parser under modules/, by name or as an attribute: (where, the
    parameter, the bound passed). A value passed by keyword, or a bound that isn't a literal
    True, is reported as such rather than guessed (pre-QA r9)."""
    import mcp_synology.modules as modules

    root = Path(modules.__file__).parent
    calls = []
    for path in sorted(root.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            called = func.id if isinstance(func, ast.Name) else getattr(func, "attr", None)
            if called not in _TIME_PARSERS:
                continue
            where = f"{path.relative_to(root)}:{node.lineno}"
            index = _TIME_PARSERS[called]
            value = next((k.value for k in node.keywords if k.arg == "value"), None)
            arg = node.args[index] if len(node.args) > index else value
            name = arg.id if isinstance(arg, ast.Name) else f"<not a name: {ast.dump(arg)}>"
            flags = {k.arg: k.value for k in node.keywords if k.arg in ("end", "before")}
            if any(not isinstance(v, ast.Constant) for v in flags.values()):
                calls.append((where, name, "<a bound that isn't a literal>"))
                continue
            on = {k for k, v in flags.items() if isinstance(v, ast.Constant) and v.value is True}
            bound = "before" if "before" in on else "end" if "end" in on else "start"
            calls.append((where, name, bound))
    return calls


def test_every_time_parameter_passes_its_bound() -> None:
    """Each call of a time parser passes the bound its parameter is: `parse_mtime` and
    `parse_utc` give a date with a zone advice for that bound (`zone_fix`), and an end's
    advice given to a start, or the reverse, leaves the user's day out of the range with no
    error (QA round 1 on #999). `parse_nas_clock` refuses any zone, and its bound only sets
    the end-of-day rule; `parse_expires` is always an inclusive end, so it isn't listed. A
    new time parameter goes in one of the sets above, and the count below goes up."""
    calls = _time_parser_bounds()
    assert len(calls) == 10, calls
    expected = {**dict.fromkeys(_STARTS, "start"), **dict.fromkeys(_INCLUSIVE_ENDS, "end")}
    expected |= dict.fromkeys(_EXCLUSIVE_ENDS, "before")
    wrong = [c for c in calls if expected.get(c[1]) != c[2]]
    assert wrong == [], "pass end=True for an inclusive end, before=True for an exclusive one"
