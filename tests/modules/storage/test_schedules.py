"""get_storage_schedules against the real-NAS and vdsm captures."""

from __future__ import annotations

import pytest

from mcp_synology.modules.storage.schedules import get_storage_schedules, smart_block
from tests.modules.storage.dsm import VDSM, flat, pause_scrub, run


class TestRunningSmartTest:
    """#860: the row lists the disks a running task started on, and says once that a disk
    listed may have finished."""

    @staticmethod
    def _tasks(*running: dict[str, object]) -> dict[str, object]:
        return {"smart": {"tasks": [{"status": "running", **t} for t in running]}}

    def test_one_task(self) -> None:
        text = flat(smart_block({}, self._tasks({"test_style": "extend", "target": ["sda"]})))
        assert "Running now: extended test, started on sda (a disk listed may have" in text

    def test_two_tasks_get_the_note_once(self) -> None:
        tasks = self._tasks(
            {"test_style": "extend", "target": ["sda"]},
            {"test_style": "quick", "target": ["sdc"]},
        )
        text = flat(smart_block({}, tasks))
        assert "extended test, started on sda; quick test, started on sdc (a disk listed" in text
        assert text.count("may have finished already") == 1

    @pytest.mark.parametrize("target", [None, [], [""]])
    def test_no_target_says_so(self, target: object) -> None:
        text = flat(smart_block({}, self._tasks({"test_style": "extend", "target": target})))
        assert "Running now: extended test, started on —" in text
        # No disk listed, so no note about one (pre-QA r2).
        assert "a disk listed" not in text


async def test_real_nas() -> None:
    text, replay = await run(get_storage_schedules)
    assert replay.unmatched == []
    for line in (
        "On: yes",
        "Every: 3 months",
        "Next run: about 2026-12-18 06:00:00 UTC",
        "Runs: only in the hours below",
        "Disk Test: quick test of all disks, on, next 2026-10-29 04:00 (NAS time)",
        "Extended Tests: extended test of all disks, on, next 2026-11-01 02:00 (NAS time)",
        "Running now: extended test, started on sda, sdb, sdc, sdd, sde, sdf (a disk listed may "
        "have finished already: get_storage_overview or list_disks shows which are still testing)",
        "First run: about 2022-12-18 06:00:00 UTC",
        "Legend: # = may run . = doesn't run",
        "Deduplication: not available on this NAS",
        "Snapshot schedules are per shared folder: use list_snapshots.",
    ):
        assert flat(line) in flat(text)
    assert "    Sun  #  #  #" in text
    # Reclamation runs at any time, so it has no grid.
    reclaim = text.split("Space reclamation", 1)[1].split("SSD TRIM", 1)[0]
    assert "Sun" not in reclaim


async def test_741_dedupe_window() -> None:
    text, replay = await run(get_storage_schedules, "dsm-7.4.1-vdsm.json")
    assert replay.unmatched == []
    dedupe = text.split("Btrfs deduplication", 1)[1]
    assert "Mon  #  #  #  #  #  #  #  .  ." in dedupe


@pytest.mark.parametrize("fixture", VDSM)
async def test_vdsm(fixture: str) -> None:
    text, replay = await run(get_storage_schedules, fixture)
    assert replay.unmatched == []
    assert flat("Tasks: none") in flat(text)
    assert flat("On: no") in flat(text)


async def test_a_paused_scrub_isnt_running() -> None:
    """#992: DSM's schedule says running while the scrub task says paused; paused wins."""
    text, _ = await run(get_storage_schedules, setup=pause_scrub)
    block = text.split("Data scrubbing", 1)[1].split("S.M.A.R.T. tests", 1)[0]
    assert flat("Running now: no, paused") in flat(block)
    assert flat("Paused run's start: about 2026-12-18 06:00:00 UTC") in flat(block)
    assert "Next run" not in block
    plain, _ = await run(get_storage_schedules)
    assert "paused" not in plain.split("S.M.A.R.T. tests", 1)[0]
