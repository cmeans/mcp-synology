"""share_snapshot, delete_snapshots, set_snapshot_schedule (#1024).

The vdsm 7.4.1 capture answers the shared-folder list; `FakeSnapshots` answers the snapshot
calls as DSM did on all four vdsm versions (the research note for #1024 in the private
planning repo): a snapshot's name is its time, `set` merges, `delete` answers success with a
code per missing name, `set_schedule` with `task_id` -1 adds a task.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest
import respx

from mcp_synology.core.client import DsmClient
from mcp_synology.core.client.catalog import ApiCatalog
from mcp_synology.modules.storage.runtime import ShareLocks
from mcp_synology.modules.storage.snapshot_writes import (
    delete_snapshots,
    set_snapshot_schedule,
    share_snapshot,
)
from mcp_synology.modules.storage.snapshots import list_snapshots
from tests.conftest import BASE_URL
from tests.modules.storage.dsm import Replay, api_cache, err, flat, ok, run, run_error

VDSM = "dsm-7.4.1-vdsm.json"
SNAP = "SYNO.Core.Share.Snapshot"
TAKEN = "GMT+01-2026.10.28-16.04.28"  # the capture's own snapshot of writable
NEW = "GMT+01-2026.12.28-20.50.21"


class FakeSnapshots:
    """DSM's snapshot calls for the shared folder `writable`, with state."""

    def __init__(
        self,
        *,
        locked: bool = False,
        task_id: int = -1,
        replication: str | None = "running",
        san: str | None = "running",
    ) -> None:
        # Snapshot Replication's and SAN Manager's status in Package list; None: not installed.
        self.replication = replication
        self.san = san
        self.snaps: list[dict[str, Any]] = [
            {
                "desc": "mcp capture",
                "lock": locked,
                "schedule_snapshot": False,
                "time": TAKEN,
                "worm_lock": False,
            }
        ]
        self.task_id = task_id
        self.enabled = False
        self.schedule: dict[str, Any] = {
            "date": "2026/10/28", "date_type": 0, "hour": 0, "last_work_hour": 0, "min": 0,
            "monthly_week": [], "next_trigger_time": "", "repeat": 0, "repeat_hour": 0,
            "repeat_hour_store_config": None, "repeat_min": 0, "repeat_min_store_config": None,
            "week_name": "0,1,2,3,4,5,6",
        }  # fmt: skip
        self.sent: list[dict[str, str]] = []
        self.create_reply: dict[str, Any] | Exception | None = None
        self.list_shows_new = True

    def answer(self, query: dict[str, str]) -> dict[str, Any] | None:
        if query.get("api") == "SYNO.Core.Package" and query.get("method") == "list":
            self.sent.append(query)
            # Only v2 with the status field gives each package's status.
            if query.get("version") != "2" or query.get("additional") != '["status"]':
                return None
            packages = [{"id": "ReplicationService", "additional": {"status": "running"}}]
            for package, status in (
                ("SnapshotReplication", self.replication),
                ("ScsiTarget", self.san),
            ):
                if status is not None:
                    packages.append({"id": package, "additional": {"status": status}})
            return ok({"packages": packages, "total": len(packages)})
        if query.get("api") != SNAP:
            return None
        method = query["method"]
        self.sent.append(query)
        if method == "list":
            return ok({"snapshots": json.loads(json.dumps(self.snaps)), "total": len(self.snaps)})
        if method == "create":
            if isinstance(self.create_reply, Exception):
                raise self.create_reply
            if self.create_reply is not None:
                return self.create_reply
            info = json.loads(query["snapinfo"])
            if self.list_shows_new:
                self.snaps.append(
                    {"desc": info.get("desc", ""), "lock": info.get("lock", True), "time": NEW,
                     "schedule_snapshot": False, "worm_lock": False}
                )  # fmt: skip
            return ok(NEW)
        if method == "set":
            row = next((s for s in self.snaps if s["time"] == json.loads(query["snapshot"])), None)
            if row is not None:
                row.update(json.loads(query["snapinfo"]))
            return ok()
        if method == "delete":
            names = json.loads(query["snapshots"])
            missing = [{n: 3351} for n in names if n not in {s["time"] for s in self.snaps}]
            self.snaps = [s for s in self.snaps if s["time"] not in names]
            return ok(missing)
        if method == "get_schedule":
            return ok(
                {
                    "enable_snapshot_schedule": self.enabled,
                    "schedule": dict(self.schedule),
                    "task_id": self.task_id,
                }
            )
        if method == "set_schedule":
            if self.task_id == -1 or json.loads(query["task_id"]) != self.task_id:
                self.task_id = 7  # a new task, as DSM adds for -1
            self.enabled = json.loads(query["enable_snapshot_schedule"])
            self.schedule = json.loads(query["schedule"])
            return ok()
        return None


def _setup(fake: FakeSnapshots) -> Any:
    def setup(replay: Replay, _: Any) -> None:
        bare = next(r for q, r in replay.routes if q.get("api") == "SYNO.Core.Share")
        replay.answer({"api": "SYNO.Core.Share", "method": "list"}, bare)
        original = replay._reply

        def reply(query: dict[str, str]) -> dict[str, Any] | int:
            return fake.answer(query) or original(query)

        replay._reply = reply  # type: ignore[method-assign]

    return setup


def _sent(fake: FakeSnapshots, method: str) -> list[dict[str, str]]:
    return [q for q in fake.sent if q["method"] == method]


# --- share_snapshot ---------------------------------------------------------------


async def test_create_sends_lock_and_shows_the_new_snapshot() -> None:
    fake = FakeSnapshots()
    text, _ = await run(
        share_snapshot, VDSM, setup=_setup(fake), action="create", share="WRITABLE",
        description="before upgrade",
    )  # fmt: skip
    (create,) = _sent(fake, "create")
    assert create["name"] == '"writable"' and create["version"] == "1"
    # No lock given is unlocked: DSM's own default is a locked snapshot.
    assert json.loads(create["snapinfo"]) == {"desc": "before upgrade", "lock": False}
    assert "Took a snapshot of writable" in text
    assert NEW in text and "2026-12-28 19:50:21 UTC" in text
    assert flat("Locked: no") in flat(text) and "before upgrade" in text


async def test_create_locked() -> None:
    fake = FakeSnapshots()
    text, _ = await run(
        share_snapshot, VDSM, setup=_setup(fake), action="create", share="writable", lock=True
    )
    assert json.loads(_sent(fake, "create")[0]["snapinfo"]) == {"desc": "", "lock": True}
    assert flat("Locked: yes") in flat(text)


async def test_create_3300_is_explained_but_not_retryable() -> None:
    # 3300 is also DSM's code for other refusals: a model mustn't retry it in a loop.
    fake = FakeSnapshots()
    fake.create_reply = err(3300)
    error = await run_error(
        share_snapshot, VDSM, setup=_setup(fake), action="create", share="writable"
    )
    assert "3300" in error["message"] and "same second" in error["message"]
    assert "other refusals" in error["message"]
    assert error["retryable"] is False and "list_snapshots" in error["suggestion"]
    assert [q["method"] for q in fake.sent] == ["create"]


async def test_create_never_sent_is_the_transport_error() -> None:
    # Nothing reached DSM, so nothing was taken: the server's usual `unavailable`.
    fake = FakeSnapshots()
    fake.create_reply = httpx.ConnectError("refused")
    with pytest.raises(httpx.ConnectError):
        await run(share_snapshot, VDSM, setup=_setup(fake), action="create", share="writable")


async def test_create_read_back_failing_is_no_error() -> None:
    # The snapshot was taken: an error would read as a failure, and a retry take a second one.
    fake = FakeSnapshots()
    original = fake.answer

    def answer(query: dict[str, str]) -> dict[str, Any] | None:
        if query.get("method") == "list" and query.get("api") == SNAP and _sent(fake, "create"):
            raise httpx.ReadTimeout("")
        return original(query)

    fake.answer = answer  # type: ignore[method-assign]
    text, _ = await run(share_snapshot, VDSM, setup=_setup(fake), action="create", share="writable")
    assert f"DSM took snapshot {NEW} of writable" in text
    assert "couldn't be listed again (ReadTimeout)" in text and "list_snapshots" in text
    assert len(_sent(fake, "create")) == 1


async def test_create_with_no_answer_is_not_known() -> None:
    fake = FakeSnapshots()
    fake.create_reply = httpx.ReadTimeout("")
    error = await run_error(
        share_snapshot, VDSM, setup=_setup(fake), action="create", share="writable"
    )
    assert error["code"] == "timeout" and error["retryable"] is False
    assert "isn't known" in error["message"] and "list_snapshots" in error["suggestion"]


async def test_create_not_yet_listed() -> None:
    fake = FakeSnapshots()
    fake.list_shows_new = False
    text, _ = await run(share_snapshot, VDSM, setup=_setup(fake), action="create", share="writable")
    assert NEW in text and "doesn't show it yet" in text


async def test_edit_sends_only_what_changes_and_reads_it_back() -> None:
    fake = FakeSnapshots()
    text, _ = await run(
        share_snapshot, VDSM, setup=_setup(fake), action="edit", share="writable",
        snapshot=TAKEN, lock=True,
    )  # fmt: skip
    (sent,) = _sent(fake, "set")
    assert json.loads(sent["snapinfo"]) == {"lock": True}
    assert sent["snapshot"] == json.dumps(TAKEN)
    assert flat("Locked: yes") in flat(text) and "mcp capture" in text
    assert [q["method"] for q in fake.sent] == ["list", "set", "list"]


async def test_edit_of_a_missing_snapshot_is_not_found_before_set() -> None:
    # DSM answers success to `set` on a snapshot that doesn't exist.
    fake = FakeSnapshots()
    error = await run_error(
        share_snapshot, VDSM, setup=_setup(fake), action="edit", share="writable",
        snapshot="GMT+01-2020.01.01-00.00.00", description="x",
    )  # fmt: skip
    assert error["code"] == "not_found" and error["param"] == "snapshot"
    assert _sent(fake, "set") == []


@pytest.mark.parametrize(
    ("kwargs", "param"),
    [
        ({"action": "create", "snapshot": TAKEN}, "snapshot"),
        ({"action": "edit"}, "snapshot"),
        ({"action": "edit", "snapshot": TAKEN}, "description"),
        ({"action": "rename"}, "action"),
        ({"action": "create", "description": "a\nb"}, "description"),
        ({"action": "create", "description": "a\u2028b"}, "description"),
        ({"action": "edit", "snapshot": TAKEN, "description": "a\u202eb"}, "description"),
    ],
)
async def test_refused_before_any_call(kwargs: dict[str, Any], param: str) -> None:
    replays: list[Replay] = []
    error = await run_error(share_snapshot, VDSM, replay_out=replays, share="writable", **kwargs)
    assert error["code"] == "invalid_parameter" and error["param"] == param
    assert "value" not in error or param != "description"  # never echoed
    assert replays[0].seen == []


async def test_unknown_share_is_not_found() -> None:
    fake = FakeSnapshots()
    error = await run_error(share_snapshot, VDSM, setup=_setup(fake), action="create", share="nope")
    assert error["code"] == "not_found" and "writable" in error["valid"]
    assert fake.sent == []


async def test_non_admin() -> None:
    fake = FakeSnapshots()
    fake.create_reply = err(105)
    error = await run_error(
        share_snapshot, VDSM, setup=_setup(fake), action="create", share="writable"
    )
    assert error["code"] == "permission_denied" and "administrator" in error["message"]


# --- delete_snapshots -------------------------------------------------------------


async def test_delete() -> None:
    fake = FakeSnapshots()
    text, _ = await run(
        delete_snapshots, VDSM, setup=_setup(fake), share="writable", snapshots=[TAKEN, TAKEN]
    )
    (sent,) = _sent(fake, "delete")
    assert json.loads(sent["snapshots"]) == [TAKEN]  # a name given twice is sent once
    assert sent["name"] == '"writable"' and sent["version"] == "1"
    assert "Deleted 1 snapshot of writable" in text and "2026-10-28 15:04:28 UTC" in text
    assert "Still there" not in text


async def test_locked_is_refused_without_include_locked() -> None:
    fake = FakeSnapshots(locked=True)
    error = await run_error(
        delete_snapshots, VDSM, setup=_setup(fake), share="writable", snapshots=[TAKEN]
    )
    assert error["code"] == "invalid_parameter" and error["param"] == "include_locked"
    assert "Nothing was deleted" in error["message"] and "Ask the user" in error["suggestion"]
    assert _sent(fake, "delete") == []


async def test_locked_with_include_locked() -> None:
    fake = FakeSnapshots(locked=True)
    text, _ = await run(
        delete_snapshots, VDSM, setup=_setup(fake), share="writable", snapshots=[TAKEN],
        include_locked=True,
    )  # fmt: skip
    assert "was locked" in text and "Deleted 1 snapshot" in text


async def test_a_missing_name_deletes_nothing() -> None:
    fake = FakeSnapshots()
    error = await run_error(
        delete_snapshots, VDSM, setup=_setup(fake), share="writable",
        snapshots=[TAKEN, "GMT+01-2020.01.01-00.00.00"],
    )  # fmt: skip
    assert error["code"] == "not_found" and error["value"] == ["GMT+01-2020.01.01-00.00.00"]
    assert _sent(fake, "delete") == []


async def test_one_still_there_after_the_delete_is_reported() -> None:
    fake = FakeSnapshots()
    original = fake.answer

    def keep(query: dict[str, str]) -> dict[str, Any] | None:
        if query.get("method") == "delete":
            fake.sent.append(query)
            return ok([{TAKEN: 3351}])
        return original(query)

    fake.answer = keep  # type: ignore[method-assign]
    text, _ = await run(
        delete_snapshots, VDSM, setup=_setup(fake), share="writable", snapshots=[TAKEN]
    )
    assert "Deleted" not in text
    assert flat(f"Still there after the delete: {TAKEN} (DSM error 3351)") in flat(text)


async def test_delete_read_back_failing_is_no_error() -> None:
    fake = FakeSnapshots()
    original = fake.answer

    def answer(query: dict[str, str]) -> dict[str, Any] | None:
        if query.get("method") == "list" and _sent(fake, "delete"):
            return err(117)
        return original(query)

    fake.answer = answer  # type: ignore[method-assign]
    text, _ = await run(
        delete_snapshots, VDSM, setup=_setup(fake), share="writable", snapshots=[TAKEN]
    )
    assert "DSM answered the delete of 1 snapshot(s) of writable" in text
    assert "couldn't be listed again (DSM error 117)" in text


async def test_several_locked_are_named_together() -> None:
    fake = FakeSnapshots(locked=True)
    fake.snaps.append({**fake.snaps[0], "time": NEW})
    error = await run_error(
        delete_snapshots, VDSM, setup=_setup(fake), share="writable", snapshots=[TAKEN, NEW]
    )
    assert f"{TAKEN}, {NEW} are locked. Someone locked them to keep them" in error["message"]


@pytest.mark.parametrize("snapshots", [[], [f"n{i}" for i in range(21)]])
async def test_count_out_of_range(snapshots: list[str]) -> None:
    replays: list[Replay] = []
    error = await run_error(
        delete_snapshots, VDSM, replay_out=replays, share="writable", snapshots=snapshots
    )
    assert error["code"] == "invalid_parameter" and error["param"] == "snapshots"
    assert replays[0].seen == []


# --- set_snapshot_schedule ----------------------------------------------------------


async def test_schedule_sends_back_the_task_id() -> None:
    fake = FakeSnapshots(task_id=3)
    text, _ = await run(
        set_snapshot_schedule, VDSM, setup=_setup(fake), share="writable", enabled=True,
        days=["Mon", "friday", "sun"], start_time="2:30",
    )  # fmt: skip
    (sent,) = _sent(fake, "set_schedule")
    assert sent["task_id"] == "3" and sent["enable_snapshot_schedule"] == "true"
    sched = json.loads(sent["schedule"])
    assert (sched["week_name"], sched["hour"], sched["min"]) == ("0,1,5", 2, 30)
    assert sched["last_work_hour"] == 2  # no repeat: the start hour
    assert fake.task_id == 3  # edited in place, no new task
    assert [q["method"] for q in fake.sent] == [
        "list",  # Package list: Snapshot Replication running
        "get_schedule",
        "set_schedule",
        "get_schedule",
    ]
    assert "Snapshot schedule of writable" in text


async def test_schedule_repeat_and_until_hour() -> None:
    fake = FakeSnapshots()
    await run(
        set_snapshot_schedule, VDSM, setup=_setup(fake), share="writable", enabled=True,
        start_time="08:00", repeat="2h", until_hour=18,
    )  # fmt: skip
    sched = json.loads(_sent(fake, "set_schedule")[0]["schedule"])
    assert (sched["repeat_hour"], sched["repeat_min"], sched["last_work_hour"]) == (2, 0, 18)


async def test_schedule_new_repeat_runs_to_the_end_of_the_day() -> None:
    fake = FakeSnapshots()
    await run(
        set_snapshot_schedule, VDSM, setup=_setup(fake), share="writable", enabled=True,
        start_time="08:00", repeat="15m",
    )  # fmt: skip
    sched = json.loads(_sent(fake, "set_schedule")[0]["schedule"])
    assert (sched["repeat_hour"], sched["repeat_min"], sched["last_work_hour"]) == (0, 15, 23)


async def test_schedule_keeps_what_is_not_passed() -> None:
    fake = FakeSnapshots(task_id=3)
    fake.schedule.update(week_name="1,3", hour=4, min=15)
    await run(set_snapshot_schedule, VDSM, setup=_setup(fake), share="writable", enabled=False)
    sent = _sent(fake, "set_schedule")[0]
    assert sent["enable_snapshot_schedule"] == "false"
    sched = json.loads(sent["schedule"])
    assert (sched["week_name"], sched["hour"], sched["min"]) == ("1,3", 4, 15)


async def test_schedule_new_repeat_on_a_daily_schedule_runs_to_23() -> None:
    # A daily schedule's last hour is its start hour: a repeat added to it runs to 23.
    fake = FakeSnapshots(task_id=3)
    fake.schedule.update(hour=8, last_work_hour=8)
    await run(
        set_snapshot_schedule, VDSM, setup=_setup(fake), share="writable", enabled=True,
        repeat="2h",
    )  # fmt: skip
    sched = json.loads(_sent(fake, "set_schedule")[0]["schedule"])
    assert (sched["hour"], sched["repeat_hour"], sched["last_work_hour"]) == (8, 2, 23)


async def test_schedule_repeat_on_the_default_schedule_runs_to_23() -> None:
    fake = FakeSnapshots()  # hour 0, last 0, no repeat
    await run(
        set_snapshot_schedule, VDSM, setup=_setup(fake), share="writable", enabled=True,
        repeat="1h",
    )  # fmt: skip
    sched = json.loads(_sent(fake, "set_schedule")[0]["schedule"])
    assert (sched["hour"], sched["repeat_hour"], sched["last_work_hour"]) == (0, 1, 23)


async def test_schedule_repeat_none_is_once_a_day() -> None:
    fake = FakeSnapshots(task_id=3)
    fake.schedule.update(hour=6, repeat_hour=2, last_work_hour=20)
    await run(
        set_snapshot_schedule, VDSM, setup=_setup(fake), share="writable", enabled=True,
        repeat="none",
    )  # fmt: skip
    sched = json.loads(_sent(fake, "set_schedule")[0]["schedule"])
    assert (sched["repeat_hour"], sched["repeat_min"], sched["last_work_hour"]) == (0, 0, 6)


async def test_schedule_full_day_names() -> None:
    fake = FakeSnapshots()
    await run(
        set_snapshot_schedule, VDSM, setup=_setup(fake), share="writable", enabled=True,
        days=["Saturday", " SUN "],
    )  # fmt: skip
    assert json.loads(_sent(fake, "set_schedule")[0]["schedule"])["week_name"] == "0,6"


async def test_schedule_start_after_the_last_hour_is_refused() -> None:
    fake = FakeSnapshots(task_id=3)
    fake.schedule.update(hour=8, repeat_hour=1, last_work_hour=18)
    error = await run_error(
        set_snapshot_schedule, VDSM, setup=_setup(fake), share="writable", enabled=True,
        start_time="20:00",
    )  # fmt: skip
    assert error["param"] == "until_hour" and "Pass until_hour" in error["suggestion"]
    assert _sent(fake, "set_schedule") == []


async def test_schedule_with_no_task_id_is_not_set() -> None:
    fake = FakeSnapshots()
    original = fake.answer

    def answer(query: dict[str, str]) -> dict[str, Any] | None:
        if query.get("method") == "get_schedule":
            return ok({"enable_snapshot_schedule": False, "schedule": {}})
        return original(query)

    fake.answer = answer  # type: ignore[method-assign]
    error = await run_error(
        set_snapshot_schedule, VDSM, setup=_setup(fake), share="writable", enabled=True
    )
    assert error["code"] == "dsm_error" and "task_id" in error["message"]
    assert _sent(fake, "set_schedule") == []


@pytest.mark.parametrize(
    "passed",
    [{"days": ["mon"]}, {"start_time": "05:00"}, {"repeat": "1h"}, {"until_hour": 20}],
)
async def test_schedule_off_takes_nothing_else(passed: dict[str, Any]) -> None:
    # A schedule that's off shows only as off: a change made then couldn't be checked.
    replays: list[Replay] = []
    error = await run_error(
        set_snapshot_schedule, VDSM, replay_out=replays, share="writable", enabled=False,
        **passed,
    )  # fmt: skip
    assert error["code"] == "invalid_parameter" and error["param"] == next(iter(passed))
    assert replays[0].seen == []


@pytest.mark.parametrize(
    ("kwargs", "param"),
    [
        ({"start_time": "25:00"}, "start_time"),
        ({"start_time": "12:75"}, "start_time"),
        ({"start_time": "noon"}, "start_time"),
        ({"days": ["someday"]}, "days"),
        ({"days": ["mon-fri"]}, "days"),
        ({"days": ["Monkey"]}, "days"),
        ({"days": ["mon", "tues"]}, "days"),
        ({"days": []}, "days"),
        ({"repeat": "7m"}, "repeat"),
        ({"until_hour": 20}, "until_hour"),  # no repeat
        ({"start_time": "10:00", "repeat": "1h", "until_hour": 9}, "until_hour"),
        ({"start_time": "10:00", "repeat": "1h", "until_hour": 24}, "until_hour"),
    ],
)
async def test_schedule_refused_before_set(kwargs: dict[str, Any], param: str) -> None:
    fake = FakeSnapshots()
    error = await run_error(
        set_snapshot_schedule, VDSM, setup=_setup(fake), share="writable", enabled=True,
        **kwargs,
    )  # fmt: skip
    assert error["code"] == "invalid_parameter" and error["param"] == param
    assert _sent(fake, "set_schedule") == []


async def test_schedule_unknown_share_is_not_found_before_get_schedule() -> None:
    # get_schedule answers success, with a default schedule, for a share that doesn't exist.
    fake = FakeSnapshots()
    error = await run_error(
        set_snapshot_schedule, VDSM, setup=_setup(fake), share="nope", enabled=True
    )
    assert error["code"] == "not_found"
    assert fake.sent == []


async def test_two_schedule_changes_at_once_make_one_task() -> None:
    # QA r1 on #1034: both read task_id -1 and DSM made two tasks. The lock per share keeps
    # the second call's read until the first's set is done.
    fake = FakeSnapshots()
    replay = Replay(VDSM)
    locks = ShareLocks()

    async def answer(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0)  # let the other call run between requests, as a NAS would
        return replay.handler(request)

    with respx.mock:
        client = DsmClient(base_url=BASE_URL)
        client.apis = ApiCatalog(api_cache())
        respx.get(f"{BASE_URL}/webapi/entry.cgi").mock(side_effect=answer)
        async with client:
            _setup(fake)(replay, client)
            await asyncio.gather(
                set_snapshot_schedule(client, "writable", True, days=["mon"], locks=locks),
                set_snapshot_schedule(client, "WRITABLE", True, start_time="04:00", locks=locks),
            )
    assert [q["task_id"] for q in _sent(fake, "set_schedule")] == ["-1", "7"]
    sched = fake.schedule
    assert (sched["week_name"], sched["hour"]) == ("1", 4)  # neither change lost


async def test_turning_off_a_schedule_never_set_sends_nothing() -> None:
    # set_schedule with task_id -1 would make a task, a disabled one (QA r1 on #1034).
    fake = FakeSnapshots()
    text, _ = await run(
        set_snapshot_schedule, VDSM, setup=_setup(fake), share="writable", enabled=False
    )
    assert _sent(fake, "set_schedule") == [] and "Schedule: off" in flat(text).replace(" :", ":")


# --- Snapshot Replication -----------------------------------------------------------
# DSM stores a share's schedule without Snapshot Replication and shows it on, but the task
# it runs exits when the package isn't enabled: no snapshot (vdsm 7.1 and a real DSM 7.1.1,
# 2026-12-28; with the package installed, the same schedule fired on vdsm 7.1).


@pytest.mark.parametrize(
    ("replication", "san", "said"),
    [
        (None, "running", "Snapshot Replication isn't installed"),
        ("stop", "running", "Snapshot Replication isn't running"),
        ("running", "stop", "SAN Manager isn't running"),
        ("running", None, "SAN Manager isn't installed"),
        ("upgrading", "running", "Snapshot Replication isn't running"),
        ("starting", "running", "Snapshot Replication is still starting"),
    ],
)
async def test_schedule_on_needs_snapshot_replication(
    replication: str | None, san: str | None, said: str
) -> None:
    fake = FakeSnapshots(replication=replication, san=san)
    error = await run_error(
        set_snapshot_schedule, VDSM, setup=_setup(fake), share="writable", enabled=True,
        days=["mon"], start_time="03:00",
    )  # fmt: skip
    starting = "starting" in said  # the one worth trying again
    assert error["code"] == "not_supported" and error["retryable"] is starting
    assert f"failed: {said} on this NAS" in error["message"]
    assert "takes no snapshots" in error["message"]
    assert ("try again shortly" if starting else "Package Center") in error["suggestion"]
    assert _sent(fake, "set_schedule") == [] and _sent(fake, "get_schedule") == []


async def test_schedule_off_needs_no_snapshot_replication() -> None:
    fake = FakeSnapshots(replication=None, task_id=3)
    fake.enabled = True
    text, _ = await run(
        set_snapshot_schedule, VDSM, setup=_setup(fake), share="writable", enabled=False
    )
    assert fake.enabled is False and "Schedule: off" in flat(text).replace(" :", ":")
    assert all(q.get("api") != "SYNO.Core.Package" for q in fake.sent)


@pytest.mark.parametrize("status", [None, "stop"])
async def test_list_says_an_on_schedule_takes_no_snapshots(status: str | None) -> None:
    fake = FakeSnapshots(replication=status, task_id=3)
    fake.enabled = True
    text, _ = await run(list_snapshots, VDSM, setup=_setup(fake), share="writable")
    assert "but it takes no snapshots: Snapshot Replication" in flat(text)
    whole, _ = await run(list_snapshots, VDSM, setup=_setup(fake))
    assert "No schedule takes snapshots: Snapshot Replication" in flat(whole)


async def test_list_with_snapshot_replication_running_or_schedule_off() -> None:
    fake = FakeSnapshots(task_id=3)
    fake.enabled = True
    text, _ = await run(list_snapshots, VDSM, setup=_setup(fake), share="writable")
    assert "takes no snapshots" not in flat(text)
    off = FakeSnapshots(replication=None)
    text, _ = await run(list_snapshots, VDSM, setup=_setup(off), share="writable")
    assert "takes no snapshots" not in flat(text)
    assert all(q.get("api") != "SYNO.Core.Package" for q in off.sent)  # not asked
