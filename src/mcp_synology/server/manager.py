"""The DSM client every module shares."""

from __future__ import annotations

import asyncio
import logging
import signal
from typing import TYPE_CHECKING

import anyio
import httpx

from mcp_synology.core.auth import (
    AuthManager,
    LoginRefusals,
    credentials_fingerprint,
    resolve_credentials,
)
from mcp_synology.core.client import DsmClient
from mcp_synology.core.errors import detached_copy
from mcp_synology.core.keyring_threads import keyring_off_the_loop
from mcp_synology.server.errors import _unreachable_error
from mcp_synology.server.registry import module_api_names

if TYPE_CHECKING:
    from collections.abc import Callable

    from mcp_synology.core.config.models import AppConfig

logger = logging.getLogger(__name__)

# How long shutdown waits for a re-login under way (#850) and DSM's answer to the logout (#402).
LOGOUT_TIMEOUT = 5.0


class SharedClientManager:
    """Manages the shared DSM client lifecycle across all modules.

    Handles lazy initialization, authentication and session cleanup.
    """

    def __init__(self, config: AppConfig) -> None:
        self._config = config
        self._client: DsmClient | None = None
        self._auth: AuthManager | None = None
        # Re-auth callbacks queued by modules during sync `register()` — flushed
        # to the AuthManager once it's lazily created in `get_client`. Modules
        # use `subscribe_on_reauth` to register cache invalidators (see #37).
        self._pending_reauth_callbacks: list[Callable[[], None]] = []
        # Parallel first tool calls build one client and log in once (#359); calls that
        # were waiting when that failed get its error rather than each trying again.
        self._init_lock = asyncio.Lock()
        self._init_attempts = 0
        self._init_failure: Exception | None = None
        # Kept across failed first logins, so refused credentials aren't sent again (#447).
        self._login_refusals = LoginRefusals()

    async def get_client(self) -> DsmClient:
        """Lazily initialize and return the DSM client."""
        if self._client is None:
            attempt = self._init_attempts
            async with self._init_lock:
                if self._client is None:
                    if self._init_attempts != attempt and self._init_failure is not None:
                        raise detached_copy(self._init_failure) or self._init_failure
                    self._init_failure = None
                    try:
                        await self._init_client()
                    except Exception as e:
                        self._init_failure = detached_copy(e)
                        raise
                    finally:
                        self._init_attempts += 1
        if self._client is None:
            raise RuntimeError("Client initialization failed")
        return self._client

    async def _init_client(self) -> None:
        """Build the client, read the API list and log in; on failure leave nothing open."""
        if self._login_refusals.any:
            # Answer credentials DSM already refused without contacting DSM at all (#447).
            credentials = await keyring_off_the_loop(resolve_credentials, self._config)
            self._login_refusals.check(credentials_fingerprint(*credentials))
        conn = self._config.connection
        if conn is None:
            raise RuntimeError("Server started without connection config")
        protocol = "https" if conn.https else "http"
        base_url = f"{protocol}://{conn.host}:{conn.port}"
        client = DsmClient(
            base_url=base_url,
            verify_ssl=conn.verify_ssl,
            tls_fingerprint=conn.tls_fingerprint,
            tls_ca_file=conn.tls_ca_file,
            timeout=conn.timeout,
        )
        await client.__aenter__()
        try:
            await client.query_api_info(module_api_names(self._config))
            auth = AuthManager(self._config, client, self._login_refusals)
            await auth.login()
        except BaseException as e:
            # Don't leak the half-open client; the next call starts fresh.
            await client.__aexit__(None, None, None)
            if isinstance(e, httpx.TransportError):
                _unreachable_error(base_url, conn.timeout, e)
            raise

        # Flush any reauth callbacks that modules queued during sync
        # `register()` (before the AuthManager existed).
        for cb in self._pending_reauth_callbacks:
            auth.add_on_reauth_callback(cb)
        self._pending_reauth_callbacks.clear()

        self._client = client
        self._auth = auth

    def subscribe_on_reauth(self, cb: Callable[[], None]) -> None:
        """Register an on-reauth callback at any point in the lifecycle.

        Safe to call from sync `register()` before the AuthManager exists —
        the callback is queued and forwarded once the manager comes up.
        Subsequent calls (e.g. after `get_client`) attach directly.
        """
        if self._auth is not None:
            self._auth.add_on_reauth_callback(cb)
        else:
            self._pending_reauth_callbacks.append(cb)

    def install_signal_handlers(self) -> None:
        """Turn SIGTERM and SIGINT into SystemExit, so the event loop unwinds through the
        server's lifespan, whose teardown logs out of DSM (``aclose``)."""

        def _signal_handler(signum: int, _frame: object) -> None:
            logger.debug("Received signal %d, shutting down", signum)
            raise SystemExit(128 + signum)

        signal.signal(signal.SIGTERM, _signal_handler)
        signal.signal(signal.SIGINT, _signal_handler)

    async def aclose(self) -> None:
        """Log out of DSM and close the HTTP client, from the running event loop (#402).

        Called from the server's lifespan teardown. It used to run at atexit, where
        asyncio can no longer resolve a host ("cannot schedule new futures after
        interpreter shutdown"), so the logout never completed and each exit left its DSM
        session open until DSM's own timeout. Shielded so a cancelled run still logs out,
        and bounded by ``LOGOUT_TIMEOUT``, a re-login under way included, so a NAS that doesn't
        answer can't hold up exit.
        """
        auth, client = self._auth, self._client
        self._auth = self._client = None
        with anyio.CancelScope(shield=True):
            if auth is not None:
                with anyio.move_on_after(LOGOUT_TIMEOUT) as scope:
                    try:
                        if client is not None:
                            await client.finish_relogin()
                        await auth.logout(raise_errors=True)
                    except Exception as e:  # noqa: BLE001 - logged; exit must go on
                        logger.warning(
                            "Couldn't log out of DSM on shutdown (%s: %s); the session "
                            "stays open until DSM's session timeout.",
                            type(e).__name__,
                            e,
                        )
                if scope.cancelled_caught:
                    logger.warning(
                        "Couldn't log out of DSM within %g s on shutdown; the session "
                        "stays open until DSM's session timeout.",
                        LOGOUT_TIMEOUT,
                    )
            if client is not None:
                await client.__aexit__(None, None, None)
