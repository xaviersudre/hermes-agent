# FR #12 candidate rollback procedure

No production activation occurred in this refresh stage, so there is no new live rollback operation to execute now. The prior failed activation and rollback evidence remains preserved separately and unchanged at `/root/.hermes/backups/carry-set/activation-20260731T220510Z`.

For a future separately authorized activation, allocate one timestamp `TS` and one handle `/root/.hermes/backups/carry-set/activation-$TS`. Before any production mutation, record the prior live HEAD, tree, upstream ref, updater hash, timer enabled/cadence state, and artifact inventory; create `refs/carry-set-activation/pre-$TS` at prior HEAD; make one same-filesystem reflink snapshot of the complete live venv; and copy the pre-activation updater/manager/artifact tree without following symlinks.

Before reconcile success, use the transaction's `rollback` command. It quarantines unexpected untracked evidence, hard-resets to the pinned prior HEAD, atomically swaps the dependency snapshot back, and is idempotent after completion. Failure at the third carry (conflict, incorporation-probe ambiguity, or focused verification failure) rolls back FR #6 and FR #7 changes from the same transaction as well; there is no partially published prefix.

After reconcile success or restart, stop the timer; verify the durable activation handle and backup ref; restore the prior updater/manager/artifacts atomically; reset the checkout to the recorded prior HEAD; atomically replace the venv with the recorded snapshot; prove the tree clean and hashes exact; then perform only separately authorized service restart/canary steps and restore the recorded timer state. Never delete the failed tree, failed venv, logs, transaction state, activation directory, or backup ref before Panoramix final acceptance.

If any backup identity, source object, venv snapshot, updater baseline, managed Node/npm identity, or timer record is missing or mismatched, stop and escalate; do not improvise a reset or dependency reinstall. Rollback must restore the pre-activation managed runtime paths and exact Node 22.23.1/npm 10.9.8 identities rather than selecting OS Node/npm.
