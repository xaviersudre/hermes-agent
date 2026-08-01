from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((ROOT / "schemas/fr15/release-state.schema.json").read_text())
BASELINE = json.loads((ROOT / "fixtures/fr15/baseline.json").read_text())
VALIDATOR = Draft202012Validator(SCHEMA)
CANDIDATE_COMMIT = "a" * 40
TRANSACTION_ID = "fr15-activation-" + "b" * 64


def valid_state(phase: str) -> dict:
    state = copy.deepcopy(BASELINE)
    state["phase"] = phase
    if phase == "baseline":
        return state

    state["candidate"] = {
        "commit": CANDIDATE_COMMIT,
        "parent": BASELINE["immutable_baseline"]["baseline_commit"],
        "tree": "c" * 40,
        "changed_paths": [
            "docs/fr15/release-contract.md",
            "fixtures/fr15/baseline.json",
            "schemas/fr15/release-state.schema.json",
        ],
    }
    state["authority"]["independent_qa"] = "pending"
    if phase == "candidate":
        return state

    state["authority"].update(
        {
            "independent_qa": "pass",
            "panoramix_stable_acceptance": True,
        }
    )
    if phase == "stable":
        return state

    state["authority"]["xavier_activation_authorization"] = {
        "authorization_id": "xavier-fr15-20260731T235900Z-0123456789abcdef",
        "protected_target": "/usr/local/lib/hermes-agent",
        "actions": [
            "install_candidate",
            "activate_candidate",
            "restart_hermes_gateway",
            "restart_hermes_webui",
        ],
    }
    state["activation"].update(
        {
            "status": "authorized",
            "transaction_id": TRANSACTION_ID,
            "rollback_handle": {
                "backup_ref": "refs/hermes/fr15/rollback/" + "d" * 40,
                "pre_activation_source_commit": "e" * 40,
                "dependency_snapshot_sha256": "f" * 64,
                "updater_sha256": "1" * 64,
                "manager_sha256": "2" * 64,
                "timer_state_sha256": "3" * 64,
            },
            "rollback_available": True,
        }
    )
    if phase == "activation_authorized":
        return state

    if phase == "active":
        state["activation"].update({"status": "active", "canaries_passed": True})
        state["authority"].update(
            {"post_activation_qa": "pass", "panoramix_final_acceptance": True}
        )
        return state

    if phase == "rolled_back":
        state["activation"]["status"] = "rolled_back"
        return state

    raise AssertionError(f"unknown phase: {phase}")


def errors(state: dict) -> list:
    return list(VALIDATOR.iter_errors(state))


@pytest.mark.parametrize(
    "phase",
    ["baseline", "candidate", "stable", "activation_authorized", "active", "rolled_back"],
)
def test_baseline_and_every_positive_phase_validate(phase: str):
    assert errors(valid_state(phase)) == []


@pytest.mark.parametrize("phase", ["stable", "activation_authorized", "active", "rolled_back"])
def test_qa_cannot_name_a_different_candidate_identity(phase: str):
    state = valid_state(phase)
    state["authority"]["qa_candidate_commit"] = "9" * 40
    assert errors(state)


def test_activation_authorization_cannot_name_a_different_candidate_identity():
    state = valid_state("activation_authorized")
    state["authority"]["xavier_activation_authorization"]["candidate_commit"] = "9" * 40
    assert errors(state)


@pytest.mark.parametrize(
    "mutation",
    [
        "missing_target",
        "wrong_target",
        "missing_actions",
        "missing_action",
        "extra_action",
        "empty_authorization",
        "placeholder_authorization",
    ],
)
def test_activation_authorization_fails_closed(mutation: str):
    state = valid_state("activation_authorized")
    authorization = state["authority"]["xavier_activation_authorization"]
    if mutation == "missing_target":
        del authorization["protected_target"]
    elif mutation == "wrong_target":
        authorization["protected_target"] = "/tmp/not-production"
    elif mutation == "missing_actions":
        del authorization["actions"]
    elif mutation == "missing_action":
        authorization["actions"].pop()
    elif mutation == "extra_action":
        authorization["actions"].append("fetch_remote")
    elif mutation == "empty_authorization":
        authorization["authorization_id"] = ""
    else:
        authorization["authorization_id"] = "x"
    assert errors(state)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("transaction_id", "x"),
        ("rollback_handle", "x"),
        ("rollback_handle", {}),
    ],
)
def test_activation_evidence_rejects_placeholder_handles(field: str, value):
    state = valid_state("activation_authorized")
    state["activation"][field] = value
    assert errors(state)


@pytest.mark.parametrize(
    "authorization_id",
    [
        "xavier-fr15-00000000T000000Z-0123456789abcdef",
        "xavier-fr15-20261331T235900Z-0123456789abcdef",
        "xavier-fr15-20260731T235900Z-0000000000000000",
    ],
)
def test_activation_authorization_rejects_shaped_placeholder_id(authorization_id: str):
    state = valid_state("activation_authorized")
    state["authority"]["xavier_activation_authorization"]["authorization_id"] = authorization_id
    assert errors(state)


@pytest.mark.parametrize(
    "utc",
    [
        "20260229T000000Z",
        "19000229T000000Z",
        "20260431T000000Z",
        "20260631T000000Z",
        "20260931T000000Z",
        "20261131T000000Z",
        "20260001T000000Z",
        "20260100T000000Z",
        "20260132T000000Z",
        "20260101T240000Z",
        "20260101T236000Z",
        "20260101T235960Z",
    ],
)
def test_activation_authorization_rejects_invalid_gregorian_utc(utc: str):
    state = valid_state("activation_authorized")
    authorization = state["authority"]["xavier_activation_authorization"]
    authorization["authorization_id"] = f"xavier-fr15-{utc}-0123456789abcdef"
    assert errors(state)


@pytest.mark.parametrize(
    "utc",
    [
        "20240229T000000Z",
        "20000229T000000Z",
        "20260228T235959Z",
        "20260430T235959Z",
        "20260101T000000Z",
        "20261231T235959Z",
    ],
)
def test_activation_authorization_accepts_valid_gregorian_utc(utc: str):
    state = valid_state("activation_authorized")
    authorization = state["authority"]["xavier_activation_authorization"]
    authorization["authorization_id"] = f"xavier-fr15-{utc}-0123456789abcdef"
    assert errors(state) == []


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("transaction_id", "fr15-activation-" + "0" * 64),
        ("backup_ref", "refs/hermes/fr15/rollback/" + "0" * 40),
        ("pre_activation_source_commit", "0" * 40),
        ("dependency_snapshot_sha256", "0" * 64),
        ("updater_sha256", "0" * 64),
        ("manager_sha256", "0" * 64),
        ("timer_state_sha256", "0" * 64),
    ],
)
def test_activation_evidence_rejects_shaped_placeholder_identity(field: str, value: str):
    state = valid_state("activation_authorized")
    if field == "transaction_id":
        state["activation"][field] = value
    else:
        state["activation"]["rollback_handle"][field] = value
    assert errors(state)
