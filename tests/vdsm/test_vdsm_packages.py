"""The Package Center module (#1035) on virtual-dsm, every DSM version.

The catalog comes from Synology, so a test that reads it needs the NAS to reach the internet;
its versions move, so nothing here names one.

Run with: uv run pytest -m vdsm -v tests/vdsm/test_vdsm_packages.py --dsm-version 7.2.2
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from mcp_synology.modules.packages.details import get_package
from mcp_synology.modules.packages.installed import list_packages
from mcp_synology.modules.packages.search import search_packages
from tests.vdsm.config import CONTAINER_PACKAGES

pytestmark = pytest.mark.vdsm


async def test_the_installed_packages(admin_client: Any, dsm_version: str) -> None:
    text = await list_packages(admin_client[0])
    assert CONTAINER_PACKAGES[dsm_version] in text
    assert "SynologyPhotos" in text and "SnapshotReplication" in text
    assert "with an update" in text.splitlines()[0]
    assert "incomplete" not in text


async def test_an_ordinary_user_sees_only_some(nas_client: Any, dsm_version: str) -> None:
    text = await list_packages(nas_client[0])
    assert "that this account can see" in text and "This list may be incomplete" in text
    assert "SynologyPhotos" in text
    assert CONTAINER_PACKAGES[dsm_version] not in text


async def test_one_package(admin_client: Any) -> None:
    text = await get_package(admin_client[0], "synology photos")
    assert "SynologyPhotos" in text and "Synology Application Service (" in text
    text = await get_package(admin_client[0], "SynologyApplicationService")
    assert "Needed by\n  Synology Photos (" in text


async def test_the_catalog(admin_client: Any) -> None:
    text = await search_packages(admin_client[0], query="hyper backup")
    assert "HyperBackup" in text
    text = await get_package(admin_client[0], "HyperBackup")
    assert "Catalog version:" in text


async def test_the_catalog_refuses_an_ordinary_user(nas_client: Any) -> None:
    with pytest.raises(ToolError) as exc:
        await search_packages(nas_client[0])
    assert json.loads(str(exc.value))["error"]["code"] == "permission_denied"
