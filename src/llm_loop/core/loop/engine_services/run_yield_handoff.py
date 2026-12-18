"""L01.3（v1.2 §11.2）: 安全轮边界让出与新 generation 幂等接续.

只做三件事，且全部落在**既有** durable 事件流与既有服务上（不新增调度层、不新增全局
状态机、不新建事实账本）：

1. ``record_yield_handoff``：在安全轮边界把"原 Session/Goal/Task、当前 generation、
   未完成事项、精确证据引用、已结算工具/子任务状态、原预算引用"写成一条 durable
   ``run.yield_handoff`` 事实。**持久化失败即不得宣称可让出/可接续**（fail-closed）。
2. ``yield_allowed``：子任务闸——仍有未结算异步 obligation 时**不得**让出
   （必须先结算，或由已有机制正式移交；本模块不发明移交机制）。
3. ``attach_pending_yield``：新 run 以**新 generation** 幂等接续同一 Session/Goal/Task：
   旧 generation 拒绝、同一交接重复接续只生效一次（不重复结算）、取消/撤销/预算撤销
   不复活、未结算副作用 HOLD。

载荷不含凭据、响应体与消息正文；缺失事实一律字面量 ``"unknown"``。
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import time
from typing import Any

from llm_loop.core.loop.engine_services import yield_continuation_claim as claim_mod
from llm_loop.core.loop.engine_services.yield_continuation_claim import (
    CLAIM_META_KEY,
    CLAIM_SCHEMA,
    YieldContinuationRefusedError,
)

__all__ = [
    "CLAIM_META_KEY",
    "CLAIM_SCHEMA",
    "CONTINUATION_EVENT",
    "CONTINUATION_SCHEMA",
    "EVENT_TYPE",
    "SCHEMA",
    "YieldContinuationRefusedError",
    "attach_pending_yield",
    "build_yield_handoff",
    "issue_continuation_claim",
    "overload_continuation_facts",
    "truncation_continuation_facts",
    "verify_partial_source",
    "record_yield_handoff",
    "revoke_continuation_claim",
    "scan_yield_handoffs",
    "yield_allowed",
]

UNKNOWN = "unknown"

EVENT_TYPE = "run.yield_handoff"
CONTINUATION_EVENT = "run.yield_continuation"
SCHEMA = "run.yield_handoff/v1"
CONTINUATION_SCHEMA = "run.yield_continuation/v1"

REASON_ROUND_BUDGET_EXHAUSTED = "round_budget_exhausted"
REASON_BOUNDED_PROTECTION = "bounded_protection"
# V12-D8：过载耗尽与已结算截断复用**同一**可信 claim 路径（同一交接事实类型、同一签发/
# 验真/预算扣除/已结算回执），不重复创建 overload 与 yield 两项、不靠固定继续提示、
# 不靠新 run 刷新预算。
REASON_OVERLOAD_EXHAUSTED = "overload_exhausted"
REASON_TRUNCATION_SETTLED = "truncation_settled"
# 自主授权（Autonomous Mandate）下 run 正常结束但 Goal 仍未收口：
# 与让出类终态共用同一交接事实与同一可信 claim 路径。
REASON_GOAL_UNFINISHED = "goal_unfinished"
AUTONOMY_AUTHORIZATION = "human_ingress_mandate"
AUTONOMY_BUDGET_SOURCE = "autonomy_mandate"

TRUNCATION_EVENT = "llm.truncation_partial"
OVERLOAD_EVENT = "overload.exhausted"
TRUNCATION_BLOCKED_REASON = "provider_output_truncated"

OBLIGATION_REF_LIMIT = 20
SETTLED_REF_LIMIT = 50

# 任务预算被撤销/停止/关闭的终态相位（续接不得复活）。
_REVOKED_BUDGET_PHASES = frozenset(
    {"stopped", "closed", "closed_verified", "cancelled", "canceled", "revoked", "settling"}
)

# 接续凭据（D 侧验签面）：权威是会话事件流里的签发事实（yield_continuation_claim 模块），
# 由现有队列/受管入口经 issue_continuation_claim 签发——D 不新建调度层。
ISSUED_EVENT = claim_mod.ISSUED_EVENT
REVOKED_EVENT = claim_mod.REVOKED_EVENT


def _ingress_facts(engine: Any) -> dict[str, Any]:
    """本 run 的人类输入通道凭据事实；无凭据/不可读如实区分（不伪造）。"""

    try:
        bucket = engine._run_state()
        facts = getattr(bucket, "run_ingress_facts", None)
    except Exception:  # noqa: BLE001 — 凭据事实不可读即未知
        return {"status": "unknown", "channel": UNKNOWN, "entry": UNKNOWN, "delegated": UNKNOWN}
    if not isinstance(facts, dict):
        return {"status": "absent", "channel": "", "entry": "", "delegated": False}
    return {
        "status": "known",
        "channel": str(facts.get("channel") or ""),
        "entry": str(facts.get("entry") or ""),
        "delegated": bool(facts.get("delegated", False)),
    }


def _live_task_budget() -> dict[str, Any]:
    """**当前**任务预算事实（不是 handoff 里的旧快照）。"""

    try:
        from llm_loop.core.loop.engine_services.overload_exhausted_fact import (
            resolve_task_budget,
        )

        return resolve_task_budget()
    except Exception:  # noqa: BLE001 — 预算事实不可读即未知
        return {"status": "unknown", "reason": "task_budget_probe_failed"}


def _verify_presented_claim(
    claim: Any,
    *,
    scan: dict[str, Any],
    session_id: str,
    handoff_seq: int,
    payload: dict[str, Any],
    current_operation_id: str = "",
    now: float | None = None,
) -> tuple[str, str]:
    """凭据验真：权威=本会话 durable 签发事实；出示通道（user_metadata 等）不构成信任."""

    claim_id = str(claim.get("claim_id") or "") if isinstance(claim, dict) else ""
    issued = None
    if claim_id:
        for row in scan.get("claims") or []:
            if str((row.get("payload") or {}).get("claim_id") or "") == claim_id:
                issued = row.get("payload")
                break
    revoked = [(row.get("payload") or {}).get("claim_id") for row in scan.get("revocations") or []]
    consumed = [(row.get("payload") or {}).get("claim_id") for row in scan.get("continuations") or []]
    key = str((payload.get("continuation") or {}).get("idempotency_key") or "")
    return claim_mod.verify_claim(
        claim=claim,
        issued=issued,
        revoked_ids=revoked,
        consumed_ids=consumed,
        session_id=str(session_id),
        handoff_seq=int(handoff_seq),
        handoff_key=key,
        now=now,
        current_operation_id=str(current_operation_id or ""),
    )


def issue_continuation_claim(
    engine: Any,
    *,
    session_id: str,
    handoff_seq: int,
    issuer: str,
    operation_id: str,
    ttl_s: int | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """签发接续凭据（**仅**服务端队列/受管入口可调用；模型与用户输入不可达）.

    绑定字段全部取自 durable handoff 事实，不采信调用方自述；签发事实未落盘即不签发
    （fail-closed）。返回 ``{"issued": bool, "reason": str, "claim": dict|None}``。
    """

    issuer_s = str(issuer or "")
    if issuer_s not in claim_mod.TRUSTED_ISSUERS:
        return {"issued": False, "reason": "issuer_untrusted", "claim": None}
    operation = str(operation_id or "")
    if not operation:
        return {"issued": False, "reason": "operation_missing", "claim": None}
    scan = scan_yield_handoffs(getattr(engine, "_event_store", None), str(session_id))
    if str(scan.get("status") or "") != "known":
        return {
            "issued": False,
            "reason": "handoff_facts_unavailable",
            "detail": str(scan.get("reason") or ""),
            "claim": None,
        }
    handoff = next(
        (row for row in scan.get("handoffs") or [] if int(row.get("seq") or 0) == int(handoff_seq)),
        None,
    )
    if handoff is None:
        return {"issued": False, "reason": "handoff_not_found", "claim": None}
    payload = handoff.get("payload") or {}
    if _authoritative_continuation(list(scan.get("continuations") or []), int(handoff_seq)) is not None:
        return {"issued": False, "reason": "handoff_already_attached", "claim": None}
    ingress_raw = payload.get("ingress")
    ingress: dict[str, Any] = ingress_raw if isinstance(ingress_raw, dict) else {}
    channel = str(ingress.get("channel") or "")
    if str(ingress.get("status") or "") != "known" or not channel:
        return {"issued": False, "reason": "original_ingress_unknown", "claim": None}
    key = str((payload.get("continuation") or {}).get("idempotency_key") or "")
    if not key:
        return {"issued": False, "reason": "handoff_key_missing", "claim": None}
    origin = str(payload.get("origin_run_generation") or "")
    if not origin or origin == UNKNOWN:
        return {"issued": False, "reason": "origin_generation_unknown", "claim": None}
    if _cancel_reason(engine, str(session_id)):
        return {"issued": False, "reason": "run_cancelled", "claim": None}
    claim = claim_mod.build_claim(
        session_id=str(session_id),
        handoff_seq=int(handoff_seq),
        handoff_idempotency_key=key,
        issuer=issuer_s,
        operation_id=operation,
        ingress_channel=channel,
        origin_run_generation=origin,
        ttl_s=ttl_s,
        now=now,
    )
    fact = dict(claim)
    fact["claim_schema"] = claim["schema"]
    fact["schema"] = claim_mod.ISSUED_SCHEMA
    fact["fact_source"] = claim_mod.FACT_SOURCE
    event = None
    try:
        event = engine._event_append(str(session_id), claim_mod.ISSUED_EVENT, fact)
    except Exception:  # noqa: BLE001 — 写入异常即未持久化
        event = None
    if event is None:
        return {"issued": False, "reason": "claim_not_durable", "claim": None}
    return {
        "issued": True,
        "reason": "",
        "claim": claim,
        "seq": int(getattr(event, "seq", 0) or 0),
    }


def revoke_continuation_claim(
    engine: Any,
    *,
    session_id: str,
    claim_id: str,
    reason: str = UNKNOWN,
    now: float | None = None,
) -> dict[str, Any]:
    """撤销接续凭据（持久化、跨重启有效；重复撤销幂等）."""

    cid = str(claim_id or "")
    if not cid:
        return {"revoked": False, "reason": "claim_id_missing", "seq": None}
    payload = {
        "schema": claim_mod.REVOKED_SCHEMA,
        "claim_id": cid,
        "reason": str(reason or UNKNOWN),
        "revoked_at": float(now if now is not None else time.time()),
    }
    event = None
    try:
        event = engine._event_append(str(session_id), claim_mod.REVOKED_EVENT, payload)
    except Exception:  # noqa: BLE001 — 写入异常即未持久化
        event = None
    if event is None:
        return {"revoked": False, "reason": "revocation_not_durable", "seq": None}
    return {"revoked": True, "reason": "", "seq": int(getattr(event, "seq", 0) or 0)}


def _origin_has_strict_override(policy: Any) -> bool:
    """原会话是否为严格 override（实际路由由会话 override 决定）."""

    if not isinstance(policy, dict):
        return False
    override = policy.get("session_model_override")
    if isinstance(override, str) and override and override != UNKNOWN:
        return True
    return bool(policy.get("override_strict"))


def _model_policy_problem(
    payload: dict[str, Any],
    dispatch_model: Any,
    *,
    engine: Any = None,
    sess: Any = None,
) -> str:
    """接续不得静默换模型：原模型策略未知或本 run 派发模型不在原允许集内即拒.

    V12-C61（独审 batch0 P1 修复：默认模型 fail-open）：旧实现以 ``{""}`` 为种子集，
    ``dispatch_model=None``（默认模型 run 的常态）恒通过——交接的 ``model_label`` 从不
    被比较，静默换模型不可检出。修复：派发模型为空时解析本 run 生效模型标签（与
    attach 期 ``_default_model_label`` 同源），两者都不可得即 fail-closed 拒绝。
    """

    policy = payload.get("model_policy")
    if not isinstance(policy, dict) or str(policy.get("status") or "") != "known":
        return "model_policy_unknown"
    allowed = set()
    for key in ("model_label", "session_model_override"):
        value = policy.get(key)
        if isinstance(value, str) and value and value != UNKNOWN:
            allowed.add(value)
    effective = str(dispatch_model or "")
    if not effective and engine is not None:
        # 自动派发（model=None）：本 run 实际路由 = per-call override(无) >
        # 会话 override > 默认装配，解析必须与实际路由**同源**。
        if sess is not None:
            # 会话事实可读：按实际路由同序解析后比较。
            for getter, args in (
                ("_planned_model_label", (None, sess)),
                ("_default_model_label", ()),
            ):
                fn = getattr(engine, getter, None)
                if not callable(fn):
                    continue
                try:
                    candidate = fn(*args)
                except Exception:  # noqa: BLE001 — 标签不可读即未知（不伪造）
                    continue
                if isinstance(candidate, str) and candidate:
                    effective = candidate
                    break
        elif _origin_has_strict_override(policy):
            # 原会话为严格 override 且接续会话事实尚不可读：实际路由由会话
            # override 决定，由 attach 之后的 ``_verify_continuation_session_model``
            # 强制复核（不一致即 HOLD，不静默换模型）。此处用**装配默认**比较
            # 会把「继承同一 override」误判为 continuation_model_changed。
            return ""
        else:
            fn = getattr(engine, "_default_model_label", None)
            if callable(fn):
                try:
                    candidate = fn()
                except Exception:  # noqa: BLE001 — 标签不可读即未知（不伪造）
                    candidate = ""
                if isinstance(candidate, str) and candidate:
                    effective = candidate
    if not effective:
        return "continuation_model_unknown"
    if effective not in allowed:
        return "continuation_model_changed"
    return ""


def _task_budget_restoration(
    original: Any, live: Any
) -> tuple[bool, str, dict[str, Any]]:
    """任务预算适用项的**原剩余**恢复：身份一致、修订不回退、数值剩余不刷新.

    返回 ``(ok, reason, facts)``；``facts`` 写入接续事实（effective_remaining=min(原,当前)）。
    """

    orig = original if isinstance(original, dict) else {}
    cur = live if isinstance(live, dict) else {}
    o_status = str(orig.get("status") or UNKNOWN)
    c_status = str(cur.get("status") or UNKNOWN)
    if o_status == "not_bound":
        if c_status != "not_bound":
            return False, "task_budget_binding_changed", {}
        return True, "not_bound", {"status": "not_bound"}
    if o_status != "known":
        return False, "original_task_budget_unknown", {}
    if c_status == "not_bound":
        return False, "original_budget_not_bound", {}
    if c_status != "known":
        return False, "current_budget_unknown", {}
    if str(orig.get("budget_id") or "") != str(cur.get("budget_id") or ""):
        return False, "task_budget_identity_changed", {}
    o_rev = orig.get("revision")
    c_rev = cur.get("revision")
    if (
        isinstance(o_rev, int)
        and not isinstance(o_rev, bool)
        and isinstance(c_rev, int)
        and not isinstance(c_rev, bool)
        and c_rev < o_rev
    ):
        return False, "task_budget_revision_regressed", {}
    o_rem = orig.get("remaining")
    c_rem = cur.get("remaining")
    if not isinstance(o_rem, dict) or not isinstance(c_rem, dict):
        return False, "task_budget_remaining_unknown", {}
    effective: dict[str, Any] = {}
    for dim, o_val in o_rem.items():
        if o_val is None:
            effective[dim] = None
            continue
        if isinstance(o_val, bool) or not isinstance(o_val, int):
            return False, "task_budget_remaining_unknown", {}
        c_val = c_rem.get(dim)
        if isinstance(c_val, bool) or not isinstance(c_val, int):
            return False, "task_budget_remaining_unknown", {}
        if c_val > o_val:
            return False, "task_budget_refreshed", {}
        effective[dim] = min(o_val, c_val)
    return True, "original_remaining", {
        "status": "known",
        "budget_id": str(cur.get("budget_id") or ""),
        "revision": c_rev if isinstance(c_rev, int) else UNKNOWN,
        "effective_remaining": effective,
    }



def _authoritative_continuation(
    continuations: list[dict[str, Any]], handoff_seq: int
) -> dict[str, Any] | None:
    """同一 handoff 的**首写者**接续事实（seq 最小者权威；其余为竞态输家）。"""

    rows = [
        row
        for row in continuations
        if int((row.get("payload") or {}).get("handoff_seq") or 0) == int(handoff_seq)
    ]
    if not rows:
        return None
    return min(rows, key=lambda r: int(r.get("seq") or 0))


def _superseded_writer(engine: Any, session_id: str, generation: str) -> str:
    """旧 writer 隔离判定：返回空串=可写，否则为机器可读拒绝原因。"""

    if not generation or generation == UNKNOWN:
        return ""
    scan = scan_yield_handoffs(getattr(engine, "_event_store", None), session_id)
    if str(scan.get("status") or "") != "known":
        if str(scan.get("reason") or "") == "session_events_missing":
            return ""  # 本会话尚无事件流 → 不存在既有接续事实
        return "supersession_unknown"
    for row in scan.get("continuations") or []:
        cont = row.get("payload") or {}
        if (
            str(cont.get("origin_run_generation") or "") == generation
            and str(cont.get("new_run_generation") or "") != generation
        ):
            return "superseded_writer"
    return ""


def _continuation_round_budget(
    payload: dict[str, Any], *, current_limit: Any
) -> tuple[bool, Any, str, Any]:
    """原轮次预算**扣除已用轮次**后的剩余量。

    返回 ``(ok, effective_limit, reason, remaining)``；``effective_limit=None`` 表示
    原预算本就不设固定硬停（且当前授权亦无固定上限）。
    """

    budget = payload.get("round_budget")
    if not isinstance(budget, dict):
        return False, None, "original_round_budget_unknown", None
    if str(budget.get("source") or "") == AUTONOMY_BUDGET_SOURCE:
        # 自主授权：每 run 轮次预算由 mandate 签发（不沿用原 run 剩余量），
        # 但不得高于当前授权解析出的上限。
        raw_autonomy_limit: Any = budget.get("max_iterations")
        try:
            autonomy_limit = int(raw_autonomy_limit)
        except (TypeError, ValueError):
            return False, None, "original_round_budget_unknown", None
        if autonomy_limit <= 0:
            return False, None, "original_round_budget_exhausted", 0
        if current_limit is not None:
            try:
                current_autonomy_int = int(current_limit)
            except (TypeError, ValueError):
                return False, None, "current_round_budget_unknown", autonomy_limit
            if current_autonomy_int < autonomy_limit:
                return True, current_autonomy_int, "autonomy_mandate_capped_by_current", autonomy_limit
        return True, autonomy_limit, "autonomy_mandate_per_run", autonomy_limit
    status = str(budget.get("status") or "")
    if status == "no_fixed_limit":
        # 原预算不设固定硬停：不得凭空刷新出有限预算，沿用当前授权解析值。
        return True, current_limit, "original_no_fixed_limit", None
    if status != "known":
        return False, None, "original_round_budget_unknown", None
    # durable payload 里的数值事实可能缺失/非数值：显式 Any 承接后交给 int()，
    # TypeError/ValueError 仍按原样落入下方 except（fail-closed 语义不变）。
    raw_limit: Any = budget.get("max_iterations")
    try:
        original_limit = int(raw_limit)
    except (TypeError, ValueError):
        return False, None, "original_round_budget_unknown", None
    raw_used: Any = payload.get("rounds_completed")
    try:
        used = int(raw_used)
    except (TypeError, ValueError):
        return False, None, "original_rounds_unknown", None
    remaining = original_limit - used
    if remaining <= 0:
        # 有限预算已耗尽：不得靠新 run 自动刷新。
        return False, None, "original_round_budget_exhausted", remaining
    if current_limit is not None:
        try:
            current_int = int(current_limit)
        except (TypeError, ValueError):
            return False, None, "current_round_budget_unknown", remaining
        if current_int < remaining:
            return True, current_int, "current_authorization_smaller", remaining
    return True, remaining, "original_remaining", remaining


def _str_or_unknown(value: Any) -> str:
    text = str(value or "")
    return text or UNKNOWN


def _int_or_unknown(value: Any) -> Any:
    try:
        if value is None:
            return UNKNOWN
        return int(value)
    except (TypeError, ValueError):
        return UNKNOWN


def _current_generation() -> str:
    try:
        from llm_loop.core.run_context import current_run_generation

        return str(current_run_generation.get() or "")
    except Exception:  # noqa: BLE001 — 代次不可读即未知
        return ""


def _cancel_reason(engine: Any, session_id: str) -> str:
    """复用引擎既有取消事实源（``""`` = 未取消）；读不到一律 unknown（调用方拒绝接续）.

    V12-C43 依赖反转：优先经 engine 暴露的 ``_cancel_reason_for_session`` 读取
    （与 engine 内部判定同一模块级事实源，测试可 patch），**不 import engine 模块**；
    duck-typed engine（无该方法）回落到本层纯读取
    ``claim_mod.background_cancel_reason``——同一实现，行为不漂移。
    """

    try:
        reader = getattr(engine, "_cancel_reason_for_session", None)
        if callable(reader):
            return str(reader(session_id) or "")
        return str(claim_mod.background_cancel_reason(engine, session_id) or "")
    except Exception:  # noqa: BLE001 — 取消事实不可读即未知：不得自动复活
        return UNKNOWN


def _goal_identity(engine: Any, session_id: str) -> dict[str, Any]:
    """原 Goal/Task 身份；engine 无权威当前 task → task_id 恒 unknown（不伪造）。"""

    goal_id = UNKNOWN
    try:
        corrections = getattr(engine, "corrections", None)
        audit_dir = getattr(corrections, "audit_dir", None) if corrections is not None else None
        if audit_dir:
            from llm_loop.introspection.goal import GoalStore

            goal = GoalStore(audit_dir).get(
                prefer_session_id=session_id, strict_session=True
            )
            if isinstance(goal, dict) and str(goal.get("id") or ""):
                goal_id = str(goal["id"])
    except Exception:  # noqa: BLE001 — 身份不可读即 unknown
        goal_id = UNKNOWN
    return {"goal_id": goal_id, "task_id": UNKNOWN}


def _obligations(engine: Any, session_id: str) -> dict[str, Any]:
    try:
        rows = list(engine.registry.async_obligations(session_id) or [])
    except Exception:  # noqa: BLE001 — 生命周期源不可读
        return {"status": "unknown", "outstanding": UNKNOWN, "ids": [], "ids_truncated": False}
    ids = [str(row.get("id", "") or "") for row in rows if isinstance(row, dict)]
    ids = [i for i in ids if i]
    return {
        "status": "known",
        "outstanding": len(rows),
        "ids": ids[:OBLIGATION_REF_LIMIT],
        "ids_truncated": len(ids) > OBLIGATION_REF_LIMIT,
    }


def _settlement(engine: Any, session_id: str) -> dict[str, Any]:
    try:
        from llm_loop.core.loop.engine_services.overload_exhausted_fact import (
            scan_tool_settlement,
        )

        return scan_tool_settlement(
            getattr(engine, "_event_store", None), str(session_id), ref_limit=SETTLED_REF_LIMIT
        )
    except Exception:  # noqa: BLE001 — 结算事实不可读即未知副作用
        return {"status": "unknown", "reason": "settlement_scan_failed"}


def _read_matching(event_store: Any, session_id: str, predicate: Any) -> tuple[list[Any], str]:
    """只读按谓词取事件；返回 ``(events, reason)``，``reason==""`` 即读成功."""

    if event_store is None or not bool(getattr(event_store, "enabled", False)):
        return [], "event_store_disabled"
    try:
        if not bool(event_store.exists(session_id)):
            return [], "session_events_missing"
        reader = getattr(event_store, "read_matching", None)
        if callable(reader):
            # ``callable()`` 收窄后 pyright 只知返回 object；真实类型由事件存储契约决定。
            raw_events: Any = reader(session_id, predicate)
            events = list(raw_events or [])
        else:
            events = [e for e in (event_store.read(session_id) or []) if predicate(e)]
    except Exception as exc:  # noqa: BLE001 — 读不到即不可判定
        return [], f"event_read_failed:{type(exc).__name__}"
    if int(getattr(event_store, "last_read_skipped", 0) or 0) > 0:
        return [], "event_stream_has_skipped_lines"
    return events, ""


def truncation_continuation_facts(
    engine: Any,
    session_id: str,
    *,
    blocked_receipts_durable: Any = None,
    generation: str = "",
) -> dict[str, Any]:
    """已结算截断的权威可接续事实（只读 durable ``llm.truncation_partial``）.

    V12-D9：事实必须按**原 generation** 选取（不再取"会话最新一条"，消除跨代串扰）；
    旧格式事实（无 ``run_generation``）**永不**作为权威可接续事实（fail-closed）。

    ``status``：``known``（本 generation 有 durable 截断事实）/ ``absent``（本 generation
    无截断事实）/ ``unknown``（事件流不可读、调用方未给 generation、或只剩无 generation
    绑定的旧事实 → 调用方必须 fail-closed）。缺失字段一律 ``unknown``。
    """

    out: dict[str, Any] = {
        "status": "unknown",
        "reason": "",
        "fact_seq": UNKNOWN,
        "run_generation": UNKNOWN,
        "operation_id": UNKNOWN,
        "scope": UNKNOWN,
        "round": UNKNOWN,
        "partial_sha256": "",
        "artifact_ref": "",
        "finish_reason": UNKNOWN,
        "readback_verified": False,
        "readback_status": UNKNOWN,
        "source_saved": False,
        "source_store": UNKNOWN,
        "declared_count": UNKNOWN,
        "declared_tool_names": [],
        "executed": UNKNOWN,
        "settlement": UNKNOWN,
        "blocked_receipts_durable": (
            bool(blocked_receipts_durable) if blocked_receipts_durable is not None else UNKNOWN
        ),
    }
    events, reason = _read_matching(
        getattr(engine, "_event_store", None),
        str(session_id),
        lambda e: _event_type(e) == TRUNCATION_EVENT,
    )
    if reason:
        out["reason"] = reason
        return out
    if not events:
        out.update({"status": "absent", "reason": "no_truncation_fact"})
        return out
    wanted = str(generation or "")
    if not wanted or wanted == UNKNOWN:
        # 未给 generation 即无法判定归属：不得退回"会话最新一条"（跨代串扰）。
        out["reason"] = "truncation_generation_unknown"
        return out
    matched: list[Any] = []
    legacy_seen = False
    for event in events:
        payload = getattr(event, "payload", None)
        if not isinstance(payload, dict):
            legacy_seen = True
            continue
        fact_generation = str(payload.get("run_generation") or "")
        if not fact_generation or fact_generation == UNKNOWN:
            # 旧格式事实：无 generation 绑定 → 不得被误接续。
            legacy_seen = True
            continue
        if fact_generation == wanted:
            matched.append(event)
    if not matched:
        if legacy_seen:
            out["reason"] = "truncation_fact_generation_unknown"
            return out
        out.update({"status": "absent", "reason": "no_truncation_fact_for_generation"})
        return out
    latest = max(matched, key=lambda e: int(getattr(e, "seq", 0) or 0))
    payload = getattr(latest, "payload", None) or {}
    if not isinstance(payload, dict):
        out["reason"] = "truncation_fact_payload_invalid"
        return out
    names = payload.get("declared_tool_names")
    out.update(
        {
            "status": "known",
            "reason": "",
            "fact_seq": int(getattr(latest, "seq", 0) or 0),
            "run_generation": str(payload.get("run_generation") or "") or UNKNOWN,
            "operation_id": str(payload.get("operation_id") or "") or UNKNOWN,
            "scope": str(payload.get("scope") or "") or UNKNOWN,
            "round": _int_or_unknown(payload.get("round")),
            "partial_sha256": str(payload.get("partial_sha256") or ""),
            "artifact_ref": str(payload.get("artifact_ref") or ""),
            "finish_reason": str(payload.get("finish_reason") or "") or UNKNOWN,
            "readback_verified": bool(payload.get("readback_verified")),
            "readback_status": str(payload.get("readback_status") or "") or UNKNOWN,
            "source_saved": bool(payload.get("source_saved")),
            "source_store": str(payload.get("source_store") or "") or UNKNOWN,
            "declared_count": _int_or_unknown(payload.get("declared_count")),
            "declared_tool_names": [str(x) for x in names] if isinstance(names, list) else [],
            "executed": (
                payload.get("executed") if isinstance(payload.get("executed"), bool) else UNKNOWN
            ),
            "settlement": str(payload.get("settlement") or "") or UNKNOWN,
        }
    )
    return out


def verify_partial_source(
    engine: Any, session_id: str, facts: dict[str, Any]
) -> tuple[bool, str, dict[str, Any]]:
    """接续前**新鲜回读**精确完整源：sha256 与交接事实逐字节一致才放行."""

    sha = str(facts.get("partial_sha256") or "")
    ref = str(facts.get("artifact_ref") or "")
    if not sha or not ref:
        return False, "continuation_truncation_facts_invalid", {"detail": "missing_ref_or_sha"}
    store = getattr(engine, "episode_store", None)
    loader = getattr(store, "_load_truncated_artifact", None)
    if not callable(loader):
        return False, "continuation_partial_source_unavailable", {"detail": "loader_unavailable"}
    try:
        payload = loader(str(session_id), ref)
    except Exception as exc:  # noqa: BLE001 — 读不到即不可验证
        return False, "continuation_partial_source_unavailable", {
            "detail": type(exc).__name__
        }
    if not isinstance(payload, dict):
        return False, "continuation_partial_source_unavailable", {"detail": "payload_not_dict"}
    text = str(payload.get("text_full") or "")
    reasoning = str(payload.get("reasoning_full") or "")
    readback = hashlib.sha256((text + reasoning).encode("utf-8", "replace")).hexdigest()
    if readback != sha or str(payload.get("partial_sha256") or "") != sha:
        return False, "continuation_partial_source_mismatch", {"readback_sha256": readback}
    return True, "verified", {"text_chars": len(text), "reasoning_chars": len(reasoning)}


def _blocked_receipt_count(
    engine: Any,
    session_id: str,
    *,
    declared_round: Any = None,
    declared_tool_names: tuple[str, ...] = (),
) -> tuple[Any, str]:
    """durable 会话里“截断未执行”回执条数；读不到即 ``(None, reason)``.

    V12-C60（独审组1 P1 修复：跨轮污染）：BLOCKED 回执计数必须限定在该轮声明
    的范围内，否则旧轮回执会污染 ``blocked >= declared`` 安全闸。新回执自带
    ``round``（写入点 tool_cycle 原子附带）；legacy 回执无轮标识时回退到
    ``declared_tool_names`` 匹配，两者都对不上则不计入——计数只会**低估**，
    下游 ``blocked < declared`` 分支按 HOLD 处理（fail-closed 方向）。
    """

    store = getattr(engine, "session", None)
    loader = getattr(store, "load", None)
    if not callable(loader):
        return None, "session_store_unavailable"
    try:
        sess = loader(str(session_id))
    except Exception as exc:  # noqa: BLE001 — 会话不可读即不可核验
        return None, f"session_unreadable:{type(exc).__name__}"
    messages = getattr(sess, "messages", None)
    if not isinstance(messages, list):
        return None, "session_messages_unavailable"
    count = 0
    for message in messages:
        if str(getattr(message, "role", "") or "") != "tool":
            continue
        metadata = getattr(message, "metadata", None)
        repair = metadata.get("protocol_repair") if isinstance(metadata, dict) else None
        if not isinstance(repair, dict):
            continue
        if str(repair.get("reason_code") or "") != TRUNCATION_BLOCKED_REASON:
            continue
        if repair.get("executed") is not False:
            continue
        receipt_round = repair.get("round")
        if receipt_round is None:
            tool_name = str(getattr(message, "tool_name", "") or "")
            if tool_name not in declared_tool_names:
                continue
        else:
            try:
                if int(receipt_round) != int(declared_round):
                    continue
            except (TypeError, ValueError):
                continue
        count += 1
    return count, ""


def overload_continuation_facts(
    engine: Any, session_id: str, *, generation: str = ""
) -> dict[str, Any]:
    """过载耗尽的权威事实引用（只读 durable ``overload.exhausted``，不复制判定）."""

    out: dict[str, Any] = {
        "status": "unknown",
        "reason": "",
        "fact_seq": UNKNOWN,
        "run_generation": UNKNOWN,
        "auto_recoverable": False,
        "not_recoverable_reasons": [],
        "status_code": UNKNOWN,
        "abort_reason": UNKNOWN,
        "attempts": UNKNOWN,
        "retry_after_s": UNKNOWN,
        "unfinished_round": UNKNOWN,
        "generation_match": False,
    }
    events, reason = _read_matching(
        getattr(engine, "_event_store", None),
        str(session_id),
        lambda e: _event_type(e) == OVERLOAD_EVENT,
    )
    if reason:
        out["reason"] = reason
        return out
    if not events:
        out.update({"status": "absent", "reason": "no_overload_fact"})
        return out
    latest = max(events, key=lambda e: int(getattr(e, "seq", 0) or 0))
    payload = getattr(latest, "payload", None) or {}
    if not isinstance(payload, dict):
        out["reason"] = "overload_fact_payload_invalid"
        return out
    fact_generation = str(payload.get("run_generation") or "") or UNKNOWN
    request_raw = payload.get("request")
    request: dict[str, Any] = request_raw if isinstance(request_raw, dict) else {}
    round_raw = payload.get("round")
    round_facts: dict[str, Any] = round_raw if isinstance(round_raw, dict) else {}
    reasons = payload.get("not_recoverable_reasons")
    out.update(
        {
            "status": "known",
            "reason": "",
            "fact_seq": int(getattr(latest, "seq", 0) or 0),
            "run_generation": fact_generation,
            "auto_recoverable": bool(payload.get("auto_recoverable")),
            "not_recoverable_reasons": [str(x) for x in reasons] if isinstance(reasons, list) else [],
            "status_code": _int_or_unknown(request.get("status_code")),
            "abort_reason": str(request.get("abort_reason") or "") or UNKNOWN,
            "attempts": _int_or_unknown(request.get("overload_retries_used")),
            "retry_after_s": request.get("retry_after_s", UNKNOWN),
            "unfinished_round": _int_or_unknown(round_facts.get("unfinished_round")),
            "generation_match": bool(
                not generation or fact_generation in ("", UNKNOWN) or fact_generation == generation
            ),
        }
    )
    return out


def _handoff_facts_problem(payload: dict[str, Any]) -> str:
    """写盘前的权威性闸：截断/过载交接事实不权威即不得宣称可接续（fail-closed）."""

    reasons = [str(code) for code in (payload.get("reason_codes") or [])]
    generation = str(payload.get("origin_run_generation") or "")
    if REASON_TRUNCATION_SETTLED in reasons:
        truncation_raw = payload.get("truncation")
        facts: dict[str, Any] = truncation_raw if isinstance(truncation_raw, dict) else {}
        fact_seq = facts.get("fact_seq")
        authoritative = bool(
            str(facts.get("status") or "") == "known"
            and facts.get("readback_verified") is True
            and facts.get("executed") is False
            and facts.get("blocked_receipts_durable") is True
            and str(facts.get("partial_sha256") or "")
            and str(facts.get("artifact_ref") or "")
            # V12-D9：截断事实必须绑定**本 run 的原 generation** 与**事实序号**；
            # 跨代事实、旧格式事实（无 generation）、无序号事实一律不权威。
            and generation not in ("", UNKNOWN)
            and str(facts.get("run_generation") or "") == generation
            and isinstance(fact_seq, int)
            and not isinstance(fact_seq, bool)
            and int(fact_seq) > 0
        )
        if not authoritative:
            return "truncation_facts_not_authoritative"
    if REASON_OVERLOAD_EXHAUSTED in reasons:
        overload_raw = payload.get("overload")
        facts = overload_raw if isinstance(overload_raw, dict) else {}
        authoritative = bool(
            str(facts.get("status") or "") == "known"
            and facts.get("auto_recoverable") is True
            and str(facts.get("run_generation") or "") == generation
        )
        if not authoritative:
            return "overload_facts_not_authoritative"
    if REASON_GOAL_UNFINISHED in reasons:
        autonomy_raw = payload.get("autonomy")
        autonomy: dict[str, Any] = autonomy_raw if isinstance(autonomy_raw, dict) else {}
        per_run = autonomy.get("max_rounds_per_run")
        runs_used = autonomy.get("runs_used")
        max_runs = autonomy.get("max_runs")
        authoritative = bool(
            str(autonomy.get("status") or "") == "known"
            and str(autonomy.get("authorization") or "") == AUTONOMY_AUTHORIZATION
            and str(autonomy.get("mandate_id") or "")
            and str(autonomy.get("goal_id") or "") == str(payload.get("goal_id") or "")
            and isinstance(per_run, int) and not isinstance(per_run, bool) and int(per_run) > 0
            and isinstance(runs_used, int) and not isinstance(runs_used, bool)
            and isinstance(max_runs, int) and not isinstance(max_runs, bool)
            and int(runs_used) < int(max_runs)
        )
        if not authoritative:
            return "autonomy_facts_not_authoritative"
    return ""


def _budget_facts(engine: Any, rounds: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    try:
        from llm_loop.core.loop.engine_services.overload_exhausted_fact import (
            resolve_round_budget,
            resolve_task_budget,
        )

        return resolve_round_budget(engine, rounds), resolve_task_budget()
    except Exception:  # noqa: BLE001 — 预算事实不可读即未知
        return (
            {"status": "unknown", "reason": "round_budget_probe_failed"},
            {"status": "unknown", "reason": "task_budget_probe_failed"},
        )


def _idempotency_key(session_id: str, generation: str, rounds: Any, reasons: list[str]) -> str:
    canonical = json.dumps(
        {
            "session_id": str(session_id),
            "origin_run_generation": str(generation),
            "rounds_completed": _int_or_unknown(rounds),
            "reason_codes": sorted(str(r) for r in reasons),
        },
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )
    return hashlib.sha256(canonical.encode("utf-8", "replace")).hexdigest()


def _model_policy_facts(engine: Any, sess: Any) -> dict[str, Any]:
    """本 run 的模型策略事实（接续不得静默换模型/不得把严格 override 变普通首选）."""

    if sess is None or not hasattr(sess, "model_override"):
        return {
            "status": "unknown",
            "reason": "session_model_facts_unavailable",
            "model_label": UNKNOWN,
            "session_model_override": UNKNOWN,
            "override_strict": UNKNOWN,
        }
    try:
        override = sess.model_override
    except Exception:  # noqa: BLE001 — 策略事实不可读即未知
        return {
            "status": "unknown",
            "reason": "session_model_override_unreadable",
            "model_label": UNKNOWN,
            "session_model_override": UNKNOWN,
            "override_strict": UNKNOWN,
        }
    override_value = str(override) if isinstance(override, str) and override else None
    label = override_value or UNKNOWN
    if not override_value:
        for getter in ("_default_model_label", "_planned_model_label"):
            fn = getattr(engine, getter, None)
            if not callable(fn):
                continue
            try:
                candidate = fn() if getter == "_default_model_label" else fn(None, sess)
            except Exception:  # noqa: BLE001 — 标签不可读即未知（不伪造）
                continue
            if isinstance(candidate, str) and candidate:
                label = candidate
                break
    return {
        "status": "known",
        "reason": "",
        "model_label": label,
        "session_model_override": override_value,
        "override_strict": bool(override_value),
    }


def build_yield_handoff(
    engine: Any,
    *,
    session_id: str,
    rounds: Any,
    reason_codes: list[str],
    progress_evidence: dict[str, Any] | None = None,
    sess: Any = None,
    now: float | None = None,
    overload_facts: dict[str, Any] | None = None,
    truncation_facts: dict[str, Any] | None = None,
    autonomy_facts: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """装配让出交接事实（纯装配，不写盘）。"""

    generation = _current_generation()
    identity = _goal_identity(engine, session_id)
    round_budget, task_budget = _budget_facts(engine, rounds)
    autonomy_block: dict[str, Any] = (
        dict(autonomy_facts)
        if isinstance(autonomy_facts, dict)
        else {"status": "absent", "reason": "not_provided"}
    )
    if str(autonomy_block.get("status") or "") == "known":
        # 自主授权的接续轮次预算由用户签发的 mandate 决定（每 run 上限），
        # 不沿用原 run 的剩余量；总次数仍受 mandate.max_runs 约束。
        per_run = autonomy_block.get("max_rounds_per_run")
        round_budget = {
            "status": "known",
            "max_iterations": per_run,
            "source": AUTONOMY_BUDGET_SOURCE,
            "rounds_used": 0,
            "rounds_remaining": per_run,
            "runtime_override": False,
        }
    settlement = _settlement(engine, session_id)
    obligations = _obligations(engine, session_id)
    reasons = [str(code) for code in reason_codes if str(code)]
    return {
        "schema": SCHEMA,
        "session_id": str(session_id),
        "origin_run_generation": generation or UNKNOWN,
        "goal_id": identity["goal_id"],
        "task_id": identity["task_id"],
        "rounds_completed": _int_or_unknown(rounds),
        "reason_codes": reasons,
        "progress_evidence": dict(progress_evidence or {}),
        "round_budget": round_budget,
        "task_budget": task_budget,
        "tool_settlement": settlement,
        "obligations": obligations,
        "ingress": _ingress_facts(engine),
        "model_policy": _model_policy_facts(engine, sess),
        "overload": (
            dict(overload_facts)
            if isinstance(overload_facts, dict)
            else {"status": "absent", "reason": "not_provided"}
        ),
        "autonomy": autonomy_block,
        "truncation": (
            dict(truncation_facts)
            if isinstance(truncation_facts, dict)
            else {"status": "absent", "reason": "not_provided"}
        ),
        "unfinished": {
            # 让出只发生在安全轮边界：无**未回执**的工具声明（已写 BLOCKED 回执的截断
            # 声明不是 pending，但仍是真实未完成工作，接续只恢复未完成部分）。
            "pending_tool_declarations": 0,
            "blocked_tool_declarations": (
                _int_or_unknown(truncation_facts.get("declared_count"))
                if isinstance(truncation_facts, dict)
                and str(truncation_facts.get("status") or "") == "known"
                else 0
            ),
            "blocked_receipts_durable": (
                truncation_facts.get("blocked_receipts_durable", UNKNOWN)
                if isinstance(truncation_facts, dict)
                else UNKNOWN
            ),
            "truncated_remainder": bool(
                isinstance(truncation_facts, dict)
                and str(truncation_facts.get("status") or "") == "known"
            ),
            "note": "continuation resumes the unfinished remainder only",
        },
        "continuation": {
            "requires_new_generation": True,
            "requires_original_budget": True,
            "requires_settled_side_effects": True,
            # D 侧不自动接续：必须由现有队列/受管入口签发可核验凭据（普通新用户消息不带）。
            "requires_continuation_claim": True,
            "auto_attach_authorized": False,
            "idempotency_key": _idempotency_key(session_id, generation, rounds, reasons),
        },
        "created_at": float(now if now is not None else time.time()),
    }


def yield_allowed(engine: Any, session_id: str) -> tuple[bool, str]:
    """子任务闸：仍有未结算 obligation 时不得让出（必须先结算或正式移交）。"""

    obligations = _obligations(engine, session_id)
    if obligations.get("status") != "known":
        return False, "obligations_unknown"
    if int(obligations.get("outstanding") or 0) > 0:
        return False, "outstanding_obligations"
    return True, ""


def yield_allowed_autonomy(engine: Any, session_id: str) -> tuple[bool, str]:
    """自主授权闸：obligation 事实必须可读；未结算项随交接**正式移交**给接续方。

    仅在用户签发的 Autonomous Mandate 交接上使用：未结算子任务身份写入交接事实，
    接续 run 必须先收集其结果（不重放、不新建）。事实不可读仍拒绝。
    """

    obligations = _obligations(engine, session_id)
    if obligations.get("status") != "known":
        return False, "obligations_unknown"
    return True, ""


def record_yield_handoff(
    engine: Any,
    *,
    session_id: str,
    rounds: Any,
    reason_codes: list[str],
    progress_evidence: dict[str, Any] | None = None,
    sess: Any = None,
    now: float | None = None,
    overload_facts: dict[str, Any] | None = None,
    truncation_facts: dict[str, Any] | None = None,
    autonomy_facts: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """持久化让出交接事实；``persisted=False`` 时调用方不得宣称可让出/可接续。"""

    payload = build_yield_handoff(
        engine,
        session_id=session_id,
        autonomy_facts=autonomy_facts,
        rounds=rounds,
        reason_codes=reason_codes,
        progress_evidence=progress_evidence,
        sess=sess,
        now=now,
        overload_facts=overload_facts,
        truncation_facts=truncation_facts,
    )
    # V12-D8：截断/过载交接事实不权威即拒绝写盘（不宣称可接续、不留半权威事实）。
    facts_problem = _handoff_facts_problem(payload)
    if facts_problem:
        return {
            "event_type": EVENT_TYPE,
            "persisted": False,
            "seq": None,
            "idempotency_key": payload["continuation"]["idempotency_key"],
            "side_effects_settled": False,
            "refused": facts_problem,
            "payload": payload,
        }
    # 旧 writer 隔离：本代次若已被更新代次接续，不得再写交接事实（不重复结算）。
    superseded = _superseded_writer(
        engine, str(session_id), str(payload.get("origin_run_generation") or "")
    )
    if superseded:
        return {
            "event_type": EVENT_TYPE,
            "persisted": False,
            "seq": None,
            "idempotency_key": payload["continuation"]["idempotency_key"],
            "side_effects_settled": False,
            "refused": superseded,
            "payload": payload,
        }
    event = None
    try:
        event = engine._event_append(str(session_id), EVENT_TYPE, payload)
    except Exception:  # noqa: BLE001 — 写入异常即未持久化
        event = None
    persisted = event is not None
    settlement = payload.get("tool_settlement") or {}
    side_effects_settled = bool(
        settlement.get("status") == "known"
        and not settlement.get("unsettled")
        and not settlement.get("pending_receipt_recovery")
    )
    return {
        "event_type": EVENT_TYPE,
        "persisted": persisted,
        "seq": int(getattr(event, "seq", 0) or 0) if persisted else None,
        "idempotency_key": payload["continuation"]["idempotency_key"],
        "side_effects_settled": side_effects_settled,
        "payload": payload,
    }


def _event_type(event: Any) -> str:
    return str(getattr(event, "type", "") or "")


def _is_yield_event(event: Any) -> bool:
    return _event_type(event) in {
        EVENT_TYPE,
        CONTINUATION_EVENT,
        ISSUED_EVENT,
        REVOKED_EVENT,
    }


def scan_yield_handoffs(event_store: Any, session_id: str) -> dict[str, Any]:
    """只读扫描本会话的让出/接续事实；读不到即 unknown（调用方 fail-closed）。"""

    out: dict[str, Any] = {
        "status": "unknown",
        "reason": "",
        "handoffs": [],
        "continuations": [],
        "claims": [],
        "revocations": [],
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
            # 同上：``callable()`` 收窄后显式 Any 承接真实事件序列。
            raw_events: Any = reader(session_id, _is_yield_event)
            events = list(raw_events or [])
        else:
            events = [e for e in (event_store.read(session_id) or []) if _is_yield_event(e)]
    except Exception as exc:  # noqa: BLE001 — 读不到即不可判定
        out["reason"] = f"event_read_failed:{type(exc).__name__}"
        return out
    if int(getattr(event_store, "last_read_skipped", 0) or 0) > 0:
        out["reason"] = "event_stream_has_skipped_lines"
        return out
    for event in events:
        seq = int(getattr(event, "seq", 0) or 0)
        payload = getattr(event, "payload", None) or {}
        if not isinstance(payload, dict):
            continue
        row = {"seq": seq, "payload": payload}
        if _event_type(event) == EVENT_TYPE:
            out["handoffs"].append(row)
        elif _event_type(event) == CONTINUATION_EVENT:
            out["continuations"].append(row)
        elif _event_type(event) == ISSUED_EVENT:
            out["claims"].append(row)
        else:
            out["revocations"].append(row)
    out["handoffs"].sort(key=lambda r: r["seq"])
    out["continuations"].sort(key=lambda r: r["seq"])
    out["claims"].sort(key=lambda r: r["seq"])
    out["revocations"].sort(key=lambda r: r["seq"])
    out["status"] = "known"
    return out


def _budget_revoked(task_budget: Any) -> bool:
    if not isinstance(task_budget, dict):
        return False
    if str(task_budget.get("status") or "") != "known":
        return False
    phase = str(task_budget.get("phase") or "").lower()
    if phase in _REVOKED_BUDGET_PHASES:
        return True
    return bool(str(task_budget.get("stop_reason") or ""))


def _autonomy_store(engine: Any) -> Any:
    audit_dir = str(getattr(getattr(engine, "corrections", None), "audit_dir", "") or "")
    if not audit_dir:
        return None
    from llm_loop.core.autonomy_mandate import AutonomyMandateStore

    return AutonomyMandateStore(audit_dir)


def _autonomy_mandate_live(
    engine: Any, session_id: str, block: dict[str, Any]
) -> dict[str, Any]:
    """当前授权事实复核（只读）：不存在/跨会话/跨 Goal/非 active 一律拒绝。"""

    store = _autonomy_store(engine)
    if store is None:
        return {"ok": False, "reason": "autonomy_mandate_store_unavailable"}
    try:
        record = store.get(str(block.get("mandate_id") or ""))
    except Exception:  # noqa: BLE001 — 账本不可读即不得接续
        return {"ok": False, "reason": "autonomy_mandate_unreadable"}
    if (
        record is None
        or str(record.get("session_id") or "") != str(session_id)
        or str(record.get("goal_id") or "") != str(block.get("goal_id") or "")
    ):
        return {"ok": False, "reason": "autonomy_mandate_identity_mismatch"}
    from llm_loop.core.autonomy_mandate import effective_status

    if effective_status(record) != "active":
        return {"ok": False, "reason": "autonomy_mandate_inactive"}
    return {"ok": True}


def _autonomy_mandate_consume(
    engine: Any, session_id: str, payload: dict[str, Any], block: dict[str, Any]
) -> dict[str, Any]:
    """消费一次接续 run（按交接幂等键幂等，不重复计数）。"""

    live = _autonomy_mandate_live(engine, session_id, block)
    if not live.get("ok"):
        return live
    store = _autonomy_store(engine)
    key = str((payload.get("continuation") or {}).get("idempotency_key") or "")
    try:
        store.consume_run(str(block.get("mandate_id") or ""), handoff_key=key)
    except Exception:  # noqa: BLE001 — 消费失败即不接续
        return {"ok": False, "reason": "autonomy_mandate_consume_failed"}
    return {"ok": True}


def attach_pending_yield(
    engine: Any,
    session_id: str,
    *,
    current_generation: str | None = None,
    claim: Any = None,
    dispatch_model: Any = None,
    current_operation_id: str = "",
    claim_source: str = UNKNOWN,
    now: float | None = None,
    sess: Any = None,
    defer_commit: bool = False,
) -> dict[str, Any]:
    """新 generation 幂等接续最近一次让出交接；任何不确定一律不接续（fail-closed）.

    硬门（全部满足才接续）：交接事实可读；新旧 generation 可读且不同；同一 handoff 未被
    接续（首写者权威）；**接续凭据经 durable 签发事实验真**（普通新用户消息无凭据 → 不
    接续；user_metadata 自述不构成信任）；原/当前 ingress 通道一致；**当前**任务预算可读、
    未撤销、身份一致且数值剩余不刷新；副作用与 obligations 已结算；无未回执工具声明；
    模型策略不变；原轮次预算扣除已用轮次后仍有余量（有限预算耗尽不得靠新 run 刷新）。
    """

    generation = str(current_generation if current_generation is not None else _current_generation())
    scan = scan_yield_handoffs(getattr(engine, "_event_store", None), str(session_id))
    if scan.get("status") != "known":
        return {"attached": False, "reason": "handoff_facts_unavailable", "detail": scan.get("reason")}
    handoffs = scan.get("handoffs") or []
    if not handoffs:
        return {"attached": False, "reason": "no_pending_handoff"}
    handoff = handoffs[-1]
    handoff_seq = int(handoff["seq"])
    payload = handoff["payload"]
    origin_generation = str(payload.get("origin_run_generation") or "")

    if not generation or generation == UNKNOWN:
        return {"attached": False, "reason": "generation_unknown", "handoff_seq": handoff_seq}
    if not origin_generation or origin_generation == UNKNOWN:
        return {"attached": False, "reason": "origin_generation_unknown", "handoff_seq": handoff_seq}
    if origin_generation == generation:
        # 旧 generation 不得继续写入或重复结算。
        return {"attached": False, "reason": "same_generation_refused", "handoff_seq": handoff_seq}

    continuations = list(scan.get("continuations") or [])
    # 幂等：同一 handoff 已接续（首写者权威）→ 不重复结算、不重复扣预算。
    existing = _authoritative_continuation(continuations, handoff_seq)
    if existing is not None:
        return {
            "attached": False,
            "reason": "already_attached",
            "idempotent": True,
            "handoff_seq": handoff_seq,
            "continuation_seq": int(existing.get("seq") or 0),
        }
    for row in continuations:
        cont = row.get("payload") or {}
        new_gen = str(cont.get("new_run_generation") or "")
        origin_gen = str(cont.get("origin_run_generation") or "")
        if new_gen == generation:
            # 一个 generation 只接续一次。
            return {
                "attached": False,
                "reason": "generation_already_attached",
                "handoff_seq": handoff_seq,
            }
        if origin_gen == generation and new_gen != generation:
            # 旧 writer 隔离：本代次已被更新代次接续，不得再接续/写入。
            return {"attached": False, "reason": "superseded_writer", "handoff_seq": handoff_seq}

    # 接续凭据：普通新用户消息不带凭据 → 绝不自动消费旧 handoff；出示凭据必须与本会话
    # durable 签发事实逐字段一致（无签发事实/撤销/过期/已消费/operation 不符一律拒绝）。
    claim_problem, claim_detail = _verify_presented_claim(
        claim,
        scan=scan,
        session_id=str(session_id),
        handoff_seq=handoff_seq,
        payload=payload,
        current_operation_id=str(current_operation_id or ""),
        now=now,
    )
    if claim_problem:
        return {
            "attached": False,
            "reason": claim_problem,
            "claim_detail": claim_detail,
            "handoff_seq": handoff_seq,
        }

    # 模型策略：接续不得静默换模型（原策略未知即 fail-closed）。
    policy_problem = _model_policy_problem(
        payload, dispatch_model, engine=engine, sess=sess
    )
    if policy_problem:
        return {"attached": False, "reason": policy_problem, "handoff_seq": handoff_seq}

    # 未完成工作：仍有未回执工具声明 → 不得自动接续（不得派发截断/未验证工具参数）。
    unfinished = payload.get("unfinished") if isinstance(payload.get("unfinished"), dict) else {}
    try:
        pending_declarations = int(unfinished.get("pending_tool_declarations") or 0)
    except (TypeError, ValueError):
        pending_declarations = -1
    if pending_declarations != 0:
        return {
            "attached": False,
            "reason": "unfinished_tool_declarations",
            "handoff_seq": handoff_seq,
        }

    # 原/当前 ingress 通道必须一致（凭据通道 = 原通道 = 本 run 通道）。
    original_ingress = payload.get("ingress")
    if (
        not isinstance(original_ingress, dict)
        or str(original_ingress.get("status") or "") != "known"
    ):
        return {"attached": False, "reason": "original_ingress_unknown", "handoff_seq": handoff_seq}
    original_channel = str(original_ingress.get("channel") or "")
    current_ingress = _ingress_facts(engine)
    current_channel = str(current_ingress.get("channel") or "")
    if str(current_ingress.get("status") or "") != "known" or not current_channel:
        return {"attached": False, "reason": "current_ingress_missing", "handoff_seq": handoff_seq}
    claim_channel = str((claim or {}).get("ingress_channel") or "")
    if (
        not original_channel
        or claim_channel != original_channel
        or current_channel != original_channel
    ):
        return {"attached": False, "reason": "ingress_channel_mismatch", "handoff_seq": handoff_seq}

    cancel = _cancel_reason(engine, str(session_id))
    if cancel:
        # 取消/撤销不复活（取消原因不可读同样拒绝自动接续）。
        return {
            "attached": False,
            "reason": "run_cancelled" if cancel != UNKNOWN else "cancel_facts_unknown",
            "handoff_seq": handoff_seq,
        }

    if _budget_revoked(payload.get("task_budget")):
        return {"attached": False, "reason": "budget_revoked", "handoff_seq": handoff_seq}
    # **当前**授权/预算实时核验（不以 handoff 旧快照代替）。
    live_budget = _live_task_budget()
    if str(live_budget.get("status") or "") == "unknown":
        return {"attached": False, "reason": "current_budget_unknown", "handoff_seq": handoff_seq}
    if _budget_revoked(live_budget):
        return {"attached": False, "reason": "budget_revoked", "handoff_seq": handoff_seq}
    # 任务预算适用项的**原剩余**恢复：身份一致、修订不回退、数值剩余不刷新。
    budget_restored, budget_restore_reason, budget_restore_facts = _task_budget_restoration(
        payload.get("task_budget"), live_budget
    )
    if not budget_restored:
        return {
            "attached": False,
            "reason": budget_restore_reason,
            "handoff_seq": handoff_seq,
        }

    settlement = _settlement(engine, str(session_id))
    if settlement.get("status") != "known":
        return {"attached": False, "reason": "side_effects_unknown", "handoff_seq": handoff_seq}
    if settlement.get("unsettled") or settlement.get("pending_receipt_recovery"):
        return {"attached": False, "reason": "unsettled_side_effects", "handoff_seq": handoff_seq}

    obligations = _obligations(engine, str(session_id))
    if obligations.get("status") != "known":
        return {"attached": False, "reason": "outstanding_obligations", "handoff_seq": handoff_seq}
    early_autonomy = payload.get("autonomy") if isinstance(payload.get("autonomy"), dict) else {}
    autonomy_outstanding_allowed = (
        str(early_autonomy.get("status") or "") == "known"
        and REASON_GOAL_UNFINISHED in {str(c) for c in (payload.get("reason_codes") or [])}
    )
    if int(obligations.get("outstanding") or 0) > 0 and not autonomy_outstanding_allowed:
        return {"attached": False, "reason": "outstanding_obligations", "handoff_seq": handoff_seq}

    # ── V12-D8：过载 / 已结算截断的权威事实复核（缺失键=旧交接事实，不适用）──
    overload_block = payload.get("overload") if isinstance(payload.get("overload"), dict) else None
    overload_facts: dict[str, Any] = {}
    if overload_block is not None:
        overload_status = str(overload_block.get("status") or "")
        if overload_status not in {"known", "absent"}:
            return {
                "attached": False,
                "reason": "continuation_overload_facts_unknown",
                "handoff_seq": handoff_seq,
            }
        if overload_status == "known":
            live_overload = overload_continuation_facts(engine, str(session_id))
            if str(live_overload.get("status") or "") != "known":
                return {
                    "attached": False,
                    "reason": "continuation_overload_fact_unavailable",
                    "handoff_seq": handoff_seq,
                }
            if int(live_overload.get("fact_seq") or -1) != int(overload_block.get("fact_seq") or -2):
                return {
                    "attached": False,
                    "reason": "continuation_overload_fact_changed",
                    "handoff_seq": handoff_seq,
                }
            if str(live_overload.get("run_generation") or "") != str(
                overload_block.get("run_generation") or ""
            ):
                return {
                    "attached": False,
                    "reason": "continuation_overload_generation_mismatch",
                    "handoff_seq": handoff_seq,
                }
            if live_overload.get("auto_recoverable") is not True:
                return {
                    "attached": False,
                    "reason": "continuation_overload_not_recoverable",
                    "handoff_seq": handoff_seq,
                }
            overload_facts = dict(overload_block)
            overload_facts["reverified"] = True

    truncation_block = (
        payload.get("truncation") if isinstance(payload.get("truncation"), dict) else None
    )
    truncation_facts: dict[str, Any] = {}
    if truncation_block is not None:
        truncation_status = str(truncation_block.get("status") or "")
        if truncation_status not in {"known", "absent"}:
            return {
                "attached": False,
                "reason": "continuation_truncation_facts_unknown",
                "handoff_seq": handoff_seq,
            }
        if truncation_status == "known":
            # V12-D9：交接里的截断事实必须绑定**原 generation**（跨代事实一律拒绝）。
            block_generation = str(truncation_block.get("run_generation") or "")
            if not block_generation or block_generation == UNKNOWN:
                return {
                    "attached": False,
                    "reason": "continuation_truncation_generation_unknown",
                    "handoff_seq": handoff_seq,
                }
            if block_generation != origin_generation:
                return {
                    "attached": False,
                    "reason": "continuation_truncation_generation_mismatch",
                    "handoff_seq": handoff_seq,
                }
            if not (
                truncation_block.get("readback_verified") is True
                and truncation_block.get("executed") is False
                and truncation_block.get("blocked_receipts_durable") is True
                and str(truncation_block.get("partial_sha256") or "")
                and str(truncation_block.get("artifact_ref") or "")
            ):
                return {
                    "attached": False,
                    "reason": "continuation_truncation_facts_invalid",
                    "handoff_seq": handoff_seq,
                }
            # 复核**当前** durable 事实：按原 generation 取，序号/精确源引用必须与交接一致
            # （事实被替换、跨代、或旧格式无绑定 → 一律拒绝）。
            live_truncation = truncation_continuation_facts(
                engine, str(session_id), generation=origin_generation
            )
            if str(live_truncation.get("status") or "") != "known":
                return {
                    "attached": False,
                    "reason": "continuation_truncation_fact_unavailable",
                    "detail": str(live_truncation.get("reason") or ""),
                    "handoff_seq": handoff_seq,
                }
            try:
                block_fact_seq = int(truncation_block.get("fact_seq"))
            except (TypeError, ValueError):
                return {
                    "attached": False,
                    "reason": "continuation_truncation_facts_invalid",
                    "handoff_seq": handoff_seq,
                }
            if int(live_truncation.get("fact_seq") or -1) != block_fact_seq:
                return {
                    "attached": False,
                    "reason": "continuation_truncation_fact_changed",
                    "handoff_seq": handoff_seq,
                }
            if (
                str(live_truncation.get("partial_sha256") or "")
                != str(truncation_block.get("partial_sha256") or "")
                or str(live_truncation.get("artifact_ref") or "")
                != str(truncation_block.get("artifact_ref") or "")
                or live_truncation.get("readback_verified") is not True
                or live_truncation.get("executed") is not False
            ):
                return {
                    "attached": False,
                    "reason": "continuation_truncation_fact_changed",
                    "handoff_seq": handoff_seq,
                }
            # 精确完整源**新鲜回读**（以复核后的 live 事实为准；跨重启/跨进程仍逐字节一致）。
            source_ok, source_reason, source_detail = verify_partial_source(
                engine, str(session_id), live_truncation
            )
            if not source_ok:
                return {
                    "attached": False,
                    "reason": source_reason,
                    "detail": source_detail,
                    "handoff_seq": handoff_seq,
                }
            # 截断声明必须**逐条证明未执行**（BLOCKED 回执）；未知副作用一律 HOLD。
            declared: Any = live_truncation.get("declared_count")
            try:
                declared_count = int(declared)
            except (TypeError, ValueError):
                return {
                    "attached": False,
                    "reason": "continuation_truncation_facts_invalid",
                    "handoff_seq": handoff_seq,
                }
            declared_tool_names_raw: Any = live_truncation.get("declared_tool_names")
            blocked_count, blocked_reason = _blocked_receipt_count(
                engine,
                str(session_id),
                declared_round=live_truncation.get("round"),
                declared_tool_names=tuple(
                    str(x)
                    for x in (
                        declared_tool_names_raw
                        if isinstance(declared_tool_names_raw, list)
                        else []
                    )
                ),
            )
            if blocked_count is None:
                return {
                    "attached": False,
                    "reason": "continuation_blocked_receipts_unverifiable",
                    "detail": blocked_reason,
                    "handoff_seq": handoff_seq,
                }
            if int(blocked_count) < declared_count:
                return {
                    "attached": False,
                    "reason": "continuation_blocked_receipts_incomplete",
                    "detail": f"blocked={blocked_count};declared={declared_count}",
                    "handoff_seq": handoff_seq,
                }
            truncation_facts = dict(live_truncation)
            truncation_facts["fresh_readback"] = source_reason
            truncation_facts["fresh_readback_detail"] = source_detail
            truncation_facts["blocked_receipt_count"] = int(blocked_count)
            truncation_facts["blocked_receipts_durable"] = True
            # 未完成工作以**复核后**的权威事实为准（不沿用交接快照里的旧计数）。
            unfinished = dict(unfinished)
            unfinished["blocked_tool_declarations"] = declared_count
            unfinished["blocked_receipt_count"] = int(blocked_count)
            unfinished["truncated_remainder"] = True

    # 原轮次预算**扣除已用轮次**；有限预算耗尽不得靠新 run 自动刷新。
    try:
        current_limit = engine._runtime_max_iterations()
    except Exception:  # noqa: BLE001 — 当前授权预算不可读即不得接续
        return {
            "attached": False,
            "reason": "current_round_budget_unknown",
            "handoff_seq": handoff_seq,
        }
    budget_ok, effective_limit, budget_reason, remaining = _continuation_round_budget(
        payload, current_limit=current_limit
    )
    if not budget_ok:
        return {"attached": False, "reason": budget_reason, "handoff_seq": handoff_seq}
    autonomy_raw = payload.get("autonomy")
    autonomy_block: dict[str, Any] = autonomy_raw if isinstance(autonomy_raw, dict) else {}
    if str(autonomy_block.get("status") or "") == "known":
        # 自主授权必须**此刻**仍有效（撤销/过期/耗尽/熔断一律不接续）。
        live = _autonomy_mandate_live(engine, str(session_id), autonomy_block)
        if not live.get("ok"):
            return {
                "attached": False,
                "reason": str(live.get("reason") or "autonomy_mandate_inactive"),
                "handoff_seq": handoff_seq,
            }

    continuation_payload = {
        "schema": CONTINUATION_SCHEMA,
        "session_id": str(session_id),
        "handoff_seq": handoff_seq,
        "handoff_idempotency_key": str(
            (payload.get("continuation") or {}).get("idempotency_key") or ""
        ),
        "origin_run_generation": origin_generation,
        "new_run_generation": generation,
        "goal_id": _str_or_unknown(payload.get("goal_id")),
        "task_id": _str_or_unknown(payload.get("task_id")),
        "original_round_budget": payload.get("round_budget"),
        "original_task_budget": payload.get("task_budget"),
        "current_task_budget": live_budget,
        "effective_round_budget": effective_limit,
        "rounds_deducted": _int_or_unknown(payload.get("rounds_completed")),
        "original_rounds_remaining": remaining if remaining is not None else UNKNOWN,
        "budget_resolution": budget_reason,
        "ingress": {"original": original_ingress, "current": current_ingress},
        "claim_id": str((claim or {}).get("claim_id") or ""),
        "claim_issuer": str((claim or {}).get("issuer") or ""),
        "operation_id": str((claim or {}).get("operation_id") or ""),
        "claim_source": str(claim_source or UNKNOWN),
        "model_policy": payload.get("model_policy"),
        "dispatch_model": str(dispatch_model or ""),
        "unfinished": dict(unfinished),
        "overload": overload_facts,
        "truncation": truncation_facts,
        "autonomy": dict(autonomy_block),
        "pending_obligations": list(obligations.get("ids") or []),
        "progress_evidence": dict(payload.get("progress_evidence") or {}),
        "task_budget_restoration": {
            "resolution": budget_restore_reason,
            **budget_restore_facts,
        },
        "budget_reset_allowed": False,
        "resumes_unfinished_only": True,
        "evidence_refs": {
            "settled_refs": list(settlement.get("settled_refs") or [])[:SETTLED_REF_LIMIT],
            "refs_truncated": bool(settlement.get("refs_truncated")),
            "stream_last_seq": settlement.get("stream_last_seq", UNKNOWN),
        },
        "attached_at": time.time(),
    }
    deferred_out: dict[str, Any] = {
        "attached": True,
        "deferred": True,
        "handoff_seq": handoff_seq,
        "origin_run_generation": origin_generation,
        "new_run_generation": generation,
        "effective_round_budget": effective_limit,
        "payload": continuation_payload,
        "commit_context": {
            "payload": payload,
            "unfinished": dict(unfinished),
            "overload_facts": overload_facts,
            "truncation_facts": truncation_facts,
            "budget_reason": budget_reason,
            "effective_limit": effective_limit,
            "origin_generation": origin_generation,
            "generation": generation,
        },
    }
    if defer_commit:
        # 两阶段接续第一阶段：预检全部通过但**零副作用**——不写消费性接续事实、不落预算。
        # 调用方必须在会话加载后的强制复核通过后才调用 ``commit_pending_yield``。
        return deferred_out
    return commit_pending_yield(engine, str(session_id), deferred=deferred_out)


def commit_pending_yield(
    engine: Any,
    session_id: str,
    *,
    deferred: dict[str, Any],
) -> dict[str, Any]:
    """两阶段接续第二阶段：复核通过后才写**消费性**接续事实并把预算落到本 run.

    与原 ``attach_pending_yield`` 尾部**同一段逻辑**（默认路径逐字等价）：写
    ``run.yield_continuation`` 事件 → 首写者 CAS 复核 → 预算/接续事实落到本 run 桶。
    任何不确定一律 ``attached=False``（fail-closed；调用方按携带凭据 HOLD）。
    """

    ctx = deferred if isinstance(deferred, dict) else {}
    if not bool(ctx.get("deferred")):
        return {"attached": False, "reason": "commit_context_invalid"}
    handoff_seq = int(ctx.get("handoff_seq") or 0)
    continuation_payload = ctx.get("payload")
    commit_ctx = ctx.get("commit_context")
    if not isinstance(continuation_payload, dict) or not isinstance(commit_ctx, dict):
        return {
            "attached": False,
            "reason": "commit_context_invalid",
            "handoff_seq": handoff_seq,
        }
    raw_payload = commit_ctx.get("payload")
    payload: dict[str, Any] = raw_payload if isinstance(raw_payload, dict) else {}
    raw_unfinished = commit_ctx.get("unfinished")
    unfinished: dict[str, Any] = raw_unfinished if isinstance(raw_unfinished, dict) else {}
    overload_facts = (
        commit_ctx.get("overload_facts")
        if isinstance(commit_ctx.get("overload_facts"), dict)
        else {}
    )
    truncation_facts = (
        commit_ctx.get("truncation_facts")
        if isinstance(commit_ctx.get("truncation_facts"), dict)
        else {}
    )
    budget_reason = str(commit_ctx.get("budget_reason") or "")
    effective_limit = commit_ctx.get("effective_limit")
    origin_generation = str(commit_ctx.get("origin_generation") or "")
    generation = str(commit_ctx.get("generation") or "")

    event = None
    try:
        event = engine._event_append(str(session_id), CONTINUATION_EVENT, continuation_payload)
    except Exception:  # noqa: BLE001 — 写入异常即未持久化
        event = None
    if event is None:
        return {"attached": False, "reason": "continuation_not_durable", "handoff_seq": handoff_seq}

    # 首写者复核（CAS）：并发接续时 seq 最小者权威，输家不生效（不设预算、不结算）。
    our_seq = int(getattr(event, "seq", 0) or 0)
    verify = scan_yield_handoffs(getattr(engine, "_event_store", None), str(session_id))
    if str(verify.get("status") or "") != "known":
        return {
            "attached": False,
            "reason": "continuation_verify_unavailable",
            "handoff_seq": handoff_seq,
            "continuation_seq": our_seq,
        }
    winner = _authoritative_continuation(list(verify.get("continuations") or []), handoff_seq)
    if winner is None or int(winner.get("seq") or 0) != our_seq:
        return {
            "attached": False,
            "reason": "attach_lost_race",
            "handoff_seq": handoff_seq,
            "continuation_seq": our_seq,
        }

    raw_commit_payload = commit_ctx.get("payload")
    commit_payload: dict[str, Any] = (
        raw_commit_payload if isinstance(raw_commit_payload, dict) else {}
    )
    autonomy_raw = commit_payload.get("autonomy")
    autonomy_block: dict[str, Any] = autonomy_raw if isinstance(autonomy_raw, dict) else {}
    if str(autonomy_block.get("status") or "") == "known":
        # 消费一次授权（按交接幂等键幂等）；失败即不接续（fail-closed）。
        consumed = _autonomy_mandate_consume(
            engine, str(session_id), commit_payload, autonomy_block
        )
        if not consumed.get("ok"):
            return {
                "attached": False,
                "reason": str(consumed.get("reason") or "autonomy_mandate_inactive"),
                "handoff_seq": handoff_seq,
                "continuation_seq": our_seq,
            }
    # 预算必须真正落到本 run（否则等于刷新预算）→ 写不回即不接续（fail-closed）。
    try:
        bucket = engine._run_state()
        bucket.continuation_round_budget_set = True
        bucket.continuation_round_budget = effective_limit
        # V12-D-03：承接"已结算输出预算耗尽"交接的 run 必须在首个请求前给出可证明的 wire
        # 变化（降档），否则退避（零 provider 请求）；只作用于本 run。
        bucket.output_budget_recovery_pending = (
            str((truncation_facts or {}).get("scope") or "") == "output_budget_exhausted"
        )
        bucket.output_budget_recovery_effort = None
        bucket.yield_continuation = {
            "handoff_seq": handoff_seq,
            "origin_run_generation": origin_generation,
            "new_run_generation": generation,
            "goal_id": continuation_payload["goal_id"],
            "task_id": continuation_payload["task_id"],
            "original_round_budget": payload.get("round_budget"),
            "original_task_budget": payload.get("task_budget"),
            "effective_round_budget": effective_limit,
            "rounds_deducted": continuation_payload["rounds_deducted"],
            "budget_resolution": budget_reason,
            "claim_issuer": continuation_payload["claim_issuer"],
            "claim_id": continuation_payload["claim_id"],
            "operation_id": continuation_payload["operation_id"],
            "claim_source": continuation_payload["claim_source"],
            "model_policy": payload.get("model_policy"),
            "dispatch_model": continuation_payload["dispatch_model"],
            "unfinished": dict(unfinished),
            "overload": overload_facts,
            "truncation": truncation_facts,
            "progress_evidence": dict(payload.get("progress_evidence") or {}),
            "task_budget_restoration": continuation_payload["task_budget_restoration"],
            "reason_codes": list(payload.get("reason_codes") or []),
        }
    except Exception:  # noqa: BLE001 — 预算未落到本 run 即不得宣称接续
        with contextlib.suppress(Exception):
            engine._record_action(
                "run.yield", "continuation_budget_not_applied", f"handoff_seq={handoff_seq}"
            )
        return {
            "attached": False,
            "reason": "continuation_budget_not_applied",
            "handoff_seq": handoff_seq,
            "continuation_seq": our_seq,
        }
    return {
        "attached": True,
        "handoff_seq": handoff_seq,
        "continuation_seq": our_seq,
        "origin_run_generation": origin_generation,
        "new_run_generation": generation,
        "effective_round_budget": effective_limit,
        "payload": continuation_payload,
    }
