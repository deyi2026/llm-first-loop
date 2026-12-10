"""L01.2/L01.3 轮级有界保护、安全轮边界让出与新 generation 幂等接续（v1.2 §11.2；零网络）.

口径:
- 正常等待（未结算 obligation / 外部等待）**不是**无进展，永不触发让出。
- 真实新证据（工具回执提交增量 / Goal-Task frontier 变化）不累计无进展；
  确定性回归证明持续进展的任务超过 500 轮也不被有界保护误停。
- 重复同一失败 / 无新证据 / 持续资源压力 → 在安全轮边界让出并写 durable 交接事实；
  交接未可靠持久化 → 不得宣称可让出（fail-closed）。
- 接续必须新 generation、幂等（重复接续只生效一次）、取消/撤销/预算撤销不复活、
  未结算副作用 HOLD；原预算不重置。
"""

from __future__ import annotations

from collections.abc import Callable
from types import SimpleNamespace

import pytest

from llm_loop.core.loop.engine_services import round_progress_guard as guard
from llm_loop.core.loop.engine_services import run_yield_handoff as yield_mod
from llm_loop.core.loop.events import _EventsMixin
from llm_loop.core.run_context import current_run_generation
from llm_loop.event_log.store import EventStore

_GENERATION = "gen-origin-1"
_NEW_GENERATION = "gen-next-2"


class _Event:
    def __init__(self, seq, type_, payload):
        self.seq = seq
        self.type = type_
        self.payload = payload


class _Store:
    enabled = True

    def __init__(self, events=None, *, append_returns_none=False, append_raises=False,
                 read_raises=False, skipped=0):
        self.events = list(events or [])
        self.rows = []
        self._seq = max([e.seq for e in self.events], default=0)
        self.append_returns_none = append_returns_none
        self.append_raises = append_raises
        self.read_raises = read_raises
        self.last_read_skipped = skipped

    def append(self, session_id, event_type, payload):
        if self.append_raises:
            raise RuntimeError("disk full")
        self.rows.append((session_id, event_type, dict(payload)))
        if self.append_returns_none:
            return None
        self._seq += 1
        event = _Event(self._seq, event_type, dict(payload))
        self.events.append(event)
        return event

    def exists(self, session_id):
        return True

    def read(self, session_id):
        if self.read_raises:
            raise RuntimeError("unreadable")
        return list(self.events)

    def read_matching(self, session_id, predicate):
        if self.read_raises:
            raise RuntimeError("unreadable")
        return [e for e in self.events if predicate(e)]

    def last_seq(self, session_id):
        return self._seq

    def types(self):
        return [row[1] for row in self.rows]


def _settled_tool_events(execution_id="ex-1", seq0=10):
    return [
        _Event(seq0, "tool.execution.started", {"execution_id": execution_id}),
        _Event(seq0 + 1, "tool.execution.finished", {"execution_id": execution_id}),
        _Event(
            seq0 + 2,
            "tool.execution.receipt_committed",
            {"execution_id": execution_id, "result_state_sha256": "sha-1"},
        ),
    ]


def _unsettled_tool_events(execution_id="ex-9", seq0=20):
    return [
        _Event(seq0, "tool.execution.started", {"execution_id": execution_id}),
        _Event(
            seq0 + 1,
            "tool.execution.effect_prepared",
            {"execution_id": execution_id, "canonical_path": "/tmp/x"},
        ),
    ]


def _bucket(**over):
    base = {
        "stagnation_state": {"fp": None, "count": 0, "empty_count": 0},
        "last_breakdown": {},
        "round_progress_ledger": None,
        "yield_continuation": None,
        "cancel_reason": "",
        "run_ingress_facts": {"channel": "web", "entry": "web", "delegated": False},
        "continuation_round_budget_set": False,
        "continuation_round_budget": None,
    }
    base.update(over)
    return SimpleNamespace(**base)


class _EngineStub:
    """engine 替身：显式声明被测模块会读取的协作者属性（被测面 ``engine: Any``，只 duck-type）.

    不构造真实 ``LoopEngine``：状态桶必须保持「只有本测试装配字段」的命名空间——
    ``round_progress_guard`` 经 ``getattr(bucket, "round_progress_receipts", None)``
    读本 run 回执计数，真实 ``_RunState`` 会给出默认 0（凭空造出"有基线"），
    与本测试既定的「回执计数不可读 → evidence_unknown」输入不符。
    """

    _event_store: _Store | None
    _run_state: Callable[[], SimpleNamespace]
    _event_append: Callable[[str, str, dict], object]
    _tool_execution_journal: Callable[[], SimpleNamespace]
    _tool_cycle: SimpleNamespace
    registry: SimpleNamespace
    settings: SimpleNamespace
    runtime: None
    _runtime_params: SimpleNamespace
    _runtime_max_iterations: Callable[[], int]
    corrections: None
    runner: SimpleNamespace
    _record_action: Callable[..., None]


def _engine(*, store=None, bucket=None, receipts=0, frontier=(None, None),
            obligations=(), cancel_reason="", budget_phase="active") -> _EngineStub:
    eng = _EngineStub()
    eng._event_store = store
    stable = bucket if bucket is not None else _bucket()
    eng._run_state = lambda: stable
    eng._event_append = lambda sid, etype, payload: (
        store.append(sid, etype, payload) if store is not None else None
    )
    eng._tool_execution_journal = lambda: SimpleNamespace(receipt_commit_count=receipts)
    eng._tool_cycle = SimpleNamespace(
        _goal_frontier_counts=lambda sid: frontier
    )
    eng.registry = SimpleNamespace(
        async_obligations=lambda sid, **kw: list(obligations)
    )
    eng.settings = SimpleNamespace(
        max_iterations=500, max_iterations_source="historical_default"
    )
    eng.runtime = None
    eng._runtime_params = SimpleNamespace(_runtime_max_iterations=lambda: 500)
    eng._runtime_max_iterations = lambda: 500
    eng.corrections = None
    eng.runner = SimpleNamespace(
        enabled=True,
        is_cancelled=lambda sid: bool(cancel_reason),
        cancel_reason=lambda sid: cancel_reason,
    )
    eng._record_action = lambda *a, **k: None
    # V12-C61 默认模型 fail-open 修复后，attach 的模型策略门要求 engine 提供
    # 默认模型解析；fixture 的 handoff model_policy 允许集为 {"m"}。
    eng._default_model_label = lambda: "m"
    eng._planned_model_label = lambda *a, **k: "m"
    return eng


def _facts(
    *,
    round: int = 1,
    receipts_committed_total: int | None = 0,
    frontier_total: int | None = None,
    frontier_open: int | None = None,
    obligations_outstanding: int = 0,
    awaiting_external: bool = False,
    repeated_exact_call_count: int = 0,
    consecutive_empty_searches: int = 0,
    context_ratio: float | None = None,
    persistence_degraded: bool = False,
) -> guard.RoundProgressFacts:
    """单轮事实；显式签名取代 ``**over`` 泛化（默认值与既有 dict 基线逐字一致）."""
    return guard.RoundProgressFacts(
        round=round,
        receipts_committed_total=receipts_committed_total,
        frontier_total=frontier_total,
        frontier_open=frontier_open,
        obligations_outstanding=obligations_outstanding,
        awaiting_external=awaiting_external,
        repeated_exact_call_count=repeated_exact_call_count,
        consecutive_empty_searches=consecutive_empty_searches,
        context_ratio=context_ratio,
        persistence_degraded=persistence_degraded,
    )


# ───────────────────────── L01.2 纯判定 ─────────────────────────


def test_waiting_is_never_no_progress():
    ledger = None
    for r in range(1, 8):
        verdict, ledger = guard.advance_ledger(
            ledger, _facts(round=r, obligations_outstanding=2)
        )
        assert verdict.trip is False
        assert verdict.waiting is True
        assert verdict.no_evidence_rounds == 0


def test_external_wait_is_never_no_progress():
    verdict, _ = guard.advance_ledger(None, _facts(awaiting_external=True))
    assert verdict.trip is False and verdict.waiting is True


def test_repeated_exact_call_trips_repeated_failure():
    verdict, _ = guard.advance_ledger(None, _facts(repeated_exact_call_count=3))
    assert verdict.trip is True
    assert guard.REASON_REPEATED_FAILURE in verdict.reasons


def test_consecutive_empty_results_trip_no_new_evidence():
    verdict, _ = guard.advance_ledger(None, _facts(consecutive_empty_searches=2))
    assert verdict.trip is True
    assert guard.REASON_NO_NEW_EVIDENCE in verdict.reasons


def test_no_new_evidence_streak_trips_only_after_threshold():
    ledger = None
    trips = []
    for r in range(1, 5):
        verdict, ledger = guard.advance_ledger(ledger, _facts(round=r))
        trips.append(verdict.trip)
    # 首轮无基线（回执计数无前值）→ evidence_unknown，不累计；第 2/3/4 轮累计到阈值。
    assert trips == [False, False, False, True], trips


def test_new_receipts_reset_the_streak():
    ledger = None
    for r in range(1, 4):
        _, ledger = guard.advance_ledger(ledger, _facts(round=r))
    verdict, ledger = guard.advance_ledger(
        ledger, _facts(round=4, receipts_committed_total=5)
    )
    assert verdict.trip is False
    assert verdict.new_evidence is True
    assert verdict.no_evidence_rounds == 0


def test_progress_beyond_500_rounds_never_trips():
    """确定性回归：持续真实进展（每轮新回执）超过 500 轮不被有界保护误停."""

    ledger = None
    for receipts, r in enumerate(range(1, 601), start=1):
        verdict, ledger = guard.advance_ledger(
            ledger,
            _facts(
                round=r,
                receipts_committed_total=receipts,
                frontier_total=10,
                frontier_open=10 - (r // 100),
            ),
        )
        assert verdict.trip is False, (r, verdict.reasons)


def test_persistence_degraded_trips_resource_pressure():
    verdict, _ = guard.advance_ledger(None, _facts(persistence_degraded=True))
    assert verdict.trip is True
    assert guard.REASON_RESOURCE_PRESSURE in verdict.reasons


def test_sustained_context_pressure_without_evidence_trips():
    ledger = None
    last = None
    for r in range(6, 12):
        last, ledger = guard.advance_ledger(
            ledger, _facts(round=r, context_ratio=0.9)
        )
    assert last is not None and last.trip is True
    assert guard.REASON_RESOURCE_PRESSURE in last.reasons


def test_context_pressure_with_new_evidence_does_not_trip():
    ledger = None
    last = None
    for r in range(6, 12):
        last, ledger = guard.advance_ledger(
            ledger,
            _facts(round=r, context_ratio=0.9, receipts_committed_total=r),
        )
    assert last is not None and last.trip is False


def test_unreadable_evidence_never_accumulates_no_progress():
    ledger = None
    for r in range(1, 8):
        verdict, ledger = guard.advance_ledger(
            ledger, _facts(round=r, receipts_committed_total=None)
        )
        assert verdict.evidence_unknown is True
        assert verdict.trip is False
        assert verdict.no_evidence_rounds == 0


def test_observe_round_progress_writes_ledger_to_bucket():
    eng = _engine(receipts=3, frontier=(4, 2))
    verdict = guard.observe_round_progress(eng, "s1", 1)
    assert verdict.trip is False
    assert eng._run_state().round_progress_ledger["rounds_observed"] == 1


def test_observe_round_progress_treats_unreadable_obligations_as_waiting():
    def _boom(sid, **kw):
        raise RuntimeError("registry down")

    eng = _engine()
    eng.registry = SimpleNamespace(async_obligations=_boom)
    verdict = guard.observe_round_progress(eng, "s1", 1)
    assert verdict.waiting is True and verdict.trip is False


# ───────────────────────── L01.3 交接事实 ─────────────────────────


@pytest.fixture
def generation():
    token = current_run_generation.set(_GENERATION)
    try:
        yield _GENERATION
    finally:
        current_run_generation.reset(token)


def test_record_yield_handoff_persists_minimal_fields(generation):
    store = _Store(_settled_tool_events())
    eng = _engine(store=store)
    receipt = yield_mod.record_yield_handoff(
        eng, session_id="s1", rounds=12, reason_codes=[guard.REASON_NO_NEW_EVIDENCE]
    )
    assert receipt["persisted"] is True
    assert receipt["seq"] > 0
    payload = receipt["payload"]
    assert payload["schema"] == yield_mod.SCHEMA
    assert payload["origin_run_generation"] == _GENERATION
    assert payload["goal_id"] == "unknown" and payload["task_id"] == "unknown"
    assert payload["continuation"]["requires_new_generation"] is True
    assert payload["continuation"]["requires_original_budget"] is True
    assert payload["unfinished"]["pending_tool_declarations"] == 0
    assert receipt["side_effects_settled"] is True
    blob = repr(payload)
    assert "api_key" not in blob and "llm_api_key" not in blob


def test_record_yield_handoff_fail_closed_when_not_persisted(generation):
    eng = _engine(store=_Store(append_returns_none=True))
    receipt = yield_mod.record_yield_handoff(
        eng, session_id="s1", rounds=3, reason_codes=["x"]
    )
    assert receipt["persisted"] is False and receipt["seq"] is None


def test_record_yield_handoff_fail_closed_when_append_raises(generation):
    eng = _engine(store=_Store(append_raises=True))
    receipt = yield_mod.record_yield_handoff(
        eng, session_id="s1", rounds=3, reason_codes=["x"]
    )
    assert receipt["persisted"] is False


def test_yield_refused_while_obligations_outstanding():
    eng = _engine(obligations=[{"id": "child-1"}])
    allowed, reason = yield_mod.yield_allowed(eng, "s1")
    assert allowed is False and reason == "outstanding_obligations"


def test_yield_refused_when_obligations_unknown():
    def _boom(sid, **kw):
        raise RuntimeError("down")

    eng = _engine()
    eng.registry = SimpleNamespace(async_obligations=_boom)
    allowed, reason = yield_mod.yield_allowed(eng, "s1")
    assert allowed is False and reason == "obligations_unknown"


def test_yield_allowed_when_no_obligations():
    eng = _engine()
    assert yield_mod.yield_allowed(eng, "s1") == (True, "")


def _handoff_event(seq=5, origin=_GENERATION, task_budget=None):
    payload = {
        "schema": yield_mod.SCHEMA,
        "session_id": "s1",
        "origin_run_generation": origin,
        "goal_id": "GOAL-1",
        "task_id": "unknown",
        "rounds_completed": 120,
        "reason_codes": ["round_budget_exhausted"],
        "round_budget": {"status": "known", "max_iterations": 500, "source": "explicit"},
        "task_budget": task_budget if task_budget is not None else {"status": "not_bound"},
        "ingress": {"status": "known", "channel": "web", "entry": "web", "delegated": False},
        "model_policy": {
            "status": "known",
            "model_label": "m",
            "session_model_override": None,
            "override_strict": False,
        },
        "unfinished": {"pending_tool_declarations": 0},
        "continuation": {
            "idempotency_key": "key-1",
            "requires_continuation_claim": True,
            "auto_attach_authorized": False,
        },
    }
    return _Event(seq, yield_mod.EVENT_TYPE, payload)


def _issue(store, seq=5):
    """经 D 侧签发入口签发接续凭据（服务端队列动作；绑定字段取自 durable handoff 事实）."""

    issuer_engine = _engine(store=store)
    receipt = yield_mod.issue_continuation_claim(
        issuer_engine,
        session_id="s1",
        handoff_seq=seq,
        issuer="human_turn_queue",
        operation_id="op-d5",
    )
    return receipt.get("claim")


def _attach(eng, claim=None, **kw):
    if claim is None:
        claim = _issue(eng._event_store)
    return yield_mod.attach_pending_yield(eng, "s1", claim=claim, **kw)


def test_attach_requires_new_generation_and_records_original_budget(generation):
    store = _Store(_settled_tool_events() + [_handoff_event()])
    eng = _engine(store=store)
    out = _attach(eng, current_generation=_NEW_GENERATION)
    assert out["attached"] is True
    assert out["origin_run_generation"] == _GENERATION
    assert out["new_run_generation"] == _NEW_GENERATION
    cont = out["payload"]
    assert cont["budget_reset_allowed"] is False
    assert cont["resumes_unfinished_only"] is True
    assert cont["original_round_budget"]["max_iterations"] == 500
    assert yield_mod.CONTINUATION_EVENT in store.types()


def test_attach_is_idempotent(generation):
    store = _Store(_settled_tool_events() + [_handoff_event()])
    eng = _engine(store=store)
    claim = _issue(store)
    first = _attach(eng, claim=claim, current_generation=_NEW_GENERATION)
    second = _attach(eng, claim=claim, current_generation=_NEW_GENERATION)
    assert first["attached"] is True
    assert second["attached"] is False
    assert second["reason"] == "already_attached" and second["idempotent"] is True
    assert store.types().count(yield_mod.CONTINUATION_EVENT) == 1


def test_attach_refuses_old_generation(generation):
    store = _Store(_settled_tool_events() + [_handoff_event()])
    eng = _engine(store=store)
    out = _attach(eng, current_generation=_GENERATION)
    assert out["attached"] is False and out["reason"] == "same_generation_refused"
    assert yield_mod.CONTINUATION_EVENT not in store.types()


def test_attach_refuses_unknown_generation(generation):
    store = _Store(_settled_tool_events() + [_handoff_event()])
    eng = _engine(store=store)
    out = _attach(eng, current_generation="")
    assert out["attached"] is False and out["reason"] == "generation_unknown"


def test_attach_refuses_unknown_origin_generation(generation):
    store = _Store(_settled_tool_events() + [_handoff_event(origin="unknown")])
    eng = _engine(store=store)
    out = _attach(eng, current_generation=_NEW_GENERATION)
    assert out["attached"] is False and out["reason"] == "origin_generation_unknown"


def test_attach_refuses_when_run_cancelled(generation):
    store = _Store(_settled_tool_events() + [_handoff_event()])
    eng = _engine(store=store, cancel_reason="user_cancelled")
    out = _attach(eng, current_generation=_NEW_GENERATION)
    assert out["attached"] is False and out["reason"] == "run_cancelled"


def test_attach_refuses_when_budget_revoked(generation):
    store = _Store(
        _settled_tool_events()
        + [_handoff_event(task_budget={"status": "known", "phase": "stopped"})]
    )
    eng = _engine(store=store)
    out = _attach(eng, current_generation=_NEW_GENERATION)
    assert out["attached"] is False and out["reason"] == "budget_revoked"


def test_attach_holds_on_unsettled_side_effects(generation):
    store = _Store(_unsettled_tool_events() + [_handoff_event()])
    eng = _engine(store=store)
    out = _attach(eng, current_generation=_NEW_GENERATION)
    assert out["attached"] is False and out["reason"] == "unsettled_side_effects"


def test_attach_holds_when_settlement_unknown(generation):
    class _SkippedToolStore(_Store):
        """仅工具结算扫描报告坏行；交接事实扫描本身干净（隔离两种 fail-closed 原因）."""

        def read_matching(self, session_id, predicate):
            probe = _Event(0, "tool.execution.started", {})
            is_tool_scan = bool(predicate(probe))
            rows = super().read_matching(session_id, predicate)
            self.last_read_skipped = 3 if is_tool_scan else 0
            return rows

    store = _SkippedToolStore([_handoff_event()])
    eng = _engine(store=store)
    out = _attach(eng, current_generation=_NEW_GENERATION)
    assert out["attached"] is False and out["reason"] == "side_effects_unknown"


def test_attach_refuses_when_handoff_facts_unavailable(generation):
    eng = _engine(store=_Store(read_raises=True))
    out = _attach(eng, current_generation=_NEW_GENERATION)
    assert out["attached"] is False and out["reason"] == "handoff_facts_unavailable"


def test_attach_refuses_when_event_store_disabled(generation):
    eng = _engine(store=None)
    out = _attach(eng, current_generation=_NEW_GENERATION)
    assert out["attached"] is False and out["reason"] == "handoff_facts_unavailable"


def test_attach_refuses_when_continuation_not_durable(generation):
    class _NoContinuationStore(_Store):
        """仅接续事实写入失败（签发事实仍可落盘）——隔离两种 fail-closed 原因."""

        def append(self, session_id, event_type, payload):
            if event_type == yield_mod.CONTINUATION_EVENT:
                return None
            return super().append(session_id, event_type, payload)

    store = _NoContinuationStore(_settled_tool_events() + [_handoff_event()])
    eng = _engine(store=store)
    out = _attach(eng, current_generation=_NEW_GENERATION)
    assert out["attached"] is False and out["reason"] == "continuation_not_durable"


def test_attach_refuses_when_obligations_outstanding(generation):
    store = _Store(_settled_tool_events() + [_handoff_event()])
    eng = _engine(store=store, obligations=[{"id": "child-1"}])
    out = _attach(eng, current_generation=_NEW_GENERATION)
    assert out["attached"] is False and out["reason"] == "outstanding_obligations"


def test_no_pending_handoff_is_not_an_error(generation):
    eng = _engine(store=_Store(_settled_tool_events()))
    out = _attach(eng, current_generation=_NEW_GENERATION)
    assert out["attached"] is False and out["reason"] == "no_pending_handoff"


# ── V12-C31（独审 pair15 P1）：真实 WAL 回执漏斗 → 守卫跨 4 轮正反例 ──────────
#
# 递增侧在 events.py::_tool_execution_receipt_committed（L01.2；每 run 归零）。
# 本组用**真实** _EventsMixin + 真实 ToolExecutionJournal + 真实 EventStore（WAL）
# 驱动 4 轮，证明：真实 durable 提交逐轮递增 → 健康任务第 4 轮不被
# REASON_NO_NEW_EVIDENCE 虚假让出；WAL 启用但落盘失败（无 durable 提交）→ 计数
# 不递增 → 第 4 轮如实触发（保护仍有效）。不重跑 600 轮纯判据回归。

_FUNNEL_SID = "sess-c31-wal-funnel"


class _RealFunnelHost(_EventsMixin):
    """真实 events.py 回执漏斗宿主（真实 journal + 真实 WAL + 真实守卫事实源）。"""

    def __init__(self, store, data_dir, bucket):
        self._event_store = store
        self.settings = SimpleNamespace(data_dir=str(data_dir))
        self.session = None
        self._run_state = lambda: bucket
        # 置 None：让 journal 直接走真实 store（含落盘失败吞没 → event=None）
        self._event_append = None
        self._append_message_event = None
        self._tool_cycle = SimpleNamespace(_goal_frontier_counts=lambda sid: (0, 0))
        self.registry = SimpleNamespace(async_obligations=lambda sid, **kw: [])


def _funnel_bucket():
    return SimpleNamespace(
        stagnation_state={"fp": None, "count": 0, "empty_count": 0},
        last_breakdown={},
        round_progress_ledger=None,
        round_progress_receipts=0,
        yield_continuation=None,
        cancel_reason="",
        run_ingress_facts={"channel": "web", "entry": "web", "delegated": False},
        continuation_round_budget_set=False,
        continuation_round_budget=None,
    )


class _WalDownStore:
    """WAL 启用但落盘失败：真实 _append_event 吞异常 → event=None → committed=False。"""

    enabled = True
    last_read_skipped = 0

    def append(self, session_id, event_type, payload):
        raise OSError("wal down")

    def exists(self, session_id):
        return False

    def read(self, session_id):
        return []


def _drive_four_rounds(host, bucket):
    rows = []
    for r in range(1, 5):
        committed = host._tool_execution_receipt_committed(
            _FUNNEL_SID,
            execution_id=f"ex-{r}",
            round_no=r,
            tool_call_id=f"call-{r}",
            tool_name="read_file",
            result_state_sha256="sha",
        )
        verdict = guard.observe_round_progress(host, _FUNNEL_SID, r)
        rows.append((committed, int(bucket.round_progress_receipts), verdict))
    return rows


def test_real_wal_receipts_increment_and_guard_never_trips_no_new_evidence(tmp_path):
    store = EventStore(tmp_path / "events")
    bucket = _funnel_bucket()
    host = _RealFunnelHost(store, tmp_path / "data", bucket)
    rows = _drive_four_rounds(host, bucket)
    assert [row[0] for row in rows] == [True, True, True, True]
    assert [row[1] for row in rows] == [1, 2, 3, 4]
    for r, (_committed, _total, verdict) in enumerate(rows, start=1):
        assert verdict.trip is False, (r, verdict.reasons)
        assert guard.REASON_NO_NEW_EVIDENCE not in verdict.reasons, (r, verdict.reasons)


def test_wal_active_without_durable_commit_never_increments_and_guard_trips(tmp_path):
    bucket = _funnel_bucket()
    host = _RealFunnelHost(_WalDownStore(), tmp_path / "data", bucket)
    rows = _drive_four_rounds(host, bucket)
    assert [row[0] for row in rows] == [False, False, False, False]
    assert [row[1] for row in rows] == [0, 0, 0, 0]
    assert [row[2].trip for row in rows] == [False, False, False, True]
    assert guard.REASON_NO_NEW_EVIDENCE in rows[-1][2].reasons
