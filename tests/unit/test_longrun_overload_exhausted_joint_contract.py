"""V12-529-D4: 联合契约——恢复准入只采信同 generation/ingress 的权威 overload.exhausted 事实.

本文件是 D 侧正式候选的一部分，锁定 B 侧（直接发送入口与账本准入）必须满足的契约:
- 只采信权威事实事件（engine 在 run 终态前持久化的 overload.exhausted）；
  机械判据（run.end + llm.interrupted + 状态码）一律不得作为准入依据；
- 权威事实必须与观察项同 generation、且落在该 ingress 的事件窗口内；
- auto_recoverable 必须为 true；预算/权限未知、未结算副作用、新 run 一律不得重放；
- 缺失值必须显式 "unknown"，不得以空串/0 冒充已知；持久化失败不得宣称可恢复。

严格参考消费者（strict reference consumer）在本文件内实现并钉住契约；真实 B 实现
（llm_loop.web.overload_handoff）在本候选导入面内不存在时相关用例显式 skip，
联合实跑在组合树执行（见回执），不以 skip 冒充通过。
"""
import json
from types import SimpleNamespace
from typing import Any

import pytest

from llm_loop.core.loop.engine import LoopEngine
from llm_loop.core.loop.engine_services import overload_exhausted_fact as fact_mod
from llm_loop.core.run_context import current_run_generation
from llm_loop.event_log.store import EventStore
from llm_loop.llm.errors import LLMHTTPError

_SESSION = "sess-joint-d4"
_QUEUE_ID = "q-joint-d4"
_GENERATION = "gen-joint-d4"
_BASELINE_SEQ = 0

_CLIENT_FACTS = {
    "provider": "minimax",
    "model": "MiniMax-M4",
    "wire_protocol": "openai",
    "physical_attempts": 3,
    "overload_retries_used": 2,
    "overload_retry_max": 2,
    "attempt_cap": 3,
    "output_seen": False,
    "output_seen_source": "observed",
    "output_budget": {
        "output_budget_tokens": None,
        "output_budget_source": "model_default",
        "output_budget_explicit": False,
        "output_budget_bounded_by": [],
        "output_budget_notes": ["historical_default_not_applied"],
        "output_budget_blocked_reason": None,
        "output_budget_historical_default_not_applied": 16000,
    },
}


# ── 严格参考消费者：只采信权威事实 ────────────────────────────────────────────


def admit(events, *, generation, baseline_seq, run_end_seq):
    facts = [
        e
        for e in events
        if str(getattr(e, "type", "")) == fact_mod.EVENT_TYPE
        and baseline_seq < int(getattr(e, "seq", 0)) < run_end_seq
    ]
    if not facts:
        return {"admit": False, "reason": "no_authoritative_fact"}
    if len(facts) > 1:
        return {"admit": False, "reason": "ambiguous_authoritative_facts"}
    event = facts[0]
    payload = getattr(event, "payload", None) or {}
    if payload.get("schema") != fact_mod.SCHEMA:
        return {"admit": False, "reason": "unknown_schema"}
    if payload.get("run_generation") != generation:
        return {"admit": False, "reason": "generation_mismatch"}
    if payload.get("auto_recoverable") is not True:
        return {"admit": False, "reason": "not_auto_recoverable"}
    ingress = payload.get("ingress") or {}
    ingress_seq = ingress.get("event_seq")
    if not isinstance(ingress_seq, int) or isinstance(ingress_seq, bool):
        return {"admit": False, "reason": "ingress_unbound"}
    if not (baseline_seq < ingress_seq < int(event.seq)):
        return {"admit": False, "reason": "ingress_outside_window"}
    if (payload.get("budget") or {}).get("status") != "known":
        return {"admit": False, "reason": "budget_unknown"}
    if (payload.get("permission") or {}).get("status") != "known":
        return {"admit": False, "reason": "permission_unknown"}
    receipts = payload.get("tool_receipts") or {}
    if receipts.get("status") != "known":
        return {"admit": False, "reason": "side_effects_unknown"}
    if receipts.get("unsettled"):
        return {"admit": False, "reason": "unsettled_side_effects"}
    later = [
        e
        for e in events
        if str(getattr(e, "type", "")) == "run.end"
        and int(getattr(e, "seq", 0)) > int(event.seq)
        and str((getattr(e, "payload", None) or {}).get("run_generation") or "") != generation
    ]
    if later:
        return {"admit": False, "reason": "superseded_by_new_run"}
    return {"admit": True, "reason": "authoritative_fact", "seq": int(event.seq)}


# ── D 侧真实事实生产（真实 EventStore + 真实 engine 事实路径） ─────────────────


class _ExhaustedHTTPError(LLMHTTPError):
    """测试桩：显式声明 client 在过载耗尽时标注在异常实例上的事实属性.

    真实运行期这些属性由 LLM client 在抛出前写入异常实例，engine 侧只以 getattr 读取
    （基类未声明）；此处按运行期真实类型显式声明，不改变任何运行期值。
    """

    overload_attempts: int
    overload_abort_reason: str
    overload_exhausted: bool
    overload_facts: dict[str, Any]


def _exhausted(**over):
    exc = _ExhaustedHTTPError(
        "HTTP 529: Overloaded | upstream overloaded",
        status_code=over.pop("status_code", 529),
        body='{"error":{"type":"overloaded_error"}}',
        provider="minimax",
        retry_after_seconds=over.pop("retry_after_seconds", 12.0),
    )
    exc.overload_attempts = 2
    exc.overload_abort_reason = "exhausted"
    exc.overload_exhausted = True
    facts = over.pop("overload_facts", None)
    exc.overload_facts = dict(_CLIENT_FACTS) if facts is None else facts
    return exc


class _FactEngine(LoopEngine):
    """测试桩 engine：绕过真实 __init__，只注入被测事实路径读取的最小协作者.

    纯类型面重构，运行期语义与原"实例属性注入"逐项等价：
    - ``_run_state`` 以方法覆写替代实例属性上的 lambda 注入（每次调用仍由同一 bucket 字典
      新建 SimpleNamespace）；
    - ``settings`` / ``_runtime_params`` 按运行期真实值（SimpleNamespace 鸭子类型）显式声明，
      不构造真实 Settings / RuntimeParamsService（零配置读取）；budget=False 时同样不注入。
    """

    settings: SimpleNamespace
    _runtime_params: SimpleNamespace

    def __init__(self, store, bucket, *, budget, runner) -> None:
        self.overload_handoff_queue = None
        self._event_store = store
        self._bucket = bucket
        if budget:
            self.settings = SimpleNamespace(
                max_iterations=500, max_iterations_source="historical_default"
            )
            self.runtime = None
            self._runtime_params = SimpleNamespace(_runtime_max_iterations=lambda: 500)
        if runner is not None:
            self.runner = runner

    def _run_state(self) -> SimpleNamespace:
        return SimpleNamespace(**self._bucket)


def _engine(store, *, budget=True, bucket_over=None, runner=None):
    bucket = {
        "current_turn_ref": 0,
        "cancel_reason": "",
        "active_run_ingress_event_seq": 1,
        "overload_exhausted_fact_recorded": False,
    }
    bucket.update(bucket_over or {})
    return _FactEngine(store, bucket, budget=budget, runner=runner)


def _produce(store, *, metadata=None, exc=None, budget=True, bucket_over=None, runner=None):
    eng = _engine(store, budget=budget, bucket_over=bucket_over, runner=runner)
    md = {"ingress_channel": "web", "ingress_entry": "web"} if metadata is None else metadata
    sess = SimpleNamespace(messages=[SimpleNamespace(metadata=dict(md))], model_override=None)
    receipt = eng._record_overload_exhausted_fact(
        session_id=_SESSION,
        exc=exc if exc is not None else _exhausted(),
        rounds=47,
        sess=sess,
        turn_metadata=md,
    )
    # 真实收窄：被测路径返回 dict 回执，仅"非耗尽 / 本 run 已写"时为 None；本组用例均须拿到回执。
    assert receipt is not None
    return receipt


def _seed_settled_tool(store):
    store.append(_SESSION, "tool.execution.started", {"execution_id": "ex-1"})
    store.append(_SESSION, "tool.execution.finished", {"execution_id": "ex-1"})
    store.append(
        _SESSION,
        "tool.execution.receipt_committed",
        {"execution_id": "ex-1", "result_state_sha256": "sha-1"},
    )


def _run_end(store, *, generation=_GENERATION, reason="llm_error"):
    return store.append(
        _SESSION,
        "run.end",
        {"run_generation": generation, "reason": reason, "rounds": 47, "model_used": "MiniMax-M4"},
    )


@pytest.fixture
def generation():
    token = current_run_generation.set(_GENERATION)
    try:
        yield _GENERATION
    finally:
        current_run_generation.reset(token)


@pytest.fixture
def store(tmp_path):
    return EventStore(tmp_path / "events")


# ── 契约正例 / 负例 ──────────────────────────────────────────────────────────


def test_authoritative_fact_admits_within_same_generation_and_ingress_window(generation, store):
    _seed_settled_tool(store)
    receipt = _produce(store)
    run_end = _run_end(store)
    events = store.read(_SESSION)

    verdict = admit(
        events, generation=_GENERATION, baseline_seq=_BASELINE_SEQ, run_end_seq=int(run_end.seq)
    )

    assert receipt["persisted"] is True
    assert verdict["admit"] is True
    assert verdict["reason"] == "authoritative_fact"
    # 权威事实先于 run 终态
    assert verdict["seq"] < int(run_end.seq)


def test_mechanical_inference_alone_never_admits(generation, store):
    """run.end(llm_error) + llm.interrupted(零部分输出) + 529 状态码不构成准入依据。"""
    store.append(
        _SESSION,
        "llm.interrupted",
        {
            "reason": "llm_error",
            "error_digest": "529 overloaded",
            "partial_chars": 0,
            "tool_call_draft_count": 0,
        },
    )
    run_end = _run_end(store)
    events = store.read(_SESSION)

    verdict = admit(
        events, generation=_GENERATION, baseline_seq=_BASELINE_SEQ, run_end_seq=int(run_end.seq)
    )

    assert verdict == {"admit": False, "reason": "no_authoritative_fact"}


def test_generation_mismatch_never_admits(generation, store):
    _seed_settled_tool(store)
    _produce(store)
    run_end = _run_end(store)
    events = store.read(_SESSION)

    verdict = admit(
        events, generation="other-generation", baseline_seq=_BASELINE_SEQ, run_end_seq=int(run_end.seq)
    )

    assert verdict["reason"] == "generation_mismatch"


def test_fact_outside_ingress_window_never_admits(generation, store):
    _seed_settled_tool(store)
    _produce(store)
    run_end = _run_end(store)
    events = store.read(_SESSION)
    fact_seq = next(
        int(e.seq) for e in events if str(getattr(e, "type", "")) == fact_mod.EVENT_TYPE
    )

    verdict = admit(
        events,
        generation=_GENERATION,
        baseline_seq=fact_seq,  # 观察基线晚于事实 → 不属于该 ingress
        run_end_seq=int(run_end.seq),
    )

    assert verdict["reason"] == "no_authoritative_fact"


def test_not_auto_recoverable_fact_never_admits(generation, store):
    _seed_settled_tool(store)
    receipt = _produce(store, metadata={})  # 无可信 ingress 绑定
    run_end = _run_end(store)
    events = store.read(_SESSION)

    verdict = admit(
        events, generation=_GENERATION, baseline_seq=_BASELINE_SEQ, run_end_seq=int(run_end.seq)
    )

    assert receipt["auto_recoverable"] is False
    assert verdict["reason"] == "not_auto_recoverable"


def test_unknown_budget_facts_never_admit(generation, store):
    _seed_settled_tool(store)
    exc = _exhausted(overload_facts={k: v for k, v in _CLIENT_FACTS.items() if k != "output_budget"})
    receipt = _produce(store, exc=exc, budget=False)
    run_end = _run_end(store)
    events = store.read(_SESSION)

    verdict = admit(
        events, generation=_GENERATION, baseline_seq=_BASELINE_SEQ, run_end_seq=int(run_end.seq)
    )

    assert receipt["auto_recoverable"] is False
    assert verdict["admit"] is False
    assert verdict["reason"] in {"budget_unknown", "not_auto_recoverable"}


def test_unsettled_side_effects_never_admit(generation, store):
    store.append(_SESSION, "tool.execution.started", {"execution_id": "ex-9"})
    receipt = _produce(store)
    run_end = _run_end(store)
    events = store.read(_SESSION)

    verdict = admit(
        events, generation=_GENERATION, baseline_seq=_BASELINE_SEQ, run_end_seq=int(run_end.seq)
    )

    assert receipt["auto_recoverable"] is False
    assert verdict["reason"] in {"unsettled_side_effects", "not_auto_recoverable"}


def test_new_run_supersedes_authoritative_fact(generation, store):
    _seed_settled_tool(store)
    _produce(store)
    _run_end(store)
    later = _run_end(store, generation="gen-next", reason="completed")
    events = store.read(_SESSION)

    verdict = admit(
        events, generation=_GENERATION, baseline_seq=_BASELINE_SEQ, run_end_seq=int(later.seq)
    )

    assert verdict["admit"] is False
    assert verdict["reason"] in {"superseded_by_new_run", "ambiguous_authoritative_facts"}


def test_persistence_failure_leaves_no_admission(generation, tmp_path):
    store = EventStore(tmp_path / "events", enabled=False)
    receipt = _produce(store)
    assert receipt["persisted"] is False
    assert receipt["auto_recoverable"] is False
    assert store.read(_SESSION) == []


def test_authoritative_payload_is_self_describing(generation, store):
    _seed_settled_tool(store)
    _produce(store)
    events = store.read(_SESSION)
    payload = next(
        e.payload for e in events if str(getattr(e, "type", "")) == fact_mod.EVENT_TYPE
    )
    assert payload["schema"] == fact_mod.SCHEMA
    assert payload["fact_source"] == "engine:overload.exhausted"
    assert payload["goal_id"] == "unknown"
    assert payload["task_id"] == "unknown"
    assert payload["request"]["tool_dispatch_this_round"] == "not_reached"
    assert json.dumps(payload, ensure_ascii=False)  # 可序列化（事件流可回读）


# ── 真实 B 实现探针（仅当 B 模块在本导入面可用；否则显式 skip，不冒充通过） ──────

try:  # pragma: no cover - 取决于组合树是否提供 B 侧模块
    from llm_loop.web import overload_handoff as _b_module  # type: ignore
except Exception:  # noqa: BLE001
    _b_module = None

_REASON_SKIP_B = "B 侧 llm_loop.web.overload_handoff 不在本候选导入面（联合实跑见回执）"


@pytest.mark.skipif(_b_module is None, reason=_REASON_SKIP_B)
def test_real_b_journal_scan_tolerates_authoritative_event(generation, store):
    assert _b_module is not None  # 静态收窄：skipif 已保证（模块缺失时本用例显式 skip）
    _seed_settled_tool(store)
    _produce(store)
    _run_end(store)

    settlement = _b_module.journal_settlement(store, _SESSION)

    assert settlement["available"] is True
    assert settlement["unsettled"] == []
    assert settlement["max_seq"] >= 1


@pytest.mark.skipif(_b_module is None, reason=_REASON_SKIP_B)
@pytest.mark.xfail(
    strict=False,
    reason="B 侧待改：直接入口仍按机械判据建立交接（V12-529-D4 回执要求只采信权威事实）",
)
def test_real_b_direct_establish_requires_authoritative_fact(generation, store, monkeypatch):
    """无权威事实（仅机械判据）时 B 不得建立交接项；权威事实不可恢复时亦不得建立。"""
    assert _b_module is not None  # 静态收窄：skipif 已保证（模块缺失时本用例显式 skip）
    store.append(
        _SESSION,
        "llm.interrupted",
        {
            "reason": "llm_error",
            "error_digest": "529 overloaded",
            "partial_chars": 0,
            "tool_call_draft_count": 0,
        },
    )
    _run_end(store)
    hq = SimpleNamespace(
        direct_observations=lambda: [
            {"session_id": _SESSION, "queue_id": "obs-1", "baseline_seq": 0, "created_at": 0.0}
        ],
        snapshot_items=lambda: [],
        expire_direct_observation=lambda *a, **k: {"applied": True, "reason_code": "expired"},
    )
    results = _b_module.establish_direct_handoffs(hq, event_store=store, now=10_000.0)
    assert all(row.get("decision") != "establish" for row in results)
