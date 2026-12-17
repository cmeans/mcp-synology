"""The checks an operation makes before it starts, and what each refusal says."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from mcp_synology.core.display import escaped_repr, shown
from mcp_synology.core.errors import ErrorCode, SynologyError
from mcp_synology.core.formatting import (
    ESCAPED_NAME_ADVICE,
    error_response,
    holds_escape,
    path_list,
    synology_error_response,
    then,
)
from mcp_synology.modules.filestation.helpers import (
    NO_PERMISSION_CODES,
    RESTORE_UNDER_FILE_ADVICE,
    UNDER_FILE_ADVICE,
    files_above,
    find_missing_paths,
    missing_text,
    no_answer,
    under_file_text,
    unreadable_paths_error,
)
from mcp_synology.modules.filestation.operations.wording import _PAST_TENSE
from mcp_synology.modules.filestation.tasks.running import (
    RunningTask,
    busy_path,
    landings_now,
    running_landing,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from mcp_synology.core.client import DsmClient

logger = logging.getLogger(__name__)


def _collapse_overlaps(paths: list[str], *, drop_nested: bool = True) -> list[str]:
    """Drop repeated paths and paths inside another listed path, keeping order (QA R1 on
    #173). Each path runs as its own DSM task, so a child of an earlier path, or the same
    path twice, would run after the first task had already removed it.

    Copy passes ``drop_nested=False`` (QA R2 on #173): copying ``/a`` and ``/a/b`` is two
    copies, ``dest/a`` and ``dest/b``, and the child still exists after the parent's copy.
    """
    out: list[str] = []
    for p in paths:
        if p in out:
            continue
        if drop_nested and any(p != q and p.startswith(q.rstrip("/") + "/") for q in paths):
            continue
        out.append(p)
    return out


async def _refuse_missing_sources(
    client: DsmClient, operation: str, checked: list[str], original: Sequence[str]
) -> None:
    """Refuse the whole call before anything moves if any source is missing (#162 policy)."""
    try:
        missing = await find_missing_paths(client, checked)
        under = await files_above(client, missing)  # a path under a file (#702)
    except SynologyError as e:
        synology_error_response(f"{operation} files", e)
    if missing:
        # Each path in words, and the code DSM gave (#620: a 407 was called "not found").
        err_code, suggestion = unreadable_paths_error(missing, under)
        error_response(
            err_code,
            # One a line when two or more (#693).
            then(
                path_list(
                    f"{operation} files refused",
                    [missing_text(p, c, under.get(p)) for p, c in missing],
                ),
                f"Nothing was {_PAST_TENSE.get(operation, 'processed')}.",
            ),
            retryable=False,
            param="paths",
            value=original,
            suggestion=suggestion,
        )


def _refuse_landing_on_a_running_task(
    tasks: list[RunningTask],
    operation: str,
    remaining: list[str],
    dest: str,
    *,
    overwrite: bool,
    remove_src: bool,
    anything_done: bool,
) -> None:
    """Refuse if a running task would land in ``dest`` under one of ``remaining``'s names, and
    either replaces (#587). Checked before each path: a task can start during an earlier path's
    wait. Earlier paths may be done, or a restore's earlier items: then the batch's failure
    formatter says what was done and what wasn't started (#482); else it says nothing was.
    Names are quoted, since a task's path may be anyone's text, and only the path that clashes
    is named, since a task can hold thousands."""
    found = running_landing(
        tasks, sources=remaining, dest=dest, overwrite=overwrite, remove_src=remove_src
    )
    if found is None:
        return
    source, clash, task = found
    outcome = "" if anything_done else f" Nothing was {_PAST_TENSE.get(operation, 'changed')}."
    same = clash.rsplit("/", 1)[-1] == source.rsplit("/", 1)[-1]
    names = (
        "the same name"
        if same
        else "a name that matches ignoring case, which some file systems treat as one,"
    )
    keep = "" if not overwrite else " Once it's done, overwrite=false keeps what's there."
    if task.task.get("local"):
        # Another call through this server, started or about to start: it counts until that
        # call returns, though DSM may show its task finished (QA round 2 on #597). The record
        # was read during this call's check, so that call may have returned since.
        what = (
            f"another {task.handle.kind} call through this server is landing in "
            f"{escaped_repr(dest)} (with {escaped_repr(clash)}, started or about to start when "
            "this call checked; it may have returned since)"
        )
        advice = (
            "Once that call has returned, check what's there (list_files) before "
            f"running this again, or use another destination.{keep}"
        )
    else:
        what = (
            f"a running {task.handle.kind} of {escaped_repr(clash)} is landing in "
            f"{escaped_repr(dest)}"
        )
        advice = (
            f"Check on it with file_task and the handle `{task.handle}`, and when it's done, "
            "check what's there (list_files) before running this again, or use another "
            f"destination.{keep}"
        )
    error_response(
        ErrorCode.INVALID_PARAMETER,
        f"{operation} files refused: {what}, with {names} as {escaped_repr(source)}, so one "
        f"could replace the other (for folders, items of the same name inside them).{outcome}",
        retryable=False,
        param="paths",
        value=source,
        suggestion=advice,
    )


# What a refusal of each says: acting on the path now, and what wasn't done (#861).
_ACTING = {
    "Delete": ("Deleting", "deleted"),
    "Move": ("Moving", "moved"),
    "Rename": ("Renaming", "renamed"),
    "Restore": ("Restoring", "restored"),
}


# What a running move or restore does to its source, for #658's refusal.
_TAKING = {"move": "moving", "restore": "restoring"}


def _refuse_busy_path(
    client: DsmClient,
    tasks: list[RunningTask],
    operation: str,
    paths: Sequence[str],
    param: str,
    *,
    anything_done: bool = False,
) -> None:
    """Refuse a delete, move or rename of a path that is, holds, or is inside where a running
    copy, move or restore is still landing (#861, maintainer decision 2026-12-09: refuse, after
    checking DSM), or a running move's or restore's source (#658, maintainer decision 2026-12-10,
    option A: the same rules; a copy only reads its source). ``paths`` are the ones still to
    start (all of a batch's, before its first), the first busy one refused. ``tasks`` is
    ``tasks_for_landing_check``'s, read right before: a task DSM's list no longer shows running
    (finished, or its stop took effect) doesn't count, whatever this server's records last saw,
    though a parallel call's task counts until that call returns, as for #597. If DSM's list
    can't be read, its tasks aren't checked (a WARNING is logged): a guard never refuses a call
    for that (#587). Earlier paths of a batch may be done: then the batch's failure formatter
    says what was (#482), as for #587's refusal."""
    # A parallel call's task DSM already lists is checked as DSM's (``busy_path`` exempts a
    # second run of what DSM lists, the call's own records of it too: pre-QA r1 and r2 on #658).
    seen = {task.handle.taskid for task in tasks}
    tasks = [*tasks, *(t for t in landings_now(client) if t.handle.taskid not in seen)]
    for path in paths:
        found = busy_path(tasks, path, moving=operation in ("Move", "Restore"))
        if found is not None:
            _refuse_one_busy(path, *found, operation, param, anything_done=anything_done)


def _relation_text(relation: str) -> str:
    """How a refusal says the path relates to the task's: a path that is the task's only when case
    is ignored names the task's own spelling, since on a case-sensitive share they're two items
    (pre-QA r1 on #658)."""
    return "matches (case ignored)" if relation == "is" else relation


def _refuse_one_busy(
    path: str,
    busy: str,
    task: RunningTask,
    relation: str,
    role: str,
    operation: str,
    param: str,
    *,
    anything_done: bool,
) -> None:
    """``_refuse_busy_path``'s refusal of one path (#861, #658)."""
    kind = task.handle.kind
    local = task.task.get("local")
    if role == "landing":
        # "'/d/b' is '/d/b'" repeats itself: the path is the landing (pre-QA r1 on #861).
        where = (
            "is"
            if relation == "is" and path == busy
            else f"{_relation_text(relation)} {escaped_repr(busy)}, which is"
        )
        doing = "writing"
        if local:
            # Another call through this server, started or about to start (as for #597).
            what = f"{where} where another {kind} call through this server is landing"
        else:
            what = f"{where} where a running {kind} (`{task.handle}`) is still landing"
    else:
        where = (
            "is what"
            if relation == "is" and path == busy
            else f"{_relation_text(relation)} {escaped_repr(busy)}, which"
        )
        doing = _TAKING[kind]
        if local:
            what = f"{where} another {kind} call through this server is {doing}"
        else:
            what = f"{where} a running {kind} (`{task.handle}`) is still {doing}"
    if local:
        what += " (started or about to start when this call checked; it may have returned since)"
        advice = "Once that call has returned, run this again if it's still wanted."
    else:
        advice = (
            f"Check on it with file_task and the handle `{task.handle}`. Once it has "
            'finished, or has stopped (file_task action="stop", if the user wants it '
            "canceled), run this again if it's still wanted."
        )
    acting, past = _ACTING[operation]
    outcome = "" if anything_done else f" Nothing was {past}."
    error_response(
        ErrorCode.INVALID_PARAMETER,
        f"{operation} refused: {escaped_repr(path)} {what}. {acting} it now would act on what "
        f"the task is {doing}.{outcome}",
        retryable=False,
        param=param,
        value=path,
        suggestion=advice,
    )


async def _refuse_missing_destination(
    client: DsmClient, operation: str, dest: str, *, anything_done: bool = False
) -> None:
    """Refuse before anything starts if the destination folder is missing or refused (#344).

    DSM answers a copy or move into a missing folder with 1002, "Destination error during
    copy/move", whose suggestion points at permissions. getinfo tells the cases apart: 408 is
    `not_found`, 407 `permission_denied`, and a 401 for a folder under a file `not_found` naming
    the file (#702). Any other DSM answer leaves it to the task, as before. No answer, or an
    unreadable one, stops a call with nothing started: starting then would be with the
    duplicate-task guard down too, since it reads the same stalled DSM. With ``anything_done``
    (a restore's later destination), it goes on, so finished items aren't lost.
    """
    try:
        found = await find_missing_paths(client, [dest])
        # A folder under a file: getinfo's 401, where DSM's task answers 1002 (vdsm 7.1, #702).
        # In the same try, so no answer stops the call as the getinfo above does.
        under = await files_above(client, found)
    except Exception as e:
        # No answer, a proxy's error status or a reply that isn't DSM's (a `SynologyError` too)
        # ends a call with nothing started (QA r1 on #714).
        if not anything_done and not isinstance(e, SynologyError):
            raise  # a transport error or another error that isn't DSM's: the server's own
        if not anything_done and isinstance(e, SynologyError) and no_answer(e):
            # Named as the source check's is (pre-QA r3 on #714).
            synology_error_response(f"{operation} files", e)
        # A restore to several places runs this after earlier items finished: no reply it can use
        # mustn't lose them (#588). At WARNING, as DSM's 1002 that follows a missing folder points
        # at permissions.
        logger.debug("The destination check's error", exc_info=True)
        logger.warning(
            "%s: destination check for %s failed (%s, DSM code %s); starting anyway",
            operation,
            dest,
            type(e).__name__,
            getattr(e, "code", None),
        )
        return
    codes = {code for _, code in found}
    # After earlier items finished, the batch's failure formatter says what was done (#482).
    nothing = "" if anything_done else f" Nothing was {_PAST_TENSE.get(operation, 'processed')}."
    if 408 in codes:
        error_response(
            ErrorCode.NOT_FOUND,
            f"{operation} files refused: the destination folder {shown(dest)} doesn't exist."
            f"{nothing}",
            retryable=False,
            param="dest_folder",
            value=dest,
            # A destination copied from an escaped listing names nothing, and create_folder
            # would make a look-alike with a literal backslash, so that advice isn't given.
            suggestion=(
                ESCAPED_NAME_ADVICE
                if holds_escape(dest)
                else "Create it first with create_folder, or check the path with list_files, "
                "then retry."
            ),
        )
    blocker = next(iter(under.values()), None)  # one path checked, however DSM spells it
    if blocker:
        error_response(
            ErrorCode.NOT_FOUND,
            f"{operation} files refused: the destination folder "
            f"{under_file_text(dest, blocker)}.{nothing}",
            retryable=False,
            param="dest_folder",
            value=dest,
            suggestion=RESTORE_UNDER_FILE_ADVICE if operation == "Restore" else UNDER_FILE_ADVICE,
        )
    if codes & NO_PERMISSION_CODES:  # 105 or 407, as every getinfo reader (pre-QA r4 on #716)
        error_response(
            ErrorCode.PERMISSION_DENIED,
            f"{operation} files refused: no permission to use the destination folder {shown(dest)}."
            f"{nothing}",
            retryable=False,
            param="dest_folder",
            value=dest,
            suggestion=(
                "Pick a folder this DSM account can write to, or have its permissions "
                "changed in DSM."
            ),
        )


def _refuse_no_paths(operation: str, paths: Sequence[str]) -> None:
    """Refuse a call with no paths."""
    if not paths:
        error_response(
            ErrorCode.NOT_FOUND,
            f"{operation} files failed: No paths provided.",
            retryable=False,
            param="paths",
            value=paths,
            suggestion="Pass at least one path.",
        )
