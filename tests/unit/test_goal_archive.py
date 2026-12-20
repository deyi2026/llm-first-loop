"""DESIGN-20261220-goal-blocked-archive-v1: Goal 状态机 blocked → archived 归档出口.

正例（放行）: blocked→archived 落账字段/幂等/工具层/任务中心投影/跨 goal 依赖/
语义状态墓碑/autonomy reconcile/restart guard。
反例（应拦输入，RULE-AI-35）: active→archived、complete→archived、archived→其它、
空 reason、非 owner 会话、expected_version CAS、既有 complete 门禁未放宽。
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from llm_loop.cognitive.state import SemanticStateStore, StateEnvelope, rebuild_state
from llm_loop.core.autonomy_ledger import AutonomyMandateStore
from llm_loop.core.history import _persist_semantic_state
from llm_loop.core.message import ToolResultStatus
from llm_loop.core.run_context import current_session_id as _sid
from llm_loop.feishu.restart_guard import RestartGuardService
from llm_loop.introspection.goal import GoalStore, GoalVersionConflictError
from llm_loop.introspection.task_center_projection import (
    list_task_center_goals,
    task_center_goal_detail,
)
from llm_loop.introspection.task_store import TaskStore
from llm_loop.introspection.tools_goal import run_get_goal, run_update_goal

SID = "s-arch"


@pytest.fixture(autouse=True)
def _bind_session():
    token = _sid.set(SID)
    yield
    _sid.reset(token)


def _host(tmp_path):
    return SimpleNamespace(audit_dir=str(tmp_path), ctx=SimpleNamespace(), session_id=SID)


def _blocked_goal(tmp_path, *, title="归档测试目标", session=SID, spec_change_ref=""):
    store = GoalStore(str(tmp_path))
    g = store.create(title, session_id=session, spec_change_ref=spec_change_ref)
    store.update(g.id, "blocked", reason="外部依赖未就绪")
    return store, g.id


def _archived_goal(tmp_path, *, title="已归档目标", reason="重复登记，依据 GOAL-other"):
    store, gid = _blocked_goal(tmp_path, title=title)
    store.update(gid, "archived", reason=reason)
    return store, gid


# ── 正例: store 层 ──────────────────────────────────────────────────────


def test_blocked_to_archived_sets_fields_and_preserves_blocked_reason(tmp_path):
    store = GoalStore(str(tmp_path))
    g = store.create("归档字段", session_id=SID)
    store.checkpoint(g.id, what="里程碑", evidence="e", path="p", next_step="n")
    blocked = store.update(g.id, "blocked", reason="等待外部评审")
    version_before = blocked["version"]

    archived = store.update(g.id, "archived", reason="外部评审取消，结束跟踪")
    assert archived["status"] == "archived"
    assert archived["archived_at"]
    assert archived["archive_reason"] == "外部评审取消，结束跟踪"
    assert archived["blocked_reason"] == "等待外部评审"  # 原阻塞事实保留
    assert archived["completed_at"] == ""  # 不伪称完成
    assert archived["version"] == version_before + 1
    assert len(archived["checkpoints"]) == 1
    assert store.get(g.id)["status"] == "archived"


def test_archived_repeat_is_idempotent_without_rewrite(tmp_path):
    store = GoalStore(str(tmp_path))
    g = store.create("归档幂等", session_id=SID)
    store.update(g.id, "blocked", reason="阻塞")
    first = store.update(g.id, "archived", reason="第一次依据")
    again = store.update(g.id, "archived", reason="不应覆盖")
    assert again["status"] == "archived"
    assert again["version"] == first["version"]
    assert again["updated_at"] == first["updated_at"]
    assert again["archive_reason"] == "第一次依据"


def test_blocked_to_archived_expected_version_conflict(tmp_path):
    store, gid = _blocked_goal(tmp_path)
    current = store.get(gid)
    with pytest.raises(GoalVersionConflictError):
        store.update(gid, "archived", reason="归档", expected_version=current["version"] + 5)
    assert store.get(gid)["status"] == "blocked"


# ── 反例: store 层确定性拒绝（应拦输入实测） ─────────────────────────────


def test_active_to_archived_rejected_by_store(tmp_path):
    store = GoalStore(str(tmp_path))
    g = store.create("active 不可归档", session_id=SID)
    with pytest.raises(ValueError, match="blocked → archived"):
        store.update(g.id, "archived", reason="不应生效")
    assert store.get(g.id)["status"] == "active"
    assert store.get(g.id).get("archived_at", "") == ""


def test_complete_to_archived_rejected_by_store(tmp_path):
    store = GoalStore(str(tmp_path))
    g = store.create("complete 不可归档", session_id=SID)
    store.update(g.id, "complete")
    with pytest.raises(ValueError):
        store.update(g.id, "archived", reason="不应生效")
    assert store.get(g.id)["status"] == "complete"


def test_archived_terminal_cannot_transition(tmp_path):
    store, gid = _archived_goal(tmp_path)
    for target in ("complete", "blocked"):
        with pytest.raises(ValueError):
            store.update(gid, target, reason="不应生效")
    assert store.get(gid)["status"] == "archived"


def test_blocked_to_archived_requires_reason(tmp_path):
    store, gid = _blocked_goal(tmp_path)
    with pytest.raises(ValueError, match="archived 必须提供非空 reason"):
        store.update(gid, "archived", reason="   ")
    assert store.get(gid)["status"] == "blocked"


# ── 反例/正例: 工具层 update_goal + archive_gate ──────────────────────────


def test_update_goal_tool_archives_blocked_and_get_goal_shows_archive(tmp_path):
    host = _host(tmp_path)
    _, gid = _blocked_goal(tmp_path)
    result = run_update_goal(None, host, {"goal_id": gid, "status": "archived", "reason": "已交接给 GOAL-new"})
    assert result.status == ToolResultStatus.SUCCESS
    assert "→ archived" in result.content
    got = run_get_goal(None, host, {"goal_id": gid})
    assert got.status == ToolResultStatus.SUCCESS
    assert "状态: archived" in got.content
    assert "归档:" in got.content and "已交接给 GOAL-new" in got.content


def test_update_goal_tool_active_archived_rejected_archive_requires_blocked(tmp_path):
    host = _host(tmp_path)
    store = GoalStore(str(tmp_path))
    g = store.create("active 目标", session_id=SID)
    result = run_update_goal(None, host, {"goal_id": g.id, "status": "archived", "reason": "不应生效"})
    assert result.status == ToolResultStatus.BLOCKED
    assert "reason_code=archive_requires_blocked" in result.content
    assert store.get(g.id)["status"] == "active"


def test_update_goal_tool_complete_archived_rejected(tmp_path):
    host = _host(tmp_path)
    store = GoalStore(str(tmp_path))
    g = store.create("complete 目标", session_id=SID)
    store.update(g.id, "complete")
    result = run_update_goal(None, host, {"goal_id": g.id, "status": "archived", "reason": "不应生效"})
    assert result.status == ToolResultStatus.BLOCKED
    assert "reason_code=archive_requires_blocked" in result.content
    assert store.get(g.id)["status"] == "complete"


def test_update_goal_tool_archived_requires_nonempty_reason(tmp_path):
    host = _host(tmp_path)
    store, gid = _blocked_goal(tmp_path)
    result = run_update_goal(None, host, {"goal_id": gid, "status": "archived", "reason": "  "})
    assert result.status == ToolResultStatus.BLOCKED
    assert "reason_code=archive_reason_missing" in result.content
    assert store.get(gid)["status"] == "blocked"


def test_update_goal_tool_non_owner_archived_denied(tmp_path):
    host = _host(tmp_path)
    store, gid = _blocked_goal(tmp_path, session="other-owner")
    result = run_update_goal(None, host, {"goal_id": gid, "status": "archived", "reason": "跨会话"})
    assert result.status == ToolResultStatus.FAILURE
    assert "cross_session_write_denied" in result.content
    assert store.get(gid)["status"] == "blocked"


def test_update_goal_tool_archived_bypasses_complete_gates(tmp_path):
    """归档不走 complete 证据门/spec_archive/REQ 门：open 任务 + 未声明 spec 也可归档。"""
    host = _host(tmp_path)
    store = GoalStore(str(tmp_path))
    g = store.create("带 open 任务的阻塞目标", session_id=SID, spec_change_ref=".codeartsdoer/specs/x/")
    TaskStore(str(tmp_path)).create(g.id, "尚未完成的任务", acceptance=["验收"], evidence_required=True)
    store.update(g.id, "blocked", reason="外部阻塞")
    result = run_update_goal(None, host, {"goal_id": g.id, "status": "archived", "reason": "结束跟踪"})
    assert result.status == ToolResultStatus.SUCCESS
    assert store.get(g.id)["status"] == "archived"


def test_archived_goal_still_rejects_task_mutation(tmp_path):
    host = _host(tmp_path)
    _, gid = _archived_goal(tmp_path)
    from llm_loop.introspection.tools_task import run_task_create

    res = run_task_create(None, host, {"goal_id": gid, "title": "x", "acceptance": ["a"]})
    assert res.status == ToolResultStatus.FAILURE
    assert "非 active" in res.content


# ── 既有 complete 门禁不变（回归） ───────────────────────────────────────


def test_complete_gate_semantics_unchanged(tmp_path):
    host = _host(tmp_path)
    store = GoalStore(str(tmp_path))
    g = store.create("complete 门回归", session_id=SID)
    TaskStore(str(tmp_path)).create(g.id, "open 任务", acceptance=["x"], evidence_required=True)
    res = run_update_goal(None, host, {"goal_id": g.id, "status": "complete"})
    assert res.status == ToolResultStatus.FAILURE
    assert "[收口拒绝]" in res.content
    assert store.get(g.id)["status"] == "active"

    g2 = store.create("空图证据门回归", session_id=SID)
    res2 = run_update_goal(None, host, {"goal_id": g2.id, "status": "complete"})
    assert res2.status == ToolResultStatus.BLOCKED
    assert "reason_code=no_finality_evidence" in res2.content
    assert store.get(g2.id)["status"] == "active"


# ── 消费者: 任务中心投影 ──────────────────────────────────────────────────


def test_task_center_projection_filters_and_summarizes_archived(tmp_path):
    _, gid = _archived_goal(tmp_path)
    page = list_task_center_goals(tmp_path, allowed_session_ids={SID}, status="archived")
    assert page["available"] is True
    assert page["visible_count"] == 1
    row = page["goals"][0]
    assert row["goal_id"] == gid
    assert row["status"] == "archived"
    assert row["archive_reason"]
    assert row["archived_at"]
    assert list_task_center_goals(tmp_path, allowed_session_ids={SID}, status="active")["visible_count"] == 0
    detail = task_center_goal_detail(tmp_path, gid, allowed_session_ids={SID})
    assert detail["status"] == "archived" and detail["archive_reason"]
    with pytest.raises(ValueError):
        list_task_center_goals(tmp_path, allowed_session_ids={SID}, status="bogus")


# ── 消费者: 跨 Goal 依赖（archived → upstream aborted） ───────────────────


def test_cross_goal_dependency_treats_archived_upstream_as_aborted(tmp_path):
    store = GoalStore(str(tmp_path))
    upstream = store.create("上游 blocked", session_id=SID)
    store.update(upstream.id, "blocked", reason="阻塞")
    store.update(upstream.id, "archived", reason="归档结束")
    downstream = store.create("下游等待者", session_id=SID)
    ts = TaskStore(str(tmp_path))
    task = ts.create(downstream.id, "等上游", acceptance=["ok"], blocked_by_goals=[upstream.id])
    fr = ts.compute_frontier(downstream.id)
    assert fr["waiting_cross_goal"] == []
    assert [x.task_id for x in fr["blocked"]] == [task.task_id]
    assert fr["blocked_upstream"][0]["reason_code"] == "upstream_goal_aborted"


# ── 消费者: 语义状态 / 历史墓碑 / autonomy / restart guard ──────────────────


def test_rebuild_state_treats_archived_as_terminal():
    assert rebuild_state({"status": "archived", "objective": "x", "checkpoints": []}) is None


def test_history_tombstone_for_archived_goal(tmp_path):
    audit = tmp_path / "audit"
    store = GoalStore(audit)
    g = store.create("墓碑测试", session_id="s-tomb")
    store.checkpoint(g.id, what="里程碑", evidence="e", path="p", next_step="n")
    assert _persist_semantic_state("s-tomb", data_dir=str(tmp_path)) is True
    store.update(g.id, "blocked", reason="阻塞")
    store.update(g.id, "archived", reason="归档")
    assert _persist_semantic_state("s-tomb", data_dir=str(tmp_path)) is False
    loaded = SemanticStateStore(audit).load("s-tomb")
    assert isinstance(loaded, StateEnvelope)
    assert loaded.tombstone is not None
    assert loaded.tombstone.reason == "goal_archived"


def test_autonomy_reconcile_blocks_active_mandate_for_archived_goal(tmp_path):
    audit = tmp_path / "audit"
    store = GoalStore(audit)
    g = store.create("自主授权归档", session_id="s-auto")
    gen = GoalStore.generation_of(g.to_dict())
    ledger = AutonomyMandateStore(audit)
    mandate = ledger.issue(
        session_id="s-auto", goal_id=g.id, goal_generation=gen,
        issuer={"channel": "web", "entry": "chat", "human": True},
    )
    store.update(g.id, "blocked", reason="阻塞")
    # blocked 会 reconcile 掉 active mandate；重新签发以验证 archived 分支本身。
    mandate2 = ledger.issue(
        session_id="s-auto", goal_id=g.id, goal_generation=gen,
        issuer={"channel": "web", "entry": "chat", "human": True},
    )
    store.update(g.id, "archived", reason="归档")
    current = ledger.get(mandate2["mandate_id"])
    assert current is not None
    assert current["status"] == "blocked"
    assert current["status_reason"] == "goal_archived"
    assert ledger.get(mandate["mandate_id"])["status"] == "blocked"


def test_restart_guard_denies_archived_goal(tmp_path):
    audit = tmp_path / "audit"
    store = GoalStore(audit)
    g = store.create("重启守卫归档", session_id=SID)
    store.update(g.id, "blocked", reason="阻塞")
    store.update(g.id, "archived", reason="归档")
    guard = RestartGuardService(SimpleNamespace(settings=SimpleNamespace(audit_dir=str(audit))))
    verdict = guard.check_restart(SID)
    assert verdict.kind == "deny"
    assert verdict.goal_id == g.id
    assert guard._recheck_completed(g.id) is True  # noqa: SLF001 — 授权时刻终态复核


# ── 设计评审 P1-1 / P2 补测: dispatch plan 不可归档 / 工具层幂等 / 缺 audit_dir ──


def _dispatch_plan_goal(store: GoalStore) -> str:
    gid = "GOAL-PLAN-" + "a" * 32
    store.create_dispatch_goal(
        gid,
        "聚合计划",
        "",
        binding={"kind": "plan", "acceptance_mode": "confirmed_graph", "tasks": [{"id": "T1"}], "scope": {}},
    )
    return gid


def test_dispatch_plan_not_archivable_store_and_tool(tmp_path):
    from llm_loop.introspection.goal_gates import archive_gate

    store = GoalStore(str(tmp_path))
    gid = _dispatch_plan_goal(store)
    # 聚合计划即使被置为 blocked，也不可归档（store 层硬拒）
    store.update(gid, "blocked", reason="x")
    with pytest.raises(ValueError, match="aggregate_plan_not_archivable"):
        store.update(gid, "archived", reason="x")
    row = store.get(gid)
    assert row["status"] == "blocked"
    # archive_gate 直接调用（防御纵深）→ archive_dispatch_plan_not_allowed
    gate = archive_gate(_host(tmp_path), gid, {"status": "archived", "reason": "x"}, row)
    assert gate is not None and gate.status == ToolResultStatus.BLOCKED
    assert "archive_dispatch_plan_not_allowed" in gate.content
    # 工具层：既有写权限门先拒绝（总体计划不是会话 Goal）
    res = run_update_goal(None, _host(tmp_path), {"goal_id": gid, "status": "archived", "reason": "x"})
    assert res.status == ToolResultStatus.FAILURE
    assert "总体计划" in res.content
    assert store.get(gid)["status"] == "blocked"


def test_update_goal_tool_archived_repeat_is_idempotent(tmp_path):
    host = _host(tmp_path)
    store, gid = _archived_goal(tmp_path)
    before = store.get(gid)
    again = run_update_goal(None, host, {"goal_id": gid, "status": "archived", "reason": "再次提交"})
    assert again.status == ToolResultStatus.SUCCESS
    after = store.get(gid)
    assert after["version"] == before["version"]
    assert after["archive_reason"] == before["archive_reason"]


def test_archive_gate_fail_closed_without_audit_dir():
    from llm_loop.introspection.goal_gates import archive_gate

    gate = archive_gate(SimpleNamespace(audit_dir=""), "GOAL-x", {"status": "archived", "reason": "x"})
    assert gate is not None and gate.status == ToolResultStatus.BLOCKED
    assert "archive_probe_unavailable" in gate.content
