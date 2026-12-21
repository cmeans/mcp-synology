#!/usr/bin/env python3
"""Write a version's GitHub Release notes from `CHANGELOG.md` (#1005).

`publish.yml`'s `github-release` job runs this. The notes are the version's section as
`check_release.py` finds it, without its `### Maintenance` list (CI, tests, tooling and dependency
updates: the CHANGELOG keeps them), and end with a link to the full CHANGELOG at the tag. Links in
the entries are absolute already: `changelog_fragments.py check` refuses a relative one.

Standard library only.

Usage:
    python scripts/release_notes.py v0.15.0 owner/repo release_notes.md
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

from check_release import _section

MAINTENANCE = "### Maintenance"
# Its own exit code, so publish.yml can tell it from a crash, which Python exits with 1.
NO_SECTION = 3


def release_notes(changelog: str, tag: str, repository: str) -> str | None:
    """The release notes for ``tag``, or None when the CHANGELOG has no section for it."""
    version = tag.removeprefix("v")
    changelog = changelog.replace("\r\n", "\n").replace("\r", "\n")
    section = _section(changelog, rf"{re.escape(version)}(?: |\()")
    if section is None:
        return None
    kept: list[str] = []
    skipping = False
    for line in section.split("\n"):
        if line.startswith("### "):
            skipping = line.rstrip() == MAINTENANCE
        if not skipping:
            kept.append(line)
    body = "\n".join(kept).strip()
    link = f"https://github.com/{repository}/blob/{tag}/CHANGELOG.md"
    return f"{body}\n\nFull changelog, with maintenance updates: {link}\n"


def main(argv: list[str], root: Path = Path()) -> int:
    if len(argv) != 3:
        print("usage: release_notes.py <tag> <owner/repo> <output file>")
        return 2
    tag, repository, output = argv
    notes = release_notes((root / "CHANGELOG.md").read_text(encoding="utf-8"), tag, repository)
    if notes is None:
        print(f"::error::CHANGELOG.md has no section for {tag}.")
        return NO_SECTION
    Path(output).write_text(notes, encoding="utf-8")
    print(f"Wrote the release notes for {tag} ({notes.count(chr(10))} lines).")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
