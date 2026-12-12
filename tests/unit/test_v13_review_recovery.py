"""V13 P0: pre-freeze gate + bounded review-recovery surface (real entries, no shadow)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from llm_loop.core.message import ToolResultStatus
from llm_loop.introspection.lane import LaneStore
from llm_loop.introspection.tools_lane import (
    run_lane_merge_request,
    run_lane_open,
    run_lane_update,
)
from llm_loop.tools.task_execution import TaskExecutionError


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True
    )
    return proc.stdout.strip()


@pytest.fixture()
def worktree(tmp_path: Path) -> Path:
    wt = tmp_path / "wt"
    wt.mkdir()
    _git(wt, "init", "-q")
    _git(wt, "config", "user.email", "t@example.com")
    _git(wt, "config", "user.name", "t")
    (wt / "a.txt").write_text("x", encoding="utf-8")
    _git(wt, "add", "a.txt")
    _git(wt, "commit", "-q", "-m", "init")
    return wt


class _Admission:
    def __init__(self, result=None, raises: bool = False) -> None:
        self.result = result
        self.raises = raises
        self.calls: list[dict] = []

    def preflight_args(self, arguments: dict):
        self.calls.append(dict(arguments))
        if self.raises:
            raise ValueError("trusted_r9_preflight_node_unavailable")
        return self.result


class _Host:
    def __init__(self, audit_dir: Path, admission=None) -> None:
        self.audit_dir = str(audit_dir)
        self.ctx = None
        self.lane_repo_root = ""
        if admission is not None:
            self.review_admission = admission


def _pin(worktree: Path, host: _Host) -> tuple[str, int]:
    head = _git(worktree, "rev-parse", "HEAD")
    opened = run_lane_open(
        None,
        host,
        {
            "branch": _git(worktree, "rev-parse", "--abbrev-ref", "HEAD"),
            "worktree": str(worktree),
            "goal_id": "goal-v13",
            "base_main_sha": head,
            "paths": ["src/a.py"],
        },
    )
    assert opened.status is ToolResultStatus.SUCCESS, opened.content
    lane_id = next(
        token.split("=", 1)[1]
        for token in opened.content.split()
        if token.startswith("lane_id=")
    )
    updated = run_lane_update(
        None,
        host,
        {
            "lane_id": lane_id,
            "expected_version": 1,
            "status": "active",
            "head_sha": head,
            "verify_ref": "evidence://v1/abc",
        },
    )
    assert updated.status is ToolResultStatus.SUCCESS, updated.content
    return lane_id, 2


def _events_bytes(audit_dir: Path) -> bytes:
    path = Path(audit_dir) / "lane_events.jsonl"
    return path.read_bytes() if path.exists() else b""


def _assert_untouched(host: _Host, lane_id: str, version: int, before: bytes) -> None:
    row = LaneStore(host.audit_dir).get(lane_id)
    assert row is not None
    assert row["status"] == "active"
    assert row["version"] == version
    assert _events_bytes(Path(host.audit_dir)) == before


def test_dirty_worktree_keeps_active_without_cas_side_effects(tmp_path: Path, worktree: Path) -> None:
    host = _Host(tmp_path / "audit", _Admission(result={"argv": ["node", "probe", "--cwd"]}))
    lane_id, version = _pin(worktree, host)
    before = _events_bytes(Path(host.audit_dir))
    (worktree / "dirty.txt").write_text("uncommitted", encoding="utf-8")

    result = run_lane_merge_request(
        None, host, {"lane_id": lane_id, "expected_version": version}
    )

    assert result.status is ToolResultStatus.FAILURE
    assert "worktree_dirty" in result.content
    _assert_untouched(host, lane_id, version, before)


def test_r9_env_unavailable_keeps_active_without_cas_side_effects(tmp_path: Path, worktree: Path) -> None:
    host = _Host(tmp_path / "audit", _Admission(raises=True))
    lane_id, version = _pin(worktree, host)
    before = _events_bytes(Path(host.audit_dir))

    result = run_lane_merge_request(
        None, host, {"lane_id": lane_id, "expected_version": version}
    )

    assert result.status is ToolResultStatus.FAILURE
    assert "r9_env_unavailable" in result.content
    _assert_untouched(host, lane_id, version, before)


def test_missing_r9_authority_is_fail_closed(tmp_path: Path, worktree: Path) -> None:
    host = _Host(tmp_path / "audit")
    lane_id, version = _pin(worktree, host)

    result = run_lane_merge_request(
        None, host, {"lane_id": lane_id, "expected_version": version}
    )

    assert result.status is ToolResultStatus.FAILURE
    assert "r9_env_unavailable" in result.content
    assert LaneStore(host.audit_dir).get(lane_id)["status"] == "active"


def test_candidate_head_drift_keeps_active(tmp_path: Path, worktree: Path) -> None:
    host = _Host(tmp_path / "audit", _Admission(result={"argv": ["node", "probe", "--cwd"]}))
    lane_id, version = _pin(worktree, host)
    (worktree / "b.txt").write_text("y", encoding="utf-8")
    _git(worktree, "add", "b.txt")
    _git(worktree, "commit", "-q", "-m", "drift")

    result = run_lane_merge_request(
        None, host, {"lane_id": lane_id, "expected_version": version}
    )

    assert result.status is ToolResultStatus.FAILURE
    assert "candidate_head_mismatch" in result.content
    assert LaneStore(host.audit_dir).get(lane_id)["status"] == "active"


def test_clean_tree_and_available_r9_freezes_with_cas(tmp_path: Path, worktree: Path) -> None:
    admission = _Admission(result={"argv": ["node", "probe", "--cwd"], "workdir": str(worktree)})
    host = _Host(tmp_path / "audit", admission)
    lane_id, version = _pin(worktree, host)

    result = run_lane_merge_request(
        None, host, {"lane_id": lane_id, "expected_version": version}
    )

    assert result.status is ToolResultStatus.SUCCESS, result.content
    row = LaneStore(host.audit_dir).get(lane_id)
    assert row["status"] == "verifying"
    assert row["version"] == version + 1
    assert admission.calls, "official R9 admission precheck must actually run"


def test_stale_cas_still_rejected_after_precheck(tmp_path: Path, worktree: Path) -> None:
    host = _Host(tmp_path / "audit", _Admission(result={"argv": ["node", "probe", "--cwd"]}))
    lane_id, version = _pin(worktree, host)

    result = run_lane_merge_request(
        None, host, {"lane_id": lane_id, "expected_version": version - 1}
    )

    assert result.status is ToolResultStatus.FAILURE
    assert "version_conflict" in result.content
    assert LaneStore(host.audit_dir).get(lane_id)["status"] == "active"


# ---------------- bounded review-recovery surface ----------------


class _Exec:
    """Minimal stand-in exposing the same identity contract as the real execution."""

    def __init__(self, lanes: LaneStore, lane_id: str, git_cas: tuple[int, str]) -> None:
        self.lanes = lanes
        self.lane_id = lane_id
        self.goal_id = "goal-v13"
        self.owner_session_id = "owner-1"
        self.git_cas = git_cas
        self.deny_identity: str = ""

    def authorize_review_tool(self, name: str, args: dict):
        if self.deny_identity:
            raise TaskExecutionError(self.deny_identity)
        if name == "get_tool_schema":
            return None
        raise TaskExecutionError("task_review_only")


@pytest.fixture()
def recovery(tmp_path: Path):
    from llm_loop.tools.v13_review_recovery import authorize_recovery_tool

    lanes = LaneStore(tmp_path / "audit")
    lane = lanes.create(
        branch="fix/v13",
        worktree=str(tmp_path / "wt"),
        base_main_sha="a" * 40,
        goal_id="goal-v13",
        owner_session_id="owner-1",
        paths=["src/a.py"],
    )
    row = lanes.update(
        lane.lane_id, expected_version=lane.version, status="verifying", head_sha="b" * 40
    )
    execution = _Exec(lanes, lane.lane_id, (row["version"], "b" * 40))

    def call(name: str, args: dict, obligations=None):
        authorize_recovery_tool(
            execution, name, args,
            admission=_Admission(result={"argv": ["node", "probe", "--cwd"]}),
            obligations=obligations or (lambda: []),
        )

    return execution, row, call


def test_r9_status_and_pinned_start_allowed(recovery) -> None:
    _execution, row, call = recovery
    call("review_admission", {"action": "status", "child_id": "child-1"})
    call(
        "review_admission",
        {
            "action": "start",
            "kind": "full_test",
            "workdir": str(row["worktree"]),
            "command": "bash scripts/ci_gate.sh",
        },
    )


def test_r9_start_with_arbitrary_shell_or_other_workdir_denied(recovery) -> None:
    _execution, row, call = recovery
    with pytest.raises(TaskExecutionError):
        call(
            "review_admission",
            {
                "action": "start",
                "kind": "full_test",
                "workdir": str(row["worktree"]),
                "command": "rm -rf /",
            },
        )
    with pytest.raises(TaskExecutionError):
        call(
            "review_admission",
            {
                "action": "start",
                "kind": "full_test",
                "workdir": "/tmp/other",
                "command": "bash scripts/ci_gate.sh",
            },
        )


def test_rework_requires_no_unsettled_obligations(recovery) -> None:
    _execution, row, call = recovery
    call(
        "lane_update",
        {"lane_id": row["lane_id"], "expected_version": row["version"], "status": "active"},
    )
    with pytest.raises(TaskExecutionError):
        call(
            "lane_update",
            {"lane_id": row["lane_id"], "expected_version": row["version"], "status": "active"},
            obligations=lambda: [{"kind": "review_child", "id": "child-1"}],
        )


def test_rework_rejects_extra_fields_and_other_lane(recovery) -> None:
    _execution, row, call = recovery
    with pytest.raises(TaskExecutionError):
        call(
            "lane_update",
            {
                "lane_id": row["lane_id"],
                "expected_version": row["version"],
                "status": "active",
                "head_sha": "c" * 40,
            },
        )
    with pytest.raises(TaskExecutionError):
        call(
            "lane_update",
            {"lane_id": "lane-other", "expected_version": row["version"], "status": "active"},
        )


def test_terminal_reclaim_is_bounded(recovery) -> None:
    _execution, row, call = recovery
    call(
        "lane_close",
        {
            "lane_id": row["lane_id"],
            "expected_version": row["version"],
            "status": "abandoned",
            "reason": "review environment unrecoverable",
        },
    )
    with pytest.raises(TaskExecutionError):
        call(
            "lane_close",
            {
                "lane_id": row["lane_id"],
                "expected_version": row["version"],
                "status": "merged",
                "reason": "not a real merge",
            },
        )
    with pytest.raises(TaskExecutionError):
        call(
            "lane_close",
            {"lane_id": row["lane_id"], "expected_version": row["version"], "status": "abandoned"},
        )


def test_shell_and_write_tools_stay_denied(recovery) -> None:
    _execution, _row, call = recovery
    for name, args in (
        ("execute_command", {"command": "echo hi"}),
        ("edit_file", {"path": "src/a.py"}),
        ("task_git_commit", {"paths": ["src/a.py"], "message": "x"}),
    ):
        with pytest.raises(TaskExecutionError):
            call(name, args)


def test_readonly_progress_and_coordination_allowed(recovery) -> None:
    _execution, _row, call = recovery
    for name, args in (
        ("lane_queue_status", {}),
        ("lane_merge_advice", {}),
        ("lane_gate_check", {"evidence": {}}),
        ("coordination_status", {}),
        ("help_inbox", {}),
        ("get_goal", {}),
        ("task_frontier", {}),
        ("task_get", {"task_id": "TASK-1"}),
        ("read_file", {"path": "src/a.py"}),
        ("search_files", {"pattern": "*.py"}),
        ("verify_path_scope", {}),
        ("list_evidence", {}),
        ("read_evidence", {"evidence_ref": "evidence://v1/x"}),
        ("search_evidence", {"query": "x"}),
        ("get_tool_schema", {"tool_name": "lane_queue_status"}),
    ):
        call(name, args)


def test_mutating_and_effectful_tools_stay_denied(recovery) -> None:
    _execution, _row, call = recovery
    for name, args in (
        ("lane_open", {"branch": "fix/x", "worktree": "/tmp/wt", "goal_id": "goal-v13"}),
        ("service_control", {"action": "restart"}),
        ("spawn_subagent", {"task": "x"}),
        ("dsh_task", {"task": "x"}),
        ("workflow_run", {"mode": "parallel", "steps": []}),
        ("schedule", {"message": "x"}),
        ("task_state", {"action": "save", "state": "x"}),
        ("save_experience", {"title": "x"}),
        ("browser_operate", {"do": "navigate", "url": "https://example.invalid"}),
        ("present_files", {"files": []}),
    ):
        with pytest.raises(TaskExecutionError):
            call(name, args)


def test_help_request_is_bound_to_this_lane(recovery) -> None:
    _execution, row, call = recovery
    call(
        "help_request",
        {
            "topic": "host merge handoff",
            "body": "queue entry stuck in merging",
            "need": "block",
            "lane_id": row["lane_id"],
        },
    )
    with pytest.raises(TaskExecutionError):
        call("help_request", {"topic": "t", "body": "b", "lane_id": "lane-other"})
    with pytest.raises(TaskExecutionError):
        call("help_request", {"topic": "t", "body": "b"})
    with pytest.raises(TaskExecutionError):
        call(
            "help_request",
            {"topic": "t", "body": "b", "lane_id": row["lane_id"], "command": "rm -rf /"},
        )


def test_identity_failure_propagates_unchanged(recovery) -> None:
    execution, row, call = recovery
    execution.deny_identity = "task_lane_cas_conflict"
    with pytest.raises(TaskExecutionError, match="task_lane_cas_conflict"):
        call("review_admission", {"action": "status", "child_id": "child-1"})
    execution.deny_identity = ""
    lanes = execution.lanes
    lanes.update(row["lane_id"], expected_version=row["version"], status="active")
    with pytest.raises(TaskExecutionError):
        call("review_admission", {"action": "status", "child_id": "child-1"})


def test_global_registry_leak_does_not_bypass_missing_authority(
    tmp_path: Path, worktree: Path, monkeypatch
) -> None:
    """并行回归（run4 实证）：gw 上先跑的测试建立 HostReviewAdmission 全局单例后，
    「host 未装配审查授权」的 fail-closed 场景不得被全局探针误判为
    r9_env_not_applicable——审查权威必须来自 host 装配（缺失即 unavailable）。"""
    host = _Host(tmp_path / "audit")
    # 模拟泄漏：确保全局 registry 单例存在（与 xdist 同 worker 先跑测试等效）。
    try:
        from llm_loop.tools.review_host_admission import HostReviewAdmission

        HostReviewAdmission.current()
    except Exception:  # noqa: BLE001 — 单例不可得也不影响本回归（host 仍无授权）
        pass
    lane_id, version = _pin(worktree, host)

    result = run_lane_merge_request(
        None, host, {"lane_id": lane_id, "expected_version": version}
    )

    assert result.status is ToolResultStatus.FAILURE
    assert "r9_env_unavailable" in result.content
    assert "r9_env_not_applicable" not in result.content
    assert LaneStore(host.audit_dir).get(lane_id)["status"] == "active"
