"""Task handles, and the in-memory records behind them."""

from __future__ import annotations

import logging
import re
import time
from collections import OrderedDict
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Literal, get_args

from mcp_synology.core.errors import ErrorCode
from mcp_synology.core.formatting import error_response
from mcp_synology.modules.filestation.tasks.progress import progress_mark, progress_text

if TYPE_CHECKING:
    from collections.abc import Callable

logger = logging.getLogger(__name__)

HandleKind = Literal["delete", "copy", "move", "restore"]

_KINDS: tuple[str, ...] = get_args(HandleKind)
_TASKID_RE = re.compile(r"^[A-Za-z0-9_]{1,80}$")
_DECORATION = " \t\r\n`'\"*.,;:()[]<>"


@dataclass(frozen=True)
class Handle:
    """A follow-up handle for a File Station background task: ``kind:taskid``."""

    kind: HandleKind
    taskid: str

    def __str__(self) -> str:
        return f"{self.kind}:{self.taskid}"

    @property
    def api(self) -> str:
        """The DSM API that owns this task."""
        return "SYNO.FileStation.Delete" if self.kind == "delete" else "SYNO.FileStation.CopyMove"


def parse_handle(text: str) -> Handle:
    """Parse a handle string, tolerating quoting or trailing punctuation around it."""
    cleaned = text.strip(_DECORATION)
    kind, sep, taskid = cleaned.partition(":")
    if not sep or kind not in _KINDS or not _TASKID_RE.match(taskid):
        error_response(
            ErrorCode.INVALID_PARAMETER,
            f"{text!r} isn't a task handle.",
            retryable=False,
            param="handle",
            value=text,
            suggestion="Pass the handle exactly as returned, e.g. delete:FileStation_1234.",
        )
    return Handle(kind=kind, taskid=taskid)  # type: ignore[arg-type]


@dataclass(frozen=True)
class StopNote:
    """A stop sent for a task that DSM hasn't confirmed (#657)."""

    # When it was sent: Unix time, as shown, and the record store's monotonic clock, which
    # times STOP_CONFIRM_LIMIT whatever the wall clock does meanwhile (an NTP step, a resume).
    sent: float
    sent_clock: float
    # The task's progress then, as shown, when a status read gave it.
    progress: str | None = None
    # The raw counts behind it (``processed_num``, ``processed_size``), compared to tell whether
    # the task moved: the shown text rounds (a 4 TiB copy reads the same 10 GiB later).
    mark: tuple[Any, ...] | None = None
    # Whether ``mark`` comes from a read after the stop went. A note taken from the read before
    # it (a stop whose answer was lost) isn't a baseline: the task moves until DSM acts on the
    # stop, so the first read after the note becomes the baseline instead (QA round 1 on #660).
    settled: bool = True
    # A note that settled later: the shown progress of the read that became its baseline. The
    # reply names it as what the counts were compared with, since ``progress`` is the stop's
    # (QA round 2 on #660).
    baseline: str | None = None


@dataclass
class TaskRecord:
    """What the server remembers about a task it started."""

    handle: Handle
    paths: list[str]
    dest: str | None = None
    overwrite: bool | None = None
    recursive: bool | None = None
    recycle: dict[str, bool] = field(default_factory=dict)
    final_status: dict[str, Any] | None = None
    # The sources that landed whole before this one in its call, at the same destination (#580).
    earlier: list[str] = field(default_factory=list)
    # The sources DSM skipped before this one in its call, so the final text can say so (#585).
    skipped_earlier: list[str] = field(default_factory=list)
    # What's reported as already done before this task.
    done_earlier: list[str] = field(default_factory=list)
    # What landed, or is landing, at the call's destination; ``earlier`` isn't that when the task
    # goes elsewhere. A skipped source named like one of these isn't offered overwrite=true.
    landed_earlier: list[str] = field(default_factory=list)
    # Where each of those sources went, when a call has several destinations or a later call met
    # this task: a name only clashes at one destination, and a reply says which it means. One per
    # source: a source skipped at two destinations by two calls keeps the later one.
    dest_of: dict[str, str] = field(default_factory=dict)
    # A stop sent that DSM hasn't confirmed (#657): a status reply then says so instead of
    # offering another stop.
    stop: StopNote | None = None
    # When DSM last confirmed or refused a stop (the store's clock). A note of a stop sent before
    # that is out of date: two stops at once can end in either order (#950).
    stop_answered: float | None = None

    def take_stop(self, note: StopNote | None) -> bool:
        """Keep ``note``, unless DSM has confirmed or refused a stop since it was sent."""
        if note is None or (
            self.stop_answered is not None and note.sent_clock < self.stop_answered
        ):
            return False
        self.stop = note
        return True


class TaskRecords:
    """Bounded, expiring in-memory store of task records."""

    def __init__(
        self,
        *,
        max_entries: int = 50,
        ttl: float = 86400.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._max = max_entries
        self._ttl = ttl
        self._clock = clock
        self._items: OrderedDict[str, tuple[float, TaskRecord]] = OrderedDict()

    def _purge(self) -> None:
        now = self._clock()
        for key in [k for k, (created, _) in self._items.items() if now - created > self._ttl]:
            del self._items[key]

    def add(self, record: TaskRecord) -> None:
        self._purge()
        key = str(record.handle)
        known = self._items.pop(key, None)
        if known is not None:
            # A later call that meets the same running task knows less about the first's sources.
            old = known[1]
            record.earlier = list(dict.fromkeys([*old.earlier, *record.earlier]))
            # The later call knows better: a source skipped then may be done now, and the reverse.
            new_skipped, new_done = record.skipped_earlier, record.done_earlier
            record.skipped_earlier = [
                p for p in dict.fromkeys([*old.skipped_earlier, *new_skipped]) if p not in new_done
            ]
            record.done_earlier = [
                p for p in dict.fromkeys([*old.done_earlier, *new_done]) if p not in new_skipped
            ]
            record.landed_earlier = list(
                dict.fromkeys([*old.landed_earlier, *record.landed_earlier])
            )
            record.dest_of = {**old.dest_of, **record.dest_of}
            record.stop_answered = old.stop_answered
            note, record.stop = record.stop or old.stop, None
            record.take_stop(note)
        self._items[key] = (self._clock(), record)
        while len(self._items) > self._max:
            self._items.popitem(last=False)

    def get(self, handle: Handle) -> TaskRecord | None:
        self._purge()
        entry = self._items.get(str(handle))
        return entry[1] if entry else None

    def now(self) -> float:
        """The store's own clock (monotonic), for a ``StopNote.sent_clock``."""
        return self._clock()

    def note_stop(self, handle: Handle, note: StopNote) -> bool:
        """A stop was sent for this task and DSM hasn't confirmed it (#657). False when DSM has
        answered another stop since (#950)."""
        record = self.get(handle)
        if record is None:
            record = TaskRecord(handle=handle, paths=[])
            self.add(record)
        if not record.take_stop(note):
            logger.debug("DSM answered a later stop of %s, so an earlier one isn't noted", handle)
            return False
        logger.debug("Noted an unconfirmed stop of %s (progress then: %s)", handle, note.progress)
        return True

    def clear_stop(self, handle: Handle, reason: str) -> None:
        """DSM confirmed a stop, or refused one: an earlier unconfirmed note no longer holds."""
        record = self.get(handle)
        if record is None:
            return
        record.stop_answered = self._clock()
        if record.stop is not None:
            logger.debug("Cleared the stop note of %s: %s", handle, reason)
            record.stop = None

    def stop_age(self, record: TaskRecord) -> float:
        """Seconds since the record's unconfirmed stop was sent (0 if none)."""
        return 0.0 if record.stop is None else self._clock() - record.stop.sent_clock

    def stop_lapsed(self, record: TaskRecord) -> bool:
        """The noted stop is past ``STOP_CONFIRM_LIMIT``: it doesn't look like it took effect."""
        return record.stop is not None and self.stop_age(record) > STOP_CONFIRM_LIMIT

    def stop_verdict(self, record: TaskRecord, status: dict[str, Any] | None) -> str:
        """For a running task with a noted stop: ``moved`` (its counts changed since),
        ``lapsed`` (past ``STOP_CONFIRM_LIMIT``) or ``pending``. The list and the status reply
        both ask this, so they agree.

        An unsettled note (counts from before the stop) takes this read's counts as its
        baseline and isn't compared yet: movement before DSM acted on the stop isn't a sign
        it failed."""
        now = progress_mark(status) if status is not None else None
        if record.stop is not None and not record.stop.settled:
            if now is not None:
                record.stop = replace(
                    record.stop, mark=now, settled=True, baseline=progress_text(status or {})
                )
                logger.debug("Stop note of %s: baseline counts %s", record.handle, now)
            return "lapsed" if self.stop_lapsed(record) else "pending"
        then = record.stop.mark if record.stop is not None else None
        if then is not None and now is not None and now != then:
            return "moved"
        return "lapsed" if self.stop_lapsed(record) else "pending"

    def compared(self, record: TaskRecord, status: dict[str, Any] | None) -> bool:
        """Whether ``stop_verdict`` will compare this status's counts with a baseline: call it
        first, since the verdict can make an unsettled note's baseline of this read."""
        return (
            record.stop is not None
            and record.stop.settled
            and record.stop.mark is not None
            and status is not None
            and progress_mark(status) is not None
        )

    def set_final(self, handle: Handle, status: dict[str, Any]) -> None:
        record = self.get(handle)
        if record is None:
            record = TaskRecord(handle=handle, paths=[])
            self.add(record)
        record.final_status = status


# A task still running this long (seconds) after a stop DSM hasn't confirmed: the stop doesn't
# look like it took effect, so a status reply offers it again (#657). DSM 7.1 has taken about a
# minute to answer a stop that took effect at once (#630).
STOP_CONFIRM_LIMIT = 300.0
