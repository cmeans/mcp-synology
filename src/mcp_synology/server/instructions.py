"""The instructions clients get: the built-in text, each module's section and the notices."""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING

from mcp_synology.core.config import _shown_path
from mcp_synology.core.display import shown_local
from mcp_synology.core.formatting import path_list
from mcp_synology.server.registry import _MODULE_REGISTRY, _writes_registered

if TYPE_CHECKING:
    from collections.abc import Mapping

    from pydantic import BaseModel

    from mcp_synology.core.config import AppConfig
    from mcp_synology.server.registry import _ModulePlan


def _load_instruction(name: str) -> str:
    """Load an instruction file from the instructions directory."""
    path = Path(__file__).parent.parent / "instructions" / name
    return path.read_text(encoding="utf-8").strip()


_BASE_INSTRUCTIONS = _load_instruction("server.md")

# Sent only with the module they describe (#169): File Station's sections, and the local
# machine's details when a tool reads or writes local files. A module's WRITE-tool guidance
# is sent only when those tools are registered (#318).
_MODULE_INSTRUCTIONS = {"filestation": _load_instruction("filestation.md")}

_MODULE_WRITE_INSTRUCTIONS = {"filestation": _load_instruction("filestation-write.md")}

_LOCAL_MACHINE_INSTRUCTIONS = _load_instruction("local.md")

# A comment that fills its whole line (allowing indentation) goes with its line break;
# anywhere else only the comment goes, so the text around it keeps its line breaks.
# The whole-line alternative must not cross a "-->": with DOTALL a lazy ".*?" would
# otherwise run on past a comment that has text after it, to a later "-->", and
# delete the instruction text between them (QA round 1, #164).
_HTML_COMMENT = re.compile(
    r"^[ \t]*<!--(?:(?!-->).)*-->[ \t]*\n|<!--.*?-->", re.DOTALL | re.MULTILINE
)

_TEMPLATE_VAR = re.compile(r"\{([a-z_]+)\}")


def _fill_template(text: str, template_vars: Mapping[str, str | None]) -> str:
    """Replace the documented ``{name}`` template variables and nothing else.

    ``str.format_map`` read every brace as a field, so a custom instruction such as
    ``Use JSON like {"a": 1}`` raised ``KeyError`` and ``serve`` failed to start. Any
    other brace, including an unknown ``{name}``, is left as written.
    """

    def fill(m: re.Match[str]) -> str:
        name = m.group(1)
        # str() as format_map did: a value typed Optional (instance_id) reads "None", not "".
        return str(template_vars[name]) if name in template_vars else m.group(0)

    return _TEMPLATE_VAR.sub(fill, text)


def _strip_html_comments(text: str) -> str:
    """Remove ``<!-- ... -->`` blocks from instruction text.

    A comment on a line of its own is removed with that line; elsewhere only the comment
    is removed, so it never joins the lines around it.

    Comments are notes for whoever edits the file. Stripping happens before the template
    variables are filled in (``_fill_template``), so a comment's ``{placeholders}`` are
    never filled in and sent to the model. An unclosed ``<!--`` is left as written (#163).
    """
    return _HTML_COMMENT.sub("", text)


def _withheld_tools_notice(config: AppConfig, plan: _ModulePlan) -> str:
    """Say which tools this connection doesn't register, and how to enable them.

    A read-only connection hides its WRITE tools, so a model (or a directory's
    scorer) couldn't tell they exist and might say the server can't move or
    delete files. Registration itself is unchanged.
    """
    lines: list[str] = []
    for mod_name, module, mod_config, allowed in plan:
        withheld = [t.name for t in module.MODULE_INFO.tools if t.name not in allowed]
        if withheld:
            lines.append(
                f"- {mod_name} is {mod_config.permission}-only here. Withheld: "
                f"{', '.join(withheld)}. To enable them, the user sets "
                f"`permission: write` for {mod_name} in the mcp-synology config."
            )
    enabled = {name for name, _, _, _ in plan}
    for mod_name in sorted(set(_MODULE_REGISTRY) - enabled):
        count = len(_MODULE_REGISTRY[mod_name].MODULE_INFO.tools)
        if mod_name in config.modules:
            # Listed but `enabled: false`: adding it again wouldn't help.
            fix = f"set `enabled: true` for `{mod_name}`"
        else:
            fix = f"add `{mod_name}` under `modules:`"
        needs = " (it needs a DSM administrator account)" if mod_name == "storage" else ""
        lines.append(
            f"- The {mod_name} module ({count} tools) is not enabled. The user can "
            f"{fix} in the mcp-synology config{needs}."
        )
    if not lines:
        return ""
    return (
        "\n\nPERMISSIONS:\n"
        "Some mcp-synology tools aren't available on this connection. If the user "
        "asks for one, say it exists but isn't enabled, and how to enable it; don't "
        "say the server can't do it.\n" + "\n".join(lines)
    )


def _local_paths_notice(
    config: AppConfig, plan: _ModulePlan, settings: dict[str, BaseModel | None]
) -> str:
    """Name the local folders each module's tools may use (allowed_local_paths, #257)."""
    from mcp_synology.core.local_paths import allowed_local_roots
    from mcp_synology.modules.downloadstation import DownloadStationSettings
    from mcp_synology.modules.filestation import FileStationSettings
    from mcp_synology.modules.photos import PhotosSettings
    from mcp_synology.modules.surveillance import SurveillanceSettings

    def folders(heading: str, roots: list[Path]) -> str:
        # As replies write a local path (#697), one a line when there are two or more (#693).
        return path_list(heading, [shown_local(r) for r in roots])

    def only_use(tools: tuple[str, ...], allowed: set[str], verb: str = "use") -> str:
        # Name only the registered tools: no upload tool at permission: read (#318).
        names = [t for t in tools if t in allowed]
        return " and ".join(names) + (f" only {verb}" if len(names) > 1 else f" only {verb}s")

    lines: list[str] = []
    for mod_name, _module, _mod_config, allowed in plan:
        given = settings.get(mod_name)
        if mod_name == "filestation" and {"upload_file", "download_file"} & set(allowed):
            fs = given if isinstance(given, FileStationSettings) else FileStationSettings()
            default_dir = fs.default_download_dir
            roots = allowed_local_roots(
                fs.allowed_local_paths,
                str(Path(default_dir).expanduser()) if default_dir else None,
                shared_paths=config.allowed_local_paths,
                module="filestation",
            )
            lines.append(
                folders(
                    f"{only_use(('upload_file', 'download_file'), allowed)} local paths inside "
                    "these folders (or below them)",
                    roots,
                )
            )
        elif mod_name == "downloadstation" and "create_download" in allowed:
            ds = given if isinstance(given, DownloadStationSettings) else DownloadStationSettings()
            roots = allowed_local_roots(
                ds.allowed_local_paths,
                shared_paths=config.allowed_local_paths,
                module="downloadstation",
            )
            lines.append(
                folders(
                    "create_download's torrent_file_path only reads .torrent and .nzb files "
                    "inside these folders (or below them)",
                    roots,
                )
            )
        elif mod_name == "photos" and {"upload_photos", "download_photos"} & set(allowed):
            ph = given if isinstance(given, PhotosSettings) else PhotosSettings()
            roots = allowed_local_roots(
                ph.allowed_local_paths,
                shared_paths=config.allowed_local_paths,
                module="photos",
            )
            lines.append(
                folders(
                    f"{only_use(('upload_photos', 'download_photos'), allowed)} local paths "
                    "inside these folders (or below them)",
                    roots,
                )
            )
        elif mod_name == "surveillance" and {"get_camera_image", "download_recording"} & set(
            allowed
        ):
            sv = given if isinstance(given, SurveillanceSettings) else SurveillanceSettings()
            roots = allowed_local_roots(
                sv.allowed_local_paths,
                shared_paths=config.allowed_local_paths,
                module="surveillance",
            )
            savers = only_use(("get_camera_image", "download_recording"), allowed, "save")
            lines.append(folders(f"{savers} inside these folders (or below them)", roots))
    if not lines:
        return ""
    return (
        "\n\nLOCAL PATHS:\n"
        + "\n".join(lines)
        + "\nAnything else is refused; the user can add folders with allowed_local_paths, "
        "at the top level of the config for every module or in a module's settings "
        "(without a top-level list, a module's list replaces the Downloads default)."
    )


_PHOTOS_NOTICE = """

SYNOLOGY PHOTOS:
Photos keeps its own library: the personal space (space=personal, the default) and Shared
Space (space=shared). Photos tools take the ids that list_photos and
list_photo_collections return; for files outside Photos, File Station's tools take paths,
when that module is enabled. Taken times are the photo's own local clock time (the
camera's, or the NAS's for a file without EXIF): don't convert them. A name or folder a
reply shows in quotes is quoted to show its exact characters: pass what's inside the quotes,
each escape standing for the one character it names. A name's quotes use JSON's escapes
(\\", \\u200b; a \\udb80\\udc00 pair is one character), a folder's ('...', or "..." when it holds
a ') Python's (\\', \\xa0, \\U000f0000). A name the NAS's text needed escaped (\\n) shows
doubled inside quotes (\\\\n); decoded, it gives that escape back to pass. A folder like that
can't be given by path: pass its ID."""

# Only when the Photos WRITE tools are registered (#318).
_PHOTOS_WRITE_NOTICE = """
delete_photos, delete_photo_folders, delete_photo_albums and merge_people can't be undone
from Photos: name what will go and confirm with the user first. A long copy, move or delete
hands off with a photos:<id> handle; follow up with photo_task."""

# Only when the Download Station WRITE tools are registered (#708): create_download and
# edit_download quote a destination folder or a .torrent file's name through `shown()`, and
# File Station's PATH FORMAT speaks of its own /share/... paths, so it's sent beside it too.
_DOWNLOADSTATION_NOTICE = """

DOWNLOAD STATION:
A folder or file name a reply shows in quotes ('video/a b ') is quoted to show its exact
characters: pass what's inside the quotes. In one written with escapes (\\t, \\u200b, \\\\),
each escape stands for the one character it names."""

_STORAGE_NOTICE = """

STORAGE:
The storage tools read Storage Manager, which answers only a DSM administrator account; with
any other account each one returns permission_denied. For any question about disks, RAID or
free space, start with get_storage_overview."""

_SURVEILLANCE_NOTICE = """

SURVEILLANCE STATION:
Cameras are named by their id (list_cameras). Recordings and logs can be long: filter by camera
and time. Recording times ending in UTC are exact; log times are the NAS's own clock. Camera
images and recorded video are written to this machine's allowed local folders, never shown in
the reply."""


def _surveillance_notice(plan: _ModulePlan) -> str:
    """How Surveillance Station's tools name cameras and times, when it's enabled (#238)."""
    return _SURVEILLANCE_NOTICE if any(name == "surveillance" for name, *_ in plan) else ""


def _downloadstation_notice(plan: _ModulePlan) -> str:
    """What a quoted folder or file name in a Download Station reply means, when its WRITE
    tools, the ones that quote, are registered (#708)."""
    for name, module, _, allowed in plan:
        if name == "downloadstation" and _writes_registered(module, allowed):
            return _DOWNLOADSTATION_NOTICE
    return ""


def _storage_notice(plan: _ModulePlan) -> str:
    """The storage module's administrator requirement, when it's enabled (#49)."""
    return _STORAGE_NOTICE if any(name == "storage" for name, *_ in plan) else ""


def _photos_notice(plan: _ModulePlan) -> str:
    """How to use the Photos tools, when the module is enabled (#258).

    The paragraph about deletes and handed-off tasks only when the WRITE tools are (#318).
    """
    for name, module, _, allowed in plan:
        if name == "photos":
            writes = _writes_registered(module, allowed)
            return _PHOTOS_NOTICE + (_PHOTOS_WRITE_NOTICE if writes else "")
    return ""


def _read_instructions_file(config: AppConfig) -> tuple[str | None, str | None]:
    """The instructions file's text, or why it can't be used (never its bytes)."""
    if not config.instructions_file:
        return None, None
    path = Path(config.instructions_file)
    try:
        path = path.expanduser()
        # A named pipe would hang the server here, and a device could read forever.
        if path.exists() and not path.is_file():
            reason = "it isn't a regular file"
        else:
            return path.read_text(encoding="utf-8"), None
    except UnicodeDecodeError:
        reason = "it isn't valid UTF-8"
    except OSError as e:
        reason = e.strerror or type(e).__name__
    except (RuntimeError, ValueError):  # an unknown ~user; a path this locale can't encode
        # As written: made absolute, `~nosuchuser/x` names a folder nobody asked for.
        return (
            None,
            f"instructions_file {config.instructions_file!r} can't be read (the path isn't "
            "usable): using the built-in text.",
        )
    return (
        None,
        f"instructions_file {_shown_path(path)!r} can't be read ({reason}): using the built-in "
        "text.",
    )
