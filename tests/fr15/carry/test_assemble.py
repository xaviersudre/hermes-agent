from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))


def run(*args: str, cwd: Path | None = None, check: bool = True, env=None):
    result = subprocess.run(args, cwd=cwd, text=True, capture_output=True, env={**os.environ, **(env or {})})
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
    def __init__(self, root: Path, count: int = 2):
        self.root = root
        self.source = root / "source"
        self.target = root / "target"
        self.artifacts = root / "artifacts"
        self.output = root / "candidate"
        for repo in (self.source, self.target):
            git(root, "init", "-q", str(repo))
            git(repo, "config", "user.name", "fixture")
            git(repo, "config", "user.email", "fixture@invalid")
            (repo / "app").mkdir()
            (repo / "app/base.txt").write_text("base\n")
            git(repo, "add", "-A")
            git(repo, "commit", "-qm", "base")
        self.base = git(self.target, "rev-parse", "HEAD").stdout.strip()
        # Make source and target share the exact base object.
        git(self.source, "fetch", "-q", str(self.target), self.base)
        git(self.source, "reset", "-q", "--hard", self.base)
        self.artifacts.mkdir()
        self.names = []
        for index in range(1, count + 1):
            self.add_member(index)
        self.write_set(self.names)

    def add_member(self, index: int):
        name = f"carry-{index}"
        before = git(self.source, "rev-parse", "HEAD").stdout.strip()
        rel = f"app/carry-{index}.txt"
        (self.source / rel).write_text(f"carry {index}\n")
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
            f"p=Path(sys.argv[1])/{rel!r}\n"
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
            "allowed_files": [rel],
            "probe_file": probe.name,
            "probe_sha256": sha256(probe),
            "incorporation_probe": ["{python}", "{artifact_dir}/" + probe.name, "{repo}"],
            "verification_commands": [["{python}", "{artifact_dir}/" + probe.name, "{repo}"]],
            "retirement_predicate": {"kind": "behavior_probe", "required_result": "incorporated"},
        }
        manifest = self.artifacts / f"{name}.json"
        manifest.write_text(json.dumps(member, indent=2, sort_keys=True) + "\n")
        self.names.append(name)

    def write_set(self, order):
        registry = []
        for name in self.names:
            path = self.artifacts / f"{name}.json"
            registry.append({"name": name, "manifest_file": path.name, "manifest_sha256": sha256(path)})
        ordered = [next(item for item in registry if item["name"] == name) for name in order]
        value = {
            "schema": 2,
            "registry": registry,
            "order": list(order),
            "membership_sha256": hashlib.sha256(canonical(ordered)).hexdigest(),
            "combined_verification_commands": [],
        }
        self.set_path = self.artifacts / "carry-set.json"
        self.set_path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")

    def update_member(self, name: str, mutate):
        path = self.artifacts / f"{name}.json"
        member = json.loads(path.read_text())
        mutate(member)
        path.write_text(json.dumps(member, indent=2, sort_keys=True) + "\n")
        self.write_set(self.names)

    def assemble(self, check=True, env=None):
        return run(
            sys.executable,
            str(ROOT / "bin/fr15_carry_assemble.py"),
            "--repo", str(self.target),
            "--source-repo", str(self.source),
            "--artifact-dir", str(self.artifacts),
            "--set-manifest", "carry-set.json",
            "--set-sha256", sha256(self.set_path),
            "--upstream-ref", self.base,
            "--output-dir", str(self.output),
            check=check,
            env=env,
        )


def test_assembles_ordered_absent_carries_with_deterministic_manifest_and_rollback(tmp_path):
    fx = Fixture(tmp_path)
    first = json.loads(fx.assemble().stdout)
    assert first["schema"] == 1
    assert first["format"] == "fr15-carry-candidate/v1"
    assert [item["classification"] for item in first["carries"]] == ["absent", "absent"]
    assert [item["outcome"] for item in first["carries"]] == ["carried", "carried"]
    assert int(git(fx.target, "rev-list", "--count", f"{fx.base}..HEAD").stdout) == 2
    assert git(fx.target, "rev-parse", first["rollback_handle"]["ref"]).stdout.strip() == fx.base
    manifest = fx.output / "candidate-manifest.json"
    checksum = fx.output / "candidate-manifest.json.sha256"
    assert checksum.read_text().strip() == sha256(manifest)
    assert manifest.stat().st_mode & 0o222 == 0
    assert fx.output.stat().st_mode & 0o222 == 0
    before = manifest.read_bytes()
    second = json.loads(fx.assemble().stdout)
    assert second == first
    assert manifest.read_bytes() == before


def test_rejects_clean_but_unaccounted_checkout_history(tmp_path):
    fx = Fixture(tmp_path)
    (fx.target / "unrelated.txt").write_text("not a carry\n")
    git(fx.target, "add", "-A")
    git(fx.target, "commit", "-qm", "unrelated local commit")
    result = fx.assemble(check=False)
    assert result.returncode == 1
    assert "unexpected checkout history" in result.stderr
    assert not fx.output.exists()


def test_distinguishes_incorporated_from_absent(tmp_path):
    fx = Fixture(tmp_path)
    git(fx.target, "apply", str(fx.artifacts / "carry-1.patch"))
    git(fx.target, "add", "-A")
    git(fx.target, "commit", "-qm", "upstream incorporates first behavior")
    fx.base = git(fx.target, "rev-parse", "HEAD").stdout.strip()
    result = json.loads(fx.assemble().stdout)
    assert [(item["classification"], item["outcome"]) for item in result["carries"]] == [
        ("incorporated", "incorporated"),
        ("absent", "carried"),
    ]


def test_probe_ambiguity_fails_closed_without_mutation(tmp_path):
    fx = Fixture(tmp_path)
    probe = fx.artifacts / "carry-1-probe.py"
    probe.write_text("raise SystemExit(7)\n")
    fx.update_member("carry-1", lambda member: member.update(probe_sha256=sha256(probe)))
    before = git(fx.target, "rev-parse", "HEAD").stdout.strip()
    result = fx.assemble(check=False)
    assert result.returncode == 1
    assert "probe ambiguous" in result.stderr
    assert git(fx.target, "rev-parse", "HEAD").stdout.strip() == before
    assert git(fx.target, "for-each-ref", "--format=%(refname)", "refs/fr15-carry-rollback").stdout == ""


def test_dirty_checkout_is_rejected_before_rollback_handle(tmp_path):
    fx = Fixture(tmp_path)
    (fx.target / "dirty.txt").write_text("dirty\n")
    result = fx.assemble(check=False)
    assert result.returncode == 1
    assert "checkout is dirty" in result.stderr
    assert git(fx.target, "for-each-ref", "--format=%(refname)", "refs/fr15-carry-rollback").stdout == ""


def test_conflict_rolls_back_and_removes_handle(tmp_path):
    fx = Fixture(tmp_path)
    (fx.target / "app/carry-1.txt").write_text("conflicting upstream behavior\n")
    git(fx.target, "add", "-A")
    git(fx.target, "commit", "-qm", "upstream conflict")
    fx.base = git(fx.target, "rev-parse", "HEAD").stdout.strip()
    before = fx.base
    result = fx.assemble(check=False)
    assert result.returncode == 1
    assert "patch conflict" in result.stderr
    assert git(fx.target, "rev-parse", "HEAD").stdout.strip() == before
    assert git(fx.target, "status", "--porcelain=v1", "--untracked-files=all").stdout == ""
    assert git(fx.target, "for-each-ref", "--format=%(refname)", "refs/fr15-carry-rollback").stdout == ""


def test_verification_failure_rolls_back_all_applied_carries(tmp_path):
    fx = Fixture(tmp_path)
    failure = fx.artifacts / "verification-failure.py"
    failure.write_text("raise SystemExit(9)\n")
    fx.update_member(
        "carry-2",
        lambda member: member.update(verification_commands=[["{python}", "{artifact_dir}/verification-failure.py"]]),
    )
    before = git(fx.target, "rev-parse", "HEAD").stdout.strip()
    result = fx.assemble(check=False)
    assert result.returncode == 1
    assert "verification 1 failed" in result.stderr
    assert git(fx.target, "rev-parse", "HEAD").stdout.strip() == before
    assert git(fx.target, "status", "--porcelain=v1", "--untracked-files=all").stdout == ""
    assert not fx.output.exists()


def test_verification_cache_is_redirected_outside_checkout(tmp_path):
    fx = Fixture(tmp_path, count=1)
    verification = fx.artifacts / "verification-cache.py"
    verification.write_text(
        "from pathlib import Path\n"
        "cache = Path.cwd() / '.pytest-cache'\n"
        "cache.mkdir(parents=True, exist_ok=True)\n"
        "(cache / 'guard.lock').write_text('expected cache state\\n')\n"
    )
    fx.update_member(
        "carry-1",
        lambda member: member.update(
            verification_commands=[["{python}", "{artifact_dir}/verification-cache.py"]]
        ),
    )

    result = json.loads(fx.assemble().stdout)

    assert result["carries"][0]["outcome"] == "carried"
    assert not (fx.target / ".pytest-cache").exists()
    assert git(
        fx.target, "status", "--porcelain=v1", "--ignored", "--untracked-files=all"
    ).stdout == ""


def test_probe_and_verification_environment_is_sterile(tmp_path):
    fx = Fixture(tmp_path, count=1)
    ambient_home = tmp_path / "ambient-home"
    ambient_home.mkdir()
    verification = fx.artifacts / "verification-environment.py"
    verification.write_text(
        "import os, subprocess\n"
        "from pathlib import Path\n"
        "assert os.environ['GIT_CONFIG_NOSYSTEM'] == '1'\n"
        "assert os.environ['GIT_CONFIG_GLOBAL'] == os.devnull\n"
        "assert os.environ['GIT_AUTHOR_NAME'] == 'Hermes FR15 Carry Assembler'\n"
        "assert os.environ['GIT_AUTHOR_EMAIL'] == 'fr15-carry@localhost.invalid'\n"
        "assert os.environ['GIT_COMMITTER_NAME'] == 'Hermes FR15 Carry Assembler'\n"
        "assert os.environ['GIT_COMMITTER_EMAIL'] == 'fr15-carry@localhost.invalid'\n"
        "assert os.environ['HOSTNAME'] == 'localhost'\n"
        f"assert os.environ['HOME'] != {str(ambient_home)!r}\n"
        "assert Path(os.environ['HOME']).is_dir()\n"
        "import socket\n"
        "try:\n"
        "    socket.socket(socket.AF_INET, socket.SOCK_STREAM)\n"
        "except PermissionError:\n"
        "    pass\n"
        "else:\n"
        "    raise AssertionError('AF_INET socket creation was not blocked')\n"
        "ident = subprocess.run(['git', 'var', 'GIT_COMMITTER_IDENT'], "
        "text=True, capture_output=True, check=True).stdout\n"
        "assert ident.startswith('Hermes FR15 Carry Assembler <fr15-carry@localhost.invalid> ')\n"
    )
    fx.update_member(
        "carry-1",
        lambda member: member.update(
            verification_commands=[["{python}", "{artifact_dir}/verification-environment.py"]]
        ),
    )

    result = json.loads(
        fx.assemble(
            env={
                "HOME": str(ambient_home),
                "GIT_AUTHOR_NAME": "ambient author",
                "GIT_AUTHOR_EMAIL": "ambient-author@example.invalid",
                "GIT_COMMITTER_NAME": "ambient committer",
                "GIT_COMMITTER_EMAIL": "ambient-committer@example.invalid",
                "GIT_DIR": str(tmp_path / "ambient-git-dir"),
                "GIT_CONFIG_COUNT": "1",
                "GIT_CONFIG_KEY_0": "user.name",
                "GIT_CONFIG_VALUE_0": "ambient config identity",
                "HOSTNAME": "ambient-host",
            }
        ).stdout
    )

    assert result["carries"][0]["outcome"] == "carried"


@pytest.mark.parametrize(
    ("mutation", "needle"),
    [
        ("patch_checksum", "patch checksum mismatch"),
        ("source_object", "source ancestry objects missing"),
        ("scope", "patch scope mismatch"),
        ("order", "membership checksum mismatch"),
    ],
)
def test_tampered_or_partial_fr12_input_is_rejected(tmp_path, mutation, needle):
    fx = Fixture(tmp_path)
    if mutation == "patch_checksum":
        (fx.artifacts / "carry-1.patch").write_text((fx.artifacts / "carry-1.patch").read_text() + "#tamper\n")
    elif mutation == "source_object":
        fx.update_member("carry-1", lambda member: member.update(source_commit="f" * 40))
    elif mutation == "scope":
        fx.update_member("carry-1", lambda member: member.update(allowed_files=["wrong.txt"]))
    else:
        carry_set = json.loads(fx.set_path.read_text())
        carry_set["order"].reverse()
        fx.set_path.write_text(json.dumps(carry_set, indent=2, sort_keys=True) + "\n")
    result = fx.assemble(check=False)
    assert result.returncode == 1
    assert needle in result.stderr


def test_checkout_bound_probe_ignores_host_pythonpath(tmp_path):
    fx = Fixture(tmp_path)
    (fx.target / "probe_binding.py").write_text("VALUE = 'checkout'\n")
    git(fx.target, "add", "-A")
    git(fx.target, "commit", "-qm", "upstream probe module")
    fx.base = git(fx.target, "rev-parse", "HEAD").stdout.strip()
    installed = tmp_path / "installed"
    installed.mkdir()
    (installed / "probe_binding.py").write_text("VALUE = 'installed'\n")
    probe = fx.artifacts / "carry-1-probe.py"
    probe.write_text(
        "from pathlib import Path\n"
        "from probe_binding import VALUE\n"
        "if VALUE != 'checkout': raise SystemExit(8)\n"
        "raise SystemExit(0 if (Path.cwd()/'app/carry-1.txt').is_file() else 1)\n"
    )
    fx.update_member("carry-1", lambda member: member.update(probe_sha256=sha256(probe)))
    result = json.loads(fx.assemble(env={"PYTHONPATH": str(installed)}).stdout)
    assert result["checkout_bound_probes"] is True
    assert result["carries"][0]["classification"] == "absent"


def test_partial_or_tampered_candidate_output_is_rejected(tmp_path):
    fx = Fixture(tmp_path)
    fx.output.mkdir()
    (fx.output / "candidate-manifest.json").write_text("{}\n")
    result = fx.assemble(check=False)
    assert result.returncode == 1
    assert "partial candidate output" in result.stderr


def test_rejects_recomputed_partial_order(tmp_path):
    fx = Fixture(tmp_path)
    fx.write_set(["carry-1"])
    result = fx.assemble(check=False)
    assert result.returncode == 1
    assert "order must include the complete registry" in result.stderr


def test_rejects_probe_command_not_bound_to_checksummed_probe(tmp_path):
    fx = Fixture(tmp_path)
    fx.update_member("carry-1", lambda member: member.update(incorporation_probe=["{python}", "-c", "raise SystemExit(0)"]))
    result = fx.assemble(check=False)
    assert result.returncode == 1
    assert "not bound to checksummed probe" in result.stderr


def test_probe_checkout_mutation_is_detected_and_rolled_back(tmp_path):
    fx = Fixture(tmp_path)
    probe = fx.artifacts / "carry-1-probe.py"
    probe.write_text("from pathlib import Path\nPath('probe-mutation').write_text('x')\nraise SystemExit(1)\n")
    fx.update_member("carry-1", lambda member: member.update(probe_sha256=sha256(probe)))
    result = fx.assemble(check=False)
    assert result.returncode == 1
    assert "probe mutated checkout state" in result.stderr
    assert git(fx.target, "status", "--porcelain=v1", "--untracked-files=all").stdout == ""


def test_probe_ignored_checkout_mutation_is_detected_and_rolled_back(tmp_path):
    fx = Fixture(tmp_path)
    (fx.target / ".gitignore").write_text("ignored-probe-residue\n")
    git(fx.target, "add", ".gitignore")
    git(fx.target, "commit", "-qm", "ignore probe residue")
    fx.base = git(fx.target, "rev-parse", "HEAD").stdout.strip()
    probe = fx.artifacts / "carry-1-probe.py"
    probe.write_text(
        "from pathlib import Path\n"
        "Path('ignored-probe-residue').write_text('mutated\\n')\n"
        "raise SystemExit(1)\n"
    )
    fx.update_member("carry-1", lambda member: member.update(probe_sha256=sha256(probe)))

    result = fx.assemble(check=False)

    assert result.returncode == 1
    assert "probe mutated checkout state" in result.stderr
    assert not (fx.target / "ignored-probe-residue").exists()
    assert git(
        fx.target, "status", "--porcelain=v1", "--ignored", "--untracked-files=all"
    ).stdout == ""
    assert git(
        fx.target, "for-each-ref", "--format=%(refname)", "refs/fr15-carry-rollback"
    ).stdout == ""


def test_preexisting_ignored_content_is_rejected_before_mutation(tmp_path):
    fx = Fixture(tmp_path)
    (fx.target / ".gitignore").write_text("ignored-input\n")
    git(fx.target, "add", ".gitignore")
    git(fx.target, "commit", "-qm", "ignore local input")
    fx.base = git(fx.target, "rev-parse", "HEAD").stdout.strip()
    ignored = fx.target / "ignored-input"
    ignored.write_text("preserve exactly\n")

    result = fx.assemble(check=False)

    assert result.returncode == 1
    assert "checkout contains ignored content: !! ignored-input" in result.stderr
    assert ignored.read_text() == "preserve exactly\n"
    assert git(
        fx.target, "for-each-ref", "--format=%(refname)", "refs/fr15-carry-rollback"
    ).stdout == ""


def test_rejects_in_progress_git_operation_even_when_porcelain_is_clean(tmp_path):
    fx = Fixture(tmp_path)
    git_dir = Path(git(fx.target, "rev-parse", "--git-dir").stdout.strip())
    if not git_dir.is_absolute():
        git_dir = fx.target / git_dir
    (git_dir / "MERGE_HEAD").write_text(fx.base + "\n")
    result = fx.assemble(check=False)
    assert result.returncode == 1
    assert "git operation is in progress" in result.stderr


def test_rejects_forged_existing_manifest_even_with_matching_head_and_ref(tmp_path):
    fx = Fixture(tmp_path)
    fx.output.mkdir()
    rollback_ref = "refs/fr15-carry-rollback/" + "1" * 64
    git(fx.target, "update-ref", rollback_ref, fx.base)
    forged = {
        "schema": 1,
        "format": "fr15-carry-candidate/v1",
        "checkout": str(fx.target),
        "source_set_sha256": sha256(fx.set_path),
        "candidate_head": fx.base,
        "rollback_handle": {"kind": "git-ref", "ref": rollback_ref, "commit": fx.base},
    }
    manifest = fx.output / "candidate-manifest.json"
    manifest.write_text(json.dumps(forged, sort_keys=True) + "\n")
    checksum = fx.output / "candidate-manifest.json.sha256"
    checksum.write_text(sha256(manifest) + "\n")
    os.chmod(manifest, 0o444)
    os.chmod(checksum, 0o444)
    os.chmod(fx.output, 0o555)
    result = fx.assemble(check=False)
    assert result.returncode == 1
    assert "candidate manifest shape mismatch" in result.stderr


def test_rejects_existing_commit_with_only_lookalike_patch_identity(tmp_path):
    fx = Fixture(tmp_path)
    # Stable patch-id intentionally ignores whitespace; exact approved bytes must still match.
    (fx.target / "app/carry-1.txt").write_text("carry  1\n")
    git(fx.target, "add", "-A")
    git(fx.target, "commit", "-qm", "lookalike carry")
    result = fx.assemble(check=False)
    assert result.returncode == 1
    assert "unexpected checkout history" in result.stderr


def test_rejects_resealed_candidate_with_extra_unaccounted_commit(tmp_path):
    fx = Fixture(tmp_path)
    original = json.loads(fx.assemble().stdout)
    os.chmod(fx.output, 0o755)
    for path in fx.output.iterdir():
        os.chmod(path, 0o644)
    (fx.target / "unaccounted.txt").write_text("unaccounted\n")
    git(fx.target, "add", "-A")
    git(fx.target, "commit", "-qm", "unaccounted post-candidate commit")
    forged = dict(original)
    forged["candidate_head"] = git(fx.target, "rev-parse", "HEAD").stdout.strip()
    manifest = fx.output / "candidate-manifest.json"
    checksum = fx.output / "candidate-manifest.json.sha256"
    manifest.write_text(json.dumps(forged, indent=2, sort_keys=True) + "\n")
    checksum.write_text(sha256(manifest) + "\n")
    os.chmod(manifest, 0o444)
    os.chmod(checksum, 0o444)
    os.chmod(fx.output, 0o555)

    result = fx.assemble(check=False)

    assert result.returncode == 1
    assert "candidate commit accounting mismatch" in result.stderr


def test_rejects_resealed_candidate_omitting_carry_as_incorporated(tmp_path):
    fx = Fixture(tmp_path)
    original = json.loads(fx.assemble().stdout)
    first_commit = original["carries"][0]["commit"]
    git(fx.target, "reset", "--hard", first_commit)
    forged = json.loads(json.dumps(original))
    forged["candidate_head"] = first_commit
    forged["carries"][1].update(classification="incorporated", outcome="incorporated", commit=None)
    os.chmod(fx.output, 0o755)
    for path in fx.output.iterdir():
        os.chmod(path, 0o644)
    manifest = fx.output / "candidate-manifest.json"
    checksum = fx.output / "candidate-manifest.json.sha256"
    manifest.write_text(json.dumps(forged, indent=2, sort_keys=True) + "\n")
    checksum.write_text(sha256(manifest) + "\n")
    os.chmod(manifest, 0o444)
    os.chmod(checksum, 0o444)
    os.chmod(fx.output, 0o555)

    result = fx.assemble(check=False)

    assert result.returncode == 1
    assert "candidate incorporated probe mismatch: carry-2" in result.stderr


def test_existing_candidate_probe_mutation_is_fully_rolled_back(tmp_path):
    fx = Fixture(tmp_path, count=1)
    git(fx.target, "apply", str(fx.artifacts / "carry-1.patch"))
    (fx.target / ".gitignore").write_text("ignored-probe-residue\n")
    git(fx.target, "add", "-A")
    git(fx.target, "commit", "-qm", "upstream incorporates carry")
    fx.base = git(fx.target, "rev-parse", "HEAD").stdout.strip()
    probe = fx.artifacts / "carry-1-probe.py"
    probe.write_text(
        "import subprocess\n"
        "from pathlib import Path\n"
        "if (Path(__file__).parent / 'mutate').exists():\n"
        " subprocess.run(['git','update-ref','refs/heads/probe-residue','HEAD'], check=True)\n"
        " subprocess.run(['git','config','fr15.probe-residue','true'], check=True)\n"
        " Path('app/carry-1.txt').write_text('mutated\\n')\n"
        " Path('probe-status-residue').write_text('x')\n"
        " Path('ignored-probe-residue').write_text('ignored x')\n"
        " subprocess.run(['git','add','-A'], check=True)\n"
        "raise SystemExit(0)\n"
    )
    fx.update_member("carry-1", lambda member: member.update(probe_sha256=sha256(probe)))
    original = json.loads(fx.assemble().stdout)
    assert original["carries"][0]["classification"] == "incorporated"
    config_path = Path(git(fx.target, "rev-parse", "--git-path", "config").stdout.strip())
    if not config_path.is_absolute():
        config_path = fx.target / config_path
    before = {
        "head": git(fx.target, "rev-parse", "HEAD").stdout,
        "symbolic_head": git(fx.target, "symbolic-ref", "-q", "HEAD").stdout,
        "status": git(
            fx.target, "status", "--porcelain=v1", "--ignored", "--untracked-files=all"
        ).stdout,
        "refs": git(fx.target, "for-each-ref", "--format=%(refname)%00%(objectname)").stdout,
        "config": config_path.read_bytes(),
    }

    (fx.artifacts / "mutate").write_text("trigger\n")
    result = fx.assemble(check=False)

    after = {
        "head": git(fx.target, "rev-parse", "HEAD").stdout,
        "symbolic_head": git(fx.target, "symbolic-ref", "-q", "HEAD").stdout,
        "status": git(
            fx.target, "status", "--porcelain=v1", "--ignored", "--untracked-files=all"
        ).stdout,
        "refs": git(fx.target, "for-each-ref", "--format=%(refname)%00%(objectname)").stdout,
        "config": config_path.read_bytes(),
    }
    assert result.returncode == 1
    assert "incorporation probe mutated checkout state: carry-1" in result.stderr
    assert after == before


def test_probe_ref_mutation_is_detected_and_fully_rolled_back(tmp_path):
    fx = Fixture(tmp_path)
    config_path = Path(git(fx.target, "rev-parse", "--git-path", "config").stdout.strip())
    if not config_path.is_absolute():
        config_path = fx.target / config_path
    config_before = config_path.read_bytes()
    probe = fx.artifacts / "carry-1-probe.py"
    probe.write_text(
        "import subprocess\n"
        "subprocess.run(['git', 'update-ref', 'refs/heads/probe-residue', 'HEAD'], check=True)\n"
        "subprocess.run(['git', 'config', 'fr15.probe-residue', 'true'], check=True)\n"
        "raise SystemExit(1)\n"
    )
    fx.update_member("carry-1", lambda member: member.update(probe_sha256=sha256(probe)))

    result = fx.assemble(check=False)

    assert result.returncode == 1
    assert "probe mutated checkout state" in result.stderr
    assert git(
        fx.target, "show-ref", "--verify", "--quiet", "refs/heads/probe-residue", check=False
    ).returncode != 0
    assert config_path.read_bytes() == config_before
