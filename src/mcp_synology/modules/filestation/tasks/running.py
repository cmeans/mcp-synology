"""The File Station tasks running for this user: found, matched to a path, and awaited."""

from __future__ import annotations

import contextvars
import itertools
import logging
import weakref
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import httpx

from mcp_synology.core.display import shown
from mcp_synology.core.errors import SynologyError
from mcp_synology.core.formatting import path_list
from mcp_synology.modules.filestation.helpers import name_key
from mcp_synology.modules.filestation.tasks.progress import progress_text
from mcp_synology.modules.filestation.tasks.records import (
    _TASKID_RE,
    Handle,
    HandleKind,
    TaskRecord,
    TaskRecords,
)
from mcp_synology.modules.filestation.tasks.replies import _describe

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from mcp_synology.core.client import DsmClient

logger = logging.getLogger(__name__)


@dataclass
class RunningTask:
    """A running Delete/CopyMove task of this user, as ``BackgroundTask.list`` shows it."""

    handle: Handle
    paths: list[str]
    params: dict[str, Any]
    task: dict[str, Any]

    @property
    def dest(self) -> str | None:
        dest = self.params.get("dest_folder_path")
        return _no_trailing_slash(dest) if isinstance(dest, str) else None

    def record(self) -> TaskRecord:
        """A task record from the task's start ``params``."""
        overwrite = self.params.get("overwrite")
        recursive = self.params.get("recursive")
        return TaskRecord(
            handle=self.handle,
            paths=list(self.paths),
            dest=self.dest,
            overwrite=overwrite if isinstance(overwrite, bool) else None,
            recursive=recursive if isinstance(recursive, bool) else None,
        )


def _no_trailing_slash(path: str) -> str:
    """A path as a task's start params may spell it, for comparing with a normalized one. A second
    guard: ``_list_running`` already strips the slash, and this server's own records are
    normalized, but a record built another way still compares right."""
    return path.rstrip("/") or "/"


def _in_recycle_bin(path: str) -> bool:
    # The one bin rule (#510): /homes/<user>/#recycle is a bin too.
    from mcp_synology.modules.filestation.paths import in_bin

    return in_bin(path)


def _task_kind(api: Any, params: dict[str, Any], paths: list[str]) -> HandleKind | None:
    """The handle kind of a listed task: from its API, ``remove_src`` and source paths."""
    if api == "SYNO.FileStation.Delete":
        return "delete"
    if api != "SYNO.FileStation.CopyMove":
        return None
    if params.get("remove_src") is not True:
        return "copy"
    return "restore" if any(_in_recycle_bin(p) for p in paths) else "move"


async def _list_running(
    client: DsmClient, *, read_timeout: float | None = None
) -> list[RunningTask]:
    """This user's running Delete/CopyMove tasks, from ``SYNO.FileStation.BackgroundTask``
    ``list`` v2, which shows each task's start ``params`` (``path`` as a list; CopyMove
    also ``dest_folder_path``, ``overwrite``, ``remove_src`` as JSON booleans; vdsm 7.1, 7.2.2,
    7.3.2 and 7.4.1). An unexpected reply shape counts as nothing running. Raises DSM and transport
    errors. ``read_timeout``: what's left of a batch call's wait (#512 PR 3).
    """
    data = await client.request(
        "SYNO.FileStation.BackgroundTask", "list", version=2, read_timeout=read_timeout
    )
    tasks = data.get("tasks") if isinstance(data, dict) else None
    if not isinstance(tasks, list):
        logger.debug("BackgroundTask list reply has no task list: %r", data)
        return []
    running: list[RunningTask] = []
    for task in tasks:
        if not isinstance(task, dict) or task.get("finished"):
            continue
        params = task.get("params")
        taskid = task.get("taskid")
        if not isinstance(params, dict) or not isinstance(taskid, str):
            continue
        paths = params.get("path")
        if isinstance(paths, str):
            paths = [paths]
        if not isinstance(paths, list) or not _TASKID_RE.match(taskid):
            continue
        # Another client may send /s/b/, which is the source this server calls /s/b.
        paths = [p.rstrip("/") or "/" for p in paths if isinstance(p, str)]
        dest = params.get("dest_folder_path")
        if isinstance(dest, str):
            # Another client may send /d/, which is the folder this server calls /d.
            params = {**params, "dest_folder_path": dest.rstrip("/") or "/"}
            task = {**task, "params": params}
        kind = _task_kind(task.get("api"), params, paths)
        if kind is None:
            continue
        running.append(RunningTask(Handle(kind, taskid), paths, params, task))
    return running


async def running_task(
    client: DsmClient,
    *,
    api: str,
    path: str,
    params: dict[str, Any] | None = None,
    read_timeout: float | None = None,
) -> dict[str, Any] | None:
    """This user's running (unfinished) task of ``api`` on ``path``, as DSM lists it.

    ``params``, if given, must match the task's start params too. None if there is
    none, or if ``list`` fails (a read past ``read_timeout`` included): the check is a guard,
    never a reason to refuse an operation.
    """
    try:
        tasks = await _list_running(client, read_timeout=read_timeout)
    except (SynologyError, httpx.TransportError) as e:
        # The duplicate-task guard (#245) is down for this call: a WARNING, as for copy's.
        # The type too: an httpx timeout's text is empty (pre-QA r4 on #687).
        logger.warning(
            "BackgroundTask list failed, skipping the running-task check: %s: %s",
            type(e).__name__,
            e,
        )
        return None
    return find_running(tasks, api=api, path=path, params=params)


def find_running(
    tasks: list[RunningTask],
    *,
    api: str,
    path: str,
    params: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """The task of ``api`` on ``path`` among ``tasks``, as ``running_task`` looks for it."""
    for task in tasks:
        if task.handle.api != api or path not in task.paths:
            continue
        if params and any(task.params.get(k) != v for k, v in params.items()):
            continue
        return task.task
    return None


_LANDINGS: weakref.WeakKeyDictionary[DsmClient, dict[str, RunningTask]] = (
    weakref.WeakKeyDictionary()
)


# The tool call this task runs in: its tracker and the taskids it started, so nested calls
# share them and its own tasks aren't a clash for its own later sources.
_TRACKING: contextvars.ContextVar[tuple[Callable[[RunningTask], None], list[str]] | None] = (
    contextvars.ContextVar("tracking", default=None)
)


@contextmanager
def tracked_landings(client: DsmClient) -> Iterator[Callable[[RunningTask], None]]:
    """Keeps the tasks one copy, move or restore call starts where a parallel call on this client
    finds them, until this call returns (#597). DSM's list can't serve for this: a small move has
    usually finished by the time a parallel call reads it (probe on vdsm, 38 of 40 parallel moves
    both ran, on all four versions), and a finished task isn't listed as running. Yields the
    function that records a task, to call with the destination's lock held."""
    outer = _TRACKING.get()
    if outer is not None:
        # Inside a call that tracks already (a restore records its landings before its batch
        # runs): its tasks stay until that call returns.
        yield outer[0]
        return
    landings = _LANDINGS.setdefault(client, {})
    mine: list[str] = []

    def track(task: RunningTask) -> None:
        landings[task.handle.taskid] = task
        mine.append(task.handle.taskid)

    token = _TRACKING.set((track, mine))
    try:
        yield track
    finally:
        _TRACKING.reset(token)
        records = [landings.pop(taskid, None) for taskid in mine]
        # A source this call never started won't land: a parallel call that read the record
        # mid-list mustn't be refused for it (QA round 3 on #597). A started one keeps its
        # record in that snapshot, as its task may have finished just now.
        started = {
            path
            for task in records
            if task is not None and not task.task.get("pending")
            for path in task.paths
        }
        for task in records:
            if task is not None and task.task.get("pending") and not set(task.paths) & started:
                task.task["withdrawn"] = True


_PENDING_IDS = itertools.count(1)


def pending_landing(
    kind: HandleKind, path: str, dest: str, *, overwrite: bool, remove_src: bool
) -> RunningTask:
    """What a call is about to land, recorded before it starts any task (QA round 2 on #597):
    a parallel call that starts first must not land the same name where this one will. Its
    handle names no DSM task."""
    return RunningTask(
        Handle(kind, f"pending-{next(_PENDING_IDS)}"),
        [path],
        {"dest_folder_path": dest, "overwrite": overwrite, "remove_src": remove_src},
        {"local": True, "pending": True},
    )


async def tasks_for_landing_check(
    client: DsmClient, *, read_timeout: float | None = None
) -> tuple[list[RunningTask], list[RunningTask]]:
    """This user's running tasks as DSM lists them, and every task the check should look at: those
    plus the ones parallel calls on this client have started. If ``list`` fails DSM's part is
    empty: a guard never refuses the call (#587), but it did not run on them, so this logs a
    WARNING, and the tool descriptions say it can happen. The parallel calls' tasks are
    read first: one can finish while ``list`` is answered."""
    # This call's own tasks aren't a clash for its own sources: those are refuse_same_names'.
    current = _TRACKING.get()
    own = set(current[1]) if current is not None else set()
    local = [t for t in _LANDINGS.get(client, {}).values() if t.handle.taskid not in own]
    try:
        listed = await _list_running(client, read_timeout=read_timeout)
    except (SynologyError, httpx.TransportError) as e:
        logger.warning(
            "BackgroundTask list failed, leaving DSM's tasks out of the running-task checks "
            "(this server's own calls are still checked): %s: %s",
            type(e).__name__,
            e,
        )
        listed = []
    known = {task.handle.taskid for task in listed}
    local = [task for task in local if not task.task.get("withdrawn")]
    return listed, listed + [task for task in local if task.handle.taskid not in known]


def landings_now(client: DsmClient) -> list[RunningTask]:
    """The landings parallel calls on this client hold right now (not this call's own, nor a
    withdrawn one). #861's check adds them to ``tasks_for_landing_check``'s after DSM's list
    returns: its callers hold no destination lock, so a parallel call can record its landing and
    start while that list is answered, which DSM's answer may predate (pre-QA r1 on #861).
    #587's check doesn't: under the lock, the first of two calls to record would then be refused
    too, by the second's record, and neither would land."""
    current = _TRACKING.get()
    own = set(current[1]) if current is not None else set()
    # A withdrawn record has already left _LANDINGS (tracked_landings pops before it marks):
    # the filter is the same rule as tasks_for_landing_check's, kept should that order change.
    return [
        t
        for t in _LANDINGS.get(client, {}).values()
        if t.handle.taskid not in own and not t.task.get("withdrawn")
    ]


def running_landing(
    tasks: list[RunningTask], *, sources: list[str], dest: str, overwrite: bool, remove_src: bool
) -> tuple[str, str, RunningTask] | None:
    """A source of this call, the path it clashes with and this user's running copy, move or
    restore that would land both in ``dest`` under one name, where either one replaces (#587): the
    later task would replace what the earlier landed, and for a move the original is already gone.
    Names compare as ``refuse_same_names`` does. The same source under the same operation is left
    out: that's a second run of it, which ``find_running`` hands back. A delete has no ``dest``, so
    it never matches. What a finished call put there can't be known here."""
    for task in tasks:
        if task.dest != dest:
            continue
        if not overwrite and task.params.get("overwrite") is not True:
            continue
        same_operation = task.params.get("remove_src") is remove_src
        for source in sources:
            key = name_key(source)
            for path in task.paths:
                if name_key(path) == key and (path != source or not same_operation):
                    return source, path, task
    return None


def _parts(path: str) -> list[str]:
    """A path's parts as ``busy_path`` compares them: case ignored, as ``name_key`` does."""
    return [part.casefold() for part in path.split("/") if part]


def _relation(mine: list[str], theirs: list[str]) -> str | None:
    """How a path (``mine``) relates to a task's path (``theirs``): ``is``, ``holds`` or ``is
    inside``; None when neither holds the other."""
    if theirs == mine:
        return "is"
    if theirs[: len(mine)] == mine:
        return "holds"
    if mine[: len(theirs)] == theirs:
        return "is inside"
    return None


def busy_path(
    tasks: list[RunningTask], path: str, *, moving: bool = False
) -> tuple[str, RunningTask, str, str] | None:
    """What of this user's running copy, move or restore ``path`` is, holds or is inside: where
    the task is landing (#861), or a running move's or restore's source, which it's still taking
    away (#658, maintainer decision 2026-12-10, option A). A delete, a move or a rename of it
    would act on what the task is still writing or moving. Gives that path (the landing, which is
    the destination and the source's name, or the source), the task, how ``path`` relates to it
    (``is``, ``holds`` or ``is inside``), and its role, ``landing`` or ``source``. Landings are
    checked first. A delete task lands nowhere; what lands beside ``path`` in the same folder isn't
    a clash; a copy only reads its sources. ``moving``: the caller is a move or a restore, and a
    source DSM lists as already moving under exactly its own spelling is a second run of it, which
    ``find_running`` hands back (#245), not a clash, and so is a parallel call's own record of
    it. One only a parallel call through this server holds, DSM not listing it yet, isn't handed
    back (``find_running`` reads DSM's list alone), so it's refused (pre-QA r1 on #658: it started
    a second move). Parts compare ignoring case, as ``running_landing``'s
    names do: a refusal costs less than a lost file."""
    mine = _parts(path)
    for task in tasks:
        dest = task.dest
        if task.handle.kind == "delete" or dest is None:
            continue
        for source in task.paths:
            landing = f"{dest.rstrip('/')}/{source.rsplit('/', 1)[-1]}"
            relation = _relation(mine, _parts(landing))
            if relation is not None:
                return landing, task, relation, "landing"
    # What DSM lists as moving: a parallel call's own record of the same source (kept until that
    # call returns) is then that task too, handed back with it (pre-QA r2 on #658).
    listed = {
        source
        for task in tasks
        if task.handle.kind in ("move", "restore") and not task.task.get("local")
        for source in task.paths
    }
    for task in tasks:
        if task.handle.kind not in ("move", "restore"):
            continue
        for source in task.paths:
            relation = _relation(mine, _parts(source))
            if relation is None:
                continue
            if moving and source == path and path in listed:
                continue
            return source, task, relation, "source"
    return None


async def running_task_for(client: DsmClient, *, api: str, path: str) -> str | None:
    """The taskid of this user's running task of ``api`` on ``path``, or None."""
    task = await running_task(client, api=api, path=path)
    return str(task["taskid"]) if task else None


@dataclass
class DiscoveryNote:
    """The one-time note about tasks found running at a process's first connection."""

    lines: dict[str, str]  # handle -> "  deleting /s/a (8 of 342 items, 2%), handle `...`"

    def text(self, *, skip: str | None = None) -> str | None:
        """The note, leaving out ``skip`` (the handle a file_task reply is about); None
        when nothing is left."""
        rest = [line for handle, line in self.lines.items() if handle != skip]
        if not rest:
            return None
        return "\n".join(
            [
                f"Note: {len(rest)} operation(s) still running on the NAS:",
                *rest,
                "Use file_task to check on them or stop them.",
            ]
        )


async def discover_running_tasks(client: DsmClient, records: TaskRecords) -> DiscoveryNote | None:
    """Seed ``records`` from this user's running tasks; the one-time note, or None.

    Run once at the first connection of a server process, so a later file_task status
    after a restart gives the full result. Any failure is logged at DEBUG and ignored.
    """
    try:
        tasks = await _list_running(client)
        if not tasks:
            return None
        lines: dict[str, str] = {}
        for task in tasks:
            records.add(task.record())
            line = (
                f"  {_describe(task.handle.kind, task.paths, task.dest)} "
                f"({progress_text(task.task)}), handle `{task.handle}`"
            )
            if len(task.paths) > 1:
                # Its paths one a line under it (#693).
                line = path_list(f"{line}, its items", [shown(p) for p in task.paths], "    ")
            lines[str(task.handle)] = line
    except Exception as e:
        # Malformed task data included: discovery must never fail a tool call.
        logger.debug("Running-task discovery failed, ignoring: %s", e)
        return None
    return DiscoveryNote(lines)
