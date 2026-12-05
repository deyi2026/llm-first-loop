"""V12-P0-529-B 过载耗尽可恢复交接：账本扩展 + 到期判据 + 幂等/负例.

真实对象：HumanTurnQueue（真实落盘与跨进程锁）、EventStore（真实事件流）、
ToolExecutionJournal 的 tool.execution.* 事件形状。时钟经 monkeypatch 注入，不 sleep。
"""

from __future__ import annotations

import pytest

from llm_loop.event_log.store import EventStore
from llm_loop.web import human_turn_queue as hq_mod
from llm_loop.web import overload_handoff as oh
from llm_loop.web import yield_continuation as yc
from llm_loop.web.human_turn_queue import HumanTurnQueue

SID = "sess-overload-b"


class _Clock:
    def __init__(self, t: float = 1_000_000.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> float:
        self.t += seconds
        return self.t


@pytest.fixture()
def clock(monkeypatch):
    c = _Clock()
    monkeypatch.setattr(hq_mod, "_now", c)
    return c


@pytest.fixture()
def store(tmp_path):
    return EventStore(tmp_path / "events")


@pytest.fixture()
def hq(tmp_path):
    return HumanTurnQueue(tmp_path / "queue")


def _settled_execution(store, sid=SID, execution_id="ex-1", round_no=1, tool_call_id="call-1"):
    for etype, extra in (
        ("tool.execution.declared", {"round": round_no, "tool_call_id": tool_call_id, "tool_name": "read_file"}),
        ("tool.execution.started", {"round": round_no, "tool_call_id": tool_call_id, "tool_name": "read_file"}),
        ("tool.execution.finished", {"result_state_sha256": "sha-finished"}),
        ("tool.execution.receipt_committed", {"result_state_sha256": "sha-finished"}),
    ):
        store.append(sid, etype, {"execution_id": execution_id, **extra})


def _unsettled_execution(store, sid=SID, execution_id="ex-open", tool_call_id="call-open"):
    store.append(sid, "tool.execution.declared", {"execution_id": execution_id, "round": 2, "tool_call_id": tool_call_id, "tool_name": "execute_command"})
    store.append(sid, "tool.execution.started", {"execution_id": execution_id, "round": 2, "tool_call_id": tool_call_id, "tool_name": "execute_command"})


def _claimed(hq, sid=SID, message="原始任务", origin="", op="", claimed_by="web"):
    item = hq.enqueue(sid, message, origin=origin, origin_operation_id=op)
    claimed = hq.dispatch_claim(sid, claimed_by=claimed_by)
    assert claimed is not None and claimed["queue_id"] == item["queue_id"]
    return claimed


def _seed_fact(
    store,
    *,
    queue_id,
    generation="gen-1",
    sid=SID,
    session_id=SID,
    allow_duplicate=False,
    retry_after_s=12.0,
    retry_after_status="present",
    auto_recoverable=True,
    reasons=(),
    budget_status="known",
    permission_status="known",
    receipts_status="known",
    unsettled=(),
    model="minimax/M4",
    status_code=529,
    physical_attempts=3,
    unfinished_round=47,
    schema="overload.exhausted/v1",
):
    """按 D 的真实顺序落权威事实（durable human ingress → overload.exhausted）。

    同一代次默认只落一条（对齐 D 侧「每 run 至多一条」）；已存在则直接返回 None。
    """
    if not allow_duplicate:
        try:
            existing = list(store.read(sid) or [])
        except Exception:  # noqa: BLE001 — 读不到即按无既有事实处理
            existing = []
        for event in existing:
            payload = getattr(event, "payload", None) or {}
            if str(getattr(event, "type", "")) == "overload.exhausted" and str(
                payload.get("run_generation") or ""
            ) == generation:
                return None
    ingress = store.append(sid, "message.appended", {"role": "user"})
    payload = {
        "schema": schema,
        "fact_source": "engine:overload.exhausted",
        "recorded_at": 0.0,
        "session_id": session_id,
        "run_generation": generation,
        "ingress": {
            "queue_id": queue_id,
            "channel": "web",
            "entry": "web",
            "turn_ref": 0,
            "event_seq": int(ingress.seq),
            "kind": "human",
            "credible": True,
            "source": "engine:turn_metadata",
        },
        "request": {
            "model": model,
            "provider": "minimax",
            "wire_protocol": "openai",
            "session_model_override": None,
            "override_strict": False,
            "fallback_receipt": None,
            "status_code": status_code,
            "provider_code": "overloaded_error",
            "abort_reason": "exhausted",
            "physical_attempts": physical_attempts,
            "overload_retries_used": 2,
            "overload_retry_max": 2,
            "attempt_cap": 3,
            "retry_after_s": retry_after_s,
            "retry_after_status": retry_after_status,
            "output_before_rejection": False,
            "output_seen_source": "observed",
            "tool_dispatch_this_round": "not_reached",
        },
        "round": {"unfinished_round": unfinished_round, "rounds_used": unfinished_round},
        "goal_id": "unknown",
        "task_id": "unknown",
        "goal_task_source": "engine:no_authoritative_source",
        "budget": {
            "status": budget_status,
            "output_budget": {
                "output_budget_tokens": None,
                "output_budget_source": "model_default",
            },
            "rounds": {
                "status": "known",
                "rounds_used": unfinished_round,
                "max_iterations": 500,
                "source": "historical_default",
                "runtime_override": False,
                "rounds_remaining": 500 - unfinished_round,
            },
            "task_budget": {"status": "not_bound", "budget_id": "unknown", "phase": "not_bound"},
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
    fact = store.append(sid, "overload.exhausted", payload)
    return {"ingress_seq": int(ingress.seq), "fact_seq": int(fact.seq), "payload": payload}


def _record(
    hq,
    store,
    qid,
    *,
    gen="gen-1",
    now=None,
    fact=True,
    fact_kwargs=None,
    session_id=SID,
    reason="overload_exhausted",
    attempts=0,
    retry_after_s=None,
    event_store=None,
    **kw,
):
    if fact:
        fk = dict(fact_kwargs or {})
        fk.setdefault("queue_id", qid)
        fk.setdefault("generation", gen)
        fk.setdefault("session_id", session_id)
        if "retry_after_s" not in fk:
            fk["retry_after_s"] = retry_after_s
            fk["retry_after_status"] = "present" if retry_after_s is not None else "absent"
        _seed_fact(store, **fk)
    return oh.record_overload_handoff(
        hq,
        session_id=session_id,
        queue_id=qid,
        run_generation=gen,
        reason=reason,
        attempts=attempts,
        retry_after_s=retry_after_s,
        event_store=event_store if event_store is not None else store,
        now=now,
        **kw,
    )


def _by_id(hq, qid):
    return next(it for it in hq.snapshot_items() if it["queue_id"] == qid)


def _assert_observation_only(hq, out, *, reason=None):
    """V12-B6（D8 §4.2）：过载账本条目只观测/绑定，永不提升、永不派发。"""

    assert [o["decision"] for o in out] == ["observe"], out
    if reason is not None:
        assert out[0]["reason_code"] == reason, out
    item = hq.pending_handoffs()[0]
    assert item["status"] == oh.HANDOFF_PENDING_STATUS
    assert item["handoff_observation_only"] is True
    assert item["handoff_hold_final"] is True
    assert hq.dispatch_claim(SID, claimed_by="server-fallback") is None
    assert hq.dispatch_claim(SID, claimed_by="web") is None
    assert hq.dispatchable_overload_handoffs(SID) == []
    return item


# ── 记录面：结算原条目 + 唯一交接项 ────────────────────────────────────────


def test_record_settles_original_and_creates_one_pending_handoff(hq, store, clock):
    _settled_execution(store)
    claimed = _claimed(hq)
    receipt = _record(hq, store, claimed["queue_id"], now=clock.t, retry_after_s=1800.0)
    assert receipt["recorded"] is True
    assert receipt["reason_code"] == oh.RC_RECORDED
    assert receipt["next_at"] == pytest.approx(clock.t + 1800.0)
    original = _by_id(hq, claimed["queue_id"])
    assert original["status"] == "failed"
    assert original["run_error"] == "run_incomplete:overload_exhausted"
    handoff = _by_id(hq, receipt["queue_id"])
    assert handoff["status"] == oh.HANDOFF_PENDING_STATUS
    assert handoff["origin"] == oh.OVERLOAD_HANDOFF_ORIGIN
    facts = handoff["handoff"]
    assert facts["attempt"] == 1
    assert facts["chain_id"] == claimed["queue_id"]
    assert facts["run_generation"] == "gen-1"
    assert facts["reason"] == "overload_exhausted"
    assert facts["settlement"]["last_receipt"]["execution_id"] == "ex-1"
    assert facts["authorization"]["kind"] == "none"
    assert hq.list_active(SID) == []


def test_pending_handoff_never_blocks_human_fifo(hq, store, clock):
    _settled_execution(store)
    claimed = _claimed(hq)
    _record(hq, store, claimed["queue_id"], now=clock.t, retry_after_s=1800.0)
    fresh = hq.enqueue(SID, "用户新消息")
    got = hq.dispatch_claim(SID, claimed_by="web")
    assert got is not None and got["queue_id"] == fresh["queue_id"]


def test_record_is_idempotent_per_exhausted_run(hq, store, clock):
    _settled_execution(store)
    claimed = _claimed(hq)
    first = _record(hq, store, claimed["queue_id"], now=clock.t)
    second = _record(hq, store, claimed["queue_id"], now=clock.t)
    assert second["recorded"] is False
    assert second["duplicate"] is True
    assert second["reason_code"] == oh.RC_DUPLICATE
    assert second["queue_id"] == first["queue_id"]
    assert sum(1 for it in hq.snapshot_items() if it.get("origin") == oh.OVERLOAD_HANDOFF_ORIGIN) == 1


def test_record_rejects_unbound_unclaimed_and_generation_mismatch(tmp_path, store, clock):
    # coordinator claim 绑定要求条目带 workspace_scope（bind_claimed_run 的既有前提）
    hq = HumanTurnQueue(tmp_path / "queue", workspace_scope="ws-b")
    _settled_execution(store)
    assert (
        _record(hq, store, "q_missing", now=clock.t, fact=False)["reason_code"]
        == oh.RC_NO_QUEUE_BINDING
    )
    queued = hq.enqueue(SID, "排队中")
    # 事实齐备时才会走到账本的状态/绑定裁决（权威事实准入在账本原子面之前）。
    assert (
        _record(hq, store, queued["queue_id"], now=clock.t)["reason_code"]
        == oh.RC_ITEM_NOT_CLAIMED
    )
    assert _by_id(hq, queued["queue_id"])["status"] == "queued"
    # 队首让位后再验证代次绑定（严格 FIFO：未结算队首不越过）
    assert hq.cancel_with_item(SID, queued["queue_id"], cancelled_by="user") is not None
    item = hq.enqueue(SID, "协调任务", origin="coordinator_light", origin_operation_id="op-1")
    claimed = hq.dispatch_claim(SID, claimed_by="server-fallback")
    assert claimed is not None and claimed["queue_id"] == item["queue_id"]
    hq.bind_claimed_run(claimed, "gen-real")
    mismatch = _record(hq, store, claimed["queue_id"], gen="gen-other", now=clock.t)
    assert mismatch["reason_code"] == oh.RC_GENERATION_MISMATCH
    assert _by_id(hq, claimed["queue_id"])["status"] == "claimed"
    assert hq.pending_handoffs() == []


def test_record_rejects_non_overload_reason_and_malformed_facts(hq, store, clock):
    _settled_execution(store)
    claimed = _claimed(hq)
    for bad in (
        {"reason": "llm_error"},
        {"reason": "overload exhausted!"},
        {"reason": ""},
        {"attempts": -1},
        {"attempts": True},
        {"budget": "not-a-dict"},
        {"unfinished_round": -3},
    ):
        receipt = _record(hq, store, claimed["queue_id"], now=clock.t, **bad)
        assert receipt["recorded"] is False, bad
        assert receipt["reason_code"] == oh.RC_FACTS_INVALID, bad
    assert _by_id(hq, claimed["queue_id"])["status"] == "claimed"
    assert hq.pending_handoffs() == []


def test_record_requires_readable_journal(hq, tmp_path, clock):
    claimed = _claimed(hq)
    disabled = EventStore(tmp_path / "events", enabled=False)
    assert (
        _record(hq, disabled, claimed["queue_id"], now=clock.t, fact=False)["reason_code"]
        == oh.RC_JOURNAL_UNAVAILABLE
    )
    empty = EventStore(tmp_path / "events2")
    assert (
        _record(hq, empty, claimed["queue_id"], now=clock.t, fact=False)["reason_code"]
        == oh.RC_JOURNAL_UNAVAILABLE
    )
    assert _by_id(hq, claimed["queue_id"])["status"] == "claimed"
    assert hq.pending_handoffs() == []


def test_unsupported_origin_is_refused(hq, store, clock):
    _settled_execution(store)
    claimed = _claimed(hq, origin="barrier_window", op="bw-1", claimed_by="server-fallback")
    receipt = _record(hq, store, claimed["queue_id"], now=clock.t)
    assert receipt["recorded"] is False
    assert receipt["reason_code"] == oh.RC_ORIGIN_UNSUPPORTED
    assert _by_id(hq, claimed["queue_id"])["status"] == "claimed"


# ── 到期面：尊重长 Retry-After、只接续未完成轮 ─────────────────────────────


def test_long_retry_after_is_never_promoted_early(hq, store, clock):
    _settled_execution(store)
    claimed = _claimed(hq)
    _record(hq, store, claimed["queue_id"], now=clock.t, retry_after_s=1800.0)
    out = oh.promote_due_handoffs(hq, event_store=store, now=clock.advance(1799.0))
    # V12-B6：无论 Retry-After 多长，过载条目都不会被提升/派发（只观测）。
    _assert_observation_only(hq, out, reason=yc.RC_OVERLOAD_OBS_NO_HANDOFF)


def test_due_settled_handoff_is_observation_only_never_dispatched(hq, store, clock):
    _settled_execution(store)
    claimed = _claimed(hq)
    receipt = _record(hq, store, claimed["queue_id"], now=clock.t, retry_after_s=60.0)
    clock.advance(61.0)
    out = oh.promote_due_handoffs(hq, event_store=store, now=clock.t)
    item = _assert_observation_only(hq, out, reason=yc.RC_OVERLOAD_OBS_NO_HANDOFF)
    assert item["queue_id"] == receipt["queue_id"]
    assert item["message"] == oh.CONTINUATION_MESSAGE
    assert int(item.get("handoff_start_attempts") or 0) == 0
    assert hq.list_active(SID) == []  # 不进 FIFO、不占人类轮次


def test_observed_handoff_is_never_claimable_by_any_claimer(hq, store, clock):
    _settled_execution(store)
    claimed = _claimed(hq)
    receipt = _record(hq, store, claimed["queue_id"], now=clock.t)
    clock.advance(61.0)
    oh.promote_due_handoffs(hq, event_store=store, now=clock.t)
    assert hq.dispatch_claim(SID, claimed_by="web") is None
    assert hq.dispatch_claim(SID, claimed_by="server-fallback") is None
    item = _by_id(hq, receipt["queue_id"])
    assert item["status"] == oh.HANDOFF_PENDING_STATUS
    assert item["handoff_observation_only"] is True


def test_unsettled_side_effects_refuse_recording_without_side_effects(hq, store, clock):
    """未结算副作用 → 记录面即拒绝（零副作用：原条目保持 claimed，不产生交接项）。"""
    _settled_execution(store)
    _unsettled_execution(store)
    claimed = _claimed(hq)
    receipt = _record(hq, store, claimed["queue_id"], now=clock.t)
    assert receipt["recorded"] is False
    assert receipt["reason_code"] == oh.RC_FACT_UNSETTLED
    assert _by_id(hq, claimed["queue_id"])["status"] == "claimed"
    assert hq.pending_handoffs() == []


def test_unsettled_side_effects_after_recording_hold_without_replay(hq, store, clock):
    _settled_execution(store)
    claimed = _claimed(hq)
    assert _record(hq, store, claimed["queue_id"], now=clock.t)["recorded"] is True
    _unsettled_execution(store)  # 记录之后出现的未结算副作用
    clock.advance(120.0)
    out = oh.promote_due_handoffs(hq, event_store=store, now=clock.t)
    # V12-B6：无论副作用是否结算，过载条目都不再派发（不重放、不刷新预算）。
    _assert_observation_only(hq, out, reason=yc.RC_OVERLOAD_OBS_NO_HANDOFF)


def test_unreadable_journal_at_due_time_holds(hq, store, tmp_path, clock):
    _settled_execution(store)
    claimed = _claimed(hq)
    _record(hq, store, claimed["queue_id"], now=clock.t)
    clock.advance(120.0)
    out = oh.promote_due_handoffs(
        hq, event_store=EventStore(tmp_path / "events", enabled=False), now=clock.t
    )
    # 事实不可读：观测态 + 有界重绑窗口，绝不派发。
    _assert_observation_only(hq, out, reason=yc.RC_OVERLOAD_OBS_FACTS_UNAVAILABLE)


def test_newer_run_supersedes_handoff(hq, store, clock):
    _settled_execution(store)
    claimed = _claimed(hq)
    _record(hq, store, claimed["queue_id"], now=clock.t)
    store.append(SID, "run.end", {"session_id": SID, "run_generation": "gen-2", "reason": "completed"})
    clock.advance(120.0)
    out = oh.promote_due_handoffs(hq, event_store=store, now=clock.t)
    _assert_observation_only(hq, out, reason=yc.RC_OVERLOAD_OBS_NO_HANDOFF)


def test_exhausted_run_that_later_completed_is_not_continued(hq, store, clock):
    _settled_execution(store)
    claimed = _claimed(hq)
    _record(hq, store, claimed["queue_id"], now=clock.t)
    store.append(SID, "run.end", {"session_id": SID, "run_generation": "gen-1", "reason": "completed"})
    clock.advance(120.0)
    out = oh.promote_due_handoffs(hq, event_store=store, now=clock.t)
    _assert_observation_only(hq, out, reason=yc.RC_OVERLOAD_OBS_NO_HANDOFF)


def test_own_failure_run_end_does_not_supersede(hq, store, clock):
    _settled_execution(store)
    claimed = _claimed(hq)
    _record(hq, store, claimed["queue_id"], now=clock.t)
    store.append(SID, "run.end", {"session_id": SID, "run_generation": "gen-1", "reason": "llm_error", "run_incomplete": True})
    clock.advance(120.0)
    out = oh.promote_due_handoffs(hq, event_store=store, now=clock.t)
    # 本 run 自身失败的 run.end 不改变结论：仍只观测（唯一可派发项 = 接续项）。
    _assert_observation_only(hq, out, reason=yc.RC_OVERLOAD_OBS_NO_HANDOFF)


# ── 授权负例 ───────────────────────────────────────────────────────────────


def test_coordinator_authorization_revoked_or_unavailable_holds(hq, store, clock):
    _settled_execution(store)
    claimed = _claimed(hq, origin="coordinator_light", op="op-1", claimed_by="server-fallback")
    _record(hq, store, claimed["queue_id"], now=clock.t)
    clock.advance(120.0)
    # V12-B6：授权探针不再参与过载条目的放行（条目只观测）；委派授权闸改由统一接续
    # 判据执行（yield_continuation，见其委派授权用例）。
    revoked = oh.promote_due_handoffs(hq, event_store=store, now=clock.t, authorization_probe=lambda: False)
    _assert_observation_only(hq, revoked, reason=yc.RC_OVERLOAD_OBS_NO_HANDOFF)
    clock.advance(oh.HOLD_RECHECK_S + 1.0)
    unavailable = oh.promote_due_handoffs(hq, event_store=store, now=clock.t, authorization_probe=None)
    _assert_observation_only(hq, unavailable, reason=yc.RC_OVERLOAD_OBS_NO_HANDOFF)


def test_coordinator_authorization_still_valid_does_not_promote(hq, store, clock):
    _settled_execution(store)
    claimed = _claimed(hq, origin="coordinator_light", op="op-1", claimed_by="server-fallback")
    _record(hq, store, claimed["queue_id"], now=clock.t)
    clock.advance(120.0)
    out = oh.promote_due_handoffs(hq, event_store=store, now=clock.t, authorization_probe=lambda: True)
    _assert_observation_only(hq, out, reason=yc.RC_OVERLOAD_OBS_NO_HANDOFF)


def test_escalation_resume_handoff_holds_when_ledger_unavailable(store, tmp_path, clock):
    """策略层：escalation_resume 授权 kind 在账本不可读时必须 HOLD（不重放）。

    记录面无法在本单测内构造 escalation_resume 的 claimed 条目——R8.2 claim 闸在
    审批账本缺失时按设计 HOLD 该 origin（fail-closed），故此处直接验证判据映射。
    """
    _settled_execution(store)
    seeded = _seed_fact(store, queue_id="q-esc", generation="gen-1")
    facts = {
        "handoff_id": "hoff_policy_1",
        "attempt": 1,
        "next_at": clock.t - 1.0,
        "run_generation": "gen-1",
        "fact_seq": seeded["fact_seq"],
        "settlement": {"max_seq": 0},
        "authorization": {
            "kind": "escalation_resume",
            "head": {"origin_operation_id": "ESC-1", "session_id": SID, "workspace_scope": ""},
        },
    }
    verdict = oh.handoff_admission(
        facts=facts,
        event_store=store,
        session_id=SID,
        now=clock.t,
        audit_dir=str(tmp_path / "audit-missing"),
    )
    assert verdict["decision"] == "hold"
    assert verdict["reason_code"] == oh.HOLD_AUTHORIZATION_UNAVAILABLE
    assert verdict["recheck_at"] == pytest.approx(clock.t + oh.HOLD_RECHECK_S)


# ── 链上次数与有界重试 ─────────────────────────────────────────────────────


def _drive_chain(hq, store, clock, rounds):
    """V12-B6：链式重接续已不可达（过载条目永不可领取），这里只验证第一跳被观测化。"""

    qid = _claimed(hq)["queue_id"]
    receipts = []
    for i in range(rounds):
        receipt = _record(hq, store, qid, gen=f"gen-{i}", now=clock.t)
        if not receipt["recorded"]:
            break
        receipts.append(receipt)
        clock.advance(receipt["next_at"] - clock.t + 1.0)
        out = oh.promote_due_handoffs(hq, event_store=store, now=clock.t)
        assert [o["decision"] for o in out] == ["observe"], out
        assert hq.dispatch_claim(SID, claimed_by="server-fallback") is None
        break
    return receipts, qid


def test_rehandoff_chain_is_unreachable_without_dispatch(hq, store, clock):
    _settled_execution(store)
    receipts, _ = _drive_chain(hq, store, clock, 2)
    assert len(receipts) == 1
    first = _by_id(hq, receipts[0]["queue_id"])
    assert first["handoff"]["attempt"] == 1
    assert first["handoff_observation_only"] is True
    # 第二跳需要原条目处于 claimed；过载条目永不可领取 → 记录面零副作用拒绝。
    second = _record(hq, store, receipts[0]["queue_id"], gen="gen-1b", now=clock.t)
    assert second["recorded"] is False
    assert second["reason_code"] == oh.RC_ITEM_NOT_CLAIMED


def test_retry_after_longer_than_backoff_is_never_shortened(hq, store, clock):
    _settled_execution(store)
    claimed = _claimed(hq)
    receipt = _record(hq, store, claimed["queue_id"], now=clock.t, retry_after_s=3600.0)
    assert receipt["next_at"] - clock.t == pytest.approx(3600.0)


def test_observation_is_final_and_not_tightly_rebound(hq, store, clock):
    _settled_execution(store)
    claimed = _claimed(hq)
    receipt = _record(hq, store, claimed["queue_id"], now=clock.t)
    assert receipt["recorded"] is True
    out = oh.promote_due_handoffs(hq, event_store=store, now=clock.t)
    item = _assert_observation_only(hq, out, reason=yc.RC_OVERLOAD_OBS_NO_HANDOFF)
    assert not item.get("recheck_at")  # 终态观测：不自动重查
    # 有界重绑窗口内不重复读事件流（不紧轮询）。
    assert oh.promote_due_handoffs(hq, event_store=store, now=clock.advance(10.0)) == []
    # 窗口到期后按同一权威事实重绑（幂等，仍只观测）。
    out2 = oh.promote_due_handoffs(hq, event_store=store, now=clock.advance(300.0))
    assert [o["decision"] for o in out2] == ["observe"]


def test_start_attempts_never_happen_for_observation(hq, store, clock):
    _settled_execution(store)
    claimed = _claimed(hq)
    _record(hq, store, claimed["queue_id"], now=clock.t)
    clock.advance(61.0)
    oh.promote_due_handoffs(hq, event_store=store, now=clock.t)
    for _ in range(oh.HANDOFF_MAX_START_ATTEMPTS):
        assert hq.dispatch_claim(SID, claimed_by="server-fallback") is None
    item = hq.pending_handoffs()[0]
    assert int(item.get("handoff_start_attempts") or 0) == 0
    assert item["handoff_observation_only"] is True


def test_no_admission_exists_so_nothing_can_go_stale(hq, store, clock):
    _settled_execution(store)
    claimed = _claimed(hq)
    _record(hq, store, claimed["queue_id"], now=clock.t)
    clock.advance(61.0)
    oh.promote_due_handoffs(hq, event_store=store, now=clock.t)
    clock.advance(oh.HANDOFF_ADMISSION_TTL_S + 1.0)
    assert hq.dispatch_claim(SID, claimed_by="server-fallback") is None
    item = hq.pending_handoffs()[0]
    assert item["handoff_observation_only"] is True
    assert not item.get("handoff_admitted_at")


# ── 取消 / 压缩 / 重启 / 展示 ──────────────────────────────────────────────


def test_user_can_cancel_pending_handoff(hq, store, clock):
    _settled_execution(store)
    claimed = _claimed(hq)
    receipt = _record(hq, store, claimed["queue_id"], now=clock.t)
    item = hq.cancel_with_item(SID, receipt["queue_id"], cancelled_by="user")
    assert item is not None and item["status"] == "cancelled"
    clock.advance(120.0)
    assert oh.promote_due_handoffs(hq, event_store=store, now=clock.t) == []


def test_compact_keeps_pending_handoff(hq, store, clock):
    _settled_execution(store)
    claimed = _claimed(hq)
    receipt = _record(hq, store, claimed["queue_id"], now=clock.t)
    for i in range(12):
        item = hq.enqueue(SID, f"m{i}")
        assert hq.dispatch_claim(SID, claimed_by="web") is not None
        assert hq.mark_terminal(SID, item["queue_id"], "completed") is True
    hq.compact(keep_n=5)
    assert receipt["queue_id"] in {it["queue_id"] for it in hq.snapshot_items()}


def test_restart_restores_handoff_from_original_facts(tmp_path, store, clock):
    hq = HumanTurnQueue(tmp_path / "queue")
    _settled_execution(store)
    claimed = _claimed(hq)
    receipt = _record(hq, store, claimed["queue_id"], now=clock.t, retry_after_s=600.0)
    restarted = HumanTurnQueue(tmp_path / "queue")
    pending = restarted.pending_handoffs()
    assert len(pending) == 1
    assert pending[0]["handoff"]["handoff_id"] == receipt["handoff_id"]
    clock.advance(601.0)
    out = oh.promote_due_handoffs(restarted, event_store=store, now=clock.t)
    _assert_observation_only(restarted, out, reason=yc.RC_OVERLOAD_OBS_NO_HANDOFF)


def test_view_exposes_real_wait_reason_and_recovery_condition(hq, store, clock):
    _settled_execution(store)
    claimed = _claimed(hq)
    seeded = _seed_fact(
        store, queue_id=claimed["queue_id"], generation="gen-1", retry_after_s=1800.0
    )
    receipt = _record(
        hq, store, claimed["queue_id"], now=clock.t, retry_after_s=1800.0, fact=False,
        goal_id="GOAL-x", task_id="T-1", budget={"rounds_left": 12},
    )
    assert receipt["recorded"] is True
    _unsettled_execution(store)  # 记录之后出现的未结算副作用
    clock.advance(1801.0)
    oh.promote_due_handoffs(hq, event_store=store, now=clock.t)
    view = oh.overload_handoff_view(hq, now=clock.t)[0]
    assert view["handoff_id"] == receipt["handoff_id"]
    assert view["state"] == oh.HANDOFF_PENDING_STATUS
    # V12-B6：观测态如实投影（不派发、不自动恢复），恢复条件取统一接续契约文案。
    assert view["reason_code"] == yc.RC_OVERLOAD_OBS_NO_HANDOFF
    assert view["recovery_condition"] == yc.HOLD_RECOVERY_CONDITIONS[yc.RC_OVERLOAD_OBS_NO_HANDOFF]
    assert view["observation_only"] is True
    assert view["dispatchable"] is False
    assert view["next_at"] == pytest.approx(receipt["next_at"])
    assert view["next_recovery_at"] == 0
    assert view["wait_remaining_s"] == 0
    assert view["original_operation"]["queue_id"] == claimed["queue_id"]
    # Goal/Task 无权威来源即 unknown（不伪造、不据入参重置授权）；预算取权威事实原样。
    assert view["goal_id"] == "unknown"
    assert view["task_id"] == "unknown"
    assert view["budget"] == seeded["payload"]["budget"]
    assert view["budget_status"] == "known"
    assert view["fact_seq"] == seeded["fact_seq"]
    assert view["provider_attempts"] == 3
    assert view["retry_after_s"] == 1800.0
    assert view["last_settlement"]["execution_id"] == "ex-1"
    assert view["attempt"] == 1


# ── 绑定路径权威事实负例（缺失 / 错配 / 多条 / 预算权限未知 / 已被新 run 取代）──────


@pytest.mark.parametrize(
    "fact_kwargs,expect",
    [
        (None, oh.RC_FACT_MISSING),
        ({"queue_id": "q-other"}, oh.RC_FACT_INGRESS_QUEUE),
        ({"generation": "gen-other"}, oh.RC_FACT_MISSING),
        ({"session_id": "other-session"}, oh.RC_FACT_SESSION),
        ({"schema": "overload.exhausted/v0"}, oh.RC_FACT_SCHEMA),
        ({"auto_recoverable": False, "reasons": ["run_cancelled"]}, oh.RC_FACT_NOT_RECOVERABLE),
        ({"budget_status": "unknown"}, oh.RC_FACT_BUDGET_UNKNOWN),
        ({"permission_status": "unknown"}, oh.RC_FACT_PERMISSION_UNKNOWN),
        ({"receipts_status": "unknown"}, oh.RC_FACT_SIDE_EFFECTS_UNKNOWN),
        ({"unsettled": ["ex-open"]}, oh.RC_FACT_UNSETTLED),
        ({"model": "unknown"}, oh.RC_FACT_MODEL_UNKNOWN),
    ],
)
def test_record_refuses_without_valid_authoritative_fact(hq, store, clock, fact_kwargs, expect):
    _settled_execution(store)
    claimed = _claimed(hq)
    receipt = _record(
        hq, store, claimed["queue_id"], now=clock.t,
        fact=fact_kwargs is not None, fact_kwargs=fact_kwargs,
    )
    assert receipt["recorded"] is False
    assert receipt["reason_code"] == expect
    assert _by_id(hq, claimed["queue_id"])["status"] == "claimed"  # 零副作用
    assert hq.pending_handoffs() == []


def test_record_refuses_ambiguous_authoritative_facts(hq, store, clock):
    _settled_execution(store)
    claimed = _claimed(hq)
    _seed_fact(store, queue_id=claimed["queue_id"], generation="gen-1")
    _seed_fact(store, queue_id=claimed["queue_id"], generation="gen-1", allow_duplicate=True)
    receipt = _record(hq, store, claimed["queue_id"], now=clock.t, fact=False)
    assert receipt["recorded"] is False
    assert receipt["reason_code"] == oh.RC_FACT_AMBIGUOUS
    assert _by_id(hq, claimed["queue_id"])["status"] == "claimed"
    assert hq.pending_handoffs() == []


def test_record_refuses_when_superseded_by_newer_run(hq, store, clock):
    _settled_execution(store)
    claimed = _claimed(hq)
    _seed_fact(store, queue_id=claimed["queue_id"], generation="gen-1")
    store.append(SID, "run.end", {"run_generation": "gen-2", "reason": "completed"})
    receipt = _record(hq, store, claimed["queue_id"], now=clock.t, fact=False)
    assert receipt["recorded"] is False
    assert receipt["reason_code"] == oh.RC_FACT_SUPERSEDED
    assert _by_id(hq, claimed["queue_id"])["status"] == "claimed"
    assert hq.pending_handoffs() == []


def test_admission_reverifies_authoritative_fact_at_due_time(hq, store, clock):
    """到期面复核：权威事实被改写（同代次多出一条）→ 终态 HOLD，不再自动重查。"""
    _settled_execution(store)
    claimed = _claimed(hq)
    receipt = _record(hq, store, claimed["queue_id"], now=clock.t)
    assert receipt["recorded"] is True
    _seed_fact(store, queue_id=claimed["queue_id"], generation="gen-1", allow_duplicate=True)
    clock.advance(120.0)
    out = oh.promote_due_handoffs(hq, event_store=store, now=clock.t)
    # 事实被改写也不派发：观测态终态、无 recheck。
    item = _assert_observation_only(hq, out, reason=yc.RC_OVERLOAD_OBS_NO_HANDOFF)
    assert not item.get("recheck_at")
