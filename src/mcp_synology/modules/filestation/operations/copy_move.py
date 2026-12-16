"""``copy_files`` and ``move_files``, and the adapter they share with a restore."""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any, NoReturn

import httpx
from mcp.server.mcpserver.exceptions import ToolError

from mcp_synology.core.display import escaped_repr, shown, shown_beside
from mcp_synology.core.errors import ErrorCode, SynologyError
from mcp_synology.core.formatting import (
    error_response,
    format_status,
    path_list,
    synology_error_response,
    then,
)
from mcp_synology.core.nas_paths import normalize_path
from mcp_synology.core.transport_errors import describe_transport_error
from mcp_synology.modules.filestation.batch import (
    BatchOutcome,
    Budget,
    Item,
    ItemOutcome,
    batch_reply,
    bounded_summary,
    run_batch,
)
from mcp_synology.modules.filestation.helpers import name_key, paths_isdir
from mcp_synology.modules.filestation.operations.copy_move_results import (
    _copy_move_result,
    _copy_move_summary,
    _replaced,
    _with_replaced_note,
)
from mcp_synology.modules.filestation.operations.refusals import (
    _collapse_overlaps,
    _refuse_busy_path,
    _refuse_landing_on_a_running_task,
    _refuse_missing_destination,
    _refuse_missing_sources,
    _refuse_no_paths,
)
from mcp_synology.modules.filestation.operations.wording import (
    _KIND,
    _PAST_TENSE,
    _PRESENT,
    _already_done,
    _already_running,
    _not_sent_error,
    _upper_first,
)
from mcp_synology.modules.filestation.paths import Plan, ResolvedPath, plan_landings
from mcp_synology.modules.filestation.tasks.records import Handle, HandleKind, TaskRecords
from mcp_synology.modules.filestation.tasks.replies import handoff_reply
from mcp_synology.modules.filestation.tasks.running import (
    RunningTask,
    find_running,
    pending_landing,
    tasks_for_landing_check,
    tracked_landings,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Iterator, Sequence
    from contextlib import AbstractAsyncContextManager

    from mcp_synology.core.client import DsmClient
    from mcp_synology.modules.filestation.tasks.progress import ProgressCallback


async def copy_files(
    client: DsmClient,
    *,
    paths: list[ResolvedPath],
    dest_folder: ResolvedPath,
    overwrite: bool = False,
    timeout: float = 120.0,
    records: TaskRecords | None = None,
    on_progress: ProgressCallback | None = None,
    paths_arg: Sequence[str] | None = None,
) -> str:
    """Copy files or folders to a destination. ``paths_arg``: the caller's own text for
    ``paths``, which the landing checks' refusals quote (#684)."""
    text, _ = await _copy_move(
        client,
        tool="copy_files",
        given=paths_arg if paths_arg is not None else paths,
        paths=paths,
        dest_folder=dest_folder,
        overwrite=overwrite,
        remove_src=False,
        operation="Copy",
        timeout=timeout,
        records=records,
        on_progress=on_progress,
    )
    return text


async def move_files(
    client: DsmClient,
    *,
    paths: list[ResolvedPath],
    dest_folder: ResolvedPath,
    overwrite: bool = False,
    timeout: float = 120.0,
    records: TaskRecords | None = None,
    on_progress: ProgressCallback | None = None,
    paths_arg: Sequence[str] | None = None,
) -> str:
    """Move files or folders to a new location (a share root, a whole bin or a user's home
    folder is refused by `resolve_paths`, #479, #510). ``paths_arg``: as `copy_files`'."""
    text, _ = await _copy_move(
        client,
        tool="move_files",
        given=paths_arg if paths_arg is not None else paths,
        paths=paths,
        dest_folder=dest_folder,
        overwrite=overwrite,
        remove_src=True,
        operation="Move",
        timeout=timeout,
        records=records,
        on_progress=on_progress,
    )
    return text


async def _copy_move(
    client: DsmClient,
    *,
    paths: Sequence[str],
    dest_folder: str,
    overwrite: bool,
    remove_src: bool,
    operation: str,
    timeout: float = 120.0,
    check_sources: bool = True,
    records: TaskRecords | None = None,
    on_progress: ProgressCallback | None = None,
    fresh: Sequence[str] = (),
    share_name: str = "",
    plan: Plan | None = None,
    tool: str = "",
    given: Sequence[str] = (),
) -> tuple[str, bool]:
    """Shared implementation for copy and move operations, and a restore to one place.

    Closes #84 (the `move_files` half — `copy_files` and the multi-path
    `restore_from_recycle_bin` flow share this code path). DSM 7.x's
    `SYNO.FileStation.CopyMove start` does not honor the documented
    comma-joined multi-path format on v2 — a request with
    `path=/a,/b` is treated as a single literal path and silently no-ops
    while the task reports success. Same root-cause family as #68
    (delete + getinfo); fix matches that pattern: one DSM CopyMove task
    per input path, run by `batch.run_batch` (#512).

    Returns ``(text, handed_off)``. When a path's task outlives ``timeout`` it is
    handed off (#245): the text is the handoff reply, and the remaining paths are listed as not
    started. ``fresh``: folders this call re-created, so nothing in them was already there.
    ``plan``: a restore's, which checked every item's landing already; or, with none, this
    checks them before any DSM request, as ``tool`` with the caller's own text ``given`` (which a
    refusal quotes): one or the other, never both (#684).
    """
    _refuse_no_paths(operation, paths)
    dest = normalize_path(dest_folder)
    sources = [normalize_path(p) for p in paths]
    if plan is None:
        assert tool and given, "_copy_move: a plan, or the tool and the caller's text"
        plan = plan_landings(tool, given, sources, [dest] * len(sources), overwrite=overwrite)
    else:
        assert not tool and not given, "_copy_move: a plan, or the tool and its text, not both"
    normalized = _collapse_overlaps(sources, drop_nested=remove_src)
    items = [Item(p, dest) for p in normalized]
    adapter = CopyMoveAdapter(
        client,
        items,
        operation=operation,
        overwrite=overwrite,
        remove_src=remove_src,
        check_sources=check_sources,
        paths_arg=paths,
        fresh=fresh,
        share_name=share_name,
    )
    outcome = await run_batch(
        client,
        adapter,
        plan,
        items,
        budget=Budget(timeout),
        records=records,
        on_progress=on_progress,
    )
    return await batch_reply(adapter, outcome), outcome.last is not None


class CopyMoveAdapter:
    """`run_batch`'s adapter for copy, move and restore (#512): one per call.

    A restore to several places (``multi``) has one group per item, each checked and summarized
    as its own call was before the runner: the destination check, the overwrite lookups, the
    summary. What the call did so far (``done``, ``skipped``, ``went``, ``seen``) spans groups.
    """

    api = "SYNO.FileStation.CopyMove"

    def __init__(
        self,
        client: DsmClient,
        items: Sequence[Item],
        *,
        operation: str,
        overwrite: bool,
        remove_src: bool,
        check_sources: bool,
        paths_arg: Sequence[str],
        fresh: Sequence[str] = (),
        multi: bool = False,
        share_name: str = "",
    ) -> None:
        self.client = client
        self.items = list(items)
        self.operation = operation
        self.kind: HandleKind = _KIND[operation]
        self.overwrite = overwrite
        self.remove_src = remove_src
        self.check_sources = check_sources
        self.paths_arg = paths_arg
        self.fresh = fresh
        self.multi = multi
        self.share_name = share_name
        self._version = 2
        self._track: Callable[[RunningTask], None] | None = None
        # The call's state, across groups.
        self.done: list[str] = []
        self.skipped: list[str] = []
        self.went: dict[str, str] = {}
        # What each source's name met at the destination (#620), kept across a restore's groups
        # so a later failure names what earlier ones replaced.
        self.seen: dict[str, str] = {}
        self.texts: list[str] = []
        # The current group's.
        self.group: list[str] = []
        self.dest = ""
        self.total = 0
        self.skipped_paths: list[str] = []
        self.landed_here: list[str] = []
        self.replaced: dict[str, str] = {}

    @property
    def version(self) -> int:
        return self._version

    @contextmanager
    def batch_scope(self) -> Iterator[None]:
        # One record of what this call lands and starts, until it returns (#597); inside a
        # restore's own, that one.
        with tracked_landings(self.client) as track:
            self._track = track
            yield

    def track(self, task: RunningTask) -> None:
        assert self._track is not None
        self._track(task)

    async def begin_group(self, items: Sequence[Item]) -> None:
        client, operation = self.client, self.operation
        normalized = [x.source for x in items]
        dest = items[0].dest
        assert dest is not None
        # A restore's later destination goes on after a failed check, so finished items
        # aren't lost (#588).
        anything_done = self.multi and bool(self.done or self.skipped)
        self.group, self.dest = normalized, dest
        self.total, self.skipped_paths, self.landed_here, self.replaced = 0, [], [], {}

        # Pin to version 2 — v3 uses JSON request format with different
        # parameter encoding that our path-as-form-param shape doesn't support.
        self._version = client.apis.negotiate_version("SYNO.FileStation.CopyMove", max_version=2)

        # With overwrite, which sources' names are already at the destination, so the reply can
        # say what was replaced or merged into (#620, 0.11.0rc3 live test: an overwrite read like
        # a plain copy). It runs alongside the source and destination checks, never after them:
        # run after, it delayed this call's landing records and let a parallel call start a task
        # this one replaced (#597; pre-QA on #623). Not a target that is the source itself, nor
        # one in or at a folder this call re-created (`fresh`), nor one an earlier item of the
        # call landed: those weren't there before. A lookup that fails is listed as unchecked.
        def made_here(path: str) -> bool:
            """``path`` is, or is inside, a folder this call made (``fresh`` lists the parents it
            made too, and only those: QA round 1 on #623)."""
            return any(f == path or path.startswith(f + "/") for f in self.fresh)

        targets: dict[str, str] = {}
        if self.overwrite:
            targets = {
                q: t
                for q in normalized
                if (t := f"{dest}/{q.rsplit('/', 1)[-1]}") != q and not made_here(t)
            }
        # One request per target, started before the checks below and awaited after this call's
        # landing records and before its first start, so the records aren't delayed (#597;
        # pre-QA on #623 measured a parallel call slipping in when they were) and the lookups
        # can't see this call's own landing. At most 4 at once: an overwrite of hundreds of items
        # mustn't burst requests at DSM ahead of the checks that share the connection pool
        # (pre-QA r2).
        gate = asyncio.Semaphore(4)

        async def look(source: str, target: str) -> dict[str, bool]:
            # The source's kind too: a file onto a same-named folder isn't a merge (QA round 1).
            async with gate:
                return await paths_isdir(client, [target, source])

        lookups = {q: asyncio.ensure_future(look(q, t)) for q, t in targets.items()}
        try:
            if self.check_sources:
                await _refuse_missing_sources(client, operation, normalized, self.paths_arg)
            await _refuse_missing_destination(client, operation, dest, anything_done=anything_done)
            # What this call will land, before it starts anything, so a parallel call sees all of
            # it (QA round 2 on #597).
            for q in normalized:
                self.track(
                    pending_landing(
                        self.kind, q, dest, overwrite=self.overwrite, remove_src=self.remove_src
                    )
                )
            # What was there, read before the first start: answered after it, a lookup would see
            # this call's own landing (pre-QA r2 on #623). The records are published by now, so
            # waiting here doesn't open #597's window.
            self.replaced = await _replaced(lookups, targets)
        finally:
            for future in lookups.values():
                # Stops one still waiting; on one that failed, cancel() also marks its exception
                # as seen, so asyncio never logs it as never retrieved.
                future.cancel()
        self.seen.update(self.replaced)

    def start_guard(self, item: Item) -> AbstractAsyncContextManager[Any]:
        # Held from before the check until the start returns, and not across the wait: a
        # parallel call for this destination then finds this task in the list (#587). One lock
        # at a time, so calls can't deadlock.
        return self.client.destination_lock(self.dest)

    async def before_start(self, item: Item, read_timeout: float) -> dict[str, Any] | None:
        p = item.source
        at = self.group.index(p)
        # A copy of the same source to another destination is a different operation; a
        # move (or restore) of a source that is already moving anywhere is not.
        match: dict[str, Any] = {"remove_src": self.remove_src}
        if not self.remove_src:
            match["dest_folder_path"] = self.dest
        listed, tasks = await tasks_for_landing_check(self.client, read_timeout=read_timeout)
        _refuse_landing_on_a_running_task(
            tasks,
            self.operation,
            self.group[at:],
            self.dest,
            overwrite=self.overwrite,
            remove_src=self.remove_src,
            anything_done=bool(self.done or self.skipped),
        )
        if self.operation in ("Move", "Restore"):
            # A move's or restore's source isn't what a running copy, move or restore is still
            # writing, nor a running move's or restore's source (#861, #658; a restore since
            # pre-QA r1 on #658: it takes its source away too). A copy only reads its sources.
            _refuse_busy_path(
                self.client,
                tasks,
                self.operation,
                self.group[at:],
                "paths",
                anything_done=bool(self.done or self.skipped),
            )
        # DSM's list only: a parallel call's finished task is nothing to hand back.
        return find_running(listed, api=self.api, path=p, params=match)

    def start_params(self, item: Item) -> dict[str, str]:
        return {
            "path": item.source,
            "dest_folder_path": self.dest,
            "overwrite": str(self.overwrite).lower(),
            "remove_src": str(self.remove_src).lower(),
        }

    def started(self, item: Item, taskid: str) -> None:
        self.track(
            RunningTask(
                Handle(self.kind, taskid),
                [item.source],
                {
                    "dest_folder_path": self.dest,
                    "overwrite": self.overwrite,
                    "remove_src": self.remove_src,
                },
                {"local": True},
            )
        )

    def label(self, item: Item) -> str:
        return f"{_PRESENT[self.operation]} {shown_beside(item.source, ': ')}"

    def read_finished(self, item: Item, status: dict[str, Any]) -> tuple[int, bool]:
        # What the call did before is the failure formatter's to add (#482).
        return _copy_move_result(status, item.source, self.operation, dest=self.dest)

    def lost_check(self, item: Item) -> None:
        return None

    def item_done(self, item: Item, result: Any) -> None:
        size, skipped = result
        p = item.source
        self.total += size
        self.went[p] = self.dest
        if skipped:
            self.skipped_paths.append(p)
            self.skipped.append(p)
        else:
            self.landed_here.append(p)
            self.done.append(p)

    def _task_dest(self, outcome: ItemOutcome) -> tuple[str, bool]:
        """Where the handed-off task lands, and with what overwrite: a task already running
        may go elsewhere."""
        task_dest, task_overwrite = self.dest, self.overwrite
        if outcome.running is not None:
            started = outcome.running.get("params") or {}
            if isinstance(started.get("dest_folder_path"), str):
                task_dest = started["dest_folder_path"]
            if isinstance(started.get("overwrite"), bool):
                task_overwrite = started["overwrite"]
        return task_dest, task_overwrite

    def _placed(self, outcome: ItemOutcome, task_dest: str) -> list[str]:
        # A task already running to another folder lands nothing here.
        p = outcome.item.source
        return [*self.done, p] if task_dest == self.dest else list(self.done)

    def record_extras(self, outcome: ItemOutcome) -> dict[str, Any]:
        task_dest, task_overwrite = self._task_dest(outcome)
        return {
            "paths": [outcome.item.source],
            "dest": task_dest,
            "overwrite": task_overwrite,
            # Only what landed, and only for the destination this call asked for.
            "earlier": self.landed_here if task_dest == self.dest else [],
            "skipped_earlier": list(self.skipped),
            "done_earlier": list(self.done),
            "landed_earlier": self._placed(outcome, task_dest),
            "dest_of": dict(self.went),
        }

    async def end_group(self, items: Sequence[Item], wait: float) -> None:
        # ``items``: the group's items that ran, all of them unless the call's wait ran out
        # partway (#496), so a summary never names one that wasn't started.
        ran = [x.source for x in items]
        cut_short = len(ran) < len(self.group)
        self.group = [p for p in self.group if p in ran]
        group = list(self.group)
        # A restore's earlier items at this destination; for any other call, none.
        earlier = [
            q
            for q in [*self.done, *self.skipped]
            if q not in group and self.went.get(q) == self.dest
        ]

        def make(probe: bool) -> Awaitable[str]:
            return _copy_move_summary(
                self.client,
                group,
                self.dest,
                self.remove_src,
                self.total,
                self.skipped_paths,
                # Cut short by the call's wait: only the named sources went (pre-QA r2).
                only_named_sources_removed=self.multi or cut_short,
                earlier=earlier,
                replaced=self.replaced,
                probe=probe,
            )

        text = await bounded_summary(make, wait, f"{self.operation} to {self.dest}")
        if self.operation == "Restore" and self.share_name:
            # Rephrase from "Moved" to "Restored"
            text = _as_restore(text, self.share_name)
        self.texts.append(text)

    async def summary(self, batch: BatchOutcome) -> str:
        results = list(self.texts)
        if not self.multi:
            return results[0]
        partial = [r for r in results if r.startswith("[!]")]
        if partial:
            results.insert(
                0,
                format_status(
                    f"Restored {len(results) - len(partial):,} of {len(results):,} item(s) "
                    f"from /{self.share_name} recycle bin; {len(partial):,} with skips (that name "
                    "is already at the destination, overwrite=false; details below):",
                    success=False,
                ),
            )
        return "\n".join(results)

    def handoff_text(self, outcome: ItemOutcome, batch: BatchOutcome) -> str:
        assert outcome.handoff is not None
        p = outcome.item.source
        task_dest, _ = self._task_dest(outcome)
        placed = self._placed(outcome, task_dest)
        reply = handoff_reply(
            verb=f"Still {_PRESENT[self.operation].lower()}",
            path=p,
            handle=outcome.handoff.handle,
            status=outcome.handoff.status,
            stall=outcome.handoff.stall,
            dest=task_dest,
            done=self.done,
            skipped=self.skipped,
            landed=placed,
            dest_of=self.went,
            not_started=[x.source for x in batch.not_started()],
        )
        if outcome.running is not None:
            other = task_dest if task_dest != self.dest else None
            reply = _already_running(self.operation, p, other) + "\n" + reply
        # A skipped folder lands its other items, and a hand-off can't tell it from a file.
        ran = {name_key(path) for path in [*placed, *self.skipped]}
        alike = [q for q in self.group[self.group.index(p) + 1 :] if name_key(q) in ran]
        if alike:
            # #580: running them with overwrite=true would replace what it placed.
            # One a line when two or more (#693).
            named = path_list(
                "Named like one this call already ran", [escaped_repr(q) for q in alike]
            )
            reply += "\n" + then(
                named,
                "Run them with overwrite=false or send them to another folder: with "
                "overwrite=true they could replace it.",
            )
        if not self.multi:
            return reply
        results = list(self.texts)
        earlier_skips = sum(x.startswith("[!]") for x in results)
        if earlier_skips:
            # The first line is what gets read, as it is for a finished restore.
            results.insert(
                0,
                format_status(
                    f"Restored {len(results) - earlier_skips:,} of "
                    f"{len(self.items):,} item(s) from /{self.share_name} recycle bin "
                    f"so far; {earlier_skips:,} with skips (that name is already at "
                    "the destination, "
                    "overwrite=false; details below):",
                    success=False,
                ),
            )
        results.append(reply)
        return "\n".join(results)

    def cause(self, outcome: ItemOutcome) -> NoReturn:
        operation, p = self.operation, outcome.item.source
        e = outcome.error
        if outcome.state == "not_sent":
            _not_sent_error(f"{operation} files", outcome)
        if outcome.state == "may_have_started":
            assert isinstance(e, httpx.TransportError)
            # The start got no answer: it may have started, so it isn't retryable even when
            # nothing else ran (#452; the maintainer's Q4 on #512; #588).
            error_response(
                ErrorCode.TIMEOUT
                if isinstance(e, httpx.TimeoutException)
                else ErrorCode.UNAVAILABLE,
                f"{operation} files failed: DSM didn't answer for {shown_beside(p, ' (')} "
                f"({describe_transport_error(e)}); its {operation.lower()} may have started.",
                retryable=False,
                param="paths",
                value=p,
                # Where it may have left something, not its source: a copy doesn't change it
                # (pre-QA r4 on #687).
                # Only the first letter: str.capitalize() lower-cases the rest, paths included
                # (QA round 2 on #687).
                suggestion=f"{_upper_first(self.check_clause(outcome.item))}, or file_task with "
                "no handle, before running it again.",
            )
        if isinstance(e, ToolError):
            raise e
        assert isinstance(e, SynologyError)
        synology_error_response(f"{operation} files", e)

    def progress_text(self, outcome: ItemOutcome) -> str:
        return _already_done(
            self.operation,
            self.done,
            self.skipped,
            dest_of=self.went,
            dest=self.dest,
            # A start that never reached DSM put nothing anywhere (QA r1 on #770).
            failing=None if outcome.state == "not_sent" else outcome.item.source,
        )

    def check_clause(self, item: Item) -> str:
        # A copy's source doesn't change: what it may have left is at the destination (pre-QA
        # r3 on #687); a move's or restore's may be in either.
        dest = shown(item.dest or self.dest)
        if self.remove_src:
            # A name holding " and " is quoted, so it can't read as two (pre-QA r1 on #693).
            return (
                f"check {shown_beside(item.source, ' and ')} and "
                f"{shown_beside(item.dest or self.dest, ' and ')} with list_files"
            )
        return f"check {dest} with list_files"

    def retry_advice(self) -> str:
        past = _PAST_TENSE.get(self.operation, "processed")
        if self.remove_src:
            return f"the paths already {past} (they're no longer where they were)"
        return f"the paths already {past}"

    def amend(self, error: ToolError) -> ToolError:
        # Which done ones replaced something (pre-QA r4 on #623).
        return _with_replaced_note(
            error, self.operation, self.done, self.seen, self.went, self.dest
        )


def _as_restore(text: str, share_name: str) -> str:
    """Word a move result from the recycle bin as a restore."""
    prefix = f"Restored from /{share_name} recycle bin:"
    return (
        text.replace("[+] Moved", f"[+] {prefix}")
        .replace("[!] Moved", f"[!] {prefix}")
        .replace("\nMoved:\n", "\nRestored:\n")
        .replace("\nMoved sources removed from", "\nRestored items removed from")
        .replace("were still moved.", "were still restored.")
        .replace("at the destination was moved):", "at the destination was restored):")
    )
