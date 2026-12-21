"""move_camera (#813) against the real NAS's PTZ captures and the spec's time limits."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

import anyio
import httpx
import pytest

from mcp_synology.core.errors import AuthenticationError
from mcp_synology.modules.surveillance import cutoff, helpers, ptz
from mcp_synology.modules.surveillance.ptz import move_camera
from tests.modules.surveillance.dsm import SS, Replay, captured, err, flat, ok, run, run_error
from tests.virtual_clock import VirtualClock

if TYPE_CHECKING:
    from collections.abc import Callable

    from mcp_synology.core.client import DsmClient

PTZ = f"{SS}.PTZ"
CAM = f"{SS}.Camera"
# Camera 3 (Camera 1) is the D-Link: pan, tilt, Home and one preset (4, Preset 01, position -1,
# type 1). Camera 4 (Camera 2) is fixed.
STAYS = (
    "It stays pointed there, recording that view, until it's moved again; its position can't be "
    "read. Give it a few seconds before get_camera_image."
)
HOME_HINT = "To send it to its Home position: move_camera camera_id=3 action=home."
MOVED_ADVICE = (
    "Check where the camera points with get_camera_image (give it a few seconds) before "
    f"moving it again. {HOME_HINT}"
)


def moves(reply: Any = None) -> Callable[[Replay], None]:
    """Every Move answered with ``reply`` (success by default): the admin's Move v3 isn't
    captured, the Spectator's is."""

    def setup(replay: Replay) -> None:
        replay.answer({"api": PTZ, "method": "Move"}, ok() if reply is None else reply)

    return setup


def capability(**fields: Any) -> Callable[[Replay], None]:
    """Camera 3's captured capability with ``fields`` changed."""
    data = captured(
        "admin", 'SYNO.SurveillanceStation.Camera.GetCapabilityByCamId.v8:{"cameraId": 3}'
    )
    data["data"].update(fields)

    def setup(replay: Replay) -> None:
        replay.answer({"api": CAM, "method": "GetCapabilityByCamId", "cameraId": 3}, data)
        replay.answer({"api": PTZ, "method": "Move"}, ok())

    return setup


def both(*setups: Callable[[Replay], None]) -> Callable[[Replay], None]:
    def setup(replay: Replay) -> None:
        for s in setups:
            s(replay)

    return setup


def slow_move(seconds: float, after: int = 0) -> Callable[..., Any]:
    """A ``raw_call`` for ptz whose Moves past the first ``after`` take ``seconds``."""
    real = helpers.raw_call
    count = {"n": 0}

    async def call(client: DsmClient, short: str, method: str, params: Any = None) -> Any:
        if method == "Move":
            count["n"] += 1
            if count["n"] > after:
                await anyio.sleep(seconds)
        return await real(client, short, method, params)

    return call


class TestMoves:
    async def test_a_step_as_the_spectator(self) -> None:
        """Move v3 left, as the Spectator's capture sent it; the capability is the admin's
        (the Spectator's isn't captured, #815)."""
        text, replay = await run(
            move_camera,
            persona="spectator",
            setup=capability(),
            camera_id=3,
            action="step",
            direction="left",
        )
        assert flat(text) == f"Moved camera 3 (Camera 1) 1 step left. {STAYS} {HOME_HINT}"
        (move,) = replay.calls("PTZ", "Move")
        assert move == {
            "api": PTZ,
            "version": "3",
            "method": "Move",
            "cameraId": "3",
            "direction": "left",
        }

    @pytest.mark.parametrize("direction", ["left", "right", "up", "down"])
    async def test_steps_go_one_request_each(self, direction: str) -> None:
        text, replay = await run(
            move_camera, setup=moves(), camera_id=3, action="step", direction=direction, steps=3
        )
        assert flat(text).startswith(f"Moved camera 3 (Camera 1) 3 steps {direction}. ")
        assert [m["direction"] for m in replay.calls("PTZ", "Move")] == [direction] * 3

    async def test_home(self) -> None:
        text, replay = await run(move_camera, camera_id=3, action="home")
        assert flat(text) == f"Sent camera 3 (Camera 1) to its Home position. {STAYS}"
        (home,) = replay.calls("PTZ", "Home")
        assert home["version"] == "5"
        assert replay.calls("PTZ", "Move") == []

    async def test_home_as_the_spectator(self) -> None:
        text, _ = await run(
            move_camera, persona="spectator", setup=capability(), camera_id=3, action="home"
        )
        assert flat(text).startswith("Sent camera 3 (Camera 1) to its Home position.")

    async def test_a_preset_goes_by_its_position_and_type(self) -> None:
        text, replay = await run(move_camera, camera_id=3, action="preset", preset_id=4)
        assert flat(text) == (
            f"Sent camera 3 (Camera 1) to preset 4 (Preset 01). {STAYS} {HOME_HINT}"
        )
        (go,) = replay.calls("PTZ", "GoPreset")
        assert go == {
            "api": PTZ,
            "version": "5",
            "method": "GoPreset",
            "cameraId": "3",
            "position": "-1",
            "type": "1",
        }

    async def test_no_home_hint_without_a_home_position(self) -> None:
        text, _ = await run(
            move_camera,
            setup=capability(ptzHome=False),
            camera_id=3,
            action="step",
            direction="left",
        )
        assert "action=home" not in text


class TestRefusedBeforeAnyRequest:
    @pytest.mark.parametrize(
        ("kwargs", "param", "says"),
        [
            ({"action": "spin"}, "action", "action must be one of step, home, preset."),
            ({"action": "step"}, "direction", "action=step needs a direction"),
            ({"action": "step", "direction": "north"}, "direction", "left, right, up or down"),
            ({"action": "step", "direction": "left", "steps": 0}, "steps", "steps must be 1–10"),
            ({"action": "step", "direction": "left", "steps": 11}, "steps", "steps must be 1–10"),
            ({"action": "step", "direction": "left", "preset_id": 4}, "preset_id", "isn't used"),
            ({"action": "home", "direction": "left"}, "direction", "isn't used with action=home"),
            ({"action": "home", "steps": 2}, "steps", "isn't used with action=home"),
            ({"action": "home", "preset_id": 4}, "preset_id", "isn't used with action=home"),
            ({"action": "preset"}, "preset_id", "action=preset needs a preset_id"),
            ({"action": "preset", "preset_id": 4, "steps": 1}, "steps", "isn't used"),
        ],
    )
    async def test_arguments(self, kwargs: dict[str, Any], param: str, says: str) -> None:
        error, replay = await run_error(move_camera, camera_id=3, **kwargs)
        assert error["code"] == "invalid_parameter" and error["retryable"] is False
        assert error["param"] == param
        assert says in error["message"]
        assert error["message"].endswith("Nothing was moved.")
        assert replay.seen == []


# A retryable failure says to try once and then stop (the loop of #902).
ONE_MORE_TRY = (
    "Try once more: a new call checks the camera again first. If that fails too, stop, and check "
    "that Surveillance Station is running and answering."
)


class TestChecks:
    @pytest.mark.parametrize(
        ("kwargs", "says"),
        [
            ({"action": "step", "direction": "left"}, "camera 4 (Camera 2) can't pan or tilt."),
            ({"action": "home"}, "camera 4 (Camera 2) has no Home position."),
            ({"action": "preset", "preset_id": 4}, "camera 4 (Camera 2) has no presets."),
        ],
    )
    async def test_a_fixed_camera(self, kwargs: dict[str, Any], says: str) -> None:
        """Camera 4's captured capability: no pan, tilt, Home or presets."""
        error, replay = await run_error(move_camera, camera_id=4, **kwargs)
        assert error["code"] == "not_supported" and error["retryable"] is False
        assert says in error["message"] and error["message"].endswith("Nothing was moved.")
        assert error["suggestion"] == "get_camera shows what this camera can do."
        assert not [q for q in replay.seen if q.get("api") == PTZ]

    @pytest.mark.parametrize(
        ("fields", "direction", "says"),
        [
            ({"ptzTilt": 0}, "up", "can't tilt (up or down)"),
            ({"ptzTilt": 0}, "down", "can't tilt (up or down)"),
            ({"ptzPan": 0}, "left", "can't pan (left or right)"),
            ({"ptzPan": 0}, "right", "can't pan (left or right)"),
        ],
    )
    async def test_a_direction_the_camera_cant_take(
        self, fields: dict[str, Any], direction: str, says: str
    ) -> None:
        error, replay = await run_error(
            move_camera,
            setup=capability(**fields),
            camera_id=3,
            action="step",
            direction=direction,
        )
        assert error["code"] == "not_supported" and error["param"] == "direction"
        assert says in error["message"]
        assert replay.calls("PTZ", "Move") == []

    async def test_the_other_axis_still_moves(self) -> None:
        text, _ = await run(
            move_camera,
            setup=capability(ptzTilt=0),
            camera_id=3,
            action="step",
            direction="right",
        )
        assert flat(text).startswith("Moved camera 3 (Camera 1) 1 step right.")

    async def test_an_unknown_camera(self) -> None:
        error, replay = await run_error(move_camera, camera_id=99, action="home")
        assert error["code"] == "not_found"
        assert error["message"].endswith("Nothing was moved.")
        assert not [q for q in replay.seen if q.get("api") == PTZ]

    async def test_an_unknown_preset(self) -> None:
        error, replay = await run_error(move_camera, camera_id=3, action="preset", preset_id=5)
        assert error["code"] == "not_found" and error["param"] == "preset_id"
        assert error["valid"] == ["4"]
        assert "has no preset 5. Presets: 4 (Preset 01). Nothing was moved." in error["message"]
        assert error["suggestion"] == "Use a preset id get_camera shows."
        assert replay.calls("PTZ", "GoPreset") == []

    async def test_an_unreadable_capability_refuses(self) -> None:
        """Unlike get_camera, which asks anyway: this is a write (spec)."""

        def setup(replay: Replay) -> None:
            replay.answer({"api": CAM, "method": "GetCapabilityByCamId"}, ok({}))

        error, replay = await run_error(move_camera, setup=setup, camera_id=3, action="home")
        assert "PTZ capability couldn't be read" in error["message"]
        assert error["suggestion"].startswith("Check in Surveillance Station that the camera")
        assert error["message"].endswith("Nothing was moved.")
        assert replay.calls("PTZ", "Home") == []

    async def test_a_checks_dsm_error_says_nothing_moved(self) -> None:
        def setup(replay: Replay) -> None:
            replay.answer({"api": PTZ, "method": "ListPreset"}, err(400))

        error, replay = await run_error(
            move_camera, setup=setup, camera_id=3, action="preset", preset_id=4
        )
        assert "(DSM error 400)" in error["message"]
        assert error["message"].endswith("Nothing was moved.")
        assert replay.calls("PTZ", "GoPreset") == []

    async def test_a_preset_without_position_is_refused(self) -> None:
        rows = {"presets": [{"id": 4, "name": "Preset 01", "type": 1}], "total": 1}

        def setup(replay: Replay) -> None:
            replay.answer({"api": PTZ, "method": "ListPreset"}, ok(rows))

        error, replay = await run_error(
            move_camera, setup=setup, camera_id=3, action="preset", preset_id=4
        )
        assert "has no position and type to send" in error["message"]
        assert error["suggestion"].startswith("Use another preset")
        assert replay.calls("PTZ", "GoPreset") == []

    async def test_a_check_with_no_answer_is_retryable(self) -> None:
        def setup(replay: Replay) -> None:
            def drop(_: dict[str, str]) -> Any:
                raise httpx.ReadError("dropped")

            replay.answer({"api": CAM, "method": "GetCapabilityByCamId"}, drop)

        error, replay = await run_error(move_camera, setup=setup, camera_id=3, action="home")
        assert error["code"] == "unavailable" and error["retryable"] is True
        assert (
            "checking camera 3 got no answer (ReadError). Nothing was moved." in (error["message"])
        )
        assert error["suggestion"] == ONE_MORE_TRY
        assert replay.calls("PTZ", "Home") == []

    async def test_the_ptz_api_missing(self) -> None:
        error, replay = await run_error(move_camera, drop=(PTZ,), camera_id=3, action="home")
        assert error["code"] == "api_not_found"
        assert replay.seen == []


class TestFailures:
    async def test_a_dsm_error_at_a_later_step(self, caplog: pytest.LogCaptureFixture) -> None:
        answers = [ok(), err(400)]

        def setup(replay: Replay) -> None:
            replay.answer({"api": PTZ, "method": "Move"}, lambda _: answers.pop(0))

        with caplog.at_level(logging.WARNING):
            error, replay = await run_error(
                move_camera, setup=setup, camera_id=3, action="step", direction="left", steps=3
            )
        assert error["retryable"] is False
        assert flat(error["message"]) == (
            "Move camera failed: DSM reported step 2 of 3 failed (DSM error 400). 1 step left "
            "was made before it, so the camera is left there."
        )
        assert HOME_HINT in error["suggestion"]
        assert len(replay.calls("PTZ", "Move")) == 2
        assert "Move camera failed for camera 3 (Camera 1)" in caplog.text

    async def test_a_dsm_error_at_the_first_step(self) -> None:
        error, _ = await run_error(
            move_camera, setup=moves(err(400)), camera_id=3, action="step", direction="left"
        )
        assert error["message"].endswith("Nothing was moved.")
        assert "may or may not" not in error["message"]

    async def test_a_dsm_error_on_home(self) -> None:
        def setup(replay: Replay) -> None:
            replay.answer({"api": PTZ, "method": "Home"}, err(400))

        error, _ = await run_error(move_camera, setup=setup, camera_id=3, action="home")
        assert (
            "DSM reported the move failed (DSM error 400). Nothing was moved." in (error["message"])
        )

    async def test_a_105_as_every_tool_reports_it(self) -> None:
        """The approved design: refuse_permission's text, with what was done before it."""
        error, _ = await run_error(
            move_camera, setup=moves(err(105)), camera_id=3, action="step", direction="up"
        )
        assert error["code"] == "permission_denied" and error["retryable"] is False
        assert error["message"] == (
            "Move camera failed: this account's Surveillance Station privilege profile doesn't "
            "allow it (DSM error 105). Nothing was moved."
        )
        assert "get_camera_image" not in error["suggestion"]
        assert "privilege profile" in error["suggestion"]

    async def test_a_105_after_a_step_says_where_it_is(self) -> None:
        answers = [ok(), err(105)]

        def setup(replay: Replay) -> None:
            replay.answer({"api": PTZ, "method": "Move"}, lambda _: answers.pop(0))

        error, _ = await run_error(
            move_camera, setup=setup, camera_id=3, action="step", direction="up", steps=2
        )
        assert error["code"] == "permission_denied"
        assert error["message"].endswith(
            "1 step up was made before it, so the camera is left there."
        )
        # The spec's advice once a move was made, not the profile's (QA r1 on #843).
        assert error["suggestion"] == MOVED_ADVICE

    async def test_a_105_whose_wording_read_doesnt_answer(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(cutoff, "REQUEST_CUTOFF", 0.05)

        async def slow(*_: Any) -> None:
            await anyio.sleep(60)

        monkeypatch.setattr(helpers, "refuse_permission", slow)
        clock = VirtualClock(monkeypatch)
        began = clock.now()
        error, _ = await run_error(
            move_camera, setup=moves(err(105)), camera_id=3, action="step", direction="up"
        )
        assert clock.now() - began < 2  # cut off, not the 60 s read (QA r1 on #843)
        assert error["message"] == (
            "Move camera failed: the step got DSM error 105 (permission denied). Nothing was moved."
        )

    async def test_an_http_error_may_have_moved_it(self) -> None:
        """As Move v5's 502 was (spec): sent, so never retryable."""
        error, _ = await run_error(
            move_camera, setup=moves(502), camera_id=3, action="step", direction="left"
        )
        assert error["code"] == "unavailable" and error["retryable"] is False
        assert "the step got HTTP 502" in error["message"]
        assert "It was sent, so it may or may not have moved the camera." in error["message"]
        assert "Nothing was moved" not in error["message"]

    async def test_an_undecodable_reply_at_step_two_says_a_step_was_made(self) -> None:
        """#844: a body that won't decode reached the model as a bare httpx.DecodingError,
        with no word of the step already made."""
        answers: list[Any] = [ok()]

        def answer(_: dict[str, str]) -> Any:
            if answers:
                return answers.pop(0)
            return httpx.Response(
                200,
                stream=httpx.ByteStream(b"not gzip"),
                headers={"content-type": "application/json", "content-encoding": "gzip"},
            )

        def setup(replay: Replay) -> None:
            replay.answer({"api": PTZ, "method": "Move"}, answer)

        error, _ = await run_error(
            move_camera, setup=setup, camera_id=3, action="step", direction="down", steps=2
        )
        assert error["retryable"] is False  # a step was made
        assert error["message"] == (
            "Move camera failed: step 2 of 2 got no DSM reply. It was sent, so it may or may "
            "not have moved the camera. 1 step down was made before it, so the camera is left "
            "there."
        ), error["message"]

    async def test_an_unreachable_nas_at_step_two(self) -> None:
        answers: list[Any] = [ok()]

        def answer(_: dict[str, str]) -> Any:
            if answers:
                return answers.pop(0)
            raise httpx.ConnectError("refused")

        def setup(replay: Replay) -> None:
            replay.answer({"api": PTZ, "method": "Move"}, answer)

        error, _ = await run_error(
            move_camera, setup=setup, camera_id=3, action="step", direction="down", steps=2
        )
        assert error["retryable"] is False  # a step was made
        assert "step 2 of 2 wasn't sent" in error["message"]
        assert "1 step down was made before it" in error["message"]

    async def test_an_unreachable_nas_at_the_first_step_is_retryable(self) -> None:
        def answer(_: dict[str, str]) -> Any:
            raise httpx.ConnectError("refused")

        def setup(replay: Replay) -> None:
            replay.answer({"api": PTZ, "method": "Move"}, answer)

        error, _ = await run_error(
            move_camera, setup=setup, camera_id=3, action="step", direction="left"
        )
        assert error["code"] == "unavailable" and error["retryable"] is True
        assert error["message"].endswith("Nothing was moved.")

    async def test_a_dropped_connection_may_have_moved_it(self) -> None:
        def answer(_: dict[str, str]) -> Any:
            raise httpx.RemoteProtocolError("dropped")

        def setup(replay: Replay) -> None:
            replay.answer({"api": PTZ, "method": "Home"}, answer)

        error, _ = await run_error(move_camera, setup=setup, camera_id=3, action="home")
        assert error["retryable"] is False
        assert "the move got no answer (RemoteProtocolError)" in error["message"]
        assert "may or may not have moved" in error["message"]


def _relogin(login: Callable[[], Any]) -> Callable[..., Any]:
    async def call(client: DsmClient, **kwargs: Any) -> str:
        client.set_re_auth_callback(login)
        return await move_camera(client, **kwargs)

    return call


class TestSessions:
    async def test_a_failed_relogin_is_the_logins_failure(self) -> None:
        async def login() -> None:
            raise AuthenticationError("refused", code=400)

        error, _ = await run_error(
            _relogin(login), setup=moves(err(119)), camera_id=3, action="step", direction="left"
        )
        assert (
            "the step wasn't sent: the session expired, and logging in again failed"
            in (error["message"])
        )
        assert error["message"].endswith("Nothing was moved.")

    async def test_a_relogin_after_a_step_isnt_retryable(self) -> None:
        answers = [ok(), err(119)]

        async def login() -> None:
            raise httpx.ConnectError("refused")

        def setup(replay: Replay) -> None:
            replay.answer({"api": PTZ, "method": "Move"}, lambda _: answers.pop(0))

        error, _ = await run_error(
            _relogin(login), setup=setup, camera_id=3, action="step", direction="left", steps=2
        )
        assert error["code"] == "unavailable" and error["retryable"] is False
        assert "(ConnectError)" in error["message"]
        assert "1 step left was made before it" in error["message"]


class TestTimeLimits:
    def test_the_limits(self) -> None:
        """No move starts after 40 s, each is cut off at 15 s, and a 105's wording read gets
        only what's left of 55 s (spec)."""
        assert (ptz.DEADLINE, cutoff.REQUEST_CUTOFF, ptz.CALL_LIMIT) == (40.0, 15.0, 55.0)

    @pytest.mark.parametrize(
        ("kwargs", "what"),
        [
            ({"action": "step", "direction": "up"}, "the step"),
            ({"action": "home"}, "the move"),
            ({"action": "preset", "preset_id": 4}, "the move"),
        ],
    )
    async def test_a_105_past_the_calls_55_s_reads_nothing(
        self, monkeypatch: pytest.MonkeyPatch, kwargs: dict[str, Any], what: str
    ) -> None:
        """QA r1 on #843: a move started near 40 s and cut off at 55 s would have had another
        15 s for refuse_permission's Info GetInfo, ending near 70 s."""
        ticks = iter([0.0, 0.0])  # the call's start, then the move's
        monkeypatch.setattr(ptz, "_clock", lambda: next(ticks, 55.0))
        read: list[object] = []

        async def refuse(*args: Any) -> None:
            read.append(args)

        monkeypatch.setattr(helpers, "refuse_permission", refuse)

        def setup(replay: Replay) -> None:
            for method in ("Move", "Home", "GoPreset"):
                replay.answer({"api": PTZ, "method": method}, err(105))

        error, _ = await run_error(move_camera, setup=setup, camera_id=3, **kwargs)
        assert read == []
        assert error["code"] == "permission_denied"
        assert error["message"] == (
            f"Move camera failed: {what} got DSM error 105 (permission denied). Nothing was moved."
        )

    async def test_a_step_is_cut_off(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        monkeypatch.setattr(cutoff, "REQUEST_CUTOFF", 0.05)
        monkeypatch.setattr(helpers, "raw_call", slow_move(5))
        with caplog.at_level(logging.WARNING):
            error, _ = await run_error(
                move_camera, setup=moves(), camera_id=3, action="step", direction="left"
            )
        assert error["code"] == "timeout" and error["retryable"] is False
        assert "the step got no answer in 0 s" in error["message"]
        assert "may or may not have moved the camera" in error["message"]
        assert "camera 3 (Camera 1)" in caplog.text

    async def test_the_deadline_ends_the_steps_with_a_reply(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        monkeypatch.setattr(ptz, "DEADLINE", 0.3)
        monkeypatch.setattr(helpers, "raw_call", slow_move(0.2))
        with caplog.at_level(logging.WARNING):
            text, replay = await run(
                move_camera, setup=moves(), camera_id=3, action="step", direction="up", steps=10
            )
        made = len(replay.calls("PTZ", "Move"))
        assert 1 <= made < 10
        assert flat(text).startswith(
            f"Moved camera 3 (Camera 1) {made} step{'' if made == 1 else 's'} up of the 10 "
            f"asked for: the call's 0 s ran out, so steps {made + 1}–10 weren't sent. {STAYS}"
        )
        assert "deadline passed after" in caplog.text

    async def test_checks_past_the_deadline_move_nothing(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        monkeypatch.setattr(ptz, "DEADLINE", 0.1)
        real = helpers.raw_call

        async def slow(client: DsmClient, short: str, method: str, params: Any = None) -> Any:
            if method == "GetCapabilityByCamId":
                await anyio.sleep(5)
            return await real(client, short, method, params)

        monkeypatch.setattr(helpers, "raw_call", slow)
        clock = VirtualClock(monkeypatch)
        began = clock.now()
        with caplog.at_level(logging.WARNING):
            error, replay = await run_error(move_camera, camera_id=3, action="home")
        assert "checking camera 3 (the camera, its PTZ capability and presets)" in caplog.text
        # Cut off at the deadline, not after the slow check answered (mutation check).
        assert clock.now() - began < 2
        assert error["code"] == "timeout" and error["retryable"] is True
        assert "checking camera 3 took over 0 s. Nothing was moved." in error["message"]
        assert error["suggestion"] == ONE_MORE_TRY
        assert replay.calls("PTZ", "Home") == []


class TestRemainingPaths:
    async def test_a_relogin_cut_off_wasnt_sent(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(cutoff, "REQUEST_CUTOFF", 0.05)

        async def login() -> None:
            await anyio.sleep(5)

        error, _ = await run_error(
            _relogin(login), setup=moves(err(119)), camera_id=3, action="step", direction="left"
        )
        assert error["code"] == "timeout" and error["retryable"] is True
        assert (
            "the step wasn't sent: the session expired and logging in again took over"
            in (error["message"])
        )
        assert error["message"].endswith("Nothing was moved.")
        assert error["suggestion"] == ONE_MORE_TRY

    async def test_an_unexpected_login_error_is_raised_as_it_is(self) -> None:
        async def login() -> None:
            raise RuntimeError("keyring broke")

        with pytest.raises(RuntimeError, match="keyring broke"):
            await run(
                _relogin(login), setup=moves(err(119)), camera_id=3, action="step", direction="up"
            )

    async def test_an_unexpected_error_is_raised_as_it_is(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        real = helpers.raw_call
        sent: list[str] = []

        async def broken(client: Any, short: str, method: str, params: Any = None) -> Any:
            if method != "Home":  # the camera check before the move goes through
                return await real(client, short, method, params)
            sent.append(method)
            raise ValueError("bad reply")

        monkeypatch.setattr(helpers, "raw_call", broken)
        with pytest.raises(ValueError, match="bad reply"):
            await run(move_camera, camera_id=3, action="home")
        assert sent == ["Home"]

    @pytest.mark.parametrize("action", ["home", "step"])
    async def test_the_deadline_passing_before_the_first_move(
        self, monkeypatch: pytest.MonkeyPatch, action: str
    ) -> None:
        """The checks end inside the deadline but past it by the time the move would start."""
        ticks = iter([0.0])
        monkeypatch.setattr(ptz, "_clock", lambda: next(ticks, 100.0))
        kwargs = {"direction": "left"} if action == "step" else {}
        error, replay = await run_error(move_camera, camera_id=3, action=action, **kwargs)
        assert error["code"] == "timeout" and error["retryable"] is True
        assert "took the call's 40 s. Nothing was moved." in error["message"]
        assert error["suggestion"] == ONE_MORE_TRY
        assert not [q for q in replay.seen if q.get("method") in ("Move", "Home")]


class TestPreQaRound1:
    """Pre-QA r1 on #813."""

    async def test_a_last_unsent_step_is_named_alone(self, monkeypatch: pytest.MonkeyPatch) -> None:
        ticks = iter([0.0] * 10)  # the deadline is read once, then before each of 10 steps
        monkeypatch.setattr(ptz, "_clock", lambda: next(ticks, 100.0))
        text, replay = await run(
            move_camera, setup=moves(), camera_id=3, action="step", direction="left", steps=10
        )
        assert len(replay.calls("PTZ", "Move")) == 9
        assert "9 steps left of the 10 asked for: the call's 40 s ran out, so step 10 " in text
        assert "wasn't sent." in flat(text)

    @pytest.mark.parametrize(
        ("action", "kwargs", "fields"),
        [
            ("step", {"direction": "left"}, {"ptzPan": None, "ptzTilt": None}),
            ("step", {"direction": "up"}, {"ptzTilt": None}),
            ("home", {}, {"ptzHome": None}),
            ("preset", {"preset_id": 4}, {"ptzPresetNumber": None}),
        ],
    )
    async def test_a_missing_capability_field_isnt_cant(
        self, action: str, kwargs: dict[str, Any], fields: dict[str, Any]
    ) -> None:
        data = captured(
            "admin", 'SYNO.SurveillanceStation.Camera.GetCapabilityByCamId.v8:{"cameraId": 3}'
        )
        for key in fields:
            del data["data"][key]

        def setup(replay: Replay) -> None:
            replay.answer({"api": CAM, "method": "GetCapabilityByCamId", "cameraId": 3}, data)

        error, replay = await run_error(
            move_camera, setup=setup, camera_id=3, action=action, **kwargs
        )
        assert error["code"] == "unavailable"
        assert "PTZ capability couldn't be read" in error["message"]
        assert not [q for q in replay.seen if q.get("api") == PTZ]

    async def test_the_ptz_api_missing_says_nothing_moved(self) -> None:
        error, _ = await run_error(move_camera, drop=(PTZ,), camera_id=3, action="home")
        assert error["message"].endswith("Nothing was moved.")

    NAME = "pw=hunter2 http://bob:sekrit@cam.local/x?token=abc"

    def _named(self) -> Callable[[Replay], None]:
        rows = {
            "presets": [{"id": 4, "name": self.NAME, "position": -1, "type": 1}],
            "total": 1,
        }

        def setup(replay: Replay) -> None:
            replay.answer({"api": PTZ, "method": "ListPreset"}, ok(rows))

        return setup

    async def test_a_preset_name_is_masked_in_an_error(self) -> None:
        error, _ = await run_error(
            move_camera, setup=self._named(), camera_id=3, action="preset", preset_id=5
        )
        assert "hunter2" not in error["message"] and "sekrit" not in error["message"]
        assert error["message"].endswith("Nothing was moved.")

    async def test_a_preset_name_doesnt_swallow_the_reply(self) -> None:
        text, _ = await run(
            move_camera, setup=self._named(), camera_id=3, action="preset", preset_id=4
        )
        assert "hunter2" not in text and "sekrit" not in text
        assert STAYS in flat(text) and HOME_HINT in flat(text)


class TestSuccessLog:
    """A move that worked is logged at DEBUG by IDs only, never by name (CodeQL on #843)."""

    @pytest.mark.parametrize(
        ("kwargs", "logged"),
        [
            ({"action": "home"}, "Move camera: sent camera 3 home"),
            ({"action": "preset", "preset_id": 4}, "Move camera: sent camera 3 preset 4"),
            (
                {"action": "step", "direction": "left", "steps": 2},
                "Move camera: moved camera 3 2 step(s) left",
            ),
        ],
    )
    async def test_ids_only(
        self, caplog: pytest.LogCaptureFixture, kwargs: dict[str, Any], logged: str
    ) -> None:
        with caplog.at_level(logging.DEBUG, logger=ptz.__name__):
            await run(move_camera, setup=moves(), camera_id=3, **kwargs)
        lines = [r.getMessage() for r in caplog.records if r.name == ptz.__name__]
        assert logged in lines
        assert not [ln for ln in lines if "Camera 1" in ln or "Preset 01" in ln]


class TestQaRound1:
    """QA r1 on #843."""

    async def test_a_160_gets_its_own_advice(self) -> None:
        """160 is DSM's application privilege, never the profile's lens control."""
        error, _ = await run_error(
            move_camera, setup=moves(err(160)), camera_id=3, action="step", direction="up"
        )
        assert error["code"] == "permission_denied" and error["retryable"] is False
        assert "Application Privileges" in error["suggestion"]
        assert "lens" not in json_text(error)
        assert error["message"].endswith("Nothing was moved.")

    @pytest.mark.parametrize("field", ["position", "type"])
    async def test_a_boolean_isnt_a_preset_position(self, field: str) -> None:
        row = {"id": 4, "name": "Preset 01", "position": -1, "type": 1, field: True}

        def setup(replay: Replay) -> None:
            replay.answer({"api": PTZ, "method": "ListPreset"}, ok({"presets": [row], "total": 1}))

        error, replay = await run_error(
            move_camera, setup=setup, camera_id=3, action="preset", preset_id=4
        )
        assert error["code"] == "unavailable"
        assert "has no position and type to send" in error["message"]
        assert error["suggestion"].startswith("Use another preset")
        assert not replay.calls("PTZ", "GoPreset")

    @pytest.mark.parametrize("number", ["1", True, 1.0, -1])
    async def test_an_odd_preset_number_is_unreadable(self, number: object) -> None:
        error, replay = await run_error(
            move_camera,
            setup=capability(ptzPresetNumber=number),
            camera_id=3,
            action="preset",
            preset_id=4,
        )
        assert error["code"] == "unavailable"
        assert "PTZ capability couldn't be read" in error["message"]
        assert not [q for q in replay.seen if q.get("api") == PTZ]

    @pytest.mark.parametrize("steps", [True, False])
    async def test_a_boolean_count_called_directly(self, steps: bool) -> None:
        """The MCP layer refuses it first (WholeCount); the handler does too."""
        error, replay = await run_error(
            move_camera, camera_id=3, action="step", direction="left", steps=steps
        )
        assert error["code"] == "invalid_parameter"
        assert not [q for q in replay.seen if q.get("api") == PTZ]


def json_text(error: dict[str, Any]) -> str:
    return " ".join(str(v) for v in error.values())


class TestPreQaRound3:
    """Pre-QA r3 on #843."""

    async def test_a_failed_relogin_keeps_its_advice(self) -> None:
        """As export.py keeps it: the login's own suggestion (store credentials, ...)."""

        async def login() -> None:
            raise AuthenticationError("refused", code=400, suggestion="CHECK-CREDENTIALS")

        error, _ = await run_error(
            _relogin(login), setup=moves(err(119)), camera_id=3, action="step", direction="left"
        )
        assert error["code"] == "auth_failed"
        assert error["suggestion"] == "CHECK-CREDENTIALS"
        assert error["message"].endswith("Nothing was moved.")
