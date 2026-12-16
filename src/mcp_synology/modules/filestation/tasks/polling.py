"""Waiting for a background task, and stopping one."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING, Any, Literal

import anyio
import httpx

from mcp_synology.core.deadline import MIN_READ, REQUEST_WAIT
from mcp_synology.core.dsm_values import dsm_str
from mcp_synology.core.errors import DsmHttpError, DsmReplyError, RequestTooLongError, SynologyError
from mcp_synology.modules.filestation.helpers import never_sent
from mcp_synology.modules.filestation.tasks.progress import (
    MonotonicProgress,
    ProgressCallback,
    _no_total_text,
    _progress_numbers,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from mcp_synology.core.client import DsmClient

logger = logging.getLogger(__name__)


def monotonic() -> float:
    """This module's clock: poll_task's deadlines and the batch runner's budget read it, so a
    test's fake clock moves both."""
    return time.monotonic()


# How long a stop waits for DSM's answer before the task's status decides (#630). DSM 7.1
# sometimes answers a stop only after ~60 s (a Delete on vdsm; a CopyMove to a USB drive on a
# real NAS: 60.10 s), although the stop takes effect at once, and claude.ai stops waiting for a
# tool call after 60 s. Write and pool keep the client's default; connect is capped at this.
STOP_WAIT = REQUEST_WAIT


class StopResult(Enum):
    """How a stop request ended (#512, #497). Only ``CONFIRMED`` means DSM said it stopped;
    ``UNANSWERED`` reached DSM, or may have, and DSM 7.1 often answers a stop only after about
    a minute though it took effect at once (#630); ``REFUSED`` is DSM's error code; ``NOT_SENT``
    never left this machine (its connection couldn't be opened, or the request was too long)."""

    CONFIRMED = "confirmed"
    UNANSWERED = "unanswered"
    REFUSED = "refused"
    NOT_SENT = "not_sent"


async def _stop_background_task(
    client: DsmClient,
    api: str,
    taskid: str,
    version: int,
    task_logger: logging.Logger,
) -> StopResult:
    """Stop a background task (CopyMove, Delete). Logs warnings on failure.

    Says how the stop ended, so an error message never claims a task was stopped when DSM,
    stalled, didn't answer the stop either (QA R1 on #239), and a stop that may have reached
    DSM is told from one that never left (#497)."""
    try:
        await client.request(
            api, "stop", version=version, params={"taskid": taskid}, read_timeout=STOP_WAIT
        )
    except RequestTooLongError as e:
        task_logger.warning("%s task cleanup failed for %s: %s", api, taskid, e)
        return StopResult.NOT_SENT
    except (DsmHttpError, DsmReplyError) as e:
        # A proxy's 502/504 or page: the stop reached it and may have reached DSM.
        task_logger.warning("%s task cleanup unanswered for %s: %s", api, taskid, e)
        return StopResult.UNANSWERED
    except SynologyError as e:
        task_logger.warning("%s task cleanup failed for %s: %s", api, taskid, e)
        # 401 and 599 included: neither shows the task ended (#521; spec), so it may still run.
        return StopResult.REFUSED
    except httpx.TransportError as e:
        task_logger.warning(
            "%s task cleanup %s for %s: %s",
            api,
            "not sent" if never_sent(e) else "unanswered",
            taskid,
            type(e).__name__,
        )
        return StopResult.NOT_SENT if never_sent(e) else StopResult.UNANSWERED
    except Exception:
        task_logger.warning("%s task cleanup failed for %s", api, taskid, exc_info=True)
        return StopResult.UNANSWERED
    return StopResult.CONFIRMED


@dataclass
class PollResult:
    """How a poll of a background task ended.

    ``stalled``: a status request got no answer (a transport error), an HTTP error
    status (a proxy's 502/504), or an answer that couldn't be read; the task was left
    running, like ``handoff`` (#245, maintainer decision 2026-10-17; #282).

    ``lost``: DSM kept answering that it has no such task (599), so it can't say how the task
    ended. Not stopped: the call asked for this work, and it may still be going, so stopping it is
    the caller's choice, with ``file_task``, unless the call itself is canceled (#521). Handed off
    like ``stalled``, so the call keeps its handle and what it did and didn't do.
    """

    status: dict[str, Any]
    outcome: Literal["finished", "handoff", "poll_error", "stalled", "lost"]
    error: Exception | None = None
    # A ``poll_error``'s stop: how DSM answered it (#497).
    stop: StopResult | None = None


# How many 599s in a row before a task counts as lost (#521): about a second at the usual interval.
_LOST_TASK_READS = 3
# Past this, no more reads, so slow 599s are less likely to outlast a client's reply limit, which
# cancels. It's checked after each read, so a slow read can still run past it.
_LOST_TASK_BOUND = 10.0
# The least a status read waits for its answer when the wait is nearly over (a DSM busy with a
# huge delete can be slow to answer even a status; a read past the wait is a stall, #496).
_MIN_READ = MIN_READ


async def poll_task(
    client: DsmClient,
    *,
    api: str,
    version: int,
    taskid: str,
    wait: float,
    label: str,
    on_progress: ProgressCallback | None = None,
    interval: float = 0.5,
    progress_every: float = 2.0,
    on_cancel_stop: Callable[[StopResult], None] | None = None,
) -> PollResult:
    """Poll a File Station task until it finishes or ``wait`` seconds pass.

    A task still running at the deadline is handed off (left running, not stopped),
    and so is one whose status request gets no answer or an answer that can't be read
    (``stalled``: a transport error, since a DSM stalled by a huge delete is still
    working; an HTTP error status, which is how a reverse proxy reports that same stall
    (504) or a restart (502), #282; or an answer that can't be read; maintainer
    decision 2026-10-17). A DSM error code on a status request stops the task; so does
    cancellation, which then propagates. The exception is 599, "no such task", which isn't a
    verdict on a task this call just started: it's read again a few times, then reported as
    ``lost`` (#521). The deadline is wall-clock (#237), and each status read waits at most what's
    left of it (but at least ``_MIN_READ``), so a slow read can outlast the wait by at most one
    resent read (#496): a read that times out is a stall, handed off. ``on_cancel_stop`` hears
    how a cancel's stop ended, so the runner can record a task that may still run (#512).
    """
    quoted = dsm_str(taskid)
    deadline = monotonic() + wait
    status: dict[str, Any] = {}
    last_progress: float | None = None
    last_numbers: tuple[int, int] | None = None
    report = MonotonicProgress.wrap(on_progress)
    missing_reads = 0
    missing_since = 0.0
    last_missing: SynologyError | None = None

    async def stop() -> StopResult:
        return await _stop_background_task(client, api, quoted, version, logger)

    try:
        while monotonic() < deadline:
            asked = monotonic()
            try:
                reply: Any = await client.request(
                    api,
                    "status",
                    version=version,
                    params={"taskid": quoted},
                    read_timeout=max(deadline - asked, _MIN_READ),
                )
                if not isinstance(reply, dict):
                    raise TypeError("status data is not an object")
                status = reply
                missing_reads = 0
            except (DsmHttpError, DsmReplyError, RequestTooLongError) as e:
                # Not DSM's verdict on the task: a proxy's 502/504 or login page, or a
                # DSM too busy to answer properly. Hand it off like a stall, never stop
                # it; the stop would go through the same broken path anyway (#282). A
                # status URL is short, so a 414 comes from a proxy too (#325).
                logger.warning(
                    "%s status (%r) failed, handing off: %s", api, label, type(e).__name__
                )
                return PollResult(status, "stalled", e)
            except SynologyError as e:
                if e.code != 599:
                    return PollResult(status, "poll_error", e, await stop())
                missing_reads += 1
                last_missing = e
                # At WARNING so CI's logs keep what's needed to find the cause (#521).
                logger.warning(
                    "%s status (%r) answered 599 for %s, read %d of %d, %s",
                    api,
                    label,
                    taskid,
                    missing_reads,
                    _LOST_TASK_READS,
                    "after a status" if status else "with no status yet",
                )
                if missing_reads == 1:
                    missing_since = asked
                if (
                    missing_reads >= _LOST_TASK_READS
                    or monotonic() - missing_since >= _LOST_TASK_BOUND
                ):
                    return PollResult(status, "lost", e)
                await asyncio.sleep(interval)
                continue
            except httpx.TransportError as e:
                # No answer: DSM is probably busy with this very task. Leave it running
                # and hand it off; never stop it (#245, maintainer decision 2026-10-17).
                logger.debug("%s status (%r) unanswered, handing off: %r", api, label, e)
                return PollResult(status, "stalled", e)
            except Exception as e:
                # Any other unexpected answer (a proxy's page is a DsmReplyError, above):
                # the task may well still be running, so hand it off like a stall rather
                # than lose it (QA R1 on #251).
                logger.warning(
                    "%s status (%r) unreadable, handing off: %s", api, label, type(e).__name__
                )
                return PollResult(status, "stalled", e)

            logger.debug("%s status (%r): %s", api, label, status)

            if status.get("finished", False):
                return PollResult(status, "finished")

            if report is not None:
                now = monotonic()
                if last_progress is None or now - last_progress >= progress_every:
                    numbers = _progress_numbers(status)
                    if numbers is not None:
                        processed, total, text = numbers
                        if (processed, total) != last_numbers:
                            last_progress = now
                            last_numbers = (processed, total)
                            await report(processed, total, f"{label}: {text}")
                    elif status.get("progress") == -1:
                        last_progress = now
                        await report(0, None, f"{label}: {_no_total_text(status)}")

            await asyncio.sleep(interval)
    except asyncio.CancelledError:
        # anyio cancel scopes (the MCP SDK's) are level-triggered: shield the stop or
        # it is canceled again at once and the NAS task is orphaned.
        with anyio.CancelScope(shield=True):
            stopped = await stop()
            if on_cancel_stop is not None:
                on_cancel_stop(stopped)
        raise
    # The wait ended during the re-reads: the path check and the reply follow what DSM last said.
    if missing_reads:
        return PollResult(status, "lost", last_missing)
    return PollResult(status, "handoff")
