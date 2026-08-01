# FR #15 release qualification harness

Status: local candidate only. This harness does not install, activate, restart, deploy, publish, fetch from a network remote, or mutate protected Hermes source.

## Purpose

`bin/fr15_qualify_release.py` qualifies the immutable FR #12 ordered carry manager in newly created disposable Git repositories. The matrix is pinned in `config/fr15/test-matrix.yaml` (JSON-compatible YAML, parsed with the Python standard library). Every Git remote created by the harness is an absolute local filesystem path, and every managed Git subprocess receives `GIT_ALLOW_PROTOCOL=file`.

The matrix exercises:

1. clean upstream advance;
2. exact 3-ahead/17-behind divergence before simulated stock reset and ordered replay;
3. c1 -> c2 -> c3 replay order;
4. independent c2 retirement while c1 and c3 remain active;
5. conflict abort and full source/dependency rollback;
6. dirty-tree rejection;
7. failed verification rejection and rollback;
8. explicit post-success rollback;
9. pinned patch-byte tampering rejection;
10. idempotent reconcile and audit reruns;
11. local-file-only remote enforcement; and
12. an optional outside-workspace sentinel SHA-256 boundary.

Expected classifications are recorded in `fixtures/fr15/qualification/expected-outcomes.json`.

## Run

The workspace must not exist, and its parent directory must already exist without symlink ancestors. The manager and matrix are read-only inputs. The optional sentinel must be an existing regular file outside the disposable workspace.

```bash
cd /root/worktrees/hermes-fr15-qualification
sentinel=$(mktemp /tmp/fr15-outside-sentinel.XXXXXX)
printf 'unchanged\n' > "$sentinel"
python3 bin/fr15_qualify_release.py \
  --workspace /tmp/fr15-qualification-run \
  --manager bin/carry_set_manager.py \
  --matrix config/fr15/test-matrix.yaml \
  --outside-sentinel "$sentinel" \
  > /tmp/fr15-qualification-report.json
```

A passing report has `status: passed`, `scenario_count: 12`, each scenario marked `passed`, and `network_policy: local-file-remotes-only`. The report includes the exact manager and matrix SHA-256 identities.

## Tests and RED -> GREEN evidence

Initial RED was observed before implementation:

```text
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest tests/fr15/qualification/test_harness.py -v
ModuleNotFoundError: No module named 'fr15'
RED_EXIT=1
```

Final GREEN command:

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest tests/fr15/qualification/test_harness.py -v
```

The focused suite runs the complete 12-scenario matrix twice (direct API and CLI), plus input/boundary rejection tests.

## Safety and rollback notes

- The requested workspace is created with mode `0700`; an existing path is rejected instead of reused or deleted.
- Scenario paths are descendants of that workspace. The harness never deletes the workspace; the operator may inspect it and remove it later.
- The manager remains the system under test and is not copied or modified.
- Conflict and failed-verification scenarios prove automatic restoration to the exact pre-update Git head and dependency snapshot.
- The explicit rollback scenario proves a successful result retains rollback evidence and can restore it after reconcile.
- The harness does not invoke `finalize`, because final acceptance belongs to Panoramix and is outside qualification authority.
- No remote URL, service, timer, updater, live venv, installed script, protected source, or GitHub object is mutated.

To roll back this candidate implementation itself, remove the local branch/worktree through ordinary local Git worktree administration after review. No production rollback is needed because activation is prohibited and was not attempted.
