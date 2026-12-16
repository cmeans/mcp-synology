"""``create_folder``."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import httpx
from mcp.server.mcpserver.exceptions import ToolError

from mcp_synology.core.display import shown, shown_beside
from mcp_synology.core.dsm_values import dsm_str
from mcp_synology.core.errors import DsmHttpError, DsmReplyError, ErrorCode, SynologyError
from mcp_synology.core.formatting import (
    error_response,
    format_status,
    path_list,
    rewrapped_error,
    sentence,
    synology_error_response,
    then,
)
from mcp_synology.core.nas_paths import normalize_path
from mcp_synology.core.transport_errors import describe_transport_error
from mcp_synology.modules.filestation.batch import CHECKS_WITH_LIST_FILES, _add_advice
from mcp_synology.modules.filestation.helpers import (
    UNDER_FILE_ADVICE,
    diagnose_under_file,
    never_sent,
)

if TYPE_CHECKING:
    from mcp_synology.core.client import DsmClient
    from mcp_synology.modules.filestation.paths import ResolvedPath


async def create_folder(
    client: DsmClient,
    *,
    paths: list[ResolvedPath],
    force_parent: bool = True,
) -> str:
    """Create one or more new folders (``paths`` checked by `resolve_paths`, #510).

    Closes #95. DSM 7.x's `SYNO.FileStation.CreateFolder create` does not
    honor the documented comma-joined multi-path format — a request with
    `name=a,b` and `folder_path=/X,/X` is treated as a single literal name
    and creates one mangled folder while the tool reports
    `Created 1 folder(s)`. Same root-cause family as #68 (delete + getinfo)
    and #84 (move/copy); fix matches that pattern: one DSM CreateFolder
    call per input path. Per-path serial means N round-trips for N paths,
    which is fine for typical small-N usage and trivially correct.
    """
    normalized = [normalize_path(p) for p in paths]
    folders: list[dict[str, Any]] = []
    for i, (p, given) in enumerate(zip(normalized, paths, strict=True)):
        rest = normalized[i + 1 :]
        try:
            data = await _create_one(client, p, given, force_parent)
        except ToolError as error:
            # A later path's failure leaves the earlier folders on the NAS: say which, and
            # what wasn't started (#713), as the batch tools do (#482).
            raise _create_partial(error, p, given, folders, rest, force_parent) from None
        except (httpx.TransportError, DsmHttpError, DsmReplyError) as e:
            # No answer, a proxy's error status or a reply that isn't DSM's (#282): this folder
            # may have been created. With nothing else to name, the error is as it was.
            if not (folders or rest):
                if isinstance(e, httpx.TransportError):
                    if force_parent and not isinstance(e, _ALSO_NOT_SENT):
                        # Safe to repeat (#452): say so here, not the server's "check first".
                        raise _no_answer_error(e, p, given, force_parent) from None
                    raise  # nothing sent, or a write it may have done: the server's error
                if force_parent:
                    e.may_have_applied = False  # safe to repeat: an existing folder isn't an error
                synology_error_response("Create folder", e)
            raise _create_partial(
                _no_answer_error(e, p, given, force_parent), p, given, folders, rest, force_parent
            ) from None
        folders.extend(_created_entries(data, p))

    lines = [format_status(f"Created {len(folders):,} folder(s):")]
    for f in folders:
        path = f.get("path", "")
        # A reply naming what a call acted on quotes what wouldn't show (#519, #688).
        lines.append(f"  \U0001f4c1 {shown(path)}")

    return "\n".join(lines)


def _created_entries(data: Any, p: str) -> list[dict[str, Any]]:
    """The folders DSM's CreateFolder reply lists, each with the path asked for when the reply
    doesn't name it as text, or the path asked for alone when it lists none (pre-QA r2 and r3
    on #713: the error's list of what was created must not drop one, and an odd shape mustn't
    raise after the folder was made)."""
    listed = data.get("folders") if isinstance(data, dict) else None
    entries = [f for f in listed if isinstance(f, dict)] if isinstance(listed, list) else []
    if not entries:
        return [{"path": p}]
    return [
        {**f, "path": f["path"] if isinstance(f.get("path"), str) and f["path"] else p}
        for f in entries
    ]


# Errors that sent nothing beyond the refused connections `never_sent` counts: they go to the
# server's own error, retryable, not "it may have been created" (#452; #442 makes these one
# test, and its wording doesn't yet say nothing was sent).
_ALSO_NOT_SENT = (
    httpx.PoolTimeout,
    httpx.ProxyError,
    httpx.UnsupportedProtocol,
    httpx.LocalProtocolError,
)


def _no_answer_error(
    e: httpx.TransportError | DsmHttpError | DsmReplyError,
    p: str,
    given: ResolvedPath,
    force_parent: bool,
) -> ToolError:
    """The error for a CreateFolder request of ``p`` that got no DSM answer (#713): it may have
    been created, so it's retryable only with ``force_parent``, where an existing folder isn't
    an error, and only when the error itself is (a proxy's 403 isn't). A connection never made
    sent nothing (writes never reuse one, #222): that folder wasn't created."""
    try:
        if isinstance(e, httpx.TransportError) and never_sent(e):
            error_response(
                ErrorCode.TIMEOUT
                if isinstance(e, httpx.TimeoutException)
                else ErrorCode.UNAVAILABLE,
                f"Create folder failed: couldn't connect to DSM for {shown_beside(p, ' (')} "
                f"({describe_transport_error(e)}); it wasn't created.",
                retryable=True,
                param="paths",
                value=given,
                suggestion="Check that the NAS is reachable, then try again.",
            )
        if isinstance(e, httpx.TransportError):
            error_response(
                ErrorCode.TIMEOUT
                if isinstance(e, httpx.TimeoutException)
                else ErrorCode.UNAVAILABLE,
                f"Create folder failed: DSM didn't answer for {shown_beside(p, ' (')} "
                f"({describe_transport_error(e)}); it may have been created.",
                retryable=force_parent,
                param="paths",
                value=given,
                suggestion="Check with list_files before running it again.",
            )
        if force_parent:
            # Safe to repeat: an existing folder isn't an error (#452).
            e.may_have_applied = False
        synology_error_response("Create folder", e)
    except ToolError as error:
        if isinstance(e, httpx.TransportError):
            return error
        body = json.loads(str(error))
        details = body["error"]
        details["message"] = then(
            sentence(str(details["message"])), f"{shown(p)} may have been created."
        )
        details["param"], details["value"] = "paths", given
        details["retryable"] = bool(details.get("retryable")) and force_parent
        # It may exist now: check before asking for it again, as the transport branch says
        # (pre-QA r3 on #713; the batch tools' `_not_retryable`).
        if not CHECKS_WITH_LIST_FILES.search(str(details.get("suggestion") or "")):
            _add_advice(details, "Check with list_files before running it again.")
        return rewrapped_error(body)
    raise AssertionError("unreachable")  # pragma: no cover


def _create_partial(
    error: ToolError,
    failed: str,
    given: ResolvedPath,
    folders: list[dict[str, Any]],
    not_started: list[str],
    force_parent: bool,
) -> ToolError:
    """``error`` with the path that failed, the folders the call made before it and the paths
    it didn't start (#713); unchanged when there are none. Once something was created, only
    ``force_parent`` keeps the error's own retryable flag: then an existing folder isn't an
    error, so the same list again is safe; without it, the same list may meet them as existing
    (not captured), so it isn't retryable."""
    created = [str(f.get("path", "")) for f in folders]
    if not (created or not_started):
        return error
    try:
        body = json.loads(str(error))
        details = body["error"]
        message = str(details["message"])
    except (ValueError, KeyError, TypeError):
        return error
    if details.get("param") != "paths":
        # DSM's error names no path (as the batch tools' Failed on:, #480).
        message = then(sentence(message), f"Failed on: {shown(failed)}.")
        details["param"], details["value"] = "paths", given
    added = ""
    if created:
        added = path_list("Already created before this failure", [shown(c) for c in created])
        if not force_parent:
            details["retryable"] = False
            _add_advice(details, "When retrying, leave out the folders already created.")
    if not_started:
        added = then(added, path_list("Not started", [shown(p) for p in not_started]))
    details["message"] = then(sentence(message), added)
    return rewrapped_error(body)


async def _create_one(
    client: DsmClient, p: str, given: ResolvedPath, force_parent: bool
) -> dict[str, Any]:
    """One CreateFolder request for ``p`` (DSM's reply); a refusal raises ToolError."""
    parent = "/".join(p.split("/")[:-1]) or "/"
    name = p.split("/")[-1]
    try:
        data = await client.request(
            "SYNO.FileStation.CreateFolder",
            "create",
            params={
                "folder_path": parent,
                "name": dsm_str(name),
                "force_parent": str(force_parent).lower(),
            },
        )
    except (DsmHttpError, DsmReplyError):
        raise  # create_folder says this folder may have been created (#713)
    except SynologyError as e:
        # DSM's 1100 "Failed to create a folder" for a folder under a file (vdsm 7.1, #702).
        if e.code == 1100:
            blocker = await diagnose_under_file(client, p)
            if blocker:
                error_response(
                    ErrorCode.NOT_FOUND,
                    f"Create folder failed: {shown(p)} can't be created: "
                    f"{shown_beside(blocker, ': ')} is a file.",
                    retryable=False,
                    param="paths",
                    value=given,  # the caller's own text (QA r1 on #714)
                    suggestion=UNDER_FILE_ADVICE,
                )
            if e.cause == 408 and not force_parent:
                # A missing parent: 1100 with 408 inside (vdsm 7.1-7.4.1; QA r1 on #751:
                # 408's own advice sent the model searching for a path that was right).
                # DSM answers 408 for a folder this account can't see too, so that's said.
                parent_shown = shown_beside(parent, " doesn't exist")
                error_response(
                    ErrorCode.NOT_FOUND,
                    f"Create folder failed (DSM error 1100): the parent folder {parent_shown} "
                    "doesn't exist, or this account can't see it.",
                    retryable=False,
                    param="paths",
                    value=given,
                    suggestion=(
                        "Create the parent folder first, or pass force_parent=true to create "
                        "missing parent folders too."
                    ),
                )
            if e.cause == 414:
                # A name already taken: 1100 with 414 inside, for a folder with
                # force_parent=false and for a file either way (vdsm 7.1-7.4.1, #749). It
                # read as a permissions problem.
                error_response(
                    ErrorCode.ALREADY_EXISTS,
                    f"Create folder failed (DSM error 1100): "
                    f"{shown_beside(p, ' already exists')} already exists.",
                    retryable=False,
                    param="paths",
                    value=given,
                    # With force_parent=true DSM accepts an existing folder, so only a file
                    # gets here (vdsm 7.1-7.4.1; pre-QA r1 on #749: the advice hedged).
                    suggestion=(
                        "A file is there, and a folder can't be created over it: pick another name."
                        if force_parent
                        else "If it's a folder, it's already there: leave it out of the "
                        "call. A file there can't become a folder, so pick another name. "
                        "list_files shows which it is."
                    ),
                )
        synology_error_response("Create folder", e)
    return data
