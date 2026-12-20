"""Parameter types and texts that several of Surveillance Station's tools share."""

from mcp_synology.modules.params import DATE_IS_UTC, NO_ZONE_MEANS_UTC, WholeId

# A camera ID: the shared numeric ID type (`modules/params.py`), as Photos' PhotoId: pydantic
# alone would read `camera_id: true` as camera 1 (pre-QA r1 on PR B).
CameraId = WholeId

CAMERA_ID = "The camera's ID, as list_cameras shows it."
CAMERA_IDS = "Cameras to include, by ID from list_cameras. Omitted or empty: every camera."
UTC_START = (
    "Beginning of the time range, ISO 8601; a date alone means that day's start, UTC "
    f"({DATE_IS_UTC}). {NO_ZONE_MEANS_UTC}"
)
UTC_END = (
    f"End of the time range, ISO 8601; a date alone means that day's last second, UTC "
    f"({DATE_IS_UTC}). "
    f"{NO_ZONE_MEANS_UTC}"
)
