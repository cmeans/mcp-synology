"""The security warnings a config gives, shown at any log level."""

from __future__ import annotations

import ipaddress
import logging
import os
import urllib.request
from typing import TYPE_CHECKING

import httpx

from mcp_synology.core.errors import CHECK_COMMAND, SETUP_COMMAND, SETUP_NEW_CONFIG

if TYPE_CHECKING:
    from mcp_synology.core.config.models import AppConfig, ConnectionConfig

logger = logging.getLogger(__name__)


def _warn_always(msg: str) -> None:
    """Log ``msg`` as a WARNING even when the log level would hide it (#533).

    For security warnings only: `SYNOLOGY_LOG_LEVEL=error` used to hide that HTTPS was
    off, so `SYNOLOGY_HTTPS=off` turned it off without a word. `Logger.handle` skips the
    level check, so the record still goes through the handlers in the usual format. While
    the config loads, where these are logged, that's stderr and the CLI's early-records
    buffer, which replays them into `logging.file` once it's open, whatever the level
    (`show_always`; `cli/logging_.py`, #511 PR 3).
    """
    logger.handle(
        logger.makeRecord(
            logger.name,
            logging.WARNING,
            "(unknown file)",
            0,
            msg,
            (),
            None,
            extra={"show_always": True},
        )
    )


def _no_proxy_covers(entry: str, target: httpx.URL) -> bool:
    """Whether httpx lets this `NO_PROXY` entry send `target` direct. Its rules, not the standard
    library's: `.nas.home` leaves `nas.home` on the proxy, and an entry can name a port or a
    scheme. An entry with no host or `*` as its host counts as no cover, though `https://` can
    replace httpx's proxy for that scheme, and so does one that can't be read: at worst a warning
    too many."""
    if "://" in entry:
        pattern = entry
    else:
        try:
            address = ipaddress.ip_address(entry.split("/")[0])
        except ValueError:
            address = None
        if address is None:
            pattern = f"all://{entry}" if entry.lower() == "localhost" else f"all://*{entry}"
        else:
            pattern = f"all://[{entry}]" if address.version == 6 else f"all://{entry}"
    try:
        url = httpx.URL(pattern)
        host = url.host  # decoding a bad `xn--` label raises idna's UnicodeError
    except (httpx.InvalidURL, UnicodeError):
        return False
    if host == "*" or url.scheme not in ("all", target.scheme):
        return False
    if url.port not in (None, target.port):
        return False
    if host.startswith("*."):
        return target.host.endswith(host[1:]) and target.host != host[1:]
    if host.startswith("*"):
        return target.host == host[1:] or target.host.endswith(f".{host[1:]}")
    return target.host == host


def _proxy_applies(conn: ConnectionConfig) -> bool:
    """Whether httpx would send requests to this host through a proxy from the environment or the
    system (#558): `trust_env` is on by default, so an MCP client's `env` block can route the
    login through one. httpx's own reading is private; a test compares this with it."""
    scheme = "https" if conn.https else "http"
    proxies = urllib.request.getproxies()
    if not (proxies.get(scheme) or proxies.get("all")):
        return False
    target = httpx.URL(f"{scheme}://{conn.host}:{conn.port}")
    entries = [entry.strip() for entry in proxies.get("no", "").split(",")]
    if "*" in entries:
        return False
    return not any(_no_proxy_covers(entry, target) for entry in entries if entry)


def _no_proxy_entry(host: str) -> str:
    """The `NO_PROXY` entry that sends this host direct. The host's own spelling can't always be
    it: httpx refuses `[fd00::1]` and `bücher.example` when it builds a client, and an `xn--` name
    stays on the proxy, as httpx compares the decoded form."""
    if host.startswith("["):
        return host[1:-1]
    if not host.isascii() or "xn--" in host.lower():
        return f"all://{host}"
    return host


def warn_if_proxied(conn: ConnectionConfig) -> None:
    """Warn when a proxy from the environment or the system applies to this NAS (#558), at any
    log level. Never its value: a proxy URL can hold a password."""
    if _proxy_applies(conn):
        _warn_always(
            "Requests to this NAS, the login included, go through a proxy set in the environment "
            "or the system (HTTP_PROXY, HTTPS_PROXY, ALL_PROXY). If that isn't intended, unset "
            f"it, or add {_no_proxy_entry(conn.host)} to NO_PROXY."
        )


def _emit_warnings(config: AppConfig) -> None:
    """Emit warnings for insecure or unusual config."""
    # A username alone isn't a secret (keyring password + config username is the
    # recommended setup), so only a password triggers the warning (#167).
    # At any log level, as the transport warnings below (pre-QA on #533).
    if config.auth.password:
        # Blank counts as unset (_merge_env_overrides): the password is then the file's.
        if (os.environ.get("SYNOLOGY_PASSWORD") or "").strip():
            _warn_always(
                "Password provided via the SYNOLOGY_PASSWORD environment variable. "
                f"Consider using {SETUP_NEW_CONFIG}, with --config <your config file> if you have "
                "one, to store it securely in the OS keyring.",
            )
        else:
            _warn_always(
                "Plaintext password found in config file. "
                f"Use {SETUP_COMMAND} to store credentials securely in the OS keyring.",
            )

    conn = config.connection
    if conn is not None:
        # WARNINGs, as the risk warrants (#193), shown at any log level: at
        # SYNOLOGY_LOG_LEVEL=error, `SYNOLOGY_HTTPS=off` used to turn HTTPS off with no
        # output at all (#533).
        if not conn.https:
            _warn_always(
                "HTTPS is disabled. Credentials will be sent in cleartext. "
                "Acceptable on a trusted LAN; to turn it on, see https://github.com/cmeans/mcp-synology/blob/main/docs/https.md",
            )
        if conn.https and not conn.verify_ssl:
            _warn_always(
                "SSL certificate verification is disabled: a machine pretending to be the NAS "
                "would get the password. To trust only the NAS's own certificate instead, "
                f"remove verify_ssl: false and run {CHECK_COMMAND}: it shows the certificate's "
                "fingerprint, to check and put in connection.tls_fingerprint.",
            )
        warn_if_proxied(conn)

    for name, mod in config.modules.items():
        if not mod.enabled:
            logger.info("Module %r is listed but disabled.", name)
