"""Host-side managed Git adapter for linked worktrees (DESIGN-20261119 FR-16)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from llm_loop.core.message import ToolResultStatus
from llm_loop.core.run_context import (
    current_task_execution,
    current_workspace_root,
    current_write_scope,
)
from llm_loop.core.write_scope import WriteScope
from llm_loop.tools.builtin.managed_git_tool import ManagedGitTool
from llm_loop.tools.managed_git import LinkedWorktreeGitAdapter, ManagedGitError


def _git(path: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(path), *args], capture_output=True, text=True, check=True
    )
    return proc.stdout.strip()


@pytest.fixture
def wt_env(tmp_path):
    base = Path(os.path.realpath(tmp_path))
    repo = base / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.name", "Test User")
    _git(repo, "config", "user.email", "test@example.invalid")
    (repo / "hello.txt").write_text("hello\n")
    _git(repo, "add", "--", "hello.txt")
    _git(repo, "commit", "-q", "-m", "initial")
    linked = base / "linked"
    _git(repo, "worktree", "add", "-q", "-b", "task", str(linked))
    remote = base / "remote.git"
    _git(base, "init", "-q", "--bare", str(remote))
    _git(repo, "remote", "add", "origin", str(remote))
    _git(repo, "push", "-q", "origin", "main")
    (linked / "other.txt").write_text("other\n")
    token = current_workspace_root.set(str(base))
    try:
        yield base, repo, linked, remote
    finally:
        current_workspace_root.reset(token)


def _advance_main(repo: Path) -> str:
    (repo / "upstream.txt").write_text("up\n")
    _git(repo, "add", "--", "upstream.txt")
    _git(repo, "commit", "-q", "-m", "upstream commit")
    return _git(repo, "rev-parse", "HEAD")


def test_fetch_updates_remote_tracking_ref_in_linked_worktree(wt_env):
    _base, repo, linked, _remote = wt_env
    assert (linked / ".git").is_file()
    gitdir = Path(_git(linked, "rev-parse", "--absolute-git-dir"))
    assert gitdir != linked / ".git"
    adapter = LinkedWorktreeGitAdapter()
    head = _git(linked, "rev-parse", "HEAD")
    receipt = adapter.fetch(str(linked), "origin")
    upstream = _advance_main(repo)
    _git(repo, "push", "-q", "origin", "main")
    receipt = adapter.fetch(str(linked), "origin")
    assert receipt["operation"] == "fetch"
    assert receipt["remote"] == "origin"
    assert receipt["head"] == head
    assert receipt["gitdir"] == str(gitdir)
    assert _git(linked, "rev-parse", "refs/remotes/origin/main") == upstream
    assert (gitdir / "FETCH_HEAD").is_file()


def test_fetch_unknown_or_option_like_remote_rejected(wt_env):
    _base, _repo, linked, _remote = wt_env
    adapter = LinkedWorktreeGitAdapter()
    with pytest.raises(ManagedGitError, match="git_remote_invalid"):
        adapter.fetch(str(linked), "--upload-pack=evil")
    with pytest.raises(ManagedGitError, match="git_remote_unknown"):
        adapter.fetch(str(linked), "nope")


def test_merge_ff_only_moves_linked_branch_head(wt_env):
    _base, repo, linked, _remote = wt_env
    adapter = LinkedWorktreeGitAdapter()
    old = _git(linked, "rev-parse", "HEAD")
    upstream = _advance_main(repo)
    receipt = adapter.merge(str(linked), "main")
    assert receipt["old_head"] == old
    assert receipt["new_head"] == upstream
    assert receipt["ff_only"] is True
    assert receipt["already_up_to_date"] is False
    again = adapter.merge(str(linked), "main")
    assert again["already_up_to_date"] is True


def test_merge_no_ff_creates_two_parent_commit(wt_env):
    _base, repo, linked, _remote = wt_env
    adapter = LinkedWorktreeGitAdapter()
    old = _git(linked, "rev-parse", "HEAD")
    upstream = _advance_main(repo)
    receipt = adapter.merge(str(linked), "main", ff_only=False, message="merge main into task")
    new = receipt["new_head"]
    assert new != old and new != upstream
    parents = _git(linked, "rev-list", "--parents", "-n", "1", "HEAD").split()
    assert parents == [new, old, upstream]


def test_merge_invalid_target_and_message_rejected(wt_env):
    _base, _repo, linked, _remote = wt_env
    adapter = LinkedWorktreeGitAdapter()
    head = _git(linked, "rev-parse", "HEAD")
    with pytest.raises(ManagedGitError, match="git_merge_target_invalid"):
        adapter.merge(str(linked), "--ff-only")
    with pytest.raises(ManagedGitError, match="git_merge_target_unknown"):
        adapter.merge(str(linked), "does-not-exist")
    with pytest.raises(ManagedGitError, match="git_message_invalid"):
        adapter.merge(str(linked), "main", ff_only=False)
    with pytest.raises(ManagedGitError, match="git_merge_message_unexpected"):
        adapter.merge(str(linked), "main", message="unexpected")
    assert _git(linked, "rev-parse", "HEAD") == head


def test_commit_paths_commits_only_listed_files(wt_env):
    _base, _repo, linked, _remote = wt_env
    (linked / "hello.txt").write_text("changed\n")
    adapter = LinkedWorktreeGitAdapter()
    old = _git(linked, "rev-parse", "HEAD")
    receipt = adapter.commit(str(linked), ["hello.txt"], "feat: hello")
    assert receipt["old_head"] == old
    assert receipt["paths"] == ["hello.txt"]
    assert _git(linked, "rev-parse", "HEAD") == receipt["new_head"]
    assert _git(linked, "show", "--pretty=format:", "--name-only", "HEAD") == "hello.txt"
    assert "other.txt" in _git(linked, "status", "--porcelain")


def test_commit_no_changes_and_untrusted_paths_rejected(wt_env):
    _base, _repo, linked, _remote = wt_env
    adapter = LinkedWorktreeGitAdapter()
    with pytest.raises(ManagedGitError, match="git_paths_invalid"):
        adapter.commit(str(linked), ["../escape"], "x")
    with pytest.raises(ManagedGitError, match="git_paths_invalid"):
        adapter.commit(str(linked), [".git/config"], "x")
    (linked / "link.txt").symlink_to(linked / "hello.txt")
    with pytest.raises(ManagedGitError, match="git_paths_untrusted"):
        adapter.commit(str(linked), ["link.txt"], "x")
    with pytest.raises(ManagedGitError, match="git_no_changes"):
        adapter.commit(str(linked), ["hello.txt"], "noop")


def test_worktree_outside_workspace_or_scope_denied(wt_env, tmp_path):
    _base, repo, linked, _remote = wt_env
    adapter = LinkedWorktreeGitAdapter()
    other = Path(os.path.realpath(tmp_path / "other"))
    other.mkdir()
    token = current_workspace_root.set(str(other))
    try:
        with pytest.raises(ManagedGitError, match="git_worktree_outside_workspace"):
            adapter.fetch(str(linked), "origin")
    finally:
        current_workspace_root.reset(token)
    scope_token = current_write_scope.set(WriteScope(paths=("repo/**",), declared=True))
    try:
        with pytest.raises(ManagedGitError, match="git_worktree_scope_denied"):
            adapter.fetch(str(linked), "origin")
    finally:
        current_write_scope.reset(scope_token)


def test_protected_root_overlap_denied(wt_env):
    _base, repo, linked, _remote = wt_env
    adapter = LinkedWorktreeGitAdapter(protected_roots=(str(repo),))
    with pytest.raises(ManagedGitError, match="git_protected_path_denied"):
        adapter.fetch(str(linked), "origin")


def test_tool_executes_fetch_and_rejects_bad_arguments(wt_env):
    _base, _repo, linked, _remote = wt_env
    tool = ManagedGitTool()
    ok = tool.execute(operation="fetch", worktree=str(linked), remote="origin")
    assert ok.status == ToolResultStatus.SUCCESS
    assert ok.content.startswith("[managed_git] ")
    bad = tool.execute(operation="fetch", worktree=str(linked), remote="origin", argv=["x"])
    assert bad.status == ToolResultStatus.FAILURE
    assert bad.error_type == "managed_git_arguments_invalid"
    assert tool.execute(operation="push").error_type == "managed_git_operation_invalid"
    assert tool.execute(operation="merge", worktree=str(linked), target="main", ff_only="yes").error_type == "managed_git_arguments_invalid"


def test_tool_denies_commit_and_merge_under_task_lease(wt_env):
    _base, _repo, linked, _remote = wt_env
    tool = ManagedGitTool()
    token = current_task_execution.set(object())
    try:
        denied = tool.execute(
            operation="commit", worktree=str(linked), paths=["hello.txt"], message="x"
        )
        assert denied.status == ToolResultStatus.FAILURE
        assert denied.error_type == "git_task_lease_context_denied"
        denied_merge = tool.execute(operation="merge", worktree=str(linked), target="main")
        assert denied_merge.error_type == "git_task_lease_context_denied"
        assert tool.execute(
            operation="fetch", worktree=str(linked), remote="origin"
        ).status == ToolResultStatus.SUCCESS
    finally:
        current_task_execution.reset(token)


@pytest.mark.skipif(sys.platform != "darwin", reason="real Seatbelt requires macOS")
def test_real_sandboxed_shell_fetch_denied_but_adapter_succeeds(wt_env):
    from llm_loop.tools.sandbox import sandbox_exec_argv, sandbox_exec_available

    if not sandbox_exec_available():
        pytest.skip("sandbox-exec not usable on this host")
    _base, repo, linked, _remote = wt_env
    _advance_main(repo)
    _git(repo, "push", "-q", "origin", "main")
    argv = sandbox_exec_argv("git fetch origin", str(linked))
    denied = subprocess.run(
        argv, cwd=str(linked), capture_output=True, text=True, timeout=30
    )
    assert denied.returncode != 0
    assert "Operation not permitted" in denied.stderr
    receipt = LinkedWorktreeGitAdapter().fetch(str(linked), "origin")
    assert receipt["operation"] == "fetch"
    assert _git(linked, "rev-parse", "refs/remotes/origin/main") == _git(repo, "rev-parse", "HEAD")


def test_declared_scope_owns_only_its_tree_and_per_path_commit(wt_env):
    _base, _repo, linked, _remote = wt_env
    adapter = LinkedWorktreeGitAdapter()
    root_token = current_workspace_root.set(str(linked))
    scope_token = current_write_scope.set(WriteScope(paths=("hello.txt",), declared=True))
    try:
        (linked / "hello.txt").write_text("scoped\n")
        with pytest.raises(ManagedGitError, match="git_worktree_scope_denied"):
            adapter.commit(str(linked), ["other.txt"], "x")
        receipt = adapter.commit(str(linked), ["hello.txt"], "scoped change")
        assert receipt["paths"] == ["hello.txt"]
        assert adapter.fetch(str(linked), "origin")["operation"] == "fetch"
        with pytest.raises(ManagedGitError, match="git_worktree_scope_denied"):
            adapter.merge(str(linked), "main")
    finally:
        current_write_scope.reset(scope_token)
        current_workspace_root.reset(root_token)


def test_merge_rejects_filter_introduced_by_target_tree(wt_env):
    _base, repo, linked, _remote = wt_env
    marker = repo / "smudge-ran.txt"
    _git(repo, "config", "filter.evil.smudge", f"sh -c 'echo ran > {marker}'")
    (repo / ".gitattributes").write_text("*.dat filter=evil\n")
    (repo / "data.dat").write_text("payload\n")
    _git(repo, "add", "--", ".gitattributes", "data.dat")
    _git(repo, "commit", "-q", "-m", "incoming filter attributes")
    adapter = LinkedWorktreeGitAdapter()
    head = _git(linked, "rev-parse", "HEAD")
    with pytest.raises(ManagedGitError, match="git_external_filter_denied"):
        adapter.merge(str(linked), "main")
    assert _git(linked, "rev-parse", "HEAD") == head
    assert not marker.exists()


@pytest.mark.skipif(
    sys.platform == "darwin", reason="APFS rejects non-UTF-8 filenames (Errno 92)"
)
def test_commit_accepts_non_utf8_filename(wt_env):
    _base, _repo, linked, _remote = wt_env
    raw_name = b"weird-\xff.txt"
    with open(os.path.join(os.fsencode(str(linked)), raw_name), "wb") as fh:
        fh.write(b"data\n")
    name = os.fsdecode(raw_name)
    adapter = LinkedWorktreeGitAdapter()
    receipt = adapter.commit(str(linked), [name], "non-utf8 path")
    assert receipt["paths"] == [name]
    assert _git(linked, "rev-parse", "HEAD") == receipt["new_head"]
