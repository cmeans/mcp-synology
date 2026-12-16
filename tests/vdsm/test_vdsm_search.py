"""search_files against virtual-dsm: date-filter bounds and a search with no filters (#306).

Run with: uv run pytest -m vdsm -v tests/vdsm/test_vdsm_search.py
"""

from __future__ import annotations

import contextlib
import json
import os
import shlex
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import pytest

from tests.vdsm.conftest import _ssh
from tests.vdsm.golden_image import load_golden_meta

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from tests.vdsm.container import VirtualDsmContainer

pytestmark = pytest.mark.vdsm

_BASE = 1_700_000_000  # 2023-11-14 22:13:20 UTC
_T2 = _BASE + 200


def _iso(t: int) -> str:
    return datetime.fromtimestamp(t, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


@pytest.fixture
def dated_folder(vdsm_container: VirtualDsmContainer, dsm_version: str) -> Iterator[str]:
    """f0..f4 modified at _BASE + 0, 100, … 400 s, and g at _T2 + 0.9 s (set over SSH)."""
    password = str(load_golden_meta(dsm_version).get("admin_password", ""))
    folder = f"/testshare/mcp306-{os.urandom(3).hex()}"
    on_volume = f"/volume1{folder}"
    files = [f"printf x > f{i}.txt && touch -d @{_BASE + 100 * i} f{i}.txt" for i in range(5)]
    cmd = " && ".join(
        [f"mkdir -p {on_volume}", f"cd {on_volume}", *files, "printf x > g.txt"]
        + [f"touch -d @{_T2}.9 g.txt", f"chmod -R a+r {on_volume}"]
    )
    try:
        rc, out = _ssh(vdsm_container, password, f"sh -c {shlex.quote(cmd)}", 60)
        assert rc == 0, out
        # g's fraction must really be there, or the T+0.9 s check below proves nothing.
        rc, out = _ssh(vdsm_container, password, f"stat -c %y {on_volume}/g.txt", 30, sudo=False)
        assert rc == 0 and ":40.9" in out, out
        yield folder
    finally:
        _ssh(vdsm_container, password, f"rm -rf {on_volume}", 60)


def _names(result: str) -> list[str]:
    return sorted(
        word
        for line in result.splitlines()
        for word in line.split()
        if word.endswith(".txt") and "/" not in word  # the name column, not the path
    )


class TestVdsmSearchFilters:
    async def test_no_filters_lists_everything(self, nas_client: Any, dated_folder: str) -> None:
        """With filetype=all and nothing to match on, DSM refuses the search as "Search
        folder access denied" (error 600, for any account); search_files sends pattern "*"
        instead (#306). Run as the non-admin test user, the default persona."""
        from mcp_synology.modules.filestation.search import search_files

        result = await search_files(nas_client[0], folder_path=dated_folder)
        assert _names(result) == ["f0.txt", "f1.txt", "f2.txt", "f3.txt", "f4.txt", "g.txt"]

    async def test_a_filetype_alone_is_searched(self, nas_client: Any, dated_folder: str) -> None:
        """filetype=file or dir with nothing else to match on is sent as is (no "*"), which
        DSM answers, unlike filetype=all alone: on every version, since #892 would read a 600
        here as a busy NAS (pre-QA r4)."""
        from mcp_synology.modules.filestation.search import search_files

        files = await search_files(nas_client[0], folder_path=dated_folder, filetype="file")
        assert _names(files) == ["f0.txt", "f1.txt", "f2.txt", "f3.txt", "f4.txt", "g.txt"]
        folders = await search_files(nas_client[0], folder_path=dated_folder, filetype="dir")
        assert "0 results found" in folders, folders

    async def test_mtime_from_is_inclusive_and_mtime_to_exclusive(
        self, admin_client: Any, dated_folder: str
    ) -> None:
        """#306: mtime_from matches a file modified at exactly that second; one at T+0.9 s
        counts as T (it doesn't match T+1); mtime_to leaves out a file at exactly T."""
        from mcp_synology.modules.filestation.search import search_files

        client = admin_client[0]
        since = await search_files(client, folder_path=dated_folder, mtime_from=_iso(_T2))
        assert _names(since) == ["f2.txt", "f3.txt", "f4.txt", "g.txt"]
        after = await search_files(client, folder_path=dated_folder, mtime_from=_iso(_T2 + 1))
        assert _names(after) == ["f3.txt", "f4.txt"]
        before = await search_files(client, folder_path=dated_folder, mtime_to=_iso(_T2))
        assert _names(before) == ["f0.txt", "f1.txt"]


class TestVdsmFolderChecks:
    """#517: a missing folder, a padded one and a file where a folder is expected got
    misleading DSM answers (600 "access denied", a lost task the reply called retryable, List's
    401 "Unknown error"). search_files and list_files now check with getinfo first, so each is
    named for what it is. Run as the non-admin test user and as admin."""

    @pytest.fixture(params=["nas_client", "admin_client"])
    def client(self, request: pytest.FixtureRequest) -> Any:
        return request.getfixturevalue(request.param)[0]

    @staticmethod
    def _error(exc: pytest.ExceptionInfo[Any]) -> dict[str, Any]:
        import json

        return json.loads(str(exc.value))["error"]  # type: ignore[no-any-return]

    @pytest.mark.parametrize("suffix", ["/gone", " "])
    async def test_search_a_missing_folder(
        self, client: Any, dated_folder: str, suffix: str
    ) -> None:
        from mcp.server.mcpserver.exceptions import ToolError

        from mcp_synology.core.display import shown
        from mcp_synology.modules.filestation.search import search_files

        missing = dated_folder + suffix
        with pytest.raises(ToolError) as exc:
            await search_files(client, folder_path=missing, pattern="x")
        error = self._error(exc)
        assert (error["code"], error["retryable"]) == ("not_found", False), error
        assert (
            error["message"] == f"Search files failed: {shown(missing)} doesn't exist on the NAS."
        )

    async def test_search_a_file(self, client: Any, dated_folder: str) -> None:
        from mcp.server.mcpserver.exceptions import ToolError

        from mcp_synology.modules.filestation.search import search_files

        with pytest.raises(ToolError) as exc:
            await search_files(client, folder_path=f"{dated_folder}/f0.txt", pattern="x")
        error = self._error(exc)
        assert (error["code"], error["retryable"]) == ("invalid_parameter", False), error
        assert "is a file, not a folder" in error["message"]

    @pytest.mark.parametrize("below", ["child", "x/y/child"])  # deep: 401 above it too
    async def test_list_a_path_under_a_file(
        self, client: Any, dated_folder: str, below: str
    ) -> None:
        from mcp.server.mcpserver.exceptions import ToolError

        from mcp_synology.modules.filestation.listing import list_files

        with pytest.raises(ToolError) as exc:
            await list_files(client, path=f"{dated_folder}/f0.txt/{below}")
        error = self._error(exc)
        # getinfo answers 401 for it too; its parent is a file, so it can't exist.
        assert (error["code"], error["retryable"]) == ("not_found", False), error
        assert error["message"] == (
            f"List files failed: {dated_folder}/f0.txt/{below} doesn't exist on the NAS: "
            f"{dated_folder}/f0.txt is a file."
        ), error

    @pytest.mark.parametrize("below", ["child", "x/y/child"])
    async def test_search_a_path_under_a_file(
        self, client: Any, dated_folder: str, below: str
    ) -> None:
        from mcp.server.mcpserver.exceptions import ToolError

        from mcp_synology.modules.filestation.search import search_files

        with pytest.raises(ToolError) as exc:
            await search_files(client, folder_path=f"{dated_folder}/f0.txt/{below}", pattern="x")
        error = self._error(exc)
        assert (error["code"], error["retryable"]) == ("not_found", False), error
        assert error["message"] == (
            f"Search files failed: {dated_folder}/f0.txt/{below} doesn't exist on the NAS: "
            f"{dated_folder}/f0.txt is a file."
        ), error


class TestVdsmUnreadableFolder:
    """#703: search_files on a folder the account can't read. DSM answered an ACL-denied
    folder with 600 "Search folder access denied" (filestation_error) and a POSIX-denied one
    (root's, mode 700) with a task it then lost, which read as retryable. getinfo's permissions
    tell first, as get_dir_size reads them (#336)."""

    @pytest.mark.parametrize("sub", ["acl", "posix"])
    async def test_refused_as_permission_denied(
        self,
        nas_client: Any,
        denied_folders: str,
        sub: str,
    ) -> None:
        import json

        from mcp.server.mcpserver.exceptions import ToolError

        from mcp_synology.modules.filestation.search import search_files

        folder = f"{denied_folders}/{sub}"
        with pytest.raises(ToolError) as exc:
            await search_files(nas_client[0], folder_path=folder, pattern="x")
        error = json.loads(str(exc.value))["error"]
        assert (error["code"], error["retryable"]) == ("permission_denied", False), error
        assert error["message"] == (
            f"Search files failed: no permission to read {folder} on the NAS."
        ), error

    @pytest.mark.parametrize("sub", ["acl", "posix"])
    async def test_searched_for_admin(
        self,
        admin_client: Any,
        denied_folders: str,
        sub: str,
    ) -> None:
        """The check doesn't misfire for an account that can read the folder."""
        from mcp_synology.modules.filestation.search import search_files

        result = await search_files(admin_client[0], folder_path=f"{denied_folders}/{sub}")
        assert {"acl": "b.txt", "posix": "c.txt"}[sub] in result, result

    async def test_the_readable_parent_is_searched(
        self,
        nas_client: Any,
        denied_folders: str,
    ) -> None:
        """The folder holding the denied ones is readable: it's searched, not refused."""
        from mcp_synology.modules.filestation.search import search_files

        result = await search_files(nas_client[0], folder_path=denied_folders, pattern="a.txt")
        assert "a.txt" in result, result


class TestVdsmSearchCantOpenItsFolder:
    """#892: DSM can start a search and answer its `list` with 600 after about 5 s, its answer
    when the search can't open the folder. seska gave it for readable folders under load,
    which vdsm doesn't reproduce; a folder missing when the search starts gets DSM's same
    answer. So the folder is moved away first and the check before the search is told it's
    there: DSM's real 600 then reaches the second look. Back by then, one new search runs and
    finds the files; still gone, it's `not_found`. Run as the non-admin test user."""

    @staticmethod
    def _arrange(
        client: Any, monkeypatch: pytest.MonkeyPatch, run: Any, *, restore: bool
    ) -> list[str]:
        """Report the first check as a folder, record the Search methods and errors, and with
        ``restore`` move the folder back after the first 600 (``run`` takes a direction)."""
        import asyncio

        import mcp_synology.modules.filestation.search as search
        from mcp_synology.core.errors import SynologyError
        from mcp_synology.modules.filestation.helpers import FolderKind, folder_kind

        seen: list[str] = []

        async def first_says_folder(client_: Any, path: str) -> Any:
            seen.append("check")
            if seen.count("check") == 1:
                return FolderKind("folder")
            return await folder_kind(client_, path)

        monkeypatch.setattr(search, "folder_kind", first_says_folder)
        original = client.request

        async def request(api: str, method: str, *args: Any, **kwargs: Any) -> Any:
            if api == "SYNO.FileStation.Search":
                seen.append(method)
            try:
                return await original(api, method, *args, **kwargs)
            except SynologyError as e:
                if api == "SYNO.FileStation.Search":
                    seen.append(f"{method}-error:{e.code}")
                    if restore and e.code == 600 and seen.count("restored") == 0:
                        await asyncio.to_thread(run, "back")
                        seen.append("restored")
                raise

        monkeypatch.setattr(client, "request", request)
        return seen

    @pytest.fixture
    def mover(
        self, vdsm_container: VirtualDsmContainer, dsm_version: str, dated_folder: str
    ) -> Iterator[Any]:
        password = str(load_golden_meta(dsm_version).get("admin_password", ""))
        here, away = f"/volume1{dated_folder}", f"/volume1{dated_folder}-away"

        def run(direction: str) -> None:
            src, dst = (here, away) if direction == "away" else (away, here)
            rc, out = _ssh(vdsm_container, password, f"mv {src} {dst}", 30)
            assert rc == 0, out

        run("away")
        yield run
        _ssh(vdsm_container, password, f"rm -rf {away}", 60)

    async def test_back_by_the_second_look_gets_a_new_search(
        self, nas_client: Any, dated_folder: str, mover: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from mcp_synology.modules.filestation.search import search_files

        client = nas_client[0]
        seen = self._arrange(client, monkeypatch, mover, restore=True)
        result = await search_files(client, folder_path=dated_folder, pattern="*.txt")
        assert _names(result) == ["f0.txt", "f1.txt", "f2.txt", "f3.txt", "f4.txt", "g.txt"]
        assert seen.count("start") == 2, seen
        assert seen.count("check") == 2, seen
        assert "list-error:600" in seen or "start-error:600" in seen, seen
        # Each task DSM started is stopped and cleaned.
        assert (
            seen.count("stop")
            == seen.count("clean")
            == seen.count("start") - seen.count("start-error:600")
        ), seen

    async def test_still_gone_is_not_found(
        self, nas_client: Any, dated_folder: str, mover: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import json

        from mcp.server.mcpserver.exceptions import ToolError

        from mcp_synology.modules.filestation.search import search_files

        client = nas_client[0]
        seen = self._arrange(client, monkeypatch, mover, restore=False)
        with pytest.raises(ToolError) as exc:
            await search_files(client, folder_path=dated_folder, pattern="*.txt")
        error = json.loads(str(exc.value))["error"]
        assert (error["code"], error["retryable"]) == ("not_found", False), error
        assert seen.count("start") == 1, seen
        assert seen.count("check") == 2, seen
        assert "list-error:600" in seen or "start-error:600" in seen, seen


async def _real_bin_search(
    owner: Any, searcher: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bin_root: str
) -> None:
    """``owner`` (the test user) deletes a folder holding a file from ``/home`` into its
    real bin (the user home service's: the bake's shares have none); ``searcher`` sees that
    bin at ``bin_root``. search_files refuses the bin and a folder in it before any request;
    with the refusal off, DSM's search finds nothing at the bin's top though the file is
    there (what the refusal is for); the refusal's advice finds it."""
    from mcp.server.mcpserver.exceptions import ToolError

    import mcp_synology.modules.filestation.search as search
    from mcp_synology.modules.filestation.listing import list_files, list_recycle_bin
    from mcp_synology.modules.filestation.operations.create import create_folder
    from mcp_synology.modules.filestation.operations.delete import delete_files
    from mcp_synology.modules.filestation.transfer import upload_file

    top = f"t892-{os.urandom(4).hex()}"
    local = tmp_path / "found892.txt"
    local.write_text("deleted into the bin")
    try:
        await create_folder(owner, paths=[f"/home/{top}/sub"])
        await upload_file(
            owner,
            local_path=str(local),
            dest_folder=f"/home/{top}/sub",
            allowed_roots=[tmp_path],
        )
        out = await delete_files(owner, paths=[f"/home/{top}"], recycle_bin_status={})
        assert "recycle bin" in out.lower(), out

        for folder in (bin_root, f"{bin_root}/{top}"):
            with pytest.raises(ToolError) as exc:
                await search.search_files(searcher, folder_path=folder, pattern="found892")
            error = json.loads(str(exc.value))["error"]
            assert (error["code"], error["retryable"]) == ("not_supported", False), error

        with monkeypatch.context() as m:
            m.setattr(search, "_refuse_a_bin", lambda *_: None)
            raw = await search.search_files(searcher, folder_path=bin_root, pattern="found892")
        assert "0 results found" in raw, raw

        if owner is searcher:
            found = await list_recycle_bin(searcher, share="home", pattern="found892")
            assert f"{top}/sub/found892.txt" in found, found
        else:
            found = await list_files(searcher, path=f"{bin_root}/{top}/sub")
            assert "found892.txt" in found, found
    finally:
        for paths in ([f"/home/#recycle/{top}"], [f"/home/{top}"]):
            with contextlib.suppress(ToolError):
                await delete_files(owner, paths=paths, recycle_bin_status={})


async def test_a_real_recycle_bin_is_refused(
    nas_client: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#892 pre-QA r4: the test user's own bin, /home/#recycle (vdsm DSM 7.1-7.4.1: DSM's
    search of it answers 0 results; a real NAS's DSM 7.1.1 answers 600)."""
    client = nas_client[0]
    await _real_bin_search(client, client, tmp_path, monkeypatch, "/home/#recycle")


async def test_a_real_recycle_bin_is_refused_admin(
    nas_client: Any,
    admin_client: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    dsm_version: str,
) -> None:
    """The same bin as admin sees it, /homes/<user>/#recycle, which admin browses with
    list_files."""
    user = str(load_golden_meta(dsm_version).get("test_user", "mcptest"))
    await _real_bin_search(
        nas_client[0], admin_client[0], tmp_path, monkeypatch, f"/homes/{user}/#recycle"
    )
