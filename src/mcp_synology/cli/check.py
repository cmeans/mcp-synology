"""Check command: validate the config, then the stored credentials."""

from __future__ import annotations

import asyncio
import contextlib
import signal
import sys
from typing import TYPE_CHECKING

import click
import httpx

from mcp_synology.cli.logging_ import _init_early_logging
from mcp_synology.cli.output import say
from mcp_synology.cli.startup import escape_what_stdout_cant_encode, load_or_exit
from mcp_synology.core.errors import NOT_DSM_HINT
from mcp_synology.core.redaction import redact_urls

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

    from mcp_synology.core.config.models import AppConfig
    from mcp_synology.core.state import ApiInfoEntry
    from mcp_synology.core.tls import Probe


@click.command()
@click.option("-c", "--config", type=click.Path(), help="Path to config file")
@click.option("-v", "--verbose", is_flag=True, help="Enable debug logging")
def check(config: str | None, verbose: bool) -> None:
    """Validate the config, as serve does, then check the stored credentials can log in."""
    escape_what_stdout_cant_encode()
    _init_early_logging(verbose=verbose)

    app_config = load_or_exit(config, configure_logging=not verbose)

    from mcp_synology.server.validation import config_notices

    for notice in config_notices(app_config):
        say(f"Warning: {notice}", fg="yellow", err=True)

    # Before the login: someone running check because logins fail may be on an old
    # version (#314). `update_notices` doesn't apply here: a person asked.
    if app_config.check_for_updates:
        _report_update()

    say(f"Checking credentials for '{app_config.display_name}'...")
    asyncio.run(_check_login(app_config))


def _report_update() -> None:
    """Say so when a newer mcp-synology is out (#314): best-effort, never fails check."""
    from mcp_synology.cli.version import _check_and_describe_update

    try:
        notice = _check_and_describe_update()
    except Exception:  # noqa: BLE001 - an update notice must never fail check
        return
    if notice:
        say(notice, fg="yellow")


def _presented_certificate(host: str, port: int) -> Probe | None:
    """The certificate the NAS presents, read with a second handshake (#577): its fingerprint
    and whether httpx's CAs verify it; None when it can't be read. Unit tests replace this
    (tests/conftest.py), so no test reaches the network."""
    from mcp_synology.core.tls import probe_certificate

    # Blocking I/O inside asyncio.run, whose SIGINT handler only cancels the main task:
    # Ctrl-C would wait for the probe (as for _asked_to_send's prompt).
    previous = signal.signal(signal.SIGINT, signal.default_int_handler)
    try:
        probe = probe_certificate(host, port, timeout=10)
    except OSError:
        return None
    finally:
        signal.signal(signal.SIGINT, previous)
    return probe


def connection_failure_message(base_url: str, host: str, exc: BaseException) -> str:
    """One clean line for a NAS that can't be reached, instead of an httpx traceback (#191).

    httpx's transport errors aren't ``OSError``, and their text is often empty, so the
    exception type is named. A TLS verification failure sits in the exception chain as
    ``ssl.SSLCertVerificationError`` and gets its own advice.
    """
    text = redact_urls(str(exc))
    reason = f"{type(exc).__name__}: {text}" if text else type(exc).__name__
    from mcp_synology.core.tls import (
        CertificateChanged,
        NotSignedByCaFile,
        failure_advice,
        tls_failure,
    )

    if (failure := tls_failure(exc)) is not None:
        url = httpx.URL(base_url)
        port = url.port or (443 if url.scheme == "https" else 80)  # None for the default
        presented = None
        trusted_elsewhere = False
        if not isinstance(failure, CertificateChanged):
            probe = _presented_certificate(host, port)
            # One httpx's CAs verify: a CA-file user still needs its fingerprint to compare.
            if probe is not None and (not probe.verified or isinstance(failure, NotSignedByCaFile)):
                presented = probe.fingerprint
                trusted_elsewhere = probe.verified
        return failure_advice(
            host,
            failure,
            port=port,
            presented=presented,
            in_check=True,
            trusted_elsewhere=trusted_elsewhere,
        )
    # Connected, then no answer in time or the connection dropped: the NAS is there but
    # busy, so the host, port and https settings aren't the problem (#254).
    if isinstance(exc, httpx.ReadTimeout | httpx.WriteTimeout):
        return (
            f"{base_url} accepted the connection but didn't answer in time ({reason}). The NAS "
            "may be busy: try again shortly, or raise connection.timeout."
        )
    if isinstance(exc, httpx.ReadError | httpx.WriteError | httpx.RemoteProtocolError):
        return (
            f"{base_url} accepted the connection but dropped it ({reason}). The NAS may be "
            "busy or restarting: try again shortly."
        )
    return f"Can't connect to {base_url}: {reason}. Check the host, port and https settings."


def not_dsm_message(base_url: str, status: int | None) -> str:
    """One clean line for a server that answers but isn't DSM's API (QA R1 on #210).

    A wrong host or port often reaches some other web server: a 404 or 500, or a 200
    HTML page such as a router login. ``status`` is None when the reply wasn't JSON.
    """
    if status is None:
        return f"{base_url} didn't return a DSM API response (not JSON). {NOT_DSM_HINT}"
    message = f"{base_url} answered HTTP {status}, not a DSM API response."
    if status == 400 and base_url.startswith("http://"):
        # DSM's nginx answers plain HTTP sent to its HTTPS port (5001) with 400.
        message += " Plain HTTP sent to an HTTPS port gets 400; is https: true needed?"
    return f"{message} {NOT_DSM_HINT}"


@contextlib.contextmanager
def exit_on_connection_failure(base_url: str, host: str, *, note: str = "") -> Iterator[None]:
    """Turn a NAS that can't be reached, or a server that isn't DSM, into a red error
    line and exit 1 instead of a traceback (check and setup, #191)."""
    import httpx

    from mcp_synology.core.errors import DsmHttpError, DsmReplyError, RequestTooLongError

    try:
        yield
    except httpx.TransportError as e:
        message = connection_failure_message(base_url, host, e)
    except DsmHttpError as e:
        message = not_dsm_message(base_url, e.status)
    except RequestTooLongError as e:  # the API list's: a proxy's limit, not a wrong port (#929)
        message = f"{base_url} answered HTTP 414 (Request-URI Too Large). {e.suggestion}"
    except DsmReplyError:
        message = not_dsm_message(base_url, None)
    else:
        return
    say(f"Error: {message}", fg="red", err=True)
    if note:
        say(note, err=True)
    sys.exit(1)


def _stdin_is_a_terminal() -> bool:
    """False with stdin closed, as under cron or a service: `sys.stdin` is then None (QA round 4
    on #559)."""
    try:
        return sys.stdin is not None and sys.stdin.isatty()
    except ValueError:  # closed
        return False


def _asked_to_send(config: AppConfig, instance: str) -> bool:
    """Whether someone at a terminal says to send this entry's secrets. A pipe isn't someone, and
    one left open would wait forever. On stderr, so `check > log` still shows the question. asyncio
    holds Ctrl-C back from a blocking prompt until the second press, so it gets Python's handler
    here (pre-QA on #559)."""
    if not _stdin_is_a_terminal():
        # Says why, so a failing script or a model knows a person can settle it (QA round 4).
        say(
            f"Keyring entry {instance!r} doesn't say which NAS it's for, and this needs someone "
            "at a terminal to answer.",
            err=True,
        )
        return False
    connection = config.connection
    plain = "" if connection is not None and connection.https else " over plain HTTP"
    # With the port: two NAS behind one name are what this question is about (#562).
    host = f"{connection.host}:{connection.port}" if connection is not None else None
    previous = signal.signal(signal.SIGINT, signal.default_int_handler)
    try:
        return click.confirm(
            f"Keyring entry {instance!r} doesn't say which NAS it's for. Send its stored password "
            f"and any 2FA token to {host!r}{plain} and tie it to that NAS?",
            default=False,
            err=True,
        )
    except click.Abort:
        return False
    finally:
        signal.signal(signal.SIGINT, previous)


def _module_apis(config: AppConfig) -> list[str]:
    """The enabled modules' APIs, which the client logs at DEBUG with their versions."""
    from mcp_synology.server.registry import module_api_names

    return module_api_names(config)


def _report_api_requirements(config: AppConfig, apis: Mapping[str, ApiInfoEntry]) -> None:
    """Warn about each API an enabled module calls that this NAS doesn't offer (#910)."""
    from mcp_synology.server.registry import api_requirement_notices

    notices = api_requirement_notices(config, apis)
    for notice in notices:
        say(f"Warning: {notice}", fg="yellow", err=True)
    if not notices:
        say("Every API the enabled modules need is on this NAS.")


async def _check_login(config: object) -> None:
    """Validate credentials by attempting a login."""
    from mcp_synology.core.auth import (
        KEYRING,
        AuthManager,
        credential_sources,
        entry_left_unrecorded,
        host_this_login_would_record,
        how_to_record,
        own_instance_id_clause,
        refusal_advice,
    )
    from mcp_synology.core.client import DsmClient
    from mcp_synology.core.config.models import AppConfig

    if not isinstance(config, AppConfig):
        raise RuntimeError("Expected AppConfig instance")
    if config.connection is None:
        raise RuntimeError("Config missing connection settings")

    protocol = "https" if config.connection.https else "http"
    base_url = f"{protocol}://{config.connection.host}:{config.connection.port}"

    with exit_on_connection_failure(base_url, config.connection.host):
        async with DsmClient(
            base_url=base_url,
            verify_ssl=config.connection.verify_ssl,
            tls_fingerprint=config.connection.tls_fingerprint,
            tls_ca_file=config.connection.tls_ca_file,
            timeout=config.connection.timeout,
        ) as client:
            from mcp_synology.core.errors import (
                CredentialHostError,
                DsmHttpError,
                DsmReplyError,
                LoginRefusedError,
                RequestTooLongError,
                SynologyError,
            )

            try:
                await client.query_api_info(_module_apis(config))
            except (DsmHttpError, DsmReplyError, RequestTooLongError):
                raise  # not DSM's API, or a proxy's: exit_on_connection_failure says so
            except SynologyError as e:
                say(f"Error: DSM API query failed: {e}", fg="red", err=True)
                sys.exit(1)
            _report_api_requirements(config, client.apis)

            # On a full path nothing else stops this first send, so whose password it is has to be
            # asked here (QA round 3 on #559; maintainer, 2026-11-05). With no person at a terminal
            # to answer, nothing is sent.
            instance = config.instance_id or "default"
            first_use = host_this_login_would_record(config)
            if first_use:
                if not _asked_to_send(config, instance):
                    say(
                        f"Nothing was sent, and entry {instance!r} is unchanged. If these are "
                        f"another NAS's credentials, {own_instance_id_clause(config)}.",
                        fg="red",
                        err=True,
                    )
                    sys.exit(1)
            else:
                # This login wasn't asked about, so it can't record, even if the keyring answers
                # differently next time (a dismissed unlock dialog; pre-QA on #559).
                config._host_may_be_recorded = False

            auth = AuthManager(config, client)
            try:
                await auth.login()
                say("Authentication successful!", fg="green")
                # The upgrade advice sends people here to record it, so say whether it did.
                await auth.keyring_writes.wait()
                if auth.recorded_host:
                    say(f"Keyring entry {instance!r} is now recorded for {auth.recorded_host}.")
                elif entry_left_unrecorded(config):
                    say(
                        f"Keyring entry {instance!r} still has no recorded host and port: this "
                        f"login didn't use its password, or the host couldn't be recorded. "
                        f"{how_to_record(config)}."
                    )
                await auth.logout()
            except DsmReplyError:
                raise  # a login page, not DSM: exit_on_connection_failure says so
            except DsmHttpError as e:
                # Its own suggestion says to run check; this is check (QA round 1, #233).
                next_step = "Check the NAS, or the proxy in front of it, and try again."
                message = f"Authentication failed: {e} {next_step}"
                say(message, fg="red", err=True)
                sys.exit(1)
            except (SynologyError, OSError) as e:
                hint = getattr(e, "suggestion", None)
                if isinstance(e, LoginRefusedError) and isinstance(e.__cause__, SynologyError):
                    # A refusal from LoginRefusals: its text is about the running server
                    # (remembered refusals, restarts, run check). Here, DSM's own error says
                    # what happened, and the advice is for this run: by the code and where
                    # the credential comes from (QA round 2 on #461).
                    dsm = e.__cause__
                    hint = refusal_advice(
                        dsm.code,
                        (dsm.suggestion or "").rstrip("."),
                        credential_sources(config, cli=True),
                        cli=True,
                    )
                    # A refusal is the strongest sign an unrecorded entry is another NAS's, and
                    # `setup` on it would replace them (QA round 3 on #559).
                    sources = credential_sources(config, cli=True)
                    if sources["password"] == KEYRING and entry_left_unrecorded(config):
                        hint = (
                            f"{hint.rstrip('.')}. If these are another NAS's credentials, "
                            f"{own_instance_id_clause(config)} instead"
                        )
                    e = dsm
                text = str(e).rstrip()
                if text and text[-1] not in ".!?":
                    text += "."  # DSM's messages have no final period
                if isinstance(e, CredentialHostError):
                    hint = e.terminal_suggestion or hint
                if isinstance(e, CredentialHostError) and e.recorded_host:
                    # Not in the error's own text, which reaches the model (#536). Quoted: it
                    # comes from the keyring, so a newline in it mustn't forge a line.
                    text += f" They were set up for {e.recorded_host!r}."
                detail = f"{text} {hint.rstrip('.')}." if hint else text
                say(f"Authentication failed: {detail}", fg="red", err=True)
                sys.exit(1)
