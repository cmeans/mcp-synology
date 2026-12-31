"""Package Center's two lists, and what the tools share to read them.

``SYNO.Core.Package list`` answers any account, though an ordinary one gets only part of it;
``SYNO.Core.Package.Server list`` (Synology's catalog) answers an administrator only
(docs/specs/packages-module-spec.md).
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from html import unescape
from html.parser import HTMLParser
from typing import TYPE_CHECKING, Any, NoReturn

import httpx

from mcp_synology.core.client.calls import trace_calls
from mcp_synology.core.dsm_values import as_dict, dicts
from mcp_synology.core.errors import ErrorCode, SynologyError
from mcp_synology.core.formatting import (
    cut_escaped,
    error_response,
    escape_controls,
    synology_error_response,
)
from mcp_synology.core.packages import package_state
from mcp_synology.core.transport_errors import failure

if TYPE_CHECKING:
    from mcp_synology.core.client import DsmClient

logger = logging.getLogger(__name__)

PACKAGE = "SYNO.Core.Package"
SERVER = "SYNO.Core.Package.Server"

_ADDITIONAL = [
    "status",
    "beta",
    "installed_info",
    "dependent_packages",
    "description",
    "maintainer",
    "distributor",
    "ctl_uninstall",
    "startable",
    "is_uninstall_pages",
    "updated_at",
]

# DSM's answers to the catalog call (verified): an ordinary user, and a NAS that can't get it
# from Synology. 117's usual text would mislead.
_NOT_ADMIN = 105
_NO_CATALOG = 117

ADMIN_SUGGESTION = (
    "Configure this connection with a DSM administrator account to use Synology's package catalog."
)
# DSM asks Synology only when told to (`blforcereload`); otherwise it may answer from a copy it
# saved, even when the NAS is cut off (how long it keeps the copy is unverified), and doesn't say
# so. It takes 31 s to give up when a firewall drops the connection (all four vdsm versions,
# 2026-12-30), and about a second online.
_RELOAD_TIMEOUT = 10.0
SAVED = (
    "The NAS couldn't get the current catalog from Synology in time, so what's said here about "
    "the catalog comes from the NAS's saved copy: newer versions and packages may be missing. If "
    "it keeps happening, check the NAS's internet connection and DNS settings."
)
_OFFLINE = "the NAS couldn't get the catalog from Synology, or took too long"
_OFFLINE_SUGGESTION = "Check the NAS's internet connection and DNS settings, then try again."
_TRY_AGAIN = "Try again shortly."

INCOMPLETE = (
    "This list may be incomplete: unless this connection's account is a DSM administrator, DSM "
    "shows only some of the installed packages, so one that's missing here may still be installed."
)


def package_id(package: dict[str, Any]) -> str:
    return str(package.get("id") or "")


@dataclass
class Installed:
    """An installed package, from ``Core.Package list``."""

    raw: dict[str, Any]

    @property
    def id(self) -> str:
        return package_id(self.raw)

    @property
    def name(self) -> str:
        return str(self.raw.get("name") or self.id)

    @property
    def version(self) -> str:
        return str(self.raw.get("version") or "—")

    @property
    def more(self) -> dict[str, Any]:
        return as_dict(self.raw.get("additional"))

    @property
    def state(self) -> str:
        """``running``, ``stopped`` or ``starting``, and whether DSM calls it broken."""
        broken = as_dict(self.more.get("installed_info")).get("is_broken")
        return package_state(self.raw) + (", broken" if broken else "")


@dataclass
class Catalog:
    """Synology's catalog: the stable packages, and the betas, which can share a stable
    package's ID (Synology Calendar has both). ``saved``: from DSM's own copy, since the NAS
    couldn't reach Synology, so a reply that uses it adds ``SAVED``."""

    stable: dict[str, dict[str, Any]] = field(default_factory=dict)
    beta: dict[str, dict[str, Any]] = field(default_factory=dict)
    categories: dict[str, str] = field(default_factory=dict)
    saved: bool = False

    def get(self, package: str) -> dict[str, Any] | None:
        return self.stable.get(package) or self.beta.get(package)

    def update_for(self, package: Installed) -> dict[str, Any] | None:
        """The catalog's newer version of ``package``, or None. A beta is one only for a
        package installed as a beta: nobody else asked for it."""
        offers = [self.stable.get(package.id)]
        if package.more.get("beta"):
            offers.append(self.beta.get(package.id))
        newer = [
            o
            for o in offers
            if o and version_key(o.get("version")) > version_key(package.raw.get("version"))
        ]
        return max(newer, key=lambda o: version_key(o.get("version")), default=None)


@dataclass
class CatalogAnswer:
    """The catalog, or why there's none (``problem``), with what to do about a failure that may
    pass (``advice``). ``admin`` is whether the account is an administrator, as far as the
    answer says; None when it doesn't."""

    catalog: Catalog | None
    admin: bool | None
    problem: str = ""
    advice: str = ""


def version_key(version: object) -> list[tuple[int, int, str]]:
    """A version for comparing: ``1.0.12-0338`` is after ``1.0.10-0314``. A part that isn't a
    number sorts before every number."""
    parts = re.split(r"[.\-]", str(version or ""))
    return [(1, int(p), "") if p.isascii() and p.isdigit() else (0, 0, p) for p in parts]


async def read_installed(client: DsmClient) -> list[Installed]:
    """The installed packages this account sees, by name; DSM's errors are raised as they are."""
    reply = await client.request(
        PACKAGE, "list", version=2, params={"additional": json.dumps(_ADDITIONAL)}
    )
    found = [Installed(p) for p in dicts(as_dict(reply).get("packages")) if package_id(p)]
    return sorted(found, key=lambda p: (p.name.casefold(), p.id))


async def installed_packages(client: DsmClient, operation: str) -> list[Installed]:
    """``read_installed``, a failure being the tool's."""
    if PACKAGE not in client.apis:
        error_response(
            ErrorCode.API_NOT_FOUND,
            f"{operation} failed: {PACKAGE} isn't available on this NAS.",
            retryable=False,
            suggestion="These tools need DSM 7.1 or later.",
        )
    try:
        return await read_installed(client)
    except SynologyError as e:
        synology_error_response(operation, e)


async def _ask_catalog(client: DsmClient, *, reload: bool) -> dict[str, Any]:
    reply = await client.request(
        SERVER,
        "list",
        version=2,
        # Another source's packages come with `blloadothers`: Synology's only for now.
        params={"blforcereload": json.dumps(reload), "blloadothers": "false"},
        read_timeout=_RELOAD_TIMEOUT,
    )
    return as_dict(reply)


async def _fetch_catalog(client: DsmClient) -> Catalog:
    """Synology's catalog as it is now, or else the NAS's saved copy."""
    saved = False
    try:
        with trace_calls() as trace:
            reply = await _ask_catalog(client, reload=True)
    except (SynologyError, httpx.ReadTimeout) as e:
        # A login that failed or got no answer says nothing about Synology, and isn't repeated.
        if trace.relogin or (isinstance(e, SynologyError) and e.code != _NO_CATALOG):
            raise
        logger.debug("The NAS couldn't reload the catalog (%r): asking for its saved copy", e)
        saved = True
        try:
            with trace_calls() as trace:
                reply = await _ask_catalog(client, reload=False)
        except httpx.ReadTimeout as slow:
            if trace.relogin:
                raise
            # No saved copy, so DSM is asking Synology again.
            raise SynologyError(_OFFLINE, code=_NO_CATALOG) from slow
    return Catalog(
        stable={package_id(p): p for p in dicts(reply.get("packages")) if package_id(p)},
        beta={package_id(p): p for p in dicts(reply.get("beta_packages")) if package_id(p)},
        categories={
            str(c["id"]): str(c.get("dname") or c["id"])
            for c in dicts(reply.get("categories"))
            if c.get("id") and not c.get("isCompilation")
        },
        saved=saved,
    )


async def try_catalog(client: DsmClient, operation: str) -> CatalogAnswer:
    """The catalog for a tool that works without it: a failure is the answer's ``problem``."""
    if SERVER not in client.apis:
        return CatalogAnswer(None, None, "this NAS doesn't offer Synology's catalog")
    try:
        return CatalogAnswer(await _fetch_catalog(client), True)
    except SynologyError as e:
        if e.code == _NOT_ADMIN:
            return CatalogAnswer(
                None, False, "Synology's catalog needs a DSM administrator account"
            )
        logger.debug("%s: the catalog failed: %s", operation, e)
        if e.code == _NO_CATALOG:
            # Captured as an administrator only: an ordinary user may get it too.
            return CatalogAnswer(None, None, _OFFLINE, _OFFLINE_SUGGESTION)
        problem = f"the catalog couldn't be read ({failure(e)})"
        return CatalogAnswer(None, None, problem, _TRY_AGAIN if e.retryable else "")
    except httpx.TransportError as e:
        # The installed packages are still worth showing. The error's type only, never its text.
        logger.debug("%s: the catalog got no answer: %r", operation, e)
        problem = f"the catalog got no answer ({type(e).__name__})"
        return CatalogAnswer(None, None, problem, _TRY_AGAIN)


def refuse_non_admin(operation: str) -> NoReturn:
    error_response(
        ErrorCode.PERMISSION_DENIED,
        f"{operation} failed: Synology's package catalog needs a DSM administrator account.",
        retryable=False,
        suggestion=ADMIN_SUGGESTION,
    )


async def need_catalog(client: DsmClient, operation: str) -> Catalog:
    """The catalog for a tool that can't do without it."""
    if SERVER not in client.apis:
        error_response(
            ErrorCode.API_NOT_FOUND,
            f"{operation} failed: {SERVER} isn't available on this NAS.",
            retryable=False,
            suggestion="These tools need DSM 7.1 or later.",
        )
    try:
        return await _fetch_catalog(client)
    except SynologyError as e:
        if e.code == _NOT_ADMIN:
            refuse_non_admin(operation)
        if e.code == _NO_CATALOG:
            error_response(
                ErrorCode.UNAVAILABLE,
                f"{operation} failed: {_OFFLINE}.",
                retryable=True,
                suggestion=_OFFLINE_SUGGESTION,
            )
        synology_error_response(operation, e)


# --- a publisher's HTML as text ----------------------------------------------------

# The longest change log captured is 10,423 characters.
_HTML_LIMIT = 50_000
_BREAKS = frozenset({"p", "br", "li", "ol", "ul", "div", "tr", "h1", "h2", "h3", "h4", "h5", "h6"})
_UNSEEN = frozenset({"script", "style"})
CUT = "(cut here: Package Center shows the rest)"


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.lines: list[str] = [""]
        self._unseen = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _UNSEEN:
            self._unseen += 1
        elif tag in _BREAKS:
            self.lines.append("- " if tag == "li" else "")

    def handle_endtag(self, tag: str) -> None:
        if tag in _UNSEEN:
            self._unseen = max(0, self._unseen - 1)
        elif tag in _BREAKS:
            self.lines.append("")

    def handle_data(self, data: str) -> None:
        if not self._unseen:
            self.lines[-1] += data


def _parsed(html: str) -> list[str]:
    """``html``'s text, a line per block. The parser gets it only up to the last ``>``: on
    Python 3.11 a run of tags that never close (``<a <a …``) takes it quadratic time, 20 s for
    48,000 characters. No tag is left after that, so the rest is text. A ``<![`` is text too: a
    malformed one (``<![foo]>``) raises AssertionError on some Pythons (3.11.11, 3.13.3)."""
    parser = _Text()
    head, end, tail = html.replace("<![", "&lt;![").rpartition(">")
    parser.feed(head + end)
    parser.close()
    parser.handle_data(unescape(tail))
    return parser.lines


def html_lines(html: object, limit: int) -> list[str]:
    """A publisher's HTML as lines of text, up to ``limit`` characters; ``CUT`` is the last
    line when there was more. A character reference (``&#8238;``) can hold what replies escape,
    so the text is escaped again after it's decoded."""
    source = str(html or "")
    lines: list[str] = []
    left = limit
    for raw in _parsed(source[:_HTML_LIMIT]):
        text = escape_controls(" ".join(raw.split()))
        if text in ("", "-"):
            continue
        short = cut_escaped(text, left)
        if short != text:
            return [*lines, *([short + "…"] if short else []), CUT]
        lines.append(text)
        left -= len(text)
    return [*lines, CUT] if len(source) > _HTML_LIMIT else lines


def constraint(rule: object) -> str:
    """``{">=": "1.7.0-10453"}`` as ``1.7.0-10453 or later``; ``""`` is any version."""
    words = {">=": "{} or later", "<=": "{} or earlier", "<": "before {}", ">": "after {}"}
    return ", ".join(
        words.get(str(op), str(op) + " {}").replace("{}", str(v)) for op, v in as_dict(rule).items()
    )
