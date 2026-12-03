"""list_recordings and list_camera_snapshots against the real NAS's captures (#238)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from mcp_synology.modules.surveillance.recordings import list_camera_snapshots, list_recordings
from tests.modules.surveillance.dsm import SS, Replay, flat, ok, run, run_error


def iso(epoch: int) -> str:
    return datetime.fromtimestamp(epoch, UTC).strftime("%Y-%m-%dT%H:%M:%S")


class TestListRecordings:
    async def test_a_page_of_one_camera(self) -> None:
        text, replay = await run(list_recordings, camera_ids=[4], limit=1, offset=1)
        f = flat(text)
        assert text.startswith("Recordings 2–2 of 5 (newest first), camera 4")
        assert "128772 Camera 2 2026-12-02 05:20:50 UTC 2026-12-02 05:50:50 UTC 30m 0s" in f
        assert "1280×720 done" in f
        assert text.rstrip().endswith("Use offset=2 for more.")
        assert [q["version"] for q in replay.calls("Recording", "List")] == ["5"]

    async def test_an_incomplete_recording_is_still_recording(self) -> None:
        """`is_complete` false alone marks one still running (pre-QA r2: untested)."""

        def answer(replay: Replay) -> None:
            rec = {"id": 1, "camera_name": "Camera 2", "startTime": 1796185250,
                   "stopTime": 1796185300, "recording": False, "is_complete": False}  # fmt: skip
            replay.answer(
                {"api": f"{SS}.Recording", "method": "List"}, ok({"events": [rec], "total": 1})
            )

        text, _ = await run(list_recordings, setup=answer)
        f = flat(text)
        assert "50s so far" in f
        assert f.endswith("recording")

    async def test_still_recording(self) -> None:
        text, _ = await run(list_recordings, limit=5)
        f = flat(text)
        assert "128768 Camera 2 2026-12-02 04:20:50 UTC — 1m 47s so far" in f
        assert "recording" in f

    async def test_time_range_is_sent_as_utc_epochs(self) -> None:
        text, replay = await run(
            list_recordings, camera_ids=[4], start=iso(1796185000), end=iso(1796185200)
        )
        (query,) = replay.calls("Recording", "List")
        assert query["fromTime"] == "1796185000"
        assert query["toTime"] == "1796185200"
        assert "from 2026-12-02" in text.splitlines()[0]

    async def test_a_zone_is_honored(self) -> None:
        _, replay = await run(
            list_recordings, camera_ids=[4], start="2026-12-01T22:16:40-06:00",
            end=iso(1796185200),
        )  # fmt: skip
        assert replay.calls("Recording", "List")[0]["fromTime"] == "1796185000"

    @pytest.mark.parametrize(
        ("kwargs", "param"),
        [
            ({"start": "yesterday"}, "start"),
            ({"end": "2026-13-01"}, "end"),
            ({"start": "0001-01-01T00:00"}, "start"),  # before 1970: a negative epoch
            ({"limit": 0}, "limit"),
            ({"limit": 501}, "limit"),
            ({"offset": -1}, "offset"),
        ],
    )
    async def test_bad_arguments_send_nothing(self, kwargs: dict[str, object], param: str) -> None:
        error, replay = await run_error(list_recordings, **kwargs)
        assert error["code"] == "invalid_parameter"
        assert error["param"] == param
        assert replay.seen == []

    async def test_start_after_end(self) -> None:
        error, _ = await run_error(
            list_recordings, start="2026-12-02T05:00", end="2026-12-02T04:00"
        )
        assert "start is after end" in error["message"]

    async def test_unknown_camera(self) -> None:
        error, replay = await run_error(list_recordings, camera_ids=[4, 99])
        assert error["code"] == "not_found"
        assert error["value"] == 99
        assert replay.calls("Recording", "List") == []

    async def test_no_profile(self) -> None:
        error, _ = await run_error(list_recordings, persona="noprofile", limit=5)
        assert error["code"] == "permission_denied"

    async def test_empty_range(self) -> None:
        def none(replay: Replay) -> None:
            replay.answer(
                {"api": f"{SS}.Recording", "method": "List"}, ok({"events": [], "total": 0})
            )

        text, _ = await run(list_recordings, camera_ids=[4], setup=none)
        assert text == "No recordings (camera 4)."


class TestListCameraSnapshots:
    async def test_none_saved(self) -> None:
        text, replay = await run(list_camera_snapshots, limit=3)
        assert text == "No saved snapshots."
        (query,) = replay.calls("SnapShot", "List")
        assert query["imgSize"] == "0"

    async def test_a_spectators_snapshot(self) -> None:
        text, _ = await run(list_camera_snapshots, persona="spectator", limit=3)
        assert text.startswith("Saved snapshots 1–1 of 1")
        assert "Camera 2" in text

    async def test_one_camera(self) -> None:
        def answer(replay: Replay) -> None:
            replay.answer({"api": f"{SS}.SnapShot", "method": "List"}, ok({"data": [], "total": 0}))

        _, replay = await run(list_camera_snapshots, camera_id=4, setup=answer)
        assert replay.calls("SnapShot", "List")[0]["camId"] == "4"

    async def test_offset_is_sent_as_start(self) -> None:
        def answer(replay: Replay) -> None:
            replay.answer({"api": f"{SS}.SnapShot", "method": "List"}, ok({"data": [], "total": 9}))

        text, replay = await run(list_camera_snapshots, offset=7, limit=2, setup=answer)
        (query,) = replay.calls("SnapShot", "List")
        assert (query["start"], query["limit"]) == ("7", "2")
        assert text == "No saved snapshots at offset 7 (there are 9)."

    async def test_time_range_is_sent_as_utc_epochs(self) -> None:
        """pre-QA r1 on the module PR: dropping `from`/`to` passed every test."""

        def answer(replay: Replay) -> None:
            replay.answer({"api": f"{SS}.SnapShot", "method": "List"}, ok({"data": [], "total": 0}))

        _, replay = await run(
            list_camera_snapshots, start=iso(1796185000), end=iso(1796185200), setup=answer
        )
        (query,) = replay.calls("SnapShot", "List")
        assert (query["from"], query["to"]) == ("1796185000", "1796185200")

    async def test_unknown_camera_is_never_sent(self) -> None:
        error, replay = await run_error(list_camera_snapshots, camera_id=99)
        assert error["code"] == "not_found"
        assert error["param"] == "camera_id"
        assert replay.calls("SnapShot", "List") == []

    async def test_start_after_end(self) -> None:
        error, replay = await run_error(
            list_camera_snapshots, start="2026-12-02T05:00", end="2026-12-02T04:00"
        )
        assert "start is after end" in error["message"]
        assert replay.seen == []

    async def test_no_profile(self) -> None:
        error, _ = await run_error(list_camera_snapshots, persona="noprofile", limit=3)
        assert error["code"] == "permission_denied"
