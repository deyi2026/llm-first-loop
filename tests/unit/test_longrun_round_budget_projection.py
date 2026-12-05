"""UI-13 只读投影：轮次预算必须同时给出「生效值 + 来源事实」（v1.2 §11.2 L01.1 / §10.4 UI-13 / L02.3）.

口径:
- RuntimeParams.current() 是既有只读快照通道（factory 注入 status_provider.runtime_params；
  introspection.tools_status.current_params 亦消费它），web/前端只消费事实，不重算判定。
- 投影只暴露事实：值（int 或 None）+ 来源 token；判定仍只在
  resolve_settings_round_budget / RuntimeParams.max_iterations 单一判定点。
- None 不等于 unknown，也不等于超大整数：historical_default 给出 None（普通任务不设固定
  总轮次硬停）；explicit_env / invalid_fallback / unknown / runtime_override 给出有限 int。
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from llm_loop.config import (
    MAX_ITERATIONS_SOURCE_EXPLICIT_ENV,
    MAX_ITERATIONS_SOURCE_HISTORICAL_DEFAULT,
    MAX_ITERATIONS_SOURCE_INVALID_FALLBACK,
    MAX_ITERATIONS_SOURCE_UNKNOWN,
)
from llm_loop.core.runtime_params import (
    BOUNDED_FALLBACK_MAX_ITERATIONS,
    SOURCE_HISTORICAL_DEFAULT,
    SOURCE_INVALID_FALLBACK,
    SOURCE_RUNTIME_OVERRIDE,
    SOURCE_UNKNOWN,
    RuntimeParams,
    resolve_settings_round_budget,
)


def _settings(source: str, value: object) -> SimpleNamespace:
    """只声明 current() 实际读取的字段（鸭子类型；不伪造未读字段）。"""

    return SimpleNamespace(
        max_iterations=value,
        max_iterations_source=source,
        llm_timeout_s=120.0,
        history_max_chars=None,
    )


_CASES = [
    (MAX_ITERATIONS_SOURCE_HISTORICAL_DEFAULT, 500, None, SOURCE_HISTORICAL_DEFAULT),
    (MAX_ITERATIONS_SOURCE_EXPLICIT_ENV, 700, 700, MAX_ITERATIONS_SOURCE_EXPLICIT_ENV),
    (
        MAX_ITERATIONS_SOURCE_INVALID_FALLBACK,
        0,
        BOUNDED_FALLBACK_MAX_ITERATIONS,
        SOURCE_INVALID_FALLBACK,
    ),
    (MAX_ITERATIONS_SOURCE_UNKNOWN, 500, 500, SOURCE_UNKNOWN),
]


@pytest.mark.parametrize("source,value,expect_value,expect_source", _CASES)
def test_current_exposes_round_budget_value_and_source(
    source, value, expect_value, expect_source
):
    snap = RuntimeParams(_settings(source, value)).current()
    assert snap["max_iterations"] == expect_value
    assert snap["round_budget_source"] == expect_source


def test_current_reports_runtime_override_source():
    rp = RuntimeParams(
        _settings(MAX_ITERATIONS_SOURCE_HISTORICAL_DEFAULT, 500),
        strategy={"max_iterations": 40},
    )
    snap = rp.current()
    assert snap["max_iterations"] == 40
    assert snap["round_budget_source"] == SOURCE_RUNTIME_OVERRIDE


def test_current_none_is_migrated_no_fixed_limit_not_unknown():
    """None 只能来自确证历史默认；不得用 unknown 或超大整数伪装。"""

    snap = RuntimeParams(
        _settings(MAX_ITERATIONS_SOURCE_HISTORICAL_DEFAULT, 500)
    ).current()
    assert snap["max_iterations"] is None
    assert snap["round_budget_source"] == SOURCE_HISTORICAL_DEFAULT
    assert snap["round_budget_source"] != SOURCE_UNKNOWN


@pytest.mark.parametrize("source,value,_expect_value,_expect_source", _CASES)
def test_projection_does_not_reimplement_decision_point(
    source, value, _expect_value, _expect_source
):
    """投影值与来源必须与单一判定点逐字一致（防止投影侧或 web 侧另立算法）。"""

    settings = _settings(source, value)
    limit, resolved_source = resolve_settings_round_budget(settings)
    rp = RuntimeParams(settings)
    snap = rp.current()
    assert snap["max_iterations"] == limit
    assert snap["round_budget_source"] == rp.round_budget_source == resolved_source


def test_current_keeps_existing_keys():
    """新增来源键不得挤掉既有快照键（零回归）。"""

    snap = RuntimeParams(
        _settings(MAX_ITERATIONS_SOURCE_HISTORICAL_DEFAULT, 500)
    ).current()
    for key in (
        "max_iterations",
        "timeout_s",
        "history_budget",
        "memory_top_k",
        "extract_interval_msgs",
        "retrieve_semantic_top_k",
        "reasoning_effort",
    ):
        assert key in snap
