"""The DSM client every module shares, and the update check that runs beside it."""

from __future__ import annotations

import asyncio
import logging
import signal
import stat
import time
from typing import TYPE_CHECKING, Any

import anyio
import httpx

from mcp_synology import __version__
from mcp_synology.core.auth import (
    AuthManager,
    LoginRefusals,
    credentials_fingerprint,
    resolve_credentials,
)
from mcp_synology.core.client import DsmClient
from mcp_synology.core.errors import detached_copy
from mcp_synology.server.errors import _unreachable_error
from mcp_synology.server.registry import module_api_names

if TYPE_CHECKING:
    from collections.abc import Callable

    from mcp_synology.core.config import AppConfig

logger = logging.getLogger(__name__)

# How long shutdown waits for DSM to answer the logout (#402).
LOGOUT_TIMEOUT = 5.0

# A tool call starts the update check again a day after the last one finished (#785; the
# day is cli.version's _VERSION_CHECK_INTERVAL, the same one PyPI is asked at): an MCP client
# keeps the server running across chats for days. After a check that couldn't reach PyPI,
# an hour, as the state file's `version_check_failed_at` allows.
UPDATE_RETRY_INTERVAL = 3600.0


def _late_check_result(future: asyncio.Future[Any]) -> None:
    """Retrieve a background update check's late result, logging an error at DEBUG."""
    if future.cancelled():
        return
    exc = future.exception()
    if exc is not None:
        logger.debug("Update check failed after its wait ended: %r", exc)


def _timestamp(value: object) -> float | None:
    """A state file's ISO time as a POSIX timestamp; None when missing or unreadable."""
    from datetime import datetime

    try:
        return datetime.fromisoformat(str(value)).timestamp() if value else None
    except ValueError:
        return None


def _iso(timestamp: float | None) -> str:
    from datetime import UTC, datetime

    if timestamp is None:
        return "unknown"
    try:
        return datetime.fromtimestamp(timestamp, tz=UTC).isoformat(timespec="seconds")
    except (ValueError, OverflowError, OSError):  # a corrupt state file's year 9999 and up
        return "unknown"


def _startup_update_notice(config: AppConfig) -> tuple[str, str] | None:
    """A security release the last check found, for the server instructions (#314).

    Read from the global state's cache (no network call, so startup isn't delayed). Only
    a security release goes in the instructions: an MCP client keeps a server running
    across chats, so the instructions reach every chat until the client restarts, which
    is right for a security release (announced every session anyway) and too often for
    an ordinary one (once a week, through a tool result). Returns ``(version, notice)``,
    or None when there's nothing to add or ``update_notices`` is ``off``.
    """
    if not config.check_for_updates or config.update_notices == "off":
        return None
    from mcp_synology.cli import _load_global_state
    from mcp_synology.cli.version import _cached_update, update_notice

    state = _load_global_state()
    latest = _cached_update(state)
    if latest is None or not state.get("latest_is_security"):
        return None
    if state.get("latest_known_version") != latest:
        return None
    return latest, update_notice(latest, security=True)


class SharedClientManager:
    """Manages the shared DSM client lifecycle across all modules.

    Handles lazy initialization, authentication, session cleanup,
    and update notice delivery.
    """

    def __init__(self, config: AppConfig) -> None:
        self._config = config
        self._client: DsmClient | None = None
        self._auth: AuthManager | None = None
        self._update_notice: str | None = None
        self._pending_version: str | None = None
        self._pending_security = False
        self._pending_at = 0.0
        # The security release this process last announced (in the instructions or a
        # result) and when: said again at most daily in a long-running process (#785).
        # Ordinary releases follow the connection's weekly record in the global state.
        self._security_said: tuple[str, float] | None = None
        self._bg_task: asyncio.Task[None] | None = None
        # When the last update check finished (wall time), whether it reached PyPI, and
        # when any process last got PyPI's answer (the state's `last_version_check`), for
        # the daily re-check (#785).
        self._check_finished: float | None = None
        self._check_failed = False
        self._pypi_checked: float | None = None
        # The last security notice delivered, and when (wall time), and the check's executor
        # future, which may outlive its 10 s wait (#787 pre-QA r5).
        self._delivered: tuple[str, float] | None = None
        self._key: str | None = None  # _connection_key's, worked out once
        self._check_future: asyncio.Future[Any] | None = None
        self._claiming: set[str] = set()  # security versions whose claim is in flight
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
            self._login_refusals.check(credentials_fingerprint(*resolve_credentials(self._config)))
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

    def start_update_check(self) -> None:
        """Start the background update check (from the server's lifespan, #314).

        It used to start on the first DSM login, so a session's first tool result could
        never carry the notice, and a session that never called a tool never checked.
        """
        if self._config.check_for_updates and self._bg_task is None:
            try:
                self._connection_key()  # worked out now, at startup, not on a tool call
            except Exception:  # noqa: BLE001 - never stop the server over a notice's key
                logger.debug("Couldn't work out the connection's key yet", exc_info=True)
            self._run_update_check()

    def _run_update_check(self) -> None:
        self._check_finished = None
        self._bg_task = asyncio.create_task(self._bg_update_check())

    def recheck_if_stale(self) -> None:
        """Start the update check again a day after the last one finished (#785).

        Called on every tool call. The lifespan's check ran once per process, and an MCP
        client keeps the process across chats for days, so a release published after it
        started was never seen until the client restarted. No timer: an idle server doesn't
        check. Not before the lifespan's own check, and never beside a running one. A check
        that couldn't reach PyPI is tried again after an hour, as the state file allows.
        Also a day after any process last got PyPI's answer, which may be well before this
        process's own last check (that one then read the cache), so the server is never
        more than about a day behind PyPI. Wall time, not ``time.monotonic()``, which stops
        while the machine sleeps: a laptop's client would otherwise wait days of calendar
        time.
        """
        from mcp_synology.cli.version import _VERSION_CHECK_INTERVAL

        if self._check_finished is None or self._bg_task is None or not self._bg_task.done():
            return
        if self._check_future is not None and not self._check_future.done():
            # A thread from a timed-out check is still blocked (most likely on global.yaml's
            # lock): don't add another. Checks resume once it ends.
            logger.debug("Update check skipped: the last one's thread is still running")
            return
        next_at = self._next_check_at(_VERSION_CHECK_INTERVAL)
        now = time.time()
        # A clock set back past the last check would hold every check off until it caught
        # up again: treat it as due.
        if now >= next_at or now < self._check_finished:
            self._run_update_check()

    def _next_check_at(self, day: float) -> float:
        """When a tool call next starts the update check (#785): an hour after a check that
        couldn't reach PyPI, else a day after this process's last check, after any process
        last got PyPI's answer, or after this process last announced a security release
        (while that's still after its own last check), whichever comes first. The last: a
        check that read a cache refreshed by another process can come too early to repeat
        the release, and the next would otherwise wait a whole day more (#785 pre-QA r4).
        Only while it's ahead: a notice more than a day old that the last check didn't
        repeat (a later ordinary release, or `update_notices: security`) would otherwise
        make every tool call start a check (QA r1)."""
        finished = self._check_finished or time.time()
        if self._check_failed:
            return finished + UPDATE_RETRY_INTERVAL
        at = finished + day
        if self._pypi_checked is not None:
            at = min(at, self._pypi_checked + day)
        if self._security_said is not None and self._security_said[1] + day > finished:
            at = min(at, self._security_said[1] + day)
        return at

    def _connection_key(self) -> str:
        """This connection, for its weekly announcement (#785): its config file and its
        effective ``instance_id``.

        Not ``instance_id`` alone: configs for one account at different permission tiers
        share it (it names the keyring entry), and one of them would silence the others.
        Not the file alone either: connections sharing one file and told apart by
        environment variables (``SYNOLOGY_HOST``, ``SYNOLOGY_INSTANCE_ID``) would. Without
        a config file (environment variables only), ``instance_id`` and the alias.
        Connections that differ only in ``SYNOLOGY_USERNAME`` still share it.
        """
        if self._key is None:
            # Worked out once: it reads the file system, and the tool-call path asks for it
            # on the event loop (#787 pre-QA r7).
            self._key = self._work_out_connection_key()
        return self._key

    def _work_out_connection_key(self) -> str:
        config = self._config
        path = config._source_path
        if path is None:
            return f"{config.instance_id}/{config.display_name}"
        try:
            # Absolute, so a relative --config names one file, not every file of that name
            # in whatever folder a client starts the server in. A regular file is resolved
            # too, so one reached through `..` or a symbolic link is one connection (#787
            # pre-QA r6); a pipe (`--config <(...)`) isn't, or every launch would get a new
            # /proc/<pid>/fd/pipe:[...] key (pre-QA r7).
            regular = stat.S_ISREG(path.stat().st_mode)
        except OSError:
            regular = False
        try:
            shown = str(path.resolve() if regular else path.absolute())
        except (OSError, RuntimeError):  # the working folder is gone; a symbolic-link loop
            shown = str(path)
        return f"{shown}#{config.instance_id}"

    async def take_update_notice(self) -> str:
        """The pending update notice, once, as a footer (#314).

        Every server process checks on its own; the announcement is claimed under the
        global-state lock here, at delivery, so for each connection (#785) only the first
        process to deliver an ordinary release says it, once a week (a security release is
        always claimed). A process that loses the claim says nothing.
        """
        from mcp_synology.cli.version import claim_announcement

        notice, self._update_notice = self._update_notice, None
        # Read before the await: a check can finish during the claim and queue a notice of
        # its own, whose fields these are by then (#787 pre-QA r9).
        version, security, queued_at = (
            self._pending_version,
            self._pending_security,
            self._pending_at,
        )
        if not notice or not version:
            return ""
        if security:
            # Seen by a check finishing during the claim, which then doesn't queue this
            # version again for another call to deliver (#787 pre-QA r11).
            self._claiming.add(version)
        try:
            claimed = await asyncio.to_thread(claim_announcement, version, self._connection_key())
        except BaseException:
            # Not delivered: keep it for the next result, unless a check queued one since
            # (its queue time differs), which another call may already have delivered (#787
            # pre-QA r9, r10). (A call canceled mid-claim may still have recorded it; that
            # costs one weekly slot, not a repeat.)
            if self._update_notice is None and self._pending_at == queued_at:
                self._update_notice = notice
            raise
        finally:
            self._claiming.discard(version)
        # Not over a newer notice another call delivered during this claim (pre-QA r11).
        if security and (self._security_said is None or self._security_said[1] <= queued_at):
            # The time of the check that queued it, not of delivery: the daily re-check is
            # timed from checks, and a late first tool call would push the next day's
            # notice past that day's check (#785 pre-QA r3).
            self._security_said = (version, queued_at)
            self._delivered = (version, time.time())
            # A check finishing during the claim may have queued this version again: it's
            # said now, so drop that copy, or the next result says it twice (pre-QA r10).
            if self._update_notice is not None and self._pending_version == version:
                self._update_notice = None
        return f"\n\n---\n{notice}" if claimed else ""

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
        and bounded by ``LOGOUT_TIMEOUT`` so a NAS that doesn't answer can't hold up exit.
        """
        auth, client = self._auth, self._client
        self._auth = self._client = None
        if self._bg_task is not None and not self._bg_task.done():
            self._bg_task.cancel()
        with anyio.CancelScope(shield=True):
            if auth is not None:
                with anyio.move_on_after(LOGOUT_TIMEOUT) as scope:
                    try:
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
                        "DSM didn't answer the logout within %g s on shutdown; the session "
                        "stays open until DSM's session timeout.",
                        LOGOUT_TIMEOUT,
                    )
            if client is not None:
                await client.__aexit__(None, None, None)

    async def _bg_update_check(self) -> None:
        """Background update check: log a newer version, and queue the notice (#314).

        A newer version is logged at WARNING (the client's MCP server log). The notice
        is queued for the next tool result when this connection's ``update_notices``
        wants it (``all``, or ``security`` for a security release) and the connection's
        once-a-week cooldown allows it, so a long-running process repeats an ordinary
        release weekly (#785); a security release is announced in the instructions or a
        result, and again at most daily in a long-running process (#785).
        ``take_update_notice`` claims it at delivery, so a connection's several processes
        don't each say it (#785). When it finishes, it
        records the time and whether PyPI answered, for ``recheck_if_stale``.

        Closes #39. Two pre-fix gaps:

        1. The `(OSError, ValueError, KeyError)` handler used a bare `pass`,
           so a failed PyPI check (DNS down, malformed version string,
           state-file KeyError) left no breadcrumb anywhere — even with
           `SYNOLOGY_LOG_LEVEL=debug`. Now logs at DEBUG with `exc_info=True`
           so the actual exception type, message, and traceback land in
           verbose output.

        2. The `run_in_executor()` call was unbounded. The inner
           `urlopen(timeout=5)` covered the socket, but a thread stuck after
           `urlopen` returned (pathological YAML parsing, slow disk) would
           keep this coroutine alive forever and delay session shutdown.
           Now wrapped in `asyncio.timeout(10)`; on timeout we log at DEBUG
           and exit cleanly so the tool flow is never blocked.
        """
        self._check_failed = True
        try:
            await self._update_check_once()
        finally:
            self._check_finished = time.time()

    async def _update_check_once(self) -> None:
        try:
            from mcp_synology.cli.version import (
                _VERSION_CHECK_INTERVAL,
                _should_announce,
                refresh_update_check,
                update_notice,
            )

            loop = asyncio.get_running_loop()

            # Run the blocking check in a thread, bounded so a stuck executor (slow
            # socket, slow YAML parse, hung disk) can't keep this coroutine alive
            # forever. PyPI (5 s) and GitHub (3 s) have their own timeouts; 10 s is the
            # margin for the rest. The synchronous fcntl.flock stays inside the thread,
            # never spanning an `await`, and the network calls run outside it.
            connection = self._connection_key()

            def _check() -> tuple[str | None, bool, bool, bool, float | None]:
                result, sec, gstate = refresh_update_check()
                answered = _timestamp(gstate.get("last_version_check"))
                return (
                    result,
                    sec,
                    bool(result) and _should_announce(gstate, str(result), connection=connection),
                    # Set when PyPI didn't answer a due check, cleared when it did. A stamp
                    # beside an answer under a day old doesn't count: 0.12.1 and older wrote
                    # one after a forced check, for instance (#787 pre-QA r9).
                    bool(gstate.get("version_check_failed_at"))
                    and (answered is None or time.time() - answered >= _VERSION_CHECK_INTERVAL),
                    answered,
                )

            started = time.time()
            # Kept, and waited for with asyncio.wait, which never cancels it: a timeout gives
            # up waiting, but the thread may still be blocked (a global.yaml lock another
            # process never releases), and recheck_if_stale won't start another beside it, so
            # hourly re-checks can't pile up threads in the default executor (#787 pre-QA r5).
            # Not asyncio.shield: on Python 3.14.4 (not 3.14.9) a shielded future failing after
            # its wait was canceled is logged at ERROR by shield itself (CI on #787).
            future = self._check_future = asyncio.ensure_future(loop.run_in_executor(None, _check))
            try:
                async with asyncio.timeout(10):
                    await asyncio.wait({future})
            except BaseException:
                # The wait timed out, or the server is shutting down and canceled it: the
                # thread may still raise, or may have failed in that same loop turn. Retrieve
                # its error either way (a done future runs the callback soon), or asyncio logs
                # "Future exception was never retrieved" at ERROR once the future is
                # collected (#787 pre-QA r6, r7, and the CI fix's review).
                future.add_done_callback(_late_check_result)
                raise
            latest, security, announce, failed, pypi = future.result()
            self._check_failed = failed
            self._pypi_checked = pypi
            # The finish isn't recorded yet: this is the check's own time, about now.
            logger.debug(
                "Update check: %s; newer version: %s; next check on a tool call from %s",
                "PyPI's last due check got no answer"
                if failed
                else "PyPI's last answer " + _iso(pypi),
                latest or "none",
                _iso(self._next_check_at(_VERSION_CHECK_INTERVAL)),
            )
            if latest:
                logger.warning(
                    "mcp-synology %s is available%s (running %s).",
                    latest,
                    ", a security release" if security else "",
                    __version__,
                )
                wanted = self._config.update_notices == "all" or (
                    security and self._config.update_notices == "security"
                )
                # A security release at most daily in one process (it's announced every
                # session); an ordinary one as the connection's weekly cooldown allows, so a
                # process running for weeks repeats it (#785). Only a security notice counts
                # as having said a security release: one first announced as ordinary (GitHub
                # hadn't answered yet) is announced again once it's known (#785 pre-QA r2).
                said = (
                    (
                        security
                        and self._security_said is not None
                        and self._security_said[0] == latest
                        # A negative age (the clock set back) isn't "said under a day ago".
                        and 0 <= time.time() - self._security_said[1] < _VERSION_CHECK_INTERVAL
                    )
                    or (
                        # Delivered while this check ran: an older check's notice, handed over
                        # by the tool call that started this one (#787 pre-QA r5).
                        security
                        and self._delivered is not None
                        and self._delivered[0] == latest
                        and self._delivered[1] >= started
                    )
                    or (security and latest in self._claiming)
                )
                if wanted and announce and not said:
                    self._update_notice = update_notice(latest, security=security)
                    self._pending_version = latest
                    self._pending_security = security
                    self._pending_at = time.time()
        except TimeoutError:
            # asyncio.timeout raises builtins.TimeoutError on 3.11+. Treat
            # as a non-event for the user-facing flow — they just don't
            # get an "update available" notice this session.
            logger.debug("Update check timed out after 10s; skipping notice", exc_info=True)
        except Exception:  # noqa: BLE001 - best-effort; see below
            # Closes #39: surfaces the actual exception under
            # `SYNOLOGY_LOG_LEVEL=debug`. Update check is best-effort, so
            # we still don't propagate — the tool flow runs fine without
            # an update notice. Any exception, not only OSError, ValueError and KeyError:
            # with the hourly re-check (#785), one left unretrieved in the replaced task
            # would make asyncio log an ERROR traceback every hour.
            logger.debug("Update check failed", exc_info=True)
