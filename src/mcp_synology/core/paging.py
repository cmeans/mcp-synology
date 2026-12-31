"""The one check of `offset`, `limit` and `history_limit` (#910), for every module that refuses
a value out of range: Photos, Download Station, Storage, Surveillance Station and Package Center,
each before the tool sends a request of its own. File Station refuses none: it reads a negative
offset as 0 (#389) and ``limit=0`` as all."""

from __future__ import annotations

from mcp_synology.core.errors import ErrorCode
from mcp_synology.core.formatting import NoSuggestion, error_response


def check_range(
    operation: str,
    param: str,
    value: int,
    low: int,
    high: int | None,
    *,
    suggestion: str | None = None,
) -> None:
    """Refuse ``value`` outside ``low``–``high`` (no upper bound when ``high`` is None) as
    ``invalid_parameter``: "<operation> failed: limit must be 1–500." A boolean is refused
    too, for a direct call: through the server the SDK has already made it 0 or 1."""
    if isinstance(value, bool) or value < low or (high is not None and value > high):
        accepted = f"{low}–{high:,}" if high is not None else f"{low} or more"
        error_response(
            ErrorCode.INVALID_PARAMETER,
            f"{operation} failed: {param} must be {accepted}.",
            retryable=False,
            param=param,
            value=value,
            suggestion=suggestion or NoSuggestion("the message gives the accepted range"),
        )
