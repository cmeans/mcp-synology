"""list_surveillance_logs: the tool reads DSM's pages and filters them itself (#238)."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import pytest

from mcp_synology.modules.surveillance import logs
from mcp_synology.modules.surveillance.logs import list_surveillance_logs
from tests.modules.surveillance.dsm import SS, Replay, captured, err, flat, ok, run, run_error

NEWEST = datetime(2026, 12, 1, 22, 0, 0)


def entry(i: int, **kw: Any) -> dict[str, Any]:
    """The i-th newest entry, one minute apart; camera 4's on even, NAS-wide on odd."""
    base = {
        "id": 10_000 - i,
        "time": (NEWEST - timedelta(minutes=i)).strftime("%Y/%m/%d %H:%M:%S"),
        "type": 2 if i % 5 == 0 else 1,
        "desc": f"Camera [Camera 2] was viewed. ({i})" if i % 2 == 0 else f"Sign-in ({i})",
        "user_name": "user01",
        "logGrp": 2 if i % 2 == 0 else 1,
        "item_id": 4 if i % 2 == 0 else 0,
    }
    base.update(kw)
    return base


def log_of(n: int) -> Any:
    entries = [entry(i) for i in range(n)]

    def answer(query: dict[str, str]) -> dict[str, Any]:
        start, limit = int(query["start"]), int(query["limit"])
        return ok({"log": entries[start : start + limit], "total": n})

    def setup(replay: Replay) -> None:
        replay.answer({"api": f"{SS}.Log", "method": "List"}, answer)

    return setup


async def test_the_captured_log_is_read() -> None:
    real = captured("admin", f'{SS}.Log.List.v3:{{"limit": 5, "start": 0}}')

    def setup(replay: Replay) -> None:
        replay.answer({"api": f"{SS}.Log", "method": "List"}, real)

    text, replay = await run(list_surveillance_logs, limit=5, setup=setup)
    assert text.startswith("Surveillance Station log (5 entries, newest first, NAS time)")
    assert "Next page: offset=5" in text
    (query,) = replay.calls("Log", "List")
    assert query["version"] == "3"
    assert (query["start"], query["limit"]) == ("0", "500")


async def test_a_page_and_the_next() -> None:
    text, _ = await run(list_surveillance_logs, limit=10, setup=log_of(100))
    assert "(10 entries" in text
    assert text.rstrip().endswith("Next page: offset=10")
    text, _ = await run(list_surveillance_logs, limit=10, offset=10, setup=log_of(100))
    assert "Camera [Camera 2] was viewed. (10)" in text


@pytest.mark.parametrize(
    ("kwargs", "check"),
    [
        ({"level": "warning"}, lambda e: e["type"] == 2),
        ({"camera_ids": [4]}, lambda e: e["item_id"] == 4),
        ({"keyword": "SIGN-IN"}, lambda e: "Sign-in" in e["desc"]),
    ],
)
async def test_filters(kwargs: dict[str, Any], check: Any) -> None:
    text, _ = await run(list_surveillance_logs, limit=500, setup=log_of(60), **kwargs)
    shown = {e["desc"] for e in (entry(i) for i in range(60)) if check(e)}
    hidden = {e["desc"] for e in (entry(i) for i in range(60)) if not check(e)}
    assert all(d in text for d in shown)
    assert not any(d in text for d in hidden)


async def test_a_camera_filter_skips_other_items_with_that_id() -> None:
    """A NAS-wide entry whose item_id happens to equal a camera's isn't that camera's
    (pre-QA r1 on the module PR: dropping the logGrp condition passed)."""

    def answer(replay: Replay) -> None:
        entries = [
            entry(0, desc="camera four entry"),
            entry(1, desc="not a camera entry", logGrp=1, item_id=4),
        ]
        replay.answer({"api": f"{SS}.Log", "method": "List"}, ok({"log": entries, "total": 2}))

    text, _ = await run(list_surveillance_logs, camera_ids=[4], setup=answer)
    assert "camera four entry" in text
    assert "not a camera entry" not in text


async def test_start_after_end_sends_nothing() -> None:
    error, replay = await run_error(
        list_surveillance_logs, start="2026/12/01 22:00:00", end="2026/12/01 21:00:00"
    )
    assert error["code"] == "invalid_parameter"
    assert "start is after end" in error["message"]
    assert replay.seen == []


async def test_time_range_stops_at_start() -> None:
    text, replay = await run(
        list_surveillance_logs,
        start="2026/12/01 21:50:00",
        end="2026-12-01T21:55",
        setup=log_of(2000),
    )
    f = flat(text)
    assert "(6 entries" in f  # 21:55 to 21:50
    assert "Next page" not in f
    assert len(replay.calls("Log", "List")) == 1


async def test_the_read_bound_is_said(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(logs, "MAX_READ", 30)
    monkeypatch.setattr(logs, "PAGE", 10)
    text, replay = await run(list_surveillance_logs, keyword="nothing matches", setup=log_of(100))
    assert "No log entries" in text
    assert "stopped at this call's limit of 30 entries read" in text
    assert "Next page: offset=30" in text
    assert len(replay.calls("Log", "List")) == 3


async def test_the_last_read_stops_at_the_bound(monkeypatch: pytest.MonkeyPatch) -> None:
    """A page never reads past MAX_READ (pre-QA r2: a full last page read 5,499)."""
    monkeypatch.setattr(logs, "MAX_READ", 25)
    monkeypatch.setattr(logs, "PAGE", 10)
    text, replay = await run(list_surveillance_logs, keyword="nothing matches", setup=log_of(100))
    assert [q["limit"] for q in replay.calls("Log", "List")] == ["10", "10", "5"]
    assert "Read 25 entries from offset 0 of 100" in text


async def test_reading_to_the_end_offers_no_next_page() -> None:
    text, _ = await run(list_surveillance_logs, keyword="nothing matches", setup=log_of(20))
    assert "Next page" not in text
    assert "Read 20 entries from offset 0 of 20." in text


async def test_an_offset_past_the_end_says_so() -> None:
    text, _ = await run(list_surveillance_logs, offset=500, setup=log_of(1))
    assert text == "No log entries at offset 500 (there are 1)."


async def test_one_entry_is_singular() -> None:
    text, _ = await run(list_surveillance_logs, keyword="Sign-in", setup=log_of(1))
    assert "Read 1 entry from offset 0 of 1." in text


async def test_a_time_range_leaves_out_entries_it_cant_place() -> None:
    """An entry whose time isn't DSM's usual layout can't be placed in a range: it's left
    out and counted, never listed under the range (pre-QA r2 on the module PR)."""

    def answer(replay: Replay) -> None:
        entries = [entry(0), entry(1, time="12/01/2026 21:59:00"), entry(2, time=1796185300)]
        replay.answer({"api": f"{SS}.Log", "method": "List"}, ok({"log": entries, "total": 3}))

    text, _ = await run(
        list_surveillance_logs, start="2026/12/01 21:00:00", end="2026/12/01 23:00:00",
        setup=answer,
    )  # fmt: skip
    assert "(0)" in text
    assert "(1)" not in text and "(2)" not in text
    assert "Left out 2 entries whose time this tool couldn't read" in text
    # Without a range, every entry is listed as DSM wrote it.
    text, _ = await run(list_surveillance_logs, setup=answer)
    assert "(1)" in text and "(2)" in text
    assert "Left out" not in text


async def test_a_zone_is_refused() -> None:
    error, replay = await run_error(list_surveillance_logs, start="2026-12-01T22:00Z")
    assert error["code"] == "invalid_parameter"
    assert error["param"] == "start"
    assert replay.seen == []


async def test_bad_level() -> None:
    error, _ = await run_error(list_surveillance_logs, level="debug")
    assert error["valid"] == ["info", "warning", "error"]


async def test_no_profile() -> None:
    def deny(replay: Replay) -> None:
        replay.answer({"api": f"{SS}.Log", "method": "List"}, err(105))

    error, replay = await run_error(list_surveillance_logs, persona="noprofile", setup=deny)
    assert error["code"] == "permission_denied"
    assert "no Surveillance Station privilege profile" in error["message"]


async def test_a_filtered_next_page_says_why_it_skips_ahead() -> None:
    """The level filter's tenth match was DSM's 20th entry: `offset=20` after 10 entries read
    as a skipped page until the reply said why (#816)."""
    text, _ = await run(list_surveillance_logs, level="warning", limit=3, setup=log_of(100))
    last = text.rstrip().splitlines()[-1]
    count = sum(1 for e in (entry(i) for i in range(100)) if e["type"] == 2)
    assert count > 3  # the fixture has more warnings than the page
    assert last.startswith("Next page: offset=")
    offset = int(last.split("=")[1].split(" ")[0])
    assert last == (
        f"Next page: offset={offset} (a position in the whole log: the filters left out "
        f"{offset - 3} of the {offset} entries read)"
    )


async def test_an_unfiltered_next_page_has_no_reason() -> None:
    text, _ = await run(list_surveillance_logs, limit=10, setup=log_of(100))
    assert text.rstrip().splitlines()[-1] == "Next page: offset=10"


async def test_a_filter_that_left_nothing_out_gives_no_reason() -> None:
    """Every entry read matched: the offset is the count listed, nothing to explain."""
    text, _ = await run(list_surveillance_logs, keyword="(", limit=10, setup=log_of(100))
    assert "(10 entries" in text
    assert text.rstrip().splitlines()[-1] == "Next page: offset=10"


def pages(*ids: list[int], total: int = 100) -> Any:
    """DSM's pages in order, by the `start` asked, each holding the entries with these indexes."""

    def setup(replay: Replay) -> None:
        start = 0
        for page in ids:
            replay.answer(
                {"api": f"{SS}.Log", "method": "List", "start": start},
                ok({"log": [entry(i) for i in page], "total": total}),
            )
            start += len(page)

    return setup


@pytest.mark.parametrize(
    ("kwargs", "last"),
    [
        # Every entry matches: the one DSM sent again wasn't left out by a filter.
        (
            {"keyword": "("},
            "Next page: offset=6 (a position in the whole log: DSM sent 1 entry a second time)",
        ),
        # No filter: the repeat is still why the offset is past the count listed.
        ({}, "Next page: offset=6 (a position in the whole log: DSM sent 1 entry a second time)"),
    ],
)
async def test_an_entry_sent_again_is_named_not_counted_as_filtered(
    monkeypatch: pytest.MonkeyPatch, kwargs: dict[str, Any], last: str
) -> None:
    """Pre-QA r1 on #816: a repeat was counted as left out by the filters."""
    monkeypatch.setattr(logs, "PAGE", 3)
    text, _ = await run(
        list_surveillance_logs, limit=5, setup=pages([0, 1, 2], [2, 3, 4], [5, 6, 7]), **kwargs
    )
    assert "(5 entries" in text
    assert text.rstrip().splitlines()[-1] == last


async def test_an_entry_whose_time_cant_be_read_isnt_counted_as_filtered(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """It has its own line saying the tool can't tell: the reason doesn't call it filtered."""
    monkeypatch.setattr(logs, "PAGE", 3)

    def setup(replay: Replay) -> None:
        rows = [entry(0), entry(1, time="bad"), entry(2)]
        replay.answer({"api": f"{SS}.Log", "method": "List"}, ok({"log": rows, "total": 100}))

    text, _ = await run(list_surveillance_logs, start="2026/10/01 00:00:00", limit=2, setup=setup)
    assert "Left out 1 entry whose time this tool couldn't read" in text
    assert text.rstrip().splitlines()[-1] == "Next page: offset=3"


async def test_one_entry_read_and_left_out() -> None:
    def setup(replay: Replay) -> None:
        replay.answer({"api": f"{SS}.Log", "method": "List"}, ok({"log": [entry(1)], "total": 100}))

    text, _ = await run(list_surveillance_logs, keyword="zzz", setup=setup)
    assert text.rstrip().splitlines()[-1] == (
        "Next page: offset=1 (a position in the whole log: the filters left out the one entry read)"
    )
