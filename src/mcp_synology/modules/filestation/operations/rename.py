"""``rename``."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, NoReturn

from mcp_synology.core.display import shown
from mcp_synology.core.dsm_values import dsm_str
from mcp_synology.core.errors import ErrorCode, SynologyError
from mcp_synology.core.formatting import error_response, format_status, synology_error_response
from mcp_synology.core.nas_paths import _is_dot, normalize_path, refuse_bad_name
from mcp_synology.modules.filestation.helpers import (
    diagnose_under_file,
    missing_paths_suggestion,
    path_exists,
    under_file_text,
)
from mcp_synology.modules.filestation.operations.refusals import _refuse_busy_path
from mcp_synology.modules.filestation.tasks.running import tasks_for_landing_check

if TYPE_CHECKING:
    from mcp_synology.core.client import DsmClient
    from mcp_synology.modules.filestation.paths import ResolvedPath

logger = logging.getLogger(__name__)


async def _explain_rename_1200(
    client: DsmClient, path: str, original: str, new_name: str, cause: int | None = None
) -> None:
    """Say which of DSM's two causes a rename's 1200 was, when DSM or getinfo can tell (#188).

    DSM answers 1200 both for a source that doesn't exist and for a name already taken in
    that folder (vdsm DSM 7.1, 7.2.2, 7.3.2 and 7.4.1). For a taken name it says so: 414
    in the reply's `errors` (``cause``, #749), `already_exists` with no lookup. Otherwise a
    source getinfo reports missing (408) is `not_found`; when getinfo shows both the source
    and the new path exist, `already_exists` (rename never replaces, #183). Anything else,
    including a failed check, returns, and the caller reports the 1200 with its table
    message.
    """
    parent, _, name = path.rpartition("/")
    target = f"{parent}/{new_name}"
    # The new path can't stand for a taken name when it's the source itself (its own
    # name), or when the source is a share root (no parent folder to look in; `rename`
    # refuses one before sending it since #479, so this is a defensive guard). `rename`
    # refuses "." and ".." before getting here (#449).
    can_be_taken = bool(parent) and new_name != name
    if cause == 414 and can_be_taken:
        _rename_taken(target, new_name)
    try:
        source = await path_exists(client, path)
        taken = source is True and can_be_taken and await path_exists(client, target) is True
    except Exception:
        # Only a diagnostic: whatever it hits, DSM's own 1200 is still the answer.
        logger.warning("Couldn't check why DSM refused to rename %s (1200)", path, exc_info=True)
        return
    # getinfo's 401 entry, no answer either way: a path under a file (vdsm 7.1, #702).
    blocker = await diagnose_under_file(client, path) if source is None else None
    if blocker:
        error_response(
            ErrorCode.NOT_FOUND,
            f"Rename failed (DSM error 1200): {under_file_text(path, blocker)}.",
            retryable=False,
            param="path",
            value=original,
            suggestion=missing_paths_suggestion([(path, 408)]),
        )
    if source is False:
        error_response(
            ErrorCode.NOT_FOUND,
            f"Rename failed (DSM error 1200): {shown(path)} doesn't exist on the NAS.",
            retryable=False,
            param="path",
            value=original,
            suggestion=missing_paths_suggestion([(path, 408)]),
        )
    if taken:
        _rename_taken(target, new_name)


def _rename_taken(target: str, new_name: str) -> NoReturn:
    """The refusal of a rename onto a name already taken in its folder (#183, #188)."""
    error_response(
        ErrorCode.ALREADY_EXISTS,
        f"Rename failed (DSM error 1200): {shown(target)} already exists. Rename doesn't "
        "replace an existing file or folder.",
        retryable=False,
        param="new_name",
        value=new_name,
        suggestion="Pick another name, or move or delete the existing one first.",
    )


async def rename(
    client: DsmClient,
    *,
    path: ResolvedPath,
    new_name: str,
) -> str:
    """Rename a file or folder (``path`` checked by `resolve_paths`, #510)."""
    normalized = normalize_path(path)

    # new_name is just a name: not a path, nor `.` or `..`, as #449 refuses in paths
    relocates = "/" in new_name or _is_dot(new_name)
    refuse_bad_name(
        "Rename",
        new_name,
        "new_name",
        "Use move_files to relocate files to a different directory."
        if relocates
        else "Pass the new name only, e.g. Severance.",
        parent=normalized.rsplit("/", 1)[0] or "/",
    )
    # Not what a running copy, move or restore is still writing, nor a running move's or
    # restore's source (#861, #658).
    _, tasks = await tasks_for_landing_check(client)
    _refuse_busy_path(client, tasks, "Rename", [normalized], "path")

    try:
        data = await client.request(
            "SYNO.FileStation.Rename",
            "rename",
            params={
                "path": normalized,
                "name": dsm_str(new_name),
            },
        )
    except SynologyError as e:
        if e.code == 1200:
            await _explain_rename_1200(client, normalized, path, new_name, e.cause)
            if e.cause == 414 and e.error_code == ErrorCode.ALREADY_EXISTS:
                # Its own name, or a share root: never called taken (#188). The cause's
                # `already_exists` (#752) would send a model to its help, which says to
                # delete the existing target: here, the item itself (pre-QA r1 on #752).
                e.error_code = ErrorCode.FILESTATION_ERROR
        synology_error_response("Rename", e)

    files = data.get("files", [])
    if files:
        new_path = files[0].get("path", "")
        # Quoted when padding or a hidden character wouldn't show (#519, #688).
        return format_status(f"Renamed:\n  {shown(normalized)} \u2192 {shown(new_path)}")

    return format_status(f"Renamed {shown(normalized)} to {shown(new_name)}")
