"""The one check of a paging or other ranged integer argument (`offset`, `limit`,
`history_limit`), shared by every module (#910): refused before any DSM call, every module
writing the refusal alike."""

from __future__ import annotations

from mcp_synology.core.errors import ErrorCode
from mcp_synology.core.formatting import error_response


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
            suggestion=suggestion,
        )
