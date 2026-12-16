"""The MCP server: `create_server` puts the parts in this package together."""

from __future__ import annotations

import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any

from mcp_synology import __version__
from mcp_synology.core.display import shown_local
from mcp_synology.modules import RegisterContext
from mcp_synology.server.icons import _load_icons, _platform_label
from mcp_synology.server.instructions import (
    _BASE_INSTRUCTIONS,
    _LOCAL_MACHINE_INSTRUCTIONS,
    _MODULE_INSTRUCTIONS,
    _MODULE_WRITE_INSTRUCTIONS,
    _downloadstation_notice,
    _fill_template,
    _local_paths_notice,
    _photos_notice,
    _read_instructions_file,
    _storage_notice,
    _strip_html_comments,
    _surveillance_notice,
    _withheld_tools_notice,
)
from mcp_synology.server.manager import SharedClientManager, _startup_update_notice
from mcp_synology.server.protocol import _SynologyServer
from mcp_synology.server.registry import _module_plan, _writes_registered
from mcp_synology.server.replies import _scrubbed
from mcp_synology.server.validation import (
    _unknown_keys,
    module_settings,
    server_name_problem,
    suggested_server_name,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from mcp.server.mcpserver import MCPServer

    from mcp_synology.core.config import AppConfig

logger = logging.getLogger(__name__)


def create_server(config: AppConfig) -> MCPServer:
    """Create and configure the MCP server.

    This sets up the MCP server instance and registers tools based on
    module configuration and permission tiers.
    """
    settings = module_settings(config)
    for notice in _unknown_keys(config):
        logger.warning("%s", notice)
    # One read. An ERROR: the model gets other instructions than the config names, and that
    # must show at `logging.level: error` too.
    instructions_text, instructions_problem = _read_instructions_file(config)
    if instructions_problem:
        logger.error("%s", instructions_problem)
    # Populate template variables in the instructions so Claude can
    # distinguish between multiple NAS connections.
    conn = config.connection
    template_vars = {
        "display_name": config.display_name,
        "instance_id": config.instance_id,
        "host": conn.host if conn else "unknown",
        "port": str(conn.port) if conn else "5000",
        # As LOCAL PATHS below writes its folders (`shown_local`, #697): quoted when a part
        # holds a line break (which could forge a line, pre-QA r4 on #541), padding or a
        # character that draws nothing, or the path holds `, `, a sentence's end (#727, #736,
        # #756) or a quote at an end; a joiner Unicode uses stays as written.
        "home_dir": shown_local(Path.home()),
        "platform": _platform_label(),
    }
    server_name = suggested_server_name(config)

    # Resolve each enabled module's tools first, so the instructions can include only the
    # enabled modules' sections and say which tools this connection withholds.
    plan = _module_plan(config)
    # Logged by serve too: the client's MCP log is where a broken conversation sends people.
    # The same plan, so a disabled module's DEBUG line is logged once.
    if name_problem := server_name_problem(config, plan):
        logger.warning("%s", name_problem)

    # The built-in instructions: the core file, then each enabled module's own section, and
    # its WRITE-tool guidance when those tools are registered (#318).
    # HTML comments are stripped per file, so an unclosed one can't swallow the next file.
    texts = [_BASE_INSTRUCTIONS]
    for name, module, _, allowed in plan:
        if name in _MODULE_INSTRUCTIONS:
            texts.append(_MODULE_INSTRUCTIONS[name])
        if name in _MODULE_WRITE_INSTRUCTIONS and _writes_registered(module, allowed):
            texts.append(_MODULE_WRITE_INSTRUCTIONS[name])
    builtin = "\n\n".join(_strip_html_comments(text).strip() for text in texts)

    # Full replacement — user provides their own instructions file. They can start from the
    # built-in server.md, filestation.md, filestation-write.md and local.md. One that can't
    # be read falls back to the full built-in instructions, generated sections included,
    # and the error above says so.
    replacement = None if instructions_text is None else _strip_html_comments(instructions_text)
    if replacement is not None:
        replacement = replacement.strip()

    if replacement is not None:
        instructions = replacement
    elif config.custom_instructions:
        # Prepend custom instructions before the built-in text — gives them priority.
        # Strip each source on its own: an unclosed `<!--` in the custom text must not
        # pair with a `-->` in a built-in file and swallow the text between them.
        instructions = _strip_html_comments(config.custom_instructions).strip() + "\n\n" + builtin
    else:
        instructions = builtin

    instructions = _fill_template(instructions, template_vars)

    if replacement is None:
        # A full replacement file is the user's own; everything else gets the notices.
        instructions += _photos_notice(plan)
        instructions += _downloadstation_notice(plan)
        instructions += _storage_notice(plan)
        instructions += _surveillance_notice(plan)
        instructions += _withheld_tools_notice(config, plan)
        local_paths = _local_paths_notice(config, plan, settings)
        if local_paths:
            local_machine = _strip_html_comments(_LOCAL_MACHINE_INSTRUCTIONS).strip()
            instructions += "\n\n" + _fill_template(local_machine, template_vars) + local_paths

    manager = SharedClientManager(config)
    manager.install_signal_handlers()

    # A security release the last check found goes in the instructions too, so the model
    # knows from the first message (#314). Added to a replacement file as well: it isn't
    # documentation the user wrote, and it's the only channel a no-tool chat has.
    startup_update = _startup_update_notice(config)
    if startup_update:
        version, notice = startup_update
        instructions += f"\n\nUPDATE AVAILABLE:\n{notice}"
        manager._security_said = (version, time.time())

    # Once, on the whole text: the user's own text, the notices and the update notice (#514).
    instructions = _scrubbed(instructions, "instructions", "the server")

    @asynccontextmanager
    async def _lifespan(_server: MCPServer[Any]) -> AsyncIterator[None]:
        manager.start_update_check()
        try:
            yield None
        finally:
            await manager.aclose()

    server = _SynologyServer(
        server_name,
        instructions=instructions,
        icons=_load_icons(),
        version=__version__,
        lifespan=_lifespan,
    )
    server.update_notices = manager

    logger.debug("Creating MCP server")

    for mod_name, module, mod_config, allowed_tools in plan:
        module_info = module.MODULE_INFO
        logger.debug(
            "Module '%s': permission=%s, registering %d/%d tools: %s",
            mod_name,
            mod_config.permission,
            len(allowed_tools),
            len(module_info.tools),
            sorted(allowed_tools),
        )

        ctx = RegisterContext(
            server=server,
            manager=manager,
            allowed_tools=allowed_tools,
            settings=settings.get(mod_name),
            display_name=config.display_name,
            allowed_local_paths=config.allowed_local_paths,
            nas_host=config.connection.host if config.connection else None,
        )
        module.register(ctx)

    return server
