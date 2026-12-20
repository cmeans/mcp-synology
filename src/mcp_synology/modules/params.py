"""Tool parameter types and texts that more than one tool module uses, or used to copy (#910)."""

# No `from __future__ import annotations`: pydantic reads these types at run time.

import datetime as _dt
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
# The date at the start of a date with a zone. A weekday is one digit not followed by another, so
# `2026-W10-06:00` is week 10, not weekday 0 (pre-QA r9).
_DATE_PART = re.compile(r"\d{4}-?\d{2}-?\d{2}|\d{4}-?W\d{2}(?:-?[1-7](?!\d))?", re.IGNORECASE)


def _given_day(text: str) -> _dt.date | None:
    """The date `text` starts with, or None when it doesn't read as one (`2026-02-30`, a
    mixed extended and basic form, other digits than ASCII's)."""
    found = _DATE_PART.match(text.strip())
    try:
        return _dt.date.fromisoformat(found.group().upper()) if found else None
    except ValueError:
        return None


def given_date(text: str) -> str:
    """The date `text` starts with, for advice; `YYYY-MM-DD` when it doesn't read as one, never
    a real date the user didn't give, which a model would follow (pre-QA r9)."""
    day = _given_day(text)
    return day.isoformat() if day else "YYYY-MM-DD"


def zone_fix(text: str, *, end: bool = False, before: bool = False) -> str:
    """What a date with a zone should be instead, by the bound the parameter is (QA round 1 on
    #999: the day's start, offered for an end too, left the whole day out with no error), on
    the date given (pre-QA r8). An inclusive ``end`` takes the day's last second. An exclusive
    one (``before``: `mtime_to`) can't tell "before that day" from "through it", so it names
    both (pre-QA r8); with no date to add a day to (unreadable, or 9999-12-31), it says
    "the next day's start" (pre-QA r9: the last date overflowed)."""
    day = _given_day(text)
    shown = day.isoformat() if day else "YYYY-MM-DD"
    first = f"`{shown}T00:00±HH:MM`"
    if before:
        nxt = "the next day's start"
        if day and day < _dt.date.max:
            nxt = f"`{(day + _dt.timedelta(days=1)).isoformat()}T00:00±HH:MM`"
        return f"for a day in a zone, give a date-time: before that day, {first}; through it, {nxt}"
    if end:
        return f"for a day in a zone, give its last second as a date-time: `{shown}T23:59:59±HH:MM`"
    return f"for a day in a zone, give its start as a date-time: {first}"


def date_with_zone(text: str) -> bool:
    """Whether `text` is a date with a zone after it, which `fromisoformat` misreads."""
    return _DATE_WITH_ZONE.fullmatch(text.strip()) is not None


def local_dest_folder(roots: list[Path]) -> str:
    """The description of a `dest_folder` on this machine, naming the allowed folders."""
    return (
        f"An existing local folder: {roots_for_description(roots)}, or one below it; default the "
        "allowed folder, when there's only one."
    )
