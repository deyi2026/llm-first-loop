"""V12-D-03（Owner 授权 2026-12-05）：输出预算耗尽的有界自恢复——恢复链口径 + 请求确实变化.

覆盖（真实缺口，非 D17 已过用例的重复）：
- 恢复链计数只统计**同一连续无进展链**；真实进展（durable 工具回执）与新人类任务重置链；
  重启（新 engine + 同一 durable 事实）不重置同链计数。
- 自动领取（队列签发凭据，无人工签发）→ 新 generation → **请求确实变化**（只降推理档位）；
  先前已结算工具不重放；原预算/权限不重置。
- wire 不可变（无档位控制/已在最低档/未知）→ 退避，不得发相同 wire 空转。
- 子代理：child 侧有界（≤2）改变 wire 自恢复；不可变时如实 failed 并给出父任务现有恢复入口
  （agent_followup），不得盲目重派同一子任务。
"""

from __future__ import annotations

import pytest

from llm_loop.config import Settings
from llm_loop.core.loop.engine import LoopEngine
from llm_loop.core.loop.engine_services import output_budget_recovery as obr
from llm_loop.core.loop.engine_services import run_yield_handoff as yield_mod
from llm_loop.core.loop.engine_services import yield_continuation_claim as claim_mod
from llm_loop.core.message import ToolCall, ToolResult, ToolResultStatus
from llm_loop.core.run_context import current_reasoning_effort
from llm_loop.llm.client import LLMResponse
from llm_loop.llm.errors import LLMEmptyResponseError
from llm_loop.llm.output_budget import OutputBudget
from llm_loop.memory.episode import EpisodeStore

_REASONING = "思考片段-" * 200


# ── 纯函数：恢复链口径 ───────────────────────────────────────────────────────


class _Ev:
    def __init__(self, seq, etype, payload=None):
        self.seq = seq
        self.type = etype
        self.payload = payload or {}


def _exhaust(seq):
    return _Ev(seq, obr.TRUNCATION_EVENT, {"scope": obr.SCOPE_OUTPUT_BUDGET_EXHAUSTED})


def test_chain_count_scopes_to_continuous_no_progress_chain():
    events = [
        _exhaust(1),
        _exhaust(2),
        _Ev(3, obr.TOOL_RECEIPT_EVENT, {}),
        _exhaust(4),
    ]
    count, facts = obr.chain_exhaustion_count(events)
    assert count == 1, "真实进展（工具回执）之后的耗尽属于新链"
    assert facts["chain_boundary_kind"] == obr.BOUNDARY_TOOL_RECEIPT
    assert facts["chain_boundary_seq"] == 3
    assert facts["chain_exhaustion_total"] == 3


def test_chain_count_without_progress_counts_whole_chain():
    count, facts = obr.chain_exhaustion_count([_exhaust(1), _exhaust(2), _exhaust(3)])
    assert count == 3
    assert facts["chain_boundary_kind"] == obr.BOUNDARY_NONE


def test_chain_count_human_ingress_resets_chain():
    events = [
        _exhaust(1),
        _Ev(2, obr.HUMAN_INGRESS_EVENT, {"role": "user"}),
        _exhaust(3),
    ]
    count, facts = obr.chain_exhaustion_count(events)
    assert count == 1, "新的人类任务不得被历史耗尽永久封死"
    assert facts["chain_boundary_kind"] == obr.BOUNDARY_HUMAN_INGRESS


def test_chain_count_ignores_other_scopes_and_assistant_ingress():
    events = [
        _Ev(1, obr.TRUNCATION_EVENT, {"scope": "tool_declarations"}),
        _Ev(2, obr.HUMAN_INGRESS_EVENT, {"role": "assistant"}),
        _exhaust(3),
    ]
    count, _facts = obr.chain_exhaustion_count(events)
    assert count == 1


# ── 纯函数：可证明的请求变化 ─────────────────────────────────────────────────


def test_plan_steps_down_one_level_for_wire_serialized_effort():
    plan = obr.plan_wire_change(
        control="always_on_effort",
        supported_efforts=("low", "medium", "high", "xhigh", "max"),
        current_effort="max",
    )
    assert plan["changed"] is True
    assert plan["kind"] == obr.KIND_EFFORT_STEP_DOWN
    assert plan["target_effort"] == "xhigh"


@pytest.mark.parametrize(
    ("kwargs", "reason"),
    [
        ({"control": "", "supported_efforts": ("low", "high"), "current_effort": "high"}, obr.R_NOT_CONTROLLABLE),
        ({"control": "always_on_effort", "supported_efforts": (), "current_effort": "max"}, obr.R_LEVELS_UNKNOWN),
        ({"control": "always_on_effort", "supported_efforts": ("low", "high"), "current_effort": ""}, obr.R_CURRENT_UNKNOWN),
        ({"control": "always_on_effort", "supported_efforts": ("low", "high"), "current_effort": "ultra"}, obr.R_CURRENT_NOT_DECLARED),
        ({"control": "always_on_effort", "supported_efforts": ("low", "high"), "current_effort": "low"}, obr.R_AT_FLOOR),
        (
            {
                "control": "chat_template",
                "supported_efforts": ("low", "high"),
                "current_effort": "high",
                "effort_map": {"low": "on", "high": "on"},
            },
            obr.R_MAP_UNCHANGED,
        ),
    ],
)
def test_plan_refuses_when_wire_change_not_provable(kwargs, reason):
    plan = obr.plan_wire_change(**kwargs)
    assert plan["changed"] is False
    assert plan["reason"] == reason
    assert plan["target_effort"] == ""


# ── engine：自动领取 → 新 generation → 请求确实变化 ──────────────────────────


class _Event:
    def __init__(self, seq, etype, payload):
        self.seq = seq
        self.type = etype
        self.payload = payload


class _Store:
    enabled = True

    def __init__(self):
        self.events = []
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


class _RecordingTool:
    name = "progress_probe"
    description = "测试用：记录真实执行"
    parameters = {
        "type": "object",
        "properties": {"step": {"type": "integer"}},
        "required": ["step"],
    }

    def __init__(self):
        self.calls = []

    def execute(self, **kwargs):
        self.calls.append(dict(kwargs))
        return ToolResult(
            status=ToolResultStatus.SUCCESS,
            content=f"fact-{kwargs.get('step')}",
            tool_call_id="",
            tool_name=self.name,
        )


class _EffortLLM:
    """带真实档位事实的脚本化 LLM（记录每次请求实际生效的档位）。"""

    def __init__(self, script, *, control="always_on_effort", efforts=("low", "medium", "high", "xhigh", "max"), default="max"):
        self.model = "fake"
        self.timeout_s = 120.0
        self.max_tokens = None
        self.wire_protocol = "openai"
        self.reasoning_control = control
        self.reasoning_efforts = tuple(efforts)
        self.reasoning_default_effort = default
        self.reasoning_effort_map = None
        self._script = list(script)
        self.calls = 0
        self.efforts_seen = []

    def effective_reasoning_effort(self):
        requested = (current_reasoning_effort.get() or "").strip().lower()
        if requested and (not self.reasoning_efforts or requested in self.reasoning_efforts):
            return requested
        return (self.reasoning_default_effort or "").strip().lower() or None

    def _next(self):
        self.calls += 1
        self.efforts_seen.append(self.effective_reasoning_effort())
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
            yield  # pragma: no cover

        return _gen()

    def close(self):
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


def _engine(tmp_path, script, *, store=None, episode_store=None, llm_kwargs=None):
    from llm_loop.core.session import SessionStore
    from llm_loop.tools.registry import ToolRegistry

    tool = _RecordingTool()
    registry = ToolRegistry()
    registry.register(tool)
    llm = _EffortLLM(script, **(llm_kwargs or {}))
    engine = LoopEngine(
        llm_client=llm,  # type: ignore[arg-type]
        registry=registry,  # type: ignore[arg-type]
        memory=None,  # type: ignore[arg-type]
        session=SessionStore(tmp_path / "sessions"),
        settings=_settings(tmp_path),
        episode_store=episode_store,
    )
    engine._event_store = store if store is not None else _Store()  # type: ignore[assignment]
    engine._try_fallback_chain = lambda *a, **k: (None, [], None)  # type: ignore[method-assign]
    return engine, tool, llm


def _declaration(call_id="c1", step=1):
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


def _issue(engine, sid, handoff_seq, op):
    issued = yield_mod.issue_continuation_claim(
        engine,
        session_id=sid,
        handoff_seq=handoff_seq,
        issuer="human_turn_queue",
        operation_id=op,
    )
    assert issued["issued"] is True, issued
    return issued["claim"]


def test_auto_claim_continuation_changes_wire_and_never_replays_tools(tmp_path):
    """队列签发凭据（无人工签发）→ 新 generation 请求确实变化（降档），已结算工具不重放。"""

    from llm_loop.core.trace_leak.ingress_token import issue_ingress

    engine, tool, llm = _engine(
        tmp_path,
        [_declaration(), _exhausted(), LLMResponse(content="接续后完成", tool_calls=[], provider="fake")],
        episode_store=EpisodeStore(tmp_path / "episodes"),
    )
    store = engine._event_store
    sid = engine.session.create()
    token = issue_ingress("web")
    engine.run(sid, "任务", ingress=token)

    handoffs = store.events_of(yield_mod.EVENT_TYPE)
    assert len(handoffs) == 1
    claim = _issue(engine, sid, handoffs[0].seq, "op-1")

    result = engine.run(
        sid,
        "继续未完成的部分",
        ingress=token,
        user_metadata={claim_mod.CLAIM_META_KEY: claim, "human_turn_queue_id": "op-1"},
    )
    assert "接续后完成" in (result.final_answer or ""), result.final_answer
    assert len(tool.calls) == 1, "已结算工具不得重放"
    assert llm.efforts_seen[0] == "max"
    assert llm.efforts_seen[-1] == "xhigh", "接续请求必须真的变化（降一档），不得相同 wire 空转"
    continuations = store.events_of(yield_mod.CONTINUATION_EVENT)
    assert len(continuations) == 1
    assert continuations[0].payload["budget_reset_allowed"] is False


def test_continuation_refuses_identical_wire_when_effort_unchangeable(tmp_path):
    """档位不可变 → 退避：本 run 零 provider 请求，不得发相同 wire。"""

    from llm_loop.core.trace_leak.ingress_token import issue_ingress

    engine, _tool, llm = _engine(
        tmp_path,
        [_exhausted(), LLMResponse(content="不应被请求", tool_calls=[], provider="fake")],
        episode_store=EpisodeStore(tmp_path / "episodes"),
        llm_kwargs={"control": "", "efforts": (), "default": ""},
    )
    store = engine._event_store
    sid = engine.session.create()
    token = issue_ingress("web")
    engine.run(sid, "任务", ingress=token)
    handoffs = store.events_of(yield_mod.EVENT_TYPE)
    assert len(handoffs) == 1
    claim = _issue(engine, sid, handoffs[0].seq, "op-1")
    calls_before = llm.calls

    result = engine.run(
        sid,
        "继续",
        ingress=token,
        user_metadata={claim_mod.CLAIM_META_KEY: claim, "human_turn_queue_id": "op-1"},
    )
    assert llm.calls == calls_before, "wire 不可变时不得发相同请求"
    text = result.final_answer or ""
    assert "不可变" in text or "退避" in text, text


def test_chain_bounded_then_real_progress_unblocks(tmp_path):
    """同链连续耗尽有界（2 次交接）；出现真实进展后不再被历史耗尽永久封死。"""

    from llm_loop.core.trace_leak.ingress_token import issue_ingress

    engine, tool, llm = _engine(
        tmp_path,
        [
            _exhausted(),
            _exhausted(),
            _exhausted(),
            _declaration(call_id="c9", step=9),
            _exhausted(),
        ],
        episode_store=EpisodeStore(tmp_path / "episodes"),
    )
    store = engine._event_store
    sid = engine.session.create()
    token = issue_ingress("web")

    engine.run(sid, "任务", ingress=token)
    handoffs = store.events_of(yield_mod.EVENT_TYPE)
    assert len(handoffs) == 1
    claim = _issue(engine, sid, handoffs[-1].seq, "op-1")
    engine.run(
        sid, "继续", ingress=token,
        user_metadata={claim_mod.CLAIM_META_KEY: claim, "human_turn_queue_id": "op-1"},
    )
    handoffs = store.events_of(yield_mod.EVENT_TYPE)
    assert len(handoffs) == 2
    claim2 = _issue(engine, sid, handoffs[-1].seq, "op-2")
    third = engine.run(
        sid, "继续", ingress=token,
        user_metadata={claim_mod.CLAIM_META_KEY: claim2, "human_turn_queue_id": "op-2"},
    )
    assert len(store.events_of(yield_mod.EVENT_TYPE)) == 2, "同链连续耗尽必须有界"
    assert "上限" in (third.final_answer or "") or "有界" in (third.final_answer or "")

    # 新的人类任务 + 真实工具进展 → 链重置，耗尽仍可写可接续交接（不被历史永久封死）
    engine.run(sid, "新任务", ingress=token)
    assert len(store.events_of(yield_mod.EVENT_TYPE)) == 3
    assert any(c["step"] == 9 for c in tool.calls)


def test_restart_does_not_reset_same_chain_count(tmp_path):
    """重启（新 engine + 同一 durable 事实）不重置同链计数（防空转）。"""

    from llm_loop.core.trace_leak.ingress_token import issue_ingress

    store = _Store()
    engine, _tool, _llm = _engine(
        tmp_path,
        [_exhausted(), _exhausted(), _exhausted()],
        store=store,
        episode_store=EpisodeStore(tmp_path / "episodes"),
    )
    sid = engine.session.create()
    token = issue_ingress("web")
    engine.run(sid, "任务", ingress=token)
    handoffs = store.events_of(yield_mod.EVENT_TYPE)
    claim = _issue(engine, sid, handoffs[-1].seq, "op-1")
    engine.run(
        sid, "继续", ingress=token,
        user_metadata={claim_mod.CLAIM_META_KEY: claim, "human_turn_queue_id": "op-1"},
    )
    assert len(store.events_of(yield_mod.EVENT_TYPE)) == 2

    # 重启：全新 engine 实例 + 同一 durable 事件流
    engine2, _tool2, llm2 = _engine(
        tmp_path,
        [_exhausted()],
        store=store,
        episode_store=EpisodeStore(tmp_path / "episodes"),
    )
    handoffs = store.events_of(yield_mod.EVENT_TYPE)
    claim2 = _issue(engine2, sid, handoffs[-1].seq, "op-2")
    result = engine2.run(
        sid, "继续", ingress=token,
        user_metadata={claim_mod.CLAIM_META_KEY: claim2, "human_turn_queue_id": "op-2"},
    )
    assert len(store.events_of(yield_mod.EVENT_TYPE)) == 2, "重启不得重置同链空转计数"
    assert llm2.calls == 1
    assert "上限" in (result.final_answer or "") or "有界" in (result.final_answer or "")


# ── 子代理：child 侧有界改变 wire 自恢复 + 父任务现有恢复入口 ─────────────────


def _child_exhaustion():
    def _raise(_calls):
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

    return _raise


def test_child_self_recovers_with_changed_wire(build_test_engine):
    from llm_loop.subagent.runner import SubAgentRunner

    engine, fake = build_test_engine([])
    fake.reasoning_control = "always_on_effort"
    fake.reasoning_efforts = ("low", "medium", "high", "xhigh", "max")
    fake.reasoning_default_effort = "max"
    fake.reasoning_effort_map = None
    fake.effective_reasoning_effort = lambda: (
        (current_reasoning_effort.get() or "").strip().lower() or "max"
    )
    seen = []
    original_chat = fake.chat

    def _chat(messages, tools, **kwargs):
        seen.append((current_reasoning_effort.get() or "").strip().lower() or "max")
        return original_chat(messages, tools, **kwargs)

    fake.chat = _chat  # type: ignore[method-assign]
    runner = SubAgentRunner(
        llm=fake, registry=engine.registry, session_store=engine.session, max_iterations=6
    )
    fake._responses = [
        _child_exhaustion(),
        {"content": "子任务完成", "tool_calls": []},
    ]
    result = runner.run(task="Reproduce output budget exhaustion", depth=0)

    assert result.outcome == "completed", result.final_answer
    assert len(seen) == 2, "有界自恢复：一次改变 wire 的重试"
    assert seen[0] != seen[1], "重试必须改变 wire（降档），不得原样重发"
    assert result.tokens_out >= 16000, "已结算用量不得消失"


def test_child_unchangeable_wire_fails_with_parent_recovery_entry(build_test_engine):
    from llm_loop.subagent.runner import SubAgentRunner

    engine, fake = build_test_engine([])
    runner = SubAgentRunner(
        llm=fake, registry=engine.registry, session_store=engine.session, max_iterations=6
    )
    fake._responses = [_child_exhaustion()]
    result = runner.run(task="Reproduce output budget exhaustion", depth=0)

    assert result.outcome == "failed"
    assert len(fake.calls) == 1, "wire 不可变时不得原样重发"
    text = result.final_answer
    assert "agent_followup" in text, "必须给出父任务现有恢复入口"
    assert "不重复原样调用" in text or "不得原样重派" in text


def test_continuation_prompt_is_not_a_new_task_boundary():
    """队列派发的接续提示（同一 run 窗口内有接续事实）不得重置链（否则连续耗尽失去有界保护）。"""

    events = [
        _Ev(1, obr.HUMAN_INGRESS_EVENT, {"role": "user"}),
        _Ev(2, obr.RUN_END_EVENT, {}),
        _exhaust(3),
        _Ev(4, obr.HUMAN_INGRESS_EVENT, {"role": "user"}),
        _Ev(5, obr.CONTINUATION_EVENT, {"new_run_generation": "g2"}),
        _Ev(6, obr.RUN_END_EVENT, {}),
        _exhaust(7),
    ]
    count, facts = obr.chain_exhaustion_count(events)
    assert count == 2, "接续提示属于同一任务，不得重置链"
    assert facts["chain_boundary_kind"] == obr.BOUNDARY_HUMAN_INGRESS
    assert facts["chain_boundary_seq"] == 1
