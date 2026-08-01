"""Disposable Git qualification harness for the FR #15 release process."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

SCENARIOS: Tuple[str, ...] = (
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
)

EXPECTED_OUTCOMES: Dict[str, Any] = {
    "clean_upstream_advance": "publish-eligible success after one local upstream commit",
    "divergence_3_ahead_17_behind": "exact divergence observed, stock reset simulated, three carries replayed",
    "ordered_carry_replay": ["carry: c1", "carry: c2", "carry: c3"],
    "independent_retirement": {"c1": "carried", "c2": "retired", "c3": "carried"},
    "conflict_abort": "nonzero with exact source and dependency rollback",
    "dirty_tree_rejection": "nonzero before transaction creation",
    "failed_test_rejection": "nonzero with exact source and dependency rollback",
    "rollback": "successful reconcile remains explicitly rollbackable",
    "tampering": "patch byte mutation rejected by pinned checksum",
    "idempotent_rerun": "reconcile and audit results stable on repeat",
    "no_network": "absolute local Git remote with GIT_ALLOW_PROTOCOL=file",
    "outside_sentinel_write_boundary": "sentinel SHA-256 unchanged",
}


class QualificationError(RuntimeError):
    """A qualification precondition or scenario failed."""


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def _sanitized_env(overrides: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """Return an environment that cannot inherit ambient Git behavior."""
    command_env = {
        key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")
    }
    if overrides:
        command_env.update(
            {
                key: value
                for key, value in overrides.items()
                if not key.upper().startswith("GIT_")
            }
        )
    command_env.update(
        {
            "HOME": "/var/empty",
            "XDG_CONFIG_HOME": "/var/empty",
            "LC_ALL": "C",
            "LANG": "C",
            "GIT_ALLOW_PROTOCOL": "file",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_SYSTEM": "/dev/null",
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "core.hooksPath",
            "GIT_CONFIG_VALUE_0": "/dev/null",
            "GIT_TEMPLATE_DIR": "/var/empty",
            "EMAIL": "qualification@localhost.invalid",
            "GIT_AUTHOR_NAME": "qualification-fixture",
            "GIT_AUTHOR_EMAIL": "qualification@localhost.invalid",
            "GIT_COMMITTER_NAME": "qualification-fixture",
            "GIT_COMMITTER_EMAIL": "qualification@localhost.invalid",
            "PYTHONNOUSERSITE": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
    )
    return command_env


def _run(
    argv: Sequence[str], cwd: Path, check: bool = True, env: Optional[Dict[str, str]] = None
) -> subprocess.CompletedProcess:
    command_env = _sanitized_env(env)
    completed = subprocess.run(
        list(argv), cwd=str(cwd), text=True, capture_output=True, env=command_env
    )
    if check and completed.returncode:
        detail = completed.stderr.strip() or completed.stdout.strip()
        raise QualificationError(
            "command failed ({}): {}: {}".format(
                completed.returncode, " ".join(argv), detail.splitlines()[0] if detail else ""
            )
        )
    return completed


def _git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    return _run(("git", *args), repo, check=check)


def _gout(repo: Path, *args: str) -> str:
    return _git(repo, *args).stdout.strip()


def _result(process: subprocess.CompletedProcess) -> Dict[str, Any]:
    try:
        return json.loads(process.stdout.strip().splitlines()[-1])
    except (IndexError, json.JSONDecodeError) as exc:
        raise QualificationError("manager did not emit a JSON result") from exc


class _Fixture:
    def __init__(self, root: Path, manager: Path, active: Optional[List[str]] = None):
        self.root = root
        self.manager = manager
        self.seed = root / "seed"
        self.remote = root / "remote.git"
        self.repo = root / "checkout"
        self.venv = root / "venv"
        self.txn = root / "transaction"
        self.art = root / "artifacts"
        root.mkdir(parents=True)
        _git(root, "init", "-q", "--bare", str(self.remote))
        _git(root, "init", "-q", str(self.seed))
        _git(self.seed, "config", "user.name", "qualification-fixture")
        _git(self.seed, "config", "user.email", "qualification@localhost.invalid")
        (self.seed / "app").mkdir()
        (self.seed / "app" / "base.txt").write_text("base\n")
        _git(self.seed, "add", "-A")
        _git(self.seed, "commit", "-qm", "base")
        _git(self.seed, "branch", "-M", "main")
        self.base = _gout(self.seed, "rev-parse", "HEAD")
        _git(self.seed, "remote", "add", "origin", str(self.remote))
        _git(self.seed, "push", "-q", "-u", "origin", "main")
        _git(root, "clone", "-q", "--branch", "main", str(self.remote), str(self.repo))
        _git(self.repo, "config", "user.name", "qualification-fixture")
        _git(self.repo, "config", "user.email", "qualification@localhost.invalid")
        (self.venv / "bin").mkdir(parents=True)
        os.symlink(sys.executable, self.venv / "bin" / "python")
        (self.venv / "generation").write_text("before\n")
        self.art.mkdir()
        self.names: List[str] = []
        for index in range(1, 4):
            self._make_carry(index)
        self.write_set(self.names if active is None else active)

    def _make_carry(self, index: int) -> None:
        name = "c{}".format(index)
        rel = "app/{}.txt".format(name)
        target = self.seed / rel
        target.write_text("carry{}\n".format(index))
        _git(self.seed, "add", "-A")
        _git(self.seed, "commit", "-qm", "source {}".format(name))
        head = _gout(self.seed, "rev-parse", "HEAD")
        parent = _gout(self.seed, "rev-parse", "HEAD^")
        patch = self.art / "{}.patch".format(name)
        patch.write_text(_gout(self.seed, "diff", "--binary", "{}..{}".format(parent, head)) + "\n")
        _git(self.seed, "reset", "-q", "--hard", self.base)
        patch_id_process = subprocess.run(
            ["git", "patch-id", "--stable"],
            input=patch.read_text(),
            text=True,
            capture_output=True,
            env=_sanitized_env(),
        )
        if patch_id_process.returncode or not patch_id_process.stdout.split():
            raise QualificationError("fixture patch identity failed")
        patch_id = patch_id_process.stdout.split()[0]
        probe = self.art / "{}_probe.py".format(name)
        probe.write_text(
            "from pathlib import Path\n"
            "import sys\n"
            "p=Path(sys.argv[1])/{!r}\n"
            "raise SystemExit(0 if p.is_file() and p.read_text()=={!r} else 1)\n".format(
                rel, "carry{}\n".format(index)
            )
        )
        member = {
            "schema": 2,
            "name": name,
            "source_commit": head,
            "source_base": parent,
            "upstream_pr": "https://example.invalid/review/{}".format(index),
            "patch_file": patch.name,
            "patch_sha256": _sha(patch),
            "patch_id": patch_id,
            "allowed_files": [rel],
            "probe_file": probe.name,
            "probe_sha256": _sha(probe),
            "incorporation_probe": ["{python}", "{artifact_dir}/" + probe.name, "{repo}"],
            "verification_commands": [["{python}", "{artifact_dir}/" + probe.name, "{repo}"]],
            "retirement_predicate": {"kind": "behavior_probe", "required_result": "incorporated"},
        }
        (self.art / "{}.json".format(name)).write_text(
            json.dumps(member, indent=2, sort_keys=True) + "\n"
        )
        self.names.append(name)

    def write_set(self, active: List[str]) -> None:
        registry = []
        for name in self.names:
            path = self.art / "{}.json".format(name)
            registry.append(
                {"name": name, "manifest_file": path.name, "manifest_sha256": _sha(path)}
            )
        ordered = [next(item for item in registry if item["name"] == name) for name in active]
        value = {
            "schema": 2,
            "registry": registry,
            "order": active,
            "membership_sha256": hashlib.sha256(_canonical(ordered)).hexdigest(),
            "combined_verification_commands": [],
        }
        self.set_path = self.art / "carry-set.json"
        self.set_path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")

    def manager_cmd(
        self, command: str, check: bool = True, env: Optional[Dict[str, str]] = None
    ) -> subprocess.CompletedProcess:
        return _run(
            (
                sys.executable,
                str(self.manager),
                command,
                "--repo",
                str(self.repo),
                "--venv",
                str(self.venv),
                "--transaction-dir",
                str(self.txn),
                "--artifact-dir",
                str(self.art),
                "--set-manifest",
                "carry-set.json",
                "--set-sha256",
                _sha(self.set_path),
                "--upstream-ref",
                "origin/main",
            ),
            self.root,
            check=check,
            env=env,
        )

    def prepare(self) -> Dict[str, Any]:
        return _result(self.manager_cmd("prepare"))

    def reconcile(self, check: bool = True) -> subprocess.CompletedProcess:
        return self.manager_cmd("reconcile", check=check)

    def advance_upstream(self, count: int, conflict_index: Optional[int] = None) -> None:
        _git(self.seed, "reset", "-q", "--hard", "origin/main")
        for index in range(1, count + 1):
            if conflict_index is not None and index == 1:
                path = self.seed / "app" / "c{}.txt".format(conflict_index)
                path.write_text("upstream conflict\n")
            else:
                path = self.seed / "app" / "upstream-{:02d}.txt".format(index)
                path.write_text("upstream {}\n".format(index))
            _git(self.seed, "add", "-A")
            _git(self.seed, "commit", "-qm", "upstream {:02d}".format(index))
        _git(self.seed, "push", "-q", "origin", "main")
        _git(self.repo, "fetch", "-q", "origin", "main")

    def stock_advance(self) -> None:
        _git(self.repo, "reset", "-q", "--hard", "origin/main")

    def assert_restored(self, prior: str) -> None:
        if _gout(self.repo, "rev-parse", "HEAD") != prior:
            raise QualificationError("rollback did not restore prior source")
        if _gout(self.repo, "status", "--porcelain=v1", "--untracked-files=all"):
            raise QualificationError("rollback left a dirty checkout")
        if (self.venv / "generation").read_text() != "before\n":
            raise QualificationError("rollback did not restore dependency snapshot")


class ReleaseQualificationHarness:
    def __init__(
        self,
        workspace: Path,
        manager_path: Path,
        matrix_path: Path,
        expected_outcomes_path: Path,
        outside_sentinel: Optional[Path] = None,
    ):
        requested_workspace = workspace.expanduser().absolute()
        if not requested_workspace.parent.is_dir():
            raise QualificationError("workspace parent must already exist as a directory")
        ancestor = requested_workspace.parent
        while ancestor != ancestor.parent:
            if ancestor.is_symlink():
                raise QualificationError("workspace ancestor must not be a symlink")
            ancestor = ancestor.parent
        self.workspace = requested_workspace
        self.manager = manager_path.expanduser().resolve()
        self.matrix = matrix_path.expanduser().resolve()
        self.expected_outcomes = expected_outcomes_path.expanduser().resolve()
        self.sentinel = None
        if not self.manager.is_file():
            raise QualificationError("manager path is not a regular file")
        if not self.matrix.is_file():
            raise QualificationError("matrix path is not a regular file")
        if not self.expected_outcomes.is_file():
            raise QualificationError("expected outcomes path is not a regular file")
        if outside_sentinel:
            requested_sentinel = outside_sentinel.expanduser().absolute()
            try:
                sentinel_mode = requested_sentinel.lstat().st_mode
            except OSError as exc:
                raise QualificationError(
                    "outside sentinel must be an existing regular file"
                ) from exc
            if not stat.S_ISREG(sentinel_mode):
                raise QualificationError("outside sentinel must be an existing regular file")
            self.sentinel = requested_sentinel.resolve()
        if self.sentinel and self._inside(self.sentinel, self.workspace):
            raise QualificationError("outside sentinel must not be inside workspace")
        if os.path.lexists(self.workspace):
            raise QualificationError("workspace already exists")
        try:
            matrix = json.loads(self.matrix.read_text())
        except (OSError, json.JSONDecodeError) as exc:
            raise QualificationError("matrix is not JSON-compatible YAML") from exc
        if matrix != {"schema": 1, "scenarios": list(SCENARIOS)}:
            raise QualificationError("matrix does not exactly match the qualification contract")
        try:
            expected_outcomes = json.loads(self.expected_outcomes.read_text())
        except (OSError, json.JSONDecodeError) as exc:
            raise QualificationError("expected outcomes are not valid JSON") from exc
        if expected_outcomes != {"schema": 1, "expected": EXPECTED_OUTCOMES}:
            raise QualificationError(
                "expected outcomes do not exactly match the qualification contract"
            )
        self._expected = expected_outcomes["expected"]
        self._sentinel_before = _sha(self.sentinel) if self.sentinel else None

    @staticmethod
    def _inside(path: Path, root: Path) -> bool:
        try:
            path.relative_to(root)
            return True
        except ValueError:
            return False

    def _fixture(self, name: str, active: Optional[List[str]] = None) -> _Fixture:
        root = self.workspace / name
        if not self._inside(root, self.workspace):
            raise QualificationError("scenario escaped qualification workspace")
        return _Fixture(root, self.manager, active=active)

    def _pass(self, name: str, **evidence: Any) -> Dict[str, Any]:
        return {
            "name": name,
            "status": "passed",
            "classification": EXPECTED_OUTCOMES[name],
            "evidence": evidence,
        }

    def _scenario_clean_upstream_advance(self) -> Dict[str, Any]:
        fx = self._fixture("clean_upstream_advance")
        prepared = fx.prepare()
        fx.advance_upstream(1)
        fx.stock_advance()
        result = _result(fx.reconcile())
        if result["status"] != "succeeded" or not result["publish_eligible"]:
            raise QualificationError("clean upstream advance was not publish eligible")
        return self._pass(
            "clean_upstream_advance",
            upstream_commits=1,
            prior_head=prepared["prior_head"],
            final_head=result["head"],
        )

    def _scenario_divergence_3_ahead_17_behind(self) -> Dict[str, Any]:
        fx = self._fixture("divergence_3_ahead_17_behind")
        _result(fx.manager_cmd("prepare"))
        _result(fx.reconcile())
        shutil.rmtree(fx.txn)
        prepared = fx.prepare()
        fx.advance_upstream(17)
        counts = _gout(fx.repo, "rev-list", "--left-right", "--count", "HEAD...origin/main").split()
        ahead, behind = (int(counts[0]), int(counts[1]))
        if (ahead, behind) != (3, 17):
            raise QualificationError("fixture did not establish exact 3-ahead/17-behind divergence")
        fx.stock_advance()
        result = _result(fx.reconcile())
        if list(result["carries"].values()) != ["carried", "carried", "carried"]:
            raise QualificationError("divergent carries were not replayed in order")
        return self._pass(
            "divergence_3_ahead_17_behind",
            ahead=ahead,
            behind=behind,
            prior_head=prepared["prior_head"],
            final_head=result["head"],
        )

    def _scenario_ordered_carry_replay(self) -> Dict[str, Any]:
        fx = self._fixture("ordered_carry_replay")
        fx.prepare()
        result = _result(fx.reconcile())
        subjects = _gout(fx.repo, "log", "--reverse", "--format=%s", "origin/main..HEAD").splitlines()
        expected = ["carry: c1", "carry: c2", "carry: c3"]
        if subjects != expected or list(result["carries"]) != fx.names:
            raise QualificationError("carry replay order mismatch")
        return self._pass("ordered_carry_replay", commit_subjects=subjects)

    def _scenario_independent_retirement(self) -> Dict[str, Any]:
        fx = self._fixture("independent_retirement", active=["c1", "c3"])
        fx.prepare()
        result = _result(fx.reconcile())
        expected = {"c1": "carried", "c2": "retired", "c3": "carried"}
        if result["carries"] != expected:
            raise QualificationError("independent retirement classification mismatch")
        return self._pass("independent_retirement", carries=result["carries"])

    def _scenario_conflict_abort(self) -> Dict[str, Any]:
        fx = self._fixture("conflict_abort")
        prior = _gout(fx.repo, "rev-parse", "HEAD")
        fx.prepare()
        fx.advance_upstream(1, conflict_index=2)
        fx.stock_advance()
        (fx.venv / "generation").write_text("after\n")
        failed = fx.reconcile(check=False)
        if failed.returncode == 0 or "conflict" not in failed.stderr.lower():
            raise QualificationError("conflict did not fail closed")
        fx.assert_restored(prior)
        return self._pass("conflict_abort", returncode=failed.returncode, rollback_head=prior)

    def _scenario_dirty_tree_rejection(self) -> Dict[str, Any]:
        fx = self._fixture("dirty_tree_rejection")
        (fx.repo / "dirty.txt").write_text("dirty\n")
        failed = fx.manager_cmd("prepare", check=False)
        if failed.returncode == 0 or "dirty" not in failed.stderr.lower():
            raise QualificationError("dirty checkout was not rejected")
        return self._pass("dirty_tree_rejection", returncode=failed.returncode)

    def _scenario_failed_test_rejection(self) -> Dict[str, Any]:
        fx = self._fixture("failed_test_rejection")
        member_path = fx.art / "c2.json"
        member = json.loads(member_path.read_text())
        member["verification_commands"] = [[sys.executable, "-c", "raise SystemExit(9)"]]
        member_path.write_text(json.dumps(member, indent=2, sort_keys=True) + "\n")
        fx.write_set(fx.names)
        prior = _gout(fx.repo, "rev-parse", "HEAD")
        fx.prepare()
        (fx.venv / "generation").write_text("after\n")
        failed = fx.reconcile(check=False)
        if failed.returncode == 0 or "verification_failed" not in failed.stderr:
            raise QualificationError("failed verification did not fail closed")
        fx.assert_restored(prior)
        return self._pass("failed_test_rejection", returncode=failed.returncode)

    def _scenario_rollback(self) -> Dict[str, Any]:
        fx = self._fixture("rollback")
        prior = _gout(fx.repo, "rev-parse", "HEAD")
        fx.prepare()
        succeeded = _result(fx.reconcile())
        (fx.venv / "generation").write_text("after\n")
        rolled = _result(fx.manager_cmd("rollback"))
        fx.assert_restored(prior)
        if not succeeded["rollback_available"] or not rolled["rollback_completed"]:
            raise QualificationError("explicit rollback evidence incomplete")
        return self._pass("rollback", prior_head=prior, succeeded_head=succeeded["head"])

    def _scenario_tampering(self) -> Dict[str, Any]:
        fx = self._fixture("tampering")
        (fx.art / "c1.patch").write_text((fx.art / "c1.patch").read_text() + "# tampered\n")
        failed = fx.manager_cmd("validate-artifacts", check=False)
        if failed.returncode == 0 or "patch checksum mismatch" not in failed.stderr.lower():
            raise QualificationError("artifact tampering was not rejected")
        return self._pass("tampering", returncode=failed.returncode, vector="patch-bytes")

    def _scenario_idempotent_rerun(self) -> Dict[str, Any]:
        fx = self._fixture("idempotent_rerun")
        fx.prepare()
        first = _result(fx.reconcile())
        second = _result(fx.reconcile())
        first_audit = _result(fx.manager_cmd("audit"))
        second_audit = _result(fx.manager_cmd("audit"))
        if first != second or first_audit != second_audit:
            raise QualificationError("reconcile or audit rerun changed its result")
        return self._pass("idempotent_rerun", head=first["head"])

    def _scenario_no_network(self) -> Dict[str, Any]:
        fx = self._fixture("no_network")
        remote = _gout(fx.repo, "remote", "get-url", "origin")
        remote_path = Path(remote)
        if "://" in remote or not remote_path.is_absolute() or not remote_path.is_dir():
            raise QualificationError("qualification remote is not a local filesystem remote")
        fx.prepare()
        result = _result(fx.reconcile())
        if result["status"] != "succeeded":
            raise QualificationError("local-only qualification failed")
        return self._pass(
            "no_network",
            remote_kind="absolute-local-path",
            git_allow_protocol="file",
        )

    def _scenario_outside_sentinel_write_boundary(self) -> Dict[str, Any]:
        fx = self._fixture("outside_sentinel_write_boundary")
        fx.prepare()
        _result(fx.reconcile())
        if self.sentinel and _sha(self.sentinel) != self._sentinel_before:
            raise QualificationError("outside sentinel changed")
        for path in self.workspace.rglob("*"):
            if not self._inside(path, self.workspace):
                raise QualificationError("qualification created an out-of-bound path")
        return self._pass(
            "outside_sentinel_write_boundary",
            sentinel_checked=bool(self.sentinel),
            sentinel_sha256=self._sentinel_before,
        )

    def run(self) -> Dict[str, Any]:
        try:
            self.workspace.mkdir(mode=0o700)
        except OSError as exc:
            raise QualificationError("workspace could not be created safely") from exc
        reports: List[Dict[str, Any]] = []
        for name in SCENARIOS:
            method = getattr(self, "_scenario_{}".format(name))
            reports.append(method())
        classifications = {item["name"]: item["classification"] for item in reports}
        if classifications != self._expected:
            raise QualificationError("runtime classifications drifted from expected outcomes")
        if self.sentinel and _sha(self.sentinel) != self._sentinel_before:
            raise QualificationError("outside sentinel changed")
        return {
            "schema": 1,
            "status": "passed",
            "scenario_count": len(reports),
            "network_policy": "local-file-remotes-only",
            "workspace": str(self.workspace),
            "manager_sha256": _sha(self.manager),
            "matrix_sha256": _sha(self.matrix),
            "expected_outcomes_sha256": _sha(self.expected_outcomes),
            "scenarios": reports,
        }
