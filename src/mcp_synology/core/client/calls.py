"""What a DSM call is and how it went: reads, calls safe to repeat, the call (and
transfer timeout) an error came from, and whether a re-login was under way (`trace_calls`)."""

from __future__ import annotations

import contextlib
from contextvars import ContextVar
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator

_DSM_CALL_ATTR = "mcp_synology_dsm_call"


# DSM reloads its nginx whenever its web configuration changes (a package starts, stops or
# updates; a setting or certificate changes): twice in the 13 s after Download Station
# starts on DSM 7.1 (#222). A reload closes idle keep-alive connections, and httpx doesn't
# retry a request sent on one ("Server disconnected without sending a response"). So reads
# keep the pooled connection and are resent once on a fresh one; anything else goes on a
# connection that's never reused. A method not recognized here counts as a write, so a
# wrong guess costs a connection, never a repeated write.
# Keep in sync with core/CLAUDE.md (DSM API client) and docs/specs/architecture.md.
_READ_PREFIXES = ("get", "list", "count")


_READ_METHODS = frozenset({"query", "status", "me", "info"})


def _is_read(method: str) -> bool:
    """True for a DSM method that only reads (safe to send again)."""
    return method in _READ_METHODS or method.startswith(_READ_PREFIXES)


# Methods that only read, for the retry flag of a call that failed (#452), by name, case
# ignored: Surveillance Station's are CamelCase (`GetInfo`, `List`), Storage's `load_info`,
# `*_get`. Wider than `_is_read`, which only decides whether a connection may be reused and
# a request resent on its own; a method missing here only loses `retryable`, never repeats
# a write.
_REPEATABLE_PREFIXES = ("get", "list", "count", "load", "is_")


_REPEATABLE_METHODS = frozenset(
    {
        "log",  # these three: SYNO.Docker's Project log, Registry search and tags
        "search",
        "tags",
        "info",
        "me",
        "query",
        "status",
        "show",
        "check",  # Package Center's, before an install
        "onetime",
        "motionenum",
        "download",
        "peek_item_count",
        "potential_spares_dump",
    }
)


# APIs none of whose methods change anything a user keeps: a login, and Search's and
# DirSize's own task (start, stop, clean), which only read the files.
_REPEATABLE_APIS = frozenset(
    {"SYNO.API.Auth", "SYNO.FileStation.Search", "SYNO.FileStation.DirSize"}
)


def may_repeat(call: str) -> bool:
    """Whether the ``API/method`` ``call`` changes nothing on the NAS, so a failed one can be
    sent again as it is (``retryable``, #452). A login or logout counts, and so does a
    Search or DirSize task's start, stop or clean: none changes the user's data. Anything
    else may have been applied before its answer failed, a write DSM did whose reply a
    proxy or the network lost: repeating it could create a second task, copy or album."""
    api, _, method = call.rpartition("/")
    if api in _REPEATABLE_APIS:
        return True
    name = method.casefold()
    return (
        name in _REPEATABLE_METHODS
        or name.startswith(_REPEATABLE_PREFIXES)
        or name.endswith("_get")
    )


def dsm_call_of(exc: BaseException) -> str | None:
    """The ``API/method`` a network error happened on, if ``DsmClient`` recorded it (#237)."""
    call = getattr(exc, _DSM_CALL_ATTR, None)
    return call if isinstance(call, str) else None


class CallTrace:
    """What ``request()`` or ``download_binary()`` was doing when its caller stopped waiting
    (``trace_calls``).

    ``relogin`` is true while a re-login after a session error is under way: the request DSM
    refused isn't sent again until it ends. A caller that cuts a request off reads it to tell a
    request that was never carried out (cut off during the re-login) from one DSM may have
    carried out (cut off after it was sent): Surveillance Station's ``download_recording``
    (spec, "Shared rules for both tools' time limits"). It stays true when the re-login is
    cut off or raises, so a caller can tell a failed login from the request's own failure;
    it's reset only once the re-login returns, before the request is sent again."""

    def __init__(self) -> None:
        self.relogin = False


_CALL_TRACE: ContextVar[CallTrace | None] = ContextVar("mcp_synology_call_trace", default=None)


@contextlib.contextmanager
def trace_calls() -> Iterator[CallTrace]:
    """Trace the requests this task makes inside the block (``CallTrace``)."""
    trace = CallTrace()
    token = _CALL_TRACE.set(trace)
    try:
        yield trace
    finally:
        _CALL_TRACE.reset(token)


_DSM_TRANSFER_ATTR = "mcp_synology_transfer"


def mark_transfer_error(exc: BaseException, call: str, timeout: float) -> None:
    """Record that a network error happened on a file transfer (an upload or a download),
    on which call, and the transfer's own timeout, which bounds each wait to send or receive in
    place of ``connection.timeout`` (#784)."""
    setattr(exc, _DSM_CALL_ATTR, call)
    setattr(exc, _DSM_TRANSFER_ATTR, float(timeout))


def is_transfer_error(exc: BaseException) -> bool:
    """Whether ``mark_transfer_error`` marked this network error (#784)."""
    return transfer_timeout_of(exc) is not None


def transfer_timeout_of(exc: BaseException) -> float | None:
    """The timeout ``mark_transfer_error`` recorded for this transfer's error, if any."""
    value = getattr(exc, _DSM_TRANSFER_ATTR, None)
    return value if isinstance(value, float) else None
