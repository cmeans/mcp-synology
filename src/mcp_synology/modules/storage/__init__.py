"""Storage module: MODULE_INFO, register().

Phase 1 is 11 READ tools over Storage Manager: pools, volumes, disks and S.M.A.R.T.,
SSD caches, schedules, settings, external storage and share snapshots; phase 2 adds WRITE
tools, so far for share snapshots (docs/specs/storage-module-spec.md). Every API is
administrator-only.
"""

from typing import TYPE_CHECKING

from mcp.types import ToolAnnotations

from mcp_synology.modules import (
    ApiRequirement,
    ModuleInfo,
    PermissionTier,
    ToolInfo,
)
from mcp_synology.modules.registrar import ToolRegistrar
from mcp_synology.modules.storage import instructions

if TYPE_CHECKING:
    from mcp_synology.modules import RegisterContext

# Clients may auto-approve tools that don't claim destructiveHint. A deleted snapshot is gone,
# and a schedule's previous days and times are replaced. share_snapshot only adds a snapshot or
# changes its description or lock, which the same tool changes back.
_ANNO_DESTRUCTIVE = ToolAnnotations(read_only_hint=False, destructive_hint=True)
_ANNO_DESTRUCTIVE_IDEMPOTENT = ToolAnnotations(
    read_only_hint=False, destructive_hint=True, idempotent_hint=True
)
_ANNO_WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=False)

MODULE_INFO = ModuleInfo(
    name="storage",
    description=(
        "Storage pools, volumes, disks and their health, SSD cache, external storage, snapshots"
    ),
    needs="a DSM administrator account",
    instructions=instructions.section,
    required_apis=[
        ApiRequirement(api_name="SYNO.Storage.CGI.Storage", min_version=1),
        ApiRequirement(api_name="SYNO.Storage.CGI.Smart", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.Core.Storage.Disk", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.Storage.CGI.Volume", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.Storage.CGI.Pool", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.Storage.CGI.Smart.Scheduler", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.Storage.CGI.Spare", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.Storage.CGI.Spare.Conf", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.Storage.CGI.HddMan", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.Storage.CGI.Flashcache", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.Storage.CGI.BtrfsDedupe", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.Storage.CGI.Check", min_version=1, optional=True),
        ApiRequirement(
            api_name="SYNO.Core.ExternalDevice.Storage.USB", min_version=1, optional=True
        ),
        ApiRequirement(
            api_name="SYNO.Core.ExternalDevice.Storage.eSATA", min_version=1, optional=True
        ),
        ApiRequirement(
            api_name="SYNO.Core.ExternalDevice.Storage.EUnit", min_version=1, optional=True
        ),
        ApiRequirement(
            api_name="SYNO.Core.ExternalDevice.Storage.Setting", min_version=1, optional=True
        ),
        ApiRequirement(api_name="SYNO.Core.Share", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.Core.Share.Snapshot", min_version=2, optional=True),
        ApiRequirement(api_name="SYNO.Core.Package", min_version=2, optional=True),
        ApiRequirement(api_name="SYNO.Core.System.SystemHealth", min_version=1, optional=True),
    ],
    tools=[
        ToolInfo(
            name="get_storage_overview",
            description=(
                "Get the overall health of the NAS's storage: DSM's own status summary, every "
                "storage pool, volume, disk and SSD cache with its status in one line each, "
                "anything that needs attention (a degraded pool, a failing or incompatible disk, "
                "a nearly full volume) and storage tasks that are running or scheduled next (data "
                "scrubbing, S.M.A.R.T. tests, RAID rebuilds). Needs a DSM administrator account. "
                "Start here for any question about disks, RAID or free space; for one object's "
                "details use get_disk, get_volume or list_storage_pools."
            ),
            permission_tier=PermissionTier.READ,
        ),
        ToolInfo(
            name="list_storage_pools",
            description=(
                "List the NAS's storage pools: RAID type, member disks and their state, size and "
                "use, status, any repair, rebuild or expansion in progress with its percentage, "
                "and data scrubbing (state, last and next run). Also lists hot spares (which "
                "pools each protects), disks that could become spares, whether a spare replaces a "
                "failed disk automatically, and pools that are missing or detected but not "
                "assembled. Needs a DSM administrator account."
            ),
            permission_tier=PermissionTier.READ,
        ),
        ToolInfo(
            name="list_volumes",
            description=(
                "List the NAS's volumes: path (/volume1), file system, size, used and free space "
                "with the percentage used, status and what DSM says about it (for example almost "
                "full), the storage pool it's on, encryption and lock state (DSM 7.2.2 and "
                "later), and data scrubbing state. Needs a DSM administrator account. For a "
                "volume's space by category (shared folders, snapshots, iSCSI LUNs), TRIM and "
                "deduplication, use get_volume."
            ),
            permission_tier=PermissionTier.READ,
        ),
        ToolInfo(
            name="list_disks",
            description=(
                "List the NAS's disks: bay, model, vendor, serial number, firmware, size, type "
                "(HDD or SSD, SATA, SAS, M.2), temperature, status, S.M.A.R.T. status, bad-sector "
                "count, remaining life for SSDs, and what each is used for (which pool, hot "
                "spare, SSD cache, or not in use). Shows a running S.M.A.R.T. or other disk test "
                "with its progress. Needs a DSM administrator account. For one disk's S.M.A.R.T. "
                "attributes, test history and health trend, use get_disk."
            ),
            permission_tier=PermissionTier.READ,
        ),
        ToolInfo(
            name="list_ssd_caches",
            description=(
                "List the NAS's SSD caches: which volume each speeds up, read-only or read-write, "
                "RAID type and SSDs, size, read and write hit rates, status, whether metadata is "
                "pinned, and the SSD cache advisor's recent recommendations (suggested cache "
                "size). Needs a DSM administrator account."
            ),
            permission_tier=PermissionTier.READ,
        ),
        ToolInfo(
            name="get_storage_schedules",
            description=(
                "Get every scheduled storage task: data scrubbing (on or off, interval, which "
                "pools, next run), S.M.A.R.T. test tasks (quick or extended, which disks, "
                "enabled, next run), space reclamation and Btrfs deduplication windows, and SSD "
                "TRIM, with what's running now. Needs a DSM administrator account. Snapshot "
                "schedules are per shared folder: use list_snapshots."
            ),
            permission_tier=PermissionTier.READ,
        ),
        ToolInfo(
            name="get_storage_settings",
            description=(
                "Get the NAS's storage settings: RAID resync speed, fast repair, automatic data "
                "scrubbing and repair, disk health warning thresholds (bad sectors, SSD remaining "
                "life, months of life left), health reports, automatic hot-spare replacement, the "
                "drive compatibility database's version, and external-storage settings. Needs a "
                "DSM administrator account."
            ),
            permission_tier=PermissionTier.READ,
        ),
        ToolInfo(
            name="list_external_storage",
            description=(
                "List storage attached to the NAS from outside: USB and eSATA drives (name, size, "
                "file system, partitions, shared folder) and expansion units (model, status, "
                "disks). Needs a DSM administrator account."
            ),
            permission_tier=PermissionTier.READ,
        ),
        ToolInfo(
            name="get_volume",
            description=(
                "Get everything about one volume: what list_volumes shows plus its space by "
                "category (shared folders, snapshots, iSCSI LUNs, other), SSD TRIM support and "
                "schedule, Btrfs deduplication (supported, last run and savings), space "
                "reclamation state, the SSD cache attached to it, and every other field DSM "
                "reports. Needs a DSM administrator account."
            ),
            permission_tier=PermissionTier.READ,
        ),
        ToolInfo(
            name="get_disk",
            description=(
                "Get one disk's full health: everything list_disks shows, every S.M.A.R.T. "
                "attribute (current, worst, threshold, raw value, status), the last quick and "
                "extended S.M.A.R.T. test results, recent test history, the 12-month trend of bad "
                "sectors, retries and SSD remaining life, any S.M.A.R.T. warnings, and its "
                "write-cache setting. Needs a DSM administrator account."
            ),
            permission_tier=PermissionTier.READ,
        ),
        ToolInfo(
            name="list_snapshots",
            description=(
                "List a shared folder's snapshots (time taken, description, locked, immutable on "
                "DSM 7.2.2 and later, scheduled or manual) and its snapshot schedule. Without a "
                "shared folder, lists every shared folder's snapshot count and whether a schedule "
                "is on. Needs a DSM administrator account and the Snapshot Replication package."
            ),
            permission_tier=PermissionTier.READ,
        ),
        ToolInfo(
            name="share_snapshot",
            description=(
                "Take a snapshot of a shared folder now (action `create`), or change one's "
                "description or lock (action `edit`). A locked snapshot is kept when DSM's "
                "retention policy removes old ones, but it can still be deleted by hand; it's "
                "not immutable. Replies with the snapshot as DSM then lists it. Needs a DSM "
                "administrator account and the Snapshot Replication package."
            ),
            permission_tier=PermissionTier.WRITE,
            annotations=_ANNO_WRITE,
        ),
        ToolInfo(
            name="delete_snapshots",
            description=(
                "Delete snapshots of a shared folder by name, as list_snapshots shows them. A "
                "deleted snapshot can't be brought back. Refuses the whole call, deleting "
                "nothing, if a name isn't one of the folder's snapshots, or if one is locked "
                "and `include_locked` isn't true. Replies with what was deleted and anything "
                "still there. Needs a DSM administrator account and the Snapshot Replication "
                "package."
            ),
            permission_tier=PermissionTier.WRITE,
            annotations=_ANNO_DESTRUCTIVE,
        ),
        ToolInfo(
            name="set_snapshot_schedule",
            description=(
                "Turn a shared folder's snapshot schedule on or off, or change when it runs: "
                "the days, the first snapshot's time on the NAS's clock, and a repeat through "
                "the day. Only what's passed changes; list_snapshots shows the current "
                "schedule. Turning it off takes no other change: DSM keeps its days and times, "
                "and turning it on again brings them back. Replies "
                "with the schedule as DSM then has it. Needs a DSM administrator account; "
                "turning a schedule on is refused unless Snapshot Replication and SAN Manager "
                "are running: without them, DSM would store it but take no snapshots."
            ),
            permission_tier=PermissionTier.WRITE,
            annotations=_ANNO_DESTRUCTIVE_IDEMPOTENT,
        ),
    ],
    discovery_tools=("get_storage_overview",),
)


def register(ctx: "RegisterContext") -> None:
    """Register the storage tools allowed for this connection."""
    from mcp_synology.modules.storage.runtime import StorageRuntime
    from mcp_synology.modules.storage.tools import reads, snapshots

    rt = StorageRuntime(ctx)
    registrar = ToolRegistrar(ctx, MODULE_INFO)
    reads.register(rt, registrar)
    snapshots.register(rt, registrar)
    registrar.serve()
