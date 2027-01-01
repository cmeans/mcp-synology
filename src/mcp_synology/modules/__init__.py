"""Module system: ModuleInfo, registration helpers, permission tiers."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING, Any, Protocol, TypeVar, get_args

from mcp.types import ToolAnnotations
from pydantic import BaseModel, ValidationInfo, field_validator

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from mcp.server.mcpserver import MCPServer

    from mcp_synology.core.state import ApiInfoEntry
    from mcp_synology.server.manager import SharedClientManager

_Settings = TypeVar("_Settings", bound=BaseModel)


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
    # A true-or-false setting of the module, off by default, that serves this tool besides its
    # tier: for what a user should turn on knowingly, such as making containers (#268). Declare
    # it `StrictBool`: only a real `true` counts.
    setting: str | None = None


class Instructions(Protocol):
    """A module's section of the server instructions; ``writes`` is whether this connection
    registers any of its WRITE tools (#318)."""

    def __call__(self, *, writes: bool) -> str: ...


@dataclass
class LocalFiles:
    """The tools that read or write files on this machine, for the instructions' LOCAL PATHS."""

    tools: tuple[str, ...]
    # What the tools registered say they do, before "inside these folders (or below them)".
    says: Callable[[list[str]], str]


def only(verb: str, what: str = "") -> Callable[[list[str]], str]:
    """``upload_file only uses local paths``, ``upload_file and download_file only use …``."""

    def says(tools: list[str]) -> str:
        return f"{' and '.join(tools)} only {verb}{'' if len(tools) > 1 else 's'}{what}"

    return says


@dataclass
class Transfer:
    """What to tell the model when a file transfer fails on the network (#784)."""

    # The setting that bounds each wait, as the user knows it, and its value in seconds when it
    # isn't set.
    setting: str
    default: int
    # What to check before trying again, read after "Before retrying, ": lower case first, and a
    # period at the end.
    check: str | None = None


@dataclass
class ModuleInfo:
    """Static metadata for a module, and what the server asks it: the server itself names no
    module (#910)."""

    name: str
    description: str
    required_apis: list[ApiRequirement] = field(default_factory=list)
    tools: list[ToolInfo] = field(default_factory=list)
    settings_schema: type[ModuleSettings] | None = None
    # The DSM package the module's APIs come with, if they aren't part of DSM itself.
    package: str | None = None
    # What the module's users need beyond the config ("a DSM administrator account").
    needs: str | None = None
    instructions: Instructions | None = None
    local_files: LocalFiles | None = None
    # By DSM call (`SYNO.X/method`), for a transfer whose network error reaches a reply.
    transfers: dict[str, Transfer] = field(default_factory=dict)
    # Parameters that may hold a line break, since replies escape or never echo them. The server
    # merges every module's, so the name is exempt on any module's tool: list a tool that takes
    # one in `test_only_tools_that_take_free_text_have_those_argument_names`.
    free_text_parameters: frozenset[str] = frozenset()
    # Parameters renamed since a release, with what replaced each. Merged over every module too.
    renamed_parameters: dict[str, tuple[str, ...]] = field(default_factory=dict)
    # The tools a model calls first for this module's questions (#904). Their descriptions also
    # carry the rules the server instructions give, since some clients never deliver those: which
    # NAS connection to use, and how to turn on the tools this connection withholds.
    discovery_tools: tuple[str, ...] = ()


@dataclass
class RegisterContext:
    """Context passed to each module's register() function."""

    server: MCPServer
    manager: SharedClientManager
    allowed_tools: set[str]
    display_name: str
    # Already validated (server.validation.module_settings); None means the module's defaults.
    settings: BaseModel | None = None
    # The top-level allowed_local_paths, shared by every module (#257).
    allowed_local_paths: list[str] | None = None
    # The NAS's host from the config (`connection.host`): create_download refuses
    # sources naming it (#648).
    nas_host: str | None = None
    # Text the server adds to a tool's description, by tool name (#904; `discovery_tools`).
    description_notes: dict[str, str] = field(default_factory=dict)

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
    settings: Mapping[str, Any] | None = None,
) -> set[str]:
    """Return tool names that are allowed at the given permission tier, by the module's
    ``settings`` as the config gives them."""
    on = {name for name, value in (settings or {}).items() if value is True}
    return {
        t.name
        for t in tools
        if t.permission_tier <= tier and (t.setting is None or t.setting in on)
    }


def validate_api_requirements(
    requirements: list[ApiRequirement],
    apis: Mapping[str, ApiInfoEntry],
) -> list[str]:
    """What a module's requirements lack on this NAS, one line each; empty if nothing.

    ``SYNO.API.Info`` is the same for every account, so this says only whether an API is
    there and at which versions, never whether this account may use it.
    """
    issues: list[str] = []
    for req in requirements:
        info = apis.get(req.api_name)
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


def api_notices(info: ModuleInfo, apis: Mapping[str, ApiInfoEntry]) -> list[str]:
    """``validate_api_requirements`` for one module, but a package with none of its required
    APIs listed gets one line naming the package rather than one for each API."""
    needed = [r.api_name for r in info.required_apis if not r.optional]
    if info.package and needed and not any(api in apis for api in needed):
        return [
            f"{info.package}'s APIs aren't on this NAS, so the module won't work: check that "
            f"{info.package} is installed and running (Package Center), or take {info.name} out "
            "of the config's modules."
        ]
    return validate_api_requirements(info.required_apis, apis)
