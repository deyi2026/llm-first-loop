"""规划连续性 P1 回归（REQ-READ-01 / REQ-VIEW-01 / REQ-PROGRESS-01）.

固定提交文档：docs/analysis/LFL-Planning-Continuity-Review-20261221.md
"""

from __future__ import annotations

import hashlib
import json
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from llm_loop.core.autonomy_mandate import AutonomyMandateStore, progress_digest
from llm_loop.core.message import ToolResultStatus
from llm_loop.core.run_context import current_session_id
from llm_loop.core.tool_execution_journal import result_content_fingerprint
from llm_loop.introspection.goal import GoalStore
from llm_loop.introspection.plan_goal_gate import MAX_FOLLOWUP_ATTEMPTS
from llm_loop.introspection.task_center_projection import task_center_goal_detail
from llm_loop.introspection.task_store import TaskStore
from llm_loop.introspection.tools_goal import run_checkpoint_goal, run_get_goal
from llm_loop.web.autonomy_runtime import continuation_view, projection
from llm_loop.web.human_turn_queue import YIELD_CONTINUATION_ORIGIN, HumanTurnQueue
from llm_loop.web.plan_dispatch import confirm_plan, scope_token
from llm_loop.web.yield_continuation import AUTONOMY_CONTINUATION_MESSAGE

SID = "s-p1"


# ---------- REQ-READ-01 ----------


def test_checkpoint_evidence_refs_persisted_and_get_goal_owner_only(tmp_path: Path) -> None:
    audit = tmp_path / "audit"
    host = SimpleNamespace(audit_dir=str(audit), ctx=SimpleNamespace(task_evidence_verifier=None))
    token = current_session_id.set(SID)
    try:
        goal = GoalStore(audit).create("目标", session_id=SID)
        cp = run_checkpoint_goal(
            None,
            host,
            {
                "goal_id": goal.id,
                "what": "完成第一步",
                "next": "继续第二步 UNIQUE_NEXT",
                "path": "docs/x.md",
                "evidence": "本地测试通过",
                "evidence_refs": ["evidence://v1/ref-abc"],
            },
        )
        assert cp.status == ToolResultStatus.SUCCESS, cp.content
        bad = run_checkpoint_goal(
            None, host, {"goal_id": goal.id, "what": "x", "evidence_refs": ["http://bad"]}
        )
        assert bad.status == ToolResultStatus.FAILURE
        got = run_get_goal(None, host, {"goal_id": goal.id})
        text = got.content
        assert "继续第二步 UNIQUE_NEXT" in text
        assert "历史记录，不构成新授权" in text
        assert "证据引用（可回读）: evidence://v1/ref-abc" in text
        assert "docs/x.md" in text
        assert "task_frontier" in text and "task_state" in text
        # 跨会话只读：next 仍可见（同一 Goal 记录字段），证据引用不在原读取授权内 → 不展示
        foreign_token = current_session_id.set("s-other")
        try:
            foreign = run_get_goal(None, host, {"goal_id": goal.id})
        finally:
            current_session_id.reset(foreign_token)
        assert "继续第二步 UNIQUE_NEXT" in foreign.content
        assert "evidence://v1/ref-abc" not in foreign.content
    finally:
        current_session_id.reset(token)


def test_continuation_first_turn_reminder_after_read_fix(tmp_path: Path) -> None:
    """对照：默认续跑短指令不含具体 next（shadow/静态消息），故补一句按需读取提醒."""
    assert "get_goal" in AUTONOMY_CONTINUATION_MESSAGE
    assert "task_frontier" in AUTONOMY_CONTINUATION_MESSAGE
    assert "task_state" in AUTONOMY_CONTINUATION_MESSAGE
    assert "已具备足够事实时不重复查" in AUTONOMY_CONTINUATION_MESSAGE
    audit = tmp_path / "audit"
    token = current_session_id.set(SID)
    try:
        goal = GoalStore(audit).create("目标", session_id=SID)
        GoalStore(audit).checkpoint(goal.id, what="阶段", next_step="STEP2-MARKER")
        host = SimpleNamespace(audit_dir=str(audit), ctx=SimpleNamespace())
        assert "STEP2-MARKER" not in AUTONOMY_CONTINUATION_MESSAGE
        got = run_get_goal(None, host, {"goal_id": goal.id})
        assert "STEP2-MARKER" in got.content
    finally:
        current_session_id.reset(token)


# ---------- REQ-VIEW-01 ----------


class _Ev:
    def __init__(self, seq: int, type_: str, payload: dict) -> None:
        self.seq = seq
        self.type = type_
        self.payload = payload
        self.ts = ""


class _EvStore:
    enabled = True

    def __init__(self, root: Path) -> None:
        self._dir = str(root)
        self.events: list[_Ev] = []
        self.last_read_skipped = 0

    def append(self, sid: str, type_: str, payload: dict) -> _Ev:
        ev = _Ev(len(self.events) + 1, type_, dict(payload))
        self.events.append(ev)
        return ev

    def exists(self, sid: str) -> bool:
        return True

    def read(self, sid: str) -> list[_Ev]:
        return list(self.events)

    def read_matching(self, sid: str, predicate: Any) -> list[_Ev]:
        return [e for e in self.events if predicate(e)]

    def last_seq(self, sid: str) -> int:
        return len(self.events)


class _Queue:
    def __init__(self, items: list[dict] | None = None) -> None:
        self.items = list(items or [])

    def snapshot_items(self) -> list[dict]:
        return list(self.items)


def _goal_for(tmp_path: Path, sid: str) -> tuple[GoalStore, dict, str]:
    audit = tmp_path / "audit"
    store = GoalStore(audit)
    goal = store.create("目标", session_id=sid)
    row = store.get(goal.id)
    return store, row, GoalStore.generation_of(row)


def _handoff_payload(sid: str, gid: str, gen: str) -> dict:
    return {
        "session_id": sid,
        "goal_id": gid,
        "reason_codes": ["goal_unfinished"],
        "autonomy": {
            "status": "known",
            "goal_id": gid,
            "goal_generation": gen,
            "mandate_id": "m1",
        },
    }


def test_continuation_view_handoff_written_not_queued_matches_handoff_seq(
    tmp_path: Path,
) -> None:
    _store, goal, gen = _goal_for(tmp_path, SID)
    events = _EvStore(tmp_path / "events")
    handoff = events.append(SID, "run.yield_handoff", _handoff_payload(SID, goal["id"], gen))
    queue = _Queue()
    view = continuation_view(
        tmp_path / "audit",
        session_id=SID,
        goal=goal,
        queue=queue,
        event_store=events,
    )
    assert view == {
        "notice_code": "handoff_written_not_queued",
        "notice": "本轮结束，目标未完成。已记录接续，等待队列确认。",
    }
    # 队列里出现精确 handoff_seq 的接续项 → 不再提示未入队
    queue.items.append(
        {
            "session_id": SID,
            "origin": YIELD_CONTINUATION_ORIGIN,
            "status": "handoff_pending",
            "handoff": {"handoff_seq": handoff.seq},
        }
    )
    assert continuation_view(
        tmp_path / "audit", session_id=SID, goal=goal, queue=queue, event_store=events
    ) == {}
    # 不同 handoff_seq 的旧条目不算已排队
    other = _Queue(
        [
            {
                "session_id": SID,
                "origin": YIELD_CONTINUATION_ORIGIN,
                "status": "queued",
                "handoff": {"handoff_seq": handoff.seq + 7},
            }
        ]
    )
    assert continuation_view(
        tmp_path / "audit", session_id=SID, goal=goal, queue=other, event_store=events
    )["notice_code"] == "handoff_written_not_queued"


def test_continuation_view_completion_conflict_and_later_handoff(tmp_path: Path) -> None:
    _store, goal, gen = _goal_for(tmp_path, SID)
    events = _EvStore(tmp_path / "events")
    events.append(
        SID,
        "autonomy.goal_completion_conflict",
        {"session_id": SID, "goal_id": goal["id"], "goal_generation": gen},
    )
    view = continuation_view(
        tmp_path / "audit", session_id=SID, goal=goal, queue=_Queue(), event_store=events
    )
    assert view == {
        "notice_code": "completion_conflict",
        "notice": "目标仍在进行，完成状态写入冲突。尚未确认下一次接续。",
    }
    # 冲突后若成功写出交接（seq 更晚）且队列未确认 → 转为“已记录接续，等待队列确认”
    events.append(SID, "run.yield_handoff", _handoff_payload(SID, goal["id"], gen))
    view2 = continuation_view(
        tmp_path / "audit", session_id=SID, goal=goal, queue=_Queue(), event_store=events
    )
    assert view2["notice_code"] == "handoff_written_not_queued"
    # 队列不可读（None）时无法证明未入队 → 不渲染冲突/等待文案
    assert continuation_view(
        tmp_path / "audit", session_id=SID, goal=goal, queue=None, event_store=events
    ) == {}


def test_continuation_view_ignores_other_generation_and_continued_handoff(
    tmp_path: Path,
) -> None:
    _store, goal, gen = _goal_for(tmp_path, SID)
    events = _EvStore(tmp_path / "events")
    events.append(SID, "run.yield_handoff", _handoff_payload(SID, goal["id"], "other-gen"))
    assert continuation_view(
        tmp_path / "audit", session_id=SID, goal=goal, queue=_Queue(), event_store=events
    ) == {}
    events2 = _EvStore(tmp_path / "events2")
    handoff = events2.append(SID, "run.yield_handoff", _handoff_payload(SID, goal["id"], gen))
    assert continuation_view(
        tmp_path / "audit", session_id=SID, goal=goal, queue=_Queue(), event_store=events2
    )["notice_code"] == "handoff_written_not_queued"
    events2.append(SID, "run.yield_continuation", {"handoff_seq": handoff.seq})
    assert continuation_view(
        tmp_path / "audit", session_id=SID, goal=goal, queue=_Queue(), event_store=events2
    ) == {}
    # 跨会话 goal 不合并展示
    assert continuation_view(
        tmp_path / "audit", session_id="s-other", goal=goal, queue=_Queue(), event_store=events2
    ) == {}


def test_task_center_detail_includes_continuation_notice(tmp_path: Path) -> None:
    audit = tmp_path / "audit"
    _store, goal, gen = _goal_for(tmp_path, SID)
    events = _EvStore(tmp_path / "events")
    events.append(
        SID,
        "autonomy.goal_completion_conflict",
        {"session_id": SID, "goal_id": goal["id"], "goal_generation": gen},
    )
    detail = task_center_goal_detail(
        audit,
        goal["id"],
        allowed_session_ids={SID},
        queue=_Queue(),
        event_store=events,
    )
    assert detail is not None
    assert detail["continuation_notice_code"] == "completion_conflict"
    assert detail["continuation_notice"] == "目标仍在进行，完成状态写入冲突。尚未确认下一次接续。"


def test_autonomy_projection_ci_notice_and_goal_generation(tmp_path: Path) -> None:
    audit = tmp_path / "audit"
    _store, goal, gen = _goal_for(tmp_path, SID)
    mandate = AutonomyMandateStore(audit).issue(
        session_id=SID,
        goal_id=goal["id"],
        goal_generation=gen,
        issuer={"channel": "web", "entry": "chat", "human": True},
    )
    engine = SimpleNamespace(
        corrections=SimpleNamespace(audit_dir=str(audit)),
        runner=None,
        _event_store=_EvStore(tmp_path / "events"),
    )
    ci_queue = _Queue(
        [
            {
                "session_id": SID,
                "registered_ci_wait": {"job_id": "ci-job"},
                "status": "queued",
            }
        ]
    )
    row = projection(engine, ci_queue, SID)
    assert row is not None
    assert row["goal_generation"] == gen
    assert row["state"] == "waiting" and row["reason"] == "ci"
    assert row["notice_code"] == "ci_wait"
    assert row["notice"] == "已提交检查，正在等待 CI 回执。"
    assert row["mandate_id"] == mandate["mandate_id"]


def _task(i: int, sid: str, deps: tuple[str, ...] = ()) -> dict:
    return {
        "id": f"T{i}",
        "title": f"task {i}",
        "instruction": f"check {i}",
        "acceptance": [f"evidence {i}"],
        "depends_on": list(deps),
        "target_session": sid,
    }


def test_task_center_followup_exhausted_uses_attempt_not_next_due(tmp_path: Path, monkeypatch) -> None:
    metas = {
        sid: SimpleNamespace(session_id=sid, title=sid, status="active", origin_channel="web")
        for sid in ("owner", "a")
    }
    store = SimpleNamespace(
        root=tmp_path / "sessions",
        list_sessions=lambda **kw: list(metas.values()),
        get_meta=metas.get,
        management_lease=lambda sid: nullcontext(),
    )
    engine = SimpleNamespace(
        session=store,
        workspace_root=str(tmp_path),
        _workspace_epoch=1,
        workspace_snapshot=nullcontext,
        settings=SimpleNamespace(
            data_dir=str(tmp_path),
            coordinator_light_role="orchestrator",
            coordinator_light_token="configured",
        ),
    )
    parent = confirm_plan(engine, "2" * 32, "overall", [_task(1, "a")], scope_token(engine))
    goals = GoalStore(tmp_path / "audit")
    scope = parent["dispatch_binding"]["scope"]
    gen = GoalStore.generation_of(parent)
    child_id = parent["id"] + "-T1"
    queue = HumanTurnQueue(tmp_path, workspace_scope=str(tmp_path))

    def detail() -> dict:
        found = task_center_goal_detail(
            tmp_path / "audit",
            parent["id"],
            allowed_session_ids={"owner", "a"},
            plan_scope=scope,
            queue=queue,
        )
        assert found is not None
        return found

    def detail_row() -> dict:
        return detail()["dispatch_plan"][0]

    assert detail()["followup_limit"] == MAX_FOLLOWUP_ATTEMPTS
    for n in (1, 2):
        assert goals.mark_plan_followup(
            parent["id"], child_id, scope=scope, generation=gen, desired_attempt=n
        ) == n
    row2 = detail_row()
    assert row2["followup_attempt"] == 2
    assert row2["followup_exhausted"] is False
    assert goals.mark_plan_followup(
        parent["id"], child_id, scope=scope, generation=gen, desired_attempt=3
    ) == 3
    row3 = detail_row()
    assert row3["followup_attempt"] == 3
    assert row3["followup_exhausted"] is True
    assert row3["next_due"] is None  # 次数耗尽按 attempt 判定，不靠 next_due 为空
    # 上限来自后端唯一常量：常量变化时投影字段/判定跟随（前端不再硬编码 3）
    import llm_loop.introspection.task_center_projection as tcp

    monkeypatch.setattr(tcp, "MAX_FOLLOWUP_ATTEMPTS", 4)
    detail4 = detail()
    assert detail4["followup_limit"] == 4
    assert detail4["dispatch_plan"][0]["followup_exhausted"] is False


# ---------- REQ-PROGRESS-01 ----------


def _progress_env(tmp_path: Path) -> tuple[Path, str, _EvStore, str]:
    audit = tmp_path / "audit"
    goal = GoalStore(audit).create("进度目标", session_id=SID)
    tasks = TaskStore(audit)
    task = tasks.create(goal.id, "t1", acceptance=["a"])
    tasks.update(goal.id, task.task_id, status="in_progress")
    events = _EvStore(tmp_path / "events")
    return audit, goal.id, events, task.task_id


def _append_tool_execution(
    events: _EvStore,
    *,
    execution_id: str,
    tool_name: str,
    args_sha256: str,
    status: str,
    content_fp: str,
    round_no: int = 1,
    generation: str = "gen-1",
) -> None:
    events.append(
        SID,
        "tool.execution.declared",
        {
            "execution_id": execution_id,
            "tool_name": tool_name,
            "args_sha256": args_sha256,
            "round": round_no,
            "origin_run_generation": generation,
        },
    )
    events.append(
        SID,
        "tool.execution.receipt_committed",
        {
            "execution_id": execution_id,
            "tool_name": tool_name,
            "result_status": status,
            "result_content_sha256": content_fp,
            "round": round_no,
            "origin_run_generation": generation,
        },
    )


def test_progress_digest_ignores_same_checkpoint_and_duplicate_tool_result(
    tmp_path: Path,
) -> None:
    audit, gid, events, tid = _progress_env(tmp_path)
    GoalStore(audit).checkpoint(gid, what="同一里程碑", evidence="e", path="p", next_step="n")
    fp = result_content_fingerprint(
        SimpleNamespace(content="结果 A", status=ToolResultStatus.SUCCESS, metadata={})
    )
    _append_tool_execution(
        events,
        execution_id="exec-1",
        tool_name="read_file",
        args_sha256="args1",
        status="success",
        content_fp=fp,
    )
    base = progress_digest(audit, SID, event_store=events)
    assert base is not None
    # 同内容检查点再次追加（ts/version/条数变了，内容没变）→ 不算进展
    GoalStore(audit).checkpoint(gid, what="同一里程碑", evidence="e", path="p", next_step="n")
    assert progress_digest(audit, SID, event_store=events) == base
    # 同参同结果、不同执行 ID/代次/轮次 → 不算进展
    _append_tool_execution(
        events,
        execution_id="exec-2",
        tool_name="read_file",
        args_sha256="args1",
        status="success",
        content_fp=fp,
        round_no=2,
        generation="gen-2",
    )
    assert progress_digest(audit, SID, event_store=events) == base
    # 重复失败（即使结果内容不同）→ 不算进展
    fail_fp = result_content_fingerprint(
        SimpleNamespace(content="失败详情 X", status=ToolResultStatus.FAILURE, metadata={})
    )
    _append_tool_execution(
        events,
        execution_id="exec-3",
        tool_name="read_file",
        args_sha256="args1",
        status="failure",
        content_fp=fail_fp,
    )
    assert progress_digest(audit, SID, event_store=events) == base
    # 同参新结果（成功）→ 真实推进，摘要变化
    new_fp = result_content_fingerprint(
        SimpleNamespace(content="结果 B", status=ToolResultStatus.SUCCESS, metadata={})
    )
    _append_tool_execution(
        events,
        execution_id="exec-4",
        tool_name="read_file",
        args_sha256="args1",
        status="success",
        content_fp=new_fp,
    )
    assert progress_digest(audit, SID, event_store=events) != base
    # 旧记录（无稳定内容指纹字段）→ 不伪装进展
    before_legacy = progress_digest(audit, SID, event_store=events)
    events.append(
        SID,
        "tool.execution.receipt_committed",
        {"execution_id": "legacy-1", "tool_name": "read_file", "result_state_sha256": "deadbeef"},
    )
    events.append(
        SID,
        "tool.execution.receipt_committed",
        {"execution_id": "legacy-2", "tool_name": "read_file", "result_state_sha256": "cafebabe"},
    )
    assert progress_digest(audit, SID, event_store=events) == before_legacy
    # 任务状态变化 → 摘要变化
    TaskStore(audit).update(gid, tid, status="done")
    assert progress_digest(audit, SID, event_store=events) != before_legacy


def test_result_fingerprint_ignores_countdown_but_changes_on_terminal_content() -> None:
    wait_a = SimpleNamespace(
        content="状态 running，elapsed 12s，remaining 48s，累计 12秒",
        status=ToolResultStatus.SUCCESS,
        metadata={},
    )
    wait_b = SimpleNamespace(
        content="状态 running，elapsed 30s，remaining 30s，累计 30秒",
        status=ToolResultStatus.SUCCESS,
        metadata={},
    )
    assert result_content_fingerprint(wait_a) == result_content_fingerprint(wait_b)
    done = SimpleNamespace(
        content="状态 completed，elapsed 31s", status=ToolResultStatus.SUCCESS, metadata={}
    )
    assert result_content_fingerprint(done) != result_content_fingerprint(wait_a)
    explicit = SimpleNamespace(
        content="x", status=ToolResultStatus.SUCCESS, metadata={"result_fingerprint": "tool-fp"}
    )
    assert result_content_fingerprint(explicit) == "tool-fp"


def test_progress_digest_tracks_job_state_not_time(tmp_path: Path, monkeypatch) -> None:
    audit, _gid, events, _tid = _progress_env(tmp_path)
    from llm_loop.tools.builtin.job_registry import JobRegistry

    rows = {
        "value": [
            {
                "job_id": "job-1",
                "state": "running",
                "cancel_requested": False,
                "elapsed_s": 1,
            }
        ]
    }
    monkeypatch.setattr(
        JobRegistry, "snapshots_for_session", lambda self, sid: tuple(rows["value"])
    )
    base = progress_digest(audit, SID, event_store=events)
    rows["value"] = [
        {
            "job_id": "job-1",
            "state": "running",
            "cancel_requested": False,
            "elapsed_s": 99,
            "updated_at": "t2",
        }
    ]
    assert progress_digest(audit, SID, event_store=events) == base  # 倒计时/时间戳不算进展
    rows["value"] = [
        {
            "job_id": "job-1",
            "state": "completed",
            "cancel_requested": False,
            "elapsed_s": 100,
        }
    ]
    assert progress_digest(audit, SID, event_store=events) != base  # 真实终态迁移=进展


def _legacy_digest(audit: Path, sid: str, gid: str, events: _EvStore) -> str:
    goal = GoalStore(audit).get(prefer_session_id=sid, strict_session=True)
    tasks = TaskStore(audit).list_for_goal(gid)
    rows = sorted(
        f"{t.task_id}:{t.status}:{t.evidence_verification_status}" for t in tasks
    )
    settled = sum(1 for e in events.events if e.type == "tool.execution.receipt_committed")
    parts = {
        "goal_id": gid,
        "goal_version": GoalStore.version_of(goal),
        "goal_status": goal["status"],
        "checkpoints": len(goal.get("checkpoints") or []),
        "tasks": rows,
        "settled_tool_count": settled,
    }
    raw = json.dumps(parts, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def test_progress_record_replay_compares_legacy_and_new_judgment(tmp_path: Path) -> None:
    audit, gid, events, _tid = _progress_env(tmp_path)
    GoalStore(audit).checkpoint(gid, what="同一里程碑", next_step="n")
    fp = result_content_fingerprint(
        SimpleNamespace(content="结果 A", status=ToolResultStatus.SUCCESS, metadata={})
    )
    _append_tool_execution(
        events,
        execution_id="e1",
        tool_name="read_file",
        args_sha256="a1",
        status="success",
        content_fp=fp,
    )
    new0 = progress_digest(audit, SID, event_store=events)
    old0 = _legacy_digest(audit, SID, gid, events)
    # 机械活动：同内容检查点 + 同参同结果（新执行 ID/代次）→ 旧判据视为进展，新判据不变
    GoalStore(audit).checkpoint(gid, what="同一里程碑", next_step="n")
    _append_tool_execution(
        events,
        execution_id="e2",
        tool_name="read_file",
        args_sha256="a1",
        status="success",
        content_fp=fp,
        round_no=2,
        generation="gen-2",
    )
    old1 = _legacy_digest(audit, SID, gid, events)
    new1 = progress_digest(audit, SID, event_store=events)
    assert old1 != old0, "legacy digest treated mechanical activity as progress"
    assert new1 == new0
    # 真实推进（同参新结果）→ 新摘要变化
    fp2 = result_content_fingerprint(
        SimpleNamespace(content="结果 B", status=ToolResultStatus.SUCCESS, metadata={})
    )
    _append_tool_execution(
        events,
        execution_id="e3",
        tool_name="read_file",
        args_sha256="a1",
        status="success",
        content_fp=fp2,
    )
    assert progress_digest(audit, SID, event_store=events) != new1

