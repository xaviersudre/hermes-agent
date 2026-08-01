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
)

MATRIX = ROOT / "config" / "fr15" / "test-matrix.yaml"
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
            ReleaseQualificationHarness(workspace, ROOT / "bin" / "carry_set_manager.py", MATRIX, sentinel)

    def test_harness_rejects_nonlocal_manager_and_matrix_paths(self):
        missing = self.tmp / "missing"
        with self.assertRaisesRegex(QualificationError, "manager"):
            ReleaseQualificationHarness(self.tmp / "sandbox", missing, MATRIX)
        with self.assertRaisesRegex(QualificationError, "matrix"):
            ReleaseQualificationHarness(self.tmp / "sandbox", ROOT / "bin" / "carry_set_manager.py", missing)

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
            )

    def test_harness_rejects_missing_workspace_parent(self):
        with self.assertRaisesRegex(QualificationError, "parent"):
            ReleaseQualificationHarness(
                self.tmp / "missing-parent" / "sandbox",
                ROOT / "bin" / "carry_set_manager.py",
                MATRIX,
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
        ]
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
        first = subprocess.run(cmd, text=True, capture_output=True, env=env)
        self.assertEqual(first.returncode, 0, first.stderr)
        report = json.loads(first.stdout)
        self.assertEqual(report["status"], "passed")
        second = subprocess.run(cmd, text=True, capture_output=True, env=env)
        self.assertNotEqual(second.returncode, 0)
        self.assertIn("workspace already exists", second.stderr)


if __name__ == "__main__":
    unittest.main()
