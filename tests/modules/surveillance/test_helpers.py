"""Privilege refusals against the real NAS's captures (#810).

``noapp`` is an account without DSM's application privilege for Surveillance Station: every
call answers 105, ``Info GetInfo`` too, and ``HomeMode GetInfo`` 160 (verified on two accounts,
2026-12-03). Its advice is DSM's Control Panel, never the Surveillance Station privilege
profile, which is the advice for ``noprofile`` (the application privilege, no profile).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest

from mcp_synology.core.redaction import redact_secrets
from mcp_synology.core.surveillance_errors import NO_APP_PRIVILEGE, NO_APP_PRIVILEGE_ADVICE
from mcp_synology.modules.surveillance.cameras import get_camera, get_camera_image, list_cameras
from mcp_synology.modules.surveillance.helpers import _shown_value, mask_reply
from mcp_synology.modules.surveillance.info import get_home_mode, get_surveillance_info
from mcp_synology.modules.surveillance.logs import list_surveillance_logs
from mcp_synology.modules.surveillance.recordings import list_camera_snapshots, list_recordings
from tests.linear_time import assert_linear
from tests.modules.surveillance.dsm import SS, Replay, err, run_error

if TYPE_CHECKING:
    from pathlib import Path

PROFILE = "Privilege profile"

# Every tool, with arguments the noapp captures answer (the calls ss1's round sent).
TOOLS: list[tuple[str, Any, dict[str, Any]]] = [
    ("Get Surveillance Station info", get_surveillance_info, {}),
    ("List cameras", list_cameras, {}),
    ("Get camera", get_camera, {"camera_id": 999}),
    ("Get camera", get_camera, {"camera_id": 3}),
    ("List recordings", list_recordings, {"limit": 5}),
    ("List recordings", list_recordings, {"limit": 5, "offset": 5}),
    ("List camera snapshots", list_camera_snapshots, {"limit": 5}),
    ("List Surveillance Station logs", list_surveillance_logs, {"level": "warning", "limit": 10}),
]


class TestNoApplicationPrivilege:
    @pytest.mark.parametrize(("operation", "tool", "kwargs"), TOOLS)
    async def test_every_tool_gives_the_application_privilege_advice(
        self, operation: str, tool: Any, kwargs: dict[str, Any]
    ) -> None:
        error, _ = await run_error(tool, persona="noapp", **kwargs)
        assert error["code"] == "permission_denied"
        assert error["message"].startswith(f"{operation} failed")
        assert NO_APP_PRIVILEGE in error["message"]
        assert error["suggestion"] == NO_APP_PRIVILEGE_ADVICE
        assert PROFILE not in error["message"] + error["suggestion"]
        assert error["retryable"] is False

    async def test_the_camera_image_gives_it_too(self, tmp_path: Path) -> None:
        error, _ = await run_error(
            get_camera_image, persona="noapp", camera_id=3, allowed_roots=[tmp_path]
        )
        assert NO_APP_PRIVILEGE in error["message"]
        assert list(tmp_path.iterdir()) == []

    async def test_home_modes_160_is_the_same_refusal(self) -> None:
        error, replay = await run_error(get_home_mode, persona="noapp")
        assert error["code"] == "permission_denied"
        assert error["message"] == f"Get Home Mode failed (DSM error 160): {NO_APP_PRIVILEGE}"
        assert error["suggestion"] == NO_APP_PRIVILEGE_ADVICE
        assert error["retryable"] is False
        assert len(replay.calls("HomeMode", "GetInfo")) == 1

    async def test_info_isnt_asked_twice(self) -> None:
        """Its own 105 already tells the case: no second request."""
        _, replay = await run_error(get_surveillance_info, persona="noapp")
        assert len(replay.calls("Info", "GetInfo")) == 1

    async def test_a_refused_list_asks_info_once(self) -> None:
        _, replay = await run_error(list_cameras, persona="noapp")
        assert len(replay.calls("Camera", "List")) == 1
        assert len(replay.calls("Info", "GetInfo")) == 1


class TestTheOtherRefusalsStay:
    async def test_no_profile_keeps_the_profile_advice(self) -> None:
        def refuse(replay: Replay) -> None:
            # The capture asked for 5 entries; any page gets this account's 105 (verified).
            replay.answer({"api": f"{SS}.Log", "method": "List"}, err(105))

        error, _ = await run_error(
            list_surveillance_logs, persona="noprofile", limit=10, setup=refuse
        )
        assert "no Surveillance Station privilege profile" in error["message"]
        assert "log entries" in error["message"]  # not "sees no cameras" (#810 comment)
        assert "sees no cameras" not in error["message"]
        assert NO_APP_PRIVILEGE not in error["message"]

    async def test_a_profile_that_doesnt_allow_it_keeps_its_advice(self) -> None:
        def refuse(replay: Replay) -> None:
            replay.answer({"api": f"{SS}.Log", "method": "List"}, err(105))

        error, _ = await run_error(list_surveillance_logs, persona="spectator", setup=refuse)
        assert "privilege profile doesn't allow it" in error["message"]
        assert NO_APP_PRIVILEGE not in error["message"]

    async def test_info_unreadable_for_another_reason_isnt_no_application_privilege(
        self,
    ) -> None:
        def refuse(replay: Replay) -> None:
            replay.answer({"api": f"{SS}.Log", "method": "List"}, err(105))
            replay.answer({"api": f"{SS}.Info", "method": "GetInfo"}, err(117))

        error, _ = await run_error(list_surveillance_logs, persona="spectator", setup=refuse)
        assert "privilege profile doesn't allow it" in error["message"]
        assert NO_APP_PRIVILEGE not in error["message"]


def test_one_cut_off_for_every_write_sent_once() -> None:
    """#845: the cut-off request (`bounded_call`), its two errors, the bounded 105 wording read
    (`refuse_permission_within`), a transport error's code (`lost_code`) and `REQUEST_CUTOFF`
    live only in `cutoff.py`. No other file defines a class named like either error, sets its own
    `REQUEST_CUTOFF`, names `TimeoutException`, or calls `raw_call` or `refuse_permission` inside
    its own ``with move_on_after(...)`` or ``fail_after(...)``."""
    import ast
    from pathlib import Path

    from mcp_synology.modules import surveillance

    found = []
    for path in sorted(Path(surveillance.__file__).parent.rglob("*.py")):
        if path.name == "cutoff.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and (
                "CutOff" in node.name or "LoginFailed" in node.name
            ):
                found.append(f"{path.name}:{node.lineno} class {node.name}")
            targets = (
                node.targets
                if isinstance(node, ast.Assign)
                else [node.target]
                if isinstance(node, ast.AnnAssign)
                else []
            )
            found += [
                f"{path.name}:{node.lineno} sets REQUEST_CUTOFF"
                for t in targets
                if isinstance(t, ast.Name) and t.id == "REQUEST_CUTOFF"
            ]
            if getattr(node, "attr", getattr(node, "id", "")) == "TimeoutException":
                found.append(f"{path.name}:{node.lineno} tells a time-out apart itself")
            if isinstance(node, (ast.With, ast.AsyncWith)) and any(
                isinstance(item.context_expr, ast.Call)
                and getattr(
                    item.context_expr.func, "attr", getattr(item.context_expr.func, "id", "")
                )
                in ("move_on_after", "fail_after")
                for item in node.items
            ):
                for inner in ast.walk(node):
                    if isinstance(inner, ast.Call):
                        name = getattr(inner.func, "id", getattr(inner.func, "attr", ""))
                        if name in ("raw_call", "refuse_permission"):
                            found.append(f"{path.name}:{inner.lineno} {name} in its own cut-off")
    assert not found, (
        f"Use cutoff.py's bounded_call, refuse_permission_within or lost_code: {found}"
    )


def test_the_cut_off_is_file_stations_stop_wait() -> None:
    """`REQUEST_CUTOFF` is File Station's stop wait (#845)."""
    from mcp_synology.modules.filestation.tasks.polling import STOP_WAIT
    from mcp_synology.modules.surveillance.cutoff import REQUEST_CUTOFF

    assert REQUEST_CUTOFF == STOP_WAIT


# Masking a camera's stream path (#911 item 5): a credential's quoted value cut at a space.
# Each quote a value can open with; the value holds a space, so the item patterns stop there.
QUOTED = [
    ("“", "”"),  # curly
    ("‘", "’"),
    ("„", "“"),  # low
    ("`", "`"),  # backtick
    ("«", "»"),  # guillemets
    ("＂", "＂"),  # fullwidth
    ('"', '"'),
    ("'", "'"),
]


def _reply(text: str) -> str:
    """As a tool's reply reaches the model: the module's pass, then the reply's names pass."""
    return redact_secrets(mask_reply(text), names=True)


def _field(text: str) -> str:
    return _reply(str({"streamPath": _shown_value("streamPath", text)}))


@pytest.mark.parametrize(("opens", "closes"), QUOTED)
@pytest.mark.parametrize(
    "template",
    [
        "rtsp://cam/live?pwd={o}a SEC{c} y",
        "rtsp://cam/live?user=a&password={o}a SEC{c}",
        "rtsp://cam/a;pwd={o}a SEC{c}/live",
        "rtsp://cam/live#token={o}a b SEC{c}&x=1",
    ],
)
def test_a_quoted_value_with_a_space_is_masked_whole(
    template: str, opens: str, closes: str
) -> None:
    text = template.format(o=opens, c=closes)
    assert "SEC" not in _reply(text), text
    assert "SEC" not in _field(text), text


def test_a_cut_value_masks_its_own_line_in_a_reply() -> None:
    shown = _reply("rtsp://cam/live?pwd=“a SEC” y\nCamera 2 is recording")
    assert shown == "rtsp://cam/live?pwd=***\nCamera 2 is recording"


def test_a_field_holding_a_cut_value_is_hidden_whole() -> None:
    # Masking only from the cut would drop a login's `@host` (pre-QA r1 on #911).
    assert _field("rtsp://cam/live?pwd=\u201ca SEC\u201d y") == "{'streamPath': '***'}"


@pytest.mark.parametrize(
    "text",
    [
        'rtsp://admin:Pa55&pwd="w0rd@192.0.2.5:554/live',
        'admin:Pa55&pwd="w0rd@192.0.2.5:554/live',
        'rtsp://cam/live/admin:Pa55#pin="w0rd@192.0.2.5/x',
        # The reply's names pass reads text past the cut (pre-QA r2 on #911).
        "rtsp://admin:Pa55?pwd=\u201cw0rd&x@-cam",
        "rtsp://admin:Pa55?pwd=\u201ca&x@http://u:v@cam/live",
    ],
)
def test_the_cut_keeps_a_logins_mask(text: str) -> None:
    """Pre-QA r1 and r2 on #911: the cut dropped the `@host` a login's reading needs, or text
    the reply's names pass reads, so the reply showed `Pa55`, which it hid before."""
    assert "Pa55" not in _reply(text)


@pytest.mark.parametrize(
    ("text", "shown"),
    [
        # A closed quote isn't cut: the value is masked as before, the rest kept.
        ("rtsp://cam/live?pwd=“abc”&x=1", "rtsp://cam/live?pwd=***&x=1"),
        # A quoted value that isn't a credential is shown.
        ("rtsp://cam/live?name=“My cam”&x=1", "rtsp://cam/live?name=“My cam”&x=1"),
        ("rtsp://cam/live?pwd=abc&x=1", "rtsp://cam/live?pwd=***&x=1"),
    ],
)
def test_other_values_are_read_as_before(text: str, shown: str) -> None:
    assert _reply(text) == shown


def test_a_credential_after_a_quoted_name_is_masked() -> None:
    shown = _reply('rtsp://cam/live?a="x y"&pwd="b SEC" q')
    assert "SEC" not in shown and 'a="x y"' in shown


def test_cut_values_are_read_in_linear_time() -> None:
    def text(n: int) -> str:
        return "\n".join(f"rtsp://cam/{i}?name=“A b”&pwd=“a SEC" for i in range(n))

    small, large = text(2_000), text(8_000)
    assert_linear(lambda: mask_reply(small), lambda: mask_reply(large))
