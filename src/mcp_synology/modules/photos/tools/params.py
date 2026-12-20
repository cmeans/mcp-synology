"""Parameter types and texts that several of Photos' tools share."""

from mcp_synology.modules.params import ZONE_REQUIRED, NumberIsText, WholeId

# A Photos ID: the shared numeric ID type (`modules/params.py`).
PhotoId = WholeId
# A name (an album's, a person's or a tag's), never an ID: a number is that name.
Name = NumberIsText
TagName = Name


# Parameter descriptions used by several tools (#247).
SPACE = "`personal` (default) or `shared` (Shared Space). IDs belong to one space."
ITEM_IDS = "Item IDs from list_photos, at most 1,000 per call."
# Albums and people: an ID or a name, each in its own parameter (#614: a tester sent an ID as
# text, which matched the album with that name; #616: a name of digits matched the album with
# that ID). tests/core/test_server.py TestIdParameters checks no Photos parameter takes both.
ALBUM_ID = "Album ID (list_photo_collections type=album)."
ALBUM_NAME = "Or the album's name, case ignored; not with album_id."
PERSON_ID = "Person ID (list_photo_collections type=person)."
PERSON_NAME = "Or the person's name, case ignored; not with person_id."
# Folders: an ID or a path, each in its own parameter too (#617: the digits `2024`, meant as
# the folder /2024, were folder ID 2024).
FOLDER_ID = "Folder ID (list_photo_collections type=folder)."
FOLDER_PATH = "Or the folder's path, such as `/Trips/2024`; not with folder_id."
FolderPath = NumberIsText
# A link's or request's expiry (#997): a date-time with no zone is refused (`parse_expires`), and
# a date ends at UTC midnight, not the user's.
EXPIRES = (
    "`never`, a date-time with a zone, or `YYYY-MM-DD` (the end of that day UTC, not of the "
    f"user's day: for that, pass a date-time). {ZONE_REQUIRED}"
)
OFFSET = "Entries to skip, for the next page."
