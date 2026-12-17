"""What the multi-path operations' replies and errors share."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, NoReturn

import httpx

from mcp_synology.core.display import shown, shown_beside
from mcp_synology.core.errors import FILESTATION_ERROR_CODES, ErrorCode
from mcp_synology.core.formatting import error_response, path_list, then
from mcp_synology.core.transport_errors import describe_transport_error
from mcp_synology.modules.filestation.tasks.replies import skipped_line, where_it_went

if TYPE_CHECKING:
    from collections.abc import Sequence

    from mcp_synology.modules.filestation.batch import ItemOutcome
    from mcp_synology.modules.filestation.tasks.records import HandleKind


def _not_sent_error(operation: str, outcome: ItemOutcome) -> NoReturn:
    """The cause for a batch item whose start never reached DSM (#665): its connection couldn't
    be opened, and writes never reuse one (#222), so nothing of it started. Worded as
    file_task's reads and Photos' tasks say it (#660). Retryable by its own flag;
    `failure_error` clears that once an earlier item was done."""
    e = outcome.error
    assert isinstance(e, httpx.TransportError)
    p = outcome.item.source
    error_response(
        ErrorCode.TIMEOUT if isinstance(e, httpx.TimeoutException) else ErrorCode.UNAVAILABLE,
        f"{operation} failed: DSM couldn't be reached for {shown_beside(p, ' (')} "
        f"({describe_transport_error(e)}); it wasn't started.",
        retryable=True,
        param="paths",
        value=p,
        suggestion="Check that the NAS is reachable, then try again.",
    )


_PAST_TENSE = {"Copy": "copied", "Move": "moved", "Restore": "restored", "Delete": "deleted"}
_PRESENT = {"Copy": "Copying", "Move": "Moving", "Restore": "Restoring", "Delete": "Deleting"}
_KIND: dict[str, HandleKind] = {
    "Copy": "copy",
    "Move": "move",
    "Restore": "restore",
    "Delete": "delete",
}


def _already_running(operation: str, path: str, dest: str | None = None) -> str:
    """Lead line when a path already had a running task, so none was started (#245).

    ``dest`` names the running task's destination when it isn't the one asked for.
    """
    to = f" (to {shown(dest)}/)" if dest else ""
    return (
        f"A {operation.lower()} of {shown_beside(path, ' (')}{to} was already running on the NAS, "
        "so no second "
        "one was started."
    )


def _already_done(
    operation: str,
    done: list[str] | None,
    skipped: list[str] | None = None,
    *,
    dest_of: dict[str, str] | None = None,
    dest: str | None = None,
    failing: str | None = None,
    landed: list[str] | None = None,
) -> str:
    """Name the items a multi-path operation finished before a later one failed, and the ones DSM
    skipped, which aren't done: a move's is still at its source (#585). One that went elsewhere
    than ``dest`` says so (``dest_of``). ``failing``: the source that failed, part of which may
    have landed. ``landed``: what else landed, for a task whose record knows more."""

    def named(path: str) -> str:
        return where_it_went(path, dest_of, dest)

    text = ""
    if done:
        past = _PAST_TENSE.get(operation, "processed")
        # One a line when there are two or more (#693).
        text = path_list(f"Already {past} before this failure", [named(p) for p in done])
    if skipped:
        # A skip's advice warns here too: retrying one named like what landed replaces it (#580).
        ran = [*(done or []), *(landed or []), *([failing] if failing else [])]
        text = then(
            text, skipped_line(operation != "Copy", skipped, ran, dest_of=dest_of, dest=dest)
        )
    return text


def _upper_first(text: str) -> str:
    """``text`` with its first character upper-cased and the rest as written."""
    return text[:1].upper() + text[1:]


def _code_text(code: object) -> str:
    """``DSM error 415: Disk quota exceeded``, or just the code when it isn't known.

    Takes whatever a status holds: a code that isn't a number is shown as it is.
    """
    try:
        known = FILESTATION_ERROR_CODES.get(int(code))  # type: ignore[call-overload]
    except (TypeError, ValueError, OverflowError):  # None, "x", inf
        known = None
    return f"DSM error {code}: {known[0]}" if known else f"DSM error {code}"


def _partial_note(
    status: dict[str, Any],
    failed: Sequence[tuple[str, object]],
    operation: str,
    source: str | None,
    dest: str | None,
) -> str:
    """Say where a copy, move or restore that failed part-way may have left part of it.

    DSM doesn't report how much it wrote before failing: a copy stopped by a quota left
    18 GiB at the destination while its status said `processed_size: 0` (seska, DSM 7.1.1).
    Left out only when the source itself was gone (408 on that path), since nothing can
    have been written then; any other failure, a 408 deeper in a folder included, may
    follow partial writes.
    """
    dest = status.get("dest_folder_path") or dest
    if not dest or (source and all(c == 408 and p == source for p, c in failed)):
        return ""
    past = _PAST_TENSE.get(operation, "processed")
    gone = (
        ", and some of the source items may already be gone"
        if operation in ("Move", "Restore")
        else ""
    )
    return (
        f"Part of it may already be in {shown_beside(str(dest), ': ')}{gone}: DSM doesn't say how "
        "much was "
        f"{past} before it stopped, so check there before trying again."
    )
