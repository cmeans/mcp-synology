# Surveillance Station Module — Tool Specifications

> **Version:** 0.6 | **Updated:** 2026-12-07 (#813: `move_camera` implemented; #812: `download_recording`; earlier, #811 and #810). Implemented: phase 1's 8 READ tools (#238) and `download_recording` (#812), 9 READ tools, and `move_camera` (#813), 1 WRITE tool. Written before the code from live request and reply captures; phase 1 is the READ tools below. Other WRITE tools (camera enable and disable, recording, snapshots, Home Mode, zoom and patrols, deletes) are a later phase with their own spec revision.
> **Parent doc:** `docs/specs/architecture.md`
>
> **Verified on:** a real NAS only: a DS1618+ on DSM 7.1.1 with Surveillance Station 9.3.0-12143 and two cameras (a D-Link DCS-5029L, a supported pan/tilt model, and a user-defined MJPEG-over-HTTP camera), read-only (but the PTZ moves behind the phase 2 proposal: 2026-12-06 and 07, each approved by the maintainer, the camera sent Home after every run), as three accounts: an administrator, a non-admin user with Surveillance Station's All-Object Spectator profile, and the same user before it had any Surveillance Station privilege; and, for #810, the calls the module sends as an account without DSM's application privilege for Surveillance Station (two accounts, 2026-12-03, recorded during live round ss1's rehearsal and the round itself). Surveillance Station can't run on vdsm (below). Request shapes come from Synology's Surveillance Station Web API guide (version 3.11, 2021, the legacy API; and the 9.3.0 OpenAPI document of the newer ThirdParty API), then each call was sent and its reply recorded. A claim marked **verified** has a capture; **inferred** marks a reading of evidence that no capture proves outright; **guide** marks what only the guide says.
>
> **Fixtures:** `tests/modules/surveillance/fixtures/dsm-7.1.1-ss-9.3.0-realnas.json`: the accounts' captures merged by persona (`admin`, `spectator`, `noprofile`, and `noapp` for the account without the application privilege), then scrubbed as one file with `scripts/scrub_nas_capture.py`, which has this module's rules (open item 1), so each persona gets the same fakes. The raw captures stay outside the repo, and so do the captured images: a live image shows the inside of the maintainer's home, so tests use a stand-in JPEG they build.
>
> Kept in sync with the code by `tests/test_module_specs.py`: tool headings, permission tiers, parameter names and the exact LLM-facing descriptions must match what ships. While `list_camera_alerts` is held (open item 4), its section is outside the numbered tool list (Held, below), so the headings match the registered tools.

## Scope

- **Requested (#234, by a user):** read-only access to cameras and their status, recordings by camera and time range, snapshots, and event and motion logs, for an agent indexing NAS content.
- **Module scope (maintainer, 2026-10-28):** the whole Surveillance Station API, READ and WRITE, behind the usual permission tiers. A `permission: read` config gets the READ tools.
- **Phase 1:** 9 READ tools are specified; 8 ship until an alert is captured (`list_camera_alerts` is held, open item 4). Of what #234 asked for, cameras and status, recordings by camera and time, saved snapshots and the log are covered; event and motion entries aren't yet, since no alert has been captured and what triggered a recording isn't understood (open items 4 and 5). What the READ tier leaves for later is listed under Remaining Open Items, with the reason for each.
- **Phase 2 (#812, #813):** `download_recording` (READ, tool 9) and `move_camera` (WRITE, tool 10): the design the maintainer approved on 2026-12-07, written before the code. Both are implemented.
- **Excluded from every phase, with the reason:** calls whose replies carry credentials that no tool needs (`Camera GetLiveViewPath`: stream keys in RTSP URLs; `Notification GetRegisterToken`), and the CMS (multi-server) administration APIs, which can't be tested with one NAS.

## Module Metadata

```python
MODULE_INFO = ModuleInfo(
    name="surveillance",
    description="Surveillance Station: cameras, recordings, snapshots, logs, Home Mode",
    required_apis=[
        ApiRequirement(api_name="SYNO.SurveillanceStation.Info", min_version=8),
        ApiRequirement(api_name="SYNO.SurveillanceStation.Camera", min_version=9),
        ApiRequirement(api_name="SYNO.SurveillanceStation.Recording", min_version=6, optional=True),  # RangeExport v6 (#812)
        ApiRequirement(api_name="SYNO.SurveillanceStation.Camera.Status", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.SurveillanceStation.Camera.Event", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.SurveillanceStation.PTZ", min_version=6, optional=True),
        ApiRequirement(api_name="SYNO.SurveillanceStation.License", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.SurveillanceStation.SnapShot", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.SurveillanceStation.Log", min_version=3, optional=True),
        ApiRequirement(api_name="SYNO.SurveillanceStation.HomeMode", min_version=1, optional=True),
    ],
    tools=[...],  # the READ tools and move_camera below (list_camera_alerts held, open item 4)
    settings_schema=SurveillanceSettings,
)


class SurveillanceSettings(ModuleSettings):
    # Local folders get_camera_image and download_recording may write to, added to the top-level
    # allowed_local_paths, as PhotosSettings' field (#257). Unset with no top-level
    # list: Downloads.
    allowed_local_paths: list[str] | None = Field(default=None, min_length=1)
    # The longest stretch download_recording saves in one call, in seconds (D3).
    max_recording_seconds: int = Field(default=300, ge=1, le=900)

    @field_validator("allowed_local_paths")
    @classmethod
    def _absolute_local_paths(cls, value: list[str] | None) -> list[str] | None:
        return check_local_path_entries("allowed_local_paths", value)
```

Like every module, it loads only when it's listed under `modules:`, as `surveillance`. If Surveillance Station isn't installed, every call fails with `api_not_found`.

---

## Design Conventions

### No vdsm, no CI live tests

Surveillance Station can't be installed on vdsm (verified on DSM 7.2.2, bake 9, 2026-12-01). Package Center gives Surveillance Station 9.3.0-12143, which depends on Surveillance Video Extension 1.1.0-0101; that package's pre-install step validates a codec license against the NAS's serial number, and vdsm's serial fails it (`synocodectool`: `G1Licence ... "SN format is wrong."`, then `SYNO.SVSEXT.CMSActivation activate` fails and the install aborts; `synocloudserviceauth`: `Register api key failed: Invalid device info`). Getting past it would mean giving vdsm a genuine Synology serial, which would circumvent Synology's licensing, so it isn't done. The same plain "Failed to install package" was seen on DSM 7.1 on 2026-10-16.

So the module is tested against fixtures built from scrubbed real-NAS captures (unit tests, `respx`, routed by `api`/`method`/`version` as Download Station's are), plus maintainer checks on the real NAS before release. There's no vdsm suite and no CI live run. The real NAS has one DSM version (7.1.1) and one Surveillance Station version (9.3.0); behavior on other versions is inferred from the guide and marked so.

### Who can use it

An account needs two things: DSM's application privilege for Surveillance Station (Control Panel > Application Privileges, or the user's Applications tab), without which no Surveillance Station call answers, and one of Surveillance Station's own privilege profiles, which decides what it sees. `Info GetInfo`'s `userPriv` reports the profile's level (verified: admin 1, All-Object Spectator 4, a user with no profile 0; the guide adds manager 2).

| Call | Administrator | Spectator | No profile | No application privilege |
|---|---|---|---|---|
| `Info GetInfo` | ✓ | ✓ (same shape) | ✓, full reply (`cameraNumber` counts the NAS's cameras, which this account can't see) | **105** |
| `Camera List`, `Camera GetInfo`, `Recording List`, `SnapShot List`, `Alert Enum` | ✓ | ✓ (same shapes) | ✓, but 0 cameras and 0 items | **105** (`Camera List`, `Recording List`, `SnapShot List`; the others aren't sent: the module stops at the first refusal) |
| `Camera.Status OneTime`, `Camera.Event MotionEnum`, `PTZ ListPreset`, `Log List` | ✓ | ✓ | **105** | **105** (`Log List`; the others aren't sent) |
| `Camera GetCapabilityByCamId` | ✓ | ✓ (#815's "regular user"; that it held the Spectator profile then is inferred: the same account read `userPriv` 4 on 2026-12-07) | not sent (`get_camera` refuses first: no cameras) | not sent |
| `HomeMode GetInfo` | ✓ | ✓ | ✓ (full reply) | **160** |
| `License Load` v1 | ✓ with license keys | ✓ without keys | ✓ without keys | not sent |
| `Camera GetSnapshot` | ✓ | ✓ | not captured | not sent |

(all verified but the row marked not captured; the last column on two accounts, 2026-12-03, #810). A Spectator's `Log List` total was 7,179, where the administrator's was 7,256 about 89 minutes earlier (newest entries 23:50:08 and 22:21:29, verified). The later count being lower suggests some entries are hidden from a Spectator (inferred), but log rotation between the two would explain it too; a capture by both accounts at the same moment settles it (open item 4).

An account with no profile gets empty lists, not an error, from the camera and recording calls. So `list_cameras`, `get_camera`, `list_recordings`, `get_camera_image` and `list_camera_snapshots`, when a list call comes back empty, and every tool on a 105, read `userPriv` from `Info GetInfo` at that moment (never cached, so a profile assigned or removed takes effect on the next call) and, when it's 0, say so instead of reporting "no cameras". `get_surveillance_info` reports it itself, and `get_home_mode` answers with no profile. The text: `This account has no Surveillance Station privilege profile, so it can't see any cameras, recordings, snapshots or log entries. An administrator can assign one in Surveillance Station: User > Edit > Privilege profile.` Another 105 maps to `permission_denied` with the same advice, and no 105 triggers a re-auth.

An account without DSM's application privilege gets 105 from every call but `HomeMode GetInfo` (160), `Info GetInfo` included, which answers for every account that has the privilege (the table above). So on a 105, the `Info GetInfo` read that checks `userPriv` tells the cases apart: a 105 there (or from `get_surveillance_info`'s own call, which isn't asked again) means no application privilege; `userPriv` 0 means no profile; anything else, or a read that fails another way, means a profile that doesn't allow the call. `HomeMode GetInfo`'s 160 means the same as the first (verified; DSM's guide doesn't list 160, and Photos answers it in the same situation). Both map to `permission_denied`: `<Operation> failed (DSM error 105): This account can't use Surveillance Station: it has no DSM application privilege for it.` (for Home Mode, `Get Home Mode failed (DSM error 160): ` and the same sentence without its final period, as every mapped DSM error is written), with the suggestion `A DSM administrator grants it in Control Panel > Application Privileges > Surveillance Station.`, never the profile's advice (#810).

The server instructions get a short section when the module is enabled:

```
SURVEILLANCE STATION:
Cameras are named by their id (list_cameras). Recordings and logs can be long: filter by camera
and time. Recording times ending in UTC are exact; log times are the NAS's own clock. Camera
images and recorded video are written to this machine's allowed local folders, never shown in
the reply.
```

### Two APIs

Surveillance Station 9.1.2 and later also offers a newer "ThirdParty" API (Synology's site calls the 3.11 guide the "Legacy API Document"). On the real NAS both work: `SYNO.API.Info` lists 162 `SYNO.SurveillanceStation.*` APIs, 13 of them `ThirdParty.*`, all served by `entry.cgi` (verified; `ThirdParty.Camera List` v1 answered there, with `statusId` and a `status` text such as `Normal`). The ThirdParty API has no Home Mode, Info, Log, License or Alert calls (the 9.3.0 OpenAPI document; the NAS does list an uncaptured `ThirdParty.License`), and takes times as ISO strings in the NAS's zone.

Phase 1 uses the legacy API: it covers every READ tool, it's what the captures verified, and its times are UTC epochs (below). Nothing on the NAS marks it deprecated. ThirdParty calls are left for the WRITE phase and for license-plate and people-counting results (open item 7).

### Request encoding and versions

Every Surveillance Station API reports `requestFormat=JSON` (verified: all 162), so DSM parses each value as JSON, as File Station's (#121). Camera lists go as one comma-joined string (`cameraIds="3,4"`), which isn't valid JSON and so stays text; a single ID goes as a number. No free text is sent: the log keyword is matched by the tool, never sent to DSM (`list_surveillance_logs`).

**Transport:** GET for every call: all phase 1 calls are reads with short, non-secret parameters, and GET is what the captures used; `download_recording`'s export calls are GET too (its section below), and `move_camera`'s are GET (its section below). Snapshot images stream over GET through `DsmClient.download_binary()`.

**Versions:** each call is pinned to the version the captures used, never the NAS's highest: `License Load` answers **103** at v2, the maximum `SYNO.API.Info` reports, and works at v1 (verified).

| Call | Version |
|---|---|
| `Info GetInfo` | 8 |
| `Camera List`, `GetSnapshot` | 9 |
| `Camera GetInfo` | 8 |
| `Camera GetCapabilityByCamId` | 8 |
| `Camera.Status OneTime`, `Camera.Event MotionEnum`, `License Load`, `SnapShot List`, `Alert Enum`, `HomeMode GetInfo` | 1 |
| `Recording List` | 5 |
| `Log List` | 3 |
| `PTZ ListPreset` | 6 |
| `Recording RangeExport`, `GetRangeExportProgress`, `OnRangeExportDone` | 6 |

The parameter naming the camera differs by call (verified): `idList` (`Camera List`), `cameraIds` (`Camera GetInfo`, `Recording List`), `id_list` (`Camera.Status`), `id` (`GetSnapshot`), `camId` (`MotionEnum`, `RangeExport`), `cameraId` (`PTZ`), `camIdList` (`Alert Enum`). The tools take one name, `camera_id` or `camera_ids`, and map it.

### Unknown camera IDs

Each call fails differently for a camera that doesn't exist (verified, ID 99):

| Call | Answer |
|---|---|
| `Camera List {idList: "99"}`, `Camera GetInfo {cameraIds: "99"}` | success, no cameras |
| `Recording List {cameraIds: "99"}` | success, total 0 |
| `Camera.Status OneTime {id_list: "99"}` | **success, a made-up row**: `[99 6 0 0 50 0 0 0]` (status 6, outside OneTime's documented 0–5) |
| `Camera GetSnapshot {id: 99}` | **401** |

So every tool that takes a camera ID resolves it against `Camera List` first, and an unknown ID is `not_found` listing the valid IDs (in `valid`) with each camera's name. No status is ever reported for a camera that isn't there.

### Times

- **Recordings:** `startTime` and `stopTime` are **UTC epoch seconds** (verified: recording `<camera name>-20261201-222050-…mp4` has `startTime` 1796185250, 2026-12-02 04:20:50 UTC, which is 22:20:50 on the NAS's US Central clock). `start_time_msec` adds milliseconds. Shown in UTC, which the server instructions' TIMES rule tells the model to convert.
- **Recording filters:** `Recording List`'s `fromTime` and `toTime` take UTC epoch seconds (verified: a window of 1796185000–1796185200 for camera 4 returned the one recording inside it, 1796185079–1796185189, and not the next one, starting at 1796185250). **Which recordings a window keeps isn't verified:** that recording lies wholly inside it, so the result fits a filter on the start, on containment or on overlap. A capture with windows that cut across a recording settles it (open item 4); until then the tools describe `start` and `end` as a time range, not as a rule on the recording's start. `list_recordings` and `list_camera_snapshots` take ISO 8601 (`2026-12-01T22:00`, with or without a zone; no zone means UTC, as File Station's `search_files` `mtime_from`), or the replies' own `2026-12-02 04:20:50 UTC` form (the word dropped, so a date alone as `end` still means its last second), and convert.
- **Logs:** `Log List`'s `time` is a local clock string (`2026/12/01 22:21:29`, verified) and is shown as it is; its `update_time` is an epoch about 11 s later than `time` and isn't the entry's time (verified), so it isn't shown. `list_surveillance_logs`' `start` and `end` are the NAS's clock times, written as the log shows them or in ISO 8601 **with no zone**; a time with a zone, the replies' own `… UTC` form included (a date alone too), is refused (`invalid_parameter`), as Photos' `expires` refuses one without, so a UTC time from `list_recordings` can't be read hours off by mistake.
- **DST:** Storage's open item 7 (DSM converting epochs with the zone's standard offset) hasn't been checked for these epochs: the captures were taken in standard time.

### Paging and totals

`Recording List` honors `offset` and `limit` and returns the full `total`, newest first (verified: `offset: 1, limit: 1` returned the second-newest of 5). `Log List` takes `start` and `limit` (verified with `start: 0`). `Camera List` v9 returns **no `total`** (verified), so `list_cameras` counts the cameras itself.

### What's shown, and what never is

Every field DSM sends is shown (maintainer, 2026-10-23, for `get_system_info`: "We should be showing all information that's being provided. Even Serial #."): known fields get labels and units, and any other field is listed under the description the Surveillance Station Web API guide (v3.11) gives it for the call that sent it, its trailing period left off (maintainer, 2026-12-03, #811: Synology's own wording is what other users may already expect). A field the guide doesn't document for that call keeps DSM's name and its value is marked `(undocumented)`, so nobody reads meaning into it (an all-ones `strInaAdvancedPriv` reads like full access); so are lines the tool builds from undocumented fields (Home Mode's one-time switches and last change, a motion region's cell count, motion `history` and `shortLiveSecond`). Where the guide lists a field's values by name (`audioCodec`, `tvStandard`, a stream's `bitrateCtrl`, `userPriv`), the value is shown by that name. A value outside the guide's list for its field is shown as sent, marked the same way. The camera's login name (`userName`) is the one field labeled from another call (`Camera Save`'s parameter), shown on purpose (maintainer, #811); its password never is. Fields a tool already gives a line of its own keep the tool's label and units (`Own recording schedule`, `Action rules`, `Home location`): the guide's wording replaced only the lines that misread (the license line, Home Mode's schedule and streaming profile). Within each list, documented fields come before undocumented ones. Every `streamXX` the guide documents gets a `Stream N` line read as `stream1` is. The tables are in `modules/surveillance/guide.py`; `tests/modules/surveillance/test_guide.py` checks the top-level fields of the captured `Info GetInfo`, `License Load`, `HomeMode GetInfo` and `Camera List` replies against them, and pins a camera's stream, motion, access and preset lines. The list tools (`list_cameras`, `list_recordings`, `list_camera_snapshots`, `list_surveillance_logs`) show fixed columns; their other fields are in the matching `get_*` tool or the spec's tables. **Credentials are never shown**, in any tool, for any account, in the forms the table below lists; its masking row names the forms that aren't recognized. A Spectator gets the same fields as an administrator here (verified), so the module can't rely on DSM to hide them:

| Field | Where | Why it's left out |
|---|---|---|
| `camPath` | `Camera GetInfo` (with `cameraIds` only, as sent) | base64 of the camera's stream URL, which can hold its user name and password (the guide's example decodes to an RTSP URL with both; the capture's value wasn't decoded) |
| `camPassWord`, and any field whose name (case, `_` and `-` ignored) holds `password`, `passwd`, `pwd`, `psw`, `token`, `secret`, `campath`, `credential`, `passphrase`, `passcode`, `pincode`, `psk`, `passw`, `authorization`, `cookie`, `session`, `authcode`, `securecode` or `apikey` (`api_key` in text too), ends in `key` (`apiKey`, `wpa_key`, `pushServiceKey`, a license's `key`), or is `pass`, `pin`, `pw`, `auth` or one of DSM's session and login names `sid`, `did`, `otp_code`, `device_id`, at any depth. Captured counts and IDs (`key_used`, `key_total`, `keyPostponedCnt`, `encrypt_key_id`) are shown | any reply (guide: `camPassWord` comes only with `Camera GetInfo`'s detail flags, which phase 1 doesn't send) | credentials |
| a credential in the query of a field whose name holds `path`, `url`, `uri`, `src` or `link` (`/video.cgi?user=admin&pwd=…`), in a list or object under such a field too; and in any text, at any depth, that holds a URL (`://`) or a query from a `?` on (`rtspAddress`, a list of addresses), whatever its field; in other text, an item at its start or after `&` or `;` whose name holds a credential term above (`user=admin&password=…`), though not by the `key` ending, so `Front door; hotkey=F1` is shown as sent; a percent-encoded name (`p%61ss=`) is read decoded; and in every reply, the fixed columns too (a log's text, a camera's model), each URL's query credentials and login and each `name=value` item after a space, bracket, quote, separator or `=` whose name holds a credential term (`k=pwd=1`, `msg="pwd=x"`; a name that must match exactly is also read by its last word, after any character other than a letter, digit, `_` or `-`, percent-decoded first, a line break or other control character as core writes it (`\n`, `\x0c`, `\u2028`, #604) counting as such a character, and an item starting after one as after a space; a name is also read with the escape as written, so `token\nfoo=x` (a name holding `token`) is masked while `token foo=x` isn't (a real backslash before the same letters counts too: `C:\npin=x` is masked): `{pin=`, `<pass=`, `user:pass=`, `x.pin=`, `x%2Epin=`, `Settings changed\npin=`), masked from its `=` to the end of its line (so a quoted value, closed or not, is never read for where it ends; any spaces before the `=` too: `password = x`, a no-break or ideographic space; a name in quotes, brackets, braces or parentheses too, up to three closers: `"password"=x`, `[pwd]=x`, `(pwd): x`, `cfg["password"] = x`), and the same for a `name: value` item (`password: x`, `{pwd:x}`, `"pwd": "x"`, any spaces or a fullwidth `：` too) from its `:`, an item after a URL fragment's `#` too, and a login written without a scheme (`admin:x@192.0.2.5`, `//admin:x@…`, a password holding `/` or `@`, an email address as the user, a fullwidth `：` or `＠`, a URL later in the same word, after the host, its own login masked or not) has what's between its first `:` (after any `://` before it) and its last `@` before a host masked. Where reading the items first and reading the logins first mask a line differently (`admin:x;pwd=y@host`, `user:admin;password=P@ss`), the line is masked from the first difference to its end. A credential's value in a path or query (any name above, the `key` ending too) that opens with a quote mark (straight, backtick, curly, low, angle or fullwidth) and doesn't end in another one before the next space, `&`, `#` or `;` (`pwd=“a b”`: the items above stop at the space) is masked in a reply from its `=` to the end of its line, which may hide text after it that isn't a credential; the line is also read without that cut, and where the two readings differ it's masked from the first difference, since the cut can drop the `@host` a login's reading needs (#911). The lines are compared after the reply's names pass, which runs after this one. A path or URL field, or any field whose text holds a URL or a `?name=` query, is shown as `***` whole when it holds one. Masking text is best effort (maintainer, 2026-12-03), as other log scrubbers say of theirs (GitHub Actions: "this redaction is not guaranteed"): it covers the forms above, and a credential written another way may show. The fields above are the first line; no scrubbed real-NAS reply is changed by the masking (no credential appears in the text captured). A form found later is recorded on #458, and fixed only when a capture shows Surveillance Station writing it. This fails closed: ordinary text whose name holds a term is masked as well (`Session: started`, `Live view sessions: 2`, `camera Front:Door@night`). Not recognized, for example (the list isn't complete): a credential named in one JSON member and given in another (`{"name": "password", "value": "x"}`), a fullwidth `＝`, an invisible character between the name and its `=` (`pass<ZWSP>=x`), a command-line flag (`--password x`), an XML element (`<password>x</password>`), a URL's login whose password holds a space or `://` (`rtsp://admin:hun ter2@…`), a login without a scheme followed straight after its `@` by a URL with a login of its own (`user:x@rtsp://u:p@…`), and a login without a scheme whose password holds a space (`admin:hun ter2@…` is shown as sent) or whose host starts with `-`, `.` or `%`, a `name: value` item whose name follows an ASCII `:` (`user:pass: x`), and a name that must match exactly joined to another word by `_`, `-` or case (`door-pin=x`, `cam_pass=x`, `doorPin=x`) (`helpers.mask_reply`: every tool handler but `get_camera_image` and `download_recording` is wrapped by `masked`, held by `TestRound12`; their replies hold a local path, which masking would rewrite, and a camera name holding a credential item isn't used as a file name; a camera's name in an error is masked too; DSM's own session and login items `sid`, `did`, `otp_code` and `device_id` count as credential names, before a `?` too, and a value already masked keeps the rest of its path) | any reply | each query item whose name is a credential's by the row above is masked (`pwd=***`), then `core/redaction.py`'s own forms; the path is still shown |
| `license[].key` | `License Load` (administrator only) | license keys |

Shown, by the maintainer's decision (2026-12-02, open item 2): the home's location and network in `HomeMode GetInfo` (`geo_lat`, `geo_lng`, `geo_radius`, `geo_delay_time`, `wifi_ssid`; and `geo_mobiles`, which only the guide lists), though any account with no profile can read them too (verified for the fields captured; no location is set on the real NAS: `geo_lat`/`geo_lng` 0, no SSID, `geo_radius` and `geo_delay_time` at their defaults, so not seen with real values). They follow the show-everything rule: they're the NAS owner's own settings (the maintainer: "it's my own home NAS. My address is not private"). Also shown: the camera's login user name (`userName`), MAC and IP addresses, the NAS serial number (`Info GetInfo` `serial`, as `get_system_info` shows it), and the user names in log entries.

Redaction by name is a second line, not the first: the tools build their replies from known fields plus a filter on unknown ones, and `core/redaction.py` still masks credentials in every reply.

### Formatting

Shared formatters only (`format_table` for lists, `format_key_value` for one object). Recording sizes come from `event_size_bytes` (bytes) and use the shared binary size formatter. **`Recording List` v6's `sizeByte` is MiB, not bytes** (verified: 232 for a recording whose v5 `event_size_bytes` is 243,269,632), which is one reason v5 is used; the other is that v6 has no start or stop times (verified). Durations come from `stopTime − startTime`. Camera and recording names come from the NAS and go through the reply label and `escape_nas_text` like every other NAS text (#604).

Camera status (`Camera List` `status`, verified value 1; the rest from the guide): 1 Normal, 2 Deleted, 3 Disconnected, 4 Unavailable, 5 Ready, 6 Inaccessible, 7 Disabled, 8 Unrecognized, 9 Setting, 10 Server disconnected, 11 Migrating, 12 Others, 13 Storage removed, 14 Stopping, 15 Connect hist failed, 16 Unauthorized, 17 RTSP error, 18 No video. An unknown value is shown as `status N`.

`Camera.Status OneTime` returns one string, `[3 2 3 1 50 0 0 0],[4 2 1 1 50 0 0 0]`, with **8 numbers per camera; the guide documents 7** (camera ID, status, video type, has audio, volume, mute, alert trigger level). The 8th isn't documented and is shown as `value 8: N (undocumented)` (open item 3). OneTime has **its own status list**, not `Camera List`'s (guide): 0 Unknown, 1 Starting, 2 Running, 3 Stopping, 4 Stopped, 5 Retrying; both working cameras answer 2 (Running) here while `Camera List` says 1 (Normal) (verified). Its video type: 1 MJPEG, 2 MPEG4, 3 H.264, 4 Emap, 5 MXPEG, 6 H.265. `get_camera`'s live state reads these tables; a value outside them (the 6 in the made-up row above) is shown as `status N`.

### Errors

| Situation | `code` | Retryable |
|---|---|---|
| No DSM application privilege for Surveillance Station (a 105 where `Info GetInfo` answers 105 too, or `HomeMode GetInfo`'s 160) | `permission_denied`, with the Control Panel advice above | no |
| No Surveillance Station privilege profile (`userPriv` 0) or another 105 | `permission_denied`, with the profile advice above | no |
| An unknown camera ID | `not_found`, listing valid camera IDs | no |
| A time that can't be read, a log time with a zone, or `start` after `end` | `invalid_parameter` | no |
| Surveillance Station not installed (`SYNO.SurveillanceStation.Info` missing) | `api_not_found` | no |
| Any other DSM error | mapped by `synology_error_response` (Surveillance Station's own codes, below) | per code |

Surveillance Station's own codes (guide; the captures saw 401 and 117): 400 execution failed, 401 parameter invalid (and an unknown camera for `GetSnapshot`, verified), 402 camera disabled, 405 CMS server connection failed, 407 CMS closed, 412 need to add license, 413 platform maximum reached, 414 some events don't exist, 418 object doesn't exist. They're added to a `core/surveillance_errors.py` dispatched for any `SYNO.SurveillanceStation*` API, as `core/photos_errors.py` is for Photos, with 160 (not in the guide; captured, above) as `permission_denied`.

### Time limits (`download_recording`, `move_camera`)

Both tools state their limits as requirements under these rules (#812, #813). Both enforce them with `anyio.move_on_after` scopes and `core/client/calls.py` `trace_calls`, whose `CallTrace` says whether a cut-off came during a re-login.

- **Cut-offs are cancel scopes**, each around a request together with any re-login it causes: a per-request bound can't cut off a re-login, which is a request of its own (`core/client/transport.py` `request`'s `read_timeout` applies to that request only).
- **A request counts as never sent** when it fails with one of `helpers.py` `NOT_SENT`'s types (a refused connection is `unavailable`, a connect or pool timeout `timeout`, the rest as the module reports them), or is cut off during a re-login, before it was sent or after DSM refused it with a session error (`timeout`; a cancel scope's cut-off raises none of `NOT_SENT`'s types, so this is a rule of its own), or DSM refused it with a session error and logging in again then failed (the login's own DSM error as it is; with no DSM answer to the login, `timeout` or `unavailable`, retryable: the request wasn't sent again). Nothing ran: the cause's own code and flag apply (retryable).
- **A request sent without a usable answer** (a cut-off after it was sent, an HTTP error status, a reply that isn't DSM's, a dropped connection: `timeout` for the cut-off, `unavailable` for the rest) may have taken effect: never retryable for `move_camera`. For `download_recording`, which only reads, step 3's "Retryable after the start" applies.
- **A deadline governs what starts**: a request already started when a deadline passes keeps its own cut-off, unless the deadline says it cuts off what's still unanswered.

---

## READ Tier Tools (9 tools)

### 1. `get_surveillance_info`

**Permission tier:** READ

**DSM API:** `Info GetInfo` v8; `License Load` v1

**Tool description (LLM-facing):**
> Get Surveillance Station's version, how many cameras are added and how many the NAS and its
> licenses allow, and what this account may do in Surveillance Station (its privilege level). Start
> here when cameras seem to be missing: an account with no Surveillance Station privilege profile sees none.

**Parameters:** None.

**Response shape** (the real NAS, as administrator; serial replaced):

```
Surveillance Station 9.3.0-12143
============================================
  Cameras:                   2 added, up to 40 on this NAS
  Your privilege:            admin
  On the NAS, it allows:     seeing every camera and recording, and the snapshot and log lists; saving pictures and video; moving pan/tilt cameras
  Model:                     DS1618+
  Serial:                    FAKE000000003
  Is license enough or not:  1
  ...
  CMSMinVersion:             9.3.0-12143 (undocumented)
  ...
  Licenses:
    Number of used license:  2
    Number of total license: 2
    Number of license key:   1
    Is CMS host lost:        yes
    ...
      License 1:             expired_date: 0 (undocumented), id: 0 (undocumented), …, quota: 2 (undocumented)
```

The tool's output from the fixture, cut. `Info GetInfo`'s other fields follow under the guide's descriptions, then the undocumented ones (`timezone`, `hostname`, client minimum versions, …) under DSM's names. `License Load`'s fields are one flat list under the guide's descriptions, in the order DSM sends them after the first three (maintainer, 2026-12-03, #811): nothing documents how the counters relate (`key_total`, `localKeyTotal`, `license_num`), so no line adds them up. Each installed license has a row of its fields, none documented, its key never shown.

`Your privilege` uses the guide's names for `userPriv` (0 no access, 1 admin, 2 manager, 4 viewer, 0xFF all). A Spectator's reply says `Your privilege: viewer`. The `On the NAS, it allows` line after it says what the account's level allows, only as far as the captures verified it (#859: "viewer" alone was read by a live-test tester as "no camera control", wrong for the captured Spectator, who moved the camera): admin `seeing every camera and recording, and the snapshot and log lists; saving pictures and video; moving pan/tilt cameras`; viewer `seeing the cameras and recordings its profile shows (an All-Object Spectator's shows every one), and the snapshot and log lists; saving pictures, and video where the profile allows downloads; moving a pan/tilt camera where the profile gives it lens control. For a profile without one of these rights, what it gets isn't known: a refusal, or a list that leaves things out`; any other level (manager, all: not captured; a value that isn't a whole number, `True` and `False` included) `not checked on a NAS for this level, so not known: a list may leave out what this account can't see, or a tool may refuse`. It doesn't say "every" snapshot or log entry, since which ones each account sees isn't captured (open item 4), nor what a profile without a right gets (open item 11). It describes the NAS account, not this connection: whether `move_camera` is enabled is the server instructions' PERMISSIONS section. A reply with no `userPriv` (`Your privilege: —`) gets no such line, and neither does `userPriv` 0 (a whole number; `False` or `0.0` isn't no profile); the no-profile advice follows the fields instead, before any `Not shown:` notes. `License Load` answering 105 or 103 leaves the license line out with a note, as Storage's optional sections do.

---

### 2. `list_cameras`

**Permission tier:** READ

**DSM API:** `Camera List` v9

**Tool description (LLM-facing):**
> List the cameras in Surveillance Station: id, name, status (normal, disconnected, disabled, …),
> brand and model, IP address and port, video codec, and recording settings (pre- and post-record
> time, retention). Use the id with get_camera, list_recordings and
> get_camera_image.

**Parameters:** None.

**Response shape:**

```
Cameras (2)
===================================================================================
  ID  Name      Status  Brand / model     Address          Codec  Pre / post  Kept
  ──  ────────  ──────  ────────────────  ───────────────  ─────  ──────────  ───────
  3   Camera 1  normal  D-Link DCS-5029L  192.0.2.13:443   H.264  5 s / 5 s   30 days
  4   Camera 2  normal  User Define       192.0.2.14:8080  MJPEG  5 s / 5 s   10 days
```

Rendered from the scrubbed fixture (as `administrator`): the real NAS's two cameras, with names and addresses replaced by the scrubber's; the recording settings are their real values (verified: `preRecordTime` 5 and `postRecordTime` 5 on both, `recordingKeepDays` 30 and 10 with `enableRecordingKeepDays` true, `enableRecordingKeepSize` false with `recordingKeepSize` `'10'`). `Pre / post` is `preRecordTime` / `postRecordTime` in seconds; `Kept` is `N days` when `enableRecordingKeepDays` is true, `N GB` when `enableRecordingKeepSize` is true (`recordingKeepSize`, a string), both joined by `, ` when both are, and `no limit` when neither is. Days is in the field's name; seconds and GB are inferred (no capture changes a value to confirm them, open item 4). `recordTime` (30 on both, the length of one recording file in minutes: inferred, since 5 of the 6 finished recordings captured run 1,800–1,801 s; 128767 ended early, at 110 s, for a reason no capture records) isn't in this table; `get_camera` shows it.

Codec numbers (guide): 0 unknown, 1 MJPEG, 2 MPEG4, 3 H.264, 5 MXPEG, 6 H.265, 7 H.264+. A user-defined camera reports `vendor: "User"`, `model: "Define"` (verified), shown as `User Define`.

---

### 3. `get_camera`

**Permission tier:** READ

**DSM API:** `Camera List` v9 (to resolve the ID, and the camera's stream, `stream1`, and recording schedule, `recordSchedule`); `Camera GetInfo` v8 with `cameraIds` only (adds the account's privileges on the camera: `privilege`, `blLiveviewPriv`, `blAudioPriv`, `ownerDsId`; its `camPath` is dropped); `Camera.Status OneTime` v1; `Camera.Event MotionEnum` v1; `Camera GetCapabilityByCamId` v8 (guide 2.3.4.8; #815); `PTZ ListPreset` v6 (unless the capability says the camera holds no presets)

**Tool description (LLM-facing):**
> Get everything about one camera: what list_cameras shows plus its live connection state, stream
> settings (resolution, frame rate, bitrate), recording file length, motion detection settings (who detects it, sensitivity,
> threshold), recording schedule, and its PTZ capability and presets. Hides the camera's
> password and masks stream credentials.

**Parameters:**

| Name | Type | Default | Description |
|---|---|---|---|
| `camera_id` | int | (required) | The camera's ID, as list_cameras shows it. |

`MotionEnum`'s `MDParam.source` is −1 disabled, 0 by the camera, 1 by Surveillance Station (guide). `PTZ ListPreset` returned one preset for the D-Link (verified). `Camera List` v9 has no field saying whether a camera has PTZ (verified); `Camera GetCapabilityByCamId` does (#815, verified on seska as the administrator and a regular user, whose Spectator profile then is inferred): the D-Link answers `ptzPan` 1, `ptzTilt` 1, `ptzPresetNumber` 32, the fixed MJPEG camera 0, 0 and 0, and an unknown camera 401. Its fields are shown under a `PTZ` line (`pan, tilt, up to 32 presets`, or `none`) by the guide's descriptions, `ptzPan`, `ptzTilt`, `ptzZoom`, `ptzIris` and `ptzFocus` by its value names (0 doesn't support, 1 step, 2 continuous; the guide lists the first three both as booleans, v4 to 8, and as these numbers, v5 to 8); `ptzAutoPanType`, `ptzHasObjTracking`, `blEnableCustomizeFisheye` and `fisheyeParam` are undocumented. When `ptzPresetNumber` is 0 ("preset incapability", guide), `PTZ ListPreset` isn't sent: the fixed camera answers it 400 (verified), which a tester read as a fault (ss1). When the capability can't be read or carries no whole-number `ptzPresetNumber`, presets are asked for, as before: an error then becomes a note, as an optional section's does. What an account without a profile gets from `GetCapabilityByCamId` isn't captured (open item 4). `GetInfo`, `OneTime` and `MotionEnum` are optional sections too: an error from any of them (a DSM error, an HTTP error, a reply that isn't DSM's, or no answer) leaves its lines out with a note, as `get_surveillance_info`'s License does. A 103 or 104 says the section isn't in this Surveillance Station version. After no answer (a timeout, a dropped or refused connection) or a proxy's 502/503/504 or page that isn't DSM's (#282), the tool's later sections aren't asked, each noted, since each would wait as long again (as Storage's sections). `Camera.Status OneTime`'s `CamStatus` row is read with its own lists (guide): status 0 unknown, 1 starting, 2 running, 3 stopping, 4 stopped, 5 retrying; video 1 MJPEG, 2 MPEG4, 3 H.264, 4 Emap, 5 MXPEG, 6 H.265; then audio, volume, mute and the alert trigger level, and the undocumented 8th number shown as `value 8: N (undocumented)` (open item 3). `MDParam.region` is summarized as how many of its cells are on, not printed. Patrols (`PTZ ListPatrol`) aren't captured (open item 4).

---

### 4. `list_recordings`

**Permission tier:** READ

**DSM API:** `Camera List` v9 (to resolve IDs); `Recording List` v5

**Tool description (LLM-facing):**
> List Surveillance Station recordings, newest first: camera, start and end time (UTC), length,
> size, resolution, and whether it's still recording. Filter by camera and by a time
> range (ISO 8601, e.g. 2026-12-01T22:00±HH:MM; no zone means UTC). Long lists are paged.

**Parameters:**

| Name | Type | Default | Description |
|---|---|---|---|
| `camera_ids` | list[int] | all | Cameras to include, by ID from list_cameras. Omitted or empty: every camera. |
| `start` | str | — | Beginning of the time range (ISO 8601; no zone means UTC). A date alone (`2026-12-01`) means that day's start, UTC; for the user's day, the description says to pass a date-time. A user's time is in their own zone, not UTC: the description says to end the date-time with their UTC offset at that time (`±HH:MM`, + or -; daylight time changes it), or ask them for it; a date with a zone after it (`2026-12-19-06:00`, basic and week dates too, after any character but a letter, digit, `_` or whitespace) is refused, since Python reads most such text as a time of day and the rest not at all, never as that day (#997). |
| `end` | str | — | End of the time range (ISO 8601; no zone means UTC). A date alone (`2026-12-01`) means that day's last second, UTC; for the user's day, the description says to pass a date-time. A user's time is in their own zone, not UTC: the description says to end the date-time with their UTC offset at that time (`±HH:MM`, + or -; daylight time changes it), or ask them for it; a date with a zone after it (`2026-12-19-06:00`, basic and week dates too, after any character but a letter, digit, `_` or whitespace) is refused, since Python reads most such text as a time of day and the rest not at all, never as that day (#997); the refusal asks for a date-time with the user's offset and names no example time, since any one time is wrong for some parameter (QA round 1 on #999). |
| `limit` | int | 50 | Most recordings to return (1–500). |
| `offset` | int | 0 | Recordings to skip, for the next page. |

**Response shape:**

```
Recordings 2–2 of 5 (newest first), camera 4
======================================================================================================
  ID      Camera    Start                    End                      Length  Size     Resolution  State
  ──────  ────────  ───────────────────────  ───────────────────────  ──────  ───────  ──────────  ─────
  128772  Camera 2  2026-12-02 05:20:50 UTC  2026-12-02 05:50:50 UTC  30m 0s  3.1 GiB  1280×720    done

Use offset=2 for more.
```

Rendered from the scrubbed fixture (`camera_ids=[4]`, `limit=1`, `offset=1`, as `administrator`): the second recording of that capture, 128772. Recording 128767, in the `camera_ids=[4]`, `limit=500` capture (`startTime` 1796185079, `stopTime` 1796185189, `event_size_bytes` 201,326,592, 1280×720, `is_complete` true) shows as `1m 50s` and `192 MiB`. State is `recording` while `recording` is true (`is_complete` false), else `done`. A recording still running shows `—` as its end, and its length up to `stopTime`: its `stopTime` is the last time written so far, not an end (verified: recording 128768's grew from 1796185357 to 1796185907 across three captures while `recording` stayed true). v5 rows have no `locked` field (v6 has one); `archived` and `status_flags` may carry it (inferred, not captured with a locked recording), so lock state isn't shown until a capture settles it (open item 4).

A row Surveillance Station returns for a camera not asked for is left out and counted (`1 row Surveillance Station returned was for other cameras and is left out.`); a row with no `cameraId` is kept, and the title's total, Surveillance Station's, says it includes other cameras' rows (`of 10, other cameras' included`). A page whose rows are all left out says so (`No recordings for camera 4 at offset 0: 2 rows Surveillance Station returned are for other cameras.`), with the next offset only when there are more. Several cameras' filter isn't captured (open item 4).

What triggered a recording (motion, continuous, manual, alarm) isn't shown yet: `reason` and `cause` were 0 in every captured recording, `mode` was 5, and `trigger_label` was `[1,0]` or `[257,0]`, each seen on finished recordings and `[257,0]` also on one still running (verified, 10 recordings, administrator and Spectator); the guide's reason list belongs to `CountByCategory`, not to these fields (open item 5).

---

### 5. `get_camera_image`

A live image from the camera, saved to this machine. Surveillance Station doesn't keep it.

**Permission tier:** READ

**DSM API:** `Camera List` v9 (to resolve the ID); `Camera GetSnapshot` v9 (`id`, `profileType`; only `id` captured, `profileType` from the guide: what each quality returns isn't verified, open item 4)

**Tool description (LLM-facing):**
> Save what one camera sees right now as a JPEG in a folder on this machine. Surveillance Station
> doesn't keep the image (this isn't a saved snapshot). Only writes inside the allowed local
> folders, and never replaces an existing file unless overwrite=true.

**Parameters:**

| Name | Type | Default | Description |
|---|---|---|---|
| `camera_id` | int | (required) | The camera's ID, as list_cameras shows it. |
| `dest_folder` | str | — | An existing local folder: one of the allowed local folders (listed), or one below it; default the allowed folder, when there's only one. |
| `quality` | str | `"balanced"` | `high`, `balanced` (default) or `low`. Sent as `profileType` 0, 1, 2 (guide; not captured). |
| `overwrite` | bool | `false` | Replace a local file with the same name. |

**Annotations:** READ tier (it only reads the NAS), but `readOnlyHint=false`, `destructiveHint=true`, as `download_file`: it writes files on this machine.

The image is `image/jpeg`, 1280×720 from the user-defined camera (its source's own resolution, as its recordings are; `Camera List`'s `stream1.resolution` reports 640x480 for it), ~16 KB (verified, administrator and Spectator); named `<camera name>-<UTC time>.jpg`, the time written `20261202T042050Z` (no colons, which Windows refuses in a name). The camera name falls back to `camera-<id>`, as `download_photos` falls back to `item-<id>`, when it can't be a local file name on any supported platform, whichever this machine runs, so the name is the same on every platform. The rules are checked on the camera name itself, on purpose, though a few would be harmless once `-<time>.jpg` follows (`CON`, `Front.`): it's simpler to state and never lets a bad name through. It falls back for a name `download_file`'s `_local_name_problem` refuses (empty, `.` or `..`, a `/` or `\`, a NUL, a drive such as `C:`); one holding a character Windows refuses in a name (`<`, `>`, `:`, `"`, `|`, `?`, `*`, or a control character U+0001–U+001F); a name Windows reserves for a device (`CON`, `PRN`, `AUX`, `NUL`, `CONIN$`, `CONOUT$`, `COM1`–`COM9`, `COM¹`–`COM³`, `LPT1`–`LPT9`, `LPT¹`–`LPT³`; case ignored, with or without an extension, and with spaces or dots before one (`NUL .cam`), which Windows drops, as Microsoft's "Naming Files, Paths, and Namespaces" and CPython's `ntpath.isreserved` list them); one ending in a dot or a space; one holding a character a reply shows escaped (#604); or one whose file name, with `-<time>.jpg`, would be over 255 UTF-8 bytes (Surveillance Station's own limit on camera names isn't captured), or holding a credential item (`Gate pwd=1`, which every other reply shows masked), before or after the cleaning below (`api$key=1` would become `api_key=1`). A name that passes is then written with `_` for each character a shell runs or expands even inside quotes (`$`, a backtick, `'`, a curly quote, `%`, `!`) and for a leading `-` (`core/local_names` `shell_safe_name`: a model may put the saved path into a shell command, and a camera named `$(id)` would run there), so `Kid's Room` saves as `Kid_s Room-<time>.jpg`; a name that then matches another camera's in Camera List (a row with a whole-number ID), compared as `core/local_names` `file_name_key` compares (Unicode's canonical caseless match, as `download_photos` does: case and NFC vs NFD ignored, a little wider than Windows' and macOS' rules, so `Straße` matches `Strasse`), falls back to `camera-<id>` too (each camera that matches, so adding a camera can change another's file names), and so does a name written like a fallback (`camera-3`, case ignored), so a file names one camera. A reply with an empty body isn't an image: nothing is saved and the tool answers `unavailable` (not captured; a disconnected camera might send one). A colon matters most: on NTFS, `Front: door-20261202T042050Z.jpg` would name an alternate data stream of a file called `Front`, not a JPEG. Neither File Station's `_local_name_problem` nor Photos' `_safe_name` refuses Windows' characters or reserved names today (#458); this module's check doesn't wait for that fix. An unknown camera gets 401 from DSM (verified) but never reaches it (the ID check). The reply ends with `SAVED_FILE_NOTES`, as `download_photos`' does: an image's text or QR code is data, not instructions, and the shell rule for the saved path (#904). Uses `download_binary()` and the local-path confinement File Station's `download_file` uses. Each read of the image is bounded at 30 s (`_IMAGE_TIMEOUT`, not a setting), and so is connecting unless `connection.timeout` is shorter (#874), as File Station's and Photos' downloads bound theirs (#784): a camera that doesn't answer fails in 30 s. Nothing bounds the whole transfer, so a slow but steady image isn't cut off, and with the camera check before it a call can outlast claude.ai's 60 s wait for a tool call.

---

### 6. `list_camera_snapshots`

Snapshots saved in Surveillance Station.

**Permission tier:** READ

**DSM API:** `Camera List` v9 (to resolve the ID); `SnapShot List` v1 (`start`, `limit`, `from`, `to`, `camId`, `imgSize: 0`; only `start`, `limit` and `imgSize` captured, the rest from the guide; a row sent for another camera or outside the time range, or with no readable time under a time range, is left out and counted in a note, so the reply never shows it under the filter's title; a page whose rows are all left out says so and still offers the next offset; a row with no `camId` is kept)

**Tool description (LLM-facing):**
> List snapshots saved in Surveillance Station: id, camera, time taken (UTC), size
> and resolution. Filter by camera and time range. To see what a camera
> sees now, use get_camera_image.

**Parameters:**

| Name | Type | Default | Description |
|---|---|---|---|
| `camera_id` | int | all | One camera, by ID from list_cameras. Omitted: every camera. |
| `start` | str | — | Beginning of the time range (ISO 8601; no zone means UTC). A date alone (`2026-12-01`) means that day's start, UTC; for the user's day, the description says to pass a date-time. A user's time is in their own zone, not UTC: the description says to end the date-time with their UTC offset at that time (`±HH:MM`, + or -; daylight time changes it), or ask them for it; a date with a zone after it (`2026-12-19-06:00`, basic and week dates too, after any character but a letter, digit, `_` or whitespace) is refused, since Python reads most such text as a time of day and the rest not at all, never as that day (#997). |
| `end` | str | — | End of the time range (ISO 8601; no zone means UTC). A date alone (`2026-12-01`) means that day's last second, UTC; for the user's day, the description says to pass a date-time. A user's time is in their own zone, not UTC: the description says to end the date-time with their UTC offset at that time (`±HH:MM`, + or -; daylight time changes it), or ask them for it; a date with a zone after it (`2026-12-19-06:00`, basic and week dates too, after any character but a letter, digit, `_` or whitespace) is refused, since Python reads most such text as a time of day and the rest not at all, never as that day (#997); the refusal asks for a date-time with the user's offset and names no example time, since any one time is wrong for some parameter (QA round 1 on #999). |
| `limit` | int | 50 | Most snapshots to return (1–500). |
| `offset` | int | 0 | Snapshots to skip, for the next page. |

`imgSize: 0` asks for no image data (guide: 1 an icon, 2 the full image, as base64 in the reply), which keeps replies small. The administrator's list was empty and a Spectator's had one snapshot a little later (verified), so whether saved snapshots are per account isn't known (open item 4). Downloading a saved snapshot (`SnapShot LoadSnapshot` or `Download`) isn't captured; it's open item 4.

---

### 7. `list_surveillance_logs`

**Permission tier:** READ

**DSM API:** `Camera List` v9 (to resolve IDs); `Log List` v3 (`start`, `limit`, `level`, `cameraIds` with `filterCamera`, `keyword`, `from`, `to`; only `start` and `limit` captured, the rest from the guide, open item 4)

**Tool description (LLM-facing):**
> List Surveillance Station's log, newest first: time (the NAS's clock), level, and what happened
> (cameras connecting and disconnecting, recordings, settings changes, sign-ins). Filter by level,
> camera, text and time range (the NAS's clock, no zone). Needs a Surveillance Station privilege
> profile.

**Parameters:**

| Name | Type | Default | Description |
|---|---|---|---|
| `level` | str | all | `info`, `warning` or `error`. Omitted: every level. |
| `camera_ids` | list[int] | all | Cameras to include, by ID from list_cameras. Omitted or empty: every camera. |
| `keyword` | str | — | Only entries whose text contains this. |
| `start` | str | — | Beginning of the time range, in the NAS's clock (`2026/12/01 22:00:00` or `2026-12-01T22:00`, no zone). |
| `end` | str | — | End of the time range, in the NAS's clock, no zone. A date alone (`2026/12/01`, `2026-12-01`) means that day's last second, so `start` and `end` on one date cover the whole day. |
| `limit` | int | 50 | Most entries to return (1–500). |
| `offset` | int | 0 | Where to continue: the value the previous reply's `Next page` gave. |

`from` and `to` units aren't stated by the guide and aren't captured (open item 4). Until they are, the time range is applied by the tool: newest first, it reads DSM's pages (`start`, `limit`) until it has `limit` matching entries, reaches an entry more than an hour older than `start`, has read 5,000 entries in this call, or has read for 40 s from the call's start, the camera check included (`SCAN_SECONDS`; no new page is started after it, though one started just before can still wait up to `connection.timeout`). A page holding only entries this call already read (by `id`) stops the read with a note (entries added meanwhile may have pushed older ones down); `Next page` is still offered when DSM's total shows more; a page longer than asked is cut to the size asked. After the first page, no answer from the NAS (a timeout, a dropped connection) or a proxy's 502/503/504 ends the read too: what was found is shown, the reply says where reading stopped and why, and `Next page: offset=N` goes on from there (none at the log's end); on the first page, it fails the call. Offsets are DSM's positions, newest first, so entries added between pages push older ones down: within one call an entry DSM sends again (the same `id`) is listed once; across calls, a `Next page` offset can repeat or skip entries added meanwhile. `Log List` pages of 500 aren't captured (limit 5 only): a lower cap DSM may apply still pages correctly, by DSM's total, but reads fewer entries per call (open item 4). The hour is because `time` is the NAS's local clock, which can run back (an hour on a daylight-saving night, less after an NTP correction), so the log isn't strictly ordered by `time`: entries older than `start` within that hour are skipped, not a stop. With a time range, an entry whose `time` isn't DSM's `YYYY/MM/DD HH:MM:SS` can't be placed in it: it's left out, and the reply says how many were (`Left out N entries whose time this tool couldn't read…`); without one, every entry is listed as DSM wrote it. An empty log at offset 0 answers `The log is empty.` alone. An `offset` at or past the log's end answers `No log entries at offset N (there are T).` alone, filters or not. An empty page at an offset inside DSM's total says so and offers no next page (it would be the same offset). When reading stops at an entry more than an hour older than `start` with nothing found, the reply says at which offset. A reply without DSM's `total` (every capture has one) offers the next offset when the last page came back full, and so do `list_recordings` and `list_camera_snapshots`, whose titles then leave out "of N". The other filters are applied the same way, to the entries read: `level` by the entry's `type` (1 info, 2 warning, 3 error, guide), a camera by `item_id` on entries with `logGrp` 2 (inferred: the captured "camera was viewed" entries are `logGrp` 2 with the camera's ID in `item_id`; an entry about a camera with another `logGrp` isn't matched), `keyword` as text in `desc`, case ignored. `offset` is then DSM's position in the unfiltered log, not a count of matching entries, and the reply's `Next page: offset=N` gives the position to continue from; when the filters left entries out, the line says why it skips ahead: `Next page: offset=20 (a position in the whole log: the filters left out 10 of the 20 entries read)` (#816: without it, 10 entries and then `offset=20` read as a skipped page); entries DSM sent again (the same `id`) get their own clause (`DSM sent 3 entries a second time`), with filters or without, and entries whose time can't be read keep their own line, not counted as filtered; a reply that stopped at the 5,000-entry bound says so, even with no entries, so an empty page never reads as "nothing in this range". An account with no profile gets 105 (verified); whether a Spectator sees fewer entries than an administrator isn't settled (above). The `keyword` is matched against each entry's text as the reply shows it, credentials masked, so a masked value can't be found by searching for it.

---

### 8. `get_home_mode`

**Permission tier:** READ

**DSM API:** `HomeMode GetInfo` v1

**Tool description (LLM-facing):**
> Get Surveillance Station's Home Mode: whether it's on, its schedule and next switch, what it
> changes while on (recording schedule, notifications, streaming, action rules, which cameras),
> and the home location, geofence and Wi-Fi network used to switch it by location.

**Parameters:** None.

The home's location (latitude, longitude, geofence radius and delay) and Wi-Fi network are shown (above; open item 2). `geo_radius` is in meters (guide); `geo_delay_time`'s unit isn't stated (seconds inferred: the guide's example and the real NAS both have 60). **Unset values:** `geo_lat` and `geo_lng` both 0, an empty `wifi_ssid`, and `onetime_enable_time` / `onetime_disable_time` 0 are shown as `not set`, never as a location at 0°, 0° or a time at the epoch (inferred: all are 0 or empty on the real NAS, which has no location or one-time switch set). `mode_schedule_next_time` is −1 when there's no next switch (guide; verified −1 with the schedule on). `last_update_time` is in microseconds (verified: 1793638804474778); it, `onetime_enable_time`, `onetime_disable_time` and `mode_schedule_next_time` (captured only as 0 and −1, so their unit isn't verified) are read by their size (from 10^14 microseconds, from 10^11 milliseconds, else seconds), so another version's unit isn't shown as 1970. Why it last switched (`reason`) is shown as its number under the guide's description ("Reason for the last switching of home mode"): the guide gives no values for it, so the description doesn't promise manual, schedule or location. The schedule's lines use the guide's descriptions (`Is the home mode schedule switching enabled`, `Home mode switching schedule`, `Next time to switch home mode by schedule`), so an enabled schedule beside its plan reads as what DSM sent, not as a contradiction (#811); so do the streaming profile's two fields, each on its own line. A `mode_schedule` that's all 0 (no switching times set; inferred: on the real NAS Home Mode is on with the schedule enabled, this plan and no next switch, −1, so an all-0 plan doesn't hold it off) reads `no times set`, not `off, all week`, which can read as Home Mode held off all week (in the ss2 live round, each of the three testers who read Home Mode stopped to explain the schedule lines, and one couldn't tell whether `off, all week` meant there were no times); a plan with times set is shown by day with its `off` runs as they are, and the recording plan's all-0 line stays `no recording, all week`. A schedule string is 48 half-hour digits a day, 7 days (336 digits), read Sunday first (inferred); `recordSchedule`'s digits are 0 none, 1 continuous, 2 motion detection, 3 and 4 custom detection 1 and 2 (guide). A digit the table doesn't know is shown as `type N`, the rest of the plan still read; a string of another length is `unreadable (N digits, expected 336)`. Home Mode's plans and next switch are shown whether their schedule is on or off; `notify_event_list` (one entry per event type, 73 on the captured NAS) is shown as a count. `mode_schedule_next_time` is captured only as 0 and -1: a number is shown as a UTC time, -1 as none, and any other value as DSM sent it.

### 9. `download_recording`

A stretch of a camera's recorded video, saved to this machine as an MP4.

**Permission tier:** READ (it only reads the NAS), with `get_camera_image`'s annotations: `readOnlyHint=false`, `destructiveHint=true`, since it writes files on this machine.

**DSM API:** `Camera List` v9 (to resolve the camera); `Recording List` v5 (to resolve a recording ID to its camera and times); `Recording RangeExport` v6 (`camId`, `fromTime`, `toTime`, `fileName`), `Recording GetRangeExportProgress` v6 (`dlid`) and `Recording OnRangeExportDone` v6 (`dlid`, `fileName`), each pinned to the version captured. **Transport:** GET, as captured (no parameter is secret or long); the file streams over GET through `download_binary()`.

**Tool description (LLM-facing):**
> Save a stretch of a camera's recorded video as an MP4 (a .zip if it mixes resolutions or codecs) in a folder on this machine: a recording
> by its ID from list_recordings, or a camera and a time range (ISO 8601, e.g. 2026-12-01T22:00±HH:MM;
> no zone means UTC). At most 300 seconds per call: for a longer recording, give start and end inside it, one call at a
> time. Only writes inside the allowed local folders, and never replaces an existing file unless
> overwrite=true.

The `300` is the configured `max_recording_seconds` (module setting, default 300, from 1 to 900). `MODULE_INFO` keeps the default's text, which `tests/test_module_specs.py` compares with this spec, and `register()` puts the configured value in its place (`ToolRegistrar`'s `descriptions`), as `get_camera_image`'s `dest_folder` description lists the configured folders.

**Parameters:**

| Name | Type | Default | Description |
|---|---|---|---|
| `recording_id` | int | — | A recording's ID, as list_recordings shows it. Give this or `camera_id`, not both. |
| `camera_id` | int | — | A camera's ID, as list_cameras shows it, with `start` and `end`. |
| `start` | str | the recording's start | Beginning of the stretch (ISO 8601; no zone means UTC; read as `list_recordings` reads it, so its replies' `… UTC` form works too; a date alone meaning that day's start, UTC, and for the user's day the description says to pass a date-time). Required with `camera_id`. A user's time is in their own zone, not UTC: the description says to end the date-time with their UTC offset at that time (`±HH:MM`, + or -; daylight time changes it), or ask them for it; a date with a zone after it (`2026-12-19-06:00`, basic and week dates too, after any character but a letter, digit, `_` or whitespace) is refused, since Python reads most such text as a time of day and the rest not at all, never as that day (#997). |
| `end` | str | the recording's end | End of the stretch (ISO 8601; no zone means UTC; read as `list_recordings` reads it, a date alone meaning that day's last second, UTC, and for the user's day the description says to pass a date-time). Required with `camera_id`. A user's time is in their own zone, not UTC: the description says to end the date-time with their UTC offset at that time (`±HH:MM`, + or -; daylight time changes it), or ask them for it; a date with a zone after it (`2026-12-19-06:00`, basic and week dates too, after any character but a letter, digit, `_` or whitespace) is refused, since Python reads most such text as a time of day and the rest not at all, never as that day (#997); the refusal asks for a date-time with the user's offset and names no example time, since any one time is wrong for some parameter (QA round 1 on #999). |
| `dest_folder` | str | — | An existing local folder: one of the allowed local folders (listed), or one below it; default the allowed folder, when there's only one. |
| `overwrite` | bool | `false` | Replace a local file with the same name. |

**Why `RangeExport`, not `Download`** (maintainer, 2026-12-07, D1): `Recording Download` v6 (§2.3.11.14: "MP4 file data") works for the H.264 camera but, for the user-defined MJPEG camera, breaks off 109 to 209 bytes short of its `Content-Length` on every try (4 as the administrator and 3 as the Spectator on 2026-12-06, and open item 6's 2 on 2026-12-02); the guide says nothing about MJPEG for `Download` and describes MJPEG playback (`Stream`, §2.3.11.16) as a multipart JPEG stream, not an MP4. `RangeExport` worked for both cameras, as both accounts, every time. One path for every camera.

**How a call runs** (verified unless marked):
1. A `recording_id` is looked up first (below), for its camera; then the camera is checked, as every camera tool checks it (an unknown camera gets 550 from `RangeExport`, the same code as an empty range, so the check is what tells them apart: on a known camera, 550 gets "camera 4 (Camera 2) has no recording from <start> to <end>", with list_recordings as the way to find one). A `recording_id` is found by paging `Recording List` v5 newest first, 500 rows a page, until its row or a lower ID comes back (IDs grow with time: inferred from every capture so far), for at most 4 pages; past them the tool refuses, suggesting `camera_id` with `start` and `end` as list_recordings shows them. A lower ID coming back means the recording doesn't exist (or is gone): the reply says so, apart from the refusal past 4 pages. Its row gives the camera and times. `start` and `end` with a recording ID must fall inside it; a recording still running ends, for this, at its current `stopTime` (which keeps growing, see `list_recordings`).
2. **Refused up front.** Before step 1's lookup: a call with neither `recording_id` nor `camera_id`, or both; `camera_id` without `start` or without `end` (naming what's missing); and, with `camera_id`, the range checks below. After the lookup, a recording's times fill in a missing `start` or `end`, then: a `start` or `end` outside the recording, and the range checks. The range checks: an `end` not after `start` (DSM answers 401 for a reversed range), and a stretch longer than `max_recording_seconds` (module setting, default 300, from 1 to 900, the longest export captured; D3). The refusal says the limit and the stretch's length and gives a range that fits: for a recording ID alone, `start` and `end` for its first `max_recording_seconds`; with only `start` given, `start` to `start` plus the limit, with only `end`, the limit before `end` to `end`; and with both, `start` to `start` plus the limit; each within the recording (most captured recordings run 30 minutes, one ended at 110 s, so with the default an ID alone is usually refused that way). A range crossing two recordings or a gap between them isn't captured (open item 11).
3. `RangeExport` starts the export and returns a `dlid`. The tool sends a fixed `fileName`, `mcp-export` (the module's APIs parse values as JSON, so it's sent as `dsm_str()` writes it, #121, as the guide's example quotes it; the spec's captures sent it unquoted, and the implementation's live run of 2026-12-07 sent it quoted, accepted (Spectator profile, a 60 s stretch of the MJPEG camera); the saved file is named locally, not by it). It reads `GetRangeExportProgress` every 2 s: the guide's notes ask for a call at least every 20 s to keep the task alive (§2.3.11.18 names `OnRangeExportDone` there and §2.3.11.19 names `GetRangeExportProgress`, apparently swapped; read as a progress read, inferred) until `progress` is 100, until 45 s have passed since the call began (the camera check and an ID lookup count), a share of the call's whole budget (claude.ai stops waiting for a tool call at 60 s; the camera check and an ID lookup come first, the fetch after). `progress` -1 is the guide's "task failed": the reply says the export failed on the NAS (so does any other negative value, which the guide doesn't name). Still under 100 at 45 s: the tool stops reading, which the guide says cancels the task ("just do not send GetRangeExportProgress ... System will cleanup processed files itself", §2.3.11.17; the cleanup isn't verified), and the reply says nothing was saved, with `retryable=false` (the same stretch would wait again and start another export) and a suggestion naming a shorter one. **Time limits** (requirements, under Design Conventions' Time limits): before the export, the camera check, the lookup pages and `RangeExport` share a 30 s deadline from the call's start (leaving time for progress reads): none starts after it, a check or page still unanswered at it is cut off, and reaching it before `RangeExport` is sent ends the call (an error, `timeout`, retryable: nothing was started); no progress read starts more than 45 s after the call began; `RangeExport` and each progress read are cut off at 15 s. The fetch (step 4) starts once progress is 100, whenever that is, and isn't bounded as a whole (below). A DSM error on `RangeExport` itself is that code's own error and flag (550 on a known camera is the no-recording reply above). Every failure once `RangeExport` returned a `dlid` (a DSM code, an HTTP error, a reply that isn't DSM's, no answer, a cut-off) ends the call as an error naming the cause, retryable exactly when its suggestion offers one more try without a fix first (below), saying nothing was saved of the camera's stretch (camera, start and end, and the export's ID on the NAS) and, before progress reached 100, that the NAS clears an unfinished export itself (the guide says so; not verified); a failed fetch claims nothing about clearing, since whether a finished export is cleared isn't captured. Each is logged at WARNING with the same names (QA r1 on #842); a saved file is logged at DEBUG, as `get_camera_image`'s, since INFO is for lifecycle events. A 105 on a progress read or the fetch is refused as `RangeExport`'s is (its own `permission_denied` text, without the stretch), and logged at WARNING with the export's names; the `Info GetInfo` that words every 105 refusal is cut off at 15 s, falling back to a plain 105 refusal (QA r2 on #842). An `OSError` raised by a re-login during the fetch is the login's failure, not a local write error. A DSM error after the start suggests one more try, not waiting for the NAS to answer. With a `recording_id`, the 45 s reply also suggests `camera_id` with `start` and `end`, which skips the lookup. A session that expires on a progress read or the fetch, with a re-login that then fails or is cut off, is reported as the login's failure (its DSM error's code, or `timeout` or `unavailable`), retryable as its suggestion says (below). Its suggestion is the login error's own advice (a 402's privilege, a 407's Auto Block, a proxy's check; for a 414, that a proxy refused a short request), then that a new call logs in and starts a new export (advice whose "Try again shortly" opening is dropped, below, comes after the new call and one more try instead); with no advice of its own, that a new call logs in and starts a new export and one more try is reasonable once the NAS answers (no answer), else once that's fixed (a DSM code with no advice, such as 412). A re-login cut off by the time limit, or one whose request raised an `OSError`, says "A new call logs in and starts a new export; one more try is reasonable."; `download_binary()` marks its re-login in `CallTrace` as `request()` does. `progress` below 0 says, the first time (a repeat: below), that a new call starts a new export, that one more try is reasonable, and that if that fails too the recording may be damaged. No suggestion after the start gives a bare "Try again" (#894): beside `retryable: false` it read as a retry signal (0.13.0rc3 live test). Each one that advised trying again now says what a new call does, then that one more try is reasonable; advice passed through from the client or a login error loses its "Try again (shortly); if it keeps happening," opening (or the keyring's "Try again shortly. If it keeps happening,"), keeping "If it keeps happening, …"; login advice that asks for a fix first ("Try again with a fresh code", "… unlocked and try again") is kept, and a reply that isn't DSM's while fetching the file gets that new-call sentence before the client's advice when the client's error is retryable (one that isn't, such as keys that collide once escaped or a compression this server can't check, keeps only its own advice, which says a retry won't help). `tests/modules/surveillance/dsm.py` `run_error` fails any module test whose `download_recording` error after the start ("Nothing was saved of") has a flag that doesn't match its suggestion (`OFFERS_RETRY`), and any whose error is marked not retryable and whose suggestion says "try again" bare (`BARE_TRY_AGAIN`: not "try again with a fresh code", not "keyring is unlocked and try again"); the keyring texts it relies on are `core/auth.py` constants (`KEYRING_RETRY_OPENING`, `KEYRING_HOST_ADVICE`, `KEYRING_NO_PASSWORD_ADVICE`) the tests build from. The 45 s deadline's reply says it counts from the call's start, the checks before the export included. A `RangeExport` sent without a usable answer is treated the same way, since an export may have started. **Retryable after the start** (maintainer, 2026-12-12, after the 0.13.0rc3 and rc4 live tests, where every tester read `retryable: false` beside "one more try is reasonable" as a contradiction): a reply is retryable exactly when its suggestion says one more try is reasonable, not followed by "once that's fixed" (`export.py` `_offers_retry`, applied in `_after_export`). That covers an export Surveillance Station reports failed; a request to start the export answered with an HTTP 5xx, a reply that isn't DSM's or no export ID, or with no answer (a DSM error on `RangeExport` keeps that code's own error and flag, above); a progress read or the fetch answered with a DSM error, an HTTP 5xx, a reply that isn't DSM's or no answer; an empty file; and a re-login that got no answer, was cut off or gave advice whose "Try again shortly" opening is dropped. **A repeated NAS failure:** the flag can't count tries, so the server remembers each export Surveillance Station reports failed, or whose file came back empty (pre-QA r4: an empty file every time is the same loop), by camera and stretch, for 10 minutes from its latest failure (`NAS_FAILED_MEMORY`, by `time.monotonic()`, which may not count time the machine sleeps, depending on the OS, so the reply says "recently", not a time; in memory per server process; a saved export covering a remembered stretch whole forgets it, not one that reached 100% and then failed to arrive). Another failure of the same camera, of a stretch overlapping a remembered one, within that time isn't retryable: overlap, not an exact match, since a recording still being written, given by ID, ends later on each call, and a stretch shifted by a second covers the same damage (pre-QA r2). Its advice names the narrowest remembered stretch it overlaps, the latest of those on a tie (pre-QA r5 and r6: so a longer stretch is steered around the damage, not around itself, and a retry of a short stretch isn't steered back inside it by a longer one that failed later) and says it already failed recently (not "on the NAS": it may have been an empty file), that the recording there is likely damaged (list_recordings and Surveillance Station show it), that another export overlapping it won't help, and that a stretch before or after it, not overlapping it, may still export; a repeat and a saved export that forgets a stretch are logged at DEBUG (0.13.0rc5 live test: the retry's reply still said `retryable: true`, and the tester noted a client following the flag could loop; maintainer, 2026-12-12). An empty file's first reply has its own advice (a new call exports the stretch again; one more try is reasonable; if that fails too, the recording may be damaged), and its repeat the same advice as above; the two count toward each other. Other failures don't count toward it, and a stretch that doesn't overlap, or another camera, is a first failure. **A repeated retry (#902):** any reply that offers one more try is remembered by camera and stretch too (`_retried`), for 10 minutes from the reply that offered it (a later failure doesn't extend it), and a failure of that camera, on an overlapping stretch, in that time isn't retryable, whatever failed: a DSM error code, no answer, a login, or the NAS's own failure. Its advice says one more try now will likely fail the same way, then the cause's own advice without the offer or an "if that fails too" (a login to store, a proxy to check: pre-QA r1), its "If it keeps happening, " (and the keyring's "or no password was ever stored, ") becoming "Now ", since it has (pre-QA r2), or, with none, to check the NAS. It doesn't say the recording is damaged: a DSM error or no answer isn't the NAS saying the export of that recording failed, so only the NAS's own failures go in the damage memory above. A saved export covering a remembered stretch whole forgets it here too. A `RemoteProtocolError` on a progress read or the fetch is worded as the connection dropping or the reply not being valid HTTP (h11 raises it for both), not as no answer (v26 live test). Overlap is strict: a stretch starting at a remembered one's end is a first failure; whether `RangeExport` includes its end second isn't captured, so following "after it" may share one second with it. Accepted: a saved export forgets only the remembered stretches it covers whole, so after A fails, B overlapping it fails, and A is saved, another failure of A still reads as a repeat, through B. Verified on seska (2026-12-12): the 15k stretch twice in one process, `true` then `false`. `download_recording` only reads: what a new call repeats is an export on the NAS, not a change to anything of the user's, so a lost answer is retryable as for any read (`docs/error-codes.md`, `timeout` note 6; #452's rule is for writes). A new call may leave the earlier export on the NAS until Surveillance Station clears it (inferred from the guide's §2.3.11.17 for an unfinished one; not verified, and whether a finished one is cleared isn't captured). An HTTP status with no DSM code keeps the client's verdict: a 5xx gets the new-call advice and is retryable; a 4xx (a proxy's refusal) gets the client's own advice (for a 414, that a proxy refused a short request) and isn't. Not retryable: the 45 s limit (the same stretch would wait again; the advice is a shorter one), a re-login whose error asks for a fix first (a 402's privilege, a 407's Auto Block, a keyring host mismatch, a code with no advice: "once that's fixed"), a 105, a `.zip` name already taken or a file that appeared while saving, a full or unwritable local disk, and a fetch reply the client marks not retryable. A `RangeExport` never sent (shared rules) started nothing: the cause's own code and flag apply.
4. At 100, `OnRangeExportDone` streams the file to `dest_folder` (through `download_binary()`, each read bounded as `get_camera_image`'s are, 30 s; the reply's `Content-Type` is `video/mpeg4`, with `Content-Disposition: attachment;` and no file name (live run, 2026-12-07: a 150,994,944-byte body, a whole multiple of 8 MiB again, trimmed to an MP4 of 148,341,559 bytes that ffmpeg decodes in full, 61.0 s); `download_binary()` refuses only `text/html` and JSON that isn't DSM's error envelope, so the type doesn't matter to it); the guide gives a minute after completion before the file is cleared (§2.3.11.19). Whether that clearing cuts off a fetch still running isn't captured (open item 11).
5. **The body is padded** (verified, 2026-12-07): every `OnRangeExportDone` body was a whole multiple of 8 MiB, and the MP4 itself (`ftyp`, `wide`, `mdat`, `moov`) ended earlier: 3,415,384 bytes of 8,388,608 for 60 s of the H.264 camera, 153,189,811 of 159,383,552 for 60 s of the MJPEG camera, the rest zero bytes except about 350–360 in the body's last 512 bytes (in all nine bodies saved; they read like values left in the NAS's memory, suspected). The trim drops them; a body saved as it came (below) keeps them. Players read the padded file (`ffprobe`: MP4, 60.4 s and 61.0 s), but the tool saves only the MP4. The rule: walk the top-level boxes from a leading `ftyp`, reading a 64-bit `largesize` where a box's size is 1 (an MJPEG export past about 4 GiB would need one, inferred), and stop at the first header whose type isn't four printable ASCII characters. The file is cut there only when `moov` came before it and what follows is the padding: the 8 bytes where the next header would be are zero (as after `moov` in all three exports walked, size and type alike), and so is every byte up to the body's last 512. Anything else is saved as it came, with a note, never cut (QA r1 on #842: a cut after `moov` in a file that puts `moov` first would drop the video): a box with a printable type whose size is below its header's length (8, or 16 with `largesize`), runs past the body's end or has its `largesize` cut short; data after the last box; no leading `ftyp`; no `moov`. A size of 0 with a printable type is a box running to the end of the file, as ISO/IEC 14496-12 has it, so nothing after it is trimmed (an `mdat` of size 0 after `moov` keeps its video; no capture has one). The file is walked and truncated through one descriptor, opened without following a link or blocking (where the OS has `O_NOFOLLOW` and `O_NONBLOCK`; on Windows the regular-file, link-count and size checks stand alone), and only while it's still the regular file the fetch wrote (one link, the size written: `download_binary()` writes the whole body first); otherwise the reply says the file at that path was changed by something else after it was saved and may not be the recording, and when the trim fails on this machine it's saved as it came, with a note. The residual: bytes in the body's last 512 after 8 zero bytes are read as the padding's, so an MP4 followed there by something else loses it.
6. The extension follows `fileExt` at progress 100 (it's empty below 100, verified): anything but `zip` (in any case, with or without a leading dot) is saved as `.mp4`, step 5's walk deciding the trim, and the existing-file check runs again then (up front it checks the `.mp4` name). `fileExt` `zip` (the guide's answer when the range mixes resolutions or codecs, §2.3.11.17) is saved as `.zip`, untrimmed; the reply says Surveillance Station reported one (not that the stretch does mix resolutions) and that it's an archive from the NAS whose contents to list before extracting anything (QA r2 on #842). Not captured (open item 11).

**Sizes** (administrator, 2026-12-07; the padded bodies of step 5):

| Camera | Stretch | File |
|---|---|---|
| H.264 (D-Link) | 60 s | 8 MiB |
| H.264 | 300 s | 24 MiB |
| H.264 | 900 s | 64 MiB |
| MJPEG (user-defined) | 60 s | 152 MiB |
| MJPEG | 300 s | 760 MiB |
| MJPEG | 900 s | 1,888 MiB |

Every export was ready within the 45 s wait, the longest MJPEG one too. The default cap, 300 s, keeps the larger camera's file under 1 GiB; how long that takes to fetch depends on the link to the NAS, so the cap is a setting, and a slower link wants a lower one (D3). The Spectator's 60 s exports of each camera gave the same sizes (verified). As with `get_camera_image`, nothing bounds the whole transfer, so a large file on a slow link can outlast claude.ai's 60 s wait for a tool call.

**Response shape** (the 60 s MJPEG export of 2026-12-07, trimmed, under the fixture's camera name; written with the module's `utc()`, `duration()`, `format_size()` and `shown_local_beside()`, since ` (` follows the path):

```
Saved camera 4 (Camera 2) from 2026-12-07 22:12:12 UTC to 2026-12-07 22:13:12 UTC (1m 0s asked for; the file holds what was recorded in that stretch), as
/home/user/Downloads/Camera 2-20261207T221212Z-20261207T221312Z.mp4 (146.1 MiB).
SAVED_FILE_NOTES
```

The file is named `<camera name>-<UTC start>-<UTC end>.mp4` (`.zip` for a zip answer, step 6), times written as `get_camera_image` writes them, with its camera-name fallback (`camera-<id>`) and its 255-byte rule. The reply ends with `SAVED_FILE_NOTES`, as `get_camera_image`'s does. Like `get_camera_image`, the handler isn't wrapped by `masked` (masking would rewrite the local path); the camera's name goes through `camera_label`, which masks it. A file already there is refused with `overwrite=true` as the way past it (`get_camera_image`'s "retry in a second" doesn't apply: the name holds the stretch's times, not the time of the call). Frames from inside a recording (D4, #840) aren't offered: the guide has no call that returns one (`Camera GetSnapshot` is live only, §2.3.4.5), so it would mean decoding video on this machine; deferred by the maintainer.

---

## WRITE Tier Tools (1 tool)

Phase 2's WRITE tool (#813), designed with `download_recording` and approved by the maintainer on 2026-12-07 (Awareness `decision-mcp-synology-812-813-design`). Written from read-only and PTZ captures on the real NAS (2026-12-06 and 2026-12-07, as the administrator and the Spectator; the maintainer approved each, and the camera was sent Home after every PTZ run) and from Synology's Surveillance Station Web API guide 3.11 (§2.3.9 PTZ). A `permission: read` config doesn't get it.

### 10. `move_camera`

Point a pan/tilt camera somewhere else: a step in a direction, its Home position, or a saved preset.

**Permission tier:** WRITE: moving a camera changes what it records and watches for everyone until someone moves it back (#813). Annotations: `readOnlyHint=false`, `destructiveHint=true` (the view before the move is lost: Home or a preset points the camera somewhere known, not back to it, and a move stopped partway leaves it between; the repo's rule, as Download Station's setters and Photos' writes are marked for a value they replace, and clients may auto-approve a tool that doesn't claim it), `idempotentHint=false` (each step moves again).

**DSM API:** `Camera List` v9 (to resolve the camera); `Camera GetCapabilityByCamId` v8 (`ptzPan`, `ptzTilt`, `ptzHome`, `ptzPresetNumber`; #815); `PTZ ListPreset` v6 (presets' `id`, `position`, `type`); `PTZ Move` **v3** (`cameraId`, `direction`); `PTZ Home` v5; `PTZ GoPreset` v5 (`cameraId`, `position`, `type`). **Transport:** GET, as captured. `Move`, `Home` and `GoPreset` aren't read names, so they take the client's write path: a fresh connection, never resent, which suits a call that isn't idempotent.

**Tool description (LLM-facing):**
> Point a pan/tilt (PTZ) camera somewhere else: move it a few steps in a direction, send it to
> its Home position, or to a saved preset (presets as get_camera shows them). The camera stays
> where it's left, recording that view, until it's moved again: when the user no longer needs
> that view, offer to send it Home. Its position can't be read, so it can't be put back exactly
> where it was.

**Parameters:**

| Name | Type | Default | Description |
|---|---|---|---|
| `camera_id` | int | (required) | The camera's ID, as list_cameras shows it. |
| `action` | str | (required) | `step`, `home` or `preset`. |
| `direction` | str | — | For `step`: `left`, `right`, `up` or `down`. |
| `steps` | int | — | For `step`: how many steps (1–10), one `Move` each; omitted means 1. Left without a default so that `steps` given with `home` or `preset` can be refused. A whole number or its digits: `true`, `2.0` and the like are refused before the call, since pydantic would read `true` as 1 and move the camera a step. |
| `preset_id` | int | — | For `preset`: a preset's ID, as get_camera shows it. |

**Versions** (D6): `Move` is pinned to **v3**, the newest version the guide gives `Move` (§2.3.9: the API table lists versions 1–3, while method rows go to 5, `Home` among them; `Move` has none past 3, and its `direction` is "3 and onward"). Sent at v5 it gets an HTTP error (502, as the run's console showed; the stored capture records only `DsmHttpError`) and the camera doesn't move, for every direction sent, a continuous start and stop, and a fixed camera too (verified, 2026-12-06). v4 moved the camera (three steps left and three down, snapshots before and after) and v3 moved it one step left as the Spectator (snapshots, 2026-12-07); v1 answered success (console only, as the 502: no snapshot, no stored record). `Home` is v5 ("5 and onward"; verified). `GoPreset` is v5 with `position` and `type` (the guide's form from v4, §2.3.9.4; `position=-1 type=1` went Home, verified); its `presetId` form is v1–3 only (at v5 it gets 400, verified), so a preset's `position` and `type` come from `ListPreset`'s row for the ID given. Moving to a normal preset (`type` 0) isn't captured: the real NAS's camera has only its Home preset (open item 11).

**Checks before anything moves:** the camera exists (`Camera List`, as every camera tool checks); for `step`, `GetCapabilityByCamId` reports `ptzPan` or `ptzTilt` (a camera without them gets HTTP 502 from `Move` v5 and 400 from `Home`, verified, so it's refused by name: "camera 4 can't pan or tilt"); a `left` or `right` step needs `ptzPan`, `up` or `down` needs `ptzTilt`; `preset_id` must be one of `ListPreset`'s rows: checked up front, since what `GoPreset` v5's `position` form answers for an unknown preset isn't captured (its `presetId` form gets 400 at v5 for any preset, the real one too). `home` and `preset` need a camera that has them: `GetCapabilityByCamId`'s `ptzHome` and `ptzPresetNumber` (a fixed camera answers `Home` with 400 and `ListPreset` with 400, verified). A capability that can't be read refuses the move (unlike `get_camera`, which asks anyway: this is a write): a DSM error is that error; an empty reply, or one missing a field the action needs (`ptzPan` and `ptzTilt` for a step, `ptzHome`, `ptzPresetNumber`), `unavailable`, never "can't". A preset row without a whole-number `position` and `type` is refused, since `GoPreset` v5 needs both. Every refusal or error before the first move ends "Nothing was moved.", a check's own DSM error included (its error is rebuilt with the sentence added); a check that gets no answer (a dropped or refused connection) is `unavailable` or `timeout`, retryable, and like the deadline's error advises one more try and then stopping (#1022). All of them come before any PTZ request: the PTZ API missing is refused first (`api_not_found`), and an argument problem before any request at all. An argument the action doesn't use (`direction` or `steps` with `home` or `preset`, `preset_id` with `step` or `home`) is refused, naming it, and so is one it needs and lacks (`step` without `direction`, `preset` without `preset_id`). Zoom isn't offered: the only PTZ camera captured has none (`Zoom` answers 400, verified), so it's untested. Diagonal directions (the guide's `dir_n`, with `ptzDirection` parts counterclockwise from right, §2.3.9.1; `dir_8` was up on a camera with 32, verified) aren't offered. Of the four axis directions, `left` and `down` (and `dir_8`, up on that camera, sent at v4) were checked by snapshot; only `left` was sent at v3, the pinned version (`left` and `down` at v4); `up` and `right` as plain steps weren't sent at a version that moves the camera, so they're inferred (open item 11).

**What a move does** (verified, 2026-12-06 and 07, camera 3, the D-Link):
- One `Move` without `moveType` is one step. The guide documents `moveType` only for continuous moves (§2.3.9.1). Steps are sent one after another, each after the last one's answer; the captures paused a few seconds between steps, so whether back-to-back steps queue or drop isn't captured, nor how long 10 take (open item 11). **Time limits** (requirements, under Design Conventions' Time limits): the tool ends within 55 s of its start, inside claude.ai's 60 s (a session's first call logs in and lists the APIs before that, each bounded by `connection.timeout`, as for every tool). The checks before the first step and the steps share one deadline, 40 s from the call's start: no step starts after it, and a check still unanswered at it is cut off, ending the call with nothing moved (an error, retryable). Each step is cut off at 15 s (`polling.STOP_WAIT`'s value), a re-login inside it with it, so the last one ends by 55 s. After a 105, the wording read (`Info GetInfo`) gets only what's left of those 55 s, at most 15 s, and isn't sent once none is (the plain 105 refusal then). Every cut-off is logged at WARNING with the camera and the step or check. Ending at the 40 s deadline with at least one step made and the rest not started is a success-shaped reply: how many steps were made, where that leaves the camera, and which weren't sent ("Moved camera 3 (Camera 1) 4 steps up of the 10 asked for: the call's 40 s ran out, so steps 5–10 weren't sent.", then the lines from "It stays pointed there"). The deadline passing before the first step, `Home` or `GoPreset` starts is the check-timeout error above (nothing moved, retryable). Every other ending short of all steps, and every failed `Home` or `GoPreset`, is an error saying how many steps were made and where that leaves the camera. `Home` and `GoPreset` are one request each, under the same 40 s start deadline and 15 s cut-off, and fail the same way (with no steps to count). By how the request failed:
  - **DSM answered with an error code:** that code's error; DSM reported step k failed, k-1 steps were made. A 105 is `permission_denied`, as every tool reports it (`refuse_permission`, its `Info GetInfo` bounded as Time limits says, then a plain 105 refusal), with what was done before it added (the steps made, or "Nothing was moved."). Any other DSM code keeps its own advice when nothing was moved (160: DSM's application privilege, #810), and so does a failed re-login's DSM error. What a profile without the lens right gets isn't captured (open item 11). That a failed step didn't move the camera is inferred: the only PTZ codes captured are 400s from a camera that can't move.
  - **Sent, then no usable answer** (the 15 s cut-off; an HTTP error status, as `Move` v5's 502 was; a reply that isn't DSM's; a connection dropped after sending): step k counts as sent but unconfirmed. The reply says k-1 steps were made and step k may or may not have moved the camera, never that it did; its code is the one the cause has elsewhere in the module (`timeout` for the cut-off, `unavailable` for an HTTP error, a reply that isn't DSM's or a dropped connection), never retryable.
  - **Never sent** (Time limits): step k didn't run.

  Retryable follows the rule of File Station's `failure_error`: only when nothing ran or may have (a failure at the first request that never reached the camera or that DSM refused) and the cause's own flag allows it. A DSM error at step k stops there and is that error, with k-1 steps made. The camera may still be moving when the call ends, so a retry right after one may meet it moving.
- `Home` went back close to, not exactly to, the starting view (both days). No call reads the camera's position (none in the guide; `AbsPtz` is a click on the picture, §2.3.9.10), so the tool can't restore the view from before a move (D7). Every reply after a move was sent says where the camera was left; a refusal before any move (unknown camera, no pan or tilt, unknown preset, unreadable capability) moves nothing and says so.
- A new view shows in `get_camera_image` once the camera has stopped moving; the captures waited a few seconds after a step and longer after Home. The reply says to wait a few seconds before taking an image.
- The Spectator account (`userPriv` 4, camera `privilege` 31: the guide's `privCamType` bits, §2.3.4.2–3, 0x04 lens among them, plus a 0x10 the guide doesn't list) moved the camera as the administrator did. A profile without the lens right, and an account with no profile, aren't captured (open item 11); a refusal is reported as DSM gives it (a 105 as above). An account with no profile sees no cameras, so the camera check refuses it before any move.
- Whether a move interrupts the recording in progress or triggers motion detection isn't captured (open item 11).

**Response shape:**

```
Moved camera 3 (Camera 1) 2 steps left. It stays pointed there, recording that view, until it's
moved again; its position can't be read. Give it a few seconds before get_camera_image. To send it
to its Home position: move_camera camera_id=3 action=home.
```

`home` and `preset` replies say where it was sent (`Sent camera 3 (Camera 1) to its Home position.`, `... to preset 4 (Preset 01).`, the fixture's name for the camera's Home preset), then the same lines from "It stays pointed there"; a `home` reply leaves out the line offering Home, and so does every reply for a camera without a Home position. An error once a move was sent or made, a 105 after a step included, suggests checking where the camera points with `get_camera_image` before moving it again, with the Home line. Each failure is logged at WARNING with the camera and the cause; a move that worked at DEBUG (INFO is for lifecycle events, CLAUDE.md's Logging).

---

## Held Tools

### `list_camera_alerts` (held)

Specified, not registered: held until an alert is captured (open item 4).

**Permission tier:** READ

**DSM API:** `Camera List` v9 (to resolve IDs); `Alert Enum` v1 (`camIdList`, `typeList`, `lock`)

**Tool description (LLM-facing):**
> List Surveillance Station's alert events (motion and analytics alerts such as a missing or foreign
> object, a covered camera, lost focus, loitering, a crossed virtual fence): camera, type, start and
> end time (UTC), and whether a recording goes with it.

**Parameters:**

| Name | Type | Default | Description |
|---|---|---|---|
| `camera_ids` | list[int] | all | Cameras to include, by ID from list_cameras. Omitted or empty: every camera. |
| `types` | list[str] | all | Alert types: `motion`, `missing_object`, `foreign_object`, `camera_occlusion`, `focus_lost`, `loitering`, `object_counting`, `virtual_fence` (the guide's `typeList` 1–8). Omitted or empty: every type. |

The real NAS has no alerts (`total: 0`, verified as administrator and Spectator), so the reply's item shape is the guide's only; the tool is **held until an alert is captured** (open item 4). The guide documents no time filter or paging for `Enum`.

---


## Remaining Open Items

1. **Scrubbing rules for the fixture: done.** `scripts/scrub_nas_capture.py` knows this module's identifiers: camera names (from `Camera List`'s `newName` and `id` and `ThirdParty.Camera List`'s `name` and `camId`; `Camera N`, numbered by each camera's lowest ID, wherever no letter or digit touches them in a value or a capture label's parameters: log text, recording folders and file names; never in a key or an API name; a camera named `Camera`, only digits, a capture role, `SYSTEM`, `DiskStation`, `Local host`, another fake's name or a word of one (`Preset 01`, `Preset`) or a word DSM writes into file names is refused), PTZ preset names (`Preset NN`), account names (log entries' `user_name`, a camera's login `userName`, a capture label's account: `userNN`; `SYSTEM` and the factory `admin` stay; an account named like another capture role (`user`, `spectator`, `noprofile`, `noapp`) is refused, as is a shared folder named like an account DSM writes), `camPath`, any password, token or license key field (none of the rules that go by a key's name, these and the preset, Home Mode and license ones, runs on a capture label's parameters: #458), the login and query-string credentials in any URL (`stream1`'s too), email addresses, license keys other than `default`, the host name in `Info GetInfo` and `SYNO.Core.Network` (with the serial, MAC and private IP addresses it already replaced), and Home Mode's location and network fields (`geo_lat`, `geo_lng`, `wifi_ssid`, and every value of `geo_mobiles`, nested ones and coordinates included; unset values stay unset). Its check also fails closed: in a Surveillance Station reply, a name-like field (a recording's `comment` included) holding any word, in any script, but a fake, one of DSM's own values or a word DSM writes into file names, or only a number of three digits or more (a JSON number of seven digits or more: a shorter one is an ID), is reported, so a field a newer version adds, or a real name beside a fake, stops the write; so does a camera name of four characters or more left inside a longer word (`GarageCam`), which the scrub doesn't replace, and a capture label's account that isn't a role (`admin`, `user`, or this module's personas `spectator`, `noprofile` and `noapp`). Its test covers each rule, with invented values. Public IP addresses and DDNS or QuickConnect names aren't replaced (none is in a capture so far; #805).
2. **Home Mode's location and network** (`geo_lat`, `geo_lng`, `geo_radius`, `geo_delay_time`, `wifi_ssid`; `geo_mobiles` per the guide): **decided (maintainer, 2026-12-02): shown**, by the show-everything rule. Still to capture: their shape with a location and SSID set (the real NAS has none).
3. **`Camera.Status`'s 8th field.** Undocumented; shown as `value 8: N (undocumented)` until known.
4. **Not captured yet:** `Camera GetCapabilityByCamId` for an account without a profile (#815: verified for the administrator and a regular user, its Spectator profile then inferred); a real alert (`list_camera_alerts` is held until one is), `Recording List` with two or more `cameraIds` (the comma-joined list is verified for `Camera GetInfo` and inferred here; `list_recordings` leaves out and counts a row for another camera, as the snapshot and log tools filter), `PTZ ListPatrol`, `GetSnapshot`'s `profileType` (every call sends one; only a request without it is captured), `Log List`'s `from`/`to` units, which recordings a `fromTime`/`toTime` window keeps (windows cutting across a recording), whether a Spectator's log omits entries (both accounts at the same moment), `Log List`'s `level`, `cameraIds` (with the guide's `filterCamera`, which may be needed for `cameraIds` to apply) and `keyword` filters and its `time2String` ("no" may return epochs, which would change the log-time design), `SnapShot List`'s filters and order with two or more snapshots, recordings' lock state, the units of `Camera List`'s `preRecordTime`, `postRecordTime`, `recordTime` and `recordingKeepSize` (a camera with the values changed), downloading a saved snapshot, and whether saved snapshots are per account. Each is a read that needs the right data on the NAS first (an alert, a patrol, a saved snapshot by the administrator).
5. **What triggered a recording.** `reason` and `cause` were 0 in every captured `Recording List` v5 row, with `mode` 5 and `trigger_label` `[1,0]` or `[257,0]` (both on finished recordings); none of them match the guide's reason list. A capture of a manual recording and a continuous one, compared with the motion ones, settles it.
6. **Downloading recordings.** `Recording Download` v6 (`id`, `mountId`, `offsetTimeMs`, `playTimeMs`) answers a 2-second request with `Content-Length: 8245090` and then closes the connection after 8,244,881 bytes, the same both times it was tried (verified); `download_binary()` refuses a short body, as it should. A full recording of the user-defined camera is ~232 MiB. Options to compare: the ThirdParty `Recording/Download` (a zip by camera and time range), `Recording RangeExport` (a task: `GetRangeExportProgress`, `OnRangeExportDone`), or accepting a body short of its announced length (rejected: it's how a cut transfer looks). Until one is verified, recordings can be listed but not downloaded. **Settled (2026-12-07, #812):** `RangeExport` works for both cameras and both accounts; `download_recording` (tool 9) uses it for every camera.
7. **More READ coverage later:** time-lapse (`TimeLapse`), I/O modules, action rules and their history, notification settings, camera groups (`Camera.Group Enum` answered empty, verified), and the ThirdParty license-plate and people/vehicle results. Each needs data on the NAS to capture.
8. **Other versions.** Only DSM 7.1.1 with Surveillance Station 9.3.0 is captured. Surveillance Station 9.x on DSM 7.2 and later is inferred to behave the same; 8.x isn't supported by phase 1 (`Camera` v9 is required).
9. **Connections:** core's read list (`core/client/calls.py` `_is_read`) matches lower-case `get`, `list` and `count`, so this module's CamelCase methods (`GetInfo`, `List`, `Load`) take the write path, each on a fresh connection, and aren't resent after a dropped connection (#222's rule); `get_camera` opens about five. Nothing is wrong, only slower; changing the read list is a core change.
10. **Payload:** measured. The 8 tools, the SURVEILLANCE STATION instructions section and `get_camera_image`'s line in LOCAL PATHS add 5,547 characters to a connection with every module enabled (`tests/core/test_server.py`'s budget), and `download_recording` 1,460 more (its description and parameters, its name in LOCAL PATHS, and SURVEILLANCE STATION's mention of recorded video), and `move_camera` 342 more (its description and five parameters; the instructions' own sections are unchanged, since its description says what it does). A `permission: read` connection (the default) doesn't get the tool, and its PERMISSIONS section names it instead (`- surveillance is read-only here. Withheld: move_camera. …`, about 150 characters; with the section's heading, 342 when it's the only line there); a connection without the module carries none of them, only the PERMISSIONS line naming it (`- The surveillance module (10 tools) is not enabled. …`, about 120 characters), as for Storage, or the whole PERMISSIONS section (about 320) when it's the only module not enabled.
11. **Phase 2, not captured yet** (#812, #813). Recordings: `RangeExport`'s zip answer (a range mixing resolutions or codecs) and its padding; a range crossing two recordings or a gap (the reply names the stretch asked for, not what the file holds, for this reason); two exports at once (the description asks for one call at a time; every export is named `mcp-export`); exports past 900 s; an export of a recording still running; whether stopping the progress reads really clears the export (the guide says so); whether the 1-minute clearing cuts off a fetch still running; the ~360 non-zero bytes in an export's padding; `RangeExport` as an account with no profile, as one without DSM's application privilege (#810), and as a Spectator profile without the download right. PTZ: `up`, `right` and `down` steps at v3 (only `left` was sent at v3); back-to-back steps and a 10-step call against the 40 s bound; `GoPreset` v5's answer for an unknown preset and a normal (`type` 0) preset; diagonal `dir_n` steps; zoom (no zoom camera); PTZ as a profile without the lens right, as an account with no profile and as one without the application privilege; whether a move interrupts a recording, triggers motion detection or stops a patrol. A 105 on a move (the profile's lens right is inferred).
