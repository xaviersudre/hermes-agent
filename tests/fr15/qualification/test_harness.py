from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "lib"))

from fr15.qualification.harness import (  # noqa: E402
    QualificationError,
    ReleaseQualificationHarness,
    SCENARIOS,
    _run,
)

MATRIX = ROOT / "config" / "fr15" / "test-matrix.yaml"
EXPECTED = ROOT / "fixtures" / "fr15" / "qualification" / "expected-outcomes.json"
CLI = ROOT / "bin" / "fr15_qualify_release.py"


class QualificationHarnessTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.tmp = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_matrix_covers_required_release_risks(self):
        matrix = json.loads(MATRIX.read_text())
        self.assertEqual(matrix["schema"], 1)
        self.assertEqual(matrix["scenarios"], list(SCENARIOS))
        self.assertEqual(
            set(matrix["scenarios"]),
            {
                "clean_upstream_advance",
                "divergence_3_ahead_17_behind",
                "ordered_carry_replay",
                "independent_retirement",
                "conflict_abort",
                "dirty_tree_rejection",
                "failed_test_rejection",
                "rollback",
                "tampering",
                "idempotent_rerun",
                "no_network",
                "outside_sentinel_write_boundary",
            },
        )

    def test_full_qualification_runs_only_in_disposable_workspace(self):
        outside = self.tmp / "outside.sentinel"
        outside.write_text("unchanged\n")
        workspace = self.tmp / "sandbox"
        report = ReleaseQualificationHarness(
            workspace=workspace,
            manager_path=ROOT / "bin" / "carry_set_manager.py",
            matrix_path=MATRIX,
            expected_outcomes_path=EXPECTED,
            outside_sentinel=outside,
        ).run()
        self.assertEqual(report["status"], "passed")
        self.assertEqual(report["scenario_count"], len(SCENARIOS))
        self.assertEqual([item["name"] for item in report["scenarios"]], list(SCENARIOS))
        self.assertTrue(all(item["status"] == "passed" for item in report["scenarios"]))
        self.assertEqual(outside.read_text(), "unchanged\n")
        self.assertEqual(report["network_policy"], "local-file-remotes-only")
        divergence = next(x for x in report["scenarios"] if x["name"] == "divergence_3_ahead_17_behind")
        self.assertEqual(divergence["evidence"]["ahead"], 3)
        self.assertEqual(divergence["evidence"]["behind"], 17)

    def test_harness_rejects_workspace_that_contains_outside_sentinel(self):
        workspace = self.tmp / "sandbox"
        workspace.mkdir()
        sentinel = workspace / "sentinel"
        sentinel.write_text("unchanged\n")
        with self.assertRaisesRegex(QualificationError, "outside sentinel"):
            ReleaseQualificationHarness(
                workspace, ROOT / "bin" / "carry_set_manager.py", MATRIX, EXPECTED, sentinel
            )

    def test_harness_rejects_nonlocal_manager_and_matrix_paths(self):
        missing = self.tmp / "missing"
        with self.assertRaisesRegex(QualificationError, "manager"):
            ReleaseQualificationHarness(self.tmp / "sandbox", missing, MATRIX, EXPECTED)
        with self.assertRaisesRegex(QualificationError, "matrix"):
            ReleaseQualificationHarness(
                self.tmp / "sandbox", ROOT / "bin" / "carry_set_manager.py", missing, EXPECTED
            )

    def test_harness_rejects_symlinked_workspace_ancestor(self):
        real_parent = self.tmp / "real-parent"
        real_parent.mkdir()
        linked_parent = self.tmp / "linked-parent"
        os.symlink(real_parent, linked_parent)
        with self.assertRaisesRegex(QualificationError, "symlink"):
            ReleaseQualificationHarness(
                linked_parent / "sandbox",
                ROOT / "bin" / "carry_set_manager.py",
                MATRIX,
                EXPECTED,
            )

    def test_harness_rejects_missing_workspace_parent(self):
        with self.assertRaisesRegex(QualificationError, "parent"):
            ReleaseQualificationHarness(
                self.tmp / "missing-parent" / "sandbox",
                ROOT / "bin" / "carry_set_manager.py",
                MATRIX,
                EXPECTED,
            )
        self.assertFalse((self.tmp / "missing-parent").exists())

    def test_cli_emits_reproducible_json_and_refuses_existing_workspace(self):
        workspace = self.tmp / "qualification"
        cmd = [
            sys.executable,
            str(CLI),
            "--workspace",
            str(workspace),
            "--manager",
            str(ROOT / "bin" / "carry_set_manager.py"),
            "--matrix",
            str(MATRIX),
            "--expected-outcomes",
            str(EXPECTED),
        ]
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
        first = subprocess.run(cmd, text=True, capture_output=True, env=env)
        self.assertEqual(first.returncode, 0, first.stderr)
        report = json.loads(first.stdout)
        self.assertEqual(report["status"], "passed")
        second = subprocess.run(cmd, text=True, capture_output=True, env=env)
        self.assertNotEqual(second.returncode, 0)
        self.assertIn("workspace already exists", second.stderr)

    def test_hostile_ambient_git_config_and_hooks_are_ignored(self):
        hooks = self.tmp / "hooks"
        hooks.mkdir()
        marker = self.tmp / "outside-marker"
        hook = hooks / "post-commit"
        hook.write_text("#!/bin/sh\nprintf 'escaped\\n' >> \"$QA_OUTSIDE_MARKER\"\n")
        hook.chmod(0o755)
        hostile = self.tmp / "hostile.gitconfig"
        hostile.write_text("[core]\n\thooksPath = {}\n".format(hooks))
        sentinel = self.tmp / "sentinel"
        sentinel.write_text("unchanged\n")
        workspace = self.tmp / "hostile-sandbox"
        env = {
            **os.environ,
            "GIT_CONFIG_GLOBAL": str(hostile),
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "alias.status",
            "GIT_CONFIG_VALUE_0": "!sh -c 'printf alias >> $QA_OUTSIDE_MARKER'",
            "QA_OUTSIDE_MARKER": str(marker),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        completed = subprocess.run(
            [
                sys.executable,
                str(CLI),
                "--workspace",
                str(workspace),
                "--manager",
                str(ROOT / "bin" / "carry_set_manager.py"),
                "--matrix",
                str(MATRIX),
                "--expected-outcomes",
                str(EXPECTED),
                "--outside-sentinel",
                str(sentinel),
            ],
            text=True,
            capture_output=True,
            env=env,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertFalse(marker.exists(), "ambient Git hook or alias executed")
        self.assertEqual(sentinel.read_text(), "unchanged\n")

    def test_expected_outcomes_tampering_is_rejected_before_workspace_creation(self):
        tampered = self.tmp / "expected.json"
        value = json.loads(EXPECTED.read_text())
        value["expected"]["conflict_abort"] = "tampered"
        tampered.write_text(json.dumps(value))
        workspace = self.tmp / "sandbox"
        with self.assertRaisesRegex(QualificationError, "expected outcomes"):
            ReleaseQualificationHarness(
                workspace, ROOT / "bin" / "carry_set_manager.py", MATRIX, tampered
            )
        self.assertFalse(workspace.exists())

    def test_invalid_outside_sentinels_fail_closed_before_workspace_creation(self):
        missing = self.tmp / "missing"
        directory = self.tmp / "directory"
        directory.mkdir()
        target = self.tmp / "target"
        target.write_text("target\n")
        symlink = self.tmp / "symlink"
        symlink.symlink_to(target)
        fifo = self.tmp / "fifo"
        os.mkfifo(fifo)
        for sentinel in (missing, directory, symlink, fifo):
            workspace = self.tmp / ("workspace-" + sentinel.name)
            with self.subTest(sentinel=sentinel.name):
                with self.assertRaisesRegex(QualificationError, "outside sentinel"):
                    ReleaseQualificationHarness(
                        workspace,
                        ROOT / "bin" / "carry_set_manager.py",
                        MATRIX,
                        EXPECTED,
                        sentinel,
                    )
                self.assertFalse(workspace.exists())

    def test_sanitized_child_environment_uses_sterile_git_identity(self):
        hostile = {
            "EMAIL": "hostile@outside.invalid",
            "GIT_AUTHOR_NAME": "hostile-author",
            "GIT_AUTHOR_EMAIL": "hostile-author@outside.invalid",
            "GIT_COMMITTER_NAME": "hostile-committer",
            "GIT_COMMITTER_EMAIL": "hostile-committer@outside.invalid",
        }
        script = (
            "import json, os; "
            "print(json.dumps({key: os.environ.get(key) for key in "
            "['EMAIL', 'GIT_AUTHOR_NAME', 'GIT_AUTHOR_EMAIL', "
            "'GIT_COMMITTER_NAME', 'GIT_COMMITTER_EMAIL']}))"
        )
        completed = _run((sys.executable, "-c", script), self.tmp, env=hostile)
        self.assertEqual(
            json.loads(completed.stdout),
            {
                "EMAIL": "qualification@localhost.invalid",
                "GIT_AUTHOR_NAME": "qualification-fixture",
                "GIT_AUTHOR_EMAIL": "qualification@localhost.invalid",
                "GIT_COMMITTER_NAME": "qualification-fixture",
                "GIT_COMMITTER_EMAIL": "qualification@localhost.invalid",
            },
        )

    def test_cli_rejects_dangling_workspace_symlink_without_traceback(self):
        workspace = self.tmp / "dangling-workspace"
        workspace.symlink_to(self.tmp / "missing-target")
        completed = subprocess.run(
            [
                sys.executable,
                str(CLI),
                "--workspace",
                str(workspace),
                "--manager",
                str(ROOT / "bin" / "carry_set_manager.py"),
                "--matrix",
                str(MATRIX),
                "--expected-outcomes",
                str(EXPECTED),
            ],
            text=True,
            capture_output=True,
        )
        self.assertEqual(completed.returncode, 1)
        self.assertIn("workspace already exists", completed.stderr)
        self.assertNotIn("Traceback", completed.stderr)
        self.assertTrue(workspace.is_symlink())
        self.assertFalse(workspace.exists())

    def test_workspace_creation_race_fails_as_controlled_qualification_error(self):
        workspace = self.tmp / "raced-workspace"
        harness = ReleaseQualificationHarness(
            workspace,
            ROOT / "bin" / "carry_set_manager.py",
            MATRIX,
            EXPECTED,
        )
        workspace.symlink_to(self.tmp / "late-missing-target")
        with self.assertRaisesRegex(QualificationError, "workspace"):
            harness.run()
        self.assertTrue(workspace.is_symlink())

    def test_cli_missing_sentinel_is_controlled_and_creates_no_workspace(self):
        workspace = self.tmp / "cli-missing-sentinel-workspace"
        completed = subprocess.run(
            [
                sys.executable,
                str(CLI),
                "--workspace",
                str(workspace),
                "--manager",
                str(ROOT / "bin" / "carry_set_manager.py"),
                "--matrix",
                str(MATRIX),
                "--expected-outcomes",
                str(EXPECTED),
                "--outside-sentinel",
                str(self.tmp / "missing-sentinel"),
            ],
            text=True,
            capture_output=True,
        )
        self.assertEqual(completed.returncode, 1)
        self.assertIn("outside sentinel must be an existing regular file", completed.stderr)
        self.assertNotIn("Traceback", completed.stderr)
        self.assertFalse(workspace.exists())


if __name__ == "__main__":
    unittest.main()
