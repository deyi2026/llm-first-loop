"""安全让出 / 已结算截断的统一接续（V12-B5）——只读判据、账本 CAS 与凭据签发。

范围与边界（不新建调度层、不新建账本、不写 D 侧路径）：

- 账本 = 既有 ``HumanTurnQueue``：接续项是**非活跃**条目（``handoff_pending``），
  不进 FIFO、不阻塞人类轮次、只有 server-fallback 可领；到期提升与领取闸复用既有
  ``settle_*`` / ``_handoff_claim_gate_locked`` 机械面。
- 判据只采信 D 侧 durable 事实 ``run.yield_handoff``（``run.yield_handoff/v1``）与
  ``run.yield_continuation``；机械推断（run 终态原因、文本「继续」、客户端字段）
  一律不作为准入依据。
- **过载 / 安全让出 / 已结算截断**三类恢复统一以 ``run.yield_handoff`` 为唯一可接续
  权威事实（V12-B6 / D8 契约 §4）：过载旧账本条目只作观测或与该 handoff 绑定，
  **绝不**再产生第二个可派发项、**绝不**走普通 ``runner.start``（那会刷新预算、绕过
  验真、可能重放已结算回执）。截断只有在存在权威 handoff 事实时才可接续——截断终态
  若没有权威 handoff 事实（例：``truncation_receipt_not_durable`` 是 fail-closed 终态）
  一律 HOLD，不发明机械判据。
- 未知一律 HOLD：事实不可读 / 副作用或 obligations 未结算 / 预算未知 / 原 run 未终态
  / 已被新的人类输入或新 run 取代 / 已被接续过 → 不建立、不提升、不签发凭据。
- 正常等待不是失败：未结算 obligation、run 未终态、事件流暂不可读都只做有界重查，
  不落终态、不重放原消息。
- 凭据只在派发瞬间由服务端经 D 侧 ``issue_continuation_claim`` 签发（权威 = 会话事件流
  里的 durable 签发事实 ``run.yield_claim_issued``；出示通道 user_metadata 只是引用）；
  绑定字段全部取自 durable handoff 事实，客户端字段、用户 metadata 与固定「继续」提示
  都不构成接续授权。D 侧验真失败一律 HOLD（引擎抛 ``YieldContinuationRefusedError``，
  绝不把接续提示当普通用户消息执行）。
- 已签发但 run 不会启动 / 未被消费的所有路径（工作区切换、启动异常、run 未启动、条目
  取消、判据终态 HOLD、run 终态但 attach 未消费）都必须撤销凭据（幂等、跨重启）；
  未签发不撤销。撤销由 ``reconcile_continuation_claims`` 在同一 bounded tick 内有界收口。
"""

from __future__ import annotations

import copy
import hashlib
import json
import logging
import os
import threading
import time
import uuid
from collections.abc import Callable
from typing import Any, TypeGuard

from llm_loop.web.human_turn_queue import (
    HANDOFF_PENDING_STATUS,
    OVERLOAD_HANDOFF_ORIGIN,
    YIELD_CONTINUATION_ORIGIN,
    handoff_facts_sha256,
)

logger = logging.getLogger(__name__)

UNKNOWN = "unknown"

YIELD_EVENT_TYPE = "run.yield_handoff"
YIELD_CONTINUATION_EVENT = "run.yield_continuation"
YIELD_SCHEMA = "run.yield_handoff/v1"
YIELD_CONTINUATION_SCHEMA = "run.yield_continuation/v1"
RUN_END_EVENT = "run.end"
HUMAN_INGRESS_EVENT = "message.appended"
# 自动收口/接续状态的同会话同目标同代次展示事实（只读投影复用，不新开扫描面）。
AUTONOMY_NOTICE_EVENTS = frozenset(
    {
        "autonomy.goal_completion_conflict",
        "autonomy.goal_completion_blocked",
        "autonomy.goal_completed",
        "autonomy.continuation_handoff_not_recorded",
        "autonomy.goal_facts_unavailable",
    }
)

CONTINUATION_MESSAGE = (
    "[系统接续] 上一轮在安全轮边界让出（未宣称完成）。"
    "请从已持久化的会话状态继续未完成的工作；已结算的工具调用不得重放，"
    "原预算不得刷新。"
)

# ── 机器可读原因码 ──────────────────────────────────────────────────────────
RC_FACTS_UNAVAILABLE = "yield_continuation_facts_unavailable"
RC_NO_HANDOFF = "yield_continuation_no_handoff"
RC_HANDOFF_CHANGED = "yield_continuation_handoff_changed"
RC_SCHEMA = "yield_continuation_schema_unknown"
RC_SESSION = "yield_continuation_session_mismatch"
RC_GENERATION = "yield_continuation_generation_unknown"
RC_KEY_MISSING = "yield_continuation_idempotency_key_missing"
RC_CLAIM_POLICY = "yield_continuation_claim_policy_invalid"
RC_INGRESS = "yield_continuation_ingress_unknown"
RC_OBLIGATIONS_UNKNOWN = "yield_continuation_obligations_unknown"
RC_OBLIGATIONS_OUTSTANDING = "yield_continuation_obligations_outstanding"
RC_SIDE_EFFECTS_UNKNOWN = "yield_continuation_side_effects_unknown"
RC_SIDE_EFFECTS_UNSETTLED = "yield_continuation_side_effects_unsettled"
RC_ROUND_BUDGET_UNKNOWN = "yield_continuation_round_budget_unknown"
RC_ROUND_BUDGET_EXHAUSTED = "yield_continuation_round_budget_exhausted"
RC_TASK_BUDGET_UNKNOWN = "yield_continuation_task_budget_unknown"
RC_TASK_BUDGET_REVOKED = "yield_continuation_task_budget_revoked"
RC_ALREADY_CONTINUED = "yield_continuation_already_continued"
RC_RUN_NOT_ENDED = "yield_continuation_run_not_ended"
RC_SUPERSEDED_BY_INGRESS = "yield_continuation_superseded_by_new_ingress"
RC_CLAIM_ORIGIN = "yield_continuation_claim_origin_invalid"
RC_CLAIM_ITEM_NOT_CLAIMED = "yield_continuation_claim_item_not_claimed"
RC_CLAIM_FACTS_CHANGED = "yield_continuation_claim_facts_changed"
RC_CLAIM_INVALID = "yield_continuation_claim_invalid"
RC_CLAIM_INGRESS_MISMATCH = "yield_continuation_ingress_channel_mismatch"
RC_CANCEL_FACTS_UNAVAILABLE = "yield_continuation_cancel_facts_unavailable"
RC_RUN_CANCELLED = "yield_continuation_run_cancelled"
RC_LIVE_BUDGET_UNKNOWN = "yield_continuation_live_budget_unknown"
RC_MODEL_POLICY_UNKNOWN = "yield_continuation_model_policy_unknown"
RC_PENDING_TOOL_DECLARATIONS = "yield_continuation_pending_tool_declarations"
RC_ISSUER_UNAVAILABLE = "yield_continuation_issuer_unavailable"
RC_ISSUANCE_REFUSED = "yield_continuation_issuance_refused"
RC_WAITING = "yield_continuation_waiting"
RC_CLAIM_ANCHOR_FAILED = "yield_continuation_claim_anchor_failed"
RC_CLAIM_REVOKED_UNCONSUMED = "yield_continuation_claim_revoked_unconsumed"
# V12-C30：签发调用之后 run 不会启动（回执异常/非 dict/非 issued/错绑）时的撤销原因。
RC_CLAIM_REVOKED_UNDISPATCHED = "yield_continuation_claim_revoked_undispatched"
RC_CLAIM_CONSUMED = "yield_continuation_claim_consumed"
RC_RECHECK_REQUESTED = "yield_continuation_recheck_requested"
# V13-D2：人工授权「已承接结清」终态（absorbed）——不再等待、不再派发、审计保留。
RC_ABSORBED = "yield_continuation_absorbed_by_new_run"
RC_DISPATCHABLE_CONFLICT = "yield_continuation_dispatchable_conflict"
RC_DELEGATED_AUTHORIZATION_UNKNOWN = "yield_continuation_delegated_authorization_unknown"
RC_DELEGATED_AUTHORIZATION_INACTIVE = "yield_continuation_delegated_authorization_inactive"
RC_AUTONOMY_FACTS_NOT_AUTHORITATIVE = "yield_continuation_autonomy_facts_not_authoritative"
RC_AUTONOMY_MANDATE_UNKNOWN = "yield_continuation_autonomy_mandate_unknown"
RC_AUTONOMY_WAIT = "yield_continuation_autonomy_wait"
RC_AUTONOMY_MANDATE_INACTIVE = "yield_continuation_autonomy_mandate_inactive"

# V12-B7（D9 §4.5）：交接事实块（截断/过载）不权威即不得建立可派发接续项。
RC_TRUNCATION_FACTS_NOT_AUTHORITATIVE = "yield_continuation_truncation_facts_not_authoritative"
RC_OVERLOAD_FACTS_NOT_AUTHORITATIVE = "yield_continuation_overload_facts_not_authoritative"

# 2026-12-23（会话 896a6dce 活锁实证）：同一未验证句柄集已连续导致让出（第 2 次）
# → 不再自动接续（否则每代 run 1 轮即让出、无限重启）；转终态 HOLD 需人工处置该句柄。
RC_UNVERIFIED_HANDLE_STALL = "yield_continuation_unverified_handle_stall"

# V12-B6：过载旧账本条目的观测化原因（可派发权威唯一 = run.yield_handoff 接续项）。
RC_OVERLOAD_OBS_BOUND = "overload_observation_bound_to_yield_handoff"
RC_OVERLOAD_OBS_NO_HANDOFF = "overload_observation_no_authoritative_yield_handoff"
RC_OVERLOAD_OBS_FACTS_UNAVAILABLE = "overload_observation_yield_facts_unavailable"
RC_OVERLOAD_OBS_ONLY = "overload_handoff_observation_only"

# D8 §4：过载交接事实的权威 reason_code（与 D 侧常量同值；不 import D 侧模块）。
REASON_OVERLOAD_EXHAUSTED = "overload_exhausted"
REASON_TRUNCATION_SETTLED = "truncation_settled"
REASON_GOAL_UNFINISHED = "goal_unfinished"
AUTONOMY_BUDGET_SOURCE = "autonomy_mandate"

AUTONOMY_CONTINUATION_MESSAGE = (
    "[自主接续] 目标仍未收口；本 run 由用户签发的有界自主授权自动启动。"
    "请按 durable 状态继续未完成的工作：已结算的工具调用不得重放；"
    "开始前先调用 get_goal 读取最新检查点（含下一步与可回读证据引用）；"
    "任务细节用 task_frontier/task_get，压缩后原文用 task_state 的引用与分页，已具备足够事实时不重复查；"
    "不要停下来询问用户常规决策，自主选择最优方案并直接实施；"
    "若确需用户决策或触及授权边界，调用 update_goal(blocked) 并说明事实。"
)

# 终态 HOLD：不再自动重查（需人工处置）。其余原因按有界 recheck 重查。
# R9 patch cf8c73a674e2 P1：RC_PENDING_TOOL_DECLARATIONS 移出本集——其恢复条件是
# 「先结算后自动重查」（与 RC_SIDE_EFFECTS_UNSETTLED 同族：journal recover 收口后由
# bounded tick 重判），归入终态集造成「文案承诺自动重查、行为永不重查」的自相矛盾。
# R9 patch cf8c73a674e2 P2-4 + 179a6631707c P2-3（同类 twin 一并闭合）：文案为
# 「人工核验/处置」语义的原因码必须归入本集（RC_ROUND_BUDGET_UNKNOWN /
# RC_TASK_BUDGET_UNKNOWN / RC_CANCEL_FACTS_UNAVAILABLE），否则 bounded tick 每
# ~300s 无限重查且无升级信号——文案与行为背离。RC_TASK_BUDGET_REVOKED 双列系
# 历史冗余，frozenset 去重无害（179a6631707c P2-2 hygiene，保留一处）。
FINAL_HOLD_REASONS = frozenset(
    {
        RC_HANDOFF_CHANGED,
        RC_SCHEMA,
        RC_SESSION,
        RC_GENERATION,
        RC_KEY_MISSING,
        RC_CLAIM_POLICY,
        RC_INGRESS,
        RC_ROUND_BUDGET_UNKNOWN,
        RC_ROUND_BUDGET_EXHAUSTED,
        RC_TASK_BUDGET_UNKNOWN,
        RC_TASK_BUDGET_REVOKED,
        RC_ALREADY_CONTINUED,
        RC_SUPERSEDED_BY_INGRESS,
        RC_NO_HANDOFF,
        RC_CLAIM_INGRESS_MISMATCH,
        RC_RUN_CANCELLED,
        RC_CANCEL_FACTS_UNAVAILABLE,
        RC_MODEL_POLICY_UNKNOWN,
        RC_TRUNCATION_FACTS_NOT_AUTHORITATIVE,
        RC_OVERLOAD_FACTS_NOT_AUTHORITATIVE,
        RC_AUTONOMY_FACTS_NOT_AUTHORITATIVE,
        RC_AUTONOMY_MANDATE_INACTIVE,
        RC_UNVERIFIED_HANDLE_STALL,
    }
)

HOLD_RECOVERY_CONDITIONS: dict[str, str] = {
    RC_FACTS_UNAVAILABLE: "会话事件流恢复可读且无损坏行后，按原事实自动重查。",
    RC_NO_HANDOFF: "本会话没有权威让出交接事实；不自动放行，需人工核验事件流。",
    RC_HANDOFF_CHANGED: "权威交接事实已变化（出现更新的 handoff）；需人工处置，不自动改绑。",
    RC_SCHEMA: "权威交接事实 schema 不受支持；不自动放行，需人工核验。",
    RC_SESSION: "权威交接事实不属于本会话；不自动放行，需人工核验。",
    RC_GENERATION: "原 run 代次未知；接续必须新代次，故不自动放行，需人工处置。",
    RC_KEY_MISSING: "权威交接事实缺幂等键；不自动放行，需人工核验。",
    RC_CLAIM_POLICY: "已尝试自动接续但未放行：交接事实未要求凭据或自称可自动接续；不签发凭据，需人工核验后处置。",
    RC_INGRESS: "原 ingress 通道事实未知；接续不得换通道，故不自动放行。",
    RC_OBLIGATIONS_UNKNOWN: "子任务 obligation 事实不可读；恢复可读后自动重查。",
    RC_OBLIGATIONS_OUTSTANDING: "仍有未结算子任务 obligation；无正式移交机制，先结算后自动重查。",
    RC_SIDE_EFFECTS_UNKNOWN: "工具副作用结算事实不可读；恢复可读后自动重查。",
    RC_SIDE_EFFECTS_UNSETTLED: "存在未结算工具执行；由后续 run 的 journal recover 收口（不重放）后重查。",
    RC_ROUND_BUDGET_UNKNOWN: "原轮次预算事实未知；不得凭空刷新预算，需人工核验后处置。",
    RC_ROUND_BUDGET_EXHAUSTED: "原轮次预算扣除已用轮次后无余量；不得靠新 run 刷新，需人工处置。",
    RC_TASK_BUDGET_UNKNOWN: "原任务预算事实未知；需人工核验授权后处置。",
    RC_TASK_BUDGET_REVOKED: "原任务预算已撤销/停止；重新授权后重查，或人工取消本接续项。",
    RC_ALREADY_CONTINUED: "该 handoff 已被接续（首写者权威）；不重复接续、不重复结算。",
    RC_RUN_NOT_ENDED: "原 run 终态事件未到；由 bounded tick 按原事实重查（正常等待，不是失败）。",
    RC_SUPERSEDED_BY_INGRESS: "已尝试自动接续但未放行：让出之后已有新的人类输入；旧交接不消费，需人工确认后处置。",
    RC_CLAIM_ORIGIN: "只有接续项可签发接续凭据；不自动放行。",
    RC_CLAIM_ITEM_NOT_CLAIMED: "接续项未被 server-fallback 领取；不签发凭据。",
    RC_CLAIM_FACTS_CHANGED: "派发时权威事实与登记时不一致；不签发凭据，需重新判据。",
    RC_CLAIM_INVALID: "签发的凭据未通过服务端核验；不派发，需人工核验。",
    RC_CLAIM_INGRESS_MISMATCH: "本次派发通道与原 ingress 通道不一致；接续不得换通道，不派发。",
    RC_CANCEL_FACTS_UNAVAILABLE: "取消事实不可读；不得自动复活，需人工核验后处置。",
    RC_RUN_CANCELLED: "该会话已取消/撤销；取消不复活，需人工处置。",
    RC_LIVE_BUDGET_UNKNOWN: "当前任务预算事实不可读；不得凭旧快照接续，恢复可读后重查。",
    RC_MODEL_POLICY_UNKNOWN: "原模型策略事实未知；接续不得静默换模型，需人工核验后处置。",
    RC_PENDING_TOOL_DECLARATIONS: "仍有未回执工具声明；先结算后自动重查。",
    RC_ISSUER_UNAVAILABLE: "服务端签发入口不可用（D 侧签发模块缺失）；不派发，需人工核验。",
    RC_ISSUANCE_REFUSED: "服务端签发被拒绝（原因见 detail）；不派发，由 bounded tick 重新判据。",
    RC_WAITING: "等待到期判据（正常等待，不是失败）。",
    RC_CLAIM_ANCHOR_FAILED: "已签发凭据未能锚定到账本；凭据已撤销且不启动 run，由 bounded tick 重新判据。",
    RC_CLAIM_REVOKED_UNCONSUMED: "凭据已签发但未被消费（run 未启动/已终态而 attach 未生效）；已撤销。",
    RC_CLAIM_CONSUMED: "凭据已被 D 侧 attach 消费（接续已生效）。",
    RC_RECHECK_REQUESTED: "人工已请求重新判据；由 bounded tick 按同一权威事实重查（不绕过任何闸）。",
    RC_DISPATCHABLE_CONFLICT: "同会话仍存在可派发的过载账本条目；不建第二个可派发项，先由 tick 观测化。",
    RC_DELEGATED_AUTHORIZATION_UNKNOWN: "原 run 为委派 ingress 且 coordinator 授权事实不可读；不派发，可读后重查。",
    RC_DELEGATED_AUTHORIZATION_INACTIVE: "原 run 为委派 ingress 且 coordinator 授权（角色+令牌）已撤销/不可用；授权恢复后重查。",
    RC_OVERLOAD_OBS_BOUND: "过载账本条目已绑定权威 run.yield_handoff（唯一可派发项=接续项）；本条只作观测。",
    RC_OVERLOAD_OBS_NO_HANDOFF: "本会话无匹配的权威 run.yield_handoff；不派发、不重放，需人工核验事件流。",
    RC_OVERLOAD_OBS_FACTS_UNAVAILABLE: "会话事件流暂不可读；不派发，可读后由 tick 重新绑定。",
    RC_OVERLOAD_OBS_ONLY: "过载旧账本条目只作观测（可派发权威唯一 = run.yield_handoff 接续项）。",
    RC_TRUNCATION_FACTS_NOT_AUTHORITATIVE: (
        "交接里的截断事实不权威（旧格式无 generation/事实序号、跨代、未精确回读、已执行或"
        "BLOCKED 回执不 durable）；不得建立可派发接续项，需人工核验事件流。"
    ),
    RC_OVERLOAD_FACTS_NOT_AUTHORITATIVE: (
        "交接里的过载事实不权威（状态未知、跨代、无事实序号或不可自动恢复）；"
        "不得建立可派发接续项，需人工核验事件流。"
    ),
    RC_AUTONOMY_FACTS_NOT_AUTHORITATIVE: (
        "交接里的自主授权事实不权威（缺授权块、Goal 不匹配、额度不合法）；"
        "不得建立可派发接续项。"
    ),
    RC_AUTONOMY_MANDATE_UNKNOWN: (
        "自主授权当前状态不可读；可读后按同一事实重查。"
    ),
    RC_AUTONOMY_WAIT: "自主授权保留，待恢复或依赖解除后按原交接重新判定。",
    RC_AUTONOMY_MANDATE_INACTIVE: (
        "自主授权已撤销/过期/耗尽/无进展熔断；不再自动接续，需人工重新签发。"
    ),
    RC_UNVERIFIED_HANDLE_STALL: (
        "同一未验证/过期句柄（orphaned 等）已连续导致让出；不再自动接续。"
        "需人工处置该句柄（如用户授权后 job_abandon 记 abandoned 终态）或恢复其可信终态。"
    ),
}

_REVOKED_BUDGET_PHASES = frozenset(
    {"stopped", "closed", "closed_verified", "cancelled", "canceled", "revoked", "settling"}
)

__all__ = [
    "CONTINUATION_MESSAGE",
    "FINAL_HOLD_REASONS",
    "HOLD_RECOVERY_CONDITIONS",
    "RC_ALREADY_CONTINUED",
    "RC_CLAIM_FACTS_CHANGED",
    "RC_CLAIM_INVALID",
    "RC_CLAIM_ITEM_NOT_CLAIMED",
    "RC_CLAIM_ORIGIN",
    "RC_CLAIM_POLICY",
    "RC_FACTS_UNAVAILABLE",
    "RC_GENERATION",
    "RC_HANDOFF_CHANGED",
    "RC_INGRESS",
    "RC_KEY_MISSING",
    "RC_NO_HANDOFF",
    "RC_OBLIGATIONS_OUTSTANDING",
    "RC_OBLIGATIONS_UNKNOWN",
    "RC_ROUND_BUDGET_EXHAUSTED",
    "RC_ROUND_BUDGET_UNKNOWN",
    "RC_RUN_NOT_ENDED",
    "RC_SCHEMA",
    "RC_SESSION",
    "RC_SIDE_EFFECTS_UNSETTLED",
    "RC_SIDE_EFFECTS_UNKNOWN",
    "RC_SUPERSEDED_BY_INGRESS",
    "RC_TASK_BUDGET_REVOKED",
    "RC_TASK_BUDGET_UNKNOWN",
    "RC_TRUNCATION_FACTS_NOT_AUTHORITATIVE",
    "RC_OVERLOAD_FACTS_NOT_AUTHORITATIVE",
    "RC_UNVERIFIED_HANDLE_STALL",
    "RC_WAITING",
    "RC_CLAIM_ANCHOR_FAILED",
    "RC_CLAIM_CONSUMED",
    "RC_CLAIM_REVOKED_UNCONSUMED",
    "RC_DELEGATED_AUTHORIZATION_INACTIVE",
    "RC_DELEGATED_AUTHORIZATION_UNKNOWN",
    "RC_DISPATCHABLE_CONFLICT",
    "RC_ABSORBED",
    "RC_OVERLOAD_OBS_BOUND",
    "RC_OVERLOAD_OBS_FACTS_UNAVAILABLE",
    "RC_OVERLOAD_OBS_NO_HANDOFF",
    "RC_OVERLOAD_OBS_ONLY",
    "RC_RECHECK_REQUESTED",
    "REASON_OVERLOAD_EXHAUSTED",
    "REASON_TRUNCATION_SETTLED",
    "YIELD_CONTINUATION_ORIGIN",
    "bind_overload_observations",
    "continuation_claim_for_item",
    "continuation_view",
    "promote_due_continuations",
    "ISSUER_ID",
    "reconcile_continuation_claims",
    "record_yield_continuation",
    "revoke_continuation_claim_for_item",
    "scan_yield_facts",
    "yield_fact_verdict",
]


def _is_int(value: Any) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)


def _int_or_unknown(value: Any) -> Any:
    if value is None:
        return UNKNOWN
    try:
        return int(value)
    except (TypeError, ValueError):
        return UNKNOWN


def _payload_sha256(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8", "replace")).hexdigest()


def _event_type(event: Any) -> str:
    return str(getattr(event, "type", "") or "")


def _event_seq(event: Any) -> int:
    try:
        return int(getattr(event, "seq", 0) or 0)
    except (TypeError, ValueError):
        return 0


def _event_payload(event: Any) -> dict[str, Any]:
    payload = getattr(event, "payload", None)
    return payload if isinstance(payload, dict) else {}


def _relevant(event: Any) -> bool:
    return _event_type(event) in {
        YIELD_EVENT_TYPE,
        YIELD_CONTINUATION_EVENT,
        RUN_END_EVENT,
        HUMAN_INGRESS_EVENT,
        *AUTONOMY_NOTICE_EVENTS,
    }


# ── Owner 22:34 P0（Web 活跃态 CPU 治理）：增量扫描状态 ──
# 实证：queue_recovery tick（每 3s）与 WebUI 队列轮询对活跃会话各自全量解析事件流
# （本会话实测 39MB/53.7 万行 ≈ 2-4s Python 解析/GC/UTF8），构成 owner 采样的
# 双并发 textiowrapper_iternext+scanner_call 线程与反复 103-111% CPU。增量路径：
# 事实流 append-only ⇒ 段名→byte offset 记忆后只解析新行（毫秒级）；段消失/缩短/
# 损坏/任何不确定 → 全量重建（fail-safe，正确性优先）。状态有界（LRU 64 会话）。
_YIELD_SCAN_STATE: dict[str, dict[str, Any]] = {}
_YIELD_SCAN_STATE_MAX_SESSIONS = 64
_YIELD_SCAN_LOCK = threading.Lock()
_SCAN_LIST_KEYS = (
    "handoffs",
    "continuations",
    "run_ends",
    "human_ingress",
    "autonomy_notices",
)


def _scan_row(event: Any) -> dict[str, Any]:
    return {"seq": _event_seq(event), "payload": _event_payload(event)}


def _append_scan_event(out: dict[str, Any], event: Any) -> None:
    kind = _event_type(event)
    if kind == YIELD_EVENT_TYPE:
        out["handoffs"].append(_scan_row(event))
    elif kind == YIELD_CONTINUATION_EVENT:
        out["continuations"].append(_scan_row(event))
    elif kind == RUN_END_EVENT:
        out["run_ends"].append(_scan_row(event))
    elif kind == HUMAN_INGRESS_EVENT and str(_event_payload(event).get("role") or "") == "user":
        out["human_ingress"].append(_scan_row(event))
    elif kind in AUTONOMY_NOTICE_EVENTS:
        row = _scan_row(event)
        row["type"] = kind
        out["autonomy_notices"].append(row)


def scan_yield_facts(event_store: Any, session_id: str) -> dict[str, Any]:
    """只读扫描本会话的让出/接续/run 终态/人类输入事实；读不到即 unknown。

    Owner 22:34 P0：优先增量（EventLogStore.read_after，段名→byte offset 尾读）；
    段消失/缩短/损坏增量/任何不确定 → 全量重建（``read_matching`` 回退，fail-closed
    语义与 skipped 判据原样保持）。状态 per（store, session）有界缓存；无状态则
    首次经 read_after 空 offsets 一次完成全量+建 offsets（不重复解析两遍）。
    """
    out: dict[str, Any] = {
        "status": "unknown",
        "reason": "",
        "handoffs": [],
        "continuations": [],
        "run_ends": [],
        "human_ingress": [],
        "autonomy_notices": [],
    }
    if event_store is None or not bool(getattr(event_store, "enabled", False)):
        out["reason"] = "event_store_disabled"
        return out
    try:
        if not bool(event_store.exists(session_id)):
            out["reason"] = "session_events_missing"
            return out
    except Exception as exc:  # noqa: BLE001 — 读不到即不可判定
        out["reason"] = f"event_read_failed:{type(exc).__name__}"
        return out

    cache_key = f"{getattr(event_store, '_dir', '') or ''}:{session_id}"
    # 键用持久目录路径而非 id(store)：CPython id 会随对象回收复用（tmp_path 各测试
    # 的新实例可能撞上已逐出状态的地址），目录路径才是跨实例稳定的持久身份。
    reader: Callable[[str, Callable[[Any], bool]], list[Any]] | None = getattr(
        event_store, "read_matching", None
    )
    incremental = callable(getattr(event_store, "read_after", None))
    state: dict[str, Any] | None = None
    if incremental:
        with _YIELD_SCAN_LOCK:
            state = _YIELD_SCAN_STATE.get(cache_key)
            # R9 patch 7ea39e185f02 P1（并发单飞 double-check 基线）：读取基线快照。
            baseline = dict(state["offsets"]) if state else {}
        try:
            # IO 在锁外：全量/增量解析 2-4s 不得阻塞并发 scanner。
            result = event_store.read_after(session_id, baseline, predicate=_relevant)
        except Exception:  # noqa: BLE001 — 增量探测失败即回退全量（正确性优先）
            result = None
        if result is not None and result[2] > 0 and state is not None:
            # R9 patch 7ea39e185f02 P2-3：delta 内现损坏行——"fresh"只会是 delta-only
            # 陷阱（缺累积事实）。丢弃 delta 结果，走下方 read_matching 全量回退
            #（其 skipped 判据覆盖全流，语义原样）。
            result = None
        if result is not None:
            events, offsets, skipped_delta = result
            if state is not None and skipped_delta == 0 and state.get("clean"):
                with _YIELD_SCAN_LOCK:
                    if state.get("offsets") != baseline:
                        # P1 double-check：等待 IO 期间对方 scanner 已吸收本基线之后的
                        # delta——放弃本次合并（防重复行/防并发 mutate/sort 竞争），
                        # 直接返回当前缓存事实（已含本基线之后的全部事实）。
                        return copy.deepcopy(state["facts"])
                    # R9 patch 10b076e81ee8 P0 修复：delta 行必须**先写回缓存 facts**再
                    # 返回——只推进 offsets 不写回会让下次命中丢失新事件（权威事实账本
                    # 残缺=数据丢失）。持锁内合并+深拷贝返回（缓存结构不被污染）。
                    for event in events:
                        _append_scan_event(state["facts"], event)
                    for key in _SCAN_LIST_KEYS:
                        state["facts"][key].sort(key=lambda r: r["seq"])
                    state["facts"]["reason"] = ""
                    state["facts"]["status"] = "known"
                    state["offsets"] = offsets
                    _YIELD_SCAN_STATE[cache_key] = state
                    return copy.deepcopy(state["facts"])
            # 全量（首次/回退）：skipped 全量计数判据原样；build from scratch。
            fresh: dict[str, Any] = {
                "status": "known",
                "reason": "",
                "handoffs": [],
                "continuations": [],
                "run_ends": [],
                "human_ingress": [],
                "autonomy_notices": [],
            }
            skipped_total = skipped_delta
            for event in events:
                _append_scan_event(fresh, event)
            if skipped_total > 0:
                # R9 patch 1362c219c62b P2-3：流中出现损坏行 → unknown 已是 fail-closed；
                # 事实列表**清空返回**（部分事实+unknown 与回退路径「读不到=空+unknown」
                # 语义一致，不给调用方一半真相）。
                fresh["reason"] = "event_stream_has_skipped_lines"
                fresh["status"] = "unknown"
                for key in _SCAN_LIST_KEYS:
                    fresh[key] = []
            for key in _SCAN_LIST_KEYS:
                fresh[key].sort(key=lambda r: r["seq"])
            if skipped_total == 0 and incremental:
                # R9 patch 10b076e81ee8 P2-1 修复：缓存存副本、返回原件——防调用方
                # mutation 污染缓存（P2-1 教训在基线分支同样适用）。
                with _YIELD_SCAN_LOCK:
                    _YIELD_SCAN_STATE[cache_key] = {
                        "offsets": offsets,
                        "facts": copy.deepcopy(fresh),
                        "clean": True,
                    }
                    while len(_YIELD_SCAN_STATE) > _YIELD_SCAN_STATE_MAX_SESSIONS:
                        _YIELD_SCAN_STATE.pop(next(iter(_YIELD_SCAN_STATE)), None)
            return fresh

    # 回退：无增量 API 或增量不确定 → 原全量 read_matching 语义（skipped 判据原样）。
    # R9 patch 1362c219c62b P2-2：回退成功后**清除**该会话增量状态——旧 offsets 保留
    # 会让下轮增量以陈旧基线合并（基线读时段可能已被推进/改写）→ 先清空，下轮全量
    # 重建基线后再恢复增量（正确性优先，一次全量成本可承受）。
    with _YIELD_SCAN_LOCK:
        _YIELD_SCAN_STATE.pop(cache_key, None)
    try:
        if callable(reader):
            events = list(reader(session_id, _relevant) or [])
        else:
            events = [e for e in (event_store.read(session_id) or []) if _relevant(e)]
    except Exception as exc:  # noqa: BLE001 — 读不到即不可判定
        out["reason"] = f"event_read_failed:{type(exc).__name__}"
        return out
    if int(getattr(event_store, "last_read_skipped", 0) or 0) > 0:
        out["reason"] = "event_stream_has_skipped_lines"
        return out
    for event in events:
        _append_scan_event(out, event)
    for key in _SCAN_LIST_KEYS:
        out[key].sort(key=lambda r: r["seq"])
    out["status"] = "known"
    return out


def _reject(reason_code: str, **extra: Any) -> dict[str, Any]:
    row: dict[str, Any] = {"admit": False, "reason_code": reason_code, "detail": ""}
    row.update(extra)
    return row


def _handoff_facts_problem(payload: dict[str, Any], origin_generation: str) -> str:
    """交接事实块（截断/过载）的权威性闸：与 D 侧写盘闸同口径（fail-closed）。

    V12-B7（D9 §4.5）：旧格式（无 ``run_generation`` / 无事实序号）、跨代、未精确回读的
    截断事实**永不**可接续——B 侧不得为其建立可派发接续项（否则会签发凭据并启动一个
    D 侧 attach 必然拒绝的 run）。过载块同口径。块状态既非 ``known`` 也非 ``absent``
    时 D 侧 attach 亦无条件拒绝，故此处一并拒绝。缺该块的旧交接事实不适用（同 D 侧）。
    """

    reasons = {str(code) for code in (payload.get("reason_codes") or [])}
    for key, reason_code, required_reason in (
        ("truncation", RC_TRUNCATION_FACTS_NOT_AUTHORITATIVE, REASON_TRUNCATION_SETTLED),
        ("overload", RC_OVERLOAD_FACTS_NOT_AUTHORITATIVE, REASON_OVERLOAD_EXHAUSTED),
    ):
        block = payload.get(key)
        if not isinstance(block, dict):
            continue
        status = str(block.get("status") or "")
        if status not in {"known", "absent"}:
            return reason_code
        if required_reason not in reasons or status != "known":
            continue
        if str(block.get("run_generation") or "") != origin_generation:
            return reason_code
        fact_seq = block.get("fact_seq")
        if not _is_int(fact_seq) or int(fact_seq) <= 0:
            return reason_code
        if key == "truncation":
            if not (
                block.get("readback_verified") is True
                and block.get("executed") is False
                and block.get("blocked_receipts_durable") is True
                and str(block.get("partial_sha256") or "")
                and str(block.get("artifact_ref") or "")
            ):
                return reason_code
        elif block.get("auto_recoverable") is not True:
            return reason_code
    return ""


_AWAITING_UNVERIFIED_REASON = "awaiting_unverified_handle"


def _unverified_handle_signature(
    payload: dict[str, Any],
) -> tuple[int, tuple[str, ...]] | None:
    """提取"本轮让出由哪个未验证句柄集触发"的签名；非该原因/缺身份 → None。"""

    try:
        reasons = {str(code) for code in (payload.get("reason_codes") or [])}
    except TypeError:
        return None
    if _AWAITING_UNVERIFIED_REASON not in reasons:
        return None
    progress = payload.get("progress_evidence")
    evidence = progress.get("evidence") if isinstance(progress, dict) else None
    if not isinstance(evidence, dict):
        return None
    raw_refs = evidence.get("unverified_external_job_refs")
    if not isinstance(raw_refs, list):
        # 旧 handoff（字段上线前）回退到合并 refs；仍可识别同一句柄集。
        raw_refs = evidence.get("external_job_refs")
    refs = tuple(sorted({str(x) for x in (raw_refs or []) if str(x)}))
    if not refs:
        return None
    raw_count = evidence.get("unverified_external_handles")
    count = int(raw_count) if _is_int(raw_count) else len(refs)
    return count, refs


def _is_unverified_handle_stall(
    handoffs: list[dict[str, Any]],
    human_ingress: list[dict[str, Any]] | None = None,
) -> bool:
    """同一未验证句柄集连续 2 次触发让出 → 停止自动接续（有界，避免每代 1 轮活锁）。

    "连续"在人类输入处重置：两次让出之间存在 human ingress（user message）时，
    第一次让出已被用户输入取代（RC_SUPERSEDED_BY_INGRESS 只看最新 handoff
    之后的输入，覆盖不到夹在两次 handoff 之间的输入），不得把第二次误判成
    同句柄死循环而拒绝自动接续。
    """

    if len(handoffs) < 2:
        return False
    current = _unverified_handle_signature(handoffs[-1].get("payload") or {})
    if current is None:
        return False
    previous = _unverified_handle_signature(handoffs[-2].get("payload") or {})
    if previous != current:
        return False
    if human_ingress:
        previous_seq = int(handoffs[-2].get("seq") or 0)
        current_seq = int(handoffs[-1].get("seq") or 0)
        if any(
            previous_seq < int(row.get("seq") or 0) < current_seq
            for row in human_ingress
            if isinstance(row, dict)
        ):
            return False
    return True


def yield_fact_verdict(
    event_store: Any,
    session_id: str,
    *,
    expected_handoff_seq: int | None = None,
    now: float | None = None,
    authorization_probe: Any = None,
    mandate_probe: Any = None,
) -> dict[str, Any]:
    """权威让出交接事实的只读判据；``admit=True`` 才可建立/提升/签发凭据。

    ``authorization_probe``（V12-B6）：原 run 为**委派** ingress（coordinator_light
    跟进等）时，自动接续必须仍有 coordinator 授权（角色 + 令牌）——沿用旧过载路径的
    「授权撤销即撤销未来自动接续」安全性质；探针缺失/异常/非 True 一律拒绝（有界重查）。
    """

    del now  # 判据不依赖墙钟；等待语义由调用方按 recheck 处理
    scan = scan_yield_facts(event_store, session_id)
    if scan.get("status") != "known":
        return _reject(RC_FACTS_UNAVAILABLE, detail=str(scan.get("reason") or ""))
    handoffs = scan.get("handoffs") or []
    if not handoffs:
        return _reject(RC_NO_HANDOFF)
    handoff = handoffs[-1]
    seq = int(handoff["seq"])
    payload = handoff["payload"]
    if expected_handoff_seq is not None and int(expected_handoff_seq) != seq:
        return _reject(RC_HANDOFF_CHANGED, handoff_seq=seq)
    if str(payload.get("schema") or "") != YIELD_SCHEMA:
        return _reject(RC_SCHEMA, handoff_seq=seq)
    if str(payload.get("session_id") or "") != str(session_id):
        return _reject(RC_SESSION, handoff_seq=seq)
    origin_generation = str(payload.get("origin_run_generation") or "")
    if not origin_generation or origin_generation == UNKNOWN:
        return _reject(RC_GENERATION, handoff_seq=seq)
    facts_problem = _handoff_facts_problem(payload, origin_generation)
    if facts_problem:
        return _reject(facts_problem, handoff_seq=seq)
    autonomy_raw = payload.get("autonomy")
    autonomy: dict[str, Any] = autonomy_raw if isinstance(autonomy_raw, dict) else {}
    autonomy_status = str(autonomy.get("status") or "") if autonomy_raw is not None else ""
    if autonomy_status not in {"", "known", "absent"}:
        return _reject(RC_AUTONOMY_FACTS_NOT_AUTHORITATIVE, handoff_seq=seq)
    reason_set = {str(code) for code in (payload.get("reason_codes") or [])}
    if REASON_GOAL_UNFINISHED in reason_set and autonomy_status != "known":
        return _reject(RC_AUTONOMY_FACTS_NOT_AUTHORITATIVE, handoff_seq=seq)
    continuation = payload.get("continuation") if isinstance(payload.get("continuation"), dict) else {}
    idempotency_key = str(continuation.get("idempotency_key") or "")
    if not idempotency_key:
        return _reject(RC_KEY_MISSING, handoff_seq=seq)
    if (
        continuation.get("requires_continuation_claim") is not True
        or continuation.get("auto_attach_authorized") is not False
    ):
        return _reject(RC_CLAIM_POLICY, handoff_seq=seq)
    ingress = payload.get("ingress") if isinstance(payload.get("ingress"), dict) else {}
    ingress_channel = str(ingress.get("channel") or "")
    if str(ingress.get("status") or "") != "known" or not ingress_channel:
        return _reject(RC_INGRESS, handoff_seq=seq)
    if bool(ingress.get("delegated")):
        # V12-B6：委派 ingress（coordinator_light 跟进等）的自动接续必须仍有 coordinator
        # 授权；探针缺失/异常/非 True 一律拒绝（不静默降级为普通接续）。
        if authorization_probe is None:
            return _reject(RC_DELEGATED_AUTHORIZATION_UNKNOWN, handoff_seq=seq)
        try:
            authorized = authorization_probe()
        except Exception:  # noqa: BLE001 — 授权事实不可读即未知
            authorized = None
        if authorized is not True:
            return _reject(RC_DELEGATED_AUTHORIZATION_INACTIVE, handoff_seq=seq)
    obligations = payload.get("obligations") if isinstance(payload.get("obligations"), dict) else {}
    if str(obligations.get("status") or "") != "known":
        return _reject(RC_OBLIGATIONS_UNKNOWN, handoff_seq=seq)
    autonomy_outstanding_allowed = (
        autonomy_status == "known" and REASON_GOAL_UNFINISHED in reason_set
    )
    if int(obligations.get("outstanding") or 0) > 0 and not autonomy_outstanding_allowed:
        return _reject(RC_OBLIGATIONS_OUTSTANDING, handoff_seq=seq)
    settlement = (
        payload.get("tool_settlement") if isinstance(payload.get("tool_settlement"), dict) else {}
    )
    if str(settlement.get("status") or "") != "known":
        return _reject(RC_SIDE_EFFECTS_UNKNOWN, handoff_seq=seq)
    if settlement.get("unsettled") or settlement.get("pending_receipt_recovery"):
        return _reject(RC_SIDE_EFFECTS_UNSETTLED, handoff_seq=seq)
    round_budget = payload.get("round_budget") if isinstance(payload.get("round_budget"), dict) else {}
    budget_status = str(round_budget.get("status") or "")
    remaining: Any = UNKNOWN
    if budget_status == "known":
        limit = round_budget.get("max_iterations")
        used = payload.get("rounds_completed")
        if not _is_int(limit) or not _is_int(used):
            return _reject(RC_ROUND_BUDGET_UNKNOWN, handoff_seq=seq)
        if str(round_budget.get("source") or "") == AUTONOMY_BUDGET_SOURCE:
            # 自主授权：每 run 预算由 mandate 签发；授权必须此刻仍活动。
            if autonomy_status != "known" or int(limit) <= 0:
                return _reject(RC_AUTONOMY_FACTS_NOT_AUTHORITATIVE, handoff_seq=seq)
            if mandate_probe is None:
                return _reject(RC_AUTONOMY_MANDATE_UNKNOWN, handoff_seq=seq)
            try:
                mandate_active = mandate_probe(session_id, str(autonomy.get("goal_id") or ""))
            except Exception:  # noqa: BLE001 — 授权事实不可读即未知
                mandate_active = None
            from llm_loop.web.autonomy_decision import Decision

            if isinstance(mandate_active, Decision):
                if mandate_active.mandate_id != autonomy.get("mandate_id"):
                    return _reject(RC_AUTONOMY_MANDATE_INACTIVE, handoff_seq=seq)
                if mandate_active.state in ("paused", "waiting"):
                    return _reject(RC_AUTONOMY_WAIT, handoff_seq=seq, detail=mandate_active.reason,
                                   waiting_id=mandate_active.mandate_id, waiting_rev=mandate_active.revision)
                mandate_active = mandate_active.state == "active"
            if mandate_active is None:
                return _reject(RC_AUTONOMY_MANDATE_UNKNOWN, handoff_seq=seq)
            if mandate_active is not True:
                return _reject(RC_AUTONOMY_MANDATE_INACTIVE, handoff_seq=seq)
            remaining = int(limit)
        else:
            remaining = int(limit) - int(used)
            if remaining <= 0:
                return _reject(RC_ROUND_BUDGET_EXHAUSTED, handoff_seq=seq, remaining_budget=remaining)
    elif budget_status != "no_fixed_limit":
        return _reject(RC_ROUND_BUDGET_UNKNOWN, handoff_seq=seq)
    model_policy = payload.get("model_policy") if isinstance(payload.get("model_policy"), dict) else {}
    if str(model_policy.get("status") or "") != "known":
        # 接续不得静默换模型：原模型策略未知即不派发（否则 D 侧 attach 拒绝）。
        return _reject(RC_MODEL_POLICY_UNKNOWN, handoff_seq=seq)
    unfinished = payload.get("unfinished") if isinstance(payload.get("unfinished"), dict) else {}
    if int(unfinished.get("pending_tool_declarations") or 0) > 0:
        return _reject(RC_PENDING_TOOL_DECLARATIONS, handoff_seq=seq)
    task_budget = payload.get("task_budget") if isinstance(payload.get("task_budget"), dict) else {}
    task_status = str(task_budget.get("status") or "")
    if task_status == UNKNOWN or not task_status:
        return _reject(RC_TASK_BUDGET_UNKNOWN, handoff_seq=seq)
    if task_status == "known" and (
        str(task_budget.get("phase") or "").lower() in _REVOKED_BUDGET_PHASES
        or str(task_budget.get("stop_reason") or "")
    ):
        return _reject(RC_TASK_BUDGET_REVOKED, handoff_seq=seq)
    for row in scan.get("continuations") or []:
        if int(row["payload"].get("handoff_seq") or 0) == seq:
            return _reject(RC_ALREADY_CONTINUED, handoff_seq=seq)
    if not any(int(row["seq"]) > seq for row in scan.get("run_ends") or []):
        # 原 run 尚未落终态：正常等待，不是失败（有界重查）。
        return _reject(RC_RUN_NOT_ENDED, handoff_seq=seq)
    if any(int(row["seq"]) > seq for row in scan.get("human_ingress") or []):
        # 让出之后已有新的人类输入：普通新消息不得消费旧 handoff，也不自动接续。
        return _reject(RC_SUPERSEDED_BY_INGRESS, handoff_seq=seq)
    if _is_unverified_handle_stall(handoffs, scan.get("human_ingress") or []):
        # 同一未验证句柄集连续让出（两次让出之间无人类输入）：停止无限自动接续，转终态 HOLD（需人工处置）。
        return _reject(RC_UNVERIFIED_HANDLE_STALL, handoff_seq=seq)
    return {
        "admit": True,
        "reason_code": "",
        "detail": "",
        "handoff_seq": seq,
        "payload": payload,
        "payload_sha256": _payload_sha256(payload),
        "idempotency_key": idempotency_key,
        "origin_run_generation": origin_generation,
        "ingress_channel": ingress_channel,
        "reason_codes": list(payload.get("reason_codes") or []),
        "autonomy": dict(autonomy),
        "rounds_completed": _int_or_unknown(payload.get("rounds_completed")),
        "remaining_budget": remaining,
        "round_budget": dict(round_budget),
        "task_budget": dict(task_budget),
        "obligations": dict(obligations),
        "tool_settlement": dict(settlement),
        "goal_id": str(payload.get("goal_id") or UNKNOWN),
        "task_id": str(payload.get("task_id") or UNKNOWN),
        "model_policy": dict(model_policy),
    }


def _continuation_facts(verdict: dict[str, Any], *, now: float) -> dict[str, Any]:
    payload = verdict["payload"]
    return {
        "handoff_id": f"ycont_{uuid.uuid4().hex[:12]}",
        "kind": YIELD_EVENT_TYPE,
        "session_id": str(payload.get("session_id") or ""),
        "handoff_seq": int(verdict["handoff_seq"]),
        "idempotency_key": str(verdict["idempotency_key"]),
        "origin_run_generation": str(verdict["origin_run_generation"]),
        "ingress_channel": str(verdict["ingress_channel"]),
        "payload_sha256": str(verdict["payload_sha256"]),
        "reason_codes": list(verdict.get("reason_codes") or []),
        "rounds_completed": verdict.get("rounds_completed", UNKNOWN),
        "remaining_budget": verdict.get("remaining_budget", UNKNOWN),
        "round_budget": dict(verdict.get("round_budget") or {}),
        "task_budget": dict(verdict.get("task_budget") or {}),
        "obligations": dict(verdict.get("obligations") or {}),
        "tool_settlement": dict(verdict.get("tool_settlement") or {}),
        "goal_id": str(verdict.get("goal_id") or UNKNOWN),
        "task_id": str(verdict.get("task_id") or UNKNOWN),
        "model_policy": dict(verdict.get("model_policy") or {}),
        # V12-B6：三类恢复的权威事实块原样入账（只读展示/判据复核用；不存消息正文）。
        "unfinished": dict(payload.get("unfinished") or {}),
        "overload": dict(payload.get("overload") or {}),
        "truncation": dict(payload.get("truncation") or {}),
        "autonomy": dict(verdict.get("autonomy") or {}),
        "progress_evidence": dict(payload.get("progress_evidence") or {}),
        "ingress": dict(payload.get("ingress") or {}),
        "handoff_created_at": payload.get("created_at", UNKNOWN),
        "recorded_at": float(now),
        "next_at": float(now),
        "wait_s": 0.0,
    }


def record_yield_continuation(
    hq: Any,
    *,
    session_id: str,
    event_store: Any,
    model: Any = None,
    reasoning_effort: Any = None,
    reasoning_mode: str = "auto",
    workspace_scope: str = "",
    workspace_epoch: int | None = None,
    now: float | None = None,
    authorization_probe: Any = None,
    mandate_probe: Any = None,
) -> dict[str, Any]:
    """按权威让出事实建立唯一接续项（非活跃）；任一不确定一律零副作用拒绝。"""

    ts = float(now) if now is not None else time.time()
    verdict = yield_fact_verdict(
        event_store,
        session_id,
        now=ts,
        authorization_probe=authorization_probe,
        mandate_probe=mandate_probe,
    )
    if not verdict["admit"]:
        return {
            "recorded": False,
            "reason_code": str(verdict["reason_code"] or RC_FACTS_UNAVAILABLE),
            "detail": str(verdict.get("detail") or ""),
            "handoff_seq": verdict.get("handoff_seq"),
            "waiting_id": verdict.get("waiting_id"),
            "waiting_rev": verdict.get("waiting_rev"),
        }
    facts = _continuation_facts(verdict, now=ts)
    reason_set = {str(c) for c in (verdict.get("reason_codes") or [])}
    message = (
        AUTONOMY_CONTINUATION_MESSAGE
        if REASON_GOAL_UNFINISHED in reason_set
        else CONTINUATION_MESSAGE
    )
    if REASON_GOAL_UNFINISHED in reason_set:
        pending = [
            str(x)
            for x in ((verdict.get("obligations") or {}).get("ids") or [])
            if str(x)
        ]
        if pending:
            message += (
                "上一轮移交的未结算子任务: " + ", ".join(pending[:10])
                + "；先用 subagent_result 收集其结果再继续，不得重放已结算工具。"
            )
    return hq.record_continuation(
        session_id=session_id,
        facts=facts,
        message=message,
        model=model,
        reasoning_effort=reasoning_effort,
        reasoning_mode=str(reasoning_mode or "auto"),
        workspace_scope=str(workspace_scope or ""),
        workspace_epoch=workspace_epoch,
        now=ts,
    )


def promote_due_continuations(
    hq: Any,
    *,
    event_store: Any,
    now: float | None = None,
    recheck_s: float = 300.0,
    authorization_probe: Any = None,
    mandate_probe: Any = None,
) -> list[dict[str, Any]]:
    """bounded tick 内的到期提升：只读判据 → 账本 CAS；终态 HOLD 不再自动重查。"""

    ts = float(now) if now is not None else time.time()
    results: list[dict[str, Any]] = []
    for item in hq.pending_continuations():
        if item.get("handoff_hold_final"):
            continue  # 终态 HOLD：不再自动重查（需人工处置）
        recheck_at = float(item.get("recheck_at") or 0)
        if recheck_at and ts < recheck_at:
            continue  # 有界重查窗口未到：正常等待，不是失败
        facts = item.get("handoff") if isinstance(item.get("handoff"), dict) else {}
        queue_id = str(item.get("queue_id") or "")
        session_id = str(item.get("session_id") or "")
        if not queue_id or not session_id or not facts.get("handoff_id"):
            results.append(
                {
                    "queue_id": queue_id,
                    "session_id": session_id,
                    "decision": "hold",
                    "reason_code": RC_SCHEMA,
                    "applied": False,
                }
            )
            continue
        verdict = yield_fact_verdict(
            event_store,
            session_id,
            expected_handoff_seq=int(facts.get("handoff_seq") or 0),
            now=ts,
            authorization_probe=authorization_probe,
            mandate_probe=mandate_probe,
        )
        if verdict["admit"]:
            decision = "admit"
            reason_code = ""
            recheck_at = None
        else:
            decision = "hold"
            reason_code = str(verdict["reason_code"] or RC_FACTS_UNAVAILABLE)
            recheck_at = None if reason_code in FINAL_HOLD_REASONS else ts + float(recheck_s)
        receipt = hq.settle_continuation(
            queue_id,
            expected_facts_sha256=handoff_facts_sha256(facts),
            decision=decision,
            reason_code=reason_code,
            now=ts,
            recheck_at=recheck_at,
        )
        results.append(
            {
                "queue_id": queue_id,
                "session_id": session_id,
                "decision": decision,
                "reason_code": reason_code,
                "applied": bool(receipt.get("applied")),
                "receipt": receipt,
            }
        )
    return results


def _default_issuer() -> Any:
    """D 侧签发入口（服务端队列/受管入口专用）；不可用即 None（调用方 fail-closed）。"""

    try:
        from llm_loop.core.loop.engine_services.run_yield_handoff import (
            issue_continuation_claim,
        )

        return issue_continuation_claim
    except Exception:  # noqa: BLE001 — 签发入口不可用即不得签发
        return None


def _default_revoker() -> Any:
    try:
        from llm_loop.core.loop.engine_services.run_yield_handoff import (
            revoke_continuation_claim,
        )

        return revoke_continuation_claim
    except Exception:  # noqa: BLE001 — 撤销入口不可用如实返回 None
        return None


ISSUER_ID = "human_turn_queue"

# 单次收口最多撤销的活凭据数（同一 operation 的历史遗留上限）；超出即 unresolved。
_MAX_RECLAIM_REVOCATIONS = 4


def _reclaim_undispatched_claims(
    item: dict[str, Any],
    *,
    engine: Any,
    event_store: Any,
    session_id: str,
    queue_id: str,
    verdict: dict[str, Any],
    now: float,
    revoke_fn: Any = None,
) -> dict[str, Any]:
    """签发调用之后、run 不会启动时的凭据收口（V12-C30）。

    **不采信签发回执**（可能抛异常 / 非 dict / 非 issued / 错绑）：只按本会话 durable 签发
    事实精确识别本次操作的凭据——session + operation_id（本队列项）+ handoff_seq +
    idempotency key + issuer + origin generation + ingress channel 全部相等，且签发事实
    schema/fact_source 为 D 侧权威值；已撤销 / 已消费 / 账本已锚定的凭据一律不动
    （不误撤他人凭证、不重放、不启动 run、不新建账本）。

    事实不可读或撤销失败 ⇒ ``status="unresolved"``：调用方必须可见 fail-closed，不得声称
    撤销成功，也不得静默遗留未锚定活凭据（claim_ids 即恢复证据）。
    """

    out: dict[str, Any] = {
        "status": "unresolved",
        "reason": "",
        "claim_ids": [],
        "revoked": [],
        "unresolved": [],
    }
    try:
        from llm_loop.core.loop.engine_services import yield_continuation_claim as claim_mod
        from llm_loop.core.loop.engine_services.run_yield_handoff import scan_yield_handoffs
    except Exception as exc:  # noqa: BLE001 — 权威事实入口不可用即不可判定
        out["reason"] = f"facts_entry_unavailable:{type(exc).__name__}"
        return out
    try:
        scan = scan_yield_handoffs(event_store, session_id)
    except Exception as exc:  # noqa: BLE001 — 读不到即不可判定
        out["reason"] = f"facts_scan_failed:{type(exc).__name__}"
        return out
    if str(scan.get("status") or "") != "known":
        out["reason"] = f"facts_unreadable:{str(scan.get('reason') or '')}"
        return out

    def _ids(rows: Any) -> set[str]:
        found: set[str] = set()
        for row in rows or []:
            payload = row.get("payload") if isinstance(row, dict) else None
            if isinstance(payload, dict):
                cid = str(payload.get("claim_id") or "")
                if cid:
                    found.add(cid)
        return found

    revoked_ids = _ids(scan.get("revocations"))
    consumed_ids = _ids(scan.get("continuations"))
    anchored = str(item.get("handoff_claim_id") or "")
    raw_expected_seq = verdict.get("handoff_seq")
    if raw_expected_seq is None:
        out["reason"] = "verdict_handoff_seq_unreadable"
        return out
    try:
        expected_seq = int(raw_expected_seq)
    except (TypeError, ValueError):
        out["reason"] = "verdict_handoff_seq_unreadable"
        return out

    live: list[str] = []
    for row in scan.get("claims") or []:
        payload = row.get("payload") if isinstance(row, dict) else None
        if not isinstance(payload, dict):
            continue
        if str(payload.get("schema") or "") != claim_mod.ISSUED_SCHEMA:
            continue
        if str(payload.get("fact_source") or "") != claim_mod.FACT_SOURCE:
            continue
        if str(payload.get("session_id") or "") != session_id:
            continue
        if str(payload.get("operation_id") or "") != queue_id:
            continue
        if str(payload.get("issuer") or "") != ISSUER_ID:
            continue
        if str(payload.get("handoff_idempotency_key") or "") != str(
            verdict.get("idempotency_key") or ""
        ):
            continue
        if str(payload.get("origin_run_generation") or "") != str(
            verdict.get("origin_run_generation") or ""
        ):
            continue
        if str(payload.get("ingress_channel") or "") != str(verdict.get("ingress_channel") or ""):
            continue
        raw_payload_seq = payload.get("handoff_seq")
        if raw_payload_seq is None:
            continue
        try:
            if int(raw_payload_seq) != expected_seq:
                continue
        except (TypeError, ValueError):
            continue
        cid = str(payload.get("claim_id") or "")
        if not cid or cid in revoked_ids or cid in consumed_ids or cid == anchored:
            continue
        if cid not in live:
            live.append(cid)

    out["claim_ids"] = list(live)
    if not live:
        out["status"] = "not_issued"
        out["reason"] = "no_live_claim_for_this_operation"
        return out

    for cid in live[:_MAX_RECLAIM_REVOCATIONS]:
        receipt = revoke_continuation_claim_for_item(
            item,
            engine=engine,
            claim_id=cid,
            reason=RC_CLAIM_REVOKED_UNDISPATCHED,
            now=now,
            revoke_fn=revoke_fn,
        )
        if bool(receipt.get("revoked")):
            out["revoked"].append(cid)
        else:
            out["unresolved"].append(cid)
            if not out["reason"]:
                out["reason"] = f"revoke_failed:{str(receipt.get('reason') or '')}"
    overflow = live[_MAX_RECLAIM_REVOCATIONS:]
    if overflow:
        out["unresolved"].extend(overflow)
        out["reason"] = out["reason"] or "reclaim_bound_exceeded"
    out["status"] = "revoked" if not out["unresolved"] else "unresolved"
    return out


def continuation_claim_for_item(
    item: dict[str, Any],
    *,
    engine: Any,
    event_store: Any = None,
    issue_fn: Any = None,
    cancel_probe: Any = None,
    live_budget_probe: Any = None,
    expected_ingress_channel: str = "",
    now: float | None = None,
    authorization_probe: Any = None,
    mandate_probe: Any = None,
    revoke_fn: Any = None,
) -> dict[str, Any]:
    """派发瞬间签发接续凭据：重跑权威判据 + 经 D 侧 durable 签发事实签发。

    ``ok=False`` 时调用方**不得**启动 run（不签发、不重放、不接管）。签发权威在 D 侧
    ``issue_continuation_claim``（绑定字段全部取自 durable handoff 事实；签发事实未落盘
    即不签发）。``operation_id`` 必须是本队列项 id——引擎按
    ``user_metadata["human_turn_queue_id"]`` 复核 operation 一致性。
    """

    ts = float(now) if now is not None else time.time()
    if str(item.get("origin") or "") != YIELD_CONTINUATION_ORIGIN:
        return {"ok": False, "reason_code": RC_CLAIM_ORIGIN}
    if (
        str(item.get("status") or "") != "claimed"
        or str(item.get("claimed_by") or "") != "server-fallback"
    ):
        return {"ok": False, "reason_code": RC_CLAIM_ITEM_NOT_CLAIMED}
    raw_handoff = item.get("handoff")
    facts: dict[str, Any] = raw_handoff if isinstance(raw_handoff, dict) else {}
    session_id = str(item.get("session_id") or "")
    queue_id = str(item.get("queue_id") or "")
    if not session_id or not queue_id or not facts.get("handoff_id"):
        return {"ok": False, "reason_code": RC_SCHEMA}
    store = event_store if event_store is not None else getattr(engine, "_event_store", None)
    verdict = yield_fact_verdict(
        store,
        session_id,
        expected_handoff_seq=int(facts.get("handoff_seq") or 0),
        now=ts,
        authorization_probe=authorization_probe,
        mandate_probe=mandate_probe,
    )
    if not verdict["admit"]:
        return {"ok": False, "reason_code": str(verdict["reason_code"] or RC_FACTS_UNAVAILABLE)}
    if str(verdict["payload_sha256"]) != str(facts.get("payload_sha256") or ""):
        return {"ok": False, "reason_code": RC_CLAIM_FACTS_CHANGED}
    if expected_ingress_channel and str(verdict["ingress_channel"]) != str(expected_ingress_channel):
        # 接续不得换通道：派发通道与原通道不一致即不签发（否则 D 拒绝接续）。
        return {"ok": False, "reason_code": RC_CLAIM_INGRESS_MISMATCH}
    if cancel_probe is None:
        return {"ok": False, "reason_code": RC_CANCEL_FACTS_UNAVAILABLE}
    try:
        cancel = str(cancel_probe() or "")
    except Exception:  # noqa: BLE001 — 取消事实不可读即不得自动接续
        cancel = UNKNOWN
    if cancel:
        return {
            "ok": False,
            "reason_code": RC_RUN_CANCELLED if cancel != UNKNOWN else RC_CANCEL_FACTS_UNAVAILABLE,
        }
    live_budget: Any = None
    if live_budget_probe is not None:
        try:
            live_budget = live_budget_probe()
        except Exception:  # noqa: BLE001 — 预算事实不可读即不得接续
            live_budget = None
        if not isinstance(live_budget, dict) or str(live_budget.get("status") or "") == UNKNOWN:
            return {"ok": False, "reason_code": RC_LIVE_BUDGET_UNKNOWN}
        if str(live_budget.get("status") or "") == "known" and (
            str(live_budget.get("phase") or "").lower() in _REVOKED_BUDGET_PHASES
            or str(live_budget.get("stop_reason") or "")
        ):
            return {"ok": False, "reason_code": RC_TASK_BUDGET_REVOKED}
    issuer = issue_fn if issue_fn is not None else _default_issuer()
    if issuer is None:
        return {"ok": False, "reason_code": RC_ISSUER_UNAVAILABLE}

    def _refuse_undispatched(reason_code: str, detail: str) -> dict[str, Any]:
        """签发入口已被调用 ⇒ 回执不可信；按 durable 事实收口本次操作的活凭据。"""

        cleanup = _reclaim_undispatched_claims(
            item,
            engine=engine,
            event_store=store,
            session_id=session_id,
            queue_id=queue_id,
            verdict=verdict,
            now=ts,
            revoke_fn=revoke_fn,
        )
        row: dict[str, Any] = {
            "ok": False,
            "reason_code": reason_code,
            "detail": detail,
            "claim_cleanup": cleanup,
        }
        if cleanup["status"] == "unresolved":
            logger.error(
                "continuation claim reclaim unresolved (fail-closed): sid=%s qid=%s reason=%s "
                "claim_ids=%s revoked=%s unresolved=%s",
                session_id[:8],
                queue_id,
                cleanup.get("reason"),
                cleanup.get("claim_ids"),
                cleanup.get("revoked"),
                cleanup.get("unresolved"),
            )
            row["unresolved_claim_ids"] = list(
                cleanup.get("unresolved") or cleanup.get("claim_ids") or []
            )
        elif cleanup["status"] == "revoked":
            logger.warning(
                "continuation claim revoked as undispatched: sid=%s qid=%s claim_ids=%s detail=%s",
                session_id[:8],
                queue_id,
                cleanup.get("revoked"),
                detail,
            )
        return row

    try:
        receipt = issuer(
            engine,
            session_id=session_id,
            handoff_seq=int(verdict["handoff_seq"]),
            issuer=ISSUER_ID,
            operation_id=queue_id,
            now=ts,
        )
    except Exception as exc:  # noqa: BLE001 — 签发异常：回执不可信，按 durable 事实收口
        return _refuse_undispatched(RC_ISSUANCE_REFUSED, type(exc).__name__)
    if not isinstance(receipt, dict) or not receipt.get("issued") or not isinstance(
        receipt.get("claim"), dict
    ):
        detail = (
            str(receipt.get("reason") or "")
            if isinstance(receipt, dict)
            else f"receipt_type:{type(receipt).__name__}"
        )
        return _refuse_undispatched(RC_ISSUANCE_REFUSED, detail)
    claim = receipt["claim"]
    if str(claim.get("operation_id") or "") != queue_id or str(claim.get("session_id") or "") != session_id:
        # 签发结果与本队列项/会话不一致：宁可拒绝也不派发。
        return _refuse_undispatched(RC_ISSUANCE_REFUSED, "claim_binding_mismatch")
    return {"ok": True, "reason_code": "", "claim": claim, "verdict": verdict}


def revoke_continuation_claim_for_item(
    item: dict[str, Any],
    *,
    engine: Any,
    claim_id: str,
    reason: str = UNKNOWN,
    now: float | None = None,
    revoke_fn: Any = None,
) -> dict[str, Any]:
    """撤销已签发但未消费的凭据（持久化、跨重启有效；重复撤销幂等）。"""

    ts = float(now) if now is not None else time.time()
    revoker = revoke_fn if revoke_fn is not None else _default_revoker()
    if revoker is None:
        return {"revoked": False, "reason": "revoker_unavailable"}
    session_id = str(item.get("session_id") or "")
    if not session_id or not str(claim_id or ""):
        return {"revoked": False, "reason": "binding_missing"}
    try:
        return dict(
            revoker(
                engine,
                session_id=session_id,
                claim_id=str(claim_id),
                reason=str(reason or UNKNOWN),
                now=ts,
            )
        )
    except Exception as exc:  # noqa: BLE001 — 撤销失败如实返回
        return {"revoked": False, "reason": f"revoke_failed:{type(exc).__name__}"}


def _claim_consumed(event_store: Any, session_id: str, claim_id: str) -> tuple[Any, str]:
    """只读：凭据是否已被 D 侧 attach 消费（``run.yield_continuation.claim_id``）。

    返回 ``(True|False|None, reason)``；``None`` = 事实不可读（调用方 fail-closed）。
    """

    scan = scan_yield_facts(event_store, session_id)
    if scan.get("status") != "known":
        return None, str(scan.get("reason") or "")
    for row in scan.get("continuations") or []:
        if str(row["payload"].get("claim_id") or "") == str(claim_id or ""):
            return True, ""
    return False, ""


def reconcile_continuation_claims(
    hq: Any,
    *,
    engine: Any,
    event_store: Any = None,
    now: float | None = None,
    revoke_fn: Any = None,
) -> list[dict[str, Any]]:
    """有界收口：已签发但未被消费的凭据一律撤销（幂等、跨重启）。

    只处理账本里已锚定 ``handoff_claim_id`` 且尚未撤销/核销的接续项；``claimed`` 状态
    （run 可能仍在飞行）不动，等终态回写后的下一 tick。事实不可读时按未消费处理并撤销
    （fail-closed：宁可撤销一条可能已消费的凭据，也不留无法追踪的活凭据）。
    """

    ts = float(now) if now is not None else time.time()
    store = event_store if event_store is not None else getattr(engine, "_event_store", None)
    out: list[dict[str, Any]] = []
    for item in hq.continuation_items():
        claim_id = str(item.get("handoff_claim_id") or "")
        queue_id = str(item.get("queue_id") or "")
        if not claim_id or not queue_id:
            continue
        if item.get("handoff_claim_revoked_at") or item.get("handoff_claim_consumed_at"):
            continue
        if str(item.get("status") or "") == "claimed":
            continue  # run 可能在飞行：不动（终态回写后下一 tick 收口）
        consumed, reason = _claim_consumed(store, str(item.get("session_id") or ""), claim_id)
        if consumed is True:
            receipt = hq.settle_continuation_claim(
                queue_id, claim_id=claim_id, state="consumed", now=ts
            )
            out.append(
                {
                    "queue_id": queue_id,
                    "claim_id": claim_id,
                    "state": "consumed",
                    "applied": bool(receipt.get("applied")),
                }
            )
            continue
        revoked = revoke_continuation_claim_for_item(
            item,
            engine=engine,
            claim_id=claim_id,
            reason=RC_CLAIM_REVOKED_UNCONSUMED if consumed is False else f"facts_unreadable:{reason}",
            now=ts,
            revoke_fn=revoke_fn,
        )
        applied = False
        if revoked.get("revoked"):
            applied = bool(
                hq.settle_continuation_claim(
                    queue_id, claim_id=claim_id, state="revoked", now=ts
                ).get("applied")
            )
        out.append(
            {
                "queue_id": queue_id,
                "claim_id": claim_id,
                "state": "revoked" if revoked.get("revoked") else "revoke_failed",
                "applied": applied,
                "detail": str(revoked.get("reason") or ""),
            }
        )
    return out


def bind_overload_observations(
    hq: Any,
    *,
    event_store: Any,
    now: float | None = None,
    recheck_s: float = 300.0,
) -> list[dict[str, Any]]:
    """过载旧账本条目观测化 + 与权威 ``run.yield_handoff`` 绑定（V12-B6 / D8 §4.2）。

    过载恢复的唯一可派发项是接续项；本函数把 ``overload_handoff`` 账本条目（pending /
    queued / claimed）全部标记为只读观测，**绝不**提升为 queued、**绝不**走普通
    ``runner.start``。绑定只认权威事实：交接事实 ``reason_codes`` 含
    ``overload_exhausted`` 且其 ``overload.fact_seq``（或 ``run_generation``）与本条
    事实一致。事实不可读 → 观测态 + 有界重绑（不派发、不重放）。
    """

    ts = float(now) if now is not None else time.time()
    out: list[dict[str, Any]] = []
    for item in hq.snapshot_items():
        if item.get("origin") != OVERLOAD_HANDOFF_ORIGIN:
            continue
        status = str(item.get("status") or "")
        if status not in (HANDOFF_PENDING_STATUS, "queued", "claimed"):
            continue
        if item.get("handoff_observation_only"):
            observed_at = float(item.get("handoff_observed_at") or 0)
            if item.get("handoff_bound_seq") is not None or (
                observed_at and ts - observed_at < float(recheck_s)
            ):
                continue  # 已绑定或仍在有界重绑窗口内：不重复读事件流
        facts = item.get("handoff") if isinstance(item.get("handoff"), dict) else {}
        session_id = str(item.get("session_id") or "")
        queue_id = str(item.get("queue_id") or "")
        if not session_id or not queue_id or not facts.get("handoff_id"):
            continue
        fact_seq = facts.get("fact_seq")
        run_generation = str(facts.get("run_generation") or "")
        scan = scan_yield_facts(event_store, session_id)
        bound: dict[str, Any] | None = None
        if scan.get("status") == "known":
            for row in scan.get("handoffs") or []:
                payload = row["payload"]
                if REASON_OVERLOAD_EXHAUSTED not in [
                    str(code) for code in (payload.get("reason_codes") or [])
                ]:
                    continue
                overload = payload.get("overload") if isinstance(payload.get("overload"), dict) else {}
                if fact_seq is not None and overload.get("fact_seq") == fact_seq:
                    bound = row
                    break
                if (
                    fact_seq is None
                    and run_generation
                    and str(overload.get("run_generation") or "") == run_generation
                ):
                    bound = row
                    break
        if bound is not None:
            reason_code = RC_OVERLOAD_OBS_BOUND
        elif scan.get("status") != "known":
            reason_code = RC_OVERLOAD_OBS_FACTS_UNAVAILABLE
        else:
            reason_code = RC_OVERLOAD_OBS_NO_HANDOFF
        bound_key = ""
        bound_seq: Any = None
        if bound is not None:
            bound_seq = int(bound["seq"])
            continuation = (
                bound["payload"].get("continuation")
                if isinstance(bound["payload"].get("continuation"), dict)
                else {}
            )
            bound_key = str(continuation.get("idempotency_key") or "")
        receipt = hq.mark_handoff_observation_only(
            queue_id,
            expected_facts_sha256=handoff_facts_sha256(facts),
            reason_code=reason_code,
            now=ts,
            bound_handoff_seq=bound_seq,
            bound_idempotency_key=bound_key,
        )
        out.append(
            {
                "queue_id": queue_id,
                "session_id": session_id,
                "reason_code": reason_code,
                "bound_handoff_seq": bound_seq,
                "applied": bool(receipt.get("applied")),
                "detail": str(receipt.get("reason_code") or ""),
            }
        )
    return out


# ── Owner 2026-12-12 14:15（队列接口实测 8s）：continuation_view 一次扫描 + 结果缓存 ──
# 根因（实测+代码核）：GET /api/v1/chat/queue → continuation_view 对每条接续项各做一次
# scan_yield_facts 全量事件流 fresh 读（本会话 43 段 ×10MB ≈ 830MB / 156,972 行），
# 单请求 7-9s，WebUI 3s 轮询放大为持续负载。修复两层：
# ① 循环外一次扫描，attached/run_end 事实建映射 O(1) 查（N 次全扫 → 1 次）；
# ② 按（事件流各段 size/mtime_ns 指纹, 队列接续项摘要）缓存整个投影——事件流
#    append-only，stat 全段是 O(段数) 微秒级；指纹未变且 2s TTL 内直接复用（毫秒级），
#    事件追加 → 指纹变化 → 一次重建（不漏新事实）。指纹探测失败 → 不缓存走原路径
#    （fail-open，正确性优先）。session_id=None（全量投影）不参与合并/缓存（保留逐条
#    路径，行为等价——逐条路径按各自 session 的事件流扫描，无法合并为单会话扫描）。
_CONTINUATION_VIEW_CACHE: dict[str, tuple[tuple, float, list[dict[str, Any]]]] = {}
_CONTINUATION_VIEW_CACHE_TTL_S = 2.0
# R9 patch ad05a27990d7 P2-2：缓存条目上限（每条目是单会话全量投影行；长跑 web 进程
# 跨会话累积需有界——写缓存时惰性逐出过期条目，超限按最旧逐出）。
_CONTINUATION_VIEW_CACHE_MAX_ENTRIES = 64
_CONTINUATION_VIEW_CACHE_LOCK = threading.Lock()


def _continuation_view_fingerprint(
    event_store: Any, hq: Any, *, session_exists: bool | None = None,
    session_id: str | None = None,
) -> tuple | None:
    """事件流 + 队列接续项的联合变更指纹；任一探测失败即 None（调用方不缓存）。

    Owner 验收反馈（12-13 12:1x 实测 2.1-2.4s 非毫秒）：目录级指纹让**并行会话互相
    打爆缓存**——本机多服务/多 run 并发写各自事件段，任一段追加 → 全目录 mtime 变
    → 所有会话的缓存逐请求失效 → 每请求全量重建。会话级化后只 stat 本会话的段文件
    （单文件 ``{dir}/{sid}.jsonl`` 或多段 ``{dir}/{sid}/*.jsonl``，与
    ``EventLogStore._all_segment_paths`` 同构）：别的会话再活跃也不影响本会话命中。

    R9 patch cf8c73a674e2 P2-3（保留）：
    - ``event_store._dir`` 是 EventLogStore 的既有私有实现细节（本仓库唯一实现），
      属已文档化耦合——若未来实现改名，本函数返回 None → 不缓存走原路径（fail-open，
      只损失优化不损失正确性）。
    - ``count == 0``（本会话无任何 .jsonl 段）时返回 None 不缓存：段命名假设一旦失效，
      退化指纹会让缓存永不失效；不缓存时重建走原路径，空扫描毫秒级，无性能代价。
    - ``session_exists`` 并入指纹：session_exists_probe 的结果会写进 jump_targets，
      该探测不在事件流/队列账本里，不并入则翻转不反映。
    """
    try:
        directory = getattr(event_store, "_dir", None)
        if directory is None:
            # 事件流目录不可探测 → 无法察觉事件追加 → 必须不缓存（正确性优先）。
            return None
        total_size = 0
        last_mtime_ns = 0
        count = 0
        if session_id:
            # 会话级：段目录形态优先。store 语义可核实引用（src/llm_loop/event_log/
            # store.py）：_is_multi_segment 定义于 :162（目录存在即多段，此时单文件
            # {sid}.jsonl 被忽略）；_all_segment_paths 定义于 :187；read_matching
            # （:1065）经 _read_matching 按 _is_multi_segment 选路径——指纹与该读取
            # 面同构（否则漏感知追加）。集成证据见
            # tests/unit/test_continuation_view_fingerprint_store.py（真实
            # EventStore 逐形态验证：单文件/段目录/迁移/并存）。
            seg_dir = os.path.join(str(directory), session_id)
            try:
                with os.scandir(seg_dir) as entries:
                    for entry in entries:
                        if not entry.name.endswith(".jsonl"):
                            continue
                        stat = entry.stat(follow_symlinks=False)
                        total_size += stat.st_size
                        if stat.st_mtime_ns > last_mtime_ns:
                            last_mtime_ns = stat.st_mtime_ns
                        count += 1
            except FileNotFoundError:
                single = os.path.join(str(directory), f"{session_id}.jsonl")
                try:
                    stat = os.stat(single, follow_symlinks=False)
                    count, total_size, last_mtime_ns = 1, stat.st_size, stat.st_mtime_ns
                except FileNotFoundError:
                    return None
        else:
            with os.scandir(str(directory)) as entries:
                for entry in entries:
                    if not entry.name.endswith(".jsonl"):
                        continue
                    stat = entry.stat(follow_symlinks=False)
                    total_size += stat.st_size
                    if stat.st_mtime_ns > last_mtime_ns:
                        last_mtime_ns = stat.st_mtime_ns
                    count += 1
        if count == 0:
            return None
        events_fp = (count, total_size, last_mtime_ns)
        continuation_items = hq.continuation_items()
        hq_fp = hashlib.sha256(
            json.dumps(continuation_items, ensure_ascii=False, sort_keys=True).encode()
        ).hexdigest()
        return (events_fp, hq_fp, session_exists)
    except Exception:  # noqa: BLE001 — 指纹不可得即不缓存（正确性优先）
        return None


def continuation_view(
    hq: Any,
    *,
    session_id: str | None = None,
    now: float | None = None,
    event_store: Any = None,
    session_exists_probe: Any = None,
) -> list[dict[str, Any]]:
    """D2 展示用只读投影：让出/截断/过载接续项的真实等待、恢复条件与实际结果。

    V12-B6（D2 help 67683739ff30 最小契约）：补模型事实（``model_policy`` 原样 +
    ``model_policy_status``）、实际模型、原任务、回执、预算有效值/来源/迁移/UNKNOWN、
    恢复终态与**真实**跳转目标（goal/session 端点存在性如实标注，不放假链接）。
    """

    from llm_loop.web.human_turn_queue import HumanTurnQueue

    ts = float(now) if now is not None else time.time()
    # ① 结果缓存（指纹未变且 TTL 内毫秒级复用；探测失败不缓存走原路径）。
    cache_key = str(session_id) if session_id else ""
    # R9 patch cf8c73a674e2 P2-3：session_exists_probe 的结果写进 jump_targets，
    # 并入指纹让存在性翻转即时反映（探测失败=None，指纹仍由其余两维覆盖）。
    _session_exists: bool | None = None
    if cache_key and callable(session_exists_probe):
        try:
            _session_exists = bool(session_exists_probe(session_id))
        except Exception:  # noqa: BLE001 — 探测失败不缓存该维（None 不改变指纹正确性）
            _session_exists = None
    fingerprint = (
        _continuation_view_fingerprint(
            event_store, hq, session_exists=_session_exists, session_id=session_id,
        )
        if cache_key
        else None
    )
    if fingerprint is not None:
        with _CONTINUATION_VIEW_CACHE_LOCK:
            cached = _CONTINUATION_VIEW_CACHE.get(cache_key)
        if cached is not None and cached[0] == fingerprint:
            # Owner 21:07 验收反馈（两次 200 仍 2.5-4.6s）：命中条件不再受 2s TTL 限制。
            # 正确性锚=联合指纹（事件段 size+mtime_ns 覆盖追加；hq 摘要覆盖账本变化），
            # 指纹相等即事实未变，年龄无关；TTL 只用于惰性逐出（见写缓存处），不再把
            # 轮询间隔>2s 的请求打回全量重建（39MB 流解析 2-4s）。
            # R9 patch cf8c73a674e2 P2-1：命中返回深拷贝——缓存内结构不得被调用方
            # mutation 污染（否则同指纹后续命中读到被改脏的行）。
            # R9 patch cf8c73a674e2 P2-2：命中时按当前时刻重算 wait_remaining_s——
            # 该字段是构建时的时间派生值，TTL-free 命中若不重算会对每次命中陈旧。
            rows = copy.deepcopy(cached[2])
            for row in rows:
                if isinstance(row, dict) and row.get("next_recovery_at") is not None:
                    row["wait_remaining_s"] = max(
                        0.0, float(row["next_recovery_at"]) - ts
                    )
            return rows
    # ② 一次扫描：attached/run_end 事实建映射，循环内 O(1) 查（替代每条一次全量扫）。
    #    仅 session_id 显式给定时合并（逐条路径按各自 session 扫描，无法合并）。
    merged_scan = session_id is not None
    scan: dict[str, Any] = {"status": "unknown", "reason": ""}
    attached_by_seq: dict[str, dict[str, Any]] = {}
    run_end_by_gen: dict[str, str] = {}
    scan_known = False
    if merged_scan:
        scan = scan_yield_facts(event_store, session_id)
        scan_known = scan.get("status") == "known"
        if scan_known:
            for row in scan.get("continuations") or []:
                key = str(row["payload"].get("handoff_seq") or "")
                if key and key not in attached_by_seq:
                    payload = dict(row["payload"])
                    payload["continuation_seq"] = int(row["seq"])
                    attached_by_seq[key] = {"status": "known", "reason": "", "payload": payload}
            for row in reversed(scan.get("run_ends") or []):
                gen = str(row["payload"].get("run_generation") or "")
                model = str(row["payload"].get("model_used") or "")
                if gen and model and gen not in run_end_by_gen:
                    run_end_by_gen[gen] = model
    out: list[dict[str, Any]] = []
    for item in hq.continuation_items():
        if session_id is not None and str(item.get("session_id") or "") != str(session_id):
            continue
        facts = item.get("handoff") if isinstance(item.get("handoff"), dict) else {}
        state = str(item.get("status") or "")
        hold_reason = str(item.get("hold_reason") or "")
        next_at = float(facts.get("next_at") or 0)
        recheck_at = float(item.get("recheck_at") or 0)
        wake_at = recheck_at or next_at
        if state == "absorbed":
            # V13-D2：absorbed 是终态（已由新 run 承接结清），不再等待任何恢复时间。
            reason_code = RC_ABSORBED
            wake_at = 0.0
        elif hold_reason:
            reason_code = hold_reason
        elif state == HANDOFF_PENDING_STATUS:
            reason_code = RC_WAITING
        else:
            reason_code = HumanTurnQueue._safe_run_reason(item) or state
        # V12-C74（独审 pair14 P1 修复）：终态 HOLD（reason_code ∈ FINAL_HOLD_REASONS）
        # 不再自动重查、需人工处置——投影不得渲染过期的 next_recovery_at（=登记时刻
        # next_at，前端会显示"下次恢复：<过去时间>（约 0s 后）"）。与
        # overload_handoff_view 的 observation_only 分支（wake_at=0.0）同口径：
        # 终态 HOLD 行 wake_at=0.0（无自动恢复时间）。
        if reason_code in FINAL_HOLD_REASONS or hold_reason in FINAL_HOLD_REASONS:
            wake_at = 0.0
        raw_settlement = facts.get("tool_settlement")
        settlement: dict[str, Any] = raw_settlement if isinstance(raw_settlement, dict) else {}
        row_session_id = str(item.get("session_id") or "")
        row_queue_id = str(item.get("queue_id") or "")
        row_handoff_seq = facts.get("handoff_seq", UNKNOWN)
        raw_model_policy = facts.get("model_policy")
        model_policy: dict[str, Any] = (
            raw_model_policy if isinstance(raw_model_policy, dict) else {}
        )
        raw_unfinished = facts.get("unfinished")
        unfinished: dict[str, Any] = raw_unfinished if isinstance(raw_unfinished, dict) else {}
        raw_overload = facts.get("overload")
        overload_block: dict[str, Any] = raw_overload if isinstance(raw_overload, dict) else {}
        raw_truncation = facts.get("truncation")
        truncation_block: dict[str, Any] = (
            raw_truncation if isinstance(raw_truncation, dict) else {}
        )
        raw_round_budget = facts.get("round_budget")
        round_budget: dict[str, Any] = (
            raw_round_budget if isinstance(raw_round_budget, dict) else {}
        )
        raw_task_budget = facts.get("task_budget")
        task_budget: dict[str, Any] = (
            raw_task_budget if isinstance(raw_task_budget, dict) else {}
        )
        if not merged_scan:
            attached = _attached_continuation(event_store, row_session_id, row_handoff_seq)
        elif not scan_known:
            attached = {
                "status": "unknown",
                "reason": str(scan.get("reason") or ""),
                "payload": {},
            }
        else:
            attached = attached_by_seq.get(str(row_handoff_seq or "")) or {
                "status": "known",
                "reason": "not_attached",
                "payload": {},
            }
        raw_attached_payload = attached.get("payload")
        attached_payload: dict[str, Any] = (
            raw_attached_payload if isinstance(raw_attached_payload, dict) else {}
        )
        raw_attached_truncation = attached_payload.get("truncation")
        attached_truncation: dict[str, Any] = (
            raw_attached_truncation if isinstance(raw_attached_truncation, dict) else {}
        )
        # 实际模型：优先 D 侧 attach 事实（dispatch_model），其次该接续 run 的 run.end.model_used。
        actual_model = str(attached_payload.get("dispatch_model") or "")
        actual_model_source = "continuation_event" if actual_model else ""
        if not actual_model:
            new_gen = str(attached_payload.get("new_run_generation") or "")
            if merged_scan:
                run_end_model = run_end_by_gen.get(new_gen, "") if scan_known else ""
            elif new_gen:
                run_end_model = _run_end_model_for_generation(
                    event_store, row_session_id, new_gen
                )
            else:
                run_end_model = ""
            if run_end_model:
                actual_model = run_end_model
                actual_model_source = "run_end"
        # 预算：有效值/来源/迁移如实投影；无权威事实即 unknown（不虚构）。
        raw_overload_budget = overload_block.get("budget")
        overload_budget: dict[str, Any] = (
            raw_overload_budget if isinstance(raw_overload_budget, dict) else {}
        )
        no_fixed = bool(
            str(round_budget.get("status") or "") == "no_fixed_limit"
            or overload_budget.get("no_fixed_round_limit")
        )
        goal_id = str(facts.get("goal_id") or UNKNOWN)
        task_id = str(facts.get("task_id") or UNKNOWN)
        claim_id = str(item.get("handoff_claim_id") or "")
        session_jump_available: Any = UNKNOWN
        if session_exists_probe is not None:
            try:
                session_jump_available = bool(session_exists_probe(row_session_id))
            except Exception:  # noqa: BLE001 — 存在性不可核验即 unknown（不放假链接）
                session_jump_available = UNKNOWN
        goal_known = bool(goal_id) and goal_id != UNKNOWN
        row: dict[str, Any] = {
            "handoff_id": str(facts.get("handoff_id") or ""),
            "queue_id": row_queue_id,
            "session_id": row_session_id,
            "kind": str(facts.get("kind") or ""),
            "state": state,
            "reason_code": reason_code,
            "recovery_condition": HOLD_RECOVERY_CONDITIONS.get(reason_code, ""),
            "final_hold": bool(item.get("handoff_hold_final")),
            "handoff_seq": row_handoff_seq,
            "origin_run_generation": str(facts.get("origin_run_generation") or ""),
            "ingress_channel": str(facts.get("ingress_channel") or ""),
            "reason_codes": list(facts.get("reason_codes") or []),
            "rounds_completed": facts.get("rounds_completed", UNKNOWN),
            "remaining_budget": facts.get("remaining_budget", UNKNOWN),
            "round_budget": dict(round_budget),
            "round_budget_status": str(round_budget.get("status") or UNKNOWN),
            "task_budget": dict(task_budget),
            "task_budget_status": str(task_budget.get("status") or UNKNOWN),
            "goal_id": goal_id,
            "task_id": task_id,
            "obligations": dict(facts.get("obligations") or {}),
            "recorded_at": float(facts.get("recorded_at") or 0),
            "next_at": next_at,
            "recheck_at": recheck_at,
            "next_recovery_at": wake_at,
            "wait_remaining_s": max(0.0, wake_at - ts),
            "promoted_at": float(item.get("handoff_admitted_at") or 0),
            "claimed_at": float(item.get("claimed_at") or 0),
            "claimed_by": str(item.get("claimed_by") or ""),
            "terminal_at": float(item.get("terminal_at") or 0),
            "start_attempts": int(item.get("handoff_start_attempts") or 0),
            "cancelled_by": str(item.get("cancelled_by") or ""),
            "payload_sha256": str(facts.get("payload_sha256") or ""),
            # ── D2 UI-15：模型事实（原样透传 + 显式状态；缺失即 unknown）──
            "model_policy": dict(model_policy),
            "model_policy_status": str(model_policy.get("status") or UNKNOWN),
            "requested_model": str(model_policy.get("model_label") or UNKNOWN),
            "session_model_override": model_policy.get("session_model_override", UNKNOWN),
            "override_strict": model_policy.get("override_strict", UNKNOWN),
            "actual_model": actual_model or UNKNOWN,
            "actual_model_source": actual_model_source or UNKNOWN,
            # ── 原任务（被接续的那一轮）──
            "original_task": {
                "goal_id": goal_id,
                "task_id": task_id,
                "reason_codes": list(facts.get("reason_codes") or []),
                "rounds_completed": facts.get("rounds_completed", UNKNOWN),
                "origin_run_generation": str(facts.get("origin_run_generation") or ""),
                "progress_evidence": dict(facts.get("progress_evidence") or {}),
                "handoff_created_at": facts.get("handoff_created_at", UNKNOWN),
            },
            # ── 回执（已结算/未结算/截断未执行声明/过载事实）──
            "receipts": {
                "settlement_status": str(settlement.get("status") or UNKNOWN),
                "last_receipt": dict(settlement.get("last_receipt") or {}),
                "unsettled": list(settlement.get("unsettled") or []),
                "pending_receipt_recovery": list(settlement.get("pending_receipt_recovery") or []),
                "settled_refs": list(settlement.get("settled_refs") or [])[:20],
                "stream_last_seq": settlement.get("stream_last_seq", UNKNOWN),
                "blocked_tool_declarations": unfinished.get(
                    "blocked_tool_declarations", UNKNOWN
                ),
                "blocked_receipts_durable": unfinished.get("blocked_receipts_durable", UNKNOWN),
                "truncated_remainder": unfinished.get("truncated_remainder", UNKNOWN),
                "truncation": dict(truncation_block),
                "overload": dict(overload_block),
                "attached_blocked_receipt_count": attached_truncation.get(
                    "blocked_receipt_count", UNKNOWN
                ),
                "attached_fresh_readback": attached_truncation.get("fresh_readback", UNKNOWN),
            },
            # ── 预算有效值/来源/迁移/UNKNOWN ──
            "budget": {
                "round_status": str(round_budget.get("status") or UNKNOWN),
                "round_max_iterations": round_budget.get("max_iterations", UNKNOWN),
                "round_source": str(round_budget.get("source") or UNKNOWN),
                "round_runtime_override": round_budget.get("runtime_override", UNKNOWN),
                "rounds_completed": facts.get("rounds_completed", UNKNOWN),
                "rounds_remaining": facts.get("remaining_budget", UNKNOWN),
                "no_fixed_round_limit": no_fixed,
                "effective_round_budget": attached_payload.get(
                    "effective_round_budget", UNKNOWN
                ),
                "budget_resolution": str(attached_payload.get("budget_resolution") or UNKNOWN),
                "budget_reset_allowed": attached_payload.get("budget_reset_allowed", UNKNOWN),
                "resumes_unfinished_only": attached_payload.get(
                    "resumes_unfinished_only", UNKNOWN
                ),
                "task_status": str(task_budget.get("status") or UNKNOWN),
                "task_budget_id": task_budget.get("budget_id", UNKNOWN),
                "task_phase": str(task_budget.get("phase") or UNKNOWN),
                "task_stop_reason": str(task_budget.get("stop_reason") or UNKNOWN),
                # 单次输出预算：交接事实未携带 → 如实标注未提供（不虚构）。
                "output_budget": "not_provided_by_handoff_facts",
            },
            # ── 恢复终态与可用动作（真实接线；不放假按钮）──
            "recovery": {
                "state": state,
                "final_hold": bool(item.get("handoff_hold_final")),
                "reason_code": reason_code,
                "recovery_condition": HOLD_RECOVERY_CONDITIONS.get(reason_code, ""),
                "terminal_at": float(item.get("terminal_at") or 0),
                "run_error": str(item.get("run_error") or ""),
                "attached": (
                    bool(attached_payload) if attached.get("status") == "known" else UNKNOWN
                ),
                "attached_continuation_seq": attached_payload.get("continuation_seq", UNKNOWN),
                "claim": {
                    "issued": bool(claim_id),
                    "claim_id": claim_id,
                    "revoked": bool(item.get("handoff_claim_revoked_at")),
                    "consumed": bool(item.get("handoff_claim_consumed_at")),
                },
                # 取消：既有 DELETE /api/v1/chat/queue（queued/handoff_pending 可取消）。
                "cancel_available": state in ("queued", HANDOFF_PENDING_STATUS),
                # 重新申请：仅终态 HOLD 的接续项可交回 bounded tick 重判（不绕过任何闸）。
                "reapply_available": state == HANDOFF_PENDING_STATUS
                and bool(item.get("handoff_hold_final")),
                "reapply_endpoint": "/api/v1/chat/queue/continuation/recheck",
                "reapply_request_count": int(item.get("recheck_request_count") or 0),
                # V13-D2 已承接结清：终态 HOLD 可由人工授权后经 settle 端点记为 absorbed
                # 终态（账本层机械核验无未结算面/代次/goal 绑定；审计保留，不重放不启动）。
                "settle_available": state == HANDOFF_PENDING_STATUS
                and bool(item.get("handoff_hold_final")),
                "settle_endpoint": "/api/v1/chat/queue/continuation/settle",
                # absorbed 终态事实（state=absorbed 时如实展示承接方与证据；否则空块）。
                "absorbed": {
                    "absorbed": state == "absorbed",
                    "by_run_generation": str(item.get("absorbed_by_run_generation") or ""),
                    "goal_id": str(item.get("absorbed_goal_id") or ""),
                    "at": float(item.get("absorbed_at") or 0),
                    "evidence": str(item.get("absorbed_evidence") or ""),
                },
            },
            # ── 真实跳转目标（端点存在性已核；goal 未核验存在时不放假链接）──
            "jump_targets": {
                "session": {
                    "available": session_jump_available,
                    "target": f"/api/v1/sessions/{row_session_id}/messages"
                    if row_session_id
                    else "",
                    "reason": ""
                    if session_jump_available is True
                    else "session_existence_unverified",
                },
                "goal": {
                    "available": goal_known,
                    "target": f"/api/v1/task-center/goals/{goal_id}" if goal_known else "",
                    "reason": "" if goal_known else "goal_id_unknown",
                },
            },
            "result_state": {
                "last_receipt": dict(settlement.get("last_receipt") or {}),
                "unsettled": list(settlement.get("unsettled") or []),
                "pending_receipt_recovery": list(settlement.get("pending_receipt_recovery") or []),
                "settled_refs": list(settlement.get("settled_refs") or [])[:20],
                "stream_last_seq": settlement.get("stream_last_seq", UNKNOWN),
                "run_error": str(item.get("run_error") or ""),
            },
        }
        row["unknown_fields"] = sorted(key for key, value in row.items() if value == UNKNOWN)
        out.append(row)
    # ③ 落缓存：下一次同指纹请求毫秒级复用（事件追加 → 指纹变 → 重建）。
    # R9 patch 179a6631707c P1：写入路径存深拷贝——重建返回的 out 与缓存内结构
    # 必须解除别名（调用方 mutate 返回值不得污染缓存，与命中路径 deepcopy 对称）。
    if merged_scan and fingerprint is not None and cache_key:
        with _CONTINUATION_VIEW_CACHE_LOCK:
            # R9 patch ad05a27990d7 P2-2 最小修复：写缓存时惰性逐出——过期（TTL 外）
            # 条目即删，条目超上限按最旧逐出；否则长跑 web 进程的缓存随会话数无界增长
            #（每条目是全量投影行）。逐出只影响缓存命中，不影响正确性（未命中走重建）。
            if len(_CONTINUATION_VIEW_CACHE) >= _CONTINUATION_VIEW_CACHE_MAX_ENTRIES:
                for stale_key in sorted(
                    _CONTINUATION_VIEW_CACHE,
                    key=lambda k: _CONTINUATION_VIEW_CACHE[k][1],
                )[: len(_CONTINUATION_VIEW_CACHE) + 1 - _CONTINUATION_VIEW_CACHE_MAX_ENTRIES]:
                    _CONTINUATION_VIEW_CACHE.pop(stale_key, None)
            for stale_key in [
                k
                for k, (_, cached_ts, _) in _CONTINUATION_VIEW_CACHE.items()
                if ts - cached_ts >= _CONTINUATION_VIEW_CACHE_TTL_S
            ]:
                _CONTINUATION_VIEW_CACHE.pop(stale_key, None)
            _CONTINUATION_VIEW_CACHE[cache_key] = (fingerprint, ts, copy.deepcopy(out))
    return out


def _attached_continuation(event_store: Any, session_id: str, handoff_seq: Any) -> dict[str, Any]:
    """只读：本 handoff 的权威接续事实（``run.yield_continuation``）；不可读即 unknown。"""

    if event_store is None or not session_id:
        return {"status": "unknown", "reason": "event_store_unavailable", "payload": {}}
    scan = scan_yield_facts(event_store, session_id)
    if scan.get("status") != "known":
        return {"status": "unknown", "reason": str(scan.get("reason") or ""), "payload": {}}
    for row in scan.get("continuations") or []:
        if str(row["payload"].get("handoff_seq") or "") == str(handoff_seq or ""):
            payload = dict(row["payload"])
            payload["continuation_seq"] = int(row["seq"])
            return {"status": "known", "reason": "", "payload": payload}
    return {"status": "known", "reason": "not_attached", "payload": {}}


def _run_end_model_for_generation(event_store: Any, session_id: str, generation: str) -> str:
    """只读：指定 run 代次的 ``run.end.model_used``（无该代次事实即空串，不冒充）。"""

    if event_store is None or not session_id or not generation:
        return ""
    scan = scan_yield_facts(event_store, session_id)
    if scan.get("status") != "known":
        return ""
    for row in reversed(scan.get("run_ends") or []):
        payload = row["payload"]
        if str(payload.get("run_generation") or "") != str(generation):
            continue
        model = str(payload.get("model_used") or "")
        if model:
            return model
    return ""
