"""P0 输出预算耗尽自动接续（Owner 裁决 2026-12-05）：真实日志形态 RED/GREEN。

真实生产形态（minimax/MiniMax-M4）：finish_reason=length、completion_tokens=16000、
reasoning_tokens=16000、思考 62663 字符、零正文、零工具调用、原样重试 0 次。

口径（输出预算是单次请求保护边界，不是任务终止条件）：
- client 不原样重试已结算的 length/max_tokens 耗尽；异常必须携带已投递思考全文、
  每请求预算事实与 attempt 边界（不伪造 partial、不造 orphan tool）。
- engine 把该异常纳入**现有权威 continuation contract**（durable llm.truncation_partial
  + 同一 handoff/claim 路径），不静默换模型、不重放已执行工具、不刷新原预算。
- 连续耗尽有界：达上限后只写事实、不再写可接续交接（可见等待/属主裁决）。
- 完整源不可回读 → fail-closed，不得宣称可接续。
"""

from __future__ import annotations

import hashlib

from llm_loop.config import Settings
from llm_loop.core.loop.engine import LoopEngine
from llm_loop.core.loop.engine_services import run_yield_handoff as yield_mod
from llm_loop.core.loop.engine_services import yield_continuation_claim as claim_mod
from llm_loop.core.message import ToolCall, ToolResult, ToolResultStatus
from llm_loop.llm.client import LLMClient, LLMResponse, StreamDelta
from llm_loop.llm.errors import LLMEmptyResponseError, is_settled_output_budget_exhaustion
from llm_loop.llm.output_budget import OutputBudget
from llm_loop.memory.episode import EpisodeStore

_REASONING = "思考片段-" * 200  # 已投递思考（真实形态 62663 字符）


# ── client：真实日志形态 ─────────────────────────────────────────────────────


def _client() -> LLMClient:
    return LLMClient(api_key="k", base_url="http://t/v1", model="m")


def _drive(llm):
    deltas = []
    it = llm.chat_stream([{"role": "user", "content": "hi"}], [])
    while True:
        try:
            delta = next(it)
        except StopIteration as exc:
            return deltas, exc.value
        except Exception as exc:  # noqa: BLE001 — 测试驱动器：异常作为结果返回
            return deltas, exc
        deltas.append(delta)


def test_real_log_shape_length_exhaustion_carries_facts_without_retry(monkeypatch):
    """16K 全 reasoning、零正文零工具：一次请求、不原样重试、事实随异常保留。"""

    import llm_loop.llm.client as client_mod

    llm = _client()
    calls: list[int] = []

    def _fake_stream(messages, tools, **kwargs):
        calls.append(1)

        def _gen():
            yield StreamDelta(text="", reasoning=_REASONING)
            return LLMResponse(
                content="",
                tool_calls=[],
                provider="minimax",
                finish_reason="length",
                truncated=True,
                prompt_tokens=18490,
                completion_tokens=16000,
                reasoning_tokens=16000,
                reasoning_content=_REASONING,
                observed_model="MiniMax-M4",
            )

        return _gen()

    monkeypatch.setattr(llm, "_stream_openai", _fake_stream)
    monkeypatch.setattr(client_mod, "_EMPTY_RESPONSE_RETRY_BACKOFF_S", 0.0)
    _deltas, outcome = _drive(llm)

    assert isinstance(outcome, LLMEmptyResponseError)
    assert len(calls) == 1, "已结算 length 耗尽不得在 client 原样重试"
    assert outcome.finish_reason == "length"
    assert outcome.completion_tokens == 16000
    assert outcome.reasoning_tokens == 16000
    assert outcome.reasoning_content == _REASONING, "已投递思考必须随异常保留（完整源）"
    assert outcome.content == ""
    assert outcome.empty_retries_used == 0
    assert outcome.observed_model == "MiniMax-M4"
    assert outcome.output_budget is not None, "每请求预算事实必须随异常保留"
    assert outcome.output_budget.as_metadata()["output_budget_source"]
    assert is_settled_output_budget_exhaustion(outcome) is True


def test_length_exhaustion_without_reasoning_still_never_retries(monkeypatch):
    """零思考的已结算 length 耗尽同样不得原样重试（重试只会再烧一次预算）。"""

    import llm_loop.llm.client as client_mod

    llm = _client()
    calls: list[int] = []

    def _fake_stream(messages, tools, **kwargs):
        calls.append(1)

        def _gen():
            return LLMResponse(
                content="",
                tool_calls=[],
                provider="minimax",
                finish_reason="length",
                truncated=True,
                prompt_tokens=18490,
                completion_tokens=16000,
                reasoning_tokens=0,
            )
            yield  # pragma: no cover — 标记为生成器

        return _gen()

    monkeypatch.setattr(llm, "_stream_openai", _fake_stream)
    monkeypatch.setattr(client_mod, "_EMPTY_RESPONSE_RETRY_BACKOFF_S", 0.0)
    _deltas, outcome = _drive(llm)

    assert isinstance(outcome, LLMEmptyResponseError)
    assert len(calls) == 1, "已结算 length 耗尽不得原样重试"
    assert is_settled_output_budget_exhaustion(outcome) is True


def test_unsettled_empty_response_keeps_existing_bounded_retry(monkeypatch):
    """非 length 收口 / 用量未结算的空响应保持既有有界重试（不扩大改动面）。"""

    import llm_loop.llm.client as client_mod

    llm = _client()
    calls: list[int] = []

    def _fake_stream(messages, tools, **kwargs):
        calls.append(1)

        def _gen():
            return LLMResponse(content="", tool_calls=[])
            yield  # pragma: no cover

        return _gen()

    monkeypatch.setattr(llm, "_stream_openai", _fake_stream)
    monkeypatch.setattr(client_mod, "_EMPTY_RESPONSE_RETRY_BACKOFF_S", 0.0)
    _deltas, outcome = _drive(llm)

    assert isinstance(outcome, LLMEmptyResponseError)
    assert len(calls) == 2
    assert is_settled_output_budget_exhaustion(outcome) is False


# ── engine：纳入权威 continuation contract ───────────────────────────────────


class _Event:
    def __init__(self, seq, type_, payload):
        self.seq = seq
        self.type = type_
        self.payload = payload


class _Store:
    enabled = True

    def __init__(self):
        self.events = []
        self.rows = []
        self._seq = 0
        self.last_read_skipped = 0

    def append(self, session_id, event_type, payload):
        self.rows.append((session_id, event_type, dict(payload)))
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

    def check_rotate(self, session_id):
        return None

    def events_of(self, event_type):
        return [e for e in self.events if e.type == event_type]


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
    def __init__(self, script) -> None:
        self.model = "fake"
        self.timeout_s = 120.0
        self.max_tokens = None
        self.wire_protocol = "openai"
        # V12-D-03：承接"已结算输出预算耗尽"交接的 run 必须可证明 wire 变化（降档），
        # 否则按 fail-closed 退避（本 run 零 provider 请求）。此处给出真实档位事实。
        self.reasoning_control = "always_on_effort"
        self.reasoning_efforts = ("low", "medium", "high", "xhigh", "max")
        self.reasoning_default_effort = "max"
        self.reasoning_effort_map = None
        self._script = list(script)
        self.calls = 0

    def effective_reasoning_effort(self):
        from llm_loop.core.run_context import current_reasoning_effort

        requested = (current_reasoning_effort.get() or "").strip().lower()
        if requested and requested in self.reasoning_efforts:
            return requested
        return self.reasoning_default_effort

    def _next(self):
        self.calls += 1
        if self.calls <= len(self._script):
            item = self._script[self.calls - 1]
        else:
            item = LLMResponse(content="完成", tool_calls=[], provider="fake")
        if isinstance(item, BaseException):
            raise item
        return item

    def chat(self, messages, tools, **kwargs):
        return self._next()

    def chat_stream(self, messages, tools, **kwargs):
        def _gen():
            return self._next()
            yield  # pragma: no cover — 标记为生成器

        return _gen()

    def close(self) -> None:
        pass


def _settings(tmp_path):
    return Settings(
        llm_api_key="k",
        llm_base_url="http://t",
        llm_model="m",
        data_dir=str(tmp_path / "data"),
        extract_enabled=False,
        summary_mode="off",
        max_iterations=8,
    )


def _engine(tmp_path, script, *, episode_store=None):
    from llm_loop.core.session import SessionStore
    from llm_loop.tools.registry import ToolRegistry

    tool = _RecordingTool()
    registry = ToolRegistry()
    registry.register(tool)
    llm = _ScriptedLLM(script)
    engine = LoopEngine(
        llm_client=llm,  # type: ignore[arg-type]
        registry=registry,  # type: ignore[arg-type]
        memory=None,  # type: ignore[arg-type]
        session=SessionStore(tmp_path / "sessions"),
        settings=_settings(tmp_path),
        episode_store=episode_store,
    )
    store = _Store()
    engine._event_store = store
    actions: list[tuple] = []
    original = engine._record_action

    def _rec(*args, **kwargs):
        actions.append(args)
        return original(*args, **kwargs)

    engine._record_action = _rec  # type: ignore[method-assign]
    return engine, tool, llm, store, actions


def _complete_declaration(call_id="c1", step=1):
    return LLMResponse(
        content="",
        tool_calls=[ToolCall(id=call_id, name="progress_probe", arguments={"step": step})],
        provider="fake",
    )


def _exhausted():
    return LLMEmptyResponseError(
        "模型返回空响应（无内容且无工具调用，provider=minimax，model=MiniMax-M4）",
        provider="minimax",
        finish_reason="length",
        prompt_tokens=18490,
        completion_tokens=16000,
        reasoning_tokens=16000,
        provider_truncated=True,
        reasoning_content=_REASONING,
        observed_model="MiniMax-M4",
        output_budget=OutputBudget(value=16000, source="provider", explicit=True),
    )


def _no_fallback(engine):
    attempts: list[int] = []

    def _chain(*args, **kwargs):
        attempts.append(1)
        return None, [], None

    engine._try_fallback_chain = _chain  # type: ignore[method-assign]
    return attempts


def test_settled_exhaustion_after_completed_tool_writes_fact_and_handoff(tmp_path):
    """先前已完成工具 + 本轮 16K 全 reasoning 耗尽：事实 + 交接，不重放、不换模型。"""

    from llm_loop.core.trace_leak.ingress_token import issue_ingress

    store_ep = EpisodeStore(tmp_path / "episodes")
    engine, tool, llm, store, _actions = _engine(
        tmp_path, [_complete_declaration(), _exhausted()], episode_store=store_ep
    )
    fallback_attempts = _no_fallback(engine)
    sid = engine.session.create()
    token = issue_ingress("web")
    result = engine.run(sid, "任务", ingress=token)

    assert fallback_attempts == [], "输出预算耗尽不得静默换模型（含默认装配）"
    assert llm.calls == 2, "不得原样重试、不得追加轮次"
    assert len(tool.calls) == 1 and tool.calls[0]["step"] == 1, "先前已完成的工具不得重放"

    facts = store.events_of("llm.truncation_partial")
    assert len(facts) == 1, [e.type for e in store.events]
    fact = facts[0].payload
    assert fact["scope"] == "output_budget_exhausted"
    assert fact["declared_count"] == 0
    assert fact["declared_tool_names"] == []
    assert fact["executed"] is False
    assert fact["readback_verified"] is True
    assert fact["artifact_ref"].startswith("truncation:")
    assert fact["partial_sha256"] == hashlib.sha256(
        _REASONING.encode("utf-8", "replace")
    ).hexdigest()
    payload = store_ep._load_truncated_artifact(sid, fact["artifact_ref"])
    assert payload["text_full"] == ""
    assert payload["reasoning_full"] == _REASONING

    handoffs = store.events_of(yield_mod.EVENT_TYPE)
    assert len(handoffs) == 1
    assert "truncation_settled" in handoffs[0].payload["reason_codes"]

    sess = engine.session.load(sid)
    declared = sum(
        len(getattr(m, "tool_calls", None) or [])
        for m in sess.messages
        if getattr(m, "role", "") == "assistant"
    )
    receipts = sum(1 for m in sess.messages if getattr(m, "role", "") == "tool")
    assert declared == receipts, "零工具声明不得造 orphan tool"

    text = result.final_answer or ""
    assert "length" in text and "16000" in text
    assert "接续" in text
    assert "未宣称完成" in text or "不宣称完成" in text


def test_exhaustion_continuation_completes_without_replaying_tool(tmp_path):
    """恢复成功：受管签发凭据 → 新 generation 接续并完成；同一 handoff 不得二次领取。"""

    from llm_loop.core.trace_leak.ingress_token import issue_ingress

    store_ep = EpisodeStore(tmp_path / "episodes")
    engine, tool, llm, store, _actions = _engine(
        tmp_path,
        [
            _complete_declaration(),
            _exhausted(),
            LLMResponse(content="接续后补全的完整回答", tool_calls=[], provider="fake"),
        ],
        episode_store=store_ep,
    )
    sid = engine.session.create()
    token = issue_ingress("web")
    engine.run(sid, "任务", ingress=token)

    handoffs = store.events_of(yield_mod.EVENT_TYPE)
    assert len(handoffs) == 1
    issued = yield_mod.issue_continuation_claim(
        engine,
        session_id=sid,
        handoff_seq=handoffs[0].seq,
        issuer="human_turn_queue",
        operation_id="op-1",
    )
    assert issued["issued"] is True, issued

    result = engine.run(
        sid,
        "继续未完成的部分",
        ingress=token,
        user_metadata={
            claim_mod.CLAIM_META_KEY: issued["claim"],
            "human_turn_queue_id": "op-1",
        },
    )
    assert "接续后补全的完整回答" in (result.final_answer or ""), result.final_answer

    continuations = store.events_of(yield_mod.CONTINUATION_EVENT)
    assert len(continuations) == 1
    payload = continuations[0].payload
    assert payload["truncation"]["fresh_readback"] == "verified"
    assert payload["budget_reset_allowed"] is False
    assert len(tool.calls) == 1, "已结算工具不得重放"

    again = yield_mod.issue_continuation_claim(
        engine,
        session_id=sid,
        handoff_seq=handoffs[0].seq,
        issuer="human_turn_queue",
        operation_id="op-2",
    )
    assert again["issued"] is False
    assert again["reason"] == "handoff_already_attached", "同一 handoff 不得二次领取"


def test_repeated_exhaustion_is_bounded_and_stops_writing_handoff(tmp_path):
    """连续耗尽有界：第三次只写事实、不再写可接续交接（不得无界占资源）。"""

    from llm_loop.core.trace_leak.ingress_token import issue_ingress

    store_ep = EpisodeStore(tmp_path / "episodes")
    engine, _tool, _llm, store, _actions = _engine(
        tmp_path, [_exhausted(), _exhausted(), _exhausted()], episode_store=store_ep
    )
    sid = engine.session.create()
    token = issue_ingress("web")

    engine.run(sid, "任务", ingress=token)
    handoffs = store.events_of(yield_mod.EVENT_TYPE)
    assert len(handoffs) == 1
    first = yield_mod.issue_continuation_claim(
        engine,
        session_id=sid,
        handoff_seq=handoffs[0].seq,
        issuer="human_turn_queue",
        operation_id="op-1",
    )
    assert first["issued"] is True, first

    engine.run(
        sid,
        "继续",
        ingress=token,
        user_metadata={
            claim_mod.CLAIM_META_KEY: first["claim"],
            "human_turn_queue_id": "op-1",
        },
    )
    handoffs = store.events_of(yield_mod.EVENT_TYPE)
    assert len(handoffs) == 2
    second = yield_mod.issue_continuation_claim(
        engine,
        session_id=sid,
        handoff_seq=handoffs[-1].seq,
        issuer="human_turn_queue",
        operation_id="op-2",
    )
    assert second["issued"] is True, second

    third = engine.run(
        sid,
        "继续",
        ingress=token,
        user_metadata={
            claim_mod.CLAIM_META_KEY: second["claim"],
            "human_turn_queue_id": "op-2",
        },
    )
    assert len(store.events_of("llm.truncation_partial")) == 3
    assert len(store.events_of(yield_mod.EVENT_TYPE)) == 2, "连续耗尽必须有界"
    text = third.final_answer or ""
    assert "上限" in text or "有界" in text


def test_exhaustion_without_source_store_writes_fact_but_no_handoff(tmp_path):
    """完整源不可回读 → fail-closed：只写事实，不得宣称可接续。"""

    from llm_loop.core.trace_leak.ingress_token import issue_ingress

    engine, _tool, llm, store, _actions = _engine(tmp_path, [_exhausted()])
    sid = engine.session.create()
    token = issue_ingress("web")
    engine.run(sid, "任务", ingress=token)

    facts = store.events_of("llm.truncation_partial")
    assert len(facts) == 1
    assert facts[0].payload["source_store"] == "unavailable"
    assert store.events_of(yield_mod.EVENT_TYPE) == []
    assert llm.calls == 1


# ── 子代理：真实缺口（预算来源 + 零工具副作用事实） ──────────────────────────


def test_subagent_exhaustion_reports_budget_source_and_zero_tool_side_effects(build_test_engine):
    from llm_loop.subagent.runner import SubAgentRunner

    engine, fake = build_test_engine([])
    runner = SubAgentRunner(
        llm=fake, registry=engine.registry, session_store=engine.session, max_iterations=6
    )

    def _length(_calls):
        raise LLMEmptyResponseError(
            "model used entire output budget without final text",
            provider="minimax",
            finish_reason="length",
            prompt_tokens=18490,
            completion_tokens=16000,
            reasoning_tokens=16000,
            provider_truncated=True,
            reasoning_content=_REASONING,
            output_budget=OutputBudget(value=16000, source="provider", explicit=True),
        )

    fake._responses = [_length]
    result = runner.run(task="Reproduce output budget exhaustion", depth=0)

    assert result.outcome == "failed"
    assert len(fake.calls) == 1, "identical request must never be re-sent"
    assert result.tokens_out == 16000
    assert "length" in result.final_answer
    assert "16000" in result.final_answer
    assert "provider" in result.final_answer, "必须如实给出预算来源"
    assert "零工具声明" in result.final_answer
