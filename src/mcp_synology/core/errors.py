"""Typed exception hierarchy and error code mapping."""

from __future__ import annotations

from enum import StrEnum
from typing import TYPE_CHECKING, TypeVar

import httpx

from mcp_synology.core.formatting import ESCAPED_NAME_ADVICE
from mcp_synology.core.installer import cli_command

if TYPE_CHECKING:
    import ssl

# The CLI commands advice names. A config `setup` writes is `<instance_id>.yaml`, which
# `setup` and `check` don't find on their own (#481), so advice names the file. Only with
# no config file yet is the bare command right. tests/core/test_cli_advice.py fails on a
# bare command written out in a message string or an instructions file.
# The command that runs this copy: `uvx mcp-synology` under uvx, where nothing is on PATH
# (#635). Every command advice names is built from it; tests/core/test_cli_advice.py fails on
# one written out.
CLI = cli_command()
SETUP_COMMAND = f"'{CLI} setup --config <your config file>'"
CHECK_COMMAND = f"'{CLI} check --config <your config file>'"
SETUP_NEW_CONFIG = f"'{CLI} setup'"
# For a message that can't see the config: running on variables alone (the Docker path)
# there's no file to name, and the bare command works once that shell has the server's
# variables (a client's `env` block doesn't reach it). SYNOLOGY_HOST alone would send the
# password over plain HTTP to port 5000.
CHECK_NO_FILE = f"{CLI} check"
NOT_DSM_HINT = "Is this a Synology DSM address? Check the host, port and https settings."
NO_FILE_NOTE = (
    "(with no config file, set SYNOLOGY_HOST and SYNOLOGY_HTTPS, and SYNOLOGY_PORT if it "
    "isn't DSM's default, to what the server has, and leave out --config)"
)

# Help URLs point at sections of our own error-code reference rather than
# Synology's KB. The KB is sparsely indexed and rarely matches the semantics
# of an MCP error — our page can say "use overwrite=true" and "run
# mcp-synology check -v", which the vendor docs never will.
#
# Adding a new error code: add a member to ErrorCode below AND add a
# matching `## <code>` section to docs/error-codes.md. The unit test in
# tests/core/test_help_urls.py will fail if the two drift out of sync.


class ErrorCode(StrEnum):
    """Canonical error codes emitted in structured error envelopes.

    Single source of truth for every ``code`` value that can appear in
    an error response. ``SynologyError`` subclasses set their
    ``error_code`` to a member of this enum, and call sites that emit
    codes directly (via ``error_response(code=...)``) pass a member
    rather than a bare string — this prevents typos and gives mypy a
    place to catch drift.

    Members are strings (``StrEnum``), so dict lookups, JSON
    serialization, and equality against string literals all work without
    any conversion.
    """

    # Auth and access
    AUTH_FAILED = "auth_failed"
    SESSION_EXPIRED = "session_expired"
    PERMISSION_DENIED = "permission_denied"
    API_NOT_FOUND = "api_not_found"
    NOT_SUPPORTED = "not_supported"

    # Paths and files
    NOT_FOUND = "not_found"
    ALREADY_EXISTS = "already_exists"
    INVALID_PARAMETER = "invalid_parameter"
    FILESYSTEM_ERROR = "filesystem_error"

    # Storage and runtime
    DISK_FULL = "disk_full"
    TIMEOUT = "timeout"
    UNAVAILABLE = "unavailable"

    # Catch-alls
    FILESTATION_ERROR = "filestation_error"
    DSM_ERROR = "dsm_error"


GITHUB_DOCS_BASE = "https://github.com/cmeans/mcp-synology/blob/main/docs/error-codes.md"

# Codes that are intentionally NOT surfaced to users and therefore need
# no documentation section. ``session_expired`` is auto-retried at the
# core-client layer; if it ever reaches a user, the retry path itself
# has failed and the underlying failure's code is what they see.
_CODES_WITHOUT_HELP_URL: frozenset[ErrorCode] = frozenset({ErrorCode.SESSION_EXPIRED})

HELP_URLS: dict[str, str] = {
    code.value: f"{GITHUB_DOCS_BASE}#{code.value}"
    for code in ErrorCode
    if code not in _CODES_WITHOUT_HELP_URL
}


_E = TypeVar("_E", bound=BaseException)

# The advice for a write whose answer was lost after it was sent (#452).
MAY_HAVE_APPLIED = "DSM may still have applied the request; check before retrying."

# The advice when an error has none, such as a code the server has no entry for (#991).
CHECK_THE_NAS = "Check the NAS in DSM (Log Center, Resource Monitor) before trying again."


class SynologyError(Exception):
    """Base exception for all Synology DSM errors."""

    error_code: ErrorCode = ErrorCode.DSM_ERROR
    retryable: bool = False
    # A write's answer failed after it was sent, so DSM may already have done it: reported
    # as not retryable, with MAY_HAVE_APPLIED's advice (`synology_error_response`), whatever
    # ``retryable`` says about the failure itself (#452; `replies._may_have_applied`). A module
    # that knows its write is safe to repeat clears it, or reads ``retryable`` and
    # ``suggestion``, which stay as the failure gave them.
    may_have_applied: bool = False
    # The File Station code DSM gave as the cause of a wrapper code (1100 for a 414, #749):
    # see `filestation_cause`.
    cause: int | None = None
    # DSM's `error.errors` as it came, for a module whose codes put more in it than a
    # parameter's name (Package Center's: the packages in the way).
    details: object = None

    def __init__(
        self,
        message: str,
        code: int | None = None,
        suggestion: str | None = None,
        help_url: str | None = None,
    ):
        self.code = code
        self.suggestion = suggestion
        # Per-instance override. When None (the usual case), callers resolve
        # the URL from HELP_URLS using error_code at response-building time.
        self.help_url = help_url
        super().__init__(message)


def names_its_code(error: SynologyError) -> bool:
    """Whether the text already gives the code, as an unknown code's does: it isn't added
    again (#991)."""
    return f"(code {error.code})" in str(error)


def detached_copy(error: _E) -> _E | None:
    """A copy of ``error`` without its traceback or context, built without calling
    ``__init__``, or None when the type can't be rebuilt that way (pydantic's
    ``ValidationError``). A failed login kept to answer other waiters would otherwise keep
    the login's frames, and the password in them, alive (QA round 2 on #461). An httpx
    error's request is replaced by one with the same method and URL and no body: the login
    POST's body holds the password. Its only cause is a copy, made the same way, of a
    certificate failure in ``error``'s chain (#577), so the waiters get the same advice;
    otherwise it has none."""
    try:
        copy = type(error).__new__(type(error), *error.args)
        copy.args = error.args
        copy.__dict__.update(error.__dict__)
        if isinstance(error, OSError) and isinstance(copy, OSError):
            # OSError.__new__ parses (errno, strerror) only for a type that doesn't
            # override __init__ (CertificateChanged does): set them as the original has them.
            copy.errno, copy.strerror = error.errno, error.strerror
    except Exception:  # noqa: BLE001 - an exception type with its own constructor rules
        return None
    request = copy.__dict__.get("_request")
    if isinstance(request, httpx.Request):
        copy.__dict__["_request"] = httpx.Request(request.method, request.url)
    # A certificate failure behind a transport error stays reachable (#577): a waiter on a
    # re-login that met a changed certificate gets the same advice as the call that met it.
    # The ssl error holds no secret; its own copy carries no frames.
    if (failure := _certificate_failure(error)) is not None:
        copy.__cause__ = detached_copy(failure)
    return copy


def _certificate_failure(error: BaseException) -> ssl.SSLCertVerificationError | None:
    from mcp_synology.core.tls import tls_failure

    found = tls_failure(error)
    return None if found is error else found


class AuthenticationError(SynologyError):
    """Authentication failed (bad credentials, 2FA required, etc.)."""

    error_code = ErrorCode.AUTH_FAILED


class CredentialHostError(AuthenticationError):
    """A keyring entry isn't for this config's host, so nothing was sent (#536). Its text reaches
    the model, so it doesn't name the recorded host or a command that records one; these two are
    for `check`, which is someone at their own terminal."""

    recorded_host: str | None = None
    terminal_suggestion: str | None = None


class LoginRefusedError(AuthenticationError):
    """DSM refused the login; the text says what the running server does next (#447). Its
    ``__cause__`` is DSM's own error, which `check` prints instead."""


class RememberedRefusalError(AuthenticationError):
    """A login DSM already refused, answered from memory without sending it (#447)."""


class SessionExpiredError(SynologyError):
    """Session expired or invalidated (codes 106, 107, 119).

    Intentionally has no entry in HELP_URLS — session expiry is auto-retried
    by the core client and should never be surfaced to an end user. If it
    ever is, that indicates the retry path itself failed, which is a bug.
    """

    error_code = ErrorCode.SESSION_EXPIRED
    retryable = True


class SynologyPermissionError(SynologyError):
    """Permission denied (code 105, or File Station's 407). NOT a session issue — never
    re-auth on this."""

    error_code = ErrorCode.PERMISSION_DENIED


class ApiNotFoundError(SynologyError):
    """Requested API does not exist on this NAS."""

    error_code = ErrorCode.API_NOT_FOUND


class RequestTooLongError(SynologyError):
    """DSM rejected the request URL as too long (HTTP 414).

    ``code`` stays None: 414 here is an HTTP status, not a DSM error code
    (File Station's DSM code 414 means "file already exists"). A login's, and
    the API list's read before it, is ``unavailable``: the caller sent nothing too long (#929).
    """

    error_code = ErrorCode.INVALID_PARAMETER


class InvalidParameterError(SynologyError):
    """A JSON-format DSM API rejected a parameter's type (common code 120)."""

    error_code = ErrorCode.INVALID_PARAMETER


class DsmUnavailableError(SynologyError):
    """DSM answered a non-idempotent POST with a non-2xx HTTP status (e.g. a 502).

    Other calls raise ``DsmHttpError``. Raised only for the Download Station
    ``Task.create`` POSTs (``request_form_post`` and
    ``upload_multipart`` with ``creates``), also when DSM can't be reached, except
    for a certificate the connection doesn't trust (#886). DSM may already have
    applied the request, so a blind retry could duplicate it: not retryable.
    """

    error_code = ErrorCode.UNAVAILABLE


class DsmHttpError(SynologyError):
    """DSM, or a proxy in front of it, answered a GET or an upload with a non-2xx status.

    The message names the status, API and method, never the URL: DSM requests carry
    ``passwd`` (login) or ``_sid`` in the query string, and httpx's
    ``raise_for_status()`` put that URL in the error text the model and the log got
    (#232). A 5xx is retryable; anything else isn't.
    """

    error_code = ErrorCode.UNAVAILABLE

    def __init__(self, message: str, status: int, suggestion: str | None = None):
        super().__init__(message, suggestion=suggestion)
        self.status = status
        self.retryable = status >= 500


class DsmReplyError(SynologyError):
    """DSM's answer wasn't a JSON object, e.g. a reverse proxy's or captive portal's page (#282).

    The message names the API/method and the Content-Type, never the body. Retryable,
    except after a non-idempotent POST, which DSM may already have applied.
    """

    error_code = ErrorCode.UNAVAILABLE

    def __init__(self, message: str, *, retryable: bool = True, suggestion: str | None = None):
        super().__init__(message, suggestion=suggestion)
        self.retryable = retryable


class DsmShortBodyError(DsmReplyError):
    """A downloaded body shorter than the size the caller expected (``download_binary``'s
    ``expected_size``): ``written`` bytes of ``expected``. A caller that passes a size of its
    own (Surveillance Station's 1, for "not empty") words it itself (QA r1 on #842)."""

    def __init__(self, message: str, *, written: int, expected: int, suggestion: str | None):
        super().__init__(message, suggestion=suggestion)
        self.written = written
        self.expected = expected


class LocalFileChangedError(SynologyError):
    """More or less was read from a local file than its size when its upload started, which DSM
    was already told, so the upload was stopped before its end (#947). Nearly always something
    is writing to it; a mount that reports sizes wrongly does the same."""

    error_code = ErrorCode.FILESYSTEM_ERROR
    retryable = True

    def __init__(self) -> None:
        super().__init__(
            "the local file didn't match the size it had when the upload started, so the "
            "upload was stopped.",
            suggestion="Try again once nothing is writing to the file, or upload a copy of it.",
        )


class DsmTimeoutError(SynologyError):
    """The HTTP request to DSM timed out.

    Not retryable for the same reason as ``DsmUnavailableError``.
    """

    error_code = ErrorCode.TIMEOUT


class FileStationError(SynologyError):
    """Base exception for File Station API errors."""

    error_code = ErrorCode.FILESTATION_ERROR


class DownloadHttpError(FileStationError):
    """A File Station download answered with an HTTP error status and no DSM reply.

    ``code`` and ``status`` are the HTTP status. DSM answers the download of a missing
    file with a bare 502 (#292), so this can't say whether the file is missing or a
    server or proxy failed; ``download_file`` tells them apart with ``getinfo`` (#324).
    """

    def __init__(self, message: str, status: int, suggestion: str | None = None):
        super().__init__(message, code=status, suggestion=suggestion)
        self.status = status


class PathNotFoundError(FileStationError):
    """Path not found (code 408)."""

    error_code = ErrorCode.NOT_FOUND


class SynologyFileExistsError(FileStationError):
    """File already exists at destination (code 414)."""

    error_code = ErrorCode.ALREADY_EXISTS


class DiskFullError(FileStationError):
    """No space left on device (code 416) or a full quota (415). Not retryable: the same call
    fails again until space is freed (#490)."""

    error_code = ErrorCode.DISK_FULL


class BusyError(FileStationError):
    """The NAS is too busy (402) or the file is in use (421): waiting and retrying is the
    advice, so it's retryable (#490)."""

    retryable = True


class IllegalNameError(FileStationError):
    """Invalid file or folder name (codes 418, 419)."""

    error_code = ErrorCode.INVALID_PARAMETER


# Common DSM error codes (100-series) shared across all APIs.
COMMON_ERROR_CODES: dict[int, tuple[str, str]] = {
    100: ("Unknown error", "Check NAS logs for details."),
    101: ("Invalid parameter", "Check the parameter values in your request."),
    102: ("API does not exist", "The requested API is not available on this NAS."),
    103: (
        "Method does not exist",
        "The requested method is not supported by this API version.",
    ),
    104: ("Not allowed version", "The API version is not supported by this NAS."),
    105: (
        "Permission denied",
        "The MCP service account may not have access. Check DSM user permissions.",
    ),
    106: ("Session timeout", "Session has expired. Re-authentication will be attempted."),
    107: (
        "Duplicate login",
        "Another session displaced this one. Consider using a dedicated DSM service account.",
    ),
    119: ("Invalid session", "Session ID is invalid. Re-authentication will be attempted."),
    120: (
        "Invalid parameter (JSON-format API)",
        "A JSON-format DSM API (requestFormat=JSON, e.g. SYNO.DownloadStation2.*) "
        "rejected a parameter. String values may need JSON encoding.",
    ),
}

# Auth API error codes (400-series for SYNO.API.Auth).
AUTH_ERROR_CODES: dict[int, tuple[str, str]] = {
    400: ("No such account or incorrect password", "Check username and password."),
    401: ("Disabled account", "This account is disabled in DSM. Contact your NAS administrator."),
    402: (
        "Permission denied",
        "This account does not have permission to use this service. "
        "Check DSM > Control Panel > User > Applications.",
    ),
    403: ("2FA required", f"Run {SETUP_COMMAND} to complete 2FA bootstrap."),
    404: (
        "2FA code failed",
        "The OTP code was incorrect or expired. Try again with a fresh code.",
    ),
    406: (
        "OTP enforcement required",
        "Admin requires 2FA. Enable 2FA in DSM > Personal > Security.",
    ),
    # 407-410 per DSM's Login Web API Guide, each seen on DSM 7.1, 7.2.2, 7.3.2 and 7.4.1 (#460).
    # DSM answers 408-410 only to the right password: a wrong one gets 400.
    407: (
        "This computer's IP address is blocked",
        "DSM's Auto Block has blocked it, for every account. Clear it in DSM > Control Panel > "
        "Security > Account > Auto Block > Allow/Block List, from another address if you need to.",
    ),
    408: (
        "The password has expired, and DSM doesn't let this account change it",
        "An administrator can set a new password in DSM > Control Panel > User & Group, or allow "
        "a reset after expiry in its Advanced > Password Settings, so you can sign in to DSM in a "
        "browser and change it.",
    ),
    409: (
        "The password has expired",
        "Sign in to DSM in a browser to change it.",
    ),
    410: (
        "The password must be changed",
        "Sign in to DSM in a browser to change it.",
    ),
}

# File Station error codes (400-series).
FILESTATION_ERROR_CODES: dict[int, tuple[str, str]] = {
    400: ("Invalid parameter", "Check path format and parameter values."),
    401: (
        "Unknown error",
        "An unknown file operation error occurred. Check the NAS logs (Log Center).",
    ),
    402: ("System too busy", "The NAS is too busy. Wait and retry."),
    407: (
        "Operation not permitted",
        "This DSM account may not do that on this path, for example a folder it can't "
        "read. Check the folder's permissions in DSM > Control Panel > Shared Folder, "
        "or use an account with access.",
    ),
    408: (
        "No such file or directory",
        f"Use list_files or search_files to find the correct path. {ESCAPED_NAME_ADVICE}",
    ),
    # Neutral: create_folder and rename take no `overwrite` (#726); upload words its own.
    414: (
        "File already exists",
        "Something with that name is already there: pick another name, or, where the tool "
        "takes overwrite, set overwrite=true to replace it.",
    ),
    415: (
        "Disk quota exceeded",
        "This account's quota on that volume, or the shared folder's quota, is full. Free "
        "space within it, or ask the NAS administrator to raise the quota (DSM > Control "
        "Panel > User & Group, or Shared Folder). Before retrying a copy or move, delete "
        "what it left at the destination, or retry with overwrite=true.",
    ),
    416: ("No space left on device", "Free space on the NAS."),
    418: (
        "Illegal name or path",
        'Avoid characters: / \\ : * ? " < > |',
    ),
    419: (
        "Illegal file name",
        'Avoid characters: / \\ : * ? " < > |',
    ),
    421: ("Device or resource busy", "The file is in use by another process. Wait and retry."),
    599: ("No such task", "Background task not found (may have already completed)."),
    # DSM's text, but its search gives 600 whenever it can't open the folder, readable or not
    # (#892); search_files writes its own reply for each 600, so this is only a fallback.
    600: (
        "Search folder access denied",
        "DSM's search couldn't open this folder: check with list_files that it's there and "
        "this account can read it, then try again.",
    ),
    # Synology's guide: "Failed to delete file(s)/folder(s)"; with a cause from `errors`
    # (#749) it read as a crash ("Unexpected server error: No such file or directory").
    900: ("Failed to delete", "Check DSM logs for details."),
    1000: (
        "Failed to copy files",
        "Check source paths exist and user has read permission.",
    ),
    1001: (
        "Failed to move files",
        "Check source paths exist and user has read/write permission.",
    ),
    1002: (
        "Destination error during copy/move",
        "Check destination folder exists, user has write permission, "
        "and file ownership allows the operation. "
        "Files owned by other users (e.g., service accounts) may require admin access.",
    ),
    # Synology's File Station API guide: "Failed to create a folder. More information in
    # <errors> object." It answers it for a name already taken (414 inside, vdsm 7.1-7.4.1,
    # #749), not only for permissions.
    1100: (
        "Failed to create the folder",
        "Check that the parent folder exists, nothing is already there by that name, and "
        "this DSM account can write to it (DSM > Control Panel > Shared Folder > "
        "Permissions).",
    ),
    # The guide: "The number of folders to the parent folder would exceed the system
    # limitation." (#749)
    1101: (
        "Too many folders in the parent folder",
        "The parent folder holds as many folders as the file system allows: create it "
        "somewhere else.",
    ),
    1200: (
        "The path may not exist, or the new name may already be taken in that folder",
        "Check both with list_files, then retry.",
    ),
    1800: ("Disk quota exceeded during upload", "Free space or contact NAS administrator."),
    1801: ("No permission to upload", "Check DSM shared folder write permissions."),
    1802: ("Upload error", "Check the destination path and disk space."),
    1803: ("Upload timeout", "Try a smaller file or increase the timeout."),
}


# File Station codes whose cause DSM puts in `error.errors` (Synology's File Station API guide
# says "More information in <errors> object" for these): delete, copy, move, a destination,
# create folder, rename (#726, #749).
WRAPPER_CODES = frozenset({900, 1000, 1001, 1002, 1100, 1200})


def filestation_cause(errors: object) -> int | None:
    """The File Station code DSM gave as a wrapper code's cause in ``error.errors``
    (`[{"code": 414, "path": "..."}]`), or None. Only a known code that isn't itself a
    wrapper counts, so a malformed or nested detail changes nothing (#749)."""
    items = errors if isinstance(errors, list) else [errors]
    for item in items:
        code = item.get("code") if isinstance(item, dict) else None
        # A bool passes isinstance(int), but True and False are 1 and 0, no File Station code.
        # A file operation's own code (400-421): not a task's, a search's or an upload's
        # (599, 600, 1800-1803), nor a wrapper (QA r1 on #751).
        if isinstance(code, int) and code in FILESTATION_ERROR_CODES and code < 500:
            return code
    return None


def errors_for_log(errors: object) -> str:
    """``" [errors: 414 /s/x]"``: File Station's `{code, path}` entries for a DEBUG line, or
    ``""`` (QA r1 on #751: `error_detail` reads only Photos' name and reason)."""
    items = errors if isinstance(errors, list) else [errors]
    parts = [
        f"{item.get('code')} {item.get('path', '')}".strip()
        for item in items
        if isinstance(item, dict) and "code" in item
    ]
    return f" [errors: {', '.join(parts)}]" if parts else ""


def error_detail(errors: object) -> str:
    """``": rating (condition)"``: what a JSON-format API said about the parameter, or ``""``.

    Photos and Download Station 2 add ``errors: {"name": "rating", "reason":
    "condition"}`` (or a list of those) to a 120; some give only a reason, such as
    ``{"reason": "favorite is not supported"}``. Only ``name`` and ``reason`` are used,
    so nothing else DSM puts there reaches a message or a log.
    """
    items = errors if isinstance(errors, list) else [errors]
    parts = []
    for item in items:
        if not isinstance(item, dict):
            continue
        name, reason = item.get("name"), item.get("reason")
        if name and reason:
            parts.append(f"{name} ({reason})")
        elif name or reason:
            parts.append(str(name or reason))
    return f": {', '.join(parts)}" if parts else ""


def _with_detail(message: str, errors: object) -> str:
    return message + error_detail(errors)


# File Station's busy codes: their advice is to wait and retry, so they're retryable (#490).
_BUSY_CODES = (402, 421)


def _filestation_error(code: int, message: str, suggestion: str) -> SynologyError:
    """The typed error for File Station code ``code``."""
    if code == 407:  # a refusal, like 105: never re-auth on it
        return SynologyPermissionError(message, code=code, suggestion=suggestion)
    if code == 408:
        return PathNotFoundError(message, code=code, suggestion=suggestion)
    if code == 414:
        return SynologyFileExistsError(message, code=code, suggestion=suggestion)
    if code in (415, 416):  # quota full or volume full: both are out of space
        return DiskFullError(message, code=code, suggestion=suggestion)
    if code in (418, 419):
        return IllegalNameError(message, code=code, suggestion=suggestion)
    if code in _BUSY_CODES:
        return BusyError(message, code=code, suggestion=suggestion)
    return FileStationError(message, code=code, suggestion=suggestion)


def error_from_code(code: int, api_name: str = "", errors: object = None) -> SynologyError:
    """Create a typed exception from a DSM error code.

    Error codes are context-specific: the same code means different things
    for Auth vs FileStation APIs. This function checks API-specific codes
    first, then falls back to common codes. ``errors`` is the envelope's
    ``error.errors`` detail, when DSM sent one; the parameter it names is added
    to the message.
    """
    if api_name.startswith("SYNO.Foto"):
        from mcp_synology.core.photos_errors import (  # noqa: PLC0415
            PHOTOS_ERROR_CODES,
            PhotosError,
        )

        if code in PHOTOS_ERROR_CODES:
            error_code, message, suggestion = PHOTOS_ERROR_CODES[code]
            return PhotosError(
                _with_detail(message, errors),
                code=code,
                suggestion=suggestion,
                error_code=error_code,
            )

    if api_name.startswith("SYNO.SurveillanceStation"):
        from mcp_synology.core.surveillance_errors import (  # noqa: PLC0415
            SURVEILLANCE_ERROR_CODES,
            SurveillanceError,
        )

        if code in SURVEILLANCE_ERROR_CODES:
            error_code, message, suggestion = SURVEILLANCE_ERROR_CODES[code]
            return SurveillanceError(
                _with_detail(message, errors),
                code=code,
                suggestion=suggestion,
                error_code=error_code,
            )

    # Download Station codes (400-series for SYNO.DownloadStation.*)
    # Deferred import to avoid a circular dependency: downloadstation_errors
    # imports from this module (errors.py), so we cannot import it at module top.
    if "DownloadStation" in api_name:
        from mcp_synology.core.downloadstation_errors import (  # noqa: PLC0415
            DOWNLOADSTATION_ERROR_CODES,
            DownloadStationError,
            DownloadStationNotFoundError,
        )

        if code in DOWNLOADSTATION_ERROR_CODES:
            message, suggestion = DOWNLOADSTATION_ERROR_CODES[code]
            if code == 403:  # "Destination doesn't exist" (#334)
                return DownloadStationNotFoundError(message, code=code, suggestion=suggestion)
            return DownloadStationError(message, code=code, suggestion=suggestion)

    # Auth API codes (400-series for SYNO.API.Auth)
    if "Auth" in api_name and code in AUTH_ERROR_CODES:
        message, suggestion = AUTH_ERROR_CODES[code]
        if code in (400, 401, 403, 404, 406, 408, 409, 410):
            return AuthenticationError(message, code=code, suggestion=suggestion)
        return SynologyError(message, code=code, suggestion=suggestion)

    # File Station codes (400-series for SYNO.FileStation.*)
    if "FileStation" in api_name and code in FILESTATION_ERROR_CODES:
        message, suggestion = FILESTATION_ERROR_CODES[code]
        # A wrapper code's cause, when DSM sent one, is named and its advice used; the
        # error keeps the wrapper's DSM code and Python type, which its callers test
        # (#726, #749).
        cause = filestation_cause(errors) if code in WRAPPER_CODES else None
        if cause is not None:
            inner, suggestion = FILESTATION_ERROR_CODES[cause]
            message = f"{message}: {inner} (DSM error {cause})"
            error = _filestation_error(code, message, suggestion)
            error.cause = cause
            # The cause's advice, so its flag and its envelope code too: a busy cause says
            # to wait and retry (pre-QA r1 on #749: it was told that beside retryable
            # false), and a 416 inside a 1100 is `disk_full`, with its help link, not
            # `filestation_error` (#752). Set on the instance, after `_filestation_error`
            # built the wrapper's own type.
            error.retryable = cause in _BUSY_CODES
            error.error_code = _filestation_error(cause, message, suggestion).error_code
            return error
        return _filestation_error(code, message, suggestion)

    # Common codes (100-series, shared across all APIs)
    if code in COMMON_ERROR_CODES:
        message, suggestion = COMMON_ERROR_CODES[code]
        if code == 105:
            return SynologyPermissionError(message, code=code, suggestion=suggestion)
        if code in (106, 107, 119):
            return SessionExpiredError(message, code=code, suggestion=suggestion)
        if code == 102:
            return ApiNotFoundError(message, code=code, suggestion=suggestion)
        if code == 120:
            return InvalidParameterError(
                _with_detail(message, errors), code=code, suggestion=suggestion
            )
        return SynologyError(message, code=code, suggestion=suggestion)

    # No suggestion: a caller with better advice of its own gives that, and
    # `synology_error_response` gives CHECK_THE_NAS otherwise.
    return SynologyError(f"DSM answered with an unknown error (code {code})", code=code)
