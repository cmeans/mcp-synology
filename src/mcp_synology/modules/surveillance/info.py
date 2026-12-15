"""get_surveillance_info and get_home_mode."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from mcp_synology.core.dsm_values import as_dict, dicts
from mcp_synology.core.formatting import format_key_value, notes_block
from mcp_synology.modules.surveillance.guide import HOME, INFO, LICENSE, UNDOCUMENTED
from mcp_synology.modules.surveillance.helpers import (
    HOME_TYPES,
    HOME_WHOLE_WEEK,
    NO_PROFILE,
    PRIVILEGE_ALLOWS,
    PRIVILEGE_NOT_CAPTURED,
    PRIVILEGES,
    RECORD_TYPES,
    Notes,
    call,
    guide_pair,
    inline_fields,
    masked,
    named,
    optional,
    other_fields,
    schedule_pairs,
    shown_items,
    text,
    utc,
    value_text,
)

if TYPE_CHECKING:
    from mcp_synology.core.client import DsmClient

_INFO_KNOWN = {"version", "cameraNumber", "maxCameraSupport", "userPriv", "DSModelName", "serial"}
# Shown first, in this order; then the rest as DSM sends them (#811).
_LICENSE_FIRST = ("key_used", "key_total", "license_num")


def version_text(version: object) -> str:
    v = as_dict(version)
    if not v:
        return value_text(version)
    # Each part as a column writes it: an object's credential members left out (pre-QA r36).
    shown = ".".join("?" if v.get(k) is None else text(v[k]) for k in ("major", "minor", "small"))
    return f"{shown}-{text(v['build'])}" if v.get("build") else shown


def privilege_text(level: object) -> str:
    return named(PRIVILEGES, level, "level")


def no_profile(level: object) -> bool:
    """``userPriv`` 0, read as ``user_priv`` reads it: a whole number, never True or False."""
    return isinstance(level, int) and not isinstance(level, bool) and level == 0


def allows_text(level: object) -> str | None:
    """What the level allows. None when the NAS sent no level, and for no profile, whose
    advice follows the fields."""
    # No line about a level the reply shows as "—" (None or "": `named`).
    if privilege_text(level) == "—" or no_profile(level):
        return None
    if not isinstance(level, int) or isinstance(level, bool):
        return PRIVILEGE_NOT_CAPTURED
    return PRIVILEGE_ALLOWS.get(level, PRIVILEGE_NOT_CAPTURED)


def _license_rows(licenses: list[dict[str, Any]]) -> list[tuple[str, str]]:
    """Each installed license: the guide documents none of its fields, so each is marked;
    its key is never shown (spec, "What's shown")."""
    return [(f"  License {i}", inline_fields(lic, {}) or "—") for i, lic in enumerate(licenses, 1)]


def _license_pairs(lic: dict[str, Any]) -> list[tuple[str, str]]:
    """``License Load``'s fields as one flat list under the guide's own descriptions, as
    the API returns them: nothing says how the counters add up (#811, maintainer)."""
    pairs = [guide_pair(k, lic[k], LICENSE) for k in _LICENSE_FIRST if k in lic]
    pairs.extend(other_fields(lic, {*_LICENSE_FIRST, "license"}, LICENSE))
    pairs.extend(_license_rows(dicts(lic.get("license"))))
    return pairs


@masked
async def get_surveillance_info(client: DsmClient) -> str:
    op = "Get Surveillance Station info"
    info = as_dict(await call(client, op, "Info", "GetInfo"))
    notes = Notes()
    lic = await optional(client, notes, "Licenses", "License", "Load")
    pairs: list[tuple[str, str]] = [
        (
            "Cameras",
            f"{value_text(info.get('cameraNumber'))} added, up to "
            f"{value_text(info.get('maxCameraSupport'))} on this NAS",
        ),
    ]
    pairs.append(("Your privilege", privilege_text(info.get("userPriv"))))
    allows = allows_text(info.get("userPriv"))
    if allows:
        pairs.append(("On the NAS, it allows", allows))
    pairs.append(("Model", value_text(info.get("DSModelName"))))
    pairs.append(("Serial", value_text(info.get("serial"))))
    # DSM spells it `liscenseNumber`; the guide `licenseNumber`. Both would be one line twice.
    known = _INFO_KNOWN | ({"liscenseNumber"} if "licenseNumber" in info else set())
    pairs.extend(other_fields(info, known, INFO))
    if isinstance(lic, dict):
        licenses = _license_pairs(lic)
        pairs.append(("Licenses", "" if licenses else "—"))
        pairs.extend((f"  {label}", shown) for label, shown in licenses)
    text = format_key_value(
        pairs, title=f"Surveillance Station {version_text(info.get('version'))}"
    )
    if no_profile(info.get("userPriv")):
        text += "\n\n" + NO_PROFILE
    return text + notes_block(notes)


# Home Mode fields shown with a label of their own; the rest follow under their names.
_HOME_KNOWN = {
    "on", "reason", "mode_schedule_on", "mode_schedule", "mode_schedule_next_time",
    "onetime_enable_on", "onetime_enable_time", "onetime_disable_on", "onetime_disable_time",
    "rec_schedule_on", "rec_schedule", "notify_on", "streaming_on", "stream_profile",
    "actrule_on", "actrules", "cameras", "io_modules", "geo_lat", "geo_lng", "geo_radius",
    "geo_delay_time", "wifi_ssid", "geo_mobiles", "last_update_time", "notify_event_list",
}  # fmt: skip


def _on_off(value: object) -> str:
    return "on" if value is True else "off" if value is False else value_text(value)


def _all_or_list(value: object) -> str:
    """'-1' is every item (guide's example: cameras '-1'; inferred to mean all)."""
    return "all" if str(value) == "-1" else value_text(value)


def _epoch_or_unset(value: object) -> str:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
        return utc(epoch_seconds(value))
    return "not set"


def _next_switch(value: object) -> str:
    """Only 0 and -1 are captured: a number is a time, any other value shown as sent (r15)."""
    if value in (-1, None):
        return "none"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return utc(epoch_seconds(value))
    return value_text(value)


def _one_time(on: object, at: object) -> str:
    """A one-time switch: ``not set`` with no time, else whether it's on and when."""
    when = _epoch_or_unset(at)
    if when == "not set":
        return "not set" if not on else "on, no time set"
    return f"{_on_off(on)}, at {when}"


def epoch_seconds(value: float) -> float:
    """``last_update_time`` in seconds: microseconds on Surveillance Station 9.3.0 (the
    capture); read by its size, so a version sending milliseconds or seconds isn't shown as
    1970 (pre-QA r7)."""
    if abs(value) >= 1e14:
        return value / 1_000_000
    if abs(value) >= 1e11:
        return value / 1_000
    return value


@masked
async def get_home_mode(client: DsmClient) -> str:
    op = "Get Home Mode"
    home = as_dict(await call(client, op, "HomeMode", "GetInfo"))
    pairs: list[tuple[str, str]] = [
        ("Home Mode", _on_off(home.get("on"))),
        # The guide documents the field but not its values, so the code is shown as sent.
        guide_pair("reason", home.get("reason"), HOME),
    ]
    # The schedule in the guide's words (#811: "Schedule: on" above "Plan: off" read as a
    # contradiction). Shown whether it's on or off: every field DSM sends is (pre-QA r20).
    pairs.append((HOME["mode_schedule_on"], _on_off(home.get("mode_schedule_on"))))
    pairs += schedule_pairs(
        f"  {HOME['mode_schedule']}",
        home.get("mode_schedule"),
        HOME_TYPES,
        indent="    ",
        whole_week=HOME_WHOLE_WEEK,
    )
    pairs.append(
        (f"  {HOME['mode_schedule_next_time']}", _next_switch(home.get("mode_schedule_next_time")))
    )
    for which in ("enable", "disable"):
        if f"onetime_{which}_on" in home:
            # Not in the guide: read from its fields' names and values.
            on, at = home.get(f"onetime_{which}_on"), home.get(f"onetime_{which}_time")
            pairs.append((f"One-time {which}", f"{_one_time(on, at)} {UNDOCUMENTED}"))
    pairs.append(("While on", ""))
    pairs.append(("  Own recording schedule", _on_off(home.get("rec_schedule_on"))))
    pairs += schedule_pairs("    Plan", home.get("rec_schedule"), RECORD_TYPES, indent="      ")
    pairs.append(("  Notifications", _on_off(home.get("notify_on"))))
    events = home.get("notify_event_list")
    if isinstance(events, list):
        pairs.append(("    Notification events", f"{len(events)} set"))
    # Each in the guide's words: the profile list's values aren't documented (#811).
    pairs.append((f"  {HOME['streaming_on']}", _on_off(home.get("streaming_on"))))
    pairs.append((f"  {HOME['stream_profile']}", value_text(home.get("stream_profile"))))
    pairs.append(("  Action rules", f"{_on_off(home.get('actrule_on'))} "
                  f"({_all_or_list(home.get('actrules'))})"))  # fmt: skip
    pairs.append(("  Cameras", _all_or_list(home.get("cameras"))))
    pairs.append(("  I/O modules", _all_or_list(home.get("io_modules"))))

    lat, lng = home.get("geo_lat"), home.get("geo_lng")
    pairs.append(("Home location", "not set" if not lat and not lng
                  else f"{value_text(lat)}, {value_text(lng)}"))  # fmt: skip
    pairs.append(("  Geofence radius", f"{value_text(home.get('geo_radius'))} m"))
    pairs.append(("  Geofence delay", f"{value_text(home.get('geo_delay_time'))} s"))
    pairs.append(("Wi-Fi network", value_text(home.get("wifi_ssid")) if home.get("wifi_ssid")
                  else "not set"))  # fmt: skip
    for i, mobile in enumerate(dicts(home.get("geo_mobiles")), 1):
        pairs.append(
            (
                f"Phone {i}",
                ", ".join(f"{k}: {value_text(v)}" for k, v in shown_items(mobile)) or "—",
            )
        )
    updated = home.get("last_update_time")
    if isinstance(updated, (int, float)) and not isinstance(updated, bool):
        # Not in the guide; microseconds (verified: 1793638804474778); 0 or less is "not set".
        pairs.append(("Last changed", f"{_epoch_or_unset(updated)} {UNDOCUMENTED}"))
    elif updated is not None:
        pairs.append(("Last changed", f"{value_text(updated)} {UNDOCUMENTED}"))
    pairs.extend(other_fields(home, _HOME_KNOWN, HOME))
    return format_key_value(pairs, title="Home Mode")
