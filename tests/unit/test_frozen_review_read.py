from __future__ import annotations

import subprocess
from contextlib import contextmanager

import pytest

from llm_loop.core.message import ToolCall, ToolResultStatus
from llm_loop.core.run_context import (
    current_frozen_review,
    current_session_id,
    current_task_execution,
)
from llm_loop.tools.builtin.read_file import ReadFileTool
from llm_loop.tools.builtin.search_files import SearchFilesTool
from llm_loop.tools.frozen_review_read import FrozenReadError, FrozenReviewRead
from llm_loop.tools.registry import ToolRegistry


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()


@pytest.fixture
def frozen(tmp_path):
    root = tmp_path.resolve() / "candidate"
    root.mkdir()
    git(root, "init", "-q")
    (root / "src").mkdir()
    (root / "src/code.py").write_text("def original():\n    return 1\n")
    (root / ".env").write_text("PRIVATE=not-for-review\n")
    (root / "outside").symlink_to(tmp_path / "external.txt")
    (tmp_path / "external.txt").write_text("external private")
    git(root, "add", "-f", "src/code.py", ".env", "outside")
    git(root, "-c", "user.name=test", "-c", "user.email=test@example.invalid",
        "commit", "-qm", "candidate")
    scope = FrozenReviewRead(root, git(root, "rev-parse", "HEAD"), "parent")
    (root / "src/code.py").write_text("live uncommitted edit")
    (root / "untracked.txt").write_text("not committed")
    return scope


def read(**args):
    registry = ToolRegistry()
    registry.register(ReadFileTool())
    return registry.execute(ToolCall("read", "read_file", args))


def search(**args):
    registry = ToolRegistry()
    registry.register(SearchFilesTool())
    return registry.execute(ToolCall("search", "search_files", args))


@contextmanager
def bound(scope, sid="child"):
    a = current_frozen_review.set(scope)
    b = current_session_id.set(sid)
    c = current_task_execution.set(object())  # inherited parent identity, not usable
    try:
        yield
    finally:
        current_task_execution.reset(c)
        current_session_id.reset(b)
        current_frozen_review.reset(a)


def test_frozen_read_ignores_live_changes_and_parent_task_context(frozen):
    with bound(frozen):
        result = read(path="src/code.py")
        assert result.status == ToolResultStatus.SUCCESS, result.content
        assert "def original" in result.content
        assert "live uncommitted" not in result.content
        result = search(pattern="*.py", content="original")
        assert result.status == ToolResultStatus.SUCCESS, result.content
        assert "src/code.py" in result.content


@pytest.mark.parametrize("path", [".env", "outside", "untracked.txt", "../external.txt", "/etc/passwd", ".git/config"])
def test_frozen_read_denies_non_candidate_or_sensitive_paths(frozen, path):
    with bound(frozen):
        assert read(path=path).status == ToolResultStatus.UNAUTHORIZED


def test_frozen_review_no_write_baseline_or_parent_access(frozen):
    with bound(frozen):
        assert read(path="src/code.py", snapshot=True).status == ToolResultStatus.UNAUTHORIZED
        result = search(pattern="*")
        assert result.status == ToolResultStatus.SUCCESS
        assert ".env" not in result.content and "outside" not in result.content
    with bound(frozen, "parent"):
        assert read(path="src/code.py").status == ToolResultStatus.UNAUTHORIZED


def test_registry_denies_other_tools_even_if_model_forges_call(frozen):
    registry = ToolRegistry()
    with bound(frozen):
        result = registry.execute(ToolCall("forged", "execute_command", {"command": "echo denied"}))
        assert result.status == ToolResultStatus.UNAUTHORIZED
        assert "frozen_review_read_only" in result.content


def test_registry_read_dispatch_uses_frozen_scope(frozen):
    registry = ToolRegistry()
    registry.register(ReadFileTool())
    with bound(frozen):
        result = registry.execute(ToolCall("read", "read_file", {"path": "src/code.py"}))
        assert result.status == ToolResultStatus.SUCCESS, result.content
        assert "def original" in result.content


def test_frozen_search_root_path_is_normalized(frozen):
    with bound(frozen):
        for path in (".", "./"):
            result = search(path=path)
            assert result.status == ToolResultStatus.SUCCESS, result.content
            assert result.content == f"Frozen commit {frozen.head}: .: directory"


def test_frozen_search_root_enumeration_via_pattern_still_works(frozen):
    with bound(frozen):
        result = search(root=".", pattern="*")
        assert result.status == ToolResultStatus.SUCCESS, result.content
        assert "src/code.py" in result.content
        assert ".env" not in result.content and "outside" not in result.content


@pytest.mark.parametrize("args", [
    {"path": 0},
    {"path": None},
    {"path": []},
    {"root": 0},
    {"root": None},
    {"root": []},
    {"pattern": 1},
    {"content": 1},
])
def test_frozen_search_rejects_non_string_arguments_without_widening_scope(frozen, args):
    with bound(frozen):
        result = search(**args)
        assert result.status == ToolResultStatus.UNAUTHORIZED, args
        assert "invalid_frozen_path_argument" in result.content
        assert "src/code.py" not in result.content


@pytest.mark.parametrize("args", [
    {"pattern": "*.py", "max_results": "abc"},
    {"pattern": "*.py", "max_results": 1.5},
    {"pattern": "*.py", "max_results": True},
    {"pattern": "*.py", "max_results": None},
])
def test_frozen_search_rejects_non_integer_paging(frozen, args):
    with bound(frozen):
        result = search(**args)
        assert result.status == ToolResultStatus.UNAUTHORIZED, args
        assert "invalid_frozen_paging_argument" in result.content


@pytest.mark.parametrize("args", [
    {"path": "src/code.py", "offset": "abc"},
    {"path": "src/code.py", "offset": None},
    {"path": "src/code.py", "limit": 1.5},
    {"path": "src/code.py", "limit": True},
    {"path": "src/code.py", "limit": None},
])
def test_frozen_read_rejects_non_integer_paging(frozen, args):
    with bound(frozen):
        result = read(**args)
        assert result.status == ToolResultStatus.UNAUTHORIZED, args
        assert "invalid_frozen_paging_argument" in result.content


def test_root_enumeration_lists_safe_top_level_only(frozen):
    # Root enumeration (path == "" or ".") lists exactly one tree level with
    # the same sensitive/sealed filtering as file reads -- never a recursive
    # full-tree dump, never symlink or sensitive entries.
    # V13 root listing supersedes the legacy read(path=".") denial on purpose.
    with bound(frozen):
        for path in ("", "."):
            result = read(path=path)
            assert result.status == ToolResultStatus.SUCCESS, result.content
            assert "tree root" in result.content
            assert "src/" in result.content  # directory marker, one level only
            assert "code.py" not in result.content  # no recursion into src/
            assert ".env" not in result.content  # sensitive name stays filtered
            assert "outside" not in result.content  # symlink blob stays hidden
        result = read(path="src/code.py")
        assert result.status == ToolResultStatus.SUCCESS, result.content
        assert "def original" in result.content


def test_frozen_security_denials_are_unchanged(frozen):
    # "." is now the legitimate single-level root listing (V13 semantics);
    # every other non-candidate/sensitive/escape path stays denied.
    with bound(frozen):
        for path in (".env", "outside", "untracked.txt", "../external.txt",
                     "/etc/passwd", ".git/config"):
            assert read(path=path).status == ToolResultStatus.UNAUTHORIZED, path
        assert read(path="src/code.py", snapshot=True).status == ToolResultStatus.UNAUTHORIZED
    with bound(frozen, "parent"):
        assert read(path="src/code.py").status == ToolResultStatus.UNAUTHORIZED


def test_frozen_lines_returns_candidate_bytes_not_live_worktree(frozen):
    # Host 侧逐字节校验引用走这条路径：只认冻结 commit 的 blob，live worktree
    # 的未提交改写、未跟踪文件、符号链接与敏感路径一律不可用。
    assert frozen.frozen_lines("src/code.py") == ["def original():", "    return 1"]
    for path in ("untracked.txt", "outside", ".env", "../external.txt", "/etc/passwd"):
        with pytest.raises(FrozenReadError):
            frozen.frozen_lines(path)
