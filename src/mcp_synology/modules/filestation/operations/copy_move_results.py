"""What a copy, move or restore did: each task's result, and the call's summary."""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Any

from mcp_synology.core.display import escaped_repr, shown, shown_beside
from mcp_synology.core.errors import error_from_code
from mcp_synology.core.formatting import (
    error_response,
    format_size,
    format_status,
    path_list,
    rewrapped_error,
    sentence,
    then,
)
from mcp_synology.modules.filestation.helpers import name_key, paths_isdir
from mcp_synology.modules.filestation.operations.wording import (
    _PAST_TENSE,
    _already_done,
    _code_text,
    _partial_note,
)
from mcp_synology.modules.filestation.tasks.replies import SKIP_CAUTION, where_it_went

if TYPE_CHECKING:
    import asyncio
    from collections.abc import Mapping, Sequence

    from mcp.server.mcpserver.exceptions import ToolError

    from mcp_synology.core.client import DsmClient

logger = logging.getLogger(__name__)


def _copy_move_result(
    status: dict[str, Any],
    path: str,
    operation: str,
    done: list[str] | None = None,
    *,
    dest: str | None = None,
    skipped_so_far: list[str] | None = None,
    dest_of: dict[str, str] | None = None,
    landed: list[str] | None = None,
) -> tuple[int, bool]:
    """``(processed bytes, skipped)`` from a finished CopyMove status; ToolError on failure."""
    if "error" in status:
        err = status["error"]
        err_code = err.get("code", 0) if isinstance(err, dict) else err
        err_path = status.get("path") or path
        mapped = error_from_code(err_code, "SYNO.FileStation.CopyMove")
        error_response(
            mapped.error_code,
            then(
                then(
                    f"{operation} files failed: {_code_text(err_code)} on path: "
                    f"{shown(str(err_path))}.",
                    _partial_note(status, [(err_path, err_code)], operation, path, dest),
                ),
                _already_done(
                    operation,
                    done,
                    skipped_so_far,
                    dest_of=dest_of,
                    dest=dest,
                    failing=path,
                    landed=landed,
                ),
            ),
            retryable=mapped.retryable,
            suggestion=(
                mapped.suggestion
                or "Check that source paths exist and you have permission to access them."
            ),
        )

    errors = status.get("errors")
    if isinstance(errors, list) and errors:
        # A missing source finishes without an `error` key: DSM lists it under `errors`
        # instead ({"code": 408, "path": ...}; DSM 7.1 and 7.2.2). Same class as #162.
        failed = [
            (str(e.get("path") or path), int(e.get("code", 0)))
            for e in errors
            if isinstance(e, dict)
        ]
        mapped = error_from_code(failed[0][1] if failed else 0, "SYNO.FileStation.CopyMove")
        error_response(
            mapped.error_code,
            then(
                then(
                    # One a line when two or more failed (#693).
                    path_list(
                        f"{operation} files failed",
                        [f"{shown_beside(p, ' (')} ({_code_text(code)})" for p, code in failed],
                    ),
                    _partial_note(status, failed, operation, path, dest),
                ),
                _already_done(
                    operation,
                    done,
                    skipped_so_far,
                    dest_of=dest_of,
                    dest=dest,
                    failing=path,
                    landed=landed,
                ),
            ),
            retryable=mapped.retryable,
            param="paths",
            value=path,
            suggestion=(
                mapped.suggestion
                or "Check that source paths exist and you have permission to access them."
            ),
        )

    size = status.get("processed_size", 0)
    # With overwrite=false DSM skips items that already exist at the destination and
    # says so only here: {"status": "none"} = nothing skipped, {"status": "all"} = at
    # least one item skipped (a whole file, or some of a folder's children); null with
    # overwrite=true. Same on DSM 7.1, 7.2.2, 7.3.2 and 7.4.1 (#171; vdsm).
    skip = status.get("skipstatus")
    skip_value = (skip.get("status") or "unseen") if isinstance(skip, dict) else skip
    if skip is not None:
        logger.debug("CopyMove skipstatus for %s: %r", path, skip)
    # Anything but "none"/absent counts as skipped: the safe direction for an unseen shape.
    skipped = skip_value not in (None, "", "none")
    return (int(size) if isinstance(size, int | float) else 0), skipped


async def _skip_report(
    client: DsmClient,
    verb: str,
    dest: str,
    normalized: list[str],
    ok: list[str],
    skipped_paths: list[str],
    remove_src: bool,
    earlier: Sequence[str] = (),
    *,
    probe: bool = True,
) -> list[str]:
    """Lines for a copy/move/restore result where DSM skipped something (#171, #189).

    DSM's ``skipstatus`` says only that something was skipped for a source: all of a file,
    or some of a folder's children (the rest still went through). So each skipped source's
    type is looked up: a file was skipped, a folder had items skipped. A source whose type
    can't be read keeps the hedged "in whole or in part" wording. ``earlier``: other sources of the
    same call at this destination, landed or skipped, when a hand-off or a restore to several
    places split it up.
    """
    try:
        # Out of time (`bounded_summary`), the kinds aren't read: the hedged wording, as for a
        # lookup DSM didn't answer.
        kinds = await paths_isdir(client, skipped_paths) if probe else {}
    except Exception as e:
        # The copy already happened; report it with the hedged wording, never as an error,
        # whatever the lookup met: right after a large task, DSM may not answer at all (#588).
        logger.warning(
            "Couldn't read the type of skipped sources %s: %s (DSM code %s)",
            skipped_paths,
            type(e).__name__,
            getattr(e, "code", None),
        )
        logger.debug("The skip lookup's error", exc_info=True)
        kinds = {}
    files = [p for p in skipped_paths if kinds.get(p) is False]
    folders = [p for p in skipped_paths if kinds.get(p) is True]
    unknown = [p for p in skipped_paths if p not in kinds]
    done = verb.lower()

    # What this call itself put at the destination, which `overwrite=true` would replace (#580).
    # Compared as `refuse_same_names` does; a skipped folder's other items landed too.
    landed: dict[str, str] = {}
    own: dict[str, str] = {}
    for p in earlier:
        landed.setdefault(name_key(p), p)
    for p in normalized:
        name = name_key(p)
        if p in skipped_paths and name in landed:
            own[p] = landed[name]
        if p not in skipped_paths or kinds.get(p) is not False:
            landed.setdefault(name, p)

    parts = []
    if files:
        parts.append(f"{len(files):,} skipped")
    if folders:
        parts.append(f"{len(folders):,} folder{'s' if len(folders) > 1 else ''} with items skipped")
    if unknown:
        parts.append(f"{len(unknown):,} skipped in whole or in part")
    # "In full" only when a folder may have been partly done: "0 of 1" alone would claim
    # nothing went through (QA R1 on #175).
    in_full = " in full" if folders or unknown else ""
    lines = [
        format_status(
            f"{verb} {len(ok):,} of {len(normalized):,} item(s){in_full} to {shown(dest)}/; "
            f"{', '.join(parts)} (that name is already at the destination, overwrite=false):",
            success=False,
        )
    ]

    def entry(p: str, folder: bool = False) -> str:
        # A skipped folder's leftovers are its own children; a file stays in its parent.
        src_dir = p if folder else "/".join(p.split("/")[:-1]) or ""
        where = f" (skipped items are still in {shown(src_dir)}/)"
        if p in unknown:
            where = " (skipped items are still at this path or under it)"
        # Before its " (skipped items …)" note, a `+` join the AST guard can't see (QA r1 on #717).
        return f"  {shown_beside(p, ' (')}" + (where if remove_src else "")

    if ok:
        lines.append(f"{verb}:")
        lines.extend(f"  {shown(p.split('/')[-1])}" for p in ok)
    if files:
        lines.append("Skipped:")
        lines.extend(entry(p) for p in files)
    if folders:
        # DSM doesn't say whether anything in the folder was left to copy, so don't claim it was.
        lines.append(
            f"Folders with items skipped (anything not already at the destination was {done}):"
        )
        lines.extend(entry(p, folder=True) for p in folders)
    if unknown:
        lines.append("Skipped in whole or in part:")
        lines.extend(entry(p) for p in unknown)
        lines.append(
            f"For a skipped folder, the parts not already at the destination were still {done}."
        )
    if own:
        lines.append(
            "Don't retry these with overwrite=true unless the user asked to replace that item: "
            "what's there may "
            "be what this call just put there, and it would be replaced, possibly with no copy in "
            "the recycle bin. Send them to another folder, or rename them first:"
        )
        lines.extend(
            f"  {escaped_repr(p)} (this call's {escaped_repr(first)} went first)"
            for p, first in own.items()
        )
    if not own:
        lines.append(f"Pass overwrite=true to replace them, {SKIP_CAUTION}")
    elif len(own) < len(skipped_paths):
        lines.append(f"For the others, pass overwrite=true to replace them, {SKIP_CAUTION}")
    return lines


def _with_replaced_note(
    error: ToolError,
    operation: str,
    done: list[str],
    replaced: dict[str, str],
    went: dict[str, str],
    dest: str,
) -> ToolError:
    """``error`` with what the items already done met at the destination (#620), for a call
    that failed after them; unchanged when nothing is to be said."""

    def of(kind: str) -> list[str]:
        # A name holding ", " is quoted by shown(), so a list can't read it as two (QA round 1
        # on #623, #685).
        return [where_it_went(q, went, dest) for q in done if replaced.get(q) == kind]

    files, folders = of(_REPLACED_FILE), of(_MERGED)
    other, unchecked = of(_FILE_THERE) + of(_FOLDER_THERE), of(_UNCHECKED)
    if not (files or folders or other or unchecked):
        return error
    try:
        body = json.loads(str(error))
        message = body["error"]["message"]
    except (ValueError, KeyError, TypeError):
        return error
    past = _PAST_TENSE.get(operation, "processed")
    # One list per kind, each one a line when two or more (#693), after the list of what was
    # done, which they're part of.
    added = ""
    for heading, names in (
        ("Of those, these replaced what was already there", files),
        (
            "Of those, these merged into the folder(s) already there, replacing files with the "
            "same names",
            folders,
        ),
        (
            "Of those, these met an item of the other kind (a file or a folder) under the same "
            "name, and what DSM did with it isn't known",
            other,
        ),
        ("Of those, these couldn't be checked for what was already there", unchecked),
    ):
        if names:
            added = then(added, path_list(heading, names))
    if files or folders:
        added = then(added, "A file replaced this way may not be in the recycle bin.")
    # Right after the list of what was done, which this call wrote (_already_done), so a
    # name holding "Not started: " can't move it (pre-QA r6 on #623); otherwise at the end.
    anchor = path_list(
        f"Already {past} before this failure", [where_it_went(q, went, dest) for q in done]
    )
    at = message.rfind(anchor)
    if at >= 0:
        end = at + len(anchor)
        body["error"]["message"] = then(message[:end], added) + message[end:]
    else:
        body["error"]["message"] = then(sentence(message), added)
    return rewrapped_error(body)


# What a source's name met at the destination (#620): a file it replaced (`file`), a folder it
# merged into (`folder`), something of the other kind (`file-there`, `folder-there`: what DSM
# did with it isn't captured), or a lookup that failed (`unchecked`).
_REPLACED_FILE, _MERGED, _FILE_THERE, _FOLDER_THERE, _UNCHECKED = (
    "file",
    "folder",
    "file-there",
    "folder-there",
    "unchecked",
)


async def _replaced(
    lookups: Mapping[str, asyncio.Future[dict[str, bool]]], targets: dict[str, str]
) -> dict[str, str]:
    """What each source's name met at the destination (#620), by source; a name with nothing
    there is left out."""
    found: dict[str, str] = {}
    for q, future in lookups.items():
        try:
            kinds = await future
        except Exception as e:  # noqa: BLE001 - never fail the copy over a reply note
            logger.debug("Couldn't check the destination for %s: %s", targets[q], e)
            found[q] = _UNCHECKED
            continue
        there = kinds.get(targets[q])
        if there is None:
            continue
        source_is_dir = kinds.get(q)
        if there:
            found[q] = _MERGED if source_is_dir is True else _FOLDER_THERE
        else:
            found[q] = _REPLACED_FILE if source_is_dir is False else _FILE_THERE
    return found


async def _copy_move_summary(
    client: DsmClient,
    normalized: list[str],
    dest: str,
    remove_src: bool,
    total_processed: int,
    skipped_paths: list[str],
    *,
    only_named_sources_removed: bool = False,
    earlier: Sequence[str] = (),
    replaced: dict[str, str] | None = None,
    probe: bool = True,
) -> str:
    """The result text of a finished copy or move (a restore rewords it, ``_as_restore``).
    ``replaced``: sources whose name was already at the destination (with overwrite), and
    whether that was a folder (#620). ``probe``: False when the call's wait is over, so a
    skipped source's kind isn't read (`bounded_summary`)."""
    verb = "Copied" if not remove_src else "Moved"
    ok = [p for p in normalized if p not in skipped_paths]

    def name(p: str) -> str:
        return p.split("/")[-1]

    if not skipped_paths:
        lines = [format_status(f"{verb} {len(normalized):,} item(s) to {shown(dest)}/:")]
        lines.extend(f"  {shown(name(p))}" for p in normalized)
    else:
        lines = await _skip_report(
            client, verb, dest, normalized, ok, skipped_paths, remove_src, earlier, probe=probe
        )

    met = {p: kind for p, kind in (replaced or {}).items() if p in ok}

    def listed(heading: str, kinds: tuple[str, ...]) -> bool:
        # One name a line, as the copied block lists them: a name holding ", " can't be read
        # as two (QA round 1 on #623); shown() makes padding visible.
        names = [shown(name(p)) for p, kind in met.items() if kind in kinds]
        if names:
            lines.append(f"\n{heading}")
            lines.extend(f"  {n}" for n in names)
        return bool(names)

    replaced_any = listed("Replaced what was already there:", (_REPLACED_FILE,))
    merged_any = listed(
        "Merged into the folder(s) already there, replacing files with the same names:",
        (_MERGED,),
    )
    listed(
        "Already there as the other kind (a file for a folder, or a folder for a file); what "
        "DSM did with it isn't known:",
        (_FILE_THERE, _FOLDER_THERE),
    )
    listed("Couldn't check whether anything was already there for:", (_UNCHECKED,))
    if replaced_any or merged_any:
        # As the tools' descriptions warn: vdsm's /home kept no copy (pre-QA r3 on #623).
        lines.append("A file replaced this way may not be in the recycle bin.")

    if total_processed > 0:
        lines.append(f"\nTotal size: {format_size(total_processed)}")

    # With a skip, or from a restore to several places or file_task's final result, whose other
    # sources may still be in that folder, it names what went instead (#585).
    if remove_src and not skipped_paths and not only_named_sources_removed:
        src_dirs = sorted({"/".join(p.split("/")[:-1]) for p in normalized})
        lines.extend(f"\nSource files have been removed from {shown(d)}/." for d in src_dirs)
    elif remove_src:
        by_dir: dict[str, list[str]] = {}
        for p in ok:
            by_dir.setdefault("/".join(p.split("/")[:-1]), []).append(name(p))
        # One a line when two or more (#693).
        lines.extend(
            "\n" + path_list(f"Moved sources removed from {shown(d)}/", [shown(n) for n in names])
            for d, names in sorted(by_dir.items())
        )

    return "\n".join(lines)
