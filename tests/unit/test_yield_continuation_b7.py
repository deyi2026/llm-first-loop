"""V12-B7：交接事实块（截断/过载）权威性闸（D9 §4.5）。

真实对象：HumanTurnQueue（真实落盘）、EventStore（真实事件流）；不启动任何服务。
只覆盖本轮新增闸；既有判据由 test_yield_continuation*.py 覆盖。
"""

from __future__ import annotations

import time

import pytest

from llm_loop.event_log.store import EventStore
from llm_loop.web import yield_continuation as yc
from llm_loop.web.human_turn_queue import HumanTurnQueue

SID = "sess-yield-b7"
GEN = "gen-origin-b7"
NOW = time.time()

_TRUNC_OK = {
    "status": "known",
    "run_generation": GEN,
    "fact_seq": 7,
    "readback_verified": True,
    "executed": False,
    "blocked_receipts_durable": True,
    "partial_sha256": "ab" * 32,
    "artifact_ref": "truncation:" + "cd" * 32,
    "scope": "final_answer",
}
_OVERLOAD_OK = {
    "status": "known",
    "run_generation": GEN,
    "fact_seq": 3,
    "auto_recoverable": True,
}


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
        "origin_run_generation": GEN,
        "rounds_completed": 2,
        "reason_codes": ["truncation_settled"],
        "round_budget": {"status": "known", "max_iterations": 8},
        "task_budget": {"status": "not_bound"},
        "tool_settlement": {"status": "known", "unsettled": [], "pending_receipt_recovery": []},
        "obligations": {"status": "known", "outstanding": 0},
        "ingress": {"status": "known", "channel": "web", "entry": "web", "delegated": False},
        "unfinished": {
            "pending_tool_declarations": 0,
            "blocked_tool_declarations": 1,
            "blocked_receipts_durable": True,
            "truncated_remainder": True,
        },
        "overload": {"status": "absent", "reason": "not_provided"},
        "truncation": dict(_TRUNC_OK),
        "model_policy": {"status": "known", "model_label": "minimax/M4"},
        "continuation": {
            "requires_continuation_claim": True,
            "auto_attach_authorized": False,
            "idempotency_key": "key-b7",
        },
        "created_at": 1000.0,
    }
    payload.update(over)
    return payload


def _seed(store, payload):
    store.append(SID, "message.appended", {"role": "user"})
    handoff = store.append(SID, "run.yield_handoff", payload)
    store.append(SID, "run.end", {"reason": "yield_truncation"})
    return handoff


def _verdict(store, payload):
    _seed(store, payload)
    return yc.yield_fact_verdict(store, SID)


# ── 截断块：权威才可建立可派发接续项 ────────────────────────────────────────


def test_authoritative_truncation_admits(store):
    v = _verdict(store, _payload())
    assert v["admit"] is True, v


@pytest.mark.parametrize(
    "mutate",
    [
        pytest.param(lambda b: b.pop("run_generation"), id="legacy_no_generation"),
        pytest.param(lambda b: b.pop("fact_seq"), id="no_fact_seq"),
        pytest.param(lambda b: b.update(fact_seq=0), id="fact_seq_zero"),
        pytest.param(lambda b: b.update(fact_seq=True), id="fact_seq_bool"),
        pytest.param(lambda b: b.update(fact_seq="7"), id="fact_seq_str"),
        pytest.param(lambda b: b.update(run_generation="gen-other"), id="generation_mismatch"),
        pytest.param(lambda b: b.update(run_generation="unknown"), id="generation_unknown"),
        pytest.param(lambda b: b.update(readback_verified=False), id="readback_unverified"),
        pytest.param(lambda b: b.update(executed=True), id="executed_true"),
        pytest.param(lambda b: b.update(blocked_receipts_durable=False), id="receipts_not_durable"),
        pytest.param(lambda b: b.update(partial_sha256=""), id="empty_partial_sha"),
        pytest.param(lambda b: b.update(artifact_ref=""), id="empty_artifact_ref"),
        pytest.param(lambda b: b.update(status="unknown"), id="status_unknown"),
    ],
)
def test_non_authoritative_truncation_rejected(store, mutate):
    block = dict(_TRUNC_OK)
    mutate(block)
    v = _verdict(store, _payload(truncation=block))
    assert v["admit"] is False
    assert v["reason_code"] == yc.RC_TRUNCATION_FACTS_NOT_AUTHORITATIVE


def test_absent_truncation_block_admits(store):
    v = _verdict(
        store,
        _payload(reason_codes=["round_budget_exhausted"], truncation={"status": "absent"}),
    )
    assert v["admit"] is True, v


def test_missing_truncation_block_is_not_applicable(store):
    payload = _payload()
    payload.pop("truncation")
    v = _verdict(store, payload)
    assert v["admit"] is True, v


def test_truncation_block_known_without_reason_code_not_over_blocked(store):
    """D 侧写盘闸只在 reason 声明时要求权威；B 不得比 D 更严（避免误拦轮边界交接）。"""

    v = _verdict(store, _payload(reason_codes=["round_budget_exhausted"]))
    assert v["admit"] is True, v


# ── 过载块同口径 ────────────────────────────────────────────────────────────


def test_authoritative_overload_admits(store):
    v = _verdict(
        store,
        _payload(
            reason_codes=["overload_exhausted"],
            truncation={"status": "absent"},
            overload=dict(_OVERLOAD_OK),
        ),
    )
    assert v["admit"] is True, v


@pytest.mark.parametrize(
    "mutate",
    [
        pytest.param(lambda b: b.pop("run_generation"), id="legacy_no_generation"),
        pytest.param(lambda b: b.pop("fact_seq"), id="no_fact_seq"),
        pytest.param(lambda b: b.update(run_generation="gen-other"), id="generation_mismatch"),
        pytest.param(lambda b: b.update(auto_recoverable=False), id="not_auto_recoverable"),
        pytest.param(lambda b: b.update(status="unknown"), id="status_unknown"),
    ],
)
def test_non_authoritative_overload_rejected(store, mutate):
    block = dict(_OVERLOAD_OK)
    mutate(block)
    v = _verdict(
        store,
        _payload(
            reason_codes=["overload_exhausted"],
            truncation={"status": "absent"},
            overload=block,
        ),
    )
    assert v["admit"] is False
    assert v["reason_code"] == yc.RC_OVERLOAD_FACTS_NOT_AUTHORITATIVE


# ── 零副作用：不建立接续项；已有项终态 HOLD ─────────────────────────────────


def test_record_creates_no_item_for_non_authoritative_truncation(store, hq):
    block = dict(_TRUNC_OK)
    block.pop("run_generation")
    _seed(store, _payload(truncation=block))
    rec = yc.record_yield_continuation(hq, session_id=SID, event_store=store, now=NOW)
    assert rec["recorded"] is False
    assert rec["reason_code"] == yc.RC_TRUNCATION_FACTS_NOT_AUTHORITATIVE
    assert hq.continuation_items() == []
    assert yc.promote_due_continuations(hq, event_store=store, now=NOW) == []


def test_existing_item_held_final_for_non_authoritative_truncation(store, hq):
    """旧 B 版本已写入的接续项（事实不权威）在新闸下必须终态 HOLD，不再自动重查。"""

    block = dict(_TRUNC_OK)
    block.pop("run_generation")  # 旧格式截断事实：无 generation 绑定
    handoff = _seed(store, _payload(truncation=block))
    legacy_facts = {
        "handoff_id": "ycont_legacy01",
        "kind": "run.yield_handoff",
        "session_id": SID,
        "handoff_seq": int(handoff.seq),
        "idempotency_key": "key-b7",
        "origin_run_generation": GEN,
        "ingress_channel": "web",
        "payload_sha256": "0" * 64,
        "reason_codes": ["truncation_settled"],
        "truncation": dict(block),
    }
    rec = hq.record_continuation(
        session_id=SID, facts=legacy_facts, message=yc.CONTINUATION_MESSAGE, now=NOW
    )
    assert rec.get("recorded") is True, rec
    rows = yc.promote_due_continuations(hq, event_store=store, now=NOW)
    assert rows and rows[0]["decision"] == "hold"
    assert rows[0]["reason_code"] == yc.RC_TRUNCATION_FACTS_NOT_AUTHORITATIVE
    items = hq.continuation_items()
    assert len(items) == 1
    assert items[0]["status"] != "queued"
    # 终态 HOLD：下一轮不再自动重查（需人工处置）。
    assert yc.promote_due_continuations(hq, event_store=store, now=NOW + 3600) == []


def test_new_reason_codes_are_final_hold_and_documented():
    for name, rc in (
        ("RC_TRUNCATION_FACTS_NOT_AUTHORITATIVE", yc.RC_TRUNCATION_FACTS_NOT_AUTHORITATIVE),
        ("RC_OVERLOAD_FACTS_NOT_AUTHORITATIVE", yc.RC_OVERLOAD_FACTS_NOT_AUTHORITATIVE),
    ):
        assert rc in yc.FINAL_HOLD_REASONS
        assert rc in yc.HOLD_RECOVERY_CONDITIONS
        assert name in yc.__all__
