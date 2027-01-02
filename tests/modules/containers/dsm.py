"""Container Manager's captured replies (``fixtures/``: the vdsm images, 2026-12-30, with
containers made for it) at the HTTP boundary. No password in them is real."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qsl

import httpx
import respx
from mcp.server.mcpserver.exceptions import ToolError

from mcp_synology.core.client import DsmClient
from mcp_synology.core.client.catalog import ApiCatalog
from mcp_synology.core.state import ApiInfoEntry
from tests.conftest import BASE_URL

if TYPE_CHECKING:
    from collections.abc import Callable

FIXTURES = Path(__file__).parent / "fixtures"
VERSIONS = ["7.1", "7.2.2", "7.3.2", "7.4.1"]
NEWER = VERSIONS[1:]
PACKAGES, FILES = "SYNO.Core.Package", "SYNO.FileStation.List"
LAN = "SYNO.Core.Network.Interface"
PORTS = "SYNO.Core.Service.PortInfo"


def err(code: int) -> dict[str, Any]:
    return {"success": False, "error": {"code": code}}


def ok(data: Any) -> dict[str, Any]:
    return {"success": True, "data": data}


class Nas:
    """A NAS answering each call as its capture did, by API, method and parameters. A test edits
    ``reply(...)``'s data, or puts another reply, an exception or an HTTP status in ``instead``
    (by ``API method`` without the ``SYNO.Docker.``)."""

    def __init__(self, version: str = "7.4.1") -> None:
        text = (FIXTURES / f"dsm-{version}-vdsm.json").read_text(encoding="utf-8")
        self.calls: list[dict[str, Any]] = json.loads(text)
        self.instead: dict[str, Any] = {}
        names = {c["api"] for c in self.calls} | {PACKAGES, FILES, LAN, PORTS}
        # Max version 3, above anything captured: a call that drops its pin goes out as v3.
        self.apis = {
            n: ApiInfoEntry(path="entry.cgi", min_version=1, max_version=3, request_format="JSON")
            for n in names
        }
        self.seen: list[dict[str, str]] = []
        self.posted: list[str] = []  # the methods sent as a form, whose URL holds nothing

    def reply(self, call: str, **params: Any) -> Any:
        """The data of the first capture of ``call`` whose parameters hold ``params``."""
        api, _, method = call.rpartition(" ")
        for c in self.calls:
            same = (c["api"], c["method"]) == (f"SYNO.Docker.{api}", method)
            if same and all(c["params"].get(k) == json.dumps(v) for k, v in params.items()):
                return c["reply"]["data"]
        raise AssertionError(f"no capture of {call} {params}")

    def container(self, name: str) -> dict[str, Any]:
        found = self.reply("Container list")["containers"]
        return next(c for c in found if c["name"] == name)

    def packages(self, **status: str) -> None:
        listed = [{"id": k, "additional": {"status": v}} for k, v in status.items()]
        self.instead[PACKAGES] = ok({"packages": listed})

    def _handler(self, request: httpx.Request) -> httpx.Response:
        query = dict(request.url.params)
        if request.method == "POST":
            assert not query, "a form's URL holds none of it"
            query = dict(parse_qsl(request.content.decode(), keep_blank_values=True))
            self.posted.append(query["method"])
        self.seen.append(dict(query))
        api, method = query.pop("api"), query.pop("method")
        assert query.pop("version") == ("2" if api in (PACKAGES, FILES) else "1")
        own = api in (PACKAGES, FILES, LAN, PORTS)
        key = api if own else f"{api.removeprefix('SYNO.Docker.')} {method}"
        reply = self.instead.get(key)
        if callable(reply):
            reply = reply(query)
        if reply is None:
            reply = self._captured(api, method, query)
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, int):
            return httpx.Response(reply, text="<html>Bad Gateway</html>")
        return httpx.Response(200, json=copy.deepcopy(reply))

    def _captured(self, api: str, method: str, query: dict[str, str]) -> Any:
        def sent(params: dict[str, Any]) -> dict[str, str]:
            return {k: v if isinstance(v, str) else json.dumps(v) for k, v in params.items()}

        for c in self.calls:
            if (c["api"], c["method"], sent(c["params"])) == (api, method, query):
                return c["reply"]
        raise AssertionError(f"DSM was never asked {api} {method} {query}")

    async def run(self, tool: Callable[..., Any], *arguments: Any, **named: Any) -> str:
        with respx.mock:
            respx.route(url__startswith=f"{BASE_URL}/webapi/entry.cgi").mock(
                side_effect=self._handler
            )
            client = DsmClient(base_url=BASE_URL)
            client.apis = ApiCatalog(self.apis)
            async with client:
                text: str = await tool(client, *arguments, **named)
        return text

    async def error(self, tool: Callable[..., Any], *arguments: Any, **named: Any) -> Any:
        try:
            await self.run(tool, *arguments, **named)
        except ToolError as e:
            return json.loads(str(e))["error"]
        raise AssertionError("the tool didn't fail")
