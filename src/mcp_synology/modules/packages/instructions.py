"""Package Center's section of the server instructions."""

from __future__ import annotations

READS = """\
PACKAGE CENTER:
Unless the account is a DSM administrator, DSM lists only some of the installed packages and
doesn't say so: don't tell the user a package isn't installed when the reply says the list may be
incomplete."""
WRITES = """
Stopping, updating or uninstalling a package stops what it does for everyone who uses the NAS,
such as Container Manager's containers: say so and get the user's yes first. An install or update
that outlasts one reply carries on in DSM: say so, and call the tool again only when the user
asks."""


def section(*, writes: bool) -> str:
    return READS + (WRITES if writes else "")
