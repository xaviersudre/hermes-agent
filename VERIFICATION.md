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
32 passed in 8.79s

/usr/local/lib/hermes-agent/venv/bin/python -m pytest -q \
  tests/gateway/test_kanban_notifier_apiserver_wake.py \
  tests/hermes_cli/test_kanban_workflows.py
55 passed in 5.59s

bash -n integration/x_update_worker.sh.candidate
exit 0

sha256sum -c CHECKSUMS.sha256
all 20 entries OK
```

The real-package disposable transaction returned `status=succeeded`, both FR #6 and FR #7 as `carried`, `publish_eligible=true`, a clean tree, exactly two ordered local commits, and the exact 12-file union recorded in `candidate/real-reconcile.json`.

## Deliberately skipped / not authorized

- The complete Hermes test suite was not run; the two directly relevant files (55 tests) and the candidate's 32 external-tool tests were run.
- No stock/live update, dependency installation, service/timer mutation, restart, live canary, push, PR mutation, or remote publication was performed.
- The exact reviewed FR #7 PR patch does not apply to current `origin/main` (`4b60979dc188655eb4fb81abf292890147ec2d4c`); its reviewed base is `126ff7071b6b755055879648f4e859b3187d0fac`. The immutable composition therefore proves the exact carries at the reviewed pinned base. Production activation must remain blocked until a current-base FR #7 rebase has its new patch identity independently reviewed and the set manifest is regenerated/re-QA'd, or until a selected upstream revision behaviorally incorporates FR #7.
