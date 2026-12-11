"""V12-C21 UI-13 后端只读投影定向契约测试（GET /api/v1/runtime/budget）.

覆盖（零网络、零模型调用、零写入）：
- 轮次预算语义层走 D 权威函数 ``resolve_round_budget``：historical_default → no_fixed_limit；
  explicit_env → known（显式值不被历史 500 夹断）；invalid_fallback → 有界 fail-closed；
  事实不可读 → unknown（不以 0/None 冒充）；接续 run → continuation_remaining；
- 配置来源层与语义层分列；observed / not_configured / unknown 如实区分；
- 输出预算声明层与实际请求解析层分列；实际层 not_observed（不重算），
  blocked / window_unverified / cost_cap 一律 unknown；声明层词表含 global_explicit；
- 事实三态：属性缺失/无 client → ``unknown``；属性存在且为 None → ``None``（已声明为空）；
- 不新增写面（该路径只有 GET）；响应不含凭据；契约模型 RuntimeBudgetProjection 校验通过。
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from llm_loop.core.runtime_params import resolve_settings_round_budget
from llm_loop.llm.output_budget import (
    declared_output_budget_facts,
    output_budget_field_required,
)
from llm_loop.web.routes import router
from llm_loop.web.schemas import RuntimeBudgetProjection

_PATH = "/api/v1/runtime/budget"
_ABSENT = object()


class _FakeEngine:
    """最小引擎：只提供 D 侧 resolve_round_budget 真实调用的只读面."""

    def __init__(
        self,
        *,
        max_iterations: int = 500,
        source: str = "historical_default",
        continuation: int | None = None,
        client: object | None = None,
        pool: object | None = None,
        raise_limit: bool = False,
        global_max_tokens: object = _ABSENT,
        global_explicit: object = _ABSENT,
    ) -> None:
        settings_fields: dict = {
            "max_iterations": max_iterations,
            "max_iterations_source": source,
        }
        if global_max_tokens is not _ABSENT:
            settings_fields["llm_max_tokens"] = global_max_tokens
        if global_explicit is not _ABSENT:
            settings_fields["llm_max_tokens_explicit"] = global_explicit
        self.settings = SimpleNamespace(**settings_fields)
        self.runtime = None
        self.llm = client
        self.llm_pool = pool
        self._continuation = continuation
        self._raise_limit = raise_limit

    def _runtime_max_iterations(self):
        if self._raise_limit:
            raise RuntimeError("budget facts unavailable")
        if self._continuation is not None:
            return self._continuation
        limit, _source = resolve_settings_round_budget(self.settings)
        return limit

    def _run_state(self):
        return SimpleNamespace(
            continuation_round_budget_set=self._continuation is not None,
            continuation_round_budget=self._continuation,
        )


def _payload(engine) -> dict:
    app = FastAPI()
    app.state.engine = engine
    app.include_router(router)
    response = TestClient(app).get(_PATH)
    assert response.status_code == 200
    return response.json()


def _client(**overrides) -> SimpleNamespace:
    base = {
        "model": "glm/glm-5.3-flash",
        "max_tokens": 8192,
        "max_tokens_source": "model",
        "wire_protocol": "openai",
        "api_key": "SECRET-API-KEY",
        "base_url": "https://secret.example/v1",
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def test_historical_default_projects_no_fixed_hard_stop_and_contract_validates():
    payload = _payload(_FakeEngine(client=_client()))
    RuntimeBudgetProjection.model_validate(payload)
    rb = payload["round_budget"]
    assert rb["status"] == "no_fixed_limit"
    assert rb["effective_round_budget"] is None
    assert rb["fixed_hard_stop"] is False
    assert rb["source"] == "historical_default"
    assert rb["migration"]["historical_default"] is True
    assert rb["migration"]["explicit_limit"] is False
    assert rb["migration"]["state"] == "historical_default_no_fixed_hard_stop"
    assert rb["per_run"]["rounds_used"] == "not_projected"
    assert rb["per_run"]["rounds_remaining"] == "not_projected"


def test_explicit_env_projects_known_budget_without_historical_clamp():
    payload = _payload(_FakeEngine(max_iterations=2000, source="explicit_env", client=_client()))
    rb = payload["round_budget"]
    assert rb["status"] == "known"
    assert rb["effective_round_budget"] == 2000
    assert rb["fixed_hard_stop"] is True
    assert rb["migration"]["explicit_limit"] is True
    assert rb["migration"]["fail_closed"] is False


def test_invalid_fallback_keeps_bounded_cap_fail_closed():
    payload = _payload(_FakeEngine(max_iterations=500, source="invalid_fallback", client=_client()))
    rb = payload["round_budget"]
    assert rb["status"] == "known"
    assert rb["effective_round_budget"] == 500
    assert rb["fixed_hard_stop"] is True
    assert rb["migration"]["fail_closed"] is True


def test_unreadable_budget_facts_are_unknown_not_zero():
    payload = _payload(_FakeEngine(raise_limit=True, client=_client()))
    RuntimeBudgetProjection.model_validate(payload)
    rb = payload["round_budget"]
    assert rb["status"] == "unknown"
    assert rb["effective_round_budget"] == "unknown"
    assert rb["fixed_hard_stop"] == "unknown"
    assert rb["runtime_override"] == "unknown"
    assert rb["source"] == "unknown"
    assert rb["migration"]["fail_closed"] is True


def test_continuation_run_projects_deducted_source():
    payload = _payload(_FakeEngine(continuation=5, client=_client()))
    rb = payload["round_budget"]
    assert rb["status"] == "known"
    assert rb["effective_round_budget"] == 5
    assert rb["source"] == "continuation_remaining"
    assert rb["runtime_override"] is False
    assert rb["migration"]["continuation_deducted"] is True


def test_config_source_layer_is_separate_from_semantic_source(monkeypatch):
    def _fake_resolve_effective(service, *args, **kwargs):
        assert service == "web"
        return SimpleNamespace(
            sources={"LLM_MAX_ITERATIONS": "runtime_toml", "LLM_MAX_TOKENS": "dotenv"}
        )

    monkeypatch.setattr("llm_loop.runtime.resolver.resolve_effective", _fake_resolve_effective)
    payload = _payload(_FakeEngine(client=_client()))
    rb = payload["round_budget"]
    assert rb["source"] == "historical_default"
    assert rb["config_source"]["state"] == "observed"
    assert rb["config_source"]["LLM_MAX_ITERATIONS"] == "runtime_toml"
    assert rb["config_source"]["LLM_MAX_TOKENS"] == "dotenv"


def test_config_source_absent_key_is_not_configured(monkeypatch):
    monkeypatch.setattr(
        "llm_loop.runtime.resolver.resolve_effective",
        lambda service, *a, **k: SimpleNamespace(sources={}),
    )
    payload = _payload(_FakeEngine(client=_client()))
    cs = payload["round_budget"]["config_source"]
    assert cs["state"] == "observed"
    assert cs["LLM_MAX_ITERATIONS"] == "not_configured"
    assert cs["LLM_MAX_TOKENS"] == "not_configured"


def test_config_source_unavailable_is_unknown(monkeypatch):
    def _boom(service, *args, **kwargs):
        raise RuntimeError("resolver unavailable")

    monkeypatch.setattr("llm_loop.runtime.resolver.resolve_effective", _boom)
    payload = _payload(_FakeEngine(client=_client()))
    cs = payload["round_budget"]["config_source"]
    assert cs["state"] == "unknown"
    assert cs["LLM_MAX_ITERATIONS"] == "unknown"
    assert cs["LLM_MAX_TOKENS"] == "unknown"


def test_declared_and_actual_output_budget_are_separate_and_actual_not_recomputed():
    payload = _payload(_FakeEngine(client=_client()))
    ob = payload["output_budget"]
    declared = ob["declared"]
    assert declared["client_max_tokens"] == 8192
    assert declared["client_max_tokens_source"] == "model"
    assert declared["wire_protocol"] == "openai"
    assert declared["protocol_field_required"] is False
    actual = ob["actual_request_parse"]
    assert actual["observed"] is False
    assert actual["state"] == "not_observed"
    assert actual["reason"] == "per_request_facts_not_persisted"
    assert "output_budget_blocked_reason" in actual["fields_when_observed"]
    assert ob["blocked"] == "unknown"
    assert ob["context"]["window_unverified"] == "unknown"
    assert ob["context"]["per_request_input_tokens"] == "unknown"
    assert ob["cost_cap"] == {"state": "no_fact_source", "tokens": "unknown"}
    assert ob["unknown"] is True


def test_declared_vocab_includes_global_explicit_and_protocol_field_required():
    payload = _payload(
        _FakeEngine(
            client=_client(
                max_tokens=16000,
                max_tokens_source="global_explicit",
                wire_protocol="anthropic",
            )
        )
    )
    declared = payload["output_budget"]["declared"]
    assert declared["client_max_tokens"] == 16000
    assert declared["client_max_tokens_source"] == "global_explicit"
    assert declared["protocol_field_required"] is True


def test_registry_declared_values_and_context_window():
    mspec = SimpleNamespace(max_tokens=None, context=128000)
    spec = SimpleNamespace(models={"glm-5.3-flash": mspec}, max_tokens=4096)
    pool = SimpleNamespace(
        registry=SimpleNamespace(providers={"glm": spec}),
        get_default_ref=lambda: "glm/glm-5.3-flash",
    )
    payload = _payload(_FakeEngine(client=_client(), pool=pool))
    declared = payload["output_budget"]["declared"]
    assert declared["registry"]["state"] == "observed"
    assert declared["registry"]["model_ref"] == "glm/glm-5.3-flash"
    assert declared["registry"]["model_max_tokens"] is None
    assert declared["registry"]["provider_max_tokens"] == 4096
    assert payload["output_budget"]["context"]["declared_context_window"] == 128000


def test_registry_model_absent_keeps_provider_fact_and_marks_model_unknown():
    spec = SimpleNamespace(models={}, max_tokens=4096)
    pool = SimpleNamespace(
        registry=SimpleNamespace(providers={"glm": spec}),
        get_default_ref=lambda: "glm/missing-model",
    )
    payload = _payload(_FakeEngine(client=_client(), pool=pool))
    reg = payload["output_budget"]["declared"]["registry"]
    assert reg["state"] == "observed"
    assert reg["model_max_tokens"] == "unknown"
    assert reg["provider_max_tokens"] == 4096
    assert payload["output_budget"]["context"]["declared_context_window"] == "unknown"


def test_missing_client_and_pool_facts_are_unknown():
    payload = _payload(_FakeEngine(client=None, pool=None))
    RuntimeBudgetProjection.model_validate(payload)
    declared = payload["output_budget"]["declared"]
    assert declared["model"] == "unknown"
    assert declared["client_max_tokens"] == "unknown"
    assert declared["client_max_tokens_source"] == "unknown"
    assert declared["wire_protocol"] == "unknown"
    assert declared["protocol_field_required"] == "unknown"
    assert declared["registry"]["state"] == "unknown"
    assert payload["output_budget"]["context"]["declared_context_window"] == "unknown"


def test_absent_client_attribute_is_unknown_while_declared_null_is_none():
    missing = _payload(_FakeEngine(client=SimpleNamespace(model="m", wire_protocol="openai")))
    assert missing["output_budget"]["declared"]["client_max_tokens"] == "unknown"
    assert missing["output_budget"]["declared"]["client_max_tokens_source"] == "unknown"

    declared_null = _payload(
        _FakeEngine(
            client=SimpleNamespace(
                model="m",
                wire_protocol="openai",
                max_tokens=None,
                max_tokens_source=None,
            )
        )
    )
    RuntimeBudgetProjection.model_validate(declared_null)
    assert declared_null["output_budget"]["declared"]["client_max_tokens"] is None
    assert declared_null["output_budget"]["declared"]["client_max_tokens_source"] is None


def test_endpoint_is_read_only_and_payload_has_no_credentials():
    methods = {
        getattr(route, "path", None): sorted(getattr(route, "methods", set()) or set())
        for route in router.routes
        if getattr(route, "path", None) == _PATH
    }
    assert methods == {_PATH: ["GET"]}
    payload = _payload(_FakeEngine(client=_client()))
    body = json.dumps(payload, ensure_ascii=False)
    assert "SECRET-API-KEY" not in body
    assert "secret.example" not in body
    assert "api_key" not in body
    assert "base_url" not in body
    wc = payload["write_controls"]
    assert wc["provided_by_this_endpoint"] is False
    assert wc["adjust"] == "not_provided"
    assert wc["save"] == "not_provided"
    assert wc["cancel"] == "not_provided"
    assert wc["restore_default"] == "not_provided"
    assert payload["read_only"] is True


def _registry_pool(
    *,
    model_max_tokens: object = None,
    provider_max_tokens: object = 4096,
    ref: str = "glm/glm-5.3-flash",
    context: object = 128000,
    model_present: bool = True,
) -> SimpleNamespace:
    models: dict = {}
    if model_present:
        models["glm-5.3-flash"] = SimpleNamespace(max_tokens=model_max_tokens, context=context)
    spec = SimpleNamespace(models=models, max_tokens=provider_max_tokens)
    return SimpleNamespace(
        registry=SimpleNamespace(providers={"glm": spec}),
        get_default_ref=lambda: ref,
    )


def test_declared_facts_come_from_d15_authority_not_web_derivation():
    engine = _FakeEngine(
        client=_client(),
        pool=_registry_pool(model_max_tokens=8192, provider_max_tokens=4096),
        global_max_tokens=16000,
        global_explicit=False,
    )
    payload = _payload(engine)
    RuntimeBudgetProjection.model_validate(payload)
    facts = payload["output_budget"]["declared"]["declared_facts"]
    expected = declared_output_budget_facts(
        model_max_tokens=8192,
        provider_max_tokens=4096,
        global_max_tokens=16000,
        global_explicit=False,
    )
    assert facts["state"] == "observed"
    assert facts["authority"] == "llm_loop.llm.output_budget.declared_output_budget_facts"
    for key, value in expected.items():
        assert facts[key] == value, key
    assert facts["declared_source"] == "model"
    assert facts["declared_max_tokens"] == 8192
    assert facts["explicit"] is True


def test_declared_facts_global_default_is_recorded_but_not_a_budget_source():
    engine = _FakeEngine(
        client=_client(),
        pool=_registry_pool(model_max_tokens=None, provider_max_tokens=None),
        global_max_tokens=16000,
        global_explicit=False,
    )
    facts = _payload(engine)["output_budget"]["declared"]["declared_facts"]
    assert facts["state"] == "observed"
    assert facts["declared_source"] == "global_default"
    assert facts["declared_max_tokens"] is None
    assert facts["explicit"] is False
    assert facts["historical_default_value"] == 16000


def test_declared_facts_global_explicit_is_a_budget_source():
    engine = _FakeEngine(
        client=_client(),
        pool=_registry_pool(model_max_tokens=None, provider_max_tokens=None),
        global_max_tokens=32000,
        global_explicit=True,
    )
    facts = _payload(engine)["output_budget"]["declared"]["declared_facts"]
    assert facts["declared_source"] == "global_explicit"
    assert facts["declared_max_tokens"] == 32000
    assert facts["explicit"] is True
    assert facts["historical_default_value"] is None


def test_declared_facts_invalid_declaration_is_visible_not_silent():
    engine = _FakeEngine(
        client=_client(),
        pool=_registry_pool(model_max_tokens="not-a-number", provider_max_tokens=None),
        global_max_tokens=None,
        global_explicit=False,
    )
    payload = _payload(engine)
    RuntimeBudgetProjection.model_validate(payload)
    facts = payload["output_budget"]["declared"]["declared_facts"]
    assert facts["state"] == "observed"
    assert facts["model_max_tokens"] is None
    assert facts["invalid_inputs"] == ["model_max_tokens"]
    assert facts["declared_source"] == "none"
    assert facts["declared_max_tokens"] is None


def test_declared_facts_unknown_when_any_input_unreadable():
    payload = _payload(_FakeEngine(client=_client(), pool=None))
    RuntimeBudgetProjection.model_validate(payload)
    facts = payload["output_budget"]["declared"]["declared_facts"]
    assert facts["state"] == "unknown"
    for key in (
        "model_max_tokens",
        "provider_max_tokens",
        "global_max_tokens",
        "global_explicit",
        "declared_max_tokens",
        "declared_source",
        "explicit",
        "historical_default_value",
        "invalid_inputs",
    ):
        assert facts[key] == "unknown", key


def test_protocol_field_required_delegates_to_d15_authority(monkeypatch):
    calls: list = []
    real = output_budget_field_required

    def _spy(protocol):
        calls.append(protocol)
        return real(protocol)

    monkeypatch.setattr(
        "llm_loop.llm.output_budget.output_budget_field_required", _spy
    )
    payload = _payload(_FakeEngine(client=_client(wire_protocol="anthropic")))
    assert payload["output_budget"]["declared"]["protocol_field_required"] is True
    assert calls == ["anthropic"]


def test_protocol_field_required_matches_authority_for_observed_protocols():
    for protocol in ("anthropic", "google", "openai", "lms-chat", "Anthropic"):
        payload = _payload(_FakeEngine(client=_client(wire_protocol=protocol)))
        value = payload["output_budget"]["declared"]["protocol_field_required"]
        assert value is output_budget_field_required(protocol)
        assert isinstance(value, bool)

    declared_null = _payload(
        _FakeEngine(client=SimpleNamespace(model="m", wire_protocol=None))
    )
    assert (
        declared_null["output_budget"]["declared"]["protocol_field_required"]
        is output_budget_field_required(None)
    )

    unreadable = _payload(_FakeEngine(client=SimpleNamespace(model="m")))
    assert unreadable["output_budget"]["declared"]["protocol_field_required"] == "unknown"


def test_published_d2_fixture_matches_contract():
    fixture_path = (
        Path(__file__).resolve().parents[1]
        / "fixtures"
        / "ui13_runtime_budget_projection.response.json"
    )
    fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
    RuntimeBudgetProjection.model_validate(fixture)
    assert fixture["read_only"] is True
    assert fixture["output_budget"]["declared"]["declared_facts"]["state"] == "observed"
    assert fixture["output_budget"]["actual_request_parse"]["observed"] is False
    assert fixture["write_controls"]["provided_by_this_endpoint"] is False


def test_security_isolation_acceptance_read_only_no_credentials_no_mutation():
    pool = _registry_pool(model_max_tokens=8192, provider_max_tokens=4096)
    spec = pool.registry.providers["glm"]
    mspec = spec.models["glm-5.3-flash"]
    engine = _FakeEngine(
        client=_client(),
        pool=pool,
        global_max_tokens=16000,
        global_explicit=False,
    )
    before = (
        mspec.max_tokens,
        spec.max_tokens,
        engine.settings.llm_max_tokens,
        engine.settings.llm_max_tokens_explicit,
    )
    payload = _payload(engine)
    after = (
        mspec.max_tokens,
        spec.max_tokens,
        engine.settings.llm_max_tokens,
        engine.settings.llm_max_tokens_explicit,
    )
    assert before == after

    methods = {
        getattr(route, "path", None): sorted(getattr(route, "methods", set()) or set())
        for route in router.routes
        if getattr(route, "path", None) == _PATH
    }
    assert methods == {_PATH: ["GET"]}

    body = json.dumps(payload, ensure_ascii=False)
    for forbidden in ("SECRET-API-KEY", "secret.example", "api_key", "base_url"):
        assert forbidden not in body

    write_controls = payload["write_controls"]
    assert write_controls["provided_by_this_endpoint"] is False
    assert write_controls["round_budget_write_surface"] == "none_owner_authorized"
    assert payload["read_only"] is True
