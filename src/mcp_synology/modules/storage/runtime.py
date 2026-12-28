"""What Storage's tools share on one server: one lock per shared folder's schedule (#1024)."""

from __future__ import annotations

import asyncio
import weakref
from typing import TYPE_CHECKING

from mcp_synology.modules.runtime import ModuleRuntime

if TYPE_CHECKING:
    from mcp_synology.modules import RegisterContext


class ShareLocks:
    """One lock per shared folder while anyone holds it, so the map doesn't grow with every
    folder used, as the client's ``destination_lock``. Within this process only: a second
    server process can still race."""

    def __init__(self) -> None:
        self._locks: weakref.WeakValueDictionary[str, asyncio.Lock] = weakref.WeakValueDictionary()

    def lock(self, share: str) -> asyncio.Lock:
        """``share`` is DSM's own spelling of the name (``find_share``)."""
        lock = self._locks.get(share)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[share] = lock
        return lock


class StorageRuntime(ModuleRuntime[None]):
    def __init__(self, ctx: RegisterContext) -> None:
        super().__init__(ctx, None)
        # set_snapshot_schedule's read of task_id, its set and its read-back: two calls at once
        # would both send task_id -1, and DSM would make two tasks (QA r1 on #1034).
        self.schedule_locks = ShareLocks()
