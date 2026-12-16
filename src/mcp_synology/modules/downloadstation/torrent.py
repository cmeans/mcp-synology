"""Creating a download from a .torrent or .nzb file on this machine."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from pathlib import Path

    from mcp_synology.core.client import DsmClient


async def create_with_file(
    client: DsmClient, path: Path, *, destination: str | None = None
) -> dict[str, Any]:
    """A task from a .torrent or .nzb file: ``SYNO.DownloadStation2.Task`` ``create``, a
    multipart POST. ``data`` is ``{"task_id": [...], "list_id": [...]}``.

    The v1 ``SYNO.DownloadStation.Task`` multipart path returns DSM 101 on DSM 7.2.2 in every
    layout and version tried (#123), so there is no v1 fallback. DS2 is a JSON-format API:
    string fields are JSON-encoded, the file part is named ``torrent`` (referenced by
    ``file=["torrent"]``) and goes last.
    """
    api = "SYNO.DownloadStation2.Task"
    # Raises ApiNotFoundError (102 absent / 104 no v2) — no fallback exists.
    version = client.apis.negotiate_version(api, min_version=2, max_version=2)
    fields = {
        "type": json.dumps("file"),
        "file": json.dumps(["torrent"]),
        "create_list": "false",
        "size": str(path.stat().st_size),
    }
    if destination is not None:
        fields["destination"] = json.dumps(destination)
    return await client.upload_multipart(
        api,
        "create",
        version,
        fields,
        file_path=path,
        filename=path.name,
        file_field="torrent",
        content_type="application/x-bittorrent",
        creates=True,
    )
