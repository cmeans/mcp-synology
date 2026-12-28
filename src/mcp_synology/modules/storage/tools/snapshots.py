"""Storage's WRITE tools: a shared folder's snapshots and their schedule (#1024)."""

from typing import TYPE_CHECKING, Annotated, Literal

from pydantic import Field

from mcp_synology.modules.params import WholeCount
from mcp_synology.modules.storage.snapshot_writes import (
    DAYS,
    MAX_DELETE,
    REPEATS,
    delete_snapshots,
    set_snapshot_schedule,
    share_snapshot,
)

if TYPE_CHECKING:
    from mcp_synology.modules.registrar import ToolRegistrar
    from mcp_synology.modules.storage.runtime import StorageRuntime

_SHARE = "The shared folder's name (`media`, not a path), as list_snapshots shows it."
_NAME = "a snapshot's name as list_snapshots shows it (`GMT+00-2026.10.28-15.04.00`)"


def register(rt: "StorageRuntime", registrar: "ToolRegistrar") -> None:
    @registrar.tool("share_snapshot")
    async def tool_share_snapshot(
        action: Annotated[
            Literal["create", "edit"],
            Field(description="`create` takes a snapshot now; `edit` changes one."),
        ],
        share: Annotated[str, Field(description=_SHARE)],
        snapshot: Annotated[
            str | None,
            Field(description=f"For `edit`: {_NAME}. Not for `create`."),
        ] = None,
        description: Annotated[
            str | None,
            Field(
                description=(
                    "The snapshot's description, on one line. For `edit`, leave it out to keep "
                    "the current one."
                )
            ),
        ] = None,
        lock: Annotated[
            bool | None,
            Field(
                description=(
                    "Lock the snapshot so DSM's retention policy never removes it. `create` "
                    "leaves it unlocked unless this is true; for `edit`, leave it out to keep "
                    "the lock as it is, and pass false only when the user asks to unlock it."
                )
            ),
        ] = None,
    ) -> str:
        client = await rt.client()
        return await share_snapshot(client, action, share, snapshot, description, lock)

    @registrar.tool("delete_snapshots")
    async def tool_delete_snapshots(
        share: Annotated[str, Field(description=_SHARE)],
        snapshots: Annotated[
            list[str],
            Field(description=f"The snapshots to delete (1 to {MAX_DELETE}): each {_NAME}."),
        ],
        include_locked: Annotated[
            bool,
            Field(
                description=(
                    "Delete locked snapshots too. Without it, a locked one in the list refuses "
                    "the whole call, so nothing is deleted. Pass it only once the user has said "
                    "to delete the locked ones."
                )
            ),
        ] = False,
    ) -> str:
        client = await rt.client()
        return await delete_snapshots(client, share, snapshots, include_locked)

    @registrar.tool("set_snapshot_schedule")
    async def tool_set_snapshot_schedule(
        share: Annotated[str, Field(description=_SHARE)],
        enabled: Annotated[
            bool,
            Field(
                description=(
                    "Whether the schedule takes snapshots (true) or is off. Turning it off "
                    "takes none of the other parameters."
                )
            ),
        ],
        days: Annotated[
            list[str] | None,
            Field(
                description=(
                    f"The days it runs, each {', '.join(DAYS)} or its full name. Leave it out "
                    "to keep the current days."
                )
            ),
        ] = None,
        start_time: Annotated[
            str | None,
            Field(
                description=(
                    "The first snapshot's time each day, `HH:MM` on the NAS's own clock (24 "
                    "hours, no zone). Leave it out to keep the current time."
                )
            ),
        ] = None,
        repeat: Annotated[
            str | None,
            Field(
                description=(
                    f"Take another snapshot every interval after the first: {', '.join(REPEATS)}"
                    " (none is once a day). Leave it out to keep the current one."
                )
            ),
        ] = None,
        until_hour: Annotated[
            WholeCount | None,
            Field(
                description=(
                    "With a repeat, the hour of the day's last snapshot (from the start hour "
                    "to 23). Leave it out to keep the current one (23 when a repeat is first set)."
                )
            ),
        ] = None,
    ) -> str:
        client = await rt.client()
        return await set_snapshot_schedule(
            client, share, enabled, days, start_time, repeat, until_hour, rt.schedule_locks
        )
