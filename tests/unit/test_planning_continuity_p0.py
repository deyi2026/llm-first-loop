"""规划连续性 P0 回归（REQ-CLOSE-01 / REQ-CLOSE-02）.

固定提交文档：docs/analysis/LFL-Planning-Continuity-Review-20261221.md
- 严格任务账本快照 + 完成短写入路径：坏行/晚到任务/锁不可用/预期版本不静默刷新；
- 自动收口失败对账：版本冲突一次复核后重写、新待办落回交接、持续冲突可见原因、
  撤销不新增领取、写入成功但记账失败不重派任务。
"""

from __future__ import annotations

import contextvars
import fcntl
import hashlib
import json
import os
import select
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from llm_loop.core.autonomy_mandate import AutonomyMandateStore
from llm_loop.core.message import ToolResultStatus
from llm_loop.core.run_context import current_session_id
from llm_loop.core.trace_leak.ingress_token import issue_test_ingress
from llm_loop.introspection import tools_task
from llm_loop.introspection.goal import GoalStore
from llm_loop.introspection.goal_gates import (
    commit_goal_completion,
    complete_gate_with_proof,
)
from llm_loop.introspection.task_claim import ClaimStore
from llm_loop.introspection.task_store import (
    TaskLedgerInconsistentError,
    TaskStore,
    TaskStoreLockUnavailableError,
)
from llm_loop.introspection.tools_goal import run_update_goal
from llm_loop.introspection.tools_task import run_task_create

SID = "s-p0"


@pytest.fixture(autouse=True)
def _bound_session():
    token = current_session_id.set(SID)
    yield
    current_session_id.reset(token)


class _FakeVerifier:
    def verify(self, refs: list[str]):
        raw = json.dumps(refs, ensure_ascii=False, separators=(",", ":")).encode()
        return SimpleNamespace(
            status="verified",
            failing_ref="",
            checked_at="2026-12-21T00:00:00+08:00",
            refs_digest=hashlib.sha256(raw).hexdigest(),
        )


def _host(audit: Path, verifier: Any = None) -> Any:
    return SimpleNamespace(
        audit_dir=str(audit), ctx=SimpleNamespace(task_evidence_verifier=verifier)
    )


def _seed_done_goal(tmp_path: Path) -> tuple[GoalStore, str, TaskStore, str]:
    audit = tmp_path / "audit"
    goals = GoalStore(audit)
    goal = goals.create("目标", session_id=SID)
    tasks = TaskStore(audit)
    task = tasks.create(goal.id, "t1", acceptance=["a"])
    tasks.update(goal.id, task.task_id, status="in_progress")
    tasks.update(goal.id, task.task_id, status="done")
    return goals, goal.id, tasks, task.task_id


# ---------- REQ-CLOSE-01 ----------


def test_bad_tail_line_blocks_manual_completion(tmp_path: Path) -> None:
    goals, gid, tasks, _tid = _seed_done_goal(tmp_path)
    with tasks._path(gid).open("a", encoding="utf-8") as fh:
        fh.write('{"task_id": "TASK-x", "status": "pending"')  # 截断 JSON 行
    result = run_update_goal(
        None, _host(tmp_path / "audit"), {"goal_id": gid, "status": "complete"}
    )
    assert result.status == ToolResultStatus.BLOCKED
    assert "reason_code=probe_unavailable" in result.content
    assert goals.get(gid)["status"] == "active"


def test_strict_snapshot_rejects_goal_mismatch_and_normal_view_marks_incomplete(
    tmp_path: Path,
) -> None:
    audit = tmp_path / "audit"
    tasks = TaskStore(audit)
    tasks.create("G1", "t1", acceptance=["a"])
    with tasks._path("G1").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"task_id": "TASK-other-001", "goal_id": "G-OTHER"}) + "\n")
    with pytest.raises(TaskLedgerInconsistentError):
        tasks.snapshot("G1", strict=True)
    snap = tasks.snapshot("G1")
    assert snap.complete is False and snap.reason == "goal_id_mismatch"
    frontier = tasks.compute_frontier("G1")
    assert frontier["ledger_complete"] is False
    assert "task_ledger_incomplete" in tasks.render_frontier("G1")
    assert "task_ledger_incomplete" in tasks.summary_line("G1")


def test_late_task_after_gate_aborts_completion(tmp_path: Path) -> None:
    goals, gid, tasks, _tid = _seed_done_goal(tmp_path)
    host = _host(tmp_path / "audit")
    gate, proof = complete_gate_with_proof(host, gid, {"goal_id": gid, "status": "complete"})
    assert gate is None and proof is not None
    tasks.create(gid, "late-task", acceptance=["b"])  # 验证后、写入前追加任务
    result = commit_goal_completion(host, gid, proof=proof, expected_version=None, reason="test")
    assert result.outcome == "task_ledger_changed"
    assert goals.get(gid)["status"] == "active"
    retry = run_update_goal(None, host, {"goal_id": gid, "status": "complete"})
    assert retry.status == ToolResultStatus.FAILURE and "open 任务" in retry.content
    assert goals.get(gid)["status"] == "active"


def test_task_write_after_completion_is_rejected_inside_lock(
    tmp_path: Path, monkeypatch
) -> None:
    goals, gid, tasks, _tid = _seed_done_goal(tmp_path)
    audit = tmp_path / "audit"
    # 模拟「完成写入发生在 Task 写锁内」后，迟到任务仍试图落笔
    with tasks.completion_lock(gid):
        goals.update(gid, "complete", reason="simulated completion under task lock")
    with pytest.raises(ValueError, match="goal 非 active"):
        tasks.create(gid, "late", acceptance=["b"])
    # 工具层预检若拿到陈旧的 active 结果，实际锁内复查仍拒绝
    monkeypatch.setattr(tools_task, "_require_active_goal", lambda *a, **k: (str(audit), "", ""))
    res = run_task_create(
        None, _host(audit), {"goal_id": gid, "title": "late", "acceptance": ["b"]}
    )
    assert res.status == ToolResultStatus.FAILURE and "goal 非 active" in res.content


def test_task_update_after_completion_rejected_inside_lock(tmp_path: Path) -> None:
    goals, gid, tasks, _tid = _seed_done_goal(tmp_path)
    # 新建一个 pending 任务后完成目标，再直接走组合写入入口（绕过工具层预检）
    pending = tasks.create(gid, "t2", acceptance=["b"])
    goals.update(gid, "complete", reason="simulated")
    claim_store = ClaimStore(str(tmp_path / "audit"))
    with pytest.raises(ValueError, match="goal 非 active"):
        claim_store.update_task_under_claim(
            tasks, gid, pending.task_id, authorized=True, status="in_progress"
        )
    assert tasks.get(gid, pending.task_id).status == "pending"


def test_lock_unavailable_fails_closed_for_completion_and_task_create(
    tmp_path: Path, monkeypatch
) -> None:
    goals, gid, tasks, _tid = _seed_done_goal(tmp_path)
    audit = tmp_path / "audit"

    def _boom(*args: Any, **kwargs: Any) -> None:
        raise OSError("no flock")

    monkeypatch.setattr(fcntl, "flock", _boom)
    res = run_update_goal(None, _host(audit), {"goal_id": gid, "status": "complete"})
    assert res.status == ToolResultStatus.FAILURE
    assert "reason_code=lock_unavailable" in res.content
    assert goals.get(gid)["status"] == "active"
    before = tasks.count_for_goal(gid)
    res2 = run_task_create(
        None, _host(audit), {"goal_id": gid, "title": "x", "acceptance": ["a"]}
    )
    assert res2.status == ToolResultStatus.FAILURE and "任务写锁不可用" in res2.content
    assert tasks.count_for_goal(gid) == before
    with pytest.raises(TaskStoreLockUnavailableError):
        tasks.create(gid, "y", acceptance=["a"])


def test_explicit_expected_version_conflict_not_silently_refreshed(tmp_path: Path) -> None:
    goals, gid, _tasks, _tid = _seed_done_goal(tmp_path)
    goals.checkpoint(gid, what="new checkpoint")  # version 1 -> 2
    res = run_update_goal(
        None,
        _host(tmp_path / "audit"),
        {"goal_id": gid, "status": "complete", "expected_version": 1},
    )
    assert res.status == ToolResultStatus.FAILURE
    assert "version_conflict" in res.content
    assert goals.get(gid)["status"] == "active"
    assert GoalStore.version_of(goals.get(gid)) == 2


def test_stale_proof_version_is_rejected_without_refresh(tmp_path: Path) -> None:
    goals, gid, _tasks, _tid = _seed_done_goal(tmp_path)
    host = _host(tmp_path / "audit")
    gate, proof = complete_gate_with_proof(host, gid, {"goal_id": gid, "status": "complete"})
    assert gate is None and proof is not None
    goals.checkpoint(gid, what="并发 checkpoint")
    result = commit_goal_completion(host, gid, proof=proof, expected_version=None, reason="test")
    assert result.outcome == "version_conflict"
    assert result.expected == 1 and result.current == 2
    assert goals.get(gid)["status"] == "active"


def test_reconcile_runs_outside_task_lock(tmp_path: Path, monkeypatch) -> None:
    _goals, gid, _tasks, _tid = _seed_done_goal(tmp_path)
    host = _host(tmp_path / "audit")
    gate, proof = complete_gate_with_proof(host, gid, {"goal_id": gid, "status": "complete"})
    assert gate is None and proof is not None
    events: list[tuple[str, str]] = []
    original_lock = TaskStore._file_lock

    @contextmanager
    def traced_lock(self, goal_id: str, *, required: bool = False):
        events.append(("enter", goal_id))
        try:
            with original_lock(self, goal_id, required=required):
                yield
        finally:
            events.append(("exit", goal_id))

    monkeypatch.setattr(TaskStore, "_file_lock", traced_lock)
    import llm_loop.core.autonomy_ledger as ledger_mod

    original_reconcile = ledger_mod.AutonomyMandateStore.reconcile

    def traced_reconcile(self, goal, *, generation):
        events.append(("reconcile", str(goal.get("id") or "")))
        return original_reconcile(self, goal, generation=generation)

    monkeypatch.setattr(ledger_mod.AutonomyMandateStore, "reconcile", traced_reconcile)
    result = commit_goal_completion(host, gid, proof=proof, expected_version=None, reason="test")
    assert result.outcome == "completed"
    assert events == [("enter", gid), ("exit", gid), ("reconcile", gid)]


def test_cross_process_precheck_then_wait_lock_rejects_late_task(
    tmp_path: Path, monkeypatch
) -> None:
    """独立进程在 Task 写锁内完成 Goal；预检已过、等待锁的任务写入仍被拒绝."""
    goals, gid, tasks, _tid = _seed_done_goal(tmp_path)
    audit = tmp_path / "audit"
    before = tasks.count_for_goal(gid)
    script = (
        "import sys\n"
        "from llm_loop.introspection.goal import GoalStore\n"
        "from llm_loop.introspection.task_store import TaskStore\n"
        "audit, gid = sys.argv[1], sys.argv[2]\n"
        "with TaskStore(audit).completion_lock(gid):\n"
        "    print('LOCKED', flush=True)\n"
        "    sys.stdin.readline()\n"
        "    GoalStore(audit).update(gid, 'complete', reason='cross-process completion')\n"
        "    print('COMPLETED', flush=True)\n"
        "    sys.stdin.readline()\n"
    )
    env = {
        **os.environ,
        "PYTHONPATH": str(Path(__file__).resolve().parents[2] / "src"),
    }
    proc = subprocess.Popen(
        [sys.executable, "-c", script, str(audit), gid],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        env=env,
    )
    assert proc.stdin is not None and proc.stdout is not None
    try:
        ready, _, _ = select.select([proc.stdout], [], [], 10)
        assert ready, "child did not acquire task lock"
        assert proc.stdout.readline().strip() == "LOCKED"

        prechecked = threading.Event()
        original_require = tools_task._require_active_goal

        def traced_require(*args: Any, **kwargs: Any) -> Any:
            out = original_require(*args, **kwargs)
            prechecked.set()
            return out

        monkeypatch.setattr(tools_task, "_require_active_goal", traced_require)
        outcome: dict[str, Any] = {}

        def writer() -> None:
            outcome["result"] = tools_task.run_task_create(
                None, _host(audit), {"goal_id": gid, "title": "late", "acceptance": ["b"]}
            )

        ctx = contextvars.copy_context()
        thread = threading.Thread(target=ctx.run, args=(writer,))
        thread.start()
        assert prechecked.wait(5), "precheck did not complete"
        time.sleep(0.2)
        assert thread.is_alive(), "task write should be waiting on the task lock"
        assert goals.get(gid)["status"] == "active"

        proc.stdin.write("go\n")
        proc.stdin.flush()
        ready, _, _ = select.select([proc.stdout], [], [], 10)
        assert ready and proc.stdout.readline().strip() == "COMPLETED"
        proc.stdin.write("release\n")
        proc.stdin.flush()
        assert proc.wait(timeout=10) == 0
        thread.join(timeout=10)
        assert not thread.is_alive()
        result = outcome["result"]
        assert result.status == ToolResultStatus.FAILURE
        assert "goal 非 active" in result.content
        assert goals.get(gid)["status"] == "complete"
        assert tasks.count_for_goal(gid) == before
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)


# ---------- REQ-CLOSE-02（引擎自动收口） ----------


class _Event:
    ts: str = ""

    def __init__(self, seq: int, type_: str, payload: dict) -> None:
        self.seq = seq
        self.type = type_
        self.payload = payload


class _Store:
    enabled = True

    def __init__(self) -> None:
        self.events: list[_Event] = []
        self.rows: list[tuple[str, str, dict]] = []
        self._seq = 0

    def append(self, session_id: str, event_type: str, payload: dict) -> _Event:
        self.rows.append((session_id, event_type, dict(payload)))
        self._seq += 1
        event = _Event(self._seq, event_type, dict(payload))
        self.events.append(event)
        return event

    def exists(self, session_id: str) -> bool:
        return True

    def read(self, session_id: str) -> list[_Event]:
        return list(self.events)

    def read_matching(self, session_id: str, predicate: Any) -> list[_Event]:
        return [e for e in self.events if predicate(e)]

    def last_seq(self, session_id: str) -> int:
        return self._seq

    def payloads(self, event_type: str) -> list[dict]:
        return [row[2] for row in self.rows if row[1] == event_type]


class _FinalLLM:
    def __init__(self) -> None:
        self.model = "fake"
        self.timeout_s = 60.0
        self.max_tokens = None
        self.wire_protocol = "openai"
        self.calls = 0

    def _resp(self) -> Any:
        from llm_loop.llm.client import LLMResponse

        self.calls += 1
        return LLMResponse(content="阶段性完成", tool_calls=[], provider="fake")

    def chat(self, messages: Any, tools: Any, **kwargs: Any) -> Any:
        return self._resp()

    def chat_stream(self, messages: Any, tools: Any, **kwargs: Any) -> Any:
        def _gen() -> Any:
            yield from ()
            return self._resp()

        return _gen()

    def close(self) -> None:
        pass


def _engine(tmp_path: Path, store: _Store) -> Any:
    from llm_loop.config import Settings
    from llm_loop.core.loop.engine import LoopEngine
    from llm_loop.core.session import SessionStore
    from llm_loop.introspection.corrections import CorrectionContext, CorrectionToolRegistry
    from llm_loop.tools.registry import ToolRegistry

    audit = tmp_path / "audit"
    ctx = CorrectionContext(task_evidence_verifier=_FakeVerifier())
    engine = LoopEngine(
        llm_client=_FinalLLM(),  # type: ignore[arg-type]
        registry=ToolRegistry(),  # type: ignore[arg-type]
        memory=None,  # type: ignore[arg-type]
        session=SessionStore(tmp_path / "sessions"),
        settings=Settings(
            llm_api_key="k",
            llm_base_url="http://t",
            llm_model="m",
            data_dir=str(tmp_path / "data"),
            extract_enabled=False,
            summary_mode="off",
            max_iterations=50,
        ),
        episode_store=None,
        correction_registry=CorrectionToolRegistry(ctx, audit_dir=audit),
    )
    engine._event_store = store
    return engine


def _mandate(tmp_path: Path, sid: str, gid: str, gen: str) -> dict:
    return AutonomyMandateStore(tmp_path / "audit").issue(
        session_id=sid,
        goal_id=gid,
        goal_generation=gen,
        issuer={"channel": "web", "entry": "chat", "human": True},
        max_runs=5,
        max_rounds_per_run=7,
    )


def _done_goal(tmp_path: Path, sid: str) -> tuple[str, str]:
    audit = tmp_path / "audit"
    goal = GoalStore(audit).create("目标", session_id=sid)
    tasks = TaskStore(audit)
    task = tasks.create(goal.id, "t1", acceptance=["a"])
    tasks.update(goal.id, task.task_id, status="in_progress")
    tasks.update(goal.id, task.task_id, status="done")
    return goal.id, GoalStore.generation_of(goal.to_dict())


def test_autonomy_version_conflict_rechecks_once_and_completes(
    tmp_path: Path, monkeypatch
) -> None:
    store = _Store()
    engine = _engine(tmp_path, store)
    sid = engine.session.create()
    gid, gen = _done_goal(tmp_path, sid)
    mandate = _mandate(tmp_path, sid, gid, gen)
    original = engine._autonomy_goal_facts_with_reason
    calls = {"n": 0}

    def injected(session_id: str, m: dict) -> Any:
        facts, reason = original(session_id, m)
        calls["n"] += 1
        if calls["n"] == 1:
            GoalStore(tmp_path / "audit").checkpoint(gid, what="并发 checkpoint")
        return facts, reason

    monkeypatch.setattr(engine, "_autonomy_goal_facts_with_reason", injected)
    engine.run(sid, "任务", ingress=issue_test_ingress())
    assert calls["n"] == 2
    assert GoalStore(tmp_path / "audit").get(gid)["status"] == "complete"
    assert (
        AutonomyMandateStore(tmp_path / "audit").get(mandate["mandate_id"])["status"]
        == "completed"
    )
    assert store.payloads("run.yield_handoff") == []
    assert len(store.payloads("autonomy.goal_completed")) == 1


def test_autonomy_conflict_with_new_pending_task_falls_back_to_handoff(
    tmp_path: Path, monkeypatch
) -> None:
    store = _Store()
    engine = _engine(tmp_path, store)
    sid = engine.session.create()
    gid, gen = _done_goal(tmp_path, sid)
    _mandate(tmp_path, sid, gid, gen)
    original = engine._autonomy_goal_facts_with_reason
    calls = {"n": 0}

    def injected(session_id: str, m: dict) -> Any:
        facts, reason = original(session_id, m)
        calls["n"] += 1
        if calls["n"] == 1:
            TaskStore(tmp_path / "audit").create(gid, "late-task", acceptance=["b"])
        return facts, reason

    monkeypatch.setattr(engine, "_autonomy_goal_facts_with_reason", injected)
    engine.run(sid, "任务", ingress=issue_test_ingress())
    goals = GoalStore(tmp_path / "audit")
    assert goals.get(gid)["status"] == "active"
    remaining = TaskStore(tmp_path / "audit").list_for_goal(gid)
    assert {t.title for t in remaining} == {"t1", "late-task"}
    handoffs = store.payloads("run.yield_handoff")
    assert len(handoffs) == 1 and handoffs[0]["reason_codes"] == ["goal_unfinished"]
    assert handoffs[0]["progress_evidence"]["goal"]["open_count"] == 1
    assert store.payloads("autonomy.goal_completed") == []


def test_autonomy_persistent_conflict_records_reason_and_handoff_once(
    tmp_path: Path, monkeypatch
) -> None:
    from llm_loop.introspection.goal_gates import CompletionCommitResult

    store = _Store()
    engine = _engine(tmp_path, store)
    sid = engine.session.create()
    gid, gen = _done_goal(tmp_path, sid)
    _mandate(tmp_path, sid, gid, gen)
    calls = {"n": 0}

    def always_conflict(*args: Any, **kwargs: Any) -> Any:
        calls["n"] += 1
        return CompletionCommitResult("version_conflict", expected=1, current=2)

    monkeypatch.setattr(engine, "_autonomy_commit_completion", always_conflict)
    engine.run(sid, "任务", ingress=issue_test_ingress())
    assert calls["n"] == 2  # 只重试一次，不在函数内循环
    assert GoalStore(tmp_path / "audit").get(gid)["status"] == "active"
    conflicts = store.payloads("autonomy.goal_completion_conflict")
    assert len(conflicts) == 1 and conflicts[0]["second_outcome"] == "version_conflict"
    handoffs = store.payloads("run.yield_handoff")
    assert len(handoffs) == 1
    assert handoffs[0]["progress_evidence"]["goal"]["completion_conflict"] == "completion_conflict"
    assert store.payloads("autonomy.goal_completed") == []


def test_autonomy_revoked_during_conflict_does_not_handoff_or_claim(
    tmp_path: Path, monkeypatch
) -> None:
    store = _Store()
    engine = _engine(tmp_path, store)
    sid = engine.session.create()
    gid, gen = _done_goal(tmp_path, sid)
    ledger = AutonomyMandateStore(tmp_path / "audit")
    mandate = _mandate(tmp_path, sid, gid, gen)
    original = engine._autonomy_goal_facts_with_reason
    calls = {"n": 0}

    def injected(session_id: str, m: dict) -> Any:
        facts, reason = original(session_id, m)
        calls["n"] += 1
        if calls["n"] == 1:
            GoalStore(tmp_path / "audit").checkpoint(gid, what="并发 checkpoint")
            ledger.revoke(mandate["mandate_id"], reason="user_stop")
        return facts, reason

    monkeypatch.setattr(engine, "_autonomy_goal_facts_with_reason", injected)
    engine.run(sid, "任务", ingress=issue_test_ingress())
    assert GoalStore(tmp_path / "audit").get(gid)["status"] == "active"
    assert store.payloads("run.yield_handoff") == []
    blocked = store.payloads("autonomy.goal_completion_blocked")
    assert len(blocked) == 1 and blocked[0]["reason_code"] == "mandate_inactive_or_changed"
    assert ledger.get(mandate["mandate_id"])["status"] == "revoked"


def test_autonomy_bookkeeping_failure_after_goal_write_does_not_dispatch_again(
    tmp_path: Path, monkeypatch
) -> None:
    store = _Store()
    engine = _engine(tmp_path, store)
    sid = engine.session.create()
    gid, gen = _done_goal(tmp_path, sid)
    mandate = _mandate(tmp_path, sid, gid, gen)
    reconcile_calls = {"n": 0}

    def broken_reconcile(self: Any, goal: dict, *, generation: str) -> None:
        reconcile_calls["n"] += 1
        raise OSError("ledger busy")

    monkeypatch.setattr(AutonomyMandateStore, "reconcile", broken_reconcile)
    engine.run(sid, "任务", ingress=issue_test_ingress())
    assert GoalStore(tmp_path / "audit").get(gid)["status"] == "complete"
    assert reconcile_calls["n"] == 2  # commit 锁外对账 + finalize 复用同一 reconcile
    assert store.payloads("run.yield_handoff") == []
    assert store.payloads("autonomy.goal_completion_bookkeeping_failed")
    assert len(store.payloads("autonomy.goal_completed")) == 1
    assert (
        AutonomyMandateStore(tmp_path / "audit").get(mandate["mandate_id"])["status"]
        == "active"
    )


def test_autonomy_facts_unavailable_exposes_reason_without_handoff(
    tmp_path: Path, monkeypatch
) -> None:
    store = _Store()
    engine = _engine(tmp_path, store)
    sid = engine.session.create()
    gid, gen = _done_goal(tmp_path, sid)
    _mandate(tmp_path, sid, gid, gen)
    monkeypatch.setattr(
        engine,
        "_autonomy_goal_facts_with_reason",
        lambda session_id, m: (None, "progress_digest_unavailable"),
    )
    engine.run(sid, "任务", ingress=issue_test_ingress())
    assert store.payloads("run.yield_handoff") == []
    unavailable = store.payloads("autonomy.goal_facts_unavailable")
    assert len(unavailable) == 1
    assert unavailable[0]["detail"] == "progress_digest_unavailable"
    assert GoalStore(tmp_path / "audit").get(gid)["status"] == "active"


def test_autonomy_goal_switch_during_conflict_blocks_without_handoff(
    tmp_path: Path, monkeypatch
) -> None:
    store = _Store()
    engine = _engine(tmp_path, store)
    sid = engine.session.create()
    gid, gen = _done_goal(tmp_path, sid)
    _mandate(tmp_path, sid, gid, gen)
    original = engine._autonomy_goal_facts_with_reason
    calls = {"n": 0}

    def injected(session_id: str, m: dict) -> Any:
        facts, reason = original(session_id, m)
        calls["n"] += 1
        if calls["n"] == 1:
            goals = GoalStore(tmp_path / "audit")
            goals.checkpoint(gid, what="并发 checkpoint")
            goals.create("切换到新目标", session_id=sid)
        return facts, reason

    monkeypatch.setattr(engine, "_autonomy_goal_facts_with_reason", injected)
    engine.run(sid, "任务", ingress=issue_test_ingress())
    assert store.payloads("run.yield_handoff") == []
    blocked = store.payloads("autonomy.goal_completion_blocked")
    assert len(blocked) == 1
    assert "goal_id_mismatch" in blocked[0]["detail"]
    assert store.payloads("autonomy.goal_completed") == []

