"""Local file names built from text on the NAS: none can break out of a quoted shell word.

A tool that saves a file on this machine names it after something on the NAS (a camera, a
photo's file name, a File Station file or folder), and the reply shows the path. A model
with a shell may then put that path into a command: inside double quotes a shell still runs
``$(…)`` and backticks and expands ``$VAR`` (``%VAR%`` in Windows' cmd), and a quote ends the
quoting. So every local name built from NAS text goes through `shell_safe_name`, and a name
the caller passes holding one of these characters is refused (`shell_problem`): whatever
quotes a model puts around the path, the name can't run anything. Characters a shell reads
only outside quotes (``;``, ``&``, ``(``…) are kept in names, which they are common in
(``Tom & Jerry (1999)``), and `display.shown_local` quotes a path holding them.

What this doesn't cover: names on the NAS that a listing shows (list_files, the camera
tools, Photos' lists) reach the model as DSM writes them, and a model can build a command
from those too; the defense there is the agent's (no shell, or arguments as a list). Nor
are the names inside a folder downloaded as a ZIP: they're the NAS's, as it wrote them.
"""

from __future__ import annotations

import unicodedata

# Read by a shell even inside double quotes ($, `, \), a quote of any kind that could end
# one (PowerShell takes the curly ones as quotes too), cmd's %VAR%, and bash's history `!`.
SHELL_ACTIVE = frozenset("$`\\'\"%!‘’‚‛“”„‟")

# The commonest characters a shell reads outside quotes (not all: whitespace, `#`, `~`, `^`
# and `=` too, in some shells): kept in names, but a local path holding one is quoted when
# shown (`display.shown_local`). The instructions say to quote every local path anyway.
SHELL_SPECIAL = frozenset(";&|<>()*?[]{}")

REPLACEMENT = "_"

# How a reply says why a local file holding "_" may be another item's copy.
SAVED_WITH_REPLACEMENT = (
    "a NAS name holding $, a backtick, a quote, %, ! or a leading - is saved with _ in its place"
)

# The quote marks among them: a shell doesn't run one, but one ends a quoted word.
QUOTES = frozenset("'\"\u2018\u2019\u201a\u201b\u201c\u201d\u201e\u201f")


def file_name_key(name: str) -> str:
    """Names that are one file on some file system compare equal: case (Windows, macOS) and
    Unicode normalization (macOS treats NFC and NFD as one name; QA round 1 on #462), as
    Unicode's canonical caseless match does (NFD, casefold, then NFC for a stable key). A
    little wider than those file systems: full case folding also matches `ß` and `ss`."""
    return unicodedata.normalize("NFC", unicodedata.normalize("NFD", name).casefold())


def shell_problem(name: str) -> str | None:
    """Why ``name`` can't be a local file name a shell command could hold safely, or None."""
    for c in name:
        if c in SHELL_ACTIVE:
            what = (
                "can end a quoted word" if c in QUOTES else "can run or expand even inside quotes"
            )
            return f"it holds {c!r}, which {what} in a shell command"
    if name.startswith("-"):
        return "it starts with '-', which a command can read as an option"
    return None


def shell_safe_name(name: str) -> str:
    """``name`` with each `SHELL_ACTIVE` character, and a leading ``-``, replaced by ``_``."""
    safe = "".join(REPLACEMENT if c in SHELL_ACTIVE else c for c in name)
    return REPLACEMENT + safe[1:] if safe.startswith("-") else safe
