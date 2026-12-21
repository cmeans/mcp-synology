#!/usr/bin/env python3
"""Say which known vulnerabilities this release fixes in its dependencies (#1005).

CI's `release-audit` job runs this on a release PR. It audits the runtime dependencies pinned in
the previous release's `uv.lock` and in this commit's with pip-audit, against PyPI's advisory
data. A vulnerability the previous release shipped and this one doesn't is one this release
fixes: users of the previous release had it. The release's own text, before the version's first
`### ` heading, must name the PR that updated each such package (#1005): in the
`**Security release:**` line when users were exposed, in a line of its own when they weren't
(`docs/releasing.md` step 6). Dependabot's Maintenance entry names that PR already, so the
Maintenance list doesn't count. The PR is found from the commits since the previous release that
changed the package's version in `uv.lock`; when none has a PR number, the package's name is
looked for instead. Vulnerabilities this commit still has are listed as a warning: they don't
change what the notes say.

pip-audit exits 1 both when it finds a vulnerability and when it can't reach PyPI, so its exit code
isn't read: its JSON report is. No report, or a dependency it skipped, means the audit didn't run,
and the job fails saying so. A missing report is most likely PyPI out of reach, which a rerun clears
once it answers; a skip (a package gone from PyPI) isn't. Environment markers are dropped
before the audit: pip-audit would otherwise skip every dependency its own Python or platform
doesn't install (pywin32 for Windows users, backports for Python 3.11).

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


def normalized(name: str) -> str:
    """A package name as PyPI compares names (PEP 503): `jaraco.context` is `jaraco-context`."""
    return re.sub(r"[-_.]+", "-", name).lower()


def vulnerabilities(report: str) -> set[tuple[str, str]]:
    """(package, advisory id) for each finding in pip-audit's JSON report. A dependency it
    skipped wasn't audited, so the audit says nothing about it."""
    found: set[tuple[str, str]] = set()
    for dependency in json.loads(report)["dependencies"]:
        if dependency.get("skip_reason"):
            raise AuditError(f"pip-audit skipped {dependency['name']}: {dependency['skip_reason']}")
        for vuln in dependency.get("vulns", []):
            found.add((normalized(dependency["name"]), vuln["id"]))
    return found


def audit(lock: str, pyproject: str, where: str, *, shipped: bool) -> set[tuple[str, str]]:
    """The vulnerabilities in the runtime dependencies that ``lock`` pins. A ``shipped`` lock is
    exported as it is (`--frozen`): a release's lock is what its users got, even one that didn't
    match its pyproject.toml (v0.2.x); this commit's must match (`--locked`)."""
    with tempfile.TemporaryDirectory() as scratch:
        folder = Path(scratch)
        (folder / "uv.lock").write_text(lock, encoding="utf-8")
        (folder / "pyproject.toml").write_text(pyproject, encoding="utf-8")
        export = _run(
            ["uv", "export", "--frozen" if shipped else "--locked", "--no-dev", "--no-hashes"]
            + ["--no-emit-project", "-q"]
            + ["-o", "requirements.txt"],
            folder,
        )
        if export.returncode != 0:
            raise AuditError(f"uv couldn't export {where}'s lock: {export.stderr.strip()[-300:]}")
        requirements = folder / "requirements.txt"
        pins = requirements.read_text(encoding="utf-8").splitlines()
        kept: dict[str, str] = {}
        for line in pins:
            pin = line.split(";")[0].strip()
            if not pin or pin.startswith("#"):
                continue
            name = normalized(re.split(r"[=<>!~ \[]", pin, maxsplit=1)[0])
            if kept.setdefault(name, pin) != pin:
                # A lock forked by marker pins one package twice: pip-audit refuses both.
                raise AuditError(f"{where}'s lock pins {name} twice ({kept[name]}, {pin})")
        requirements.write_text("".join(f"{pin}\n" for pin in kept.values()), encoding="utf-8")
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


def _versions(root: Path, commit: str) -> dict[str, str]:
    """Each package's version in ``commit``'s uv.lock, by normalized name."""
    shown = _run(["git", "show", f"{commit}:uv.lock"], root)
    if shown.returncode != 0:
        return {}
    packages = tomllib.loads(shown.stdout).get("package", [])
    return {normalized(p["name"]): str(p.get("version")) for p in packages}


def updating_prs(root: Path, tag: str, packages: set[str]) -> dict[str, list[str]]:
    """For each package, the PRs since ``tag`` whose squash commit changed its version in uv.lock,
    as `#N` (the last `(#N)` in the commit's subject: a squash adds its own after the title's)."""
    found: dict[str, list[str]] = {package: [] for package in packages}
    log = _run(["git", "log", "--format=%H%x09%s", f"{tag}..HEAD", "--", "uv.lock"], root)
    for line in log.stdout.splitlines():
        commit, _, subject = line.partition("\t")
        numbers = re.findall(r"\(#([0-9]+)\)", subject)
        if not numbers:
            continue
        after, before = _versions(root, commit), _versions(root, f"{commit}^")
        for package in packages:
            if after.get(package) != before.get(package):
                found[package].append(f"#{numbers[-1]}")
    return found


def release_text(section: str) -> str:
    """The version's own text: what comes before its first `### ` category heading."""
    heading = re.search(r"^### ", section, re.MULTILINE)
    return section[: heading.start()] if heading else section


def unnamed(fixed: set[tuple[str, str]], text: str, prs: dict[str, list[str]]) -> list[str]:
    """Each fixed package the release's text doesn't account for: by one of the PRs that updated
    it, or by its name when no PR did."""
    missing: list[str] = []
    lowered = text.lower()
    for package in sorted({package for package, _ in fixed}):
        numbers = prs.get(package, [])
        if numbers:
            if not any(re.search(rf"{re.escape(n)}(?![0-9])", text) for n in numbers):
                missing.append(f"{package} ({' or '.join(numbers)})")
        else:
            # Its parts joined by any of `-_.`, not inside a longer name: `jaraco.context` names
            # jaraco-context, `idna.` at a sentence's end names idna, `httpx` isn't httpx-sse.
            parts = r"[-_.]+".join(re.escape(part) for part in package.split("-"))
            before, after = r"(?<![a-z0-9])(?<![a-z0-9][-_.])", r"(?![a-z0-9]|[-_.][a-z0-9])"
            if not re.search(before + parts + after, lowered):
                missing.append(package)
    return missing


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
            shipped=True,
        )
        now = audit(
            (root / "uv.lock").read_text(encoding="utf-8"), pyproject, "this commit", shipped=False
        )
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
    missing = unnamed(fixed, release_text(section), updating_prs(root, tag, {p for p, _ in fixed}))
    if missing:
        print(
            f"::error::The release text at the top of CHANGELOG.md's {version} section doesn't "
            f"say this release fixes {', '.join(missing)}: name the PR in the **Security "
            f"release:** line if users were exposed, or in a line of its own if they weren't "
            f"(docs/releasing.md step 6)."
        )
        return NOT_NAMED
    return 0


if __name__ == "__main__":
    sys.exit(main())
