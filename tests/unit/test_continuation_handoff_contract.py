"""V13 阶段2（lane-d3b05e2e）：接续项 handoff 幂等键前后端契约。

- 投影（continuation_items）必须把 ``handoff_id`` 提升到顶层：前端从
  ``item.handoff_id`` 取值，不再挖掘 ``handoff`` facts 深层；
- handoff facts 缺失形态（异构条目）投影为空串，前端据空值禁用
  reapply/settle 按钮，而不是发出必 409/422 的请求；
- wrong handoff_id 的 recheck 语义保持 ``yield_continuation_facts_changed``
  （routes 层将其映射为中文“条目权威事实已变化”可操作指引）。

真实对象：HumanTurnQueue（真实落盘）、EventStore（真实事件流）。
"""

from __future__ import annotations

import pytest

from llm_loop.event_log.store import EventStore
from llm_loop.web import yield_continuation as yc
from llm_loop.web.human_turn_queue import (
    HANDOFF_PENDING_STATUS,
    HumanTurnQueue,
)

NOW = 1_000_000.0
SID = "sess-contract"


@pytest.fixture()
def store(tmp_path):
    return EventStore(str(tmp_path / "events.jsonl"))


@pytest.fixture()
def hq(tmp_path):
    return HumanTurnQueue(str(tmp_path / "hq"))


def _payload(handoff_id="hf-contract-1", **over):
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
    payload["handoff_id"] = handoff_id
    payload.update(over)
    return payload


def _seed(store, *, handoff_id="hf-contract-1"):
    store.append(SID, "message.appended", {"role": "user"})
    store.append(SID, "run.yield_handoff", _payload(handoff_id=handoff_id))
    store.append(SID, "run.end", {"reason": "yield_bounded_protection"})


def _item(hq, qid):
    return next(it for it in hq.continuation_items() if it["queue_id"] == qid)


def test_projection_exposes_top_level_handoff_id(hq, store):
    _seed(store)
    rec = yc.record_yield_continuation(hq, session_id=SID, event_store=store, now=NOW)
    assert rec["recorded"] is True
    item = _item(hq, rec["queue_id"])
    assert item["status"] == HANDOFF_PENDING_STATUS
    # 契约：顶层 handoff_id 与 facts 深层一致——前端唯一取值路径。
    # （handoff_id 由账本层生成 ycont_* 权威值，run 上报值不被采用。）
    assert item["handoff_id"] == item["handoff"]["handoff_id"]
    assert item["handoff_id"].startswith("ycont_")


def test_projection_tolerates_missing_handoff_facts(hq):
    view = HumanTurnQueue._public({"queue_id": "q-x", "status": "pending"})
    assert view["handoff_id"] == ""


def test_wrong_handoff_id_keeps_facts_changed_semantics(hq, store):
    _seed(store, handoff_id="hf-real-1")
    rec = yc.record_yield_continuation(hq, session_id=SID, event_store=store, now=NOW)
    qid = rec["queue_id"]
    store.append(SID, "message.appended", {"role": "user"})
    yc.promote_due_continuations(hq, event_store=store, now=NOW + 100.0)
    assert _item(hq, qid)["handoff_hold_final"] is True
    real_id = _item(hq, qid)["handoff_id"]
    # 前端拿着过期/自造 handoff_id（刷新前的旧列表）→ routes 层映射为中文指引。
    wrong = hq.request_continuation_recheck(
        qid, expected_handoff_id="hf-stale-from-frontend", now=NOW + 200.0
    )
    assert wrong["applied"] is False
    assert wrong["reason_code"] == "yield_continuation_facts_changed"
    ok = hq.request_continuation_recheck(
        qid, expected_handoff_id=real_id, now=NOW + 200.0
    )
    assert ok["applied"] is True
