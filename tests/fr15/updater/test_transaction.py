from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from lib.fr15.updater import transaction as transaction_module
from lib.fr15.updater.transaction import ForkAwareUpdater, UpdaterError


FORK_URL = "https://github.com/xaviersudre/hermes-agent.git"
WEBUI_URL = "https://github.com/NousResearch/hermes-webui.git"


def git(repo: Path, *args: str) -> str:
    env = dict(os.environ)
    env.update({
        "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_ALLOW_PROTOCOL": "file", "LC_ALL": "C",
    })
    result = subprocess.run(["git", *args], cwd=str(repo), env=env, text=True,
                            capture_output=True, check=True)
    return result.stdout.strip()


def checkout(root: Path, name: str, remote: str, content: str) -> tuple[Path, str]:
    repo = root / name
    repo.mkdir()
    git(repo, "init", "-q")
    git(repo, "config", "user.name", "fixture")
    git(repo, "config", "user.email", "fixture@localhost.invalid")
    git(repo, "remote", "add", "origin", remote)
    (repo / "payload.txt").write_text(content)
    git(repo, "add", "payload.txt")
    git(repo, "commit", "-qm", "fixture")
    commit = git(repo, "rev-parse", "HEAD")
    return repo, commit


def fixture(tmp_path: Path):
    core, core_commit = checkout(tmp_path, "core", FORK_URL, "new core\n")
    webui, webui_commit = checkout(tmp_path, "webui", WEBUI_URL, "official webui\n")
    sandbox = tmp_path / "sandbox"
    install = sandbox / "install"
    install.mkdir(parents=True)
    (install / "payload.txt").write_text("old core\n")
    dependency = sandbox / "dependency.json"
    dependency.write_text('{"generation":"old"}\n')
    service = sandbox / "service.json"
    service.write_text('{"active":true,"enabled":true}\n')
    policy = {
        "schema_version": 1,
        "stable_fork": {"repository": FORK_URL, "approved_commits": [core_commit]},
        "official_webui": {"repository": WEBUI_URL},
    }
    plan = {
        "schema_version": 1,
        "core_source": str(core), "core_commit": core_commit,
        "webui_source": str(webui), "webui_commit": webui_commit,
        "sandbox_root": str(sandbox), "install_root": str(install),
        "dependency_state": str(dependency), "service_state": str(service),
        "transaction_root": str(sandbox / "transactions"),
    }
    return policy, plan, install, dependency, service, webui


def test_exact_approved_fork_install_preserves_official_webui_and_binds_receipt(tmp_path: Path):
    policy, plan, install, dependency, service, webui = fixture(tmp_path)
    webui_before = git(webui, "rev-parse", "HEAD^{tree}")

    receipt = ForkAwareUpdater(policy).run(plan)

    assert (install / "payload.txt").read_text() == "new core\n"
    assert json.loads(dependency.read_text()) == {"generation": "old"}
    assert json.loads(service.read_text()) == {"active": True, "enabled": True}
    assert git(webui, "rev-parse", "HEAD^{tree}") == webui_before
    assert receipt["status"] == "committed"
    assert receipt["core"]["repository"] == FORK_URL
    assert receipt["core"]["commit"] == plan["core_commit"]
    assert receipt["webui"]["repository"] == WEBUI_URL
    assert receipt["webui"]["commit"] == plan["webui_commit"]
    assert receipt["webui"]["installed"] is False
    assert Path(receipt["backup_root"]).is_dir()


def test_install_uses_approved_commit_objects_when_checkout_changes_after_clean_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    policy, plan, install, *_ = fixture(tmp_path)
    core = Path(plan["core_source"])
    original = transaction_module._worktree_matches_head
    mutated = False

    def mutate_after_clean_check(repo: Path) -> bool:
        nonlocal mutated
        result = original(repo)
        if result and repo == core and not mutated:
            (core / "payload.txt").write_text("tampered-after-clean-check\n")
            mutated = True
        return result

    monkeypatch.setattr(transaction_module, "_worktree_matches_head", mutate_after_clean_check)

    receipt = ForkAwareUpdater(policy).run(plan)

    assert mutated is True
    assert receipt["core"]["commit"] == plan["core_commit"]
    assert (install / "payload.txt").read_text() == "new core\n"


def test_rejects_moving_and_unapproved_core_revisions_before_transaction(tmp_path: Path):
    policy, plan, install, dependency, service, _ = fixture(tmp_path)
    old = (install.read_bytes() if install.is_file() else (install / "payload.txt").read_bytes(), dependency.read_bytes(), service.read_bytes())
    plan["core_commit"] = "main"
    with pytest.raises(UpdaterError, match="exact 40-character"):
        ForkAwareUpdater(policy).run(plan)
    plan["core_commit"] = "f" * 40
    with pytest.raises(UpdaterError, match="not approved"):
        ForkAwareUpdater(policy).run(plan)
    assert ((install / "payload.txt").read_bytes(), dependency.read_bytes(), service.read_bytes()) == old
    assert not Path(plan["transaction_root"]).exists()


def test_rejects_symlinked_mutable_fixture_before_transaction(tmp_path: Path):
    policy, plan, install, *_ = fixture(tmp_path)
    real_install = install.with_name("real-install")
    install.rename(real_install)
    install.symlink_to(real_install, target_is_directory=True)

    with pytest.raises(UpdaterError, match="symlink"):
        ForkAwareUpdater(policy).run(plan)

    assert (real_install / "payload.txt").read_text() == "old core\n"
    assert not Path(plan["transaction_root"]).exists()


def test_rejects_fork_origin_or_dirty_checkout_before_transaction(tmp_path: Path):
    policy, plan, _, _, _, _ = fixture(tmp_path)
    core = Path(plan["core_source"])
    git(core, "remote", "set-url", "origin", "https://example.invalid/evil.git")
    with pytest.raises(UpdaterError, match="origin mismatch"):
        ForkAwareUpdater(policy).run(plan)
    git(core, "remote", "set-url", "origin", FORK_URL)
    (core / "payload.txt").write_text("dirty\n")
    with pytest.raises(UpdaterError, match="must be clean"):
        ForkAwareUpdater(policy).run(plan)


@pytest.mark.parametrize("failed_phase", ["installed", "validated"])
def test_install_or_validation_failure_restores_source_dependency_and_service_state(tmp_path: Path, failed_phase: str):
    policy, plan, install, dependency, service, _ = fixture(tmp_path)
    before = ((install / "payload.txt").read_bytes(), dependency.read_bytes(), service.read_bytes())

    def phase(phase_name: str, paths: dict) -> None:
        if phase_name == "installed":
            Path(paths["dependency_state"]).write_text('{"generation":"new"}\n')
            Path(paths["service_state"]).write_text('{"active":false,"enabled":false}\n')
        if phase_name == failed_phase:
            raise RuntimeError("injected " + failed_phase + " failure")

    with pytest.raises(UpdaterError, match="rolled back"):
        ForkAwareUpdater(policy).run(plan, phase_hook=phase)

    assert ((install / "payload.txt").read_bytes(), dependency.read_bytes(), service.read_bytes()) == before
    transaction = next(Path(plan["transaction_root"]).iterdir())
    journal = json.loads((transaction / "transaction.json").read_text())
    assert journal["status"] == "rolled_back"
    assert journal["failure_phase"] == failed_phase


def test_cli_runs_local_plan_and_emits_bound_receipt(tmp_path: Path):
    policy, plan, install, *_ = fixture(tmp_path)
    policy_path = tmp_path / "policy.json"
    plan_path = tmp_path / "plan.json"
    policy_path.write_text(json.dumps(policy))
    plan_path.write_text(json.dumps(plan))
    command = Path(__file__).parents[3] / "bin/fr15_update_from_fork.py"

    completed = subprocess.run(
        [sys.executable, str(command), "--policy", str(policy_path), "--plan", str(plan_path)],
        text=True, capture_output=True, check=False,
    )

    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout)["status"] == "committed"
    assert (install / "payload.txt").read_text() == "new core\n"


def test_schema_accepts_receipt_and_execution_opens_no_network_socket(tmp_path: Path, monkeypatch):
    policy, plan, *_ = fixture(tmp_path)
    opened = []
    original = socket.socket

    def deny(*args, **kwargs):
        opened.append((args, kwargs))
        raise AssertionError("network socket attempted")

    monkeypatch.setattr(socket, "socket", deny)
    receipt = ForkAwareUpdater(policy).run(plan)
    monkeypatch.setattr(socket, "socket", original)
    schema = json.loads((Path(__file__).parents[3] / "schemas/fr15/updater-transaction.schema.json").read_text())
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(receipt)
    assert opened == []
