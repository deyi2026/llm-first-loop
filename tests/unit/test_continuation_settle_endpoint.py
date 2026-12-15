"""V13-D2 R9-P1 收口：settle HTTP 端点级回归（P1-1 投影保真 / P1-2 auth wiring）.

R9 审查（subagent_c5d61159140d，2026-12-11）三条 P1 中两条的端到端钉死面：
- P1-1：HTTP settle 的 CAS sha 源 = continuation_items() 投影的 ``handoff``——
  202 absorbed 要求 ``handoff_facts_sha256(target["handoff"])`` 与账本 facts sha
  精确一致 ⇒ 投影不丢不改 handoff（_public 保真）由 HTTP 行为直接证明；
- P1-2：路由级鉴权 = app.include_router(router, dependencies=[Depends(require_api_key)])
  全局覆盖——无凭证 401；Bearer(WEB_API_KEY) 通过后业务分支可见；
- P1-3（absorbed 过滤/投影）由账本级 test_yield_continuation_absorbed 覆盖，
  本文件在端到端后再证重复 settle 幂等（already_absorbed=True 不重复改写）
  与待恢复视图退出。

真实对象：build_app + TestClient（testserver 非 loopback → auth 生效路径）+
HumanTurnQueue（app.state 同实例）+ EventStore；零真实网络、零真实 LLM。
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from llm_loop.event_log.store import EventStore
from llm_loop.web import yield_continuation as yc
from llm_loop.web.human_turn_queue import (
    RC_CONTINUATION_ABSORB_NOT_ELIGIBLE,
    HumanTurnQueue,
)

SID = "sess-yield-endpoint"
GEN_ORIGIN = "gen-origin-ep"
GEN_NEW = "gen-new-ep"
GOAL = "GOAL-20261210-e45cd68b"
API_KEY = "ep-test-key-1234"
SETTLE = "/api/v1/chat/queue/continuation/settle"
AUTH = {"Authorization": f"Bearer {API_KEY}"}
NOW = time.time()


@pytest.fixture()
def store(tmp_path):
    return EventStore(tmp_path / "events")


@pytest.fixture()
def env(tmp_path, monkeypatch, build_test_engine):
    # 显式走 auth 生效路径：WEB_AUTH_REQUIRE=1 强制鉴权（生产开关语义）；
    # TestClient host=testserver 非 loopback → trusted-local bypass 不适用。
    monkeypatch.setenv("WEB_AUTH_REQUIRE", "1")
    monkeypatch.setenv("WEB_API_KEY", API_KEY)
    engine, _ = build_test_engine([])
    from llm_loop.web import build_app

    app = build_app(engine=engine)
    client = TestClient(app)
    # 带凭证 probe 触发端点侧 hq 惰性构造（queue_id 不存在 → 404），取同实例写账本。
    probe = client.post(
        SETTLE,
        json={
            "session_id": SID,
            "queue_id": "nope",
            "handoff_id": "h0",
            "absorbed_by_run_generation": GEN_NEW,
            "absorbed_goal_id": GOAL,
            "absorbed_evidence": "probe",
        },
        headers=AUTH,
    )
    assert probe.status_code == 404, probe.text
    key = str(Path(engine.settings.data_dir).expanduser().resolve())
    hq = client.app.state.human_turn_queues[key]
    assert isinstance(hq, HumanTurnQueue)
    return client, hq


def _payload(**over):
    payload = {
        "schema": yc.YIELD_SCHEMA,
        "session_id": SID,
        "origin_run_generation": GEN_ORIGIN,
        "goal_id": GOAL,
        "task_id": "unknown",
        "rounds_completed": 52,
        "reason_codes": ["repeated_failure", "bounded_protection"],
        "round_budget": {"status": "known", "max_iterations": 500},
        "task_budget": {"status": "not_bound"},
        "tool_settlement": {"status": "known", "unsettled": [], "pending_receipt_recovery": []},
        "obligations": {"status": "known", "outstanding": 0},
        "ingress": {"status": "known", "channel": "web", "entry": "web", "delegated": False},
        "model_policy": {"status": "known", "model_label": "m"},
        "unfinished": {"pending_tool_declarations": 0},
        "continuation": {
            "requires_continuation_claim": True,
            "auto_attach_authorized": False,
            "idempotency_key": "key-endpoint",
        },
        "created_at": 1000.0,
    }
    payload.update(over)
    return payload


def _seed_superseded(store, payload):
    """线上时序：人类首条消息 → 原 run 让出 → run.end → 新输入（supersede）。"""
    store.append(SID, "message.appended", {"role": "user"})
    handoff = store.append(SID, yc.YIELD_EVENT_TYPE, payload)
    store.append(SID, "run.end", {"reason": "bounded_protection", "run_generation": GEN_ORIGIN})
    store.append(SID, "message.appended", {"role": "user"})
    return handoff


def _facts_for(handoff, *, handoff_id="ycont_ep01", goal_id=GOAL, **over):
    facts = {
        "handoff_id": handoff_id,
        "kind": yc.YIELD_EVENT_TYPE,
        "session_id": SID,
        "handoff_seq": int(handoff.seq),
        "idempotency_key": "key-endpoint",
        "origin_run_generation": GEN_ORIGIN,
        "ingress_channel": "web",
        "payload_sha256": "0" * 64,
        "reason_codes": ["repeated_failure", "bounded_protection"],
        "rounds_completed": 52,
        "remaining_budget": 448,
        "goal_id": goal_id,
        "task_id": "unknown",
        "obligations": {"status": "known", "outstanding": 0},
        "tool_settlement": {"status": "known", "unsettled": [], "pending_receipt_recovery": []},
        "unfinished": {"pending_tool_declarations": 0},
    }
    facts.update(over)
    return facts


def _record_hold(hq, store, facts, *, expected_reason=yc.RC_SUPERSEDED_BY_INGRESS, expect_final=True):
    rec = hq.record_continuation(session_id=SID, facts=facts, message=yc.CONTINUATION_MESSAGE, now=NOW)
    assert rec.get("recorded") is True, rec
    queue_id = str(rec["queue_id"])
    rows = yc.promote_due_continuations(hq, event_store=store, now=NOW)
    assert rows and rows[0]["decision"] == "hold", rows
    assert rows[0]["reason_code"] == expected_reason, rows
    items = [it for it in hq.continuation_items() if it["queue_id"] == queue_id]
    assert items and items[0]["status"] == "handoff_pending"
    assert bool(items[0].get("handoff_hold_final")) is expect_final
    return queue_id


def _body(queue_id, facts, **over):
    body = {
        "session_id": SID,
        "queue_id": queue_id,
        "handoff_id": facts["handoff_id"],
        "absorbed_by_run_generation": GEN_NEW,
        "absorbed_goal_id": GOAL,
        "absorbed_evidence": "owner-authorized endpoint 2026-12-11",
    }
    body.update(over)
    return body


def test_settle_requires_bearer_credentials(env):
    """P1-2：无凭证 401——include_router 全局 require_api_key 对 settle 生效。"""
    client, _ = env
    r = client.post(SETTLE, json=_body("q0", {"handoff_id": "h0"}))
    assert r.status_code == 401, r.text


def test_settle_applies_from_projection_and_is_idempotent(env, store):
    """P1-1：202 absorbed = 投影 handoff 保真的端到端证明（CAS sha 精确匹配）。

    幂等：重复 settle → already_absorbed=True 且 absorbed_at 不被第二次触碰改写；
    P1-3 顺证：absorbed 后 pending_continuations()==[]（待恢复视图退出）。
    """
    client, hq = env
    handoff = _seed_superseded(store, _payload())
    facts = _facts_for(handoff)
    queue_id = _record_hold(hq, store, facts)
    r1 = client.post(SETTLE, json=_body(queue_id, facts), headers=AUTH)
    assert r1.status_code == 202, r1.text
    d1 = r1.json()
    assert d1["ok"] is True and d1["absorbed"] is True, d1
    assert d1["already_absorbed"] is False and d1["state"] == "absorbed", d1
    item = d1["item"]
    assert item["status"] == "absorbed"
    assert item["absorbed_by_run_generation"] == GEN_NEW
    absorbed_at = float(item["absorbed_at"])
    assert absorbed_at > 0
    r2 = client.post(SETTLE, json=_body(queue_id, facts), headers=AUTH)
    assert r2.status_code == 202, r2.text
    d2 = r2.json()
    assert d2["already_absorbed"] is True, d2
    assert float(d2["item"]["absorbed_at"]) == absorbed_at  # 幂等：不被第二次改写
    assert hq.pending_continuations() == []  # P1-3：待恢复视图退出（审计视图仍保留）


def test_settle_rejects_non_final_hold_409_no_write(env, store):
    """授权边界：未结算面（非终态 HOLD）HTTP settle → 409 零写入（不得绕过）。"""
    client, hq = env
    payload = _payload(
        tool_settlement={"status": "known", "unsettled": ["tool-call-1"], "pending_receipt_recovery": []}
    )
    handoff = _seed_superseded(store, payload)
    facts = _facts_for(handoff, handoff_id="ycont_ep02")
    queue_id = _record_hold(
        hq,
        store,
        facts,
        expected_reason=yc.RC_SIDE_EFFECTS_UNSETTLED,
        expect_final=False,
    )
    r = client.post(SETTLE, json=_body(queue_id, facts), headers=AUTH)
    assert r.status_code == 409, r.text
    d = r.json()
    assert d.get("error") == "continuation_settle_conflict", d
    # 机器契约：reason_code 直接引用实现侧常量（符号级绑定——实现改值即 import
    # 期暴露，不存在测试字符串与实现漂移）；该常量定义于
    # src/llm_loop/web/human_turn_queue.py（RC_CONTINUATION_ABSORB_NOT_ELIGIBLE），
    # 由 settle 409 body（routes.py）原样透传。detail 为人类可读指引（V13 阶段2
    # 起面向人工处置面板可为中文文案），措辞允许演进，不作字面断言——安全语义
    # 由 409 + error + 零写入本断言锁定。
    assert d.get("reason_code") == RC_CONTINUATION_ABSORB_NOT_ELIGIBLE, d
    assert str(d.get("detail") or "").strip(), d
    items = hq.continuation_items()
    assert items[0]["status"] == "handoff_pending"  # 零写入
