"""Logging in to the NAS to check the credentials, with a 2FA code when it asks for one."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Any

import click

from mcp_synology.cli.check import exit_on_connection_failure
from mcp_synology.cli.output import say

if TYPE_CHECKING:
    from collections.abc import Callable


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


async def _attempt_login(
    client: Any,
    username: str,
    password: str,
) -> dict[str, Any]:
    """Attempt DSM login, handling 2FA if required. It writes nothing to the keyring.

    Returns dict with 'success' bool, and optionally 'sid' and, on 2FA success, 'device_id' for
    the caller to store with the rest (#454).
    """
    from mcp_synology.core.errors import NOT_DSM_HINT, DsmHttpError, DsmReplyError, SynologyError

    result: dict[str, Any] = {"success": False}
    device_id: Any = None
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
                return result
        else:
            _login_failed(e)
            return result
    except OSError as e:
        _login_failed(e)
        return result

    # Without a session it isn't a login, whatever the reply says, so nothing gets stored (#454).
    sid = data.get("sid") if isinstance(data, dict) else None
    if not isinstance(sid, str) or not sid.strip():
        say(
            f"Login failed: the server's reply had no session ID. {NOT_DSM_HINT}",
            fg="red",
            err=True,
        )
        return result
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
        return result
    say("Login successful!", fg="green")
    if device_id:
        result["device_id"] = device_id
    result["success"] = True
    result["sid"] = sid
    return result


async def _connect_and_login(
    config: Any,
    username: str,
    password: str,
    store: Callable[[str | None], bool],
    verbose: bool,
) -> dict[str, Any]:
    """Connect to NAS, validate login, store the credentials, fetch hostname. Returns result dict.

    ``store`` runs right after the login succeeds. The hostname only suggests an alias, so a failed
    read costs that and nothing else: the login worked, and its code is spent."""
    from mcp_synology.core.client import DsmClient
    from mcp_synology.core.config.models import AppConfig

    if not isinstance(config, AppConfig):
        raise RuntimeError("Expected AppConfig instance")
    if config.connection is None:
        raise RuntimeError("Config missing connection settings")

    protocol = "https" if config.connection.https else "http"
    base_url = f"{protocol}://{config.connection.host}:{config.connection.port}"

    result: dict[str, Any] = {"success": False}

    with exit_on_connection_failure(base_url, config.connection.host, note="Nothing was changed."):
        async with DsmClient(
            base_url=base_url,
            verify_ssl=config.connection.verify_ssl,
            tls_fingerprint=config.connection.tls_fingerprint,
            tls_ca_file=config.connection.tls_ca_file,
            timeout=config.connection.timeout,
        ) as client:
            await client.query_api_info()

            login_result = await _attempt_login(client, username, password)
            if not login_result["success"]:
                if client.sid:
                    await _logout(client)
                return result

            # The logout runs whatever happens here, so a timeout, a dropped connection or an
            # interrupt doesn't leave the session open (#404).
            try:
                result["keyring_ok"] = store(login_result.get("device_id"))
                try:
                    dsm_info = await client.fetch_dsm_info()
                except Exception as e:  # noqa: BLE001 - a bad reply too; only the type is shown
                    logger.debug("Hostname read failed", exc_info=True)
                    say(f"Couldn't read the NAS's hostname ({type(e).__name__}).")
                    dsm_info = {}
            finally:
                await _logout(client)
            nas_hostname = dsm_info.get("hostname") or ""
            if nas_hostname:
                result["hostname"] = nas_hostname
            dsm_version = dsm_info.get("version_string", "")
            if dsm_version:
                result["dsm_version"] = dsm_version

            result["success"] = True

    return result


async def _setup_login(
    config: object, username: str, password: str, store: Callable[[str | None], bool]
) -> dict[str, Any]:
    """Attempt login during setup, handle 2FA if needed, then store the credentials."""
    from mcp_synology.core.client import DsmClient
    from mcp_synology.core.config.models import AppConfig

    if not isinstance(config, AppConfig):
        raise RuntimeError("Expected AppConfig instance")
    if config.connection is None:
        raise RuntimeError("Config missing connection settings")

    protocol = "https" if config.connection.https else "http"
    base_url = f"{protocol}://{config.connection.host}:{config.connection.port}"

    with exit_on_connection_failure(base_url, config.connection.host, note="Nothing was changed."):
        async with DsmClient(
            base_url=base_url,
            verify_ssl=config.connection.verify_ssl,
            tls_fingerprint=config.connection.tls_fingerprint,
            tls_ca_file=config.connection.tls_ca_file,
            timeout=config.connection.timeout,
        ) as client:
            await client.query_api_info()

            login_result = await _attempt_login(client, username, password)
            if not login_result["success"]:
                if client.sid:
                    await _logout(client)
                return {"success": False}

            # Logout, best effort as in _connect_and_login: the login worked (#404).
            try:
                keyring_ok = store(login_result.get("device_id"))
            finally:
                await _logout(client)
            return {"success": True, "keyring_ok": keyring_ok}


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
