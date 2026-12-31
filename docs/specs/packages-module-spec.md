# Packages Module — Tool Specifications

> **Parent doc:** `docs/specs/architecture.md`
>
> **Verified on:** vdsm DSM 7.1.1 Update 9, 7.2.2 Update 10, 7.3.2 Update 5 and 7.4.1 Update 1, as an administrator; as an ordinary user (`mcptest`) on 7.1 and 7.4.1. No real NAS yet. A claim marked **verified** has a capture; **inferred** has none.

## Scope

Package Center (#1035): what is installed and whether it runs, what the catalog offers, and (phase 2) starting, stopping, installing, updating and uninstalling.

- **Synology's catalog only** (maintainer, 2026-12-30): installing from a third-party source is left out at first.
- **Phase 1:** the 3 READ tools below. **Phase 2:** the WRITE tools, with their own revision of this spec before their code.
- **Not covered:** Package Center's settings (update policy, e-mail, default volume), package sources, manual `.spk` installs, licenses and purchases.

## Module Metadata

```python
MODULE_INFO = ModuleInfo(
    name="packages",
    description="Package Center: installed packages, their state and updates, Synology's catalog",
    needs="a DSM administrator account for updates, the catalog and the full list",
    instructions=instructions.section,
    required_apis=[
        ApiRequirement(api_name="SYNO.Core.Package", min_version=2),
        ApiRequirement(api_name="SYNO.Core.Package.Server", min_version=2, optional=True),
    ],
    tools=[...],  # the 3 READ tools below
    discovery_tools=("list_packages", "search_packages"),
)
```

No settings in phase 1. The module's section of the server instructions:

```
PACKAGE CENTER:
The package tools only read: they install, update, start, stop and remove nothing. Unless the
account is a DSM administrator, DSM lists only some of the installed packages and doesn't say so:
don't tell the user a package isn't installed when the reply says the list may be incomplete.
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

Tools take a package's ID (`ContainerManager`) or its exact displayed name (`Container Manager`), ignoring case. An unknown one is `not_found`, with close matches; when the catalog couldn't be read, the message says it wasn't searched, and the error is retryable if the failure may pass and nothing installed is close. DSM's own answer to an unknown ID is 4545 (`get`) or 4580 (`Control`), verified; the tools resolve the package from the list first, so users don't see those.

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
> Search Synology's package catalog (Package Center) by name, ID or description, or list a category. Shows each package's name, ID, version, publisher, size and the version installed, if any. Needs a DSM administrator account and a NAS that can reach the internet. This only looks: it installs nothing. Packages from other sources added to Package Center aren't searched. For a package's description and what it needs, use get_package.

**Parameters:**

| Name | Type | Default | Notes |
|---|---|---|---|
| `query` | string | none | words, all of which must match; names and IDs first. Matched by the tool, never sent to DSM |
| `category` | string | none | one of the catalog's own categories (8, verified) |
| `include_beta` | boolean | `false` | adds `beta_packages` |
| `offset` | integer | 0 | |
| `limit` | integer | 50 | 1–200 |

## Phase 2: WRITE tools (known so far)

- **Start** a package whose dependency is stopped: **4584**, with `unstart_packages` naming the dependency (verified). The error passes that on.
- **Stop** a package that running packages need: DSM refuses with **4582**, and `packages` names them (`Synology Photos`; verified, once the packages had settled). It stops nothing. The error passes the names on.
- **Right after a boot,** while packages are `starting`, a stop answered success and changed nothing (verified: Synology Application Service was still `starting` right after). So every start and stop reads the state back, and reports what it found.
- **Already there:** stopping a stopped package, or starting a running one, answers success (verified). The reply says it was already so.
- **System packages:** DSM stopped Secure SignIn Service through the API, though its `startable` is false (verified). Package Center presumably offers no Stop button for such a package (inferred), so the tool refuses one whose `startable` is false. That has to be weighed against runtimes such as Node.js and Snapshot Replication, whose `startable` is also false.
- **Install, update, uninstall:** see the plan's research note. Still to probe: updates, dependencies, uninstall wizards (`is_uninstall_pages`).

## Open items

1. Which rule decides what an ordinary user sees, and which packages Package Center itself won't stop.
2. A read-only capture on a real NAS, for a NAS with third-party packages and other states. Needs the maintainer's OK.
