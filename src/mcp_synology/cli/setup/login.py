"""Logging in to the NAS to check the credentials, with a 2FA code when it asks for one."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

import click

from mcp_synology.cli.check import exit_on_connection_failure
from mcp_synology.cli.output import say

if TYPE_CHECKING:
    from mcp_synology.core.client import DsmClient
    from mcp_synology.core.config.models import AppConfig

logger = logging.getLogger(__name__)


def _usable_token(value: object) -> str | None:
    return value.strip() or None if isinstance(value, str) else None


def _login_failed(error: Exception) -> None:
    """Say why, what to do, and that a retry isn't free: each counts toward Auto Block (#454)."""
    say(f"Login failed: {error}", fg="red", err=True)
    code = getattr(error, "code", None)
    suggestion = getattr(error, "suggestion", None)
    # Those say to run setup, that a re-login will follow or that another session displaced this
    # one: none fits a login.
    if suggestion and code not in (403, 106, 107, 119):
        say(suggestion, err=True)
    if code in (400, 403, 404):
        say(
            "Each failed login counts toward DSM's Auto Block (on by default: 10 within 5 minutes "
            "blocks this computer's IP address), so verify the password or code before retrying.",
            err=True,
        )


@dataclass(frozen=True)
class Login:
    """What a login DSM accepted gave. Empty too when none was sent, for want of a keyring."""

    # The 2FA device token, when a code was asked for. A secret: not in the repr.
    device_id: str | None = field(default=None, repr=False)
    hostname: str = ""


async def _attempt_login(client: Any, username: str, password: str) -> Login | None:
    """Attempt DSM login, handling 2FA if required. It writes nothing to the keyring: a new
    device token is the caller's to store with the rest (#454). ``client`` has the session.
    None when it failed, which has been said."""
    from mcp_synology.core.errors import NOT_DSM_HINT, DsmHttpError, DsmReplyError, SynologyError

    device_id: str | None = None
    needs_token = False

    try:
        data = await client.request(
            "SYNO.API.Auth",
            "login",
            version=6,
            params={"account": username, "passwd": password, "format": "sid"},
            post_form=True,  # keeps the password out of the URL (#235)
        )
    except (DsmHttpError, DsmReplyError):
        raise  # not DSM's answer: exit_on_connection_failure says so
    except SynologyError as e:
        if e.code == 403:
            # 2FA required
            say("2FA is required. Enter the OTP code from your authenticator app.")
            otp_code = click.prompt("OTP code")
            try:
                data = await client.request(
                    "SYNO.API.Auth",
                    "login",
                    version=6,
                    params={
                        "account": username,
                        "passwd": password,
                        "otp_code": otp_code,
                        "enable_device_token": "yes",
                        "device_name": "MCPSynology",
                        "format": "sid",
                    },
                    post_form=True,
                )
                # Only this login asked for one.
                # `did` on a real DSM 7.1.1 and in DSM's guide; third parties report `device_id` on
                # some versions.
                if isinstance(data, dict):
                    device_id = _usable_token(data.get("did")) or _usable_token(
                        data.get("device_id")
                    )
                needs_token = True
            except (DsmHttpError, DsmReplyError):
                raise  # not DSM's answer: exit_on_connection_failure says so
            except (SynologyError, OSError) as e2:
                _login_failed(e2)
                return None
        else:
            _login_failed(e)
            return None
    except OSError as e:
        _login_failed(e)
        return None

    # Without a session it isn't a login, whatever the reply says, so nothing gets stored (#454).
    sid = data.get("sid") if isinstance(data, dict) else None
    if not isinstance(sid, str) or not sid.strip():
        say(
            f"Login failed: the server's reply had no session ID. {NOT_DSM_HINT}",
            fg="red",
            err=True,
        )
        return None
    client.sid = sid
    if needs_token and not device_id:
        # An account known to need a code, with nothing that would let the server skip it. Client
        # has the session, so the caller's logout still runs.
        say(
            "DSM accepted the code but sent no usable 2FA device token, so the server couldn't "
            "log in without a code. With a token from elsewhere, the server needs a config "
            "file plus SYNOLOGY_USERNAME, SYNOLOGY_PASSWORD and SYNOLOGY_DEVICE_ID. Please "
            "report your DSM version: https://github.com/cmeans/mcp-synology/issues",
            fg="red",
            err=True,
        )
        return None
    say("Login successful!", fg="green")
    return Login(device_id=device_id)


async def log_in(
    config: AppConfig, username: str, password: str, *, hostname: bool = False
) -> Login | None:
    """Log in to the config's NAS and out again: what the login gave, or None when DSM refused
    it or answered the API list query with an error, which has been said. Nothing is stored.

    ``hostname`` reads the NAS's name too. It only suggests an alias, so a failed read costs that
    and nothing else: the login worked, and its code is spent."""
    from mcp_synology.core.client import DsmClient

    connection = config.connection
    if connection is None:
        raise RuntimeError("Config missing connection settings")
    base_url = f"{'https' if connection.https else 'http'}://{connection.host}:{connection.port}"

    with exit_on_connection_failure(base_url, connection.host, note="Nothing was changed."):
        async with DsmClient(
            base_url=base_url,
            verify_ssl=connection.verify_ssl,
            tls_fingerprint=connection.tls_fingerprint,
            tls_ca_file=connection.tls_ca_file,
            timeout=connection.timeout,
        ) as client:
            if not await _query_api_info(client):
                return None
            # The logout runs whatever happens here, so a timeout, a dropped connection or an
            # interrupt doesn't leave the session open (#404).
            try:
                login = await _attempt_login(client, username, password)
                if login is not None and hostname:
                    login = replace(login, hostname=await _read_hostname(client))
                return login
            finally:
                if client.sid:
                    await _logout(client)


async def _query_api_info(client: DsmClient) -> bool:
    """The API list, read before the login: False when DSM answered it with an error code, which
    has been said, as `check` says it (#930). No session exists yet, so there's nothing to close.
    A reply that isn't DSM's, a proxy's or one too long raises on, for
    ``exit_on_connection_failure`` to report as `check` does."""
    from mcp_synology.core.errors import (
        DsmHttpError,
        DsmReplyError,
        RequestTooLongError,
        SynologyError,
    )

    try:
        await client.query_api_info()
    except (DsmHttpError, DsmReplyError, RequestTooLongError):
        raise
    except SynologyError as e:
        say(f"Error: DSM API query failed: {e}", fg="red", err=True)
        return False
    return True


async def _read_hostname(client: DsmClient) -> str:
    try:
        name = (await client.fetch_dsm_info()).get("hostname")
        return name if isinstance(name, str) else ""
    except Exception as e:  # noqa: BLE001 - a bad reply too; only the type is shown
        logger.debug("Hostname read failed", exc_info=True)
        say(f"Couldn't read the NAS's hostname ({type(e).__name__}).")
        return ""


async def _logout(client: Any) -> None:
    """Log out, best effort and bounded by serve's shutdown limit (``LOGOUT_TIMEOUT``).

    DSM ends the session on its own timeout, so a failure is only logged. The bound keeps
    a NAS that stopped answering (the reason a hostname read just timed out) from doubling
    setup's wait with the client's full timeout (#404, QA round 1 on #459).
    """
    from mcp_synology.server.manager import LOGOUT_TIMEOUT

    try:
        await asyncio.wait_for(
            client.request("SYNO.API.Auth", "logout", version=6, params={}), LOGOUT_TIMEOUT
        )
    except Exception as e:  # noqa: BLE001 - TimeoutError included; never fails setup
        logger.debug("Setup logout failed: %s: %s", type(e).__name__, e)
