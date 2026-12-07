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
from llm_loop.tools.frozen_review_read import FrozenReviewRead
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


def test_root_enumeration_lists_safe_top_level_only(frozen):
    # Root enumeration (path == "" or ".") lists exactly one tree level with
    # the same sensitive/sealed filtering as file reads -- never a recursive
    # full-tree dump, never symlink or sensitive entries.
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
