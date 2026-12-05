"""V12-P0-529-D3: engine 侧过载耗尽可恢复交接（D 侧事实装配 + B 侧账本入口）.

契约（B 侧 web/overload_handoff.record_overload_handoff 的 D 侧调用点）:
- 只在 client 标注的真实「整响应级过载拒绝 + 有界重试耗尽」事实上登记；
  engine 不得从 HTTP 状态自行推断（client 事实是唯一来源）；
- 只在存在可信 ingress 绑定（user_metadata["human_turn_queue_id"]）时调用；
  无绑定不伪造 claim、不造 queue 条目（普通直接发送的入口绑定属 B 侧 queue/route）；
- hq 未绑定 / run_generation 缺失 / B 模块不可用 / 记录器异常 → 一律 fail-closed：
  不登记、不改变本 run 终态（llm_error 如实保留）、不重放、不静默切模型；
- 严格模型（会话显式 override）不因交接被改写；交接不构成「原轮已恢复」的宣称。
"""
import inspect
import sys
import types
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import pytest

from llm_loop.config import Settings
from llm_loop.core.loop.engine import LoopEngine
from llm_loop.core.loop.engine_services.recovery_controller import RecoveryController
from llm_loop.core.loop.engine_services.runtime_params import RuntimeParamsService
from llm_loop.core.loop.runstate import _RunState
from llm_loop.core.run_context import current_run_generation
from llm_loop.llm.errors import LLMError, LLMHTTPError

_SESSION = "sess-1"
_QUEUE_ID = "q-123"
_GENERATION = "gen-abc"


class _ExhaustedHTTPError(LLMHTTPError):
    """client 标注的过载耗尽事实（生产由 client 动态挂到异常实例上；此处显式声明形状）."""

    overload_attempts: int
    overload_abort_reason: str
    overload_exhausted: bool
    overload_facts: dict


class _StubRuntimeParams(RuntimeParamsService):
    """运行时参数替身：本测试显式提供权威轮次预算（不回落 settings 兜底解析）."""

    def _runtime_max_iterations(self) -> int | None:
        return 500


class _StubRecovery(RecoveryController):
    """恢复域替身：只覆写被测出口的 finalize（不跑真实 ERR1210 收尾）."""

    def _e1210_llm_error_finalize(
        self, session_id: str, exc: LLMError, msg_count: int, defer_reason: str
    ) -> str:
        return f"final:{defer_reason}"


def _exhausted_error(**overrides) -> LLMHTTPError:
    exc = _ExhaustedHTTPError(
        "HTTP 529: Overloaded | upstream overloaded",
        status_code=529,
        body='{"error":{"type":"overloaded_error"}}',
        provider="minimax",
        retry_after_seconds=overrides.pop("retry_after_seconds", 12.0),
    )
    exc.overload_attempts = overrides.pop("overload_attempts", 2)
    exc.overload_abort_reason = overrides.pop("overload_abort_reason", "exhausted")
    exc.overload_exhausted = overrides.pop("overload_exhausted", True)
    # V12-529-D4: client 侧权威每请求事实（预算/模型/物理尝试/输出前）
    exc.overload_facts = overrides.pop(
        "overload_facts",
        {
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
                "output_budget_notes": [],
                "output_budget_blocked_reason": None,
                "output_budget_historical_default_not_applied": 16000,
            },
        },
    )
    return exc


class _Recorder:
    def __init__(self, receipt=None, raises: bool = False) -> None:
        self.calls: list[dict] = []
        self._receipt = receipt or {
            "recorded": True,
            "reason_code": "overload_handoff_recorded",
            "queue_id": _QUEUE_ID,
            "handoff_id": "hoff_1",
            "next_at": 1234.5,
        }
        self._raises = raises

    def __call__(self, hq, **kwargs):
        self.calls.append({"hq": hq, **kwargs})
        if self._raises:
            raise RuntimeError("ledger unavailable")
        return dict(self._receipt)


class _Event:
    def __init__(self, seq, type_, payload):
        self.seq = seq
        self.type = type_
        self.payload = payload


class _EventStore:
    enabled = True

    def __init__(self) -> None:
        self.rows: list[tuple[str, str, dict]] = []
        self.events: list[_Event] = []
        self.last_read_skipped = 0

    def append(self, session_id, event_type, payload):
        self.rows.append((session_id, event_type, dict(payload)))
        event = _Event(len(self.events) + 1, event_type, dict(payload))
        self.events.append(event)
        return event

    def exists(self, session_id):
        return True

    def read(self, session_id):
        return list(self.events)

    def read_matching(self, session_id, predicate):
        return [event for event in self.events if predicate(event)]

    def last_seq(self, session_id):
        return len(self.events)


class _HandoffModule(types.ModuleType):
    """B 侧账本模块替身：显式声明被测导入入口（仍是真实模块对象，import 机制逐字不变）."""

    record_overload_handoff: Callable[..., dict[str, Any]]


def _install_recorder(monkeypatch, recorder) -> None:
    module = _HandoffModule("llm_loop.web.overload_handoff")
    module.record_overload_handoff = recorder
    monkeypatch.setitem(sys.modules, "llm_loop.web.overload_handoff", module)


_HQ_SENTINEL = object()


def _engine(*, hq=_HQ_SENTINEL, event_store=None) -> LoopEngine:
    eng = LoopEngine.__new__(LoopEngine)
    eng.overload_handoff_queue = hq
    eng._event_store = event_store
    # V12-529-D4: 权威事实需要真实轮次预算来源（本测试显式提供，不伪造）
    eng.settings = Settings(
        llm_api_key="k",
        llm_base_url="https://fake.local/v1",
        llm_model="m",
        max_iterations=500,
        max_iterations_source="historical_default",
    )
    eng.runtime = None
    eng._runtime_params = _StubRuntimeParams.__new__(_StubRuntimeParams)
    return eng


@pytest.fixture
def generation():
    token = current_run_generation.set(_GENERATION)
    try:
        yield _GENERATION
    finally:
        current_run_generation.reset(token)


# ── 正例：真实耗尽 + 可信绑定 → 一次调用，事实如实 ──────────────────────────


def test_exhaustion_with_trusted_binding_records_once(generation, monkeypatch):
    recorder = _Recorder()
    _install_recorder(monkeypatch, recorder)
    store = _EventStore()
    eng = _engine(event_store=store)
    hq = eng.overload_handoff_queue

    receipt = eng._record_overload_exhaustion_handoff(
        session_id=_SESSION,
        exc=_exhausted_error(),
        rounds=47,
        turn_metadata={"human_turn_queue_id": _QUEUE_ID},
    )

    assert receipt is not None and receipt["recorded"] is True
    assert len(recorder.calls) == 1
    call = recorder.calls[0]
    assert call["hq"] is hq
    assert call["session_id"] == _SESSION
    assert call["queue_id"] == _QUEUE_ID
    assert call["run_generation"] == _GENERATION
    assert call["reason"] == "overload_exhausted"
    assert call["attempts"] == 2
    assert call["retry_after_s"] == 12.0
    assert call["unfinished_round"] == 47
    assert call["event_store"] is store
    # 观测事件如实落账（不改变 run 终态）
    assert [row[1] for row in store.rows] == ["overload.handoff"]
    payload = store.rows[0][2]
    assert payload["recorded"] is True
    assert payload["queue_id"] == _QUEUE_ID
    assert payload["run_generation"] == _GENERATION


# ── 负例：无绑定 / 无 hq / 非过载 / 取消 / 无代次 / 模块缺失 / 记录器异常 ────


def test_no_queue_binding_never_records(generation, monkeypatch):
    recorder = _Recorder()
    _install_recorder(monkeypatch, recorder)
    eng = _engine()
    assert (
        eng._record_overload_exhaustion_handoff(
            session_id=_SESSION, exc=_exhausted_error(), rounds=1, turn_metadata={}
        )
        is None
    )
    assert eng._record_overload_exhaustion_handoff(
        session_id=_SESSION, exc=_exhausted_error(), rounds=1, turn_metadata=None
    ) is None
    assert recorder.calls == []


def test_unbound_queue_never_records(generation, monkeypatch):
    recorder = _Recorder()
    _install_recorder(monkeypatch, recorder)
    eng = _engine(hq=None)
    assert (
        eng._record_overload_exhaustion_handoff(
            session_id=_SESSION,
            exc=_exhausted_error(),
            rounds=1,
            turn_metadata={"human_turn_queue_id": _QUEUE_ID},
        )
        is None
    )
    assert recorder.calls == []


def test_status_only_overload_is_not_inferred_by_engine(generation, monkeypatch):
    """engine 不得从 529 状态自行推断：client 耗尽事实是唯一来源。"""
    recorder = _Recorder()
    _install_recorder(monkeypatch, recorder)
    eng = _engine()
    plain = LLMHTTPError("HTTP 529", status_code=529, provider="minimax")
    assert (
        eng._record_overload_exhaustion_handoff(
            session_id=_SESSION,
            exc=plain,
            rounds=1,
            turn_metadata={"human_turn_queue_id": _QUEUE_ID},
        )
        is None
    )
    assert recorder.calls == []


def test_cancelled_abort_never_records(generation, monkeypatch):
    recorder = _Recorder()
    _install_recorder(monkeypatch, recorder)
    eng = _engine()
    exc = _exhausted_error(overload_exhausted=False, overload_abort_reason="cancelled")
    assert (
        eng._record_overload_exhaustion_handoff(
            session_id=_SESSION,
            exc=exc,
            rounds=1,
            turn_metadata={"human_turn_queue_id": _QUEUE_ID},
        )
        is None
    )
    assert recorder.calls == []


def test_missing_run_generation_never_records(monkeypatch):
    recorder = _Recorder()
    _install_recorder(monkeypatch, recorder)
    token = current_run_generation.set("")
    try:
        eng = _engine()
        assert (
            eng._record_overload_exhaustion_handoff(
                session_id=_SESSION,
                exc=_exhausted_error(),
                rounds=1,
                turn_metadata={"human_turn_queue_id": _QUEUE_ID},
            )
            is None
        )
    finally:
        current_run_generation.reset(token)
    assert recorder.calls == []


def test_missing_handoff_module_fails_closed(generation, monkeypatch):
    monkeypatch.setitem(sys.modules, "llm_loop.web.overload_handoff", None)
    eng = _engine()
    assert (
        eng._record_overload_exhaustion_handoff(
            session_id=_SESSION,
            exc=_exhausted_error(),
            rounds=1,
            turn_metadata={"human_turn_queue_id": _QUEUE_ID},
        )
        is None
    )


def test_recorder_exception_never_escapes(generation, monkeypatch):
    _install_recorder(monkeypatch, _Recorder(raises=True))
    eng = _engine()
    assert (
        eng._record_overload_exhaustion_handoff(
            session_id=_SESSION,
            exc=_exhausted_error(),
            rounds=1,
            turn_metadata={"human_turn_queue_id": _QUEUE_ID},
        )
        is None
    )


def test_zero_side_effect_rejection_receipt_is_reported_as_is(generation, monkeypatch):
    recorder = _Recorder(
        receipt={
            "recorded": False,
            "reason_code": "overload_handoff_no_queue_binding",
        }
    )
    _install_recorder(monkeypatch, recorder)
    store = _EventStore()
    eng = _engine(event_store=store)
    receipt = eng._record_overload_exhaustion_handoff(
        session_id=_SESSION,
        exc=_exhausted_error(),
        rounds=3,
        turn_metadata={"human_turn_queue_id": _QUEUE_ID},
    )
    assert receipt == {
        "recorded": False,
        "reason_code": "overload_handoff_no_queue_binding",
    }
    assert store.rows[0][2]["recorded"] is False
    assert store.rows[0][2]["reason_code"] == "overload_handoff_no_queue_binding"


# ── run 终态不变：llm_error 出口逐字保持，交接不宣称原轮已恢复 ───────────────


def test_llm_error_round_exit_records_without_changing_terminal_outcome(
    generation, monkeypatch
):
    recorder = _Recorder()
    _install_recorder(monkeypatch, recorder)
    store = _EventStore()
    eng = _engine(event_store=store)
    eng._recovery = _StubRecovery.__new__(_StubRecovery)
    eng._run_state = lambda: _RunState(current_turn_ref=0)
    fired: list[tuple] = []
    cap = SimpleNamespace(fire=lambda *args, **kwargs: fired.append(args))
    sess = SimpleNamespace(
        messages=[SimpleNamespace(metadata={"human_turn_queue_id": _QUEUE_ID})],
        model_override="minimax/MiniMax-M4",
    )

    final, resp = eng._llm_error_round_exit(
        sess, cap, _exhausted_error(), _SESSION, 5, 47, "llm_error"
    )

    assert (final, resp) == ("final:llm_error", None)
    assert fired and fired[0][1] == "llm_error"
    # V12-529-D4: 权威事实先落盘，再登记 B 侧账本
    assert [row[1] for row in store.rows] == ["overload.exhausted", "overload.handoff"]
    assert store.rows[0][2]["auto_recoverable"] is True
    assert len(recorder.calls) == 1
    assert recorder.calls[0]["unfinished_round"] == 47
    # 严格模型不被交接改写（本路径不做任何模型切换/降级）
    assert sess.model_override == "minimax/MiniMax-M4"


def test_llm_error_round_exit_without_binding_stays_unchanged(generation, monkeypatch):
    recorder = _Recorder()
    _install_recorder(monkeypatch, recorder)
    store = _EventStore()
    eng = _engine(event_store=store)
    eng._recovery = _StubRecovery.__new__(_StubRecovery)
    eng._run_state = lambda: _RunState(current_turn_ref=0)
    cap = SimpleNamespace(fire=lambda *args, **kwargs: None)
    sess = SimpleNamespace(messages=[SimpleNamespace(metadata={})], model_override=None)

    final, resp = eng._llm_error_round_exit(
        sess, cap, _exhausted_error(), _SESSION, 5, 47, "fallback_exhausted"
    )

    assert (final, resp) == ("final:fallback_exhausted", None)
    assert recorder.calls == []
    # V12-529-D4: 无可信 ingress 绑定 → 权威事实仍落盘，但不得进入自动恢复
    assert [row[1] for row in store.rows] == ["overload.exhausted"]
    assert store.rows[0][2]["auto_recoverable"] is False
    assert store.rows[0][2]["ingress"]["queue_id"] == "unknown"


# ── 装配面：engine / factory 接受可选 hq 绑定（未绑定默认 None） ─────────────


def test_engine_and_factory_accept_optional_queue_binding():
    assert "overload_handoff_queue" in inspect.signature(LoopEngine.__init__).parameters
    from llm_loop.factory import build_engine

    assert "overload_handoff_queue" in inspect.signature(build_engine).parameters
