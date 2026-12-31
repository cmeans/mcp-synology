"""Package Center's captured replies (``fixtures/``: the vdsm images, 2026-12-30, the catalog
cut to a few packages) at the HTTP boundary."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx
import respx

from mcp_synology.core.client import DsmClient
from mcp_synology.core.client.catalog import ApiCatalog
from mcp_synology.core.state import ApiInfoEntry
from tests.conftest import BASE_URL

if TYPE_CHECKING:
    from collections.abc import Callable

FIXTURES = Path(__file__).parent / "fixtures"
VERSIONS = ["7.1", "7.2.2", "7.3.2", "7.4.1"]
PACKAGE = "SYNO.Core.Package"
SERVER = "SYNO.Core.Package.Server"


def err(code: int) -> dict[str, Any]:
    return {"success": False, "error": {"code": code}}


class Nas:
    """A NAS's two lists. A test edits ``installed`` and ``catalog``, or puts an error reply, an
    HTTP status or an exception in the place of either. ``saved`` is DSM's own copy of the
    catalog, what a call that doesn't force a reload gets; None answers as ``catalog``."""

    def __init__(self, version: str = "7.2.2", *, user: bool = False) -> None:
        data = json.loads((FIXTURES / f"dsm-{version}-vdsm.json").read_text(encoding="utf-8"))
        self.installed: Any = data["installed_user" if user else "installed"]
        self.catalog: Any = data["catalog_user" if user else "catalog"]
        self.saved: Any = None
        # Max version 3, above anything captured: a call that drops its pin goes out as v3.
        self.apis = {
            api: ApiInfoEntry(path="entry.cgi", min_version=1, max_version=3, request_format="JSON")
            for api in (PACKAGE, SERVER)
        }
        self.seen: list[dict[str, str]] = []

    def package(self, package: str) -> dict[str, Any]:
        return next(p for p in self.installed["data"]["packages"] if p["id"] == package)

    def offer(self, package: str, *, beta: bool = False) -> dict[str, Any]:
        offers = self.catalog["data"]["beta_packages" if beta else "packages"]
        return next(p for p in offers if p["id"] == package)

    def cut_off(self, failure: Any = None) -> None:
        """The NAS can't reach Synology, and has a saved copy of the catalog."""
        self.saved, self.catalog = self.catalog, failure or err(117)

    def remove(self, package: str) -> None:
        packages = self.installed["data"]["packages"]
        packages[:] = [p for p in packages if p["id"] != package]

    def _handler(self, request: httpx.Request) -> httpx.Response:
        query = dict(request.url.params)
        self.seen.append(query)
        # DSM takes 31 s to give up on Synology, longer than a call's default 30 s.
        if query["api"] == SERVER:
            assert request.extensions["timeout"]["read"] == 10
        assert (query["method"], query["version"]) == ("list", "2")
        catalog = self.catalog
        if query.get("blforcereload") == "false" and self.saved is not None:
            catalog = self.saved
        reply = copy.deepcopy(self.installed if query["api"] == PACKAGE else catalog)
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, int):
            return httpx.Response(reply, text="<html>Bad Gateway</html>")
        return httpx.Response(200, json=reply)

    async def run(self, tool: Callable[..., Any], **arguments: Any) -> str:
        with respx.mock:
            respx.get(f"{BASE_URL}/webapi/entry.cgi").mock(side_effect=self._handler)
            client = DsmClient(base_url=BASE_URL)
            client.apis = ApiCatalog(self.apis)
            async with client:
                text: str = await tool(client, **arguments)
        return text

    async def error(self, tool: Callable[..., Any], **arguments: Any) -> dict[str, Any]:
        from mcp.server.mcpserver.exceptions import ToolError

        try:
            await self.run(tool, **arguments)
        except ToolError as e:
            error: dict[str, Any] = json.loads(str(e))["error"]
            return error
        raise AssertionError("the tool didn't fail")
