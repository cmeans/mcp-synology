"""list_cameras, get_camera and get_camera_image against the real NAS's captures (#238)."""

from __future__ import annotations

import errno
import os
from typing import TYPE_CHECKING

import pytest

from mcp_synology.core.formatting import DOWNLOADED_CONTENTS_ARE_DATA
from mcp_synology.modules.surveillance.cameras import (
    get_camera,
    get_camera_image,
    image_name,
    list_cameras,
    live_state,
)
from tests.modules.surveillance.dsm import (
    JPEG,
    SS,
    Replay,
    captured,
    err,
    flat,
    ok,
    run,
    run_error,
)

if TYPE_CHECKING:
    from pathlib import Path

STAMP = "20261202T042050Z"


def per_camera(persona: str = "admin", ptz: object = None):  # type: ignore[no-untyped-def]
    """Answer get_camera's one-camera calls with the captures made for both cameras."""

    def setup(replay: Replay) -> None:
        replay.answer(
            {"api": f"{SS}.Camera.Status", "method": "OneTime"},
            captured(persona, f'{SS}.Camera.Status.OneTime.v1:{{"id_list": "3,4"}}'),
        )
        replay.answer(
            {"api": f"{SS}.Camera", "method": "GetInfo"},
            captured(persona, f'{SS}.Camera.GetInfo.v8:{{"cameraIds": "3,4"}}'),
        )
        replay.answer(
            {"api": f"{SS}.Camera.Event", "method": "MotionEnum"},
            captured(persona, f'{SS}.Camera.Event.MotionEnum.v1:{{"camId": 4}}'),
        )
        if ptz is not None:
            replay.answer({"api": f"{SS}.PTZ", "method": "ListPreset"}, ptz)  # type: ignore[arg-type]

    return setup


class TestListCameras:
    @pytest.mark.parametrize("persona", ["admin", "spectator"])
    async def test_both_cameras(self, persona: str) -> None:
        text, replay = await run(list_cameras, persona=persona)
        assert text.startswith("Cameras (2)")
        f = flat(text)
        assert "3 Camera 1 normal D-Link DCS-5029L" in f
        assert "4 Camera 2 normal User Define" in f
        assert "H.264 5 s / 5 s 30 days" in f
        assert "30 days, " not in f  # enableRecordingKeepSize false hides the size
        assert "MJPEG 5 s / 5 s 10 days" in f
        assert [q["version"] for q in replay.calls("Camera", "List")] == ["9"]

    async def test_no_profile_is_refused_with_the_reason(self) -> None:
        error, _ = await run_error(list_cameras, persona="noprofile")
        assert error["code"] == "permission_denied"
        assert "no Surveillance Station privilege profile" in error["message"]

    async def test_no_cameras(self) -> None:
        def empty(replay: Replay) -> None:
            replay.answer(
                {"api": f"{SS}.Camera", "method": "List"},
                {"success": True, "data": {"cameras": []}},
            )

        text, _ = await run(list_cameras, setup=empty)
        assert text == "No cameras in Surveillance Station."


class TestGetCamera:
    async def test_everything_for_one_camera(self) -> None:
        text, replay = await run(
            get_camera, camera_id=3, setup=per_camera(ptz=None), persona="admin"
        )
        f = flat(text)
        assert text.startswith("Camera 3 (Camera 1)")
        assert "Live state: running, video H.264, audio yes, volume 50" in f  # [3 2 3 1 50 0 0 0]
        assert "value 8: 0 (undocumented)" in f
        assert "Stream: 1280x720, 15 fps" in f
        assert "Recording file length: 30 min" in f
        assert "Recording schedule: continuous, all week" in f
        assert "Your access: privilege: 31" in f
        assert "Motion detection: by Surveillance Station" in f
        assert "Region: 1064 of 1200 cells" in f
        assert "PTZ presets: 4: Preset 01" in f
        assert "Not shown" not in text
        assert replay.calls("Camera", "GetInfo") == [
            {"api": f"{SS}.Camera", "version": "8", "method": "GetInfo", "cameraIds": "3"}
        ]

    async def test_a_fixed_camera_isnt_asked_for_presets(self) -> None:
        """Camera 4 (no pan or tilt) reports ptzPresetNumber 0, so ListPreset isn't sent: it
        answers 400 there, which read as a fault (#815, captured)."""
        text, replay = await run(get_camera, camera_id=4, setup=per_camera())
        f = flat(text)
        assert "Not shown" not in text
        assert "PTZ: none" in f
        assert "The maximum number of preset supported by the model: 0" in f
        assert "Capability to perform pan action: doesn't support pan action" in f
        assert "PTZ presets" not in text
        assert replay.calls("PTZ", "ListPreset") == []
        (query,) = replay.calls("Camera", "GetCapabilityByCamId")
        assert (query["version"], query["cameraId"]) == ("8", "4")

    async def test_a_ptz_camera_lists_its_capability_and_presets(self) -> None:
        text, replay = await run(get_camera, camera_id=3, setup=per_camera())
        f = flat(text)
        assert "PTZ: pan, tilt, up to 32 presets" in f
        assert "Capability to perform pan action: support step operation" in f
        assert "PTZ presets: 4: Preset 01" in f
        assert "ptzHasObjTracking: no (undocumented)" in f
        assert len(replay.calls("PTZ", "ListPreset")) == 1

    @pytest.mark.parametrize("cap", [err(105), err(401), ok({"ptzPresetNumber": False}), ok({})])
    async def test_presets_are_asked_when_the_capability_doesnt_say(self, cap: object) -> None:
        """Unread, or no whole-number preset count: presets are asked for, as before #815."""

        def setup(replay: Replay) -> None:
            per_camera(ptz=err(400))(replay)
            replay.answer({"api": f"{SS}.Camera", "method": "GetCapabilityByCamId"}, cap)

        text, replay = await run(get_camera, camera_id=4, setup=setup)
        assert len(replay.calls("PTZ", "ListPreset")) == 1
        assert "PTZ presets: couldn't be read (DSM error 400)" in text.split("Not shown:")[1]
        if cap == ok({}):
            # Nothing said: not "none", which would read as a camera without PTZ (pre-QA r1).
            assert "PTZ: —" in flat(text)

    @pytest.mark.parametrize(
        ("cap", "summary"),
        [
            ({"ptzZoom": 2, "ptzPresetNumber": 1}, "PTZ: zoom, up to 1 preset"),
            ({"ptzPan": True, "ptzTilt": False, "ptzPresetNumber": 0}, "PTZ: pan"),
            # Digit strings read as guide_pair reads them: "0" is no pan (pre-QA r1).
            ({"ptzPan": "0", "ptzTilt": "2", "ptzPresetNumber": 0}, "PTZ: tilt"),
            ({"ptzPan": "0", "ptzTilt": 0, "ptzPresetNumber": 0}, "PTZ: none"),
            # Nothing below 0 is documented: no presets claimed, the value shown as sent.
            ({"ptzPan": 1, "ptzPresetNumber": -1}, "PTZ: pan"),
        ],
    )
    async def test_the_ptz_summary(self, cap: dict[str, object], summary: str) -> None:
        def setup(replay: Replay) -> None:
            per_camera(ptz=ok({"presets": []}))(replay)
            replay.answer({"api": f"{SS}.Camera", "method": "GetCapabilityByCamId"}, ok(cap))

        text, _ = await run(get_camera, camera_id=4, setup=setup)
        (line,) = [ln for ln in text.splitlines() if ln.lstrip().startswith("PTZ:")]
        assert " ".join(line.split()) == summary  # the whole line: "1 preset", not "1 presets"

    async def test_secrets_and_stream_address_are_never_shown(self) -> None:
        def secret(replay: Replay) -> None:
            per_camera(ptz=err(401))(replay)
            reply = captured("admin", f"{SS}.Camera.List.v9")
            for cam in reply["data"]["cameras"]:
                cam["password"] = "hunter2-camera"
                # pre-QA r1 (PR B): a stream's, MotionEnum's and a nested credential were shown.
                cam["stream1"] = {"resolution": "640x480", "fps": 15, "password": "hunter2-stream"}
                cam["extra"] = {"inner": [{"apiToken": "hunter2-deep"}]}
            replay.answer({"api": f"{SS}.Camera", "method": "List"}, reply)
            info = captured("admin", f'{SS}.Camera.GetInfo.v8:{{"cameraIds": "3,4"}}')
            for cam in info["data"]["cameras"]:
                cam["camPath"] = "rtsp://u:p@192.0.2.9/stream"
            replay.answer({"api": f"{SS}.Camera", "method": "GetInfo"}, info)
            motion = captured("admin", f'{SS}.Camera.Event.MotionEnum.v1:{{"camId": 4}}')
            motion["data"]["apiToken"] = "hunter2-motion"
            replay.answer({"api": f"{SS}.Camera.Event", "method": "MotionEnum"}, motion)

        text, _ = await run(get_camera, camera_id=4, setup=secret)
        assert "hunter2" not in text
        assert "640x480" in text  # the stream itself is still shown
        assert "rtsp://" not in text
        assert "camPath" not in text

    async def test_unknown_camera_is_never_sent(self) -> None:
        error, replay = await run_error(get_camera, camera_id=99)
        assert error["code"] == "not_found"
        assert error["valid"] == ["3", "4"]
        assert error["param"] == "camera_id"
        assert replay.calls("Camera.Status", "OneTime") == []
        assert replay.calls("Camera", "GetInfo") == []


class TestLiveState:
    def test_finds_its_own_row(self) -> None:
        state = live_state("[3 2 3 1 50 0 0 0],[4 4 1 0 50 1 0 7]", 4)
        assert state == (
            "stopped, video MJPEG, audio no, volume 50, mute yes, alert trigger level 0, "
            "value 8: 7 (undocumented)"
        )

    def test_no_row(self) -> None:
        assert live_state("[3 2 3 1 50 0 0 0]", 4) is None
        # A row that isn't whole numbers is skipped, not an error (pre-QA r1 on the module PR).
        assert live_state("[-],[4 1-2 3],[4  ]", 4) is None

    def test_a_time_that_isnt_seconds_is_shown_as_sent(self) -> None:
        from mcp_synology.modules.surveillance.helpers import utc

        assert utc(10**12 * 1000) == str(10**12 * 1000)
        assert utc(1796185250) == "2026-12-02 04:20:50 UTC"
        assert live_state(None, 4) is None


class TestImageName:
    def test_plain_name(self) -> None:
        assert image_name("Front door", 4, STAMP) == f"Front door-{STAMP}.jpg"

    @pytest.mark.parametrize(
        "name",
        [
            "",
            ".",
            "..",
            "a/b",
            "a\\b",
            "a\x00b",
            "C:",
            "Front: door",
            "a<b",
            'a"b',
            "a|b",
            "a?b",
            "a*b",
            "a\x01b",
            "CON",
            "NUL .cam",
            "con",
            "nul.txt",
            "COM1",
            "LPT9",
            "COM¹",
            "Front.",
            "Front ",
            "rep\u202eort",
            "x" * 240,
            None,
        ],
    )
    def test_falls_back_to_the_id(self, name: object) -> None:
        assert image_name(name, 4, STAMP) == f"camera-4-{STAMP}.jpg"

    @pytest.mark.parametrize("name", ["CONSOLE", "Comet", "LPT10", "Front.door", "Café"])
    def test_names_that_are_fine(self, name: str) -> None:
        assert image_name(name, 4, STAMP) == f"{name}-{STAMP}.jpg"


class TestGetCameraImage:
    async def test_saves_the_jpeg(self, tmp_path: Path) -> None:
        text, replay = await run(get_camera_image, camera_id=4, allowed_roots=[tmp_path])
        (saved,) = tmp_path.iterdir()
        assert saved.name.startswith("Camera 2-") and saved.suffix == ".jpg"
        assert saved.read_bytes() == JPEG
        assert text.endswith(DOWNLOADED_CONTENTS_ARE_DATA)
        assert "balanced quality" in text
        (snap,) = replay.calls("Camera", "GetSnapshot")
        assert snap == {
            "api": f"{SS}.Camera",
            "version": "9",
            "method": "GetSnapshot",
            "id": "4",
            "profileType": "1",
        }

    @pytest.mark.parametrize(("quality", "profile"), [("high", "0"), ("low", "2")])
    async def test_quality(self, tmp_path: Path, quality: str, profile: str) -> None:
        _, replay = await run(
            get_camera_image, camera_id=4, quality=quality, allowed_roots=[tmp_path]
        )
        assert replay.calls("Camera", "GetSnapshot")[0]["profileType"] == profile

    async def test_bad_quality(self, tmp_path: Path) -> None:
        error, replay = await run_error(
            get_camera_image, camera_id=4, quality="best", allowed_roots=[tmp_path]
        )
        assert error["code"] == "invalid_parameter"
        assert error["param"] == "quality"
        assert replay.seen == []

    @pytest.mark.parametrize(
        ("errno_", "code"), [(errno.ENOSPC, "disk_full"), (errno.EACCES, "filesystem_error")]
    )
    async def test_a_local_write_error_isnt_retryable(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, errno_: int, code: str
    ) -> None:
        """pre-QA r1 (PR B): disk_full was retryable with no advice, unlike download_file."""

        async def fail(*_: object, **__: object) -> int:
            raise OSError(errno_, os.strerror(errno_))

        monkeypatch.setattr("mcp_synology.core.client.DsmClient.download_binary", fail)
        error, _ = await run_error(get_camera_image, camera_id=4, allowed_roots=[tmp_path])
        assert error["code"] == code
        assert error["retryable"] is False
        assert error["suggestion"]

    async def test_the_save_never_replaces_unasked(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """download_binary is told not to replace a file that appears during the save."""
        seen: list[bool] = []

        async def save(*_: object, overwrite: bool = False, **__: object) -> int:
            seen.append(overwrite)
            return 3

        monkeypatch.setattr("mcp_synology.core.client.DsmClient.download_binary", save)
        await run(get_camera_image, camera_id=4, allowed_roots=[tmp_path])
        await run(get_camera_image, camera_id=4, overwrite=True, allowed_roots=[tmp_path])
        assert seen == [False, True]

    def test_kept_names_its_units(self) -> None:
        from mcp_synology.modules.surveillance.helpers import kept

        both = {"enableRecordingKeepDays": True, "recordingKeepDays": 30,
                "enableRecordingKeepSize": True, "recordingKeepSize": 10}  # fmt: skip
        assert kept(both) == "30 days, 10 GB"
        assert kept({}) == "no limit"

    def test_file_stamp_has_no_colons(self) -> None:
        """Windows refuses a colon in a file name (pre-QA r1 on the module PR)."""
        from mcp_synology.modules.surveillance.helpers import utc_stamp

        assert utc_stamp(1796185250) == "20261202T042050Z"

    async def test_never_replaces_a_file_unasked(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("mcp_synology.modules.surveillance.cameras.utc_stamp", lambda _: STAMP)
        existing = tmp_path / f"Camera 2-{STAMP}.jpg"
        existing.write_bytes(b"keep me")
        error, replay = await run_error(get_camera_image, camera_id=4, allowed_roots=[tmp_path])
        assert error["code"] == "already_exists"
        assert error["param"] == "overwrite"
        assert existing.read_bytes() == b"keep me"
        assert replay.calls("Camera", "GetSnapshot") == []

        text, _ = await run(get_camera_image, camera_id=4, overwrite=True, allowed_roots=[tmp_path])
        assert existing.read_bytes() == JPEG
        assert "replaced the file that was there" in text

    async def test_outside_the_allowed_folders(self, tmp_path: Path) -> None:
        allowed = tmp_path / "allowed"
        allowed.mkdir()
        error, replay = await run_error(
            get_camera_image, camera_id=4, dest_folder=str(tmp_path), allowed_roots=[allowed]
        )
        assert error["param"] == "dest_folder"
        assert replay.seen == []
        assert os.listdir(tmp_path) == ["allowed"]

    async def test_several_folders_need_dest_folder(self, tmp_path: Path) -> None:
        a, b = tmp_path / "a", tmp_path / "b"
        a.mkdir()
        b.mkdir()
        error, _ = await run_error(get_camera_image, camera_id=4, allowed_roots=[a, b])
        assert error["code"] == "invalid_parameter"
        assert error["param"] == "dest_folder"

        await run(get_camera_image, camera_id=4, dest_folder=str(b), allowed_roots=[a, b])
        assert len(list(b.iterdir())) == 1

    async def test_unknown_camera_is_never_sent(self, tmp_path: Path) -> None:
        error, replay = await run_error(get_camera_image, camera_id=99, allowed_roots=[tmp_path])
        assert error["code"] == "not_found"
        assert replay.calls("Camera", "GetSnapshot") == []
        assert list(tmp_path.iterdir()) == []

    async def test_a_dsm_error_saves_nothing(self, tmp_path: Path) -> None:
        def disabled(replay: Replay) -> None:
            replay.answer({"api": f"{SS}.Camera", "method": "GetSnapshot"}, err(402))

        error, _ = await run_error(
            get_camera_image, camera_id=4, allowed_roots=[tmp_path], setup=disabled
        )
        assert error["code"] == "unavailable"
        assert list(tmp_path.iterdir()) == []

    async def test_a_name_windows_refuses_uses_the_id(self, tmp_path: Path) -> None:
        def renamed(replay: Replay) -> None:
            reply = captured("admin", f"{SS}.Camera.List.v9")
            reply["data"]["cameras"][1]["newName"] = "Front: door"
            replay.answer({"api": f"{SS}.Camera", "method": "List"}, reply)

        await run(get_camera_image, camera_id=4, allowed_roots=[tmp_path], setup=renamed)
        (saved,) = tmp_path.iterdir()
        assert saved.name.startswith("camera-4-")
