# FR #12 ordered transactional carry-set manager — candidate runbook

Status: CANDIDATE ONLY. No live installation, updater, service, timer, gateway, WebUI, dependency environment, or remote was changed.

## Immutable identities

- Selected composition base: `4b60979dc188655eb4fb81abf292890147ec2d4c`.
- FR #6 reviewed head: `d8da4ea335eff3e4474f64904b6a8acdd05a31ff`; reviewed base `4a798f4bce29302c9e981c877753e083f80fe533`; PR https://github.com/NousResearch/hermes-agent/pull/75040.
- FR #6 patch SHA-256: `678be1a0166dc2b8aedd8157e21c10d67aef01f4bab2c446bb71bc080e03af7a`; stable patch ID `e2832f2cc14e2efb5f95ef796b71debb87f67b6a` (byte-identical to the approved live artifact).
- FR #7 reviewed PR head: `d4433af5d913ec8ff779af376b072852bb5abf05`; reviewed PR base `126ff7071b6b755055879648f4e859b3187d0fac`; PR https://github.com/NousResearch/hermes-agent/pull/75281.
- FR #7 package is the complete eight-commit reviewed PR diff from that base to that head, not merely the final corrective commit. Its patch SHA-256 and stable patch ID are pinned in `artifacts/fr7-manifest.json`.
- FR #9 reviewed head: `9db4314ae0ef1e56c9f746113026c113f5b8a551`; reviewed base `4b60979dc188655eb4fb81abf292890147ec2d4c`; PR https://github.com/NousResearch/hermes-agent/pull/75648. Its complete 17-file reviewed diff, SHA-256, stable patch ID, sorted allowlist, focused tests, and checkout-bound behavior probe are pinned in `artifacts/fr9-manifest.json`.
- Active order: FR #6, then FR #7, then FR #9. `artifacts/carry-set.json` separately pins ordered membership and every member-manifest digest. No FR9-specific manager branch or hook exists.

## Layout

- `bin/carry_set_manager.py`: generic manager; adding an ordinary carry requires only a patch, probe, member manifest, and set-manifest update.
- `artifacts/`: immutable carry packages and the ordered set manifest.
- `integration/`: exact candidate diff against the current live `x_update_worker.sh` baseline.
- `candidate/fr12-composed.patch-series`: immutable three-commit mail patch series produced by the manager over the pinned base.
- `ACTIVATION_MANIFEST.json`: candidate identities and explicit non-activation record.
- `ROLLBACK.md`: pre-activation snapshot and rollback procedure.
- `tests/`: deterministic temporary-repository failure injection and artifact/integration tests.

## Transaction contract

`prepare` validates the set digest, membership digest, member digests, patch/probe bytes, stable patch IDs, sorted scope allowlists, commands, retirement predicates, symlink/path safety, clean tree, and exact existing carry history before creating one source backup ref and one complete dependency snapshot.

After the separately invoked stock updater, `reconcile` evaluates active carries in order. Probe exit 0 means unambiguously incorporated; exit 1 means absent and permits exact patch application; any other exit is ambiguous and fails closed. Each applied carry gets one commit, then focused verification runs. Combined tests and exact final history/file accounting gate `publish_eligible=true`. Conflict, verification failure, ambiguity, dirtiness, tampering, interruption, or accounting failure restores the single prior source/dependency snapshot and preserves state/log/evidence.

The registry remains complete when a carry is retired; removing it only from `order`, recomputing membership, and independently reviewing the reduced candidate reports it as `retired`. PR merge/closure alone is never a retirement predicate.

## Candidate verification

```bash
cd /root/worktrees/hermes-fr12-carry-manager
python3 -m pytest -q tests
bash -n integration/x_update_worker.sh.candidate
sha256sum -c CHECKSUMS.sha256
```

The real-package canaries use disposable checkouts and a non-production dependency wrapper. The current-live-shape path begins at the stock parent plus exact FR #6, records FR #6 as existing, simulates the stock update to the pinned current base, then must return all three carries as `carried`, `publish_eligible: true`, a clean tree, three ordered commits, and the exact 29-file union. A separate fresh-base path must produce the same classifications from `4b60979d`.

## Separately authorized activation outline (not executed)

1. Stop the update timer only under exact production authorization and record its enabled/cadence state.
2. Refuse activation unless the live updater baseline, candidate commit, manager, set manifest, member manifests, patches, probes, and integration patch match `CHECKSUMS.sha256` and `ACTIVATION_MANIFEST.json`.
3. Prove the current live history is either upstream/behind or an exact ordered subsequence of pinned carries; the current FR6-only migration must retain patch SHA and stable patch ID, and the post-update reconciliation must account for FR #6 -> FR #7 -> FR #9.
4. Create one timestamped rollback directory and backup ref exactly as specified in `ROLLBACK.md`; snapshot source and the complete venv once.
5. Install candidate external artifacts atomically, run `validate-artifacts`, then `prepare`; invoke the stock updater once; on any nonzero result invoke `rollback` and do not restart.
6. Require `reconcile` status `succeeded`, all carry statuses allowed, `publish_eligible=true`, combined tests green, clean tree, and exact accounting.
7. Only then install the reviewed worker integration and perform separately authorized restarts/canaries. Restore the original timer state. Panoramix retains final acceptance.
