"""Tests for scripts/audit_previous_release.py, CI's release-audit job (#1005).

pip-audit itself isn't run here (it needs PyPI): `audit` is replaced. The script was run against
the real tool when written: v0.13.0 against 0.14.0 found nothing, and with PyPI unreachable it
exited 3, not as a finding.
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

### Maintenance

- **Bump the uv group: urllib3 1→2** (#21)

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


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A repo at 1.3.0 with earlier tags, as a release PR's checkout has them."""
    for name in _GIT_DROPPED:
        monkeypatch.delenv(name, raising=False)
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    (root / "uv.lock").write_text("old lock\n", encoding="utf-8")
    (root / "pyproject.toml").write_text('[project]\nversion = "1.2.0"\n', encoding="utf-8")
    (root / "CHANGELOG.md").write_text(_CHANGELOG, encoding="utf-8")
    _git(root, "add", ".")
    _git(root, "commit", "-q", "-m", "1.2.0")
    for tag in ("v1.1.0", "v1.2.0rc1", "v1.2.0"):
        _git(root, "tag", tag)
    (root / "uv.lock").write_text("new lock\n", encoding="utf-8")
    (root / "pyproject.toml").write_text('[project]\nversion = "1.3.0"\n', encoding="utf-8")
    _git(root, "commit", "-q", "-am", "release 1.3.0")
    return root


def _fake_audit(
    monkeypatch: pytest.MonkeyPatch, by_lock: dict[str, set[tuple[str, str]]]
) -> list[str]:
    seen: list[str] = []

    def audit(lock: str, pyproject: str, where: str) -> set[tuple[str, str]]:
        seen.append(where)
        return by_lock[lock]

    monkeypatch.setattr(script, "audit", audit)
    return seen


def test_the_report_is_read_not_the_exit_code() -> None:
    """The JSON shape pip-audit 2.10.1 writes; one advisory listed twice is one finding."""
    report = {
        "dependencies": [
            {"name": "Requests", "version": "2.25.0", "vulns": [{"id": "PYSEC-1"}, {"id": "P-2"}]},
            {"name": "requests", "version": "2.25.0", "vulns": [{"id": "PYSEC-1"}]},
            {"name": "idna", "version": "3.0", "vulns": []},
            {"name": "local", "skip_reason": "not on PyPI"},
        ],
        "fixes": [],
    }
    assert script.vulnerabilities(json.dumps(report)) == {
        ("requests", "PYSEC-1"),
        ("requests", "P-2"),
    }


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


def test_a_fix_the_notes_name_passes(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    seen = _fake_audit(
        monkeypatch,
        {"old lock\n": {("httpx", "GHSA-x"), ("urllib3", "GHSA-y")}, "new lock\n": set()},
    )
    assert script.main(repo) == 0
    assert seen == ["v1.2.0", "this commit"]
    assert "1.3.0 fixes, since v1.2.0: httpx (GHSA-x); urllib3 (GHSA-y)." in capsys.readouterr().out


def test_a_fix_the_notes_dont_name_fails(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _fake_audit(monkeypatch, {"old lock\n": {("anyio", "GHSA-z")}, "new lock\n": set()})
    assert script.main(repo) == script.NOT_NAMED
    out = capsys.readouterr().out
    assert "::error::" in out and "doesn't name anyio" in out and "Security release" in out


def test_a_name_inside_another_isnt_a_mention(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`httpx` in the notes doesn't name `httpx-sse`, nor `url` `urllib3`."""
    _fake_audit(monkeypatch, {"old lock\n": {("httpx-sse", "G-1")}, "new lock\n": set()})
    assert script.main(repo) == script.NOT_NAMED
    assert script.unnamed({("url", "G-2"), ("httpx", "G-3")}, _CHANGELOG.lower()) == ["url"]


def test_one_still_there_warns_but_isnt_a_fix(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _fake_audit(monkeypatch, {"old lock\n": {("idna", "G-4")}, "new lock\n": {("idna", "G-4")}})
    assert script.main(repo) == 0
    out = capsys.readouterr().out
    assert "::warning::" in out and "idna (G-4)" in out and "No known vulnerability" in out


def test_an_audit_that_didnt_run_fails_as_that(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def audit(lock: str, pyproject: str, where: str) -> set[tuple[str, str]]:
        raise script.AuditError("pip-audit wrote no report")

    monkeypatch.setattr(script, "audit", audit)
    assert script.main(repo) == script.DIDNT_RUN
    assert "::error::The dependency audit didn't run" in capsys.readouterr().out


def test_no_section_for_the_version_fails(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_audit(monkeypatch, {})
    (repo / "CHANGELOG.md").write_text("# Changelog\n", encoding="utf-8")
    assert script.main(repo) == script.NOT_NAMED


def test_a_missing_report_is_an_audit_that_didnt_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """pip-audit exits 1 with no report when PyPI can't be reached: that isn't a finding."""

    def run(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args, 1 if args[0] == "uvx" else 0, "", "")

    monkeypatch.setattr(script, "_run", run)
    with pytest.raises(script.AuditError, match="PyPI couldn't be reached"):
        script.audit("lock\n", "[project]\n", "v1.2.0")
