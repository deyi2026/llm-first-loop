"""V12-B6 定向用例：委派授权闸、凭据锚定与全路径撤销、过载观测绑定、重新申请、
久未活动会话的有界巡检、D2 投影字段。

真实对象：HumanTurnQueue（真实落盘）、EventStore（真实事件流）；不启动任何服务。
"""

from __future__ import annotations

import json
import time
from types import SimpleNamespace

import pytest

from llm_loop.event_log.store import EventStore
from llm_loop.web import human_turn_queue as hq_mod
from llm_loop.web import yield_continuation as yc
from llm_loop.web.human_turn_queue import (
    HANDOFF_PENDING_STATUS,
    HumanTurnQueue,
    handoff_binding_sha256,
)

SID = "sess-yield-b6"
NOW = time.time()


@pytest.fixture(autouse=True)
def _freeze_dispatch_now(monkeypatch):
    """负载免疫（R9 实证 2026-12-13，run3/run1 两次全量 b6×11 同形态红）.

    ``NOW`` 在文件 import（collection）时刻取值；xdist 大负载下 collection→执行间隔
    可超过 ``HANDOFF_ADMISSION_TTL_S=300s``，``dispatch_claim`` 内部的真实 ``_now()``
    会把本文件的接续项判 admission-stale 并降级回 handoff_pending——11 个 claim 用例
    同形态全灭（串行恒绿）。本 fixture 把队列模块时间域冻结到 ``NOW``：所有断言仍为
    相对时间语义（同 record/promote 显式传入的 now 一致），仅消除 collection-to-run
    墙钟漂移；生产路径不受影响（dispatch_claim 生产侧用真实时钟）。
    """
    monkeypatch.setattr(hq_mod, "_now", lambda: NOW)


@pytest.fixture()
def store(tmp_path):
    return EventStore(tmp_path / "events")


@pytest.fixture()
def hq(tmp_path):
    return HumanTurnQueue(tmp_path / "queue")


def _payload(**over):
    payload = {
        "schema": "run.yield_handoff/v1",
        "session_id": SID,
        "origin_run_generation": "gen-origin-1",
        "goal_id": "GOAL-x",
        "task_id": "T-1",
        "rounds_completed": 6,
        "reason_codes": ["round_budget_exhausted"],
        "progress_evidence": {"round": 6},
        "round_budget": {"status": "known", "max_iterations": 40, "source": "explicit_env"},
        "task_budget": {"status": "known", "phase": "active", "budget_id": "B-1"},
        "tool_settlement": {
            "status": "known",
            "unsettled": [],
            "pending_receipt_recovery": [],
            "settled_refs": ["ex-1"],
            "refs_truncated": False,
            "stream_last_seq": 12,
            "last_receipt": {"execution_id": "ex-1"},
        },
        "obligations": {"status": "known", "outstanding": 0, "ids": [], "ids_truncated": False},
        "ingress": {"status": "known", "channel": "web", "entry": "web", "delegated": False},
        "unfinished": {"pending_tool_declarations": 0, "blocked_tool_declarations": 0},
        "overload": {"status": "absent", "reason": "not_provided"},
        "truncation": {"status": "absent", "reason": "not_provided"},
        "model_policy": {
            "status": "known",
            "model_label": "minimax/M4",
            "session_model_override": "",
            "override_strict": False,
        },
        "continuation": {
            "requires_new_generation": True,
            "requires_original_budget": True,
            "requires_settled_side_effects": True,
            "requires_continuation_claim": True,
            "auto_attach_authorized": False,
            "idempotency_key": "key-abc",
        },
        "created_at": 1000.0,
    }
    payload.update(over)
    return payload


def _seed(store, *, payload=None, run_end=True, ingress_after=False, sid=SID):
    store.append(sid, "message.appended", {"role": "user"})
    handoff = store.append(sid, "run.yield_handoff", payload if payload is not None else _payload())
    if run_end:
        store.append(sid, "run.end", {"reason": "yield_bounded_protection"})
    if ingress_after:
        store.append(sid, "message.appended", {"role": "user"})
    return handoff


def _engine(store):
    return SimpleNamespace(_event_store=store)


def _stub_revoker(calls):
    def _revoke(engine, *, session_id, claim_id, reason="unknown", now=None):
        calls.append({"session_id": session_id, "claim_id": claim_id, "reason": reason})
        return {"revoked": True, "reason": "", "seq": 1}

    return _revoke


def _overload_item(hq, store, *, fact_seq=None, run_generation="gen-1", sid=SID, dispatchable=False):
    store.append(sid, "session.created", {})
    hq.enqueue(sid, "原始任务")
    claimed = hq.dispatch_claim(sid, claimed_by="server-fallback")
    assert claimed is not None
    facts = {
        "handoff_id": "hoff-b6-1",
        "fact_seq": fact_seq,
        "run_generation": run_generation,
        "next_at": 0.0,
        "recorded_at": NOW,
    }
    receipt = hq.record_handoff(
        session_id=sid,
        queue_id=claimed["queue_id"],
        run_generation=run_generation,
        reason="overload_exhausted",
        facts=facts,
        message="cont",
        expected_binding_sha256=handoff_binding_sha256(claimed),
        now=NOW,
    )
    assert receipt.get("recorded") is True, receipt
    qid = receipt["queue_id"]
    if dispatchable:
        from llm_loop.web.human_turn_queue import handoff_facts_sha256

        promoted = hq.settle_handoff(
            qid,
            expected_handoff_id=facts["handoff_id"],
            expected_facts_sha256=handoff_facts_sha256(facts),
            decision="admit",
            reason_code="",
            now=NOW,
        )
        assert promoted["applied"] is True
    return qid


# ── 委派授权闸（沿用旧过载路径「授权撤销即撤销未来自动接续」）───────────────


def test_delegated_ingress_requires_active_coordinator_authorization(store):
    _seed(store, payload=_payload(ingress={
        "status": "known", "channel": "web", "entry": "coordination_followup", "delegated": True,
    }))
    unknown = yc.yield_fact_verdict(store, SID)
    assert unknown["admit"] is False
    assert unknown["reason_code"] == yc.RC_DELEGATED_AUTHORIZATION_UNKNOWN
    revoked = yc.yield_fact_verdict(store, SID, authorization_probe=lambda: False)
    assert revoked["admit"] is False
    assert revoked["reason_code"] == yc.RC_DELEGATED_AUTHORIZATION_INACTIVE

    def _boom():
        raise RuntimeError("probe down")

    assert yc.yield_fact_verdict(store, SID, authorization_probe=_boom)["admit"] is False
    active = yc.yield_fact_verdict(store, SID, authorization_probe=lambda: True)
    assert active["admit"] is True


def test_non_delegated_ingress_needs_no_authorization_probe(store):
    _seed(store)
    assert yc.yield_fact_verdict(store, SID)["admit"] is True


# ── 凭据锚定与全路径撤销 ────────────────────────────────────────────────────


def test_claim_is_anchored_and_revoked_when_run_never_consumes_it(hq, store):
    _seed(store)
    rec = yc.record_yield_continuation(hq, session_id=SID, event_store=store, now=NOW)
    assert rec["recorded"] is True
    yc.promote_due_continuations(hq, event_store=store, now=NOW)
    claimed = hq.dispatch_claim(SID, claimed_by="server-fallback")
    assert claimed is not None
    qid = claimed["queue_id"]
    anchored = hq.record_continuation_claim(qid, claim_id="cid-1", now=NOW + 1.0)
    assert anchored["applied"] is True
    assert hq.record_continuation_claim(qid, claim_id="cid-1", now=NOW + 1.0)["duplicate"] is True
    # claimed（run 可能在飞行）：reconcile 不动。
    assert yc.reconcile_continuation_claims(hq, engine=_engine(store), now=NOW + 2.0) == []
    # run 未启动（释放回 queued）→ 未消费凭据必须撤销（幂等、跨重启）。
    assert hq.release(SID, qid) is True
    calls: list[dict] = []
    rows = yc.reconcile_continuation_claims(
        hq, engine=_engine(store), now=NOW + 3.0, revoke_fn=_stub_revoker(calls)
    )
    assert [r["state"] for r in rows] == ["revoked"]
    assert calls and calls[0]["claim_id"] == "cid-1"
    item = next(it for it in hq.continuation_items() if it["queue_id"] == qid)
    assert item["handoff_claim_revoked_at"]
    # 幂等：再次收口不重复撤销。
    assert yc.reconcile_continuation_claims(
        hq, engine=_engine(store), now=NOW + 4.0, revoke_fn=_stub_revoker([])
    ) == []


def test_consumed_claim_is_marked_not_revoked(hq, store):
    handoff = _seed(store)
    yc.record_yield_continuation(hq, session_id=SID, event_store=store, now=NOW)
    yc.promote_due_continuations(hq, event_store=store, now=NOW)
    claimed = hq.dispatch_claim(SID, claimed_by="server-fallback")
    qid = claimed["queue_id"]
    hq.record_continuation_claim(qid, claim_id="cid-2", now=NOW + 1.0)
    store.append(SID, "run.yield_continuation", {
        "schema": "run.yield_continuation/v1",
        "session_id": SID,
        "handoff_seq": int(handoff.seq),
        "claim_id": "cid-2",
        "new_run_generation": "gen-next-1",
        "dispatch_model": "minimax/M4",
        "effective_round_budget": 34,
        "budget_resolution": "original_remaining",
        "budget_reset_allowed": False,
        "resumes_unfinished_only": True,
    })
    assert hq.release(SID, qid) is True
    rows = yc.reconcile_continuation_claims(hq, engine=_engine(store), now=NOW + 5.0)
    assert [r["state"] for r in rows] == ["consumed"]
    item = next(it for it in hq.continuation_items() if it["queue_id"] == qid)
    assert item["handoff_claim_consumed_at"]
    assert not item.get("handoff_claim_revoked_at")


def test_claim_anchor_refuses_non_claimed_item(hq, store):
    _seed(store)
    rec = yc.record_yield_continuation(hq, session_id=SID, event_store=store, now=NOW)
    refused = hq.record_continuation_claim(rec["queue_id"], claim_id="cid-3", now=NOW + 1.0)
    assert refused["applied"] is False
    assert refused["reason_code"] == "yield_continuation_claim_state_changed"


# ── 过载旧账本条目：观测化 + 绑定权威 handoff ───────────────────────────────


def test_overload_entry_is_observed_and_never_dispatchable(hq, store):
    qid = _overload_item(hq, store, fact_seq=None)
    rows = yc.bind_overload_observations(hq, event_store=store, now=NOW + 1000.0)
    assert [r["reason_code"] for r in rows] == [yc.RC_OVERLOAD_OBS_NO_HANDOFF]
    item = next(it for it in hq.snapshot_items() if it["queue_id"] == qid)
    assert item["handoff_observation_only"] is True
    assert item["handoff_hold_final"] is True
    assert item["status"] == HANDOFF_PENDING_STATUS
    assert hq.dispatch_claim(SID, claimed_by="server-fallback") is None
    assert hq.dispatchable_overload_handoffs(SID) == []
    # 有界重绑窗口内不重复读事件流。
    assert yc.bind_overload_observations(hq, event_store=store, now=NOW + 1001.0) == []


def test_overload_entry_binds_to_authoritative_yield_handoff(hq, store):
    handoff = _seed(store, payload=_payload(
        reason_codes=["overload_exhausted"],
        overload={"status": "known", "fact_seq": 77, "run_generation": "gen-1",
                  "auto_recoverable": True},
    ))
    qid = _overload_item(hq, store, fact_seq=77)
    rows = yc.bind_overload_observations(hq, event_store=store, now=NOW + 1000.0)
    assert rows[0]["reason_code"] == yc.RC_OVERLOAD_OBS_BOUND
    assert rows[0]["bound_handoff_seq"] == int(handoff.seq)
    item = next(it for it in hq.snapshot_items() if it["queue_id"] == qid)
    assert item["handoff_bound_seq"] == int(handoff.seq)
    assert item["handoff_bound_key"] == "key-abc"
    assert hq.dispatch_claim(SID, claimed_by="server-fallback") is None


def test_overload_entry_observation_when_facts_unreadable(hq, store, tmp_path):
    qid = _overload_item(hq, store, fact_seq=1)
    rows = yc.bind_overload_observations(
        hq, event_store=EventStore(tmp_path / "events-off", enabled=False), now=NOW + 1000.0
    )
    assert rows[0]["reason_code"] == yc.RC_OVERLOAD_OBS_FACTS_UNAVAILABLE
    item = next(it for it in hq.snapshot_items() if it["queue_id"] == qid)
    assert item["handoff_observation_only"] is True


def test_queued_overload_entry_is_demoted_to_observation(hq, store):
    qid = _overload_item(hq, store, fact_seq=None, dispatchable=True)
    assert next(it for it in hq.snapshot_items() if it["queue_id"] == qid)["status"] == "queued"
    rows = yc.bind_overload_observations(hq, event_store=store, now=NOW + 1000.0)
    assert rows[0]["applied"] is True
    item = next(it for it in hq.snapshot_items() if it["queue_id"] == qid)
    assert item["status"] == HANDOFF_PENDING_STATUS
    assert item["handoff_observation_only"] is True
    assert hq.dispatch_claim(SID, claimed_by="server-fallback") is None


def test_no_second_dispatchable_item_while_overload_entry_is_dispatchable(hq, store):
    _overload_item(hq, store, fact_seq=None, dispatchable=True)  # 仍是可派发（未观测化）
    _seed(store)
    rec = yc.record_yield_continuation(hq, session_id=SID, event_store=store, now=NOW)
    assert rec["recorded"] is False
    assert rec["reason_code"] == yc.RC_DISPATCHABLE_CONFLICT
    # 观测化之后才允许建立唯一接续项。
    yc.bind_overload_observations(hq, event_store=store, now=NOW)
    rec2 = yc.record_yield_continuation(hq, session_id=SID, event_store=store, now=NOW + 1.0)
    assert rec2["recorded"] is True


# ── 重新申请（最小幂等入口的账本面）─────────────────────────────────────────


def test_recheck_request_only_for_terminal_hold_and_is_idempotent(hq, store):
    _seed(store)
    rec = yc.record_yield_continuation(hq, session_id=SID, event_store=store, now=NOW)
    qid = rec["queue_id"]
    handoff_id = next(it for it in hq.continuation_items() if it["queue_id"] == qid)["handoff"][
        "handoff_id"
    ]
    store.append(SID, "message.appended", {"role": "user"})  # 让判据终态 HOLD
    yc.promote_due_continuations(hq, event_store=store, now=NOW + 100.0)
    item = next(it for it in hq.continuation_items() if it["queue_id"] == qid)
    assert item["handoff_hold_final"] is True
    wrong = hq.request_continuation_recheck(qid, expected_handoff_id="other", now=NOW + 200.0)
    assert wrong["applied"] is False
    assert wrong["reason_code"] == "yield_continuation_facts_changed"
    ok = hq.request_continuation_recheck(qid, expected_handoff_id=handoff_id, now=NOW + 200.0)
    assert ok["applied"] is True
    after = next(it for it in hq.continuation_items() if it["queue_id"] == qid)
    assert after.get("handoff_hold_final") is None
    assert after["recheck_at"] == NOW + 200.0
    assert after["hold_reason"] == yc.RC_RECHECK_REQUESTED
    again = hq.request_continuation_recheck(qid, expected_handoff_id=handoff_id, now=NOW + 201.0)
    assert again["applied"] is True and again["already_requested"] is True
    # 不产生第二条接续项、不签发凭据、不结算。
    assert len(hq.continuation_items()) == 1


def test_recheck_request_refused_for_cancelled_item(hq, store):
    _seed(store)
    rec = yc.record_yield_continuation(hq, session_id=SID, event_store=store, now=NOW)
    qid = rec["queue_id"]
    handoff_id = next(it for it in hq.continuation_items() if it["queue_id"] == qid)["handoff"][
        "handoff_id"
    ]
    assert hq.cancel_with_item(SID, qid, cancelled_by="user") is not None
    refused = hq.request_continuation_recheck(qid, expected_handoff_id=handoff_id, now=NOW + 300.0)
    assert refused["applied"] is False
    assert refused["reason_code"] == "yield_continuation_recheck_not_eligible"
    # 取消不复活：仍无接续项可派发。
    assert hq.dispatch_claim(SID, claimed_by="server-fallback") is None


def test_recheck_endpoint_returns_authoritative_state(hq, store, monkeypatch):
    from llm_loop.web import routes as routes_mod
    from llm_loop.web.schemas import ContinuationRecheckRequest

    _seed(store)
    rec = yc.record_yield_continuation(hq, session_id=SID, event_store=store, now=NOW)
    qid = rec["queue_id"]
    handoff_id = next(it for it in hq.continuation_items() if it["queue_id"] == qid)["handoff"][
        "handoff_id"
    ]
    store.append(SID, "message.appended", {"role": "user"})
    yc.promote_due_continuations(hq, event_store=store, now=NOW + 100.0)
    monkeypatch.setattr(routes_mod, "_human_turn_queue", lambda _request: hq)
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(engine=None)))
    accepted = routes_mod.continuation_recheck(
        ContinuationRecheckRequest(session_id=SID, queue_id=qid, handoff_id=handoff_id), request
    )
    assert accepted.status_code == 202
    body = accepted.body.decode("utf-8")
    assert '"accepted":true' in body and qid in body and '"state":"handoff_pending"' in body
    missing = routes_mod.continuation_recheck(
        ContinuationRecheckRequest(session_id=SID, queue_id="q_nope", handoff_id=handoff_id),
        request,
    )
    assert missing.status_code == 404


# ── 久未活动会话：不得因观察窗口过期而静默丢失 ───────────────────────────────


def test_stale_ledger_sessions_are_still_observed_within_bounds(tmp_path, monkeypatch):
    from llm_loop.web.queue_recovery import QueueServerFallback

    hq = HumanTurnQueue(tmp_path / "queue")
    old = time.time() - 40 * 86400.0
    monkeypatch.setattr(hq_mod, "_now", lambda: old)
    item = hq.enqueue(SID, "很久以前的任务")
    assert hq.dispatch_claim(SID, claimed_by="server-fallback") is not None
    assert hq.mark_terminal(SID, item["queue_id"], "completed") is True
    monkeypatch.undo()
    engine = SimpleNamespace(runner=None, settings=None, workspace_root="", _event_store=None)
    fb = QueueServerFallback(engine, hq, min_age_s=0.0)
    now = time.time()
    # 24h 窗口外：仍被慢速层有界巡检覆盖（不静默丢失）。
    assert fb._continuation_candidate_sessions(now) == [SID]
    # 模拟一次 tick 已判据（_settle_yield_continuations 写观测游标）。
    fb._continuation_observed_at[SID] = now
    # 小时级重查窗口内不重复判据。
    assert fb._continuation_candidate_sessions(now + 60.0) == []
    assert fb._continuation_candidate_sessions(now + 3601.0) == [SID]


# ── D2 投影：模型事实 / 实际模型 / 原任务 / 回执 / 预算 / 恢复终态 / 跳转目标 ──


def test_view_projects_model_budget_receipts_and_jump_targets(hq, store):
    _seed(store)
    rec = yc.record_yield_continuation(hq, session_id=SID, event_store=store, now=NOW)
    rows = yc.continuation_view(
        hq, event_store=store, session_exists_probe=lambda _sid: True, now=NOW + 1000.0
    )
    row = next(r for r in rows if r["queue_id"] == rec["queue_id"])
    assert row["model_policy"]["model_label"] == "minimax/M4"
    assert row["model_policy_status"] == "known"
    assert row["requested_model"] == "minimax/M4"
    assert row["actual_model"] == "unknown"
    assert row["original_task"]["goal_id"] == "GOAL-x"
    assert row["original_task"]["task_id"] == "T-1"
    assert row["original_task"]["progress_evidence"] == {"round": 6}
    assert row["receipts"]["settlement_status"] == "known"
    assert row["receipts"]["settled_refs"] == ["ex-1"]
    assert row["budget"]["round_status"] == "known"
    assert row["budget"]["round_source"] == "explicit_env"
    assert row["budget"]["no_fixed_round_limit"] is False
    assert row["budget"]["output_budget"] == "not_provided_by_handoff_facts"
    assert row["recovery"]["cancel_available"] is True
    assert row["recovery"]["reapply_available"] is False
    assert row["recovery"]["reapply_endpoint"] == "/api/v1/chat/queue/continuation/recheck"
    assert row["jump_targets"]["session"]["available"] is True
    assert row["jump_targets"]["session"]["target"] == f"/api/v1/sessions/{SID}/messages"
    assert row["jump_targets"]["goal"]["available"] is True
    assert row["jump_targets"]["goal"]["target"] == "/api/v1/task-center/goals/GOAL-x"
    assert "actual_model" in row["unknown_fields"]


def test_view_projects_actual_model_and_effective_budget_after_attach(hq, store):
    handoff = _seed(store)
    rec = yc.record_yield_continuation(hq, session_id=SID, event_store=store, now=NOW)
    store.append(SID, "run.yield_continuation", {
        "schema": "run.yield_continuation/v1",
        "session_id": SID,
        "handoff_seq": int(handoff.seq),
        "claim_id": "cid-x",
        "new_run_generation": "gen-next-1",
        "dispatch_model": "minimax/M4",
        "effective_round_budget": 34,
        "budget_resolution": "original_remaining",
        "budget_reset_allowed": False,
        "resumes_unfinished_only": True,
        "truncation": {"blocked_receipt_count": 2, "fresh_readback": "verified"},
    })
    store.append(SID, "run.end", {"run_generation": "gen-next-1", "model_used": "minimax/M4"})
    rows = yc.continuation_view(hq, event_store=store, now=NOW + 1000.0)
    row = next(r for r in rows if r["queue_id"] == rec["queue_id"])
    assert row["actual_model"] == "minimax/M4"
    assert row["actual_model_source"] == "continuation_event"
    assert row["budget"]["effective_round_budget"] == 34
    assert row["budget"]["budget_resolution"] == "original_remaining"
    assert row["budget"]["budget_reset_allowed"] is False
    assert row["recovery"]["attached"] is True
    assert row["receipts"]["attached_blocked_receipt_count"] == 2
    assert row["receipts"]["attached_fresh_readback"] == "verified"
    assert row["jump_targets"]["session"]["available"] == "unknown"


# ── V12-C28 F1（D2-25 实测）：自然非终态 HOLD 不得受理重新申请（409 + 零写入）──────
#
# D2-25 实测 fixture（~/.cache/lfl-v12d2-25-iso/evidence/api_acceptance.json /
# acceptance_summary.json）：row=q_b29242ed5fdd，reason_code=yield_continuation_run_not_ended，
# final_hold=false，reapply_available=false → 旧实现 POST 202 受理并写 recheck_at。
# 契约（routes 文档口径）：409 = 状态冲突/不可申请（仅终态 HOLD 可重判）。


def _nonfinal_hold_row(hq, store, *, recheck_at):
    """建立 D2-25 同形自然非终态 HOLD 行（bounded tick 的 hold 裁决，recheck_at 有界窗口）。"""
    _seed(store)
    rec = yc.record_yield_continuation(hq, session_id=SID, event_store=store, now=NOW)
    qid = rec["queue_id"]
    item = next(it for it in hq.continuation_items() if it["queue_id"] == qid)
    handoff_id = item["handoff"]["handoff_id"]
    settled = hq.settle_continuation(
        qid,
        expected_facts_sha256=hq_mod.handoff_facts_sha256(item["handoff"]),
        decision="hold",
        reason_code=yc.RC_RUN_NOT_ENDED,
        now=NOW + 50.0,
        recheck_at=recheck_at,
    )
    assert settled["applied"] is True
    row = next(it for it in hq.continuation_items() if it["queue_id"] == qid)
    assert row["status"] == HANDOFF_PENDING_STATUS
    assert row.get("handoff_hold_final") is None  # 非终态
    assert row["hold_reason"] == yc.RC_RUN_NOT_ENDED
    assert row.get("recheck_requested_at") is None
    assert int(row.get("recheck_request_count") or 0) == 0
    return qid, handoff_id, row


def _ledger_bytes(hq):
    return hq._path.read_bytes() if hq._path.exists() else b""


def test_recheck_refused_for_nonfinal_hold_with_expired_window(hq, store):
    """D2-25 F1 主反例：recheck_at<=now 且无真实申请 → 拒绝、零状态变更、零落盘。"""
    qid, handoff_id, row = _nonfinal_hold_row(hq, store, recheck_at=NOW + 350.0)
    before_bytes = _ledger_bytes(hq)
    refused = hq.request_continuation_recheck(
        qid, expected_handoff_id=handoff_id, now=NOW + 1000.0  # 有界重查窗口已过
    )
    assert refused["applied"] is False
    assert refused["reason_code"] == "yield_continuation_recheck_not_eligible"
    assert refused["status"] == HANDOFF_PENDING_STATUS
    after = next(it for it in hq.continuation_items() if it["queue_id"] == qid)
    assert after == row                      # 零状态变更
    assert _ledger_bytes(hq) == before_bytes  # 零落盘
    assert after.get("recheck_requested_at") is None
    assert int(after.get("recheck_request_count") or 0) == 0


def test_recheck_refused_for_nonfinal_hold_within_window(hq, store):
    """同一自然非终态行、窗口未到：同样拒绝且零写入（旧实现会写 recheck_at）。"""
    qid, handoff_id, row = _nonfinal_hold_row(hq, store, recheck_at=NOW + 350.0)
    before_bytes = _ledger_bytes(hq)
    refused = hq.request_continuation_recheck(
        qid, expected_handoff_id=handoff_id, now=NOW + 100.0
    )
    assert refused["applied"] is False
    assert refused["reason_code"] == "yield_continuation_recheck_not_eligible"
    after = next(it for it in hq.continuation_items() if it["queue_id"] == qid)
    assert after == row
    assert _ledger_bytes(hq) == before_bytes


def test_recheck_refused_after_admit_leaves_pending(hq, store):
    """已离开 handoff_pending（admit→queued/claimed 域）：拒绝且零写入。"""
    _seed(store)
    rec = yc.record_yield_continuation(hq, session_id=SID, event_store=store, now=NOW)
    qid = rec["queue_id"]
    item = next(it for it in hq.continuation_items() if it["queue_id"] == qid)
    handoff_id = item["handoff"]["handoff_id"]
    admitted = hq.settle_continuation(
        qid,
        expected_facts_sha256=hq_mod.handoff_facts_sha256(item["handoff"]),
        decision="admit",
        reason_code="",
        now=NOW + 50.0,
    )
    assert admitted["applied"] is True
    before_bytes = _ledger_bytes(hq)
    refused = hq.request_continuation_recheck(
        qid, expected_handoff_id=handoff_id, now=NOW + 60.0
    )
    assert refused["applied"] is False
    assert refused["reason_code"] == "yield_continuation_recheck_not_eligible"
    assert _ledger_bytes(hq) == before_bytes


def test_recheck_repeat_of_real_request_is_idempotent_without_second_write(hq, store):
    """终态首次申请写入真实账本事实；同一已真实申请的重复 202 且零写入。"""
    _seed(store)
    rec = yc.record_yield_continuation(hq, session_id=SID, event_store=store, now=NOW)
    qid = rec["queue_id"]
    handoff_id = next(
        it for it in hq.continuation_items() if it["queue_id"] == qid
    )["handoff"]["handoff_id"]
    store.append(SID, "message.appended", {"role": "user"})  # 让判据终态 HOLD
    yc.promote_due_continuations(hq, event_store=store, now=NOW + 100.0)
    assert next(
        it for it in hq.continuation_items() if it["queue_id"] == qid
    )["handoff_hold_final"] is True
    first = hq.request_continuation_recheck(qid, expected_handoff_id=handoff_id, now=NOW + 200.0)
    assert first["applied"] is True and not first.get("already_requested")
    row = next(it for it in hq.continuation_items() if it["queue_id"] == qid)
    assert row["hold_reason"] == yc.RC_RECHECK_REQUESTED
    assert row["recheck_requested_at"] == NOW + 200.0
    assert int(row["recheck_request_count"]) == 1
    before_bytes = _ledger_bytes(hq)
    again = hq.request_continuation_recheck(qid, expected_handoff_id=handoff_id, now=NOW + 5000.0)
    assert again["applied"] is True and again["already_requested"] is True
    after = next(it for it in hq.continuation_items() if it["queue_id"] == qid)
    assert after == row                       # 幂等：零状态变更
    assert _ledger_bytes(hq) == before_bytes  # 幂等：零落盘
    assert len(hq.continuation_items()) == 1


def test_recheck_endpoint_409_for_nonfinal_hold(hq, store, monkeypatch):
    """D2-25 API 反例：非终态 HOLD 行 POST → 409 continuation_recheck_conflict + 零写入。"""
    from llm_loop.web import routes as routes_mod
    from llm_loop.web.schemas import ContinuationRecheckRequest

    qid, handoff_id, row = _nonfinal_hold_row(hq, store, recheck_at=NOW + 350.0)
    before_bytes = _ledger_bytes(hq)
    monkeypatch.setattr(routes_mod, "_human_turn_queue", lambda _request: hq)
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(engine=None)))
    resp = routes_mod.continuation_recheck(
        ContinuationRecheckRequest(session_id=SID, queue_id=qid, handoff_id=handoff_id), request
    )
    assert resp.status_code == 409
    body = json.loads(resp.body.decode("utf-8"))
    assert body["error"] == "continuation_recheck_conflict"
    assert body["reason_code"] == "yield_continuation_recheck_not_eligible"
    after = next(it for it in hq.continuation_items() if it["queue_id"] == qid)
    assert after == row
    assert _ledger_bytes(hq) == before_bytes


# ── V12-C30：签发调用之后 run 不会启动的凭据收口（durable 事实精确绑定）──────────
#
# 缺口（独审 P1）：``continuation_claim_for_item`` 在调用签发入口之后的任何 not-ok 路径
# （回执构造异常 / 非 dict / 非 issued / 错绑）都直接 return——签发事实可能**已落盘**，
# 留下未锚定、未撤销的活凭据。此处用真实 EventStore + 真实 D 侧签发/撤销入口复现，
# 不用假回执代替 durable 事实。


class _AppendEngine:
    """真实事件流 + 真实 D 侧签发/撤销入口所需的最小引擎面（无 runner = 未取消）。"""

    def __init__(self, store):
        self._event_store = store

    def _event_append(self, session_id, event_type, payload):
        return self._event_store.append(session_id, event_type, payload)


class _IssuedReceiptRaisesStore(EventStore):
    """签发事实**真实落盘**后回执 seq 不可解析——复现 issuer 侧 ``int(event.seq)`` 抛异常。"""

    def append(self, session_id, event_type, payload):
        event = super().append(session_id, event_type, payload)
        if event is None or event_type != "run.yield_claim_issued":
            return event
        return SimpleNamespace(
            event_id=event.event_id, session_id=event.session_id, seq="not-an-int",
            type=event.type, ts=event.ts, payload=event.payload,
        )


class _FlakyReadStore(EventStore):
    """签发之后事件流读不可用——事实不可读必须可见 fail-closed（不得声称撤销成功）。"""

    break_reads = False

    def read_matching(self, session_id, predicate):
        if self.break_reads:
            raise RuntimeError("event stream down")
        return super().read_matching(session_id, predicate)


def _claimed_continuation(hq, store, *, sid=SID):
    _seed(store, sid=sid)
    rec = yc.record_yield_continuation(hq, session_id=sid, event_store=store, now=NOW)
    assert rec["recorded"] is True, rec
    yc.promote_due_continuations(hq, event_store=store, now=NOW)
    claimed = hq.dispatch_claim(sid, claimed_by="server-fallback")
    assert claimed is not None
    return claimed


def _yield_claim_facts(store, sid=SID):
    from llm_loop.core.loop.engine_services.run_yield_handoff import scan_yield_handoffs

    scan = scan_yield_handoffs(store, sid)
    assert scan["status"] == "known", scan
    return scan


def _claim_ids(rows):
    return [str((row.get("payload") or {}).get("claim_id") or "") for row in rows or []]


def _issue_kwargs(claimed):
    return {
        "session_id": SID,
        "handoff_seq": int(claimed["handoff"]["handoff_seq"]),
        "issuer": yc.ISSUER_ID,
        "operation_id": str(claimed["queue_id"]),
        "now": NOW,
    }


def test_durable_claim_is_revoked_when_receipt_construction_raises_after_append(hq, tmp_path):
    store = _IssuedReceiptRaisesStore(tmp_path / "events")
    claimed = _claimed_continuation(hq, store)
    engine = _AppendEngine(store)
    issued = yc.continuation_claim_for_item(
        claimed, engine=engine, event_store=store,
        cancel_probe=lambda: "", expected_ingress_channel="web", now=NOW + 1.0,
    )
    assert issued["ok"] is False
    assert issued["reason_code"] == yc.RC_ISSUANCE_REFUSED
    scan = _yield_claim_facts(store)
    assert len(scan["claims"]) == 1                     # 真实 durable 签发事实已落盘
    assert _claim_ids(scan["claims"])[0] in _claim_ids(scan["revocations"])
    assert issued["claim_cleanup"]["status"] == "revoked"
    assert issued["claim_cleanup"]["revoked"] == _claim_ids(scan["claims"])


def test_non_dict_receipt_does_not_raise_and_reclaims_durable_claim(hq, store):
    from llm_loop.core.loop.engine_services.run_yield_handoff import issue_continuation_claim

    claimed = _claimed_continuation(hq, store)
    engine = _AppendEngine(store)

    def _issue_then_garbage(engine, **kwargs):
        issue_continuation_claim(engine, **kwargs)      # 真实签发已落盘
        return "issued"                                  # 非 dict truthy 回执

    issued = yc.continuation_claim_for_item(
        claimed, engine=engine, event_store=store, issue_fn=_issue_then_garbage,
        cancel_probe=lambda: "", expected_ingress_channel="web", now=NOW + 1.0,
    )
    assert issued["ok"] is False                          # 不得抛 AttributeError
    assert issued["reason_code"] == yc.RC_ISSUANCE_REFUSED
    assert issued["detail"].startswith("receipt_type:")
    scan = _yield_claim_facts(store)
    assert len(scan["claims"]) == 1
    assert _claim_ids(scan["claims"])[0] in _claim_ids(scan["revocations"])


def test_not_issued_receipt_reports_no_live_claim(hq, store):
    claimed = _claimed_continuation(hq, store)
    engine = _AppendEngine(store)
    issued = yc.continuation_claim_for_item(
        claimed, engine=engine, event_store=store,
        issue_fn=lambda engine, **kwargs: {
            "issued": False, "reason": "claim_not_durable", "claim": None,
        },
        cancel_probe=lambda: "", expected_ingress_channel="web", now=NOW + 1.0,
    )
    assert issued["ok"] is False
    assert issued["claim_cleanup"]["status"] == "not_issued"
    scan = _yield_claim_facts(store)
    assert scan["claims"] == [] and scan["revocations"] == []


def test_misbinding_receipt_reclaims_only_this_operation_claim(hq, store):
    from llm_loop.core.loop.engine_services.run_yield_handoff import issue_continuation_claim

    claimed = _claimed_continuation(hq, store)
    qid = str(claimed["queue_id"])
    engine = _AppendEngine(store)
    foreign = issue_continuation_claim(
        engine, **{**_issue_kwargs(claimed), "operation_id": "other-operation"}
    )
    assert foreign["issued"] is True

    def _issue_then_misbinding(engine, **kwargs):
        real = issue_continuation_claim(engine, **kwargs)
        claim = dict(real["claim"])
        claim["operation_id"] = "other-operation"
        return {"issued": True, "reason": "", "claim": claim}

    issued = yc.continuation_claim_for_item(
        claimed, engine=engine, event_store=store, issue_fn=_issue_then_misbinding,
        cancel_probe=lambda: "", expected_ingress_channel="web", now=NOW + 1.0,
    )
    assert issued["ok"] is False
    assert issued["detail"] == "claim_binding_mismatch"
    scan = _yield_claim_facts(store)
    ours = [
        str(row["payload"]["claim_id"])
        for row in scan["claims"]
        if str(row["payload"].get("operation_id") or "") == qid
    ]
    assert len(ours) == 1
    revoked = _claim_ids(scan["revocations"])
    assert ours[0] in revoked
    assert str(foreign["claim"]["claim_id"]) not in revoked     # 他人 operation 凭证不误撤


def test_revoke_failure_is_visible_unresolved_and_never_reported_as_success(hq, store):
    from llm_loop.core.loop.engine_services.run_yield_handoff import issue_continuation_claim

    claimed = _claimed_continuation(hq, store)
    engine = _AppendEngine(store)

    def _issue_then_garbage(engine, **kwargs):
        issue_continuation_claim(engine, **kwargs)
        return "issued"

    issued = yc.continuation_claim_for_item(
        claimed, engine=engine, event_store=store, issue_fn=_issue_then_garbage,
        revoke_fn=lambda engine, **kwargs: {
            "revoked": False, "reason": "revocation_not_durable",
        },
        cancel_probe=lambda: "", expected_ingress_channel="web", now=NOW + 1.0,
    )
    assert issued["ok"] is False
    cleanup = issued["claim_cleanup"]
    assert cleanup["status"] == "unresolved"
    assert cleanup["revoked"] == []
    assert len(cleanup["claim_ids"]) == 1
    assert issued["unresolved_claim_ids"] == cleanup["claim_ids"]
    scan = _yield_claim_facts(store)
    assert scan["revocations"] == []      # 未撤销即不得声称成功


def test_facts_unreadable_after_issuance_is_visible_unresolved(hq, tmp_path):
    from llm_loop.core.loop.engine_services.run_yield_handoff import issue_continuation_claim

    store = _FlakyReadStore(tmp_path / "events")
    claimed = _claimed_continuation(hq, store)
    engine = _AppendEngine(store)

    def _issue_then_break_reads(engine, **kwargs):
        issue_continuation_claim(engine, **kwargs)
        store.break_reads = True
        return "issued"

    issued = yc.continuation_claim_for_item(
        claimed, engine=engine, event_store=store, issue_fn=_issue_then_break_reads,
        cancel_probe=lambda: "", expected_ingress_channel="web", now=NOW + 1.0,
    )
    assert issued["ok"] is False
    cleanup = issued["claim_cleanup"]
    assert cleanup["status"] == "unresolved"
    assert cleanup["reason"].startswith("facts_unreadable")
    assert cleanup["revoked"] == []


def test_reclaim_skips_consumed_claim_and_revokes_only_live_one(hq, store):
    from llm_loop.core.loop.engine_services.run_yield_handoff import issue_continuation_claim

    claimed = _claimed_continuation(hq, store)
    engine = _AppendEngine(store)
    first = issue_continuation_claim(engine, **_issue_kwargs(claimed))
    assert first["issued"] is True
    store.append(SID, "run.yield_continuation", {
        "schema": "run.yield_continuation/v1",
        "session_id": SID,
        "claim_id": str(first["claim"]["claim_id"]),
        "new_run_generation": "gen-next-1",
    })
    second = issue_continuation_claim(
        engine, **{**_issue_kwargs(claimed), "now": NOW + 1.0}
    )
    assert second["issued"] is True

    issued = yc.continuation_claim_for_item(
        claimed, engine=engine, event_store=store,
        issue_fn=lambda engine, **kwargs: "issued",
        cancel_probe=lambda: "", expected_ingress_channel="web", now=NOW + 2.0,
    )
    assert issued["ok"] is False
    scan = _yield_claim_facts(store)
    assert _claim_ids(scan["revocations"]) == [str(second["claim"]["claim_id"])]
    assert str(first["claim"]["claim_id"]) not in _claim_ids(scan["revocations"])
    assert issued["claim_cleanup"]["status"] == "revoked"


def test_success_path_issues_claim_and_revokes_nothing(hq, store):
    claimed = _claimed_continuation(hq, store)
    engine = _AppendEngine(store)
    issued = yc.continuation_claim_for_item(
        claimed, engine=engine, event_store=store,
        cancel_probe=lambda: "", expected_ingress_channel="web", now=NOW + 1.0,
    )
    assert issued["ok"] is True, issued
    assert str(issued["claim"]["operation_id"]) == str(claimed["queue_id"])
    assert "claim_cleanup" not in issued
    scan = _yield_claim_facts(store)
    assert len(scan["claims"]) == 1
    assert scan["revocations"] == []


def test_pre_issuer_refusal_does_not_reclaim(hq, store, monkeypatch):
    claimed = _claimed_continuation(hq, store)
    monkeypatch.setattr(yc, "_default_issuer", lambda: None)
    issued = yc.continuation_claim_for_item(
        claimed, engine=_AppendEngine(store), event_store=store,
        cancel_probe=lambda: "", expected_ingress_channel="web", now=NOW + 1.0,
    )
    assert issued["reason_code"] == yc.RC_ISSUER_UNAVAILABLE
    assert "claim_cleanup" not in issued
    scan = _yield_claim_facts(store)
    assert scan["claims"] == [] and scan["revocations"] == []
