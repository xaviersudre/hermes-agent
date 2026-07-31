# Verification and TDD evidence

## RED

Before `bin/carry_set_manager.py` existed:

```text
python3 -m pytest -q tests/test_carry_set_manager.py::test_zero_one_two_ordered_carries --maxfail=1
1 failed: python could not open bin/carry_set_manager.py (No such file or directory)
```

Before the updater integration artifacts existed:

```text
python3 -m pytest -q tests/test_candidate_artifacts.py::test_worker_patch_is_exact_and_restart_is_after_reconcile --maxfail=1
1 failed: integration/manifest.json did not exist
```

A later migration tracer test failed with `unexpected live history divergence` when an exact carry sequence was behind a newer upstream ref. The history classifier was then changed to validate the merge-base-to-HEAD local sequence while final publication still requires selected-upstream ancestry.

## GREEN

```text
python3 -m pytest -q tests
34 passed in 9.32s

/usr/local/lib/hermes-agent/venv/bin/python -m pytest -q \
  tests/gateway/test_kanban_notifier_apiserver_wake.py \
  tests/hermes_cli/test_kanban_workflows.py
55 passed in 5.23s

bash -n integration/x_update_worker.sh.candidate
exit 0

sha256sum -c CHECKSUMS.sha256
all 21 entries OK
```

The real-package disposable current-base transaction started at `4b60979dc188655eb4fb81abf292890147ec2d4c` and returned `status=succeeded`, both FR #6 and FR #7 as `carried`, `publish_eligible=true`, a clean tree, exactly two ordered local commits, and the exact 12-file union recorded in `candidate/real-reconcile.json`. Two consecutive audits returned byte-equivalent clean classifications, and a repeated reconcile returned the same head and carry statuses.

With an installed-package path deliberately supplied through `PYTHONPATH`, the exact FR #7 probe returned exit 1 against the absent current-base checkout and exit 0 against the composed checkout. A reduced manifest over the composed checkout returned FR #6 `incorporated_upstream` and FR #7 `retired`; its subsequent audit was clean. The manager regression also covers both directions where installed-package behavior contradicts checkout behavior.

## Deliberately skipped / not authorized

- The complete Hermes test suite was not run; the two directly relevant files (55 tests) and the candidate's 34 external-tool tests were run.
- No stock/live update, dependency installation, service/timer mutation, restart, live canary, push, PR mutation, or remote publication was performed.
- The exact reviewed FR #7 PR patch mechanically applies to current `origin/main` (`4b60979dc188655eb4fb81abf292890147ec2d4c`) both directly and after exact FR #6. Mechanical applicability is not semantic incorporation evidence. Production activation remains blocked until the checkout-bound probes, disposable current-base reconcile/audit, focused composed tests, regenerated identities, and this remediation candidate all pass independent QA. No activation or restart was performed.
