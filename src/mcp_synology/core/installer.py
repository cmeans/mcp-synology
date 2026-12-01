"""How this copy of mcp-synology was installed, and the command that runs it (#635).

A user who runs it through ``uvx``, as the README's Quick Start does, has no ``mcp-synology``
on their PATH, so advice that names ``mcp-synology check`` fails with "command not found".
Advice names :func:`cli_command`'s command instead, through ``core/errors.py``'s ``CLI``.
"""

from __future__ import annotations

import re
import shutil
import sys
from pathlib import Path

PACKAGE = "mcp-synology"


def detect_installer() -> str | None:
    """How this copy was installed: ``uv`` (uv tool), ``uvx``, ``pipx`` or None.

    The running interpreter's prefix tells it most reliably (an MCP client may launch
    the server by full path, so the ``mcp-synology`` on PATH can be another copy).
    PATH is asked only when this isn't a virtual environment at all, so a plain venv
    isn't reported as the uv tool copy that happens to be on PATH.
    """
    if _in_uv_cache(sys.prefix):
        return "uvx"
    paths = [sys.prefix]
    if sys.prefix == sys.base_prefix:
        paths.append(shutil.which(PACKAGE) or "")
    for path in paths:
        norm = path.replace("\\", "/").lower()
        # uvx runs from uv's cache: ~/.cache/uv/archive-v0/… (Linux, macOS) or
        # …/AppData/Local/uv/cache/archive-v0/… (Windows).
        if re.search(r"/uv/(?:cache/)?archive-v\d", norm) or "/.cache/uv/" in norm:
            return "uvx"
        if "/uv/tools/" in norm:
            return "uv"
        if "pipx" in norm:
            return "pipx"
    return None


def _in_uv_cache(prefix: str) -> bool:
    """Whether this interpreter runs from a uv cache wherever it is: uvx puts each environment
    in `<cache>/archive-v<N>/<id>`, and the cache root holds uv's `CACHEDIR.TAG`. A cache moved
    with `UV_CACHE_DIR` or `--cache-dir` has no `/uv/` in its path (#635 pre-QA r1)."""
    try:
        path = Path(prefix)
        return (
            bool(re.fullmatch(r"archive-v\d+", path.parent.name))
            and (path.parent.parent / "CACHEDIR.TAG").is_file()
        )
    except OSError:
        return False


def cli_command() -> str:
    """The command a user types to run this copy: ``uvx mcp-synology`` under uvx, where
    nothing is installed on PATH, otherwise ``mcp-synology``."""
    return f"uvx {PACKAGE}" if detect_installer() == "uvx" else PACKAGE
