"""What File Station's tools share on one server: waits, caches and handed-off tasks (#910)."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING

from mcp_synology.core.local_paths import allowed_local_roots
from mcp_synology.modules.filestation import tasks
from mcp_synology.modules.runtime import ModuleRuntime

if TYPE_CHECKING:
    from mcp_synology.core.client import DsmClient
    from mcp_synology.modules import RegisterContext
    from mcp_synology.modules.filestation import FileStationSettings

logger = logging.getLogger(__name__)


class FileStationRuntime(ModuleRuntime["FileStationSettings"]):
    def __init__(self, ctx: RegisterContext, settings: FileStationSettings) -> None:
        # Expand ~ in local paths; NAS paths pass through unchanged
        self.default_download_dir = (
            str(Path(settings.default_download_dir).expanduser())
            if settings.default_download_dir
            else None
        )
        super().__init__(
            ctx,
            settings,
            local_roots=allowed_local_roots(
                settings.allowed_local_paths,
                self.default_download_dir,
                shared_paths=ctx.allowed_local_paths,
                module="filestation",
            ),
        )
        self.display_name = ctx.display_name

        self.search_timeout = float(settings.search_timeout or settings.async_timeout)
        # Delete/copy/move/restore wait this long, then hand the task off to run on (#245).
        # 30 s unless set; capped at 10 minutes, below known client timeouts (a client's
        # timeout arrives as a cancel, which stops the task). async_timeout doesn't apply.
        self.delete_wait = min(float(settings.delete_timeout or 30), 600.0)
        self.copy_move_wait = min(float(settings.copy_move_timeout or 30), 600.0)
        self.dir_size_timeout = float(settings.dir_size_timeout or settings.async_timeout)
        self.upload_timeout = float(settings.upload_timeout or 300)
        self.download_timeout = float(settings.download_timeout or 300)

        # Whether each share's recycle bin is on. Filled by `ensure_recycle_status` the first
        # time a share is asked about, and cleared on session re-auth so admin-side toggles get
        # picked up next time. See helpers.py for the probe and self-correct logic. Closes #37.
        self.recycle_status: dict[str, bool] = {}
        # Shared-folder names for path validation (#160): filled on first use, reloaded once
        # when a path names a share it doesn't hold, and cleared on re-auth.
        self.known_shares: set[str] = set()
        # These fire after every successful AuthManager re-auth. Safe to subscribe before the
        # AuthManager exists: SharedClientManager queues the callback and flushes on first
        # `get_client`.
        ctx.manager.subscribe_on_reauth(self.recycle_status.clear)
        ctx.manager.subscribe_on_reauth(self.known_shares.clear)

        # Handed-off tasks this server process knows about (#245), shared by the four
        # operations that hand off and file_task. A re-auth keeps them.
        self.records = tasks.TaskRecords()
        # Discovery of tasks still running from before this process (#245): once, at the
        # first successful client; its note goes on the first reply after it. Only where
        # file_task exists, since the note tells the model to use it.
        self._discovery_pending = "file_task" in ctx.allowed_tools
        self._discovery_note: tasks.DiscoveryNote | None = None

    async def client(self) -> DsmClient:
        """The DSM client; the first success also runs running-task discovery."""
        client = await super().client()
        if self._discovery_pending:
            self._discovery_pending = False
            try:
                self._discovery_note = await tasks.discover_running_tasks(client, self.records)
            except Exception as e:
                # Never fail (or retry) the tool call over discovery.
                logger.debug("Running-task discovery failed, ignoring: %s", e)
        return client

    def reply(self, result: str, *, skip: str | None = None, listed: bool = False) -> str:
        """The tool result plus, once, the discovery note.

        A file_task reply leaves out the task it's about (``skip``), so the note doesn't
        repeat it right below, and a file_task list (``listed``) already shows them all.
        The update notice is added for every module by the server's ``call_tool`` (#314).
        """
        pending, self._discovery_note = self._discovery_note, None
        note = pending.text(skip=skip) if pending is not None and not listed else None
        return result if note is None else f"{result}\n\n---\n{note}"
