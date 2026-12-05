"""P0（Owner 裁决 2026-12-05 / V12-D-03）：已结算输出预算耗尽的**恢复链口径**与**有界请求变化**计划.

纯函数模块：不读引擎、不写盘、不发请求。事实缺失一律 unknown → 不得声称 wire 会变化
（fail-closed：不可变即退避/可见等待，不得以相同 wire 空转）。

两个口径：

1. **恢复链计数**（``chain_exhaustion_count``）：只统计**同一连续无进展恢复链**内的已结算
   输出预算耗尽事实。链在出现真实有效进展（durable ``tool.execution.receipt_committed``）
   或**新的人类任务**之后重置。durable 事实跨重启保留，故**重启不重置同链计数**（防空转），
   而历史耗尽也**不会永久封死**后续有真实进展/新任务。

   关键区分：队列派发的**接续提示**也是 ``message.appended(role=user)``，但它属于同一任务，
   **不得**重置链（否则连续耗尽失去有界保护）。判据：同一 run 窗口（以 ``run.end`` 切分）内
   存在 ``run.yield_continuation`` 接续事实 → 该窗口的人类输入是接续提示，不是新任务。
   ``run.end`` 缺失（崩溃）时窗口合并 → 保守地**少**重置（保 有界保护，fail-closed 方向）。

2. **请求变化计划**（``plan_wire_change``）：仅在**可证明** wire 会变化时给出目标推理档位
   （只降档，不换模型、不改预算、不改权限）；否则 ``changed=False``，调用方必须退避。
"""

from __future__ import annotations

from typing import Any

SCOPE_OUTPUT_BUDGET_EXHAUSTED = "output_budget_exhausted"
# V12-D-04（D19）：HTTP 2xx 流内错误（SSE error）已投递部分的 durable 事实 scope。
SCOPE_STREAM_ERROR_PARTIAL = "stream_error_partial"
# V12-D-05（D20）：HTTP 2xx 流内错误且**零已投递**的权威耗尽事实 scope
# （durable 事件 overload.exhausted + request.rejection_kind；不伪造 partial source）。
SCOPE_STREAM_ERROR_ZERO_DELIVERED = "stream_error_zero_delivered"
# 同一连续无进展恢复链的**全部**无进展事实（跨失败类型有界：不得靠交替失败类型绕过上限）。
NO_PROGRESS_SCOPES: tuple[str, ...] = (
    SCOPE_OUTPUT_BUDGET_EXHAUSTED,
    SCOPE_STREAM_ERROR_PARTIAL,
    SCOPE_STREAM_ERROR_ZERO_DELIVERED,
)
TRUNCATION_EVENT = "llm.truncation_partial"
OVERLOAD_EVENT = "overload.exhausted"
TOOL_RECEIPT_EVENT = "tool.execution.receipt_committed"
HUMAN_INGRESS_EVENT = "message.appended"
RUN_END_EVENT = "run.end"
CONTINUATION_EVENT = "run.yield_continuation"

# 链计数需要读取的 durable 事件类型（调用方按此谓词一次读取，避免多次读流）。
CHAIN_RELEVANT_EVENTS: tuple[str, ...] = (
    TRUNCATION_EVENT,
    OVERLOAD_EVENT,
    TOOL_RECEIPT_EVENT,
    HUMAN_INGRESS_EVENT,
    RUN_END_EVENT,
    CONTINUATION_EVENT,
)

BOUNDARY_TOOL_RECEIPT = "tool_receipt_committed"
BOUNDARY_HUMAN_INGRESS = "human_ingress"
BOUNDARY_NONE = "none"

# 有界保护：同一连续无进展恢复链内可写可接续交接的次数上限（Owner 授权默认 2 次即时自恢复）。
CHAIN_CONTINUATION_MAX = 2

_EFFORT_WIRE_CONTROL = "always_on_effort"
_EFFORT_MAP_CONTROL = "chat_template"

R_LEVELS_UNKNOWN = "effort_levels_unknown"
R_NOT_CONTROLLABLE = "effort_not_wire_controllable"
R_CURRENT_UNKNOWN = "current_effort_unknown"
R_CURRENT_NOT_DECLARED = "current_effort_not_declared"
R_AT_FLOOR = "effort_already_at_floor"
R_MAP_UNCHANGED = "effort_map_wire_unchanged"

KIND_EFFORT_STEP_DOWN = "effort_step_down"


def _event_type(event: Any) -> str:
    return str(getattr(event, "type", "") or "")


def _event_seq(event: Any) -> int:
    try:
        return int(getattr(event, "seq", 0) or 0)
    except (TypeError, ValueError):
        return 0


def _payload(event: Any) -> dict[str, Any]:
    payload = getattr(event, "payload", None)
    return payload if isinstance(payload, dict) else {}


def _is_user_ingress(event: Any) -> bool:
    return (
        _event_type(event) == HUMAN_INGRESS_EVENT
        and str(_payload(event).get("role") or "") == "user"
    )


def _is_exhaustion(event: Any, scopes: tuple[str, ...]) -> bool:
    """本事件是否为指定 scope 的无进展事实.

    - ``llm.truncation_partial``：按 ``payload.scope`` 判定（已投递部分 / 输出预算耗尽）；
    - ``overload.exhausted``（V12-D-05）：按 ``payload.request.rejection_kind`` 判定——
      只计**零已投递流内错误**；既有 ``http_overload`` 形态不计入无进展链（契约不变）。
    """
    etype = _event_type(event)
    if etype == TRUNCATION_EVENT:
        return str(_payload(event).get("scope") or "") in scopes
    if etype == OVERLOAD_EVENT:
        request = _payload(event).get("request")
        kind = str(request.get("rejection_kind") or "") if isinstance(request, dict) else ""
        return bool(kind) and kind in scopes
    return False


def chain_exhaustion_count(
    events: Any, *, scopes: tuple[str, ...] = (SCOPE_OUTPUT_BUDGET_EXHAUSTED,)
) -> tuple[int, dict[str, Any]]:
    """同一连续无进展恢复链内指定 scope 的事实条数（纯函数）.

    ``events`` 为本会话 durable 事件（任意可迭代；调用方负责"读不到即不可判定"）。
    返回 ``(count, facts)``；``facts`` 记录链边界事实，供回执/UI 只读消费。
    ``scopes`` 缺省只计已结算输出预算耗尽（V12-D-03 行为不变）；V12-D-04 传
    ``NO_PROGRESS_SCOPES`` 使流内错误与输出预算耗尽**共用**同一有界链。
    """

    rows = sorted(
        ((_event_seq(event), _event_type(event), event) for event in (events or [])),
        key=lambda row: row[0],
    )
    # 第一遍：按 run 窗口判定"新任务"人类输入（窗口内无接续事实才算新任务）。
    window_ingress: list[int] = []
    window_has_continuation = False
    new_task_ingress: list[int] = []
    for seq, etype, event in rows:
        if etype == CONTINUATION_EVENT:
            window_has_continuation = True
            continue
        if _is_user_ingress(event):
            window_ingress.append(seq)
            continue
        if etype == RUN_END_EVENT:
            if not window_has_continuation:
                new_task_ingress.extend(window_ingress)
            window_ingress = []
            window_has_continuation = False
    if not window_has_continuation:
        new_task_ingress.extend(window_ingress)

    boundary_seq = 0
    boundary_kind = BOUNDARY_NONE
    exhaustion_seqs: list[int] = []
    for seq, etype, event in rows:
        if etype == TOOL_RECEIPT_EVENT:
            if seq > boundary_seq:
                boundary_seq, boundary_kind = seq, BOUNDARY_TOOL_RECEIPT
            continue
        if _is_exhaustion(event, scopes):
            exhaustion_seqs.append(seq)
    for seq in new_task_ingress:
        if seq > boundary_seq:
            boundary_seq, boundary_kind = seq, BOUNDARY_HUMAN_INGRESS
    count = sum(1 for seq in exhaustion_seqs if seq > boundary_seq)
    return count, {
        "chain_boundary_seq": boundary_seq,
        "chain_boundary_kind": boundary_kind,
        "chain_exhaustion_total": len(exhaustion_seqs),
        "chain_new_task_ingress": len(new_task_ingress),
    }


def _normalized_levels(supported: Any) -> tuple[str, ...]:
    if not isinstance(supported, (list, tuple)):
        return ()
    out: list[str] = []
    for item in supported:
        text = str(item or "").strip().lower()
        if text and text not in out:
            out.append(text)
    return tuple(out)


def _normalized_map(effort_map: Any) -> dict[str, str]:
    if not isinstance(effort_map, dict):
        return {}
    return {str(key or "").strip().lower(): str(value or "") for key, value in effort_map.items()}


def plan_wire_change(
    *,
    control: Any,
    supported_efforts: Any,
    current_effort: Any,
    effort_map: Any = None,
) -> dict[str, Any]:
    """可证明的请求变化计划：只降推理档位（不改模型/预算/权限）.

    ``changed=False`` 时调用方**不得**发相同 wire（退避/可见等待）。
    """

    levels = _normalized_levels(supported_efforts)
    control_text = str(control or "").strip().lower()
    current = str(current_effort or "").strip().lower()
    facts: dict[str, Any] = {
        "control": control_text or "unknown",
        "supported_efforts": list(levels),
        "current_effort": current or "unknown",
    }
    base = {"changed": False, "kind": "", "target_effort": "", "facts": facts}
    if not levels:
        return {**base, "reason": R_LEVELS_UNKNOWN}
    if control_text not in {_EFFORT_WIRE_CONTROL, _EFFORT_MAP_CONTROL}:
        return {**base, "reason": R_NOT_CONTROLLABLE}
    if not current:
        return {**base, "reason": R_CURRENT_UNKNOWN}
    if current not in levels:
        return {**base, "reason": R_CURRENT_NOT_DECLARED}
    index = levels.index(current)
    if index <= 0:
        return {**base, "reason": R_AT_FLOOR}
    target = levels[index - 1]
    if control_text == _EFFORT_MAP_CONTROL:
        mapping = _normalized_map(effort_map)
        current_wire = mapping.get(current) or ""
        target_wire = mapping.get(target) or ""
        if not current_wire or not target_wire or current_wire == target_wire:
            return {**base, "reason": R_MAP_UNCHANGED}
    return {
        "changed": True,
        "kind": KIND_EFFORT_STEP_DOWN,
        "target_effort": target,
        "reason": "",
        "facts": facts,
    }
