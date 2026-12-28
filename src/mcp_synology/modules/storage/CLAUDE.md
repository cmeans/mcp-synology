# Storage

The repository's `CLAUDE.md` has the rules for the whole project; this file has the rest for this folder.

- `docs/specs/storage-module-spec.md` — the Storage module (#49; phase 1: 11 READ tools; phase 2's reversible WRITE tools: share snapshots done (#1024), the rest planned), written from live captures on all four vdsm versions and a real NAS: administrator-only APIs, `load_info` as the single source (the `SYNO.Core.Storage.*` lists answer 101), vdsm's lack of disks and pools, `Share.Snapshot list` needing v2, IDs checked first, 121 as "not supported", the scope and the operations excluded for data-loss risk
