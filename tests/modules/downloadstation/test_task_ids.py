"""Every Download Station task ID goes through `refuse_bad_task_ids` (#872).

DSM reads ``id`` as a comma-separated list: one ID holding a comma (``dbid_1,dbid_2``) acted on
two tasks, one the caller never named, and the reply counted "2 of 1". A structural test keeps a
new tool or argument from skipping the check; a matrix runs each tool with the IDs that matter.
"""

from __future__ import annotations

import inspect
import json
from typing import TYPE_CHECKING, Any

import pytest
import respx
from mcp.server.mcpserver.exceptions import ToolError

from mcp_synology.modules.downloadstation.helpers import TASK_ID_PARAMS
from mcp_synology.modules.downloadstation.tasks import (
    delete_download,
    edit_download,
    get_download_info,
    pause_download,
    resume_download,
)
from tests.modules.downloadstation.test_paths import _tools
from tests.path_words import words

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from mcp_synology.core.client import DsmClient

# Each tool, called with `ids` as its task IDs (get_download_info takes one).
CALLS: dict[str, Callable[[DsmClient, list[str]], Awaitable[str]]] = {
    "get_download_info": lambda c, ids: get_download_info(c, task_id=ids[0]),
    "delete_download": lambda c, ids: delete_download(c, task_ids=ids),
    "pause_download": lambda c, ids: pause_download(c, task_ids=ids),
    "resume_download": lambda c, ids: resume_download(c, task_ids=ids),
    "edit_download": lambda c, ids: edit_download(c, task_ids=ids, destination="video/x"),
}
OPERATIONS = {
    "get_download_info": "Get download info",
    "delete_download": "Delete download",
    "pause_download": "Pause download",
    "resume_download": "Resume download",
    "edit_download": "Edit download",
}


def test_every_task_id_argument_is_registered() -> None:
    """A tool parameter named for task IDs that isn't in TASK_ID_PARAMS would skip the check."""
    tools = _tools()
    unregistered = [
        f"{name}.{param}"
        for name, fn in tools.items()
        for param in inspect.signature(fn).parameters
        if words(param) & {"id", "ids"} and TASK_ID_PARAMS.get(name) != param
    ]
    assert not unregistered, f"task-ID arguments not in TASK_ID_PARAMS: {unregistered}"
    for name, param in TASK_ID_PARAMS.items():
        assert param in inspect.signature(tools[name]).parameters, name
    assert set(CALLS) == set(TASK_ID_PARAMS)


def _error(exc: pytest.ExceptionInfo[ToolError]) -> dict[str, Any]:
    return json.loads(str(exc.value))["error"]  # type: ignore[no-any-return]


@pytest.mark.parametrize("tool", list(CALLS))
@pytest.mark.parametrize(
    ("ids", "bad", "problem"),
    [
        (["dbid_1,dbid_2"], "dbid_1,dbid_2", "holds a comma, which no task ID does. DSM"),
        (["dbid_1", "dbid_2,dbid_3"], "dbid_2,dbid_3", "holds a comma, which no task ID"),
        (["dbid_1 "], "dbid_1 ", "holds whitespace, which no task ID does."),
        (["dbid_\t1"], "dbid_\t1", "holds whitespace, which no task ID does."),
        (["dbid_1\xa0"], "dbid_1\xa0", "holds whitespace, which no task ID does."),
        (["dbid_1 ,x"], "dbid_1 ,x", "holds a comma"),
        ([""], "", "is empty"),
    ],
    ids=["comma", "comma-in-second", "trailing-space", "tab", "nbsp", "comma-and-space", "empty"],
)
@respx.mock  # no routes: a request would fail the test
async def test_a_bad_task_id_is_refused_before_any_request(
    tool: str, ids: list[str], bad: str, problem: str, mock_client: DsmClient
) -> None:
    if tool == "get_download_info":
        ids = [bad]
    with pytest.raises(ToolError) as exc:
        await CALLS[tool](mock_client, ids)
    error = _error(exc)
    assert error["code"] == "invalid_parameter"
    assert error["param"] == TASK_ID_PARAMS[tool]
    assert error["value"] == bad
    assert error["message"].startswith(f"{OPERATIONS[tool]} refused: task ID {bad!r} {problem}")
    writes = tool != "get_download_info"
    assert error["message"].endswith("Nothing was changed.") is writes
    assert error["suggestion"].startswith("Give each task ID as its own list item")


@pytest.mark.parametrize("tool", [t for t in CALLS if t != "get_download_info"])
@respx.mock
async def test_an_empty_list_is_refused(tool: str, mock_client: DsmClient) -> None:
    with pytest.raises(ToolError) as exc:
        await CALLS[tool](mock_client, [])
    error = _error(exc)
    assert error["message"] == f"{OPERATIONS[tool]} failed: task_ids list is empty."
    assert error["param"] == "task_ids"
