"""会话成本估算（成本仪表盘）——只读观察事实，不参与路由/预算/结束判定.

来源：DSH 插件 dsh-cost-meter「会话费用一眼可见」思想。
LFL 的 request.usage 事件已记录 tokens_in / tokens_out / cache_hit，
本模块按操作者维护的价目表把 token 量折算为估算费用，
供 GET /api/v1/sessions/{id}/stats 的 cost 字段与 Web 统计条展示。

诚实边界（RULE-AI-01 / RULE-AI-30）：
- 价目表缺失 → 不估算（total=None，reason="price_table_missing"）；
- 模型无价目、或该模型需要的价目字段为 null → 该模型 cost=None（带 reason），绝不写 0；
- 任一在用模型未定价 → total=None、complete=False（部分之和同样不冒充当总费用）；
- 有 token 用量但无 by_model 分桶（消息回退口径）→ reason="no_model_breakdown"，total=None；
- 估算不是账单：价目表带 as_of / source provenance，随回执透出。

价目表文件：<data_dir>/pricing.json，schema "lfl-pricing/v1"：

    {
      "schema": "lfl-pricing/v1",
      "currency": "USD",
      "as_of": "2026-10-13",
      "source": "<来源说明>",
      "models": {
        "deepseek/deepseek-flash": {
          "input_per_million": 0.30,
          "cached_input_per_million": 0.006,
          "output_per_million": null
        }
      }
    }

models 的 key 与 request.usage 记录的 model 标签一致（通常为 "provider/model"）；
价格单位是「每百万 token」的金额（币种见 currency）。
"""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

PRICING_SCHEMA = "lfl-pricing/v1"
PRICING_FILENAME = "pricing.json"


def _nonneg_number(value: Any) -> float | None:
    """非负有限数值；否则 None（未知，绝不当 0 用）."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    v = float(value)
    if v < 0 or v != v or v == float("inf"):
        return None
    return v


def load_price_table(data_dir: Any) -> dict[str, Any] | None:
    """读 <data_dir>/pricing.json；缺失/不可读/schema 不符 → None（fail-closed，不估算）."""
    if not isinstance(data_dir, (str, os.PathLike)):
        return None
    if not str(data_dir):
        return None
    path = Path(data_dir) / PRICING_FILENAME
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        logger.warning("pricing table unreadable: %s", path, exc_info=True)
        return None
    if not isinstance(raw, dict) or raw.get("schema") != PRICING_SCHEMA:
        logger.warning("pricing table schema mismatch (want %s): %s", PRICING_SCHEMA, path)
        return None
    if not isinstance(raw.get("models"), dict):
        return None
    return raw


def _model_cost(
    tokens_in: int, cache_hit: int, tokens_out: int, price: Mapping[str, Any]
) -> dict[str, Any]:
    miss = max(0, int(tokens_in) - int(cache_hit))
    input_price = _nonneg_number(price.get("input_per_million"))
    cached_price = _nonneg_number(price.get("cached_input_per_million"))
    output_price = _nonneg_number(price.get("output_per_million"))

    missing: list[str] = []
    if miss > 0 and input_price is None:
        missing.append("input_per_million")
    if cache_hit > 0 and cached_price is None:
        missing.append("cached_input_per_million")
    if tokens_out > 0 and output_price is None:
        missing.append("output_per_million")
    if missing:
        return {
            "cost": None,
            "priced": False,
            "reason": "missing_price_fields:" + ",".join(missing),
        }
    cost = (
        miss * (input_price or 0.0)
        + cache_hit * (cached_price or 0.0)
        + tokens_out * (output_price or 0.0)
    ) / 1_000_000
    return {"cost": round(cost, 6), "priced": True, "reason": None}


def estimate_cost(
    by_model: Mapping[str, Mapping[str, Any]] | None,
    table: Mapping[str, Any] | None,
    *,
    tokens_in_total: int = 0,
) -> dict[str, Any]:
    """按价目表估算 by_model token 用量的费用；未知一律 None，不伪造.

    by_model: {model_label: {"tokens_in": int, "cache_hit": int, "tokens_out": int}}
    tokens_in_total: 会话 tokens_in 总和，仅用于「有用量但无分桶」的未知归因。
    """
    by_model_map: Mapping[str, Mapping[str, Any]] = by_model or {}
    models = sorted(by_model_map.keys())
    out: dict[str, Any] = {
        "currency": None,
        "as_of": None,
        "source": None,
        "complete": False,
        "total": None,
        "by_model": {},
        "unpriced_models": [],
        "reason": None,
    }
    if table is None:
        out["reason"] = "price_table_missing"
        out["unpriced_models"] = list(models)
        return out
    if not models and int(tokens_in_total or 0) > 0:
        # 有 token 用量但没有 model 分桶（message_legacy 回退）→ 无法归因，不冒充 0。
        out["reason"] = "no_model_breakdown"
        return out

    out["currency"] = str(table.get("currency") or "") or None
    out["as_of"] = table.get("as_of")
    out["source"] = table.get("source")
    prices = table.get("models") if isinstance(table.get("models"), Mapping) else {}

    for name in models:
        stats = by_model_map.get(name) or {}
        tokens_in = int(stats.get("tokens_in") or 0)
        cache_hit = int(stats.get("cache_hit") or 0)
        tokens_out = int(stats.get("tokens_out") or 0)
        price = prices.get(name) if isinstance(prices, Mapping) else None
        if isinstance(price, Mapping):
            entry = _model_cost(tokens_in, cache_hit, tokens_out, price)
        else:
            entry = {"cost": None, "priced": False, "reason": "no_price"}
        out["by_model"][name] = entry
        if not entry["priced"]:
            out["unpriced_models"].append(name)

    if not models:
        out["complete"] = True
        out["total"] = 0.0
    elif not out["unpriced_models"]:
        out["complete"] = True
        out["total"] = round(sum(e["cost"] for e in out["by_model"].values()), 6)
    return out
