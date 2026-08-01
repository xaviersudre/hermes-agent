from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any


TRUSTED_GIT = "/usr/bin/git"
TRUSTED_PATH = "/usr/bin:/bin"


class AssemblyError(RuntimeError):
    """A fail-closed carry assembly error."""


def canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def exclusive_write(path: Path, data: bytes, mode: int = 0o444) -> None:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        with os.fdopen(descriptor, "wb", closefd=False) as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.fchmod(descriptor, mode)
    finally:
        os.close(descriptor)


def git_identity_env() -> dict[str, str]:
    """Return deterministic Git identity/config settings without host lookup."""
    return {
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_SYSTEM": os.devnull,
        "GIT_CONFIG_COUNT": "2",
        "GIT_CONFIG_KEY_0": "core.hooksPath",
        "GIT_CONFIG_VALUE_0": os.devnull,
        "GIT_CONFIG_KEY_1": "core.fsmonitor",
        "GIT_CONFIG_VALUE_1": "false",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_ALLOW_PROTOCOL": "file",
        "GIT_ASKPASS": os.devnull,
        "SSH_ASKPASS": os.devnull,
        "GIT_NO_REPLACE_OBJECTS": "1",
        "GIT_GRAFT_FILE": os.devnull,
        "GIT_OPTIONAL_LOCKS": "0",
        "GIT_PAGER": "cat",
        "PAGER": "cat",
        "GIT_AUTHOR_NAME": "Hermes FR15 Carry Assembler",
        "GIT_AUTHOR_EMAIL": "fr15-carry@localhost.invalid",
        "GIT_COMMITTER_NAME": "Hermes FR15 Carry Assembler",
        "GIT_COMMITTER_EMAIL": "fr15-carry@localhost.invalid",
        "EMAIL": "fr15-carry@localhost.invalid",
        "HOSTNAME": "localhost",
    }


def git_process_env(**overrides: str) -> dict[str, str]:
    env = {
        "PATH": TRUSTED_PATH,
        "HOME": "/nonexistent",
        "XDG_CONFIG_HOME": "/nonexistent",
        "LC_ALL": "C",
        "LANG": "C",
        **git_identity_env(),
    }
    env.update(overrides)
    return env


def git_argv(*args: str) -> list[str]:
    return [TRUSTED_GIT, "--no-replace-objects", *args]


def run(argv: list[str], cwd: Path, *, input_bytes: bytes | None = None, check: bool = True):
    process = subprocess.run(
        argv,
        cwd=cwd,
        input=input_bytes,
        capture_output=True,
        text=input_bytes is None,
        env=git_process_env(),
    )
    if check and process.returncode:
        stderr = process.stderr if isinstance(process.stderr, str) else process.stderr.decode(errors="replace")
        stdout = process.stdout if isinstance(process.stdout, str) else process.stdout.decode(errors="replace")
        detail = (stderr or stdout).strip().splitlines()
        raise AssemblyError(f"command failed ({process.returncode}): {' '.join(argv)}: {detail[0] if detail else ''}")
    return process


def git(repo: Path, *args: str, check: bool = True):
    return run(git_argv(*args), repo, check=check)


def git_output(repo: Path, *args: str) -> str:
    return git(repo, *args).stdout.strip()


def safe_leaf(root: Path, name: str, label: str) -> Path:
    if not isinstance(name, str) or not name:
        raise AssemblyError(f"{label} has unsafe path")
    relative = Path(name)
    if relative.is_absolute() or ".." in relative.parts or ".git" in relative.parts:
        raise AssemblyError(f"{label} has unsafe path")
    current = root
    for part in relative.parts:
        current = current / part
        if current.is_symlink():
            raise AssemblyError(f"{label} must not contain a symlink")
    return root / relative


def patch_scope(text: str) -> list[str]:
    paths: list[str] = []
    for line in text.splitlines():
        if not line.startswith("diff --git "):
            continue
        match = re.fullmatch(r"diff --git a/(.+) b/(.+)", line)
        if not match or match.group(1) != match.group(2):
            raise AssemblyError("patch scope contains rename or malformed path")
        path = match.group(1)
        parts = Path(path).parts
        if path.startswith("/") or ".." in parts or ".git" in parts:
            raise AssemblyError(f"patch scope contains unsafe path: {path}")
        paths.append(path)
    if not paths or len(paths) != len(set(paths)):
        raise AssemblyError("patch scope is empty or duplicated")
    return sorted(paths)


def patch_id(data: bytes, cwd: Path) -> str:
    process = run(git_argv("patch-id", "--stable"), cwd, input_bytes=data, check=False)
    words = process.stdout.decode().split() if isinstance(process.stdout, bytes) else process.stdout.split()
    if process.returncode or not words:
        raise AssemblyError("patch stable identity is invalid")
    return words[0]


class CarryAssembler:
    FORMAT = "fr15-carry-candidate/v1"
    SET_KEYS = {"schema", "registry", "order", "membership_sha256", "combined_verification_commands"}
    REGISTRY_KEYS = {"name", "manifest_file", "manifest_sha256"}
    MEMBER_KEYS = {
        "schema", "name", "source_commit", "source_base", "upstream_pr", "patch_file",
        "patch_sha256", "patch_id", "allowed_files", "probe_file", "probe_sha256",
        "incorporation_probe", "verification_commands", "retirement_predicate",
    }
    CANDIDATE_KEYS = {
        "schema", "format", "checkout", "source_repository", "source_set_manifest",
        "source_set_sha256", "membership_sha256", "order", "initial_head", "upstream",
        "candidate_head", "carries", "rollback_handle", "deterministic_transaction_id",
        "checkout_bound_probes", "remote_operations",
    }
    CARRY_KEYS = {
        "name", "classification", "outcome", "commit", "source_base", "source_commit",
        "patch_sha256", "patch_id", "scope", "probe_sha256",
    }

    def __init__(
        self,
        *,
        repo: Path,
        source_repo: Path,
        artifact_dir: Path,
        set_manifest: str,
        set_sha256: str,
        upstream_ref: str,
        output_dir: Path,
        python: str | None = None,
    ):
        self.repo = repo.resolve()
        self.source_repo = source_repo.resolve()
        self.artifact_dir = artifact_dir.resolve()
        self.set_path = safe_leaf(self.artifact_dir, set_manifest, "set manifest")
        self.expected_set_sha256 = set_sha256
        self.upstream_ref = upstream_ref
        self.output_dir = output_dir.resolve()
        self.python = python or sys.executable
        self.members: dict[str, dict[str, Any]] = {}
        self.order: list[str] = []
        self.combined_commands: list[list[str]] = []

    def _ensure_repo(self, repo: Path, label: str) -> None:
        if git(repo, "rev-parse", "--is-inside-work-tree", check=False).returncode:
            raise AssemblyError(f"{label} is not a git checkout")

    def _ensure_clean(self) -> None:
        status = git_output(self.repo, "status", "--porcelain=v1", "--ignored", "--untracked-files=all")
        lines = status.splitlines()
        dirty = next((line for line in lines if not line.startswith("!! ")), None)
        if dirty:
            raise AssemblyError(f"checkout is dirty: {dirty}")
        ignored = next((line for line in lines if line.startswith("!! ")), None)
        if ignored:
            raise AssemblyError(f"checkout contains ignored content: {ignored}")
        if git_output(self.repo, "ls-files", "-u"):
            raise AssemblyError("checkout contains unmerged index entries")
        for marker in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "BISECT_LOG", "rebase-merge", "rebase-apply", "sequencer"):
            marker_path = Path(git_output(self.repo, "rev-parse", "--git-path", marker))
            if not marker_path.is_absolute():
                marker_path = self.repo / marker_path
            if marker_path.exists():
                raise AssemblyError(f"git operation is in progress: {marker}")

    def _validate_command(self, command: Any) -> None:
        if not isinstance(command, list) or not command or not all(isinstance(part, str) and part for part in command):
            raise AssemblyError("manifest command must be a nonempty string array")
        if command[0] != "{python}" or "-c" in command or "-" in command:
            raise AssemblyError("manifest command must use the selected Python without inline code")
        if "-m" in command:
            index = command.index("-m")
            if index + 1 >= len(command) or command[index + 1] != "pytest":
                raise AssemblyError("manifest Python module command must invoke pytest")

    def validate(self) -> dict[str, Any]:
        self._ensure_repo(self.repo, "checkout")
        self._ensure_repo(self.source_repo, "source repository")
        if not self.set_path.is_file() or self.set_path.is_symlink():
            raise AssemblyError("set manifest missing or symlink")
        if not re.fullmatch(r"[0-9a-f]{64}", self.expected_set_sha256 or ""):
            raise AssemblyError("set manifest checksum is malformed")
        actual_set_sha = sha256(self.set_path)
        if actual_set_sha != self.expected_set_sha256:
            raise AssemblyError("set manifest checksum mismatch")
        try:
            carry_set = json.loads(self.set_path.read_text())
        except Exception as exc:
            raise AssemblyError(f"set manifest unreadable: {exc}") from exc
        if not isinstance(carry_set, dict) or set(carry_set) != self.SET_KEYS or carry_set.get("schema") != 2:
            raise AssemblyError("unsupported or partial set manifest")
        registry, order = carry_set["registry"], carry_set["order"]
        if not isinstance(registry, list) or not isinstance(order, list):
            raise AssemblyError("set registry/order invalid")
        if any(not isinstance(entry, dict) or set(entry) != self.REGISTRY_KEYS for entry in registry):
            raise AssemblyError("registry entry shape invalid")
        names = [entry["name"] for entry in registry]
        if any(not isinstance(name, str) or not name for name in names) or len(names) != len(set(names)):
            raise AssemblyError("registry identity invalid or duplicated")
        if any(not isinstance(name, str) or name not in names for name in order) or len(order) != len(set(order)):
            raise AssemblyError("ordered identity missing, unknown, or duplicated")
        if len(order) != len(names) or set(order) != set(names):
            raise AssemblyError("order must include the complete registry")
        ordered_registry = [next(entry for entry in registry if entry["name"] == name) for name in order]
        membership = hashlib.sha256(canonical(ordered_registry)).hexdigest()
        if carry_set["membership_sha256"] != membership:
            raise AssemblyError("membership checksum mismatch (order or identity tampering)")
        members: dict[str, dict[str, Any]] = {}
        for entry in registry:
            name = entry["name"]
            manifest_path = safe_leaf(self.artifact_dir, entry["manifest_file"], "member manifest")
            if not manifest_path.is_file() or manifest_path.is_symlink() or sha256(manifest_path) != entry["manifest_sha256"]:
                raise AssemblyError(f"member manifest checksum mismatch: {name}")
            try:
                member = json.loads(manifest_path.read_text())
            except Exception as exc:
                raise AssemblyError(f"member manifest unreadable: {name}: {exc}") from exc
            if not isinstance(member, dict) or set(member) != self.MEMBER_KEYS or member.get("schema") != 2:
                raise AssemblyError(f"member manifest schema/keys invalid: {name}")
            if member["name"] != name:
                raise AssemblyError("member manifest identity mismatch")
            if not re.fullmatch(r"[0-9a-f]{40}", member["source_base"] or "") or not re.fullmatch(r"[0-9a-f]{40}", member["source_commit"] or ""):
                raise AssemblyError(f"source ancestry identity malformed: {name}")
            if git(self.source_repo, "cat-file", "-e", f"{member['source_base']}^{{commit}}", check=False).returncode or git(self.source_repo, "cat-file", "-e", f"{member['source_commit']}^{{commit}}", check=False).returncode:
                raise AssemblyError(f"source ancestry objects missing: {name}")
            if git(self.source_repo, "merge-base", "--is-ancestor", member["source_base"], member["source_commit"], check=False).returncode:
                raise AssemblyError(f"source ancestry mismatch: {name}")
            allowed = member["allowed_files"]
            if not isinstance(allowed, list) or not allowed or allowed != sorted(allowed) or len(allowed) != len(set(allowed)):
                raise AssemblyError(f"allowed scope invalid: {name}")
            for path in allowed:
                if not isinstance(path, str) or path.startswith("/") or ".." in Path(path).parts or ".git" in Path(path).parts:
                    raise AssemblyError(f"allowed scope has unsafe path: {name}")
            patch_path = safe_leaf(self.artifact_dir, member["patch_file"], "patch")
            probe_path = safe_leaf(self.artifact_dir, member["probe_file"], "probe")
            if not patch_path.is_file() or patch_path.is_symlink() or sha256(patch_path) != member["patch_sha256"]:
                raise AssemblyError(f"patch checksum mismatch: {name}")
            if not probe_path.is_file() or probe_path.is_symlink() or sha256(probe_path) != member["probe_sha256"]:
                raise AssemblyError(f"probe checksum mismatch: {name}")
            patch_data = patch_path.read_bytes()
            if patch_scope(patch_data.decode("utf-8")) != allowed:
                raise AssemblyError(f"patch scope mismatch: {name}")
            if patch_id(patch_data, self.repo) != member["patch_id"]:
                raise AssemblyError(f"patch stable identity mismatch: {name}")
            source_diff = git(self.source_repo, "diff", "--binary", member["source_base"], member["source_commit"]).stdout.encode()
            if hashlib.sha256(source_diff).hexdigest() != member["patch_sha256"] or source_diff != patch_data:
                raise AssemblyError(f"patch does not match source ancestry diff: {name}")
            if member["retirement_predicate"] != {"kind": "behavior_probe", "required_result": "incorporated"}:
                raise AssemblyError(f"retirement predicate invalid: {name}")
            bound_probe = "{artifact_dir}/" + member["probe_file"]
            if member["incorporation_probe"].count(bound_probe) != 1:
                raise AssemblyError(f"incorporation command not bound to checksummed probe: {name}")
            self._validate_command(member["incorporation_probe"])
            if not isinstance(member["verification_commands"], list):
                raise AssemblyError(f"verification commands invalid: {name}")
            for command in member["verification_commands"]:
                self._validate_command(command)
            member = dict(member)
            member["_patch_path"] = patch_path
            members[name] = member
        combined = carry_set["combined_verification_commands"]
        if not isinstance(combined, list):
            raise AssemblyError("combined verification commands invalid")
        for command in combined:
            self._validate_command(command)
        self.members, self.order, self.combined_commands = members, list(order), combined
        return {"set_sha256": actual_set_sha, "membership_sha256": membership, "order": list(order)}

    def _commit_matches_member(self, commit: str, member: dict[str, Any]) -> bool:
        parent_words = git_output(self.repo, "rev-list", "--parents", "-n", "1", commit).split()
        if len(parent_words) != 2:
            return False
        parent = parent_words[1]
        with tempfile.TemporaryDirectory(prefix="fr15-index-") as directory:
            index_path = Path(directory) / "index"
            env = git_process_env(GIT_INDEX_FILE=str(index_path))
            read_tree = subprocess.run(git_argv("read-tree", parent), cwd=self.repo, capture_output=True, env=env)
            if read_tree.returncode:
                return False
            apply = subprocess.run(
                git_argv("apply", "--cached", "--whitespace=nowarn", str(member["_patch_path"])),
                cwd=self.repo,
                capture_output=True,
                env=env,
            )
            if apply.returncode:
                return False
            expected_tree = subprocess.run(
                git_argv("write-tree"), cwd=self.repo, text=True, capture_output=True, env=env
            )
            if expected_tree.returncode:
                return False
        return expected_tree.stdout.strip() == git_output(self.repo, "rev-parse", f"{commit}^{{tree}}")

    def _existing_carries(self, upstream: str) -> dict[str, str]:
        commits_text = git_output(self.repo, "rev-list", "--reverse", f"{upstream}..HEAD")
        commits = commits_text.splitlines() if commits_text else []
        if len(commits) > len(self.order):
            raise AssemblyError("unexpected checkout history: too many local commits")
        existing: dict[str, str] = {}
        for index, commit in enumerate(commits):
            expected_name = self.order[index]
            member = self.members[expected_name]
            data = git(self.repo, "show", "--pretty=format:", "--binary", commit).stdout.encode()
            paths_text = git_output(self.repo, "diff-tree", "--no-commit-id", "--name-only", "-r", commit)
            paths = sorted(paths_text.splitlines()) if paths_text else []
            if (
                patch_id(data, self.repo) != member["patch_id"]
                or paths != member["allowed_files"]
                or not self._commit_matches_member(commit, member)
            ):
                raise AssemblyError(f"unexpected checkout history: {commit}")
            existing[expected_name] = commit
        return existing

    def _expand(self, command: list[str]) -> list[str]:
        values = {"python": self.python, "repo": str(self.repo), "artifact_dir": str(self.artifact_dir)}
        try:
            return [part.format(**values) for part in command]
        except KeyError as exc:
            raise AssemblyError(f"unknown command placeholder: {exc.args[0]}") from exc

    def _command_state(self) -> tuple[str, str, str, str]:
        git_dir = Path(git_output(self.repo, "rev-parse", "--git-dir"))
        if not git_dir.is_absolute():
            git_dir = self.repo / git_dir
        config = git_dir / "config"
        config_sha = sha256(config) if config.is_file() else "missing"
        return (
            git_output(self.repo, "rev-parse", "HEAD"),
            git_output(self.repo, "status", "--porcelain=v1", "--ignored", "--untracked-files=all"),
            git_output(self.repo, "for-each-ref", "--format=%(refname)%00%(objectname)"),
            config_sha,
        )

    def _transaction_state(self) -> dict[str, Any]:
        git_dir = Path(git_output(self.repo, "rev-parse", "--git-dir"))
        if not git_dir.is_absolute():
            git_dir = self.repo / git_dir
        config_path = git_dir / "config"
        symbolic = git(self.repo, "symbolic-ref", "-q", "HEAD", check=False)
        refs_text = git_output(self.repo, "for-each-ref", "--format=%(refname)%00%(objectname)")
        refs = dict(line.split("\0", 1) for line in refs_text.splitlines()) if refs_text else {}
        return {
            "head": git_output(self.repo, "rev-parse", "HEAD"),
            "head_symbolic": symbolic.stdout.strip() if symbolic.returncode == 0 else None,
            "refs": refs,
            "config_path": config_path,
            "config_bytes": config_path.read_bytes() if config_path.is_file() else None,
            "config_mode": config_path.stat().st_mode & 0o777 if config_path.is_file() else None,
        }

    def _restore_transaction_state(self, state: dict[str, Any]) -> None:
        config_path = state["config_path"]
        config_bytes = state["config_bytes"]
        if config_bytes is None:
            config_path.unlink(missing_ok=True)
        else:
            descriptor, temporary = tempfile.mkstemp(prefix="config.fr15-restore-", dir=config_path.parent)
            try:
                with os.fdopen(descriptor, "wb") as stream:
                    stream.write(config_bytes)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.chmod(temporary, state["config_mode"])
                os.replace(temporary, config_path)
            finally:
                if os.path.exists(temporary):
                    os.unlink(temporary)

        expected_refs = state["refs"]
        current_text = git_output(self.repo, "for-each-ref", "--format=%(refname)%00%(objectname)")
        current_refs = dict(line.split("\0", 1) for line in current_text.splitlines()) if current_text else {}
        for ref in sorted(set(current_refs) - set(expected_refs)):
            git(self.repo, "update-ref", "-d", ref)
        for ref, commit in sorted(expected_refs.items()):
            if current_refs.get(ref) != commit:
                git(self.repo, "update-ref", ref, commit)

        if state["head_symbolic"] is None:
            git(self.repo, "update-ref", "--no-deref", "HEAD", state["head"])
        else:
            git(self.repo, "symbolic-ref", "HEAD", state["head_symbolic"])
        git(self.repo, "reset", "--hard", state["head"])
        git(self.repo, "clean", "-fdx")

        restored = self._transaction_state()
        for key in ("head", "head_symbolic", "refs", "config_bytes", "config_mode"):
            if restored[key] != state[key]:
                raise AssemblyError(f"rollback did not restore checkout {key}")

    def _command_env(self, sandbox: Path) -> dict[str, str]:
        bootstrap = str(Path(__file__).resolve().parent)
        home = sandbox / "home"
        cache = sandbox / "xdg-cache"
        config = sandbox / "xdg-config"
        temporary = sandbox / "tmp"
        for directory in (home, cache, config, temporary):
            directory.mkdir(mode=0o700)
        return {
            "PATH": TRUSTED_PATH,
            "LC_ALL": "C",
            "LANG": "C",
            "HOME": str(home),
            "XDG_CACHE_HOME": str(cache),
            "XDG_CONFIG_HOME": str(config),
            "TMPDIR": str(temporary),
            "PYTHONPATH": os.pathsep.join((bootstrap, str(self.repo))),
            "PYTHONNOUSERSITE": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTEST_ADDOPTS": "-p no:cacheprovider",
            "FR15_CARRY_CHECKOUT": str(self.repo),
            **git_identity_env(),
        }

    def _run_checkout_command(self, argv: list[str], mutation_label: str):
        before = self._command_state()
        cache_link = self.repo / ".pytest-cache"
        if cache_link.exists() or cache_link.is_symlink():
            raise AssemblyError("checkout cache path exists before isolated command")
        process = None
        cache_intact = False
        with tempfile.TemporaryDirectory(prefix=".fr15-command-", dir=self.repo.parent) as directory:
            sandbox = Path(directory)
            cache_target = sandbox / "pytest-cache"
            cache_target.mkdir(mode=0o700)
            cache_link.symlink_to(cache_target, target_is_directory=True)
            try:
                process = subprocess.run(
                    argv,
                    cwd=self.repo,
                    text=True,
                    capture_output=True,
                    env=self._command_env(sandbox),
                )
                cache_intact = cache_link.is_symlink() and cache_link.resolve() == cache_target.resolve()
            finally:
                if cache_link.is_symlink() and cache_link.resolve() == cache_target.resolve():
                    cache_link.unlink()
        if not cache_intact or self._command_state() != before:
            raise AssemblyError(mutation_label)
        return process

    def _probe(self, member: dict[str, Any]) -> str:
        argv = self._expand(member["incorporation_probe"])
        process = self._run_checkout_command(
            argv, f"incorporation probe mutated checkout state: {member['name']}"
        )
        if process.returncode == 0:
            return "incorporated"
        if process.returncode == 1:
            return "absent"
        detail = (process.stderr or process.stdout).strip().splitlines()
        raise AssemblyError(
            f"incorporation probe ambiguous: {member['name']} (exit {process.returncode}): "
            f"{detail[0] if detail else ''}"
        )

    def _verify(self, command: list[str], label: str) -> None:
        argv = self._expand(command)
        process = self._run_checkout_command(argv, f"{label} mutated checkout state")
        if process.returncode:
            detail = (process.stderr or process.stdout).strip().splitlines()
            raise AssemblyError(f"{label} failed (exit {process.returncode}): {detail[0] if detail else ''}")

    def _transaction_id(self, *, initial_head: str, upstream: str, validated: dict[str, Any]) -> str:
        return hashlib.sha256(canonical({
            "format": self.FORMAT,
            "checkout": str(self.repo),
            "initial_head": initial_head,
            "upstream": upstream,
            "set_sha256": validated["set_sha256"],
            "membership_sha256": validated["membership_sha256"],
        })).hexdigest()

    def _validate_candidate_history(self, manifest: dict[str, Any], carries: list[dict[str, Any]]) -> None:
        initial_commits: list[str] = []
        candidate_commits: list[str] = []
        existing_prefix = True
        for item in carries:
            outcome = item["outcome"]
            if outcome == "existing_carry":
                if not existing_prefix:
                    raise AssemblyError("candidate commit accounting mismatch")
                initial_commits.append(item["commit"])
                candidate_commits.append(item["commit"])
            else:
                existing_prefix = False
                if outcome == "carried":
                    candidate_commits.append(item["commit"])

        expected_initial = initial_commits[-1] if initial_commits else manifest["upstream"]
        expected_candidate = candidate_commits[-1] if candidate_commits else manifest["upstream"]
        actual_text = git_output(
            self.repo, "rev-list", "--reverse", f"{manifest['upstream']}..{manifest['candidate_head']}"
        )
        actual_commits = actual_text.splitlines() if actual_text else []
        if (
            manifest["initial_head"] != expected_initial
            or manifest["candidate_head"] != expected_candidate
            or actual_commits != candidate_commits
        ):
            raise AssemblyError("candidate commit accounting mismatch")
        parent = manifest["upstream"]
        for commit in candidate_commits:
            if git_output(self.repo, "rev-parse", f"{commit}^") != parent:
                raise AssemblyError("candidate commit accounting mismatch")
            parent = commit

    def _validate_existing_incorporated(self, carries: list[dict[str, Any]]) -> None:
        state = self._transaction_state()
        try:
            for item in carries:
                if item["outcome"] != "incorporated":
                    continue
                name = item["name"]
                if self._probe(self.members[name]) != "incorporated":
                    raise AssemblyError(f"candidate incorporated probe mismatch: {name}")
        except BaseException as exc:
            try:
                self._restore_transaction_state(state)
            except BaseException as restore_exc:
                raise AssemblyError(f"checkout rollback failed: {restore_exc}") from exc
            raise

    def _existing(self, validated: dict[str, Any]) -> dict[str, Any] | None:
        if not self.output_dir.exists():
            return None
        manifest_path = self.output_dir / "candidate-manifest.json"
        checksum_path = self.output_dir / "candidate-manifest.json.sha256"
        if not self.output_dir.is_dir() or not manifest_path.is_file() or not checksum_path.is_file():
            raise AssemblyError("partial candidate output exists")
        if self.output_dir.stat().st_mode & 0o222 or manifest_path.stat().st_mode & 0o222 or checksum_path.stat().st_mode & 0o222:
            raise AssemblyError("candidate evidence is writable")
        expected = checksum_path.read_text().strip()
        if not re.fullmatch(r"[0-9a-f]{64}", expected) or sha256(manifest_path) != expected:
            raise AssemblyError("candidate manifest checksum mismatch")
        try:
            manifest = json.loads(manifest_path.read_text())
        except Exception as exc:
            raise AssemblyError(f"candidate manifest unreadable: {exc}") from exc
        if not isinstance(manifest, dict) or set(manifest) != self.CANDIDATE_KEYS:
            raise AssemblyError("candidate manifest shape mismatch")
        if manifest["schema"] != 1 or manifest["format"] != self.FORMAT:
            raise AssemblyError("candidate manifest format mismatch")
        expected_bindings = {
            "checkout": str(self.repo),
            "source_repository": str(self.source_repo),
            "source_set_manifest": str(self.set_path),
            "source_set_sha256": validated["set_sha256"],
            "membership_sha256": validated["membership_sha256"],
            "order": self.order,
            "checkout_bound_probes": True,
            "remote_operations": False,
        }
        if any(manifest.get(key) != value for key, value in expected_bindings.items()):
            raise AssemblyError("candidate manifest binding mismatch")
        for key in ("initial_head", "upstream", "candidate_head"):
            if not isinstance(manifest[key], str) or not re.fullmatch(r"[0-9a-f]{40}", manifest[key]):
                raise AssemblyError("candidate manifest Git identity malformed")
            if git(self.repo, "cat-file", "-e", f"{manifest[key]}^{{commit}}", check=False).returncode:
                raise AssemblyError("candidate manifest Git object missing")
        if git_output(self.repo, "rev-parse", "--verify", self.upstream_ref) != manifest["upstream"]:
            raise AssemblyError("candidate upstream binding mismatch")
        if git(self.repo, "merge-base", "--is-ancestor", manifest["upstream"], manifest["initial_head"], check=False).returncode:
            raise AssemblyError("candidate initial ancestry mismatch")
        if git(self.repo, "merge-base", "--is-ancestor", manifest["initial_head"], manifest["candidate_head"], check=False).returncode:
            raise AssemblyError("candidate final ancestry mismatch")
        transaction = self._transaction_id(initial_head=manifest["initial_head"], upstream=manifest["upstream"], validated=validated)
        if manifest["deterministic_transaction_id"] != transaction:
            raise AssemblyError("candidate transaction identity mismatch")
        carries = manifest["carries"]
        if not isinstance(carries, list) or len(carries) != len(self.order):
            raise AssemblyError("candidate carry accounting mismatch")
        for index, item in enumerate(carries):
            name = self.order[index]
            member = self.members[name]
            if not isinstance(item, dict) or set(item) != self.CARRY_KEYS:
                raise AssemblyError("candidate carry shape mismatch")
            expected_member = {
                "name": name,
                "source_base": member["source_base"],
                "source_commit": member["source_commit"],
                "patch_sha256": member["patch_sha256"],
                "patch_id": member["patch_id"],
                "scope": member["allowed_files"],
                "probe_sha256": member["probe_sha256"],
            }
            if any(item.get(key) != value for key, value in expected_member.items()):
                raise AssemblyError(f"candidate carry identity mismatch: {name}")
            pair = (item.get("classification"), item.get("outcome"))
            if pair == ("incorporated", "incorporated"):
                if item.get("commit") is not None:
                    raise AssemblyError(f"candidate incorporated commit mismatch: {name}")
            elif pair in (("absent", "carried"), ("absent", "existing_carry")):
                commit = item.get("commit")
                if not isinstance(commit, str) or not re.fullmatch(r"[0-9a-f]{40}", commit):
                    raise AssemblyError(f"candidate carry commit malformed: {name}")
                if git(self.repo, "merge-base", "--is-ancestor", commit, manifest["candidate_head"], check=False).returncode:
                    raise AssemblyError(f"candidate carry commit ancestry mismatch: {name}")
                if not self._commit_matches_member(commit, member):
                    raise AssemblyError(f"candidate carry tree mismatch: {name}")
            else:
                raise AssemblyError(f"candidate carry classification mismatch: {name}")
        self._validate_candidate_history(manifest, carries)
        self._ensure_clean()
        if git_output(self.repo, "rev-parse", "HEAD") != manifest["candidate_head"]:
            raise AssemblyError("candidate checkout identity mismatch")
        self._validate_existing_incorporated(carries)
        handle = manifest["rollback_handle"]
        expected_ref = f"refs/fr15-carry-rollback/{transaction}"
        if handle != {"kind": "git-ref", "ref": expected_ref, "commit": manifest["initial_head"]}:
            raise AssemblyError("rollback handle shape mismatch")
        if git(self.repo, "rev-parse", "--verify", expected_ref, check=False).returncode or git_output(self.repo, "rev-parse", expected_ref) != manifest["initial_head"]:
            raise AssemblyError("rollback handle mismatch")
        return manifest

    def assemble(self) -> dict[str, Any]:
        validated = self.validate()
        self._ensure_clean()
        existing = self._existing(validated)
        if existing is not None:
            return existing
        initial_head = git_output(self.repo, "rev-parse", "HEAD")
        upstream = git_output(self.repo, "rev-parse", "--verify", self.upstream_ref)
        if git(self.repo, "merge-base", "--is-ancestor", upstream, initial_head, check=False).returncode:
            raise AssemblyError("checkout is not based on selected upstream ancestry")
        existing_carries = self._existing_carries(upstream)
        transaction_state = self._transaction_state()
        transaction = self._transaction_id(initial_head=initial_head, upstream=upstream, validated=validated)
        rollback_ref = f"refs/fr15-carry-rollback/{transaction}"
        ref = git(self.repo, "rev-parse", "--verify", rollback_ref, check=False)
        if ref.returncode == 0:
            if ref.stdout.strip() != initial_head:
                raise AssemblyError("rollback handle collision")
        else:
            git(self.repo, "update-ref", rollback_ref, initial_head, "0" * 40)
        carries = []
        try:
            for index, name in enumerate(self.order):
                member = self.members[name]
                if name in existing_carries:
                    classification = "absent"
                    outcome = "existing_carry"
                    commit = existing_carries[name]
                else:
                    classification = self._probe(member)
                    outcome = "incorporated"
                    commit = None
                if name not in existing_carries and classification == "absent":
                    check = git(self.repo, "apply", "--check", str(member["_patch_path"]), check=False)
                    if check.returncode:
                        raise AssemblyError(f"patch conflict: {name}")
                    git(self.repo, "apply", "--index", str(member["_patch_path"]))
                    timestamp = f"@{946684800 + index} +0000"
                    env = {
                        **git_process_env(),
                        "GIT_AUTHOR_DATE": timestamp,
                        "GIT_COMMITTER_DATE": timestamp,
                    }
                    process = subprocess.run(
                        git_argv("commit", "-m", f"carry: {name}", "-m", f"FR12-patch-sha256: {member['patch_sha256']}"),
                        cwd=self.repo,
                        text=True,
                        capture_output=True,
                        env=env,
                    )
                    if process.returncode:
                        raise AssemblyError(f"commit failed: {name}: {(process.stderr or process.stdout).strip()}")
                    commit = git_output(self.repo, "rev-parse", "HEAD")
                    outcome = "carried"
                for verify_index, command in enumerate(member["verification_commands"], 1):
                    self._verify(command, f"{name} verification {verify_index}")
                carries.append({
                    "name": name,
                    "classification": classification,
                    "outcome": outcome,
                    "commit": commit,
                    "source_base": member["source_base"],
                    "source_commit": member["source_commit"],
                    "patch_sha256": member["patch_sha256"],
                    "patch_id": member["patch_id"],
                    "scope": member["allowed_files"],
                    "probe_sha256": member["probe_sha256"],
                })
            for index, command in enumerate(self.combined_commands, 1):
                self._verify(command, f"combined verification {index}")
            self._ensure_clean()
            candidate_head = git_output(self.repo, "rev-parse", "HEAD")
            manifest = {
                "schema": 1,
                "format": self.FORMAT,
                "checkout": str(self.repo),
                "source_repository": str(self.source_repo),
                "source_set_manifest": str(self.set_path),
                "source_set_sha256": validated["set_sha256"],
                "membership_sha256": validated["membership_sha256"],
                "order": self.order,
                "initial_head": initial_head,
                "upstream": upstream,
                "candidate_head": candidate_head,
                "carries": carries,
                "rollback_handle": {"kind": "git-ref", "ref": rollback_ref, "commit": initial_head},
                "deterministic_transaction_id": transaction,
                "checkout_bound_probes": True,
                "remote_operations": False,
            }
            self.output_dir.mkdir(parents=True, exist_ok=False, mode=0o700)
            manifest_path = self.output_dir / "candidate-manifest.json"
            checksum_path = self.output_dir / "candidate-manifest.json.sha256"
            manifest_bytes = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode()
            exclusive_write(manifest_path, manifest_bytes)
            exclusive_write(checksum_path, (sha256(manifest_path) + "\n").encode())
            directory_fd = os.open(self.output_dir, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
            os.chmod(self.output_dir, 0o555)
            return manifest
        except BaseException as exc:
            rollback_error = None
            try:
                self._restore_transaction_state(transaction_state)
            except BaseException as restore_exc:
                rollback_error = restore_exc
            if self.output_dir.exists():
                os.chmod(self.output_dir, 0o700)
                for path in self.output_dir.iterdir():
                    os.chmod(path, 0o600)
                    path.unlink()
                self.output_dir.rmdir()
            if rollback_error is not None:
                raise AssemblyError(f"checkout rollback failed: {rollback_error}") from exc
            raise
