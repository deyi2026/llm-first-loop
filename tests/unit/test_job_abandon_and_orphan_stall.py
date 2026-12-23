"""2026-12-23 回归：durable orphan 人工处置（abandoned）与未验证句柄活锁修复。

实证：会话 896a6dce 重启后遗留 orphan job；round_progress_guard 仅因存在该句柄
就每轮无条件 trip，接续闸又无限自动接续 → 13 次「run 1 轮即让出」活锁。
本文件覆盖：
- 受权处置入口把 orphan 记为 abandoned（结果未知），不冒充 completed/failed；
- guard 认 abandoned 为终态、不再计入未验证句柄；
- 无关 orphan 句柄不触发 trip（只有本轮确实在等它才触发）。
"""

from __future__ import annotations

from llm_loop.core.loop.engine_services import round_progress_guard as guard
from llm_loop.core.message import ToolCall, ToolResultStatus
from llm_loop.core.run_context import current_human_approval_grant, current_session_id
from llm_loop.event_log.store import EventStore
from llm_loop.tools.builtin.job_abandon import JobAbandonTool
from llm_loop.tools.builtin.job_registry import JobRegistry
from llm_loop.tools.builtin.wait import WaitTool
from llm_loop.tools.registry import ToolRegistry

SID = "owner-abandon"


class _FakeProc:
    def __init__(self, *, pid: int = 4242) -> None:
        self.pid = pid
        self.returncode = 0
        self.stdout = None
        self.stderr = None

    def wait(self) -> int:
        return self.returncode

    def terminate(self) -> None:
        self.returncode = -15


def _orphan(events: EventStore) -> tuple[JobRegistry, str]:
    reg = JobRegistry(event_store=events)
    job_id = reg.create(
        _FakeProc(),
        "sleep 30",
        session_id=SID,
        workspace_root="/tmp/ws",
        executor="execute_command",
    )
    return JobRegistry(event_store=events), job_id


def test_abandon_records_unknown_result_not_completion(tmp_path):
    events = EventStore(tmp_path / "events", enabled=True)
    fresh, job_id = _orphan(events)
    assert fresh.snapshot(job_id, session_id=SID)["state"] == "orphaned"

    ok, detail = fresh.abandon(
        job_id, requester_session_id=SID, reason="用户明确授权：结果未知，放弃该任务"
    )
    assert ok is True, detail
    snap = fresh.snapshot(job_id, session_id=SID)
    assert snap["state"] == "abandoned"
    assert snap["exit_code"] is None
    assert snap["killed"] is False
    assert snap["local_handle"] is False
    assert snap["auto_reclaim"] is False

    terminal = [e for e in events.read(SID) if e.type == "external.execution.terminal"]
    assert len(terminal) == 1
    payload = terminal[0].payload
    assert payload["state"] == "abandoned"
    assert payload["disposition"] == "human_abandoned_result_unknown"
    assert payload["exit_code"] is None and payload["killed"] is False
    assert payload["reason"] == "用户明确授权：结果未知，放弃该任务"


def test_abandoned_orphan_is_terminal_for_guard(tmp_path, monkeypatch):
    events = EventStore(tmp_path / "events", enabled=True)
    fresh, job_id = _orphan(events)
    ok, _ = fresh.abandon(job_id, requester_session_id=SID, reason="用户授权")
    assert ok is True
    monkeypatch.setattr(JobRegistry, "instance", classmethod(lambda cls: fresh))

    verified, unverified, source = guard._external_job_classification(SID)
    assert verified == frozenset()
    assert unverified == frozenset()
    assert source == "job_registry"

    facts = guard.collect_round_facts(
        # 最小引擎桩：本用例只关心外部句柄事实
        type(
            "_Engine",
            (),
            {
                "_run_state": lambda self: type(
                    "B", (), {"stagnation_state": {}, "last_breakdown": {}, "round_progress_receipts": 0}
                )(),
                "_tool_cycle": type("TC", (), {"_goal_frontier_counts": lambda self, sid: (None, None)})(),
                "registry": type("R", (), {"async_obligations": lambda self, sid: []})(),
            },
        )(),
        SID,
        1,
    )
    assert facts.unverified_external_handles == 0
    verdict, _ = guard.advance_ledger(None, facts)
    assert verdict.trip is False
    assert guard.REASON_AWAITING_UNVERIFIED not in verdict.reasons


def test_abandon_rejects_local_handle_and_bad_inputs(tmp_path):
    events = EventStore(tmp_path / "events", enabled=True)
    reg = JobRegistry(event_store=events)
    live = reg.create(_FakeProc(), "sleep 30", session_id=SID)
    ok, detail = reg.abandon(live, requester_session_id=SID, reason="用户授权")
    assert ok is False and "本进程仍持有句柄" in detail

    fresh, job_id = _orphan(events)
    assert fresh.abandon(job_id, requester_session_id=SID, reason="")[0] is False
    assert fresh.abandon(job_id, requester_session_id="other", reason="x")[0] is False
    assert fresh.abandon(job_id, requester_session_id=SID, reason="x")[0] is True
    # 已终态（abandoned）不得重复写第二条 terminal 事实。
    assert fresh.abandon(job_id, requester_session_id=SID, reason="x")[0] is False
    assert len([e for e in events.read(SID) if e.type == "external.execution.terminal"]) == 1


def test_job_abandon_tool_direct_call_without_host_grant_is_rejected(tmp_path, monkeypatch):
    events = EventStore(tmp_path / "events", enabled=True)
    fresh, job_id = _orphan(events)
    monkeypatch.setattr(JobRegistry, "instance", classmethod(lambda cls: fresh))
    token = current_session_id.set(SID)
    try:
        # 模型自报的 confirm=true 不再构成授权；没有宿主审批授予（contextvar）一律拒绝。
        denied = JobAbandonTool().execute(job_id=job_id, reason="用户授权", confirm=True)
        assert denied.status == ToolResultStatus.FAILURE
        assert "宿主侧人工批准" in denied.content
        assert fresh.snapshot(job_id, session_id=SID)["state"] == "orphaned"
    finally:
        current_session_id.reset(token)


def test_job_abandon_registry_fails_closed_without_approval_channel(tmp_path, monkeypatch):
    events = EventStore(tmp_path / "events", enabled=True)
    fresh, job_id = _orphan(events)
    monkeypatch.setattr(JobRegistry, "instance", classmethod(lambda cls: fresh))
    registry = ToolRegistry()
    registry.register(JobAbandonTool())
    token = current_session_id.set(SID)
    try:
        call = ToolCall(
            id="tc-abandon-1",
            name="job_abandon",
            arguments={"job_id": job_id, "reason": "用户明确授权放弃"},
        )
        # web/feishu/单条模式没有宿主审批回调 → 拦截即拒（fail-closed）。
        blocked = registry.execute(call)
        assert blocked.status == ToolResultStatus.BLOCKED
        assert "人工审批缺失" in blocked.content
        assert (blocked.error_detail or "").startswith("requires_human_approval")
        assert fresh.snapshot(job_id, session_id=SID)["state"] == "orphaned"

        registry.set_approval_callback(lambda name, summary: False)
        denied = registry.execute(call)
        assert denied.status == ToolResultStatus.BLOCKED
        assert "人工审批未通过" in denied.content
        assert fresh.snapshot(job_id, session_id=SID)["state"] == "orphaned"

        def boom(name, summary):
            raise RuntimeError("terminal unavailable")

        registry.set_approval_callback(boom)
        assert registry.execute(call).status == ToolResultStatus.BLOCKED
        assert fresh.snapshot(job_id, session_id=SID)["state"] == "orphaned"
    finally:
        current_session_id.reset(token)


def test_job_abandon_registry_records_only_after_host_approval(tmp_path, monkeypatch):
    events = EventStore(tmp_path / "events", enabled=True)
    fresh, job_id = _orphan(events)
    monkeypatch.setattr(JobRegistry, "instance", classmethod(lambda cls: fresh))
    registry = ToolRegistry()
    registry.register(JobAbandonTool())
    seen: list[tuple[str, str]] = []

    def approve(name, summary):
        seen.append((name, summary))
        return True

    registry.set_approval_callback(approve)
    token = current_session_id.set(SID)
    try:
        result = registry.execute(ToolCall(
            id="tc-abandon-2",
            name="job_abandon",
            arguments={"job_id": job_id, "reason": "用户明确授权放弃"},
        ))
        assert result.status == ToolResultStatus.SUCCESS, result.content
        assert "abandoned" in result.content
        assert seen and seen[0][0] == "job_abandon"
        assert job_id in seen[0][1]
        assert fresh.snapshot(job_id, session_id=SID)["state"] == "abandoned"
        # 授予只在本次调用上下文有效：调用结束后不残留。
        assert current_human_approval_grant.get() is None
    finally:
        current_session_id.reset(token)


def test_journal_abandon_returns_none_when_it_cannot_write(tmp_path):
    from llm_loop.core.external_execution import ExternalExecutionJournal

    events = EventStore(tmp_path / "events", enabled=True)
    _fresh, job_id = _orphan(events)
    journal = ExternalExecutionJournal(events)
    first = journal.abandon(session_id=SID, job_id=job_id, reason="第一次处置")
    assert first is not None and first.state == "abandoned"
    # 已有终态：不重复写第二条 terminal 事实，也不得把未变更 state 当成功返回。
    assert journal.abandon(session_id=SID, job_id=job_id, reason="第二次") is None
    assert len([e for e in events.read(SID) if e.type == "external.execution.terminal"]) == 1
    # journal 未启用（不可写事件流）→ None，而非未变更的 state。
    assert ExternalExecutionJournal(None).abandon(session_id=SID, job_id=job_id, reason="x") is None


def test_job_registry_abandon_rejects_unchanged_journal_state(tmp_path, monkeypatch):
    events = EventStore(tmp_path / "events", enabled=True)
    fresh, job_id = _orphan(events)
    unchanged = fresh._journal.state(SID, job_id)
    assert unchanged is not None and unchanged.state == "running"
    # 模拟旧缺陷：journal 没写新事件却回传未变更 state → JobRegistry 不得报成功。
    monkeypatch.setattr(fresh._journal, "abandon", lambda **_: unchanged)
    ok, detail = fresh.abandon(job_id, requester_session_id=SID, reason="用户授权")
    assert ok is False and "未变更" in detail


def test_wait_treats_abandoned_as_terminal_state():
    assert WaitTool._terminal({"state": "abandoned"}) is True
    assert WaitTool._terminal({"state": "orphaned"}) is False
