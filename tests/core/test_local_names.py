"""Local file names built from NAS text can't break out of a quoted shell word
(core/local_names): the helper, `shown_local`'s quoting, each tool that saves a file, and a
guard that every local write site is one of them."""

from __future__ import annotations

import ast
import json
import shlex
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
import respx
from mcp.server.mcpserver.exceptions import ToolError

from mcp_synology.core.display import shown_local
from mcp_synology.core.local_names import (
    SHELL_ACTIVE,
    SHELL_SPECIAL,
    shell_problem,
    shell_safe_name,
)
from mcp_synology.modules.filestation.transfer import download_file
from mcp_synology.modules.photos.transfer import _dest_name
from mcp_synology.modules.surveillance.cameras import image_name, local_name
from tests.conftest import BASE_URL

if TYPE_CHECKING:
    from mcp_synology.core.client import DsmClient

SRC = Path(__file__).resolve().parents[2] / "src" / "mcp_synology"

# Names a shell would run or expand inside double quotes, or read as an option.
HOSTILE = [
    "$(id)",
    "x`id`y",
    "$HOME",
    "it's",
    'say "hi"',
    "%PATH%",
    "wow!",
    "a’b",  # PowerShell takes a curly quote as a quote
    "a“b",
    "-rf",
    "--output=x",
    "it's $(id) `x` %P% !h",
]
# Common names that hold what a shell reads only outside quotes: kept as they are.
KEPT = ["Tom & Jerry (1999).mkv", "a;b", "IMG [1].jpg", "Front door", "x{1}", "a|b<c>d*e?"]


class TestHelper:
    @pytest.mark.parametrize("name", HOSTILE)
    def test_a_hostile_name_is_a_problem_and_is_cleaned(self, name: str) -> None:
        assert shell_problem(name) is not None
        safe = shell_safe_name(name)
        assert shell_problem(safe) is None, safe
        assert len(safe) == len(name)

    @pytest.mark.parametrize("name", KEPT)
    def test_a_name_without_them_is_kept(self, name: str) -> None:
        assert shell_problem(name) is None
        assert shell_safe_name(name) == name

    def test_the_problem_names_the_character(self) -> None:
        assert shell_problem("a$b") == (
            "it holds '$', which a shell can run or expand even inside quotes"
        )
        assert shell_problem("-x") == "it starts with '-', which a command can read as an option"

    def test_only_a_leading_dash_counts(self) -> None:
        assert shell_safe_name("--x") == "_-x"
        assert shell_safe_name("a-b") == "a-b"

    def test_the_sets_dont_overlap(self) -> None:
        assert not SHELL_ACTIVE & SHELL_SPECIAL


class TestShownLocal:
    @pytest.mark.parametrize("name", HOSTILE + KEPT)
    def test_a_cleaned_name_is_safe_in_any_quotes(self, name: str) -> None:
        """Whatever quotes a model puts around the shown path, nothing in it runs: it's bare
        with no shell character, or single-quoted with no single quote inside."""
        path = f"/home/u/Downloads/{shell_safe_name(name)}"
        text = shown_local(path)
        assert not any(c in SHELL_ACTIVE for c in path.lstrip("/").replace("/", ""))
        if text == path:
            assert not any(c in SHELL_ACTIVE | SHELL_SPECIAL for c in path), text
        else:
            assert text == f"'{path}'", text
            assert shlex.split(text) == [path]

    @pytest.mark.parametrize("char", sorted(SHELL_SPECIAL))
    def test_a_path_holding_a_shell_character_is_quoted(self, char: str) -> None:
        assert shown_local(f"/home/u/a{char}b") == f"'/home/u/a{char}b'"

    def test_a_windows_separator_isnt_a_shell_character(self) -> None:
        # On POSIX a backslash is part of a name, so it counts; Windows' own separator is
        # checked by part (test_local_paths.test_shown_local_reads_windows_separators).
        assert shown_local("/home/u/a\\b") != "/home/u/a\\b"


class TestEachTool:
    @pytest.mark.parametrize("name", HOSTILE)
    def test_a_camera_name_falls_back_to_its_id(self, name: str) -> None:
        assert local_name(name, 7, "-20261201T220000Z.mp4") == "camera-7-20261201T220000Z.mp4"
        assert image_name(name, 7, "20261201T220000Z") == "camera-7-20261201T220000Z.jpg"

    @pytest.mark.parametrize("name", ["Tom & Jerry (1999)", "Gate; side"])
    def test_a_camera_name_a_shell_reads_only_unquoted_is_kept(self, name: str) -> None:
        assert local_name(name, 7, ".mp4") == f"{name}.mp4"

    @pytest.mark.parametrize("name", HOSTILE)
    def test_a_photo_name_is_cleaned(self, name: str) -> None:
        for size in ("original", "m"):
            saved = _dest_name({"id": 5, "filename": f"{name}.jpg"}, size, set())
            assert shell_problem(saved) is None, saved

    def test_a_photo_name_keeps_the_rest(self) -> None:
        item = {"id": 5, "filename": "it's $(id).jpg"}
        assert _dest_name(item, "original", set()) == "it_s _(id).jpg"
        assert _dest_name(item, "m", set()) == "it_s _(id)_m.jpg"

    @respx.mock
    @pytest.mark.parametrize(
        ("nas_name", "saved"),
        [
            ("$(id) it's.txt", "_(id) it_s.txt"),
            ("-rf.txt", "_rf.txt"),
            ("%P% !h.txt", "_P_ _h.txt"),
        ],
    )
    async def test_a_nas_file_name_is_cleaned_and_the_reply_says_so(
        self, mock_client: DsmClient, tmp_path: Path, nas_name: str, saved: str
    ) -> None:
        respx.get(f"{BASE_URL}/webapi/entry.cgi").respond(
            content=b"x", headers={"content-type": "application/octet-stream"}
        )
        result = await download_file(
            mock_client, path=f"/video/{nas_name}", dest_folder=str(tmp_path)
        )
        assert sorted(p.name for p in tmp_path.iterdir()) == [saved]
        assert "Saved with _ in place of characters in the NAS name" in result, result
        assert nas_name not in result.split("\n", 2)[1], result

    @respx.mock
    async def test_a_plain_nas_name_gets_no_note(
        self, mock_client: DsmClient, tmp_path: Path
    ) -> None:
        respx.get(f"{BASE_URL}/webapi/entry.cgi").respond(
            content=b"x", headers={"content-type": "application/octet-stream"}
        )
        result = await download_file(
            mock_client, path="/video/Tom & Jerry (1999).mkv", dest_folder=str(tmp_path)
        )
        assert [p.name for p in tmp_path.iterdir()] == ["Tom & Jerry (1999).mkv"]
        assert "Saved with _" not in result

    @pytest.mark.parametrize("filename", ["$(id).txt", "it's.txt", "-rf", "a%b.txt"])
    async def test_the_callers_own_filename_is_refused(
        self, mock_client: DsmClient, tmp_path: Path, filename: str
    ) -> None:
        with pytest.raises(ToolError) as exc:
            await download_file(
                mock_client, path="/video/a.txt", dest_folder=str(tmp_path), filename=filename
            )
        err = json.loads(str(exc.value))["error"]
        assert err["code"] == "invalid_parameter"
        assert err["param"] == "filename"
        assert shell_problem(filename) in err["message"], err["message"]
        assert err["suggestion"].startswith("Pass a filename without $"), err["suggestion"]
        assert not list(tmp_path.iterdir())

    async def test_a_separator_keeps_its_own_advice(
        self, mock_client: DsmClient, tmp_path: Path
    ) -> None:
        with pytest.raises(ToolError) as exc:
            await download_file(
                mock_client, path="/video/a.txt", dest_folder=str(tmp_path), filename="a/$b"
            )
        err = json.loads(str(exc.value))["error"]
        assert "path separator" in err["message"]
        assert err["suggestion"].startswith("Pass a plain file name"), err["suggestion"]


# Every place a downloaded file's local path is built from a name: the function and the
# expression that names it. A new one fails until it's listed here and covered above.
WRITE_SITES = {
    ("modules/filestation/transfer.py", "download_file", "effective_name"),
    ("modules/photos/transfer.py", "download_photos", "name"),
    ("modules/surveillance/export.py", "download_recording", "local_name"),
    ("modules/surveillance/cameras.py", "get_camera_image", "image_name"),
}
# Temporary files beside a destination already named above: the server's own names.
TEMP_FILES = {
    ("core/fs.py", "atomic_write_text"),  # <name>.tmp
    ("core/client.py", "_download_binary"),  # .mcp-synology-<random>.part
}


def _named(node: ast.expr) -> str:
    if isinstance(node, ast.Call):
        return _named(node.func)
    if isinstance(node, ast.Attribute):
        return node.attr
    return node.id if isinstance(node, ast.Name) else ast.dump(node)


def test_every_local_write_names_through_the_helper() -> None:
    """A path joined onto a local folder (``local_dir / x``) or renamed (``.with_name(x)``) is
    a local file a tool writes: each is one of `WRITE_SITES`. It sees only those two forms,
    with the folder under one of the names below, and matches the name joined, not whether it
    went through the helper: a write built another way (``os.path.join``, ``with_stem``,
    ``Path(folder) / x``) is held by the behavior tests above."""
    found: set[tuple[str, str, str]] = set()
    for file in SRC.rglob("*.py"):
        rel = file.relative_to(SRC).as_posix()
        tree = ast.parse(file.read_text("utf-8"))
        for func in ast.walk(tree):
            if not isinstance(func, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            for node in ast.walk(func):
                if (
                    isinstance(node, ast.BinOp)
                    and isinstance(node.op, ast.Div)
                    and _named(node.left) in ("local_dir", "dest_dir", "local_folder")
                ):
                    found.add((rel, func.name, _named(node.right)))
                elif (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "with_name"
                    and node.args
                    and (rel, func.name) not in TEMP_FILES
                ):
                    found.add((rel, func.name, _named(node.args[0])))
    assert found == WRITE_SITES


class TestPhotosRows:
    """A download row shows the saved local name: one holding a character a shell reads
    outside quotes is quoted, as `shown_local` quotes a path (pre-QA r1)."""

    def test_a_shell_character_is_quoted(self) -> None:
        from mcp_synology.modules.photos.transfer import _saved_row_name

        assert _saved_row_name("a;touch x;b.jpg") == "'a;touch x;b.jpg'"
        assert _saved_row_name("Tom & Jerry.jpg") == "'Tom & Jerry.jpg'"
        assert _saved_row_name("beach.jpg") == "beach.jpg"


def test_the_instructions_say_how_to_quote_in_each_shell() -> None:
    text = (SRC / "instructions" / "local.md").read_text("utf-8")
    assert "single quotes,\nwriting each ' in it as '\\''" in text
    assert "PowerShell, single quotes with each ' doubled" in text
    assert "in Windows cmd, double quotes" in text
