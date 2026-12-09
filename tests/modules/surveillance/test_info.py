"""get_surveillance_info and get_home_mode against the real NAS's captures (#238)."""

from __future__ import annotations

from typing import Any

import pytest

from mcp_synology.core.errors import SynologyError, error_from_code
from mcp_synology.core.surveillance_errors import SURVEILLANCE_ERROR_CODES, SurveillanceError
from mcp_synology.modules.surveillance.helpers import (
    HOME_TYPES,
    HOME_WHOLE_WEEK,
    RECORD_TYPES,
    schedule_lines,
    schedule_pairs,
)
from mcp_synology.modules.surveillance.info import get_home_mode, get_surveillance_info
from tests.modules.surveillance.dsm import SS, Replay, captured, err, flat, run, run_error


class TestSurveillanceInfo:
    async def test_administrator(self) -> None:
        text, replay = await run(get_surveillance_info)
        assert text.startswith("Surveillance Station 9.3.0-12143")
        f = flat(text)
        assert "Cameras: 2 added, up to 40 on this NAS" in f
        assert "Number of used license: 2 Number of total license: 2 Number of license key: 1" in f
        assert "Your privilege: admin " in f
        assert "Model: DS1618+" in f
        assert "privilege profile" not in f
        # License Load at v1: v2 answers 103 (verified).
        assert [q["version"] for q in replay.calls("License", "Load")] == ["1"]

    async def test_spectator(self) -> None:
        text, _ = await run(get_surveillance_info, persona="spectator")
        assert "Your privilege: viewer " in flat(text)

    async def test_each_level_says_what_it_allows(self) -> None:
        """#859: "viewer" alone was read as "no camera control", wrong for a Spectator."""
        admin, _ = await run(get_surveillance_info)
        a = flat(admin)
        assert "On the NAS, it allows: seeing every camera and recording, and the snapshot" in a
        assert "moving pan/tilt cameras" in a
        viewer, _ = await run(get_surveillance_info, persona="spectator")
        f = flat(viewer)
        assert "On the NAS, it allows: seeing the cameras and recordings its profile shows" in f
        assert "saving pictures, and video where the profile allows downloads" in f
        assert "moving a pan/tilt camera where the profile gives it lens control" in f
        # Nothing claimed beyond the captures (pre-QA r1): snapshots and logs aren't "every",
        # and what a profile without a right gets isn't known.
        for claimed in (a, f):
            assert "every snapshot" not in claimed and "every log" not in claimed
        assert "a refusal, or a list that leaves things out" in f
        # Right after the privilege line, so the two read together.
        lines = [line.strip() for line in viewer.splitlines()]
        at = next(i for i, line in enumerate(lines) if line.startswith("Your privilege:"))
        assert lines[at + 1].startswith("On the NAS, it allows:")

    async def test_no_profile_gets_the_advice(self) -> None:
        text, _ = await run(get_surveillance_info, persona="noprofile")
        assert "Your privilege: no access" in flat(text)
        assert "it allows:" not in text
        assert text.rstrip().endswith("Privilege profile.")

    @pytest.mark.parametrize("level", [2, 0xFF, 8, "4", True, False, 0.0, [1]])
    async def test_a_level_not_captured_claims_nothing(self, level: object) -> None:
        """Manager (2) and all (0xFF) aren't captured: the reply doesn't guess. True isn't
        admin's 1, and an unhashable value doesn't crash the lookup."""

        def with_level(replay: Replay) -> None:
            reply = captured("admin", f"{SS}.Info.GetInfo.v8")
            reply["data"]["userPriv"] = level
            replay.answer({"api": f"{SS}.Info", "method": "GetInfo"}, reply)

        text, _ = await run(get_surveillance_info, setup=with_level)
        assert "it allows: not checked on a NAS for this level, so not known" in flat(text)
        assert "pan/tilt" not in text
        # Only a whole-number 0 is no profile (pre-QA r2: False and 0.0 got both lines).
        assert "Privilege profile." not in text

    @pytest.mark.parametrize("level", [None, ""])
    async def test_no_level_sent_gets_no_line(self, level: object) -> None:
        """A reply without userPriv, or an empty one, shows "—": no line about a level it
        doesn't show (pre-QA r3: "" got one)."""

        def without_level(replay: Replay) -> None:
            reply = captured("admin", f"{SS}.Info.GetInfo.v8")
            if level is None:
                del reply["data"]["userPriv"]
            else:
                reply["data"]["userPriv"] = level
            replay.answer({"api": f"{SS}.Info", "method": "GetInfo"}, reply)

        text, _ = await run(get_surveillance_info, setup=without_level)
        assert "Your privilege: —" in flat(text)
        assert "it allows:" not in text

    async def test_license_keys_are_never_shown(self) -> None:
        def with_key(replay: Replay) -> None:
            reply = captured("admin", f"{SS}.License.Load.v1")
            for lic in reply["data"]["license"]:
                lic["key"] = "SECRETKEY-0000"
            replay.answer({"api": f"{SS}.License", "method": "Load"}, reply)

        text, _ = await run(get_surveillance_info, setup=with_key)
        assert "SECRETKEY" not in text

    async def test_credentials_in_licenses_and_phones_are_never_shown(self) -> None:
        """pre-QA r1 (PR B): a license's token and a Home Mode phone's were shown."""

        def with_secrets(replay: Replay) -> None:
            lic = captured("admin", f"{SS}.License.Load.v1")
            for entry in lic["data"]["license"]:
                entry["apiToken"] = "hunter2-license"
            replay.answer({"api": f"{SS}.License", "method": "Load"}, lic)
            home = captured("admin", f"{SS}.HomeMode.GetInfo.v1")
            home["data"]["geo_mobiles"] = [{"name": "Device 01", "token": "hunter2-phone"}]
            replay.answer({"api": f"{SS}.HomeMode", "method": "GetInfo"}, home)

        text, _ = await run(get_surveillance_info, setup=with_secrets)
        assert "hunter2" not in text
        text, _ = await run(get_home_mode, setup=with_secrets)
        assert "hunter2" not in text
        assert "Device 01" in text

    async def test_license_error_is_a_note(self) -> None:
        def deny(replay: Replay) -> None:
            replay.answer({"api": f"{SS}.License", "method": "Load"}, err(105))

        text, _ = await run(get_surveillance_info, setup=deny)
        body, notes = text.split("Not shown:")
        assert "Licenses:" not in body
        assert "Licenses: this account's privilege profile doesn't allow it" in notes

    async def test_not_installed(self) -> None:
        error, replay = await run_error(get_surveillance_info, drop=(f"{SS}.Info",))
        assert error["code"] == "api_not_found"
        assert "isn't installed" in error["message"]
        assert replay.seen == []


class TestHomeMode:
    async def test_real_nas(self) -> None:
        text, _ = await run(get_home_mode)
        f = flat(text)
        assert "Home Mode: on" in f
        assert "Reason for the last switching of home mode: 1" in f
        assert (
            "Is the home mode schedule switching enabled: on "
            "Home mode switching schedule: no times set "
            "Next time to switch home mode by schedule: none"
        ) in f
        assert "One-time enable: not set" in f
        assert "Own recording schedule: on Plan: continuous, all week" in f
        # Unset location and network read as unset, never 0°, 0° or an empty name.
        assert "Home location: not set" in f
        assert "Wi-Fi network: not set" in f
        assert "Geofence radius: 100 m" in f
        assert "Last changed: 2026-11-02 17:00:04 UTC" in f

    async def test_a_location_is_shown(self) -> None:
        def located(replay: Replay) -> None:
            reply = captured("admin", f"{SS}.HomeMode.GetInfo.v1")
            reply["data"].update(geo_lat=41.5, geo_lng=-87.25, wifi_ssid="SSID01")
            replay.answer({"api": f"{SS}.HomeMode", "method": "GetInfo"}, reply)

        text, _ = await run(get_home_mode, setup=located)
        f = flat(text)
        assert "41.5" in f and "-87.25" in f
        assert "Wi-Fi network: SSID01" in f


class TestSchedules:
    def test_one_plan_all_week(self) -> None:
        assert schedule_lines("2" * 336, {"2": "motion detection"}) == [
            "motion detection, all week"
        ]

    def test_home_plan_with_no_times_set(self) -> None:
        """An all-0 Home Mode plan has no switching times, not Home Mode off all week (ss2):
        only that whole-week line changes."""
        assert schedule_lines("0" * 336, HOME_TYPES, HOME_WHOLE_WEEK) == ["no times set"]
        assert schedule_lines("1" * 336, HOME_TYPES, HOME_WHOLE_WEEK) == ["on, all week"]
        lines = schedule_lines("0" * 16 + "1" * 320, HOME_TYPES, HOME_WHOLE_WEEK)
        assert lines[0] == "Sun: 00:00–08:00 off, 08:00–24:00 on"
        # The recording plan keeps its own whole-week wording.
        assert schedule_lines("0" * 336, RECORD_TYPES) == ["no recording, all week"]

    async def test_home_plan_with_times_set(self) -> None:
        def planned(replay: Replay) -> None:
            reply = captured("admin", f"{SS}.HomeMode.GetInfo.v1")
            reply["data"].update(mode_schedule="1" * 48 + "0" * 48 * 6)
            replay.answer({"api": f"{SS}.HomeMode", "method": "GetInfo"}, reply)

        text, _ = await run(get_home_mode, setup=planned)
        f = flat(text)
        assert "Home mode switching schedule: by day" in f
        assert "Sun: 00:00–24:00 on" in f
        assert "Mon: 00:00–24:00 off" in f
        assert "no times set" not in f

    def test_by_day(self) -> None:
        day = "0" * 16 + "1" * 32
        plan = day + "1" * 48 * 6
        pairs = schedule_pairs("Plan", plan, {"0": "none", "1": "continuous"})
        assert pairs[0] == ("Plan", "by day")
        assert pairs[1] == ("  Sun", "00:00–08:00 none, 08:00–24:00 continuous")
        assert pairs[2] == ("  Mon", "00:00–24:00 continuous")
        assert len(pairs) == 8

    @pytest.mark.parametrize("plan", ["", "1" * 335, None])
    def test_unreadable(self, plan: Any) -> None:
        (line,) = schedule_lines(plan, {"1": "continuous"})
        assert line.startswith("unreadable")

    def test_an_unknown_type_is_shown_by_number(self) -> None:
        """A type a newer Surveillance Station adds doesn't hide the plan (pre-QA r7)."""
        assert schedule_lines("9" * 336, {"1": "continuous"}) == ["type 9, all week"]
        lines = schedule_lines("9" * 16 + "1" * 320, {"1": "continuous"})
        assert lines[0] == "Sun: 00:00–08:00 type 9, 08:00–24:00 continuous"


class TestErrorDispatch:
    @pytest.mark.parametrize("code", sorted(SURVEILLANCE_ERROR_CODES))
    def test_surveillance_codes(self, code: int) -> None:
        e = error_from_code(code, f"{SS}.Camera")
        assert isinstance(e, SurveillanceError)
        assert e.code == code
        assert e.error_code == SURVEILLANCE_ERROR_CODES[code][0]
        assert e.suggestion

    def test_each_code_maps_to_its_error(self) -> None:
        """The table pinned by value (pre-QA r4: 401's mapping could change unnoticed)."""
        assert {c: v[0].value for c, v in SURVEILLANCE_ERROR_CODES.items()} == {
            160: "permission_denied",  # no DSM application privilege (#810)
            400: "dsm_error",
            401: "invalid_parameter",
            402: "unavailable",
            405: "unavailable",
            407: "unavailable",
            412: "unavailable",
            413: "unavailable",
            414: "not_found",
            418: "not_found",
        }

    def test_other_apis_keep_their_mapping(self) -> None:
        assert not isinstance(error_from_code(401, "SYNO.FileStation.List"), SurveillanceError)

    def test_common_codes_stay_common(self) -> None:
        e = error_from_code(105, f"{SS}.Camera")
        assert isinstance(e, SynologyError)
        assert not isinstance(e, SurveillanceError)
