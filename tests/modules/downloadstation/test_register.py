"""Tests for modules/downloadstation/__init__.py — module registration code paths.

Mirrors the structure of tests/modules/filestation/test_register.py. As Phase 1
adds each tool, this file gains a test asserting the tool is registered when
allowed and absent when filtered out.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest
from mcp.server.mcpserver import MCPServer

from mcp_synology.modules import RegisterContext
from mcp_synology.modules.downloadstation import MODULE_INFO, DownloadStationSettings, register


def _make_ctx(
    allowed: set[str] | None = None,
    settings: dict | None = None,
    shared_paths: list[str] | None = None,
    nas_host: str | None = None,
) -> tuple[MCPServer, MagicMock, RegisterContext]:
    server = MCPServer("test-ds")
    manager = MagicMock()
    fake_client = MagicMock()
    manager.get_client = AsyncMock(return_value=fake_client)

    if allowed is None:
        allowed = {t.name for t in MODULE_INFO.tools}

    ctx = RegisterContext(
        server=server,
        manager=manager,
        allowed_tools=allowed,
        settings=DownloadStationSettings(**settings) if settings else None,
        display_name="test-nas",
        allowed_local_paths=shared_paths,
        nas_host=nas_host,
    )
    return server, manager, ctx


async def served_text(name: str) -> str:
    """A tool's description plus its parameters' schema descriptions, as served (#247)."""
    server, _, ctx = _make_ctx()
    register(ctx)
    tool = next(t for t in await server.list_tools() if t.name == name)
    params = tool.input_schema.get("properties", {}).values()
    return " ".join([tool.description or "", *(p.get("description", "") for p in params)])


class TestDownloadstationModuleRegister:
    def test_module_info_declares_required_dsm_task_api(self) -> None:
        api_names = {req.api_name for req in MODULE_INFO.required_apis}
        assert "SYNO.DownloadStation.Task" in api_names
        required = [r for r in MODULE_INFO.required_apis if not r.optional]
        assert len(required) == 1
        assert required[0].api_name == "SYNO.DownloadStation.Task"

    def test_module_info_tools_present(self) -> None:
        tool_names = {t.name for t in MODULE_INFO.tools}
        # Phase 1 + Phase 2 — Phase 3 (BT search + RSS) lands separately.
        assert tool_names == {
            # Phase 1 READ
            "list_downloads",
            "get_download_info",
            "get_download_stats",
            "get_download_config",
            "get_schedule",
            # Phase 2 WRITE
            "create_download",
            "delete_download",
            "pause_download",
            "resume_download",
            "edit_download",
            "set_download_config",
            "set_schedule",
        }

    def test_module_info_phase1_tools_are_read_phase2_tools_are_write(self) -> None:
        from mcp_synology.modules import PermissionTier

        read_names = {
            "list_downloads",
            "get_download_info",
            "get_download_stats",
            "get_download_config",
            "get_schedule",
        }
        write_names = {
            "create_download",
            "delete_download",
            "pause_download",
            "resume_download",
            "edit_download",
            "set_download_config",
            "set_schedule",
        }
        for tool in MODULE_INFO.tools:
            if tool.name in read_names:
                assert tool.permission_tier == PermissionTier.READ, f"{tool.name} should be READ"
            elif tool.name in write_names:
                assert tool.permission_tier == PermissionTier.WRITE, f"{tool.name} should be WRITE"
            else:
                raise AssertionError(f"unexpected tool {tool.name}")

    def test_register_no_tools_when_none_allowed(self) -> None:
        server, _manager, ctx = _make_ctx(allowed=set())
        register(ctx)
        assert server._tool_manager._tools == {}

    def test_register_all_tools_when_all_allowed(self) -> None:
        server, _manager, ctx = _make_ctx()
        register(ctx)
        registered = set(server._tool_manager._tools.keys())
        expected = {t.name for t in MODULE_INFO.tools}
        assert registered == expected


class TestDownloadstationToolInvocation:
    """Invoke each registered tool to walk the closure body lines.

    Mirrors tests/modules/filestation/test_register.py::TestFilestationToolInvocation.
    Each tool is a closure in a register() of the module's tools/; without this
    coverage the closures sit there untested even after
    integration tests confirm registration succeeds.
    """

    @staticmethod
    def _capture_call(monkeypatch, target: str) -> AsyncMock:
        mock = AsyncMock(return_value=f"<<{target}-result>>")
        monkeypatch.setattr(target, mock)
        return mock

    async def test_list_downloads_invocation(self, monkeypatch) -> None:
        server, manager, ctx = _make_ctx()
        target = "mcp_synology.modules.downloadstation.tools.tasks.list_downloads"
        mock = self._capture_call(monkeypatch, target)
        register(ctx)
        result = await server._tool_manager._tools["list_downloads"].fn()
        assert result == f"<<{target}-result>>"
        manager.get_client.assert_awaited()
        mock.assert_awaited_once()

    async def test_list_downloads_passes_sort_by_and_defaults(self, monkeypatch) -> None:
        """#145: sort_by reaches the handler; the default page is 25."""
        import inspect

        server, _manager, ctx = _make_ctx()
        target = "mcp_synology.modules.downloadstation.tools.tasks.list_downloads"
        mock = self._capture_call(monkeypatch, target)
        register(ctx)
        fn = server._tool_manager._tools["list_downloads"].fn
        assert inspect.signature(fn).parameters["limit"].default == 25
        await fn(sort_by="completed")
        assert mock.await_args.kwargs["sort_by"] == "completed"

    async def test_get_download_info_invocation(self, monkeypatch) -> None:
        server, _manager, ctx = _make_ctx()
        target = "mcp_synology.modules.downloadstation.tools.tasks.get_download_info"
        mock = self._capture_call(monkeypatch, target)
        register(ctx)
        result = await server._tool_manager._tools["get_download_info"].fn(task_ids=["dbid_001"])
        assert result == f"<<{target}-result>>"
        mock.assert_awaited_once()

    async def test_get_download_stats_invocation(self, monkeypatch) -> None:
        server, _manager, ctx = _make_ctx()
        target = "mcp_synology.modules.downloadstation.tools.stats.get_download_stats"
        mock = self._capture_call(monkeypatch, target)
        register(ctx)
        result = await server._tool_manager._tools["get_download_stats"].fn()
        assert result == f"<<{target}-result>>"
        mock.assert_awaited_once()

    async def test_get_download_config_invocation(self, monkeypatch) -> None:
        server, _manager, ctx = _make_ctx()
        target = "mcp_synology.modules.downloadstation.tools.config.get_download_config"
        mock = self._capture_call(monkeypatch, target)
        register(ctx)
        result = await server._tool_manager._tools["get_download_config"].fn()
        assert result == f"<<{target}-result>>"
        mock.assert_awaited_once()

    async def test_get_schedule_invocation(self, monkeypatch) -> None:
        server, _manager, ctx = _make_ctx()
        target = "mcp_synology.modules.downloadstation.tools.config.get_schedule"
        mock = self._capture_call(monkeypatch, target)
        register(ctx)
        result = await server._tool_manager._tools["get_schedule"].fn()
        assert result == f"<<{target}-result>>"
        mock.assert_awaited_once()


class TestDownloadstationPhase2ToolInvocation:
    """Invoke each registered WRITE tool closure to walk the body lines.

    Mirrors TestDownloadstationToolInvocation for Phase 1. Without these the
    seven WRITE closures in tools/ sit untested at module-coverage time,
    even though their downstream handlers have direct tests.
    """

    @staticmethod
    def _capture_call(monkeypatch, target: str) -> AsyncMock:
        mock = AsyncMock(return_value=f"<<{target}-result>>")
        monkeypatch.setattr(target, mock)
        return mock

    async def test_create_download_invocation(self, monkeypatch) -> None:
        server, _manager, ctx = _make_ctx()
        target = "mcp_synology.modules.downloadstation.tools.tasks.create_download"
        mock = self._capture_call(monkeypatch, target)
        register(ctx)
        result = await server._tool_manager._tools["create_download"].fn(uri="magnet:?...")
        assert result == f"<<{target}-result>>"
        mock.assert_awaited_once()

    async def test_create_download_passes_the_allowed_folders(self, monkeypatch, tmp_path) -> None:
        """#257: the shared folders plus the module's own reach create_download."""
        server, _manager, ctx = _make_ctx(
            settings={"allowed_local_paths": [str(tmp_path / "own")]},
            shared_paths=[str(tmp_path / "shared")],
        )
        mock = self._capture_call(
            monkeypatch, "mcp_synology.modules.downloadstation.tools.tasks.create_download"
        )
        register(ctx)
        await server._tool_manager._tools["create_download"].fn(torrent_file_path="x.torrent")
        assert mock.await_args.kwargs["local_roots"] == [
            (tmp_path / "shared").resolve(),
            (tmp_path / "own").resolve(),
        ]

    @pytest.mark.parametrize(
        ("settings", "allowed"), [(None, False), ({"allow_local_addresses": True}, True)]
    )
    async def test_create_download_passes_the_nas_host_and_the_setting(
        self, monkeypatch, settings, allowed
    ) -> None:
        """#648: the NAS's host from the config and allow_local_addresses reach the check."""
        server, _manager, ctx = _make_ctx(settings=settings, nas_host="nas.example.org")
        mock = self._capture_call(
            monkeypatch, "mcp_synology.modules.downloadstation.tools.tasks.create_download"
        )
        register(ctx)
        await server._tool_manager._tools["create_download"].fn(uri="https://example.org/a")
        assert mock.await_args.kwargs["nas_host"] == "nas.example.org"
        assert mock.await_args.kwargs["allow_local_addresses"] is allowed

    async def test_create_download_is_open_world(self) -> None:
        """#648: the NAS fetches from outside this server, so clients are told."""
        server, _, ctx = _make_ctx()
        register(ctx)
        tool = next(t for t in await server.list_tools() if t.name == "create_download")
        assert tool.annotations is not None
        assert tool.annotations.open_world_hint is True
        assert tool.annotations.destructive_hint is False

    def test_allow_local_addresses_refuses_a_non_boolean(self) -> None:
        from pydantic import ValidationError

        with pytest.raises(ValidationError, match="allow_local_addresses"):
            DownloadStationSettings(allow_local_addresses=1)  # type: ignore[arg-type]

    def test_relative_allowed_local_paths_rejected(self) -> None:
        from pydantic import ValidationError

        from mcp_synology.modules.downloadstation import DownloadStationSettings

        with pytest.raises(ValidationError, match="allowed_local_paths"):
            DownloadStationSettings(allowed_local_paths=["relative"])

    async def test_delete_download_invocation(self, monkeypatch) -> None:
        server, _manager, ctx = _make_ctx()
        target = "mcp_synology.modules.downloadstation.tools.tasks.delete_download"
        mock = self._capture_call(monkeypatch, target)
        register(ctx)
        result = await server._tool_manager._tools["delete_download"].fn(
            task_ids=["dbid_001"], force_complete=True
        )
        assert result == f"<<{target}-result>>"
        assert mock.await_args.kwargs == {"task_ids": ["dbid_001"], "force_complete": True}

    def test_delete_download_has_no_delete_data_param(self) -> None:
        """#123 bug 7: DS never deletes completed files; delete_data was a false promise."""
        server, _manager, ctx = _make_ctx()
        register(ctx)
        params = server._tool_manager._tools["delete_download"].parameters["properties"]
        assert "delete_data" not in params
        assert params["force_complete"]["default"] is False

    async def test_pause_download_invocation(self, monkeypatch) -> None:
        server, _manager, ctx = _make_ctx()
        target = "mcp_synology.modules.downloadstation.tools.tasks.pause_download"
        mock = self._capture_call(monkeypatch, target)
        register(ctx)
        result = await server._tool_manager._tools["pause_download"].fn(task_ids=["dbid_001"])
        assert result == f"<<{target}-result>>"
        mock.assert_awaited_once()

    async def test_resume_download_invocation(self, monkeypatch) -> None:
        server, _manager, ctx = _make_ctx()
        target = "mcp_synology.modules.downloadstation.tools.tasks.resume_download"
        mock = self._capture_call(monkeypatch, target)
        register(ctx)
        result = await server._tool_manager._tools["resume_download"].fn(task_ids=["dbid_001"])
        assert result == f"<<{target}-result>>"
        mock.assert_awaited_once()

    async def test_edit_download_invocation(self, monkeypatch) -> None:
        server, _manager, ctx = _make_ctx()
        target = "mcp_synology.modules.downloadstation.tools.tasks.edit_download"
        mock = self._capture_call(monkeypatch, target)
        register(ctx)
        result = await server._tool_manager._tools["edit_download"].fn(
            task_ids=["dbid_001"], destination="downloads"
        )
        assert result == f"<<{target}-result>>"
        mock.assert_awaited_once()

    async def test_set_download_config_invocation(self, monkeypatch) -> None:
        server, _manager, ctx = _make_ctx()
        target = "mcp_synology.modules.downloadstation.tools.config.set_download_config"
        mock = self._capture_call(monkeypatch, target)
        register(ctx)
        result = await server._tool_manager._tools["set_download_config"].fn(bt_max_download=100)
        assert result == f"<<{target}-result>>"
        mock.assert_awaited_once()

    async def test_set_schedule_invocation(self, monkeypatch) -> None:
        server, _manager, ctx = _make_ctx()
        target = "mcp_synology.modules.downloadstation.tools.config.set_schedule"
        mock = self._capture_call(monkeypatch, target)
        register(ctx)
        result = await server._tool_manager._tools["set_schedule"].fn(
            enabled=True, download_rate=512, upload_rate=0
        )
        assert result == f"<<{target}-result>>"
        kwargs = mock.await_args.kwargs
        assert kwargs["download_rate"] == 512
        assert kwargs["upload_rate"] == 0


class TestModuleInfoDescriptions:
    """#123 item 12: every tool whose user-facing behavior changed says so."""

    @staticmethod
    def _desc(name: str) -> str:
        return next(t.description for t in MODULE_INFO.tools if t.name == name)

    def test_ds2_scheduler_is_an_optional_requirement(self) -> None:
        reqs = {r.api_name: r for r in MODULE_INFO.required_apis}
        assert reqs["SYNO.DownloadStation2.Settings.Scheduler"].optional

    def test_list_downloads_mentions_own_tasks_for_non_managers(self) -> None:
        assert "only their own tasks" in self._desc("list_downloads")

    def test_get_download_config_no_longer_claims_plan_summary(self) -> None:
        desc = self._desc("get_download_config")
        assert "plan summary" not in desc
        assert "per-user view" in desc

    def test_set_download_config_mentions_manager_requirement(self) -> None:
        assert "manager" in self._desc("set_download_config")

    def test_set_download_config_allows_per_user_destination(self) -> None:
        """#124: non-managers can set their own default destination."""
        desc = self._desc("set_download_config")
        assert "per user" in desc
        assert "won't start" in desc

    def test_create_download_explains_unset_default_destination(self) -> None:
        """#124: a non-manager with no default destination gets tasks DS never starts."""
        desc = self._desc("create_download")
        assert "your default destination" in desc
        assert "set_download_config" in desc

    async def test_schedule_tools_describe_verified_plan_format(self) -> None:
        # set_schedule's plan format lives in its schedule_plan parameter (#247).
        for name in ("get_schedule", "set_schedule"):
            text = await served_text(name)
            assert "full speed" in text and "limited" in text, name
        set_text = await served_text("set_schedule")
        assert "Sunday" in set_text and "download_rate" in set_text

    def test_create_download_mentions_returned_ids(self) -> None:
        assert "task IDs" in self._desc("create_download")

    def test_edit_download_mentions_version_requirement(self) -> None:
        assert "newer Download Station" in self._desc("edit_download")

    async def test_status_filter_names_every_state_in_its_groups(self) -> None:
        """#375: `downloading` left out finishing and waiting for a file host. Every
        state in STATUS_GROUPS is named, and a new state fails here until it is."""
        from mcp_synology.modules.downloadstation.helpers import STATUS_GROUPS

        named = {
            "waiting": "(also waiting, ",  # "waiting" alone also matches "waiting for a file host"
            "downloading": "`downloading`",
            "finishing": "finishing",
            "hash_checking": "hash checking",
            "filehosting_waiting": "waiting for a file host",
            "extracting": "extracting",
            "finished": "`finished`",
            "seeding": "seeding",
        }
        grouped = STATUS_GROUPS["downloading"] | STATUS_GROUPS["finished"]
        assert grouped == set(named), grouped ^ set(named)
        server, _, ctx = _make_ctx()
        register(ctx)
        tool = next(t for t in await server.list_tools() if t.name == "list_downloads")
        description = tool.input_schema["properties"]["status_filter"]["description"]
        for state, phrase in named.items():
            assert phrase in description, state

    def test_list_downloads_describes_paging_and_whole_queue_filter(self) -> None:
        """#140: the assistant must know the footer carries the true total."""
        desc = self._desc("list_downloads")
        assert "true total and the next offset" in desc
        assert "covers the whole queue" in desc
        assert "sort_by=completed" in desc

    def test_get_download_stats_claims_only_what_it_returns(self) -> None:
        """#137: it said "per-service (BT, HTTP/FTP, eMule) breakdowns"; only
        totals and eMule (when enabled) come back."""
        desc = self._desc("get_download_stats")
        assert "BT, HTTP/FTP" not in desc
        assert "eMule" in desc

    def test_delete_download_describes_real_file_semantics(self) -> None:
        desc = self._desc("delete_download")
        assert "finished tasks are always kept" in desc
        assert "force_complete" in desc
        assert "delete_data" not in desc

    def test_delete_download_asks_for_confirmation(self) -> None:
        # A blind chat run on vdsm (Sonnet, tools auto-approved) deleted two tasks
        # straight away when asked to; nothing in the description said to confirm.
        desc = self._desc("delete_download")
        assert "confirm" in desc
        assert "can't be restored" in desc

    def test_pause_download_describes_real_405_and_101_semantics(self) -> None:
        """QA on #153, probed on DSM 7.1 and 7.2.2: an already-paused or finished
        task is refused per task (405); only when nothing is pausable does the
        whole call fail (101 -> invalid_parameter). Neither is a no-op."""
        desc = self._desc("pause_download")
        assert "no-op" not in desc
        assert "already-paused" in desc and "finished" in desc
        assert "405" in desc
        assert "invalid_parameter" in desc

    def test_pause_download_keeps_per_task_refusals_to_mixed_calls(self) -> None:
        """#421 (0.10.0rc10 live test): a lone finished or already-paused task gets the
        whole-call 101, so the per-task replies are promised only when something else in
        the call can be paused, and the finished-task row is named."""
        desc = self._desc("pause_download")
        assert "When some of the tasks can be paused" in desc
        assert "not paused: already finished" in desc
        assert "one finished or already-paused task alone" in desc

    def test_resume_download_describes_real_405_semantics(self) -> None:
        """QA on #153: resuming an active or finished task is a per-task 405."""
        desc = self._desc("resume_download")
        assert "no-op" not in desc
        assert "active" in desc and "finished" in desc
        assert "405" in desc


class TestDownloadstationAnnotations:
    """Clients may auto-approve tools that don't claim destructiveHint, so tools that remove
    or overwrite state must say so."""

    def _annos(self) -> dict[str, object]:
        server, _manager, ctx = _make_ctx()
        register(ctx)
        return {name: tool.annotations for name, tool in server._tool_manager._tools.items()}

    def test_delete_download_is_destructive(self) -> None:
        anno = self._annos()["delete_download"]
        assert anno.read_only_hint is False
        assert anno.destructive_hint is True

    def test_setters_are_destructive_and_idempotent(self) -> None:
        # Each replaces a stored value (NAS-wide settings, or a task's destination for
        # edit_download), so the previous one is lost; repeating a call with the same
        # arguments changes nothing more. QA R1 (#182) on edit_download.
        annos = self._annos()
        for name in ("set_download_config", "set_schedule", "edit_download"):
            assert annos[name].read_only_hint is False, name
            assert annos[name].destructive_hint is True, name
            assert annos[name].idempotent_hint is True, name

    def test_additive_writes_stay_non_destructive(self) -> None:
        # create adds a task; pause/resume toggle a task's state without losing anything.
        annos = self._annos()
        for name in ("create_download", "pause_download", "resume_download"):
            assert annos[name].destructive_hint is False, name
