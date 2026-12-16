"""Download Station's section of the server instructions (#708)."""

from __future__ import annotations

# create_download and edit_download quote a destination folder or a .torrent file's name through
# `shown()`, and File Station's PATH FORMAT speaks of its own /share/... paths, so it's sent beside
# it too.
TEXT = """\
DOWNLOAD STATION:
A folder or file name a reply shows in quotes ('video/a b ') is quoted to show its exact
characters: pass what's inside the quotes. In one written with escapes (\\t, \\u200b, \\\\),
each escape stands for the one character it names."""


def section(*, writes: bool) -> str:
    """Only with the WRITE tools, the ones that quote (#708)."""
    return TEXT if writes else ""
