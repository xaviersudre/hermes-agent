# FR #15 local release manager runbook

Status: local implementation only. This tool records validated evidence; it does not fetch, push, create a remote ref, edit protected Hermes source, install, activate, call the updater, change systemd, restart a service, deploy, or contact a network endpoint.

## Immutable boundary

Run only from `/root/worktrees/hermes-fr15-release` on branch `fr15/release-manager`. Candidate manifests are bound to parent `8efda34753f12cde2aef28948ee9eb95808da278`, this branch, and this worktree. The protected source, FR #12 source worktree, installed updater, services/timers, remotes, GitHub, and production are outside this local stage.

The state file is atomically replaced with mode `0600`; each durable replacement fsyncs both the file and containing directory. A sidecar advisory lock serializes discovery and all state transitions so concurrent writers cannot lose an update. Every command requires a unique non-placeholder event ID and an explicit UTC record time. Exact immediate replay is idempotent; reused event IDs with different input fail closed. The runtime revalidates exact top-level and record shapes, contiguous journal sequence numbers, unique event IDs, the allowed transition graph, candidate/evidence digests, and that `current_state` equals the final record.

## Local sequence

Every input is a strict JSON object; extra fields are rejected.

```text
python3 bin/fr15_release_manager.py discover \
  --state-file STATE --input-file candidate.json \
  --event-id fr15-event-discover-<32-nonzero-hex> --recorded-at YYYY-MM-DDTHH:MM:SSZ

python3 bin/fr15_release_manager.py assemble \
  --state-file STATE --input-file assembly.json \
  --event-id fr15-event-assemble-<32-nonzero-hex> --recorded-at YYYY-MM-DDTHH:MM:SSZ

python3 bin/fr15_release_manager.py qualify \
  --state-file STATE --input-file qualification.json \
  --event-id fr15-event-qualify-<32-nonzero-hex> --recorded-at YYYY-MM-DDTHH:MM:SSZ

python3 bin/fr15_release_manager.py candidate-ready \
  --state-file STATE \
  --event-id fr15-event-ready-<32-nonzero-hex> --recorded-at YYYY-MM-DDTHH:MM:SSZ
```

`assembled` requires non-placeholder SHA-256 artifact identities and changed paths restricted to this task's exclusive scope. `qualified` requires candidate-bound checks with exit code zero and a non-placeholder output digest. `candidate_ready` explicitly records that neither remote promotion nor activation occurred.

## Authority barriers and external receipts

`remote-promote`, `activation-ready`, and `active` do not perform their named external action. They only validate and record an external adapter receipt. By default they refuse. Promotion requires all of:

- `--authority-file` containing an exact candidate-bound remote-promotion authority for the fixed fork and action, whose authority-ID UTC exactly equals the promotion record time;
- a trusted authority-document digest supplied independently as `FR15_TRUSTED_REMOTE_AUTHORITY_SHA256`;
- a separate kind-bound token in `FR15_REMOTE_AUTHORITY_TOKEN` whose SHA-256 equals the authority document's `authority_token_sha256`;
- `--input-file` containing a successful response bound to the authority document SHA-256 and exact candidate/ref.

Activation readiness and active recording similarly require an exact candidate-bound activation authority, with authority-ID UTC exactly matching the activation-readiness record time, its independent trust anchor in `FR15_TRUSTED_ACTIVATION_AUTHORITY_SHA256`, fixed protected target/actions, complete non-placeholder rollback handle, and the separately supplied kind-bound `FR15_ACTIVATION_AUTHORITY_TOKEN`. `active` additionally requires a candidate/request-bound successful external response, both canaries passing, and preserved rollback evidence. Tokens are never written to state or accepted on the command line.

Schemas and fixture-only interface examples live under `adapters/fr15/updater-contract/`. Supplying a valid document proves only that evidence matches this local interface; it does not grant this tool network, installation, restart, or production mutation behavior.

## Failure and rollback records

Use `failed` with candidate-bound failure evidence. Use `rolled-back` only from `remote_promoted`, `activation_ready`, `active`, or `failed`, with a verified restoration identity and non-placeholder verification digest. If activation rollback evidence exists, the rollback record must include its exact canonical SHA-256 and restore its recorded pre-activation source commit; local pre-activation failures use a null rollback-handle digest and restore the candidate. These commands record facts supplied by the caller; they do not execute rollback.

Rollback safety for a future separately authorized executor:

1. Preserve the authority-bound backup ref, pre-activation source commit, complete dependency snapshot, installed updater hash, manager hash, and timer-state hash.
2. On any ambiguous or failed activation, stop; do not retry an external mutation.
3. Restore and verify the exact pre-activation identities before recording `rolled_back`.
4. Retain the failed tree, logs, receipt, authority document, and rollback handle for independent QA and Panoramix acceptance.
5. A rollback does not reactivate candidate readiness or authorization; a new external attempt requires a new authority/evidence cycle.

## Verification

```text
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. <pytest-python> -m pytest -q -p no:cacheprovider tests/fr15/release
python3 -m py_compile bin/fr15_release_manager.py lib/fr15/release/manager.py
```

Independent QA must review the immutable commit. Builder tests are not QA, and Panoramix alone owns final acceptance.
