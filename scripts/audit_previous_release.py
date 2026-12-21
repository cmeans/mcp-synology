#!/usr/bin/env python3
"""Say which known vulnerabilities this release fixes in its dependencies (#1005).

CI's `release-audit` job runs this on a release PR. It audits the runtime dependencies pinned in
the previous release's `uv.lock` and in this commit's with pip-audit, against PyPI's advisory
data. A vulnerability the previous release shipped and this one doesn't is one this release
fixes: users of the previous release had it. The version's CHANGELOG section must name each such
package, under the `**Security release:**` text when users were exposed (`docs/releasing.md`), or
in a Maintenance entry when they weren't. Vulnerabilities this commit still has are listed as a
warning: they don't change what the notes say.

pip-audit exits 1 both when it finds a vulnerability and when it can't reach PyPI, so its exit code
isn't read: its JSON report is. No report means the audit didn't run, and the job fails saying so;
a rerun clears it once PyPI answers.

Usage:
    python scripts/audit_previous_release.py
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

from check_release import _section

PIP_AUDIT = "pip-audit==2.10.1"
_FINAL_TAG = re.compile(r"v\d+\.\d+\.\d+")
# Exit codes: 1 is a finding the notes don't name, 3 an audit that didn't run.
NOT_NAMED, DIDNT_RUN = 1, 3


class AuditError(Exception):
    """The audit couldn't run, so it says nothing either way."""


def _run(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, cwd=cwd, capture_output=True, text=True, check=False)


def previous_tag(root: Path, version: str) -> str:
    """The newest final release tag in this commit's history, other than this version's own."""
    listed = _run(["git", "tag", "--merged", "HEAD", "--list", "v*", "--sort=-v:refname"], root)
    if listed.returncode != 0:
        raise AuditError(f"git couldn't list the tags: {listed.stderr.strip()}")
    for tag in listed.stdout.split():
        if _FINAL_TAG.fullmatch(tag) and tag != f"v{version}":
            return tag
    raise AuditError("no earlier release tag in this commit's history: fetch the tags.")


def vulnerabilities(report: str) -> set[tuple[str, str]]:
    """(package, advisory id) for each finding in pip-audit's JSON report."""
    found: set[tuple[str, str]] = set()
    for dependency in json.loads(report)["dependencies"]:
        for vuln in dependency.get("vulns", []):
            found.add((dependency["name"].lower(), vuln["id"]))
    return found


def audit(lock: str, pyproject: str, where: str) -> set[tuple[str, str]]:
    """The vulnerabilities in the runtime dependencies that ``lock`` pins."""
    with tempfile.TemporaryDirectory() as scratch:
        folder = Path(scratch)
        (folder / "uv.lock").write_text(lock, encoding="utf-8")
        (folder / "pyproject.toml").write_text(pyproject, encoding="utf-8")
        export = _run(
            ["uv", "export", "--locked", "--no-dev", "--no-hashes", "--no-emit-project", "-q"]
            + ["-o", "requirements.txt"],
            folder,
        )
        if export.returncode != 0:
            raise AuditError(f"uv couldn't export {where}'s lock: {export.stderr.strip()[-300:]}")
        _run(
            ["uvx", "-q", PIP_AUDIT, "--disable-pip", "--no-deps", "-r", "requirements.txt"]
            # An empty cache of its own: a cached answer could miss a new advisory, and would
            # pass with PyPI unreachable.
            + ["--cache-dir", str(folder / "cache"), "-f", "json", "-o", "report.json"],
            folder,
        )
        report = folder / "report.json"
        try:
            return vulnerabilities(report.read_text(encoding="utf-8"))
        except (OSError, ValueError, KeyError, TypeError) as error:
            raise AuditError(
                f"pip-audit wrote no report for {where} ({type(error).__name__}): most likely "
                f"PyPI couldn't be reached. Rerun the job."
            ) from error


def unnamed(fixed: set[tuple[str, str]], section: str) -> list[str]:
    """The fixed packages the version's section doesn't name, case ignored."""
    text = section.lower()
    packages = sorted({package for package, _ in fixed})
    return [p for p in packages if not re.search(rf"(?<![\w-]){re.escape(p)}(?![\w-])", text)]


def _show(found: set[tuple[str, str]]) -> str:
    by_package: dict[str, list[str]] = {}
    for package, advisory in sorted(found):
        by_package.setdefault(package, []).append(advisory)
    return "; ".join(f"{p} ({', '.join(ids)})" for p, ids in by_package.items())


def main(root: Path = Path()) -> int:
    pyproject = (root / "pyproject.toml").read_text(encoding="utf-8")
    version = tomllib.loads(pyproject)["project"]["version"]
    changelog = (root / "CHANGELOG.md").read_text(encoding="utf-8")
    section = _section(changelog, rf"{re.escape(version)}(?: |\()")
    if section is None:
        print(f"::error::CHANGELOG.md has no section for {version}: build the notes first.")
        return NOT_NAMED
    try:
        tag = previous_tag(root, version)
        before = audit(
            _run(["git", "show", f"{tag}:uv.lock"], root).stdout,
            _run(["git", "show", f"{tag}:pyproject.toml"], root).stdout,
            tag,
        )
        now = audit((root / "uv.lock").read_text(encoding="utf-8"), pyproject, "this commit")
    except AuditError as error:
        print(f"::error::The dependency audit didn't run: {error}")
        return DIDNT_RUN
    fixed = before - now
    if now:
        print(f"::warning::This release still has known vulnerabilities: {_show(now)}.")
    if not fixed:
        print(f"No known vulnerability in {tag}'s dependencies is fixed by {version}.")
        return 0
    print(f"{version} fixes, since {tag}: {_show(fixed)}.")
    missing = unnamed(fixed, section)
    if missing:
        print(
            f"::error::CHANGELOG.md's {version} section doesn't name {', '.join(missing)}: say "
            f"in the **Security release:** text that this release fixes it, with its Dependabot "
            f"PR, if users were exposed, or in a Maintenance entry if they weren't "
            f"(docs/releasing.md)."
        )
        return NOT_NAMED
    return 0


if __name__ == "__main__":
    sys.exit(main())
