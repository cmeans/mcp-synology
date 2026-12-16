"""Replay the real NAS's captured Surveillance Station replies at the HTTP boundary.

The fixture (``fixtures/dsm-7.1.1-ss-9.3.0-realnas.json``, scrubbed by
``scripts/scrub_nas_capture.py``) holds four accounts' captures: ``admin`` (an
administrator), ``spectator`` (Surveillance Station's All-Object Spectator profile),
``noprofile`` (no Surveillance Station profile) and ``noapp`` (no DSM application privilege
for Surveillance Station, #810: only the calls the module sends before its first refusal).
Each request is answered with the capture whose request has the same ``api``, ``method``,
``version`` and other parameters, so a wrong method, version or parameter fails the test (an
unmatched request answers 599 and is recorded in ``unmatched``, which ``run`` checks whether
the tool succeeds or fails). A test's
override (``Replay.answer``) matches only the parameters it names, but the version is still
checked: a request at a version no capture answered successfully is unmatched. The API cache
is the NAS's own ``SYNO.API.Info``, so a call that drops its version pin goes out at the
NAS's highest version and matches nothing.

The captured camera images are never in the repo: ``GetSnapshot`` is answered with a stand-in
JPEG (``JPEG``) unless a test overrides it.
"""

from __future__ import annotations

import copy
import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import respx

from mcp_synology.core.client import DsmClient
from mcp_synology.core.client.catalog import ApiCatalog
from mcp_synology.core.state import ApiInfoEntry
from tests.conftest import BASE_URL

FIXTURES = Path(__file__).parent / "fixtures"
REALNAS = FIXTURES / "dsm-7.1.1-ss-9.3.0-realnas.json"
SS = "SYNO.SurveillanceStation"
# A stand-in for a camera image: a JPEG's start and end markers around a few bytes.
JPEG = b"\xff\xd8\xff\xe0" + b"stand-in camera image" + b"\xff\xd9"

Reply = dict[str, Any] | int | bytes | httpx.Response | Callable[[dict[str, str]], Any]


def _as_query(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    return json.dumps(value)


def captures() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(REALNAS.read_text(encoding="utf-8"))
    return data


def api_cache(drop: tuple[str, ...] = ()) -> dict[str, ApiInfoEntry]:
    return {
        api: ApiInfoEntry(
            path=entry["path"],
            min_version=entry["min_version"],
            max_version=entry["max_version"],
            request_format=entry.get("request_format"),
        )
        for api, entry in captures()["_api_info"].items()
        if api not in drop
    }


def captured(persona: str, label: str) -> dict[str, Any]:
    """One capture's reply, by its label without the persona (``SYNO…Camera.List.v9``)."""
    reply: dict[str, Any] = copy.deepcopy(captures()[f"{persona}:{label}"]["reply"])
    return reply


class Replay:
    """Captured replies for one persona of the fixture."""

    def __init__(self, persona: str = "admin") -> None:
        self.routes: list[tuple[dict[str, str], dict[str, Any]]] = []
        for label, capture in captures().items():
            if not label.startswith(f"{persona}:"):
                continue
            request = {k: _as_query(v) for k, v in capture["request"].items()}
            self.routes.append((request, capture["reply"]))
        # The versions the real NAS answered for each API method (any persona): a request at
        # another is unmatched even when an override answers it, so a version pin is checked
        # on every call, not only where a capture matches (pre-QA r1 on the module PR).
        self.working: dict[tuple[str, str], set[str]] = {}
        for capture in captures().values():
            request, reply = capture.get("request"), capture.get("reply")
            if isinstance(request, dict) and isinstance(reply, dict) and reply.get("success"):
                key = (str(request["api"]), str(request["method"]))
                self.working.setdefault(key, set()).add(_as_query(request["version"]))
        self.overrides: list[tuple[dict[str, str], Reply]] = []
        self.unmatched: list[dict[str, str]] = []
        self.seen: list[dict[str, str]] = []
        self.answer({"api": f"{SS}.Camera", "method": "GetSnapshot"}, JPEG)

    def answer(self, match: dict[str, Any], reply: Reply) -> None:
        """Answer requests carrying ``match`` with ``reply``, checked before the captures
        (the latest override first). An int is an HTTP status with no DSM reply, bytes a
        JPEG body, a callable is given the query and returns one of those or a DSM reply."""
        self.overrides.insert(0, ({k: _as_query(v) for k, v in match.items()}, reply))

    def _reply(self, query: dict[str, str]) -> Any:
        versions = self.working.get((query.get("api", ""), query.get("method", "")))
        if versions is not None and query.get("version") not in versions:
            self.unmatched.append(query)
            return {"success": False, "error": {"code": 104}}
        for match, reply in self.overrides:
            if all(query.get(k) == v for k, v in match.items()):
                if callable(reply):
                    return reply(query)
                return (
                    reply
                    if isinstance(reply, (int, bytes, httpx.Response))
                    else copy.deepcopy(reply)
                )
        for request, reply in self.routes:
            if request == query:
                return copy.deepcopy(reply)
        self.unmatched.append(query)
        return {"success": False, "error": {"code": 599}}

    def handler(self, request: httpx.Request) -> httpx.Response:
        query = dict(request.url.params)
        if request.method == "POST":
            query.update(dict(httpx.QueryParams(request.content.decode())))
        self.seen.append(query)
        reply = self._reply(query)
        if isinstance(reply, httpx.Response):
            return reply  # a reply shaped by hand: headers, a short body
        if isinstance(reply, int):
            return httpx.Response(reply, text="<html>Bad Gateway</html>")
        if isinstance(reply, bytes):
            return httpx.Response(200, content=reply, headers={"Content-Type": "image/jpeg"})
        return httpx.Response(200, json=reply)

    def calls(self, short: str, method: str) -> list[dict[str, str]]:
        api = f"{SS}.{short}"
        return [q for q in self.seen if q.get("api") == api and q.get("method") == method]


def ok(data: Any = None) -> dict[str, Any]:
    return {"success": True, "data": data if data is not None else {}}


def err(code: int) -> dict[str, Any]:
    return {"success": False, "error": {"code": code}}


async def run(
    fn: Any,
    *,
    persona: str = "admin",
    setup: Callable[[Replay], None] | None = None,
    drop: tuple[str, ...] = (),
    **kwargs: Any,
) -> tuple[str, Replay]:
    """Call a tool function against the fixture; returns its text and the replay."""
    replay = Replay(persona)
    if setup is not None:
        setup(replay)
    with respx.mock:
        client = DsmClient(base_url=BASE_URL)
        client.apis = ApiCatalog(api_cache(drop))
        respx.route(url__startswith=f"{BASE_URL}/webapi/").mock(side_effect=replay.handler)
        try:
            async with client:
                text = await fn(client, **kwargs)
        finally:
            # Checked when the tool fails too: run_error's tools end in a ToolError.
            assert replay.unmatched == [], replay.unmatched
    return text, replay


# download_recording after the start: the flag says what the advice says (spec, step 3).
# Written apart from export.py's own pattern, so a change to one fails here.
OFFERS_RETRY = re.compile(r"one more try is reasonable(?! once that's fixed)")

# Login advice that asks for a fix first is exempt, by its exact words only.
BARE_TRY_AGAIN = re.compile(
    r"(?<!keyring is unlocked and )\btry again\b(?! with a fresh code)", re.IGNORECASE
)


async def run_error(fn: Any, **kwargs: Any) -> tuple[dict[str, Any], Replay]:
    """Call a tool that must fail; returns its error envelope's ``error`` and the replay."""
    from mcp.server.mcpserver.exceptions import ToolError

    seen: list[Replay] = []
    setup = kwargs.pop("setup", None)

    def keep(replay: Replay) -> None:
        seen.append(replay)
        if setup is not None:
            setup(replay)

    try:
        await run(fn, setup=keep, **kwargs)
    except ToolError as e:
        error: dict[str, Any] = json.loads(str(e))["error"]
        # #894: a failure marked not retryable gives no bare retry signal. "Try again with
        # a fresh code" and "keyring is unlocked and try again" ask for a fix first.
        if error.get("retryable") is False:
            assert not BARE_TRY_AGAIN.search(error.get("suggestion", "")), error
        # After the start, retryable exactly when the advice offers one more try without a
        # fix first (0.13.0rc4 live test: false beside "one more try" read as a contradiction).
        if "Nothing was saved of" in error.get("message", ""):
            offered = OFFERS_RETRY.search(error.get("suggestion", "")) is not None
            assert error.get("retryable") is offered, error
        return error, seen[0]
    raise AssertionError("the tool didn't fail")


def flat(text: str) -> str:
    """Text with runs of whitespace collapsed, so assertions don't depend on padding."""
    return " ".join(text.split())
