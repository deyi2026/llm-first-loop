"""V12-D7 联合回归：真实 BackgroundRunner（Web 后台 run 入口）+ 真实 LoopEngine + durable 事件流.

覆盖（零网络、零真实模型；脚本化 LLM 只产生确定性进展/重复事实）：
- 伪造凭据（user_metadata 自述）经真实 runner 派发 → HOLD（终态 failed、零模型调用、零工具执行、
  无接续事实），不得把固定继续提示当普通用户消息执行；
- 普通新用户消息（无凭据）不消费旧 handoff；
- 真实签发凭据 → 接续成功：原预算真实扣除（不刷新）、已结算工具不重放、到达**真实接续终态**；
- 有限预算已耗尽 → 即使凭据有效也 HOLD（不得靠新 run 刷新）；
- 跨重启（新 engine + 新 runner + 新 EventStore 视图）：durable 签发仍可核验；撤销后重启仍 HOLD；
- 取消 → 不签发、不接续。
"""

from __future__ import annotations

import queue
import time

import pytest

from llm_loop.config import Settings
from llm_loop.core.loop.engine_services import run_yield_handoff as yield_mod
from llm_loop.core.loop.engine_services import yield_continuation_claim as claim_mod
from llm_loop.core.message import ToolCall, ToolResult, ToolResultStatus
from llm_loop.core.trace_leak.ingress_token import issue_test_ingress
from llm_loop.event_log.store import EventStore
from llm_loop.llm.client import LLMResponse

_OPERATION = "op-joint"
_CONTINUATION_TEXT = "继续未完成的工作（队列派发的固定接续提示）"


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
    """progress=每轮 step 递增；repeat=每轮同一 step；final=直接给最终答案（无工具）。"""

    def __init__(self, mode: str) -> None:
        self.model = "fake"
        self.timeout_s = 120.0
        self.max_tokens = None
        self.wire_protocol = "openai"
        self.mode = mode
        self.calls = 0

    def _resp(self) -> LLMResponse:
        self.calls += 1
        if self.mode == "final":
            return LLMResponse(content="接续完成：剩余工作已处理。", tool_calls=[], provider="fake")
        step = self.calls if self.mode == "progress" else 1
        return LLMResponse(
            content="",
            tool_calls=[
                ToolCall(id=f"c{self.calls}", name="progress_probe", arguments={"step": step})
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


class _Harness:
    # 会话 id：fixture 与跨重启用例在实例上真实赋值（engine.session.create() 返回 str）。
    sid: str

    def __init__(self, tmp_path, *, mode="repeat", max_iterations=40) -> None:
        from llm_loop.core.loop.engine import LoopEngine
        from llm_loop.core.loop.runner import BackgroundRunner
        from llm_loop.core.session import SessionStore
        from llm_loop.tools.registry import ToolRegistry

        self.tmp_path = tmp_path
        self.tool = _RecordingTool()
        registry = ToolRegistry()
        registry.register(self.tool)
        self.llm = _ScriptedLLM(mode)
        self.engine = LoopEngine(
            llm_client=self.llm,  # type: ignore[arg-type]
            registry=registry,  # type: ignore[arg-type]
            memory=None,  # type: ignore[arg-type]
            session=SessionStore(tmp_path / "sessions"),
            settings=_settings(tmp_path, max_iterations=max_iterations),
            episode_store=None,
        )
        self.store = EventStore(tmp_path / "events")
        self.engine._event_store = self.store
        self.runner = BackgroundRunner(self.engine)
        self.engine.runner = self.runner

    def events(self, event_type: str) -> list[dict]:
        sid = self.sid
        return [
            e.payload
            for e in (self.store.read(sid) or [])
            if str(getattr(e, "type", "")) == event_type
        ]

    def drive(self, text: str, *, user_metadata=None, model=None, wait_s: float = 20.0):
        terminal: list[tuple[str, str | None]] = []
        handle, q = self.runner.start(
            self.sid,
            text,
            model=model,
            ingress=issue_test_ingress(),
            user_metadata=user_metadata,
            terminal_callback=lambda status, err: terminal.append((status, err)),
        )
        assert handle is not None and q is not None, "真实 runner 必须受理派发"
        deadline = time.time() + wait_s
        seen: list[dict] = []
        while time.time() < deadline:
            try:
                seen.append(q.get(timeout=0.2))
            except queue.Empty:
                if not self.runner.is_running(self.sid):
                    break
                continue
            if seen[-1].get("type") in {"done", "error"}:
                break
        while self.runner.is_running(self.sid) and time.time() < deadline:
            time.sleep(0.01)
        return terminal, seen

    def issue(self, *, issuer="human_turn_queue", operation_id=_OPERATION):
        handoffs = self.events(yield_mod.EVENT_TYPE)
        assert handoffs, "必须已有让出交接事实"
        seq = [e.seq for e in self.store.read(self.sid) if e.type == yield_mod.EVENT_TYPE][-1]
        receipt = yield_mod.issue_continuation_claim(
            self.engine,
            session_id=self.sid,
            handoff_seq=int(seq),
            issuer=issuer,
            operation_id=operation_id,
        )
        assert receipt["issued"] is True, receipt
        return receipt["claim"]


@pytest.fixture
def harness(tmp_path):
    h = _Harness(tmp_path)
    h.sid = h.engine.session.create()
    return h


def _origin_run(harness, mode="repeat", max_iterations=40):
    harness.llm.mode = mode
    terminal, _ = harness.drive("长任务")
    assert harness.events(yield_mod.EVENT_TYPE), terminal
    return harness.events(yield_mod.EVENT_TYPE)[-1]


def test_forged_claim_via_real_runner_is_hold(harness):
    _origin_run(harness)
    forged = claim_mod.build_claim(
        session_id=harness.sid,
        handoff_seq=1,
        handoff_idempotency_key="forged",
        issuer="human_turn_queue",
        operation_id=_OPERATION,
        ingress_channel="test_harness",
        origin_run_generation="forged",
    )
    llm_before = harness.llm.calls
    tools_before = len(harness.tool.calls)
    terminal, _ = harness.drive(
        _CONTINUATION_TEXT,
        user_metadata={"yield_continuation_claim": forged, "human_turn_queue_id": _OPERATION},
    )
    assert terminal and terminal[0][0] == "failed", terminal
    assert "YieldContinuationRefusedError" in str(terminal[0][1]), terminal
    assert harness.llm.calls == llm_before, "不可核验的接续不得发起任何模型调用"
    assert len(harness.tool.calls) == tools_before, "不得执行任何工具"
    assert harness.events(yield_mod.CONTINUATION_EVENT) == []


def test_ordinary_new_message_never_consumes_handoff(harness):
    _origin_run(harness)
    harness.llm.mode = "final"
    terminal, _ = harness.drive("新的普通用户消息")
    assert terminal and terminal[0][0] == "completed", terminal
    assert harness.events(yield_mod.CONTINUATION_EVENT) == []


def test_issued_claim_continues_with_deducted_budget_and_real_terminal_state(harness):
    handoff = _origin_run(harness)
    used = int(handoff["rounds_completed"])
    limit = int(handoff["round_budget"]["max_iterations"])
    assert used < limit, (used, limit)
    claim = harness.issue()
    harness.llm.mode = "final"
    tools_before = len(harness.tool.calls)
    settled_before = {
        str(row.get("execution_id"))
        for row in (handoff.get("tool_settlement") or {}).get("settled_refs") or []
    }
    terminal, seen = harness.drive(
        _CONTINUATION_TEXT,
        user_metadata={"yield_continuation_claim": claim, "human_turn_queue_id": _OPERATION},
    )
    # 真实接续终态：run 真实执行并完成（不是"新 run 当完成"）。
    assert terminal and terminal[0][0] == "completed", terminal
    assert any(e.get("type") == "done" for e in seen), seen[-1] if seen else None
    assert harness.llm.calls > 0
    continuations = harness.events(yield_mod.CONTINUATION_EVENT)
    assert len(continuations) == 1
    cont = continuations[0]
    # 原预算真实扣除（不刷新）。
    assert cont["effective_round_budget"] == limit - used
    assert cont["budget_reset_allowed"] is False
    assert cont["claim_id"] == claim["claim_id"]
    assert cont["operation_id"] == _OPERATION
    # 已结算工具不重放：接续 run 未再执行任何工具，且接续事实保留原已结算引用。
    assert len(harness.tool.calls) == tools_before, "接续不得重放已结算工具"
    cont_settled = {str(r.get("execution_id")) for r in cont["evidence_refs"]["settled_refs"]}
    assert settled_before <= cont_settled, (settled_before, cont_settled)
    assert cont["unfinished"]["pending_tool_declarations"] == 0
    assert cont["model_policy"]["status"] == "known"


def test_exhausted_budget_with_valid_claim_is_hold(harness):
    handoff = _origin_run(harness, mode="progress", max_iterations=6)
    assert int(handoff["rounds_completed"]) >= int(handoff["round_budget"]["max_iterations"])
    claim = harness.issue()
    llm_before = harness.llm.calls
    terminal, _ = harness.drive(
        _CONTINUATION_TEXT,
        user_metadata={"yield_continuation_claim": claim, "human_turn_queue_id": _OPERATION},
    )
    assert terminal and terminal[0][0] == "failed", terminal
    assert "original_round_budget_exhausted" in str(terminal[0][1]), terminal
    assert harness.llm.calls == llm_before
    assert harness.events(yield_mod.CONTINUATION_EVENT) == []


def test_revoked_claim_is_hold_across_restart(tmp_path):
    first = _Harness(tmp_path)
    first.sid = first.engine.session.create()
    _origin_run(first)
    claim = first.issue()
    revoked = yield_mod.revoke_continuation_claim(
        first.engine, session_id=first.sid, claim_id=claim["claim_id"], reason="user_revoked"
    )
    assert revoked["revoked"] is True
    # 模拟进程重启：全新 engine/runner/EventStore 视图，同一 durable 目录与会话。
    restarted = _Harness(tmp_path)
    restarted.sid = first.sid
    llm_before = restarted.llm.calls
    terminal, _ = restarted.drive(
        _CONTINUATION_TEXT,
        user_metadata={"yield_continuation_claim": claim, "human_turn_queue_id": _OPERATION},
    )
    assert terminal and terminal[0][0] == "failed", terminal
    assert claim_mod.R_REVOKED in str(terminal[0][1]), terminal
    assert restarted.llm.calls == llm_before
    assert restarted.events(yield_mod.CONTINUATION_EVENT) == []


def test_durable_issuance_attaches_across_restart(tmp_path):
    first = _Harness(tmp_path)
    first.sid = first.engine.session.create()
    handoff = _origin_run(first)
    claim = first.issue()
    restarted = _Harness(tmp_path)
    restarted.sid = first.sid
    restarted.llm.mode = "final"
    terminal, _ = restarted.drive(
        _CONTINUATION_TEXT,
        user_metadata={"yield_continuation_claim": claim, "human_turn_queue_id": _OPERATION},
    )
    assert terminal and terminal[0][0] == "completed", terminal
    conts = restarted.events(yield_mod.CONTINUATION_EVENT)
    assert len(conts) == 1 and conts[0]["claim_id"] == claim["claim_id"]
    assert conts[0]["effective_round_budget"] == int(handoff["round_budget"]["max_iterations"]) - int(
        handoff["rounds_completed"]
    )


def test_cancelled_session_does_not_issue_or_continue(harness, monkeypatch):
    import llm_loop.core.loop.engine as engine_mod

    _origin_run(harness)
    original = engine_mod._background_cancel_reason
    monkeypatch.setattr(
        engine_mod, "_background_cancel_reason", lambda eng, sid: "user_cancelled"
    )
    seq = [e.seq for e in harness.store.read(harness.sid) if e.type == yield_mod.EVENT_TYPE][-1]
    receipt = yield_mod.issue_continuation_claim(
        harness.engine,
        session_id=harness.sid,
        handoff_seq=int(seq),
        issuer="human_turn_queue",
        operation_id=_OPERATION,
    )
    assert receipt["issued"] is False and receipt["reason"] == "run_cancelled"
    assert original is not None
