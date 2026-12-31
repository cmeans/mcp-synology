"""What the write tools share: the installed package they act on, and a call's failure."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, NoReturn

import httpx

from mcp_synology.core.deadline import CallDeadline, during_relogin
from mcp_synology.core.dsm_values import as_dict
from mcp_synology.core.errors import ErrorCode, SynologyError
from mcp_synology.core.formatting import (
    check_first,
    error_response,
    synology_error_response,
)
from mcp_synology.modules.packages.helpers import (
    Installed,
    installed_packages,
    need_catalog,
    read_installed,
)
from mcp_synology.modules.packages.names import refuse_empty, resolve

if TYPE_CHECKING:
    from mcp_synology.core.client import DsmClient
    from mcp_synology.modules.packages.helpers import Catalog

_NOT_ADMIN = 105
# Raised before anything reached DSM (as Storage's `NOT_SENT`; #442 tracks one for every module).
_NOT_SENT = (
    httpx.ConnectError,
    httpx.ConnectTimeout,
    httpx.PoolTimeout,
    httpx.ProxyError,
    httpx.UnsupportedProtocol,
    httpx.LocalProtocolError,
)
# A stop or an uninstall answers only once it's done (up to 13 s with one container; DSM's own
# page waits an hour), so it gets nearly the whole call.
_SLOW = 40.0
# States in which DSM is already at work on the package.
BUSY = frozenset({"starting", "stopping", "installing", "upgrading", "uninstalling"})


class PackageCall:
    """One write tool's call: its name in replies, the client and its time budget."""

    def __init__(self, client: DsmClient, operation: str) -> None:
        self.client = client
        self.operation = operation
        self.deadline = CallDeadline()

    def refuse(
        self,
        why: str,
        suggestion: str,
        *,
        code: ErrorCode = ErrorCode.INVALID_PARAMETER,
        retryable: bool = False,
        **details: Any,
    ) -> NoReturn:
        error_response(
            code,
            f"{self.operation} failed: {why}",
            retryable=retryable,
            suggestion=suggestion,
            **details,
        )

    async def installed(self) -> list[Installed]:
        return await self.deadline.cut(installed_packages(self.client, self.operation))

    async def catalog(self) -> Catalog:
        """Synology's catalog as it is now. The NAS's saved copy isn't enough to change anything
        by: it can't say what's up to date, and nothing can be downloaded."""
        catalog = await self.deadline.cut(need_catalog(self.client, self.operation))
        if catalog.saved:
            self.refuse(
                "the NAS couldn't get the current catalog from Synology, or took too long. "
                "Nothing was changed.",
                "Check the NAS's internet connection and DNS settings, then try again.",
                code=ErrorCode.UNAVAILABLE,
                retryable=True,
            )
        return catalog

    async def find(self, package: str) -> tuple[Installed, list[Installed]]:
        """The installed package the caller means, and every installed one."""
        refuse_empty(self.operation, package)
        installed = await self.installed()
        names = {p.id: p.name for p in installed}
        # Resolved before anything is sent: DSM answers success for a package that isn't there.
        found = resolve(self.operation, package, names, None)
        return next(p for p in installed if p.id == found), installed

    async def again(self, package: str) -> Installed | None:
        """The package as it's now installed, or None. The errors are raised as they are: what
        a failed read means depends on whether DSM already has the change (``unread``)."""
        now = await self.deadline.cut(read_installed(self.client))
        return next((p for p in now if p.id == package), None)

    def unread(self, error: SynologyError | httpx.TransportError, question: str) -> NoReturn:
        """DSM accepted the change, and the read that would confirm it failed: never the change's
        own failure (#788's class), nor retryable."""
        late = isinstance(error, httpx.TransportError)
        self.refuse(
            f"DSM accepted it, but the installed packages couldn't be read afterward "
            f"({type(error).__name__ if late else str(error).rstrip('.')}), "
            f"so it isn't known whether {question}.",
            "Look with list_packages before trying again.",
            code=ErrorCode.TIMEOUT if late else ErrorCode.UNAVAILABLE,
        )

    def refuse_busy(self, package: Installed) -> None:
        state = package.state.partition(",")[0]
        if state in BUSY:
            self.refuse(
                f"{package.name} is {state}. DSM is still at work on it, and nothing was sent.",
                "Try again shortly: get_package shows when it's done.",
                code=ErrorCode.UNAVAILABLE,
                retryable=True,
            )

    async def send(
        self, api: str, method: str, params: dict[str, str], *, version: int = 1
    ) -> dict[str, Any]:
        """One call, its DSM errors raised as they are."""
        if api not in self.client.apis:
            self.refuse(
                f"{api} isn't available on this NAS.",
                "These tools need DSM 7.1 or later.",
                code=ErrorCode.API_NOT_FOUND,
            )
        return as_dict(
            await self.deadline.cut(
                self.client.request(api, method, version=version, params=params, read_timeout=_SLOW)
            )
        )

    def refuse_non_admin(self) -> NoReturn:
        self.refuse(
            "changing packages needs a DSM administrator account.",
            "Configure this connection with a DSM administrator account.",
            code=ErrorCode.PERMISSION_DENIED,
        )

    def allowed(self, package: Installed, field: str) -> bool:
        """``startable`` or ``ctl_uninstall``: whether Package Center has the button. DSM leaves
        both out of an ordinary account's list."""
        if field not in package.more:
            self.refuse_non_admin()
        return package.more[field] is True

    def fail(self, error: SynologyError, done: str = "") -> NoReturn:
        """``done``: what this call already did, which the error mustn't leave out."""
        if error.code == _NOT_ADMIN and not done:
            self.refuse_non_admin()
        if done:
            advice = error.suggestion
            self.refuse(
                f"{str(error).rstrip('.')}.{done}",
                (check_first(advice) if error.may_have_applied else advice)
                or "Look at the packages with list_packages before trying again.",
                code=error.error_code,
            )
        synology_error_response(self.operation, error)

    @staticmethod
    def never_sent(error: httpx.TransportError) -> bool:
        return isinstance(error, _NOT_SENT) or during_relogin(error)

    def unanswered(self, error: httpx.TransportError, package: str, done: str = "") -> NoReturn:
        """No answer to a change that DSM may have got; ``done`` as in ``fail``."""
        if not done and self.never_sent(error):
            raise error  # never reached DSM: the server's own "unavailable"
        self.refuse(
            f"DSM hasn't answered ({type(error).__name__}). It may still be at work on "
            f"{package}, or be done.{done}",
            "Look at the package with get_package before trying again.",
            code=ErrorCode.TIMEOUT,
        )
