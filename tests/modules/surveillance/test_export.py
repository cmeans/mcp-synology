"""download_recording (#812) against the real NAS's captures and the spec's time limits."""

from __future__ import annotations

import errno
import logging
import os
from typing import TYPE_CHECKING, Any

import anyio
import httpx
import pytest

from mcp_synology.core.client import DsmClient
from mcp_synology.core.client.calls import CallTrace, trace_calls
from mcp_synology.core.client.transport import _too_long
from mcp_synology.core.errors import (
    AuthenticationError,
    DsmHttpError,
)
from mcp_synology.core.formatting import DOWNLOADED_CONTENTS_ARE_DATA, format_size
from mcp_synology.modules.surveillance import cutoff, export, helpers
from mcp_synology.modules.surveillance.export import download_recording, mp4_end
from tests.modules.surveillance.dsm import (
    SS,
    Replay,
    captured,
    err,
    flat,
    ok,
    run,
    run_error,
)

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

REC = f"{SS}.Recording"
# A stretch of camera 4 (Camera 2) inside its captured recording 128768.
START, END = "2026-12-01T22:00:00", "2026-12-01T22:01:00"
T_START, T_END = 1796162400, 1796162460
# Recording 128768's row: camera 4, 107 s (captured).
ROW_ID, ROW_START, ROW_STOP = 128768, 1796185250, 1796185357


def box(kind: bytes, body: bytes) -> bytes:
    return (8 + len(body)).to_bytes(4, "big") + kind + body


def mp4(mdat: int = 100) -> bytes:
    """ftyp, wide, mdat and moov, as the captured exports lay them out."""
    return (
        box(b"ftyp", b"isom\x00\x00\x02\x00isomiso2avc1mp41")
        + box(b"wide", b"")
        + box(b"mdat", b"\x01" * mdat)
        + box(b"moov", box(b"mvhd", b"\x00" * 100))
    )


def padded(body: bytes, to: int = 4096) -> bytes:
    """The export's padding: zeros to a whole block, a few non-zero bytes near its end."""
    tail = to - len(body)
    return body + b"\x00" * (tail - 16) + b"\x07" * 8 + b"\x00" * 8


def video(content: bytes, kind: str = "video/mp4") -> httpx.Response:
    return httpx.Response(200, content=content, headers={"Content-Type": kind})


def export_ok(
    content: bytes | None = None, progress: list[int] | None = None, ext: str = "mp4"
) -> Callable[[Replay], None]:
    """RangeExport gives dlid 7; progress reads return ``progress`` in turn (100 by
    default); the fetch sends ``content``."""
    reads = list(progress or [100])

    def progress_reply(_: dict[str, str]) -> dict[str, Any]:
        value = reads.pop(0) if len(reads) > 1 else reads[0]
        return ok({"progress": value, "fileExt": ext if value == 100 else ""})

    def setup(replay: Replay) -> None:
        replay.answer({"api": REC, "method": "RangeExport"}, ok({"dlid": 7}))
        replay.answer({"api": REC, "method": "GetRangeExportProgress"}, progress_reply)
        replay.answer(
            {"api": REC, "method": "OnRangeExportDone"},
            video(padded(mp4()) if content is None else content),
        )

    return setup


def by_camera(**kwargs: Any) -> dict[str, Any]:
    return {"camera_id": 4, "start": START, "end": END, **kwargs}


@pytest.fixture(autouse=True)
def _fast(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(export, "POLL_INTERVAL", 0.0)


class TestSaves:
    async def test_a_stretch_of_a_camera_is_saved_trimmed(self, tmp_path: Path) -> None:
        text, replay = await run(
            download_recording, setup=export_ok(), allowed_roots=[tmp_path], **by_camera()
        )
        (saved,) = tmp_path.iterdir()
        assert saved.name == "Camera 2-20261201T220000Z-20261201T220100Z.mp4"
        assert saved.read_bytes() == mp4()  # the padding is dropped
        assert flat(text).startswith(
            "Saved camera 4 (Camera 2) from 2026-12-01 22:00:00 UTC to 2026-12-01 22:01:00 "
            "UTC (1m 0s asked for; the file holds what was recorded in that stretch), as "
            f"{saved} ("
        )
        assert text.endswith(DOWNLOADED_CONTENTS_ARE_DATA)
        (start,) = replay.calls("Recording", "RangeExport")
        assert start == {
            "api": REC,
            "version": "6",
            "method": "RangeExport",
            "camId": "4",
            "fromTime": str(T_START),
            "toTime": str(T_END),
            "fileName": '"mcp-export"',  # JSON-quoted (#121)
        }
        (fetch,) = replay.calls("Recording", "OnRangeExportDone")
        assert fetch["dlid"] == "7" and fetch["version"] == "6"
        assert fetch["fileName"] == '"mcp-export"'

    async def test_progress_is_read_until_100(self, tmp_path: Path) -> None:
        _, replay = await run(
            download_recording,
            setup=export_ok(progress=[0, 57, 100]),
            allowed_roots=[tmp_path],
            **by_camera(),
        )
        assert len(replay.calls("Recording", "GetRangeExportProgress")) == 3

    async def test_a_body_that_isnt_an_mp4_is_saved_as_it_came(self, tmp_path: Path) -> None:
        body = padded(box(b"mdat", b"\x01" * 50))  # no ftyp first
        text, _ = await run(
            download_recording, setup=export_ok(body), allowed_roots=[tmp_path], **by_camera()
        )
        (saved,) = tmp_path.iterdir()
        assert saved.read_bytes() == body
        assert "Saved as Surveillance Station sent it" in text

    async def test_a_zip_answer_is_saved_as_a_zip(self, tmp_path: Path) -> None:
        body = b"PK\x03\x04" + b"\x00" * 60
        text, _ = await run(
            download_recording,
            setup=export_ok(body, ext="zip"),
            allowed_roots=[tmp_path],
            **by_camera(),
        )
        (saved,) = tmp_path.iterdir()
        assert saved.suffix == ".zip" and saved.read_bytes() == body
        assert "mixes resolutions or codecs" in text

    async def test_a_recording_by_id(self, tmp_path: Path) -> None:
        def setup(replay: Replay) -> None:
            listing = captured("admin", f'{REC}.List.v5:{{"limit": 5, "offset": 0}}')
            replay.answer({"api": REC, "method": "List", "offset": "0"}, listing)
            export_ok()(replay)

        text, replay = await run(
            download_recording, setup=setup, recording_id=ROW_ID, allowed_roots=[tmp_path]
        )
        (start,) = replay.calls("Recording", "RangeExport")
        assert (start["camId"], start["fromTime"], start["toTime"]) == (
            "4",
            str(ROW_START),
            str(ROW_STOP),
        )
        assert "(1m 47s asked for;" in flat(text)
        (page,) = replay.calls("Recording", "List")
        assert (page["offset"], page["limit"], page["version"]) == ("0", "500", "5")

    async def test_overwrite_replaces_and_says_so(self, tmp_path: Path) -> None:
        name = tmp_path / "Camera 2-20261201T220000Z-20261201T220100Z.mp4"
        name.write_bytes(b"old")
        text, _ = await run(
            download_recording,
            setup=export_ok(),
            allowed_roots=[tmp_path],
            **by_camera(overwrite=True),
        )
        assert name.read_bytes() == mp4()
        assert "It replaced the file that was there." in text


class TestRefusedUpFront:
    @pytest.mark.parametrize(
        ("kwargs", "words"),
        [
            ({}, "give recording_id (from list_recordings) or camera_id"),
            ({"recording_id": 1, "camera_id": 4}, "not both"),
            ({"camera_id": 4, "start": START}, "end is required"),
            ({"camera_id": 4}, "start and end are required"),
            ({"camera_id": 4, "start": END, "end": START}, "end must be after start"),
            ({"camera_id": 4, "start": START, "end": START}, "end must be after start"),
        ],
    )
    async def test_arguments(self, tmp_path: Path, kwargs: dict[str, Any], words: str) -> None:
        error, replay = await run_error(download_recording, allowed_roots=[tmp_path], **kwargs)
        assert error["code"] == "invalid_parameter" and words in error["message"]
        assert error["retryable"] is False
        assert replay.seen == []

    async def test_a_stretch_over_the_limit_gets_one_that_fits(self, tmp_path: Path) -> None:
        error, replay = await run_error(
            download_recording,
            allowed_roots=[tmp_path],
            camera_id=4,
            start=START,
            end="2026-12-01T22:10:00",
            max_seconds=300,
        )
        assert "the stretch is 10m 0s, longer than the 5m 0s (300 s)" in error["message"]
        assert "start=2026-12-01 22:00:00 UTC, end=2026-12-01 22:05:00 UTC" in error["suggestion"]
        assert replay.seen == []

    async def test_an_existing_file_is_refused_before_the_export(self, tmp_path: Path) -> None:
        (tmp_path / "Camera 2-20261201T220000Z-20261201T220100Z.mp4").write_bytes(b"old")
        error, replay = await run_error(
            download_recording, setup=export_ok(), allowed_roots=[tmp_path], **by_camera()
        )
        assert error["code"] == "already_exists" and error["retryable"] is False
        assert "overwrite=true" in error["suggestion"]
        assert replay.calls("Recording", "RangeExport") == []

    async def test_an_unknown_camera_is_never_sent(self, tmp_path: Path) -> None:
        """Surveillance Station answers an unknown camera 550, as an empty range."""
        error, replay = await run_error(
            download_recording, allowed_roots=[tmp_path], **by_camera(camera_id=99)
        )
        assert error["code"] == "not_found" and "no camera with id 99" in error["message"]
        assert replay.calls("Recording", "RangeExport") == []


def recordings(*rows: dict[str, Any], total: int | None = None) -> Callable[[Replay], None]:
    def setup(replay: Replay) -> None:
        def page(query: dict[str, str]) -> dict[str, Any]:
            offset = int(query["offset"])
            chunk = list(rows[offset : offset + int(query["limit"])])
            return ok({"events": chunk, "total": len(rows) if total is None else total})

        replay.answer({"api": REC, "method": "List"}, page)

    return setup


def row(rid: int, start: int = ROW_START, stop: int = ROW_START + 1800) -> dict[str, Any]:
    return {"id": rid, "cameraId": 4, "startTime": start, "stopTime": stop}


class TestRecordingLookup:
    async def test_a_lower_id_means_its_gone(self, tmp_path: Path) -> None:
        error, replay = await run_error(
            download_recording,
            setup=recordings(row(20), row(10)),
            recording_id=15,
            allowed_roots=[tmp_path],
        )
        assert error["code"] == "not_found" and "no recording 15" in error["message"]
        assert len(replay.calls("Recording", "List")) == 1

    async def test_the_end_of_the_list_means_its_gone(self, tmp_path: Path) -> None:
        error, _ = await run_error(
            download_recording,
            setup=recordings(row(20)),
            recording_id=5,
            allowed_roots=[tmp_path],
        )
        assert error["code"] == "not_found"

    async def test_four_pages_at_most(self, tmp_path: Path) -> None:
        rows = [row(100_000 - i) for i in range(2001)]
        error, replay = await run_error(
            download_recording, setup=recordings(*rows), recording_id=1, allowed_roots=[tmp_path]
        )
        assert error["code"] == "invalid_parameter"
        assert "older than the newest 2,000 recordings" in error["message"]
        assert "camera_id with start and end" in error["suggestion"]
        assert len(replay.calls("Recording", "List")) == 4

    async def test_an_id_alone_too_long_gets_its_first_stretch(self, tmp_path: Path) -> None:
        error, replay = await run_error(
            download_recording,
            setup=recordings(row(20)),
            recording_id=20,
            allowed_roots=[tmp_path],
        )
        assert "the stretch is 30m 0s" in error["message"]
        a, b = export.utc(ROW_START), export.utc(ROW_START + 300)
        assert f"start={a}, end={b}" in error["suggestion"]
        assert replay.calls("Recording", "RangeExport") == []

    async def test_end_alone_gets_the_limit_before_it(self, tmp_path: Path) -> None:
        end = ROW_START + 1000
        error, _ = await run_error(
            download_recording,
            setup=recordings(row(20)),
            recording_id=20,
            end=export.utc(end),
            allowed_roots=[tmp_path],
        )
        assert f"start={export.utc(end - 300)}, end={export.utc(end)}" in error["suggestion"]

    async def test_a_time_outside_the_recording(self, tmp_path: Path) -> None:
        error, _ = await run_error(
            download_recording,
            setup=recordings(row(20)),
            recording_id=20,
            start=export.utc(ROW_START - 10),
            allowed_roots=[tmp_path],
        )
        assert error["param"] == "start" and "outside the recording" in error["message"]

    async def test_start_inside_fills_in_the_end(self, tmp_path: Path) -> None:
        def setup(replay: Replay) -> None:
            recordings(row(20, stop=ROW_START + 100))(replay)
            export_ok()(replay)

        _, replay = await run(
            download_recording,
            setup=setup,
            recording_id=20,
            start=export.utc(ROW_START + 40),
            allowed_roots=[tmp_path],
        )
        (start,) = replay.calls("Recording", "RangeExport")
        assert (start["fromTime"], start["toTime"]) == (
            str(ROW_START + 40),
            str(ROW_START + 100),
        )


class TestExportErrors:
    async def test_550_on_a_known_camera_is_an_empty_range(self, tmp_path: Path) -> None:
        def setup(replay: Replay) -> None:
            replay.answer({"api": REC, "method": "RangeExport"}, err(550))

        error, _ = await run_error(
            download_recording, setup=setup, allowed_roots=[tmp_path], **by_camera()
        )
        assert error["code"] == "not_found"
        assert (
            "camera 4 (Camera 2) has no recording from 2026-12-01 22:00:00 UTC"
            in (error["message"])
        )
        assert "list_recordings" in error["suggestion"]

    async def test_a_proxy_error_on_the_start_may_have_started_one(self, tmp_path: Path) -> None:
        def setup(replay: Replay) -> None:
            replay.answer({"api": REC, "method": "RangeExport"}, 502)

        error, replay = await run_error(
            download_recording, setup=setup, allowed_roots=[tmp_path], **by_camera()
        )
        assert error["code"] == "unavailable" and error["retryable"] is True
        assert "it may have started an export" in error["message"]
        assert "Nothing was saved" in error["message"]
        assert replay.calls("Recording", "GetRangeExportProgress") == []

    async def test_a_start_that_never_reached_the_nas_is_raised(self, tmp_path: Path) -> None:
        """Never sent: the server reports it, retryable (spec, Time limits)."""

        def setup(replay: Replay) -> None:
            def refuse(_: dict[str, str]) -> Any:
                raise httpx.ConnectError("refused")

            replay.answer({"api": REC, "method": "RangeExport"}, refuse)

        with pytest.raises(httpx.ConnectError):
            await run(download_recording, setup=setup, allowed_roots=[tmp_path], **by_camera())

    async def test_an_answer_with_no_dlid(self, tmp_path: Path) -> None:
        def setup(replay: Replay) -> None:
            replay.answer({"api": REC, "method": "RangeExport"}, ok({}))

        error, _ = await run_error(
            download_recording, setup=setup, allowed_roots=[tmp_path], **by_camera()
        )
        assert error["retryable"] is True and "no export ID" in error["message"]

    async def test_a_failed_export(self, tmp_path: Path) -> None:
        error, _ = await run_error(
            download_recording,
            setup=export_ok(progress=[0, -1]),
            allowed_roots=[tmp_path],
            **by_camera(),
        )
        # Retryable where the advice offers one more try (0.13.0rc4 live test, step 15k:
        # every tester read false beside "one more try is reasonable" as a contradiction).
        assert error["retryable"] is True
        assert "the export failed on the NAS" in error["message"]
        # #894: what a new call does, not a bare "Try again".
        assert error["suggestion"] == (
            "A new call starts a new export on the NAS; one more try is reasonable. If that "
            "fails too, the recording may be damaged: list_recordings and Surveillance Station "
            "show it."
        )
        assert list(tmp_path.iterdir()) == []

    async def test_a_progress_error_is_retryable(self, tmp_path: Path) -> None:
        def setup(replay: Replay) -> None:
            export_ok()(replay)
            replay.answer({"api": REC, "method": "GetRangeExportProgress"}, err(400))

        error, _ = await run_error(
            download_recording, setup=setup, allowed_roots=[tmp_path], **by_camera()
        )
        assert error["retryable"] is True
        assert "a progress read got DSM error 400" in error["message"]
        assert "clears an unfinished export itself" in error["message"]

    @pytest.mark.parametrize("status", [401, 403, 404, 414, 500, 502])
    @pytest.mark.parametrize(
        "method", ["RangeExport", "GetRangeExportProgress", "OnRangeExportDone"]
    )
    async def test_an_http_status_after_the_start_keeps_the_clients_verdict(
        self, tmp_path: Path, method: str, status: int
    ) -> None:
        """pre-QA r3: a 4xx (a proxy's refusal) answers the same way again, so it isn't
        retryable and offers no new try (docs/error-codes.md: a 4xx is retryable=false); a
        5xx is, with the new-call advice."""

        def setup(replay: Replay) -> None:
            if method != "RangeExport":
                export_ok()(replay)
            replay.answer({"api": REC, "method": method}, status)

        error, _ = await run_error(
            download_recording, setup=setup, allowed_roots=[tmp_path], **by_camera()
        )
        assert f"HTTP {status}" in error["message"], error
        retryable = status >= 500
        assert error["retryable"] is retryable, error
        assert ("one more try" in error["suggestion"]) is retryable, error
        if status == 414:
            assert "check its URL length limit" in error["suggestion"], error
        if retryable:  # the same advice on all three requests (pre-QA r4)
            assert error["suggestion"] == (
                "A new call starts a new export on the NAS; one more try is reasonable once "
                "the NAS answers."
            ), error
        assert list(tmp_path.iterdir()) == []

    async def test_a_fetch_error_saves_nothing(self, tmp_path: Path) -> None:
        def setup(replay: Replay) -> None:
            export_ok()(replay)
            replay.answer({"api": REC, "method": "OnRangeExportDone"}, 502)

        error, _ = await run_error(
            download_recording, setup=setup, allowed_roots=[tmp_path], **by_camera()
        )
        assert error["retryable"] is True and "fetching the file" in error["message"]
        assert list(tmp_path.iterdir()) == []

    @pytest.mark.parametrize(
        ("exc", "said"),
        [
            (
                httpx.RemoteProtocolError("peer closed connection"),
                "fetching the file failed: the connection dropped or the reply wasn't valid "
                "HTTP (RemoteProtocolError)",
            ),
            (httpx.ReadTimeout("slow"), "fetching the file got no answer (ReadTimeout)"),
        ],
    )
    async def test_a_lost_fetch_says_what_happened(
        self, tmp_path: Path, exc: Exception, said: str
    ) -> None:
        """#902 (v26 live test): a connection dropped mid-file isn't no answer."""

        def setup(replay: Replay) -> None:
            export_ok()(replay)
            replay.answer({"api": REC, "method": "OnRangeExportDone"}, raising(exc))

        error, _ = await run_error(
            download_recording, setup=setup, allowed_roots=[tmp_path], **by_camera()
        )
        assert said in error["message"] and error["retryable"] is True
        assert list(tmp_path.iterdir()) == []

    async def test_an_empty_body_isnt_a_recording(self, tmp_path: Path) -> None:
        error, _ = await run_error(
            download_recording, setup=export_ok(b""), allowed_roots=[tmp_path], **by_camera()
        )
        assert error["retryable"] is True
        assert list(tmp_path.iterdir()) == []

    @pytest.mark.parametrize(
        ("errno_", "code"), [(errno.ENOSPC, "disk_full"), (errno.EACCES, "filesystem_error")]
    )
    async def test_a_local_write_error(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, errno_: int, code: str
    ) -> None:
        async def fail(*_: object, **__: object) -> int:
            raise OSError(errno_, os.strerror(errno_))

        monkeypatch.setattr(DsmClient, "download_binary", fail)
        error, _ = await run_error(
            download_recording, setup=export_ok(), allowed_roots=[tmp_path], **by_camera()
        )
        assert error["code"] == code and error["retryable"] is False


def raising(exc: Exception) -> Callable[[dict[str, str]], Any]:
    def answer(_: dict[str, str]) -> Any:
        raise exc

    return answer


class TestMoreErrors:
    async def test_105_on_the_start_names_the_profile(self, tmp_path: Path) -> None:
        def setup(replay: Replay) -> None:
            replay.answer({"api": REC, "method": "RangeExport"}, err(105))

        error, _ = await run_error(
            download_recording,
            persona="spectator",
            setup=setup,
            allowed_roots=[tmp_path],
            **by_camera(),
        )
        assert error["code"] == "permission_denied"
        assert "privilege profile doesn't allow it" in error["message"]

    async def test_another_dsm_code_on_the_start_is_its_own(self, tmp_path: Path) -> None:
        """A DSM code is an answer: the export wasn't started."""

        def setup(replay: Replay) -> None:
            replay.answer({"api": REC, "method": "RangeExport"}, err(401))

        error, _ = await run_error(
            download_recording, setup=setup, allowed_roots=[tmp_path], **by_camera()
        )
        assert "(DSM error 401)" in error["message"]
        assert "may have started" not in error["message"]

    @pytest.mark.parametrize(
        ("exc", "code"),
        [
            (httpx.ReadTimeout("slow"), "timeout"),
            (httpx.RemoteProtocolError("dropped"), "unavailable"),
        ],
    )
    async def test_no_answer_to_the_start(self, tmp_path: Path, exc: Exception, code: str) -> None:
        def setup(replay: Replay) -> None:
            replay.answer({"api": REC, "method": "RangeExport"}, raising(exc))

        error, _ = await run_error(
            download_recording, setup=setup, allowed_roots=[tmp_path], **by_camera()
        )
        assert error["code"] == code and error["retryable"] is True
        assert f"({type(exc).__name__})" in error["message"]
        assert "may have started an export" in error["message"]

    async def test_no_answer_to_a_progress_read(self, tmp_path: Path) -> None:
        def setup(replay: Replay) -> None:
            export_ok()(replay)
            replay.answer(
                {"api": REC, "method": "GetRangeExportProgress"},
                raising(httpx.ReadError("gone")),
            )

        error, _ = await run_error(
            download_recording, setup=setup, allowed_roots=[tmp_path], **by_camera()
        )
        assert error["code"] == "unavailable" and error["retryable"] is True
        assert "a progress read got no answer (ReadError)" in error["message"]

    async def test_a_dropped_connection_is_said_as_one(self, tmp_path: Path) -> None:
        """#902 (v26 live test): a RemoteProtocolError is a dropped connection or a broken
        reply (pre-QA r1: h11 raises it for both), not no answer."""

        def setup(replay: Replay) -> None:
            export_ok()(replay)
            replay.answer(
                {"api": REC, "method": "GetRangeExportProgress"},
                raising(httpx.RemoteProtocolError("peer closed connection")),
            )

        error, _ = await run_error(
            download_recording, setup=setup, allowed_roots=[tmp_path], **by_camera()
        )
        assert error["retryable"] is True
        assert (
            "a progress read failed: the connection dropped or the reply wasn't valid HTTP "
            "(RemoteProtocolError)" in error["message"]
        )
        assert "no answer" not in error["message"]

    async def test_a_progress_answer_with_no_progress(self, tmp_path: Path) -> None:
        def setup(replay: Replay) -> None:
            export_ok()(replay)
            replay.answer({"api": REC, "method": "GetRangeExportProgress"}, ok({"progress": "x"}))

        error, _ = await run_error(
            download_recording, setup=setup, allowed_roots=[tmp_path], **by_camera()
        )
        assert error["retryable"] is True and "no progress" in error["message"]

    async def test_no_answer_while_fetching(self, tmp_path: Path) -> None:
        def setup(replay: Replay) -> None:
            export_ok()(replay)
            replay.answer(
                {"api": REC, "method": "OnRangeExportDone"}, raising(httpx.ReadTimeout("slow"))
            )

        error, _ = await run_error(
            download_recording, setup=setup, allowed_roots=[tmp_path], **by_camera()
        )
        assert error["code"] == "timeout" and error["retryable"] is True
        assert list(tmp_path.iterdir()) == []

    async def test_a_file_appearing_during_the_save(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def appeared(*_: object, **__: object) -> int:
            raise FileExistsError

        monkeypatch.setattr(DsmClient, "download_binary", appeared)
        error, _ = await run_error(
            download_recording, setup=export_ok(), allowed_roots=[tmp_path], **by_camera()
        )
        assert error["code"] == "already_exists" and "Ask the user" in error["suggestion"]
        assert "overwrite=true" not in error["suggestion"]

    async def test_a_row_with_the_camera_as_digits(self, tmp_path: Path) -> None:
        def setup(replay: Replay) -> None:
            recordings({**row(20, stop=ROW_START + 60), "cameraId": "4"})(replay)
            export_ok()(replay)

        _, replay = await run(
            download_recording, setup=setup, recording_id=20, allowed_roots=[tmp_path]
        )
        assert replay.calls("Recording", "RangeExport")[0]["camId"] == "4"

    @pytest.mark.parametrize(
        ("change", "words"),
        [({"cameraId": None}, "names no camera"), ({"stopTime": "x"}, "no stopTime")],
    )
    async def test_a_row_this_tool_cant_read(
        self, tmp_path: Path, change: dict[str, Any], words: str
    ) -> None:
        error, replay = await run_error(
            download_recording,
            setup=recordings({**row(20, stop=ROW_START + 60), **change}),
            recording_id=20,
            allowed_roots=[tmp_path],
        )
        assert words in error["message"]
        assert replay.calls("Recording", "RangeExport") == []


class TestTimeLimits:
    @pytest.mark.timeout(10)  # without the deadline, the loop never ends (pre-QA r2)
    async def test_the_export_not_ready_in_time(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(export, "PROGRESS_DEADLINE", 0.2)
        monkeypatch.setattr(export, "POLL_INTERVAL", 0.05)
        error, _ = await run_error(
            download_recording,
            setup=export_ok(progress=[57]),
            allowed_roots=[tmp_path],
            **by_camera(),
        )
        assert error["code"] == "timeout" and error["retryable"] is False
        assert "(57% done)" in error["message"]
        assert "the checks before the export included" in error["message"]
        assert "start=2026-12-01 22:00:00 UTC, end=2026-12-01 22:00:30 UTC" in (error["suggestion"])

    async def test_checks_past_the_deadline_start_nothing(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(export, "PREPARE_DEADLINE", 0.0)
        error, replay = await run_error(
            download_recording, setup=export_ok(), allowed_roots=[tmp_path], **by_camera()
        )
        assert error["code"] == "timeout" and error["retryable"] is True
        assert "nothing was started" in error["message"]
        assert replay.calls("Recording", "RangeExport") == []

    async def test_a_start_cut_off_after_it_was_sent(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(cutoff, "REQUEST_CUTOFF", 0.05)
        real = helpers.raw_call

        async def slow(client: DsmClient, short: str, method: str, params: Any = None) -> Any:
            if method == "RangeExport":
                await anyio.sleep(5)
            return await real(client, short, method, params)

        monkeypatch.setattr(helpers, "raw_call", slow)
        error, _ = await run_error(
            download_recording, setup=export_ok(), allowed_roots=[tmp_path], **by_camera()
        )
        assert error["code"] == "timeout" and error["retryable"] is True
        assert "it may have started an export" in error["message"]

    async def test_a_start_cut_off_during_a_relogin_wasnt_sent(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A session error, then a re-login slower than the cut-off: the export was never
        started (CallTrace), so it's retryable."""
        monkeypatch.setattr(cutoff, "REQUEST_CUTOFF", 0.2)

        async def slow_login() -> None:
            await anyio.sleep(5)

        async def call(client: DsmClient, **kwargs: Any) -> str:
            client.set_re_auth_callback(slow_login)
            return await download_recording(client, **kwargs)

        def setup(replay: Replay) -> None:
            export_ok()(replay)
            replay.answer({"api": REC, "method": "RangeExport"}, err(119))

        error, _ = await run_error(call, setup=setup, allowed_roots=[tmp_path], **by_camera())
        assert error["code"] == "timeout" and error["retryable"] is True
        assert "the export wasn't started" in error["message"]

    async def test_a_resend_cut_off_after_a_relogin_may_have_started_one(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """pre-QA r1: a fast re-login, then the resent RangeExport hangs past the cut-off.
        DSM may have started an export; a read, so one more try is retryable
        (CallTrace.relogin is reset after the re-login)."""
        monkeypatch.setattr(cutoff, "REQUEST_CUTOFF", 0.2)
        sent: list[int] = []
        real = Replay.handler

        async def handler(self: Replay, request: httpx.Request) -> httpx.Response:
            if request.url.params.get("method") == "RangeExport":
                sent.append(1)
                if len(sent) > 1:
                    await anyio.sleep(5)
            return real(self, request)

        monkeypatch.setattr(Replay, "handler", handler)

        async def fast_login() -> None:
            return None

        async def call(client: DsmClient, **kwargs: Any) -> str:
            client.set_re_auth_callback(fast_login)
            return await download_recording(client, **kwargs)

        def setup(replay: Replay) -> None:
            export_ok()(replay)
            replay.answer({"api": REC, "method": "RangeExport"}, err(119))

        error, _ = await run_error(call, setup=setup, allowed_roots=[tmp_path], **by_camera())
        assert len(sent) == 2
        assert error["code"] == "timeout" and error["retryable"] is True
        assert "it may have started an export" in error["message"]

    async def test_a_progress_read_cut_off(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(cutoff, "REQUEST_CUTOFF", 0.05)
        real = helpers.raw_call

        async def slow(client: DsmClient, short: str, method: str, params: Any = None) -> Any:
            if method == "GetRangeExportProgress":
                await anyio.sleep(5)
            return await real(client, short, method, params)

        monkeypatch.setattr(helpers, "raw_call", slow)
        error, _ = await run_error(
            download_recording, setup=export_ok(), allowed_roots=[tmp_path], **by_camera()
        )
        assert error["code"] == "timeout" and error["retryable"] is True
        assert "didn't answer a progress read" in error["message"]


class TestMp4End:
    def _end(self, tmp_path: Path, data: bytes) -> int | None:
        path = tmp_path / "x.mp4"
        path.write_bytes(data)
        with path.open("rb") as f:
            return mp4_end(f, len(data))

    HEAD = box(b"ftyp", b"isom") + box(b"moov", b"")

    def test_stops_at_the_padding(self, tmp_path: Path) -> None:
        assert self._end(tmp_path, padded(mp4())) == len(mp4())

    def test_a_file_with_no_padding(self, tmp_path: Path) -> None:
        assert self._end(tmp_path, mp4()) == len(mp4())

    def test_no_ftyp_first(self, tmp_path: Path) -> None:
        assert self._end(tmp_path, box(b"moov", b"") + box(b"ftyp", b"")) is None

    def test_no_moov(self, tmp_path: Path) -> None:
        assert self._end(tmp_path, padded(box(b"ftyp", b"isom") + box(b"mdat", b"x"))) is None

    def test_a_largesize_box(self, tmp_path: Path) -> None:
        large = (1).to_bytes(4, "big") + b"mdat" + (16 + 5).to_bytes(8, "big") + b"\x01" * 5
        data = box(b"ftyp", b"isom") + large + box(b"moov", b"")
        assert self._end(tmp_path, data + b"\x00" * 64) == len(data)

    def test_a_box_past_the_end_isnt_trimmed(self, tmp_path: Path) -> None:
        """QA r1 on #842: moov first (faststart), then an mdat claiming more than the body
        holds: cutting there would drop the video, so nothing is trimmed."""
        data = self.HEAD + (1000).to_bytes(4, "big") + b"mdat" + b"\x01" * 10
        assert self._end(tmp_path, data) is None
        # Padded far enough, the box fits: the cut comes after all it claims.
        assert self._end(tmp_path, padded(data)) == len(self.HEAD) + 1000

    def test_a_type_that_isnt_printable_or_zero_isnt_trimmed(self, tmp_path: Path) -> None:
        assert self._end(tmp_path, self.HEAD + box(b"\x07\x07\x07\x07", b"x")) is None

    def test_data_after_eight_zero_bytes_isnt_trimmed(self, tmp_path: Path) -> None:
        """QA r1 on #842: zeros where the next header would be, then data before the body's
        last 512 bytes: not the padding."""
        data = self.HEAD + b"\x00" * 8 + b"\x01" * 1000
        assert self._end(tmp_path, data) is None

    def test_bytes_in_the_last_512_are_the_paddings(self, tmp_path: Path) -> None:
        """Spec, step 5: the padding's last 512 bytes may hold non-zero values."""
        data = self.HEAD + b"\x00" * 2000
        data = data[:-500] + b"\x05" * 400 + b"\x00" * 100
        assert self._end(tmp_path, data) == len(self.HEAD)

    def test_a_short_zero_tail(self, tmp_path: Path) -> None:
        assert self._end(tmp_path, self.HEAD + b"\x00" * 5) == len(self.HEAD)

    def test_a_short_tail_that_isnt_zero(self, tmp_path: Path) -> None:
        assert self._end(tmp_path, self.HEAD + b"\x00\x01\x00") is None

    def test_a_largesize_cut_short(self, tmp_path: Path) -> None:
        data = self.HEAD + (1).to_bytes(4, "big") + b"mdat" + b"\x00\x00"
        assert self._end(tmp_path, data) is None

    def test_a_size_0_box_runs_to_the_end(self, tmp_path: Path) -> None:
        """pre-QA r1: an mdat of size 0 after moov holds the video; nothing is trimmed."""
        data = self.HEAD + b"\x00" * 4 + b"mdat" + b"\x01" * 500
        assert self._end(tmp_path, data) == len(data)

    def test_a_size_0_moov_runs_to_the_end(self, tmp_path: Path) -> None:
        data = box(b"ftyp", b"isom") + b"\x00" * 4 + b"moov" + b"\x01" * 50
        assert self._end(tmp_path, data) == len(data)

    def test_a_size_0_box_before_moov(self, tmp_path: Path) -> None:
        data = box(b"ftyp", b"isom") + b"\x00" * 4 + b"mdat" + b"\x01" * 50
        assert self._end(tmp_path, data) is None

    def test_a_size_below_its_header(self, tmp_path: Path) -> None:
        assert self._end(tmp_path, self.HEAD + (4).to_bytes(4, "big") + b"free") is None

    def test_a_long_zero_run_is_read_in_pieces(self, tmp_path: Path) -> None:
        data = self.HEAD + b"\x00" * (3 << 20)
        assert self._end(tmp_path, data) == len(self.HEAD)
        late = bytearray(data)
        late[len(self.HEAD) + (2 << 20) + 5] = 1
        assert self._end(tmp_path, bytes(late)) is None


class TestPreQaRound1:
    async def test_a_failed_trim_keeps_the_file(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def fail(*_: object) -> None:
            raise PermissionError(13, "denied")

        monkeypatch.setattr(export.os, "ftruncate", fail)
        text, _ = await run(
            download_recording, setup=export_ok(), allowed_roots=[tmp_path], **by_camera()
        )
        (saved,) = tmp_path.iterdir()
        assert saved.read_bytes() == padded(mp4())
        assert "trimming its padding failed on this machine (PermissionError)" in text
        assert f"({format_size(4096)})" in text

    @pytest.mark.parametrize("rid", [0, -5])
    async def test_an_id_that_cant_exist(self, tmp_path: Path, rid: int) -> None:
        error, replay = await run_error(
            download_recording, recording_id=rid, allowed_roots=[tmp_path]
        )
        assert error["code"] == "not_found" and f"no recording {rid}" in error["message"]
        assert replay.calls("Recording", "List") == []

    @pytest.mark.parametrize("param", ["start", "end"])
    async def test_epoch_0_is_refused(self, tmp_path: Path, param: str) -> None:
        times = {"start": START, "end": END, param: "1970-01-01T00:00:00"}
        error, replay = await run_error(
            download_recording, camera_id=4, allowed_roots=[tmp_path], **times
        )
        assert error["param"] == param
        assert "must be after 1970-01-01 00:00:00 UTC" in error["message"]
        assert replay.seen == []

    async def test_a_lower_id_on_a_full_page_stops_there(self, tmp_path: Path) -> None:
        rows = [row(10_000 - 2 * i) for i in range(1200)]  # even IDs, newest first
        error, replay = await run_error(
            download_recording,
            setup=recordings(*rows),
            recording_id=9_801,  # absent, between two rows of the full first page
            allowed_roots=[tmp_path],
        )
        assert error["code"] == "not_found"
        assert len(replay.calls("Recording", "List")) == 1

    async def test_the_total_ends_the_list(self, tmp_path: Path) -> None:
        """A full page with DSM's total reached: no second page is read."""
        rows = [row(10_000 + i) for i in range(500)]  # ascending: no lower ID stops it
        error, replay = await run_error(
            download_recording,
            setup=recordings(*rows, total=500),
            recording_id=5,
            allowed_roots=[tmp_path],
        )
        assert error["code"] == "not_found"
        assert len(replay.calls("Recording", "List")) == 1

    async def test_an_id_sent_as_text(self, tmp_path: Path) -> None:
        def setup(replay: Replay) -> None:
            recordings({**row(20, stop=ROW_START + 60), "id": "20"})(replay)
            export_ok()(replay)

        _, replay = await run(
            download_recording, setup=setup, recording_id=20, allowed_roots=[tmp_path]
        )
        assert len(replay.calls("Recording", "RangeExport")) == 1

    async def test_a_start_alone_gets_the_limit_after_it(self, tmp_path: Path) -> None:
        error, _ = await run_error(
            download_recording,
            setup=recordings(row(20)),
            recording_id=20,
            start=export.utc(ROW_START + 1000),
            allowed_roots=[tmp_path],
        )
        a, b = export.utc(ROW_START + 1000), export.utc(ROW_START + 1300)
        assert f"start={a}, end={b}" in error["suggestion"]

    async def test_a_zip_name_already_there(self, tmp_path: Path) -> None:
        """The .zip name is checked again once the export says zip."""
        (tmp_path / "Camera 2-20261201T220000Z-20261201T220100Z.zip").write_bytes(b"old")
        error, replay = await run_error(
            download_recording,
            setup=export_ok(b"PK", ext="zip"),
            allowed_roots=[tmp_path],
            **by_camera(),
        )
        assert error["code"] == "already_exists" and error["retryable"] is False
        assert "overwrite=true" in error["suggestion"]
        assert replay.calls("Recording", "OnRangeExportDone") == []


class TestPreQaRound2:
    @pytest.mark.parametrize(
        ("login_error", "code", "why"),
        [
            (httpx.ReadTimeout("slow"), "timeout", "ReadTimeout"),
            (httpx.RemoteProtocolError("dropped"), "unavailable", "RemoteProtocolError"),
            (DsmHttpError("bad gateway", status=502), "unavailable", "HTTP 502"),
        ],
    )
    async def test_a_failed_relogin_started_nothing(
        self, tmp_path: Path, login_error: Exception, code: str, why: str
    ) -> None:
        """RangeExport answered 119 and the re-login failed: the export wasn't started."""

        async def failing_login() -> None:
            raise login_error

        async def call(client: DsmClient, **kwargs: Any) -> str:
            client.set_re_auth_callback(failing_login)
            return await download_recording(client, **kwargs)

        def setup(replay: Replay) -> None:
            export_ok()(replay)
            replay.answer({"api": REC, "method": "RangeExport"}, err(119))

        error, replay = await run_error(call, setup=setup, allowed_roots=[tmp_path], **by_camera())
        assert error["code"] == code and error["retryable"] is True
        assert (
            f"the session had expired, and logging in again failed ({why}); the export "
            "wasn't started." in error["message"]
        )
        assert len(replay.calls("Recording", "RangeExport")) == 1

    async def test_a_login_dsm_refused_is_its_own_error(self, tmp_path: Path) -> None:
        async def refused_login() -> None:
            raise AuthenticationError("bad password", code=400)

        async def call(client: DsmClient, **kwargs: Any) -> str:
            client.set_re_auth_callback(refused_login)
            return await download_recording(client, **kwargs)

        def setup(replay: Replay) -> None:
            export_ok()(replay)
            replay.answer({"api": REC, "method": "RangeExport"}, err(119))

        error, _ = await run_error(call, setup=setup, allowed_roots=[tmp_path], **by_camera())
        assert "(DSM error 400)" in error["message"]
        assert "may have started" not in error["message"]

    async def test_any_other_login_failure_is_raised_as_it_was(self, tmp_path: Path) -> None:
        async def broken_login() -> None:
            raise RuntimeError("bug")

        async def call(client: DsmClient, **kwargs: Any) -> str:
            client.set_re_auth_callback(broken_login)
            return await download_recording(client, **kwargs)

        def setup(replay: Replay) -> None:
            export_ok()(replay)
            replay.answer({"api": REC, "method": "RangeExport"}, err(119))

        with pytest.raises(RuntimeError, match="bug"):
            await run(call, setup=setup, allowed_roots=[tmp_path], **by_camera())

    async def test_a_stretch_of_exactly_the_limit(self, tmp_path: Path) -> None:
        _, replay = await run(
            download_recording,
            setup=export_ok(),
            allowed_roots=[tmp_path],
            **by_camera(max_seconds=60),
        )
        assert len(replay.calls("Recording", "RangeExport")) == 1

    async def test_an_end_at_the_recordings_stop(self, tmp_path: Path) -> None:
        def setup(replay: Replay) -> None:
            recordings(row(20, stop=ROW_START + 60))(replay)
            export_ok()(replay)

        _, replay = await run(
            download_recording,
            setup=setup,
            recording_id=20,
            end=export.utc(ROW_START + 60),
            allowed_roots=[tmp_path],
        )
        assert replay.calls("Recording", "RangeExport")[0]["toTime"] == str(ROW_START + 60)

    async def test_progress_over_100_is_done(self, tmp_path: Path) -> None:
        _, replay = await run(
            download_recording,
            setup=export_ok(progress=[101]),
            allowed_roots=[tmp_path],
            **by_camera(),
        )
        assert len(replay.calls("Recording", "OnRangeExportDone")) == 1

    @pytest.mark.timeout(10)
    async def test_a_1_s_stretch_not_ready_suggests_1_s(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(export, "PROGRESS_DEADLINE", 0.1)
        monkeypatch.setattr(export, "POLL_INTERVAL", 0.02)
        error, _ = await run_error(
            download_recording,
            setup=export_ok(progress=[3]),
            allowed_roots=[tmp_path],
            **by_camera(end="2026-12-01T22:00:01"),
        )
        assert "start=2026-12-01 22:00:00 UTC, end=2026-12-01 22:00:01 UTC" in (error["suggestion"])

    async def test_a_short_page_with_no_total_ends_the_list(self, tmp_path: Path) -> None:
        def setup(replay: Replay) -> None:
            def page(_: dict[str, str]) -> dict[str, Any]:
                return ok({"events": [row(10_000 + i) for i in range(3)]})  # no total

            replay.answer({"api": REC, "method": "List"}, page)

        error, replay = await run_error(
            download_recording, setup=setup, recording_id=5, allowed_roots=[tmp_path]
        )
        assert error["code"] == "not_found"
        assert len(replay.calls("Recording", "List")) == 1


class TestPreQaRound3:
    async def test_a_check_that_never_answers_is_cut_off(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The 30 s deadline cuts off a check still unanswered (not only one past it)."""
        monkeypatch.setattr(export, "PREPARE_DEADLINE", 0.3)
        real = export.call

        async def slow(client: DsmClient, op: str, short: str, method: str, *a: Any) -> Any:
            if (short, method) == ("Recording", "List"):
                await anyio.sleep(5)
            return await real(client, op, short, method, *a)

        monkeypatch.setattr(export, "call", slow)
        error, replay = await run_error(
            download_recording,
            setup=recordings(row(20)),
            recording_id=20,
            allowed_roots=[tmp_path],
        )
        assert error["code"] == "timeout" and error["retryable"] is True
        assert "nothing was started" in error["message"]
        assert replay.calls("Recording", "RangeExport") == []

    async def test_a_recordings_camera_no_longer_listed(self, tmp_path: Path) -> None:
        error, replay = await run_error(
            download_recording,
            setup=recordings({**row(20, stop=ROW_START + 60), "cameraId": 99}),
            recording_id=20,
            allowed_roots=[tmp_path],
        )
        assert error["code"] == "not_found"
        assert error["message"] == (
            "Download recording failed: recording 20 belongs to camera 99, which "
            "Surveillance Station no longer lists."
        )
        assert (error["param"], error["value"]) == ("recording_id", 20)
        assert "valid" not in error
        assert replay.calls("Recording", "RangeExport") == []

    async def test_a_recording_id_that_isnt_a_number(self, tmp_path: Path) -> None:
        error, replay = await run_error(
            download_recording, recording_id="5", allowed_roots=[tmp_path]
        )
        assert "recording_id must be a recording ID (a whole number)" in error["message"]
        assert replay.seen == []

    @pytest.mark.parametrize(
        ("given", "param", "words"),
        [
            ({"start": "stop"}, "start", "start must be before the recording's end"),
            ({"end": "start"}, "end", "end must be after the recording's start"),
        ],
    )
    async def test_a_time_at_the_recordings_other_end(
        self, tmp_path: Path, given: dict[str, str], param: str, words: str
    ) -> None:
        at = {"start": ROW_START, "stop": ROW_START + 60}
        error, _ = await run_error(
            download_recording,
            setup=recordings(row(20, stop=ROW_START + 60)),
            recording_id=20,
            allowed_roots=[tmp_path],
            **{k: export.utc(at[v]) for k, v in given.items()},
        )
        assert error["param"] == param and words in error["message"]

    @pytest.mark.parametrize(
        ("given", "param"),
        [({}, "recording_id"), ({"start": 0}, "start"), ({"end": 1800}, "end")],
    )
    async def test_too_long_names_what_was_given(
        self, tmp_path: Path, given: dict[str, int], param: str
    ) -> None:
        """Live run, 2026-12-07: a recording ID alone was refused under end."""
        error, _ = await run_error(
            download_recording,
            setup=recordings(row(20)),
            recording_id=20,
            allowed_roots=[tmp_path],
            **{k: export.utc(ROW_START + v) for k, v in given.items()},
        )
        assert error["param"] == param and "longer than" in error["message"]

    async def test_any_negative_progress_failed(self, tmp_path: Path) -> None:
        error, replay = await run_error(
            download_recording,
            setup=export_ok(progress=[-2]),
            allowed_roots=[tmp_path],
            **by_camera(),
        )
        assert "the export failed on the NAS" in error["message"]
        assert error["retryable"] is True
        assert len(replay.calls("Recording", "GetRangeExportProgress")) == 1

    async def test_the_trim_never_follows_a_link(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The file is truncated through a descriptor opened without following links."""
        flags: list[int] = []
        real_open = os.open

        def spy(path: Any, flag: int, *a: Any) -> int:
            flags.append(flag)
            return real_open(path, flag, *a)

        monkeypatch.setattr(export.os, "open", spy)
        await run(download_recording, setup=export_ok(), allowed_roots=[tmp_path], **by_camera())
        assert flags and all(f & os.O_NOFOLLOW for f in flags)


class TestCallTrace:
    def test_unset_outside_the_block(self) -> None:
        from mcp_synology.core.client import calls

        with trace_calls() as trace:
            assert isinstance(trace, CallTrace) and trace.relogin is False
            assert calls._CALL_TRACE.get() is trace
        assert calls._CALL_TRACE.get() is None


class TestSetting:
    def test_bounds(self) -> None:
        from pydantic import ValidationError

        from mcp_synology.modules.surveillance import SurveillanceSettings

        assert SurveillanceSettings().max_recording_seconds == 300
        assert SurveillanceSettings(max_recording_seconds=900).max_recording_seconds == 900
        for bad in (0, 901, True):
            with pytest.raises(ValidationError):
                SurveillanceSettings(max_recording_seconds=bad)

    def test_the_description_names_the_configured_limit(self) -> None:
        from unittest.mock import MagicMock

        from mcp.server.mcpserver import MCPServer

        import mcp_synology.modules.surveillance as module
        from mcp_synology.modules import RegisterContext

        server = MCPServer("t")
        module.register(
            RegisterContext(
                server=server,
                manager=MagicMock(),
                allowed_tools={"download_recording"},
                display_name="t",
                settings=module.SurveillanceSettings(max_recording_seconds=120),
            )
        )
        desc = server._tool_manager._tools["download_recording"].description
        assert "At most 120 seconds per call" in desc and "300" not in desc


HTML = {"Content-Type": "text/html"}


def _relogin_call(login: Callable[[], Any]) -> Callable[..., Any]:
    async def call(client: DsmClient, **kwargs: Any) -> str:
        client.set_re_auth_callback(login)
        return await download_recording(client, **kwargs)

    return call


def _expired(method: str) -> Callable[[Replay], None]:
    """The export as ``export_ok`` runs it, with ``method`` answering 119 (expired)."""

    def setup(replay: Replay) -> None:
        export_ok()(replay)
        replay.answer({"api": REC, "method": method}, err(119))

    return setup


class TestQaRound1:
    """QA r1 on #842."""

    async def test_a_cut_into_the_video_is_never_made(self, tmp_path: Path) -> None:
        """Finding 1: moov first, then an mdat claiming more than the body holds."""
        body = box(b"ftyp", b"isom") + box(b"moov", b"") + (999).to_bytes(4, "big") + b"mdat"
        body += b"\x01" * 50
        text, _ = await run(
            download_recording, setup=export_ok(body), allowed_roots=[tmp_path], **by_camera()
        )
        (saved,) = tmp_path.iterdir()
        assert saved.read_bytes() == body
        assert "can trim safely" in text and "a box running past the end" in text
        assert f"({format_size(len(body))})" in text

    async def test_a_failure_names_the_export_and_is_logged(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Finding 3; finding 5's suggestion for a failure the NAS reported."""
        error, _ = await run_error(
            download_recording,
            setup=export_ok(progress=[-1]),
            allowed_roots=[tmp_path],
            **by_camera(),
        )
        named = (
            "Nothing was saved of camera 4 (Camera 2) from 2026-12-01 22:00:00 UTC to "
            "2026-12-01 22:01:00 UTC (export 7 on the NAS)."
        )
        assert named in error["message"]
        assert "may be damaged" in error["suggestion"]
        assert "once the NAS answers" not in error["suggestion"]
        (record,) = [r for r in caplog.records if r.name == export.logger.name]
        assert record.levelname == "WARNING" and "(export 7 on the NAS)" in record.getMessage()

    @pytest.mark.parametrize(
        ("login_error", "code", "why"),
        [
            (httpx.ReadTimeout("slow"), "timeout", "ReadTimeout"),
            (DsmHttpError("bad gateway", status=502), "unavailable", "HTTP 502"),
            (AuthenticationError("bad password", code=400), None, "DSM error 400"),
        ],
    )
    @pytest.mark.parametrize(
        ("method", "during"),
        [
            ("GetRangeExportProgress", "during a progress read"),
            ("OnRangeExportDone", "while fetching the file"),
        ],
    )
    async def test_a_failed_relogin_after_the_start(
        self,
        tmp_path: Path,
        login_error: Exception,
        code: str | None,
        why: str,
        method: str,
        during: str,
    ) -> None:
        """Finding 4: reported as the login's failure. These login errors carry no advice
        of their own (a real client's 502 does: test_a_failed_relogin_keeps_the_logins_own_advice),
        so only no answer offers one more try (once the NAS answers) and is retryable."""

        async def failing_login() -> None:
            raise login_error

        error, replay = await run_error(
            _relogin_call(failing_login),
            setup=_expired(method),
            allowed_roots=[tmp_path],
            **by_camera(),
        )
        assert (
            f"the session expired {during}, and logging in again failed ({why})" in error["message"]
        )
        # No answer to the login: one more try once the NAS answers.
        assert error["retryable"] is isinstance(login_error, httpx.TransportError)
        if code is not None:
            assert error["code"] == code
        assert len(replay.calls("Recording", method)) == 1
        assert list(tmp_path.iterdir()) == []

    @staticmethod
    def _raised(make: Callable[[], object]) -> Exception:
        """The error the client's own code raises, so the advice is what users get."""
        try:
            make()
        except Exception as e:  # noqa: BLE001 - whatever it raises is the case
            return e
        raise AssertionError("nothing was raised")

    @pytest.mark.parametrize(
        ("case", "why", "busy"),
        [
            ("407", "DSM error 407", False),  # Auto Block: its own advice first
            ("402", "DSM error 402", False),  # the application privilege
            ("403", "HTTP 403", False),  # a proxy's refusal keeps its check advice
            ("page", "no DSM reply", False),  # a proxy's page
            ("502", "HTTP 502", True),
            ("414", "HTTP 414", False),  # a proxy's URL length limit
            ("refused", "ConnectError", True),
            ("412", "DSM error 412", False),  # a DSM code with no advice of its own
        ],
    )
    async def test_a_failed_relogin_keeps_the_logins_own_advice(
        self, tmp_path: Path, case: str, why: str, busy: bool
    ) -> None:
        """#851: the login error's own advice first, then what a new call does; retryable
        only where that offers one more try without a fix first (spec, step 3). #894: no bare
        "Try again", the login advice's own included."""
        from mcp_synology.core.client.replies import _check_status, _read_json
        from mcp_synology.core.errors import error_from_code

        label = "SYNO.API.Auth/login"
        login_error: Exception = {
            "407": lambda: error_from_code(407, "SYNO.API.Auth"),
            "402": lambda: error_from_code(402, "SYNO.API.Auth"),
            "403": lambda: self._raised(lambda: _check_status(httpx.Response(403), label)),
            "page": lambda: self._raised(
                lambda: _read_json(httpx.Response(200, text="<html/>", headers=HTML), label)
            ),
            "502": lambda: self._raised(lambda: _check_status(httpx.Response(502), label)),
            "414": lambda: _too_long(label, short=True),
            "refused": lambda: httpx.ConnectError("refused"),
            "412": lambda: error_from_code(412, "SYNO.API.Auth"),
        }[case]()
        own = getattr(login_error, "suggestion", None)

        async def failing_login() -> None:
            raise login_error

        error, _ = await run_error(
            _relogin_call(failing_login),
            setup=_expired("GetRangeExportProgress"),
            allowed_roots=[tmp_path],
            **by_camera(),
        )
        assert f"logging in again failed ({why})" in error["message"], error["message"]
        if case == "414":
            assert error["code"] == "unavailable"  # #929: nothing the caller sent
        if own and "Try again shortly; if it keeps happening," in own:
            # #894 pre-QA r3: the opening dropped, the new call and one more try first.
            rest = own.replace(
                "Try again shortly; if it keeps happening,", "If it keeps happening,"
            )
            expected = (
                "A new call logs in and starts a new export; one more try is reasonable. " + rest
            )
        elif own:
            expected = f"{own} A new call logs in and starts a new export."
        elif busy:
            expected = (
                "A new call logs in and starts a new export; one more try is reasonable once "
                "the NAS answers."
            )
        else:
            expected = (
                "A new call logs in and starts a new export; one more try is reasonable once "
                "that's fixed."
            )
        assert error["suggestion"] == expected, error["suggestion"]
        assert "try again" not in error["suggestion"].lower()
        # Retryable where the advice offers one more try: not after advice to fix something.
        offered = expected.startswith(
            "A new call logs in and starts a new export; one more try is reasonable. "
        )
        assert error["retryable"] is (offered or busy)

    @pytest.mark.parametrize("method", ["GetRangeExportProgress", "OnRangeExportDone"])
    @pytest.mark.parametrize("case", ["keyring", "otp", "host", "undecodable"])
    async def test_login_advice_kept_or_stripped(
        self, tmp_path: Path, case: str, method: str
    ) -> None:
        """#894 pre-QA r1/r2: the keyring's "Try again shortly. If it keeps happening, …"
        loses its retry signal; advice that asks for a fix first ("Try again with a fresh
        code", "… unlocked and try again") is kept, and the guard in ``run_error`` lets it
        through. Built from auth.py's constants, so a change to them fails here."""
        from mcp_synology.core.auth import (
            KEYRING_HOST_ADVICE,
            KEYRING_NO_PASSWORD_ADVICE,
            KEYRING_RETRY_OPENING,
        )
        from mcp_synology.core.client.replies import _undecodable
        from mcp_synology.core.errors import (
            AuthenticationError,
            CredentialHostError,
            error_from_code,
        )

        rest = KEYRING_NO_PASSWORD_ADVICE.format(setup="setup").removeprefix(KEYRING_RETRY_OPENING)
        login_error: Exception = {
            "keyring": lambda: AuthenticationError(
                "No password found", suggestion=f"{KEYRING_RETRY_OPENING}{rest}"
            ),
            "otp": lambda: error_from_code(404, "SYNO.API.Auth"),
            "host": lambda: CredentialHostError("x", suggestion=KEYRING_HOST_ADVICE),
            "undecodable": lambda: _undecodable("SYNO.API.Auth/login", httpx.DecodingError("x")),
        }[case]()

        async def failing_login() -> None:
            raise login_error

        error, _ = await run_error(
            _relogin_call(failing_login),
            setup=_expired(method),
            allowed_roots=[tmp_path],
            **by_camera(),
        )
        assert error["retryable"] is (case in ("keyring", "undecodable"))
        then = "A new call logs in and starts a new export."
        first = "A new call logs in and starts a new export; one more try is reasonable."
        if case == "undecodable":  # the client's own advice, its opening dropped (pre-QA r3)
            assert error["suggestion"].startswith(
                f"{first} DSM, or something in front of the NAS"
            ), error["suggestion"]
            assert "If it keeps happening, check what's in front" in error["suggestion"]
            return
        expected = {
            "keyring": f"{first} If it keeps happening, {rest}",
            "otp": f"{getattr(login_error, 'suggestion', '')} {then}",
            "host": f"{KEYRING_HOST_ADVICE} {then}",
        }[case]
        assert error["suggestion"] == expected, error["suggestion"]
        assert "Try again with a fresh code" in expected or case != "otp"

    @pytest.mark.parametrize("case", ["colliding keys", "brotli"])
    async def test_a_fetch_reply_a_retry_wont_fix_gets_no_new_call_sentence(
        self, tmp_path: Path, case: str
    ) -> None:
        """#894 pre-QA r2/r3: a client error that isn't retryable (keys that collide once
        escaped; a compression this server can't check, "and will again") keeps only its
        own advice."""
        reply = {
            "colliding keys": httpx.Response(
                200,
                content=b'{"error":{"code":100},"a\\u0007":1,"a\\\\x07":2}',
                headers={"Content-Type": "application/json"},
            ),
            "brotli": httpx.Response(
                200,
                content=b"not really brotli",
                headers={"Content-Type": "application/zip", "Content-Encoding": "br"},
            ),
        }[case]

        def setup(replay: Replay) -> None:
            export_ok()(replay)
            replay.answer({"api": REC, "method": "OnRangeExportDone"}, reply)

        error, _ = await run_error(
            download_recording, setup=setup, allowed_roots=[tmp_path], **by_camera()
        )
        assert error["retryable"] is False
        mark = {"colliding keys": "Trying again won't help", "brotli": "and will again"}[case]
        assert mark in error["suggestion"], error
        assert "one more try" not in error["suggestion"], error

    async def test_a_truncated_gzip_fetch_suggests_one_more_try(self, tmp_path: Path) -> None:
        """#894 pre-QA r3: the client's compressed-body advice reaches the reply without its
        "Try again shortly" opening, after the new-call sentence (it's retryable)."""
        import gzip

        def setup(replay: Replay) -> None:
            export_ok()(replay)
            replay.answer(
                {"api": REC, "method": "OnRangeExportDone"},
                httpx.Response(
                    200,
                    content=gzip.compress(b"x" * 4096)[:-12],
                    headers={"Content-Type": "application/zip", "Content-Encoding": "gzip"},
                ),
            )

        error, _ = await run_error(
            download_recording, setup=setup, allowed_roots=[tmp_path], **by_camera()
        )
        assert error["retryable"] is True
        assert error["suggestion"].startswith(
            "A new call starts a new export on the NAS; one more try is reasonable. "
        ), error["suggestion"]
        assert "If it keeps happening, check what's in front" in error["suggestion"], error

    @pytest.mark.parametrize(
        "advice",
        [
            "X. Try again shortly; if it keeps happening, run Y.",
            "X. Try again; if it keeps happening, run Y.",
            "X. Try again shortly. If it keeps happening, run Y.",
        ],
    )
    def test_each_retry_opening_is_dropped(self, advice: str) -> None:
        """#894 pre-QA r1: each form of the opening the client and the keyring write."""
        from mcp_synology.modules.surveillance.export import _no_retry_signal

        assert _no_retry_signal(advice) == "X. If it keeps happening, run Y."

    async def test_any_other_login_failure_after_the_start_is_raised(self, tmp_path: Path) -> None:
        async def broken_login() -> None:
            raise RuntimeError("bug")

        with pytest.raises(RuntimeError, match="bug"):
            await run(
                _relogin_call(broken_login),
                setup=_expired("GetRangeExportProgress"),
                allowed_roots=[tmp_path],
                **by_camera(),
            )

    async def test_a_progress_read_cut_off_during_a_relogin(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(cutoff, "REQUEST_CUTOFF", 0.2)

        async def slow_login() -> None:
            await anyio.sleep(5)

        error, _ = await run_error(
            _relogin_call(slow_login),
            setup=_expired("GetRangeExportProgress"),
            allowed_roots=[tmp_path],
            **by_camera(),
        )
        assert error["code"] == "timeout" and error["retryable"] is True
        assert "logging in again took longer than 0 s" in error["message"]
        assert "didn't answer a progress read" not in error["message"]

    @pytest.mark.parametrize("method", ["GetRangeExportProgress", "OnRangeExportDone"])
    async def test_a_105_after_the_start(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture, method: str
    ) -> None:
        """Finding 5 (and pre-QA r5's fetch): refused as RangeExport's 105 is, and logged."""

        def setup(replay: Replay) -> None:
            export_ok()(replay)
            replay.answer({"api": REC, "method": method}, err(105))

        error, _ = await run_error(
            download_recording, setup=setup, allowed_roots=[tmp_path], **by_camera()
        )
        assert error["code"] == "permission_denied"
        assert "privilege profile doesn't allow it" in error["message"]
        assert any("export 7 on the NAS" in r.getMessage() for r in caplog.records)

    @pytest.mark.parametrize(
        "reply", [502, b"", httpx.Response(200, text="<html>x</html>", headers=HTML)]
    )
    async def test_a_fetch_failure_says_nothing_about_clearing(
        self, tmp_path: Path, reply: Any
    ) -> None:
        """Finding 5: the export finished, so its clearing isn't claimed; the client's advice
        for a reply that isn't DSM's is kept."""

        def setup(replay: Replay) -> None:
            export_ok()(replay)
            replay.answer({"api": REC, "method": "OnRangeExportDone"}, reply)

        error, _ = await run_error(
            download_recording, setup=setup, allowed_roots=[tmp_path], **by_camera()
        )
        assert "Nothing was saved of camera 4" in error["message"]
        assert "clears" not in error["message"]
        if reply == b"":
            assert "Surveillance Station sent an empty file" in error["message"]
            assert "reported as" not in error["message"]
        if isinstance(reply, httpx.Response):  # the client's advice for a page, kept
            assert "mcp-synology check" in error["suggestion"]
            # #894: after what a new call does, without its "Try again shortly".
            assert error["suggestion"].startswith(
                "A new call starts a new export on the NAS; one more try is reasonable. "
                "A reverse proxy or captive portal"
            ), error["suggestion"]
            assert "If it keeps happening, check what's in front" in error["suggestion"]

    async def test_disk_full_keeps_the_clients_sizes(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Finding 8."""
        msg = "Insufficient local disk space: file is 9.0 MiB but only 1.0 MiB free."

        async def full(*_: object, **__: object) -> int:
            raise OSError(errno.ENOSPC, msg)

        monkeypatch.setattr(DsmClient, "download_binary", full)
        error, _ = await run_error(
            download_recording, setup=export_ok(), allowed_roots=[tmp_path], **by_camera()
        )
        assert error["code"] == "disk_full" and msg in error["message"]

    @pytest.mark.parametrize("ext", ["ZIP", ".zip", ".ZIP"])
    async def test_file_ext_spelled_another_way(self, tmp_path: Path, ext: str) -> None:
        """Finding 16."""
        await run(
            download_recording,
            setup=export_ok(b"PK\x03\x04zip", ext=ext),
            allowed_roots=[tmp_path],
            **by_camera(),
        )
        (saved,) = tmp_path.iterdir()
        assert saved.suffix == ".zip"

    @pytest.mark.parametrize("how", ["linked", "resized", "symlink", "deleted"])
    async def test_a_changed_file_isnt_trimmed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, how: str
    ) -> None:
        """Finding 9: the trim works on the file the fetch wrote, or not at all."""
        body = padded(mp4())
        other = tmp_path / "elsewhere"
        other.mkdir()

        async def fetch(_: DsmClient, *args: Any, **__: Any) -> int:
            dest = args[4]
            dest.write_bytes(body)
            if how == "linked":
                os.link(dest, other / "link.mp4")
                return len(body)
            if how in ("symlink", "deleted"):  # pre-QA r6
                (other / "real.mp4").write_bytes(body)
                dest.unlink()
                if how == "symlink":
                    dest.symlink_to(other / "real.mp4")
                return len(body)
            return len(body) + 1

        monkeypatch.setattr(DsmClient, "download_binary", fetch)
        text, _ = await run(
            download_recording, setup=export_ok(), allowed_roots=[tmp_path], **by_camera()
        )
        assert "was changed by something else after it was saved" in text
        assert "may not be the recording" in text
        assert (other / ("link.mp4" if how == "linked" else "real.mp4")).exists() or (
            how == "resized"
        )
        for p in other.iterdir():
            assert p.read_bytes() == body  # never trimmed through a link

    async def test_a_fetch_failing_after_a_good_relogin_is_the_fetchs(self, tmp_path: Path) -> None:
        """The re-login worked (CallTrace reset), so the resent fetch's 502 is its own."""
        answers: list[Any] = [err(119), 502]

        def fetch(_: dict[str, str]) -> Any:
            return answers.pop(0)

        async def fast_login() -> None:
            return None

        def setup(replay: Replay) -> None:
            export_ok()(replay)
            replay.answer({"api": REC, "method": "OnRangeExportDone"}, fetch)

        error, replay = await run_error(
            _relogin_call(fast_login), setup=setup, allowed_roots=[tmp_path], **by_camera()
        )
        assert "fetching the file got HTTP 502" in error["message"]
        assert "logging in again" not in error["message"]
        assert len(replay.calls("Recording", "OnRangeExportDone")) == 2

    @pytest.mark.timeout(10)
    @pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="no FIFOs here")
    async def test_a_fifo_in_its_place_isnt_read(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Finding 9: a FIFO swapped in is refused (not a regular file) before it's read."""

        async def fetch(_: DsmClient, *args: Any, **__: Any) -> int:
            os.mkfifo(args[4])
            return 0

        monkeypatch.setattr(DsmClient, "download_binary", fetch)
        text, _ = await run(
            download_recording, setup=export_ok(), allowed_roots=[tmp_path], **by_camera()
        )
        assert "was changed by something else after it was saved" in text
        assert "may not be the recording" in text

    @pytest.mark.parametrize("method", ["GetRangeExportProgress", "OnRangeExportDone"])
    async def test_a_dsm_error_after_the_start_suggests_one_more_try(
        self, tmp_path: Path, method: str
    ) -> None:
        """pre-QA r5: the NAS answered, so the advice isn't to wait for it."""

        def setup(replay: Replay) -> None:
            export_ok()(replay)
            replay.answer({"api": REC, "method": method}, err(117))

        error, _ = await run_error(
            download_recording, setup=setup, allowed_roots=[tmp_path], **by_camera()
        )
        assert error["suggestion"] == (
            "A new call starts a new export on the NAS; one more try is reasonable."
        )
        assert error["retryable"] is True

    @pytest.mark.timeout(10)
    async def test_the_deadline_after_a_lookup_suggests_camera_id(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """pre-QA r5: with recording_id, the lookup used some of the 45 s."""
        monkeypatch.setattr(export, "PROGRESS_DEADLINE", 0.2)
        monkeypatch.setattr(export, "POLL_INTERVAL", 0.05)
        error, _ = await run_error(
            download_recording,
            setup=lookup_then(export_ok(progress=[57])),
            allowed_roots=[tmp_path],
            recording_id=ROW_ID,
        )
        assert "which skips the recording's lookup" in error["suggestion"]
        error, _ = await run_error(
            download_recording,
            setup=export_ok(progress=[57]),
            allowed_roots=[tmp_path],
            **by_camera(),
        )
        assert "lookup" not in error["suggestion"]


def lookup_then(rest: Callable[[Replay], None]) -> Callable[[Replay], None]:
    """Recording ROW_ID's captured lookup page, then ``rest``."""

    def setup(replay: Replay) -> None:
        listing = captured("admin", f'{REC}.List.v5:{{"limit": 5, "offset": 0}}')
        replay.answer({"api": REC, "method": "List", "offset": "0"}, listing)
        rest(replay)

    return setup


class TestQaRound2:
    """QA r2 on #842."""

    @pytest.mark.timeout(10)
    @pytest.mark.parametrize(
        ("method", "during"),
        [
            ("RangeExport", "the request to start the export"),
            ("GetRangeExportProgress", "a progress read"),
            ("OnRangeExportDone", "fetching the file"),
        ],
    )
    async def test_the_105_wording_read_is_cut_off(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, method: str, during: str
    ) -> None:
        """Finding 2: the Info GetInfo behind a 105 refusal waits at most REQUEST_CUTOFF."""
        monkeypatch.setattr(cutoff, "REQUEST_CUTOFF", 0.2)

        async def slow_refusal(*_: object) -> None:
            await anyio.sleep(60)  # Info GetInfo not answering: past the 10 s timeout

        monkeypatch.setattr(helpers, "refuse_permission", slow_refusal)

        def setup(replay: Replay) -> None:
            export_ok()(replay)
            replay.answer({"api": REC, "method": method}, err(105))

        error, _ = await run_error(
            download_recording, setup=setup, allowed_roots=[tmp_path], **by_camera()
        )
        assert error["code"] == "permission_denied" and error["retryable"] is False
        assert f"{during} got DSM error 105 (permission denied)" in error["message"]
        assert ("Nothing was saved of camera 4" in error["message"]) is (method != "RangeExport")

    async def test_the_105_wording_read_gets_the_flat_cut_off(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """This tool has no limit for the whole call, so the read gets all of REQUEST_CUTOFF
        (#845); move_camera's gets what's left of its own limit."""
        given: list[float] = []

        async def spy(_client: object, _operation: str, left: float) -> None:
            given.append(left)

        monkeypatch.setattr(export, "refuse_permission_within", spy)

        def setup(replay: Replay) -> None:
            export_ok()(replay)
            replay.answer({"api": REC, "method": "RangeExport"}, err(105))

        error, _ = await run_error(
            download_recording, setup=setup, allowed_roots=[tmp_path], **by_camera()
        )
        assert error["code"] == "permission_denied"
        assert given == [float("inf")]

    async def test_an_oserror_from_the_fetchs_relogin(self, tmp_path: Path) -> None:
        """Finding 4: the login's failure, not a local write error."""

        async def locked_login() -> None:
            raise OSError(errno.EACCES, "keyring locked")

        error, _ = await run_error(
            _relogin_call(locked_login),
            setup=_expired("OnRangeExportDone"),
            allowed_roots=[tmp_path],
            **by_camera(),
        )
        assert error["code"] == "unavailable" and error["retryable"] is True
        assert (
            "the session expired while fetching the file, and logging in again failed "
            "(PermissionError)" in error["message"]
        )
        assert "couldn't write" not in error["message"]

    async def test_a_zip_is_reported_not_asserted(self, tmp_path: Path) -> None:
        """Finding 5."""
        text, _ = await run(
            download_recording,
            setup=export_ok(b"PK\x03\x04zip", ext="zip"),
            allowed_roots=[tmp_path],
            **by_camera(),
        )
        assert "Surveillance Station reported a .zip (it sends one when" in flat(text)
        assert "It's an archive from the NAS: list what's in it before extracting anything" in flat(
            text
        )

    def test_an_unreadable_file_is_a_trim_failure_not_a_change(self, tmp_path: Path) -> None:
        """pre-QA r6: only a gone file, a link or a device in its place counts as changed."""
        dest = tmp_path / "a.mp4"
        dest.write_bytes(b"x" * 16)
        dest.chmod(0)
        try:
            with pytest.raises(PermissionError) as caught:
                export._trim(dest, 16)
            assert not isinstance(caught.value, export._ChangedError)
        finally:
            dest.chmod(0o600)


def _twin_of_camera_4(replay: Replay) -> None:
    """Camera List with another camera named camera 4's name in other case (pre-QA r4)."""
    reply = captured("admin", f"{SS}.Camera.List.v9")
    cams = reply["data"]["cameras"]
    mine = next(c for c in cams if str(c["id"]) == "4")
    other = next(c for c in cams if str(c["id"]) != "4")
    other["newName"] = mine["newName"].upper()
    replay.answer({"api": f"{SS}.Camera", "method": "List"}, reply)


class TestFileNamesNameOneCamera:
    """Each tool checks a camera's file name against Camera List: a name matching another
    camera's falls back to camera-<id> (pre-QA r3, r4)."""

    async def test_get_camera_image(self, tmp_path: Path) -> None:
        from mcp_synology.modules.surveillance.cameras import get_camera_image

        await run(get_camera_image, camera_id=4, allowed_roots=[tmp_path], setup=_twin_of_camera_4)
        (saved,) = tmp_path.iterdir()
        assert saved.name.startswith("camera-4-"), saved.name

    async def test_download_recording_by_camera(self, tmp_path: Path) -> None:
        def setup(replay: Replay) -> None:
            _twin_of_camera_4(replay)
            export_ok()(replay)

        await run(download_recording, setup=setup, allowed_roots=[tmp_path], **by_camera())
        (saved,) = tmp_path.iterdir()
        assert saved.name.startswith("camera-4-"), saved.name

    async def test_download_recording_by_id(self, tmp_path: Path) -> None:
        def setup(replay: Replay) -> None:
            listing = captured("admin", f'{REC}.List.v5:{{"limit": 5, "offset": 0}}')
            replay.answer({"api": REC, "method": "List", "offset": "0"}, listing)
            _twin_of_camera_4(replay)
            export_ok()(replay)

        await run(download_recording, setup=setup, recording_id=ROW_ID, allowed_roots=[tmp_path])
        (saved,) = tmp_path.iterdir()
        assert saved.name.startswith("camera-4-"), saved.name

    async def test_a_zip_answer_too(self, tmp_path: Path) -> None:
        def setup(replay: Replay) -> None:
            _twin_of_camera_4(replay)
            export_ok(content=b"PK\x03\x04zip", ext="zip")(replay)

        await run(download_recording, setup=setup, allowed_roots=[tmp_path], **by_camera())
        (saved,) = tmp_path.iterdir()
        assert saved.name.startswith("camera-4-") and saved.suffix == ".zip", saved.name


class TestRepeatedRetry:
    """#902: the flag can't count tries, so after a reply that offered one more try, the
    next failure of an overlapping stretch of that camera, within NAS_FAILED_MEMORY, isn't
    retryable, whatever failed: a DSM error, no answer, or the NAS's own failure."""

    AGAIN = (
        "An export of this camera overlapping this stretch failed recently too, after a reply "
        "that offered one more try: one more now will likely fail the same way. Check the NAS "
        "(Surveillance Station, how busy it is) before asking again."
    )

    @staticmethod
    async def _dsm_error(tmp_path: Path, **kw: str) -> dict[str, Any]:
        def progress_error(replay: Replay) -> None:
            export_ok()(replay)
            replay.answer({"api": REC, "method": "GetRangeExportProgress"}, err(400))

        error, _ = await run_error(
            download_recording,
            setup=progress_error,
            allowed_roots=[tmp_path],
            **(by_camera() | kw),
        )
        return error

    @staticmethod
    async def _no_answer(tmp_path: Path) -> dict[str, Any]:
        def dropped(replay: Replay) -> None:
            export_ok()(replay)
            replay.answer(
                {"api": REC, "method": "GetRangeExportProgress"},
                raising(httpx.ReadError("gone")),
            )

        error, _ = await run_error(
            download_recording, setup=dropped, allowed_roots=[tmp_path], **by_camera()
        )
        return error

    async def test_a_dsm_error_twice_isnt_retryable_the_second_time(self, tmp_path: Path) -> None:
        """Pre-QA r5 on the repeat-failure PR replayed three of these, all retryable."""
        first = await self._dsm_error(tmp_path)
        assert first["retryable"] is True
        flags = [(await self._dsm_error(tmp_path))["retryable"] for _ in range(2)]
        assert flags == [False, False]
        again = await self._dsm_error(tmp_path)
        assert again["suggestion"] == self.AGAIN
        assert "one more try is reasonable" not in again["suggestion"]

    async def test_no_answer_twice_isnt_retryable_the_second_time(self, tmp_path: Path) -> None:
        assert (await self._no_answer(tmp_path))["retryable"] is True
        assert (await self._no_answer(tmp_path))["retryable"] is False

    async def test_any_mix_counts(self, tmp_path: Path) -> None:
        assert (await self._no_answer(tmp_path))["retryable"] is True
        assert (await self._dsm_error(tmp_path))["retryable"] is False

    async def test_a_touching_stretch_doesnt_count(self, tmp_path: Path) -> None:
        assert (await self._dsm_error(tmp_path))["retryable"] is True
        later = await self._dsm_error(
            tmp_path, start="2026-12-01T22:01:00", end="2026-12-01T22:02:00"
        )
        assert later["retryable"] is True  # touching, not overlapping

    async def test_the_causes_own_advice_stays(self, tmp_path: Path) -> None:
        """pre-QA r1: a page from a proxy on the fetch keeps its advice on the repeat (the
        proxy to check, `mcp-synology check`); the offer and its "if it keeps happening" go."""

        def page(replay: Replay) -> None:
            export_ok()(replay)
            replay.answer(
                {"api": REC, "method": "OnRangeExportDone"},
                httpx.Response(200, text="<html>x</html>", headers=HTML),
            )

        for _ in range(2):
            error, _ = await run_error(
                download_recording, setup=page, allowed_roots=[tmp_path], **by_camera()
            )
        assert error["retryable"] is False
        assert error["suggestion"].startswith(f"{export._REPEAT} A reverse proxy or captive")
        assert "Now check what's in front of the NAS" in error["suggestion"]  # pre-QA r2
        assert "mcp-synology check" in error["suggestion"]
        assert "keeps happening" not in error["suggestion"]
        assert "one more try" not in error["suggestion"].replace("offered one more try", "")
        assert "Check the NAS (Surveillance Station" not in error["suggestion"]

    @pytest.mark.parametrize("case", ["keyring", "no answer"])
    async def test_a_relogin_repeat_isnt_retryable(self, tmp_path: Path, case: str) -> None:
        """pre-QA r2: a re-login's offer ("A new call logs in …") goes on the repeat too, and
        the keyring's own advice stays, without its "if it keeps happening"."""
        from mcp_synology.core.auth import KEYRING_NO_PASSWORD_ADVICE
        from mcp_synology.core.errors import AuthenticationError

        def login_error() -> Exception:
            return {
                "keyring": lambda: AuthenticationError(
                    "No password found",
                    suggestion=KEYRING_NO_PASSWORD_ADVICE.format(setup="setup"),
                ),
                "no answer": lambda: httpx.ReadTimeout("slow"),
            }[case]()

        async def failing_login() -> None:
            raise login_error()

        for _ in range(2):
            error, _ = await run_error(
                _relogin_call(failing_login),
                setup=_expired("GetRangeExportProgress"),
                allowed_roots=[tmp_path],
                **by_camera(),
            )
        assert error["retryable"] is False
        assert "one more try is reasonable" not in error["suggestion"]
        expected = {
            "keyring": f"{export._REPEAT} Now run setup to store the password, or set "
            "SYNOLOGY_PASSWORD.",
            "no answer": self.AGAIN,
        }[case]
        assert error["suggestion"] == expected, error["suggestion"]

    async def test_the_memory_lapses(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        now = [1000.0]
        monkeypatch.setattr(export.time, "monotonic", lambda: now[0])
        await self._dsm_error(tmp_path)
        now[0] += export.NAS_FAILED_MEMORY
        assert (await self._dsm_error(tmp_path))["retryable"] is True

    async def test_a_save_of_the_whole_stretch_clears_it(self, tmp_path: Path) -> None:
        await self._dsm_error(tmp_path)
        await run(download_recording, setup=export_ok(), allowed_roots=[tmp_path], **by_camera())
        for saved in tmp_path.iterdir():
            saved.unlink()
        assert (await self._dsm_error(tmp_path))["retryable"] is True


class TestRepeatedNasFailure:
    """The flag can't count tries (0.13.0rc5 live test): a second export of the same
    stretch that Surveillance Station also reports failed isn't retryable."""

    FIRST = (
        "A new call starts a new export on the NAS; one more try is reasonable. If that "
        "fails too, the recording may be damaged: list_recordings and Surveillance Station "
        "show it."
    )
    AGAIN = (
        "An export of this camera from 2026-12-01 22:00:00 UTC to 2026-12-01 22:01:00 UTC, "
        "overlapping this stretch, already failed recently, so the recording there is likely "
        "damaged: list_recordings and Surveillance Station show it. Another export overlapping "
        "it won't help; a stretch before or after it, not overlapping it, may still export."
    )

    async def test_the_repeat_names_the_stretch_that_failed(self, tmp_path: Path) -> None:
        """pre-QA r5: a longer stretch overlapping it is steered around the earlier one."""
        await self._fail(tmp_path)  # 22:00:00 to 22:01:00
        longer = await self._fail(tmp_path, start="2026-12-01T22:00:30", end="2026-12-01T22:05:00")
        assert longer["retryable"] is False and longer["suggestion"] == self.AGAIN

    async def test_the_narrowest_stretch_is_named(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """pre-QA r6: A fails, B (longer, overlapping) fails, A again: A is named, not B,
        which failed later, so "before it" doesn't lead back inside A. Logged at DEBUG."""
        await self._fail(tmp_path)  # A: 22:00:00 to 22:01:00
        await self._fail(tmp_path, start="2026-12-01T22:00:30", end="2026-12-01T22:05:00")
        caplog.set_level(logging.DEBUG, logger=export.__name__)
        again = await self._fail(tmp_path)
        assert again["retryable"] is False and again["suggestion"] == self.AGAIN
        assert "2026-12-01 22:00:00 UTC to 2026-12-01 22:01:00 UTC failed recently" in caplog.text

    @staticmethod
    async def _fail(tmp_path: Path, **kwargs: Any) -> dict[str, Any]:
        error, _ = await run_error(
            download_recording,
            setup=export_ok(progress=[-1]),
            allowed_roots=[tmp_path],
            **by_camera(**kwargs),
        )
        assert "the export failed on the NAS" in error["message"]
        assert list(tmp_path.iterdir()) == []
        return error

    async def test_the_second_failure_of_a_stretch_isnt_retryable(self, tmp_path: Path) -> None:
        first = await self._fail(tmp_path)
        assert first["retryable"] is True and first["suggestion"] == self.FIRST
        second = await self._fail(tmp_path)
        assert second["retryable"] is False and second["suggestion"] == self.AGAIN
        third = await self._fail(tmp_path)  # still remembered, still not retryable
        assert third["retryable"] is False and third["suggestion"] == self.AGAIN

    async def test_a_stretch_that_doesnt_overlap_or_another_camera_is_retryable(
        self, tmp_path: Path
    ) -> None:
        await self._fail(tmp_path)  # 22:00:00 to 22:01:00
        after = await self._fail(tmp_path, start="2026-12-01T22:01:00", end="2026-12-01T22:02:00")
        assert after["retryable"] is True and after["suggestion"] == self.FIRST
        before = await self._fail(tmp_path, start="2026-12-01T21:59:00", end="2026-12-01T22:00:00")
        assert before["retryable"] is True and before["suggestion"] == self.FIRST
        other_camera = await self._fail(tmp_path, camera_id=3)
        assert other_camera["retryable"] is True and other_camera["suggestion"] == self.FIRST

    @pytest.mark.parametrize(
        ("start", "end"),
        [
            ("2026-12-01T22:00:00", "2026-12-01T22:00:30"),  # inside it
            ("2026-12-01T22:00:01", "2026-12-01T22:01:01"),  # shifted a second
            ("2026-12-01T21:59:30", "2026-12-01T22:00:01"),  # overlapping its start
        ],
    )
    async def test_an_overlapping_stretch_is_a_repeat(
        self, tmp_path: Path, start: str, end: str
    ) -> None:
        """pre-QA r1/r2: a stretch shifted by a second covers the same damage."""
        await self._fail(tmp_path)
        again = await self._fail(tmp_path, start=start, end=end)
        assert again["retryable"] is False and again["suggestion"] == self.AGAIN

    async def test_a_recording_still_being_written_is_a_repeat(self, tmp_path: Path) -> None:
        """pre-QA r2: by recording_id, a running recording's end moves on each call."""
        flags = []
        for grown in (60, 62):

            def setup(replay: Replay, grown: int = grown) -> None:
                recordings(row(20, stop=ROW_START + grown))(replay)
                export_ok(progress=[-1])(replay)

            error, _ = await run_error(
                download_recording, setup=setup, recording_id=20, allowed_roots=[tmp_path]
            )
            flags.append(error["retryable"])
        assert flags == [True, False]

    async def test_a_failure_older_than_the_memory_is_forgotten(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        now = [1000.0]
        monkeypatch.setattr(export.time, "monotonic", lambda: now[0])
        await self._fail(tmp_path)
        now[0] += export.NAS_FAILED_MEMORY - 1
        assert (await self._fail(tmp_path))["retryable"] is False  # inside: remembered
        now[0] += export.NAS_FAILED_MEMORY  # past the latest failure's memory
        again = await self._fail(tmp_path)
        assert again["retryable"] is True and again["suggestion"] == self.FIRST

    async def test_each_failure_restarts_the_memory(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """pre-QA r1: 10 minutes from the last failure, not the first."""
        now = [1000.0]
        monkeypatch.setattr(export.time, "monotonic", lambda: now[0])
        await self._fail(tmp_path)
        now[0] += export.NAS_FAILED_MEMORY / 2 + 50
        assert (await self._fail(tmp_path))["retryable"] is False
        now[0] += export.NAS_FAILED_MEMORY / 2 + 50  # past the first, inside the second
        assert (await self._fail(tmp_path))["retryable"] is False

    async def test_an_export_of_part_of_it_doesnt_clear_the_memory(self, tmp_path: Path) -> None:
        """Only an export covering the whole failed stretch shows it wasn't damage."""
        await self._fail(tmp_path)
        await run(
            download_recording,
            setup=export_ok(),
            allowed_roots=[tmp_path],
            **by_camera(start="2026-12-01T22:00:00", end="2026-12-01T22:00:30"),
        )
        for saved in tmp_path.iterdir():
            saved.unlink()
        again = await self._fail(tmp_path)
        assert again["retryable"] is False and again["suggestion"] == self.AGAIN

    async def test_an_export_whose_file_doesnt_arrive_doesnt_clear_it(self, tmp_path: Path) -> None:
        """pre-QA r3: 100% isn't a saved file; the fetch can still fail."""
        await self._fail(tmp_path)
        empty, _ = await run_error(
            download_recording,
            setup=export_ok(content=b""),
            allowed_roots=[tmp_path],
            **by_camera(),
        )
        assert "sent an empty file" in empty["message"]
        again = await self._fail(tmp_path)
        assert again["retryable"] is False and again["suggestion"] == self.AGAIN

    async def _empty(self, tmp_path: Path) -> dict[str, Any]:
        error, _ = await run_error(
            download_recording,
            setup=export_ok(content=b""),
            allowed_roots=[tmp_path],
            **by_camera(),
        )
        assert "sent an empty file" in error["message"]
        return error

    async def test_a_second_empty_file_isnt_retryable(self, tmp_path: Path) -> None:
        """pre-QA r4: an empty file every time is the same loop as a NAS failure."""
        first = await self._empty(tmp_path)
        assert first["retryable"] is True
        assert first["suggestion"] == (
            "A new call exports the stretch again; one more try is reasonable. If that fails "
            "too, the recording may be damaged: list_recordings and Surveillance Station show it."
        )
        second = await self._empty(tmp_path)
        assert second["retryable"] is False and second["suggestion"] == self.AGAIN
        after_nas = await self._fail(tmp_path)
        assert after_nas["retryable"] is False and after_nas["suggestion"] == self.AGAIN

    async def test_another_cameras_saved_export_leaves_the_memory(self, tmp_path: Path) -> None:
        """pre-QA r4: only this camera's stretches are forgotten."""
        await self._fail(tmp_path)
        await run(
            download_recording,
            setup=export_ok(),
            allowed_roots=[tmp_path],
            **by_camera(camera_id=3),
        )
        for saved in tmp_path.iterdir():
            saved.unlink()
        again = await self._fail(tmp_path)
        assert again["retryable"] is False and again["suggestion"] == self.AGAIN

    async def test_an_export_that_finishes_clears_the_memory(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        await self._fail(tmp_path)
        caplog.set_level(logging.DEBUG, logger=export.__name__)
        await run(download_recording, setup=export_ok(), allowed_roots=[tmp_path], **by_camera())
        assert "22:01:00 UTC no longer counts as failed" in caplog.text
        for saved in tmp_path.iterdir():
            saved.unlink()
        again = await self._fail(tmp_path)
        assert again["retryable"] is True and again["suggestion"] == self.FIRST

    async def test_other_failures_dont_count_as_damage(self, tmp_path: Path) -> None:
        """A DSM error isn't the NAS saying the export failed: the NAS failure after it
        doesn't say the recording is damaged. It isn't retryable, though: it's the second
        failure in a row of a reply that offered one more try (#902)."""

        def progress_error(replay: Replay) -> None:
            export_ok()(replay)
            replay.answer({"api": REC, "method": "GetRangeExportProgress"}, err(400))

        await run_error(
            download_recording, setup=progress_error, allowed_roots=[tmp_path], **by_camera()
        )
        first = await self._fail(tmp_path)
        assert first["retryable"] is False and first["suggestion"] == TestRepeatedRetry.AGAIN
        export._retry_offered.clear()
        assert (await self._fail(tmp_path))["suggestion"] == self.AGAIN  # now remembered
