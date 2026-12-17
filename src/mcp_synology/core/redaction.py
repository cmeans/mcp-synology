"""Redact secrets embedded in URLs before they reach tool output or logs (#143).

Private BitTorrent trackers put a personal passkey in the announce URL
(``/announce/<passkey>`` or ``?passkey=``), and download sources can carry
``user:pass@`` or tokens in the query. DSM hands these back verbatim, so
anything that shows a tracker URL or a task's source URI must pass it through
here first.

Rules, chosen so the host stays visible and nothing secret-shaped survives:

- userinfo becomes ``***@``: found by a scan inside each URL match (a 256-character window after
  its ``://``, ending at the next ``://``), ending at the first ``@`` followed by a whole host,
  else the last ``@`` before a host. So a password holding a ``/``, ``#`` or ``@`` is masked,
  unless an ``@`` in it is followed later by a ``/``, ``?`` or ``#`` (that reads as
  ``https://u:p@medium.com/@name``). A URL match ends at whitespace, a quote, ``<``, ``>`` or a
  comma before another URI, so a password with a space or a quote isn't masked
- ``&key=value`` and ``;key=value`` items glued to the host (``c&token=…``) or in a path are masked
  as a query's; nothing else after the host is (#466)
- every query value becomes ``***`` (keys are kept); a bare query item becomes ``***``
- path parameters (``;key=value``) are masked like query items
- a token inside a path segment becomes ``***``: a run of ``[A-Za-z0-9_-]`` holding
  an alphanumeric stretch of 16+ characters with both a letter and a digit
  (``<passkey>.torrent`` becomes ``***.torrent``), or a UUID. Names made of short
  words, like ``announce`` or ``ubuntu-24-04-desktop-amd64``, are kept
- the fragment is dropped
- a wrapped link (``thunder://``, ``flashget://``, ``qqdl://`` with a base64 body) is masked
  whole; an opaque link's query (``ed2k:foo?token=…``, ``ed2k:foo&token=…``) is masked
- a magnet keeps only ``xt`` / ``dn`` / ``xl`` / ``kt`` as they are, redacts its
  URL-valued parameters in turn, and masks every other value. A tracker URL
  pasted unencoded splits on ``&``, so its own query items land at the top level

Task titles get their own, narrower pass (``redact_title``): DSM titles an HTTP
task with the tail of its URL, query string included (``file.bin&_sid=...``).

``redact_secrets`` is narrower still: it masks credentials and nothing else (URL userinfo,
known credential parameters, wrapped download links), so it can run over any text the server
sends without hiding what a reply is for, such as a Photos share link (#514).

Every pattern here runs in linear time: schemes are at most 32 characters, lookaheads are
bounded, and the userinfo scan looks at a fixed window after each ``://`` (#465).
"""

from __future__ import annotations

import json
import re
from bisect import bisect_right
from collections import Counter
from functools import partial
from typing import TYPE_CHECKING
from urllib.parse import quote, unquote_plus, urlsplit, urlunsplit

if TYPE_CHECKING:
    from collections.abc import Callable

MASK = "***"

_TOKEN_RUN = re.compile(r"[A-Za-z0-9_-]{16,}")
_ALNUM_CHUNK = re.compile(r"[A-Za-z0-9]{16,}")
_UUID = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
_HAS_LETTER = re.compile(r"[A-Za-z]")
_HAS_DIGIT = re.compile(r"[0-9]")

# Magnet parameters whose values are URLs (trackers, web seeds, sources).
_MAGNET_URL_KEYS = frozenset({"tr", "ws", "as", "xs"})
# Magnet parameters shown as they are: info hash, name, length, keywords.
_MAGNET_SAFE_KEYS = frozenset({"xt", "dn", "xl", "kt"})

# A URL scheme, bounded so a long run of letters can't be rescanned from every position (#465:
# 60,000 letters before a `://` took 2.9 s unbounded).
_SCHEME = r"[A-Za-z][A-Za-z0-9+.-]{0,31}"
# Schemes whose links carry no host or query to keep: a wrapped link (`thunder://<base64>`, which
# hides a whole URL, credentials included). Wrapped links
# are masked whole (#458, #514 Q4).
_WRAPPED = ("thunder", "flashget", "qqdl")
# ed2k without `//` is a link only right after a comma (#466: `ftp://h/a,ED2K:foo?token=…`): a
# name like `My ed2k:Song#1.mp3` isn't one.
_OPAQUE_START = r"(?i:magnet):\?|(?:(?<=,)|(?<=,\s))(?i:ed2k):"

# A URL or magnet inside free text. A comma ends a match only where another URI
# starts after it (#397; create_download also splits at `thunder:`-style links): a comma
# inside a URL (`/a,b.iso?token=…`) is part of it, and v1 Task.create's list is comma-separated.
# Quotes end a match for DS2's JSON-encoded list; a comma at the end of a match (a
# URL in prose: "see https://…, then") is left out of it.
_URL_CHAR = (
    r"""(?:[^\s,"'<>]"""
    rf"""|,(?!\s{{0,16}}(?:{_SCHEME}://|(?i:magnet|ed2k):)))"""
)
# An ed2k link after such a comma is a URI of its own, so it's matched
# here too, or its query would stay as it is (#466: `ftp://h/a,ED2K:foo?token=…`).
_URL_IN_TEXT = re.compile(rf"""(?:{_OPAQUE_START}|{_SCHEME}://){_URL_CHAR}+(?<!,)""")

# A whole host after an `@`, as userinfo ends: a name (IDN too) or a bracketed address, maybe a
# port, then the end of the authority. An `@` later in the path or the prose isn't followed by
# one (`https://u:p@h/@name`, `… mail bob@c.example/x`: the first `@` is the one that counts).
_WHOLE_HOST = re.compile(r"""(?:\[[\w:.%]+\]|[\w.\-~%]+)(?::\d*)?(?=[/?#,\s"'<>]|$)""")
# `&key=value` in a URL's path, or in an opaque link before any `?`: a query that lost its `?`,
# as when a comma split a URL (#466).
_AMP_ITEM = re.compile(r"&([^\s=&?;#/]+)=[^\s&;#/]*")
# The same, in an authority: `&` or `;` (`b://c&token=…`, `https://h;sid=…`).
_NETLOC_ITEM = re.compile(r"([&;])([^\s=&?;#/]+)=[^\s&;#/]*")

# Wrapped links in free text, masked whole with their scheme kept.
# Real Thunder, FlashGet and QQDL links always have `//`: without it, `Thunder:Live` is a name.
# Started where a URL scheme can start (not after a scheme character, as `redact_urls` reads
# it), the body standard or URL-safe base64, ending at anything else.
_WRAPPED_IN_TEXT = re.compile(
    r"""(?i)(?<![A-Za-z0-9+])(thunder|flashget|qqdl)(://|%3A%2F%2F)"""
    r"""[A-Za-z0-9+=\-_%][A-Za-z0-9+/=\-_%]*"""
)
# A wrapped link's body: base64, not starting with `/` (so `//` is the separator, never body).
_WRAPPED_BODY = re.compile(r"//[A-Za-z0-9+=\-_%][A-Za-z0-9+/=\-_%]*")

# Credential parameters, as a query or form item after `?`, `&` or `;`, or as a JSON member.
# The keys DSM and this server use for a password, a session, a 2FA code or device, and the
# passkeys private trackers put in a URL. Case is ignored.
_CREDENTIAL_KEYS = (
    "passwd|password|pwd|_sid|sid|synotoken|otp_code|device_id|passkey|authkey|"
    "torrent_pass|token|access_token|api_key|api-key|apikey|did"
)
# A key may carry a prefix ending in `_` (`refresh_token`, `user_password`), never letters
# alone (`insid`, `passwordless` are other words).
# A paging cursor (`page_token`, `next_token`) is no credential: a model told it's `***` would
# page wrongly (QA round 1 on #680).
_PAGING = r"(?!(?:next[_-])?(?:page|next|continuation|cursor)[_-]token\b)"
_KEY = rf"{_PAGING}(?:[A-Za-z0-9]{{1,32}}[_-]){{0,3}}(?:{_CREDENTIAL_KEYS})"
# Only where query or form syntax puts an item: after `?`, `&` or `;`. A bare `sid=1.pdf` or
# `/share/token=abc/file.txt` is a name (decided in pre-QA r6 on #514); a logged form body is
# masked by parameter name (`transport._log_safe`). A prefix joins with `_` or `-` (`access-token`).
_CREDENTIAL_PARAM = re.compile(rf"""(?i)(?<=[?&;])({_KEY}=)("[^"\n]*"?|'[^'\n]*'?|[^\s&;#"'<>]+)""")
# Names mode's credential pass reads a URL's query items only inside a match of this: as
# `_URL_IN_TEXT`, but where a credential key's `=` (after `?`, `&` or `;`, as
# `_CREDENTIAL_PARAM` reads one) is followed by a quote, its value runs to the closing quote,
# whatever follows it, or unclosed to the line's end, and the URL goes on after it. So a
# credential's quoted value is read as the full pass reads it; with `_URL_IN_TEXT` the match
# ended at the quote and `?password="hunter2"` was shown (#809). Any other quote still ends the
# URL, as before: a quoted URL in prose (`'…?ref=' to '/v/a;sid=1.mkv'`) keeps the names after it
# (pre-QA r1 on #809's narrowed fix). A URL's trailing comma is prose, as in `_URL_IN_TEXT`, except
# at a line's end, where an unclosed value takes it: without that, the match gave the value back
# and `?password="a,` was shown (pre-QA r2). A credential key with an empty value right before the
# URL's own closing quote reads that quote as opening its value, and the URL goes on past the
# next quote: what follows on the line is masked as the full pass masks it (declared on #809).
_URL_WITH_QUOTED_VALUES_NAMES = re.compile(
    rf"""(?:{_OPAQUE_START}|{_SCHEME}://)"""
    rf"""(?:(?i:(?<=[?&;]){_KEY}=)"""
    r"""(?:"[^"\n]*"|'[^'\n]*'|"[^"\n]*(?=\n|\Z)|'[^'\n]*(?=\n|\Z))"""
    rf"""|{_URL_CHAR})+(?:(?<!,)|(?=\n|\Z))"""
)
# An opening quote not followed by whitespace, a comma, a closing bracket, or `.:;!?` and then
# a space or the end: anything else reads as closing something before it (#823; QA r1 on #912).
# The one spelling of the rule, for every pattern #823's added readings use (QA r2 on #912).
_OPENS = r"""(?![\s,)\]}]|[.:;!?](?:\s|$))"""
# `_URL_WITH_QUOTED_VALUES_NAMES` for #823's added readings: a quoted value's opening quote
# follows `_OPENS`, so an empty value's closing quote (`"…?token=". Then "/v/a b.mkv"`) ends
# the URL there, as the added patterns read it (QA r2 on #912). The names pass keeps #809's.
_URL_WITH_QUOTED_VALUES_ADDED = re.compile(
    rf"""(?:{_OPAQUE_START}|{_SCHEME}://)"""
    rf"""(?:(?i:(?<=[?&;]){_KEY}=)"""
    rf"""(?:"{_OPENS}[^"\n]*"|'{_OPENS}[^'\n]*'"""
    rf"""|"{_OPENS}[^"\n]*(?=\n|\Z)|'{_OPENS}[^'\n]*(?=\n|\Z))"""
    rf"""|{_URL_CHAR})+(?:(?<!,)|(?=\n|\Z))"""
)
# DSM's CSRF header, as a log line or an error quotes it.
# The header's name, then `:`, `=` or a tuple's `,` (httpcore's DEBUG log writes headers as
# `(b'Name', b'value')`), with any quote, `b` prefix or JSON escape around the value.
_HEADER_GAP = r"""\\?['"]?\s{0,64}[:=,]\s{0,64}b?\\?['"]?"""
_CREDENTIAL_HEADER = re.compile(
    rf"""(?i)(?<![A-Za-z0-9_-])(x-syno-token{_HEADER_GAP})[^\s'"\\,)]+"""
)
# A cookie header, as a log line, a dict repr or JSON writes it (`Cookie: …`, `{'Cookie': '…'}`,
# `"cookie": "…"`): DSM's session is its `id` cookie (#176), and every credential key among the
# `;`-separated items is masked (QA round 1 on #680).
# The header's value ends where the quote that opened it closes, so a cookie's own quoted value
# (RFC 6265 allows `id="…"`) is read inside it: an escaped `\"` in JSON, a `"` in a repr or a
# tuple, and in a header line a `"` that follows an item's `=` (pre-QA r2 on #514 PR 2).
_COOKIE = re.compile(
    r"""(?i)((?:set-)?cookie\\?['"]?\s{0,64}[:=,]\s{0,64}b?)"""
    # JSON inside a JSON string: its quotes are `\"`, a cookie's own `\\\"`.
    r"""(?:(\\")((?:\\{3}"|\\(?!")[^\n]|[^"\\\n]){0,4096})"""
    # JSON.
    r"""|(")((?:\\[^\n]|[^"\\\n]){0,4096})"""
    # A repr or a tuple.
    r"""|(')((?:\\[^\n]|[^'\\\n]){0,4096})"""
    # A header line.
    r"""|((?:(?<==)"[^"\n]{0,1024}"?|[^\n'"\\]){0,4096}))"""
)
_COOKIE_ITEM = re.compile(
    rf"""(?i)(^|;\s{{0,8}})((?:id|{_KEY})=)(\\{{0,3}}"[^"\n;]{{0,1024}}"?|[^;\s]*)"""
)
# A JSON member inside a JSON string, its quotes escaped (`{\\"passwd\\":\\"x\\"}`): a quoted
# value, or a number.
_CREDENTIAL_JSON_ESCAPED = re.compile(
    rf"""(?i)(\\"{_KEY}\\"\s{{0,64}}:\s{{0,64}})(\\"(?:[^"\\\n]|\\[^"\n])*|-?\d[\d.eE+-]*)"""
)
# A JSON member or a Python repr item (`'passwd': 'x'`), to its closing quote or the line's end:
# a value longer than any cap is masked whole too.
# A number is masked too (`{"otp_code": 123456}`). Not a bare `key: value` in YAML or prose:
# `password: try again` is a sentence as often as a secret.
_CREDENTIAL_JSON = re.compile(
    rf"""(?i)("{_KEY}"\s{{0,64}}:\s{{0,64}})("(?:[^"\\\n]|\\.)*"?|-?\d[\d.eE+-]*)"""
)
_CREDENTIAL_REPR = re.compile(
    rf"""(?i)('{_KEY}'\s{{0,64}}:\s{{0,64}}b?)('(?:[^'\\\n]|\\.)*'?|"(?:[^"\\\n]|\\.)*"?|-?\d[\d.eE+-]*)"""
)
# In names mode, a member only where its value ends it: a separator, a closing bracket or the
# line's end follows (`"password": "draft".txt` is a file name), and a number takes a dot only
# with a digit after (`'token': 5.txt`; QA round 1 on #681). Logs keep the patterns above: a
# log line's member can be followed by anything (`"passwd": "x" and more`, pydantic's
# truncated `{'passwd': 'S3cr...ice_name': …}`; pre-QA r5).
_NUMBER = r"-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?"
_MEMBER_END = r"(?=\s{0,64}(?:[,;}\])\r\n]|$))"
_NAMES_JSON_ESCAPED = re.compile(
    rf"""(?i)(\\"{_KEY}\\"\s{{0,64}}:\s{{0,64}})"""
    rf"""(\\"(?:[^"\\\n]|\\[^"\n])*+(?:\\"|(?=[\r\n])|$)|(?>{_NUMBER}))"""
    rf"""(?=\s{{0,64}}(?:[,;}}\])\r\n]|\\"|$))"""
)
_NAMES_JSON = re.compile(
    rf"""(?i)("{_KEY}"\s{{0,64}}:\s{{0,64}})"""
    rf"""("(?:[^"\\\n]|\\.)*+(?:"|(?=[\r\n])|$)|(?>{_NUMBER})){_MEMBER_END}"""
)
_NAMES_REPR = re.compile(
    rf"""(?i)('{_KEY}'\s{{0,64}}:\s{{0,64}}b?)"""
    rf"""('(?:[^'\\\n]|\\.)*+(?:'|(?=[\r\n])|$)|"(?:[^"\\\n]|\\.)*+(?:"|(?=[\r\n])|$)"""
    rf"""|(?>{_NUMBER})){_MEMBER_END}"""
)
# How far past a `://` the userinfo scan looks for the `@` that ends it.
_USERINFO_WINDOW = 256
# How many `@`s in one window the scan tries, last first: a password holds few, and a cap keeps
# a run of `://@` from costing a window's worth of checks per `@`.
_USERINFO_TRIES = 8
# A character a host can start with, after the `@` that ends userinfo.
_HOST_START = re.compile(r"[A-Za-z0-9\[]")
# An authority with userinfo left in it: `://`, then anything but a path, query, fragment or
# backslash, to its last `@` (the greedy class stops at the first of those).
_AUTHORITY = re.compile(r"(://)([^/?#\s]*)")
# What JSON writes for one character: `\uXXXX`, `\\`, `\/` (`json.dumps` of a URI list writes
# `jörg` as `j\u00f6rg`). Any other backslash before an `@` makes the host ambiguous.
_JSON_ESCAPE = re.compile(r"\\(?:u[0-9A-Fa-f]{4}|[\\/])")
_PORT_THEN_PATH = re.compile(r"\d*[/\\]")


# A tracker URL's scheme, the one part `redact_tracker` shows when its readings differ.
_TRACKER_SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+.-]{0,31}://")
# A word `redact_uri_list` checks the whole value's scan for.
_WORD = re.compile(r"[^\W_]{4,}")
# A JSON string's escape (RFC 8259 7), which `_words` reads as its character.
_JSON_STRING_ESCAPE = re.compile(r'\\(?:u[0-9A-Fa-f]{4}|["\\/bfnrt])')
_JSON_SINGLE = {"b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t"}
# A v1 URI list's separator: a comma not escaped as `\,` (#824).
_UNESCAPED_COMMA = re.compile(r"(?<!\\),")
# A query item or path parameter glued to a title: ``?key=value``, ``&key=value``
# or ``;key=value``, with no spaces. "Tom & Jerry" doesn't match, because the
# ``&`` must be followed by ``key=``.
_QUERY_ITEM = re.compile(r"([?&;])([^\s=&?;#]+)=[^\s&;#]*")


def _is_userinfo(span: str) -> bool:
    """Whether ``span``, the text between a ``://`` and an ``@``, reads as userinfo.

    ``user:password`` with a ``/``, ``#`` or ``@`` in the password (#458), as long as the user
    part holds no ``/``, ``?``, ``#`` or bracket (``https://site/a:x@y`` has a path before the
    colon; ``[::1]:5001`` is an IPv6 host), the colon isn't a port before a path
    (``h:8080/@x``) and the user isn't a Windows drive (``file://C:/Users/me@corp``). Without a
    colon, a plain ``user`` with no ``/``, ``?``, ``#`` or bracket (``https://site/@name`` is a
    path). The scan passes a non-empty span with no whitespace.
    """
    user, colon, rest = span.partition(":")
    if not colon:
        return not any(c in "/?#[]" for c in span)
    if any(c in "/?#[]" for c in user) or (len(user) == 1 and rest[:1] in ("/", "\\")):
        return False
    return _PORT_THEN_PATH.match(rest) is None


def _mask_userinfo(text: str) -> str:
    """``text`` with the userinfo of every ``scheme://user:password@host`` masked, found by a
    scan rather than ``urlsplit``, so a password holding a ``/``, ``#`` or ``@`` is masked too
    (#458). The scan runs inside each URL that `_URL_IN_TEXT` matches, so it ends where that
    match does: at whitespace, a quote, ``<`` or ``>``, or a comma before another URI. Prose,
    JSON and URI lists after a host are never read as its userinfo, and a password holding a
    space or a quote isn't masked (#458 keeps the space open). Linear in ``text``."""
    if "@" not in text or "://" not in text:
        return text
    return _URL_IN_TEXT.sub(lambda m: _userinfo_masked(m.group(0)), text)


def _userinfo_masked(url: str) -> str:
    """One matched URL with the userinfo after each of its ``://`` masked (a URL nested in a
    query, `?next=https://u:p@h`, has its own), where `_userinfo_end` finds any."""
    if "@" not in url:
        return url
    out: list[str] = []
    pos = 0
    start = url.find("://")
    while start >= 0:
        begin = start + 3
        # A window of `_USERINFO_WINDOW` characters, ending before the next `://`.
        window = url[begin : begin + _USERINFO_WINDOW].partition("://")[0]
        authority = _AUTHORITY.match(url, start)
        if authority and _ambiguous(authority.group(2)):
            # A backslash before the `@`: a browser reads it as `/` (WHATWG), so which part is the
            # host isn't clear. The whole authority is masked, never left as it is (QA round 1
            # on #680: `CORP\\jdoe:pw@ftp.example` was shown).
            out.append(url[pos:begin])
            out.append(MASK)
            pos = authority.end()
            start = url.find("://", pos)
            continue
        end = _userinfo_end(window)
        if end is not None:
            out.append(url[pos:begin])
            out.append(MASK)
            pos = begin + end
        start = url.find("://", max(begin, pos))
    out.append(url[pos:])
    return "".join(out)


def _userinfo_end(window: str) -> int | None:
    """Where userinfo ends in ``window`` (the text after a ``://``): the first ``@`` that ends
    userinfo and is followed by a whole host; failing that, the last ``@`` that ends userinfo and
    is followed by a host's first character (a password holding ``@``, or a host this can't
    read). At most ``_USERINFO_TRIES`` of each."""
    ats: list[int] = []
    at = window.find("@", 1)
    while at > 0 and len(ats) < _USERINFO_TRIES:
        ats.append(at)
        at = window.find("@", at + 1)
    for at in ats:
        if _WHOLE_HOST.match(window, at + 1) and _is_userinfo(window[:at]):
            return at
    at = window.rfind("@")
    for _ in range(_USERINFO_TRIES):
        if at <= 0:
            return None
        if _HOST_START.match(window, at + 1) and _is_userinfo(window[:at]):
            return at
        at = window.rfind("@", 0, at)
    return None


def _ambiguous(authority: str) -> bool:
    """Whether a backslash that isn't a JSON escape comes before ``authority``'s last ``@``."""
    user, at, _ = authority.rpartition("@")
    return bool(at) and "\\" in _JSON_ESCAPE.sub("", user)


def _mask_wrapped(text: str) -> str:
    """``text`` with every ``thunder://``, ``flashget://`` or ``qqdl://`` link masked whole."""
    return _WRAPPED_IN_TEXT.sub(lambda m: f"{m.group(1)}{m.group(2)}{MASK}", text)


def redact_secrets(text: str, *, names: bool = False) -> str:
    """``text`` with credentials masked and everything else kept (#514).

    Quoted values the patterns below end too soon (#823: a JSON-escaped ``\\"…\\"``, curly
    quotes, a backtick, a cookie's quoted value holding ``;``) are read first by `_pre_mask`,
    and kept only where that shows nothing the patterns alone hide (`_more_masked`), alone or
    after a second pass of either mode.
    """
    if len(text) > _MORE_MASKED_MAX_TEXT:
        return _redact_secrets(text, names=names)
    pre = _pre_mask(text, names=names)
    if pre == text:
        # Nothing for the added readings: the patterns alone, at no extra cost.
        return _redact_secrets(text, names=names)
    return _more_masked(
        text,
        lambda t: _redact_secrets(t, names=names),
        lambda _: _redact_secrets(pre, names=names),
        # A result may be redacted again (Surveillance Station's `_masked_query`, then the
        # reply's pass; a log record of a reply): neither second pass may show more either.
        (partial(_redact_secrets, names=True), _redact_secrets),
    )


# The underscored twins (`_redact_secrets`, `_redact_urls`, `_redact_uri`) are the readings
# before #823's added ones: what each added reading is checked against, and what a caller
# comparing two readings must use (`redact_uri_list`, `redact_tracker`). Swapping one for its
# public name changes what's shown.
def _redact_secrets(text: str, *, names: bool = False) -> str:
    """``redact_secrets`` without #823's added readings: the reading every result is checked
    against.

    ``names``: the text may hold file and folder names (a tool's reply, error or progress), so a
    ``key=value`` item is masked only inside a URL (``scheme://…?token=…``), never in bare text,
    where ``download.php?id=7&token=a1b2c3.zip`` is a name the model must be able to repeat
    (maintainer, 2026-11-10); a header or cookie only where it reads as one (`_header_context`),
    and a JSON or repr member only when a separator, a closing bracket or the line's end follows
    its value. Userinfo and wrapped links are masked either way; logs get every form anywhere.

    URL userinfo (``scheme://***@host``), the value of a credential parameter (``passwd``,
    ``_sid``, ``SynoToken``, ``otp_code``, ``device_id``, a tracker passkey; as ``key=value`` or
    a JSON member), and wrapped download links (``thunder://***``). Unlike ``redact_urls``,
    query values, path tokens and other URL parts are kept: a Photos share link's passphrase is
    what the user asked for.
    """
    text = _mask_userinfo(_mask_wrapped(text))
    # Userinfo longer than the scan's window (a long token as the password): each URL's own
    # authority, up to its first `/`, `?` or `#`, is masked to its last `@`.
    text = _URL_IN_TEXT.sub(lambda m: _mask_authority(m.group(0)), text)

    def params(part: str) -> str:
        return _CREDENTIAL_PARAM.sub(
            lambda m: m.group(1) + _masked_value(m.group(2), m.group(2)[:1]), part
        )

    # JSON and repr members with a quoted value before the URL pass too: names mode's URL match
    # takes a credential's closed quoted value whatever follows it, so a credential member right
    # after a URL's `token=` would have its key read as that value, and its own value shown
    # (#809). Quoted values only: a number masked here would change what the header pass reads
    # before it (pre-QA r1 on #809's narrowed fix); the pass at the end masks every value.
    text = _redact_members(text, names, quoted_only=True)
    text = (
        _URL_WITH_QUOTED_VALUES_NAMES.sub(lambda m: params(m.group(0)), text)
        if names
        else params(text)
    )
    text = _CREDENTIAL_HEADER.sub(
        lambda m: f"{m.group(1)}{MASK}" if not names or _header_context(m) else m.group(0), text
    )

    def cookie(m: re.Match[str]) -> str:
        if names and not _header_context(m):
            return m.group(0)
        opener = m.group(2) or m.group(4) or m.group(6) or ""
        value = next(v for v in (m.group(3), m.group(5), m.group(7), m.group(8)) if v is not None)

        def item(i: re.Match[str]) -> str:
            quote = i.group(3)[: i.group(3).find('"') + 1] if '"' in i.group(3)[:4] else ""
            return (
                f"{i.group(1)}{i.group(2)}{quote}{MASK}{quote}"
                if quote
                else (f"{i.group(1)}{i.group(2)}{MASK}")
            )

        return m.group(1) + opener + _COOKIE_ITEM.sub(item, value)

    text = _COOKIE.sub(cookie, text)
    return _redact_members(text, names)


def _redact_members(text: str, names: bool, *, quoted_only: bool = False) -> str:
    """Mask credential JSON and repr members (escaped JSON too); with ``quoted_only``, only those
    whose value is quoted."""
    escaped, member, item = (
        (_NAMES_JSON_ESCAPED, _NAMES_JSON, _NAMES_REPR)
        if names
        else (_CREDENTIAL_JSON_ESCAPED, _CREDENTIAL_JSON, _CREDENTIAL_REPR)
    )

    def escaped_value(m: re.Match[str]) -> str:
        value = m.group(2)
        if not value.startswith('\\"'):
            return m.group(0) if quoted_only else m.group(1) + MASK
        # Names mode takes the closing `\"` into the value: it's given back (pre-QA r6).
        closed = names and len(value) > 2 and value.endswith('\\"')
        return f'{m.group(1)}\\"{MASK}{chr(92) + chr(34) if closed else ""}'

    text = escaped.sub(escaped_value, text)

    def unless_bare(mask: Callable[[re.Match[str]], str]) -> Callable[[re.Match[str]], str]:
        return lambda m: m.group(0) if quoted_only and m.group(2)[:1] not in "\"'" else mask(m)

    text = member.sub(unless_bare(lambda m: m.group(1) + _masked_value(m.group(2), '"')), text)
    return item.sub(
        unless_bare(lambda m: m.group(1) + _masked_value(m.group(2), m.group(2)[:1])), text
    )


# #823: quoted credential values the patterns above end too soon. Each is read here first, only
# masking (its quotes kept), and `_more_masked` keeps the result only if it shows nothing the
# patterns alone hide: changing the patterns themselves showed 734 secrets they mask (#823).
# A JSON-escaped quote (`\"…\"`), a straight quote holding an escaped one (`"x;p=\"y\""`),
# curly quotes and a backtick, each to its closing quote on the line.
# An opening quote followed by whitespace, a comma, a closing bracket, or `.:;!?` and then a
# space or the end, is read as closing something before it (a URL in curly quotes or
# backticks ending `token=`: `“http://h/?token=” to “/a.pdf”`), not as opening the value, so
# the text after it stays (pre-QA r1 on #823, QA r1 on #912).
_EXTRA_QUOTED = (
    rf"""(\\"){_OPENS}((?:[^"\\\n]|\\[^"\n]){{0,4096}})(\\")"""
    rf"""|("){_OPENS}((?:[^"\\\n]|\\[^\n]){{0,4096}})(")"""
    rf"""|([“”„]){_OPENS}([^“”\n]{{0,4096}})([“”])"""
    rf"""|([‘’‚]){_OPENS}([^‘’\n]{{0,4096}})([‘’])"""
    rf"""|(`){_OPENS}([^`\n]{{0,4096}})(`)"""
)
_EXTRA_PARAM = re.compile(rf"""(?i)(?<=[?&;])({_KEY}=)(?:{_EXTRA_QUOTED})""")
# Any query item's quoted value in a task title (`f.bin?token="ab cd"`), in a straight single
# quote too: the full pass reads one (`_CREDENTIAL_PARAM`), a title's `_QUERY_ITEM` doesn't
# (pre-QA r1 on #823).
_EXTRA_TITLE_ITEM = re.compile(
    rf"""([?&;][^\s=&?;#]+=)(?:{_EXTRA_QUOTED}|('){_OPENS}([^'\n]{{0,4096}})('))"""
)
# A cookie's quoted value holding `;` (`Cookie: id="sec;ret"`), inside a `_COOKIE` match.
_EXTRA_COOKIE_ITEM = re.compile(
    rf"""(?i)(?<![^\s;:,'"=])((?:id|{_KEY})=)(\\{{0,3}}")([^"\n]{{0,1024}};[^"\n]{{0,1024}})(\2)"""
)


def _quoted_masked(m: re.Match[str]) -> str:
    """An `_EXTRA_QUOTED` match after its key (group 1): the value between its quotes masked."""
    groups = m.groups()
    i = next(i for i in range(1, len(groups), 3) if groups[i] is not None)
    return f"{groups[0]}{groups[i]}{MASK}{groups[i + 2]}"


def _params_in_urls(text: str) -> str:
    """``text`` with the quoted credential parameters inside a URL masked (`_EXTRA_PARAM`);
    one outside a URL is a name (a file's ``?pwd="Paris"``), kept as the names pass keeps it
    (QA r1 on #912)."""
    # The URLs as the names pass reads them, a quoted value inside its URL (`?sid="x"&…`),
    # with the added readings' opener rule (`_URL_WITH_QUOTED_VALUES_ADDED`).
    spans = [m.span() for m in _URL_WITH_QUOTED_VALUES_ADDED.finditer(text)]
    starts = [s for s, _ in spans]

    def in_url(m: re.Match[str]) -> bool:
        i = bisect_right(starts, m.start()) - 1
        return i >= 0 and spans[i][0] < m.start() < spans[i][1]

    return _EXTRA_PARAM.sub(lambda m: _quoted_masked(m) if in_url(m) else m.group(0), text)


def _pre_mask(text: str, *, names: bool) -> str:
    """``text`` with #823's quoted values masked: credential parameters (in names mode only
    inside a URL, as the names pass reads them) and cookies' quoted values holding ``;``."""
    text = _params_in_urls(text) if names else _EXTRA_PARAM.sub(_quoted_masked, text)

    def cookie(m: re.Match[str]) -> str:
        if names and not _header_context(m):
            return m.group(0)
        return _EXTRA_COOKIE_ITEM.sub(lambda i: f"{i.group(1)}{i.group(2)}{MASK}{i.group(4)}", m[0])

    return _COOKIE.sub(cookie, text)


# What `_more_masked` compares: runs of text between separators, the mask's `*` among them.
_RUN = re.compile(r"""[^\s"'`‘’‚“”„<>&;=?#,:()\[\]{}*\\/|]+""")
# The longest text `_more_masked` tries an added reading on: each later pass it checks reruns
# a whole pass over both readings, and a longer text gets the patterns' reading alone, as
# before #823 (pre-QA r2: a 200 KB URL of 20,000 credentials took 1.3 s under coverage).
_MORE_MASKED_MAX_TEXT = 16_384
# The most work `_more_masked`'s substring check does before it keeps the base reading.
_MORE_MASKED_BUDGET = 2_000_000


# A character outside printable ASCII: `_printable` checks each with `str.isprintable`.
_NOT_PLAIN_ASCII = re.compile(r"[^\x20-\x7e]")


def _printable(text: str) -> str:
    """``text`` with each character that isn't printable written as a space: a repr writes one
    as an escape (`\\x01`), and the runs either side of it would read as new text (pre-QA r2
    on #823)."""
    return _NOT_PLAIN_ASCII.sub(lambda m: m[0] if m[0].isprintable() else " ", text)


def _placed(text: str) -> tuple[Counter[str], set[tuple[str, str, str]]]:
    """How often each run of ``text`` shows, and each run with the run before it and the exact
    text between them: where a run shows, as far as text alone can say. A value equal to a
    word shown elsewhere (a password equal to the account's name) shows as a second count and
    beside its key (QA r1 on #912: compared as a set, it read as already shown)."""
    counts: Counter[str] = Counter()
    pairs: set[tuple[str, str, str]] = set()
    previous: re.Match[str] | None = None
    printable = _printable(text)
    for m in _RUN.finditer(printable):
        counts[m[0]] += 1
        if previous is not None:
            pairs.add((previous[0], printable[previous.end() : m.start()], m[0]))
        previous = m
    return counts, pairs


def _more_masked(
    text: str,
    base: Callable[[str], str],
    more: Callable[[str], str],
    views: tuple[Callable[[str], str], ...] = (),
) -> str:
    """``more(text)``, a reading that masks more, unless it shows a run of text (`_RUN`) that
    ``base(text)`` hides, or part of one, or one holding one: then ``base(text)`` (#823). So
    an added reading never shows what the patterns alone mask; where it would, the text gets
    the patterns' reading, as before. ``views`` are the passes a result goes through later (a
    title through the names pass): each is compared too, as what it shows of each reading.
    Linear: the substring check is bounded, and past its budget, or for a text longer than
    `_MORE_MASKED_MAX_TEXT`, the base reading is kept."""
    based = base(text)
    if len(text) > _MORE_MASKED_MAX_TEXT:
        return based
    masked = more(text)
    if masked == based:
        return based
    original = _placed(text)
    budget = [_MORE_MASKED_BUDGET]
    for view in (lambda t: t, *views):
        if _shows_more(original, view(based), view(masked), budget):
            return based
    return masked


def _shows_more(
    original: tuple[Counter[str], set[tuple[str, str, str]]],
    based: str,
    masked: str,
    budget: list[int],
) -> bool:
    """Whether ``masked`` shows a run of ``original`` (or part of one, or one holding one) that
    ``based`` hides, a run of it more often than ``based`` does, or a run beside the one before
    it in the text where ``based`` doesn't; true too once ``budget``'s work is spent."""
    original_counts, original_pairs = original
    base_counts, base_pairs = _placed(based)
    masked_counts, masked_pairs = _placed(masked)
    if any(masked_counts[r] > base_counts[r] for r in masked_counts if r in original_counts):
        return True
    if (masked_pairs - base_pairs) & original_pairs:
        return True
    base_runs = set(base_counts)
    new = set(masked_counts) - base_runs
    hidden = set(original_counts) - base_runs
    if not new or not hidden:
        return False
    joined = "\0".join(hidden)
    budget[0] -= len(new) * len(joined) + len(hidden) * sum(map(len, new))
    if budget[0] < 0:
        return True
    return any(r in joined for r in new) or any(h in r for h in hidden for r in new)


def _header_context(m: re.Match[str]) -> bool:
    """Whether a header or cookie match reads as one in names mode, not as a file name: its
    name is quoted (a dict, JSON, httpcore's header tuples: `'Cookie': …`, `(b'Cookie', …`),
    or it starts its line with no indent (`Cookie: …` as a line of its own). A listing's or
    table's cell (`  Cookie: id=42 recipe.txt`, `📄 Cookie: …`) or a quoted name (`'Cookie:
    id=42.txt'`) is kept (QA round 1 on #681, pre-QA r5). Looks at most at the match and the
    character before it, so it stays linear."""
    text, start = m.string, m.start()
    head = m.group(1)
    # Quoted on both sides: `/share/cookie', 'id=42.txt'` ends a quoted path, not a key.
    if re.match(r"(?i)(?:set-)?(?:cookie|x-syno-token)\\?['\"]", head) and (
        start > 0 and text[start - 1] in "'\""
    ):
        return True
    return start == 0 or text[start - 1] == "\n"


def _mask_authority(url: str) -> str:
    """``url`` with any userinfo still in an authority masked: each ``://``'s authority up to its
    first ``/``, ``?`` or ``#``, to its last ``@`` (a URL nested in a query too). An ambiguous
    authority (`_ambiguous`) was masked whole by `_mask_userinfo` already."""

    def masked(m: re.Match[str]) -> str:
        authority = m.group(2)
        # Even after an earlier mask (`***@ss,1@nas`): only what follows the last `@` stays.
        if "@" not in authority:
            return m.group(0)
        return f"{m.group(1)}{MASK}@{authority.rpartition('@')[2]}"

    return _AUTHORITY.sub(masked, url)


# A value that is only a placeholder in angle brackets.
# The placeholders this server prints for the user to fill in (`setup`'s client snippet); a
# real value in angle brackets (`<hunter2>`) is still masked.
_PLACEHOLDERS = frozenset({"<your password>"})


def _masked_value(value: str, quote: str) -> str:
    """A JSON or repr value masked, keeping its quotes (one if it had only one), or a number.
    A placeholder (`"<your password>"`, as `setup`'s client snippet prints) is kept: it holds no
    secret, and the user fills it in."""
    if value.strip("'\"") in _PLACEHOLDERS:
        return value
    if quote not in ("'", '"') or not value.startswith(quote):
        return MASK
    closed = len(value) > 1 and value.endswith(quote) and not value.endswith("\\" + quote)
    return f"{quote}{MASK}{quote}" if closed else f"{quote}{MASK}"


def _is_token(run: str) -> bool:
    if _UUID.fullmatch(run):
        return True
    return any(
        _HAS_LETTER.search(chunk) and _HAS_DIGIT.search(chunk)
        for chunk in _ALNUM_CHUNK.findall(run)
    )


def _redact_segment(segment: str) -> str:
    main, sep, params = segment.partition(";")
    main = _TOKEN_RUN.sub(lambda m: MASK if _is_token(m.group(0)) else m.group(0), main)
    if not sep:
        return main
    masked = [f"{p.partition('=')[0]}={MASK}" if "=" in p else MASK for p in params.split(";")]
    return main + ";" + ";".join(masked)


def _redact_query(query: str) -> str:
    items = []
    for item in query.split("&"):
        if not item:
            continue
        key, sep, _ = item.partition("=")
        items.append(f"{key}={MASK}" if sep else MASK)
    return "&".join(items)


def _redact_magnet(magnet: str) -> str:
    params = []
    prefix, rest = magnet[: len("magnet:?")], magnet[len("magnet:?") :]
    for item in rest.split("&"):
        key, sep, value = item.partition("=")
        if not sep:
            item = MASK
        elif key in _MAGNET_URL_KEYS:
            inner = unquote_plus(value)
            redacted = redact_url(inner)
            if redacted != inner:
                try:
                    item = f"{key}={quote(redacted, safe=':/*@')}"
                except UnicodeError:  # a lone surrogate, which quoting can't encode
                    item = f"{key}={MASK}"
        elif key not in _MAGNET_SAFE_KEYS:
            item = f"{key}={MASK}"
        params.append(item)
    return prefix + "&".join(params)


def _redact_quoted_url(url: str) -> str:
    """``redact_url`` for a URL that may be in quotes (a magnet's ``tr="http://…"``, #824):
    a quote before the scheme makes it no URL at all to ``urlsplit``, so its secrets showed.

    A URL holding whitespace (a space, a tab, a line break, a no-break space, U+2028) is shown
    as its scheme alone: ``urlsplit`` drops some of those, which can turn
    userinfo into what reads as a host and port, and the rest end the free-text scan's run, so
    neither reading can be trusted with it (pre-QA r3 and r5 on #858). A format or other control
    character (a soft hyphen, a joiner in an emoji) ends neither, so it's shown (pre-QA r6)."""
    stripped = url.strip()
    if any(c.isspace() for c in stripped):
        return _scheme_only(stripped.lstrip("\"'"))
    quote_char = stripped[:1]
    if quote_char in ("'", '"'):
        body = stripped[1:]
        closed = body.endswith(quote_char)
        if closed:
            body = body[:-1]
        return f"{quote_char}{redact_url(body)}{quote_char if closed else ''}"
    return redact_url(url)


def redact_uri(uri: str) -> str:
    """One URI whose bounds are known, such as a Download Station task's, for a reply (#824).

    The free-text scan (``redact_urls`` and the names pass, as every reply gets) runs first, and
    ``redact_url`` then parses what's left as one URL: it masks a quoted query value
    (``?password="…"x``) that the scan before #823 ended at its quote. In this order the parse
    only replaces text with the mask or drops it, so nothing that scan masks can show; parsed
    first, it rewrote the text so that the scan after it missed values (a fuzz against the scan
    alone found 300 such URIs in 40,000). It's read twice, after the scan as it was before #823
    and after ``redact_urls``: the second reading is shown where it shows nothing the first
    hides, else the first where it shows nothing the second hides, else the scheme alone."""
    old = _redact_uri(uri)
    if len(uri) > _MORE_MASKED_MAX_TEXT:
        return old
    # #823's scan (`redact_urls`) masks quoted values the plain one ends at their quote. Its
    # reading is used where it shows nothing the plain one hides; the plain one where it shows
    # nothing the new one hides; else only the scheme, so neither reading's masks can show.
    new = _redact_quoted_url(_redact_secrets(redact_urls(uri), names=True))
    if new == old:
        return old
    original = _placed(uri)
    names = partial(_redact_secrets, names=True)
    if not _shows_more(original, names(old), names(new), [_MORE_MASKED_BUDGET]):
        return new
    if not _shows_more(original, names(new), names(old), [_MORE_MASKED_BUDGET]):
        return old
    return _scheme_only(uri)


def _redact_uri(uri: str) -> str:
    """``redact_uri`` without #823's added readings."""
    return _redact_quoted_url(_redact_secrets(_redact_urls(uri), names=True))


def redact_tracker(url: str) -> str:
    """A BitTorrent tracker's URL, for a reply (#824).

    Neither reading masks every shape the other does: ``redact_url`` alone drops a fragment
    the scan shows parts of, and ``redact_uri``, scan first, shows a quoted fragment value
    ``redact_url`` drops (``#passkey="…"``). Each is read with the names pass the reply gets;
    where they differ (compared as they read before #823), or where the parse shows something
    ``redact_uri`` hides, only the scheme is shown (``udp://***``), so nothing either masks can
    show. A tracker's ordinary URL (an announce path, ``?passkey=…``) reads the same both
    ways."""
    parsed = _redact_secrets(redact_url(url), names=True)
    # The readings as they were before #823 (with its added ones, two readings that differed
    # could agree on text one of them hid: pre-QA r1 on #823), and nothing `redact_uri`'s
    # reading hides. The reply's names pass after this only masks more.
    if parsed == _redact_secrets(_redact_uri(url), names=True) and not _shows_more(
        _placed(url),
        _redact_secrets(redact_uri(url), names=True),
        parsed,
        [_MORE_MASKED_BUDGET],
    ):
        return parsed
    return _scheme_only(url)


def _scheme_only(url: str) -> str:
    """``url`` shown as its scheme alone (``udp://***``, ``magnet:?***``), or the mask when it
    has none."""
    if url[: len("magnet:?")].lower() == "magnet:?":
        return url[: len("magnet:?")] + MASK
    scheme = _TRACKER_SCHEME.match(url)
    return f"{scheme.group(0)}{MASK}" if scheme else MASK


def _json_char(m: re.Match[str]) -> str:
    esc = m[0][1:]
    return chr(int(esc[1:], 16)) if esc[0] == "u" else _JSON_SINGLE.get(esc, esc)


def _words(text: str, *, json_text: bool = False) -> set[str]:
    """The words of ``text``: runs of 4 or more letters or digits, in any script (a backslash
    ends one, taking nothing after it). Only JSON text (DS2's list, sent ASCII-escaped, while
    the URIs shown from it aren't: pre-QA r7) has its string escapes read as their characters
    first, a surrogate pair as one: read in raw text, an escape took the next character
    (pre-QA r8). Compared as sets, so a long list takes linear time (pre-QA r6)."""
    if json_text:
        text = _JSON_STRING_ESCAPE.sub(_json_char, text)
        text = text.encode("utf-16", "surrogatepass").decode("utf-16", "replace")
    return set(_WORD.findall(text))


def redact_uri_list(value: str) -> str:
    """URIs sent as one parameter, for a log record (#824): Download Station's create sends
    DS2's JSON list (``url``) or v1's comma-joined list with its commas escaped (``uri``).

    The value is this server's own, so a JSON list is read before anything is masked, and
    each URI is masked on its own: the free-text scan with the full pass a log record gets,
    then parsed as one URL, as ``redact_uri`` does. Read after the mask instead, a list whose
    mask broke its JSON was split at a comma inside a URI's path, and the piece after it
    passed as no URL (QA r1 on #858). Any other value is split at each comma not escaped as
    ``\\,``, each piece read the same way. A URI that still holds a word the scan of the whole
    value hid (an unclosed quote there runs on into the next URI) is shown as its scheme
    alone, so no word of 4 or more letters or digits that scan masks shows; a shorter value
    it masked only in passing can (pre-QA r6)."""
    try:
        parsed = json.loads(value)  # this server's own request parameter, for its log
    except (ValueError, RecursionError):  # a v1 list nested past Python's limit (pre-QA r6)
        parsed = None
    is_list = isinstance(parsed, list) and all(isinstance(u, str) for u in parsed)
    words = _words(value, json_text=is_list)
    hidden: set[str] = set()
    # The plain scan and #823's (`redact_urls`), each with the full pass, plain and with #823's
    # readings. The log formatter's full pass reads the record's repr: its masks there count
    # too (a backslash the repr doubles still only splits words). Each view only adds words to
    # hide, so none can show what another masks (fail-safe; pre-QA r8).
    for scanned in (_redact_urls(value), redact_urls(value)):
        for full in (_redact_secrets, redact_secrets):
            hidden |= words - _words(full(scanned), json_text=is_list)
            hidden |= words - _words(full(repr(scanned)), json_text=is_list)

    def one(uri: str) -> str:
        # The plain scan's reading, else the scheme alone. #823's readings only add words to
        # hide: taking its reading here instead showed text the scheme alone hid (pre-QA r1).
        shown = _redact_quoted_url(_redact_secrets(_redact_urls(uri)))
        return _scheme_only(uri) if hidden & _words(shown) else shown

    if is_list:
        assert isinstance(parsed, list)
        return json.dumps([one(u) for u in parsed])
    return ",".join(one(piece) for piece in _UNESCAPED_COMMA.split(value))


def redact_url(url: str) -> str:
    """Return ``url`` with secrets masked. Text with no ``://`` is returned as it is, except an
    ed2k link without ``//`` (``ed2k:foo?token=…``), whose query is masked and fragment dropped."""
    if url[: len("magnet:?")].lower() == "magnet:?":  # any case, as DSM may accept it
        return _redact_magnet(url)
    scheme, colon, rest = url.partition(":")
    if colon and scheme.lower() in _WRAPPED:
        body = _WRAPPED_BODY.match(rest)
        # The body ends at punctuation (`thunder://…=.`); without `//` it isn't a link.
        if body:
            return f"{scheme}://{MASK}{rest[body.end() :]}"
    if "://" not in url:
        if colon and scheme.lower() == "ed2k" and any(c in rest for c in "?&#"):
            # An opaque link such as `ed2k:foo?token=…` or `ed2k:foo&token=…`: its query is
            # masked as a URL's (#466).
            before, q, query = url.partition("#")[0].partition("?")
            before = _AMP_ITEM.sub(lambda m: f"&{m.group(1)}={MASK}", before)
            return f"{before}?{_redact_query(query.partition('#')[0])}" if q else before
        return url
    url = _mask_userinfo(url)
    try:
        parts = urlsplit(url)
    except ValueError:
        return MASK
    if not parts.scheme or not parts.netloc:
        return url

    netloc = parts.netloc
    # Not when a backslash comes before the `@`: a browser reads `https://evil\\@nas` as evil's
    # host, so masking it would show `nas` as the host (WHATWG).
    if "@" in netloc:
        netloc = MASK if _ambiguous(netloc) else f"{MASK}@{netloc.rpartition('@')[2]}"
    # A query glued to the host once a comma split the URL (`b://c&token=…`, #466): its items
    # are masked as a query's. Only `&key=value`: an ed2k link's `|file|name|…|` netloc, or a
    # host before prose punctuation (`https://nas.local).`), is left as it is.
    netloc = _NETLOC_ITEM.sub(lambda m: f"{m.group(1)}{m.group(2)}={MASK}", netloc)
    path = "/".join(_redact_segment(seg) for seg in parts.path.split("/"))
    path = _AMP_ITEM.sub(lambda m: f"&{m.group(1)}={MASK}", path)
    query = _redact_query(parts.query) if parts.query else ""
    return urlunsplit((parts.scheme, netloc, path, query, ""))


def redact_urls(text: str) -> str:
    """Redact every URL or magnet found in ``text`` (lists, JSON, prose).

    A credential key's quoted value is read as part of its URL, as names mode's pass reads it,
    so ``?a=b;sid="…"x`` isn't cut at the quote with the value left after it (#823), where that
    shows nothing the plain scan hides, alone or after either pass a log record or a reply gets
    (`_more_masked`)."""
    if not _QUOTED_CREDENTIAL.search(text):
        # No credential's value opens with a quote: the added reading would change nothing.
        return _redact_urls(text)
    return _more_masked(
        text,
        _redact_urls,
        lambda t: _URL_WITH_QUOTED_VALUES_ADDED.sub(
            lambda m: redact_url(m.group(0)), _params_in_urls(t)
        ),
        (
            _redact_secrets,
            partial(_redact_secrets, names=True),
            # A log record's full pass reads a logged dict's repr (`transport._log_safe`). `repr`
            # picks its quotes from the text (`'…\\'…'` or `"…'…"`), so each reading's escaped
            # quotes are read as plain ones: one masking a `"` would otherwise show every `'` as
            # new text, and #823's reading was dropped (pre-QA r6 on #912).
            lambda t: _redact_secrets(repr(t)).replace("\\'", "'").replace('\\"', '"'),
        ),
    )


# A credential key whose value opens with a quote (or a JSON-escaped one) not followed by
# whitespace, a comma, a closing bracket, or `.:;!?` and then a space or the end, as
# `redact_urls`' added reading reads one: an empty
# value's closing quote (`["…?sid=", "/v/a.mkv"]`) doesn't start it (pre-QA r3 on #823).
_QUOTED_CREDENTIAL = re.compile(
    rf"""(?i)(?<=[?&;]){_KEY}=\\?["'`\u2018-\u201a\u201c-\u201e]{_OPENS}"""
)


def _redact_urls(text: str) -> str:
    """``redact_urls`` without #823's added reading."""
    return _URL_IN_TEXT.sub(lambda m: redact_url(m.group(0)), text)


def redact_title(title: str, *, url_derived: bool = False) -> str:
    """Mask query values (and any whole URL) in a task title; other text is kept.

    Token-shaped words are left alone by default: a BT title like
    ``Show_Series_1_2026_1080p`` is a name, not a secret. With ``url_derived``
    (an HTTP/FTP/NZB task, whose title is the URL's last segment), tokens are
    masked as ``redact_url`` masks them in a path, so ``<passkey>.torrent``
    becomes ``***.torrent``.
    """

    def read(text: str) -> str:
        text = _QUERY_ITEM.sub(lambda m: f"{m.group(1)}{m.group(2)}={MASK}", _redact_urls(text))
        if url_derived:
            text = _TOKEN_RUN.sub(lambda m: MASK if _is_token(m.group(0)) else m.group(0), text)
        return text

    # A query item's quoted value is masked to its closing quote, not its first space (#823),
    # unless that shows more, alone or after the names pass every reply gets.
    return _more_masked(
        title,
        read,
        lambda t: read(_EXTRA_TITLE_ITEM.sub(_quoted_masked, t)),
        # The reply's names pass, and a full pass after it.
        (
            partial(_redact_secrets, names=True),
            lambda t: _redact_secrets(_redact_secrets(t, names=True)),
        ),
    )
