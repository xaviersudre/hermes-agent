"""Fail-closed local FR #15 release state manager.

This module only validates evidence and atomically records local state.  It has no
network, Git, updater, systemd, deployment, or restart integration.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import stat
import tempfile
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any, Dict


BASELINE_COMMIT = "8efda34753f12cde2aef28948ee9eb95808da278"
BRANCH = "fr15/release-manager"
WORKTREE = "/root/worktrees/hermes-fr15-release"
SHA1 = re.compile(r"^(?!0{40}$)[0-9a-f]{40}$")
SHA256 = re.compile(r"^(?!0{64}$)[0-9a-f]{64}$")
EVENT_ID = re.compile(r"^fr15-event-[a-z0-9][a-z0-9-]{0,62}-(?!0{32}$)[0-9a-f]{32}$")
UTC = re.compile(r"^[1-9][0-9]{3}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12][0-9]|3[01])T(?:[01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]Z$")


class ReleaseManagerError(RuntimeError):
    """A fail-closed release-state validation or transition error."""


def canonical_json(value: Any) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")


def _digest(value: Any) -> str:
    return hashlib.sha256(canonical_json(value)).hexdigest()


def _is_sha1(value: Any) -> bool:
    return isinstance(value, str) and SHA1.fullmatch(value) is not None


def _is_sha256(value: Any) -> bool:
    return isinstance(value, str) and SHA256.fullmatch(value) is not None


def _atomic_json(path: Path, value: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise ReleaseManagerError("state path must not be a symlink")
    fd, name = tempfile.mkstemp(prefix=".fr15-state-", dir=str(path.parent))
    try:
        os.fchmod(fd, stat.S_IRUSR | stat.S_IWUSR)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, indent=2, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
        directory_fd = os.open(str(path.parent), os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    except BaseException:
        try:
            os.unlink(name)
        except FileNotFoundError:
            pass
        raise


def _validate_candidate(candidate: Dict[str, Any]) -> None:
    required = {
        "schema_version",
        "candidate_commit",
        "candidate_tree",
        "parent_commit",
        "branch",
        "source_worktree",
    }
    if not isinstance(candidate, dict) or set(candidate) != required:
        raise ReleaseManagerError("candidate manifest shape mismatch")
    if candidate["schema_version"] != 1:
        raise ReleaseManagerError("unsupported candidate manifest schema")
    if not _is_sha1(candidate["candidate_commit"]):
        raise ReleaseManagerError("candidate commit identity is invalid")
    if not _is_sha1(candidate["candidate_tree"]):
        raise ReleaseManagerError("candidate tree identity is invalid")
    if candidate["parent_commit"] != BASELINE_COMMIT:
        raise ReleaseManagerError("candidate parent is not the immutable FR15 baseline")
    if candidate["branch"] != BRANCH or candidate["source_worktree"] != WORKTREE:
        raise ReleaseManagerError("candidate workspace binding mismatch")


class ReleaseManager:
    """Validate and atomically record one candidate's release lifecycle."""

    def __init__(
        self,
        state_path: Path,
        *,
        trusted_remote_authority_sha256: Any = None,
        trusted_activation_authority_sha256: Any = None,
    ):
        self.state_path = Path(state_path)
        self.trusted_remote_authority_sha256 = trusted_remote_authority_sha256
        self.trusted_activation_authority_sha256 = trusted_activation_authority_sha256

    @contextmanager
    def _lock(self):
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        lock_path = self.state_path.with_name(self.state_path.name + ".lock")
        flags = os.O_CREAT | os.O_RDWR
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        try:
            fd = os.open(str(lock_path), flags, 0o600)
        except OSError as exc:
            raise ReleaseManagerError("state lock is unsafe or unavailable: %s" % exc)
        try:
            os.fchmod(fd, stat.S_IRUSR | stat.S_IWUSR)
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)

    def _load(self) -> Dict[str, Any]:
        if self.state_path.is_symlink():
            raise ReleaseManagerError("state path must not be a symlink")
        try:
            state = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ReleaseManagerError("release state is missing or unreadable: %s" % exc)
        if not isinstance(state, dict) or set(state) != {
            "schema_version",
            "release_id",
            "current_state",
            "candidate",
            "records",
        }:
            raise ReleaseManagerError("release state schema mismatch")
        if state.get("schema_version") != 1 or state.get("release_id") != "fr15":
            raise ReleaseManagerError("release state schema mismatch")
        records = state.get("records")
        if not isinstance(records, list) or not records:
            raise ReleaseManagerError("release state journal is missing")
        if [record.get("sequence") for record in records] != list(
            range(1, len(records) + 1)
        ):
            raise ReleaseManagerError("release state sequence mismatch")
        event_ids = [record.get("event_id") for record in records]
        if len(set(event_ids)) != len(event_ids):
            raise ReleaseManagerError("release state contains reused event identity")
        if state.get("current_state") != records[-1].get("state"):
            raise ReleaseManagerError("release current state does not match journal")
        _validate_candidate(state.get("candidate"))
        transitions = {
            "discovered": {"assembled", "failed"},
            "assembled": {"qualified", "failed"},
            "qualified": {"candidate_ready", "failed"},
            "candidate_ready": {"remote_promoted", "failed"},
            "remote_promoted": {"activation_ready", "failed", "rolled_back"},
            "activation_ready": {"active", "failed", "rolled_back"},
            "active": {"rolled_back"},
            "failed": {"rolled_back"},
            "rolled_back": set(),
        }
        if records[0].get("state") != "discovered":
            raise ReleaseManagerError("release journal must begin discovered")
        previous = None
        previous_recorded_at = None
        for record in records:
            if not isinstance(record, dict) or set(record) != {
                "sequence",
                "state",
                "event_id",
                "recorded_at",
                "input_sha256",
                "details",
            }:
                raise ReleaseManagerError("release journal record shape mismatch")
            recorded_at = self._validate_event(
                record["event_id"], record["recorded_at"]
            )
            if previous_recorded_at is not None and recorded_at <= previous_recorded_at:
                raise ReleaseManagerError(
                    "release journal recorded_at values must be strictly increasing"
                )
            if (
                record["state"] not in transitions
                or not _is_sha256(record["input_sha256"])
                or not isinstance(record["details"], dict)
                or (previous is not None and record["state"] not in transitions[previous])
            ):
                raise ReleaseManagerError("release journal transition or evidence mismatch")
            details = record["details"]
            evidence = None
            if record["state"] == "discovered":
                evidence = details.get("candidate")
                if details != {"candidate": state["candidate"]}:
                    raise ReleaseManagerError("release journal candidate mismatch")
            elif record["state"] == "assembled":
                if set(details) != {"assembly_evidence"}:
                    raise ReleaseManagerError("release journal assembly shape mismatch")
                evidence = details.get("assembly_evidence")
            elif record["state"] == "qualified":
                if set(details) != {"qualification_evidence"}:
                    raise ReleaseManagerError("release journal qualification shape mismatch")
                evidence = details.get("qualification_evidence")
            elif record["state"] == "candidate_ready":
                if details != {
                    "remote_promotion_performed": False,
                    "activation_performed": False,
                }:
                    raise ReleaseManagerError("release journal readiness shape mismatch")
                evidence = {"candidate_ready": True}
            elif record["state"] == "remote_promoted":
                expected_keys = {
                    "authority", "external_receipt", "authority_id",
                    "authority_sha256", "external_receipt_sha256", "remote_url",
                    "remote_ref", "local_network_operation_performed",
                }
                if set(details) != expected_keys:
                    raise ReleaseManagerError("release journal promotion shape mismatch")
                evidence = {
                    "authority": details["authority"],
                    "response": details["external_receipt"],
                }
                if (
                    not isinstance(details["authority"], dict)
                    or not isinstance(details["external_receipt"], dict)
                    or details["authority_id"] != details["authority"].get("authority_id")
                    or details["authority_sha256"] != _digest(details["authority"])
                    or details["external_receipt_sha256"]
                    != _digest(details["external_receipt"])
                    or details["local_network_operation_performed"] is not False
                ):
                    raise ReleaseManagerError("release journal promotion binding mismatch")
                authority = self._validate_remote_authority_document(
                    state, details["authority"], record["recorded_at"]
                )
                self._validate_remote_receipt(
                    state, authority, details["external_receipt"]
                )
            elif record["state"] == "active":
                expected_keys = {
                    "authority", "external_receipt", "authority_id",
                    "authority_sha256", "external_receipt_sha256", "rollback_handle",
                    "local_execution_performed",
                }
                if set(details) != expected_keys:
                    raise ReleaseManagerError("release journal active shape mismatch")
                evidence = {
                    "authority": details["authority"],
                    "response": details["external_receipt"],
                }
                if (
                    not isinstance(details["authority"], dict)
                    or not isinstance(details["external_receipt"], dict)
                    or details["authority_id"] != details["authority"].get("authority_id")
                    or details["authority_sha256"] != _digest(details["authority"])
                    or details["external_receipt_sha256"]
                    != _digest(details["external_receipt"])
                    or details["rollback_handle"]
                    != details["authority"].get("rollback_handle")
                    or details["local_execution_performed"] is not False
                ):
                    raise ReleaseManagerError("release journal active binding mismatch")
                prior = records[record["sequence"] - 2]
                authority = self._validate_activation_authority_document(
                    state, details["authority"], prior["recorded_at"]
                )
                self._validate_activation_receipt(
                    state, authority, details["external_receipt"]
                )
                if prior["details"].get("authority_sha256") != _digest(authority):
                    raise ReleaseManagerError(
                        "active receipt authority differs from readiness"
                    )
            elif record["state"] == "activation_ready":
                expected_keys = {
                    "authority", "authority_id", "authority_sha256",
                    "rollback_handle", "activation_performed",
                }
                if set(details) != expected_keys:
                    raise ReleaseManagerError("release journal activation shape mismatch")
                evidence = details.get("authority")
                if (
                    not isinstance(evidence, dict)
                    or details["authority_id"] != evidence.get("authority_id")
                    or details["authority_sha256"] != _digest(evidence)
                    or details["rollback_handle"] != evidence.get("rollback_handle")
                    or details["activation_performed"] is not False
                ):
                    raise ReleaseManagerError("release journal activation binding mismatch")
                self._validate_activation_authority_document(
                    state, evidence, record["recorded_at"]
                )
            elif record["state"] == "failed":
                if set(details) != {"failure_evidence"}:
                    raise ReleaseManagerError("release journal failure shape mismatch")
                evidence = details.get("failure_evidence")
            elif record["state"] == "rolled_back":
                if set(details) != {"rollback_evidence"}:
                    raise ReleaseManagerError("release journal rollback shape mismatch")
                evidence = details.get("rollback_evidence")
            if evidence is None or _digest(evidence) != record["input_sha256"]:
                raise ReleaseManagerError("release journal input digest mismatch")
            previous = record["state"]
            previous_recorded_at = recorded_at
        return state

    @staticmethod
    def _validate_event(event_id: str, recorded_at: str) -> datetime:
        if not isinstance(event_id, str) or not EVENT_ID.fullmatch(event_id):
            raise ReleaseManagerError("event identity is invalid or placeholder")
        if not isinstance(recorded_at, str) or not UTC.fullmatch(recorded_at):
            raise ReleaseManagerError("recorded_at must be explicit UTC")
        try:
            return datetime.strptime(recorded_at, "%Y-%m-%dT%H:%M:%SZ")
        except ValueError:
            raise ReleaseManagerError("recorded_at must be explicit UTC")

    def _transition(
        self,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        with self._lock():
            return self._transition_locked(**kwargs)

    def _transition_locked(
        self,
        *,
        expected: str,
        target: str,
        evidence: Dict[str, Any],
        details: Dict[str, Any],
        event_id: str,
        recorded_at: str,
    ) -> Dict[str, Any]:
        state = self._load()
        replay = self._exact_replay_locked(
            state,
            target=target,
            evidence=evidence,
            details=details,
            event_id=event_id,
            recorded_at=recorded_at,
        )
        if replay is not None:
            return replay
        recorded_at_value = self._validate_event(event_id, recorded_at)
        input_sha256 = _digest(evidence)
        predecessor_recorded_at = datetime.strptime(
            state["records"][-1]["recorded_at"], "%Y-%m-%dT%H:%M:%SZ"
        )
        if recorded_at_value <= predecessor_recorded_at:
            raise ReleaseManagerError(
                "transition recorded_at must be strictly later than its predecessor"
            )
        if state["current_state"] != expected:
            raise ReleaseManagerError(
                "transition requires expected %s state; found %s"
                % (expected, state["current_state"])
            )
        state["records"].append(
            {
                "sequence": len(state["records"]) + 1,
                "state": target,
                "event_id": event_id,
                "recorded_at": recorded_at,
                "input_sha256": input_sha256,
                "details": details,
            }
        )
        state["current_state"] = target
        _atomic_json(self.state_path, state)
        return state

    def _exact_replay_locked(
        self,
        state: Dict[str, Any],
        *,
        target: str,
        evidence: Dict[str, Any],
        details: Dict[str, Any],
        event_id: str,
        recorded_at: str,
    ) -> Dict[str, Any] | None:
        self._validate_event(event_id, recorded_at)
        input_sha256 = _digest(evidence)
        for existing in state["records"]:
            if existing["event_id"] != event_id:
                continue
            if (
                existing["state"] == target
                and existing["recorded_at"] == recorded_at
                and existing["input_sha256"] == input_sha256
                and existing["details"] == details
                and state["current_state"] == target
            ):
                return state
            raise ReleaseManagerError("event replay mismatch")
        return None

    def discover(
        self,
        candidate: Dict[str, Any],
        *,
        event_id: str,
        recorded_at: str,
    ) -> Dict[str, Any]:
        with self._lock():
            return self._discover_locked(
                candidate, event_id=event_id, recorded_at=recorded_at
            )

    def _discover_locked(
        self,
        candidate: Dict[str, Any],
        *,
        event_id: str,
        recorded_at: str,
    ) -> Dict[str, Any]:
        _validate_candidate(candidate)
        self._validate_event(event_id, recorded_at)
        input_sha256 = _digest(candidate)
        record = {
            "sequence": 1,
            "state": "discovered",
            "event_id": event_id,
            "recorded_at": recorded_at,
            "input_sha256": input_sha256,
            "details": {"candidate": candidate},
        }
        if self.state_path.exists() or self.state_path.is_symlink():
            state = self._load()
            if state.get("records") == [record] and state.get("candidate") == candidate:
                return state
            raise ReleaseManagerError("discovery replay mismatch or state already exists")
        state = {
            "schema_version": 1,
            "release_id": "fr15",
            "current_state": "discovered",
            "candidate": candidate,
            "records": [record],
        }
        _atomic_json(self.state_path, state)
        return state

    @staticmethod
    def _candidate_bound(state: Dict[str, Any], evidence: Dict[str, Any]) -> None:
        if evidence.get("schema_version") != 1:
            raise ReleaseManagerError("unsupported evidence schema")
        if evidence.get("candidate_commit") != state["candidate"]["candidate_commit"]:
            raise ReleaseManagerError("evidence candidate identity mismatch")

    def assemble(
        self,
        evidence: Dict[str, Any],
        *,
        event_id: str,
        recorded_at: str,
    ) -> Dict[str, Any]:
        state = self._load()
        self._candidate_bound(state, evidence)
        if set(evidence) != {
            "schema_version",
            "candidate_commit",
            "artifact_sha256",
            "changed_paths",
        }:
            raise ReleaseManagerError("assembly evidence shape mismatch")
        artifacts = evidence["artifact_sha256"]
        if (
            not isinstance(artifacts, dict)
            or not artifacts
            or any(
                not isinstance(name, str)
                or not name
                or not _is_sha256(value)
                for name, value in artifacts.items()
            )
        ):
            raise ReleaseManagerError("assembly artifact identity is invalid")
        paths = evidence["changed_paths"]
        directory_prefixes = (
            "lib/fr15/release/",
            "schemas/fr15/",
            "tests/fr15/release/",
            "adapters/fr15/updater-contract/",
        )
        exact_paths = {
            "bin/fr15_release_manager.py",
            "docs/fr15/runbook.md",
        }
        if (
            not isinstance(paths, list)
            or not paths
            or paths != sorted(set(paths))
            or any(
                not isinstance(path, str)
                or PurePosixPath(path).as_posix() != path
                or path.startswith("/")
                or ".." in PurePosixPath(path).parts
                or path == "schemas/fr15/release-state.schema.json"
                or not (
                    path in exact_paths
                    or any(path.startswith(prefix) for prefix in directory_prefixes)
                )
                for path in paths
            )
        ):
            raise ReleaseManagerError("assembly changed-path scope mismatch")
        return self._transition(
            expected="discovered",
            target="assembled",
            evidence=evidence,
            details={"assembly_evidence": evidence},
            event_id=event_id,
            recorded_at=recorded_at,
        )

    def qualify(
        self,
        evidence: Dict[str, Any],
        *,
        event_id: str,
        recorded_at: str,
    ) -> Dict[str, Any]:
        state = self._load()
        self._candidate_bound(state, evidence)
        if set(evidence) != {"schema_version", "candidate_commit", "checks"}:
            raise ReleaseManagerError("qualification evidence shape mismatch")
        checks = evidence["checks"]
        if not isinstance(checks, list) or not checks:
            raise ReleaseManagerError("qualification checks are missing")
        for check in checks:
            if (
                not isinstance(check, dict)
                or set(check) != {"command", "exit_code", "output_sha256"}
                or not isinstance(check["command"], str)
                or not check["command"]
                or check["exit_code"] != 0
                or not _is_sha256(check["output_sha256"])
            ):
                raise ReleaseManagerError("qualification check did not pass exactly")
        return self._transition(
            expected="assembled",
            target="qualified",
            evidence=evidence,
            details={"qualification_evidence": evidence},
            event_id=event_id,
            recorded_at=recorded_at,
        )

    def mark_candidate_ready(
        self, *, event_id: str, recorded_at: str
    ) -> Dict[str, Any]:
        evidence = {"candidate_ready": True}
        return self._transition(
            expected="qualified",
            target="candidate_ready",
            evidence=evidence,
            details={
                "remote_promotion_performed": False,
                "activation_performed": False,
            },
            event_id=event_id,
            recorded_at=recorded_at,
        )

    @staticmethod
    def _authority_token(
        authority: Dict[str, Any], authority_token: str, label: str
    ) -> None:
        prefix = (
            "fr15-remote-authority-"
            if label == "remote promotion"
            else "fr15-activation-authority-"
        )
        if not isinstance(authority_token, str) or not authority_token:
            raise ReleaseManagerError("%s authority token is required" % label)
        if not re.fullmatch(
            re.escape(prefix) + r"(?!0{64}$)[0-9a-f]{64}", authority_token
        ):
            raise ReleaseManagerError("%s authority token mismatch" % label)
        expected = authority.get("authority_token_sha256")
        actual = hashlib.sha256(authority_token.encode("utf-8")).hexdigest()
        if not _is_sha256(expected) or actual != expected:
            raise ReleaseManagerError("%s authority token mismatch" % label)

    @staticmethod
    def _valid_authority_id(value: Any, prefix: str, recorded_at: str) -> bool:
        if not isinstance(value, str) or not value.startswith(prefix):
            return False
        tail = value[len(prefix) :]
        try:
            utc, nonce = tail.split("-", 1)
            datetime.strptime(utc, "%Y%m%dT%H%M%SZ")
            expected_utc = datetime.strptime(
                recorded_at, "%Y-%m-%dT%H:%M:%SZ"
            ).strftime("%Y%m%dT%H%M%SZ")
        except (ValueError, TypeError):
            return False
        return bool(
            utc == expected_utc
            and re.fullmatch(r"[0-9a-f]{16,64}", nonce)
            and set(nonce) != {"0"}
            and not utc.startswith("0000")
        )

    def _validate_remote_authority_document(
        self, state: Dict[str, Any], authority: Any, recorded_at: str
    ) -> Dict[str, Any]:
        if not isinstance(authority, dict):
            raise ReleaseManagerError("remote promotion authority document is required")
        required = {
            "schema_version",
            "kind",
            "authority_id",
            "candidate_commit",
            "target_remote",
            "action",
            "authority_token_sha256",
        }
        if (
            set(authority) != required
            or authority.get("schema_version") != 1
            or authority.get("kind") != "remote_promotion"
            or not self._valid_authority_id(
                authority.get("authority_id"),
                "xavier-fr15-remote-promotion-",
                recorded_at,
            )
            or authority.get("candidate_commit")
            != state["candidate"]["candidate_commit"]
            or authority.get("target_remote")
            != "https://github.com/xaviersudre/hermes-agent.git"
            or authority.get("action") != "create_remote_candidate_ref"
            or not _is_sha256(authority.get("authority_token_sha256"))
        ):
            raise ReleaseManagerError("remote promotion authority mismatch")
        if _digest(authority) != self.trusted_remote_authority_sha256:
            raise ReleaseManagerError("remote promotion trusted authority digest mismatch")
        return authority

    def _validate_remote_authority(
        self,
        state: Dict[str, Any],
        authority: Any,
        authority_token: Any,
        recorded_at: str,
    ) -> Dict[str, Any]:
        authority = self._validate_remote_authority_document(
            state, authority, recorded_at
        )
        self._authority_token(authority, authority_token, "remote promotion")
        return authority

    @staticmethod
    def _validate_remote_receipt(
        state: Dict[str, Any], authority: Dict[str, Any], response: Any
    ) -> Dict[str, Any]:
        expected_response = {
            "schema_version",
            "operation",
            "status",
            "candidate_commit",
            "remote_url",
            "remote_ref",
            "request_sha256",
        }
        candidate_commit = state["candidate"]["candidate_commit"]
        if (
            not isinstance(response, dict)
            or set(response) != expected_response
            or response.get("schema_version") != 1
            or response.get("operation") != "remote_promotion"
            or response.get("status") != "succeeded"
            or response.get("candidate_commit") != candidate_commit
            or response.get("remote_url") != authority["target_remote"]
            or response.get("remote_ref")
            != "refs/heads/fr15/candidate-" + candidate_commit
            or response.get("request_sha256") != _digest(authority)
        ):
            raise ReleaseManagerError("remote promotion receipt mismatch")
        return response

    def record_remote_promotion(
        self,
        response: Dict[str, Any],
        *,
        authority: Any,
        authority_token: Any,
        event_id: str,
        recorded_at: str,
    ) -> Dict[str, Any]:
        state = self._load()
        authority = self._validate_remote_authority(
            state, authority, authority_token, recorded_at
        )
        response = self._validate_remote_receipt(state, authority, response)
        evidence = {"authority": authority, "response": response}
        return self._transition(
            expected="candidate_ready",
            target="remote_promoted",
            evidence=evidence,
            details={
                "authority": authority,
                "external_receipt": response,
                "authority_id": authority["authority_id"],
                "authority_sha256": _digest(authority),
                "external_receipt_sha256": _digest(response),
                "remote_url": response["remote_url"],
                "remote_ref": response["remote_ref"],
                "local_network_operation_performed": False,
            },
            event_id=event_id,
            recorded_at=recorded_at,
        )

    @staticmethod
    def _validate_rollback_handle(handle: Any) -> None:
        fields = {
            "backup_ref",
            "pre_activation_source_commit",
            "dependency_snapshot_sha256",
            "updater_sha256",
            "manager_sha256",
            "timer_state_sha256",
        }
        if not isinstance(handle, dict) or set(handle) != fields:
            raise ReleaseManagerError("activation rollback handle mismatch")
        backup = handle["backup_ref"]
        if not isinstance(backup, str) or not re.fullmatch(
            r"refs/hermes/fr15/rollback/(?!0{40}$)[0-9a-f]{40}", backup
        ):
            raise ReleaseManagerError("activation rollback backup identity mismatch")
        if not _is_sha1(handle["pre_activation_source_commit"]):
            raise ReleaseManagerError("activation rollback source identity mismatch")
        for field in fields - {"backup_ref", "pre_activation_source_commit"}:
            if not _is_sha256(handle[field]):
                raise ReleaseManagerError("activation rollback hash identity mismatch")

    def _validate_activation_authority_document(
        self, state: Dict[str, Any], authority: Any, recorded_at: str
    ) -> Dict[str, Any]:
        if not isinstance(authority, dict):
            raise ReleaseManagerError("activation authority document is required")
        required = {
            "schema_version",
            "kind",
            "authority_id",
            "candidate_commit",
            "protected_target",
            "actions",
            "authority_token_sha256",
            "rollback_handle",
        }
        actions = [
            "install_candidate",
            "activate_candidate",
            "restart_hermes_gateway",
            "restart_hermes_webui",
        ]
        if (
            set(authority) != required
            or authority.get("schema_version") != 1
            or authority.get("kind") != "activation"
            or not self._valid_authority_id(
                authority.get("authority_id"), "xavier-fr15-", recorded_at
            )
            or authority.get("candidate_commit")
            != state["candidate"]["candidate_commit"]
            or authority.get("protected_target") != "/usr/local/lib/hermes-agent"
            or authority.get("actions") != actions
            or not _is_sha256(authority.get("authority_token_sha256"))
        ):
            raise ReleaseManagerError("activation authority mismatch")
        self._validate_rollback_handle(authority["rollback_handle"])
        if _digest(authority) != self.trusted_activation_authority_sha256:
            raise ReleaseManagerError("activation trusted authority digest mismatch")
        return authority

    def _validate_activation_authority(
        self,
        state: Dict[str, Any],
        authority: Any,
        authority_token: Any,
        recorded_at: str,
    ) -> Dict[str, Any]:
        authority = self._validate_activation_authority_document(
            state, authority, recorded_at
        )
        self._authority_token(authority, authority_token, "activation")
        return authority

    @staticmethod
    def _validate_activation_receipt(
        state: Dict[str, Any], authority: Dict[str, Any], response: Any
    ) -> Dict[str, Any]:
        expected = {
            "schema_version",
            "operation",
            "status",
            "candidate_commit",
            "protected_target",
            "request_sha256",
            "canaries",
            "rollback_preserved",
        }
        if (
            not isinstance(response, dict)
            or set(response) != expected
            or response.get("schema_version") != 1
            or response.get("operation") != "activation"
            or response.get("status") != "succeeded"
            or response.get("candidate_commit")
            != state["candidate"]["candidate_commit"]
            or response.get("protected_target") != authority["protected_target"]
            or response.get("request_sha256") != _digest(authority)
            or response.get("canaries") != {"gateway": "pass", "webui": "pass"}
            or response.get("rollback_preserved") is not True
        ):
            raise ReleaseManagerError("activation receipt mismatch")
        return response

    def mark_activation_ready(
        self,
        authority: Dict[str, Any],
        *,
        authority_token: Any,
        event_id: str,
        recorded_at: str,
    ) -> Dict[str, Any]:
        state = self._load()
        authority = self._validate_activation_authority(
            state, authority, authority_token, recorded_at
        )
        return self._transition(
            expected="remote_promoted",
            target="activation_ready",
            evidence=authority,
            details={
                "authority": authority,
                "authority_id": authority["authority_id"],
                "authority_sha256": _digest(authority),
                "rollback_handle": authority["rollback_handle"],
                "activation_performed": False,
            },
            event_id=event_id,
            recorded_at=recorded_at,
        )

    def record_active(
        self,
        response: Dict[str, Any],
        *,
        authority: Dict[str, Any],
        authority_token: Any,
        event_id: str,
        recorded_at: str,
    ) -> Dict[str, Any]:
        with self._lock():
            state = self._load()
            if isinstance(authority, dict) and isinstance(response, dict):
                self._authority_token(authority, authority_token, "activation")
                replay_evidence = {"authority": authority, "response": response}
                replay_details = {
                    "authority": authority,
                    "external_receipt": response,
                    "authority_id": authority.get("authority_id"),
                    "authority_sha256": _digest(authority),
                    "external_receipt_sha256": _digest(response),
                    "rollback_handle": authority.get("rollback_handle"),
                    "local_execution_performed": False,
                }
                replay = self._exact_replay_locked(
                    state,
                    target="active",
                    evidence=replay_evidence,
                    details=replay_details,
                    event_id=event_id,
                    recorded_at=recorded_at,
                )
                if replay is not None:
                    return replay
            authority = self._validate_activation_authority(
                state,
                authority,
                authority_token,
                state["records"][-1]["recorded_at"],
            )
            if state["records"][-1]["details"].get("authority_sha256") != _digest(
                authority
            ):
                raise ReleaseManagerError("active receipt authority differs from readiness")
            response = self._validate_activation_receipt(state, authority, response)
            evidence = {"authority": authority, "response": response}
            details = {
                "authority": authority,
                "external_receipt": response,
                "authority_id": authority["authority_id"],
                "authority_sha256": _digest(authority),
                "external_receipt_sha256": _digest(response),
                "rollback_handle": authority["rollback_handle"],
                "local_execution_performed": False,
            }
            return self._transition_locked(
                expected="activation_ready",
                target="active",
                evidence=evidence,
                details=details,
                event_id=event_id,
                recorded_at=recorded_at,
            )

    def record_failure(
        self,
        evidence: Dict[str, Any],
        *,
        event_id: str,
        recorded_at: str,
    ) -> Dict[str, Any]:
        details = {"failure_evidence": evidence}
        required = {
            "schema_version",
            "candidate_commit",
            "failed_operation",
            "reason",
            "rollback_required",
        }
        with self._lock():
            state = self._load()
            replay = self._exact_replay_locked(
                state,
                target="failed",
                evidence=evidence,
                details=details,
                event_id=event_id,
                recorded_at=recorded_at,
            )
            if replay is not None:
                return replay
            self._candidate_bound(state, evidence)
            if (
                set(evidence) != required
                or not isinstance(evidence["failed_operation"], str)
                or not evidence["failed_operation"]
                or not isinstance(evidence["reason"], str)
                or not evidence["reason"]
                or not isinstance(evidence["rollback_required"], bool)
                or state["current_state"] in {"active", "failed", "rolled_back"}
            ):
                raise ReleaseManagerError("failure evidence or source state mismatch")
            return self._transition_locked(
                expected=state["current_state"],
                target="failed",
                evidence=evidence,
                details=details,
                event_id=event_id,
                recorded_at=recorded_at,
            )

    def record_rolled_back(
        self,
        evidence: Dict[str, Any],
        *,
        event_id: str,
        recorded_at: str,
    ) -> Dict[str, Any]:
        required = {
            "schema_version",
            "candidate_commit",
            "restored_commit",
            "rollback_handle_sha256",
            "verification_sha256",
            "status",
        }
        details = {"rollback_evidence": evidence}
        with self._lock():
            state = self._load()
            replay = self._exact_replay_locked(
                state,
                target="rolled_back",
                evidence=evidence,
                details=details,
                event_id=event_id,
                recorded_at=recorded_at,
            )
            if replay is not None:
                return replay
            self._candidate_bound(state, evidence)
            rollback_handle = next(
                (
                    record["details"].get("rollback_handle")
                    for record in reversed(state["records"])
                    if record["details"].get("rollback_handle") is not None
                ),
                None,
            )
            expected_handle_sha256 = (
                _digest(rollback_handle) if rollback_handle is not None else None
            )
            expected_restored_commit = (
                rollback_handle["pre_activation_source_commit"]
                if rollback_handle is not None
                else state["candidate"]["candidate_commit"]
            )
            if evidence.get("rollback_handle_sha256") != expected_handle_sha256:
                raise ReleaseManagerError("rollback handle binding mismatch")
            if (
                set(evidence) != required
                or evidence.get("restored_commit") != expected_restored_commit
                or not _is_sha256(evidence.get("verification_sha256"))
                or evidence.get("status") != "verified"
                or state["current_state"]
                not in {"remote_promoted", "activation_ready", "active", "failed"}
            ):
                raise ReleaseManagerError("rollback evidence or source state mismatch")
            return self._transition_locked(
                expected=state["current_state"],
                target="rolled_back",
                evidence=evidence,
                details=details,
                event_id=event_id,
                recorded_at=recorded_at,
            )
