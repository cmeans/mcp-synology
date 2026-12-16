"""Synology Photos' section of the server instructions (#258)."""

from __future__ import annotations

TEXT = """\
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

# Only when the WRITE tools are registered (#318).
WRITE = """\
delete_photos, delete_photo_folders, delete_photo_albums and merge_people can't be undone
from Photos: name what will go and confirm with the user first. A long copy, move or delete
hands off with a photos:<id> handle; follow up with photo_task."""


def section(*, writes: bool) -> str:
    return f"{TEXT}\n{WRITE}" if writes else TEXT
