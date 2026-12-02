# 审批→接续（P0-C 依赖事件收口）真实回归：
# 真实隔离 GoalStore（active goal）+ EscalationStore（受管等待登记 + 真实
# token 有效期 + HMAC sig）+ HumanTurnQueue + 单一可信唤醒 helper +
# server-fallback 专用 claim 保护 + token 过期/篡改/无归属不接续。
import json
from pathlib import Path
from types import SimpleNamespace

from llm_loop.introspection.goal import GoalStore
from llm_loop.tools.escalation import EscalationStore, resume_enqueue_once
from llm_loop.web.human_turn_queue import HumanTurnQueue
from llm_loop.web.queue_recovery import QueueServerFallback


def _store(tmp_path):
    return EscalationStore(str(Path(tmp_path) / "audit" / "escalation_requests.json"))


def _queue(tmp_path):
    return HumanTurnQueue(str(tmp_path), workspace_scope=str(tmp_path))


def _engine(tmp_path):
    return SimpleNamespace(settings=SimpleNamespace(data_dir=str(tmp_path)))


def _goal(tmp_path, sid="owner-1"):
    """创建真实 active Goal 并返回 goal_id（owner 会话的受管等待目标）。"""
    goals = GoalStore(Path(tmp_path) / "audit")
    goal = goals.create("origin objective", sid)
    return goal.id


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
    rec = store.create(tool_name="execute_command", command="true", justification="j",
                       session_id="owner-1", requested_by="ai")
    store.decide(rec["id"], "approved", decided_by="human")
    from llm_loop.introspection.goal import GoalStore

    store.register_managed_wait(rec["id"], goal_id=goal_id,
                                generation=str(GoalStore(Path(tmp_path) / "audit").generation_of(GoalStore(Path(tmp_path) / "audit").get(goal_id))),
                                workspace=str(tmp_path))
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
    rec = store.create(tool_name="execute_command", command="true", justification="j",
                       session_id="owner-1", requested_by="ai")
    store.decide(rec["id"], "approved", decided_by="human")
    from llm_loop.introspection.goal import GoalStore

    store.register_managed_wait(rec["id"], goal_id=goal_id,
                                generation=str(GoalStore(Path(tmp_path) / "audit").generation_of(GoalStore(Path(tmp_path) / "audit").get(goal_id))),
                                workspace=str(tmp_path))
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
