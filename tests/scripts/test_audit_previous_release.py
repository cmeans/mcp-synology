"""Tests for scripts/audit_previous_release.py, CI's release-audit job (#1005).

pip-audit itself isn't run here (it needs PyPI): `audit`, or the commands it runs, are replaced.
The script was run against the real tool when written: v0.13.0 against 0.14.0 found nothing, and
with PyPI unreachable it exited 3, not as a finding.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from types import ModuleType

_SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
# A hook's location variables would aim these tests' git at the real repository (#522).
_GIT_DROPPED = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_COMMON_DIR",
    "GIT_OBJECT_DIRECTORY",
    "GIT_REFERENCE_BACKEND",
)
_CHANGELOG = """# Changelog

## Unreleased

## 1.3.0 (2026-12-21)

**Security release:** updates httpx, whose 0.1 shipped GHSA-x (#20).

**Dependencies:** urllib3's advisory (#21) didn't reach users.

### Maintenance

- **Bump httpx** (#20)
- **Bump urllib3** (#21)
- **Bump anyio** (#22)

## 1.2.0 (2026-12-01)

- Old.
"""


def _load() -> ModuleType:
    if str(_SCRIPTS) not in sys.path:
        sys.path.insert(0, str(_SCRIPTS))
    spec = importlib.util.spec_from_file_location(
        "audit_previous_release", _SCRIPTS / "audit_previous_release.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


script = _load()


def _git(root: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
        + ["-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", *args],
        cwd=root,
        check=True,
        capture_output=True,
    )


def _lock(**versions: str) -> str:
    return "".join(
        f'[[package]]\nname = "{name.replace("_", ".")}"\nversion = "{version}"\n\n'
        for name, version in versions.items()
    )


OLD = _lock(httpx="0.1", urllib3="1", anyio="4", jaraco_context="5")
NEW = _lock(httpx="0.2", urllib3="2", anyio="5", jaraco_context="6", idna="3")


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A repo at 1.3.0 whose dependencies were bumped by PRs since v1.2.0."""
    for name in _GIT_DROPPED:
        monkeypatch.delenv(name, raising=False)
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    (root / "uv.lock").write_text(OLD, encoding="utf-8")
    (root / "pyproject.toml").write_text('[project]\nversion = "1.2.0"\n', encoding="utf-8")
    (root / "CHANGELOG.md").write_text(_CHANGELOG, encoding="utf-8")
    _git(root, "add", ".")
    _git(root, "commit", "-q", "-m", "release: 1.2.0 (#10)")
    for tag in ("v1.1.0", "v1.2.0rc1", "v1.2.0"):
        _git(root, "tag", tag)
    steps = [
        (
            "chore(deps): bump httpx (#20)",
            {"httpx": "0.2", "urllib3": "1", "anyio": "4", "jaraco_context": "5"},
        ),
        (
            "chore(deps): bump urllib3 (#21)",
            {"httpx": "0.2", "urllib3": "2", "anyio": "4", "jaraco_context": "5"},
        ),
        (
            "fix: x (#30) (#22)",
            {"httpx": "0.2", "urllib3": "2", "anyio": "5", "jaraco_context": "5"},
        ),
        ("no PR", {"httpx": "0.2", "urllib3": "2", "anyio": "5", "jaraco_context": "6"}),
    ]
    for message, versions in steps:
        (root / "uv.lock").write_text(_lock(**versions), encoding="utf-8")
        _git(root, "commit", "-q", "-am", message)
    (root / "uv.lock").write_text(NEW, encoding="utf-8")
    (root / "pyproject.toml").write_text('[project]\nversion = "1.3.0"\n', encoding="utf-8")
    _git(root, "commit", "-q", "-am", "release: 1.3.0 (#23)")
    return root


def _fake_audit(
    monkeypatch: pytest.MonkeyPatch, before: set[tuple[str, str]], now: set[tuple[str, str]]
) -> list[str]:
    seen: list[str] = []

    def audit(lock: str, pyproject: str, where: str, *, shipped: bool) -> set[tuple[str, str]]:
        seen.append(f"{where} shipped={shipped}")
        return before if lock == OLD else now

    monkeypatch.setattr(script, "audit", audit)
    return seen


def test_the_report_is_read_not_the_exit_code() -> None:
    """The JSON shape pip-audit 2.10.1 writes; one advisory listed twice is one finding."""
    report = {
        "dependencies": [
            {"name": "Requests", "version": "2.25.0", "vulns": [{"id": "PYSEC-1"}, {"id": "P-2"}]},
            {"name": "requests", "version": "2.25.0", "vulns": [{"id": "PYSEC-1"}]},
            {"name": "jaraco.context", "version": "5", "vulns": [{"id": "G-9"}]},
            {"name": "idna", "version": "3.0", "vulns": []},
        ],
        "fixes": [],
    }
    assert script.vulnerabilities(json.dumps(report)) == {
        ("requests", "PYSEC-1"),
        ("requests", "P-2"),
        ("jaraco-context", "G-9"),
    }


def test_a_skipped_dependency_is_an_audit_that_didnt_run() -> None:
    report = {"dependencies": [{"name": "x", "skip_reason": "Dependency not found on PyPI"}]}
    with pytest.raises(script.AuditError, match="skipped x"):
        script.vulnerabilities(json.dumps(report))


def test_the_previous_tag_is_the_newest_final_release(repo: Path) -> None:
    assert script.previous_tag(repo, "1.3.0") == "v1.2.0"
    # This version's own tag, once it exists (a rerun after tagging), isn't its previous.
    _git(repo, "tag", "v1.3.0")
    assert script.previous_tag(repo, "1.3.0") == "v1.2.0"


def test_no_earlier_tag_is_an_audit_that_didnt_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in _GIT_DROPPED:
        monkeypatch.delenv(name, raising=False)
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "commit", "-q", "--allow-empty", "-m", "first")
    _git(tmp_path, "tag", "v1.0.0rc1")
    with pytest.raises(script.AuditError, match="no earlier release tag"):
        script.previous_tag(tmp_path, "1.0.0")


def test_the_prs_that_updated_a_package_are_found(repo: Path) -> None:
    """The last `(#N)` of each squash commit that changed the package's version in uv.lock."""
    prs = script.updating_prs(repo, "v1.2.0", {"httpx", "urllib3", "anyio", "jaraco-context"})
    # jaraco.context's commit has no PR number, and the release commit kept its version.
    assert prs == {"httpx": ["#20"], "urllib3": ["#21"], "anyio": ["#22"], "jaraco-context": []}


def test_fixes_the_release_text_names_pass(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    seen = _fake_audit(monkeypatch, {("httpx", "GHSA-x"), ("urllib3", "GHSA-y")}, set())
    assert script.main(repo) == 0
    # The shipped lock as it is; this commit's must match its pyproject.toml.
    assert seen == ["v1.2.0 shipped=True", "this commit shipped=False"]
    assert "1.3.0 fixes, since v1.2.0: httpx (GHSA-x); urllib3 (GHSA-y)." in capsys.readouterr().out


def test_dependabots_maintenance_entry_doesnt_count(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """#22 is named only in the Maintenance list, where every Dependabot PR's entry is."""
    _fake_audit(monkeypatch, {("anyio", "GHSA-z")}, set())
    assert script.main(repo) == script.NOT_NAMED
    out = capsys.readouterr().out
    assert "::error::" in out and "fixes anyio (#22)" in out and "step 6" in out


def test_without_a_pr_the_package_name_is_looked_for() -> None:
    text = script.release_text(_CHANGELOG.split("## 1.3.0 (2026-12-21)")[1])
    fixed = {("jaraco-context", "G-1")}
    assert script.unnamed(fixed, text, {"jaraco-context": []}) == ["jaraco-context"]
    # Written as the project writes it, dotted, it counts.
    assert script.unnamed(fixed, text + "jaraco.context too.", {"jaraco-context": []}) == []
    # A name inside another isn't it: `httpx` doesn't name `httpx-sse`.
    assert script.unnamed({("httpx-sse", "G-2")}, text, {}) == ["httpx-sse"]


def test_a_name_at_a_sentences_end_counts() -> None:
    assert script.unnamed({("idna", "G")}, "This release updates idna.", {"idna": []}) == []
    assert script.unnamed({("idna", "G")}, "idna-3.21 only", {"idna": []}) == ["idna"]


def test_a_forked_lock_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    """Two pins of one package under different markers: pip-audit would refuse them, and the
    job would blame PyPI."""

    def run(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
        (cwd / "requirements.txt").write_text(
            "idna==3.10 ; python_version < '3.12'\nidna==3.20 ; python_version >= '3.12'\n"
            "anyio==4.0\nanyio==4.0 ; sys_platform == 'win32'\n",
            encoding="utf-8",
        )
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(script, "_run", run)
    with pytest.raises(script.AuditError, match=r"pins idna twice \(idna==3.10, idna==3.20\)"):
        script.audit("lock", "[project]\n", "v1.2.0", shipped=True)


def test_a_pr_number_inside_another_isnt_it() -> None:
    assert script.unnamed({("httpx", "G-1")}, "see #200", {"httpx": ["#20"]}) == ["httpx (#20)"]


def test_one_still_there_warns_but_isnt_a_fix(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _fake_audit(monkeypatch, {("idna", "G-4")}, {("idna", "G-4")})
    assert script.main(repo) == 0
    out = capsys.readouterr().out
    assert "::warning::" in out and "idna (G-4)" in out and "No known vulnerability" in out


def test_an_audit_that_didnt_run_fails_as_that(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def audit(lock: str, pyproject: str, where: str, *, shipped: bool) -> set[tuple[str, str]]:
        raise script.AuditError("pip-audit wrote no report")

    monkeypatch.setattr(script, "audit", audit)
    assert script.main(repo) == script.DIDNT_RUN
    assert "::error::The dependency audit didn't run" in capsys.readouterr().out


def test_no_section_for_the_version_fails(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_audit(monkeypatch, set(), set())
    (repo / "CHANGELOG.md").write_text("# Changelog\n", encoding="utf-8")
    assert script.main(repo) == script.NOT_NAMED


def _fake_commands(
    monkeypatch: pytest.MonkeyPatch, report: dict[str, object] | None
) -> list[object]:
    """Replace uv and pip-audit: uv writes pins with a marker, pip-audit writes ``report``."""
    calls: list[object] = []

    def run(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        if args[0] == "uv":
            (cwd / "requirements.txt").write_text(
                "anyio==4.0\npywin32==311 ; sys_platform == 'win32'\n\n", encoding="utf-8"
            )
        else:
            calls.append((cwd / "requirements.txt").read_text(encoding="utf-8"))
            if report is not None:
                (cwd / "report.json").write_text(json.dumps(report), encoding="utf-8")
        return subprocess.CompletedProcess(args, 1 if args[0] == "uvx" else 0, "", "")

    monkeypatch.setattr(script, "_run", run)
    return calls


def test_the_audit_runs_every_runtime_pin_fresh(monkeypatch: pytest.MonkeyPatch) -> None:
    """Runtime pins only (`--no-dev`), markers dropped so none is skipped for this runner's
    platform or Python, and an empty cache of its own: a cached answer passed with PyPI
    unreachable."""
    calls = _fake_commands(monkeypatch, {"dependencies": [{"name": "anyio", "vulns": []}]})
    assert script.audit("lock", "[project]\n", "v1.2.0", shipped=True) == set()
    export, pip_audit, pins = calls
    assert isinstance(export, list) and isinstance(pip_audit, list)
    assert export[:3] == ["uv", "export", "--frozen"] and "--no-dev" in export
    assert pins == "anyio==4.0\npywin32==311\n"
    assert pip_audit[pip_audit.index("--cache-dir") + 1].endswith("cache")
    assert "--no-deps" in pip_audit


def test_this_commits_lock_must_match(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _fake_commands(monkeypatch, {"dependencies": []})
    script.audit("lock", "[project]\n", "this commit", shipped=False)
    export = calls[0]
    assert isinstance(export, list) and export[:3] == ["uv", "export", "--locked"]


def test_a_missing_report_is_an_audit_that_didnt_run(monkeypatch: pytest.MonkeyPatch) -> None:
    """pip-audit exits 1 with no report when PyPI can't be reached: that isn't a finding."""
    _fake_commands(monkeypatch, None)
    with pytest.raises(script.AuditError, match="PyPI couldn't be reached"):
        script.audit("lock\n", "[project]\n", "v1.2.0", shipped=True)
