"""Storage's section of the server instructions: its administrator requirement (#49)."""

from __future__ import annotations

TEXT = """\
STORAGE:
The storage tools read Storage Manager, which answers only a DSM administrator account; with
any other account each one returns permission_denied. For any question about disks, RAID or
free space, start with get_storage_overview."""


def section(*, writes: bool) -> str:
    return TEXT
