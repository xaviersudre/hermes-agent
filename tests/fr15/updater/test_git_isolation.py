from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

import pytest

from lib.fr15.updater.transaction import ForkAwareUpdater, UpdaterError, _git


FORK_URL = "https://github.com/xaviersudre/hermes-agent.git"
WEBUI_URL = "https://github.com/NousResearch/hermes-webui.git"


def _run(repo: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", *args],
        cwd=repo,
        text=True,
        capture_output=True,
        check=True,
        env={**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null"},
    )
    return completed.stdout.strip()


def _checkout(repo: Path, repository: str) -> str:
    repo.mkdir()
    _run(repo, "init", "-q")
    _run(repo, "config", "user.name", "qa")
    _run(repo, "config", "user.email", "qa@localhost.invalid")
    _run(repo, "remote", "add", "origin", repository)
    (repo / "payload.txt").write_text("approved tree\n", encoding="utf-8")
    _run(repo, "add", "payload.txt")
    _run(repo, "commit", "-qm", "fixture")
    return _run(repo, "rev-parse", "HEAD")


def test_git_evidence_does_not_execute_caller_path_git_shim(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo"
    commit = _checkout(repo, FORK_URL)
    shim_dir = tmp_path / "shim-bin"
    shim_dir.mkdir()
    sentinel = tmp_path / "path-git-executed"
    shim = shim_dir / "git"
    shim.write_text(
        f"#!/bin/sh\nprintf executed > {sentinel}\nprintf '%040d\\n' 0\n",
        encoding="utf-8",
    )
    shim.chmod(stat.S_IRUSR | stat.S_IWUSR | stat.S_IXUSR)
    monkeypatch.setenv("PATH", str(shim_dir))

    assert _git(repo, ("rev-parse", "--verify", "HEAD^{commit}")) == commit
    assert not sentinel.exists(), "caller PATH Git shim executed during updater evidence collection"


def test_git_evidence_does_not_execute_repo_local_fsmonitor(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _checkout(repo, FORK_URL)
    sentinel = tmp_path / "fsmonitor-executed"
    hook = tmp_path / "fsmonitor-hook.sh"
    hook.write_text(f"#!/bin/sh\nprintf executed > {sentinel}\nexit 0\n", encoding="utf-8")
    hook.chmod(stat.S_IRUSR | stat.S_IWUSR | stat.S_IXUSR)
    _run(repo, "config", "core.fsmonitor", str(hook))

    assert _git(repo, ("status", "--porcelain=v1", "--untracked-files=all")) == ""
    assert not sentinel.exists(), "repo-local core.fsmonitor executed during updater evidence collection"


def test_repo_local_clean_filter_is_never_executed(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _run(repo, "init", "-q")
    _run(repo, "config", "user.name", "qa")
    _run(repo, "config", "user.email", "qa@localhost.invalid")
    (repo / ".gitattributes").write_text("payload.txt filter=evil\n", encoding="utf-8")
    (repo / "payload.txt").write_text("approved tree\n", encoding="utf-8")
    _run(repo, "add", ".gitattributes", "payload.txt")
    _run(repo, "commit", "-qm", "fixture")
    sentinel = tmp_path / "filter-executed"
    hook = tmp_path / "filter.sh"
    hook.write_text(f"#!/bin/sh\nprintf executed > {sentinel}\ncat\n", encoding="utf-8")
    hook.chmod(stat.S_IRUSR | stat.S_IWUSR | stat.S_IXUSR)
    _run(repo, "config", "filter.evil.clean", str(hook))

    assert _git(repo, ("status", "--porcelain=v1", "--untracked-files=all")) == ""
    assert not sentinel.exists(), "repo-local clean filter executed during updater evidence collection"



def test_multiple_local_origins_are_rejected_even_when_last_is_approved(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    commit = _checkout(repo, FORK_URL)
    _run(repo, "remote", "remove", "origin")
    _run(repo, "config", "--add", "remote.origin.url", "https://evil.invalid/forged.git")
    _run(repo, "config", "--add", "remote.origin.url", FORK_URL)
    updater = ForkAwareUpdater({
        "schema_version": 1,
        "stable_fork": {"repository": FORK_URL, "approved_commits": [commit]},
        "official_webui": {"repository": WEBUI_URL},
    })

    with pytest.raises(UpdaterError, match="exactly one local origin"):
        updater._checkout_evidence(str(repo), commit, FORK_URL, "core")


def test_included_repository_config_cannot_supply_approved_origin(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    commit = _checkout(repo, FORK_URL)
    _run(repo, "remote", "remove", "origin")
    included = tmp_path / "included.config"
    included.write_text(f'[remote "origin"]\n\turl = {FORK_URL}\n', encoding="utf-8")
    _run(repo, "config", "include.path", str(included))
    updater = ForkAwareUpdater({
        "schema_version": 1,
        "stable_fork": {"repository": FORK_URL, "approved_commits": [commit]},
        "official_webui": {"repository": WEBUI_URL},
    })

    with pytest.raises(UpdaterError, match="Git evidence failed"):
        updater._checkout_evidence(str(repo), commit, FORK_URL, "core")



def test_replace_ref_cannot_rewrite_commit_or_tree_evidence(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    approved = _checkout(repo, FORK_URL)
    approved_tree = _run(repo, "rev-parse", f"{approved}^{{tree}}")
    (repo / "payload.txt").write_text("replacement tree\n", encoding="utf-8")
    _run(repo, "commit", "-qam", "replacement")
    replacement = _run(repo, "rev-parse", "HEAD")
    _run(repo, "checkout", "-q", "--detach", approved)
    _run(repo, "replace", approved, replacement)
    updater = ForkAwareUpdater({
        "schema_version": 1,
        "stable_fork": {"repository": FORK_URL, "approved_commits": [approved]},
        "official_webui": {"repository": WEBUI_URL},
    })

    evidence = updater._checkout_evidence(str(repo), approved, FORK_URL, "core")

    assert evidence["commit"] == approved
    assert evidence["tree"] == approved_tree



def test_global_fsmonitor_configuration_is_ignored(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = tmp_path / "repo"
    _checkout(repo, FORK_URL)
    sentinel = tmp_path / "global-fsmonitor-executed"
    hook = tmp_path / "global-fsmonitor.sh"
    hook.write_text(f"#!/bin/sh\nprintf executed > {sentinel}\nexit 0\n", encoding="utf-8")
    hook.chmod(stat.S_IRUSR | stat.S_IWUSR | stat.S_IXUSR)
    global_config = tmp_path / "global.config"
    global_config.write_text(f"[core]\n\tfsmonitor = {hook}\n", encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(global_config))

    assert _git(repo, ("status", "--porcelain=v1", "--untracked-files=all")) == ""
    assert not sentinel.exists()



def test_repo_local_fsmonitor_cannot_hide_dirty_content_from_commit_binding(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    commit = _checkout(repo, FORK_URL)
    hook = tmp_path / "fsmonitor-hook.sh"
    hook.write_text("#!/bin/sh\nprintf 'builtin:fake-clock\\0'\n", encoding="utf-8")
    hook.chmod(stat.S_IRUSR | stat.S_IWUSR | stat.S_IXUSR)
    _run(repo, "config", "core.fsmonitor", str(hook))
    _run(repo, "status", "--porcelain=v1")
    (repo / "payload.txt").write_text("tampered but hidden\n", encoding="utf-8")

    updater = ForkAwareUpdater({
        "schema_version": 1,
        "stable_fork": {"repository": FORK_URL, "approved_commits": [commit]},
        "official_webui": {"repository": WEBUI_URL},
    })
    with pytest.raises(UpdaterError, match="clean"):
        updater._checkout_evidence(str(repo), commit, FORK_URL, "core")
