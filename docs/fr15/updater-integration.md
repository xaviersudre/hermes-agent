# FR15 fork-aware updater integration candidate

This is disposable, local-only integration code. It is not the installed Hermes updater and it never fetches, changes refs, installs dependencies, edits systemd, restarts services, or touches `/usr/local/lib/hermes-agent`.

## Trust and source split

`config/fr15/updater-policy.json` pins the stable Hermes fork URL and an allowlist of exact 40-character commits. Every plan must name an allowlisted commit; branch names, tags, abbreviations, moving refs, dirty checkouts, origin mismatches, and HEAD mismatches fail before a transaction directory is created.

WebUI is deliberately separate. A plan names a clean local WebUI checkout and exact commit. Its `origin` must be the independently official URL in policy. The updater records its commit/tree/content evidence, marks `installed: false`, and revalidates that evidence after the Hermes transaction. It never copies or changes WebUI.

## Disposable transaction

All mutable paths must be distinct, non-overlapping, existing fixtures strictly below `sandbox_root`:

- `install_root`: disposable Hermes source installation;
- `dependency_state`: file or directory modeling dependency state;
- `service_state`: file or directory modeling enabled/active service state;
- `transaction_root`: receipts, backups, and staging.

The updater snapshots all three fixtures, materializes only regular files from the approved core commit's replacement-free Git objects into a stage directory, verifies a deterministic content digest, replaces the disposable source, validates it again, and writes an atomic receipt. Installation never copies mutable working-tree bytes after the cleanliness check. Any installation or validation exception restores source, dependency, and service-state fixtures and records `rolled_back`. Symlinks and special source entries fail closed.

Git evidence commands invoke the explicitly trusted `/usr/bin/git` executable under a fixed system-only `PATH` rather than resolving executables through caller-controlled `PATH`. They discard inherited `GIT_*`, home/XDG, system, and global configuration; disable hooks, fsmonitor, optional locks, pagers, and replace objects; and allow only the local file protocol. The required `remote.origin.url` must appear exactly once in direct local configuration, equal policy, with includes disabled. Cleanliness does not call `git status`: it compares every working-tree file/symlink path and executable bit with replacement-free `ls-tree` evidence, then hashes the raw bytes locally as Git blobs, so repository-local filters, hooks, and fsmonitor commands cannot execute or hide dirty content. Receipt content evidence and staged installation are independently derived from the exact commit's verified immutable blob objects, so later working-tree mutation cannot alter installed bytes. There are no fetch/pull/clone/push operations and no Python network socket use.

## Plan shape

```json
{
  "schema_version": 1,
  "core_source": "/sandbox/checkouts/hermes",
  "core_commit": "<exact approved 40-hex commit>",
  "webui_source": "/sandbox/checkouts/hermes-webui",
  "webui_commit": "<exact 40-hex official checkout commit>",
  "sandbox_root": "/sandbox/disposable",
  "install_root": "/sandbox/disposable/install",
  "dependency_state": "/sandbox/disposable/dependency.json",
  "service_state": "/sandbox/disposable/service.json",
  "transaction_root": "/sandbox/disposable/transactions"
}
```

Run only against disposable fixtures:

```sh
python bin/fr15_update_from_fork.py \
  --policy config/fr15/updater-policy.json \
  --plan /path/to/disposable-plan.json
```

Receipt format is `schemas/fr15/updater-transaction.schema.json`. Backups intentionally remain in the transaction directory after success; activation code must define separately authorized retention and recovery handling before any production use.
