"""过载耗尽可恢复交接（V12-P0-529-B）——判据、只读结算扫描与 D 侧入口.

事故（2026-12-04 18:22）：第 47 轮 HTTP 529 零重试直接 llm_error/run_incomplete，
整轮未完成工作只能靠人重发。D 批（lane-e5a581c8）负责 client/engine 通用过载与
首选/严格模型策略；本模块只补「耗尽之后怎么不丢」，且不新建协调层：

- 账本 = 既有 HumanTurnQueue（扩展字段与 ``handoff_pending`` 状态，不建第二账本）：
  耗尽点原子结算原条目（run 释放，不占全局槽）并写入唯一交接项；交接项是非活跃态，
  不进 FIFO、不阻塞人类轮次、任何领取方都不能直接领取。
- 到期：既有 bounded tick 调 ``promote_due_handoffs``，先做只读判据（未到期 / 链上
  次数 / 未结算副作用 / 状态不可读 / 已被更新 run 取代 / 授权撤销或不可读），
  通过才 CAS 提升为 ``queued``；任一不确定一律 HOLD（留 pending + reason_code +
  有界 recheck_at 或终态标记），不重放、不接管。
- 幂等：记录面按 (session, overload_handoff, 原 queue_id + run_generation) 查重；
  提升面按 handoff_id + facts sha256 CAS；领取面仅 server-fallback，且 admission
  过期即降级回 pending 重新判据，启动尝试有界。
- 长 Retry-After 不早发：next_at = now + max(有界退避, Retry-After)，到期前既不提升
  也不领取（领取闸再核一次）。
- 重启：交接项是 durable JSON 事实，重启后按原事实恢复，无内存态依赖。

D 侧最小接口（仅此一处调用，其余全在 B 侧既有路径）::

    receipt = record_overload_handoff(
        hq, session_id=..., queue_id=..., run_generation=...,
        reason="overload_exhausted",      # 机器码，须含 overload
        attempts=<本 run 已耗的过载重试次数>, retry_after_s=<服务端 Retry-After 或 None>,
        goal_id=..., task_id=..., budget={...},   # 预算快照原样冻结，B 不解释
        unfinished_round=..., event_store=..., now=...,
    )

receipt.recorded=False 时**零副作用**（原条目不动、不产生交接项），reason_code 为
机器可读拒绝原因；recorded=True 时原条目已终态、交接项已落盘，next_at 为最早可
接续时刻。接续轮由 B 侧 server-fallback 领取，消息固定为 CONTINUATION_MESSAGE
（不含执行授权、不重放原消息）；已结算轮次不会被重放——判据要求会话内无未结算
工具执行，且被更新 run 取代时一律 HOLD。

V12-529-B4（D4 裁决 (a)）：记录面 / 直接发送建立面 / 到期提升面三处准入**一律只
采信** D 侧在 run 终态前持久化的权威事实事件 ``overload.exhausted``
（``authoritative_fact_verdict`` 独立复核：唯一、同会话、代次一致、ingress 在窗口
内、``auto_recoverable=true``、预算/权限/副作用结算事实 known 且无未结算执行、
实际模型已知、未被更新 run 取代）。机械判据（run.end + llm.interrupted + 状态码）
不再作为准入依据，仅作诊断展示。交接事实按权威事实保真实际次数 / Retry-After /
模型策略 / 原轮 / 任务预算与回执；B 不伪造、不重置任何预算或授权。
"""

from __future__ import annotations

import logging
import math
import time
import uuid
from collections.abc import Callable
from typing import Any, TypeGuard

from llm_loop.web.human_turn_queue import (
    HANDOFF_ADMISSION_TTL_S,
    HANDOFF_MAX_START_ATTEMPTS,
    HANDOFF_PENDING_STATUS,
    HOLD_ADMISSION_STALE,
    HOLD_FACTS_INVALID,
    HOLD_START_ATTEMPTS_EXHAUSTED,
    OVERLOAD_HANDOFF_ORIGIN,
    direct_observation_sha256,
    handoff_binding_sha256,
    handoff_facts_sha256,
)
from llm_loop.web.human_turn_queue import RC_HANDOFF_DUPLICATE as RC_DUPLICATE
from llm_loop.web.human_turn_queue import RC_HANDOFF_FACTS_INVALID as RC_FACTS_INVALID
from llm_loop.web.human_turn_queue import RC_HANDOFF_GENERATION_MISMATCH as RC_GENERATION_MISMATCH
from llm_loop.web.human_turn_queue import RC_HANDOFF_ITEM_NOT_CLAIMED as RC_ITEM_NOT_CLAIMED
from llm_loop.web.human_turn_queue import RC_HANDOFF_NO_BINDING as RC_NO_QUEUE_BINDING
from llm_loop.web.human_turn_queue import RC_HANDOFF_ORIGINAL_CHANGED as RC_ORIGINAL_CHANGED
from llm_loop.web.human_turn_queue import RC_HANDOFF_PERSIST_UNCERTAIN as RC_PERSIST_UNCERTAIN
from llm_loop.web.human_turn_queue import RC_HANDOFF_RECORDED as RC_RECORDED

logger = logging.getLogger(__name__)

__all__ = [
    "BACKOFF_BASE_S",
    "BACKOFF_CAP_S",
    "CONTINUATION_MESSAGE",
    "FACT_EVENT_TYPE",
    "FACT_SCHEMA",
    "FACT_SOURCE",
    "HANDOFF_ADMISSION_TTL_S",
    "HANDOFF_MAX_ATTEMPTS",
    "HANDOFF_MAX_START_ATTEMPTS",
    "HANDOFF_PENDING_STATUS",
    "HOLD_ADMISSION_STALE",
    "HOLD_ATTEMPTS_EXHAUSTED",
    "HOLD_AUTHORIZATION_REVOKED",
    "HOLD_AUTHORIZATION_UNAVAILABLE",
    "HOLD_FACTS_INVALID",
    "HOLD_OWNER_CHANGED",
    "HOLD_RECHECK_S",
    "HOLD_RECOVERY_CONDITIONS",
    "HOLD_START_ATTEMPTS_EXHAUSTED",
    "HOLD_STATE_UNAVAILABLE",
    "HOLD_SUPERSEDED",
    "HOLD_UNSETTLED_SIDE_EFFECTS",
    "OVERLOAD_HANDOFF_ORIGIN",
    "RC_ADMITTED",
    "RC_DUPLICATE",
    "RC_FACTS_INVALID",
    "RC_FACT_AMBIGUOUS",
    "RC_FACT_BUDGET_UNKNOWN",
    "RC_FACT_CHANGED",
    "RC_FACT_GENERATION",
    "RC_FACT_INGRESS_QUEUE",
    "RC_FACT_INGRESS_UNBOUND",
    "RC_FACT_INGRESS_WINDOW",
    "RC_FACT_MISSING",
    "RC_FACT_MODEL_UNKNOWN",
    "RC_FACT_NOT_RECOVERABLE",
    "RC_FACT_PERMISSION_UNKNOWN",
    "RC_FACT_RUN_NOT_ENDED",
    "RC_FACT_SCHEMA",
    "RC_FACT_SESSION",
    "RC_FACT_SIDE_EFFECTS_UNKNOWN",
    "RC_FACT_SUPERSEDED",
    "RC_FACT_UNSETTLED",
    "RC_GENERATION_MISMATCH",
    "RC_ITEM_NOT_CLAIMED",
    "RC_JOURNAL_UNAVAILABLE",
    "RC_NO_QUEUE_BINDING",
    "RC_NOT_DUE",
    "RC_ORIGIN_UNSUPPORTED",
    "RC_ORIGINAL_CHANGED",
    "RC_PERSIST_UNCERTAIN",
    "RC_RECORDED",
    "RC_WAITING",
    "authoritative_fact_verdict",
    "handoff_admission",
    "handoff_backoff_s",
    "handoff_binding_sha256",
    "handoff_facts_sha256",
    "journal_settlement",
    "overload_handoff_view",
    "promote_due_handoffs",
    "record_overload_handoff",
]

# 链上接续次数上限（超过即终态 HOLD，需人工）；领取侧启动次数上限在账本常量。
HANDOFF_MAX_ATTEMPTS = 3
HOLD_RECHECK_S = 300.0
BACKOFF_BASE_S = 60.0
BACKOFF_CAP_S = 600.0

CONTINUATION_MESSAGE = (
    "[系统接续] 上一轮因模型过载（HTTP 429/529 重试耗尽）中断。"
    "请从已持久化的会话状态继续未完成的工作；已结算的工具调用不得重放。"
)

RC_JOURNAL_UNAVAILABLE = "overload_handoff_journal_unavailable"
RC_ORIGIN_UNSUPPORTED = "overload_handoff_origin_unsupported"
RC_NOT_DUE = "overload_handoff_not_due"
RC_ADMITTED = "overload_handoff_admitted"
RC_WAITING = "overload_handoff_waiting"

HOLD_STATE_UNAVAILABLE = "overload_handoff_state_unavailable"
HOLD_UNSETTLED_SIDE_EFFECTS = "overload_handoff_unsettled_side_effects"
HOLD_SUPERSEDED = "overload_handoff_superseded_by_newer_run"
HOLD_AUTHORIZATION_UNAVAILABLE = "overload_handoff_authorization_unavailable"
HOLD_AUTHORIZATION_REVOKED = "overload_handoff_authorization_revoked"
HOLD_OWNER_CHANGED = "overload_handoff_owner_changed"
HOLD_ATTEMPTS_EXHAUSTED = "overload_handoff_attempts_exhausted"

# ── V12-529-B4：只采信权威 overload.exhausted 事实（D4 裁决 (a)）─────────────
# D 侧在 run 终态之前持久化唯一权威事实（fact_source=engine:overload.exhausted）。
# B 侧三处准入（绑定路径记录面 / 直接发送建立面 / 到期提升面）一律只采信该事件；
# 机械判据（run.end + llm.interrupted + 状态码）只作诊断展示，绝不作为准入依据。
FACT_EVENT_TYPE = "overload.exhausted"
FACT_SCHEMA = "overload.exhausted/v1"
FACT_SOURCE = "engine:overload.exhausted"
UNKNOWN = "unknown"

RC_FACT_MISSING = "overload_fact_missing"
RC_FACT_AMBIGUOUS = "overload_fact_ambiguous"
RC_FACT_SCHEMA = "overload_fact_schema_unknown"
RC_FACT_SESSION = "overload_fact_session_mismatch"
RC_FACT_GENERATION = "overload_fact_generation_mismatch"
RC_FACT_INGRESS_UNBOUND = "overload_fact_ingress_unbound"
RC_FACT_INGRESS_WINDOW = "overload_fact_ingress_outside_window"
RC_FACT_INGRESS_QUEUE = "overload_fact_ingress_queue_mismatch"
RC_FACT_NOT_RECOVERABLE = "overload_fact_not_auto_recoverable"
RC_FACT_BUDGET_UNKNOWN = "overload_fact_budget_unknown"
RC_FACT_PERMISSION_UNKNOWN = "overload_fact_permission_unknown"
RC_FACT_SIDE_EFFECTS_UNKNOWN = "overload_fact_side_effects_unknown"
RC_FACT_UNSETTLED = "overload_fact_unsettled_side_effects"
RC_FACT_SUPERSEDED = "overload_fact_superseded_by_newer_run"
RC_FACT_MODEL_UNKNOWN = "overload_fact_model_unknown"
RC_FACT_CHANGED = "overload_fact_changed"
RC_FACT_RUN_NOT_ENDED = "overload_fact_run_not_ended"

HOLD_RECOVERY_CONDITIONS: dict[str, str] = {
    HOLD_STATE_UNAVAILABLE: "会话事件流恢复可读且无损坏行后，按原事实自动重查。",
    HOLD_UNSETTLED_SIDE_EFFECTS: "未结算工具执行被后续 run 的 journal recover 收口（不重放）后自动重查。",
    HOLD_SUPERSEDED: "已有更新 run 结算同一会话；人工确认后取消本交接项或重新发起。",
    HOLD_AUTHORIZATION_UNAVAILABLE: "授权账本/角色令牌恢复可读后自动重查。",
    HOLD_AUTHORIZATION_REVOKED: "授权已过期或撤销；重新授权后自动重查，或人工取消本交接项。",
    HOLD_OWNER_CHANGED: "来源 Goal 归属已变更；需人工确认归属后处置。",
    HOLD_ATTEMPTS_EXHAUSTED: "链上接续次数已用尽；需人工处置（不再自动重试）。",
    HOLD_ADMISSION_STALE: "到期判据已过期；由 bounded tick 按原事实重新判据后决定是否提升。",
    HOLD_START_ATTEMPTS_EXHAUSTED: "启动尝试已用尽；需人工处置（不再自动重试）。",
    HOLD_FACTS_INVALID: "交接事实缺失或畸形；需人工处置（不可自动放行）。",
    RC_FACT_MISSING: "会话事件流缺少本代次的权威过载耗尽事实；不自动放行，需人工核验事件流后重新发起。",
    RC_FACT_AMBIGUOUS: "同一代次/观察窗口出现多条权威事实；事实歧义不自动放行，需人工裁决。",
    RC_FACT_SCHEMA: "权威事实 schema 不受支持；不自动放行，需人工核验。",
    RC_FACT_SESSION: "权威事实不属于本会话；不自动放行，需人工核验。",
    RC_FACT_GENERATION: "权威事实代次与本交接项代次不一致；不自动放行，需人工核验。",
    RC_FACT_INGRESS_UNBOUND: "权威事实缺少可信 ingress 事件序号；不自动放行，需人工核验。",
    RC_FACT_INGRESS_WINDOW: "权威事实的 ingress 不在本次观察窗口内；不自动放行，需人工核验。",
    RC_FACT_INGRESS_QUEUE: "权威事实的 ingress 队列绑定与本交接项不一致；不自动放行，需人工核验。",
    RC_FACT_NOT_RECOVERABLE: "权威事实判定不可自动恢复（原因见 not_recoverable_reasons）；需人工处置。",
    RC_FACT_BUDGET_UNKNOWN: "权威事实的预算事实未知；不自动放行，需人工核验预算后处置。",
    RC_FACT_PERMISSION_UNKNOWN: "权威事实的权限/取消事实未知；不自动放行，需人工核验授权后处置。",
    RC_FACT_SIDE_EFFECTS_UNKNOWN: "权威事实的副作用结算事实不可读；不自动放行，需人工核验后处置。",
    RC_FACT_UNSETTLED: "存在未结算工具执行；由后续 run 的 journal recover 收口（不重放）后重查。",
    RC_FACT_SUPERSEDED: "已有更新 run 结算同一会话；人工确认后取消本交接项或重新发起。",
    RC_FACT_MODEL_UNKNOWN: "权威事实未给出实际模型；接续轮不得改模型，故不自动放行，需人工处置。",
    RC_FACT_CHANGED: "权威事实与登记时不一致（事件流被改写或重放）；不自动放行，需人工核验。",
    RC_FACT_RUN_NOT_ENDED: "权威事实已落盘但本 run 终态事件未到；由 bounded tick 按原事实重查。",
}

# 授权 kind 由账本内原条目 origin 机械推导（不采信调用方声明）。
_ORIGIN_AUTHORIZATION: dict[str, str] = {
    "": "none",
    "recovery_requeue": "none",
    "escalation_resume": "escalation_resume",
    "coordinator_light": "coordinator_light",
    "coordinator_light_resume": "coordinator_light",
}


def _is_int(value: Any) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)


def _normalized_retry_after(value: Any) -> tuple[float | None, bool]:
    """返回 (可用秒值, 是否畸形)。畸形值不得作为等待依据，也不得缩短退避。"""
    if value is None:
        return None, False
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None, True
    number = float(value)
    if not math.isfinite(number) or number < 0:
        return None, True
    return number, False


def handoff_backoff_s(attempt: int, *, retry_after_s: Any = None) -> float:
    """有界指数退避；服务端 Retry-After 更长时取更长者（绝不早发）。"""
    step = max(1, int(attempt))
    backoff = min(BACKOFF_BASE_S * (2 ** (step - 1)), BACKOFF_CAP_S)
    retry_after, _malformed = _normalized_retry_after(retry_after_s)
    if retry_after is not None and retry_after > backoff:
        return float(retry_after)
    return float(backoff)


def journal_settlement(event_store: Any, session_id: str) -> dict[str, Any]:
    """只读扫描会话事件流：结算事实、未结算执行、run 终态序列。

    读不到/禁用/有损坏行一律 available=False（调用方必须 HOLD，不得据此放行）。
    未结算（started 或 effect_prepared 且无 finished）= 副作用结果未知；
    finished 未 receipt_committed = 引擎 recover 可无重放收口，不阻断。
    """
    out: dict[str, Any] = {
        "available": False,
        "reason": "",
        "max_seq": 0,
        "unsettled": [],
        "pending_receipt_recovery": [],
        "last_receipt": {},
        "run_ends": [],
    }
    if event_store is None or not bool(getattr(event_store, "enabled", False)):
        out["reason"] = "event_store_disabled"
        return out
    try:
        if not bool(event_store.exists(session_id)):
            out["reason"] = "session_events_missing"
            return out
        events = list(event_store.read(session_id) or [])
    except Exception as exc:  # noqa: BLE001 — 读不到即不可判定
        out["reason"] = f"event_read_failed:{type(exc).__name__}"
        return out
    if int(getattr(event_store, "last_read_skipped", 0) or 0) > 0:
        out["reason"] = "event_stream_has_skipped_lines"
        return out

    states: dict[str, dict[str, Any]] = {}
    run_ends: list[dict[str, Any]] = []
    max_seq = 0
    for event in events:
        seq = int(getattr(event, "seq", 0) or 0)
        max_seq = max(max_seq, seq)
        etype = str(getattr(event, "type", ""))
        payload = getattr(event, "payload", None) or {}
        if etype == "run.end":
            run_ends.append(
                {
                    "seq": seq,
                    "run_generation": str(payload.get("run_generation") or ""),
                    "reason": str(payload.get("reason") or ""),
                }
            )
            continue
        if not etype.startswith("tool.execution."):
            continue
        execution_id = str(payload.get("execution_id") or "")
        if not execution_id:
            continue
        state = states.setdefault(execution_id, {"seq": seq})
        state["seq"] = min(int(state.get("seq") or seq), seq)
        if etype == "tool.execution.declared":
            state["declared"] = True
        elif etype == "tool.execution.started":
            state["started"] = True
        elif etype == "tool.execution.finished":
            state["finished"] = True
        elif etype == "tool.execution.effect_prepared":
            state["effect_prepared"] = True
        elif etype == "tool.execution.effect_observed":
            state["effect_observed"] = True
        elif etype == "tool.execution.receipt_committed":
            state["committed"] = True
            out["last_receipt"] = {
                "execution_id": execution_id,
                "seq": seq,
                "result_state_sha256": str(payload.get("result_state_sha256") or ""),
            }
    for execution_id, state in sorted(states.items(), key=lambda kv: int(kv[1].get("seq") or 0)):
        if state.get("committed"):
            continue
        if not state.get("finished") and (state.get("started") or state.get("effect_prepared")):
            out["unsettled"].append(execution_id)
            continue
        if state.get("finished"):
            out["pending_receipt_recovery"].append(execution_id)
    out["max_seq"] = max_seq
    out["run_ends"] = run_ends
    out["available"] = True
    return out


def _int_or_unknown(value: Any) -> Any:
    """权威事实里的整数：非 int（含 bool）一律如实记 ``unknown``，不以 0 冒充已知。"""
    return value if _is_int(value) else UNKNOWN


def _retry_after_from_fact(request: dict[str, Any]) -> tuple[float | None, str, bool]:
    """权威事实的 Retry-After → (秒值, 状态原样, 是否可用)。

    只有 ``present`` 且数值有限非负才可用；``malformed`` / ``unknown`` 一律不可用，
    等待退回有界退避（绝不当作「无需等待」，也绝不缩短）。
    """
    status = str(request.get("retry_after_status") or UNKNOWN)
    value = request.get("retry_after_s")
    if (
        status == "present"
        and isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
        and float(value) >= 0
    ):
        return float(value), status, True
    if status == "absent":
        return None, status, False
    return None, status, False


def authoritative_fact_verdict(
    event_store: Any,
    session_id: str,
    *,
    generation: str | None = None,
    baseline_seq: int | None = None,
    ingress_queue_id: str | None = None,
    expected_fact_seq: int | None = None,
    require_run_end: bool = False,
) -> dict[str, Any]:
    """只采信权威 ``overload.exhausted`` 事实的准入判定（纯只读、零副作用）。

    判据（与 D4 联合契约一致，B 侧独立复核）：
    - 作用域内事实必须**唯一**（多条即歧义，不放行）；
    - schema / 会话 / 代次必须匹配；``expected_fact_seq`` 给定时候选必须是同一事实；
    - ``ingress.event_seq`` 必须是正整数且落在窗口内（有 baseline：
      ``baseline < ingress.event_seq < fact.seq``；无 baseline：
      ``ingress.event_seq < fact.seq``），``ingress.credible`` 必须为 true，
      ``ingress_queue_id`` 给定时队列绑定必须精确一致（直接发送传 ``""`` →
      事实必须为 ``unknown``，即确无队列绑定）；
    - ``auto_recoverable`` 必须为 true；预算 / 权限 / 副作用结算事实必须 known
      且无未结算执行（B 侧另以自身结算扫描独立复核）；
    - 实际模型必须已知（接续轮不得改模型）；
    - 事实所属 run 的 ``run.end`` 代次必须与事实一致；其后出现不同代次的
      ``run.end`` 即 superseded，不放行。

    ``generation=None``（直接发送）：代次取自事实本身并与所属 ``run.end`` 交叉核对；
    ``generation`` 给定（绑定路径 / 到期复核）：事实代次必须与之一致。
    """
    out: dict[str, Any] = {
        "admit": False,
        "reason_code": "",
        "detail": "",
        "stream_available": False,
        "run_ended": False,
        "run_ends_after_baseline": 0,
        "fact": {},
        "fact_seq": None,
        "run_end": {},
        "settlement": {},
        "superseded": False,
    }
    settlement = journal_settlement(event_store, session_id)
    out["settlement"] = settlement
    if not settlement["available"]:
        out["reason_code"] = RC_JOURNAL_UNAVAILABLE
        out["detail"] = str(settlement.get("reason") or "")
        return out
    events, reason = _read_events(event_store, session_id)
    if events is None:
        out["reason_code"] = RC_JOURNAL_UNAVAILABLE
        out["detail"] = reason
        return out
    out["stream_available"] = True

    facts: list[tuple[int, dict[str, Any]]] = []
    run_ends: list[dict[str, Any]] = []
    for event in events:
        seq = int(getattr(event, "seq", 0) or 0)
        etype = str(getattr(event, "type", ""))
        payload = getattr(event, "payload", None) or {}
        if etype == FACT_EVENT_TYPE:
            facts.append((seq, payload if isinstance(payload, dict) else {}))
        elif etype == "run.end":
            run_ends.append(
                {
                    "seq": seq,
                    "run_generation": str(payload.get("run_generation") or ""),
                    "reason": str(payload.get("reason") or ""),
                    "model_used": str(payload.get("model_used") or ""),
                    "rounds": int(payload.get("rounds") or 0),
                    "run_incomplete": bool(payload.get("run_incomplete")),
                }
            )
    if baseline_seq is not None:
        base = int(baseline_seq)
        out["run_ends_after_baseline"] = sum(1 for row in run_ends if int(row["seq"]) > base)
        scoped = [(seq, payload) for seq, payload in facts if seq > base]
    elif generation:
        scoped = [
            (seq, payload)
            for seq, payload in facts
            if str(payload.get("run_generation") or "") == str(generation)
        ]
    else:
        scoped = list(facts)
    if not scoped:
        out["reason_code"] = RC_FACT_MISSING
        out["detail"] = f"no {FACT_EVENT_TYPE} in scope"
        return out
    if len(scoped) > 1:
        out["reason_code"] = RC_FACT_AMBIGUOUS
        out["detail"] = ",".join(str(seq) for seq, _ in scoped)[:200]
        return out

    fact_seq, payload = scoped[0]
    out["fact_seq"] = int(fact_seq)
    out["fact"] = dict(payload)
    if str(payload.get("schema") or "") != FACT_SCHEMA:
        out["reason_code"] = RC_FACT_SCHEMA
        out["detail"] = str(payload.get("schema") or "")
        return out
    if str(payload.get("session_id") or "") != str(session_id):
        out["reason_code"] = RC_FACT_SESSION
        out["detail"] = str(payload.get("session_id") or "")
        return out
    fact_generation = str(payload.get("run_generation") or "")
    if not fact_generation or fact_generation == UNKNOWN:
        out["reason_code"] = RC_FACT_GENERATION
        out["detail"] = "fact run_generation unknown"
        return out
    if generation is not None and fact_generation != str(generation):
        out["reason_code"] = RC_FACT_GENERATION
        out["detail"] = f"fact={fact_generation} expected={generation}"
        return out
    if expected_fact_seq is not None and int(expected_fact_seq) != int(fact_seq):
        out["reason_code"] = RC_FACT_CHANGED
        out["detail"] = f"fact_seq={fact_seq} expected={expected_fact_seq}"
        return out

    raw_ingress = payload.get("ingress")
    ingress: dict[str, Any] = raw_ingress if isinstance(raw_ingress, dict) else {}
    ingress_seq = ingress.get("event_seq")
    if not _is_int(ingress_seq) or int(ingress_seq) <= 0:
        out["reason_code"] = RC_FACT_INGRESS_UNBOUND
        out["detail"] = "ingress.event_seq unknown"
        return out
    lower = int(baseline_seq) if baseline_seq is not None else 0
    if not (lower < int(ingress_seq) < int(fact_seq)):
        out["reason_code"] = RC_FACT_INGRESS_WINDOW
        out["detail"] = f"baseline={lower} ingress={ingress_seq} fact={fact_seq}"
        return out
    if ingress.get("credible") is not True:
        out["reason_code"] = RC_FACT_INGRESS_UNBOUND
        out["detail"] = "ingress.credible is not true"
        return out
    if ingress_queue_id is not None:
        expected_queue = str(ingress_queue_id) or UNKNOWN
        actual_queue = str(ingress.get("queue_id") or UNKNOWN)
        if actual_queue != expected_queue:
            out["reason_code"] = RC_FACT_INGRESS_QUEUE
            out["detail"] = f"fact={actual_queue} expected={expected_queue}"
            return out

    if payload.get("auto_recoverable") is not True:
        out["reason_code"] = RC_FACT_NOT_RECOVERABLE
        out["detail"] = ",".join(
            str(token) for token in (payload.get("not_recoverable_reasons") or [])
        )[:200]
        return out
    raw_budget = payload.get("budget")
    budget: dict[str, Any] = raw_budget if isinstance(raw_budget, dict) else {}
    if str(budget.get("status") or "") != "known":
        out["reason_code"] = RC_FACT_BUDGET_UNKNOWN
        out["detail"] = str(budget.get("status") or UNKNOWN)
        return out
    raw_permission = payload.get("permission")
    permission: dict[str, Any] = raw_permission if isinstance(raw_permission, dict) else {}
    if str(permission.get("status") or "") != "known":
        out["reason_code"] = RC_FACT_PERMISSION_UNKNOWN
        out["detail"] = str(permission.get("status") or UNKNOWN)
        return out
    raw_receipts = payload.get("tool_receipts")
    receipts: dict[str, Any] = raw_receipts if isinstance(raw_receipts, dict) else {}
    if str(receipts.get("status") or "") != "known":
        out["reason_code"] = RC_FACT_SIDE_EFFECTS_UNKNOWN
        out["detail"] = str(receipts.get("reason") or receipts.get("status") or UNKNOWN)
        return out
    unsettled = [str(x) for x in (receipts.get("unsettled") or [])] + [
        str(x) for x in settlement["unsettled"]
    ]
    if unsettled:
        out["reason_code"] = RC_FACT_UNSETTLED
        out["detail"] = ",".join(unsettled)[:200]
        return out
    raw_request = payload.get("request")
    request: dict[str, Any] = raw_request if isinstance(raw_request, dict) else {}
    model = str(request.get("model") or "")
    if not model or model == UNKNOWN:
        out["reason_code"] = RC_FACT_MODEL_UNKNOWN
        out["detail"] = "request.model unknown"
        return out

    owning = next((row for row in run_ends if int(row["seq"]) > int(fact_seq)), None)
    if owning is not None:
        out["run_ended"] = True
        out["run_end"] = owning
    if require_run_end:
        # 直接发送路径：事实所属 run 的终态必须已到，且代次与事实一致。
        if owning is None:
            out["reason_code"] = RC_FACT_RUN_NOT_ENDED
            out["detail"] = f"fact_seq={fact_seq}"
            return out
        if str(owning["run_generation"]) != fact_generation:
            out["reason_code"] = RC_FACT_GENERATION
            out["detail"] = (
                f"run.end generation={owning['run_generation']} fact={fact_generation}"
            )
            return out
    later = [
        row
        for row in run_ends
        if int(row["seq"]) > int(fact_seq) and str(row["run_generation"]) != fact_generation
    ]
    if later:
        out["superseded"] = True
        out["reason_code"] = RC_FACT_SUPERSEDED
        out["detail"] = (
            f"run.end seq={later[0]['seq']} generation={later[0]['run_generation']}"
        )
        return out
    out["admit"] = True
    return out


def handoff_admission(
    *,
    facts: Any,
    event_store: Any,
    session_id: str,
    now: float,
    audit_dir: str = "",
    authorization_probe: Callable[[], bool | None] | None = None,
) -> dict[str, Any]:
    """到期判据（纯只读）：admit / hold / defer + 机器 reason_code。"""
    verdict: dict[str, Any] = {
        "decision": "hold",
        "reason_code": "",
        "detail": "",
        "recheck_at": None,
        "settlement": {},
    }
    if not isinstance(facts, dict) or not facts.get("handoff_id"):
        verdict["reason_code"] = HOLD_FACTS_INVALID
        return verdict
    raw_next_at = facts.get("next_at")
    if raw_next_at is None:
        verdict["reason_code"] = HOLD_FACTS_INVALID
        return verdict
    try:
        attempt = int(facts.get("attempt") or 0)
        next_at = float(raw_next_at)
    except (TypeError, ValueError):
        verdict["reason_code"] = HOLD_FACTS_INVALID
        return verdict
    if attempt > HANDOFF_MAX_ATTEMPTS:
        verdict["reason_code"] = HOLD_ATTEMPTS_EXHAUSTED
        verdict["detail"] = f"attempt={attempt} > max={HANDOFF_MAX_ATTEMPTS}"
        return verdict
    if now < next_at:
        return {
            "decision": "defer",
            "reason_code": RC_NOT_DUE,
            "detail": f"next_at={next_at}",
            "recheck_at": None,
            "settlement": {},
        }

    settlement = journal_settlement(event_store, session_id)
    verdict["settlement"] = settlement
    if not settlement["available"]:
        verdict["reason_code"] = HOLD_STATE_UNAVAILABLE
        verdict["detail"] = str(settlement.get("reason") or "")
        verdict["recheck_at"] = now + HOLD_RECHECK_S
        return verdict
    if settlement["unsettled"]:
        verdict["reason_code"] = HOLD_UNSETTLED_SIDE_EFFECTS
        verdict["detail"] = ",".join(settlement["unsettled"])[:200]
        verdict["recheck_at"] = now + HOLD_RECHECK_S
        return verdict
    recorded_generation = str(facts.get("run_generation") or "")
    recorded_seq = int((facts.get("settlement") or {}).get("max_seq") or 0)
    for end in settlement["run_ends"]:
        if int(end["seq"]) <= recorded_seq:
            continue
        if end["run_generation"] != recorded_generation or end["reason"] == "completed":
            verdict["reason_code"] = HOLD_SUPERSEDED
            verdict["detail"] = (
                f"run.end seq={end['seq']} generation={end['run_generation']} reason={end['reason']}"
            )
            verdict["recheck_at"] = now + HOLD_RECHECK_S
            return verdict

    # V12-529-B4：到期面复核同一权威事实——登记时的 fact_seq 必须仍是同一条事实，
    # 且仍可自动恢复（事实不可变，故任一不满足即终态 HOLD，不再自动重查）。
    fact_seq = facts.get("fact_seq")
    if not _is_int(fact_seq):
        verdict["reason_code"] = RC_FACT_MISSING
        verdict["detail"] = "handoff facts without fact_seq"
        return verdict
    baseline = facts.get("observation_baseline_seq")
    fact_verdict = authoritative_fact_verdict(
        event_store,
        session_id,
        generation=recorded_generation,
        baseline_seq=int(baseline) if _is_int(baseline) else None,
        expected_fact_seq=int(fact_seq),
    )
    if not fact_verdict["admit"]:
        verdict["reason_code"] = str(fact_verdict["reason_code"] or RC_FACT_MISSING)
        verdict["detail"] = str(fact_verdict.get("detail") or "")
        verdict["recheck_at"] = None
        return verdict

    raw_authorization = facts.get("authorization")
    authorization: dict[str, Any] = (
        raw_authorization if isinstance(raw_authorization, dict) else {}
    )
    kind = str(authorization.get("kind") or "")
    if kind == "escalation_resume":
        from llm_loop.web.human_turn_queue import _escalation_resume_claim_gate

        head = dict(authorization.get("head") or {})
        head.setdefault("session_id", session_id)
        try:
            reason, unavailable = _escalation_resume_claim_gate(str(audit_dir or ""), head)
        except Exception as exc:  # noqa: BLE001 — 读不到即 HOLD
            reason, unavailable = f"escalation_resume_gate_error:{type(exc).__name__}", True
        if reason:
            if unavailable:
                verdict["reason_code"] = HOLD_AUTHORIZATION_UNAVAILABLE
            elif "owner_changed" in reason:
                verdict["reason_code"] = HOLD_OWNER_CHANGED
            else:
                verdict["reason_code"] = HOLD_AUTHORIZATION_REVOKED
            verdict["detail"] = reason
            verdict["recheck_at"] = now + HOLD_RECHECK_S
            return verdict
    elif kind == "coordinator_light":
        if authorization_probe is None:
            verdict["reason_code"] = HOLD_AUTHORIZATION_UNAVAILABLE
            verdict["detail"] = "coordinator authorization probe not wired"
            verdict["recheck_at"] = now + HOLD_RECHECK_S
            return verdict
        try:
            allowed = authorization_probe()
        except Exception as exc:  # noqa: BLE001 — 探测失败按不可读
            allowed = None
            verdict["detail"] = f"probe_error:{type(exc).__name__}"
        if allowed is None:
            verdict["reason_code"] = HOLD_AUTHORIZATION_UNAVAILABLE
            verdict["recheck_at"] = now + HOLD_RECHECK_S
            return verdict
        if not allowed:
            verdict["reason_code"] = HOLD_AUTHORIZATION_REVOKED
            verdict["recheck_at"] = now + HOLD_RECHECK_S
            return verdict
    elif kind != "none":
        verdict["reason_code"] = HOLD_AUTHORIZATION_UNAVAILABLE
        verdict["detail"] = f"unknown authorization kind={kind}"
        verdict["recheck_at"] = now + HOLD_RECHECK_S
        return verdict

    verdict["decision"] = "admit"
    verdict["reason_code"] = RC_ADMITTED
    return verdict


def _validate_record_facts(
    *,
    session_id: Any,
    queue_id: Any,
    run_generation: Any,
    reason: Any,
    attempts: Any,
    budget: Any,
    unfinished_round: Any,
) -> str:
    for name, value in (
        ("session_id", session_id),
        ("queue_id", queue_id),
        ("run_generation", run_generation),
    ):
        if not isinstance(value, str) or not value:
            return f"{name} must be a non-empty string"
    token = str(reason or "")
    if not token or not token.isascii() or not token.replace("_", "").isalnum() or len(token) > 64:
        return "reason must be an ascii token (<=64, [A-Za-z0-9_])"
    if "overload" not in token:
        return "reason must identify overload (token contains 'overload')"
    if not _is_int(attempts) or attempts < 0:
        return "attempts must be a non-negative int"
    if budget is not None and not isinstance(budget, dict):
        return "budget must be a dict or None"
    if unfinished_round is not None and (not _is_int(unfinished_round) or unfinished_round < 0):
        return "unfinished_round must be a non-negative int or None"
    return ""


def _handoff_facts_from_fact(
    *,
    fact: dict[str, Any],
    fact_seq: int,
    handoff_id: str,
    chain_id: str,
    attempt: int,
    reason: str,
    previous_queue_id: str,
    root: dict[str, Any],
    authorization: dict[str, Any],
    ts: float,
    settlement: dict[str, Any],
    run_end: dict[str, Any] | None = None,
    baseline_seq: int | None = None,
    attempts_param: int | None = None,
    budget_param: dict[str, Any] | None = None,
    goal_id_param: str = "",
    task_id_param: str = "",
    diagnostics: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """按权威事实装配交接事实：实际次数 / Retry-After / 模型策略 / 原轮 / 预算 / 回执原样保留。

    B 不解释、不重算、不伪造：Goal/Task/预算一律以事实为准（无权威来源即 ``unknown``）；
    调用方入参仅留痕（``*_param``），不参与任何判据。
    """
    raw_request = fact.get("request")
    request: dict[str, Any] = raw_request if isinstance(raw_request, dict) else {}
    ingress = fact.get("ingress") if isinstance(fact.get("ingress"), dict) else {}
    budget = fact.get("budget") if isinstance(fact.get("budget"), dict) else None
    raw_permission = fact.get("permission")
    permission: dict[str, Any] = raw_permission if isinstance(raw_permission, dict) else {}
    receipts = fact.get("tool_receipts") if isinstance(fact.get("tool_receipts"), dict) else {}
    raw_round = fact.get("round")
    round_facts: dict[str, Any] = raw_round if isinstance(raw_round, dict) else {}
    retry_after, retry_after_status, retry_after_usable = _retry_after_from_fact(request)
    wait_s = handoff_backoff_s(
        attempt, retry_after_s=retry_after if retry_after_usable else None
    )
    unfinished = round_facts.get("unfinished_round")
    facts: dict[str, Any] = {
        "handoff_id": handoff_id,
        "chain_id": chain_id,
        "attempt": attempt,
        "reason": reason,
        # 实际次数（权威）：物理尝试数与有界重试次数分列；缺失一律 unknown，不以 0 冒充。
        "provider_attempts": _int_or_unknown(request.get("physical_attempts")),
        "overload_retries_used": _int_or_unknown(request.get("overload_retries_used")),
        "overload_retry_max": _int_or_unknown(request.get("overload_retry_max")),
        "attempt_cap": _int_or_unknown(request.get("attempt_cap")),
        "attempts_param": attempts_param,
        "retry_after_s": retry_after,
        "retry_after_status": retry_after_status,
        "retry_after_usable": retry_after_usable,
        "retry_after_malformed": retry_after_status == "malformed",
        "recorded_at": ts,
        "wait_s": wait_s,
        "next_at": ts + wait_s,
        "run_generation": str(fact.get("run_generation") or ""),
        "previous_queue_id": previous_queue_id,
        "root": root,
        "authorization": authorization,
        # Goal/Task/预算：事实无权威来源即 unknown；B 不伪造、不据此重置授权或预算。
        "goal_id": str(fact.get("goal_id") or UNKNOWN),
        "task_id": str(fact.get("task_id") or UNKNOWN),
        "goal_task_source": str(fact.get("goal_task_source") or UNKNOWN),
        "goal_id_param": goal_id_param,
        "task_id_param": task_id_param,
        "budget": budget,
        "budget_status": str((budget or {}).get("status") or UNKNOWN),
        "budget_param": budget_param,
        "permission": permission,
        "permission_status": str(permission.get("status") or UNKNOWN),
        "unfinished_round": unfinished if _is_int(unfinished) else None,
        "rounds_used": _int_or_unknown(round_facts.get("rounds_used")),
        # 模型策略：接续轮不得改模型；严格 override 与既有已授权替补回执原样保留。
        "model": str(request.get("model") or ""),
        "model_source": f"{FACT_EVENT_TYPE}:request.model",
        "session_model_override": request.get("session_model_override"),
        "override_strict": bool(request.get("override_strict")),
        "fallback_receipt": request.get("fallback_receipt"),
        "status_code": _int_or_unknown(request.get("status_code")),
        "provider_code": str(request.get("provider_code") or UNKNOWN),
        "abort_reason": str(request.get("abort_reason") or UNKNOWN),
        "output_before_rejection": request.get("output_before_rejection"),
        # 权威事实出处（可复核）：schema / 序号 / 记录时刻 / 事实源 / 会话。
        "fact_source": str(fact.get("fact_source") or FACT_SOURCE),
        "fact_schema": str(fact.get("schema") or ""),
        "fact_seq": int(fact_seq),
        "fact_recorded_at": fact.get("recorded_at"),
        "fact_session_id": str(fact.get("session_id") or ""),
        "ingress": ingress,
        "tool_receipts": receipts,
        "not_recoverable_reasons": [
            str(token) for token in (fact.get("not_recoverable_reasons") or [])
        ],
        "observation_baseline_seq": baseline_seq,
        "run_end": dict(run_end or {}),
        "settlement": {
            "max_seq": settlement["max_seq"],
            "last_receipt": settlement["last_receipt"],
            "unsettled": settlement["unsettled"],
            "pending_receipt_recovery": settlement["pending_receipt_recovery"],
        },
    }
    if diagnostics is not None:
        facts["diagnostics"] = diagnostics
    return facts


def record_overload_handoff(
    hq: Any,
    *,
    session_id: str,
    queue_id: str,
    run_generation: str,
    reason: str,
    attempts: int = 0,
    retry_after_s: Any = None,
    goal_id: str = "",
    task_id: str = "",
    budget: dict[str, Any] | None = None,
    unfinished_round: int | None = None,
    event_store: Any = None,
    now: float | None = None,
) -> dict[str, Any]:
    """D 侧入口：过载耗尽点记录可恢复交接（原子结算原条目 + 唯一交接项）。

    零副作用拒绝：事实不合法 / 事件流不可读 / 无绑定条目时返回 recorded=False，
    原条目保持 claimed，不产生交接项。绑定以原条目摘要精确比对，pre-read 与锁内
    权威态漂移即拒绝（RC_ORIGINAL_CHANGED）。
    """
    ts = float(now) if now is not None else time.time()
    invalid = _validate_record_facts(
        session_id=session_id,
        queue_id=queue_id,
        run_generation=run_generation,
        reason=reason,
        attempts=attempts,
        budget=budget,
        unfinished_round=unfinished_round,
    )
    if invalid:
        return {"recorded": False, "reason_code": RC_FACTS_INVALID, "detail": invalid}

    settlement = journal_settlement(event_store, session_id)
    if not settlement["available"]:
        return {
            "recorded": False,
            "reason_code": RC_JOURNAL_UNAVAILABLE,
            "detail": str(settlement.get("reason") or ""),
        }

    original = next(
        (
            it
            for it in hq.snapshot_items()
            if it.get("queue_id") == queue_id and it.get("session_id") == session_id
        ),
        None,
    )
    if original is None:
        return {"recorded": False, "reason_code": RC_NO_QUEUE_BINDING}

    origin = str(original.get("origin") or "")
    root = {
        "queue_id": str(original.get("queue_id") or ""),
        "origin": origin,
        "origin_operation_id": str(original.get("origin_operation_id") or ""),
        "workspace_scope": str(original.get("workspace_scope") or ""),
        "accepted_run_generation": str(original.get("accepted_run_generation") or ""),
        "model": original.get("model"),
    }
    if origin == OVERLOAD_HANDOFF_ORIGIN:
        previous = original.get("handoff")
        if not isinstance(previous, dict) or not previous.get("handoff_id"):
            return {
                "recorded": False,
                "reason_code": RC_ORIGINAL_CHANGED,
                "detail": "handoff chain facts missing",
            }
        chain_id = str(previous.get("chain_id") or original.get("queue_id") or "")
        attempt = int(previous.get("attempt") or 0) + 1
        authorization = dict(previous.get("authorization") or {})
        root = dict(previous.get("root") or root)
    else:
        kind = _ORIGIN_AUTHORIZATION.get(origin)
        if kind is None:
            return {
                "recorded": False,
                "reason_code": RC_ORIGIN_UNSUPPORTED,
                "detail": f"origin={origin}",
            }
        chain_id = str(original.get("queue_id") or queue_id)
        attempt = 1
        authorization = {
            "kind": kind,
            "head": {
                "origin_operation_id": str(original.get("origin_operation_id") or ""),
                "session_id": session_id,
                "workspace_scope": str(original.get("workspace_scope") or ""),
            },
        }

    # V12-529-B4：绑定路径独立复核同一权威事实。缺失 / 错配 / 多条 / 未知预算或权限 /
    # 取消 / 新 run / 部分输出 / 未结算副作用 / 永久配额（client 未标注耗尽即无事实）
    # 一律零副作用拒绝：原条目保持 claimed，不产生交接项、不伪造 claim。
    fact_verdict = authoritative_fact_verdict(
        event_store,
        session_id,
        generation=str(run_generation),
        ingress_queue_id=str(queue_id),
    )
    if not fact_verdict["admit"]:
        return {
            "recorded": False,
            "reason_code": str(fact_verdict["reason_code"] or RC_FACT_MISSING),
            "detail": str(fact_verdict.get("detail") or ""),
            "fact_seq": fact_verdict.get("fact_seq"),
        }
    facts = _handoff_facts_from_fact(
        fact=fact_verdict["fact"],
        fact_seq=int(fact_verdict["fact_seq"]),
        handoff_id=f"hoff_{uuid.uuid4().hex[:12]}",
        chain_id=chain_id,
        attempt=attempt,
        reason=str(reason),
        previous_queue_id=str(original.get("queue_id") or queue_id),
        root=root,
        authorization=authorization,
        ts=ts,
        settlement=settlement,
        run_end=fact_verdict.get("run_end") or {},
        attempts_param=int(attempts),
        budget_param=budget if isinstance(budget, dict) else None,
        goal_id_param=str(goal_id or ""),
        task_id_param=str(task_id or ""),
    )
    return hq.record_handoff(
        session_id=session_id,
        queue_id=queue_id,
        run_generation=str(run_generation),
        reason=str(reason),
        facts=facts,
        message=CONTINUATION_MESSAGE,
        expected_binding_sha256=handoff_binding_sha256(original),
        now=ts,
    )


def promote_due_handoffs(
    hq: Any,
    *,
    event_store: Any,
    now: float | None = None,
    audit_dir: str = "",
    authorization_probe: Callable[[], bool | None] | None = None,
) -> list[dict[str, Any]]:
    """V12-B6：过载账本条目**不再提升为可派发**——只观测/绑定权威 ``run.yield_handoff``。

    D8 契约 §4.2：过载 / 安全让出 / 已结算截断统一以 ``run.yield_handoff`` 为唯一可接续
    权威事实；既有 overload 账本条目只能作观测或与该 handoff 绑定，**不得**再产生第二个
    可派发项，也**不得**走普通 ``runner.start``（那会刷新预算、绕过验真、可能重放已结算
    回执）。因此本函数保留旧签名与返回形状，但 ``decision`` 只可能是 ``observe``
    （绑定 / 无权威 handoff / 事实不可读），绝不 ``admit``；``audit_dir`` 与
    ``authorization_probe`` 仅保留给旧调用点兼容，不再参与放行。
    """

    del audit_dir, authorization_probe  # 观测化路径不放行：授权/审计不再是提升判据
    from llm_loop.web.yield_continuation import bind_overload_observations

    ts = float(now) if now is not None else time.time()
    return [
        {
            "queue_id": str(row.get("queue_id") or ""),
            "session_id": str(row.get("session_id") or ""),
            "decision": "observe",
            "reason_code": str(row.get("reason_code") or ""),
            "detail": str(row.get("detail") or ""),
            "applied": bool(row.get("applied")),
            "bound_handoff_seq": row.get("bound_handoff_seq"),
        }
        for row in bind_overload_observations(hq, event_store=event_store, now=ts)
    ]


# ── V12-P0-529-B3 / V12-529-B4：普通直接发送（无 queue_id）事故入口 ──────────
# D 侧只在存在可信 ingress 绑定（human_turn_queue_id）时登记交接；普通直接发送没有
# 队列条目，D 不调用、不造绑定，但**会**在耗尽点写权威事实事件 overload.exhausted。
# 本段按 D4 裁决 (a) 在 B 侧建立/核验恢复事实：
# - 准入只采信权威事实（见 authoritative_fact_verdict）：同会话、代次与所属
#   run.end 一致、ingress 落在本次观察窗口内、唯一、auto_recoverable=true；
# - 观察项在**入队时刻**登记（baseline_seq = 事件流 last_seq），由既有 bounded tick
#   判据；重启后按 durable JSON + 事件流重新判据，无内存态依赖；
# - 机械判据（run.end(llm_error) + llm.interrupted + 状态码）**不构成准入依据**，
#   仅作诊断展示（facts["diagnostics"]）；无权威事实一律不建立交接项（零副作用），
#   不伪造 claim、不重放原消息；
# - 身份键为服务端生成的 ingress_id；客户端 submission_id 一律不作为身份或授权依据。
# 下列 DIRECT_RECOVERABLE_STATUS / RC_DIRECT_NOT_OVERLOAD / RC_DIRECT_OUTPUT_SEEN /
# RC_DIRECT_SUPERSEDED / RC_DIRECT_MODEL_UNAVAILABLE 为诊断与历史 reason_code 保留，
# 不再参与准入判定。
DIRECT_REASON = "overload_exhausted_direct"
DIRECT_RECOVERABLE_STATUS = (429, 503, 529)
DIRECT_OBSERVATION_TTL_S = 3600.0
RC_DIRECT_STREAM_UNAVAILABLE = "overload_direct_stream_unavailable"
RC_DIRECT_RUN_ACTIVE = "overload_direct_run_not_ended"
RC_DIRECT_NOT_OVERLOAD = "overload_direct_not_overload"
RC_DIRECT_OUTPUT_SEEN = "overload_direct_output_before_rejection"
RC_DIRECT_SUPERSEDED = "overload_direct_superseded"
RC_DIRECT_MODEL_UNAVAILABLE = "overload_direct_model_unavailable"
RC_DIRECT_FACTS_UNAVAILABLE = "overload_direct_facts_unavailable"


def bind_overload_handoff_queue(engine: Any, hq: Any) -> bool:
    """把唯一 HumanTurnQueue 与其记录器绑定到 engine（web 装配共用）。

    已有不同实例时拒绝（fail-closed：绝不静默换账本，也绝不产生双账本）。
    V12-C43 依赖反转：记录器 ``record_overload_handoff`` 随唯一账本一并注入
    （engine 不 import 本模块；未绑定记录器即 fail-closed 不登记）。
    """
    if engine is None or hq is None:
        return False
    try:
        current = getattr(engine, "overload_handoff_queue", None)
        if current is not None and current is not hq:
            return False
        engine.overload_handoff_queue = hq
        engine.overload_handoff_recorder = record_overload_handoff
    except Exception:  # noqa: BLE001 — 绑定失败即不登记（engine 侧 fail-closed）
        logger.warning("overload handoff queue 绑定失败", exc_info=True)
        return False
    return True


def _status_from_digest(digest: Any) -> int:
    """llm_error_digest 首段即状态码（缺失/非数字一律 0 = 不可判定）。"""
    token = str(digest or "").split(" ", 1)[0].strip()
    return int(token) if token.isdigit() else 0


def _read_events(event_store: Any, session_id: str) -> tuple[list[Any] | None, str]:
    if event_store is None or not bool(getattr(event_store, "enabled", False)):
        return None, "event_store_disabled"
    try:
        if not bool(event_store.exists(session_id)):
            return None, "session_events_missing"
        events = list(event_store.read(session_id) or [])
    except Exception as exc:  # noqa: BLE001 — 读不到即不可判定
        return None, f"event_read_failed:{type(exc).__name__}"
    if int(getattr(event_store, "last_read_skipped", 0) or 0) > 0:
        return None, "event_stream_has_skipped_lines"
    return events, ""


def observe_direct_turn(
    hq: Any,
    *,
    session_id: str,
    event_store: Any,
    now: float | None = None,
    workspace_scope: str = "",
    workspace_epoch: int | None = None,
    model: Any = None,
    reasoning_effort: Any = None,
    reasoning_mode: str = "auto",
) -> dict[str, Any]:
    """直接发送入口：登记观察项（零副作用失败；不存原消息、不伪造 claim）。"""
    ts = float(now) if now is not None else time.time()
    if not isinstance(session_id, str) or not session_id:
        return {"observed": False, "reason_code": RC_DIRECT_FACTS_UNAVAILABLE, "detail": "session_id"}
    if event_store is None or not bool(getattr(event_store, "enabled", False)):
        return {"observed": False, "reason_code": RC_DIRECT_STREAM_UNAVAILABLE, "detail": "event_store_disabled"}
    try:
        baseline = int(event_store.last_seq(session_id))
    except Exception as exc:  # noqa: BLE001 — 基线不可读即不登记（不猜）
        return {
            "observed": False,
            "reason_code": RC_DIRECT_STREAM_UNAVAILABLE,
            "detail": f"last_seq_failed:{type(exc).__name__}",
        }
    if baseline < 0:
        return {"observed": False, "reason_code": RC_DIRECT_STREAM_UNAVAILABLE, "detail": "last_seq_negative"}
    return hq.record_direct_observation(
        session_id=session_id,
        baseline_seq=baseline,
        now=ts,
        workspace_scope=workspace_scope,
        workspace_epoch=workspace_epoch,
        model=model,
        reasoning_effort=reasoning_effort,
        reasoning_mode=reasoning_mode,
    )


def direct_run_facts(event_store: Any, session_id: str, *, baseline_seq: int) -> dict[str, Any]:
    """只读诊断：观察项对应的那一次 run 的事件流事实（首个 baseline 之后的 run.end）。

    V12-529-B4：本函数**只用于诊断展示**，不构成任何准入依据——准入只采信
    ``authoritative_fact_verdict`` 复核的权威 ``overload.exhausted`` 事实。
    """
    out: dict[str, Any] = {
        "available": False,
        "reason": "",
        "settlement": {},
        "run_end": {},
        "interrupted": {},
        "status_code": 0,
        "later_run_ends": 0,
    }
    settlement = journal_settlement(event_store, session_id)
    out["settlement"] = settlement
    if not settlement["available"]:
        out["reason"] = str(settlement.get("reason") or "journal_unavailable")
        return out
    events, reason = _read_events(event_store, session_id)
    if events is None:
        out["reason"] = reason
        return out
    run_ends: list[dict[str, Any]] = []
    interrupted: list[dict[str, Any]] = []
    for event in events:
        seq = int(getattr(event, "seq", 0) or 0)
        etype = str(getattr(event, "type", ""))
        payload = getattr(event, "payload", None) or {}
        if etype == "run.end":
            run_ends.append(
                {
                    "seq": seq,
                    "run_generation": str(payload.get("run_generation") or ""),
                    "reason": str(payload.get("reason") or ""),
                    "model_used": str(payload.get("model_used") or ""),
                    "rounds": int(payload.get("rounds") or 0),
                    "run_incomplete": bool(payload.get("run_incomplete")),
                }
            )
        elif etype == "llm.interrupted":
            interrupted.append(
                {
                    "seq": seq,
                    "reason": str(payload.get("reason") or ""),
                    "error_digest": str(payload.get("error_digest") or ""),
                    "partial_chars": payload.get("partial_chars"),
                    "tool_call_draft_count": payload.get("tool_call_draft_count"),
                }
            )
    after = [row for row in run_ends if int(row["seq"]) > int(baseline_seq)]
    out["available"] = True
    if not after:
        out["reason"] = "run_not_ended"
        return out
    target = after[0]
    out["run_end"] = target
    out["later_run_ends"] = len(after) - 1
    cands = [row for row in interrupted if int(baseline_seq) < int(row["seq"]) < int(target["seq"])]
    out["interrupted"] = cands[-1] if cands else {}
    out["status_code"] = _status_from_digest(out["interrupted"].get("error_digest", ""))
    return out


def establish_direct_handoffs(
    hq: Any,
    *,
    event_store: Any,
    now: float | None = None,
) -> list[dict[str, Any]]:
    """bounded tick 内的直接发送判据：观察 / 过期 / 等待（不新建调度层）。

    准入只采信权威 ``overload.exhausted`` 事实（唯一、同会话、代次与所属 run.end 一致、
    ingress 在本次观察窗口内、auto_recoverable=true）；机械判据仅作诊断。V12-B6：即使
    权威事实成立也**不再建立第二个可派发交接项**——过载恢复统一走 ``run.yield_handoff``
    接续项，本观察项只绑定/过期（D8 §4.2）。
    """
    ts = float(now) if now is not None else time.time()
    results: list[dict[str, Any]] = []
    for obs in hq.direct_observations():
        session_id = str(obs.get("session_id") or "")
        queue_id = str(obs.get("queue_id") or "")
        baseline = obs.get("baseline_seq")
        sha = direct_observation_sha256(obs)
        row: dict[str, Any] = {
            "queue_id": queue_id,
            "session_id": session_id,
            "decision": "wait",
            "reason_code": "",
            "applied": False,
        }
        if not isinstance(baseline, int) or isinstance(baseline, bool):
            row["decision"] = "hold"
            row["reason_code"] = RC_DIRECT_FACTS_UNAVAILABLE
            results.append(row)
            continue
        # V12-529-B4：只采信权威事实（D4 裁决 (a)）。run.end + llm.interrupted + 状态码
        # 仅作诊断展示（diagnostics），绝不构成准入依据。
        verdict = authoritative_fact_verdict(
            event_store,
            session_id,
            baseline_seq=int(baseline),
            ingress_queue_id="",
            require_run_end=True,
        )
        if not verdict["stream_available"]:
            row["reason_code"] = RC_DIRECT_STREAM_UNAVAILABLE
            results.append(row)
            continue
        diagnostics = direct_run_facts(event_store, session_id, baseline_seq=baseline)

        def _expire(
            reason_code: str, queue_id: str, sha: str, row: dict[str, Any]
        ) -> dict[str, Any]:
            applied = hq.expire_direct_observation(
                queue_id,
                expected_observation_sha256=sha,
                reason_code=reason_code,
                now=ts,
            )
            row["decision"] = "expire"
            row["reason_code"] = str(applied.get("reason_code") or "")
            row["applied"] = bool(applied.get("applied"))
            return row

        if not verdict["admit"]:
            reason_code = str(verdict["reason_code"] or RC_FACT_MISSING)
            # 事实未到 / 本 run 终态未到 → 等待（不建立、不重放、不接管）；其余一律终态过期。
            pending = reason_code == RC_FACT_RUN_NOT_ENDED or (
                reason_code == RC_FACT_MISSING
                and not int(verdict["run_ends_after_baseline"])
            )
            if pending:
                created = float(obs.get("created_at") or 0)
                if created and ts - created > DIRECT_OBSERVATION_TTL_S:
                    results.append(_expire("observation_ttl_expired", queue_id, sha, row))
                else:
                    row["reason_code"] = RC_DIRECT_RUN_ACTIVE
                    results.append(row)
                continue
            results.append(_expire(reason_code, queue_id, sha, row))
            continue

        target = verdict["run_end"]
        # V12-B6（D8 §4.2）：过载恢复统一走 run.yield_handoff 接续项。直接发送观察项
        # **不再**建立第二个可派发交接项：权威 yield handoff 存在即绑定（观察项终态过期，
        # 过期原因标注绑定），不存在即如实标注无权威 handoff（不派发、不重放、不接管）。
        from llm_loop.web.yield_continuation import (
            RC_OVERLOAD_OBS_BOUND,
            RC_OVERLOAD_OBS_NO_HANDOFF,
            REASON_OVERLOAD_EXHAUSTED,
            scan_yield_facts,
        )

        scan = scan_yield_facts(event_store, session_id)
        bound_seq: Any = None
        if scan.get("status") == "known":
            for handoff_row in scan.get("handoffs") or []:
                payload = handoff_row["payload"]
                if REASON_OVERLOAD_EXHAUSTED not in [
                    str(code) for code in (payload.get("reason_codes") or [])
                ]:
                    continue
                if str(payload.get("origin_run_generation") or "") == str(
                    target["run_generation"]
                ):
                    bound_seq = int(handoff_row["seq"])
                    break
        expire_reason = (
            RC_OVERLOAD_OBS_BOUND if bound_seq is not None else RC_OVERLOAD_OBS_NO_HANDOFF
        )
        expired = _expire(expire_reason, queue_id, sha, row)
        expired["bound_handoff_seq"] = bound_seq
        expired["diagnostics"] = {
            "digest_status_code": int(diagnostics.get("status_code") or 0),
            "later_run_ends": int(diagnostics.get("later_run_ends") or 0),
        }
        results.append(expired)
    return results


def overload_handoff_view(
    hq: Any, *, now: float | None = None, session_id: str | None = None
) -> list[dict[str, Any]]:
    """D2 展示用只读投影：真实等待、下次恢复时间、恢复条件、UNKNOWN 标注与实际结果。

    只读既有账本事实，不新建调度层；``session_id`` 给定时按会话过滤（供既有受鉴权
    端点复用）。缺失值一律显式 ``unknown``（汇总于 ``unknown_fields``），不以 0/空串
    冒充已知。
    """
    from llm_loop.web.human_turn_queue import HumanTurnQueue

    ts = float(now) if now is not None else time.time()
    out: list[dict[str, Any]] = []
    for item in hq.snapshot_items():
        if item.get("origin") != OVERLOAD_HANDOFF_ORIGIN:
            continue
        if session_id is not None and str(item.get("session_id") or "") != str(session_id):
            continue
        facts = item.get("handoff") if isinstance(item.get("handoff"), dict) else {}
        state = str(item.get("status") or "")
        hold_reason = str(item.get("hold_reason") or "")
        next_at = float(facts.get("next_at") or 0)
        recheck_at = float(item.get("recheck_at") or 0)
        wake_at = recheck_at or next_at
        observation_only = bool(item.get("handoff_observation_only"))
        if observation_only:
            # 观测态永不自动恢复（唯一可派发项 = run.yield_handoff 接续项）。
            wake_at = 0.0
        if hold_reason:
            reason_code = hold_reason
        elif state == HANDOFF_PENDING_STATUS:
            reason_code = RC_WAITING
        else:
            reason_code = HumanTurnQueue._safe_run_reason(item) or state
        recovery_condition = HOLD_RECOVERY_CONDITIONS.get(reason_code, "")
        if not recovery_condition:
            # V12-B6：观测化原因码的恢复条件取统一接续契约（yield_continuation）。
            from llm_loop.web.yield_continuation import (
                HOLD_RECOVERY_CONDITIONS as _YC_RECOVERY_CONDITIONS,
            )

            recovery_condition = _YC_RECOVERY_CONDITIONS.get(reason_code, "")
        raw_settlement = facts.get("settlement")
        settlement: dict[str, Any] = (
            raw_settlement if isinstance(raw_settlement, dict) else {}
        )
        raw_budget = facts.get("budget")
        budget: dict[str, Any] = raw_budget if isinstance(raw_budget, dict) else {}
        raw_task_budget = budget.get("task_budget")
        task_budget: dict[str, Any] = (
            raw_task_budget if isinstance(raw_task_budget, dict) else {}
        )
        raw_rounds = budget.get("rounds")
        rounds: dict[str, Any] = raw_rounds if isinstance(raw_rounds, dict) else {}
        raw_permission = facts.get("permission")
        permission: dict[str, Any] = (
            raw_permission if isinstance(raw_permission, dict) else {}
        )
        raw_ingress = facts.get("ingress")
        ingress: dict[str, Any] = raw_ingress if isinstance(raw_ingress, dict) else {}
        raw_receipts = facts.get("tool_receipts")
        receipts: dict[str, Any] = raw_receipts if isinstance(raw_receipts, dict) else {}
        row: dict[str, Any] = {
            "handoff_id": str(facts.get("handoff_id") or ""),
            "queue_id": str(item.get("queue_id") or ""),
            "session_id": str(item.get("session_id") or ""),
            "state": state,
            "reason_code": reason_code,
            "recovery_condition": recovery_condition,
            "chain_id": str(facts.get("chain_id") or ""),
            "attempt": int(facts.get("attempt") or 0),
            "start_attempts": int(item.get("handoff_start_attempts") or 0),
            "recorded_at": float(facts.get("recorded_at") or 0),
            "next_at": next_at,
            "recheck_at": recheck_at,
            # 下次恢复时间：终态 HOLD 无 recheck_at 时为 0（不自动恢复，需人工处置）。
            "next_recovery_at": wake_at,
            "wait_remaining_s": max(0.0, wake_at - ts),
            "promoted_at": float(item.get("handoff_admitted_at") or 0),
            "claimed_at": float(item.get("claimed_at") or 0),
            "terminal_at": float(item.get("terminal_at") or 0),
            "run_generation": str(facts.get("run_generation") or ""),
            "original_operation": dict(facts.get("root") or {}),
            "previous_queue_id": str(facts.get("previous_queue_id") or ""),
            "goal_id": str(facts.get("goal_id") or ""),
            "task_id": str(facts.get("task_id") or ""),
            "goal_task_source": str(facts.get("goal_task_source") or ""),
            "budget": facts.get("budget"),
            "budget_status": str(facts.get("budget_status") or UNKNOWN),
            "task_budget_status": str(task_budget.get("status") or UNKNOWN),
            "rounds": dict(rounds),
            "permission": dict(permission),
            "permission_status": str(facts.get("permission_status") or UNKNOWN),
            "ingress": dict(ingress),
            "authorization_kind": str((facts.get("authorization") or {}).get("kind") or ""),
            # V12-B6（D8 §4.2）：过载账本条目只作观测/绑定；唯一可派发项是接续项。
            "observation_only": bool(item.get("handoff_observation_only")),
            "dispatchable": not bool(item.get("handoff_observation_only"))
            and state in ("queued", "claimed"),
            "bound_handoff_seq": item.get("handoff_bound_seq", UNKNOWN),
            "bound_idempotency_key": str(item.get("handoff_bound_key") or ""),
            "observed_at": float(item.get("handoff_observed_at") or 0),
            "unified_continuation": "run.yield_handoff",
            "last_settlement": dict(settlement.get("last_receipt") or {}),
            "unsettled": list(settlement.get("unsettled") or []),
            # ── 实际模型 / 实际次数 / 实际等待：全部取自权威事实，缺失即 unknown ──
            "model": str(item.get("model") or facts.get("model") or ""),
            "model_source": str(facts.get("model_source") or ""),
            "session_model_override": facts.get("session_model_override"),
            "override_strict": bool(facts.get("override_strict")),
            "fallback_receipt": facts.get("fallback_receipt"),
            "status_code": facts.get("status_code", UNKNOWN),
            "provider_code": str(facts.get("provider_code") or UNKNOWN),
            "abort_reason": str(facts.get("abort_reason") or UNKNOWN),
            "fact_source": str(facts.get("fact_source") or ""),
            "fact_schema": str(facts.get("fact_schema") or ""),
            "fact_seq": facts.get("fact_seq"),
            "provider_attempts": facts.get("provider_attempts", UNKNOWN),
            "overload_retries_used": facts.get("overload_retries_used", UNKNOWN),
            "overload_retry_max": facts.get("overload_retry_max", UNKNOWN),
            "attempt_cap": facts.get("attempt_cap", UNKNOWN),
            "retry_after_s": facts.get("retry_after_s"),
            "retry_after_status": str(facts.get("retry_after_status") or UNKNOWN),
            "retry_after_usable": bool(facts.get("retry_after_usable")),
            "retry_after_malformed": bool(facts.get("retry_after_malformed")),
            "wait_s": float(facts.get("wait_s") or 0),
            "unfinished_round": facts.get("unfinished_round"),
            "rounds_used": facts.get("rounds_used", UNKNOWN),
            "not_recoverable_reasons": list(facts.get("not_recoverable_reasons") or []),
            "observation_baseline_seq": facts.get("observation_baseline_seq"),
            "run_end": dict(facts.get("run_end") or {}),
            "diagnostics": dict(facts.get("diagnostics") or {}),
            # 实际结果：最后结算回执 / 未结算 / 待收口 / run 终态 / 权威副作用事实。
            "result_state": {
                "last_receipt": dict(settlement.get("last_receipt") or {}),
                "unsettled": list(settlement.get("unsettled") or []),
                "pending_receipt_recovery": list(
                    settlement.get("pending_receipt_recovery") or []
                ),
                "run_end": dict(facts.get("run_end") or {}),
                "settled_count": receipts.get("settled_count", UNKNOWN),
                "tool_receipts_status": str(receipts.get("status") or UNKNOWN),
            },
        }
        row["unknown_fields"] = sorted(key for key, value in row.items() if value == UNKNOWN)
        out.append(row)
    return out
