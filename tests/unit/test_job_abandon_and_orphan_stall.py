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
from llm_loop.core.run_context import current_session_id
from llm_loop.event_log.store import EventStore
from llm_loop.tools.builtin.job_abandon import JobAbandonTool
from llm_loop.tools.builtin.job_registry import JobRegistry
from llm_loop.tools.builtin.wait import WaitTool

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


def test_job_abandon_tool_requires_confirm_and_records(tmp_path, monkeypatch):
    events = EventStore(tmp_path / "events", enabled=True)
    fresh, job_id = _orphan(events)
    monkeypatch.setattr(JobRegistry, "instance", classmethod(lambda cls: fresh))
    token = current_session_id.set(SID)
    try:
        denied = JobAbandonTool().execute(job_id=job_id, reason="用户授权")
        assert denied.status.value == "failure"
        assert "confirm=true" in denied.content
        missing_reason = JobAbandonTool().execute(job_id=job_id, reason="", confirm=True)
        assert missing_reason.status.value == "failure"
        done = JobAbandonTool().execute(job_id=job_id, reason="用户明确授权放弃", confirm=True)
        assert done.status.value == "success"
        assert "abandoned" in done.content
        assert fresh.snapshot(job_id, session_id=SID)["state"] == "abandoned"
    finally:
        current_session_id.reset(token)


def test_wait_treats_abandoned_as_terminal_state():
    assert WaitTool._terminal({"state": "abandoned"}) is True
    assert WaitTool._terminal({"state": "orphaned"}) is False
