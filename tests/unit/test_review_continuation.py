"""Trusted Host Task activation: session binding, Lane/Git CAS and Run ContextVar."""

from __future__ import annotations

import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from llm_loop.core.message import ToolResultStatus
from llm_loop.core.run_context import (
    current_session_id,
    current_task_execution,
)
from llm_loop.core.task_capabilities import CapabilityResource, TaskLeaseClaims
from llm_loop.introspection.goal import GoalStore
from llm_loop.introspection.lane import LaneStore
from llm_loop.introspection.task_store import TaskStore
from llm_loop.tools.review_continuation import ReviewContinuationExecution
from llm_loop.tools.task_execution import TaskExecutionError
from llm_loop.tools.task_runtime import (
    resolve_task_execution_for_run,
)


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


@pytest.fixture
def active_binding(tmp_path, monkeypatch):
    import llm_loop.tools.task_runtime as runtime

    a, b, host, data = (tmp_path / name for name in ("project-a", "project-b", "host", "data"))
    for path in (a, b, host, data):
        path.mkdir(exist_ok=True)
    a, b, host, data = (p.resolve() for p in (a, b, host, data))
    (host / "trust.json").write_text("test-only fake trust")
    (host / "bindings").mkdir()
    _git(a, "init", "-q")
    # The Lane is registered with branch="task"; modern managed_git hard-checks
    # refs/heads/<branch> == HEAD before any write, so the fixture repo must
    # actually sit on that branch (CI default branch differs across runners).
    _git(a, "checkout", "-q", "-b", "task")
    (a / "source.txt").write_text("version one")
    _git(a, "add", "source.txt")
    _git(
        a,
        "-c",
        "user.name=test",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "-q",
        "-m",
        "initial",
    )
    head = _git(a, "rev-parse", "HEAD")
    audit = data / "audit"
    audit.mkdir()
    goal = GoalStore(audit).create("Task capability test", session_id="owner-1")
    tasks = TaskStore(audit)
    task = tasks.create(goal.id, "Test Task", acceptance=["bounded edit"])
    tasks.update(goal.id, task.task_id, status="in_progress")
    lanes = LaneStore(audit, lock_strict=True, enforce_cross_goal=True, repo_root=tmp_path)
    lane = lanes.create(
        branch="task",
        worktree=str(a),
        base_main_sha=head,
        goal_id=goal.id,
        owner_session_id="owner-1",
        paths=["source.txt"],
    )
    row = lanes.update(lane.lane_id, expected_version=1, status="active", head_sha=head)
    claims = TaskLeaseClaims(
        "lease-12345678",
        goal.id,
        task.task_id,
        "owner-1",
        "agent-1",
        lane.lane_id,
        1,
        datetime.now(UTC) + timedelta(hours=1),
        (
            CapabilityResource("project", str(a), frozenset({"read", "write", "git_commit"})),
            CapabilityResource("project", str(b), frozenset({"read", "write"})),
            CapabilityResource("app", "com.microsoft.VSCode", frozenset({"edit"})),
        ),
    )

    class Authority:
        def __init__(self, root):
            self.root = root

        def discover_for_session(self, session_id):
            return claims

        def verify(self, lease_id, request):
            assert lease_id == claims.lease_id
            return claims

    monkeypatch.setattr(runtime, "RootOwnedTaskAuthority", Authority)
    return a, b, host, data, lanes, claims, row


@pytest.mark.parametrize("status", ["verifying", "merging"])
def test_closing_lane_resumes_review_only_and_never_development(active_binding, status):
    from llm_loop.core.message import ToolCall
    from llm_loop.tools.registry import ToolRegistry

    a, b, host, data, lanes, claims, row = active_binding
    row = lanes.update(claims.lane_id, expected_version=row["version"], status="verifying")
    if status == "merging":
        row = lanes.update(claims.lane_id, expected_version=row["version"], status="merging")
    ctx = resolve_task_execution_for_run(
        session_id="owner-1", workspace_root=str(a), data_dir=str(data), authority_root=host,
    )
    assert isinstance(ctx, ReviewContinuationExecution)
    sid = current_session_id.set("owner-1")
    token = current_task_execution.set(ctx)
    try:
        ctx.authorize_review_tool("subagent_result", {"child_id": "existing"})
        ctx.authorize_review_tool("verify_receipt_request", {"lane_id": claims.lane_id})
        with pytest.raises(TaskExecutionError, match="task_review_only"):
            ctx.authorize_review_tool("verify_receipt_request", {"lane_id": "another"})
        with pytest.raises(TaskExecutionError, match="task_lane_cas_conflict"):
            ctx.authorize_file(str(b / "new.txt"), "write")
        result = ToolRegistry().execute(ToolCall("denied", "execute_command", {"command": "echo denied"}))
        assert result.status == ToolResultStatus.UNAUTHORIZED
        assert "task_review_only" in result.content
        with pytest.raises(TaskExecutionError, match="task_review_only"):
            ctx.authorize_review_tool("lane_update", {"lane_id": claims.lane_id, "status": "active"})
    finally:
        current_task_execution.reset(token)
        current_session_id.reset(sid)


def test_closing_review_continuation_rechecks_revocation_and_lane_cas(active_binding, monkeypatch):
    from llm_loop.tools.task_authority import TaskAuthorityError

    a, _, host, data, lanes, claims, row = active_binding
    row = lanes.update(claims.lane_id, expected_version=row["version"], status="verifying")
    ctx = resolve_task_execution_for_run(
        session_id="owner-1", workspace_root=str(a), data_dir=str(data), authority_root=host,
    )
    assert isinstance(ctx, ReviewContinuationExecution)
    sid = current_session_id.set("owner-1")
    token = current_task_execution.set(ctx)
    try:
        with monkeypatch.context() as m:
            def revoked(*_args):
                raise TaskAuthorityError("authority_no_active_lease")
            m.setattr(ctx.authority, "discover_for_session", revoked)
            with pytest.raises(TaskExecutionError, match="authority_no_active_lease"):
                ctx.authorize_review_tool("subagent_result", {})
        lanes.update(claims.lane_id, expected_version=row["version"], status="active")
        with pytest.raises(TaskExecutionError, match="task_lane_cas_conflict"):
            ctx.authorize_review_tool("subagent_result", {})
    finally:
        current_task_execution.reset(token)
        current_session_id.reset(sid)
