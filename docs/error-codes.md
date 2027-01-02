# mcp-synology Error Codes

This is the reference for every `code` value mcp-synology can return in a
structured error envelope. It is linked from the `help_url` field of those
envelopes. Each section's heading matches the `code` value exactly, so you
can jump directly from any error to the section that explains it.

If you arrived here from an error envelope, scroll to the section matching the
error's `code` field. If you're browsing, the sections below are grouped by
category.

For behavior that looks wrong but returns no error, see
[troubleshooting.md](troubleshooting.md), organized by module.

> **Convention:** all section headings use the literal error code (e.g.
> `auth_failed`). The unit test in `tests/core/test_help_urls.py` enforces a
> 1:1 mapping between codes registered in `core/errors.HELP_URLS` and headings
> here, so renaming a section will fail CI.

---

_Authentication and access_

## auth_failed

**DSM rejected the credentials, requires 2FA, or the account is locked; or the keyring's
credentials are for another host or port, so they weren't sent.**

Common causes:

- The keyring entry is from an older version, with no host recorded, and this config can't
  say which host is meant (the message says so). `mcp-synology check` asks, or gives the steps; see
  [Credentials Are Tied to a Host](credentials.md#credentials-are-tied-to-a-host).
- The keyring entry was set up for another host or port (the message says so). `mcp-synology check`
  names the host and port. The error's suggestion says what to do; see
  [Credentials Are Tied to a Host](credentials.md#credentials-are-tied-to-a-host).
- Wrong username or password in the credential store.
- 2FA is enforced on the account but has not been bootstrapped via `mcp-synology setup`, with `--config <your config file>`
  if you have one.
- 2FA is set up, but DSM rejected the stored device token (the message says so),
  for example because the trusted device was removed in **Personal → Security →
  Sign-in Activity**.
- The account is disabled in DSM.
- The IP has been auto-blocked after too many failed attempts (DSM's 407, for every
  account from that address).
- The password has expired (408, 409) or must be changed (410). DSM says so only to
  the right password; a wrong one gets 400.

Fix:

1. Run `mcp-synology check -v --config <your config file>`. The verbose output exercises the full auth chain
   and reports which step fails (lookup → request → response).
2. If 2FA is required, or DSM rejected the stored device token, run
   `mcp-synology setup --config <your config file>` and complete the OTP exchange
   (on a host with no keyring, see
   [2FA with no keyring](credentials.md#2fa-with-no-keyring)). This stores a new device
   token in the keyring so subsequent runs do not need the OTP code. A `device_id`
   set in the environment or the config file overrides the keyring: remove it there
   first (the error's suggestion says where it comes from).
3. If the IP is auto-blocked, sign in to DSM from another address and clear the entry at
   **Control Panel → Security → Account → Auto Block → Allow / Block List**.
4. If the password has expired or must be changed, sign in to DSM in a browser to
   change it, and store the new one with `mcp-synology setup --config <your config file>`. With 408, DSM doesn't
   let the account do that: an administrator sets a new one, or allows a reset after
   expiry in **Control Panel → User & Group → Advanced → Password Settings**, and the
   account's user can then sign in to change it. The policy covers administrators too: if
   none can sign in, see "How to reset my Synology NAS" in Synology's Knowledge Center.
5. Verify the account has access to FileStation: **Control Panel → User & Group
   → [account] → Edit → Applications**. The account must be allowed to use
   File Station.

When DSM refuses the credentials, the server doesn't send them again: every later
tool call gets the same error, so a model's tool retries can't trip DSM's Auto Block.
(An expired or must-change password doesn't count toward it, but DSM's answer won't change on
its own.) `setup` and
`check` do send each attempt; `setup` says so.
The server tries again once the credentials change or it restarts. `mcp-synology
setup` stores new ones in the keyring, and the running server picks them up; a
value set in `SYNOLOGY_USERNAME`, `SYNOLOGY_PASSWORD` or `SYNOLOGY_DEVICE_ID`, or
in the config file's `auth:` section, overrides the keyring and must be changed
there (then restart the server). The error's suggestion names where the refused
credential comes from: the password for a wrong one (400), the device token for a
2FA refusal (403, 404, 406), an expired or must-change password (408, 409, 410); a
disabled account (401) needs an administrator. A blocked IP address (407) isn't
remembered, since clearing the block, or its expiry where DSM is set to expire
blocks, ends it. It arrives as [`dsm_error`](#dsm_error).

`auth_failed` is **not** retryable. mcp-synology will not auto-retry on this
code — fix the underlying credential or 2FA state before re-running.

One exception is marked retryable: **"No password found: the OS keyring gave none for this
connection's username."** A username is known (from the config, the environment or the keyring),
but the keyring returned no password, and reading the whole entry again half a second later
found none either (or failed). GNOME Keyring's Secret Service has been seen to answer a server's
first lookup empty, with the same lookup working seconds later (#674; the cause isn't known
yet), so trying again shortly may work. If it keeps happening, or no password was ever stored,
store it with `mcp-synology setup --config <your config file>`, or set `SYNOLOGY_PASSWORD`. With
no username anywhere, the error is the plain "No credentials found." and isn't retryable. When
the backend in use is macOS's, Windows' or KWallet's, whose keyrings answer empty only when
nothing is stored (a locked one raises an error instead), or keyring's null backend (keyring
turned off), there's no second read and the error is "No credentials found."

## permission_denied

**The account authenticated but DSM rejected the operation (DSM error 105, or File
Station's 407, "Operation not permitted").**

From File Station, this can also arrive inside a wrapper code (900, 1000, 1001,
1002, 1100 or 1200) whose reply named the cause: the message then holds two DSM
codes, `(DSM error 1100): … (DSM error 407)`, and the second, the cause, is
what this section covers (#752).

`search_files` and `get_dir_size` also refuse a folder up front, without asking DSM to
do anything (and `list_files` after List answers 408 for one), when `getinfo` (asked with `additional=["perm"]`) gives a 105 or 407 entry
for it or reports `acl.read: false`: a folder an ACL or POSIX mode denies, which DSM would otherwise answer with 600,
a lost search task or 0 B (#336, #703). At debug level the log shows that `getinfo` reply.

This is *not* a session issue. mcp-synology specifically does **not** re-authenticate
on code 105 or 407 — that would mask the real problem and risk lockout.

File Station answers 407 for a path this account may not use. On a real NAS (DSM 7.1.1)
a non-admin service account got it for `list_files /home`, where `list_shares` showed
`home` on volume `var` with 0 B free; why DSM refused that account its home isn't known.

Common causes:

- The DSM user is not in the `administrators` group, and the operation requires
  admin (e.g., `get_resource_usage`). `get_system_info` shows the fields every account
  gets and says which need an administrator; it fails with `permission_denied` only on
  a NAS with no `SYNO.DSM.Info` whose `SYNO.Core.System` refuses the account (DSM
  error 105, or 1006, its answer to a non-admin), or when `SYNO.DSM.Info` itself
  answers 105 (#974).
- The shared folder ACL excludes this user.
- The user has read-only access to a folder being written to.
- The user is restricted to certain shares and the request targets a different one.
- Download Station: the account has no Download Station application privilege,
  or the operation needs a Download Station manager/admin (`set_download_config`,
  and the weekly plan and limited-speed rates in `get_schedule` / `set_schedule`).
  For `set_download_config` mcp-synology refuses on its own, because DSM answers
  "success" to non-managers while ignoring the change.
- Storage: Storage Manager answers only a DSM administrator, so every storage tool
  refuses any other account (DSM's 105; `USB list` answers 404 instead on DSM 7.2.2 and
  later). Use an administrator connection for the `storage` module.
- Package Center: `search_packages`, and `list_packages` with `show="updates"`, read
  Synology's catalog, which DSM gives an administrator account only. So do all of its WRITE
  tools: DSM lets only an administrator change packages.
- Container Manager: DSM lets only administrators use it, so every container tool refuses any
  other account (DSM's 105).
- Surveillance Station: the account has no Surveillance Station application privilege
  (every call answers 105, and `get_home_mode` DSM's 160), no Surveillance Station
  privilege profile (its profiles are its own, apart from DSM's), or a profile that doesn't
  allow this camera or call. The error says which: the application privilege is granted in
  DSM's Control Panel, a profile in **Surveillance Station: User > Edit > Privilege
  profile**.
- Synology Photos (DSM codes 160, 801, 803): **160** means the account has no Synology
  Photos application privilege; **801** that Shared Space is off or the account has no
  access to it (DSM uses one code for both); **803** that the account has Shared Space
  access but no permission on that folder.

Fix:

1. Identify which DSM account mcp-synology is using: check your config file or
   run `mcp-synology check -v --config <your config file>`.
2. For shared-folder operations: **Control Panel → Shared Folder → [folder] →
   Edit → Permissions**. Confirm the account has the access level the tool needs
   (read-only is not enough for upload, copy, move, delete, rename, create_folder).
3. For system-level tools: add the account to `administrators` via **Control
   Panel → User & Group → [account] → Edit → User Groups**. If you cannot grant
   admin, those tools are not usable for this account — that is a deliberate
   DSM restriction, not an mcp-synology bug.
4. If you are using a dedicated service account (recommended): each share you
   want to access needs explicit permission for that account. Service accounts
   start with no access.
5. For Download Station: grant the application privilege via **Control Panel →
   Application Privileges → Download Station**. Manager-only operations
   additionally need an admin account.
6. For Surveillance Station: grant the application privilege via **Control Panel →
   Application Privileges → Surveillance Station**, then a privilege profile in
   Surveillance Station.
7. For Synology Photos: 160 is fixed in **Control Panel → Application Privileges →
   Synology Photos**; 801 in **Synology Photos → Settings → Shared Space** (enable it,
   then grant the account access); 803 by a Shared Space manager, who grants folder
   permissions in Synology Photos.

**Local paths (`upload_file`, `download_file`, `create_download`'s `torrent_file_path`, `get_camera_image`'s and `download_recording`'s `dest_folder`).**
The same code, with no DSM error number, means mcp-synology refused a local path outside
the allowed folders before contacting the NAS. The message lists them. Use a path inside
one of them, or list the folder in `allowed_local_paths`: at the top level of the config
for every module, or in the module's settings (`"/"` allows everything on macOS and
Linux). With no top-level list, the default is your Downloads folder, and a module's own
list replaces it (include `~/Downloads` if you still want it); with a top-level list, a
module's list adds to it. File Station's `default_download_dir` is always allowed. Paths are compared after resolving `~`,
`..` and symlinks, so a symlink that points outside is refused too.

## api_not_found

**DSM does not expose the API the tool needs.**

Common causes:

- DSM version is too old (mcp-synology requires DSM 7.0 or later).
- The DSM package providing the API is not installed (e.g., File Station).
- The API exists but the package is stopped.
- Storage: `SYNO.Storage.CGI.Storage` (Storage Manager) is missing, or `list_snapshots`
  is asked on a NAS without the **Snapshot Replication** package. A storage section whose
  API is missing doesn't fail its tool: it's listed under "Not shown" instead.
- Surveillance Station: the package isn't installed or isn't running (install it from
  Package Center). It can't run on a virtual DSM.
- The container tools: neither Container Manager nor DSM 7.1's Docker package is installed.

Fix:

1. Check the DSM version: **Control Panel → Info Center → General → DSM Version**.
2. Verify File Station is installed and running: **Package Center → Installed**.
   If missing, install it from **Package Center**.
3. Run `mcp-synology check -v --config <your config file>`. Debug logging dumps the cached API list returned
   by `SYNO.API.Info`, which shows exactly which APIs the NAS reports.
4. If the API should exist but is not listed, restart the relevant package via
   **Package Center → [package] → Action → Stop / Run**, or reboot the NAS.
5. After installing or starting a package, restart mcp-synology (in Claude Desktop, quit
   and reopen it): the server reads the NAS's API list once, when it first connects, so a
   package added later isn't seen until then.

## not_supported

**The NAS's version of the package doesn't have the action asked for.**

DSM answers code 103 ("method does not exist") when an API lacks a method, and some
features exist only in newer package versions. mcp-synology reports both as
`not_supported`, naming the version where it can, instead of a bare DSM code. For
features DSM silently ignores on older versions (Synology Photos 1.3.4 returns every
item for a favorites filter), mcp-synology refuses before calling DSM.

Examples: favorites and concepts need Synology Photos 1.9.1 or later (DSM 7.2).

Storage: DSM answers 121 when the NAS doesn't have a feature (deduplication on a
DS1618+, for example). In an optional section that's a "not available on this NAS" note,
not an error; only a required call (`load_info`, `Core.Share list`, the snapshot list)
fails with `not_supported`. `list_snapshots` also reports `not_supported` when Snapshot
Replication doesn't offer the version-2 snapshot list (version 1 lists no snapshots).

`set_snapshot_schedule` also reports `not_supported` when a package that takes the snapshots
(Snapshot Replication, SAN Manager) isn't installed or running: install or start it in
Package Center. One that's still starting after the NAS boots only takes waiting, and the
error is then retryable.

Surveillance Station: `move_camera` reports `not_supported` when the camera can't do what
was asked (no pan or tilt for a step, no pan for left or right, no tilt for up or down, no
Home position, no presets), as its PTZ capability says, before anything is sent to it.
Another camera, or another action, may work: `get_camera` shows what each camera can do.

Containers: `control_container` reports it for starting a paused container, which DSM can't resume
(a restart starts its program again from the beginning), or stopping one that Docker removes once it
stops (`--rm`), and it, `delete_container`, `edit_container` and `change_container_network` for a
container that belongs to a DSM package, which is looked after in Package Center. The tools that
change a project report it for a package's project.

Package Center: a WRITE tool reports `not_supported` for what Package Center itself wouldn't do
or needs a person for: stopping or uninstalling a package that belongs to DSM, a package that
needs its setup pages (MariaDB 10), a beta, or an update of a package Synology's catalog doesn't
have. The user can do the last three in Package Center.

The container tools report `not_supported` on DSM 7.1 for projects, for `contains` and `stream` in
`get_container_log`, for `update_container_image` and `delete_unused_images`, and for an image that
has no tag; `export_container_image` needs a tag on every version. `update_container_image` reports it
for a tag other than `latest`, and when DSM would drop or may not keep a setting of one of the image's
containers: the message says which.

File Station: `search_files` refuses a recycle bin, or a folder in one, as `not_supported`
before searching (#892): DSM's search doesn't search a bin (DSM 7.1.1 on a real NAS answers
600; DSM 7.1 to 7.4.1 on vdsm answer 0 results for a bin holding what was searched for).
`list_recycle_bin` with a pattern searches a share's bin, or your own home bin
(`share='home'`), subfolders included; an administrator browses another user's home bin
(`/homes/<user>/#recycle`) with `list_files`. Updating packages doesn't change this.

Fix:

1. Update the package (and DSM if the newer package needs it) in **Package Center**.
2. Otherwise, do it another way: the message says what this version lacks.

---

_Paths and files_

## not_found

**The path could not be resolved on the NAS, a local file in upload/download
does not exist, or a Download Station task ID matched no task.**

From File Station, this can also arrive inside a wrapper code (900, 1000, 1001,
1002, 1100 or 1200) whose reply named the cause: the message then holds two DSM
codes, `(DSM error 1100): … (DSM error 408)`, and the second, the cause, is
what this section covers (#752).

Common causes:

- Typo in the share name. Case doesn't matter to the File Station tools: they send a share name as `list_shares` lists it (`/Home` goes to DSM as `/home`). Only if DSM won't list shares does the name go as given, and then the user home service takes only `/home` in lowercase.
- Share name omitted: paths must start with a real share, e.g. `/volume1` is wrong, `/photos` is right.
- A stray space or other whitespace in the path: paths are taken exactly, so `/video/Movies ` names an item called `Movies ` (#488). The message quotes such a path (`'/video/Movies '`), so the whitespace shows.
- A path under a file (`/video/a.jpg/child`): every File Station tool names the file in the way as `not_found`, or as a note where `get_file_info` found other paths (`… doesn't exist on the NAS: /video/a.jpg is a file.`; `/video/a.jpg/child: doesn't exist (DSM error 401): /video/a.jpg is a file` in a list of paths, as `get_file_info`, `delete_files` and a copy's or move's sources give; `… can't be created: /video/a.jpg is a file.` in `create_folder`; #702), where DSM gives 401, 404, 1002, 1100, 1200 or an empty folder of 0 B, and `search_files` on a missing folder says so before any search starts (#517).
- The user lacks list permission on a parent directory, so DSM reports "not
  found" rather than "denied" — DSM does this deliberately to avoid leaking
  directory existence.
- For local-side errors: the local file (upload) or destination folder
  (download) does not exist or is given as a relative path that resolves
  somewhere unexpected.
- A path copied from a reply that showed a name escaped (`report\nmore`, `invoice\u202efdp.exe`): the item's name holds the character itself, so the name as shown matches nothing, and listing again shows the same escape. The suggestion says so, and that the item must be renamed in DSM's File Station before the tools can act on it; for a missing `dest_folder` it replaces the advice to create the folder, which would make a look-alike with a literal backslash, and `upload_file` or `create_folder` refuses (`invalid_parameter`) to create a missing parent folder named that way (#606). `get_file_info` with some paths found gives the advice once after its lines for the missing paths.
- `list_files` on a path DSM answers 408 for: "… doesn't exist on the NAS." A file gets `invalid_parameter` instead (below), and a folder that `getinfo` sees gets `filestation_error` (below).
- For Download Station tasks: the task ID doesn't exist, or the task belongs to
  another user. DSM answers both the same way, and an account that isn't a
  Download Station manager sees only its own tasks.
- For storage tools: a disk, volume or shared folder that isn't on the NAS. The error's
  `valid` field lists the ones that are (`get_disk` takes `sda`, `/dev/sda` or `Drive 1`;
  `get_volume` takes `/volume1` or `volume_1`; `list_snapshots` takes a shared folder's
  name, in any case).
- For Package Center's `get_package`: no installed package and none in Synology's catalog
  has that ID or name; `valid` lists close ones. An account that isn't an administrator sees
  only some of the installed packages and no catalog. When the message says the catalog
  wasn't searched, the package may exist: fix the reason it gives first. `control_package`,
  `update_package` and `uninstall_package` look at the installed packages only.
- For container tools: no container, image, project or network on the NAS has that name; `valid`
  lists the ones there are. `create_container` also gives it for a folder DSM doesn't find,
  `create_container_project` and `export_container_image` too, and `pull_container_image` when the registry says there's no such
  image or tag, or that it needs a login. `import_container_image` gives it for a file that isn't
  there or holds no image, which DSM doesn't tell apart.
- For Surveillance Station tools: a camera ID this account doesn't see in
  `list_cameras` (checked before any call: Surveillance Station would answer an
  unknown camera with an empty list or an invented row; `valid` lists the IDs), or
  Surveillance Station's 414 (some events don't exist) or 418 (the object doesn't exist).
  `download_recording` also gives it for a recording ID `list_recordings` doesn't show
  (it may have been deleted), a recording whose camera Surveillance Station no longer
  lists, and a stretch of a known camera with nothing recorded (Surveillance Station's
  550: `list_recordings` shows what's recorded).

Fix:

1. Call `list_shares` to see the share names. The File Station tools send a
   share name as `list_shares` lists it, in any case you give (`/BACKUPS` goes
   to DSM as `/Backups`, `/Home` as `/home`). If DSM won't list shares, the
   name goes as given: use `/home` in lowercase, since DSM takes the user home
   service only that way.
2. Call `list_files` on the parent directory to confirm the target exists with
   the expected name and case.
3. For uncertain locations, call `search_files` with a substring of the name.
4. If the share lists fine but a subdirectory says "not found", check
   `permission_denied` — the user may lack list permission on the parent.
5. For local paths in upload/download: always pass absolute paths. Relative
   paths resolve against the mcp-synology process working directory, which is
   not the same as your shell's working directory when launched by Claude
   Desktop or another MCP client.
6. For Download Station task IDs: call `list_downloads` to see the IDs this
   account can act on.

## already_exists

**A file with the target name already exists at the destination.**

From File Station, this can also arrive inside a wrapper code (900, 1000, 1001,
1002, 1100 or 1200) whose reply named the cause: the message then holds two DSM
codes, `(DSM error 1100): … (DSM error 414)`, and the second, the cause, is
what this section covers (#752).

This fires for upload, download, rename, create_folder, copy, and move when the
destination is occupied and the caller did not opt in to overwriting (or, for
`create_folder`, asked for a new folder with `force_parent=false`, or a file is
already there).

`create_container_project` gives it when the name or the folder already has a project, or when the
folder has a compose file and `compose` was given too: leave `compose` out to use that file, or set
`replace_file` once the user agrees to lose it.

Fix:

- For `upload_file`, `download_file`, copy, and move: pass `overwrite=true` to
  replace the existing file. Only do this if you actually want the existing
  data gone — overwrite is **not** transactional, so a failure mid-write can
  leave the destination in a corrupted state.
- For `download_file`, when the refusal says the file there may be another NAS
  file's copy: a NAS name holding `$`, a backtick, a quote, `%`, `!` or a
  leading `-` is saved with `_` in its place, so `a$b.txt` and `a_b.txt` both
  save as `a_b.txt`. Pass `filename` to save under another name; use
  `overwrite=true` only if the file there is this file's earlier download.
- For `rename`: choose a different target name, or `delete_files` the existing
  target first.
- For `create_folder`: if it's a folder, it already exists: leave it out of
  the call (`list_files` shows which it is); a file at that path can't become
  a folder, so pick another name.
- If you need atomicity: write to a temporary name and rename on success
  rather than relying on `overwrite=true`.

## invalid_parameter

**The input contains a value mcp-synology or DSM rejects before sending the
operation.**

From File Station, this can also arrive inside a wrapper code (900, 1000, 1001,
1002, 1100 or 1200) whose reply named the cause: the message then holds two DSM
codes, `(DSM error 1100): … (DSM error 418)`, and the second, the cause, is
what this section covers (#752).

Common causes:

- A filename contains a forbidden character: `/ \ : * ? " < > |`.
- `list_image_tags` was given a name that starts with a registry's address. For Docker Hub, leave
  out `docker.io/`: `library/hello-world`. DSM lists tags only from the registry chosen in
  Container Manager.
- `list_files` was given a file, not a folder: "… is a file, not a folder". Use `get_file_info` for a file, or list its parent folder.
- `search_files` was given a file as its folder: "… is a file, not a folder". Search the folder that holds it, or use `get_file_info` for the file itself (#517).
- The `new_name` argument to `rename`, or `upload_file`'s `filename`, contains `/`
  or a NUL, is blank, or is `.` or `..` (padded with any whitespace too); the message says which
  (path separators are not allowed in a name — use copy/move to relocate a file).
  With no `filename` (or an empty one), the local file's own name is checked the same way
  and reported as `local_path`.
- A bad configured `default_upload_dir` (a `.` or `..` part here, an unknown share
  under `not_found`) is named as `param: default_upload_dir`: fix the setting or pass
  `dest_folder`.
- A path is empty, all whitespace, or has no share component.
- A File Station path, a `restore_from_recycle_bin` item, or a Download Station
  destination has a `.` or `..` part (`/video/../photo`, `video/./x`).
- `create_download` was given a URI on the NAS itself or its local network: "Create download
  refused: URI 2 of 3 names a loopback address (the NAS itself). … isn't sent." (a private or
  link-local address, a local name, the NAS's own host, also in a magnet tracker or a wrapped
  `thunder://` link; #648). If the user means to download from their own network, turn on
  `allow_local_addresses` in the downloadstation module's settings. A URI it can't read
  (no host, a wrapped link that doesn't decode, a control character) is refused as one that
  "can't be checked": fix the link.
- `copy_files`, `move_files` or `restore_from_recycle_bin` with `overwrite=true` where two
  sources would land at one destination with the same name, or names that match ignoring case, or
  one would land in a folder holding another: one could replace the other (for folders, items of
  the same name inside them), and a replaced file may not be in the recycle bin. Use different
  destinations or rename one first. To merge two folders without replacing anything, use
  `overwrite=false`: items whose name is already there are skipped and listed. Separate calls with
  `overwrite=true` don't avoid this: a call is refused too while this user's running task is
  landing the same name there (naming its handle, or saying that another call through this server is landing there). Parallel calls through one server process
  take turns, and the second finds what the first started even if it has already finished, and
  what the first has yet to start (a later source, a restore's later items). A call with
  `overwrite=false` is refused too beside one with `overwrite=true`, which could replace what
  it lands.
  That check isn't a guarantee: what a finished call put there can't be known, another
  account's task isn't listed, a start at the same moment from a second server process can get
  through, and a failed task list leaves out DSM's tasks, though parallel calls through this
  server are still checked (logged as
  a warning). `overwrite=false` is the safe route: it never replaces.
- `delete_files`, `move_files` (a source) or `rename` on a path that is, holds or is inside
  where this user's running copy, move or restore is still landing (its destination folder joined
  with a source's name; #861): acting on it now would act on what the task is writing. The refusal
  names the task's handle, or says that another call through this server is landing there. Check
  on the task with `file_task`, and run the call again once it has finished, or has stopped
  (`file_task` with `action="stop"`, if the user wants it canceled). Another account's tasks
  aren't listed, so they aren't checked, and a failed task list leaves out DSM's tasks (logged as
  a warning).
- `delete_files`, `move_files` (a source), `restore_from_recycle_bin` (an item) or `rename` on a
  path that is, holds or is inside a source of this user's running move or restore (#658): the
  task is still taking it away, and acting on it now could lose what hasn't moved yet. The refusal names the task's handle (or says
  that another call through this server is moving it), with the same advice as above. A running
  copy's source isn't refused: a copy only reads it. Moving a source again while DSM lists its
  move running, spelled exactly as before, hands back the running task instead.
- `delete_files` on a whole shared folder (`/video`): a shared folder isn't deleted or
  emptied this way (#451; emptying one with the user's confirmation is #484). Delete a
  shared folder's items by path, or the shared folder itself in DSM's Control Panel.
- Any File Station path with a NUL (#510: DSM cuts a path at a NUL, so the request would
  act on another item) or an empty part (`/video//x`): write the path out in full.
- Any tool argument with a control character other than a tab, a line or paragraph separator,
  a bidi control or a tag character (#604): replies show those escaped, so
  a name that holds one can't be used. Rename the item in DSM, or pass its ID where the tool
  takes one (Photos, Download Station), or give a new name plainly; for a local path, retype it
  (a path copied from Windows may begin with an invisible mark).
  A Photos `description` and Download Station's `uri` list may hold line breaks.
- A name a tool would create (`rename`'s `new_name`, `upload_file`'s `filename` or the
  local file's name, `create_folder`'s new folder) starts or ends with whitespace (#488:
  DSM keeps it exactly, making `report.pdf ` a different file), has a control character
  other than a tab, a direction-changing character or a line or paragraph separator, no visible
  character, an invisible character where Unicode doesn't use one (a zero-width space, a
  soft hyphen or a BOM anywhere, `report.pdf` followed by a variation selector), a
  combining mark at its start or the same one (or run of them) twice in a row, more than 4 variation
  selectors that pick a character's variant (VS1–VS7 and the ideographic ones; emoji and
  Mongolian ones don't count), is longer than 255 bytes in UTF-8, has a character that isn't valid Unicode text (a
  local file name that isn't UTF-8), or is `#recycle` directly in a shared folder or a user's home folder
  (#510); or a copy, move or restore would put a folder named `#recycle` there; or an
  upload or `create_folder` would create a missing parent folder under such a name. Give
  a plain name. An upload or `create_folder` also won't create a missing parent folder whose
  name holds an escape as replies write one (`folder\u202efdp`, or a real `C:\new`, which
  reads the same): it's most likely copied from a listing, and would make a look-alike. If
  the name really holds that backslash, create that folder on its own with `create_folder`
  first (#606). Paths themselves are taken exactly, so an existing item named with such
  whitespace is still reached by its exact path.
- `create_folder` given a shared folder itself (`/video`) (#510): give the full path of a
  folder inside a shared folder.
- `move_files` with a whole shared folder as a source, or `rename` of one (#479): DSM
  takes it out of its shared folders. Move its items by path, copy it with `copy_files`,
  or move or rename it in DSM's Control Panel.
- `delete_files`, `move_files` or `rename` on a whole recycle bin: a share's
  `/<share>/#recycle`, or a user's home bin (`/home/#recycle`, or `/homes/<user>/#recycle`
  as an administrator sees it) (#479). Work with the bin's items by their own paths, or
  restore them with `restore_from_recycle_bin`.
- `delete_files`, `move_files` or `rename` on a user's whole home folder
  (`/homes/<user>`) (#510): doing that through File Station breaks the user's home.
  Work with its items by path, or manage the user's home in DSM's Control Panel.
- A `restore_from_recycle_bin` item that names the whole bin (`""`, `"/"`, `#recycle`)
  (#479): give each item as `list_recycle_bin` shows it.
- A `dest_folder` of `copy_files`, `move_files`, `upload_file` or `restore_from_recycle_bin`
  inside a recycle bin, or a bin itself (`/video/#recycle`, `/homes/<user>/#recycle`), and a
  `create_folder` path inside one (#870): what lands there sits in the bin, not where it was
  meant to go, and can go when the bin is emptied. Give a folder outside the bin.
- A Download Station `destination` or `default_destination` inside a recycle bin, or a bin
  itself (`video/#recycle`, `home/#recycle`), and a `create_download` with no `destination`
  when the stored default destination is in one (#880). Give a folder outside the bin, or
  set another default with `set_download_config`.
- A restore that would put an item back inside a recycle bin while saying "Restored"
  (#515): with no `dest_folder`, an item whose original folder is itself in a bin
  (`#recycle/#recycle/x`). Give a `dest_folder` outside the bin.
- `upload_file` or `download_file` was called without `dest_folder`, and no
  default is configured (`default_upload_dir` or `default_download_dir` in the
  `filestation` module settings). The error's `param` is `dest_folder`.
- The request was too large for DSM to accept (HTTP 414 "Request-URI Too Large").
  Long magnet links and multi-URI lists are sent in the request body to avoid
  this; if it still happens, split the request. A login refused that way,
  the API list read before it, and some of `file_task`'s and `photo_task`'s requests are
  [`unavailable`](#unavailable) instead: their URLs are always short (#929).
- A Download Station task ID that is empty or holds a comma or whitespace (#872). DSM reads
  a comma as separating IDs, so `dbid_1,dbid_2` would act on two tasks. Give each ID as its
  own list item, exactly as `list_downloads` shows it.
- A Download Station `schedule_plan` is not exactly 168 characters of `0`, `1`
  and `2`. DSM stores whatever it is given, so mcp-synology validates it first.
- DSM error 120: a JSON-format DSM API (e.g. `SYNO.DownloadStation2.*`) rejected
  a parameter's type.
- `pause_download` with DSM error 101: none of the tasks could be paused. DSM
  gives the same answer for a missing ID, another user's task, and the
  caller's own task that is finished or already paused. Check each task's
  status with `list_downloads`.
- `file_task` was given something that isn't a task handle (param `handle`).
  A handle is `delete:`, `copy:`, `move:` or `restore:` followed by DSM's task
  ID, e.g. `delete:FileStation_179219158016597225`. It's checked before any
  DSM call, so a malformed handle never reaches the NAS.
- `file_task` with `action="stop"` and no handle (or an empty one). Stopping
  needs a handle; nothing is listed or stopped.
- Surveillance Station tools: a time it can't read (ISO 8601 for recordings and
  snapshots, before 1970 or after 9999 refused; the NAS's clock, no zone, for logs),
  start after end, a camera ID that isn't a whole number, or Surveillance Station's
  401 (it rejected a parameter). `download_recording` also refuses a stretch longer
  than `max_recording_seconds` (the suggestion gives one that fits), a start or end
  outside the recording given by ID, and an ID older than the newest 2,000 recordings,
  which is as far back as it looks (pass `camera_id` with `start` and `end` instead).

Fix:

- Strip or substitute the forbidden character set above. DSM enforces the
  strict union of Windows and POSIX filename rules — even if your client OS
  allows a character, DSM may not.
- For `rename`: pass only the new base name, not a path. To move a file across
  directories, use the copy or move tool.
- For paths: ensure the first component is a real share name from `list_shares`,
  and write the path out in full from the shared folder, with no `.` or `..` parts.
- For a missing destination: pass `dest_folder` (a NAS folder for
  `upload_file`; for `download_file`, a local folder in
  `allowed_local_paths`), or set the matching default in the `filestation`
  module settings.
- For `file_task`: pass the handle exactly as the delete, copy, move or
  restore reply gave it (surrounding backticks or quotes are fine), or call
  `file_task` without a handle to list the running operations and their
  handles.

## filesystem_error

**A local file couldn't be read or written, or its size changed during its upload.**

This is *not* a DSM error: the problem is on the machine running mcp-synology.

Common causes:

- Local file lacks read permission (upload) or destination folder lacks write
  permission (download).
- The destination folder does not exist.
- The local disk is read-only or the inode is locked.
- The path contains characters the local filesystem rejects.
- The local file grew or shrank while it was being uploaded ("the local file
  didn't match the size it had when the upload started"), or, rarely, its folder
  reports sizes wrongly. The upload was stopped before its end, and this one is
  retryable.

Fix:

1. For a file that didn't match its size: wait until nothing is writing to it (a copy or
   a save has finished, say), or upload a copy of it.
2. Check local permissions: `ls -la <path>`. The relevant user is whoever
   launched the mcp-synology process — for Claude Desktop, that is the user
   running Claude Desktop, which is **not** necessarily root or a privileged user.
3. For downloads: ensure the destination folder exists and is writable. Use
   absolute paths.
4. When the message includes the operating system's reason (permission denied, no
   such file, read-only file system), read it for the precise cause before guessing.

---

_Storage and resources_

## disk_full

**No space available on the destination volume, or the user's quota is exhausted.**

From File Station, this can also arrive inside a wrapper code (900, 1000, 1001,
1002, 1100 or 1200) whose reply named the cause: the message then holds two DSM
codes, `(DSM error 1100): … (DSM error 416)`, and the second, the cause, is
what this section covers (#752).

Maps to DSM error 416 (volume full) and 415 (quota exceeded). For
`download_file`, this also covers local ENOSPC. `export_container_image` gives it for
Container Manager's error 3320, before it writes anything: the message has the size needed.

A copy or move that runs out of space part-way leaves what it already wrote at the
destination, and DSM doesn't report how much: a copy stopped by a 20 GB quota left
18 GiB there while DSM's task status said nothing had been processed (DSM 7.1.1). So
the error names the destination ("Part of it may already be in …"); check it before
trying again, and delete the partial copy if you don't want it.

Fix:

1. Check NAS storage: **Storage Manager → Storage** in DSM. Free space, expand
   the volume, or move data off it.
2. Check user quota: **Control Panel → User & Group → [account] → Edit →
   Quota**. Quotas can fill long before the underlying volume does, and the
   error looks the same.
3. For local downloads: `df -h` on the destination filesystem.
4. `disk_full` is marked `retryable=false`: the same call fails again until space is
   freed (#490). After freeing space, the operation can be run again, but first delete
   what a failed copy or move left at the destination, or retry with `overwrite=true`:
   with `overwrite=false` the retry skips files already there, a half-written one
   included.

## timeout

**A long-running DSM background task did not complete within the timeout window,
an HTTP request to DSM timed out, or the NAS couldn't be reached in time.**

Affects search and `get_dir_size`, which run as asynchronous DSM tasks that
mcp-synology polls and stops at their time limit, and a status or stop request
for a `file_task` or `photo_task` that DSM doesn't answer.
`create_download` can also time out on the HTTP request itself; DSM may still
have created the task, so check `list_downloads` before retrying (mcp-synology
never retries it automatically, to avoid duplicate downloads).

`create_container`, `edit_container`, `control_container`, `delete_container`, the container
network tools, `pull_container_image` and the other tools that change images report `timeout`
when the NAS hasn't answered yet. It finishes what it started without the call: look with
`get_container`, `list_container_networks`, `list_container_images` or, for an export,
`list_container_events` before trying again: its file is there before it's whole. Creating, editing or
deleting a project reports it too: look with `get_container_project`. A project's build, start or stop
that takes longer isn't an error: the reply says it goes on.

Package Center's WRITE tools report `timeout` when DSM doesn't answer a change, or accepts it
and then doesn't answer when asked how it went. Neither is retryable: look at the package with
`get_package` first. When `install_package` or `update_package` had already installed a package
that the other one needs, and DSM stopped answering before the next was started, the error says
so and is retryable: the same call goes on from there.

### The client's own timeout

The MCP client can give up on a call before mcp-synology does. Claude Code
aborts a tool call that sends no result and no progress notification for an
idle window: 30 minutes by default for a stdio server (5 minutes for HTTP
servers). That abort comes from the client, not from DSM or mcp-synology. To
raise the window, set `CLAUDE_CODE_MCP_TOOL_IDLE_TIMEOUT` (milliseconds; `0`
turns the check off), or add a `timeout` field (milliseconds) to this server's
MCP config entry, which also sets a hard limit per call; see
[Claude Code's MCP docs](https://code.claude.com/docs/en/mcp). Delete, copy,
move and restore send progress notifications while they wait, so they stay
under the idle limit. `get_dir_size` and `search_files` don't send progress
yet (#252), so a long one can hit it: raise the client's limit, or narrow the
path.

### Not an error: a handed-off operation

A delete, copy, move or restore that's still running when the call's wait
runs out (`delete_timeout` or `copy_move_timeout`, default 30 s, capped at
600 s, one wait for the call's paths together, #496) is **not** a timeout (#245). The NAS keeps working on it, and the tool
returns a normal result: "Still deleting on the NAS: … This operation keeps
running after this reply", with the progress and a handle such as
`delete:FileStation_179219158016597225`. In a multi-path call, the paths after
it are listed as "Not started", and any DSM skipped before it get their own line:
they aren't all done. Follow up with `file_task`: `action="status"`
shows progress or the final result, `action="stop"` stops it (it may then be
partly done), and no handle lists the running operations. Only a canceled
call (the user, or a client's own timeout) or a DSM error stops the task.

DSM's `599` (no such task) on a status read isn't such an error (#521). The
status is read up to three times in all, fewer if a read returns after about
10 s or the wait ends. After that a delete whose path is gone
counts as done. Otherwise the reply says how it ended isn't known, and gives a
handle: `file_task` reads it again, and listing the path, or for a copy the
destination and for a move or restore the source and destination too, shows
what's there, though a folder there may be only partly done. `file_task` with no handle lists what's running. A `401` from a
stop is File Station's "no such task", not an account problem.

The same goes for a NAS that stops answering status requests during the wait
(a network timeout or dropped connection), that answers one with an HTTP error
status (a reverse proxy's `502` or `504`, #282), or whose answer can't be read
(for example a login page from a captive portal or reverse proxy): the task
isn't stopped, and the reply starts "The NAS stopped answering while deleting
…", "The NAS, or a proxy in front of it, answered a status request with an
error while deleting … (HTTP 504 …)" or "The NAS's status reply couldn't be
read while deleting … (not a DSM reply; a proxy or captive portal may be
answering)", then "It's probably still running there; don't start it again.",
with the handle.
Check on it with `file_task` rather than starting it again.

`file_task` answers a handle DSM no longer knows with a normal reply, not an
error: the final result if this server remembers it, otherwise "DSM has no
task with this handle: it may have finished, failed, been stopped or still be
running, or have been started by a different DSM user. Call file_task with no
handle to see what's running. List the path to see what's left." DSM forgets a finished
task after its final status has been read once, and never shows one user's
tasks to another.

Common causes:

- The operation is genuinely large (deleting a directory tree with millions of
  files; searching a non-indexed share).
- The NAS is starved for CPU or I/O by another workload (Plex transcoding,
  SMR drive write amplification, RAID resync, snapshot replication).
- Orphaned background tasks from prior aborted runs are competing for resources.
- The NAS can't be reached at all: it's off or asleep, the network or VPN is
  down, or the configured host or port is wrong. The message starts "Can't
  reach the NAS at …" and names the URL and the timeout.
- The NAS is reachable but too busy to answer the first connection (the API
  list and the login) in time. The message starts "The NAS at … accepted the
  connection but didn't answer within …" (#254). Retry shortly; if it's often
  this slow, raise `connection.timeout`. `mcp-synology check` says the same
  ("… accepted the connection but didn't answer in time").
- The OS keyring didn't answer in time while the server logged in again after DSM
  ended the session (#973): "… wasn't done: DSM had ended the session, and the OS
  keyring didn't answer within N s while logging in again; it may be locked, or
  waiting for an unlock prompt." The request wasn't done, so it's safe to retry
  once the keyring is unlocked, or with the credentials set in `SYNOLOGY_USERNAME`
  and `SYNOLOGY_PASSWORD`. A copy, move, delete or restore that met it while
  checking on its task is handed off, as for a status request with no answer.
  Some tools still word this as DSM or the NAS not
  answering, naming `KeyringTimeout`, or say a write may have applied (#983).
- No connection was free in time for the API list or the login: "No
  connection to the NAS at … was free within N s (PoolTimeout…), so the
  request wasn't sent." Nothing reached the NAS, so it's safe to retry, and a
  retry usually clears it.
- DSM stopped answering partway through. While it deletes or copies very large
  files (multi-TB Time Machine bundles, VM images), DSM can stall for longer
  than the connection timeout (`connection.timeout`, default 30 s).
  `get_dir_size` then reports "DSM didn't answer a status request on path: …"
  and asks DSM to stop the task; the message says whether DSM confirmed the
  stop. (A copy, move, delete or restore is handed off instead; see above.)
  Other tools name the DSM call, e.g. "DSM didn't answer
  SYNO.FileStation.List/list_share in time" (an `unavailable` error, "The
  connection to DSM failed during …", if the connection dropped).
- A file transfer stalled (#784): `upload_file` and `download_file` use
  `connection.timeout` only to connect (#874), a proxy's answer to its CONNECT included (#928).
  Each later wait (sending, receiving, DSM's answer) is bounded by File Station's
  `upload_timeout` or `download_timeout`
  (300 s by default; the message gives the value in force), not the whole
  transfer. After an upload that timed out or dropped, check the destination
  folder before retrying: part of the file may be there. When no connection was
  made (`ConnectError`, `ConnectTimeout`, no connection free, or a proxy that
  didn't open one, such as a 407 or a 502 answer to its CONNECT), nothing was
  transferred. (Photos' `upload_photos` and `download_photos` report a
  stalled item on its own row and stop the call.) Surveillance Station's
  `get_camera_image` is answered the same way, each wait after connecting bounded at 30 s, which
  isn't a setting; nothing is saved. `download_recording` reports its own: once
  Surveillance Station may have started preparing the export, a failure is retryable
  exactly when its suggestion offers one more try: the tool only reads, and a new call
  repeats only an export on the NAS (note 6 below). Its advice says what a new call does.
  No answer, an HTTP error, a DSM error or the export still not ready 45 s
  into the call is `timeout`, `unavailable` or the DSM error's code, and so is a `.zip`
  answer whose name is already taken (`already_exists`); each, apart from a 105
  (`permission_denied`), says nothing was saved, naming the camera and the stretch, and
  the export's ID once the NAS gave one. Surveillance Station
  reporting the export failed (a progress below 0) is `unavailable` and retryable: one
  more try is reasonable, and if that fails too the recording may be damaged. An empty
  file is reported the same way. Another such failure, of the same camera and a stretch overlapping one that
  failed recently (in the last 10 minutes of the server's running time), isn't retryable:
  the recording is likely damaged, and another export of it won't help. Nor is any other
  failure of the same camera and an overlapping stretch within 10 minutes of a reply that
  offered one more try (#902): one more now will likely fail the same way. Not
  retryable: the 45 s limit (ask for a shorter stretch), an HTTP 4xx (a proxy's refusal),
  a 105, a re-login whose error needs a fix first, a `.zip` name already taken or a file
  that appeared while saving, a fetch reply the client marks not retryable, and a local
  file or disk problem. A session that expired after the start,
  with a re-login that then failed, is reported as the login's failure.
  Saving the file can also fail on this machine (`already_exists`, `disk_full`,
  `filesystem_error`). Before the export, a check that ran out of time is a retryable
  `timeout`. `move_camera` (#813) sends one request a step, or one for Home or a preset,
  each cut off at 15 s, and starts none after 40 s from the call's start. A step that got
  no answer (`timeout`), an HTTP error or no DSM reply (`unavailable`) may still have
  moved the camera: the message says how many steps were made before it and that this
  one may have moved it, and it's never retryable. Checks that ran out of time before the
  first move, and a first move that never reached the NAS, are retryable: nothing was
  moved, and the message says so. When the 40 s run out after some steps, the reply isn't
  an error: it says how many were made and which weren't sent.
- A path's start in a `delete_files`, `copy_files`, `move_files` or
  `restore_from_recycle_bin` call got no answer: the message says what was done, that
  this one may have started, what DSM skipped and what wasn't started, so check
  before running it again; it isn't retryable, alone too. When the start's connection
  couldn't be opened (`ConnectError`, `ConnectTimeout`), it never reached DSM: "DSM
  couldn't be reached for <path> (…); it wasn't started", retryable when nothing before
  it was done, unless the certificate is the reason (#886); with other paths, it's listed under `Not started` (#665).
- `file_task` didn't get an answer to its status or stop request for a
  handle. A stop whose status read gets no answer sends the stop anyway (unless
  the task's final result is remembered, or under 2 s of the stop's 45 s are left, which
  keeps the read's error); when DSM accepts that stop, or is slow to
  answer it, the reply isn't an error and says whether it stopped isn't known (#643). After a
  stop DSM refused, a status read with no answer says it wasn't accepted; for the
  stop, that it may or may not have taken effect (never retryable, #848: check the task first), or, when the request never reached DSM
  (a connection that couldn't be opened, a proxy that refused it, no connection free in the
  pool: "DSM couldn't be reached for the stop request"), that nothing was stopped. A
  stop whose effect isn't known is noted on the task's record (#657), except for a handle
  the server has no record of when no status read showed its task, and a stop after a status
  read got a 500, 502, 503 or 504 that then got an HTTP error, a page or no answer itself (the
  same proxy, most likely, #643). A stop whose request met an expired session and whose
  re-login failed says "logging in again failed" (with the cause: no answer, no connection,
  a proxy's error or page, a DSM error code such as 402 or 407, or "it took over 15.5 s")
  and that nothing was stopped, with nothing noted; a login DSM refused for its credentials (400, 401, 403, 404,
  406, 408, 409, 410) gives its own `auth_failed` error. Nothing is sent after either (#847).
  A status call with a handle ends within 45 s, logging in again included: "ReadTimeout: no answer within
  45 s", or "ConnectTimeout: logging in again took over 45 s" (#850). A stop DSM got but didn't
  answer within 15 s isn't an error (#630): DSM 7.1 sometimes answers a `stop`
  only after about 60 s, although the stop takes effect at once, so the task's
  status decides the reply: stopped when the task is gone (on three reads; one with no
  time left to read again isn't a verdict, #643), "a stop was sent,
  but DSM hasn't confirmed it yet" while it still shows as running.
- `photo_task` didn't get an answer to its status or stop request: "Photo task
  failed for `photos:<id>`: DSM didn't answer the status request (ReadTimeout)."
  After a stop that went through, the message ends "The stop was requested; its
  status couldn't be read."; for the stop request itself, "The stop may or may
  not have taken effect." (neither is retryable, #848: check the task first), or
  "Nothing was stopped." when the connection
  couldn't be opened ("DSM couldn't be reached for the stop request"), or when
  DSM refused the stop with an expired session and logging in again took too
  long or failed, worded as `file_task`'s: "the session had expired when the stop
  request was sent, and logging in again failed (<cause>)", the cause being "it
  took over N s", the transport error, "HTTP <status>", "an answer that isn't
  DSM's" or "DSM error <code>: …" (402, 407), with the login error's own
  suggestion first. A clear says the same for its clear request, and for its list
  request when logging in again failed outright (a connection that couldn't be
  opened or was dropped, a proxy's error or page, a DSM error code), ending "Nothing was removed."; one
  that only timed out lets the clear go ahead uncounted. The task list and the
  status read say it for their own request. `photo_task` ends about 45 s after it
  starts (#638), so a request it cut off says "(ReadTimeout: no answer within N
  s)".
- `photo_task` `action="clear"` names the request that got no answer: "Photo task
  failed: DSM didn't answer the clear request (…). The finished tasks may or may not
  have been removed." (clearing again does no harm), or "… couldn't be reached for
  the list request (…). Nothing was removed." A first list that times out (no
  answer, or a connection that hangs) doesn't stop the clear: the reply then says
  how many were removed isn't known.

Fix:

**Can't reach the NAS?** If the message starts "Can't reach the NAS at …",
mcp-synology never got an answer from DSM, so the NAS-side checks below
can't help. (If it starts "The NAS at … accepted the connection but …"
instead, the NAS is reachable but busy: retry shortly, or raise
`connection.timeout`.) Check that the NAS is powered on and reachable from
this machine (LAN or VPN), and that `connection` `host`, `port` and `https`
in the config are right, then run `mcp-synology check -v --config <file>`,
which tests the connection and login step by step.

Otherwise:

1. Check NAS health first: call `get_resource_usage` to confirm CPU and RAM
   are not pinned. If they are, fix that before retrying.
2. For search: narrow the path to a subfolder, use a more specific keyword.
   (Before 0.6.0, mcp-synology sent search task IDs unquoted, so DSM lost most
   tasks and never cleaned them up, which looked like an exhausted search
   service; see #121.)
3. For copy, move, delete and restore: a long operation isn't an error, and
   neither is a NAS that stops answering during the wait; both are handed off
   (see above). Call `file_task` with the handle, or with no handle, to see
   whether it's still running, and don't start it again. For a stalling DSM,
   a larger `connection.timeout` helps. For
   search and `get_dir_size`, the time limit is `async_timeout` (default
   120 s, or `search_timeout` and `dir_size_timeout`), counting the whole
   time, including slow status requests.
4. For a `file_task` or `photo_task` request DSM didn't answer: call it with
   the handle again to see whether the task is still running, or list the path.
5. To clear suspected orphaned tasks: stop and start the File Station package
   from **Package Center**. mcp-synology cleans up its own tasks via
   `try/finally`, but tasks from earlier crashed runs may persist. A handed-off
   delete, copy, move or restore is left running on purpose; stop it with
   `file_task` instead.
6. `timeout` is marked `retryable=true` for a call that only reads, but only retry
   after addressing the root cause. Blind retry on an overloaded NAS makes the situation
   worse. A call that changes something (a create, rename, edit, upload, album or tag
   change, a download task, a camera move; the start of a copy, move, restore or delete,
   one path or several) is marked `retryable=false` when its answer was lost after it was
   sent, because DSM may already have done it: check whether it applied before trying
   again (#452). One whose connection couldn't be opened never reached DSM, so it's
   retryable (for a batch, when nothing before it was done, #665), except a
   `create_download`, which is never retried blindly, and a certificate the connection
   doesn't trust, which needs fixing first (#886); in the server's own error, so is
   one that found no connection free, a proxy refused, or httpx refused to send (the batch
   tools and a multi-path `create_folder` don't count those yet: #442). A write that sets a value (`edit_download`, `set_download_config`,
   `set_schedule`, `edit_person`, a `photo_share_link` update) is marked the same way,
   to be safe, though sending it again sets the same value. The writes that are safe to
   repeat stay retryable, without "DSM may still have applied the request; check before
   retrying": `create_folder` with `force_parent` (its own advice, for a request DSM
   didn't answer, is to check with `list_files` first), a restore re-creating its original
   folders, `photo_task`'s clearing of finished tasks, and `photo_share_link` after it
   newly shares an album (its advice is to send `action=update` again). A `file_task` or
   `photo_task` stop DSM may have got isn't one of them (#848): check the task first.

## unavailable

**mcp-synology couldn't connect to the NAS, or it called DSM successfully but
DSM returned an empty payload where data was expected, or DSM answered with an
HTTP error status, or the answer wasn't a DSM reply at all.**

`search_packages`, and `list_packages` with `show="updates"`, report `unavailable` when the
NAS couldn't get the package catalog from Synology (DSM error 117), or took too long, and
has no saved copy of it: check the NAS's internet
connection and DNS settings, then try again. `list_packages` alone still lists what's
installed.

The container tools report `unavailable` when Container Manager (Docker on DSM 7.1) isn't running
or is still starting, and `search_image_registry` and `list_image_tags` when the NAS got no
answer from the registry: check its internet connection and DNS settings, then try again.
`list_image_tags` also reports it when DSM couldn't list an image's tags, which it gives no
reason for. The name may be wrong: the image's page on the registry's website shows that, since
the registry's search can leave out an image that's there. And DSM can't list the tags of an
image with more than about 1,000, as nginx and postgres have: the registry's own page shows them.
For one with fewer, try again in a few minutes. `control_container`, `delete_container`,
`create_container` and `edit_container` report it too when Docker refused (its reason is in the
message), the container has to be stopped first, or DSM left out a setting it had accepted (the
message names it), and `pull_container_image` when a download failed, with the reason Container
Manager's events give. A registry's download limit (`toomanyrequests`) takes a few hours to pass.
`search_image_registry` and `list_image_tags` report it when DSM can't use the chosen registry: its
address may need `https://`, or DSM a login, which the user enters in Container Manager. The
registry tools report it when DSM refused the change or it doesn't show afterward, and
`delete_image_registry` when the registry is the chosen one.
`create_container_network`, `change_container_network` and `delete_container_network` report it
when Docker refused, or a container still uses the network. `delete_container_image` reports it when
a container uses the image, `update_container_image` when the image or its containers didn't all end
up as they should, or a container couldn't be read, and `export_container_image` when DSM says the
export failed, or no file with the image's name appeared. The project tools report it when a build,
start, stop or restart failed (the message has the reason and what runs all the same), the
project is being built, or it has no containers to start or stop.

Package Center's WRITE tools report `unavailable` when nothing was changed because other
packages need the one named (stop or uninstall those first), a package it needs isn't running,
the NAS has no volume for it, this DSM version doesn't run the package's version (an update may
help), or DSM's plan conflicts with, breaks or replaces another package
or needs one the catalog doesn't have. Also, and then it's retryable, when DSM is still at work
on the package, when its plan doesn't match the catalog, or when the NAS has only its saved copy
of the catalog. And when DSM accepted a change, but the installed list doesn't show it
afterward or couldn't be read ([`timeout`](#timeout) when DSM didn't answer): look before
trying again. DSM often doesn't say why: Package
Center may.

`download_recording` also reports an export Surveillance Station says failed on the NAS
as `unavailable`: retryable the first time, not after another failure (or an empty file)
of the same camera and an overlapping stretch in the last 10 minutes of the server's
running time, nor after any failure there that offered one more try (see
[`timeout`](#timeout) for its other failures).

The connection case (the message starts "Can't reach the NAS at …") means no
DSM answer arrived at all: the connection was refused or the host couldn't be
resolved or routed to. See **Can't reach the NAS?** under Fix. In a delete, copy, move or
restore, a start the connection dropped is listed under [`timeout`](#timeout),
with what was done and what wasn't started; a start whose connection couldn't be
opened says it wasn't started (#665, also under `timeout`). If the
message starts "The NAS at … accepted the connection but dropped it" instead,
the NAS answered and then closed the connection: it's reachable but busy or
restarting, so retry shortly (#254). A file transfer (`upload_file`,
`download_file`) whose connection dropped or never opened, a proxy's non-2xx
answer to its CONNECT included, is described under [`timeout`](#timeout) (#784).

A certificate the connection doesn't trust is `unavailable` with
`retryable=false` (#577): a setting to fix, not a network blip. If the message
says the NAS "presented a different certificate from the one this config trusts",
`connection.tls_fingerprint` pins another certificate than the one the NAS now
shows; both fingerprints are in the message. DSM replaces its own certificate every
year: compare the new one with the NAS's own (the message gives the command), put
it in `tls_fingerprint` if they match, and restart the MCP client. If you didn't
expect a change, don't. If the message says "TLS certificate verification failed",
the certificate doesn't verify at all: `mcp-synology check --config <file>` shows
its fingerprint and what to set ([docs/https.md](https.md)). With
`connection.tls_ca_file` set, the message says your CAs refused it and that something
may be pretending to be the NAS: compare the fingerprint with the NAS's own before
changing anything. A tool that went on without the NAS, or had already done part of
the work, reports that first and may call it a lost connection; the certificate's
explanation follows it (an error's `suggestion`, or the end of the reply), and the error
isn't retryable (#886).

An HTTP 414 "Request-URI Too Large" for the login, or for the API list read before it
(`SYNO.API.Info/query`), is `unavailable` with `retryable=false` (#929): their URLs are
short, so something in front of the NAS, such as a reverse proxy, has a very low limit on a
URL's length. Raise that limit. `mcp-synology check` says the same. So do `file_task` and
`photo_task` when a task's status or stop request, or `photo_task`'s clear, is refused that way.

`search_files` answers `unavailable`, retryable, when DSM's search couldn't open a folder
(#892): DSM answered the search with 600 "Search folder access denied", and then a check of
the folder found it there and readable and a second search failed the same way (or the
call had no time for one), or that check got no clear answer. The 0.13.0rc3 live test saw
DSM do this on a busy NAS, for folders the account reads. Try the search again in a minute,
or browse the folder with `list_files`.

The HTTP-status case (e.g. `502 Bad Gateway` from DSM's web server while a
package such as Download Station is still starting) is reported with the
status in the message, along with the DSM API and method (for example
`SYNO.FileStation.List/list_share: DSM answered HTTP 500.`); the request URL is
never included, since it carries the password or session ID. A 5xx on any
other call that only reads is `retryable=true`, and a 4xx is `retryable=false`. As with
`timeout`, a call that changes something and gets a 5xx may still have been applied, so
it's marked `retryable=false`, with a suggestion to check first (#452), except the
writes that are safe to repeat, listed under [`timeout`](#timeout); for a
`create_download`, check `list_downloads` before retrying. So is a `move_camera` move
that was sent (under [`timeout`](#timeout)). `download_recording` only reads: after the
export starts, a 5xx is retryable and a 4xx isn't, as for any read (under
[`timeout`](#timeout)).

The not-a-DSM-reply case (#282): the answer wasn't a JSON object, typically a
reverse proxy's or captive portal's login page in front of the NAS. The message
names the API and method and the Content-Type (for example
`SYNO.FileStation.List/list_share: the answer wasn't a DSM reply (Content-Type
text/html).`), never the page itself; a Content-Type holding a character that would start a
line of its own is shown escaped, as NAS text is (#830). A body that won't decode (a bad gzip
body, say) is the same case, "the answer wasn't a DSM reply (its body couldn't be decoded:
DecodingError)." (#844); a download's file body names its encoding instead ("the
answer's gzip body couldn't be decoded; nothing was saved.", or "ended inside its compressed
stream", #857); after an upload (`upload_file`, `upload_photos`) it isn't retryable,
since the upload was sent and answered and DSM may have stored it. It's `retryable=true`
for a call that only reads; for one that changes something it isn't, since DSM may still
have applied it (#452), except the writes that are safe to repeat (listed under
[`timeout`](#timeout)), as for a `move_camera` move that was sent. `download_recording`
only reads: after the export starts, such a reply is retryable. Check what's in front of
the NAS; `mcp-synology check` reports it as "didn't return a DSM API response".
Downloads (`download_file`, `download_photos`, `get_camera_image`, `download_recording`) check too: DSM never sends a
file as `text/html` or `application/xhtml+xml`, so such a page isn't saved, and
nothing is written; neither is JSON that isn't DSM's error envelope (#292). Nor is
any status but 200 (a proxy's redirect, a 204: "the answer wasn't a DSM reply (HTTP
302); nothing was written."), a body that isn't the length it announced, a compressed body
that ends inside its compressed stream or doesn't decode, or one in an encoding other than gzip
or deflate, named by the first coding it can't check ("one it can't name" when that isn't a registered
content coding, "a list of codings" for a list of ones it checks) (#857: a download asks for the file's own bytes, but
something in front of the NAS may compress it anyway; for a cut or undecodable body the suggestion says so, or that the
connection was cut, and an encoding it can't check isn't retryable: the proxy will compress
it again, so the suggestion is to turn that off), or a
`download_file` or `download_photos` (original) body shorter than the size DSM reported
for the file (`getinfo`'s size, or the Photos item's `filesize`; #869) ("the answer
was 10 bytes for a file DSM reported as 1,000 bytes; nothing was saved."), or an
empty camera image ("Surveillance Station sent no image for camera 4; nothing was
saved.", retryable); a small body of a type DSM doesn't send files as is checked for DSM's
error envelope, and an envelope there is that DSM error. In each case the local
file that was there is kept as it was (#642).
`file_task` reports either case as "Check task failed for `<handle>`: …", or for
a stop "Stop task failed for `<handle>`: … Nothing was stopped." (a stop's status read got an
HTTP error other than 500, 502, 503 or 504, or a page that isn't DSM's; those four send the stop anyway, and the reply says whether
it stopped isn't known, #643), "… The stop wasn't accepted." (the status read after a stop DSM
refused failed) or "… The stop may or may not have taken effect." (the stop
request itself failed; a 502 or 504 on the stop is instead read as a slow stop, and the task's
status decides the reply, #630, unless the status read before it got a 500, 502, 503 or 504),
with `retryable` set as for a read (a 5xx is retryable, a 4xx isn't), except after "The stop may or may not have taken effect.", which
is never retryable (#848): check the task first. A stop's status or stop request whose
session had expired and whose re-login then failed ends "… logging in again failed (<cause>).
Nothing was stopped.", with the login error's own advice and `retryable`; it's `timeout` when
the login got no answer (see [`timeout`](#timeout)), and credentials DSM refused give
[`auth_failed`](#auth_failed) (#847).
`photo_task` reports either case as "Photo task failed for `photos:<id>`: …",
ending "The stop was requested; its status couldn't be read." after a stop that
went through, or "The stop may or may not have taken effect." when the stop
request itself failed (neither is retryable, #848: check the task first); `photo_task` `action="clear"` says "Photo task failed: the
clear request got no usable answer (…)", then whether anything was removed. A
Photos copy, move or delete that's waiting hands the task off instead, saying what
the NAS answered.

Synology Photos also reports two setup problems this way: DSM code **602** (the
account has no personal space because the user home service is off; an administrator
enables it in **Control Panel → User & Group → Advanced → User Home**) and **901**
(People, face recognition, is turned off in Synology Photos' settings).

The empty-payload case affects `get_system_info`, `get_resource_usage`, and
similar metric tools. The API responded `success=true` but the data block was missing or empty.

Common causes:

- DSM is in a half-initialized state immediately after boot or upgrade.
  System monitor services start asynchronously and may not be ready yet.
- The user lacks permission to read the requested fields. DSM strips fields
  silently in some cases rather than returning a permission error.
- The DSM package providing the metric is stopped.

Fix:

**Can't reach the NAS?** If the message starts "Can't reach the NAS at …",
mcp-synology never got an answer from DSM, so the NAS-side checks below
can't help. (If it starts "The NAS at … accepted the connection but …"
instead, the NAS is reachable but busy: retry shortly, or raise
`connection.timeout`.) Check that the NAS is powered on and reachable from
this machine (LAN or VPN), and that `connection` `host`, `port` and `https`
in the config are right, then run `mcp-synology check -v --config <file>`,
which tests the connection and login step by step.

Otherwise:

1. Wait one to two minutes after a NAS reboot before calling system tools.
2. Verify the DSM user is in the `administrators` group for system-level tools.
   See `permission_denied` for the rationale.
3. Open **Resource Monitor** in DSM directly. If the panel is empty or
   incomplete there too, the issue is on the NAS side, not in mcp-synology.
4. Run `mcp-synology check -v --config <your config file>` and reproduce the call — the debug log shows
   the raw DSM response, which usually tells you which field is missing.

**Surveillance Station** answers with its own codes, each reported as `unavailable`: the camera is disabled (402), the CMS server can't be reached or is closed (405, 407), a license is needed (412), or the platform's maximum is reached (413). The message names the code; enable the camera, check CMS, or add a license in Surveillance Station.

---

_Catch-all_

## filestation_error

**A File Station API error that mcp-synology recognized as File-Station-scoped
but did not map to a more specific code above.**

This is the fall-through for `SYNO.FileStation.*` calls whose DSM error code
isn't in the specific-handler list (400–421 range is mostly covered; codes
like 402 "System too busy" and 900 "Failed to delete" land here). The
envelope includes the DSM numeric code in the message text, so you can look
it up directly. For 900, 1000, 1001, 1002, 1100 and 1200, when DSM's reply to the
request names the real cause, the message adds it (#749), in the form
`<wrapper>: <cause> (DSM error <cause code>)`, and the envelope's `code` (and
help link) is the cause's (#752): a 416 inside a 1100 is `disk_full`, a 407
`permission_denied`, a 408 `not_found`, a 414 `already_exists`, a 418
`invalid_parameter`. So a `filestation_error` with a cause in its message is one
whose cause has no more specific code either (a 401, say). A copy, move or delete
task's own status isn't read for a cause (#750).

Fix:

1. Read the numeric DSM code from the message (e.g., "DSM error 402"). This
   is the authoritative identifier — the `filestation_error` label is just
   the bucket. When the message holds two (`<wrapper>: <cause> (DSM error N)`
   after `(DSM error 1100)`, say), the first is a wrapper whose Synology entry
   only says the cause is elsewhere, and the second is that cause: act on the
   second (#749).
2. Cross-reference against the
   [Synology File Station API documentation](https://global.download.synology.com/download/Document/Software/DeveloperGuide/Package/FileStation/All/enu/Synology_File_Station_API_Guide.pdf)
   for that specific code.
3. **Code 402 ("System too busy") and 421 (file in use):** wait and retry. These
   are transient, often resolving on their own within a minute, so they're marked
   `retryable=true` (#490). Code 401 ("Unknown error") isn't: check **Log Center**.
   A failure partway through a multi-path copy, move, restore or delete is never
   retryable once something ran: retry only what the message lists as not done.
4. **Code 900 ("Failed to delete"):** if the message names a cause (`… (DSM error 408)`),
   act on that code. Without one, check **Log Center** in DSM for matching events.
5. **Code 600 ("Search folder access denied") from `search_files`:** before
   0.10.0, a search with no pattern, extension, size or date got this from
   DSM (with the default `filetype=all`), whatever the folder's permissions.
   It now sends `pattern="*"` in that case and lists everything (#306). A folder
   the account can't read is refused before the search starts, as
   `permission_denied` (#703), and a path with no shared folder (`/`), which DSM
   answers with 600 on every poll, never reaches DSM (#821). Since #892 a 600 isn't
   reported as a permissions problem: `search_files` checks the folder again, refuses it if
   it's gone or this account can't read it, and otherwise tries one new search; if that
   fails too, or there's no time for one, or the check gets no clear answer, it answers
   `unavailable` (above). A recycle bin, or a folder in one, never reaches the search:
   it's refused as `not_supported` (see that section).
6. **"DSM couldn't list … (DSM error 408), though it's a folder that exists"
   from `list_files`:** DSM refused the listing as missing, but a check right
   after found the folder (it was probably created in between). Retry; if it
   fails the same way, check the folder in DSM's File Station.
7. If you see a specific code repeatedly, [open an issue](https://github.com/cmeans/mcp-synology/issues/new)
   with the code and operation so we can add it to `core/errors.py`.

## dsm_error

**A DSM error that does not map to one of the specific codes above.**

Typically a background-task failure with a non-standard error structure, or a
DSM error code mcp-synology does not recognize yet. A login answered 407 arrives
this way too: this computer's IP address is blocked, as under
[`auth_failed`](#auth_failed).

Fix:

1. Run `mcp-synology check -v --config <your config file>` and reproduce the failing operation. Debug logs
   include the raw DSM response with the exact error code.
2. Check **Log Center** in DSM for matching events around the same timestamp.
3. If you see a recurring DSM error code that mcp-synology does not handle
   specifically, [open an issue](https://github.com/cmeans/mcp-synology/issues/new)
   with the code, the operation that triggered it, and the debug log snippet.
   New codes are added to `core/errors.py` as we encounter them.
4. For background task failures (copy, move, delete): the task may have
   partially completed. List the destination to confirm state before retrying.
5. For Download Station's **403 "Destination doesn't exist"** on
   `create_download` (reported as `not_found` since #334, with
   `param: destination`), or error 100 on `edit_download`'s destination: Download
   Station doesn't create missing folders. Create the folder first with
   File Station's `create_folder` (its path form, `/video/TV/New show`; it needs
   the `filestation` module enabled with `permission: write`) or, without that,
   in DSM's own File Station, then retry with the destination share-relative
   (`video/TV/New show`) (#296). A `/volume1/...` real path gets the same 403:
   pass the path share-relative instead.

**Surveillance Station's 400** (it couldn't carry out the request) is reported as `dsm_error`: check Surveillance Station on the NAS (its log, the camera's state); it isn't marked retryable.
