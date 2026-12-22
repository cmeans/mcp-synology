"""list_cameras, get_camera and get_camera_image."""

from __future__ import annotations

import errno
import logging
import os
import re
import time
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING, Any

from mcp_synology.core.display import shown_local, shown_local_beside
from mcp_synology.core.dsm_values import as_dict, dicts
from mcp_synology.core.errors import DsmReplyError, ErrorCode, SynologyError
from mcp_synology.core.formatting import (
    SAVED_FILE_NOTES,
    NoSuggestion,
    error_response,
    forges,
    format_key_value,
    format_size,
    format_table,
    notes_block,
    synology_error_response,
)
from mcp_synology.core.local_names import file_name_key, shell_safe_name
from mcp_synology.core.local_paths import refuse_outside_roots
from mcp_synology.modules.surveillance.guide import (
    CAMERA,
    CAMERA_DETAIL,
    CAMERA_VALUES,
    CAPABILITY,
    CAPABILITY_VALUES,
    MD_PARAM,
    MOTION,
    PRESET,
    PTZ,
    STREAM,
    STREAM_VALUES,
    UNDOCUMENTED,
)
from mcp_synology.modules.surveillance.helpers import (
    CAMERA_STATUS,
    RECORD_TYPES,
    VERSIONS,
    Notes,
    address,
    api_name,
    brand_model,
    cameras_or_refuse,
    codec,
    inline_fields,
    kept,
    mask_reply,
    masked,
    named,
    optional,
    other_fields,
    pre_post,
    refuse_permission,
    resolve_cameras,
    resolve_cameras_and_list,
    schedule_pairs,
    text,
    utc_stamp,
    value_text,
)

if TYPE_CHECKING:
    from mcp_synology.core.client import DsmClient

logger = logging.getLogger(__name__)


# The name a camera falls back to (`local_name`); no camera's own name is written that way.
_FALLBACK = re.compile(r"camera-[0-9]+")


def _row(cam: dict[str, Any]) -> list[str]:
    return [
        value_text(cam.get("id")),
        text(cam.get("newName")),
        named(CAMERA_STATUS, cam.get("status")),
        brand_model(cam),
        address(cam),
        codec(cam.get("videoCodec")),
        pre_post(cam),
        kept(cam),
    ]


@masked
async def list_cameras(client: DsmClient) -> str:
    cams = await cameras_or_refuse(client, "List cameras")
    if not cams:
        return "No cameras in Surveillance Station."
    return format_table(
        ["ID", "Name", "Status", "Brand / model", "Address", "Codec", "Pre / post", "Kept"],
        [_row(c) for c in cams],
        title=f"Cameras ({len(cams)})",
    )


# Camera.Status OneTime's own lists (guide), not Camera List's.
_LIVE_STATUS = {0: "unknown", 1: "starting", 2: "running", 3: "stopping", 4: "stopped",
                5: "retrying"}  # fmt: skip
_LIVE_VIDEO = {1: "MJPEG", 2: "MPEG4", 3: "H.264", 4: "Emap", 5: "MXPEG", 6: "H.265"}
# A row of whole numbers ("[3 2 3 1 50 0 0 0]"); any other shape matches nothing.
_STATUS_ROW = re.compile(r"\[(-?\d+(?: -?\d+)*)\]")


def live_state(cam_status: object, camera_id: int) -> str | None:
    """This camera's row of OneTime's ``CamStatus`` ("[3 2 3 1 50 0 0 0],[4 …]"): eight
    numbers where the guide documents seven; any past the seventh is shown by its place in
    the row, marked undocumented (#811)."""
    for match in _STATUS_ROW.finditer(str(cam_status or "")):
        nums = [int(n) for n in match.group(1).split()]
        if not nums or nums[0] != camera_id:
            continue
        labels = ["status", "video", "audio", "volume", "mute", "alert trigger level"]
        parts = []
        for i, value in enumerate(nums[1:]):
            if i == 0:
                parts.append(named(_LIVE_STATUS, value))
            elif i == 1:
                parts.append(f"video {_LIVE_VIDEO.get(value, f'type {value}')}")
            elif i == 2:
                parts.append(f"audio {'yes' if value else 'no'}")
            elif i == 3:
                parts.append(f"volume {value}")
            elif i == 4:
                parts.append(f"mute {'yes' if value else 'no'}")
            elif i < len(labels):
                parts.append(f"{labels[i]} {value}")
            else:
                parts.append(f"value {i + 2}: {value} {UNDOCUMENTED}")
        return ", ".join(parts)
    return None


def _stream(stream: object) -> str:
    s = as_dict(stream)
    if not s:
        return value_text(stream)
    lead = [text(s.get("resolution"))]
    if s.get("fps"):
        lead.append(f"{text(s['fps'])} fps")
    # The rest under the guide's <Stream Setting Object> descriptions (#811).
    rest = inline_fields(s, STREAM, skip=("resolution", "fps"), values=STREAM_VALUES)
    return ", ".join(lead) + (f" ({rest})" if rest else "")


_MD_SOURCE = {-1: "disabled", 0: "by the camera", 1: "by Surveillance Station"}


def _setting(value: object) -> str:
    v = as_dict(value)
    return value_text(v.get("value")) if "value" in v else value_text(value)


def motion_lines(data: object) -> list[tuple[str, str]]:
    d = as_dict(data)
    md = as_dict(d.get("MDParam"))
    if not md:
        return [("Motion detection", "—")]
    pairs = [("Motion detection", named(_MD_SOURCE, md.get("source"), ""))]
    for key, label in (
        ("sensitivity", "Sensitivity"),
        ("threshold", "Threshold"),
        ("percentage", "Percentage"),
        ("objectSize", "Object size"),
        ("history", "History"),
        ("shortLiveSecond", "Short-lived seconds"),
    ):
        if key in md:
            # <MDParam Object> documents the first four, not `history` or
            # `shortLiveSecond` (#811).
            mark = "" if key in MD_PARAM else f" {UNDOCUMENTED}"
            pairs.append((f"  {label}", _setting(md[key]) + mark))
    region = md.get("region")
    if isinstance(region, str) and region:
        cells = f"{region.count('1')} of {len(region)} cells {UNDOCUMENTED}"
        pairs.append(("  Region", cells))
    known = {"source", "sensitivity", "threshold", "percentage", "objectSize", "history",
             "shortLiveSecond", "region"}  # fmt: skip
    pairs.extend(other_fields(md, known, MD_PARAM, prefix="  "))
    rest = {k: v for k, v in d.items() if v is not None}
    pairs.extend(other_fields(rest, {"MDParam"}, MOTION, prefix="  "))
    return pairs


_OTHER_STREAM = re.compile(r"stream([2-9]|[1-9][0-9]+)\Z")
_CAMERA_KNOWN = {
    "id", "newName", "status", "vendor", "model", "ip", "port", "videoCodec", "stream1",
    "recordTime", "preRecordTime", "postRecordTime", "enableRecordingKeepDays",
    "recordingKeepDays", "enableRecordingKeepSize", "recordingKeepSize", "recordSchedule",
}  # fmt: skip
_PRIV_KEYS = ("privilege", "blLiveviewPriv", "blAudioPriv", "ownerDsId")


@masked
async def get_camera(client: DsmClient, camera_id: int) -> str:
    op = "Get camera"
    (cam,) = await resolve_cameras(client, op, "camera_id", [camera_id])
    notes = Notes()
    detail = await optional(
        client, notes, "Privileges", "Camera", "GetInfo", {"cameraIds": str(camera_id)}
    )
    status = await optional(
        client, notes, "Live state", "Camera.Status", "OneTime", {"id_list": str(camera_id)}
    )
    motion = await optional(
        client, notes, "Motion detection", "Camera.Event", "MotionEnum", {"camId": camera_id}
    )
    # Camera List has no PTZ capability field (verified); GetCapabilityByCamId does (guide
    # 2.3.4.8). Presets are asked for unless it says the camera holds none: a fixed camera
    # answers ListPreset with 400, which read as a fault (#815). Unread, they're asked as before.
    cap = await optional(
        client, notes, "PTZ capability", "Camera", "GetCapabilityByCamId", {"cameraId": camera_id}
    )
    no_presets = cap is not None and preset_count(cap) == 0
    ptz = (
        None
        if no_presets
        else await optional(
            client, notes, "PTZ presets", "PTZ", "ListPreset", {"cameraId": camera_id}
        )
    )

    pairs: list[tuple[str, str]] = [
        ("ID", text(cam.get("id"))),
        ("Status", named(CAMERA_STATUS, cam.get("status"))),
    ]
    live = live_state(as_dict(status).get("CamStatus"), camera_id) if status else None
    if status is not None:
        pairs.append(("Live state", live or "—"))
    pairs += [
        ("Brand / model", brand_model(cam)),
        ("Address", address(cam)),
        ("Codec", codec(cam.get("videoCodec"))),
        ("Stream", _stream(cam.get("stream1"))),
    ]
    # The guide's `streamXX`: one <Stream Setting Object> per stream number (#811 pre-QA).
    pairs += [(f"Stream {k[6:]}", _stream(v)) for k, v in cam.items() if _OTHER_STREAM.match(k)]
    pairs += [
        ("Recording file length", f"{value_text(cam.get('recordTime'))} min"),
        ("Pre / post record", pre_post(cam)),
        ("Kept", kept(cam)),
    ]
    pairs += schedule_pairs("Recording schedule", cam.get("recordSchedule"), RECORD_TYPES)
    if detail is not None:
        rows = dicts(as_dict(detail).get("cameras"))
        info = next((c for c in rows if str(c.get("id")) == str(camera_id)), {})
        privs = inline_fields({k: info[k] for k in _PRIV_KEYS if k in info}, CAMERA_DETAIL)
        pairs.append(("Your access", privs or "—"))
    if motion is not None:
        pairs.extend(motion_lines(motion))
    if cap is not None:
        pairs.extend(ptz_lines(cap))
    if ptz is not None:
        presets = dicts(as_dict(ptz).get("presets"))
        pairs.append(("PTZ presets", ", ".join(_preset(p) for p in presets) or "none"))
        pairs.extend(other_fields(as_dict(ptz), _PTZ_KNOWN, PTZ, prefix="PTZ "))
    streams = {k for k in cam if _OTHER_STREAM.match(k)}
    pairs.extend(other_fields(cam, _CAMERA_KNOWN | streams, CAMERA, values=CAMERA_VALUES))
    name = cam.get("newName")
    title = f"Camera {camera_id} ({text(name)})" if name else f"Camera {camera_id}"
    return format_key_value(pairs, title=title) + notes_block(notes)


def preset_count(cap: object) -> int | None:
    """``ptzPresetNumber`` when DSM sent a whole number (0: no presets, guide), else None."""
    n = as_dict(cap).get("ptzPresetNumber")
    return n if isinstance(n, int) and not isinstance(n, bool) else None


def move_code(value: object) -> int | None:
    """A move field as a number, read as ``guide_pair`` reads it (a digit string is its
    number; the guide's v4 booleans are 0 and 1), so the summary and the field's own line
    agree (pre-QA r1)."""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isascii() and value.isdigit():
        return int(value)
    return None


_MOVES = (("pan", "ptzPan"), ("tilt", "ptzTilt"), ("zoom", "ptzZoom"))


def ptz_lines(cap: object) -> list[tuple[str, str]]:
    """``PTZ: pan, tilt, up to 32 presets`` (or ``none``), then every field DSM sent under the
    guide's description of it (#815)."""
    d = as_dict(cap)
    moves = [name for name, key in _MOVES if (move_code(d.get(key)) or 0) > 0]
    count = preset_count(d)
    if count is not None and count > 0:  # the guide documents nothing below 0
        moves.append(f"up to {count} preset{'' if count == 1 else 's'}")
    summary = ", ".join(moves) or ("none" if count == 0 else "—")
    return [
        ("PTZ", summary),
        *other_fields(d, set(), CAPABILITY, prefix="  ", values=CAPABILITY_VALUES),
    ]


# ListPreset's paging fields and the camera it answered for: shown elsewhere or not data.
_PTZ_KNOWN = {"presets", "cameraId", "offset", "total"}


def _preset(preset: dict[str, Any]) -> str:
    """``4: Preset 01 (blFromCamera: no, position: -1, speed: 3, type: 1)``: every field
    DSM sends (spec)."""
    rest = inline_fields(preset, PRESET, skip=("id", "name"))
    head = f"{value_text(preset.get('id'))}: {value_text(preset.get('name'))}"
    return head + (f" ({rest})" if rest else "")


# --- get_camera_image -------------------------------------------------------------------

QUALITIES = {"high": 0, "balanced": 1, "low": 2}
# Each read of the image, and connecting unless connection.timeout is shorter (#874), as File
# Station's and Photos' downloads bound theirs (#784): a camera that doesn't answer fails in 30 s. A
# slow but steady image isn't cut off; nothing bounds the whole transfer (pre-QA r8).
_IMAGE_TIMEOUT = 30.0
_WINDOWS_CHARS = set('<>:"|?*') | {chr(c) for c in range(1, 32)}
# As CPython's ntpath.isreserved (3.14) lists them.
_RESERVED = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"} | {
    f"{p}{n}" for p in ("COM", "LPT") for n in [*"123456789", "¹", "²", "³"]
}
_MAX_NAME_BYTES = 255


# core/client/downloads.py's size check, as `expected_size=1` meets an empty body (TestRound16
# holds it).
_EMPTY_BODY = "the answer was 0 bytes"


def image_name(
    camera_name: object, camera_id: int, stamp: str, cams: list[dict[str, Any]] | None = None
) -> str:
    """``<camera name>-<UTC time>.jpg``, or ``camera-<id>-…`` when the camera's name can't
    be a local file name on every supported platform (spec, get_camera_image)."""
    return local_name(camera_name, camera_id, f"-{stamp}.jpg", cams)


def local_name(
    camera_name: object, camera_id: int, tail: str, cams: list[dict[str, Any]] | None = None
) -> str:
    """``<camera name><tail>``, or ``camera-<id><tail>`` when the camera's name can't be a
    local file name on every supported platform: ``get_camera_image``'s rule, which
    ``download_recording`` shares (spec). A character a shell runs or expands even inside
    quotes is written as ``_`` (core/local_names); a name that then matches another camera's
    in ``cams`` (Camera List), as `file_name_key` compares names (case and Unicode form),
    falls back too, and a name written like a fallback (``camera-5``) always does, so a
    file names one camera."""
    name = _file_name(camera_name, tail)
    if name is not None and cams:
        key = file_name_key(name)
        name = next(
            (
                None
                for c in cams
                if _whole_id(c.get("id"))
                and str(c.get("id")) != str(camera_id)
                and file_name_key(_file_name(c.get("newName"), tail) or "") == key
            ),
            name,
        )
    return f"{name if name is not None else f'camera-{camera_id}'}{tail}"


def _whole_id(value: object) -> bool:
    """A Camera List row's id that a tool could be given (a whole number or its digits); a
    row with none is no camera to clash with (pre-QA r3, r4)."""
    if isinstance(value, bool):
        return False
    return isinstance(value, int) or (
        isinstance(value, str) and value.isascii() and value.isdigit()
    )


def _file_name(camera_name: object, tail: str) -> str | None:
    """The camera's name as a local file name, ``_`` for each character a shell would read,
    or None when it can't be one."""
    raw = str(camera_name or "")
    # A name holding a credential item (`Gate pwd=1`) stays off the disk (pre-QA r13), also
    # one that cleaning makes into one (`api$key=1` becomes `api_key=1`, pre-QA r4).
    if mask_reply(raw) != raw or mask_reply(shell_safe_name(raw)) != shell_safe_name(raw):
        return None
    # The rules read the name as Surveillance Station gives it, so a name they refuse
    # (`CONIN$`, `a"b`) falls back as before; only then is it cleaned for the shell.
    name = raw
    bad = (
        not name
        or name in (".", "..")
        or "/" in name
        or "\\" in name
        or "\x00" in name
        or bool(PureWindowsPath(name).drive)
        or any(c in _WINDOWS_CHARS for c in name)
        or name.split(".")[0].rstrip(" ").upper() in _RESERVED  # Windows drops "NUL ."'s space
        or name.endswith((".", " "))
        or forges(name)
        or len((name + tail).encode("utf-8")) > _MAX_NAME_BYTES
        or not _encodable(name + tail)
        # Another camera's fallback name (pre-QA r3): `camera-3` would be camera 3's file.
        or _FALLBACK.fullmatch(file_name_key(name)) is not None
    )
    return None if bad else shell_safe_name(name)


def _encodable(name: str) -> bool:
    """Whether this machine's file system encoding can write the name (a C locale can't
    write a CJK one, pre-QA r35)."""
    try:
        os.fsencode(name)
    except UnicodeEncodeError:
        return False
    return True


def local_folder(op: str, dest_folder: str | None, allowed_roots: list[Path] | None) -> Path:
    """The local folder a tool saves into: ``dest_folder``, or the one allowed folder; inside
    the allowed folders, and existing (``get_camera_image``, ``download_recording``)."""
    if dest_folder is None:
        if not allowed_roots or len(allowed_roots) != 1:
            error_response(
                ErrorCode.INVALID_PARAMETER,
                f"{op} failed: dest_folder is required: there's more than one allowed local "
                "folder.",
                retryable=False,
                param="dest_folder",
                suggestion="Pass dest_folder, a local folder inside the allowed folders.",
            )
        dest_folder = str(allowed_roots[0])
    refuse_outside_roots(
        op,
        "dest_folder",
        dest_folder,
        Path(dest_folder),
        allowed_roots,
        module="surveillance",
        hide_unknown_users=True,
    )
    local_dir = Path(dest_folder).expanduser()
    if not local_dir.is_dir():
        error_response(
            ErrorCode.NOT_FOUND,
            f"{op} failed: local folder not found: {shown_local(dest_folder)}",
            retryable=False,
            param="dest_folder",
            value=dest_folder,
            suggestion="Pass an existing local folder.",
        )
    return local_dir


def refuse_existing(
    op: str, dest: Path, what: str, overwrite: bool, *, retry: str, retryable: bool
) -> None:
    """A folder at ``dest`` is always refused; a file unless ``overwrite`` (``retry`` says
    how past it; ``retryable`` only for a name holding the call's time, which moves on)."""
    if dest.is_dir() and not dest.is_symlink():
        error_response(
            ErrorCode.ALREADY_EXISTS,
            f"{op} failed: a folder has {what}'s name: {shown_local(dest)}",
            retryable=False,
            param="dest_folder",
            suggestion="Pass another dest_folder, or rename or move that folder.",
        )
    if os.path.lexists(dest) and not overwrite:
        error_response(
            ErrorCode.ALREADY_EXISTS,
            f"{op} failed: a file with {what}'s name is already there: {shown_local(dest)}",
            retryable=retryable,
            param="overwrite",
            suggestion=retry,
        )


async def get_camera_image(
    client: DsmClient,
    camera_id: int,
    dest_folder: str | None = None,
    quality: str = "balanced",
    overwrite: bool = False,
    allowed_roots: list[Path] | None = None,
) -> str:
    op = "Get camera image"
    if quality not in QUALITIES:
        error_response(
            ErrorCode.INVALID_PARAMETER,
            f"{op} failed: quality must be high, balanced or low.",
            retryable=False,
            param="quality",
            value=quality,
            valid=list(QUALITIES),
            suggestion=NoSuggestion("valid lists the qualities"),
        )
    local_dir = local_folder(op, dest_folder, allowed_roots)
    (cam,), cams = await resolve_cameras_and_list(client, op, "camera_id", [camera_id])
    dest = local_dir / image_name(cam.get("newName"), camera_id, utc_stamp(time.time()), cams)
    refuse_existing(
        op,
        dest,
        "the image",
        overwrite,
        retry="Retry in a second (the name holds the time), or pass overwrite=true.",
        retryable=True,
    )
    replaced = os.path.lexists(dest)
    try:
        written = await client.download_binary(
            api_name("Camera"),
            "GetSnapshot",
            VERSIONS[("Camera", "GetSnapshot")],
            {"id": str(camera_id), "profileType": str(QUALITIES[quality])},
            dest,
            timeout=_IMAGE_TIMEOUT,
            overwrite=overwrite,
            # An empty body isn't an image: refused before it replaces anything (pre-QA r16).
            expected_size=1,
        )
    except FileExistsError:
        error_response(
            ErrorCode.ALREADY_EXISTS,
            f"{op} failed: a file with the image's name appeared while saving, written by "
            f"something else: {shown_local(dest)}",
            retryable=True,
            # Not overwrite=true: it would replace another program's file (QA r1 on #842).
            suggestion=(
                "Ask the user what that file is before replacing it, or choose another folder."
            ),
        )
    except DsmReplyError as e:
        if _EMPTY_BODY not in str(e):
            synology_error_response(op, e)
        # Not captured; a disconnected camera might send one (pre-QA r15, r16).
        error_response(
            ErrorCode.UNAVAILABLE,
            f"{op} failed: Surveillance Station sent no image for camera {camera_id}; "
            "nothing was saved.",
            retryable=True,
            suggestion="Check that the camera is connected (get_camera), then retry.",
        )
    except SynologyError as e:
        if e.code == 105:
            await refuse_permission(client, op)
        synology_error_response(op, e)
    except OSError as e:
        # As download_file: disk_full isn't retryable until space is freed (#490).
        full = e.errno == errno.ENOSPC
        error_response(
            ErrorCode.DISK_FULL if full else ErrorCode.FILESYSTEM_ERROR,
            f"{op} failed: couldn't write {shown_local_beside(dest, ' (')} "
            f"({'no space left on the local disk' if full else e.strerror or type(e).__name__})",
            retryable=False,
            suggestion=(
                "Free space on the local disk or choose a different destination."
                if full
                else "Check that the folder exists and is writable, or choose another one."
            ),
        )
    logger.debug("Saved camera %s's image to %s", camera_id, dest)
    note = " (replaced the file that was there)" if replaced else ""
    return "\n".join(
        [
            f"Saved camera {camera_id}'s image to {shown_local_beside(dest, ' (')} "
            f"({format_size(written)}, "
            f"{quality} quality){note}. Surveillance Station doesn't keep it.",
            SAVED_FILE_NOTES,
        ]
    )
