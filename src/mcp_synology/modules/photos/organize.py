"""Photos organizing tools: photo_folder, tag_photos, edit_photo, edit_person,
merge_people, photo_request."""

from __future__ import annotations

import datetime
import logging
import math
from typing import TYPE_CHECKING, Any, NoReturn

import httpx

from mcp_synology.core.errors import DsmTimeoutError, DsmUnavailableError, SynologyError
from mcp_synology.core.formatting import (
    escape_controls,
    format_size,
    format_table,
    synology_error_response,
    unescaped_length,
)
from mcp_synology.core.nas_paths import refuse_bad_name
from mcp_synology.modules.params import DATE_WITH_ZONE_PROBLEM, date_with_zone
from mcp_synology.modules.photos.helpers import (
    QUOTES_HINT,
    USE_AN_ITEM,
    V7,
    Photos,
    ReadBackFailed,
    Ref,
    add_rejected,
    check_folder_path,
    check_ids,
    check_space,
    in_batches,
    in_reply_quotes,
    invalid,
    not_found,
    one_ref,
    parse_expires,
    quoted_name,
    read_back,
    refs,
    rejected_text,
    shown_folder,
    space_label,
    why_failed,
)

if TYPE_CHECKING:
    from mcp_synology.core.client import DsmClient

logger = logging.getLogger(__name__)

_REWRITE_NOTE = "Photos rewrites {what} files, so their dates and sizes change."


# -- photo_folder -----------------------------------------------------------------

_FOLDER_ACTIONS = ("create", "rename", "set_cover")


async def photo_folder(
    client: DsmClient,
    *,
    action: str,
    folder_id: int | None = None,
    folder_path: str | None = None,
    parent_id: int | None = None,
    parent_path: str | None = None,
    name: str | None = None,
    item_id: int | None = None,
    space: str = "personal",
) -> str:
    """Create or rename a folder, or set its cover (spec: photo_folder)."""
    op = "Photo folder"
    sp = check_space(op, space)
    folder = one_ref(op, "folder", folder_id, folder_path, other="path", required=False)
    parent = one_ref(
        op, "folder", parent_id, parent_path, prefix="parent", other="path", required=False
    )
    if action not in _FOLDER_ACTIONS:
        invalid(
            op,
            f"unknown action {action!r}.",
            param="action",
            value=action,
            valid=list(_FOLDER_ACTIONS),
        )
    # Taken exactly, by the shared new-name rules (#510): DSM keeps a folder name with
    # a control character, a direction-changing character, a zero-width space or a leading
    # space as given (vdsm DSM 7.1, 7.2.2, 7.3.2 and 7.4.1); it was stripped before.
    leaf = name or ""
    if action in ("create", "rename"):
        if not leaf:
            invalid(op, f"action={action} needs name.", param="name", value=name)
        refuse_bad_name(op, leaf, "name", "Pass one folder name, without /, such as Trips.")
    if action == "create" and parent is None:
        # Required, the root included: a lost parent mustn't create in the root (#615).
        invalid(
            op,
            "action=create needs parent_id or parent_path (`/` for the space's root).",
            param="parent_id",
        )
    if action in ("rename", "set_cover") and folder is None:
        invalid(op, f"action={action} needs folder_id or folder_path.", param="folder_id")
    if action == "set_cover" and item_id is None:
        invalid(op, "action=set_cover needs item_id.", param="item_id")
    try:
        ph = Photos(client, sp, op)
        if action == "create":
            under = await ph.folder(parent)
            data = await ph.call(
                "Browse.Folder", "create", {"target_id": int(under["id"]), "name": leaf}
            )
            made = data["folder"]
            return f"Created {shown_folder(made.get('name'))} (id {made['id']}, {space_label(sp)})."
        assert folder is not None  # checked above
        target = await ph.folder(folder)
        fid = int(target["id"])
        if action == "rename":
            if target.get("parent") == fid or target.get("name") == "/":
                invalid(
                    op,
                    "the space's root folder can't be renamed.",
                    param=folder.param,
                    value=folder.given,
                )
            data = await ph.call("Browse.Folder", "rename", {"id": fid, "name": leaf})
            return f"Renamed folder {fid} to {shown_folder(data['folder'].get('name'))}."
        found, _missing = await ph.items([int(item_id or 0)])
        if not found:
            not_found(
                op,
                f"no item {item_id} in the {space_label(sp)}.",
                param="item_id",
                value=item_id,
                suggestion=f"{USE_AN_ITEM[:-1]}{' space=shared' if sp == 'shared' else ''}.",
            )
        await ph.call("Browse.Folder", "set_cover", {"id": fid, "id_item": [item_id]}, version=2)
        return f"Folder {fid}'s cover is now item {item_id}."
    except SynologyError as e:
        synology_error_response(op, e)


# -- tag_photos -------------------------------------------------------------------


async def tag_photos(
    client: DsmClient, *, action: str, ids: list[int], tags: list[str], space: str = "personal"
) -> str:
    """Add or remove tags by name (spec: tag_photos)."""
    op = "Tag photos"
    sp = check_space(op, space)
    if action not in ("add", "remove"):
        invalid(
            op, f"unknown action {action!r}.", param="action", value=action, valid=["add", "remove"]
        )
    check_ids(op, ids)
    names = list(dict.fromkeys(t.strip() for t in tags if t and t.strip()))
    if not names:
        invalid(op, "pass at least one tag name.", param="tags", value=tags)
    try:
        ph = Photos(client, sp, op)
        found, missing = await ph.items(ids)
        lines: list[str] = []
        if found:
            # Resolved now, never cached: 1.9.1 renumbers tags on re-index (spec).
            resolved = await ph.tag_ids(names, param="tags")
            created: list[str] = []
            if action == "add":
                for tag, tag_id in resolved.items():
                    if tag_id is None:
                        # Idempotent by name: returns the existing tag's ID (verified).
                        try:
                            made = await ph.call("Browse.GeneralTag", "create", {"name": tag})
                        except (SynologyError, httpx.TransportError) as e:
                            if created:
                                _created_before_failure(e, created)
                            raise
                        resolved[tag] = int(made["tag"]["id"])
                        created.append(tag)
            tag_ids = [i for i in resolved.values() if i is not None]
            unknown = [t for t, i in resolved.items() if i is None]
            rejected: list[Any] = []
            if tag_ids:
                method = "add_tag" if action == "add" else "remove_tag"
                # One call per batch carries every tag: several add_tag calls in quick
                # succession on one item overwrite each other (#248).
                replies = await in_batches(
                    list(found),
                    lambda batch: ph.call("Browse.Item", method, {"id": batch, "tag": tag_ids}),
                    # A failed add says which tags it had already created (#788): they stay,
                    # on no item until a retry adds them.
                    before=_created_text(created) if created else "",
                )
                for data in replies:
                    add_rejected(rejected, data.get("error_list") or [])
            shown = ", ".join(quoted_name(t) for t in names if t not in unknown)
            if tag_ids:
                verb = "Added tags" if action == "add" else "Removed tags"
                where = "to" if action == "add" else "from"
                lines.append(f"{verb} {shown} {where} {len(found):,} item(s) ({space_label(sp)}).")
            if unknown:
                gone = ", ".join(quoted_name(t) for t in unknown)
                hint = f" {QUOTES_HINT}" if any(in_reply_quotes(t) for t in unknown) else ""
                lines.append(
                    f"  No item has the tag(s) {gone}, so there was nothing to remove.{hint}"
                )
            if rejected:
                lines.append(
                    f"  Rejected by DSM: {rejected_text(rejected)} "
                    "(error_list; e.g. still being indexed)"
                )
        else:
            lines.append("No items changed: none of the ids exist.")
        if missing:
            lines.append(ph.missing_note(missing))
        if found and len(lines) and lines[0].startswith(("Added", "Removed")):
            lines.append(_REWRITE_NOTE.format(what="tagged"))
        return "\n".join(lines)
    except SynologyError as e:
        synology_error_response(op, e)


def _created_text(created: list[str]) -> str:
    """The tags a failed ``tag_photos`` add had already created (#788): they stay."""
    return f"Created the tag(s) {', '.join(quoted_name(t) for t in created)} (they stay)."


def _created_before_failure(
    e: SynologyError | httpx.TransportError, created: list[str]
) -> NoReturn:
    """A tag's create failed after others were created (#788): the error names them. No
    item was tagged yet, and a retry finds the created tags by name."""
    detail = f"{_created_text(created)} No item was tagged."
    if isinstance(e, httpx.TransportError):
        kind = DsmTimeoutError if isinstance(e, httpx.TimeoutException) else DsmUnavailableError
        raise kind(
            f"{why_failed(e)}. {detail}", suggestion="Check the tags before trying again."
        ) from e
    text = str(e).rstrip()
    stop = "" if text.endswith((".", "!", "?")) else "."
    e.args = (f"{text}{stop} {detail}",)
    raise e


# -- edit_photo -------------------------------------------------------------------

_ROTATE = {"left": "counter_clockwise", "right": "clockwise"}


def _taken_time(op: str, value: str) -> int:
    if date_with_zone(value):
        # `2024-07-04-06:00` would be stored as 06:00, the offset read as a time (pre-QA r3).
        invalid(
            op,
            f"taken_time {value!r} {DATE_WITH_ZONE_PROBLEM}: give a date-time "
            "(`YYYY-MM-DDTHH:MM`).",
            param="taken_time",
            value=value,
        )
    text = value.strip().replace("Z", "+00:00")
    try:
        when = datetime.datetime.fromisoformat(text)
    except ValueError:
        invalid(
            op,
            f"taken_time must be an ISO 8601 date-time, not {value!r}.",
            param="taken_time",
            value=value,
        )
    # Photos stores the wall-clock time, encoded as if UTC (helpers.photo_time), so an
    # offset is dropped rather than converted: 10:00+02:00 is stored as 10:00.
    return int(when.replace(tzinfo=datetime.UTC).timestamp())


async def edit_photo(
    client: DsmClient,
    *,
    ids: list[int],
    space: str = "personal",
    rating: int | None = None,
    description: str | None = None,
    taken_time: str | None = None,
    shift_hours: float | None = None,
    rotate: str | None = None,
    favorite: bool | None = None,
) -> str:
    """Edit rating, description, taken time, rotation or favorite (spec: edit_photo)."""
    op = "Edit photo"
    sp = check_space(op, space)
    check_ids(op, ids)
    if rating is not None and not 0 <= rating <= 5:
        invalid(op, "rating must be 0–5 (0 clears it).", param="rating", value=rating)
    if taken_time is not None and shift_hours is not None:
        invalid(op, "pass taken_time or shift_hours, not both.", param="shift_hours")
    if shift_hours is not None and not math.isfinite(shift_hours):
        invalid(
            op, "shift_hours must be a finite number.", param="shift_hours", value=str(shift_hours)
        )
    if rotate is not None and rotate not in _ROTATE:
        invalid(
            op, f"unknown rotate {rotate!r}.", param="rotate", value=rotate, valid=list(_ROTATE)
        )
    fields: list[tuple[str, str, Any]] = []
    if rating is not None:
        fields.append(("rating", f"rating {rating}", rating))
    if description is not None:
        fields.append(("description", "description", description))
    if taken_time is not None:
        fields.append(("time", "taken time", _taken_time(op, taken_time)))
    if shift_hours is not None:
        fields.append(
            ("shift_time", f"taken time shifted {shift_hours:+g} h", round(shift_hours * 3600))
        )
    if rotate is not None:
        fields.append(("rotate_action", f"rotated {rotate}", _ROTATE[rotate]))
    if not fields and favorite is None:
        invalid(
            op,
            "nothing to change: pass rating, description, taken_time, shift_hours, "
            "rotate or favorite.",
            param="ids",
        )
    try:
        ph = Photos(client, sp, op)
        if favorite is not None:
            ph.require_v7("favorite", param="favorite")
        found, missing = await ph.items(ids)
        lines: list[str] = []
        rejected: list[Any] = []
        done: list[str] = []
        if found:
            # Every field in one set (verified on both versions), so each file is rewritten
            # once. The web client sends one set per field; but a taken-time change that
            # follows another edit within seconds can be undone by Photos' re-index of the
            # earlier rewrite (seen on 7.2.2), and one set leaves nothing to follow.
            # shift_hours and rotate are relative: a retry over items already changed
            # would shift or rotate them again (#322).
            relative = shift_hours is not None or rotate is not None
            if fields:
                values = {key: value for key, _label, value in fields}
                replies = await in_batches(
                    list(found),
                    lambda batch: ph.call("Browse.Item", "set", {"id": batch, **values}, version=2),
                    note=(
                        "Retry with only the ids not changed: shift_hours and rotate are "
                        "relative, so the changed items would shift or rotate again."
                        if relative
                        else ""
                    ),
                )
                for data in replies:
                    add_rejected(rejected, data.get("error_list") or [])
                done += [label for _key, label, _value in fields]
            if favorite is not None:
                refused = rejected_text(rejected)
                await in_batches(
                    list(found),
                    lambda batch: ph.call(
                        "Browse.Item",
                        "set_favorite",
                        {"id": batch, "favorite": favorite},
                        version=V7,
                    ),
                    before=(
                        f"The other changes ({', '.join(done)}) were already made to all "
                        f"{len(found):,} item(s)"
                        + (f" except those DSM rejected ({refused})." if rejected else ".")
                        if done
                        else ""
                    ),
                    step="Favorite",
                )
                done.append("favorite" if favorite else "not favorite")
            lines.append(f"Edited {len(found):,} item(s) ({space_label(sp)}): {', '.join(done)}.")
            if rejected:
                lines.append(f"  Rejected by DSM: {rejected_text(rejected)} (error_list)")
        else:
            lines.append("No items changed: none of the ids exist.")
        if missing:
            lines.append(ph.missing_note(missing))
        if found and fields:
            lines.append(_REWRITE_NOTE.format(what="edited"))
            if taken_time is not None or shift_hours is not None:
                lines.append(
                    "Photos re-indexes the files over the next seconds; another taken-time "
                    "change to them before then can be undone, so wait before changing it again."
                )
        return "\n".join(lines)
    except SynologyError as e:
        synology_error_response(op, e)


# -- edit_person / merge_people ---------------------------------------------------

_PERSON_ACTIONS = ("rename", "hide", "unhide", "set_cover")


def person_line(person: dict[str, Any]) -> str:
    """``Person 12: Jo (70 items, visible, cover: item 26).``"""
    cover = ""
    key = str(((person.get("additional") or {}).get("thumbnail") or {}).get("cache_key", ""))
    if key.split("_")[0].isdigit():
        cover = f", cover: item {key.split('_')[0]}"
    shown = "visible" if person.get("show", True) else "hidden"
    return (
        f"Person {person['id']}: {quoted_name(person.get('name'))} "
        f"({int(person.get('item_count') or 0):,} items, {shown}{cover})."
    )


# A hidden person is listed only with include_hidden (QA r1 on #831).
def _person_check(sp: str) -> str:
    """Where a person a note couldn't show is listed (#788): hidden ones only with
    include_hidden, and Shared Space's only with space=shared."""
    where = " space=shared" if sp == "shared" else ""
    return f"list_photo_collections type=person include_hidden=true{where} shows it"


async def _person_now(ph: Photos, person_id: int) -> dict[str, Any]:
    data = await ph.call("Browse.Person", "get", {"id": [person_id], "additional": ["thumbnail"]})
    listed = data.get("list", [])
    return dict(listed[0]) if listed else {"id": person_id}


async def edit_person(
    client: DsmClient,
    *,
    action: str,
    person_id: int | None = None,
    person_name: str | None = None,
    name: str | None = None,
    item_id: int | None = None,
    space: str = "personal",
) -> str:
    """Rename, hide, unhide or set a person's cover (spec: edit_person)."""
    op = "Edit person"
    sp = check_space(op, space)
    person = one_ref(op, "person", person_id, person_name)
    assert person is not None  # required
    if action not in _PERSON_ACTIONS:
        invalid(
            op,
            f"unknown action {action!r}.",
            param="action",
            value=action,
            valid=list(_PERSON_ACTIONS),
        )
    if action == "rename" and name is None:
        invalid(op, "action=rename needs name (an empty name clears it).", param="name")
    if action == "set_cover" and item_id is None:
        invalid(op, "action=set_cover needs item_id.", param="item_id")
    try:
        ph = Photos(client, sp, op)
        target = await ph.person(person)
        pid = int(target["id"])
        if action == "rename":
            await ph.call("Browse.Person", "set", {"id": pid, "name": name})
            done = f"Renamed person {pid} to {quoted_name(name)}."
        elif action in ("hide", "unhide"):
            await ph.call("Browse.Person", "show", {"id": [pid], "show": action == "unhide"})
            done = f"Person {pid} is now {'visible' if action == 'unhide' else 'hidden'}."
        else:
            # photo_id is an item of this person; DSM picks that item's face (verified).
            await ph.call("Browse.Person", "set_cover", {"id": pid, "photo_id": item_id})
            done = f"Person {pid}'s cover is now from item {item_id}."
        now = await read_back(_person_now(ph, pid))
        if isinstance(now, ReadBackFailed):
            # Done, though it can't be shown (#788).
            return "\n".join([done, now.note("the person", _person_check(sp))])
        return person_line(now)
    except SynologyError as e:
        synology_error_response(op, e)


async def merge_people(
    client: DsmClient,
    *,
    target_id: int | None = None,
    target_name: str | None = None,
    merge_ids: list[int] | None = None,
    merge_names: list[str] | None = None,
    name: str | None = None,
    space: str = "personal",
) -> str:
    """Merge people into one (spec: merge_people). Every ID is checked first: DSM
    ignores a missing ``merged_id`` and reports success."""
    op = "Merge people"
    sp = check_space(op, space)
    target = one_ref(op, "person", target_id, target_name, prefix="target")
    assert target is not None  # required
    merge = refs(op, merge_ids, merge_names, prefix="merge")
    try:
        ph = Photos(client, sp, op)
        keep = await ph.person(target)
        keep_id = int(keep["id"])
        merged: dict[int, dict[str, Any]] = {}
        for ref in merge:
            found = await ph.person(ref)
            if int(found["id"]) == keep_id:
                invalid(
                    op,
                    f"person {keep_id} is the target; it can't be merged into itself.",
                    param=ref.param,
                    value=ref.given,
                )
            merged[int(found["id"])] = found
        final = name if name is not None else str(keep.get("name") or "")
        if name is None and unescaped_length(final) != len(final):
            # The kept name came escaped (#604): sent back, it would rename the person.
            invalid(
                op,
                f"person {keep_id}'s name may hold a character replies show escaped "
                f"({final}), so keeping it can't be sent back as it is.",
                param="name",
                value=None,
                suggestion="Pass `name`: the name to keep, written plainly, without the "
                "backslash escapes shown here (they'd become part of the name).",
            )
        await ph.call(
            "Browse.Person",
            "merge",
            {"target_id": keep_id, "merged_id": list(merged), "name": final},
            version=2,
        )
        now = await read_back(_person_now(ph, keep_id))
        if isinstance(now, ReadBackFailed):
            # Merged, though the result can't be shown (#788); a retry would find the merged
            # people gone.
            return "\n".join(
                [
                    f"Merged {len(merged):,} people into person {keep_id}"
                    + (f", named {quoted_name(name)}." if name is not None else "."),
                    now.note("the person", _person_check(sp)),
                ]
            )
        items = now.get("item_count")
        count = f"{int(items):,}" if items is not None else "?"
        return (
            f"Merged {len(merged):,} people into person {keep_id} "
            f"{quoted_name(now.get('name'), beside_id=True)} (now {count} items)."
        )
    except SynologyError as e:
        synology_error_response(op, e)


# -- photo_request ------------------------------------------------------------------

_REQUEST_ACTIONS = ("create", "list", "update", "delete")


_LIBRARY = {"personal": "personal_space", "shared": "shared_space"}


def _limit(value: int) -> str:
    return "no size limit" if not value else f"{format_size(int(value))} per file"


def _expiry(value: int) -> str:
    if not value:
        return "expires never"
    from mcp_synology.core.formatting import format_timestamp

    return f"expires {format_timestamp(float(value))}"


def _request_block(req: dict[str, Any]) -> str:
    space = "Shared Space" if req.get("library") == "shared_space" else "personal space"
    lines = [
        f"Photo request {quoted_name(req.get('subject'), '(no subject)')} → "
        f"{shown_folder(req.get('folder_home_path'))} ({space})",
        f"  Link:      {req.get('sharing_link', '—')}",
        f"  Limit:     {_limit(int(req.get('filesize_limit') or 0))} · "
        f"{_expiry(int(req.get('expiration') or 0))}",
    ]
    note = str(req.get("description") or "").strip()
    if note:
        lines.append(f"  Note:      {note}")
    if req.get("is_folder_valid") is False:
        lines.append("  Warning:   its folder no longer exists, so uploads fail.")
    return "\n".join(lines)


_REQUEST_FOLDER_ADVICE = "Pass the folder as a path starting with /, such as /Inbox."
_REQUEST_MISSING_ADVICE = (
    "Pass the folder as a path starting with / (list_photo_collections type=folder lists them)."
)


async def photo_request(
    client: DsmClient,
    *,
    action: str,
    request: str | None = None,
    subject: str | None = None,
    description: str | None = None,
    folder_path: str | None = None,
    space: str = "personal",
    max_file_mib: int | None = None,
    expires: str | None = None,
) -> str:
    """Create, list, update or delete photo requests (spec: photo_request)."""
    op = "Photo request"
    sp = check_space(op, space)
    if action not in _REQUEST_ACTIONS:
        invalid(
            op,
            f"unknown action {action!r}.",
            param="action",
            value=action,
            valid=list(_REQUEST_ACTIONS),
        )
    if action == "create":
        if not (subject or "").strip():
            invalid(op, "action=create needs subject.", param="subject", value=subject)
        if not folder_path:
            invalid(op, "action=create needs folder_path.", param="folder_path")
    if action in ("update", "delete") and not request:
        invalid(
            op, f"action={action} needs request (its passphrase from action=list).", param="request"
        )
    if max_file_mib is not None and max_file_mib < 0:
        invalid(op, "max_file_mib can't be negative.", param="max_file_mib", value=max_file_mib)
    expiration = None
    if expires is not None:
        expiration = parse_expires(op, expires)
    try:
        ph = Photos(client, "personal", op)
        if action == "list":
            entries = await ph.walk("PhotoRequest", personal=True)
            rows = [
                [
                    str(e.get("passphrase", "")),
                    str(e.get("subject", "")),
                    # The cell adds " (shared)" after the folder: one holding " (" is
                    # quoted, so a folder named "/Up (shared)" can't read as Shared Space's.
                    shown_folder(e.get("folder_home_path"))
                    + (" (shared)" if e.get("library") == "shared_space" else ""),
                    _limit(int(e.get("filesize_limit") or 0)),
                    _expiry(int(e.get("expiration") or 0)).removeprefix("expires "),
                    str(e.get("sharing_link", "")),
                ]
                for e in entries
            ]
            return format_table(
                ["Request", "Subject", "Folder", "Size limit", "Expires", "Link"],
                rows,
                title=f"Photo requests ({len(rows)})",
            )
        existing = {
            str(e.get("passphrase")): e for e in await ph.walk("PhotoRequest", personal=True)
        }
        if action in ("update", "delete") and request not in existing:
            not_found(
                op,
                f"no photo request {request!r}.",
                param="request",
                value=request,
                suggestion="action=list shows the requests and their passphrases.",
            )
        if action == "delete":
            await ph.call("PhotoRequest", "delete", {"passphrase": [request]}, personal=True)
            req = existing[str(request)]
            return (
                f"Deleted photo request {quoted_name(req.get('subject'), '(no subject)')} "
                f"({request}); its link stops "
                "working."
            )
        fields: dict[str, Any] = {}
        if subject is not None:
            fields["subject"] = subject
        if description is not None:
            fields["description"] = description
        if folder_path is not None:
            # A path only: DSM takes a request's folder by path (`12` is `/12`).
            path = check_folder_path(folder_path, "folder_path", advice=_REQUEST_FOLDER_ADVICE)
            # Checked here, so a typo isn't a request into a folder that doesn't exist. The
            # caller's own text goes in, so a path passed back in a reply's quotes gets the
            # hint (QA r2 on #709); `folder` checks it the same way.
            await Photos(client, sp, op).folder(
                Ref("folder_path", name=folder_path), missing_advice=_REQUEST_MISSING_ADVICE
            )
            fields["library"] = _LIBRARY[sp]
            fields["folder_home_path"] = path
        if max_file_mib is not None:
            fields["filesize_limit"] = max_file_mib * 1024 * 1024
        if expiration is not None:
            fields["expiration"] = expiration
        if action == "create":
            fields.setdefault("filesize_limit", 0)
            fields.setdefault("expiration", 0)
            made = await ph.call(
                "PhotoRequest", "create", {"passphrase": "", **fields}, personal=True
            )
            return _request_block(made)
        if not fields:
            invalid(
                op,
                "nothing to change: pass subject, description, folder_path, max_file_mib or "
                "expires.",
                param="action",
                value=action,
            )
        await ph.call("PhotoRequest", "update", {"passphrase": request, **fields}, personal=True)
        listed = await read_back(ph.walk("PhotoRequest", personal=True))
        # The fallback shows this call's own text: escaped as DSM's would be (#604).
        shown = {k: escape_controls(v) if isinstance(v, str) else v for k, v in fields.items()}
        sent = {**existing[str(request)], **shown}
        if "folder_home_path" in fields:
            # Checked above: the old listing's "folder no longer exists" isn't this one's.
            sent.pop("is_folder_valid", None)
        if isinstance(listed, ReadBackFailed):
            # Updated, though it can't be read back (#788): the block is what was sent.
            return "\n".join(
                [
                    _request_block(sent),
                    f"  Reading the request back failed ({listed.why}), so this shows what "
                    "was sent: photo_request action=list shows it.",
                ]
            )
        now = {str(e.get("passphrase")): e for e in listed}
        return _request_block(now.get(str(request), sent))
    except SynologyError as e:
        synology_error_response(op, e)
