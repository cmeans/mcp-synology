"""What replies say about a task: what it does, what it skipped, and how to follow up on it."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import httpx

from mcp_synology.core.display import shown, shown_beside
from mcp_synology.core.errors import DsmHttpError, DsmReplyError, RequestTooLongError, SynologyError
from mcp_synology.core.formatting import path_list, then
from mcp_synology.core.transport_errors import describe_transport_error
from mcp_synology.modules.filestation.helpers import name_key
from mcp_synology.modules.filestation.tasks.progress import progress_text

if TYPE_CHECKING:
    from mcp_synology.modules.filestation.tasks.records import Handle, HandleKind


@dataclass
class Handoff:
    """A task left to run on the NAS: its handle, last status, and the stall if any.

    ``stall`` is the status request's error: a ``TransportError`` (no answer), a 599 (DSM has no
    such task, #521) or any other exception (an answer that couldn't be read).
    """

    handle: Handle
    status: dict[str, Any]
    stall: Exception | None = None


_PAST = {
    "deleting": "deleted",
    "copying": "copied",
    "moving": "moved",
    "restoring": "restored",
}


# This doesn't know what a finished call put there (#580), so this is never said flat.
SKIP_CAUTION = (
    "unless what's there came from this or an earlier call of yours: that would replace it, "
    "possibly with no copy in the recycle bin."
)


def where_it_went(path: str, dest_of: dict[str, str] | None, dest: str | None) -> str:
    """A source as a reply names it, with its destination if that isn't the task's own (#585)."""
    went = (dest_of or {}).get(path, dest)
    # A source named "b (to photos)" can't read as one that went elsewhere (#693): quoted,
    # with or without a marker of its own, since it may stand beside one that has one.
    source = shown_beside(path, " (to ")
    return f"{source} (to {shown(went)})" if went != dest and went else source


def skipped_line(
    removes_source: bool,
    skipped: list[str],
    landed: list[str] | None = None,
    *,
    dest_of: dict[str, str] | None = None,
    dest: str | None = None,
) -> str:
    """A skipped source isn't done, so it's no leftover from a move that worked (#585). DSM's skip
    on a folder means only some of its items: the rest land. So one named like what this call
    landed earlier at that destination, or like a skipped source before it, gets no advice to
    replace it (#580). ``dest_of`` says where each went, ``dest`` where the rest did."""

    def key(path: str) -> tuple[str | None, str]:
        return (dest_of or {}).get(path, dest), name_key(path)

    def named(path: str) -> str:
        return where_it_went(path, dest_of, dest)

    # One a line when two or more (#693); what follows a list starts on its own line.
    line = path_list(
        "Skipped in whole or in part, as an item of that name is already at the destination "
        "(not compared)",
        [named(p) for p in dict.fromkeys(skipped)],
    )
    if removes_source:
        line = then(
            line, "A skipped file is still at the source; a skipped folder keeps the items skipped."
        )
    ran = {key(path) for path in landed or []}
    own: list[str] = []
    others: list[str] = []
    for path in dict.fromkeys(skipped):
        (own if key(path) in ran else others).append(path)
        ran.add(key(path))
    if len(own) == 1:
        line = then(
            line,
            f"Don't retry {named(own[0])} with overwrite=true unless the user asked to replace "
            "that item: what's there may be what this call put there.",
        )
    elif own:
        line = then(
            line,
            path_list(
                "Don't retry these with overwrite=true unless the user asked to replace them, as "
                "what's there may be what this call put there",
                [named(p) for p in own],
            ),
        )
    if others:
        pass_it = "For the others, pass" if own else "Pass"
        line = then(line, f"{pass_it} overwrite=true to replace them, {SKIP_CAUTION}")
    return line


def handoff_reply(
    *,
    verb: str,
    path: str,
    handle: Handle,
    status: dict[str, Any],
    done: list[str],
    not_started: list[str],
    stall: Exception | None = None,
    skipped: list[str] | None = None,
    landed: list[str] | None = None,
    dest: str | None = None,
    dest_of: dict[str, str] | None = None,
) -> str:
    """The reply for a task handed off after the wait: the handle and what to do next.

    ``verb`` is "Still deleting", "Still copying", "Still moving" or "Still restoring".
    ``stall``: the status request's error, for a task handed off because the NAS stopped
    answering, or its answer couldn't be read (#245, maintainer decision 2026-10-17), or it
    kept answering 599 (#521).
    ``dest``: where a copy, move or restore puts it, for a lost task's next step.
    The error's text is never shown, since it may quote the body: a transport error or
    any other exception shows its type, an HTTP error its status, and a non-DSM reply
    a fixed phrase.
    """
    gerund = verb.split()[-1].lower()
    past = _PAST.get(gerund, "done")
    lost = isinstance(stall, SynologyError) and stall.code == 599
    if lost:
        last = f" Last progress: {progress_text(status)}." if status else ""
        first = (
            f"DSM answered that it has no task {gerund} {shown_beside(path, ' (')} (error 599), "
            "so how it ended "
            f"isn't known: it may have finished, failed or still be running.{last} It wasn't "
            f"stopped, so check before starting it again. {_RUNNING_HINT}"
        )
    elif stall is None:
        first = (
            f"{verb} on the NAS: {shown_beside(path, ' (')} ({progress_text(status)}). "
            "This operation keeps "
            "running after this reply, so nothing more needs to be done to finish it."
        )
    else:
        last = f"; last progress: {progress_text(status)}" if status else ""
        if isinstance(stall, httpx.TransportError):
            what, why = "The NAS stopped answering", describe_transport_error(stall)
        elif isinstance(stall, (DsmHttpError, RequestTooLongError)):
            what = "The NAS, or a proxy in front of it, answered a status request with an error"
            why = f"HTTP {stall.status if isinstance(stall, DsmHttpError) else 414}"
        elif isinstance(stall, DsmReplyError):
            what = "The NAS's status reply couldn't be read"
            why = "not a DSM reply; a proxy or captive portal may be answering"
        else:
            what, why = "The NAS's status reply couldn't be read", type(stall).__name__
        first = (
            f"{what} while {gerund} {shown_beside(path, ' (')} ({why}{last}). "
            "It's probably still running "
            "there; don't start it again."
        )
    lines = [
        first,
        f"Handle: `{handle}`",
        "To check on it, call file_task with this handle. To stop it, call file_task with "
        'action="stop" (it may then be partly done).',
    ]
    if done:
        # One a line when two or more (#693).
        lines.append(path_list(f"Already {past}", [where_it_went(p, dest_of, dest) for p in done]))
    if skipped:
        lines.append(
            skipped_line(
                gerund in ("moving", "restoring"), skipped, landed, dest_of=dest_of, dest=dest
            )
        )
    if not_started:
        # A lost task never reports finishing, so "once this one finishes" couldn't be met.
        # Named, not "this one": right after the not-started list, that reads as one of them;
        # and they never ran, so not "again" (#679).
        them = "it" if len(not_started) == 1 else "them"
        advice = f"Run {them} once the task of {shown(path)} finishes."
        if lost and dest:
            # Named: after the list of the lost task's own paths, "run it" read as that task
            # (pre-QA r3 on #693).
            ones = "the one not started" if len(not_started) == 1 else "the ones not started"
            advice = then(f"First: {_where_to_look(gerund, dest, [path])}", f"Then run {ones}.")
        elif lost:
            advice = f"Check {shown(path)} first by listing it, then run {them}."
        # The advice on its own line after a list (#693), so it can't read as part of an item.
        lines.append(then(path_list("Not started", [shown(p) for p in not_started]), advice))
    return "\n".join(lines)


_GERUND: dict[HandleKind, str] = {
    "delete": "deleting",
    "copy": "copying",
    "move": "moving",
    "restore": "restoring",
}
_LIST_HINT = "List the path to see what's left."
_RUNNING_HINT = "Call file_task with no handle to see what's running."


def _where_to_look(gerund: str, dest: str, sources: list[str]) -> str:
    """Where a lost copy, move or restore can be checked: a folder appears at the destination as
    soon as it starts, so what's there may not be all of it (QA round 3 on #590)."""
    moved = gerund in ("moving", "restoring")
    partly = f"a folder there may be only partly {_PAST.get(gerund, 'done')}"
    look = [*(sources if moved else []), dest]
    if len(look) == 1:
        return f"List {shown(dest)} to see what's there; {partly}."
    # One a line when there are two or more (#693): "List X and Y" read a folder named
    # "a and photos" as two.
    return path_list(f"List these to see what's there ({partly})", [shown(p) for p in look])


def _describe(kind: HandleKind, paths: list[str], dest: str | None) -> str:
    """``deleting /s/a`` or ``moving /s/b to /s/d/``; ``moving 2 items to /s/d/`` for more than
    one path, which the caller lists one a line (#693)."""
    # Its lines put " (<progress>)" right after it (pre-QA r1 on #706).
    where = (
        # " to <dest>" follows it when there's a destination, " (<progress>)" when not (QA r1
        # on #717).
        shown_beside(paths[0], " to " if dest and kind != "delete" else " (")
        if len(paths) == 1
        else f"{len(paths)} items"
        if paths
        else ""
    )
    # The folder quoted, then its slash, as the tools' summaries write it (#688).
    to = f" to {shown_beside(dest, ' (')}/" if dest and kind != "delete" else ""
    return f"{_GERUND[kind]} {where or '(path unknown)'}{to}"
