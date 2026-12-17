"""Reading DSM's answers: the one parser every reply goes through (#604), HTTP error statuses, and
answers that aren't DSM's."""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Any

from mcp_synology.core.errors import (
    CHECK_COMMAND,
    NO_FILE_NOTE,
    DsmHttpError,
    DsmReplyError,
    SynologyError,
)
from mcp_synology.core.formatting import (
    CollidingKeysError,
    check_first,
    escape_controls,
    escape_nas_text,
    needs_escaping,
)

if TYPE_CHECKING:
    import httpx

logger = logging.getLogger(__name__)

_NOT_A_REPLY = (
    "A reverse proxy or captive portal in front of the NAS may be answering instead of "
    "DSM (a login page, say). Try again shortly; if it keeps happening, check what's in "
    f"front of the NAS, and run {CHECK_COMMAND} {NO_FILE_NOTE}."
)


def _shown_media_type(media_type: str) -> str:
    """A reply's media type as an error may show it: a proxy writes that header, and one can
    hold a line or paragraph separator that would put a line of its own into a reply, so
    it's escaped as NAS text is (#830, #604)."""
    return escape_controls(media_type) or "none"


def _undecodable(
    label: str, e: httpx.DecodingError, *, may_have_applied: bool = False
) -> DsmReplyError:
    """A reply whose body won't decode (a bad gzip body, say) as a reply that isn't DSM's
    (#844). ``httpx.DecodingError`` isn't a ``TransportError``, so it escaped every
    module's handling and reached the model bare; an answer arrived, but it can't be read,
    as a proxy's page can't. The error names the exception's type, never its text."""
    advice = (
        "DSM, or something in front of the NAS such as a reverse proxy, sent a body that "
        "couldn't be decoded. Try again shortly; if it keeps happening, check what's in "
        f"front of the NAS, and run {CHECK_COMMAND} {NO_FILE_NOTE}."
    )
    error = DsmReplyError(
        f"{label}: the answer wasn't a DSM reply (its body couldn't be decoded: "
        f"{type(e).__name__}).",
        retryable=not may_have_applied,
        suggestion=check_first(advice) if may_have_applied else advice,
    )
    # Not retryable already; the flag says why, as `_may_have_applied` does (#452).
    error.may_have_applied = may_have_applied
    return error


def _read_json(resp: httpx.Response, label: str, *, may_have_applied: bool = False) -> Any:
    """The DSM reply envelope, or ``DsmReplyError`` if the answer isn't a JSON object (#282).

    ``resp.json()`` raised a bare ``JSONDecodeError`` for an HTML page, which reached the
    model as "Expecting value: line 1 column 1 (char 0)". The error names ``label`` and
    the Content-Type, never the body.
    """
    body = _loads_or_refuse(resp.content, label)
    if isinstance(body, dict):
        return body
    ctype = _shown_media_type(resp.headers.get("content-type", "").split(";")[0].strip().lower())
    error = DsmReplyError(
        f"{label}: the answer wasn't a DSM reply (Content-Type {ctype}).",
        retryable=not may_have_applied,
        suggestion=check_first(_NOT_A_REPLY) if may_have_applied else _NOT_A_REPLY,
    )
    error.may_have_applied = may_have_applied  # #452, as in `_undecodable`
    raise error


def _loads(content: bytes, label: str) -> Any:
    """``content`` parsed as JSON, or None if it isn't JSON.

    DSM copies binary EXIF fields into its JSON as raw bytes, which aren't UTF-8 (Photos
    get_exif, "Picture Info", DSM 7.1.1), so a strict decode would lose the whole reply.
    Those bytes are read as U+FFFD (replacement characters) instead. Every string is then
    escaped where it could forge a line or reorder text in a reply (``escape_nas_text``, #604):
    a control character, line or paragraph separator, bidi control or tag character. Characters
    that draw nothing otherwise (a zero-width space, a variation selector) are left as they
    are, as names use them.
    """
    try:
        # As parsing the bytes read it (UTF-8, -16 or -32, a BOM, surrogates passed through), so
        # no reply that parsed before is refused or read differently now.
        text = content.decode(json.detect_encoding(content), "surrogatepass")
        text = text.removeprefix("\ufeff")
        value = json.loads(text)
        return escape_nas_text(value) if needs_escaping(text) else value
    except UnicodeDecodeError:
        logger.debug("%s: the reply has bytes that aren't UTF-8; reading them as U+FFFD", label)
        try:
            text = content.decode("utf-8-sig", errors="replace")
            return escape_nas_text(json.loads(text))
        except CollidingKeysError:
            raise
        except (ValueError, RecursionError):
            return None
    except CollidingKeysError:
        raise
    except (ValueError, RecursionError):  # nesting deeper than json.loads takes: not a reply
        return None


def _loads_or_refuse(content: bytes, label: str) -> Any:
    """``_loads``, with a reply whose keys collide once escaped refused as such (#604)."""
    try:
        return _loads(content, label)
    except CollidingKeysError:
        logger.warning("%s: two keys of the reply read the same once escaped", label)
        raise DsmReplyError(
            f"{label}: DSM's reply has two names that read the same once escaped: one holds a "
            "control character, line or paragraph separator, bidi control or tag character, the "
            "other a backslash where that is shown.",
            retryable=False,
            suggestion="Rename one of the two items on the NAS (in DSM). Trying again won't help.",
        ) from None


def _error_envelope(body: bytes) -> dict[str, Any] | None:
    """The ``error`` object of a DSM error envelope in ``body``, or None if it has none."""
    parsed = _loads_or_refuse(body, "download error envelope")
    if not isinstance(parsed, dict) or not isinstance(parsed.get("error"), dict):
        return None
    code = parsed["error"].get("code", 0)
    if isinstance(code, bool) or not isinstance(code, int | float):
        return None  # DSM's codes are numbers; a dict or list here would crash the lookup
    return parsed["error"]  # type: ignore[no-any-return]


def _may_have_applied(error: SynologyError) -> SynologyError:
    """Mark a retryable failure of a write's answer (a proxy's 5xx, a page that isn't DSM's,
    a body that won't decode) as one DSM may already have carried out (#452): a tool that
    reports it as it is (`synology_error_response`) then says it isn't retryable and to check
    first. Only the flag is set: a module that knows its write is safe to repeat (an existing
    folder isn't an error with ``force_parent``; clearing finished tasks again) reads ``retryable``
    and ``suggestion`` as the failure gave them, or clears the flag. A stop does neither: its
    error is never retryable after one (#848)."""
    if error.retryable:
        error.may_have_applied = True
    return error


def _check_status(resp: httpx.Response, label: str) -> None:
    """Raise ``DsmHttpError`` for a non-2xx answer, in place of ``raise_for_status()``.

    httpx's ``HTTPStatusError`` names the full request URL, which carries ``passwd``
    or ``_sid``, so it reached the model and the server log (#232). Building the
    error from the status means no exception ever holds the URL.
    """
    if resp.is_success:
        return
    status = resp.status_code
    if status >= 500:
        suggestion = (
            "DSM, or a proxy in front of it, had a server error. Try again shortly; "
            f"if it keeps happening, run {CHECK_COMMAND} {NO_FILE_NOTE}."
        )
    else:
        suggestion = (
            f"Run {CHECK_COMMAND} {NO_FILE_NOTE} to verify the host, port and https settings."
        )
    raise DsmHttpError(f"{label}: DSM answered HTTP {status}.", status, suggestion=suggestion)
