"""L02.1 每请求输出预算事实回归（V12-D-02 复核口径；零网络、零真实模型）.

口径（v1.2 §11.2 L02.1 + 复核 V12-D-02 第 2 项）:
- 预算解析必须吃每请求事实：物理窗口、本次输入占用、已声明能力/显式预算。
- 历史默认（非 operator 显式配置的全局 16000）不得作为普通任务硬边界发出。
- 窗口耗尽不得发越界请求：fail-closed，零 provider 调用。
- 预算与来源是每请求事实（随响应返回），不得以共享 client 属性代替并发请求事实。
"""

from __future__ import annotations

from typing import TypedDict
from unittest import mock

import pytest

from llm_loop.llm.client import LLMClient, LLMResponse
from llm_loop.llm.errors import LLMProjectionError
from llm_loop.llm.output_budget import (
    BLOCK_CONTEXT_EXHAUSTED,
    BOUND_CONTEXT_WINDOW,
    CONSERVATIVE_UNKNOWN_CAPABILITY_TOKENS,
    NOTE_HISTORICAL_DEFAULT_IGNORED,
    NOTE_WINDOW_UNVERIFIED,
    SOURCE_CLIENT_EXPLICIT,
    SOURCE_GLOBAL_DEFAULT,
    SOURCE_MODEL,
    SOURCE_MODEL_DEFAULT,
    SOURCE_UNKNOWN,
    OutputBudgetRequest,
)

_SSE_OK = [
    'data: {"choices": [{"delta": {"content": "ok"}}]}',
    'data: {"choices": [{"delta": {}, "finish_reason": "stop"}]}',
    "data: [DONE]",
]


class _ClientKwargs(TypedDict, total=False):
    """LLMClient 构造入参（仅本文件实际装配的字段；类型与 client 字段声明一致）."""

    api_key: str
    base_url: str
    model: str
    max_tokens: int
    max_tokens_source: str
    wire_protocol: str


class _FakeStreamCtx:
    def __init__(self, lines: list[str], status_code: int = 200, body: bytes = b"") -> None:
        self._lines = lines
        self.status_code = status_code
        self.reason_phrase = "OK"
        self._body = body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def iter_lines(self):
        yield from self._lines

    def read(self) -> bytes:
        return self._body


def _chat(
    client_kwargs: _ClientKwargs | None = None,
    *,
    budget_request: OutputBudgetRequest | None = None,
    messages: list[dict] | None = None,
    tools: list[dict] | None = None,
    lines: list[str] | None = None,
) -> tuple[LLMResponse | None, dict[str, object] | None, int, LLMClient, Exception | None]:
    """真实请求装配（mock httpx）：返回 (resp, payload, stream 调用次数, client, error).

    payload 断言不依赖响应解析：非 openai 协议用 openai SSE 行会在解析阶段失败，
    但请求装配（预算字段）已经发生且可核验。
    """
    kwargs: _ClientKwargs = {"api_key": "k", "base_url": "http://t/v1", "model": "m"}
    if client_kwargs is not None:
        kwargs.update(client_kwargs)
    with mock.patch("httpx.Client") as client_cls:
        client_cls.return_value.stream.return_value = _FakeStreamCtx(list(lines or _SSE_OK))
        client = LLMClient(**kwargs)
        resp: LLMResponse | None = None
        error: Exception | None = None
        try:
            resp = client.chat(
                messages=messages if messages is not None else [{"role": "user", "content": "hi"}],
                tools=tools if tools is not None else [],
                budget_request=budget_request,
            )
        except Exception as exc:  # noqa: BLE001 — 协议解析差异不影响 payload 断言
            error = exc
        calls = client_cls.return_value.stream.call_args_list
    payload: dict[str, object] | None = calls[0].kwargs["json"] if calls else None
    return resp, payload, len(calls), client, error


class TestHistoricalDefaultIsNotABoundary:
    def test_openai_omits_field_and_records_ignored_default(self):
        resp, payload, n, _client, error = _chat(
            {"max_tokens": 16000, "max_tokens_source": SOURCE_GLOBAL_DEFAULT}
        )
        assert error is None
        assert n >= 1
        assert payload is not None
        assert "max_tokens" not in payload, "历史默认不得作为硬边界发出"
        assert resp is not None
        budget = resp.output_budget
        assert budget is not None
        assert budget.value is None
        assert budget.source == SOURCE_MODEL_DEFAULT
        assert budget.explicit is False
        assert NOTE_HISTORICAL_DEFAULT_IGNORED in budget.notes
        assert budget.historical_default_value == 16000

    def test_required_field_protocol_uses_conservative_not_historical_default(self):
        for protocol in ("anthropic", "google"):
            _resp, payload, n, client, _error = _chat(
                {
                    "max_tokens": 16000,
                    "max_tokens_source": SOURCE_GLOBAL_DEFAULT,
                    "wire_protocol": protocol,
                }
            )
            assert n >= 1, f"{protocol}: 请求未进入传输"
            assert payload is not None, f"{protocol}: 请求体事实必须可核验"
            if protocol == "anthropic":
                value = payload["max_tokens"]
            else:
                generation_config = payload["generationConfig"]
                assert isinstance(generation_config, dict), f"{protocol}: 必填预算字段容器缺失"
                value = generation_config["maxOutputTokens"]
            assert value == CONSERVATIVE_UNKNOWN_CAPABILITY_TOKENS
            budget = client._resolved_output_budget(field_required=True)
            assert budget.source == SOURCE_UNKNOWN
            assert budget.explicit is False
            assert NOTE_HISTORICAL_DEFAULT_IGNORED in budget.notes


class TestExplicitBudgets:
    def test_client_explicit_budget_is_sent_and_labeled(self):
        resp, payload, _n, _client, error = _chat({"max_tokens": 8192})
        assert error is None
        assert payload is not None
        assert payload["max_tokens"] == 8192
        assert resp is not None
        budget = resp.output_budget
        assert budget is not None
        assert budget.source == SOURCE_CLIENT_EXPLICIT
        assert budget.explicit is True

    def test_registry_model_cap_is_explicit(self):
        resp, payload, _n, _client, error = _chat(
            {"max_tokens": 131072, "max_tokens_source": SOURCE_MODEL}
        )
        assert error is None
        assert payload is not None
        assert payload["max_tokens"] == 131072
        assert resp is not None
        budget = resp.output_budget
        assert budget is not None
        assert budget.source == SOURCE_MODEL
        assert budget.explicit is True

    def test_explicit_budget_clamped_by_remaining_window(self):
        resp, payload, _n, _client, error = _chat(
            {"max_tokens": 16000},
            budget_request=OutputBudgetRequest(context_window=10000, input_tokens=6000),
        )
        assert error is None
        assert payload is not None
        assert payload["max_tokens"] == 4000
        assert resp is not None
        budget = resp.output_budget
        assert budget is not None
        assert BOUND_CONTEXT_WINDOW in budget.bounded_by
        assert budget.explicit is True


class TestWindowFailClosed:
    def test_exhausted_window_blocks_before_transport(self):
        with mock.patch("httpx.Client") as client_cls:
            client_cls.return_value.stream.return_value = _FakeStreamCtx(list(_SSE_OK))
            client = LLMClient(api_key="k", base_url="http://t/v1", model="m", max_tokens=16000)
            with pytest.raises(LLMProjectionError) as exc:
                client.chat(
                    messages=[{"role": "user", "content": "hi"}],
                    tools=[],
                    budget_request=OutputBudgetRequest(context_window=1000, input_tokens=1200),
                )
        assert BLOCK_CONTEXT_EXHAUSTED in str(exc.value)
        assert BLOCK_CONTEXT_EXHAUSTED in tuple(getattr(exc.value, "violations", ()))

    def test_exhausted_window_sends_zero_provider_requests(self):
        with mock.patch("httpx.Client") as client_cls:
            client_cls.return_value.stream.return_value = _FakeStreamCtx(list(_SSE_OK))
            client = LLMClient(api_key="k", base_url="http://t/v1", model="m", max_tokens=16000)
            with pytest.raises(LLMProjectionError):
                client.chat(
                    messages=[{"role": "user", "content": "hi"}],
                    tools=[],
                    budget_request=OutputBudgetRequest(context_window=1000, input_tokens=1200),
                )
            assert client_cls.return_value.stream.call_count == 0

    def test_missing_window_facts_are_observable_not_blocking(self):
        resp, payload, n, _client, error = _chat({"max_tokens": 8192})
        assert error is None
        assert n >= 1
        assert payload is not None
        assert payload["max_tokens"] == 8192
        assert resp is not None
        budget = resp.output_budget
        assert budget is not None
        assert NOTE_WINDOW_UNVERIFIED in budget.notes

    def test_input_tokens_estimated_from_actual_payload(self):
        short = [{"role": "user", "content": "hi"}]
        long = [{"role": "user", "content": "x" * 4000}]
        request = OutputBudgetRequest(context_window=2000, chars_per_token=4.0)
        short_resp, short_payload, _n1, _c1, _e1 = _chat(
            {"max_tokens": 16000}, budget_request=request, messages=short
        )
        long_resp, long_payload, _n2, _c2, _e2 = _chat(
            {"max_tokens": 16000}, budget_request=request, messages=long
        )
        assert short_payload is not None and long_payload is not None
        short_tokens = short_payload["max_tokens"]
        long_tokens = long_payload["max_tokens"]
        assert isinstance(short_tokens, int) and isinstance(long_tokens, int)
        assert 0 < long_tokens < short_tokens <= 2000
        assert short_resp is not None and long_resp is not None
        short_budget = short_resp.output_budget
        long_budget = long_resp.output_budget
        assert short_budget is not None and long_budget is not None
        assert BOUND_CONTEXT_WINDOW in long_budget.bounded_by
        assert BOUND_CONTEXT_WINDOW in short_budget.bounded_by


class TestPerRequestFact:
    def test_budget_travels_with_each_response(self):
        with mock.patch("httpx.Client") as client_cls:
            client_cls.return_value.stream.return_value = _FakeStreamCtx(list(_SSE_OK))
            client = LLMClient(api_key="k", base_url="http://t/v1", model="m", max_tokens=16000)
            first = client.chat(
                messages=[{"role": "user", "content": "hi"}],
                tools=[],
                budget_request=OutputBudgetRequest(context_window=10000, input_tokens=6000),
            )
            second = client.chat(
                messages=[{"role": "user", "content": "hi"}],
                tools=[],
                budget_request=OutputBudgetRequest(context_window=100000, input_tokens=1000),
            )
        first_budget = first.output_budget
        second_budget = second.output_budget
        assert first_budget is not None and second_budget is not None
        assert first_budget.value == 4000
        assert second_budget.value == 16000
        assert first_budget is not second_budget

    def test_no_shared_last_output_budget_attribute(self):
        _resp, _payload, _n, client, _error = _chat({"max_tokens": 8192})
        assert not hasattr(client, "last_output_budget"), "预算事实不得落在共享 client 属性"
