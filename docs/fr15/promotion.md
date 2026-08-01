# FR15 local stable-fork promotion

`bin/fr15_promote_stable.py` is a local/disposable promotion controller. It moves one existing direct `refs/heads/*` ref in a local bare repository from an exact expected commit to an accepted descendant commit. It does not fetch, push, contact a remote, edit an updater, install software, activate a release, or restart a service.

This is candidate logic only. It is not authorization to mutate GitHub or any production ref.

## Safety model

The controller fails closed unless all of the following are true:

- the repository path is absolute after normalization, contains no symlink component, names a bare Git repository, and has no `remote.*` configuration;
- the request has the exact documented shape and its embedded acceptance document hashes to the separately supplied trusted SHA-256 digest;
- the target is a direct `refs/heads/*` ref at exactly `expected_head`;
- both `expected_head` and `candidate_commit` are raw local commit objects, and the candidate descends from the expected head in the raw object graph; replacement refs and grafts cannot influence either check;
- the deterministic rollback ref does not already exist;
- one `git update-ref --stdin` transaction can create the rollback ref and compare-and-swap the target ref;
- the two refs still contain the exact expected commits after the transaction.

Git runs as `/usr/bin/git` with system/global configuration disabled, a fixed PATH, prompting disabled, and `core.hooksPath=/dev/null`. Only local object/ref commands are used. Configured remotes are rejected before a state or ref mutation.

## Request

The input JSON is exact: additional or missing fields are refused.

```json
{
  "schema_version": 1,
  "promotion_id": "fr15-promotion-20260801-0123456789abcdef",
  "target_ref": "refs/heads/stable",
  "expected_head": "1111111111111111111111111111111111111111",
  "candidate_commit": "2222222222222222222222222222222222222222",
  "acceptance": {
    "schema_version": 1,
    "decision": "accepted",
    "acceptance_id": "fr15-acceptance-20260801-0123456789abcdef",
    "candidate_commit": "2222222222222222222222222222222222222222",
    "evidence_sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
  }
}
```

Compute the trust anchor over canonical JSON (UTF-8, sorted keys, no insignificant whitespace). For example:

```bash
TRUSTED_ACCEPTANCE_SHA256="$({
  python3 -c 'import hashlib,json,sys; v=json.load(sys.stdin)["acceptance"]; print(hashlib.sha256(json.dumps(v,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()).hexdigest())' \
    < request.json
})"
```

Run only against a disposable local bare fork:

```bash
bin/fr15_promote_stable.py \
  --repository /absolute/path/to/disposable-fork.git \
  --state-file /absolute/path/to/promotion-state.json \
  --input-file /absolute/path/to/request.json \
  --trusted-acceptance-sha256 "$TRUSTED_ACCEPTANCE_SHA256"
```

Success prints the machine-readable state and exits 0. Refusal prints one diagnostic to stderr and exits 2.

## Rollback handle

Before changing the stable ref, the same Git ref transaction creates:

```text
refs/fr15/rollback/<promotion_id>
```

That ref points to the exact prior stable head. The controller only uses Git's `create` operation for it; an existing rollback ref causes refusal. The controller never moves or deletes the rollback ref. Restoring the stable ref is intentionally outside this controller and requires a separately authorized workflow.

## Replay and ambiguous outcomes

An exact replay is idempotent only when the durable state is exactly `promoted`, the request is byte-semantically identical under canonical JSON, the target still names the candidate, and the rollback ref still names the prior head. Any mismatch refuses.

The controller writes `prepared` state before the Git transaction and `promoted` state after post-transaction ref verification. A surviving `prepared` state represents an interrupted or otherwise ambiguous operation. It is never silently reconciled or retried. Inspect both refs and route a deliberate remediation; do not delete the state and retry blindly.

A target already at the candidate without matching durable promoted state is also ambiguous and refused. A stale different target is refused as a stale expected head. Post-promotion target or rollback-ref changes are reported as ref tampering.

## State schema

`schemas/fr15/promotion-state.schema.json` describes both durable statuses. Both record `network_operation_performed: false` and `remote_operation_performed: false`.

## Verification

The test suite creates Git commit objects directly in temporary local bare repositories. It covers compare-and-swap promotion, rollback preservation, replay, stale/ambiguous/tampered refs, concurrent target movement, trust-anchor refusal, bare/no-remote restrictions, symlink refusal, CLI behavior, and schema validation:

```bash
python -m pytest tests/fr15/promotion -q
```
