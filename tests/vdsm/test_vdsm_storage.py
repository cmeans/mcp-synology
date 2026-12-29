"""The Storage module (#49) on virtual-dsm, every DSM version.

vdsm has no disks and no storage pools, only one basic volume, so these cover what it
does have: the overview, volumes, schedules, settings, external storage, snapshots (bake
v8 installs Replication Service; v10 adds Snapshot Replication), the empty disk and pool
paths, unknown IDs, and the non-admin refusal. Disk, S.M.A.R.T., RAID and SSD-cache
replies are tested against the real NAS's capture in ``tests/modules/storage/``.

Run with: uv run pytest -m vdsm -v tests/vdsm/test_vdsm_storage.py --dsm-version 7.2.2
"""

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING, Any

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from mcp_synology.modules.storage.caches import list_ssd_caches
from mcp_synology.modules.storage.disks import get_disk, list_disks
from mcp_synology.modules.storage.external import list_external_storage
from mcp_synology.modules.storage.overview import get_storage_overview
from mcp_synology.modules.storage.pools import list_storage_pools
from mcp_synology.modules.storage.schedules import get_storage_schedules
from mcp_synology.modules.storage.settings import get_storage_settings
from mcp_synology.modules.storage.snapshot_writes import (
    delete_snapshots,
    set_snapshot_schedule,
    share_snapshot,
)
from mcp_synology.modules.storage.snapshots import list_snapshots
from mcp_synology.modules.storage.volumes import get_volume, list_volumes
from tests.vdsm.conftest import _ssh
from tests.vdsm.golden_image import load_golden_meta

if TYPE_CHECKING:
    from tests.personas import ReauthSpy
    from tests.vdsm.container import VirtualDsmContainer

pytestmark = pytest.mark.vdsm

SIMPLE = [
    get_storage_overview, list_storage_pools, list_volumes, list_disks, list_ssd_caches,
    get_storage_schedules, get_storage_settings, list_external_storage,
]  # fmt: skip


def flat(text: str) -> str:
    return " ".join(text.split())


def _error(exc: pytest.ExceptionInfo[ToolError]) -> dict[str, Any]:
    error: dict[str, Any] = json.loads(str(exc.value))["error"]
    return error


async def test_overview(admin_client: Any) -> None:
    text = await get_storage_overview(admin_client[0])
    assert text.startswith("Storage Overview — ")
    assert "VirtualDSM" in text
    assert "none (Virtual DSM has no physical disks)" in text
    assert "Volume 1 (/volume1)   Btrfs" in text
    assert "Not shown:" not in text, text


async def test_no_pools_disks_or_caches(admin_client: Any) -> None:
    client = admin_client[0]
    assert (await list_storage_pools(client)).startswith("No storage pools.")
    assert await list_disks(client) == "No disks reported. Virtual DSM has no physical disks."
    assert (await list_ssd_caches(client)).startswith("No SSD caches.")


async def test_volumes(admin_client: Any) -> None:
    client = admin_client[0]
    listed = await list_volumes(client)
    assert "Volume 1 (/volume1)" in listed
    detail = await get_volume(client, "volume1")
    assert "Space by category" in detail
    assert "Space reclamation" in detail
    with pytest.raises(ToolError) as exc:
        await get_volume(client, "/volume9")
    assert _error(exc)["code"] == "not_found"
    assert _error(exc)["valid"] == ["/volume1"]


async def test_schedules_settings_and_external(admin_client: Any) -> None:
    client = admin_client[0]
    schedules = await get_storage_schedules(client)
    assert "Data scrubbing" in schedules
    assert "S.M.A.R.T. tests" in schedules
    settings = await get_storage_settings(client)
    assert "RAID resync speed" in settings
    assert "Disk health" in settings
    external = await list_external_storage(client)
    assert "USB drives\n  none" in external
    assert "Expansion units\n  none" in external


async def test_unknown_disk(admin_client: Any) -> None:
    with pytest.raises(ToolError) as exc:
        await get_disk(admin_client[0], "sda")
    assert _error(exc)["code"] == "not_found"
    assert _error(exc)["valid"] == []


async def test_snapshots(admin_client: Any) -> None:
    """A snapshot taken on writable shows up in list_snapshots (which pins list v2)."""
    client = admin_client[0]
    taken = await client.request(
        "SYNO.Core.Share.Snapshot",
        "create",
        version=1,
        params={"name": '"writable"', "snapinfo": '{"desc": "storage tool check", "lock": false}'},
    )
    try:
        one = await list_snapshots(client, "writable")
        assert taken in one
        assert "storage tool check" in one
        assert "manual" in one
        counts = await list_snapshots(client)
        row = next(line for line in counts.splitlines() if line.strip().startswith("writable"))
        assert row.split()[2] == "1", counts
    finally:
        # Never leave a snapshot on writable for later tests to count.
        await client.request(
            "SYNO.Core.Share.Snapshot",
            "delete",
            version=1,
            params={"name": '"writable"', "snapshots": f'["{taken}"]'},
        )
    with pytest.raises(ToolError) as exc:
        await list_snapshots(client, "no-such-share")
    assert _error(exc)["code"] == "not_found"


async def test_snapshot_writes(admin_client: Any) -> None:
    """#1024: take, edit and delete a snapshot of writable through the tools."""
    client = admin_client[0]
    await asyncio.sleep(1.1)  # two creates in one second: the second answers 3300
    taken = await share_snapshot(client, "create", "writable", description="write check")
    name = next(line.split(":", 1)[1].strip() for line in taken.splitlines() if "Name" in line)
    try:
        assert "write check" in taken and "Locked" in taken and "yes" not in taken, taken
        locked = await share_snapshot(client, "edit", "writable", snapshot=name, lock=True)
        assert "write check" in locked and "yes" in locked, locked  # set merges: desc kept
        with pytest.raises(ToolError) as exc:
            await delete_snapshots(client, "writable", [name])
        assert _error(exc)["param"] == "include_locked"
        assert name in await list_snapshots(client, "writable")
        gone = await delete_snapshots(client, "writable", [name], include_locked=True)
        assert "Deleted 1 snapshot" in gone and "Still there" not in gone, gone
    finally:
        await client.request(
            "SYNO.Core.Share.Snapshot",
            "delete",
            version=1,
            params={"name": '"writable"', "snapshots": json.dumps([name])},
        )
    assert name not in await list_snapshots(client, "writable")


async def test_snapshot_schedule_edits_one_task(admin_client: Any) -> None:
    """#1024: set_schedule with task_id -1 adds a task each time; the tool sends get_schedule's
    task_id, so a second change edits the same task."""
    client = admin_client[0]
    params = {"name": '"writable"'}

    async def task_id() -> int:
        reply = await client.request(
            "SYNO.Core.Share.Snapshot", "get_schedule", version=1, params=params
        )
        return int(reply["task_id"])

    on = await set_snapshot_schedule(
        client, "writable", True, days=["mon", "fri"], start_time="03:15"
    )
    first = await task_id()
    assert first != -1, on
    assert "hour: 3" in flat(on) and "min: 15" in flat(on) and "week_name: 1,5" in flat(on), on
    off = await set_snapshot_schedule(client, "writable", False)
    assert await task_id() == first
    assert "off" in off.lower(), off


_DAYS = ("sun", "mon", "tue", "wed", "thu", "fri", "sat")


async def test_snapshot_schedule_takes_a_snapshot(
    admin_client: Any, vdsm_container: VirtualDsmContainer, dsm_version: str
) -> None:
    """#1033: with Snapshot Replication and SAN Manager running (bake v10), a schedule set
    with the tool takes its snapshot at the minute set, on the NAS's own clock."""
    client = admin_client[0]
    reply = await client.request(
        "SYNO.Core.Package", "list", version=2, params={"additional": '["status"]'}
    )
    names = {p.get("id"): p.get("name") for p in reply["packages"]}
    # The names the tool's refusal uses for them.
    assert names.get("SnapshotReplication") == "Snapshot Replication", names
    assert names.get("ScsiTarget") == "SAN Manager", names

    password = str(load_golden_meta(dsm_version).get("admin_password", ""))
    rc, out = _ssh(vdsm_container, password, "date '+%w %H %M %S'", 30, sudo=False)
    assert rc == 0, out
    weekday, hour, minute, second = map(int, out.strip().splitlines()[-1].split())
    start = hour * 60 + minute + (3 if second > 40 else 2)  # never a minute already begun
    day = _DAYS[(weekday + start // 1440) % 7]
    start %= 1440

    params = {
        "name": '"writable"',
        "additional": '["schedule_snapshot"]',
        "offset": 0,
        "limit": -1,
    }

    async def snapshots() -> list[dict[str, Any]]:
        listed = await client.request("SYNO.Core.Share.Snapshot", "list", version=2, params=params)
        return list(listed["snapshots"])

    before = {s["time"] for s in await snapshots()}
    try:
        on = await set_snapshot_schedule(
            client, "writable", True, days=[day], start_time=f"{start // 60:02d}:{start % 60:02d}"
        )
        taken: list[dict[str, Any]] = []
        for _ in range(36):  # DSM's scheduler, up to 6 minutes after the call
            await asyncio.sleep(10)
            taken = [s for s in await snapshots() if s["time"] not in before]
            if taken:
                break
        assert taken, on
        assert all(s.get("schedule_snapshot") for s in taken), taken
    finally:
        await set_snapshot_schedule(client, "writable", False)
        # Never leave a snapshot on writable for later tests to count.
        new = [s["time"] for s in await snapshots() if s["time"] not in before]
        if new:
            await client.request(
                "SYNO.Core.Share.Snapshot",
                "delete",
                version=1,
                params={"name": '"writable"', "snapshots": json.dumps(new)},
            )


# get_volume and get_disk read load_info before resolving their ID, so any ID gets the 105.
ALL_TOOLS = [
    *((t, {}) for t in SIMPLE),
    (list_snapshots, {}),
    (get_volume, {"volume": "/volume1"}),
    (get_disk, {"disk": "sda"}),
    (share_snapshot, {"action": "create", "share": "writable"}),
    (delete_snapshots, {"share": "writable", "snapshots": ["GMT+00-2026.10.28-15.04.00"]}),
    (set_snapshot_schedule, {"share": "writable", "enabled": False}),
]


@pytest.mark.parametrize(("tool", "kwargs"), ALL_TOOLS, ids=lambda t: getattr(t, "__name__", ""))
async def test_non_admin_is_refused(
    tool: Any, kwargs: dict[str, str], nas_client: Any, reauth_spy: ReauthSpy
) -> None:
    with pytest.raises(ToolError) as exc:
        await tool(nas_client[0], **kwargs)
    error = _error(exc)
    assert error["code"] == "permission_denied", error
    assert "administrator" in error["message"]
    reauth_spy.assert_105_never_reauthed()
