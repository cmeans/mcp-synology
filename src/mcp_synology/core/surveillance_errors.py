"""Surveillance Station API error codes (``SYNO.SurveillanceStation.*``).

Surveillance Station numbers its own errors in the 400s, apart from File Station's and
Download Station's. The table is the Surveillance Station Web API guide's (3.11); the
real-NAS captures saw 401 (also an unknown camera for ``Camera GetSnapshot``) and 117, and
160 (``HomeMode GetInfo`` for an account without DSM's application privilege for Surveillance
Station, #810; not in the guide). See ``docs/specs/surveillance-module-spec.md`` (Errors).

To add a new code: add an entry below; its ``ErrorCode`` must have a section in
docs/error-codes.md (tests/core/test_help_urls.py enforces that).
"""

from __future__ import annotations

from mcp_synology.core.errors import ErrorCode, SynologyError


class SurveillanceError(SynologyError):
    """A Surveillance Station API error; ``error_code`` depends on the DSM code."""

    def __init__(
        self,
        message: str,
        *,
        code: int,
        suggestion: str | None,
        error_code: ErrorCode,
    ) -> None:
        super().__init__(message, code=code, suggestion=suggestion)
        self.error_code = error_code


# An account without DSM's application privilege: every other call answers 105, so the module
# tells the two apart by Info GetInfo (modules/surveillance/helpers.py, refuse_permission).
NO_APP_PRIVILEGE = (
    "This account can't use Surveillance Station: it has no DSM application privilege for it"
)
NO_APP_PRIVILEGE_ADVICE = (
    "A DSM administrator grants it in Control Panel > Application Privileges > "
    "Surveillance Station."
)

SURVEILLANCE_ERROR_CODES: dict[int, tuple[ErrorCode, str, str]] = {
    160: (ErrorCode.PERMISSION_DENIED, NO_APP_PRIVILEGE, NO_APP_PRIVILEGE_ADVICE),
    400: (
        ErrorCode.DSM_ERROR,
        "Surveillance Station couldn't carry out the request",
        "Check Surveillance Station on the NAS (its log, the camera's state).",
    ),
    401: (
        ErrorCode.INVALID_PARAMETER,
        "Surveillance Station rejected a parameter",
        "Check the values passed; camera ids come from list_cameras.",
    ),
    402: (
        ErrorCode.UNAVAILABLE,
        "The camera is disabled in Surveillance Station",
        "Enable the camera in Surveillance Station: IP Camera, then retry.",
    ),
    405: (
        ErrorCode.UNAVAILABLE,
        "Surveillance Station couldn't connect to its CMS server",
        "Check the CMS (Central Management System) host and the network between them.",
    ),
    407: (
        ErrorCode.UNAVAILABLE,
        "Surveillance Station's CMS is closed",
        "Turn CMS back on in Surveillance Station, or use the NAS that holds the camera.",
    ),
    412: (
        ErrorCode.UNAVAILABLE,
        "Surveillance Station needs another camera license for this",
        "Add a license in Surveillance Station: License.",
    ),
    413: (
        ErrorCode.UNAVAILABLE,
        "Surveillance Station's limit for this NAS is reached",
        "Remove an item, or check the NAS's limits with get_surveillance_info.",
    ),
    414: (
        ErrorCode.NOT_FOUND,
        "Some of these Surveillance Station events don't exist",
        "List them again to get current ids.",
    ),
    418: (
        ErrorCode.NOT_FOUND,
        "That Surveillance Station item doesn't exist",
        "List again to get current ids.",
    ),
}
