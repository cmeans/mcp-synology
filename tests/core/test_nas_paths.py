"""The path and new-name rules every module shares (`core/nas_paths.py`, #910)."""

from __future__ import annotations

import json
from typing import Any

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from mcp_synology.core.nas_paths import bin_index, check_parts, normalize_path


def _error(exc: pytest.ExceptionInfo[ToolError]) -> dict[str, Any]:
    return json.loads(str(exc.value))["error"]  # type: ignore[no-any-return]


class TestNormalizePath:
    def test_adds_leading_slash(self) -> None:
        assert normalize_path("video/test") == "/video/test"

    def test_preserves_leading_slash(self) -> None:
        assert normalize_path("/video/test") == "/video/test"

    def test_strips_trailing_slash(self) -> None:
        assert normalize_path("/video/test/") == "/video/test"

    def test_root_path(self) -> None:
        assert normalize_path("/") == "/"

    @pytest.mark.parametrize(
        ("path", "normalized"),
        [
            # Padding before a leading slash goes; nothing else is stripped (#488): DSM
            # keeps whitespace in a name exactly.
            ("  /video", "/video"),
            ("  /video  ", "/video  "),
            ("/video/x/ ", "/video/x/ "),
            ("/video/x/ /", "/video/x/ "),
            ("/video/foo ", "/video/foo "),
            ("/video/\tfoo\u00a0", "/video/\tfoo\u00a0"),
            # No leading slash: the whitespace is part of the first name.
            ("  video/x", "/  video/x"),
            ("   ", "/"),
            ("", "/"),
            # Slashes only: the root, not "" (pre-QA r2 on #510).
            ("//", "/"),
            ("///", "/"),
        ],
    )
    def test_takes_the_path_exactly(self, path: str, normalized: str) -> None:
        assert normalize_path(path) == normalized


class TestCheckParts:
    @pytest.mark.parametrize(
        ("raw", "normalized"),
        [
            ("/video/a", "/video/a"),
            ("video/a/", "/video/a"),
            (" /video/a", "/video/a"),
            # Taken exactly (#488): DSM keeps whitespace in a name.
            ("/video/x/ ", "/video/x/ "),
            ("/video/x/foo ", "/video/x/foo "),
            ("/video/ /x", "/video/ /x"),
            ("/video/a\tb", "/video/a\tb"),
            # A backslash is an ordinary character on DSM (408 as a separator; #472).
            ("/video/a\\b", "/video/a\\b"),
            ("/video/.hidden", "/video/.hidden"),
            ("/video/a..b", "/video/a..b"),
            ("/video/#recycle2/a", "/video/#recycle2/a"),
        ],
    )
    def test_passes_exactly(self, raw: str, normalized: str) -> None:
        assert check_parts(raw, "path") == normalized

    def test_nul_is_refused(self) -> None:
        """DSM cuts a path at a NUL: Delete of `<dir>/a<NUL>x` deleted `a` (#472)."""
        with pytest.raises(ToolError) as exc:
            check_parts("/video/a\x00x", "paths")
        error = _error(exc)
        assert (error["code"], error["param"], error["value"]) == (
            "invalid_parameter",
            "paths",
            "/video/a\x00x",
        )
        assert error["message"] == (
            "Invalid path '/video/a\\x00x': a NUL character isn't allowed. DSM cuts a path at "
            "a NUL, so the request would act on another item."
        )

    @pytest.mark.parametrize(
        "raw", ["/video/.", "/video/x/..", "/video/ .. /x", "/video/x/..\t", "/video/\t./x"]
    )
    def test_dot_parts_are_refused(self, raw: str) -> None:
        with pytest.raises(ToolError) as exc:
            check_parts(raw, "path")
        assert _error(exc)["message"] == f"Invalid path {raw!r}: '.' and '..' parts aren't allowed."

    @pytest.mark.parametrize("raw", ["//video", "/video//x", "/video/x//y"])
    def test_an_empty_part_is_refused(self, raw: str) -> None:
        """DSM doesn't collapse `//`: `<dir>//a` answers 408 (#510 probe)."""
        with pytest.raises(ToolError) as exc:
            check_parts(raw, "path")
        assert (
            _error(exc)["message"] == f"Invalid path {raw!r}: an empty part (`//`) isn't allowed."
        )


def test_bin_index() -> None:
    assert bin_index(["video", "#recycle", "x"]) == 1
    assert bin_index(["homes", "alice", "#recycle"]) == 2
    assert bin_index(["video", "#RECYCLE"]) is None  # DSM matches #recycle exactly
    assert bin_index(["video", "alice", "#recycle"]) is None


@pytest.mark.parametrize(
    "raw",
    ["/video/a\nb", "/video/a\x1bb/x", "/video/a\u2028b", "/video/a\u202eb", "/video/a\U000e0041"],
)
def test_a_path_that_could_forge_a_reply_line_is_refused(raw: str) -> None:
    """#604: replies show such names escaped, so a name that holds one can't be acted on, and
    a tool can't echo it back raw. A tab is still allowed (#488)."""
    from mcp_synology.core.nas_paths import check_parts

    with pytest.raises(ToolError) as exc:
        check_parts(raw, "path")
    assert "isn't allowed" in _error(exc)["message"]
    assert (
        "File Station's tools and Download Station's destinations take paths only"
        in (_error(exc)["suggestion"])
    )
    assert check_parts("/video/a\tb", "path") == "/video/a\tb"


def test_a_forging_path_refusal_keeps_its_callers_advice() -> None:
    """QA round 5 on #605: the caller's own advice comes after the shared text."""
    from mcp_synology.core.nas_paths import DEFAULT_SUGGESTION, check_parts
    from mcp_synology.modules.downloadstation.helpers import (
        _DESTINATION_ADVICE,
        normalize_destination,
    )
    from mcp_synology.modules.filestation.paths import resolve_bin_items
    from mcp_synology.modules.photos.helpers import FOLDER_ADVICE, check_folder_path

    with pytest.raises(ToolError) as exc:
        check_parts("/video/a\nb", "path")
    assert _error(exc)["suggestion"].endswith(DEFAULT_SUGGESTION)
    with pytest.raises(ToolError) as exc:
        normalize_destination("video/a\nb", operation="Create download")
    assert _error(exc)["suggestion"].endswith(_DESTINATION_ADVICE)
    with pytest.raises(ToolError) as exc:
        check_folder_path("/a\nb")
    assert _error(exc)["suggestion"].endswith(FOLDER_ADVICE)
    with pytest.raises(ToolError) as exc:
        resolve_bin_items("video", ["Shows/a\nb"], "paths")
    assert "as list_recycle_bin shows it" in _error(exc)["suggestion"]
