"""What one module's tools share on one server (#910, Phase 2)."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Generic, Protocol, TypeVar

from mcp_synology.core.local_paths import allowed_local_roots

if TYPE_CHECKING:
    from collections.abc import Sequence

    from mcp_synology.core.client import DsmClient
    from mcp_synology.modules import RegisterContext


class _LocalFiles(Protocol):
    """Settings of a module whose tools read or write local files."""

    allowed_local_paths: list[str] | None


_Settings = TypeVar("_Settings")
_LocalSettings = TypeVar("_LocalSettings", bound=_LocalFiles)


def module_local_roots(module: str, settings: object, shared_paths: list[str] | None) -> list[Path]:
    """The folders a module's local-file tools may use: its own, the shared ones (#257) and
    its download folder if it has one. `register()`, the instructions' LOCAL PATHS and the
    config check all ask here."""
    download_dir = getattr(settings, "default_download_dir", None)
    return allowed_local_roots(
        getattr(settings, "allowed_local_paths", None),
        str(Path(download_dir).expanduser()) if download_dir else None,
        shared_paths=shared_paths,
        module=module,
    )


class ModuleRuntime(Generic[_Settings]):
    """Made once by a module's ``register()`` and used by its tools: the DSM client, the
    module's settings, the local folders its tools may use, and the connection's display name
    and NAS host. State the tools share goes on a subclass, never at module level, where two
    servers in one process would share it."""

    def __init__(
        self, ctx: RegisterContext, settings: _Settings, *, local_roots: Sequence[Path] = ()
    ) -> None:
        self.settings = settings
        self.local_roots = list(local_roots)
        self.display_name = ctx.display_name
        self.nas_host = ctx.nas_host
        self._manager = ctx.manager

    async def client(self) -> DsmClient:
        """The connection's DSM client, logged in."""
        return await self._manager.get_client()


def local_files_runtime(
    ctx: RegisterContext, settings: _LocalSettings, module: str
) -> ModuleRuntime[_LocalSettings]:
    """The runtime of a module whose tools use local files."""
    roots = module_local_roots(module, settings, ctx.allowed_local_paths)
    return ModuleRuntime(ctx, settings, local_roots=roots)
