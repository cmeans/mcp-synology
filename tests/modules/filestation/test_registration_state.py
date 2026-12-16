"""What File Station's tools share, and how its settings reach them (#910, Phase 2).

Each test builds the real server, calls tools through an MCP client, and watches the HTTP
requests and the replies. Nothing here names where a tool's function lives or how the state is
held, so these tests stay as they are when registration is redesigned: one that fails then means
the behavior changed. (They do name `search`, `metadata` and `polling`, to give them a simulated
clock.)
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import httpx
import pytest
import respx
from mcp.client import Client

from mcp_synology.modules.filestation import MODULE_INFO, metadata, search
from mcp_synology.modules.filestation.tasks import polling
from mcp_synology.server import create_server
from tests.conftest import make_api_cache, make_test_config
from tests.modules.filestation.fake_dsm import RUNNING, Call, FakeDsm, PathScript
from tests.virtual_clock import VirtualClock

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

LIST = "SYNO.FileStation.List"


class Nas(FakeDsm):
    """The scripted DSM with a login, shared folders, recycle bins, searches and transfers."""

    def __init__(self, scripts: dict[str, PathScript] | None = None) -> None:
        super().__init__(scripts)
        self.shares = ["s"]
        self.bins = {"s"}
        self.logins = 0
        self.expired = False
        self.now: Callable[[], float] = lambda: 0.0
        self.times: list[tuple[str, str, float]] = []
        self.timeouts: dict[str, Any] = {}

    def _answer(self, request: httpx.Request) -> httpx.Response:
        params = dict(request.url.params)
        multipart = "multipart" in request.headers.get("content-type", "")
        if multipart:
            params.update(api="SYNO.FileStation.Upload", method="upload")
        elif request.content:
            params.update(dict(httpx.QueryParams(request.content.decode())))
        api, method = params.get("api", ""), params.get("method", "")
        self.times.append((api, method, self.now()))
        self.timeouts[method] = request.extensions["timeout"]
        if api == "SYNO.API.Info":
            return self._ok(
                {
                    name: {
                        "path": e.path,
                        "minVersion": e.min_version,
                        "maxVersion": e.max_version,
                    }
                    for name, e in make_api_cache().items()
                }
            )
        if api == "SYNO.API.Auth":
            self.logins += method == "login"
            return self._ok({"sid": f"sid{self.logins}"})
        if self.expired:
            self.expired = False
            return self._err(119)
        if multipart:
            return self._ok({})
        if api == LIST and method == "list_share":
            shares = [{"name": s, "path": f"/{s}", "isdir": True} for s in self.shares]
            answer = self._ok({"shares": shares, "total": len(shares), "offset": 0})
        elif api == LIST and method == "list":
            answer = self._folder(params["folder_path"])
        elif api in ("SYNO.FileStation.Search", "SYNO.FileStation.DirSize"):
            answer = self._endless(method)
        elif api == "SYNO.FileStation.Download":
            return httpx.Response(200, content=b"data")
        else:
            return super()._answer(request)
        self.calls.append(Call(api, method, params))
        return answer

    def _folder(self, path: str) -> httpx.Response:
        parts = path.strip("/").split("/")
        if parts[-1] == "#recycle" and parts[0] not in self.bins:
            return self._err(408)
        names = ["#recycle", "sub"] if len(parts) == 1 else ["sub"]
        files = [{"name": n, "path": f"{path}/{n}", "isdir": True} for n in names]
        return self._ok({"files": files, "total": len(files), "offset": 0})

    def _endless(self, method: str) -> httpx.Response:
        """A search or a folder-size task that never finishes."""
        if method == "start":
            return self._ok({"taskid": "T1"})
        if method in ("list", "status"):
            return self._ok({"finished": False, "files": [], "total": 0, "offset": 0})
        return self._ok({})

    def share_lists(self) -> int:
        return sum(c.method == "list_share" for c in self.calls)

    def bin_probes(self, share: str = "s") -> int:
        """How often the share's recycle bin was probed (a listing of at most one entry)."""
        return sum(
            c.method == "list"
            and c.params.get("folder_path") == f"/{share}/#recycle"
            and c.params.get("limit") == "1"
            for c in self.calls
        )

    def at(self, api: str, method: str) -> list[float]:
        return [t for a, m, t in self.times if (a, m) == (f"SYNO.FileStation.{api}", method)]


@pytest.fixture
def nas(monkeypatch: pytest.MonkeyPatch) -> Iterator[Nas]:
    monkeypatch.setenv("SYNOLOGY_USERNAME", "admin")
    monkeypatch.setenv("SYNOLOGY_PASSWORD", "pw")
    with respx.mock(assert_all_called=False) as router:
        dsm = Nas()
        dsm.mount(router)
        yield dsm


def connect(**settings: Any) -> Client:
    top = {k: settings.pop(k) for k in ("alias", "allowed_local_paths") if k in settings}
    fs = {"enabled": True, "permission": "write", "settings": settings}
    return Client(
        create_server(make_test_config(modules={"filestation": fs}, check_for_updates=False, **top))
    )


async def call(client: Client, tool: str, **args: Any) -> str:
    result = await client.call_tool(tool, args)
    return " ".join(getattr(c, "text", "") for c in result.content)


# One call of each tool that takes a path, as far as the NAS goes: whether it then succeeds
# doesn't matter here, only that its path was checked and DSM was asked for more.
PATH_CALLS: dict[str, dict[str, Any]] = {
    "list_files": {"path": "/s/a"},
    "list_recycle_bin": {"share": "s"},
    "get_file_info": {"paths": ["/s/a"]},
    "create_folder": {"paths": ["/s/new"]},
    "rename": {"path": "/s/a", "new_name": "b"},
    "copy_files": {"paths": ["/s/a"], "dest_folder": "/s/d"},
    "move_files": {"paths": ["/s/a"], "dest_folder": "/s/d"},
    "delete_files": {"paths": ["/s/a"]},
    "restore_from_recycle_bin": {"share": "s", "paths": ["a"]},
    "restore_from_recycle_bin to a folder": {"share": "s", "paths": ["a"], "dest_folder": "/s/d"},
    "search_files": {"folder_path": "/s/a", "pattern": "x"},
    "get_dir_size": {"path": "/s/a"},
    "download_file": {"path": "/s/a"},
    "upload_file": {"dest_folder": "/s/d"},
}
NO_PATH = {"list_shares", "file_task"}


def path_call(name: str, folder: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """The arguments of one of ``PATH_CALLS``, with waits on simulated time."""
    clock = VirtualClock(monkeypatch)
    clock.patch_module(search)
    clock.patch_module(metadata)
    args = dict(PATH_CALLS[name])
    if name == "download_file":
        args["dest_folder"] = str(folder)
    if name == "upload_file":
        (folder / "up.txt").write_text("x")
        args["local_path"] = str(folder / "up.txt")
    return args


def test_every_path_tool_has_a_call() -> None:
    assert {c.split()[0] for c in PATH_CALLS} | NO_PATH == {t.name for t in MODULE_INFO.tools}


class TestSharedFolderNames:
    """The names of the NAS's shared folders are read once for all tools."""

    @pytest.mark.parametrize("name", PATH_CALLS)
    async def test_every_tool_uses_the_names_already_read(
        self, nas: Nas, name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        args = path_call(name, tmp_path, monkeypatch)
        async with connect(allowed_local_paths=[str(tmp_path)]) as client:
            await call(client, "get_file_info", paths=["/s/first"])
            assert nas.share_lists() == 1
            before = len(nas.times)
            await call(client, name.split()[0], **args)
        assert len(nas.times) > before, "the call sent nothing: its arguments were refused"
        assert nas.share_lists() == 1

    @pytest.mark.parametrize("name", PATH_CALLS)
    async def test_every_tool_fills_them_for_the_next(
        self, nas: Nas, name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        args = path_call(name, tmp_path, monkeypatch)
        async with connect(allowed_local_paths=[str(tmp_path)]) as client:
            await call(client, name.split()[0], **args)
            await call(client, "get_file_info", paths=["/s/next"])
        assert nas.share_lists() == 1

    @pytest.mark.parametrize("name", PATH_CALLS)
    async def test_every_tool_reads_them_again_after_a_re_login(
        self, nas: Nas, name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        args = path_call(name, tmp_path, monkeypatch)
        async with connect(allowed_local_paths=[str(tmp_path)]) as client:
            await call(client, name.split()[0], **args)
            nas.expired = True
            await call(client, "list_shares")  # meets the expired session, and reads no names
            assert nas.logins == 2
            before = nas.share_lists()
            await call(client, name.split()[0], **args)
            assert nas.share_lists() == before + 1


class TestRecycleBinStatus:
    """Whether a share's recycle bin is on is asked once for all tools."""

    async def test_list_shares_tells_list_recycle_bin_and_delete(self, nas: Nas) -> None:
        async with connect() as client:
            await call(client, "list_shares")
            assert nas.bin_probes() == 1
            await call(client, "list_recycle_bin", share="s")
            assert "recycle" in (await call(client, "delete_files", paths=["/s/a"])).lower()
            await call(client, "list_shares")
            assert nas.bin_probes() == 1

    @pytest.mark.parametrize(
        ("tool", "args"),
        [("list_recycle_bin", {"share": "s"}), ("delete_files", {"paths": ["/s/a"]})],
    )
    async def test_either_tells_list_shares(
        self, nas: Nas, tool: str, args: dict[str, Any]
    ) -> None:
        async with connect() as client:
            await call(client, tool, **args)
            assert nas.bin_probes() == 1
            await call(client, "list_shares")
            assert nas.bin_probes() == 1

    @pytest.mark.parametrize(
        ("tool", "args"),
        [
            ("list_shares", {}),
            ("list_recycle_bin", {"share": "s"}),
            ("delete_files", {"paths": ["/s/a"]}),
        ],
    )
    async def test_each_asks_again_after_a_re_login(
        self, nas: Nas, tool: str, args: dict[str, Any]
    ) -> None:
        async with connect() as client:
            await call(client, tool, **args)
            assert nas.bin_probes() == 1
            nas.expired = True
            await call(client, "get_file_info", paths=["/s/a"])
            assert nas.logins == 2
            nas.ran.clear()  # what a delete removed is there again
            await call(client, tool, **args)
            assert nas.bin_probes() == 2


class TestTwoServers:
    """Two servers in one process share nothing."""

    async def test_neither_cache_nor_settings_are_shared(self, nas: Nas) -> None:
        """Both servers exist before either is used, so state the last one replaced shows."""
        first, second = connect(file_type_indicator="text"), connect(file_type_indicator="emoji")
        async with first, second:
            await call(first, "list_recycle_bin", share="s")
            assert (nas.logins, nas.share_lists(), nas.bin_probes()) == (1, 1, 1)
            await call(second, "list_recycle_bin", share="s")
            assert (nas.logins, nas.share_lists(), nas.bin_probes()) == (2, 2, 2)
            assert "[DIR]" in await call(first, "list_files", path="/s")
            assert "[DIR]" not in await call(second, "list_files", path="/s")

    async def test_handed_off_tasks_are_not_shared(
        self, nas: Nas, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        VirtualClock(monkeypatch).patch_module(polling)
        nas.scripts["/s/a"] = PathScript(statuses=[RUNNING])
        async with connect(delete_timeout=10) as client, connect() as other:
            reply = await call(client, "delete_files", paths=["/s/a"])
            assert "delete:FileStation_Delete_1" in reply
            # The task's status doesn't say what it deletes: only the server that started it knows.
            handle = "delete:FileStation_Delete_1"
            assert "/s/a" in await call(client, "file_task", handle=handle)
            assert "/s/a" not in await call(other, "file_task", handle=handle)


class TestSettings:
    @pytest.mark.parametrize(
        ("tool", "args"),
        [
            ("list_files", {"path": "/s"}),
            ("list_recycle_bin", {"share": "s"}),
            ("list_recycle_bin", {"share": "s", "pattern": "sub"}),
            ("search_files", {"folder_path": "/s", "pattern": "sub"}),
        ],
        ids=["files", "bin", "bin search", "search"],
    )
    async def test_file_type_indicator(self, nas: Nas, tool: str, args: dict[str, Any]) -> None:
        found = {"name": "sub", "path": "/s/sub", "isdir": True}
        done = nas._ok({"finished": True, "files": [found], "total": 1, "offset": 0})
        endless = nas._endless
        nas._endless = lambda method: done if method == "list" else endless(method)  # type: ignore[method-assign]
        replies = {}
        for style in ("emoji", "text"):
            async with connect(file_type_indicator=style) as client:
                replies[style] = await call(client, tool, **args)
        assert "\U0001f4c1" in replies["emoji"] and "[DIR]" not in replies["emoji"]
        assert "[DIR]" in replies["text"] and "\U0001f4c1" not in replies["text"]

    @pytest.mark.parametrize(("hide", "shown"), [(True, False), (False, True)])
    async def test_hide_recycle_in_listings(self, nas: Nas, hide: bool, shown: bool) -> None:
        async with connect(hide_recycle_in_listings=hide) as client:
            assert ("#recycle/" in await call(client, "list_files", path="/s")) is shown

    async def test_the_connections_name_heads_the_share_list(self, nas: Nas) -> None:
        async with connect(alias="attic") as client:
            assert "Shared Folders on attic" in await call(client, "list_shares")

    @pytest.mark.parametrize(
        ("settings", "seconds"),
        [
            ({}, (120, 120)),
            ({"async_timeout": 40}, (40, 40)),
            ({"async_timeout": 40, "search_timeout": 20, "dir_size_timeout": 30}, (20, 30)),
        ],
        ids=["default", "async_timeout", "its own"],
    )
    @pytest.mark.parametrize(
        ("tool", "args", "api"),
        [
            ("search_files", {"folder_path": "/s/a", "pattern": "x"}, "Search"),
            ("get_dir_size", {"path": "/s/a"}, "DirSize"),
        ],
        ids=["search", "dir_size"],
    )
    async def test_how_long_a_search_or_a_folder_size_waits(
        self,
        nas: Nas,
        monkeypatch: pytest.MonkeyPatch,
        tool: str,
        args: dict[str, Any],
        api: str,
        settings: dict[str, Any],
        seconds: tuple[int, int],
    ) -> None:
        """``seconds`` are the search's and the folder size's."""
        clock = VirtualClock(monkeypatch)
        clock.patch_module(search)
        clock.patch_module(metadata)
        nas.now = clock.now
        async with connect(**settings) as client:
            assert "timed out" in await call(client, tool, **args)
        waited = nas.at(api, "stop")[0] - nas.at(api, "start")[0]
        assert waited == pytest.approx(seconds[api == "DirSize"], abs=2)

    @pytest.mark.parametrize("interval", [0.5, 5.0])
    async def test_search_poll_interval(
        self, nas: Nas, monkeypatch: pytest.MonkeyPatch, interval: float
    ) -> None:
        clock = VirtualClock(monkeypatch)
        clock.patch_module(search)
        nas.now = clock.now
        async with connect(search_poll_interval=interval, search_timeout=60) as client:
            await call(client, "search_files", folder_path="/s/a", pattern="x")
        reads = nas.at("Search", "list")
        assert reads[2] - reads[1] == pytest.approx(interval)

    @pytest.mark.parametrize(
        ("settings", "upload", "download"),
        [({}, 300, 300), ({"upload_timeout": 41, "download_timeout": 42}, 41, 42)],
        ids=["default", "set"],
    )
    async def test_transfer_timeouts(
        self, nas: Nas, tmp_path: Path, settings: dict[str, Any], upload: int, download: int
    ) -> None:
        (tmp_path / "up.txt").write_text("x")
        async with connect(allowed_local_paths=[str(tmp_path)], **settings) as client:
            await call(
                client, "upload_file", local_path=str(tmp_path / "up.txt"), dest_folder="/s/d"
            )
            await call(client, "download_file", path="/s/a", dest_folder=str(tmp_path))
        assert nas.timeouts["upload"]["read"] == upload
        assert nas.timeouts["download"]["read"] == download

    async def test_a_tilde_in_default_download_dir_is_the_home_folder(
        self, nas: Nas, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.setenv("USERPROFILE", str(tmp_path))
        (tmp_path / "saved").mkdir()
        nas.scripts["/s/a"] = PathScript()  # a file
        async with connect(default_download_dir="~/saved") as client:
            reply = await call(client, "download_file", path="/s/a")
        assert (tmp_path / "saved" / "a").read_bytes() == b"data", reply

    async def test_default_upload_dir(self, nas: Nas, tmp_path: Path) -> None:
        (tmp_path / "up.txt").write_text("x")
        paths = [str(tmp_path)]
        async with connect(allowed_local_paths=paths, default_upload_dir="/s/inbox") as client:
            reply = await call(client, "upload_file", local_path=str(tmp_path / "up.txt"))
        assert "/s/inbox" in reply
        assert "upload" in nas.timeouts

    async def test_a_given_folder_beats_the_default(self, nas: Nas, tmp_path: Path) -> None:
        for name in ("default", "given"):
            (tmp_path / name).mkdir()
        (tmp_path / "up.txt").write_text("x")
        nas.scripts["/s/a"] = PathScript()  # a file
        async with connect(
            allowed_local_paths=[str(tmp_path)],
            default_upload_dir="/s/default",
            default_download_dir=str(tmp_path / "default"),
        ) as client:
            up = str(tmp_path / "up.txt")
            reply = await call(client, "upload_file", local_path=up, dest_folder="/s/given")
            assert "/s/given" in reply and "/s/default" not in reply
            given = str(tmp_path / "given")
            await call(client, "download_file", path="/s/a", dest_folder=given)
        assert (tmp_path / "given" / "a").exists()
        assert not (tmp_path / "default" / "a").exists()

    @pytest.mark.parametrize("where", ["module", "shared", "both"])
    async def test_allowed_local_paths(self, nas: Nas, tmp_path: Path, where: str) -> None:
        """Both lists of allowed folders reach both transfers, and nothing else is allowed."""
        inside, outside, other = tmp_path / "in", tmp_path / "out", tmp_path / "other"
        for folder in (inside, outside, other):
            folder.mkdir()
            (folder / "up.txt").write_text("x")
        nas.scripts["/s/a"] = PathScript()  # a file
        own = {"allowed_local_paths": [str(inside)]} if where != "shared" else {}
        shared_folder = inside if where == "shared" else other
        shared = {"allowed_local_paths": [str(shared_folder)]} if where != "module" else {}
        config = make_test_config(
            modules={
                "filestation": {
                    "enabled": True,
                    "permission": "write",
                    "settings": own,
                }
            },
            check_for_updates=False,
            **shared,
        )
        async with Client(create_server(config)) as client:
            for folder, sent in ((outside, False), (inside, True), (other, where == "both")):
                nas.timeouts.clear()
                up = str(folder / "up.txt")
                await call(client, "upload_file", local_path=up, dest_folder="/s/d")
                await call(client, "download_file", path="/s/a", dest_folder=str(folder))
                assert ("upload" in nas.timeouts, "download" in nas.timeouts) == (sent, sent)
                assert (folder / "a").exists() is sent


HANDED_OFF: dict[str, tuple[dict[str, Any], str, str]] = {
    "delete_files": ({"paths": ["/s/a"]}, "delete_timeout", "/s/a"),
    "copy_files": ({"paths": ["/s/a"], "dest_folder": "/s/d"}, "copy_move_timeout", "/s/a"),
    "move_files": ({"paths": ["/s/a"], "dest_folder": "/s/d"}, "copy_move_timeout", "/s/a"),
    "restore_from_recycle_bin": (
        {"share": "s", "paths": ["a"], "dest_folder": "/s/d"},
        "copy_move_timeout",
        "/s/#recycle/a",
    ),
}


@pytest.mark.parametrize("tool", HANDED_OFF)
class TestHandOff:
    """The four operations that leave a long task running on the NAS."""

    @pytest.mark.parametrize(
        ("setting", "seconds"), [(None, 30), (50, 50), (3600, 600)], ids=["default", "set", "cap"]
    )
    async def test_how_long_each_waits(
        self,
        nas: Nas,
        monkeypatch: pytest.MonkeyPatch,
        tool: str,
        setting: int | None,
        seconds: int,
    ) -> None:
        args, name, source = HANDED_OFF[tool]
        clock = VirtualClock(monkeypatch)
        clock.patch_module(polling)
        nas.scripts[source] = PathScript(statuses=[RUNNING])
        # async_timeout isn't theirs: it changes nothing.
        settings = {"async_timeout": 99} if setting is None else {name: setting}
        async with connect(**settings) as client:
            start = clock.now()
            assert "Handle: `" in await call(client, tool, **args)
            assert clock.now() - start == pytest.approx(seconds, abs=2)

    async def test_file_task_knows_each_ones_task(
        self, nas: Nas, monkeypatch: pytest.MonkeyPatch, tool: str
    ) -> None:
        args, _, source = HANDED_OFF[tool]
        VirtualClock(monkeypatch).patch_module(polling)
        nas.scripts[source] = PathScript(statuses=[RUNNING])
        async with connect() as client:
            reply = await call(client, tool, **args)
            handle = reply.split("Handle: `")[1].split("`")[0]
            # DSM's status doesn't name the item: only the shared record does.
            assert source in await call(client, "file_task", handle=handle)

    async def test_file_task_knows_it_after_a_re_login(
        self, nas: Nas, monkeypatch: pytest.MonkeyPatch, tool: str
    ) -> None:
        """A re-login clears the caches, never the tasks handed off before it."""
        args, _, source = HANDED_OFF[tool]
        VirtualClock(monkeypatch).patch_module(polling)
        nas.scripts[source] = PathScript(statuses=[RUNNING])
        async with connect() as client:
            reply = await call(client, tool, **args)
            handle = reply.split("Handle: `")[1].split("`")[0]
            nas.expired = True
            await call(client, "list_shares")
            assert nas.logins == 2
            assert source in await call(client, "file_task", handle=handle)


@pytest.mark.parametrize("name", [*PATH_CALLS, "list_shares"])
async def test_any_tool_can_be_the_first_to_report_a_running_task(
    nas: Nas, name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A task still running from before this server started is looked for at the first call,
    whichever tool that is, and its note goes on that one reply."""
    args = path_call(name, tmp_path, monkeypatch) if name in PATH_CALLS else {}
    running = {"api": "SYNO.FileStation.Delete", **RUNNING}
    nas.scripts["/s/earlier"] = PathScript(running=running)
    nas.scripts["/s/a"] = PathScript()  # a file
    if name == "search_files":
        args["folder_path"] = "/s/folder"
    if name == "create_folder":
        args["paths"] = ["/s/folder/new"]
    if name == "get_dir_size":  # a timeout is an error, and an error carries no note
        started = nas._ok({"taskid": "T1", "finished": True, "total_size": 1})
        nas._endless = lambda _method: started  # type: ignore[method-assign]
    async with connect(allowed_local_paths=[str(tmp_path)]) as client:
        assert "Running_0" in await call(client, name.split()[0], **args)
        assert "Running_0" not in await call(client, "get_file_info", paths=["/s/a"])


@pytest.mark.parametrize(
    ("handle", "note"),
    [(None, False), ("delete:Running_0", False), ("delete:Other", True)],
    ids=["its list", "that task", "another task"],
)
async def test_file_task_first_reports_a_running_task_once(
    nas: Nas, handle: str | None, note: bool
) -> None:
    """file_task's reply about that task, or its list, isn't followed by a note about the same
    task, then or later. What the task deletes comes from the record the search left."""
    running = {"api": "SYNO.FileStation.Delete", **RUNNING}
    nas.scripts["/s/earlier"] = PathScript(running=running, statuses=[RUNNING])
    nas._tasks["Running_0"] = "/s/earlier"
    async with connect() as client:
        reply = await call(client, "file_task", **({"handle": handle} if handle else {}))
        assert "/s/earlier" in reply
        assert ("Note: " in reply) is note, reply
        assert "/s/earlier" not in await call(client, "get_file_info", paths=["/s/a"])
