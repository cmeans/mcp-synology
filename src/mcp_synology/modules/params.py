"""Tool parameter types and texts that more than one tool module uses, or used to copy (#910)."""

# No `from __future__ import annotations`: pydantic reads these types at run time.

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
# without their offset, or with UTC's, is hours off. Every time parameter's description says so,
# through these, so the wording can't drift between tools.
USER_TIME = (
    "A user's time is in their own zone, not UTC: add their offset (`-06:00`), or ask them for it."
)
# For a parameter that reads a time with no zone as UTC.
NO_ZONE_MEANS_UTC = f"No zone means UTC. {USER_TIME}"
# For a parameter that refuses a time with no zone.
ZONE_REQUIRED = f"A date-time needs a zone. {USER_TIME}"


def local_dest_folder(roots: list[Path]) -> str:
    """The description of a `dest_folder` on this machine, naming the allowed folders."""
    return (
        f"An existing local folder: {roots_for_description(roots)}, or one below it; default the "
        "allowed folder, when there's only one."
    )
