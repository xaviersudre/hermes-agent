# FR #15 carry candidate format v1

Status: local candidate assembly only. This adapter performs no fetch, push, remote update, protected-source edit, installation, activation, deployment, restart, or service/timer action.

## Purpose

`bin/fr15_carry_assemble.py` is the versioned successor/adapter for immutable FR #12 schema-2 carry artifacts. It reads the FR #12 set manifest, registry, member manifests, patches, and checkout-bound probes without rewriting any of them. It assembles a local candidate in a disposable Git checkout and emits `fr15-carry-candidate/v1` evidence.

Example:

```bash
python3 bin/fr15_carry_assemble.py \
  --repo /absolute/disposable/checkout \
  --source-repo /absolute/repo-containing-reviewed-source-objects \
  --artifact-dir /root/worktrees/hermes-fr12-carry-manager/artifacts \
  --set-manifest carry-set.json \
  --set-sha256 <exact-sha256-of-carry-set.json> \
  --upstream-ref <immutable-local-base-commit> \
  --output-dir /absolute/disposable/candidate-evidence
```

All paths are resolved and recorded. `--source-repo` must already contain every exact `source_base` and `source_commit` object named by the immutable FR #12 member manifests; the adapter never fetches missing objects.

## Fail-closed validation

Before creating a rollback ref or changing the checkout, the adapter requires:

- a clean Git checkout containing no tracked, untracked, or ignored worktree residue, and a separate local source-object repository;
- the exact caller-pinned set SHA-256;
- schema-2 set/member shapes with no missing or extra fields;
- unique registry identities and an order containing every registry member exactly once;
- the ordered membership SHA-256 and every member-manifest SHA-256;
- safe, non-symlink manifest, patch, and probe paths;
- exact patch/probe SHA-256 values and stable patch IDs;
- sorted, unique, safe `allowed_files`, exactly equal to patch scope;
- both reviewed source objects, `source_base` ancestry of `source_commit`, and patch bytes exactly equal to the binary source-range diff;
- checkout ancestry from the selected immutable upstream;
- no unknown, duplicate, reversed, or partial local commit prefix.

Probe commands must invoke the selected Python, reference the exact checksummed `probe_file` once, and cannot use inline code. They run with the selected checkout as `cwd` and a sterile process environment: `PYTHONPATH` is forced to that checkout; user site and bytecode writes are disabled; HOME, XDG cache/config, and temporary paths are fresh command-local directories outside the checkout; global/system Git configuration and ambient Git/host identity are replaced by fixed local-only values; Git transport is restricted to `file`; and Python AF_INET/AF_INET6 socket construction is denied before the socket syscall. Pytest's standard cache provider is disabled. The immutable FR #12 gateway guard's required `.pytest-cache` path is redirected through an assembler-owned temporary symlink to command-local storage outside the checkout; the symlink must remain exact and is removed before state comparison. Exit 0 is `incorporated`; exit 1 is `absent`; every other exit is `ambiguous` and aborts. HEAD, tracked/untracked/ignored status, refs, and local Git configuration are compared before and after every probe and verification command; mutation aborts and rolls the candidate checkout back, including removal of newly created ignored residue. Replacement or removal of the temporary cache redirect is itself treated as mutation. An absent patch must pass `git apply --check`; otherwise it is a conflict and aborts. Verification commands run after each carry, followed by combined verification.

## Candidate manifest

On success, `OUTPUT/candidate-manifest.json` contains:

- `schema: 1` and `format: fr15-carry-candidate/v1`;
- exact checkout, source repository, FR #12 manifest, set and membership identities;
- immutable upstream, initial HEAD, and candidate HEAD;
- ordered per-carry source, patch, scope, probe, classification, outcome, and commit evidence;
- `checkout_bound_probes: true` and `remote_operations: false`;
- a deterministic transaction ID and rollback handle.

`candidate-manifest.json.sha256` pins the manifest bytes. Both files are exclusively created, fsynced, chmod 0444, and enclosed by a chmod 0555 evidence directory only after all checks pass. If the output directory already exists, both files, their exact schema, their checksum and modes, every input/carry/transaction binding, the candidate HEAD, and the rollback ref must match. The full `upstream..candidate_head` commit sequence must also equal, in order, exactly the recorded existing and newly applied carry commits; no extra, reordered, omitted, merged, or differently parented commit is accepted. Only then is the exact recorded manifest returned unchanged. Partial, altered, writable, rebound, stale, or incompletely accounted output fails closed.

## Determinism and idempotence

Applied carries use fixed local author/committer identity and deterministic per-order timestamps. Given the same Git objects, checkout path, immutable input bytes, and base, the candidate commits, transaction ID, manifest, and rollback ref are reproducible. Re-running against the completed checkout/output returns the byte-identical existing manifest and does not create commits or rewrite evidence.

The checkout path is intentionally included in the transaction and manifest because probes and the rollback handle are checkout-bound. For path-independent comparison, compare the ordered source/patch/scope identities and resulting tree; do not treat a manifest from one checkout as authority for another.

## Rollback handle and failure behavior

Before applying the first absent carry, the adapter creates:

```text
refs/fr15-carry-rollback/<deterministic-transaction-id>
```

The ref points to the exact initial HEAD and is recorded as `rollback_handle.kind = git-ref`. It is retained after success. A caller can restore the local candidate checkout with:

```bash
git reset --hard <rollback_handle.commit>
```

That command is an operator action and is not run automatically after a successful assembly.

If ambiguity, conflict, verification failure, interruption, manifest-write failure, or any other exception occurs after the ref is created, the adapter restores the exact pre-transaction HEAD attachment, commit, refs, local Git configuration bytes/mode, index, and tracked/untracked/ignored worktree, and removes any partial candidate output it created. This also removes refs, configuration changes, or ignored residue created by a command whose mutation was detected. Input dirtiness (including any pre-existing ignored content), invalid ancestry, tampering, partial artifacts, and unknown history are rejected before mutation. Untracked and ignored input are rejected up front, so rollback never silently deletes pre-existing user files.

The rollback handle covers only the disposable Git candidate checkout. It is not a production rollback, deployment authorization, activation record, dependency snapshot, or permission to mutate protected Hermes source.
