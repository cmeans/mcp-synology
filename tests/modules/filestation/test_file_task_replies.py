"""What ``file_task`` says and sends about a task, for each way DSM can answer (#910, Phase 5).

The safety net for ``TaskFollowUp`` and ``TaskStop``: each scenario scripts the answers to
the status read, the stop and the reads after it, and the snapshot holds the reply, the requests,
the time taken, and the stop note and final result left on the record. The list of tasks, a stop
with no handle and a stop with no time left to check are in ``test_tasks.py``, which also says
why a reply reads as it does; this says that none changed. After a wanted
change, rewrite it and review the diff:

    UPDATE_SNAPSHOTS=1 uv run pytest --no-cov tests/modules/filestation/test_file_task_replies.py
"""

from __future__ import annotations

import asyncio
import json
import os
import types
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx
import respx
from mcp.server.mcpserver.exceptions import ToolError

from mcp_synology.core import deadline
from mcp_synology.core.errors import AuthenticationError, DsmHttpError
from mcp_synology.modules.filestation.tasks import follow_up, progress, stopping
from mcp_synology.modules.filestation.tasks.file_task import file_task
from mcp_synology.modules.filestation.tasks.progress import progress_mark, progress_text
from mcp_synology.modules.filestation.tasks.records import Handle, StopNote, TaskRecord, TaskRecords
from tests.conftest import BASE_URL, make_api_cache, make_client
from tests.test_hidden_characters import _in_ci
from tests.virtual_clock import VirtualClock

if TYPE_CHECKING:
    from collections.abc import Callable

    import pytest

    from mcp_synology.core.client import DsmClient

SNAPSHOT = Path(__file__).parents[2] / "snapshots" / "file_task.md"
# Its 10 digits are when DSM started it, which a reply turns into "running for …".
TASKID = "FileStation_17918443788CE649B9"
NOW = 1_791_844_978.0

COUNTS = {"processed_num": 1, "processed_size": 4096, "total": 8192, "progress": 0.5}
RUNNING: dict[str, Any] = {"finished": False, **COUNTS}
NOTHING_YET = {**RUNNING, "processed_num": 0, "processed_size": 0, "progress": 0}
MOVED = {**RUNNING, "processed_size": 6144, "progress": 0.75}
FINISHED = {"finished": True, "processed_num": 2, "processed_size": 8192, "progress": 1}
FAILED = {**FINISHED, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}
# A Delete's own failure, as DSM lists a folder a non-recursive delete left (QA R1 on #173): a
# record that says the delete wasn't recursive advises differently.
DELETE_FAILED = {**FINISHED, "errors": [{"code": 900, "path": "/s/a"}]}


@dataclass(frozen=True)
class Answer:
    """DSM's answer to one request: after ``wait`` seconds (or the request's own timeout, when
    that's sooner), a response or an exception."""

    reply: httpx.Response | Exception | Callable[[], httpx.Response]
    wait: float = 0.0


def ok(data: Any) -> Answer:
    return Answer(lambda: httpx.Response(200, json={"success": True, "data": data}))


def code(number: int, wait: float = 0.0) -> Answer:
    body = {"success": False, "error": {"code": number}}
    return Answer(lambda: httpx.Response(200, json=body), wait)


def http(status: int, wait: float = 0.0) -> Answer:
    return Answer(lambda: httpx.Response(status, text="<html>no</html>"), wait)


PAGE = Answer(
    lambda: httpx.Response(200, text="<html>Sign in</html>", headers={"content-type": "text/html"})
)
SILENT = Answer(httpx.ReadTimeout(""), 1000)

# How a request can fail, for the status read and the stop alike.
FAILURES = {
    "no answer": SILENT,
    "no connection": Answer(httpx.ConnectError("refused")),
    "dropped": Answer(httpx.ReadError("")),
    "500": http(500),
    "502": http(502),
    "403": http(403),
    "414": http(414),
    "a page": PAGE,
    "105": code(105),
    "expired, login 502": code(119),
    "expired, login refused": code(119),
    "expired, login silent": code(119),
    "expired, logged in": code(119),
}
READS: dict[str, list[Answer]] = {
    "running": [ok(RUNNING)],
    "running, no counts": [ok({"finished": False})],
    "running, nothing done yet": [ok(NOTHING_YET)],
    "moved": [ok(MOVED)],
    "finished": [ok(FINISHED)],
    "failed": [ok(FAILED)],
    "delete failed": [ok(DELETE_FAILED)],
    "gone": [code(599)],
    "gone once": [code(599), ok(RUNNING)],
    "gone, slowly": [code(599, 14.5)],
    "gone in 9 s": [code(599, 9.2)],
    "gone once, then slowly running": [code(599, 4.5), replace(ok(RUNNING), wait=14.5)],
    "running, slowly": [replace(ok(RUNNING), wait=14.5)],
    "finished, at the last moment": [replace(ok(FINISHED), wait=29)],
    "finished, slowly": [replace(ok(FINISHED), wait=14.5)],
    "no data": [ok(None)],
    **{name: [answer] for name, answer in FAILURES.items()},
}
STOPS = {
    "ok": ok({}),
    "ok, slowly": Answer(ok({}).reply, 14),
    "401": code(401),
    "599": code(599),
    "504": http(504),
    **FAILURES,
}


def _record(kind: Any, paths: list[str], **known: Any) -> TaskRecord:
    dest = None if kind == "delete" else "/s/to"
    return TaskRecord(Handle(kind, TASKID), paths, dest=dest, overwrite=False, **known)


def _noted(status: dict[str, Any] | None, age: float, *, settled: bool) -> TaskRecord:
    note = StopNote(
        sent=NOW - age,
        sent_clock=-age,
        progress=progress_text(status) if status else None,
        mark=progress_mark(status) if status else None,
        settled=settled,
    )
    return _record("copy", ["/s/a"], stop=note)


def _later_baseline() -> TaskRecord:
    record = _noted(RUNNING, 60, settled=True)
    assert record.stop is not None
    record.stop = replace(record.stop, baseline="1 of 8,192 items, 60%")
    return record


EARLIER = {
    "done_earlier": ["/s/b"],
    "skipped_earlier": ["/s/c"],
    "landed_earlier": ["/s/b"],
    "earlier": ["/s/b"],
}
RECORDS: dict[str, Callable[[], TaskRecord | None]] = {
    "no record": lambda: None,
    "copy": lambda: _record("copy", ["/s/a"]),
    "move, others before it": lambda: _record("move", ["/s/a"], **EARLIER),
    "delete": lambda: _record("delete", ["/s/a"], recursive=True),
    "delete, not recursive": lambda: _record("delete", ["/s/a"], recursive=False),
    "delete, bin known": lambda: _record("delete", ["/s/a"], recycle={"s": True}),
    "delete of two": lambda: _record("delete", ["/s/a", "/s/b"], recursive=True),
    "restore": lambda: _record("restore", ["/s/#recycle/a"]),
    "ended": lambda: _record("copy", ["/s/a"], final_status=FINISHED),
    "stop noted": lambda: _noted(RUNNING, 60, settled=True),
    "stop noted, unsettled": lambda: _noted(RUNNING, 60, settled=False),
    "stop noted, no progress": lambda: _noted(None, 60, settled=False),
    "delete, stop noted": lambda: replace(
        _noted(RUNNING, 60, settled=True), handle=Handle("delete", TASKID), dest=None
    ),
    "stop noted, nothing done then": lambda: _noted(NOTHING_YET, 60, settled=True),
    "stop noted, baseline later": _later_baseline,
    "copy, one done before it": lambda: _record("copy", ["/s/a"], done_earlier=["/s/b"]),
    "copy, one skipped before it": lambda: _record("copy", ["/s/a"], skipped_earlier=["/s/c"]),
    "an ID without a time": lambda: replace(
        _record("copy", ["/s/a"]), handle=Handle("copy", "FileStation_x")
    ),
    "stop noted, 6 min ago": lambda: _noted(RUNNING, 360, settled=True),
}


@dataclass(frozen=True)
class Scenario:
    action: str
    record: str
    before: str
    stop: str = ""
    after: str = ""
    details: str = ""  # "slow": what a finished task's summary reads

    def __str__(self) -> str:
        parts = [self.record, f"status {self.before}"]
        parts += [f"stop {self.stop}"] if self.stop else []
        parts += [f"then {self.after}"] if self.after else []
        parts += ["details slow"] if self.details else []
        return f"{self.action}: " + " | ".join(parts)


# The status reads after which a stop sends no stop request.
ENDS_A_STOP = (
    "finished",
    "finished, slowly",
    "failed",
    "delete failed",
    "105",
    "403",
    "414",
    "a page",
    "expired, login refused",
    "expired, login 502",
    "expired, login silent",
)


def _scenarios() -> list[Scenario]:
    every = [
        Scenario(action, record, before)
        for action in ("status", "stop")
        for record in RECORDS
        for before in READS
        # A stop after any other read goes on to the stop request: those come below.
        if action == "status" or before in ENDS_A_STOP
    ]
    late = "finished, at the last moment"  # no time left for the details
    for record in ("copy", "move, others before it", "delete"):
        every.append(Scenario("status", record, late, details="slow"))
    for record in ("copy", "ended", "delete"):
        for before in ("finished", "finished, slowly"):
            every += [Scenario(a, record, before, details="slow") for a in ("status", "stop")]
    # The stop's own answer, after each kind of read, then the read that says what happened.
    for before in READS:
        if before in ENDS_A_STOP:
            continue
        few = before not in ("running", "gone")
        for record in ("no record", "copy") if few else ("no record", "copy", "stop noted"):
            every += [Scenario("stop", record, before, stop) for stop in STOPS]
    afters = [a for a in READS if a not in ("running, no counts", "gone once")]
    for before in ("running", "gone", "no answer", "502"):
        for stop in ("no answer", "504", "599"):
            for record in ("no record", "copy"):
                every += [Scenario("stop", record, before, stop, after) for after in afters]
    for record in ("no record", "copy"):
        every += [Scenario("stop", record, "running, slowly", "no answer", a) for a in afters]
        # No time left to read a lost task's status again.
        before = "gone once, then slowly running"
        every.append(Scenario("stop", record, before, "no answer", "gone in 9 s"))
    # A result the server remembers, when DSM no longer gives one.
    every += [Scenario("stop", "ended", before, "ok") for before in ("gone", "no answer", "502")]
    for record in RECORDS:
        for stop, after in (("ok", ""), ("no answer", "running"), ("no answer", "gone")):
            every.append(Scenario("stop", record, "running", stop, after))
    return list(dict.fromkeys(every))


class _Dsm:
    """Answers one scenario's requests on the simulated clock."""

    def __init__(self, scenario: Scenario, client: DsmClient, handle: Handle) -> None:
        self.api = f"SYNO.FileStation.{'Delete' if handle.kind == 'delete' else 'CopyMove'}"
        self.taskid = json.dumps(handle.taskid)  # quoted: #121
        self.scenario = scenario
        self.client = client
        self.sent: list[str] = []
        self.stopped = False
        self._reads: dict[str, int] = {}
        self._login = ""

    def _next(self, request: httpx.Request) -> Answer:
        api, method = request.url.params["api"], request.url.params["method"]
        if not api.endswith((".Delete", ".CopyMove")):
            self.sent.append(f"{api.rpartition('.')[2]} {method}")
            slow = 1000 if self.scenario.details else 0
            if method == "getinfo":
                paths = request.url.params["path"].split(",")
                files = [{"path": p, "name": p.rpartition("/")[2], "isdir": False} for p in paths]
                return replace(ok({"files": files}), wait=slow)
            return replace(ok({"files": [], "total": 0, "shares": []}), wait=slow)
        sent = {k: request.url.params[k] for k in ("api", "version", "taskid")}
        assert sent == {"api": self.api, "version": "2", "taskid": self.taskid}
        self.sent.append(method)
        if method == "stop":
            self.stopped = True
            name, answers = self.scenario.stop, [STOPS[self.scenario.stop]]
        else:
            name = self.scenario.after if self.stopped else self.scenario.before
            name = name or self.scenario.before
            answers = READS[name]
        if self.client.sid == "new":  # logged in again: the request is answered this time
            return ok({}) if method == "stop" else ok(RUNNING)
        self._login = name.partition(", ")[2]
        turn = f"{self.stopped} {name}"
        self._reads[turn] = self._reads.get(turn, 0) + 1
        return answers[min(self._reads[turn], len(answers)) - 1]

    async def answer(self, request: httpx.Request) -> httpx.Response:
        answer = self._next(request)
        limit = request.extensions["timeout"]["read"]
        if answer.wait:
            await asyncio.sleep(min(answer.wait, limit))
            if answer.wait > limit:
                raise httpx.ReadTimeout("")
        if isinstance(answer.reply, Exception):
            raise answer.reply
        assert not isinstance(answer.reply, httpx.Response)
        return answer.reply()

    async def login(self) -> None:
        self.sent.append("login")
        if self._login == "login 502":
            raise DsmHttpError("SYNO.API.Auth/login: DSM answered HTTP 502.", 502)
        if self._login == "login refused":
            raise AuthenticationError("Invalid username or password.", code=400)
        if self._login == "login silent":
            await asyncio.sleep(1000)
        self.client.sid = "new"


def _note(record: TaskRecord | None) -> str:
    if record is None:
        return "no record"
    note = record.stop
    stop = "no note"
    if note is not None:
        at = f"{note.sent - NOW:+.0f} s, {note.progress}, counts {note.mark}"
        stop = f"noted {at}, {'settled' if note.settled else 'unsettled'}, base {note.baseline}"
    ended = "" if record.final_status is None else f", ended {json.dumps(record.final_status)}"
    return f"{stop}{ended}"


async def _run(scenario: Scenario, clock: VirtualClock, client: DsmClient) -> tuple[str, str]:
    """The reply, and what went with it."""
    start = clock.now()
    follow_up.time.time = lambda: NOW + clock.now() - start  # type: ignore[method-assign]
    records = TaskRecords(clock=lambda: clock.now() - start)
    record = RECORDS[scenario.record]()
    handle = Handle("copy", TASKID) if record is None else record.handle
    if record is not None:
        records.add(record)
    client.sid = "old"
    dsm = _Dsm(scenario, client, handle)
    client.set_re_auth_callback(dsm.login)
    respx.route(url__startswith=BASE_URL).mock(side_effect=dsm.answer)
    try:
        reply = await file_task(
            client,
            records=records,
            handle=str(handle),
            action=scenario.action,  # type: ignore[arg-type]
        )
    except ToolError as e:
        error = json.loads(str(e))["error"]
        flag = "retryable" if error["retryable"] else "not retryable"
        reply = f"ERROR {error['code']}, {flag}: {error['message']}\n-> {error.get('suggestion')}"
    took = clock.now() - start
    await client.finish_relogin()  # one given up on goes on: not into the next scenario
    sent = ", ".join(dsm.sent) or "nothing"
    return reply, f"{took:.1f} s; {sent}; {_note(records.get(handle))}"


async def _replies(monkeypatch: pytest.MonkeyPatch) -> str:
    """Every reply once, with the scenarios that give it."""
    clock = VirtualClock(monkeypatch)
    clock.patch_module(deadline)
    fake = types.SimpleNamespace(monotonic=clock.now, time=clock.now)
    for module in (follow_up, progress, stopping):
        monkeypatch.setattr(module, "time", fake)
    given: dict[str, list[str]] = {}
    async with make_client(make_api_cache()) as client:
        for scenario in _scenarios():
            reply, rest = await _run(scenario, clock, client)
            given.setdefault(reply, []).append(f"- {scenario}\n  {rest}")
    sections = (f"```text\n{reply}\n```\n\n" + "\n".join(by) for reply, by in given.items())
    return "\n\n".join(["# file_task's replies, and what gives each", *sections]) + "\n"


@respx.mock
async def test_no_reply_changed(monkeypatch: pytest.MonkeyPatch) -> None:
    now = await _replies(monkeypatch)
    if os.environ.get("UPDATE_SNAPSHOTS") == "1":
        assert not _in_ci(), "UPDATE_SNAPSHOTS=1 is refused in CI: rewrite the snapshot locally"
        SNAPSHOT.write_text(now, encoding="utf-8", newline="\n")
    assert now == SNAPSHOT.read_text(encoding="utf-8"), __doc__
