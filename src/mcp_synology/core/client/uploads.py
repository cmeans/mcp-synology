"""File uploads, as multipart POSTs."""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Any, BinaryIO

if TYPE_CHECKING:
    from pathlib import Path

import httpx

from mcp_synology.core.client.calls import mark_transfer_error
from mcp_synology.core.client.replies import (
    _check_status,
    _may_have_applied,
    _read_json,
    _undecodable,
)
from mcp_synology.core.client.transport import (
    _SESSION_ERROR_CODES,
    Transport,
    _guarded_post,
    _log_safe,
)
from mcp_synology.core.errors import (
    DsmHttpError,
    DsmReplyError,
    error_detail,
    error_from_code,
    errors_for_log,
)

logger = logging.getLogger(__name__)


class Uploads(Transport):
    """Uploading a file."""

    async def upload(
        self,
        dest_folder: str,
        file_path: Path,
        filename: str,
        *,
        overwrite: bool = False,
        create_parents: bool = True,
        version: int | None = None,
        timeout: float = 300.0,
    ) -> dict[str, Any]:
        """Upload a file to the NAS via SYNO.FileStation.Upload (POST multipart).

        Returns the parsed data dict from the JSON response envelope.
        """
        api = "SYNO.FileStation.Upload"
        if api not in self._api_cache:
            from mcp_synology.core.errors import ApiNotFoundError

            raise ApiNotFoundError(
                f"API '{api}' not found. Call query_api_info() first.",
                code=102,
            )
        # Pin to v2 — v3 uses JSON request format that is incompatible with
        # our multipart POST. Same issue as CopyMove/Delete.
        resolved_version = (
            version if version is not None else min(self._api_cache[api].max_version, 2)
        )
        fields: dict[str, str] = {
            "path": dest_folder,
            "create_parents": str(create_parents).lower(),
        }
        # Only send overwrite=true. DSM reads overwrite=false as "skip": it answers success
        # with data.blSkip=true and leaves the existing file alone. With the parameter
        # omitted it fails with 414 (file exists) instead (#195, DSM 7.1 and 7.2.2).
        if overwrite:
            fields["overwrite"] = "true"
        return await self.upload_multipart(
            api,
            "upload",
            resolved_version,
            fields,
            file_path=file_path,
            filename=filename,
            timeout=timeout,
        )

    async def upload_multipart(
        self,
        api: str,
        method: str,
        version: int,
        fields: dict[str, str],
        *,
        file_path: Path,
        filename: str,
        file_field: str = "file",
        content_type: str = "application/octet-stream",
        timeout: float = 300.0,
        _is_retry: bool = False,
    ) -> dict[str, Any]:
        """Upload a file as a multipart POST: File Station's Upload, Photos' Upload.Item.

        ``fields`` are sent as form fields, already encoded as the API expects them
        (JSON-format APIs need JSON-encoded strings); ``api``/``method``/``version`` go
        with them. The file part comes last, named ``file_field``.

        The file is opened (or re-opened on retry) within this method so the
        stream is always fresh.

        Returns the parsed data dict from the JSON response envelope.
        """
        http = self._get_http_once()  # never reused (#222)

        if api not in self._api_cache:
            from mcp_synology.core.errors import ApiNotFoundError

            raise ApiNotFoundError(
                f"API '{api}' not found. Call query_api_info() first.",
                code=102,
            )

        url = f"{self._base_url}/webapi/{self._api_cache[api].path}"
        form_data: dict[str, str] = {"api": api, "version": str(version), "method": method}
        form_data.update(fields)
        # The session goes as the id cookie (#176); the Upload API doesn't read
        # _sid from multipart form data.

        log_data = _log_safe(form_data)
        retry_tag = " (retry)" if _is_retry else ""
        logger.debug(
            "DSM POST%s: %s/%s v%d — %s, file=%s",
            retry_tag,
            api,
            method,
            version,
            log_data,
            filename,
        )

        def _open_file() -> BinaryIO:
            return open(file_path, "rb")  # noqa: SIM115

        fh = _open_file()
        sent_sid, headers = self._session()
        try:
            resp = await http.post(
                url,
                headers=headers,
                data=form_data,
                files={file_field: (filename, fh, content_type)},
                timeout=self._transfer_timeouts(timeout),
            )
        except httpx.TransportError as e:
            mark_transfer_error(e, f"{api}/{method}", timeout)
            raise
        except httpx.DecodingError as e:
            # The upload was sent and answered: DSM may have stored it.
            raise _undecodable(f"{api}/{method}", e, may_have_applied=True) from e
        finally:
            fh.close()

        try:
            _check_status(resp, f"{api}/{method}")
            body = _read_json(resp, f"{api}/{method}")
        except (DsmHttpError, DsmReplyError) as e:
            # The upload was sent: DSM may have stored it before a proxy's error (#452).
            _may_have_applied(e)
            raise

        if body.get("success"):
            logger.debug("DSM response: %s/%s — success", api, method)
            data: dict[str, Any] = body.get("data", {})
            return data

        error = body.get("error", {})
        code = error.get("code", 0)
        logger.debug(
            "DSM response: %s/%s — error code %d%s",
            api,
            method,
            code,
            error_detail(error.get("errors")) + errors_for_log(error.get("errors")),
        )

        # Re-auth on session errors (file must be re-opened on retry)
        if code in _SESSION_ERROR_CODES and not _is_retry and self._re_auth_callback:
            logger.info("Session error %d on %s/%s, attempting re-auth.", code, api, method)
            await self._re_authenticate(code, api, sent_sid)
            return await self.upload_multipart(
                api,
                method,
                version,
                fields,
                file_path=file_path,
                filename=filename,
                file_field=file_field,
                content_type=content_type,
                timeout=timeout,
                _is_retry=True,
            )

        raise error_from_code(code, api, error.get("errors"))

    async def create_download_task_with_file(
        self,
        file_path: Path,
        filename: str,
        *,
        destination: str | None = None,
        timeout: float = 300.0,
        _is_retry: bool = False,
    ) -> dict[str, Any]:
        """Create a Download Station task by uploading a .torrent or .nzb file.

        Multipart POST against ``SYNO.DownloadStation2.Task.create`` v2. The
        v1 ``SYNO.DownloadStation.Task`` multipart path returns DSM 101 on DSM
        7.2.2 in every layout and version tried (#123), so there is no v1
        fallback. DS2 is a JSON-format API: string fields are JSON-encoded,
        the file part is named ``torrent`` (referenced by ``file=["torrent"]``)
        and goes last. Same re-auth-on-session-error retry and session
        cookie as ``upload()``. Returns the ``data`` dict
        (``{"task_id": [...], "list_id": [...]}``).
        """
        api = "SYNO.DownloadStation2.Task"
        http = self._get_http_once()  # never reused (#222)

        # Raises ApiNotFoundError (102 absent / 104 no v2) — no fallback exists.
        resolved_version = self.negotiate_version(api, min_version=2, max_version=2)
        url = f"{self._base_url}/webapi/{self._api_cache[api].path}"

        form_data: dict[str, str] = {
            "api": api,
            "version": str(resolved_version),
            "method": "create",
            "type": json.dumps("file"),
            "file": json.dumps(["torrent"]),
            "create_list": "false",
            "size": str(file_path.stat().st_size),
        }
        if destination is not None:
            form_data["destination"] = json.dumps(destination)

        # The session goes as the id cookie (#176), as for the File Station Upload API.

        log_data = _log_safe(form_data)
        retry_tag = " (retry)" if _is_retry else ""
        logger.debug(
            "DSM POST%s: %s/create v%d — %s, file=%s",
            retry_tag,
            api,
            resolved_version,
            log_data,
            filename,
        )

        def _open_file() -> BinaryIO:
            return open(file_path, "rb")  # noqa: SIM115

        fh = _open_file()
        sent_sid, headers = self._session()
        try:
            resp = await _guarded_post(
                f"{api}/create",
                lambda: http.post(
                    url,
                    headers=headers,
                    data=form_data,
                    files={"torrent": (filename, fh, "application/x-bittorrent")},
                    timeout=self._transfer_timeouts(timeout),
                ),
            )
        finally:
            fh.close()

        body = _read_json(resp, f"{api}/create", may_have_applied=True)

        if body.get("success"):
            logger.debug("DSM response: %s/create — success", api)
            data: dict[str, Any] = body.get("data", {})
            return data

        code = body.get("error", {}).get("code", 0)
        logger.debug("DSM response: %s/create — error code %d", api, code)

        # Re-auth on session errors (file must be re-opened on retry)
        if code in _SESSION_ERROR_CODES and not _is_retry and self._re_auth_callback:
            logger.info("Session error %d on %s/create, attempting re-auth.", code, api)
            await self._re_authenticate(code, api, sent_sid)
            return await self.create_download_task_with_file(
                file_path,
                filename,
                destination=destination,
                timeout=timeout,
                _is_retry=True,
            )

        raise error_from_code(code, api)
