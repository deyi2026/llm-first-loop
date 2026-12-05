"""V12-P0-529-D3: 过载有界重试的协议级覆盖（anthropic / google）与耗尽事实标注.

事故事实（只读证据，已核）: data/event_logs/edb5895a-15dd-4903-bba6-4b9850b0ccd5/
2.jsonl seq 4130-4137 —— 第 47 轮 provider.transport.opened 的 prepared.controls 记录
``wire_protocol="openai"`` / ``representation="openai-json"``（provider=minimax,
model=MiniMax-M4），随后 provider.transport.settled(outcome=error, status_code=529,
error_type=LLMHTTPError) → llm.interrupted(llm_error) → run.end(llm_error)：零原模型重试。
D2 已把有界骨架接到 _stream_openai；本文件把同一策略覆盖到其余受影响云端协议
（anthropic / google），并锁定「耗尽事实」标注——engine 侧交接判定的唯一事实源。

不变量（与 _stream_openai 同一策略，不叠加、不重复）:
- 仅整响应级拒绝（_raise_for_status，早于任何输出）可重试；流内 2xx error 事件
  （LLMStreamProviderError，部分输出已产生）绝不重试；
- 仅 429/503/529；永久配额/鉴权/请求错误/模型权限 fail-closed 不重试；
- 同模型同 payload；有界退避+jitter；尊重 Retry-After 不早发；跨尝试总截止；
  Stop/取消优先；overload_retry_max=0 保持单次请求合同；
- 物理请求数恒不超过 1 + overload_retry_max（协议路径不得叠加第二层重试）；
- 耗尽 / 不早发 / 畸形 Retry-After → 异常携带 overload_exhausted=True +
  overload_attempts + overload_abort_reason；取消 → overload_exhausted=False；
- lms-chat（本地单租户端点，无过载语义）不在本轮范围：单次请求合同不变。
"""
import json
from threading import Event
from typing import Protocol, TypedDict, runtime_checkable
from unittest import mock

import pytest

from llm_loop.core.run_context import child_cancel_event, current_wait_cancel_check
from llm_loop.llm.client import LLMClient, ProviderRetryInfo
from llm_loop.llm.errors import LLMHTTPError, LLMStreamProviderError

_MESSAGES = [{"role": "user", "content": "task"}]

_ANTHROPIC_SUCCESS = [
    'data: {"type": "message_start", "message": {"model": "claude-x", '
    '"usage": {"input_tokens": 10, "output_tokens": 0}}}',
    'data: {"type": "content_block_delta", "index": 0, '
    '"delta": {"type": "text_delta", "text": "已恢复"}}',
    'data: {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, '
    '"usage": {"output_tokens": 5}}',
]
_GOOGLE_SUCCESS = [
    'data: {"modelVersion": "gemini-x", "candidates": '
    '[{"content": {"parts": [{"text": "已恢复"}]}}]}',
    'data: {"candidates": [{"finishReason": "STOP"}], '
    '"usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 5}}',
]
_OPENAI_SUCCESS = [
    'data: {"model": "MiniMax-M4", "choices": [{"delta": {"content": "已恢复"}}]}',
    'data: {"choices": [{"delta": {}, "finish_reason": "stop"}]}',
    "data: [DONE]",
]
_LMS_SUCCESS = [
    'data: {"type": "message.delta", "content": "已恢复"}',
    'data: {"type": "chat.end", "result": {"stats": {"input_tokens": 3, "total_output_tokens": 4}}}',
]

_WIRE_SUCCESS = {
    "openai": _OPENAI_SUCCESS,
    "anthropic": _ANTHROPIC_SUCCESS,
    "google": _GOOGLE_SUCCESS,
}
_CLOUD_WIRES = ("openai", "anthropic", "google")


class _OverloadFacts(TypedDict):
    """V12-529-D4 权威每请求事实（键集与 client._overload_exhaustion_facts 一致）."""

    provider: str
    model: str
    wire_protocol: str
    physical_attempts: int
    overload_retries_used: int
    overload_retry_max: int
    attempt_cap: int
    output_seen: bool
    output_seen_source: str
    output_budget: dict[str, object] | None


@runtime_checkable
class _OverloadExhaustion(Protocol):
    """真实拒绝上由 client._note_overload_exhaustion 挂载的过载耗尽事实.

    src 的 LLMHTTPError 未声明这些属性（属 src 类型面，本文件只读），此处按运行期
    实际赋值声明；用 isinstance 做真实收窄——属性缺失即断言失败，不静默取默认值。
    """

    overload_attempts: int
    overload_abort_reason: str
    overload_exhausted: bool
    overload_facts: _OverloadFacts


class _FakeClock:
    """client.time 替身：sleep 推进 monotonic——确定性、零真实等待。"""

    def __init__(self, start: float = 1000.0) -> None:
        self.now = float(start)
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds

    def time(self) -> float:
        return self.now


class _RejectResponse:
    """整响应级 HTTP 拒绝（在 _raise_for_status 抛出，必然先于任何输出）."""

    def __init__(
        self,
        status: int = 529,
        *,
        code: str | None = None,
        retry_after: str | None = None,
        body: dict | None = None,
    ) -> None:
        self.status_code = status
        self.reason_phrase = "Overloaded"
        self.headers: dict[str, str] = {}
        if retry_after is not None:
            self.headers["Retry-After"] = retry_after
        if body is None:
            error: dict = {"error": {"message": "upstream overloaded"}}
            if code is not None:
                error["error"]["code"] = code
        else:
            error = body
        self._body = json.dumps(error, ensure_ascii=False).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self) -> bytes:
        return self._body

    def iter_lines(self):
        yield from ()


class _StreamCtx:
    """200 成功流."""

    def __init__(self, lines: list[str]) -> None:
        self.status_code = 200
        self.reason_phrase = "OK"
        self.headers: dict[str, str] = {}
        self._lines = lines

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def iter_lines(self):
        yield from self._lines

    def read(self) -> bytes:
        return b""


def _client(wire: str = "openai", *, overload_retry_max: int | None = None) -> LLMClient:
    """测试用 client；overload_retry_max 省略与显式 None 等价（dataclass 默认值）."""
    return LLMClient(
        api_key="k",
        base_url="https://fake.local/v1",
        model="claude-x" if wire == "anthropic" else "gemini-x" if wire == "google" else "MiniMax-M4",
        timeout_s=10.0,
        provider="minimax",
        wire_protocol=wire,
        overload_retry_max=overload_retry_max,
    )


def _drain(client: LLMClient):
    facts: list[ProviderRetryInfo] = []
    texts: list[str] = []
    for delta in client.chat_stream(_MESSAGES, []):
        if delta.provider_retry is not None:
            facts.append(delta.provider_retry)
        if delta.text:
            texts.append(delta.text)
    return facts, "".join(texts)


# ── 正例：三种云端协议的输出前过载拒绝 → 同模型同 payload 有界重试 ──────────


@pytest.mark.parametrize("wire", _CLOUD_WIRES)
@pytest.mark.parametrize("status", [529, 503, 429])
def test_pre_output_overload_rejection_retries_same_payload_then_succeeds(wire, status):
    clock = _FakeClock()
    with mock.patch("httpx.Client") as client_cls, mock.patch(
        "llm_loop.llm.client.time", clock
    ):
        stream = client_cls.return_value.stream
        stream.side_effect = [
            _RejectResponse(status),
            _StreamCtx(_WIRE_SUCCESS[wire]),
        ]
        facts, text = _drain(_client(wire))
    assert text == "已恢复"
    assert stream.call_count == 2
    # 同模型同 payload：wire 请求逐字节一致（不静默切模型、不重放工具）
    assert stream.call_args_list[0] == stream.call_args_list[1]
    assert len(clock.sleeps) >= 1
    assert [f.reason for f in facts] == ["busy"]


# ── 耗尽：有界、保留真实拒绝、携带耗尽事实 ──────────────────────────────────


@pytest.mark.parametrize("wire", _CLOUD_WIRES)
def test_continuous_overload_exhausts_bounded_with_facts(wire):
    clock = _FakeClock()
    with mock.patch("httpx.Client") as client_cls, mock.patch(
        "llm_loop.llm.client.time", clock
    ):
        stream = client_cls.return_value.stream
        stream.side_effect = [_RejectResponse(529) for _ in range(6)]
        with pytest.raises(LLMHTTPError) as exc_info:
            _drain(_client(wire))
    exc = exc_info.value
    assert exc.status_code == 529  # 真实拒绝如实上抛，不伪造成功
    assert "upstream overloaded" in str(exc)
    assert stream.call_count == 3  # 1 + 2 次有界重试；协议路径不叠加第二层
    assert stream.call_args_list[0] == stream.call_args_list[1] == stream.call_args_list[2]
    assert 2.0 <= sum(clock.sleeps) < 5.0  # 1s→2s + jitter，有界不紧密轮询
    assert isinstance(exc, _OverloadExhaustion)
    assert exc.overload_exhausted is True
    assert exc.overload_attempts == 2
    assert exc.overload_abort_reason == "exhausted"


@pytest.mark.parametrize("wire", _CLOUD_WIRES)
def test_overload_retry_max_zero_keeps_single_bounded_request(wire):
    clock = _FakeClock()
    with mock.patch("httpx.Client") as client_cls, mock.patch(
        "llm_loop.llm.client.time", clock
    ):
        stream = client_cls.return_value.stream
        stream.side_effect = [_RejectResponse(529)]
        with pytest.raises(LLMHTTPError) as exc_info:
            _drain(_client(wire, overload_retry_max=0))
    exc = exc_info.value
    assert stream.call_count == 1
    assert clock.sleeps == []
    assert isinstance(exc, _OverloadExhaustion)
    assert exc.overload_exhausted is True
    assert exc.overload_attempts == 0


# ── Retry-After：尊重等待窗口，绝不早发 ─────────────────────────────────────


@pytest.mark.parametrize("wire", _CLOUD_WIRES)
def test_retry_after_beyond_cap_gives_up_without_early_send(wire):
    clock = _FakeClock()
    with mock.patch("httpx.Client") as client_cls, mock.patch(
        "llm_loop.llm.client.time", clock
    ):
        stream = client_cls.return_value.stream
        stream.side_effect = [_RejectResponse(529, retry_after="1800")]
        with pytest.raises(LLMHTTPError) as exc_info:
            _drain(_client(wire))
    exc = exc_info.value
    assert exc.retry_after_seconds == 1800.0
    assert stream.call_count == 1  # 长等待窗口：不早发（持久等待属 B 批交接）
    assert clock.sleeps == []
    assert clock.now == 1000.0
    assert isinstance(exc, _OverloadExhaustion)
    assert exc.overload_exhausted is True
    assert exc.overload_abort_reason == "wait_cap"


@pytest.mark.parametrize("wire", _CLOUD_WIRES)
def test_non_finite_retry_after_fails_closed_and_keeps_real_rejection(wire):
    clock = _FakeClock()
    with mock.patch("httpx.Client") as client_cls, mock.patch(
        "llm_loop.llm.client.time", clock
    ):
        stream = client_cls.return_value.stream
        stream.side_effect = [_RejectResponse(529, retry_after="inf")]
        with pytest.raises(LLMHTTPError) as exc_info:
            _drain(_client(wire))
    exc = exc_info.value
    assert exc.status_code == 529
    assert stream.call_count == 1
    assert clock.sleeps == []
    assert isinstance(exc, _OverloadExhaustion)
    assert exc.overload_exhausted is True
    assert exc.overload_abort_reason == "malformed_retry_after"


# ── 取消 / 撤销：等待中立即放弃，且不得被登记为可恢复耗尽 ───────────────────


@pytest.mark.parametrize("wire", _CLOUD_WIRES)
@pytest.mark.parametrize("source", ["run", "child"])
def test_stop_during_backoff_abandons_without_exhaustion_facts(wire, source):
    clock = _FakeClock()
    stopped = Event()

    def checker():
        return len(clock.sleeps) >= 1 if source == "run" else False

    token_run = current_wait_cancel_check.set(checker)
    token_child = child_cancel_event.set(stopped if source == "child" else None)
    try:
        with mock.patch("httpx.Client") as client_cls, mock.patch(
            "llm_loop.llm.client.time", clock
        ):
            stream = client_cls.return_value.stream
            stream.side_effect = [_RejectResponse(529)]
            it = _client(wire).chat_stream(_MESSAGES, [])
            first = next(it)
            assert first.provider_retry is not None
            stopped.set()
            with pytest.raises(LLMHTTPError) as exc_info:
                next(it)
        exc = exc_info.value
        assert stream.call_count == 1
        assert clock.sleeps
        assert isinstance(exc, _OverloadExhaustion)
        assert exc.overload_exhausted is False
        assert exc.overload_abort_reason == "cancelled"
    finally:
        current_wait_cancel_check.reset(token_run)
        child_cancel_event.reset(token_child)


# ── 负例：永久配额 / 鉴权 / 请求错误 / 模型权限 / 未知副作用 ────────────────


@pytest.mark.parametrize("wire", _CLOUD_WIRES)
@pytest.mark.parametrize(
    "status,body",
    [
        (403, {"error": {"type": "access_terminated_error", "message": "quota"}}),
        (429, {"error": {"type": "insufficient_quota", "message": "exceeded quota"}}),
        (503, {"error": {"message": "billing cycle exhausted, quota=0"}}),
        (401, {"error": {"message": "invalid api key"}}),
        (400, {"error": {"message": "invalid request"}}),
    ],
)
def test_permanent_or_non_overload_rejections_are_never_retried(wire, status, body):
    clock = _FakeClock()
    with mock.patch("httpx.Client") as client_cls, mock.patch(
        "llm_loop.llm.client.time", clock
    ):
        stream = client_cls.return_value.stream
        stream.side_effect = [_RejectResponse(status, body=body)]
        with pytest.raises(LLMHTTPError) as exc_info:
            _drain(_client(wire))
    assert stream.call_count == 1
    assert clock.sleeps == []
    # 非过载拒绝不携带耗尽事实（engine 不得据此登记交接）
    assert getattr(exc_info.value, "overload_exhausted", False) is False


@pytest.mark.parametrize("wire", ("anthropic", "google"))
def test_instream_overload_with_partial_output_is_never_replayed(wire):
    clock = _FakeClock()
    if wire == "anthropic":
        lines = [
            'data: {"type": "content_block_delta", "index": 0, '
            '"delta": {"type": "text_delta", "text": "部分"}}',
            'data: {"type": "error", "error": {"type": "overloaded_error", '
            '"message": "过载"}}',
        ]
    else:
        lines = [
            'data: {"candidates": [{"content": {"parts": [{"text": "部分"}]}}]}',
            'data: {"error": {"code": 529, "status": "UNAVAILABLE", "message": "过载"}}',
        ]
    with mock.patch("httpx.Client") as client_cls, mock.patch(
        "llm_loop.llm.client.time", clock
    ):
        stream = client_cls.return_value.stream
        stream.side_effect = [_StreamCtx(lines)]
        with pytest.raises(LLMStreamProviderError) as exc_info:
            _drain(_client(wire))
    assert stream.call_count == 1
    assert clock.sleeps == []
    assert getattr(exc_info.value, "overload_exhausted", False) is False


# ── 边界：lms-chat（本地单租户端点）不在过载重试范围 ────────────────────────


def test_lms_chat_keeps_single_request_contract():
    clock = _FakeClock()
    with mock.patch("httpx.Client") as client_cls, mock.patch(
        "llm_loop.llm.client.time", clock
    ):
        stream = client_cls.return_value.stream
        stream.side_effect = [_RejectResponse(503), _StreamCtx(_LMS_SUCCESS)]
        with pytest.raises(LLMHTTPError) as exc_info:
            _drain(_client("lms-chat"))
    assert stream.call_count == 1
    assert clock.sleeps == []
    assert getattr(exc_info.value, "overload_exhausted", False) is False


# ── V12-529-D4: 耗尽异常携带权威每请求事实（实际模型/协议/物理尝试/预算/输出前） ──


@pytest.mark.parametrize("wire", _CLOUD_WIRES)
def test_exhaustion_annotates_authoritative_request_facts(wire):
    clock = _FakeClock()
    with mock.patch("httpx.Client") as client_cls, mock.patch(
        "llm_loop.llm.client.time", clock
    ):
        stream = client_cls.return_value.stream
        stream.side_effect = [_RejectResponse(529) for _ in range(6)]
        with pytest.raises(LLMHTTPError) as exc_info:
            _drain(_client(wire))
    exc = exc_info.value
    assert isinstance(exc, _OverloadExhaustion)
    facts = exc.overload_facts
    # V12-D10：errors.LLMHTTPError 已如实声明 overload_facts 为 dict | None（生产侧只在
    # 真实拒绝上附加）；此处按真实收窄加强断言——缺失即失败，不静默取默认。
    assert isinstance(facts, dict)
    expected_model = (
        "claude-x" if wire == "anthropic" else "gemini-x" if wire == "google" else "MiniMax-M4"
    )
    assert facts["wire_protocol"] == wire
    assert facts["provider"] == "minimax"
    assert facts["model"] == expected_model
    assert facts["physical_attempts"] == 3  # 1 + 2 次有界重试 = 真实物理请求数
    assert facts["overload_retries_used"] == 2
    assert facts["overload_retry_max"] == 2
    assert facts["attempt_cap"] >= facts["physical_attempts"]
    assert facts["output_seen"] is False
    budget = facts["output_budget"]
    assert isinstance(budget, dict) and budget["output_budget_source"]
    if wire in ("anthropic", "google"):
        budget_tokens = budget["output_budget_tokens"]
        assert isinstance(budget_tokens, int)
        assert budget_tokens > 0
    blob = json.dumps(facts, ensure_ascii=False)
    assert "api_key" not in blob
    assert "upstream overloaded" not in blob  # 不携带响应体/消息正文


@pytest.mark.parametrize("wire", _CLOUD_WIRES)
def test_single_attempt_exhaustion_reports_one_physical_attempt(wire):
    clock = _FakeClock()
    with mock.patch("httpx.Client") as client_cls, mock.patch(
        "llm_loop.llm.client.time", clock
    ):
        stream = client_cls.return_value.stream
        stream.side_effect = [_RejectResponse(529)]
        with pytest.raises(LLMHTTPError) as exc_info:
            _drain(_client(wire, overload_retry_max=0))
    exc = exc_info.value
    assert isinstance(exc, _OverloadExhaustion)
    facts = exc.overload_facts
    assert isinstance(facts, dict)
    assert facts["physical_attempts"] == 1
    assert facts["overload_retries_used"] == 0
    assert facts["overload_retry_max"] == 0


@pytest.mark.parametrize("wire", _CLOUD_WIRES)
def test_cancelled_exhaustion_keeps_facts_but_is_not_exhausted(wire):
    clock = _FakeClock()
    stopped = Event()

    def checker():
        return len(clock.sleeps) >= 1

    token_run = current_wait_cancel_check.set(checker)
    token_child = child_cancel_event.set(stopped)
    try:
        with mock.patch("httpx.Client") as client_cls, mock.patch(
            "llm_loop.llm.client.time", clock
        ):
            stream = client_cls.return_value.stream
            stream.side_effect = [_RejectResponse(529)]
            it = _client(wire).chat_stream(_MESSAGES, [])
            first = next(it)
            assert first.provider_retry is not None
            stopped.set()
            with pytest.raises(LLMHTTPError) as exc_info:
                next(it)
        exc = exc_info.value
        assert isinstance(exc, _OverloadExhaustion)
        assert exc.overload_exhausted is False
        assert exc.overload_abort_reason == "cancelled"
        # 事实如实保留（物理尝试=1），但 engine 不得据此写权威可恢复事实
        cancelled_facts = exc.overload_facts
        assert isinstance(cancelled_facts, dict)
        assert cancelled_facts["physical_attempts"] == 1
    finally:
        current_wait_cancel_check.reset(token_run)
        child_cancel_event.reset(token_child)
