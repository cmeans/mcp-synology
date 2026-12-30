"""The shared check that a DSM package is installed and running (#1035)."""

from __future__ import annotations

from typing import Any

import pytest

from mcp_synology.core.packages import package_problem, package_state

NEEDED = [("A", "Alpha"), ("B", "Beta")]


def reply(**status: str | None) -> dict[str, Any]:
    return {"packages": [{"id": k, "additional": {"status": v}} for k, v in status.items()]}


def test_all_running_is_no_problem() -> None:
    assert package_problem(reply(A="running", B="running", C="stop"), NEEDED) is None


@pytest.mark.parametrize(
    ("packages", "text", "retryable", "advice"),
    [
        (reply(B="running"), "Alpha isn't installed", False, "install it"),
        (reply(A="running", B="stop"), "Beta isn't running", False, "start it"),
        (reply(A="running", B="starting"), "Beta is still starting", True, "try again shortly"),
        (reply(A="starting", B="starting"), "Alpha is still starting", True, "try again"),
        (reply(A="starting", B="stop"), "Beta isn't running", False, "start it"),
        (reply(A="starting"), "Beta isn't installed", False, "install it"),
        (reply(A="upgrading", B="running"), "Alpha isn't running", False, "start it"),
        (reply(A=None, B="running"), "Alpha isn't running", False, "start it"),
    ],
)
def test_the_first_problem_is_named(
    packages: dict[str, Any], text: str, retryable: bool, advice: str
) -> None:
    problem = package_problem(packages, NEEDED)
    assert problem is not None
    assert (problem.text, problem.retryable) == (text, retryable)
    assert advice in problem.suggestion


@pytest.mark.parametrize("odd", [None, [], {}, {"packages": None}, {"packages": ["A", {}]}])
def test_an_odd_reply_reads_as_not_installed(odd: Any) -> None:
    problem = package_problem(odd, NEEDED)
    assert problem is not None and problem.text == "Alpha isn't installed"


def test_states() -> None:
    states = {s: package_state({"additional": {"status": s}}) for s in ("running", "stop", "odd")}
    assert states == {"running": "running", "stop": "stopped", "odd": "odd"}
    assert package_state({}) == "unknown"
