"""``delete_files``."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from typing import TYPE_CHECKING, Any, NoReturn

import httpx
from mcp.server.mcpserver.exceptions import ToolError

from mcp_synology.core.display import shown, shown_beside
from mcp_synology.core.errors import ErrorCode, SynologyError, error_from_code
from mcp_synology.core.formatting import (
    error_response,
    format_status,
    path_list,
    synology_error_response,
    then,
)
from mcp_synology.core.nas_paths import bin_index, normalize_path
from mcp_synology.core.transport_errors import describe_transport_error
from mcp_synology.modules.filestation.batch import (
    BatchOutcome,
    Budget,
    Item,
    ItemOutcome,
    batch_reply,
    bounded_summary,
    no_scope,
    run_batch,
)
from mcp_synology.modules.filestation.helpers import (
    ensure_recycle_status,
    files_above,
    find_missing_paths,
    missing_paths_suggestion,
    missing_text,
    path_exists,
    probe_recycle_status,
    unreadable_paths_error,
)
from mcp_synology.modules.filestation.operations.refusals import (
    _collapse_overlaps,
    _refuse_busy_path,
    _refuse_no_paths,
)
from mcp_synology.modules.filestation.operations.wording import (
    _already_done,
    _already_running,
    _not_sent_error,
    _upper_first,
)
from mcp_synology.modules.filestation.paths import ResolvedPath, plan_deletes
from mcp_synology.modules.filestation.tasks.replies import handoff_reply
from mcp_synology.modules.filestation.tasks.running import find_running, tasks_for_landing_check

if TYPE_CHECKING:
    from collections.abc import Awaitable, Sequence
    from contextlib import AbstractAsyncContextManager, AbstractContextManager

    from mcp_synology.core.client import DsmClient
    from mcp_synology.modules.filestation.tasks.progress import ProgressCallback
    from mcp_synology.modules.filestation.tasks.records import HandleKind, TaskRecords

logger = logging.getLogger(__name__)

# How long a lost delete waits on its path check (#521), so a stalled DSM can't hold the reply.
_LOST_DELETE_CHECK = 5.0


class DeleteAdapter:
    """`run_batch`'s adapter for delete_files (#512): one per call, one group."""

    api = "SYNO.FileStation.Delete"
    kind: HandleKind = "delete"

    def __init__(
        self,
        client: DsmClient,
        normalized: list[str],
        *,
        paths_arg: Sequence[str],
        recursive: bool,
        recycle_bin_status: dict[str, bool] | None,
    ) -> None:
        self.client = client
        self.normalized = normalized
        self.paths_arg = paths_arg
        self.recursive = recursive
        self.recycle_bin_status = recycle_bin_status
        self._version = 2
        self.deleted: list[str] = []

    @property
    def version(self) -> int:
        return self._version

    def batch_scope(self) -> AbstractContextManager[Any]:
        return no_scope()

    async def begin_group(self, items: Sequence[Item]) -> None:
        client = self.client
        # Refuse the whole call if any path is missing (#162): DSM "deletes" a missing path
        # without an error, and a partial delete of a mistyped list is worse than none.
        try:
            missing = await find_missing_paths(client, self.normalized)
            under = await files_above(client, missing)  # a path under a file (#702)
        except SynologyError as e:
            synology_error_response("Delete files", e)
        if missing:
            err_code, suggestion = unreadable_paths_error(missing, under)
            error_response(
                err_code,
                # One a line when two or more (#693).
                then(
                    path_list(
                        "Delete files refused",
                        [missing_text(p, c, under.get(p)) for p, c in missing],
                    ),
                    "Nothing was deleted.",
                ),
                retryable=False,
                param="paths",
                value=self.paths_arg,
                suggestion=suggestion,
            )
        # Pin to v2 — v3 uses JSON request format with different parameter encoding.
        self._version = client.apis.negotiate_version("SYNO.FileStation.Delete", max_version=2)

    def start_guard(self, item: Item) -> AbstractAsyncContextManager[Any]:
        return contextlib.nullcontext()

    async def before_start(self, item: Item, read_timeout: float) -> dict[str, Any] | None:
        listed, tasks = await tasks_for_landing_check(self.client, read_timeout=read_timeout)
        # Not what a running copy, move or restore is still writing, nor a running move's or
        # restore's source (#861, #658), checked before each
        # path, since a task can start during an earlier path's wait (pre-QA r1), and on every
        # path still to start, as #587's check does, so a call that will be refused stops before
        # deleting more than it must (pre-QA r2).
        rest = self.normalized[self.normalized.index(item.source) :]
        _refuse_busy_path(
            self.client, tasks, "Delete", rest, "paths", anything_done=bool(self.deleted)
        )
        # Never start a second delete of a path that already has one running (#245).
        return find_running(listed, api=self.api, path=item.source)

    def start_params(self, item: Item) -> dict[str, str]:
        return {
            "path": item.source,
            "recursive": str(self.recursive).lower(),
            "accurate_progress": "true",
        }

    def started(self, item: Item, taskid: str) -> None:
        return None

    def label(self, item: Item) -> str:
        return f"Deleting {shown_beside(item.source, ': ')}"

    def read_finished(self, item: Item, status: dict[str, Any]) -> None:
        _delete_result(status, item.source, recursive=self.recursive)

    def lost_check(self, item: Item) -> Awaitable[bool | None]:
        # DSM can't say how it ended, but the path can: gone is what was asked for (#521).
        # Bounded: a stalled DSM mustn't hold the reply and its handle (#245).
        return asyncio.wait_for(path_exists(self.client, item.source), _LOST_DELETE_CHECK)

    def item_done(self, item: Item, result: Any) -> None:
        self.deleted.append(item.source)

    def record_extras(self, outcome: ItemOutcome) -> dict[str, Any]:
        p = outcome.item.source
        # No DSM request between the handoff and the reply: a recycle-bin probe to a
        # DSM stalled by this very delete would lose the handle (#245). Keep only a
        # cached answer; the final result probes lazily (_delete_summary).
        recycle: dict[str, bool] = {}
        parts = p.split("/")
        share_name = parts[1] if len(parts) > 1 else ""
        in_bin = bin_index(parts[1:]) is not None
        status = self.recycle_bin_status
        if status is not None and not in_bin and share_name in status:
            recycle[share_name] = status[share_name]
        return {"paths": [p], "recursive": self.recursive, "recycle": recycle}

    async def end_group(self, items: Sequence[Item], wait: float) -> None:
        return None

    async def summary(self, batch: BatchOutcome) -> str:
        # Only what ran: the call's wait may have run out before the rest (#496).
        ran = [o.item.source for o in batch.items if o.state == "done"]

        def make(probe: bool) -> Awaitable[str]:
            return _delete_summary(self.client, ran, self.recycle_bin_status, probe=probe)

        wait = batch.budget.for_check() if batch.budget is not None else None
        return await bounded_summary(make, wait, "Delete")

    def handoff_text(self, outcome: ItemOutcome, batch: BatchOutcome) -> str:
        assert outcome.handoff is not None
        p = outcome.item.source
        reply = handoff_reply(
            verb="Still deleting",
            path=p,
            handle=outcome.handoff.handle,
            status=outcome.handoff.status,
            stall=outcome.handoff.stall,
            done=self.deleted,
            not_started=[x.source for x in batch.not_started()],
        )
        return reply if outcome.running is None else _already_running("Delete", p) + "\n" + reply

    def cause(self, outcome: ItemOutcome) -> NoReturn:
        p = outcome.item.source
        e = outcome.error
        if outcome.state == "not_sent":
            _not_sent_error("Delete files", outcome)
        if outcome.state == "may_have_started":
            assert isinstance(e, httpx.TransportError)
            # The start got no answer (a status with none hands the item off in poll_task): it
            # may have started, so it isn't retryable even when nothing else ran (#452; the
            # maintainer's Q4 on #512; QA round 1 on #480).
            error_response(
                ErrorCode.TIMEOUT
                if isinstance(e, httpx.TimeoutException)
                else ErrorCode.UNAVAILABLE,
                f"Delete files failed: DSM didn't answer for {shown_beside(p, ' (')} "
                f"({describe_transport_error(e)}); its delete may have started.",
                retryable=False,
                param="paths",
                value=p,
                # Named, as copy's names where to look (pre-QA r5 on #687).
                suggestion=f"{_upper_first(self.check_clause(outcome.item))}, or file_task with "
                "no handle, before deleting again.",
            )
        if isinstance(e, ToolError):
            raise e
        assert isinstance(e, SynologyError)
        synology_error_response("Delete files", e)

    def progress_text(self, outcome: ItemOutcome) -> str:
        return _already_done("Delete", self.deleted)

    def check_clause(self, item: Item) -> str:
        return f"check {shown(item.source)} with list_files"

    def retry_advice(self) -> str:
        # The same call again is refused (the deleted paths are missing): only the items not
        # deleted can be retried (QA round 2 on #480).
        return "the paths already deleted (the same call would be refused)"

    def amend(self, error: ToolError) -> ToolError:
        return error


def _delete_result(status: dict[str, Any], path: str, *, recursive: bool) -> None:
    """Raise ToolError if a finished Delete status reports a failure; else return."""
    if "error" in status:
        err = status["error"]
        err_code = err.get("code", 0) if isinstance(err, dict) else err
        # An empty path (as in DSM's nothing-found status) names nothing: use ours (pre-QA).
        err_path = status.get("path") or path
        mapped = error_from_code(err_code, "SYNO.FileStation.Delete")
        error_response(
            mapped.error_code,
            f"Delete files failed: DSM error code {err_code} on path: {shown(str(err_path))}.",
            retryable=mapped.retryable,
            suggestion=(
                mapped.suggestion
                or "Check that paths exist and you have permission to delete them."
            ),
        )

    errors = status.get("errors")
    if isinstance(errors, list) and errors:
        # Like CopyMove, a Delete task can finish without an `error` key and list per-item
        # failures under `errors` instead, e.g. 900 for a non-recursive delete of a
        # non-empty folder, which stays in place (QA R1 on #173).
        failed = [
            (str(e.get("path") or path), int(e.get("code", 0)))
            for e in errors
            if isinstance(e, dict)
        ]
        mapped = error_from_code(failed[0][1] if failed else 0, "SYNO.FileStation.Delete")
        suggestion = mapped.suggestion or "Check that paths exist and you have permission."
        if not recursive:
            suggestion = (
                "A folder that isn't empty can't be deleted with recursive=false; "
                "pass recursive=true to delete it with its contents. " + suggestion
            )
        error_response(
            mapped.error_code,
            # One a line when two or more failed (#693).
            path_list(
                "Delete files failed",
                [f"{shown_beside(p, ' (')} (DSM error {code})" for p, code in failed],
            ),
            retryable=mapped.retryable,
            param="paths",
            value=path,
            suggestion=suggestion,
        )

    if status.get("total") == -1:
        # DSM's "nothing found" signature: finished, total -1, empty path (#162). The
        # pre-check saw the path, so it disappeared before the task ran.
        error_response(
            ErrorCode.NOT_FOUND,
            # The path ends the sentence, so a partial failure's "Failed on" sees it named
            # (QA round 6 on #480).
            "Delete files failed: the path wasn't found when the delete ran, so nothing was "
            f"deleted for {shown(path)}.",
            retryable=False,
            param="paths",
            value=path,
            suggestion=missing_paths_suggestion([(path, 408)]),
        )


async def delete_files(
    client: DsmClient,
    *,
    paths: list[ResolvedPath],
    recursive: bool = True,
    recycle_bin_status: dict[str, bool] | None = None,
    timeout: float = 120.0,
    records: TaskRecords | None = None,
    on_progress: ProgressCallback | None = None,
) -> str:
    """Delete files or folders.

    Closes #68 (the `delete_files` half). DSM 7.x's
    `SYNO.FileStation.Delete start` does not honor the documented
    comma-joined multi-path format on v2 — the user reported that
    `delete_files(paths=[a, b, ..., l])` returns success but no paths
    are actually deleted, while single-path calls work. The verified
    parallel symptom on `get_file_info` (vdsm CI proves a v2-style
    `path=/a,/b` returns one synthetic record with the literal
    comma-joined string as its `path`) makes the same root cause near
    certain on Delete. Fix matches the user's documented workaround:
    one DSM Delete task per input path. Per-path serial means N
    round-trips for N paths, which is fine for typical small-N usage
    and trivially correct.
    """
    _refuse_no_paths("Delete", paths)
    # A delete lands nowhere: its plan only says which sources the batch may run (#684).
    sources = [normalize_path(p) for p in paths]
    plan = plan_deletes(sources)
    normalized = _collapse_overlaps(sources)
    adapter = DeleteAdapter(
        client,
        normalized,
        paths_arg=paths,
        recursive=recursive,
        recycle_bin_status=recycle_bin_status,
    )
    items = [Item(p, None) for p in normalized]
    outcome = await run_batch(
        client,
        adapter,
        plan,
        items,
        budget=Budget(timeout),
        records=records,
        on_progress=on_progress,
    )
    return await batch_reply(adapter, outcome)


async def _delete_summary(
    client: DsmClient,
    normalized: list[str],
    recycle_bin_status: dict[str, bool] | None,
    *,
    probe: bool = True,
) -> str:
    """The result text of a finished delete_files call. ``probe``: False when the call's wait
    is over (`bounded_summary`): a share whose bin setting isn't known yet is reported as one
    DSM didn't answer for, never guessed."""
    # A path inside a share's bin (/<share>/#recycle/…) is gone for good whatever the share's
    # setting: DSM keeps no second copy (#220). A user's home bin reached through /homes
    # (/homes/<user>/#recycle/…) is, to DSM, a folder inside the homes share, so a delete there
    # goes into the homes share's own bin when that's on (/homes/#recycle/<user>/#recycle/…:
    # seska DSM 7.1.1, found in the 0.11.0rc2 live test, #610) and is permanent only when it's
    # off (vdsm, all four versions; Share set answered 403 for turning it on, on DSM 7.1 and
    # 7.4.1). Keyed by the bin's folder below the root: "video", or "homes/alice".
    in_bin: dict[str, list[str]] = {}
    outside_bin: list[str] = []
    for p in normalized:
        parts = p.split("/")[1:]
        at = bin_index(parts)
        if at is not None:
            in_bin.setdefault("/".join(parts[:at]), []).append(p)
        else:
            outside_bin.append(p)

    # Determine recycle bin status per share. Probes lazily on first observation
    # via `ensure_recycle_status` so the dict stays empty until we actually need
    # the answer; pre-#37 the dict was never populated and every share was
    # incorrectly reported as recycle-on. The dict is shared across all tool
    # handlers and cleared on session re-auth (`FileStationRuntime.recycle_status`).
    shares_with_recycle: set[str] = set()
    shares_without_recycle: set[str] = set()
    shares_unknown: set[str] = set()  # DSM didn't answer
    shares_late: set[str] = set()  # not checked: the call's wait was over (`bounded_summary`)
    shares_unclear: set[str] = set()  # answered, but not whether the bin is on

    # A home bin through /homes follows the homes share's own bin (#610), checked once per
    # call, here, for the home bins and for any other /homes path the call deleted (pre-QA
    # r2 on #613). Unlike ensure_recycle_status's hopeful default (#255), a probe that can't
    # tell is "couldn't check", never "can still be recovered".
    home_keys = {key for key in in_bin if "/" in key}
    homes_bin: bool | None = None
    homes_answered = True
    if home_keys and recycle_bin_status is not None:
        if "homes" in recycle_bin_status:
            homes_bin = recycle_bin_status["homes"]
        elif not probe:
            homes_answered = False
        else:
            try:
                homes_bin, definite = await probe_recycle_status(client, "homes")
            except httpx.TransportError as e:
                logger.debug("Recycle-bin probe on /homes unanswered: %r", e)
                homes_answered = False
            else:
                if not definite:
                    # A tentative answer (no #recycle, and /homes's setting unreadable). After
                    # the delete that most likely means off (#409), but it isn't proven, and
                    # this check never guesses (QA round 1 on #613).
                    homes_bin = None
                elif homes_bin is not None:
                    recycle_bin_status["homes"] = homes_bin
    kept_bins = home_keys if homes_bin else set()
    unknown_bins = home_keys if homes_bin is None else set()
    if recycle_bin_status is None:
        # Defensive: caller passed nothing. Skip probing; preserve prior
        # default-true messaging for the touched shares, except /homes beside a home bin,
        # which takes the same strict answer as the home bin (pre-QA r3 on #613).
        for p in outside_bin:
            parts = p.split("/")
            share_name = parts[1] if len(parts) > 1 else ""
            if share_name == "homes" and home_keys:
                shares_unclear.add(share_name)
            else:
                shares_with_recycle.add(share_name)
    else:
        seen: set[str] = set()
        for p in outside_bin:
            parts = p.split("/")
            share_name = parts[1] if len(parts) > 1 else ""
            if share_name in seen:
                continue
            seen.add(share_name)
            if share_name == "homes" and home_keys:
                # Already checked above, strictly: the same answer for the whole reply.
                if homes_bin is None:
                    (shares_unknown if not homes_answered else shares_unclear).add(share_name)
                elif homes_bin:
                    shares_with_recycle.add(share_name)
                else:
                    shares_without_recycle.add(share_name)
                continue
            if not probe and share_name not in recycle_bin_status:
                shares_late.add(share_name)
                continue
            try:
                enabled = await ensure_recycle_status(client, share_name, recycle_bin_status)
            except httpx.TransportError as e:
                # DSM didn't answer (e.g. right after finishing a huge delete): the
                # delete is done, so report it without the recycle-bin line (#245).
                logger.debug("Recycle-bin probe on /%s unanswered: %r", share_name, e)
                shares_unknown.add(share_name)
                continue
            if enabled:
                shares_with_recycle.add(share_name)
            else:
                shares_without_recycle.add(share_name)

    # Shares where this call deleted from a bin for good (a home bin kept in /homes's isn't).
    bin_shares = {key.split("/")[0] for key in in_bin if key not in kept_bins | unknown_bins}
    has_recycle = bool(
        shares_with_recycle
        or shares_unknown
        or shares_late
        or shares_unclear
        or kept_bins
        or unknown_bins
    )
    verb = "Deleted" if has_recycle else "Permanently deleted"

    lines = [format_status(f"{verb} {len(normalized):,} item(s):")]
    # A list: padding and characters that draw nothing are shown, as errors show them (#519).
    lines.extend(f"  {shown(p)}" for p in normalized)

    # DSM keeps no empty folder in the bin, not even one deleted on its own (seska DSM
    # 7.1.1; vdsm, all four versions, for one inside a deleted folder), so the note doesn't
    # promise one back (#479).
    lines.extend(
        f"\nRecycle bin is enabled on /{share} \u2014 "
        f"files can be recovered with list_recycle_bin and restore_from_recycle_bin"
        + (
            ", except the items deleted from the recycle bin itself."
            if share in bin_shares
            else "."
        )
        + " Empty folders aren't kept in the bin."
        for share in sorted(shares_with_recycle)
    )
    for share, bin_paths in sorted(in_bin.items()):
        if share in kept_bins or share in unknown_bins:
            user = share.split("/", 1)[1]
            kept = f"/homes/#recycle/{user}/#recycle"
        if share in kept_bins:
            lines.append(
                f"\nRecycle bin is enabled on /homes, so these went from {user}'s home recycle "
                f"bin into /homes's own ({kept}). They can still be recovered: list_recycle_bin "
                "share=homes with a pattern (their names) finds them, and "
                "restore_from_recycle_bin share=homes brings them back with a dest_folder "
                "outside the bin. Empty folders aren't kept in the bin. To remove them for "
                "good, delete the ones still there (that listing shows which) by those paths, "
                "after the user agrees:"
            )
            home_bin = f"/homes/{user}/#recycle"
            lines.extend(f"  {shown(kept + p[len(home_bin) :])}" for p in bin_paths)
            continue
        if share in unknown_bins:
            lines.append(
                f"\nCouldn't check whether /homes has its recycle bin enabled: if it is, these "
                f"went from {user}'s home recycle bin into {kept}, and list_recycle_bin "
                "share=homes shows whether they can be recovered:"
            )
            lines.extend(f"  {shown(p)}" for p in bin_paths)
            continue
        # Name the bin items only when the call also deleted others, so it's clear
        # which ones are gone for good.
        if outside_bin:
            lines.append(
                f"\n\u26a0 Deleted from the recycle bin on /{share} \u2014 permanent, "
                "these cannot be recovered:"
            )
            lines.extend(f"  {shown(p)}" for p in bin_paths)
        else:
            lines.append(
                f"\n\u26a0 Deleted from the recycle bin on /{share} \u2014 permanent, "
                "these cannot be recovered."
            )
    lines.extend(
        f"\n\u26a0 Recycle bin is NOT enabled on /{share} \u2014 these files cannot be recovered."
        for share in sorted(shares_without_recycle)
    )
    lines.extend(
        f"\nCouldn't check whether /{share} has its recycle bin enabled (DSM didn't answer); "
        "list_recycle_bin shows whether these files can be recovered."
        for share in sorted(shares_unknown)
    )
    # Cut short by this server, not DSM: the call's wait was over (pre-QA r4 on #687).
    lines.extend(
        f"\nDidn't check whether /{share} has its recycle bin enabled (the call's wait was over); "
        "list_recycle_bin shows whether these files can be recovered."
        for share in sorted(shares_late)
    )
    lines.extend(
        f"\nCouldn't check whether /{share} has its recycle bin enabled; "
        "list_recycle_bin shows whether these files can be recovered."
        for share in sorted(shares_unclear)
    )

    return "\n".join(lines)
