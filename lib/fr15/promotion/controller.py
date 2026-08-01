"""Fail-closed local FR #15 stable-fork promotion controller."""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import stat
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Optional


SHA1 = re.compile(r"^(?!0{40}$)[0-9a-f]{40}$")
SHA256 = re.compile(r"^(?!0{64}$)[0-9a-f]{64}$")
PROMOTION_ID = re.compile(r"^fr15-promotion-[a-z0-9][a-z0-9-]{0,95}$")
TARGET_REF = re.compile(r"^refs/heads/[A-Za-z0-9][A-Za-z0-9._/-]{0,200}$")
ACCEPTANCE_ID = re.compile(r"^fr15-acceptance-[a-z0-9][a-z0-9-]{0,95}$")


class PromotionError(RuntimeError):
    """A fail-closed promotion validation or transaction error."""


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
        raise PromotionError("promotion state path must not be a symlink")
    fd, temporary = tempfile.mkstemp(prefix=".fr15-promotion-", dir=str(path.parent))
    try:
        os.fchmod(fd, stat.S_IRUSR | stat.S_IWUSR)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, indent=2, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        directory_fd = os.open(str(path.parent), os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    except BaseException:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


class PromotionController:
    """Promote one accepted commit into one local bare stable fork ref."""

    def __init__(
        self,
        repository: Path,
        state_path: Path,
        *,
        trusted_acceptance_sha256: Any,
    ) -> None:
        self.repository_input = Path(repository).absolute()
        self.repository = Path(repository).resolve()
        self.state_path = Path(state_path)
        if not _is_sha256(trusted_acceptance_sha256):
            raise PromotionError("trusted acceptance digest is required")
        self.trusted_acceptance_sha256 = trusted_acceptance_sha256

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
            raise PromotionError("promotion lock is unsafe or unavailable: %s" % exc)
        try:
            os.fchmod(fd, stat.S_IRUSR | stat.S_IWUSR)
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)

    def _git(
        self,
        *arguments: str,
        input_text: Optional[str] = None,
        check: bool = True,
    ) -> subprocess.CompletedProcess:
        environment = {
            "PATH": "/usr/bin:/bin",
            "HOME": "/nonexistent",
            "LC_ALL": "C",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_SYSTEM": os.devnull,
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_ASKPASS": "/bin/false",
            "GIT_NO_REPLACE_OBJECTS": "1",
            "GIT_GRAFT_FILE": os.devnull,
        }
        result = subprocess.run(
            [
                "/usr/bin/git",
                "--git-dir",
                str(self.repository),
                "-c",
                "core.hooksPath=/dev/null",
                *arguments,
            ],
            input=input_text,
            text=True,
            capture_output=True,
            env=environment,
        )
        if check and result.returncode != 0:
            message = result.stderr.strip() or result.stdout.strip() or "git command failed"
            raise PromotionError(message)
        return result

    def _validate_repository(self) -> None:
        if (
            self.repository_input.is_symlink()
            or self.repository_input != self.repository
            or not self.repository.is_dir()
        ):
            raise PromotionError("repository must be a real local directory")
        bare_result = self._git(
            "rev-parse", "--is-bare-repository", check=False
        )
        if bare_result.returncode != 0 or bare_result.stdout.strip() != "true":
            raise PromotionError("repository must be bare")
        remote_config = self._git(
            "config",
            "--includes",
            "--local",
            "--get-regexp",
            r"^remote\.",
            check=False,
        )
        if remote_config.returncode not in {0, 1}:
            raise PromotionError("repository remote configuration is unreadable")
        if remote_config.returncode == 0 and remote_config.stdout.strip():
            raise PromotionError("repository must not define remotes")

    @staticmethod
    def _validate_request(request: Any) -> Dict[str, Any]:
        fields = {
            "schema_version",
            "promotion_id",
            "target_ref",
            "expected_head",
            "candidate_commit",
            "acceptance",
        }
        if not isinstance(request, dict) or set(request) != fields:
            raise PromotionError("promotion request shape mismatch")
        if request["schema_version"] != 1:
            raise PromotionError("unsupported promotion request schema")
        if not isinstance(request["promotion_id"], str) or not PROMOTION_ID.fullmatch(
            request["promotion_id"]
        ):
            raise PromotionError("promotion identity is invalid")
        target = request["target_ref"]
        if (
            not isinstance(target, str)
            or not TARGET_REF.fullmatch(target)
            or ".." in target
            or "//" in target
            or target.endswith(("/", ".", ".lock"))
            or "@{" in target
        ):
            raise PromotionError("target ref is invalid")
        if not _is_sha1(request["expected_head"]):
            raise PromotionError("expected stable head is invalid")
        if not _is_sha1(request["candidate_commit"]):
            raise PromotionError("candidate commit is invalid")
        acceptance = request["acceptance"]
        acceptance_fields = {
            "schema_version",
            "decision",
            "acceptance_id",
            "candidate_commit",
            "evidence_sha256",
        }
        if (
            not isinstance(acceptance, dict)
            or set(acceptance) != acceptance_fields
            or acceptance.get("schema_version") != 1
            or acceptance.get("decision") != "accepted"
            or not isinstance(acceptance.get("acceptance_id"), str)
            or not ACCEPTANCE_ID.fullmatch(acceptance["acceptance_id"])
            or acceptance.get("candidate_commit") != request["candidate_commit"]
            or not _is_sha256(acceptance.get("evidence_sha256"))
        ):
            raise PromotionError("accepted candidate evidence mismatch")
        return request

    def _direct_ref(self, ref: str) -> Optional[str]:
        result = self._git("rev-parse", "--verify", "--quiet", ref, check=False)
        if result.returncode == 1 and not result.stdout.strip():
            return None
        if result.returncode != 0 or not _is_sha1(result.stdout.strip()):
            raise PromotionError("ref is unreadable or ambiguous: %s" % ref)
        return result.stdout.strip()

    def _assert_commit(self, commit: str, label: str) -> None:
        result = self._git("cat-file", "-t", commit, check=False)
        if result.returncode != 0 or result.stdout.strip() != "commit":
            raise PromotionError("%s is not a local commit object" % label)

    def _state(self, request: Dict[str, Any], status: str) -> Dict[str, Any]:
        rollback_ref = "refs/fr15/rollback/" + request["promotion_id"]
        return {
            "schema_version": 1,
            "status": status,
            "promotion_id": request["promotion_id"],
            "repository": str(self.repository),
            "target_ref": request["target_ref"],
            "expected_head": request["expected_head"],
            "candidate_commit": request["candidate_commit"],
            "acceptance_sha256": _digest(request["acceptance"]),
            "request_sha256": _digest(request),
            "rollback_ref": rollback_ref,
            "network_operation_performed": False,
            "remote_operation_performed": False,
        }

    def _load_state(self) -> Dict[str, Any]:
        if self.state_path.is_symlink():
            raise PromotionError("promotion state path must not be a symlink")
        try:
            state = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise PromotionError("promotion state is unreadable: %s" % exc)
        if not isinstance(state, dict):
            raise PromotionError("promotion state shape mismatch")
        return state

    def promote(self, request: Dict[str, Any]) -> Dict[str, Any]:
        request = self._validate_request(request)
        if _digest(request["acceptance"]) != self.trusted_acceptance_sha256:
            raise PromotionError("trusted acceptance digest mismatch")
        with self._lock():
            self._validate_repository()
            if self.state_path.exists() or self.state_path.is_symlink():
                existing = self._load_state()
                expected = self._state(request, "promoted")
                prepared = self._state(request, "prepared")
                if existing == prepared:
                    raise PromotionError(
                        "ambiguous promotion: prepared state requires manual ref inspection"
                    )
                if existing != expected:
                    raise PromotionError("promotion replay or state mismatch")
                if (
                    self._direct_ref(request["target_ref"])
                    != request["candidate_commit"]
                    or self._direct_ref(expected["rollback_ref"])
                    != request["expected_head"]
                ):
                    raise PromotionError("promotion refs were tampered after completion")
                return existing
            target = request["target_ref"]
            symbolic = self._git("symbolic-ref", "-q", target, check=False)
            if symbolic.returncode == 0:
                raise PromotionError("target ref must not be symbolic")
            if symbolic.returncode not in {0, 1}:
                raise PromotionError("target ref type is ambiguous")
            actual = self._direct_ref(target)
            if actual == request["candidate_commit"]:
                raise PromotionError(
                    "ambiguous promotion: candidate is already at target without durable state"
                )
            if actual != request["expected_head"]:
                raise PromotionError("stale expected stable head")
            rollback_ref = "refs/fr15/rollback/" + request["promotion_id"]
            if self._direct_ref(rollback_ref) is not None:
                raise PromotionError("rollback ref already exists")
            self._assert_commit(request["expected_head"], "expected stable head")
            self._assert_commit(request["candidate_commit"], "candidate")
            ancestry = self._git(
                "merge-base",
                "--is-ancestor",
                request["expected_head"],
                request["candidate_commit"],
                check=False,
            )
            if ancestry.returncode != 0:
                raise PromotionError("candidate is not a descendant of expected stable head")
            prepared = self._state(request, "prepared")
            _atomic_json(self.state_path, prepared)
            transaction = "\n".join(
                [
                    "start",
                    "option no-deref",
                    "create %s %s" % (rollback_ref, request["expected_head"]),
                    "update %s %s %s"
                    % (target, request["candidate_commit"], request["expected_head"]),
                    "prepare",
                    "commit",
                    "",
                ]
            )
            result = self._git("update-ref", "--stdin", input_text=transaction, check=False)
            if result.returncode != 0:
                raise PromotionError(
                    "stable ref transaction refused: %s"
                    % (result.stderr.strip() or result.stdout.strip() or "unknown outcome")
                )
            if (
                self._direct_ref(target) != request["candidate_commit"]
                or self._direct_ref(rollback_ref) != request["expected_head"]
            ):
                raise PromotionError("ambiguous or tampered ref transaction outcome")
            promoted = self._state(request, "promoted")
            _atomic_json(self.state_path, promoted)
            return promoted
