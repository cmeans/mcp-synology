"""Tests for modules/__init__.py: module system, permission tiers, API requirements."""

from __future__ import annotations

from mcp_synology.core.state import ApiInfoEntry
from mcp_synology.modules import (
    ApiRequirement,
    ModuleInfo,
    PermissionTier,
    ToolInfo,
    filter_tools_by_permission,
    validate_api_requirements,
)


class TestPermissionTier:
    def test_ordering(self) -> None:
        assert PermissionTier.READ < PermissionTier.WRITE
        assert PermissionTier.WRITE < PermissionTier.ADMIN
        assert PermissionTier.ADMIN > PermissionTier.READ

    def test_equality(self) -> None:
        assert PermissionTier.READ <= PermissionTier.READ
        assert PermissionTier.READ >= PermissionTier.READ

    def test_values(self) -> None:
        assert PermissionTier.READ.value == "read"
        assert PermissionTier.WRITE.value == "write"
        assert PermissionTier.ADMIN.value == "admin"

    def test_comparison_with_non_tier_returns_notimplemented(self) -> None:
        """The reflected-comparison contract: comparing PermissionTier to a
        non-PermissionTier value returns NotImplemented from each operator
        so Python can fall back to the other operand's reflected method.

        This walks the `if not isinstance(other, PermissionTier): return
        NotImplemented` defensive branches in modules/__init__.py:30/35/40/45.
        """
        tier = PermissionTier.READ
        assert tier.__ge__("not a tier") is NotImplemented
        assert tier.__gt__(42) is NotImplemented
        assert tier.__le__(None) is NotImplemented
        assert tier.__lt__(object()) is NotImplemented


class TestFilterToolsByPermission:
    def _sample_tools(self) -> list[ToolInfo]:
        return [
            ToolInfo("list_shares", "List shares", PermissionTier.READ),
            ToolInfo("list_files", "List files", PermissionTier.READ),
            ToolInfo("move_files", "Move files", PermissionTier.WRITE),
            ToolInfo("delete_files", "Delete files", PermissionTier.WRITE),
            ToolInfo("admin_op", "Admin operation", PermissionTier.ADMIN),
        ]

    def test_read_tier(self) -> None:
        tools = self._sample_tools()
        allowed = filter_tools_by_permission(tools, PermissionTier.READ)
        assert allowed == {"list_shares", "list_files"}

    def test_write_tier(self) -> None:
        tools = self._sample_tools()
        allowed = filter_tools_by_permission(tools, PermissionTier.WRITE)
        assert allowed == {"list_shares", "list_files", "move_files", "delete_files"}

    def test_admin_tier(self) -> None:
        tools = self._sample_tools()
        allowed = filter_tools_by_permission(tools, PermissionTier.ADMIN)
        assert len(allowed) == 5


class TestValidateApiRequirements:
    def _sample_cache(self) -> dict[str, ApiInfoEntry]:
        return {
            "SYNO.FileStation.List": ApiInfoEntry(path="entry.cgi", min_version=1, max_version=2),
            "SYNO.FileStation.Search": ApiInfoEntry(path="entry.cgi", min_version=1, max_version=2),
        }

    def test_all_requirements_met(self) -> None:
        reqs = [
            ApiRequirement("SYNO.FileStation.List", min_version=1),
            ApiRequirement("SYNO.FileStation.Search", min_version=1),
        ]
        issues = validate_api_requirements(reqs, self._sample_cache())
        assert issues == []

    def test_missing_required_api(self) -> None:
        reqs = [ApiRequirement("SYNO.NonExistent", min_version=1)]
        issues = validate_api_requirements(reqs, self._sample_cache())
        assert issues == ["SYNO.NonExistent isn't on this NAS: the module won't work."]

    def test_missing_optional_api(self) -> None:
        reqs = [ApiRequirement("SYNO.NonExistent", min_version=1, optional=True)]
        issues = validate_api_requirements(reqs, self._sample_cache())
        assert issues == [
            "SYNO.NonExistent isn't on this NAS: some tools, or parts of their replies, won't work."
        ]

    def test_version_too_high(self) -> None:
        reqs = [ApiRequirement("SYNO.FileStation.List", min_version=5)]
        issues = validate_api_requirements(reqs, self._sample_cache())
        assert issues == [
            "SYNO.FileStation.List goes up to v2 on this NAS, and the module sends v5: "
            "some of its tools won't work."
        ]

    def test_optional_version_too_high(self) -> None:
        reqs = [ApiRequirement("SYNO.FileStation.List", min_version=3, optional=True)]
        issues = validate_api_requirements(reqs, self._sample_cache())
        assert issues == [
            "SYNO.FileStation.List goes up to v2 on this NAS, and the module sends v3: "
            "some of its tools won't work."
        ]

    def test_the_highest_version_is_enough(self) -> None:
        reqs = [ApiRequirement("SYNO.FileStation.List", min_version=2)]
        assert validate_api_requirements(reqs, self._sample_cache()) == []


class TestModuleInfo:
    def test_module_info_creation(self) -> None:
        info = ModuleInfo(
            name="filestation",
            description="File Station module",
            required_apis=[ApiRequirement("SYNO.FileStation.List")],
            tools=[ToolInfo("list_shares", "List shares")],
        )
        assert info.name == "filestation"
        assert len(info.tools) == 1
        assert info.settings_schema is None
