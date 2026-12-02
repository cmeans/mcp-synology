"""Tests for scripts/scrub_nas_capture.py, and a guard on every real-NAS fixture (#428).

The sample data below is invented; never paste values from a real capture here.
"""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

if TYPE_CHECKING:
    from types import ModuleType

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "scrub_nas_capture.py"
# Fixtures captured on the maintainer's own NAS are named *-realnas.json and found by glob.
REAL_NAS_FIXTURES = sorted(ROOT.glob("tests/**/*-realnas.json"))
# Real-NAS fixtures from before the scrubber, reviewed by hand; #430 brings them under it.
LEGACY_REAL_NAS = {
    "tests/modules/system/fixtures/ds1618-7.1.1-admin.json",
    "tests/modules/photos/fixtures/dsm-7.1.1-photos-1.3.4-people.json",
}
# A real Synology model name (DS1618+, DS220j, RS1221RP+, FS2500, ...); vdsm reports VirtualDSM.
SYNOLOGY_MODEL = re.compile(
    r"\b(?:DS|RS|FS|SA|HD|UC|DVA|NVR)\d{3,4}(?:j|play|slim|value|II|xs|RP)?\+?(?![\w+])",
    re.IGNORECASE,
)

HOST = "Gizmo"
UUID_A = "aaaaaaaa-1111-4222-8333-444444444444"
UUID_B = "bbbbbbbb-1111-4222-8333-444444444444"
LVM = "AbCdEf-1234-5678-9abc-DEFg-hijk-LmNoPq"


@pytest.fixture(scope="module")
def sc() -> ModuleType:
    spec = importlib.util.spec_from_file_location("scrub_nas_capture", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["scrub_nas_capture"] = module
    spec.loader.exec_module(module)
    return module


def _raw() -> dict[str, Any]:
    shares = [
        {"name": "Holiday Videos", "desc": "Trips 2019-2024", "uuid": UUID_A},
        {"name": "homes", "desc": "", "uuid": UUID_B},
        {"name": "usbshare1", "desc": "Acme Storage Corp.", "uuid": UUID_B},
    ]
    return {
        "admin:SYNO.Core.Share.list.v1": {
            "request": {"api": "SYNO.Core.Share", "method": "list", "version": 1},
            "reply": {"success": True, "data": {"shares": shares}},
        },
        'admin:SYNO.Core.Share.Snapshot.list.v2:{"name": "\\"Holiday Videos\\""}': {
            "request": {"api": "SYNO.Core.Share.Snapshot", "name": '"Holiday Videos"'},
            "reply": {"success": True, "data": {"snapshots": [], "total": 0}},
        },
        "admin:SYNO.Core.System.SystemHealth.get.v1": {
            "request": {"api": "SYNO.Core.System.SystemHealth"},
            "reply": {
                "success": True,
                "data": {"hostname": HOST, "ip": "10.1.2.3", "tailscale": "100.101.102.103"},
            },
        },
        "admin:SYNO.Core.ExternalDevice.Storage.USB.list.v1": {
            "request": {"api": "SYNO.Core.ExternalDevice.Storage.USB"},
            "reply": {
                "success": True,
                "data": {
                    "devices": [{"producer": "Acme Storage Corp.", "share_name": "usbshare1"}]
                },
            },
        },
        "admin:SYNO.Storage.CGI.Storage.load_info.v1": {
            "request": {"api": "SYNO.Storage.CGI.Storage"},
            "reply": {
                "success": True,
                "data": {
                    "disks": [{"serial": "ZZ99XX11", "ui_serial": "ZZ99XX11"}],
                    "env": {"unique_key": "abc123def0", "macs": ["00:11:22:33:44:55"]},
                    "volumes": [{"uuid": LVM, "path": "/volume1/Holiday Videos/clips"}],
                    "note": f"{HOST} - VM Storage 1; gizmos are not {HOST.lower()}s",
                },
            },
        },
    }


def test_scrub_replaces_everything_identifying(sc: ModuleType) -> None:
    raw = _raw()
    out = sc.scrub(raw)
    text = json.dumps(out)
    for real in (
        "Holiday Videos",
        "Trips 2019-2024",
        HOST,
        "ZZ99XX11",
        "abc123def0",
        "10.1.2.3",
        "100.101",
    ):
        assert real not in text, real
    for real in (UUID_A, UUID_B, LVM, '"homes"', '"usbshare1"'):
        assert real not in text, real
    assert sc.check(out, sc.raw_names(raw)) == []


def test_scrub_uses_one_fake_per_value_in_keys_values_and_paths(sc: ModuleType) -> None:
    out = sc.scrub(_raw())
    names = [s["name"] for s in out["admin:SYNO.Core.Share.list.v1"]["reply"]["data"]["shares"]]
    assert names == ["share01", "share02", "share03"]  # sorted: "Holiday Videos", "homes", ...
    label = 'admin:SYNO.Core.Share.Snapshot.list.v2:{"name": "\\"share01\\""}'
    assert out[label]["request"]["name"] == '"share01"'
    data = out["admin:SYNO.Storage.CGI.Storage.load_info.v1"]["reply"]["data"]
    assert data["disks"][0]["serial"] == data["disks"][0]["ui_serial"] == "FAKE0001"
    assert data["env"]["unique_key"].startswith("FAKE")
    assert data["volumes"][0]["path"] == "/volume1/share01/clips"
    # The hostname as a word only: "gizmos" isn't the host.
    assert data["note"] == "NAS01 - VM Storage 1; gizmos are not gizmos"
    assert data["env"]["macs"] == ["FAKE0000000000003"]
    health = out["admin:SYNO.Core.System.SystemHealth.get.v1"]["reply"]["data"]
    assert health == {"hostname": "NAS01", "ip": "192.0.2.10", "tailscale": "192.0.2.11"}


def test_a_description_copied_from_another_field_leaves_that_field(sc: ModuleType) -> None:
    raw = _raw()
    out = sc.scrub(raw)
    usb = out["admin:SYNO.Core.ExternalDevice.Storage.USB.list.v1"]["reply"]["data"]["devices"][0]
    assert usb == {"producer": "Acme Storage Corp.", "share_name": "share03"}
    shares = out["admin:SYNO.Core.Share.list.v1"]["reply"]["data"]["shares"]
    assert [s["desc"] for s in shares] == ["Description 02", "", "Description 01"]
    assert "Acme Storage Corp." not in sc.raw_names(raw)


def test_check_reports_what_still_looks_real(sc: ModuleType) -> None:
    raw = _raw()
    problems = sc.check(raw, sc.raw_names(raw))
    assert f"UUID {UUID_A}" in problems
    assert f"LVM UUID {LVM}" in problems
    assert "private IP 10.1.2.3" in problems
    assert "private IP 100.101.102.103" in problems
    assert "identifier serial=ZZ99XX11" in problems
    assert "identifier unique_key=abc123def0" in problems
    assert "share Holiday Videos" in problems
    assert "share usbshare1" in problems  # the USB entry's share_name
    assert "share description of Holiday Videos" in problems
    assert any(p.startswith("share in admin:SYNO.Core.Share.Snapshot.list.v2:") for p in problems)
    assert f"hostname {HOST}" in problems
    assert "real value left: Trips 2019-2024" in problems


def _ss(api: str, method: str, data: dict[str, Any]) -> dict[str, Any]:
    return {
        "request": {"api": f"SYNO.SurveillanceStation.{api}", "method": method},
        "reply": {"success": True, "data": data},
    }


def _ss_raw() -> dict[str, Any]:
    """An invented Surveillance Station capture (#238): two cameras, a log, Home Mode."""
    cameras = [
        {"id": 7, "newName": "Back Porch", "userName": "camlogin", "ip": "10.9.8.7",
         "mac": "AA:BB:CC:DD:EE:FF", "camPath": "cnRzcDovL3U6cEBoL3M="},
        {"id": 2, "newName": "Garage", "userName": "admin", "ip": "10.9.8.6", "camPath": ""},
    ]  # fmt: skip
    recording = {
        "camera_name": "Back Porch",
        "folder": "/volume1/surveillance/Back Porch",
        "filePath": "20261201PM/Back Porch-20261201-221759-1796185079688-7.mp4",
        "archived_folder": "Garage",
    }
    return {
        "admin:SYNO.SurveillanceStation.Info.GetInfo.v8": _ss(
            "Info", "GetInfo", {"hostname": HOST, "serial": "1234ABC567", "cameraNumber": 2}
        ),
        "admin:SYNO.Core.Network.get.v1": {
            "request": {"api": "SYNO.Core.Network", "method": "get"},
            "reply": {"success": True, "data": {"server_name": HOST, "gateway": "10.9.8.1"}},
        },
        "admin:SYNO.SurveillanceStation.Camera.List.v9": _ss(
            "Camera", "List", {"cameras": cameras}
        ),
        "admin:SYNO.SurveillanceStation.ThirdParty.Camera.List.v1": _ss(
            "ThirdParty.Camera", "List", {"cameras": [{"id": 7, "name": "Back Porch"}]}
        ),
        "admin:SYNO.SurveillanceStation.Recording.List.v5": _ss(
            "Recording", "List", {"recordings": [recording]}
        ),
        "admin:SYNO.SurveillanceStation.Log.List.v3": _ss(
            "Log",
            "List",
            {
                "log": [
                    {"user_name": "jdoe", "desc": "Camera [Back Porch] was viewed by jdoe."},
                    {"user_name": "SYSTEM", "desc": "Camera [Garage] connection was lost."},
                ]
            },
        ),
        "admin:SYNO.SurveillanceStation.HomeMode.GetInfo.v1": _ss(
            "HomeMode",
            "GetInfo",
            {
                "wifi_ssid": "Doe Family WiFi",
                "geo_lat": 41.8781,
                "geo_lng": -87.6298,
                "geo_radius": 100,
                "geo_mobiles": [{"name": "Jane's Pixel", "id": "a1b2c3d4"}],
            },
        ),
        "admin:SYNO.SurveillanceStation.License.Load.v2": _ss(
            "License", "Load", {"license": [{"key": "ABCD-EFGH-IJKL-MNOP", "quota": 1}]}
        ),
    }


def test_scrub_replaces_surveillance_identifiers(sc: ModuleType) -> None:
    raw = _ss_raw()
    out = sc.scrub(raw)
    text = json.dumps(out)
    for real in (
        "Back Porch",
        "Garage",
        HOST,
        "1234ABC567",
        "camlogin",
        "jdoe",
        "cnRzcDovL3U6cEBoL3M=",
        "AA:BB:CC",
        "Doe Family",
        "41.8781",
        "87.6298",
        "Jane's Pixel",
        "a1b2c3d4",
        "ABCD-EFGH",
    ):
        assert real not in text, real
    assert sc.check(out, sc.raw_names(raw)) == []


def test_cameras_are_numbered_by_id_everywhere_they_appear(sc: ModuleType) -> None:
    out = sc.scrub(_ss_raw())
    cams = out["admin:SYNO.SurveillanceStation.Camera.List.v9"]["reply"]["data"]["cameras"]
    # Sorted by id: Garage (2) is Camera 1, Back Porch (7) is Camera 2.
    assert [(c["id"], c["newName"]) for c in cams] == [(7, "Camera 2"), (2, "Camera 1")]
    assert cams[0]["userName"] == "user01"
    assert cams[1]["userName"] == "admin"  # a camera's factory login name isn't private
    assert cams[0]["camPath"].startswith("FAKE")
    assert cams[1]["camPath"] == ""
    rec = out["admin:SYNO.SurveillanceStation.Recording.List.v5"]["reply"]["data"]["recordings"][0]
    assert rec == {
        "camera_name": "Camera 2",
        "folder": "/volume1/surveillance/Camera 2",
        "filePath": "20261201PM/Camera 2-20261201-221759-1796185079688-7.mp4",
        "archived_folder": "Camera 1",
    }
    log = out["admin:SYNO.SurveillanceStation.Log.List.v3"]["reply"]["data"]["log"]
    assert log == [
        {"user_name": "user02", "desc": "Camera [Camera 2] was viewed by user02."},
        {"user_name": "SYSTEM", "desc": "Camera [Camera 1] connection was lost."},
    ]
    info = out["admin:SYNO.SurveillanceStation.Info.GetInfo.v8"]["reply"]["data"]
    assert info["hostname"] == "NAS01"
    assert info["serial"].startswith("FAKE")
    network = out["admin:SYNO.Core.Network.get.v1"]["reply"]["data"]
    assert network == {"server_name": "NAS01", "gateway": "192.0.2.10"}


def test_a_camera_already_named_like_a_fake_keeps_its_number(sc: ModuleType) -> None:
    raw = _ss_raw()
    cams = raw["admin:SYNO.SurveillanceStation.Camera.List.v9"]["reply"]["data"]["cameras"]
    cams[0]["newName"] = "Camera 1"  # id 7; Garage (id 2) must not become Camera 1 too
    raw["admin:SYNO.SurveillanceStation.ThirdParty.Camera.List.v1"]["reply"]["data"]["cameras"][0][
        "name"
    ] = "Camera 1"
    out = sc.scrub(raw)
    names = [
        c["newName"]
        for c in out["admin:SYNO.SurveillanceStation.Camera.List.v9"]["reply"]["data"]["cameras"]
    ]
    assert names == ["Camera 1", "Camera 2"]


def test_home_mode_location_network_and_devices_are_faked(sc: ModuleType) -> None:
    out = sc.scrub(_ss_raw())
    home = out["admin:SYNO.SurveillanceStation.HomeMode.GetInfo.v1"]["reply"]["data"]
    assert home == {
        "wifi_ssid": "SSID01",
        "geo_lat": sc.FAKE_GEO[0],
        "geo_lng": sc.FAKE_GEO[1],
        "geo_radius": 100,
        "geo_mobiles": [{"name": "Device 01", "id": "FAKE01"}],
    }
    lic = out["admin:SYNO.SurveillanceStation.License.Load.v2"]["reply"]["data"]["license"][0]
    assert lic["key"].startswith("FAKE")


def test_unset_home_mode_values_stay_unset(sc: ModuleType) -> None:
    raw = _ss_raw()
    home = raw["admin:SYNO.SurveillanceStation.HomeMode.GetInfo.v1"]["reply"]["data"]
    home.update(wifi_ssid="", geo_lat=0, geo_lng=0, geo_mobiles=[])
    lic = raw["admin:SYNO.SurveillanceStation.License.Load.v2"]["reply"]["data"]["license"][0]
    lic["key"] = "default"
    out = sc.scrub(raw)
    data = out["admin:SYNO.SurveillanceStation.HomeMode.GetInfo.v1"]["reply"]["data"]
    assert (data["wifi_ssid"], data["geo_lat"], data["geo_lng"], data["geo_mobiles"]) == (
        "",
        0,
        0,
        [],
    )
    assert (
        out["admin:SYNO.SurveillanceStation.License.Load.v2"]["reply"]["data"]["license"][0]["key"]
        == "default"
    )


def test_check_reports_surveillance_values_left(sc: ModuleType) -> None:
    raw = _ss_raw()
    problems = sc.check(raw, sc.raw_names(raw))
    assert "camera name Back Porch" in problems
    assert "camera name Garage" in problems
    assert f"hostname {HOST}" in problems
    assert "identifier serial=1234ABC567" in problems
    assert "identifier camPath=cnRzcDovL3U6cEBoL3M=" in problems
    assert "user name camlogin" in problems
    assert "user name jdoe" in problems
    assert "Wi-Fi network Doe Family WiFi" in problems
    assert "location 41.8781,-87.6298" in problems
    assert "Home Mode device Jane's Pixel" in problems
    assert "license key ABCD-EFGH-IJKL-MNOP" in problems
    assert "real value left: Back Porch" in problems
    assert "real value left: jdoe" in problems


CAMERA_LIST = "admin:SYNO.SurveillanceStation.Camera.List.v9"
THIRD_PARTY = "admin:SYNO.SurveillanceStation.ThirdParty.Camera.List.v1"


def test_third_party_camera_list_names_cameras_by_cam_id(sc: ModuleType) -> None:
    """ThirdParty.Camera List keys the ID as camId, as the real reply does."""
    raw = _ss_raw()
    del raw[CAMERA_LIST]
    raw[THIRD_PARTY]["reply"]["data"]["cameras"] = [
        {"camId": 7, "name": "Back Porch", "dsName": "Local host"},
        {"camId": 2, "name": "Garage", "dsName": "Local host"},
    ]
    out = sc.scrub(raw)
    assert "Back Porch" not in json.dumps(out)
    assert [c["name"] for c in out[THIRD_PARTY]["reply"]["data"]["cameras"]] == [
        "Camera 2",
        "Camera 1",
    ]
    assert sc.check(out, sc.raw_names(raw)) == []


def test_a_camera_is_numbered_by_its_lowest_id_and_failed_replies_are_ignored(
    sc: ModuleType,
) -> None:
    raw = _ss_raw()
    raw[THIRD_PARTY]["reply"]["data"]["cameras"] = [{"camId": 1, "name": "Back Porch"}]
    raw["admin:SYNO.SurveillanceStation.Camera.List.v9:failed"] = {
        "request": {"api": "SYNO.SurveillanceStation.Camera", "method": "List"},
        "reply": {"success": False, "data": {"cameras": [{"id": 0, "newName": "Garage"}]}},
    }
    cams = sc.scrub(raw)[CAMERA_LIST]["reply"]["data"]["cameras"]
    # Back Porch's lowest ID is 1 (ThirdParty), below Garage's 2; the failed reply's 0
    # doesn't count.
    assert [c["newName"] for c in cams] == ["Camera 1", "Camera 2"]


@pytest.mark.parametrize(
    ("api", "key"),
    [("SYNO.SurveillanceStation.Info", "hostname"), ("SYNO.Core.Network", "server_name")],
)
def test_each_hostname_source_is_read_on_its_own(sc: ModuleType, api: str, key: str) -> None:
    raw = {
        "admin:x": {
            "request": {"api": api, "method": "get"},
            "reply": {"success": True, "data": {key: HOST, "note": f"{HOST} is up"}},
        }
    }
    out = sc.scrub(raw)
    assert out["admin:x"]["reply"]["data"] == {key: "NAS01", "note": "NAS01 is up"}
    assert f"hostname {HOST}" in sc.check(raw)
    assert sc.check(out) == []


@pytest.mark.parametrize(
    "key", ["password", "passwd", "camPassWord", "pwd", "secret", "wifi_passphrase", "token",
            "authKey", "api_key", "camPath"],
)  # fmt: skip
def test_credential_fields_are_faked(sc: ModuleType, key: str) -> None:
    raw = {"admin:x": _ss("Camera", "GetInfo", {"cameras": [{"id": 1, key: "hunter2-xyz"}]})}
    out = sc.scrub(raw)
    assert out["admin:x"]["reply"]["data"]["cameras"][0][key].startswith("FAKE")
    assert sc.check(raw) == [f"identifier {key}=hunter2-xyz"]


def test_uuid_after_a_dot_is_still_replaced(sc: ModuleType) -> None:
    raw = {"admin:x": _ss("Info", "GetInfo", {"lv": f"vg1.{UUID_A}", "lvm": f"vg.{LVM}"})}
    out = sc.scrub(raw)
    assert UUID_A not in json.dumps(out) and LVM not in json.dumps(out)
    assert sc.check(out) == []


def test_names_are_replaced_in_values_and_labels_not_in_keys(sc: ModuleType) -> None:
    label = 'admin:SYNO.SurveillanceStation.Log.List.v3:{"keyword": "\\"Caf\\u00e9\\""}'
    raw = {
        CAMERA_LIST: _ss("Camera", "List", {"cameras": [{"id": 4, "newName": "Café"}]}),
        "admin:SYNO.SurveillanceStation.Camera.Status.OneTime.v1": _ss(
            "Camera.Status", "OneTime", {"CaféStatus": "[4 2 1]"}
        ),
        label: {
            "request": {"api": "SYNO.SurveillanceStation.Log", "keyword": '"Caf\\u00e9"'},
            "reply": {"success": True, "data": {"log": [{"desc": "Camera [Café] was viewed."}]}},
        },
    }
    out = sc.scrub(raw)
    assert out["admin:SYNO.SurveillanceStation.Camera.Status.OneTime.v1"]["reply"]["data"] == {
        "CaféStatus": "[4 2 1]"  # a key: left as DSM wrote it
    }
    new_label = 'admin:SYNO.SurveillanceStation.Log.List.v3:{"keyword": "\\"Camera 1\\""}'
    assert out[new_label]["request"]["keyword"] == '"Camera 1"'
    assert out[new_label]["reply"]["data"]["log"][0]["desc"] == "Camera [Camera 1] was viewed."


def test_a_user_name_inside_a_longer_word_is_left(sc: ModuleType) -> None:
    raw = _ss_raw()
    log = raw["admin:SYNO.SurveillanceStation.Log.List.v3"]["reply"]["data"]["log"]
    log.append({"user_name": "SYSTEM", "desc": "jdoes and jdoe-x are other words"})
    out = sc.scrub(raw)["admin:SYNO.SurveillanceStation.Log.List.v3"]["reply"]["data"]["log"]
    assert out[-1]["desc"] == "jdoes and jdoe-x are other words"


def test_ptz_preset_names_are_faked(sc: ModuleType) -> None:
    raw = {"admin:x": _ss("PTZ", "ListPreset", {"presets": [{"id": 1, "name": "Front gate"}]})}
    assert sc.scrub(raw)["admin:x"]["reply"]["data"]["presets"] == [{"id": 1, "name": "Preset 01"}]
    assert sc.check(raw) == ["unrecognized name name=Front gate"]


@pytest.mark.parametrize(
    ("key", "value"),
    [("name", "Back Porch"), ("username", "jdoe"), ("owner", "Jane"), ("deviceName", "Pixel"),
     ("wifi_ssids", "Doe Family WiFi")],
)  # fmt: skip
def test_check_fails_closed_on_a_name_field_it_doesnt_know(
    sc: ModuleType, key: str, value: str
) -> None:
    """A field a newer Surveillance Station adds is reported, not written unscrubbed."""
    raw = {"admin:x": _ss("Camera", "List", {"cameras": [{"id": 1, key: value}]})}
    assert f"unrecognized name {key}={value}" in sc.check(sc.scrub(raw))


@pytest.mark.parametrize(
    "data",
    [{"dsName": "Local host"}, {"user_name": "SYSTEM"}, {"productName": "DiskStation"},
     {"DSModelName": "DS1618+"}, {"VS360HDLoginMinVersion": "5.0.1"}, {"camName": "Camera 2"},
     {"fileName": "Camera 2-20261201-2226217952-Cam-4-Type-0.jpg"}, {"userName": "admin"}],
)  # fmt: skip
def test_check_accepts_dsm_values_and_fakes_in_name_fields(
    sc: ModuleType, data: dict[str, str]
) -> None:
    assert sc.check({"admin:x": _ss("Info", "GetInfo", data)}) == []


def test_main_refuses_a_file_with_a_home_mode_value_left_in_text(
    sc: ModuleType, tmp_path: Path
) -> None:
    raw = _ss_raw()
    log = raw["admin:SYNO.SurveillanceStation.Log.List.v3"]["reply"]["data"]["log"]
    log.append({"user_name": "SYSTEM", "desc": "Joined Doe Family WiFi"})
    src, out = tmp_path / "raw.json", tmp_path / "out.json"
    src.write_text(json.dumps(raw))
    assert sc.main([str(src), str(out)]) == 1
    assert not out.exists()


def test_main_replaces_a_camera_named_on_the_command_line(sc: ModuleType, tmp_path: Path) -> None:
    raw = _ss_raw()
    log = raw["admin:SYNO.SurveillanceStation.Log.List.v3"]["reply"]["data"]["log"]
    log.append({"user_name": "SYSTEM", "desc": "Camera [Old Shed] was deleted."})
    src, out = tmp_path / "raw.json", tmp_path / "out.json"
    src.write_text(json.dumps(raw))
    assert sc.main([str(src), str(out), "--camera", "Old Shed"]) == 0
    written = json.loads(out.read_text())
    assert "Old Shed" not in json.dumps(written)
    assert "Camera [Camera 3] was deleted." in json.dumps(written)


def _one_camera(name: str, *more: dict[str, Any]) -> dict[str, Any]:
    raw: dict[str, Any] = {
        CAMERA_LIST: _ss("Camera", "List", {"cameras": [{"id": 4, "newName": name}]}),
        'admin:SYNO.SurveillanceStation.Log.List.v3:{"limit": 5}': _ss(
            "Log", "List", {"log": [{"desc": f"Camera [{name}] was viewed.", "ver": "9.3.0-12143"}]}
        ),
    }
    for i, extra in enumerate(more):
        raw[f"admin:extra{i}"] = extra
    return raw


@pytest.mark.parametrize("name", ["Cam", "Home", "era"])
def test_a_short_camera_name_leaves_dsm_text_and_api_names_alone(sc: ModuleType, name: str) -> None:
    raw = _one_camera(name, _ss("HomeMode", "GetInfo", {"on": False}))
    out = sc.scrub(raw)
    assert set(out) == set(raw)  # labels: the API part is never rewritten
    assert out["admin:extra0"]["request"]["api"] == "SYNO.SurveillanceStation.HomeMode"
    assert out[CAMERA_LIST]["request"]["api"] == "SYNO.SurveillanceStation.Camera"
    log = out['admin:SYNO.SurveillanceStation.Log.List.v3:{"limit": 5}']["reply"]["data"]["log"]
    assert log == [{"desc": "Camera [Camera 1] was viewed.", "ver": "9.3.0-12143"}]
    assert sc.check(out, sc.raw_names(raw)) == []


def test_a_camera_named_with_digits_leaves_version_numbers_alone(sc: ModuleType) -> None:
    """Its name is replaced only where no letter or digit touches it."""
    out = sc.scrub(_one_camera("1"))
    log = out['admin:SYNO.SurveillanceStation.Log.List.v3:{"limit": 5}']["reply"]["data"]["log"]
    assert log == [{"desc": "Camera [Camera 1] was viewed.", "ver": "9.3.0-12143"}]


def test_a_fake_is_never_replaced_again(sc: ModuleType) -> None:
    raw = _ss_raw()
    cams = raw[CAMERA_LIST]["reply"]["data"]["cameras"]
    cams[1]["newName"] = "Camera"  # id 2 -> Camera 1; Back Porch (7) -> Camera 2
    raw[THIRD_PARTY]["reply"]["data"]["cameras"] = []
    rec = raw["admin:SYNO.SurveillanceStation.Recording.List.v5"]["reply"]["data"]["recordings"][0]
    rec["archived_folder"] = "Camera"
    out = sc.scrub(raw)
    assert [c["newName"] for c in out[CAMERA_LIST]["reply"]["data"]["cameras"]] == [
        "Camera 2",
        "Camera 1",
    ]
    assert "Camera 1 2" not in json.dumps(out)


def test_a_user_named_like_an_api_part_leaves_the_api_alone(sc: ModuleType) -> None:
    raw = _ss_raw()
    log = raw["admin:SYNO.SurveillanceStation.Log.List.v3"]["reply"]["data"]["log"]
    log[0]["user_name"] = "Info"
    out = sc.scrub(raw)
    assert out["admin:SYNO.SurveillanceStation.Info.GetInfo.v8"]["request"]["api"] == (
        "SYNO.SurveillanceStation.Info"
    )
    assert "admin:SYNO.SurveillanceStation.Info.GetInfo.v8" in out


def test_more_than_99_accounts_still_scrub_clean(sc: ModuleType) -> None:
    logs = [{"user_name": f"person{i}", "desc": f"person{i} logged in"} for i in range(120)]
    raw = {"admin:x": _ss("Log", "List", {"log": logs})}
    out = sc.scrub(raw)
    names = {e["user_name"] for e in out["admin:x"]["reply"]["data"]["log"]}
    assert names == {f"user{i:02d}" for i in range(1, 121)}
    assert sc.check(out, sc.raw_names(raw)) == []


@pytest.mark.parametrize(
    ("api", "data", "leak"),
    [
        ("PTZ", {"presets": [{"id": 1, "name": "Front gate"}]}, "Front gate"),
        ("License", {"license": [{"key": "ABCD-EFGH-IJKL"}]}, "ABCD-EFGH-IJKL"),
        ("HomeMode", {"wifi_ssid": "Doe, Family"}, "Doe, Family"),
    ],
)
def test_main_refuses_a_scrubbed_value_left_in_log_text(
    sc: ModuleType, tmp_path: Path, api: str, data: dict[str, Any], leak: str
) -> None:
    raw = {
        "admin:a": _ss(api, "List", data),
        "admin:b": _ss("Log", "List", {"log": [{"desc": f"saw {leak} here"}]}),
    }
    src, out = tmp_path / "raw.json", tmp_path / "out.json"
    src.write_text(json.dumps(raw))
    assert sc.main([str(src), str(out)]) == 1
    assert not out.exists()


@pytest.mark.parametrize(
    "value", ["Camera 1 and Jane's office", "NAS01 Smith", "user01 Doe", "FAKE01 Garage"]
)
def test_check_reports_a_real_word_beside_a_fake(sc: ModuleType, value: str) -> None:
    raw = {"admin:x": _ss("Camera.Group", "Enum", {"groups": [{"name": value}]})}
    assert sc.check(raw) == [f"unrecognized name name={value}"]


def test_check_reports_a_recording_comment(sc: ModuleType) -> None:
    raw = {"admin:x": _ss("Recording", "List", {"recordings": [{"comment": "Jane at door"}]})}
    assert sc.check(raw) == ["unrecognized name comment=Jane at door"]


def test_whitespace_names_and_empty_comments_are_accepted(sc: ModuleType) -> None:
    raw = {"admin:x": _ss("Recording", "List", {"recordings": [{"comment": "", "name": "  "}]})}
    assert sc.check(raw) == []


def test_home_mode_phone_ids_are_faked_whatever_their_type(sc: ModuleType) -> None:
    raw = {"admin:x": _ss("HomeMode", "GetInfo", {"geo_mobiles": [{"name": "P", "id": 987654}]})}
    phones = sc.scrub(raw)["admin:x"]["reply"]["data"]["geo_mobiles"]
    assert phones == [{"name": "Device 01", "id": 1}]


def test_a_location_with_only_a_longitude_is_faked(sc: ModuleType) -> None:
    raw = {"admin:x": _ss("HomeMode", "GetInfo", {"geo_lat": 0, "geo_lng": -87.6298})}
    data = sc.scrub(raw)["admin:x"]["reply"]["data"]
    assert (data["geo_lat"], data["geo_lng"]) == sc.FAKE_GEO
    assert sc.check(raw) == ["location 0,-87.6298"]


def test_a_camera_seen_first_with_its_lower_id_keeps_that_id(sc: ModuleType) -> None:
    raw = {
        CAMERA_LIST: _ss(
            "Camera",
            "List",
            {"cameras": [{"id": 1, "newName": "Back Porch"}, {"id": 5, "newName": "Garage"}]},
        ),
        THIRD_PARTY: _ss(
            "ThirdParty.Camera", "List", {"cameras": [{"camId": 9, "name": "Back Porch"}]}
        ),
    }
    cams = sc.scrub(raw)[CAMERA_LIST]["reply"]["data"]["cameras"]
    assert [c["newName"] for c in cams] == ["Camera 1", "Camera 2"]


def test_a_user_name_after_a_dash_is_part_of_another_word(sc: ModuleType) -> None:
    raw = _ss_raw()
    log = raw["admin:SYNO.SurveillanceStation.Log.List.v3"]["reply"]["data"]["log"]
    log.append({"user_name": "SYSTEM", "desc": "tag-jdoe stays"})
    out = sc.scrub(raw)["admin:SYNO.SurveillanceStation.Log.List.v3"]["reply"]["data"]["log"]
    assert out[-1]["desc"] == "tag-jdoe stays"


def test_a_public_address_holding_a_private_one_is_left(sc: ModuleType) -> None:
    raw = {"admin:x": _ss("Info", "GetInfo", {"a": "10.0.0.1", "b": "210.0.0.1"})}
    assert sc.scrub(raw)["admin:x"]["reply"]["data"] == {"a": "192.0.2.10", "b": "210.0.0.1"}


def test_main_writes_only_a_clean_file(sc: ModuleType, tmp_path: Path) -> None:
    raw, out = tmp_path / "raw.json", tmp_path / "out.json"
    raw.write_text(json.dumps(_raw()))
    assert sc.main([str(raw), str(out)]) == 0
    assert sc.check(json.loads(out.read_text())) == []


def test_an_address_that_starts_another_gets_its_own_fake(sc: ModuleType) -> None:
    raw = {
        "admin:SYNO.Core.Network.get.v1": {
            "request": {"api": "SYNO.Core.Network", "method": "get"},
            "reply": {
                "success": True,
                "data": {"gateway": "10.0.0.10", "dns_primary": "10.0.0.100", "ip": "10.0.0.1"},
            },
        }
    }
    data = sc.scrub(raw)["admin:SYNO.Core.Network.get.v1"]["reply"]["data"]
    # Sorted as text: 10.0.0.1, 10.0.0.10, 10.0.0.100.
    assert data == {"gateway": "192.0.2.11", "dns_primary": "192.0.2.12", "ip": "192.0.2.10"}


@pytest.mark.parametrize(
    ("ip", "private"),
    [
        ("100.64.0.1", True),
        ("100.127.255.255", True),
        ("100.63.255.255", False),
        ("100.128.0.1", False),
        ("192.0.2.10", False),
        ("8.8.8.8", False),
    ],
)
def test_private_ip_covers_tailscale_cgnat_only(sc: ModuleType, ip: str, private: bool) -> None:
    assert bool(sc.PRIVATE_IP.search(ip)) is private


@pytest.mark.parametrize(
    "model", ["DS1618+", "DS220j", "DS218play", "DS620slim", "RS1221RP+", "RS3621xs+", "ds920+"]
)
def test_model_names_with_suffixes_count_as_real(model: str) -> None:
    assert SYNOLOGY_MODEL.search(f'"model": "{model}"')


@pytest.mark.parametrize("text", ["VirtualDSM", "DSM 7.2.2", "hd1080p", "DS12"])
def test_other_strings_dont(text: str) -> None:
    assert not SYNOLOGY_MODEL.search(text)


def test_real_nas_fixtures_are_found() -> None:
    assert REAL_NAS_FIXTURES, "no *-realnas.json fixture found"


@pytest.mark.parametrize("path", REAL_NAS_FIXTURES, ids=lambda p: p.name)
def test_real_nas_fixtures_are_scrubbed(sc: ModuleType, path: Path) -> None:
    assert sc.check(json.loads(path.read_text())) == []


def test_every_fixture_from_a_real_nas_is_named_realnas() -> None:
    """A capture from a real NAS saved without the -realnas name would skip the check above."""
    unnamed = [
        p.relative_to(ROOT).as_posix()
        for p in sorted(ROOT.glob("tests/**/*.json"))
        if SYNOLOGY_MODEL.search(p.read_text())
        and not p.name.endswith("-realnas.json")
        and p.relative_to(ROOT).as_posix() not in LEGACY_REAL_NAS
    ]
    assert unnamed == [], f"name real-NAS fixtures *-realnas.json and scrub them: {unnamed}"
