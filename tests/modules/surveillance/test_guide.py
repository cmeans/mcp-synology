"""Fields under the guide's own descriptions, the rest marked undocumented (#811).

Against the real NAS's captures: every field a tool doesn't give a line of its own is shown
under the description the Surveillance Station Web API guide gives it for the call that sent
it, or, when the guide doesn't document it, under DSM's name with its value marked.
"""

from __future__ import annotations

from typing import Any

import pytest

from mcp_synology.modules.surveillance import cameras, info
from mcp_synology.modules.surveillance.guide import (
    CAMERA,
    HOME,
    INFO,
    LICENSE,
    UNDOCUMENTED,
)
from mcp_synology.modules.surveillance.helpers import guide_pair, is_secret, value_text
from tests.modules.surveillance.dsm import SS, Replay, captured, flat, run
from tests.modules.surveillance.test_cameras import per_camera


def _lines(text: str) -> dict[str, str]:
    """Each ``label: value`` line, by its label (padding dropped)."""
    out = {}
    for line in text.splitlines():
        label, sep, value = line.strip().partition(": ")
        if sep:
            out[label] = value.strip()
    return out


def _check(data: dict[str, Any], known: set[str], labels: dict[str, str], text: str) -> None:
    lines = _lines(text)
    for key, value in data.items():
        if key in known or is_secret(key):
            continue
        if key in labels:
            assert labels[key] in lines, (key, labels[key])
            assert not lines[labels[key]].endswith(UNDOCUMENTED), key
        else:
            assert lines.get(key) == f"{value_text(value)} {UNDOCUMENTED}", key


@pytest.mark.parametrize("persona", ["admin", "spectator", "noprofile"])
async def test_info_fields(persona: str) -> None:
    text, _ = await run(info.get_surveillance_info, persona=persona)
    _check(captured(persona, f"{SS}.Info.GetInfo.v8")["data"], info._INFO_KNOWN, INFO, text)


@pytest.mark.parametrize("persona", ["admin", "spectator", "noprofile"])
async def test_license_fields_are_one_flat_list_under_the_guides_words(persona: str) -> None:
    text, _ = await run(info.get_surveillance_info, persona=persona)
    data = captured(persona, f"{SS}.License.Load.v1")["data"]
    _check(data, {"license"}, LICENSE, text)
    assert set(data) - {"license"} <= set(LICENSE)  # the guide documents every one
    assert "Number of used license: 2 Number of total license: 2 Number of license key: 1" in (
        flat(text)
    )
    assert "in use of" not in text  # no composed line: nothing says how they add up


async def test_license_items_are_marked() -> None:
    text, _ = await run(info.get_surveillance_info)
    assert "quota: 2 (undocumented)" in text
    assert "key: default" not in text


async def test_home_mode_fields() -> None:
    text, _ = await run(info.get_home_mode)
    _check(captured("admin", f"{SS}.HomeMode.GetInfo.v1")["data"], info._HOME_KNOWN, HOME, text)
    f = flat(text)
    assert "Reason for the last switching of home mode: 1" in f
    assert "Is the setting of streaming profile enabled: off" in f
    assert "Integer string to indicate stream profiles used in home mode: 1,1,1,1,1,1,0" in f
    assert "Last changed: 2026-11-02 17:00:04 UTC (undocumented)" in f
    assert "One-time enable: not set (undocumented)" in f


async def test_camera_fields() -> None:
    text, _ = await run(cameras.get_camera, camera_id=3, setup=per_camera())
    cams = captured("admin", f"{SS}.Camera.List.v9")["data"]["cameras"]
    cam = next(c for c in cams if c["id"] == 3)
    known = cameras._CAMERA_KNOWN | set(cameras.CAMERA_VALUES)
    _check(cam, known, CAMERA, text)
    f = flat(text)
    # Values the guide lists by name.
    assert "Camera audio codec: G711" in f
    assert "Indicating the TV Standard: NTSC" in f
    assert "The bitrate control type: Variable bitrate" in f
    # The eighth live-state value, which the guide doesn't list.
    assert "value 8: 0 (undocumented)" in f
    assert "privilege: 31 (undocumented), live view privilege: yes" in f
    assert "History: 90 (undocumented)" in f
    assert "Region: 1064 of 1200 cells (undocumented)" in f
    assert "Define the keep the camera original setting: yes" in f
    assert "PDParam:" in f and '"triggerMotion": false} (undocumented)' in f


@pytest.mark.parametrize(
    ("persona", "name"),
    [("admin", "admin"), ("spectator", "viewer"), ("noprofile", "no access")],
)
async def test_privilege_by_the_guides_names(persona: str, name: str) -> None:
    text, _ = await run(info.get_surveillance_info, persona=persona)
    assert f"Your privilege: {name}" in flat(text)


class TestGuidePair:
    def test_a_documented_field(self) -> None:
        assert guide_pair("a", 1, {"a": "The a"}) == ("The a", "1")

    def test_an_undocumented_field(self) -> None:
        assert guide_pair("b", True, {"a": "The a"}) == ("b", "yes (undocumented)")

    def test_a_listed_value(self) -> None:
        assert guide_pair("a", 2, {"a": "The a"}, {"a": {2: "two"}}) == ("The a", "two")

    def test_an_unlisted_value_is_shown_as_sent_and_marked(self) -> None:
        assert guide_pair("a", 9, {"a": "The a"}, {"a": {2: "two"}}) == (
            "The a",
            "9 (undocumented)",
        )

    def test_a_listed_value_sent_as_digits(self) -> None:
        assert guide_pair("a", "2", {"a": "The a"}, {"a": {2: "two"}}) == ("The a", "two")

    def test_other_text_isnt_a_listed_value(self) -> None:
        assert guide_pair("a", "²", {"a": "The a"}, {"a": {2: "two"}}) == ("The a", "²")

    def test_a_boolean_isnt_a_listed_value(self) -> None:
        assert guide_pair("a", True, {"a": "The a"}, {"a": {1: "one"}}) == ("The a", "yes")


async def test_a_field_a_newer_version_adds_is_marked() -> None:
    def newer(replay: Replay) -> None:
        reply = captured("admin", f"{SS}.Info.GetInfo.v8")
        reply["data"]["newField"] = 7
        replay.answer({"api": f"{SS}.Info", "method": "GetInfo"}, reply)

    text, _ = await run(info.get_surveillance_info, setup=newer)
    assert "newField: 7 (undocumented)" in flat(text)


async def test_documented_fields_come_first() -> None:
    text, _ = await run(info.get_surveillance_info)
    lines = [line.strip() for line in text.splitlines()]
    first_marked = next(i for i, x in enumerate(lines) if x.endswith(UNDOCUMENTED))
    documented = lines.index(
        "UI path to Surveillance Station:         /webman/3rdparty/SurveillanceStation/"
    )
    assert documented < first_marked
    assert lines[first_marked].startswith("CMSMinVersion:")


async def test_the_stream_line() -> None:
    text, _ = await run(cameras.get_camera, camera_id=3, setup=per_camera())
    assert (
        "Stream: 1280x720, 15 fps (The bitrate control type: Variable bitrate, "
        "The constant bitrate value: 1024, "
        "An integer ranged from 1 to 5 to indicate the quality of the stream: 5)"
    ) in flat(text)


async def test_every_stream_the_guide_documents_gets_a_line() -> None:
    def two(replay: Replay) -> None:
        per_camera()(replay)
        reply = captured("admin", f"{SS}.Camera.List.v9")
        cam = next(c for c in reply["data"]["cameras"] if c["id"] == 3)
        cam["stream2"] = {"resolution": "704x480", "fps": 10, "bitrateCtrl": 2}
        replay.answer({"api": f"{SS}.Camera", "method": "List"}, reply)

    text, _ = await run(cameras.get_camera, camera_id=3, setup=two)
    f = flat(text)
    assert "Stream 2: 704x480, 10 fps (The bitrate control type: Constant bitrate)" in f
    assert "stream2:" not in text


async def test_both_spellings_of_the_license_count_give_one_line() -> None:
    def both(replay: Replay) -> None:
        reply = captured("admin", f"{SS}.Info.GetInfo.v8")
        reply["data"]["licenseNumber"] = 2
        replay.answer({"api": f"{SS}.Info", "method": "GetInfo"}, reply)

    text, _ = await run(info.get_surveillance_info, setup=both)
    assert text.count("The total number of installed licenses") == 1


async def test_an_empty_license_reply() -> None:
    def empty(replay: Replay) -> None:
        replay.answer({"api": f"{SS}.License", "method": "Load"}, {"success": True, "data": {}})

    text, _ = await run(info.get_surveillance_info, setup=empty)
    assert text.rstrip().endswith("Licenses:                                —") or (
        "Licenses: —" in flat(text)
    )
