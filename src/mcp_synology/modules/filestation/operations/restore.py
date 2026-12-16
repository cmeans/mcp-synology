"""``restore_from_recycle_bin``."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import httpx
from mcp.server.mcpserver.exceptions import ToolError

from mcp_synology.core.display import shown, shown_beside
from mcp_synology.core.dsm_values import dsm_str
from mcp_synology.core.errors import DsmHttpError, DsmReplyError, ErrorCode, SynologyError
from mcp_synology.core.formatting import (
    error_response,
    path_list,
    rewrapped_error,
    sentence,
    synology_error_response,
    then,
)
from mcp_synology.core.nas_paths import normalize_path
from mcp_synology.core.transport_errors import describe_transport_error
from mcp_synology.modules.filestation.batch import Budget, Item, _add_advice, batch_reply, run_batch
from mcp_synology.modules.filestation.helpers import (
    NO_PERMISSION_CODES,
    RESTORE_UNDER_FILE_ADVICE,
    files_above,
    find_missing_paths,
    never_sent,
    under_file_text,
)
from mcp_synology.modules.filestation.operations.copy_move import CopyMoveAdapter, _copy_move
from mcp_synology.modules.filestation.operations.refusals import (
    _collapse_overlaps,
    _refuse_busy_path,
    _refuse_landing_on_a_running_task,
    _refuse_missing_sources,
)
from mcp_synology.modules.filestation.paths import (
    ResolvedPath,
    bin_item_origin,
    plan_landings,
    resolve_bin_items,
)
from mcp_synology.modules.filestation.tasks.progress import MonotonicProgress, ProgressCallback
from mcp_synology.modules.filestation.tasks.running import (
    pending_landing,
    tasks_for_landing_check,
    tracked_landings,
)

if TYPE_CHECKING:
    from mcp_synology.core.client import DsmClient
    from mcp_synology.modules.filestation.tasks.records import TaskRecords


async def restore_from_recycle_bin(
    client: DsmClient,
    *,
    share: ResolvedPath,
    paths: list[str],
    dest_folder: ResolvedPath | None = None,
    overwrite: bool = False,
    timeout: float = 120.0,
    records: TaskRecords | None = None,
    on_progress: ProgressCallback | None = None,
) -> str:
    """Restore files from a shared folder's recycle bin.

    A restore that outlives ``timeout`` is handed off (#245); with several
    destinations, the items after the handed-off one are listed as not started.
    """
    share_name = share.strip("/").split("/")[0]
    # Normalized once, so the plan's landings and the items' are the same text (pre-QA r2 on
    # #684: `/video/Restored/` planned one landing and ran another).
    # An empty one is no destination (each item goes back where it was), not the root (pre-QA
    # r3 on #694: normalize_path("") is "/").
    dest_folder = ResolvedPath(normalize_path(dest_folder)) if dest_folder else None
    # One progress token per tool call, shared by every destination's task (#245).
    on_progress = MonotonicProgress.wrap(on_progress)

    # Each item as the full path of an item in the bin (#479, #488, #510).
    full_paths: list[str] = list(resolve_bin_items(share_name, paths))
    restore_destinations: list[str] = []
    for item in full_paths:
        # Infer original path by stripping #recycle
        if dest_folder:
            restore_destinations.append(dest_folder)
        else:
            # /video/#recycle/Shows/Ep1.mkv -> /video/Shows
            restore_destinations.append(bin_item_origin(share_name, item))
    # Before any DSM request, as the handler ran them (#684): the refusals' order is kept.
    plan = plan_landings(
        "restore_from_recycle_bin",
        paths,
        full_paths,
        restore_destinations,
        overwrite=overwrite,
        dest_given=dest_folder is not None,
    )

    await _refuse_missing_sources(client, "Restore", full_paths, paths)
    destinations = [dest_folder or d for d in restore_destinations]
    # One record of what this restore will land and starts, across its items (#597): each
    # item's destination is recorded before anything starts, and checked before any folder is
    # re-created, so a clash visible now refuses the whole restore with nothing changed.
    with tracked_landings(client) as track:
        # Recorded as they'll land: an item inside another one going to the same place lands
        # inside it, not beside it (QA round 3 on #597). The list read here is the one check
        # made before any folder is re-created; each item is checked again as it starts.
        by_dest: dict[str, list[str]] = {}
        for fp, dest in zip(full_paths, destinations, strict=False):
            by_dest.setdefault(dest, []).append(fp)
        landing = [
            (fp, dest) for dest, items in by_dest.items() for fp in _collapse_overlaps(items)
        ]
        for fp, dest in landing:
            track(pending_landing("restore", fp, dest, overwrite=overwrite, remove_src=True))
        _, tasks = await tasks_for_landing_check(client)
        # Checked as recorded: a nested item lands inside its parent, not in `dest`.
        for fp, dest in landing:
            _refuse_landing_on_a_running_task(
                tasks,
                "Restore",
                [fp],
                dest,
                overwrite=overwrite,
                remove_src=True,
                anything_done=False,
            )
        # Every item, before any folder is re-created or any group starts, as #587's check
        # (pre-QA r2 on #658): a restore takes its source away, like a move.
        _refuse_busy_path(client, tasks, "Restore", [fp for fp, _ in landing], "paths")
        recreated, made = (
            ([], [])
            if dest_folder
            else await _recreate_missing_folders(client, restore_destinations)
        )
        # One a line when two or more (#693).
        note = ""
        if len(recreated) == 1:
            note = (
                f"\nRe-created {shown_beside(recreated[0], ' (')} (no longer there) to restore "
                "into."
            )
        elif recreated:
            note = "\n" + path_list(
                "Re-created to restore into (they were no longer there)",
                [shown(p) for p in recreated],
            )

        if dest_folder is None and len(set(restore_destinations)) > 1:
            # Multiple different destinations: one batch, an item and a group per destination's
            # item, each checked and summarized as its own (#512).
            items = [
                Item(normalize_path(fp), normalize_path(dest), group=i)
                for i, (fp, dest) in enumerate(zip(full_paths, restore_destinations, strict=False))
            ]
            adapter = CopyMoveAdapter(
                client,
                items,
                operation="Restore",
                overwrite=overwrite,
                remove_src=True,
                check_sources=False,
                paths_arg=paths,
                fresh=made,
                multi=True,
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
            return await batch_reply(adapter, outcome, note)

        # Use the first destination (or provided dest_folder)
        actual_dest = dest_folder or restore_destinations[0]
        result, _ = await _copy_move(
            client,
            plan=plan,
            paths=full_paths,
            dest_folder=actual_dest,
            overwrite=overwrite,
            remove_src=True,
            operation="Restore",
            timeout=timeout,
            check_sources=False,
            records=records,
            on_progress=on_progress,
            fresh=made,
            share_name=share_name,
        )
        return result + note


def _restore_split_advice(stuck: list[str], wanted: list[str]) -> str:
    """The advice to add when a restore is refused for some of its original folders and others
    are fine (QA r2 on #714): `dest_folder` puts every item of a call in that one folder, so
    the plain retry with it would move the fine ones out of their own folders too."""
    if not set(wanted) - set(stuck):
        return ""
    return (
        " dest_folder puts every item of a call in that one folder, so restore the items from "
        "other folders in a call of their own first: those go back where they were."
    )


async def _recreate_missing_folders(
    client: DsmClient, folders: list[str]
) -> tuple[list[str], list[str]]:
    """Create the inferred restore destinations that no longer exist; return them, and every
    folder the call made, the missing parents ``force_parent`` created along the way too.

    A file restored out of a folder that was deleted with it has no original folder to
    go back to, and DSM refuses that move with 1002 "Destination error" (DSM 7.1 and
    7.3.2, #333). The spec always said a missing parent is re-created; this does it,
    deepest first, since ``force_parent`` creates the folders above it. The parents are
    looked up with the destinations, so a parent that was already there isn't counted as
    made (QA round 1 on #623: its overwrite note was dropped).
    """
    wanted = sorted(set(folders))
    parents = sorted(
        {
            "/".join(path.split("/")[:i])
            for path in wanted
            for i in range(3, path.count("/") + 1)  # below the share: /<share>/a, ...
        }
        - set(wanted)
    )
    try:
        # As sent: the checks below match against these paths, however DSM spells its entries
        # (pre-QA r4 on #714).
        found = await find_missing_paths(client, wanted + parents, as_sent=True)
    except SynologyError as e:
        synology_error_response("Restore files", e)
    # An original folder under a file is found first, so either refusal's advice knows every
    # folder that can't take its items back (pre-QA r5 on #714).
    try:
        under = await files_above(client, found)
    except SynologyError as e:
        synology_error_response("Restore files", e)
    blocked = [path for path in wanted if path in under]
    texts = [under_file_text(path, under[path]) for path in blocked]
    # A destination this account can't use is refused before anything moves: found only at its
    # item's turn, it came after earlier items were restored (#482).
    # 105 or 407, as every getinfo reader takes them (pre-QA r3 on #716).
    denied = [path for path, code in found if code in NO_PERMISSION_CODES and path in wanted]
    if denied:
        error_response(
            ErrorCode.PERMISSION_DENIED,
            # One a line when two or more (#693). The folders under a file are named too, as the
            # advice counts them as stuck (QA r3 on #714).
            then(
                then(
                    f"Restore files refused: no permission to use the original folder "
                    f"{shown(denied[0])}."
                    if len(denied) == 1
                    else path_list(
                        "Restore files refused: no permission to use the original folders",
                        [shown(p) for p in denied],
                    ),
                    path_list("Under a file too", texts) if texts else "",
                ),
                "Nothing was restored.",
            ),
            retryable=False,
            param="dest_folder",
            value=denied[0],
            suggestion=(
                "Restore them to a folder this DSM account can write to (dest_folder), or have "
                "the folder's permissions changed in DSM."
                # Permissions can't help a folder under a file (pre-QA r6 on #714).
                + (
                    " Changing permissions won't help the folders under a file: restore their "
                    "items with dest_folder."
                    if blocked
                    else ""
                )
                + _restore_split_advice(denied + blocked, wanted)
            ),
        )
    # An original folder under a file is refused before anything moves too: found only at its
    # item's turn, it came after earlier items were restored (QA r1 on #714).
    if blocked:
        error_response(
            ErrorCode.NOT_FOUND,
            # One a line when two or more (#693).
            f"Restore files refused: the original folder {texts[0]}. Nothing was restored."
            if len(texts) == 1
            else then(
                path_list("Restore files refused: original folders under a file", texts),
                "Nothing was restored.",
            ),
            retryable=False,
            param="dest_folder",  # as the 407 refusal above: where it would restore to
            value=blocked[0],
            suggestion=RESTORE_UNDER_FILE_ADVICE + _restore_split_advice(blocked, wanted),
        )
    gone = {path for path, code in found if code == 408}
    missing = [path for path in wanted if path in gone]
    created: list[str] = []
    for path in sorted(missing, key=lambda p: p.count("/"), reverse=True):
        if any(done.startswith(path + "/") for done in created):
            continue  # made already, as a parent of a deeper one
        parent, _, name = path.rpartition("/")
        try:
            await client.request(
                "SYNO.FileStation.CreateFolder",
                "create",
                params={
                    "folder_path": parent or "/",
                    "name": dsm_str(name),
                    "force_parent": "true",
                },
            )
        except (httpx.TransportError, SynologyError) as e:
            # The folders made before this one stay on the NAS, empty: say which (#725).
            made = _made_with_parents(created, gone)
            # Its own missing parents, original folders too: force_parent may have made them.
            above = [p for p in sorted(gone) if path.startswith(p + "/") and p not in made]
            raise _recreate_failed(e, path, above, made) from None
        created.append(path)
    made = _made_with_parents(created, gone)
    # An original folder above a deeper one is made by force_parent, not its own request, and is
    # restored into all the same (pre-QA r2 on #725: the note and `fresh` left it out).
    return [path for path in made if path in wanted], made


def _made_with_parents(created: list[str], gone: set[str]) -> list[str]:
    """The folders re-created, with every missing folder above one that ``force_parent`` made
    along the way: a parent, or an original folder above a deeper one (pre-QA r2 on #725)."""
    return sorted(
        set(created) | {p for p in gone if any(path.startswith(p + "/") for path in created)}
    )


def _recreate_failed(
    e: httpx.TransportError | SynologyError, path: str, above: list[str], made: list[str]
) -> ToolError:
    """The error for a restore whose re-creation of the original folder ``path`` failed (#725):
    the cause, whether ``path`` and its missing parents ``above`` may exist now (a request DSM
    didn't answer may have made them; one that never connected sent nothing, #222), the folders
    re-created before it, which stay, and that nothing was restored. A retry is safe: it checks
    the folders again and re-creates only what's still missing, so that's the advice, not a
    check first (pre-QA r1 on #725)."""
    # Sent with no DSM answer: the folder may exist now. A connection never made sent nothing,
    # and a 4xx status is a refusal before DSM acted (a proxy's 403; QA r1 on #745: it was
    # called both unanswered and not retryable); a 5xx is the stall a proxy reports (#282).
    lost = (
        isinstance(e, (httpx.TransportError, DsmReplyError))
        or (isinstance(e, DsmHttpError) and e.status >= 500)
    ) and not (isinstance(e, httpx.TransportError) and never_sent(e))
    try:
        if isinstance(e, httpx.TransportError):
            connected = lost
            error_response(
                ErrorCode.TIMEOUT
                if isinstance(e, httpx.TimeoutException)
                else ErrorCode.UNAVAILABLE,
                (
                    f"Restore files failed: DSM didn't answer while re-creating the original "
                    f"folder {shown_beside(path, ' (')} ({describe_transport_error(e)})"
                    if connected
                    else f"Restore files failed: couldn't connect to DSM to re-create the "
                    f"original folder {shown_beside(path, ' (')} ({describe_transport_error(e)})"
                ),
                retryable=True,
                suggestion=(
                    _RERUN_IS_SAFE
                    if connected
                    else "Check that the NAS is reachable, then try again."
                ),
            )
        # Running it again is safe (below), not "check first" (#452).
        e.may_have_applied = False
        synology_error_response("Restore files", e)
    except ToolError as error:
        body = json.loads(str(error))
    details = body["error"]
    message = sentence(str(details["message"]))
    if lost:
        maybe = sorted([*above, path])
        message = then(
            message,
            # Guarded like the refusal's marker (QA r1 on #745: a folder named
            # `Decoy may have been re-created. Real` read as two).
            f"{shown_beside(path, ' may have been re-created')} may have been re-created."
            if len(maybe) == 1
            else path_list("May have been re-created", [shown(p) for p in maybe]),
        )
    elif not isinstance(e, httpx.TransportError):
        # DSM's refusal names no folder, nor does a proxy's 4xx. The path isn't last in the
        # sentence: a name ending in `.` would read as another path before its period (#736).
        message = then(message, f"Re-creating {shown_beside(path, ' failed')} failed.")
    if made:
        message = then(
            message, path_list("Already re-created before this failure", [shown(p) for p in made])
        )
    details["message"] = then(message, "Nothing was restored.")
    if lost and _RERUN_IS_SAFE not in str(details.get("suggestion") or ""):
        _add_advice(details, _RERUN_IS_SAFE)
    return rewrapped_error(body)


_RERUN_IS_SAFE = "Running it again is safe: it re-creates only the original folders still missing."
