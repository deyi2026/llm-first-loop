"""V12-D8：过载/安全让出/已结算截断统一接续契约（D 侧权威事实 + 验真）.

覆盖真实缺口（只补缺口，不重复既有有效测试）：
1. L01.1 迁移后 ``no_fixed_limit`` 轮次预算曾把过载事实打成 ``budget.status=unknown``
   → 普通任务过载自动恢复全被阻断（回归钉住）。
2. 已结算截断缺权威可接续事实：durable ``llm.truncation_partial`` + BLOCKED 回执
   → 交接事实 + 接续时**新鲜回读**精确完整源、blocked 声明证明未执行、未知即 HOLD。
3. 过载耗尽复用同一可信 claim 路径：交接事实引用 ``overload.exhausted``，接续时复核
   该事实（缺失/不可恢复即拒绝），不重复创建 overload 与 yield 两项。
"""

from __future__ import annotations

import hashlib
from types import SimpleNamespace
from typing import Any

from llm_loop.core.loop.engine import LoopEngine
from llm_loop.core.loop.engine_services import overload_exhausted_fact as oef
from llm_loop.core.loop.engine_services import run_yield_handoff as yield_mod
from llm_loop.core.loop.engine_services import yield_continuation_claim as claim_mod
from llm_loop.llm.errors import LLMHTTPError

_GENERATION = "gen-origin"
_NEW_GENERATION = "gen-next"
_ISSUER = "human_turn_queue"
_OPERATION = "op-1"
_SESSION = "s1"
_TEXT = "部分输出：工具参数被 length 截断"
_REASONING = "推理片段"
_PARTIAL_SHA = hashlib.sha256((_TEXT + _REASONING).encode("utf-8", "replace")).hexdigest()


class _Event:
    def __init__(self, seq, type_, payload):
        self.seq = seq
        self.type = type_
        self.payload = payload


class _Store:
    enabled = True

    def __init__(self, events=()):
        self.events = list(events)
        self._seq = max([e.seq for e in self.events], default=0)
        self.last_read_skipped = 0

    def append(self, session_id, event_type, payload):
        self._seq += 1
        event = _Event(self._seq, event_type, dict(payload))
        self.events.append(event)
        return event

    def exists(self, session_id):
        return True

    def read(self, session_id):
        return list(self.events)

    def read_matching(self, session_id, predicate):
        return [e for e in self.events if predicate(e)]


def _bucket(**over):
    base = {
        "run_ingress_facts": {"channel": "web", "entry": "web", "delegated": False},
        "continuation_round_budget_set": False,
        "continuation_round_budget": None,
        "yield_continuation": None,
        "yield_handoff_recorded": False,
    }
    base.update(over)
    return SimpleNamespace(**base)


def _blocked_receipt(name="read_file"):
    return SimpleNamespace(
        role="tool",
        tool_call_id="pair-1",
        tool_name=name,
        metadata={"protocol_repair": {"reason_code": "provider_output_truncated", "executed": False}},
    )


def _episode_store(*, payload=None, error=None):
    def _load(session_id, artifact_ref):
        if error is not None:
            raise error
        return payload

    return SimpleNamespace(_load_truncated_artifact=_load)


class _StubEngine(LoopEngine):
    """测试桩 engine：绕过真实 __init__，只注入被测接续路径读取的最小协作者.

    纯类型面重构，运行期语义与原"实例属性注入"逐项等价：
    - ``_run_state`` / ``_event_append`` 以方法覆写替代实例属性上的 lambda 注入：同一状态桶
      对象、同一 ``store.append`` 直连（不走真实 fail-open 壳）；
    - ``registry`` / ``settings`` / ``session`` 按运行期真实值（SimpleNamespace 鸭子类型 / None）
      显式声明，不构造真实 ToolRegistry / Settings / SessionStore。
    """

    registry: SimpleNamespace
    settings: SimpleNamespace
    session: SimpleNamespace | None

    def __init__(
        self,
        *,
        store,
        bucket,
        obligations=(),
        cancel_reason="",
        current_limit=500,
        episode_store=None,
        session_messages=None,
        session_error=None,
    ) -> None:
        self._event_store = store
        self._bucket = bucket
        self.registry = SimpleNamespace(async_obligations=lambda sid, **kw: list(obligations))
        self.settings = SimpleNamespace(max_iterations=500, max_iterations_source="explicit_env")
        self.runtime = None
        self._runtime_max_iterations = lambda: current_limit
        self.corrections = None
        self.runner = SimpleNamespace(
            enabled=True,
            is_cancelled=lambda sid: bool(cancel_reason),
            cancel_reason=lambda sid: cancel_reason,
        )
        self._record_action = lambda *a, **k: None
        self.episode_store = episode_store
        if session_error is not None:
            self.session = SimpleNamespace(load=lambda sid: (_ for _ in ()).throw(session_error))
        elif session_messages is not None:
            self.session = SimpleNamespace(
                load=lambda sid: SimpleNamespace(messages=list(session_messages))
            )
        else:
            self.session = None

    def _run_state(self) -> SimpleNamespace:
        return self._bucket

    def _event_append(self, session_id: str, event_type: str, payload: dict) -> Any:
        return self._event_store.append(session_id, event_type, payload)


def _engine(
    *,
    store,
    bucket=None,
    obligations=(),
    cancel_reason="",
    current_limit=500,
    episode_store=None,
    session_messages=None,
    session_error=None,
):
    eng = _StubEngine(
        store=store,
        bucket=bucket if bucket is not None else _bucket(),
        obligations=obligations,
        cancel_reason=cancel_reason,
        current_limit=current_limit,
        episode_store=episode_store,
        session_messages=session_messages,
        session_error=session_error,
    )
    # C61：类级赋值（LoopEngine.__setattr__ 守卫拦实例级）；与 handoff model_label="m" 同源。
    _StubEngine._default_model_label = lambda self: "m"
    return eng


def _handoff(seq=5, **over):
    payload = {
        "schema": yield_mod.SCHEMA,
        "session_id": _SESSION,
        "origin_run_generation": _GENERATION,
        "goal_id": "GOAL-1",
        "task_id": "unknown",
        "rounds_completed": 120,
        "reason_codes": ["bounded_protection"],
        "round_budget": {"status": "known", "max_iterations": 500, "source": "explicit_env"},
        "task_budget": {"status": "not_bound"},
        "ingress": {"status": "known", "channel": "web", "entry": "web", "delegated": False},
        "model_policy": {
            "status": "known",
            "model_label": "m",
            "session_model_override": None,
            "override_strict": False,
        },
        "unfinished": {"pending_tool_declarations": 0},
        "continuation": {"idempotency_key": "key-1"},
    }
    payload.update(over)
    return _Event(seq, yield_mod.EVENT_TYPE, payload)


def _truncation_event(seq=3, **over):
    payload = {
        "session_id": _SESSION,
        "round": 3,
        # V12-D9：截断事实必须绑定原 generation（跨代/旧格式一律不权威）。
        "run_generation": _GENERATION,
        "operation_id": "unknown",
        "scope": "tool_declarations",
        "provider": "minimax",
        "model": "MiniMax-M4",
        "finish_reason": "length",
        "partial_sha256": _PARTIAL_SHA,
        "text_chars": len(_TEXT),
        "reasoning_chars": len(_REASONING),
        "declared_tool_names": ["read_file"],
        "declared_count": 1,
        "executed": False,
        "artifact_ref": "art-1",
        "readback_status": "verified",
        "readback_verified": True,
        "source_saved": True,
        "source_store": "configured",
        "settlement": "provider_settled_length",
        "continuation": "unfinished_part_only",
    }
    payload.update(over)
    return _Event(seq, "llm.truncation_partial", payload)


def _artifact_payload(*, text=_TEXT, reasoning=_REASONING, sha=_PARTIAL_SHA):
    return {"text_full": text, "reasoning_full": reasoning, "partial_sha256": sha}


def _overload_event(seq=4, **over):
    payload = {
        "schema": oef.SCHEMA,
        "session_id": _SESSION,
        "run_generation": _GENERATION,
        "auto_recoverable": True,
        "not_recoverable_reasons": [],
        "round": {"unfinished_round": 120, "rounds_used": 120},
        "request": {"status_code": 529, "abort_reason": "exhausted", "overload_retries_used": 2},
        "budget": {"status": "known"},
    }
    payload.update(over)
    return _Event(seq, oef.EVENT_TYPE, payload)


def _issue(eng, store, handoff_seq=5):
    return yield_mod.issue_continuation_claim(
        eng,
        session_id=_SESSION,
        handoff_seq=handoff_seq,
        issuer=_ISSUER,
        operation_id=_OPERATION,
    )


def _attach(eng, claim):
    return yield_mod.attach_pending_yield(
        eng,
        _SESSION,
        current_generation=_NEW_GENERATION,
        claim=claim,
        dispatch_model=None,
        current_operation_id=_OPERATION,
        claim_source="human_turn_queue",
    )


# ── 1. no_fixed_limit 预算事实（真实回归） ────────────────────────────────


class _ExhaustedHTTPError(LLMHTTPError):
    """测试桩：显式声明 client 在过载耗尽时标注在异常实例上的事实属性.

    真实运行期这些属性由 LLM client 在抛出前写入异常实例，engine 侧只以 getattr 读取
    （基类未声明）；此处按运行期真实类型显式声明，不改变任何运行期值。
    """

    overload_attempts: int
    overload_abort_reason: str
    overload_exhausted: bool
    overload_facts: dict[str, Any]


def _exhausted():
    exc = _ExhaustedHTTPError(
        "HTTP 529: Overloaded",
        status_code=529,
        body='{"error":{"type":"overloaded_error"}}',
        provider="minimax",
        retry_after_seconds=12.0,
    )
    exc.overload_attempts = 2
    exc.overload_abort_reason = "exhausted"
    exc.overload_exhausted = True
    exc.overload_facts = {
        "provider": "minimax",
        "model": "MiniMax-M4",
        "wire_protocol": "openai",
        "output_seen": False,
        "output_seen_source": "observed",
        "output_budget": {"output_budget_tokens": None, "output_budget_source": "model_default"},
    }
    return exc


def _facts(round_budget):
    return oef.build_exhausted_facts(
        session_id=_SESSION,
        run_generation=_GENERATION,
        exc=_exhausted(),
        rounds=12,
        turn_metadata={
            "human_turn_queue_id": "q1",
            "ingress_channel": "web",
            "ingress_entry": "web",
        },
        turn_ref=0,
        ingress_event_seq=7,
        session_model_override=None,
        fallback_receipt=None,
        round_budget=round_budget,
        task_budget={"status": "not_bound", "phase": "not_bound"},
        settlement={
            "status": "known",
            "unsettled": [],
            "pending_receipt_recovery": [],
            "settled_refs": [],
        },
        run_cancelled=False,
    )


def test_no_fixed_round_limit_budget_fact_stays_known_and_recoverable():
    payload = _facts(
        {
            "status": "no_fixed_limit",
            "max_iterations": None,
            "rounds_used": 12,
            "rounds_remaining": None,
            "source": "historical_default_migrated",
        }
    )
    assert payload["budget"]["status"] == "known"
    assert payload["budget"]["no_fixed_round_limit"] is True
    assert payload["budget"]["rounds"]["status"] == "no_fixed_limit"
    assert payload["auto_recoverable"] is True
    assert "budget_facts_unknown" not in payload["not_recoverable_reasons"]


def test_unknown_round_budget_still_blocks_auto_recovery():
    payload = _facts({"status": "unknown", "max_iterations": "unknown"})
    assert payload["budget"]["status"] == "unknown"
    assert payload["auto_recoverable"] is False
    assert "budget_facts_unknown" in payload["not_recoverable_reasons"]


# ── 2. 已结算截断：权威可接续事实 ────────────────────────────────────────


def test_truncation_facts_scan_reads_durable_partial_fact():
    store = _Store([_truncation_event()])
    eng = _engine(store=store, episode_store=_episode_store(payload=_artifact_payload()))
    facts = yield_mod.truncation_continuation_facts(
        eng, _SESSION, blocked_receipts_durable=True, generation=_GENERATION
    )
    assert facts["status"] == "known"
    assert facts["run_generation"] == _GENERATION
    assert facts["partial_sha256"] == _PARTIAL_SHA
    assert facts["readback_verified"] is True
    assert facts["declared_count"] == 1
    assert facts["executed"] is False
    assert facts["blocked_receipts_durable"] is True


def test_truncation_facts_absent_without_durable_fact():
    store = _Store([])
    eng = _engine(store=store)
    facts = yield_mod.truncation_continuation_facts(eng, _SESSION)
    assert facts["status"] == "absent"


def test_record_truncation_handoff_requires_authoritative_facts():
    store = _Store([_truncation_event(readback_verified=False, readback_status="mismatch")])
    eng = _engine(store=store)
    receipt = yield_mod.record_yield_handoff(
        eng,
        session_id=_SESSION,
        rounds=120,
        reason_codes=[yield_mod.REASON_TRUNCATION_SETTLED],
        sess=SimpleNamespace(model_override=None),
        truncation_facts=yield_mod.truncation_continuation_facts(
            eng, _SESSION, blocked_receipts_durable=True, generation=_GENERATION
        ),
    )
    assert receipt["persisted"] is False
    assert receipt["refused"] == "truncation_facts_not_authoritative"


def test_record_truncation_handoff_persists_settled_facts():
    from llm_loop.core.run_context import current_run_generation

    store = _Store([_truncation_event()])
    eng = _engine(store=store)
    facts = yield_mod.truncation_continuation_facts(
        eng, _SESSION, blocked_receipts_durable=True, generation=_GENERATION
    )
    token = current_run_generation.set(_GENERATION)
    try:
        receipt = yield_mod.record_yield_handoff(
            eng,
            session_id=_SESSION,
            rounds=120,
            reason_codes=[yield_mod.REASON_TRUNCATION_SETTLED],
            sess=SimpleNamespace(model_override=None),
            truncation_facts=facts,
        )
    finally:
        current_run_generation.reset(token)
    assert receipt["persisted"] is True
    payload = receipt["payload"]
    assert payload["truncation"]["status"] == "known"
    assert payload["truncation"]["partial_sha256"] == _PARTIAL_SHA
    assert payload["unfinished"]["pending_tool_declarations"] == 0
    assert payload["unfinished"]["blocked_tool_declarations"] == 1
    assert payload["unfinished"]["truncated_remainder"] is True


def _truncation_handoff(**over):
    facts = {
        "status": "known",
        "fact_seq": 3,
        # V12-D9：交接里的截断事实必须绑定原 generation + 事实序号。
        "run_generation": _GENERATION,
        "operation_id": "unknown",
        "scope": "tool_declarations",
        "partial_sha256": _PARTIAL_SHA,
        "artifact_ref": "art-1",
        "finish_reason": "length",
        "readback_verified": True,
        "readback_status": "verified",
        "source_saved": True,
        "declared_count": 1,
        "declared_tool_names": ["read_file"],
        "executed": False,
        "blocked_receipts_durable": True,
        "blocked_receipt_count": 1,
    }
    facts.update(over.pop("truncation", {}))
    return _handoff(
        reason_codes=[yield_mod.REASON_TRUNCATION_SETTLED],
        truncation=facts,
        **over,
    )


def test_attach_resumes_settled_truncation_with_exact_partial_source():
    store = _Store([_truncation_handoff(), _truncation_event()])
    eng = _engine(
        store=store,
        episode_store=_episode_store(payload=_artifact_payload()),
        session_messages=[_blocked_receipt()],
    )
    issued = _issue(eng, store)
    assert issued["issued"] is True
    out = _attach(eng, issued["claim"])
    assert out["attached"] is True, out
    payload = out["payload"]
    assert payload["truncation"]["partial_sha256"] == _PARTIAL_SHA
    assert payload["truncation"]["fresh_readback"] == "verified"
    assert payload["resumes_unfinished_only"] is True
    assert payload["budget_reset_allowed"] is False
    assert payload["unfinished"]["blocked_tool_declarations"] == 1


def test_attach_refuses_when_partial_source_readback_mismatch():
    store = _Store([_truncation_handoff(), _truncation_event()])
    eng = _engine(
        store=store,
        episode_store=_episode_store(payload=_artifact_payload(text="被篡改的源")),
        session_messages=[_blocked_receipt()],
    )
    issued = _issue(eng, store)
    out = _attach(eng, issued["claim"])
    assert out["attached"] is False
    assert out["reason"] == "continuation_partial_source_mismatch"


def test_attach_refuses_when_partial_source_unreadable():
    store = _Store([_truncation_handoff(), _truncation_event()])
    eng = _engine(
        store=store,
        episode_store=_episode_store(error=OSError("artifact gone")),
        session_messages=[_blocked_receipt()],
    )
    issued = _issue(eng, store)
    out = _attach(eng, issued["claim"])
    assert out["attached"] is False
    assert out["reason"] == "continuation_partial_source_unavailable"


def test_attach_refuses_when_truncation_facts_unknown():
    store = _Store([_truncation_handoff(truncation={"status": "unknown", "reason": "x"})])
    eng = _engine(store=store)
    issued = _issue(eng, store)
    out = _attach(eng, issued["claim"])
    assert out["attached"] is False
    assert out["reason"] == "continuation_truncation_facts_unknown"


def test_attach_refuses_when_blocked_receipts_missing_in_session():
    store = _Store([_truncation_handoff(), _truncation_event()])
    eng = _engine(
        store=store,
        episode_store=_episode_store(payload=_artifact_payload()),
        session_messages=[],
    )
    issued = _issue(eng, store)
    out = _attach(eng, issued["claim"])
    assert out["attached"] is False
    assert out["reason"] == "continuation_blocked_receipts_incomplete"


def test_attach_refuses_when_blocked_receipts_unverifiable():
    store = _Store([_truncation_handoff(), _truncation_event()])
    eng = _engine(
        store=store,
        episode_store=_episode_store(payload=_artifact_payload()),
        session_error=OSError("session unreadable"),
    )
    issued = _issue(eng, store)
    out = _attach(eng, issued["claim"])
    assert out["attached"] is False
    assert out["reason"] == "continuation_blocked_receipts_unverifiable"


def test_attach_refuses_unreceipted_tool_declarations():
    store = _Store(
        [
            _truncation_handoff(
                unfinished={
                    "pending_tool_declarations": 1,
                    "blocked_tool_declarations": 0,
                    "truncated_remainder": True,
                }
            )
        ]
    )
    eng = _engine(store=store, episode_store=_episode_store(payload=_artifact_payload()))
    issued = _issue(eng, store)
    out = _attach(eng, issued["claim"])
    assert out["attached"] is False
    assert out["reason"] == "unfinished_tool_declarations"


def test_attach_refuses_truncation_without_claim():
    store = _Store([_truncation_handoff(), _truncation_event()])
    eng = _engine(
        store=store,
        episode_store=_episode_store(payload=_artifact_payload()),
        session_messages=[_blocked_receipt()],
    )
    out = _attach(eng, None)
    assert out["attached"] is False
    assert out["reason"] == claim_mod.R_MISSING


def test_legacy_handoff_without_truncation_block_still_attaches():
    store = _Store([_handoff()])
    eng = _engine(store=store)
    issued = _issue(eng, store)
    out = _attach(eng, issued["claim"])
    assert out["attached"] is True, out


# ── 3. 过载：复用同一可信 claim 路径 ─────────────────────────────────────


def test_overload_facts_reference_authoritative_exhausted_fact():
    store = _Store([_overload_event()])
    eng = _engine(store=store)
    facts = yield_mod.overload_continuation_facts(eng, _SESSION, generation=_GENERATION)
    assert facts["status"] == "known"
    assert facts["fact_seq"] == 4
    assert facts["auto_recoverable"] is True


def test_record_overload_handoff_requires_recoverable_fact():
    store = _Store([_overload_event(auto_recoverable=False, not_recoverable_reasons=["run_cancelled"])])
    eng = _engine(store=store)
    receipt = yield_mod.record_yield_handoff(
        eng,
        session_id=_SESSION,
        rounds=120,
        reason_codes=[yield_mod.REASON_OVERLOAD_EXHAUSTED],
        sess=SimpleNamespace(model_override=None),
        overload_facts=yield_mod.overload_continuation_facts(eng, _SESSION, generation=_GENERATION),
    )
    assert receipt["persisted"] is False
    assert receipt["refused"] == "overload_facts_not_authoritative"


def _overload_handoff(**over):
    facts = {
        "status": "known",
        "fact_seq": 4,
        "run_generation": _GENERATION,
        "auto_recoverable": True,
        "not_recoverable_reasons": [],
        "status_code": 529,
        "abort_reason": "exhausted",
        "attempts": 2,
        "retry_after_s": 12.0,
        "unfinished_round": 120,
    }
    facts.update(over.pop("overload", {}))
    return _handoff(reason_codes=[yield_mod.REASON_OVERLOAD_EXHAUSTED], overload=facts, **over)


def test_attach_overload_continuation_uses_original_budget():
    store = _Store([_overload_handoff(), _overload_event()])
    eng = _engine(store=store)
    issued = _issue(eng, store)
    assert issued["issued"] is True
    out = _attach(eng, issued["claim"])
    assert out["attached"] is True, out
    assert out["effective_round_budget"] == 380  # 500 − 120 已用，不刷新
    assert out["payload"]["overload"]["fact_seq"] == 4
    assert out["payload"]["budget_reset_allowed"] is False


def test_attach_refuses_when_overload_fact_missing():
    store = _Store([_overload_handoff()])
    eng = _engine(store=store)
    issued = _issue(eng, store)
    out = _attach(eng, issued["claim"])
    assert out["attached"] is False
    assert out["reason"] == "continuation_overload_fact_unavailable"


def test_attach_refuses_when_overload_fact_not_recoverable():
    store = _Store(
        [_overload_handoff(), _overload_event(auto_recoverable=False, not_recoverable_reasons=["run_cancelled"])]
    )
    eng = _engine(store=store)
    issued = _issue(eng, store)
    out = _attach(eng, issued["claim"])
    assert out["attached"] is False
    assert out["reason"] == "continuation_overload_not_recoverable"


def test_attach_refuses_when_overload_generation_mismatch():
    store = _Store([_overload_handoff(), _overload_event(run_generation="gen-other")])
    eng = _engine(store=store)
    issued = _issue(eng, store)
    out = _attach(eng, issued["claim"])
    assert out["attached"] is False
    assert out["reason"] == "continuation_overload_generation_mismatch"


def test_attach_refuses_when_overload_facts_unknown():
    store = _Store([_overload_handoff(overload={"status": "unknown", "reason": "x"})])
    eng = _engine(store=store)
    issued = _issue(eng, store)
    out = _attach(eng, issued["claim"])
    assert out["attached"] is False
    assert out["reason"] == "continuation_overload_facts_unknown"


# ── 4. engine 接线（run 末截断 / 过载 run 终态）────────────────────────────


def _sess():
    return SimpleNamespace(session_id=_SESSION, model_override=None)


def _handoff_events(store):
    return [e for e in store.events if e.type == yield_mod.EVENT_TYPE]


def test_engine_records_truncation_handoff_at_run_end():
    from llm_loop.core.run_context import current_run_generation

    store = _Store([_truncation_event()])
    eng = _engine(store=store)
    eng._truncation_receipt_undurable = False
    token = current_run_generation.set(_GENERATION)
    try:
        recorded = LoopEngine._record_truncation_yield_handoff(eng, _sess(), 120)
    finally:
        current_run_generation.reset(token)
    assert recorded is True
    rows = _handoff_events(store)
    assert len(rows) == 1
    payload = rows[0].payload
    assert payload["reason_codes"] == [yield_mod.REASON_TRUNCATION_SETTLED]
    assert payload["truncation"]["status"] == "known"
    assert payload["truncation"]["run_generation"] == _GENERATION
    assert payload["truncation"]["partial_sha256"] == _PARTIAL_SHA
    assert payload["unfinished"]["blocked_tool_declarations"] == 1


def test_engine_refuses_truncation_handoff_when_receipts_undurable():
    store = _Store([_truncation_event()])
    eng = _engine(store=store)
    eng._truncation_receipt_undurable = True
    assert LoopEngine._record_truncation_yield_handoff(eng, _sess(), 120) is False
    assert _handoff_events(store) == []


def test_engine_refuses_truncation_handoff_without_durable_fact():
    from llm_loop.core.run_context import current_run_generation

    store = _Store([])
    eng = _engine(store=store)
    eng._truncation_receipt_undurable = False
    token = current_run_generation.set(_GENERATION)
    try:
        recorded = LoopEngine._record_truncation_yield_handoff(eng, _sess(), 120)
    finally:
        current_run_generation.reset(token)
    assert recorded is False
    assert _handoff_events(store) == []


def test_engine_records_overload_handoff_referencing_fact():
    from llm_loop.core.run_context import current_run_generation

    store = _Store([_overload_event()])
    eng = _engine(store=store)
    token = current_run_generation.set(_GENERATION)
    try:
        assert (
            LoopEngine._record_overload_yield_handoff(
                eng, session_id=_SESSION, rounds=120, sess=_sess()
            )
            is True
        )
    finally:
        current_run_generation.reset(token)
    rows = _handoff_events(store)
    assert len(rows) == 1
    payload = rows[0].payload
    assert payload["reason_codes"] == [yield_mod.REASON_OVERLOAD_EXHAUSTED]
    assert payload["overload"]["fact_seq"] == 4
    assert payload["overload"]["auto_recoverable"] is True
    assert payload["continuation"]["requires_continuation_claim"] is True


def test_engine_refuses_overload_handoff_when_not_recoverable():
    from llm_loop.core.run_context import current_run_generation

    store = _Store([_overload_event(auto_recoverable=False, not_recoverable_reasons=["run_cancelled"])])
    eng = _engine(store=store)
    token = current_run_generation.set(_GENERATION)
    try:
        assert (
            LoopEngine._record_overload_yield_handoff(
                eng, session_id=_SESSION, rounds=120, sess=_sess()
            )
            is False
        )
    finally:
        current_run_generation.reset(token)
    assert _handoff_events(store) == []
