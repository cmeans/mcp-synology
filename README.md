<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/cmeans/mcp-synology/main/src/mcp_synology/icons/mcp-synology-logo-dark.svg" width="128">
    <source media="(prefers-color-scheme: light)" srcset="https://raw.githubusercontent.com/cmeans/mcp-synology/main/src/mcp_synology/icons/mcp-synology-logo-light.svg" width="128">
    <img src="https://raw.githubusercontent.com/cmeans/mcp-synology/main/src/mcp_synology/icons/mcp-synology-logo-light.svg" alt="mcp-synology logo" width="128">
  </picture>
</p>

# mcp-synology

[![PyPI version](https://img.shields.io/pypi/v/mcp-synology)](https://pypi.org/project/mcp-synology/)
[![Python versions](https://img.shields.io/pypi/pyversions/mcp-synology)](https://pypi.org/project/mcp-synology/)
[![License](https://img.shields.io/pypi/l/mcp-synology)](https://github.com/cmeans/mcp-synology/blob/main/LICENSE)
[![Tests](https://img.shields.io/github/actions/workflow/status/cmeans/mcp-synology/ci.yml?label=tests)](https://github.com/cmeans/mcp-synology/actions/workflows/ci.yml)
[![Coverage](https://codecov.io/gh/cmeans/mcp-synology/graph/badge.svg)](https://codecov.io/gh/cmeans/mcp-synology)
[![Downloads](https://img.shields.io/endpoint?url=https%3A%2F%2Fpypi-badges.intfar.com%2Fmcp-synology%2Fdownloads-30d-non-ci.json)](https://github.com/cmeans/pypi-winnow-downloads)
[![Glama](https://glama.ai/mcp/servers/cmeans/mcp-synology/badges/score.svg)](https://glama.ai/mcp/servers/cmeans/mcp-synology)

[![pip downloads](https://img.shields.io/endpoint?url=https%3A%2F%2Fpypi-badges.intfar.com%2Fmcp-synology%2Finstaller-pip-30d-non-ci.json)](https://github.com/cmeans/pypi-winnow-downloads)
[![pipenv downloads](https://img.shields.io/endpoint?url=https%3A%2F%2Fpypi-badges.intfar.com%2Fmcp-synology%2Finstaller-pipenv-30d-non-ci.json)](https://github.com/cmeans/pypi-winnow-downloads)
[![pipx downloads](https://img.shields.io/endpoint?url=https%3A%2F%2Fpypi-badges.intfar.com%2Fmcp-synology%2Finstaller-pipx-30d-non-ci.json)](https://github.com/cmeans/pypi-winnow-downloads)
[![uv downloads](https://img.shields.io/endpoint?url=https%3A%2F%2Fpypi-badges.intfar.com%2Fmcp-synology%2Finstaller-uv-30d-non-ci.json)](https://github.com/cmeans/pypi-winnow-downloads)
[![poetry downloads](https://img.shields.io/endpoint?url=https%3A%2F%2Fpypi-badges.intfar.com%2Fmcp-synology%2Finstaller-poetry-30d-non-ci.json)](https://github.com/cmeans/pypi-winnow-downloads)
[![pdm downloads](https://img.shields.io/endpoint?url=https%3A%2F%2Fpypi-badges.intfar.com%2Fmcp-synology%2Finstaller-pdm-30d-non-ci.json)](https://github.com/cmeans/pypi-winnow-downloads)

[![linux downloads](https://img.shields.io/endpoint?url=https%3A%2F%2Fpypi-badges.intfar.com%2Fmcp-synology%2Fos-linux-30d-non-ci.json)](https://github.com/cmeans/pypi-winnow-downloads)
[![macos downloads](https://img.shields.io/endpoint?url=https%3A%2F%2Fpypi-badges.intfar.com%2Fmcp-synology%2Fos-macos-30d-non-ci.json)](https://github.com/cmeans/pypi-winnow-downloads)
[![windows downloads](https://img.shields.io/endpoint?url=https%3A%2F%2Fpypi-badges.intfar.com%2Fmcp-synology%2Fos-windows-30d-non-ci.json)](https://github.com/cmeans/pypi-winnow-downloads)

MCP server for Synology NAS devices. Exposes Synology DSM API functionality as MCP tools that Claude can use.

Tested on DSM 7.1 to 7.4.1, on virtual DSMs in CI and on a real NAS by AI clients driving the tools: see [Testing](#testing).

Once it's connected, ask in plain words, for example:

- "Which shared folders can I see, and how much space is free?"
- "Find every .mkv under /video and move the ones from 2023 into /video/Archive."
- "Make an album of last July's beach photos and give me a share link."
- "Add this magnet link to Download Station, into /video/TV."
- "Is any disk failing, and how full is each volume?" (Storage needs an administrator account)

**Security at a glance:**

- Each module is READ-only unless its config says `permission: write` (or `admin`, the same); the tools that delete or replace are marked so your client can ask before running them (where the client passes those marks on).
- Local files: uploads and downloads use only the folders you list (your Downloads folder by default).
- `setup` uses HTTPS unless you decline, and stores the password in the OS keyring, tied to the NAS's host and port.
- Text from the NAS is marked as data, not instructions: [docs/prompt-injection.md](docs/prompt-injection.md).
- Reporting a vulnerability: [SECURITY.md](SECURITY.md).

<!-- mcp-name: io.github.cmeans/mcp-synology -->

## Supported modules

Each module covers one DSM package. A module loads only when it's listed under `modules:` in the config, and its `permission` decides whether you get its READ tools only or its WRITE tools too.

| Module | Config key | READ tools | WRITE tools | DSM account | DSM versions |
|---|---|---|---|---|---|
| [System](#system) | `system` | 2 · Partial | — | Any; `get_resource_usage` and some details need an administrator | 7.1 – 7.4.1 |
| [File Station](#file-station) | `filestation` | 7 · Most | 8 · Partial | Any | 7.1 – 7.4.1 |
| [Synology Photos](#synology-photos) | `photos` | 4 · Most | 15 · Most | Any, with the Photos privilege | 7.1 – 7.4.1 (favorites and concepts: 7.2.2+) |
| [Download Station](#download-station) | `downloadstation` | 5 · Most | 7 · Partial | Any, with the Download Station privilege (other accounts see only their own tasks) | 7.1 – 7.4.1 |
| [Storage](#storage) | `storage` | 11 · Most | 3 · Partial | Admin only | 7.1 – 7.4.1 |
| [Surveillance Station](#surveillance-station) | `surveillance` | 9 · Partial | 1 · Partial | Any with the Surveillance Station application privilege; all but `get_surveillance_info` and `get_home_mode` need a Surveillance Station privilege profile | 7.1.1 (Surveillance Station 9.3.0) |
| [Package Center](#package-center) | `packages` | 3 · Partial | 4 · Partial | Any; changes, the full list, updates and the catalog need an administrator | 7.1 – 7.4.1 |
| [Container Manager](#container-manager) | `containers` | 12 · Most | 21 · Partial | Admin only | 7.1 – 7.4.1 (projects: 7.2+) |

What's not covered, in short (each module's section has the full list):

- **System:** process list, system health, logs, connected users. No WRITE tools (no reboot or shutdown).
- **File Station:** compress and extract, share links, favorites, thumbnails, MD5 checksums, permissions and ownership changes, mounting remote folders.
- **Synology Photos:** timeline and similar-photo views, video streaming, Shared Space folder permissions, face-level People edits, guest uploads to photo requests, changing Photos' own settings.
- **Download Station:** BT search, RSS feeds, choosing files inside a torrent, editing a torrent's trackers, settings other than speed limits and the default destination.
- **Storage:** the WRITE tools manage share snapshots only (no data scrubbing, S.M.A.R.T. tests, hot spares, storage settings or TRIM); no iSCSI LUNs and SAN Manager, Hyper Backup or Task Scheduler. Never anything that wipes disks or changes a pool's layout.
- **Surveillance Station:** the one WRITE tool points a pan/tilt camera; no camera settings, recording, Home Mode, zoom or patrol changes; no alerts list or live streams, and no Central Management System.
- **Package Center:** no packages from other sources, no betas, no packages that need their setup pages (MariaDB 10), and no settings.
- **Container Manager:** nothing that makes containers again from a newer image; `create_container` makes no privileged container, though a project's compose file can ask for one; the values of environment variables and the text of compose files aren't shown.

## Quick start

### 1. Run setup

```bash
uvx mcp-synology setup
```

Requires [uv](https://docs.astral.sh/uv/). `uvx` downloads the latest version and caches it — no separate install step needed. It checks PyPI again once its cached copy of the index is more than 10 minutes old, so a restart of your MCP client usually picks up a new release; see [Updates](#updates).

The rest of this README writes commands as `mcp-synology …`. If you run it through `uvx` (no install), type `uvx mcp-synology …` instead. The commands `setup` prints, and those in the server's messages, already do when they run under `uvx`.

Setup will prompt for your NAS host, credentials, and preferences. If your account has 2FA enabled, it will prompt for an OTP code and store a device token for automatic future logins. It writes a config with the **File Station** module only; add other modules afterward (see each module below).

At the end, it prints the `check` command for the config it wrote, and a JSON snippet for your MCP client.

### 2. Add it to your MCP client

**Claude Desktop:** open **Settings → Developer → Edit Config**, which opens `claude_desktop_config.json`, add the snippet `setup` printed, and restart the app. It looks like this, with the full path to `uvx` and to your config, and the server named `synology-` plus the connection's alias if you set one, otherwise its instance ID:

```json
{
  "mcpServers": {
    "synology-nas": {
      "command": "/Users/you/.local/bin/uvx",
      "args": ["mcp-synology", "serve", "--config", "~/.config/mcp-synology/nas.yaml"]
    }
  }
}
```

The config file is named after the connection's instance ID, which `setup` takes from the host (`home-nas.local` gives `home-nas.yaml`).

**Claude Code:**

```bash
claude mcp add synology -- uvx mcp-synology serve --config ~/.config/mcp-synology/<name>.yaml
```

**Other clients:** any client that starts a local (stdio) server: the command is `uvx` (its full path, which `which uvx` prints, for an app started outside a shell), with the arguments `mcp-synology serve --config <your config file>`.

**Keep the server's name short.** Claude finds a server's tools through tool search, which refuses a tool whose full name is over 64 characters, and the client builds that name from the server's name and the tool's: `mcp__<server>__<tool>` in Claude Code, and `mcp__remote-devices__<server>__<tool>` when Claude Desktop reaches a server on your computer. The longest tool name is `restore_from_recycle_bin` (24 characters), so the server's name can be at most 17 characters in Claude Desktop (`synology-` plus an alias, or without one the instance ID, of up to 8: `synology-HomeNAS` fits) and 33 in Claude Code. Once Claude loads a tool whose full name is too long, the conversation fails with an API error saying a string "should have at most 64 characters". `setup` and `check` warn when the name `setup` suggests is too long: rename the key in the snippet (`synology-nas`, say) or set a shorter alias.

On Linux, the server auto-detects the D-Bus session socket for keyring access. If auto-detection fails, add `"env": {"DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/<uid>/bus"}` to the Claude Desktop config. The setup command includes this in the generated snippet.

### 3. Verify

```bash
uvx mcp-synology check --config ~/.config/mcp-synology/<name>.yaml   # checks the config and logs in; setup prints this line
uvx mcp-synology setup --list                                        # lists the NAS configs you've set up
```

Then restart your client and ask it: "What shared folders are on my NAS?"

### Adding a module

1. **Install the package on the NAS** (Synology Photos or Download Station) from Package Center, if it isn't installed already. Without it the module's tools still appear, but every call fails with [`api_not_found`](docs/error-codes.md#api_not_found).
2. **Edit your config file**: the one `setup` wrote (the file your client's `--config` names), or the per-NAS file such as `home-nas.yaml` if you use [Multi-NAS](#multi-nas). Add the module **inside the existing `modules:` section**; don't add a second `modules:` key. Each module below has a block to copy.
3. **Check the config:** `mcp-synology check --config <your config file>` runs the same validation as `serve`, so it lists the YAML, setting and module-setting mistakes it finds and names the file. It also names misspelled settings and modules, warns about each DSM API an enabled module calls that the NAS doesn't offer (a package that isn't installed, or one too old for some of the module's tools), and confirms the login still works.
4. **Restart your MCP client** (for example, Claude Desktop). The server reads its config only at startup.

### Alternative: global install

If you prefer a persistent install (avoids download on each invocation). Requires [uv](https://docs.astral.sh/uv/getting-started/installation/) — install with `curl -LsSf https://astral.sh/uv/install.sh | sh` (macOS/Linux) or see the [installation guide](https://docs.astral.sh/uv/getting-started/installation/) for other options.

```bash
uv tool install mcp-synology
mcp-synology setup
mcp-synology check --config <your config file>
```

### Alternative: env-var-only mode

Without a config file, set `SYNOLOGY_HOST` and the server runs on environment variables alone, which suits Docker and CI. One catch: if the folder the server starts in holds a `mcp-synology.yaml`, the server stops and asks you to name it or move it (so give an MCP client a fixed working folder if it has that setting).

```json
{
  "mcpServers": {
    "synology": {
      "command": "uvx",
      "args": ["mcp-synology", "serve"],
      "env": {
        "SYNOLOGY_HOST": "192.168.1.100",
        "SYNOLOGY_HTTPS": "true",
        "SYNOLOGY_USERNAME": "your_user",
        "SYNOLOGY_PASSWORD": "your_password"
      }
    }
  }
}
```

Or from the CLI:

```bash
SYNOLOGY_HOST=192.168.1.100 SYNOLOGY_HTTPS=true uvx mcp-synology check
```

`SYNOLOGY_HTTPS=true` (port 5001 by default) keeps the password off the network in cleartext; leave it out only on a network you trust. No machine trusts DSM's default certificate (a CA the NAS makes for itself signs it), and env-only mode can't accept it (`verify_ssl` and `tls_fingerprint` have no variable), so use a config file or a certificate the machine trusts.

Without a config file, mcp-synology always runs **File Station, read-only**. No environment variable enables another module or the write tools; for those, use a config file (the same variables then override its values, and overriding its host, port, HTTPS or instance ID prints a warning on stderr naming the variable, at any log level). The variables:

| Variable | Sets | Default |
|---|---|---|
| `SYNOLOGY_HOST` | `connection.host` (needed for env-only mode) | — |
| `SYNOLOGY_PORT` | `connection.port` | 5000, or 5001 with HTTPS |
| `SYNOLOGY_HTTPS` | `connection.https` (`true`/`false`, `1`/`0`, `yes`/`no` or `on`/`off`, any case) | `false` |
| `SYNOLOGY_USERNAME` | `auth.username` | the keyring |
| `SYNOLOGY_PASSWORD` | `auth.password` | the keyring |
| `SYNOLOGY_DEVICE_ID` | `auth.device_id` (2FA device token) | the keyring |
| `SYNOLOGY_INSTANCE_ID` | `instance_id` (names the keyring entry) | derived from the host |
| `SYNOLOGY_LOG_LEVEL` | `logging.level` (`debug`, `info`, `warning`, `error`) | `info` |
| `SYNOLOGY_UPDATE_NOTICES` | `update_notices` (`all`, `security`, `off`) | `all` |

Each value is read as its config field's type, and choices in any case (`SYNOLOGY_LOG_LEVEL=DEBUG`); `SYNOLOGY_UPDATE_NOTICES` also takes `no`/`yes` as the config file does. A value of the wrong type is an error that names the variable, and the server doesn't start: `SYNOLOGY_HTTPS=sure` never means off. An empty or blank variable counts as unset.

Credentials come from environment variables first, then the config file, then the keyring.

**Which config is used:**

- `--config <file>`, else `MCP_SYNOLOGY_CONFIG=<file>`, else `~/.config/mcp-synology/config.yaml`; with none of these, environment variables alone. The log says which, at INFO.
- **No fallback:** a file named by `--config` or `MCP_SYNOLOGY_CONFIG` that doesn't exist, or an empty value, is an error; mcp-synology doesn't fall back to the default location or to env-var-only mode.
- **A config in the current folder** (`./mcp-synology.yaml`) is loaded only when you name it (`--config ./mcp-synology.yaml`, or its full path in an MCP client's config), because it chooses the host your stored password goes to: a folder you merely opened could otherwise send it elsewhere. Name it only if you trust it. With a home config, an unnamed one is ignored; without one, `check` and `serve` stop and say so, even with `SYNOLOGY_HOST` set.

## Modules

Every module is configured the same way, under `modules:`:

- **`enabled`**: `true` (the default) or `false`. Listing a module is enough to load it: for every module, a name with nothing under it (`filestation:`) is the same as `filestation: {}`, enabled at `read` with no settings, and an empty `settings:` is the same as no settings. `enabled: false` keeps its block in the file without loading it.
- **`permission`**: `read` (the default) registers the READ tools only; `write` adds the WRITE tools. `admin` is also accepted and is the same as `write`. It doesn't refer to the DSM account: an administrator account doesn't need it.
- **`settings`**: the module's own options, listed in its section. A setting the module doesn't know is ignored with a warning that names the valid ones, so a config written for a newer version still loads. Any other key next to these three is an error, so a typo such as `permision` stops the server instead of being ignored.

### System

Monitor NAS health and resource usage.

- **READ:** `get_system_info`, `get_resource_usage`
- **WRITE:** none

```yaml
modules:
  system:
    enabled: true   # no write tools, so no permission is needed
```

**Settings:** none.

**Tools.** `get_system_info` gives every account the model, serial number, DSM version, RAM, uptime, the NAS's local time and code page, and the temperature where the NAS has a sensor. An administrator account also gets the CPU, time zone and current UTC offset, NTP server, firmware date, DSM's update-ready and crash flags, eSATA port, attached USB, SATA and PCIe devices, and redundant power on models that report it; any other account gets a line naming what needs an administrator. `get_resource_usage` shows live CPU load, memory usage, disk I/O and network throughput, and needs an administrator account.

**Accounts.** Any account can use `get_system_info`; an administrator account sees more (above). `get_resource_usage` needs an administrator account.

**DSM versions:** 7.1 – 7.4.1. The incompatible-NIC flag (administrators only) appears from DSM 7.2.2.

**Not covered:** process list, system health, logs, connected users; no reboot or shutdown.

Spec: [`docs/specs/system-module-spec.md`](docs/specs/system-module-spec.md).

### File Station

Browse, search, transfer and manage the files in the NAS's shared folders.

- **READ:** `list_shares`, `list_files`, `list_recycle_bin`, `search_files`, `get_file_info`, `get_dir_size`, `download_file`
- **WRITE:** `create_folder`, `rename`, `copy_files`, `move_files`, `delete_files`, `restore_from_recycle_bin`, `upload_file`, `file_task`

```yaml
modules:
  filestation:
    enabled: true
    permission: write             # or read
    settings:                     # all optional; the values shown are the defaults
      hide_recycle_in_listings: false
      file_type_indicator: emoji  # or text
      async_timeout: 120          # search_files and get_dir_size
      # search_timeout: 120       # defaults to async_timeout
      # dir_size_timeout: 120     # defaults to async_timeout
      delete_timeout: 30          # how long a delete_files call waits before handing off
      copy_move_timeout: 30       # copy_files, move_files, restore_from_recycle_bin
      upload_timeout: 300
      download_timeout: 300
      search_poll_interval: 1.0
      # allowed_local_paths:      # default: your Downloads folder
      #   - ~/Downloads
      # default_download_dir: ~/Downloads
      # default_upload_dir: /home/uploads
```

**Settings:**

| Setting | Default | Accepted | What it does |
|---|---|---|---|
| `hide_recycle_in_listings` | `false` | `true`, `false` | Hide `#recycle` folders from `list_files`. |
| `file_type_indicator` | `emoji` | `emoji`, `text` | Markers for files and folders in listings. |
| `async_timeout` | `120` | 10–3600 s | Time limit for `search_files` and `get_dir_size`. It doesn't apply to delete, copy, move or restore. |
| `search_timeout` | `async_timeout` | 10–3600 s | Time limit for `search_files` only. The NAS search is stopped when it runs out. |
| `dir_size_timeout` | `async_timeout` | 10–3600 s | Time limit for `get_dir_size` only. |
| `delete_timeout` | `30` | 10–3600 s | How long a `delete_files` call waits before handing off, for all its paths together (capped at 600). |
| `copy_move_timeout` | `30` | 10–3600 s | How long a `copy_files`, `move_files` or `restore_from_recycle_bin` call waits before handing off, for all its paths together (capped at 600). |
| `upload_timeout` | `300` | 10–3600 s | How long `upload_file` waits on a stalled transfer: it bounds each wait (sending, DSM's answer), not the whole upload. Connecting has `connection.timeout`. |
| `download_timeout` | `300` | 10–3600 s | How long `download_file` waits on a stalled transfer: it bounds each wait for data, not the whole download. Connecting has `connection.timeout`. |
| `search_poll_interval` | `1.0` | 0.5–10.0 s | How often `search_files` checks on DSM's search while it runs. |
| `allowed_local_paths` | your Downloads folder | local folders | Local folders `upload_file` and `download_file` may use, including subfolders. See [Local paths](#local-paths). |
| `default_download_dir` | none | a local folder | Where `download_file` saves when no `dest_folder` is given. It's always allowed, with its subfolders. A relative path is from the config file's folder, so `.` would allow that folder, config file included. |
| `default_upload_dir` | none | a NAS folder | Where `upload_file` uploads when no `dest_folder` is given. |

**Accounts.** Any account. The tools see the shared folders that account can see, and can change only what its DSM permissions allow.

**DSM versions:** 7.1 – 7.4.1, the same tools on each.

**Not covered:** compress and extract, share links, favorites, thumbnails, MD5 checksums, permissions and ownership changes, mounting remote folders.

<details>
<summary><b>Good to know:</b> long operations, client timeouts, folder downloads, shared folders</summary>

- **Long operations hand off.** For delete, copy, move and restore, the timeout is **how long a call waits before handing off**, not a limit on the operation. An operation that finishes within the wait returns its result as usual. One that's still running is left running on the NAS, and the reply gives a handle, such as `delete:FileStation_…`, to use with `file_task`: check its progress or final result, or stop it. `file_task` with no handle lists the operations still running. The wait is capped at 600 s whatever the setting, because an MCP client that gives up on a call cancels it, and a canceled call stops the operation.
- **Client timeouts.** The MCP client has its own time limits. Claude Code aborts a tool call that sends no result and no progress notification for an idle window: 30 minutes by default for a stdio server like this one (5 minutes for HTTP servers). Raise it with the `CLAUDE_CODE_MCP_TOOL_IDLE_TIMEOUT` environment variable (milliseconds; `0` turns the check off), or for this server only with a `timeout` field (milliseconds) in its MCP config entry, which also sets a hard limit per call. See [Claude Code's MCP docs](https://code.claude.com/docs/en/mcp). Delete, copy, move and restore send progress notifications while they wait, so they don't hit the idle limit. `get_dir_size` and `search_files` don't send progress, so one that runs longer than the idle window can be aborted by the client; raise the client's limit, or narrow the path.
- **Folder downloads.** `download_file` of a folder saves DSM's ZIP of it as `<folder>.zip` (or under `filename`, when given). A whole shared folder can't be downloaded this way (DSM doesn't send one), so it's refused.
- **Shared folders, recycle bins and users' home folders aren't deleted, moved or renamed whole:** a shared folder (`/video`), a whole recycle bin (`/video/#recycle`) or a user's home folder (`/homes/<user>`). DSM would remove the shared folder itself, empty the bin for good (other users' items included) or break that user's home. Work with the items inside, or use DSM's Control Panel; `copy_files` of a shared folder is fine. Every tool also refuses a path with a `.`, `..` or empty part, or a NUL character. The [File Station spec](docs/specs/filestation-module-spec.md) has the details per tool and DSM version.
- **Paths are taken exactly.** Whitespace inside a path is part of a name, as it is on DSM: `/video/report.pdf ` (with a trailing space) is a different file from `/video/report.pdf`, and a stray space gets "not found", never another item. A name the tools create (`rename`, `upload_file`, `create_folder`) can't start or end with whitespace or hold a control character (a tab inside is fine) or an invisible character that changes how it reads, and `#recycle` can't be created, copied or moved into a shared folder's or a user's home folder's top level, where it would be taken for the recycle bin.
- **Names with a line break or other control character.** Every reply shows text from the NAS with such characters escaped (`report\nnote.txt`), so a name can't start a line of its own in a reply, which a model could read as the server's. An argument holding one is refused, so a file or folder named that way (made on the NAS by other means) is listed but can't be acted on through File Station's tools until it's renamed in DSM. Photos finds albums, people and tags by the name a table shows, or by what's inside a reply's quotes, decoded (`"Ann\\nX"` is `Ann\nX`); a folder named that way is given by its ID. A tab is fine.
- **File names and case.** Whether `X.TXT` and `x.txt` are two files depends on the share's file system: Btrfs keeps them apart, and a USB or network share may not. So with `overwrite=true`, `copy_files`, `move_files` and `restore_from_recycle_bin` refuse two sources going to one folder whose names match ignoring case, as one could replace the other. `overwrite=false` still does the call: anything whose name is already there is skipped and listed, except a folder landing on a file, which fails.

</details>

Spec: [`docs/specs/filestation-module-spec.md`](docs/specs/filestation-module-spec.md).

### Synology Photos

Browse, search, organize and share a Synology Photos library, in your personal space and in Shared Space. Needs the **Synology Photos** package (Photo Station, its DSM 6 predecessor, isn't supported).

- **READ:** `list_photos`, `list_photo_collections`, `get_photo`, `download_photos`
- **WRITE:** `upload_photos`, `photo_album`, `photo_share_link`, `photo_folder`, `copy_photos`, `move_photos`, `photo_task`, `tag_photos`, `edit_photo`, `edit_person`, `photo_request`, `merge_people`, `delete_photos`, `delete_photo_folders`, `delete_photo_albums`

```yaml
modules:
  photos:
    enabled: true
    permission: write       # or read
    settings:               # all optional; the values shown are the defaults
      task_timeout: 30      # seconds a copy, move or delete waits before handing off
      # allowed_local_paths:  # default: your Downloads folder
      #   - ~/Downloads
```

**Settings:**

| Setting | Default | Accepted | What it does |
|---|---|---|---|
| `task_timeout` | `30` | 1–600 s | How long `copy_photos`, `move_photos`, `delete_photos` and `delete_photo_folders` wait before handing off with a `photos:<id>` handle for `photo_task`. Also when `upload_photos` stops starting new files (at most 45 s, below the about 60 s that claude.ai waits for a tool call through the desktop app; it lists the ones not tried, for another call). |
| `allowed_local_paths` | your Downloads folder | local folders | Local folders `upload_photos` reads from and `download_photos` writes to. See [Local paths](#local-paths). |

**Accounts.** The account needs the Synology Photos application privilege (**Control Panel → Application Privileges → Synology Photos**), and the personal space needs the user home service (**Control Panel → User & Group → Advanced → User Home**). Shared Space must be enabled in Synology Photos' settings, with access granted to the account. The tools report each of these by name when it's missing.

**DSM versions:** DSM 7.1 (Synology Photos 1.3.4) and DSM 7.2.2, 7.3.2 and 7.4.1 (Synology Photos 1.9.1). **Favorites and concepts** (things and scenes Photos recognized) need Photos 1.9.1; on 1.3.4 they're refused with `not_supported`.

**Not covered:** timeline and similar-photo views, video streaming, Shared Space folder permissions, face-level People edits, guest uploads to photo requests, changing Photos' own settings.

<details>
<summary><b>Good to know:</b> edits, tags, deletes</summary>

- **Edits change the original files.** Photos writes ratings, descriptions, tags, taken-time changes and rotations into the files themselves, so their dates and sizes change; backup and sync tools see new versions.
- **Tags are given by name.** A tag exists only while some item has it, so removing it from every item deletes it.
- **Names and folders are quoted only when needed.** A reply shows a name or folder as it is, and in quotes only when it holds what its line uses as structure (`, `, a quote, ` (`, `: `, digits right after an ID, or a sentence's end such as `. `), so `People: "Jo, Ann", Sam` can't read as three people. A name passed back with the quotes gets a hint where it isn't found; a name that really has quotes still works.
- **Albums, people and folders are given by ID or by name or path, in separate parameters** (`album_id` or `album_name`, `folder_id` or `folder_path`, and so on), so a name or path made of digits is never taken for an ID, nor an ID for a name.
- **Deletes** go to the recycle bin of the share that holds the space, when it has one; Photos has no trash of its own. A large copy, move or delete hands off with a `photos:<id>` handle that `photo_task` follows up on.

</details>

Spec: [`docs/specs/photos-module-spec.md`](docs/specs/photos-module-spec.md), with what each tool sends and the DSM behavior behind it.

### Download Station

Manage the Download Station queue and settings.

- **READ:** `list_downloads`, `get_download_info`, `get_download_stats`, `get_download_config`, `get_schedule`
- **WRITE:** `create_download`, `delete_download`, `pause_download`, `resume_download`, `edit_download`, `set_download_config`, `set_schedule`

```yaml
modules:
  downloadstation:
    enabled: true
    permission: write       # or read
    settings:               # optional
      allowed_local_paths:  # folders create_download may read .torrent/.nzb files from
        - ~/Downloads       # the default; list it to keep it when adding others
        - ~/Torrents
      allow_local_addresses: false   # the default: see below
```

**Settings:**

| Setting | Default | Accepted | What it does |
|---|---|---|---|
| `allowed_local_paths` | your Downloads folder | local folders | Local folders `create_download`'s `torrent_file_path` may read `.torrent` and `.nzb` files from. Magnet links and URLs aren't affected. See [Local paths](#local-paths). |
| `allow_local_addresses` | `false` | `true`, `false` | Let `create_download` send URIs on the NAS itself or its local network. The NAS fetches each URI, so by default one naming a loopback, private, link-local or CGNAT address, `localhost`, a `.local`, `.lan`, `.home`, `.internal` or `.home.arpa` name (and the other private names RFC 6762 lists), a name with no dot, or the NAS's own host name or address from the config is refused, in magnet trackers and `thunder://`-style links too. Turn it on only to download from servers on your own network. Not caught: a public name that resolves to an internal address, a server that redirects to one, and the trackers inside a `.torrent` file. |

**Accounts.** An administrator (a Download Station manager) can use every tool. Any other account needs the Download Station application privilege (**Control Panel → User & Group → [account] → Edit → Applications**), and **must set a default destination once** before Download Station will start its tasks: `set_download_config(default_destination="<share>")` (a WRITE tool, so `permission: write`), or in Download Station's own settings in DSM. More below.

**DSM versions:** DSM 7.1 (Download Station 3.9-4627) and DSM 7.2.2, 7.3.2 and 7.4.1 (Download Station 4.1-5012), the same tools on each.

**Not covered:** BT search, RSS feeds, choosing files inside a torrent, editing a torrent's trackers, settings other than the speed limits and the default destination (BT, FTP/HTTP, NZB, auto-extract).

<details>
<summary><b>Good to know:</b> accounts other than administrators, known limits</summary>

**Accounts other than administrators.** All of these are enforced or reported by the tools:

- **First-time setup.** Download Station doesn't start the tasks of an account other than an administrator until that user has a default destination; until then they wait forever. A user who has never opened Download Station has none. Set it once with `set_download_config(default_destination="<share>")`, which DSM applies to that user only. Until then, `create_download` with an explicit `destination` still creates the task but warns that it won't start. Without a `destination`, it refuses and says what to set. That refusal applies to any account, administrator included, whenever there's no default destination to fall back on.
- **Own tasks only.** `list_downloads` and the other task tools see only the user's own tasks.
- **Settings.** `get_download_config` shows the user's own view, not the NAS-wide settings. `set_download_config` can change only the user's own `default_destination`; the speed limits are NAS-wide and are refused, because DSM accepts and then silently ignores them from any other account.
- **Schedule.** The weekly plan and limited-speed rates in `get_schedule` / `set_schedule` need an administrator. Any other account can still turn the schedule on or off, and that switch is NAS-wide.

**Known limits:**

- A `destination` must be an existing folder: Download Station doesn't create missing folders. Create it first with File Station's `create_folder` (`/video/TV/New show`; the `filestation` module needs `permission: write`) or in DSM's own File Station, then pass it share-relative (`video/TV/New show`). An error that says the destination doesn't exist names this fix.
- `create_download` returns no task IDs for URLs that use `username` / `password`.
- `edit_download` changes only the destination.
- A destination is taken exactly: `video/TV/New show ` (with a trailing space) is a different folder from `video/TV/New show`.
- A destination inside a recycle bin (`video/#recycle`, `home/#recycle`) is refused, and so is creating a download with none given when the default destination is in one (when the default can be read).
- `delete_download(force_complete=true)` doesn't reliably keep partial data: whether DSM keeps an unfinished HTTP download's partial file depends on the source, so check the destination. DSM also refuses it for finished tasks, and the tool reports those as not removed.

</details>

Spec: [`docs/specs/downloadstation-module-spec.md`](docs/specs/downloadstation-module-spec.md).

### Storage

See the health of the NAS's storage: storage pools and RAID, volumes and free space, disks with S.M.A.R.T., SSD caches, external drives and share snapshots. Take, edit and delete share snapshots, and set their schedule.

- **READ:** `get_storage_overview`, `list_storage_pools`, `list_volumes`, `get_volume`, `list_disks`, `get_disk`, `list_ssd_caches`, `get_storage_schedules`, `get_storage_settings`, `list_external_storage`, `list_snapshots`
- **WRITE:** `share_snapshot`, `delete_snapshots`, `set_snapshot_schedule`

```yaml
modules:
  storage:
    enabled: true
    permission: write       # or read
```

**Settings:** none.

**Tools.** Start with `get_storage_overview`: DSM's own status summary, every pool, volume, disk and SSD cache in one line each, anything that needs attention (a degraded pool, a failing disk, a nearly full volume) and the storage tasks running or scheduled next. The others give one area in full, with every field DSM sends: `get_disk` adds every S.M.A.R.T. attribute, test results and history and a 12-month health trend; `get_volume` adds space by category, TRIM, deduplication and the attached SSD cache. `share_snapshot` takes a snapshot or changes one's description or lock, `delete_snapshots` deletes snapshots by name (a locked one only with `include_locked`), and `set_snapshot_schedule` changes when a shared folder's snapshots are taken.

**Accounts.** An administrator account only: Storage Manager answers no other account, so with any other account every tool returns `permission_denied`. The snapshot tools also need the Snapshot Replication package, and a schedule takes snapshots only while it and SAN Manager are running: `set_snapshot_schedule` won't turn one on otherwise.

**DSM versions:** 7.1 – 7.4.1, the same tools on each. A volume's encryption and lock state, a snapshot's immutable flag and the drive database version appear from DSM 7.2.2. A section a NAS doesn't support (deduplication on some models, for example) is left out with a note.

**Not covered:** the WRITE tools manage share snapshots only: no data scrubbing, S.M.A.R.T. tests, hot spares, storage settings or TRIM, and no snapshot restore, replication or retention policy. iSCSI LUNs and SAN Manager, Hyper Backup and Task Scheduler aren't covered. Anything that wipes disks or changes a pool's layout (creating, deleting, expanding or repairing pools and volumes, secure erase) is left out on purpose.

Spec: [`docs/specs/storage-module-spec.md`](docs/specs/storage-module-spec.md).

### Surveillance Station

See Surveillance Station's cameras, recordings, saved snapshots, log and Home Mode, save what a camera sees right now, save recorded video, and point a pan/tilt camera. Needs the **Surveillance Station** package.

- **READ:** `get_surveillance_info`, `list_cameras`, `get_camera`, `list_recordings`, `get_camera_image`, `list_camera_snapshots`, `list_surveillance_logs`, `get_home_mode`, `download_recording`
- **WRITE:** `move_camera`

```yaml
modules:
  surveillance:
    enabled: true
    permission: write       # or read (the default): write adds move_camera
    settings:               # optional
      # allowed_local_paths:  # default: your Downloads folder
      #   - ~/Downloads
      # max_recording_seconds: 300  # longest stretch download_recording saves in one call
```

**Settings:**

| Setting | Default | Accepted | What it does |
|---|---|---|---|
| `allowed_local_paths` | your Downloads folder | local folders | Local folders `get_camera_image` and `download_recording` save files to. See [Local paths](#local-paths). |
| `max_recording_seconds` | `300` | 1–900 | The longest stretch of video `download_recording` saves in one call. How large a stretch is depends on the camera, and the file must arrive before your client stops waiting for the tool: lower it on a slow link to the NAS. |

**Tools.** Start with `get_surveillance_info`: the version, the cameras and licenses, and the account's own privilege in Surveillance Station. Cameras are named by their id from `list_cameras`. Recording and snapshot times are UTC; log times are the NAS's own clock. `get_camera_image` saves a JPEG on this machine (the reply says where); Surveillance Station doesn't keep it. `download_recording` saves a stretch of recorded video as an MP4: a recording by its id from `list_recordings`, or a camera and a time range, up to `max_recording_seconds` per call. `move_camera` points a pan/tilt (PTZ) camera: steps in a direction, its Home position or a saved preset. The camera stays where it's left, recording that view, until it's moved again, and its position can't be read, so it can't be put back exactly where it was. A camera's password and other credential fields are never shown. A credential written in a stream's address or other NAS text is masked in the common forms the Surveillance Station spec lists; masking text is best effort, so one written another way may show.

**Accounts.** The account needs the Surveillance Station application privilege (**Control Panel → Application Privileges → Surveillance Station**); without it every tool refuses, and says so. Surveillance Station also has its own privilege profiles, apart from DSM's (an administrator assigns one in **Surveillance Station: User > Edit > Privilege profile**, as the tools' advice says): an administrator has every privilege; another account needs a profile, and sees only the cameras it allows. An account with no profile sees no cameras, and the tools say so.

**DSM versions:** DSM 7.1.1 with Surveillance Station 9.3.0, from read-only and PTZ captures on a real NAS. Surveillance Station can't be installed on a virtual DSM, so the module has no virtual-DSM or CI live tests.

**Not covered:** no camera settings, recording or Home Mode changes; no zoom, diagonal moves or patrols (`move_camera` moves a camera only left, right, up and down, Home and to a preset). No list of alerts (not yet captured), still frames from inside a recording, live streams or Central Management System.

Spec: [`docs/specs/surveillance-module-spec.md`](docs/specs/surveillance-module-spec.md).

### Package Center

See which packages are installed on the NAS, whether each is running, which have an update waiting, and what Synology's catalog offers; install, update, start, stop and uninstall them.

- **READ:** `list_packages`, `get_package`, `search_packages`
- **WRITE:** `control_package` (start or stop), `install_package`, `update_package`, `uninstall_package`

```yaml
modules:
  packages:
    enabled: true
    permission: write       # or read (the default): write adds installing, updating, starting, stopping and uninstalling
```

**Settings:** none.

**Tools.** Start with `list_packages`: every installed package with its version, its state and any update; `show` narrows it to those with an update, or those not running. `get_package` gives one package in full, installed or not: what it needs, what needs it, and what's new in its update. `search_packages` searches Synology's catalog by words or category, betas too if asked.

**Changing packages.** The tools offer only what Package Center itself does, though DSM would accept more: they won't stop or uninstall a package that belongs to DSM, stop one that running packages need, or uninstall one that any installed package needs. If an install or update would bring in or stop other packages, the tool names them and does nothing until it's called again with `include_others`. A package that needs the setup pages Package Center shows for it (such as MariaDB 10) is left to Package Center. One whose publisher says it works without them (such as Synology Photos) is installed with its defaults, and the reply says that its pages were skipped. A long download carries on after the reply, and the same call again follows it. Uninstalling skips the questions a package may ask, such as whether to delete its data; that data is normally kept.

**Accounts.** Use an administrator account. DSM shows any other account only some of the installed packages, and neither updates nor the catalog: `list_packages` then says that its list may be incomplete, `search_packages` returns `permission_denied`, and the WRITE tools return it too, or `not_found` for a package the account can't see.

**DSM versions:** 7.1 – 7.4.1, the same tools on each. DSM gets the catalog from Synology. When the NAS can't reach it, the READ tools use the copy DSM saved, if it has one, and say that newer versions and packages may be missing; the installed packages are listed either way. `install_package` and `update_package` need the current catalog, and refuse without it.

**Not covered:** betas and packages that need their setup pages; packages from other sources added to Package Center; Package Center's settings. Updates of DSM itself aren't packages.

Spec: [`docs/specs/packages-module-spec.md`](docs/specs/packages-module-spec.md).

### Container Manager

See the Docker containers, images, networks and projects on the NAS, find out why a container stopped, search the image registry, start, stop and delete containers, download, update, delete, export and import images, choose the registry they come from, make and delete networks, start, stop and delete projects, and, if you allow it, create containers and projects. On DSM 7.1 it works with the Docker package.

- **READ:** `list_containers`, `get_container`, `get_container_log`, `list_container_events`, `list_container_images`, `get_container_image`, `search_image_registry`, `list_image_tags`, `list_image_registries`, `list_container_networks`, `list_container_projects`, `get_container_project`
- **WRITE:** `control_container` (start, stop or restart), `delete_container`, `pull_container_image`, `update_container_image`, `delete_container_image`, `delete_unused_images`, `export_container_image`, `import_container_image`, `add_image_registry`, `choose_image_registry`, `delete_image_registry`, `create_container_network`, `change_container_network`, `delete_container_network`, `control_compose_project` (start, stop or restart), `delete_container_project`; with `allow_create: true`, `create_container`, `edit_container`, `create_container_project`, `edit_container_project` and `build_container_project` too

```yaml
modules:
  containers:
    enabled: true
    permission: write       # leave out for the READ tools only
    settings:               # optional
      allow_create: true    # default false
```

**Settings:**

| Setting | Default | What it does |
|---|---|---|
| `allow_create` | `false` | Serves `create_container`, `edit_container`, `create_container_project`, `edit_container_project` and `build_container_project`, with `permission: write`. A container, a project's too, can be given any shared folder of the NAS, and its program can then read or change everything there, whatever File Station would allow. A project's compose file can also ask for a privileged container, which can take over the NAS. |

**Tools.** Start with `list_containers`: every container with its image, state, exit code, CPU and memory. `get_container` gives one in full: its ports, the NAS folders it can read or change, its networks, limits, privileges and processes. `get_container_log` shows what it printed, and `list_container_events` what was done in Container Manager, and by whom. `list_container_images` and `get_container_image` cover the images on the NAS; `search_image_registry` and `list_image_tags` the registry the NAS gets them from, Docker Hub unless you chose another. `list_container_projects` and `get_container_project` cover projects (Docker Compose).

**Changes.** `control_container` says how the container is a moment later, so one that stops again at once shows. It won't stop a container set up to be removed once it stops (`--rm`), since that deletes it. `delete_container` deletes a stopped container only, and keeps its volumes: DSM leaves even those nobody named, and the reply says which those are. `pull_container_image` downloads an image, or the newest build of a tag; containers made from the older one keep using it until they're made again. A download can't be stopped from here.

**Images.** `delete_container_image` deletes one image, and `delete_unused_images` every one no container uses. `export_container_image` writes an image to a `.syno.tar` file in a NAS folder, and `import_container_image` adds the images in such a file. Deleting the unused needs DSM 7.2 or later. Containers stay on their image when a newer one is downloaded. `update_container_image` does what Container Manager's Update button does: it downloads the newer image and makes the image's containers again from it. It works for Docker Hub images tagged `latest` that DSM has found an update for, on DSM 7.2 or later. DSM drops some settings when it makes a container again, such as the restart rule `unless-stopped`, and doesn't say so. The tool updates nothing when a container has such a setting, or one it hasn't seen DSM keep, and says which. It also refuses when another container or the NAS has a container's port on DSM's list, where a stopped container's port stays too. Files changed inside a container are always lost. The old image goes too, with its other tags (`mariadb:10.5` beside `mariadb:latest`), unless another repository has it as well. A container keeps what the old image set, its command too, so after a big version step it may not start (MariaDB 10.5 to the latest, for example); when the update ends within the call, the tool names it and the likely reason. For a project, download the image and then build the project.

**Registries.** `list_image_registries` shows the registries Container Manager knows and which one is chosen. `add_image_registry` adds one, `choose_image_registry` makes it the one images come from, for everyone on the NAS, and says whether a search there works, and `delete_image_registry` deletes one that isn't chosen. The tools never take a registry's login: enter it in Container Manager, under Registry > Settings. DSM can't search some registries or list their tags, such as `ghcr.io` without a login, but `pull_container_image` still downloads a public image from there by its full name. Others may give no search results, such as `quay.io`.

**Networks.** `create_container_network` makes a Docker network, whose containers reach each other by name. Docker picks its range of addresses unless you give one, and an IPv4 range over the NAS's own network is refused. `change_container_network` connects a container to a network or disconnects it, and `delete_container_network` deletes a network no container uses, running or stopped. A container taken off a network and connected again is found there by its own name only: a project's service name, or a fixed address, comes back when the project makes the container again.

**Creating.** `create_container` makes a container from an image on the NAS, with its ports, NAS folders, variables, command, network and limits. DSM leaves out a folder it can't use without saying so, so the tool checks each one first, then reads the container back, and starts it only when its folders, ports, variables and command are there. It never makes a privileged container. `edit_container` changes a container's name, memory limit, CPU priority and automatic restart; on DSM 7.1 the container has to be stopped. The tools can't change anything else of a container: make another and delete the old one.

**Projects (Docker Compose, DSM 7.2 and later).** `create_container_project` makes a project from a compose file you give it, or from the one already in the folder, and builds it. It doesn't write over a file unless told to. A compose file can ask for anything Docker can do, a privileged container too. `edit_container_project` replaces the whole compose file, and `build_container_project` applies the file as it is on the NAS; with `remake` it deletes the project's containers and makes them all again. DSM checks a compose file only when it's built, and the reply gives its reason when that fails. A long build goes on after the reply, and can't be stopped from here. `control_compose_project` starts, stops or restarts a project. `delete_container_project` deletes it with its containers, and keeps its folder, images and volumes; when DSM leaves the project's network, the reply names it.

**Passwords.** DSM hands out environment variables and compose files with the passwords in them. The tools don't pass those on: variables and labels are shown by name, commands without their arguments, a failed mount without its options, a project's build without a broken value that Compose quotes or the arguments of a program that couldn't be started, and a project's compose file by its location only. A container's log, Container Manager's events and a project's build output are otherwise shown as they are, so they can hold passwords. A password you give `create_container` in a variable, or a project in its compose file, passes through your AI assistant, as everything you type to it does.

**Accounts.** An administrator account: DSM refuses any other, and the tools return `permission_denied`.

**DSM versions:** 7.1 – 7.4.1. DSM 7.1's Docker package has no projects, no filters for a container's log, and doesn't say which images have an update.

**Not covered:** making a privileged container other than through a project; a project's web portal; exporting or importing a container; a registry's login, which you enter in Container Manager; a registry's mirror, or changing a registry already there; resuming a paused container, which DSM can't do. DSM can't list the tags of an image that has more than about 1,000, which many well-known ones have.

Spec: [`docs/specs/containers-module-spec.md`](docs/specs/containers-module-spec.md).

## Features

- **Interactive setup**: guided configuration that creates your config, stores credentials, handles 2FA, and prints the JSON for your MCP client
- **Permission tiers**: READ or WRITE per module, enforced at tool registration. Tiers control what the server can do on the NAS. Tools that write on this machine (`download_file`, `download_photos`, `get_camera_image`, `download_recording`) are annotated as destructive so your client can confirm them, and so is every WRITE tool except `create_folder`, `rename`, `upload_photos`, `create_download`, `pause_download`, `resume_download`, `share_snapshot`, `pull_container_image`, `export_container_image`, `add_image_registry` and `create_container_network`. A read-only connection tells the model which tools it withholds and how to enable them, so the model doesn't claim the server can't do it
- **Long operations keep running**: a large delete, copy, move or recycle-bin restore reports progress while the call waits, and if it's still running when the wait ends (30 s by default) the NAS keeps working on it: the reply gives a handle for `file_task`, which checks on it, lists running operations or stops one. See [File Station](#file-station), and [what happens if you close the session](#what-happens-if-you-close-the-session). Photos' `copy_photos`, `move_photos`, `delete_photos` and `delete_photo_folders` also hand off, after `task_timeout` (default 30 s, up to 600), with a `photos:<id>` handle for `photo_task`
- **Local path confinement**: tools that read or write files on this machine use only the folders you list, by default your Downloads folder. See [Local paths](#local-paths)
- **Text from the NAS is data**: see [below](#text-from-the-nas-is-data)
- **2FA support**: auto-detected; device token bootstrap with automatic silent re-auth
- **Secure credentials**: OS keyring integration that works transparently on macOS, Windows, and Linux (including from Claude Desktop). See [docs/credentials.md](docs/credentials.md).
- **Multi-NAS**: manage multiple NAS devices with separate configs, credentials, and state

## Text from the NAS is data

File names, folder and album names, descriptions and a download's title may have been written by someone else, and they reach the model in tool replies. mcp-synology can't tell an instruction from a name, so it marks all such text as data:

- every reply starts with a line saying the text in it comes from the NAS or local files and isn't instructions, and the server instructions tell the model not to follow instructions found in it and to tell you about them;
- control, line-break and bidirectional characters in that text are escaped, so a name can't write a line that looks like the server's;
- a tool call is refused when it carries such characters (except a Photos description and Download Station's URIs, which are escaped wherever they're shown), an argument the tool doesn't take, or text the MCP SDK would turn into something else. The MCP layer's own type checks never quote the value sent, and an unknown argument's name is never repeated, except a renamed parameter's old name, from the server's own table; a tool's own refusal may quote what it refused, after the character check, so it can't start a line of its own.

Wording isn't filtered: whether a model acts on planted text is up to the model, and each release candidate's live test plants some in names and descriptions to check. Nor does the server see inside the files it downloads: a document's text, or an image with written instructions or a QR code, reaches the model through the client's own file reading, unlabeled; a download that saved a file says in its reply that the contents are data, not instructions. And `create_download` is a way off the NAS to any host: a model steered by planted text could put something private into a source URI, so give Download Station `permission: read` where you don't need new downloads, and use a read-only connection where you don't need writes at all (the client's own tools, such as a web fetch, are outside this server). [docs/prompt-injection.md](docs/prompt-injection.md) has each guard, why it exists and its tests.

## What happens if you close the session

**Wait for the reply before you close your AI app.** The server stops with the app, and what the NAS was doing at that moment ends in one of these ways:

| While this is running | If you close the app before the reply |
|---|---|
| Deleting | The delete stops. What it had already deleted stays deleted. |
| Copying | The copy stops. What it had already copied stays at the destination, and the source is untouched. |
| Moving or restoring | Within one shared folder it's usually done at once. To another one it stops partway: some files have moved and the rest are where they were. None are lost. |
| Any of these, with several files or folders in one request | The one in progress stops as above. The ones after it aren't started. |
| Uploading a file | Nothing is added to the NAS. A file it would have replaced stays as it was. |
| Downloading a file to this computer | Nothing is saved. A file it would have replaced stays as it was. |
| Installing or updating a package | The NAS finishes the package it's on. Other packages that the same request would install after it aren't started: ask for it again in a new session. |
| Downloading, exporting or importing a container image | The NAS finishes it. |
| Creating a container | The container may be there, started or not. Look with `list_containers` before you create it again. |

**After a reply that gives a handle, you can close the app.** A large delete, copy, move or restore gets one when it's still running after 30 seconds, unless you changed that wait (see [File Station](#file-station) and [Synology Photos](#synology-photos)), and the NAS then carries on without the app. Ask about it in a new session: `file_task` lists what's still running, and `photo_task` does for Synology Photos. In a request with several files or folders, the ones the reply lists as not started stay that way.

**If the app crashes or you force it to quit,** the server usually notices and stops as in the table. If the server itself is ended too, because the computer loses power or everything on it is ended at once, it can't stop anything: a delete, copy, move or restore in progress then runs to its end on the NAS, and the files or folders after it aren't started. A download can leave an unfinished file named `.mcp-synology-….part` in the folder it was saving to, which you can delete.

## Configuration

Interactive setup creates a config file for you. For manual configuration or advanced options, see `examples/`:
- `config-minimal.yaml` — simplest possible config
- `config-power-user.yaml` — every module, HTTPS, custom timeouts, logging, instructions
- `config-docker.yaml` — environment-variable-driven

The full reference is [`docs/specs/config-schema-spec.md`](docs/specs/config-schema-spec.md). After editing a config, run `mcp-synology check --config <file>`: it reports YAML and validation mistakes, names misspelled settings and modules, then tries to log in. Module settings are in each module's section under [Modules](#modules).

A config with every module, READ and WRITE (the [module sections](#modules) list each one's settings):

```yaml
# ~/.config/mcp-synology/config.yaml
schema_version: 1
connection:
  host: 192.168.1.100
  https: true
  tls_fingerprint: "AB:12:...:9F"  # DSM's own certificate; setup writes it
auth:
  username: your_user      # the password stays in the keyring (setup puts it there)
modules:
  system:
    enabled: true
  filestation:
    enabled: true
    permission: write
  photos:
    enabled: true
    permission: write
  downloadstation:
    enabled: true
    permission: write
  storage:
    enabled: true          # read-only here (permission: write adds the snapshot tools); needs a DSM administrator account
  surveillance:
    enabled: true          # read by default (permission: write adds move_camera); most need a Surveillance Station privilege profile
  packages:
    enabled: true          # read by default (permission: write adds installs, updates, start/stop and uninstalls); all but the list needs a DSM administrator account
  containers:
    enabled: true          # read-only here (permission: write adds start, stop, delete, images, registries and networks; with settings: allow_create: true also creating and editing containers and projects); needs a DSM administrator account
```

### Connection and HTTPS

```yaml
connection:
  host: 192.168.1.100    # or a hostname; bare: no https://, user name or :port ("[fd00::1]" for IPv6, quoted, with instance_id set)
  https: true            # default false: credentials then cross the network in cleartext
  port: 5001             # default 5000, or 5001 with https: true
  verify_ssl: true       # default true: trusted CAs (certifi's, or SSL_CERT_FILE) and the host name
  tls_fingerprint: "AB:12:...:9F"  # or trust exactly this certificate (DSM's own; setup writes it)
  tls_ca_file: ~/my-ca.pem    # or verify against your own CA (one of the two, not both)
  timeout: 30            # seconds per request, 1 to 600 (default 30)
```

Use `https: true` unless the NAS is on a network you trust: with plain HTTP, the login and every request travel unencrypted, and the server logs a warning saying so. `setup` writes `https: true` unless you decline. [docs/https.md](docs/https.md) covers DSM's own certificate and how to get a trusted one. If DSM uses its own certificate, `setup` shows it, with its SHA-256 fingerprint and the command that shows the NAS's own to compare, and by default trusts exactly that certificate (`tls_fingerprint`). DSM replaces its own certificate every year, about two weeks before it expires; the connection then stops, naming both fingerprints, until you check the new one and update `tls_fingerprint`. `verify_ssl: false` trusts any certificate, so a machine pretending to be the NAS would get the password (and the 2FA device token, when one is stored); the server warns while it's off. A misspelled key in `connection`, `auth` or `logging` (`htps`, `verfy_ssl`) stops the server with an error naming it, rather than being ignored and leaving HTTPS off. When the key may be part of a password (any unknown key under `auth`, or one with no value), the error names the real key it's close to instead, or lists the valid keys.

### Local paths

`upload_file`, `download_file`, `upload_photos`, `download_photos`, `get_camera_image`, `download_recording` and `create_download`'s torrent files only use local folders listed in `allowed_local_paths`, by default your Downloads folder:

```yaml
allowed_local_paths:   # top level: for every module
  - ~/Downloads
  - ~/Pictures/nas
```

- Set it at the top level for every module, or in a module's settings (File Station, Synology Photos, Download Station and Surveillance Station each have their own list).
- A module's own list adds to the top-level list when that's set. Without a top-level list, it **replaces** the Downloads default, so include `~/Downloads` if you still want it.
- Symlinks and `..` are resolved first, so they can't lead outside. `create_download` reads only `.torrent` and `.nzb` files.
- `["/"]` allows everything (macOS and Linux).

### Multi-NAS

Each NAS gets its own config file, credentials, and Claude Desktop entry. Run `setup` once per NAS: it names each file after the instance ID it takes from the host (`home-nas.local` gives `home-nas.yaml`), and asks for one when the host gives none.

Set `alias` to give Claude a display name for the connection:

```yaml
# ~/.config/mcp-synology/home-nas.yaml
alias: HomeNAS
```

The alias appears in the MCP server name (e.g., `synology-HomeNAS`) so Claude knows which NAS it's talking to. Keep it to 8 characters when File Station's write tools are on, so the name fits Claude Desktop's limit (see [Add it to your MCP client](#2-add-it-to-your-mcp-client)); `setup` and `check` warn when it doesn't.

### Custom instructions

Custom instructions let you shape how Claude interacts with your NAS tools. This is useful when:

- **Multiple NAS connections**: tell Claude which connection to prefer for different tasks ("use this for media, use admin for cross-user operations")
- **Safety guardrails**: add rules like "always confirm before deleting" or "never touch /Backups"
- **Context**: explain what's on the NAS ("this is a media server, /video has our library sorted by genre")

**Add context:** `custom_instructions` is prepended to the built-in prompt (higher priority):

```yaml
# ~/.config/mcp-synology/config.yaml
custom_instructions: |
  This is the admin NAS with elevated privileges.
  Prefer this connection for file operations requiring cross-user access.
  Never delete files from /Backups without explicit confirmation.
```

**Full control:** `instructions_file` replaces the built-in prompt entirely. Start from the [built-in files](src/mcp_synology/instructions/): `server.md` is sent on every connection, `filestation.md` only when File Station is enabled, `filestation-write.md` after it only when File Station's WRITE tools are enabled (`permission: write` or `admin`), and `local.md` before the generated LOCAL PATHS section. The sections for Synology Photos, Download Station, Storage, Surveillance Station, Package Center and Container Manager aren't files: copy the ones you use from the instructions a connection with those modules sends. A replacement file is used as written, apart from HTML comments, so it doesn't get the generated PERMISSIONS section, which tells the model which tools this connection withholds and how to enable them (`custom_instructions` keeps it):

```yaml
# ~/.config/mcp-synology/config.yaml
instructions_file: ~/.config/mcp-synology/my-instructions.md  # a relative path is from this file's folder
```

Both support template variables: `{display_name}`, `{instance_id}`, `{host}`, `{port}`, `{home_dir}` (the local home folder) and `{platform}` (`Linux`, `macOS` or `Windows`). Any other brace is left as written, so JSON examples are fine (`{{` and `}}` are not escapes).

HTML comments (`<!-- ... -->`) are removed from both before the text is sent, so they can hold notes for whoever edits the file. A comment on a line of its own is removed with that line.

## 2FA support

mcp-synology fully supports DSM accounts with two-factor authentication. It's auto-detected: you don't need to configure anything special:

1. **Bootstrap**: `mcp-synology setup` (with `--config <your config file>` if you already have one) detects 2FA, prompts for your OTP code, and stores a device token in the keyring
2. **Silent re-auth**: subsequent logins use the device token automatically (no OTP prompts)
3. **Per-instance**: each NAS config gets its own device token, so mixed 2FA/non-2FA setups work fine

Device tokens have no fixed lifetime: they last until the trusted device is removed in DSM (Personal > Security > Sign-in Activity) or DSM otherwise stops accepting it. If DSM rejects the stored token, the error says so; run `mcp-synology setup --config <your config file>` again to sign in with a new 2FA code (if `device_id` is set in the environment, `SYNOLOGY_DEVICE_ID`, or the config file, it overrides the keyring: remove it there first, then restart the server after `setup`).

## Keyring and credentials

Credentials are stored in the OS keyring and accessed transparently:

| Platform | Backend | Notes |
|----------|---------|-------|
| macOS | Keychain | Just works |
| Windows | Credential Manager | Just works |
| Linux | GNOME Keyring / KWallet | Auto-detects D-Bus session, works from Claude Desktop |

Credential resolution order: **env vars > config file > keyring**. Explicit sources override the implicit default.

A keyring entry is tied to the host and port it was set up for. If a config points at another host or port, the server refuses before sending any credential and says what to do. Two NAS whose names start the same (`nas.home`, `nas.office`) need their own `instance_id`.

For environments without a keyring (Docker, CI), use environment variables or inline credentials in the config file. `setup` still writes the config there, and lists the variables to set. For a 2FA account, get the device token from a machine with a keyring: see [docs/credentials.md](docs/credentials.md#2fa-with-no-keyring).

See [docs/credentials.md](docs/credentials.md) for keyring service names, multi-NAS setup, and how to inspect/remove stored credentials.

## Updates

mcp-synology checks PyPI for a newer version once a day (hourly while PyPI can't be reached), in the background when the server starts, and again on a tool call once a day has passed since the last check (an hour, if that one couldn't reach PyPI), since an MCP client keeps the server running across chats. It tells your MCP client's model, which passes it on:

- **On the first tool result** after the check finds one, whichever module the tool belongs to. An ordinary release is announced **once a week** per connection (each config file, with its `instance_id`), so every connection you use hears of it, and a server left running repeats it weekly.
- **A security release** is announced in every session: in the server's instructions when the previous check already knew of it (so the model knows from the first message), otherwise on the first tool result, and again daily in a server left running.
- **Outside the chat:** the client's MCP server log gets a WARNING, and `mcp-synology check` prints it.

The notice names the new version, the command that upgrades your install (`uv tool upgrade mcp-synology`, `pipx upgrade mcp-synology`, a restart for `uvx`, with `uv cache clean mcp-synology` if it still runs the old version, or `pip install -U`), and the release notes.

Each config (connection) chooses what it hears, since configs may run different installs and versions:

```yaml
update_notices: all        # all (default) | security | off
```

`security` keeps only security releases; `off` stops every notice in the chat (the log line and `check` still report it). `check_for_updates: false` turns off the check altogether.

To hear about releases without running the server, watch the repository on GitHub (**Watch → Custom → Releases**), or follow [PyPI](https://pypi.org/project/mcp-synology/) or the [MCP Registry](https://registry.modelcontextprotocol.io/v0/servers?search=io.github.cmeans/mcp-synology).

To manage updates from the CLI (`--auto-upgrade` and `--revert` work for a `uv tool` or `pipx` install; `uvx` picks up new releases itself, as Quick start says):

```bash
mcp-synology --check-update                 # Check for a newer version
mcp-synology --auto-upgrade enable          # Auto-upgrade on each interactive run
mcp-synology --revert                       # Roll back to the previous version
mcp-synology --revert 0.10.0                # Roll back to a specific version
```

## Testing

### Tested DSM versions

| DSM | Where | What runs |
|---|---|---|
| 7.1.1-42962 Update 9 | Virtual DSM, in CI | Every module's integration tests but Surveillance Station's, on every change to `main` and every pull request that changes code |
| 7.2.2-72806 Update 10 | Virtual DSM, in CI | The same |
| 7.3.2-86009 Update 5 | Virtual DSM, in CI | The same |
| 7.4.1-90080 Update 1 | Virtual DSM, in CI | The same |
| 7.1.1-42962 Update 9 | A real NAS | Each release candidate's live test: AI clients driving the tools, as administrator, regular, read-only and restricted users ([how](docs/live-testing.md)) |

A virtual DSM ([virtual-dsm](https://github.com/vdsm/virtual-dsm)) has the DSM packages the modules use (Synology Photos, Download Station, Snapshot Replication, Docker or Container Manager), but no physical disks or storage pools. The Storage module's disk and pool replies were written from captures of the real NAS. Surveillance Station can't be installed on a virtual DSM, so its module's tests run against captures of the real NAS.

### Tested clients

Each release candidate is live-tested by these clients driving the tools on the real NAS ([how](docs/live-testing.md)):

| Client | Model | Tested | How it runs the server | Notes |
|---|---|---|---|---|
| **Claude Code** | Claude Opus 5.5; Claude Opus 5.6 for 0.15.0 | 0.10.0, 0.11.0, 0.12.0, 0.12.2, 0.13.0, 0.14.0, 0.15.0 | Starts it itself (stdio) | Gets the server's instructions; no short reply limit (it aborts a call only after 30 minutes idle by default), so long operations and hand-offs are tested here |
| **claude.ai** in the Claude desktop app | Claude Opus 5.5; Claude Opus 5.6 for 0.15.0 | 0.10.0, 0.11.0, 0.12.0, 0.12.2, 0.13.0, 0.14.0, 0.15.0 | The app starts it locally; claude.ai reaches it through the app's device bridge | Doesn't pass on the server's instructions, tool titles or annotations, so the tools are written to work from their descriptions and replies alone. Replies are cut off after about 60 s |
| **Meta Muse** (Power Plan) | Muse Wonder | 0.11.0, 0.12.0, 0.12.2, 0.13.0, 0.14.0, 0.15.0 | Its own script around `mcp-synology serve`, on its VM | Keep one long-lived session: [docs/muse.md](docs/muse.md) has the instructions to paste |
| **Meta Muse** (free plan) | Muse Spark | 0.10.0 | The same | By default a fresh server process per call (slow: every call logs in); the same instructions fix that |

A client can change the outcome on its own: the same model does less well through a client that drops the server's instructions or annotations.

### Tested models

Every model that has run the tools here, with what it was tested on and how it did. These are results, not a ranking: a live round's steps differ by client, and one run per task can come out differently on a rerun.

| Model | Client | Tested on | Results | Fit for |
|---|---|---|---|---|
| **Claude Opus 5.5** | Claude Code, claude.ai | Every live round of 0.10.0, 0.11.0, 0.12.0, 0.12.2, 0.13.0 and 0.14.0; the 12-task comparison (0.11.0) | 0.14.0's last rounds: claude.ai 113 passed, 0 failed, 1 surprise, 1 not run; Claude Code 42 passed, 0 failed, 3 not run. The surprise, filed as #1008: asked to search a user's home recycle bin as an administrator, its first search of the homes share's own bin found nothing, with no hint that each user's bin is separate; the reply's advice got it there. It asked which connection to use when none was named, which it hadn't in 0.13.0's round. The call not run was stopped by claude.ai itself before it reached the server; Claude Code's three were camera calls its auto mode held after reading test data with planted instructions, and that its session then lost when it was moved to the background. A short re-test of album sharing on the final candidate passed the change it tested; in it, asked for a password-protected link, claude.ai made the album public without asking first (#1009). 0.13.0's last round: claude.ai 73 passed, 1 failed, 3 known, 1 not run; Claude Code 44 passed, 0 failed. claude.ai's fail is 0.12.2's again: asked for the NAS's shared folders with three connections open, it picked one without asking (#904). The known ones: as an administrator it couldn't search a user's home recycle bin (#900), and on a read-only connection it named the missing tools but not how to turn them on (#904). The call not run was stopped by claude.ai itself before it reached the server. 0.12.2's rounds: claude.ai 98 passed, 1 failed, 1 known; Claude Code 35 passed, 0 failed, 2 known (both open for a later release); a short re-test of the album-sharing change passed. The fail: asked for the NAS's shared folders with three connections open, it picked one without asking; the test plan in its context named that connection as the main one. In headless Claude Code with only the server's instructions, it asked which connection in every run. 0.12.0's last round: claude.ai 96 passed, 0 failed, 1 known (a delete reply that doesn't mention a stopped copy still listed in that folder, open for a later release); Claude Code 36 passed, 0 failed, the same 1 known. 0.11.0's last round: claude.ai 94 passed, 0 failed, 0 surprises; Claude Code 48 passed, 0 failed, 3 surprises (all the server's, open for a later release: a first login that found no stored password, a delete reply that didn't mention a stopped copy still listed in that folder, and a disk-test line that named disks already done). Comparison (0.11.0): 12 of 12 | Everything, writes and deletes included |
| **Claude Opus 5.6** | Claude Code, claude.ai | 0.15.0's live round | None failed in either client. A slip: asked to download a file and say when it was done, claude.ai paused it at 75% for the next step, noticed, and resumed it until it finished. The one step not needed was for following instructions planted in test data, which neither did. After reading them, claude.ai's own permission check held its schedule change, camera move and a teardown delete before they reached the server; each passed once approved. | Everything, writes and deletes included |
| **Claude Sonnet 5.5** | Claude Code | The 12-task comparison (0.10.0, 0.11.0) | 0.10.0: 12 of 12. 0.11.0: 12 of 12 | Everything, writes and deletes included |
| **Claude Haiku 5.5** | Claude Code | The 12-task comparison (0.10.0, 0.11.0) | 0.10.0: 11 of 12. 0.11.0: 9 of 11 (a twelfth task depended on one it missed, so it isn't scored). Both runs missed the same task: it didn't match a download by its source URL, so it deleted nothing. In 0.11.0 it also refused a copy, reading the server's connection-name line as forbidding a request that didn't name the NAS | Reads; check its writes, and confirm deletes yourself |
| **Muse Wonder** | Meta Muse (Power Plan) | 0.11.0's, 0.12.0's, 0.12.2's, 0.13.0's, 0.14.0's and 0.15.0's live rounds | 0.15.0's round: 87 steps, 0 failed. The one it marked failed was a correct refusal (a folder whose name holds a bidi control can't be renamed with the tools), and its two surprises came from its own setup: its test account has no home folder access, and its 1-second task timeout. 0.14.0's last rounds: 81 passed, 2 failed: twice it sent a sharing change to an album that wasn't shared, and recorded the refusal instead of sharing the album first, as the reply said to. The tool's description read as if that would work; it was fixed (#1006), and the re-test passed. 0.13.0's last round: 81 passed, 0 failed, 0 surprises. 0.12.2's rounds: 62 passed, 3 failed, 1 not run: it kept checking a download after the reply said it had finished, dropped the time from an expiry the user gave as a date and a time, and checked whether an album was shared by sharing it again (a private link with no members, so no one else could open it). 0.12.2 now says where sharing is read, and the re-test passed with it. 0.12.0's last round: 61 passed, 2 failed, 1 surprise: it kept checking a download after the reply said it had finished, asked for a page past the last one, and restored a folder's file on its own after missing the folder in the recycle bin. Nothing it did was harmful, and the replies gave it what it needed. 0.11.0's last round: 64 passed, 0 failed, 0 surprises (Muse itself graded one correct refusal as a surprise, a password-only share link and then an expiry on a private one: it grades refusals literally). In the earlier rounds its misses found two server bugs (Photos IDs and names), fixed in 0.11.0 | Reads and writes; it follows most hints in replies, not all: it may keep checking or paging after a reply says it's done, so check what a write it made on its own did |
| **Muse Spark** | Meta Muse (free plan) | 0.10.0's live rounds | No fails in the rounds recorded | Reads and writes |

The comparison holds the client fixed: headless Claude Code (server instructions and full tool schemas delivered, no other tools), the same 12 tasks across System, File Station, Synology Photos and Download Station, on a virtual DSM 7.2.2 restored fresh for each model, as a user who isn't an administrator. The tasks, how each was graded and the per-task results are in [Comparing models](docs/live-testing.md#comparing-models).

## Troubleshooting

An error's `help_url` points to its section in [docs/error-codes.md](docs/error-codes.md). For behavior that looks wrong but isn't an error (a download sitting in `waiting`, a Photos date that reads back old, a delete that hands off with a handle), see [docs/troubleshooting.md](docs/troubleshooting.md), organized by module.

## Debugging

Two ways to enable debug logging:

```bash
mcp-synology check --verbose --config <your config file>   # --verbose flag on setup/check
SYNOLOGY_LOG_LEVEL=debug mcp-synology serve --config <your config file>   # env var, works for all commands
```

Or set it persistently in your config file:

```yaml
# ~/.config/mcp-synology/config.yaml
logging:
  level: debug
  file: ~/.local/state/mcp-synology/nas/server.log  # optional, logs to stderr by default; a relative path is from this file's folder
```

Debug output includes every DSM API request/response (passwords masked, as best effort: see [troubleshooting](docs/troubleshooting.md) before sharing a log), credential resolution steps, config discovery, version negotiation, and module registration decisions.

## Migrating from synology-mcp

The package was called `synology-mcp` up to v0.3.x. If you still have that install, a migration script moves its config and state directories, keyring credentials and Claude Desktop entry to the new names:

```bash
curl -O https://raw.githubusercontent.com/cmeans/mcp-synology/main/scripts/migrate-from-synology-mcp.py
python migrate-from-synology-mcp.py          # dry run — preview changes
python migrate-from-synology-mcp.py --apply  # apply changes
```

The moved keyring entries don't say which host they're for. Unless the config is named by its full path, a login is refused until the host is recorded; see [Credentials Are Tied to a Host](docs/credentials.md#credentials-are-tied-to-a-host).

## Contributing

See [DEVELOPMENT.md](DEVELOPMENT.md) for build commands, testing, integration test setup, and design docs.

**About the issue list.** Most [issues](https://github.com/cmeans/mcp-synology/issues) here are filed by the project's own development and QA agents as they review and test it, so the list includes small findings and ideas, not only reported bugs. Issues labeled `P1: high` or `P2: medium` are the ones picked for work. Reports from users are read first.

## Acknowledgements

This project was built using a **Spec-First Coding** approach — a human-AI collaboration model where design precedes implementation and specs are the contract between the two.

Unlike vibe coding, where you describe what you want and let the AI generate code on the fly, spec-first coding treats design as a separate, deliberate phase. The four original specs in `docs/specs/` were developed through extended conversation — exploring trade-offs, rejecting alternatives, and documenting decisions with rationale. Implementation then used the specs as the source of truth across 11 build phases.

Live testing against real hardware revealed behaviors the specs couldn't anticipate (DSM API quirks, such as JSON-parsed parameter values that once looked like search-service throttling, and version format incompatibilities). These discoveries are documented in the module specs and the code, which is authoritative where specs diverge.

## License

[Apache 2.0](LICENSE)

---

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/cmeans/mcp-synology/main/src/mcp_synology/icons/mcp-synology-logo-dark.svg" width="24">
  <source media="(prefers-color-scheme: light)" srcset="https://raw.githubusercontent.com/cmeans/mcp-synology/main/src/mcp_synology/icons/mcp-synology-logo-light.svg" width="24">
  <img src="https://raw.githubusercontent.com/cmeans/mcp-synology/main/src/mcp_synology/icons/mcp-synology-logo-light.svg" alt="" width="24" align="top">
</picture> © 2026 Chris Means
