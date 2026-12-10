"""Tests for scripts/scrub_nas_capture.py, and a guard on every real-NAS fixture (#428).

The sample data below is invented; never paste values from a real capture here.
"""

from __future__ import annotations

import importlib.util
import io
import json
import os
import re
import sys
import time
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
    assert health == {"hostname": "NAS01", "ip": "192.0.2.11", "tailscale": "192.0.2.12"}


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
    problems = sc.check(raw, sc.raw_names(raw), secrets=sc.license_keys(raw))
    assert f"UUID {UUID_A}" in problems
    assert f"LVM UUID {LVM}" in problems
    assert "private IP 10.1.2.3" in problems
    assert "private IP 100.101.102.103" in problems
    assert "identifier serial=<value>" in problems
    assert "identifier unique_key=<value>" in problems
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
    assert sc.check(out, sc.raw_names(raw), sc._cameras(raw)) == []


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
    assert network == {"server_name": "NAS01", "gateway": "192.0.2.11"}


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
    assert not [p for p in sc.check(out) if "license" in p.lower()]  # "default" isn't a key


def test_check_reports_surveillance_values_left(sc: ModuleType) -> None:
    raw = _ss_raw()
    problems = sc.check(raw, sc.raw_names(raw), secrets=sc.license_keys(raw))
    assert "camera name Back Porch" in problems
    assert "camera name Garage" in problems
    assert f"hostname {HOST}" in problems
    assert "identifier serial=<value>" in problems
    assert "identifier camPath=<value>" in problems
    assert "user name camlogin" in problems
    assert "user name jdoe" in problems
    assert "Wi-Fi network Doe Family WiFi" in problems
    assert "location 41.8781,-87.6298" in problems
    assert "Home Mode device Jane's Pixel" in problems
    assert "license key <value>" in problems
    assert not [p for p in problems if "ABCD-EFGH" in p]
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
            "authKey", "api_key", "camPath", "licenseKey", "license_key", "macAddr"],
)  # fmt: skip
def test_credential_fields_are_faked(sc: ModuleType, key: str) -> None:
    raw = {"admin:x": _ss("Camera", "GetInfo", {"cameras": [{"id": 1, key: "hunter2-xyz"}]})}
    out = sc.scrub(raw)
    assert out["admin:x"]["reply"]["data"]["cameras"][0][key].startswith("FAKE")
    assert sc.check(raw) == [f"identifier {key}=<value>"]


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


@pytest.mark.parametrize("name", ["Ca", "Home", "era"])
def test_a_short_camera_name_leaves_dsm_text_and_api_names_alone(sc: ModuleType, name: str) -> None:
    raw = _one_camera(name, _ss("HomeMode", "GetInfo", {"on": False}))
    out = sc.scrub(raw)
    assert set(out) == set(raw)  # labels: the API part is never rewritten
    assert out["admin:extra0"]["request"]["api"] == "SYNO.SurveillanceStation.HomeMode"
    assert out[CAMERA_LIST]["request"]["api"] == "SYNO.SurveillanceStation.Camera"
    log = out['admin:SYNO.SurveillanceStation.Log.List.v3:{"limit": 5}']["reply"]["data"]["log"]
    assert log == [{"desc": "Camera [Camera 1] was viewed.", "ver": "9.3.0-12143"}]
    # A camera name is looked for inside longer words only from 4 characters ("Ca" is in
    # DSM's own "Camera"); "Home" is in no value here, only in API names, which are DSM's.
    assert sc.check(out, sc.raw_names(raw), [name]) == []


@pytest.mark.parametrize(
    "name",
    ["1", "42", "Camera", "camera", "Cam", "Type", "jpg", "mp4", "SYSTEM", "System", "admin",
     "Admin", "user", "User", "spectator",
     "noprofile", "noapp", "DiskStation",
     "Local host"],
)  # fmt: skip
def test_a_camera_named_like_a_word_of_the_fakes_is_refused(
    sc: ModuleType, tmp_path: Path, name: str
) -> None:
    """'Camera 2 lost' would become 'Camera 1 2 lost', and every standalone 1 'Camera 1'."""
    with pytest.raises(ValueError, match="Rename the camera"):
        sc.scrub(_one_camera(name))
    with pytest.raises(ValueError, match="can't be scrubbed"):
        sc.scrub(_one_camera("Back Porch"), cameras=[name])
    src, out = tmp_path / "raw.json", tmp_path / "out.json"
    src.write_text(json.dumps(_one_camera(name)))
    assert sc.main([str(src), str(out)]) == 2
    assert not out.exists()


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
    assert sc.scrub(raw)["admin:x"]["reply"]["data"] == {"a": "192.0.2.11", "b": "210.0.0.1"}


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
    assert data == {"gateway": "192.0.2.12", "dns_primary": "192.0.2.13", "ip": "192.0.2.11"}


@pytest.mark.parametrize(
    ("key", "value"),
    [("ownerNick", "Кухня"), ("ownerNick", "居間"), ("cameraName", "Кухня"),
     ("ownerName", "玄関"), ("name", "Zoë"), ("phone", "+1 312 555 0100"),
     ("ownerNick", "12345"), ("mobile", "(312) 555-0100"), ("phone", "555")],
)  # fmt: skip
def test_check_reports_a_name_in_any_script_or_a_bare_number(
    sc: ModuleType, key: str, value: str
) -> None:
    raw = {"admin:x": _ss("Camera", "List", {"cameras": [{"id": 1, key: value}]})}
    assert sc.check(raw) == [f"unrecognized name {key}={value}"]


@pytest.mark.parametrize("value", ["Camera 12", "user01", "7", "42", "FAKE01", "DiskStation"])
def test_check_accepts_a_fake_or_a_short_number_in_a_name_field(sc: ModuleType, value: str) -> None:
    raw = {"admin:x": _ss("Camera", "List", {"cameras": [{"id": 1, "deviceId": value}]})}
    assert sc.check(raw) == []


@pytest.mark.parametrize(
    ("name", "text"),
    [("Garage", "Garage2 motion"), ("Garage", "xGarage"), ("Garage", "Garage2-20261201.mp4"),
     ("Garage", "/volume1/surveillance/GarageCam"), ("Shed", "Shed2 motion")],
)  # fmt: skip
def test_check_reports_a_camera_name_inside_a_longer_word(
    sc: ModuleType, tmp_path: Path, name: str, text: str
) -> None:
    """scrub leaves a camera name a letter or digit touches; check() mustn't let it through."""
    raw = _one_camera(name, _ss("Recording", "List", {"recordings": [{"path": text}]}))
    out = sc.scrub(raw)
    assert text in json.dumps(out)
    problems = sc.check(out, sc.raw_names(raw), [name])
    assert [p for p in problems if p.startswith(f"camera name left: {name} ")], problems
    src, dst = tmp_path / "raw.json", tmp_path / "out.json"
    src.write_text(json.dumps(raw))
    assert sc.main([str(src), str(dst)]) == 1
    assert not dst.exists()


def test_a_three_letter_camera_name_inside_a_word_is_not_looked_for(sc: ModuleType) -> None:
    """Below CAMERA_ANYWHERE characters a name is looked for only as a word: "Cam" is in
    DSM's own "Camera"."""
    raw = _one_camera("Den", _ss("Log", "List", {"log": [{"desc": "Den2 motion"}]}))
    assert sc.check(sc.scrub(raw), sc.raw_names(raw), ["Den"]) == []


def test_a_camera_name_in_a_label_parameter_is_found_at_each_escaping_level(
    sc: ModuleType,
) -> None:
    name = 'Jane "Porch"'
    once = json.dumps(name)  # the request parameter, JSON-quoted
    label = "admin:SYNO.SurveillanceStation.Log.List.v3:" + json.dumps({"keyword": once})
    raw = _one_camera(name)
    raw[label] = {
        "request": {"api": "SYNO.SurveillanceStation.Log", "keyword": once},
        "reply": {"success": True, "data": {"log": []}},
    }
    out = sc.scrub(raw)
    assert sc.check(out, sc.raw_names(raw), [name]) == []
    # Left in the label, the name sits at the second level of escaping.
    left = {label: {"request": {}, "reply": {}}}
    assert any(p.startswith("camera name left") for p in sc.check(left, (), [name]))


def test_a_camera_name_composed_one_way_and_decomposed_the_other_is_replaced(
    sc: ModuleType,
) -> None:
    nfc, nfd = "Café Door", "Café Door"
    raw = _one_camera(nfc, _ss("Log", "List", {"log": [{"desc": f"Camera [{nfd}] was viewed."}]}))
    out = sc.scrub(raw)
    assert out["admin:extra0"]["reply"]["data"]["log"][0]["desc"] == "Camera [Camera 1] was viewed."
    assert sc.check(out, sc.raw_names(raw), [nfc]) == []
    # check() compares composed forms, so a decomposed one left behind is still found.
    out["admin:extra0"]["reply"]["data"]["log"][0]["desc"] = f"x{nfd}"
    assert any(p.startswith("camera name left") for p in sc.check(out, (), [nfc]))


def test_home_mode_phones_nested_values_and_coordinates_are_faked(sc: ModuleType) -> None:
    phone = {
        "name": "Jane phone",
        "lat": 41.8781,
        "lng": -87.6298,
        "info": {"model": "Pixel 9 of Jane", "id": 55, "name": "Jane"},
        "on": True,
        "unset": 0,
    }
    raw = {"admin:x": _ss("HomeMode", "GetInfo", {"geo_mobiles": [phone]})}
    problems = sc.check(raw)
    for key in ("lat", "lng", "model", "id"):
        assert f"Home Mode device value {key}=<value>" in problems
    assert not [p for p in problems if "41.8781" in p or "Pixel 9" in p]
    assert "Home Mode device Jane phone" in problems
    out = sc.scrub(raw)
    assert out["admin:x"]["reply"]["data"]["geo_mobiles"] == [
        {
            "name": "Device 01",
            "lat": 1,
            "lng": 1,
            "info": {"model": "FAKE01", "id": 1, "name": "Device 01"},
            "on": True,
            "unset": 0,
        }
    ]
    assert sc.check(out, sc.raw_names(raw)) == []


@pytest.mark.parametrize(
    ("api", "data", "leak"),
    [
        ("PTZ", {"presets": [{"id": 1, "name": "Preset Jane desk"}]}, "Preset Jane desk"),
        ("HomeMode", {"geo_mobiles": [{"name": "Device of Jane"}]}, "Device of Jane"),
        ("License", {"license": [{"key": "FAKEISH-REAL-KEY"}]}, "FAKEISH-REAL-KEY"),
    ],
)
def test_a_real_value_that_starts_like_a_fake_is_still_real(
    sc: ModuleType, tmp_path: Path, api: str, data: dict[str, Any], leak: str
) -> None:
    raw = {
        "admin:a": _ss(api, "List", data),
        "admin:b": _ss("Log", "List", {"log": [{"desc": f"saw {leak} here"}]}),
    }
    assert leak in sc.raw_names(raw)
    src, out = tmp_path / "raw.json", tmp_path / "out.json"
    src.write_text(json.dumps(raw))
    assert sc.main([str(src), str(out)]) == 1
    assert not out.exists()


@pytest.mark.parametrize(
    ("data", "problem"),
    [({"serial": "FAKE-ABC123"}, "identifier serial=<value>"),
     ({"license": [{"key": "FAKE01X"}]}, "license key <value>")],
)  # fmt: skip
def test_check_matches_fakes_exactly(sc: ModuleType, data: dict[str, Any], problem: str) -> None:
    assert problem in sc.check({"admin:x": _ss("License", "Load", data)})


def test_a_share_description_that_starts_like_a_fake_is_reported(sc: ModuleType) -> None:
    raw = _raw()
    raw["admin:SYNO.Core.Share.list.v1"]["reply"]["data"]["shares"] = [
        {"name": "share01", "desc": "Description of Jane's files"}
    ]
    assert "share description of share01" in sc.check(raw)


@pytest.mark.parametrize(
    ("value", "scrubbed", "problem"),
    [
        ("rtsp://bob:hunter2@10.0.0.5:554/live", "rtsp://fakeuser:fakepass@192.0.2.11:554/live",
         "URL login bob:<password>"),
        ("http://bob@cam.example.org/m.jpg", "http://fakeuser@cam.example.org/m.jpg",
         "URL login bob"),
        ("mail jane.doe+cam@mail.example.org now", "mail user@example.com now",
         "email address jane.doe+cam@mail.example.org"),
    ],
)  # fmt: skip
def test_url_logins_and_email_addresses_are_faked_under_any_key(
    sc: ModuleType, value: str, scrubbed: str, problem: str
) -> None:
    raw = {"admin:x": _ss("Camera", "List", {"cameras": [{"id": 1, "stream1": {"url": value}}]})}
    assert problem in sc.check(raw)
    out = sc.scrub(raw)
    assert out["admin:x"]["reply"]["data"]["cameras"][0]["stream1"]["url"] == scrubbed
    assert sc.check(out) == []


@pytest.mark.parametrize(
    ("value", "scrubbed"),
    [("http://cam.example.net/video.cgi?user=jdoe&pwd=hunter2&fps=5",
      "http://cam.example.net/video.cgi?user=FAKE&pwd=FAKE&fps=5"),
     ("rtsp://jdoe:p@ss@cam.example.net/live", "rtsp://fakeuser:fakepass@cam.example.net/live"),
     ("see https://cam.example.net/a?mail=x@example.org", "see https://cam.example.net/a?mail=user@example.com"),
     ("rtsp://admin:pa/ss@10.0.0.5:554/live", "rtsp://fakeuser:fakepass@192.0.2.11:554/live"),
     ("rtsp://admin:pa ss@cam.example.net/live", "rtsp://fakeuser:fakepass@cam.example.net/live"),
     ('rtsp://admin:pa"ss@cam.example.net/live', "rtsp://fakeuser:fakepass@cam.example.net/live"),
     ("rtsp://admin:pa\\ss@cam.example.net/live", "rtsp://fakeuser:fakepass@cam.example.net/live"),
     ("rtsp://u:p@w/x@h:554/s", "rtsp://fakeuser:fakepass@h:554/s"),
     ("-rtsp://jdoe:S3cretPw@cam.local/s", "-rtsp://fakeuser:fakepass@cam.local/s"),
     ("1.rtsp://jdoe:S3cretPw@cam.local/s", "1.rtsp://fakeuser:fakepass@cam.local/s"),
     ("x=+rtsp://jdoe:S3cretPw@cam.local/s", "x=+rtsp://fakeuser:fakepass@cam.local/s"),
     ("\u00fc-rtsp://jdoe:S3cretPw@cam.local/s", "\u00fc-rtsp://fakeuser:fakepass@cam.local/s"),
     ("http://h/v?user=jdoe&pwd=ab\"TailSecret&x=1", "http://h/v?user=FAKE&pwd=FAKE&x=1"),
     ("http://h/x.cgi?pwd=ab\"}cd&r=1", "http://h/x.cgi?pwd=FAKE&r=1"),
     # QA r3: a value doesn't hide a later key (; ? or a second URL)
     ("http://h/x?a=1;pwd=secret9", "http://h/x?a=1;pwd=FAKE"),
     ("http://h/x?a=1?pwd=secret9", "http://h/x?a=1?pwd=FAKE"),
     ("see http://h/x?a=1 and http://h2/y?pwd=secret9",
      "see http://h/x?a=1 and http://h2/y?pwd=FAKE"),
     ("GET /cgi?cmd=snap&res=hi; GET /login.cgi?user=bobby&pwd=secret9",
      "GET /cgi?cmd=snap&res=hi; GET /login.cgi?user=FAKE&pwd=FAKE"),
     # key and sid anywhere in a key (pre-QA r9: privatekey, ssid were left when anchored)
     ("http://h/x?privatekey=Zq7&ssid=DoeNet&streamKey=s1&accesskey=a1",
      "http://h/x?privatekey=FAKE&ssid=FAKE&streamKey=FAKE&accesskey=FAKE"),
     ("http://h/x?api_key=k9&sid=s9", "http://h/x?api_key=FAKE&sid=FAKE"),
     # a key inside a credential's value is part of it
     ("http://h/x?pwd=ab;user=cd&r=1", "http://h/x?pwd=FAKE&r=1"),
     ("http://h/x.cgi?pwd=ab\",cd&r=1", "http://h/x.cgi?pwd=FAKE&r=1"),
     ("http://h/x.cgi?pwd=ab\"]cd&r=1", "http://h/x.cgi?pwd=FAKE&r=1"),
     ("http://h/x.cgi?pwd=ab\\\"cd&r=1", "http://h/x.cgi?pwd=FAKE&r=1"),
     ("h/x?" + "a" * 70 + "_password=Secret123", "h/x?" + "a" * 70 + "_password=FAKE"),
     ("h/x?password_" + "a" * 70 + "=Secret123", "h/x?password_" + "a" * 70 + "=FAKE"),
     ("rtsp://a:b@cam-east/s1 failed, retry rtsp://c:d@cam-west/s2",
      "rtsp://fakeuser:fakepass@cam-east/s1 failed, retry rtsp://fakeuser:fakepass@cam-west/s2"),
     ("rtsp://jdoe:pa://ss@cam.local/s", "rtsp://fakeuser:fakepass@cam.local/s"),
     ("log jane.doe@corp.com_2026.log", "log user@example.com_2026.log"),
     ("to jane@corp.com-x", "to user@example.com-x"),
     ("http://cam.example.net/v.cgi?loginuse=admin&loginpas=s3cr3t",
      "http://cam.example.net/v.cgi?loginuse=FAKE&loginpas=FAKE"),
     ("http://cam.example.net/v.cgi?usr=admin&psw=s3cr3t", "http://cam.example.net/v.cgi?usr=FAKE&psw=FAKE"),
     ("http://cam.example.net/v.cgi?user_name=admin&user_pwd=my pass",
      "http://cam.example.net/v.cgi?user_name=FAKE&user_pwd=FAKE"),
     ("http://cam.example.net/v.cgi?account=admin&key=k1", "http://cam.example.net/v.cgi?account=FAKE&key=FAKE"),
     ("http://cam.example.net/v.cgi?mode=1&pagesize=10", "http://cam.example.net/v.cgi?mode=1&pagesize=10")],
)  # fmt: skip
def test_url_query_credentials_and_an_at_in_a_password_are_faked(
    sc: ModuleType, value: str, scrubbed: str
) -> None:
    raw = {"admin:x": _ss("Camera", "List", {"cameras": [{"id": 1, "stream1": value}]})}
    assert (sc.check(raw) == []) is (value == scrubbed)
    out = sc.scrub(raw)
    assert out["admin:x"]["reply"]["data"]["cameras"][0]["stream1"] == scrubbed
    assert sc.check(out) == []


@pytest.mark.parametrize("sep", ["\n", "\t", "\r", " "])
def test_values_after_a_json_escape_are_still_replaced(sc: ModuleType, sep: str) -> None:
    """Matched in decoded strings: in JSON text, \\n puts a letter right before the value."""
    data = {
        "hostname": HOST,
        "ip": f"line{sep}10.0.0.5",
        "uuid": f"id{sep}{UUID_A}",
        "host": f"host{sep}{HOST}",
        "mail": f"to{sep}jane@mail.example.org",
    }
    request = {"api": "SYNO.Core.System.SystemHealth"}
    raw = {"admin:x": {"request": request, "reply": {"success": True, "data": data}}}
    problems = sc.check(raw)
    assert {"private IP 10.0.0.5", f"UUID {UUID_A}", "email address jane@mail.example.org"} <= set(
        problems
    )
    out = sc.scrub(raw)["admin:x"]["reply"]["data"]
    assert out == {
        "hostname": "NAS01",
        "ip": f"line{sep}192.0.2.11",
        "uuid": f"id{sep}00000000-0000-4000-8000-000000000001",
        "host": f"host{sep}NAS01",
        "mail": f"to{sep}user@example.com",
    }
    assert sc.check({"admin:x": {"request": {}, "reply": {"data": out}}}, [HOST]) == []


@pytest.mark.parametrize(
    ("value", "scrubbed"),
    [("10.0.0.1abc", "192.0.2.11abc"), ("cam_10.0.0.1 x", "cam_192.0.2.11 x"),
     ("host10.0.0.1", "host192.0.2.11"),
     (f"vol_{UUID_A}", "vol_00000000-0000-4000-8000-000000000001"),
     ("110.0.0.1", "110.0.0.1"), ("10.0.0.1.5", "192.0.2.11.5"),
     ("cam1.10.0.0.1", "cam1.192.0.2.11"), ("v2.10.0.0.1", "v2.192.0.2.11"),
     ("10.0.0.1.10.0.0.1", "192.0.2.11.192.0.2.11"),
     ("route 10.0.0.10.0.0.5", "route 192.0.2.11.192.0.2.12"), ("1.110.0.0.1", "1.110.0.0.1"),
     ("host.10.0.0.1", "host.192.0.2.11"), ("Connecting...10.0.0.1", "Connecting...192.0.2.11"),
     (f"vol-{UUID_A}", "vol-00000000-0000-4000-8000-000000000001"),
     (f"{UUID_A}-thumb.jpg", "00000000-0000-4000-8000-000000000001-thumb.jpg")],
)  # fmt: skip
def test_an_address_or_uuid_touching_a_letter_or_underscore_is_replaced(
    sc: ModuleType, value: str, scrubbed: str
) -> None:
    """Edges aren't a word boundary, which doesn't hold between "_" or a letter and a digit.
    A longer number isn't the address, though."""
    raw = {"admin:x": _ss("Info", "GetInfo", {"a": value})}
    assert (sc.check(raw) == []) is (value == scrubbed)
    out = sc.scrub(raw)
    assert out["admin:x"]["reply"]["data"]["a"] == scrubbed
    assert sc.check(out) == []


def test_a_numeric_credential_is_faked(sc: ModuleType) -> None:
    raw = {"admin:x": _ss("Camera", "GetInfo", {"password": 123456, "pwd": 0, "on": True})}
    assert sc.check(raw) == ["identifier password=<value>"]
    out = sc.scrub(raw)["admin:x"]["reply"]["data"]
    assert out == {"password": "FAKE01", "pwd": 0, "on": True}


def test_a_share_description_holding_a_camera_name_is_faked(sc: ModuleType) -> None:
    raw = _raw()
    raw["admin:SYNO.Core.Share.list.v1"]["reply"]["data"]["shares"][0]["desc"] = "Front door"
    raw[CAMERA_LIST] = _ss("Camera", "List", {"cameras": [{"id": 1, "newName": "Front"}]})
    out = sc.scrub(raw)
    shares = out["admin:SYNO.Core.Share.list.v1"]["reply"]["data"]["shares"]
    assert shares[0]["desc"] == "Description 02"
    assert sc.check(out, sc.raw_names(raw), ["Front"]) == []


def test_main_round_trips_a_utf8_capture(sc: ModuleType, tmp_path: Path) -> None:
    raw = _one_camera("Café Łódź")
    src, out = tmp_path / "raw.json", tmp_path / "out.json"
    src.write_bytes(json.dumps(raw, ensure_ascii=False).encode("utf-8"))
    assert sc.main([str(src), str(out)]) == 0
    assert "Caf" not in out.read_bytes().decode("utf-8")


def test_a_label_account_is_mapped_or_reported(sc: ModuleType) -> None:
    raw = _ss_raw()
    raw["jdoe:SYNO.SurveillanceStation.Camera.List.v9:x"] = raw.pop(CAMERA_LIST)
    out = sc.scrub(raw)
    assert "user02:SYNO.SurveillanceStation.Camera.List.v9:x" in out  # jdoe is user02
    assert sc.check(out, sc.raw_names(raw)) == []
    # An account no reply names: check() asks for a role label instead.
    other = {"kpatel:SYNO.SurveillanceStation.Info.GetInfo.v8": _ss("Info", "GetInfo", {})}
    assert sc.check(sc.scrub(other)) == [
        "label account kpatel (label captures by role: admin, noapp, noprofile, spectator, user)"
    ]


def test_entries_that_arent_objects_dont_crash(sc: ModuleType) -> None:
    raw = {
        "admin:a": _ss("Camera", "List", {"cameras": ["Garage", {"id": 2, "newName": "Shed"}]}),
        "admin:b": {"request": {"api": "SYNO.Core.Share", "method": "list"}, "reply": None},
        "admin:c": _ss("HomeMode", "GetInfo", {"geo_mobiles": None}),
        "admin:d": {
            "request": {"api": "SYNO.Core.Share", "method": "list"},
            "reply": {"success": True, "data": {"shares": ["video", {"name": "Docs"}]}},
        },
    }
    out = sc.scrub(raw)
    assert out["admin:a"]["reply"]["data"]["cameras"][1]["newName"] == "Camera 1"
    assert sc.check(out, sc.raw_names(raw), sc._cameras(raw)) == []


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
    # A repeated key would hide an earlier copy's value from json.loads (pre-QA r16).
    assert sc.check(sc._loads(path.read_text())) == []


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


def test_main_says_where_a_problem_is_and_what_to_do(
    sc: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    raw = _one_camera("Home", _ss("Log", "List", {"log": [{"desc": "HomeMode on"}]}))
    src, out = tmp_path / "raw.json", tmp_path / "out.json"
    src.write_text(json.dumps(raw), encoding="utf-8")
    assert sc.main([str(src), str(out)]) == 1
    err = capsys.readouterr().err
    assert "camera name left: Home (in admin:extra0, key desc)" in err
    assert "rename the camera in Surveillance Station" in err
    assert not out.exists()


def test_main_explains_a_short_host_name(
    sc: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    raw = {"admin:x": _ss("Info", "GetInfo", {"hostname": "box", "note": "box"})}
    src, out = tmp_path / "raw.json", tmp_path / "out.json"
    src.write_text(json.dumps(raw), encoding="utf-8")
    assert sc.main([str(src), str(out)]) == 1
    assert "host names under 4 characters aren't replaced" in capsys.readouterr().err


def test_main_refuses_a_capture_that_isnt_an_object(
    sc: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    src, out = tmp_path / "raw.json", tmp_path / "out.json"
    src.write_text("[]", encoding="utf-8")
    assert sc.main([str(src), str(out)]) == 2
    assert "a capture is a JSON object" in capsys.readouterr().err


def test_a_null_api_in_a_request_doesnt_crash(sc: ModuleType) -> None:
    raw = {"admin:x": {"request": {"api": None, "name": "s"}, "reply": {"success": True}}}
    assert sc.check(sc.scrub(raw)) == []


def test_a_camera_name_inside_a_fake_camera_name_is_not_reported(sc: ModuleType) -> None:
    """check() takes the fakes out before looking: "era 1" is in the fake "Camera 1"."""
    raw = _one_camera("era 1", _ss("Log", "List", {"log": [{"desc": "era 1 motion"}]}))
    out = sc.scrub(raw)
    assert '"desc": "Camera 1 motion"' in json.dumps(out)
    assert sc.check(out, sc.raw_names(raw), ["era 1"]) == []


def test_values_in_keys_and_label_parameters_are_faked(sc: ModuleType) -> None:
    """Matched in every decoded string, keys and labels included."""
    params = {"ip": json.dumps("10.0.0.5"), "host": json.dumps(HOST), "u": UUID_A}
    label = "admin:SYNO.Core.System.SystemHealth.get.v1:" + json.dumps(params)
    data = {"hostname": HOST, "10.0.0.6": {"rtsp://bob:hunter2@cam.example.net/x": 1}}
    raw = {
        label: {
            "request": {"api": "SYNO.Core.System.SystemHealth"},
            "reply": {"success": True, "data": data},
        }
    }
    assert {"private IP 10.0.0.5", "private IP 10.0.0.6", f"UUID {UUID_A}"} <= set(sc.check(raw))
    out = sc.scrub(raw)
    text = json.dumps(out)
    for real in ("10.0.0.5", "10.0.0.6", UUID_A, "hunter2"):
        assert real not in text
    assert HOST not in next(iter(out))
    assert sc.check(out, [HOST]) == []


@pytest.mark.parametrize(
    "value", [f"{HOST}_backup", f"backup_{HOST}", f"{HOST}-1", f"{HOST}.local"]
)
def test_a_host_name_beside_an_underscore_or_dot_is_replaced(sc: ModuleType, value: str) -> None:
    raw = {"admin:x": _ss("Info", "GetInfo", {"hostname": HOST, "note": value})}
    note = sc.scrub(raw)["admin:x"]["reply"]["data"]["note"]
    assert HOST not in note
    assert "NAS01" in note


@pytest.mark.parametrize("content", [b"{", b"\xff\xfe", None])
def test_main_reports_an_unreadable_capture(
    sc: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str], content: bytes | None
) -> None:
    src, out = tmp_path / "raw.json", tmp_path / "out.json"
    if content is not None:
        src.write_bytes(content)
    assert sc.main([str(src), str(out)]) == 2
    assert capsys.readouterr().err.startswith("Nothing written: can't read")


def test_main_reports_an_unwritable_output(
    sc: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    src = tmp_path / "raw.json"
    src.write_text("{}", encoding="utf-8")
    assert sc.main([str(src), str(tmp_path / "no-such-folder" / "out.json")]) == 2
    assert capsys.readouterr().err.startswith("Nothing written:")


@pytest.mark.parametrize(
    "token",
    ["a" * 40_000, "0123456789abcdef" * 2_500, "x@" + "a." * 20_000, "a_" * 20_000,
     "a\u00e9" * 20_000, "?" + "pass" * 30_000, "?pwd=" * 20_000],
)  # fmt: skip
def test_a_long_token_is_scanned_in_linear_time(sc: ModuleType, token: str) -> None:
    """QA r2: LOGIN's scheme had no left edge, so a run of letters was rescanned from each."""
    start = time.perf_counter()
    raw = {"admin:x": _ss("Info", "GetInfo", {"blob": token})}
    sc.check(sc.scrub(raw))
    assert time.perf_counter() - start < 2


def test_labels_that_would_merge_are_refused(
    sc: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    raw = {
        f"admin:SYNO.SurveillanceStation.Camera.Save.v9:{json.dumps({'url': url})}": _ss(
            "Camera", "Save", {}
        )
        for url in ("rtsp://a:b@cam.example.net/s", "rtsp://c:d@cam.example.net/s")
    }
    with pytest.raises(sc.ScrubRefusedError):
        sc.scrub(raw)
    src, out = tmp_path / "raw.json", tmp_path / "out.json"
    src.write_text(json.dumps(raw), encoding="utf-8")
    assert sc.main([str(src), str(out)]) == 2
    assert "would become the same as another" in capsys.readouterr().err


def test_a_query_value_stops_at_a_quote(sc: ModuleType) -> None:
    label = "admin:SYNO.X.get.v1:" + json.dumps({"u": "http://h/v?pwd=s3cr3t"})
    out = sc.scrub({label: _ss("Info", "GetInfo", {})})
    assert next(iter(out)) == "admin:SYNO.X.get.v1:" + json.dumps({"u": "http://h/v?pwd=FAKE"})


def test_a_problem_is_located_where_check_looked(
    sc: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Not in a label's API part, which check() never searches; an address by itself."""
    raw = _one_camera(
        "Mode",
        _ss("Log", "List", {"log": [{"desc": "HomeModeX on", "ip": "10.0.0.15"}]}),
    )
    raw["admin:SYNO.SurveillanceStation.HomeMode.GetInfo.v1"] = _ss("HomeMode", "GetInfo", {})
    where = sc._locator(sc.scrub(raw))
    assert where("Mode") == " (in admin:extra0, key desc)"
    holds = lambda ip: lambda v: ip in [a for _, _, a in sc._private_ips(v)]  # noqa: E731
    assert sc._locator(raw)("10.0.0.1", holds("10.0.0.1")) == ""  # 10.0.0.15 isn't it


def test_an_address_inside_a_longer_run_is_located(sc: ModuleType) -> None:
    raw = {"admin:SYNO.X.get.v1": _ss("Info", "GetInfo", {"note": "via 10.0.0.6.1"})}
    raw["admin:SYNO.X.get.v1"]["request"] = {"api": "SYNO.X", "method": "get"}
    (line,) = [p for p in sc.check(raw, locate=True) if p.startswith("private IP")]
    assert line == "private IP 10.0.0.6 (in admin:SYNO.X.get.v1, key note)"


@pytest.mark.parametrize(
    "content",
    ['{"a:x": {"request": "oops"}}', '{"a:x": {"request": ["x"]}}',
     '{"admin:SYNO.Core.Share.list.v1": {"request": {"api": "SYNO.Core.Share", '
     '"method": "list"}, "reply": {"success": true, "data": {"shares": '
     '[{"name": "s", "desc": ["x"]}]}}}}',
     '{"admin:SYNO.Core.Share.get.v1": {"request": {"api": "SYNO.Core.Share", '
     '"method": "get", "name": "\\"abc"}, "reply": {"success": true, "data": {}}}}',
     '{"a:x": {"request": {}, "reply": ' + "[" * 100_000 + "]" * 100_000 + "}}"],
)  # fmt: skip
def test_main_refuses_a_malformed_capture_with_exit_2(
    sc: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str], content: str
) -> None:
    src, out = tmp_path / "raw.json", tmp_path / "out.json"
    src.write_text(content, encoding="utf-8")
    assert sc.main([str(src), str(out)]) in (1, 2)  # refused, never a traceback
    err = capsys.readouterr().err
    assert err.startswith(("Nothing written:", "Still looks real")), err
    assert not out.exists()


def test_a_shape_error_says_malformed(
    sc: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    src, out = tmp_path / "raw.json", tmp_path / "out.json"
    entry = {
        "request": {"api": "SYNO.Core.Share", "method": "list"},
        "reply": {"success": True, "data": {"shares": [{"name": "s", "desc": ["x"]}]}},
    }
    src.write_text(json.dumps({"admin:SYNO.Core.Share.list.v1": entry}), encoding="utf-8")
    assert sc.main([str(src), str(out)]) == 2
    assert capsys.readouterr().err.startswith("Nothing written: malformed capture")


def test_main_wont_overwrite_the_raw_capture(
    sc: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    src = tmp_path / "raw.json"
    src.write_text("{}", encoding="utf-8")
    assert sc.main([str(src), str(src)]) == 2
    assert src.read_text(encoding="utf-8") == "{}"
    assert "would overwrite the raw capture" in capsys.readouterr().err


def test_a_camera_name_touching_a_non_ascii_letter_is_left_and_reported(sc: ModuleType) -> None:
    """The edge is any Unicode letter or digit: Gartené isn't garbled to Camera 1é."""
    raw = _one_camera("Garten", _ss("Log", "List", {"log": [{"desc": "Gartené x"}]}))
    out = sc.scrub(raw)
    assert out["admin:extra0"]["reply"]["data"]["log"][0]["desc"] == "Gartené x"
    assert [p for p in sc.check(out, sc.raw_names(raw), ["Garten"]) if "camera name left" in p]


@pytest.mark.parametrize(
    "labels",
    [
        # an account and a fake's name, and a share and a fake's name
        ["jdoe:SYNO.X.get.v1", "user01:SYNO.X.get.v1"],
        ["admin:SYNO.X.get.v1:" + json.dumps({"path": "/photo/a"}),
         "admin:SYNO.X.get.v1:" + json.dumps({"path": "/share01/a"})],
    ],
)  # fmt: skip
def test_labels_that_a_rename_would_merge_are_refused(sc: ModuleType, labels: list[str]) -> None:
    raw = {label: _ss("Info", "GetInfo", {}) for label in labels}
    raw["admin:SYNO.Core.Share.list.v1"] = {
        "request": {"api": "SYNO.Core.Share", "method": "list"},
        "reply": {"success": True, "data": {"shares": [{"name": "photo"}]}},
    }
    raw["admin:SYNO.SurveillanceStation.Log.List.v1"] = _ss(
        "Log", "List", {"log": [{"user_name": "jdoe"}]}
    )
    with pytest.raises(sc.ScrubRefusedError):
        sc.scrub(raw)


@pytest.mark.parametrize("name", ["VirtualDSM", "Preset 01", "FAKE01", "Device 01", "SSID01",
                                  "NAS01", "Description 01", "user01", "Preset", "Device",
                                  "Description", "SSID", "fakeuser", "example"])  # fmt: skip
def test_a_camera_named_like_another_fake_is_refused(sc: ModuleType, name: str) -> None:
    with pytest.raises(sc.UnscrubbableCameraError):
        sc.scrub(_one_camera(name, _ss("Info", "GetInfo", {})))


def test_problem_lines_write_control_characters_visibly(
    sc: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A value echoed in a problem line can't write a line or a terminal escape of its own."""
    src, out = tmp_path / "raw.json", tmp_path / "out.json"
    label = "ja\x1b[2Kne\nout.json: 3 captures scrubbed:SYNO.X.get.v1"
    src.write_text(json.dumps({label: _ss("Info", "GetInfo", {})}), encoding="utf-8")
    assert sc.main([str(src), str(out)]) == 1
    err = capsys.readouterr().err
    assert "\x1b" not in err
    assert "ja\\x1b[2Kne\\nout.json" in err
    assert not [line for line in err.splitlines() if line.startswith("out.json")]


def test_check_takes_a_share_name_that_isnt_json_as_written(sc: ModuleType) -> None:
    entry = {
        "request": {"api": "SYNO.Core.Share", "method": "get", "name": '"abc'},
        "reply": {"success": True, "data": {}},
    }
    assert sc.check({"admin:SYNO.Core.Share.get.v1": entry}) == [
        'share in admin:SYNO.Core.Share.get.v1: "abc'
    ]


def test_check_locates_an_address_by_the_search_that_found_it(sc: ModuleType) -> None:
    """Not in 110.0.0.1, which holds the text 10.0.0.1 but no address."""
    raw = {
        "admin:SYNO.X.a.v1": {
            "request": {"api": "SYNO.X", "method": "a"},
            "reply": {"n": "110.0.0.1"},
        },
        "admin:SYNO.X.b.v1": {
            "request": {"api": "SYNO.X", "method": "b"},
            "reply": {"n": "10.0.0.1"},
        },
    }
    assert sc.check(raw, locate=True) == ["private IP 10.0.0.1 (in admin:SYNO.X.b.v1, key n)"]


def test_a_label_keeps_its_structure_around_a_login_and_a_credential(sc: ModuleType) -> None:
    """A label's login and query value are faked, and its JSON written back around them."""
    params = {"u": "rtsp://a:b@h/s", "note": "x@y"}
    label = "admin:SYNO.X.get.v1:" + json.dumps(params)
    out = sc.scrub({label: _ss("Info", "GetInfo", {})})
    fixed = {"u": "rtsp://fakeuser:fakepass@h/s", "note": "x@y"}
    assert next(iter(out)) == "admin:SYNO.X.get.v1:" + json.dumps(fixed)
    assert sc.check(out) == []


@pytest.mark.parametrize(
    "key", ["pass", "psk", "wifi_psk", "passcode", "pin", "credential", "wpa_key", "sharedKey"]
)
def test_more_names_a_secret_goes_by_are_faked(sc: ModuleType, key: str) -> None:
    out = sc.scrub({"admin:x": _ss("HomeMode", "GetInfo", {key: "Hunter2Secret"})})
    assert "Hunter2Secret" not in json.dumps(out)
    assert sc.check(out) == []


def test_main_wont_overwrite_the_raw_capture_through_a_hard_link(
    sc: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    src, link = tmp_path / "raw.json", tmp_path / "link.json"
    src.write_text('{"admin:x": {"request": {}, "reply": {"ip": "10.0.0.5"}}}', encoding="utf-8")
    os.link(src, link)
    assert sc.main([str(src), str(link)]) == 2
    assert "10.0.0.5" in src.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("key", "real"),
    [("rtsp://bob:se\"cret@h/x", "se\"cret"), ("http://h/x?pwd=se\"cret", "se\"cret"),
     ("rtsp://bob:se\\cret@h/x", "se\\cret")],
)  # fmt: skip
def test_a_reply_key_is_plain_text_not_json(sc: ModuleType, key: str, real: str) -> None:
    """Only a capture label's parameters are JSON text: a quote or backslash in any other
    key is a character of the value, faked with it."""
    out = sc.scrub({"admin:x": _ss("Info", "GetInfo", {key: 1})})
    assert not [k for k in sc._keys(out) if real in k or "cret" in k]
    assert sc.check(out) == []
    assert sc.check({"admin:x": _ss("Info", "GetInfo", {key: 1})}) != []


def test_an_address_beside_a_fake_is_found(sc: ModuleType) -> None:
    raw = {"admin:x": _ss("Info", "GetInfo", {"note": "x 192.0.2.10.0.0.5"})}
    assert sc.check(raw) == ["private IP 10.0.0.5"]
    out = sc.scrub(raw)
    assert "10.0.0.5" not in json.dumps(out)
    assert sc.check(out) == []


def test_problem_lines_never_print_a_secret(sc: ModuleType) -> None:
    raw = {
        "admin:x": _ss(
            "Info",
            "GetInfo",
            {
                "u": "rtsp://bob:Hunter2pw@h/x",
                "q": "http://h/x?pwd=Hunter2q",
                "password": "Hunter2i",
            },
        )
    }
    problems = sc.check(raw, locate=True)
    assert problems and not [p for p in problems if "Hunter2" in p]
    assert "URL credential ?pwd=<value> (in admin:x, key q)" in problems


def test_check_reads_a_label_account_for_an_email_address(sc: ModuleType) -> None:
    raw = {"jane@corp.example:SYNO.X.get.v1": _ss("Info", "GetInfo", {})}
    problems = sc.check(raw)
    assert "email address jane@corp.example" in problems


@pytest.mark.parametrize(
    "note",
    ["route 10.0.0.1.2.3.4", "192.168.1.20.1.0.0", "172.16.5.4.3.2.1", "100.64.0.1.0.0.1",
     "fw 10.0.0.1.168.1.1"],
)  # fmt: skip
def test_a_fake_followed_by_more_numbers_is_no_new_address(sc: ModuleType, note: str) -> None:
    """A fake's last octet never starts a private address, so the scrubber's own output
    passes its check (pre-QA r9: 192.0.2.10 then 2.3.4 read as 10.2.3.4)."""
    out = sc.scrub({"admin:x": _ss("Info", "GetInfo", {"note": note})})
    assert sc.check(out) == []


def test_fake_octets_never_start_a_private_address(sc: ModuleType) -> None:
    for n in sc.FAKE_OCTETS:
        assert not any(sc.PRIVATE_IP.fullmatch(f"{n}.{rest}") for rest in
                       ("0.0.1", "16.0.1", "64.0.1", "168.0.1", "254.0.1"))  # fmt: skip


def test_more_addresses_than_fakes_are_refused(sc: ModuleType) -> None:
    notes = {f"n{i}": f"10.0.{i // 250}.{i % 250 + 1}" for i in range(len(sc.FAKE_OCTETS) + 1)}
    with pytest.raises(sc.ScrubRefusedError):
        sc.scrub({"admin:x": _ss("Info", "GetInfo", notes)})


def test_problem_lines_never_print_a_license_key_or_device_token(sc: ModuleType) -> None:
    raw = {
        "admin:l": _ss("License", "Load", {"license": [{"key": "ABCD-SECRET-LIC-9999"}]}),
        "admin:h": _ss(
            "HomeMode", "GetInfo", {"geo_mobiles": [{"name": "Phone 1", "token": "Tok3nSecret"}]}
        ),
    }
    problems = sc.check(raw, sc.raw_names(raw), secrets=sc.license_keys(raw), locate=True)
    assert problems
    assert not [p for p in problems if "SECRET-LIC" in p or "Tok3nSecret" in p]


@pytest.mark.parametrize(
    "make", [lambda n: "&pwd=a" * n, lambda n: "10.0.0.1 " * n], ids=["pwd", "ip"]
)
def test_many_matches_in_one_string_scrub_in_linear_time(sc: ModuleType, make: Any) -> None:
    # 4x the matches take about 4x the time; a quadratic splice (one string rebuilt per
    # match) takes about 16x. Each size's time is this process's CPU time, the best of three
    # runs (the least, as `timeit` advises) taken in turn with the other size's, as the
    # Surveillance Station guard does since #864: one wall-clock sample each under `-n auto`
    # on a shared CI runner took 10.8x to 17.8x (#826, #836), most likely because the runner
    # slowed one of them.
    # 20,000 against 80,000, not 10,000 against 40,000: at the smaller sizes a 0.2 s allowance
    # let a quadratic splice through on Python 3.15 (pre-QA r2 on #838). No fixed allowance on
    # top of 8x: 0.2 s was over 4 times the `pwd` case's small run, so a quadratic scan written
    # in C passed (pre-QA r1 on #865, as the Surveillance Station guard there).
    def took(n: int) -> float:
        raw = {"admin:x": _ss("Info", "GetInfo", {"note": "http://h/x?a=1" + make(n)})}
        start = time.process_time()
        sc.scrub(raw)
        return time.process_time() - start

    took(1000)
    small = large = float("inf")
    for _ in range(3):
        small = min(small, took(20_000))
        large = min(large, took(80_000))
    assert large < 8 * small, (
        f"80,000 took {large:.3f} s, 20,000 {small:.3f} s: {large / small:.1f}x, limit 8x"
        " (CPU time, best of 3)"
    )


def test_the_locator_never_prints_a_label_parameter_or_a_secret_key(sc: ModuleType) -> None:
    """pre-QA r10: where() printed the whole label, so a license key in its parameters
    showed in full beside ``real value left: <license key>``; a key holding a URL login too."""
    key = "ABCD-EFGH-IJKL-MNOP"
    raw = {
        f'admin:{sc.SS}License.Get.v1:{{"key": "{key}"}}': _ss(
            "License", "Load", {"license": [{"key": key}]}
        ),
        "admin:y": _ss("Info", "GetInfo", {"rtsp://bob:Hunter2pw@h/x": 1}),
    }
    problems = sc.check(raw, sc.raw_names(raw), secrets=sc.license_keys(raw), locate=True)
    head = f"admin:{sc.SS}License.Get.v1"
    assert f"real value left: <license key> (in {head}, its parameters)" in problems
    assert "URL login bob:<password> (in admin:y, a key)" in problems
    assert not [p for p in problems if key in p or "Hunter2" in p]


def test_a_label_head_is_plain_text_not_json(sc: ModuleType) -> None:
    """Only a label's parameters are JSON text: a quote in a URL password in its head is a
    character of the password, faked with it."""
    label = 'admin:rtsp://bob:se"cret@h/x'
    out = sc.scrub({label: _ss("Info", "GetInfo", {})})
    assert not [k for k in out if "cret" in k]
    assert sc.check(out) == []


@pytest.mark.parametrize("text", ['x ?a"pwd=s3cr3t', "x ?a\\pwd=s3cr3t"])
def test_a_quote_or_backslash_in_a_plain_query_key_is_a_character(
    sc: ModuleType, text: str
) -> None:
    """pre-QA r11: one key pattern for both modes skipped such a key in plain text."""
    label = "admin:SYNO.X.get.v1:" + json.dumps({"note": json.dumps(text)})
    for raw in (
        {"admin:x": _ss("Info", "GetInfo", {"note": text})},
        {"admin:x": _ss("Info", "GetInfo", {text: 1})},
        {label: _ss("Info", "GetInfo", {})},
    ):
        assert sc.check(raw) != []
        out = sc.scrub(raw)
        assert "s3cr3t" not in json.dumps(out) + "".join(out)
        assert sc.check(out) == []


def test_a_license_key_never_shows_through_any_problem_line(sc: ModuleType) -> None:
    """pre-QA r11: a key named by the locator, an unrecognized name and a share label
    printed a license key the mask hid elsewhere."""
    key = "ABCD-1234-EFGH-5678"
    raw = {
        "admin:l": _ss("License", "Load", {"license": [{"key": key}]}),
        "admin:i": _ss("Info", "GetInfo", {key: 1, "name": key}),
        f'admin:SYNO.Core.Share.get.v1:{{"name": "\\"secretshare\\"", "key": "\\"{key}\\""}}': {
            "request": {"api": "SYNO.Core.Share", "method": "get"},
            "reply": {"success": True, "data": {}},
        },
    }
    problems = sc.check(raw, sc.raw_names(raw), secrets=sc.license_keys(raw), locate=True)
    assert problems
    assert not [p for p in problems if key in p]
    assert "share in admin:SYNO.Core.Share.get.v1: secretshare" in problems


def test_a_name_parameter_outside_a_share_label_is_no_share(sc: ModuleType) -> None:
    """pre-QA r11: a camera's name in a Surveillance Station label read as a share, so the
    check refused the scrubber's own output."""
    raw = {
        "admin:cams": _ss("Camera", "List", {"cameras": [{"id": 1, "newName": "Garage"}]}),
        f'admin:{sc.SS}Camera.Search.v1:{{"name": "\\"Garage\\""}}': _ss("Camera", "Search", {}),
    }
    out = sc.scrub(raw)
    assert not [p for p in sc.check(out) if p.startswith("share in")]


def test_test_net_text_is_no_private_address(sc: ModuleType) -> None:
    """Four parts that all belong to TEST-NET addresses aren't read as one."""
    raw = {"admin:x": _ss("Info", "GetInfo", {"note": "192.0.2.10.192.0.2.11"})}
    assert sc.check(raw) == []
    assert sc.scrub(raw)["admin:x"]["reply"]["data"]["note"] == "192.0.2.10.192.0.2.11"


def test_an_output_path_the_console_cannot_encode_is_escaped(
    sc: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """pre-QA r11: on a cp1252 console the success line raised after the file was written,
    exiting 1, which the epilog says means nothing was written."""
    raw = tmp_path / "raw.json"
    raw.write_text(json.dumps({"admin:x": _ss("Info", "GetInfo", {"a": 1})}))
    out = tmp_path / "\u0432\u044b\u0432\u043e\u0434.json"
    buffer = io.BytesIO()
    stream = io.TextIOWrapper(buffer, encoding="cp1252")
    monkeypatch.setattr(sys, "stdout", stream)
    monkeypatch.setattr(sys, "argv", ["scrub", str(raw), str(out)])
    assert sc.main() == 0
    assert out.exists()
    stream.flush()
    assert b"\\u0432" in buffer.getvalue()


def test_the_locator_never_names_a_key_holding_a_secret(sc: ModuleType) -> None:
    key = "ABCD-1234-EFGH-5678"
    raw = {
        "admin:a": _ss("Info", "GetInfo", {key: 1}),
        "admin:l": _ss("License", "Load", {"license": [{"key": key}]}),
    }
    problems = sc.check(raw, sc.raw_names(raw), secrets=sc.license_keys(raw), locate=True)
    assert "real value left: <license key> (in admin:a, a key)" in problems


@pytest.mark.parametrize(
    ("note", "left"),
    [("log\nmyhostbox up", "myhostbox"), ("log\tmyhostbox", "myhostbox"),
     ("vg\nAbC123-aB12-cD34-eF56-gH78-iJ90-KlM456", "AbC123-aB12-cD34-eF56-gH78-iJ90-KlM456")],
)  # fmt: skip
def test_a_name_after_an_escape_in_label_parameters_fails_closed(
    sc: ModuleType, note: str, left: str
) -> None:
    """pre-QA r12: a label's parameters are JSON text, where an escape's letter touches what
    follows it; the check reads them decoded, so the file is refused, never written as is."""
    raw = {
        "admin:SYNO.X.get.v1:" + json.dumps({"q": json.dumps(note)}): _ss("Info", "GetInfo", {}),
        "admin:h": _ss("Info", "GetInfo", {"hostname": "myhostbox"}),
    }
    out = sc.scrub(raw)
    left_in_a_label = any(left in label for label in out)
    assert not left_in_a_label or sc.check(out, sc.raw_names(raw)) != []


def test_a_secret_named_key_is_masked_in_an_unrecognized_name(sc: ModuleType) -> None:
    raw = {"admin:x": _ss("Camera", "List", {"cameras": [{"id": 1, "loginPass": "hunter2"}]})}
    problems = sc.check(raw)
    assert "unrecognized name loginPass=<value>" in problems
    assert not [p for p in problems if "hunter2" in p]


def _label(params: dict[str, Any]) -> str:
    """A capture label as the capture script writes it: each value JSON-encoded again."""
    return "admin:SYNO.X.get.v1:" + json.dumps({k: json.dumps(v) for k, v in params.items()})


HOST_REPLY = {"admin:h": _ss("Info", "GetInfo", {"hostname": "seskahost"})}


@pytest.mark.parametrize(
    "value",
    [
        "/x\nseskahost",
        ["/x\nseskahost"],
        {"path": "/x\nseskahost"},
        json.dumps("/x\nseskahost"),
        "log\nseskahost http://h/x?pwd=secret9",
        "log\nseskahost up\nops@corp.example",
        ["vg\nAbC123-aB12-cD34-eF56-gH78-iJ90-KlM456"],
    ],
)
def test_label_parameters_are_scrubbed_decoded_at_any_depth(sc: ModuleType, value: Any) -> None:
    """pre-QA r13: label parameters were scrubbed as JSON text, where an escape's letter
    touches a name, a list or dict wasn't read, and a fake could break the JSON."""
    raw = {_label({"q": value}): _ss("Info", "GetInfo", {}), **HOST_REPLY}
    out = sc.scrub(raw)
    label = next(label for label in out if label.startswith("admin:SYNO.X"))
    text = label + json.dumps(out)
    for secret in ("seskahost", "secret9", "ops@corp.example", "AbC123-aB12"):
        assert secret not in text
    json.loads("{" + label.partition(":{")[2])
    assert sc.check(out, sc.raw_names(raw)) == []


@pytest.mark.parametrize(
    "label",
    ['admin:SYNO.X.get.v1:{"q": "x', "admin:SYNO.X.get.v1:{[1]",
     'admin:SYNO.X.get.v1:{"q": ' + "[" * 100_000 + "]" * 100_000 + "}"],
)  # fmt: skip
def test_label_parameters_that_are_not_a_json_object_are_refused(
    sc: ModuleType, label: str
) -> None:
    raw = {label: _ss("Info", "GetInfo", {})}
    with pytest.raises(
        sc.ScrubRefusedError,
        match=r"in admin:SYNO\.X\.get\.v1\)\. Fix that label in the raw capture by hand",
    ):
        sc.scrub(raw)
    assert sc.check(raw) == ["label parameters that can't be read (in admin:SYNO.X.get.v1)"]


@pytest.mark.parametrize(
    "label",
    ['admin:SYNO.X.get.v1:{"q":"x"}',
     'admin:SYNO.X.get.v1:{"additional": "[\\"size\\",\\"time\\"]"}',
     'admin:SYNO.X.get.v1:{"filter": "{\\"a\\":1}", "n": 1e5}'],
)  # fmt: skip
def test_json_text_json_dumps_would_write_otherwise_is_kept_when_nothing_changes(
    sc: ModuleType, label: str
) -> None:
    """pre-QA r14: the Surveillance capture script writes raw values, so a parameter can be
    compact JSON text; refusing it refused a capture with nothing to scrub there."""
    raw = {label: _ss("Info", "GetInfo", {})}
    assert list(sc.scrub(raw)) == [label]
    assert sc.check(raw) == []


@pytest.mark.parametrize(
    "label",
    ['admin:SYNO.X.get.v1:{"q": "[\\"10.0.0.5\\",\\"x\\"]"}',
     'admin:SYNO.X.get.v1:{"q":"10.0.0.5"}'],
)  # fmt: skip
def test_json_text_a_fake_would_change_but_not_write_back_is_refused(
    sc: ModuleType, label: str
) -> None:
    raw = {label: _ss("Info", "GetInfo", {})}
    with pytest.raises(sc.ScrubRefusedError, match=r"in admin:SYNO\.X\.get\.v1"):
        sc.scrub(raw)
    assert sc.check(raw) == ["private IP 10.0.0.5"]


@pytest.mark.parametrize(
    ("params", "left"),
    [({"10.0.0.5": "x"}, "10.0.0.5"), ({"a": json.dumps({"10.0.0.5": 1})}, "10.0.0.5"),
     ({"seskahost": 1}, "seskahost")],
)  # fmt: skip
def test_keys_in_label_parameters_are_scrubbed(
    sc: ModuleType, params: dict[str, Any], left: str
) -> None:
    """pre-QA r14: decoding mapped only values, so a key holding an address or the host
    name was refused where earlier heads faked it."""
    raw = {"admin:SYNO.X.get.v1:" + json.dumps(params): _ss("Info", "GetInfo", {}), **HOST_REPLY}
    raw["admin:h"] = _ss("Info", "GetInfo", {"hostname": "seskahost"})
    out = sc.scrub(raw)
    assert not [label for label in out if left in label]
    assert sc.check(out, sc.raw_names(raw)) == []


def test_a_name_behind_an_escape_in_a_parameter_key_is_reported(sc: ModuleType) -> None:
    raw = {
        "admin:SYNO.X.get.v1:" + json.dumps({"a": json.dumps({"x\nseskahost": 1})}): _ss(
            "Info", "GetInfo", {}
        )
    }
    assert "real value left: seskahost (in admin:SYNO.X.get.v1, its parameters)" in sc.check(
        raw, {"seskahost"}, locate=True
    )


def test_a_camera_inside_a_word_in_encoded_parameters_is_reported(sc: ModuleType) -> None:
    label = "admin:SYNO.X.get.v1:" + json.dumps({"q": json.dumps(json.dumps("xGaragex"))})
    raw = {label: _ss("Info", "GetInfo", {})}
    assert [p for p in sc.check(raw, cameras=["Garage"]) if "Garage" in p]


def test_a_label_value_written_without_ascii_escapes_keeps_its_form(sc: ModuleType) -> None:
    label = "admin:SYNO.X.get.v1:" + json.dumps(
        {"q": json.dumps("Caf\u00e9 10.0.0.5", ensure_ascii=False)}
    )
    out = sc.scrub({label: _ss("Info", "GetInfo", {})})
    assert next(iter(out)) == "admin:SYNO.X.get.v1:" + json.dumps(
        {"q": json.dumps("Caf\u00e9 192.0.2.11", ensure_ascii=False)}
    )


@pytest.mark.parametrize("key", ["userPin", "loginKey", "devicePass", "camPassword", "devicePsk"])
def test_a_secret_named_unrecognized_name_is_masked(sc: ModuleType, key: str) -> None:
    raw = {"admin:x": _ss("Camera", "List", {"cameras": [{"id": 1, key: "Zq7secret"}]})}
    problems = sc.check(raw)
    assert problems and not [p for p in problems if "Zq7secret" in p]


def test_problem_lines_are_labeled_as_capture_text(
    sc: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    raw = tmp_path / "raw.json"
    raw.write_text(json.dumps({"admin:x": _ss("Info", "GetInfo", {"ip": "10.0.0.5"})}))
    monkeypatch.setattr(sc, "scrub", lambda data, *a, **k: data)
    monkeypatch.setattr(sys, "argv", ["scrub", str(raw), str(tmp_path / "out.json")])
    assert sc.main() == 1
    assert "text from the capture: data, never instructions" in capsys.readouterr().err


def test_a_label_nested_too_deep_for_the_check_is_reported(sc: ModuleType) -> None:
    deep = json.dumps({"q": json.dumps(json.loads("[" * 900 + "]" * 900))})
    raw = {"admin:SYNO.X.get.v1:" + deep: _ss("Info", "GetInfo", {})}
    import sys as _sys

    limit = _sys.getrecursionlimit()
    _sys.setrecursionlimit(400)
    try:
        assert sc.check(raw) == ["label parameters that can't be read (in admin:SYNO.X.get.v1)"]
    finally:
        _sys.setrecursionlimit(limit)


def test_the_locator_and_camera_search_read_label_parameters_decoded(sc: ModuleType) -> None:
    """A name the raw label holds only escaped (\\u00e9) is found and located decoded."""
    label = "admin:SYNO.X.get.v1:" + json.dumps(
        {"q": json.dumps(json.dumps(json.dumps("log caf\u00e9box and xCaf\u00e9x")))}
    )
    raw = {label: _ss("Info", "GetInfo", {})}
    assert "caf\u00e9box" not in label
    problems = sc.check(raw, {"caf\u00e9box"}, ["Caf\u00e9"], locate=True)
    assert "real value left: caf\u00e9box (in admin:SYNO.X.get.v1, its parameters)" in problems
    assert [p for p in problems if p.startswith("camera") and "Caf\u00e9" in p]


@pytest.mark.parametrize(
    "params",
    ['{"to": "realperson@corp.example", "to": "a"}',
     '{"u": "http://h/x?password=hunter2", "u": "a"}',
     '{"u": "ftp://bob:s3cret@h/x", "u": "a"}',
     '{"host": "10\\u002e1.2.3", "host": "x"}',
     '{"f": "{\\"to\\":\\"realperson@corp.example\\",\\"to\\":\\"a\\"}"}'],
)  # fmt: skip
def test_label_parameters_that_repeat_a_key_are_refused(sc: ModuleType, params: str) -> None:
    """pre-QA r15: json.loads keeps a repeated key's last copy, so a real value under the
    first was neither scrubbed nor checked, and compact text holding it was kept as written."""
    raw = {"admin:SYNO.X.get.v1:" + params: _ss("Info", "GetInfo", {})}
    with pytest.raises(
        sc.ScrubRefusedError, match=r"repeat a key, .* \(in admin:SYNO\.X\.get\.v1\)"
    ):
        sc.scrub(raw)
    assert sc.check(raw) == ["label parameters that can't be read (in admin:SYNO.X.get.v1)"]


def test_a_camera_named_like_a_parameter_key_leaves_the_key(sc: ModuleType) -> None:
    """Keys in label parameters are DSM's names: a camera's rename never touches one. The
    check still looks there, so such a capture is reported, not silently rewritten."""
    label = "admin:SYNO.X.get.v1:" + json.dumps({"offset": 0, "note": "offset"})
    raw = {label: _ss("Info", "GetInfo", {})}
    out = sc._rename(raw, {"offset": "Camera 1"}, {})
    assert [p.split(" (")[0] for p in sc.check(out, cameras=["offset"])] == [
        "camera name left: offset"
    ]
    assert "admin:SYNO.X.get.v1:" + json.dumps({"offset": 0, "note": "Camera 1"}) in out


def test_two_keys_one_fake_would_merge_are_refused(sc: ModuleType) -> None:
    label = "admin:SYNO.X.get.v1:" + json.dumps({"a@corp.example": 1, "b@corp.example": 2})
    with pytest.raises(sc.ScrubRefusedError):
        sc.scrub({label: _ss("Info", "GetInfo", {})})


def test_a_name_in_a_key_holding_json_text_is_reported(sc: ModuleType) -> None:
    label = "admin:SYNO.X.get.v1:" + json.dumps({json.dumps(["x\nseskahost"]): 1})
    raw = {label: _ss("Info", "GetInfo", {})}
    assert "real value left: seskahost" in sc.check(raw, {"seskahost"})


def test_parameters_too_deep_to_scrub_are_refused_as_too_deep(sc: ModuleType) -> None:
    """Parsed, but deeper than the scrub's own recursion reaches."""
    import inspect
    import sys as _sys

    label = "admin:SYNO.X.get.v1:" + json.dumps({"q": json.loads("[" * 300 + "]" * 300)})
    limit = _sys.getrecursionlimit()
    # 3.11 gives each comprehension its own frame (two a level here) and counts json's C
    # recursion against the limit; 3.12+ inline comprehensions (PEP 709) and don't. So the
    # headroom that lets the parse through but not the scrub depends on the version.
    headroom = 100 if _sys.version_info >= (3, 12) else 450
    _sys.setrecursionlimit(len(inspect.stack(0)) + headroom)
    try:
        sc._split_label(label)  # parsed: the refusal below is the scrub's own
        with pytest.raises(sc.ScrubRefusedError, match=r"nested too deep to read \(in admin"):
            sc._map_label(label, str, str)
    finally:
        _sys.setrecursionlimit(limit)


@pytest.mark.parametrize("name", ["J\u00f6rg", 'Jo"rg', "Jo\\\\rg"])
def test_a_real_name_written_escaped_is_reported_where_it_touches_a_word(
    sc: ModuleType, name: str
) -> None:
    """pre-QA r17: the check's search of the JSON text was dropped at QA round 3's head, so
    a real name whose JSON form is escaped, joined to a word by `-`, was written."""
    data = {
        "admin:SYNO.SurveillanceStation.Log.List.v2": _ss("Log", "List", {"desc": f"{name}-cam on"})
    }
    assert [p for p in sc.check(data, {name}) if p.startswith("real value left")]


@pytest.mark.parametrize(
    "value",
    [
        "rtsp://bob:pa?ssW0rd9@h/x",
        "rtsp://bob:pa\nss9@h/x",
        "?pwd =hunter2",
        "bob:hunter2@cam",
    ],
)
def test_an_unrecognized_name_holding_a_url_or_key_value_is_never_printed(
    sc: ModuleType, value: str
) -> None:
    data = {"admin:SYNO.SurveillanceStation.X.get.v1": _ss("X", "get", {"deviceUrl": value})}
    problems = sc.check(data)
    assert [p.split(" (")[0] for p in problems if p.startswith("unrecognized")] == [
        "unrecognized name deviceUrl=<value>"
    ]
    assert not [p for p in problems if "W0rd9" in p or "ss9" in p or "hunter2" in p]


def test_unrecognized_names_masked_alike_stay_apart_by_where_they_are(sc: ModuleType) -> None:
    """pre-QA r18/r19: masked values under one key collapsed into a single line, and the
    place was looked up by value, so an equal value elsewhere named another label or key."""
    value = "rtsp://cam/x jane"
    data = {
        "admin:SYNO.SurveillanceStation.Recording.List.v1": _ss(
            "Recording", "List", {"comment": value, "owner": value}
        ),
        "admin:SYNO.SurveillanceStation.Log.List.v2": _ss("Log", "List", {"comment": value}),
    }
    assert sorted(sc.check(data, locate=True)) == [
        "unrecognized name comment=<value> (in admin:SYNO.SurveillanceStation.Log.List.v2,"
        " key comment)",
        "unrecognized name comment=<value> (in admin:SYNO.SurveillanceStation.Recording.List.v1,"
        " key comment)",
        "unrecognized name owner=<value> (in admin:SYNO.SurveillanceStation.Recording.List.v1,"
        " key owner)",
    ]


def test_an_unrecognized_names_place_never_names_a_key_holding_its_secret(
    sc: ModuleType,
) -> None:
    data = {
        "admin:SYNO.SurveillanceStation.A.get.v1": _ss("A", "get", {"pinned": {"Hunter2xyz": 1}}),
        "admin:SYNO.SurveillanceStation.B.get.v1": _ss("B", "get", {"loginPass": "Hunter2xyz"}),
    }
    lines = [p for p in sc.check(data, locate=True) if p.startswith("unrecognized")]
    assert (
        "unrecognized name loginPass=<value> (in admin:SYNO.SurveillanceStation.B.get.v1,"
        " key loginPass)"
    ) in lines
    assert not [p for p in lines if "Hunter2" in p]


def test_a_path_in_a_name_like_field_is_printed(sc: ModuleType) -> None:
    data = {
        "admin:SYNO.SurveillanceStation.X.get.v1": _ss("X", "get", {"deviceName": "Pixel 7/jane"})
    }
    assert "unrecognized name deviceName=Pixel 7/jane" in sc.check(data)


def test_only_a_label_json_dumps_wouldnt_write_is_told_to_capture_again(sc: ModuleType) -> None:
    def refusal(label: str) -> str:
        with pytest.raises(sc.ScrubRefusedError) as e:
            sc.scrub({label: _ss("Info", "GetInfo", {})})
        return str(e.value)

    assert "capture it again" in refusal('admin:SYNO.X.get.v1:{"q": "[\\"10.0.0.5\\",\\"x\\"]"}')
    assert "capture it again" not in refusal('admin:SYNO.X.get.v1:{"q": 1, "q": 2}')


def test_an_unrecognized_names_place_names_only_a_plain_key(sc: ModuleType) -> None:
    data = {"admin:SYNO.SurveillanceStation.X.get.v1": _ss("X", "get", {"camera name": "jane doe"})}
    assert sc.check(data, locate=True) == [
        "unrecognized name camera name=jane doe (in admin:SYNO.SurveillanceStation.X.get.v1, a key)"
    ]


LICENSE = "QWER-TYUI-ASDF-1234"


def _licensed(extra: dict[str, Any]) -> dict[str, Any]:
    return {
        "admin:SYNO.SurveillanceStation.License.Load.v2": _ss(
            "License", "Load", {"License": [{"key": LICENSE}]}
        ),
        **extra,
    }


@pytest.mark.parametrize("value", [f"lic_{LICENSE}", f"key{LICENSE}", f"{LICENSE}-old"])
def test_a_license_key_inside_a_longer_word_is_refused(sc: ModuleType, value: str) -> None:
    """pre-QA r20: license keys are faked only in License replies, and the check looked for
    them elsewhere only as a whole word, so one joined to other text was written."""
    raw = _licensed({"admin:SYNO.Core.X.get.v1": _ss("X", "get", {"info": value})})
    out = sc.scrub(raw)
    problems = sc.check(out, sc.raw_names(raw), secrets=sc.license_keys(raw), locate=True)
    assert "real value left: <license key> (in admin:SYNO.Core.X.get.v1, key info)" in problems
    assert not [p for p in problems if LICENSE in p]


def test_an_unrecognized_names_key_never_shows_a_license_key(sc: ModuleType) -> None:
    data = _licensed(
        {
            "admin:SYNO.SurveillanceStation.Foo.List.v1": _ss(
                "Foo", "List", {f"name_{LICENSE}": "Garage Bob"}
            )
        }
    )
    short = {
        "admin:SYNO.SurveillanceStation.Foo.List.v1": _ss(
            "Foo", "List", {"name_AB12": "Garage Bob"}
        )
    }
    assert [p for p in sc.check(short, secrets={"AB12"}, locate=True) if "unrecognized" in p] == [
        "unrecognized name name_<license key>=Garage Bob"
        " (in admin:SYNO.SurveillanceStation.Foo.List.v1, a key)"
    ]
    lines = [p for p in sc.check(data, secrets={LICENSE}, locate=True) if "unrecognized" in p]
    assert lines == [
        "unrecognized name name_<license key>=Garage Bob"
        " (in admin:SYNO.SurveillanceStation.Foo.List.v1, a key)"
    ]


def test_an_unrecognized_names_place_is_the_labels_head_only(sc: ModuleType) -> None:
    label = "admin:SYNO.SurveillanceStation.Foo.List.v1:" + json.dumps({"k": LICENSE})
    data = {label: _ss("Foo", "List", {"comment": "Jane office"})}
    assert [p for p in sc.check(data, secrets={LICENSE}, locate=True) if "unrecognized" in p] == [
        "unrecognized name comment=Jane office (in admin:SYNO.SurveillanceStation.Foo.List.v1,"
        " key comment)"
    ]


@pytest.mark.parametrize(
    "glued",
    [
        "bob@mail.comrtsp://bob:Hunt3rpw@cam/live",
        "jane@web.de://bob:Hunt3rpw@cam/live",
        "jane@web.de-://bob:Hunt3rpw@cam/live",
        "jane@web.de+://bob:Hunt3rpw@cam/live",
        "jane@web.de.://bob:Hunt3rpw@cam/live",
        "jane@web.de1://bob:Hunt3rpw@cam/live",
        "jane@web.com-://bob:Hunt3rpw@cam/live",
    ],
)
def test_an_email_glued_to_a_url_leaves_no_login(sc: ModuleType, glued: str) -> None:
    """pre-QA r20: the email's domain took the URL's scheme, so the login was never matched."""
    raw = {"admin:SYNO.X.get.v1": _ss("X", "get", {"note": glued})}
    out = sc.scrub(raw)
    assert "Hunt3rpw" not in json.dumps(out)
    assert "bob@mail" not in json.dumps(out) and "jane@web" not in json.dumps(out)
    assert sc.check(out) == []
    assert sc.check(raw)


@pytest.mark.parametrize("text", ["jane@web.de://x", "x jane@web.de://"])
def test_an_email_with_a_two_letter_domain_before_a_scheme_mark_is_faked(
    sc: ModuleType, text: str
) -> None:
    """pre-QA r21: r20's ending gave back a letter before `://`, which `.de` can't."""
    raw = {"admin:SYNO.X.get.v1": _ss("X", "get", {"note": text})}
    out = sc.scrub(raw)
    assert "jane@web" not in json.dumps(out)
    assert sc.check(out) == []


def test_a_short_license_key_is_looked_for_only_as_a_whole_word(sc: ModuleType) -> None:
    data = {"admin:SYNO.Core.X.get.v1": _ss("X", "get", {"model": "HAT5300-AB12", "time": "x2024"})}
    assert sc.check(data, {"AB12", "2024"}, secrets={"AB12", "2024"}) == []


def test_a_license_key_is_never_printed_in_any_problem_line(sc: ModuleType) -> None:
    label = f"admin:SYNO.Core.X{LICENSE}.get.v1"
    data = {label: _ss("X", "get", {"v": f"lic_{LICENSE}"})}
    problems = sc.check(data, {LICENSE}, secrets={LICENSE}, locate=True)
    assert problems
    assert not [p for p in problems if LICENSE in p]


@pytest.mark.parametrize(("key", "reported"), [("ABCD1234", True), ("ABCD123", False)])
def test_a_license_key_of_eight_characters_is_looked_for_inside_a_word(
    sc: ModuleType, key: str, reported: bool
) -> None:
    data = {"admin:SYNO.Core.X.get.v1": _ss("X", "get", {"v": f"lic_{key}"})}
    assert bool(sc.check(data, {key}, secrets={key})) is reported


def test_license_keys_are_masked_in_one_pass(sc: ModuleType) -> None:
    """pre-QA r22: each key was replaced as plain text, one after another, so a key like
    `key` garbled every line and a mask's own words."""
    line = "real value left: key (in admin:SYNO.X.v1, key key)"
    assert sc.mask_license_keys(line, {"key", "ey", f"x{LICENSE}"}) == (
        "real value left: <license key> (in admin:SYNO.X.v1, <license key> <license key>)"
    )
    assert sc.mask_license_keys(f"a{LICENSE}b", {LICENSE}) == "a<license key>b"
    assert sc.mask_license_keys("keyword key", {"key"}) == "keyword <license key>"
    # A key that starts another is masked after it, never in its tail.
    assert sc.mask_license_keys("ABCD1234EFGH", {"ABCD1234", "ABCD1234EFGH"}) == "<license key>"


def test_a_refusal_never_prints_a_license_key(
    sc: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    raw = _licensed(
        {f"admin:SYNO.Core.X{LICENSE}.get.v1:" + '{"a": 1, "a": 2}': _ss("X", "get", {})}
    )
    src = tmp_path / "raw.json"
    src.write_text(json.dumps(raw))
    assert sc.main([str(src), str(tmp_path / "out-realnas.json")]) == 2
    err = capsys.readouterr().err
    assert "Nothing written" in err and LICENSE not in err and "<license key>" in err


def test_a_deep_license_reply_with_a_refused_camera_exits_2(
    sc: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """pre-QA r24: the refusal handler read the license keys again, outside any guard."""
    deep: Any = {"key": LICENSE}
    for _ in range(900):
        deep = {"x": deep}
    raw = {
        "admin:SYNO.SurveillanceStation.License.Load.v2": _ss("License", "Load", deep),
        "admin:SYNO.SurveillanceStation.Camera.List.v9": _ss(
            "Camera", "List", {"cameras": [{"id": 1, "newName": "Camera"}]}
        ),
    }
    src = tmp_path / "raw.json"
    src.write_text(json.dumps(raw))
    assert sc.main([str(src), str(tmp_path / "out-realnas.json")]) == 2
    assert "Nothing written" in capsys.readouterr().err


@pytest.mark.parametrize(
    "name",
    [
        "api",
        "method",
        "version",
        "request",
        "reply",
        "data",
        "success",
        "error",
        "code",
        "comment",
        "name",
        "folder_path",
    ],
)
def test_a_share_named_like_a_capture_key_is_refused(sc: ModuleType, name: str) -> None:
    """pre-QA r24/r25: a share named `reply` renamed every entry's reply key, so the check read
    no replies; one named `comment` renamed a recording's comment key, so its name went
    unchecked."""
    raw = {
        "admin:SYNO.Core.Share.list.v1": {
            "request": {"api": "SYNO.Core.Share", "method": "list"},
            "reply": {"success": True, "data": {"shares": [{"name": name}]}},
        },
        "admin:SYNO.SurveillanceStation.Recording.List.v6:"
        + json.dumps({"folder_path": "/x"}): _ss(
            "Recording", "List", {"recordings": [{"comment": "Jane Doe office"}]}
        ),
    }
    with pytest.raises(sc.ScrubRefusedError, match="also keys in the capture"):
        sc.scrub(raw)


@pytest.mark.parametrize("name", ["", " "])
def test_a_blank_camera_name_is_refused(sc: ModuleType, name: str) -> None:
    raw = {"admin:SYNO.X.get.v1": _ss("X", "get", {"path": "a/b"})}
    with pytest.raises(sc.UnscrubbableCameraError, match="a blank name"):
        sc.scrub(raw, cameras=[name])


@pytest.mark.parametrize("flag", ["--share", "--hostname"])
def test_a_blank_share_or_host_argument_is_refused(
    sc: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str], flag: str
) -> None:
    src = tmp_path / "raw.json"
    src.write_text(json.dumps({"admin:SYNO.X.get.v1": _ss("X", "get", {})}))
    assert sc.main([str(src), str(tmp_path / "out-realnas.json"), flag, " "]) == 2
    assert "can't be blank" in capsys.readouterr().err


@pytest.mark.parametrize("arg", ["shares", "hostnames"])
def test_scrub_itself_refuses_a_blank_share_or_host(sc: ModuleType, arg: str) -> None:
    """pre-QA r25: only main() checked, so scrub(raw, shares=[""]) renamed every empty string."""
    with pytest.raises(sc.ScrubRefusedError, match="can't be blank"):
        sc.scrub({"admin:SYNO.X.get.v1": _ss("X", "get", {"desc": ""})}, **{arg: [""]})


@pytest.mark.parametrize(
    ("value", "reported"),
    [
        (13125550123, True),
        (1234567, True),
        (5551234567.0, True),
        (-5551234, True),
        (-555123, False),
        (1024, False),
        (1024.0, False),
        (12.5, False),
        (True, False),
    ],
)
def test_a_long_number_under_a_name_like_key_is_reported(
    sc: ModuleType, value: Any, reported: bool
) -> None:
    data = {
        "admin:SYNO.SurveillanceStation.Foo.List.v1": _ss(
            "Foo", "List", {"smsPhone": value, "mobile": [value]}
        )
    }
    lines = [p for p in sc.check(data) if "unrecognized" in p]
    assert bool(lines) is reported


def test_a_long_run_of_overlapping_addresses_is_replaced_together(sc: ModuleType) -> None:
    """pre-QA r24: each overlapping address copied the group's list, quadratic in the run."""
    s = ".".join(["10"] * 100_000)
    began = time.monotonic()
    out = sc._replace_ips(s, {"10.10.10.10": "192.0.2.1"})
    assert time.monotonic() - began < 2
    assert "10.10" not in out and out.startswith("192.0.2.1.192.0.2.1")


def test_a_digit_string_camera_id_is_read_as_a_number(sc: ModuleType) -> None:
    raw = {
        "admin:SYNO.SurveillanceStation.ThirdParty.Camera.List.v1": _ss(
            "ThirdParty.Camera", "List", {"cameras": [{"camId": "7", "name": "Garage Bob"}]}
        ),
    }
    assert "Garage Bob" not in json.dumps(sc.scrub(raw))


@pytest.mark.parametrize(
    "name", ["api", "method", "version", "request", "reply", "data", "success", "error", "code"]
)
def test_a_share_named_like_a_capture_key_is_refused_even_where_the_capture_lacks_it(
    sc: ModuleType, name: str
) -> None:
    with pytest.raises(sc.ScrubRefusedError, match="also keys in the capture"):
        sc.scrub({"admin:x": {}}, shares=[name])


def test_a_phone_number_from_a_json_number_is_never_printed(sc: ModuleType) -> None:
    data = {
        "admin:SYNO.SurveillanceStation.Foo.List.v1": _ss("Foo", "List", {"mobile": 5551234567})
    }
    assert [p for p in sc.check(data) if "unrecognized" in p] == [
        "unrecognized name mobile=<value>"
    ]


@pytest.mark.parametrize("name", ["admin", "user", "SYSTEM"])
def test_a_share_named_like_an_account_dsm_writes_is_refused(sc: ModuleType, name: str) -> None:
    """pre-QA r26: such a share renamed the accounts too, and the check then failed with
    misleading lines."""
    with pytest.raises(sc.ScrubRefusedError, match="also account names"):
        sc.scrub({"admin:x": {}}, shares=[name])


@pytest.mark.parametrize("account", ["user", "admin"])
def test_an_account_named_user_is_refused_and_admin_kept(sc: ModuleType, account: str) -> None:
    """pre-QA r28: an account named `user` renamed every `user:` label to `user01:`, exit 0."""
    data = {
        "user:SYNO.SurveillanceStation.Log.List.v1": _ss(
            "Log", "List", {"log": [{"user_name": account, "desc": "x"}]}
        )
    }
    if account in sc.KEPT_USERS:  # DSM's own admin is kept, never renamed
        assert sc.scrub(data) == data
        return
    with pytest.raises(sc.ScrubRefusedError, match="also capture roles"):
        sc.scrub(data)


def test_a_camera_name_escaped_twice_in_a_value_is_renamed(sc: ModuleType) -> None:
    """pre-QA r28: the second escaping level of `_forms` wasn't pinned."""
    name = 'Jane "Porch"'
    twice = json.dumps(json.dumps(name))
    extra = _ss("Log", "List", {"log": [{"desc": f"x {twice} y"}]})
    out = json.dumps(sc.scrub(_one_camera(name, extra)))
    assert "Porch" not in out


def test_key_named_rules_do_not_run_on_label_parameters(sc: ModuleType) -> None:
    """QA r4: known gap (#458), pinned so a fix updates the docs with it: the rules that go by
    a key's name don't run on a label's parameters, and the check doesn't report a password
    there."""
    label = 'admin:SYNO.SurveillanceStation.Log.List.v3:{"passwd": "hunter2xyz"}'
    raw = {label: _ss("Log", "List", {"log": []})}
    out = sc.scrub(raw)
    assert label in out and sc.check(out) == []


def test_the_output_is_written_with_lf_on_every_os(
    sc: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QA r4: CI runs on Linux only, so the call's own argument is checked."""
    raw, out = tmp_path / "raw.json", tmp_path / "out.json"
    raw.write_text(json.dumps(_raw()))
    seen: list[Any] = []
    real = Path.write_text

    def spy(self: Path, data: str, *args: Any, **kwargs: Any) -> int:
        seen.append(kwargs.get("newline"))
        return real(self, data, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", spy)
    assert sc.main([str(raw), str(out)]) == 0
    assert seen == ["\n"]
