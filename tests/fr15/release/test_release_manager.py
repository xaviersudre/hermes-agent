from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from lib.fr15.release.manager import ReleaseManager, ReleaseManagerError, canonical_json


CANDIDATE_COMMIT = "a" * 40
CANDIDATE_TREE = "b" * 40
BASELINE_COMMIT = "8efda34753f12cde2aef28948ee9eb95808da278"
FORK = "https://github.com/xaviersudre/hermes-agent.git"


def sha256(value: dict) -> str:
    return hashlib.sha256(canonical_json(value)).hexdigest()


def event(name: str) -> str:
    return f"fr15-event-{name}-" + "1" * 32


def candidate() -> dict:
    return {
        "schema_version": 1,
        "candidate_commit": CANDIDATE_COMMIT,
        "candidate_tree": CANDIDATE_TREE,
        "parent_commit": BASELINE_COMMIT,
        "branch": "fr15/release-manager",
        "source_worktree": "/root/worktrees/hermes-fr15-release",
    }


def test_discover_creates_bound_append_only_state_and_exact_replay_is_idempotent(tmp_path: Path):
    state_path = tmp_path / "state.json"
    manager = ReleaseManager(state_path)
    first = manager.discover(
        candidate(), event_id=event("discover"), recorded_at="2026-08-01T00:10:00Z"
    )
    replay = manager.discover(
        candidate(), event_id=event("discover"), recorded_at="2026-08-01T00:10:00Z"
    )

    assert first == replay
    assert first["current_state"] == "discovered"
    assert first["candidate"]["candidate_commit"] == CANDIDATE_COMMIT
    assert first["records"] == [
        {
            "sequence": 1,
            "state": "discovered",
            "event_id": event("discover"),
            "recorded_at": "2026-08-01T00:10:00Z",
            "input_sha256": sha256(candidate()),
            "details": {"candidate": candidate()},
        }
    ]
    assert json.loads(state_path.read_text()) == first


def assembled_evidence() -> dict:
    return {
        "schema_version": 1,
        "candidate_commit": CANDIDATE_COMMIT,
        "artifact_sha256": {
            "release_manager": "2" * 64,
            "candidate_package": "3" * 64,
        },
        "changed_paths": [
            "bin/fr15_release_manager.py",
            "lib/fr15/release/manager.py",
        ],
    }


def qualification_evidence() -> dict:
    return {
        "schema_version": 1,
        "candidate_commit": CANDIDATE_COMMIT,
        "checks": [
            {
                "command": "python -m pytest tests/fr15/release",
                "exit_code": 0,
                "output_sha256": "4" * 64,
            }
        ],
    }


def discovered_manager(tmp_path: Path, **manager_kwargs) -> ReleaseManager:
    manager = ReleaseManager(tmp_path / "state.json", **manager_kwargs)
    manager.discover(
        candidate(), event_id=event("discover"), recorded_at="2026-08-01T00:10:00Z"
    )
    return manager


def test_local_pipeline_is_strict_monotonic_and_candidate_ready_is_not_promotion(tmp_path: Path):
    manager = discovered_manager(tmp_path)
    manager.assemble(
        assembled_evidence(),
        event_id=event("assemble"),
        recorded_at="2026-08-01T00:11:00Z",
    )
    manager.qualify(
        qualification_evidence(),
        event_id=event("qualify"),
        recorded_at="2026-08-01T00:12:00Z",
    )
    state = manager.mark_candidate_ready(
        event_id=event("ready"), recorded_at="2026-08-01T00:13:00Z"
    )

    assert state["current_state"] == "candidate_ready"
    assert [record["state"] for record in state["records"]] == [
        "discovered",
        "assembled",
        "qualified",
        "candidate_ready",
    ]
    assert state["records"][-1]["details"] == {
        "remote_promotion_performed": False,
        "activation_performed": False,
    }
    assert "remote_ref" not in state
    assert "activation" not in state


def test_out_of_order_transition_and_event_reuse_with_different_input_fail_closed(tmp_path: Path):
    manager = discovered_manager(tmp_path)
    with pytest.raises(ReleaseManagerError, match="expected assembled"):
        manager.qualify(
            qualification_evidence(),
            event_id=event("qualify"),
            recorded_at="2026-08-01T00:12:00Z",
        )

    manager.assemble(
        assembled_evidence(),
        event_id=event("assemble"),
        recorded_at="2026-08-01T00:11:00Z",
    )
    changed = assembled_evidence()
    changed["artifact_sha256"]["candidate_package"] = "5" * 64
    with pytest.raises(ReleaseManagerError, match="replay"):
        manager.assemble(
            changed,
            event_id=event("assemble"),
            recorded_at="2026-08-01T00:11:00Z",
        )


def ready_manager(tmp_path: Path) -> ReleaseManager:
    manager = discovered_manager(
        tmp_path,
        trusted_remote_authority_sha256=sha256(remote_authority()),
        trusted_activation_authority_sha256=sha256(activation_authority()),
    )
    manager.assemble(
        assembled_evidence(),
        event_id=event("assemble"),
        recorded_at="2026-08-01T00:11:00Z",
    )
    manager.qualify(
        qualification_evidence(),
        event_id=event("qualify"),
        recorded_at="2026-08-01T00:12:00Z",
    )
    manager.mark_candidate_ready(
        event_id=event("ready"), recorded_at="2026-08-01T00:13:00Z"
    )
    return manager


def authority_token(kind: str) -> str:
    return f"fr15-{kind}-authority-" + "6" * 64


def remote_authority() -> dict:
    token = authority_token("remote")
    return {
        "schema_version": 1,
        "kind": "remote_promotion",
        "authority_id": "xavier-fr15-remote-promotion-20260801T001400Z-0123456789abcdef",
        "candidate_commit": CANDIDATE_COMMIT,
        "target_remote": FORK,
        "action": "create_remote_candidate_ref",
        "authority_token_sha256": hashlib.sha256(token.encode()).hexdigest(),
    }


def remote_response(authority: dict) -> dict:
    return {
        "schema_version": 1,
        "operation": "remote_promotion",
        "status": "succeeded",
        "candidate_commit": CANDIDATE_COMMIT,
        "remote_url": FORK,
        "remote_ref": "refs/heads/fr15/candidate-" + CANDIDATE_COMMIT,
        "request_sha256": sha256(authority),
    }


def activation_authority() -> dict:
    token = authority_token("activation")
    return {
        "schema_version": 1,
        "kind": "activation",
        "authority_id": "xavier-fr15-20260801T001500Z-0123456789abcdef",
        "candidate_commit": CANDIDATE_COMMIT,
        "protected_target": "/usr/local/lib/hermes-agent",
        "actions": [
            "install_candidate",
            "activate_candidate",
            "restart_hermes_gateway",
            "restart_hermes_webui",
        ],
        "authority_token_sha256": hashlib.sha256(token.encode()).hexdigest(),
        "rollback_handle": {
            "backup_ref": "refs/hermes/fr15/rollback/" + "7" * 40,
            "pre_activation_source_commit": "8" * 40,
            "dependency_snapshot_sha256": "9" * 64,
            "updater_sha256": "a" * 64,
            "manager_sha256": "b" * 64,
            "timer_state_sha256": "c" * 64,
        },
    }


def active_response(authority: dict) -> dict:
    return {
        "schema_version": 1,
        "operation": "activation",
        "status": "succeeded",
        "candidate_commit": CANDIDATE_COMMIT,
        "protected_target": "/usr/local/lib/hermes-agent",
        "request_sha256": sha256(authority),
        "canaries": {
            "gateway": "pass",
            "webui": "pass",
        },
        "rollback_preserved": True,
    }


def failure_evidence() -> dict:
    return {
        "schema_version": 1,
        "candidate_commit": CANDIDATE_COMMIT,
        "failed_operation": "local_qualification_recheck",
        "reason": "fixture failure",
        "rollback_required": False,
    }


def rollback_evidence() -> dict:
    return {
        "schema_version": 1,
        "candidate_commit": CANDIDATE_COMMIT,
        "restored_commit": CANDIDATE_COMMIT,
        "rollback_handle_sha256": None,
        "verification_sha256": "d" * 64,
        "status": "verified",
    }


def test_remote_and_activation_entry_points_refuse_without_separate_exact_authority(tmp_path: Path):
    manager = ready_manager(tmp_path)
    before = (tmp_path / "state.json").read_bytes()

    with pytest.raises(ReleaseManagerError, match="remote promotion authority"):
        manager.record_remote_promotion(
            remote_response(remote_authority()),
            authority=None,
            authority_token=None,
            event_id=event("promote"),
            recorded_at="2026-08-01T00:14:00Z",
        )
    assert (tmp_path / "state.json").read_bytes() == before

    with pytest.raises(ReleaseManagerError, match="token mismatch"):
        manager.record_remote_promotion(
            remote_response(remote_authority()),
            authority=remote_authority(),
            authority_token="wrong",
            event_id=event("promote"),
            recorded_at="2026-08-01T00:14:00Z",
        )
    assert (tmp_path / "state.json").read_bytes() == before


def test_authorized_external_receipts_record_remote_promoted_activation_ready_and_active(tmp_path: Path):
    manager = ready_manager(tmp_path)
    remote = remote_authority()
    promoted = manager.record_remote_promotion(
        remote_response(remote),
        authority=remote,
        authority_token=authority_token("remote"),
        event_id=event("promote"),
        recorded_at="2026-08-01T00:14:00Z",
    )
    assert promoted["current_state"] == "remote_promoted"

    activation = activation_authority()
    ready = manager.mark_activation_ready(
        activation,
        authority_token=authority_token("activation"),
        event_id=event("activation-ready"),
        recorded_at="2026-08-01T00:15:00Z",
    )
    assert ready["current_state"] == "activation_ready"
    active = manager.record_active(
        active_response(activation),
        authority=activation,
        authority_token=authority_token("activation"),
        event_id=event("active"),
        recorded_at="2026-08-01T00:16:00Z",
    )
    assert active["current_state"] == "active"
    assert manager._load() == active
    assert active["records"][-1]["details"]["local_execution_performed"] is False
    assert active["records"][-1]["details"]["external_receipt_sha256"] == sha256(
        active_response(activation)
    )


def test_failure_and_rollback_are_explicit_records_and_rollback_is_candidate_bound(tmp_path: Path):
    manager = ready_manager(tmp_path)
    failed = manager.record_failure(
        {
            "schema_version": 1,
            "candidate_commit": CANDIDATE_COMMIT,
            "failed_operation": "local_qualification_recheck",
            "reason": "fixture failure",
            "rollback_required": False,
        },
        event_id=event("failure"),
        recorded_at="2026-08-01T00:17:00Z",
    )
    assert failed["current_state"] == "failed"
    rolled = manager.record_rolled_back(
        {
            "schema_version": 1,
            "candidate_commit": CANDIDATE_COMMIT,
            "restored_commit": CANDIDATE_COMMIT,
            "rollback_handle_sha256": None,
            "verification_sha256": "d" * 64,
            "status": "verified",
        },
        event_id=event("rollback"),
        recorded_at="2026-08-01T00:18:00Z",
    )
    assert rolled["current_state"] == "rolled_back"
    assert [record["state"] for record in rolled["records"]][-2:] == [
        "failed",
        "rolled_back",
    ]


def test_exact_immediate_active_replay_returns_unchanged_durable_state(tmp_path: Path):
    manager = ready_manager(tmp_path)
    remote = remote_authority()
    manager.record_remote_promotion(
        remote_response(remote),
        authority=remote,
        authority_token=authority_token("remote"),
        event_id=event("promote"),
        recorded_at="2026-08-01T00:14:00Z",
    )
    authority = activation_authority()
    manager.mark_activation_ready(
        authority,
        authority_token=authority_token("activation"),
        event_id=event("activation-ready"),
        recorded_at="2026-08-01T00:15:00Z",
    )
    first = manager.record_active(
        active_response(authority),
        authority=authority,
        authority_token=authority_token("activation"),
        event_id=event("active"),
        recorded_at="2026-08-01T00:16:00Z",
    )
    before = manager.state_path.read_bytes()

    replay = manager.record_active(
        active_response(authority),
        authority=authority,
        authority_token=authority_token("activation"),
        event_id=event("active"),
        recorded_at="2026-08-01T00:16:00Z",
    )

    assert replay == first
    assert manager.state_path.read_bytes() == before
    mismatched = active_response(authority)
    mismatched["rollback_preserved"] = False
    with pytest.raises(ReleaseManagerError, match="replay"):
        manager.record_active(
            mismatched,
            authority=authority,
            authority_token=authority_token("activation"),
            event_id=event("active"),
            recorded_at="2026-08-01T00:16:00Z",
        )
    assert manager.state_path.read_bytes() == before


@pytest.mark.parametrize("invalid_token", [None, "wrong"], ids=["missing", "wrong"])
def test_exact_immediate_active_replay_requires_valid_authority_token(
    tmp_path: Path, invalid_token: str | None
):
    manager = ready_manager(tmp_path)
    remote = remote_authority()
    manager.record_remote_promotion(
        remote_response(remote),
        authority=remote,
        authority_token=authority_token("remote"),
        event_id=event("promote"),
        recorded_at="2026-08-01T00:14:00Z",
    )
    authority = activation_authority()
    manager.mark_activation_ready(
        authority,
        authority_token=authority_token("activation"),
        event_id=event("activation-ready"),
        recorded_at="2026-08-01T00:15:00Z",
    )
    manager.record_active(
        active_response(authority),
        authority=authority,
        authority_token=authority_token("activation"),
        event_id=event("active"),
        recorded_at="2026-08-01T00:16:00Z",
    )
    before = manager.state_path.read_bytes()

    with pytest.raises(ReleaseManagerError, match="authority token"):
        manager.record_active(
            active_response(authority),
            authority=authority,
            authority_token=invalid_token,
            event_id=event("active"),
            recorded_at="2026-08-01T00:16:00Z",
        )

    assert manager.state_path.read_bytes() == before


def test_exact_immediate_failure_replay_returns_unchanged_durable_state(tmp_path: Path):
    manager = ready_manager(tmp_path)
    first = manager.record_failure(
        failure_evidence(),
        event_id=event("failure"),
        recorded_at="2026-08-01T00:17:00Z",
    )
    before = manager.state_path.read_bytes()

    replay = manager.record_failure(
        failure_evidence(),
        event_id=event("failure"),
        recorded_at="2026-08-01T00:17:00Z",
    )

    assert replay == first
    assert manager.state_path.read_bytes() == before
    mismatched = failure_evidence()
    mismatched["reason"] = "different failure"
    with pytest.raises(ReleaseManagerError, match="replay"):
        manager.record_failure(
            mismatched,
            event_id=event("failure"),
            recorded_at="2026-08-01T00:17:00Z",
        )
    assert manager.state_path.read_bytes() == before


def test_exact_immediate_rollback_replay_returns_unchanged_durable_state(tmp_path: Path):
    manager = ready_manager(tmp_path)
    manager.record_failure(
        failure_evidence(),
        event_id=event("failure"),
        recorded_at="2026-08-01T00:17:00Z",
    )
    first = manager.record_rolled_back(
        rollback_evidence(),
        event_id=event("rollback"),
        recorded_at="2026-08-01T00:18:00Z",
    )
    before = manager.state_path.read_bytes()

    replay = manager.record_rolled_back(
        rollback_evidence(),
        event_id=event("rollback"),
        recorded_at="2026-08-01T00:18:00Z",
    )

    assert replay == first
    assert manager.state_path.read_bytes() == before
    mismatched = rollback_evidence()
    mismatched["verification_sha256"] = "e" * 64
    with pytest.raises(ReleaseManagerError, match="replay"):
        manager.record_rolled_back(
            mismatched,
            event_id=event("rollback"),
            recorded_at="2026-08-01T00:18:00Z",
        )
    assert manager.state_path.read_bytes() == before


def test_cli_executes_local_pipeline_and_remote_command_defaults_to_refusal(tmp_path: Path):
    cli = Path(__file__).resolve().parents[3] / "bin" / "fr15_release_manager.py"
    state = tmp_path / "state.json"

    def invoke(command: str, payload: dict | None = None) -> subprocess.CompletedProcess:
        input_path = tmp_path / f"{command}.json"
        recorded_at = {
            "discover": "2026-08-01T00:20:00Z",
            "assemble": "2026-08-01T00:21:00Z",
            "qualify": "2026-08-01T00:22:00Z",
            "candidate-ready": "2026-08-01T00:23:00Z",
            "remote-promote": "2026-08-01T00:24:00Z",
        }[command]
        args = [
            sys.executable,
            str(cli),
            command,
            "--state-file",
            str(state),
            "--event-id",
            event(command),
            "--recorded-at",
            recorded_at,
        ]
        if payload is not None:
            input_path.write_text(json.dumps(payload))
            args.extend(["--input-file", str(input_path)])
        return subprocess.run(
            args,
            text=True,
            capture_output=True,
            env={**os.environ, "PYTHONPATH": str(cli.parents[1])},
        )

    assert invoke("discover", candidate()).returncode == 0
    assert invoke("assemble", assembled_evidence()).returncode == 0
    assert invoke("qualify", qualification_evidence()).returncode == 0
    ready = invoke("candidate-ready")
    assert ready.returncode == 0
    assert json.loads(ready.stdout)["current_state"] == "candidate_ready"

    refused = invoke("remote-promote", remote_response(remote_authority()))
    assert refused.returncode == 2
    assert "remote promotion authority document is required" in refused.stderr
    assert json.loads(state.read_text())["current_state"] == "candidate_ready"


def test_machine_readable_state_and_adapter_contracts_validate_real_fixtures(tmp_path: Path):
    root = Path(__file__).resolve().parents[3]
    manager = ready_manager(tmp_path)
    remote = remote_authority()
    manager.record_remote_promotion(
        remote_response(remote),
        authority=remote,
        authority_token=authority_token("remote"),
        event_id=event("promote"),
        recorded_at="2026-08-01T00:14:00Z",
    )
    activation = activation_authority()
    manager.mark_activation_ready(
        activation,
        authority_token=authority_token("activation"),
        event_id=event("activation-ready"),
        recorded_at="2026-08-01T00:15:00Z",
    )
    state = manager.record_active(
        active_response(activation),
        authority=activation,
        authority_token=authority_token("activation"),
        event_id=event("active"),
        recorded_at="2026-08-01T00:16:00Z",
    )

    state_schema = json.loads(
        (root / "schemas/fr15/local-release-state.schema.json").read_text()
    )
    Draft202012Validator.check_schema(state_schema)
    assert list(Draft202012Validator(state_schema).iter_errors(state)) == []
    assert state_schema["properties"]["current_state"]["enum"] == [
        "discovered",
        "assembled",
        "qualified",
        "candidate_ready",
        "remote_promoted",
        "activation_ready",
        "active",
        "failed",
        "rolled_back",
    ]

    contract_root = root / "adapters/fr15/updater-contract"
    for name in ("remote-promotion-response", "activation-response"):
        schema = json.loads((contract_root / f"{name}.schema.json").read_text())
        fixture = json.loads((contract_root / "fixtures" / f"{name}.json").read_text())
        Draft202012Validator.check_schema(schema)
        assert list(Draft202012Validator(schema).iter_errors(fixture)) == []


def test_invalid_gregorian_record_time_and_tampered_journal_fail_closed(tmp_path: Path):
    manager = ReleaseManager(tmp_path / "invalid.json")
    with pytest.raises(ReleaseManagerError, match="explicit UTC"):
        manager.discover(
            candidate(),
            event_id=event("discover"),
            recorded_at="2026-02-29T00:00:00Z",
        )

    manager = discovered_manager(tmp_path / "tampered")
    state_path = tmp_path / "tampered" / "state.json"
    state = json.loads(state_path.read_text())
    state["current_state"] = "candidate_ready"
    state_path.write_text(json.dumps(state))
    with pytest.raises(ReleaseManagerError, match="does not match journal"):
        manager.assemble(
            assembled_evidence(),
            event_id=event("assemble"),
            recorded_at="2026-08-01T00:11:00Z",
        )


def test_external_authority_requires_separate_trusted_document_anchor(tmp_path: Path):
    manager = ready_manager(tmp_path)
    remote = remote_authority()
    untrusted = dict(remote)
    untrusted["authority_id"] = (
        "xavier-fr15-remote-promotion-20260801T001401Z-fedcba9876543210"
    )
    token = authority_token("remote")
    untrusted["authority_token_sha256"] = hashlib.sha256(token.encode()).hexdigest()
    with pytest.raises(ReleaseManagerError, match="trusted authority digest"):
        manager.record_remote_promotion(
            remote_response(untrusted),
            authority=untrusted,
            authority_token=token,
            event_id=event("untrusted-promote"),
            recorded_at="2026-08-01T00:14:01Z",
        )


def test_assembly_rejects_exact_file_prefix_squatting(tmp_path: Path):
    manager = discovered_manager(tmp_path)
    evidence = assembled_evidence()
    evidence["changed_paths"] = ["bin/fr15_release_manager.py.evil"]
    with pytest.raises(ReleaseManagerError, match="changed-path scope"):
        manager.assemble(
            evidence,
            event_id=event("assemble"),
            recorded_at="2026-08-01T00:11:00Z",
        )


def test_persisted_journal_details_are_revalidated_before_transition(tmp_path: Path):
    manager = discovered_manager(tmp_path)
    state_path = tmp_path / "state.json"
    state = json.loads(state_path.read_text())
    state["records"][0]["details"]["candidate"]["candidate_commit"] = "e" * 40
    state_path.write_text(json.dumps(state))
    with pytest.raises(ReleaseManagerError, match="journal"):
        manager.assemble(
            assembled_evidence(),
            event_id=event("assemble"),
            recorded_at="2026-08-01T00:11:00Z",
        )


def test_external_rollback_must_bind_recorded_rollback_handle(tmp_path: Path):
    manager = ready_manager(tmp_path)
    remote = remote_authority()
    manager.record_remote_promotion(
        remote_response(remote),
        authority=remote,
        authority_token=authority_token("remote"),
        event_id=event("promote"),
        recorded_at="2026-08-01T00:14:00Z",
    )
    activation = activation_authority()
    manager.mark_activation_ready(
        activation,
        authority_token=authority_token("activation"),
        event_id=event("activation-ready"),
        recorded_at="2026-08-01T00:15:00Z",
    )
    with pytest.raises(ReleaseManagerError, match="rollback handle"):
        manager.record_rolled_back(
            {
                "schema_version": 1,
                "candidate_commit": CANDIDATE_COMMIT,
                "restored_commit": activation["rollback_handle"][
                    "pre_activation_source_commit"
                ],
                "rollback_handle_sha256": "f" * 64,
                "verification_sha256": "d" * 64,
                "status": "verified",
            },
            event_id=event("rollback"),
            recorded_at="2026-08-01T00:18:00Z",
        )
    rolled = manager.record_rolled_back(
        {
            "schema_version": 1,
            "candidate_commit": CANDIDATE_COMMIT,
            "restored_commit": activation["rollback_handle"][
                "pre_activation_source_commit"
            ],
            "rollback_handle_sha256": sha256(activation["rollback_handle"]),
            "verification_sha256": "d" * 64,
            "status": "verified",
        },
        event_id=event("rollback"),
        recorded_at="2026-08-01T00:18:00Z",
    )
    assert rolled["current_state"] == "rolled_back"


def test_concurrent_transitions_are_serialized_without_lost_update(tmp_path: Path):
    manager = discovered_manager(tmp_path)
    cli = Path(__file__).resolve().parents[3] / "bin" / "fr15_release_manager.py"
    payload = tmp_path / "assembly.json"
    payload.write_text(json.dumps(assembled_evidence()))
    base = [
        sys.executable,
        str(cli),
        "assemble",
        "--state-file",
        str(manager.state_path),
        "--input-file",
        str(payload),
        "--recorded-at",
        "2026-08-01T00:11:00Z",
    ]
    env = {**os.environ, "PYTHONPATH": str(cli.parents[1])}
    first = subprocess.Popen(
        base + ["--event-id", event("concurrent-one")],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )
    second = subprocess.Popen(
        base + ["--event-id", event("concurrent-two")],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )
    results = [first.communicate(), second.communicate()]
    codes = sorted([first.returncode, second.returncode])
    assert codes == [0, 2], results
    state = json.loads(manager.state_path.read_text())
    assert state["current_state"] == "assembled"
    assert [record["sequence"] for record in state["records"]] == [1, 2]


def test_assembly_rejects_parent_traversal_in_scoped_path(tmp_path: Path):
    manager = discovered_manager(tmp_path)
    evidence = assembled_evidence()
    evidence["changed_paths"] = ["lib/fr15/release/../../../outside"]
    with pytest.raises(ReleaseManagerError, match="changed-path scope"):
        manager.assemble(
            evidence,
            event_id=event("traversal"),
            recorded_at="2026-08-01T00:11:00Z",
        )


def test_numeric_commit_and_hash_identities_fail_closed(tmp_path: Path):
    numeric = candidate()
    numeric["candidate_commit"] = int("1" * 40)
    numeric["candidate_tree"] = int("2" * 40)
    with pytest.raises(ReleaseManagerError, match="commit identity"):
        ReleaseManager(tmp_path / "state.json").discover(
            numeric,
            event_id=event("numeric"),
            recorded_at="2026-08-01T00:10:00Z",
        )


def test_remote_authority_timestamp_must_match_promotion_record(tmp_path: Path):
    stale = remote_authority()
    stale["authority_id"] = (
        "xavier-fr15-remote-promotion-20200731T001400Z-0123456789abcdef"
    )
    manager = discovered_manager(
        tmp_path,
        trusted_remote_authority_sha256=sha256(stale),
        trusted_activation_authority_sha256=sha256(activation_authority()),
    )
    manager.assemble(
        assembled_evidence(),
        event_id=event("assemble"),
        recorded_at="2026-08-01T00:11:00Z",
    )
    manager.qualify(
        qualification_evidence(),
        event_id=event("qualify"),
        recorded_at="2026-08-01T00:12:00Z",
    )
    manager.mark_candidate_ready(
        event_id=event("ready"), recorded_at="2026-08-01T00:13:00Z"
    )
    with pytest.raises(ReleaseManagerError, match="authority mismatch"):
        manager.record_remote_promotion(
            remote_response(stale),
            authority=stale,
            authority_token=authority_token("remote"),
            event_id=event("stale"),
            recorded_at="2026-08-01T00:14:00Z",
        )


def test_recomputed_unkeyed_digests_cannot_make_failed_receipt_successful(tmp_path: Path):
    manager = ready_manager(tmp_path)
    remote = remote_authority()
    manager.record_remote_promotion(
        remote_response(remote),
        authority=remote,
        authority_token=authority_token("remote"),
        event_id=event("promote"),
        recorded_at="2026-08-01T00:14:00Z",
    )
    state = json.loads(manager.state_path.read_text())
    record = state["records"][-1]
    record["details"]["external_receipt"]["status"] = "failed"
    record["details"]["external_receipt_sha256"] = sha256(
        record["details"]["external_receipt"]
    )
    record["input_sha256"] = sha256(
        {
            "authority": record["details"]["authority"],
            "response": record["details"]["external_receipt"],
        }
    )
    manager.state_path.write_text(json.dumps(state))
    with pytest.raises(ReleaseManagerError, match="receipt mismatch"):
        manager.mark_activation_ready(
            activation_authority(),
            authority_token=authority_token("activation"),
            event_id=event("tampered"),
            recorded_at="2026-08-01T00:15:00Z",
        )


@pytest.mark.parametrize(
    "recorded_at",
    ["2026-08-01T00:09:00Z", "2026-08-01T00:10:00Z"],
    ids=["backdated", "equal"],
)
def test_ordinary_transition_time_must_be_strictly_later_than_predecessor(
    tmp_path: Path, recorded_at: str
):
    manager = discovered_manager(tmp_path)
    before = manager.state_path.read_bytes()

    with pytest.raises(ReleaseManagerError, match="strictly later"):
        manager.assemble(
            assembled_evidence(),
            event_id=event("bad-time-assemble"),
            recorded_at=recorded_at,
        )

    assert manager.state_path.read_bytes() == before


@pytest.mark.parametrize(
    "recorded_at,authority_utc",
    [
        ("2026-08-01T00:01:00Z", "20260801T000100Z"),
        ("2026-08-01T00:13:00Z", "20260801T001300Z"),
    ],
    ids=["backdated", "equal"],
)
def test_remote_authority_cannot_pair_with_non_increasing_record_time(
    tmp_path: Path, recorded_at: str, authority_utc: str
):
    manager = ready_manager(tmp_path)
    authority = remote_authority()
    authority["authority_id"] = (
        f"xavier-fr15-remote-promotion-{authority_utc}-0123456789abcdef"
    )
    manager.trusted_remote_authority_sha256 = sha256(authority)
    before = manager.state_path.read_bytes()

    with pytest.raises(ReleaseManagerError, match="strictly later"):
        manager.record_remote_promotion(
            remote_response(authority),
            authority=authority,
            authority_token=authority_token("remote"),
            event_id=event("bad-time-promote"),
            recorded_at=recorded_at,
        )

    assert manager.state_path.read_bytes() == before


@pytest.mark.parametrize(
    "recorded_at,authority_utc",
    [
        ("2026-08-01T00:01:00Z", "20260801T000100Z"),
        ("2026-08-01T00:14:00Z", "20260801T001400Z"),
    ],
    ids=["backdated", "equal"],
)
def test_activation_authority_cannot_pair_with_non_increasing_readiness_time(
    tmp_path: Path, recorded_at: str, authority_utc: str
):
    manager = ready_manager(tmp_path)
    remote = remote_authority()
    manager.record_remote_promotion(
        remote_response(remote),
        authority=remote,
        authority_token=authority_token("remote"),
        event_id=event("promote"),
        recorded_at="2026-08-01T00:14:00Z",
    )
    authority = activation_authority()
    authority["authority_id"] = (
        f"xavier-fr15-{authority_utc}-0123456789abcdef"
    )
    manager.trusted_activation_authority_sha256 = sha256(authority)
    before = manager.state_path.read_bytes()

    with pytest.raises(ReleaseManagerError, match="strictly later"):
        manager.mark_activation_ready(
            authority,
            authority_token=authority_token("activation"),
            event_id=event("bad-time-activation-ready"),
            recorded_at=recorded_at,
        )

    assert manager.state_path.read_bytes() == before


@pytest.mark.parametrize(
    "recorded_at",
    ["2026-08-01T00:14:00Z", "2026-08-01T00:15:00Z"],
    ids=["backdated", "equal"],
)
def test_active_time_must_be_strictly_later_than_activation_ready(
    tmp_path: Path, recorded_at: str
):
    manager = ready_manager(tmp_path)
    remote = remote_authority()
    manager.record_remote_promotion(
        remote_response(remote),
        authority=remote,
        authority_token=authority_token("remote"),
        event_id=event("promote"),
        recorded_at="2026-08-01T00:14:00Z",
    )
    authority = activation_authority()
    manager.mark_activation_ready(
        authority,
        authority_token=authority_token("activation"),
        event_id=event("activation-ready"),
        recorded_at="2026-08-01T00:15:00Z",
    )
    before = manager.state_path.read_bytes()

    with pytest.raises(ReleaseManagerError, match="strictly later"):
        manager.record_active(
            active_response(authority),
            authority=authority,
            authority_token=authority_token("activation"),
            event_id=event("bad-time-active"),
            recorded_at=recorded_at,
        )

    assert manager.state_path.read_bytes() == before


@pytest.mark.parametrize(
    "recorded_at",
    ["2026-08-01T00:12:00Z", "2026-08-01T00:13:00Z"],
    ids=["backdated", "equal"],
)
def test_failure_time_must_be_strictly_later_than_predecessor(
    tmp_path: Path, recorded_at: str
):
    manager = ready_manager(tmp_path)
    before = manager.state_path.read_bytes()

    with pytest.raises(ReleaseManagerError, match="strictly later"):
        manager.record_failure(
            failure_evidence(),
            event_id=event("bad-time-failure"),
            recorded_at=recorded_at,
        )

    assert manager.state_path.read_bytes() == before


@pytest.mark.parametrize(
    "recorded_at",
    ["2026-08-01T00:16:00Z", "2026-08-01T00:17:00Z"],
    ids=["backdated", "equal"],
)
def test_rollback_time_must_be_strictly_later_than_predecessor(
    tmp_path: Path, recorded_at: str
):
    manager = ready_manager(tmp_path)
    manager.record_failure(
        failure_evidence(),
        event_id=event("failure"),
        recorded_at="2026-08-01T00:17:00Z",
    )
    before = manager.state_path.read_bytes()

    with pytest.raises(ReleaseManagerError, match="strictly later"):
        manager.record_rolled_back(
            rollback_evidence(),
            event_id=event("bad-time-rollback"),
            recorded_at=recorded_at,
        )

    assert manager.state_path.read_bytes() == before


@pytest.mark.parametrize(
    "tampered_time",
    ["2026-08-01T00:09:00Z", "2026-08-01T00:10:00Z"],
    ids=["backward", "equal"],
)
def test_load_rejects_persisted_non_increasing_journal_times(
    tmp_path: Path, tampered_time: str
):
    manager = discovered_manager(tmp_path)
    manager.assemble(
        assembled_evidence(),
        event_id=event("assemble"),
        recorded_at="2026-08-01T00:11:00Z",
    )
    state = json.loads(manager.state_path.read_text())
    state["records"][1]["recorded_at"] = tampered_time
    manager.state_path.write_text(json.dumps(state))

    with pytest.raises(ReleaseManagerError, match="strictly increasing"):
        manager._load()


def test_exact_transition_replay_remains_idempotent(tmp_path: Path):
    manager = discovered_manager(tmp_path)
    first = manager.assemble(
        assembled_evidence(),
        event_id=event("assemble"),
        recorded_at="2026-08-01T00:11:00Z",
    )

    replay = manager.assemble(
        assembled_evidence(),
        event_id=event("assemble"),
        recorded_at="2026-08-01T00:11:00Z",
    )

    assert replay == first
