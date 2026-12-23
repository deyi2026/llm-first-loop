"""V12-B5 安全让出/已结算截断统一接续：权威判据、账本 CAS、凭据签发与负例。

真实对象：HumanTurnQueue（真实落盘与跨进程锁）、EventStore（真实事件流）。
判据只采信 D 侧 durable ``run.yield_handoff`` 事实；机械推断一律不作准入依据。
"""

from __future__ import annotations

import sys
import time
from types import SimpleNamespace

import pytest

from llm_loop.event_log.store import EventStore
from llm_loop.web import yield_continuation as yc
from llm_loop.web.human_turn_queue import (
    HANDOFF_PENDING_STATUS,
    YIELD_CONTINUATION_ORIGIN,
    HumanTurnQueue,
)

SID = "sess-yield-b5"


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
        "task_id": "unknown",
        "rounds_completed": 6,
        "reason_codes": ["round_budget_exhausted"],
        "progress_evidence": {},
        "round_budget": {"status": "known", "max_iterations": 40},
        "task_budget": {"status": "known", "phase": "active"},
        "tool_settlement": {
            "status": "known",
            "unsettled": [],
            "pending_receipt_recovery": [],
            "settled_refs": ["ex-1"],
            "refs_truncated": False,
            "stream_last_seq": 12,
        },
        "obligations": {"status": "known", "outstanding": 0, "ids": [], "ids_truncated": False},
        "ingress": {"status": "known", "channel": "web", "entry": "web", "delegated": False},
        "unfinished": {"pending_tool_declarations": 0},
        "model_policy": {"status": "known", "model_label": "", "session_model_override": ""},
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


def _seed(store, *, payload=None, run_end=True, ingress_after=False, continuation=False, sid=SID):
    store.append(sid, "message.appended", {"role": "user"})
    handoff = store.append(sid, "run.yield_handoff", payload if payload is not None else _payload())
    if continuation:
        store.append(
            sid,
            "run.yield_continuation",
            {
                "schema": "run.yield_continuation/v1",
                "session_id": sid,
                "handoff_seq": int(handoff.seq),
                "origin_run_generation": "gen-origin-1",
                "new_run_generation": "gen-next-1",
            },
        )
    if run_end:
        store.append(sid, "run.end", {"reason": "yield_bounded_protection"})
    if ingress_after:
        store.append(sid, "message.appended", {"role": "user"})
    return handoff


def _engine(store):
    """最小 engine 桩（签发入口由 D 侧模块提供；本文件只测 B 侧判据与边界）。"""

    return SimpleNamespace(_event_store=store)


def _stub_issuer(calls, *, issued=True, reason="", mutate=None):
    def _issue(engine, *, session_id, handoff_seq, issuer, operation_id, now=None):
        calls.append(
            {
                "session_id": session_id,
                "handoff_seq": handoff_seq,
                "issuer": issuer,
                "operation_id": operation_id,
            }
        )
        claim = {
            "schema": "run.yield_continuation_claim/v2",
            "claim_id": "cid-stub-1",
            "session_id": session_id,
            "handoff_seq": handoff_seq,
            "handoff_idempotency_key": "key-abc",
            "issuer": issuer,
            "operation_id": operation_id,
            "ingress_channel": "web",
            "origin_run_generation": "gen-origin-1",
            "issued_at": now,
            "expires_at": (now or time.time()) + 900,
        }
        if mutate:
            mutate(claim)
        if not issued:
            return {"issued": False, "reason": reason or "refused", "claim": None}
        return {"issued": True, "reason": "", "claim": claim, "seq": 99}

    return _issue


def _ready(hq, store, **kw):
    """建立 + 提升 + server-fallback 领取一条接续项（返回 claimed item）。"""

    receipt = yc.record_yield_continuation(hq, session_id=SID, event_store=store, now=time.time())
    assert receipt["recorded"] is True, receipt
    rows = yc.promote_due_continuations(hq, event_store=store, now=time.time())
    assert rows and rows[0]["decision"] == "admit" and rows[0]["applied"] is True, rows
    claimed = hq.dispatch_claim(SID, claimed_by="server-fallback")
    assert claimed is not None and claimed["origin"] == YIELD_CONTINUATION_ORIGIN
    return claimed


# ── 判据 ────────────────────────────────────────────────────────────────────


def test_verdict_admits_settled_yield_handoff(store):
    _seed(store)
    verdict = yc.yield_fact_verdict(store, SID)
    assert verdict["admit"] is True, verdict
    assert verdict["remaining_budget"] == 34
    assert verdict["ingress_channel"] == "web"
    assert verdict["idempotency_key"] == "key-abc"


def test_verdict_requires_authoritative_facts(store):
    # 会话无事件流：事实不可读 → fail-closed（不得当作「无 handoff 可放行」）。
    assert yc.yield_fact_verdict(store, SID)["reason_code"] == yc.RC_FACTS_UNAVAILABLE
    # 会话有事件但无权威 handoff → 明确 RC_NO_HANDOFF（不自动放行）。
    store.append(SID, "message.appended", {"role": "user"})
    store.append(SID, "run.end", {"reason": "completed"})
    assert yc.yield_fact_verdict(store, SID)["reason_code"] == yc.RC_NO_HANDOFF
    assert yc.yield_fact_verdict(None, SID)["reason_code"] == yc.RC_FACTS_UNAVAILABLE


def test_verdict_waits_for_run_end(store):
    _seed(store, run_end=False)
    verdict = yc.yield_fact_verdict(store, SID)
    assert verdict["admit"] is False
    assert verdict["reason_code"] == yc.RC_RUN_NOT_ENDED


def test_verdict_rejects_unsettled_obligations_and_side_effects(store):
    sid = SID + "-obl"
    _seed(store, sid=sid, payload=_payload(session_id=sid, obligations={"status": "known", "outstanding": 1, "ids": ["c1"]}))
    assert yc.yield_fact_verdict(store, sid)["reason_code"] == yc.RC_OBLIGATIONS_OUTSTANDING
    sid2 = SID + "-unsettled"
    _seed(
        store,
        sid=sid2,
        payload=_payload(
            session_id=sid2,
            tool_settlement={"status": "known", "unsettled": ["ex-open"], "pending_receipt_recovery": []},
        ),
    )
    assert yc.yield_fact_verdict(store, sid2)["reason_code"] == yc.RC_SIDE_EFFECTS_UNSETTLED
    sid3 = SID + "-pending-recovery"
    _seed(
        store,
        sid=sid3,
        payload=_payload(
            session_id=sid3,
            tool_settlement={"status": "known", "unsettled": [], "pending_receipt_recovery": ["ex-1"]},
        ),
    )
    assert yc.yield_fact_verdict(store, sid3)["reason_code"] == yc.RC_SIDE_EFFECTS_UNSETTLED


def test_verdict_rejects_unknown_side_effects_and_obligations(store):
    sid = SID + "-unknown"
    _seed(store, sid=sid, payload=_payload(session_id=sid, tool_settlement={"status": "unknown"}))
    assert yc.yield_fact_verdict(store, sid)["reason_code"] == yc.RC_SIDE_EFFECTS_UNKNOWN
    sid2 = SID + "-obl"
    _seed(store, sid=sid2, payload=_payload(session_id=sid2, obligations={"status": "unknown"}))
    assert yc.yield_fact_verdict(store, sid2)["reason_code"] == yc.RC_OBLIGATIONS_UNKNOWN


def test_verdict_rejects_exhausted_and_unknown_budget(store):
    sid = SID + "-exh"
    _seed(
        store,
        sid=sid,
        payload=_payload(session_id=sid, rounds_completed=40, round_budget={"status": "known", "max_iterations": 40}),
    )
    assert yc.yield_fact_verdict(store, sid)["reason_code"] == yc.RC_ROUND_BUDGET_EXHAUSTED
    sid2 = SID + "-unk"
    _seed(store, sid=sid2, payload=_payload(session_id=sid2, round_budget={"status": "unknown"}))
    assert yc.yield_fact_verdict(store, sid2)["reason_code"] == yc.RC_ROUND_BUDGET_UNKNOWN
    sid3 = SID + "-revoked"
    _seed(
        store,
        sid=sid3,
        payload=_payload(session_id=sid3, task_budget={"status": "known", "phase": "stopped"}),
    )
    assert yc.yield_fact_verdict(store, sid3)["reason_code"] == yc.RC_TASK_BUDGET_REVOKED


def test_verdict_rejects_already_continued_and_new_ingress(store):
    sid = SID + "-cont"
    _seed(store, sid=sid, payload=_payload(session_id=sid), continuation=True)
    assert yc.yield_fact_verdict(store, sid)["reason_code"] == yc.RC_ALREADY_CONTINUED
    sid2 = SID + "-ing"
    _seed(store, sid=sid2, payload=_payload(session_id=sid2), ingress_after=True)
    assert yc.yield_fact_verdict(store, sid2)["reason_code"] == yc.RC_SUPERSEDED_BY_INGRESS


def test_verdict_rejects_claim_policy_and_unknown_ingress(store):
    sid = SID + "-policy"
    _seed(
        store,
        sid=sid,
        payload=_payload(
            session_id=sid,
            continuation={
                "requires_continuation_claim": False,
                "auto_attach_authorized": True,
                "idempotency_key": "key-abc",
            },
        ),
    )
    assert yc.yield_fact_verdict(store, sid)["reason_code"] == yc.RC_CLAIM_POLICY
    sid2 = SID + "-ing-unknown"
    _seed(store, sid=sid2, payload=_payload(session_id=sid2, ingress={"status": "unknown"}))
    assert yc.yield_fact_verdict(store, sid2)["reason_code"] == yc.RC_INGRESS


def test_verdict_rejects_unknown_model_policy_and_pending_declarations(store):
    sid = SID + "-model"
    _seed(store, sid=sid, payload=_payload(session_id=sid, model_policy={"status": "unknown"}))
    assert yc.yield_fact_verdict(store, sid)["reason_code"] == yc.RC_MODEL_POLICY_UNKNOWN
    sid2 = SID + "-decl"
    _seed(
        store,
        sid=sid2,
        payload=_payload(session_id=sid2, unfinished={"pending_tool_declarations": 2}),
    )
    assert yc.yield_fact_verdict(store, sid2)["reason_code"] == yc.RC_PENDING_TOOL_DECLARATIONS


def test_verdict_binds_to_latest_handoff(store):
    _seed(store)
    later = store.append(
        SID,
        "run.yield_handoff",
        _payload(idempotency_key="x", continuation={
            "requires_continuation_claim": True,
            "auto_attach_authorized": False,
            "idempotency_key": "key-second",
        }),
    )
    store.append(SID, "run.end", {"reason": "max_iterations"})
    verdict = yc.yield_fact_verdict(store, SID)
    assert verdict["admit"] is True
    assert verdict["handoff_seq"] == int(later.seq)
    stale = yc.yield_fact_verdict(store, SID, expected_handoff_seq=1)
    assert stale["admit"] is False and stale["reason_code"] == yc.RC_HANDOFF_CHANGED


# ── 账本：唯一性 / 非活跃 / 提升 CAS / 撤销 / 重启 ───────────────────────────


def test_record_is_idempotent_and_item_is_non_active(hq, store):
    _seed(store)
    first = yc.record_yield_continuation(hq, session_id=SID, event_store=store, now=time.time())
    assert first["recorded"] is True
    again = yc.record_yield_continuation(hq, session_id=SID, event_store=store, now=time.time())
    assert again["recorded"] is False and again["duplicate"] is True
    items = hq.continuation_items()
    assert len(items) == 1
    assert items[0]["status"] == HANDOFF_PENDING_STATUS
    # 非活跃：不进 FIFO、不阻塞人类轮次、不可被领取。
    assert hq.list_active(SID) == []
    assert hq.dispatch_claim(SID, claimed_by="server-fallback") is None
    assert hq.dispatch_claim(SID, claimed_by="web") is None


def test_record_refused_without_authoritative_facts(hq, store):
    receipt = yc.record_yield_continuation(hq, session_id=SID, event_store=store, now=time.time())
    assert receipt["recorded"] is False
    assert receipt["reason_code"] == yc.RC_FACTS_UNAVAILABLE
    assert hq.continuation_items() == []  # 零副作用
    store.append(SID, "message.appended", {"role": "user"})
    store.append(SID, "run.end", {"reason": "completed"})
    receipt2 = yc.record_yield_continuation(hq, session_id=SID, event_store=store, now=time.time())
    assert receipt2["recorded"] is False and receipt2["reason_code"] == yc.RC_NO_HANDOFF
    assert hq.continuation_items() == []


def test_promote_requires_server_fallback_and_fresh_facts(hq, store):
    _seed(store)
    yc.record_yield_continuation(hq, session_id=SID, event_store=store, now=time.time())
    rows = yc.promote_due_continuations(hq, event_store=store, now=time.time())
    assert rows[0]["decision"] == "admit" and rows[0]["applied"] is True
    assert hq.dispatch_claim(SID, claimed_by="web") is None
    claimed = hq.dispatch_claim(SID, claimed_by="server-fallback")
    assert claimed is not None
    # 已领取后再次 promote 不得改写状态（CAS）。
    again = yc.promote_due_continuations(hq, event_store=store, now=time.time())
    assert again == []


def test_promote_holds_when_facts_unavailable(hq, store):
    _seed(store)
    yc.record_yield_continuation(hq, session_id=SID, event_store=store, now=time.time())
    rows = yc.promote_due_continuations(hq, event_store=None, now=time.time())
    assert rows[0]["decision"] == "hold"
    assert rows[0]["reason_code"] == yc.RC_FACTS_UNAVAILABLE
    assert rows[0]["applied"] is True
    item = hq.continuation_items()[0]
    assert item["status"] == HANDOFF_PENDING_STATUS
    assert item["hold_reason"] == yc.RC_FACTS_UNAVAILABLE
    assert item.get("recheck_at")  # 有界重查，不是终态


def test_promote_final_hold_not_rechecked(hq, store):
    _seed(store)
    yc.record_yield_continuation(hq, session_id=SID, event_store=store, now=time.time())
    # 事实被新的人类输入取代 → 终态 HOLD，不再自动重查。
    store.append(SID, "message.appended", {"role": "user"})
    rows = yc.promote_due_continuations(hq, event_store=store, now=time.time())
    assert rows[0]["decision"] == "hold"
    assert rows[0]["reason_code"] == yc.RC_SUPERSEDED_BY_INGRESS
    item = hq.continuation_items()[0]
    assert item.get("handoff_hold_final") is True
    assert yc.promote_due_continuations(hq, event_store=store, now=time.time()) == []


def test_cancel_revokes_before_dispatch(hq, store):
    _seed(store)
    yc.record_yield_continuation(hq, session_id=SID, event_store=store, now=time.time())
    item = hq.continuation_items()[0]
    cancelled = hq.cancel_with_item(SID, item["queue_id"], cancelled_by="user")
    assert cancelled is not None and cancelled["status"] == "cancelled"
    assert hq.dispatch_claim(SID, claimed_by="server-fallback") is None
    issued = yc.continuation_claim_for_item(
        cancelled, engine=_engine(store), cancel_probe=lambda: "", expected_ingress_channel="web"
    )
    assert issued["ok"] is False and issued["reason_code"] == yc.RC_CLAIM_ITEM_NOT_CLAIMED


def test_restart_keeps_pending_item_without_duplicate(tmp_path, store):
    _seed(store)
    hq = HumanTurnQueue(tmp_path / "queue")
    yc.record_yield_continuation(hq, session_id=SID, event_store=store, now=time.time())
    # 模拟进程重启：全新实例读同一 durable 账本。
    restarted = HumanTurnQueue(tmp_path / "queue")
    assert len(restarted.pending_continuations()) == 1
    again = yc.record_yield_continuation(restarted, session_id=SID, event_store=store, now=time.time())
    assert again["recorded"] is False and again["duplicate"] is True
    rows = yc.promote_due_continuations(restarted, event_store=store, now=time.time())
    assert rows[0]["decision"] == "admit"
    assert len(restarted.continuation_items()) == 1


def test_demote_returns_to_pending_and_requires_repromotion(hq, store):
    _seed(store)
    claimed = _ready(hq, store)
    receipt = hq.demote_continuation(
        claimed["queue_id"], reason_code=yc.RC_LIVE_BUDGET_UNKNOWN, now=time.time()
    )
    assert receipt["applied"] is True
    item = hq.continuation_items()[0]
    assert item["status"] == HANDOFF_PENDING_STATUS
    assert item.get("handoff_admitted_at") in (None, 0)
    # 未重新提升前不可领取（不得以过期 admission 启动真实 run）。
    assert hq.dispatch_claim(SID, claimed_by="server-fallback") is None


# ── 凭据签发（D 侧 durable 签发事实为权威；B 只做判据与边界）───────────────


def test_claim_issued_via_server_issuer(hq, store):
    _seed(store)
    claimed = _ready(hq, store)
    calls: list[dict] = []
    issued = yc.continuation_claim_for_item(
        claimed,
        engine=_engine(store),
        issue_fn=_stub_issuer(calls),
        cancel_probe=lambda: "",
        expected_ingress_channel="web",
    )
    assert issued["ok"] is True, issued
    claim = issued["claim"]
    assert claim["schema"] == "run.yield_continuation_claim/v2"
    assert claim["issuer"] == yc.ISSUER_ID == "human_turn_queue"
    # operation 必须绑定本队列项（引擎按 user_metadata.human_turn_queue_id 复核）。
    assert claim["operation_id"] == claimed["queue_id"]
    assert calls and calls[0]["operation_id"] == claimed["queue_id"]
    assert calls[0]["handoff_seq"] == issued["verdict"]["handoff_seq"]


def test_claim_refused_when_issuer_unavailable(hq, store, monkeypatch):
    """D 侧签发入口不在场 → fail-closed：绝不签发、绝不派发。

    「不在场」按真实契约表达：签发入口导入失败 → ``_default_issuer()`` 返回 None。
    不依赖本树是否恰好缺少 D 模块——组合树中 D 签发入口在场时本用例同样必须成立。
    """

    monkeypatch.setitem(
        sys.modules, "llm_loop.core.loop.engine_services.run_yield_handoff", None
    )
    _seed(store)
    claimed = _ready(hq, store)
    issued = yc.continuation_claim_for_item(
        claimed, engine=_engine(store), cancel_probe=lambda: "", expected_ingress_channel="web"
    )
    assert issued["ok"] is False
    assert issued["reason_code"] == yc.RC_ISSUER_UNAVAILABLE
    assert "claim" not in issued


def test_claim_refused_when_issuance_refused_or_binding_mismatch(hq, store):
    _seed(store)
    claimed = _ready(hq, store)
    refused = yc.continuation_claim_for_item(
        claimed,
        engine=_engine(store),
        issue_fn=_stub_issuer([], issued=False, reason="handoff_already_attached"),
        cancel_probe=lambda: "",
        expected_ingress_channel="web",
    )
    assert refused["ok"] is False and refused["reason_code"] == yc.RC_ISSUANCE_REFUSED
    assert refused["detail"] == "handoff_already_attached"
    mismatch = yc.continuation_claim_for_item(
        claimed,
        engine=_engine(store),
        issue_fn=_stub_issuer([], mutate=lambda c: c.update({"operation_id": "q_other"})),
        cancel_probe=lambda: "",
        expected_ingress_channel="web",
    )
    assert mismatch["ok"] is False and mismatch["detail"] == "claim_binding_mismatch"


def test_claim_refused_without_cancel_probe_or_when_cancelled(hq, store):
    _seed(store)
    claimed = _ready(hq, store)
    assert (
        yc.continuation_claim_for_item(claimed, engine=_engine(store))["reason_code"]
        == yc.RC_CANCEL_FACTS_UNAVAILABLE
    )
    cancelled = yc.continuation_claim_for_item(
        claimed, engine=_engine(store), cancel_probe=lambda: "user_cancelled"
    )
    assert cancelled["ok"] is False and cancelled["reason_code"] == yc.RC_RUN_CANCELLED
    unknown = yc.continuation_claim_for_item(
        claimed, engine=_engine(store), cancel_probe=lambda: "unknown"
    )
    assert unknown["ok"] is False and unknown["reason_code"] == yc.RC_CANCEL_FACTS_UNAVAILABLE


def test_claim_refused_on_channel_mismatch_and_live_budget(hq, store):
    _seed(store)
    claimed = _ready(hq, store)
    mismatch = yc.continuation_claim_for_item(
        claimed,
        engine=_engine(store),
        issue_fn=_stub_issuer([]),
        cancel_probe=lambda: "",
        expected_ingress_channel="feishu",
    )
    assert mismatch["ok"] is False and mismatch["reason_code"] == yc.RC_CLAIM_INGRESS_MISMATCH
    unknown_budget = yc.continuation_claim_for_item(
        claimed,
        engine=_engine(store),
        issue_fn=_stub_issuer([]),
        cancel_probe=lambda: "",
        live_budget_probe=lambda: {"status": "unknown"},
        expected_ingress_channel="web",
    )
    assert unknown_budget["ok"] is False and unknown_budget["reason_code"] == yc.RC_LIVE_BUDGET_UNKNOWN
    revoked = yc.continuation_claim_for_item(
        claimed,
        engine=_engine(store),
        issue_fn=_stub_issuer([]),
        cancel_probe=lambda: "",
        live_budget_probe=lambda: {"status": "known", "phase": "stopped"},
        expected_ingress_channel="web",
    )
    assert revoked["ok"] is False and revoked["reason_code"] == yc.RC_TASK_BUDGET_REVOKED


def test_claim_refused_when_authoritative_facts_changed(hq, store):
    _seed(store)
    claimed = _ready(hq, store)
    store.append(
        SID,
        "run.yield_handoff",
        _payload(
            continuation={
                "requires_continuation_claim": True,
                "auto_attach_authorized": False,
                "idempotency_key": "key-second",
            }
        ),
    )
    store.append(SID, "run.end", {"reason": "max_iterations"})
    issued = yc.continuation_claim_for_item(
        claimed,
        engine=_engine(store),
        issue_fn=_stub_issuer([]),
        cancel_probe=lambda: "",
        expected_ingress_channel="web",
    )
    assert issued["ok"] is False
    assert issued["reason_code"] in {yc.RC_HANDOFF_CHANGED, yc.RC_CLAIM_FACTS_CHANGED}


def test_claim_refused_for_budget_exhausted_handoff(hq, store):
    sid = SID + "-exhausted"
    _seed(
        store,
        sid=sid,
        payload=_payload(
            session_id=sid, rounds_completed=40, round_budget={"status": "known", "max_iterations": 40}
        ),
    )
    receipt = yc.record_yield_continuation(hq, session_id=sid, event_store=store, now=time.time())
    assert receipt["recorded"] is False
    assert receipt["reason_code"] == yc.RC_ROUND_BUDGET_EXHAUSTED
    assert hq.continuation_items() == []


def test_normal_item_never_gets_continuation_claim(hq, store):
    _seed(store)
    item = hq.enqueue(SID, "普通新消息")
    claimed = hq.dispatch_claim(SID, claimed_by="web")
    assert claimed is not None and claimed["queue_id"] == item["queue_id"]
    issued = yc.continuation_claim_for_item(
        claimed,
        engine=_engine(store),
        issue_fn=_stub_issuer([]),
        cancel_probe=lambda: "",
        expected_ingress_channel="web",
    )
    assert issued["ok"] is False and issued["reason_code"] == yc.RC_CLAIM_ORIGIN


# ── D2 投影 / 保留键剥离 ────────────────────────────────────────────────────


def test_continuation_view_projection(hq, store):
    _seed(store)
    yc.record_yield_continuation(hq, session_id=SID, event_store=store, now=time.time())
    rows = yc.continuation_view(hq, session_id=SID)
    assert len(rows) == 1
    row = rows[0]
    assert row["kind"] == "run.yield_handoff"
    assert row["state"] == HANDOFF_PENDING_STATUS
    assert row["reason_code"] == yc.RC_WAITING
    assert row["recovery_condition"]
    assert row["remaining_budget"] == 34
    assert row["result_state"]["unsettled"] == []
    assert "unknown_fields" in row
    assert yc.continuation_view(hq, session_id="other") == []


def test_reserved_claim_key_is_stripped_from_http_metadata():
    routes = pytest.importorskip("llm_loop.web.routes")
    cleaned = routes._sanitized_user_metadata(
        {"attachments": [], "yield_continuation_claim": {"schema": "run.yield_continuation_claim/v2"}}
    )
    assert cleaned == {"attachments": []}
    assert routes._sanitized_user_metadata({"yield_continuation_claim": {}}) is None
    assert routes._sanitized_user_metadata(None) is None


# ── 2026-12-23：同一未验证句柄集连续让出 → 停止自动接续（活锁有界） ─────────


def _unverified_payload(job_id="job-x", **over):
    return _payload(
        reason_codes=["awaiting_unverified_handle", "bounded_protection"],
        progress_evidence={
            "evidence": {
                "unverified_external_handles": 1,
                "unverified_external_job_refs": [job_id],
                "external_job_refs": [job_id],
            }
        },
        **over,
    )


def test_single_unverified_handle_yield_still_admits(store):
    _seed(store, payload=_unverified_payload("job-x"))
    verdict = yc.yield_fact_verdict(store, SID)
    assert verdict["admit"] is True, verdict


def test_consecutive_same_unverified_handle_yields_final_hold(store, hq):
    _seed(store, payload=_unverified_payload("job-x"))
    store.append(SID, "run.yield_handoff", _unverified_payload("job-x"))
    store.append(SID, "run.end", {"reason": "yield_bounded_protection"})
    verdict = yc.yield_fact_verdict(store, SID)
    assert verdict["admit"] is False
    assert verdict["reason_code"] == yc.RC_UNVERIFIED_HANDLE_STALL
    assert yc.RC_UNVERIFIED_HANDLE_STALL in yc.FINAL_HOLD_REASONS
    assert yc.RC_UNVERIFIED_HANDLE_STALL in yc.HOLD_RECOVERY_CONDITIONS

    receipt = yc.record_yield_continuation(hq, session_id=SID, event_store=store, now=time.time())
    assert receipt["recorded"] is False
    assert receipt["reason_code"] == yc.RC_UNVERIFIED_HANDLE_STALL
    assert hq.continuation_items() == []
    assert yc.promote_due_continuations(hq, event_store=store, now=time.time()) == []


def test_stall_detected_for_legacy_handoff_without_new_field(store):
    """旧 handoff（无 unverified_external_job_refs）回退 external_job_refs 仍能识别。"""

    legacy = _payload(
        reason_codes=["awaiting_unverified_handle", "bounded_protection"],
        progress_evidence={
            "evidence": {
                "unverified_external_handles": 1,
                "external_job_refs": ["job-old"],
            }
        },
    )
    _seed(store, payload=legacy)
    store.append(SID, "run.yield_handoff", dict(legacy))
    store.append(SID, "run.end", {"reason": "yield_bounded_protection"})
    assert yc.yield_fact_verdict(store, SID)["reason_code"] == yc.RC_UNVERIFIED_HANDLE_STALL


def test_consecutive_different_unverified_handle_sets_admit(store):
    _seed(store, payload=_unverified_payload("job-x"))
    store.append(SID, "run.yield_handoff", _unverified_payload("job-y"))
    store.append(SID, "run.end", {"reason": "yield_bounded_protection"})
    assert yc.yield_fact_verdict(store, SID)["admit"] is True


def test_stall_resets_when_human_ingress_between_handoffs(store):
    """两次同句柄让出之间夹有人类输入 → 不算“连续”活锁（第一次已被用户输入取代）。"""

    _seed(store, payload=_unverified_payload("job-x"))
    store.append(SID, "message.appended", {"role": "user"})
    store.append(SID, "run.yield_handoff", _unverified_payload("job-x"))
    store.append(SID, "run.end", {"reason": "yield_bounded_protection"})
    verdict = yc.yield_fact_verdict(store, SID)
    assert verdict["admit"] is True, verdict
    assert verdict["reason_code"] != yc.RC_UNVERIFIED_HANDLE_STALL


def test_consecutive_unverified_yields_then_abandoned_handle_no_longer_stalls(store):
    """abandoned 终态后 guard 不再产生 awaiting_unverified_handle 让出（端到端不变量）。"""

    # 这里验证的是判据侧：最新 handoff 不再带 awaiting 原因（因句柄已终态），
    # 即使历史上有同名句柄的 awaiting handoff，也不判 stall。
    _seed(store, payload=_unverified_payload("job-x"))
    store.append(SID, "run.end", {"reason": "yield_bounded_protection"})
    store.append(SID, "run.yield_handoff", _payload())
    store.append(SID, "run.end", {"reason": "yield_bounded_protection"})
    verdict = yc.yield_fact_verdict(store, SID)
    assert verdict["admit"] is True, verdict
