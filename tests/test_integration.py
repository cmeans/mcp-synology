"""Integration tests — requires a real Synology NAS.

Run with: uv run pytest -m integration
Requires: tests/integration_config.yaml (see integration_config.yaml.example)

These tests hit the real DSM API over HTTP. They verify that our client,
auth, and module code works against an actual NAS — not mocked responses.

Search and DirSize need no recovery delays between calls. Their old
intermittent failures were the unquoted task ID (#121), not load.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from pathlib import Path
from typing import Any

import pytest
import yaml
from mcp.server.mcpserver.exceptions import ToolError

from mcp_synology.core.auth import AuthManager
from mcp_synology.core.client import DsmClient
from mcp_synology.core.config.models import AppConfig
from mcp_synology.modules.filestation.listing import list_files, list_recycle_bin, list_shares
from mcp_synology.modules.filestation.metadata import get_dir_size, get_file_info
from mcp_synology.modules.filestation.operations.copy_move import copy_files, move_files
from mcp_synology.modules.filestation.operations.create import create_folder
from mcp_synology.modules.filestation.operations.delete import delete_files
from mcp_synology.modules.filestation.operations.rename import rename
from mcp_synology.modules.filestation.search import search_files
from mcp_synology.modules.filestation.transfer import download_file, upload_file
from mcp_synology.modules.system.info import get_system_info
from mcp_synology.modules.system.utilization import get_resource_usage
from tests.personas import Persona, ReauthSpy

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Config & fixtures
# ---------------------------------------------------------------------------

_CONFIG_PATH = Path(__file__).parent / "integration_config.yaml"

# Default test paths — override in integration_config.yaml under test_paths:
_DEFAULT_TEST_PATHS: dict[str, str] = {
    "existing_share": "/home",
    "search_folder": "/home",
    "search_keyword": "test",
    "writable_folder": "/home/Test-Resources",
}


def _load_integration_config() -> tuple[AppConfig, dict[str, str]]:
    """Load config and test paths from integration_config.yaml."""
    if not _CONFIG_PATH.exists():
        pytest.skip(
            f"Integration config not found: {_CONFIG_PATH}\n"
            "Copy integration_config.yaml.example → integration_config.yaml "
            "and fill in NAS details."
        )

    raw = yaml.safe_load(_CONFIG_PATH.read_text(encoding="utf-8"))
    test_paths = {**_DEFAULT_TEST_PATHS, **raw.pop("test_paths", {})}
    # Store admin_config path in test_paths for later use
    admin_config = raw.pop("admin_config", None)
    if admin_config:
        test_paths["admin_config"] = admin_config
    # Whether nas_client's account is an admin (see nas_persona); not an AppConfig key.
    is_admin = raw.pop("is_admin", None)
    if isinstance(is_admin, bool):
        test_paths["is_admin"] = str(is_admin).lower()
    # These tests use the real home directory: keep them off the update-check state (#314).
    raw.setdefault("check_for_updates", False)
    config = AppConfig(**raw)
    return config, test_paths


@pytest.fixture
def nas_persona(integration_config: tuple[AppConfig, dict[str, str]]) -> Persona:
    """The real-NAS persona, from ``is_admin`` in integration_config.yaml."""
    config, test_paths = integration_config
    flag = test_paths.get("is_admin")
    username = config.auth.username if config.auth else None
    return Persona(username=username, is_admin=None if flag is None else flag == "true")


@pytest.fixture
def integration_config() -> tuple[AppConfig, dict[str, str]]:
    """Provide integration config and test paths."""
    return _load_integration_config()


@pytest.fixture
async def refresh_search_index() -> Any:
    """Async callback to register a runtime-created path with the search index.

    Default no-op for real-NAS integration runs — Synology NAS shares are
    typically indexed and the indexer picks up changes within seconds.
    Overridden in tests/vdsm/conftest.py to invoke `synoindex -A -d` via
    SSH on the vdsm container, where DSM Universal Search on non-indexed
    shares can take several minutes to crawl runtime-created subdirectories.
    """

    async def _noop(_path: str) -> None:
        return None

    return _noop


@pytest.fixture
async def nas_client(
    integration_config: tuple[AppConfig, dict[str, str]],
) -> Any:
    """Provide an authenticated DsmClient connected to a real NAS.

    Yields (client, auth, config, test_paths).
    """
    config, test_paths = integration_config
    conn = config.connection
    assert conn is not None, "integration_config.yaml must have a connection section"

    protocol = "https" if conn.https else "http"
    base_url = f"{protocol}://{conn.host}:{conn.port}"

    client = DsmClient(
        base_url=base_url,
        verify_ssl=conn.verify_ssl,
        timeout=conn.timeout,
    )

    async with client:
        # Populate API cache from real NAS
        cache = await client.query_api_info()
        logger.info("API cache: %d APIs discovered", len(cache))

        # Log only the APIs we actually use
        _relevant = [
            "SYNO.FileStation.List",
            "SYNO.FileStation.Search",
            "SYNO.FileStation.CopyMove",
            "SYNO.FileStation.Delete",
            "SYNO.FileStation.CreateFolder",
            "SYNO.FileStation.Rename",
            "SYNO.FileStation.DirSize",
            "SYNO.FileStation.Info",
            "SYNO.FileStation.Upload",
            "SYNO.FileStation.Download",
            "SYNO.DSM.Info",
        ]
        for api_name in _relevant:
            entry = cache.get(api_name)
            if entry:
                fmt = f", format={entry.request_format}" if entry.request_format else ""
                logger.info("  %s: v%d–v%d%s", api_name, entry.min_version, entry.max_version, fmt)

        # Authenticate
        auth = AuthManager(config, client)
        sid = await auth.login()
        logger.info("Authenticated, SID=%s...", sid[:8])

        yield client, auth, config, test_paths

        # Cleanup
        await auth.logout()


# ---------------------------------------------------------------------------
# Admin fixture (for APIs requiring admin privileges)
# ---------------------------------------------------------------------------


@pytest.fixture
async def admin_client(
    integration_config: tuple[AppConfig, dict[str, str]],
) -> Any:
    """Provide an authenticated admin DsmClient.

    Uses the admin_config path from integration_config.yaml.
    Skips if no admin config is configured.
    Yields (client, auth, config, test_paths).
    """
    _, test_paths = integration_config
    admin_config_path = test_paths.get("admin_config")
    if not admin_config_path:
        pytest.skip("No admin_config path in integration_config.yaml")

    admin_path = Path(admin_config_path).expanduser()
    if not admin_path.exists():
        pytest.skip(f"Admin config not found: {admin_path}")

    raw = yaml.safe_load(admin_path.read_text(encoding="utf-8"))
    raw.setdefault("check_for_updates", False)
    admin_cfg = AppConfig(**raw)
    conn = admin_cfg.connection
    assert conn is not None

    protocol = "https" if conn.https else "http"
    base_url = f"{protocol}://{conn.host}:{conn.port}"

    client = DsmClient(
        base_url=base_url,
        verify_ssl=conn.verify_ssl,
        timeout=conn.timeout,
    )

    async with client:
        await client.query_api_info()
        auth = AuthManager(admin_cfg, client)
        sid = await auth.login()
        logger.info("Admin authenticated, SID=%s...", sid[:8])

        yield client, auth, admin_cfg, test_paths

        await auth.logout()


# ---------------------------------------------------------------------------
# Helper to unpack the fixture
# ---------------------------------------------------------------------------


def _unpack(nas_client: Any) -> tuple[DsmClient, AuthManager, AppConfig, dict[str, str]]:
    return nas_client  # type: ignore[return-value]


def _skip_unless_write(config: AppConfig) -> None:
    """Skip the test if filestation permission is not 'write'."""
    fs_config = config.modules.get("filestation")
    if not fs_config or fs_config.permission != "write":
        pytest.skip("Write permission required — set permission: write in integration config")


# ---------------------------------------------------------------------------
# Connection & Auth
# ---------------------------------------------------------------------------


@pytest.mark.integration
class TestConnection:
    """Verify basic connectivity and authentication."""

    async def test_api_info_populated(self, nas_client: Any) -> None:
        """API cache should contain FileStation APIs."""
        client, _, _, _ = _unpack(nas_client)
        assert "SYNO.FileStation.List" in client.apis
        assert "SYNO.FileStation.Search" in client.apis
        assert "SYNO.FileStation.CopyMove" in client.apis

    async def test_dsm_info(self, nas_client: Any) -> None:
        """Should be able to fetch DSM version info."""
        client, _, _, _ = _unpack(nas_client)
        info = await client.fetch_dsm_info()
        assert "version_string" in info or "version" in info
        logger.info("DSM version: %s", info)

    async def test_api_versions_logged(self, nas_client: Any) -> None:
        """Log negotiated versions for key APIs (visual check in -v output)."""
        client, _, _, _ = _unpack(nas_client)
        for api_name in [
            "SYNO.FileStation.List",
            "SYNO.FileStation.Search",
            "SYNO.FileStation.CopyMove",
            "SYNO.FileStation.Delete",
        ]:
            entry = client.apis.get(api_name)
            assert entry is not None, f"{api_name} not in API cache"
            logger.info(
                "%s: v%d–v%d, request_format=%s",
                api_name,
                entry.min_version,
                entry.max_version,
                entry.request_format,
            )


# ---------------------------------------------------------------------------
# Listing
# ---------------------------------------------------------------------------


@pytest.mark.integration
class TestListing:
    """Test list_shares and list_files against real NAS."""

    async def test_list_shares(self, nas_client: Any) -> None:
        """Should return formatted table with at least one share."""
        client, _, _, _ = _unpack(nas_client)
        result = await list_shares(client)
        assert "Name" in result  # table header
        logger.info("list_shares output:\n%s", result)

    async def test_list_shares_shows_volume_free_space_not_zero_size(self, nas_client: Any) -> None:
        """#151: DSM sends no per-share size, so every share read "0 B". Each row
        now shows its volume and that volume's free space."""
        import re

        client, _, _, _ = _unpack(nas_client)
        result = await list_shares(client)
        assert "0 B" not in result, result
        assert re.search(r"volume\w*\d", result), result
        assert re.search(r"\d+(\.\d)? (?:[KMGT]i)?B of \d+(\.\d)? (?:[KMGT]i)?B", result), result
        assert "get_dir_size" in result

    async def test_list_files_existing_share(self, nas_client: Any) -> None:
        """Should list files in a known share."""
        client, _, _, paths = _unpack(nas_client)
        result = await list_files(client, path=paths["existing_share"])
        logger.info("list_files(%s):\n%s", paths["existing_share"], result)

    async def test_list_files_root(self, nas_client: Any) -> None:
        """Listing '/' may fail on some DSM versions — verify graceful handling."""
        client, _, _, _ = _unpack(nas_client)
        # On some DSM versions, listing '/' via FileStation.List fails (error 401).
        # Use list_shares instead. Here we just verify it doesn't crash hard.
        try:
            result = await list_files(client, path="/")
            logger.info("list_files(/):\n%s", result)
        except ToolError as e:
            logger.info("list_files(/) raised ToolError (expected on some DSM): %s", e)

    async def test_list_files_sorted_by_size(self, nas_client: Any) -> None:
        """List files sorted by size descending."""
        client, _, _, paths = _unpack(nas_client)
        result = await list_files(
            client, path=paths["existing_share"], sort_by="size", sort_direction="desc"
        )
        logger.info("list_files sorted by size:\n%s", result)

    async def test_list_files_with_limit(self, nas_client: Any) -> None:
        """List files with a small limit to test pagination."""
        client, _, _, paths = _unpack(nas_client)
        result = await list_files(client, path=paths["existing_share"], limit=3)
        logger.info("list_files limit=3:\n%s", result)

    async def test_list_files_invalid_path(self, nas_client: Any) -> None:
        """Listing a non-existent path should raise ToolError."""
        client, _, _, _ = _unpack(nas_client)
        with pytest.raises(ToolError) as exc_info:
            await list_files(client, path="/zzz_nonexistent_share_999")
        body = json.loads(str(exc_info.value))
        assert body["status"] == "error"
        logger.info("list_files(invalid) raised ToolError: %s", exc_info.value)


# ---------------------------------------------------------------------------
# Search
# ---------------------------------------------------------------------------


@pytest.mark.integration
class TestSearch:
    """Test search_files against real NAS.

    These tests verify:
    - Search uses GET (not POST) to avoid DSM request format issues
    - Wildcard auto-wrapping (bare keyword → *keyword*)
    - filetype=all includes directories in results
    - Searching from a share path (not root)

    The intermittent "0 results" these tests used to retry around (#121) was
    the unquoted task ID: DSM misread ~62% of them and answered every poll
    with its unknown-task reply. With the ID JSON-quoted, a search finds its
    target on the first try, back to back, with no recovery delays.
    """

    async def test_search_keyword_finds_directory(
        self, nas_client: Any, refresh_search_index: Any
    ) -> None:
        """A bare keyword should find matching directories via wildcard wrapping.

        Verifies three fixes at once:
        - GET (not POST) for the Search API
        - Wildcard wrapping: bare "Bambu" becomes *Bambu*, matching "Bambu Studio"
        - filetype=all: directories are included in results

        Creates a directory matching the search keyword via the API to ensure
        the test is self-contained. Retries to allow the DSM search indexer
        to discover the new directory.
        """
        client, _, _, paths = _unpack(nas_client)
        folder = paths["search_folder"]
        keyword = paths["search_keyword"]

        # Ensure a directory with the keyword in its name exists.
        # DSM search matches file/directory names, not content.
        # On real NAS the search_folder likely already has matching content;
        # on vdsm we create it here. Non-fatal if the folder is read-only.
        search_dir = f"{folder}/{keyword} Studio"
        try:
            await create_folder(client, paths=[search_dir])
            logger.info("Created search target directory: %s", search_dir)
        except ToolError as e:
            logger.info("Could not create search target (may already exist): %s", e)

        # Register the (possibly just-created) directory with DSM's search
        # index. No-op on real-NAS runs; on vdsm, calls synoindex via SSH
        # so the runtime-created subdirectory is discoverable on the first
        # search attempt instead of waiting for the periodic indexer.
        await refresh_search_index(search_dir)

        # Verify the target is visible to FileStation before searching
        listing = await list_files(client, path=folder)
        logger.info("Contents of %s before search:\n%s", folder, listing)

        # Search from the share root (parent of search_folder) for broader scope.
        # DSM search on non-indexed shares can miss recently created items in
        # narrow scopes. Extract the share root from search_folder.
        share_root = "/" + folder.strip("/").split("/")[0]

        # One attempt: before #121's fix this needed a 6-try, ~68 s retry loop
        # and still failed about 5% of the time (0.62^6).
        result = await search_files(client, folder_path=share_root, pattern=keyword)
        logger.info("search_files(%s, pattern=%s):\n%s", share_root, keyword, result)
        assert "0 results found" not in result, (
            f"Search for '{keyword}' in {share_root} returned 0 results. Verify the "
            "search_keyword and search_folder in integration_config.yaml."
        )

    async def test_search_back_to_back_all_find(self, nas_client: Any) -> None:
        """#121: 10 searches in a row with no delay each find the target. With the
        unquoted task ID, about 6 in 10 came back as "0 results"."""
        client, _, _, paths = _unpack(nas_client)
        folder, keyword = paths["search_folder"], paths["search_keyword"]
        share_root = "/" + folder.strip("/").split("/")[0]
        misses = []
        for attempt in range(10):
            result = await search_files(client, folder_path=share_root, pattern=keyword)
            if "0 results found" in result:
                misses.append(attempt)
        assert not misses, f"searches {misses} of 10 found nothing for {keyword!r}"

    async def test_search_by_extension(self, nas_client: Any) -> None:
        """Search by extension pattern (*.stl) should not error."""
        client, _, _, paths = _unpack(nas_client)
        result = await search_files(client, folder_path=paths["existing_share"], pattern="*.stl")
        logger.info("Extension search (*.stl):\n%s", result)

    async def test_search_no_results(self, nas_client: Any) -> None:
        """Search for a nonsense pattern should return 0 results, not an error."""
        client, _, _, paths = _unpack(nas_client)
        result = await search_files(
            client, folder_path=paths["existing_share"], pattern="zzz_nonexistent_xyzzy_999"
        )
        assert "0 results found" in result

    async def test_search_from_root_reports_dsms_600(self, nas_client: Any) -> None:
        """#821: DSM starts a search of `/` and answers every `list` with 600 (vdsm DSM
        7.1-7.4.1, admin too). The tool's share check refuses `/` before this function is
        reached; called directly, the reply names DSM's 600 (#892: with no cause, since the
        folder check can't tell about `/`), never resent with the task ID unquoted and read
        as a lost task."""
        client, _, _, _ = _unpack(nas_client)
        with pytest.raises(ToolError) as exc:
            await search_files(client, folder_path="/", pattern="test")
        error = json.loads(str(exc.value))["error"]
        assert "600" in error["message"]
        assert "lost" not in error["message"]


# ---------------------------------------------------------------------------
# Metadata
# ---------------------------------------------------------------------------


@pytest.mark.integration
class TestMetadata:
    """Test get_file_info and get_dir_size."""

    async def test_get_file_info_share(self, nas_client: Any) -> None:
        """Get info about a known share folder."""
        client, _, _, paths = _unpack(nas_client)
        result = await get_file_info(client, paths=[paths["existing_share"]])
        logger.info("get_file_info(%s):\n%s", paths["existing_share"], result)

    async def test_get_file_info_multiple_paths(self, nas_client: Any) -> None:
        """Get info about multiple paths at once.

        Closes #68 (the get_file_info half): pre-fix, `metadata.py` did not
        pin to v2 of `SYNO.FileStation.List`, so on real DSM 7.x (which
        advertises v3) the comma-joined `path` was treated as a single
        literal path and the response collapsed to one synthetic record
        with the comma-joined string as its `path`. The handler's
        `len(files) == 1` branch then rendered it as a single info card.
        Asserting BOTH paths appear in the rendered output catches that
        regression — a single-record collapse can only show one of them.
        """
        client, _, _, paths = _unpack(nas_client)
        a = paths["existing_share"]
        b = paths["writable_folder"]
        # Skip when the test config happens to alias both to the same path.
        if a == b:
            pytest.skip("existing_share and writable_folder are the same path")
        result = await get_file_info(client, paths=[a, b])
        logger.info("get_file_info(multiple):\n%s", result)
        # Tabular output for >1 file uses the table headers; single-record
        # output uses "File Info:" followed by the path. Assert tabular shape.
        assert "File Info" in result
        # Both paths must appear individually — the comma-joined form
        # `<a>,<b>` would only appear if we'd regressed to v3 semantics.
        comma_joined = f"{a},{b}"
        assert comma_joined not in result, (
            "v2 pin regression: response contains the comma-joined path string, "
            "indicating DSM treated the input as a single literal path. "
            f"Got: {result!r}"
        )
        assert a in result
        assert b in result

    async def test_get_file_info_invalid_path(self, nas_client: Any) -> None:
        """Get info about a non-existent path — should not crash.

        DSM may return success with empty metadata or raise ToolError depending
        on the path format. We just verify graceful handling.
        """
        client, _, _, _ = _unpack(nas_client)
        try:
            result = await get_file_info(client, paths=["/zzz_nonexistent_999/fake.txt"])
            logger.info("get_file_info(invalid):\n%s", result)
        except ToolError as e:
            logger.info("get_file_info(invalid) raised ToolError: %s", e)

    async def test_get_dir_size(self, nas_client: Any) -> None:
        """Get size of a known folder (uses a smaller folder to avoid timeouts)."""
        client, _, _, paths = _unpack(nas_client)
        # Use the writable folder (likely small) rather than the existing_share
        # which may be very large and cause the background task to time out.
        result = await get_dir_size(client, path=paths["writable_folder"])
        logger.info("get_dir_size(%s):\n%s", paths["writable_folder"], result)
        assert "Total size" in result
        # #121: the unquoted task ID made most status polls fail with 599, which
        # was reported as "completed (too fast to measure)" with unknown counts.
        assert "too fast" not in result and "unknown" not in result, result


# ---------------------------------------------------------------------------
# Write operations: full lifecycle
# create → copy → verify copy → move → verify move → rename → delete → verify
# ---------------------------------------------------------------------------


@pytest.mark.integration
class TestWriteOperations:
    """Test write operations against real NAS.

    These tests use the writable_folder path from config. They create
    temporary resources and clean them up. Requires 'write' permission
    in the module config.

    Tests run in order to build on each other's state:
    create → copy → verify → move → verify → rename → delete → verify
    """

    _TEST_DIR = "_integration_test_tmp"
    _COPY_SRC = "_integration_test_tmp/original"
    _COPY_DEST = "_integration_test_tmp/copied"
    _MOVE_DEST = "_integration_test_tmp/moved"

    async def test_01_create_folder(self, nas_client: Any) -> None:
        """Create the test folder structure."""
        client, _, config, paths = _unpack(nas_client)
        _skip_unless_write(config)

        base = paths["writable_folder"]
        # Create main test dir and a subfolder to use as copy source
        try:
            result = await create_folder(client, paths=[f"{base}/{self._COPY_SRC}"])
            logger.info("create_folder result:\n%s", result)
        except ToolError as e:
            body = json.loads(str(e))
            assert body["error"]["code"] == "already_exists", f"Unexpected error: {e}"

    async def test_01b_json_like_names(self, nas_client: Any) -> None:
        """#121: DSM parses values as JSON first, so names like 2024 or true got
        error 400 and a list pattern of 2024 crashed the request (HTTP 502)."""
        client, _, config, paths = _unpack(nas_client)
        _skip_unless_write(config)
        base = f"{paths['writable_folder']}/{self._TEST_DIR}-json"
        try:
            created = await create_folder(client, paths=[f"{base}/2024", f"{base}/true"])
            assert "Created 2 folder(s)" in created, created
            renamed = await rename(client, path=f"{base}/2024", new_name="007")
            assert "007" in renamed, renamed
            listing = await list_files(client, path=base, pattern="true")
            assert "true/" in listing, listing
        finally:
            await delete_files(client, paths=[base])

    async def test_02_create_folder_idempotent(self, nas_client: Any) -> None:
        """Creating the same folder again should not error (idempotent)."""
        client, _, config, paths = _unpack(nas_client)
        _skip_unless_write(config)

        base = paths["writable_folder"]
        result = await create_folder(client, paths=[f"{base}/{self._COPY_SRC}"])
        logger.info("create_folder (idempotent):\n%s", result)
        assert isinstance(result, str)

    async def test_03_copy_folder(self, nas_client: Any) -> None:
        """Copy a folder to a new location within the test area.

        This is the most critical write test — copy was the operation
        that had the most bugs (POST vs GET, v3 format, silent failures).
        """
        client, _, config, paths = _unpack(nas_client)
        _skip_unless_write(config)

        base = paths["writable_folder"]
        src = f"{base}/{self._COPY_SRC}"
        dest = f"{base}/{self._TEST_DIR}"

        result = await copy_files(client, paths=[src], dest_folder=dest)
        logger.info("copy_files result:\n%s", result)
        assert "Copied" in result

    async def test_04_verify_copy_exists(self, nas_client: Any) -> None:
        """Verify the copied folder appears in the destination listing."""
        client, _, config, paths = _unpack(nas_client)
        _skip_unless_write(config)

        base = paths["writable_folder"]
        listing = await list_files(client, path=f"{base}/{self._TEST_DIR}")
        logger.info("Listing after copy:\n%s", listing)
        assert "original" in listing

    async def test_05_copy_with_overwrite(self, nas_client: Any) -> None:
        """Copy the same folder again with overwrite=True."""
        client, _, config, paths = _unpack(nas_client)
        _skip_unless_write(config)

        base = paths["writable_folder"]
        src = f"{base}/{self._COPY_SRC}"
        dest = f"{base}/{self._TEST_DIR}"

        result = await copy_files(client, paths=[src], dest_folder=dest, overwrite=True)
        logger.info("copy_files (overwrite):\n%s", result)

    async def test_06_move_folder(self, nas_client: Any) -> None:
        """Move the copied folder to a new name."""
        client, _, config, paths = _unpack(nas_client)
        _skip_unless_write(config)

        base = paths["writable_folder"]
        # Move the copy of "original" to "moved"
        src = f"{base}/{self._TEST_DIR}/original"
        dest = f"{base}/{self._MOVE_DEST}"

        # Create the move destination first
        await create_folder(client, paths=[dest])

        result = await move_files(client, paths=[src], dest_folder=dest)
        logger.info("move_files result:\n%s", result)
        assert "Moved" in result

    async def test_07_verify_move(self, nas_client: Any) -> None:
        """Verify the moved folder is in the new location AND gone from the old.

        Asserts BOTH sides of the move because a silent-no-op (#84 family)
        appears as success-string + present-at-dest. The source-side
        assertion is what catches "moved" tools that didn't actually
        remove the source.
        """
        client, _, config, paths = _unpack(nas_client)
        _skip_unless_write(config)

        base = paths["writable_folder"]

        # Should be in the move destination
        dest_listing = await list_files(client, path=f"{base}/{self._MOVE_DEST}")
        logger.info("Move destination listing:\n%s", dest_listing)
        assert "original" in dest_listing

        # MUST be gone from the source. The previously-soft "should not be
        # in this listing" comment is now an assertion — silent-no-op moves
        # leave the source untouched and would slip past dest-only checks.
        src_listing = await list_files(client, path=f"{base}/{self._TEST_DIR}")
        logger.info("Source listing after move:\n%s", src_listing)
        # `list_files` renders directories with a trailing slash on the name
        # column (`original/`), so checking for that token avoids matching
        # the `moved/` parent that legitimately remains in this listing.
        assert "original/" not in src_listing, (
            f"#84-family regression: move returned success but 'original/' "
            f"still present at source.\nSource listing:\n{src_listing}"
        )

    async def test_08_rename(self, nas_client: Any) -> None:
        """Rename a folder."""
        client, _, config, paths = _unpack(nas_client)
        _skip_unless_write(config)

        base = paths["writable_folder"]
        target = f"{base}/{self._MOVE_DEST}/original"
        result = await rename(client, path=target, new_name="renamed_test")
        logger.info("rename result:\n%s", result)

    async def test_09_delete_cleanup(self, nas_client: Any) -> None:
        """Delete the entire test folder tree (cleanup)."""
        client, _, config, paths = _unpack(nas_client)
        _skip_unless_write(config)

        base = paths["writable_folder"]
        target = f"{base}/{self._TEST_DIR}"
        result = await delete_files(client, paths=[target], recursive=True)
        logger.info("delete result:\n%s", result)

    async def test_10_verify_deleted(self, nas_client: Any) -> None:
        """Verify the test folder is gone from the writable area."""
        client, _, config, paths = _unpack(nas_client)
        _skip_unless_write(config)

        listing = await list_files(client, path=paths["writable_folder"])
        assert self._TEST_DIR not in listing
        logger.info("Verified %s is deleted", self._TEST_DIR)


# ---------------------------------------------------------------------------
# Multi-path regression coverage (closes #68)
# ---------------------------------------------------------------------------


@pytest.mark.integration
class TestMultiPathDelete:
    """Closes #68 (the delete_files half).

    The user reported that ``delete_files(paths=[a, b, ..., l])`` returned
    ``[+] Deleted N item(s)`` listing every input — but none were actually
    removed on the NAS. Single-element calls worked. Symptom was a
    silent-no-op masquerading as success.

    This test creates two real folders, calls ``delete_files`` with both in
    a single multi-path invocation, then asserts via ``list_files`` that
    BOTH are gone. A pre-fix code path that no-ops on multi-path would fail
    at the post-delete listing check, not at the delete call itself.
    """

    _MULTI_DIR = "_integration_test_multipath"
    _A = "alpha"
    _B = "bravo"

    async def test_01_setup_multipath_dirs(self, nas_client: Any) -> None:
        """Create two sibling folders to delete in one call."""
        client, _, config, paths = _unpack(nas_client)
        _skip_unless_write(config)

        base = f"{paths['writable_folder']}/{self._MULTI_DIR}"
        for sub in (self._A, self._B):
            try:
                await create_folder(client, paths=[f"{base}/{sub}"])
            except ToolError as e:
                body = json.loads(str(e))
                assert body["error"]["code"] == "already_exists", f"Unexpected error: {e}"

    async def test_02_multipath_delete_actually_deletes(self, nas_client: Any) -> None:
        """Delete both folders in a single multi-path call. Verify by listing."""
        client, _, config, paths = _unpack(nas_client)
        _skip_unless_write(config)

        base = f"{paths['writable_folder']}/{self._MULTI_DIR}"
        a_path = f"{base}/{self._A}"
        b_path = f"{base}/{self._B}"

        # Pre-condition: both folders should exist before the multi-path delete.
        pre = await list_files(client, path=base)
        assert self._A in pre, f"setup failed: {self._A} not present pre-delete"
        assert self._B in pre, f"setup failed: {self._B} not present pre-delete"

        result = await delete_files(client, paths=[a_path, b_path], recursive=True)
        logger.info("multi-path delete result:\n%s", result)

        # Post-condition: BOTH folders must actually be gone. The reported
        # bug (#68) was that delete returned "[+] Deleted 2 item(s)" with
        # both listed but the entries remained. A passing test here proves
        # the multi-path code path actually deletes on real DSM.
        post = await list_files(client, path=base)
        assert self._A not in post, (
            f"#68 regression: delete returned success but {self._A!r} still present.\n"
            f"Post-delete listing:\n{post}"
        )
        assert self._B not in post, (
            f"#68 regression: delete returned success but {self._B!r} still present.\n"
            f"Post-delete listing:\n{post}"
        )

    async def test_03_cleanup(self, nas_client: Any) -> None:
        """Remove the parent directory we created (best effort)."""
        import contextlib

        client, _, config, paths = _unpack(nas_client)
        _skip_unless_write(config)
        base = f"{paths['writable_folder']}/{self._MULTI_DIR}"
        with contextlib.suppress(ToolError):
            await delete_files(client, paths=[base], recursive=True)


@pytest.mark.integration
class TestMultiPathMove:
    """Closes #84.

    The user reported that ``move_files(paths=[a, b])`` returns
    ``[+] Moved 2 item(s) ... Source files have been removed.`` while
    no files actually move on disk — a silent no-op masquerading as
    success. Single-path moves work in v0.5.1; the multi-path branch
    of the same code never moves anything because DSM 7.x's CopyMove
    API treats a comma-joined ``path=/a,/b`` as one literal path.

    This test creates two real folders, moves both in one
    multi-path call, then asserts (a) BOTH appear at the destination
    and (b) BOTH are gone from the source. Either half failing means
    the silent-no-op regression is back.
    """

    _MULTI_DIR = "_integration_test_multipath_move"
    _SRC = "src"
    _DEST = "dest"
    _A = "alpha"
    _B = "bravo"

    async def test_01_setup_multipath_dirs(self, nas_client: Any) -> None:
        """Create two source folders inside a clean parent."""
        client, _, config, paths = _unpack(nas_client)
        _skip_unless_write(config)

        base = f"{paths['writable_folder']}/{self._MULTI_DIR}"
        for sub in (self._A, self._B):
            try:
                await create_folder(client, paths=[f"{base}/{self._SRC}/{sub}"])
            except ToolError as e:
                body = json.loads(str(e))
                assert body["error"]["code"] == "already_exists", f"Unexpected error: {e}"

        # Pre-create empty destination so move can land cleanly.
        try:
            await create_folder(client, paths=[f"{base}/{self._DEST}"])
        except ToolError as e:
            body = json.loads(str(e))
            assert body["error"]["code"] == "already_exists", f"Unexpected error: {e}"

    async def test_02_multipath_move_actually_moves(self, nas_client: Any) -> None:
        """Move both folders in a single multi-path call. Verify both sides."""
        client, _, config, paths = _unpack(nas_client)
        _skip_unless_write(config)

        base = f"{paths['writable_folder']}/{self._MULTI_DIR}"
        src_dir = f"{base}/{self._SRC}"
        dest_dir = f"{base}/{self._DEST}"
        a_path = f"{src_dir}/{self._A}"
        b_path = f"{src_dir}/{self._B}"

        # Pre-condition: both at source, neither at dest.
        pre_src = await list_files(client, path=src_dir)
        assert f"{self._A}/" in pre_src, f"setup failed: {self._A!r} missing from source"
        assert f"{self._B}/" in pre_src, f"setup failed: {self._B!r} missing from source"
        pre_dest = await list_files(client, path=dest_dir)
        assert f"{self._A}/" not in pre_dest
        assert f"{self._B}/" not in pre_dest

        result = await move_files(client, paths=[a_path, b_path], dest_folder=dest_dir)
        logger.info("multi-path move result:\n%s", result)
        assert "Moved" in result
        assert "Source files have been removed" in result

        # Post-condition: both AT DEST and gone from source. The pre-fix
        # bug returned the success string with neither side actually moved.
        post_dest = await list_files(client, path=dest_dir)
        assert f"{self._A}/" in post_dest, (
            f"#84 regression: move returned success but {self._A!r} not at dest.\n"
            f"Dest listing:\n{post_dest}"
        )
        assert f"{self._B}/" in post_dest, (
            f"#84 regression: move returned success but {self._B!r} not at dest.\n"
            f"Dest listing:\n{post_dest}"
        )

        post_src = await list_files(client, path=src_dir)
        assert f"{self._A}/" not in post_src, (
            f"#84 regression: move returned success but {self._A!r} still at source.\n"
            f"Source listing:\n{post_src}"
        )
        assert f"{self._B}/" not in post_src, (
            f"#84 regression: move returned success but {self._B!r} still at source.\n"
            f"Source listing:\n{post_src}"
        )

    async def test_03_cleanup(self, nas_client: Any) -> None:
        """Remove the parent directory we created (best effort)."""
        import contextlib

        client, _, config, paths = _unpack(nas_client)
        _skip_unless_write(config)
        base = f"{paths['writable_folder']}/{self._MULTI_DIR}"
        with contextlib.suppress(ToolError):
            await delete_files(client, paths=[base], recursive=True)


@pytest.mark.integration
class TestMultiPathCopy:
    """Closes #84 (the copy_files half — same `_copy_move` code path).

    Mirrors `TestMultiPathMove` but with `copy_files` (remove_src=False).
    Asserts both folders appear at the destination AND both remain at
    the source after the call. Sources remaining is the copy invariant
    that distinguishes a real copy from an accidental move.
    """

    _MULTI_DIR = "_integration_test_multipath_copy"
    _SRC = "src"
    _DEST = "dest"
    _A = "alpha"
    _B = "bravo"

    async def test_01_setup_multipath_dirs(self, nas_client: Any) -> None:
        client, _, config, paths = _unpack(nas_client)
        _skip_unless_write(config)

        base = f"{paths['writable_folder']}/{self._MULTI_DIR}"
        for sub in (self._A, self._B):
            try:
                await create_folder(client, paths=[f"{base}/{self._SRC}/{sub}"])
            except ToolError as e:
                body = json.loads(str(e))
                assert body["error"]["code"] == "already_exists", f"Unexpected error: {e}"

        try:
            await create_folder(client, paths=[f"{base}/{self._DEST}"])
        except ToolError as e:
            body = json.loads(str(e))
            assert body["error"]["code"] == "already_exists", f"Unexpected error: {e}"

    async def test_02_multipath_copy_actually_copies(self, nas_client: Any) -> None:
        """Copy both folders in a single multi-path call. Verify both
        appear at dest AND both remain at source.
        """
        client, _, config, paths = _unpack(nas_client)
        _skip_unless_write(config)

        base = f"{paths['writable_folder']}/{self._MULTI_DIR}"
        src_dir = f"{base}/{self._SRC}"
        dest_dir = f"{base}/{self._DEST}"
        a_path = f"{src_dir}/{self._A}"
        b_path = f"{src_dir}/{self._B}"

        result = await copy_files(client, paths=[a_path, b_path], dest_folder=dest_dir)
        logger.info("multi-path copy result:\n%s", result)
        assert "Copied" in result
        # Copy must NOT report source-removal text.
        assert "Source files have been removed" not in result

        post_dest = await list_files(client, path=dest_dir)
        assert f"{self._A}/" in post_dest, (
            f"#84 regression: copy returned success but {self._A!r} not at dest.\n"
            f"Dest listing:\n{post_dest}"
        )
        assert f"{self._B}/" in post_dest, (
            f"#84 regression: copy returned success but {self._B!r} not at dest.\n"
            f"Dest listing:\n{post_dest}"
        )

        # Sources MUST remain — the copy invariant.
        post_src = await list_files(client, path=src_dir)
        assert f"{self._A}/" in post_src, (
            f"copy_files appears to have moved (not copied) {self._A!r}.\n"
            f"Source listing:\n{post_src}"
        )
        assert f"{self._B}/" in post_src, (
            f"copy_files appears to have moved (not copied) {self._B!r}.\n"
            f"Source listing:\n{post_src}"
        )

    async def test_03_cleanup(self, nas_client: Any) -> None:
        import contextlib

        client, _, config, paths = _unpack(nas_client)
        _skip_unless_write(config)
        base = f"{paths['writable_folder']}/{self._MULTI_DIR}"
        with contextlib.suppress(ToolError):
            await delete_files(client, paths=[base], recursive=True)


# ---------------------------------------------------------------------------
# Recycle bin
# ---------------------------------------------------------------------------


@pytest.mark.integration
class TestRecycleBin:
    """Test recycle bin listing after delete.

    Works whether or not the writable_folder's share has recycle bin enabled:
    when enabled, the deleted folder shows up in `#recycle`; when disabled,
    `list_recycle_bin` returns a friendly "not enabled" message. Both paths
    are valid and the test verifies `list_recycle_bin` returns a string in
    either case. Creates a folder, deletes it, checks recycle bin, then
    cleans up.
    """

    _RECYCLE_TEST = "_recycle_bin_test"

    async def test_01_create_and_delete(self, nas_client: Any) -> None:
        """Create a test folder then delete it (should go to recycle bin)."""
        client, _, config, paths = _unpack(nas_client)
        _skip_unless_write(config)

        base = paths["writable_folder"]
        folder = f"{base}/{self._RECYCLE_TEST}"

        # Create
        try:
            result = await create_folder(client, paths=[folder])
        except ToolError as e:
            body = json.loads(str(e))
            assert body["error"]["code"] == "already_exists", f"Unexpected error: {e}"

        # Delete (should go to recycle bin if enabled)
        result = await delete_files(client, paths=[folder])
        logger.info("delete result:\n%s", result)

    async def test_02_list_recycle_bin(self, nas_client: Any) -> None:
        """List the recycle bin for the writable folder's share."""
        client, _, config, paths = _unpack(nas_client)
        _skip_unless_write(config)

        # Extract share name from writable_folder (e.g., "/Test-Resources" → "Test-Resources")
        share = paths["writable_folder"].strip("/").split("/")[0]

        result = await list_recycle_bin(client, share=share)
        logger.info("list_recycle_bin(/%s):\n%s", share, result)
        # Should not crash. May or may not find our deleted folder depending
        # on whether recycle bin is enabled for this share.
        assert isinstance(result, str)


# ---------------------------------------------------------------------------
# File transfers (upload / download)
# ---------------------------------------------------------------------------


@pytest.mark.integration
class TestFileTransfers:
    """Test upload_file and download_file against real NAS.

    Creates a temp file locally, uploads it, downloads it back, and verifies
    the round-trip. Cleans up both local and NAS files.
    """

    _UPLOAD_DIR = "_integration_test_transfer"
    _TEST_CONTENT = b"mcp-synology integration test content\n"

    async def test_01_upload_file(self, nas_client: Any, tmp_path: Path) -> None:
        """Upload a small test file to the NAS."""
        client, _, config, paths = _unpack(nas_client)
        _skip_unless_write(config)

        base = paths["writable_folder"]
        dest = f"{base}/{self._UPLOAD_DIR}"

        # Create local test file
        local_file = tmp_path / "upload_test.txt"
        local_file.write_bytes(self._TEST_CONTENT)

        result = await upload_file(
            client,
            local_path=str(local_file),
            dest_folder=dest,
            create_parents=True,
        )
        logger.info("upload_file result:\n%s", result)
        assert "[+]" in result
        assert "upload_test.txt" in result

    async def test_02_upload_duplicate_no_overwrite(self, nas_client: Any, tmp_path: Path) -> None:
        """Uploading over an existing file without overwrite is refused, and the NAS file is
        left alone (#195). DSM reads overwrite=false as "skip" (success, blSkip=true), so it
        used to be reported as uploaded.
        """
        client, _, config, paths = _unpack(nas_client)
        _skip_unless_write(config)

        base = paths["writable_folder"]
        dest = f"{base}/{self._UPLOAD_DIR}"

        # Same name, different size, so a replaced file would show.
        local_file = tmp_path / "upload_test.txt"
        local_file.write_bytes(self._TEST_CONTENT * 2)

        with pytest.raises(ToolError) as exc_info:
            await upload_file(client, local_path=str(local_file), dest_folder=dest)
        err = json.loads(str(exc_info.value))["error"]
        assert err["code"] == "already_exists", err
        assert err["param"] == "filename"
        assert err["value"] == "upload_test.txt"

        info = await client.request(
            "SYNO.FileStation.List",
            "getinfo",
            version=2,
            params={"path": f"{dest}/upload_test.txt", "additional": '["size"]'},
        )
        assert info["files"][0]["additional"]["size"] == len(self._TEST_CONTENT)

    async def test_03_upload_overwrite(self, nas_client: Any, tmp_path: Path) -> None:
        """Uploading with overwrite=True should succeed."""
        client, _, config, paths = _unpack(nas_client)
        _skip_unless_write(config)

        base = paths["writable_folder"]
        dest = f"{base}/{self._UPLOAD_DIR}"

        local_file = tmp_path / "upload_test.txt"
        local_file.write_bytes(self._TEST_CONTENT)

        result = await upload_file(
            client,
            local_path=str(local_file),
            dest_folder=dest,
            overwrite=True,
        )
        logger.info("upload overwrite:\n%s", result)
        assert "[+]" in result

    async def test_04_upload_custom_filename(self, nas_client: Any, tmp_path: Path) -> None:
        """Upload with a custom filename on the NAS."""
        client, _, config, paths = _unpack(nas_client)
        _skip_unless_write(config)

        base = paths["writable_folder"]
        dest = f"{base}/{self._UPLOAD_DIR}"

        local_file = tmp_path / "original_name.txt"
        local_file.write_bytes(b"renamed upload test\n")

        result = await upload_file(
            client,
            local_path=str(local_file),
            dest_folder=dest,
            filename="renamed_on_nas.txt",
        )
        logger.info("upload custom filename:\n%s", result)
        assert "[+]" in result
        assert "renamed_on_nas.txt" in result

    async def test_05_verify_uploaded_files(self, nas_client: Any) -> None:
        """Verify both uploaded files appear in the NAS listing."""
        client, _, config, paths = _unpack(nas_client)
        _skip_unless_write(config)

        base = paths["writable_folder"]
        listing = await list_files(client, path=f"{base}/{self._UPLOAD_DIR}")
        logger.info("Listing after uploads:\n%s", listing)
        assert "upload_test.txt" in listing
        assert "renamed_on_nas.txt" in listing

    async def test_06_download_file(self, nas_client: Any, tmp_path: Path) -> None:
        """Download the uploaded file back and verify content."""
        client, _, config, paths = _unpack(nas_client)
        _skip_unless_write(config)

        base = paths["writable_folder"]
        nas_path = f"{base}/{self._UPLOAD_DIR}/upload_test.txt"

        result = await download_file(
            client,
            path=nas_path,
            dest_folder=str(tmp_path),
        )
        logger.info("download_file result:\n%s", result)
        assert "[+]" in result
        assert "upload_test.txt" in result

        # Verify content round-trip
        downloaded = tmp_path / "upload_test.txt"
        assert downloaded.exists()
        assert downloaded.read_bytes() == self._TEST_CONTENT

    async def test_07_download_custom_filename(self, nas_client: Any, tmp_path: Path) -> None:
        """Download with a custom local filename."""
        client, _, config, paths = _unpack(nas_client)
        _skip_unless_write(config)

        base = paths["writable_folder"]
        nas_path = f"{base}/{self._UPLOAD_DIR}/upload_test.txt"

        result = await download_file(
            client,
            path=nas_path,
            dest_folder=str(tmp_path),
            filename="local_renamed.txt",
        )
        logger.info("download custom filename:\n%s", result)
        assert "[+]" in result
        assert "local_renamed.txt" in result
        assert (tmp_path / "local_renamed.txt").exists()

    async def test_08_download_no_overwrite(self, nas_client: Any, tmp_path: Path) -> None:
        """Download should fail if local file exists and overwrite=False."""
        client, _, config, paths = _unpack(nas_client)
        _skip_unless_write(config)

        base = paths["writable_folder"]
        nas_path = f"{base}/{self._UPLOAD_DIR}/upload_test.txt"

        # Create existing local file
        existing = tmp_path / "upload_test.txt"
        existing.write_text("existing local content")

        with pytest.raises(ToolError) as exc_info:
            await download_file(
                client,
                path=nas_path,
                dest_folder=str(tmp_path),
            )
        body = json.loads(str(exc_info.value))
        assert body["error"]["code"] == "already_exists"
        assert (body["error"]["param"], body["error"]["value"]) == ("filename", existing.name)
        assert existing.read_text() == "existing local content"
        logger.info("download no overwrite raised ToolError: %s", exc_info.value)

    async def test_09_download_nonexistent(self, nas_client: Any, tmp_path: Path) -> None:
        """Download a non-existent NAS file should raise ToolError."""
        client, _, _, _ = _unpack(nas_client)

        with pytest.raises(ToolError) as exc_info:
            await download_file(
                client,
                path="/zzz_nonexistent_999/fake.txt",
                dest_folder=str(tmp_path),
            )
        body = json.loads(str(exc_info.value))
        assert body["status"] == "error"
        logger.info("download nonexistent raised ToolError: %s", exc_info.value)

    async def test_09b_failed_overwrite_keeps_local_file(
        self, nas_client: Any, tmp_path: Path
    ) -> None:
        """A failed download with overwrite=true must not delete the local file (real DSM)."""
        client, _, _, paths = _unpack(nas_client)
        existing = tmp_path / "report.pdf"
        existing.write_bytes(b"LOCAL-ORIGINAL")
        with pytest.raises(ToolError):
            await download_file(
                client,
                path=f"{paths['writable_folder']}/{self._UPLOAD_DIR}/no_such_report.pdf",
                dest_folder=str(tmp_path),
                filename="report.pdf",
                overwrite=True,
            )
        assert existing.read_bytes() == b"LOCAL-ORIGINAL"
        assert sorted(p.name for p in tmp_path.iterdir()) == ["report.pdf"]  # no temp left

    async def test_09c_overwrite_replaces_and_leaves_no_temp(
        self, nas_client: Any, tmp_path: Path
    ) -> None:
        """A successful overwrite replaces the content in place and leaves no temp file."""
        client, _, config, paths = _unpack(nas_client)
        _skip_unless_write(config)
        existing = tmp_path / "upload_test.txt"
        existing.write_bytes(b"old local content")
        result = await download_file(
            client,
            path=f"{paths['writable_folder']}/{self._UPLOAD_DIR}/upload_test.txt",
            dest_folder=str(tmp_path),
            overwrite=True,
        )
        assert "[+]" in result
        assert existing.read_bytes() == self._TEST_CONTENT
        assert sorted(p.name for p in tmp_path.iterdir()) == ["upload_test.txt"]

    async def test_09d_filename_cannot_escape_dest_folder(
        self, nas_client: Any, tmp_path: Path
    ) -> None:
        """filename="../x" is refused before the NAS is contacted; nothing outside changes."""
        client, _, _, paths = _unpack(nas_client)
        dest = tmp_path / "downloads"
        dest.mkdir()
        outside = tmp_path / "outside.txt"
        outside.write_bytes(b"KEEP-ME")
        with pytest.raises(ToolError) as exc_info:
            await download_file(
                client,
                path=f"{paths['writable_folder']}/{self._UPLOAD_DIR}/upload_test.txt",
                dest_folder=str(dest),
                filename="../outside.txt",
                overwrite=True,
            )
        assert json.loads(str(exc_info.value))["error"]["code"] == "invalid_parameter"
        assert outside.read_bytes() == b"KEEP-ME"
        assert list(dest.iterdir()) == []

    async def test_10_cleanup(self, nas_client: Any) -> None:
        """Delete the test upload directory from the NAS."""
        client, _, config, paths = _unpack(nas_client)
        _skip_unless_write(config)

        base = paths["writable_folder"]
        target = f"{base}/{self._UPLOAD_DIR}"
        result = await delete_files(client, paths=[target], recursive=True)
        logger.info("transfer cleanup:\n%s", result)

    async def test_tools_confine_local_paths(self, nas_client: Any, tmp_path: Path) -> None:
        """Through the real server: with allowed_local_paths set, a round trip inside the
        allowed folder works, and upload/download outside it are refused before DSM."""
        from unittest.mock import AsyncMock, MagicMock

        from mcp_synology.server import create_server

        client, _, config, paths = _unpack(nas_client)
        _skip_unless_write(config)
        allowed, outside = tmp_path / "allowed", tmp_path / "outside"
        allowed.mkdir()
        outside.mkdir()
        (allowed / "mcp_confine.txt").write_bytes(b"confined")
        (outside / "secret.txt").write_bytes(b"secret")

        confined = config.model_copy(deep=True)
        confined.modules["filestation"].settings["allowed_local_paths"] = [str(allowed)]
        confined.modules["filestation"].settings.pop("default_download_dir", None)
        tools = create_server(confined)._tool_manager._tools
        mcp_ctx = MagicMock()
        mcp_ctx.report_progress = AsyncMock()
        nas_dir = paths["writable_folder"].rstrip("/")
        try:
            await tools["upload_file"].fn(
                ctx=mcp_ctx, local_path=str(allowed / "mcp_confine.txt"), dest_folder=nas_dir
            )
            (allowed / "mcp_confine.txt").unlink()
            result = await tools["download_file"].fn(
                ctx=mcp_ctx, path=f"{nas_dir}/mcp_confine.txt", dest_folder=str(allowed)
            )
            assert "Downloaded" in result
            assert (allowed / "mcp_confine.txt").read_bytes() == b"confined"

            for name, kwargs in (
                (
                    "upload_file",
                    {"local_path": str(outside / "secret.txt"), "dest_folder": nas_dir},
                ),
                (
                    "download_file",
                    {"path": f"{nas_dir}/mcp_confine.txt", "dest_folder": str(outside)},
                ),
            ):
                with pytest.raises(ToolError) as exc_info:
                    await tools[name].fn(ctx=mcp_ctx, **kwargs)
                error = json.loads(str(exc_info.value))["error"]
                assert error["code"] == "permission_denied", (name, error)
                assert str(allowed.resolve()) in error["message"], name
            assert sorted(p.name for p in outside.iterdir()) == ["secret.txt"]
            with pytest.raises(ToolError):  # the refused upload never reached the NAS
                await get_file_info(client, paths=[f"{nas_dir}/secret.txt"])
        finally:
            with contextlib.suppress(ToolError):
                await delete_files(client, paths=[f"{nas_dir}/mcp_confine.txt"])


# ---------------------------------------------------------------------------
# Error handling
# ---------------------------------------------------------------------------


@pytest.mark.integration
class TestErrorHandling:
    """Test that errors are handled gracefully, not crashes."""

    async def test_copy_invalid_source(self, nas_client: Any) -> None:
        """Copy from a non-existent path should raise ToolError."""
        client, _, config, paths = _unpack(nas_client)
        _skip_unless_write(config)

        with pytest.raises(ToolError) as exc_info:
            await copy_files(
                client,
                paths=["/zzz_nonexistent_999/fake.txt"],
                dest_folder=paths["writable_folder"],
            )
        body = json.loads(str(exc_info.value))
        assert body["status"] == "error"
        logger.info("copy invalid source raised ToolError: %s", exc_info.value)

    async def test_delete_invalid_path(self, nas_client: Any) -> None:
        """Deleting a path that doesn't exist is refused, never reported as deleted (#162).

        This test used to accept a silent success: DSM finishes the Delete task for a
        missing path without an error (total -1), and the tool reported "Deleted".
        """
        client, _, config, _ = _unpack(nas_client)
        _skip_unless_write(config)

        with pytest.raises(ToolError) as exc_info:
            await delete_files(client, paths=["/zzz_nonexistent_999/fake.txt"])
        body = json.loads(str(exc_info.value))
        assert body["error"]["code"] == "not_found"
        assert "Nothing was deleted" in body["error"]["message"]

    async def test_delete_missing_file_in_real_share_refuses_whole_call(
        self, nas_client: Any
    ) -> None:
        """One missing path refuses the whole call: the existing path isn't deleted (#162)."""
        client, _, config, paths = _unpack(nas_client)
        _skip_unless_write(config)
        base = paths["writable_folder"].rstrip("/")
        await create_folder(client, paths=[f"{base}/mcp_keep_me"])
        try:
            with pytest.raises(ToolError) as exc_info:
                await delete_files(client, paths=[f"{base}/mcp_keep_me", f"{base}/mcp_no_such"])
            assert json.loads(str(exc_info.value))["error"]["code"] == "not_found"
            info = await get_file_info(client, paths=[f"{base}/mcp_keep_me"])
            assert "mcp_keep_me" in info  # still there
        finally:
            await delete_files(client, paths=[f"{base}/mcp_keep_me"])

    async def test_delete_real_folder_still_deleted(self, nas_client: Any) -> None:
        """A real delete still works (and no longer logs a cleanup warning) after #162."""
        client, _, config, paths = _unpack(nas_client)
        _skip_unless_write(config)
        target = f"{paths['writable_folder'].rstrip('/')}/mcp_delete_me"
        await create_folder(client, paths=[target])
        result = await delete_files(client, paths=[target])
        assert "Deleted" in result or "deleted" in result
        with pytest.raises(ToolError) as exc_info:
            await get_file_info(client, paths=[target])
        assert json.loads(str(exc_info.value))["error"]["code"] == "not_found"

    async def test_get_file_info_missing_path_is_not_found(self, nas_client: Any) -> None:
        """A missing path is a not_found error, not a blank File entry (#161)."""
        client, _, _, paths = _unpack(nas_client)
        with pytest.raises(ToolError) as exc_info:
            await get_file_info(
                client, paths=[f"{paths['writable_folder'].rstrip('/')}/mcp_no_such"]
            )
        body = json.loads(str(exc_info.value))
        assert body["error"]["code"] == "not_found"
        assert "mcp_no_such" in body["error"]["message"]

    async def test_copy_missing_source_in_real_share_is_not_found(self, nas_client: Any) -> None:
        """Copying a missing source fails instead of reporting success (#162 class)."""
        client, _, config, paths = _unpack(nas_client)
        _skip_unless_write(config)
        base = paths["writable_folder"].rstrip("/")
        with pytest.raises(ToolError) as exc_info:
            await copy_files(client, paths=[f"{base}/mcp_no_such"], dest_folder=base)
        body = json.loads(str(exc_info.value))
        assert body["error"]["code"] == "not_found"
        assert "mcp_no_such" in body["error"]["message"]

    async def test_skipped_copy_and_move_are_reported(
        self, nas_client: Any, tmp_path: Path
    ) -> None:
        """#171: with overwrite=false DSM skips an existing destination item; the tools say
        so, keep the old file, and a skipped move leaves its source in place."""
        client, _, config, paths = _unpack(nas_client)
        _skip_unless_write(config)
        base = f"{paths['writable_folder'].rstrip('/')}/mcp_skip"
        new_file = tmp_path / "f.txt"
        new_file.write_bytes(b"NEW-CONTENT-12345")
        old_file = tmp_path / "old" / "f.txt"
        old_file.parent.mkdir()
        old_file.write_bytes(b"old")
        try:
            await upload_file(client, local_path=str(new_file), dest_folder=f"{base}/src")
            await upload_file(client, local_path=str(old_file), dest_folder=f"{base}/dst")
            copied = await copy_files(
                client, paths=[f"{base}/src/f.txt"], dest_folder=f"{base}/dst"
            )
            # #189: a skipped file is reported as skipped, with no folder hedging.
            assert copied.startswith(
                f"[!] Copied 0 of 1 item(s) to {base}/dst/; 1 skipped (that name is already at "
                "the destination, overwrite=false):"
            ), copied
            assert f"Skipped:\n  {base}/src/f.txt" in copied
            assert "in whole or in part" not in copied and "folder" not in copied
            assert "overwrite=true" in copied
            info = await get_file_info(client, paths=[f"{base}/dst/f.txt"])
            assert "3 B" in info  # the old file is untouched
            moved = await move_files(client, paths=[f"{base}/src/f.txt"], dest_folder=f"{base}/dst")
            assert moved.startswith("[!] Moved 0 of 1 item(s) to"), moved
            assert f"Skipped:\n  {base}/src/f.txt (skipped items are still in" in moved
            assert "have been removed" not in moved
            assert "f.txt" in await get_file_info(client, paths=[f"{base}/src/f.txt"])
            assert "3 B" in await get_file_info(client, paths=[f"{base}/dst/f.txt"])  # unchanged
        finally:
            try:
                await delete_files(client, paths=[base])
            except ToolError:
                logger.warning("cleanup of %s failed; it may not have been created", base)

    async def test_partial_folder_merge_move_is_reported_as_partial(
        self, nas_client: Any, tmp_path: Path
    ) -> None:
        """QA R1 (#175): moving folder d onto a destination that already has d/x.txt moves
        d/y.txt and skips x.txt. DSM says only "all", so the count is of items moved in
        full (0 of 1), and the result lists the folder as having items skipped (#189)."""
        client, _, config, paths = _unpack(nas_client)
        _skip_unless_write(config)
        base = f"{paths['writable_folder'].rstrip('/')}/mcp_skip_merge"
        for name, body in (("x.txt", b"new-x"), ("y.txt", b"new-y")):
            (tmp_path / name).write_bytes(body)
        (tmp_path / "old").mkdir()
        (tmp_path / "old" / "x.txt").write_bytes(b"old")
        try:
            for name in ("x.txt", "y.txt"):
                await upload_file(
                    client, local_path=str(tmp_path / name), dest_folder=f"{base}/src/d"
                )
            await upload_file(
                client, local_path=str(tmp_path / "old" / "x.txt"), dest_folder=f"{base}/dst/d"
            )
            moved = await move_files(client, paths=[f"{base}/src/d"], dest_folder=f"{base}/dst")
            assert moved.startswith(
                f"[!] Moved 0 of 1 item(s) in full to {base}/dst/; 1 folder with items skipped"
            ), moved
            # The skipped items are the folder's own children (QA R1 on #190).
            assert f"was moved):\n  {base}/src/d (skipped items are still in {base}/src/d/)" in (
                moved
            )
            assert "in whole or in part" not in moved
            # The conflicting child stays in the source; the other one moved.
            await get_file_info(client, paths=[f"{base}/src/d/x.txt"])
            with pytest.raises(ToolError):
                await get_file_info(client, paths=[f"{base}/src/d/y.txt"])
            await get_file_info(client, paths=[f"{base}/dst/d/y.txt"])
            assert "3 B" in await get_file_info(client, paths=[f"{base}/dst/d/x.txt"])
        finally:
            try:
                await delete_files(client, paths=[base])
            except ToolError:
                logger.warning("cleanup of %s failed; it may not have been created", base)

    async def test_move_with_one_missing_source_moves_nothing(self, nas_client: Any) -> None:
        """One missing source refuses the whole move; the existing source stays put."""
        client, _, config, paths = _unpack(nas_client)
        _skip_unless_write(config)
        base = paths["writable_folder"].rstrip("/")
        await create_folder(client, paths=[f"{base}/mcp_mv_src", f"{base}/mcp_mv_dst"])
        try:
            with pytest.raises(ToolError) as exc_info:
                await move_files(
                    client,
                    paths=[f"{base}/mcp_mv_src", f"{base}/mcp_no_such"],
                    dest_folder=f"{base}/mcp_mv_dst",
                )
            error = json.loads(str(exc_info.value))["error"]
            assert error["code"] == "not_found"
            assert "Nothing was moved" in error["message"]
            assert "mcp_mv_src" in await get_file_info(client, paths=[f"{base}/mcp_mv_src"])
        finally:
            await delete_files(client, paths=[f"{base}/mcp_mv_src", f"{base}/mcp_mv_dst"])

    async def test_share_names_are_case_insensitive(self, nas_client: Any) -> None:
        """QA R1 (#173): DSM accepts a differently cased share name, so the tools must too."""
        from mcp_synology.server import create_server

        _, _, config, paths = _unpack(nas_client)
        share = paths["writable_folder"].strip("/").split("/")[0]
        tools = create_server(config)._tool_manager._tools
        result = await tools["list_files"].fn(path=f"/{share.upper()}")
        assert "Unknown shared folder" not in result

    async def test_non_recursive_delete_of_non_empty_folder_is_an_error(
        self, nas_client: Any
    ) -> None:
        """QA R1 (#173): DSM leaves the folder and lists 900 under `errors`; not "Deleted"."""
        client, _, config, paths = _unpack(nas_client)
        _skip_unless_write(config)
        base = paths["writable_folder"].rstrip("/")
        await create_folder(client, paths=[f"{base}/mcp_nonempty/sub"])
        try:
            with pytest.raises(ToolError) as exc_info:
                await delete_files(client, paths=[f"{base}/mcp_nonempty"], recursive=False)
            error = json.loads(str(exc_info.value))["error"]
            assert "recursive=true" in (error.get("suggestion") or "")
            assert "mcp_nonempty" in await get_file_info(client, paths=[f"{base}/mcp_nonempty"])
        finally:
            await delete_files(client, paths=[f"{base}/mcp_nonempty"])

    async def test_delete_parent_and_child_together(self, nas_client: Any) -> None:
        """QA R1 (#173): a child listed with its parent no longer fails after the delete."""
        client, _, config, paths = _unpack(nas_client)
        _skip_unless_write(config)
        base = paths["writable_folder"].rstrip("/")
        await create_folder(client, paths=[f"{base}/mcp_overlap/child"])
        result = await delete_files(
            client,
            paths=[f"{base}/mcp_overlap", f"{base}/mcp_overlap/child", f"{base}/mcp_overlap/"],
        )
        assert "1 item(s)" in result
        with pytest.raises(ToolError):
            await get_file_info(client, paths=[f"{base}/mcp_overlap"])

    async def test_copy_parent_and_child_copies_both(self, nas_client: Any) -> None:
        """QA R2 (#173): copying a folder and a path inside it makes both copies."""
        client, _, config, paths = _unpack(nas_client)
        _skip_unless_write(config)
        base = paths["writable_folder"].rstrip("/")
        src, dest = f"{base}/mcp_cp_overlap/a", f"{base}/mcp_cp_overlap_dest"
        await create_folder(client, paths=[f"{src}/b", dest])
        try:
            result = await copy_files(client, paths=[src, f"{src}/b"], dest_folder=dest)
            assert "Copied 2 item(s)" in result
            # One path per call: a mixed request reports a missing path inline, not raised.
            for copied in (f"{dest}/a/b", f"{dest}/b"):
                await get_file_info(client, paths=[copied])
        finally:
            await delete_files(client, paths=[f"{base}/mcp_cp_overlap", dest])

    async def test_unknown_share_rejected_by_the_tools(self, nas_client: Any) -> None:
        """Through the real server: an unknown share gets not_found naming real shares (#160).

        Before #160, create_folder answered DSM 1100 "Insufficient filesystem permissions"
        and delete_files DSM 900 "Unexpected server error".
        """
        from unittest.mock import AsyncMock, MagicMock

        from mcp_synology.server import create_server

        _, _, config, _ = _unpack(nas_client)
        _skip_unless_write(config)
        tools = create_server(config)._tool_manager._tools
        # delete_files takes the MCP context for progress (#245); the share check fails first.
        mcp_ctx = MagicMock()
        mcp_ctx.report_progress = AsyncMock()
        for name, kwargs in (
            ("create_folder", {"paths": ["/zzz_nonexistent_999/new"]}),
            ("delete_files", {"ctx": mcp_ctx, "paths": ["/zzz_nonexistent_999/x"]}),
            ("list_files", {"path": "/zzz_nonexistent_999"}),
        ):
            with pytest.raises(ToolError) as exc_info:
                await tools[name].fn(**kwargs)
            body = json.loads(str(exc_info.value))
            assert body["error"]["code"] == "not_found", (name, body)
            assert "zzz_nonexistent_999" in body["error"]["message"], name
            assert "list_shares" in body["error"]["message"], name

    async def test_rename_onto_an_existing_name_is_refused(
        self, nas_client: Any, tmp_path: Path
    ) -> None:
        """#183: rename has no overwrite option, so it stays non-destructive only if DSM
        refuses an existing target name instead of replacing it. DSM answers 1200 for a
        folder onto a folder and a file onto a file, reported as already_exists (#188)."""
        client, _, config, paths = _unpack(nas_client)
        _skip_unless_write(config)
        base = f"{paths['writable_folder'].rstrip('/')}/mcp_rename_clash"
        await create_folder(client, paths=[f"{base}/a/keep_a", f"{base}/b/keep_b"])
        (tmp_path / "x.txt").write_bytes(b"xxx")  # 3 B
        (tmp_path / "y.txt").write_bytes(b"yyyyy")  # 5 B
        try:
            for name in ("x.txt", "y.txt"):
                await upload_file(client, local_path=str(tmp_path / name), dest_folder=base)

            for src, new_name in (("a", "b"), ("x.txt", "y.txt")):
                with pytest.raises(ToolError) as exc_info:
                    await rename(client, path=f"{base}/{src}", new_name=new_name)
                error = json.loads(str(exc_info.value))["error"]
                assert error["code"] == "already_exists", (src, error)
                assert f"{base}/{new_name} already exists" in error["message"], src

            # A source that doesn't exist, in a folder that does: DSM's same 1200 (#188).
            with pytest.raises(ToolError) as exc_info:
                await rename(client, path=f"{base}/no-such-file.txt", new_name="z.txt")
            error = json.loads(str(exc_info.value))["error"]
            assert error["code"] == "not_found", error
            assert f"{base}/no-such-file.txt doesn't exist" in error["message"]

            # Both folders, and what's inside each, are untouched.
            await get_file_info(client, paths=[f"{base}/a/keep_a"])
            await get_file_info(client, paths=[f"{base}/b/keep_b"])
            # Both files keep their own content (told apart by size).
            assert "3 B" in await get_file_info(client, paths=[f"{base}/x.txt"])
            assert "5 B" in await get_file_info(client, paths=[f"{base}/y.txt"])
        finally:
            await delete_files(client, paths=[base])

    async def test_rename_invalid_path(self, nas_client: Any) -> None:
        """A path in a share that doesn't exist: DSM's 1200 again, reported as not_found
        because getinfo answers 408 for it (#188)."""
        client, _, _, _ = _unpack(nas_client)
        with pytest.raises(ToolError) as exc_info:
            await rename(client, path="/zzz_nonexistent_999/fake.txt", new_name="new_name")
        logger.info("rename invalid path raised ToolError: %s", exc_info.value)
        error = json.loads(str(exc_info.value))["error"]
        assert error["code"] == "not_found", error
        assert "/zzz_nonexistent_999/fake.txt doesn't exist" in error["message"]


# ---------------------------------------------------------------------------
# System monitoring
# ---------------------------------------------------------------------------


@pytest.mark.integration
class TestSystemInfo:
    """Test system info tool (works for all users via SYNO.DSM.Info)."""

    async def test_get_system_info(self, nas_client: Any) -> None:
        """Should return model, DSM version, uptime; temperature only on physical hardware."""
        client, _, _, _ = _unpack(nas_client)
        result = await get_system_info(client)
        logger.info("get_system_info:\n%s", result)
        assert "Model" in result
        assert "DSM version" in result
        assert "Uptime" in result
        # Virtual DSM has no hardware temp sensor — temperature is optional
        if "VirtualDSM" not in result:
            assert "Temperature" in result

    async def test_system_info_has_ram(self, nas_client: Any) -> None:
        """Should report RAM size."""
        client, _, _, _ = _unpack(nas_client)
        result = await get_system_info(client)
        assert "RAM" in result
        assert "MiB" in result


@pytest.mark.integration
class TestResourceUsage:
    """Test resource utilization tool.

    Uses admin_client fixture for tests that need admin privileges.
    Falls back gracefully when admin config is not available.
    """

    async def test_resource_usage_non_admin(
        self, nas_client: Any, nas_persona: Persona, reauth_spy: ReauthSpy
    ) -> None:
        """A non-admin gets a clear permission error, and 105 never triggers re-auth."""
        if nas_persona.is_admin is None:
            pytest.skip("nas_client's persona is unknown: set is_admin in integration_config.yaml")
        if nas_persona.is_admin:
            pytest.skip("nas_client is an admin on this NAS; see test_resource_usage_admin")
        client, _, _, _ = _unpack(nas_client)
        with pytest.raises(ToolError) as exc:
            await get_resource_usage(client)
        body = json.loads(str(exc.value))
        logger.info("get_resource_usage (non-admin) raised ToolError: %s", exc.value)
        assert body["error"]["code"] == "permission_denied"
        msg = body["error"]["message"].lower()
        assert "admin" in msg or "permission" in msg
        reauth_spy.assert_105_never_reauthed()

    async def test_resource_usage_admin(self, admin_client: Any) -> None:
        """Admin user should get real utilization data."""
        client, _, _, _ = _unpack(admin_client)
        result = await get_resource_usage(client)
        logger.info("get_resource_usage (admin):\n%s", result)
        assert "CPU" in result
        assert "Memory" in result

    async def test_utilization_before_and_during_load(self, admin_client: Any) -> None:
        """Verify utilization reports plausible values under load.

        1. Check CPU is not already pegged (baseline)
        2. Start a DirSize task on a large folder to generate load
        3. Check CPU again — should still return valid data

        The DirSize task is only a load generator — its success or failure
        doesn't affect the test outcome. On Virtual DSM, the task may complete
        instantly (error 599) before generating measurable load.
        """
        client, _, _, paths = _unpack(admin_client)

        # Baseline reading — verify NAS isn't already overloaded
        baseline = await get_resource_usage(client)
        logger.info("Baseline utilization:\n%s", baseline)
        assert "CPU" in baseline, "Baseline should include CPU data"

        # Start a heavy operation concurrently (best-effort load generator)
        dir_task = asyncio.create_task(get_dir_size(client, path=paths["existing_share"]))

        # Wait for the operation to start consuming resources
        await asyncio.sleep(1)

        # Check utilization during the load
        during_load = await get_resource_usage(client)
        logger.info("During-load utilization:\n%s", during_load)

        # Wait for dir_size to complete (cleanup). Tolerate failure —
        # on Virtual DSM the task may finish instantly or error out.
        try:
            await dir_task
        except ToolError:
            logger.info("DirSize load generator failed (expected on Virtual DSM)")

        # Both readings should be valid
        assert "CPU" in during_load
        logger.info("Utilization test passed — both readings returned valid data")
