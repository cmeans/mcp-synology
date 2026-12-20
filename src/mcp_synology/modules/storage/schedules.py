"""get_storage_schedules: scrubbing, S.M.A.R.T. tests, reclamation, dedupe, TRIM."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from mcp_synology.core.dsm_values import dicts
from mcp_synology.core.formatting import (
    format_key_value,
    nested_json,
    notes_block,
    weekly_plan_grid,
)
from mcp_synology.modules.storage.helpers import (
    STORAGE_API,
    Sections,
    epoch_note,
    value_text,
    when,
    yes_no,
)
from mcp_synology.modules.storage.overview import task_list

if TYPE_CHECKING:
    from mcp_synology.core.client import DsmClient

OPERATION = "Get storage schedules"
_GLYPHS = {"1": "#", "0": "."}
_LEGEND = "Legend: # = may run   . = doesn't run"
_STYLES = {"quick": "quick", "extend": "extended"}
SOME_MAY_HAVE_FINISHED = (
    "a disk listed may have finished already: get_storage_overview or list_disks shows which "
    "are still testing"
)
_RUN_OPTIONS = {"run_all_time": "any time", "run_setting_time": "only in the hours below"}


def _grid(plan: object, option: object) -> str:
    if option == "run_all_time" or not isinstance(plan, str):
        return ""
    return "\n".join(
        "    " + line for line in weekly_plan_grid(plan, _GLYPHS, _LEGEND).splitlines()
    )


def scrubbing_block(plan: Any, tasks: Any = None) -> str:
    sched = (plan or {}).get("schedule") if isinstance(plan, dict) else None
    if not isinstance(sched, dict):
        return ""
    option = sched.get("run_time_option")
    # A scrub paused in Storage Manager: DSM's schedule still says it's running
    # (`sche_is_running`), and its `next_start_time` is the paused run's (#992). The scrub
    # task's own status says paused, so that wins.
    paused = any(t.get("status") == "paused" for t in task_list(tasks, "data_scrubbing"))
    pairs = [
        ("On", yes_no(sched.get("schedule_enabled"))),
        ("Every", f"{sched.get('interval')} months" if sched.get("interval") else "—"),
        ("Pools, in order", ", ".join(map(str, sched.get("sche_pool_order") or [])) or "—"),
        # Paused, DSM's next start is the paused run's, already past (the real NAS, #992).
        ("Paused run's start" if paused else "Next run", when(sched.get("next_start_time"))),
        ("First run", when(sched.get("start_time"))),
        ("Running now", "no, paused" if paused else yes_no(sched.get("sche_is_running"))),
        ("Runs", _RUN_OPTIONS.get(str(option), str(option))),
    ]
    pairs.extend(
        (k, value_text(v))
        for k, v in sched.items()
        if k
        not in (
            "schedule_enabled",
            "interval",
            "sche_pool_order",
            "next_start_time",
            "sche_is_running",
            "run_time_option",
            "schedule_plan",
            "start_time",
        )
    )
    text = format_key_value(pairs, title="Data scrubbing")
    grid = _grid(sched.get("schedule_plan"), option)
    return text + ("\n" + grid if grid else "")


def smart_block(scheduler: Any, tasks: Any) -> str:
    rows: list[tuple[str, str]] = []
    for item in dicts(scheduler.get("items") if isinstance(scheduler, dict) else None):
        # JSON inside DSM's JSON, parsed and escaped as a reply is (#604).
        args = nested_json(item.get("app_args"))
        if not isinstance(args, dict):
            args = {}
        style = _STYLES.get(str(args.get("test_style")), "?")
        disks = args.get("selected_disks") or []
        target = (
            "all disks" if args.get("test_range") == "all" else ", ".join(map(str, disks)) or "—"
        )
        rows.append(
            (
                str(item.get("task_name")),
                f"{style} test of {target}, {'on' if item.get('enabled') else 'off'}, next "
                f"{item.get('next_trigger_time') or '—'} (NAS time)",
            )
        )
    started = [t for t in task_list(tasks, "smart") if t.get("status") == "running"]
    # The task's targets: some disks may have finished already (list_disks shows which
    # are still testing).
    targets = [", ".join(map(str, t.get("target") or [])) for t in started]
    running = [
        f"{_STYLES.get(str(t.get('test_style')), t.get('test_style'))} test, started on "
        f"{shown or '—'}"
        for t, shown in zip(started, targets, strict=True)
    ]
    if running:
        # Once for the row, after the last task, when it lists a disk: without it the row
        # read as "these disks are testing" (#860, a live-test tester did).
        listed = any(targets)
        note = f" ({SOME_MAY_HAVE_FINISHED})" if listed else ""
        rows.append(("Running now", "; ".join(running) + note))
    if not rows:
        rows.append(("Tasks", "none"))
    return format_key_value(rows, title="S.M.A.R.T. tests")


def window_block(title: str, plan: object, option: object, extra: dict[str, Any]) -> str:
    pairs = [("Runs", _RUN_OPTIONS.get(str(option), str(option) if option else "—"))]
    pairs.extend((k, value_text(v)) for k, v in extra.items())
    grid = _grid(plan, option or "run_setting_time")
    return format_key_value(pairs, title=title) + ("\n" + grid if grid else "")


async def get_storage_schedules(client: DsmClient) -> str:
    optional = Sections(OPERATION)
    scrub = await optional.get(client, "Data scrubbing", STORAGE_API, "get_schedule_plan")
    reclaim = await optional.get(
        client, "Space reclamation", STORAGE_API, "get_space_reclaim_schedule"
    )
    tasks = await optional.get(client, "Storage tasks", STORAGE_API, "get_sche_task_list")
    scheduler = await optional.get(
        client, "S.M.A.R.T. tests", "SYNO.Storage.CGI.Smart.Scheduler", "list"
    )
    dedupe = await optional.get(
        client, "Deduplication", "SYNO.Storage.CGI.BtrfsDedupe", "get_schedule_plan"
    )

    blocks = [b for b in (scrubbing_block(scrub, tasks), smart_block(scheduler, tasks)) if b]
    if isinstance(reclaim, dict):
        blocks.append(
            window_block(
                "Space reclamation",
                reclaim.get("schedule_table"),
                reclaim.get("run_time_option"),
                {
                    k: v
                    for k, v in reclaim.items()
                    if k not in ("schedule_table", "run_time_option")
                },
            )
        )
    if isinstance(dedupe, dict):
        blocks.append(
            window_block(
                "Btrfs deduplication",
                dedupe.get("schedule_plan"),
                "run_setting_time",
                {k: v for k, v in dedupe.items() if k != "schedule_plan"},
            )
        )
    trim = task_list(tasks, "ssd_trim") if isinstance(tasks, dict) else None
    if trim is not None:
        blocks.append(
            format_key_value(
                [("Tasks", "; ".join(value_text(t) for t in trim) or "none")], title="SSD TRIM"
            )
        )
    if not blocks:
        blocks.append("No storage schedules could be read.")
    blocks.append("Snapshot schedules are per shared folder: use list_snapshots.")
    text = "\n\n".join(blocks)
    return text + epoch_note(text) + notes_block(optional.notes)
