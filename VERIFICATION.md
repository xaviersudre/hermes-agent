# Verification and TDD evidence

## FR #9 identity gate

The live GitHub PR API returned title `fix(plugins): isolate profile runtime state`, head `9db4314ae0ef1e56c9f746113026c113f5b8a551`, base `4b60979dc188655eb4fb81abf292890147ec2d4c`, state `open`, and 17 changed files for https://github.com/NousResearch/hermes-agent/pull/75648. The exact base-to-head binary diff has SHA-256 `d9ea74e6cb290c980156ddecabd141f43499b793926c8815973e7bda145b2b41` and stable patch ID `1e45aa00859923434de44114ac20ca41a488f191`.

## RED

Before the FR #9 package and ordered-set entry existed:

```text
python3 -m pytest -q \
  tests/test_candidate_artifacts.py::test_reviewed_carry_provenance_and_order_are_pinned \
  tests/test_candidate_artifacts.py::test_fr9_probe_is_checkout_bound_when_installed_source_contradicts

FAILED test_reviewed_carry_provenance_and_order_are_pinned
AssertionError: right contains one more item: 'fr9-profile-runtime-isolation'
FAILED test_fr9_probe_is_checkout_bound_when_installed_source_contradicts
can't open file 'artifacts/fr9/test_fr9_behavior_probe.py': [Errno 2]
2 failed in 0.07s
```

No generic manager defect appeared: the existing data-only future-third-carry behavior admitted FR #9 without any manager change. The manager SHA-256 remains `0c329b646ede5a5a331da3f58f0db61a570e622b36a9183c1cf429373b22ac18`.

## GREEN

```text
python3 -m pytest -q tests
49 passed in 15.15s

/usr/local/lib/hermes-agent/venv/bin/python -m pytest -q \
  tests/gateway/test_kanban_notifier_apiserver_wake.py \
  tests/hermes_cli/test_kanban_workflows.py
55 passed in 5.41s

/usr/local/lib/hermes-agent/venv/bin/python -m pytest -q \
  tests/agent/test_plugin_provider_registry_profile_scope.py \
  tests/hermes_cli/test_dashboard_auth_plugin_hook.py \
  tests/hermes_cli/test_plugin_profile_scope.py \
  tests/test_model_tools_profile_scope.py \
  tests/tools/test_registry_profile_scope.py \
  tests/tui_gateway/test_profile_plugin_isolation.py
62 passed in 4.71s

# Combined FR #6 + FR #7 + FR #9 relevant suite
117 passed in 9.04s
```

The 49 candidate tests include zero/one/two/future-third carry behavior; all eight three-carry incorporation combinations; all eight retirement subsets; third-position conflict, probe-ambiguity, and verification-failure rollback; tamper, unsafe path/symlink, order, duplicate/missing/extra history, dependency/source rollback, interruption, migration, and idempotence coverage. The contradictory-source regression proves an incorporated implementation supplied through `PYTHONPATH` cannot override an absent selected checkout and records selected-checkout provenance.

## Exact disposable reconciliation evidence

The current-live-shape transaction began at exact existing FR #6 commit `34b444b90d90be73ddbd3372fefa080c2b95c3c9` (stable patch ID `e2832f2cc14e2efb5f95ef796b71debb87f67b6a`) and prepared against current base `4b60979dc188655eb4fb81abf292890147ec2d4c`, reporting `existing_carries=[fr6-origin-notification-routing]`. After the simulated stock update to that base, reconciliation returned all three carries as `carried`, `publish_eligible=true`, clean tree, exactly three local commits, the exact 29-file union, and head `0c459ac0d03e3c56cbd2d5cf437489508f9d21ab`. Their ordered stable patch IDs were FR #6 `e2832f2...`, FR #7 `7e39b68...`, and FR #9 `1e45aa00...`. Two consecutive audits were byte-equivalent clean classifications, and repeated reconcile returned the same head and carry statuses.

A separate fresh reconciliation prepared at exact base `4b60979dc188655eb4fb81abf292890147ec2d4c` with no existing carries and returned all three as `carried`, `publish_eligible=true`, with composed head `701252620d4192439c86e50048f2d5c80b8cff87`. The resulting three-commit mail patch series is `candidate/fr12-composed.patch-series`.

## Deliberately skipped / limitations

- The complete Hermes test suite was not run; the accepted FR #6/FR #7 focused suite (55 tests), reviewed FR #9 focused suite (62 tests), their combined relevant suite (117 tests), and all 49 external candidate tests were run.
- `git diff --check` reports whitespace carried inside the immutable generated mail patch series. `git diff --check -- . ':(exclude)candidate/fr12-composed.patch-series'` passed; the reviewed source bytes and generated series were not rewritten to hide upstream whitespace.
- No stock/live update, candidate activation, dependency installation, service/timer mutation, restart, production canary, push, PR mutation, or remote publication was performed.
- During disposable-venv setup, a file-writing tool followed a test symlink and transiently replaced the managed Python launcher outside the workspace. The launcher was immediately restored from the exact current `python-build-standalone` 3.11.15 release artifact (release `20260728`); `/usr/local/lib/hermes-agent/venv/bin/python` again reports Python 3.11.15, the expected venv prefix, and pytest 8.4.2. No Hermes source, configuration, service, gateway, dependency set, or candidate activation was changed. This incident is disclosed for QA rather than represented as `live mutation=false` without qualification.
- Production activation and restart remain false and require separate current authorization plus independent QA and Panoramix acceptance.
