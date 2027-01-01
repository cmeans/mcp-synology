"""list_image_registries, add_image_registry, choose_image_registry and delete_image_registry.

DSM takes an address without checking it, and a registry it can't use as the chosen one, so each
call reads back and choosing tries a search (docs/specs/containers-module-spec.md, "Registries").
No tool takes a login (maintainer, 2027-01-01)."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, NoReturn

import httpx
from mcp.server.mcpserver.exceptions import ToolError

from mcp_synology.core.dsm_values import as_dict, dicts, dsm_str
from mcp_synology.core.errors import ErrorCode, SynologyError
from mcp_synology.core.formatting import error_response, format_table, synology_error_response
from mcp_synology.modules.containers.control import ContainerCall
from mcp_synology.modules.containers.helpers import REGISTRY, ask, pick, raw_ask, refuse_empty, why
from mcp_synology.modules.containers.images import NO_USE, NO_USE_ADVICE, REMOTE_FAILED

if TYPE_CHECKING:
    from mcp_synology.core.client import DsmClient

_TAKEN = 1051
_ADDRESS = re.compile(
    r"(?P<scheme>https?://)"
    r"(?P<rest>(?:[a-z0-9-]+(?:\.[a-z0-9-]+)*|\[[0-9a-f:.]+\])(?::(?P<port>[0-9]{1,5}))?(?:/[a-z0-9._~-]+)*/?)",
    re.IGNORECASE | re.ASCII,
)
_NAME = re.compile(r"[\w .()-]+")
_HIDDEN = "(not shown: it may hold a login)"
_ALL = {"limit": "-1", "offset": "0"}
_TRY = 10.0


class RegistryCall(ContainerCall):
    """One write tool's call on one registry."""

    api = REGISTRY
    look = "list_image_registries"
    chosen = ""

    def keep(self, reply: object) -> list[dict[str, Any]]:
        self.chosen = str(as_dict(reply).get("using") or "")
        return dicts(as_dict(reply).get("registries"))

    async def list(self) -> list[dict[str, Any]]:
        return self.keep(
            await self.deadline.cut(ask(self.client, self.operation, REGISTRY, "get", _ALL))
        )

    async def choose(self, registry: str) -> dict[str, Any]:
        wanted = refuse_empty(self.operation, "registry", registry)
        listed = await self.list()
        names = [str(r.get("name")) for r in listed]
        if wanted.casefold() not in [n.casefold() for n in names]:
            # Without the name asked for: it may be a login.
            error_response(
                ErrorCode.NOT_FOUND,
                f"{self.operation} failed: no registry has that name.",
                retryable=False,
                param="registry",
                valid=names,
                suggestion="Use one of the valid registries."
                if names
                else "Container Manager has no registries.",
            )
        found = pick(self.operation, "registry", "registry", wanted, listed)
        self.name = str(found.get("name"))
        return found

    async def now(self) -> dict[str, Any] | None:
        reply = await self.deadline.cut(raw_ask(self.client, self.operation, REGISTRY, "get", _ALL))
        return next((r for r in self.keep(reply) if r.get("name") == self.name), None)

    def bad(self, param: str, value: object, reason: str, suggestion: str) -> NoReturn:
        error_response(
            ErrorCode.INVALID_PARAMETER,
            f"{self.operation} failed: {reason} Nothing was changed.",
            retryable=False,
            param=param,
            value=value,
            suggestion=suggestion,
        )

    async def change(self, method: str, params: dict[str, Any]) -> None:
        try:
            await self.send(method, params)
        except SynologyError as e:
            if e.code != _TAKEN:
                synology_error_response(self.operation, e)
            self.refuse(
                f"DSM refused it, without a reason (code {e.code}).",
                "Look with list_image_registries: another change may have come first.",
            )


async def list_image_registries(client: DsmClient) -> str:
    reply = as_dict(await ask(client, "List image registries", REGISTRY, "get", _ALL))
    registries = dicts(reply.get("registries"))
    if not registries:
        return "Container Manager has no registries."
    rows = [
        [
            str(r.get("name")),
            str(r.get("url") or "—"),
            "yes" if r.get("name") == reply.get("using") else "—",
            str(r.get("username") or "—"),
        ]
        for r in registries
    ]
    table = format_table(["Name", "Address", "Chosen", "Login"], rows)
    count = f"{len(rows)} {'registry' if len(rows) == 1 else 'registries'}."
    return "\n".join([count, "", table])


def _address(call: RegistryCall, url: str) -> str:
    """A host, a port and a path. Anything else may be a login, so a refusal doesn't repeat it."""
    found = _ADDRESS.fullmatch(refuse_empty(call.operation, "url", url))
    if not found or (found["port"] and not 0 < int(found["port"]) < 65536):
        call.bad(
            "url",
            _HIDDEN,
            "that isn't a registry's address.",
            "Give https:// and the registry's host, such as https://quay.io, without a login. "
            "The user can enter one in Container Manager (Registry > Settings).",
        )
    return found["scheme"].lower() + found["rest"].rstrip("/")


def _notes(registry: dict[str, Any]) -> list[str]:
    if registry.get("syno"):
        return []
    notes = []
    if str(registry.get("url")).lower().startswith("http:"):
        notes.append("Its address is http, so what the NAS downloads from it isn't encrypted.")
    elif registry.get("enable_trust_SSC"):
        notes.append("The NAS accepts a certificate from it that nobody vouches for.")
    return notes


async def add_image_registry(
    client: DsmClient, name: str, url: str, trust_self_signed: bool = False
) -> str:
    call = RegistryCall(client, "Add image registry")
    call.name = refuse_empty(call.operation, "name", name)
    if not _NAME.fullmatch(call.name):
        call.bad(
            "name",
            _HIDDEN,
            "a name takes only letters, digits, spaces, dots, dashes, underscores and "
            "parentheses here.",
            "Give a plain name, such as Quay.",
        )
    address = _address(call, url)
    taken = [str(r.get("name")) for r in await call.list()]
    if call.name.casefold() in (t.casefold() for t in taken):
        call.bad("name", name, "a registry has that name.", "Give another name.")
    params = {
        "name": dsm_str(call.name),
        "url": dsm_str(address),
        "username": dsm_str(""),
        "password": dsm_str(""),
        "enable_trust_SSC": "true" if trust_self_signed else "false",
        "enable_registry_mirror": "false",
        "mirror_urls": "[]",
    }
    await call.change("create", params)
    made = await call.after()
    if made is None or made.get("url") != address:
        call.refuse(
            f"DSM accepted it, but doesn't list {call.name} with that address.",
            "Look with list_image_registries.",
        )
    lines = [
        f"Added registry {call.name} ({address}). DSM doesn't check that there is a registry.",
        f"Images still come from {call.chosen}: choose_image_registry changes that.",
    ]
    return "\n".join([*lines, *_notes(made)])


async def _tried(call: RegistryCall, before: str) -> str:
    """What a search there says about the registry, now that it's the chosen one."""
    params = {"q": dsm_str("alpine"), "offset": "0", "limit": "1", "page_size": "1"}
    wait = min(_TRY, call.deadline.left())
    try:
        reply = await call.deadline.cut(
            raw_ask(call.client, call.operation, REGISTRY, "search", params, read_timeout=wait),
            wait,
        )
    except SynologyError as e:
        back = f"choose_image_registry goes back to {before}."
        if e.code == NO_USE:
            return (
                "But DSM can't search it or list its tags, and doesn't say why. "
                f"{NO_USE_ADVICE} {back}"
            )
        if e.code == REMOTE_FAILED:
            return (
                "But a search there failed. Check its address and the NAS's internet connection. "
                f"{back}"
            )
        return f"Whether it works isn't known: a search there failed ({why(e).rstrip('.')})."
    except httpx.TransportError as e:
        return f"Whether it works isn't known: a search there failed ({why(e).rstrip('.')})."
    except ToolError:  # raw_ask's own, for the package's state or the account's
        return "Whether it works isn't known: Container Manager stopped answering."
    if dicts(as_dict(reply).get("data")):
        return ""
    return (
        "A search there for alpine found nothing. Some registries, such as quay.io, give DSM no "
        "search results: list_image_tags and pull_container_image can still work with an image's "
        "exact name."
    )


async def choose_image_registry(client: DsmClient, registry: str) -> str:
    call = RegistryCall(client, "Choose image registry")
    found = await call.choose(registry)
    before = call.chosen
    if call.name == before:
        return f"{call.name} is already the chosen registry. Nothing was changed."
    await call.change("using", {"name": dsm_str(call.name)})
    await call.after()
    if call.chosen != call.name:
        call.refuse(
            f"DSM accepted it, but the chosen registry is {call.chosen}.",
            "Look with list_image_registries.",
        )
    lines = [
        f"Images now come from {call.name} ({found.get('url')}), also for everyone who uses "
        f"Container Manager. Before, it was {before}.",
        *_notes(found),
    ]
    if said := await _tried(call, before):
        lines.append(said)
    return "\n".join(lines)


async def delete_image_registry(client: DsmClient, registry: str) -> str:
    call = RegistryCall(client, "Delete image registry")
    found = await call.choose(registry)
    if found.get("syno"):
        call.bad("registry", registry, f"{call.name} is Container Manager's own.", "Leave it.")
    if call.name == call.chosen:
        call.refuse(
            f"{call.name} is the registry images come from now. Nothing was deleted.",
            "Ask the user which one to use instead, and choose it with choose_image_registry "
            "first.",
        )
    await call.change("delete", {"name": dsm_str(call.name)})
    if await call.after() is not None:
        call.refuse(
            f"DSM accepted it, but {call.name} is still there.", "Look with list_image_registries."
        )
    login = ", with the login saved for it" if found.get("username") else ""
    return f"Deleted registry {call.name} ({found.get('url')}){login}. Images on the NAS stay."
