# FR15 fork synchronization controller

Status: local candidate construction only. This controller does not fetch, push, publish, install, activate, restart, or mutate the supplied upstream checkout.

## Contract

`bin/fr15_sync_fork.py` freezes one caller-supplied local Git checkout at one explicit 40-hex commit. The checkout must be clean (including ignored content), its `HEAD` must equal `--upstream-sha`, and that exact commit object must resolve locally. Before creating the state directory, lock, work checkout, evidence, or quarantine, the controller resolves `--state-dir` and `--upstream-checkout` and refuses equal or ancestor/descendant overlap in either direction, including overlap through symlinked path components. The same checkout identity and tree are rechecked before any candidate decision is recorded.

The controller creates a no-hardlink disposable clone under `--state-dir`, removes its remote, checks out the frozen SHA detached, and calls the existing `lib.fr15.carry.CarryAssembler` API. That engine validates the pinned carry-set and member hashes, runs each checksummed incorporation probe against the disposable checkout, carries only behavior classified absent, verifies the resulting checkout, and emits its immutable candidate manifest. Probe exit 0 means incorporated; exit 1 means absent; every other exit is ambiguous and fails closed. Patch conflicts and verification failures also fail closed.

No moving branch, tag, remote-tracking ref, configured remote URL, or prior successful run substitutes for the explicit upstream SHA. Synchronization and carry subprocesses invoke the trusted `/usr/bin/git` executable with a fixed `/usr/bin:/bin` path and a fresh environment rather than inheriting caller state. They allow only the local `file` protocol; disable ambient global/system configuration, hooks, fsmonitor, templates, replacement refs, grafts, pagers, and prompts; and never invoke fetch or push.

## Identity, deduplication, and quarantine

The synchronization identity is SHA-256 over canonical JSON containing exactly:

- schema 1;
- `upstream_sha`;
- `carry_set_sha256`.

The pinned carry-set digest transitively identifies its ordered membership digest and member manifests. A successful decision is stored at `STATE/candidates/IDENTITY.json`; its disposable checkout and carry-engine evidence remain at `STATE/work/IDENTITY/`. A repeat run revalidates the immutable decision, candidate history, carry manifest, checkout-bound incorporated probes, and all exact bindings before returning the same JSON without rewriting it.

Carry validation, probe ambiguity, conflict, or verification errors create one immutable `STATE/quarantine/IDENTITY.json`. A repeat of that exact upstream/carry-set identity refuses without rebuilding or rewriting quarantine evidence. Candidate and quarantine decisions for the same identity are a fail-closed collision.

A successful decision validates against `schemas/fr15/sync-state.schema.json`. It records the frozen upstream commit/tree, ordered carry membership, independently incorporated names, still-needed names, candidate commit/tree, immutable carry manifest and digest, disposable checkout, `checkout_bound_probes: true`, and `network_operations: false`.

## Example

```bash
python bin/fr15_sync_fork.py \
  --upstream-checkout /absolute/local/upstream-checkout \
  --upstream-sha 0123456789abcdef0123456789abcdef01234567 \
  --source-repo /absolute/local/carry-source-repository \
  --artifact-dir /absolute/local/fr15-artifacts \
  --set-manifest carry-set.json \
  --set-sha256 <64-hex-pinned-digest> \
  --state-dir /absolute/local/disposable-sync-state \
  --policy config/fr15/sync-policy.json \
  --python /absolute/path/to/python
```

Exit 0 emits the candidate decision as one JSON object. Exit 2 emits a refusal on stderr. The candidate is local evidence only: independent QA and Panoramix acceptance remain required, and this command provides no remote publication or protected-source authority.

## Verification

Focused tests use real disposable Git repositories and cover exact upstream freezing, checkout-bound incorporated/absent selection, deterministic candidate identity, repeat-run deduplication, conflict quarantine, ambiguous-probe quarantine, schema validation, hostile caller `PATH` and Git execution configuration, replacement refs and grafts, a configured HTTPS remote that remains unused, and preservation of the supplied upstream checkout and outside-state sentinels.
