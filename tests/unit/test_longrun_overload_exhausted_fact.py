"""V12-529-D4: 权威过载耗尽事实（overload.exhausted）——run 终态前持久化的唯一准入事实源.

契约:
- 只对 client 标注的真实「整响应级过载拒绝 + 有界重试耗尽」写权威事实；engine 不得从
  HTTP 状态自行推断（client 标注是唯一来源）；
- 无 queue_id（普通直接发送）同样写；缺失值一律显式 "unknown"，不伪造、不留空；
- 持久化失败（事件写入返回 None / 抛异常 / 事件存储未启用）→ 不得宣称可恢复：
  不调用 B 侧账本入口、不写 overload.handoff，本 run 终态如实保留；
- 取消 / 永久配额 / 鉴权 / 部分输出 / 未知或未结算副作用 / 未知代次 / 未知 ingress /
  未知预算或权限 → auto_recoverable=False + 机器可读原因，绝不进入自动恢复；
- 权威事实先于 B 侧账本登记与 run 终态（run.end 由 run_finalizer 在循环退出后写）；
- 同一 run 至多一条权威事实（幂等）；payload 不含凭据、响应体与消息正文。
"""
import json
from collections.abc import Callable
from types import SimpleNamespace

import pytest

from llm_loop.core.loop.engine import LoopEngine
from llm_loop.core.loop.engine_services import overload_exhausted_fact as fact_mod
from llm_loop.core.loop.engine_services.recovery_controller import RecoveryController
from llm_loop.core.loop.engine_services.runtime_params import RuntimeParamsService
from llm_loop.core.run_context import current_run_generation
from llm_loop.llm.errors import LLMHTTPError

_SESSION = "sess-d4"
_QUEUE_ID = "q-d4"
_GENERATION = "gen-d4"
UNKNOWN = "unknown"


class _Event:
    def __init__(self, seq, type_, payload):
        self.seq = seq
        self.type = type_
        self.payload = payload


class _Store:
    enabled = True

    def __init__(
        self,
        events=None,
        *,
        append_returns_none=False,
        append_raises=False,
        read_raises=False,
        skipped=0,
        use_read_matching=True,
    ):
        self.rows = []
        self.events = list(events or [])
        self._seq = max([e.seq for e in self.events], default=0)
        self.append_returns_none = append_returns_none
        self.append_raises = append_raises
        self.read_raises = read_raises
        self.last_read_skipped = skipped
        self.use_read_matching = use_read_matching
        # 旧事件存储面无 read_matching（None=不可调用 → 生产侧回退 read()）
        self.read_matching: Callable[[str, Callable[[object], bool]], list[_Event]] | None = (
            self._read_matching if use_read_matching else None
        )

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

    def _read_matching(self, session_id, predicate):
        if self.read_raises:
            raise RuntimeError("unreadable")
        return [e for e in self.events if predicate(e)]

    def last_seq(self, session_id):
        return self._seq

    def types(self):
        return [row[1] for row in self.rows]

    def fact_payloads(self):
        return [row[2] for row in self.rows if row[1] == fact_mod.EVENT_TYPE]


class _MissingSessionStore(_Store):
    """会话事件流不存在（exists=False → 副作用结算事实不可读）."""

    def exists(self, session_id):
        return False


def _tool_events(execution_id="ex-1", *, started=True, finished=True, committed=True, seq0=10):
    rows = []
    if started:
        rows.append(_Event(seq0, "tool.execution.started", {"execution_id": execution_id}))
    if finished:
        rows.append(_Event(seq0 + 1, "tool.execution.finished", {"execution_id": execution_id}))
    if committed:
        rows.append(
            _Event(
                seq0 + 2,
                "tool.execution.receipt_committed",
                {"execution_id": execution_id, "result_state_sha256": "sha-1"},
            )
        )
    return rows


_DEFAULT_CLIENT_FACTS = {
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


def _exhausted(**over):
    exc = LLMHTTPError(
        "HTTP 529: Overloaded | upstream overloaded",
        status_code=over.pop("status_code", 529),
        body='{"error":{"type":"overloaded_error"}}',
        provider="minimax",
        retry_after_seconds=over.pop("retry_after_seconds", 12.0),
    )
    # client 在抛出前动态附加的过载标注（生产侧同为动态属性，engine 按 getattr 读取）：
    # 运行期对象保持裸 LLMHTTPError（四个属性已在 errors.LLMHTTPError 上做类型声明、
    # 无类级默认值），此处按生产同款动态附加，不 cast、不改类型面。
    exc.overload_attempts = over.pop("overload_attempts", 2)
    exc.overload_abort_reason = over.pop("overload_abort_reason", "exhausted")
    exc.overload_exhausted = over.pop("overload_exhausted", True)
    facts = over.pop("overload_facts", None)
    if facts is None:
        facts = dict(_DEFAULT_CLIENT_FACTS)
    if facts is not False:
        exc.overload_facts = facts
    if over:
        raise AssertionError(f"unexpected overrides: {sorted(over)}")
    return exc


class _Recorder:
    def __init__(self):
        self.calls = []

    def __call__(self, hq, **kwargs) -> dict[str, object]:
        self.calls.append({"hq": hq, **kwargs})
        return {
            "recorded": True,
            "reason_code": "overload_handoff_recorded",
            "queue_id": _QUEUE_ID,
            "handoff_id": "hoff-1",
            "next_at": 1234.5,
        }


_RECORDER_SLOT: dict[str, object] = {}


def _install_recorder(monkeypatch, recorder: _Recorder) -> None:
    """D 侧依赖注入：把 B 侧记录器绑到 engine（与 web 装配 bind_overload_handoff_queue 同口径）."""
    monkeypatch.setitem(_RECORDER_SLOT, "recorder", recorder)


def _bucket(**over):
    base = {
        "current_turn_ref": 0,
        "cancel_reason": "",
        "active_run_ingress_event_seq": 7,
        "overload_exhausted_fact_recorded": False,
    }
    base.update(over)
    return SimpleNamespace(**base)


class _RuntimeParamsStub(RuntimeParamsService):
    """轮次上限替身：engine 只经 _runtime_max_iterations 读上限（不跑真 settings 解析）."""

    def __init__(self, limit: int | None) -> None:
        self._limit = limit

    def _runtime_max_iterations(self):
        return self._limit


class _RecoveryStub(RecoveryController):
    """e1210 收尾入口替身：只替换 _e1210_llm_error_finalize（run 终态收口观察点）."""

    def __init__(self, finalize) -> None:
        self._finalize = finalize

    def _e1210_llm_error_finalize(self, *args, **kwargs):
        return self._finalize(*args, **kwargs)


class _FactEngine(LoopEngine):
    """裸构造的 engine 替身（不跑 __init__）：显式声明本测试装配的协作者面.

    settings（frozen dataclass）与 run 状态桶（dataclass）保持替身对象——换成真实实例会
    暴露生产默认字段面，改变被测路径的 fail-closed 分支（故只声明类型面，零行为差）。
    """

    _run_state: Callable[[], SimpleNamespace]
    settings: SimpleNamespace


def _engine(*, store=None, hq=None, bucket=None, budget=True, runner=None):
    eng = _FactEngine.__new__(_FactEngine)
    eng.overload_handoff_queue = hq
    eng.overload_handoff_recorder = _RECORDER_SLOT.get("recorder")
    eng._event_store = store
    stable_bucket = bucket if bucket is not None else _bucket()
    eng._run_state = lambda: stable_bucket
    if budget:
        eng.settings = SimpleNamespace(
            max_iterations=500, max_iterations_source="historical_default"
        )
        eng.runtime = None
        eng._runtime_params = _RuntimeParamsStub(500)
    if runner is not None:
        eng.runner = runner
    return eng


def _sess(metadata=None, *, model_override=None):
    return SimpleNamespace(
        messages=[SimpleNamespace(metadata=dict(metadata or {}))],
        model_override=model_override,
    )


@pytest.fixture
def generation():
    token = current_run_generation.set(_GENERATION)
    try:
        yield _GENERATION
    finally:
        current_run_generation.reset(token)


def _record(eng, exc, *, sess=None, rounds=47, metadata=None):
    return eng._record_overload_exhausted_fact(
        session_id=_SESSION,
        exc=exc,
        rounds=rounds,
        sess=sess if sess is not None else _sess(metadata),
        turn_metadata=metadata,
    )


# ── 正例：权威事实落盘 + 可自动恢复 + 先于账本登记 ────────────────────────────


def test_authoritative_fact_persisted_with_full_binding(generation):
    store = _Store(_tool_events())
    eng = _engine(store=store, hq=object())
    receipt = _record(
        eng,
        _exhausted(),
        sess=_sess(
            {"human_turn_queue_id": _QUEUE_ID, "ingress_channel": "web", "ingress_entry": "web"},
            model_override="minimax/MiniMax-M4",
        ),
        metadata={
            "human_turn_queue_id": _QUEUE_ID,
            "ingress_channel": "web",
            "ingress_entry": "web",
        },
    )

    assert receipt is not None
    assert receipt["persisted"] is True
    assert receipt["auto_recoverable"] is True
    assert receipt["not_recoverable_reasons"] == []
    assert store.types() == [fact_mod.EVENT_TYPE]
    payload = store.fact_payloads()[0]
    assert payload["schema"] == fact_mod.SCHEMA
    assert payload["session_id"] == _SESSION
    assert payload["run_generation"] == _GENERATION
    assert payload["ingress"]["queue_id"] == _QUEUE_ID
    assert payload["ingress"]["channel"] == "web"
    assert payload["ingress"]["event_seq"] == 7
    assert payload["ingress"]["credible"] is True
    assert payload["request"]["model"] == "MiniMax-M4"
    assert payload["request"]["provider"] == "minimax"
    assert payload["request"]["wire_protocol"] == "openai"
    assert payload["request"]["status_code"] == 529
    assert payload["request"]["abort_reason"] == "exhausted"
    assert payload["request"]["physical_attempts"] == 3
    assert payload["request"]["overload_retries_used"] == 2
    assert payload["request"]["retry_after_s"] == 12.0
    assert payload["request"]["retry_after_status"] == "present"
    assert payload["request"]["output_before_rejection"] is False
    assert payload["request"]["session_model_override"] == "minimax/MiniMax-M4"
    assert payload["request"]["override_strict"] is True
    assert payload["round"]["unfinished_round"] == 47
    assert payload["goal_id"] == UNKNOWN
    assert payload["task_id"] == UNKNOWN
    assert payload["budget"]["status"] == "known"
    assert payload["budget"]["output_budget"]["output_budget_source"] == "model_default"
    assert payload["budget"]["rounds"]["max_iterations"] == 500
    assert payload["budget"]["rounds"]["source"] == "historical_default"
    assert payload["budget"]["rounds"]["rounds_remaining"] == 453
    assert payload["budget"]["task_budget"]["status"] == "not_bound"
    assert payload["permission"]["status"] == "known"
    assert payload["permission"]["run_cancelled"] is False
    assert payload["tool_receipts"]["status"] == "known"
    assert payload["tool_receipts"]["settled_count"] == 1
    assert payload["tool_receipts"]["settled_refs"][0]["execution_id"] == "ex-1"
    assert payload["tool_receipts"]["unsettled"] == []
    assert payload["tool_receipts"]["this_round"] == "not_reached"
    assert payload["auto_recoverable"] is True


def test_fact_precedes_ledger_registration_and_finalize(generation, monkeypatch):
    recorder = _Recorder()
    _install_recorder(monkeypatch, recorder)
    store = _Store(_tool_events())
    eng = _engine(store=store, hq=object())
    order: list[str] = []

    def _finalize(*args, **kwargs):
        # 权威事实必须在 run 终态收口（finalize）之前已经落盘
        assert fact_mod.EVENT_TYPE in store.types()
        order.append("finalize")
        return "final:llm_error"

    eng._recovery = _RecoveryStub(_finalize)
    cap = SimpleNamespace(fire=lambda *a, **k: order.append("capture"))
    sess = _sess({"human_turn_queue_id": _QUEUE_ID, "ingress_channel": "web", "ingress_entry": "web"})

    final, resp = eng._llm_error_round_exit(
        sess, cap, _exhausted(), _SESSION, 5, 47, "llm_error"
    )

    assert (final, resp) == ("final:llm_error", None)
    assert order == ["capture", "finalize"]
    assert store.types() == [fact_mod.EVENT_TYPE, "overload.handoff"]
    assert len(recorder.calls) == 1
    assert recorder.calls[0]["queue_id"] == _QUEUE_ID
    # 事实事件 seq 早于账本观测事件（append 顺序即 seq 顺序）
    assert store.rows[0][2]["auto_recoverable"] is True


def test_direct_send_without_queue_id_still_writes_fact(generation, monkeypatch):
    recorder = _Recorder()
    _install_recorder(monkeypatch, recorder)
    store = _Store(_tool_events())
    eng = _engine(store=store, hq=object())

    receipt = _record(
        eng,
        _exhausted(),
        sess=_sess({"ingress_channel": "web", "ingress_entry": "web"}),
        metadata={"ingress_channel": "web", "ingress_entry": "web"},
    )

    assert receipt is not None
    assert receipt["persisted"] is True
    assert receipt["auto_recoverable"] is True
    payload = store.fact_payloads()[0]
    assert payload["ingress"]["queue_id"] == UNKNOWN
    assert payload["ingress"]["credible"] is True
    # 无 queue 绑定 → 不调用 B 侧账本入口（不伪造 claim）
    assert recorder.calls == []


# ── 负例：未知 / 未结算 / 取消 / 部分输出 / 非过载 → 不得进入自动恢复 ──────────


def test_unbound_ingress_is_not_auto_recoverable(generation, monkeypatch):
    recorder = _Recorder()
    _install_recorder(monkeypatch, recorder)
    store = _Store(_tool_events())
    eng = _engine(store=store, hq=object())

    receipt = _record(eng, _exhausted(), sess=_sess({}), metadata={})

    assert receipt is not None
    assert receipt["persisted"] is True
    assert receipt["auto_recoverable"] is False
    assert fact_mod.NR_INGRESS_UNBOUND in receipt["not_recoverable_reasons"]
    payload = store.fact_payloads()[0]
    assert payload["ingress"]["queue_id"] == UNKNOWN
    assert payload["ingress"]["channel"] == UNKNOWN
    assert payload["ingress"]["credible"] is False
    assert recorder.calls == []


def test_unknown_generation_is_not_auto_recoverable(monkeypatch):
    recorder = _Recorder()
    _install_recorder(monkeypatch, recorder)
    store = _Store(_tool_events())
    eng = _engine(store=store, hq=object())
    token = current_run_generation.set("")
    try:
        receipt = _record(
            eng,
            _exhausted(),
            metadata={"human_turn_queue_id": _QUEUE_ID, "ingress_channel": "web", "ingress_entry": "web"},
        )
    finally:
        current_run_generation.reset(token)
    assert receipt is not None
    assert receipt["persisted"] is True
    assert receipt["auto_recoverable"] is False
    assert fact_mod.NR_GENERATION_UNKNOWN in receipt["not_recoverable_reasons"]
    assert store.fact_payloads()[0]["run_generation"] == UNKNOWN
    assert recorder.calls == []


def test_persistence_failure_never_claims_recoverable(generation, monkeypatch):
    recorder = _Recorder()
    _install_recorder(monkeypatch, recorder)
    store = _Store(_tool_events(), append_returns_none=True)
    eng = _engine(store=store, hq=object())
    eng._recovery = _RecoveryStub(lambda *a, **k: "final:llm_error")
    cap = SimpleNamespace(fire=lambda *a, **k: None)
    sess = _sess({"human_turn_queue_id": _QUEUE_ID, "ingress_channel": "web", "ingress_entry": "web"})

    final, resp = eng._llm_error_round_exit(sess, cap, _exhausted(), _SESSION, 5, 47, "llm_error")

    assert (final, resp) == ("final:llm_error", None)
    assert store.types() == [fact_mod.EVENT_TYPE]  # 尝试写入但未落盘
    assert recorder.calls == []  # 未持久化 → 不得登记可恢复交接
    assert "overload.handoff" not in store.types()


def test_append_exception_and_disabled_store_never_claim_recoverable(generation, monkeypatch):
    recorder = _Recorder()
    _install_recorder(monkeypatch, recorder)
    for store in (_Store(_tool_events(), append_raises=True), _Store(_tool_events())):
        if store.append_raises is False:
            store.enabled = False
        eng = _engine(store=store, hq=object())
        receipt = _record(
            eng,
            _exhausted(),
            metadata={"human_turn_queue_id": _QUEUE_ID, "ingress_channel": "web", "ingress_entry": "web"},
        )
        assert receipt is not None
        assert receipt["persisted"] is False
        assert receipt["auto_recoverable"] is False
    assert recorder.calls == []


def test_non_exhausted_errors_write_no_fact(generation, monkeypatch):
    recorder = _Recorder()
    _install_recorder(monkeypatch, recorder)
    store = _Store(_tool_events())
    eng = _engine(store=store, hq=object())
    metadata = {"human_turn_queue_id": _QUEUE_ID, "ingress_channel": "web", "ingress_entry": "web"}

    plain = LLMHTTPError("HTTP 529", status_code=529, provider="minimax")
    assert _record(eng, plain, metadata=metadata) is None
    cancelled = _exhausted(overload_exhausted=False, overload_abort_reason="cancelled")
    assert _record(eng, cancelled, metadata=metadata) is None
    quota = LLMHTTPError(
        "HTTP 429: insufficient quota",
        status_code=429,
        body="insufficient quota",
        provider="minimax",
    )
    assert _record(eng, quota, metadata=metadata) is None

    assert store.rows == []
    assert recorder.calls == []


def test_unsettled_side_effects_block_auto_recovery(generation, monkeypatch):
    recorder = _Recorder()
    _install_recorder(monkeypatch, recorder)
    store = _Store(_tool_events(finished=False, committed=False))
    eng = _engine(store=store, hq=object())

    receipt = _record(
        eng,
        _exhausted(),
        metadata={"human_turn_queue_id": _QUEUE_ID, "ingress_channel": "web", "ingress_entry": "web"},
    )

    assert receipt is not None
    assert receipt["auto_recoverable"] is False
    assert fact_mod.NR_UNSETTLED_SIDE_EFFECTS in receipt["not_recoverable_reasons"]
    payload = store.fact_payloads()[0]
    assert payload["tool_receipts"]["unsettled"] == ["ex-1"]
    assert recorder.calls == []


@pytest.mark.parametrize(
    "store_kwargs",
    [
        {"read_raises": True},
        {"skipped": 2},
        {"events": []},
    ],
)
def test_unknown_side_effect_facts_block_auto_recovery(generation, monkeypatch, store_kwargs):
    recorder = _Recorder()
    _install_recorder(monkeypatch, recorder)
    if store_kwargs.get("events") == []:
        store = _MissingSessionStore([])
    else:
        store = _Store(_tool_events(), **store_kwargs)
    eng = _engine(store=store, hq=object())

    receipt = _record(
        eng,
        _exhausted(),
        metadata={"human_turn_queue_id": _QUEUE_ID, "ingress_channel": "web", "ingress_entry": "web"},
    )

    assert receipt is not None
    assert receipt["auto_recoverable"] is False
    assert fact_mod.NR_SIDE_EFFECTS_UNAVAILABLE in receipt["not_recoverable_reasons"]
    assert store.fact_payloads()[0]["tool_receipts"]["status"] == "unknown"
    assert recorder.calls == []


def test_cancelled_run_blocks_auto_recovery(generation, monkeypatch):
    recorder = _Recorder()
    _install_recorder(monkeypatch, recorder)
    store = _Store(_tool_events())
    eng = _engine(
        store=store,
        hq=object(),
        runner=SimpleNamespace(enabled=True, cancel_reason=lambda session_id: "user_stop"),
    )

    receipt = _record(
        eng,
        _exhausted(),
        metadata={"human_turn_queue_id": _QUEUE_ID, "ingress_channel": "web", "ingress_entry": "web"},
    )

    assert receipt is not None
    assert receipt["auto_recoverable"] is False
    assert fact_mod.NR_RUN_CANCELLED in receipt["not_recoverable_reasons"]
    assert store.fact_payloads()[0]["permission"]["run_cancelled"] is True
    assert recorder.calls == []


def test_unknown_request_and_budget_facts_block_auto_recovery(generation, monkeypatch):
    recorder = _Recorder()
    _install_recorder(monkeypatch, recorder)
    store = _Store(_tool_events())
    eng = _engine(store=store, hq=object(), budget=False)

    receipt = _record(
        eng,
        _exhausted(overload_facts=False),
        metadata={"human_turn_queue_id": _QUEUE_ID, "ingress_channel": "web", "ingress_entry": "web"},
    )

    assert receipt is not None
    assert receipt["auto_recoverable"] is False
    reasons = receipt["not_recoverable_reasons"]
    assert fact_mod.NR_REQUEST_FACTS_UNKNOWN in reasons
    assert fact_mod.NR_BUDGET_FACTS_UNKNOWN in reasons
    payload = store.fact_payloads()[0]
    assert payload["request"]["model"] == UNKNOWN
    assert payload["request"]["physical_attempts"] == UNKNOWN
    assert payload["request"]["output_before_rejection"] == UNKNOWN
    assert payload["budget"]["status"] == "unknown"
    assert payload["budget"]["rounds"]["status"] == "unknown"
    assert recorder.calls == []


def test_partial_output_and_inconsistent_facts_block_auto_recovery(generation, monkeypatch):
    recorder = _Recorder()
    _install_recorder(monkeypatch, recorder)
    metadata = {"human_turn_queue_id": _QUEUE_ID, "ingress_channel": "web", "ingress_entry": "web"}

    seen = dict(_DEFAULT_CLIENT_FACTS)
    seen["output_seen"] = True
    store_seen = _Store(_tool_events())
    receipt = _record(_engine(store=store_seen, hq=object()), _exhausted(overload_facts=seen), metadata=metadata)
    assert receipt is not None
    assert fact_mod.NR_PARTIAL_OUTPUT in receipt["not_recoverable_reasons"]

    store_status = _Store(_tool_events())
    receipt = _record(_engine(store=store_status, hq=object()), _exhausted(status_code=500), metadata=metadata)
    assert receipt is not None
    assert fact_mod.NR_STATUS_NOT_RECOVERABLE in receipt["not_recoverable_reasons"]

    store_abort = _Store(_tool_events())
    receipt = _record(
        _engine(store=store_abort, hq=object()),
        _exhausted(overload_abort_reason="cancelled"),
        metadata=metadata,
    )
    assert receipt is not None
    assert fact_mod.NR_ABORT_NOT_RECOVERABLE in receipt["not_recoverable_reasons"]

    assert recorder.calls == []


def test_retry_after_status_variants(generation):
    metadata = {"human_turn_queue_id": _QUEUE_ID, "ingress_channel": "web", "ingress_entry": "web"}
    store_absent = _Store(_tool_events())
    _record(_engine(store=store_absent, hq=object()), _exhausted(retry_after_seconds=None), metadata=metadata)
    store_malformed = _Store(_tool_events())
    _record(
        _engine(store=store_malformed, hq=object()),
        _exhausted(retry_after_seconds=float("inf")),
        metadata=metadata,
    )
    payloads = store_absent.fact_payloads() + store_malformed.fact_payloads()
    assert payloads[0]["request"]["retry_after_status"] == "absent"
    assert payloads[0]["request"]["retry_after_s"] is None
    assert payloads[1]["request"]["retry_after_status"] == "malformed"
    assert payloads[1]["request"]["retry_after_s"] == UNKNOWN


def test_single_authoritative_fact_per_run(generation):
    store = _Store(_tool_events())
    eng = _engine(store=store, hq=object())
    metadata = {"human_turn_queue_id": _QUEUE_ID, "ingress_channel": "web", "ingress_entry": "web"}

    first = _record(eng, _exhausted(), metadata=metadata)
    second = _record(eng, _exhausted(), metadata=metadata)

    assert first is not None
    assert first["persisted"] is True
    assert second is None
    assert store.types() == [fact_mod.EVENT_TYPE]


def test_payload_carries_no_credentials_or_content(generation):
    store = _Store(_tool_events())
    eng = _engine(store=store, hq=object())
    _record(
        eng,
        _exhausted(),
        metadata={"human_turn_queue_id": _QUEUE_ID, "ingress_channel": "web", "ingress_entry": "web"},
    )
    blob = json.dumps(store.fact_payloads()[0], ensure_ascii=False)
    for forbidden in ("api_key", "Authorization", "overloaded_error", "messages", "content"):
        assert forbidden not in blob


def test_task_budget_bound_active_and_inactive(generation, monkeypatch):
    import llm_loop.resources.task_budget_dispatch as dispatch

    metadata = {"human_turn_queue_id": _QUEUE_ID, "ingress_channel": "web", "ingress_entry": "web"}

    def _execution(phase):
        return SimpleNamespace(
            budget_id="bud-1",
            store=SimpleNamespace(
                read=lambda budget_id: {
                    "phase": phase,
                    "revision": 3,
                    "stop_reason": "",
                    "grant": {
                        "deadline_epoch_s": 999.0,
                        "profile": "web-glm-one-physical-attempt-v3",
                        "provider_identity": "glm",
                        "exact_model_ref": "glm-5.3",
                        "human_turn_ref": "turn-1",
                    },
                    "reservations": {"r1": {}},
                }
            ),
        )

    monkeypatch.setattr(dispatch, "active_task_budget", lambda: _execution("active"))
    store_active = _Store(_tool_events())
    receipt = _record(_engine(store=store_active, hq=object()), _exhausted(), metadata=metadata)
    assert receipt is not None
    payload = store_active.fact_payloads()[-1]
    assert payload["budget"]["task_budget"]["status"] == "known"
    assert payload["budget"]["task_budget"]["phase"] == "active"
    assert receipt["auto_recoverable"] is True

    monkeypatch.setattr(dispatch, "active_task_budget", lambda: _execution("stop_requested"))
    store_stopped = _Store(_tool_events())
    receipt = _record(_engine(store=store_stopped, hq=object()), _exhausted(), metadata=metadata)
    assert receipt is not None
    assert fact_mod.NR_TASK_BUDGET_NOT_ACTIVE in receipt["not_recoverable_reasons"]
    assert receipt["auto_recoverable"] is False


def test_scan_tool_settlement_supports_plain_read(generation):
    class _PlainStore(_Store):
        """旧事件存储面：无 read_matching，回退 read()."""

        def __init__(self, events=None):
            super().__init__(events, use_read_matching=False)

    result = fact_mod.scan_tool_settlement(_PlainStore(_tool_events()), _SESSION)
    assert result["status"] == "known"
    assert result["settled_count"] == 1
    assert result["unsettled"] == []


# ── V12-C60（独审组4 P1）：D20 stream_error_zero_delivered / chain_bound 生产语义覆盖 ──


def _stream_error_exc(*, facts_status=200, abort_reason="stream_error_retries_exhausted",
                     delivered_output=False):
    """D20 形态：HTTP 2xx + 流内 error 且零已投递（client 标注 rejection_kind）。

    status 同时落在异常属性与 client 标注事实（build 的 2xx 闸读异常属性，
    请求事实面读标注——两侧一致才代表真实 wire 状态）。
    """
    facts = dict(_DEFAULT_CLIENT_FACTS)
    facts["rejection_kind"] = "stream_error_zero_delivered"
    facts["status_code"] = facts_status
    exc = _exhausted(status_code=facts_status, overload_abort_reason=abort_reason, overload_facts=facts)
    exc.delivered_output = delivered_output
    return exc


def _record_stream(eng, exc, *, chain_bound=None, generation=None):
    """走生产同路径（engine._record_overload_exhausted_fact）；chain_bound 经实例级
    覆盖 _stream_error_chain_bound 注入（None 即非该形态/无链事实，与生产一致）。"""
    eng._stream_error_chain_bound = lambda session_id, e: chain_bound
    return eng._record_overload_exhausted_fact(
        session_id=_SESSION,
        exc=exc,
        rounds=3,
        sess=_sess({"human_turn_queue_id": _QUEUE_ID, "ingress_channel": "web", "ingress_entry": "web"}),
        turn_metadata={
            "human_turn_queue_id": _QUEUE_ID,
            "ingress_channel": "web",
            "ingress_entry": "web",
        },
    )


def test_stream_error_zero_delivered_bounded_chain_recovers(generation):
    store = _Store(_tool_events())
    eng = _engine(store=store, hq=object())
    receipt = _record_stream(eng, _stream_error_exc(), chain_bound={"prior": 1, "max": 2, "reason": "bounded"})
    assert receipt is not None and receipt["persisted"] is True
    assert receipt["auto_recoverable"] is True
    assert receipt["not_recoverable_reasons"] == []
    payload = receipt["payload"]
    assert payload["chain"]["status"] == "known"
    assert payload["recovery"]["mode"] == "continuation"


def test_stream_error_zero_delivered_chain_cap_gives_visible_backoff(generation):
    store = _Store(_tool_events())
    eng = _engine(store=store, hq=object())
    receipt = _record_stream(eng, _stream_error_exc(), chain_bound={"prior": 2, "max": 2, "reason": "cap"})
    assert receipt is not None and receipt["persisted"] is True
    assert fact_mod.NR_CHAIN_BOUNDED in receipt["not_recoverable_reasons"]
    assert receipt["auto_recoverable"] is False
    assert receipt["payload"]["recovery"]["mode"] == "visible_backoff"
    assert receipt["payload"]["recovery"]["condition"] == "chain_resets_on_real_progress_or_new_human_task"


def test_stream_error_zero_delivered_delivered_output_blocks_recovery(generation):
    store = _Store(_tool_events())
    eng = _engine(store=store, hq=object())
    receipt = _record_stream(eng, _stream_error_exc(delivered_output=True), chain_bound={"prior": 0, "max": 2, "reason": "t"})
    assert receipt is not None and receipt["persisted"] is True
    assert fact_mod.NR_PARTIAL_OUTPUT in receipt["not_recoverable_reasons"]
    assert receipt["auto_recoverable"] is False
    assert receipt["payload"]["recovery"]["mode"] == "none"


def test_stream_error_zero_delivered_non_2xx_blocks_recovery(generation):
    store = _Store(_tool_events())
    eng = _engine(store=store, hq=object())
    receipt = _record_stream(eng, _stream_error_exc(facts_status=500), chain_bound={"prior": 0, "max": 2, "reason": "t"})
    assert receipt is not None and receipt["persisted"] is True
    assert fact_mod.NR_STATUS_NOT_RECOVERABLE in receipt["not_recoverable_reasons"]
    assert receipt["auto_recoverable"] is False


def test_stream_error_zero_delivered_chain_facts_unknown_blocks_recovery(generation):
    store = _Store(_tool_events())
    eng = _engine(store=store, hq=object())
    receipt = _record_stream(eng, _stream_error_exc(), chain_bound={"prior": "x", "max": None, "reason": "bad"})
    assert receipt is not None and receipt["persisted"] is True
    assert fact_mod.NR_CHAIN_FACTS_UNKNOWN in receipt["not_recoverable_reasons"]
    assert receipt["payload"]["chain"]["status"] == "unknown"
    assert receipt["auto_recoverable"] is False
