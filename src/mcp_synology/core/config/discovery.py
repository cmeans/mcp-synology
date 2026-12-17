"""Finding the config file, and how a message names it."""

from __future__ import annotations

import errno
import logging
import os
import shlex
import stat
from pathlib import Path

from mcp_synology.core.errors import SETUP_NEW_CONFIG

logger = logging.getLogger(__name__)


def _config_exists(path: Path) -> bool:
    """Whether the config file is there. An error that isn't "no such file" stays an error, with
    the path: a folder without permission, a name too long. Never FileNotFoundError, which
    would mean env-only mode, ignoring the file (#483). By `stat`: `Path.exists` swallows
    every OSError on Python 3.14 (pre-QA r4 on #541)."""
    try:
        path.stat()
    except (FileNotFoundError, NotADirectoryError, ValueError):  # ValueError: a NUL
        return False
    except OSError as e:
        msg = f"Config file can't be read: {_shown_path(path)!r}: {e.strerror or type(e).__name__}"
        raise OSError(msg) from e
    return True


def _shown_path(path: Path) -> str:
    """The path made absolute for messages, or as given if it can't be.

    `absolute()` raises when the working folder has been deleted; the message must
    still name the path (pre-QA on #529).
    """
    try:
        return str(path.absolute())
    except OSError:
        return str(path)


class WorkingFolderConfigNotLoadedError(FileNotFoundError):
    """A `./mcp-synology.yaml` is there, and it counts only when it's named (#552).

    A folder someone merely opened could otherwise name another host and be sent the password
    stored for this one, or ask for more access. A FileNotFoundError, so `setup` can still make
    a config from here, but `load_config` never answers it with env-only mode: that would move
    someone relying on this file from HTTPS to plain HTTP, the downgrade #499 refuses.
    """


def quoted_path(path: Path) -> str:
    """An absolute path as a POSIX shell takes it (on Windows, for reading only: see below), for a
    message that says to use it: `repr` switches to double quotes around a `'`, where `$(...)` in a
    folder's name runs when pasted (QA on #555). Each character that could forge a line is escaped,
    and only those, so the path stays readable; a path with one isn't one to use as shown."""
    return quoted_text(_shown_path(path))


def quoted_text(text: str) -> str:
    """Text as a POSIX shell takes it, each unprintable character written as an escape."""
    return _quoted_for_a_shell(
        "".join(c if c.isprintable() else c.encode("unicode_escape").decode() for c in text)
    )


def _quoted_for_a_shell(text: str, *, windows: bool = os.name == "nt") -> str:
    """Quoted for a POSIX shell. On Windows, only double quotes, for reading: no one form is safe
    in both cmd.exe and PowerShell (`%VAR%` and `$(...)` still act inside them), and none of it
    could be run here. A hostile folder's safe route there is the relative --config (QA on #555)."""
    return f'"{text}"' if windows else shlex.quote(text)


def _refuse_a_working_folder_config() -> None:
    local_config = Path("mcp-synology.yaml")
    try:
        try:
            # Only a regular file is taken for someone's config. A pipe can be named, but not
            # one in a folder that's only been opened: reading it would wait for its writer.
            if not stat.S_ISREG(local_config.stat().st_mode):
                return
        except PermissionError:
            # A link into a locked folder is someone's config, so it refuses too. In a working
            # folder that can't be searched, `lstat` fails as well, and nothing can be said about
            # any file.
            try:
                local_config.lstat()
            except PermissionError:
                return
    except OSError as e:
        # Not there, or a dangling link or link loop (the name itself is fixed, so only a link's
        # target can be too long). Anything else (a stale mount) may be someone's config, and
        # env-only mode would be the downgrade the class refuses.
        if e.errno in (errno.ENOENT, errno.ENOTDIR, errno.ELOOP, errno.ENAMETOOLONG):
            return
        msg = (
            f"{_shown_path(local_config)!r} can't be checked: {e.strerror or type(e).__name__}. "
            "Fix the path or its permissions, or name a config file with --config."
        )
        raise OSError(msg) from e
    # "If you trust" and the full path: a model repairing a failed server, or someone editing an
    # MCP client's args, would otherwise paste the flag in as it stands, and whatever folder that
    # client starts in next would be loaded as named. "Don't copy": the same model could move the
    # file to the home location, which applies it in every folder.
    env_only = (
        "SYNOLOGY_HOST alone isn't used while this file is here. "
        if os.environ.get("SYNOLOGY_HOST", "").strip()
        else ""
    )
    msg = (
        f"{quoted_path(local_config)} isn't loaded automatically: a config in the folder "
        "you're in could send your stored credentials to another host. "
        f"{env_only}If you trust this file (it chooses the host your stored password goes to), "
        "pass --config ./mcp-synology.yaml, or its full path, without shell quotes, in an MCP "
        "client's config. To run without it, start from another folder or move it out of this "
        "one. Don't copy it to the home location unless you trust it."
    )
    raise WorkingFolderConfigNotLoadedError(msg)


def _expanded_config_path(value: str, source: str) -> Path:
    """``~`` expanded; an unknown ``~user`` is RuntimeError, a traceback in every command."""
    try:
        return Path(value).expanduser()
    except RuntimeError:
        msg = f"Config file not found (from {source}): {value!r}: no such home folder."
        raise FileNotFoundError(msg) from None


def discover_config_path(explicit_path: str | None = None) -> Path:
    """Find the config file using the discovery hierarchy.

    1. Explicit --config flag
    2. MCP_SYNOLOGY_CONFIG env var
    3. ~/.config/mcp-synology/config.yaml

    A ./mcp-synology.yaml is never found here: it has to be named (#552).
    """
    # An empty path names no file, so it's an error, the same as a missing one (#499;
    # maintainer, 2026-11-02): `--config ''` used to fall through to the default
    # locations, and with SYNOLOGY_HOST set to env-only mode.
    if explicit_path is not None:
        if not explicit_path.strip():
            # No "leave it out" advice: without a config file, a set SYNOLOGY_HOST means
            # env-only mode, read-only over plain HTTP, the outcome this refuses (QA
            # round 2 on #529).
            msg = "--config is empty: give a config file's path."
            raise FileNotFoundError(msg)
        path = _expanded_config_path(explicit_path, "--config")
        # Absolute in messages: an MCP client starts the server in a working folder the
        # user rarely knows (QA round 1 on #529).
        if not _config_exists(path):
            # Quoted: a stray \r or space at the end would otherwise be invisible.
            msg = f"Config file not found: {_shown_path(path)!r}"
            raise FileNotFoundError(msg)
        # Quoted, as in the errors: a newline in a folder's name would forge a log line
        # (QA round 2 on #529).
        logger.info("Config: %r (from --config)", _shown_path(path))
        return path

    # Set but blank is an error, unlike the SYNOLOGY_* variables (maintainer,
    # 2026-11-02): an unfilled "" in an MCP client's env block would otherwise drop
    # the config it was meant to name without a word.
    env_path = os.environ.get("MCP_SYNOLOGY_CONFIG")
    if env_path is not None:
        if not env_path.strip():
            msg = "MCP_SYNOLOGY_CONFIG is set but empty: set it to a config file's path."
            raise FileNotFoundError(msg)
        path = _expanded_config_path(env_path, "MCP_SYNOLOGY_CONFIG")
        if not _config_exists(path):
            # An error, never env-only mode: that would run read-only over plain HTTP
            # instead of the config the variable names (#499).
            msg = (
                f"Config file not found (from MCP_SYNOLOGY_CONFIG): {_shown_path(path)!r}. "
                "Fix the path."
            )
            raise FileNotFoundError(msg)
        logger.info("Config: %r (from MCP_SYNOLOGY_CONFIG)", _shown_path(path))
        return path

    home_config = Path.home() / ".config" / "mcp-synology" / "config.yaml"
    logger.debug("Checking default config path: %r", str(home_config))
    try:
        home_found = _config_exists(home_config)
    except OSError as e:
        msg = f"{e}. Fix the path or its permissions, or name a config file with --config."
        raise OSError(msg) from e
    if home_found:
        logger.info("Config: %r", str(home_config))
        return home_config
    _refuse_a_working_folder_config()
    msg = (
        f"No config file found. Run {SETUP_NEW_CONFIG} to create one, or name one with "
        "--config: `setup` writes `<instance_id>.yaml`, which needs it. Only "
        "~/.config/mcp-synology/config.yaml is found without it."
    )
    raise FileNotFoundError(msg)


def _config_has_a_folder(config_path: Path) -> bool:
    """Whether a relative path in this config has a folder to be found from. A pipe doesn't, and
    a redirect (`--config /dev/stdin < c.yaml`, `/dev/fd/3`) is a regular file whose folder is
    only `/dev` or `/proc/<pid>/fd`: errors would name a path nobody wrote (pre-QA on #561). A
    file that can't be read gets its own error from the read."""
    try:
        if not stat.S_ISREG(config_path.stat().st_mode):
            return False
        folder = os.path.realpath(os.path.dirname(_shown_path(config_path)))
    except OSError:
        return True
    # `/dev/fd` is a link into /proc on Linux and a real folder on macOS and BSD.
    return folder not in ("/dev", "/dev/fd") and not folder.startswith("/proc/")


def config_file_note(path: Path) -> str:
    """The line an error adds to say which file it's about: quoted, so a newline in a
    folder's name can't forge a line of the error."""
    return f"Config file: {_shown_path(path)!r}"
