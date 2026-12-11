"""V12-P0-529-D: 通用过载恢复（HTTP 529/503/429 整响应级拒绝）协议级回归.

真实缺陷（只读证据）: 2026-12-04 18:22 B 事件
data/event_logs/edb5895a-15dd-4903-bba6-4b9850b0ccd5/2.jsonl seq 4130-4137
——第 47 轮 provider.transport.opened(primary) → provider.transport.settled
(outcome=error, status_code=529) → provider.call.settled(error) → llm.interrupted
(reason=llm_error) → run.end(reason=llm_error, run_incomplete=true)：
**零原模型重试**。既有原地有界重试仅覆盖 GLM 族 429+1305。

不变量:
- 仅「可证实输出前」的整响应级拒绝（_raise_for_status 在响应头检查时抛出，
  必然先于任何输出/工具）才允许原地有界重试；流内 2xx error 事件
  （LLMStreamProviderError，部分输出已产生）绝不重试；
- 仅 429/503/529；永久配额/鉴权/请求错误/模型权限一律不重试（fail-closed）；
- 同模型同 payload（wire 请求逐字节一致），不静默切换模型、不重放工具；
- 尊重 Retry-After（不早发）、有界退避+jitter、跨尝试总截止、Stop/取消优先；
- 畸形 Retry-After fail-closed；overload_retry_max=0 保持单次请求合同；
- 耗尽时保留真实 HTTP 拒绝（状态/业务码/原文），不伪造成功、不重放副作用。
跨 run 持久等待/接续属 B 批 overload_handoff（见交接需求），本文件不覆盖。
"""
import json
from threading import Event
from typing import TypedDict, Unpack
from unittest import mock

import httpx
import pytest

from llm_loop.core.run_context import child_cancel_event, current_wait_cancel_check
from llm_loop.llm.client import LLMClient, ProviderRetryInfo
from llm_loop.llm.errors import (
    LLMHTTPError,
    LLMNetworkError,
    LLMStreamProviderError,
    is_recoverable_overload_http_rejection,
)

_MESSAGES = [{"role": "user", "content": "task"}]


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


class _PartialOverloadStream(_StreamCtx):
    """已投递部分正文后才在流内报过载（HTTP 2xx + error 事件）——不可重试."""

    def __init__(self, code: str = "overloaded_error") -> None:
        super().__init__([])

    def iter_lines(self):
        yield 'data: {"choices": [{"delta": {"content": "部分"}}]}'
        raise LLMStreamProviderError(
            "SSE 流内错误（HTTP 200 码=overloaded_error）: 过载",
            status_code=200,
            provider_code="overloaded_error",
            body='{"error":{"code":"overloaded_error"}}',
            provider="minimax",
            partial_chars=2,
        )


_SUCCESS_LINES = [
    'data: {"model": "MiniMax-M4", "choices": [{"delta": {"content": "已恢复"}}]}',
    'data: {"choices": [{"delta": {}, "finish_reason": "stop"}]}',
    "data: [DONE]",
]


class _ClientOverrides(TypedDict, total=False):
    """``_client`` 可覆盖的构造字段（类型与 LLMClient 声明面逐一对应）."""

    api_key: str
    base_url: str
    model: str
    timeout_s: float
    provider: str
    overload_retry_max: int | None


def _client(**overrides: Unpack[_ClientOverrides]) -> LLMClient:
    kwargs: _ClientOverrides = {
        "api_key": "k",
        "base_url": "https://fake.local/v1",
        "model": "MiniMax-M4",
        "timeout_s": 10.0,
        "provider": "minimax",
    }
    kwargs.update(overrides)
    return LLMClient(**kwargs)


def _drain(client: LLMClient):
    facts: list[ProviderRetryInfo] = []
    texts: list[str] = []
    for delta in client.chat_stream(_MESSAGES, []):
        if delta.provider_retry is not None:
            facts.append(delta.provider_retry)
        if delta.text:
            texts.append(delta.text)
    return facts, "".join(texts)


# ── 正例：529/503/429 输出前拒绝 → 同模型同 payload 有界重试 ────────────────


@pytest.mark.parametrize("status", [529, 503, 429])
def test_pre_output_overload_rejection_retries_same_payload_then_succeeds(status):
    clock = _FakeClock()
    with mock.patch("httpx.Client") as client_cls, mock.patch(
        "llm_loop.llm.client.time", clock
    ):
        stream = client_cls.return_value.stream
        stream.side_effect = [_RejectResponse(status), _StreamCtx(_SUCCESS_LINES)]
        facts, text = _drain(_client())
    assert text == "已恢复"
    assert stream.call_count == 2
    # 同模型同 payload：wire 请求逐字节一致（不静默切模型、不重放工具）
    assert stream.call_args_list[0] == stream.call_args_list[1]
    assert len(clock.sleeps) >= 1
    assert [f.reason for f in facts] == ["busy"]


def test_generic_429_rate_limit_is_recovered_for_non_glm_provider():
    """非 GLM 族 429（无 1305 业务码）此前零重试；现按限流可等待恢复."""
    clock = _FakeClock()
    with mock.patch("httpx.Client") as client_cls, mock.patch(
        "llm_loop.llm.client.time", clock
    ):
        stream = client_cls.return_value.stream
        stream.side_effect = [
            _RejectResponse(429, code=None),
            _StreamCtx(_SUCCESS_LINES),
        ]
        _facts, text = _drain(_client())
    assert text == "已恢复"
    assert stream.call_count == 2


def test_request_and_actual_model_facts_are_preserved_across_retry():
    """请求模型不变；实际（provider 自报）模型如实回执，不用请求值回填."""
    clock = _FakeClock()
    with mock.patch("httpx.Client") as client_cls, mock.patch(
        "llm_loop.llm.client.time", clock
    ):
        stream = client_cls.return_value.stream
        stream.side_effect = [_RejectResponse(529), _StreamCtx(_SUCCESS_LINES)]
        gen = _client().chat_stream(_MESSAGES, [])
        resp = None
        while True:
            try:
                next(gen)
            except StopIteration as stop:
                resp = stop.value
                break
    assert resp is not None
    assert resp.observed_model == "MiniMax-M4"
    for call in stream.call_args_list:
        assert call.kwargs["json"]["model"] == "MiniMax-M4"


# ── 连续过载：等待有界、耗尽保留真实拒绝 ────────────────────────────────────


def test_continuous_overload_exhausts_bounded_and_preserves_real_rejection():
    clock = _FakeClock()
    with mock.patch("httpx.Client") as client_cls, mock.patch(
        "llm_loop.llm.client.time", clock
    ):
        stream = client_cls.return_value.stream
        stream.side_effect = [_RejectResponse(529) for _ in range(6)]
        with pytest.raises(LLMHTTPError) as exc_info:
            _drain(_client())
    exc = exc_info.value
    assert exc.status_code == 529  # 真实拒绝如实上抛，不伪造成功
    assert "upstream overloaded" in str(exc)
    assert stream.call_count == 3  # 1 + 2 次有界重试
    assert (
        stream.call_args_list[0] == stream.call_args_list[1] == stream.call_args_list[2]
    )
    assert 2.0 <= sum(clock.sleeps) < 5.0  # 1s→2s + jitter，有界不紧密轮询


def test_overload_retry_max_zero_keeps_single_bounded_request():
    """严格锁定/探测合同：显式禁用 → 单次物理请求，零等待."""
    clock = _FakeClock()
    with mock.patch("httpx.Client") as client_cls, mock.patch(
        "llm_loop.llm.client.time", clock
    ):
        stream = client_cls.return_value.stream
        stream.side_effect = [_RejectResponse(529)]
        with pytest.raises(LLMHTTPError):
            _drain(_client(overload_retry_max=0))
    assert stream.call_count == 1
    assert clock.sleeps == []


# ── Retry-After：尊重等待窗口，绝不早发 ─────────────────────────────────────


def test_retry_after_window_is_respected_before_next_attempt():
    clock = _FakeClock()
    with mock.patch("httpx.Client") as client_cls, mock.patch(
        "llm_loop.llm.client.time", clock
    ):
        stream = client_cls.return_value.stream
        stream.side_effect = [
            _RejectResponse(529, retry_after="3"),
            _StreamCtx(_SUCCESS_LINES),
        ]
        _facts, text = _drain(_client())
    assert text == "已恢复"
    assert stream.call_count == 2
    assert abs(sum(clock.sleeps) - 3.0) < 0.01


def test_retry_after_beyond_cap_gives_up_without_early_send():
    clock = _FakeClock()
    with mock.patch("httpx.Client") as client_cls, mock.patch(
        "llm_loop.llm.client.time", clock
    ):
        stream = client_cls.return_value.stream
        stream.side_effect = [_RejectResponse(529, retry_after="1800")]
        with pytest.raises(LLMHTTPError) as exc_info:
            _drain(_client())
    assert exc_info.value.retry_after_seconds == 1800.0
    assert stream.call_count == 1  # 长等待窗口：交由 B 批持久等待，不在本轮早发
    assert clock.sleeps == []
    assert clock.now == 1000.0


def test_non_finite_retry_after_fails_closed_and_keeps_real_rejection():
    clock = _FakeClock()
    with mock.patch("httpx.Client") as client_cls, mock.patch(
        "llm_loop.llm.client.time", clock
    ):
        stream = client_cls.return_value.stream
        stream.side_effect = [_RejectResponse(529, retry_after="inf")]
        with pytest.raises(LLMHTTPError) as exc_info:
            _drain(_client())
    assert exc_info.value.status_code == 529
    assert stream.call_count == 1
    assert clock.sleeps == []


# ── 取消 / 撤销：等待中立即放弃，保留真实拒绝与既有进度 ─────────────────────


@pytest.mark.parametrize("source", ["run", "child"])
def test_stop_during_backoff_abandons_with_real_rejection(source):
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
            it = _client().chat_stream(_MESSAGES, [])
            first = next(it)
            assert first.provider_retry is not None
            stopped.set()
            with pytest.raises(LLMHTTPError):
                next(it)
        assert stream.call_count == 1
        assert clock.sleeps
    finally:
        current_wait_cancel_check.reset(token_run)
        child_cancel_event.reset(token_child)


# ── 负例：永久配额 / 鉴权 / 请求错误 / 模型权限 / 未知副作用 ────────────────


@pytest.mark.parametrize(
    "status,body",
    [
        (403, {"error": {"type": "access_terminated_error", "message": "quota"}}),
        (429, {"error": {"type": "access_terminated_error", "message": "quota"}}),
        (429, {"error": {"type": "insufficient_quota", "message": "exceeded quota"}}),
        (503, {"error": {"message": "billing cycle exhausted, quota=0"}}),
        (401, {"error": {"message": "invalid api key"}}),
        (400, {"error": {"message": "invalid request"}}),
        (404, {"error": {"message": "model not found"}}),
        (422, {"error": {"message": "unprocessable"}}),
    ],
)
def test_permanent_or_non_overload_rejections_are_never_retried(status, body):
    clock = _FakeClock()
    with mock.patch("httpx.Client") as client_cls, mock.patch(
        "llm_loop.llm.client.time", clock
    ):
        stream = client_cls.return_value.stream
        stream.side_effect = [_RejectResponse(status, body=body)]
        with pytest.raises(LLMHTTPError):
            _drain(_client())
    assert stream.call_count == 1
    assert clock.sleeps == []


@pytest.mark.parametrize("code", ["1310", "1311", "1113"])
def test_glm_permanent_business_codes_are_never_retried(code):
    """周期配额/模型权限/账户欠费：等待不可恢复，fail-closed 不重试."""
    clock = _FakeClock()
    with mock.patch("httpx.Client") as client_cls, mock.patch(
        "llm_loop.llm.client.time", clock
    ):
        stream = client_cls.return_value.stream
        stream.side_effect = [_RejectResponse(429, code=code)]
        with pytest.raises(LLMHTTPError):
            _drain(_client(provider="glm"))
    assert stream.call_count == 1
    assert clock.sleeps == []


@pytest.mark.parametrize("code", ["1302", "1305"])
def test_glm_transient_business_codes_stay_recoverable(code):
    clock = _FakeClock()
    with mock.patch("httpx.Client") as client_cls, mock.patch(
        "llm_loop.llm.client.time", clock
    ):
        stream = client_cls.return_value.stream
        stream.side_effect = [
            _RejectResponse(429, code=code),
            _StreamCtx(_SUCCESS_LINES),
        ]
        _facts, text = _drain(_client(provider="glm"))
    assert text == "已恢复"
    assert stream.call_count == 2


def test_instream_overload_with_partial_output_is_never_replayed():
    """未知/部分副作用：已投递输出后绝不重放（不重复工具、不重复展示）."""
    clock = _FakeClock()
    with mock.patch("httpx.Client") as client_cls, mock.patch(
        "llm_loop.llm.client.time", clock
    ):
        stream = client_cls.return_value.stream
        stream.side_effect = [_PartialOverloadStream()]
        with pytest.raises(LLMStreamProviderError):
            _drain(_client())
    assert stream.call_count == 1
    assert clock.sleeps == []


def test_mixed_overload_and_disconnect_stays_within_shared_attempt_cap():
    clock = _FakeClock()
    with mock.patch("httpx.Client") as client_cls, mock.patch(
        "llm_loop.llm.client.time", clock
    ):
        stream = client_cls.return_value.stream
        stream.side_effect = [
            _RejectResponse(529),
            _RejectResponse(529),
            httpx.RemoteProtocolError("closed"),
        ]
        with pytest.raises(LLMNetworkError):
            _drain(_client())
    assert stream.call_count == 3  # 混合失败同样收敛在总尝试上限内


# ── 谓词精确性 ──────────────────────────────────────────────────────────────


def test_predicate_exactness():
    for status in (429, 503, 529):
        assert is_recoverable_overload_http_rejection(
            LLMHTTPError("x", status_code=status, provider="minimax")
        )
    # 流内错误（部分输出）永不重试
    assert not is_recoverable_overload_http_rejection(
        LLMStreamProviderError(
            "x", status_code=200, provider="minimax", provider_code="overloaded_error"
        )
    )
    # 非过载状态
    for status in (400, 401, 403, 404, 422, 500, 502, 504):
        assert not is_recoverable_overload_http_rejection(
            LLMHTTPError("x", status_code=status, provider="minimax")
        ), status
    # 永久配额
    assert not is_recoverable_overload_http_rejection(
        LLMHTTPError(
            "x", status_code=429, provider="minimax",
            body='{"error":{"type":"insufficient_quota"}}',
        )
    )
    # GLM 永久业务码
    for code in ("1310", "1311", "1113"):
        assert not is_recoverable_overload_http_rejection(
            LLMHTTPError("x", status_code=429, provider="glm", provider_code=code)
        ), code
    # GLM 瞬时业务码
    for code in ("1302", "1305"):
        assert is_recoverable_overload_http_rejection(
            LLMHTTPError("x", status_code=429, provider="glm", provider_code=code)
        ), code
    # 非 LLMHTTPError 一律不重试
    assert not is_recoverable_overload_http_rejection(httpx.ReadTimeout("slow"))
    assert not is_recoverable_overload_http_rejection(ValueError("x"))
