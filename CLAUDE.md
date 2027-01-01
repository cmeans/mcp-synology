# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

This file has what every change needs. The detail for one part of the code is in a `CLAUDE.md` in its folder. Claude Code loads that one when it works with a file there; with any other tool, **read it before changing anything in that folder**:

| Folder | What its `CLAUDE.md` covers |
|---|---|
| `src/mcp_synology/core/` | logging, sessions, auth and the keyring, the DSM API client (transport, version pins, the session cookie, connections), config, certificate failures, text from the NAS, local file names, redaction |
| `src/mcp_synology/cli/` | which of core's rules bind the commands |
| `src/mcp_synology/server/` | the server's files, the MCP SDK, tool calls in and replies out |
| `src/mcp_synology/modules/` | how a module is laid out, adding a tool, a module or an error code, folder arguments |
| `src/mcp_synology/modules/filestation/` | paths and how replies show them, multi-path tasks, background tasks, search |
| `src/mcp_synology/modules/photos/` | IDs, names and paths, reads after a write |
| `src/mcp_synology/modules/downloadstation/` | v1 and DS2 differences |
| `src/mcp_synology/modules/storage/` | what its spec covers |
| `src/mcp_synology/modules/surveillance/` | what its spec covers, privileges, version pins |
| `tests/` | how tests are written, real-NAS captures, integration tests, the refactor's guards |
| `tests/vdsm/` | the vdsm bake, transport runs, personas |

Changelog entries and releases are in `docs/releasing.md`. A new rule for one folder goes in that folder's file, not here: `tests/test_claude_md.py` keeps this one under 16 KiB and this table complete.

## Project Overview

mcp-synology is an MCP server for Synology NAS devices. It exposes Synology DSM API functionality as MCP tools that Claude can use. Modular, secure (2FA-ready), permission-tiered. Python 3.11+, async throughout, Apache 2.0 licensed.

**Current status:** v0.15.x — System monitoring (2 tools) + File Station (15 tools) + Synology Photos (19 tools) + Download Station (12 tools) + Storage (11 READ + 3 WRITE tools, administrator only) + Surveillance Station (9 READ + 1 WRITE tools) + Package Center (3 READ + 4 WRITE tools) + Container Manager (12 READ + 11 WRITE tools, administrator only), CLI, integration and vdsm tests. Every module loads only when it's listed under `modules:`; `setup` writes File Station only.

## Architecture

Layered design: core → modules → server/CLI.

- **Core** (`src/mcp_synology/core/`): DSM API client (async httpx), auth manager (session lifecycle, 2FA, keyring), YAML+Pydantic config loader, shared response formatters, typed exception hierarchy
- **Modules** (`src/mcp_synology/modules/`): feature-specific tool handlers: System (2 tools), File Station (15: 7 READ + 8 WRITE), Photos (19: 4 READ + 15 WRITE), Download Station (12: 5 READ + 7 WRITE), Storage (14: 11 READ + 3 WRITE; administrator-only APIs), Surveillance Station (10: 9 READ + 1 WRITE), Package Center (7: 3 READ + 4 WRITE), Container Manager (23: 12 READ + 11 WRITE; administrator-only APIs). Each declares `MODULE_INFO` with its API requirements and tool metadata. The README's coverage table and module sections are checked against `MODULE_INFO` and each `settings_schema` by `tests/test_readme.py`: update them in the same PR
- **Server** (`src/mcp_synology/server/`): `create_server`, the `MCPServer` subclass every tool call goes through, the module registry, config validation, the update check
- **CLI** (`src/mcp_synology/cli/`): click-based package with `serve`, `setup`, `check` subcommands

Core never imports a module, modules never import each other, and the server reaches a module only through its package (`uv run lint-imports`).

## Design Specs

**Read the relevant spec before implementing.** These are the source of truth for design decisions. If the code and a spec disagree, flag it — don't silently deviate. `tests/test_module_specs.py` fails when a module spec's tools, permission tiers, parameter names or LLM-facing descriptions don't match the code: update the spec in the same PR.

- `docs/specs/architecture.md` — layered architecture, module system, auth strategy chain, session lifecycle, credential storage
- `docs/specs/project-scaffolding-spec.md` — repo structure, pyproject.toml, CI, testing strategy
- `docs/specs/config-schema-spec.md` — YAML config structure, validation rules, env var overrides
- `docs/specs/<module>-module-spec.md` — one per module (`system`, `filestation`, `photos`, `downloadstation`, `storage`, `surveillance`, `packages`, `containers`): its tools, parameters and replies, and the DSM behavior behind them

## Build & Development Commands

```bash
uv sync --extra dev                              # Install all dependencies
uv run ruff check src/ tests/ scripts/     # Lint
uv run ruff format --check src/ tests/ scripts/  # Format check
uv run ruff format src/ tests/ scripts/    # Auto-format
uv run mypy src/                           # Type check (strict mode)
uv run pytest -n auto                      # Run unit + module tests, one worker per CPU (pytest-xdist)
uv run pytest tests/modules/filestation/test_listing.py  # Single test file
uv run pytest -k "test_list_shares"        # Single test by name
uv run pytest -m integration               # Integration tests (requires real NAS)
uv run pytest -n auto --cov=mcp_synology   # Tests with coverage
uv run lint-imports                        # Import contracts (.importlinter; #910)
UPDATE_SNAPSHOTS=1 uv run pytest --no-cov tests/test_list_tools_snapshot.py  # Rewrite the list_tools and instructions snapshots
UPDATE_SNAPSHOTS=1 uv run pytest --no-cov tests/modules/filestation/test_file_task_replies.py  # Rewrite the snapshot of file_task's replies
UPDATE_RATCHETS=1 uv run pytest --no-cov tests/test_ratchets.py              # Rewrite tests/ratchets.json
```

A rewritten snapshot or ratchet is reviewed by its diff: a value that goes up needs a reason in the PR.

## Key Conventions

### Stack & Dependencies
- **MCP SDK:** `mcp.server.mcpserver.MCPServer` from the official `mcp` package (2.x) — NOT the standalone `fastmcp` by PrefectHQ. Don't reach into private SDK attributes
- **HTTP:** `httpx` (async only) for all NAS communication, `respx` for mocking in tests
- **Config:** `pyyaml` — always a SafeLoader: `yaml.safe_load()`, or `parse_config_text` for config files (its `_ConfigLoader` subclasses SafeLoader to refuse repeated keys, #464); never `yaml.load()` with any other loader
- **Credentials:** `keyring` (OS-native backends)
- **Validation:** `pydantic` for config and module settings schemas
- **CLI:** `click` for subcommands (serve, setup, check)

### Type Safety
- Type hints on all functions, parameters, and return values — `mypy --strict` must pass
- Use `dataclass` for internal data structures, `pydantic.BaseModel` for validated external input (config, API responses)
- Ruff: line length 100, rules: E/F/W/I/N/UP/B/SIM/TCH

### Async
- All DSM API calls and tool handlers are async
- Use `asyncio.Lock` for session re-auth coordination (not threading locks)

### Formatting
- All tool output goes through shared formatters in `core/formatting.py` (`format_table`, `format_key_value`, `format_status`, `format_tree`, `format_error`) — never format strings inline in tool handlers
- Output is plain text optimized for LLM consumption, not JSON

### Logging
- Every module uses `logging.getLogger(__name__)` — log output includes the full module path for traceability
- DEBUG: every request and decision, passwords masked. INFO: lifecycle events only. WARNING/ERROR: configuration issues and failures; security warnings go through `core/config/warnings.py` `_warn_always`, so no log level hides them

### Error Handling
- DSM API errors map to typed exceptions in `core/errors.py`
- Always include actionable suggestions in error messages
- Session errors (106/107/119) trigger transparent re-auth with exactly one retry; error 105 (permission denied) is NOT a session issue — never re-auth on 105; and never on `SYNO.API.Auth` itself (login, logout: #402)
- **Every background task DSM runs for a tool is stopped or cleaned** (`try/finally`), except a File Station or Photos write handed off with a handle, and a Package Center install or a container image download, which the NAS finishes on its own (maintainer, 2026-12-31). Start one only through `core/task_start.py` `start_task`. The rules and their exceptions are in File Station's `CLAUDE.md`

### DSM API
- **Transport is chosen per call** (maintainer, 2026-10-17); each module spec records its choices. Don't choose or change a call's transport, or remove a version pin, without reading core's `CLAUDE.md`
- A JSON-format API (all of File Station's) parses each parameter value as JSON first: quote free text with `core/dsm_values.py` `dsm_str()` (#121). Download Station's v1 APIs aren't JSON-format
- The session goes as DSM's `id` cookie, never as `_sid` (#176)
- Reads (`get*`, `list*`, `count*`, `query`, `status`, `me`, `info`) are resent once on a dropped connection; nothing else is, so never add a state-changing method to the read list (#222)

### Config
- Config is read-only from the server's perspective — never write to it
- Config errors never echo a credential's value, and config files are parsed only through `parse_config_text`

### Class entry points
A class of bug is fixed once, in one place, with a guard test that keeps it fixed (maintainer, 2026-10-31; class issues #510-#514, ranked in #170). New code goes through the entry point; a new rule goes in the entry point's table, never inline in one tool. A change that bypasses one fails its guard test.

| What | Goes through | Notes in |
|---|---|---|
| Every path argument of a File Station tool | `filestation/paths.py` `resolve_paths`; new names through `refuse_bad_name` | `modules/filestation/` |
| File Station's multi-path tasks | `filestation/batch.py` `run_batch` | `modules/filestation/` |
| Download Station destinations, Photos folders | `core/nas_paths.py` `check_parts` | `modules/` |
| Photos IDs, names and paths | separate parameters, `photos/helpers.py` `Ref` | `modules/photos/` |
| Photos reads after a write | `photos/helpers.py` `read_back` | `modules/photos/` |
| Tool calls in, replies out | `server/protocol.py` `_SynologyServer` | `server/` |
| Every DSM reply | `core/client/replies.py` `_loads` | `core/` |
| A certificate the connection doesn't trust | `core/certificate_watch.py` | `core/` |
| Whether a DSM package is installed and running | `core/packages.py` `package_problem` | `docs/specs/packages-module-spec.md` |
| Local file names made from NAS text | `core/local_names.py` `shell_safe_name` | `core/` |
| Credentials in anything the server writes | `core/redaction.py` `redact_secrets`, once per sink | `core/` |
| A path shown in a reply or error | `core/display.py` `shown`, `shown_local`; lists through `core/formatting.py` `path_list`, one a line | `modules/filestation/` |

## Testing

- Unit tests run in parallel (`-n auto`); vdsm and real-NAS integration tests never do
- Mock at HTTP with `respx`, not at functions. Test files mirror source files: `listing.py` → `test_listing.py`
- No limits against the wall clock: `tests/virtual_clock.py`, `tests/linear_time.py` (#546)
- A capture from a real NAS goes through `scripts/scrub_nas_capture.py` before anything lands under `tests/` (#428); specs, PR bodies and docs quote only the scrubbed values
- No hidden characters in tracked files (#515): write one as an escape in code and as a placeholder (`<ZWSP>`) in prose
- A change to the vdsm bake gets its own PR, and bumps `tests/vdsm/config.py:BAKE_VERSION`

## Common Tasks

Adding a tool, a module or a DSM error code: `src/mcp_synology/modules/CLAUDE.md`.

### Adding a CHANGELOG entry on every PR
Every PR adds its entry as a fragment of its own, `changelog.d/<PR number>.<added|changed|fixed|maintenance>.md`, never in `CHANGELOG.md` (#731), and never put off until the release. It holds one entry as it would read in the notes: `- **Title** (#PR): … — closes #N`. `changelog.d/README.md` has the format; `docs/releasing.md` says what CI checks and which PRs take the `no changelog` label instead.

### Bumping the version for a release
Follow `docs/releasing.md` step by step, backports too. `pyproject.toml` is the version's only source: never edit `server.json`'s version fields by hand.
