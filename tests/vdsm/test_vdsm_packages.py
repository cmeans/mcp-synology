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

from mcp_synology.modules.packages.control import control_package, uninstall_package
from mcp_synology.modules.packages.details import get_package
from mcp_synology.modules.packages.installed import list_packages
from mcp_synology.modules.packages.installing import install_package, update_package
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


async def _refused(call: Any) -> dict[str, Any]:
    with pytest.raises(ToolError) as exc:
        await call
    error: dict[str, Any] = json.loads(str(exc.value))["error"]
    return error


async def test_install_stop_start_and_uninstall(admin_client: Any) -> None:
    """Text Editor: about 2 MB, needs nothing, and no other test uses it."""
    client = admin_client[0]
    text = await install_package(client, "Text Editor")
    assert text.startswith("Installed Text Editor (TextEditor), version "), text
    assert text.endswith(": running.")
    try:
        assert "already installed" in await install_package(client, "TextEditor")
        assert "up to date" in await update_package(client, "TextEditor")
        text = await control_package(client, "TextEditor", "stop")
        assert text.startswith("Stopped Text Editor")
        text = await control_package(client, "TextEditor", "start")
        assert text.startswith("Started Text Editor")
    finally:
        text = await uninstall_package(client, "TextEditor")
    assert text.startswith("Uninstalled Text Editor")
    assert (await _refused(uninstall_package(client, "TextEditor")))["code"] == "not_found"


async def test_what_the_tools_refuse(admin_client: Any, dsm_version: str) -> None:
    """DSM itself accepts all but the second and third."""
    client = admin_client[0]
    error = await _refused(control_package(client, "FileStation", "stop"))
    assert "doesn't let" in error["message"]
    needed = "SynologyApplicationService"
    error = await _refused(control_package(client, needed, "stop"))
    assert "Synology Photos" in error["message"]
    error = await _refused(uninstall_package(client, needed))
    assert "Synology Photos" in error["message"]
    error = await _refused(install_package(client, "MariaDB10"))
    assert error["code"] == "not_supported"
    error = await _refused(install_package(client, "phpMyAdmin"))
    if dsm_version == "7.1":  # there it needs MariaDB 10, too
        assert "phpMyAdmin needs MariaDB 10" in error["message"]
    else:
        assert error["param"] == "include_others" and "Web Station" in error["message"]


async def test_a_stopped_package_still_needs_its_own(admin_client: Any) -> None:
    """For an uninstall; a stop then goes through."""
    client = admin_client[0]
    needed = "SynologyApplicationService"
    await control_package(client, "SynologyPhotos", "stop")
    try:
        error = await _refused(uninstall_package(client, needed))
        assert "Synology Photos" in error["message"]
        assert "Stopped" in await control_package(client, needed, "stop")
        await control_package(client, needed, "start")
    finally:
        await control_package(client, "SynologyPhotos", "start")


async def test_an_ordinary_user_changes_nothing(nas_client: Any) -> None:
    client = nas_client[0]
    for call in (
        control_package(client, "SynologyPhotos", "stop"),
        uninstall_package(client, "SynologyPhotos"),
        update_package(client, "SynologyPhotos"),
        install_package(client, "TextEditor"),
    ):
        assert (await _refused(call))["code"] == "permission_denied"
