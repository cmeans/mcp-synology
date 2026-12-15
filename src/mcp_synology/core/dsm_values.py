"""How a value is written for DSM's JSON-format APIs (#121), shared by every module (#910)."""

from __future__ import annotations

import json


def dsm_str(value: str) -> str:
    """JSON-quote a free-text parameter value for a JSON-format File Station API.

    DSM parses these values as JSON first (#121), so an unquoted value that is
    valid JSON is read as that type: a folder named ``2024`` or ``true`` gets
    error 400, a ``list`` pattern of ``2024`` crashes the request (HTTP 502),
    and a Search/DirSize task ID like ``17918443788CE649B9`` matches no task.
    Synology's API guide quotes every such value. Paths need no quoting: they
    start with ``/`` and so are never valid JSON.
    """
    return json.dumps(value, ensure_ascii=False)
