# Contributing to mcp-synology

Thanks for your interest. This is a small project with a simple
contribution process. Please read this whole document before opening
your first PR — it's short.

## License of your contribution

**By submitting a pull request, you agree that your contribution is
licensed under the [Apache License 2.0](LICENSE)**, the same license
as the rest of the project.

This is the "inbound = outbound" rule defined in Apache-2.0 § 5:

> Unless You explicitly state otherwise, any Contribution intentionally
> submitted for inclusion in the Work by You to the Licensor shall be
> under the terms and conditions of this License, without any
> additional terms or conditions.

In plain English:

- **You retain copyright on your own code.** You are not transferring
  ownership to the maintainer.
- **You grant everyone a perpetual, irrevocable, royalty-free license**
  to use, modify, redistribute, and sublicense your contribution under
  Apache-2.0.
- **You grant a patent license** covering any patents you hold that
  read on your contribution (Apache-2.0 § 3).
- **You cannot attach additional terms** to a contribution. If your
  PR body, commit messages, or comments propose extra restrictions —
  compensation claims, bounty invoices, attribution beyond what
  Apache-2.0 already requires, "please don't use this commercially,"
  etc. — those have no legal effect under § 5 and the PR will be
  asked to remove them before review.

If you can't agree to those terms, please don't submit a PR.

## No bounties or paid contributions

mcp-synology does not offer bug bounties, paid contributions, or any
kind of reward program. All contributions are voluntary donations
under Apache-2.0.

Attaching a wallet address, invoice, bounty claim, or compensation
request to a PR does not create an expectation of payment. PRs with
such attachments will be asked to remove them before review.

## Before you open a PR

For anything bigger than a one-line fix:

1. **Open an issue first** so we can agree on scope and approach.
   Drive-by PRs for non-trivial changes often get closed because they
   don't match what the project needs.
2. **One concern per PR.** Don't bundle "fix X" with "refactor Y" and
   "add Z." Small focused PRs get reviewed and merged faster.
3. **Check that a similar PR isn't already open.**

## Development setup

```bash
uv sync --extra dev                                      # install runtime + dev dependencies
uv run pytest -n auto                                    # run unit + module tests, one worker per CPU
uv run pytest tests/modules/filestation/test_listing.py  # single test file
uv run pytest -k "test_list_shares"                      # single test by name
uv run ruff check src/ tests/ scripts/                   # lint
uv run ruff format --check src/ tests/ scripts/          # format check
uv run mypy src/ scripts/                                # typecheck (strict mode)
uv run lint-imports                                      # import contracts
```

If you change what a tool shows clients (its description, parameters or annotations) or the
server instructions, rewrite the snapshots with
`UPDATE_SNAPSHOTS=1 uv run pytest --no-cov tests/test_list_tools_snapshot.py` and keep their
diff in your PR. A change to what `file_task` replies does the same with
`tests/modules/filestation/test_file_task_replies.py`. DEVELOPMENT.md lists the other checks.

If you change a dependency in `pyproject.toml`, run `uv lock` and commit `uv.lock`: CI refuses a stale lock. CI also runs the unit tests with each runtime dependency at its lowest allowed version, so code that needs something newer has to raise that floor. To reproduce a failed `floor` job:

```bash
uv sync --python 3.15 --extra dev   # the Python in the failed job's name
.venv/bin/python scripts/runtime_floors.py > floors.txt
uv pip install -r floors.txt
.venv/bin/python -m pytest -n auto --no-cov --timeout=120
uv sync --python 3.12 --extra dev   # back to the lock, on the Python you normally use
```

Use `.venv/bin/python` there, not `uv run pytest`: `uv run` syncs back to the lock first, so it tests the lock and can pass when the floor fails. A floor can also fail on one Python and pass on another, so match the job's.

Tests are mocked at the HTTP boundary (`respx`), so they don't reach
a real Synology NAS or require credentials to run.

**Integration tests** (marked `@pytest.mark.integration`) require a
real NAS and `tests/integration_config.yaml` (copy from
`integration_config.yaml.example`). They're excluded from CI by
default — run locally with:

```bash
uv run pytest -m integration -v --log-cli-level=INFO
```

**Live tests** drive a release candidate on a real NAS through AI clients, to check what a
model does with the tools' text. [`docs/live-testing.md`](docs/live-testing.md) is the
run-book: building a candidate, test accounts, writing a plan and triaging the results.

Requires **Python 3.11+**.

Architecture overview, design specs, and module conventions live in
[`CLAUDE.md`](CLAUDE.md) and [`docs/specs/`](docs/specs/) — read the
relevant spec before touching a module, and the `CLAUDE.md` in the folder you
change: the detail for each part of the code is there.

## PR requirements

Every PR must:

- **Include a test.** If you're fixing a bug, add a regression test
  that fails on `main` and passes on your branch. If you're adding a
  feature, cover the new code paths. Test files mirror source files
  (`src/mcp_synology/modules/filestation/listing.py` →
  `tests/modules/filestation/test_listing.py`).
- **Add a CHANGELOG entry** as a fragment, a file of its own in
  [`changelog.d/`](changelog.d/README.md), never in `CHANGELOG.md`
  itself: `changelog.d/<PR number>.added.md` (new feature or docs),
  `.changed.md` (behavior change), `.fixed.md` (bug fix) or
  `.maintenance.md` (CI, tests, tooling, dependencies), holding one line,
  `- **Title** (#NN): ... — closes #MM`: what changed for a user, in one
  or two sentences. Open
  the PR first if you need its number, then add the file. CI checks it;
  a PR that needs no entry can ask the maintainer for the `no changelog`
  label. A release PR, and any fix made for it before the tag, puts its
  entries in the version's notes instead.
- **Link the issue** with `Closes #N` in the PR body so merging
  auto-closes it.
- **Pass CI locally first** — run `uv run pytest -n auto`, `uv run ruff
  check src/ tests/ scripts/`, and `uv run mypy src/ scripts/`
  and confirm green before pushing.
- **Write a clear commit message.** PRs are squash-merged, so your
  PR title becomes the commit subject and your PR body becomes the
  commit body. Write both as if someone reading `git log` a year
  from now should understand what changed and why.

## PR body format

Two required sections:

    ## Summary

    Two or three sentences on what changed and why.

    ## Test plan

    A checklist the maintainer can walk to verify the change:

    - [ ] Run `uv run pytest tests/modules/<area>/test_<file>.py::test_<name>` — passes
    - [ ] `uv run ruff check src/ tests/ scripts/` — clean
    - [ ] `uv run ruff format --check src/ tests/ scripts/` — clean
    - [ ] `uv run mypy src/ scripts/` — clean
    - [ ] Confirm no regression in the affected module

    ## CHANGELOG

    - [ ] Added `changelog.d/<PR>.<added|changed|fixed|maintenance>.md` (or, for a
      release PR, assembled the fragments into the version's notes)

    Closes #N

## How the review process works

1. **CI runs first.** For first-time contributors, the maintainer has
   to manually approve the workflow run (GitHub policy for fork PRs).
   Your PR will sit with no checks until a maintainer clicks "Approve
   and run." This is not a signal that you're being ignored.
2. **Label automation takes over.** After CI and the vdsm integration
   tests pass, the PR auto-promotes from `Awaiting CI` → `Ready for QA`.
   `CI Failed` means a job in CI or vdsm failed, or the CodeQL check did.
   `gh pr checks <number>` (or the PR's Checks tab) shows which; a fix needs a push
   that fixes it (for a CodeQL alert, an empty commit is expected to fail again). Otherwise you
   don't need to do anything.
3. **Maintainer reviews.** If there are issues, the PR gets
   `QA Failed` and a review comment. Push your fix; labels reset
   automatically.
   - Two more labels can appear at any point. Both block the merge,
     and both are removed automatically once fixed:
     - **`Behind main`:** `main` has commits your branch doesn't. `main`
       requires branches to be up to date, so the PR can't merge until
       it's updated. Review goes ahead meanwhile: the branch is updated
       (by you, or by the maintainer's dev agent) just before merging.
     - **`Merge conflict`:** your branch no longer merges cleanly.
       Rebase onto `main` and resolve the conflicts. Review waits for
       this one, since resolving it changes the diff: the PR loses
       `Ready for QA` until the fix is pushed and CI passes again.
   - **`Rebuilds vdsm image`** is informational and doesn't block the
     merge. It's set automatically when the PR changes the vdsm bake
     files, so its vdsm runs rebuild the test image (about 10 extra
     minutes per DSM version). It's removed if a later push drops those
     changes.
4. **Final maintainer review and merge.** Once QA is clean, the
   maintainer does a final review and merges the PR. All PRs are
   squash-merged. Your branch is auto-deleted after merge.

## Code style

- Python 3.11+; full type hints on all functions, parameters, and
  return values; `mypy --strict` must pass.
- `dataclass` for internal data structures, `pydantic.BaseModel` for
  validated external input (config, API responses).
- Async throughout — all DSM API calls and tool handlers are async.
- Use `httpx` (async) for HTTP, never `requests`. Mock with `respx`.
- Always load YAML with a SafeLoader: `yaml.safe_load`, or `parse_config_text` for a config file (its loader subclasses SafeLoader to refuse repeated keys). Never `yaml.load` with any other loader.
- Ruff: line length 100, rules `E/F/W/I/N/UP/B/SIM/TCH`.
- All tool output goes through shared formatters in
  `core/formatting.py` — never format strings inline in tool handlers.
- Default to no comments. Add a one-line comment only when the
  *why* is non-obvious; don't paraphrase the code.

## Reporting bugs or security issues

Issue templates are available — please use the right one:

- **[Bug report](../../issues/new?template=bug_report.yml)** —
  something isn't working as documented.
- **[Feature request](../../issues/new?template=feature_request.yml)** —
  a new capability or a change to existing behavior.
- **[Platform test report](../../issues/new?template=platform_test_report.yml)** —
  results from testing on a specific DSM version, NAS model, or OS.

For **security issues**, see [`SECURITY.md`](SECURITY.md) for private
disclosure instructions. Please don't file public issues for security
problems.

## Contact

File an issue or start a discussion on the repo. This is a one-person
project, so **response times vary** — please be patient.
