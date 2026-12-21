"""move_camera (#813): point a pan/tilt camera somewhere else.

A step in a direction (``PTZ Move`` v3, one request a step), its Home position (``PTZ Home``
v5) or a saved preset (``PTZ GoPreset`` v5, by the preset's ``position`` and ``type`` from
``ListPreset``). Checked first: the camera, its PTZ capability and the preset (spec,
``move_camera``).
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, NoReturn

import anyio
import httpx
from mcp.server.mcpserver.exceptions import ToolError

from mcp_synology.core.dsm_values import as_dict, dicts
from mcp_synology.core.errors import CHECK_THE_NAS, ErrorCode, SynologyError
from mcp_synology.core.formatting import NoSuggestion, error_response, rewrapped_error, sentence
from mcp_synology.core.transport_errors import failure
from mcp_synology.modules.surveillance import cutoff
from mcp_synology.modules.surveillance.cameras import move_code, preset_count
from mcp_synology.modules.surveillance.cutoff import (
    CutOffError,
    LoginFailedError,
    bounded_call,
    lost_code,
    refuse_permission_within,
)
from mcp_synology.modules.surveillance.helpers import (
    NOT_SENT,
    call,
    camera_label,
    mask_reply,
    masked,
    require_installed,
    resolve_cameras,
    value_text,
)

if TYPE_CHECKING:
    from mcp_synology.core.client import DsmClient

logger = logging.getLogger(__name__)

OP = "Move camera"

ACTIONS = ("step", "home", "preset")
# Each direction and the capability it needs (spec: left and right pan, up and down tilt).
DIRECTIONS = {"left": "ptzPan", "right": "ptzPan", "up": "ptzTilt", "down": "ptzTilt"}
MAX_STEPS = 10

# Time limits (spec, Time limits): checks and moves start within 40 s of the call's start,
# and each move is cut off at 15 s (polling.STOP_WAIT's value). A 105's wording read gets only
# what's left of the 55 s, and none once it's gone, so the handler ends within 55 s of its
# start (QA r1 on #843). A session's first call logs in and lists the APIs before the handler
# starts, each bounded by connection.timeout, as for every tool (pre-QA r3).
DEADLINE = 40.0
CALL_LIMIT = DEADLINE + cutoff.REQUEST_CUTOFF

_STAYS = (
    "It stays pointed there, recording that view, until it's moved again; its position can't "
    "be read. Give it a few seconds before get_camera_image."
)


@dataclass
class _Target:
    """The checked camera and what it can do."""

    cam_id: int
    label: str
    home: bool

    def home_hint(self) -> str:
        return (
            f" To send it to its Home position: move_camera camera_id={self.cam_id} action=home."
            if self.home
            else ""
        )


def _clock() -> float:
    """The event loop's clock, which the deadline counts on (a function, so tests can move
    it)."""
    return anyio.current_time()


# One more try, and when to stop (the retry loop of #902).
_ONE_MORE_TRY = (
    "Try once more: a new call checks the camera again first. If that fails too, stop, and check "
    "that Surveillance Station is running and answering."
)
_WHAT_IT_CAN = "get_camera shows what this camera can do."


def _refuse(message: str, *, param: str | None = None, value: object = None) -> NoReturn:
    error_response(
        ErrorCode.INVALID_PARAMETER,
        f"{OP} failed: {message} Nothing was moved.",
        retryable=False,
        param=param,
        value=value,
        suggestion=NoSuggestion("the message says what to pass"),
    )


def _cannot(
    message: str,
    code: ErrorCode,
    suggestion: str,
    *,
    param: str | None = None,
    value: object = None,
) -> NoReturn:
    """The camera can't do it, or what it can do isn't known."""
    error_response(
        code,
        f"{OP} failed: {message} Nothing was moved.",
        retryable=False,
        param=param,
        value=value,
        suggestion=suggestion,
    )


def _check_arguments(
    action: str, direction: str | None, steps: int | None, preset_id: int | None
) -> tuple[str | None, int]:
    """The action's own arguments, before any request: one it doesn't use, or one it needs
    and lacks, is refused by name (spec)."""
    if action not in ACTIONS:
        _refuse(f"action must be one of {', '.join(ACTIONS)}.", param="action", value=action)
    unused = {
        "step": ("preset_id",),
        "home": ("direction", "steps", "preset_id"),
        "preset": ("direction", "steps"),
    }[action]
    given = {"direction": direction, "steps": steps, "preset_id": preset_id}
    for name in unused:
        if given[name] is not None:
            _refuse(f"{name} isn't used with action={action}.", param=name)
    if action == "step":
        if direction is None:
            _refuse("action=step needs a direction: left, right, up or down.", param="direction")
        if direction not in DIRECTIONS:
            _refuse(
                "direction must be left, right, up or down.", param="direction", value=direction
            )
        count = 1 if steps is None else steps
        if isinstance(count, bool) or not 1 <= count <= MAX_STEPS:
            _refuse(f"steps must be 1–{MAX_STEPS}.", param="steps", value=steps)
        return direction, count
    if action == "preset" and preset_id is None:
        _refuse("action=preset needs a preset_id, as get_camera shows it.", param="preset_id")
    return None, 0


async def _checks(
    client: DsmClient, camera_id: int, action: str, direction: str | None, preset_id: int | None
) -> tuple[_Target, dict[str, Any] | None]:
    """The camera, its capability and the preset, each refused by name before anything
    moves (spec, Checks before anything moves)."""
    cam = (await resolve_cameras(client, OP, "camera_id", [camera_id]))[0]
    label = camera_label(cam)
    cap = as_dict(await call(client, OP, "Camera", "GetCapabilityByCamId", {"cameraId": camera_id}))
    if not cap:
        _cannot(
            f"camera {label}'s PTZ capability couldn't be read, so it isn't moved.",
            ErrorCode.UNAVAILABLE,
            "Check in Surveillance Station that the camera is connected and can be moved there.",
        )
    needed = {
        "step": ("ptzPan", "ptzTilt"),
        "home": ("ptzHome",),
        "preset": ("ptzPresetNumber",),
    }[action]
    # ptzPresetNumber is read as preset_count reads it, and below 0 isn't a count (QA r1, pre-QA
    # r3 on #843).
    presets = preset_count(cap)
    odd_presets = action == "preset" and (presets is None or presets < 0)
    if any(move_code(cap.get(k)) is None for k in needed) or odd_presets:
        _cannot(
            f"camera {label}'s PTZ capability couldn't be read, so it isn't moved.",
            ErrorCode.UNAVAILABLE,
            "Check in Surveillance Station that the camera is connected and can be moved there.",
        )
    pan = (move_code(cap.get("ptzPan")) or 0) > 0
    tilt = (move_code(cap.get("ptzTilt")) or 0) > 0
    home = (move_code(cap.get("ptzHome")) or 0) > 0
    target = _Target(camera_id, label, home)
    if action == "step":
        if not pan and not tilt:
            _cannot(f"camera {label} can't pan or tilt.", ErrorCode.NOT_SUPPORTED, _WHAT_IT_CAN)
        if not (pan if DIRECTIONS[str(direction)] == "ptzPan" else tilt):
            what = "pan (left or right)" if not pan else "tilt (up or down)"
            _cannot(
                f"camera {label} can't {what}.",
                ErrorCode.NOT_SUPPORTED,
                _WHAT_IT_CAN,
                param="direction",
                value=direction,
            )
        return target, None
    if action == "home":
        if not home:
            _cannot(f"camera {label} has no Home position.", ErrorCode.NOT_SUPPORTED, _WHAT_IT_CAN)
        return target, None
    if (preset_count(cap) or 0) <= 0:
        _cannot(f"camera {label} has no presets.", ErrorCode.NOT_SUPPORTED, _WHAT_IT_CAN)
    rows = dicts(
        as_dict(await call(client, OP, "PTZ", "ListPreset", {"cameraId": camera_id})).get("presets")
    )
    preset = next((p for p in rows if str(p.get("id")) == str(preset_id)), None)
    if preset is None:
        shown = ", ".join(f"{value_text(p.get('id'))} ({_preset_name(p)})" for p in rows)
        error_response(
            ErrorCode.NOT_FOUND,
            f"{OP} failed: camera {label} has no preset {preset_id}. "
            f"Presets: {shown or 'none'}. Nothing was moved.",
            retryable=False,
            param="preset_id",
            value=preset_id,
            valid=[str(p.get("id")) for p in rows],
            suggestion="Use a preset id get_camera shows.",
        )
    if not all(
        isinstance(preset.get(k), int) and not isinstance(preset.get(k), bool)
        for k in ("position", "type")
    ):
        _cannot(
            f"preset {preset_id} of camera {label} has no position and type to send.",
            ErrorCode.UNAVAILABLE,
            "Use another preset, or check this one in Surveillance Station.",
        )
    return target, preset


def _done_text(target: _Target, action: str, direction: str | None, made: int, preset: Any) -> str:
    if action == "step":
        return f"camera {target.label} {made} step{'' if made == 1 else 's'} {direction}"
    if action == "home":
        return f"camera {target.label} to its Home position"
    return (
        f"camera {target.label} to preset {value_text(preset.get('id'))} ({_preset_name(preset)})"
    )


def _cause(what: str, e: BaseException) -> tuple[str, ErrorCode, bool, bool]:
    """How a move failed: its cause, code, whether it was sent and the cause's own retryable
    flag (spec: never sent, sent without a usable answer, or refused by DSM)."""
    if isinstance(e, CutOffError):
        if e.sent:
            return (
                f"{what} got no answer in {cutoff.REQUEST_CUTOFF:.0f} s",
                ErrorCode.TIMEOUT,
                True,
                False,
            )
        return (
            f"{what} wasn't sent: the session expired and logging in again took over "
            f"{cutoff.REQUEST_CUTOFF:.0f} s",
            ErrorCode.TIMEOUT,
            False,
            True,
        )
    if isinstance(e, LoginFailedError):
        login = e.__cause__
        cause = f"{what} wasn't sent: the session expired, and logging in again failed"
        if isinstance(login, SynologyError):
            return f"{cause} ({failure(login)})", login.error_code, False, login.retryable
        if isinstance(login, httpx.TransportError):
            return f"{cause} ({type(login).__name__})", lost_code(login), False, True
        raise login or e from None  # anything else stays as it was raised
    if isinstance(e, SynologyError) and e.code is not None:
        # DSM refused it: that a refused move didn't move the camera is inferred (spec).
        return f"DSM reported {what} failed ({failure(e)})", e.error_code, False, e.retryable
    if isinstance(e, SynologyError):  # an HTTP error status, a reply that isn't DSM's
        return f"{what} got {failure(e)}", ErrorCode.UNAVAILABLE, True, False
    if isinstance(e, NOT_SENT):
        return (
            f"{what} wasn't sent: the NAS couldn't be reached ({type(e).__name__})",
            lost_code(e),
            False,
            True,
        )
    if isinstance(e, httpx.TransportError):
        return f"{what} got no answer ({type(e).__name__})", lost_code(e), True, False
    raise e


def _made_text(made: int, direction: str | None, sent: bool) -> str:
    """What was done before a failed move: the steps made, or that nothing moved."""
    if made:
        plural = "s" if made > 1 else ""
        return (
            f" {made} step{plural} {direction} {'were' if made > 1 else 'was'} made before it, "
            "so the camera is left there."
        )
    return "" if sent else " Nothing was moved."


async def _refuse_105(
    client: DsmClient,
    target: _Target,
    what: str,
    made: int,
    direction: str | None,
    ends: float,
) -> NoReturn:
    """A 105 on a move, reported as every tool reports one (``refuse_permission``), with what
    was done before it added. Its ``Info GetInfo`` gets at most ``REQUEST_CUTOFF`` and only
    what's left before ``ends`` (the call's 55 s), none once that's gone (QA r1 on #843). Once
    a step was made, the advice is to check where the camera points (spec)."""
    logger.warning("%s failed for camera %s: %s got DSM error 105", OP, target.label, what)
    where = _made_text(made, direction, sent=False).strip()
    try:
        await refuse_permission_within(client, OP, ends - _clock())
        error_response(
            ErrorCode.PERMISSION_DENIED,
            f"{OP} failed: {what} got DSM error 105 (permission denied).",
            retryable=False,
            suggestion=(
                "An administrator can check the account's Surveillance Station privilege "
                "profile: User > Edit > Privilege profile."
            ),
        )
    except ToolError as error:
        raise _ended_with(error, where, _moved_advice(target) if made else None) from None


def _own_advice(e: Exception) -> str | None:
    """A DSM error's own advice, a failed re-login's included (as ``export.py`` keeps it;
    pre-QA r3 on #843)."""
    if isinstance(e, LoginFailedError):
        e = e.__cause__ if isinstance(e.__cause__, Exception) else e
    return e.suggestion if isinstance(e, SynologyError) else None


async def _failed(
    client: DsmClient,
    target: _Target,
    what: str,
    made: int,
    direction: str | None,
    e: Exception,
    ends: float,
) -> NoReturn:
    """A move that failed. ``what`` names it (``step 3 of 5``, ``the move``); ``made`` steps
    were made before it. Retryable only when nothing ran or may have, and the cause allows it
    (spec, as File Station's ``failure_error``)."""
    if isinstance(e, SynologyError) and e.code == 105:
        await _refuse_105(client, target, what, made, direction, ends)
    cause, code, sent, flag = _cause(what, e)
    logger.warning("%s failed for camera %s: %s", OP, target.label, cause)
    where = _made_text(made, direction, sent)
    may = " It was sent, so it may or may not have moved the camera." if sent else ""
    moved = bool(made) or sent
    error_response(
        code,
        f"{OP} failed: {cause}.{may}{where}",
        retryable=not moved and flag,
        suggestion=(
            _moved_advice(target)
            if moved
            # A DSM code's own advice (160: DSM's application privilege; QA r1 on #843).
            else _own_advice(e) or (_ONE_MORE_TRY if flag else CHECK_THE_NAS)
        ),
    )


@masked
async def move_camera(
    client: DsmClient,
    camera_id: int,
    action: str,
    direction: str | None = None,
    steps: int | None = None,
    preset_id: int | None = None,
) -> str:
    started = _clock()
    deadline = started + DEADLINE
    ends = started + CALL_LIMIT
    direction, count = _check_arguments(action, direction, steps, preset_id)

    try:
        require_installed(client, OP, "SYNO.SurveillanceStation.PTZ")
    except ToolError as error:
        raise _nothing_moved(error) from None
    target: _Target | None = None
    preset: dict[str, Any] | None = None
    with anyio.move_on_after(DEADLINE) as scope:
        try:
            target, preset = await _checks(client, camera_id, action, direction, preset_id)
        except ToolError as error:  # a check's own error (a DSM error, a refusal) says so too
            raise _nothing_moved(error) from None
        except httpx.TransportError as e:
            code = lost_code(e)
            error_response(
                code,
                f"{OP} failed: checking camera {camera_id} got no answer ({type(e).__name__}). "
                "Nothing was moved.",
                retryable=True,
                suggestion=_ONE_MORE_TRY,
            )
    if scope.cancelled_caught or target is None:
        logger.warning(
            "%s: checking camera %s (the camera, its PTZ capability and presets) got no "
            "answer in %.0f s; nothing was moved",
            OP,
            camera_id,
            DEADLINE,
        )
        error_response(
            ErrorCode.TIMEOUT,
            f"{OP} failed: checking camera {camera_id} took over {DEADLINE:.0f} s. "
            "Nothing was moved.",
            retryable=True,
            suggestion=_ONE_MORE_TRY,
        )

    if action != "step":
        if _clock() >= deadline:
            _late(target)
        if action == "home":
            method, params = "Home", {"cameraId": camera_id}
        else:
            assert preset is not None
            method = "GoPreset"
            params = {
                "cameraId": camera_id,
                "position": preset["position"],
                "type": preset["type"],
            }
        try:
            await bounded_call(client, "PTZ", method, params)
        except Exception as e:  # every failure is classified in _failed
            await _failed(client, target, "the move", 0, None, e, ends)
        # IDs only, never names: CodeQL flagged _done_text in a log as clear-text logging
        # (its source is likely value_text's _without_secrets; pre-QA r2 on #843).
        logger.debug(
            "%s: sent camera %s %s%s",
            OP,
            camera_id,
            action,
            f" {preset_id}" if preset_id is not None else "",
        )
        return f"Sent {_done_text(target, action, None, 0, preset)}. {_STAYS}" + (
            "" if action == "home" else target.home_hint()
        )

    made = 0
    for k in range(1, count + 1):
        if _clock() >= deadline:
            if made == 0:
                _late(target)
            unsent = f"step {k}" if k == count else f"steps {k}–{count}"
            verb = "wasn't" if k == count else "weren't"
            logger.warning(
                "%s: the %.0f s deadline passed after %d of %d steps of camera %s",
                OP,
                DEADLINE,
                made,
                count,
                target.label,
            )
            return (
                f"Moved {_done_text(target, 'step', direction, made, None)} of the {count} asked "
                f"for: the call's {DEADLINE:.0f} s ran out, so {unsent} {verb} sent. "
                f"{_STAYS}{target.home_hint()}"
            )
        try:
            await bounded_call(
                client, "PTZ", "Move", {"cameraId": camera_id, "direction": direction}
            )
        except Exception as e:  # every failure is classified in _failed
            what = f"step {k} of {count}" if count > 1 else "the step"
            await _failed(client, target, what, made, direction, e, ends)
        made += 1
    logger.debug("%s: moved camera %s %d step(s) %s", OP, camera_id, made, direction)
    return (
        f"Moved {_done_text(target, 'step', direction, made, None)}. {_STAYS}{target.home_hint()}"
    )


def _preset_name(preset: dict[str, Any]) -> str:
    """A preset's name, masked as ``camera_label`` masks a camera's: errors are raised past
    ``masked``, and in a reply the whole line's masking would swallow what follows a name
    like ``pw=…`` (pre-QA r1 on #813)."""
    return mask_reply(value_text(preset.get("name")))


def _ended_with(error: ToolError, more: str, suggestion: str | None = None) -> ToolError:
    """``error`` with ``more`` added as its message's last sentence, and ``suggestion`` in
    place of its own when given."""
    try:
        body = json.loads(str(error))
        message = str(body["error"]["message"])
    except (ValueError, KeyError, TypeError):  # pragma: no cover - error_response's JSON
        return error
    if more and not message.endswith(more):
        body["error"]["message"] = f"{sentence(message)} {more}"
    if suggestion is not None:
        body["error"]["suggestion"] = suggestion
    return rewrapped_error(body)


def _moved_advice(target: _Target) -> str:
    """An error once a move was sent or made (spec): check where it points first."""
    return (
        "Check where the camera points with get_camera_image (give it a few seconds) "
        f"before moving it again.{target.home_hint()}"
    )


def _nothing_moved(error: ToolError) -> ToolError:
    """A check's error, ending with "Nothing was moved." (spec: a refusal before any move
    says so)."""
    return _ended_with(error, "Nothing was moved.")


def _late(target: _Target) -> NoReturn:
    logger.warning(
        "%s: the %.0f s deadline passed before camera %s moved", OP, DEADLINE, target.label
    )
    error_response(
        ErrorCode.TIMEOUT,
        f"{OP} failed: checking camera {target.label} took the call's {DEADLINE:.0f} s. "
        "Nothing was moved.",
        retryable=True,
        suggestion=_ONE_MORE_TRY,
    )
