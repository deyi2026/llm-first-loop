"""L02.2 截断响应的工具声明不派发回归（v1.2 §11.2；零真实模型、零网络）.

口径:
- 供应商以 length/max_tokens 结算（resp.truncated=True）且带 tool_calls 时，工具参数
  可能不完整/未验证 → 不派发、不执行；每个声明写一条 executed=false 的事实回执。
- 非截断响应的工具声明照常执行（零回归）。
- 截断但无 tool_calls 的终答路径不受影响。
- 声明数 = 回执数 的协议配对在截断路径同样成立。
"""

from __future__ import annotations

from llm_loop.config import Settings
from llm_loop.core.message import ToolCall, ToolResult, ToolResultStatus
from llm_loop.llm.client import LLMResponse


class _RecordingTool:
    """记录真实执行次数与入参（用于证明未派发/不重做）."""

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
        self._n = 0

    def chat(self, messages, tools, **kwargs) -> LLMResponse:
        self._n += 1
        if self._n <= len(self._responses):
            return self._responses[self._n - 1]
        return LLMResponse(content="完成", tool_calls=[], provider="fake")

    def chat_stream(self, messages, tools, **kwargs):
        def _gen():
            yield from ()
            return self.chat(messages, tools, **kwargs)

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
    }
    base.update(overrides)
    return Settings(**base)


def _engine(tmp_path, responses, **overrides):
    from llm_loop.core.loop.engine import LoopEngine
    from llm_loop.core.session import SessionStore
    from llm_loop.tools.registry import ToolRegistry

    tool = _RecordingTool()
    registry = ToolRegistry()
    registry.register(tool)
    engine = LoopEngine(
        llm_client=_ScriptedLLM(responses),  # type: ignore[arg-type]
        registry=registry,  # type: ignore[arg-type]
        memory=None,  # type: ignore[arg-type]
        session=SessionStore(tmp_path / "sessions"),
        settings=_settings(tmp_path, **overrides),
    )
    return engine, tool


def _truncated_tool_response(call_id: str = "c1"):
    return LLMResponse(
        content="",
        tool_calls=[
            ToolCall(
                id=call_id,
                name="progress_probe",
                arguments={"_raw_arguments": '{"step": 1'},
            )
        ],
        provider="fake",
        truncated=True,
        finish_reason="length",
    )


def _normal_tool_response(call_id: str = "c2"):
    return LLMResponse(
        content="",
        tool_calls=[ToolCall(id=call_id, name="progress_probe", arguments={"step": 1})],
        provider="fake",
    )


def _tool_messages(engine, sid):
    persisted = engine.session.load(sid)
    return [m for m in persisted.messages if m.role == "tool"]


def _blocked_receipts(engine, sid):
    return [
        m
        for m in _tool_messages(engine, sid)
        if (m.metadata or {}).get("protocol_repair", {}).get("reason_code")
        == "provider_output_truncated"
    ]


def test_truncated_tool_call_is_not_dispatched(tmp_path):
    engine, tool = _engine(tmp_path, [_truncated_tool_response()])
    sid = engine.session.create()
    result = engine.run(sid, "任务")
    assert tool.calls == [], f"截断工具参数被派发: {tool.calls}"
    blocked = _blocked_receipts(engine, sid)
    assert len(blocked) == 1
    assert blocked[0].tool_call_id == "c1"
    assert blocked[0].status is ToolResultStatus.BLOCKED
    assert "executed=false" in (blocked[0].content or "")
    assert blocked[0].metadata["protocol_repair"]["executed"] is False
    # 下一轮模型给出终答，run 正常收敛
    assert result.rounds == 2
    assert "完成" in (result.final_answer or "")


def test_non_truncated_tool_call_still_executes(tmp_path):
    engine, tool = _engine(tmp_path, [_normal_tool_response()])
    sid = engine.session.create()
    engine.run(sid, "任务")
    assert tool.calls == [{"step": 1}]
    assert _blocked_receipts(engine, sid) == []


def test_truncated_then_complete_reissue_executes_once(tmp_path):
    engine, tool = _engine(
        tmp_path, [_truncated_tool_response("c1"), _normal_tool_response("c2")]
    )
    sid = engine.session.create()
    engine.run(sid, "任务")
    # 截断那次未执行；完整重声明只执行一次（不重做、不重复副作用）
    assert tool.calls == [{"step": 1}]
    assert len(_blocked_receipts(engine, sid)) == 1


def test_truncated_answer_without_tool_calls_unaffected(tmp_path):
    engine, tool = _engine(
        tmp_path,
        [LLMResponse(content="部分回答", tool_calls=[], provider="fake", truncated=True,
                     finish_reason="length")],
    )
    sid = engine.session.create()
    result = engine.run(sid, "任务")
    assert tool.calls == []
    assert _tool_messages(engine, sid) == []
    assert "部分回答" in (result.final_answer or "")


def test_declaration_receipt_pairing_holds_on_truncation(tmp_path):
    engine, _tool = _engine(
        tmp_path,
        [
            LLMResponse(
                content="",
                tool_calls=[
                    ToolCall(id="c1", name="progress_probe", arguments={"_raw_arguments": "{"}),
                    ToolCall(id="c2", name="progress_probe", arguments={"_raw_arguments": "{"}),
                ],
                provider="fake",
                truncated=True,
                finish_reason="length",
            )
        ],
    )
    sid = engine.session.create()
    engine.run(sid, "任务")
    persisted = engine.session.load(sid)
    declared = sum(len(m.tool_calls or []) for m in persisted.messages if m.role == "assistant")
    receipts = len([m for m in persisted.messages if m.role == "tool"])
    assert declared == 2
    assert receipts == declared, f"声明 {declared} != 回执 {receipts}"
    assert len(_blocked_receipts(engine, sid)) == 2
