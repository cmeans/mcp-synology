"""Tool parameter types and texts that more than one tool module uses, or used to copy (#910)."""

# No `from __future__ import annotations`: pydantic reads these types at run time.

import re
from pathlib import Path
from typing import Annotated

from pydantic import BeforeValidator

from mcp_synology.core.local_paths import roots_for_description


def whole_number(value: object) -> int:
    """A whole number, or its digits as text. Anything else is refused: pydantic would read true
    and false as 1 and 0 (`album_ids=[true]` would delete album 1, `camera_id: true` was camera
    1, `steps: true` moved a camera a step), and 5.0, "5.0", "+5" or "1_000" as numbers too. The
    server words the refusal (`_validation_error_response`)."""
    if type(value) is int:
        return value
    if isinstance(value, str) and value.strip().isascii() and value.strip().isdigit():
        return int(value.strip())
    raise ValueError("not a whole number, or its digits")


# A numeric ID (a Photos item's, a camera's). The parameter's name says it's an ID, so its
# digits as text are the same ID: there's nothing to tell apart.
WholeId = Annotated[int, BeforeValidator(whole_number)]
# A count (move_camera's `steps`).
WholeCount = Annotated[int, BeforeValidator(whole_number)]

# A name or a path, never an ID: a number is that name (`2024`), as the smart-album condition
# already took it (#609). Its schema says text only: Gemini's tool calling rejects a union type
# (`["integer", "string"]`), and so do other strict clients, so no served schema declares one
# (#615); a number still arrives as that name. Optional (`NumberIsText | None`), its validator
# means the SDK still reads JSON-looking text first, so `null`, `[1]` and `{}` are refused for it,
# where a `str | None` gets them as sent (server/CLAUDE.md, #621, #994).
NumberIsText = Annotated[str, BeforeValidator(lambda v: str(v) if type(v) is int else v)]


# Times a tool takes (#997). A user's "9:00" is their own clock, not UTC: a model that passes it
# without their offset, or with UTC's, is hours off. Every parameter that takes an instant says
# so, through these, so the wording can't drift between tools. No example offset: a model with no
# zone known would copy it, an hour off in daylight time (pre-QA r1).
USER_TIME = (
    "A user's time is in their own zone, not UTC: end the date-time with their UTC offset at "
    "that time (`±HH:MM`, + or -; daylight time changes it), or ask them for it."
)
# For a parameter that reads a time with no zone as UTC.
NO_ZONE_MEANS_UTC = f"No zone means UTC. {USER_TIME}"
# For a parameter that refuses a time with no zone.
ZONE_REQUIRED = f"A date-time needs a zone. {USER_TIME}"
# For a parameter that reads a date alone as a UTC day.
DATE_IS_UTC = "for the user's day, pass a date-time"
# Examples never show a real offset, which a model with no zone known would copy (pre-QA r2).
ZONED_EXAMPLE = "2026-12-19T09:00±HH:MM"

# A date with an offset after it (`2026-12-19-06:00`): Python reads each as a time of day
# (06:00), or not at all, never as the day in that zone, so it's refused rather than read hours
# off (pre-QA r1 to r3 on #997).
_DATE_WITH_ZONE = re.compile(
    # A calendar or week date (weekday or not), extended or basic, then any character but a
    # letter, digit, `_` or whitespace (a sign or a dash) before two digits, or Z, then anything.
    # A letter other than Z, or `_`, there is a separator, not a zone: the time reads as no
    # zone, so as UTC. Other punctuation (`.`, `/`, `:`) is refused too, which is safe.
    # `fromisoformat` takes any one character between a date and a time as the separator, so
    # every sign or dash (ASCII, the minus sign ISO 8601 names, `±`, an en dash, fullwidth
    # forms) reads as one; listing them missed some twice (pre-QA r3, r4).
    r"(?:\d{4}-?\d{2}-?\d{2}|\d{4}-?W\d{2}(?:-?\d)?)\s*(?:[^\w\s]\d{2}|Z).*",
    re.IGNORECASE | re.DOTALL,
)
DATE_WITH_ZONE_PROBLEM = "is a date with a zone, which would read as a time of day"
# What a date with a zone should be instead, by the bound the parameter is (QA round 1 on #999:
# the day's start, offered for an end too, left the whole day out with no error). Placeholders,
# never a date: echoing the date given brought its own edge cases (an invalid weekday read as
# Monday, 9999-12-31's next day, an invented time; pre-QA r9, r10), and a model fills in the
# date it was given anyway. An exclusive end (`mtime_to`) can't tell "before that day" from
# "through it", so it names both.
_START_FIX = "for a day in a zone, give its start as a date-time: `YYYY-MM-DDT00:00±HH:MM`"
_END_FIX = "for a day in a zone, give its last second as a date-time: `YYYY-MM-DDT23:59:59±HH:MM`"
_BEFORE_FIX = (
    "for a day in a zone, give a date-time: before that day, its start "
    "(`YYYY-MM-DDT00:00±HH:MM`); through it, the next day's start"
)


def zone_fix(*, end: bool = False, before: bool = False) -> str:
    """The advice for a date with a zone, for an inclusive ``end``, an exclusive one
    (``before``), or a start."""
    return _BEFORE_FIX if before else _END_FIX if end else _START_FIX


def date_with_zone(text: str) -> bool:
    """Whether `text` is a date with a zone after it, which `fromisoformat` misreads."""
    return _DATE_WITH_ZONE.fullmatch(text.strip()) is not None


def local_dest_folder(roots: list[Path]) -> str:
    """The description of a `dest_folder` on this machine, naming the allowed folders."""
    return (
        f"An existing local folder: {roots_for_description(roots)}, or one below it; default the "
        "allowed folder, when there's only one."
    )
