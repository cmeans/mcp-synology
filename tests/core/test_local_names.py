"""Local file names built from NAS text can't break out of a quoted shell word
(core/local_names): the helper, `shown_local`'s quoting, each tool that saves a file, and a
guard that every local write site is one of them."""

from __future__ import annotations

import ast
import json
import shlex
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx
import pytest
import respx
from mcp.server.mcpserver.exceptions import ToolError

from mcp_synology.core.display import shown_local
from mcp_synology.core.local_names import (
    SAVED_WITH_REPLACEMENT,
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
            "it holds '$', which can run or expand even inside quotes in a shell command"
        )
        # A quote isn't run: it ends the quoting (pre-QA r5).
        assert shell_problem("a’b") == (
            "it holds '’', which can end a quoted word in a shell command"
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
    def test_a_camera_name_is_cleaned(self, name: str) -> None:
        saved = local_name(name, 7, "-20261201T220000Z.mp4")
        # A `"` is one Windows refuses in a name: that falls back as before (spec).
        kept = "camera-7" if '"' in name else shell_safe_name(name)
        assert saved == f"{kept}-20261201T220000Z.mp4", saved
        assert shell_problem(saved) is None
        assert image_name(name, 7, "Z") == f"{kept}-Z.jpg"

    def test_a_camera_name_keeps_the_rest(self) -> None:
        assert image_name("Kid's Room", 3, "Z") == "Kid_s Room-Z.jpg"
        assert image_name("Mom’s Car", 3, "Z") == "Mom_s Car-Z.jpg"
        assert image_name("50% Hall!", 3, "Z") == "50_ Hall_-Z.jpg"

    def test_a_name_matching_another_cameras_falls_back(self) -> None:
        """Cleaned, a name can match another camera's (case ignored, as Windows and macOS
        compare file names): it falls back to its ID, so a file names one camera."""
        cams = [
            {"id": 3, "newName": "Kid's Room"},
            {"id": 4, "newName": "kid_s room"},
            {"id": 5, "newName": "Garage"},
        ]
        assert image_name("Kid's Room", 3, "Z", cams) == "camera-3-Z.jpg"
        assert image_name("kid_s room", 4, "Z", cams) == "camera-4-Z.jpg"
        assert image_name("Garage", 5, "Z", cams) == "Garage-Z.jpg"
        # Its own row isn't another camera, an id sent as text included.
        assert image_name("Garage", 5, "Z", [{"id": "5", "newName": "Garage"}]) == "Garage-Z.jpg"
        # A camera whose name falls back anyway matches nothing.
        assert image_name("A", 1, "Z", [{"id": 2, "newName": "a:b"}]) == "A-Z.jpg"
        # A row without an id is no camera to clash with (pre-QA r3).
        assert image_name("A", 1, "Z", [{"newName": "A"}]) == "A-Z.jpg"

    def test_unicode_forms_count_as_one_name(self) -> None:
        """macOS compares file names ignoring NFC vs NFD (pre-QA r3)."""
        nfc, nfd = "Café", "Café"
        cams = [{"id": 1, "newName": nfc}, {"id": 2, "newName": nfd}]
        assert image_name(nfc, 1, "Z", cams) == "camera-1-Z.jpg"
        assert image_name(nfd, 2, "Z", cams) == "camera-2-Z.jpg"

    @pytest.mark.parametrize("name", ["camera-3", "Camera-3", "camera-03"])
    def test_a_name_written_like_a_fallback_falls_back(self, name: str) -> None:
        """`camera-3` is camera 3's fallback file: a camera named that way falls back to its own
        id, so the two can't share a file (pre-QA r3)."""
        assert image_name(name, 5, "Z") == "camera-5-Z.jpg"
        assert image_name("camera-3 porch", 5, "Z") == "camera-3 porch-Z.jpg"

    @pytest.mark.parametrize(
        "name", ["Gate pwd=1", "Gate api$key=abc123", "Gate api'key=abc", "Gate pass!word=x"]
    )
    def test_a_credential_item_still_falls_back(self, name: str) -> None:
        """Checked before and after cleaning: `api$key=` becomes `api_key=` (pre-QA r4)."""
        assert image_name(name, 7, "Z") == "camera-7-Z.jpg"

    @pytest.mark.parametrize("cam_id", [None, "", "x", True, [1], "\u0663"])
    def test_a_row_with_no_usable_id_is_no_camera(self, cam_id: object) -> None:
        assert image_name("A", 1, "Z", [{"id": cam_id, "newName": "A"}]) == "A-Z.jpg"

    def test_names_compare_as_photos_do(self) -> None:
        """One key for both (core/local_names.file_name_key), the canonical caseless match:
        a Greek pair NFC-then-casefold kept apart is one name (pre-QA r4)."""
        from mcp_synology.core.local_names import file_name_key

        a, b = "CamΪ́", "Camΐ"
        assert file_name_key(a) == file_name_key(b)
        cams = [{"id": 1, "newName": a}, {"id": 2, "newName": b}]
        assert image_name(a, 1, "Z", cams) == "camera-1-Z.jpg"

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
    @pytest.mark.parametrize(
        ("nas_name", "filename", "there", "may_be_another"),
        [
            # A cleaned name meeting another NAS file's copy, and the other way round: only
            # "_" is added, so a name holding it may be either (QA r1 on #854, pre-QA r7).
            ("a$b.txt", None, "a_b.txt", True),
            ("a_b.txt", None, "a_b.txt", True),
            ("-rf.txt", None, "_rf.txt", True),
            # A name without "_" can't be a cleaned one; a name the caller chose is theirs.
            ("ab.txt", None, "ab.txt", False),
            ("a$b.txt", "x_y.txt", "x_y.txt", False),
        ],
    )
    async def test_a_file_at_a_name_holding_an_underscore_may_be_anothers(
        self,
        mock_client: DsmClient,
        tmp_path: Path,
        nas_name: str,
        filename: str | None,
        there: str,
        may_be_another: bool,
    ) -> None:
        respx.get(f"{BASE_URL}/webapi/entry.cgi").respond(
            content=b"new", headers={"content-type": "application/octet-stream"}
        )
        (tmp_path / there).write_bytes(b"other")
        with pytest.raises(ToolError) as exc:
            await download_file(
                mock_client, path=f"/video/{nas_name}", dest_folder=str(tmp_path), filename=filename
            )
        err = json.loads(str(exc.value))["error"]
        assert err["code"] == "already_exists"
        assert (err["param"], err["value"]) == ("filename", there)  # #189
        if may_be_another:
            assert err["message"] == (
                "Download failed: Local file already exists, and it may be another NAS "
                f"file's copy ({SAVED_WITH_REPLACEMENT}): {tmp_path / there}"
            ), err["message"]
            assert err["suggestion"] == (
                "Pass filename to save it under another name; use overwrite=true only if the "
                "file there is this file's earlier download."
            )
        else:
            assert (
                err["message"] == f"Download failed: Local file already exists: {tmp_path / there}"
            )
            assert err["suggestion"] == "Use overwrite=true to replace the existing file."
        assert (tmp_path / there).read_bytes() == b"other"

    @respx.mock
    async def test_a_link_there_gets_the_plain_refusal(
        self, mock_client: DsmClient, tmp_path: Path
    ) -> None:
        """A download never writes a link, so one there was no NAS file's (pre-QA r8)."""
        respx.get(f"{BASE_URL}/webapi/entry.cgi").respond(
            content=b"new", headers={"content-type": "application/octet-stream"}
        )
        (tmp_path / "a_b.txt").symlink_to(tmp_path / "nowhere")
        with pytest.raises(ToolError) as exc:
            await download_file(mock_client, path="/video/a$b.txt", dest_folder=str(tmp_path))
        err = json.loads(str(exc.value))["error"]
        assert (
            err["message"] == f"Download failed: Local file already exists: {tmp_path / 'a_b.txt'}"
        )

    @respx.mock
    async def test_a_file_that_appears_meanwhile_isnt_an_earlier_download(
        self, mock_client: DsmClient, tmp_path: Path
    ) -> None:
        """The race path's advice doesn't offer an earlier download (pre-QA r7)."""
        dest = tmp_path / "a_b.txt"

        async def body() -> Any:
            yield b"first "
            dest.write_bytes(b"CREATED MEANWHILE")
            yield b"second"

        respx.get(f"{BASE_URL}/webapi/entry.cgi").mock(
            side_effect=[
                httpx.Response(200, json={"success": True, "data": {"files": []}}),
                httpx.Response(
                    200, headers={"content-type": "application/octet-stream"}, content=body()
                ),
            ]
        )
        with pytest.raises(ToolError) as exc:
            await download_file(mock_client, path="/video/a$b.txt", dest_folder=str(tmp_path))
        err = json.loads(str(exc.value))["error"]
        assert err["message"].endswith(" (it was created while the download was in progress)")
        assert "may be another NAS file's copy" in err["message"]
        assert err["suggestion"] == (
            "Pass filename to save it under another name: something else wrote that file "
            "during the download."
        )
        assert dest.read_bytes() == b"CREATED MEANWHILE"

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
    ("core/client/downloads.py", "_download_binary"),  # .mcp-synology-<random>.part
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


def test_every_camera_file_name_is_checked_against_the_list() -> None:
    """Each call naming a camera's local file passes Camera List (``cams``), so a cleaned name
    matching another camera's falls back: a call without it would skip that check."""
    calls = []
    for file in (SRC / "modules" / "surveillance").rglob("*.py"):
        for node in ast.walk(ast.parse(file.read_text("utf-8"))):
            if isinstance(node, ast.Call) and _named(node.func) in ("local_name", "image_name"):
                last = node.args[3] if len(node.args) == 4 else None
                calls.append((file.name, node.lineno, isinstance(last, ast.Name) and last.id))
    # image_name passes its own cams on to local_name; every call gives the list as `cams`,
    # which the tools take from resolve_cameras_and_list or _recording_camera (pre-QA r3).
    assert {f for f, _, _ in calls} == {"cameras.py", "export.py"}
    assert all(arg == "cams" for _, _, arg in calls), calls
    for name in ("cameras.py", "export.py"):
        text = (SRC / "modules" / "surveillance" / name).read_text("utf-8")
        assert ", cams = await " in text, name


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
    flat = " ".join(text.split())
    assert "single quotes, writing each ' in it as the four characters '\\''" in flat
    # PowerShell ends a single-quoted string at any of these (pre-QA r2).
    assert "each single quote mark in it (' \u2018 \u2019 \u201a \u201b) doubled" in flat
    # With -Path, PowerShell reads [ ] as wildcards: Remove-Item took a sibling file (QA r1).
    assert "passed as -LiteralPath (with -Path, [ ] * ? are wildcards)" in flat
    assert "in Windows cmd, double quotes (a % in the path still expands)" in flat


# A user's own folder may hold anything its OS allows: the instructions' quoting rule has to
# hold with it, since the NAS part of the path follows (pre-QA r1 and r2).
FOLDERS = ["dl", "Chris's dl", 'a"b', "$HOME", "`x`", "100%", "wow!", "a'\"b", "x'", "'lead"]


@pytest.mark.skipif(not Path("/bin/sh").exists(), reason="needs a POSIX shell")
@pytest.mark.parametrize("folder", FOLDERS)
def test_the_posix_rule_runs_nothing(tmp_path: Path, folder: str) -> None:
    """Each path as `shown_local` writes it, taken from inside its quotes as LOCAL MACHINE
    says, then single-quoted with each ' written '\\'': /bin/sh prints it and runs nothing."""
    import ast
    import subprocess

    marker = tmp_path / "RAN"
    for name in [*HOSTILE, f"x;touch {marker};#", f"x$(touch {marker})", "a&b (1)"]:
        path = f"{tmp_path}/{folder}/{shell_safe_name(name)}"
        text = shown_local(path)
        passed = ast.literal_eval(text) if text[:1] in "'\"" else text
        assert passed == path, text
        quoted = "'" + passed.replace("'", "'\\''") + "'"
        out = subprocess.run(
            ["/bin/sh", "-c", f"printf %s {quoted}"], capture_output=True, text=True, check=True
        ).stdout
        assert out == path
        assert not marker.exists(), (folder, name)
