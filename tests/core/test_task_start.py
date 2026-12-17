"""A canceled call stops the background task it was starting (#394 C3)."""

from __future__ import annotations

import ast
import asyncio
import contextlib
import gc
import inspect
import logging
import weakref
from pathlib import Path
from typing import TYPE_CHECKING, Any

import anyio
import pytest
import respx

from mcp_synology.core.deadline import REQUEST_WAIT
from mcp_synology.core.errors import AuthenticationError
from mcp_synology.core.task_start import start_task
from tests.conftest import BASE_URL

if TYPE_CHECKING:
    from mcp_synology.core.client import DsmClient

SRC = Path(__file__).resolve().parents[2] / "src" / "mcp_synology"


class _Start:
    """A start request that answers once released."""

    def __init__(self, answer: Any = "id-1") -> None:
        self.sent, self.release = asyncio.Event(), asyncio.Event()
        self.answer, self.canceled = answer, False
        self.stopped: list[Any] = []

    async def request(self) -> Any:
        self.sent.set()
        try:
            await self.release.wait()
        except asyncio.CancelledError:
            self.canceled = True
            raise
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    async def stop(self, answer: Any) -> None:
        await anyio.sleep(0)  # a checkpoint: canceled again here unless shielded
        self.stopped.append(answer)


async def test_its_answer_and_its_error_are_the_request_s() -> None:
    start = _Start()
    start.release.set()
    assert await start_task(start.request(), start.stop, what="X start") == "id-1"
    start.answer = ValueError("refused")
    with pytest.raises(ValueError, match="refused"):
        await start_task(start.request(), start.stop, what="X start")
    assert start.stopped == []


@pytest.mark.parametrize("by", ["anyio", "asyncio"])
async def test_a_cancel_stops_what_it_started(by: str) -> None:
    start = _Start()

    async def release() -> None:
        await anyio.sleep(0.01)
        start.release.set()

    async def run() -> None:
        await start_task(start.request(), start.stop, what="X start")

    releasing = None
    async with asyncio.timeout(5):
        if by == "anyio":
            async with anyio.create_task_group() as tg:
                tg.start_soon(run)
                await start.sent.wait()
                releasing = asyncio.ensure_future(release())
                tg.cancel_scope.cancel()
        else:
            call = asyncio.ensure_future(run())
            await start.sent.wait()
            releasing = asyncio.ensure_future(release())
            call.cancel()
            with pytest.raises(asyncio.CancelledError):
                await call
        await releasing
    assert start.stopped == ["id-1"]
    assert not start.canceled


async def test_a_cancel_as_the_answer_arrives_still_stops_it() -> None:
    """The start has answered, but the call hasn't resumed yet."""
    start = _Start()

    async def request() -> str:
        call.cancel()
        return "id-1"

    call = asyncio.ensure_future(start_task(request(), start.stop, what="X start"))
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(call, 5)
    assert start.stopped == ["id-1"]


async def test_an_unanswered_start_is_given_up(caplog: pytest.LogCaptureFixture) -> None:
    start = _Start()
    call = asyncio.ensure_future(start_task(start.request(), start.stop, what="X start", wait=0.01))
    await start.sent.wait()
    call.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(call, 5)
    await asyncio.sleep(0)
    assert start.canceled and start.stopped == []
    assert "X start unanswered after a cancel" in caplog.text


async def test_a_failed_start_or_stop_never_replaces_the_cancellation(
    caplog: pytest.LogCaptureFixture,
) -> None:
    failed = _Start(ValueError("refused"))
    broken = _Start()

    async def raises(answer: Any) -> None:
        raise KeyError("task_info")

    with caplog.at_level(logging.WARNING):
        for start, stop in ((failed, failed.stop), (broken, raises)):
            call = asyncio.ensure_future(start_task(start.request(), stop, what="X start"))
            await start.sent.wait()
            call.cancel()
            start.release.set()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(call, 5)
    assert failed.stopped == []
    assert "X start: stopping what it started failed: KeyError" in caplog.text


@pytest.mark.parametrize("by", ["anyio", "asyncio"])
async def test_a_call_already_canceled_sends_nothing(by: str) -> None:
    """Pre-QA on #394: a delete not sent yet was sent after the cancel, then stopped."""
    start = _Start()
    start.release.set()

    async def run() -> None:
        if by == "anyio":
            tg.cancel_scope.cancel()
        else:
            task = asyncio.current_task()
            assert task is not None
            task.cancel()
        await start_task(start.request(), start.stop, what="X start")

    if by == "anyio":
        async with anyio.create_task_group() as tg:
            tg.start_soon(run)
    else:
        with pytest.raises(asyncio.CancelledError):
            await asyncio.ensure_future(run())
    assert not start.sent.is_set() and start.stopped == []


async def test_a_second_cancel_gives_the_start_up(caplog: pytest.LogCaptureFixture) -> None:
    start = _Start()
    call = asyncio.ensure_future(start_task(start.request(), start.stop, what="X start"))
    await start.sent.wait()
    call.cancel()
    for _ in range(5):
        await asyncio.sleep(0)
    assert not call.done()
    call.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(call, 5)
    await asyncio.sleep(0)
    assert start.canceled and start.stopped == []
    assert "X start: a second cancel ended the wait for its answer" in caplog.text
    assert "unanswered" not in caplog.text  # it may have answered had it been given the time


async def test_a_second_cancel_during_the_stop_is_logged(caplog: pytest.LogCaptureFixture) -> None:
    """Pre-QA r2 on #394: a plain asyncio cancel during the stop ended it without a word."""
    start = _Start()
    stopping = asyncio.Event()

    async def stop(answer: Any) -> None:
        stopping.set()
        await asyncio.sleep(50)

    call = asyncio.ensure_future(start_task(start.request(), stop, what="X start"))
    await start.sent.wait()
    call.cancel()
    start.release.set()
    await stopping.wait()
    call.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(call, 5)
    assert "X start: a second cancel ended its stop: the task may still be running" in caplog.text


def test_it_waits_as_long_as_a_request() -> None:
    assert inspect.signature(start_task).parameters["wait"].default == REQUEST_WAIT == 15.0


def _session_expired() -> respx.Route:
    """A NAS that refuses every request with 119."""
    return respx.get(f"{BASE_URL}/webapi/entry.cgi").respond(
        json={"success": False, "error": {"code": 119}}
    )


@respx.mock
async def test_a_cancel_while_logging_in_again_doesnt_resend_it(mock_client: DsmClient) -> None:
    """Pre-QA on #394: DSM refused the start, so it started nothing; sent again after the
    cancel, it would have."""
    sent, login = _session_expired(), asyncio.Event()

    async def reauth() -> None:
        login.set()
        await asyncio.sleep(0.01)
        mock_client.sid = "new"

    mock_client.set_re_auth_callback(reauth)
    stopped: list[Any] = []

    async def stop(answer: Any) -> None:
        stopped.append(answer)

    async with mock_client:
        request = mock_client.request("SYNO.FileStation.Delete", "start", version=2)
        call = asyncio.ensure_future(start_task(request, stop, what="X start"))
        await login.wait()
        call.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(call, 5)
        await asyncio.sleep(0.05)
    assert sent.call_count == 1 and stopped == []


@respx.mock
async def test_a_failed_logins_password_isnt_kept(mock_client: DsmClient) -> None:
    """Pre-QA on #394, as `test_auth.py` has it for the login itself (#461)."""
    _session_expired()

    class Password(str): ...

    seen: list[weakref.ref[Password]] = []

    async def reauth() -> None:
        passwd = Password("hunter2")
        seen.append(weakref.ref(passwd))
        await asyncio.sleep(0)
        raise AuthenticationError("refused", code=400)

    mock_client.set_re_auth_callback(reauth)

    async def run() -> None:
        request = mock_client.request("SYNO.FileStation.Delete", "start", version=2)
        with contextlib.suppress(AuthenticationError):
            await start_task(request, lambda answer: asyncio.sleep(0), what="X start")

    async with mock_client:
        gc.disable()
        try:
            await asyncio.ensure_future(run())
            await asyncio.sleep(0)
            assert len(seen) == 1 and seen[0]() is None
        finally:
            gc.enable()


_SENDERS = ("request", "call", "request_form_post", "upload_multipart", "task_request")


def _starts(tree: ast.Module) -> list[ast.Call]:
    """The requests that start a background task: a literal ``"start"`` method, or an API
    ending in ``BackgroundTask.File`` (Photos', ``FotoTeam.`` too), sent by any of the client's
    senders or File Station's ``task_request``, positionally or by keyword. It sees literals
    only: a start whose method and API are both held in variables isn't seen, nor one sent by
    a helper of another name; those are kept to ``start_task`` by review (pre-QA r2 on #394)."""
    found = []
    for call in ast.walk(tree):
        if not isinstance(call, ast.Call):
            continue
        func = call.func
        name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
        if name not in _SENDERS:
            continue
        given = [*call.args, *(k.value for k in call.keywords)]
        values = [a.value for a in given if isinstance(a, ast.Constant)]
        if "start" in values or any(
            isinstance(v, str) and v.endswith("BackgroundTask.File") for v in values
        ):
            found.append(call)
    return found


def _loose_starts(tree: ast.Module) -> list[int]:
    inside = {
        id(node)
        for call in ast.walk(tree)
        if isinstance(call, ast.Call) and getattr(call.func, "id", "") == "start_task"
        for node in ast.walk(call)
    }
    return [call.lineno for call in _starts(tree) if id(call) not in inside]


def test_every_task_start_goes_through_it() -> None:
    """Every request that starts a background task is sent through ``start_task``."""
    starts, loose = 0, []
    for path in sorted((SRC / "modules").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        starts += len(_starts(tree))
        loose += [f"{path.relative_to(SRC)}:{line}" for line in _loose_starts(tree)]
    assert loose == []
    assert starts == 4  # the batch runner, Search, DirSize and Photos


@pytest.mark.parametrize(
    "source",
    [
        'client.request("SYNO.X", "start")',
        'ph.call("BackgroundTask.File", "copy")',
        'ph.call("FotoTeam.BackgroundTask.File", "copy")',
        'client.request_form_post("SYNO.X", "start")',
        'task_request(client, "SYNO.X", "start")',
        'task_request(client, api="SYNO.X", method="start")',
        'client.upload_multipart("SYNO.X", "start")',
    ],
)
def test_a_start_sent_outside_it_is_seen(source: str) -> None:
    """Pre-QA r2 on #394: the guard saw only `.request` and `.call`, and Photos' API unprefixed."""
    tree = ast.parse(f"async def planted(client, ph):\n    await {source}\n")
    assert _loose_starts(tree) == [2]
