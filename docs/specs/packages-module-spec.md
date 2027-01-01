# Packages Module — Tool Specifications

> **Parent doc:** `docs/specs/architecture.md`
>
> **Verified on:** vdsm DSM 7.1.1 Update 9, 7.2.2 Update 10, 7.3.2 Update 5 and 7.4.1 Update 1, as an administrator; as an ordinary user (`mcptest`) on 7.1 and 7.4.1. No real NAS yet. A claim marked **verified** has a capture; **inferred** has none.

## Scope

Package Center (#1035): what is installed and whether it runs, what the catalog offers, and starting, stopping, installing, updating and uninstalling.

- **Synology's catalog only** (maintainer, 2026-12-30): installing from a third-party source is left out at first.
- **Phase 1:** the 3 READ tools below. **Phase 2:** the 4 WRITE tools.
- **Not covered:** Package Center's settings (update policy, e-mail, default volume), package sources, manual `.spk` installs, betas, packages that need their setup pages, moving a package to another volume, licenses and purchases.

## Module Metadata

```python
MODULE_INFO = ModuleInfo(
    name="packages",
    description="Package Center: installed packages, their state and updates, Synology's catalog",
    needs="a DSM administrator account for changes, updates, the catalog and the full list",
    instructions=instructions.section,
    required_apis=[
        ApiRequirement(api_name="SYNO.Core.Package", min_version=2),
        ApiRequirement(api_name="SYNO.Core.Package.Server", min_version=2, optional=True),
        ApiRequirement(api_name="SYNO.Core.Package.Control", min_version=1, optional=True),
        ApiRequirement(api_name="SYNO.Core.Package.Installation", min_version=2, optional=True),
        ApiRequirement(api_name="SYNO.Core.Package.Uninstallation", min_version=1, optional=True),
    ],
    tools=[...],  # the 3 READ and 4 WRITE tools below
    discovery_tools=("list_packages", "search_packages"),
)
```

No settings. The module's section of the server instructions; the second paragraph is sent only when the WRITE tools are on:

```
PACKAGE CENTER:
Unless the account is a DSM administrator, DSM lists only some of the installed packages and
doesn't say so: don't tell the user a package isn't installed when the reply says the list may be
incomplete.
Stopping, updating or uninstalling a package stops what it does for everyone who uses the NAS,
such as Container Manager's containers: say so and get the user's yes first. An install or update
that outlasts one reply carries on in DSM: say so, and call the tool again only when the user
asks.
```

## Design Conventions

### Who can use it

| Call | Administrator | Ordinary user |
|---|---|---|
| `Core.Package list` v2 | ✓ | partly: 6 of 14 packages on 7.1, 6 of 17 on 7.4.1 (verified) |
| `Core.Package get` v1, `Core.Package.Server list` v2, `Package.Control`, `Setting`, `Feed` | ✓ | **105** (verified) |

DSM leaves the rest out without saying so. Those shown to the test user were the ones with an app on the DSM desktop it can open; Container Manager, SAN Manager and the runtimes were missing (which rule DSM applies is inferred). So with an ordinary account, a package that isn't in the list may still be installed: nothing may say "not installed" then, only "this account can't see it, or it isn't installed".

How the tools tell the accounts apart: `Core.Package.Server list` answers 105 to an ordinary user. Any other failure (117 included, captured as an administrator only) leaves it open, and the replies then hedge as for an ordinary account.

So `list_packages` works for any account. With an ordinary one it says that the list may be incomplete, leaves out updates and says why; `search_packages` returns `permission_denied` and says it needs an administrator.

### Calls

All JSON format (verified). GET, pinned to the versions above: reads with short, non-secret parameters.

- **Installed:** `Core.Package list` v2 with `additional` as a JSON list. The reply can hold more than was asked for (7.1 through 7.4.1 return most fields to a plain call, verified). `status_code`, `status_origin`, `status_description` and `volume_path` can't be asked for: **120** (`additional`, `condition`). The first three come with `status` anyway.
- **Catalog:** `Core.Package.Server list` v2, `blforcereload=true`, `blloadothers=false`: 98 to 106 packages, plus `beta_packages` (0 on 7.1, 3 on the others). `blloadothers=true` lists the third-party sources' packages instead (empty here: none are set up).
- **DSM saves its own copy of the catalog.** `blforcereload=false`, which is what Package Center sends, answers from that copy when there is one, even when the NAS is cut off from Synology, and doesn't say so (verified on all four versions, 2026-12-30). How long DSM keeps the copy is unverified. So the tools send `blforcereload=true`, which asks Synology each time.
- **A NAS cut off from Synology:** `blforcereload=true` fails with **117**, at once when the network refuses the connection, after 31 s when a firewall drops it (verified on all four). The tools wait 10 s, then ask with `blforcereload=false`, and a reply made from the saved copy says so. Without a saved copy that call fails with 117 too (verified), or takes as long: the error says that the NAS couldn't get the catalog, and to check its internet connection and DNS; 117's usual text would mislead.

### Status

`status` is `running`, `stop` or `starting` (verified). After a boot, packages stay `starting` for a while, those with dependencies longest, and an API of a package that is `starting` may not be registered yet. The reply says "starting", not "stopped". Any other value is shown as DSM gives it.

### Updates

DSM has no "update available" field in the installed list. An installed package has an update when the catalog's version for its ID is higher (verified on 7.2.2: SAN Manager 1.0.10-0314 installed, 1.0.12-0338 offered). Versions compare number by number, split at `.` and `-`. A catalog version that is lower isn't an update. A package that isn't in the catalog (a manual or third-party install) is reported as "not in the catalog", never as up to date.

The catalog's betas can share a stable package's ID (Synology Calendar, Universal Viewer and Synology AI Console on 7.2.2 to 7.4.1, verified). A beta counts as an update only for a package whose installed version is itself a beta (`additional.beta`). `is_security_version` is true for a few catalog versions (OAuth Service, Synology Application Service on 7.4.1, verified); that it marks a security update is inferred from its name, so the reply says only that Synology marks it as one.

### IDs and names

Tools take a package's ID (`ContainerManager`) or its exact displayed name (`Container Manager`), ignoring case. An unknown one is `not_found`, with close matches; when the catalog couldn't be read, the message says it wasn't searched, and the error is retryable if the failure may pass and nothing installed is close. DSM's own answer to an unknown ID is 4545 (`get`) or 4580 (`Control`), verified; the tools resolve the package from the list first, so users don't see those for an unknown ID. 4580 also means a version DSM doesn't accept ("Stopping and uninstalling").

### Text from the catalog

Change logs are HTML written by publishers (verified: Synology Photos' `changelog`); descriptions had none. Both are untrusted text like any other from the NAS. Tags are removed, and since a character reference (`&#8238;`) can hold a character every reply escapes, the text is escaped again after it's decoded. What's new is cut at 3,000 characters and a description at 2,000, with a note. The parser gets the text only up to the last `>`: Python 3.11's takes quadratic time on tags that never close. A `<![` is shown as text, since a malformed one makes some Pythons' parser raise. The catalog's other HTML (`replace_message`, the banners) isn't shown.

### The shared package check

"Is this package installed and running?" goes in core, on `Core.Package list` v2, since several modules need it and modules never import each other: `core/packages.py` `package_problem`. Each module makes the call and passes the reply. Storage's snapshot tools use it, in place of their own. It tells apart *not installed*, *stopped* and *starting* (the one worth trying again), and expects an administrator's reply, since an ordinary account's leaves packages out. From a module's side the cases look different (verified with Container Manager): an uninstalled package's APIs are gone from `SYNO.API.Info`; a stopped one's stay, and calls answer **102**.

## Phase 1 tools

### 1. `list_packages`

**Permission tier:** READ

**Tool description (LLM-facing):**
> List the packages installed on the NAS (Package Center): name, ID, version, whether each is running, stopped or starting, and any update waiting in Synology's catalog. Use show to list only the packages with an update, or only those not running. Needs a DSM administrator account for the full list and for updates: any other account sees only some of the packages, and the reply says so. For one package's dependencies and what's new in its update, use get_package; for packages that aren't installed, use search_packages. DSM's own updates aren't packages and aren't shown.

**Parameters:**

| Name | Type | Default | Notes |
|---|---|---|---|
| `show` | `all`, `updates`, `not_running` | `all` | |

**DSM API:** `Core.Package list` v2, then `Core.Package.Server list` v2. Without a catalog, new or saved (105, 117, no answer), the tool doesn't fail: the list is shown and a note says updates couldn't be checked and why. With `show="updates"` there is nothing else to show, so it's the error. When the catalog answers, `show="updates"` also names the installed packages that aren't in it, since their updates weren't checked.

### 2. `get_package`

**Permission tier:** READ

**Tool description (LLM-facing):**
> Get one package's details, installed or not: version, state, publisher, description, the packages it needs, the installed packages that need it, and, when Synology's catalog has a newer version, that version and what's new in it. Updates, and packages that aren't installed, need a DSM administrator account.

**Parameters:**

| Name | Type | Default | Notes |
|---|---|---|---|
| `package` | string | required | ID or displayed name |

**DSM API:** the same two calls. "Needs" is `dependent_packages` (installed) or `deppkgs` (catalog): a map of ID to `""` or `{">=": "1.7.0-10453"}` (verified). "Needed by" is worked out from the installed packages' own maps. This matters for stopping a package: see phase 2. A name that several packages share is refused, with their IDs.

### 3. `search_packages`

**Permission tier:** READ

**Tool description (LLM-facing):**
> Search Synology's package catalog (Package Center) by name, ID or description, or list a category. Shows each package's name, ID, version, publisher, size and the version installed, if any. Needs a DSM administrator account. This only looks: it installs nothing. Packages from other sources added to Package Center aren't searched. For a package's description and what it needs, use get_package.

**Parameters:**

| Name | Type | Default | Notes |
|---|---|---|---|
| `query` | string | none | words, all of which must match; names and IDs first. Matched by the tool, never sent to DSM |
| `category` | string | none | one of the catalog's own categories (8, verified) |
| `include_beta` | boolean | `false` | adds `beta_packages` |
| `offset` | integer | 0 | |
| `limit` | integer | 50 | 1–200 |

## Phase 2 tools (WRITE)

All need `permission: write` and a DSM administrator account: an ordinary one gets **105** from every call below, and its installed list has neither `startable` nor `ctl_uninstall` (verified), so the tools say then that they need an administrator. Verified on all four vdsm versions unless a line says otherwise. Free text goes quoted (`dsm_str`): DSM reads an unquoted all-digit checksum as a number and answers **120** (verified).

### What DSM doesn't check, so the tools do

DSM's API does much that Package Center's own pages never offer. The tools follow Package Center (read in its code on 7.4.1, `PkgManApp.js`):

| The API | Package Center | The tools |
|---|---|---|
| Stops a system package (Secure SignIn Service, Python 2), success | Stop only when `additional.startable` is true | refuse to stop one whose `startable` isn't true |
| Uninstalls a system package (Python 2), success | Uninstall only when `additional.ctl_uninstall` is true | refuse one whose `ctl_uninstall` isn't true |
| `stop` and `uninstall` of an ID that isn't installed: success | can't happen | resolve the package from the list first: `not_found` |
| `install` of an installed package reinstalls it | offers Update or Open | `install_package` says it's already installed |
| Installs a package without the one it needs: the status says `success: true`, and nothing is installed (Note Station without PHP 8.2; 7.2.2 and later) | asks `get_queue` first | ask `get_queue` first |
| Installs MariaDB 10 without asking its setup questions | shows the package's setup pages | Package Center shows the pages unless `qinst` (for an update, `qupgrade`) is true. Without that, the tools refuse the package, unless its `silent_install` (`silent_upgrade`) is true: the publisher's word, going by the name, that it works without them (Synology Photos, Container Manager). The reply then says that the pages were skipped |
| 7.3.2 and 7.4.1 install a package whose checksum doesn't match the one sent (7.1 and 7.2.2 don't), though they refuse a link that isn't their catalog's (4501) | sends the catalog's | the link and the checksum come from the NAS's catalog, never from a parameter |

**Success is never taken from a reply.** An install's status ends as `{"finished": true}` whether it worked, failed or never ran, so every tool reads the installed list back and reports what it finds.

`feasibility_check` answered `success` to every question asked of it, even a stop that DSM then refused, so the tools don't use it.

### Installing and updating

1. Read the catalog anew. The NAS's saved copy (above) isn't enough: it can't say what's up to date, and nothing can be downloaded, so `install_package` and `update_package` refuse, retryable. Resolve the package in it (stable packages only: betas are left to Package Center, which has its own terms for them).
2. `Installation.get_queue` v1 with `pkgs=[{"pkg", "operation": "install", "version", "beta"}]` answers, without changing anything: `queue` (everything to install, in order, the package itself last), `non_exist_pkgs`, `conflicted_pkgs`, `broken_pkgs`, `replaced_pkgs`, and `paused_pkgs` with `cause_pausing_pkgs`. **A package leaves the queue once it's unpacked,** up to 2 s before it's installed and listed (verified on all four), so before a start the tools wait until nothing the package needs (`deppkgs`) is still being installed. On 7.1 it left PHP 7.4 out of Note Station's queue, which that catalog doesn't say it needs either, and Note Station installed without it.
3. Any conflicted, broken, replaced or missing package is refused, by name. Packages to install or stop besides the one asked for are refused too, by name, unless `include_others` is true. The reply then names the ones DSM said would stop. `include_others` agrees to what DSM plans at that call, which could have changed since the refusal. A package in the queue that can't be installed from here (setup pages) is refused first, so the user isn't asked to agree to a package that is then refused.
4. For each package in the queue, `Installation.install` v1, or `upgrade` for an installed one: `name`, `url`, `checksum`, `filesize`, `type`, `beta` from the catalog, `is_syno=true`, `blqinst=true`, `installrunpackage` (`false` for an update of a stopped package, else `true`), `volume_path`. It answers at once with the task ID, `@SYNOPKG_DOWNLOAD_<package ID>`.
5. `Installation.status` v1 with `task_id`: first a download (`progress` 0 to 1, `installing: false`), then `installing: true` with its `stage`, then `{"finished": true}`. During an update the list shows `upgrading`, and near the end of an install `installing`, for up to a second or so after the task has finished. A call that ends while the list still shows either says it's still going. So before a start the tools read the status, then the list: a package shown as `installing` or `upgrading`, or already at the version wanted, is followed, not started again. On 7.2.2 and later a package is listed 0.25 to 0.4 s after its task has ended (verified, 9 installs timed on each; none on 7.1), and in that gap it looks like one that failed or was never started. So the tools read twice, a second apart, before a start, and for up to 3 s before they say that an install failed.
6. A change DSM accepted isn't reported as failed because a later read failed: a stop, start or uninstall says that DSM accepted it and that the list couldn't be read (not retryable), an install or update that it may still be going. A failure partway names what was done before it.

**The volume:** `Installation.check` v2 lists the volumes (`volume_list`, with free bytes), and gives an installed package's own (`volume_path`), which an update keeps. With one, `install_package` uses it. With several, it needs `volume`, and the error lists them.

**A stopped package stays stopped** after its update (`installrunpackage=false`; captured for a new install on 7.2.2, where it was left stopped).

**A download that outlasts the reply** goes on in DSM. The reply gives the progress. Calling the tool again picks it up: the task ID is made from the package's, so nothing is kept in the server, and `install` during a download joins it rather than starting another (verified). With dependencies, the next package starts only when a tool call starts it, so the reply says to call again. The task isn't stopped when a call ends or is canceled, unlike File Station's (`core/task_start.py`): it ends by itself, and stopping an update halfway could leave the package broken. So an install goes on when the session ends during the call, by a close or a crash, but the packages after the current one aren't started (vdsm, 2026-12-31; `tests/vdsm/test_vdsm_session_close.py`).

`Installation.cancel` v1 (`taskid`) stops a download and removes it, and answers success when there's nothing to stop (verified). No tool offers it at first.

### Stopping and uninstalling

- **Needed by others:** `stop` answers **4582** and `uninstall` **4562**, `errors.packages` naming the packages that need it, in one string (`Synology Photos`), and neither changes anything. The errors pass the names on.
- **Stopping stops everything in the package.** Container Manager's containers stop with it.
- **What an uninstall leaves:** `uninstall` with `extra_values="{}"` (a JSON string) runs without the package's own questions (`additional.is_uninstall_pages`), and the data stays: Download Station's `@appconf`, `@appdata` and `@download` folders, and Container Manager's `@docker` (verified). Another package may differ, so the reply says that data is normally kept, not that it was.
- **Already being uninstalled:** a second `uninstall` of the same package answers **4530** (#1047, QA round 1). The error says so, and is retryable.
- **Start** of a version this DSM no longer accepts: **4580** (#1047, QA round 1, from a package whose version was edited by hand). The error points to `update_package`.
- **Start** with a stopped dependency: **4584**, `unstart_packages` naming it. The error passes that on.
- **Right after a boot,** while packages are `starting`, a stop answers success and changes nothing. The read-back catches it.
- **Already so:** stopping a stopped package or starting a running one answers success. The reply says it was already so, without a call.

### 4. `control_package`

**Permission tier:** WRITE

**Tool description (LLM-facing):**
> Start or stop an installed package. Stopping one stops everything it does, for everyone using the NAS (Container Manager's containers, Synology Photos' app): ask the user first. Refuses to stop a package that belongs to DSM, or one that running packages need, and names them. Replies once DSM shows the new state. Needs a DSM administrator account.

**Parameters:**

| Name | Type | Default | Notes |
|---|---|---|---|
| `package` | string | required | ID or displayed name of an installed package |
| `action` | `start`, `stop` | required |  |

**DSM API:** `Core.Package.Control start` / `stop` v1, then the installed list until it shows the new state, for up to 5 more reads a second apart.

### 5. `install_package`

**Permission tier:** WRITE

**Tool description (LLM-facing):**
> Install a package from Synology's catalog and start it. If it needs other packages installed, updated or stopped, it names them and does nothing until called with include_others. Refuses betas, and packages that need their setup pages (MariaDB 10): the user installs those in Package Center. A long download carries on after the reply; the same call again follows it. For a package that's already installed, use update_package. Needs a DSM administrator account.

**Parameters:**

| Name | Type | Default | Notes |
|---|---|---|---|
| `package` | string | required | ID or displayed name, in the catalog |
| `volume` | string | none | `volume1`; needed when there are several |
| `include_others` | boolean | `false` | also install, update or stop what `get_queue` names |

**DSM API:** `Core.Package.Server list` v2, `Core.Package.Installation get_queue` v1, `check` v2, then `status` and `install` v1 for each package. Annotated destructive: with `include_others` it can update or stop other packages, and an annotation can't depend on an argument.

### 6. `update_package`

**Permission tier:** WRITE

**Tool description (LLM-facing):**
> Update one installed package to the version in Synology's catalog. The package stops while it's updated, and the old version can't be put back: ask the user first. get_package shows what's new. If other packages would be updated or stopped too, it names them and does nothing until called with include_others. A long download carries on after the reply; the same call again follows it. Needs a DSM administrator account.

**Parameters:**

| Name | Type | Default | Notes |
|---|---|---|---|
| `package` | string | required | ID or displayed name of an installed package |
| `include_others` | boolean | `false` | as above |

**DSM API:** as `install_package`, with `upgrade` v1. One package a call: each reply then says what happened to one, and a model doesn't update everything on one word. Annotated destructive: the package stops meanwhile, and there's no way back to the old version.

### 7. `uninstall_package`

**Permission tier:** WRITE

**Tool description (LLM-facing):**
> Uninstall a package. Ask the user first, naming the package. Refuses one that belongs to DSM, or that other packages need, and names them. Package Center's own questions, such as whether to delete the package's data, aren't asked; the data is normally kept. Needs a DSM administrator account.

**Parameters:**

| Name | Type | Default | Notes |
|---|---|---|---|
| `package` | string | required | ID or displayed name of an installed package |

**DSM API:** `Core.Package.Uninstallation uninstall` v1, then the installed list. Annotated destructive.

## Open items

1. Which rule decides what an ordinary user sees.
2. A read-only capture on a real NAS, for a NAS with third-party packages and other states. Needs the maintainer's OK.
3. An update that stops other packages meanwhile (`paused_pkgs`), a NAS with several volumes, and a package with license terms (`Eula.check` v1, `package`: none of the four tried had any) are uncaptured.
