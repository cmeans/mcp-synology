"""get_container_log and list_container_events against the vdsm captures."""

from __future__ import annotations

import json
from typing import Any

import pytest

from mcp_synology.modules.containers.logs import get_container_log, list_container_events
from tests.modules.containers.dsm import NEWER, VERSIONS, Nas, ok


def lines(text: str) -> list[str]:
    """The log lines: between the first empty line and the next, if any."""
    return text.split("\n\n")[1].splitlines()


@pytest.mark.parametrize("version", VERSIONS)
async def test_the_log(version: str) -> None:
    # On 7.1 the tool asks for one more line than shown: the capture's 100.
    text = await Nas(version).run(get_container_log, "web", limit=99 if version == "7.1" else 100)
    got = lines(text)
    assert "43" in text.splitlines()[0] and len(got) == 43
    assert text.index("line 0\n") < text.index("line 39")  # the newest last
    # The color codes around it are gone.
    assert any(x.endswith(" starting") for x in got)
    assert any(x.endswith(f"{'a' * 500}… (cut)") for x in got)
    assert any("[stderr] connect" in x for x in got)
    assert "\\n" not in text and "\\x1b" not in text


@pytest.mark.parametrize("version", NEWER)
async def test_the_filters_go_to_dsm(version: str) -> None:
    nas = Nas(version)
    text = await nas.run(get_container_log, "web", stream="stderr")
    assert len(lines(text)) == 1 and "1 of 1 lines that match" in text
    text = await nas.run(get_container_log, "web", contains="line 3", offset=2, limit=5)
    assert [x[-7:] for x in lines(text)] == [f"line {n}" for n in range(33, 38)]
    assert "2 back from the newest" in text and text.endswith("Older lines: offset=7.")


async def test_no_lines() -> None:
    nas = Nas()
    nas.instead["Container.Log get"] = ok({"logs": [], "total": 0})
    assert await nas.run(get_container_log, "web") == "web's log has no lines."
    text = await nas.run(get_container_log, "web", contains="x", offset=3)
    assert text == "web's log has no lines that match past offset 3."


async def test_a_long_log_keeps_the_newest() -> None:
    nas = Nas()
    logs = [
        {"created": "2026-12-31T01:00:00Z", "stream": "stdout", "text": f"{n} " + "b" * 480}
        for n in range(500)
    ]
    nas.instead["Container.Log get"] = ok({"logs": logs, "total": 500})
    text = await nas.run(get_container_log, "web", limit=500)
    got = lines(text)
    assert len(text) < 41_000 and " 0 bbb" in got[-1]
    assert text.endswith(f"Older lines: offset={len(got)}.")


def by_day(nas: Nas, days: dict[str, int]) -> None:
    """DSM 7.1's log: ``days`` with how many lines each has."""

    def day(query: dict[str, str]) -> Any:
        name = json.loads(query["date"])
        log = [
            {"created": f"{name}T00:00:00Z", "stream": "stdout", "text": f"{name} {n}\n"}
            for n in range(days[name])
        ]
        return ok({"logs": log[: int(query["limit"])]})

    nas.instead["Container.Log get_date_list"] = ok({"dates": list(days)})
    nas.instead["Container.Log get"] = day


async def test_dsm_71_reads_a_day_at_a_time() -> None:
    nas = Nas("7.1")
    by_day(nas, {"2026-12-29": 9, "2026-12-30": 2, "2026-12-31": 1})
    text = await nas.run(get_container_log, "web", limit=2)
    assert [x[20:] for x in lines(text)] == ["2026-12-30 0", "2026-12-31 0"]
    assert text.endswith("Older lines: offset=2.")
    for limit in (12, 50):  # 12: exactly all there are
        text = await nas.run(get_container_log, "web", limit=limit)
        assert len(lines(text)) == 12 and "Older" not in text
    text = await nas.run(get_container_log, "web", offset=2, limit=2)
    assert [x[20:] for x in lines(text)] == ["2026-12-29 0", "2026-12-30 1"]
    assert "no lines past offset 40" in await nas.run(get_container_log, "web", offset=40)


async def test_dsm_71_stops_after_fourteen_days() -> None:
    nas = Nas("7.1")
    by_day(nas, {f"2026-12-{n:02}": 1 for n in range(1, 21)})
    text = await nas.run(get_container_log, "web")
    assert len(lines(text)) == 14 and text.endswith("Older lines: offset=14.")


async def test_dsm_71_follows_its_own_offset_past_fourteen_days() -> None:
    nas = Nas("7.1")
    by_day(nas, {f"2026-12-{n:02}": 1 for n in range(1, 21)})
    text = await nas.run(get_container_log, "web", offset=14)
    assert [x[:10] for x in lines(text)] == [f"2026-12-{n:02}" for n in range(1, 7)]


@pytest.mark.parametrize("filters", [{"contains": "x"}, {"stream": "stderr"}])
async def test_dsm_71_has_no_filters(filters: dict[str, Any]) -> None:
    error = await Nas("7.1").error(get_container_log, "web", **filters)
    assert (error["code"], error["param"]) == ("not_supported", next(iter(filters)))


@pytest.mark.parametrize("version", VERSIONS)
async def test_events(version: str) -> None:
    text = await Nas(version).run(list_container_events)
    assert "mcpadmin  Stop container tool." in text
    assert "NAS's local time" in text and "offset=" not in text


async def test_more_events_and_none() -> None:
    nas = Nas()
    nas.reply("Log list")["total"] = 9
    assert (await nas.run(list_container_events)).endswith("offset=4 shows more.")
    nas.instead["Log list"] = ok({"logs": [], "total": 0})
    assert "no events." in await nas.run(list_container_events)
    text = await nas.run(list_container_events, contains="web", offset=2)
    assert "no events that match past offset 2." in text
    assert nas.seen[-1]["filter_content"] == '"web"'


async def test_an_event_doesnt_show_a_mounts_options() -> None:
    """As DSM 7.1 logs a start that failed (probe c11): JSON in the event's text."""
    nas = Nas()
    start = (
        'Start container web failed: {"message":"failed to mount local volume: mount :/x:/y, data: '
    )
    nas.reply("Log list")["logs"][0]["event"] = f'{start}password=hunter3: invalid argument"}}.'
    text = await nas.run(list_container_events)
    assert "hunter3" not in text and "data: (hidden): invalid argument" in text
