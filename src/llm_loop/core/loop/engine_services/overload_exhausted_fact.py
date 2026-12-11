"""V12-529-D4: 权威过载耗尽事实（overload.exhausted）——run 终态前持久化的唯一准入事实源.

设计（v1.2 §11.2 L02 / §11.3 L03；V12-529-D4 派工）:
- 只对 client 标注的真实「整响应级过载拒绝 + 有界重试耗尽」写权威事实；engine 不得从
  HTTP 状态自行推断（client 标注是唯一事实源）。
- 无 queue_id（普通直接发送）同样写：事实与账本登记解耦，B 侧准入只采信本事件。
- 缺失值一律显式 ``unknown``；不伪造 Goal/Task/预算/权限，不以空串或 0 冒充已知。
- 持久化失败（事件写入返回 None / 抛异常 / 事件存储未启用）→ 不得宣称可恢复：
  调用方不得据此登记可恢复交接。
- 取消 / 永久配额 / 鉴权 / 部分输出 / 未知或未结算副作用 / 未知代次 / 未知 ingress /
  未知预算或权限 → ``auto_recoverable=False`` + 机器可读原因，绝不进入自动恢复。
- 副作用结算事实只读既有 durable 事件流（``tool.execution.*``），不新建账本；
  B 侧准入仍独立复核。
- payload 不含凭据、响应体与消息正文。
"""

from __future__ import annotations

import contextlib
import math
import re
import time
from typing import Any

EVENT_TYPE = "overload.exhausted"
SCHEMA = "overload.exhausted/v1"
FACT_SOURCE = "engine:overload.exhausted"
UNKNOWN = "unknown"

# 不可自动恢复原因（机器可读 token；B 侧准入与 UI 直接消费）
NR_REQUEST_FACTS_UNKNOWN = "request_facts_unknown"
NR_STATUS_NOT_RECOVERABLE = "status_not_recoverable"
NR_ABORT_NOT_RECOVERABLE = "abort_reason_not_recoverable"
NR_PARTIAL_OUTPUT = "output_before_rejection"
NR_GENERATION_UNKNOWN = "run_generation_unknown"
NR_INGRESS_UNBOUND = "ingress_binding_unknown"
NR_RUN_CANCELLED = "run_cancelled"
NR_SIDE_EFFECTS_UNAVAILABLE = "side_effect_facts_unavailable"
NR_UNSETTLED_SIDE_EFFECTS = "unsettled_side_effects"
NR_PERMISSION_FACTS_UNKNOWN = "permission_facts_unknown"
NR_BUDGET_FACTS_UNKNOWN = "budget_facts_unknown"
NR_TASK_BUDGET_NOT_ACTIVE = "task_budget_not_active"
# V12-D-05（D20）：零已投递流内错误的同链有界闸（仅作用于该拒绝形态）。
NR_CHAIN_BOUNDED = "chain_bounded"
NR_CHAIN_FACTS_UNKNOWN = "chain_facts_unknown"

# V12-D-05（D20）：拒绝形态（client 标注；engine 不从 HTTP 状态自行推断）。
# 缺省（既有事实形态无该字段）按 http_overload 处理——D20 之前的 client 只产生该形态。
REJECTION_KIND_HTTP_OVERLOAD = "http_overload"
REJECTION_KIND_STREAM_ERROR_ZERO_DELIVERED = "stream_error_zero_delivered"
_KNOWN_REJECTION_KINDS = frozenset(
    {REJECTION_KIND_HTTP_OVERLOAD, REJECTION_KIND_STREAM_ERROR_ZERO_DELIVERED}
)
# 零已投递流内错误可自动恢复的 abort_reason（其余一律不可恢复）。
_RECOVERABLE_STREAM_ERROR_ABORTS = frozenset(
    {"stream_error_retries_exhausted", "stream_error_no_bounded_retry"}
)

_RECOVERABLE_STATUS = frozenset({429, 503, 529})
_NON_RECOVERABLE_ABORTS = frozenset({"cancelled", "output_seen", "not_overload"})
_SAFE_CODE_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
_SETTLED_REF_LIMIT = 20
_MISSING = object()


def _safe_code(value: Any) -> str:
    if isinstance(value, bool) or value is None:
        return UNKNOWN
    text = str(value)
    return text if _SAFE_CODE_RE.match(text) else UNKNOWN


def _int_or_unknown(value: Any) -> Any:
    if isinstance(value, bool) or not isinstance(value, int):
        return UNKNOWN
    return value


def _retry_after_facts(exc: BaseException) -> tuple[Any, str]:
    if not hasattr(exc, "retry_after_seconds"):
        return UNKNOWN, "unknown"
    raw = getattr(exc, "retry_after_seconds", None)
    if raw is None:
        return None, "absent"
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return UNKNOWN, "malformed"
    number = float(raw)
    if not math.isfinite(number) or number < 0:
        return UNKNOWN, "malformed"
    return number, "present"


def _is_tool_execution_event(event: Any) -> bool:
    return str(getattr(event, "type", "")).startswith("tool.execution.")


def scan_tool_settlement(
    event_store: Any, session_id: str, *, ref_limit: int = _SETTLED_REF_LIMIT
) -> dict[str, Any]:
    """只读扫描会话事件流的工具结算事实（与 B 侧同源 durable 事实，不新建账本）.

    读不到 / 禁用 / 有损坏行 → ``status="unknown"``（调用方必须按未知副作用处理）。
    未结算（started 或 effect_prepared 且无 finished）= 副作用结果未知。
    """
    out: dict[str, Any] = {
        "status": "unknown",
        "reason": "",
        "stream_last_seq": UNKNOWN,
        "tool_events_max_seq": 0,
        "settled_count": 0,
        "settled_refs": [],
        "refs_truncated": False,
        "unsettled": [],
        "pending_receipt_recovery": [],
    }
    if event_store is None or not bool(getattr(event_store, "enabled", False)):
        out["reason"] = "event_store_disabled"
        return out
    try:
        if not bool(event_store.exists(session_id)):
            out["reason"] = "session_events_missing"
            return out
        reader = getattr(event_store, "read_matching", None)
        if callable(reader):
            # ``callable()`` 收窄后 pyright 只知返回 object；真实类型由事件存储契约决定
            # （事件序列或 None）。用显式 Any 承接后再 list()，运行期行为逐字不变。
            raw_events: Any = reader(session_id, _is_tool_execution_event)
            events = list(raw_events or [])
        else:
            events = [
                event
                for event in (event_store.read(session_id) or [])
                if _is_tool_execution_event(event)
            ]
    except Exception as exc:  # noqa: BLE001 — 读不到即不可判定
        out["reason"] = f"event_read_failed:{type(exc).__name__}"
        return out
    if int(getattr(event_store, "last_read_skipped", 0) or 0) > 0:
        out["reason"] = "event_stream_has_skipped_lines"
        return out
    try:
        out["stream_last_seq"] = int(event_store.last_seq(session_id))
    except Exception:  # noqa: BLE001 — 末序号不可读不影响结算判定
        out["stream_last_seq"] = UNKNOWN

    states: dict[str, dict[str, Any]] = {}
    settled: list[dict[str, Any]] = []
    max_seq = 0
    for event in events:
        seq = int(getattr(event, "seq", 0) or 0)
        max_seq = max(max_seq, seq)
        etype = str(getattr(event, "type", ""))
        payload = getattr(event, "payload", None) or {}
        execution_id = str(payload.get("execution_id") or "")
        if not execution_id:
            continue
        state = states.setdefault(execution_id, {"seq": seq})
        state["seq"] = min(int(state.get("seq") or seq), seq)
        if etype == "tool.execution.started":
            state["started"] = True
        elif etype == "tool.execution.finished":
            state["finished"] = True
        elif etype == "tool.execution.effect_prepared":
            state["effect_prepared"] = True
        elif etype == "tool.execution.receipt_committed":
            state["committed"] = True
            settled.append(
                {
                    "execution_id": execution_id,
                    "seq": seq,
                    "result_state_sha256": str(payload.get("result_state_sha256") or ""),
                }
            )
    for execution_id, state in sorted(
        states.items(), key=lambda kv: int(kv[1].get("seq") or 0)
    ):
        if state.get("committed"):
            continue
        if not state.get("finished") and (state.get("started") or state.get("effect_prepared")):
            out["unsettled"].append(execution_id)
        elif state.get("finished"):
            out["pending_receipt_recovery"].append(execution_id)
    settled.sort(key=lambda row: int(row["seq"]))
    out["settled_count"] = len(settled)
    out["settled_refs"] = settled[-ref_limit:] if ref_limit > 0 else []
    out["refs_truncated"] = len(settled) > len(out["settled_refs"])
    out["tool_events_max_seq"] = max_seq
    out["status"] = "known"
    return out


def resolve_round_budget(engine: Any, rounds: Any) -> dict[str, Any]:
    """本 run 的轮次预算事实（真实生效上限 + 来源；不可解析即 unknown）."""
    try:
        used = max(0, int(rounds))
    except Exception:  # noqa: BLE001
        used = 0
    out: dict[str, Any] = {
        "status": "unknown",
        "rounds_used": used,
        "max_iterations": UNKNOWN,
        "source": UNKNOWN,
        "runtime_override": UNKNOWN,
        "rounds_remaining": UNKNOWN,
    }
    try:
        raw_limit = engine._runtime_max_iterations()
    except Exception:  # noqa: BLE001 — 上限不可读即不得推断剩余预算
        return out
    try:
        source = str(getattr(engine.settings, "max_iterations_source", "") or "") or UNKNOWN
    except Exception:  # noqa: BLE001
        source = UNKNOWN
    try:
        runtime = getattr(engine, "runtime", None)
        override: Any = bool(runtime is not None and runtime.is_overridden("max_iterations"))
    except Exception:  # noqa: BLE001
        override = UNKNOWN
    # L01.3：接续 run 的预算是"原预算扣除已用轮次"，来源不是 settings（不可刷新）。
    try:
        bucket = engine._run_state()
        continuation = bool(getattr(bucket, "continuation_round_budget_set", False))
    except Exception:  # noqa: BLE001
        continuation = False
    if continuation:
        source = "continuation_remaining"
        override = False
    if raw_limit is None:
        # L01.1：确证历史默认的普通任务不设固定总轮次硬停（不是 unknown，也不是超大整数）。
        out.update(
            {
                "status": "no_fixed_limit",
                "max_iterations": None,
                "source": source,
                "runtime_override": override,
                "rounds_remaining": None,
            }
        )
        return out
    try:
        limit = int(raw_limit)
    except Exception:  # noqa: BLE001
        return out
    if limit <= 0:
        return out
    out.update(
        {
            "status": "known",
            "max_iterations": limit,
            "source": source,
            "runtime_override": override,
            "rounds_remaining": max(0, limit - used),
        }
    )
    return out


def resolve_task_budget() -> dict[str, Any]:
    """已绑定任务预算的授权/剩余事实（未绑定=not_bound；读不到=unknown）."""
    not_bound = {
        "status": "not_bound",
        "reason": "",
        "budget_id": UNKNOWN,
        "phase": "not_bound",
    }
    try:
        from llm_loop.resources.task_budget_dispatch import active_task_budget
    except Exception as exc:  # noqa: BLE001
        return {
            "status": "unknown",
            "reason": f"task_budget_module_unavailable:{type(exc).__name__}",
            "budget_id": UNKNOWN,
            "phase": UNKNOWN,
        }
    try:
        execution = active_task_budget()
    except Exception as exc:  # noqa: BLE001
        return {
            "status": "unknown",
            "reason": f"task_budget_probe_failed:{type(exc).__name__}",
            "budget_id": UNKNOWN,
            "phase": UNKNOWN,
        }
    if execution is None:
        return not_bound
    budget_id = str(getattr(execution, "budget_id", "") or "") or UNKNOWN
    try:
        snapshot = execution.store.read(execution.budget_id)
    except Exception as exc:  # noqa: BLE001
        return {
            "status": "unknown",
            "reason": f"task_budget_snapshot_unreadable:{type(exc).__name__}",
            "budget_id": budget_id,
            "phase": UNKNOWN,
        }
    if not isinstance(snapshot, dict):
        return {
            "status": "unknown",
            "reason": "task_budget_snapshot_invalid",
            "budget_id": budget_id,
            "phase": UNKNOWN,
        }
    grant_raw = snapshot.get("grant")
    grant: dict[str, Any] = grant_raw if isinstance(grant_raw, dict) else {}
    reservations = snapshot.get("reservations")
    out: dict[str, Any] = {
        "status": "known",
        "reason": "",
        "budget_id": budget_id,
        "phase": str(snapshot.get("phase") or UNKNOWN),
        "revision": _int_or_unknown(snapshot.get("revision")),
        "stop_reason": str(snapshot.get("stop_reason") or ""),
        "deadline_epoch_s": grant.get("deadline_epoch_s", UNKNOWN),
        "profile": str(grant.get("profile") or ""),
        "provider_identity": str(grant.get("provider_identity") or ""),
        "exact_model_ref": str(grant.get("exact_model_ref") or ""),
        "human_turn_ref": str(grant.get("human_turn_ref") or ""),
        "reservations": len(reservations) if isinstance(reservations, dict) else UNKNOWN,
    }
    # 数值剩余（只读 report；读不到即 numeric_status=unknown，调用方不得推断剩余）。
    out["numeric_status"] = "unknown"
    out["remaining"] = {}
    limits_raw = grant.get("limits")
    limits: dict[str, Any] | None = limits_raw if isinstance(limits_raw, dict) else None
    report: Any = None
    if limits is not None:
        try:
            report = execution.store.report(execution.budget_id)
        except Exception:  # noqa: BLE001 — 数值事实不可读即未知
            report = None
    if isinstance(limits, dict) and isinstance(report, dict):
        used_raw = report.get("used_or_reserved")
        used: dict[str, Any] = used_raw if isinstance(used_raw, dict) else {}
        remaining: dict[str, Any] = {}
        numeric_ok = True
        for dim, ceiling in limits.items():
            if ceiling is None:
                remaining[dim] = None
                continue
            if isinstance(ceiling, bool) or not isinstance(ceiling, int):
                numeric_ok = False
                break
            used_value = used.get(dim, 0)
            if isinstance(used_value, bool) or not isinstance(used_value, int):
                numeric_ok = False
                break
            remaining[dim] = int(ceiling) - int(used_value)
        if numeric_ok:
            out["numeric_status"] = "known"
            out["remaining"] = remaining
            out["outstanding_or_unknown"] = list(report.get("outstanding_or_unknown") or [])
            out["over_limit_dimensions"] = list(report.get("over_limit_dimensions") or [])
    return out


def build_exhausted_facts(
    *,
    session_id: str,
    run_generation: str,
    exc: BaseException,
    rounds: Any,
    turn_metadata: dict[str, Any] | None,
    turn_ref: Any,
    ingress_event_seq: Any,
    session_model_override: Any,
    fallback_receipt: Any,
    round_budget: dict[str, Any],
    task_budget: dict[str, Any],
    settlement: dict[str, Any],
    run_cancelled: Any,
    chain_bound: dict[str, Any] | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """装配权威事实 payload（纯事实；可恢复性判定与原因 token 一并落盘）.

    V12-D-05（D20）：``chain_bound`` 只作用于 ``stream_error_zero_delivered`` 拒绝形态
    （同链有界即时尝试；达上限 → ``NR_CHAIN_BOUNDED`` + 可见退避/可恢复等待，**不是**
    永久终止）。既有 ``http_overload`` 形态的判定逐字不变（链闸 ``not_applicable``）。
    """
    metadata = turn_metadata if isinstance(turn_metadata, dict) else {}
    client_facts = getattr(exc, "overload_facts", None)
    client_facts = dict(client_facts) if isinstance(client_facts, dict) else None

    queue_id = str(metadata.get("human_turn_queue_id") or "") or UNKNOWN
    channel = str(metadata.get("ingress_channel") or "") or UNKNOWN
    entry = str(metadata.get("ingress_entry") or "") or UNKNOWN
    ingress_credible = bool(queue_id != UNKNOWN or (channel != UNKNOWN and entry != UNKNOWN))
    if metadata.get("ingress_delegated") is True:
        ingress_kind: Any = "delegated"
    elif channel != UNKNOWN:
        ingress_kind = "human"
    else:
        ingress_kind = UNKNOWN
    ingress = {
        "queue_id": queue_id,
        "channel": channel,
        "entry": entry,
        "turn_ref": _int_or_unknown(turn_ref),
        "event_seq": _int_or_unknown(ingress_event_seq),
        "kind": ingress_kind,
        "credible": ingress_credible,
        "source": "engine:turn_metadata" if metadata else "engine:turn_metadata_absent",
    }

    def _client_str(name: str) -> Any:
        value = client_facts.get(name) if client_facts else None
        text = value if isinstance(value, str) else ""
        return text or UNKNOWN

    def _client_int(name: str) -> Any:
        value = client_facts.get(name) if client_facts else None
        return _int_or_unknown(value)

    status_raw = getattr(exc, "status_code", None)
    status_value: Any = (
        status_raw
        if isinstance(status_raw, int) and not isinstance(status_raw, bool)
        else UNKNOWN
    )
    abort_reason = str(getattr(exc, "overload_abort_reason", "") or "") or UNKNOWN
    retries_raw = getattr(exc, "overload_attempts", None)
    retries_value: Any = (
        max(0, retries_raw)
        if isinstance(retries_raw, int) and not isinstance(retries_raw, bool)
        else UNKNOWN
    )
    retry_after_value, retry_after_status = _retry_after_facts(exc)
    output_seen = client_facts.get("output_seen") if client_facts else None
    if not isinstance(output_seen, bool):
        output_seen = UNKNOWN
    output_budget = client_facts.get("output_budget") if client_facts else None
    if not isinstance(output_budget, dict):
        output_budget = UNKNOWN

    # V12-D-05（D20）：拒绝形态取自 client 标注事实；缺省按既有 http_overload 形态处理
    # （D20 之前的 client 只产生该形态，durable 旧事实亦无该字段）。
    rejection_kind_raw = client_facts.get("rejection_kind") if client_facts else None
    rejection_kind = (
        rejection_kind_raw
        if isinstance(rejection_kind_raw, str) and rejection_kind_raw in _KNOWN_REJECTION_KINDS
        else REJECTION_KIND_HTTP_OVERLOAD
    )
    is_stream_error_zero = rejection_kind == REJECTION_KIND_STREAM_ERROR_ZERO_DELIVERED

    if session_model_override is _MISSING:
        override_value: Any = UNKNOWN
        override_strict = False
    elif session_model_override is None:
        override_value = None
        override_strict = False
    elif isinstance(session_model_override, str) and session_model_override:
        override_value = session_model_override
        override_strict = True
    else:
        override_value = UNKNOWN
        override_strict = False

    request = {
        "model": _client_str("model"),
        "provider": _client_str("provider"),
        "wire_protocol": _client_str("wire_protocol"),
        "rejection_kind": rejection_kind,
        "session_model_override": override_value,
        "override_strict": override_strict,
        "fallback_receipt": fallback_receipt if isinstance(fallback_receipt, dict) else None,
        "status_code": status_value,
        "provider_code": _safe_code(getattr(exc, "provider_code", None)),
        "abort_reason": abort_reason,
        "physical_attempts": _client_int("physical_attempts"),
        "overload_retries_used": retries_value,
        "overload_retry_max": _client_int("overload_retry_max"),
        "attempt_cap": _client_int("attempt_cap"),
        "retry_after_s": retry_after_value,
        "retry_after_status": retry_after_status,
        "output_before_rejection": output_seen,
        "output_seen_source": _client_str("output_seen_source"),
        "tool_dispatch_this_round": "not_reached",
    }

    budget: dict[str, Any] = {
        "status": "known",
        "output_budget": output_budget,
        "rounds": round_budget,
        "task_budget": task_budget,
        # L01.1：迁移后普通任务不设固定总轮次硬停——这是**已知**授权状态（不是 unknown）。
        # 曾把 no_fixed_limit 打成 budget.status=unknown → NR_BUDGET_FACTS_UNKNOWN →
        # 普通任务过载自动恢复全被阻断（B 准入要求 budget.status=="known"）。
        # B/UI 凭本字段区分"无固定上限"与"已知有限预算"，不得据此推断有限剩余。
        "no_fixed_round_limit": str(round_budget.get("status") or "") == "no_fixed_limit",
    }
    if (
        not isinstance(output_budget, dict)
        or round_budget.get("status") not in ("known", "no_fixed_limit")
        or task_budget.get("status") not in ("not_bound", "known")
    ):
        budget["status"] = "unknown"

    permission: dict[str, Any] = {
        "status": "known",
        "ingress_credential": bool(channel != UNKNOWN and entry != UNKNOWN),
        "run_cancelled": run_cancelled if isinstance(run_cancelled, bool) else UNKNOWN,
        "task_budget_phase": task_budget.get("phase", UNKNOWN),
    }
    if not isinstance(run_cancelled, bool) or task_budget.get("status") not in (
        "not_bound",
        "known",
    ):
        permission["status"] = "unknown"

    tool_receipts = dict(settlement)
    tool_receipts["this_round"] = "not_reached"

    reasons: list[str] = []
    if client_facts is None:
        reasons.append(NR_REQUEST_FACTS_UNKNOWN)
    if is_stream_error_zero:
        # V12-D-05（D20）：HTTP 2xx + 流内 error 且零已投递——只接受真实 2xx 状态与明确的
        # 可恢复 abort_reason；异常自身已投递输出（正文/思考/工具 delta）一律不得按零已投递恢复。
        if not isinstance(status_value, int) or not (200 <= status_value < 300):
            reasons.append(NR_STATUS_NOT_RECOVERABLE)
        if abort_reason == UNKNOWN or abort_reason not in _RECOVERABLE_STREAM_ERROR_ABORTS:
            reasons.append(NR_ABORT_NOT_RECOVERABLE)
        if bool(getattr(exc, "delivered_output", False)):
            reasons.append(NR_PARTIAL_OUTPUT)
    else:
        if not isinstance(status_value, int) or status_value not in _RECOVERABLE_STATUS:
            reasons.append(NR_STATUS_NOT_RECOVERABLE)
        if abort_reason == UNKNOWN or abort_reason in _NON_RECOVERABLE_ABORTS:
            reasons.append(NR_ABORT_NOT_RECOVERABLE)
    if output_seen is not False:
        reasons.append(NR_PARTIAL_OUTPUT)
    if not run_generation:
        reasons.append(NR_GENERATION_UNKNOWN)
    if not ingress_credible:
        reasons.append(NR_INGRESS_UNBOUND)
    if run_cancelled is not False:
        reasons.append(NR_RUN_CANCELLED)
    if settlement.get("status") != "known":
        reasons.append(NR_SIDE_EFFECTS_UNAVAILABLE)
    elif settlement.get("unsettled"):
        reasons.append(NR_UNSETTLED_SIDE_EFFECTS)
    if permission["status"] != "known":
        reasons.append(NR_PERMISSION_FACTS_UNKNOWN)
    if budget["status"] != "known":
        reasons.append(NR_BUDGET_FACTS_UNKNOWN)
    if task_budget.get("status") == "known" and str(task_budget.get("phase") or "").lower() != "active":
        reasons.append(NR_TASK_BUDGET_NOT_ACTIVE)

    # V12-D-05（D20）：同链有界闸——只作用于零已投递流内错误（既有 http_overload 契约不变）。
    # 读不到链计数即不可判定 → 不可自动恢复（fail-closed）；达上限 → 可见退避/可恢复等待。
    chain: dict[str, Any] = {
        "status": "not_applicable",
        "scope": UNKNOWN,
        "prior": UNKNOWN,
        "max": UNKNOWN,
        "reason": "",
    }
    if is_stream_error_zero:
        bound = chain_bound if isinstance(chain_bound, dict) else None
        prior_raw = bound.get("prior") if bound else None
        max_raw = bound.get("max") if bound else None
        chain = {
            "status": "unknown",
            "scope": REJECTION_KIND_STREAM_ERROR_ZERO_DELIVERED,
            "prior": UNKNOWN,
            "max": _int_or_unknown(max_raw),
            "reason": str((bound or {}).get("reason") or ""),
        }
        if (
            not isinstance(prior_raw, int)
            or isinstance(prior_raw, bool)
            or not isinstance(max_raw, int)
            or isinstance(max_raw, bool)
            or int(max_raw) <= 0
        ):
            reasons.append(NR_CHAIN_FACTS_UNKNOWN)
        else:
            chain["status"] = "known"
            chain["prior"] = int(prior_raw)
            if int(prior_raw) >= int(max_raw):
                reasons.append(NR_CHAIN_BOUNDED)

    # 恢复形态（可见事实；B/UI 只读消费）：可接续 / 可见退避（可恢复等待）/ 需属主处置。
    if not reasons:
        recovery = {
            "mode": "continuation",
            "condition": "queue_issued_claim_new_generation",
        }
    elif NR_CHAIN_BOUNDED in reasons:
        recovery = {
            "mode": "visible_backoff",
            "condition": "chain_resets_on_real_progress_or_new_human_task",
        }
    else:
        recovery = {"mode": "none", "condition": "owner_action_required"}

    try:
        unfinished_round = max(0, int(rounds))
    except Exception:  # noqa: BLE001
        unfinished_round = 0

    return {
        "schema": SCHEMA,
        "fact_source": FACT_SOURCE,
        "recorded_at": float(now) if now is not None else time.time(),
        "session_id": str(session_id),
        "run_generation": str(run_generation) if run_generation else UNKNOWN,
        "ingress": ingress,
        "request": request,
        "round": {"unfinished_round": unfinished_round, "rounds_used": unfinished_round},
        "goal_id": UNKNOWN,
        "task_id": UNKNOWN,
        "goal_task_source": "engine:no_authoritative_source",
        "budget": budget,
        "permission": permission,
        "tool_receipts": tool_receipts,
        "chain": chain,
        "recovery": recovery,
        "auto_recoverable": not reasons,
        "not_recoverable_reasons": reasons,
    }


def record_overload_exhausted_fact(
    engine: Any,
    *,
    session_id: str,
    exc: BaseException,
    rounds: Any,
    sess: Any = None,
    turn_metadata: dict[str, Any] | None = None,
    run_cancelled: Any = None,
    chain_bound: dict[str, Any] | None = None,
    now: float | None = None,
) -> dict[str, Any] | None:
    """在 run 终态前持久化权威耗尽事实；返回回执（非耗尽 / 本 run 已写 → None）.

    回执 ``persisted=False`` 表示权威事实未落盘：调用方不得据此宣称可恢复
    （不得登记可恢复交接）。
    """
    if not bool(getattr(exc, "overload_exhausted", False)):
        return None
    try:
        bucket = engine._run_state()
    except Exception:  # noqa: BLE001 — 无活跃 run 状态桶
        bucket = None
    if bucket is not None and bool(getattr(bucket, "overload_exhausted_fact_recorded", False)):
        return None

    try:
        from llm_loop.core.run_context import current_run_generation

        run_generation = str(current_run_generation.get() or "")
    except Exception:  # noqa: BLE001 — 代次不可读即按未知处理
        run_generation = ""

    override: Any = _MISSING
    if sess is not None and hasattr(sess, "model_override"):
        override = sess.model_override

    payload = build_exhausted_facts(
        session_id=str(session_id),
        run_generation=run_generation,
        exc=exc,
        rounds=rounds,
        turn_metadata=turn_metadata,
        turn_ref=getattr(bucket, "current_turn_ref", None) if bucket is not None else None,
        ingress_event_seq=(
            getattr(bucket, "active_run_ingress_event_seq", None) if bucket is not None else None
        ),
        session_model_override=override,
        fallback_receipt=(
            getattr(bucket, "fallback_receipt", None) if bucket is not None else None
        ),
        round_budget=resolve_round_budget(engine, rounds),
        task_budget=resolve_task_budget(),
        settlement=scan_tool_settlement(getattr(engine, "_event_store", None), str(session_id)),
        run_cancelled=run_cancelled,
        chain_bound=chain_bound,
        now=now,
    )

    event = None
    try:
        event = engine._event_append(str(session_id), EVENT_TYPE, payload)
    except Exception:  # noqa: BLE001 — 写入异常即未持久化
        event = None
    persisted = event is not None
    if persisted and bucket is not None:
        # 幂等标记失败不影响已落盘事实
        with contextlib.suppress(Exception):
            bucket.overload_exhausted_fact_recorded = True
    return {
        "event_type": EVENT_TYPE,
        "persisted": persisted,
        "seq": int(getattr(event, "seq", 0) or 0) if persisted else None,
        "auto_recoverable": bool(payload["auto_recoverable"]) and persisted,
        "not_recoverable_reasons": list(payload["not_recoverable_reasons"]),
        "payload": payload,
    }
