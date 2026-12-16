"""How far a background task is, as its replies say it."""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Awaitable, Callable
from typing import Any

from mcp_synology.core.formatting import format_size

logger = logging.getLogger(__name__)


ProgressCallback = Callable[[float, float | None, str], Awaitable[None]]
# How much a progress value that wouldn't otherwise increase is raised by.
_PROGRESS_STEP = 0.001


class MonotonicProgress:
    """A progress callback whose values always increase, as MCP requires.

    One tool call has one progress token, so a multi-path call wraps its callback once
    and every path's task shares it: a heartbeat, or a count that doesn't exceed the
    last value sent (e.g. path 2 starting near 0), is raised by ``_PROGRESS_STEP`` and
    sent without a total, like a heartbeat, so a client never shows it against the
    wrong total (50.001 of 10); the message still has the real figures.
    Progress is best-effort: a failing callback is logged at DEBUG, never raised.
    """

    def __init__(self, callback: ProgressCallback) -> None:
        self._callback = callback
        self._last: float | None = None

    @classmethod
    def wrap(cls, callback: ProgressCallback | None) -> MonotonicProgress | None:
        """``callback`` as a MonotonicProgress (itself if it already is one)."""
        if callback is None or isinstance(callback, cls):
            return callback
        return cls(callback)

    async def __call__(self, value: float, total: float | None, message: str) -> None:
        if self._last is not None and value <= self._last:
            value = self._last + _PROGRESS_STEP
            total = None
        self._last = value
        try:
            await self._callback(value, total, message)
        except Exception:
            logger.debug("Progress notification failed (%r), ignoring", message, exc_info=True)


def _progress_numbers(status: dict[str, Any]) -> tuple[int, int, str] | None:
    """``(processed, total, "x of y")`` from a status, or None while DSM has no total.

    Delete counts items (``processed_num``); CopyMove counts bytes (``processed_size``;
    vdsm 7.1 and 7.2.2), so a copy of empty files never gets a total.
    """
    total = status.get("total") or 0
    if not isinstance(total, int | float) or total <= 0:
        return None
    if "processed_num" not in status and "processed_size" in status:
        size = int(status.get("processed_size") or 0)
        return size, int(total), f"{format_size(size)} of {format_size(int(total))}"
    processed = int(status.get("processed_num") or 0)
    return processed, int(total), f"{processed:,} of {int(total):,} items"


def progress_mark(status: dict[str, Any]) -> tuple[Any, ...] | None:
    """A status's raw counts (items and bytes processed), to tell whether a task moved; None
    when it has neither."""
    if "processed_num" not in status and "processed_size" not in status:
        return None
    return (status.get("processed_num"), status.get("processed_size"))


def _no_total_text(status: dict[str, Any]) -> str:
    """Progress wording while DSM reports no total (``progress: -1``)."""
    if "processed_num" not in status and "processed_size" in status:
        # CopyMove: no byte total yet, though it may already be copying (vdsm).
        return "no progress figures from DSM yet"
    return "counting items"


# A task ID begins with its start time in epoch seconds: in decimal on the real NAS
# (FileStation_1792248483...), in hex on vdsm 7.1 (FileStation_6AD3911E...).
_TASKID_EPOCH = (
    (re.compile(r"FileStation_(\d{10})"), 10),
    (re.compile(r"FileStation_([0-9A-Fa-f]{8})"), 16),
)
_MAX_TASK_AGE = 30 * 86400.0


def taskid_started(taskid: str, *, now: float | None = None) -> float | None:
    """When a task started, from the epoch seconds its ID begins with (decimal or hex).

    None for any other shape, or a time in the future or over 30 days old, so a
    decimal ID never passes as hex or the other way round. Not ``crtime``:
    ``BackgroundTask.list`` reported a 1 TB delete's ``crtime`` about 9 minutes after
    its start (real NAS, 2026-10-17).
    """
    now = time.time() if now is None else now
    for pattern, base in _TASKID_EPOCH:
        match = pattern.match(taskid)
        if match is not None:
            started = float(int(match.group(1), base))
            if now - _MAX_TASK_AGE <= started <= now + 60:
                return started
    return None


def _elapsed_text(seconds: float) -> str:
    """``under a minute``, ``14 min`` or ``2 h 5 min``."""
    minutes = round(seconds / 60)
    if minutes < 1:
        return "under a minute"
    if minutes < 90:
        return f"{minutes} min"
    return f"{minutes // 60} h {minutes % 60} min"


def progress_text(status: dict[str, Any]) -> str:
    """Human-readable progress of a task status, e.g. ``8 of 342 items, 2%``."""
    numbers = _progress_numbers(status)
    if numbers is None:
        return _no_total_text(status)
    text = numbers[2]
    progress = status.get("progress")
    if isinstance(progress, int | float) and progress >= 0:
        text += f", {round(progress * 100)}%"
    return text
