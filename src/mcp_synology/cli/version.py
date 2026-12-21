"""Version checking, PyPI queries, auto-upgrade, revert, global state."""

from __future__ import annotations

import contextlib
import errno
import json as json_mod
import logging
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.request import Request, urlopen

from mcp_synology.core.errors import CLI
from mcp_synology.core.installer import detect_installer as _detect_installer

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

import click
import yaml

from mcp_synology import __version__
from mcp_synology.cli.output import say

logger = logging.getLogger(__name__)

_PYPI_PACKAGE = "mcp-synology"
_GITHUB_REPO = "cmeans/mcp-synology"
_VERSION_CHECK_INTERVAL = 86400  # 24 hours
# How long to wait for another process to let go of the state file (#875): whoever holds it
# only reads and writes a small file, so past this something is stuck, and everything the
# state is for can be skipped. A tool's reply waits on the claim, so that gets less.
LOCK_WAIT = 5.0
CLAIM_WAIT = 1.0
# A version is announced at most once a week per connection (#785), a security release every
# session until upgraded (#314). The release's CHANGELOG section starts with this.
_ANNOUNCE_COOLDOWN = 7 * 86400
_SECURITY_MARKER = "**Security release:**"

# Loose PEP 440-ish: requires X.Y.Z and optionally trailing pre/post/dev/local
# segments separated by `-` or `.` (e.g. `0.5.1`, `0.5.1-rc1`, `1.2.3.post4`).
# Tight enough to reject `latest`, `1.2`, whitespace, or shell metacharacters
# before the value reaches `pip install mcp-synology==<value>`.
# Each part can match only one way, so a long non-matching value fails in linear
# time: an optional suffix glued to the patch number must start with a letter
# (`0.6.0rc1`), and every later segment starts with its separator. The old
# `([-.]?[a-zA-Z0-9]+)*` could split a run of letters or digits exponentially many
# ways (ReDoS, CodeQL py/redos, #206). Matched with fullmatch, since `$` would also
# accept a trailing newline.
_VERSION_RE = re.compile(r"\d+\.\d+\.\d+(?:[a-zA-Z][a-zA-Z0-9]*)?(?:[-.][a-zA-Z0-9]+)*")


def _validate_version_string(value: str) -> None:
    """Reject malformed version strings before they flow into a pip command.

    Raises click.ClickException so click renders the standard `Error: ...`
    line and exits 1 — same shape as the other CLI error paths.
    """
    if not isinstance(value, str) or not _VERSION_RE.fullmatch(value):
        raise click.ClickException(
            f"Invalid version string: {value!r}. "
            "Expected MAJOR.MINOR.PATCH with optional pre/post suffix "
            "(e.g. 0.5.1, 0.5.1-rc1, 1.2.3.post4)."
        )


def _get_current_version() -> str:
    """Return the running version."""
    try:
        from importlib.metadata import PackageNotFoundError
        from importlib.metadata import version as _pkg_version

        return _pkg_version(_PYPI_PACKAGE)
    except (PackageNotFoundError, ImportError):
        return __version__


def _get_latest_pypi_version() -> str | None:
    """Fetch the latest version from PyPI. Returns None on any failure."""
    try:
        req = Request(
            f"https://pypi.org/pypi/{_PYPI_PACKAGE}/json",
            headers={"User-Agent": f"{_PYPI_PACKAGE}/{_get_current_version()}"},
        )
        with urlopen(req, timeout=5) as resp:
            data = json_mod.loads(resp.read())
        result: str = data["info"]["version"]
        return result
    except (OSError, KeyError, ValueError):
        return None


# The PEP 440 forms this project publishes: X.Y.Z with an optional pre-release (a, b,
# rc), post-release and dev segment (`0.10.0`, `0.10.0rc11`, `0.10.0.post1`, `0.11.0.dev3`).
_PEP440_RE = re.compile(
    r"(\d+)\.(\d+)\.(\d+)"
    r"(?:[-_.]?(a|b|rc)[-_.]?(\d*))?"
    r"(?:[-_.]?post[-_.]?(\d*))?"
    r"(?:[-_.]?dev[-_.]?(\d*))?"
)
_PRE_RANK = {"a": 0, "b": 1, "rc": 2}


def _version_tuple(v: str) -> tuple[int, ...] | None:
    """A sort key for a PEP 440 version string, so `0.10.0rc11 < 0.10.0 < 0.10.0.post1`.

    Covers the forms above; returns None for anything else, so callers must handle it
    rather than have a `(0,)` sentinel silently compare less than every real version.
    Before #411 this split on dots and failed on any pre-release (`0.10.0rc9`), so an rc
    install never heard of the final release.
    """
    m = _PEP440_RE.fullmatch(v.strip()) if isinstance(v, str) else None
    if m is None:
        logger.debug("_version_tuple: failed to parse %r", v)
        return None
    major, minor, patch, pre, pre_n, post_n, dev_n = m.groups()
    # A plain release sorts after its pre-releases; a dev release of X.Y.Z with no
    # pre-release sorts before X.Y.Za1.
    if pre:
        pre_rank = _PRE_RANK[pre]
    elif dev_n is not None and post_n is None:
        pre_rank = -1
    else:
        pre_rank = 3
    return (
        int(major),
        int(minor),
        int(patch),
        pre_rank,
        int(pre_n or 0),
        -1 if post_n is None else int(post_n or 0),
        1 if dev_n is None else 0,
        int(dev_n or 0),
    )


def _is_newer(latest: str | None, current: str) -> bool:
    """Whether ``latest`` is a later version than ``current`` (False if either won't parse)."""
    if not latest:
        return False
    latest_t, current_t = _version_tuple(latest), _version_tuple(current)
    return latest_t is not None and current_t is not None and latest_t > current_t


def _upgrade_hint() -> str:
    """The command that upgrades this install, for the update notice (#314)."""
    installer = _detect_installer()
    if installer == "uv":
        return f"run `uv tool upgrade {_PYPI_PACKAGE}`, then restart your MCP client"
    if installer == "pipx":
        return f"run `pipx upgrade {_PYPI_PACKAGE}`, then restart your MCP client"
    if installer == "uvx":
        # uvx re-resolves once its cached copy of PyPI's index is stale (PyPI sends
        # max-age=600), so a restart usually upgrades it; the cache clean makes sure.
        return (
            "restart your MCP client (uvx checks PyPI again once its cached index is over 10 "
            "minutes old); if it still runs the old version, quit the client, run "
            f"`uv cache clean {_PYPI_PACKAGE}`, then start it again"
        )
    if _uv_managed_env():
        return (
            f"run `uv pip install -U {_PYPI_PACKAGE} --python {sys.executable}`, "
            "then restart your MCP client"
        )
    return f"run `{sys.executable} -m pip install -U {_PYPI_PACKAGE}`, then restart your MCP client"


def _uv_managed_env() -> bool:
    """Whether this venv was made by uv (``uv venv``/``uv sync``), which installs no pip."""
    try:
        cfg = (Path(sys.prefix) / "pyvenv.cfg").read_text(encoding="utf-8")
    except OSError:
        return False
    return any(line.split("=")[0].strip() == "uv" for line in cfg.splitlines())


def _release_url(version: str) -> str:
    return f"https://github.com/{_GITHUB_REPO}/releases/tag/v{version}"


def _is_security_release(version: str) -> bool | None:
    """Whether the GitHub release for ``version`` is a security release (#314).

    A security release's CHANGELOG section starts with ``**Security release:**``, and
    ``publish.yml`` builds the release body from that section. None when GitHub can't be
    reached or has no such release; the caller treats that as an ordinary update.
    """
    try:
        req = Request(
            f"https://api.github.com/repos/{_GITHUB_REPO}/releases/tags/v{version}",
            headers={
                "User-Agent": f"{_PYPI_PACKAGE}/{_get_current_version()}",
                "Accept": "application/vnd.github+json",
            },
        )
        # 3 s, so PyPI (5 s) and GitHub fit the server's 10 s bound on the whole check, as long
        # as the state's lock is free.
        with urlopen(req, timeout=3) as resp:
            body = json_mod.loads(resp.read()).get("body") or ""
    except (OSError, ValueError, AttributeError):
        return None
    return _SECURITY_MARKER in body


def _install_key(connection: str) -> str:
    """Whose announcement this is: the install and the connection (#314, #785).

    Announcements are recorded per install, not per machine: configs may run different
    installs at different versions, and announcing to one mustn't silence another. Within
    an install, each connection (the server passes its config file) has its own weekly
    announcement (#785): keyed by the install alone, as up to 0.12.1, the first connection
    to deliver it (a test account's, an automated agent's) silenced every other one for
    the week.
    """
    return f"{sys.prefix}#{connection}"


def _announced(state: dict[str, Any], connection: str) -> dict[str, Any]:
    """This announcement record; empty when missing or not what's expected."""
    announced = state.get("announced")
    record = announced.get(_install_key(connection)) if isinstance(announced, dict) else None
    return record if isinstance(record, dict) else {}


def _should_announce(
    state: dict[str, Any],
    latest: str,
    *,
    connection: str,
    now: float | None = None,
) -> bool:
    """Whether to announce ``latest`` now: a security release always, others once a week.

    ``announced`` in the global state records, per install and connection, the version
    last announced and when; a newer version resets it.
    """
    if state.get("latest_is_security") and state.get("latest_known_version") == latest:
        return True
    record = _announced(state, connection)
    if record.get("version") != latest:
        return True
    try:
        last = datetime.fromisoformat(str(record.get("at"))).timestamp()
    except (ValueError, TypeError):
        return True
    now = datetime.now(tz=UTC).timestamp() if now is None else now
    return now - last >= _ANNOUNCE_COOLDOWN


def _mark_announced(state: dict[str, Any], latest: str, connection: str) -> None:
    announced = state.get("announced")
    if not isinstance(announced, dict):
        announced = state["announced"] = {}
    announced[_install_key(connection)] = {
        "version": latest,
        "at": datetime.now(tz=UTC).isoformat(),
    }


def claim_announcement(latest: str, connection: str) -> bool:
    """Atomically decide and record that this process announces ``latest`` (#314).

    Every server process checks for updates on its own; for one connection (#785), the
    process that claims the announcement first delivers it, and the others, within the
    cooldown, don't. A security release is always claimed. Raises ``TimeoutError`` when the
    lock isn't free within ``CLAIM_WAIT``.
    """
    with _with_global_state_lock(CLAIM_WAIT):
        state = _load_global_state()
        if not _should_announce(state, latest, connection=connection):
            return False
        _mark_announced(state, latest, connection)
        _save_global_state(state)
    return True


def _cached_update(state: dict[str, Any]) -> str | None:
    """The newer version the last check found, from the state file (no network)."""
    latest = state.get("latest_known_version")
    if isinstance(latest, str) and _is_newer(latest, _get_current_version()):
        return latest
    return None


def update_notice(latest: str, *, security: bool = False, for_model: bool = True) -> str:
    """The update notice: what's out, how to upgrade this install, how to stop these
    notices and, for the model, to tell the user once (left out for ``check``, which a
    person reads)."""
    kind = "A security release" if security else "A new version"
    text = (
        f"{kind} of mcp-synology is available: {latest} (running {_get_current_version()}). "
        f"To upgrade, {_upgrade_hint()}. What's new: {_release_url(latest)}."
    )
    if not for_model:
        return text
    return (
        f"{text} To stop these notices, set `update_notices: security` or `off` in this "
        "connection's config. Mention this to the user once; don't repeat it."
    )


def _check_and_describe_update() -> str | None:
    """Run the update check (cached for a day) and return a person-facing notice, if any."""
    latest, security, _ = refresh_update_check()
    return None if latest is None else update_notice(latest, security=security, for_model=False)


def _global_state_path() -> Path:
    try:
        home = Path.home()
    except RuntimeError as e:
        # No HOME and no passwd entry (an arbitrary-UID container under `env -i`): an
        # OSError, so the state's best-effort writes skip it as they skip a home that
        # can't be written (#455 pre-QA r1).
        raise FileNotFoundError(errno.ENOENT, "there's no home folder (HOME isn't set)") from e
    return home / ".local" / "state" / "mcp-synology" / "global.yaml"


def _load_global_state() -> dict[str, Any]:
    """Load global (non-instance) state for version tracking."""
    from mcp_synology.core.config.parsing import parse_config_text

    try:
        path = _global_state_path()
        # A device would read until memory ran out, a pipe would wait (QA round 2 on #541).
        if not path.is_file():
            return {}
        # Through parse_config_text: a tag that doesn't fit its value (`!!bool x`) made
        # PyYAML raise KeyError or AttributeError, which crashed every command with the
        # value in the traceback (#475); it raises them as a YAMLError. Without the key
        # checks: a repeated key would make the whole file no state, and the next save
        # would drop `auto_upgrade` and the `previous_version` --revert needs (QA round 1
        # on #532); the program writes this file, so last-wins is harmless.
        raw = parse_config_text(path.read_text(encoding="utf-8"), check_keys=False)
    except (OSError, ValueError, yaml.YAMLError):  # ValueError: not UTF-8
        return {}
    # Every instance on the machine shares this file: anything but a mapping is a bad
    # write, read as no state rather than stopping the server.
    return raw if isinstance(raw, dict) else {}


def _save_global_state(state: dict[str, Any]) -> None:
    """Save global state atomically."""
    from mcp_synology.core.fs import atomic_write_text

    raw_text = yaml.dump(state, default_flow_style=False, sort_keys=False)
    atomic_write_text(_global_state_path(), "# Auto-generated by mcp-synology.\n" + raw_text)


@contextlib.contextmanager
def _with_global_state_lock(wait: float | None = None) -> Iterator[None]:
    """Hold an exclusive lock around a load → mutate → save sequence on global.yaml.

    Save-side atomicity (`atomic_write_text` from PR #69) prevents torn writes,
    but the read-modify-write sequence has no inter-process synchronization. Two
    callers can each load the file, mutate distinct keys, then save atomically —
    and the later writer's update overwrites the earlier writer's because each
    computed its new state from a stale read. The lock spans the whole critical
    section so callers (not the save function) hold it.

    Waits up to ``wait`` seconds (``LOCK_WAIT`` by default) for another process to let go, then
    raises ``TimeoutError``, an ``OSError`` as for a state file that can't be used (#875). It
    waited with no limit, so a stuck process held up every command, ``serve``'s start included
    (#455). Nothing slow, the network above all, belongs inside the lock.

    Windows lacks `fcntl`; fall through with no locking. The practical risk
    surface is single-user dev boxes (per #93).
    """
    if sys.platform == "win32":
        yield
        return

    import fcntl

    lock_dir = _global_state_path().parent
    lock_dir.mkdir(parents=True, exist_ok=True)
    lock_path = lock_dir / "global.yaml.lock"
    with lock_path.open("a+") as fh:
        deadline = time.monotonic() + (LOCK_WAIT if wait is None else wait)
        while True:
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            # PermissionError: some systems answer a taken lock with EACCES (Python's fcntl docs).
            except (BlockingIOError, PermissionError) as e:
                if time.monotonic() >= deadline:
                    if isinstance(e, PermissionError):
                        raise  # or a real refusal: the system's own reason
                    raise TimeoutError(
                        errno.ETIMEDOUT,
                        "another mcp-synology process has it locked",
                        str(lock_path),
                    ) from None
                time.sleep(0.02)
        try:
            yield
        finally:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def state_write_problem(e: OSError) -> str:
    """Why the state file couldn't be written, as one line: the path that failed and the
    OS's reason. ``filename2`` first: a failed ``os.replace`` names its source (the temp
    file) in ``filename`` and the state file in ``filename2`` (#455 pre-QA r1)."""
    from mcp_synology.core.display import shown_local_beside

    why = e.strerror or type(e).__name__
    failed = e.filename2 or e.filename
    if not failed:
        return why  # no path at all: no home folder
    return f"{shown_local_beside(failed, ': ')}: {why}"


def check_without_cache(current: str) -> tuple[str | None, bool]:
    """``refresh_update_check`` without the state file, for ``--check-update`` when the
    file's lock or cache can't be used (#455 pre-QA r1): PyPI, then GitHub for a newer
    release; nothing is stored."""
    fetched = _get_latest_pypi_version()
    latest = fetched if fetched and _is_newer(fetched, current) else None
    return latest, bool(latest and _is_security_release(latest))


def set_state(update: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
    """Load the state, ``update`` it in place and save it, under the state lock; the saved
    state. For a setting the user asked to change: an ``OSError`` is raised, for the
    caller to report as an error (#455)."""
    with _with_global_state_lock():
        state = _load_global_state()
        update(state)
        _save_global_state(state)
    return state


def update_state(
    what: str, update: Callable[[dict[str, Any]], None], *, tell: bool
) -> tuple[bool, dict[str, Any]]:
    """``set_state`` for bookkeeping that must never stop a command (#455): whether it was
    saved, and the state (when it wasn't, what the file holds, read as ``_load_global_state``
    reads it, never raising).

    A home that can't be written (a read-only container, a sandboxed client, a missing or
    full home) made the lock's ``mkdir`` or the save raise, and every command, ``serve``
    included, ended in a traceback before it started. Here an ``OSError`` from the lock,
    the load or the save is logged at DEBUG and, with ``tell``, written as one line to
    stderr (interactive commands; ``serve``'s stdout and stderr belong to its client, and
    its logging isn't set up yet, so for ``serve`` it's skipped silently), and the command
    goes on without it. ``update`` runs only once the lock is held. Settings
    the user asked to change don't come here: a failure to save one is an error.
    """
    try:
        return True, set_state(update)
    except OSError as e:
        logger.debug("Couldn't %s, going on without it: %s", what, e)
        if tell:
            say(f"Note: couldn't {what} ({state_write_problem(e)}).", err=True)
        return False, _load_global_state()


def _answered_today(state: dict[str, Any], now: float | None = None) -> bool:
    """Whether PyPI answered within the day. A failure stamped beside such an answer doesn't
    count: 0.12.1 and older wrote one after a forced check (#787 pre-QA r9)."""
    try:
        last = datetime.fromisoformat(str(state["last_version_check"])).timestamp()
    except (KeyError, ValueError, TypeError):
        return False
    now = datetime.now(tz=UTC).timestamp() if now is None else now
    return now - last < _VERSION_CHECK_INTERVAL


def _check_due(state: dict[str, Any], now: float) -> bool:
    """Whether to ask PyPI: once a day, or at most hourly after it didn't answer."""
    return not _answered_today(state, now) and _retry_due(state, "version_check_failed_at", now)


def _retry_due(state: dict[str, Any], key: str, now: float) -> bool:
    """Whether an hour has passed since the failed check recorded under ``key``."""
    try:
        last = datetime.fromisoformat(str(state[key])).timestamp()
    except (KeyError, ValueError, TypeError):
        return True
    return now - last >= 3600


def _security_retry_due(state: dict[str, Any], now: float) -> bool:
    """Whether to ask GitHub again after it didn't answer: at most once an hour."""
    return _retry_due(state, "security_checked_at", now)


def refresh_update_check(*, force: bool = False) -> tuple[str | None, bool, dict[str, Any]]:
    """The update check behind the notices, ``--check-update`` and automatic upgrade:
    ``(newer version or None, security, state)``.

    PyPI is asked at most once a day (unless ``force``), and GitHub once per new version
    whether it's a security release, whatever version this install runs, so an older
    install sharing the cache doesn't miss the flag. A PyPI or GitHub that didn't answer
    (offline, or the release not published yet) is asked again at most hourly. The network calls run
    **outside** the global-state lock: it's held only to read, then to merge and save, so
    a connection claiming an announcement (#314) never waits on another's network round
    trip.
    """
    with _with_global_state_lock():
        state = _load_global_state()
    now = datetime.now(tz=UTC).timestamp()
    due = force or _check_due(state, now)
    fetched = _get_latest_pypi_version() if due else None
    known = fetched or state.get("latest_known_version")
    security: bool | None = None
    asked = False
    if isinstance(known, str) and (
        known != state.get("latest_known_version")
        or ("latest_is_security" not in state and _security_retry_due(state, now))
    ):
        security = _is_security_release(known)
        asked = True

    with _with_global_state_lock():
        state = _load_global_state()
        if fetched:
            at = datetime.now(tz=UTC).isoformat()
            state["last_version_check"] = at
            # With its time: an older mcp-synology sharing the file records only the time, and
            # this answer is then no longer the last one (`upgrade_to`).
            state["pypi_answer"] = {"version": fetched, "at": at}
            state.pop("version_check_failed_at", None)
        elif due and _check_due(state, datetime.now(tz=UTC).timestamp()):
            # Re-read under the lock: another process may have got PyPI's answer while this
            # one waited, or a forced check (`--check-update`) may have run beside a fresh
            # answer, and a failure stamped beside it would make every running server
            # re-check hourly for a day (#787 pre-QA r5, r6).
            state["version_check_failed_at"] = datetime.now(tz=UTC).isoformat()
        # Never move backwards: another process may have stored a newer version (from
        # another PyPI CDN node) between the two lock sections.
        if fetched and not _is_newer(state.get("latest_known_version"), fetched):
            if state.get("latest_known_version") != fetched:
                state.pop("latest_is_security", None)
                state.pop("security_checked_at", None)
            state["latest_known_version"] = fetched
        if asked and state.get("latest_known_version") == known:
            if security is None:
                state["security_checked_at"] = datetime.now(tz=UTC).isoformat()
            else:
                state["latest_is_security"] = security
                state.pop("security_checked_at", None)
        _save_global_state(state)
    latest = _cached_update(state)
    return latest, bool(latest and state.get("latest_is_security")), state


def upgrade_to() -> str | None:
    """The version an automatic upgrade would install, or None. Unlike the notices it goes by
    PyPI's last answer, not the newest version ever seen: a release withdrawn since can't be
    installed, and each try would overwrite the version ``--revert`` goes back to. After a
    daily check PyPI didn't answer there's nothing to install from either (pre-QA r1 on #875)."""
    latest, _, state = refresh_update_check()
    if "version_check_failed_at" in state and not _answered_today(state):
        return None
    answer = state.get("pypi_answer")
    if isinstance(answer, dict) and answer.get("at") == state.get("last_version_check"):
        version = answer.get("version")
        newer = isinstance(version, str) and _is_newer(version, _get_current_version())
        return version if newer else None
    # An older mcp-synology asked last, and recorded only the newest version seen.
    return latest


# How long uv or pipx may take before it's stopped (#934). Longer than the 5 minutes recent uv
# waits for a lock by itself, so uv's own error is the one shown. This is for what has no limit
# of its own, such as an older uv's lock wait. Never under serve.
INSTALLER_TIMEOUT = 600


def _kill_tree(proc: subprocess.Popen[bytes]) -> None:
    """Kill an installer and what it started: pipx runs pip as a child of its own, which would
    go on writing the install (#934)."""
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
        proc.kill()
    else:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
    proc.wait()


def _run_limited(cmd: list[str]) -> tuple[int, str]:
    """Run ``cmd`` for at most ``INSTALLER_TIMEOUT``: its exit code and stderr, read as UTF-8
    whatever the locale (#733). Past the limit (``TimeoutExpired``) or on Ctrl-C, everything it
    started is killed: in a session of its own, the terminal's Ctrl-C doesn't reach it. stderr
    is a file, not a pipe, which a surviving child could hold open."""
    with tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=err,
            start_new_session=True,
        )
        try:
            code = proc.wait(timeout=INSTALLER_TIMEOUT)
        except BaseException:
            _kill_tree(proc)
            raise
        err.seek(0)
        return code, err.read().decode("utf-8", errors="replace")


def _run_installer(cmd: list[str], what: str) -> bool:
    """Run uv or pipx for ``what`` ("Upgrade", "Revert"): whether it worked. A failure, or a
    run past ``INSTALLER_TIMEOUT``, is said."""
    try:
        code, stderr = _run_limited(cmd)
    except subprocess.TimeoutExpired:
        say(
            f"{what} stopped: {cmd[0]} didn't finish in {INSTALLER_TIMEOUT // 60} minutes, so it "
            f"may have been cut off partway. To finish by hand: {' '.join(cmd)}",
            fg="red",
            err=True,
        )
        return False
    if code != 0:
        say(f"{what} failed: {stderr.strip()}", fg="red", err=True)
    return code == 0


def _do_auto_upgrade() -> bool:
    """Upgrade to the latest version. Returns True on success."""
    installer = _detect_installer()
    current = _get_current_version()

    if installer == "uvx":
        # Nothing is installed: uvx runs the latest release it has (#635 pre-QA r1). A guard:
        # main.py doesn't call this under uvx, where a stale auto_upgrade flag is ignored.
        hint = _upgrade_hint()
        say(f"This copy runs through uvx, so there's nothing installed to upgrade: {hint}.")
        return False
    if installer == "uv":
        cmd = ["uv", "tool", "install", f"{_PYPI_PACKAGE}@latest"]
    elif installer == "pipx":
        cmd = ["pipx", "upgrade", _PYPI_PACKAGE]
    else:
        say(
            "Cannot detect package manager (uv or pipx). "
            f"Upgrade manually: uv tool upgrade {_PYPI_PACKAGE}"
        )
        return False

    say(f"Upgrading {_PYPI_PACKAGE} via {installer}...")
    if not _run_installer(cmd, "Upgrade"):
        return False
    update_state(
        f"record {current} as the version --revert goes back to",
        lambda state: state.update(previous_version=current),
        tell=True,
    )
    say("Upgrade complete — takes effect on next run.", fg="green")
    return True


def _do_revert(target_version: str | None = None) -> None:
    """Revert to a specific version or the previously recorded one."""
    state = _load_global_state()
    current = _get_current_version()
    if _detect_installer() == "uvx":
        # Nothing is installed to put back: the client's config names what uvx runs
        # (#635 pre-QA r1, r2).
        if target_version:
            _validate_version_string(target_version)
        version = target_version or "<version>"
        say(
            "This copy runs through uvx, so there's nothing installed to revert. To run a given "
            f"version, name it in your MCP client's config: uvx {_PYPI_PACKAGE}@{version} serve …"
        )
        return

    prev: str | None
    if target_version:
        prev = target_version
    else:
        prev = state.get("previous_version")
        if not prev:
            say("No previous version recorded — nothing to revert to.")
            say(f"Tip: specify a version explicitly: {CLI} --revert 0.1.0")
            return

    _validate_version_string(prev)

    if prev == current:
        say(f"Already running {current} — nothing to do.")
        return

    installer = _detect_installer()

    if installer == "uv":
        cmd = ["uv", "tool", "install", "--force", f"{_PYPI_PACKAGE}=={prev}"]
    elif installer == "pipx":
        cmd = ["pipx", "install", "--force", f"{_PYPI_PACKAGE}=={prev}"]
    else:
        say(
            f"Cannot detect package manager. Install manually:\n"
            f"  uv tool install --force {_PYPI_PACKAGE}=={prev}\n"
            f"  pipx install --force {_PYPI_PACKAGE}=={prev}"
        )
        return

    say(f"Reverting from {current} to {prev}...")
    if not _run_installer(cmd, "Revert"):
        return
    saved, _ = update_state(
        "turn auto-upgrade off after the revert",
        lambda fresh: fresh.update(previous_version=None, auto_upgrade=False),
        tell=True,
    )
    say(f"Reverted to {prev}. Takes effect on next run.", fg="green")
    if saved:
        say("Auto-upgrade has been disabled to prevent immediately re-upgrading.")
        say(f"Re-enable with: {_PYPI_PACKAGE} --auto-upgrade enable")
    elif state.get("auto_upgrade"):
        say(
            "Auto-upgrade is still on and may upgrade again on the next run: "
            f"{_PYPI_PACKAGE} --auto-upgrade disable turns it off.",
            err=True,
        )
