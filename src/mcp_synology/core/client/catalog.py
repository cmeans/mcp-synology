"""The NAS's DSM APIs, by name: where each is, and the versions it offers."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from mcp_synology.core.errors import ApiNotFoundError
from mcp_synology.core.state import ApiInfoEntry

if TYPE_CHECKING:
    from collections.abc import Iterable

logger = logging.getLogger(__name__)


class ApiCatalog(dict[str, ApiInfoEntry]):
    """What ``SYNO.API.Info`` lists. It's the same for every account, so an API listed here may
    still refuse this one."""

    @classmethod
    def from_reply(cls, data: dict[str, Any]) -> ApiCatalog:
        """The catalog in a ``SYNO.API.Info`` ``query`` reply."""
        return cls(
            {
                name: ApiInfoEntry(
                    path=info["path"],
                    min_version=info.get("minVersion", 1),
                    max_version=info.get("maxVersion", 1),
                    request_format=info.get("requestFormat"),
                )
                for name, info in data.items()
            }
        )

    def log(self, names: Iterable[str]) -> None:
        """The APIs in use at DEBUG, not all 1,000 or so."""
        for name in sorted(set(names)):
            entry = self.get(name)
            if entry:
                fmt_tag = f", format={entry.request_format}" if entry.request_format else ""
                logger.debug(
                    "  %s: path=%s, v%d-v%d%s",
                    name,
                    entry.path,
                    entry.min_version,
                    entry.max_version,
                    fmt_tag,
                )
            else:
                logger.debug("  %s: NOT AVAILABLE", name)

    def require(self, api: str) -> ApiInfoEntry:
        """``api``'s entry, or ``ApiNotFoundError``."""
        if api not in self:
            raise ApiNotFoundError(
                f"API '{api}' not found. Call query_api_info() first.",
                code=102,
                suggestion="Check that the required Synology package is installed.",
            )
        return self[api]

    def negotiate_version(
        self,
        api_name: str,
        min_version: int = 1,
        max_version: int | None = None,
    ) -> int:
        """Pick the highest compatible API version.

        Compares the requested version range with the NAS's supported range.
        Returns the highest version supported by both sides.

        Raises ApiNotFoundError if the API is not in the catalog.
        """
        if api_name not in self:
            raise ApiNotFoundError(
                f"API '{api_name}' not found on this NAS.",
                code=102,
                suggestion="Check that the required Synology package is installed.",
            )

        info = self[api_name]
        nas_max = info.max_version
        nas_min = info.min_version

        # Our desired range
        our_max = max_version if max_version is not None else nas_max

        # Negotiated version: highest that both sides support
        negotiated = min(our_max, nas_max)

        if negotiated < max(min_version, nas_min):
            raise ApiNotFoundError(
                f"API '{api_name}': no compatible version. "
                f"NAS supports v{nas_min}-v{nas_max}, we need v{min_version}+.",
                code=104,
                suggestion="Update DSM or use an older version of mcp-synology.",
            )

        logger.debug(
            "Negotiated %s: v%d (NAS v%d-v%d, requested v%d-v%s)",
            api_name,
            negotiated,
            nas_min,
            nas_max,
            min_version,
            max_version or "max",
        )
        return negotiated
