"""V13-D2：人工授权「已承接结清」（absorbed 终态）——Owner 2026-12-11 实测 q_ea52255391d6 缺口的回归面。

真实对象：HumanTurnQueue（真实落盘）+ EventStore（真实事件流）；不启动任何服务。

场景事实链（与线上 q_ea52255391d6 同构）：
  1. 原 run 让出（run.yield_handoff：goal 绑定、无未结算面、余量 448/500）；
  2. 新人类输入抢先（message.appended user）→ supersede 判据 → 终态 HOLD
     （FINAL_HOLD_REASONS：不再自动重查；recheck 重判仍回 HOLD——死循环）；
  3. 新 run 承接同一 goal 全部未完成工作后，人工授权经 ``settle_continuation_absorbed``
     结清（absorbed 终态：退出待恢复视图、审计保留、不重放、不启动、不重算预算）。

覆盖正反例：已承接结清 / 幂等重复处置 / 未结算面拒绝 / 不同 goal 拒绝 /
非终态 HOLD 拒绝 / 重放（承接代次=原代次）拒绝 / CAS 错绑拒绝 / 投影增补。
"""

from __future__ import annotations

import time

import pytest

from llm_loop.event_log.store import EventStore
from llm_loop.web import yield_continuation as yc
from llm_loop.web.human_turn_queue import HumanTurnQueue, handoff_facts_sha256

SID = "sess-yield-absorb"
GEN_ORIGIN = "gen-origin-q-ea52"
GEN_NEW = "gen-new-f2140eff"
GOAL = "GOAL-20261210-e45cd68b"
NOW = time.time()


@pytest.fixture()
def store(tmp_path):
    return EventStore(tmp_path / "events")


@pytest.fixture()
def hq(tmp_path):
    return HumanTurnQueue(tmp_path / "queue")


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
            "idempotency_key": "key-absorb",
        },
        "created_at": 1000.0,
    }
    payload.update(over)
    return payload


def _seed_superseded(store, payload):
    """线上时序：人类首条消息 → 原 run 让出（run.yield_handoff）→ run.end → 新输入（supersede）。"""
    store.append(SID, "message.appended", {"role": "user"})
    handoff = store.append(SID, yc.YIELD_EVENT_TYPE, payload)
    store.append(SID, "run.end", {"reason": "bounded_protection", "run_generation": GEN_ORIGIN})
    store.append(SID, "message.appended", {"role": "user"})  # 新输入抢先 → supersede
    return handoff


def _facts_for(handoff, *, handoff_id="ycont_absorb01", goal_id=GOAL, **over):
    facts = {
        "handoff_id": handoff_id,
        "kind": yc.YIELD_EVENT_TYPE,
        "session_id": SID,
        "handoff_seq": int(handoff.seq),
        "idempotency_key": "key-absorb",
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


def _record(hq, store, facts, *, expected_reason=yc.RC_SUPERSEDED_BY_INGRESS, expect_final=True):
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


def _settle(hq, queue_id, facts, *, gen=GEN_NEW, goal=GOAL, evidence="owner-authorized 2026-12-11"):
    return hq.settle_continuation_absorbed(
        queue_id,
        expected_handoff_id=facts["handoff_id"],
        expected_facts_sha256=handoff_facts_sha256(facts),
        absorbed_by_run_generation=gen,
        absorbed_goal_id=goal,
        absorbed_evidence=evidence,
        now=NOW + 60,
    )


def test_superseded_hold_then_absorb_by_new_run(store, hq):
    """正例：终态 HOLD（superseded）→ 新 run 承接同 goal → absorbed 终态。

    审计保留（continuation_items 可见、hold_reason 历史不抹除），待恢复视图退出，
    不产生任何派发/凭据/预算变化；终态后 tick 不再触碰。
    """
    handoff = _seed_superseded(store, _payload())
    facts = _facts_for(handoff)
    queue_id = _record(hq, store, facts)
    assert hq.pending_continuations(), "终态 HOLD 条目在待恢复视图"
    receipt = _settle(hq, queue_id, facts)
    assert receipt.get("applied") is True, receipt
    item = receipt["item"]
    assert item["status"] == "absorbed"
    assert item["absorbed_by_run_generation"] == GEN_NEW
    assert item["absorbed_goal_id"] == GOAL
    assert item["absorbed_at"] == NOW + 60
    # 历史审计不抹除：hold_reason/held_at/handoff_hold_final 保留。
    assert item.get("hold_reason") == yc.RC_SUPERSEDED_BY_INGRESS
    assert item.get("handoff_hold_final") is True
    # 待恢复视图退出；审计视图保留。
    assert hq.pending_continuations() == []
    items = hq.continuation_items()
    assert len(items) == 1 and items[0]["status"] == "absorbed"
    assert yc.promote_due_continuations(hq, event_store=store, now=NOW + 3600) == []


def test_absorb_idempotent_same_generation_only(store, hq):
    """幂等与重复处置：同代次 already_absorbed（不重复变更）；不同代次拒绝（不改绑）。"""
    handoff = _seed_superseded(store, _payload())
    facts = _facts_for(handoff)
    queue_id = _record(hq, store, facts)
    first = _settle(hq, queue_id, facts)
    assert first.get("applied") is True
    again = _settle(hq, queue_id, facts)
    assert again.get("applied") is True and again.get("already_absorbed") is True, again
    assert again["item"]["absorbed_at"] == NOW + 60  # 不被第二次触碰改写
    other = _settle(hq, queue_id, facts, gen="gen-other")
    assert other.get("applied") is False
    assert other.get("reason_code") == "yield_continuation_absorb_not_eligible"
    assert other.get("detail") == "already_absorbed_by_other_generation"


def test_absorb_rejects_unsettled_surface(store, hq):
    """反例：存在未结算面时不得结清（不得掩盖未完成工作）。

    判据面行为：side_effects_unsettled 是**非终态** HOLD（有界重查，等恢复收口），
    handoff_hold_final=False；settle_continuation_absorbed 以 not_final_hold 拒绝、
    零写入——未结算面既不能被自动接续消费，也不能被人工结清绕过。
    """
    payload = _payload(
        tool_settlement={"status": "known", "unsettled": ["tool-call-1"], "pending_receipt_recovery": []}
    )
    handoff = _seed_superseded(store, payload)
    facts = _facts_for(handoff)
    queue_id = _record(
        hq, store, facts,
        expected_reason=yc.RC_SIDE_EFFECTS_UNSETTLED, expect_final=False,
    )
    receipt = _settle(hq, queue_id, facts)
    assert receipt.get("applied") is False
    assert receipt.get("detail") == "not_final_hold"
    assert hq.continuation_items()[0]["status"] == "handoff_pending"  # 零写入
    # 结算恢复后（unsettled 清空）重判 → superseded 终态 HOLD → 才可人工结清。
    # 时序与线上同构：新让出 handoff → 原 run 落 run.end → 新输入抢先（supersede）。
    payload_ok = _payload()
    handoff_ok = store.append(SID, yc.YIELD_EVENT_TYPE, payload_ok)
    store.append(SID, "run.end", {"reason": "bounded_protection", "run_generation": GEN_ORIGIN})
    store.append(SID, "message.appended", {"role": "user"})
    facts_ok = _facts_for(handoff_ok, handoff_id="ycont_absorb01b")
    rec_ok = hq.record_continuation(
        session_id=SID, facts=facts_ok, message=yc.CONTINUATION_MESSAGE, now=NOW + 5
    )
    assert rec_ok.get("recorded") is True, rec_ok
    rows = yc.promote_due_continuations(hq, event_store=store, now=NOW + 10)
    row_ok = next(r for r in rows if r["queue_id"] == rec_ok["queue_id"])
    assert row_ok["decision"] == "hold"
    assert row_ok["reason_code"] == yc.RC_SUPERSEDED_BY_INGRESS
    clean = hq.settle_continuation_absorbed(
        str(rec_ok["queue_id"]),
        expected_handoff_id=facts_ok["handoff_id"],
        expected_facts_sha256=handoff_facts_sha256(facts_ok),
        absorbed_by_run_generation=GEN_NEW,
        absorbed_goal_id=GOAL,
        now=NOW + 20,
    )
    assert clean.get("applied") is True, clean


def test_absorb_rejects_goal_mismatch(store, hq):
    """反例：不同任务/目标（goal 不匹配）不得结清——零写入。"""
    handoff = _seed_superseded(store, _payload())
    facts = _facts_for(handoff)
    queue_id = _record(hq, store, facts)
    mismatch = _settle(hq, queue_id, facts, goal="GOAL-other")
    assert mismatch.get("applied") is False
    assert mismatch.get("reason_code") == "yield_continuation_absorb_goal_mismatch"
    assert hq.continuation_items()[0]["status"] == "handoff_pending"


def test_absorb_rejects_unknown_goal_binding(tmp_path):
    """反例：facts.goal_id 未知（unknown）——goal 绑定不可核验，不得凭空结清。"""
    store = EventStore(tmp_path / "events-u")
    hq = HumanTurnQueue(tmp_path / "queue-u")
    handoff = _seed_superseded(store, _payload(goal_id="unknown"))
    facts = _facts_for(handoff, goal_id="unknown")
    queue_id = _record(hq, store, facts)
    receipt = _settle(hq, queue_id, facts, goal="unknown")
    assert receipt.get("applied") is False
    assert receipt.get("reason_code") == "yield_continuation_absorb_invalid"
    assert hq.continuation_items()[0]["status"] == "handoff_pending"


def test_absorb_rejects_replay_generation(store, hq):
    """反例：重放保护——承接代次 = 原代次（自承接）不得结清。"""
    handoff = _seed_superseded(store, _payload())
    facts = _facts_for(handoff)
    queue_id = _record(hq, store, facts)
    replay = _settle(hq, queue_id, facts, gen=GEN_ORIGIN)
    assert replay.get("applied") is False
    assert replay.get("reason_code") == "yield_continuation_absorb_invalid"


def test_absorb_rejects_non_final_hold(tmp_path):
    """反例：自然非终态 HOLD（尚未判据）不得抢先结清——终态化只能由 tick 判据产生。"""
    store = EventStore(tmp_path / "events-n")
    hq = HumanTurnQueue(tmp_path / "queue-n")
    handoff = _seed_superseded(store, _payload())
    facts = _facts_for(handoff, handoff_id="ycont_absorb03")
    rec = hq.record_continuation(session_id=SID, facts=facts, message=yc.CONTINUATION_MESSAGE, now=NOW)
    assert rec.get("recorded") is True, rec
    item = hq.continuation_items()[0]
    assert item["status"] == "handoff_pending"
    assert item.get("handoff_hold_final") is not True  # 尚未判据（非终态）
    receipt = _settle(hq, str(rec["queue_id"]), facts)
    assert receipt.get("applied") is False
    assert receipt.get("detail") == "not_final_hold"
    assert hq.continuation_items()[0]["status"] == "handoff_pending"


def test_absorb_cas_rejects_wrong_handoff_binding(store, hq):
    """反例：handoff_id 错绑（CAS）——拒绝零写入。"""
    handoff = _seed_superseded(store, _payload())
    facts = _facts_for(handoff)
    queue_id = _record(hq, store, facts)
    wrong = hq.settle_continuation_absorbed(
        queue_id,
        expected_handoff_id="ycont_other",
        expected_facts_sha256=handoff_facts_sha256(facts),
        absorbed_by_run_generation=GEN_NEW,
        absorbed_goal_id=GOAL,
        now=NOW + 60,
    )
    assert wrong.get("applied") is False
    assert wrong.get("reason_code") == "yield_continuation_facts_changed"
    assert hq.continuation_items()[0]["status"] == "handoff_pending"


def test_view_holds_settle_available_and_absorbed_row(store, hq):
    """投影增补：终态 HOLD 行 settle_available=True（简洁原因+可操作项）；
    absorbed 行退出待恢复视图但审计保留，展示承接方/目标/证据（单行摘要）。"""
    handoff = _seed_superseded(store, _payload())
    facts = _facts_for(handoff)
    queue_id = _record(hq, store, facts)
    held_rows = yc.continuation_view(hq, session_id=SID, now=NOW)
    assert len(held_rows) == 1
    held = held_rows[0]
    assert held["state"] == "handoff_pending"
    assert held["reason_code"] == yc.RC_SUPERSEDED_BY_INGRESS
    assert held["next_recovery_at"] == 0.0  # 终态 HOLD：无自动恢复时间（不渲染过期提示）
    assert held["recovery"]["settle_available"] is True
    assert held["recovery"]["settle_endpoint"] == "/api/v1/chat/queue/continuation/settle"
    assert held["recovery"]["reapply_available"] is True
    assert held["recovery"]["absorbed"]["absorbed"] is False
    receipt = _settle(hq, queue_id, facts)
    assert receipt.get("applied") is True
    rows = yc.continuation_view(hq, session_id=SID, now=NOW + 61)
    assert len(rows) == 1  # 审计保留：不消失
    row = rows[0]
    assert row["state"] == "absorbed"
    assert row["reason_code"] == yc.RC_ABSORBED
    assert row["next_recovery_at"] == 0.0
    absorbed = row["recovery"]["absorbed"]
    assert absorbed["absorbed"] is True
    assert absorbed["by_run_generation"] == GEN_NEW
    assert absorbed["goal_id"] == GOAL
    assert absorbed["evidence"] == "owner-authorized 2026-12-11"
    assert row["recovery"]["settle_available"] is False
    assert row["recovery"]["reapply_available"] is False


def test_absorb_constants_documented():
    assert "RC_ABSORBED" in yc.__all__
