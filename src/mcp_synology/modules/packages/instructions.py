"""Package Center's section of the server instructions."""

from __future__ import annotations

TEXT = """\
PACKAGE CENTER:
The package tools only read: they install, update, start, stop and remove nothing. Unless the
account is a DSM administrator, DSM lists only some of the installed packages and doesn't say so:
don't tell the user a package isn't installed when the reply says the list may be incomplete."""


def section(*, writes: bool) -> str:
    return TEXT
