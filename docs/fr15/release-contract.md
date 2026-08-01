# FR #15 release contract and baseline freeze

Status: BASELINE ONLY. This contract creates no release candidate, stable release, activation authority, deployment, or production acceptance.

## Scope and immutable inputs

FR #15 starts from the immutable local FR #12 commit `8efda34753f12cde2aef28948ee9eb95808da278` (tree `36c14e66a0f019741b5df7c7a5600e42c729821c`) in `/root/worktrees/hermes-fr12-carry-manager`. That source worktree is an input and must not be mutated. FR #15 work is isolated on branch `fr15/release-manager` in `/root/worktrees/hermes-fr15-release`.

The frozen FR #12 package is identified by:

- frozen composition base `e444d165807f489b5c1ab8e4a612c8d09c2e67a2`;
- ordered carries `fr6-origin-notification-routing`, `fr7-workflow-skip-cursor-ordering`, then `fr9-profile-runtime-isolation`;
- reviewed heads `d8da4ea335eff3e4474f64904b6a8acdd05a31ff`, `d4433af5d913ec8ff779af376b072852bb5abf05`, and `9db4314ae0ef1e56c9f746113026c113f5b8a551`;
- carry-set manifest SHA-256 `d24a16bb8d3b5eda0bdf61b6c69cba5d859b2bf61a65f25878a3e66822305d2b`;
- composed mail series SHA-256 `3553dde413c6565ddc627b7c874604adce19dbccebf6f635d22d5bb335cafa79`, with composition head `872944b83289fb0f1081025ee9e961cbe4aab658`;
- generic manager SHA-256 `4df9cb347bb43a4c9e4ac921f2fd22a2d9643a2508aac9d1873a37695b43809b`;
- worker integration manifest SHA-256 `5bcf393be9636b89496c078c01f2d5e1912fc7be22a22731eefc5bb7179e5c95` and candidate worker SHA-256 `36579b147977f3f831f9c9dd06ff6efaf0e6c5fd40d2cdb3ba8db6ffa9691b44`;
- managed runtime `/root/.hermes/node/bin/node` 22.23.1 and `/root/.hermes/node/bin/npm` 10.9.8.

Every later release state must preserve these identities exactly or fail closed. A moving branch, tag, PR, remote-tracking ref, pathname, or successful prior run is not an identity substitute.

## Frozen live observation and repository topology

The exact task-supplied live observation is protected Hermes checkout commit `cd5e15ef9f82bb61e48692a1ac7ff4c5110c2d52`, on local `main`, observed as 3 commits ahead of and 17 commits behind the then-cached `origin/main`. These counts are historical observation evidence, not a command to fetch, reset, merge, rebase, or update. A later read-only recheck may see different behind/ahead counts as cached remote refs move; it must not rewrite this baseline.

Repository topology at the observed checkout:

- `origin`: `https://github.com/NousResearch/hermes-agent.git`; local `main` tracks `origin/main`;
- `fork`: `https://github.com/xaviersudre/hermes-agent.git`; feature publication, if separately authorized, belongs here rather than changing the meaning of `origin`.

This topology conveys no network mutation authority. Fetch, push, branch/tag creation on a remote, issue creation, and pull-request creation are all separate actions.

## Release states and authority barriers

State transitions are monotonic except the explicit rollback transition. Each non-baseline document contains exactly one immutable `candidate.commit`. QA, stable acceptance, and activation authorization deliberately contain no second candidate-identity field: their evidence is structurally scoped to that sole candidate, and `additionalProperties: false` rejects attempts to name a different QA or authorization candidate.

1. `baseline`: this contract and fixture only. No candidate or authority exists.
2. `candidate`: x_builder may create one local immutable candidate commit from the exact baseline. Candidate status permits local deterministic verification only. It does not permit stable designation, publication, installation, activation, or restart. Independent QA must review the exact commit.
3. `stable`: requires named independent QA `PASS` and Panoramix acceptance in the state containing the sole exact candidate. A builder commit, self-test, QA of another commit, a duplicate candidate field, or transport identity cannot make a candidate stable.
4. `activation_authorized`: requires stable state plus Xavier's explicit, current authorization structurally scoped to the sole candidate. The authorization must have a non-placeholder `xavier-fr15-<UTC>-<nonce>` identity whose UTC fields are in range with a nonzero four-digit year and whose 16–64-hex nonce is not all zero, protected target `/usr/local/lib/hermes-agent`, and exactly the actions `install_candidate`, `activate_candidate`, `restart_hermes_gateway`, and `restart_hermes_webui`; missing, reordered, additional, or substituted actions fail closed. Before mutation, a strong `fr15-activation-<sha256>` transaction identity and a complete structured rollback handle must capture the backup ref plus pre-activation source, dependency snapshot, updater, manager, and timer-state identities. All-zero transaction, backup-ref, source-commit, or SHA-256 rollback identities are placeholders and fail closed. Stable status alone does not authorize activation.
5. `active`: requires successful execution only within the exact activation authorization, successful required canaries, preserved rollback evidence, named independent post-activation QA, and Panoramix final acceptance. Execution by itself is not final acceptance.
6. `rolled_back`: requires restoration and verification against the pre-activation rollback identity. Rollback does not silently restore stable or active status; a new activation requires a new explicit authorization and evidence cycle.

Any missing, stale, mismatched, placeholder, or ambiguous identity, authorization, QA result, canary, rollback handle, or state transition fails closed. A one-character string, zero or out-of-range authorization UTC, all-zero authorization nonce, all-zero transaction identity, all-zero backup ref, all-zero source commit, or all-zero SHA-256 rollback identity is never valid activation, transaction, or rollback evidence.

## Rollback model

This baseline performs no activation, so it creates no production rollback handle. A separately authorized activation must follow the FR #12 transaction model: capture the prior source object in a durable backup ref; retain an exact complete dependency snapshot; record updater, manager, artifacts, managed runtime, and timer state; bind them to one transaction identity; and preserve failed trees, logs, state, refs, and snapshots. Source and dependency identities must verify before either is changed. A failure at any carry or gate restores the whole transaction, never a partial prefix. Successful reconcile retains rollback evidence until Panoramix accepts the exact transaction and separately gated finalization verifies identities before cleanup.

Rollback must restore the exact pre-activation source and dependency identities. It must not improvise a reset, select OS Node/npm, reinstall dependencies, delete evidence, or infer safety from a clean working tree.

## State invariants

- The schema and fixture are the machine-readable contract; the fixture validates against the schema.
- `baseline_commit`, `baseline_tree`, all FR #12 hashes, carry order, reviewed heads, managed runtime paths/versions, and frozen live observation are immutable.
- A state names exactly one phase and one candidate identity; a candidate identity cannot change in place.
- The state has one candidate identity only. QA and acceptance evidence are scoped to that identity by the enclosing release state; duplicate `qa_candidate_commit` or authorization `candidate_commit` properties are forbidden rather than compared or inferred. Absent authorization is represented as `null`.
- `stable` implies independent QA PASS and Panoramix acceptance.
- `activation_authorized` implies stable plus Xavier's exact current structured authorization for the fixed protected target and complete action set, a strong transaction identity, and a verified structured rollback handle containing all pre-activation identities.
- `active` implies authorized activation, successful canaries, retained rollback availability, independent post-activation QA PASS, and Panoramix final acceptance.
- No state may claim a production action that was not actually performed.
- Protected-source, remote, service, updater, deployment, restart, and publication mutations remain false at this baseline.

## Prohibited actions in this implementation stage

The following are expressly prohibited: editing `/usr/local/lib/hermes-agent`; mutating `/root/worktrees/hermes-fr12-carry-manager`; modifying `/root/.hermes/scripts/x_update_worker.sh`; changing systemd units, services, or timers; installing or activating a candidate; deploying or restarting Hermes/WebUI; fetching, pushing, creating remote branches or tags, publishing, opening issues or pull requests, or otherwise mutating GitHub; rewriting the observed live checkout; deleting or changing rollback evidence; and treating this builder handoff as QA, final acceptance, or production authority.

The baseline release commit changes only the three FR #15 contract, fixture, and schema paths named by its task. This narrowly authorized remediation may additionally change `tests/test_fr15_release_state_schema.py`; no other path may differ. x_builder owns local integration; x_qa independently verifies the immutable handoff; Panoramix alone owns final acceptance.
