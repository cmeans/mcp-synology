"""File Station search tool: search_files."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import anyio

from mcp_synology.core.deadline import REQUEST_WAIT
from mcp_synology.core.display import shown, shown_beside
from mcp_synology.core.dsm_values import dsm_str
from mcp_synology.core.errors import ErrorCode, SynologyError
from mcp_synology.core.formatting import (
    error_response,
    format_size,
    format_table,
    format_timestamp,
    synology_error_response,
)
from mcp_synology.core.nas_paths import BIN_IS, bin_index, normalize_path
from mcp_synology.core.sizes import parse_human_size
from mcp_synology.core.task_start import start_task
from mcp_synology.modules.filestation.helpers import (
    doesnt_exist_text,
    file_type_icon,
    folder_kind,
    matches_pattern,
    missing_paths_suggestion,
    parse_mtime,
    task_request,
)

if TYPE_CHECKING:
    from mcp_synology.core.client import DsmClient
    from mcp_synology.modules.filestation.helpers import FolderKind
    from mcp_synology.modules.filestation.paths import ResolvedPath


async def _cleanup_search_task(
    client: DsmClient, taskid: str, version: int, logger: logging.Logger
) -> None:
    """Stop and clean a search task. Logs warnings on failure instead of silently suppressing.
    Each request is cut off at ``REQUEST_WAIT``: it's shielded, so a NAS that doesn't answer
    would hold a canceled call open."""
    for method in ("stop", "clean"):
        try:
            with anyio.fail_after(REQUEST_WAIT):
                await task_request(
                    client, "SYNO.FileStation.Search", method, taskid, version=version
                )
        except SynologyError as e:
            logger.warning("Search task cleanup (%s) failed for %s: %s", method, taskid, e)
        except Exception:
            logger.warning("Search task cleanup (%s) failed for %s", method, taskid, exc_info=True)


def _refuse_unsearchable(kind: FolderKind | None, normalized: str, folder_path: str) -> None:
    """Refuse a folder `folder_kind` found missing, unreadable or a file (#517, #703); None
    (the check couldn't tell) and a folder pass."""
    if kind is not None and kind.kind == "missing":
        # A path under a file names the file, so the model needn't look for it (pre-QA r1).
        error_response(
            ErrorCode.NOT_FOUND,
            f"Search files failed: {doesnt_exist_text(normalized, kind.under_file)}.",
            retryable=False,
            param="folder_path",
            value=folder_path,
            suggestion=missing_paths_suggestion([(normalized, 408)]),
        )
    if kind is not None and kind.kind == "denied":
        # DSM answers an ACL-denied folder with 600 and a POSIX-denied one with a task it then
        # loses, which read as retryable (#703); get_dir_size refuses them the same way (#336).
        error_response(
            ErrorCode.PERMISSION_DENIED,
            f"Search files failed: no permission to read {shown(normalized)} on the NAS.",
            retryable=False,
            param="folder_path",
            value=folder_path,
            suggestion="Check the DSM user's permissions for that folder, or search one this "
            "account can read.",
        )
    if kind is not None and kind.kind == "file":
        error_response(
            ErrorCode.INVALID_PARAMETER,
            f"Search files failed: {shown(normalized)} is a file, not a folder.",
            retryable=False,
            param="folder_path",
            value=folder_path,
            suggestion="search_files searches inside a folder: pass the folder that holds the "
            "file, or use get_file_info for the file itself.",
        )


def _refuse_a_bin(normalized: str, folder_path: str) -> None:
    """Refuse a recycle bin, or a folder in one, before searching (#892, pre-QA r4).

    DSM's search doesn't search a bin: a real NAS (DSM 7.1.1) answers 600 after about 5 s,
    admin too, and vdsm DSM 7.1-7.4.1 answer 0 results for a bin holding the file searched
    for (`/home/#recycle` as its user, `/homes/<user>/#recycle` as admin); only a folder in
    the bin was searched there. `list_recycle_bin` with a pattern searches a bin, subfolders
    included; another user's home bin isn't its to list (`whole_bin_words`).
    """
    parts = normalized.split("/")[1:]
    at = bin_index(parts)
    if at is None:
        return
    if at == 2:
        user = parts[1]
        suggestion = (
            f"Browse it with list_files, one folder at a time; {user} can search their own bin "
            "with list_recycle_bin, share='home' and a pattern."
        )
    else:
        suggestion = (
            f"Use list_recycle_bin with share={parts[0]!r} and a pattern: it searches the bin, "
            "subfolders included."
        )
    error_response(
        ErrorCode.NOT_SUPPORTED,
        f"Search files refused: {shown(normalized)} is in a recycle bin, and search_files "
        "doesn't search bins: DSM's search finds nothing at a bin's top, or fails. Nothing "
        "was searched.",
        retryable=False,
        param="folder_path",
        value=folder_path,
        suggestion=f"{suggestion} {BIN_IS}",
    )


# DSM's code when its search can't open the folder (#892), and also its answer every time for
# a search with nothing to match on (#306) and, on a real NAS, for a recycle bin (pre-QA r4).
_FOLDER_REFUSED = 600
# Each such search costs DSM's ~5 s wait for its first `list` (vdsm DSM 7.1), so a second one
# starts only with at least this much of the call's wait left.
_RETRY_MIN_LEFT = 15.0
_BUSY_SUGGESTION = (
    "This can happen when the NAS is busy: try the search again in a minute, or browse the "
    "folder with list_files."
)


@dataclass
class _Attempt:
    """One search task's run: what its last good `list` returned, and how it ended."""

    files: list[dict[str, Any]] = field(default_factory=list)
    total: int | None = None
    finished: bool = False
    lost: bool = False
    error: SynologyError | None = None


async def _run_search(
    client: DsmClient,
    start_params: dict[str, Any],
    version: int,
    *,
    limit: int,
    wait: float,
    poll_interval: float,
    logger: logging.Logger,
) -> _Attempt:
    """Start one search task, poll it for up to ``wait`` seconds, then stop and clean it.

    A real `list` reply carries `total` and `files`; a bare {"finished": true} is DSM's reply
    for a task it doesn't know (#121), so it's a lost task, never "0 results". A DSM error on
    `list` ends the polling and comes back in ``error``, and so does a 600 on `start` (no task
    then); any other DSM error on `start` is reported at once."""

    async def stop(started: dict[str, Any]) -> None:
        if started.get("taskid"):
            await _cleanup_search_task(client, started["taskid"], version, logger)

    try:
        start_data = await start_task(
            client.request(
                "SYNO.FileStation.Search", "start", version=version, params=start_params
            ),
            stop,
            what="SYNO.FileStation.Search start",
        )
    except SynologyError as e:
        if e.code == _FOLDER_REFUSED:
            return _Attempt(error=e)
        synology_error_response("Search files", e)
    taskid = start_data.get("taskid", "")

    run = _Attempt()
    began = time.monotonic()
    try:
        while (time.monotonic() - began) < wait:
            try:
                list_data = await task_request(
                    client,
                    "SYNO.FileStation.Search",
                    "list",
                    taskid,
                    version=version,
                    params={
                        "additional": '["size","time"]',  # what the table shows (#149)
                        "limit": str(limit),
                        "offset": "0",
                    },
                )
            except SynologyError as e:
                run.error = e
                break

            if "total" not in list_data and "files" not in list_data:
                run.lost = True
                break
            run.files = list_data.get("files", [])
            run.total = list_data.get("total")
            run.finished = list_data.get("finished", False)
            if run.finished:
                break

            await asyncio.sleep(poll_interval)
    finally:
        # Always clean up the task to avoid orphaned processes on the NAS.
        # Orphaned search tasks consume CPU indefinitely. Shielded: the MCP SDK cancels a
        # call through a level-triggered anyio scope, which would cancel the stop and clean
        # requests again at their first await and leave the task running (as polling.py
        # shields a Delete or CopyMove stop).
        with anyio.CancelScope(shield=True):
            await _cleanup_search_task(client, taskid, version, logger)
    return run


async def search_files(
    client: DsmClient,
    *,
    folder_path: ResolvedPath,
    pattern: str | None = None,
    extension: str | None = None,
    filetype: str = "all",
    size_from: str | int | None = None,
    size_to: str | int | None = None,
    mtime_from: str | None = None,
    mtime_to: str | None = None,
    exclude_pattern: str | None = None,
    recursive: bool = True,
    limit: int = 500,
    file_type_indicator: str = "emoji",
    timeout: float = 120.0,
    poll_interval: float = 1.0,
) -> str:
    """Search for files by name, type, size, or modification date."""
    logger = logging.getLogger(__name__)

    normalized = normalize_path(folder_path)

    # Pin to version 2 — v3 uses JSON request format with different parameter encoding
    # that causes silent failures (same issue as CopyMove/Delete).
    search_version = client.apis.negotiate_version("SYNO.FileStation.Search", max_version=2)
    logger.debug("Using Search API v%d", search_version)

    _refuse_a_bin(normalized, folder_path)

    # The folder first (#517): DSM answers a search of a missing folder with 600 "Search folder
    # access denied" (vdsm DSM 7.1: `start` succeeds, then each `list` answers 600 after about
    # 5 s), a padded missing one and a file with a task it then loses, so a model would
    # retry or read an empty answer. A check that can't tell leaves DSM's answer.
    try:
        kind = await folder_kind(client, normalized)
    except SynologyError as e:  # a proxy's error status, a reply that isn't DSM's, a refused
        # re-login (#448): named for search_files, not the server's fallback label (QA r1 on
        # #718)
        synology_error_response("Search files", e)
    _refuse_unsearchable(kind, normalized, folder_path)

    # Start search
    start_params: dict[str, Any] = {
        "folder_path": normalized,
        "recursive": str(recursive).lower(),
    }
    if pattern:
        if pattern.startswith("*.") and "." not in pattern[2:]:
            # Pure extension pattern like "*.mkv" — use DSM's extension filter
            if not extension:
                extension = pattern[2:]
        else:
            # DSM Search uses glob matching on filenames. Wrap with wildcards
            # so a keyword like "Bambu" matches "Bambu Studio" (i.e., *Bambu*).
            search_pattern = pattern
            if "*" not in pattern and "?" not in pattern:
                search_pattern = f"*{pattern}*"
            start_params["pattern"] = dsm_str(search_pattern)
    if extension:
        start_params["extension"] = dsm_str(extension)
    # Always pass filetype — DSM defaults to "file" if omitted, which
    # excludes directories from results.
    start_params["filetype"] = filetype
    if size_from is not None:
        start_params["size_from"] = str(parse_human_size(size_from))
    if size_to is not None:
        start_params["size_to"] = str(parse_human_size(size_to))
    if mtime_from:
        start_params["mtime_from"] = str(parse_mtime(mtime_from))
    if mtime_to:
        start_params["mtime_to"] = str(parse_mtime(mtime_to))
    # With filetype=all and nothing to match on, DSM refuses the search as "Search folder
    # access denied" (DSM 7.2.2 and 7.3.2; filetype=file or dir alone works). "*" asks
    # for everything, which is what such a call means (#306).
    if filetype == "all" and not any(
        k in start_params
        for k in ("pattern", "extension", "size_from", "size_to", "mtime_from", "mtime_to")
    ):
        start_params["pattern"] = dsm_str("*")

    # A 600 is DSM's search failing to open its folder (#892: seen on a busy NAS, on folders
    # the account reads; for a missing folder every later `list` of that task gives 600 too,
    # vdsm DSM 7.1). The folder is checked again: gone or unreadable now, that's the answer;
    # still a folder, one new search starts if there's time, and a second 600 is reported as
    # DSM's search failing, retryable. A check that can't tell (a busy NAS might answer it with
    # a DSM error; not captured) is reported the same way, never as a permissions problem
    # (pre-QA r2). DSM's 600s that come every time can't reach this: a search with nothing to
    # match on gets "*" above (#306), and a recycle bin is refused before the search (pre-QA
    # r4); a new one would read as retryable here.
    found_folder = kind is not None
    start_time = time.monotonic()
    retried = False
    while True:
        run = await _run_search(
            client,
            start_params,
            search_version,
            limit=limit,
            wait=timeout - (time.monotonic() - start_time),
            poll_interval=poll_interval,
            logger=logger,
        )
        if run.error is None or run.error.code != _FOLDER_REFUSED:
            break
        try:
            kind = await folder_kind(client, normalized)
        except SynologyError as e:
            synology_error_response("Search files", e)
        _refuse_unsearchable(kind, normalized, folder_path)
        if kind is None and found_folder:
            error_response(
                ErrorCode.UNAVAILABLE,
                f"Search files failed: DSM's search couldn't open {shown(normalized)}"
                + (" twice" if retried else "")
                + ", and checking the folder again got no clear answer (just before the search "
                "it was "
                "there, and this account could read it).",
                retryable=True,
                suggestion=_BUSY_SUGGESTION,
            )
        if kind is None:
            error_response(
                ErrorCode.UNAVAILABLE,
                "Search files failed: DSM's search couldn't open "
                f"{shown_beside(normalized, ' (')} (DSM error 600), and checking the folder "
                "got no clear answer, so why isn't known.",
                retryable=True,
                suggestion="Try the search again in a minute; if it fails the same way, check "
                "the folder with list_files.",
            )
        found_folder = True
        if retried or timeout - (time.monotonic() - start_time) < _RETRY_MIN_LEFT:
            twice = " twice" if retried else ""
            error_response(
                ErrorCode.UNAVAILABLE,
                f"Search files failed: DSM's search couldn't open {shown(normalized)}{twice}, "
                "though the folder is there and this account can read it.",
                retryable=True,
                suggestion=_BUSY_SUGGESTION,
            )
        logger.warning(
            "DSM's search couldn't open %s (600) though the folder is readable; starting it again",
            normalized,
        )
        retried = True

    if run.error is not None:
        synology_error_response("Search files", run.error)
    if run.lost:
        error_response(
            ErrorCode.UNAVAILABLE,
            f"Search files failed: DSM lost the search task for {shown(normalized)} "
            "and returned no results, so this is not a 0-result answer.",
            retryable=True,
            suggestion="Retry the search, or browse the likely folder with list_files.",
        )
    all_files = run.files
    finished = run.finished

    # Apply client-side exclude_pattern
    excluded_count = 0
    if exclude_pattern:
        original_count = len(all_files)
        all_files = [
            f for f in all_files if not matches_pattern(f.get("name", ""), exclude_pattern)
        ]
        excluded_count = original_count - len(all_files)

    # The heading names the caller's own filters, never the "*" sent for none (#306).
    filters = [f"pattern: {pattern}"] if pattern else []
    if exclude_pattern:
        filters.append(f"excluding: {exclude_pattern}")
    # The folder before " (<filters>)" is quoted when it holds " (" (pre-QA r2 on #706).
    title = f"Search results in {shown_beside(normalized, ' (') if filters else shown(normalized)}"
    if filters:
        title += f" ({', '.join(filters)})"

    if not all_files:
        msg = f"{title}\n\n0 results found."
        if not finished:
            msg += " (search timed out — try narrowing the scope)"
        else:
            msg += " Try broadening the filters or checking the folder path."
        return msg

    headers = ["Type", "Name", "Path", "Size", "Modified"]
    rows: list[list[str]] = []
    for f in all_files:
        is_dir = f.get("isdir", False)
        name = f.get("name", "")
        icon = file_type_icon(is_dir, name, style=file_type_indicator)
        fpath = f.get("path", "")
        # Show parent directory
        parent = "/".join(fpath.split("/")[:-1]) + "/" if "/" in fpath else ""

        add_info = f.get("additional", {})
        size = "—" if is_dir or "size" not in add_info else format_size(add_info["size"])
        mtime = add_info.get("time", {}).get("mtime", 0)
        modified = format_timestamp(mtime) if mtime else "—"

        rows.append([icon, name, parent, size, modified])

    result = format_table(headers=headers, rows=rows, title=title)
    total = run.total if run.total is not None else len(all_files)
    result += f"\n\n{len(all_files):,} results found"
    if total > limit:
        result += f" (showing {limit:,} of {total:,} — increase limit to see more)"
    if excluded_count > 0:
        result += f" ({excluded_count:,} excluded by filter)"
    result += "."
    if not finished:
        result += " (search timed out — partial results shown)"

    return result
