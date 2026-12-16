"""File Station transfer operations: upload_file, download_file."""

from __future__ import annotations

import errno
import logging
import os
import shutil
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import TYPE_CHECKING, Any, NoReturn

import httpx

from mcp_synology.core.client.calls import dsm_call_of, mark_transfer_error
from mcp_synology.core.client.disk import off_the_loop
from mcp_synology.core.display import shown, shown_beside, shown_local, shown_local_beside
from mcp_synology.core.errors import (
    CHECK_COMMAND,
    NO_FILE_NOTE,
    AuthenticationError,
    DownloadHttpError,
    DsmHttpError,
    DsmReplyError,
    ErrorCode,
    SynologyError,
    SynologyFileExistsError,
)
from mcp_synology.core.formatting import (
    DOWNLOADED_CONTENTS_ARE_DATA,
    error_response,
    format_size,
    format_status,
    synology_error_response,
)
from mcp_synology.core.local_names import (
    REPLACEMENT,
    SAVED_WITH_REPLACEMENT,
    shell_problem,
    shell_safe_name,
)
from mcp_synology.core.local_paths import refuse_outside_roots
from mcp_synology.core.nas_paths import normalize_path, refuse_bad_name
from mcp_synology.modules.filestation.helpers import (
    NO_PERMISSION_CODES,
    UNDER_FILE_ADVICE,
    diagnose_under_file,
    doesnt_exist_text,
    entry_code,
    files_above,
    missing_paths_suggestion,
    paths_isdir,
    under_file_text,
)

if TYPE_CHECKING:
    from mcp_synology.core.client import DsmClient
    from mcp_synology.core.client.downloads import ProgressCallback
    from mcp_synology.modules.filestation.paths import ResolvedPath

logger = logging.getLogger(__name__)

# Files larger than this get a timeout warning in the output.
_LARGE_FILE_THRESHOLD = 1024 * 1024 * 1024  # 1 GiB

# Separators rejected in a local file name on every OS, not just the host's:
# a name with a backslash is a path on Windows even when this runs on POSIX.
_NAME_SEPARATORS = frozenset({"/", "\\"} | {s for s in (os.sep, os.altsep) if s})


def _local_name_problem(name: str) -> str | None:
    """Return why ``name`` can't be used as a file name inside a local folder.

    ``download_file`` joins the name onto ``dest_folder``. A name with a path
    separator or a ``..`` component would write outside that folder, and an
    absolute name would replace the folder entirely (``Path("/a") / "/b"`` is
    ``/b``). Returns ``None`` for a plain file name.
    """
    if not name or name in (".", ".."):
        return "it is empty or a relative directory reference"
    if any(sep in name for sep in _NAME_SEPARATORS):
        return "it contains a path separator"
    if "\x00" in name:
        return "it contains a NUL character"
    # On Windows a drive-qualified name replaces the folder (C:\\dl / "D:x" is "D:x");
    # refused on every OS, like a backslash.
    if PureWindowsPath(name).drive:
        return "it names a drive"
    return None


def _expand_home(operation: str, param: str, value: str) -> Path:
    """``~`` and ``~user`` expanded; an unknown user is ``invalid_parameter``, not a crash.

    Reached with an unknown user only by unconfined (direct) callers: with allowed
    folders, ``refuse_outside_roots`` refuses it first like any path outside (#260).
    """
    try:
        return Path(value).expanduser()
    except RuntimeError as e:
        error_response(
            ErrorCode.INVALID_PARAMETER,
            f"{operation} refused: {shown_local(value)} can't be expanded: {e}",
            retryable=False,
            param=param,
            value=value,
            suggestion="Pass an absolute local path, or one starting with ~/.",
        )


async def send_file(
    client: DsmClient,
    dest_folder: str,
    file_path: Path,
    filename: str,
    *,
    overwrite: bool = False,
    create_parents: bool = True,
    timeout: float = 300.0,
) -> dict[str, Any]:
    """``SYNO.FileStation.Upload``, a multipart POST; DSM's ``data``."""
    api = "SYNO.FileStation.Upload"
    fields = {"path": dest_folder, "create_parents": str(create_parents).lower()}
    # Only send overwrite=true. DSM reads overwrite=false as "skip": it answers success
    # with data.blSkip=true and leaves the existing file alone. With the parameter
    # omitted it fails with 414 (file exists) instead (#195, DSM 7.1 and 7.2.2).
    if overwrite:
        fields["overwrite"] = "true"
    return await client.upload_multipart(
        api,
        "upload",
        # Pin to v2 — v3 uses JSON request format that is incompatible with
        # our multipart POST. Same issue as CopyMove/Delete.
        client.apis.negotiate_version(api, max_version=2),
        fields,
        file_path=file_path,
        filename=filename,
        timeout=timeout,
    )


async def fetch_file(
    client: DsmClient,
    path: str,
    dest_file: Path,
    *,
    timeout: float = 300.0,
    progress_callback: ProgressCallback | None = None,
    overwrite: bool = True,
    expected_size: int | None = None,
) -> int:
    """``SYNO.FileStation.Download``, streamed to ``dest_file``; the bytes written."""
    api = "SYNO.FileStation.Download"
    return await client.download_binary(
        api,
        "download",
        client.apis.negotiate_version(api),
        {"path": path, "mode": "download"},
        dest_file,
        timeout=timeout,
        progress_callback=progress_callback,
        overwrite=overwrite,
        expected_size=expected_size,
    )


async def upload_file(
    client: DsmClient,
    *,
    local_path: str,
    dest_folder: ResolvedPath,
    filename: str | None = None,
    overwrite: bool = False,
    create_parents: bool = True,
    timeout: float = 300.0,
    progress_callback: ProgressCallback | None = None,
    allowed_roots: list[Path] | None = None,
) -> str:
    """Upload a local file to a NAS folder."""
    refuse_outside_roots(
        "Upload",
        "local_path",
        local_path,
        Path(local_path),
        allowed_roots,
        module="filestation",
        hide_unknown_users=True,
    )
    local = _expand_home("Upload", "local_path", local_path)
    if not local.is_file():
        error_response(
            ErrorCode.NOT_FOUND,
            f"Upload failed: Local file not found: {shown_local(local_path)}",
            retryable=False,
            param="local_path",
            value=local_path,
            suggestion="Check the file path and try again.",
        )

    if filename:
        refuse_bad_name(
            "Upload",
            filename,
            "filename",
            "Pass a plain file name, e.g. report.pdf.",
            parent=dest_folder,
        )
    else:
        # The local file's own name too: ` .. ` is a valid local name (pre-QA on #470). It
        # isn't `filename`, which the caller didn't pass (QA round 3).
        refuse_bad_name(
            "Upload",
            local.name,
            "local_path",
            "Pass filename with a plain name for the file on the NAS.",
            label=f"the local file's name ({shown(local.name)})",
            value=local_path,
            parent=dest_folder,
            keep_suggestion=True,
        )
    file_size = local.stat().st_size
    dest = normalize_path(dest_folder)
    effective_name = filename or local.name

    # Report initial progress
    if progress_callback:
        await progress_callback(0, file_size)

    def already_exists() -> NoReturn:
        error_response(
            ErrorCode.ALREADY_EXISTS,
            f"Upload failed: File {shown(effective_name)} already exists in {shown(dest)}.",
            retryable=False,
            # The conflict is the file name, passed or not, as download_file reports it (#189).
            param="filename",
            value=effective_name,
            suggestion="Use overwrite=true to replace the existing file.",
        )

    # With overwrite, whether a file of that name was there, so the reply can say it was
    # replaced (#620, 0.11.0rc3 live test: an overwrite read like a plain upload). Only a hint:
    # a lookup that fails says so (QA round 1 on #623), and doesn't stop the upload, unless it
    # couldn't connect in time (#874).
    replaced = False
    unchecked = False
    if overwrite:
        try:
            # A file only: what DSM's Upload does with a same-named folder isn't captured,
            # so no note claims it replaced one.
            kinds = await paths_isdir(client, [f"{dest}/{effective_name}"])
            replaced = kinds.get(f"{dest}/{effective_name}") is False
        except Exception as e:  # noqa: BLE001 - only the reply's wording depends on it
            _end_if_unreachable(e, timeout)
            logger.debug("Couldn't check for an existing %s: %s", effective_name, e)
            unchecked = True

    try:
        data = await send_file(
            client,
            dest,
            local,
            effective_name,
            overwrite=overwrite,
            create_parents=create_parents,
            timeout=timeout,
        )
    except SynologyFileExistsError:
        already_exists()
    except SynologyError as e:
        # DSM's 401 "Unknown error" for a destination under a file (vdsm 7.1, #702); a re-login
        # refused with its own 401 (a disabled account) isn't this path.
        if e.code == 401 and not isinstance(e, AuthenticationError):
            blocker = await diagnose_under_file(client, dest)
            if blocker:
                error_response(
                    ErrorCode.NOT_FOUND,
                    f"Upload failed: the destination folder {under_file_text(dest, blocker)}.",
                    retryable=False,
                    param="dest_folder",
                    value=dest_folder,
                    suggestion=UNDER_FILE_ADVICE,
                )
        synology_error_response("Upload", e)
    except OSError as e:
        error_response(
            ErrorCode.FILESYSTEM_ERROR,
            f"Upload failed: Failed to read local file {shown_local_beside(local, ': ')}: "
            f"{e.strerror or e}",
            retryable=False,
            param="local_path",
            value=local_path,
            suggestion="Check file permissions and that the file is not locked.",
        )

    if data.get("blSkip"):
        # DSM skipped the file and kept the existing one (it does this for overwrite=false,
        # which send_file no longer sends). Never report it as uploaded (#195).
        already_exists()

    # Report completion
    if progress_callback:
        await progress_callback(file_size, file_size)

    # Quoted when padding or a hidden character wouldn't show (#519, #688).
    result = format_status(
        f"Uploaded {shown_beside(effective_name, ' (')} ({format_size(file_size)}) to "
        f"{shown(dest)}/"
    )
    if replaced:
        # Whether DSM's Upload keeps the old file in the recycle bin isn't probed; say what
        # copy, move and restore say (QA round 1 on #623).
        result += (
            f"\n    It replaced the {shown(effective_name)} that was there. A file replaced this "
            "way may not be in the recycle bin."
        )
    elif unchecked:
        result += (
            f"\n    Couldn't check whether a file named {shown(effective_name)} was already there."
        )

    if file_size >= _LARGE_FILE_THRESHOLD:
        result += (
            f"\n    Note: Large file ({format_size(file_size)}). upload_timeout bounds each "
            "wait of an upload, not the whole upload: if one stalls on a slow NAS, raise it "
            "in File Station's settings."
        )

    return result


def _end_if_unreachable(lookup: Exception, timeout: float) -> None:
    """Ends the call when the lookup before a transfer couldn't connect in time: the transfer
    would only wait as long again, 60 s in all at the defaults (pre-QA r1 on #874). Marked as
    the transfer's own error (``timeout`` is its limit), so the reply says nothing was
    transferred (pre-QA r2). Any other failure of the lookup doesn't stop the transfer."""
    if isinstance(lookup, httpx.ConnectTimeout):
        mark_transfer_error(lookup, dsm_call_of(lookup) or "", timeout)
        raise lookup


def _already_there(dest_file: Path, *, raced: bool, chosen: bool) -> NoReturn:
    """download_file's refusal of a local file already at ``dest_file`` (``raced``: one that
    appeared while the download streamed). A NAS name holding a character a shell reads is
    saved with ``_`` in its place (core/local_names), so a name holding ``_`` that the caller
    didn't choose can be another NAS file's copy (``a$b.txt`` and ``a_b.txt``, either way
    round): then the refusal says so, and overwrite=true isn't its only advice (QA r1 on
    #854, pre-QA r7)."""
    why = " (it was created while the download was in progress)" if raced else ""
    where = shown_local_beside(dest_file, " (") if raced else shown_local(dest_file)
    message = f"Download failed: Local file already exists: {where}{why}"
    suggestion = "Use overwrite=true to replace the existing file."
    # A download never writes a link, so a link there was no NAS file's (pre-QA r8).
    if not chosen and REPLACEMENT in dest_file.name and not dest_file.is_symlink():
        # The path stays last, as in the plain refusal: a sentence after it could read as
        # part of a name.
        message = (
            f"Download failed: Local file already exists, and it may be another NAS file's "
            f"copy ({SAVED_WITH_REPLACEMENT}): {where}{why}"
        )
        suggestion = (
            "Pass filename to save it under another name: something else wrote that file "
            "during the download."
            if raced
            else "Pass filename to save it under another name; use overwrite=true only if "
            "the file there is this file's earlier download."
        )
    error_response(
        ErrorCode.ALREADY_EXISTS,
        message,
        retryable=False,
        # The conflict is the local file's name, as upload_file reports one (#189).
        param="filename",
        value=dest_file.name,
        suggestion=suggestion,
    )


async def download_file(
    client: DsmClient,
    *,
    path: ResolvedPath,
    dest_folder: str,
    filename: str | None = None,
    overwrite: bool = False,
    timeout: float = 300.0,
    progress_callback: ProgressCallback | None = None,
    allowed_roots: list[Path] | None = None,
) -> str:
    """Download a NAS file, or a folder as a ZIP of it, to a local directory."""
    # Before the existence check, so a refusal doesn't reveal what exists outside.
    refuse_outside_roots(
        "Download",
        "dest_folder",
        dest_folder,
        Path(dest_folder),
        allowed_roots,
        module="filestation",
        hide_unknown_users=True,
    )
    local_dir = _expand_home("Download", "dest_folder", dest_folder)
    if not local_dir.is_dir():
        error_response(
            ErrorCode.NOT_FOUND,
            f"Download failed: Local directory not found: {shown_local(dest_folder)}",
            retryable=False,
            param="dest_folder",
            value=dest_folder,
            suggestion="Check the directory path and try again.",
        )

    nas_path = normalize_path(path)

    # Checked before anything is asked of the NAS; a folder's ".zip" doesn't change it.
    effective_name = filename or PurePosixPath(nas_path).name
    problem = _local_name_problem(effective_name)
    suggestion = (
        "Pass a plain file name (no folders) as filename; choose the local folder with dest_folder."
    )
    if problem is None and filename:
        # The caller's own name is refused, not changed: they chose it (core/local_names).
        problem = shell_problem(filename)
        suggestion = (
            "Pass a filename without $, backticks, quotes, %, ! or \\, and not starting with '-'."
        )
    if problem:
        param, value = ("filename", filename) if filename else ("path", path)
        error_response(
            ErrorCode.INVALID_PARAMETER,
            f"Download failed: Can't save as {effective_name!r}: {problem}.",
            retryable=False,
            param=param,
            value=value,
            suggestion=suggestion,
        )
    # A NAS name holding a character a shell would run or expand inside quotes (`$(id)`) is
    # saved with "_" in its place (core/local_names); the reply says so.
    if not filename:
        effective_name = shell_safe_name(effective_name)
    renamed = not filename and effective_name != PurePosixPath(nas_path).name
    dest_file = local_dir / effective_name
    if dest_file.parent != local_dir:
        # Backstop for any name shape the rules above miss: never write outside dest_folder.
        error_response(
            ErrorCode.INVALID_PARAMETER,
            f"Download failed: Can't save as {effective_name!r}: it would land outside "
            f"{shown_local(local_dir)}.",
            retryable=False,
            param="filename" if filename else "path",
            value=filename if filename else path,
            suggestion="Pass a plain file name (no folders) as filename.",
        )

    # Pre-flight disk space check using NAS file metadata.
    # Best-effort: if the API call fails, skip the check and let the
    # download proceed (the download also checks Content-Length), unless it
    # couldn't connect in time (#874).
    # It also tells a missing file apart: DSM answers the download of one with an HTTP
    # 502 and its own error page (DSM 7.1 and 7.2.2, #292), the same status a proxy
    # gives for a server error (#324). So does a path the user can't read, and a share's
    # top level (502, or 404 as admin). A folder below one downloads as a ZIP of it
    # (vdsm 7.1 and 7.2.2), saved as <folder>.zip. Run before the local name is chosen,
    # since a folder's name gets ".zip".
    nas_file_size: int | None = None
    exists: bool | None = None  # True only for a file; None: the check didn't say
    unanswered = False  # the check got no DSM answer: a 5xx, a page that isn't DSM's, none
    is_folder = False  # DSM sends a folder as a ZIP of it
    entry: dict[str, Any] = {}
    try:
        info = await client.request(
            "SYNO.FileStation.List",
            "getinfo",
            params={"path": nas_path, "additional": '["size"]'},
        )
        files = info.get("files", [])
        if files and isinstance(files[0], dict):
            entry = files[0]
    except Exception as e:  # noqa: BLE001
        _end_if_unreachable(e, timeout)
        logger.debug("Pre-flight getinfo failed: %s", e)
        unanswered = isinstance(e, httpx.TransportError | DsmReplyError) or (
            isinstance(e, DsmHttpError) and e.status >= 500
        )

    blocker: str | None = None  # the file a path under one is below (#702)
    code = entry_code(entry)  # a malformed code can't tell, never raises (QA r2 on #716)
    if code == 408:  # getinfo's entry for a missing path (#161)
        exists = False
    elif code == 401:  # a path under a file (vdsm 7.1), which DSM answers 404
        # No answer ends the call, as before a request elsewhere (pre-QA r2 on #702).
        try:
            blocker = (await files_above(client, [(nas_path, 401)])).get(nas_path)
        except SynologyError as e:  # a proxy's error status, a reply that isn't DSM's
            synology_error_response("Download", e)
        exists = False if blocker else None
    elif code in NO_PERMISSION_CODES:  # no permission (vdsm 7.1, 7.2.2; #716)
        error_response(
            ErrorCode.PERMISSION_DENIED,
            f"Download failed: no permission to read {shown(nas_path)} on the NAS.",
            retryable=False,
            param="path",
            value=nas_path,
            suggestion="Check the DSM user's permissions for that folder.",
        )
    elif entry.get("isdir"):
        is_folder = True
    elif entry and "code" not in entry:
        exists = True
        nas_file_size = entry.get("additional", {}).get("size", 0)

    if exists is False:
        error_response(
            ErrorCode.NOT_FOUND,
            f"Download failed: {doesnt_exist_text(nas_path, blocker)}.",
            retryable=False,
            param="path",
            value=nas_path,
            suggestion=missing_paths_suggestion([(nas_path, 408)]),
        )

    if len(PurePosixPath(nas_path).parts) == 2:  # a missing share was refused above
        # A share's top level: DSM can't send it (502, or 404 as admin; vdsm 7.1, 7.2.2).
        error_response(
            ErrorCode.INVALID_PARAMETER,
            f"Download failed: {shown(nas_path)} is a whole shared folder, which DSM can't send "
            "as one download.",
            retryable=False,
            param="path",
            value=path,
            suggestion="Download what's inside it: list it with list_files, then download "
            "a file or a folder below it (a folder comes as a .zip).",
        )

    if is_folder and not filename:
        effective_name += ".zip"
        dest_file = local_dir / effective_name
        if len(os.fsencode(effective_name)) > 255:
            # The folder's name fits; with ".zip" it's past the local limit.
            error_response(
                ErrorCode.INVALID_PARAMETER,
                f"Download failed: Can't save as {effective_name!r}: the name is too long "
                "for a local file.",
                retryable=False,
                param="filename",
                value=filename,
                suggestion="Pass a shorter name as filename.",
            )

    if dest_file.is_dir() and not dest_file.is_symlink():
        # Neither mode can replace a folder; refuse before downloading (QA R1 on #178).
        error_response(
            ErrorCode.INVALID_PARAMETER,
            f"Download failed: {shown_local(dest_file)} is a folder, so the file can't be saved "
            "there.",
            retryable=False,
            param="filename" if filename else "path",
            value=filename if filename else path,
            suggestion="Pass a different filename, or choose another dest_folder.",
        )

    # lexists, not exists: a dangling symlink is still a name in the way (QA R1 on #178).
    if os.path.lexists(dest_file) and not overwrite:
        _already_there(dest_file, raced=False, chosen=bool(filename))

    # With overwrite, the reply says a local file was replaced (#625): the download alone
    # read like a new file. Checked before the download starts; a file that appears while it
    # streams is replaced without the note.
    replaced = overwrite and os.path.lexists(dest_file)
    # A link is replaced, not what it points to (pre-QA r3 on #626).
    replaced_link = replaced and dest_file.is_symlink()

    if nas_file_size:
        free_space = (await off_the_loop(shutil.disk_usage, local_dir)).free
        if nas_file_size > free_space:
            error_response(
                ErrorCode.DISK_FULL,
                f"Download failed: Insufficient local disk space: "
                f"file is {format_size(nas_file_size)} "
                f"but only {format_size(free_space)} free on {shown_local(local_dir)}.",
                retryable=False,
                suggestion="Free space on the local disk or choose a different destination.",
            )

    try:
        bytes_written = await fetch_file(
            client,
            nas_path,
            dest_file,
            timeout=timeout,
            progress_callback=progress_callback,
            overwrite=overwrite,
            # getinfo's size, for a file (#642): a shorter body isn't the file.
            expected_size=nas_file_size,  # set only for a file getinfo found
        )
    except FileExistsError:
        # The local file appeared while the download streamed; overwrite=False holds.
        _already_there(dest_file, raced=True, chosen=bool(filename))
    except SynologyError as e:
        # The download streams to a temp file and removes it on failure,
        # so there is nothing to clean up here. Never unlink dest_file: with
        # overwrite=True it is the user's pre-existing file.
        if (exists or unanswered) and isinstance(e, DownloadHttpError) and e.status >= 500:
            # The file is there, or the check before got no DSM answer either: a server
            # or proxy error, not DSM's answer for a missing file (#324). Once the NAS
            # answers again, a missing file is reported as not found.
            where = (
                f"for {shown(nas_path)}, which exists."
                if exists
                else f"and the check of {shown(nas_path)} before it got no DSM answer either."
            )
            error_response(
                ErrorCode.UNAVAILABLE,
                f"Download failed: DSM, or a proxy in front of it, answered HTTP {e.status} "
                + where,
                retryable=True,
                suggestion=(
                    f"Try again shortly; if it keeps happening, run {CHECK_COMMAND} {NO_FILE_NOTE}."
                ),
            )
        synology_error_response("Download", e)
    except OSError as e:
        # Filesystem rejected the write. Possibilities:
        #   - ENOSPC: disk full
        #   - EACCES/EPERM: permission denied
        #   - EINVAL/ENAMETOOLONG: illegal chars, path too long
        # Disk-full is handled specifically here so smart clients get a
        # ``disk_full`` code (not retryable until space is freed, #490) that matches the
        # pre-flight branch earlier in this function. Using ``errno`` rather than substring
        # matching on the error message — the message is locale-dependent
        # and varies across OS versions, ``errno`` does not.
        if e.errno == errno.ENOSPC:
            error_response(
                ErrorCode.DISK_FULL,
                "Download failed: No space left on local disk writing "
                f"{shown_local_beside(dest_file, ': ')}: "
                f"{e.strerror or e}",
                retryable=False,
                suggestion="Free space on the local disk or choose a different destination.",
            )
        # Name the file the caller asked for: str(e) can carry the internal temp path.
        error_response(
            ErrorCode.FILESYSTEM_ERROR,
            f"Download failed: Failed to write local file {shown_local_beside(dest_file, ': ')}: "
            f"{e.strerror or e}",
            retryable=False,
            param="dest_folder",
            value=dest_folder,
            suggestion=(
                "The filename may contain characters not allowed on this OS. "
                "Use the filename parameter to specify a compatible name."
            ),
        )
    # The local path by shown()'s rule for a NAS path (#691).
    written = shown_local(dest_file)
    if is_folder:
        result = format_status(
            f"Downloaded the folder {shown(nas_path)} as a ZIP archive of it "
            f"({format_size(bytes_written)}) to {written}"
        )
    else:
        result = format_status(
            f"Downloaded {shown_beside(effective_name, ' (')} ({format_size(bytes_written)}) "
            f"to {written}"
        )
    if renamed:
        result += (
            "\n    Saved with _ in place of characters in the NAS name that a shell would run or "
            "expand ($, backticks, quotes, %, !, a leading -)."
        )

    # The server log, too, says which local file was written and whether one was replaced
    # (pre-QA r2 on #626): the reply alone reaches only the model's context.
    logger.debug("Downloaded %s to %s (replaced a file there: %s)", nas_path, dest_file, replaced)
    if replaced_link:
        result += (
            f"\n    It replaced the symlink {shown(dest_file.name)} that was there (its target is "
            "untouched)."
        )
    elif replaced:
        result += f"\n    It replaced the {shown(dest_file.name)} that was there."

    if bytes_written >= _LARGE_FILE_THRESHOLD:
        result += (
            f"\n    Note: Large file ({format_size(bytes_written)}). download_timeout bounds "
            "each wait of a download, not the whole download: if one stalls on a slow NAS, "
            "raise it in File Station's settings."
        )

    return f"{result}\n{DOWNLOADED_CONTENTS_ARE_DATA}"
