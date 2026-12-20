"""One entry point for every File Station path argument (#510).

Every tool runs its path arguments through `resolve_paths` before any DSM request, so the
same input behaves the same way in every tool. The rules run once, on the raw input:

1. **Parts** (every role): only whitespace before a leading ``/`` is padding; the rest is
   taken exactly (#488: DSM keeps whitespace in a name). A NUL is refused (DSM cuts the
   path there, so ``<dir>/a<NUL>x`` acts on ``a``; probe on #472), and so are an empty part
   (``//``: DSM answers 408), a ``.`` or ``..`` part (#449; padded with whitespace too), and
   a character a reply shows escaped (#604, `formatting.forges`: control characters but a
   tab, line and paragraph separators, bidi controls, tag characters).
2. **Share**: the first part is a known shared folder, sent with DSM's spelling (#160,
   #353; `ensure_known_shares`).
3. **Role** (one table, `PATH_PARAMS`): what the argument may name.

`ResolvedPath` is what comes out; the operation functions take it, so ``mypy src/`` rejects
a tool that passes an unchecked string. Tests may call operations with plain strings.
"""

from __future__ import annotations

import enum
from typing import TYPE_CHECKING, Literal, NamedTuple, NoReturn

from mcp_synology.core.display import (
    escaped_repr,
    is_invisible_problem,
    is_selector_problem,
    shown,
)
from mcp_synology.core.errors import ErrorCode
from mcp_synology.core.formatting import (
    ESCAPED_NAME_ADVICE,
    error_response,
    forges,
    holds_escape,
    path_list,
    then,
)
from mcp_synology.core.nas_paths import (
    _LENGTH_ADVICE,
    _SELECTOR_ADVICE,
    _TOO_LONG,
    BIN_IS,
    DEFAULT_SUGGESTION,
    _is_dot,
    bin_index,
    check_parts,
    makes_a_bin,
    name_problem,
    normalize_path,
    refuse_bad_name,
    strip_padding,
)
from mcp_synology.modules.filestation import helpers
from mcp_synology.modules.filestation.helpers import name_key, path_exists

if TYPE_CHECKING:
    from collections.abc import Sequence

    from mcp_synology.core.client import DsmClient


class ResolvedPath(str):
    """A path that went through `resolve_paths`, or one the server builds from a checked
    one (a share's ``#recycle``)."""

    __slots__ = ()


_PLAN_TOKEN = object()


class Plan:
    """What a batch may run (#512's Q2b, #684): each checked source with where it lands
    (None for a delete). Built only by `plan_landings` (after `refuse_planted_bin` and
    `refuse_same_names` passed) or `plan_deletes`, and the only thing `batch.run_batch` takes,
    which refuses an item whose source and landing the plan doesn't hold."""

    __slots__ = ("_runs",)

    def __init__(self, runs: frozenset[tuple[str, str | None]], token: object) -> None:
        if token is not _PLAN_TOKEN:
            raise TypeError("A Plan is built only by paths.plan_landings or paths.plan_deletes")
        self._runs = runs

    def allows(self, source: str, dest: str | None) -> bool:
        """``source`` landing at ``dest`` (None for a delete) is one this plan checked."""
        return (source, dest) in self._runs


def plan_landings(
    tool: str,
    given: Sequence[str],
    resolved: Sequence[str],
    landings: Sequence[str],
    *,
    overwrite: bool,
    dest_given: bool = True,
) -> Plan:
    """Check where each of ``resolved`` lands (``landings``, one per source) and return the
    `Plan` a copy, move or restore batch runs. Run before any DSM request, so a refusal comes
    where it always did: ``given`` are the caller's own values, quoted in it."""
    refuse_planted_bin(tool, given, resolved, landings)
    refuse_same_names(tool, given, resolved, landings, overwrite=overwrite, dest_given=dest_given)
    return Plan(frozenset(zip(resolved, landings, strict=True)), _PLAN_TOKEN)


def plan_deletes(resolved: Sequence[str]) -> Plan:
    """The `Plan` of a delete, which lands nowhere, so it has no landing checks."""
    return Plan(frozenset((path, None) for path in resolved), _PLAN_TOKEN)


class PathRole(enum.Enum):
    """What a path argument may name. The structural rules live here, not in each tool."""

    READ = "read"  # list, info, size, search, download, copy source: a share root is fine
    WRITE_TARGET = "write_target"  # delete, rename, move source: no share root, bin, home
    DEST = "dest"  # copy/move/restore/upload destination: a share root is fine
    NEW_FOLDER = "new_folder"  # create_folder: its last part is a new name
    SHARE = "share"  # a shared folder's name (list_recycle_bin, restore)


# Every File Station path argument and its role. tests/modules/filestation/test_paths.py
# fails if a tool has a path argument missing from here, and runs every one of these through
# a table of hostile spellings. Restore's items are relative to the bin and resolved by
# `resolve_bin_items`, after its share.
PATH_PARAMS: dict[str, dict[str, PathRole]] = {
    "list_files": {"path": PathRole.READ},
    "list_recycle_bin": {"share": PathRole.SHARE},
    "search_files": {"folder_path": PathRole.READ},
    "get_file_info": {"paths": PathRole.READ},
    "get_dir_size": {"path": PathRole.READ},
    "download_file": {"path": PathRole.READ},
    "create_folder": {"paths": PathRole.NEW_FOLDER},
    "rename": {"path": PathRole.WRITE_TARGET},
    "copy_files": {"paths": PathRole.READ, "dest_folder": PathRole.DEST},
    "move_files": {"paths": PathRole.WRITE_TARGET, "dest_folder": PathRole.DEST},
    "delete_files": {"paths": PathRole.WRITE_TARGET},
    "upload_file": {"dest_folder": PathRole.DEST},
    "restore_from_recycle_bin": {"share": PathRole.SHARE, "dest_folder": PathRole.DEST},
}
# Arguments that are a new name, not a path (checked by `refuse_bad_name`), and restore's
# bin-relative items (`resolve_bin_items`).
NAME_PARAMS: dict[str, str] = {"rename": "new_name", "upload_file": "filename"}
BIN_ITEM_PARAMS: dict[str, str] = {"restore_from_recycle_bin": "paths"}
# Tools that put sources into a destination; each runs `refuse_planted_bin` (a source named
# `#recycle` landing where it would be a bin) and `refuse_same_names` (two sources replacing
# each other) through `plan_landings`, first thing in its operation (#684). test_paths.py runs
# each through both, and fails if a tool with sources and a DEST isn't listed here.
PLANTED_BIN_TOOLS: frozenset[str] = frozenset(
    {"copy_files", "move_files", "restore_from_recycle_bin"}
)
# Paths on this machine, not the NAS (checked against allowed_local_paths instead).
LOCAL_PARAMS: dict[str, set[str]] = {
    "download_file": {"dest_folder", "filename"},
    "upload_file": {"local_path"},
}

# What to do instead, per tool (QA round 1 on #515): a whole bin can't be renamed, and a
# restore can go elsewhere with dest_folder.
_PLANTED_ADVICE = {
    "copy_files": "Copy the folder's contents (its items by path) instead, or copy it into a "
    "subfolder.",
    "move_files": "Move the folder's contents (its items by path) instead, or move it into a "
    "subfolder.",
    "restore_from_recycle_bin": "Restore it into a subfolder with dest_folder.",
}
_OP_WORDS = {
    "copy_files": "Copy files",
    "move_files": "Move files",
    "restore_from_recycle_bin": "Restore",
}
# A destination inside a recycle bin, per tool (#870): what the refusal calls the operation,
# what wasn't done, and what to do instead beyond giving another folder.
_INTO_BIN = {
    "copy_files": ("Copy files", "copied", ""),
    "move_files": ("Move files", "moved", ""),
    "upload_file": ("Upload", "uploaded", ""),
    "restore_from_recycle_bin": (
        "Restore",
        "restored",
        ", or leave it out to restore each item where it was deleted from",
    ),
}
_WRITE_OPS: dict[str, Literal["Delete", "Move", "Rename"]] = {
    "delete_files": "Delete",
    "move_files": "Move",
    "rename": "Rename",
}


# -- part rules (every role): `check_parts`, in core/nas_paths.py (#910) ----------------------


# -- recycle bins --------------------------------------------------------------------------


def in_bin(path: str) -> bool:
    """Whether ``path`` (normalized) is inside a recycle bin, or is one."""
    return bin_index(path.split("/")[1:]) is not None


def refuse_planted_bin(
    tool: str,
    given: Sequence[str],
    resolved: Sequence[str],
    dests: Sequence[str],
    param: str = "paths",
) -> None:
    """Refuse a copy, move or restore that would put a folder named ``#recycle`` where the
    tools would take it for a recycle bin (`makes_a_bin`), as `refuse_bad_name` refuses
    creating one there (pre-QA on #510; DSM allows it, probe on #494). ``given`` are the
    caller's own values (quoted in the refusal), ``resolved`` the checked paths, ``dests``
    where each would land."""
    for raw, path, dest in zip(given, resolved, dests, strict=True):
        if normalize_path(path).rsplit("/", 1)[-1] == "#recycle" and makes_a_bin(dest):
            _refuse(
                f"{_OP_WORDS.get(tool, tool)} refused: {escaped_repr(raw)} would land in "
                f"{escaped_repr(dest)} as '#recycle', the name of its recycle bin. Nothing "
                "was changed.",
                param,
                raw,
                _PLANTED_ADVICE.get(tool, "Copy or move the folder's contents instead."),
            )


_SAME_NAME_PAIRS_SHOWN = 10
_SAME_NAME_ADVICE = (
    "Send them to different folders, or rename one first. To merge two folders without replacing "
    "anything, use overwrite=false: items whose name is already there are skipped and listed. "
    "Separate calls with overwrite=true don't avoid this: one is refused while the other's task "
    "is landing, but a later call replaces what a finished one put there, possibly with no copy "
    "in the recycle bin, so do that only if the user asked for it."
)
_DIFFERENT_FILES = (
    " Same-named sources may not be the same file: show both to the user and let them choose."
)


def _same_name_advice(tool: str, *, dest_given: bool) -> str:
    if tool == "restore_from_recycle_bin" and dest_given:
        return (
            "To put each back where it came from, leave out dest_folder (items from one folder "
            "whose names match ignoring case would clash again). "
            f"Otherwise: {_SAME_NAME_ADVICE[0].lower()}{_SAME_NAME_ADVICE[1:]}"
        )
    return _SAME_NAME_ADVICE


def refuse_same_names(
    tool: str,
    given: Sequence[str],
    resolved: Sequence[str],
    dests: Sequence[str],
    *,
    overwrite: bool,
    param: str = "paths",
    dest_given: bool = True,
) -> None:
    """Refuse a copy, move or restore with ``overwrite=true`` where two sources would replace each
    other (#495). Each runs as its own DSM task, so when two land at one destination under one
    name, the second replaces the first, and for a move or restore the first's original is already
    gone. A source inside the folder another source lands in is replaced the same way, before its
    own task runs. The replaced file wasn't in the recycle bin on vdsm's `/home` (DSM 7.1 to 7.4.1;
    other file systems and real bins aren't tested). Two folders merge instead, which can replace
    same-named items inside them, so they're refused too: this can't tell files from folders, and
    nothing here reads their types.

    Names compare ignoring case. vdsm's `/home` (Btrfs) keeps `X.TXT` and `x.txt` as two files,
    but a USB or network share may treat them as one (not tested), and there the first would be
    lost: a refusal costs less, and ``overwrite=false`` still does that call. In one call,
    ``overwrite=false`` replaces nothing (DSM skips the second, and says so; `_skip_report` warns
    against a retry). A repeated path isn't a collision, and nor is a source inside another source
    where `_collapse_overlaps` drops it (a move, or a restore with one destination)."""
    if not overwrite:
        return
    sources = [normalize_path(path) for path in resolved]
    landings: dict[tuple[str, str], tuple[str, str]] = {}
    kept: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    clashes: list[str] = []
    first_clash = ""
    for raw, source, dest in zip(given, sources, dests, strict=True):
        # Dropped by `_collapse_overlaps` only with one destination: with several, each runs alone.
        if (
            tool != "copy_files"
            and len(set(dests)) == 1
            and any(source.startswith(f"{other}/") for other in sources)
        ):
            continue
        name = source.rsplit("/", 1)[-1]
        landing = normalize_path(dest)
        if (source, landing) in seen:
            continue  # a repeated path is one source
        seen.add((source, landing))
        kept.append((raw, source))
        first_raw, first = landings.setdefault((landing, name_key(name)), (raw, source))
        if first == source:
            continue
        pair = f"{escaped_repr(first_raw)} and {escaped_repr(raw)}"
        if not clashes:
            names = (
                "the same name"
                if first.rsplit("/", 1)[-1] == name
                else "names that match ignoring case, which some file systems treat as one"
            )
            first_clash = raw
            lead = f"{pair} would both land in {escaped_repr(dest)} with {names}"
            clashes.append(lead)
        else:
            clashes.append(pair)
    if clashes:
        shown_also = clashes[1:_SAME_NAME_PAIRS_SHOWN]
        more = len(clashes) - 1 - len(shown_also)
        # One pair a line when two or more (#693).
        text = (
            f"{_OP_WORDS.get(tool, tool)} refused: {clashes[0]}, so with overwrite=true one could "
            "replace the other (for folders, items of the same name inside them)."
        )
        if shown_also:
            text = then(text, path_list("Also", shown_also))
        if more:
            text = then(text, f"And {more:,} more.")
        _refuse(
            then(text, "Nothing was changed."),
            param,
            first_clash,
            _same_name_advice(tool, dest_given=dest_given) + _DIFFERENT_FILES,
        )
    for raw, source in kept:
        folder = source.rpartition("/")[0]
        while folder:
            parent, _, name = folder.rpartition("/")
            landed = landings.get((parent, name_key(name)))
            # One already at its destination doesn't land on anything: it's where it was.
            if landed and landed[1] != source and landed[1].rpartition("/")[0] != parent:
                _refuse(
                    f"{_OP_WORDS.get(tool, tool)} refused: {escaped_repr(landed[0])} would land "
                    f"in {escaped_repr(folder)}, which holds {escaped_repr(raw)}, so with "
                    "overwrite=true it could be replaced, depending on the order. Nothing was "
                    "changed.",
                    param,
                    raw,
                    _same_name_advice(tool, dest_given=dest_given),
                )
            folder = parent


class BinWords(NamedTuple):
    whose: str  # what the bin is called in a refusal
    items: str  # whose deleted items are in it
    lister: str  # the tool that lists its items
    shared: bool  # a shared folder's bin, holding every user's deleted items


def whole_bin_words(parts: list[str]) -> BinWords:
    """How a refusal names the whole bin ``parts`` leads to (`bin_index`).

    A shared folder's bin holds every user's deleted items; a home folder's holds only
    its user's: the caller's own as ``/home/#recycle`` (pre-QA round 3 on #479), another
    user's as an administrator's ``/homes/<user>/#recycle``.
    """
    if bin_index(parts) == 2:
        user = parts[1]
        return BinWords(
            f"the whole recycle bin of {user}'s home folder ({user}'s /home/#recycle)",
            f"{user}'s deleted items",
            "list_files",
            shared=False,
        )
    if parts[0].casefold() == "home":
        return BinWords(
            "your home folder's whole recycle bin",
            "your deleted items",
            "list_recycle_bin",
            shared=False,
        )
    return BinWords(
        "the shared folder's whole recycle bin",
        "every user's deleted items",
        "list_recycle_bin",
        shared=True,
    )


def _home_bin_advice(tool: str, path: str) -> str | None:
    """For a user's home folder given as a share (`/homes/<user>`, its bin, or a folder in it):
    where that user's bin is reached instead (#900). list_shares can't show it, so the default
    advice led nowhere; the other bin refusals already say this (`whole_bin_words`)."""
    parts = path.split("/")[1:]
    # `/homes/#recycle` is the homes share's own bin, not a user's home.
    if len(parts) < 2 or parts[0].casefold() != "homes" or bin_index(parts) == 1:
        return None
    home_bin = shown(f"/homes/{parts[1]}/#recycle")
    if tool == "restore_from_recycle_bin":
        return (
            f"A user's home folder isn't a shared folder: move items out of {home_bin} each by "
            "its own path; or that user, on their own connection, can restore from their bin "
            "with restore_from_recycle_bin, share='home'."
        )
    return (
        f"A user's home folder isn't a shared folder: browse {home_bin} with list_files, one "
        "folder at a time; that user, on their own connection, can list or search their bin "
        "with list_recycle_bin, share='home'."
    )


# -- WRITE_TARGET --------------------------------------------------------------------------


def refuse_write_target(
    operation: Literal["Delete", "Move", "Rename"], path: str, param: str, given: str | None = None
) -> None:
    """Refuse a whole shared folder, a whole recycle bin or a user's home folder as what a
    delete deletes, a move moves or a rename renames.

    - **A shared folder** (#451, #479). Delete on ``/<share>`` deletes the shared folder
      itself on DSM 7.2.2 to 7.4.1, for any account with write access, beyond the bin's
      reach (DSM 7.1 refuses it). CopyMove with ``remove_src`` on it took it out of DSM's
      share list for the non-admin test user (DSM 7.1 to 7.4.1); Rename on it made it vanish
      for an administrator, under its new name too. Copying one only copies its contents,
      so ``copy_files`` takes one.
    - **A whole bin** (#479): Delete on ``/<share>/#recycle`` removes the bin folder with
      every user's deleted items (seska, DSM 7.1.1); moving or renaming one would take them
      out of the bin. A user's home bin, ``/homes/<user>/#recycle``, too.
    - **A user's home folder** (#494, #510): an administrator's Rename of
      ``/homes/<user>`` left the user's ``/home`` empty; DSM re-created the home at the
      user's next write, and renaming it back failed with 1200, so the user's files were
      orphaned (vdsm DSM 7.1 and 7.4.1).

    Called after the share check, so a one-part path that isn't a share (a typo) is an
    unknown share, not this (pre-QA on #480). ``path`` is the checked path; ``given`` the
    caller's own text, which the refusal quotes and returns (#489's rule).
    """
    parts = normalize_path(path).split("/")[1:]
    raw = path if given is None else given
    past = {"Delete": "deleted", "Move": "moved", "Rename": "renamed"}[operation]
    acting = {"Delete": "Deleting", "Move": "Moving", "Rename": "Renaming"}[operation]
    head = f"{operation}{'' if operation == 'Rename' else ' files'} refused: {raw!r} is"
    at = bin_index(parts)
    if at is not None and len(parts) == at + 1:
        words = whole_bin_words(parts)
        own_path = f"/{'/'.join(parts)}/<item>"
        if operation == "Delete":
            lost = "everything in the bin" + (
                ", other users' deleted items included" if words.shared else ""
            )
            empty = (
                "; to empty the whole bin, use DSM's Control Panel > Shared Folder > Action > "
                "Empty Recycle Bin"
                if words.shared
                else ""
            )
            if at == 2 and parts[0].casefold() == "homes":
                # Through /homes, a user's home bin is a folder in the homes share: what's
                # deleted there goes into /homes's own bin when that's on (#610).
                kept = f"/homes/#recycle/{parts[1]}/#recycle"
                message = (
                    f"{head} {words.whose}. Deleting it would remove {lost}: into /homes's "
                    "own recycle bin if that's on, otherwise permanently."
                )
                suggestion = (
                    f"To delete items from the bin, list them with {words.lister} and delete "
                    f"each by its own path ({own_path}), after the user agrees. With /homes's "
                    f"own bin on, they go to {kept}; deleting them there removes them for good."
                )
            else:
                message = f"{head} {words.whose}. Deleting it would permanently remove {lost}."
                suggestion = (
                    f"To delete items from the bin for good, list them with {words.lister} and "
                    f"delete each by its own path ({own_path}), after the user agrees{empty}."
                )
        else:
            message = f"{head} {words.whose}. {acting} it would take {words.items} out of the bin."
            if at == 2:
                suggestion = (
                    f"To bring items back, {parts[1]} can use restore_from_recycle_bin with "
                    f"share='home'; to move some elsewhere, move each by its own path "
                    f"({own_path})."
                )
            else:
                suggestion = (
                    "To bring items back, use restore_from_recycle_bin with the items "
                    "list_recycle_bin shows; to move some elsewhere, restore them with "
                    "dest_folder."
                )
        _refuse(f"{message} Nothing was {past}.", param, raw, suggestion)
    if len(parts) == 2 and parts[0].casefold() == "homes":
        _refuse(
            f"{head} {parts[1]}'s whole home folder. {acting} it through File Station "
            "breaks that user's home: DSM makes them a new, empty one at their next write, "
            f"and their files stay behind (tested on DSM 7.1 and 7.4.1). Nothing was {past}.",
            param,
            raw,
            f"Work with the items in it by their own paths ({path.rstrip('/')}/<item>), or "
            "manage the user's home in DSM's Control Panel > User.",
        )
    if len(parts) != 1:
        return
    if operation == "Delete":
        detail = (
            "delete_files doesn't delete or empty a shared folder: on DSM 7.2.2 to 7.4.1 "
            "(tested), and likely later, that would delete the shared folder itself, beyond "
            "the recycle bin's reach."
        )
        suggestion = (
            "To empty it, list it with list_files and delete its items by their own paths "
            "(leaving out its #recycle), after the user agrees; to delete the shared folder "
            "itself, use DSM's Control Panel > Shared Folder."
        )
    elif operation == "Move":
        detail = (
            "Moving one would remove the shared folder itself from DSM, beyond the recycle "
            "bin's reach (tested on DSM 7.1 to 7.4.1, as a non-admin with write access)."
        )
        suggestion = (
            "To move what's in it, list it with list_files and move its items by their own "
            "paths (leaving out its #recycle); to keep it and copy it, use copy_files; to "
            "move or rename the shared folder itself, use DSM's Control Panel > Shared Folder."
        )
    else:
        detail = (
            "Renaming one through File Station makes it disappear from DSM's shared folders, "
            "under its new name too (tested on DSM 7.1 to 7.4.1)."
        )
        suggestion = "Rename a shared folder in DSM's Control Panel > Shared Folder."
    _refuse(f"{head} a whole shared folder. {detail} Nothing was {past}.", param, raw, suggestion)


def _refuse(message: str, param: str, value: str, suggestion: str) -> NoReturn:
    error_response(
        ErrorCode.INVALID_PARAMETER,
        message,
        retryable=False,
        param=param,
        value=value,
        suggestion=suggestion,
    )


# -- new names: `refuse_bad_name` and `name_problem`, in core/nas_paths.py (#910) ------------


# -- the entry point -----------------------------------------------------------------------


async def _refuse_bad_created_parents(
    client: DsmClient,
    raw: str,
    normalized: str,
    param: str,
    upto: int,
    suggestion: str | None = None,
) -> None:
    """Refuse a path whose missing parent folder the tool would create (``create_parents``,
    ``force_parent``) under a name `name_problem` refuses: padded (DSM makes
    ``/video/Uploads `` beside ``Uploads`` and reports success; vdsm DSM 7.1 and 7.4.1),
    with a control or invisible character, or ``#recycle`` where it would be a bin (pre-QA
    on #510), or one holding an escape as replies write it, most likely copied from a listing
    (#606). Only such parts are looked up, so an ordinary path costs no request; the
    parent is built as the walk goes, not re-joined for every part (pre-QA r4)."""
    parts = normalized.split("/")[1:]
    parent = "/" + parts[0] if parts else "/"
    for i in range(1, min(upto, len(parts))):
        problem = name_problem(parts[i], parent)
        prefix = f"{parent}/{parts[i]}"
        parent = prefix
        if problem is None:
            # A part copied from a listing that showed a name escaped (#606): created, it would
            # be a look-alike with a literal backslash, listed just like the real folder. Only a
            # definite 408: an unreadable answer leaves it to DSM.
            if holds_escape(parts[i]) and await path_exists(client, prefix) is False:
                _refuse(
                    f"Invalid path {raw!r}: the folder {shown(prefix)} doesn't exist, and would "
                    "be created, but its name holds an escape as replies write one, so it's "
                    "most likely copied from a listing and would make a look-alike of another "
                    "folder. Nothing was created.",
                    param,
                    raw,
                    # `C:\\new` can't be told from an escaped newline: give that name a way in
                    # (create_folder doesn't check its last part this way; QA round 2). A
                    # caller's own advice (a config setting's) comes first, as below.
                    suggestion
                    or f"{ESCAPED_NAME_ADVICE} If the folder's name really holds that backslash, "
                    "create it on its own with create_folder first, then retry.",
                )
            continue
        # Only a definite 408: an unreadable answer leaves it to DSM.
        if await path_exists(client, prefix) is False:
            _refuse(
                f"Invalid path {raw!r}: the folder {shown(prefix)} doesn't exist, and would be "
                f"created, but its name {problem}. Nothing was created.",
                param,
                raw,
                suggestion
                or (
                    _LENGTH_ADVICE
                    if problem.startswith(_TOO_LONG)
                    else _SELECTOR_ADVICE
                    if is_selector_problem(problem)
                    else "Retype the folder's name without the character (or repeated marks) the "
                    "message names, or "
                    "pick an existing folder (list_files shows them)."
                    if is_invisible_problem(problem)
                    else "Give the folder a plain name, or pick an existing folder (list_files "
                    "shows them)."
                ),
            )


async def resolve_paths(
    client: DsmClient,
    known_shares: set[str],
    tool: str,
    param: str,
    raws: list[str],
    *,
    error_param: str | None = None,
    suggestion: str | None = None,
    creates_parents: bool = False,
) -> list[ResolvedPath]:
    """Check ``raws``, the values of ``tool``'s ``param``, by `PATH_PARAMS`' role for it.

    ``error_param`` names the argument in errors when it isn't ``param`` (a destination that
    came from ``default_upload_dir``); ``suggestion`` replaces the default advice.
    ``creates_parents``: the tool creates missing parent folders (an upload's
    ``create_parents``, create_folder's ``force_parent``).
    """
    role = PATH_PARAMS[tool][param]
    named = error_param or param
    advice = suggestion or DEFAULT_SUGGESTION
    for raw in raws:
        check_parts(raw, named, advice)
    # Through the module, so a test can stand in for the share list.
    shared = await helpers.ensure_known_shares(client, list(raws), known_shares, named, suggestion)
    resolved = [ResolvedPath(normalize_path(p)) for p in shared]
    for raw, path in zip(raws, resolved, strict=True):
        if role is PathRole.WRITE_TARGET:
            refuse_write_target(_WRITE_OPS[tool], path, named, raw)
        elif role is PathRole.SHARE and len(path.split("/")) != 2:
            _refuse(
                f"Invalid shared folder {raw!r}: give the shared folder's name only.",
                named,
                raw,
                _home_bin_advice(tool, path)
                or "Call list_shares to see the shared folders on this NAS.",
            )
        elif role is PathRole.DEST and in_bin(path):
            # What lands in a bin sits there, not where it was meant to go, and can go when the
            # bin is emptied, while the reply said it was done (#870; a restore's since #515).
            operation, past, instead = _INTO_BIN[tool]
            _refuse(
                f"{operation} refused: {named} {raw!r} is inside a recycle bin. Nothing was "
                f"{past}.",
                named,
                raw,
                # A caller's own advice wins (an upload's default_upload_dir: pre-QA r1).
                f"{suggestion} {BIN_IS}"
                if suggestion
                else f"Give a {named} outside the bin{instead}. {BIN_IS}",
            )
        elif role is PathRole.NEW_FOLDER:
            parent, _, name = path.rpartition("/")
            if parent and in_bin(parent):
                _refuse(
                    f"Create folder refused: {raw!r} is inside a recycle bin. Nothing was created.",
                    named,
                    raw,
                    f"Create it outside the bin. {BIN_IS}",
                )
            if not parent:
                _refuse(
                    f"Create folder refused: {raw!r} is a shared folder, not a new folder in "
                    "one. Nothing was created.",
                    named,
                    raw,
                    "Give the new folder's full path inside a shared folder, e.g. "
                    "/video/Movies (shared folders are created in DSM's Control Panel).",
                )
            refuse_bad_name(
                "Create folder",
                name,
                named,
                "Give the new folder's name plainly, e.g. /video/Movies.",
                label=f"the new folder's name {name!r}",
                value=raw,
                parent=parent or "/",
            )
            if creates_parents:
                await _refuse_bad_created_parents(
                    client, raw, path, named, len(path.split("/")) - 2, suggestion
                )
        elif role is PathRole.DEST and creates_parents:
            await _refuse_bad_created_parents(
                client, raw, path, named, len(path.split("/")) - 1, suggestion
            )
    return resolved


def bin_item_origin(share_name: str, item: str) -> str:
    """The folder a bin item (a full path from `resolve_bin_items`) was deleted from: only
    the leading ``/<share>/#recycle`` comes off, since the item's own path may hold the same
    text again (#479). One helper for the restore and its planted-bin check (QA r1 on #515)."""
    original = f"/{share_name}" + item[len(f"/{share_name}/#recycle") :]
    return "/".join(original.split("/")[:-1]) or f"/{share_name}"


def refuse_restore_into_a_bin(
    given: Sequence[str],
    items: Sequence[str],
    share_name: str,
) -> None:
    """Refuse a restore with no ``dest_folder`` that would put an item back inside a recycle bin
    while the reply said "Restored" (pre-QA on #515): an item whose original folder is itself
    inside one (an item of a folder named ``#recycle`` deleted from a share's top:
    ``#recycle/#recycle/x``). A ``dest_folder`` inside a bin is refused by `resolve_paths` (#870).
    """
    for raw, item in zip(given, items, strict=True):
        origin = bin_item_origin(share_name, item)
        if in_bin(origin):
            _refuse(
                f"Restore refused: {raw!r} would go back to {shown(origin)}, inside the "
                "recycle bin. Nothing was restored.",
                "paths",
                raw,
                "Restore it with dest_folder, a folder outside the bin.",
            )


def resolve_bin_items(share: str, items: list[str], param: str = "paths") -> list[ResolvedPath]:
    """Restore's items, each as the full path of an item in ``share``'s recycle bin.

    An item is relative to the bin (``Shows/Ep1.mkv``, ``#recycle/Shows/Ep1.mkv``, either
    with a leading ``/``) or a full path into it (``/video/#recycle/...``, the share in any
    case, re-rooted on ``share``, which the caller has set to DSM's spelling, #353). Only
    padding before a leading ``/`` is dropped (#488). An item is in the bin only when it is
    ``#recycle`` or starts with ``#recycle/`` (#479: ``#recycled/x`` is an item named
    ``#recycled`` inside the bin). The part rules apply to the item as given; an item that
    names the whole bin (``""``, ``"/"``, ``#recycle``) is refused: restoring it would move
    the whole bin out (#479).
    """
    share_name = share.strip("/")
    bin_root = f"/{share_name}/#recycle"
    suggestion = "Give the item as list_recycle_bin shows it, e.g. Shows/Ep1.mkv."

    def bin_relative(rel: str) -> bool:
        return rel == "#recycle" or rel.startswith("#recycle/")

    resolved: list[ResolvedPath] = []
    for item in items:
        if "\x00" in item or forges(item) or any(_is_dot(part) for part in item.split("/") if part):
            check_parts(item, param, suggestion)
        p = strip_padding(item)
        head, _, rest = p.lstrip("/").partition("/")
        if head.casefold() == share_name.casefold() and bin_relative(rest):
            full = normalize_path(f"/{share_name}/{rest}")
        elif bin_relative(p.lstrip("/")):
            full = normalize_path(f"/{share_name}/{p.lstrip('/')}")
        else:
            full = normalize_path(f"/{share_name}/#recycle/{p.lstrip('/')}")
        if any(not part for part in full.split("/")[1:]):
            _refuse(
                f"Restore refused: {item!r} has an empty part (`//`). Nothing was restored.",
                param,
                item,
                suggestion,
            )
        if full == bin_root:
            _refuse(
                f"Restore refused: {item!r} names the whole recycle bin of /{share_name}, "
                "not an item in it. Nothing was restored.",
                param,
                item,
                suggestion,
            )
        resolved.append(ResolvedPath(full))
    return resolved
