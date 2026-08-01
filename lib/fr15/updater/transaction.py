"""Fail-closed, local-only fork-aware updater transaction."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Dict, Optional, Sequence

SHA1 = re.compile(r"^(?!0{40}$)[0-9a-f]{40}$")
TRUSTED_GIT = Path("/usr/bin/git")


class UpdaterError(RuntimeError):
    """An updater precondition or transaction failed closed."""


def _canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _atomic_json(path: Path, value: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise UpdaterError("transaction journal must not be a symlink")
    fd, temporary = tempfile.mkstemp(prefix=".fr15-updater-", dir=str(path.parent))
    try:
        os.fchmod(fd, stat.S_IRUSR | stat.S_IWUSR)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, indent=2, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


def _git_environment() -> Dict[str, str]:
    environment = {
        key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")
    }
    environment.update({
        "HOME": "/var/empty", "XDG_CONFIG_HOME": "/var/empty", "LC_ALL": "C",
        "LANG": "C", "PATH": "/usr/bin:/bin", "GIT_ALLOW_PROTOCOL": "file",
        "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_SYSTEM": "/dev/null",
        "GIT_CONFIG_COUNT": "2", "GIT_CONFIG_KEY_0": "core.hooksPath",
        "GIT_CONFIG_VALUE_0": "/dev/null", "GIT_CONFIG_KEY_1": "core.fsmonitor",
        "GIT_CONFIG_VALUE_1": "false", "GIT_OPTIONAL_LOCKS": "0",
        "GIT_NO_REPLACE_OBJECTS": "1", "GIT_PAGER": "cat", "PAGER": "cat",
    })
    return environment


def _git_bytes(repo: Path, args: Sequence[str]) -> bytes:
    completed = subprocess.run(
        [str(TRUSTED_GIT), "--no-replace-objects", *args], cwd=str(repo),
        env=_git_environment(), capture_output=True, check=False,
    )
    if completed.returncode:
        detail = (completed.stderr or completed.stdout).decode("utf-8", "replace").strip()
        raise UpdaterError("local Git evidence failed: " + (detail.splitlines()[0] if detail else "unknown error"))
    return completed.stdout


def _worktree_matches_head(repo: Path) -> bool:
    """Compare checkout bytes/modes to HEAD without status, filters, hooks, or fsmonitor."""
    head = _git(repo, ("rev-parse", "--verify", "HEAD^{commit}"))
    expected: Dict[str, tuple[str, str]] = {}
    for record in _git_bytes(repo, ("ls-tree", "-rz", "--full-tree", head)).split(b"\0"):
        if not record:
            continue
        metadata, raw_path = record.split(b"\t", 1)
        mode, kind, object_id = metadata.decode("ascii").split()
        path = raw_path.decode("utf-8", "surrogateescape")
        if kind != "blob" or mode not in {"100644", "100755", "120000"}:
            return False
        expected[path] = (mode, object_id)

    actual: Dict[str, Path] = {}
    for path in repo.rglob("*"):
        relative = path.relative_to(repo)
        if relative.parts and relative.parts[0] == ".git":
            continue
        if path.is_symlink() or path.is_file():
            actual[relative.as_posix()] = path
    if set(actual) != set(expected):
        return False

    for relative, path in actual.items():
        mode, object_id = expected[relative]
        if mode == "120000":
            if not path.is_symlink():
                return False
            content = os.readlink(path).encode("utf-8", "surrogateescape")
        else:
            if path.is_symlink() or not path.is_file():
                return False
            executable = bool(stat.S_IMODE(path.stat().st_mode) & 0o111)
            if executable != (mode == "100755"):
                return False
            content = path.read_bytes()
        blob_header = ("blob %d\0" % len(content)).encode("ascii")
        if hashlib.sha1(blob_header + content).hexdigest() != object_id:
            return False
    return True


def _git(repo: Path, args: Sequence[str]) -> str:
    if tuple(args) == ("status", "--porcelain=v1", "--untracked-files=all"):
        return "" if _worktree_matches_head(repo) else "dirty"
    return _git_bytes(repo, args).decode("utf-8", "surrogateescape").strip()


def _exact_commit(value: Any, label: str) -> str:
    if not isinstance(value, str) or SHA1.fullmatch(value) is None:
        raise UpdaterError(label + " must be an exact 40-character lowercase commit")
    return value


def _inside(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _reject_symlinks(path: Path) -> None:
    if path.is_symlink():
        raise UpdaterError("symlink is forbidden in transaction fixture: " + str(path))
    if path.is_dir():
        for item in path.rglob("*"):
            if ".git" in item.relative_to(path).parts:
                continue
            if item.is_symlink():
                raise UpdaterError("symlink is forbidden in transaction fixture: " + str(item))


def _materialize_commit(repo: Path, commit: str, destination: Path) -> None:
    """Materialize regular files from an immutable commit without checkout machinery."""
    destination.mkdir()
    directories = set()
    records = _git_bytes(repo, ("ls-tree", "-rz", "--full-tree", commit)).split(b"\0")
    for record in records:
        if not record:
            continue
        metadata, raw_path = record.split(b"\t", 1)
        mode, kind, object_id = metadata.decode("ascii").split()
        relative = PurePosixPath(raw_path.decode("utf-8", "surrogateescape"))
        if (
            kind != "blob"
            or mode not in {"100644", "100755"}
            or relative.is_absolute()
            or not relative.parts
            or any(part in {"", ".", ".."} for part in relative.parts)
        ):
            raise UpdaterError("approved commit contains an unsupported tree entry")
        target = destination.joinpath(*relative.parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        directories.update(target.parents)
        content = _git_bytes(repo, ("cat-file", "blob", object_id))
        blob_header = ("blob %d\0" % len(content)).encode("ascii")
        if hashlib.sha1(blob_header + content).hexdigest() != object_id:
            raise UpdaterError("approved commit object content mismatch")
        target.write_bytes(content)
        target.chmod(0o755 if mode == "100755" else 0o644)
    for directory in directories:
        if directory == destination or _inside(directory, destination):
            directory.chmod(0o755)


def _content_digest(root: Path) -> str:
    records = []
    for path in sorted(root.rglob("*"), key=lambda item: item.as_posix()):
        relative = path.relative_to(root)
        if ".git" in relative.parts:
            continue
        if path.is_symlink():
            raise UpdaterError("source checkout contains a symlink")
        mode = stat.S_IMODE(path.stat().st_mode)
        if path.is_dir():
            records.append([relative.as_posix() + "/", mode, None])
        elif path.is_file():
            records.append([relative.as_posix(), mode, hashlib.sha256(path.read_bytes()).hexdigest()])
        else:
            raise UpdaterError("source checkout contains a special file")
    return hashlib.sha256(_canonical(records)).hexdigest()


def _copy(source: Path, destination: Path) -> None:
    if source.is_dir():
        shutil.copytree(source, destination, copy_function=shutil.copy2)
    else:
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)


def _remove(path: Path) -> None:
    if path.is_symlink() or path.is_file():
        path.unlink(missing_ok=True)
    elif path.exists():
        shutil.rmtree(path)


class ForkAwareUpdater:
    """Install one approved local fork checkout into a disposable sandbox."""

    def __init__(self, policy: Dict[str, Any]):
        if not isinstance(policy, dict) or set(policy) != {"schema_version", "stable_fork", "official_webui"}:
            raise UpdaterError("updater policy shape mismatch")
        fork = policy.get("stable_fork")
        webui = policy.get("official_webui")
        if policy.get("schema_version") != 1 or not isinstance(fork, dict) or not isinstance(webui, dict):
            raise UpdaterError("updater policy is invalid")
        if set(fork) != {"repository", "approved_commits"} or set(webui) != {"repository"}:
            raise UpdaterError("updater policy source shape mismatch")
        if not isinstance(fork["repository"], str) or not isinstance(webui["repository"], str):
            raise UpdaterError("updater policy repository is invalid")
        approved = fork["approved_commits"]
        if not isinstance(approved, list) or not approved or len(set(approved)) != len(approved):
            raise UpdaterError("updater policy approved commits are invalid")
        for commit in approved:
            _exact_commit(commit, "approved stable-fork commit")
        self.policy = policy

    def _checkout_evidence(self, path_value: Any, commit_value: Any, repository: str, label: str) -> Dict[str, str]:
        commit = _exact_commit(commit_value, label + " commit")
        path = Path(path_value).resolve(strict=True) if isinstance(path_value, (str, os.PathLike)) else None
        if path is None or not path.is_dir() or not (path / ".git").exists():
            raise UpdaterError(label + " source must be a local Git checkout")
        origin_raw = _git_bytes(
            path,
            ("config", "--local", "--no-includes", "--null", "--get-all", "remote.origin.url"),
        )
        if not origin_raw.endswith(b"\0"):
            raise UpdaterError(label + " origin evidence is malformed")
        origins = origin_raw[:-1].split(b"\0")
        if len(origins) != 1:
            raise UpdaterError(label + " source must have exactly one local origin URL")
        origin = origins[0].decode("utf-8", "surrogateescape")
        if origin != repository:
            raise UpdaterError(label + " origin mismatch")
        head = _git(path, ("rev-parse", "--verify", "HEAD^{commit}"))
        if head != commit:
            raise UpdaterError(label + " checkout revision mismatch")
        if _git(path, ("status", "--porcelain=v1", "--untracked-files=all")):
            raise UpdaterError(label + " checkout must be clean")
        tree = _git(path, ("rev-parse", "--verify", commit + "^{tree}"))
        with tempfile.TemporaryDirectory(prefix="fr15-commit-evidence-") as temporary:
            snapshot = Path(temporary) / "snapshot"
            _materialize_commit(path, commit, snapshot)
            content_sha256 = _content_digest(snapshot)
        return {
            "path": str(path), "repository": repository, "commit": commit,
            "tree": tree, "content_sha256": content_sha256,
        }

    def run(
        self,
        plan: Dict[str, Any],
        *,
        phase_hook: Optional[Callable[[str, Dict[str, str]], None]] = None,
    ) -> Dict[str, Any]:
        required = {
            "schema_version", "core_source", "core_commit", "webui_source", "webui_commit",
            "sandbox_root", "install_root", "dependency_state", "service_state", "transaction_root",
        }
        if not isinstance(plan, dict) or set(plan) != required or plan.get("schema_version") != 1:
            raise UpdaterError("updater plan shape mismatch")
        core_commit = _exact_commit(plan["core_commit"], "core commit")
        if core_commit not in self.policy["stable_fork"]["approved_commits"]:
            raise UpdaterError("core commit is not approved by stable-fork policy")
        _exact_commit(plan["webui_commit"], "WebUI commit")

        core = self._checkout_evidence(plan["core_source"], core_commit,
                                       self.policy["stable_fork"]["repository"], "core")
        webui = self._checkout_evidence(plan["webui_source"], plan["webui_commit"],
                                        self.policy["official_webui"]["repository"], "WebUI")
        sandbox_raw = Path(plan["sandbox_root"]).absolute()
        if sandbox_raw.is_symlink():
            raise UpdaterError("sandbox_root must not be a symlink")
        sandbox = sandbox_raw.resolve(strict=True)
        mutable = {}
        for name in ("install_root", "dependency_state", "service_state", "transaction_root"):
            raw = Path(plan[name]).absolute()
            try:
                relative = raw.relative_to(sandbox_raw)
            except ValueError:
                raise UpdaterError(name + " must be strictly inside sandbox_root")
            current = sandbox_raw
            for component in relative.parts:
                current = current / component
                if current.is_symlink():
                    raise UpdaterError(name + " path must not contain a symlink")
            mutable[name] = raw.resolve(strict=False)
        for name, path in mutable.items():
            if not _inside(path, sandbox) or path == sandbox:
                raise UpdaterError(name + " must be strictly inside sandbox_root")
        if len(set(mutable.values())) != len(mutable):
            raise UpdaterError("transaction paths must be distinct")
        for left_name, left in mutable.items():
            for right_name, right in mutable.items():
                if left_name != right_name and (_inside(left, right) or _inside(right, left)):
                    raise UpdaterError("transaction paths must not overlap")
        for name in ("install_root", "dependency_state", "service_state"):
            if not mutable[name].exists():
                raise UpdaterError(name + " fixture must exist")
            _reject_symlinks(mutable[name])

        identity = hashlib.sha256(_canonical({
            "core": core, "webui": webui,
            "paths": {name: str(path) for name, path in mutable.items()},
        })).hexdigest()[:24]
        transaction = mutable["transaction_root"] / ("fr15-updater-" + identity)
        if transaction.exists():
            raise UpdaterError("transaction identity already exists")
        backup = transaction / "backup"
        stage = transaction / "stage"
        backup.mkdir(parents=True)
        paths = {name: str(path) for name, path in mutable.items()}
        journal: Dict[str, Any] = {
            "schema_version": 1, "transaction_id": "fr15-updater-" + identity,
            "status": "prepared", "core": core,
            "webui": {**webui, "installed": False}, "paths": paths,
            "backup_root": str(backup), "failure_phase": None,
        }
        journal_path = transaction / "transaction.json"
        _atomic_json(journal_path, journal)
        for name in ("install_root", "dependency_state", "service_state"):
            _copy(mutable[name], backup / name)

        phase = "installing"
        try:
            _materialize_commit(Path(core["path"]), core["commit"], stage)
            if _content_digest(stage) != core["content_sha256"]:
                raise UpdaterError("staged source content evidence mismatch")
            _remove(mutable["install_root"])
            os.replace(stage, mutable["install_root"])
            phase = "installed"
            if phase_hook is not None:
                phase_hook(phase, paths)
            phase = "validated"
            if _content_digest(mutable["install_root"]) != core["content_sha256"]:
                raise UpdaterError("installed source validation failed")
            if phase_hook is not None:
                phase_hook(phase, paths)
            # The independently official WebUI checkout is evidence-only and must remain untouched.
            after_webui = self._checkout_evidence(plan["webui_source"], plan["webui_commit"],
                                                  self.policy["official_webui"]["repository"], "WebUI")
            if after_webui != webui:
                raise UpdaterError("official WebUI evidence changed during transaction")
            journal["status"] = "committed"
            _atomic_json(journal_path, journal)
            return journal
        except BaseException as exc:
            rollback_error = None
            for name in ("install_root", "dependency_state", "service_state"):
                try:
                    _remove(mutable[name])
                    _copy(backup / name, mutable[name])
                except BaseException as restore_exc:
                    rollback_error = restore_exc
            journal["status"] = "rollback_failed" if rollback_error else "rolled_back"
            journal["failure_phase"] = phase
            journal["error"] = type(exc).__name__
            _atomic_json(journal_path, journal)
            if rollback_error:
                raise UpdaterError("transaction failed and rollback failed: %s" % rollback_error) from exc
            raise UpdaterError("transaction failed and rolled back during %s: %s" % (phase, exc)) from exc
