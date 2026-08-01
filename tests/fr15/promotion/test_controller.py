from __future__ import annotations

import hashlib
import json
import os
import subprocess
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from lib.fr15.promotion.controller import PromotionController, PromotionError, canonical_json


ZERO = "0" * 40


def git(repo: Path, *args: str, input_text: str | None = None) -> str:
    env = {
        **os.environ,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_AUTHOR_NAME": "FR15 Test",
        "GIT_AUTHOR_EMAIL": "fr15@example.invalid",
        "GIT_COMMITTER_NAME": "FR15 Test",
        "GIT_COMMITTER_EMAIL": "fr15@example.invalid",
    }
    result = subprocess.run(
        ["git", "--git-dir", str(repo), *args],
        input=input_text,
        text=True,
        capture_output=True,
        env=env,
        check=True,
    )
    return result.stdout.strip()


def commit(repo: Path, message: str, parent: str | None = None) -> str:
    blob = git(repo, "hash-object", "-w", "--stdin", input_text=message)
    tree = git(repo, "mktree", input_text=f"100644 blob {blob}\tartifact.txt\n")
    args = ["commit-tree", tree, "-m", message]
    if parent is not None:
        args.extend(["-p", parent])
    return git(repo, *args)


@pytest.fixture
def bare_repo(tmp_path: Path) -> tuple[Path, str, str]:
    repo = tmp_path / "fork.git"
    subprocess.run(["git", "init", "--bare", str(repo)], check=True, capture_output=True)
    old = commit(repo, "old stable")
    candidate = commit(repo, "accepted candidate", old)
    git(repo, "update-ref", "refs/heads/stable", old, ZERO)
    return repo, old, candidate


def acceptance(candidate: str) -> dict:
    return {
        "schema_version": 1,
        "decision": "accepted",
        "acceptance_id": "fr15-acceptance-20260801-0123456789abcdef",
        "candidate_commit": candidate,
        "evidence_sha256": "a" * 64,
    }


def digest(value: dict) -> str:
    return hashlib.sha256(canonical_json(value)).hexdigest()


def request(old: str, candidate: str) -> dict:
    document = acceptance(candidate)
    return {
        "schema_version": 1,
        "promotion_id": "fr15-promotion-20260801-0123456789abcdef",
        "target_ref": "refs/heads/stable",
        "expected_head": old,
        "candidate_commit": candidate,
        "acceptance": document,
    }


def test_replacement_ref_cannot_forge_candidate_ancestry(
    bare_repo: tuple[Path, str, str], tmp_path: Path
):
    repo, old, _ = bare_repo
    unrelated = commit(repo, "raw unrelated candidate")
    replacement = commit(repo, "replacement candidate", old)
    git(repo, "update-ref", f"refs/replace/{unrelated}", replacement, ZERO)
    payload = request(old, unrelated)
    controller = PromotionController(
        repo,
        tmp_path / "replacement-state.json",
        trusted_acceptance_sha256=digest(payload["acceptance"]),
    )

    with pytest.raises(PromotionError, match="not a descendant"):
        controller.promote(payload)

    assert git(repo, "rev-parse", "refs/heads/stable") == old
    assert not controller.state_path.exists()


def test_graft_cannot_forge_candidate_ancestry(
    bare_repo: tuple[Path, str, str], tmp_path: Path
):
    repo, old, _ = bare_repo
    unrelated = commit(repo, "raw unrelated grafted candidate")
    (repo / "info" / "grafts").write_text(f"{unrelated} {old}\n", encoding="ascii")
    payload = request(old, unrelated)
    controller = PromotionController(
        repo,
        tmp_path / "graft-state.json",
        trusted_acceptance_sha256=digest(payload["acceptance"]),
    )

    with pytest.raises(PromotionError, match="not a descendant"):
        controller.promote(payload)

    assert git(repo, "rev-parse", "refs/heads/stable") == old
    assert not controller.state_path.exists()


def test_replacement_ref_cannot_make_a_non_commit_candidate_look_like_a_commit(
    bare_repo: tuple[Path, str, str], tmp_path: Path
):
    repo, old, _ = bare_repo
    raw_blob = git(repo, "hash-object", "-w", "--stdin", input_text="raw blob candidate")
    replacement = commit(repo, "replacement commit", old)
    git(repo, "update-ref", f"refs/replace/{raw_blob}", replacement, ZERO)
    payload = request(old, raw_blob)
    controller = PromotionController(
        repo,
        tmp_path / "replacement-type-state.json",
        trusted_acceptance_sha256=digest(payload["acceptance"]),
    )

    with pytest.raises(PromotionError, match="not a local commit object"):
        controller.promote(payload)

    assert git(repo, "rev-parse", "refs/heads/stable") == old
    assert not controller.state_path.exists()


def test_promotes_expected_stable_head_and_preserves_immutable_rollback_ref(
    bare_repo: tuple[Path, str, str], tmp_path: Path
):
    repo, old, candidate = bare_repo
    payload = request(old, candidate)
    controller = PromotionController(
        repo,
        tmp_path / "promotion-state.json",
        trusted_acceptance_sha256=digest(payload["acceptance"]),
    )

    state = controller.promote(payload)

    assert state["status"] == "promoted"
    assert git(repo, "rev-parse", "refs/heads/stable") == candidate
    assert git(repo, "rev-parse", state["rollback_ref"]) == old
    assert state["expected_head"] == old
    assert state["candidate_commit"] == candidate
    assert state["network_operation_performed"] is False
    assert state["remote_operation_performed"] is False
    assert json.loads(controller.state_path.read_text()) == state


def test_exact_replay_is_idempotent_and_revalidates_both_refs(
    bare_repo: tuple[Path, str, str], tmp_path: Path
):
    repo, old, candidate = bare_repo
    payload = request(old, candidate)
    controller = PromotionController(
        repo,
        tmp_path / "promotion-state.json",
        trusted_acceptance_sha256=digest(payload["acceptance"]),
    )
    first = controller.promote(payload)
    before = controller.state_path.read_bytes()

    replay = controller.promote(payload)

    assert replay == first
    assert controller.state_path.read_bytes() == before
    git(repo, "update-ref", first["rollback_ref"], candidate, old)
    with pytest.raises(PromotionError, match="tampered"):
        controller.promote(payload)
    assert git(repo, "rev-parse", "refs/heads/stable") == candidate


def test_candidate_already_at_target_without_state_is_ambiguous_and_refused(
    bare_repo: tuple[Path, str, str], tmp_path: Path
):
    repo, old, candidate = bare_repo
    payload = request(old, candidate)
    git(repo, "update-ref", "refs/heads/stable", candidate, old)
    controller = PromotionController(
        repo,
        tmp_path / "promotion-state.json",
        trusted_acceptance_sha256=digest(payload["acceptance"]),
    )

    with pytest.raises(PromotionError, match="ambiguous"):
        controller.promote(payload)

    assert not controller.state_path.exists()
    assert git(repo, "rev-parse", "refs/heads/stable") == candidate


def test_cli_promotes_only_the_local_bare_repository(
    bare_repo: tuple[Path, str, str], tmp_path: Path
):
    repo, old, candidate = bare_repo
    payload = request(old, candidate)
    request_path = tmp_path / "request.json"
    state_path = tmp_path / "state.json"
    request_path.write_text(json.dumps(payload))
    cli = Path(__file__).resolve().parents[3] / "bin" / "fr15_promote_stable.py"

    result = subprocess.run(
        [
            str(cli),
            "--repository",
            str(repo),
            "--state-file",
            str(state_path),
            "--input-file",
            str(request_path),
            "--trusted-acceptance-sha256",
            digest(payload["acceptance"]),
        ],
        text=True,
        capture_output=True,
        env={**os.environ, "PYTHONPATH": str(cli.parents[1])},
    )

    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["status"] == "promoted"
    assert git(repo, "rev-parse", "refs/heads/stable") == candidate


def test_stale_head_and_untrusted_acceptance_leave_refs_and_state_untouched(
    bare_repo: tuple[Path, str, str], tmp_path: Path
):
    repo, old, candidate = bare_repo
    stale = request("f" * 40, candidate)
    stale_controller = PromotionController(
        repo,
        tmp_path / "stale.json",
        trusted_acceptance_sha256=digest(stale["acceptance"]),
    )
    with pytest.raises(PromotionError, match="stale"):
        stale_controller.promote(stale)
    assert git(repo, "rev-parse", "refs/heads/stable") == old
    assert not stale_controller.state_path.exists()

    payload = request(old, candidate)
    untrusted = PromotionController(
        repo,
        tmp_path / "untrusted.json",
        trusted_acceptance_sha256="b" * 64,
    )
    with pytest.raises(PromotionError, match="trusted acceptance"):
        untrusted.promote(payload)
    assert git(repo, "rev-parse", "refs/heads/stable") == old
    assert not untrusted.state_path.exists()


def test_remote_configured_or_non_bare_repository_is_refused_by_default(
    bare_repo: tuple[Path, str, str], tmp_path: Path
):
    repo, old, candidate = bare_repo
    payload = request(old, candidate)
    git(repo, "config", "remote.origin.url", "https://example.invalid/fork.git")
    controller = PromotionController(
        repo,
        tmp_path / "remote.json",
        trusted_acceptance_sha256=digest(payload["acceptance"]),
    )
    with pytest.raises(PromotionError, match="must not define remotes"):
        controller.promote(payload)
    assert git(repo, "rev-parse", "refs/heads/stable") == old
    assert not controller.state_path.exists()

    working = tmp_path / "working"
    subprocess.run(["git", "init", str(working)], check=True, capture_output=True)
    non_bare = PromotionController(
        working,
        tmp_path / "non-bare.json",
        trusted_acceptance_sha256=digest(payload["acceptance"]),
    )
    with pytest.raises(PromotionError, match="must be bare"):
        non_bare.promote(payload)


@pytest.mark.parametrize("conditional", [False, True], ids=["include", "include-if"])
def test_remote_from_local_include_is_refused_before_mutation(
    bare_repo: tuple[Path, str, str], tmp_path: Path, conditional: bool
):
    repo, old, candidate = bare_repo
    included = tmp_path / "included.cfg"
    included.write_text(
        '[remote "origin"]\n\turl = https://example.invalid/fork.git\n',
        encoding="utf-8",
    )
    include_key = (
        f"includeIf.gitdir:{repo}.path" if conditional else "include.path"
    )
    git(repo, "config", "--local", include_key, str(included))
    assert (
        git(repo, "config", "--includes", "--local", "--get-regexp", r"^remote\.")
        == "remote.origin.url https://example.invalid/fork.git"
    )
    payload = request(old, candidate)
    controller = PromotionController(
        repo,
        tmp_path / "included-remote.json",
        trusted_acceptance_sha256=digest(payload["acceptance"]),
    )

    with pytest.raises(PromotionError, match="must not define remotes"):
        controller.promote(payload)

    assert git(repo, "rev-parse", "refs/heads/stable") == old
    assert not controller.state_path.exists()


def test_prepared_state_with_completed_refs_is_ambiguous_not_silently_reconciled(
    bare_repo: tuple[Path, str, str], tmp_path: Path
):
    repo, old, candidate = bare_repo
    payload = request(old, candidate)
    controller = PromotionController(
        repo,
        tmp_path / "state.json",
        trusted_acceptance_sha256=digest(payload["acceptance"]),
    )
    promoted = controller.promote(payload)
    prepared = dict(promoted)
    prepared["status"] = "prepared"
    controller.state_path.write_text(json.dumps(prepared))

    with pytest.raises(PromotionError, match="ambiguous"):
        controller.promote(payload)

    assert git(repo, "rev-parse", "refs/heads/stable") == candidate
    assert git(repo, "rev-parse", promoted["rollback_ref"]) == old


def test_transaction_expected_old_guard_refuses_a_concurrent_head_change(
    bare_repo: tuple[Path, str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    repo, old, candidate = bare_repo
    payload = request(old, candidate)
    controller = PromotionController(
        repo,
        tmp_path / "state.json",
        trusted_acceptance_sha256=digest(payload["acceptance"]),
    )
    original_git = controller._git
    raced = False

    def race_git(*args: str, **kwargs):
        nonlocal raced
        if args[:2] == ("update-ref", "--stdin") and not raced:
            raced = True
            git(repo, "update-ref", "refs/heads/stable", candidate, old)
        return original_git(*args, **kwargs)

    monkeypatch.setattr(controller, "_git", race_git)
    with pytest.raises(PromotionError, match="transaction refused"):
        controller.promote(payload)

    state = json.loads(controller.state_path.read_text())
    assert state["status"] == "prepared"
    assert git(repo, "rev-parse", "refs/heads/stable") == candidate
    assert controller._direct_ref(state["rollback_ref"]) is None


def test_promotion_state_matches_machine_readable_schema(
    bare_repo: tuple[Path, str, str], tmp_path: Path
):
    repo, old, candidate = bare_repo
    payload = request(old, candidate)
    controller = PromotionController(
        repo,
        tmp_path / "state.json",
        trusted_acceptance_sha256=digest(payload["acceptance"]),
    )
    state = controller.promote(payload)
    root = Path(__file__).resolve().parents[3]
    schema = json.loads(
        (root / "schemas/fr15/promotion-state.schema.json").read_text()
    )

    Draft202012Validator.check_schema(schema)
    assert list(Draft202012Validator(schema).iter_errors(state)) == []


def test_repository_and_state_symlinks_are_refused(
    bare_repo: tuple[Path, str, str], tmp_path: Path
):
    repo, old, candidate = bare_repo
    payload = request(old, candidate)
    repository_link = tmp_path / "fork-link.git"
    repository_link.symlink_to(repo, target_is_directory=True)
    linked_repository = PromotionController(
        repository_link,
        tmp_path / "repo-link-state.json",
        trusted_acceptance_sha256=digest(payload["acceptance"]),
    )
    with pytest.raises(PromotionError, match="real local directory"):
        linked_repository.promote(payload)
    assert git(repo, "rev-parse", "refs/heads/stable") == old

    real_state = tmp_path / "real-state.json"
    real_state.write_text("{}")
    state_link = tmp_path / "state-link.json"
    state_link.symlink_to(real_state)
    linked_state = PromotionController(
        repo,
        state_link,
        trusted_acceptance_sha256=digest(payload["acceptance"]),
    )
    with pytest.raises(PromotionError, match="must not be a symlink"):
        linked_state.promote(payload)
    assert json.loads(real_state.read_text()) == {}
    assert git(repo, "rev-parse", "refs/heads/stable") == old
