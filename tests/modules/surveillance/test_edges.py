"""Edge cases pre-QA round 3 on the module PR found unpinned (#238): the NAS clock running
back, counts, empty replies, names Windows reserves, IPv6 addresses, and notes."""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx
import pytest

from mcp_synology.modules.surveillance.cameras import (
    get_camera,
    get_camera_image,
    image_name,
    list_cameras,
)
from mcp_synology.modules.surveillance.helpers import address, parse_utc, resolve_cameras, utc
from mcp_synology.modules.surveillance.info import get_home_mode, get_surveillance_info
from mcp_synology.modules.surveillance.logs import list_surveillance_logs
from mcp_synology.modules.surveillance.recordings import list_camera_snapshots, list_recordings
from tests.linear_time import assert_linear
from tests.modules.surveillance.dsm import SS, Replay, captured, err, flat, ok, run, run_error
from tests.modules.surveillance.test_cameras import per_camera

if TYPE_CHECKING:
    from collections.abc import Callable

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
        assert text == "The log is empty."
        text, _ = await run(list_surveillance_logs, level="error", setup=_log([]))
        assert text.startswith("The log is empty.")


class TestPaging:
    @pytest.mark.parametrize(
        ("offset", "expected"),
        [
            (2, "entry 2"),
            (3, "No log entries at offset 3 (there are 3)."),
            (4, "No log entries at offset 4 (there are 3)."),
        ],
    )
    async def test_offsets_at_the_end(self, offset: int, expected: str) -> None:
        times = ["2026/11/01 01:20:00", "2026/11/01 01:10:00", "2026/11/01 01:00:00"]
        text, _ = await run(list_surveillance_logs, offset=offset, setup=_log(times))
        assert expected in text
        if offset >= 3:
            assert text == expected  # the line alone, even with filters
        text, _ = await run(list_surveillance_logs, offset=offset, level="error", setup=_log(times))
        if offset >= 3:
            assert text == expected

    async def test_an_empty_page_inside_the_total_is_never_offered_again(self) -> None:
        def answer(replay: Replay) -> None:
            replay.answer({"api": f"{SS}.Log", "method": "List"}, ok({"log": [], "total": 10}))

        text, _ = await run(list_surveillance_logs, offset=3, setup=answer)
        assert "Next page" not in text
        assert "sent no log entries at offset 3, though it reports 10" in text

    async def test_a_full_page_without_a_total_offers_the_next(self) -> None:
        def answer(replay: Replay) -> None:
            entries = [{"id": i, "time": "2026/11/01 01:00:00", "type": 1, "desc": f"e{i}"}
                       for i in range(100)]  # fmt: skip
            replay.answer(
                {"api": f"{SS}.Log", "method": "List"},
                lambda q: ok({"log": entries[int(q["start"]) : int(q["start"]) + int(q["limit"])]}),
            )
            recs = [{"id": i, "startTime": 1796185250, "stopTime": 1796185300} for i in range(5)]
            replay.answer({"api": f"{SS}.Recording", "method": "List"}, ok({"events": recs}))

        text, _ = await run(list_surveillance_logs, limit=10, setup=answer)
        assert text.rstrip().endswith("Next page: offset=10")
        text, _ = await run(list_recordings, limit=5, setup=answer)
        assert text.startswith("Recordings 1–5 (newest first)")
        assert text.rstrip().endswith("Use offset=5 for more.")
        text, _ = await run(list_recordings, limit=6, setup=answer)
        assert "for more" not in text

    async def test_a_stop_at_start_with_nothing_found_says_where(self) -> None:
        times = ["2026/11/01 03:00:00", "2026/11/01 00:30:00", "2026/11/01 02:45:00"]
        text, _ = await run(
            list_surveillance_logs, start="2026/11/01 02:30:00", level="error",
            setup=_log(times),
        )  # fmt: skip
        assert "Reading stopped at offset 1: an entry more than an hour older than start" in text
        assert "Next page" not in text


class TestRound5:
    """Pre-QA round 5 on the module PR."""

    async def test_no_count_is_claimed_without_dsms_total(self) -> None:
        def empty(replay: Replay) -> None:
            replay.answer({"api": f"{SS}.Recording", "method": "List"}, ok({"events": []}))
            replay.answer({"api": f"{SS}.SnapShot", "method": "List"}, ok({"data": []}))

        text, _ = await run(list_recordings, offset=5, setup=empty)
        assert text == "No recordings at offset 5."
        text, _ = await run(list_camera_snapshots, offset=7, setup=empty)
        assert text == "No saved snapshots at offset 7."

    async def test_an_offset_past_an_empty_log(self) -> None:
        def empty(replay: Replay) -> None:
            replay.answer({"api": f"{SS}.Log", "method": "List"}, ok({"log": [], "total": 0}))

        text, _ = await run(list_surveillance_logs, offset=10, setup=empty)
        assert text == "No log entries at offset 10 (there are 0)."

    async def test_a_last_snapshot_page_offers_no_more(self) -> None:
        def page(replay: Replay) -> None:
            snaps = [{"id": i, "camName": "Camera 2", "createdTm": 1796185250} for i in range(2)]
            replay.answer(
                {"api": f"{SS}.SnapShot", "method": "List"}, ok({"data": snaps, "total": 4})
            )

        text, _ = await run(list_camera_snapshots, offset=2, limit=2, setup=page)
        assert text.startswith("Saved snapshots 3–4 of 4")
        assert "for more" not in text
        text, _ = await run(list_camera_snapshots, offset=1, limit=2, setup=page)
        assert text.rstrip().endswith("Use offset=3 for more.")

    async def test_a_negative_log_offset_is_refused(self) -> None:
        error, replay = await run_error(list_surveillance_logs, offset=-1)
        assert error["param"] == "offset"
        assert replay.seen == []

    def test_the_image_wait_fits_claude_ais(self) -> None:
        from mcp_synology.modules.surveillance import cameras

        assert cameras._IMAGE_TIMEOUT == 30.0

    async def test_get_camera_shows_every_other_field(self) -> None:
        """The spec shows a camera's login name and MAC by decision; only credentials go."""
        text, _ = await run(get_camera, camera_id=4, setup=per_camera(ptz=err(401)))
        f = flat(text)
        assert "Camera login user name: user01" in f
        assert "mac: FAKE02" in f

    @pytest.mark.parametrize(
        "key",
        ["secretX", "pwd", "pass", "apiKey", "api_key", "authKey", "credential", "pin", "psk",
         "push_key", "license_key", "Passphrase", "auth"],
    )  # fmt: skip
    async def test_credential_fields_are_never_shown(self, key: str) -> None:
        def inject(replay: Replay) -> None:
            per_camera(ptz=err(401))(replay)
            reply = captured("admin", f"{SS}.Camera.List.v9")
            for cam in reply["data"]["cameras"]:
                cam[key] = "hunter2"
                cam["stream9"] = {"path": "/video.cgi?user=admin&pwd=hunter3"}
            replay.answer({"api": f"{SS}.Camera", "method": "List"}, reply)

        text, _ = await run(get_camera, camera_id=4, setup=inject)
        assert "hunter2" not in text
        assert "hunter3" not in text
        assert "/video.cgi?user=admin&pwd=" in text  # the path itself is still shown

    def test_counts_and_ids_named_like_keys_are_shown(self) -> None:
        from mcp_synology.modules.surveillance.helpers import is_secret

        for key in ("key_used", "key_total", "encrypt_key_id", "keyPostponedCnt", "filePath",
                    "path", "keyword", "pinned", "passive"):  # fmt: skip
            assert not is_secret(key), key


class TestRound6:
    """Pre-QA round 6 on the module PR."""

    @pytest.mark.parametrize(
        "key",
        ["wpa_key", "sharedKey", "privateKey", "camPsw", "licence_key", "pinCode",
         "pushServiceKey"],
    )  # fmt: skip
    async def test_more_credential_fields_are_never_shown(self, key: str) -> None:
        def inject(replay: Replay) -> None:
            per_camera(ptz=err(401))(replay)
            reply = captured("admin", f"{SS}.Camera.List.v9")
            for cam in reply["data"]["cameras"]:
                cam[key] = "hunter2"
            replay.answer({"api": f"{SS}.Camera", "method": "List"}, reply)

        text, _ = await run(get_camera, camera_id=4, setup=inject)
        assert "hunter2" not in text

    @pytest.mark.parametrize(
        ("key", "value"),
        [
            ("path", "/snap.cgi?user=admin&pass=leakH"),
            ("snapPath", "/snap.cgi?user=admin&pin=leakI"),
            ("src", "rtsp://cam/live?pwd=leakJ"),
            ("streamUri", "/live?camPsw=leakK"),
            ("pathList", ["/x?pwd=leakM"]),
            ("urls", {"main": "/y?pwd=leakN", "sub": {"z": "/z?token=leakO"}}),
        ],
    )
    async def test_credentials_in_path_queries_are_masked(self, key: str, value: Any) -> None:
        def inject(replay: Replay) -> None:
            per_camera(ptz=err(401))(replay)
            reply = captured("admin", f"{SS}.Camera.List.v9")
            for cam in reply["data"]["cameras"]:
                cam[key] = value
            replay.answer({"api": f"{SS}.Camera", "method": "List"}, reply)

        text, _ = await run(get_camera, camera_id=4, setup=inject)
        assert "leak" not in text
        assert "=***" in text
        assert "user=admin" not in text or "user=admin&" in text  # the user name stays

    def test_captured_fields_named_like_credentials_stay_shown(self) -> None:
        from mcp_synology.modules.surveillance.helpers import is_secret

        for key in ("key_used", "key_total", "key_max", "localKeyTotal", "keyPostponedCnt",
                    "encrypt_key_id", "userName", "mac", "keyType", "keyword"):  # fmt: skip
            assert not is_secret(key), key
        for key in ("key", "camPath", "license_key", "wpa_key"):
            assert is_secret(key), key

    @pytest.mark.parametrize("day", ["2026/11/01", "2026-11-01"])
    async def test_a_date_alone_as_end_is_the_whole_day(self, day: str) -> None:
        times = ["2026/11/02 00:00:00", "2026/11/01 22:21:29", "2026/11/01 08:00:00",
                 "2026/10/31 23:59:59"]  # fmt: skip
        text, _ = await run(list_surveillance_logs, start=day, end=day, setup=_log(times))
        assert "(2 entries" in text
        assert "22:21:29" in text and "08:00:00" in text

    async def test_a_date_alone_as_end_for_recordings(self) -> None:
        def answer(replay: Replay) -> None:
            recs = [{"id": 1, "startTime": 1796185250, "stopTime": 1796185300}]
            replay.answer(
                {"api": f"{SS}.Recording", "method": "List"}, ok({"events": recs, "total": 1})
            )

        text, replay = await run(
            list_recordings, start="2026-12-01", end="2026-12-01", setup=answer
        )
        (sent,) = replay.calls("Recording", "List")
        assert int(sent["toTime"]) - int(sent["fromTime"]) == 86399

    async def test_snapshots_dsm_sent_for_another_camera_are_left_out(self) -> None:
        def mixed(replay: Replay) -> None:
            snaps = [
                {"id": 1, "camId": 4, "camName": "Camera 2", "createdTm": 1796185250},
                {"id": 2, "camId": 3, "camName": "Camera 1", "createdTm": 1796185250},
            ]
            replay.answer(
                {"api": f"{SS}.SnapShot", "method": "List"}, ok({"data": snaps, "total": 2})
            )

        text, _ = await run(list_camera_snapshots, camera_id=4, setup=mixed)
        assert "Camera 1" not in text
        assert "Left out 1 snapshot Surveillance Station sent outside" in text

    async def test_every_preset_field_is_shown(self) -> None:
        text, _ = await run(get_camera, camera_id=3, setup=per_camera())
        f = flat(text)
        assert (
            "4: Preset 01 (blFromCamera: no (undocumented), position: -1 (undocumented), "
            "speed: 3 (undocumented), type: 1 (undocumented))"
        ) in f
        assert "PTZ homeBindPosition: -1 (undocumented)" in f

    async def test_the_image_wait_reaches_the_download(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        seen: list[object] = []

        async def save(*_: object, timeout: object = None, **__: object) -> int:
            seen.append(timeout)
            return 3

        monkeypatch.setattr("mcp_synology.core.client.DsmClient.download_binary", save)
        await run(get_camera_image, camera_id=4, allowed_roots=[tmp_path])
        assert seen == [30.0]

    def test_the_log_read_cap(self) -> None:
        from mcp_synology.modules.surveillance import logs

        assert logs.MAX_READ == 5000

    async def test_your_access_matches_a_camera_id_sent_as_text(self) -> None:
        def as_text(replay: Replay) -> None:
            per_camera(ptz=err(401))(replay)
            rows = [{"id": "4", "privilege": 31, "blAudioPriv": False}]
            replay.answer({"api": f"{SS}.Camera", "method": "GetInfo"}, ok({"cameras": rows}))

        text, _ = await run(get_camera, camera_id=4, setup=as_text)
        assert "blAudioPriv: no" in flat(text)

    async def test_your_access_is_this_cameras_row(self) -> None:
        def other(replay: Replay) -> None:
            per_camera(ptz=err(401))(replay)
            rows = [{"id": 3, "privilege": 1}, {"id": 4, "privilege": 31, "blAudioPriv": False}]
            replay.answer({"api": f"{SS}.Camera", "method": "GetInfo"}, ok({"cameras": rows}))

        text, _ = await run(get_camera, camera_id=4, setup=other)
        assert "blAudioPriv: no" in flat(text)


def _no_answer(query: dict[str, str]) -> Any:
    raise httpx.ReadTimeout("timed out")


def _refused(query: dict[str, str]) -> Any:
    raise httpx.ConnectError("refused")


class TestRound7:
    """Pre-QA round 7 on the module PR."""

    async def test_no_answer_in_a_section_is_a_note_and_stops_the_rest(self) -> None:
        def stall(replay: Replay) -> None:
            per_camera()(replay)
            replay.answer({"api": f"{SS}.Camera", "method": "GetInfo"}, _no_answer)

        text, replay = await run(get_camera, camera_id=3, setup=stall)
        f = flat(text)
        assert "Name: Camera 1" in f or "Camera 3 (Camera 1)" in text  # the camera's own data
        assert "no answer (ReadTimeout)" in text
        assert "later sections" not in text
        assert "PTZ presets: not asked (the NAS didn't answer an earlier request)" in text
        assert replay.calls("PTZ", "ListPreset") == []

    async def test_no_answer_for_the_ptz_capability_skips_presets(self) -> None:
        """The capability is asked before presets: after it stalls, presets aren't asked
        (#815 pre-QA r1)."""

        def stall(replay: Replay) -> None:
            per_camera()(replay)
            replay.answer({"api": f"{SS}.Camera", "method": "GetCapabilityByCamId"}, _no_answer)

        text, replay = await run(get_camera, camera_id=3, setup=stall)
        assert "PTZ capability: no answer (ReadTimeout)" in text
        assert "PTZ presets: not asked (the NAS didn't answer an earlier request)" in text
        assert replay.calls("PTZ", "ListPreset") == []

    async def test_a_refused_connection_in_a_section(self) -> None:
        def stall(replay: Replay) -> None:
            per_camera()(replay)
            replay.answer({"api": f"{SS}.PTZ", "method": "ListPreset"}, _refused)

        text, _ = await run(get_camera, camera_id=3, setup=stall)
        assert "PTZ presets: the NAS couldn't be reached (ConnectError)" in text

    async def test_no_answer_for_the_license(self) -> None:
        def stall(replay: Replay) -> None:
            replay.answer({"api": f"{SS}.License", "method": "Load"}, _no_answer)

        text, _ = await run(get_surveillance_info, setup=stall)
        assert "no answer (ReadTimeout)" in text

    @pytest.mark.parametrize(("status", "why"), [(502, "HTTP 502")])
    async def test_an_http_error_in_a_section_names_the_status(self, status: int, why: str) -> None:
        def proxy(replay: Replay) -> None:
            per_camera()(replay)
            replay.answer({"api": f"{SS}.PTZ", "method": "ListPreset"}, status)

        text, _ = await run(get_camera, camera_id=3, setup=proxy)
        assert f"PTZ presets: couldn't be read ({why})" in text

    async def test_a_104_in_a_section_is_another_version(self) -> None:
        text, _ = await run(get_camera, camera_id=3, setup=per_camera(ptz=err(104)))
        assert "PTZ presets: not available in this Surveillance Station version" in text

    @pytest.mark.parametrize(
        ("value", "shown"),
        [(1796185250123456, "2026-12-02 04:20:50 UTC"), (1796185250123, "2026-12-02 04:20:50 UTC"),
         (1796185250, "2026-12-02 04:20:50 UTC")],
    )  # fmt: skip
    async def test_home_modes_change_time_in_any_unit(self, value: int, shown: str) -> None:
        def home(replay: Replay) -> None:
            reply = captured("admin", f"{SS}.HomeMode.GetInfo.v1")
            reply["data"]["last_update_time"] = value
            replay.answer({"api": f"{SS}.HomeMode", "method": "GetInfo"}, reply)

        text, _ = await run(get_home_mode, setup=home)
        assert f"Last changed: {shown}" in flat(text)

    async def test_home_mode_one_time_on_with_no_time_and_every_camera(self) -> None:
        def home(replay: Replay) -> None:
            reply = captured("admin", f"{SS}.HomeMode.GetInfo.v1")
            for key in list(reply["data"]):
                if key.startswith("onetime_") and key.endswith("_on"):
                    reply["data"][key] = True
                if key.startswith("onetime_") and key.endswith("_time"):
                    reply["data"][key] = 0
            reply["data"]["cameras"] = "-1"
            replay.answer({"api": f"{SS}.HomeMode", "method": "GetInfo"}, reply)

        text, _ = await run(get_home_mode, setup=home)
        f = flat(text)
        assert "on, no time set" in f
        assert "Cameras: all" in f

    async def test_snapshots_outside_the_time_or_untimed_are_left_out(self) -> None:
        def mixed(replay: Replay) -> None:
            snaps = [
                {"id": 1, "camId": 4, "camName": "Camera 2", "createdTm": 1796185250},
                {"id": 2, "camId": 4, "camName": "Camera 2", "createdTm": 1700000000},
                {"id": 3, "camId": 4, "camName": "Camera 2"},
            ]
            replay.answer(
                {"api": f"{SS}.SnapShot", "method": "List"}, ok({"data": snaps, "total": 3})
            )

        text, _ = await run(
            list_camera_snapshots, start="2026-12-02", end="2026-12-02", setup=mixed
        )
        assert "Left out 2 snapshots" in text
        text, _ = await run(list_camera_snapshots, setup=mixed)
        assert "Left out" not in text

    async def test_a_page_with_every_row_left_out_still_pages(self) -> None:
        def other(replay: Replay) -> None:
            snaps = [{"id": i, "camId": 3, "createdTm": 1796185250} for i in range(2)]
            replay.answer(
                {"api": f"{SS}.SnapShot", "method": "List"}, ok({"data": snaps, "total": 5})
            )

        text, _ = await run(list_camera_snapshots, camera_id=4, limit=2, setup=other)
        assert text.startswith("No saved snapshots (camera 4) on this page.")
        assert "Left out 2 snapshots" in text
        assert text.rstrip().endswith("Use offset=2 for more.")

    async def test_one_untimed_log_entry_is_singular(self) -> None:
        def untimed(replay: Replay) -> None:
            entries = [{"id": 1, "time": "garbage", "type": 1, "desc": "x"}]
            replay.answer({"api": f"{SS}.Log", "method": "List"}, ok({"log": entries, "total": 1}))

        text, _ = await run(list_surveillance_logs, start="2026/11/01", setup=untimed)
        assert "whether it is in the time range" in text

    async def test_an_empty_log_with_filters_is_one_line(self) -> None:
        text, _ = await run(list_surveillance_logs, level="error", setup=_log([]))
        assert text == "The log is empty."

    async def test_a_link_field_is_masked(self) -> None:
        def inject(replay: Replay) -> None:
            per_camera(ptz=err(401))(replay)
            reply = captured("admin", f"{SS}.Camera.List.v9")
            for cam in reply["data"]["cameras"]:
                cam["shareLink"] = "/s?x=1&pwd=leakP"
            replay.answer({"api": f"{SS}.Camera", "method": "List"}, reply)

        text, _ = await run(get_camera, camera_id=4, setup=inject)
        assert "leakP" not in text
        assert "x=1&pwd=***" in text

    async def test_ptz_paging_fields_arent_listed(self) -> None:
        text, _ = await run(get_camera, camera_id=3, setup=per_camera())
        f = flat(text)
        assert "PTZ total" not in f and "PTZ offset" not in f and "PTZ cameraId" not in f


def _paged_log(count: int, fail_from: int | None = None, error: Any = None) -> Any:
    entries = [
        {"id": i, "time": "2026/11/01 01:00:00", "type": 1, "desc": f"entry {i}"}
        for i in range(count)
    ]

    def setup(replay: Replay) -> None:
        def answer(q: dict[str, str]) -> Any:
            start, limit = int(q["start"]), int(q["limit"])
            if fail_from is not None and start >= fail_from:
                if isinstance(error, (int, dict)):
                    return error
                raise error
            return ok({"log": entries[start : start + limit], "total": count})

        replay.answer({"api": f"{SS}.Log", "method": "List"}, answer)

    return setup


class TestRound8:
    """Pre-QA round 8 on the module PR."""

    async def test_a_proxys_504_in_a_section_stops_the_rest(self) -> None:
        def proxy(replay: Replay) -> None:
            per_camera()(replay)
            replay.answer({"api": f"{SS}.Camera", "method": "GetInfo"}, 504)

        text, replay = await run(get_camera, camera_id=3, setup=proxy)
        assert "couldn't be read (HTTP 504)" in text
        assert "later sections" not in text
        assert replay.calls("PTZ", "ListPreset") == []

    async def test_a_non_dsm_reply_in_a_section(self) -> None:
        def page(replay: Replay) -> None:
            per_camera()(replay)
            replay.answer({"api": f"{SS}.PTZ", "method": "ListPreset"}, b"<html>login</html>")

        text, _ = await run(get_camera, camera_id=3, setup=page)
        assert "PTZ presets: couldn't be read (" in text

    @pytest.mark.parametrize("error", [httpx.ConnectTimeout("t"), httpx.PoolTimeout("t")])
    async def test_a_section_that_never_reached_the_nas(self, error: Exception) -> None:
        def stall(replay: Replay) -> None:
            per_camera()(replay)

            def fail(q: dict[str, str]) -> Any:
                raise error

            replay.answer({"api": f"{SS}.PTZ", "method": "ListPreset"}, fail)

        text, _ = await run(get_camera, camera_id=3, setup=stall)
        assert f"PTZ presets: the NAS couldn't be reached ({type(error).__name__})" in text

    async def test_a_missing_optional_api_is_a_note(self) -> None:
        text, _ = await run(get_surveillance_info, drop=(f"{SS}.License",))
        assert "Licenses: not available in this Surveillance Station" in text

    async def test_a_missing_required_api_is_api_not_found(self) -> None:
        error, _ = await run_error(list_surveillance_logs, drop=(f"{SS}.Log",))
        assert error["code"] == "api_not_found"

    @pytest.mark.parametrize("error", [httpx.ReadTimeout("slow"), 502, 504])
    async def test_a_stall_after_the_first_page_keeps_what_was_found(
        self, monkeypatch: pytest.MonkeyPatch, error: Any
    ) -> None:
        from mcp_synology.modules.surveillance import logs

        monkeypatch.setattr(logs, "PAGE", 10)
        text, _ = await run(
            list_surveillance_logs, keyword="entry 1", setup=_paged_log(50, 10, error)
        )
        assert "entry 1" in text  # page 1's match kept
        assert "reading stopped at offset 10" in text
        assert (
            text.rstrip()
            .splitlines()[-1]
            .startswith("Next page: offset=10 (a position in the whole log: ")
        )

    async def test_a_stall_on_the_first_page_fails(self) -> None:
        error, _ = await run_error(list_surveillance_logs, setup=_paged_log(50, 0, 504))
        assert error["code"] != "ok"

    async def test_the_read_stops_on_time(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from mcp_synology.modules.surveillance import logs

        monkeypatch.setattr(logs, "PAGE", 10)
        monkeypatch.setattr(logs, "SCAN_SECONDS", 0.0)
        text, replay = await run(list_surveillance_logs, keyword="nothing", setup=_paged_log(50))
        assert len(replay.calls("Log", "List")) == 1
        assert "this call's 0 s for reading the log ran out" in text
        assert (
            text.rstrip()
            .splitlines()[-1]
            .startswith("Next page: offset=10 (a position in the whole log: ")
        )
        assert logs.SCAN_SECONDS == 0.0
        monkeypatch.undo()
        assert logs.SCAN_SECONDS == 40.0

    async def test_an_entry_pushed_onto_the_next_page_is_listed_once(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from mcp_synology.modules.surveillance import logs

        monkeypatch.setattr(logs, "PAGE", 3)
        entries = [{"id": i, "time": "2026/11/01 01:00:00", "type": 1, "desc": f"e{i}"}
                   for i in range(6)]  # fmt: skip

        def shifting(replay: Replay) -> None:
            def answer(q: dict[str, str]) -> Any:
                start = int(q["start"])
                # Two new entries arrived after page 1: page 2 starts with page 1's last two.
                rows = entries[start : start + 3] if start == 0 else entries[1:4]
                return ok({"log": rows, "total": 8})

            replay.answer({"api": f"{SS}.Log", "method": "List"}, answer)

        text, _ = await run(list_surveillance_logs, limit=4, setup=shifting)
        assert flat(text).count(" e1 ") + flat(text).count(" e1\n") <= 1
        assert text.count("e1") == 1
        assert text.count("e3") == 1

    async def test_a_timeout_reading_the_profile_keeps_the_105(self) -> None:
        def deny(replay: Replay) -> None:
            replay.answer({"api": f"{SS}.Recording", "method": "List"}, err(105))
            replay.answer({"api": f"{SS}.Info", "method": "GetInfo"}, _no_answer)

        error, _ = await run_error(list_recordings, setup=deny)
        assert error["code"] == "permission_denied"

    @pytest.mark.parametrize(
        ("value", "seconds"),
        [(99_999_999_999, 99_999_999_999), (100_000_000_000, 100_000_000),
         (99_999_999_999_999, 99_999_999_999.999), (100_000_000_000_000, 100_000_000)],
    )  # fmt: skip
    def test_epoch_units_at_each_threshold(self, value: int, seconds: float) -> None:
        from mcp_synology.modules.surveillance.info import epoch_seconds

        assert epoch_seconds(value) == pytest.approx(seconds)

    async def test_other_home_mode_times_in_microseconds(self) -> None:
        def home(replay: Replay) -> None:
            reply = captured("admin", f"{SS}.HomeMode.GetInfo.v1")
            reply["data"]["mode_schedule_next_time"] = 1796185250123456
            replay.answer({"api": f"{SS}.HomeMode", "method": "GetInfo"}, reply)

        text, _ = await run(get_home_mode, setup=home)
        assert "Next time to switch home mode by schedule: 2026-12-02 04:20:50 UTC" in flat(text)


class TestRound9:
    """Pre-QA round 9 on the module PR."""

    async def test_a_proxys_503_in_a_section_stops_the_rest(self) -> None:
        def proxy(replay: Replay) -> None:
            per_camera()(replay)
            replay.answer({"api": f"{SS}.Camera", "method": "GetInfo"}, 503)

        text, replay = await run(get_camera, camera_id=3, setup=proxy)
        assert "couldn't be read (HTTP 503)" in text
        assert "later sections" not in text
        assert replay.calls("PTZ", "ListPreset") == []

    async def test_the_license_rows_are_shown_without_their_key(self) -> None:
        text, _ = await run(get_surveillance_info)
        f = flat(text)
        assert "License 1:" in f
        assert "quota: 2" in f
        assert "key: default" not in f

    async def test_time_running_out_at_the_logs_end_offers_no_next_page(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from mcp_synology.modules.surveillance import logs

        monkeypatch.setattr(logs, "PAGE", 10)
        monkeypatch.setattr(logs, "SCAN_SECONDS", 0.0)
        text, _ = await run(list_surveillance_logs, keyword="nothing", setup=_paged_log(10))
        assert "Next page" not in text

    async def test_a_page_dsm_sends_again_stops_the_read(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from mcp_synology.modules.surveillance import logs

        monkeypatch.setattr(logs, "PAGE", 3)
        rows = [{"id": i, "time": "2026/11/01 01:00:00", "type": 1, "desc": f"e{i}"}
                for i in range(3)]  # fmt: skip

        def same(replay: Replay) -> None:
            replay.answer({"api": f"{SS}.Log", "method": "List"}, ok({"log": rows}))

        text, replay = await run(list_surveillance_logs, keyword="zzz", setup=same)
        assert len(replay.calls("Log", "List")) == 2
        assert "sent only entries already read" in text
        assert "Next page" not in text

    async def test_a_page_longer_than_asked_is_trimmed(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from mcp_synology.modules.surveillance import logs

        monkeypatch.setattr(logs, "MAX_READ", 5)
        rows = [{"id": i, "time": "2026/11/01 01:00:00", "type": 1, "desc": f"e{i}"}
                for i in range(20)]  # fmt: skip

        def long(replay: Replay) -> None:
            replay.answer({"api": f"{SS}.Log", "method": "List"}, ok({"log": rows, "total": 20}))

        text, _ = await run(list_surveillance_logs, keyword="zzz", setup=long)
        assert "Read 5 entries" in text
        assert "Next page: offset=5" in text

    async def test_a_url_in_any_field_has_its_credentials_masked(self) -> None:
        def inject(replay: Replay) -> None:
            per_camera(ptz=err(401))(replay)
            reply = captured("admin", f"{SS}.Camera.List.v9")
            for cam in reply["data"]["cameras"]:
                cam["rtspAddress"] = "rtsp://cam/x?pass=leakQ&campsw=leakR&user=admin"
            replay.answer({"api": f"{SS}.Camera", "method": "List"}, reply)

        text, _ = await run(get_camera, camera_id=4, setup=inject)
        assert "leakQ" not in text and "leakR" not in text
        assert "user=admin" in text


class TestRound10:
    """Pre-QA round 10 on the module PR."""

    async def test_a_list_of_urls_has_its_credentials_masked(self) -> None:
        def inject(replay: Replay) -> None:
            per_camera(ptz=err(401))(replay)
            reply = captured("admin", f"{SS}.Camera.List.v9")
            for cam in reply["data"]["cameras"]:
                cam["rtspAddresses"] = ["rtsp://cam/x?campsw=leakR&user=admin", ["/y?pwd=leakS"]]
                cam["note"] = "Front door; hotkey=F1"
                cam["streamPath"] = "rtsp://viewer:leakT@cam/live"
            replay.answer({"api": f"{SS}.Camera", "method": "List"}, reply)

        text, _ = await run(get_camera, camera_id=4, setup=inject)
        assert "leakR" not in text and "leakS" not in text and "leakT" not in text
        assert "campsw=***" in text
        assert "hotkey=F1" in text  # not a query: shown as DSM sent it

    async def test_a_page_already_read_still_pages_on_by_the_total(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from mcp_synology.modules.surveillance import logs

        monkeypatch.setattr(logs, "PAGE", 3)
        rows = [{"id": i, "time": "2026/11/01 01:00:00", "type": 1, "desc": f"e{i}"}
                for i in range(3)]  # fmt: skip

        def same(replay: Replay) -> None:
            replay.answer({"api": f"{SS}.Log", "method": "List"}, ok({"log": rows, "total": 23}))

        text, _ = await run(list_surveillance_logs, keyword="zzz", setup=same)
        assert "new entries may have pushed older ones down" in text
        # 3 left out by the filter, 3 sent again: not "left out 3 of 6" (pre-QA r1 on #816).
        assert text.rstrip().splitlines()[-1] == (
            "Next page: offset=6 (a position in the whole log: the filters left out 3 of the 6 "
            "entries read; DSM sent 3 entries a second time)"
        )
        assert text.count("Read 6 entries") == 1

    async def test_the_read_count_isnt_repeated_after_a_stop(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from mcp_synology.modules.surveillance import logs

        monkeypatch.setattr(logs, "PAGE", 3)
        rows = [{"id": i, "time": "2026/11/01 01:00:00", "type": 1, "desc": f"e{i}"}
                for i in range(3)]  # fmt: skip

        def same(replay: Replay) -> None:
            replay.answer({"api": f"{SS}.Log", "method": "List"}, ok({"log": rows}))

        text, _ = await run(list_surveillance_logs, keyword="zzz", setup=same)
        assert text.count("Read 6 entries") == 1

    async def test_the_scan_clock_includes_the_camera_check(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from mcp_synology.modules.surveillance import logs

        clock = iter([0.0, 100.0, 100.0, 100.0, 100.0, 100.0])
        monkeypatch.setattr(logs.time, "monotonic", lambda: next(clock, 100.0))
        monkeypatch.setattr(logs, "PAGE", 10)
        text, replay = await run(
            list_surveillance_logs, camera_ids=[4], keyword="nothing", setup=_paged_log(50)
        )
        assert len(replay.calls("Log", "List")) == 1
        assert "ran out" in text

    async def test_a_dsm_error_on_a_later_page_fails_the_call(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from mcp_synology.modules.surveillance import logs

        monkeypatch.setattr(logs, "PAGE", 10)
        error, _ = await run_error(
            list_surveillance_logs, keyword="nothing", setup=_paged_log(50, 10, err(400))
        )
        assert error["code"] == "dsm_error"

    def test_an_unreadable_dsm_reply_isnt_a_proxy_stall(self) -> None:
        from mcp_synology.core.errors import DsmHttpError, DsmReplyError
        from mcp_synology.modules.surveillance.helpers import proxy_stall

        assert proxy_stall(DsmReplyError("proxy page"))
        assert not proxy_stall(DsmReplyError("colliding keys", retryable=False))
        assert proxy_stall(DsmHttpError("x", 503))
        assert not proxy_stall(DsmHttpError("x", 500))

    async def test_a_filter_from_1970(self) -> None:
        def answer(replay: Replay) -> None:
            replay.answer(
                {"api": f"{SS}.Recording", "method": "List"}, ok({"events": [], "total": 0})
            )

        text, _ = await run(list_recordings, start="1970-01-01", setup=answer)
        assert "from 1970-01-01 00:00:00 UTC" in text

    async def test_not_installed_says_to_restart(self) -> None:
        error, _ = await run_error(list_surveillance_logs, drop=(f"{SS}.Log", f"{SS}.Info"))
        assert "restart mcp-synology" in error["suggestion"]


class TestRound11:
    """Pre-QA round 11 on the module PR."""

    def test_credential_items_in_other_text(self) -> None:
        from mcp_synology.modules.surveillance.helpers import other_fields

        pairs = dict(other_fields({
            "streamOpt": "host/live;user=admin;password=hunter2",
            "rtspOpt": "user=admin&password=hunter2",
            "lock": "a; pin =1234",
            "note": "Front door; hotkey=F1",
        }, set(), {}))  # fmt: skip
        assert "hunter2" not in pairs["streamOpt"] and "user=admin" in pairs["streamOpt"]
        assert "hunter2" not in pairs["rtspOpt"]
        assert "1234" not in pairs["lock"]
        assert pairs["note"] == "Front door; hotkey=F1 (undocumented)"

    def test_a_path_fields_items_without_a_question_mark(self) -> None:
        from mcp_synology.modules.surveillance.helpers import other_fields

        pairs = dict(other_fields(
            {"stream9": {"path": "/live;user=a;secretkey=hunter3"},
             "streamPath": "/live;apikey=hunter4"},
            set(), {},
        ))  # fmt: skip
        assert "hunter3" not in pairs["stream9"]
        assert "hunter4" not in pairs["streamPath"]

    def test_a_long_multibyte_camera_name_falls_back(self) -> None:
        name = image_name("é" * 120, 4, "20261202T042050Z")
        assert name.startswith("camera-4-")

    async def test_a_boolean_privilege_isnt_no_profile(self) -> None:
        def odd(replay: Replay) -> None:
            replay.answer({"api": f"{SS}.Recording", "method": "List"}, err(105))
            replay.answer({"api": f"{SS}.Info", "method": "GetInfo"}, ok({"userPriv": False}))

        error, _ = await run_error(list_recordings, setup=odd)
        assert "no Surveillance Station privilege profile" not in error["message"]
        assert "privilege profile doesn't allow it" in error["message"]


class TestRound12:
    """Pre-QA round 12 on the module PR."""

    def test_every_tool_handler_masks_its_reply(self) -> None:
        import mcp_synology.modules.surveillance as module
        from mcp_synology.modules.surveillance import cameras, export, info, logs, ptz, recordings
        from mcp_synology.modules.surveillance.helpers import UNMASKED

        # tools/ imports each handler from these modules, so these are the objects it calls; it
        # must not unwrap them.
        handlers: dict[str, object] = {}
        for source in (cameras, export, info, logs, ptz, recordings):
            handlers.update(vars(source))
        for tool in module.MODULE_INFO.tools:
            handler = handlers[tool.name]
            assert getattr(handler, "__masked__", False) == (tool.name not in UNMASKED), tool.name
        package = Path(module.__file__).parent
        for file in (package / "__init__.py", *(package / "tools").glob("*.py")):
            assert "__wrapped__" not in file.read_text(encoding="utf-8"), file.name

    async def test_a_url_in_a_log_line_is_masked(self) -> None:
        line = "Failed: http://10.0.0.5/video.cgi?user=admin&psw=SEKRIT1 (pwd=SEKRIT2)"

        def log(replay: Replay) -> None:
            replay.answer(
                {"api": f"{SS}.Log", "method": "List"},
                ok({"log": [{"id": 1, "time": "2026/11/01 01:00:00", "type": 1, "desc": line}],
                    "total": 1}),
            )  # fmt: skip

        text, _ = await run(list_surveillance_logs, setup=log)
        assert "SEKRIT1" not in text and "SEKRIT2" not in text
        assert "psw=***" in text and "user=admin" in text

    async def test_a_url_in_a_camera_model_is_masked(self) -> None:
        def inject(replay: Replay) -> None:
            reply = captured("admin", f"{SS}.Camera.List.v9")
            for cam in reply["data"]["cameras"]:
                cam["model"] = "rtsp://viewer:SEKRIT3@cam/live?campsw=SEKRIT4"
            replay.answer({"api": f"{SS}.Camera", "method": "List"}, reply)

        text, _ = await run(list_cameras, setup=inject)
        assert "SEKRIT3" not in text and "SEKRIT4" not in text

    def test_a_credential_item_at_the_start_of_text(self) -> None:
        from mcp_synology.modules.surveillance.helpers import mask_reply, other_fields

        pairs = dict(other_fields(
            {"rtspOpt": "password=hunter2&user=admin", "lock": "pwd=hunter3;user=a",
             "note": "Front door; hotkey=F1"},
            set(), {},
        ))  # fmt: skip
        assert "hunter2" not in pairs["rtspOpt"] and "user=admin" in pairs["rtspOpt"]
        assert "hunter3" not in pairs["lock"]
        assert pairs["note"] == "Front door; hotkey=F1 (undocumented)"
        assert mask_reply("Front door; hotkey=F1, tokens 3") == "Front door; hotkey=F1, tokens 3"

    async def test_not_installed_advice_holds_no_review_tag(self) -> None:
        error, _ = await run_error(list_surveillance_logs, drop=(f"{SS}.Log", f"{SS}.Info"))
        assert "pre-QA" not in error["suggestion"]


class TestRound13:
    """Pre-QA round 13 on the module PR."""

    def test_a_query_without_a_scheme_keeps_core_masking(self) -> None:
        from mcp_synology.modules.surveillance.helpers import shown_items

        pairs = dict(shown_items({"path": "/video.cgi?_sid=SEKRIT5&otp_code=1&device_id=2"}))
        assert "SEKRIT5" not in pairs["path"]
        assert "otp_code=1" not in pairs["path"] and "device_id=2" not in pairs["path"]

    @pytest.mark.parametrize("name", ["Gate token=7", "Door pwd=hunter2"])
    def test_a_credential_item_in_a_camera_name_isnt_a_file_name(self, name: str) -> None:
        assert image_name(name, 4, "20261203T092729Z") == "camera-4-20261203T092729Z.jpg"

    async def test_a_camera_name_in_an_error_is_masked(self) -> None:
        def inject(replay: Replay) -> None:
            reply = captured("admin", f"{SS}.Camera.List.v9")
            for cam in reply["data"]["cameras"]:
                cam["newName"] = "Door pwd=hunter2"
            replay.answer({"api": f"{SS}.Camera", "method": "List"}, reply)

        error, _ = await run_error(get_camera, camera_id=77, setup=inject)
        assert "hunter2" not in json.dumps(error)


class TestRound14:
    """Pre-QA round 14 on the module PR."""

    @pytest.mark.parametrize(
        ("keyword", "found"), [("psw=S", False), ("psw=SE", False), ("psw=***", True)]
    )
    async def test_a_keyword_matches_the_text_as_shown(self, keyword: str, found: bool) -> None:
        line = "Failed: http://10.0.0.5/video.cgi?user=admin&psw=SEKRIT1 (retry)"

        def log(replay: Replay) -> None:
            replay.answer(
                {"api": f"{SS}.Log", "method": "List"},
                ok({"log": [{"id": 1, "time": "2026/11/01 01:00:00", "type": 1, "desc": line}],
                    "total": 1}),
            )  # fmt: skip

        text, _ = await run(list_surveillance_logs, keyword=keyword, setup=log)
        assert ("(retry)" in text) == found
        assert "SEKRIT1" not in text

    @pytest.mark.parametrize(
        ("value", "shown"),
        [
            ("/rec/Gate&sid=4/a.mp4", "/rec/Gate&sid=***/a.mp4"),
            ("/v.cgi;_sid=S4", "/v.cgi;_sid=***"),
            ("/rec/Gate;token=4/a.mp4", "/rec/Gate;token=***/a.mp4"),
            ("/v.cgi?_sid=S1&otp_code=1&device_id=2", None),
            ("rtsp://u:S2@cam/live?pwd=S3 then more", None),
        ],
    )
    def test_a_path_keeps_its_tail(self, value: str, shown: str | None) -> None:
        from mcp_synology.modules.surveillance.helpers import shown_items

        result = dict(shown_items({"recPath": value}))["recPath"]
        if shown is not None:
            assert result == shown
        else:
            assert not any(s in result for s in ("S1", "S2", "S3", "otp_code=1", "device_id=2"))
            assert result.startswith(("/v.cgi?", "rtsp://"))


class TestRound15:
    """Pre-QA round 15 on the module PR."""

    async def test_a_path_keeps_its_tail_in_the_reply(self) -> None:
        def inject(replay: Replay) -> None:
            per_camera(ptz=err(401))(replay)
            reply = captured("admin", f"{SS}.Camera.List.v9")
            for cam in reply["data"]["cameras"]:
                cam["snapshotPath"] = "/rec/Gate;token=S5/a.mp4"
            replay.answer({"api": f"{SS}.Camera", "method": "List"}, reply)

        text, _ = await run(get_camera, camera_id=4, setup=inject)
        assert "S5" not in text
        assert "/rec/Gate;token=***/a.mp4" in text

    @pytest.mark.parametrize(("value", "shown"), [("1796185079", "1796185079"), (0, "1970")])
    async def test_a_next_switch_that_isnt_a_number(self, value: object, shown: str) -> None:
        def home(replay: Replay) -> None:
            reply = captured("admin", f"{SS}.HomeMode.GetInfo.v1")
            reply["data"]["mode_schedule_on"] = True
            reply["data"]["mode_schedule_next_time"] = value
            replay.answer({"api": f"{SS}.HomeMode", "method": "GetInfo"}, reply)

        text, _ = await run(get_home_mode, setup=home)
        label = "Next time to switch home mode by schedule"
        line = next(x for x in text.splitlines() if label in x)
        assert shown in line or line.rstrip().endswith("—")

    async def test_an_empty_image_isnt_saved(self, tmp_path: Path) -> None:
        def empty(replay: Replay) -> None:
            replay.answer({"api": f"{SS}.Camera", "method": "GetSnapshot"}, b"")

        error, _ = await run_error(
            get_camera_image, camera_id=4, dest_folder=str(tmp_path), setup=empty,
            allowed_roots=[tmp_path],
        )  # fmt: skip
        assert error["code"] == "unavailable"
        assert list(tmp_path.iterdir()) == []


class TestRound16:
    """Pre-QA round 16 on the module PR."""

    async def test_an_empty_image_keeps_the_file_there(self, tmp_path: Path) -> None:
        from mcp_synology.modules.surveillance import cameras

        stamp = "20261203T092729Z"
        old = tmp_path / f"Camera 2-{stamp}.jpg"
        old.write_bytes(b"OLDIMAGE")

        def empty(replay: Replay) -> None:
            replay.answer({"api": f"{SS}.Camera", "method": "GetSnapshot"}, b"")

        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(cameras, "image_name", lambda name, cid, _s, _cams: f"Camera 2-{stamp}.jpg")
            error, _ = await run_error(
                get_camera_image, camera_id=4, overwrite=True, setup=empty,
                allowed_roots=[tmp_path],
            )  # fmt: skip
        assert error["code"] == "unavailable"
        assert "sent no image" in error["message"]
        assert old.read_bytes() == b"OLDIMAGE"
        assert sorted(p.name for p in tmp_path.iterdir()) == [old.name]

    def test_a_long_run_of_letters_is_read_once(self) -> None:
        import time

        from mcp_synology.modules.surveillance.helpers import mask_reply

        began = time.process_time()
        assert mask_reply("a" * 200_000) == "a" * 200_000
        assert time.process_time() - began < 2.0
        assert "S6" not in mask_reply("see xhttp://u:S6@h/x and foo.bar+baz-q://h/p?pwd=S7")
        assert "S7" not in mask_reply("foo.bar+baz-q://h/p?pwd=S7")

    @pytest.mark.parametrize("text", ["Changed password=***hunter2", "pwd=***abc&user=x"])
    def test_a_value_starting_with_stars_is_still_masked(self, text: str) -> None:
        from mcp_synology.modules.surveillance.helpers import mask_reply

        shown = mask_reply(text)
        assert "hunter2" not in shown and "abc" not in shown


class TestRound17:
    """Pre-QA round 17 on the module PR."""

    @pytest.mark.parametrize(
        "text",
        [
            "Stream 1rtsp://cam/live?pushServiceKey=S8 failed",
            "-rtsp://cam/live?wpa_key=S8&a=1",
            "x:1http://h/x?apiKey=S8",
            "a" * 40 + "rtsp://cam/live?pushServiceKey=S8",
        ],
    )
    def test_a_url_after_a_scheme_character_is_masked(self, text: str) -> None:
        from mcp_synology.modules.surveillance.helpers import mask_reply

        assert "S8" not in mask_reply(text)

    def test_runs_of_scheme_characters_stay_fast(self) -> None:
        import time

        from mcp_synology.modules.surveillance.helpers import mask_reply

        for text in ("a1" * 100_000, "a.-+" * 50_000, ("b" * 31 + ":/") * 5_000):
            began = time.process_time()
            mask_reply(text)
            assert time.process_time() - began < 2.0

    @pytest.mark.parametrize(
        ("answer", "said"),
        [
            (httpx.Response(200, headers={"Content-Type": "text/html"}, content=b"<html>login"),
             "wasn't a DSM reply"),
            (httpx.Response(200, headers={"Content-Type": "image/jpeg", "Content-Length": "10"},
                            content=b"abc"),
             "ended at"),
        ],
    )  # fmt: skip
    async def test_other_reply_errors_arent_blamed_on_the_camera(
        self, tmp_path: Path, answer: httpx.Response, said: str
    ) -> None:
        def reply(replay: Replay) -> None:
            replay.answer({"api": f"{SS}.Camera", "method": "GetSnapshot"}, lambda _r: answer)

        error, _ = await run_error(
            get_camera_image, camera_id=4, setup=reply, allowed_roots=[tmp_path]
        )
        assert said in error["message"]
        assert "sent no image" not in error["message"]
        assert list(tmp_path.iterdir()) == []

    async def test_a_dangling_link_at_the_name_is_already_there(self, tmp_path: Path) -> None:
        from mcp_synology.modules.surveillance import cameras

        name = "Camera 2-20261203T092729Z.jpg"
        (tmp_path / name).symlink_to(tmp_path / "missing")
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(cameras, "image_name", lambda *_a: name)
            error, _ = await run_error(get_camera_image, camera_id=4, allowed_roots=[tmp_path])
        assert error["code"] == "already_exists"
        assert "appeared while saving" not in error["message"]


class TestRound18:
    """Pre-QA round 18 on the module PR."""

    def test_a_list_under_a_path_field_is_masked(self) -> None:
        from mcp_synology.modules.surveillance.helpers import other_fields

        pairs = dict(other_fields({"pathList": ["/x;apiKey=S9", "/y&wpa_key=S10"]}, set(), {}))
        assert "S9" not in pairs["pathList"] and "S10" not in pairs["pathList"]

    async def test_the_serial_is_shown(self) -> None:
        text, _ = await run(get_surveillance_info)
        assert "FAKE000000003" in text

    async def test_a_missing_local_folder(self, tmp_path: Path) -> None:
        error, replay = await run_error(
            get_camera_image, camera_id=4, dest_folder=str(tmp_path / "gone"),
            allowed_roots=[tmp_path],
        )  # fmt: skip
        assert error["code"] == "not_found"
        assert not replay.calls("Camera", "GetSnapshot")

    async def test_a_file_that_appears_while_saving(self, tmp_path: Path) -> None:
        from mcp_synology.core.client import DsmClient

        async def appeared(*_a: object, **_k: object) -> int:
            raise FileExistsError

        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(DsmClient, "download_binary", appeared)
            error, _ = await run_error(get_camera_image, camera_id=4, allowed_roots=[tmp_path])
        assert error["code"] == "already_exists"
        assert "appeared while saving" in error["message"]
        # Never overwrite=true: it would replace another program's file (QA r1 on #842).
        assert "overwrite=true" not in error["suggestion"]


class TestRound19:
    """Pre-QA round 19 on the module PR."""

    def test_annotations(self) -> None:
        import mcp_synology.modules.surveillance as module
        from mcp_synology.modules import default_annotations

        for tool in module.MODULE_INFO.tools:
            anno = tool.annotations or default_annotations(tool.permission_tier)
            if tool.name in ("get_camera_image", "download_recording"):
                # Each writes a file on this machine.
                assert anno.read_only_hint is False and anno.destructive_hint is True
            elif tool.name == "move_camera":
                # The view before the move is lost, and each step moves again (#813).
                assert anno.read_only_hint is False and anno.destructive_hint is True
                assert anno.idempotent_hint is False
            else:
                assert anno.read_only_hint is True, tool.name

    async def test_two_cameras_go_as_one_comma_joined_list(self) -> None:
        def answer(replay: Replay) -> None:
            replay.answer(
                {"api": f"{SS}.Recording", "method": "List"}, ok({"events": [], "total": 0})
            )

        _, replay = await run(list_recordings, camera_ids=[3, 4], setup=answer)
        assert replay.calls("Recording", "List")[-1]["cameraIds"] == "3,4"

    async def test_a_short_last_page_ends_the_read(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from mcp_synology.modules.surveillance import logs

        monkeypatch.setattr(logs, "PAGE", 10)
        _, replay = await run(list_surveillance_logs, keyword="nothing", setup=_paged_log(14))
        assert len(replay.calls("Log", "List")) == 2


class TestRound20:
    """Pre-QA round 20 on the module PR."""

    @pytest.mark.parametrize(
        "text",
        [
            'user=admin password="SEKRITQ1"',
            "pwd='SEKRITQ2'",
            'http://192.0.2.5/video.cgi?user=admin&pwd="SEKRITQ3"',
            "?user=admin&p%61ss=SEKRITQ4",
            'cfg pwd="SEKRITQ5"',
        ],
    )
    async def test_quoted_and_encoded_credentials_in_a_log_line(self, text: str) -> None:
        def log(replay: Replay) -> None:
            replay.answer(
                {"api": f"{SS}.Log", "method": "List"},
                ok({"log": [{"id": 1, "time": "2026/11/01 01:00:00", "type": 1, "desc": text}],
                    "total": 1}),
            )  # fmt: skip

        shown, _ = await run(list_surveillance_logs, setup=log)
        assert "SEKRITQ" not in shown
        assert '***"' not in shown and "***'" not in shown

    async def test_home_mode_plans_show_with_the_schedules_off(self) -> None:
        def home(replay: Replay) -> None:
            reply = captured("admin", f"{SS}.HomeMode.GetInfo.v1")
            reply["data"]["mode_schedule_on"] = False
            reply["data"]["rec_schedule_on"] = False
            reply["data"]["mode_schedule_next_time"] = 1796185250
            replay.answer({"api": f"{SS}.HomeMode", "method": "GetInfo"}, reply)

        text, _ = await run(get_home_mode, setup=home)
        assert "Next time to switch home mode by schedule" in text and "2026" in text
        assert "Plan" in text and "Home mode switching schedule" in text

    @pytest.mark.parametrize("when", ["2026-11-01T01:00:00Z"])
    async def test_start_equal_to_end_is_accepted(self, when: str) -> None:
        def answer(replay: Replay) -> None:
            replay.answer(
                {"api": f"{SS}.Recording", "method": "List"}, ok({"events": [], "total": 0})
            )

        await run(list_recordings, start=when, end=when, setup=answer)
        await run(
            list_surveillance_logs, start="2026-11-01T01:00:00", end="2026-11-01T01:00:00",
            setup=_log(["2026/11/01 01:00:00"]),
        )  # fmt: skip


class TestRound21:
    """Pre-QA round 21 on the module PR: a quoted value never takes more than its own item."""

    @staticmethod
    def _logs(descs: list[str]) -> Any:
        def setup(replay: Replay) -> None:
            rows = [
                {"id": i, "time": f"2026/11/01 01:0{i}:00", "type": 1, "desc": d}
                for i, d in enumerate(descs, 1)
            ]
            replay.answer(
                {"api": f"{SS}.Log", "method": "List"}, ok({"log": rows, "total": len(rows)})
            )

        return setup

    @pytest.mark.parametrize(
        ("first", "later"),
        [
            ('User [pwd="] failed to sign in', 'Camera "Gate" moved'),
            ("User [pin='] failed to sign in", "Bob's camera viewed"),
            ('User [x=***"] signed in', 'Camera "Gate" moved'),
        ],
    )
    async def test_an_opening_quote_keeps_every_later_row(self, first: str, later: str) -> None:
        descs = [first, "second entry", "third entry", later]
        text, _ = await run(list_surveillance_logs, setup=self._logs(descs))
        for kept in ("second entry", "third entry", later.split()[-1]):
            assert kept in text, (kept, text)

    @pytest.mark.parametrize(
        ("desc", "shown"),
        [
            ('cfg pwd="SEKRIT9 set', "cfg pwd=***"),
            ("cfg pwd='SEKRIT9 set", "cfg pwd=***"),
            ('http://h/v?pwd="SEKRIT9', "pwd=***"),
            ('cfg password="SEKRIT9" set', "cfg password=***"),
        ],
    )
    async def test_a_quoted_value_open_or_closed_is_masked(self, desc: str, shown: str) -> None:
        text, _ = await run(list_surveillance_logs, setup=self._logs([desc]))
        assert "SEKRIT9" not in text
        assert shown in text

    def test_a_masked_item_takes_the_rest_of_its_line_only(self) -> None:
        from mcp_synology.modules.surveillance.helpers import mask_reply

        text = '{"main": "/video.cgi?user=admin&pwd=", "sub": "/sub.cgi"}\nnext line'
        assert mask_reply(text) == '{"main": "/video.cgi?user=admin&pwd=***\nnext line'


class TestRound22:
    """Pre-QA round 22: from a credential item, the rest of its line is masked."""

    @pytest.mark.parametrize(
        "desc",
        [
            'Action rule [Door] ran cmd="pwd=SEKRIT8"',
            "msg='pwd=SEKRIT8'",
            'msg="login pwd=SEKRIT8"',
            "k=pwd=SEKRIT8",
            "Sign-in failed with password='hunter SEKRIT8'.",
            "Sign-in failed with password='a SEKRIT8': bad",
            'token="abc""SEKRIT8"',
            "pwd=\u201cabc SEKRIT8\u201d",
        ],
    )
    async def test_no_credential_reaches_the_reply(self, desc: str) -> None:
        text, _ = await run(list_surveillance_logs, setup=TestRound21._logs([desc, "kept entry"]))
        assert "SEKRIT8" not in text
        assert "kept entry" in text

    def test_a_credential_item_in_a_field_or_a_file_name(self) -> None:
        from mcp_synology.modules.surveillance.helpers import mask_reply

        assert "SEKRIT8" not in mask_reply('note: msg="pwd=SEKRIT8"')
        assert image_name("Gate k=pwd=1", 4, "20261202T042050Z").startswith("camera-4-")

    def test_an_already_masked_value_keeps_its_tail(self) -> None:
        from mcp_synology.modules.surveillance.helpers import mask_reply

        text = "rtsp://***@192.0.2.5/live?pwd=***&ch=1 main"
        assert mask_reply(text) == text

    async def test_a_reply_utc_time_is_read_by_the_utc_tools(self) -> None:
        def answer(replay: Replay) -> None:
            replay.answer(
                {"api": f"{SS}.Recording", "method": "List"}, ok({"events": [], "total": 0})
            )

        _, replay = await run(
            list_recordings,
            start="2026-12-02 04:20:50 UTC",
            end="2026-12-02 05:00:00 UTC",
            setup=answer,
        )
        assert replay.calls("Recording", "List")[-1]["fromTime"] == "1796185250"

    async def test_a_reply_utc_time_gets_the_log_tools_zone_refusal(self) -> None:
        error, _ = await run_error(list_surveillance_logs, start="2026-12-02 04:20:50 UTC")
        assert "with no zone; this one has a zone" in error["message"]

    async def test_license_fields_dsm_sends_are_shown(self) -> None:
        text, _ = await run(get_surveillance_info)
        assert "Maximum IP camera number in NAS: 40" in flat(text)

    async def test_a_reply_without_user_priv_isnt_no_profile(self) -> None:
        def info(replay: Replay) -> None:
            reply = captured("admin", f"{SS}.Info.GetInfo.v8")
            reply["data"].pop("userPriv", None)
            replay.answer({"api": f"{SS}.Info", "method": "GetInfo"}, reply)

        text, _ = await run(get_surveillance_info, setup=info)
        assert "no Surveillance Station privilege profile" not in text


class TestRound23:
    """Pre-QA round 23 on the module PR."""

    async def test_a_date_alone_with_utc_keeps_the_end_of_day_rule(self) -> None:
        def answer(replay: Replay) -> None:
            replay.answer(
                {"api": f"{SS}.Recording", "method": "List"}, ok({"events": [], "total": 0})
            )

        _, replay = await run(
            list_recordings, start="2026-12-02 utc", end="2026-12-02 UTC", setup=answer
        )
        call = replay.calls("Recording", "List")[-1]
        assert (call["fromTime"], call["toTime"]) == ("1796169600", "1796255999")

    @pytest.mark.parametrize(
        "value", ["2026/12/02 UTC", "2026-12-02 UTC", "2026/12/02 04:20:50 utc"]
    )
    async def test_the_log_tool_refuses_every_utc_form(self, value: str) -> None:
        error, _ = await run_error(list_surveillance_logs, end=value)
        assert "with no zone; this one has a zone" in error["message"]

    @pytest.mark.parametrize(
        "desc", ["cfg {pin=1234}", "cfg <pass=hunter2>", "cfg {otp_code=123456}",
                 "cfg \u201cpin=1234\u201d", "cfg user:pass=x", "cfg `sid=abc`"],
    )  # fmt: skip
    def test_an_exact_name_after_another_character_is_masked(self, desc: str) -> None:
        from mcp_synology.modules.surveillance.helpers import mask_reply

        shown = mask_reply(desc)
        assert shown.endswith("=***"), shown

    def test_a_name_ending_in_an_exact_term_isnt_masked(self) -> None:
        from mcp_synology.modules.surveillance.helpers import mask_reply

        assert mask_reply("cfg bypass=1") == "cfg bypass=1"

    def test_a_braced_credential_name_isnt_a_file_name(self) -> None:
        assert image_name("{pin=1234}", 3, "20261202T042050Z").startswith("camera-3-")

    def test_two_items_on_one_line_mask_once(self) -> None:
        from mcp_synology.modules.surveillance.helpers import mask_reply

        assert mask_reply("a pwd=x token=y\nb") == "a pwd=***\nb"


class TestRound24:
    """Pre-QA round 24 on the module PR."""

    @pytest.mark.parametrize(
        "desc",
        ["cfg x.pin=1234", "cfg a|sid=x", "cfg x%2Epin=1234", "cfg %7Bpin=1234",
         "cfg a%3Apass=hunter2", "rtsp://192.0.2.1/live?x%2Epin=1234"],
    )  # fmt: skip
    def test_an_exact_name_after_a_separator_plain_or_encoded(self, desc: str) -> None:
        from mcp_synology.modules.surveillance.helpers import mask_reply

        shown = mask_reply(desc)
        assert "1234" not in shown and "hunter2" not in shown and not shown.endswith("=x"), shown

    def test_an_encoded_credential_camera_name_isnt_a_file_name(self) -> None:
        assert image_name("Gate x%2Epin=1234", 3, "20261202T042050Z").startswith("camera-3-")

    @pytest.mark.parametrize(("level", "kept"), [("info", "one"), ("warning", "two"),
                                                 ("error", "three")])  # fmt: skip
    async def test_each_level_keeps_its_own_entries(self, level: str, kept: str) -> None:
        def setup(replay: Replay) -> None:
            rows = [
                {"id": i, "time": f"2026/11/01 01:0{i}:00", "type": i, "desc": f"entry {w}"}
                for i, w in ((1, "one"), (2, "two"), (3, "three"))
            ]
            replay.answer({"api": f"{SS}.Log", "method": "List"}, ok({"log": rows, "total": 3}))

        text, _ = await run(list_surveillance_logs, level=level, setup=setup)
        shown = [w for w in ("one", "two", "three") if f"entry {w}" in text]
        assert shown == [kept]


class TestRound27:
    """Pre-QA round 27 on the module PR."""

    async def test_unknown_home_user_refused_like_outside(self, tmp_path: Path) -> None:
        """An unknown ``~user`` gets the same refusal as an existing user's home outside the
        allowed folders, so the reply doesn't reveal which local users exist (#257, #260)."""
        errors = []
        for home in ("~mcp_no_such_user_xyz", "~root"):
            error, _ = await run_error(
                get_camera_image,
                camera_id=4,
                dest_folder=f"{home}/dl",
                allowed_roots=[tmp_path.resolve()],
            )
            error["message"] = error["message"].replace(home, "~USER")
            error["value"] = str(error.get("value", "")).replace(home, "~USER")
            errors.append(error)
        assert errors[0]["code"] == "permission_denied"
        assert errors[0] == errors[1]


class TestQaRound1:
    """QA round 1 on #808."""

    @pytest.mark.parametrize(
        ("desc", "hidden"),
        [
            ("Stream rtsp://10.0.0.9/live#pwd=hunter3 rejected", "hunter3"),
            ("Camera login failed, password: hunter2", "hunter2"),
            ("cfg {pwd:hunter2}", "hunter2"),
            ("cfg api_key: ABC123", "ABC123"),
            ('cfg {"pwd": "hunter2", "a": 1}', "hunter2"),
            ("Stream admin:hunter2@10.0.0.5:554/live", "hunter2"),
            ("cfg password = hunter2", "hunter2"),
            ("cfg password\u00a0: hunter2", "hunter2"),
            ("cfg password\uff1a hunter2", "hunter2"),
            ("Stream //admin:hunter2@192.0.2.5/live", "hunter2"),
            ("Stream rtsp:/admin:hunter2@192.0.2.5/live", "hunter2"),
            ("cfg password\u00a0= hunter2", "hunter2"),
            ("cfg password\u202f: hunter2", "hunter2"),
            ("cfg password\u3000= hunter2", "hunter2"),
            ("cfg password\u2009= hunter2", "hunter2"),
            ("Stream admin:hun/ter5@192.0.2.5:554/live", "hun/ter5"),
            ("Stream admin:hun@ter5@192.0.2.5:554/live", "ter5"),
            ("Stream user@example.com:hunter5@192.0.2.5/live", "hunter5"),
            ("Stream user:hunter5@[2001:db8::5]:554/live", "hunter5"),
            ("Stream admin:hunter2@192.0.2.5/live?next=http://example.com/", "hunter2"),
            ("Stream admin:hunter2@192.0.2.5/live,rtsp://192.0.2.6/live", "hunter2"),
            ("Stream rtsp://cam/a,admin:hunter2@192.0.2.5/live", "hunter2"),
            ("Stream admin:hun:ter5@192.0.2.5/live", "hun"),
            ("Stream admin:hun:ter5@192.0.2.5/live", "ter5"),
            ("Stream admin\uff1ahunter2@192.0.2.5/live", "hunter2"),
            ("Stream admin:hunter2\uff20192.0.2.5/live", "hunter2"),
            ('cfg "password"="hunter2" for admin', "hunter2"),
            ("cfg 'pwd'='hunter2'", "hunter2"),
            ("cfg [pwd]=hunter2", "hunter2"),
            ("cfg (password)=hunter2", "hunter2"),
            ('cfg "pwd" = "hunter2"', "hunter2"),
            ("cfg [pwd]: hunter2", "hunter2"),
            ("cfg (pwd): hunter2", "hunter2"),
            ('cfg["password"] = "hunter2"', "hunter2"),
            ("cfg['pwd']=hunter2", "hunter2"),
            ('("pwd")=hunter2', "hunter2"),
            ("{'password'}: hunter2", "hunter2"),
            ("password]]=hunter2", "hunter2"),
            ('cfg[["pwd"]]=hunter2', "hunter2"),
            ("cfg (['pwd')]: hunter2", "hunter2"),
            ("Stream admin:hunter2@192.0.2.5/live,rtsp://admin:pw3@192.0.2.6/live", "hunter2"),
            ("Stream admin:hunter2@192.0.2.5/live,rtsp://admin:pw3@192.0.2.6/live", "pw3"),
            ("Stream admin:hunter2@192.0.2.5/live?next=http://u:p@example.com/", "hunter2"),
            ("Stream admin:hunter2@192.0.2.5;http://u:p@192.0.2.6/", "hunter2"),
            ("Stream user:hunter2@rtsp://192.0.2.5/live", "hunter2"),
            ("Login user:admin;password=P@ssw0rd failed", "ssw0rd"),
            ("Login user:admin;password=P@ssw0rd failed", "admin"),
            ("admin:hunter2;pwd=x@192.0.2.5", "hunter2"),
            ("admin:hunter2&pwd=x@192.0.2.5/live", "hunter2"),
            ("admin:hunter2,pin=1@192.0.2.5", "hunter2"),
            ("admin:hunter2(pwd:x@192.0.2.5", "hunter2"),
            ("admin:hunter2#token=1@192.0.2.5", "hunter2"),
            ('admin:hunter2"pwd=1@192.0.2.5', "hunter2"),
            ("user:admin&password=P@ssw0rd", "ssw0rd"),
            ("login:admin,password=P@ssw0rd", "ssw0rd"),
            ("cfg:password=hun@ter2", "ter2"),
            ("camera:pwd=P@ssw0rd", "ssw0rd"),
            ("Camera:Front;pwd=a@bcdef", "bcdef"),
            ("/video.cgi?user:admin&pwd=P@ssw0rd", "ssw0rd"),
            ("Stream user:hunter2@https://cam.example.com/live", "hunter2"),
            ("Stream admin\uff1ahunter2\uff20https://h/", "hunter2"),
        ],
    )
    async def test_more_credential_forms_are_masked(self, desc: str, hidden: str) -> None:
        text, _ = await run(list_surveillance_logs, setup=TestRound21._logs([desc, "kept entry"]))
        assert hidden not in text
        assert "kept entry" in text

    def test_ordinary_colons_stay(self) -> None:
        from mcp_synology.modules.surveillance.helpers import mask_reply

        for text in (
            "at 10:30 ok",
            "rtsp://192.0.2.5:554/live",
            "Name: Camera 1",
            "a b:c@",
            "x = 1 ok",
            "a == b",
            "hotkey=F1",
            "admin@192.0.2.5",
            "[2001:db8::5]:554",
            "note: see rtsp://192.0.2.5/live",
            "a:b@-x",
            "rtsp://***@192.0.2.5/live",
        ):
            assert mask_reply(text) == text

    @pytest.mark.parametrize(
        "text",
        [
            "x#pwd=hunter2",  # _ITEM_NAME
            "rtsp://192.0.2.5/a?b=1#pwd=hunter2",  # _QUERY_ITEM
            "rtsp://192.0.2.5/a;b=1#pwd=hunter2/c",  # _PATH_ITEM
        ],
    )
    def test_an_item_after_a_fragment_mark(self, text: str) -> None:
        from mcp_synology.modules.surveillance.helpers import mask_reply

        assert "hunter2" not in mask_reply(text)

    @pytest.mark.parametrize(
        ("text", "shown"),
        [
            ("rtsp://192.0.2.5/a?b=1#pwd=hunter2&c=2", "rtsp://192.0.2.5/a?b=1#pwd=***&c=2"),
            ("rtsp://192.0.2.5/a;pwd=1#pwd=hunter2/c", "rtsp://192.0.2.5/a;pwd=***#pwd=***/c"),
        ],
    )
    def test_a_url_keeps_its_tail_after_a_fragment_item(self, text: str, shown: str) -> None:
        from mcp_synology.modules.surveillance.helpers import mask_reply

        assert mask_reply(text) == shown

    def test_a_scheme_in_text_after_a_colon_item_is_not_an_item(self) -> None:
        from mcp_synology.modules.surveillance.helpers import mask_reply

        assert mask_reply("token rtsp://192.0.2.5/live") == "token rtsp://192.0.2.5/live"

    @pytest.mark.parametrize(
        ("unit", "count"),
        [
            (",a:", 10_000),
            (";a:", 10_000),
            ("=a:", 10_000),
            ("(a:", 10_000),
            # Cheap units, read at C speed: at 10,000 they take only 4 to 10 ms, too little to
            # time well, so they run at 40,000 (17 to 39 ms, with or without coverage; #865).
            ("/a:", 40_000),
            ("a:b@", 40_000),
            ("@a:", 40_000),
        ],
    )
    def test_a_long_run_of_login_like_units_stays_fast(self, unit: str, count: int) -> None:
        from mcp_synology.modules.surveillance.helpers import mask_reply

        # Quadratic, it took ~11 s at 30,000 units.
        small_in, large_in = unit * count, unit * (4 * count)
        mask_reply(unit * 1_000)
        assert_linear(lambda: mask_reply(small_in), lambda: mask_reply(large_in))

    async def test_a_cameras_null_id_shows_a_dash(self) -> None:
        from mcp_synology.modules.surveillance.cameras import _row

        assert _row({"id": None})[0] == "—"

    def test_huge_numbers_are_shown_as_sent(self) -> None:
        from mcp_synology.modules.surveillance.helpers import duration, size

        assert duration(10**309).endswith("s")
        assert size(10**309) == str(10**309)

    def test_null_status_codec_and_version(self) -> None:
        from mcp_synology.modules.surveillance.helpers import CAMERA_STATUS, codec, named
        from mcp_synology.modules.surveillance.info import version_text

        assert named(CAMERA_STATUS, None) == "—"
        assert codec(None) == "—"
        assert version_text({"major": None, "minor": 3, "small": 0}) == "?.3.0"

    def test_a_colon_item_after_a_fragment_and_a_scheme_like_word(self) -> None:
        from mcp_synology.modules.surveillance.helpers import mask_reply

        assert mask_reply("rtsp://cam/live#pwd:hunter2") == "rtsp://cam/live#pwd:***"
        assert mask_reply("see session://h/a") == "see session://h/a"

    async def test_a_camera_id_given_as_digits_matches(self) -> None:
        from mcp_synology.modules.surveillance.logs import _matches
        from mcp_synology.modules.surveillance.recordings import _snapshot_matches

        assert _snapshot_matches({"camId": "4", "createdTm": 1796185250}, 4, None, None)
        assert not _snapshot_matches({"camId": "9", "createdTm": 1796185250}, 4, None, None)
        entry = {"logGrp": 2, "item_id": "4", "desc": "x"}
        assert _matches(entry, None, {4}, None)
        assert not _matches({**entry, "item_id": "9"}, None, {4}, None)

    async def test_an_unhashable_log_id_is_read_as_no_id(self) -> None:
        def setup(replay: Replay) -> None:
            rows = [{"id": [1], "time": "2026/11/01 01:01:00", "type": 1, "desc": "first entry"}]
            replay.answer({"api": f"{SS}.Log", "method": "List"}, ok({"log": rows, "total": 1}))

        text, _ = await run(list_surveillance_logs, setup=setup)
        assert "first entry" in text

    def test_a_snapshot_with_no_camera_is_kept_under_a_camera(self) -> None:
        from mcp_synology.modules.surveillance.recordings import _snapshot_matches

        assert _snapshot_matches({"createdTm": 1796185250}, 4, None, None)

    @pytest.mark.parametrize(
        "row",
        [
            {"newName": {"pushServiceKey": "S3CRET"}},
            {"status": {"key": "S3CRET"}},
            {"vendor": {"wpa_key": "S3CRET"}},
            {"ip": "192.0.2.13", "port": {"license_key": "S3CRET"}},
        ],
    )
    def test_an_object_in_a_camera_column_leaves_credentials_out(self, row: dict[str, Any]) -> None:
        from mcp_synology.modules.surveillance.cameras import _row

        assert "S3CRET" not in " ".join(_row({"id": 1, **row}))

    async def test_an_object_in_a_log_column_leaves_credentials_out(self) -> None:
        def setup(replay: Replay) -> None:
            secret = {"wpa_key": "S3CRET"}
            rows = [{"id": 1, "time": secret, "type": 1, "user_name": secret, "desc": secret}]
            replay.answer({"api": f"{SS}.Log", "method": "List"}, ok({"log": rows, "total": 1}))

        text, _ = await run(list_surveillance_logs, setup=setup)
        assert "S3CRET" not in text

    async def test_an_object_in_a_snapshot_column_leaves_credentials_out(self) -> None:
        def page(replay: Replay) -> None:
            secret = {"wpa_key": "S3CRET"}
            snaps = [{"id": 1, "camName": secret, "fileName": secret, "createdTm": 1796185250}]
            replay.answer(
                {"api": f"{SS}.SnapShot", "method": "List"}, ok({"data": snaps, "total": 1})
            )

        text, _ = await run(list_camera_snapshots, setup=page)
        assert "S3CRET" not in text

    def test_an_object_in_the_version_leaves_credentials_out(self) -> None:
        from mcp_synology.modules.surveillance.info import version_text

        shown = version_text({"major": {"wpa_key": "S3CRET"}, "minor": 3, "small": 0})
        assert "S3CRET" not in shown
        built = version_text({"major": 9, "minor": 3, "small": 0, "build": {"wpa_key": "S3CRET"}})
        assert "S3CRET" not in built
        assert version_text({"major": 9, "minor": 3, "small": 0, "build": 1}) == "9.3.0-1"

    @pytest.mark.parametrize(
        ("raw", "shown"),
        [
            ("admin:hunter2;pwd=x@192.0.2.5", "admin:***"),
            ("Login user:admin;password=P@ssw0rd failed", "Login user:***"),
            ("admin:*hunter2;pwd=x@192.0.2.5", "admin:***"),
            ("a\uff1apassword: hunter2", "a\uff1apassword: ***"),
        ],
    )
    def test_where_the_two_orders_differ_the_line_is_masked_exactly(
        self, raw: str, shown: str
    ) -> None:
        from mcp_synology.modules.surveillance.helpers import mask_reply

        assert mask_reply(raw) == shown

    @pytest.mark.parametrize(
        ("user", "desc", "secret"),
        [
            ("pin", "=4321 set", "4321"),
            ("session", ": abc123 started", "abc123"),
            ("pwd=", "a*b", "*"),
        ],
    )
    def test_a_log_keyword_cant_find_what_the_user_column_masks(
        self, user: str, desc: str, secret: str
    ) -> None:
        from mcp_synology.modules.surveillance.logs import _matches

        entry = {"user_name": user, "desc": desc}
        assert not _matches(entry, None, set(), secret)
        assert _matches({"user_name": "admin", "desc": desc}, None, set(), secret)

    @pytest.mark.parametrize(
        "name", ["pin", "pass", "pw", "auth", "sid", "did", "otp_code", "device_id"]
    )
    @pytest.mark.parametrize("sep", ["=", ": "])
    @pytest.mark.parametrize("brk", ["\n", "\r\n", "\u2028", "\x0c", "\u202e", "\x0b"])
    @pytest.mark.parametrize(
        "lead", ["Settings changed", "Motion (zone 1)", "Zone [2]", "Login failed:", "cfg{a}", ""]
    )
    def test_an_exact_name_on_a_new_line_is_masked(
        self, name: str, sep: str, brk: str, lead: str
    ) -> None:
        from mcp_synology.core.formatting import escape_controls
        from mcp_synology.modules.surveillance.helpers import mask_reply

        # As DSM's text reaches the module: core has written the break as an escape. Leads
        # ending in a character no item starts after (`)`, `]`, `:`, `}`; pre-QA r43).
        text = escape_controls(f"{lead}{brk}{name}{sep}hunter2")
        assert "hunter2" not in mask_reply(text)

    @pytest.mark.parametrize(
        "text", ["a\\npinned=yes", "x\\nspin=3", "x\\nOpinion: good", "C:\\new\\folder"]
    )
    def test_a_word_after_an_escape_is_read_as_a_word(self, text: str) -> None:
        from mcp_synology.modules.surveillance.helpers import mask_reply

        assert mask_reply(text) == text

    @pytest.mark.parametrize(
        "text",
        [
            "token\\nfoo=Zq9",
            "password\\nvalue=Zq9",
            "pwd\\nfoo: Zq9",
            "pwd:\\n*** Zq9",
            "a\\npin=Zq9",
        ],
    )
    def test_a_name_read_both_ways_is_masked(self, text: str) -> None:
        from mcp_synology.modules.surveillance.helpers import mask_reply

        # The token, password and pwd cases were masked at 75fe3f17, reading the escape as
        # written; `a\npin` only since an escape reads as a break too (pre-QA r44, r45).
        assert "Zq9" not in mask_reply(text)

    def test_an_escape_ends_the_last_word_of_a_name(self) -> None:
        from mcp_synology.modules.surveillance.helpers import mask_reply

        # `\x0b` before the value: the name is `pass`, so the mask starts at its colon.
        assert mask_reply("\\n\\npass:\\x0bZq9") == "\\n\\npass:***"

    def test_the_escape_pattern_is_cores(self) -> None:
        from mcp_synology.core import formatting
        from mcp_synology.modules.surveillance import helpers

        assert helpers._CORE_ESCAPE.pattern == formatting._ANY_ESCAPE.pattern

    def test_a_log_keyword_matches_only_what_the_row_shows(self) -> None:
        from mcp_synology.modules.surveillance.logs import _matches

        entry = {"desc": {"wpa_key": "S3CRET"}}
        assert not _matches(entry, None, set(), "S3CRET")
        assert not _matches(entry, None, set(), "wpa_key")

    def test_text_writes_a_bool_and_an_empty_value_as_value_text_does(self) -> None:
        from mcp_synology.modules.surveillance.helpers import CAMERA_STATUS, camera_label, named
        from mcp_synology.modules.surveillance.helpers import text as column

        assert column(True) == "yes"
        assert column("") == "—"
        assert named(CAMERA_STATUS, "") == "—"
        assert "S3CRET" not in camera_label({"id": {"key": "S3CRET"}, "newName": {"psk": "S3CRET"}})

    def test_a_name_this_machine_cant_encode_falls_back(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from mcp_synology.modules.surveillance import cameras

        def ascii_only(name: str) -> bytes:
            return name.encode("ascii")

        monkeypatch.setattr(cameras.os, "fsencode", ascii_only)
        assert cameras.image_name("\u524d\u95e8", 4, "20261202T042050Z").startswith("camera-4-")
        assert cameras.image_name("Gate", 4, "20261202T042050Z").startswith("Gate-")

    def test_an_object_in_a_log_or_recording_column_leaves_credentials_out(self) -> None:
        from mcp_synology.modules.surveillance.helpers import text
        from mcp_synology.modules.surveillance.recordings import _recording_row

        assert text({"wpa_key": "S3CRET", "a": 1}) == '{"a": 1}'
        row = _recording_row(
            {"camera_name": {"wpa_key": "S3CRET"}, "resoW": {"key": "S3CRET"}, "resoH": 1}
        )
        assert "S3CRET" not in " ".join(row)

    async def test_a_snapshots_null_id(self) -> None:
        def page(replay: Replay) -> None:
            snaps = [{"id": None, "camName": "Camera 2", "createdTm": 1796185250}]
            replay.answer(
                {"api": f"{SS}.SnapShot", "method": "List"}, ok({"data": snaps, "total": 1})
            )

        text, _ = await run(list_camera_snapshots, setup=page)
        assert "None" not in text
        assert flat(text).split("─ ")[-1].startswith("—")

    def test_null_recording_id_and_snapshot_height(self) -> None:
        from mcp_synology.modules.surveillance.recordings import _dimensions, _recording_row

        assert _recording_row({"id": None})[0] == "—"
        assert _dimensions({"width": 640, "height": None}) == "640×—"

    def test_the_url_pass_runs_before_the_word_pass(self) -> None:
        from mcp_synology.modules.surveillance.helpers import mask_reply

        assert mask_reply("rtsp://admin:hunter2@192.0.2.5/live") == "rtsp://***@192.0.2.5/live"

    async def test_after_an_unreached_section_later_notes_say_so(self) -> None:
        def stall(replay: Replay) -> None:
            per_camera()(replay)
            replay.answer({"api": f"{SS}.Camera", "method": "GetInfo"}, _refused)

        text, replay = await run(get_camera, camera_id=3, setup=stall)
        assert "PTZ presets: not asked (the NAS couldn't be reached for an earlier request)" in text
        assert "didn't answer" not in text
        assert replay.calls("PTZ", "ListPreset") == []

    async def test_null_fields_show_as_a_dash(self) -> None:
        def info(replay: Replay) -> None:
            reply = captured("admin", f"{SS}.Info.GetInfo.v8")
            reply["data"]["cameraNumber"] = None
            reply["data"]["maxCameraSupport"] = None
            replay.answer({"api": f"{SS}.Info", "method": "GetInfo"}, reply)

        text, _ = await run(get_surveillance_info, setup=info)
        assert "None" not in text
        assert "— added, up to — on this NAS" in text

    def test_null_keep_and_pre_post(self) -> None:
        from mcp_synology.modules.surveillance.helpers import kept, pre_post

        cam = {"enableRecordingKeepDays": True, "recordingKeepDays": None}
        assert kept(cam) == "— days"
        assert kept({"enableRecordingKeepSize": True, "recordingKeepSize": None}) == "— GB"
        assert pre_post({"preRecordTime": None}) == "— s / — s"

    def test_null_preset_fields(self) -> None:
        from mcp_synology.modules.surveillance.cameras import _preset

        assert _preset({"id": None, "name": None}) == "—: —"

    @pytest.mark.parametrize("value", [float("inf"), float("nan")])
    def test_a_non_finite_number_is_shown_as_sent(self, value: float) -> None:
        from mcp_synology.modules.surveillance.helpers import duration, size

        assert duration(value) == str(value)
        assert size(value) == str(value)

    async def test_null_license_counts_and_location(self) -> None:
        def answer(replay: Replay) -> None:
            reply = captured("admin", f"{SS}.License.Load.v1")
            for key in ("key_used", "key_total", "license_num"):
                reply["data"][key] = None
            replay.answer({"api": f"{SS}.License", "method": "Load"}, reply)

        text, _ = await run(get_surveillance_info, setup=answer)
        assert "None" not in text
        assert "Number of used license:" in text

    @pytest.mark.parametrize(
        ("updated", "shown"),
        [
            (1793638804474778.0, "2026-11-02 17:00:04 UTC"),
            (0, "not set"),
            ("soon", "soon"),
        ],
    )
    async def test_last_update_time(self, updated: object, shown: str) -> None:
        def answer(replay: Replay) -> None:
            reply = captured("admin", f"{SS}.HomeMode.GetInfo.v1")
            reply["data"]["last_update_time"] = updated
            reply["data"]["geo_lat"], reply["data"]["geo_lng"] = 41.0, None
            replay.answer({"api": f"{SS}.HomeMode", "method": "GetInfo"}, reply)

        text, _ = await run(get_home_mode, setup=answer)
        assert f"Last changed: {shown}" in flat(text)
        assert "41.0, —" in text

    @pytest.mark.parametrize(
        "key", ["authorization", "cookie", "sessionId", "pw", "passw", "auth_code", "secure_code"]
    )
    def test_more_secret_field_names(self, key: str) -> None:
        from mcp_synology.modules.surveillance.helpers import is_secret

        assert is_secret(key)

    async def test_a_recording_for_another_camera_is_left_out(self) -> None:
        def answer(replay: Replay) -> None:
            rows = captured(
                "admin",
                f'{SS}.Recording.List.v5:{{"cameraIds": "4", "fromTime": 1796185000, '
                '"limit": 50, "offset": 0, "toTime": 1796185200}',
            )["data"]["events"]
            other = {**rows[0], "cameraId": 9, "camera_name": "Other cam"}
            replay.answer(
                {"api": f"{SS}.Recording", "method": "List"},
                ok({"events": [*rows, other], "total": len(rows) + 1}),
            )

        text, _ = await run(list_recordings, camera_ids=[4], setup=answer)
        assert "Other cam" not in text
        assert "1 row Surveillance Station returned was for other cameras and is left out." in text

    @staticmethod
    def _recordings(rows: list[dict[str, Any]], total: int | None) -> Callable[[Replay], None]:
        def answer(replay: Replay) -> None:
            data: dict[str, Any] = {"events": rows}
            if total is not None:
                data["total"] = total
            replay.answer({"api": f"{SS}.Recording", "method": "List"}, ok(data))

        return answer

    @staticmethod
    def _row(cam: object, event: int) -> dict[str, Any]:
        return {"eventId": event, "cameraId": cam, "camera_name": f"cam{event}",
                "startTime": 1796185079, "stopTime": 1796185089}  # fmt: skip

    async def test_a_last_page_all_for_other_cameras_offers_no_more(self) -> None:
        rows = [self._row(9, 1), self._row(9, 2)]
        text, _ = await run(list_recordings, camera_ids=[4], setup=self._recordings(rows, 2))
        assert "2 rows Surveillance Station returned are for other cameras." in text
        assert "offset=" not in text

    async def test_a_page_all_for_other_cameras_offers_the_next(self) -> None:
        rows = [self._row(9, 1)]
        text, _ = await run(
            list_recordings, camera_ids=[4], limit=1, setup=self._recordings(rows, 3)
        )
        assert "1 row Surveillance Station returned is for other cameras." in text
        assert "Use offset=1 for more." in text

    async def test_rows_without_a_camera_are_kept_and_counted_in_the_title(self) -> None:
        rows = [self._row(None, 1), self._row(4, 2), self._row("9", 3), self._row("4", 4)]
        text, _ = await run(list_recordings, camera_ids=[4], setup=self._recordings(rows, 4))
        assert "Recordings 1–4" in text
        assert "cam3" not in text
        for kept in ("cam1", "cam2", "cam4"):
            assert kept in text
        assert "1 row Surveillance Station returned was for other cameras" in text
        assert "offset=" not in text

    async def test_a_total_with_other_cameras_says_so(self) -> None:
        rows = [self._row(4, 1), self._row(9, 2)]
        text, _ = await run(
            list_recordings, camera_ids=[4], limit=2, setup=self._recordings(rows, 10)
        )
        assert "of 10, other cameras' included (newest first)" in text

    def test_required_versions_match_the_pins(self) -> None:
        import mcp_synology.modules.surveillance as module
        from mcp_synology.modules.surveillance.helpers import VERSIONS

        pins: dict[str, int] = {}
        for (short, _), version in VERSIONS.items():
            pins[f"{SS}.{short}"] = max(pins.get(f"{SS}.{short}", 0), version)
        required = {r.api_name: r.min_version for r in module.MODULE_INFO.required_apis}
        assert required == pins


class TestErrors:
    async def test_a_spectators_105_names_the_profile(self) -> None:
        def deny(replay: Replay) -> None:
            replay.answer({"api": f"{SS}.Recording", "method": "List"}, err(105))

        error, replay = await run_error(list_recordings, persona="spectator", setup=deny)
        assert error["code"] == "permission_denied"
        assert "privilege profile doesn't allow it (DSM error 105)" in error["message"]
        assert replay.calls("Info", "GetInfo")  # userPriv read at that moment

    async def test_a_105_on_the_image(self, tmp_path: Path) -> None:
        def deny(replay: Replay) -> None:
            replay.answer({"api": f"{SS}.Camera", "method": "GetSnapshot"}, err(105))

        error, replay = await run_error(
            get_camera_image, camera_id=4, allowed_roots=[tmp_path], setup=deny
        )
        assert error["code"] == "permission_denied"
        assert "privilege profile doesn't allow it (DSM error 105)" in error["message"]
        assert replay.calls("Info", "GetInfo")  # userPriv read at that moment
        assert list(tmp_path.iterdir()) == []

    async def test_an_unreadable_privilege_isnt_no_profile(self) -> None:
        def empty(replay: Replay) -> None:
            replay.answer({"api": f"{SS}.Camera", "method": "List"}, ok({"cameras": []}))
            replay.answer({"api": f"{SS}.Info", "method": "GetInfo"}, err(117))

        from mcp_synology.modules.surveillance.cameras import list_cameras

        text, _ = await run(list_cameras, setup=empty)
        assert "No cameras" in text

    async def test_another_dsm_error_on_a_required_call(self) -> None:
        def fail(replay: Replay) -> None:
            replay.answer({"api": f"{SS}.Recording", "method": "List"}, err(400))

        error, _ = await run_error(list_recordings, setup=fail)
        assert error["code"] == "dsm_error"
        assert "400" in error["message"]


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
        def setup(replay: Replay) -> None:
            per_camera(ptz=ok({"presets": []}))(replay)
            cap = ok({"ptzPan": 1, "ptzTilt": 1, "ptzPresetNumber": 8})
            replay.answer({"api": f"{SS}.Camera", "method": "GetCapabilityByCamId"}, cap)

        text, _ = await run(get_camera, camera_id=4, setup=setup)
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

    async def test_a_camera_id_sent_as_text_matches(self) -> None:
        # Captures send ints; a Surveillance Station sending `"4"` still matches (QA r2 on #808).
        def as_text(replay: Replay) -> None:
            reply = captured("admin", f"{SS}.Camera.List.v9")
            for cam in reply["data"]["cameras"]:
                cam["id"] = str(cam["id"])
            replay.answer({"api": f"{SS}.Camera", "method": "List"}, reply)

        async def resolve(client: DsmClient, ids: list[Any]) -> Any:
            return await resolve_cameras(client, "Op", "camera_ids", ids)

        cams, _ = await run(resolve, ids=[4, 3], setup=as_text)
        assert [c["id"] for c in cams] == ["4", "3"]


class TestDateWithAZone:
    """`2026-12-19-06:00` reads as 06:00 in fromisoformat, not the day at -06:00 (#997)."""

    @pytest.mark.parametrize(
        ("param", "advice"),
        [
            ("start", "give its start as a date-time (`2026-12-19T00:00±HH:MM`)"),
            # An end that took the day's start left the whole day out (QA round 1 on #999).
            ("end", "give its last second as a date-time (`2026-12-19T23:59:59±HH:MM`)"),
        ],
    )
    async def test_refused(self, param: str, advice: str) -> None:
        error, _ = await run_error(list_recordings, **{param: "2026-12-19-06:00"})
        assert "a date takes no zone" in error["message"]
        assert advice in error["message"]

    def test_the_end_advice_covers_the_day(self) -> None:
        """Followed, the end's advice gives the same last second a date alone does, moved to
        the zone; the start's gives the day's first."""
        day = 1797724799 - 86399  # 2026-12-19 00:00 UTC
        end = parse_utc("Op", "2026-12-19T23:59:59-06:00", param="end", end=True)
        assert end == parse_utc("Op", "2026-12-19", param="end", end=True) + 6 * 3600
        assert parse_utc("Op", "2026-12-19T00:00-06:00", param="start") == day + 6 * 3600

    async def test_a_time_it_cant_read_says_whose_zone(self) -> None:
        error, _ = await run_error(list_recordings, start="9am")
        # The example in the message, the advice in the suggestion: one sentence each (r3).
        assert error["message"].endswith("(ISO 8601, e.g. 2026-12-19T09:00±HH:MM).")
        assert "their own zone, not UTC" in error["suggestion"]

    @pytest.mark.parametrize("value", ["2026-12-19-06:00", "2026-12-19-0600"])
    async def test_the_nas_clock_refuses_it_as_a_zone(self, value: str) -> None:
        """list_surveillance_logs read it as 06:00 on the NAS's clock (pre-QA r2)."""
        error, _ = await run_error(list_surveillance_logs, start=value)
        assert "this one has a zone" in error["message"]
