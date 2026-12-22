"""Surveillance Station helpers: DSM calls, privilege checks, camera IDs, times, formatting.

Every call is a GET pinned to the version the real-NAS captures used
(docs/specs/surveillance-module-spec.md, "Request encoding and versions"). Surveillance
Station has its own privilege profiles: an account without one gets empty camera lists,
not an error, so an empty list is checked against ``Info GetInfo``'s ``userPriv`` before
it's reported. An account without DSM's application privilege for Surveillance Station gets
105 from every call but ``HomeMode GetInfo`` (160), ``Info GetInfo`` too, which no account
with the privilege gets (#810): that's how a 105 is told apart.
"""

from __future__ import annotations

import functools
import json
import logging
import math
import re
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any, NoReturn, TypeVar
from urllib.parse import unquote

import httpx

from mcp_synology.core.dsm_values import as_dict, dicts
from mcp_synology.core.errors import (
    DsmHttpError,
    DsmReplyError,
    ErrorCode,
    SynologyError,
)
from mcp_synology.core.formatting import (
    NoSuggestion,
    error_response,
    format_size,
    synology_error_response,
)
from mcp_synology.core.redaction import redact_secrets
from mcp_synology.core.surveillance_errors import NO_APP_PRIVILEGE, NO_APP_PRIVILEGE_ADVICE
from mcp_synology.core.transport_errors import failure
from mcp_synology.modules.params import (
    DATE_WITH_ZONE_FIX,
    NO_ZONE_MEANS_UTC,
    ZONED_EXAMPLE,
    date_with_zone,
)
from mcp_synology.modules.surveillance.guide import UNDOCUMENTED

if TYPE_CHECKING:
    from mcp_synology.core.client import DsmClient

logger = logging.getLogger(__name__)

SS = "SYNO.SurveillanceStation."
INFO_API = SS + "Info"

# Each call's version, as the captures used it (never the NAS's highest: License Load
# answers 103 at v2).
VERSIONS: dict[tuple[str, str], int] = {
    ("Info", "GetInfo"): 8,
    ("Camera", "List"): 9,
    ("Camera", "GetSnapshot"): 9,
    ("Camera", "GetInfo"): 8,
    ("Camera", "GetCapabilityByCamId"): 8,
    ("Camera.Status", "OneTime"): 1,
    ("Camera.Event", "MotionEnum"): 1,
    ("License", "Load"): 1,
    ("SnapShot", "List"): 1,
    ("HomeMode", "GetInfo"): 1,
    ("Recording", "List"): 5,
    ("Log", "List"): 3,
    ("PTZ", "ListPreset"): 6,
    # download_recording (#812): the versions the 2026-12-06 and 12-07 captures answered.
    ("Recording", "RangeExport"): 6,
    ("Recording", "GetRangeExportProgress"): 6,
    ("Recording", "OnRangeExportDone"): 6,
    # move_camera (#813): Move v3, the newest version the guide gives it (v5 answers an HTTP
    # 502 and nothing moves); Home and GoPreset v5, as the 2026-12-06 and 12-07 runs sent them.
    ("PTZ", "Move"): 3,
    ("PTZ", "Home"): 5,
    ("PTZ", "GoPreset"): 5,
}

NO_PROFILE = (
    "This account has no Surveillance Station privilege profile, so it can't see any cameras, "
    "recordings, snapshots or log entries. An administrator can assign one in Surveillance "
    "Station: User > Edit > Privilege profile."
)
NOT_INSTALLED = (
    "Install Surveillance Station from Package Center, or check that it's running on the NAS, "
    "then restart mcp-synology: it reads the NAS's list of APIs when it starts."
)

# userPriv (Info GetInfo): the guide's names (PRIV_AUTH_NO_ACCESS 0x00, _ADMIN 0x01,
# _MANAGER 0x02, _VIEWER 0x04, _ALL 0xFF; #811); verified 0, 1 and 4.
PRIVILEGES = {
    0: "no access (no Surveillance Station privilege profile)",
    1: "admin",
    2: "manager",
    4: "viewer",
    0xFF: "all",
}

# What the NAS account's level allows, only as far as the captures verified it (admin and an
# All-Object Spectator; spec, "Privileges"): which snapshots and log entries each account
# sees, and what a profile without a right gets, aren't captured (open items 4, 11). Without
# it a model guesses from the name: a live-test tester read "viewer" as "no camera
# control" (#859). Whether this connection has move_camera is the PERMISSIONS section's.
PRIVILEGE_ALLOWS = {
    1: (
        "seeing every camera and recording, and the snapshot and log lists; saving pictures "
        "and video; moving pan/tilt cameras"
    ),
    4: (
        "seeing the cameras and recordings its profile shows (an All-Object Spectator's "
        "shows every one), and the snapshot and log lists; saving pictures, and video where "
        "the profile allows downloads; moving a pan/tilt camera where the profile gives it "
        "lens control. For a profile without one of these rights, what it gets isn't "
        "known: a refusal, or a list that leaves things out"
    ),
}
PRIVILEGE_NOT_CAPTURED = (
    "not checked on a NAS for this level, so not known: a list may leave out what this "
    "account can't see, or a tool may refuse"
)

# Camera List `status` (verified 1; the rest from the guide).
CAMERA_STATUS = {
    1: "normal",
    2: "deleted",
    3: "disconnected",
    4: "unavailable",
    5: "ready",
    6: "inaccessible",
    7: "disabled",
    8: "unrecognized",
    9: "setting",
    10: "server disconnected",
    11: "migrating",
    12: "others",
    13: "storage removed",
    14: "stopping",
    15: "connect hist failed",
    16: "unauthorized",
    17: "RTSP error",
    18: "no video",
}

# Camera List `videoCodec` (guide).
CODECS = {0: "unknown", 1: "MJPEG", 2: "MPEG4", 3: "H.264", 5: "MXPEG", 6: "H.265", 7: "H.264+"}

# Fields that can hold a credential: never shown, in any tool, for any account. A name
# (case, `_` and `-` ignored) holding one of these, the credential terms of the real-NAS
# scrubber's ID_KEY and SECRET_WORD (pre-QA r5, r6: `pwd`, `apiKey`, `wpa_key`, `camPsw`
# were shown), ending in `key` (`pushServiceKey`), or one of the exact names below. Counts
# and IDs such as `key_used`, `keyPostponedCnt` and `encrypt_key_id` aren't credentials.
SECRET_KEYS = (
    "password", "passwd", "pwd", "psw", "token", "secret", "campath", "credential",
    "passphrase", "passcode", "pincode", "psk", "passw", "authorization", "cookie",
    "session", "authcode", "securecode", "apikey",
)  # fmt: skip
# Exact names: `sid`, `did`, `otp_code`, `device_id` are DSM's own session and login
# items (core redaction masks them in a query; here before a `?` too, pre-QA r15).
SECRET_NAMES = {"pass", "pin", "pw", "auth", "sid", "did", "otpcode", "deviceid"}
# A field whose text is a path or URL: a credential in its query is masked, at any depth.
_PATHLIKE = ("path", "url", "uri", "src", "link")
_QUERY_ITEM = re.compile(r"([?&;#])([^=&#;?]+)=([^&#;\s]*)")  # `#` too (QA r1 on #808)
# A credential's quoted value cut at a space (`pwd=“a SEC”`, #911 item 5): the items above stop
# at the space, so in a reply it's masked from its `=` to the line's end (`mask_reply`).
_QUOTES = "\"'`“”‘’„‚«»‹›＂＇"
_OPEN_QUOTE = re.compile(rf"([?&;#])([^=&#;?\s]+)=([{_QUOTES}][^&#;\s]*)")
# An item in a path, before any `?`: its value ends at a `/` or whitespace (pre-QA r14).
_PATH_ITEM = re.compile(r"([&;#])([^=&#;?/\s]+)=([^&#;/\s]*)")
# Text outside a path or URL field counts as holding a query only from a `?` on (pre-QA
# r10: `Front door; hotkey=F1` isn't one).
_QUERY_START = re.compile(r"\?[^=&#;?]+=")
# Other text: an item at the start or after `&`/`;` (pre-QA r12: `password=x&user=a`).
_TEXT_ITEM = re.compile(r"(^|[&;])([^=&#;?]+)=([^&#;]*)")
# A whole reply: URLs, and `name=value` items after a space, bracket, quote or separator.
# The scheme is bounded as core's _SCHEME is ({0,31}), so a long run of letters with no `://`
# costs at most 32 steps a letter (pre-QA r16); no lookbehind, which missed a URL right after a
# digit or `-` (`1rtsp://…?pushServiceKey=`, pre-QA r17).
_URL = re.compile(r"[A-Za-z][A-Za-z0-9+.-]{0,31}://[^\s'\"<>]*")
# A credential item anywhere in a line: a name after a space, bracket, quote, separator or `=`
# (`k=pwd=1`, `msg="pwd=x"`). From its `=` to the line's end is masked (fail closed, pre-QA r22):
# reading where a quoted value ends let a credential through three rounds running (r20 to r22),
# and masking the rest of one line can hide only text, never show a credential.
_ITEM_NAME = re.compile(
    r"(?:^|(?<=[\s?&;#(\[,'\"=]))([^\s=&#;?,()\[\]'\"]+)[\"'\)\]}]{0,3}[^\S\r\n]*=", re.MULTILINE
)
# The same with a colon (`password: x`, `{pwd:x}`, `"pwd": "x"`; QA r1 on #808): a name, an
# optional closing quote, then `:` not starting `//`, so `rtsp://` is no item.
_COLON_NAME = re.compile(
    r"(?:^|(?<=[\s?&;#(\[{,'\"=\uff1a]))([^\s=&#;?,()\[\]{}'\":\uff1a]+)[\"'\)\]}]{0,3}[^\S\r\n]*"
    r"[:\uff1a](?!//)[^\S\r\n]*",
    re.MULTILINE,
)
# A login written without a scheme (`admin:pw@192.0.2.5:554/live`, `//admin:x@host`, an
# email address as the user, fullwidth `：` and `＠` too): in a word, what's between its first
# `:` after any `://` before it (the URL pass reads a URL's own login) and its last `@` before
# a host is masked, a URL later in the word or not (pre-QA r30). Read a word at a time, with
# string methods, never a regex that backtracks: each character is looked at a few times
# (pre-QA r29: `,a:` repeated was quadratic).
_WORD = re.compile(r"\S+")
# Where a URL's scheme starts inside a word: the word is read piece by piece from there, so a
# login before a URL that has its own (masked) login is read apart from it (pre-QA r34).
_SCHEME_START = re.compile(r"(?=(?<![A-Za-z0-9+.-])[A-Za-z][A-Za-z0-9+.-]{0,31}://)")
_HOST_START = re.compile(r"[\w\[]")


def _mask_bare_login(word: str) -> str:
    folded = word.replace("\uff20", "@").replace("\uff1a", ":")  # same length: one for one
    if "@" not in folded:
        return word
    at = len(folded)
    while (at := folded.rfind("@", 0, at)) > 0:
        if _HOST_START.match(folded, at + 1):
            break
    if at <= 0:
        return word
    scheme = folded.rfind("://", 0, at)
    colon = folded.find(":", 0 if scheme < 0 else scheme + 3, at)
    if colon < 0 or colon + 1 >= at or word[colon + 1 : at] == "***":
        return word
    return f"{word[: colon + 1]}***{word[at:]}"


# A value the URL pass already masked keeps its tail (`pwd=***&x=1`, `***/a.mp4`; pre-QA r15).
_ALREADY_MASKED = re.compile(r"\*\*\*(?=[\s&;#/,)\]]|$)", re.MULTILINE)


_NAME_TAIL = re.compile(r"[^\w-]")
# How core writes a control character in NAS text (`formatting.escape_controls`, #604): a line
# break reaches the module as the two characters `\n`, so `a<LF>pin=1` arrives as `a\npin=1`.
# Each counts as a break between words, not as part of the name (QA round 2 on #808), and an
# item can start after one as after a space (pre-QA r43: `Zone [2]\npin=` too). A real backslash
# before the same letters counts as well: core leaves those as they are. Kept equal to core's
# `formatting._ANY_ESCAPE` by a test.
_CORE_ESCAPE = re.compile(r"\\(?:n|r|x[0-9a-f]{2}|u[0-9a-f]{4}|U[0-9a-f]{8})")


def _mask_items(text: str, pattern: re.Pattern[str] = _ITEM_NAME) -> str:
    # Read twice: with each core escape as written (`token\nfoo=` is one name, holding a
    # term), then in a copy with each written as spaces of its length, so the copy's offsets
    # are the text's and a name can start after one (`Zone [2]\npin=`, pre-QA r43). Each pass
    # masks from an item to the line's end, so the two together mask what either would
    # (pre-QA r44). Never a lookbehind for escapes: that made the pattern quadratic.
    once = _mask_found(text, pattern, text)
    return _mask_found(once, pattern, _CORE_ESCAPE.sub(lambda e: " " * len(e[0]), once))


def _mask_found(text: str, pattern: re.Pattern[str], scan: str) -> str:
    out: list[str] = []
    pos = 0
    for m in pattern.finditer(scan):
        if m.start() < pos or not _credential_term(text[m.start(1) : m.end(1)]):
            continue
        if _ALREADY_MASKED.match(text, m.end()):
            continue
        end = text.find("\n", m.end())
        end = len(text) if end < 0 else end
        out.append(text[pos : m.end()])
        out.append("***")
        pos = end
    out.append(text[pos:])
    return "".join(out)


_Handler = TypeVar("_Handler", bound=Callable[..., Awaitable[str]])


def _fold(key: object) -> str:
    # Percent-decoded first: `p%61ss` is `pass` (pre-QA r20).
    return unquote(str(key)).lower().replace("_", "").replace("-", "")


def _credential_term(name: str) -> bool:
    folded = _fold(name.strip())
    if folded in SECRET_NAMES or any(s in folded for s in SECRET_KEYS):
        return True
    # A name after a character outside the item boundaries (`{pin=`, `<pass=`, `“pin=`,
    # `user:pass=`) is read by its last word too (pre-QA r23).
    # Decoded first, so an encoded separator splits too (`x%2Epin=`, pre-QA r24).
    decoded = _CORE_ESCAPE.sub(" ", unquote(name))
    last = _NAME_TAIL.split(decoded)[-1]
    return last != decoded and _fold(last) in SECRET_NAMES


def is_secret(key: str) -> bool:
    folded = _fold(key)
    return folded in SECRET_NAMES or folded.endswith("key") or any(s in folded for s in SECRET_KEYS)


def _cut_quotes(text: str) -> str:
    """Each cut value masked to its line's end."""
    out, pos = [], 0
    for m in _OPEN_QUOTE.finditer(text):
        closed = len(m[3]) > 1 and m[3][-1] in _QUOTES
        if m.start() >= pos and is_secret(m[2]) and not closed:
            end = text.find("\n", m.end())
            out += [text[pos : m.start(3)], "***"]
            pos = len(text) if end < 0 else end
    return "".join([*out, text[pos:]])


def _masked_query(text: str) -> str:
    """``/video.cgi?user=admin&pwd=***``: each item whose name is a credential's
    (``is_secret``), then the core redaction's own forms (userinfo, its key list).

    Before the first ``?``, an item's value stops at ``/`` and whitespace, so the rest of a
    path is still shown (a URL's core names-mode pass may still take the rest of its path),
    and the core pass is names mode; from the ``?`` on it's a query, and full mode masks
    ``sid``, ``otp_code`` and the rest without a ``://`` (pre-QA r13, r14, r15)."""

    def mask(m: re.Match[str]) -> str:
        return f"{m[1]}{m[2]}=***" if is_secret(m[2]) else m[0]

    head, sep, query = text.partition("?")
    head = redact_secrets(_PATH_ITEM.sub(mask, head), names=True)
    if not sep:
        return head
    return head + redact_secrets(_QUERY_ITEM.sub(mask, sep + query))


def mask_reply(text: str) -> str:
    """A tool's whole reply with every URL's query credentials and login masked, and every
    ``name=value`` item named by a credential term, then core's names pass line by line:
    the module's one point for text the
    fixed columns show as DSM sent it (a log's text, a camera's model; pre-QA r12)."""

    def read(text: str) -> list[str]:
        text = _URL.sub(lambda m: _masked_query(m[0]), text)
        # With the reply's names pass (`server/replies.py`), which runs after this one and
        # reads text past a cut (`@-cam`, pre-QA r2 on #911), so the union holds after it too.
        return [redact_secrets(_mask_line(line), names=True) for line in text.split("\n")]

    # Read with each cut quoted value masked (#911 item 5) and as before, line by line (the
    # cut keeps every line break): the cut can drop text a login's reading needs
    # (`admin:x&pwd="y@host`, pre-QA r1 on #911), so where the two differ the line is
    # masked from the first difference, and nothing shows that the reading before hides.
    return "\n".join(map(_union, read(_cut_quotes(text)), read(text)))


def _union(one: str, other: str) -> str:
    """Two readings of a line: the same, or masked from where they first differ to the end
    (fails closed: neither can show what the other hides)."""
    if one == other:
        return one
    same = 0
    for a, b in zip(one, other, strict=False):
        if a != b:
            break
        same += 1
    return f"{one[:same].rstrip('*')}***"


def _mask_logins(text: str) -> str:
    # The whole word first (`user:pass@rtsp://…`), then each piece from a scheme on (pre-QA r35).
    return _WORD.sub(
        lambda m: "".join(map(_mask_bare_login, _SCHEME_START.split(_mask_bare_login(m[0])))),
        text,
    )


def _mask_line(line: str) -> str:
    """One line, its items and its logins masked. Either pass can take the other's anchor: a
    login read first takes an item's name (`user:admin;password=P@ss`), an item read first
    cuts a login's password short (`admin:hunter2;pwd=x@host`). So both orders are read, and
    where they differ the line is masked from the first difference to its end (fails closed,
    pre-QA r37)."""
    items_first = _mask_logins(_mask_items(_mask_items(line), _COLON_NAME))
    logins_first = _mask_items(_mask_items(_mask_logins(line)), _COLON_NAME)
    return _union(items_first, logins_first)


# Handlers whose reply isn't NAS text: masking would rewrite a local path (pre-QA r13).
UNMASKED = frozenset({"get_camera_image", "download_recording"})


def masked(handler: _Handler) -> _Handler:
    """A tool handler's reply goes through ``mask_reply``: every handler but
    ``get_camera_image`` and ``download_recording``, whose replies hold a local path that
    masking would rewrite (``UNMASKED``; their file names never hold a credential item, see
    ``local_name``, and the camera's name goes through ``camera_label``). Guard:
    ``TestRound12``."""

    @functools.wraps(handler)
    async def wrapper(*args: Any, **kwargs: Any) -> str:
        return mask_reply(await handler(*args, **kwargs))

    wrapper.__masked__ = True  # type: ignore[attr-defined]
    return wrapper  # type: ignore[return-value]


def _field_query(value: str) -> str:
    """A path or URL field's value, its query credentials masked; one holding a credential's
    quoted value cut at a space (#911 item 5) is hidden whole: masking only from the cut
    drops text a login's reading needs later (`admin:x&pwd="y@host`, pre-QA r1 on #911)."""
    return "***" if _cut_quotes(value) != value else _masked_query(value)


def _shown_value(key: object, value: Any, pathlike: bool = False) -> Any:
    """A path or URL field's text with any credential in its query masked: in a list or a
    dict under such a field too (``pathList``, ``urls: {main: …}``), at any depth; and any
    text holding a URL or a query, whatever its field is named (``rtspAddress``, pre-QA r9)."""
    if isinstance(value, str) and ("://" in value or _QUERY_START.search(value)):
        return _field_query(value)
    pathlike = pathlike or any(p in _fold(key) for p in _PATHLIKE)
    if not pathlike:
        if isinstance(value, str):
            # Other text: an `&k=` or `;k=` item named by a credential term (`password`,
            # `pin`), not by the `*key` rule, which would take `hotkey=F1` (pre-QA r11).
            return _TEXT_ITEM.sub(
                lambda m: f"{m[1]}{m[2]}=***" if _credential_term(m[2]) else m[0], value
            )
        return value
    if isinstance(value, str):
        return _field_query(value)
    if isinstance(value, list):
        return [_shown_value(key, v, True) for v in value]
    if isinstance(value, dict):
        return {k: _shown_value(k, v, True) for k, v in value.items() if not is_secret(str(k))}
    return value


def shown_items(obj: dict[str, Any]) -> list[tuple[str, Any]]:
    """A dict's fields that may be shown: a credential's never is, in any tool (spec)."""
    return [(k, _shown_value(k, v)) for k, v in obj.items() if not is_secret(k)]


def _without_secrets(value: object) -> object:
    if isinstance(value, str):
        # A URL in a list or at any depth, whatever field holds it (pre-QA r10).
        return _shown_value("", value)
    if isinstance(value, dict):
        return {
            k: _shown_value(k, _without_secrets(v))
            for k, v in value.items()
            if not is_secret(str(k))
        }
    if isinstance(value, list):
        return [_without_secrets(v) for v in value]
    return value


def api_name(short: str) -> str:
    return SS + short


def require_installed(client: DsmClient, operation: str, api: str) -> None:
    """``api_not_found`` when Surveillance Station (or this API of it) isn't there."""
    if INFO_API not in client.apis:
        error_response(
            ErrorCode.API_NOT_FOUND,
            f"{operation} failed: Surveillance Station isn't installed on this NAS.",
            retryable=False,
            suggestion=NOT_INSTALLED,
        )
    if api not in client.apis:
        error_response(
            ErrorCode.API_NOT_FOUND,
            f"{operation} failed: {api} isn't available in this Surveillance Station.",
            retryable=False,
            suggestion="It may need a newer Surveillance Station; check Package Center.",
        )


async def raw_call(
    client: DsmClient, short: str, method: str, params: dict[str, Any] | None = None
) -> Any:
    """One request at its pinned version; DSM errors are raised as they are."""
    return await client.request(
        api_name(short), method, version=VERSIONS[(short, method)], params=params
    )


async def user_priv(client: DsmClient, operation: str) -> int | None:
    """This account's privilege level right now (never cached), or None if unreadable. An
    ``Info GetInfo`` that answers 105 refuses ``operation``: the account has no DSM
    application privilege for Surveillance Station (#810)."""
    try:
        data = await raw_call(client, "Info", "GetInfo")
    except SynologyError as e:
        if e.code == 105:
            refuse_no_app(operation)
        # Unreadable, so the caller's general answer stands (pre-QA r8).
        logger.debug("Info GetInfo failed while checking userPriv: %r", e)
        return None
    except httpx.TransportError as e:
        # A timeout here never replaces the 105 or the empty list it's explaining (pre-QA r8).
        logger.debug("Info GetInfo failed while checking userPriv: %r", e)
        return None
    value = data.get("userPriv") if isinstance(data, dict) else None
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def refuse_no_app(operation: str) -> NoReturn:
    """No DSM application privilege for Surveillance Station: every call answers 105 (and
    ``HomeMode GetInfo`` 160, mapped in ``core/surveillance_errors.py``), #810."""
    error_response(
        ErrorCode.PERMISSION_DENIED,
        f"{operation} failed (DSM error 105): {NO_APP_PRIVILEGE}.",
        retryable=False,
        suggestion=NO_APP_PRIVILEGE_ADVICE,
    )


def refuse_no_profile(operation: str) -> NoReturn:
    error_response(
        ErrorCode.PERMISSION_DENIED,
        f"{operation} failed: {NO_PROFILE}",
        retryable=False,
        suggestion="An administrator assigns a privilege profile in Surveillance Station.",
    )


async def refuse_permission(client: DsmClient, operation: str) -> NoReturn:
    """A 105: no DSM application privilege, no profile at all, or a profile that doesn't
    allow this."""
    if await user_priv(client, operation) == 0:
        refuse_no_profile(operation)
    error_response(
        ErrorCode.PERMISSION_DENIED,
        f"{operation} failed: this account's Surveillance Station privilege profile doesn't "
        "allow it (DSM error 105).",
        retryable=False,
        suggestion=(
            "An administrator can change the account's privilege profile in Surveillance "
            "Station: User > Edit > Privilege profile."
        ),
    )


async def call(
    client: DsmClient,
    operation: str,
    short: str,
    method: str,
    params: dict[str, Any] | None = None,
    *,
    stall_raises: bool = False,
) -> Any:
    """A call the tool can't do without: any DSM error fails the tool. A 105 never
    re-authenticates (the client's rule) and becomes ``permission_denied``. With
    ``stall_raises``, a proxy's stall (``proxy_stall``) is raised as it is, for a caller
    that keeps what it has read (the log's later pages)."""
    require_installed(client, operation, api_name(short))
    try:
        return await raw_call(client, short, method, params)
    except SynologyError as e:
        if stall_raises and proxy_stall(e):
            raise
        if e.code == 105:
            if (short, method) == ("Info", "GetInfo"):
                refuse_no_app(operation)  # no need to ask it again (#810)
            await refuse_permission(client, operation)
        synology_error_response(operation, e)


class Notes(list[str]):
    """A tool's section notes, and why its later sections aren't asked once one got no
    answer: carried as state, never read back from a note's text (QA r1 on #808)."""

    skip: str | None = None


async def optional(
    client: DsmClient,
    notes: Notes,
    label: str,
    short: str,
    method: str,
    params: dict[str, Any] | None = None,
) -> Any:
    """A section the tool can do without: on any DSM error, an HTTP error, a reply that
    isn't DSM's or no answer at all, None and a note (spec). After no answer (a timeout, a
    dropped or refused connection), the tool's later sections aren't asked: each would
    wait as long again (pre-QA r7, as Storage's sections)."""
    if api_name(short) not in client.apis:
        notes.append(f"{label}: not available in this Surveillance Station")
        return None
    if notes.skip:
        notes.append(f"{label}: not asked ({notes.skip})")
        return None
    try:
        return await raw_call(client, short, method, params)
    except SynologyError as e:
        logger.debug("%s %s/%s failed: %s", label, short, method, e)
        if e.code == 105:
            notes.append(f"{label}: this account's privilege profile doesn't allow it")
        elif e.code in (103, 104):
            notes.append(f"{label}: not available in this Surveillance Station version")
        else:
            # A proxy's 502/503/504 or its own page is how a proxy reports the same stall
            # (#282): nothing more is sent, as for no answer (pre-QA r8, as Storage).
            stall = proxy_stall(e)
            if stall:
                notes.skip = _NO_ANSWER
            notes.append(f"{label}: couldn't be read ({failure(e)})")
        return None
    except httpx.TransportError as e:
        # The error's type only, never its text.
        logger.debug("%s %s/%s got no answer: %r", label, short, method, e)
        if isinstance(e, NOT_SENT):
            # The request never reached DSM: later notes say so, as Storage's (#661).
            notes.skip = _UNREACHED
            notes.append(f"{label}: the NAS couldn't be reached ({type(e).__name__})")
        else:
            notes.skip = _NO_ANSWER
            notes.append(f"{label}: no answer ({type(e).__name__})")
        return None


def proxy_stall(e: SynologyError) -> bool:
    """A proxy's 502/503/504, or a page that isn't DSM's reply: the NAS behind it didn't
    answer in time (#282). A reply DSM sent that can't be read safely isn't one."""
    return (isinstance(e, DsmHttpError) and e.status in (502, 503, 504)) or (
        isinstance(e, DsmReplyError) and e.retryable
    )


# A request that never reached DSM: its note says the NAS couldn't be reached. Storage's
# list (#442 tracks one shared predicate).
NOT_SENT = (
    httpx.ConnectError,
    httpx.ConnectTimeout,
    httpx.PoolTimeout,
    httpx.ProxyError,
    httpx.UnsupportedProtocol,
    httpx.LocalProtocolError,
)
# A later section's own note says it wasn't asked and why; a stalled one doesn't claim a later
# section exists, since the last one has none (QA round 2 on #808).
_NO_ANSWER = "the NAS didn't answer an earlier request"
_UNREACHED = "the NAS couldn't be reached for an earlier request"


async def list_all_cameras(client: DsmClient, operation: str) -> list[dict[str, Any]]:
    """Every camera this account can see (Camera List v9, which sends no total)."""
    data = await call(client, operation, "Camera", "List")
    return dicts(as_dict(data).get("cameras"))


async def cameras_or_refuse(client: DsmClient, operation: str) -> list[dict[str, Any]]:
    """The cameras, refusing when the list is empty because the account has no profile."""
    cams = await list_all_cameras(client, operation)
    if not cams and await user_priv(client, operation) == 0:
        refuse_no_profile(operation)
    return cams


def camera_label(cam: dict[str, Any]) -> str:
    # Errors are raised past ``masked``, so a name in one is masked here (pre-QA r13).
    name = cam.get("newName") or cam.get("name")
    return mask_reply(f"{text(cam.get('id'))} ({text(name) if name else '?'})")


def check_camera_id(operation: str, param: str, value: object) -> int:
    """A camera id as the tool takes it: a whole number, not a boolean.

    The tools' ``CameraId`` refuses anything else first; this guards a direct caller."""
    if isinstance(value, bool) or not isinstance(value, int):
        error_response(
            ErrorCode.INVALID_PARAMETER,
            f"{operation} failed: {param} must be a camera id (a whole number) from list_cameras.",
            retryable=False,
            param=param,
            suggestion=NoSuggestion("the message says where ids come from"),
        )
    return value


async def resolve_cameras(
    client: DsmClient, operation: str, param: str, ids: list[int]
) -> list[dict[str, Any]]:
    """The cameras asked for, checked against Camera List first.

    Surveillance Station answers an unknown id with an empty list, an invented status row
    or a 401, depending on the call (spec, "Unknown camera IDs"), so it's never sent one.
    """
    return (await resolve_cameras_and_list(client, operation, param, ids))[0]


async def resolve_cameras_and_list(
    client: DsmClient, operation: str, param: str, ids: list[int]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """`resolve_cameras`, with the whole Camera List beside them (a local file name is
    checked against every camera's, `cameras.local_name`)."""
    for value in ids:
        check_camera_id(operation, param, value)
    cams = await cameras_or_refuse(client, operation)
    # By the id's text: a Surveillance Station sending `"4"` matches 4 (QA round 2 on #808).
    by_id = {str(c.get("id")): c for c in cams}
    unknown = [i for i in dict.fromkeys(ids) if str(i) not in by_id]
    if unknown:
        valid = [str(c.get("id")) for c in cams]
        shown = ", ".join(camera_label(c) for c in cams) if cams else "none"
        what = ", ".join(str(i) for i in unknown)
        error_response(
            ErrorCode.NOT_FOUND,
            f"{operation} failed: no camera with id {what} in Surveillance Station. "
            f"Cameras: {shown}.",
            retryable=False,
            param=param,
            value=unknown[0] if len(unknown) == 1 else unknown,
            valid=valid,
            suggestion="Use an id from list_cameras.",
        )
    return [by_id[str(i)] for i in dict.fromkeys(ids)], cams


# --- times ------------------------------------------------------------------------


def _invalid_time(
    operation: str, param: str, value: str, expected: str, suggestion: str | None = None
) -> NoReturn:
    error_response(
        ErrorCode.INVALID_PARAMETER,
        f"{operation} failed: {param} isn't a time this tool reads ({expected}).",
        retryable=False,
        param=param,
        value=value,
        suggestion=suggestion or NoSuggestion("the message gives the accepted form"),
    )


# 9999-12-31 23:59:59 UTC, the last time utc() can write on Linux and macOS; Windows'
# gmtime_s stops at 3000, where utc() shows the number itself (it catches the OSError).
_LAST_EPOCH = 253402300799


def _date_only(text: str) -> bool:
    try:
        date.fromisoformat(text)
    except ValueError:
        return False
    return True


def parse_utc(operation: str, value: str | None, *, param: str, end: bool = False) -> int | None:
    """An ISO 8601 time as UTC epoch seconds; no zone means UTC (as search_files). A date
    alone as ``end`` means that day's last second, so a one-day range is the whole day
    (pre-QA r6: ``start=end="2026-12-01"`` found nothing)."""
    if value is None or not value.strip():
        return None
    # The module's own replies write `2026-12-02 04:20:50 UTC` (pre-QA r22). The word is
    # dropped, not replaced: `2026-12-02+00:00` reads as a naive midnight (pre-QA r23), and with
    # no zone the time is UTC anyway, so a date alone keeps the end-of-day rule.
    text = _UTC_WORD.sub("", value.strip())
    if date_with_zone(text):
        _invalid_time(operation, param, value, f"a date with a zone; {DATE_WITH_ZONE_FIX}")
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        _invalid_time(operation, param, value, f"ISO 8601, e.g. {ZONED_EXAMPLE}", NO_ZONE_MEANS_UTC)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    if end and _date_only(text):
        dt += _LAST_SECOND
    epoch = int(dt.timestamp())
    if epoch < 0 or epoch > _LAST_EPOCH:
        _invalid_time(operation, param, value, "a time from 1970 to 9999")
    return epoch


LOG_TIME = "%Y/%m/%d %H:%M:%S"
_UTC_WORD = re.compile(r"\s*\bUTC$", re.IGNORECASE)
_LAST_SECOND = timedelta(days=1, seconds=-1)


def parse_nas_clock(
    operation: str, value: str | None, *, param: str, end: bool = False
) -> datetime | None:
    """A NAS clock time with no zone: ``2026/12/01 22:00:00`` or ISO 8601 without a zone.

    A time with a zone is refused, so a UTC time from list_recordings can't be read
    hours off by mistake (spec, "Times"). A date alone (``2026/12/01``, ``2026-12-01``) as
    ``end`` means that day's last second, as in ``parse_utc``.
    """
    if value is None or not value.strip():
        return None
    # A reply's `... UTC` time reads as one with a zone, so it's refused as one (pre-QA r22).
    text = value.strip()
    # A date with an offset after it reads as a time of day in fromisoformat: a zone too (#997).
    if _UTC_WORD.search(text) or date_with_zone(text):
        _zone_refused(operation, param, value)
    for fmt in (LOG_TIME, "%Y/%m/%d %H:%M"):
        try:
            return datetime.strptime(text, fmt)  # noqa: DTZ007 - the NAS's own clock
        except ValueError:
            pass
    try:
        day = datetime.strptime(text, "%Y/%m/%d")  # noqa: DTZ007 - the NAS's own clock
    except ValueError:
        pass
    else:
        return day + _LAST_SECOND if end else day
    if _date_only(text):
        day = datetime.fromisoformat(text)
        return day + _LAST_SECOND if end else day
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        _invalid_time(
            operation, param, value, "the NAS's clock, 2026/12/01 22:00:00 or 2026-12-01T22:00"
        )
    if dt.tzinfo is not None:
        _zone_refused(operation, param, value)
    return dt


def _zone_refused(operation: str, param: str, value: str) -> NoReturn:
    error_response(
        ErrorCode.INVALID_PARAMETER,
        f"{operation} failed: {param} is a time in the NAS's own clock, with no zone; "
        "this one has a zone.",
        retryable=False,
        param=param,
        value=value,
        suggestion=(
            "Give the NAS's local time without a zone (the log shows it that way), "
            "e.g. 2026-12-01T22:00."
        ),
    )


def check_order(operation: str, start: object, end: object) -> None:
    if start is not None and end is not None and start > end:  # type: ignore[operator]
        error_response(
            ErrorCode.INVALID_PARAMETER,
            f"{operation} failed: start is after end.",
            retryable=False,
            param="start",
            suggestion=NoSuggestion("the message says which way round they go"),
        )


def utc(epoch: object) -> str:
    """UTC epoch seconds as '2026-12-02 04:17:59 UTC', the zone on every time: an unlabeled
    UTC time reads as local time (#137, as ``format_timestamp``); anything else is '—'."""
    if isinstance(epoch, (int, float)) and not isinstance(epoch, bool) and epoch > 0:
        try:
            return datetime.fromtimestamp(epoch, tz=UTC).strftime("%Y-%m-%d %H:%M:%S UTC")
        except (ValueError, OverflowError, OSError):
            return str(epoch)  # not seconds (a millisecond value, say): shown as sent
    return "—"


def utc_stamp(epoch: float) -> str:
    """For a file name: '20261202T042050Z' (no colons, which Windows refuses)."""
    return datetime.fromtimestamp(epoch, tz=UTC).strftime("%Y%m%dT%H%M%SZ")


def duration(seconds: object) -> str:
    """'1m 50s', '30m 0s', '1h 2m 3s'."""
    if not isinstance(seconds, (int, float)) or isinstance(seconds, bool) or seconds < 0:
        return "—"
    if isinstance(seconds, float) and not math.isfinite(seconds):  # JSON's Infinity, NaN
        return str(seconds)  # shown as sent, never int()'d (an int is always finite)
    s = int(seconds)
    h, rest = divmod(s, 3600)
    m, sec = divmod(rest, 60)
    if h:
        return f"{h}h {m}m {sec}s"
    if m:
        return f"{m}m {sec}s"
    return f"{sec}s"


def size(value: object) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return "—"
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    try:
        return format_size(int(value))
    except OverflowError:  # past a float's range (pre-QA r31): shown as sent
        return str(value)


def text(value: object) -> str:
    """A DSM value in a fixed column: a dict or list as ``value_text`` writes it, credential
    members left out (a field DSM might send as an object one day, pre-QA r34), '—' for none."""
    if isinstance(value, (dict, list, bool)):  # a bool as yes or no, as value_text writes it
        return value_text(value)
    return "—" if value is None or value == "" else str(value)


def value_text(value: object) -> str:
    """Any other field's value, as DSM sent it."""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, (dict, list)):  # credentials left out at any depth
        return json.dumps(_without_secrets(value), separators=(", ", ": "), ensure_ascii=False)
    if value == "" or value is None:
        return "—"
    return str(value)


def guide_pair(
    key: str,
    value: object,
    labels: dict[str, str],
    values: dict[str, dict[int, str]] | None = None,
) -> tuple[str, str]:
    """A field under the guide's description of it, its value by the guide's name for it
    when the guide lists one; a field the guide doesn't document keeps DSM's name and its
    value is marked (#811, ``guide.py``)."""
    label = labels.get(key)
    if label is None:
        return key, f"{value_text(value)} {UNDOCUMENTED}"
    names = (values or {}).get(key)
    if names is not None:
        code = value if isinstance(value, int) and not isinstance(value, bool) else None
        if isinstance(value, str) and value.isascii() and value.isdigit():
            code = int(value)
        if code is not None:
            # A value the guide's list doesn't name is shown as sent, marked.
            return label, names.get(code, f"{value_text(value)} {UNDOCUMENTED}")
    return label, value_text(value)


def inline_fields(
    obj: dict[str, Any],
    labels: dict[str, str],
    skip: tuple[str, ...] = (),
    values: dict[str, dict[int, str]] | None = None,
) -> str:
    """An object's fields on one line, ``label: value`` each, as ``guide_pair`` writes
    them, credentials left out."""
    return ", ".join(
        "{}: {}".format(*guide_pair(k, v, labels, values))
        for k, v in shown_items(obj)
        if k not in skip
    )


def other_fields(
    obj: dict[str, Any],
    known: set[str],
    labels: dict[str, str],
    prefix: str = "",
    values: dict[str, dict[int, str]] | None = None,
) -> list[tuple[str, str]]:
    """Every field not already shown, as ``guide_pair`` writes it, credentials left out:
    the ones the guide documents first, then the rest, each in the order DSM sent them."""
    rest = [(k, v) for k, v in shown_items(obj) if k not in known]
    ordered = [kv for kv in rest if kv[0] in labels] + [kv for kv in rest if kv[0] not in labels]
    pairs = []
    for key, value in ordered:
        label, shown = guide_pair(key, value, labels, values)
        pairs.append((f"{prefix}{label}", shown))
    return pairs


def named(table: dict[int, str], value: object, unknown: str = "status") -> str:
    """A number DSM sends as its name, or '<unknown> N' when the table doesn't have it
    ('N' alone when ``unknown`` is empty)."""
    if isinstance(value, int) and not isinstance(value, bool) and value in table:
        return table[value]
    if value is None or value == "":
        return "—"
    return f"{unknown} {text(value)}" if unknown else text(value)


def codec(value: object) -> str:
    return named(CODECS, value, "codec")


def brand_model(cam: dict[str, Any]) -> str:
    shown = " ".join(text(cam.get(k)).strip() for k in ("vendor", "model") if cam.get(k))
    return shown.strip() or "—"


def address(cam: dict[str, Any]) -> str:
    ip, port = cam.get("ip"), cam.get("port")
    if not ip:
        return "—"
    ip_text = text(ip)
    host = f"[{ip_text}]" if ":" in ip_text and isinstance(ip, str) else ip_text  # IPv6, as a URL
    return f"{host}:{text(port)}" if port not in (None, "", 0) else ip_text


def kept(cam: dict[str, Any]) -> str:
    """'30 days', '10 GB', both, or 'no limit' (spec, list_cameras)."""
    parts = []
    if cam.get("enableRecordingKeepDays"):
        parts.append(f"{value_text(cam.get('recordingKeepDays'))} days")
    if cam.get("enableRecordingKeepSize"):
        parts.append(f"{value_text(cam.get('recordingKeepSize'))} GB")
    return ", ".join(parts) or "no limit"


def pre_post(cam: dict[str, Any]) -> str:
    return f"{value_text(cam.get('preRecordTime'))} s / {value_text(cam.get('postRecordTime'))} s"


# --- schedules ----------------------------------------------------------------------

_DAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]
# A camera's recordSchedule digits (guide, Camera List v9: 48 × 7 half-hours).
RECORD_TYPES = {
    "0": "no recording",
    "1": "continuous",
    "2": "motion detection",
    "3": "custom detection 1",
    "4": "custom detection 2",
}
# Home Mode's mode_schedule: 1 is Home Mode on (inferred: the guide defines only the
# recording schedule's digits).
HOME_TYPES = {"0": "off", "1": "on"}
# A Home Mode plan that's all 0 has no switching times set (inferred: the real NAS has Home
# Mode on with the schedule enabled and this plan, next switch -1), which "off, all week" could
# read as Home Mode held off all week (ss2 live round: a tester couldn't tell which).
# Only the whole-week line changes: a day's "off" runs stay as they are.
HOME_WHOLE_WEEK = {"0": "no times set"}


def _clock(slot: int) -> str:
    return f"{slot // 2:02d}:{30 * (slot % 2):02d}"


def schedule_lines(
    plan: object, types: dict[str, str], whole_week: dict[str, str] | None = None
) -> list[str]:
    """A weekly half-hour plan (48 digits a day, Sunday first: inferred from DSM's other
    weekly plans) as one line for a plan that's the same all week, else one per day with
    its runs ('00:00–08:00 motion detection, 08:00–24:00 continuous'). ``whole_week`` gives
    the one line's own text for a digit, in place of '<type>, all week'."""
    text = str(plan or "")
    if len(text) != 48 * 7:
        return [f"unreadable ({len(text)} digits, expected {48 * 7})"]
    # A digit the table doesn't know (a type a newer Surveillance Station adds) is shown
    # as its number, the rest of the plan still read (pre-QA r7).
    types = {d: types.get(d, f"type {d}") for d in set(text)}
    if len(set(text)) == 1:
        if whole_week and text[0] in whole_week:
            return [whole_week[text[0]]]
        return [f"{types[text[0]]}, all week"]
    lines = []
    for day, name in enumerate(_DAYS):
        slots = text[day * 48 : (day + 1) * 48]
        runs, start = [], 0
        for i in range(1, 49):
            if i == 48 or slots[i] != slots[start]:
                end = "24:00" if i == 48 else _clock(i)
                runs.append(f"{_clock(start)}–{end} {types[slots[start]]}")
                start = i
        lines.append(f"{name}: {', '.join(runs)}")
    return lines


def schedule_pairs(
    label: str,
    plan: object,
    types: dict[str, str],
    indent: str = "  ",
    whole_week: dict[str, str] | None = None,
) -> list[tuple[str, str]]:
    """``schedule_lines`` as key-value pairs: one plan for the whole week on the label's own
    line, else ``by day`` and a line per day, keyed by the day."""
    lines = schedule_lines(plan, types, whole_week)
    if len(lines) == 1:
        return [(label, lines[0])]
    pairs = [(label, "by day")]
    for line in lines:
        day, _, runs = line.partition(": ")
        pairs.append((f"{indent}{day}", runs))
    return pairs
