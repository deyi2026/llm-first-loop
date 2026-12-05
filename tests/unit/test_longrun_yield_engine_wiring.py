"""L01.2/L01.3 引擎接线回归：轮边界让出、等待不误停、交接 fail-closed 与新代次接续（零网络）."""

from __future__ import annotations

from llm_loop.config import Settings
from llm_loop.core.message import ToolCall, ToolResult, ToolResultStatus
from llm_loop.core.run_context import current_run_generation
from llm_loop.llm.client import LLMResponse


class _Event:
    def __init__(self, seq, type_, payload):
        self.seq = seq
        self.type = type_
        self.payload = payload


class _Store:
    enabled = True

    def __init__(self, *, append_returns_none=False):
        self.events = []
        self.rows = []
        self._seq = 0
        self.append_returns_none = append_returns_none
        self.last_read_skipped = 0

    def append(self, session_id, event_type, payload):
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
        return list(self.events)

    def read_matching(self, session_id, predicate):
        return [e for e in self.events if predicate(e)]

    def last_seq(self, session_id):
        return self._seq

    def payloads(self, event_type):
        return [row[2] for row in self.rows if row[1] == event_type]

    def types(self):
        return [row[1] for row in self.rows]


class _RecordingTool:
    name = "progress_probe"
    description = "测试用：记录真实执行"
    parameters = {
        "type": "object",
        "properties": {"step": {"type": "integer"}},
        "required": ["step"],
    }

    def __init__(self) -> None:
        self.calls: list[dict] = []

    def execute(self, **kwargs) -> ToolResult:
        self.calls.append(dict(kwargs))
        return ToolResult(
            status=ToolResultStatus.SUCCESS,
            content=f"fact-{kwargs.get('step')}",
            tool_call_id="",
            tool_name=self.name,
        )


class _ScriptedLLM:
    """mode=progress: 每轮 step 递增（真实新证据）；mode=repeat: 每轮同一 step（重复同一调用）."""

    def __init__(self, mode: str) -> None:
        self.model = "fake"
        self.timeout_s = 120.0
        self.max_tokens = None
        self.wire_protocol = "openai"
        self.mode = mode
        self.calls = 0

    def _resp(self) -> LLMResponse:
        self.calls += 1
        step = self.calls if self.mode == "progress" else 1
        return LLMResponse(
            content="",
            tool_calls=[
                ToolCall(
                    id=f"c{self.calls}",
                    name="progress_probe",
                    arguments={"step": step},
                )
            ],
            provider="fake",
        )

    def chat(self, messages, tools, **kwargs) -> LLMResponse:
        return self._resp()

    def chat_stream(self, messages, tools, **kwargs):
        def _gen():
            yield from ()
            return self._resp()

        return _gen()

    def close(self) -> None:
        pass


def _settings(tmp_path, **overrides):
    base = {
        "llm_api_key": "k",
        "llm_base_url": "http://t",
        "llm_model": "m",
        "data_dir": str(tmp_path / "data"),
        "extract_enabled": False,
        "summary_mode": "off",
        "max_iterations": 6,
    }
    base.update(overrides)
    return Settings(**base)


def _engine(tmp_path, *, mode="progress", store=None, **settings_overrides):
    from llm_loop.core.loop.engine import LoopEngine
    from llm_loop.core.session import SessionStore
    from llm_loop.tools.registry import ToolRegistry

    tool = _RecordingTool()
    registry = ToolRegistry()
    registry.register(tool)
    llm = _ScriptedLLM(mode)
    engine = LoopEngine(
        llm_client=llm,  # type: ignore[arg-type]
        registry=registry,  # type: ignore[arg-type]
        memory=None,  # type: ignore[arg-type]
        session=SessionStore(tmp_path / "sessions"),
        settings=_settings(tmp_path, **settings_overrides),
        episode_store=None,
    )
    engine._event_store = store if store is not None else _Store()
    actions: list[tuple] = []
    original = engine._record_action

    def _rec(*args, **kwargs):
        actions.append(args)
        return original(*args, **kwargs)

    engine._record_action = _rec  # type: ignore[method-assign]
    return engine, tool, llm, actions


def test_max_iterations_writes_round_budget_handoff(tmp_path):
    store = _Store()
    engine, tool, llm, _actions = _engine(tmp_path, mode="progress", store=store)
    sid = engine.session.create()
    engine.run(sid, "任务")
    handoffs = store.payloads("run.yield_handoff")
    assert len(handoffs) == 1, store.types()
    payload = handoffs[0]
    assert payload["reason_codes"] == ["round_budget_exhausted"]
    assert payload["origin_run_generation"] not in ("", "unknown")
    assert payload["continuation"]["requires_new_generation"] is True
    assert payload["unfinished"]["pending_tool_declarations"] == 0
    assert tool.calls, "进展轮必须真实执行工具"
    assert "run.yield_continuation" not in store.types()


def test_bounded_protection_yields_before_round_budget(tmp_path):
    store = _Store()
    engine, tool, llm, _actions = _engine(
        tmp_path, mode="repeat", store=store, max_iterations=40
    )
    sid = engine.session.create()
    engine.run(sid, "任务")
    handoffs = store.payloads("run.yield_handoff")
    assert len(handoffs) == 1, store.types()
    reasons = handoffs[0]["reason_codes"]
    assert "bounded_protection" in reasons
    assert set(reasons) & {"repeated_failure", "no_new_evidence"}, reasons
    assert llm.calls < 40, f"有界保护未在轮边界让出: llm.calls={llm.calls}"
    assert len(tool.calls) < 40


def test_waiting_obligations_never_yield(tmp_path):
    store = _Store()
    engine, _tool, _llm, _actions = _engine(tmp_path, mode="repeat", store=store)
    engine.registry.async_obligations = lambda sid, **kw: [{"id": "child-1"}]  # type: ignore[method-assign]
    sid = engine.session.create()
    engine.run(sid, "任务")
    assert store.payloads("run.yield_handoff") == [], "正常等待不得被当作无进展让出"


def test_handoff_not_durable_does_not_claim_yield(tmp_path):
    store = _Store(append_returns_none=True)
    engine, _tool, _llm, actions = _engine(tmp_path, mode="repeat", store=store)
    sid = engine.session.create()
    engine.run(sid, "任务")
    assert any(
        len(a) >= 2 and a[0] == "run.yield" and a[1] == "handoff_not_durable" for a in actions
    ), actions
    assert not any(
        len(a) >= 2 and a[0] == "run.yield" and a[1] == "handoff_recorded" for a in actions
    )


def test_cancelled_run_never_writes_recoverable_handoff(tmp_path):
    import llm_loop.core.loop.engine as engine_mod

    store = _Store()
    engine, _tool, _llm, actions = _engine(tmp_path, mode="repeat", store=store)
    original = engine_mod._background_cancel_reason
    engine_mod._background_cancel_reason = lambda eng, sid: "user_cancelled"  # type: ignore[assignment]
    try:
        sid = engine.session.create()
        engine.run(sid, "任务")
    finally:
        engine_mod._background_cancel_reason = original  # type: ignore[assignment]
    # 取消的 run 在任何轮边界都不得写可接续交接（取消/撤销不复活）。
    assert store.payloads("run.yield_handoff") == []
    assert not any(
        len(a) >= 2 and a[0] == "run.yield" and a[1] == "handoff_recorded" for a in actions
    ), actions


def test_round_boundary_handoff_refused_when_cancelled(tmp_path):
    import llm_loop.core.loop.engine as engine_mod

    store = _Store()
    engine, _tool, _llm, actions = _engine(tmp_path, mode="progress", store=store)
    sid = engine.session.create()
    sess = engine.session.load(sid)
    original = engine_mod._background_cancel_reason
    engine_mod._background_cancel_reason = lambda eng, s: "user_cancelled"  # type: ignore[assignment]
    try:
        recorded = engine._record_round_boundary_handoff(sess, 3, ["bounded_protection"], {})
    finally:
        engine_mod._background_cancel_reason = original  # type: ignore[assignment]
    assert recorded is False
    assert store.payloads("run.yield_handoff") == []
    assert any(
        len(a) >= 2 and a[0] == "run.yield" and a[1] == "refused"
        and "run_cancelled" in str(a[2])
        for a in actions
    ), actions


def _issue_claim(engine, sid):
    """经 D 侧签发入口按已落盘 handoff 事实签发接续凭据（模拟服务端队列；绑定字段取自事实）."""

    from llm_loop.core.loop.engine_services import run_yield_handoff as yield_mod

    store = engine._event_store
    handoffs = [e for e in store.events if e.type == yield_mod.EVENT_TYPE]
    assert handoffs, "必须已有让出交接事实"
    receipt = yield_mod.issue_continuation_claim(
        engine,
        session_id=sid,
        handoff_seq=handoffs[-1].seq,
        issuer="human_turn_queue",
        operation_id="op-wiring",
    )
    assert receipt["issued"] is True, receipt
    return receipt["claim"]


def test_ordinary_new_message_never_consumes_handoff_and_exhausted_budget_not_refreshed(tmp_path):
    from llm_loop.core.trace_leak.ingress_token import issue_test_ingress

    store = _Store()
    engine, _tool, _llm, _actions = _engine(tmp_path, mode="progress", store=store)
    sid = engine.session.create()
    engine.run(sid, "任务", ingress=issue_test_ingress())
    handoffs = store.payloads("run.yield_handoff")
    assert len(handoffs) == 1
    origin = handoffs[0]["origin_run_generation"]

    token = current_run_generation.set(origin)
    try:
        same = engine._attach_pending_yield(sid)
    finally:
        current_run_generation.reset(token)
    assert same is not None and same["attached"] is False
    assert same["reason"] == "same_generation_refused"

    token = current_run_generation.set("gen-next-2")
    try:
        no_claim = engine._attach_pending_yield(sid)
        with_claim = engine._attach_pending_yield(sid, claim=_issue_claim(engine, sid))
    finally:
        current_run_generation.reset(token)
    # 普通新用户消息（无凭据）绝不自动消费旧 handoff。
    assert no_claim is not None and no_claim["attached"] is False
    assert no_claim["reason"] == "continuation_claim_missing"
    # 有限预算已耗尽（rounds == 上限）→ 不得靠新 run 自动刷新。
    assert with_claim is not None and with_claim["attached"] is False
    assert with_claim["reason"] == "original_round_budget_exhausted"
    assert store.types().count("run.yield_continuation") == 0


def test_continuation_with_claim_applies_deducted_budget_and_is_idempotent(tmp_path):
    from llm_loop.core.trace_leak.ingress_token import issue_test_ingress

    store = _Store()
    engine, _tool, _llm, _actions = _engine(
        tmp_path, mode="repeat", store=store, max_iterations=40
    )
    sid = engine.session.create()
    engine.run(sid, "任务", ingress=issue_test_ingress())
    handoffs = store.payloads("run.yield_handoff")
    assert len(handoffs) == 1, store.types()
    payload = handoffs[0]
    used = int(payload["rounds_completed"])
    limit = int(payload["round_budget"]["max_iterations"])
    assert used < limit, (used, limit)

    claim = _issue_claim(engine, sid)
    token = current_run_generation.set("gen-next-3")
    try:
        out = engine._attach_pending_yield(sid, claim=claim)
    finally:
        current_run_generation.reset(token)
    assert out is not None and out["attached"] is True, out
    # 原预算真实扣除已用轮次（不是新 run 的全新预算）。
    assert out["effective_round_budget"] == limit - used
    assert out["payload"]["budget_reset_allowed"] is False
    bucket = engine._run_state()
    assert bucket.continuation_round_budget_set is True
    assert bucket.continuation_round_budget == limit - used
    assert engine._runtime_max_iterations() == limit - used

    token = current_run_generation.set("gen-next-4")
    try:
        again = engine._attach_pending_yield(sid, claim=claim)
    finally:
        current_run_generation.reset(token)
    assert again is not None and again["attached"] is False
    assert again["reason"] == "already_attached"
    assert store.types().count("run.yield_continuation") == 1
