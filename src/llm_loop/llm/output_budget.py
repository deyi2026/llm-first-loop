"""L02.1 单次模型输出预算解析（v1.2 设计 §11.2；V12-D-02 复核口径）.

口径:
- 显式预算（model > provider > global 显式 / 构造时给定）原样生效，只受适用上限约束。
- 历史默认（非 operator 显式配置的全局值，如 16000）不是预算来源：不得作为普通任务
  硬边界发出；仅如实记录"未施加的历史默认值"，供 UI/审计与迁移裁决使用。
- 无显式预算时按每请求事实推导：物理窗口、本次输入占用、已声明上限、费用上限。
  仓库当前没有"输出 token 费用上限"事实源 → 不虚构（cost_cap_tokens 缺省即不适用）。
- 窗口耗尽（剩余 <= 0）→ blocked：调用方必须在进入传输前 fail-closed，不得发越界请求。
- 预算与来源是每请求事实：解析结果随响应返回，不写共享 client 状态。
- 本模块只解析"单次输出预算"，与任务总预算/角色预算无关。
- 声明层只读投影（declared_output_budget_facts）与请求层解析（resolve_output_budget）是
  两层事实：投影只回答"配置声明了什么"，不得被当作任何一次请求的实际预算。
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from typing import Any

# 未知输出能力时的保守兼容值（可观测、非静默；仅用于协议必填字段）。
CONSERVATIVE_UNKNOWN_CAPABILITY_TOKENS = 4096

SOURCE_MODEL = "model"
SOURCE_PROVIDER = "provider"
SOURCE_GLOBAL = "global"
# 全局值来自历史默认（未经 operator 显式配置）：不是预算来源，不得作为硬边界发出。
SOURCE_GLOBAL_DEFAULT = "global_default"
# 全局值由 operator 显式配置（runtime.toml / .env / CLI / 进程环境）：构成显式预算来源。
SOURCE_GLOBAL_EXPLICIT = "global_explicit"
# 声明层完全无声明（model/provider/global 均无有效值）：不是预算来源。
SOURCE_NONE = "none"
SOURCE_CLIENT_EXPLICIT = "client_resolved_explicit"
# 协议必填判据（唯一权威实现；client 与只读投影共用）：仅这两类协议必填 max_tokens。
FIELD_REQUIRED_WIRE_PROTOCOLS: tuple[str, ...] = ("anthropic", "google")
# 字段可选的协议（openai）无显式预算时不发 max_tokens，由模型自身默认决定；
# 该来源不是本程序施加的边界，必须与"保守兼容值"区分开。
SOURCE_MODEL_DEFAULT = "model_default"
SOURCE_UNKNOWN = "unknown_capability_conservative"
SOURCE_DERIVED = "derived_window"

BOUND_CONTEXT_WINDOW = "context_window"
BOUND_COST_CAP = "cost_cap"

NOTE_WINDOW_UNVERIFIED = "window_unverified"
NOTE_HISTORICAL_DEFAULT_IGNORED = "historical_default_not_applied"

BLOCK_CONTEXT_EXHAUSTED = "context_window_exhausted"


@dataclass(frozen=True)
class OutputBudgetRequest:
    """一次请求的预算事实（每请求构造，不共享、不缓存）."""

    context_window: int | None = None
    input_tokens: int | None = None
    chars_per_token: float | None = None


@dataclass(frozen=True)
class OutputBudget:
    """一次请求的输出预算及其来源事实."""

    value: int | None
    source: str
    explicit: bool
    bounded_by: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()
    blocked_reason: str | None = None
    historical_default_value: int | None = None

    def as_metadata(self) -> dict[str, object]:
        return {
            "output_budget_tokens": self.value,
            "output_budget_source": self.source,
            "output_budget_explicit": self.explicit,
            "output_budget_bounded_by": list(self.bounded_by),
            "output_budget_notes": list(self.notes),
            "output_budget_blocked_reason": self.blocked_reason,
            "output_budget_historical_default_not_applied": self.historical_default_value,
        }


def _positive_int(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    ivalue = int(value)
    return ivalue if ivalue > 0 else None


def _non_negative_int(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    ivalue = int(value)
    return ivalue if ivalue >= 0 else None


def _positive_float(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    fvalue = float(value)
    return fvalue if fvalue > 0 else None


def estimate_input_tokens(
    messages: list[dict] | None,
    tools: list[dict] | None,
    *,
    chars_per_token: object,
) -> int | None:
    """按本次实际请求载荷估算输入占用（token）.

    只有调用方给出 chars_per_token 时才估算；否则返回 None（窗口事实不足，
    由调用方按 window_unverified 处理，不做无依据的窗口判定）。
    """
    cpt = _positive_float(chars_per_token)
    if cpt is None:
        return None
    try:
        raw = json.dumps(
            {"messages": messages or [], "tools": tools or []},
            ensure_ascii=False,
            default=str,
        )
    except (TypeError, ValueError):
        return None
    return int(math.ceil(len(raw) / cpt))


def resolve_output_budget(
    *,
    explicit_value: object = None,
    explicit_source: str | None = None,
    explicit: bool = True,
    historical_default_value: object = None,
    context_window: object = None,
    input_tokens: object = None,
    cost_cap_tokens: object = None,
    field_required: bool = False,
    conservative_unknown: object = CONSERVATIVE_UNKNOWN_CAPABILITY_TOKENS,
) -> OutputBudget:
    """解析单次输出预算；显式优先，历史默认不作边界，窗口耗尽 blocked."""

    notes: list[str] = []
    bounded_by: list[str] = []

    window = _positive_int(context_window)
    used = _non_negative_int(input_tokens)
    remaining = None if (window is None or used is None) else window - used
    if remaining is None:
        notes.append(NOTE_WINDOW_UNVERIFIED)

    historical = _positive_int(historical_default_value)

    if remaining is not None and remaining <= 0:
        return OutputBudget(
            value=None,
            source=explicit_source or SOURCE_UNKNOWN,
            explicit=bool(explicit),
            bounded_by=(BOUND_CONTEXT_WINDOW,),
            notes=tuple(notes),
            blocked_reason=BLOCK_CONTEXT_EXHAUSTED,
            historical_default_value=historical,
        )

    value = _positive_int(explicit_value) if explicit else None
    if value is not None:
        if remaining is not None and value > remaining:
            value = remaining
            bounded_by.append(BOUND_CONTEXT_WINDOW)
        cap = _positive_int(cost_cap_tokens)
        if cap is not None and value > cap:
            value = cap
            bounded_by.append(BOUND_COST_CAP)
        return OutputBudget(
            value=value,
            source=explicit_source or SOURCE_CLIENT_EXPLICIT,
            explicit=True,
            bounded_by=tuple(bounded_by),
            notes=tuple(notes),
            historical_default_value=historical,
        )

    # 无显式预算：历史默认不是预算来源，不得作为硬边界。
    if historical is not None:
        notes.append(NOTE_HISTORICAL_DEFAULT_IGNORED)
    if not field_required:
        return OutputBudget(
            value=None,
            source=SOURCE_MODEL_DEFAULT,
            explicit=False,
            bounded_by=tuple(bounded_by),
            notes=tuple(notes),
            historical_default_value=historical,
        )

    base = _positive_int(conservative_unknown) or CONSERVATIVE_UNKNOWN_CAPABILITY_TOKENS
    source = SOURCE_UNKNOWN
    if remaining is not None and base > remaining:
        base = remaining
        bounded_by.append(BOUND_CONTEXT_WINDOW)
        source = SOURCE_DERIVED
    cap = _positive_int(cost_cap_tokens)
    if cap is not None and base > cap:
        base = cap
        bounded_by.append(BOUND_COST_CAP)
    return OutputBudget(
        value=base,
        source=source,
        explicit=False,
        bounded_by=tuple(bounded_by),
        notes=tuple(notes),
        historical_default_value=historical,
    )


def output_budget_field_required(wire_protocol: object) -> bool:
    """协议是否必填 max_tokens（只读事实；client 与只读投影共用同一判据）.

    与历史内联判定逐字等价：只有 anthropic / google 必填；其余（openai、lms-chat、
    空串、None 与大小写变体）都是字段可选。
    """

    return wire_protocol in FIELD_REQUIRED_WIRE_PROTOCOLS


def _declared_positive_int(value: object) -> tuple[int | None, bool]:
    """声明值解析：``(值或 None, 是否非法)``；与注册表 ``_parse_model_max_tokens`` 同口径."""

    if value is None:
        return None, False
    candidate: Any = value
    try:
        parsed = int(candidate)
    except (TypeError, ValueError):
        return None, True
    if parsed <= 0:
        return None, True
    return parsed, False


def declared_output_budget_facts(
    *,
    model_max_tokens: object = None,
    provider_max_tokens: object = None,
    global_max_tokens: object = None,
    global_explicit: object = False,
) -> dict[str, Any]:
    """声明层（注册表/配置）输出预算只读事实——不是任何一次请求的解析结果.

    - 优先级与请求装配同源：model 优先于 provider 优先于 global 显式。
    - 历史默认（global_default）不是预算来源：declared_max_tokens=None 且 explicit=False，
      只如实记录 historical_default_value 供迁移/审计显示。
    - 非法声明值（非整数 / 非正数）按注册表加载口径视为未声明，并记入 invalid_inputs。
    - 调用方只读消费本事实；请求层解析仍只在 resolve_output_budget。
    """

    invalid: list[str] = []
    model_value, model_invalid = _declared_positive_int(model_max_tokens)
    if model_invalid:
        invalid.append("model_max_tokens")
    provider_value, provider_invalid = _declared_positive_int(provider_max_tokens)
    if provider_invalid:
        invalid.append("provider_max_tokens")
    global_value, global_invalid = _declared_positive_int(global_max_tokens)
    if global_invalid:
        invalid.append("global_max_tokens")
    explicit_global = bool(global_explicit)

    declared: int | None
    source: str
    explicit: bool
    historical: int | None
    if model_value is not None:
        declared, source, explicit, historical = model_value, SOURCE_MODEL, True, None
    elif provider_value is not None:
        declared, source, explicit, historical = (
            provider_value,
            SOURCE_PROVIDER,
            True,
            None,
        )
    elif explicit_global and global_value is not None:
        declared, source, explicit, historical = (
            global_value,
            SOURCE_GLOBAL_EXPLICIT,
            True,
            None,
        )
    elif global_value is not None:
        declared, source, explicit, historical = (
            None,
            SOURCE_GLOBAL_DEFAULT,
            False,
            global_value,
        )
    else:
        declared, source, explicit, historical = None, SOURCE_NONE, False, None

    return {
        "model_max_tokens": model_value,
        "provider_max_tokens": provider_value,
        "global_max_tokens": global_value,
        "global_explicit": explicit_global,
        "declared_max_tokens": declared,
        "declared_source": source,
        "explicit": explicit,
        "historical_default_value": historical,
        "invalid_inputs": invalid,
    }
