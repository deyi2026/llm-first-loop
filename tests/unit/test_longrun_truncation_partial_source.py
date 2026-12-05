"""L02.2 轮中截断完整源保存、精确回读与 fail-closed 回归（v1.2 §11.2；零网络）.

口径:
- 供应商以 length/max_tokens 结算的**轮中**响应：保存原始可用文本、推理部分、finish reason、
  partial SHA、工具声明草稿（仅存证），并**回读校验**后写 durable ``llm.truncation_partial``。
- 截断工具参数永不派发/执行；后续轮由模型重新完整声明（接续只针对未完成部分）。
- 已配置完整源存储却写不出/回读不一致 → fail-closed（不宣称成功、不再派发新请求）。
- 未配置完整源存储 → 如实记录 ``source_store=unavailable``，不把可选存储缺失升级为 run 终止。
"""

from __future__ import annotations

import hashlib

from llm_loop.config import Settings
from llm_loop.core.message import ToolCall, ToolResult, ToolResultStatus
from llm_loop.llm.client import LLMResponse
from llm_loop.memory.episode import EpisodeStore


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

    def payloads(self, event_type):
        return [row[2] for row in self.rows if row[1] == event_type]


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
    store = _Store()
    engine._event_store = store
    actions: list[tuple] = []
    original = engine._record_action

    def _rec(*args, **kwargs):
        actions.append(args)
        return original(*args, **kwargs)

    engine._record_action = _rec  # type: ignore[method-assign]
    return engine, tool, llm, store, actions


def _truncated_with_source(call_id="c1"):
    return LLMResponse(
        content="部分文本：前半段",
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
        reasoning_content="推理：先 A 后 B",
        observed_model="fake-model",
    )


def _complete_declaration(call_id="c2"):
    return LLMResponse(
        content="",
        tool_calls=[ToolCall(id=call_id, name="progress_probe", arguments={"step": 2})],
        provider="fake",
    )


def test_midrun_truncation_saves_partial_source_and_verifies_readback(tmp_path):
    store_ep = EpisodeStore(tmp_path / "episodes")
    engine, tool, _llm, store, _actions = _engine(
        tmp_path, [_truncated_with_source()], episode_store=store_ep
    )
    sid = engine.session.create()
    engine.run(sid, "任务")

    assert tool.calls == [], "截断声明不得派发"
    facts = store.payloads("llm.truncation_partial")
    assert len(facts) == 1, store.rows
    fact = facts[0]
    assert fact["finish_reason"] == "length"
    assert fact["executed"] is False
    assert fact["declared_count"] == 1
    assert fact["source_store"] == "configured"
    assert fact["source_saved"] is True
    assert fact["readback_verified"] is True
    assert fact["readback_status"] == "verified"
    assert fact["artifact_ref"].startswith("truncation:")

    payload = store_ep._load_truncated_artifact(sid, fact["artifact_ref"])
    assert payload is not None
    assert payload["text_full"] == "部分文本：前半段"
    assert payload["reasoning_full"] == "推理：先 A 后 B"
    assert payload["partial_sha256"] == fact["partial_sha256"]
    assert fact["partial_sha256"] == hashlib.sha256(
        ("部分文本：前半段" + "推理：先 A 后 B").encode("utf-8", "replace")
    ).hexdigest()
    # 完整源可精确回读：草稿只存证、不派发
    assert payload["tool_call_drafts"][0]["name"] == "progress_probe"


def test_midrun_truncation_readback_mismatch_is_fail_closed(tmp_path):
    store_ep = EpisodeStore(tmp_path / "episodes")
    engine, tool, llm, store, actions = _engine(
        tmp_path,
        [_truncated_with_source(), _complete_declaration()],
        episode_store=store_ep,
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
    assert facts and facts[0]["readback_verified"] is False
    assert facts[0]["readback_status"] == "mismatch"
    assert llm.calls == 1, "完整源不可精确回读时不得继续派发新的 provider 请求"
    assert tool.calls == []
    assert any(
        len(a) >= 2 and a[1] == "truncation_source_not_durable" for a in actions
    ), actions


def test_midrun_truncation_without_source_store_records_unavailable(tmp_path):
    engine, tool, _llm, store, actions = _engine(
        tmp_path, [_truncated_with_source(), _truncated_with_source("c2")], episode_store=None
    )
    sid = engine.session.create()
    engine.run(sid, "任务")

    facts = store.payloads("llm.truncation_partial")
    assert len(facts) == 2, store.rows
    for fact in facts:
        assert fact["source_store"] == "unavailable"
        assert fact["source_saved"] is False
        assert fact["artifact_ref"] == ""
        assert fact["executed"] is False
    assert tool.calls == []
    assert not any(
        len(a) >= 2 and a[1] == "truncation_source_not_durable" for a in actions
    ), actions


def test_truncated_declaration_is_never_replayed_and_continuation_redeclares(tmp_path):
    store_ep = EpisodeStore(tmp_path / "episodes")
    engine, tool, _llm, _store, _actions = _engine(
        tmp_path,
        [_truncated_with_source(), _complete_declaration()],
        episode_store=store_ep,
    )
    sid = engine.session.create()
    engine.run(sid, "任务")

    assert len(tool.calls) == 1, tool.calls
    assert tool.calls[0]["step"] == 2, "只执行重新完整声明的那一次；截断声明不重放"
