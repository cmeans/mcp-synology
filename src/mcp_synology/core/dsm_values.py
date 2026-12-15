"""DSM values, shared by every module (#910): how one is written for DSM's JSON-format APIs
(#121), and how a reply's dicts and lists are read."""

from __future__ import annotations

import json
from typing import Any


def dsm_str(value: str) -> str:
    """JSON-quote a free-text parameter value for a JSON-format DSM API.

    DSM parses these values as JSON first (#121), so an unquoted value that is
    valid JSON is read as that type: a folder named ``2024`` or ``true`` gets
    error 400, a ``list`` pattern of ``2024`` crashes the request (HTTP 502),
    and a Search/DirSize task ID like ``17918443788CE649B9`` matches no task.
    Synology's API guide quotes every such value. Paths need no quoting: they
    start with ``/`` and so are never valid JSON.
    """
    return json.dumps(value, ensure_ascii=False)


def as_dict(value: object) -> dict[str, Any]:
    """A dict DSM sent, or {} for anything else."""
    return value if isinstance(value, dict) else {}


def dicts(value: object) -> list[dict[str, Any]]:
    """The dict items of a list DSM sent (anything else, or a non-list, is skipped)."""
    return [x for x in value if isinstance(x, dict)] if isinstance(value, list) else []
