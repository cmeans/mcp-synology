"""Scrub a real NAS's DSM captures before they go into the repo (#428).

Captures from the maintainer's own NAS become test fixtures and spec examples, so they
must not carry anything that identifies that NAS or its contents. This replaces, with
recognizable fakes of the same shape (the same fake everywhere a value appears):

- identifiers in fields named like ``serial``, ``unique_key`` or ``mac``/``macs``, and
  credentials in fields named like a password, passphrase, secret, token, auth key or API
  key, or ``camPath`` (a camera's stream URL, which can hold its login) (strings, or lists
  of strings): ``FAKE`` padded with digits;
- UUIDs, standard (``8-4-4-4-12``) and LVM-style (``6-4-4-4-4-4-6``), anywhere;
- shared-folder names, taken from every ``SYNO.Core.Share list`` reply in the file plus
  ``--share`` names: ``share01``, ``share02``, ... wherever a whole string, a path segment
  (``/volume1/<share>/...``) or a JSON-quoted request parameter, capture labels included;
- shared-folder descriptions, in the share entries themselves: ``Description NN`` (empty
  ones stay empty; a description that happens to equal another field, such as a USB
  stick's vendor, leaves that field alone);
- the hostname (from ``SYNO.Core.System.SystemHealth get``, ``SYNO.Core.Network get``'s
  ``server_name`` and ``SYNO.SurveillanceStation.Info GetInfo``, plus ``--hostname``), as
  a whole word in any string, case-insensitively: ``NAS01``;
- private IPv4 addresses (10/8, 172.16/12, 192.168/16, and 100.64/10, the carrier-grade
  NAT range Tailscale uses): ``192.0.2.N`` (TEST-NET-1). IPv6 addresses (ULA ``fd00::/8``,
  link-local ``fe80::/10``) aren't handled yet; none has appeared in a capture so far.

Surveillance Station captures (#238) add:

- camera names, from ``Camera List`` (``newName``, ``id``) and ``ThirdParty.Camera List``
  (``name``, ``camId``), plus ``--camera``: ``Camera N``, numbered by each camera's lowest
  ID, in one pass wherever no letter or digit touches them, in string values and the
  parameters of capture labels (log text, recording folders and file names), never in a
  key, an ``api`` or ``method`` value, or a label's API part;
- account names: log entries' ``user_name`` and cameras' login ``userName``: ``userNN``,
  also as a whole word in any such string (``SYSTEM`` and the factory login ``admin`` stay);
- Home Mode's Wi-Fi network (``wifi_ssid``: ``SSID01``), location (``geo_lat`` and
  ``geo_lng``: ``FAKE_GEO``) and phones (``geo_mobiles``: ``Device NN``, other values
  ``FAKENN`` or the phone's number); unset values (an empty string, 0) stay unset;
- license keys other than ``default`` (``License Load``): ``FAKE`` padded with digits;
- PTZ preset names: ``Preset NN``.

``check()`` also fails closed on Surveillance Station replies: in any name-like field
(``NAMEISH``, a recording's ``comment`` included), once the fakes (``FAKE_MARK``) and DSM's
own words (``DSM_NAMES``) are taken out, no word may be left but the few DSM writes into
file names (``FILE_WORDS``). So a field a newer version adds, or a real name beside a
fake, is reported rather than written. Still not handled: public IP addresses and DDNS or
QuickConnect names (#805), and a name only in free text that no rule reads (a deleted
camera's: pass it as ``--camera``).

Run it on every real-NAS capture before writing it under ``tests/``, as
``<name>-realnas.json``: the guard test checks every file named that way, and fails on
any fixture that names a real Synology model without it. ``check()`` (used by
``tests/scripts/test_scrub_nas_capture.py`` on every real-NAS fixture) fails on anything
that still looks real; given the raw names it also proves none of them is left.

    python scripts/scrub_nas_capture.py RAW.json OUT.json [--share NAME ...] [--hostname H]
        [--camera NAME ...]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

UUID_STD = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)
UUID_LVM = re.compile(r"\b[0-9A-Za-z]{6}(?:-[0-9A-Za-z]{4}){5}-[0-9A-Za-z]{6}\b")
PRIVATE_IP = re.compile(
    r"\b(?:10\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01])|192\.168"
    r"|100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7]))\.\d{1,3}\.\d{1,3}\b"
)
ID_KEY = re.compile(
    r"serial|unique_key|^macs?$|_macs?$|^mac_|^campath$|passw|pwd|secret|passphrase|token"
    r"|auth_?key|api_?key",
    re.IGNORECASE,
)
LABEL_NAME = re.compile(r'"name": "\\"(.*?)\\""')
SS = "SYNO.SurveillanceStation."
USER_KEYS = {"user_name", "userName"}
KEPT_USERS = {"SYSTEM", "admin"}

FAKE_UUID_STD = re.compile(r"^00000000-0000-4000-8000-\d{12}$")
FAKE_UUID_LVM = re.compile(r"^FAKE00(?:-0000){5}-\d{6}$")
FAKE_SHARE = re.compile(r"^share\d{2}$")
FAKE_HOSTS = {"NAS01", "VirtualDSM"}
FAKE_CAMERA = re.compile(r"^Camera \d+$")
FAKE_USER = re.compile(r"^user\d{2,}$")
FAKE_GEO = (12.3456, 65.4321)
# What check() accepts in a Surveillance Station reply's name-like field: once its fakes and
# DSM's own words are taken out, no word may be left but the few DSM writes into file names.
# So a field a newer version adds, a name under a key the rules don't know, or a real name
# beside a fake ("Camera 1 and Jane's office") fails the check rather than being written.
NAMEISH = re.compile(r"name|user|owner|account|ssid|login|nick|phone|mobile|device|comment", re.I)
NOT_NAMEISH = {"DSModelName", "productName"}
FAKE_MARK = re.compile(
    r"Camera \d+|(?<![A-Za-z0-9])user\d{2,}(?![A-Za-z0-9])|NAS01|Device \d{2,}|SSID\d{2}"
    r"|Preset \d{2,}|FAKE\d+"
)
DSM_NAMES = re.compile(r"\b(?:SYSTEM|admin|Local host|DiskStation)\b")
# Words DSM itself writes into recording and snapshot file names (20261201PM/<camera>-...-7.mp4,
# <camera>-...-Cam-4-Type-0.jpg).
FILE_WORDS = {"AM", "PM", "mp", "jpg", "jpeg", "Cam", "Type", "avi", "mkv", "mov"}
UNKNOWN_SHARE = re.compile(r"^no-such-")


def _walk(o: Any, fn: Callable[[str, Any], Any], key: str = "") -> Any:
    """Rebuild ``o``, passing every scalar to ``fn`` with the nearest dict key above it."""
    if isinstance(o, dict):
        return {k: _walk(v, fn, k) for k, v in o.items()}
    if isinstance(o, list):
        return [_walk(x, fn, key) for x in o]
    return fn(key, o)


def _share_entries(data: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for entry in data.values():
        req, reply = entry.get("request", {}), entry.get("reply", {})
        is_list = req.get("api") == "SYNO.Core.Share" and req.get("method") == "list"
        if is_list and reply.get("success"):
            out.extend(reply.get("data", {}).get("shares", []))
    return out


def _replies(data: dict[str, Any], api: str, method: str | None = None) -> list[dict[str, Any]]:
    """The ``data`` of every successful reply from ``api`` (and ``method``, if given)."""
    out: list[dict[str, Any]] = []
    for entry in data.values():
        if not isinstance(entry, dict):
            continue
        req, reply = entry.get("request") or {}, entry.get("reply") or {}
        if req.get("api") != api or (method and req.get("method") != method):
            continue
        if isinstance(reply, dict) and reply.get("success") and isinstance(reply.get("data"), dict):
            out.append(reply["data"])
    return out


def _hostnames(data: dict[str, Any]) -> set[str]:
    hosts: set[str] = set()
    for api, key in (
        ("SYNO.Core.System.SystemHealth", "hostname"),
        (SS + "Info", "hostname"),
        ("SYNO.Core.Network", "server_name"),
    ):
        for reply in _replies(data, api):
            host = reply.get(key)
            if isinstance(host, str) and host:
                hosts.add(host)
    return hosts - FAKE_HOSTS


def _cameras(data: dict[str, Any]) -> dict[str, int]:
    """Each camera name in a capture, with its camera ID (the lowest, if it has several)."""
    named: dict[str, int] = {}
    for api, key in ((SS + "Camera", "newName"), (SS + "ThirdParty.Camera", "name")):
        for reply in _replies(data, api, "List"):
            for cam in reply.get("cameras") or []:
                # Camera List says "id"; ThirdParty.Camera List says "camId".
                name, cid = cam.get(key), cam.get("id", cam.get("camId"))
                if isinstance(cid, str) and cid.isascii() and cid.isdigit():
                    cid = int(cid)
                if isinstance(name, str) and name and isinstance(cid, int):
                    named[name] = min(cid, named.get(name, cid))
    return named


def _users(data: dict[str, Any]) -> set[str]:
    """Account names in a capture: log entries' ``user_name``, cameras' login ``userName``."""
    users: set[str] = set()

    def note(key: str, value: Any) -> Any:
        if key in USER_KEYS and isinstance(value, str) and value.strip():
            users.add(value)
        return value

    for entry in data.values():
        if isinstance(entry, dict) and str((entry.get("request") or {}).get("api")).startswith(SS):
            _walk(entry.get("reply"), note)
    return users - KEPT_USERS - {u for u in users if FAKE_USER.match(u)}


def _home_mode_private(home: dict[str, Any]) -> list[tuple[str, str]]:
    """Home Mode's set Wi-Fi network, location and phones, as (kind, value) pairs."""
    found: list[tuple[str, str]] = []
    ssid = home.get("wifi_ssid")
    if isinstance(ssid, str) and ssid and ssid != "SSID01":
        found.append(("Wi-Fi network", ssid))
    lat, lng = home.get("geo_lat"), home.get("geo_lng")
    if (lat or lng) and (lat, lng) != FAKE_GEO:
        found.append(("location", f"{lat},{lng}"))
    for phone in home.get("geo_mobiles") or []:
        if isinstance(phone, dict):
            name = phone.get("name")
            if isinstance(name, str) and name and not name.startswith("Device "):
                found.append(("Home Mode device", name))
    return found


def _presets_and_keys(data: dict[str, Any]) -> set[str]:
    """PTZ preset names and license keys other than ``default``."""
    found: set[str] = set()
    for ptz in _replies(data, SS + "PTZ"):
        for preset in ptz.get("presets") or []:
            name = preset.get("name") if isinstance(preset, dict) else None
            if isinstance(name, str) and name.strip() and not name.startswith("Preset "):
                found.add(name)

    def note(key: str, value: Any) -> Any:
        if key == "key" and isinstance(value, str) and value not in ("", "default"):
            found.add(value)
        return value

    for reply in _replies(data, SS + "License"):
        _walk(reply, note)
    return {v for v in found if not v.startswith("FAKE")}


def raw_names(data: dict[str, Any]) -> set[str]:
    """Every private string a raw capture file holds that check() looks for anywhere: share
    names and descriptions, hostnames, camera and account names, Home Mode's Wi-Fi network
    and phones, PTZ preset names and license keys.

    A description that DSM copied from another field (a USB share is described with the
    stick's vendor) isn't private and stays out.
    """
    entries = _share_entries(data)
    elsewhere: set[str] = set()

    def note(key: str, value: Any) -> Any:
        if key != "desc" and isinstance(value, str):
            elsewhere.add(value)
        return value

    _walk(data, note)
    home = [
        value
        for reply in _replies(data, SS + "HomeMode")
        for kind, value in _home_mode_private(reply)
        if kind != "location"  # numbers: check() reports the pair itself
    ]
    return (
        {s["name"] for s in entries if s.get("name")}
        | {s["desc"] for s in entries if s.get("desc") and s["desc"] not in elsewhere}
        | _hostnames(data)
        | (set(_cameras(data)) - {n for n in _cameras(data) if FAKE_CAMERA.match(n)})
        | _users(data)
        | set(home)
        | _presets_and_keys(data)
    )


def _scrub_surveillance(data: dict[str, Any]) -> None:
    """Fake Home Mode's network, location and phones, PTZ preset names and license keys."""
    for home in _replies(data, SS + "HomeMode"):
        if isinstance(home.get("wifi_ssid"), str) and home["wifi_ssid"]:
            home["wifi_ssid"] = "SSID01"
        if home.get("geo_lat") or home.get("geo_lng"):
            home["geo_lat"], home["geo_lng"] = FAKE_GEO
        for i, phone in enumerate(home.get("geo_mobiles") or [], 1):
            if isinstance(phone, dict):
                for key, value in phone.items():
                    if key == "name" and isinstance(value, str) and value:
                        phone[key] = f"Device {i:02d}"
                    elif isinstance(value, str) and value:
                        phone[key] = f"FAKE{i:02d}"
                    elif isinstance(value, int) and not isinstance(value, bool) and value:
                        phone[key] = i
    for ptz in _replies(data, SS + "PTZ"):
        for i, preset in enumerate(ptz.get("presets") or [], 1):
            if isinstance(preset, dict) and isinstance(preset.get("name"), str):
                preset["name"] = f"Preset {i:02d}"
    keys: dict[str, str] = {}

    def on_key(key: str, value: Any) -> Any:
        if key == "key" and isinstance(value, str) and value not in ("", "default"):
            keys.setdefault(value, "FAKE" + str(len(keys) + 1).zfill(max(len(value) - 4, 2)))
            return keys[value]
        return value

    for entry in data.values():
        if isinstance(entry, dict) and (entry.get("request") or {}).get("api") == SS + "License":
            entry["reply"] = _walk(entry.get("reply"), on_key)


def _forms(old: str, new: str) -> list[tuple[str, str]]:
    """``old`` and ``new`` as written plainly and at each level of JSON escaping a value can
    sit at (a JSON-quoted request parameter, and that parameter inside a capture label)."""
    pairs = [(old, new)]
    for _ in range(2):
        old, new = json.dumps(old)[1:-1], json.dumps(new)[1:-1]
        pairs.append((old, new))
    return list(dict.fromkeys(pairs))


def _rename(
    data: dict[str, Any], cam_map: dict[str, str], user_map: dict[str, str]
) -> dict[str, Any]:
    """Camera names anywhere in a string (DSM builds folder and file names from them) and
    account names as whole words, in values and capture labels, never in other keys."""

    def one_pass(mapping: dict[str, str], edge: str) -> Callable[[str], str]:
        """Replace every name in one pass, longest first, never inside a longer word (so a
        fake isn't replaced again, and `Cam` leaves `Camera` alone)."""
        forms = dict(pair for old, new in mapping.items() for pair in _forms(old, new))
        if not forms:
            return lambda text: text
        alts = "|".join(re.escape(o) for o in sorted(forms, key=len, reverse=True))
        pattern = re.compile(rf"(?<!{edge})(?:{alts})(?!{edge})")
        return lambda text: pattern.sub(lambda m: forms[m[0]], text)

    # A camera name sits in DSM's file names between digits and dashes; an account name is
    # a whole word.
    cams = one_pass(cam_map, "[A-Za-z0-9]")
    users = one_pass(user_map, r"[\w-]")

    def fix(text: str) -> str:
        return users(cams(text))

    def on_value(key: str, value: Any) -> Any:
        # The API and method names are DSM's, never a camera's or a user's.
        return fix(value) if isinstance(value, str) and key not in ("api", "method") else value

    def fix_label(label: str) -> str:
        # A label is <account>:<api>.<method>.v<N>[:<params>]; only the params are data.
        head, sep, params = label.partition(":{")
        return head + sep + fix(params) if sep else label

    return {fix_label(label): _walk(entry, on_value) for label, entry in data.items()}


def scrub(
    data: dict[str, Any],
    shares: Iterable[str] = (),
    hostnames: Iterable[str] = (),
    cameras: Iterable[str] = (),
) -> dict[str, Any]:
    """Return a scrubbed copy of a capture file's ``{label: {request, reply}}`` mapping."""
    entries = _share_entries(data)
    names = sorted({s["name"] for s in entries if s.get("name")} | set(shares))
    share_map = {n: f"share{i:02d}" for i, n in enumerate(names, 1)}
    descs = sorted({s["desc"] for s in entries if s.get("desc")})
    desc_map = {d: f"Description {i:02d}" for i, d in enumerate(descs, 1)}
    hosts = sorted(_hostnames(data) | set(hostnames), key=len, reverse=True)
    by_id = _cameras(data)
    extra = sorted(set(cameras) - set(by_id))
    cam_order = sorted(by_id, key=lambda n: (by_id[n], n)) + extra
    # A camera already named like a fake keeps its name, and its number isn't reused.
    taken = {n for n in cam_order if FAKE_CAMERA.match(n)}
    free = (f"Camera {i}" for i in range(1, len(cam_order) + len(taken) + 1))
    cam_map = {n: next(f for f in free if f not in taken) for n in cam_order if n not in taken}
    user_map = {u: f"user{i:02d}" for i, u in enumerate(sorted(_users(data)), 1)}

    ids: dict[str, str] = {}

    def on_scalar(key: str, value: Any) -> Any:
        if isinstance(value, str) and value.strip() and ID_KEY.search(key):
            if value not in ids:
                ids[value] = "FAKE" + str(len(ids) + 1).zfill(max(len(value) - 4, 2))
            return ids[value]
        return value

    data = _walk(data, on_scalar)
    _scrub_surveillance(data)
    data = _rename(data, cam_map, user_map)
    # Descriptions: only in the share entries, so a value that merely equals one elsewhere
    # (DSM names a USB share after the stick's vendor) is left alone.
    for entry in data.values():
        req, reply = entry.get("request", {}), entry.get("reply", {})
        if req.get("api") == "SYNO.Core.Share" and req.get("method") == "list":
            for s in reply.get("data", {}).get("shares", []) if reply.get("success") else []:
                if s.get("desc"):
                    s["desc"] = desc_map[s["desc"]]

    text = json.dumps(data, sort_keys=True)
    replacements: dict[str, str] = {}
    for m in sorted(set(UUID_STD.findall(text))):
        replacements[m] = f"00000000-0000-4000-8000-{len(replacements) + 1:012d}"
    for i, m in enumerate(sorted(set(UUID_LVM.findall(text))), 1):
        replacements[m] = f"FAKE00-0000-0000-0000-0000-0000-{i:06d}"
    for i, m in enumerate(sorted(set(PRIVATE_IP.findall(text))), 10):
        replacements[m] = f"192.0.2.{i}"
    # One pass, each match whole: replaced one by one, 10.0.0.10 would also rewrite the
    # start of 10.0.0.100.
    if replacements:
        pattern = "|".join(re.escape(k) for k in sorted(replacements, key=len, reverse=True))
        text = re.sub(rf"(?<!\w)(?:{pattern})(?!\w)", lambda m: replacements[m[0]], text)
    for host in hosts:
        if len(host) >= 4:
            text = re.sub(rf"(?i)\b{re.escape(host)}\b", "NAS01", text)

    # Share names: a whole JSON string (a value or a key), a path segment, and each level
    # of JSON escaping a name can sit at (a JSON-quoted request parameter, and that
    # parameter inside a capture label).
    for old, new in sorted(share_map.items(), key=lambda kv: -len(kv[0])):
        q_old, q_new = json.dumps(old), json.dumps(new)
        for _ in range(3):
            text = text.replace(q_old, q_new)
            q_old, q_new = json.dumps(q_old)[1:-1], json.dumps(q_new)[1:-1]
        seg = re.escape(json.dumps(old)[1:-1])
        text = re.sub(rf"(?<=/){seg}(?=[/\\\"])", json.dumps(new)[1:-1], text)
    scrubbed: dict[str, Any] = json.loads(text)
    return scrubbed


def check(data: dict[str, Any], real: Iterable[str] = ()) -> list[str]:
    """Everything in a scrubbed file that still looks real (empty when clean).

    ``real`` adds known private strings (from ``raw_names()`` of the raw file), any
    occurrence of which is a problem.
    """
    problems: list[str] = []
    text = json.dumps(data)
    problems += [f"UUID {u}" for u in set(UUID_STD.findall(text)) if not FAKE_UUID_STD.match(u)]
    problems += [f"LVM UUID {u}" for u in set(UUID_LVM.findall(text)) if not FAKE_UUID_LVM.match(u)]
    problems += [f"private IP {ip}" for ip in set(PRIVATE_IP.findall(text))]

    def on_scalar(key: str, value: Any) -> Any:
        if not isinstance(value, str) or not value.strip():
            return value
        if ID_KEY.search(key) and not value.startswith("FAKE"):
            problems.append(f"identifier {key}={value}")
        if key == "share_name" and not FAKE_SHARE.match(value):
            problems.append(f"share {value}")
        return value

    _walk(data, on_scalar)
    for s in _share_entries(data):
        if not FAKE_SHARE.match(s.get("name", "")):
            problems.append(f"share {s.get('name')}")
        if s.get("desc") and not s["desc"].startswith("Description "):
            problems.append(f"share description of {s.get('name')}")
    for label, entry in data.items():
        req = entry.get("request", {})
        names = LABEL_NAME.findall(label)
        name = req.get("name")
        if isinstance(name, str) and req.get("api", "").startswith("SYNO.Core.Share"):
            names.append(json.loads(name) if name.startswith('"') else name)
        problems += [
            f"share in {label}: {n}"
            for n in names
            if not FAKE_SHARE.match(n) and not UNKNOWN_SHARE.match(n)
        ]
    problems += [f"hostname {h}" for h in _hostnames(data)]
    problems += [f"camera name {n}" for n in _cameras(data) if not FAKE_CAMERA.match(n)]
    problems += [f"user name {u}" for u in _users(data)]
    for home in _replies(data, SS + "HomeMode"):
        problems += [f"{kind} {value}" for kind, value in _home_mode_private(home)]

    def on_license(key: str, value: Any) -> Any:
        real = isinstance(value, str) and value not in ("", "default") and value[:4] != "FAKE"
        if key == "key" and real:
            problems.append(f"license key {value}")
        return value

    for reply in _replies(data, SS + "License"):
        _walk(reply, on_license)

    def on_name(key: str, value: Any) -> Any:
        if (
            isinstance(value, str)
            and value.strip()
            and NAMEISH.search(key)
            and key not in NOT_NAMEISH
            and not key.endswith("Version")
            and set(re.findall(r"[A-Za-z]+", DSM_NAMES.sub("", FAKE_MARK.sub("", value))))
            - FILE_WORDS
        ):
            problems.append(f"unrecognized name {key}={value}")
        return value

    for entry in data.values():
        if isinstance(entry, dict) and str((entry.get("request") or {}).get("api")).startswith(SS):
            _walk(entry.get("reply"), on_name)
    for value in real:
        escaped = json.dumps(value)[1:-1]
        if re.search(rf"(?<![\w-]){re.escape(value)}(?![\w-])", text) or (
            escaped != value and escaped in text
        ):
            problems.append(f"real value left: {value}")
    return sorted(set(problems))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("raw", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--share", action="append", default=[], help="another share name to replace")
    ap.add_argument("--hostname", action="append", default=[], help="another hostname to replace")
    ap.add_argument("--camera", action="append", default=[], help="another camera name to replace")
    args = ap.parse_args(argv)
    raw = json.loads(args.raw.read_text())
    data = scrub(raw, args.share, args.hostname, args.camera)
    extra = set(args.share) | set(args.hostname) | set(args.camera)
    problems = check(data, raw_names(raw) | extra)
    if problems:
        print("Still looks real; nothing written:", *problems, sep="\n  ", file=sys.stderr)
        return 1
    args.out.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n")
    print(f"{args.out}: {len(data)} captures scrubbed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
