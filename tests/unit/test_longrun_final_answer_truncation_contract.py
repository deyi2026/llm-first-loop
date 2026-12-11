"""V12-D9：最终答案截断的权威可接续事实 + 截断事实的 generation/序号绑定（v1.2 §11.2 L02.2）.

覆盖 D8 §6 遗留的两个真实 P0 缺口（只补缺口，不重复既有有效测试）：
1. 最终答案以 length/max_tokens 结算时，``run_finalizer`` 只存 message metadata，
   **无 durable ``llm.truncation_partial``、无精确回读** → 无权威可接续事实（B 只能 HOLD）。
2. ``llm.truncation_partial`` **无 run_generation** → 记录侧取"会话最新一条"，
   存在跨代串扰风险；旧格式事实（无 generation）不得被误接续。

口径（全部 fail-closed）：
- 完整源保全 + 精确 sha256/字节回读；原 generation/round/operation 绑定；
  未知/不完整工具、已取消、跨代事实一律 HOLD。
- 不执行截断 JSON、不重放已结算副作用、不以新 run 刷新预算。
- 一个 run 终态只写**一条**可接续 ``run.yield_handoff``。
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

from llm_loop.config import Settings
from llm_loop.core.loop.engine import LoopEngine
from llm_loop.core.loop.engine_services import run_yield_handoff as yield_mod
from llm_loop.core.loop.engine_services import yield_continuation_claim as claim_mod
from llm_loop.core.loop.engine_services.run_finalizer import RunFinalizer
from llm_loop.core.message import ToolCall, ToolResult, ToolResultStatus
from llm_loop.core.run_context import current_run_generation
from llm_loop.llm.client import LLMResponse
from llm_loop.memory.episode import EpisodeStore

_GENERATION = "gen-origin"
_NEW_GENERATION = "gen-next"
_ISSUER = "human_turn_queue"
_OPERATION = "op-1"
_SESSION = "s1"
_TEXT = "最终回答：前半句被 length 截断"
_REASONING = "推理尾段"
_PARTIAL_SHA = hashlib.sha256((_TEXT + _REASONING).encode("utf-8", "replace")).hexdigest()


# ── 集成桩（真实 LoopEngine + 脚本化 LLM + 真实 EpisodeStore；零网络） ──────────


class _Event:
    def __init__(self, seq, type_, payload):
        self.seq = seq
        self.type = type_
        self.payload = payload


class _Store:
    enabled = True

    def __init__(self):
        self.events: list[_Event] = []
        self._seq = 0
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

    def last_seq(self, session_id):
        return self._seq

    def check_rotate(self, session_id):
        return None

    def events_of(self, event_type):
        return [e for e in self.events if e.type == event_type]

    def payloads(self, event_type):
        return [e.payload for e in self.events_of(event_type)]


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
    def __init__(self, responses) -> None:
        self.model = "fake"
        self.timeout_s = 120.0
        self.max_tokens = None
        self.wire_protocol = "openai"
        self._responses = list(responses)
        self.calls = 0

    def _next(self) -> LLMResponse:
        self.calls += 1
        if self.calls <= len(self._responses):
            return self._responses[self.calls - 1]
        return LLMResponse(content="完成", tool_calls=[], provider="fake")

    def chat(self, messages, tools, **kwargs) -> LLMResponse:
        return self._next()

    def chat_stream(self, messages, tools, **kwargs):
        def _gen():
            yield from ()
            return self._next()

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


def _engine(tmp_path, responses, *, episode_store=None):
    from llm_loop.core.session import SessionStore
    from llm_loop.tools.registry import ToolRegistry

    tool = _RecordingTool()
    registry = ToolRegistry()
    registry.register(tool)
    llm = _ScriptedLLM(responses)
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


def _final_truncated():
    return LLMResponse(
        content=_TEXT,
        tool_calls=[],
        provider="fake",
        truncated=True,
        finish_reason="length",
        reasoning_content=_REASONING,
        observed_model="fake-model",
    )


def _midrun_truncated(call_id="c1"):
    return LLMResponse(
        content="轮中部分文本",
        tool_calls=[
            ToolCall(id=call_id, name="progress_probe", arguments={"_raw_arguments": '{"step": 1'})
        ],
        provider="fake",
        truncated=True,
        finish_reason="length",
        reasoning_content="轮中推理",
        observed_model="fake-model",
    )


def _complete_declaration(call_id="c2", step=2):
    return LLMResponse(
        content="",
        tool_calls=[ToolCall(id=call_id, name="progress_probe", arguments={"step": step})],
        provider="fake",
    )


# ── 1. 最终答案截断：权威 durable 事实 + 唯一交接 ────────────────────────────


def test_final_answer_truncation_writes_authoritative_fact_and_single_handoff(tmp_path):
    store_ep = EpisodeStore(tmp_path / "episodes")
    engine, tool, _llm, store, _actions = _engine(
        tmp_path, [_final_truncated()], episode_store=store_ep
    )
    sid = engine.session.create()
    engine.run(sid, "任务")

    facts = store.events_of("llm.truncation_partial")
    assert len(facts) == 1, [e.type for e in store.events]
    fact = facts[0].payload
    assert fact["scope"] == "final_answer"
    assert fact["finish_reason"] == "length"
    assert fact["executed"] is False
    assert fact["declared_count"] == 0
    assert fact["declared_tool_names"] == []
    assert fact["source_store"] == "configured"
    assert fact["source_saved"] is True
    assert fact["readback_verified"] is True
    assert fact["readback_status"] == "verified"
    assert fact["artifact_ref"].startswith("truncation:")
    assert fact["run_generation"] not in ("", "unknown")
    assert isinstance(fact["operation_id"], str)
    assert fact["round"] >= 1
    assert fact["settlement"] == "provider_settled_length_final_answer"

    # 完整源可精确回读（sha256 + 字节一致）
    payload = store_ep._load_truncated_artifact(sid, fact["artifact_ref"])
    assert payload is not None
    assert payload["text_full"] == _TEXT
    assert payload["reasoning_full"] == _REASONING
    assert payload["partial_sha256"] == fact["partial_sha256"]

    # 唯一可接续交接事实，绑定原 generation 与事实序号
    handoffs = store.events_of(yield_mod.EVENT_TYPE)
    assert len(handoffs) == 1
    handoff = handoffs[0].payload
    assert handoff["reason_codes"] == [yield_mod.REASON_TRUNCATION_SETTLED]
    assert handoff["truncation"]["status"] == "known"
    assert handoff["truncation"]["run_generation"] == fact["run_generation"]
    assert handoff["truncation"]["fact_seq"] == facts[0].seq
    assert handoff["truncation"]["partial_sha256"] == fact["partial_sha256"]
    assert handoff["origin_run_generation"] == fact["run_generation"]
    assert handoff["unfinished"]["pending_tool_declarations"] == 0
    assert handoff["unfinished"]["truncated_remainder"] is True
    assert handoff["continuation"]["requires_continuation_claim"] is True
    assert tool.calls == [], "截断声明不得派发"


def test_final_answer_truncation_readback_mismatch_holds_without_handoff(tmp_path):
    store_ep = EpisodeStore(tmp_path / "episodes")
    engine, tool, llm, store, actions = _engine(
        tmp_path, [_final_truncated()], episode_store=store_ep
    )

    def _tampered(session_id, artifact_ref):
        return {
            "schema": "x",
            "session_id": session_id,
            "artifact_ref": artifact_ref,
            "text_full": "被篡改的文本",
            "reasoning_full": "",
            "partial_sha256": "deadbeef",
        }

    store_ep._load_truncated_artifact = _tampered  # type: ignore[method-assign]
    sid = engine.session.create()
    engine.run(sid, "任务")

    facts = store.payloads("llm.truncation_partial")
    assert len(facts) == 1
    assert facts[0]["readback_verified"] is False
    assert facts[0]["readback_status"] == "mismatch"
    assert store.events_of(yield_mod.EVENT_TYPE) == [], "回读不一致不得写可接续交接"
    assert tool.calls == []
    assert llm.calls == 1, "完整源不可精确回读时不得继续派发新的 provider 请求"
    assert any(len(a) >= 2 and a[1] == "truncation_source_not_durable" for a in actions), actions


def test_final_answer_truncation_never_replays_settled_tools(tmp_path):
    store_ep = EpisodeStore(tmp_path / "episodes")
    engine, tool, _llm, store, _actions = _engine(
        tmp_path,
        [_complete_declaration(), _final_truncated()],
        episode_store=store_ep,
    )
    sid = engine.session.create()
    engine.run(sid, "任务")

    assert len(tool.calls) == 1, tool.calls
    assert tool.calls[0]["step"] == 2
    facts = store.payloads("llm.truncation_partial")
    assert len(facts) == 1
    assert facts[0]["declared_count"] == 0
    assert facts[0]["executed"] is False
    # 已结算副作用不重放：截断后无新的工具执行事件
    exec_events = [e for e in store.events if str(e.type).startswith("tool.execution.")]
    assert exec_events, "前一轮真实执行应留下 durable 结算事实"
    truncation_seq = store.events_of("llm.truncation_partial")[0].seq
    assert all(e.seq < truncation_seq for e in exec_events), [e.type for e in exec_events]


def test_midrun_and_final_truncation_share_generation_and_single_handoff(tmp_path):
    store_ep = EpisodeStore(tmp_path / "episodes")
    engine, tool, _llm, store, _actions = _engine(
        tmp_path,
        [_midrun_truncated(), _final_truncated()],
        episode_store=store_ep,
    )
    sid = engine.session.create()
    engine.run(sid, "任务")

    facts = store.events_of("llm.truncation_partial")
    assert len(facts) == 2
    scopes = {f.payload["scope"] for f in facts}
    assert scopes == {"tool_declarations", "final_answer"}
    generations = {f.payload["run_generation"] for f in facts}
    assert len(generations) == 1 and "unknown" not in generations
    assert tool.calls == [], "轮中截断声明不得派发"

    handoffs = store.events_of(yield_mod.EVENT_TYPE)
    assert len(handoffs) == 1, "一个 run 终态只允许一条可接续交接事实"
    final_fact = max(facts, key=lambda e: e.seq)
    assert handoffs[0].payload["truncation"]["fact_seq"] == final_fact.seq
    assert handoffs[0].payload["truncation"]["run_generation"] == final_fact.payload["run_generation"]


def test_midrun_truncation_fact_binds_generation_and_operation(tmp_path):
    store_ep = EpisodeStore(tmp_path / "episodes")
    engine, _tool, _llm, store, _actions = _engine(
        tmp_path, [_midrun_truncated(), _complete_declaration()], episode_store=store_ep
    )
    sid = engine.session.create()
    engine.run(sid, "任务")

    facts = store.payloads("llm.truncation_partial")
    assert len(facts) == 1
    assert facts[0]["scope"] == "tool_declarations"
    assert facts[0]["run_generation"] not in ("", "unknown")
    assert isinstance(facts[0]["operation_id"], str)


def test_final_answer_truncation_continuation_completes_original_task(tmp_path):
    """真实两段 run：截断终答 → 受管签发凭据 → 新 generation 接续并**完成原任务**.

    不以"attach 成功"冒充完成：第二段 run 必须真实产出最终回答；且不重放已结算副作用、
    不刷新原预算、不执行截断 JSON、不靠固定继续提示（接续输入由 attach 事实决定）。
    """
    from llm_loop.core.trace_leak.ingress_token import issue_ingress

    store_ep = EpisodeStore(tmp_path / "episodes")
    engine, tool, llm, store, _actions = _engine(
        tmp_path,
        [
            _complete_declaration(),
            _final_truncated(),
            LLMResponse(content="接续后补全的完整回答", tool_calls=[], provider="fake"),
        ],
        episode_store=store_ep,
    )
    sid = engine.session.create()
    token = issue_ingress("web")
    engine.run(sid, "任务", ingress=token)

    handoffs = store.events_of(yield_mod.EVENT_TYPE)
    assert len(handoffs) == 1
    handoff_seq = handoffs[0].seq
    origin_generation = handoffs[0].payload["origin_run_generation"]
    assert origin_generation not in ("", "unknown")

    issued = yield_mod.issue_continuation_claim(
        engine,
        session_id=sid,
        handoff_seq=handoff_seq,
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
    assert payload["origin_run_generation"] == origin_generation
    assert payload["new_run_generation"] != origin_generation
    assert payload["truncation"]["run_generation"] == origin_generation
    assert payload["truncation"]["fresh_readback"] == "verified"
    assert payload["budget_reset_allowed"] is False
    assert payload["resumes_unfinished_only"] is True
    # 原预算扣除已用轮次，不因新 run 刷新
    assert payload["effective_round_budget"] is not None
    assert int(payload["effective_round_budget"]) < 8, payload["effective_round_budget"]
    # 已执行工具不重做；截断 JSON 不执行
    assert len(tool.calls) == 1, tool.calls
    assert llm.calls == 3


# ── 2. generation / 事实序号绑定（旧格式不得误接续） ─────────────────────────


class _Bucket:
    def __init__(self, **over):
        self.run_ingress_facts = {"channel": "web", "entry": "web", "delegated": False}
        self.continuation_round_budget_set = False
        self.continuation_round_budget = None
        self.yield_continuation = None
        self.yield_handoff_recorded = False
        self.final_answer_truncation_capture = None
        for key, value in over.items():
            setattr(self, key, value)


def _blocked_receipt(name="read_file"):
    return SimpleNamespace(
        role="tool",
        tool_call_id="pair-1",
        tool_name=name,
        metadata={
            "protocol_repair": {"reason_code": "provider_output_truncated", "executed": False}
        },
    )


def _episode_store(*, payload=None, error=None):
    def _load(session_id, artifact_ref):
        if error is not None:
            raise error
        return payload

    return SimpleNamespace(_load_truncated_artifact=_load)


class _StubEngine(LoopEngine):
    """被测截断接续路径的桩宿主：显式声明生产侧真实读写的属性（零网络）.

    桩宿主未经生产 ``__init__``（``__new__`` 直出），其属性按**真实运行期类型**声明；
    保留 ``LoopEngine`` 基类是因为本文件存在 ``LoopEngine._record_truncation_yield_handoff``
    未绑定方法调用（``self`` 形参须为 ``LoopEngine``），继承后运行期属性集与原桩完全一致。
    """

    _event_store: _Store
    _run_state: Callable[[], _Bucket]
    _event_append: Callable[[str, str, dict[str, Any]], _Event]
    _runtime_max_iterations: Callable[[], int]
    _record_action: Callable[..., None]
    registry: SimpleNamespace
    settings: SimpleNamespace
    runner: SimpleNamespace
    runtime: None
    corrections: None
    episode_store: SimpleNamespace | None
    session: SimpleNamespace | None


def _fake_engine(*, store: _Store, bucket: _Bucket | None = None, obligations=(),
                 cancel_reason="", current_limit: int = 500,
                 episode_store: SimpleNamespace | None = None,
                 session_messages=None, session_error=None) -> _StubEngine:
    eng = _StubEngine.__new__(_StubEngine)
    eng._event_store = store
    stable = bucket if bucket is not None else _Bucket()
    eng._run_state = lambda: stable
    eng._event_append = lambda session_id, event_type, payload: store.append(
        session_id, event_type, payload
    )
    eng.registry = SimpleNamespace(async_obligations=lambda sid, **kw: list(obligations))
    eng.settings = SimpleNamespace(max_iterations=500, max_iterations_source="explicit_env")
    eng.runtime = None
    eng._runtime_max_iterations = lambda: current_limit
    eng.corrections = None
    eng.runner = SimpleNamespace(
        enabled=True,
        is_cancelled=lambda sid: bool(cancel_reason),
        cancel_reason=lambda sid: cancel_reason,
    )
    eng._record_action = lambda *a, **k: None
    # V12-C61 默认模型 fail-open 修复后，attach 的模型策略门要求 engine 提供
    # 默认模型解析；fixture 的 handoff model_policy 允许集为 {"m"}（与
    # test_longrun_round_progress_yield 同款 stub）。
    eng._default_model_label = lambda: "m"
    eng._planned_model_label = lambda *a, **k: "m"
    eng.episode_store = episode_store
    if session_error is not None:
        eng.session = SimpleNamespace(load=lambda sid: (_ for _ in ()).throw(session_error))
    elif session_messages is not None:
        eng.session = SimpleNamespace(
            load=lambda sid: SimpleNamespace(messages=list(session_messages))
        )
    else:
        eng.session = None
    return eng


def _truncation_event(seq=3, **over):
    payload = {
        "session_id": _SESSION,
        "round": 3,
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


def _truncation_handoff(**over):
    facts = {
        "status": "known",
        "fact_seq": 3,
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


def _issue(eng, handoff_seq=5):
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


def test_truncation_facts_ignore_other_generation_facts():
    store = _Store()
    store.append(_SESSION, "llm.truncation_partial", _truncation_event().payload)
    eng = _fake_engine(store=store, episode_store=_episode_store(payload=_artifact_payload()))
    facts = yield_mod.truncation_continuation_facts(
        eng, _SESSION, blocked_receipts_durable=True, generation=_NEW_GENERATION
    )
    assert facts["status"] == "absent"
    assert facts["reason"] == "no_truncation_fact_for_generation"


def test_truncation_facts_bind_matching_generation():
    store = _Store()
    event = store.append(_SESSION, "llm.truncation_partial", _truncation_event().payload)
    eng = _fake_engine(store=store, episode_store=_episode_store(payload=_artifact_payload()))
    facts = yield_mod.truncation_continuation_facts(
        eng, _SESSION, blocked_receipts_durable=True, generation=_GENERATION
    )
    assert facts["status"] == "known"
    assert facts["run_generation"] == _GENERATION
    assert facts["fact_seq"] == event.seq


def test_old_format_truncation_fact_is_never_authoritative():
    store = _Store()
    payload = _truncation_event().payload
    payload.pop("run_generation")
    store.append(_SESSION, "llm.truncation_partial", payload)
    eng = _fake_engine(store=store, episode_store=_episode_store(payload=_artifact_payload()))
    facts = yield_mod.truncation_continuation_facts(
        eng, _SESSION, blocked_receipts_durable=True, generation=_GENERATION
    )
    assert facts["status"] == "unknown"
    assert facts["reason"] == "truncation_fact_generation_unknown"
    receipt = yield_mod.record_yield_handoff(
        eng,
        session_id=_SESSION,
        rounds=120,
        reason_codes=[yield_mod.REASON_TRUNCATION_SETTLED],
        sess=SimpleNamespace(model_override=None),
        truncation_facts=facts,
    )
    assert receipt["persisted"] is False
    assert receipt["refused"] == "truncation_facts_not_authoritative"


def test_record_handoff_refuses_truncation_generation_mismatch():
    store = _Store()
    store.append(_SESSION, "llm.truncation_partial", _truncation_event().payload)
    eng = _fake_engine(store=store)
    facts = yield_mod.truncation_continuation_facts(
        eng, _SESSION, blocked_receipts_durable=True, generation=_GENERATION
    )
    facts["run_generation"] = "gen-other"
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
    assert receipt["persisted"] is False
    assert receipt["refused"] == "truncation_facts_not_authoritative"


def test_attach_binds_generation_and_fact_seq():
    store = _Store()
    store.append(_SESSION, "llm.truncation_partial", _truncation_event().payload)
    store.append(
        _SESSION, yield_mod.EVENT_TYPE, _truncation_handoff(truncation={"fact_seq": 1}).payload
    )
    eng = _fake_engine(
        store=store,
        episode_store=_episode_store(payload=_artifact_payload()),
        session_messages=[_blocked_receipt()],
    )
    issued = _issue(eng, handoff_seq=2)
    assert issued["issued"] is True
    out = _attach(eng, issued["claim"])
    assert out["attached"] is True, out
    truncation = out["payload"]["truncation"]
    assert truncation["run_generation"] == _GENERATION
    assert truncation["fact_seq"] == 1
    assert truncation["fresh_readback"] == "verified"
    assert out["payload"]["budget_reset_allowed"] is False
    assert out["payload"]["resumes_unfinished_only"] is True


def test_attach_refuses_when_handoff_truncation_generation_mismatch():
    store = _Store()
    store.append(_SESSION, "llm.truncation_partial", _truncation_event().payload)
    store.append(
        _SESSION,
        yield_mod.EVENT_TYPE,
        _truncation_handoff(truncation={"run_generation": "gen-other"}).payload,
    )
    eng = _fake_engine(
        store=store,
        episode_store=_episode_store(payload=_artifact_payload()),
        session_messages=[_blocked_receipt()],
    )
    issued = _issue(eng, handoff_seq=2)
    out = _attach(eng, issued["claim"])
    assert out["attached"] is False
    assert out["reason"] == "continuation_truncation_generation_mismatch"


def test_attach_refuses_when_live_truncation_fact_changed():
    store = _Store()
    store.append(_SESSION, "llm.truncation_partial", _truncation_event().payload)  # seq 1
    store.append(
        _SESSION, yield_mod.EVENT_TYPE, _truncation_handoff(truncation={"fact_seq": 1}).payload
    )  # seq 2
    # 交接之后同 generation 又出现一条新的截断事实（事实序号变化）
    store.append(_SESSION, "llm.truncation_partial", _truncation_event().payload)  # seq 3
    eng = _fake_engine(
        store=store,
        episode_store=_episode_store(payload=_artifact_payload()),
        session_messages=[_blocked_receipt()],
    )
    issued = _issue(eng, handoff_seq=2)
    out = _attach(eng, issued["claim"])
    assert out["attached"] is False
    assert out["reason"] == "continuation_truncation_fact_changed"


def test_attach_refuses_when_live_truncation_fact_absent_for_generation():
    store = _Store()
    store.append(_SESSION, yield_mod.EVENT_TYPE, _truncation_handoff().payload)
    eng = _fake_engine(
        store=store,
        episode_store=_episode_store(payload=_artifact_payload()),
        session_messages=[_blocked_receipt()],
    )
    issued = _issue(eng, handoff_seq=1)
    out = _attach(eng, issued["claim"])
    assert out["attached"] is False
    assert out["reason"] == "continuation_truncation_fact_unavailable"


def test_engine_refuses_truncation_handoff_when_cancelled():
    store = _Store()
    store.append(_SESSION, "llm.truncation_partial", _truncation_event().payload)
    eng = _fake_engine(store=store, cancel_reason="user_cancelled")
    eng._truncation_receipt_undurable = False
    token = current_run_generation.set(_GENERATION)
    try:
        recorded = LoopEngine._record_truncation_yield_handoff(
            eng, SimpleNamespace(session_id=_SESSION, model_override=None), 120
        )
    finally:
        current_run_generation.reset(token)
    assert recorded is False
    assert store.events_of(yield_mod.EVENT_TYPE) == []


# ── 3. 最终答案截断事实采集的 fail-closed 边界（单元） ────────────────────────


class _CaptureHost:
    def __init__(self, *, artifact_ref="truncation:abc", payload=None, event_ok=True,
                 wal_active=True, bucket=None):
        self._bucket = bucket if bucket is not None else _Bucket()
        self._artifact_ref = artifact_ref
        self._payload = payload
        self._event_ok = event_ok
        self._event_store = SimpleNamespace(enabled=wal_active)
        self.episode_store = SimpleNamespace(
            capture_truncated_artifact=lambda *a, **k: artifact_ref,
            _load_truncated_artifact=lambda sid, ref: payload,
        )
        self.events: list[tuple] = []
        self.actions: list[tuple] = []
        self._truncation_receipt_undurable = False

    def _run_state(self):
        return self._bucket

    def _capture_truncation_artifact(self, session_id, **kwargs):
        self.captured = kwargs
        return self._artifact_ref

    def _event_append(self, session_id, event_type, payload):
        self.events.append((session_id, event_type, dict(payload)))
        if not self._event_ok:
            return None
        return _Event(len(self.events), event_type, dict(payload))

    def _record_action(self, *args, **kwargs):
        self.actions.append(args)

    def _current_turn_metadata(self, sess):
        return {}


def _capture(host, resp=None, final_answer=_TEXT, rounds=3):
    finalizer = RunFinalizer(host)  # type: ignore[arg-type]
    return finalizer.capture_final_answer_truncation(
        sess=SimpleNamespace(session_id=_SESSION, messages=[]),
        session_id=_SESSION,
        resp=resp if resp is not None else _final_truncated(),
        rounds=rounds,
        model_used="fake-model",
        final_answer=final_answer,
    )


def test_capture_holds_when_generation_unknown():
    host = _CaptureHost(payload=_artifact_payload())
    record = _capture(host)
    assert record["status"] == "unknown"
    assert record["reason"] == "run_generation_unknown"
    assert host.events == [], "无 generation 绑定不得写 durable 截断事实"


def test_capture_holds_when_tool_declarations_present():
    host = _CaptureHost(payload=_artifact_payload())
    token = current_run_generation.set(_GENERATION)
    try:
        record = _capture(host, resp=_midrun_truncated())
    finally:
        current_run_generation.reset(token)
    assert record["status"] == "unknown"
    assert record["reason"] == "tool_declarations_present"
    assert host.events == [], "轮中截断由 tool_cycle 拥有；不得写最终答案事实"


def test_capture_holds_when_final_answer_is_not_model_content():
    host = _CaptureHost(payload=_artifact_payload())
    token = current_run_generation.set(_GENERATION)
    try:
        record = _capture(host, final_answer="[程序反馈] 非模型正文")
    finally:
        current_run_generation.reset(token)
    assert record["status"] == "unknown"
    assert record["reason"] == "final_answer_not_model_content"
    assert host.events == []


def test_capture_records_authoritative_fact_with_generation_binding():
    host = _CaptureHost(payload=_artifact_payload())
    token = current_run_generation.set(_GENERATION)
    try:
        record = _capture(host)
    finally:
        current_run_generation.reset(token)
    assert record["status"] == "known"
    assert record["run_generation"] == _GENERATION
    assert record["readback_verified"] is True
    assert record["artifact_ref"] == "truncation:abc"
    assert record["declared_count"] == 0
    assert record["executed"] is False
    assert host.events and host.events[0][1] == "llm.truncation_partial"
    payload = host.events[0][2]
    assert payload["scope"] == "final_answer"
    assert payload["run_generation"] == _GENERATION
    assert payload["settlement"] == "provider_settled_length_final_answer"
    assert host._bucket.final_answer_truncation_capture == record


def test_capture_marks_undurable_when_artifact_unwritable():
    host = _CaptureHost(artifact_ref="", payload=None)
    token = current_run_generation.set(_GENERATION)
    try:
        record = _capture(host)
    finally:
        current_run_generation.reset(token)
    assert record["status"] == "unknown"
    assert record["reason"] == "truncation_source_not_durable"
    assert host._truncation_receipt_undurable is True


def test_capture_marks_undurable_when_event_not_durable():
    host = _CaptureHost(payload=_artifact_payload(), event_ok=False)
    token = current_run_generation.set(_GENERATION)
    try:
        record = _capture(host)
    finally:
        current_run_generation.reset(token)
    assert record["status"] == "unknown"
    assert record["reason"] == "truncation_source_not_durable"
    assert host._truncation_receipt_undurable is True


def test_claim_module_exposes_refusal_error():
    assert issubclass(yield_mod.YieldContinuationRefusedError, Exception)
    assert claim_mod.CLAIM_META_KEY


# ── V12-C51（分批独审 batch0 P1）：截断回执未落盘标记必须 per-session/run-local ──
# 缺陷：标记原为 engine 实例属性，长生命周期 engine 下会跨 run、跨会话残留——
# 上一 run 的 WAL 写失败会让后续 run 与并行会话的 provider-error 路径误判
# fail-closed 终态。修复后：同一 run 内真实失败仍 fail-closed；后续 run 与并行
# 会话互不污染（不得用"共享 self 上再 reset 一次"掩盖并发泄漏）。


def test_truncation_undurable_flag_is_session_and_run_local():
    from llm_loop.core.loop.engine_services.run_state import RunStateManager
    from llm_loop.core.run_context import current_session_id

    eng = LoopEngine.__new__(LoopEngine)
    eng._run_state_mgr = RunStateManager()
    eng._routing = SimpleNamespace(_begin_run_routing_epoch=lambda: None)

    tok_a = current_session_id.set("sess-A")
    try:
        eng._truncation_receipt_undurable = True
        # 同一 run 内真实 WAL 失败必须保持 fail-closed（读写两侧同源）。
        assert eng._truncation_receipt_undurable is True
        assert bool(getattr(eng, "_truncation_receipt_undurable", False)) is True

        tok_b = current_session_id.set("sess-B")
        try:
            assert eng._truncation_receipt_undurable is False, (
                "并行会话不得继承其它会话的 fail-closed 事实"
            )
        finally:
            current_session_id.reset(tok_b)

        assert eng._truncation_receipt_undurable is True, (
            "切回原会话后同一 run 的真实失败事实必须仍在"
        )

        eng._reset_run_buckets(eng._run_state())
        assert eng._truncation_receipt_undurable is False, (
            "后续 run 入口必须归零，不得继承上一 run 的 fail-closed 事实"
        )
    finally:
        current_session_id.reset(tok_a)
