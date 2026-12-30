"""What the bake puts in every golden image, checked on the restored image.

The bake's own read-backs cover only bake time; these run on the image a test session
actually restores. Photos' bake checks are in ``test_vdsm_photos_bake.py``.

Run: ``uv run pytest tests/vdsm -m vdsm --dsm-version 7.2.2 -k vdsm_bake``
"""

from __future__ import annotations

from typing import Any

import pytest

from tests.vdsm.config import (
    CONTAINER_PACKAGES,
    CONTAINER_TEST_IMAGE,
    DSM_TIMEZONES,
    DSM_VERSIONS,
)
from tests.vdsm.golden_image import load_golden_meta

pytestmark = pytest.mark.vdsm


async def test_nas_timezone_is_the_baked_one(admin_client: Any, dsm_version: str) -> None:
    """Each golden image runs in its own zone (DSM_TIMEZONES), whatever the bake host's (#342)."""
    ntp = await admin_client[0].request("SYNO.Core.Region.NTP", "get", version=1)
    assert ntp["timezone"] == DSM_TIMEZONES[dsm_version]
    assert load_golden_meta(dsm_version).get("timezone") == DSM_TIMEZONES[dsm_version]


async def test_nas_runs_the_baked_dsm_update(admin_client: Any, dsm_version: str) -> None:
    """Bake v9 installs the version's latest DSM update (DsmVersionInfo.update) and reboots:
    the restored image reports that build and update, as the meta records."""
    info = DSM_VERSIONS[dsm_version]
    system = await admin_client[0].request("SYNO.Core.System", "info", version=1)
    firmware = system["firmware_ver"]
    assert f"-{info.build} Update {info.update}" in firmware, firmware
    assert firmware.endswith(f"Update {info.update}"), firmware
    meta = load_golden_meta(dsm_version)
    assert (meta.get("dsm_build"), meta.get("dsm_update")) == (info.build, info.update)
    assert meta.get("firmware_ver") == firmware


async def test_replication_service_is_installed(admin_client: Any, dsm_version: str) -> None:
    """Bake v8 installs Replication Service (#49): a share snapshot can be taken, and
    `Share.Snapshot list` v2 shows it while v1 doesn't (captured on all four versions while
    writing the Storage spec; the module will pin v2)."""
    assert "ReplicationService" in load_golden_meta(dsm_version).get("dsm_packages", [])
    client = admin_client[0]
    assert "SYNO.Btrfs.Replica.Core" in client.apis
    taken = await client.request(
        "SYNO.Core.Share.Snapshot",
        "create",
        version=1,
        params={"name": '"writable"', "snapinfo": '{"desc": "bake check", "lock": false}'},
    )
    additional = '["desc", "lock", "schedule_snapshot"]'
    listed = {}
    try:
        for version in (1, 2):
            listed[version] = await client.request(
                "SYNO.Core.Share.Snapshot",
                "list",
                version=version,
                params={"name": '"writable"', "additional": additional, "offset": 0, "limit": -1},
            )
        assert taken in [s["time"] for s in listed[2]["snapshots"]]
        assert listed[1]["total"] == 0, listed[1]
    finally:
        # Never leave a snapshot on writable for later tests to count.
        await client.request(
            "SYNO.Core.Share.Snapshot",
            "delete",
            version=1,
            params={"name": '"writable"', "snapshots": f'["{taken}"]'},
        )


async def test_snapshot_replication_package_is_running(admin_client: Any, dsm_version: str) -> None:
    """Bake v10 adds Snapshot Replication itself (`SnapshotReplication`), which a share's
    snapshot schedule needs to take snapshots (#1033)."""
    assert "SnapshotReplication" in load_golden_meta(dsm_version).get("dsm_packages", [])
    reply = await admin_client[0].request(
        "SYNO.Core.Package", "list", version=2, params={"additional": '["status"]'}
    )
    status = {p.get("id"): p.get("additional", {}).get("status") for p in reply["packages"]}
    assert status.get("SnapshotReplication") == "running", status
    assert status.get("ReplicationService") == "running", status


async def test_container_package_is_running_with_its_image(
    admin_client: Any, dsm_version: str, container_apis: None
) -> None:
    """Bake v11 installs Docker (7.1) or Container Manager (#268) with one image in it."""
    package = CONTAINER_PACKAGES[dsm_version]
    assert package in load_golden_meta(dsm_version).get("dsm_packages", [])
    client = admin_client[0]
    reply = await client.request(
        "SYNO.Core.Package", "list", version=2, params={"additional": '["status"]'}
    )
    status = {p.get("id"): p.get("additional", {}).get("status") for p in reply["packages"]}
    assert status.get(package) == "running", status
    images = await client.request(
        "SYNO.Docker.Image",
        "list",
        version=1,
        params={"limit": -1, "offset": 0, "show_dsm": "false"},
    )
    names = [f"{i['repository']}:{tag}" for i in images["images"] for tag in i["tags"] or []]
    assert names == [CONTAINER_TEST_IMAGE], images
