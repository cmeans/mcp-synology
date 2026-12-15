"""The rules every NAS path and new name follows, whichever module takes it (#910): a path's
parts (#510), recycle bins, and a name a tool would create (#515). File Station's
`filestation/paths.py` is its one entry point for paths; Download Station's destinations and
Photos' folders use these same rules."""

from __future__ import annotations

import unicodedata

import regex

from mcp_synology.core.display import (
    NAME_BYTES,
    draws_nothing,
    invisible_problem,
    is_invisible_problem,
    is_selector_problem,
)
from mcp_synology.core.errors import ErrorCode
from mcp_synology.core.formatting import error_response, forges


def strip_padding(path: str) -> str:
    """``path`` without padding: whitespace before a leading ``/``, or the whole of a path
    that is only whitespace (#488). Anything else is part of the path, kept exactly."""
    if not path.strip():
        return ""
    unpadded = path.lstrip()
    return unpadded if unpadded.startswith("/") else path


def normalize_path(path: str) -> str:
    """Normalize a file path for the DSM API.

    - Drop whitespace before a leading ``/`` (padding around the path, not part of it)
    - Prepend `/` if missing
    - Strip trailing `/` (unless root)

    Nothing else is stripped (#488): DSM keeps whitespace in a name exactly (``foo ``,
    `` foo``, ``foo<TAB>``, ``foo<NBSP>`` and ``" "`` are names beside ``foo``; getinfo,
    List, Rename and Delete act on exactly the named one; vdsm DSM 7.1, 7.2.2, 7.3.2 and
    7.4.1, admin and not). Stripping sent ``/video/x/foo `` as ``/video/x/foo``, a different
    item, and ``/video/x/ `` as its parent. A path of whitespace only is empty.
    """
    path = strip_padding(path)
    if not path.startswith("/"):
        path = "/" + path
    if len(path) > 1:
        # A path of slashes only is the root, not an empty string (pre-QA on #510).
        path = path.rstrip("/") or "/"
    return path


def _is_dot(part: str) -> bool:
    """``.`` or ``..``, padded with any whitespace: whether DSM trims padding beside a dot
    is unprobed, so every padded form is refused (#449, #510)."""
    return part.strip() in (".", "..")


DEFAULT_SUGGESTION = "Write the path out in full from the shared folder, e.g. /video/Movies."


BIN_IS = (
    "A recycle bin is the #recycle folder at the top of a shared folder or of a user's home "
    "folder (/homes/<user>/#recycle)."
)


def check_parts(raw: str, param: str, suggestion: str = DEFAULT_SUGGESTION) -> str:
    """Refuse a NUL, a character a reply shows escaped (#604), an empty part, or a
    ``.``/``..`` part in ``raw``; return it normalized.

    Run on the path as given, before the share check rewrites it.
    """
    if "\x00" in raw:
        error_response(
            ErrorCode.INVALID_PARAMETER,
            f"Invalid path {raw!r}: a NUL character isn't allowed. DSM cuts a path at a NUL, "
            "so the request would act on another item.",
            retryable=False,
            param=param,
            value=raw,
            suggestion=suggestion,
        )
    if forges(raw):
        # Replies show such a name escaped, so the name as shown is never the item's (#604).
        error_response(
            ErrorCode.INVALID_PARAMETER,
            f"Invalid path {raw!r}: a control character, line or paragraph separator, bidi "
            "control or tag character isn't allowed. Replies show them escaped, so a name that "
            "holds one can't be given here.",
            retryable=False,
            param=param,
            value=raw,
            suggestion="For an item on the NAS, rename it there (in DSM) and use its new name, "
            "or pass its ID where the tool takes one (Photos; File Station's tools and Download "
            "Station's destinations take paths only); for one this would create, give its name "
            f"plainly. {suggestion}",
        )
    normalized = normalize_path(raw)
    parts = normalized.split("/")[1:]
    if any(_is_dot(part) for part in parts if part):
        error_response(
            ErrorCode.INVALID_PARAMETER,
            f"Invalid path {raw!r}: '.' and '..' parts aren't allowed.",
            retryable=False,
            param=param,
            value=raw,
            suggestion=suggestion,
        )
    if normalized != "/" and any(not part for part in parts):
        error_response(
            ErrorCode.INVALID_PARAMETER,
            f"Invalid path {raw!r}: an empty part (`//`) isn't allowed.",
            retryable=False,
            param=param,
            value=raw,
            suggestion=suggestion,
        )
    return normalized


def bin_index(parts: list[str]) -> int | None:
    """The index of the ``#recycle`` part when ``parts`` (a normalized path's parts, the
    share first) lead into a recycle bin, else None.

    A share's bin is ``/<share>/#recycle``. The user home service gives each user a bin too,
    which the user sees as ``/home/#recycle`` and an administrator as
    ``/homes/<user>/#recycle`` (pre-QA on #479; vdsm, all four versions). DSM matches
    ``#recycle`` exactly: ``#RECYCLE`` is another folder (408; probe on #494).
    """
    if len(parts) > 1 and parts[1] == "#recycle":
        return 1
    if len(parts) > 2 and parts[0].casefold() == "homes" and parts[2] == "#recycle":
        return 2
    return None


def makes_a_bin(parent: str) -> bool:
    """Whether a folder named ``#recycle`` in ``parent`` would be a recycle bin to the tools
    (`bin_index`): ``parent`` is a shared folder or a user's home folder ``/homes/<user>``."""
    parts = normalize_path(parent).split("/")[1:]
    return bin_index([*parts, "#recycle"]) == len(parts)


# Bidirectional controls (U+202E makes `invoice<RLO>txt.exe` show as `invoiceexe.txt`) and
# line/paragraph separators: refused in new names (maintainer, 2026-10-31). The zero-width
# joiner and non-joiner are allowed where Unicode uses them: `invisible_problem`.
# Unicode's Bidi_Control set: U+061C (Arabic letter mark) is the Arabic counterpart of
# U+200F (pre-QA r4).
_BIDI = regex.compile(r"\p{Bidi_Control}")


_LINE_BREAKS = regex.compile(r"[\p{Zl}\p{Zp}]")


_TOO_LONG = "is longer than"


_LENGTH_ADVICE = f"Shorten the name to {NAME_BYTES} bytes or fewer in UTF-8."


def name_problem(name: str, parent: str | None = None) -> str | None:
    """Why a name a tool would create (a new name, or a parent folder it creates) isn't
    one, beyond the structural checks only whole names get (empty, ``/``, NUL, dots); or
    None. One list, so a new name and a created parent can't drift apart (pre-QA r4)."""
    # First, so the Unicode checks never see an argument of any length (QA round 2 on #515).
    if len(name.encode("utf-8", "surrogatepass")) > NAME_BYTES:
        return f"{_TOO_LONG} {NAME_BYTES} bytes in UTF-8, the most ext4 and Btrfs allow"
    # A lone surrogate isn't text: a local file name that isn't UTF-8 decodes to one
    # (surrogateescape), and the request would fail to encode it (pre-QA on #515).
    if any("\ud800" <= c <= "\udfff" for c in name):
        return "contains a character that isn't valid Unicode text (a lone surrogate)"
    if any(unicodedata.category(c) == "Cc" and c != "\t" for c in name):
        return "contains a control character"
    if _BIDI.search(name):
        return "contains a character that changes text direction"
    if _LINE_BREAKS.search(name):
        return "contains a line or paragraph separator"
    if all(draws_nothing(c) for c in name):
        return "has no visible character"
    if name != name.strip():
        return "starts or ends with whitespace"
    # An invisible character where Unicode doesn't use one makes a look-alike name
    # (`report.pdf<ZWSP>`, `rep<soft hyphen>ort.pdf`), as a trailing space would
    # (maintainer, 2026-10-31); one where it does is ordinary (`नमस्ते`, NFD `Café`, a
    # Persian ZWNJ, `❤<VS16>`, `1<VS16><U+20E3>`, the Scotland flag: 🏴 + tags `gbsct` +
    # U+E007F): `invisible_problem`.
    problem = invisible_problem(name)
    if problem:
        return problem
    if name == "#recycle" and parent is not None and makes_a_bin(parent):
        return "is '#recycle', the name of a recycle bin there"
    return None


# Advice for a name `invisible_problem` refuses: the caller already passed just a name, so
# "pass a plain name" doesn't say what to change (pre-QA on #515).
_UNICODE_ADVICE = (
    "Retype the name without the character (or repeated marks) the message names: DSM would "
    "keep it as is."
)


_SELECTOR_ADVICE = (
    "Write fewer characters in their variant forms. If the name is real and needs them, "
    "report it at https://github.com/cmeans/mcp-synology/issues."
)


def refuse_bad_name(
    op: str,
    name: str,
    param: str,
    suggestion: str,
    label: str | None = None,
    value: str | None = None,
    *,
    parent: str | None = None,
    keep_suggestion: bool = False,
) -> None:
    """Raise ``invalid_parameter`` for a name a tool would create that isn't one: empty,
    blank, a ``/``, a NUL, ``.`` or ``..`` (#449), or what `name_problem` refuses: over 255
    bytes, a control character (a tab inside the name is fine: DSM keeps it, maintainer
    2026-10-31), a direction-changing character or a line separator, no visible character
    at all, whitespace at its start or end (#488: DSM would keep it, and it's almost never
    meant), a character `invisible_problem` refuses (one that draws nothing where Unicode
    doesn't use one, U+FFF9-FFFB, the Braille blank at an end, a combining mark first or the
    same one, or run of them, twice in a row, more than `SELECTOR_LIMIT` variation
    selectors: #515; its advice is to retype the name without it, for the cap to write
    fewer variants, and for the length to shorten it), or
    ``#recycle`` where it would be taken for a bin: directly in a shared folder or in a
    user's home folder (``/homes/<user>``) (#510: DSM lets one be created where there's no
    bin folder yet). ``label`` names it in the message when
    it isn't ``param`` itself (an upload's local file name, a new folder's last part);
    ``parent`` is the folder it goes in, when known. ``keep_suggestion`` gives the caller's
    ``suggestion`` for every refusal, for a name the caller can't retype (an upload's local
    file name: the fix is to pass ``filename``)."""
    problem = (
        "is empty"
        if not name
        else "is blank"
        if not name.strip()
        else "contains '/'"
        if "/" in name
        else "contains a NUL character"
        if "\0" in name
        else "is '.' or '..'"
        if _is_dot(name)
        else name_problem(name, parent)
    )
    if problem:
        error_response(
            ErrorCode.INVALID_PARAMETER,
            f"{op} failed: {label or param} should be just a file name, but it {problem}.",
            retryable=False,
            param=param,
            value=name if value is None else value,
            # A name the caller can't retype (an upload's local file name): the caller's
            # advice (pass `filename`) is the fix (pre-QA on #515). Not keyed on `label`,
            # which create_folder's last part has too (QA round 4).
            suggestion=suggestion
            if keep_suggestion
            else _LENGTH_ADVICE
            if problem.startswith(_TOO_LONG)
            else _SELECTOR_ADVICE
            if is_selector_problem(problem)
            else _UNICODE_ADVICE
            if is_invisible_problem(problem)
            else suggestion,
        )
