"""L02.1 输出预算解析与来源标注回归（v1.2 §11.2；V12-D-02 复核口径；零网络）.

口径:
- 显式预算原样生效（受剩余物理窗口与费用上限约束），来源如实标注。
- 历史默认（非 operator 显式配置的全局值）不是预算来源，不得作为硬边界。
- 窗口耗尽 → blocked（调用方必须在进入传输前 fail-closed）。
- 窗口事实不足 → window_unverified（可观测，不做无依据判定）。
- 每请求事实由 engine 传入；来源标签贯通 registry/pool/config/factory。
"""

from __future__ import annotations

import json

from llm_loop.llm.output_budget import (
    BLOCK_CONTEXT_EXHAUSTED,
    BOUND_CONTEXT_WINDOW,
    BOUND_COST_CAP,
    CONSERVATIVE_UNKNOWN_CAPABILITY_TOKENS,
    NOTE_HISTORICAL_DEFAULT_IGNORED,
    NOTE_WINDOW_UNVERIFIED,
    SOURCE_CLIENT_EXPLICIT,
    SOURCE_DERIVED,
    SOURCE_GLOBAL_DEFAULT,
    SOURCE_MODEL,
    SOURCE_MODEL_DEFAULT,
    SOURCE_PROVIDER,
    SOURCE_UNKNOWN,
    estimate_input_tokens,
    resolve_output_budget,
)


class TestExplicitBudget:
    def test_explicit_value_and_source_preserved(self):
        budget = resolve_output_budget(
            explicit_value=8000, explicit_source=SOURCE_MODEL, explicit=True
        )
        assert (budget.value, budget.source, budget.explicit) == (8000, SOURCE_MODEL, True)

    def test_explicit_source_defaults_to_client_explicit(self):
        budget = resolve_output_budget(explicit_value=8000)
        assert budget.source == SOURCE_CLIENT_EXPLICIT
        assert budget.explicit is True

    def test_explicit_clamped_by_remaining_window(self):
        budget = resolve_output_budget(
            explicit_value=16000,
            explicit_source=SOURCE_PROVIDER,
            context_window=10000,
            input_tokens=6000,
        )
        assert budget.value == 4000
        assert budget.explicit is True
        assert BOUND_CONTEXT_WINDOW in budget.bounded_by

    def test_explicit_clamped_by_cost_cap(self):
        budget = resolve_output_budget(explicit_value=16000, cost_cap_tokens=2048)
        assert budget.value == 2048
        assert BOUND_COST_CAP in budget.bounded_by

    def test_invalid_explicit_value_is_not_explicit(self):
        for bad in (0, -1, True, "16000", None):
            budget = resolve_output_budget(explicit_value=bad, explicit=True)
            assert budget.explicit is False
            assert budget.source == SOURCE_MODEL_DEFAULT
            assert budget.value is None


class TestHistoricalDefaultIsNotABoundary:
    def test_optional_field_protocol_omits_and_records(self):
        budget = resolve_output_budget(
            explicit_value=None,
            explicit=False,
            historical_default_value=16000,
            field_required=False,
        )
        assert budget.value is None
        assert budget.source == SOURCE_MODEL_DEFAULT
        assert budget.explicit is False
        assert NOTE_HISTORICAL_DEFAULT_IGNORED in budget.notes
        assert budget.historical_default_value == 16000

    def test_required_field_protocol_uses_conservative_value(self):
        budget = resolve_output_budget(
            explicit_value=None,
            explicit=False,
            historical_default_value=16000,
            field_required=True,
        )
        assert budget.value == CONSERVATIVE_UNKNOWN_CAPABILITY_TOKENS
        assert budget.source == SOURCE_UNKNOWN
        assert budget.explicit is False
        assert NOTE_HISTORICAL_DEFAULT_IGNORED in budget.notes


class TestWindowFacts:
    def test_exhausted_window_is_blocked(self):
        budget = resolve_output_budget(
            explicit_value=16000, context_window=1000, input_tokens=1200
        )
        assert budget.blocked_reason == BLOCK_CONTEXT_EXHAUSTED
        assert budget.value is None
        assert BOUND_CONTEXT_WINDOW in budget.bounded_by

    def test_exhausted_window_blocks_even_without_explicit_budget(self):
        budget = resolve_output_budget(
            explicit_value=None,
            explicit=False,
            historical_default_value=16000,
            context_window=500,
            input_tokens=500,
            field_required=True,
        )
        assert budget.blocked_reason == BLOCK_CONTEXT_EXHAUSTED
        assert budget.value is None

    def test_missing_window_facts_are_observable(self):
        budget = resolve_output_budget(explicit_value=8000)
        assert NOTE_WINDOW_UNVERIFIED in budget.notes
        assert budget.blocked_reason is None
        assert budget.value == 8000

    def test_conservative_value_clamped_by_remaining_window(self):
        budget = resolve_output_budget(
            explicit_value=None,
            explicit=False,
            context_window=3000,
            input_tokens=2500,
            field_required=True,
        )
        assert budget.value == 500
        assert budget.source == SOURCE_DERIVED
        assert BOUND_CONTEXT_WINDOW in budget.bounded_by

    def test_metadata_carries_all_facts(self):
        budget = resolve_output_budget(
            explicit_value=None,
            explicit=False,
            historical_default_value=16000,
            context_window=1000,
            input_tokens=1200,
        )
        meta = budget.as_metadata()
        assert meta["output_budget_blocked_reason"] == BLOCK_CONTEXT_EXHAUSTED
        assert meta["output_budget_historical_default_not_applied"] == 16000
        assert meta["output_budget_explicit"] is False


class TestEstimateInputTokens:
    def test_requires_chars_per_token(self):
        assert estimate_input_tokens([{"role": "user", "content": "hi"}], [], chars_per_token=None) is None
        assert estimate_input_tokens([], [], chars_per_token=0) is None

    def test_scales_with_payload_size(self):
        small = estimate_input_tokens([{"role": "user", "content": "hi"}], [], chars_per_token=0.6)
        large = estimate_input_tokens(
            [{"role": "user", "content": "x" * 4000}], [], chars_per_token=0.6
        )
        assert small is not None and large is not None
        assert 0 < small < large


class TestProvenanceWiring:
    """model > provider > global 来源标签贯通 registry/pool/factory/config."""

    @staticmethod
    def _registry(raw):
        from llm_loop.config import Settings
        from llm_loop.llm.providers import load_registry

        settings = Settings(
            llm_api_key="k",
            llm_base_url="http://t",
            llm_model="m",
            model_providers_raw=json.dumps(raw),
        )
        return load_registry(settings)

    def test_registry_labels_model_and_provider(self):
        reg = self._registry(
            {
                "p1": {
                    "base_url": "http://a",
                    "api_key_env": "",
                    "max_tokens": 65536,
                    "models": {"m1": {"max_tokens": 131072}, "m2": {}},
                }
            }
        )
        model_params = reg.client_params("p1", "m1")
        provider_params = reg.client_params("p1", "m2")
        assert (model_params["max_tokens"], model_params["max_tokens_source"]) == (
            131072,
            SOURCE_MODEL,
        )
        assert (provider_params["max_tokens"], provider_params["max_tokens_source"]) == (
            65536,
            SOURCE_PROVIDER,
        )

    def test_registry_without_budget_has_no_label(self):
        reg = self._registry(
            {"p1": {"base_url": "http://a", "api_key_env": "", "models": {"m1": {}}}}
        )
        params = reg.client_params("p1", "m1")
        assert "max_tokens" not in params
        assert "max_tokens_source" not in params

    def test_pool_keeps_registry_label_and_inherits_global_label(self):
        from llm_loop.llm.client import LLMClient
        from llm_loop.llm.pool import ModelClientPool

        reg = self._registry(
            {
                "p1": {
                    "base_url": "http://a",
                    "api_key_env": "",
                    "max_tokens": 65536,
                    "models": {"m1": {"max_tokens": 131072}, "m2": {}},
                }
            }
        )
        default_client = LLMClient(
            api_key="k",
            base_url="http://t/v1",
            model="m",
            max_tokens=16000,
            max_tokens_source=SOURCE_GLOBAL_DEFAULT,
        )
        pool = ModelClientPool(registry=reg, default_client=default_client, base_max_tokens=16000)
        model_client = pool.get_client("p1/m1")
        assert (model_client.max_tokens, model_client.max_tokens_source) == (
            131072,
            SOURCE_MODEL,
        )
        inherited = pool.get_client("p1/m2")
        assert (inherited.max_tokens, inherited.max_tokens_source) == (
            65536,
            SOURCE_PROVIDER,
        )

    def test_pool_falls_back_to_global_default_label_and_never_applies_it(self):
        from llm_loop.llm.client import LLMClient
        from llm_loop.llm.pool import ModelClientPool

        reg = self._registry(
            {"p1": {"base_url": "http://a", "api_key_env": "", "models": {"m1": {}}}}
        )
        default_client = LLMClient(
            api_key="k",
            base_url="http://t/v1",
            model="m",
            max_tokens=16000,
            max_tokens_source=SOURCE_GLOBAL_DEFAULT,
        )
        pool = ModelClientPool(registry=reg, default_client=default_client, base_max_tokens=16000)
        client = pool.get_client("p1/m1")
        assert (client.max_tokens, client.max_tokens_source) == (
            16000,
            SOURCE_GLOBAL_DEFAULT,
        )
        budget = client._resolved_output_budget()
        assert budget.explicit is False
        assert budget.value is None  # 历史默认不作硬边界
        assert NOTE_HISTORICAL_DEFAULT_IGNORED in budget.notes

    def test_config_marks_explicit_global_budget(self, monkeypatch):
        from llm_loop.config import load_settings

        monkeypatch.setenv("LLM_API_KEY", "k")
        monkeypatch.setenv("LLM_BASE_URL", "http://t")
        monkeypatch.setenv("LLM_MODEL", "m")
        monkeypatch.delenv("LLM_MAX_TOKENS", raising=False)
        settings = load_settings()
        assert settings.llm_max_tokens == 16000
        assert settings.llm_max_tokens_explicit is False
        monkeypatch.setenv("LLM_MAX_TOKENS", "16384")
        explicit = load_settings()
        assert explicit.llm_max_tokens == 16384
        assert explicit.llm_max_tokens_explicit is True

    def test_factory_labels_default_client(self, monkeypatch):
        from unittest import mock as _mock

        monkeypatch.setenv("LLM_API_KEY", "k")
        monkeypatch.setenv("LLM_BASE_URL", "http://t")
        monkeypatch.setenv("LLM_MODEL", "m")
        monkeypatch.delenv("LLM_MAX_TOKENS", raising=False)
        from llm_loop.config import load_settings

        settings = load_settings()
        with _mock.patch("llm_loop.factory.LLMClient") as client_cls:
            client_cls.return_value = _mock.MagicMock()
            from llm_loop.factory import build_engine

            build_engine(settings)
            kwargs = client_cls.call_args.kwargs
        assert kwargs.get("max_tokens") == 16000
        assert kwargs.get("max_tokens_source") == SOURCE_GLOBAL_DEFAULT
        assert kwargs.get("max_tokens_source") != "global_explicit"


class TestEngineWiring:
    """engine 必须把每请求预算事实传给 client（主路径回归）."""

    def test_engine_passes_budget_request_per_call(self, tmp_path):
        from llm_loop.config import Settings
        from llm_loop.core.loop.engine import LoopEngine
        from llm_loop.core.session import SessionStore
        from llm_loop.llm.client import LLMClient, LLMResponse
        from llm_loop.llm.output_budget import OutputBudgetRequest
        from llm_loop.tools.registry import ToolRegistry

        class _RecordingClient(LLMClient):
            def __init__(self) -> None:
                super().__init__(api_key="k", base_url="http://t/v1", model="m")
                self.calls: list[dict] = []

            def chat(self, messages, tools, **kwargs):  # type: ignore[override]
                self.calls.append(dict(kwargs))
                return LLMResponse(content="完成", tool_calls=[], provider="fake")

            def chat_stream(self, messages, tools, **kwargs):  # type: ignore[override]
                self.calls.append(dict(kwargs))

                def _gen():
                    yield from ()
                    return LLMResponse(content="完成", tool_calls=[], provider="fake")

                return _gen()

        client = _RecordingClient()
        engine = LoopEngine(
            llm_client=client,  # type: ignore[arg-type]
            registry=ToolRegistry(),  # type: ignore[arg-type]
            memory=None,  # type: ignore[arg-type]
            session=SessionStore(tmp_path / "sessions"),
            settings=Settings(
                llm_api_key="k",
                llm_base_url="http://t",
                llm_model="m",
                data_dir=str(tmp_path / "data"),
                extract_enabled=False,
                summary_mode="off",
            ),
        )
        sid = engine.session.create()
        engine.run(sid, "任务")
        assert client.calls, "engine 未发起 provider 调用"
        budget_request = client.calls[0].get("budget_request")
        assert isinstance(budget_request, OutputBudgetRequest), (
            f"engine 未传每请求预算事实: {sorted(client.calls[0])}"
        )
