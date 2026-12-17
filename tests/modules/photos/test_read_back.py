"""A Photos write DSM accepted is never reported as failing because reading back failed (#788).

Each tool that reads an item back after a write goes through ``helpers.read_back``. The matrix
makes every write succeed and the reread fail four ways (a DSM error, no answer, a proxy's 502,
a refused connection), and checks that the reply's first line says what was done, that a line
says reading it back failed and where to check, that a warning is logged, and that the write
was sent once: an error there would read as the write failing, and a retry would repeat it (a
second album). The structural test finds every read that follows a write in a Photos tool and
fails on one not passed through ``read_back``.
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx
import pytest
import respx
from mcp.server.mcpserver.exceptions import ToolError

from mcp_synology.core.client.calls import _is_read as client_reads
from mcp_synology.modules.photos.albums import photo_album, photo_share_link
from mcp_synology.modules.photos.organize import (
    edit_person,
    merge_people,
    photo_request,
    tag_photos,
)
from mcp_synology.modules.photos.tasks import photo_task
from tests.modules.photos.dsm import PEOPLE, FakePhotos, captured, install, make_client

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

ALBUM = "SYNO.Foto.Browse.Album"
NORMAL = "SYNO.Foto.Browse.NormalAlbum"
COND = "SYNO.Foto.Browse.ConditionAlbum"
ITEM = "SYNO.Foto.Browse.Item"
SHARE = "SYNO.Foto.Sharing.Passphrase"
PERSON = "SYNO.Foto.Browse.Person"
REQ = "SYNO.Foto.PhotoRequest"
INFO = "SYNO.Foto.BackgroundTask.Info"


def _dsm_error(_p: dict[str, Any]) -> dict[str, Any]:
    return {"success": False, "error": {"code": 117}}


def _no_answer(_p: dict[str, Any]) -> httpx.Response:
    raise httpx.ReadTimeout("slow")


def _proxy(_p: dict[str, Any]) -> httpx.Response:
    return httpx.Response(502, text="Bad gateway")


def _refused(_p: dict[str, Any]) -> httpx.Response:
    raise httpx.ConnectError("refused")


FAILURES = {
    "dsm-error": (_dsm_error, "DSM error 117"),
    "no-answer": (_no_answer, "no answer from DSM (ReadTimeout)"),
    "proxy-502": (_proxy, "502"),
    "no-connection": (_refused, "couldn't reach DSM (ConnectError)"),
}


def _album(**over: Any) -> dict[str, Any]:
    album = captured("album-get")["list"][0]
    album.update(over)
    return {"list": [album]}


def _items(*ids: int) -> dict[str, Any]:
    return {"list": [{"id": i, "filename": f"f{i}.jpg", "folder_id": 10} for i in ids]}


def _album_case(
    action: str, write: tuple[str, str], reply: Any, lookup: bool = True, **kwargs: Any
) -> tuple[Callable[[Callable[..., Any]], FakePhotos], Any, tuple[str, str], str]:
    """``photo_album`` with the album found first (lookup), then the reread failing."""

    def setup(fail: Callable[..., Any]) -> FakePhotos:
        fake = FakePhotos()
        if lookup:
            fake.on(ALBUM, "get", 1, _album(), fail)
        else:
            fake.on(ALBUM, "get", 1, fail)
            fake.on(ALBUM, "list", 2, {"list": []})
        fake.on(ITEM, "get", 2, _items(12))
        fake.on("SYNO.Foto.UserInfo", "me", 1, captured("userinfo-me"))
        fake.on(COND, "peek_item_count", 2, {"count": 1})
        fake.on(*write, 2 if write[0] == COND else 1, reply)
        return fake

    def call(client: Any) -> Awaitable[str]:
        return photo_album(client, action=action, **kwargs)

    return setup, call, write, "list_photo_collections shows it"


CASES: dict[str, tuple[Any, Any, tuple[str, str], str]] = {
    "album create": _album_case(
        "create", (NORMAL, "create"), captured("album-create"), lookup=False, name="n", ids=[12]
    ),
    "album create_smart": _album_case(
        "create_smart",
        (COND, "create"),
        captured("condalbum-create"),
        lookup=False,
        name="n",
        condition={"keywords": ["sun"]},
    ),
    "album rename": _album_case("rename", (ALBUM, "set_name"), {}, album_id=4, name="n"),
    "album add": _album_case("add", (NORMAL, "add_item"), {"error_list": []}, album_id=4, ids=[12]),
    "album remove": _album_case(
        "remove", (NORMAL, "delete_item"), {"error_list": []}, album_id=4, ids=[12]
    ),
    "album set_cover": _album_case("set_cover", (ALBUM, "set_cover"), {}, album_id=4, ids=[12]),
    "album copy": _album_case(
        "copy", (NORMAL, "copy"), captured("album-copy"), album_id=4, name="n"
    ),
    "album set_condition": (
        lambda fail: (
            FakePhotos()
            .on(ALBUM, "get", 1, _album(type="condition"), fail)
            .on("SYNO.Foto.UserInfo", "me", 1, captured("userinfo-me"))
            .on(COND, "peek_item_count", 2, {"count": 1})
            .on(COND, "set_condition", 2, {})
        ),
        lambda client: photo_album(
            client, action="set_condition", album_id=4, condition={"keywords": ["sun"]}
        ),
        (COND, "set_condition"),
        "list_photo_collections shows it",
    ),
    "share update": (
        lambda fail: (
            FakePhotos()
            .on(ALBUM, "get", 1, captured("album-get-shared"), fail)
            .on(SHARE, "update", 1, {})
        ),
        lambda client: photo_share_link(client, action="update", album_id=4, public="view"),
        (SHARE, "update"),
        "check them in Synology Photos",
    ),
    **{
        f"person {action}": (
            lambda fail, method=method: (
                FakePhotos()
                .on(PERSON, "get", 1, captured("person-get", PEOPLE), fail)
                .on(PERSON, method, 1, {})
            ),
            lambda client, kw=kw: edit_person(client, person_id=12, **kw),
            (PERSON, method),
            "list_photo_collections type=person include_hidden=true shows it",
        )
        for action, method, kw in (
            ("rename", "set", {"action": "rename", "name": "Jo"}),
            ("hide", "show", {"action": "hide"}),
            ("unhide", "show", {"action": "unhide"}),
            ("set_cover", "set_cover", {"action": "set_cover", "item_id": 2121}),
        )
    },
    "merge people": (
        lambda fail: (
            FakePhotos()
            .on(PERSON, "list", 1, captured("person-list", PEOPLE))
            .on(PERSON, "merge", 2, captured("person-merge-missing", PEOPLE))
            .on(PERSON, "get", 1, fail)
        ),
        lambda client: merge_people(
            client, target_name="person 1", merge_names=["Person 2", "Person 3"]
        ),
        (PERSON, "merge"),
        "list_photo_collections type=person include_hidden=true shows it",
    ),
    "request update": (
        lambda fail: (
            FakePhotos().on(REQ, "list", 1, captured("request-list"), fail).on(REQ, "update", 1, {})
        ),
        lambda client: photo_request(client, action="update", request="ZxOc9Ep8q", max_file_mib=10),
        (REQ, "update"),
        "photo_request action=list shows it",
    ),
    "task clear": (
        lambda fail: (
            FakePhotos()
            .on(INFO, "list_user_task", 1, captured("bg-list-user-task"), fail)
            .on(INFO, "clear_completed_task", 1, {})
        ),
        lambda client: photo_task(client, action="clear"),
        (INFO, "clear_completed_task"),
        "photo_task with no handle lists what's left",
    ),
}


# Each case's first line: what was done, which is #788's point (QA r1 on #831).
DONE = {
    "album create": "Created album n (id 4) with 1 item(s).",
    "album create_smart": "Created smart album n (id 7).",
    "album rename": "Renamed album 4 to n.",
    "album add": "Added 1 item(s) to album 4.",
    "album remove": "Removed 1 item(s) from album 4.",
    "album set_cover": "Album 4's cover is now item 12.",
    "album copy": "Copied album 4 to n",
    "album set_condition": "Album 4's condition is replaced.",
    "share update": "Album 4 is shared with the requested settings;",
    "person rename": "Renamed person 12 to Jo.",
    "person hide": "Person 12 is now hidden.",
    "person unhide": "Person 12 is now visible.",
    "person set_cover": "Person 12's cover is now from item 2121.",
    "merge people": "Merged 2 people into person 12.",
    "request update": "Photo request mcp spec → /mcp-spec-capture",
    "task clear": "Removed the finished tasks from the list.",
}


def test_every_case_names_what_was_done() -> None:
    assert set(DONE) == set(CASES)


@respx.mock
@pytest.mark.parametrize("failure", list(FAILURES))
@pytest.mark.parametrize("case", list(CASES))
async def test_a_failed_read_back_is_no_error(
    case: str, failure: str, caplog: pytest.LogCaptureFixture
) -> None:
    setup, call, write, check = CASES[case]
    fail, why = FAILURES[failure]
    fake = setup(fail)
    install(fake)
    client = make_client()
    with caplog.at_level("WARNING", logger="mcp_synology.modules.photos.helpers"):
        async with client:
            out = await call(client)  # not an error: the write went through
    assert out.splitlines()[0].startswith(DONE[case]), out
    if case == "request update":
        assert "10 MiB per file" in out, out  # what was sent, not the old listing
    assert "back failed (" in out, out
    assert why in out, out
    assert check in out, out
    fake.one(*write)  # sent once
    assert any(
        r.levelname == "WARNING" and "Reading back after a write DSM accepted failed" in r.message
        for r in caplog.records
    ), caplog.text


async def _created(fail: Callable[..., Any]) -> tuple[str, FakePhotos]:
    fake = FakePhotos().on(ALBUM, "get", 1, fail).on(ALBUM, "list", 2, {"list": []})
    fake.on(ITEM, "get", 2, _items(12)).on(NORMAL, "create", 1, captured("album-create"))
    install(fake)
    client = make_client()
    async with client:
        out = await photo_album(client, action="create", name="n", ids=[12])
    return out, fake


@respx.mock
async def test_a_created_album_is_named_with_its_id() -> None:
    """The issue's case: the album exists, so the reply gives its ID to use, not an error a
    retry would answer with a second album."""
    out, fake = await _created(_dsm_error)
    lines = out.splitlines()
    assert lines[0] == "Created album n (id 4) with 1 item(s).", out
    assert lines[-1].startswith("  Reading the album back failed (DSM error 117: "), out
    fake.one(NORMAL, "create")


@respx.mock
async def test_a_read_back_that_works_shows_the_item() -> None:
    out, _ = await _created(lambda _p: {"success": True, "data": _album()})
    assert out.splitlines()[-1].startswith("Album 4: mcp-spec-album · normal"), out


@respx.mock
async def test_an_unexpected_error_in_a_read_back_is_raised() -> None:
    """Only DSM's and the network's failures are a failed read back; a bug isn't hidden."""

    def broken(_p: dict[str, Any]) -> dict[str, Any]:
        return {"success": True, "data": {"list": "not a list"}}

    with pytest.raises(Exception) as exc:
        await _created(broken)
    assert "back failed" not in str(exc.value)


# -- structural guard ---------------------------------------------------------------

ROOT = Path(__file__).parents[3] / "src" / "mcp_synology" / "modules" / "photos"


def _reads(method: str) -> bool:
    """A DSM method that only reads: the client's own rule (core/client/calls.py), plus `peek`."""
    return client_reads(method) or method.startswith("peek")


# Reads that follow a write in the file but not when the tool runs: (file, function, the
# call as written) -> (how many such unwrapped calls, why). Counted, so wrapping one and
# leaving another identical call bare is still caught (pre-QA r3 on #831).
NOT_AFTER_A_WRITE = {
    (
        "albums.py",
        "_photo_album",
        "ph.call('Browse.ConditionAlbum', 'peek_item_count', {'condition': cond}, version=2, "
        "personal=True)",
    ): (2, "each smart-album branch counts before its own write"),
}


def _method(call: ast.Call) -> str | None:
    f = call.func
    if isinstance(f, ast.Attribute) and f.attr == "call" and len(call.args) >= 2:
        m = call.args[1]
        if isinstance(m, ast.Constant) and isinstance(m.value, str):
            return m.value
    return None


def _is_read(call: ast.Call) -> bool:
    f = call.func
    if isinstance(f, ast.Attribute) and f.attr == "walk":
        return True
    if isinstance(f, ast.Name) and f.id.endswith("_now"):  # _album_now, _person_now
        return True
    method = _method(call)
    return method is not None and _reads(method)


def _reads_after_writes() -> list[tuple[str, str, str, bool]]:
    """Every read that follows (by line) a write in a Photos function: (file, function,
    call, passed to read_back)."""
    found = []
    for path in sorted(ROOT.rglob("*.py")):
        for fn in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(fn, ast.AsyncFunctionDef):
                continue
            nodes = [n for n in ast.walk(fn) if isinstance(n, ast.Call)]
            # read_back(<read>), or read_back(<deadline>.cut(<read>, …)) (#638).
            wrapped = {
                id(inner)
                for n in nodes
                if isinstance(n.func, ast.Name) and n.func.id == "read_back"
                for a in n.args
                for inner in (
                    [a, a.args[0]]
                    if isinstance(a, ast.Call)
                    and isinstance(a.func, ast.Attribute)
                    and a.func.attr == "cut"
                    and a.args
                    else [a]
                )
            }
            writes = [n.lineno for n in nodes if (m := _method(n)) is not None and not _reads(m)]
            if not writes:
                continue
            for n in nodes:
                if n.lineno > min(writes) and _is_read(n):
                    name = path.relative_to(ROOT).as_posix()
                    found.append((name, fn.name, ast.unparse(n), id(n) in wrapped))
    return found


def test_every_read_after_a_write_goes_through_read_back() -> None:
    found = _reads_after_writes()
    assert any(wrapped for *_, wrapped in found)  # the walk sees read_back's reads
    bare: dict[tuple[str, str, str], int] = {}
    for file, fn, call, wrapped in found:
        if not wrapped:
            bare[(file, fn, call)] = bare.get((file, fn, call), 0) + 1
    unexpected = {key: n for key, n in bare.items() if n != NOT_AFTER_A_WRITE.get(key, (0, ""))[0]}
    assert not unexpected, f"reads after a write not passed through read_back (#788): {unexpected}"
    stale = [key for key in NOT_AFTER_A_WRITE if key not in bare]
    assert not stale, f"NOT_AFTER_A_WRITE entries that no longer match: {stale}"


# -- tag_photos: the tags a failed add had created are named --------------------------

TAG = "SYNO.Foto.Browse.GeneralTag"


async def _tag(fake: FakePhotos, ids: list[int], tags: list[str]) -> str:
    install(fake)
    client = make_client()
    async with client:
        with pytest.raises(ToolError) as exc:
            await tag_photos(client, action="add", ids=ids, tags=tags)
    return str(exc.value)


@respx.mock
@pytest.mark.parametrize("failure", list(FAILURES))
async def test_a_failed_first_tagging_names_the_created_tags(failure: str) -> None:
    fail, why = FAILURES[failure]
    fake = FakePhotos().on(ITEM, "get", 2, _items(12)).on(TAG, "list", 1, {"list": []})
    fake.on(TAG, "create", 1, {"tag": {"id": 9, "name": "new"}}).on(ITEM, "add_tag", 1, fail)
    err = await _tag(fake, [12], ["new"])
    assert "Created the tag(s) new (they stay)." in err, err
    assert why in err, err
    assert "on no item" not in err  # an add with no answer may have tagged it


@respx.mock
async def test_a_failed_later_batch_names_the_created_tags_and_the_tagged_items() -> None:
    fake = FakePhotos().on(ITEM, "get", 2, _items(*range(1, 151)))
    fake.on(TAG, "list", 1, {"list": []}).on(TAG, "create", 1, {"tag": {"id": 9, "name": "new"}})
    fake.on(ITEM, "add_tag", 1, {"error_list": []}, _dsm_error)
    err = await _tag(fake, list(range(1, 151)), ["new"])
    assert "Created the tag(s) new (they stay). Already changed 100 of 150 item(s)" in err, err


@respx.mock
@pytest.mark.parametrize("failure", list(FAILURES))
async def test_a_failed_later_create_names_the_tags_created_before(failure: str) -> None:
    fail, why = FAILURES[failure]
    fake = FakePhotos().on(ITEM, "get", 2, _items(12)).on(TAG, "list", 1, {"list": []})
    fake.on(TAG, "create", 1, {"tag": {"id": 9, "name": "new"}}, fail)
    err = await _tag(fake, [12], ["new", "newer"])
    assert "Created the tag(s) new (they stay). No item was tagged." in err, err
    assert why in err, err
    assert not fake.of(ITEM, "add_tag")


@respx.mock
async def test_a_failed_first_create_is_the_plain_error() -> None:
    fake = FakePhotos().on(ITEM, "get", 2, _items(12)).on(TAG, "list", 1, {"list": []})
    fake.on(TAG, "create", 1, _dsm_error)
    err = await _tag(fake, [12], ["new"])
    assert "Created" not in err, err


@respx.mock
async def test_a_moved_request_doesnt_repeat_the_old_folder_warning() -> None:
    """Pre-QA: the fallback merged the old listing, whose folder was gone, with the new
    folder the call had just checked."""
    listed = captured("request-list")
    listed["list"][0]["is_folder_valid"] = False
    fake = FakePhotos().on(REQ, "list", 1, listed, _dsm_error).on(REQ, "update", 1, {})
    fake.on("SYNO.Foto.Browse.Folder", "get", 2, captured("folder-get-by-name"))
    install(fake)
    client = make_client()
    async with client:
        out = await photo_request(
            client, action="update", request="ZxOc9Ep8q", folder_path="/mcp-spec-capture"
        )
    assert "no longer exists" not in out, out
    assert "Reading the request back failed" in out, out


@respx.mock
@pytest.mark.parametrize("name", [None, "Jo"])
async def test_a_merge_whose_read_back_fails_names_what_was_set(name: str | None) -> None:
    fake = FakePhotos().on(PERSON, "list", 1, captured("person-list", PEOPLE))
    fake.on(PERSON, "merge", 2, captured("person-merge-missing", PEOPLE))
    fake.on(PERSON, "get", 1, _dsm_error)
    install(fake)
    client = make_client()
    async with client:
        out = await merge_people(
            client, target_name="person 1", merge_names=["Person 2", "Person 3"], name=name
        )
    first = out.splitlines()[0]
    want = "into person 12, named Jo." if name else "into person 12."
    assert first.endswith(want), out


@respx.mock
@pytest.mark.parametrize("space", ["personal", "shared"])
async def test_a_person_note_points_at_the_persons_space(space: str) -> None:
    api = PERSON if space == "personal" else PERSON.replace("Foto.", "FotoTeam.")
    fake = FakePhotos().on(api, "get", 1, captured("person-get", PEOPLE), _dsm_error)
    fake.on(api, "show", 1, {})
    install(fake)
    client = make_client()
    async with client:
        out = await edit_person(client, action="hide", person_id=12, space=space)
    shared = " space=shared" if space == "shared" else ""
    assert f"list_photo_collections type=person include_hidden=true{shared} shows it" in out, out
