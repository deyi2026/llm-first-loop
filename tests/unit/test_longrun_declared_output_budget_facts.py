"""UI-13 只读投影：声明层输出预算事实 + 协议必填判据（v1.2 §11.2 L02.1/L02.3；§10.4 UI-13）.

口径:
- 声明层（注册表/配置声明）与请求层（每请求解析）是两层事实，本文件只覆盖声明层只读投影；
  请求层事实仍只由 resolve_output_budget / LLMClient._resolved_output_budget 产出。
- 历史默认（global_default，非 operator 显式配置）不是预算来源：声明层必须给出
  declared_max_tokens=None 且 explicit=False，只如实记录 historical_default_value。
- 非法声明值按注册表加载同一口径视为未声明，并记入 invalid_inputs（可见、不静默）。
- 协议必填判据只有一个权威实现（output_budget_field_required），client 与只读投影共用。
"""

from __future__ import annotations

import pytest

from llm_loop.llm.client import LLMClient
from llm_loop.llm.output_budget import (
    CONSERVATIVE_UNKNOWN_CAPABILITY_TOKENS,
    SOURCE_GLOBAL_DEFAULT,
    SOURCE_GLOBAL_EXPLICIT,
    SOURCE_MODEL,
    SOURCE_MODEL_DEFAULT,
    SOURCE_NONE,
    SOURCE_PROVIDER,
    SOURCE_UNKNOWN,
    declared_output_budget_facts,
    output_budget_field_required,
)
from llm_loop.llm.providers import _parse_model_max_tokens


def test_model_declaration_wins_over_provider_and_global():
    facts = declared_output_budget_facts(
        model_max_tokens=4096,
        provider_max_tokens=8192,
        global_max_tokens=16000,
        global_explicit=True,
    )
    assert facts["declared_max_tokens"] == 4096
    assert facts["declared_source"] == SOURCE_MODEL
    assert facts["explicit"] is True
    assert facts["historical_default_value"] is None
    assert facts["invalid_inputs"] == []


def test_provider_declaration_used_when_model_absent():
    facts = declared_output_budget_facts(
        provider_max_tokens=8192, global_max_tokens=16000, global_explicit=True
    )
    assert facts["declared_max_tokens"] == 8192
    assert facts["declared_source"] == SOURCE_PROVIDER
    assert facts["explicit"] is True


def test_global_explicit_declaration():
    facts = declared_output_budget_facts(global_max_tokens=32000, global_explicit=True)
    assert facts["declared_max_tokens"] == 32000
    assert facts["declared_source"] == SOURCE_GLOBAL_EXPLICIT
    assert facts["explicit"] is True
    assert facts["historical_default_value"] is None


def test_global_historical_default_is_not_a_budget_source():
    facts = declared_output_budget_facts(global_max_tokens=16000, global_explicit=False)
    assert facts["declared_max_tokens"] is None
    assert facts["declared_source"] == SOURCE_GLOBAL_DEFAULT
    assert facts["explicit"] is False
    assert facts["historical_default_value"] == 16000


def test_no_declaration_at_all():
    facts = declared_output_budget_facts()
    assert facts["declared_max_tokens"] is None
    assert facts["declared_source"] == SOURCE_NONE
    assert facts["explicit"] is False
    assert facts["historical_default_value"] is None
    assert facts["invalid_inputs"] == []


@pytest.mark.parametrize("bad", [0, -1, "abc", [], {}])
def test_invalid_declarations_are_not_declared_and_are_visible(bad):
    facts = declared_output_budget_facts(model_max_tokens=bad, provider_max_tokens=4096)
    assert facts["declared_max_tokens"] == 4096
    assert facts["declared_source"] == SOURCE_PROVIDER
    assert facts["invalid_inputs"] == ["model_max_tokens"]


@pytest.mark.parametrize(
    "raw", [None, 4096, "4096", 4096.7, 0, -1, "abc", True, False, [], {}]
)
def test_declaration_parse_matches_registry_loader(raw):
    """声明值解析必须与注册表加载器同口径（防两处解析漂移）。"""

    expected = _parse_model_max_tokens("p", "m", raw)
    facts = declared_output_budget_facts(model_max_tokens=raw)
    assert facts["model_max_tokens"] == expected
    assert facts["declared_max_tokens"] == expected


@pytest.mark.parametrize(
    "kwargs,expect_explicit,expect_value,expect_source",
    [
        ({"model_max_tokens": 4096}, True, 4096, SOURCE_MODEL),
        ({"provider_max_tokens": 8192}, True, 8192, SOURCE_PROVIDER),
        (
            {"global_max_tokens": 32000, "global_explicit": True},
            True,
            32000,
            SOURCE_GLOBAL_EXPLICIT,
        ),
        (
            {"global_max_tokens": 16000, "global_explicit": False},
            False,
            None,
            SOURCE_MODEL_DEFAULT,
        ),
    ],
)
def test_declaration_facts_agree_with_request_resolution(
    kwargs, expect_explicit, expect_value, expect_source
):
    """声明层事实喂入 client 后，请求层解析必须与声明一致（声明值不被改写，历史默认不成为边界）。"""

    facts = declared_output_budget_facts(**kwargs)
    client = LLMClient(
        api_key="k",
        base_url="http://t/v1",
        model="m",
        max_tokens=(
            facts["declared_max_tokens"]
            if facts["explicit"]
            else facts["historical_default_value"]
        ),
        max_tokens_source=facts["declared_source"],
        wire_protocol="openai",
    )
    budget = client._resolved_output_budget(field_required=False)
    assert budget.explicit is expect_explicit
    assert budget.value == expect_value
    assert budget.source == expect_source
    assert budget.historical_default_value == facts["historical_default_value"]


@pytest.mark.parametrize(
    "protocol,expected",
    [
        ("anthropic", True),
        ("google", True),
        ("openai", False),
        ("Anthropic", False),
        ("", False),
        (None, False),
        ("lms-chat", False),
    ],
)
def test_field_required_predicate(protocol, expected):
    assert output_budget_field_required(protocol) is expected


def test_client_delegates_protocol_rule_to_output_budget():
    """client 的协议必填判定必须与只读投影同一实现（不复制协议清单）。"""

    for protocol, required in (("anthropic", True), ("google", True), ("openai", False)):
        client = LLMClient(
            api_key="k", base_url="http://t/v1", model="m", wire_protocol=protocol
        )
        budget = client._resolved_output_budget()
        if required:
            assert budget.value == CONSERVATIVE_UNKNOWN_CAPABILITY_TOKENS
            assert budget.source == SOURCE_UNKNOWN
        else:
            assert budget.value is None
            assert budget.source == SOURCE_MODEL_DEFAULT
        assert output_budget_field_required(protocol) is required
