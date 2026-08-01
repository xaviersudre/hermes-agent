# Verification and TDD evidence

## Immutable identity gates

The candidate began clean at exact parent `95f20554acd36a6b8b4b65b8f23f3a7ff3333cea`. Live Hermes was clean at `34b444b90d90be73ddbd3372fefa080c2b95c3c9`. Frozen upstream object `e444d165807f489b5c1ab8e4a612c8d09c2e67a2` was resolved from the live repository and was not advanced during the stage.

The exact live updater baseline was SHA-256 `62ef988b251c2c6ed635a97aa9ab1f0e83bb83aa629c932b1e685b66085421d4`; the resume helper was `d1089992261c728f1bad180adcc1c35e2315d5ac8dae60ce22ba09297ad36b38`. `/root/.hermes/scripts/x_update_worker.sh --validate-managed-node` passed with `/root/.hermes/node/bin/node` v22.23.1 and `/root/.hermes/node/bin/npm` 10.9.8.

The accepted FR #9 identity remains head `9db4314ae0ef1e56c9f746113026c113f5b8a551`, reviewed base `4b60979dc188655eb4fb81abf292890147ec2d4c`, 17 changed files, patch SHA-256 `d9ea74e6cb290c980156ddecabd141f43499b793926c8815973e7bda145b2b41`, and stable patch ID `1e45aa00859923434de44114ac20ca41a488f191`. FR #6 and FR #7 package bytes and all three reviewed carry semantics were unchanged.

## RED

The refreshed artifact assertions were added before candidate regeneration. The focused run failed exactly because the integration manifest still pinned updater baseline `107905496c...` instead of live `62ef988b...`, and because `ACTIVATION_MANIFEST.json` still pinned base `4b60979d...` instead of frozen `e444d165...`: `2 failed in 0.04s`. No generic manager change was required; its SHA-256 remains `0c329b646ede5a5a331da3f58f0db61a570e622b36a9183c1cf429373b22ac18`.

## GREEN

```text
/usr/local/lib/hermes-agent/venv/bin/python -m pytest -q tests
49 passed in 15.30s

# Current-live-shape reconcile, workspace-local dependency copy
FR #6 focused verification: 3 passed in 1.11s
FR #7 focused verification: 1 passed in 0.94s
FR #9 focused verification: 62 passed in 5.85s
Combined FR #6 + FR #7 + FR #9 relevant suite: 117 passed in 33.53s

# Fresh-base reconcile, separate workspace-local dependency copy
FR #6 focused verification: 3 passed in 1.21s
FR #7 focused verification: 1 passed in 0.93s
FR #9 focused verification: 62 passed in 4.70s
Combined FR #6 + FR #7 + FR #9 relevant suite: 117 passed in 13.70s

# Managed-Node WebUI dependency/runtime smoke in disposable clone
node --version: v22.23.1
npm --version: 10.9.8
npm install --no-save --ignore-scripts --no-audit --no-fund: added 69 packages
npm run lint:runtime: exit 0
```

The 49 candidate tests include zero/one/two/future-third carry behavior; all eight three-carry incorporation combinations; all eight retirement subsets; third-position conflict, probe-ambiguity, and verification-failure rollback; tamper, unsafe path/symlink, order, duplicate/missing/extra history, dependency/source rollback, interruption, migration, and idempotence coverage. The contradictory-source regression proves an installed implementation supplied through `PYTHONPATH` cannot override the selected checkout.

## Exact disposable reconciliation evidence

The current-live-shape transaction began at exact existing FR #6 commit `34b444b90d90be73ddbd3372fefa080c2b95c3c9` (stable patch ID `e2832f2cc14e2efb5f95ef796b71debb87f67b6a`) and prepared against frozen base `e444d165807f489b5c1ab8e4a612c8d09c2e67a2`, reporting `existing_carries=[fr6-origin-notification-routing]`. After the simulated stock reset to that base, reconciliation returned all three carries as `carried`, `publish_eligible=true`, clean tree, exactly three local commits, the exact 29-file carry union, and head `279dc68030a5075528916201e0ca3d3e962d2c99`. Two consecutive audits were byte-identical clean classifications, and repeated reconcile returned the identical result.

A separate fresh reconciliation prepared directly at `e444d165...` with no existing carries and returned all three as `carried`, `publish_eligible=true`, clean tree, exactly three local commits, and head `872944b83289fb0f1081025ee9e961cbe4aab658`. Its repeated audits and reconcile were identical. The resulting three-commit mail patch series is `candidate/fr12-composed.patch-series`. The upstream change overlaps FR #9 at `tui_gateway/server.py`, but exact patch application, checkout-bound probes, focused verification, combined verification, clean history, and final file accounting all converged without conflict or ambiguity.

## Deliberately skipped / limitations

- The complete Hermes test suite was not run; both frozen-base shapes ran every member's focused checks plus the combined 117-test relevant suite, and all 49 external candidate tests were run.
- `git diff --check` passed for the complete candidate, including the regenerated immutable mail patch series.
- No stock/live update, candidate activation, live dependency installation, service/timer mutation, restart, production canary, push, PR mutation, or remote publication was performed. Disposable dependency writes were confined to workspace-local copies; no symlink/shared dependency target was used.
- The prior failed activation remains preserved separately and unchanged at `/root/.hermes/backups/carry-set/activation-20260731T220510Z`; this refresh did not execute from or mutate it.
- Production activation and restart remain false and require separate current authorization plus independent QA and Panoramix acceptance.

## Durable rollback retention remediation

The remediation began from clean candidate revision `a3c80f30cdba45a420d2bab25ef509e477516688`. RED added success-retention, post-success/restart rollback, snapshot/transaction identity mismatch, repeated reconcile, exact final-acceptance authority, idempotent finalization, and interrupted authorized-cleanup-resume checks. The focused run failed `3 failed, 1 passed` because successful reconcile deleted `venv.snapshot` and the backup ref and exposed no transaction/rollback lifecycle identity.

GREEN introduces schema-3 transaction binding and complete snapshot identity, retains and re-verifies the dependency snapshot and source ref on success, keeps explicit rollback available after restart, and separates cleanup into an authority-gated, resumable, idempotent `finalize` transition. The candidate tests now cover success-path retention, post-success rollback, idempotent success, failure rollback, exact identity failures, and cleanup only after the exact `Panoramix-final-acceptance:<transaction_id>` acknowledgement. This candidate stage did not read, repair, or mutate either preserved live activation directory.

Final remediation regression: `python3 -m pytest -q tests` passed `54 passed in 17.63s`; Python compilation and candidate worker shell syntax passed; `sha256sum -c CHECKSUMS.sha256` passed all 24 entries; and `git diff --check` passed.

## Finalize crash-resumption and metadata-identity remediation

This remediation began from exact clean candidate `906f6ecc7f66d588092a04892d9a09590c54776e` (base `a3c80f30cdba45a420d2bab25ef509e477516688`). RED replaced the whole-snapshot-disappeared simulation with an interruption after one tombstoned child is deleted and added mtime, xattr, and uid/gid mutation probes. The focused run failed all four cases in `1.83s`: finalize ignored the interruption injection and each metadata mutation was incorrectly accepted by rollback.

GREEN atomically renames the identity-verified snapshot to transaction-local `venv.snapshot.cleanup`, persists cleanup start before recursive deletion, and permits identity-free resumption only after that durable transition. Unmarked missing/pre-existing tombstone states, simultaneous snapshot/tombstone states, and pre-start tombstone tampering fail closed. Snapshot identity now covers object kind, content/size, symlink target, mode, uid/gid, nanosecond mtime, hard-link topology, and every xattr name/value. Atime and kernel ctime are explicitly excluded from the rollback contract because the former is inspection-sensitive and the latter cannot be restored.

Focused GREEN: `python3 -m pytest -q tests/test_carry_set_manager.py -k 'finalization or snapshot_metadata'` passed `8 passed, 48 deselected in 3.96s`, including hard-link topology replacement. Full candidate GREEN: `python3 -m pytest -q tests` passed `60 passed in 21.01s`.
