# Download Station Module — Tool Specifications

> **Version:** 0.6 | **Updated:** 2026-10-11. First living spec for this module (#137), written from the shipped code and the behavior verified against live DSM in #123/#125, #128/#130, #124/#133, #140/#141, #143/#144, #136/#146 and #145. Tool count: 5 READ + 7 WRITE = 12.
> **Parent doc:** `docs/specs/architecture.md`
>
> **Verified on:** DSM 7.1 with Download Station 3.9-4627, and DSM 7.2.2 with Download Station 4.1-5012 (vdsm, admin and non-admin personas), plus a real NAS (DSM 7.1.1, 1,214 tasks) for scale. Where the official DS Web API guide and DSM disagree, this spec follows DSM.
>
> Kept in sync with the code by `tests/test_module_specs.py`: tool headings, permission tiers, parameter names and the exact LLM-facing descriptions must match what ships. The pre-verification design note this module was first built from was never committed and is superseded by this document.

## Module Metadata

```python
MODULE_INFO = ModuleInfo(
    name="downloadstation",
    description="Manage Synology Download Station tasks, schedule, and configuration",
    required_apis=[
        ApiRequirement(api_name="SYNO.DownloadStation.Task", min_version=2),  # Task.edit is v2 only; the rest is v1
        ApiRequirement(api_name="SYNO.DownloadStation.Info", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.DownloadStation.Schedule", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.DownloadStation.Statistic", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.DownloadStation2.Task", min_version=2, optional=True),
        ApiRequirement(api_name="SYNO.DownloadStation2.Settings.Scheduler", min_version=1, optional=True),
    ],
    tools=[...],  # 5 READ + 7 WRITE, below
    settings_schema=DownloadStationSettings,
)
```

Like every module, it loads only when it's listed: add `downloadstation` under the top-level `modules:` key of the config file (or the per-NAS file). The tools register from the config alone. If the Download Station package isn't installed on the NAS, every call fails with `api_not_found`. The RSS and BT search APIs are declared for the planned Phase 3 and have no tools yet.

---

## Design Conventions

### Two API families

| Family | Used for | Notes |
|---|---|---|
| v1 `SYNO.DownloadStation.*` (`Task`, `Info`, `Schedule`, `Statistic`) | Listing, task info, pause/resume/edit/delete, config, schedule flags, stats | Task `status` is a **string** (`"downloading"`, `"seeding"`, …), except after the first entry of a `getinfo` for a list of IDs, where it's an integer (see `pause_download`). There's no server-side status filter. Global config writes go through `Info.setserverconfig`; there is no `setconfig`. |
| DS2 `SYNO.DownloadStation2.*` (`Task`, `Settings.Scheduler`) | URI and torrent creation (returns task IDs), the true queue total, the weekly plan and its limited-speed rates | JSON-format API: string values are JSON-encoded. `Settings.Scheduler.set` does **no** server-side validation and stores whatever it is given. |

### Transport

- **Everything is GET,** per the project rule, with **one scoped exception:** URI `Task.create` (DS2 v2, and the v1 fallback) is sent as a form POST through `DsmClient.request_form_post()`. A GET URL past about 8 KB gets HTTP 414 from DSM (a magnet with many trackers, or a URI list), and a GET would put source-URL credentials in access logs. Nothing else may use `request_form_post()`.
- **Torrent and NZB upload** is a DS2 multipart POST (`create_with_file` in `torrent.py`, file part named `torrent`).
- **Version pins:** `Task.edit` is pinned to exactly v2 (it doesn't exist at v1). DS2 `Task.create` and DS2 `Task.list` are pinned to v2.
- **Never retried blindly:** both create paths, URI create (`request_form_post()`) and torrent/NZB upload (`upload_multipart(..., creates=True)`), send through `_guarded_post()`. A timeout maps to `timeout`, a connection failure or a non-2xx response to `unavailable`, and an HTTP 414 to `invalid_parameter`, all with `retryable: false`, because DSM may already have created the task; all but the 414, whose advice is to send a smaller request, suggest checking before retrying. A certificate the connection doesn't trust is refused before anything is sent, so it gets the certificate's explanation instead (#886). A message is never empty (#155). A local file whose size changes while it's being sent is `filesystem_error` with `retryable: true` (#947): the request was never completed.

### Statuses

`status_filter` groups DSM's string statuses:

| Filter | DSM statuses |
|---|---|
| `downloading` | `waiting`, `downloading`, `finishing`, `hash_checking`, `filehosting_waiting`, `extracting` |
| `finished` | `finished`, `seeding` |
| `paused` | `paused` |
| `error` | `error` |
| `all` | everything |

A failed task's status carries DSM's reason from `status_extra.error_detail`: `error (broken_link)` for a source that answered 404 (seen on DSM 7.2.2). It's shown in both `list_downloads` rows and `get_download_info`'s Status line (#147).

### Destinations

Download Station takes share-relative paths (`video/Torrents`), while File Station shows `/share/...`. DSM rejects the slash form: 403 "Destination doesn't exist" on create, and 100 "Unknown error" on edit (DSM 7.2.2). So `create_download`, `edit_download` and `set_download_config(default_destination=...)` drop the `/` at either end before sending (`" /writable/"` → `writable`). Otherwise a destination is taken exactly, by the shared part rules (`core/nas_paths.py` `check_parts`, #510): only whitespace before a leading `/` is padding. Download Station reaches a folder whose name starts or ends with whitespace exactly (`video/x/foo ` and `video/x/ foo` are folders beside `video/x/foo`; vdsm, DSM 7.1, 7.2.2, 7.3.2 and 7.4.1, `mcptest`), so the old `strip()` sent a task to another folder. A destination with no share left (`/`, empty), a NUL (DSM cuts the path there: `Task.create` and `Task.edit` into `x/foo<NUL>y` both went to `x/foo`, and `Info.setserverconfig` stored `x/foo`), an empty part (`video//x`, `//video`) or a `.` or `..` part (`video/../photo`, or padded with any whitespace, `video/ .. /x`, #449) gets `invalid_parameter`, naming the caller's argument (`destination`, or `default_destination` for `set_download_config`) (#147). So does a destination inside a recycle bin, or a bin itself, by the shared rule (`bin_index`, #880, as #870 does for File Station): `video/#recycle`, `video/#recycle/sub`, the caller's own home bin `home/#recycle` and an administrator's view of a user's, `homes/<user>/#recycle`, are refused before any request (`#RECYCLE`, a padded `#recycle `, or a `#recycle` folder below a share's top, `video/x/#recycle`, is no bin and is sent): what lands in a bin doesn't show where it was meant to go and can go when the bin is emptied, and a `default_destination` there would send every later download into it. DSM doesn't refuse one itself: on vdsm (DSM 7.1, 7.2.2, 7.3.2 and 7.4.1, as the test user), DS2 and v1 `Task.create`, `Task.edit` and `Info.setserverconfig` all accepted `home/#recycle` and stored it (pre-QA on #880). A `create_download` with no `destination` whose stored default is in a bin (set through DSM's API by another client, or before #880) is refused the same way when the default can be read (`Info.getconfig`; when it can't, the request goes out without one, as before), suggesting a `destination` or another default, the default written with `shown()`. DSM answers 403 to `//`, `.` and `..` destinations itself. **Download Station's v1 CGIs (`DownloadStation/task.cgi`, `info.cgi`, …) read a `+` in a query string as a plus, not a space**, and httpx writes a space as `+`. So `Task.edit` into `video/a b` went to `video/a+b`: it moved the task there when that folder existed (and answered success), and otherwise answered 100; `Info.setserverconfig` stored `video/a+b`, or answered 401. Every destination with a space was affected, `video/TV Shows` included. The client now sends those CGIs' GET queries with each space as `%20` (`_reads_plus_literally`, #510), which reaches the exact folder (inner, leading and trailing spaces and a blank name; vdsm, DSM 7.1, 7.2.2, 7.3.2 and 7.4.1). `entry.cgi` (File Station, DS2, so DS2 `Task.create`) reads `+` as a space. The v1 `Task.create` (sources with `username`/`password`, or no DS2) is a form POST to `task.cgi`, whose form body reads `+` as a space: a padded or spaced destination reaches its folder exactly (vdsm, `test_v1_create_reaches_a_padded_folder_exactly`). A folder that doesn't exist still fails at DSM, since **Download Station doesn't create missing folders** (#296; verified on vdsm 7.1 and 7.2.2 for a non-admin, see `test_missing_destination_folder_then_create_folder`): create's 403 and edit's whole-call 100 both suggest a share-relative path (`video/Torrents`, not the `/volume1/video/Torrents` real path that `get_file_info` prints) and, for a new folder, creating it first with File Station's `create_folder` (a WRITE tool) or, on a connection without it, asking the user to create it in DSM, and retrying; edit's also says to check the folder with File Station's `list_files`. Each names File Station, because on a Download-Station-only connection `create_folder` isn't registered and nothing else ties it to the File Station module. Whether DSM answers 403 or 402 to an existing folder the user can't write is not captured. Edit keeps 100's `dsm_error` code, since 100 isn't specific, but says the destination is the likely cause (#147). Destinations are displayed as DSM stores them, share-relative.

### Task IDs

DSM reads a task-ID argument (`id`) as a comma-separated list, so one ID holding a comma (`dbid_1,dbid_2`) reaches two tasks, one the caller never named (#872: against a fake DSM, `delete_download` removed both and its title read "2 of 1"; on vdsm DSM 7.2.2, `getinfo` reads `dbid_1,dbid_2` and `dbid_1, dbid_2` as both tasks). DSM trims ASCII whitespace around an ID (`dbid_1 ` reached `dbid_1`) and answers 101 to other spaces (NBSP, U+3000). Every tool that takes task IDs (`task_ids` on `get_download_info`, `delete_download`, `pause_download`, `resume_download` and `edit_download`; `helpers.TASK_ID_PARAMS`) checks them with `refuse_bad_task_ids` before any request: an empty list, an empty ID, or an ID holding a comma or whitespace (any `str.isspace()` character: refused so an ID is taken exactly, though DSM would trim ASCII whitespace) gets `invalid_parameter` naming that ID; a line break is refused first by the server's argument check (#604), with the advice to give each ID as its own list item as `list_downloads` shows it. A task ID (`dbid_…`) never holds either. Guard: `tests/modules/downloadstation/test_task_ids.py` (a structural test over every tool's parameters, and a matrix over every tool).

### Managers and non-managers

`ds_is_manager()` reads `is_manager` from `SYNO.DownloadStation.Info` / `getinfo`. It returns `None` when that can't be determined, and callers then keep their default behavior instead of failing. A non-manager is an account with the Download Station app privilege that isn't in DSM's `administrators` group: adding an account to that group makes `is_manager` true. Verified on DSM 7.1 (Download Station 3.9) and 7.2.2 (4.1) on vdsm, 2026-10-19: the non-admin `mcptest` read `is_manager: false` and didn't see the admin's task; after `synogroup --memberadd administrators mcptest` and a new login it read `true` and saw the admin's task. Removing an account from the group again wasn't tested, nor were DSM 7.2's delegated admin roles. We found no separate manager setting; Synology's API guide defines `is_manager` only as "If the logged in user is manager".

- **Sees only their own tasks,** in v1 `Task.list` and in DS2's total alike (verified on both versions). List output says "your tasks only".
- **Gets a sanitized, per-user view from `Info.getconfig`:** a null default destination, zeroed rates. `get_download_config` labels it as such.
- **NAS-wide config writes:** DSM answers success to them but ignores them, so `set_download_config` **refuses** the rate fields and sends nothing.
- **`default_destination` is per user:** DSM applies it to the calling user only.
- **DS never starts a non-manager's tasks** until that user has a default destination. They stay `waiting` forever (`download_queue` status 1, pid -1) until the user has a `user_setting` row, which setting their own default creates. `create_download` handles this, see below.
- **The weekly plan** (DS2 `Settings.Scheduler`) is admin-only, and refused with 105. That 105 never triggers a re-auth. The schedule on/off flag (v1 `Schedule`) is NAS-wide, and **any** DS user can toggle it.

### Another user's task looks like a missing one

Probed on both versions (#136): a non-manager targeting another user's task gets exactly what a nonexistent ID gets.

| Call | Result |
|---|---|
| `resume`, `edit`, `delete` | per-task error **544** |
| `pause` in a mixed list | per-task **404** |
| `pause` when **no** ID can be paused | whole-call **101**, also for the caller's **own** finished or already-paused task |
| `getinfo` | whole-call **404** (even if one of the IDs is the caller's) |

The tools render per-task 544 and 404 as `not found (no such task, or not yours)`, add a hint pointing to `list_downloads`, and turn pause's whole-call 101 into an `invalid_parameter` error that names all three causes it covers: no such task, another user's task, or a task that can't be paused (finished, or already paused). Its suggestion is to check each task's status with `list_downloads` (#146). A 101 from any other method keeps its normal meaning.

### Secrets in URLs

DSM returns tracker announce URLs and task source URIs verbatim. A private tracker's announce URL embeds the user's **passkey** (`/announce/<passkey>`), and a source URI can carry `user:pass@` or tokens. Everything that shows a URL goes through `core/redaction.py` (#143):

- userinfo becomes `***@`, found by a scan rather than by URL parsing, so a password holding a `/`, `#` or `@` is masked too (#514), unless it starts like a port before a `/` (`admin:8080/pw@nas`, read as a host and port) or an `@` in it is followed later by a `/`, `?` or `#`: that can't be told from `https://u:p@medium.com/@name`, so what follows that `@` shows. The scan stays inside the URL as the free-text match finds it, which ends at whitespace, a quote, `<`, `>` or a comma before another URI (below), so prose, JSON and URI lists after a host (`https://nas.local:5001 now, ask admin@x`) are never userinfo, and a password holding a space or a quote isn't masked. A user part with a bracket (an IPv6 host's colons) or a Windows drive (`file://C:/…`) isn't userinfo either. A backslash before the `@` that isn't a JSON escape (`CORP\jdoe:pw@ftp`, `https://evil\@nas`) makes the host ambiguous, as a browser reads it as `/`: the whole authority is masked (`ftp://***`). A JSON escape (`j\u00f6rg`, from `json.dumps`) is one character of the user name. After each `://` the scan reads at most 256 characters on that line, up to the next `://`, and ends userinfo at the first `@` followed by a whole host (a name or bracketed address, maybe a port, then `/`, `?`, `#`, a comma, a quote, `<`, `>`, whitespace or the end), else at the last `@` before a host's first character. So an `@` later in the path or in prose (`https://u:p@medium.com/@name`) leaves the real host shown. Longer userinfo is masked by each URL's own authority, up to its first `/`, `?` or `#`, so a password over about 250 characters holding a `/`, `?` or `#` isn't masked
- every query value and path-parameter value (`;sid=`) becomes `***`
- a token inside a path segment becomes `***`: a run of `[A-Za-z0-9_-]` holding an alphanumeric stretch of 16+ characters with both a letter and a digit, or a UUID. So `<passkey>.torrent` becomes `***.torrent`, while names of short words (`ubuntu-24-04-desktop-amd64`) are kept
- the fragment is dropped
- `&key=value` and `;key=value` items glued to the host (`c&token=…`, a query glued to it once a comma split the URL) or in a path (a query that lost its `?`) are masked as a query's; nothing else after the host is (#466)
- a wrapped link (`thunder://`, `flashget://` or `qqdl://` with a base64 body, standard or URL-safe: these encode a whole URL, credentials included) is masked whole, keeping its scheme, and ends at punctuation (`thunder://…=.`); without `//` it isn't a link, so a folder named `Thunder:Live` is kept. An ed2k link written without `//` right after a comma (`ftp://h/a,ED2K:foo?token=…`) has its query values masked and its fragment dropped (#458, #466); elsewhere `ed2k:` is part of a name (`My ed2k:Song#1.mp3`)
- a magnet keeps only `xt`, `dn`, `xl` and `kt` as they are, redacts its URL-valued parameters (`tr`, `ws`, `as`, `xs`) recursively, and masks every other value. A tracker URL pasted unencoded splits on `&`, so its `passkey=` lands at the top level, where it's masked

In free text (a list, a log line, an error), a URL runs until whitespace, a quote, or a comma followed by another URI's start (#397), so a comma inside a URL doesn't end it; a magnet is recognized in any case (`MAGNET:?`), and so is an `ed2k:` link right after a comma. Every pattern runs in linear time: a scheme is at most 32 characters, and the lookahead after a comma is bounded (#465: 60,000 letters before a `://` took 2.9 s). That covers every `DsmClient` DEBUG request log but its URI parameters. The credential pass every reply gets afterward (names mode, #514) reads a URL further: where a credential key's `=` is followed by a quote, its value runs to the closing quote, whatever follows that, or unclosed to the line's end, and the URL goes on after it, so a credential's quoted value (`?password="…"`) is masked as the full pass masks it (#809); any other quote still ends the URL, so a name after a quoted URL in prose stays as it is. Since #823 the scan reads a credential's quoted value the same way (straight, curly, a backtick or a JSON-escaped `\"`; inside a URL only, the quote opening it not followed by whitespace, a comma, a closing bracket, or `.:;!?` and then a space or the end), and the title masks an item's quoted value to its closing quote; each of these readings, and the credential pass's own for a JSON-escaped value, curly quotes, a backtick and a cookie's quoted value holding `;`, is kept only where it shows no run of the text (or part of one, or one holding one) that the earlier reading hides, no run more often than it does, and no run beside the run before it (with the text between) where it doesn't, alone or after each later pass the sink gives (a second pass of either mode, a log record's `repr`); otherwise the earlier reading is. An added reading can hide more than the value: a quoted value left unclosed in a URL hides the rest of its line (`?token="abc to /video/My Show: error 403` shows only `?token=***`), as the names pass already reads one (#809). Past a work budget, and for a text over 16,384 characters (a whole reply or log record, so a long listing gets none of these readings), the earlier reading is kept. A credential key with an empty value right before the URL's own closing quote (`'…?token=' to '/v/a;sid=1.mkv'`) reads that quote as opening its value, so the rest of the line is read as the full pass reads it and its credential items are masked (fails closed). A task's URI line and the URIs `create_download` logs at DEBUG (DS2's JSON `url` list, v1's comma-joined `uri`) are known to be URIs, so each is also parsed as one URL (`redact_uri`, `redact_uri_list`, #824): a quoted credential (`?password="…"x`, `;_sid="…"x`, a magnet's `&passkey="…"x`) is masked whole, where the free-text scan before #823 ended it at the quote. The parse runs on the scan's output, after the credential pass the sink gets. It only masks or drops text, but dropped text can be what a later pass needed (`urlsplit` drops a tab, a line break and what follows a `#`, which can take the `@` that ended userinfo), so a URI holding whitespace (a space, which DSM keeps in a URI, a tab, a line break, a no-break space, U+2028) is shown as its scheme alone (`https://***`, `magnet:?***`). The URIs `create_download` logs are read as this server's own parameter first: DS2's JSON list element by element, v1's list split at each comma not escaped as `\,`, each URI then scanned and parsed on its own (read after the mask, a comma inside a URI's path split it, and the piece after it passed as no URL: QA r1 on #858); a URI still holding a word (4 or more letters or digits) the scan of the whole value hid, as the log reads it or as its `repr`, is logged as its scheme alone; a shorter value that scan masked only in passing (an earlier URI's unclosed quote running on) can show. A seeded fuzz in `tests/core/test_redaction.py` holds that nothing the scan masks shows on the URI line, and in the log for its generated secrets. A tracker's URL in the Trackers table is read both ways (`redact_tracker`): parsed alone, as before, and scan first. Neither masks every shape the other does, so where the two differ only the URL's scheme is shown (`udp://***`); an ordinary announce URL reads the same both ways. DSM still receives the real values.

Task titles get a narrower pass (`redact_title`): DSM titles an HTTP task with its URL's tail, query string included (`file.bin&_sid=...`, seen on vdsm). So `?key=`, `&key=` and `;key=` values in a title, and any whole URL in it, are masked in `list_downloads` and `get_download_info`. Whether token-shaped words are masked depends on the task type (`tasks._title`):
- **BT:** kept, because a BT title is the torrent's name (`Show_Series_1_2026_1080p`).
- **Every other type** (`http`, `ftp`, `nzb`, `emule`, or no type): masked as in a URL path, because the title is the URL's last segment. A private tracker's `…/<passkey>.torrent` link is titled `<passkey>.torrent` and shows as `***.torrent` (#144).

### Formatting

Plain text through the shared formatters. Text from the NAS (a task title, URI, destination or error detail) comes escaped from the client wherever it holds a control character other than a tab, a line or paragraph separator, a bidi control or a tag character, so it can't make a line of its own in a reply (#604). With no `destination`, `create_download` refuses when the user's default destination came escaped, since sending it back would name another folder; a default with a real backslash that looks like an escape is refused too, cautiously. Speeds use `format_speed` (`—` for 0), sizes are binary units, timestamps are **UTC and say so** (`YYYY-MM-DD HH:MM:SS UTC`, `—` for 0 / never; #137), consistent with `search_files` treating naive input dates as UTC.

A destination folder (`edit_download`'s `not changed: destination is still <dest>`) or a `.torrent` file's name (`create_download`) is written through `core/display.py`'s `shown()`, quoted as it quotes a path (padding, a character that doesn't print or draws nothing, a `, `, a sentence's end, a quote at an end), with Python's escapes. File Station's PATH FORMAT says what such quotes mean for its `/share/...` paths, and isn't sent without File Station, so the server instructions add a DOWNLOAD STATION section that says it, with the WRITE tools, the only ones that quote (#708). `tests/core/test_server.py` fails on a module that imports one of `core/display.py`'s quoting helpers for a NAS path or name (`shown`, `shown_beside`, `escaped_repr`, `plain_quoted`, `json_quoted`, under any alias) and whose instructions, with it the only module enabled, don't say what quotes mean.

### Errors

DS-specific codes (`core/downloadstation_errors.py`) are dispatched when the API name begins with `SYNO.DownloadStation`. Their meanings differ from File Station's use of the same numbers. Codes 105 and 106 still fall through to the common handlers, so **105 never re-auths** for DS calls either.

| Code | Meaning | Suggestion (abridged) |
|---|---|---|
| 400 | File upload failed | Check the .torrent/.nzb is readable and within DSM's size limit |
| 401 | Max number of tasks reached | Pause or delete finished tasks first |
| 402 | Destination denied | Check write permission on the destination share |
| 403 | Destination doesn't exist | Reported as `not_found` (#334), with `param: destination` on `create_download`. Pass it share-relative; a new folder must be created first with File Station's `create_folder`, or by the user in DSM (Download Station doesn't create folders), then retry |
| 404 | Invalid task id | No such task, or another user's; run `list_downloads` |
| 405 | Invalid task action | Not valid for the task's current state: resuming an active or finished task, or pausing a paused or finished task (per task, in a list that has other valid IDs) |
| 406 | No default destination | Set one with `set_download_config` |
| 407 | Set destination failed | Path invalid or no write permission |
| 408 | File doesn't exist | A referenced .torrent/.nzb on the NAS is missing |
| 120 (common) | JSON-format API parameter error | Mapped to `invalid_parameter` with a specific message |
| 544 (per task) | Not found, or not yours | Rendered as above; not in the code map because it only appears per task |

Tool input is validated locally first and fails before any DSM call. A bad value gets `invalid_parameter` naming the parameter, plus `valid` values where there's a fixed set (status filters, sort keys, the `uri`/`torrent_file_path` choice). A `torrent_file_path` that isn't a `.torrent` or `.nzb` file gets `invalid_parameter`; one outside the allowed local folders (the top-level `allowed_local_paths` plus the module's own, #257) gets `permission_denied`, both before the file is read or its existence checked, so a refusal never reveals what exists outside. A missing file inside the folders gets `not_found`.

---

## READ Tier Tools (5 tools)

### 1. `list_downloads`

List the queue, paged, with the true total.

**Permission tier:** READ

**DSM API:** `SYNO.DownloadStation.Task` / `list` v1 (`additional=detail,transfer`); `SYNO.DownloadStation2.Task` / `list` v2 for the total

**Tool description (LLM-facing):**
> List download tasks in the Download Station queue. Returns a table with id, title, type
> (bt/http/ftp/nzb), status, size, progress%, download and upload speed, ETA, and completion time.
> Paged (25 by default); the footer gives the true total and the next offset. A status filter or
> sort covers the whole queue, not just one page: sort_by=completed with limit=1 gives the most
> recently finished task. Accounts that are not Download Station managers see only their own tasks
> (the output says so), so an empty list does not mean the NAS is idle.

**Parameters:**

| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| `status_filter` | `str` | No | `"all"` | `all`, `downloading` (also waiting, finishing, hash checking, waiting for a file host, or extracting), `finished` (also seeding), `paused` or `error` (see Statuses). |
| `sort_by` | `str` | No | `"queue"` | `queue` (DSM order: creation order, oldest first), `created` or `completed` (newest first; tasks that never completed sort last). |
| `offset` | `int` | No | `0` | First task to show (0-based) within the filtered and sorted list. Must be 0 or more; a negative offset is rejected locally with `invalid_parameter` (#141). The footer gives the next offset. |
| `limit` | `int` | No | `25` | Page size. Must be 1 or more, checked locally (#141). |

**Response shape:**

```
Download Station queue (all)
=================================================================================================================================
  ID         Title                    Type  Status   Size    Progress                Down  Up          ETA  Completed
  ─────────  ───────────────────────  ────  ───────  ──────  ──────────────────────  ────  ──────────  ───  ───────────────────────
  dbid_2554  Mrs Biggs  (2012) 720p   bt    seeding  4.2 GiB  4.2 GiB / 4.2 GiB (100%)  —     —           —    2025-09-27 13:23:43 UTC
  dbid_4010  Cleddau Series 2 (2026)  bt    seeding  6.5 GiB  6.5 GiB / 6.5 GiB (100%)  —     100.9 KiB/s  —    2025-10-11 20:01:33 UTC

1,214 task(s) total; showing 1–2. Pass offset=2 for the next page.
```

The heading adds `; newest completed first` (or `created`) for a sort, and `; your tasks only` for a non-manager. An offset past the end shows the heading, `No items to display.` (no column headers) and `N task(s) total; offset X is past the end.`

**Design notes:**
- **DSM's v1 `total` is the page size, not the queue size** (`limit=5` gives `total=5`; `limit=-1` returns everything). #140 found the tool reporting "100 task(s) total" for 1,214. So:
  - **Unfiltered, queue order:** one v1 page. A short page gives the total (`offset + rows`) with no extra call. A full page, or an empty page past offset 0, takes the total from DS2 `Task.list` (`limit=1`: 51 ms and under 1 KB at 1,214 tasks). If DS2 is absent or refuses, the fallback is a v1 `limit=-1` listing without `additional` (373 ms, 192 KB).
  - **Filtered or sorted:** fetch every task (`limit=-1` with `detail,transfer`: 750 ms, 846 KB at 1,214 tasks), filter, sort, then page. The total is the number of matches. A filter used to see only the first page.
- DS2's total is scoped to the caller, like v1's list: a non-manager's count is their own tasks. That's verified on both versions.
- **A size of 0 means DSM doesn't know it yet** (#345), e.g. an HTTP download whose server sends no size (seska, DSM 7.1.1, at 70.1 MiB downloaded). `Size` then reads `unknown` and `Progress` `70.1 MiB downloaded (size unknown)`, here and in `get_download_info`. Only a finished or seeding task with nothing downloaded keeps `0 B`, as a real empty download. On vdsm (DSM 7.1, 7.2.2, 7.3.2, 7.4.1), a download whose server sends no `Content-Length` reads size 0 while it runs, and DSM fills in the real size when it completes (at `finishing` on 7.1 and 7.4.1, at `finished` on 7.2.2 and 7.3.2), so a finished task normally shows its size; `test_unknown_size_reads_unknown_until_dsm_knows_it` pins both.
- `Down` and `Up` are the current speeds. An all-seeding queue used to look idle because only the download speed was shown (#145).
- `sort_by="completed", limit=1` answers "what finished last?" in one call. Creation order isn't completion order, because seeders vary.
- The default page is 25 to save model context (100 rows came to about 15 KB).

---

### 2. `get_download_info`

Everything about one or more tasks.

**Permission tier:** READ

**DSM API:** `SYNO.DownloadStation.Task` / `getinfo` v1 (`additional=detail,transfer,file,tracker,peer`)

**Tool description (LLM-facing):**
> Get detailed information for one or more download tasks: detail (status, destination, URI),
> transfer (size downloaded/uploaded, speed, peers), files (per-file selection for BT), trackers (BT
> only), peers (BT only). Use list_downloads first to find the task IDs. For totals across all
> tasks, use get_download_stats; for settings, use get_download_config.

**Parameters:**

| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| `task_ids` | `list[str]` | **Yes** | — | `dbid_…` IDs from `list_downloads`, one or more. Was `task_id`, one ID, before 0.14.0 (#998): every other task tool takes `task_ids`, and a model that had used them sent the plural here (v27 live test, step 6h). A call with `task_id` gets the server's "`task_id` is now `task_ids`". |

**Response shape:** for each task found, in the order asked: a `Task` block (ID, title, type, status, size); `Detail` (destination, URI, priority, created, started, completed); `Transfer` (downloaded/total, uploaded, download and upload speed); then, for BT, `Files` (name, size, progress, priority), `Trackers` (URL, status, peers, seeds) and `Peers` (address, client, progress, speeds) tables.

```
Trackers
=========================================================
  Tracker                             Status   Peers  Seeds
  ──────────────────────────────────  ───────  ─────  ─────
  https://tvchaosuk.com/announce/***  Success  0      70
```

**Design notes:**
- Tracker URLs and the source URI are redacted (see Secrets in URLs). The passkey above is masked.
- One ID: an unknown ID, or another user's task, fails with DSM's 404, whose suggestion mentions both. An empty `tasks` array is also treated as not found.
- Several IDs (#998): each ID is read with its own `getinfo`. In a list, every entry after the first gets its status and `error_detail` as numbers (#545: a failed task would read `error (102)`, not `error (broken_link)`), and a list `getinfo` fails whole with 404 when any ID is missing or another user's. The tasks found are shown, and a last line names the rest: `dbid_9: not found (no such task, or not yours).` None found is `not_found`. A repeated ID is read once. Each ID is checked first as the other task tools check theirs (`refuse_bad_task_ids`: no comma, no whitespace, not empty; an empty list is refused).
- File sizes in the BT tables arrive as strings from DSM; they're converted before formatting.

---

### 3. `get_download_stats`

Queue-wide throughput.

**Permission tier:** READ

**DSM API:** `SYNO.DownloadStation.Statistic` / `getinfo` v1

**Tool description (LLM-facing):**
> Get current Download Station throughput statistics: total download and upload speed across all
> tasks, plus eMule download/upload speed when the eMule service is enabled. For per-task speeds use
> list_downloads.

**Parameters:** None.

**Response shape:**

```
Download Station throughput
====================================
  Download (total):  —
  Upload (total):    176.0 KiB/s
```

**Design notes:**
- `Download (eMule)` and `Upload (eMule)` are added only when DSM returns the eMule fields (eMule enabled). A real 0 is shown as `—`.
- DSM's `Statistic` doesn't break speeds down by BT or HTTP/FTP, and the description no longer claims it does (#137). `list_downloads` gives per-task speeds.

---

### 4. `get_download_config`

The global configuration, or a non-manager's own view of it.

**Permission tier:** READ

**DSM API:** `SYNO.DownloadStation.Info` / `getconfig` v1

**Tool description (LLM-facing):**
> Get Download Station global configuration: default destination, BT/HTTP/FTP/NZB/eMule max speeds,
> eMule and auto-unzip state. For accounts that are not Download Station managers DSM returns a
> per-user view (labeled as such), not the NAS-wide settings. Use get_schedule for the weekly plan.

**Parameters:** None.

**Response shape:**

```
Download Station configuration
=======================================
  Default destination:  video/Torrents
  BT max download:      unlimited
  BT max upload:        unlimited
  HTTP max download:    unlimited
  FTP max download:     unlimited
  NZB max download:     unlimited
  eMule enabled:        no
  eMule max download:   unlimited
  eMule max upload:     20 KB/s
  Auto-unzip enabled:   no
```

**Design notes:**
- Rates are KB/s; 0 means unlimited.
- For a non-manager, the title adds `(your user view — not the NAS-wide settings)`. DSM returns that user's own default destination (or null) and zeroed rates.

---

### 5. `get_schedule`

The schedule flags, limited-speed rates and weekly plan.

**Permission tier:** READ

**DSM API:** `SYNO.DownloadStation.Schedule` / `getconfig` v1 (flags); `SYNO.DownloadStation2.Settings.Scheduler` / `get` v1 (plan and rates, admin)

**Tool description (LLM-facing):**
> Get the Download Station schedule: whether it is enabled, the limited-speed (alt) download/upload
> rates, and the weekly plan as a 7-day × 24-hour grid where each hour is full speed, limited, or no
> download. The weekly plan needs a Download Station manager/admin account; otherwise only the flags
> are shown.

**Parameters:** None.

**Response shape:**

```
Download Station schedule
==========================================
  Enabled:                 no
  eMule schedule enabled:  no
  Limited download rate:   unlimited
  Limited upload rate:     unlimited

     00 01 02 03 04 05 06 07 08 09 10 11 12 13 14 15 16 17 18 19 20 21 22 23
Sun  #  #  #  #  #  #  #  #  #  #  #  #  #  #  #  #  #  #  #  #  #  #  #  #
...
Sat  #  #  #  #  #  #  #  #  #  #  #  #  #  #  #  #  #  #  #  #  #  #  #  #

Legend: # = full speed   ~ = limited (alt speed)   . = no download
Hours are the NAS's local time.
```

**Design notes:**
- The plan is stored as 168 characters, day-major from Sunday, 24 per day: `0` no download, `1` full speed, `2` limited.
- **The hours are the NAS's local time** (verified on vdsm DSM 7.2.2, DS 4.1, and DSM 7.1, DS 3.9, with the NAS switched to Calcutta, +05:30, so local and UTC hours differ). With only the current local hour set to `0`, a new HTTP task and a BitTorrent task both stayed `waiting`. With only the current UTC hour set to `0`, the HTTP task finished and the BitTorrent task went to `downloading`. The plan applies to HTTP tasks as well as BitTorrent. A newly enabled plan applied within 5 s. After the NAS's zone changes, DS keeps using the old zone for about a minute (51–76 s on 7.2.2), then the new one. The grid says the hours are the NAS's local time, and so does `set_schedule`'s description, so a plan isn't written in the user's zone by mistake.
- A malformed stored plan is still rendered, never rejected: unreadable cells show `?`, plus a note. Other clients can store anything, and a read must not fail on it.
- When DS2 is absent, or refuses (105 for non-admins, with no re-auth), only the flags are shown, followed by `Note: weekly plan not available (<reason>).`
- DS2's `enable_schedule` is the same flag as v1's `enabled`.

---

## WRITE Tier Tools (7 tools)

### 6. `create_download`

Create tasks from URIs, or from a local .torrent / .nzb file.

**Permission tier:** WRITE

**DSM API:** `SYNO.DownloadStation2.Task` / `create` v2 (form POST for URIs, multipart for files); v1 `SYNO.DownloadStation.Task` / `create` (form POST) as the fallback and for credentials

**Tool description (LLM-facing):**
> Create one or more download tasks, from URIs or from a local .torrent / .nzb file. The NAS
> fetches each URI, so one on the NAS or its local network (magnet trackers and wrapped links
> too) is refused unless the config sets `allow_local_addresses`. `destination` must be an existing
> folder, share-relative (DS doesn't create folders; make a new one first with
> File Station's `create_folder` when File Station write is enabled, or ask the user to create it in
> DSM). Omit it to use your default destination (a non-manager who has none must set it first with
> `set_download_config`, because DS won't start their tasks until then). Returns the new task IDs
> when DSM provides them (not for URLs with `username` / `password`); long magnet links and URI
> lists are supported.

**Parameters:**

| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| `uri` | `str` | One of `uri` / `torrent_file_path` | — | Comma-separated URIs: HTTP, HTTPS, FTP, magnet, etc.; commas inside a URI are kept (only a comma followed by a scheme starts another URI). Not together with `torrent_file_path`. |
| `torrent_file_path` | `str` | One of `uri` / `torrent_file_path` | — | Local path to a `.torrent` or `.nzb` file (uploaded from this machine), inside the allowed local folders, which its description names (`roots_for_description`). |
| `destination` | `str` | No | the user's default | Share-relative destination folder (`video/Torrents`); it must already exist. |
| `username` | `str` | No | — | User name for a protected URL (not for torrent files). |
| `password` | `str` | No | — | Password for a protected URL (not for torrent files). |

**Response shape:** `Created 2 download task(s): dbid_4011, dbid_4012.`, or, when DSM returns no IDs: `Created download task(s) for 2 URI(s); DSM did not return task IDs — use list_downloads to find them.`, followed by any destination note.

**Annotations:** `openWorldHint=true`: the NAS fetches each source from outside this server (#648). `destructiveHint` stays false: a new task replaces nothing.

**Design notes:**
- **Sources on the NAS or its local network are refused (#648),** before any DSM request, by `downloadstation/sources.py` `refuse_local_sources`, unless the module setting `allow_local_addresses` is on. Download Station fetches each source from the NAS itself: a vdsm probe (DSM 7.1, 7.2.2, 7.3.2 and 7.4.1, `mcptest` and admin) found it fetches every loopback spelling into the caller's share (`http://127.0.0.1:5000`, `localhost`, `[::1]`, `2130706433`, `0x7f000001`, `127.1`, `0.0.0.0`, `https://127.0.0.1:5001`, and a `thunder://` link wrapping `127.0.0.1`: each `finished`, DSM's login page), and accepts `169.254.169.254` and `ftp://` / `sftp://` to loopback. So a source written by text the model read (a prompt injection) could make the NAS fetch its own admin interface, its LAN or a cloud metadata address. Refused, as OWASP's SSRF cheat sheet advises and as GitLab (outbound requests to the local network blocked by default) and Nextcloud (`allow_local_remote_servers`, default false) do:
  - an IP address that isn't globally routable (loopback, private, link-local, CGNAT `100.64/10`, unspecified, reserved, multicast, IPv6 unique-local), in any spelling an `inet_aton`-style parser takes (`127.1`, `0x7f.1`, `0177.0.0.1`, `2130706433`, a percent-encoded digit), and an IPv4 address carried in an IPv6 one (mapped, compatible, translated `::ffff:0:0/96`, 6to4, Teredo, NAT64);
  - `localhost`, `*.localhost`, `*.local`, `*.internal`, `*.home.arpa`, `localhost.localdomain` and `*.localdomain`, the private names RFC 6762 Appendix G lists (`*.lan`, `*.home`, `*.corp`, `*.private`, `*.intranet`), and any name with no dot (only a local network answers them), compared as IDNA reads a host: percent-decoded, today's NFKC and case folding (nameprep's own tables are Unicode 3.2's, so squared letters such as U+1F13B would pass it), then each label through nameprep (invisible characters such as U+200B and the soft hyphen dropped), with `。`, `．` and `｡` read as `.` (`a.ｌｏｃａｌ`, `127.0.0。1`; curl with libidn2 connects to 127.0.0.1 for that one);
  - the NAS's own `connection.host`, by that name or address (case and a trailing dot ignored; an address also in any IPv6 spelling that carries it, `[::ffff:8.8.8.8]` for `8.8.8.8`, and the reverse); another name for the NAS, or its address when the config names it, isn't recognized;
  - the same inside a magnet link (`tr`, `ws`, `xs`, `as`, `x.pe`, and libtorrent's `dht` node, each with any `.` suffix, case ignored, with or without the `?`, `&` or `;` between them), an ed2k link (`server`, `sources` and every URL in it, `serverlist` and `nodeslist` too, percent-encoded or not), and a `thunder://`, `flashget://` or `qqdl://` link's base64 URL. The probe captured Download Station unwrapping one level of `thunder://`; flashget and qqdl unwrapping, nesting (this server reads up to 4 levels) and whether it uses ed2k server lists aren't captured, so they're checked in case it does;
  - `http`, `https`, `ftp`, `ftps` and `sftp` written with one slash, none or backslashes (`http:/127.0.0.1`, `http:127.0.0.1`, `http:\\127.0.0.1`), which curl rewrites to `scheme://host` and a WHATWG parser reads the same way; with a `\` anywhere before the path, both RFC 3986's reading and WHATWG's (where `\` is `/`) are checked. DSM 7.4.1's DS2 answers 1901 to these forms and to `127.0.0.1:5000/…`, `localhost:5000/…` and `//127.0.0.1:5000/…` (QA r1 on #766), so this too is defense in depth; the last three are checked too (not captured on v1 or the other versions): a URI starting with any two of `/` and `\` (`//h`, `\\h`, `/\h`, `\/h`, `///h`) is read one way at every entry (the top level, a tracker, a wrapped link), as `http:` followed by it, so both readings of a `\` apply to it as well;
  - each whitespace-separated piece of a URI too (a `\n`, tab or space inside it), at every level (a wrapped link's URL, a magnet tracker). DSM 7.4.1 doesn't split a URI there: a space, line feed or tab between two URLs made one task (DS2, v1 and inside a `thunder://` link; QA r1 on #766, `mcptest`), so this is defense in depth; and a magnet tracker or seed written as a BitTorrent client may read it (`udp:/host`, `udp:host`, `//host`, a bare host, a schemeless `host:port` or `[v6]:port`);
  - a URI holding a control character other than a tab, line feed or carriage return, at any level (a wrapped link's URL, a tracker, raw or percent-encoded; a tab, line feed or carriage return is split on, as whitespace): a NUL can end a host where DSM reads it (`http://127.0.0.1<NUL>.example.com/`, `http://127.0.0.1<NUL>@example.com/`), so it's refused as one that can't be checked (whether DSM cuts there isn't captured);
  - a URI with no host this can read, a host name IDNA's nameprep refuses, and a wrapped link that's empty, holds no URL once decoded, doesn't decode or nests deeper than 4 (a wrapped URL that isn't UTF-8, such as a GBK path, is read with the bad bytes replaced, since only its host is checked): refused as a link that can't be checked, with its own reply ("so it can't be checked … and isn't sent") whose suggestion is to fix the link, not the setting.
  - Scheme-less text and schemes Download Station doesn't take are left to DSM, which answers **1901** (`file:`, `gopher:`, `ldap:`, `smb:`, `data:`, scheme-less text; all four DSM versions), now reported as "Unsupported source URI" with the schemes it takes. `file:///…` has a `//` and no host, so it's refused here first.
  - The refusal never quotes the URI or its host (`uri` is exempt from #604's argument check, so it's never echoed): it names the URI by position (`URI 2 of 3`) and the kind of address, and the suggestion names the setting; for a magnet's tracker, seed or peer it adds that the magnet can be sent without it.
  - **Not covered:** a public name whose DNS answers with an internal address (this machine's resolver may differ from the NAS's, so it isn't resolved here), a public server that redirects to an internal one, and the trackers and web seeds inside a `.torrent` file passed as `torrent_file_path` (#765). The README says so.
  - The vdsm Download Station tests use `http://127.0.0.1:5000/...` sources, so they pass `allow_local_addresses=True`.
- **Path choice:**
  - URIs without credentials go to **DS2** v2, which returns the new task IDs.
  - If DS2 is absent, or answers 102/103/104, the request falls back to **v1**. Other DS2 errors are reported, not retried.
  - URIs **with** `username`/`password` always use v1, with the credentials in the POST body, because DS2's credential fields are unverified. v1 returns no IDs.
  - Files go to DS2 as multipart.
- **The destination is always explicit** (#133). DS2 `Task.create` answers 120 to **any** user who omits `destination`, even an admin with a default set. So the tool fills in the user's own default from `Info.getconfig`, then:
  - **no default and no `destination`:** refused with `invalid_parameter` for any account. A non-manager is told to set their default with `set_download_config`; anyone else is told to pass `destination`.
  - **a non-manager with an explicit `destination` but no default:** the task is created, with the note `Download Station won't start your tasks until your default destination is set; they stay waiting.`
  - **the Info API absent, or its config unreadable:** the request goes ahead unchanged.
- **Commas inside a URI (#397).** A comma is legal in a URL (`https://h/a,b.iso`) and common in a magnet's `dn` name, so `uri` is split only where a comma is followed by a scheme with `//` (`http://`, `ftp://`, `ed2k://`) or `magnet:`, `ed2k:`, `thunder:`, `flashget:`, `qqdl:`; any other comma stays in its URI, so a list of scheme-less addresses (`www.a.com/x,www.b.com/y`) goes to DSM as one. DS2 gets the URIs as a JSON list, so a comma needs nothing more (verified on DSM 7.1, 7.2.2, 7.3.2 and 7.4.1: the task's URI reads back unchanged). v1 (the path for `username`/`password` sources, and the fallback when DS2 isn't available) takes one comma-separated string: an unescaped comma inside a URI makes the create fail, `%2C` is kept encoded, and `\,` is kept as a plain comma (verified on the same four versions), so the v1 fallback sends `\,`. Whether v1 reads `\\` as a backslash is unverified, so backslashes are sent as they are; a URI ending in `\` just before a separating comma would merge with the next one on v1.
- Source URIs are redacted in DEBUG logs. The POST body DSM receives is not.
- Validation: exactly one of `uri` / `torrent_file_path`; credentials only with `uri`; a non-empty URI list. For a file, in this order: a `.torrent` or `.nzb` extension (any case), inside the allowed local folders (resolved after `~`, `..` and symlinks; #257), then it must exist.

---

### 7. `delete_download`

Remove tasks.

**Permission tier:** WRITE

**Annotations:** `destructiveHint=true`: a deleted task can't be restored, and an unfinished task's partial data is discarded.

**DSM API:** `SYNO.DownloadStation.Task` / `delete` v1

**Tool description (LLM-facing):**
> Remove one or more download tasks. A deleted task can't be restored (its source URL is gone with
> it), so name the tasks and confirm with the user before deleting. Files from finished tasks are
> always kept. For unfinished tasks the partial data is discarded (irreversible); don't rely on
> `force_complete` to keep it.

**Parameters:**

| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| `task_ids` | `list[str]` | **Yes** | — | Task IDs to remove, from `list_downloads`. |
| `force_complete` | `bool` | No | `false` | Asks DSM to keep an unfinished task's partial file; passed through to DSM, which may discard it anyway and refuses it on finished tasks. See below. |

**Response shape:** a per-task table (`ok`, `not found (no such task, or not yours)`, or `error N`) under a title such as `Delete download — 1 of 2 task(s) removed; completed files kept; partial data of unfinished tasks discarded`. When nothing was removed, the title says `0 of N task(s) removed; nothing was deleted`. With `force_complete=true`, the unfinished part reads `force_complete requested, but DSM may still discard partial data; check the destination`.

**Design notes:**
- **Verified on both versions** (#128/#130):
  - Files from **finished** tasks are always kept.
  - An **unfinished** HTTP task's partial data is discarded without `force_complete`. With it, what DSM does depends on the source: from the NAS's own File Station URL, DS 3.9 and 4.1 discarded it too, whether the task was downloading or paused (#128); from a sized download served inside the vdsm guest, DSM 7.1, 7.2.2, 7.3.2 and 7.4.1 all moved a downloading task's partial file into the destination (a paused one wasn't re-checked; a NAS-wide speed cap didn't change it), as DSM's guide says (#208, `test_delete_unfinished_task_keeps_partial_data_only_when_asked`). So the tool claims neither: "DSM may still discard partial data; check the destination".
  - On a **finished** task, `force_complete=true` is refused per task with **405**, and the task stays listed. The title counts only removed tasks, and a hint says to retry those with `force_complete=false`.
- Not-found and another user's tasks: see the conventions above.

---

### 8. `pause_download`

**Permission tier:** WRITE

**DSM API:** `SYNO.DownloadStation.Task` / `pause` v1

**Tool description (LLM-facing):**
> Pause one or more download tasks. When some of the tasks can be paused, an already-paused or
> finished one is refused for its id (error 405) or shown as `not paused: already finished`, and the
> others are paused. When none can be paused (one finished or already-paused task alone, a missing
> id, or another user's task), the whole call fails with invalid_parameter; list_downloads shows each
> task's status. A pause takes about 3 s, or longer on a slow NAS, since Download Station can undo one
> while tasks start: it checks, and pauses again once. A row
> saying `pause it again` means call this once more: if it still doesn't hold, tell the user, and
> invalid_parameter then means there's nothing left to pause; list_downloads shows its state.
> `see list_downloads` means check the task there.

**Parameters:**

| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| `task_ids` | `list[str]` | **Yes** | — | Task IDs to pause, from `list_downloads`. |

**Response shape:** a per-task table under `Pause download — N task(s)`, plus the not-found hint when needed. Besides `ok` and the per-task errors, a row can say `not paused: already finished`, `not paused: it didn't stay paused; pause it again`, `not paused: it still reads waiting; pause it again`, `not paused: the task is in error; see list_downloads`, `not confirmed paused: it reads <status>; see list_downloads` (or `an unknown status`, for one that isn't among the statuses the code knows) or `not confirmed paused: couldn't check it; see list_downloads`.

**A pause on a task still starting can be undone (#243).** DS answers `ok`, then the task goes to `downloading` by itself, usually within a second, and stays there. Most read `paused` first; 7 of 38 never did. Probed on vdsm, DSM 7.1, 7.2.2, 7.3.2 and 7.4.1 (2026-11-04), as the non-admin test user, magnet tasks sampled for 6 s after the pause:

| Pause sent after create | Undone |
|---|---|
| 0 to 0.4 s | 1 / 360 |
| 0.7 s | 1 / 60 |
| 1 s | 1 / 60 |
| 1.5 s | 17 / 60 |
| 2 s | 18 / 60 |
| 3 s and 5 s | 0 / 120 |
| as soon as the task left `waiting` (1.1 to 2.7 s) | 0 / 96 |

The rate differs by version: at 1.5 and 2 s, 20 / 30 on 7.1, 6 / 30 on 7.2.2, 3 / 30 on 7.3.2 and 6 / 30 on 7.4.1, with the machine's load varying between runs. Throttled HTTP tasks: 1 / 384 across 2 to 7 s. The first task after restarting Download Station: 0 / 96. That the scheduler's start overwrites the pause is inferred from the timing.

A task that has left `waiting` isn't safe either, when others start nearby. With three magnet tasks created in a row, each read until it left `waiting`, and only the last paused, as soon as all three had (one check of the pause, no watch): on 7.1, 7.2.2, 7.3.2 and 7.4.1, 0 / 28, 3 / 30, 6 / 30 and 3 / 30 weren't paused 6 s later, and 10 of those 12 replies said `ok`. The same task alone: 0 / 59. So the earlier design, which read the tasks first and watched only those in `waiting`, gave false `ok`s (pre-QA on #545; maintainer decision 2026-11-04).

So `pause_download` watches every task DSM said `ok` to, whatever it was doing, and reads nothing before the pause: each ID once, every 0.5 s for 3 s. Once a task reads `downloading`, it gets one more pause; any other status gets none. A call where DSM refused every task has nothing to watch and answers at once. The read just before the reply decides every task's row (the list above). `downloading` means the pause didn't hold; any other status isn't known to, since `seeding`, `hash_checking`, `filehosting_waiting`, `finishing` and `extracting` weren't probed, so it reads `not confirmed paused: it reads <status>`. A second pause gets 2 more checks, since the undo showed within about a second: otherwise one sent at the last check would have no watch at all. Those can take the watch up to its 6 s budget. Past the budget it gets no more checks, but at least 1 s since it was sent before the read before the reply, so that read can still see it undone.

If a read fails during the watch or after it, however quickly, the watch stops, no further read is sent, and every task watched reads `not confirmed paused: couldn't check it`, even one an earlier read saw `finished`, and a task reading `downloading` gets no second pause (a declined trade-off: the row stays honest, and telling a quick failure from a stall would add a rule to save a rare retry), as does any task the last read left out. On a stalled or slow NAS each read adds to the wait, and the reply should beat the roughly 60 s a client waits. A task deleted during the watch isn't a failed read, even when `getinfo` answers 404 for the whole list (see Managers and non-managers): it's left out, the others are still read, one at a time if needed, and it reads `not confirmed paused`. A mistyped ID isn't a NAS problem, so that's no `warning`. A watch past 6 s stops too, at `info`, and goes on to the read before the reply: by then the 3 s have gone by, so a slow NAS's reads still give each row. So the reads a pause adds, and the second pause, get a 5 s read timeout instead of the client's 30 s, and at most 5 s to connect; and a read that falls back to one read per ID stops at the watch's 6 s budget (or 6 s after it starts, for the read before the reply), which counts as a failed read. An unreachable NAS takes the pause's own 30 s to the error, as before, since the pause comes first. The worst case with a slow NAS is about 30 s plus the pause itself, which keeps the client's timeout. A task a read leaves out isn't read again during the watch; the read before the reply names it again. A call costs the 3 s once when reads are quick, however many tasks it has. A non-manager with no default destination (`mcpfresh`) gets the same: about 3 s, `ok`, and the task is paused; later calls fail at once with `invalid_parameter`.

At `info`, a second pause is logged with the task's status, so the undo rate on a real NAS shows; a read that fails (with its reason), the watch it stops, a second pause that fails and a task the read before the reply sees `downloading` (a NAS that undoes a pause later than the watch looks) are `warning`s. A session error at a read starts a login, which keeps the client's timeout, so a NAS that answers it and then stalls isn't bounded by the 5 s. A resume sent by someone else during those 3 s can be overridden, as the task then looks undone.

**`Task getinfo` for a list of IDs gives a string status only to the first entry; the rest get integers.** Read beside a single read of each task, on all four versions, for the test user and an administrator: 1 `waiting`, 2 `downloading`, 3 `paused`, 5 `finished`, and for a failed task 101 (`broken_link`), with `status_extra.error_detail` an integer (102). `Task.list` and a single `getinfo` give strings. `named_status` (`helpers.py`) translates those, and `_read_tasks` applies it, so `edit_download`'s read-back gets it too. A failed task's integer varies with its reason, so any integer with a nonzero `status_extra.error_detail` counts as `error`. Any other integer stays unknown, and its row says so. A repeated ID gets a second entry too, so the reads ask for each ID once. Not seen: the integers for the other statuses, and whether a real NAS gives these.

Measured watching every task (the same three-task trial, before a late second pause got its 2 more checks), on all four versions: not one task failed to stay paused, 0 / 29 on 7.1, and 0 / 30 each on 7.2.2, 7.3.2 and 7.4.1, against the 12 of 118 above. The same task alone: 0 / 60. A call took 3.1 to 5.6 s.

Measured when only tasks in `waiting` were watched (before the later changes for slow reads and missing or repeated IDs, and with one task per call), on all four versions, 60 magnet tasks each, paused 1.5 to 2 s after create: 240 of 240 replies were `ok`, and each task still read `paused` 2 s and 6 s after the reply. A second pause was needed 69 times (42 on 7.1, 11 on 7.2.2, 9 on 7.3.2, 7 on 7.4.1), sent 2.1 to 3.3 s after create, and all 69 held; none needed a third. The 3 s comes from vdsm: a slower NAS could undo a pause later. An administrator's magnet tasks, paused 1.5 to 2 s after create, gave 10 of 10 `ok` on each version, still `paused` 3 s later. Not probed: a manager account that isn't an administrator, a real NAS, a task from a `.torrent` or `.nzb` file, what DSM reports after pausing a task in the other statuses above, and whether `resume`, `edit` or `delete` on a task still starting have the same race (#542).

**Design notes:** pause is the one method that fails the **whole call** with 101 when no ID can be paused. That covers a missing ID, another user's task, and the caller's own finished or already-paused task (probed on DSM 7.1 and 7.2.2), so it becomes `invalid_parameter` naming the IDs and all three causes, not `not_found`. Within a mixed list, an already-paused or finished task is refused **per task** with 405 while the others are paused; the whole-call 101 happens only when nothing in the call is pausable (QA on #153, DSM 7.1 and 7.2.2). **Download Station 3.9.5 (DSM 7.1.1, a real DS1618+) once answered a finished task's pause with a per-task `ok`, and the task stayed finished** (0.10.0rc9 live test, #413: the task had finished 2 s earlier; resume of the same task got 405). In the 0.10.0rc10 live test the same NAS gave the whole-call 101 for a lone task that had finished about 20 s earlier, and for a lone already-paused task, as vdsm does (#421). The description therefore names both outcomes and keeps the per-task ones to calls where something else can be paused. So after a pause, the tasks DSM answered `ok` for are read back (`Task getinfo` v1, `additional=detail`), and a finished one's row says `not paused: already finished`. If the read-back fails (a DSM error or no answer), the task reads `not confirmed paused` (above). Resume reads nothing back.

---

### 9. `resume_download`

**Permission tier:** WRITE

**DSM API:** `SYNO.DownloadStation.Task` / `resume` v1

**Tool description (LLM-facing):**
> Resume one or more paused download tasks. An active or finished task is refused for that id (error
> 405), while the others are resumed. list_downloads with status_filter=`paused` finds the paused
> tasks.

**Parameters:**

| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| `task_ids` | `list[str]` | **Yes** | — | IDs of paused tasks to resume, from `list_downloads`. |

**Response shape:** a per-task table under `Resume download — N task(s)`, plus the not-found hint when needed.

**Design notes:** pause and resume share `_task_state_change`. Per-task 544 means not found or not yours. Resuming an active (including `waiting`) or finished task is refused per task with 405; it isn't a no-op (DSM 7.1 and 7.2.2).

---

### 10. `edit_download`

**Permission tier:** WRITE

**Annotations:** `destructiveHint=true`, `idempotentHint=true`: it replaces a task's destination (the previous one is lost), and repeating a call changes nothing more. `pause_download` and `resume_download` keep the defaults (`destructiveHint=false`) because they only toggle a task's state and lose nothing.

**DSM API:** `SYNO.DownloadStation.Task` / `edit`, pinned to **exactly v2**

**Tool description (LLM-facing):**
> Edit task parameters. Currently supports `destination` (change the task's output share). Requires
> a newer Download Station (Task API v2); older versions get a clear error. This changes only the
> listed tasks; for global settings, use set_download_config. A finished task's file isn't moved: the
> reply says `not changed` for it.

**Parameters:**

| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| `task_ids` | `list[str]` | **Yes** | — | Task IDs to edit, from `list_downloads`. |
| `destination` | `str` | **Yes** | — | New share-relative destination (the only editable field); the folder must already exist. |

**Response shape:** a per-task table under `Edit download — N task(s), destination=<dest>`.

**Design notes:** `edit` doesn't exist at v1. A NAS whose `Task` API stops at v1 gets a clear `api_not_found` ("requires a newer Download Station"), not a raw "method does not exist". `destination` is optional in the signature so that omitting it gets a clear validation error. A whole-call DSM 100 is edit's answer to a folder that doesn't exist (see Destinations). **An edit of a finished task: success with no per-task result, and nothing changes** (Download Station 3.9.5 on DSM 7.1.1, 0.10.0rc9 live test, #412; the file stays where it was). Any task DSM returns no per-task result for is read back (`Task getinfo` v1, `additional=detail`; when one ID is missing or another user's, `getinfo` fails the whole call with 404, so each ID is then read alone) and its row says `ok` (its destination is now the new one: the share name compared ignoring case, since DSM takes it in any case and stores it as typed, and the folders below it exactly, since they're case-sensitive: on vdsm `QaCase418` and `qacase418` are two folders, QA on #418), `not changed: finished (Download Station doesn't move a finished task's file)`, `not changed: destination is still <dest>`, or not found. If some tasks got rows from DSM and the others can't be read back, those say `no result from DSM; check with get_download_info`. If none got a row and they can't be read back: `[!] Edit download — … : DSM accepted the request but reported no per-task result, and the tasks couldn't be read back. Check each with get_download_info.` On vdsm (unfinished tasks) DSM returns a row per task, which is shown as before.

---

### 11. `set_download_config`

**Permission tier:** WRITE

**Annotations:** `destructiveHint=true`, `idempotentHint=true`: it replaces global values (the previous ones are lost), and repeating a call changes nothing more.

**DSM API:** `SYNO.DownloadStation.Info` / `setserverconfig` v1

**Tool description (LLM-facing):**
> Set Download Station global configuration. All parameters are optional: only the fields you pass
> are updated. The rate fields require a Download Station manager/admin account: DSM silently
> ignores them from other accounts, so the tool refuses them. Any user can set
> `default_destination`: DSM applies it per user, and DS won't start a non-manager's tasks until it
> is set.

**Parameters:**

| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| `bt_max_download` | `int` | No | — | NAS-wide BitTorrent download limit, KB/s; 0 = unlimited. Manager only. |
| `bt_max_upload` | `int` | No | — | As above. |
| `emule_max_download` | `int` | No | — | As above. |
| `emule_max_upload` | `int` | No | — | As above. |
| `default_destination` | `str` | No | — | Default destination share, used when `create_download` gets none. Applied **per user**. |

**Response shape:** the fields sent, under `Set download config — N field(s) updated`. For a non-manager, the title adds `(your own default destination, not the NAS-wide one)`.

**Design notes:**
- Only the supplied fields are sent. Passing none fails with `invalid_parameter`, listing the valid fields.
- A non-manager passing any rate field is refused with `permission_denied`, naming the fields, and **nothing** is sent, not even an accompanying `default_destination`. That's because DSM would answer success and ignore the rates.

---

### 12. `set_schedule`

**Permission tier:** WRITE

**Annotations:** `destructiveHint=true`, `idempotentHint=true`: it replaces the NAS-wide schedule, and repeating a call changes nothing more.

**DSM API:** `SYNO.DownloadStation2.Settings.Scheduler` / `set` v1 (plan and rates); `SYNO.DownloadStation.Schedule` / `setconfig` v1 (flags)

**Tool description (LLM-facing):**
> Set the Download Station schedule; get_schedule shows the current one. All parameters are
> optional: only what you pass is updated. `enabled` / `emule_enabled` toggle whether the schedule
> applies (DSM lets any Download Station user toggle this NAS-wide flag). `schedule_plan` is in the
> NAS's local hours, and `download_rate` / `upload_rate` are the limited speed. The plan and rates
> need a Download Station manager/admin account; if that write is refused, nothing is applied.

**Parameters:**

| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| `enabled` | `bool` | No | — | Whether the schedule applies (NAS-wide; any DS user). |
| `emule_enabled` | `bool` | No | — | The same, for the eMule schedule. |
| `schedule_plan` | `str` | No | — | 168 characters of `0`/`1`/`2`, Sunday 00:00 first, 24 per day, NAS local time. |
| `download_rate` | `int` | No | — | Limited download speed (hours marked `2`), KB/s (0 = unlimited). |
| `upload_rate` | `int` | No | — | Limited upload speed (hours marked `2`), KB/s (0 = unlimited). |

**Response shape:** the fields applied, under `Set download schedule — N field(s) updated`. The plan is shown as `<set to 168-char plan>`, not echoed back.

**Design notes:**
- **Validation before anything is sent:** the plan must be exactly 168 characters of `0`/`1`/`2` (DS2 stores anything), and the rates must be ≥ 0. Passing no fields fails with `invalid_parameter`.
- **Order:** the DS2 write (plan and rates) goes **first**. If it's refused (105 for non-admins, or DS2 absent), nothing was applied and the error says so. If the later v1 flag write fails, the error names what was applied and what wasn't.
- DS2 is a JSON-format API, so the plan is sent JSON-encoded.

---

## Resolved Design Decisions

### 1. Follow DSM, not the guide ✓

The DS Web API guide is wrong or incomplete in several places: `force_complete` moves partial data only from some sources (see `delete_download`), v1 `total` isn't the queue size, and `Task.edit` doesn't exist at v1. Every behavior here was measured on vdsm (every DSM version CI tests) or on a real NAS. Test fixtures are real captures (`tests/modules/downloadstation/fixtures/`), and mocks route by DSM `api`/`method`/`version`.

### 2. Refuse what DSM would silently ignore ✓

A non-manager's rate writes, an invalid weekly plan, and a create with no destination and no default would all "succeed" at the API and do nothing, or something worse. The tools refuse them with a reason instead.

### 3. Say what can't be told apart ✓

Another user's task and a missing ID are indistinguishable at the API, so the message names both possibilities instead of guessing.

## Remaining Open Items

- **Phase 3:** BT search and RSS feeds (the APIs are already declared as optional).
- `edit_download` supports only `destination`. There's no per-file selection inside a torrent.
- **#142:** model-facing tool-call evals, record and replay.
