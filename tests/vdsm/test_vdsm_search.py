"""search_files against virtual-dsm: date-filter bounds and a search with no filters (#306).

Run with: uv run pytest -m vdsm -v tests/vdsm/test_vdsm_search.py
"""

from __future__ import annotations

import os
import shlex
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import pytest

from tests.vdsm.conftest import _ssh
from tests.vdsm.golden_image import load_golden_meta

if TYPE_CHECKING:
    from collections.abc import Iterator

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


async def test_a_recycle_bin_is_searched(
    nas_client: Any, vdsm_container: VirtualDsmContainer, dsm_version: str
) -> None:
    """vdsm DSM 7.1-7.4.1 search a bin and a folder in one, for the test user and admin alike
    (pre-QA r3 on #892's probe); seska's DSM 7.1.1 answers 600 every time, which search_files
    reports as not supported (unit tests). Run as the non-admin test user."""
    from mcp_synology.modules.filestation.search import search_files

    password = str(load_golden_meta(dsm_version).get("admin_password", ""))
    name = f"mcp892-{os.urandom(3).hex()}"
    bin_dir = f"/volume1/writable/#recycle/{name}"
    cmd = f"mkdir -p {bin_dir} && printf x > {bin_dir}/a.txt && chmod -R a+rwx {bin_dir}"
    try:
        rc, out = _ssh(vdsm_container, password, f"sh -c {shlex.quote(cmd)}", 60)
        assert rc == 0, out
        whole = await search_files(nas_client[0], folder_path="/writable/#recycle", pattern="a.txt")
        assert "a.txt" in whole and name in whole, whole
        inside = await search_files(
            nas_client[0], folder_path=f"/writable/#recycle/{name}", pattern="a.txt"
        )
        assert "a.txt" in inside, inside
    finally:
        _ssh(vdsm_container, password, f"rm -rf {shlex.quote(bin_dir)}", 60)
