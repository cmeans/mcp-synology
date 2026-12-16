"""list_recycle_bin against a real recycle bin on vdsm (#333).

The shares the bake creates have no recycle bin; the user home service has one (bake
v5+), so these tests delete into ``/home/#recycle`` as the test user.

Run: ``uv run pytest tests/vdsm -m vdsm --dsm-version 7.2.2 -k vdsm_recycle``
"""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from typing import TYPE_CHECKING, Any

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from mcp_synology.core.dsm_values import dsm_str
from mcp_synology.modules.filestation.helpers import ensure_known_shares
from mcp_synology.modules.filestation.listing import list_files, list_recycle_bin, list_shares
from mcp_synology.modules.filestation.operations.create import create_folder
from mcp_synology.modules.filestation.operations.delete import delete_files
from mcp_synology.modules.filestation.operations.restore import restore_from_recycle_bin
from mcp_synology.modules.filestation.paths import resolve_paths
from mcp_synology.modules.filestation.transfer import upload_file

if TYPE_CHECKING:
    from pathlib import Path

    from mcp_synology.core.client import DsmClient

pytestmark = pytest.mark.vdsm


async def _clean(client: DsmClient, top: str) -> None:
    """Remove ``/home/<top>`` and every trace of it in the bin.

    The bin copy is deleted (permanently: it's inside #recycle) before and after the
    live folder, so a second copy never lands next to the first under another name.
    """
    for paths in ([f"/home/#recycle/{top}"], [f"/home/{top}"], [f"/home/#recycle/{top}"]):
        with contextlib.suppress(ToolError):
            await delete_files(client, paths=paths, recycle_bin_status={})
    left = await list_recycle_bin(client, share="home", pattern=f"{top}*")
    assert "(0 found in" in left, left


async def test_pattern_finds_a_file_deleted_from_a_subfolder(
    nas_client: Any, tmp_path: Path
) -> None:
    """The 0.10.0rc3 case: a pattern missed a file in a subfolder of the bin."""
    client: DsmClient = nas_client[0]
    top = f"t333-{uuid.uuid4().hex[:8]}"
    name = f"b2-{uuid.uuid4().hex[:6]}.txt"
    local = tmp_path / name
    local.write_text("deleted into a subfolder of the bin")
    try:
        await create_folder(client, paths=[f"/home/{top}/sub/deeper", f"/home/{top}/sub/empty"])
        for folder in ("sub", "sub/deeper"):
            await upload_file(
                client,
                local_path=str(local),
                dest_folder=f"/home/{top}/{folder}",
                allowed_roots=[tmp_path],
            )
        out = await delete_files(client, paths=[f"/home/{top}"], recycle_bin_status={})
        assert "recycle bin" in out.lower(), out

        # The file sits two levels down in the bin, and a copy three levels down.
        found = await list_recycle_bin(client, share="home", pattern=name, recycle_bin_status={})
        assert f"{top}/sub/{name}" in found and f"{top}/sub/deeper/{name}" in found, found
        assert "(2 found in" in found and "subfolders included" in found
        # A bare word matches anywhere in the name, as DSM's own pattern does.
        assert f"{top}/sub/{name}" in await list_recycle_bin(
            client, share="home", pattern=name[3:9].upper()
        )
        # Folders match too, shown with a slash. DSM doesn't keep an empty folder in the
        # bin (DSM 7.1 and 7.3.2): sub/empty is gone, sub/deeper (it holds a file) isn't.
        folders = await list_recycle_bin(client, share="home", pattern=f"{top}*,deeper,empty")
        assert f"{top}/sub/deeper/" in folders and f"{top}/ " in folders, folders
        assert f"{top}/sub/empty" not in folders, folders

        # The path as shown is what a restore takes.
        # Its folder was deleted with it, so the restore re-creates it (DSM alone gives 1002).
        restored = await restore_from_recycle_bin(client, share="home", paths=[f"{top}/sub/{name}"])
        assert "Restored" in restored, restored
        assert f"Re-created /home/{top}/sub (no longer there) to restore into." in restored
        assert name in await list_files(client, path=f"/home/{top}/sub")
        left = await list_recycle_bin(client, share="home", pattern=name)
        assert "(1 found in" in left and f"{top}/sub/deeper/{name}" in left, left
    finally:
        await _clean(client, top)


async def test_listings_say_dsm_sorts_folders_and_files_separately(
    nas_client: Any, tmp_path: Path
) -> None:
    """DSM groups by type: ascending folders first, descending files first (#333)."""
    client: DsmClient = nas_client[0]
    top = f"/home/t333s-{uuid.uuid4().hex[:8]}"
    local = tmp_path / "a-file.txt"
    local.write_text("x")
    try:
        await create_folder(client, paths=[f"{top}/a-folder"])
        await upload_file(client, local_path=str(local), dest_folder=top, allowed_roots=[tmp_path])
        for direction, first, second in (
            ("asc", "a-folder/", "a-file.txt"),
            ("desc", "a-file.txt", "a-folder/"),
        ):
            for sort_by in ("name", "mtime", "size"):
                out = await list_files(client, path=top, sort_by=sort_by, sort_direction=direction)
                assert out.index(first) < out.index(second), (sort_by, direction, out)
                group = "folders" if direction == "asc" else "files"
                assert f"DSM sorts folders and files separately; {group} come first." in out
    finally:
        await _clean(client, top.rsplit("/", 1)[1])


async def test_hidden_recycle_pages_every_item_once(nas_client: Any) -> None:
    """#389: with #recycle hidden, paging /home visits every other entry exactly once,
    in both sort directions, and every page gives the same total."""
    import re

    client: DsmClient = nas_client[0]
    top = f"t389-{uuid.uuid4().hex[:8]}"
    try:
        # Something in the bin, so /home/#recycle exists; entries to page through.
        await create_folder(client, paths=[f"/home/{top}-{n}" for n in ("a", "b", "c", "gone")])
        await delete_files(client, paths=[f"/home/{top}-gone"], recycle_bin_status={})

        raw = await client.request(
            "SYNO.FileStation.List", "list", version=2, params={"folder_path": "/home"}
        )
        names = [f["name"] for f in raw["files"]]
        assert "#recycle" in names, names
        expected = sorted(n for n in names if n != "#recycle")

        # A page that ends just before #recycle must not promise one that turns out
        # empty: for each direction, a limit equal to #recycle's position puts it right
        # after the first page, wherever DSM sorts it.
        positions = {}
        for direction in ("asc", "desc"):
            ordered = await client.request(
                "SYNO.FileStation.List",
                "list",
                version=2,
                params={"folder_path": "/home", "sort_by": "name", "sort_direction": direction},
            )
            positions[direction] = [f["name"] for f in ordered["files"]].index("#recycle")
        limits = {2, len(expected), *(p for p in positions.values() if p > 0)}
        for limit in sorted(limits):
            for direction in ("asc", "desc"):
                seen: list[str] = []
                offset = 0
                while True:
                    out = await list_files(
                        client,
                        path="/home",
                        limit=limit,
                        offset=offset,
                        sort_direction=direction,
                        hide_recycle=True,
                    )
                    assert f"({len(expected)} items)" in out, out
                    assert "#recycle" not in out.replace("(#recycle hidden)", ""), out
                    seen += [n for n in expected if re.search(rf"\s{re.escape(n)}/?\s", out)]
                    hint = re.search(r"Use offset=(\d+)", out)
                    if not hint:
                        break
                    offset = int(hint.group(1))
                assert sorted(seen) == expected, (limit, direction, seen)
    finally:
        for name in ("a", "b", "c", "gone"):
            await _clean(client, f"{top}-{name}")


async def _home_takes_only_its_listed_name(client: DsmClient, tmp_path: Path) -> None:
    """#353: DSM takes an ordinary share in any case, but the home service only as /home.

    So the share check sends the name as listed, and a /Home that does reach
    list_recycle_bin says it's not there, never "cannot be recovered".
    """
    assert "TESTSHARE" in await list_files(client, path="/TESTSHARE")
    with pytest.raises(ToolError, match="/Home doesn't exist on the NAS"):
        await list_files(client, path="/Home")
    known: set[str] = set()
    assert await ensure_known_shares(client, ["/Home/x", "Testshare"], known, "paths") == [
        "/home/x",
        "/testshare",
    ]
    assert "home" in known

    top = f"t353-{uuid.uuid4().hex[:8]}"
    local = tmp_path / "f.txt"
    local.write_text("deleted, then listed through share=Home")
    try:
        await create_folder(client, paths=[f"/home/{top}"])
        await create_folder(client, paths=[f"/home/{top}/sub"])
        await upload_file(
            client, local_path=str(local), dest_folder=f"/home/{top}", allowed_roots=[tmp_path]
        )
        # The existence probes ask for one entry: DSM's limit=0 lists them all.
        for limit, count in ((0, 2), (1, 1)):
            data = await client.request(
                "SYNO.FileStation.List",
                "list",
                params={"folder_path": f"/home/{top}", "limit": limit},
            )
            assert len(data["files"]) == count and data["total"] == 2, (limit, data)
        await delete_files(client, paths=[f"/home/{top}"], recycle_bin_status={})
        [share] = await ensure_known_shares(client, ["Home"], known, "share")
        found = await list_recycle_bin(client, share=share, pattern=top)
        assert f"{top}/" in found, found
        status: dict[str, bool] = {}
        with pytest.raises(ToolError, match="The user home folder is /home"):
            await list_recycle_bin(client, share="Home", recycle_bin_status=status)
        assert status == {}
    finally:
        await _clean(client, top)


async def test_home_takes_only_its_listed_name(nas_client: Any, tmp_path: Path) -> None:
    await _home_takes_only_its_listed_name(nas_client[0], tmp_path)


async def test_home_takes_only_its_listed_name_admin(admin_client: Any, tmp_path: Path) -> None:
    await _home_takes_only_its_listed_name(admin_client[0], tmp_path)


async def _recycle_column(client: DsmClient) -> tuple[dict[str, str], dict[str, bool], str]:
    cache: dict[str, bool] = {}
    out = await list_shares(client, recycle_bin_status=cache)
    rows = [ln.split() for ln in out.splitlines() if ln.startswith("  ") and " /" in ln]
    labels = {"check": "couldn't check", "yet": "none yet"}
    column = {r[0]: labels.get(r[-1], r[-1]) for r in rows}
    return column, cache, out


async def _every_shares_bin(client: DsmClient, *, admin: bool) -> None:
    """#255, #335: list_shares checks every share's bin, in a fresh session too.

    The bake's shares have no recycle bin; the user home service has one. Only an admin
    can read a share's setting, so for anyone else a share with no #recycle folder is
    "none yet", not "disabled", and isn't cached (#409).
    """
    column, cache, out = await _recycle_column(client)
    assert column.get("home") == "enabled", out
    off = "disabled" if admin else "none yet"
    assert column.get("testshare") == off, out
    assert set(column.values()) <= {"enabled", off}, out
    known = {n: s == "enabled" for n, s in column.items() if s in ("enabled", "disabled")}
    assert cache == known, out


async def test_list_shares_shows_every_shares_bin(nas_client: Any) -> None:
    await _every_shares_bin(nas_client[0], admin=False)


async def test_list_shares_shows_every_shares_bin_admin(admin_client: Any) -> None:
    await _every_shares_bin(admin_client[0], admin=True)


async def _raw_delete(client: DsmClient, path: str) -> None:
    """Delete ``path`` with DSM's own Delete task, past delete_files' refusals."""
    started = await client.request(
        "SYNO.FileStation.Delete",
        "start",
        version=2,
        params={"path": path, "recursive": "true"},
    )
    task = dsm_str(started["taskid"])
    finished = False
    try:
        for _ in range(60):
            status = await client.request(
                "SYNO.FileStation.Delete", "status", version=2, params={"taskid": task}
            )
            if status.get("finished"):
                finished = True
                assert not status.get("error") and not status.get("errors"), status
                return
            await asyncio.sleep(0.5)
        pytest.fail(f"DSM's delete of {path} didn't finish")
    finally:
        if not finished:
            # A finished Delete is already released (stop answers 401, #162); an unfinished
            # one would keep running into later tests.
            with contextlib.suppress(Exception):
                await client.request(
                    "SYNO.FileStation.Delete", "stop", version=2, params={"taskid": task}
                )


async def _bin_folder_deleted(client: DsmClient, tmp_path: Path) -> None:
    """#409: after /home/#recycle itself is deleted, the bin is still on. The next delete
    re-creates it, and the same session (one shared cache) says so and lists the file."""
    top = f"t409-{uuid.uuid4().hex[:8]}"
    name = f"f-{uuid.uuid4().hex[:6]}.txt"
    local = tmp_path / name
    local.write_text("deleted after #recycle was")
    status: dict[str, bool] = {}
    try:
        await create_folder(client, paths=[f"/home/{top}"])
        await upload_file(
            client, local_path=str(local), dest_folder=f"/home/{top}", allowed_roots=[tmp_path]
        )
        # delete_files refuses the bin itself since #479; DSM's own Delete still removes it
        # (as the test user and as admin), which is what #409 is about.
        # The tool refuses it through resolve_paths (#510); DSM's own Delete still removes it.
        with pytest.raises(ToolError, match="whole recycle bin"):
            await resolve_paths(client, set(), "delete_files", "paths", ["/home/#recycle"])
        await _raw_delete(client, "/home/#recycle")
        out = await list_recycle_bin(client, share="home", recycle_bin_status=status)
        assert "cannot be recovered" not in out, out
        out = await delete_files(client, paths=[f"/home/{top}/{name}"], recycle_bin_status=status)
        assert out.startswith("[+] Deleted"), out  # not "Permanently deleted"
        assert "Recycle bin is enabled on /home" in out, out
        found = await list_recycle_bin(
            client, share="home", pattern=name, recycle_bin_status=status
        )
        assert f"{top}/{name}" in found, found
        column, _cache, shares = await _recycle_column(client)
        assert column.get("home") == "enabled", shares
    finally:
        await _clean(client, top)


async def test_bin_folder_deleted_bin_still_on(nas_client: Any, tmp_path: Path) -> None:
    await _bin_folder_deleted(nas_client[0], tmp_path)


async def test_bin_folder_deleted_bin_still_on_admin(admin_client: Any, tmp_path: Path) -> None:
    await _bin_folder_deleted(admin_client[0], tmp_path)


async def test_a_users_home_bin_is_homes_user_recycle(
    nas_client: Any, admin_client: Any, nas_persona: Any, tmp_path: Path
) -> None:
    """Pre-QA on #479: the test user's /home/#recycle is /homes/<user>/#recycle to an
    administrator, so delete_files, move_files and rename refuse that path as a whole bin,
    and deleting inside it is reported as permanent: vdsm's /homes has its own bin off (with
    it on, DSM keeps the items in /homes/#recycle/<user>/#recycle, seen on seska, #610)."""
    user: DsmClient = nas_client[0]
    admin: DsmClient = admin_client[0]
    top = f"t479h-{uuid.uuid4().hex[:8]}"
    user_bin = f"/homes/{nas_persona.username}/#recycle"
    local = tmp_path / "f.txt"
    local.write_text("deleted by the user, seen by the admin through /homes")
    try:
        await create_folder(user, paths=[f"/home/{top}"])
        await upload_file(
            user, local_path=str(local), dest_folder=f"/home/{top}", allowed_roots=[tmp_path]
        )
        await delete_files(user, paths=[f"/home/{top}"], recycle_bin_status={})
        # The same folder: what the user deleted into /home/#recycle is in the admin's view.
        assert f"{top}/" in await list_files(admin, path=user_bin)

        # Refused by the tools' entry point (#510), for each tool that writes to its target.
        for tool, param in (("delete_files", "paths"), ("move_files", "paths"), ("rename", "path")):
            with pytest.raises(ToolError, match="whole recycle bin of"):
                await resolve_paths(admin, set(), tool, param, [user_bin])
        assert f"{top}/" in await list_files(admin, path=user_bin)

        out = await delete_files(admin, paths=[f"{user_bin}/{top}"], recycle_bin_status={})
        assert out.startswith("[+] Permanently deleted 1 item(s):"), out
        assert "can be recovered" not in out, out
        left = await list_recycle_bin(user, share="home", pattern=f"{top}*")
        assert "(0 found in" in left, left
    finally:
        await _clean(user, top)
