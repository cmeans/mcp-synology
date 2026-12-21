"""Shared fixtures for the Surveillance Station module's tests."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from mcp_synology.modules.surveillance import export

if TYPE_CHECKING:
    from collections.abc import Iterator


@pytest.fixture(autouse=True)
def _forget_nas_failures() -> Iterator[None]:
    """download_recording remembers an export the NAS failed, per process: each test
    starts with none, so one test's failure can't change another's reply."""
    export._nas_failed.clear()
    export._retry_offered.clear()
    yield
    export._nas_failed.clear()
    export._retry_offered.clear()
