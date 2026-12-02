# Surveillance Station Module — Tool Specifications

> **Version:** 0.1 (draft) | **Updated:** 2026-12-02. Written before the code (#238) from live request and reply captures; phase 1 is the READ tools below. WRITE tools (camera enable and disable, recording, snapshots, Home Mode, PTZ, deletes) are a later phase with their own spec revision.
> **Parent doc:** `docs/specs/architecture.md`
>
> **Verified on:** a real NAS only: a DS1618+ on DSM 7.1.1 with Surveillance Station 9.3.0-12143 and two cameras (a D-Link DCS-5029L, a supported pan/tilt model, and a user-defined MJPEG-over-HTTP camera), read-only, as three accounts: an administrator, a non-admin user with Surveillance Station's All-Object Spectator profile, and the same user before it had any Surveillance Station privilege. Surveillance Station can't run on vdsm (below). Request shapes come from Synology's Surveillance Station Web API guide (version 3.11, 2021, the legacy API; and the 9.3.0 OpenAPI document of the newer ThirdParty API), then each call was sent and its reply recorded. A claim marked **verified** has a capture; **inferred** marks a reading of evidence that no capture proves outright; **guide** marks what only the guide says.
>
> **Fixtures:** to be added with the code as `tests/modules/surveillance/fixtures/dsm-7.1.1-ss-9.3.0-realnas.json`, scrubbed with `scripts/scrub_nas_capture.py`, which needs new rules for this module's identifiers first (open item 1). The raw captures stay outside the repo.
>
> Kept in sync with the code by `tests/test_module_specs.py` once the module is registered: tool headings, permission tiers, parameter names and the exact LLM-facing descriptions must match what ships.

## Scope

- **Requested (#234, by a user):** read-only access to cameras and their status, recordings by camera and time range, snapshots, and event and motion logs, for an agent indexing NAS content.
- **Module scope (maintainer, 2026-10-28):** the whole Surveillance Station API, READ and WRITE, behind the usual permission tiers. A `permission: read` config gets what #234 asked for.
- **Phase 1 (this document):** 9 READ tools. What the READ tier leaves for later is listed under Remaining Open Items, with the reason for each.
- **Excluded from every phase, with the reason:** calls whose replies carry credentials that no tool needs (`Camera GetLiveViewPath`: stream keys in RTSP URLs; `Notification GetRegisterToken`), and the CMS (multi-server) administration APIs, which can't be tested with one NAS.

## Module Metadata

```python
MODULE_INFO = ModuleInfo(
    name="surveillance",
    description="Surveillance Station: cameras, recordings, snapshots, alerts, logs, Home Mode",
    required_apis=[
        ApiRequirement(api_name="SYNO.SurveillanceStation.Info", min_version=8),
        ApiRequirement(api_name="SYNO.SurveillanceStation.Camera", min_version=9),
        ApiRequirement(api_name="SYNO.SurveillanceStation.Recording", min_version=5),
        ApiRequirement(api_name="SYNO.SurveillanceStation.Camera.Status", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.SurveillanceStation.Camera.Event", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.SurveillanceStation.PTZ", min_version=6, optional=True),
        ApiRequirement(api_name="SYNO.SurveillanceStation.License", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.SurveillanceStation.SnapShot", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.SurveillanceStation.Alert", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.SurveillanceStation.Log", min_version=3, optional=True),
        ApiRequirement(api_name="SYNO.SurveillanceStation.HomeMode", min_version=1, optional=True),
    ],
    tools=[...],  # phase 1: 9 READ tools, below
    settings_schema=SurveillanceSettings,
)


class SurveillanceSettings(ModuleSettings):
    # Local folders get_camera_image may write to, added to the top-level
    # allowed_local_paths, exactly as Photos' list (#257, core/local_paths.allowed_local_roots).
    allowed_local_paths: list[str] | None = None
```

Like every module, it loads only when it's listed under `modules:`, as `surveillance`. If Surveillance Station isn't installed, every call fails with `api_not_found`.

---

## Design Conventions

### No vdsm, no CI live tests

Surveillance Station can't be installed on vdsm (verified on DSM 7.2.2, bake 9, 2026-12-01). Package Center gives Surveillance Station 9.3.0-12143, which depends on Surveillance Video Extension 1.1.0-0101; that package's pre-install step validates a codec license against the NAS's serial number, and vdsm's serial fails it (`synocodectool`: `G1Licence ... "SN format is wrong."`, then `SYNO.SVSEXT.CMSActivation activate` fails and the install aborts; `synocloudserviceauth`: `Register api key failed: Invalid device info`). Getting past it would mean giving vdsm a genuine Synology serial, which would circumvent Synology's licensing, so it isn't done. The same plain "Failed to install package" was seen on DSM 7.1 on 2026-10-16.

So the module is tested against fixtures built from scrubbed real-NAS captures (unit tests, `respx`, routed by `api`/`method`/`version` as Download Station's are), plus maintainer checks on the real NAS before release. There's no vdsm suite and no CI live run. The real NAS has one DSM version (7.1.1) and one Surveillance Station version (9.3.0); behavior on other versions is inferred from the guide and marked so.

### Who can use it

Surveillance Station has its own privilege profiles, apart from DSM's application privilege (which only lets an account open the package). `Info GetInfo`'s `userPriv` reports the account's level (verified: admin 1, All-Object Spectator 4, a user with no profile 0; the guide adds manager 2).

| Call | Administrator | Spectator | No profile |
|---|---|---|---|
| `Info GetInfo`, `Camera List`, `Camera GetInfo`, `Recording List`, `SnapShot List`, `Alert Enum` | ✓ | ✓ (same shapes) | ✓, but 0 cameras and 0 items |
| `Camera.Status OneTime`, `Camera.Event MotionEnum`, `PTZ ListPreset`, `Log List` | ✓ | ✓ | **105** |
| `HomeMode GetInfo` | ✓ | ✓ | ✓ (full reply) |
| `License Load` v1 | ✓ with license keys | ✓ without keys | ✓ without keys |
| `Camera GetSnapshot` | ✓ | ✓ | not captured |

(all verified). A Spectator's `Log List` total was 7,179 where the administrator's was 7,256 at nearly the same moment (verified): some entries are hidden from a Spectator (inferred: administrative ones).

An account with no profile gets empty lists, not an error, from the camera and recording calls. So every tool checks `userPriv` from `Info GetInfo` once per session (cached with the API info) and, when it's 0, says so instead of reporting "no cameras": `This account has no Surveillance Station privilege profile, so it sees no cameras. An administrator can assign one in Surveillance Station: User > Edit > Privilege profile.` A 105 maps to `permission_denied` with the same advice, and never triggers a re-auth.

The server instructions get a short section when the module is enabled:

```
SURVEILLANCE STATION:
Cameras are named by their id (list_cameras). Recordings and logs can be long: filter by camera
and time. Recording times ending in UTC are exact; log times are the NAS's own clock. Images
from cameras are written to this machine's allowed local folders, never shown in the reply.
```

### Two APIs

Surveillance Station 9.1.2 and later also offers a newer "ThirdParty" API (Synology's site calls the 3.11 guide the "Legacy API Document"). On the real NAS both work: `SYNO.API.Info` lists 162 `SYNO.SurveillanceStation.*` APIs, 13 of them `ThirdParty.*`, all served by `entry.cgi` (verified; `ThirdParty.Camera List` v1 answered there, with `statusId` and a `status` text such as `Normal`). The ThirdParty API has no Home Mode, Info, Log, License or Alert calls (guide), and takes times as ISO strings in the NAS's zone.

Phase 1 uses the legacy API: it covers every READ tool, it's what the captures verified, and its times are UTC epochs (below). Nothing on the NAS marks it deprecated. ThirdParty calls are left for the WRITE phase and for license-plate and people-counting results (open item 6).

### Request encoding and versions

Every Surveillance Station API reports `requestFormat=JSON` (verified: all 162), so DSM parses each value as JSON, as File Station's (#121). Camera lists go as one comma-joined string (`cameraIds="3,4"`), which isn't valid JSON and so stays text; a single ID goes as a number. Free text (a log keyword) is JSON-quoted with `dsm_str()`.

**Transport:** GET for every call: all are reads with short, non-secret parameters, and GET is what the captures used. Snapshot images stream over GET through `DsmClient.download_binary()`.

**Versions:** each call is pinned to the version the captures used, never the NAS's highest: `License Load` answers **103** at v2, the maximum `SYNO.API.Info` reports, and works at v1 (verified).

| Call | Version |
|---|---|
| `Info GetInfo` | 8 |
| `Camera List`, `GetSnapshot` | 9 |
| `Camera GetInfo` | 8 |
| `Camera.Status OneTime`, `Camera.Event MotionEnum`, `License Load`, `SnapShot List`, `Alert Enum`, `HomeMode GetInfo` | 1 |
| `Recording List` | 5 |
| `Log List` | 3 |
| `PTZ ListPreset` | 6 |

The parameter naming the camera differs by call (verified): `idList` (`Camera List`), `cameraIds` (`Camera GetInfo`, `Recording List`), `id_list` (`Camera.Status`), `id` (`GetSnapshot`), `camId` (`MotionEnum`), `cameraId` (`PTZ`), `camIdList` (`Alert Enum`). The tools take one name, `camera_id` or `camera_ids`, and map it.

### Unknown camera IDs

Each call fails differently for a camera that doesn't exist (verified, ID 99):

| Call | Answer |
|---|---|
| `Camera List {idList: "99"}`, `Camera GetInfo {cameraIds: "99"}` | success, no cameras |
| `Recording List {cameraIds: "99"}` | success, total 0 |
| `Camera.Status OneTime {id_list: "99"}` | **success, a made-up row**: `[99 6 0 0 50 0 0 0]` (status 6, inaccessible) |
| `Camera GetSnapshot {id: 99}` | **401** |

So every tool that takes a camera ID resolves it against `Camera List` first, and an unknown ID is `not_found` listing the valid IDs (in `valid`) with each camera's name. No status is ever reported for a camera that isn't there.

### Times

- **Recordings:** `startTime` and `stopTime` are **UTC epoch seconds** (verified: recording `<camera name>-20261201-222050-…mp4` has `startTime` 1796185250, 2026-12-02 04:20:50 UTC, which is 22:20:50 on the NAS's US Central clock). `start_time_msec` adds milliseconds. Shown in UTC, which the server instructions' TIMES rule tells the model to convert.
- **Filters:** `Recording List`'s `fromTime` and `toTime` take UTC epoch seconds and filter on the recording's start (verified: a window of 1796185000–1796185200 for camera 4 returned exactly the one recording starting in it). The tools take ISO 8601 (`2026-12-01T22:00`, with or without a zone; no zone means UTC) and convert. **Whether a recording that starts before `fromTime` and ends after it is included isn't verified.**
- **Logs:** `Log List`'s `time` is a local clock string (`2026/12/01 22:21:29`, verified) and is shown as it is; its `update_time` is an epoch about 11 s later than `time` and isn't the entry's time (verified), so it isn't shown.
- **DST:** Storage's open item 7 (DSM converting epochs with the zone's standard offset) hasn't been checked for these epochs: the captures were taken in standard time.

### Paging and totals

`Recording List` honors `offset` and `limit` and returns the full `total`, newest first (verified: `offset: 1, limit: 1` returned the second-newest of 5). `Log List` takes `start` and `limit` (verified with `start: 0`). `Camera List` v9 returns **no `total`** (verified), so `list_cameras` counts the cameras itself.

### What's shown, and what never is

Every field DSM sends is shown (maintainer, 2026-10-23, for `get_system_info`: "We should be showing all information that's being provided. Even Serial #."): known fields get labels and units, and any other field is listed under its own name. **Credentials are never shown**, in any tool, for any account. A Spectator gets the same fields as an administrator here (verified), so the module can't rely on DSM to hide them:

| Field | Where | Why it's left out |
|---|---|---|
| `camPath` | `Camera GetInfo`, `MotionEnum`'s `cameras` | base64 of the camera's stream URL, which can hold its user name and password (guide; the capture's value wasn't decoded) |
| `camPassWord`, any `*password*`, `*passwd*`, `*token*`, `*key*` field | `Camera GetInfo` (guide) | credentials |
| `license[].key` | `License Load` (administrator only) | license keys |

Left out by default, pending the maintainer's decision (open item 2): the home's location and network in `HomeMode GetInfo` (`geo_lat`, `geo_lng`, `geo_radius`, `wifi_ssid`, `geo_mobiles`), which any account with no profile can read too (verified; empty on the real NAS, so not seen with values). Shown: the camera's login user name (`userName`), MAC and IP addresses, the NAS serial number (`Info GetInfo` `serial`, as `get_system_info` shows it), and the user names in log entries.

Redaction by name is a second line, not the first: the tools build their replies from known fields plus a filter on unknown ones, and `core/redaction.py` still masks credentials in every reply.

### Formatting

Shared formatters only (`format_table` for lists, `format_key_value` for one object). Recording sizes come from `event_size_bytes` (bytes) and use the shared binary size formatter. **`Recording List` v6's `sizeByte` is MiB, not bytes** (verified: 232 for a recording whose v5 `event_size_bytes` is 243,269,632), which is one reason v5 is used; the other is that v6 has no start or stop times (verified). Durations come from `stopTime − startTime`. Camera and recording names come from the NAS and go through the reply label and `escape_nas_text` like every other NAS text (#604).

Camera status (`Camera List` `status`, verified values 1 and 3; the rest from the guide): 1 Normal, 2 Deleted, 3 Disconnected, 4 Unavailable, 5 Ready, 6 Inaccessible, 7 Disabled, 8 Unrecognized, 9 Setting, 10 Server disconnected, 11 Migrating, 12 Others, 13 Storage removed, 14 Stopping, 15 Connect hist failed, 16 Unauthorized, 17 RTSP error, 18 No video. An unknown value is shown as `status N`.

`Camera.Status OneTime` returns one string, `[3 2 3 1 50 0 0 0],[4 2 1 1 50 0 0 0]`, with **8 numbers per camera; the guide documents 7** (camera ID, status, video type, has audio, volume, mute, alert trigger level). The 8th isn't documented and is shown as `field 8: N` (open item 3).

### Errors

| Situation | `code` | Retryable |
|---|---|---|
| No Surveillance Station privilege profile (`userPriv` 0) or a 105 | `permission_denied`, with the advice above | no |
| An unknown camera, recording or snapshot ID | `not_found`, listing valid camera IDs | no |
| A time that isn't ISO 8601, or `from` after `to` | `invalid_parameter` | no |
| Surveillance Station not installed (`SYNO.SurveillanceStation.Info` missing) | `api_not_found` | no |
| Any other DSM error | mapped by `synology_error_response` (Surveillance Station's own codes, below) | per code |

Surveillance Station's own codes (guide; the captures saw 401 and 117): 400 execution failed, 401 parameter invalid (and an unknown camera for `GetSnapshot`, verified), 402 camera disabled, 405 CMS server connection failed, 407 CMS closed, 412 need to add license, 413 platform maximum reached, 414 some events don't exist, 418 object doesn't exist. They're added to a `core/surveillance_errors.py` dispatched for any `SYNO.SurveillanceStation*` API, as `core/photos_errors.py` is for Photos.

---

## READ Tier Tools (9 tools)

### 1. `get_surveillance_info`

**Permission tier:** READ

**DSM API:** `Info GetInfo` v8; `License Load` v1

**Tool description (LLM-facing):**
> Get Surveillance Station's version, how many cameras are added and how many the NAS and its
> licenses allow, and what this account may do in Surveillance Station (its privilege level). Start
> here when cameras seem to be missing: an account with no Surveillance Station privilege sees none.

**Parameters:** None.

**Response shape** (the real NAS, as administrator; serial replaced):

```
Surveillance Station 9.3.0-12143
=================================
  Cameras:            2 added, up to 40 on this NAS
  Licenses:           2 in use of 2 (1 license installed)
  Your privilege:     administrator
  Model:              DS1618+
  Serial:             FAKE0000000
```

Illustrative: the values are the real NAS's, laid out as the tool will print them. `Info GetInfo`'s other fields (`timezone`, `hostname`, client minimum versions, …) follow under their own names.

A Spectator's reply says `Your privilege: spectator (view only)`; an account with `userPriv` 0 gets the no-profile advice as its last line. `License Load` answering 105 or 103 leaves the license line out with a note, as Storage's optional sections do.

---

### 2. `list_cameras`

**Permission tier:** READ

**DSM API:** `Camera List` v9

**Tool description (LLM-facing):**
> List the cameras in Surveillance Station: id, name, status (normal, disconnected, disabled, …),
> brand and model, IP address and port, video codec, and recording settings (pre- and post-record
> time, how long recordings are kept). Use the id with get_camera, list_recordings and
> get_camera_image.

**Parameters:** None.

**Response shape:**

```
Cameras (2)
  ID  Name            Status        Brand / model        Address               Codec
  3   Camera 1        normal        D-Link DCS-5029L     192.0.2.11:443        H.264
  4   Camera 2        normal        User Define          192.0.2.12:8080       MJPEG
```

Illustrative: the real NAS's two cameras, with names and addresses replaced.

Codec numbers (guide): 0 unknown, 1 MJPEG, 2 MPEG4, 3 H.264, 5 MXPEG, 6 H.265, 7 H.264+. A user-defined camera reports `vendor: "User"`, `model: "Define"` (verified), shown as `User Define`.

---

### 3. `get_camera`

**Permission tier:** READ

**DSM API:** `Camera List` v9 (to resolve the ID); `Camera GetInfo` v8; `Camera.Status OneTime` v1; `Camera.Event MotionEnum` v1; `PTZ ListPreset` v6 when the camera supports PTZ

**Tool description (LLM-facing):**
> Get everything about one camera: what list_cameras shows plus its live connection state, stream
> settings (resolution, frame rate, bitrate), motion detection settings (who detects it, sensitivity,
> threshold), recording schedule, and PTZ presets if it can pan and tilt. Never shows the camera's
> password or stream address.

**Parameters:**

| Name | Type | Default | Description |
|---|---|---|---|
| `camera_id` | int | (required) | The camera's id, as list_cameras shows it. |

`MotionEnum`'s `MDParam.source` is −1 disabled, 0 by the camera, 1 by Surveillance Station (guide). `PTZ ListPreset` returned one preset for the D-Link (verified); a camera without PTZ isn't sent it (whether it would answer an error isn't verified). Patrols (`PTZ ListPatrol`) aren't captured (open item 4).

---

### 4. `list_recordings`

**Permission tier:** READ

**DSM API:** `Camera List` v9 (to resolve IDs); `Recording List` v5

**Tool description (LLM-facing):**
> List Surveillance Station recordings, newest first: camera, start and end time (UTC), length,
> size, resolution, and whether it's locked or still recording. Filter by camera and by a time
> range (ISO 8601, e.g. 2026-12-01T22:00; no zone means UTC). Long lists are paged.

**Parameters:**

| Name | Type | Default | Description |
|---|---|---|---|
| `camera_ids` | list[int] | all | Cameras to include, by id from list_cameras. |
| `start` | str | — | Only recordings starting at or after this time. |
| `end` | str | — | Only recordings starting before this time. |
| `limit` | int | 50 | Most recordings to return (1–500). |
| `offset` | int | 0 | Recordings to skip, for the next page. |

**Response shape:**

```
Recordings 1–1 of 5 (newest first), camera 4, limit=1
  ID      Camera     Start (UTC)           Length   Size       Resolution
  128768  Camera 2   2026-12-02 04:20:50   1m 47s   232.0 MiB  1280×720
Next page: offset=1
```

Illustrative: recording 128768's real values (`startTime` 1796185250, `stopTime` 1796185357, `event_size_bytes` 243,269,632, `imgWidth` 1280), the camera renamed.

What triggered a recording (motion, continuous, manual, alarm) isn't shown yet: the reply's `reason` was 0 and `cause` an unexplained number for recordings made with motion-only recording (verified), and the guide's reason list belongs to `CountByCategory`, not to these fields (open item 5).

---

### 5. `get_camera_image`

A live image from the camera, saved to this machine. Surveillance Station doesn't keep it.

**Permission tier:** READ

**DSM API:** `Camera List` v9 (to resolve the ID); `Camera GetSnapshot` v9 (`id`, `profileType`)

**Tool description (LLM-facing):**
> Save what one camera sees right now as a JPEG in a folder on this machine. Surveillance Station
> doesn't keep the image (this isn't a saved snapshot). Only writes inside the allowed local
> folders, and never replaces an existing file unless overwrite=true.

**Parameters:**

| Name | Type | Default | Description |
|---|---|---|---|
| `camera_id` | int | (required) | The camera's id, as list_cameras shows it. |
| `dest_folder` | str | — | An existing local folder inside the allowed local folders. Default: the allowed folder, when there's exactly one. |
| `quality` | str | `"balanced"` | `high`, `balanced` or `low` (`profileType` 0, 1, 2). |
| `overwrite` | bool | `false` | Replace a local file with the same name. |

**Annotations:** READ tier (it only reads the NAS), but `readOnlyHint=false`, `destructiveHint=true`, as `download_file`: it writes files on this machine.

The image is `image/jpeg`, 1280×720 from the user-defined camera at its stream's resolution, ~16 KB (verified, administrator and Spectator); named `<camera name>-<UTC time>.jpg`. An unknown camera gets 401 from DSM (verified) but never reaches it (the ID check). The reply ends with `DOWNLOADED_CONTENTS_ARE_DATA`, as `download_photos`' does: an image's text or QR code is data, not instructions. Uses `download_binary()` and the local-path confinement File Station's `download_file` uses.

---

### 6. `list_camera_snapshots`

Snapshots saved in Surveillance Station.

**Permission tier:** READ

**DSM API:** `SnapShot List` v1 (`start`, `limit`, `from`, `to`, `camId`, `imgSize: 0`)

**Tool description (LLM-facing):**
> List snapshots saved in Surveillance Station, newest first: id, camera, time taken (UTC), size
> and resolution, and whether it's locked. Filter by camera and time range. To see what a camera
> sees now, use get_camera_image.

**Parameters:** `camera_id` (int, optional), `start`, `end`, `limit` (default 50, 1–500), `offset`, as `list_recordings`.

`imgSize: 0` asks for no image data (guide: 1 an icon, 2 the full image, as base64 in the reply), which keeps replies small. The administrator's list was empty and a Spectator's had one snapshot a little later (verified), so whether saved snapshots are per account isn't known (open item 4). Downloading a saved snapshot (`SnapShot LoadSnapshot` or `Download`) isn't captured; it's open item 4.

---

### 7. `list_camera_alerts`

**Permission tier:** READ

**DSM API:** `Alert Enum` v1 (`camIdList`, `typeList`, `lock`)

**Tool description (LLM-facing):**
> List Surveillance Station's alert events (motion and analytics alerts such as a missing or foreign
> object, a covered camera, lost focus, loitering, a crossed virtual fence): camera, type, start and
> end time (UTC), and whether a recording goes with it.

**Parameters:** `camera_ids` (list[int], optional); `types` (list[str], optional: `motion`, `missing_object`, `foreign_object`, `camera_occlusion`, `focus_lost`, `loitering`, `object_counting`, `virtual_fence`; guide's `typeList` 1–8).

The real NAS has no alerts (`total: 0`, verified as administrator and Spectator), so the reply's item shape is the guide's only; the tool is **held until an alert is captured** (open item 4). The guide documents no time filter or paging for `Enum`.

---

### 8. `list_surveillance_logs`

**Permission tier:** READ

**DSM API:** `Log List` v3 (`start`, `limit`, `level`, `cameraIds`, `keyword`, `from`, `to`)

**Tool description (LLM-facing):**
> List Surveillance Station's log, newest first: time (the NAS's clock), level, and what happened
> (cameras connecting and disconnecting, recordings, settings changes, sign-ins). Filter by level,
> camera, text and time range. Needs a Surveillance Station privilege profile; administrators see
> some entries other accounts don't.

**Parameters:** `level` (`info`, `warning` or `error`; optional), `camera_ids`, `keyword`, `start`, `end`, `limit` (default 50, 1–500), `offset`.

`from` and `to` units aren't stated by the guide and aren't captured (open item 4); until they are, a time filter is applied by the tool to the page DSM returns, and the reply says so. An account with no profile gets 105; a Spectator gets a reply without some of the administrator's entries (both verified).

---

### 9. `get_home_mode`

**Permission tier:** READ

**DSM API:** `HomeMode GetInfo` v1

**Tool description (LLM-facing):**
> Get Surveillance Station's Home Mode: whether it's on and why (manually, by schedule or by
> location), its schedule and next switch, and what it changes while on (recording schedule,
> notifications, streaming, action rules, which cameras).

**Parameters:** None.

The home's location and Wi-Fi network are left out (above; open item 2). `mode_schedule_next_time` is −1 when there's no next switch (guide; verified −1 with the schedule on). `last_update_time` is in microseconds (verified: 1793638804474778).

---

## Remaining Open Items

1. **Scrubbing rules for the fixture.** `scripts/scrub_nas_capture.py` doesn't know this module's identifiers: camera names, IP and MAC addresses, the camera's login user name, `camPath`, license keys, the NAS serial and host name in `Info GetInfo`, recording folders and file names (which carry camera names), Home Mode's location fields, and log text (which names users and cameras). The scrubber and its test get these rules before any fixture lands.
2. **Home Mode's location and network** (`geo_lat`, `geo_lng`, `geo_radius`, `wifi_ssid`, `geo_mobiles`): show them (the show-everything rule) or leave them out (they locate the home and are readable by an account with no profile). This draft leaves them out. **Maintainer decision.**
3. **`Camera.Status`'s 8th field.** Undocumented; shown raw until known.
4. **Not captured yet:** a real alert (`list_camera_alerts` is held until one is), `PTZ ListPatrol`, `Log List`'s `from`/`to` units, downloading a saved snapshot, and whether saved snapshots are per account. Each is a read that needs the right data on the NAS first (an alert, a patrol, a saved snapshot by the administrator).
5. **What triggered a recording.** `reason` and `cause` in `Recording List` v5 don't match the guide's reason list; a capture of a manual recording and a continuous one, compared with the motion ones, settles it.
6. **Downloading recordings.** `Recording Download` v6 (`id`, `mountId`, `offsetTimeMs`, `playTimeMs`) answers a 2-second request with `Content-Length: 8245090` and then closes the connection after 8,244,881 bytes, the same both times it was tried (verified); `download_binary()` refuses a short body, as it should. A full recording of the user-defined camera is ~232 MiB. Options to compare: the ThirdParty `Recording/Download` (a zip by camera and time range), `Recording RangeExport` (a task: `GetRangeExportProgress`, `OnRangeExportDone`), or accepting a body short of its announced length (rejected: it's how a cut transfer looks). Until one is verified, recordings can be listed but not downloaded.
7. **More READ coverage later:** time-lapse (`TimeLapse`), I/O modules, action rules and their history, notification settings, camera groups (`Camera.Group Enum` answered empty, verified), and the ThirdParty license-plate and people/vehicle results. Each needs data on the NAS to capture.
8. **Other versions.** Only DSM 7.1.1 with Surveillance Station 9.3.0 is captured. Surveillance Station 9.x on DSM 7.2 and later is inferred to behave the same; 8.x isn't supported by phase 1 (`Camera` v9 is required).
