"""Surveillance Station's section of the server instructions: how its tools name cameras and
times (#238)."""

from __future__ import annotations

TEXT = """\
SURVEILLANCE STATION:
Cameras are named by their id (list_cameras). Recordings and logs can be long: filter by camera
and time. Recording times ending in UTC are exact; log times are the NAS's own clock. Camera
images and recorded video are written to this machine's allowed local folders, never shown in
the reply."""


def section(*, writes: bool) -> str:
    return TEXT
