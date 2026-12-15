"""Real-entry regression: ToolRegistry dispatch of the bounded review-recovery surface."""

from __future__ import annotations

import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from llm_loop.core.message import ToolCall, ToolResultStatus
from llm_loop.core.run_context import current_session_id, current_task_execution
from llm_loop.core.task_capabilities import CapabilityResource, TaskLeaseClaims
from llm_loop.introspection.goal import GoalStore
from llm_loop.introspection.lane import LaneStore
from llm_loop.introspection.task_store import TaskStore
from llm_loop.tools.registry import ToolRegistry
from llm_loop.tools.review_continuation import ReviewContinuationExecution
from llm_loop.tools.task_runtime import resolve_task_execution_for_run


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=True
    )
    return proc.stdout.strip()


@pytest.fixture
def closing_lane(tmp_path, monkeypatch):
    import llm_loop.tools.task_runtime as runtime

    a, b, host, data = (tmp_path / name for name in ("project-a", "project-b", "host", "data"))
    for path in (a, b, host, data):
        path.mkdir(exist_ok=True)
    a, b, host, data = (p.resolve() for p in (a, b, host, data))
    (host / "trust.json").write_text("test-only fake trust")
    (host / "bindings").mkdir()
    _git(a, "init", "-q")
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
    row = lanes.update(claims.lane_id, expected_version=row["version"], status="verifying")
    ctx = resolve_task_execution_for_run(
        session_id="owner-1", workspace_root=str(a), data_dir=str(data), authority_root=host
    )
    assert isinstance(ctx, ReviewContinuationExecution)
    return ctx, lanes, row, str(a)


class _Admission:
    """Host review authority stand-in exposing only the pinned-probe selector."""

    def __init__(self, result=None) -> None:
        self.result = result
        self.calls: list[dict] = []

    def preflight_args(self, arguments: dict):
        self.calls.append(dict(arguments))
        return self.result


def _run(closing_lane, name: str, args: dict, *, obligations=None, admission=None):
    ctx, _lanes, _row, _worktree = closing_lane
    registry = ToolRegistry()
    if admission is not None:
        registry.set_review_admission(admission)
    if obligations is not None:
        registry.add_async_obligation_hook(obligations)
    sid = current_session_id.set("owner-1")
    token = current_task_execution.set(ctx)
    try:
        return registry.execute(ToolCall(f"call-{name}", name, args))
    finally:
        current_task_execution.reset(token)
        current_session_id.reset(sid)


def _denied(result) -> bool:
    return result.status is ToolResultStatus.UNAUTHORIZED


def test_registry_allows_readonly_r9_status(closing_lane) -> None:
    result = _run(closing_lane, "review_admission", {"action": "status", "child_id": "child-1"})
    assert not _denied(result), result.content


def test_registry_still_denies_shell_and_writes(closing_lane) -> None:
    for name, args in (
        ("execute_command", {"command": "echo denied"}),
        ("edit_file", {"path": "source.txt"}),
        ("task_git_commit", {"paths": ["source.txt"], "message": "x"}),
    ):
        result = _run(closing_lane, name, args)
        assert _denied(result), f"{name} must stay denied: {result.content}"
        assert "task_review_only" in result.content


def test_registry_allows_only_pinned_official_r9_start(closing_lane) -> None:
    _ctx, _lanes, _row, worktree = closing_lane
    admission = _Admission(result={"argv": ["node", "probe", "--cwd"], "workdir": worktree})
    allowed = _run(
        closing_lane,
        "review_admission",
        {
            "action": "start",
            "kind": "full_test",
            "workdir": worktree,
            "command": "bash scripts/ci_gate.sh",
        },
        admission=admission,
    )
    assert not _denied(allowed), allowed.content
    assert admission.calls, "pinned R9 probe must be resolved through the Host authority"

    denied = _run(
        closing_lane,
        "review_admission",
        {"action": "start", "kind": "full_test", "workdir": worktree, "command": "rm -rf /"},
        admission=admission,
    )
    assert _denied(denied)
    assert "task_recovery_scope_denied" in denied.content


def test_registry_r9_start_without_host_authority_is_fail_closed(closing_lane) -> None:
    _ctx, _lanes, _row, worktree = closing_lane
    denied = _run(
        closing_lane,
        "review_admission",
        {
            "action": "start",
            "kind": "full_test",
            "workdir": worktree,
            "command": "bash scripts/ci_gate.sh",
        },
    )
    assert _denied(denied)
    assert "task_recovery_r9_unavailable" in denied.content


def test_registry_rework_requires_no_unsettled_obligations(closing_lane) -> None:
    _ctx, _lanes, row, _worktree = closing_lane
    args = {"lane_id": row["lane_id"], "expected_version": row["version"], "status": "active"}

    settled = _run(
        closing_lane, "lane_update", args,
        obligations=lambda session_id, *, run_generation="": [],
    )
    assert not _denied(settled), settled.content

    unsettled = _run(
        closing_lane, "lane_update", args,
        obligations=lambda session_id, *, run_generation="": [{"kind": "review_child"}],
    )
    assert _denied(unsettled)
    assert "task_recovery_unsettled_obligations" in unsettled.content


def test_registry_terminal_reclaim_rejects_merged_claim(closing_lane) -> None:
    _ctx, _lanes, row, _worktree = closing_lane
    denied = _run(
        closing_lane,
        "lane_close",
        {
            "lane_id": row["lane_id"],
            "expected_version": row["version"],
            "status": "merged",
            "reason": "not a real merge",
        },
        obligations=lambda session_id, *, run_generation="": [],
    )
    assert _denied(denied)
    assert "task_recovery_scope_denied" in denied.content


def test_registry_recovery_denied_after_lane_cas_drift(closing_lane) -> None:
    ctx, lanes, row, _worktree = closing_lane
    # A candidate move is never adopted by a closing Run: real drift stays denied.
    lanes.update(row["lane_id"], expected_version=row["version"], head_sha="f" * 40)
    result = _run(closing_lane, "review_admission", {"action": "status", "child_id": "child-1"})
    assert _denied(result)
    assert "task_lane_cas_conflict" in result.content


def test_registry_own_rework_keeps_readonly_r9_and_help(closing_lane) -> None:
    _ctx, lanes, row, worktree = closing_lane
    reworked = lanes.update(row["lane_id"], expected_version=row["version"], status="active")
    allowed = _run(closing_lane, "review_admission", {"action": "status", "child_id": "child-1"})
    assert not _denied(allowed), allowed.content
    helped = _run(
        closing_lane, "help_request",
        {"topic": "rework handoff", "body": "needs a dev run", "lane_id": row["lane_id"]},
    )
    assert not _denied(helped), helped.content
    for name, args, code in (
        ("review_admission", {"action": "start", "kind": "full_test", "workdir": worktree,
                              "command": "bash scripts/ci_gate.sh"},
         "task_recovery_scope_denied"),
        ("lane_close", {"lane_id": row["lane_id"], "expected_version": reworked["version"],
                        "status": "abandoned", "reason": "rework"},
         "task_recovery_scope_denied"),
        ("execute_command", {"command": "echo denied"}, "task_review_only"),
        ("edit_file", {"path": "source.txt"}, "task_review_only"),
        ("task_git_commit", {"paths": ["source.txt"], "message": "x"}, "task_review_only"),
    ):
        result = _run(
            closing_lane, name, args,
            obligations=lambda session_id, *, run_generation="": [],
        )
        assert _denied(result), f"{name} must stay denied: {result.content}"
        assert code in result.content


def test_registry_allows_readonly_progress_observation(closing_lane) -> None:
    for name, args in (
        ("lane_queue_status", {}),
        ("coordination_status", {}),
        ("help_inbox", {}),
        ("get_goal", {}),
    ):
        result = _run(closing_lane, name, args)
        assert not _denied(result), f"{name} must be observable: {result.content}"


def test_registry_help_request_requires_this_lane(closing_lane) -> None:
    _ctx, _lanes, row, _worktree = closing_lane
    allowed = _run(
        closing_lane,
        "help_request",
        {"topic": "host merge handoff", "body": "stuck in merging", "lane_id": row["lane_id"]},
    )
    assert not _denied(allowed), allowed.content
    denied = _run(
        closing_lane,
        "help_request",
        {"topic": "t", "body": "b", "lane_id": "lane-other"},
    )
    assert _denied(denied)
    assert "task_recovery_scope_denied" in denied.content


def test_registry_effectful_tools_stay_denied(closing_lane) -> None:
    for name, args in (
        ("lane_open", {"branch": "fix/x", "worktree": "/tmp/wt", "goal_id": "g"}),
        ("service_control", {"action": "restart"}),
        ("spawn_subagent", {"task": "x"}),
        ("task_git_commit", {"paths": ["source.txt"], "message": "x"}),
    ):
        result = _run(closing_lane, name, args)
        assert _denied(result), f"{name} must stay denied: {result.content}"


def test_run_binding_refused_when_lease_invalid(closing_lane, tmp_path, monkeypatch) -> None:
    """撤销/过期的租约在激活期即被真实权威拒绝：Run 拿不到执行上下文，恢复面不可达。"""
    import llm_loop.tools.task_runtime as runtime
    from llm_loop.tools.task_authority import TaskAuthorityError
    from llm_loop.tools.task_runtime import TaskRuntimeActivationError

    _ctx, _lanes, _row, worktree = closing_lane
    data = (tmp_path / "data").resolve()
    host = (tmp_path / "host").resolve()

    def _refusing(reason_code: str):
        class _Refusing:
            def __init__(self, root) -> None:
                self.root = root

            def discover_for_session(self, session_id):
                raise TaskAuthorityError(reason_code)

        return _Refusing

    for reason in ("authority_lease_revoked", "authority_lease_expired_or_not_yet_valid"):
        monkeypatch.setattr(runtime, "RootOwnedTaskAuthority", _refusing(reason))
        with pytest.raises(TaskRuntimeActivationError) as exc:
            resolve_task_execution_for_run(
                session_id="owner-1",
                workspace_root=worktree,
                data_dir=str(data),
                authority_root=host,
            )
        assert reason in str(exc.value)


def test_recovery_surface_denied_when_authority_refuses_mid_run(closing_lane) -> None:
    """运行中租约失效：恢复面必须原样传播权威拒绝，不得转成 recovery 授权。"""
    from llm_loop.tools.task_authority import TaskAuthorityError

    ctx, _lanes, row, _worktree = closing_lane

    class _Refusing:
        def discover_for_session(self, session_id):
            raise TaskAuthorityError("authority_lease_revoked")

        def verify(self, lease_id, request):
            raise TaskAuthorityError("authority_lease_revoked")

    object.__setattr__(ctx, "authority", _Refusing())
    for name, args in (
        ("review_admission", {"action": "status", "child_id": "child-1"}),
        (
            "lane_update",
            {"lane_id": row["lane_id"], "expected_version": row["version"], "status": "active"},
        ),
    ):
        result = _run(
            closing_lane,
            name,
            args,
            obligations=lambda session_id, *, run_generation="": [],
        )
        assert _denied(result), f"{name} must stay denied: {result.content}"
        assert "authority_lease_revoked" in result.content
        assert "task_review_only" not in result.content
