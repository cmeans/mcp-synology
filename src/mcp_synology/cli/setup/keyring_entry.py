"""The NAS's keyring entry: replacing it, writing it, and putting it back when that fails."""

from __future__ import annotations

import contextlib
import logging
import os
import re
import sys
from typing import TYPE_CHECKING, NoReturn

import click

from mcp_synology.cli.output import say
from mcp_synology.core.errors import CLI

if TYPE_CHECKING:
    from mcp_synology.core.config.models import AppConfig

logger = logging.getLogger(__name__)


def _may_replace_entry(
    service: str, host: str, port: int | None, instance: str, config: AppConfig | None = None
) -> bool:
    """Ask before replacing a keyring entry that isn't this host's (#536): two NAS with the same
    first label derive the same instance ID, and the other's config would then send this one's
    password there. With no keyring at all there's nothing to replace, and writing says so. One
    that fails now may work when written to, and another host's credentials would go unasked, so
    that stops here (QA round 1 on #559). Any exception counts: backends raise their own types.
    ``config`` is the file being set up; interactive setup hasn't written one yet."""
    from mcp_synology.core.auth import check_route, own_instance_id_clause
    from mcp_synology.core.config.environment import comparable_host, comparable_target

    try:
        import keyring
        from keyring.errors import NoKeyringError

        recorded = (keyring.get_password(service, "host") or "").strip() or None
        # A record on its own, left by removing the rest, holds no credentials to replace.
        stored = any(
            keyring.get_password(service, k) for k in ("username", "password", "device_id")
        )
    except (ImportError, NoKeyringError):
        return True
    except Exception as e:
        logger.debug("Keyring error reading entry %r: %s", instance, e, exc_info=True)
        say(
            f"\nCouldn't read keyring entry {instance!r}, so nothing was changed. Check that the "
            "OS keyring is unlocked and try again, or set SYNOLOGY_USERNAME and SYNOLOGY_PASSWORD "
            "instead"
            + (
                "."
                if config is not None
                # No file exists yet, and the credentials alone don't say which NAS. The port and
                # HTTPS too, or the login goes to plain HTTP on 5000 (pre-QA).
                else ", with SYNOLOGY_HOST, SYNOLOGY_PORT and SYNOLOGY_HTTPS or a config file you "
                "write yourself."
            )
        )
        sys.exit(1)
    if not stored or recorded == comparable_target(host, port):
        return True
    same_host = comparable_host(host)
    # A record of this host with no port is from before ports were recorded (#562).
    unknown = recorded is None or recorded == same_host
    if recorded is None:
        whose = "with no host recorded"
    elif recorded == same_host:
        whose = "with no port recorded"
    elif recorded.startswith(f"{same_host}:"):
        whose = "for another port on this host"
    else:
        whose = "for another host"
    if click.confirm(
        f"\nKeyring entry {instance!r} already holds credentials {whose}. Replacing it removes any "
        "2FA device token, and stops any other config using that entry from logging in until "
        f"it's set up again. Replace it for {host}:{port}?",
        default=False,
    ):
        return True
    own_id = (
        f"{own_instance_id_clause(config)}."
        if config is not None
        else "give this NAS its own instance_id in a config file, then run "
        f"'{CLI} setup --config <that file>'."
    )
    # An entry with no record may well be this NAS's own, from before hosts were recorded.
    route = None if not unknown or config is None else check_route(config)
    if not unknown:
        say(f"Aborted, nothing changed. To keep both, {own_id}")
    else:
        own = route or "run this again and answer yes"
        say(
            f"Aborted, nothing changed. If these are this NAS's own credentials, {own}. "
            f"If they're another NAS's, {own_id}"
        )
    return False


def _variable_lines(username: str, *, windows: bool = os.name == "nt") -> str:
    """The credential variables as a shell sets them. `NAME=value` alone doesn't reach a command
    run after it, and PowerShell is what a Windows terminal opens."""
    from mcp_synology.core.config.discovery import quoted_text

    if windows:
        # PowerShell needs quotes around any text, and takes curly quotes as closing them.
        name = "'" + re.sub("(['\u2018\u2019\u201a\u201b])", r"\1\1", username) + "'"
        return f"  $env:SYNOLOGY_USERNAME = {name}\n  $env:SYNOLOGY_PASSWORD = '<your password>'"
    return (
        f"  export SYNOLOGY_USERNAME={quoted_text(username)}\n"
        "  export SYNOLOGY_PASSWORD='<your password>'"
    )


def _store_keyring(
    service: str,
    username: str,
    password: str,
    host: str,
    port: int | None,
    device_id: str | None = None,
) -> bool:
    """Store credentials and the host they're for in the OS keyring. True on success.

    Callers with a keyring run this only after DSM accepts the login (#454).

    When the host or port changes, the old secrets go first and the new record before the new
    password, so a stop partway leaves nothing to send to the wrong host. The old device token
    would otherwise be sent to this one. A delete that didn't take stops here, with the old record
    still there: the backends raise the same error for "no such password" and for a real failure,
    and a chain of backends deletes from only the first. Any exception counts: backends raise their
    own types.

    ``device_id`` is a token this login just got, and it replaces a stored one. Without one, a
    stored token stays for the same username. For another it goes either way: it's that account's
    trust, not this one's (#454). On the same host it goes last, so a keyring that refuses writes
    can't cost a working login its token, unless a new username was written and can't be put
    back. A write that fails puts back what it changed, when the keyring lets it: on the same host
    the old values, on another host nothing, so no secret stays for the wrong host. What the
    failure message says comes from reading the entry again.

    Exits 1 when the entry isn't known to be as it was, or a new token couldn't be stored, since the
    server may not be able to log in without a code. A keyring that changed nothing returns False,
    and the variables are the way forward.
    """
    from mcp_synology.core.auth import no_keyring_here
    from mcp_synology.core.config.environment import comparable_target

    before: dict[str, str | None] | None = None
    same_host = stored = False
    try:
        import keyring
        from keyring.errors import KeyringError, PasswordDeleteError

        before = _read_entry(service)
        recorded = comparable_target(host, port)
        same_host = (before["host"] or "").strip() == recorded
        if not same_host:
            for key in ("device_id", "password", "username"):
                with contextlib.suppress(PasswordDeleteError):  # there may be none
                    keyring.delete_password(service, key)
                if keyring.get_password(service, key):
                    raise PasswordDeleteError(f"{key} is still stored")
            keyring.set_password(service, "host", recorded)
        keyring.set_password(service, "username", username)
        keyring.set_password(service, "password", password)
        # A backend whose writes do nothing raises nothing (#589). Only a mismatch counts: a read
        # that fails after good writes says nothing about them. This comes before the old
        # account's token goes, so a keyring that kept nothing doesn't lose it.
        held = _read_entry_or_none(service)
        if held is not None and (
            held["username"] != username
            or held["password"] != password
            or (held["host"] or "").strip() != recorded
        ):
            raise KeyringError("the keyring didn't keep what was written")
        if same_host and before["device_id"] and before["username"] != username:
            with contextlib.suppress(PasswordDeleteError):  # a backend's "no such password"
                keyring.delete_password(service, "device_id")
            if keyring.get_password(service, "device_id"):
                raise PasswordDeleteError("device_id is still stored")
        stored = True
        if device_id:
            keyring.set_password(service, "device_id", device_id)
        held = _read_entry_or_none(service) if device_id else None
        if held is not None and held["device_id"] != device_id:
            raise KeyringError("the keyring didn't keep the device token")
    except Exception as e:
        logger.debug("Keyring error storing credentials: %s", e, exc_info=True)
        lead = (
            "Keyring not available."
            if no_keyring_here()
            else f"Couldn't store these in the keyring ({type(e).__name__})."
        )
        fix = (
            "Check that the keyring is unlocked and writable, and run this again; each run with "
            f"2FA needs a new code. With no keyring, see {_NO_KEYRING_DOC}."
        )
        now = _read_entry_or_none(service)
        # The token's write raised: what's said about the rest comes from a read too.
        if now is not None and (now["username"] != username or now["password"] != password):
            stored = False
        if stored:
            if now is not None and now["device_id"] == device_id:
                # The write applied, then the backend raised: the token is there.
                _say_stored(device_id)
                return True
            went = before and before["device_id"] and now is not None and not now["device_id"]
            token = ", and the old 2FA device token was removed" if went else ""
            outcome = "may not have been stored" if now is None else "couldn't be stored"
            _stop_on_keyring(
                f"The username and password are stored{token}, but the new 2FA device token "
                f"{outcome}, so the server may not be able to log in without a code. {fix}"
            )
        if before is not None and now != before:
            _put_back(service, before if same_host else dict.fromkeys(_ENTRY_KEYS))
            now = _read_entry_or_none(service)
        unchanged = before is not None and now == before
        if not unchanged and before is not None and now is not None:
            _drop_a_token_left_for_another_account(service, before, now, username)
            now = _read_entry_or_none(service)
        if unchanged:
            state = " This entry is as it was."
        elif before is None:
            state = ""  # the first read failed, so nothing was written
        elif now is None:
            state = " The entry can't be read back, so it may be partly written."
        else:
            gone = [
                key for key in ("device_id", "password", "username") if before[key] and not now[key]
            ]
            state = f" Already removed from this entry: {', '.join(gone)}." if gone else ""
            state += " The entry may be partly written."
        stop = before is not None and not unchanged
        if device_id:
            _stop_on_keyring(
                f"{lead}{state} The new 2FA device token couldn't be stored either, so the server "
                f"may not be able to log in without a code. {fix}"
            )
        say(
            f"\n{lead}{state} Set these environment variables where the server runs instead: "
            "in the `env` block of your MCP client's config, or in your shell, with your "
            "password in place of the placeholder:\n" + _variable_lines(username),
            err=stop,
        )
        if stop:
            say("Or check that the keyring is unlocked and writable, and run this again.", err=True)
            sys.exit(1)
        return False
    _say_stored(device_id)
    return True


_ENTRY_KEYS = ("host", "username", "password", "device_id")
_NO_KEYRING_DOC = (
    "https://github.com/cmeans/mcp-synology/blob/main/docs/credentials.md#2fa-with-no-keyring"
)


def _read_entry(service: str) -> dict[str, str | None]:
    import keyring

    return {key: keyring.get_password(service, key) for key in _ENTRY_KEYS}


def _read_entry_or_none(service: str) -> dict[str, str | None] | None:
    try:
        return _read_entry(service)
    except Exception as e:  # noqa: BLE001 - backends raise their own types
        logger.debug("Keyring error reading the entry: %s", e, exc_info=True)
        return None


def _drop_a_token_left_for_another_account(
    service: str, before: dict[str, str | None], now: dict[str, str | None], username: str
) -> None:
    """When the old username couldn't be put back: the next run would see this username stored, and
    keep the other account's token beside it. Best effort; the message says it's partly written."""
    if now["username"] != username or not now["device_id"] or before["username"] == username:
        return
    try:
        import keyring

        keyring.delete_password(service, "device_id")
    except Exception as e:  # noqa: BLE001 - backends raise their own types
        logger.debug("Keyring error removing the token: %s", e, exc_info=True)


def _say_stored(device_id: str | None) -> None:
    say("\nCredentials stored in OS keyring.")
    if device_id:
        say("2FA bootstrap complete!", fg="green")
        say("Device token stored in keyring.")


def _stop_on_keyring(message: str) -> NoReturn:
    say(f"\n{message}", fg="red", err=True)
    sys.exit(1)


def _put_back(service: str, before: dict[str, str | None]) -> None:
    """Restore the credentials a failed store overwrote, where the keyring lets it: the host record
    stays, and the caller reads the entry again to see what happened."""
    try:
        import keyring

        for key in ("username", "password", "device_id"):
            value = before[key]
            if keyring.get_password(service, key) == value:
                continue
            if value is None:
                keyring.delete_password(service, key)
            else:
                keyring.set_password(service, key, value)
    except Exception as e:  # noqa: BLE001 - backends raise their own types
        logger.debug("Keyring error restoring the entry: %s", e, exc_info=True)
