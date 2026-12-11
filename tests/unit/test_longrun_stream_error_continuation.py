"""V12-D-04（D19）：真实生产 SSE 中断（HTTP 200 流内 error）恢复缺口 RED/GREEN。

真实生产形态（minimax/MiniMax-M4，安装器会话 b1b4c701）：
    [截断标注] reason=llm_error; 保存尾 49/49 字符;
    error=200 minimax SSE 流内错误（HTTP 200 码=未知）: unknown error, 722 (1000)

口径：
- HTTP 200 与业务码必须分离；无 code 即如实 unknown（不猜 722/1000 含义、不冒充 429/529/鉴权）。
- 流内错误必须携带**已发生**事实：已投递正文/思考、工具声明草稿（仅存证，永不派发）、
  已结算用量、实际响应模型。
- 零已投递 + 零工具 delta + 非明确永久 → client 内有界安全重试（复用既有 retry_disconnect 预算）；
  任何已投递输出 → 绝不在 client 原样重播。
- 已投递部分 → 纳入**同一** durable 事实（llm.truncation_partial, scope=stream_error_partial）
  + 同一 handoff/claim 接续契约（不另建恢复系统、不静默换模型、不重放已结算工具）。
- 零输出 / 明确永久（鉴权/配额/请求错误）→ 不写可接续交接、不盲目重试。
- 同一连续无进展恢复链有界（跨重启不重置）。
"""

from __future__ import annotations

import contextlib
import json
from unittest import mock

import pytest

from llm_loop.config import Settings
from llm_loop.core.loop.engine import LoopEngine
from llm_loop.core.loop.engine_services import run_yield_handoff as yield_mod
from llm_loop.core.loop.engine_services import yield_continuation_claim as claim_mod
from llm_loop.core.message import ToolCall, ToolResult, ToolResultStatus
from llm_loop.llm.client import LLMClient, LLMResponse, ProviderRetryInfo, StreamDelta
from llm_loop.llm.errors import LLMStreamProviderError, classify_llm_error
from llm_loop.memory.episode import EpisodeStore

# 真实形态：流内错误前已投递 49 字符正文（"保存尾 49/49 字符"）。
_PARTIAL = ("已投递正文片段" * 10)[:49]
assert len(_PARTIAL) == 49
_REAL_MESSAGE = "unknown error, 722 (1000)"


# ── client：真实 SSE 线形 ────────────────────────────────────────────────────


class _FakeStreamCtx:
    def __init__(self, lines: list[str], status_code: int = 200) -> None:
        self._lines = list(lines)
        self.status_code = status_code
        self.reason_phrase = "OK"
        self.headers: dict[str, str] = {}
        self.read_calls = 0

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def iter_lines(self):
        yield from self._lines

    def read(self) -> bytes:
        self.read_calls += 1
        return b""


def _sse(data: dict) -> str:
    return "data: " + json.dumps(data, ensure_ascii=False)


def _client(**overrides) -> LLMClient:
    kwargs = dict(
        api_key="k",
        base_url="https://fake.local/v1",
        model="MiniMax-M4",
        timeout_s=10.0,
        provider="minimax",
    )
    kwargs.update(overrides)
    return LLMClient(**kwargs)


def _drive(llm: LLMClient):
    deltas = []
    it = llm.chat_stream([{"role": "user", "content": "hi"}], [])
    while True:
        try:
            deltas.append(next(it))
        except StopIteration as stop:
            return deltas, stop.value
        except Exception as exc:  # noqa: BLE001 — 测试驱动器：异常作为结果返回
            return deltas, exc


_SSE_CONTENT = _sse({"model": "MiniMax-M4", "choices": [{"delta": {"content": _PARTIAL}}]})
_SSE_USAGE = _sse(
    {
        "model": "MiniMax-M4",
        "usage": {"prompt_tokens": 203, "completion_tokens": 2},
        "choices": [],
    }
)
_SSE_TOOL_DRAFT = _sse(
    {
        "model": "MiniMax-M4",
        "choices": [
            {
                "delta": {
                    "tool_calls": [
                        {
                            "index": 0,
                            "id": "call_1",
                            "type": "function",
                            "function": {"name": "read_file", "arguments": '{"pa'},
                        }
                    ]
                }
            }
        ],
    }
)
_SSE_REAL_ERROR = _sse({"error": {"message": _REAL_MESSAGE}})  # 无 code


def test_real_log_shape_http200_sse_error_preserves_facts_and_never_replays():
    """真实形态：HTTP 200 + 无 code + 49 字符 partial + 已结算用量 → 事实保留、绝不重播。"""

    lines = [_SSE_CONTENT, _SSE_USAGE, _SSE_REAL_ERROR]
    with mock.patch("httpx.Client") as client_cls:
        stream = client_cls.return_value.stream
        stream.side_effect = [_FakeStreamCtx(lines)]
        _deltas, outcome = _drive(_client())

    assert isinstance(outcome, LLMStreamProviderError)
    assert stream.call_count == 1, "已投递输出后绝不在 client 原样重播"
    assert outcome.status_code == 200, "HTTP 200 与业务码必须分离"
    assert outcome.provider_code is None, "无 code 必须如实为 None"
    assert classify_llm_error(outcome).kind == "unknown", "不猜 722/1000 含义"
    assert outcome.partial_content == _PARTIAL
    assert outcome.partial_chars == 49
    assert outcome.prompt_tokens == 203
    assert outcome.completion_tokens == 2
    assert outcome.observed_model == "MiniMax-M4"
    assert outcome.delivered_output is True


def test_zero_delivered_unknown_sse_error_retries_within_bounded_budget():
    """零已投递 + 零工具 delta + 非明确永久 → 复用既有有界预算同 payload 重试。"""

    lines = [_SSE_REAL_ERROR]
    with mock.patch("httpx.Client") as client_cls:
        stream = client_cls.return_value.stream
        stream.side_effect = [_FakeStreamCtx(lines), _FakeStreamCtx(lines)]
        deltas, outcome = _drive(_client())

    assert isinstance(outcome, LLMStreamProviderError)
    assert stream.call_count == 2, "零已投递应复用既有有界预算重试一次"
    retries = [d.provider_retry for d in deltas if d.provider_retry is not None]
    assert retries == [ProviderRetryInfo("stream_error", 1, 1)]
    assert outcome.delivered_output is False


@pytest.mark.parametrize("code", ["invalid_request_error", "permission_error"])
def test_zero_delivered_explicit_request_error_never_retries(code):
    """明确请求/鉴权错误：零已投递也不盲目重试。"""

    lines = [_sse({"error": {"code": code, "message": "bad request"}})]
    with mock.patch("httpx.Client") as client_cls:
        stream = client_cls.return_value.stream
        stream.side_effect = [_FakeStreamCtx(lines)]
        _deltas, outcome = _drive(_client())

    assert isinstance(outcome, LLMStreamProviderError)
    assert stream.call_count == 1
    assert classify_llm_error(outcome).kind == "client_error"


def test_zero_delivered_glm_model_permission_never_retries():
    """GLM 1311（模型权限）= 明确永久：不得盲目重试。"""

    lines = [_sse({"error": {"code": 1311, "message": "您没有调用此模型的权限"}})]
    with mock.patch("httpx.Client") as client_cls:
        stream = client_cls.return_value.stream
        stream.side_effect = [_FakeStreamCtx(lines)]
        _deltas, outcome = _drive(_client(provider="glm-api"))

    assert isinstance(outcome, LLMStreamProviderError)
    assert stream.call_count == 1
    assert classify_llm_error(outcome).kind == "model_permission"


def test_partial_tool_draft_then_error_never_replays_and_keeps_draft():
    """工具参数半截 + error：绝不重播；草稿仅存证（含未完成标记）。"""

    lines = [_SSE_TOOL_DRAFT, _SSE_REAL_ERROR]
    with mock.patch("httpx.Client") as client_cls:
        stream = client_cls.return_value.stream
        stream.side_effect = [_FakeStreamCtx(lines)]
        _deltas, outcome = _drive(_client())

    assert isinstance(outcome, LLMStreamProviderError)
    assert stream.call_count == 1
    assert outcome.delivered_output is True
    drafts = list(outcome.tool_call_drafts)
    assert len(drafts) == 1
    assert drafts[0]["name"] == "read_file"
    assert drafts[0]["arguments_raw"] == '{"pa'
    assert drafts[0]["complete"] is False, "半截参数不得被当作可执行声明"


def test_anthropic_stream_error_preserves_partial_facts():
    """其它 wire 的流内错误同样保留已投递事实（通用，不只 openai）。"""

    lines = [
        _sse({"type": "message_start", "message": {"model": "MiniMax-M4", "usage": {"input_tokens": 203, "output_tokens": 2}}}),
        _sse({"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": _PARTIAL}}),
        _sse({"type": "error", "error": {"type": "api_error", "message": _REAL_MESSAGE}}),
    ]
    with mock.patch("httpx.Client") as client_cls:
        stream = client_cls.return_value.stream
        stream.side_effect = [_FakeStreamCtx(lines)]
        _deltas, outcome = _drive(_client(wire_protocol="anthropic"))

    assert isinstance(outcome, LLMStreamProviderError)
    assert stream.call_count == 1
    assert outcome.partial_content == _PARTIAL
    assert outcome.partial_chars == 49
    assert outcome.prompt_tokens == 203


# ── engine：纳入同一权威 continuation contract ───────────────────────────────


class _Event:
    def __init__(self, seq, type_, payload):
        self.seq = seq
        self.type = type_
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


class _StreamFailure:
    """脚本项：先投递若干 delta，再抛流内错误异常。"""

    def __init__(self, deltas, error) -> None:
        self.deltas = list(deltas)
        self.error = error


class _ScriptedLLM:
    def __init__(self, script) -> None:
        self.model = "fake"
        self.timeout_s = 120.0
        self.max_tokens = None
        self.wire_protocol = "openai"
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
            item = self._next()
            if isinstance(item, _StreamFailure):
                yield from item.deltas
                raise item.error
            return item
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


def _engine(tmp_path, script, *, episode_store=None, store=None):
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
    engine._event_store = store if store is not None else _Store()
    actions: list[tuple] = []
    original = engine._record_action

    def _rec(*args, **kwargs):
        actions.append(args)
        return original(*args, **kwargs)

    engine._record_action = _rec  # type: ignore[method-assign]
    return engine, tool, llm, engine._event_store, actions


def _complete_declaration(call_id="c1", step=1):
    return LLMResponse(
        content="",
        tool_calls=[ToolCall(id=call_id, name="progress_probe", arguments={"step": step})],
        provider="fake",
    )


def _stream_failure(
    *,
    partial: str = _PARTIAL,
    code: str | None = None,
    message: str = _REAL_MESSAGE,
    drafts: list[dict] | None = None,
    usage: tuple[int, int] = (203, 2),
) -> _StreamFailure:
    return _StreamFailure(
        deltas=[StreamDelta(text=partial)] if partial else [],
        error=LLMStreamProviderError(
            f"SSE 流内错误（HTTP 200 码={code or '未知'}）: {message}",
            status_code=200,
            provider_code=code,
            body=json.dumps({"error": {"code": code, "message": message}}, ensure_ascii=False),
            provider="minimax",
            partial_content=partial,
            tool_call_drafts=drafts or [],
            prompt_tokens=usage[0],
            completion_tokens=usage[1],
            observed_model="MiniMax-M4",
        ),
    )


def _no_fallback(engine):
    attempts: list[int] = []

    def _chain(*args, **kwargs):
        attempts.append(1)
        return None, [], None

    engine._try_fallback_chain = _chain  # type: ignore[method-assign]
    return attempts


def _declared_vs_receipts(engine, sid):
    sess = engine.session.load(sid)
    declared = sum(
        len(getattr(m, "tool_calls", None) or [])
        for m in sess.messages
        if getattr(m, "role", "") == "assistant"
    )
    receipts = sum(1 for m in sess.messages if getattr(m, "role", "") == "tool")
    return declared, receipts, sess


def test_stream_error_after_completed_tool_writes_fact_and_handoff(tmp_path):
    """真实形态：先前已完成工具 + 本轮流内错误 49 字符 partial → 事实 + 交接。"""

    from llm_loop.core.trace_leak.ingress_token import issue_ingress

    store_ep = EpisodeStore(tmp_path / "episodes")
    engine, tool, llm, store, _actions = _engine(
        tmp_path, [_complete_declaration(), _stream_failure()], episode_store=store_ep
    )
    fallback_attempts = _no_fallback(engine)
    sid = engine.session.create()
    token = issue_ingress("web")
    result = engine.run(sid, "任务", ingress=token)

    assert fallback_attempts == [], "流内错误不得静默换模型"
    assert llm.calls == 2, "不得原样重试、不得追加轮次"
    assert len(tool.calls) == 1, "先前已完成的工具不得重放"

    facts = store.events_of("llm.truncation_partial")
    assert len(facts) == 1, [e.type for e in store.events]
    fact = facts[0].payload
    assert fact["scope"] == "stream_error_partial"
    assert fact["settlement"] == "provider_stream_error"
    assert fact["declared_count"] == 0
    assert fact["declared_tool_names"] == []
    assert fact["executed"] is False
    assert fact["readback_verified"] is True
    assert fact["stream_error"] is True
    assert fact["http_status"] == 200
    assert fact["provider_code"] is None
    assert fact["classification_kind"] == "unknown"
    payload = store_ep._load_truncated_artifact(sid, fact["artifact_ref"])
    assert payload["text_full"] == _PARTIAL

    handoffs = store.events_of(yield_mod.EVENT_TYPE)
    assert len(handoffs) == 1
    assert "truncation_settled" in handoffs[0].payload["reason_codes"]

    assert result.tokens_in == 203, "已结算用量必须计入本 run"
    assert result.tokens_out == 2

    declared, receipts, sess = _declared_vs_receipts(engine, sid)
    assert declared == receipts, "不得造 orphan tool"
    assert any("[截断标注]" in str(getattr(m, "content", "")) for m in sess.messages)

    text = result.final_answer or ""
    assert "接续" in text
    assert "未宣称完成" in text or "不宣称完成" in text


def test_stream_error_continuation_attaches_with_claim_and_resumes(tmp_path):
    """真实队列接续（非仅写交接）：受管签发凭据 → 新 generation 接续并完成。"""

    from llm_loop.core.trace_leak.ingress_token import issue_ingress

    store_ep = EpisodeStore(tmp_path / "episodes")
    engine, tool, _llm, store, _actions = _engine(
        tmp_path,
        [
            _complete_declaration(),
            _stream_failure(),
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
    assert payload["truncation"]["scope"] == "stream_error_partial"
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
    assert again["reason"] == "handoff_already_attached"


def test_incomplete_tool_draft_is_evidence_only_and_never_dispatched(tmp_path):
    """部分未完成工具：草稿仅存证、永不派发；接续前对账（无未回执声明）。"""

    from llm_loop.core.trace_leak.ingress_token import issue_ingress

    store_ep = EpisodeStore(tmp_path / "episodes")
    drafts = [
        {
            "index": 0,
            "id": "call_1",
            "name": "read_file",
            "arguments_raw": '{"pa',
            "complete": False,
        }
    ]
    engine, tool, _llm, store, _actions = _engine(
        tmp_path,
        [
            _stream_failure(partial="", drafts=drafts),
            LLMResponse(content="接续后完成", tool_calls=[], provider="fake"),
        ],
        episode_store=store_ep,
    )
    sid = engine.session.create()
    token = issue_ingress("web")
    engine.run(sid, "任务", ingress=token)

    assert tool.calls == [], "不完整工具草稿永不派发"
    fact = store.events_of("llm.truncation_partial")[0].payload
    assert fact["declared_count"] == 0, "草稿不得进入历史声明（不造 orphan tool）"
    assert fact["evidence_tool_draft_count"] == 1
    assert fact["evidence_tool_draft_names"] == ["read_file"]
    artifact = store_ep._load_truncated_artifact(sid, fact["artifact_ref"])
    assert artifact["tool_call_drafts"][0]["arguments_raw"] == '{"pa'

    declared, receipts, _sess = _declared_vs_receipts(engine, sid)
    assert declared == receipts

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
        "继续",
        ingress=token,
        user_metadata={
            claim_mod.CLAIM_META_KEY: issued["claim"],
            "human_turn_queue_id": "op-1",
        },
    )
    assert "接续后完成" in (result.final_answer or "")
    assert tool.calls == [], "接续不得盲目重做未结算草稿"


def test_zero_output_stream_error_writes_no_continuation(tmp_path):
    """零输出：无精确源可接续 → fail-closed，不写事实、不写交接。"""

    from llm_loop.core.trace_leak.ingress_token import issue_ingress

    engine, _tool, _llm, store, _actions = _engine(
        tmp_path, [_stream_failure(partial="")], episode_store=EpisodeStore(tmp_path / "episodes")
    )
    sid = engine.session.create()
    token = issue_ingress("web")
    engine.run(sid, "任务", ingress=token)

    assert store.events_of("llm.truncation_partial") == []
    assert store.events_of(yield_mod.EVENT_TYPE) == []


def test_explicit_permanent_stream_error_writes_no_handoff(tmp_path):
    """明确永久（请求错误）反例：不重试、不写可接续交接。"""

    from llm_loop.core.trace_leak.ingress_token import issue_ingress

    engine, _tool, _llm, store, _actions = _engine(
        tmp_path,
        [_stream_failure(code="invalid_request_error", message="bad request")],
        episode_store=EpisodeStore(tmp_path / "episodes"),
    )
    sid = engine.session.create()
    token = issue_ingress("web")
    engine.run(sid, "任务", ingress=token)

    assert store.events_of("llm.truncation_partial") == []
    assert store.events_of(yield_mod.EVENT_TYPE) == []


def test_repeated_stream_error_chain_is_bounded(tmp_path):
    """连续失败：同一无进展恢复链有界（第三次只写事实、不再写交接）。"""

    from llm_loop.core.trace_leak.ingress_token import issue_ingress

    engine, _tool, _llm, store, _actions = _engine(
        tmp_path,
        [_stream_failure(), _stream_failure(), _stream_failure()],
        episode_store=EpisodeStore(tmp_path / "episodes"),
    )
    sid = engine.session.create()
    token = issue_ingress("web")

    engine.run(sid, "任务", ingress=token)
    handoffs = store.events_of(yield_mod.EVENT_TYPE)
    assert len(handoffs) == 1
    first = yield_mod.issue_continuation_claim(
        engine, session_id=sid, handoff_seq=handoffs[0].seq,
        issuer="human_turn_queue", operation_id="op-1",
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
        engine, session_id=sid, handoff_seq=handoffs[-1].seq,
        issuer="human_turn_queue", operation_id="op-2",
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
    assert len(store.events_of(yield_mod.EVENT_TYPE)) == 2, "连续失败必须有界"
    text = third.final_answer or ""
    assert "上限" in text or "有界" in text


def test_restart_does_not_reset_stream_error_chain_bound(tmp_path):
    """重启：durable 事实跨进程保留 → 同链计数不因重启归零。"""

    from llm_loop.core.trace_leak.ingress_token import issue_ingress

    store_ep = EpisodeStore(tmp_path / "episodes")
    store = _Store()
    engine, _tool, _llm, _store, _actions = _engine(
        tmp_path, [_stream_failure(), _stream_failure()], episode_store=store_ep, store=store
    )
    sid = engine.session.create()
    token = issue_ingress("web")
    engine.run(sid, "任务", ingress=token)
    handoffs = store.events_of(yield_mod.EVENT_TYPE)
    assert len(handoffs) == 1
    first = yield_mod.issue_continuation_claim(
        engine, session_id=sid, handoff_seq=handoffs[0].seq,
        issuer="human_turn_queue", operation_id="op-1",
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
        engine, session_id=sid, handoff_seq=handoffs[-1].seq,
        issuer="human_turn_queue", operation_id="op-2",
    )
    assert second["issued"] is True, second

    # 新进程：同一 durable 事件流 + 同一会话目录
    engine_b, _tool_b, _llm_b, _store_b, _actions_b = _engine(
        tmp_path, [_stream_failure()], episode_store=store_ep, store=store
    )
    third = engine_b.run(
        sid,
        "继续",
        ingress=token,
        user_metadata={
            claim_mod.CLAIM_META_KEY: second["claim"],
            "human_turn_queue_id": "op-2",
        },
    )
    assert len(store.events_of(yield_mod.EVENT_TYPE)) == 2, "重启不得重置同链有界保护"
    text = third.final_answer or ""
    assert "上限" in text or "有界" in text


def test_unsettled_tool_side_effect_blocks_continuation(tmp_path):
    """未结算工具先对账：副作用结果未知 → 不得接续（不盲目重做）。"""

    from llm_loop.core.trace_leak.ingress_token import issue_ingress

    engine, _tool, _llm, store, actions = _engine(
        tmp_path, [_stream_failure()], episode_store=EpisodeStore(tmp_path / "episodes")
    )
    sid = engine.session.create()
    token = issue_ingress("web")
    engine.run(sid, "任务", ingress=token)
    handoffs = store.events_of(yield_mod.EVENT_TYPE)
    assert len(handoffs) == 1

    store.append(sid, "tool.execution.started", {"execution_id": "exec-unsettled"})
    issued = yield_mod.issue_continuation_claim(
        engine, session_id=sid, handoff_seq=handoffs[0].seq,
        issuer="human_turn_queue", operation_id="op-1",
    )
    assert issued["issued"] is True, issued

    with contextlib.suppress(Exception):
        engine.run(
            sid,
            "继续",
            ingress=token,
            user_metadata={
                claim_mod.CLAIM_META_KEY: issued["claim"],
                "human_turn_queue_id": "op-1",
            },
        )
    assert store.events_of(yield_mod.CONTINUATION_EVENT) == []
    holds = [
        a for a in actions if len(a) >= 3 and a[0] == "run.yield" and a[1] == "continuation_hold"
    ]
    assert any("unsettled_side_effects" in str(a[2]) for a in holds), holds
