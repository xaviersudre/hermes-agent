"""Local-only FR15 fork synchronization controller.

The controller freezes one explicit upstream checkout commit, delegates carry
validation/probing/assembly to the existing CarryAssembler API, and records an
immutable candidate or quarantine decision.  It never fetches, pushes, or
changes the supplied upstream checkout.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from lib.fr15.carry import AssemblyError, CarryAssembler
from lib.fr15.carry.assembler import canonical, git_process_env, sha256


SHA1 = re.compile(r"^(?!0{40}$)[0-9a-f]{40}$")
SHA256 = re.compile(r"^(?!0{64}$)[0-9a-f]{64}$")
POLICY = {
    "schema": 1,
    "candidate_format": "fr15-sync-candidate/v1",
    "identity_fields": ["upstream_sha", "carry_set_sha256"],
    "network_policy": "local-checkouts-only",
    "failure_policy": "quarantine-and-refuse-repeat",
}


class SynchronizationError(RuntimeError):
    """A fail-closed synchronization refusal."""


def _run_git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        ["git", *args],
        cwd=repo,
        text=True,
        capture_output=True,
        env=git_process_env(),
    )
    if check and result.returncode:
        detail = (result.stderr or result.stdout).strip().splitlines()
        raise SynchronizationError(
            "local Git command failed: %s: %s"
            % (" ".join(args), detail[0] if detail else "unknown error")
        )
    return result


def _git_output(repo: Path, *args: str) -> str:
    return _run_git(repo, *args).stdout.strip()


def _atomic_immutable_json(path: Path, value: dict[str, Any]) -> None:
    if path.exists() or path.is_symlink():
        raise SynchronizationError("immutable decision path already exists")
    if path.parent.is_symlink():
        raise SynchronizationError("immutable decision directory must not be a symlink")
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.parent.is_symlink():
        raise SynchronizationError("immutable decision directory must not be a symlink")
    descriptor, temporary = tempfile.mkstemp(prefix=".fr15-sync-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(json.dumps(value, indent=2, sort_keys=True).encode("utf-8") + b"\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
        os.replace(temporary, path)
        directory_fd = os.open(path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _load_object(path: Path, label: str) -> dict[str, Any]:
    if not path.is_file() or path.is_symlink():
        raise SynchronizationError(f"{label} is missing, non-regular, or a symlink")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SynchronizationError(f"{label} is unreadable: {exc}") from exc
    if not isinstance(value, dict):
        raise SynchronizationError(f"{label} must be a JSON object")
    return value


class SynchronizationController:
    """Create or deduplicate one candidate for an exact upstream/carry-set pair."""

    RECORD_KEYS = {
        "schema",
        "format",
        "status",
        "candidate_identity",
        "upstream_checkout",
        "upstream_sha",
        "upstream_tree",
        "carry_set_sha256",
        "membership_sha256",
        "carry_order",
        "incorporated",
        "still_needed",
        "candidate_checkout",
        "candidate_commit",
        "candidate_tree",
        "candidate_manifest",
        "candidate_manifest_sha256",
        "checkout_bound_probes",
        "network_operations",
        "release_engine_api",
    }
    QUARANTINE_KEYS = {
        "schema",
        "format",
        "status",
        "candidate_identity",
        "upstream_checkout",
        "upstream_sha",
        "carry_set_sha256",
        "failure_class",
        "reason",
        "network_operations",
    }

    def __init__(
        self,
        *,
        upstream_checkout: Path,
        upstream_sha: str,
        source_repo: Path,
        artifact_dir: Path,
        set_manifest: str,
        set_sha256: str,
        state_dir: Path,
        policy_path: Path,
        python: str | None = None,
    ):
        self.upstream_checkout = Path(upstream_checkout).expanduser().absolute()
        self.upstream_sha = upstream_sha
        self.source_repo = Path(source_repo).expanduser().absolute()
        self.artifact_dir = Path(artifact_dir).expanduser().absolute()
        self.set_manifest = set_manifest
        self.set_sha256 = set_sha256
        self.state_dir = Path(state_dir).expanduser().absolute()
        self.policy_path = Path(policy_path).expanduser().absolute()
        self.python = python or sys.executable

    def _validate_path_separation(self) -> None:
        try:
            upstream = self.upstream_checkout.resolve(strict=False)
            state = self.state_dir.resolve(strict=False)
        except (OSError, RuntimeError) as exc:
            raise SynchronizationError(f"synchronization path resolution failed: {exc}") from exc
        if (
            state == upstream
            or state.is_relative_to(upstream)
            or upstream.is_relative_to(state)
        ):
            raise SynchronizationError("state directory overlaps upstream checkout")

    def _validate_policy(self) -> None:
        if _load_object(self.policy_path, "synchronization policy") != POLICY:
            raise SynchronizationError("synchronization policy does not exactly match the controller contract")

    def _validate_frozen_upstream(self) -> str:
        if not SHA1.fullmatch(self.upstream_sha or ""):
            raise SynchronizationError("explicit upstream SHA is malformed or a placeholder")
        if self.upstream_checkout.is_symlink() or not self.upstream_checkout.is_dir():
            raise SynchronizationError("upstream checkout is missing, non-directory, or a symlink")
        if _run_git(self.upstream_checkout, "rev-parse", "--is-inside-work-tree", check=False).returncode:
            raise SynchronizationError("upstream checkout is not a Git worktree")
        resolved = _run_git(
            self.upstream_checkout, "rev-parse", "--verify", f"{self.upstream_sha}^{{commit}}", check=False
        )
        if resolved.returncode or resolved.stdout.strip() != self.upstream_sha:
            raise SynchronizationError("explicit upstream SHA is not an exact local commit object")
        if _git_output(self.upstream_checkout, "rev-parse", "HEAD") != self.upstream_sha:
            raise SynchronizationError("upstream checkout HEAD does not equal explicit upstream SHA")
        status = _git_output(
            self.upstream_checkout,
            "status",
            "--porcelain=v1",
            "--ignored",
            "--untracked-files=all",
        )
        if status:
            raise SynchronizationError(f"upstream checkout is not frozen-clean: {status.splitlines()[0]}")
        return _git_output(self.upstream_checkout, "rev-parse", f"{self.upstream_sha}^{{tree}}")

    def _identity(self) -> str:
        if not SHA256.fullmatch(self.set_sha256 or ""):
            raise SynchronizationError("carry-set SHA-256 is malformed or a placeholder")
        return hashlib.sha256(
            canonical(
                {
                    "schema": 1,
                    "upstream_sha": self.upstream_sha,
                    "carry_set_sha256": self.set_sha256,
                }
            )
        ).hexdigest()

    @contextmanager
    def _lock(self) -> Iterator[None]:
        if self.state_dir.is_symlink():
            raise SynchronizationError("state directory must not be a symlink")
        self.state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        lock_path = self.state_dir / ".sync.lock"
        flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
        try:
            descriptor = os.open(lock_path, flags, 0o600)
        except OSError as exc:
            raise SynchronizationError(f"state lock is unsafe or unavailable: {exc}") from exc
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            yield
        finally:
            fcntl.flock(descriptor, fcntl.LOCK_UN)
            os.close(descriptor)

    def _paths(self, identity: str) -> tuple[Path, Path, Path, Path]:
        work = self.state_dir / "work" / identity
        candidates = self.state_dir / "candidates"
        quarantine = self.state_dir / "quarantine"
        for directory, label in (
            (candidates, "candidate decision directory"),
            (quarantine, "quarantine decision directory"),
            (self.state_dir / "work", "candidate work directory"),
        ):
            if directory.is_symlink():
                raise SynchronizationError(f"{label} must not be a symlink")
        return (
            candidates / f"{identity}.json",
            quarantine / f"{identity}.json",
            work / "checkout",
            work / "carry-evidence",
        )

    def _validate_quarantine(self, path: Path, identity: str) -> dict[str, Any]:
        value = _load_object(path, "quarantine decision")
        if (
            set(value) != self.QUARANTINE_KEYS
            or value.get("schema") != 1
            or value.get("format") != POLICY["candidate_format"]
            or value.get("status") != "quarantined"
            or value.get("candidate_identity") != identity
            or value.get("upstream_checkout") != str(self.upstream_checkout)
            or value.get("upstream_sha") != self.upstream_sha
            or value.get("carry_set_sha256") != self.set_sha256
            or value.get("failure_class") != "assembly_error"
            or not isinstance(value.get("reason"), str)
            or not value["reason"]
            or value.get("network_operations") is not False
        ):
            raise SynchronizationError("quarantine decision binding mismatch")
        return value

    def _assembler(self, checkout: Path, evidence: Path) -> CarryAssembler:
        return CarryAssembler(
            repo=checkout,
            source_repo=self.source_repo,
            artifact_dir=self.artifact_dir,
            set_manifest=self.set_manifest,
            set_sha256=self.set_sha256,
            upstream_ref=self.upstream_sha,
            output_dir=evidence,
            python=self.python,
        )

    def _validate_record(
        self, path: Path, identity: str, checkout: Path, evidence: Path, upstream_tree: str
    ) -> dict[str, Any]:
        value = _load_object(path, "candidate decision")
        if set(value) != self.RECORD_KEYS:
            raise SynchronizationError("candidate decision shape mismatch")
        fixed = {
            "schema": 1,
            "format": POLICY["candidate_format"],
            "status": "candidate_ready",
            "candidate_identity": identity,
            "upstream_checkout": str(self.upstream_checkout),
            "upstream_sha": self.upstream_sha,
            "upstream_tree": upstream_tree,
            "carry_set_sha256": self.set_sha256,
            "candidate_checkout": str(checkout),
            "candidate_manifest": str(evidence / "candidate-manifest.json"),
            "checkout_bound_probes": True,
            "network_operations": False,
            "release_engine_api": "lib.fr15.carry.CarryAssembler",
        }
        if any(value.get(key) != expected for key, expected in fixed.items()):
            raise SynchronizationError("candidate decision binding mismatch")
        try:
            manifest = self._assembler(checkout, evidence).assemble()
        except AssemblyError as exc:
            raise SynchronizationError(
                f"candidate evidence validation failed: {exc}"
            ) from exc
        manifest_path = evidence / "candidate-manifest.json"
        carries = manifest["carries"]
        incorporated = [item["name"] for item in carries if item["classification"] == "incorporated"]
        still_needed = [item["name"] for item in carries if item["classification"] == "absent"]
        expected = {
            "membership_sha256": manifest["membership_sha256"],
            "carry_order": manifest["order"],
            "incorporated": incorporated,
            "still_needed": still_needed,
            "candidate_commit": manifest["candidate_head"],
            "candidate_tree": _git_output(checkout, "rev-parse", f"{manifest['candidate_head']}^{{tree}}"),
            "candidate_manifest_sha256": sha256(manifest_path),
        }
        if any(value.get(key) != expected_value for key, expected_value in expected.items()):
            raise SynchronizationError("candidate decision evidence mismatch")
        return value

    def _clone_exact(self, checkout: Path) -> None:
        if checkout.exists() or checkout.is_symlink():
            raise SynchronizationError("partial candidate checkout already exists")
        checkout.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        result = subprocess.run(
            [
                "git",
                "clone",
                "--quiet",
                "--no-checkout",
                "--no-hardlinks",
                str(self.upstream_checkout),
                str(checkout),
            ],
            cwd=checkout.parent,
            text=True,
            capture_output=True,
            env=git_process_env(),
        )
        if result.returncode:
            detail = (result.stderr or result.stdout).strip().splitlines()
            raise SynchronizationError(
                "local disposable clone failed: %s" % (detail[0] if detail else "unknown error")
            )
        _run_git(checkout, "remote", "remove", "origin")
        _run_git(checkout, "checkout", "--quiet", "--detach", self.upstream_sha)
        if _git_output(checkout, "rev-parse", "HEAD") != self.upstream_sha:
            raise SynchronizationError("disposable checkout did not freeze the explicit upstream SHA")

    def _quarantine(self, path: Path, identity: str, reason: str) -> None:
        decision = {
            "schema": 1,
            "format": POLICY["candidate_format"],
            "status": "quarantined",
            "candidate_identity": identity,
            "upstream_checkout": str(self.upstream_checkout),
            "upstream_sha": self.upstream_sha,
            "carry_set_sha256": self.set_sha256,
            "failure_class": "assembly_error",
            "reason": reason,
            "network_operations": False,
        }
        _atomic_immutable_json(path, decision)

    def run(self) -> dict[str, Any]:
        self._validate_path_separation()
        self._validate_policy()
        upstream_tree = self._validate_frozen_upstream()
        identity = self._identity()
        candidate_path, quarantine_path, checkout, evidence = self._paths(identity)
        with self._lock():
            if (candidate_path.exists() or candidate_path.is_symlink()) and (
                quarantine_path.exists() or quarantine_path.is_symlink()
            ):
                raise SynchronizationError("candidate and quarantine decisions collide")
            if candidate_path.exists() or candidate_path.is_symlink():
                return self._validate_record(
                    candidate_path, identity, checkout, evidence, upstream_tree
                )
            if quarantine_path.exists() or quarantine_path.is_symlink():
                quarantined = self._validate_quarantine(quarantine_path, identity)
                raise SynchronizationError(
                    "candidate identity already quarantined: " + quarantined["reason"]
                )
            try:
                self._clone_exact(checkout)
                manifest = self._assembler(checkout, evidence).assemble()
                try:
                    final_tree = self._validate_frozen_upstream()
                except SynchronizationError as exc:
                    raise AssemblyError(
                        f"upstream checkout changed during frozen run: {exc}"
                    ) from exc
                if final_tree != upstream_tree:
                    raise AssemblyError("upstream checkout changed during frozen run")
                manifest_path = evidence / "candidate-manifest.json"
                carries = manifest["carries"]
                record = {
                    "schema": 1,
                    "format": POLICY["candidate_format"],
                    "status": "candidate_ready",
                    "candidate_identity": identity,
                    "upstream_checkout": str(self.upstream_checkout),
                    "upstream_sha": self.upstream_sha,
                    "upstream_tree": upstream_tree,
                    "carry_set_sha256": self.set_sha256,
                    "membership_sha256": manifest["membership_sha256"],
                    "carry_order": manifest["order"],
                    "incorporated": [
                        item["name"] for item in carries if item["classification"] == "incorporated"
                    ],
                    "still_needed": [
                        item["name"] for item in carries if item["classification"] == "absent"
                    ],
                    "candidate_checkout": str(checkout),
                    "candidate_commit": manifest["candidate_head"],
                    "candidate_tree": _git_output(
                        checkout, "rev-parse", f"{manifest['candidate_head']}^{{tree}}"
                    ),
                    "candidate_manifest": str(manifest_path),
                    "candidate_manifest_sha256": sha256(manifest_path),
                    "checkout_bound_probes": manifest["checkout_bound_probes"],
                    "network_operations": False,
                    "release_engine_api": "lib.fr15.carry.CarryAssembler",
                }
                _atomic_immutable_json(candidate_path, record)
                return record
            except AssemblyError as exc:
                self._quarantine(quarantine_path, identity, str(exc))
                raise SynchronizationError(f"candidate quarantined: {exc}") from exc
