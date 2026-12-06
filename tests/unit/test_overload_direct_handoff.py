"""V12-529-B4：普通直接发送（无 queue_id）事故入口 + 唯一队列绑定（只采信权威事实）。

真实对象：HumanTurnQueue（真实落盘/跨进程锁）、EventStore（真实事件流）。
时钟全部经参数注入，不 sleep。准入只采信 D 侧权威事实事件 ``overload.exhausted``；
机械判据（run.end + llm.interrupted + 状态码）仅作诊断展示，不构成准入依据。
不采信客户端 ID、不伪造 claim、不重放原消息。
"""

from __future__ import annotations

import pytest

from llm_loop.event_log.store import EventStore
from llm_loop.web import overload_handoff as oh
from llm_loop.web import yield_continuation as yc
from llm_loop.web.human_turn_queue import (
    DIRECT_OBSERVED_STATUS,
    OVERLOAD_DIRECT_ORIGIN,
    OVERLOAD_HANDOFF_ORIGIN,
    HumanTurnQueue,
)

SID = "sess-direct-b3"
NOW = 1_700_000_000.0


@pytest.fixture()
def store(tmp_path):
    return EventStore(tmp_path / "events")


@pytest.fixture()
def hq(tmp_path):
    return HumanTurnQueue(tmp_path / "queue")


def _fact_payload(
    *,
    session_id=SID,
    generation="gen-1",
    ingress_queue_id="unknown",
    ingress_event_seq=1,
    schema="overload.exhausted/v1",
    auto_recoverable=True,
    reasons=(),
    model="minimax/M4",
    status_code=529,
    physical_attempts=3,
    retries_used=2,
    retry_after_s=12.0,
    retry_after_status="present",
    output_seen=False,
    budget_status="known",
    rounds_status="known",
    task_budget_status="not_bound",
    permission_status="known",
    receipts_status="known",
    unsettled=(),
    unfinished_round=47,
    session_model_override=None,
    override_strict=False,
    goal_id="unknown",
    task_id="unknown",
):
    """按 D 侧 overload.exhausted/v1 的真实形状装配权威事实 payload（测试固定件）。"""
    return {
        "schema": schema,
        "fact_source": "engine:overload.exhausted",
        "recorded_at": NOW,
        "session_id": session_id,
        "run_generation": generation,
        "ingress": {
            "queue_id": ingress_queue_id,
            "channel": "web",
            "entry": "web",
            "turn_ref": 0,
            "event_seq": ingress_event_seq,
            "kind": "human",
            "credible": True,
            "source": "engine:turn_metadata",
        },
        "request": {
            "model": model,
            "provider": "minimax",
            "wire_protocol": "openai",
            "session_model_override": session_model_override,
            "override_strict": override_strict,
            "fallback_receipt": None,
            "status_code": status_code,
            "provider_code": "overloaded_error",
            "abort_reason": "exhausted",
            "physical_attempts": physical_attempts,
            "overload_retries_used": retries_used,
            "overload_retry_max": 2,
            "attempt_cap": 3,
            "retry_after_s": retry_after_s,
            "retry_after_status": retry_after_status,
            "output_before_rejection": output_seen,
            "output_seen_source": "observed",
            "tool_dispatch_this_round": "not_reached",
        },
        "round": {"unfinished_round": unfinished_round, "rounds_used": unfinished_round},
        "goal_id": goal_id,
        "task_id": task_id,
        "goal_task_source": "engine:no_authoritative_source",
        "budget": {
            "status": budget_status,
            "output_budget": {
                "output_budget_tokens": None,
                "output_budget_source": "model_default",
            },
            "rounds": {
                "status": rounds_status,
                "rounds_used": unfinished_round,
                "max_iterations": 500,
                "source": "historical_default",
                "runtime_override": False,
                "rounds_remaining": 500 - unfinished_round,
            },
            "task_budget": {
                "status": task_budget_status,
                "budget_id": "unknown",
                "phase": "not_bound",
            },
        },
        "permission": {
            "status": permission_status,
            "ingress_credential": True,
            "run_cancelled": False,
            "task_budget_phase": "not_bound",
        },
        "tool_receipts": {
            "status": receipts_status,
            "reason": "",
            "stream_last_seq": 10,
            "tool_events_max_seq": 4,
            "settled_count": 1,
            "settled_refs": [],
            "refs_truncated": False,
            "unsettled": list(unsettled),
            "pending_receipt_recovery": [],
            "this_round": "not_reached",
        },
        "auto_recoverable": auto_recoverable,
        "not_recoverable_reasons": list(reasons),
    }


def _append_ingress(store, sid=SID):
    """D 侧记录的 durable human ingress 事件（事实 ingress.event_seq 的来源）。"""
    return store.append(sid, "message.appended", {"role": "user"})


def _append_fact(
    store,
    *,
    ingress_seq,
    sid=SID,
    append_run_end=True,
    run_end_reason="llm_error",
    run_end_generation=None,
    **kw,
):
    kw.setdefault("ingress_event_seq", int(ingress_seq))
    payload = _fact_payload(**kw)
    fact = store.append(sid, "overload.exhausted", payload)
    run_end = None
    if append_run_end:
        run_end = store.append(
            sid,
            "run.end",
            {
                "run_generation": run_end_generation or payload["run_generation"],
                "reason": run_end_reason,
                "model_used": payload["request"]["model"],
                "rounds": payload["round"]["unfinished_round"],
                "run_incomplete": True,
            },
        )
    return {
        "ingress_seq": int(ingress_seq),
        "fact_seq": int(fact.seq),
        "run_end_seq": int(run_end.seq) if run_end is not None else None,
        "payload": payload,
    }


def _append_exhausted_run(store, *, sid=SID, **kw):
    """按 D 的真实顺序落事件：durable human ingress → overload.exhausted → run.end。"""
    ingress = _append_ingress(store, sid)
    return _append_fact(store, ingress_seq=int(ingress.seq), sid=sid, **kw)


def _append_mechanical_only(
    store,
    *,
    status=529,
    generation="gen-1",
    reason="llm_error",
    model="minimax/M4",
    partial=0,
    drafts=0,
    rounds=47,
    incomplete=True,
):
    """只落机械判据事件（无权威事实）——不得据此建立交接。"""
    store.append(SID, "llm.interrupted", {
        "reason": "llm_error",
        "error_digest": f"{status} minimax HTTP {status}: Overloaded",
        "partial_chars": partial,
        "tool_call_draft_count": drafts,
    })
    store.append(SID, "run.end", {
        "run_generation": generation, "reason": reason, "model_used": model,
        "rounds": rounds, "run_incomplete": incomplete,
    })


def _observe(hq, store, now=NOW, **kw):
    return oh.observe_direct_turn(hq, session_id=SID, event_store=store, now=now, **kw)


def _handoff_items(hq):
    return [it for it in hq.snapshot_items() if it.get("origin") == OVERLOAD_HANDOFF_ORIGIN]


# ── 绑定：唯一实例，异实例拒绝 ────────────────────────────────────────────────

def test_bind_binds_unique_queue_and_refuses_second_ledger():
    engine = type("E", (), {})()
    first, second = object(), object()
    assert oh.bind_overload_handoff_queue(engine, first) is True
    assert engine.overload_handoff_queue is first
    assert engine.overload_handoff_recorder is oh.record_overload_handoff
    assert oh.bind_overload_handoff_queue(engine, first) is True  # 同实例幂等
    assert oh.bind_overload_handoff_queue(engine, second) is False  # 拒绝双账本
    assert engine.overload_handoff_queue is first
    assert engine.overload_handoff_recorder is oh.record_overload_handoff
    assert oh.bind_overload_handoff_queue(None, first) is False
    assert oh.bind_overload_handoff_queue(engine, None) is False


# ── 观察项：不存原消息、不伪造 claim、不可领取 ───────────────────────────────

def test_observation_is_non_active_and_carries_no_message_or_claim(hq, store):
    receipt = _observe(hq, store, model="minimax/M4", workspace_scope="/ws")
    assert receipt["observed"] is True
    assert receipt["reason_code"] == "overload_direct_observed"
    item = next(it for it in hq.snapshot_items() if it.get("origin") == OVERLOAD_DIRECT_ORIGIN)
    assert item["status"] == DIRECT_OBSERVED_STATUS
    assert item["message"] == ""  # 禁止重放原消息
    for forbidden in ("claimed_at", "claimed_by", "accepted_run_generation"):
        assert not item.get(forbidden)  # 不伪造 claim
    assert hq.list_active(SID) == []
    assert hq.dispatch_claim(SID, claimed_by="web") is None
    assert hq.dispatch_claim(SID, claimed_by="server-fallback") is None


def test_observation_duplicate_is_idempotent(hq, store):
    first = _observe(hq, store)
    # 身份键由服务端生成：客户端无法指定（observe_direct_turn 不接受 ingress_id）。
    assert first["ingress_id"].startswith("obs_")
    again = hq.record_direct_observation(
        session_id=SID,
        baseline_seq=first["baseline_seq"],
        now=NOW + 1,
        ingress_id=first["ingress_id"],
    )
    assert again["observed"] is False and again["duplicate"] is True
    assert len([it for it in hq.snapshot_items() if it.get("origin") == OVERLOAD_DIRECT_ORIGIN]) == 1
    second = _observe(hq, store, now=NOW + 2)
    assert second["observed"] is True and second["ingress_id"] != first["ingress_id"]


def test_observation_zero_side_effect_when_stream_unavailable(hq):
    class _Disabled:
        enabled = False

    receipt = oh.observe_direct_turn(hq, session_id=SID, event_store=_Disabled(), now=NOW)
    assert receipt["observed"] is False
    assert receipt["reason_code"] == oh.RC_DIRECT_STREAM_UNAVAILABLE
    assert hq.snapshot_items() == []


def test_observation_zero_side_effect_when_baseline_unreadable(hq):
    class _Boom:
        enabled = True

        def last_seq(self, session_id):
            raise OSError("boom")

    receipt = oh.observe_direct_turn(hq, session_id=SID, event_store=_Boom(), now=NOW)
    assert receipt["observed"] is False
    assert receipt["reason_code"] == oh.RC_DIRECT_STREAM_UNAVAILABLE
    assert hq.snapshot_items() == []


# ── 建立：只采信权威 overload.exhausted 事实 ────────────────────────────────

@pytest.mark.parametrize("status", [429, 503, 529])
def test_direct_observation_never_establishes_second_dispatchable_item(hq, store, status):
    """V12-B6（D8 §4.2）：直接入口观察项不再建立可派发交接项——只绑定/过期。

    过载恢复的唯一可派发权威 = D 侧 run.yield_handoff 接续项；本观察项在权威事实成立时
    转为终态过期（过期原因如实标注绑定/无 handoff），绝不产生第二个可派发项。
    """

    observed = _observe(hq, store)
    seeded = _append_exhausted_run(store, status_code=status)
    rows = oh.establish_direct_handoffs(hq, event_store=store, now=NOW + 10)
    assert len(rows) == 1 and rows[0]["decision"] == "expire" and rows[0]["applied"] is True
    # 本单测没有 D 侧 run.yield_handoff 事实 → 如实标注无权威 handoff（不伪造绑定）。
    assert rows[0]["bound_handoff_seq"] is None
    assert _handoff_items(hq) == []
    obs = next(it for it in hq.snapshot_items() if it.get("origin") == OVERLOAD_DIRECT_ORIGIN)
    assert obs["status"] == "expired"
    assert obs["expire_reason"] == yc.RC_OVERLOAD_OBS_NO_HANDOFF
    # 权威事实本身仍在事件流里保真（未被复制进账本、不被改写）。
    fact = next(
        e for e in (store.read(SID) or []) if str(getattr(e, "type", "")) == "overload.exhausted"
    )
    assert int(fact.seq) == seeded["fact_seq"]
    assert fact.payload["request"]["status_code"] == status
    assert observed["baseline_seq"] >= 0


def test_mechanical_inference_alone_never_establishes(hq, store):
    """run.end(llm_error) + llm.interrupted(零部分输出) + 529 不构成准入依据。"""
    _observe(hq, store)
    _append_mechanical_only(store, status=529)
    rows = oh.establish_direct_handoffs(hq, event_store=store, now=NOW + 10)
    assert rows[0]["decision"] == "expire" and rows[0]["applied"] is True
    assert _handoff_items(hq) == []
    obs = next(it for it in hq.snapshot_items() if it.get("origin") == OVERLOAD_DIRECT_ORIGIN)
    assert obs["status"] == "expired" and obs["expire_reason"] == oh.RC_FACT_MISSING


def test_malformed_retry_after_never_creates_dispatchable_item(hq, store):
    _observe(hq, store)
    _append_exhausted_run(store, retry_after_s="unknown", retry_after_status="malformed")
    rows = oh.establish_direct_handoffs(hq, event_store=store, now=NOW + 10)
    assert rows[0]["decision"] == "expire"
    assert _handoff_items(hq) == []  # 畸形 Retry-After 绝不产生可派发项


def test_direct_observation_is_idempotent_across_ticks(hq, store):
    _observe(hq, store)
    _append_exhausted_run(store)
    oh.establish_direct_handoffs(hq, event_store=store, now=NOW + 10)
    # 观察项已终态 → 后续 tick 不再重复判据、不产生任何条目。
    assert oh.establish_direct_handoffs(hq, event_store=store, now=NOW + 20) == []
    assert _handoff_items(hq) == []


def test_direct_observation_after_restart_uses_durable_facts(tmp_path, store):
    first = HumanTurnQueue(tmp_path / "queue")
    _observe(first, store)
    _append_exhausted_run(store)
    restarted = HumanTurnQueue(tmp_path / "queue")  # 进程重启后的新实例
    rows = oh.establish_direct_handoffs(restarted, event_store=store, now=NOW + 10)
    assert rows[0]["decision"] == "expire" and rows[0]["applied"] is True
    assert _handoff_items(restarted) == []


def test_direct_entry_after_restart_never_yields_dispatchable_overload_item(
    tmp_path, store, monkeypatch
):
    """V12-B6：直接入口跨重启也不产生可派发过载项（任何领取方都领不到）。"""
    from llm_loop.web import human_turn_queue as hq_mod

    due_at = NOW + 10 + oh.BACKOFF_BASE_S + 1
    monkeypatch.setattr(hq_mod, "_now", lambda: due_at)  # 领取闸按同一注入时钟
    first = HumanTurnQueue(tmp_path / "queue")
    _observe(first, store)
    _append_exhausted_run(store)
    oh.establish_direct_handoffs(first, event_store=store, now=NOW + 10)
    restarted = HumanTurnQueue(tmp_path / "queue")
    assert oh.promote_due_handoffs(restarted, event_store=store, now=due_at) == []
    assert restarted.dispatch_claim(SID, claimed_by="web") is None
    assert restarted.dispatch_claim(SID, claimed_by="server-fallback") is None
    assert _handoff_items(restarted) == []


def test_establish_waits_while_run_not_ended(hq, store):
    store.append(SID, "session.created", {})  # 事件流可读但本 run 尚未结束
    _observe(hq, store)
    rows = oh.establish_direct_handoffs(hq, event_store=store, now=NOW + 10)
    assert rows[0]["decision"] == "wait" and rows[0]["reason_code"] == oh.RC_DIRECT_RUN_ACTIVE
    assert _handoff_items(hq) == []
    obs = next(it for it in hq.snapshot_items() if it.get("origin") == OVERLOAD_DIRECT_ORIGIN)
    assert obs["status"] == DIRECT_OBSERVED_STATUS  # 未改状态


def test_establish_waits_when_fact_persisted_but_run_end_missing(hq, store):
    """D 先写权威事实、run.end 稍后才到：此时必须等待（不建立、也不过期）。"""
    _observe(hq, store)
    _append_exhausted_run(store, append_run_end=False)
    rows = oh.establish_direct_handoffs(hq, event_store=store, now=NOW + 10)
    assert rows[0]["decision"] == "wait" and rows[0]["reason_code"] == oh.RC_DIRECT_RUN_ACTIVE
    assert _handoff_items(hq) == []
    store.append(SID, "run.end", {
        "run_generation": "gen-1", "reason": "llm_error", "model_used": "minimax/M4",
        "rounds": 47, "run_incomplete": True,
    })
    rows = oh.establish_direct_handoffs(hq, event_store=store, now=NOW + 20)
    # run.end 到达后仍只绑定/过期，不建立可派发交接项。
    assert rows[0]["decision"] == "expire" and rows[0]["applied"] is True
    assert _handoff_items(hq) == []


def test_establish_waits_when_stream_unreadable(hq):
    _observe(hq, type("S", (), {"enabled": True, "last_seq": lambda self, s: 0})())
    class _Boom:
        enabled = True

        def exists(self, session_id):
            return True

        def read(self, session_id):
            raise OSError("boom")

    rows = oh.establish_direct_handoffs(hq, event_store=_Boom(), now=NOW + 10)
    assert rows[0]["decision"] == "wait"
    assert rows[0]["reason_code"] == oh.RC_DIRECT_STREAM_UNAVAILABLE
    assert _handoff_items(hq) == []


def test_observation_ttl_expires_without_fact(hq, store):
    store.append(SID, "session.created", {})
    _observe(hq, store)
    rows = oh.establish_direct_handoffs(
        hq, event_store=store, now=NOW + oh.DIRECT_OBSERVATION_TTL_S + 1
    )
    assert rows[0]["decision"] == "expire"
    assert _handoff_items(hq) == []


@pytest.mark.parametrize(
    "kwargs,expect",
    [
        ({"session_id": "other-session"}, oh.RC_FACT_SESSION),
        ({"run_end_generation": "gen-other"}, oh.RC_FACT_GENERATION),
        ({"schema": "overload.exhausted/v0"}, oh.RC_FACT_SCHEMA),
        ({"ingress_queue_id": "q-bound"}, oh.RC_FACT_INGRESS_QUEUE),
        ({"auto_recoverable": False, "reasons": ["run_cancelled"]}, oh.RC_FACT_NOT_RECOVERABLE),
        ({"budget_status": "unknown"}, oh.RC_FACT_BUDGET_UNKNOWN),
        ({"permission_status": "unknown"}, oh.RC_FACT_PERMISSION_UNKNOWN),
        ({"receipts_status": "unknown"}, oh.RC_FACT_SIDE_EFFECTS_UNKNOWN),
        ({"unsettled": ["ex-open"]}, oh.RC_FACT_UNSETTLED),
        ({"model": "unknown"}, oh.RC_FACT_MODEL_UNKNOWN),
    ],
)
def test_authoritative_fact_negative_cases_expire_without_handoff(hq, store, kwargs, expect):
    _observe(hq, store)
    _append_exhausted_run(store, **kwargs)
    rows = oh.establish_direct_handoffs(hq, event_store=store, now=NOW + 10)
    assert rows[0]["decision"] == "expire" and rows[0]["applied"] is True
    assert _handoff_items(hq) == []
    obs = next(it for it in hq.snapshot_items() if it.get("origin") == OVERLOAD_DIRECT_ORIGIN)
    assert obs["status"] == "expired" and obs["expire_reason"] == expect


def test_fact_with_ingress_outside_window_expires(hq, store):
    ingress = _append_ingress(store)  # ingress 早于观察基线 → 不属于本次观察窗口
    _observe(hq, store)
    _append_fact(store, ingress_seq=int(ingress.seq))
    rows = oh.establish_direct_handoffs(hq, event_store=store, now=NOW + 10)
    assert rows[0]["decision"] == "expire"
    obs = next(it for it in hq.snapshot_items() if it.get("origin") == OVERLOAD_DIRECT_ORIGIN)
    assert obs["expire_reason"] == oh.RC_FACT_INGRESS_WINDOW


def test_fact_without_credible_ingress_expires(hq, store):
    _observe(hq, store)
    _append_exhausted_run(store, ingress_event_seq="unknown")
    rows = oh.establish_direct_handoffs(hq, event_store=store, now=NOW + 10)
    assert rows[0]["decision"] == "expire"
    obs = next(it for it in hq.snapshot_items() if it.get("origin") == OVERLOAD_DIRECT_ORIGIN)
    assert obs["expire_reason"] == oh.RC_FACT_INGRESS_UNBOUND


def test_ambiguous_authoritative_facts_expire(hq, store):
    _observe(hq, store)
    ingress = _append_ingress(store)
    _append_fact(store, ingress_seq=int(ingress.seq), append_run_end=False)
    _append_fact(store, ingress_seq=int(ingress.seq), append_run_end=True)
    rows = oh.establish_direct_handoffs(hq, event_store=store, now=NOW + 10)
    assert rows[0]["decision"] == "expire"
    obs = next(it for it in hq.snapshot_items() if it.get("origin") == OVERLOAD_DIRECT_ORIGIN)
    assert obs["expire_reason"] == oh.RC_FACT_AMBIGUOUS


def test_superseded_by_newer_run_expires(hq, store):
    _observe(hq, store)
    _append_exhausted_run(store, generation="gen-1")
    store.append(SID, "run.end", {"run_generation": "gen-2", "reason": "completed"})
    rows = oh.establish_direct_handoffs(hq, event_store=store, now=NOW + 10)
    assert rows[0]["decision"] == "expire"
    assert _handoff_items(hq) == []
    obs = next(it for it in hq.snapshot_items() if it.get("origin") == OVERLOAD_DIRECT_ORIGIN)
    assert obs["expire_reason"] == oh.RC_FACT_SUPERSEDED


def test_bound_queue_fact_never_establishes_direct_handoff(hq, store):
    """绑定队列事实（ingress 绑队列）不属于直接发送观察窗口 → 直接入口不得建第二条。"""
    item = hq.enqueue(SID, "原始任务", origin="", origin_operation_id="")
    claimed = hq.dispatch_claim(SID, claimed_by="web")
    assert claimed["queue_id"] == item["queue_id"]
    _observe(hq, store)
    _append_exhausted_run(store, ingress_queue_id=claimed["queue_id"])
    bound = oh.record_overload_handoff(
        hq, session_id=SID, queue_id=claimed["queue_id"], run_generation="gen-1",
        reason="overload_exhausted", attempts=2, retry_after_s=30.0,
        goal_id="", task_id="", budget=None, unfinished_round=47, event_store=store, now=NOW,
    )
    assert bound["recorded"] is True
    rows = oh.establish_direct_handoffs(hq, event_store=store, now=NOW + 10)
    assert rows[0]["decision"] == "expire"
    obs = next(it for it in hq.snapshot_items() if it.get("origin") == OVERLOAD_DIRECT_ORIGIN)
    assert obs["expire_reason"] == oh.RC_FACT_INGRESS_QUEUE
    assert len(_handoff_items(hq)) == 1  # 只有绑定路径那一条


# ── 已执行工具不重放：未结算副作用 → 不建立 / 判据 HOLD ───────────────────────

def test_unsettled_side_effects_never_establish(hq, store):
    _observe(hq, store)
    store.append(SID, "tool.execution.declared", {"execution_id": "ex-open", "round": 2})
    store.append(SID, "tool.execution.started", {"execution_id": "ex-open", "round": 2})
    _append_exhausted_run(store)
    rows = oh.establish_direct_handoffs(hq, event_store=store, now=NOW + 10)
    assert rows[0]["decision"] == "expire"
    obs = next(it for it in hq.snapshot_items() if it.get("origin") == OVERLOAD_DIRECT_ORIGIN)
    assert obs["expire_reason"] == oh.RC_FACT_UNSETTLED
    assert _handoff_items(hq) == []


def test_settled_receipts_are_never_replayed_and_nothing_is_dispatchable(hq, store):
    _observe(hq, store)
    for etype in ("tool.execution.declared", "tool.execution.started"):
        store.append(SID, etype, {"execution_id": "ex-1", "round": 1})
    store.append(SID, "tool.execution.finished", {"execution_id": "ex-1", "result_state_sha256": "sha"})
    store.append(SID, "tool.execution.receipt_committed", {"execution_id": "ex-1", "result_state_sha256": "sha"})
    _append_exhausted_run(store)
    oh.establish_direct_handoffs(hq, event_store=store, now=NOW + 10)
    assert oh.promote_due_handoffs(hq, event_store=store, now=NOW + 10_000) == []
    assert _handoff_items(hq) == []  # 已结算回执绝不重放；也没有可派发项
    assert hq.dispatch_claim(SID, claimed_by="web") is None
    assert hq.dispatch_claim(SID, claimed_by="server-fallback") is None


def test_late_unsettled_side_effects_never_yield_dispatchable_item(hq, store):
    _observe(hq, store)
    _append_exhausted_run(store)
    oh.establish_direct_handoffs(hq, event_store=store, now=NOW + 10)
    store.append(SID, "tool.execution.declared", {"execution_id": "ex-late", "round": 3})
    store.append(SID, "tool.execution.started", {"execution_id": "ex-late", "round": 3})
    assert oh.promote_due_handoffs(hq, event_store=store, now=NOW + 10_000) == []
    assert _handoff_items(hq) == []


def test_rewritten_authoritative_fact_never_yields_dispatchable_item(hq, store):
    """同一代次出现第二条权威事实（事件流被改写/重放）也绝不产生可派发项。"""
    _observe(hq, store)
    seeded = _append_exhausted_run(store)
    oh.establish_direct_handoffs(hq, event_store=store, now=NOW + 10)
    store.append(SID, "overload.exhausted", dict(seeded["payload"]))
    assert oh.promote_due_handoffs(hq, event_store=store, now=NOW + 10_000) == []
    assert _handoff_items(hq) == []


# ── 绑定路径：接续项按原条目冻结模型（D 契约）+ 权威事实保真 ─────────────────

def test_bound_handoff_item_freezes_original_model(hq, store):
    store.append(SID, "session.created", {})  # 结算扫描需要可读事件流
    hq.enqueue(SID, "原始任务", model="strict/model", reasoning_effort="high",
                      origin="", origin_operation_id="")
    claimed = hq.dispatch_claim(SID, claimed_by="web")
    _append_exhausted_run(
        store,
        ingress_queue_id=claimed["queue_id"],
        generation="gen-9",
        append_run_end=False,
        model="minimax/M4",
        session_model_override="strict/model",
        override_strict=True,
    )
    receipt = oh.record_overload_handoff(
        hq, session_id=SID, queue_id=claimed["queue_id"], run_generation="gen-9",
        reason="overload_exhausted", attempts=1, retry_after_s=None, goal_id="G", task_id="T",
        budget={"max_iterations": 7}, unfinished_round=3, event_store=store, now=NOW,
    )
    assert receipt["recorded"] is True
    handoff = _handoff_items(hq)[0]
    assert handoff["model"] == "strict/model"  # 严格 override 不被改写
    assert handoff["reasoning_effort"] == "high"
    assert handoff["model_change"] is False
    facts = handoff["handoff"]
    # 权威事实优先：Goal/Task 无权威来源即 unknown（不伪造、不据入参重置授权）；
    # 预算取事实原样，入参仅留痕。
    assert facts["goal_id"] == "unknown" and facts["task_id"] == "unknown"
    assert facts["goal_id_param"] == "G" and facts["task_id_param"] == "T"
    assert facts["budget_param"] == {"max_iterations": 7}
    assert facts["budget"]["status"] == "known"
    assert facts["session_model_override"] == "strict/model"
    assert facts["override_strict"] is True


# ── D2 契约：真实等待/次数/next_at/UNKNOWN/实际模型与结果字段 ─────────────────

def test_view_has_no_dispatchable_overload_row_for_direct_entry(hq, store):
    """V12-B6：直接入口不再产生过载交接项 → 交接视图为空（不放假可派发行）。"""

    _observe(hq, store)
    _append_exhausted_run(store)
    oh.establish_direct_handoffs(hq, event_store=store, now=NOW + 10)
    assert oh.overload_handoff_view(hq, now=NOW + 20) == []
    obs = next(it for it in hq.snapshot_items() if it.get("origin") == OVERLOAD_DIRECT_ORIGIN)
    assert obs["status"] == "expired"
    assert obs["expire_reason"] == yc.RC_OVERLOAD_OBS_NO_HANDOFF


def test_view_filters_by_session(hq, store):
    _observe(hq, store)
    _append_exhausted_run(store)
    oh.establish_direct_handoffs(hq, event_store=store, now=NOW + 10)
    assert oh.overload_handoff_view(hq, now=NOW + 20, session_id=SID) == []
    assert oh.overload_handoff_view(hq, now=NOW + 20, session_id="other-session") == []
