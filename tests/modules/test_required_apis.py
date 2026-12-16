"""Each module's ``required_apis`` is true (#910): what `mcp-synology check` reports.

- **Called:** the list names the DSM APIs the module's code writes out at its calls, read from
  its source (a name or version passed through a variable, such as Photos' ``_by_ref`` tuples,
  isn't seen; Photos' calls take a suffix, and a call without ``personal=True`` also reaches the
  ``SYNO.FotoTeam`` API; Surveillance Station's names come from ``VERSIONS``).
- **Versions:** where the code names a version literally, ``min_version`` is the highest one it
  sends unconditionally (Photos and Surveillance Station; a version used only where the NAS
  offers it, such as ``Browse.Item`` v7, isn't literal).
- **Captured:** on DSM's own API lists (``fixtures/api_info``: the four vdsm images, bake v9,
  and the maintainer's NAS, DSM 7.1.1), the check reports only what's really missing.
- **Specs:** each module spec's ``required_apis`` block matches the code.
"""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from mcp_synology.core.state import ApiInfoEntry
from mcp_synology.modules import validate_api_requirements
from mcp_synology.modules.surveillance.helpers import SS, VERSIONS
from mcp_synology.server.registry import _MODULE_REGISTRY, api_requirement_notices
from tests.conftest import make_test_config

if TYPE_CHECKING:
    from mcp_synology.core.config import AppConfig

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src" / "mcp_synology" / "modules"
CAPTURES = Path(__file__).parent / "fixtures" / "api_info"
_API = re.compile(r"SYNO\.[A-Za-z0-9]+(?:\.[A-Za-z0-9]+)*")

# File Station's upload and download go through `DsmClient.upload` and `DsmClient.download`
# (core/client.py), which name the API themselves.
_THROUGH_THE_CLIENT = {
    "filestation": {"upload": "SYNO.FileStation.Upload", "download": "SYNO.FileStation.Download"}
}

# Photos' upload and downloads take the API by `ph.api(...)` and send it themselves, with the
# version beside it (transfer.py).
_PHOTOS_API_VERSIONS = {"Download": 1, "Thumbnail": 2, "Upload.Item": 1}

# Photos uses these only where `ph.has()` finds them (Photos 1.9; 1.3.4 has no Concept API),
# refusing the request as not supported otherwise, so they aren't listed: the check would warn
# on every DSM 7.1 NAS, which can't get Photos 1.9.
_FEATURE_DETECTED = {"Browse.Concept"}


def _declared(module: str) -> dict[str, tuple[int, bool]]:
    reqs = _MODULE_REGISTRY[module].MODULE_INFO.required_apis
    names = [r.api_name for r in reqs]
    assert len(names) == len(set(names)), f"{module} lists an API twice"
    return {r.api_name: (r.min_version, r.optional) for r in reqs}


def _trees(module: str) -> list[ast.Module]:
    return [ast.parse(p.read_text(encoding="utf-8")) for p in sorted((SRC / module).rglob("*.py"))]


def _literal_apis(module: str) -> set[str]:
    """Every string in the module's code that is a whole API name (not a prefix, a docstring
    or a comment), outside the list itself."""
    found: set[str] = set()
    for tree in _trees(module):
        listed = {
            id(arg)
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "ApiRequirement"
            for arg in ast.walk(node)
        }
        found |= {
            node.value
            for node in ast.walk(tree)
            if isinstance(node, ast.Constant)
            and id(node) not in listed
            and isinstance(node.value, str)
            and _API.fullmatch(node.value)
        }
        found |= {
            _THROUGH_THE_CLIENT[module][node.func.attr]
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in _THROUGH_THE_CLIENT.get(module, {})
        }
    return found


def _photos_calls(only: str | None = None) -> dict[str, tuple[bool, set[int]]]:
    """Each suffix Photos calls: whether any call reaches Shared Space, and the literal
    versions it sends."""
    calls: dict[str, tuple[bool, set[int]]] = {}
    for tree in _trees("photos"):
        for node in ast.walk(tree):
            if not (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in ((only,) if only else ("call", "walk", "has", "api"))
                and node.args
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)
            ):
                continue
            keywords = {k.arg: k.value for k in node.keywords}
            personal = keywords.get("personal")
            team = not (isinstance(personal, ast.Constant) and personal.value is True)
            version = keywords.get("version")
            if node.func.attr == "has" and len(node.args) > 1:
                version = node.args[1]
            versions = (
                {version.value}
                if isinstance(version, ast.Constant) and isinstance(version.value, int)
                else set()
            )
            if version is None and node.func.attr in ("call", "walk"):
                versions = {1}  # the helpers' default
            suffix = node.args[0].value
            was_team, was_versions = calls.get(suffix, (False, set()))
            calls[suffix] = (was_team or team, was_versions | versions)
    return calls


def test_photos_scan_sees_the_calls() -> None:
    """The scan below reads Photos' calls; if it saw none, every check of them would pass."""
    calls = _photos_calls()
    assert {"Browse.Item", "Browse.Folder", "Browse.Album", "Download"} <= set(calls)
    assert calls["Browse.Album"][0] is False  # personal only
    assert calls["Browse.Item"][0] is True


@pytest.mark.parametrize("module", ["system", "filestation", "downloadstation", "storage"])
def test_the_list_is_what_the_code_calls(module: str) -> None:
    called = _literal_apis(module)
    declared = set(_declared(module))
    assert not called - declared, f"{module} calls APIs its required_apis leaves out"
    assert not declared - called, f"{module}'s required_apis lists APIs it never calls"


def test_feature_detected_apis_are_checked_first() -> None:
    """Each API left out as feature-detected is looked up with ``has()`` in the code."""
    has = {suffix for suffix, (_, _) in _photos_calls(only="has").items()}
    assert has >= _FEATURE_DETECTED


def test_photos_list_is_what_the_code_calls() -> None:
    calls = {s: c for s, c in _photos_calls().items() if s not in _FEATURE_DETECTED}
    expected = {f"SYNO.Foto.{s}" for s in calls} | {
        f"SYNO.FotoTeam.{s}" for s, (team, _) in calls.items() if team
    }
    assert set(_declared("photos")) == expected


def test_photos_min_versions_are_what_the_code_sends() -> None:
    declared = _declared("photos")
    for suffix, (team, versions) in _photos_calls().items():
        if suffix in _FEATURE_DETECTED:
            continue
        sent = max(versions | {_PHOTOS_API_VERSIONS.get(suffix, 1)})
        names = [f"SYNO.Foto.{suffix}"] + ([f"SYNO.FotoTeam.{suffix}"] if team else [])
        for name in names:
            assert declared[name][0] == sent, f"{name}: min_version should be {sent}"


def test_surveillance_list_and_versions_are_what_the_code_sends() -> None:
    sent: dict[str, int] = {}
    for (short, _method), version in VERSIONS.items():
        sent[SS + short] = max(version, sent.get(SS + short, 0))
    declared = _declared("surveillance")
    assert set(declared) == set(sent)
    assert {name: v for name, (v, _) in declared.items()} == sent


def _capture(path: Path) -> dict[str, ApiInfoEntry]:
    data = json.loads(path.read_text(encoding="utf-8"))["_api_info"]
    return {
        name: ApiInfoEntry(
            path="entry.cgi", min_version=v["minVersion"], max_version=v["maxVersion"]
        )
        for name, v in data.items()
    }


CAPTURE_FILES = sorted(CAPTURES.glob("*.json"))


def test_the_captures_are_there() -> None:
    assert [p.stem for p in CAPTURE_FILES] == [
        "dsm-7.1-vdsm",
        "dsm-7.1.1-realnas",
        "dsm-7.2.2-vdsm",
        "dsm-7.3.2-vdsm",
        "dsm-7.4.1-vdsm",
    ]


@pytest.mark.parametrize("path", CAPTURE_FILES, ids=lambda p: p.stem)
def test_check_reports_only_what_the_nas_lacks(path: Path) -> None:
    api_cache = _capture(path)
    found = set()
    for name, module in _MODULE_REGISTRY.items():
        if name == "surveillance" and path.stem.endswith("-vdsm"):
            continue
        found |= set(validate_api_requirements(module.MODULE_INFO.required_apis, api_cache))
    assert found == set()


_SPEC_LINE = re.compile(
    r'ApiRequirement\(api_name="([^"]+)", min_version=(\d+)(, optional=True)?\)'
)


@pytest.mark.parametrize("module", sorted(_MODULE_REGISTRY))
def test_the_spec_lists_the_same(module: str) -> None:
    text = (ROOT / "docs" / "specs" / f"{module}-module-spec.md").read_text(encoding="utf-8")
    block = text[text.index("    required_apis=[\n") : text.index("    ],\n")]
    listed = {name: (int(v), bool(opt)) for name, v, opt in _SPEC_LINE.findall(block)}
    assert listed == _declared(module), (
        f"docs/specs/{module}-module-spec.md's required_apis differs from the code"
    )


def _config(*enabled: str, disabled: tuple[str, ...] = ()) -> AppConfig:
    modules = {name: {"enabled": True} for name in enabled}
    modules |= {name: {"enabled": False} for name in disabled}
    return make_test_config(modules=modules)


def _without(prefix: str, capture: str = "dsm-7.4.1-vdsm") -> dict[str, ApiInfoEntry]:
    api_cache = _capture(CAPTURES / f"{capture}.json")
    return {name: e for name, e in api_cache.items() if not name.startswith(prefix)}


@pytest.mark.parametrize(
    ("module", "prefix", "capture", "package"),
    [
        ("photos", "SYNO.Foto", "dsm-7.4.1-vdsm", "Synology Photos"),
        ("downloadstation", "SYNO.DownloadStation", "dsm-7.4.1-vdsm", "Download Station"),
        ("surveillance", "SYNO.SurveillanceStation", "dsm-7.1.1-realnas", "Surveillance Station"),
    ],
)
def test_a_package_not_installed_is_one_line(
    module: str, prefix: str, capture: str, package: str
) -> None:
    notices = api_requirement_notices(_config(module), _without(prefix, capture))
    assert notices == [
        f"{module}: {package}'s APIs aren't on this NAS, so the module won't work: check that "
        f"{package} is installed and running (Package Center), or take {module} out of the "
        "config's modules."
    ]


def test_a_package_with_some_required_apis_is_not_called_missing() -> None:
    """The package line needs every required API absent: one missing gets its own line."""
    api_cache = _capture(CAPTURES / "dsm-7.1.1-realnas.json")
    del api_cache["SYNO.SurveillanceStation.Camera"]
    assert api_requirement_notices(_config("surveillance"), api_cache) == [
        "surveillance: SYNO.SurveillanceStation.Camera isn't on this NAS: the module won't work."
    ]


def test_notices_name_the_module_and_skip_disabled_ones() -> None:
    api_cache = _without("SYNO.FotoTeam")  # Photos installed, Shared Space's APIs gone
    notices = api_requirement_notices(_config("photos", disabled=("surveillance",)), api_cache)
    assert len(notices) == 11
    assert notices[0] == (
        "photos: SYNO.FotoTeam.Browse.Item isn't on this NAS: some tools, or parts of their "
        "replies, won't work."
    )
    assert api_requirement_notices(_config("system", disabled=("photos",)), api_cache) == []


def test_check_says_when_every_api_is_there(capsys: pytest.CaptureFixture[str]) -> None:
    from mcp_synology.cli.check import _report_api_requirements

    _report_api_requirements(_config("filestation"), _capture(CAPTURES / "dsm-7.4.1-vdsm.json"))
    out = capsys.readouterr()
    assert out.out == "Every API the enabled modules need is on this NAS.\n"
    assert out.err == ""


def test_check_warns_for_each_missing_api(capsys: pytest.CaptureFixture[str]) -> None:
    from mcp_synology.cli.check import _report_api_requirements

    _report_api_requirements(_config("system"), {})
    out = capsys.readouterr()
    assert out.out == ""
    assert out.err.splitlines() == [
        "Warning: system: SYNO.DSM.Info isn't on this NAS: the module won't work.",
        *(
            f"Warning: system: {name} isn't on this NAS: some tools, or parts of their replies, "
            "won't work."
            for name in (
                "SYNO.Core.System",
                "SYNO.Core.Region.NTP",
                "SYNO.Core.System.Status",
                "SYNO.Core.System.Utilization",
            )
        ),
    ]
