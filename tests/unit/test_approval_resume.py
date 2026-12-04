# 审批→接续（P0-C 依赖事件收口）真实回归：
# 真实隔离 GoalStore（active goal）+ EscalationStore（受管等待登记 + 真实
# token 有效期 + HMAC sig）+ HumanTurnQueue + 单一可信唤醒 helper +
# server-fallback 专用 claim 保护 + token 过期/篡改/无归属不接续。
import json
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from llm_loop.core.run_context import (
    current_run_generation,
    current_session_id,
    current_workspace_root,
)
from llm_loop.introspection.goal import GoalStore
from llm_loop.tools.builtin.escalation import EscalationWaitTool
from llm_loop.tools.escalation import EscalationStore, resume_enqueue_once
from llm_loop.web.human_turn_queue import HumanTurnQueue
from llm_loop.web.queue_recovery import QueueServerFallback


def _store(tmp_path):
    audit = Path(tmp_path) / "audit"
    return EscalationStore(str(audit / "escalation_requests.json"),
                           goal_identity_getter=GoalStore(audit).active_identity)


def _queue(tmp_path):
    return HumanTurnQueue(str(tmp_path), workspace_scope=str(tmp_path))


def _engine(tmp_path):
    return SimpleNamespace(settings=SimpleNamespace(data_dir=str(tmp_path)))


def _goal(tmp_path, sid="owner-1"):
    """创建真实 active Goal 并返回 goal_id（owner 会话的受管等待目标）。"""
    goals = GoalStore(Path(tmp_path) / "audit")
    goal = goals.create("origin objective", sid)
    return goal.id


@contextmanager
def _owner_context(tmp_path, sid="owner-1"):
    tokens = [(current_session_id, current_session_id.set(sid)),
              (current_workspace_root, current_workspace_root.set(str(tmp_path))),
              (current_run_generation, current_run_generation.set("real-owner-run"))]
    try:
        yield
    finally:
        for var, token in reversed(tokens):
            var.reset(token)


def _managed_request(tmp_path, store):
    with _owner_context(tmp_path):
        rec = store.create(tool_name="execute_command", command="true", justification="j",
                           session_id="owner-1", requested_by="ai")
        # The production wait tool, not a test-only ledger write, registers
        # the timed-out pending wait before the human approval arrives.
        result = EscalationWaitTool(store).execute(request_id=rec["id"], timeout_s=1)
        assert "已登记原 Goal 的审批接续" in result.content
    return rec


def _approve(store, rec, *, decided_at="2026-12-01T16:00:00+00:00",
             token_expires_at="2026-12-01T18:00:00+00:00"):
    path = Path(store._path)
    data = json.loads(path.read_text())
    for r in data:
        if r.get("id") == rec["id"]:
            r["status"] = "approved"
            r["decision"] = "approved"
            r["decided_by"] = "human"
            r["decided_at"] = decided_at
            r["token_expires_at"] = token_expires_at
    path.write_text(json.dumps(data, ensure_ascii=False))
    return store.get(rec["id"])


def test_unrelated_owner_without_managed_binding_is_held(tmp_path):
    store = _store(tmp_path)
    queue = _queue(tmp_path)
    rec = store.create(tool_name="execute_command", command="true", justification="j",
                       session_id="stranger", requested_by="ai")
    _approve(store, rec)
    result = resume_enqueue_once(store, queue, store.get(rec["id"]), audit_dir=str(tmp_path / "audit"))
    # 无受管等待登记（缺 origin_goal_id）→ 精确原因，不是签名兜底。
    assert result == "held:not_managed_or_expired"
    assert queue.snapshot_items() == []


def test_managed_approval_wakes_owner_once(tmp_path):
    store = _store(tmp_path)
    queue = _queue(tmp_path)
    goal_id = _goal(tmp_path, "owner-1")
    engine = _engine(tmp_path)
    # 受管等待登记走 create 签名通道（origin_goal_id 签名覆盖，生产同语义）；
    # decide 重签并铸造 token。绕过签名直接改文件会触发 _sig_unverified
    # fail-closed（正确行为，见 tampered 用例）。
    rec = _managed_request(tmp_path, store)
    store.decide(rec["id"], "approved", decided_by="human")
    assert store.get(rec["id"])["managed_wait"]["goal_id"] == goal_id
    fb = QueueServerFallback(engine=engine, hq=queue)
    pokes = []
    fb.poke_session = pokes.append
    # poke 是调用方（routes/recovery tick）职责；helper 只负责入队幂等。
    result = resume_enqueue_once(store, queue, store.get(rec["id"]), audit_dir=str(tmp_path / "audit"))
    assert result == "enqueued"
    items = [it for it in queue.snapshot_items() if it.get("origin") == "escalation_resume"]
    assert len(items) == 1 and items[0]["origin_operation_id"] == rec["id"]
    assert "不含执行授权" in items[0]["message"]
    pokes.clear()
    assert resume_enqueue_once(store, queue, store.get(rec["id"]), audit_dir=str(tmp_path / "audit")) == "duplicate"
    assert pokes == []


def test_expired_token_not_resumed(tmp_path):
    store = _store(tmp_path)
    queue = _queue(tmp_path)
    goal_id = _goal(tmp_path, "owner-1")
    rec = store.create(tool_name="execute_command", command="true", justification="j",
                       session_id="owner-1", requested_by="ai")
    path = Path(store._path)
    data = json.loads(path.read_text())
    for r in data:
        if r.get("id") == rec["id"]:
            r["origin_goal_id"] = goal_id
    path.write_text(json.dumps(data, ensure_ascii=False))
    _approve(store, rec, decided_at="2020-01-01T00:00:00+00:00",
             token_expires_at="2020-01-01T00:10:00+00:00")
    result = resume_enqueue_once(store, queue, store.get(rec["id"]), audit_dir=str(tmp_path / "audit"))
    assert result.startswith("held:")
    assert queue.snapshot_items() == []


def test_sig_tampered_session_change_fails_closed(tmp_path):
    store = _store(tmp_path)
    queue = _queue(tmp_path)
    goal_id = _goal(tmp_path, "owner-1")
    rec = store.create(tool_name="execute_command", command="true", justification="j",
                       session_id="owner-1", requested_by="ai")
    path = Path(store._path)
    data = json.loads(path.read_text())
    for r in data:
        if r.get("id") == rec["id"]:
            r["origin_goal_id"] = goal_id
    path.write_text(json.dumps(data, ensure_ascii=False))
    _approve(store, rec)
    data = json.loads(path.read_text())
    for r in data:
        if r.get("id") == rec["id"]:
            r["session_id"] = "attacker"
    path.write_text(json.dumps(data, ensure_ascii=False))
    result = resume_enqueue_once(store, queue, store.get(rec["id"]), audit_dir=str(tmp_path / "audit"))
    assert result.startswith("held:")
    assert queue.snapshot_items() == []


def test_recovery_tick_enqueues_once(tmp_path):
    store = _store(tmp_path)
    queue = _queue(tmp_path)
    goal_id = _goal(tmp_path, "owner-1")
    engine = _engine(tmp_path)
    # 受管等待登记走 create 签名通道（origin_goal_id 签名覆盖，生产同语义）；
    # decide 重签并铸造 token。绕过签名直接改文件会触发 _sig_unverified
    # fail-closed（正确行为，见 tampered 用例）。
    rec = _managed_request(tmp_path, store)
    store.decide(rec["id"], "approved", decided_by="human")
    assert store.get(rec["id"])["managed_wait"]["goal_id"] == goal_id
    fb = QueueServerFallback(engine=engine, hq=queue)
    pokes = []
    fb.poke_session = pokes.append
    fb._settle_approval_resumes(engine.settings)
    items = [it for it in queue.snapshot_items() if it.get("origin") == "escalation_resume"]
    assert len(items) == 1
    assert pokes == ["owner-1"]
    pokes.clear()
    fb._settle_approval_resumes(SimpleNamespace(data_dir=str(tmp_path)))
    assert len([it for it in queue.snapshot_items() if it.get("origin") == "escalation_resume"]) == 1
    assert pokes == []


def test_wait_rejects_other_session_and_workspace(tmp_path):
    store = _store(tmp_path)
    _goal(tmp_path)
    with _owner_context(tmp_path):
        rec = store.create(tool_name="execute_command", command="true", justification="j",
                           session_id="owner-1", requested_by="ai")
    with _owner_context(tmp_path, "other-owner"):
        out = EscalationWaitTool(store).execute(request_id=rec["id"], timeout_s=1)
        assert "归属不符" in out.content
        assert not store.register_managed_wait(rec["id"])
    with _owner_context(tmp_path / "other-workspace"):
        assert not store.register_managed_wait(rec["id"])
    assert not store.get(rec["id"]).get("managed_wait")


def test_approval_resume_wrong_workspace_cannot_poison_operation_id(tmp_path):
    store = _store(tmp_path)
    _goal(tmp_path)
    rec = _managed_request(tmp_path, store)
    store.decide(rec["id"], "approved", decided_by="human")
    wrong = HumanTurnQueue(str(tmp_path), workspace_scope=str(tmp_path / "other"))
    assert resume_enqueue_once(store, wrong, store.get(rec["id"]), audit_dir=str(tmp_path / "audit")) == "held:queue_conflict"
    assert wrong.snapshot_items() == []
    queue = _queue(tmp_path)
    assert resume_enqueue_once(store, queue, store.get(rec["id"]), audit_dir=str(tmp_path / "audit")) == "enqueued"
    assert queue.dispatch_claim("owner-1", claimed_by="web", expected_workspace_scope=str(tmp_path)) is None
    claimed = queue.dispatch_claim("owner-1", claimed_by="server-fallback", expected_workspace_scope=str(tmp_path))
    assert claimed and claimed["origin_operation_id"] == rec["id"]


def test_consumed_approval_wake_does_not_block_later_human_turn(tmp_path):
    store = _store(tmp_path)
    _goal(tmp_path)
    rec = _managed_request(tmp_path, store)
    approved, reason = store.decide(rec["id"], "approved", decided_by="human")
    assert approved, reason
    queue = _queue(tmp_path)
    assert resume_enqueue_once(store, queue, store.get(rec["id"]), audit_dir=str(tmp_path / "audit")) == "enqueued"
    consumed, reason = store.consume(store.get(rec["id"])["token"], "execute_command", "true")
    assert consumed, reason
    human = queue.enqueue("owner-1", "next human request")
    assert queue.dispatch_claim("owner-1", claimed_by="server-fallback", expected_workspace_scope=str(tmp_path)) is None
    rows = queue.snapshot_items()
    assert rows[0]["status"] == "cancelled" and rows[0]["hold_reason"] == "escalation_resume_expired_or_unbound"
    claimed = queue.dispatch_claim("owner-1", claimed_by="server-fallback", expected_workspace_scope=str(tmp_path))
    assert claimed and claimed["queue_id"] == human["queue_id"]


def test_pending_request_dedup_does_not_cross_workspace(tmp_path):
    store = _store(tmp_path)
    _goal(tmp_path)
    with _owner_context(tmp_path):
        a = store.create(tool_name="execute_command", command="true", justification="j", session_id="owner-1")
        b = store.create(tool_name="execute_command", command="true", justification="j", session_id="owner-1")
        assert a["id"] == b["id"]
    with _owner_context(tmp_path / "other-workspace"):
        c = store.create(tool_name="execute_command", command="true", justification="j", session_id="owner-1")
        assert c["id"] != a["id"]


@pytest.mark.parametrize("revoke", [False, True])
def test_real_host_request_deferred_wake_and_revocation(tmp_path, isolated_data_dir, revoke):
    from llm_loop.tools.builtin.host_access import HostAccessRequestTool
    from llm_loop.tools.escalation import HostCapabilityGrantStore, host_grant_store_home

    store = _store(tmp_path)
    _goal(tmp_path)
    target = (tmp_path / "target.txt").resolve()
    target.write_text("original")
    with _owner_context(tmp_path):
        result = HostAccessRequestTool(store).execute(path=str(target), operation="read",
            command=f"cat {target}", justification="Read the precise file for the active goal", wait_seconds=0)
    assert "已登记原 Goal 的审批接续" in result.content
    rec = store.list()[0]
    rid = rec["id"]
    hr = rec["host_request"]
    grants = HostCapabilityGrantStore(host_grant_store_home())
    grant = grants.issue(tool_name="execute_command", canonical_path=str(target), operation="read",
        requester_session_id="owner-1", ttl_s=60, approver_identity="web:session:unit",
        request_binding={"request_id": rid, "command_sha256": hr["host_command_sha256"],
                         "cwd": hr["host_cwd"], "file_sha256": hr["host_file_sha256"]})
    approved, reason = store.decide(rid, "approved", decided_by="web:session:unit", channel="web_session",
                                   host_grant_id=grant["grant_id"])
    assert approved, reason
    queue = _queue(tmp_path)
    assert len(store.pending_resumes()) == 1
    assert resume_enqueue_once(store, queue, store.get(rid), audit_dir=str(tmp_path / "audit")) == "enqueued"
    assert resume_enqueue_once(store, queue, store.get(rid), audit_dir=str(tmp_path / "audit")) == "duplicate"
    assert grants.peek(grant["grant_id"])["uses"] == 0
    if not revoke:
        claimed = queue.dispatch_claim("owner-1", claimed_by="server-fallback", expected_workspace_scope=str(tmp_path))
        assert claimed and claimed["origin_operation_id"] == rid
        assert grants.peek(grant["grant_id"])["uses"] == 0
        return
    grants.revoke(grant["grant_id"], revoked_by="test")
    assert not store.pending_resumes()
    human = queue.enqueue("owner-1", "continue other work")
    assert queue.dispatch_claim("owner-1", claimed_by="server-fallback", expected_workspace_scope=str(tmp_path)) is None
    assert queue.snapshot_items()[0]["status"] == "cancelled"
    assert queue.dispatch_claim("owner-1", claimed_by="server-fallback", expected_workspace_scope=str(tmp_path))["queue_id"] == human["queue_id"]
