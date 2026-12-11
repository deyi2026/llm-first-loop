"""L02.2 截断回执持久化、重复截断与完整源回读回归（V12-D-02 复核第 3 项；零网络）.

口径（v1.2 §11.2 L02.2 / §11.3）:
- 截断响应的工具声明不派发、不执行；每个声明一条 executed=false 事实回执。
- 回执无法可靠写入时不得宣称成功，也不得继续派发新的 provider 请求（fail-closed）。
- 重复截断不得产生重复副作用；声明数 = 回执数 的协议配对持续成立。
- 供应商已结算的 length/max_tokens 终态，完整源（文本+推理）必须可精确回读，
  且与落盘的 partial SHA 一致。
"""

from __future__ import annotations

import hashlib
from unittest import mock

from llm_loop.config import Settings
from llm_loop.core.message import ToolCall, ToolResult, ToolResultStatus
from llm_loop.llm.client import LLMResponse
from llm_loop.memory.episode import EpisodeStore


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

    def chat(self, messages, tools, **kwargs) -> LLMResponse:
        self.calls += 1
        if self.calls <= len(self._responses):
            return self._responses[self.calls - 1]
        return LLMResponse(content="完成", tool_calls=[], provider="fake")

    def chat_stream(self, messages, tools, **kwargs):
        def _gen():
            yield from ()
            return self.chat(messages, tools, **kwargs)

        return _gen()

    def close(self) -> None:
        pass


def _wal_active_stub():
    """WAL 活跃（enabled=True）的替身；写入失败由 _append_message_event 补丁模拟."""
    return mock.MagicMock(enabled=True)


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


def _engine(tmp_path, responses, *, episode_store=None):
    from llm_loop.core.loop.engine import LoopEngine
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
    return engine, tool, llm


def _truncated_tool_response(call_id: str):
    return LLMResponse(
        content="",
        tool_calls=[
            ToolCall(id=call_id, name="progress_probe", arguments={"_raw_arguments": '{"step": 1'})
        ],
        provider="fake",
        truncated=True,
        finish_reason="length",
    )


def _blocked_receipts(engine, sid):
    persisted = engine.session.load(sid)
    return [
        m
        for m in persisted.messages
        if m.role == "tool"
        and (m.metadata or {}).get("protocol_repair", {}).get("reason_code")
        == "provider_output_truncated"
    ]


def test_repeated_truncation_blocks_every_declaration_and_executes_nothing(tmp_path):
    engine, tool, llm = _engine(
        tmp_path,
        [
            _truncated_tool_response("c1"),
            _truncated_tool_response("c2"),
            _truncated_tool_response("c3"),
        ],
    )
    sid = engine.session.create()
    engine.run(sid, "任务")
    assert tool.calls == [], f"截断声明被派发: {tool.calls}"
    assert len(_blocked_receipts(engine, sid)) == 3
    persisted = engine.session.load(sid)
    declared = sum(len(m.tool_calls or []) for m in persisted.messages if m.role == "assistant")
    receipts = len([m for m in persisted.messages if m.role == "tool"])
    assert declared == receipts == 3
    assert llm.calls == 4  # 三次截断 + 一次终答，未重复执行任何工具


def test_non_durable_receipt_stops_run_without_further_dispatch(tmp_path):
    engine, tool, llm = _engine(tmp_path, [_truncated_tool_response("c1")])
    engine._event_store = _wal_active_stub()
    actions: list[tuple] = []
    engine._record_action = lambda *args, **kwargs: actions.append(args)  # type: ignore[method-assign]
    engine._append_message_event = lambda *args, **kwargs: None  # type: ignore[method-assign]
    sid = engine.session.create()
    engine.run(sid, "任务")
    assert tool.calls == []
    assert llm.calls == 1, "回执未可靠写入时不得继续派发新的 provider 请求"
    assert any(
        len(a) >= 2 and a[1] == "truncation_receipt_not_durable" for a in actions
    ), f"缺少 fail-closed 事实回执: {actions}"


def test_truncated_final_answer_artifact_is_exactly_readable(tmp_path):
    store = EpisodeStore(tmp_path / "episodes")
    text = "部分回答：前一半内容"
    reasoning = "思考：先做 A 再做 B"
    engine, _tool, _llm = _engine(
        tmp_path,
        [
            LLMResponse(
                content=text,
                tool_calls=[],
                provider="fake",
                truncated=True,
                finish_reason="length",
                reasoning_content=reasoning,
            )
        ],
        episode_store=store,
    )
    sid = engine.session.create()
    engine.run(sid, "任务")
    interrupted = getattr(engine, "_last_interrupted", None)
    assert isinstance(interrupted, dict), "截断终态未记录可回读引用"
    artifact_ref = str(interrupted.get("artifact_ref") or "")
    assert artifact_ref.startswith("truncation:"), f"artifact_ref={artifact_ref!r}"
    artifact = store._load_truncated_artifact(sid, artifact_ref)
    assert artifact is not None, "完整源 artifact 无法精确回读"
    assert artifact["text_full"] == text
    assert artifact["reasoning_full"] == reasoning
    recomputed = hashlib.sha256((text + reasoning).encode("utf-8", "replace")).hexdigest()
    assert artifact["partial_sha256"] == recomputed
    assert interrupted.get("partial_sha256") == recomputed
