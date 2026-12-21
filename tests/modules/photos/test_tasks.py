"""copy_photos, move_photos, deletes and photo_task: start, poll, hand off (#258)."""

from __future__ import annotations

import asyncio
import json
from typing import Any
from urllib.parse import parse_qsl

import httpx
import pytest
import respx
from mcp.server.mcpserver.exceptions import ToolError

from mcp_synology.core.client.transport import _too_long
from mcp_synology.core.errors import (
    AuthenticationError,
    DsmHttpError,
    DsmReplyError,
    RequestTooLongError,
    SynologyError,
    error_from_code,
)
from mcp_synology.core.transport_errors import SHORT_REQUEST_414
from mcp_synology.modules.photos import tasks
from mcp_synology.modules.photos.tasks import (
    copy_or_move,
    delete_photo_folders,
    delete_photos,
    parse_handle,
    photo_task,
)
from tests.modules.photos.dsm import (
    CAPTURE_191,
    FakePhotos,
    _err,
    captured,
    install,
    make_client,
)
from tests.virtual_clock import VirtualClock

ITEM = "SYNO.Foto.Browse.Item"
FOLDER = "SYNO.Foto.Browse.Folder"
FILE = "SYNO.Foto.BackgroundTask.File"
INFO = "SYNO.Foto.BackgroundTask.Info"
HTML = {"content-type": "text/html"}


@pytest.fixture(autouse=True)
def _fast_poll(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tasks, "POLL_INTERVAL", 0)


def _error(exc: pytest.ExceptionInfo[ToolError]) -> dict[str, Any]:
    text = str(exc.value)
    return json.loads(text[text.index("{") :])["error"]  # type: ignore[no-any-return]


def _items(*ids: int) -> dict[str, Any]:
    return {"list": [{"id": i, "filename": f"f{i}.jpg", "folder_id": 10} for i in ids]}


_DEST = {"folder": {"id": 14, "name": "/mcp-spec-capture/dest", "parent": 10}}


def _keyring_gave_nothing() -> AuthenticationError:
    """As core/auth.py words one: the only refused login that's retryable."""
    error = AuthenticationError(
        "No password.", suggestion="Try again shortly. If it keeps happening, run setup."
    )
    error.retryable = True
    return error


class TestCopyMove:
    @respx.mock
    async def test_a_destination_holding_the_space_marker_is_quoted(self) -> None:
        """#700: "to <folder> (<space>): …" read a folder named "/Trips (Shared Space)" as
        the Shared Space."""
        dest = {"folder": {"id": 14, "name": "/Trips (Shared Space)", "parent": 10}}
        fake = FakePhotos().on(ITEM, "get", 2, _items(12)).on(FOLDER, "get", 2, dest)
        fake.on(FILE, "copy", 1, captured("bg-copy"))
        fake.on(INFO, "get_status", 1, captured("bg-copy-status"), captured("bg-copy-status_last"))
        install(fake)
        client = make_client()
        async with client:
            out = await copy_or_move(
                client, operation="copy", ids=[12], folder_ids=None, destination_id=14
            )
        assert out.startswith(
            "Copied 1 item(s) to '/Trips (Shared Space)' (personal space): 1 of 1"
        ), out

    @respx.mock
    async def test_copy_polls_until_done(self) -> None:
        fake = FakePhotos().on(ITEM, "get", 2, _items(12)).on(FOLDER, "get", 2, _DEST)
        fake.on(FILE, "copy", 1, captured("bg-copy"))
        fake.on(INFO, "get_status", 1, captured("bg-copy-status"), captured("bg-copy-status_last"))
        install(fake)
        client = make_client()
        async with client:
            out = await copy_or_move(
                client, operation="copy", ids=[12, 99], folder_ids=None, destination_id=14
            )
        assert fake.one(FILE, "copy").params == {
            "target_folder_id": 14,
            "item_id": [12],
            "folder_id": [],
            "action": "skip",
        }
        assert [c.params for c in fake.of(INFO, "get_status")] == [{"id": [5]}, {"id": [5]}]
        assert out.splitlines()[0] == (
            "Copied 1 item(s) to /mcp-spec-capture/dest (personal space): 1 of 1 processed, "
            "0 skipped (already there), 0 overwritten."
        )
        assert "Not found: 99" in out

    @respx.mock
    async def test_skip_counted(self) -> None:
        fake = FakePhotos().on(ITEM, "get", 2, _items(12)).on(FOLDER, "get", 2, _DEST)
        fake.on(FILE, "copy", 1, captured("bg-copy-again-skip"))
        fake.on(INFO, "get_status", 1, captured("bg-copy-again-status"))
        install(fake)
        client = make_client()
        async with client:
            out = await copy_or_move(
                client, operation="copy", ids=[12], folder_ids=None, destination_id=14
            )
        # DSM's completion counts the skipped item (captured: completion 1, skip 1), so
        # the headline mustn't say it was copied (rc4 live test).
        assert out.splitlines()[0] == (
            "Nothing was copied to /mcp-spec-capture/dest (personal space) (1 item(s) "
            "requested): 1 of 1 processed, 1 skipped (already there), 0 overwritten."
        )

    @pytest.mark.parametrize(
        ("status", "line"),
        [
            (
                {"completion": 3, "total": 3, "skip": 1},
                "Move of 3 item(s) to /d finished: 3 of 3 processed, 1 skipped (already there), "
                "0 overwritten.",
            ),
            (
                {"completion": 2, "total": 2, "skip": 1, "error": 1},
                "Nothing was moved to /d (2 item(s) requested): 2 of 2 processed, 1 skipped "
                "(already there), 0 overwritten, 1 failed.",
            ),
            (
                {"completion": 2, "total": 2},
                "Moved 2 item(s) to /d: 2 of 2 processed, 0 skipped (already there), "
                "0 overwritten.",
            ),
        ],
        ids=["some-skipped", "none-moved", "all-moved"],
    )
    def test_finished_headline(self, status: dict[str, Any], line: str) -> None:
        n = status["total"]
        assert tasks._finished_line("move", f"{n} item(s)", "/d", status) == line

    @respx.mock
    async def test_timeout_hands_off(self) -> None:
        fake = FakePhotos().on(ITEM, "get", 2, _items(12)).on(FOLDER, "get", 2, _DEST)
        fake.on(FILE, "move", 1, captured("bg-move"))
        install(fake)
        client = make_client()
        async with client:
            out = await copy_or_move(
                client, operation="move", ids=[12], folder_ids=None, destination_id=14, timeout=0
            )
        assert "Still moving on the NAS (0 of 1 processed). Handle: photos:6" in out
        assert not fake.of(INFO)

    @respx.mock
    async def test_no_answer_hands_off(self) -> None:
        fake = FakePhotos().on(ITEM, "get", 2, _items(12)).on(FOLDER, "get", 2, _DEST)
        fake.on(FILE, "copy", 1, captured("bg-copy"))

        def boom(_p: dict[str, Any]) -> httpx.Response:
            raise httpx.ReadTimeout("slow")

        fake.on(INFO, "get_status", 1, boom)
        install(fake)
        client = make_client()
        async with client:
            out = await copy_or_move(
                client, operation="copy", ids=[12], folder_ids=None, destination_id=14
            )
        assert "didn't answer a status check (ReadTimeout)" in out
        assert "photos:5" in out

    @respx.mock
    @pytest.mark.parametrize(
        ("reply", "shown"),
        [
            (httpx.Response(504, text="<html>Gateway Timeout</html>"),
             "The NAS, or a proxy in front of it, answered a status check with an error "
             "(HTTP 504); the task is most likely still copying."),
            # #325: a status URL is short, so a 414 comes from a proxy too.
            (httpx.Response(414, text="<html>Too long</html>"),
             "The NAS, or a proxy in front of it, answered a status check with an error "
             "(HTTP 414); the task is most likely still copying."),
            (httpx.Response(200, text="<html>Sign in</html>", headers=HTML),
             "The NAS's status reply couldn't be read (not a DSM reply; a proxy or captive "
             "portal may be answering); the task is most likely still copying."),
        ],
    )  # fmt: skip
    async def test_proxy_error_hands_off(self, reply: httpx.Response, shown: str) -> None:
        """#282: a proxy's 502/504 or login page on a status read is how a proxy reports a
        stall; the task is handed off, not lost or reported as failed."""
        fake = FakePhotos().on(ITEM, "get", 2, _items(12)).on(FOLDER, "get", 2, _DEST)
        fake.on(FILE, "copy", 1, captured("bg-copy")).on(INFO, "get_status", 1, lambda _p: reply)
        install(fake)
        client = make_client()
        async with client:
            out = await copy_or_move(
                client, operation="copy", ids=[12], folder_ids=None, destination_id=14
            )
        assert out == (
            f"Copy of 1 item(s) to /mcp-spec-capture/dest (personal space): {shown} "
            "Handle: photos:5 — check with photo_task."
        )

    @respx.mock
    async def test_relogin_proxy_error_hands_off(self) -> None:
        """#321: a session error on the status read, then a proxy 502 on the re-login,
        used to stop the task as if DSM had answered "Invalid session"."""
        fake = FakePhotos().on(ITEM, "get", 2, _items(12)).on(FOLDER, "get", 2, _DEST)
        fake.on(FILE, "copy", 1, captured("bg-copy")).error(INFO, "get_status", 1, 119)
        install(fake)
        client = make_client()

        async def reauth() -> None:
            raise DsmHttpError("SYNO.API.Auth/login: DSM answered HTTP 502.", 502)

        client.set_re_auth_callback(reauth)
        async with client:
            out = await copy_or_move(
                client, operation="copy", ids=[12], folder_ids=None, destination_id=14
            )
        assert "answered a status check with an error (HTTP 502)" in out
        assert "photos:5" in out
        assert not fake.of(INFO, "abort_task")

    @respx.mock
    @pytest.mark.parametrize("abort_ok", [True, False])
    async def test_dsm_error_on_status_stops_the_task(self, abort_ok: bool) -> None:
        """QA R1: a DSM error code on a status read lost the handle and left the task
        running. It stops the task, as File Station's poll_task, and says so."""
        fake = FakePhotos().on(ITEM, "get", 2, _items(12)).on(FOLDER, "get", 2, _DEST)
        fake.on(FILE, "copy", 1, captured("bg-copy")).error(INFO, "get_status", 1, 105)
        if abort_ok:
            fake.on(INFO, "abort_task", 1, {})
        else:
            fake.error(INFO, "abort_task", 1, 117)
        install(fake)
        client = make_client()
        async with client:
            with pytest.raises(ToolError) as exc:
                await copy_or_move(
                    client, operation="copy", ids=[12], folder_ids=None, destination_id=14
                )
        assert fake.one(INFO, "abort_task").params == {"id": [5]}
        err = _error(exc)
        assert err["code"] == "permission_denied"
        head = "Copy photos failed (DSM error 105): Permission denied. "
        if abort_ok:
            assert err["message"] == (
                head + "The task was stopped on the NAS; what was already done stays done."
            )
        else:
            assert err["message"] == (
                head + "Stopping it failed, so it may still be running: photos:5 "
                "(check with photo_task)."
            )

    @respx.mock
    async def test_cancel_stops_the_task(self) -> None:
        """QA R1: a canceled call (a client's own timeout) left the task running."""
        fake = FakePhotos().on(ITEM, "get", 2, _items(12)).on(FOLDER, "get", 2, _DEST)
        fake.on(FILE, "copy", 1, captured("bg-copy"))
        fake.on(INFO, "get_status", 1, captured("bg-copy-status")).on(INFO, "abort_task", 1, {})
        install(fake)
        client = make_client()
        async with client:
            call = asyncio.ensure_future(
                copy_or_move(client, operation="copy", ids=[12], folder_ids=None, destination_id=14)
            )
            while not fake.of(INFO, "get_status"):
                await asyncio.sleep(0)
            call.cancel()
            with pytest.raises(asyncio.CancelledError):
                await call
        assert fake.one(INFO, "abort_task").params == {"id": [5]}

    @pytest.mark.parametrize("operation", ["copy", "move", "delete"])
    @respx.mock
    async def test_a_call_canceled_during_the_start_stops_the_task(
        self, operation: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """#394 C3: DSM had started the task, but its ID hadn't arrived, so nothing stopped it."""
        fake = FakePhotos().on(ITEM, "get", 2, _items(12)).on(FOLDER, "get", 2, _DEST)
        fake.on(FILE, operation, 1, captured("bg-copy")).on(INFO, "abort_task", 1, {})
        install(fake)
        client = make_client()
        sent, release = asyncio.Event(), asyncio.Event()
        real = client.request

        async def held(api: str, method: str, *args: Any, **kwargs: Any) -> Any:
            answer = await real(api, method, *args, **kwargs)
            if method == operation:
                sent.set()
                await release.wait()
            return answer

        monkeypatch.setattr(client, "request", held)
        async with client, asyncio.timeout(5):
            call = asyncio.ensure_future(
                delete_photos(client, ids=[12])
                if operation == "delete"
                else copy_or_move(client, operation=operation, ids=[12], destination_id=14)
            )
            await sent.wait()
            call.cancel()
            await asyncio.sleep(0)
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await call
        assert fake.one(INFO, "abort_task").params == {"id": [5]}
        assert not fake.of(INFO, "get_status")

    @respx.mock
    async def test_a_stop_dsm_never_answers_is_cut_off(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A canceled call waits for the stop, shielded, so it has a limit of its own."""
        monkeypatch.setattr(tasks, "REQUEST_WAIT", 0.01)

        class Silent:
            async def call(self, *args: Any, **kwargs: Any) -> Any:
                await asyncio.sleep(60)

        async with asyncio.timeout(5):
            assert await tasks._abort(Silent(), 5) is False  # type: ignore[arg-type]
        assert "Couldn't stop Photos task 5: TimeoutError" in caplog.text

    @respx.mock
    async def test_unexpected_status_reply_hands_off(self) -> None:
        """Any other unexpected answer hands the task off rather than losing it."""
        fake = FakePhotos().on(ITEM, "get", 2, _items(12)).on(FOLDER, "get", 2, _DEST)
        fake.on(FILE, "copy", 1, captured("bg-copy")).on(INFO, "get_status", 1, {"list": [7]})
        install(fake)
        client = make_client()
        async with client:
            out = await copy_or_move(
                client, operation="copy", ids=[12], folder_ids=None, destination_id=14
            )
        assert out == (
            "Copy of 1 item(s) to /mcp-spec-capture/dest (personal space): The NAS's status "
            "reply couldn't be read (TypeError); the task is most likely still copying. "
            "Handle: photos:5 — check with photo_task."
        )
        assert not fake.of(INFO, "abort_task")

    @respx.mock
    async def test_failed_items_listed(self) -> None:
        done = captured("bg-copy-status_last")
        done["list"][0]["error"] = 1
        fake = FakePhotos().on(ITEM, "get", 2, _items(12)).on(FOLDER, "get", 2, _DEST)
        fake.on(FILE, "copy", 1, captured("bg-copy")).on(INFO, "get_status", 1, done)
        fake.on(
            INFO,
            "get_error_detail",
            1,
            {"list": [{"type": "item", "id": 12, "reason": "not_existed"}]},
        )
        install(fake)
        client = make_client()
        async with client:
            out = await copy_or_move(
                client, operation="copy", ids=[12], folder_ids=None, destination_id=14
            )
        assert "1 failed" in out and "item 12: not_existed" in out
        assert fake.one(INFO, "get_error_detail").params == {"id": 5}

    @respx.mock
    async def test_cross_space_goes_to_the_source_api(self) -> None:
        """Through the destination's API DSM can't find the items (verified on 7.2.2)."""
        fake = FakePhotos().on(ITEM, "get", 2, _items(12))
        fake.on("SYNO.FotoTeam.Browse.Folder", "get", 2, {"folder": {"id": 17, "name": "/team"}})
        # A task that's already done when started: no status poll needed.
        fake.on(FILE, "copy", 1, {"task_info": captured("bg-copy-status_last")["list"][0]})
        install(fake)
        client = make_client()
        async with client:
            out = await copy_or_move(
                client,
                operation="copy",
                ids=[12],
                folder_ids=None,
                destination_path="/team",
                dest_space="shared",
            )
        params = fake.one(FILE, "copy").params
        assert json.loads(params["extra_info"]) == {
            "version": 2,
            "source_library": "personal_space",
        }
        assert params["target_folder_id"] == 17
        assert "to /team (Shared Space)" in out

    async def test_move_out_of_shared_space_refused(self) -> None:
        with pytest.raises(ToolError) as exc:
            await copy_or_move(
                make_client(),
                operation="move",
                ids=[1],
                folder_ids=None,
                destination_path="/",
                space="shared",
                dest_space="personal",
            )
        assert "copy_photos" in _error(exc)["suggestion"]

    @respx.mock
    async def test_folders_and_root_refused(self) -> None:
        fake = FakePhotos().on(FOLDER, "get", 2, captured("folder-get-root"))
        install(fake)
        client = make_client()
        async with client:
            with pytest.raises(ToolError) as exc:
                await copy_or_move(
                    client, operation="copy", ids=None, folder_paths=["/"], destination_path="/"
                )
        assert _error(exc)["param"] == "folder_paths"

    @pytest.mark.parametrize(
        ("kwargs", "param"),
        [
            ({"ids": None, "folder_ids": None}, "ids"),
            ({"ids": [1], "folder_ids": None, "on_conflict": "replace"}, "on_conflict"),
            ({"ids": [1], "folder_ids": None, "dest_space": "team"}, "space"),
            ({"ids": None, "folder_paths": [f"/f{i}" for i in range(1001)]}, "folder_paths"),
        ],
    )
    async def test_refusals(self, kwargs: dict[str, Any], param: str) -> None:
        with pytest.raises(ToolError) as exc:
            await copy_or_move(make_client(), operation="copy", destination_path="/", **kwargs)
        assert _error(exc)["param"] == param

    async def test_delete_folders_capped(self) -> None:
        """Each folder costs a lookup, so the list is capped like ID lists (#272's QA)."""
        with pytest.raises(ToolError) as exc:
            await delete_photo_folders(make_client(), folder_paths=[f"/f{i}" for i in range(1001)])
        assert _error(exc)["param"] == "folder_paths"


class TestDeletes:
    @respx.mock
    async def test_delete_items_with_recycle_bin(self) -> None:
        fake = FakePhotos().on(ITEM, "get", 2, _items(25))
        fake.on(FILE, "delete", 1, captured("fav191_bg-delete"))
        fake.on(INFO, "get_status", 1, captured("fav191_bg-delete-status"))
        fake.on("SYNO.Foto.Setting.Admin", "get", 1, captured("qa1_setting-admin-get", CAPTURE_191))
        install(fake)
        client = make_client(CAPTURE_191)
        async with client:
            out = await delete_photos(client, ids=[25, 26])
        assert fake.one(FILE, "delete").params == {"item_id": [25], "folder_id": []}
        assert out.splitlines()[0] == (
            "Deleted 1 item(s) in the personal space; they're in the recycle bin of the share "
            "that holds the space."
        )
        assert "Not found: 26" in out

    @respx.mock
    async def test_recycle_setting_unanswered_keeps_the_result(self) -> None:
        """QA R1: a finished delete became an error when the setting read timed out."""

        def boom(_p: dict[str, Any]) -> httpx.Response:
            raise httpx.ReadTimeout("slow")

        fake = FakePhotos().on(ITEM, "get", 2, _items(25))
        fake.on(FILE, "delete", 1, captured("fav191_bg-delete"))
        fake.on(INFO, "get_status", 1, captured("fav191_bg-delete-status"))
        fake.on("SYNO.Foto.Setting.Admin", "get", 1, boom)
        install(fake)
        client = make_client(CAPTURE_191)
        async with client:
            out = await delete_photos(client, ids=[25])
        assert out.splitlines()[0] == (
            "Deleted 1 item(s) in the personal space; they're in the recycle bin of the share "
            "that holds the space, if it has one."
        )

    @respx.mock
    async def test_shared_space_without_recycle_bin(self) -> None:
        fake = FakePhotos().on("SYNO.FotoTeam.Browse.Item", "get", 2, _items(25))
        fake.on("SYNO.FotoTeam.BackgroundTask.File", "delete", 1, captured("fav191_bg-delete"))
        fake.on(INFO, "get_status", 1, captured("fav191_bg-delete-status"))
        fake.on("SYNO.Foto.Setting.Admin", "get", 1, captured("qa1_setting-admin-get", CAPTURE_191))
        install(fake)
        client = make_client(CAPTURE_191)
        async with client:
            out = await delete_photos(client, ids=[25], space="shared")
        assert "deleted permanently: that share has no recycle bin" in out

    @respx.mock
    async def test_134_has_no_recycle_flags(self) -> None:
        fake = FakePhotos().on(ITEM, "get", 2, _items(25))
        fake.on(FILE, "delete", 1, captured("fav191_bg-delete"))
        fake.on(INFO, "get_status", 1, captured("fav191_bg-delete-status"))
        fake.on("SYNO.Foto.Setting.Admin", "get", 1, captured("qa1_setting-admin-get"))
        install(fake)
        client = make_client()
        async with client:
            out = await delete_photos(client, ids=[25])
        assert "if it has one" in out

    @respx.mock
    async def test_nothing_sent_for_unknown_ids(self) -> None:
        fake = FakePhotos().on(ITEM, "get", 2, {"list": []})
        install(fake)
        client = make_client()
        async with client:
            out = await delete_photos(client, ids=[1])
        assert out.startswith("Nothing deleted")
        assert not fake.of(FILE)

    @respx.mock
    async def test_delete_folders(self) -> None:
        fake = FakePhotos().on(FOLDER, "get", 2, captured("folder-get-by-name"))
        fake.on(ITEM, "count", 1, {"count": 4321})
        fake.on(FILE, "delete", 1, captured("fav191_bg-delete"))
        fake.on(INFO, "get_status", 1, captured("fav191_bg-delete-status"))
        fake.on("SYNO.Foto.Setting.Admin", "get", 1, captured("qa1_setting-admin-get"))
        install(fake)
        client = make_client()
        async with client:
            out = await delete_photo_folders(client, folder_paths=["/mcp-spec-capture"])
        assert fake.one(FILE, "delete").params == {"item_id": [], "folder_id": [10]}
        assert out.startswith("Deleted /mcp-spec-capture (4,321 item(s) directly in it)")

    @respx.mock
    async def test_several_folders_are_listed_one_a_line(self) -> None:
        """#693: a folder named "a, b" can't read as two folders, so several are named by their
        count and listed last, one a line."""
        ids = {"/a, b": 10, "/c": 11}

        def folder(params: dict[str, Any]) -> dict[str, Any]:
            data = captured("folder-get-by-name")
            data["folder"].update(id=ids[params["name"]], name=params["name"])
            return {"success": True, "data": data}

        fake = FakePhotos().on(FOLDER, "get", 2, folder)
        fake.on(ITEM, "count", 1, {"count": 2})
        fake.on(FILE, "delete", 1, captured("fav191_bg-delete"))
        fake.on(INFO, "get_status", 1, captured("fav191_bg-delete-status"))
        fake.on("SYNO.Foto.Setting.Admin", "get", 1, captured("qa1_setting-admin-get"))
        install(fake)
        client = make_client()
        async with client:
            out = await delete_photo_folders(client, folder_paths=["/a, b", "/c"])
        assert out.startswith("Deleted 2 folders (listed last)"), out
        assert out.endswith(
            "The folders:\n  '/a, b' (2 item(s) directly in it)\n  /c (2 item(s) directly in it)"
        ), out

    @respx.mock
    async def test_one_folder_holding_a_comma_is_quoted(self) -> None:
        """Pre-QA r1 on #693: one folder stays inline, quoted when it holds ", "."""
        ids = {"/a, b": 10, "/c": 11}

        def folder(params: dict[str, Any]) -> dict[str, Any]:
            data = captured("folder-get-by-name")
            data["folder"].update(id=ids[params["name"]], name=params["name"])
            return {"success": True, "data": data}

        fake = FakePhotos().on(FOLDER, "get", 2, folder)
        fake.on(ITEM, "count", 1, {"count": 2})
        fake.on(FILE, "delete", 1, captured("fav191_bg-delete"))
        fake.on(INFO, "get_status", 1, captured("fav191_bg-delete-status"))
        fake.on("SYNO.Foto.Setting.Admin", "get", 1, captured("qa1_setting-admin-get"))
        install(fake)
        client = make_client()
        async with client:
            out = await delete_photo_folders(client, folder_paths=["/a, b"])
        assert out.startswith("Deleted '/a, b' (2 item(s) directly in it)"), out
        assert "The folders" not in out, out

    @pytest.mark.parametrize(
        ("kwargs", "looked_up"),
        [
            ({"folder_paths": ["2024"]}, {"name": "/2024"}),
            ({"folder_paths": ["/2024"]}, {"name": "/2024"}),
            ({"folder_ids": [2024]}, {"id": 2024}),
        ],
    )
    @respx.mock
    async def test_a_path_of_digits_is_that_path_and_an_id_that_id(
        self, kwargs: dict[str, Any], looked_up: dict[str, Any]
    ) -> None:
        """#617 (pre-QA on #615): `folders=["2024"]`, meant as /2024, was folder ID 2024. A
        path of digits is that path; an ID comes in folder_ids."""
        fake = FakePhotos().on(FOLDER, "get", 2, captured("folder-get-by-name"))
        fake.on(ITEM, "count", 1, {"count": 1})
        fake.on(FILE, "delete", 1, captured("fav191_bg-delete"))
        fake.on(INFO, "get_status", 1, captured("fav191_bg-delete-status"))
        fake.on("SYNO.Foto.Setting.Admin", "get", 1, captured("qa1_setting-admin-get"))
        install(fake)
        client = make_client()
        async with client:
            await delete_photo_folders(client, **kwargs)
        assert fake.one(FOLDER, "get").params == looked_up

    async def test_a_folder_id_and_path_together_are_refused(self) -> None:
        with pytest.raises(ToolError) as exc:
            await copy_or_move(
                make_client(),
                operation="copy",
                ids=[1],
                destination_id=5,
                destination_path="/x",
            )
        err = json.loads(str(exc.value)[str(exc.value).index("{") :])["error"]
        assert (err["code"], err["param"]) == ("invalid_parameter", "destination_id")
        assert "pass destination_id or destination_path, not both." in err["message"]

    @respx.mock
    async def test_delete_root_refused(self) -> None:
        install(FakePhotos().on(FOLDER, "get", 2, captured("folder-get-root")))
        client = make_client()
        async with client:
            with pytest.raises(ToolError):
                await delete_photo_folders(client, folder_paths=["/"])

    @respx.mock
    async def test_803_is_permission_denied(self) -> None:
        fake = FakePhotos().on("SYNO.FotoTeam.Browse.Item", "get", 2, _items(5))
        fake.error("SYNO.FotoTeam.BackgroundTask.File", "delete", 1, 803)
        install(fake)
        client = make_client()
        async with client:
            with pytest.raises(ToolError) as exc:
                await delete_photos(client, ids=[5], space="shared")
        assert _error(exc)["code"] == "permission_denied"


class TestPhotoTask:
    def test_parse_handle(self) -> None:
        assert parse_handle("Op", " `photos:14`. ") == 14
        with pytest.raises(ToolError):
            parse_handle("Op", "delete:FileStation_1")

    @pytest.mark.parametrize("handle", ["photos:\uff15", "photos:\u0665", "photos:\u00b2"])
    def test_parse_handle_takes_ascii_digits_only(self, handle: str) -> None:
        """A fullwidth or Arabic-Indic digit isn't task 5 (as #272's album IDs)."""
        with pytest.raises(ToolError) as exc:
            parse_handle("Op", handle)
        assert _error(exc)["param"] == "handle"

    @respx.mock
    async def test_status_quotes_a_target_holding_its_separators(self) -> None:
        """#700: the target folder is followed by ": <status>" (and " (Shared Space)"), so a
        folder named "/x: done" or "/x (Shared Space)" read as the line's own."""
        fake = FakePhotos().on(INFO, "get_status", 1, captured("bg-copy-status"))
        fake.on(FOLDER, "get", 2, {"folder": {"id": 14, "name": "/x: done", "parent": 10}})
        install(fake)
        client = make_client()
        async with client:
            out = await photo_task(client, handle="photos:5")
        assert out.startswith("photos:5 copy to '/x: done': processing"), out

    @respx.mock
    async def test_status(self) -> None:
        fake = FakePhotos().on(INFO, "get_status", 1, captured("bg-copy-status"))
        fake.on(FOLDER, "get", 2, _DEST)
        install(fake)
        client = make_client()
        async with client:
            out = await photo_task(client, handle="photos:5")
        assert out.startswith(
            "photos:5 copy to /mcp-spec-capture/dest: processing, 0 of 1 processed"
        )
        assert "running" in out

    @respx.mock
    async def test_stop_unknown_is_not_found(self) -> None:
        install(FakePhotos().error(INFO, "abort_task", 1, 117))
        client = make_client()
        async with client:
            with pytest.raises(ToolError) as exc:
                await photo_task(client, handle="photos:999999", action="stop")
        assert _error(exc)["code"] == "not_found"
        assert "photo_task without a handle" in str(_error(exc)["suggestion"])

    @respx.mock
    async def test_stop(self) -> None:
        fake = FakePhotos().on(INFO, "abort_task", 1, {})
        fake.on(INFO, "get_status", 1, captured("bg-copy-status_last"))
        fake.on(FOLDER, "get", 2, _DEST)
        install(fake)
        client = make_client()
        async with client:
            out = await photo_task(client, handle="photos:5", action="stop")
        assert fake.one(INFO, "abort_task").params == {"id": [5]}
        assert "Stop requested" in out

    @respx.mock
    @pytest.mark.parametrize("action", ["stop", "status"])
    async def test_dsm_error_on_status_after_stop_says_it_was_sent(self, action: str) -> None:
        """#323: a stop DSM accepted, then a DSM error reading the status, read as a
        failed stop. The error now says the stop was sent (only for a stop)."""
        fake = FakePhotos().on(INFO, "abort_task", 1, {}).error(INFO, "get_status", 1, 105)
        install(fake)
        client = make_client()
        async with client:
            with pytest.raises(ToolError) as exc:
                await photo_task(client, handle="photos:5", action=action)
        err = _error(exc)
        assert err["code"] == "permission_denied"
        sent = "The stop was requested; its status couldn't be read." in err["message"]
        assert sent is (action == "stop")
        assert len(fake.of(INFO, "abort_task")) == (1 if action == "stop" else 0)

    @respx.mock
    async def test_list_and_clear(self) -> None:
        listed = captured("bg-list-user-task")
        fake = FakePhotos().on(INFO, "list_user_task", 1, listed, listed, {"list": []})
        fake.on(FOLDER, "get", 2, _DEST).on(INFO, "clear_completed_task", 1, {})
        install(fake)
        client = make_client()
        async with client:
            table = await photo_task(client)
            cleared = await photo_task(client, action="clear")
        assert "photos:1" in table and "copy" in table
        assert cleared == f"Removed {len(listed['list'])} finished task(s) from the list."

    @respx.mock
    async def test_list_separates_thousands(self) -> None:
        listed = captured("bg-list-user-task")
        listed["list"][0].update(completion=1500, total=12000)
        fake = FakePhotos().on(INFO, "list_user_task", 1, listed)
        fake.on(FOLDER, "get", 2, _DEST)
        install(fake)
        client = make_client()
        async with client:
            table = await photo_task(client)
        assert "1,500/12,000" in table

    @respx.mock
    @pytest.mark.parametrize(
        ("reply", "code", "detail", "retryable"),
        [
            (httpx.ReadTimeout("slow"), "timeout",
             "DSM didn't answer the status request (ReadTimeout: slow).", True),
            (httpx.Response(502, text="<html>Bad Gateway</html>"), "unavailable",
             f"{INFO}/get_status: DSM answered HTTP 502.", True),
            (httpx.Response(403, text="<html>Forbidden</html>"), "unavailable",
             f"{INFO}/get_status: DSM answered HTTP 403.", False),
            # A 414 comes from a proxy too: a status URL is short (#325).
            (httpx.Response(414, text="<html>Too long</html>"), "unavailable",
             f"{INFO}/get_status: DSM rejected the request with HTTP 414 (Request-URI Too "
             "Large).", False),
            (httpx.Response(200, text="<html>Sign in</html>", headers=HTML),
             "unavailable",
             f"{INFO}/get_status: the answer wasn't a DSM reply (Content-Type text/html).", True),
        ],
    )  # fmt: skip
    @pytest.mark.parametrize("action", ["status", "stop"])
    async def test_status_read_fails_names_the_handle(
        self, action: str, reply: Any, code: str, detail: str, retryable: bool
    ) -> None:
        """#282: a status read with no answer was a raw ReadTimeout; a proxy's 502 or page
        gave a generic error with no handle, and after a stop didn't say it was sent."""

        def answer(_p: dict[str, Any]) -> httpx.Response:
            if isinstance(reply, Exception):
                raise reply
            return reply  # type: ignore[no-any-return]

        fake = FakePhotos().on(INFO, "abort_task", 1, {}).on(INFO, "get_status", 1, answer)
        install(fake)
        client = make_client()
        async with client:
            with pytest.raises(ToolError) as exc:
                await photo_task(client, handle="photos:5", action=action)
        err = _error(exc)
        note = " The stop was requested; its status couldn't be read." if action == "stop" else ""
        assert err["code"] == code
        assert err["message"] == f"Photo task failed for `photos:5`: {detail}{note}"
        # #848: a stop DSM accepted isn't sent again blindly.
        assert err["retryable"] is (retryable and action == "status")
        assert (err["param"], err["value"]) == ("handle", "photos:5")
        assert err["suggestion"].endswith(
            "Call photo_task with this handle to see whether the task is still running."
        )
        assert "Reduce the size" not in err["suggestion"]
        if "DSM reply" in detail:  # the error's own hint comes first, as in file_task
            assert "reverse proxy" in err["suggestion"]
        assert err["suggestion"].startswith(SHORT_REQUEST_414) is ("414" in detail)  # #929
        assert len(fake.of(INFO, "abort_task")) == (action == "stop")

    @pytest.mark.parametrize(
        ("login", "advice"),
        [
            (DsmHttpError("bad gateway", 502, suggestion="Try again shortly."),
             "Check the task before sending another stop. Call photo_task"),
            (_keyring_gave_nothing(),
             "Check the task before sending another stop. If it keeps happening, run setup. "
             "Call photo_task"),
            (AuthenticationError("Refused.", suggestion="Check username and password."),
             "Check username and password. Once that's fixed, call photo_task"),
            (None, "Call photo_task"),
        ],
        ids=["a proxy", "the keyring", "refused credentials", "an expired session that stays"],
    )  # fmt: skip
    @respx.mock
    async def test_a_stop_dsm_accepted_is_checked_before_another(
        self, login: Exception | None, advice: str
    ) -> None:
        """#848: the status read after an accepted stop meets an expired session."""
        expired = httpx.Response(200, json={"success": False, "error": {"code": 119}})
        fake = FakePhotos().on(INFO, "abort_task", 1, {})
        install(fake.on(INFO, "get_status", 1, lambda _p: expired))

        async def log_in() -> None:
            if login is not None:
                raise login
            client.sid = "new"

        client = make_client()
        client.set_re_auth_callback(log_in)
        async with client:
            with pytest.raises(ToolError) as exc:
                await photo_task(client, handle="photos:5", action="stop")
        err = _error(exc)
        assert "The stop was requested; its status couldn't be read." in err["message"]
        assert err["retryable"] is False
        assert "Try again shortly" not in err["suggestion"]
        assert advice in err["suggestion"]

    @respx.mock
    @pytest.mark.parametrize(
        ("failure", "detail", "note"),
        [
            (httpx.ReadTimeout("slow"), "DSM didn't answer the stop request (ReadTimeout: slow).",
             "The stop may or may not have taken effect."),
            (httpx.ConnectError("refused"),
             "DSM couldn't be reached for the stop request (ConnectError: refused).",
             "Nothing was stopped."),
        ],
    )  # fmt: skip
    async def test_stop_request_without_answer(
        self, failure: Exception, detail: str, note: str
    ) -> None:
        """A refused connection never sent the stop; a timeout may have."""

        def boom(_p: dict[str, Any]) -> httpx.Response:
            raise failure

        fake = FakePhotos().on(INFO, "abort_task", 1, boom)
        install(fake)
        client = make_client()
        async with client:
            with pytest.raises(ToolError) as exc:
                await photo_task(client, handle="photos:5", action="stop")
        assert _error(exc)["message"] == f"Photo task failed for `photos:5`: {detail} {note}"
        assert _error(exc)["retryable"] is (note == "Nothing was stopped.")  # #848
        assert not fake.of(INFO, "get_status")

    @respx.mock
    async def test_folder_name_unreadable_keeps_the_status(self) -> None:
        """The status is in hand; only the target folder's name lookup failed."""

        def boom(_p: dict[str, Any]) -> httpx.Response:
            raise httpx.ReadTimeout("slow")

        fake = FakePhotos().on(INFO, "get_status", 1, captured("bg-copy-status"))
        fake.on(FOLDER, "get", 2, boom)
        install(fake)
        client = make_client()
        async with client:
            out = await photo_task(client, handle="photos:5")
        assert out.startswith("photos:5 copy to folder 14: processing, 0 of 1 processed")

    @respx.mock
    async def test_list_stops_folder_lookups_after_no_answer(self) -> None:
        """On a stalled NAS, listing N tasks waited out N folder lookups in turn."""
        listed = captured("bg-list-user-task")
        first = listed["list"][0]
        listed["list"] = [first, {**first, "id": int(first["id"]) + 1}]

        def boom(_p: dict[str, Any]) -> httpx.Response:
            raise httpx.ReadTimeout("slow")

        fake = FakePhotos().on(INFO, "list_user_task", 1, listed).on(FOLDER, "get", 2, boom)
        install(fake)
        client = make_client()
        async with client:
            table = await photo_task(client)
        assert len(fake.of(FOLDER, "get")) == 1
        folder_id = first["target_folder"]["id"]
        assert table.count(f"folder {folder_id}") == 2

    @respx.mock
    async def test_failed_items_unreadable(self) -> None:
        def boom(_p: dict[str, Any]) -> httpx.Response:
            raise httpx.ReadTimeout("slow")

        fake = FakePhotos().on(INFO, "get_status", 1, _done_with_error())
        fake.on(FOLDER, "get", 2, _DEST).on(INFO, "get_error_detail", 1, boom)
        install(fake)
        client = make_client()
        async with client:
            out = await photo_task(client, handle="photos:5")
        assert out.endswith(
            "  (couldn't read the failed items: DSM didn't answer, ReadTimeout; "
            "photo_task with photos:5 lists them)"
        )

    @respx.mock
    @pytest.mark.parametrize(
        ("stalled", "failure", "message"),
        [
            (
                "clear_completed_task",
                httpx.ConnectError("refused"),
                "DSM couldn't be reached for the clear request (ConnectError: refused). "
                "Nothing was removed.",
            ),
            (
                "list_user_task",
                httpx.RemoteProtocolError("dropped"),
                "DSM lost the connection during the list request (RemoteProtocolError: dropped). "
                "Nothing was removed.",
            ),
            (
                "clear_completed_task",
                httpx.ReadError("reset"),
                "DSM lost the connection during the clear request (ReadError: reset). "
                "The finished tasks may or may not have been removed.",
            ),
        ],
    )
    async def test_a_clear_names_the_request_that_failed(
        self, stalled: str, failure: Exception, message: str
    ) -> None:
        """Pre-QA r1 on #638: a connection never opened removed nothing; one lost during the
        clear may have."""

        def boom(_p: dict[str, Any]) -> httpx.Response:
            raise failure

        fake = FakePhotos().on(INFO, "list_user_task", 1, {"list": []})
        fake.on(INFO, "clear_completed_task", 1, {}).on(INFO, stalled, 1, boom)
        install(fake)
        client = make_client()
        async with client:
            with pytest.raises(ToolError) as exc:
                await photo_task(client, action="clear")
        err = _error(exc)
        assert err["message"] == f"Photo task failed: {message}"
        assert (err["code"], err["retryable"]) == ("unavailable", True)

    @respx.mock
    @pytest.mark.parametrize(
        ("failing", "note"),
        [
            ("list_user_task", "Nothing was removed."),
            ("clear_completed_task", "The finished tasks may or may not have been removed."),
        ],
    )
    async def test_a_proxys_502_on_a_clear_request_says_what_was_removed(
        self, failing: str, note: str
    ) -> None:
        """Pre-QA r2 on #638: a proxy's 502 is how it reports the same stall (#282)."""
        fake = FakePhotos().on(INFO, "list_user_task", 1, {"list": []})
        fake.on(INFO, "clear_completed_task", 1, {})
        fake.on(INFO, failing, 1, lambda _p: httpx.Response(502, text="bad gateway"))
        install(fake)
        client = make_client()
        async with client:
            with pytest.raises(ToolError) as exc:
                await photo_task(client, action="clear")
        err = _error(exc)
        request = "list" if failing == "list_user_task" else "clear"
        assert err["message"] == (
            f"Photo task failed: the {request} request got no usable answer "
            f"(SYNO.Foto.BackgroundTask.Info/{failing}: DSM answered HTTP 502). {note}"
        ), err
        assert (err["code"], err["retryable"]) == ("unavailable", True)

    @respx.mock
    async def test_a_414_on_the_clear_request_removed_nothing(self) -> None:
        """A 414 is refused before anything acts on it (#325), so nothing was removed."""
        fake = FakePhotos().on(INFO, "list_user_task", 1, {"list": []})
        fake.on(INFO, "clear_completed_task", 1, lambda _p: httpx.Response(414, text="x"))
        install(fake)
        client = make_client()
        async with client:
            with pytest.raises(ToolError) as exc:
                await photo_task(client, action="clear")
        err = _error(exc)
        assert err["message"].startswith(
            "Photo task failed: the clear request got no usable answer ("
        ), err
        assert err["message"].endswith(". Nothing was removed."), err
        # Pre-QA r11: retrying can't change a proxy's refusal, and a 414's own advice (make
        # the request smaller) doesn't fit this short request.
        assert err["retryable"] is False, err
        assert "busy" not in err["suggestion"] and "smaller" not in err["suggestion"], err

    @respx.mock
    @pytest.mark.parametrize("failing", ["list_user_task", "clear_completed_task"])
    async def test_a_proxys_403_on_a_clear_request_isnt_retryable(self, failing: str) -> None:
        """Pre-QA r11 on #638: the clear dropped the error's own flag and advice, so a proxy's
        403 read as retryable, a busy NAS; the stop keeps them (_request_failed)."""
        fake = FakePhotos().on(INFO, "list_user_task", 1, {"list": []})
        fake.on(INFO, "clear_completed_task", 1, {})
        fake.on(INFO, failing, 1, lambda _p: httpx.Response(403, text="forbidden"))
        install(fake)
        client = make_client()
        async with client:
            with pytest.raises(ToolError) as exc:
                await photo_task(client, action="clear")
        err = _error(exc)
        assert err["retryable"] is False, err
        assert "mcp-synology check" in err["suggestion"], err  # the proxy error's own advice

    @respx.mock
    @pytest.mark.parametrize(
        ("failure", "why"),
        [
            (error_from_code(407, "SYNO.API.Auth"), "DSM error 407: "),
            # The same wording as the errors and the failed-items line (pre-QA r12).
            (DsmHttpError("SYNO.API.Auth/login: DSM answered HTTP 502.", 502), "HTTP 502)"),
            (httpx.ReadTimeout("login read timed out"), "ReadTimeout: login read timed out)"),
        ],
        ids=["dsm-407", "proxy-502", "read-timeout"],
    )
    async def test_a_read_back_whose_relogin_fails_names_the_login(
        self, failure: Exception, why: str
    ) -> None:
        """Pre-QA r11 on #638: the clear's read-back list read a failed re-login as "couldn't
        reach DSM (ConnectError)", a 407's Auto Block lost."""
        fake = FakePhotos().on(INFO, "clear_completed_task", 1, {})
        fake.on(INFO, "list_user_task", 1, {"list": []}, lambda _p: _err(119))
        install(fake)
        client = make_client()

        async def failing_login() -> None:
            raise failure

        client.set_re_auth_callback(failing_login)
        async with client:
            out = await photo_task(client, action="clear")
        assert out.startswith("Removed the finished tasks from the list."), out
        assert (
            "Reading the list back failed (the session had expired and logging in again "
            f"failed ({why}"
        ) in out, out

    @respx.mock
    async def test_a_slow_first_list_doesnt_stop_the_clear(self) -> None:
        """Pre-QA r4 on #638: the first list only counts; DSM not answering it in time
        still clears, uncounted, and the second list isn't sent."""

        def boom(_p: dict[str, Any]) -> httpx.Response:
            raise httpx.ReadTimeout("slow")

        fake = FakePhotos().on(INFO, "list_user_task", 1, boom)
        fake.on(INFO, "clear_completed_task", 1, {})
        install(fake)
        client = make_client()
        async with client:
            out = await photo_task(client, action="clear")
        assert out == (
            "Removed the finished tasks from the list.\n  DSM was too slow to list them first, "
            "so how many isn't known: photo_task with no handle lists what's left."
        )
        assert len(fake.of(INFO, "list_user_task")) == 1
        assert len(fake.of(INFO, "clear_completed_task")) == 1

    @respx.mock
    async def test_clear_unreachable_is_structured(self) -> None:
        """A refused connection on the list stops the clear before it's sent."""

        def boom(_p: dict[str, Any]) -> httpx.Response:
            raise httpx.ConnectError("refused")

        fake = FakePhotos().on(INFO, "list_user_task", 1, boom)
        fake.on(INFO, "clear_completed_task", 1, {})
        install(fake)
        client = make_client()
        async with client:
            with pytest.raises(ToolError) as exc:
                await photo_task(client, action="clear")
        err = _error(exc)
        assert (err["code"], err["retryable"]) == ("unavailable", True)
        assert err["message"] == (
            "Photo task failed: DSM couldn't be reached for the list request "
            "(ConnectError: refused). Nothing was removed."
        )
        assert not fake.of(INFO, "clear_completed_task")

    @respx.mock
    async def test_clear_whose_connects_hang_names_the_clear(self) -> None:
        """Pre-QA r19 on #853: a list whose connect timed out is slow, not refused (the
        clock can't tell them apart), so the clear is sent; when its connect times out too,
        the error names the clear request and nothing was removed."""

        def hang(_p: dict[str, Any]) -> httpx.Response:
            raise httpx.ConnectTimeout("unreachable")

        fake = FakePhotos().on(INFO, "list_user_task", 1, hang)
        fake.on(INFO, "clear_completed_task", 1, hang)
        install(fake)
        client = make_client()
        async with client:
            with pytest.raises(ToolError) as exc:
                await photo_task(client, action="clear")
        err = _error(exc)
        assert (err["code"], err["retryable"]) == ("timeout", True)
        assert err["message"] == (
            "Photo task failed: DSM couldn't be reached for the clear request "
            "(ConnectTimeout: unreachable). Nothing was removed."
        ), err["message"]
        assert len(fake.of(INFO, "clear_completed_task")) == 1

    @respx.mock
    @pytest.mark.parametrize(
        ("reply", "shown"),
        [
            (httpx.Response(502, text="x"), "DSM answered HTTP 502."),
            (
                httpx.Response(
                    200, text="<html>login</html>", headers={"content-type": "text/html"}
                ),
                "the answer wasn't a DSM reply (Content-Type text/html).",
            ),
        ],
        ids=["502", "a page"],
    )
    async def test_stop_request_fails_may_have_taken_effect(
        self, reply: httpx.Response, shown: str
    ) -> None:
        fake = FakePhotos().on(INFO, "abort_task", 1, lambda _p: reply)
        install(fake)
        client = make_client()
        async with client:
            with pytest.raises(ToolError) as exc:
                await photo_task(client, handle="photos:5", action="stop")
        assert _error(exc)["message"] == (
            f"Photo task failed for `photos:5`: {INFO}/abort_task: {shown} "
            "The stop may or may not have taken effect."
        )
        assert _error(exc)["retryable"] is False  # #848
        assert "Try again shortly" not in _error(exc)["suggestion"]
        assert "Check the task before sending another stop" in _error(exc)["suggestion"]
        assert not fake.of(INFO, "get_status")

    @respx.mock
    async def test_stop_request_414_stopped_nothing(self) -> None:
        """#325: a 414 is rejected before anything acts on it, so nothing was stopped."""
        fake = FakePhotos().on(INFO, "abort_task", 1, lambda _p: httpx.Response(414, text="x"))
        install(fake)
        client = make_client()
        async with client:
            with pytest.raises(ToolError) as exc:
                await photo_task(client, handle="photos:5", action="stop")
        err = _error(exc)
        assert err["message"].endswith("HTTP 414 (Request-URI Too Large). Nothing was stopped.")
        assert err["suggestion"].startswith(SHORT_REQUEST_414)

    @respx.mock
    async def test_list_without_answer_is_structured(self) -> None:
        def boom(_p: dict[str, Any]) -> httpx.Response:
            raise httpx.ConnectError("refused")

        install(FakePhotos().on(INFO, "list_user_task", 1, boom))
        client = make_client()
        async with client:
            with pytest.raises(ToolError) as exc:
                await photo_task(client)
        err = _error(exc)
        assert (err["code"], err["retryable"]) == ("unavailable", True)
        assert (
            err["message"] == "Photo task failed: DSM couldn't be reached (ConnectError: refused)."
        )

    async def test_stop_needs_handle(self) -> None:
        with pytest.raises(ToolError) as exc:
            await photo_task(make_client(), action="stop")
        assert _error(exc)["param"] == "handle"


def _done_with_error() -> dict[str, Any]:
    done: dict[str, Any] = captured("bg-copy-status_last")
    done["list"][0]["error"] = 1
    return done


class TestCoverage:
    """Branches the capture-based tests above don't reach (Codecov, as #272)."""

    @respx.mock
    async def test_task_gone_from_the_list_counts_as_done(self) -> None:
        fake = FakePhotos().on(ITEM, "get", 2, _items(12)).on(FOLDER, "get", 2, _DEST)
        fake.on(FILE, "copy", 1, captured("bg-copy")).on(INFO, "get_status", 1, {"list": []})
        install(fake)
        client = make_client()
        async with client:
            out = await copy_or_move(
                client, operation="copy", ids=[12], folder_ids=None, destination_id=14
            )
        assert out.startswith("Copied 1 item(s) to /mcp-spec-capture/dest")

    @respx.mock
    async def test_error_detail_unreadable(self) -> None:
        fake = FakePhotos().on(ITEM, "get", 2, _items(12)).on(FOLDER, "get", 2, _DEST)
        fake.on(FILE, "copy", 1, captured("bg-copy")).on(INFO, "get_status", 1, _done_with_error())
        fake.error(INFO, "get_error_detail", 1, 117)
        install(fake)
        client = make_client()
        async with client:
            out = await copy_or_move(
                client, operation="copy", ids=[12], folder_ids=None, destination_id=14
            )
        assert "(couldn't read the failed items:" in out

    @respx.mock
    async def test_copy_folders(self) -> None:
        fake = FakePhotos().on(FOLDER, "get", 2, _DEST)
        fake.on(FILE, "copy", 1, captured("bg-copy"))
        fake.on(INFO, "get_status", 1, captured("bg-copy-status_last"))
        install(fake)
        client = make_client()
        async with client:
            out = await copy_or_move(
                client,
                operation="copy",
                ids=None,
                folder_paths=["/mcp-spec-capture/dest"],
                destination_id=14,
            )
        assert fake.one(FILE, "copy").params["folder_id"] == [14]
        assert out.startswith("Copied 1 folder(s) to ")

    @respx.mock
    async def test_nothing_to_do(self) -> None:
        fake = FakePhotos().on(ITEM, "get", 2, {"list": []}).on(FOLDER, "get", 2, _DEST)
        install(fake)
        client = make_client()
        async with client:
            out = await copy_or_move(
                client, operation="move", ids=[99], folder_ids=None, destination_id=14
            )
        assert out.startswith("Nothing to do: none of the ids exist.")
        assert not fake.of(FILE)

    @respx.mock
    async def test_delete_handoff_and_unknown_recycle_setting(self) -> None:
        fake = FakePhotos().on(ITEM, "get", 2, _items(25))
        fake.on(FILE, "delete", 1, captured("fav191_bg-delete"))
        install(fake)
        client = make_client(CAPTURE_191)
        async with client:
            out = await delete_photos(client, ids=[25], timeout=0)
        assert out.startswith("Delete of 1 item(s): Still deleting on the NAS")

    @respx.mock
    async def test_delete_with_errors_and_no_recycle_setting(self) -> None:
        status = captured("fav191_bg-delete-status")
        status["list"][0]["error"] = 1
        fake = FakePhotos().on(ITEM, "get", 2, _items(25))
        fake.on(FILE, "delete", 1, captured("fav191_bg-delete")).on(INFO, "get_status", 1, status)
        fake.on(INFO, "get_error_detail", 1, {"list": [{"id": 25, "reason": "busy"}]})
        fake.error("SYNO.Foto.Setting.Admin", "get", 1, 105)
        install(fake)
        client = make_client()
        async with client:
            out = await delete_photos(client, ids=[25])
        lines = out.splitlines()
        assert lines[0].startswith("Delete of 1 item(s) finished with errors:")
        assert "busy" in out

    @pytest.mark.parametrize(
        ("route", "call"),
        [
            ((ITEM, "get", 2), lambda c: copy_or_move(
                c, operation="copy", ids=[1], folder_ids=None, destination_id=14)),
            ((FOLDER, "get", 2), lambda c: delete_photo_folders(c, folder_paths=["/x"])),
            ((INFO, "abort_task", 1), lambda c: photo_task(c, handle="photos:5", action="stop")),
        ],
    )  # fmt: skip
    @respx.mock
    async def test_dsm_error(self, route: tuple[str, str, int], call: Any) -> None:
        install(FakePhotos().error(*route, 160))
        client = make_client()
        async with client:
            with pytest.raises(ToolError) as exc:
                await call(client)
        assert "160" in _error(exc)["message"]

    @respx.mock
    async def test_status_of_unknown_task(self) -> None:
        install(FakePhotos().on(INFO, "get_status", 1, {"list": []}))
        client = make_client()
        async with client:
            with pytest.raises(ToolError) as exc:
                await photo_task(client, handle="photos:5")
        assert _error(exc)["code"] == "not_found"

    @respx.mock
    async def test_status_done_with_errors(self) -> None:
        fake = FakePhotos().on(INFO, "get_status", 1, _done_with_error())
        fake.on(FOLDER, "get", 2, _DEST)
        fake.on(INFO, "get_error_detail", 1, {"list": [{"id": 12, "reason": "not_existed"}]})
        install(fake)
        client = make_client()
        async with client:
            out = await photo_task(client, handle="photos:5")
        assert "not_existed" in out

    @respx.mock
    async def test_status_without_target_or_start_time(self) -> None:
        running = {"id": 5, "operation": "delete", "status": "processing", "total": 2,
                   "completion": 1}  # fmt: skip
        install(FakePhotos().on(INFO, "get_status", 1, {"list": [running]}))
        client = make_client()
        async with client:
            out = await photo_task(client, handle="photos:5")
        assert out.startswith("photos:5 delete: processing, 1 of 2 processed")
        assert "running" not in out


def test_progress_counts_separate_thousands() -> None:
    status = {"total": 12_000, "completion": 1_500, "skip": 1_200, "overwrite": 0, "error": 1_001}
    assert tasks._counts(status) == (
        "1,500 of 12,000 processed, 1,200 skipped (already there), 0 overwritten, 1,001 failed"
    )


class TestPhotoTaskDeadline:
    """#638: photo_task's requests each waited the client's default timeout (30 s), so a stop
    (abort, status, the folder's name), a finished task's status (status, folder, failed
    items), the list (one folder lookup a task) or a clear could pass an MCP client's 60 s
    limit. Each request is now cut off by the clock (connecting and a re-login included, pre-QA
    r1), so the call ends by its deadline. Scaled down by 45 (pre-QA r3: keep production's
    ratio): a 1 s deadline and a 30/45 s cap for the abort and the clear's list and clear."""

    @pytest.fixture(autouse=True)
    async def clock(self, monkeypatch: pytest.MonkeyPatch) -> VirtualClock:
        """Simulated time (#546): on the real clock, a busy machine used up the scaled-down
        limits and these tests failed."""
        from mcp_synology.core import deadline

        clock = VirtualClock(monkeypatch)
        clock.patch_module(deadline)

        monkeypatch.setattr(deadline, "CALL_DEADLINE", 1.0)
        monkeypatch.setattr(deadline, "MIN_READ", 0.05)
        monkeypatch.setattr(tasks, "REQUEST_CAP", 30 / 45)
        monkeypatch.setattr(tasks, "CUT_GRACE", 0.5 / 45)
        monkeypatch.setattr(tasks, "COUNT_WAIT", 14.5 / 45)
        return clock

    @staticmethod
    def _install(fake: FakePhotos, delays: dict[str, float]) -> list[str]:
        """Each request waits its method's delay (simulated time), then gets the fake's answer.
        Returns the methods sent, each recorded before its delay (one cut off never reaches
        the fake)."""
        sent: list[str] = []

        async def respond(request: httpx.Request) -> httpx.Response:
            raw = dict(parse_qsl(request.content.decode())) or dict(request.url.params)
            sent.append(raw.get("method", ""))
            await asyncio.sleep(delays.get(raw.get("method", ""), 0))
            return fake.handle(request)

        respx.route(url__startswith="http").mock(side_effect=respond)
        return sent

    @staticmethod
    async def _run(**kwargs: Any) -> tuple[float, str]:
        client = make_client()
        started = asyncio.get_running_loop().time()
        async with client:
            try:
                out = await photo_task(client, **kwargs)
            except ToolError as e:
                out = str(e)
        return asyncio.get_running_loop().time() - started, out

    @respx.mock
    async def test_an_abort_within_its_wait_then_a_stalled_status(self) -> None:
        """The abort keeps its own wait (it was the client's default, 30 s, before #638): an
        answer within it is a stop sent. The status read then gets what's left."""
        fake = FakePhotos().on(INFO, "abort_task", 1, {})
        fake.on(INFO, "get_status", 1, captured("bg-copy-status_last"))
        self._install(fake, {"abort_task": 0.4, "get_status": 30})
        elapsed, out = await self._run(handle="photos:5", action="stop")
        assert elapsed < 1.5, elapsed
        assert "The stop was requested; its status couldn't be read." in out, out
        assert "ReadTimeout: no answer within" in out, out

    @respx.mock
    async def test_a_stalled_abort_may_or_may_not_have_stopped(self) -> None:
        fake = FakePhotos().on(INFO, "abort_task", 1, {})
        self._install(fake, {"abort_task": 30})
        elapsed, out = await self._run(handle="photos:5", action="stop")
        assert elapsed < 1.1, elapsed
        assert "didn't answer the stop request" in out, out
        assert "The stop may or may not have taken effect." in out, out
        assert not fake.of(INFO, "get_status")

    @respx.mock
    async def test_an_abort_whose_connection_times_out_stopped_nothing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Pre-QA r4 on #638: httpx's connect timeout (the 30 s default) fires just before the
        clock's cut-off, so a connection that couldn't be opened still says nothing was
        stopped, not "may or may not have taken effect"."""
        monkeypatch.setattr(tasks, "CUT_GRACE", 0.1)

        def connect_timeout(_p: dict[str, Any]) -> httpx.Response:
            raise httpx.ConnectTimeout("connect")

        fake = FakePhotos().on(INFO, "abort_task", 1, connect_timeout)
        # httpx gives up connecting at its own timeout: here, the cap.
        self._install(fake, {"abort_task": tasks.REQUEST_CAP})
        _, out = await self._run(handle="photos:5", action="stop")
        assert "couldn't be reached for the stop request (ConnectTimeout" in out, out
        assert "Nothing was stopped." in out, out

    @respx.mock
    @pytest.mark.parametrize(
        ("action", "refused", "message"),
        [
            (
                "stop",
                "abort_task",
                "the session had expired when the stop request was sent, and logging in again "
                "failed (it took over 0.7 s)",
            ),
            (
                "clear",
                "clear_completed_task",
                "the session had expired when the clear request was sent, and logging in again "
                "failed (it took over 0.7 s)",
            ),
        ],
    )
    async def test_a_relogin_cut_off_did_nothing(
        self, action: str, refused: str, message: str
    ) -> None:
        """Pre-QA r5 on #638: DSM refused the request with an expired session (119) and the
        re-login was cut off, so the request was never carried out: nothing was done, as main
        said, not "may or may not"."""
        fake = FakePhotos().on(INFO, "list_user_task", 1, {"list": []})
        fake.error(INFO, refused, 1, 119)
        self._install(fake, {})
        client = make_client()

        async def stalled_login() -> None:
            await asyncio.sleep(30)

        client.set_re_auth_callback(stalled_login)
        handle = "photos:5" if action == "stop" else None
        started = asyncio.get_running_loop().time()
        async with client:
            with pytest.raises(ToolError) as exc:
                await photo_task(client, handle=handle, action=action)
        assert asyncio.get_running_loop().time() - started < 0.95
        text = _error(exc)["message"]
        assert message in text, text
        assert text.endswith("Nothing was stopped." if action == "stop" else "Nothing was removed.")

    @respx.mock
    @pytest.mark.parametrize(
        ("failure", "why"),
        [
            (httpx.ReadTimeout("login read timed out"), "ReadTimeout: login read timed out"),
            (httpx.ReadError("reset"), "ReadError: reset"),
            (DsmHttpError("SYNO.API.Auth/login: DSM answered HTTP 502.", 502), "HTTP 502"),
            # Pre-QA r9: a DSM error code from the login that isn't refused credentials, as
            # file_task's QA r2 on #847.
            (error_from_code(402, "SYNO.API.Auth"), "DSM error 402: "),
            (error_from_code(407, "SYNO.API.Auth"), "DSM error 407: "),
        ],
        ids=["read-timeout", "read-error", "proxy-502", "dsm-402", "dsm-407"],
    )
    @pytest.mark.parametrize(
        ("handle", "action", "refused", "done"),
        [
            ("photos:5", "stop", "abort_task", "). Nothing was stopped."),
            (None, "clear", "clear_completed_task", "). Nothing was removed."),
            # Pre-QA r10: the list and the status read say the same, not "couldn't be reached"
            # (a 407 came back retryable, its Auto Block advice lost).
            (None, "status", "list_user_task", ")."),
            ("photos:5", "status", "get_status", ")."),
        ],
        ids=["stop", "clear", "list", "status"],
    )
    async def test_a_relogin_that_fails_did_nothing(
        self,
        handle: str | None,
        action: str,
        refused: str,
        done: str,
        failure: Exception,
        why: str,
    ) -> None:
        """Pre-QA r6 on #638: at the default timeout httpx's own read timeout usually ends a hung
        login before the clock does; the request DSM refused (119) was still never carried out,
        as file_task (#847) and Surveillance Station say."""
        fake = FakePhotos().on(INFO, "list_user_task", 1, {"list": []})
        fake.error(INFO, refused, 1, 119)
        self._install(fake, {})
        client = make_client()

        async def failing_login() -> None:
            raise failure

        client.set_re_auth_callback(failing_login)
        async with client:
            with pytest.raises(ToolError) as exc:
                await photo_task(client, handle=handle, action=action)
        error = _error(exc)
        message = error["message"]
        request = {"abort_task": "stop", "clear_completed_task": "clear"}.get(refused)
        request = request or ("list" if handle is None else "status")
        assert (
            f"the session had expired when the {request} request was sent, and logging in again "
            f"failed ({why}"
        ) in message, message
        assert message.endswith(done), message
        assert error["retryable"] is getattr(failure, "retryable", True)
        timed_out = isinstance(failure, httpx.TimeoutException)
        assert error["code"] == ("timeout" if timed_out else "unavailable"), error
        hint = getattr(failure, "suggestion", None)
        if hint:  # the login error's own advice (a 402's privilege, a 407's Auto Block)
            assert error["suggestion"].startswith(hint), error
        elif handle is None:
            assert "busy NAS" in error["suggestion"], error  # no answer or a 502: busy

    @respx.mock
    @pytest.mark.parametrize(
        ("failure", "busy"),
        [
            (DsmHttpError("SYNO.API.Auth/login: DSM answered HTTP 403.", 403), False),
            (DsmHttpError("SYNO.API.Auth/login: DSM answered HTTP 503.", 503), True),
        ],
        ids=["proxy-403", "proxy-503"],
    )
    async def test_a_clear_whose_relogin_a_proxy_refused_isnt_busy(
        self, failure: Exception, busy: bool
    ) -> None:
        """Pre-QA r10: as file_task's, only no answer or a 5xx says DSM may be busy."""
        fake = FakePhotos().on(INFO, "list_user_task", 1, {"list": []})
        fake.error(INFO, "clear_completed_task", 1, 119)
        self._install(fake, {})
        client = make_client()

        async def failing_login() -> None:
            raise failure

        client.set_re_auth_callback(failing_login)
        async with client:
            with pytest.raises(ToolError) as exc:
                await photo_task(client, action="clear")
        suggestion = _error(exc)["suggestion"]
        assert ("busy NAS" in suggestion) is busy, suggestion
        assert busy or suggestion == "Try again once that's fixed.", suggestion

    @respx.mock
    @pytest.mark.parametrize(
        "failure",
        [
            DsmHttpError("SYNO.API.Auth/login: DSM answered HTTP 403.", 403, "Check the proxy."),
            DsmReplyError("SYNO.API.Auth/login: not DSM's reply.", suggestion="A portal page."),
        ],
        ids=["proxy-403", "page"],
    )
    @pytest.mark.parametrize(
        ("handle", "action", "refused"),
        [
            ("photos:5", "stop", "abort_task"),
            (None, "clear", "clear_completed_task"),
            (None, "status", "list_user_task"),
            ("photos:5", "status", "get_status"),
        ],
        ids=["stop", "clear", "list", "status"],
    )
    async def test_a_relogin_a_proxy_refused_keeps_its_advice(
        self, handle: str | None, action: str, refused: str, failure: SynologyError
    ) -> None:
        """Pre-QA r12 on #638: a proxy's error or page from the login kept no advice ("Try
        again once that's fixed."); file_task keeps the login error's own."""
        fake = FakePhotos().on(INFO, "list_user_task", 1, {"list": []})
        fake.error(INFO, refused, 1, 119)
        self._install(fake, {})
        client = make_client()

        async def failing_login() -> None:
            raise failure

        client.set_re_auth_callback(failing_login)
        async with client:
            with pytest.raises(ToolError) as exc:
                await photo_task(client, handle=handle, action=action)
        error = _error(exc)
        assert failure.suggestion is not None
        assert error["suggestion"].startswith(failure.suggestion), error
        assert error["retryable"] is getattr(failure, "retryable", None), error
        if handle is not None:  # pre-QA r14: calling again meets the same login
            assert error["suggestion"].endswith(
                "Once that's fixed, call photo_task with this handle to see whether the task "
                "is still running."
            ), error

    @respx.mock
    async def test_a_414_from_the_relogin_waits_for_the_fix(self) -> None:
        """Pre-QA r14 on #638: a proxy's 414 won't change on its own, so the stop's pointer
        waits for the fix, after the proxy URL-limit advice."""
        fake = FakePhotos().error(INFO, "abort_task", 1, 119)
        self._install(fake, {})
        client = make_client()

        async def failing_login() -> None:
            raise _too_long("SYNO.API.Auth/login", short=True)

        client.set_re_auth_callback(failing_login)
        async with client:
            with pytest.raises(ToolError) as exc:
                await photo_task(client, handle="photos:5", action="stop")
        error = _error(exc)
        assert error["suggestion"] == (
            f"{tasks.SHORT_REQUEST_414} Once that's fixed, call photo_task with this handle "
            "to see whether the task is still running."
        ), error

    @respx.mock
    @pytest.mark.parametrize(
        ("failure", "why", "retryable"),
        [
            # Pre-QA r13: a 414 has no DSM code ("DSM error None").
            (
                _too_long("SYNO.API.Auth/login", short=True),
                "(HTTP 414)",
                False,
            ),
            (
                DsmReplyError("SYNO.API.Auth/login: not DSM's reply."),
                "(an answer that isn't DSM's)",
                True,
            ),
            # One period: DSM's text loses its own before the closing parenthesis.
            (
                error_from_code(407, "SYNO.API.Auth"),
                "(DSM error 407: This computer's IP address is blocked)",
                False,
            ),
        ],
        ids=["proxy-414", "page", "dsm-407"],
    )
    async def test_a_failed_relogin_is_worded_exactly(
        self, failure: SynologyError, why: str, retryable: bool
    ) -> None:
        fake = FakePhotos().on(INFO, "list_user_task", 1, {"list": []})
        fake.error(INFO, "clear_completed_task", 1, 119)
        self._install(fake, {})
        client = make_client()

        async def failing_login() -> None:
            raise failure

        client.set_re_auth_callback(failing_login)
        async with client:
            with pytest.raises(ToolError) as exc:
                await photo_task(client, action="clear")
        error = _error(exc)
        assert error["message"] == (
            "Photo task failed: the session had expired when the clear request was sent, and "
            f"logging in again failed {why}. Nothing was removed."
        ), error
        assert error["retryable"] is retryable, error
        if isinstance(failure, RequestTooLongError):
            assert error["suggestion"] == tasks.SHORT_REQUEST_414, error
        else:
            assert error["suggestion"] == failure.suggestion or failure.suggestion is None, error

    @respx.mock
    async def test_a_failed_items_read_whose_relogin_fails_says_so(self) -> None:
        """Pre-QA r10: a 407 from the login read as "DSM didn't answer, ConnectError"."""
        fake = FakePhotos().on(INFO, "get_status", 1, _done_with_error())
        fake.on(FOLDER, "get", 2, _DEST).error(INFO, "get_error_detail", 1, 119)
        self._install(fake, {})
        client = make_client()

        async def failing_login() -> None:
            raise error_from_code(407, "SYNO.API.Auth")

        client.set_re_auth_callback(failing_login)
        async with client:
            out = await photo_task(client, handle="photos:5")
        assert (
            "(couldn't read the failed items: the session had expired and logging in again "
            "failed (DSM error 407: "
        ) in out, out
        # Pre-QA r13 and r14: calling again meets the same blocked login, so the pointer
        # waits for the fix, and the login's own advice (Auto Block) follows on its own line.
        assert "; once that's fixed, photo_task with photos:5 lists them)\n" in out, out
        assert out.splitlines()[-1].startswith("  DSM's Auto Block has blocked it"), out

    @respx.mock
    async def test_a_login_dsm_refuses_stays_its_own_error(self) -> None:
        """Credentials DSM refused aren't a request never sent: the login's own error."""
        fake = FakePhotos().error(INFO, "abort_task", 1, 119)
        self._install(fake, {})
        client = make_client()

        async def refused_login() -> None:
            raise AuthenticationError("wrong password", code=400)

        client.set_re_auth_callback(refused_login)
        async with client:
            with pytest.raises(ToolError) as exc:
                await photo_task(client, handle="photos:5", action="stop")
        assert "logging in again" not in _error(exc)["message"], _error(exc)["message"]

    @respx.mock
    async def test_a_first_list_whose_relogin_is_slow_still_clears(self) -> None:
        """Pre-QA r6: a slow re-login on the counting list is slow, not unreachable."""
        fake = FakePhotos().error(INFO, "list_user_task", 1, 119)
        fake.on(INFO, "clear_completed_task", 1, {})
        sent = self._install(fake, {})
        client = make_client()
        logins = 0

        async def slow_first_login() -> None:
            nonlocal logins
            logins += 1
            if logins == 1:
                await asyncio.sleep(30)
            client.sid = "fresh"

        client.set_re_auth_callback(slow_first_login)
        async with client:
            out = await photo_task(client, action="clear")
        assert out.startswith("Removed the finished tasks from the list.\n  DSM was too slow"), out
        assert "clear_completed_task" in sent, sent

    @respx.mock
    @pytest.mark.parametrize(
        ("login_error", "clears"),
        [
            (httpx.ReadTimeout("login read timed out"), True),
            (httpx.WriteTimeout("login write timed out"), True),
            (httpx.ConnectTimeout("login connect timed out"), True),
            (httpx.PoolTimeout("login pool timed out"), True),
            (httpx.ConnectError("refused"), False),
            (httpx.RemoteProtocolError("dropped"), False),
            (DsmHttpError("SYNO.API.Auth/login: DSM answered HTTP 502.", 502), False),
            (DsmReplyError("SYNO.API.Auth/login: not DSM's reply."), False),
            (error_from_code(407, "SYNO.API.Auth"), False),
        ],
        ids=[
            "read-timeout",
            "write-timeout",
            "connect-timeout",
            "pool-timeout",
            "connect-error",
            "dropped",
            "proxy-502",
            "page",
            "dsm-407",
        ],
    )
    async def test_a_first_list_whose_relogin_fails_clears_only_on_a_timeout(
        self, login_error: Exception, clears: bool
    ) -> None:
        """QA r1 on #853: with a connection.timeout under COUNT_WAIT the login's own timeout
        fires before the clock does; a login that timed out still clears uncounted, as one the
        clock cuts off does (a hung connect too, pre-QA r19), and only one that failed outright
        fails the clear."""
        fake = FakePhotos().error(INFO, "list_user_task", 1, 119)
        fake.on(INFO, "clear_completed_task", 1, {})
        sent = self._install(fake, {})
        client = make_client()

        async def failing_login() -> None:
            raise login_error

        client.set_re_auth_callback(failing_login)
        async with client:
            if clears:
                out = await photo_task(client, action="clear")
                assert out.startswith(
                    "Removed the finished tasks from the list.\n  DSM was too slow"
                ), out
                assert "clear_completed_task" in sent, sent
                return
            with pytest.raises(ToolError) as exc:
                await photo_task(client, action="clear")
        message = _error(exc)["message"]
        assert "logging in again failed" in message, message
        assert message.endswith("Nothing was removed."), message
        assert "clear_completed_task" not in sent, sent

    @respx.mock
    @pytest.mark.parametrize(
        ("action", "write", "note"),
        [
            ("stop", "abort_task", "The stop may or may not have taken effect."),
            ("clear", "clear_completed_task", "may or may not have been removed."),
        ],
    )
    async def test_a_write_resent_after_a_relogin_then_cut_off_may_have_happened(
        self, action: str, write: str, note: str
    ) -> None:
        """Pre-QA r8 on #638: once the re-login returns the request is sent again, so a cut-off
        after that may have taken effect (the trace's relogin flag is reset), unlike one cut
        off during the re-login."""
        fake = FakePhotos().on(INFO, "list_user_task", 1, {"list": []})
        sent: list[str] = []

        async def respond(request: httpx.Request) -> httpx.Response:
            raw = dict(parse_qsl(request.content.decode())) or dict(request.url.params)
            method = raw.get("method", "")
            sent.append(method)
            if method == write:
                if sent.count(write) == 1:
                    return httpx.Response(200, json={"success": False, "error": {"code": 119}})
                await asyncio.sleep(30)
            return fake.handle(request)

        respx.route(url__startswith="http").mock(side_effect=respond)
        client = make_client()

        async def quick_login() -> None:
            client.sid = "fresh"

        client.set_re_auth_callback(quick_login)
        handle = "photos:5" if action == "stop" else None
        async with client:
            with pytest.raises(ToolError) as exc:
                await photo_task(client, handle=handle, action=action)
        message = _error(exc)["message"]
        assert sent.count(write) == 2, sent
        assert "didn't answer" in message, message
        assert message.endswith(note), message

    @respx.mock
    async def test_a_stop_with_a_stalled_folder_lookup_shows_its_id(self) -> None:
        fake = FakePhotos().on(INFO, "abort_task", 1, {})
        fake.on(INFO, "get_status", 1, captured("bg-copy-status_last"))
        fake.on(FOLDER, "get", 2, _DEST)
        self._install(fake, {"get": 30})
        elapsed, out = await self._run(handle="photos:5", action="stop")
        assert elapsed < 1.5, elapsed
        assert out.startswith("photos:5 copy to folder 14: done"), out
        assert "Stop requested" in out

    @respx.mock
    async def test_a_finished_tasks_failed_items_keep_to_the_deadline(self) -> None:
        """A slow status read leaves the folder lookup what's left, and the failed items none:
        they say they weren't read and how to see them."""
        fake = FakePhotos().on(INFO, "get_status", 1, _done_with_error())
        fake.on(FOLDER, "get", 2, _DEST).on(INFO, "get_error_detail", 1, {"list": []})
        self._install(fake, {"get_status": 0.85, "get": 30})
        elapsed, out = await self._run(handle="photos:5")
        assert elapsed < 1.5, elapsed
        assert " to folder 14: done" in out, out
        assert not fake.of(INFO, "get_error_detail")
        assert out.endswith(
            "  (the failed items weren't read: DSM was too slow; photo_task with photos:5 "
            "lists them)"
        ), out

    @respx.mock
    async def test_with_too_little_time_left_no_label_lookup_is_sent(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Under MIN_READ left, the folder and the failed items aren't asked for at all."""
        from mcp_synology.core import deadline

        monkeypatch.setattr(deadline, "MIN_READ", 0.3)
        fake = FakePhotos().on(INFO, "get_status", 1, _done_with_error())
        fake.on(FOLDER, "get", 2, _DEST).on(INFO, "get_error_detail", 1, {"list": []})
        sent = self._install(fake, {"get_status": 0.8})
        _, out = await self._run(handle="photos:5")
        assert sent == ["get_status"], sent
        assert out.startswith("photos:5 copy to folder 14: done"), out
        assert out.endswith("photo_task with photos:5 lists them)"), out

    @respx.mock
    async def test_a_finished_tasks_failed_items_are_read_with_time_left(self) -> None:
        fake = FakePhotos().on(INFO, "get_status", 1, _done_with_error())
        fake.on(FOLDER, "get", 2, _DEST)
        fake.on(INFO, "get_error_detail", 1, {"list": [{"id": 7, "reason": "exists"}]})
        self._install(fake, {})
        _, out = await self._run(handle="photos:5")
        assert out.endswith("  item 7: exists"), out
        assert " to /mcp-spec-capture/dest: done" in out, out

    @respx.mock
    async def test_a_stalled_failed_item_read_is_cut_off(self) -> None:
        fake = FakePhotos().on(INFO, "get_status", 1, _done_with_error())
        fake.on(FOLDER, "get", 2, _DEST).on(INFO, "get_error_detail", 1, {"list": []})
        self._install(fake, {"get_error_detail": 30})
        elapsed, out = await self._run(handle="photos:5")
        assert elapsed < 1.5, elapsed
        assert out.endswith(
            "  (couldn't read the failed items: DSM didn't answer, ReadTimeout; "
            "photo_task with photos:5 lists them)"
        ), out

    @respx.mock
    async def test_a_failed_item_read_after_a_slow_status_gets_only_whats_left(self) -> None:
        """Pre-QA r7: the failed items get what's left of the call, not a fresh deadline."""
        fake = FakePhotos().on(INFO, "get_status", 1, _done_with_error())
        fake.on(FOLDER, "get", 2, _DEST).on(INFO, "get_error_detail", 1, {"list": []})
        self._install(fake, {"get_status": 0.5, "get_error_detail": 30})
        elapsed, out = await self._run(handle="photos:5")
        assert elapsed < 1.5, elapsed
        assert "couldn't read the failed items" in out or "weren't read" in out, out

    @respx.mock
    async def test_the_list_keeps_to_the_deadline(self) -> None:
        """A stalled folder lookup is cut off, and the rows after it show the folder's ID."""
        listed = captured("bg-list-user-task")
        first = listed["list"][0]
        listed["list"] = [{**first, "id": int(first["id"]) + n} for n in range(5)]
        fake = FakePhotos().on(INFO, "list_user_task", 1, listed).on(FOLDER, "get", 2, _DEST)
        sent = self._install(fake, {"get": 30})
        elapsed, table = await self._run()
        assert elapsed < 1.5, elapsed
        assert sent.count("get") == 1
        assert table.count(f"folder {first['target_folder']['id']}") == 5, table

    @respx.mock
    async def test_the_list_looks_up_a_common_target_once(self) -> None:
        """Pre-QA r1: five tasks into one folder sent five lookups of it."""
        listed = captured("bg-list-user-task")
        first = listed["list"][0]
        listed["list"] = [{**first, "id": int(first["id"]) + n} for n in range(5)]
        fake = FakePhotos().on(INFO, "list_user_task", 1, listed).on(FOLDER, "get", 2, _DEST)
        self._install(fake, {})
        _, table = await self._run()
        assert len(fake.of(FOLDER, "get")) == 1
        assert table.count("/mcp-spec-capture/dest") == 5, table

    @respx.mock
    async def test_a_shared_space_target_is_looked_up_in_shared_space(self) -> None:
        """Pre-QA r2: one Photos per space; a Shared Space target goes to FotoTeam's API."""
        done = captured("bg-copy-status_last")
        done["list"][0]["target_folder"] = {"id": 17, "owner_user_id": 0}
        fake = FakePhotos().on(INFO, "get_status", 1, done)
        fake.on("SYNO.FotoTeam.Browse.Folder", "get", 2, {"folder": {"id": 17, "name": "/team"}})
        self._install(fake, {})
        _, out = await self._run(handle="photos:5")
        assert out.startswith("photos:5 copy to /team (Shared Space): done"), out

    @respx.mock
    async def test_a_nas_answering_within_14_s_gets_the_whole_reply(self) -> None:
        """Pre-QA r2 and r3: three requests answered in 12.6 s each (0.28 here) still give the
        whole reply: the label lookups get what's left, not a shorter cap of their own. Past
        about 14 s each, three requests pass 45 s and the last label is left out."""
        fake = FakePhotos().on(INFO, "get_status", 1, _done_with_error())
        fake.on(FOLDER, "get", 2, _DEST)
        fake.on(INFO, "get_error_detail", 1, {"list": [{"id": 7, "reason": "exists"}]})
        self._install(fake, {"get_status": 0.28, "get": 0.28, "get_error_detail": 0.28})
        elapsed, out = await self._run(handle="photos:5")
        assert elapsed < 1.5, elapsed
        assert " to /mcp-spec-capture/dest: done" in out, out
        assert out.endswith("  item 7: exists"), out

    @respx.mock
    async def test_a_clear_answered_within_14_s_a_request_counts_what_it_removed(self) -> None:
        listed = captured("bg-list-user-task")
        fake = FakePhotos().on(INFO, "list_user_task", 1, listed, {"list": []})
        fake.on(INFO, "clear_completed_task", 1, {})
        self._install(fake, {"list_user_task": 0.28, "clear_completed_task": 0.28})
        _, out = await self._run(action="clear")
        assert out == f"Removed {len(listed['list'])} finished task(s) from the list.", out

    @respx.mock
    async def test_a_stalled_list_is_cut_off(self) -> None:
        fake = FakePhotos().on(INFO, "list_user_task", 1, {"list": []})
        self._install(fake, {"list_user_task": 30})
        elapsed, out = await self._run()
        assert elapsed < 1.5, elapsed
        assert "Photo task failed: DSM didn't answer (ReadTimeout: no answer within" in out, out

    @respx.mock
    async def test_a_clear_ends_by_its_deadline(self) -> None:
        """Slow list and clear, then no time for the read-back: cleared, count not known."""
        listed = captured("bg-list-user-task")
        fake = FakePhotos().on(INFO, "list_user_task", 1, listed, {"list": []})
        fake.on(INFO, "clear_completed_task", 1, {})
        self._install(fake, {"list_user_task": 0.28, "clear_completed_task": 0.48})
        elapsed, out = await self._run(action="clear")
        assert elapsed < 1.5, elapsed
        assert out.startswith("Removed the finished tasks from the list.\n  Reading the list"), out
        assert "so how many isn't known" in out
        assert [c.method for c in fake.calls].count("clear_completed_task") == 1

    @respx.mock
    async def test_a_clear_with_no_time_left_doesnt_read_the_list_back(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from mcp_synology.core import deadline

        monkeypatch.setattr(deadline, "MIN_READ", 0.3)
        listed = captured("bg-list-user-task")
        fake = FakePhotos().on(INFO, "list_user_task", 1, listed, {"list": []})
        fake.on(INFO, "clear_completed_task", 1, {})
        sent = self._install(fake, {"list_user_task": 0.28, "clear_completed_task": 0.48})
        _, out = await self._run(action="clear")
        assert sent == ["list_user_task", "clear_completed_task"], sent
        assert out == (
            "Removed the finished tasks from the list.\n  Reading the list back failed (DSM was "
            "too slow, so it wasn't read), so how many isn't known: photo_task with no handle "
            "lists what's left."
        ), out

    @respx.mock
    @pytest.mark.parametrize(
        ("stalled", "note"),
        [
            (
                "clear_completed_task",
                "the clear request (ReadTimeout: no answer within 0.7 s). The finished tasks may "
                "or may not have been removed.",
            ),
        ],
    )
    async def test_a_stalled_clear_request_is_named(self, stalled: str, note: str) -> None:
        """Pre-QA r1: the clear's error didn't say which request got no answer, or whether
        the clear happened."""
        fake = FakePhotos().on(INFO, "list_user_task", 1, {"list": []})
        fake.on(INFO, "clear_completed_task", 1, {})
        sent = self._install(fake, {stalled: 30})
        elapsed, out = await self._run(action="clear")
        assert elapsed < 1.5, elapsed
        assert f"Photo task failed: DSM didn't answer {note}" in out, out
        assert sent == ["list_user_task", "clear_completed_task"], sent

    @respx.mock
    async def test_a_stalled_first_list_is_cut_at_count_wait_and_the_clear_goes_ahead(
        self,
    ) -> None:
        """Pre-QA r4: a list at 20 s and a clear at 28 s passed 45 s and failed the clear;
        the first list is cut at COUNT_WAIT (14.5 s), leaving the clear its 30 s."""
        fake = FakePhotos().on(INFO, "list_user_task", 1, {"list": []})
        fake.on(INFO, "clear_completed_task", 1, {})
        sent = self._install(fake, {"list_user_task": 30, "clear_completed_task": 28 / 45})
        elapsed, out = await self._run(action="clear")
        assert 0.3 < elapsed < 1.4, elapsed  # 14.5/45 + 28/45, about the deadline
        assert out.startswith("Removed the finished tasks from the list.\n  DSM was too slow"), out
        assert sent == ["list_user_task", "clear_completed_task"], sent

    @respx.mock
    async def test_a_stalled_clear_is_cut_at_its_cap(self) -> None:
        """The clear request waits at most REQUEST_CAP (30 s), not the call's 45 s."""
        fake = FakePhotos().on(INFO, "list_user_task", 1, {"list": []})
        fake.on(INFO, "clear_completed_task", 1, {})
        self._install(fake, {"clear_completed_task": 30})
        elapsed, out = await self._run(action="clear")
        assert 0.6 < elapsed < 1.1, elapsed  # (30 + 0.5) / 45, under the deadline
        assert "didn't answer the clear request" in out, out

    @respx.mock
    async def test_a_stalled_first_list_is_cut_at_count_wait(self) -> None:
        fake = FakePhotos().on(INFO, "list_user_task", 1, {"list": []})
        fake.on(INFO, "clear_completed_task", 1, {})
        self._install(fake, {"list_user_task": 30})
        elapsed, _ = await self._run(action="clear")
        assert 0.3 < elapsed < 0.8, elapsed  # 14.5 / 45, then a quick clear


def test_the_request_cap_is_the_old_default_timeout() -> None:
    """Pre-QA r3: a NAS that answered the abort or a clear request within the default
    connection.timeout (30 s) before #638 still gets that answer; the cap stays under the
    call's deadline."""
    from mcp_synology.core import deadline

    assert tasks.REQUEST_CAP == 30.0 < deadline.CALL_DEADLINE
    # httpx's own timeout (30 s by default) fires before the clock's cut-off, so a connection
    # that couldn't be opened stays ConnectTimeout (pre-QA r4).
    assert tasks.CUT_GRACE > 0
    assert tasks.COUNT_WAIT + tasks.REQUEST_CAP + tasks.CUT_GRACE <= deadline.CALL_DEADLINE


class TestHttpxTimeoutUnderTheCap:
    """Pre-QA r9 on #638: with a configured timeout over REQUEST_CAP, the abort and the clear
    take httpx's timeouts at REQUEST_CAP, so a connection that opens but never finishes TLS is
    a ConnectTimeout (nothing sent) before the clock's cut-off, not "may or may not". A shorter
    configured timeout stays as it is; every other request keeps the configured one."""

    @staticmethod
    async def _timeouts(configured: int, **kwargs: Any) -> dict[str, dict[str, float]]:
        fake = FakePhotos().on(INFO, "abort_task", 1, {})
        fake.on(INFO, "get_status", 1, captured("bg-copy-status_last"))
        fake.on(INFO, "list_user_task", 1, {"list": []})
        fake.on(INFO, "clear_completed_task", 1, {}).on(FOLDER, "get", 2, _DEST)
        seen: dict[str, dict[str, float]] = {}

        def respond(request: httpx.Request) -> httpx.Response:
            raw = dict(parse_qsl(request.content.decode())) or dict(request.url.params)
            seen[raw.get("method", "")] = request.extensions["timeout"]
            return fake.handle(request)

        respx.route(url__startswith="http").mock(side_effect=respond)
        client = make_client()
        client._timeout = configured
        async with client:
            await photo_task(client, **kwargs)
        return seen

    @respx.mock
    @pytest.mark.parametrize(
        ("kwargs", "write", "read"),
        [
            ({"handle": "photos:5", "action": "stop"}, "abort_task", "get_status"),
            ({"action": "clear"}, "clear_completed_task", "list_user_task"),
        ],
        ids=["stop", "clear"],
    )
    @pytest.mark.parametrize(("configured", "capped"), [(60, 30.0), (30, 30), (5, 5)])
    async def test_the_write_never_waits_past_the_cap(
        self, kwargs: dict[str, str], write: str, read: str, configured: int, capped: float
    ) -> None:
        seen = await self._timeouts(configured, **kwargs)
        assert seen[write]["connect"] == capped, seen
        assert seen[write]["read"] == capped, seen
        assert seen[read]["read"] == configured, seen
