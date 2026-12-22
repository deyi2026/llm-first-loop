"""成本仪表盘（dsh-cost-meter 借鉴）: 估算纯函数与价目表加载."""

from __future__ import annotations

import json

from llm_loop.introspection.cost_meter import estimate_cost, load_price_table


def _table() -> dict:
    return {
        "schema": "lfl-pricing/v1",
        "currency": "USD",
        "as_of": "2026-10-13",
        "source": "unit-test",
        "models": {
            "deepseek/deepseek-flash": {
                "input_per_million": 0.30,
                "cached_input_per_million": 0.006,
                "output_per_million": 1.0,
            }
        },
    }


def test_estimate_cost_complete():
    out = estimate_cost(
        {"deepseek/deepseek-flash": {
            "tokens_in": 1_000_000, "cache_hit": 500_000, "tokens_out": 100_000,
        }},
        _table(),
    )
    assert out["complete"] is True
    # miss 500k*0.30 + hit 500k*0.006 + out 100k*1.0 = 0.15 + 0.003 + 0.1 = 0.253
    assert out["total"] == 0.253
    assert out["currency"] == "USD"
    assert out["as_of"] == "2026-10-13"
    assert out["unpriced_models"] == []


def test_estimate_cost_unknown_when_price_table_missing():
    out = estimate_cost({"m": {"tokens_in": 100, "cache_hit": 0, "tokens_out": 0}}, None)
    assert out["complete"] is False
    assert out["total"] is None
    assert out["reason"] == "price_table_missing"


def test_estimate_cost_unpriced_model_blocks_total():
    out = estimate_cost(
        {
            "deepseek/deepseek-flash": {
                "tokens_in": 1_000_000, "cache_hit": 0, "tokens_out": 0,
            },
            "unknown/model": {"tokens_in": 10, "cache_hit": 0, "tokens_out": 0},
        },
        _table(),
    )
    assert out["complete"] is False
    assert out["total"] is None
    assert out["unpriced_models"] == ["unknown/model"]
    assert out["by_model"]["unknown/model"]["reason"] == "no_price"


def test_estimate_cost_missing_output_price_is_none_not_zero():
    table = _table()
    table["models"]["m"] = {
        "input_per_million": 0.30,
        "cached_input_per_million": 0.006,
        "output_per_million": None,
    }
    out = estimate_cost({"m": {"tokens_in": 100, "cache_hit": 0, "tokens_out": 50}}, table)
    assert out["by_model"]["m"]["cost"] is None
    assert out["by_model"]["m"]["priced"] is False
    assert out["by_model"]["m"]["reason"].startswith("missing_price_fields")


def test_estimate_cost_no_model_breakdown_is_unknown():
    out = estimate_cost({}, _table(), tokens_in_total=1234)
    assert out["complete"] is False
    assert out["total"] is None
    assert out["reason"] == "no_model_breakdown"


def test_estimate_cost_empty_usage_is_zero():
    out = estimate_cost({}, _table(), tokens_in_total=0)
    assert out["complete"] is True
    assert out["total"] == 0.0


def test_load_price_table(tmp_path):
    assert load_price_table(tmp_path) is None
    assert load_price_table(None) is None

    (tmp_path / "pricing.json").write_text(json.dumps(_table()), encoding="utf-8")
    loaded = load_price_table(tmp_path)
    assert loaded is not None and loaded["currency"] == "USD"

    (tmp_path / "pricing.json").write_text("{bad json", encoding="utf-8")
    assert load_price_table(tmp_path) is None

    (tmp_path / "pricing.json").write_text(json.dumps({"schema": "other"}), encoding="utf-8")
    assert load_price_table(tmp_path) is None
