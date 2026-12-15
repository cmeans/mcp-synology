"""Module system: ModuleInfo, registration helpers, permission tiers."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING, Annotated, Any, TypeVar, get_args

from mcp.types import ToolAnnotations
from pydantic import BaseModel, BeforeValidator, ValidationInfo, field_validator

if TYPE_CHECKING:
    from mcp.server.mcpserver import MCPServer

    from mcp_synology.core.state import ApiInfoEntry
    from mcp_synology.server import SharedClientManager

_Settings = TypeVar("_Settings", bound=BaseModel)


# A tool parameter that takes a numeric ID (a Photos item's, a camera's): a whole number, or
# its digits as text (the parameter says it's an ID, so there's nothing to tell apart).
# Anything else is refused: pydantic would read true and false as 1 and 0 (`album_ids=[true]`
# would delete album 1, `camera_id: true` was camera 1), and 5.0, "5.0", "+5" or "1_000" as IDs
# too. The server words its refusal (`_validation_error_response`).
def whole_id(value: object) -> object:
    if type(value) is int:
        return value
    if isinstance(value, str) and value.strip().isascii() and value.strip().isdigit():
        return int(value.strip())
    raise ValueError("an ID is a whole number, or its digits")


WholeId = Annotated[int, BeforeValidator(whole_id)]


def _plain_types(annotation: Any) -> set[Any]:
    """The types in an annotation, through `| None` and the like."""
    args = get_args(annotation)
    if not args:
        return {annotation}
    return {t for arg in args for t in _plain_types(arg)}


class ModuleSettings(BaseModel):
    """Base of every module's settings: the rules that hold for any setting (#511 PR 3).

    They look at a field's own value, not inside a list or mapping: no setting today holds
    numbers in one.
    """

    @field_validator("*", mode="before")
    @classmethod
    def _same_rules_as_the_config(cls, value: object, info: ValidationInfo) -> object:
        field_name = info.field_name or ""
        types = _plain_types(cls.model_fields[field_name].annotation)
        # Pydantic reads a boolean as 1 or 0, so `task_timeout: on` loaded a 1 s timeout,
        # as `port: yes` loaded port 1.
        if isinstance(value, bool) and bool not in types and types & {int, float}:
            msg = "must be a number, not true or false (YAML reads yes/no/on/off as those)."
            raise ValueError(msg)
        # An empty path names no folder: an error, not "none", as `logging.file` (#511). Bytes
        # are YAML's `!!binary`, which pydantic would decode into a text setting (#553), and
        # `bytes.strip` leaves a no-break space, so it's judged as the text it would become.
        text = value.decode(errors="replace") if isinstance(value, bytes) else value
        if str in types and isinstance(text, str) and not text.strip():
            msg = f"is empty: give a value, or leave {field_name} out."
            raise ValueError(msg)
        return value


class PermissionTier(Enum):
    """Permission tiers for tool access control.

    READ < WRITE < ADMIN — each tier includes all tools from lower tiers.
    """

    READ = "read"
    WRITE = "write"
    ADMIN = "admin"

    def __ge__(self, other: object) -> bool:
        if not isinstance(other, PermissionTier):
            return NotImplemented
        return _TIER_ORDER[self] >= _TIER_ORDER[other]

    def __gt__(self, other: object) -> bool:
        if not isinstance(other, PermissionTier):
            return NotImplemented
        return _TIER_ORDER[self] > _TIER_ORDER[other]

    def __le__(self, other: object) -> bool:
        if not isinstance(other, PermissionTier):
            return NotImplemented
        return _TIER_ORDER[self] <= _TIER_ORDER[other]

    def __lt__(self, other: object) -> bool:
        if not isinstance(other, PermissionTier):
            return NotImplemented
        return _TIER_ORDER[self] < _TIER_ORDER[other]


_TIER_ORDER: dict[PermissionTier, int] = {
    PermissionTier.READ: 0,
    PermissionTier.WRITE: 1,
    PermissionTier.ADMIN: 2,
}


@dataclass
class ApiRequirement:
    """A DSM API a module calls, for `mcp-synology check` to look for (#910).

    ``min_version`` is the highest version the module sends unconditionally (a newer version
    used only where the NAS offers it, such as Photos' ``Browse.Item`` v7, doesn't count).
    Required means the module's main tools need it; an API only some tools or optional
    sections use is optional. ``tests/modules/test_required_apis.py`` checks each list's API names
    against the names the code writes out at its calls, and against its spec and DSM's captured
    API lists; ``min_version`` only for Photos' and Surveillance Station's written-out versions.
    """

    api_name: str
    min_version: int = 1
    optional: bool = False


@dataclass
class ToolInfo:
    """Metadata for a single MCP tool."""

    name: str
    description: str
    permission_tier: PermissionTier = PermissionTier.READ
    annotations: ToolAnnotations | None = None
    # A display name for clients, where the name alone is ambiguous next to another
    # module's tool (Photos' photo_folder beside File Station's create_folder).
    title: str | None = None


@dataclass
class ModuleInfo:
    """Static metadata for a module."""

    name: str
    description: str
    required_apis: list[ApiRequirement] = field(default_factory=list)
    tools: list[ToolInfo] = field(default_factory=list)
    settings_schema: type[ModuleSettings] | None = None
    # The DSM package the module's APIs come with, if they aren't part of DSM itself.
    package: str | None = None


@dataclass
class RegisterContext:
    """Context passed to each module's register() function."""

    server: MCPServer
    manager: SharedClientManager
    allowed_tools: set[str]
    display_name: str
    # Already validated (server.module_settings); None means the module's defaults.
    settings: BaseModel | None = None
    # The top-level allowed_local_paths, shared by every module (#257).
    allowed_local_paths: list[str] | None = None
    # The NAS's host from the config (`connection.host`): create_download refuses
    # sources naming it (#648).
    nas_host: str | None = None

    def settings_as(self, schema: type[_Settings]) -> _Settings:
        """This module's validated settings, or its defaults when none were given."""
        if self.settings is None:
            return schema()
        if not isinstance(self.settings, schema):
            msg = f"Expected {schema.__name__}, got {type(self.settings).__name__}"
            raise TypeError(msg)
        return self.settings


def default_annotations(tier: PermissionTier) -> ToolAnnotations:
    """Return default ToolAnnotations for a permission tier."""
    if tier == PermissionTier.READ:
        return ToolAnnotations(read_only_hint=True, destructive_hint=False)
    return ToolAnnotations(read_only_hint=False, destructive_hint=False)


def filter_tools_by_permission(
    tools: list[ToolInfo],
    tier: PermissionTier,
) -> set[str]:
    """Return tool names that are allowed at the given permission tier."""
    return {t.name for t in tools if t.permission_tier <= tier}


def validate_api_requirements(
    requirements: list[ApiRequirement],
    api_cache: dict[str, ApiInfoEntry],
) -> list[str]:
    """What a module's requirements lack on this NAS, one line each; empty if nothing.

    ``SYNO.API.Info`` is the same for every account, so this says only whether an API is
    there and at which versions, never whether this account may use it.
    """
    issues: list[str] = []
    for req in requirements:
        info = api_cache.get(req.api_name)
        if info is None:
            issues.append(
                f"{req.api_name} isn't on this NAS: some tools, or parts of their replies, "
                "won't work."
                if req.optional
                else f"{req.api_name} isn't on this NAS: the module won't work."
            )
        elif req.min_version > info.max_version:
            issues.append(
                f"{req.api_name} goes up to v{info.max_version} on this NAS, and the module "
                f"sends v{req.min_version}: "
                + ("some of its tools won't work." if req.optional else "the module won't work.")
            )
    return issues


def api_notices(info: ModuleInfo, api_cache: dict[str, ApiInfoEntry]) -> list[str]:
    """``validate_api_requirements`` for one module, but a package with none of its required
    APIs listed gets one line naming the package rather than one for each API."""
    needed = [r.api_name for r in info.required_apis if not r.optional]
    if info.package and needed and not any(api in api_cache for api in needed):
        return [
            f"{info.package}'s APIs aren't on this NAS, so the module won't work: check that "
            f"{info.package} is installed and running (Package Center), or take {info.name} out "
            "of the config's modules."
        ]
    return validate_api_requirements(info.required_apis, api_cache)
