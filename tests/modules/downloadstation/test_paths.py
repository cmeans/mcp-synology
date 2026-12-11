"""Every Download Station folder argument goes through `normalize_destination` (#510).

A structural test keeps a new tool or argument from skipping it; a matrix test runs each
registered argument through its tool with the spellings that matter: a NUL (refused: DSM
cuts the path there), a recycle bin (refused: DSM accepts one, #880), and a padded or spaced
name (sent exactly: DS reaches it; the v1 CGIs behind edit and config get the space as
``%20``, since they read ``+`` as a plus).
"""

from __future__ import annotations

import contextlib
import inspect
import json
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, MagicMock

import pytest
import respx
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

import mcp_synology.modules.downloadstation as ds_pkg
from mcp_synology.core.display import shown
from mcp_synology.modules import RegisterContext
from mcp_synology.modules.downloadstation.config import set_download_config
from mcp_synology.modules.downloadstation.helpers import DESTINATION_PARAMS
from mcp_synology.modules.downloadstation.tasks import create_download, edit_download
from tests.modules.downloadstation.dsm import captured, get_route, post_route
from tests.modules.downloadstation.test_config import _manager
from tests.modules.downloadstation.test_tasks import _default_destination, _form, _has_default
from tests.path_words import PATHLIKE_WORDS, words

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from mcp_synology.core.client import DsmClient

# Arguments that name a file on this machine, not a NAS folder.
LOCAL_PARAMS = {"create_download": {"torrent_file_path"}}

# Each registered argument, called through its tool with `value` as that argument.
CALLS: dict[tuple[str, str], Callable[[DsmClient, str], Awaitable[str]]] = {
    ("create_download", "destination"): lambda c, v: create_download(
        c, uri="magnet:?xt=urn:btih:" + "0" * 40, destination=v
    ),
    ("edit_download", "destination"): lambda c, v: edit_download(
        c, task_ids=["dbid_1"], destination=v
    ),
    ("set_download_config", "default_destination"): lambda c, v: set_download_config(
        c, default_destination=v
    ),
}


def _tools() -> dict[str, Any]:
    server = MCPServer("test-ds")
    manager = MagicMock()
    manager.get_client = AsyncMock(return_value=MagicMock())
    register_ctx = RegisterContext(
        server=server,
        manager=manager,
        allowed_tools={t.name for t in ds_pkg.MODULE_INFO.tools},
        display_name="test-nas",
    )
    ds_pkg.register(register_ctx)
    return {name: t.fn for name, t in server._tool_manager._tools.items()}


def test_every_folder_argument_is_registered() -> None:
    tools = _tools()
    unregistered = []
    for name, fn in tools.items():
        for param in inspect.signature(fn).parameters:
            if not words(param) & PATHLIKE_WORDS:
                continue
            if DESTINATION_PARAMS.get(name) == param or param in LOCAL_PARAMS.get(name, set()):
                continue
            unregistered.append(f"{name}.{param}")
    assert not unregistered, f"folder arguments not in DESTINATION_PARAMS: {unregistered}"
    for name, param in DESTINATION_PARAMS.items():
        assert param in inspect.signature(tools[name]).parameters, name
    assert set(CALLS) == set(DESTINATION_PARAMS.items())


def _error(exc: pytest.ExceptionInfo[ToolError]) -> dict[str, Any]:
    return json.loads(str(exc.value))["error"]  # type: ignore[no-any-return]


@pytest.mark.parametrize(("tool", "param"), list(CALLS))
@respx.mock  # no routes: a request would fail the test
async def test_a_nul_is_refused_before_any_request(
    tool: str, param: str, mock_client: DsmClient
) -> None:
    value = "video/x/foo\x00y"
    with pytest.raises(ToolError) as exc:
        await CALLS[tool, param](mock_client, value)
    error = _error(exc)
    assert (error["code"], error["param"], error["value"]) == ("invalid_parameter", param, value)
    assert "NUL" in error["message"]


_NOT_DONE = {
    "create_download": "No download was created.",
    "edit_download": "No download was changed.",
    "set_download_config": "The settings weren't changed.",
}


@pytest.mark.parametrize(("tool", "param"), list(CALLS))
@pytest.mark.parametrize(
    "value",
    [
        "video/#recycle",
        "video/#recycle/sub",
        "/video/#recycle/",
        "home/#recycle/x",  # the caller's own home bin, as a user sees it
        "homes/bob/#recycle",  # a user's home bin, as an administrator sees it
        "Homes/bob/#recycle/x",
        "homes/#recycle",  # the homes share's own bin
    ],
)
@respx.mock  # no routes: a request would fail the test
async def test_a_recycle_bin_is_refused_before_any_request(
    tool: str, param: str, value: str, mock_client: DsmClient
) -> None:
    """What lands in a bin doesn't show where it was meant to go and can go when the bin is
    emptied; a default destination there would send every later download into it (#880,
    File Station's #870)."""
    with pytest.raises(ToolError) as exc:
        await CALLS[tool, param](mock_client, value)
    error = _error(exc)
    assert (error["code"], error["param"], error["value"]) == ("invalid_parameter", param, value)
    assert f"{param} {value!r} is inside a recycle bin. {_NOT_DONE[tool]}" in error["message"]
    assert error["retryable"] is False
    assert f"Give a {param} outside the bin." in error["suggestion"]
    assert "#recycle folder at the top of a shared folder" in error["suggestion"]


@pytest.mark.parametrize(
    "value",
    # DSM matches #recycle exactly (#494), and only at a share's or a home's top.
    [
        "video/#RECYCLE",
        "video/x/#recycle",
        "video/#recycled",
        "video/#recycle ",  # a padded name is another folder on DSM
        "homes/#recycle2/x",
    ],
)
@pytest.mark.parametrize(("tool", "param"), list(CALLS))
@respx.mock
async def test_a_folder_that_isnt_a_bin_is_sent(
    tool: str, param: str, value: str, mock_client: DsmClient
) -> None:
    if tool == "create_download":
        _has_default()
        route = post_route("SYNO.DownloadStation2.Task", "create", version=2).respond(
            json=captured("ds2_task_create_url")
        )
        await CALLS[tool, param](mock_client, value)
        assert json.loads(_form(route.calls.last.request)["destination"]) == value
        return
    if tool == "set_download_config":
        _manager()
        route = get_route("SYNO.DownloadStation.Info", "setserverconfig")
    else:
        route = get_route("SYNO.DownloadStation.Task", "edit")
    route.respond(json=captured("task_edit_v2"))
    with contextlib.suppress(ToolError):
        await CALLS[tool, param](mock_client, value)
    assert route.calls.last.request.url.params[param] == value


@pytest.mark.parametrize(
    ("tool", "api", "method"),
    [
        ("edit_download", "SYNO.DownloadStation.Task", "edit"),
        ("set_download_config", "SYNO.DownloadStation.Info", "setserverconfig"),
    ],
)
@pytest.mark.parametrize("value", ["video/x/foo ", "video/x/ foo", "video/a b", "video/a+b"])
@respx.mock
async def test_edit_and_config_send_the_destination_exactly(
    tool: str, api: str, method: str, value: str, mock_client: DsmClient
) -> None:
    # Their v1 CGIs read `+` in a query as a plus, so a space goes as %20 (#510): sent as
    # `+`, `video/a b` reached `video/a+b`.
    if tool == "set_download_config":
        _manager()
    route = get_route(api, method).respond(json=captured("task_edit_v2"))
    with contextlib.suppress(ToolError):
        await CALLS[tool, DESTINATION_PARAMS[tool]](mock_client, value)
    request = route.calls.last.request
    assert request.url.params[DESTINATION_PARAMS[tool]] == value
    assert b"+" not in request.url.query


@pytest.mark.parametrize("value", ["video/x/foo ", "video/x/ foo", "video/a b"])
@respx.mock
async def test_create_sends_a_padded_or_spaced_destination_exactly(
    value: str, mock_client: DsmClient
) -> None:
    _has_default()
    route = post_route("SYNO.DownloadStation2.Task", "create", version=2).respond(
        json=captured("ds2_task_create_url")
    )
    await create_download(mock_client, uri="magnet:?xt=urn:btih:" + "0" * 40, destination=value)
    assert json.loads(_form(route.calls.last.request)["destination"]) == value


@pytest.mark.parametrize("default", ["video/#recycle", "/home/#recycle/", "homes/bob/#recycle/x"])
@respx.mock  # only the config read: create would fail the test
async def test_a_default_destination_in_a_bin_is_refused(
    default: str, mock_client: DsmClient
) -> None:
    """A default set in DSM, or before #880, would send every new task into the bin: with no
    destination given, create is refused before anything is created (pre-QA r1 on #880)."""
    _default_destination(default)
    with pytest.raises(ToolError) as exc:
        await create_download(mock_client, uri="magnet:?xt=urn:btih:" + "0" * 40)
    error = _error(exc)
    assert error["param"] == "destination"
    assert error["retryable"] is False
    shown_default = shown(default)
    assert f"default destination ({shown_default}) is inside a recycle bin." in error["message"]
    assert "No download was created." in error["message"]
    assert "set another default with set_download_config" in error["suggestion"]


@respx.mock
async def test_a_destination_given_overrides_a_default_in_a_bin(mock_client: DsmClient) -> None:
    _default_destination("video/#recycle")
    route = post_route("SYNO.DownloadStation2.Task", "create", version=2).respond(
        json=captured("ds2_task_create_url")
    )
    await create_download(mock_client, uri="magnet:?xt=urn:btih:" + "0" * 40, destination="video")
    assert json.loads(_form(route.calls.last.request)["destination"]) == "video"
