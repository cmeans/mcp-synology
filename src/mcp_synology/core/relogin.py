"""Why logging in again failed, for a request ``core.deadline.during_relogin`` marks: File
Station's ``file_task`` and the Photos tools word it the same way (#847, #638)."""

from __future__ import annotations

from typing import NamedTuple

import httpx

from mcp_synology.core.errors import (
    DsmHttpError,
    DsmReplyError,
    ErrorCode,
    RequestTooLongError,
    SynologyError,
    names_its_code,
)
from mcp_synology.core.transport_errors import describe_transport_error


class ReloginFailure(NamedTuple):
    """Why logging in again failed, and what to make of it."""

    why: str
    retryable: bool
    hint: str | None  # the login error's own advice (402's privilege, 407's Auto Block)
    busy: bool  # no answer, no connection or a proxy's 5xx: DSM or the path to it is busy
    code: ErrorCode

    def advice(self) -> str:
        """The suggestion when no task handle follows it (Photos' list and clear)."""
        if self.hint:
            return self.hint
        if self.busy:
            return "Try again shortly; a busy NAS can be slow to answer."
        return "Try again once that's fixed."


def relogin_failure(exc: BaseException) -> ReloginFailure:
    """Why logging in again failed, ``exc`` being what ``CallDeadline.cut`` raised: ``it took
    over 30.5 s``, the transport error, ``HTTP 502``, ``an answer that isn't DSM's`` or ``DSM
    error 407: …``."""
    cause = exc.__cause__
    if isinstance(cause, httpx.TransportError):
        timed_out = isinstance(cause, httpx.TimeoutException)
        code = ErrorCode.TIMEOUT if timed_out else ErrorCode.UNAVAILABLE
        return ReloginFailure(describe_transport_error(cause), True, None, True, code)
    if isinstance(cause, SynologyError):
        # A proxy's error or page keeps its own advice (`mcp-synology check`, what's in front of
        # the NAS). Any other is a code from the login that isn't refused credentials (402, 407),
        # with DSM's own text for it, never a value from the request.
        busy = False
        if isinstance(cause, DsmHttpError):
            why, busy = f"HTTP {cause.status}", cause.status >= 500
        elif isinstance(cause, DsmReplyError):
            why = "an answer that isn't DSM's"
        elif isinstance(cause, RequestTooLongError):
            why = "HTTP 414"  # it has no DSM code (#852)
        else:
            why = str(cause).rstrip(".")
            if not names_its_code(cause):
                why = f"DSM error {cause.code}: {why}"
        return ReloginFailure(why, cause.retryable, cause.suggestion, busy, ErrorCode.UNAVAILABLE)
    # Cut off by the clock.
    why = str(exc).removeprefix("logging in again ").replace("took", "it took")
    return ReloginFailure(why, True, None, True, ErrorCode.TIMEOUT)
