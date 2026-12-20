"""Tests for modules/filestation/search.py — search_files."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import httpx
import pytest
import respx
from mcp.server.mcpserver.exceptions import ToolError

from mcp_synology.core.nas_paths import BIN_IS
from mcp_synology.modules.filestation.search import search_files
from tests.conftest import BASE_URL

if TYPE_CHECKING:
    from mcp_synology.core.client import DsmClient


class TestSearchFiles:
    @respx.mock
    async def test_search_success(self, mock_client: DsmClient) -> None:
        call_count = 0

        def side_effect(request: httpx.Request) -> httpx.Response:
            nonlocal call_count
            call_count += 1
            params = dict(request.url.params)
            if params.get("method") == "start":
                return httpx.Response(200, json={"success": True, "data": {"taskid": "search-1"}})
            if params.get("method") == "list":
                return httpx.Response(
                    200,
                    json={
                        "success": True,
                        "data": {
                            "files": [
                                {
                                    "name": "Severance.S02E10.mkv",
                                    "path": "/video/Downloads/Severance.S02E10.mkv",
                                    "isdir": False,
                                    "additional": {
                                        "size": 1932735283,
                                        "time": {"mtime": 1710000000},
                                    },
                                },
                            ],
                            "finished": True,
                            "total": 1,
                        },
                    },
                )
            # stop/clean
            return httpx.Response(200, json={"success": True, "data": {}})

        respx.get(f"{BASE_URL}/webapi/entry.cgi").mock(side_effect=side_effect)

        result = await search_files(mock_client, folder_path="/video", pattern="*Severance*")
        assert "Severance.S02E10.mkv" in result
        assert "1 results found" in result

    @respx.mock
    async def test_footer_counts_have_thousands_separators(self, mock_client: DsmClient) -> None:
        """Every count in the footer is formatted alike (#390)."""

        def side_effect(request: httpx.Request) -> httpx.Response:
            params = dict(request.url.params)
            if params.get("method") == "start":
                return httpx.Response(200, json={"success": True, "data": {"taskid": "s-1"}})
            if params.get("method") == "list":
                files = [
                    {
                        "name": f"f{i}.txt",
                        "path": f"/video/f{i}.txt",
                        "isdir": False,
                        "additional": {"size": 1, "time": {"mtime": 1710000000}},
                    }
                    for i in range(1200)
                ]
                data = {"files": files, "finished": True, "total": 1500}
                return httpx.Response(200, json={"success": True, "data": data})
            return httpx.Response(200, json={"success": True, "data": {}})

        respx.get(f"{BASE_URL}/webapi/entry.cgi").mock(side_effect=side_effect)
        result = await search_files(mock_client, folder_path="/video", pattern="f", limit=1200)
        assert "1,200 results found (showing 1,200 of 1,500 — increase limit" in result

    @respx.mock
    async def test_search_with_exclude_pattern(self, mock_client: DsmClient) -> None:
        call_count = 0

        def side_effect(request: httpx.Request) -> httpx.Response:
            nonlocal call_count
            call_count += 1
            params = dict(request.url.params)
            if params.get("method") == "start":
                return httpx.Response(200, json={"success": True, "data": {"taskid": "search-2"}})
            if params.get("method") == "list":
                return httpx.Response(
                    200,
                    json={
                        "success": True,
                        "data": {
                            "files": [
                                {
                                    "name": "Severance.S02E10.mkv",
                                    "path": "/video/Severance.S02E10.mkv",
                                    "isdir": False,
                                    "additional": {"size": 1932735283, "time": {"mtime": 0}},
                                },
                                {
                                    "name": "Severance.S02E10.torrent",
                                    "path": "/video/Severance.S02E10.torrent",
                                    "isdir": False,
                                    "additional": {"size": 1024, "time": {"mtime": 0}},
                                },
                            ],
                            "finished": True,
                            "total": 2,
                        },
                    },
                )
            return httpx.Response(200, json={"success": True, "data": {}})

        respx.get(f"{BASE_URL}/webapi/entry.cgi").mock(side_effect=side_effect)

        result = await search_files(
            mock_client,
            folder_path="/video",
            pattern="*Severance*",
            exclude_pattern="*.torrent",
        )
        assert "Severance.S02E10.mkv" in result
        assert "torrent" not in result.split("results")[0]  # not in the data rows
        assert "1 excluded by filter" in result

    @respx.mock
    async def test_search_zero_results(self, mock_client: DsmClient) -> None:
        call_count = 0

        def side_effect(request: httpx.Request) -> httpx.Response:
            nonlocal call_count
            call_count += 1
            params = dict(request.url.params)
            if params.get("method") == "start":
                return httpx.Response(200, json={"success": True, "data": {"taskid": "search-3"}})
            if params.get("method") == "list":
                return httpx.Response(
                    200,
                    json={
                        "success": True,
                        "data": {"files": [], "finished": True, "total": 0},
                    },
                )
            return httpx.Response(200, json={"success": True, "data": {}})

        respx.get(f"{BASE_URL}/webapi/entry.cgi").mock(side_effect=side_effect)

        result = await search_files(mock_client, folder_path="/video", pattern="nonexistent")
        assert "0 results" in result

    @respx.mock
    async def test_search_error(self, mock_client: DsmClient) -> None:
        respx.get(f"{BASE_URL}/webapi/entry.cgi").respond(
            json={"success": False, "error": {"code": 408}}
        )
        with pytest.raises(ToolError) as exc_info:
            await search_files(mock_client, folder_path="/nonexistent")
        body = json.loads(str(exc_info.value))
        assert body["status"] == "error"
        assert body["error"]["code"] == "not_found"

    @respx.mock
    async def test_search_poll_error_mid_operation(self, mock_client: DsmClient) -> None:
        """DSM fails on the status/list call after search task was started.

        Exercises the ``poll_error = e`` branch and the subsequent
        ``synology_error_response("Search files", poll_error)`` after
        the try/finally cleanup runs. Prior to this test, those lines
        were uncovered in the patch.
        """

        def side_effect(request: httpx.Request) -> httpx.Response:
            params = dict(request.url.params)
            method = params.get("method", "")
            if method == "start":
                return httpx.Response(200, json={"success": True, "data": {"taskid": "search-err"}})
            if method == "list":
                # First list call fails — DSM busy
                return httpx.Response(200, json={"success": False, "error": {"code": 402}})
            # stop/clean
            return httpx.Response(200, json={"success": True, "data": {}})

        respx.get(f"{BASE_URL}/webapi/entry.cgi").mock(side_effect=side_effect)

        with pytest.raises(ToolError) as exc_info:
            await search_files(mock_client, folder_path="/video", pattern="test")
        body = json.loads(str(exc_info.value))
        assert body["status"] == "error"
        # Code 402 "System too busy" is not specifically typed → filestation_error
        assert body["error"]["code"] == "filestation_error"

    @respx.mock
    async def test_search_with_size_filter(self, mock_client: DsmClient) -> None:
        call_count = 0

        def side_effect(request: httpx.Request) -> httpx.Response:
            nonlocal call_count
            call_count += 1
            params = dict(request.url.params)
            if params.get("method") == "start":
                # Verify size params were passed
                assert "size_from" in params
                return httpx.Response(200, json={"success": True, "data": {"taskid": "search-4"}})
            if params.get("method") == "list":
                return httpx.Response(
                    200,
                    json={
                        "success": True,
                        "data": {"files": [], "finished": True, "total": 0},
                    },
                )
            return httpx.Response(200, json={"success": True, "data": {}})

        respx.get(f"{BASE_URL}/webapi/entry.cgi").mock(side_effect=side_effect)

        await search_files(mock_client, folder_path="/video", size_from="500MB")

    @respx.mock
    async def test_search_with_mtime_filter(self, mock_client: DsmClient) -> None:
        captured: dict[str, str] = {}

        def side_effect(request: httpx.Request) -> httpx.Response:
            params = dict(request.url.params)
            if params.get("method") == "start":
                # Capture so the assertions can verify epoch conversion.
                captured.update(params)
                return httpx.Response(200, json={"success": True, "data": {"taskid": "search-5"}})
            if params.get("method") == "list":
                return httpx.Response(
                    200,
                    json={
                        "success": True,
                        "data": {"files": [], "finished": True, "total": 0},
                    },
                )
            return httpx.Response(200, json={"success": True, "data": {}})

        respx.get(f"{BASE_URL}/webapi/entry.cgi").mock(side_effect=side_effect)

        # Calendar date for mtime_from, full ISO 8601 with offset for mtime_to.
        await search_files(
            mock_client,
            folder_path="/video",
            mtime_from="2026-04-01",
            mtime_to="2026-04-01T12:00:00+00:00",
        )

        # Both lands as Unix-epoch-seconds strings in DSM start params.
        assert captured.get("mtime_from") == "1775001600"  # 2026-04-01 00:00 UTC
        assert captured.get("mtime_to") == "1775044800"  # 2026-04-01 12:00 UTC

    @staticmethod
    def _capture_start(captured: dict[str, str]) -> None:
        def side_effect(request: httpx.Request) -> httpx.Response:
            params = dict(request.url.params)
            if params.get("method") == "start":
                captured.update(params)
                return httpx.Response(200, json={"success": True, "data": {"taskid": "search-6"}})
            if params.get("method") == "list":
                return httpx.Response(
                    200, json={"success": True, "data": {"files": [], "finished": True, "total": 0}}
                )
            return httpx.Response(200, json={"success": True, "data": {}})

        respx.get(f"{BASE_URL}/webapi/entry.cgi").mock(side_effect=side_effect)

    @respx.mock
    @pytest.mark.parametrize(
        ("param", "advice"),
        [("mtime_from", "its start as a date-time"), ("mtime_to", "a date-time: before that day")],
    )
    async def test_a_date_with_a_zone_gets_advice_for_its_bound(
        self, mock_client: DsmClient, param: str, advice: str
    ) -> None:
        """mtime_to is exclusive: the day's start would leave the day out (QA round 1, #999)."""
        self._capture_start({})
        with pytest.raises(ValueError, match=f"give {advice}"):
            await search_files(mock_client, folder_path="/video", **{param: "2026-04-01-05:00"})  # type: ignore[arg-type]

    @respx.mock
    @pytest.mark.parametrize(
        ("kwargs", "pattern"),
        [
            # #306: with filetype=all and nothing to match on, DSM answers "Search folder
            # access denied" (DSM 7.2.2 and 7.3.2), so "*" is sent.
            ({}, json.dumps("*")),
            # filetype=file or dir alone works on DSM, so nothing is added.
            ({"filetype": "file"}, None),
            ({"filetype": "dir"}, None),
            # Any filter is enough for DSM.
            ({"mtime_from": "2026-04-01"}, None),
            ({"mtime_to": "2026-04-01"}, None),
            ({"size_from": "0"}, None),
            ({"size_to": "1GiB"}, None),
            # An empty pattern is no filter: DSM refuses pattern="" too.
            ({"pattern": ""}, json.dumps("*")),
            ({"extension": "mkv"}, None),
            ({"pattern": "*.mkv"}, None),  # becomes the extension filter
            ({"pattern": "Bambu"}, json.dumps("*Bambu*")),
            # exclude_pattern is applied here, not by DSM, so it doesn't count.
            ({"exclude_pattern": "*.torrent"}, json.dumps("*")),
        ],
    )
    async def test_pattern_star_only_when_nothing_narrows_an_all_search(
        self, mock_client: DsmClient, kwargs: dict[str, str], pattern: str | None
    ) -> None:
        captured: dict[str, str] = {}
        self._capture_start(captured)
        await search_files(mock_client, folder_path="/video", **kwargs)  # type: ignore[arg-type]
        assert captured.get("pattern") == pattern

    @respx.mock
    async def test_heading_names_only_the_callers_filters(self, mock_client: DsmClient) -> None:
        # exclude_pattern alone used to be refused by DSM (600); with "*" sent it works, and
        # the heading shows what the caller asked for, not the "*".
        def side_effect(request: httpx.Request) -> httpx.Response:
            params = dict(request.url.params)
            if params.get("method") == "start":
                return httpx.Response(200, json={"success": True, "data": {"taskid": "s-7"}})
            if params.get("method") == "list":
                files = [
                    {"name": "a.mkv", "path": "/video/a.mkv", "isdir": False},
                    {"name": "a.torrent", "path": "/video/a.torrent", "isdir": False},
                ]
                return httpx.Response(
                    200,
                    json={"success": True, "data": {"files": files, "finished": True, "total": 2}},
                )
            return httpx.Response(200, json={"success": True, "data": {}})

        respx.get(f"{BASE_URL}/webapi/entry.cgi").mock(side_effect=side_effect)
        result = await search_files(mock_client, folder_path="/video", exclude_pattern="*.torrent")
        assert result.splitlines()[0] == "Search results in /video (excluding: *.torrent)"
        assert "a.mkv" in result and "a.torrent" not in result

    @respx.mock
    async def test_heading_quotes_a_padded_folder(self, mock_client: DsmClient) -> None:
        """#690 (pre-QA r3): the heading names the folder the caller asked about, quoted when
        padded (`shown`)."""

        def side_effect(request: httpx.Request) -> httpx.Response:
            method = dict(request.url.params).get("method")
            if method == "start":
                return httpx.Response(200, json={"success": True, "data": {"taskid": "s-8"}})
            if method == "list":
                done = {"files": [], "finished": True, "total": 0}
                return httpx.Response(200, json={"success": True, "data": done})
            return httpx.Response(200, json={"success": True, "data": {}})

        respx.get(f"{BASE_URL}/webapi/entry.cgi").mock(side_effect=side_effect)
        result = await search_files(mock_client, folder_path="/video ", pattern="x")  # type: ignore[arg-type]
        assert result.splitlines()[0].startswith(f"Search results in {'/video '!r}"), result

    @respx.mock
    async def test_search_size_dash_when_not_requested(self, mock_client: DsmClient) -> None:
        """QA on #146: a file DSM sends without "size" must not show as "0 B"."""

        def side_effect(request: httpx.Request) -> httpx.Response:
            method = dict(request.url.params).get("method")
            if method == "start":
                return httpx.Response(200, json={"success": True, "data": {"taskid": "s-sz"}})
            if method == "list":
                found = {"name": "a.iso", "path": "/video/a.iso", "isdir": False}
                found["additional"] = {"owner": {"user": "admin"}}
                data = {"files": [found], "finished": True, "total": 1}
                return httpx.Response(200, json={"success": True, "data": data})
            return httpx.Response(200, json={"success": True, "data": {}})

        respx.get(f"{BASE_URL}/webapi/entry.cgi").mock(side_effect=side_effect)
        result = await search_files(mock_client, folder_path="/video", pattern="a")
        assert "a.iso" in result
        assert "0 B" not in result

    @respx.mock
    async def test_search_requests_what_the_table_shows(self, mock_client: DsmClient) -> None:
        """#149: only Size and Modified are shown, so only size and time are fetched.

        For Search, `additional` is sent on the `list` (poll) request, not on
        `start` — DSM returns the full file metadata at poll time.
        """
        captured_list: dict[str, str] = {}

        def side_effect(request: httpx.Request) -> httpx.Response:
            params = dict(request.url.params)
            if params.get("method") == "start":
                return httpx.Response(200, json={"success": True, "data": {"taskid": "s-add"}})
            if params.get("method") == "list":
                captured_list.update(params)
                return httpx.Response(
                    200,
                    json={"success": True, "data": {"files": [], "finished": True, "total": 0}},
                )
            return httpx.Response(200, json={"success": True, "data": {}})

        respx.get(f"{BASE_URL}/webapi/entry.cgi").mock(side_effect=side_effect)

        await search_files(mock_client, folder_path="/video")
        assert captured_list.get("additional") == '["size","time"]'


class TestSearchCancellation:
    @respx.mock
    async def test_canceled_search_still_stops_and_cleans(
        self, mock_client: DsmClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The MCP SDK cancels a call through a level-triggered anyio scope: without the
        shield, stop/clean are canceled at their first await and the task is orphaned."""
        import asyncio

        import anyio

        import mcp_synology.modules.filestation.search as search

        calls: list[str] = []
        blocked = asyncio.Event()

        async def side_effect(request: httpx.Request) -> httpx.Response:
            method = dict(request.url.params).get("method", "")
            calls.append(method)
            if method in ("stop", "clean"):
                await anyio.sleep(0)  # a checkpoint: re-canceled here unless shielded
                calls.append(f"{method}-done")
            data: dict[str, object] = {"taskid": "s-1"} if method == "start" else {}
            if method == "list":
                data = {"finished": False, "total": 0, "files": []}
            return httpx.Response(200, json={"success": True, "data": data})

        respx.get(f"{BASE_URL}/webapi/entry.cgi").mock(side_effect=side_effect)

        async def blocked_sleep(seconds: float) -> None:
            blocked.set()
            await anyio.sleep_forever()

        monkeypatch.setattr(search.asyncio, "sleep", blocked_sleep)
        async with anyio.create_task_group() as tg:

            async def run() -> None:
                await search_files(mock_client, folder_path="/video", pattern="x")

            tg.start_soon(run)
            await blocked.wait()
            tg.cancel_scope.cancel()
        assert "stop-done" in calls
        assert "clean-done" in calls

    @respx.mock
    async def test_a_call_canceled_during_the_start_stops_the_task(
        self, mock_client: DsmClient
    ) -> None:
        """#394 C3: DSM had started the task, but its ID hadn't arrived, so nothing stopped it."""
        import asyncio

        import anyio

        sent, release = asyncio.Event(), asyncio.Event()
        stopped: list[tuple[str, str]] = []

        async def side_effect(request: httpx.Request) -> httpx.Response:
            params = dict(request.url.params)
            if params.get("method") == "start":
                sent.set()
                await release.wait()
                return httpx.Response(200, json={"success": True, "data": {"taskid": "t-1"}})
            if "taskid" in params:
                stopped.append((params["method"], params["taskid"]))
            return httpx.Response(200, json={"success": True, "data": {}})

        respx.get(f"{BASE_URL}/webapi/entry.cgi").mock(side_effect=side_effect)

        async def run() -> None:
            await search_files(mock_client, folder_path="/video", pattern="x")

        async def answer() -> None:
            await asyncio.sleep(0.01)
            release.set()

        async with asyncio.timeout(5), anyio.create_task_group() as tg:
            tg.start_soon(run)
            await sent.wait()
            answering = asyncio.ensure_future(answer())
            tg.cancel_scope.cancel()
        await answering
        assert stopped == [("stop", '"t-1"'), ("clean", '"t-1"')]

    @respx.mock
    async def test_a_cleanup_dsm_never_answers_is_cut_off(
        self,
        mock_client: DsmClient,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """It's shielded, so it would hold a canceled call open for the client's timeout."""
        import asyncio

        import anyio

        import mcp_synology.modules.filestation.search as module

        monkeypatch.setattr(module, "REQUEST_WAIT", 0.01)
        asked: list[str] = []

        async def side_effect(request: httpx.Request) -> httpx.Response:
            method = dict(request.url.params).get("method", "")
            if method in ("stop", "clean"):
                asked.append(method)
                await anyio.sleep_forever()
            data = (
                {"taskid": "t-1"}
                if method == "start"
                else {"finished": True, "total": 0, "files": []}
            )
            return httpx.Response(200, json={"success": True, "data": data})

        respx.get(f"{BASE_URL}/webapi/entry.cgi").mock(side_effect=side_effect)
        async with asyncio.timeout(5):
            await search_files(mock_client, folder_path="/video", pattern="x")
        assert asked == ["stop", "clean"]
        assert "cleanup" in caplog.text


class TestFolderCheckStalls:
    """#517 (pre-QA r5): the search's own folder check, on a NAS or proxy that doesn't
    answer: a proxy's 502 or a page that isn't DSM's ends the call, as a transport error
    does, and no search starts. A malformed reply reads as "can't tell"."""

    @pytest.mark.parametrize("answer", ["502", "html"])
    @respx.mock
    async def test_a_proxy_stall_ends_the_call(self, mock_client: DsmClient, answer: str) -> None:
        """Named for search_files, not the server's fallback label (QA r1 on #718)."""
        methods: list[str] = []

        def side_effect(request: httpx.Request) -> httpx.Response:
            methods.append(request.url.params["method"])
            if answer == "502":
                return httpx.Response(502)
            return httpx.Response(200, text="<html>login</html>")

        respx.get(f"{BASE_URL}/webapi/entry.cgi").mock(side_effect=side_effect)
        with pytest.raises(ToolError) as exc_info:
            await search_files(mock_client, folder_path="/video", pattern="x")
        error = json.loads(str(exc_info.value))["error"]
        assert error["code"] == "unavailable", error
        assert error["message"].startswith("Search files failed"), error
        assert "start" not in methods, methods

    @pytest.mark.parametrize("data", [None, [], {"files": None}, {"files": [None]}])
    @respx.mock
    async def test_a_malformed_check_reply_lets_the_search_run(
        self, mock_client: DsmClient, data: object
    ) -> None:
        methods: list[str] = []

        def side_effect(request: httpx.Request) -> httpx.Response:
            method = request.url.params["method"]
            methods.append(method)
            if method == "getinfo":
                return httpx.Response(200, json={"success": True, "data": data})
            if method == "start":
                return httpx.Response(200, json={"success": True, "data": {"taskid": "T1"}})
            reply = {"finished": True, "total": 0, "files": []}
            return httpx.Response(200, json={"success": True, "data": reply})

        respx.get(f"{BASE_URL}/webapi/entry.cgi").mock(side_effect=side_effect)
        await search_files(mock_client, folder_path="/video", pattern="x")
        assert "start" in methods, methods


_FOLDER = {"path": "/video/a", "isdir": True, "additional": {"perm": {"acl": {"read": True}}}}
_DENIED = {"path": "/video/a", "isdir": True, "additional": {"perm": {"acl": {"read": False}}}}
_MISSING = {"path": "/video/a", "code": 408}
_RESULT = {
    "finished": True,
    "total": 1,
    "files": [{"name": "b.txt", "path": "/video/a/b.txt", "isdir": False, "additional": {}}],
}


class TestFolderRefusedAfterStart:
    """#892: DSM starts a search and answers its first `list` with 600 when it can't open the
    folder (seen on a busy NAS, on folders the account reads; vdsm DSM 7.1 answers a later
    `list` of that task with 600 too). The folder is checked again: a folder the account reads
    gets one new search, and a second 600 is "DSM's search couldn't open it", retryable,
    never a permissions problem. Each task is stopped and cleaned."""

    @staticmethod
    def _nas(
        lists: list[dict[str, object] | int | str], infos: list[dict[str, object] | None]
    ) -> list[str]:
        """Route the calls: each search's `list` answers its entry in ``lists`` (a number is
        a DSM error; "start-600": the `start` itself answers 600); each `getinfo` the next of
        ``infos`` (None: a reply with no entry)."""
        calls: list[str] = []
        state = {"task": 0}

        def side_effect(request: httpx.Request) -> httpx.Response:
            params = request.url.params
            method = params["method"]
            if method == "getinfo":
                info = infos.pop(0)
                calls.append(f"getinfo:{'none' if info is None else info.get('code', 'ok')}")
                files = [] if info is None else [info]
                return httpx.Response(200, json={"success": True, "data": {"files": files}})
            if method == "start":
                state["task"] += 1
                calls.append(f"start:{state['task']}")
                if lists[state["task"] - 1] == "start-600":
                    error = {"success": False, "error": {"code": 600}}
                    return httpx.Response(200, json=error)
                taskid = f"T{state['task']}"
                return httpx.Response(200, json={"success": True, "data": {"taskid": taskid}})
            calls.append(f"{method}:{params['taskid'].strip(chr(34))}")
            if method == "list":
                answer = lists[state["task"] - 1]
                if isinstance(answer, int):
                    error = {"success": False, "error": {"code": answer}}
                    return httpx.Response(200, json=error)
                return httpx.Response(200, json={"success": True, "data": answer})
            return httpx.Response(200, json={"success": True, "data": {}})

        respx.get(f"{BASE_URL}/webapi/entry.cgi").mock(side_effect=side_effect)
        return calls

    @respx.mock
    async def test_a_readable_folder_gets_one_new_search(self, mock_client: DsmClient) -> None:
        calls = self._nas([600, _RESULT], [_FOLDER, _FOLDER])
        result = await search_files(mock_client, folder_path="/video/a", pattern="b")
        assert "b.txt" in result
        assert "1 results found" in result
        assert calls == [
            "getinfo:ok",
            "start:1",
            "list:T1",
            "stop:T1",
            "clean:T1",
            "getinfo:ok",
            "start:2",
            "list:T2",
            "stop:T2",
            "clean:T2",
        ]

    @respx.mock
    async def test_a_second_600_is_retryable_and_names_no_permission(
        self, mock_client: DsmClient
    ) -> None:
        calls = self._nas([600, 600], [_FOLDER, _FOLDER, _FOLDER])
        with pytest.raises(ToolError) as exc_info:
            await search_files(mock_client, folder_path="/video/a", pattern="b")
        error = json.loads(str(exc_info.value))["error"]
        assert error["code"] == "unavailable", error
        assert error["retryable"] is True
        assert error["message"] == (
            "Search files failed: DSM's search couldn't open /video/a twice, though the folder "
            "is there and this account can read it."
        )
        assert "permission" not in json.dumps(error).lower()
        assert calls.count("start:1") == calls.count("start:2") == 1
        assert "start:3" not in calls
        assert {"stop:T1", "clean:T1", "stop:T2", "clean:T2"} <= set(calls)

    @respx.mock
    @pytest.mark.parametrize(
        ("timeout", "twice"), [(10, False), (14, False), (14.5, False), (15.5, True), (16, True)]
    )
    async def test_no_new_search_without_time_for_one(
        self, mock_client: DsmClient, timeout: float, twice: bool
    ) -> None:
        """A new search needs 15 s of the call's wait left (the 600 here comes at once)."""
        calls = self._nas([600, 600], [_FOLDER, _FOLDER, _FOLDER])
        with pytest.raises(ToolError) as exc_info:
            await search_files(mock_client, folder_path="/video/a", pattern="b", timeout=timeout)
        error = json.loads(str(exc_info.value))["error"]
        assert error["code"] == "unavailable", error
        assert error["retryable"] is True
        assert error["message"] == (
            f"Search files failed: DSM's search couldn't open /video/a{' twice' if twice else ''}"
            ", though the folder is there and this account can read it."
        )
        assert ("start:2" in calls) is twice, calls

    @respx.mock
    async def test_the_new_search_waits_only_whats_left(
        self, mock_client: DsmClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The first 600 comes 30 s into a 60 s call; the new search polls only the 30 s left."""
        from types import SimpleNamespace

        import mcp_synology.modules.filestation.search as search

        clock = {"now": 1000.0}

        async def sleep(seconds: float) -> None:
            clock["now"] += seconds

        # The module's own names only: the real clock and sleep stay as they are elsewhere.
        monkeypatch.setattr(search, "time", SimpleNamespace(monotonic=lambda: clock["now"]))
        monkeypatch.setattr(search, "asyncio", SimpleNamespace(sleep=sleep))
        running = {"finished": False, "total": 0, "files": []}
        calls = self._nas([600, running], [_FOLDER, _FOLDER])
        original = mock_client.request

        async def request(api: str, method: str, *args: object, **kwargs: object) -> object:
            if method == "list" and calls.count("start:2") == 0:
                clock["now"] += 30  # the first list's 600 after 30 s
            return await original(api, method, *args, **kwargs)  # type: ignore[arg-type]

        monkeypatch.setattr(mock_client, "request", request)
        await search_files(mock_client, folder_path="/video/a", pattern="b", timeout=60)
        assert clock["now"] - 1000.0 <= 61, clock
        assert calls.count("list:T2") == 30, calls.count("list:T2")

    @pytest.mark.parametrize(
        ("info", "code"), [(_MISSING, "not_found"), (_DENIED, "permission_denied")]
    )
    @respx.mock
    async def test_a_folder_gone_or_unreadable_since_is_said(
        self, mock_client: DsmClient, info: dict[str, object], code: str
    ) -> None:
        calls = self._nas([600], [_FOLDER, info])
        with pytest.raises(ToolError) as exc_info:
            await search_files(mock_client, folder_path="/video/a", pattern="b")
        error = json.loads(str(exc_info.value))["error"]
        assert error["code"] == code, error
        assert error["retryable"] is False
        assert "start:2" not in calls

    @pytest.mark.parametrize("first", [600, "start-600"])
    @respx.mock
    async def test_checks_that_cant_tell_name_no_permission(
        self, mock_client: DsmClient, first: int | str
    ) -> None:
        """Neither check can tell (a busy NAS answering `getinfo` with a DSM error, or `/`
        called directly, #821, which the tool refuses before this function): the reply names
        DSM's 600 and no cause (pre-QA r2: it gave #892's permissions text)."""
        calls = self._nas([first], [None, None])
        with pytest.raises(ToolError) as exc_info:
            await search_files(mock_client, folder_path="/video/a", pattern="b")
        error = json.loads(str(exc_info.value))["error"]
        assert error["code"] == "unavailable", error
        assert error["retryable"] is True
        assert error["message"] == (
            "Search files failed: DSM's search couldn't open /video/a (DSM error 600), and "
            "checking the folder got no clear answer, so why isn't known."
        )
        assert "permission" not in json.dumps(error).lower()
        assert calls.count("getinfo:none") == 2, calls
        assert "start:2" not in calls

    @respx.mock
    async def test_a_folder_found_only_by_the_second_check_gets_a_new_search(
        self, mock_client: DsmClient
    ) -> None:
        calls = self._nas([600, _RESULT], [None, _FOLDER])
        result = await search_files(mock_client, folder_path="/video/a", pattern="b")
        assert "b.txt" in result
        assert calls.count("start:2") == 1, calls

    @pytest.mark.parametrize(
        ("folder", "advice"),
        [
            ("/video/#recycle", "Use list_recycle_bin with share='video' and a pattern"),
            ("/video/#recycle/sub", "Use list_recycle_bin with share='video' and a pattern"),
            ("/home/#recycle", "Use list_recycle_bin with share='home' and a pattern"),
            ("/homes/#recycle", "Use list_recycle_bin with share='homes' and a pattern"),
            (
                "/homes/u/#recycle",
                "Browse it with list_files, one folder at a time; u can search their own bin "
                "with list_recycle_bin, share='home' and a pattern.",
            ),
            (
                "/homes/u/#recycle/sub",
                "Browse it with list_files, one folder at a time; u can search their own bin "
                "with list_recycle_bin, share='home' and a pattern.",
            ),
        ],
    )
    @respx.mock
    async def test_a_recycle_bin_is_refused_before_searching(
        self, mock_client: DsmClient, folder: str, advice: str
    ) -> None:
        """DSM's search doesn't search a bin: a real NAS answers 600, vdsm 0 results (pre-QA
        r4). Refused before any request, pointing to what lists that bin."""
        calls = self._nas([600], [_FOLDER])
        with pytest.raises(ToolError) as exc_info:
            await search_files(mock_client, folder_path=folder, pattern="b")
        error = json.loads(str(exc_info.value))["error"]
        assert error["code"] == "not_supported", error
        assert error["retryable"] is False
        assert error["param"] == "folder_path"
        assert error["message"] == (
            f"Search files refused: {folder} is in a recycle bin, and search_files doesn't "
            "search bins: DSM's search finds nothing at a bin's top, or fails. Nothing was "
            "searched."
        )
        assert error["suggestion"].startswith(advice), error
        assert error["suggestion"].endswith(BIN_IS), error
        assert calls == [], calls

    @pytest.mark.parametrize("folder", ["/video/a/#recycle", "/video/#RECYCLE", "/homes/u/x"])
    @respx.mock
    async def test_a_folder_named_like_a_bin_is_searched(
        self, mock_client: DsmClient, folder: str
    ) -> None:
        """Only a real bin's place is refused (`bin_index`): DSM matches `#recycle` exactly,
        and only at a shared folder's or a home folder's top."""
        calls = self._nas([_RESULT], [_FOLDER])
        await search_files(mock_client, folder_path=folder, pattern="b")
        assert "start:1" in calls, calls

    @pytest.mark.parametrize("first", [None, _FOLDER])
    @respx.mock
    async def test_a_folder_found_once_is_remembered_after_a_second_600(
        self, mock_client: DsmClient, first: dict[str, object] | None
    ) -> None:
        """After a check that found the folder, a later check that can't tell still says it
        was there, and that DSM failed twice (pre-QA r3)."""
        calls = self._nas([600, 600], [first, _FOLDER, None])
        with pytest.raises(ToolError) as exc_info:
            await search_files(mock_client, folder_path="/video/a", pattern="b")
        error = json.loads(str(exc_info.value))["error"]
        assert error["code"] == "unavailable", error
        assert error["retryable"] is True
        assert error["message"] == (
            "Search files failed: DSM's search couldn't open /video/a twice, and checking the "
            "folder again got no clear answer (just before the search it was there, and this "
            "account could read it)."
        )
        assert calls.count("start:2") == 1, calls

    @respx.mock
    async def test_a_second_check_that_stalls_ends_the_call(self, mock_client: DsmClient) -> None:
        """A proxy's 502 on the second check: named for search_files, no new search."""
        calls: list[str] = []

        def side_effect(request: httpx.Request) -> httpx.Response:
            method = request.url.params["method"]
            calls.append(method)
            if method == "getinfo":
                if calls.count("getinfo") == 2:
                    return httpx.Response(502)
                return httpx.Response(200, json={"success": True, "data": {"files": [_FOLDER]}})
            if method == "start":
                return httpx.Response(200, json={"success": True, "data": {"taskid": "T1"}})
            if method == "list":
                return httpx.Response(200, json={"success": False, "error": {"code": 600}})
            return httpx.Response(200, json={"success": True, "data": {}})

        respx.get(f"{BASE_URL}/webapi/entry.cgi").mock(side_effect=side_effect)
        with pytest.raises(ToolError) as exc_info:
            await search_files(mock_client, folder_path="/video/a", pattern="b")
        error = json.loads(str(exc_info.value))["error"]
        assert error["code"] == "unavailable", error
        assert error["message"].startswith("Search files failed:"), error
        assert calls.count("start") == 1, calls

    @respx.mock
    async def test_a_second_check_that_cant_tell_is_retryable(self, mock_client: DsmClient) -> None:
        """A busy NAS could answer the second check with a DSM error (pre-QA r1; not
        captured), which `folder_kind` reads as "can't tell": no permission problem named."""
        calls = self._nas([600], [_FOLDER, None])
        with pytest.raises(ToolError) as exc_info:
            await search_files(mock_client, folder_path="/video/a", pattern="b")
        error = json.loads(str(exc_info.value))["error"]
        assert error["code"] == "unavailable", error
        assert error["retryable"] is True
        assert error["message"] == (
            "Search files failed: DSM's search couldn't open /video/a, and checking the folder "
            "again got no clear answer (just before the search it was there, and this account "
            "could read it)."
        )
        assert "start:2" not in calls

    @respx.mock
    async def test_a_600_on_start_gets_the_same_second_look(self, mock_client: DsmClient) -> None:
        """No task, so nothing to stop or clean; the second search runs as after a `list` 600."""
        calls = self._nas(["start-600", _RESULT], [_FOLDER, _FOLDER])
        result = await search_files(mock_client, folder_path="/video/a", pattern="b")
        assert "b.txt" in result
        assert calls == [
            "getinfo:ok",
            "start:1",
            "getinfo:ok",
            "start:2",
            "list:T2",
            "stop:T2",
            "clean:T2",
        ]

    @respx.mock
    async def test_another_list_error_gets_no_second_look(self, mock_client: DsmClient) -> None:
        calls = self._nas([402], [_FOLDER])
        with pytest.raises(ToolError):
            await search_files(mock_client, folder_path="/video/a", pattern="b")
        assert calls.count("getinfo:ok") == 1
        assert "start:2" not in calls
