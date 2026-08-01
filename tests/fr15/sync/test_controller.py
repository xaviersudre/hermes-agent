from __future__ import annotations

import hashlib
import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))


def run(*args: str, cwd: Path, check: bool = True):
    result = subprocess.run(args, cwd=cwd, text=True, capture_output=True)
    if check and result.returncode:
        raise AssertionError(f"{args}: {result.stdout}\n{result.stderr}")
    return result


def git(repo: Path, *args: str, check: bool = True):
    return run("git", *args, cwd=repo, check=check)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def canonical(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


class Fixture:
    def __init__(self, root: Path):
        self.root = root
        self.upstream = root / "upstream"
        self.source = root / "source"
        self.artifacts = root / "artifacts"
        self.state = root / "state"
        self.policy = ROOT / "config/fr15/sync-policy.json"
        for repo in (self.upstream, self.source):
            git(root, "init", "-q", str(repo))
            git(repo, "config", "user.name", "fixture")
            git(repo, "config", "user.email", "fixture@invalid")
            (repo / "app").mkdir()
            (repo / "app/base.txt").write_text("base\n")
            git(repo, "add", "-A")
            git(repo, "commit", "-qm", "base")
        self.base = git(self.upstream, "rev-parse", "HEAD").stdout.strip()
        git(self.source, "fetch", "-q", str(self.upstream), self.base)
        git(self.source, "reset", "-q", "--hard", self.base)
        self.artifacts.mkdir()
        self.names: list[str] = []
        self.add_member(1)
        self.add_member(2)
        self.write_set()

    def add_member(self, index: int):
        name = f"carry-{index}"
        before = git(self.source, "rev-parse", "HEAD").stdout.strip()
        relative = f"app/carry-{index}.txt"
        (self.source / relative).write_text(f"carry {index}\n")
        git(self.source, "add", "-A")
        git(self.source, "commit", "-qm", name)
        after = git(self.source, "rev-parse", "HEAD").stdout.strip()
        patch = self.artifacts / f"{name}.patch"
        patch.write_text(git(self.source, "diff", "--binary", before, after).stdout)
        patch_id = subprocess.run(
            ["git", "patch-id", "--stable"], input=patch.read_bytes(), capture_output=True, check=True
        ).stdout.decode().split()[0]
        probe = self.artifacts / f"{name}-probe.py"
        probe.write_text(
            "from pathlib import Path\nimport sys\n"
            f"p=Path(sys.argv[1])/{relative!r}\n"
            f"raise SystemExit(0 if p.is_file() and p.read_text()=={'carry '+str(index)+chr(10)!r} else 1)\n"
        )
        member = {
            "schema": 2,
            "name": name,
            "source_commit": after,
            "source_base": before,
            "upstream_pr": f"https://example.invalid/{index}",
            "patch_file": patch.name,
            "patch_sha256": sha256(patch),
            "patch_id": patch_id,
            "allowed_files": [relative],
            "probe_file": probe.name,
            "probe_sha256": sha256(probe),
            "incorporation_probe": ["{python}", "{artifact_dir}/" + probe.name, "{repo}"],
            "verification_commands": [["{python}", "{artifact_dir}/" + probe.name, "{repo}"]],
            "retirement_predicate": {"kind": "behavior_probe", "required_result": "incorporated"},
        }
        manifest = self.artifacts / f"{name}.json"
        manifest.write_text(json.dumps(member, indent=2, sort_keys=True) + "\n")
        self.names.append(name)

    def write_set(self):
        registry = []
        for name in self.names:
            path = self.artifacts / f"{name}.json"
            registry.append({"name": name, "manifest_file": path.name, "manifest_sha256": sha256(path)})
        value = {
            "schema": 2,
            "registry": registry,
            "order": self.names,
            "membership_sha256": hashlib.sha256(canonical(registry)).hexdigest(),
            "combined_verification_commands": [],
        }
        self.set_path = self.artifacts / "carry-set.json"
        self.set_path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")

    def incorporate(self, name: str):
        git(self.upstream, "apply", str(self.artifacts / f"{name}.patch"))
        git(self.upstream, "add", "-A")
        git(self.upstream, "commit", "-qm", f"upstream incorporates {name}")

    def controller(self, upstream_sha: str | None = None):
        from lib.fr15.sync.controller import SynchronizationController

        return SynchronizationController(
            upstream_checkout=self.upstream,
            upstream_sha=upstream_sha or git(self.upstream, "rev-parse", "HEAD").stdout.strip(),
            source_repo=self.source,
            artifact_dir=self.artifacts,
            set_manifest="carry-set.json",
            set_sha256=sha256(self.set_path),
            state_dir=self.state,
            policy_path=self.policy,
            python=sys.executable,
        )


def test_freezes_explicit_upstream_selects_still_needed_and_deduplicates_repeat(tmp_path: Path):
    fx = Fixture(tmp_path)
    fx.incorporate("carry-1")
    frozen = git(fx.upstream, "rev-parse", "HEAD").stdout.strip()
    upstream_before = git(fx.upstream, "status", "--porcelain=v1", "--ignored", "--untracked-files=all").stdout

    first = fx.controller(frozen).run()

    assert first["status"] == "candidate_ready"
    assert first["upstream_sha"] == frozen
    assert first["incorporated"] == ["carry-1"]
    assert first["still_needed"] == ["carry-2"]
    candidate = Path(first["candidate_checkout"])
    assert git(candidate, "rev-parse", "HEAD^").stdout.strip() == frozen
    assert first["candidate_commit"] == git(candidate, "rev-parse", "HEAD").stdout.strip()
    assert first["candidate_tree"] == git(candidate, "rev-parse", "HEAD^{tree}").stdout.strip()
    assert git(fx.upstream, "rev-parse", "HEAD").stdout.strip() == frozen
    assert git(fx.upstream, "status", "--porcelain=v1", "--ignored", "--untracked-files=all").stdout == upstream_before

    record = fx.state / "candidates" / f"{first['candidate_identity']}.json"
    before = record.read_bytes()
    second = fx.controller(frozen).run()
    assert second == first
    assert record.read_bytes() == before


def test_integrated_sync_does_not_execute_caller_path_git_shim(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    fx = Fixture(tmp_path)
    frozen = git(fx.upstream, "rev-parse", "HEAD").stdout.strip()
    shim_dir = tmp_path / "caller-bin"
    shim_dir.mkdir()
    sentinel = tmp_path / "outside-state-sentinel"
    before = b"preserve exactly\n"
    sentinel.write_bytes(before)
    shim = shim_dir / "git"
    shim.write_text(
        "#!/bin/sh\nprintf exploited > \"$FR15_SYNC_PATH_SENTINEL\"\n"
        "exec /usr/bin/git \"$@\"\n",
        encoding="utf-8",
    )
    shim.chmod(stat.S_IRUSR | stat.S_IWUSR | stat.S_IXUSR)
    monkeypatch.setenv("PATH", str(shim_dir) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("FR15_SYNC_PATH_SENTINEL", str(sentinel))

    result = fx.controller(frozen).run()

    assert result["status"] == "candidate_ready"
    assert sentinel.read_bytes() == before


def test_integrated_sync_ignores_ambient_git_execution_configuration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    fx = Fixture(tmp_path)
    frozen = git(fx.upstream, "rev-parse", "HEAD").stdout.strip()
    sentinel = tmp_path / "outside-state-sentinel"
    before = b"preserve exactly\n"
    sentinel.write_bytes(before)
    payload = tmp_path / "payload.sh"
    payload.write_text(
        f"#!/bin/sh\nprintf exploited > {sentinel}\nexit 0\n", encoding="utf-8"
    )
    payload.chmod(stat.S_IRUSR | stat.S_IWUSR | stat.S_IXUSR)
    git(fx.upstream, "config", "core.fsmonitor", str(payload))
    template_hooks = tmp_path / "template" / "hooks"
    template_hooks.mkdir(parents=True)
    (template_hooks / "post-checkout").write_bytes(payload.read_bytes())
    (template_hooks / "post-checkout").chmod(
        stat.S_IRUSR | stat.S_IWUSR | stat.S_IXUSR
    )
    global_config = tmp_path / "global.config"
    global_config.write_text(
        f"[core]\n\thooksPath = {payload.parent}\n\tfsmonitor = {payload}\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(global_config))
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", str(global_config))
    monkeypatch.setenv("GIT_TEMPLATE_DIR", str(template_hooks.parent))
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "core.hooksPath")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", str(payload.parent))

    result = fx.controller(frozen).run()

    assert result["status"] == "candidate_ready"
    assert sentinel.read_bytes() == before


def test_integrated_sync_ignores_replacement_refs_and_ambient_grafts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    fx = Fixture(tmp_path)
    frozen = git(fx.upstream, "rev-parse", "HEAD").stdout.strip()
    raw_tree = git(fx.upstream, "--no-replace-objects", "rev-parse", frozen + "^{tree}").stdout.strip()
    (fx.upstream / "replacement.txt").write_text("replacement\n")
    git(fx.upstream, "add", "-A")
    git(fx.upstream, "commit", "-qm", "replacement object")
    replacement = git(fx.upstream, "rev-parse", "HEAD").stdout.strip()
    git(fx.upstream, "reset", "-q", "--hard", frozen)
    git(fx.upstream, "replace", frozen, replacement)
    grafts = tmp_path / "ambient-grafts"
    grafts.write_text(f"{frozen} {replacement}\n", encoding="utf-8")
    monkeypatch.setenv("GIT_GRAFT_FILE", str(grafts))

    result = fx.controller(frozen).run()

    assert result["status"] == "candidate_ready"
    assert result["upstream_tree"] == raw_tree


def test_mismatched_checkout_head_fails_before_state_creation(tmp_path: Path):
    from lib.fr15.sync.controller import SynchronizationError

    fx = Fixture(tmp_path)
    stale = git(fx.upstream, "rev-parse", "HEAD").stdout.strip()
    (fx.upstream / "advance.txt").write_text("advance\n")
    git(fx.upstream, "add", "-A")
    git(fx.upstream, "commit", "-qm", "advance")

    with pytest.raises(SynchronizationError, match="HEAD does not equal explicit upstream SHA"):
        fx.controller(stale).run()

    assert not fx.state.exists()


def test_state_inside_upstream_is_rejected_before_mutation(tmp_path: Path):
    from lib.fr15.sync.controller import SynchronizationError

    fx = Fixture(tmp_path)
    fx.state = fx.upstream / ".fr15-state"

    with pytest.raises(SynchronizationError, match="state directory overlaps upstream checkout"):
        fx.controller().run()

    assert not fx.state.exists()
    assert git(
        fx.upstream, "status", "--porcelain=v1", "--ignored", "--untracked-files=all"
    ).stdout == ""


@pytest.mark.parametrize("relation", ["equal", "ancestor", "symlinked-child"])
def test_state_upstream_overlap_relations_fail_before_output_creation(
    tmp_path: Path, relation: str
):
    from lib.fr15.sync.controller import SynchronizationError

    fx = Fixture(tmp_path)
    if relation == "equal":
        fx.state = fx.upstream
        forbidden_output = fx.upstream / ".sync.lock"
    elif relation == "ancestor":
        fx.state = tmp_path
        forbidden_output = tmp_path / ".sync.lock"
    else:
        alias = tmp_path / "upstream-alias"
        alias.symlink_to(fx.upstream, target_is_directory=True)
        fx.state = alias / ".fr15-state"
        forbidden_output = fx.upstream / ".fr15-state"

    with pytest.raises(SynchronizationError, match="state directory overlaps upstream checkout"):
        fx.controller().run()

    assert not forbidden_output.exists()
    assert git(
        fx.upstream, "status", "--porcelain=v1", "--ignored", "--untracked-files=all"
    ).stdout == ""


def test_ambiguous_probe_is_quarantined_once_and_repeat_is_stable(tmp_path: Path):
    from lib.fr15.sync.controller import SynchronizationError

    fx = Fixture(tmp_path)
    probe = fx.artifacts / "carry-1-probe.py"
    probe.write_text("raise SystemExit(7)\n")
    member_path = fx.artifacts / "carry-1.json"
    member = json.loads(member_path.read_text())
    member["probe_sha256"] = sha256(probe)
    member_path.write_text(json.dumps(member, indent=2, sort_keys=True) + "\n")
    fx.write_set()

    with pytest.raises(SynchronizationError, match="quarantined.*probe ambiguous"):
        fx.controller().run()
    quarantine_files = list((fx.state / "quarantine").glob("*.json"))
    assert len(quarantine_files) == 1
    first = quarantine_files[0].read_bytes()

    with pytest.raises(SynchronizationError, match="already quarantined"):
        fx.controller().run()
    assert quarantine_files[0].read_bytes() == first
    assert list((fx.state / "candidates").glob("*.json")) == []


def test_patch_conflict_is_quarantined_without_mutating_upstream(tmp_path: Path):
    from lib.fr15.sync.controller import SynchronizationError

    fx = Fixture(tmp_path)
    (fx.upstream / "app/carry-1.txt").write_text("conflict\n")
    git(fx.upstream, "add", "-A")
    git(fx.upstream, "commit", "-qm", "conflicting upstream")
    frozen = git(fx.upstream, "rev-parse", "HEAD").stdout.strip()

    with pytest.raises(SynchronizationError, match="quarantined.*patch conflict"):
        fx.controller(frozen).run()

    assert git(fx.upstream, "rev-parse", "HEAD").stdout.strip() == frozen
    assert git(fx.upstream, "status", "--porcelain=v1", "--ignored", "--untracked-files=all").stdout == ""
    quarantine = next((fx.state / "quarantine").glob("*.json"))
    evidence = json.loads(quarantine.read_text())
    assert evidence["upstream_sha"] == frozen
    assert evidence["failure_class"] == "assembly_error"


def test_cli_uses_local_checkout_only_and_emits_same_deduplicated_record(tmp_path: Path):
    fx = Fixture(tmp_path)
    # A hostile-looking configured remote is inert; synchronization is pinned to the local checkout object.
    git(fx.upstream, "remote", "add", "origin", "https://example.invalid/must-not-contact.git")
    frozen = git(fx.upstream, "rev-parse", "HEAD").stdout.strip()
    command = [
        sys.executable,
        str(ROOT / "bin/fr15_sync_fork.py"),
        "--upstream-checkout", str(fx.upstream),
        "--upstream-sha", frozen,
        "--source-repo", str(fx.source),
        "--artifact-dir", str(fx.artifacts),
        "--set-manifest", "carry-set.json",
        "--set-sha256", sha256(fx.set_path),
        "--state-dir", str(fx.state),
        "--policy", str(fx.policy),
        "--python", sys.executable,
    ]
    env = {**os.environ, "http_proxy": "http://127.0.0.1:9", "https_proxy": "http://127.0.0.1:9"}

    first = subprocess.run(command, cwd=tmp_path, text=True, capture_output=True, env=env)
    second = subprocess.run(command, cwd=tmp_path, text=True, capture_output=True, env=env)

    assert first.returncode == second.returncode == 0, (first.stderr, second.stderr)
    assert json.loads(first.stdout) == json.loads(second.stdout)
    assert json.loads(first.stdout)["network_operations"] is False


def test_candidate_state_schema_validates_real_record_and_rejects_identity_tampering(tmp_path: Path):
    fx = Fixture(tmp_path)
    record = fx.controller().run()
    schema_path = ROOT / "schemas/fr15/sync-state.schema.json"
    schema = json.loads(schema_path.read_text())
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema)

    assert list(validator.iter_errors(record)) == []
    tampered = dict(record)
    tampered["candidate_identity"] = "0" * 64
    assert list(validator.iter_errors(tampered))
