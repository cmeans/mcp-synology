"""The registered tools, called through MCP: each argument reaches its handler as given, and a
boolean is never a camera ID (pre-QA r1 on #238's module PR: the wrappers' mapping wasn't
exercised, and the SDK read `camera_id: true` as camera 1)."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import pytest
from mcp.client import Client

from mcp_synology.server import create_server
from tests.conftest import make_test_config

if TYPE_CHECKING:
    from pathlib import Path

PKG = "mcp_synology.modules.surveillance"
SENTINEL = object()


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, Any]:
    """Every handler replaced by a recorder; the server built after, so it registers them."""
    seen: dict[str, Any] = {}

    def recorder(name: str) -> Any:
        async def record(client: object, *args: Any, **kwargs: Any) -> str:
            assert client is SENTINEL
            seen[name] = (args, kwargs)
            return "ok"

        return record

    for module, name in [
        ("cameras", "get_camera"),
        ("cameras", "get_camera_image"),
        ("cameras", "list_cameras"),
        ("export", "download_recording"),
        ("info", "get_surveillance_info"),
        ("info", "get_home_mode"),
        ("logs", "list_surveillance_logs"),
        ("ptz", "move_camera"),
        ("recordings", "list_recordings"),
        ("recordings", "list_camera_snapshots"),
    ]:
        monkeypatch.setattr(f"{PKG}.tools.{module}.{name}", recorder(name))

    async def get_client(_: object) -> object:
        return SENTINEL

    monkeypatch.setattr("mcp_synology.server.manager.SharedClientManager.get_client", get_client)
    seen["_roots"] = tmp_path
    return seen


async def _call(
    calls: dict[str, Any], tool: str, args: dict[str, Any], permission: str = "write"
) -> Any:
    config = make_test_config(
        modules={"surveillance": {"enabled": True, "permission": permission}},
        allowed_local_paths=[str(calls["_roots"])],
    )
    async with Client(create_server(config)) as client:
        return await client.call_tool(tool, args)


def _error(result: Any) -> dict[str, Any]:
    text = " ".join(getattr(c, "text", "") for c in result.content)
    error: dict[str, Any] = json.loads(text[text.index("{") :])["error"]
    return error


class TestArgumentsReachTheHandler:
    async def test_list_recordings(self, calls: dict[str, Any]) -> None:
        args = {"camera_ids": [3, 4], "start": "S", "end": "E", "limit": 7, "offset": 9}
        await _call(calls, "list_recordings", args)
        assert calls["list_recordings"] == (([3, 4], "S", "E", 7, 9), {})

    async def test_list_camera_snapshots(self, calls: dict[str, Any]) -> None:
        args = {"camera_id": 4, "start": "S", "end": "E", "limit": 7, "offset": 9}
        await _call(calls, "list_camera_snapshots", args)
        assert calls["list_camera_snapshots"] == ((4, "S", "E", 7, 9), {})

    async def test_list_surveillance_logs(self, calls: dict[str, Any]) -> None:
        args = {
            "level": "L",
            "camera_ids": [4],
            "keyword": "K",
            "start": "S",
            "end": "E",
            "limit": 7,
            "offset": 9,
        }
        await _call(calls, "list_surveillance_logs", args)
        assert calls["list_surveillance_logs"] == (("L", [4], "K", "S", "E", 7, 9), {})

    async def test_get_camera(self, calls: dict[str, Any]) -> None:
        await _call(calls, "get_camera", {"camera_id": "4"})
        assert calls["get_camera"] == ((4,), {})

    async def test_get_camera_image(self, calls: dict[str, Any]) -> None:
        folder = str(calls["_roots"])
        args = {"camera_id": 4, "dest_folder": folder, "quality": "low", "overwrite": True}
        await _call(calls, "get_camera_image", args)
        _, kwargs = calls["get_camera_image"]
        assert calls["get_camera_image"][0] == (4,)
        assert (kwargs["dest_folder"], kwargs["quality"], kwargs["overwrite"]) == (
            folder,
            "low",
            True,
        )

    async def test_download_recording(self, calls: dict[str, Any]) -> None:
        folder = str(calls["_roots"])
        args = {
            "recording_id": "7",
            "start": "S",
            "end": "E",
            "dest_folder": folder,
            "overwrite": True,
        }
        await _call(calls, "download_recording", args)
        assert calls["download_recording"] == (
            (),
            {
                "recording_id": 7,
                "camera_id": None,
                "start": "S",
                "end": "E",
                "dest_folder": folder,
                "overwrite": True,
                "allowed_roots": [calls["_roots"]],
                "max_seconds": 300,  # the setting's default
            },
        )


class TestMoveCamera:
    async def test_arguments_reach_the_handler(self, calls: dict[str, Any]) -> None:
        args = {
            "camera_id": "3",
            "action": "step",
            "direction": "left",
            "steps": 2,
        }
        await _call(calls, "move_camera", args)
        assert calls["move_camera"] == ((3, "step", "left", 2, None), {})

    async def test_a_preset(self, calls: dict[str, Any]) -> None:
        await _call(calls, "move_camera", {"camera_id": 3, "action": "preset", "preset_id": "4"})
        assert calls["move_camera"] == ((3, "preset", None, None, 4), {})

    async def test_an_unknown_action_never_reaches_it(self, calls: dict[str, Any]) -> None:
        error = _error(await _call(calls, "move_camera", {"camera_id": 3, "action": "spin"}))
        assert error["code"] == "invalid_parameter"
        assert "move_camera" not in calls

    @pytest.mark.parametrize("steps", [True, False, 2.0, "2.5", -1.5])
    async def test_steps_must_be_a_whole_number(self, calls: dict[str, Any], steps: Any) -> None:
        """Pre-QA r1: pydantic read `steps: true` as 1, and the camera moved a step."""
        args = {"camera_id": 3, "action": "step", "direction": "left", "steps": steps}
        error = _error(await _call(calls, "move_camera", args))
        assert error["code"] == "invalid_parameter"
        assert "steps" in error["message"]
        assert "move_camera" not in calls

    async def test_steps_as_digits(self, calls: dict[str, Any]) -> None:
        args = {"camera_id": 3, "action": "step", "direction": "left", "steps": "3"}
        await _call(calls, "move_camera", args)
        assert calls["move_camera"] == ((3, "step", "left", 3, None), {})

    async def test_a_read_config_doesnt_get_it(self, calls: dict[str, Any]) -> None:
        config = make_test_config(
            modules={"surveillance": {"enabled": True}},
            allowed_local_paths=[str(calls["_roots"])],
        )
        async with Client(create_server(config)) as client:
            names = {t.name for t in (await client.list_tools()).tools}
        assert "move_camera" not in names
        assert "get_camera" in names


class TestToolsWithoutArguments:
    """Each is bound to its own handler (pre-QA r4: binding all three to one passed)."""

    @pytest.mark.parametrize("tool", ["get_surveillance_info", "list_cameras", "get_home_mode"])
    async def test_reaches_its_handler(self, calls: dict[str, Any], tool: str) -> None:
        await _call(calls, tool, {})
        assert calls[tool] == ((), {})
        assert set(calls) - {"_roots"} == {tool}


class TestBooleanIsNoCameraId:
    @pytest.mark.parametrize(
        ("tool", "args"),
        [
            ("get_camera", {"camera_id": True}),
            ("get_camera_image", {"camera_id": True}),
            ("download_recording", {"camera_id": True}),
            ("download_recording", {"recording_id": False}),
            ("move_camera", {"camera_id": True}),
            ("list_camera_snapshots", {"camera_id": False}),
            ("list_recordings", {"camera_ids": [True, 4]}),
            ("list_surveillance_logs", {"camera_ids": [True]}),
            ("get_camera", {"camera_id": 4.0}),
            ("get_camera", {"camera_id": "+4"}),
            ("get_camera", {"camera_id": "\uff14"}),  # a fullwidth 4
        ],
    )
    async def test_refused_before_the_handler(
        self, calls: dict[str, Any], tool: str, args: dict[str, Any]
    ) -> None:
        error = _error(await _call(calls, tool, args))
        assert error["code"] == "invalid_parameter"
        (param,) = args
        assert param in error["message"]
        assert "must be an ID, a whole number" in error["message"]
        assert tool not in calls
