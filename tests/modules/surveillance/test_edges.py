"""Edge cases pre-QA round 3 on the module PR found unpinned (#238): the NAS clock running
back, counts, empty replies, names Windows reserves, IPv6 addresses, and notes."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest

from mcp_synology.modules.surveillance.cameras import get_camera, get_camera_image, image_name
from mcp_synology.modules.surveillance.helpers import address, resolve_cameras, utc
from mcp_synology.modules.surveillance.info import get_home_mode, get_surveillance_info
from mcp_synology.modules.surveillance.logs import list_surveillance_logs
from mcp_synology.modules.surveillance.recordings import list_recordings
from tests.modules.surveillance.dsm import SS, Replay, captured, err, flat, ok, run, run_error
from tests.modules.surveillance.test_cameras import per_camera

if TYPE_CHECKING:
    from pathlib import Path

    from mcp_synology.core.client import DsmClient


def _log(times: list[str], **kw: Any) -> Any:
    entries = [
        {"id": i, "time": t, "type": kw.get("type", 1), "desc": f"entry {i}", "user_name": "u",
         "logGrp": 1, "item_id": 0}
        for i, t in enumerate(times)
    ]  # fmt: skip

    def setup(replay: Replay) -> None:
        replay.answer(
            {"api": f"{SS}.Log", "method": "List"},
            lambda q: ok({"log": entries[int(q["start"]) :], "total": len(entries)}),
        )

    return setup


class TestLogs:
    async def test_a_clock_that_ran_back_is_read_through(self) -> None:
        """A daylight-saving night: the clock goes back an hour, so an entry newer than one
        older than `start` can still be in the range (pre-QA r3)."""
        times = [
            "2026/11/01 01:20:00",
            "2026/11/01 01:10:00",  # older than start: skipped, not a stop
            "2026/11/01 01:50:00",  # written before the clock went back: in the range
            "2026/11/01 01:30:00",
            "2026/11/01 00:30:00",
            "2026/11/01 00:05:00",  # more than an hour before start: reading stops here
            "2026/11/01 01:40:00",
        ]
        text, _ = await run(list_surveillance_logs, start="2026/11/01 01:15:00", setup=_log(times))
        f = flat(text)
        for shown in ("entry 0", "entry 2", "entry 3"):
            assert shown in f
        for hidden in ("entry 1", "entry 4", "entry 5", "entry 6"):
            assert hidden not in f
        assert "Read 6 entries" in f
        assert "Next page" not in f

    async def test_one_entry_is_singular_in_the_title(self) -> None:
        text, _ = await run(list_surveillance_logs, setup=_log(["2026/11/01 01:20:00"]))
        assert "(1 entry, newest first" in text

    async def test_an_empty_log(self) -> None:
        text, _ = await run(list_surveillance_logs, setup=_log([]))
        assert text == "No log entries in the entries read."


class TestTimes:
    async def test_a_time_past_9999_is_refused(self) -> None:
        error, replay = await run_error(list_recordings, end="9999-12-31T23:59-01:00")
        assert error["code"] == "invalid_parameter"
        assert error["param"] == "end"
        assert replay.seen == []

    def test_utc_of_nothing(self) -> None:
        assert utc(0) == "—"
        assert utc(None) == "—"
        assert utc(True) == "—"


class TestNamesAndAddresses:
    @pytest.mark.parametrize("name", ["CONIN$", "conout$.x", "CONOUT$ .cam"])
    def test_console_device_names_fall_back(self, name: str) -> None:
        assert image_name(name, 4, "S") == "camera-4-S.jpg"

    @pytest.mark.parametrize(
        ("cam", "shown"),
        [
            ({"ip": "2001:db8::10", "port": 8080}, "[2001:db8::10]:8080"),
            ({"ip": "192.0.2.10", "port": 80}, "192.0.2.10:80"),
            ({"ip": "192.0.2.10", "port": 0}, "192.0.2.10"),
            ({"ip": "2001:db8::10", "port": 0}, "2001:db8::10"),
            ({"ip": ""}, "—"),
        ],
    )
    def test_address(self, cam: dict[str, Any], shown: str) -> None:
        assert address(cam) == shown

    async def test_a_folder_with_the_images_name(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            "mcp_synology.modules.surveillance.cameras.utc_stamp", lambda _: "STAMP"
        )
        (tmp_path / "Camera 2-STAMP.jpg").mkdir()
        error, replay = await run_error(
            get_camera_image, camera_id=4, overwrite=True, allowed_roots=[tmp_path]
        )
        assert error["code"] == "already_exists"
        assert "a folder has the image's name" in error["message"]
        assert replay.calls("Camera", "GetSnapshot") == []


class TestNotes:
    async def test_a_section_the_version_lacks(self) -> None:
        def old(replay: Replay) -> None:
            replay.answer({"api": f"{SS}.License", "method": "Load"}, err(103))

        text, _ = await run(get_surveillance_info, setup=old)
        assert "Licenses: not available in this Surveillance Station version" in text

    async def test_no_presets_reads_none(self) -> None:
        text, _ = await run(get_camera, camera_id=4, setup=per_camera(ptz=ok({"presets": []})))
        assert "PTZ presets: none" in flat(text)

    async def test_a_location_on_the_equator_is_shown(self) -> None:
        def equator(replay: Replay) -> None:
            home = captured("admin", f"{SS}.HomeMode.GetInfo.v1")
            home["data"].update(geo_lat=0, geo_lng=-87.6)
            replay.answer({"api": f"{SS}.HomeMode", "method": "GetInfo"}, home)

        text, _ = await run(get_home_mode, setup=equator)
        assert "Home location: 0, -87.6" in flat(text)

    async def test_a_stream_path_on_a_list_row_is_never_shown(self) -> None:
        def path(replay: Replay) -> None:
            per_camera(ptz=err(401))(replay)
            reply = captured("admin", f"{SS}.Camera.List.v9")
            for cam in reply["data"]["cameras"]:
                cam["camPath"] = "rtsp://u:p@192.0.2.9/stream"
            replay.answer({"api": f"{SS}.Camera", "method": "List"}, reply)

        text, _ = await run(get_camera, camera_id=4, setup=path)
        assert "rtsp://" not in text


class TestResolveCameras:
    """Defense behind the tools' own checks: called directly, as a future caller might."""

    async def test_a_boolean_and_repeated_unknowns(self) -> None:
        async def resolve(client: DsmClient, ids: list[Any]) -> Any:
            return await resolve_cameras(client, "Op", "camera_ids", ids)

        error, replay = await run_error(resolve, ids=[True])
        assert error["code"] == "invalid_parameter"
        assert replay.seen == []
        error, _ = await run_error(resolve, ids=[99, 99, 98])
        assert error["code"] == "not_found"
        assert "no camera with id 99, 98 in" in error["message"]
