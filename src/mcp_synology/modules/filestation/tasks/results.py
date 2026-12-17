"""What a finished task did, as the tool that started it would say it."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from mcp_synology.core.display import shown_beside
from mcp_synology.core.formatting import format_size, path_list, then
from mcp_synology.modules.filestation.operations.copy_move import _as_restore
from mcp_synology.modules.filestation.operations.copy_move_results import (
    _copy_move_result,
    _copy_move_summary,
)
from mcp_synology.modules.filestation.operations.delete import _delete_result, _delete_summary
from mcp_synology.modules.filestation.operations.wording import _code_text, _partial_note
from mcp_synology.modules.filestation.tasks.replies import (
    _GERUND,
    _PAST,
    skipped_line,
    where_it_went,
)

if TYPE_CHECKING:
    from mcp_synology.core.client import DsmClient
    from mcp_synology.modules.filestation.tasks.records import Handle, TaskRecord


async def _final_text(
    client: DsmClient, handle: Handle, status: dict[str, Any], record: TaskRecord | None
) -> str:
    """A finished task's result: the original tool's text when the record allows it."""
    if record is not None and len(record.paths) == 1:
        path = record.paths[0]
        if handle.kind == "delete":
            recursive = record.recursive if record.recursive is not None else True
            _delete_result(status, path, recursive=recursive)
            return await _delete_summary(client, record.paths, record.recycle)
        if record.dest is not None:
            operation = handle.kind.capitalize()
            size, skipped = _copy_move_result(
                status,
                path,
                operation,
                record.done_earlier,
                dest=record.dest,
                skipped_so_far=record.skipped_earlier,
                dest_of=record.dest_of,
                landed=record.landed_earlier,
            )
            text = await _copy_move_summary(
                client,
                record.paths,
                record.dest,
                handle.kind != "copy",
                size,
                [path] if skipped else [],
                # A skipped folder lands its other items, so it warns like one that landed (#585).
                earlier=[
                    *record.earlier,
                    *(
                        p
                        for p in [*record.done_earlier, *record.skipped_earlier]
                        if record.dest_of.get(p, record.dest) == record.dest
                    ),
                ],
                # A record can't know what else the call left in that folder: a source skipped,
                # one not started, or everything before a restart.
                only_named_sources_removed=True,
            )
            if record.done_earlier:
                past = _PAST[_GERUND[handle.kind]]
                earlier_done = path_list(
                    f"Already {past} before this task",
                    [where_it_went(p, record.dest_of, record.dest) for p in record.done_earlier],
                )
                text += f"\n\n{earlier_done}"
            if record.skipped_earlier:
                line = skipped_line(
                    handle.kind != "copy",
                    record.skipped_earlier,
                    record.landed_earlier,
                    dest_of=record.dest_of,
                    dest=record.dest,
                )
                text += f"\n\nBefore this task: {line}"
                # A result with skips starts with [!], as the first line is what gets read.
                if text.startswith("[+]"):
                    text = "[!]" + text.removeprefix("[+]")
            if handle.kind == "restore":
                text = _as_restore(text, path.split("/")[1])
            return text
    return _generic_final(handle, status)


def _generic_final(handle: Handle, status: dict[str, Any]) -> str:
    """A finished task's result without a record: what DSM's final status says."""
    if handle.kind == "delete":
        done = f"{int(status.get('processed_num') or 0):,} items processed"
    else:
        done = f"{format_size(int(status.get('processed_size') or 0))} processed"
    lines = [f"{handle.kind.capitalize()} finished: {done}."]
    # Codes kept as DSM sent them: this report has to survive any status (QA r1 on #366).
    failed: list[tuple[str, object]] = []
    error = status.get("error")
    if error:
        code = error.get("code", 0) if isinstance(error, dict) else error
        failed.append((str(status.get("path") or "task"), code))
    errors = status.get("errors")
    if isinstance(errors, list):
        failed.extend(
            (str(e.get("path") or "item"), e.get("code", 0)) for e in errors if isinstance(e, dict)
        )
    if failed:
        # One a line when two or more (#693).
        text = path_list(
            "DSM reported errors", [f"{shown_beside(p, ' (')} ({_code_text(c)})" for p, c in failed]
        )
        if handle.kind != "delete":
            # No record of the source here, so a 408 can't be told apart: say it anyway.
            text = then(text, _partial_note(status, failed, handle.kind.capitalize(), None, None))
        lines.append(text)
    skip = status.get("skipstatus")
    skip_value = (skip.get("status") or "unseen") if isinstance(skip, dict) else skip
    if skip_value not in (None, "", "none"):
        lines.append(
            "Some items were skipped (that name is already at the destination, overwrite=false)."
        )
    lines.append("List the path to see the details.")
    return "\n".join(lines)
