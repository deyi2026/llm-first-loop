"""L01.2（v1.2 §11.2）: 轮级机械进展事实与有界保护判定.

程序只读机械事实，**不**解释任务语义、不注入任何 system/user 提示、不新增模型自我审批：

- 已提交工具回执增量（ToolExecutionJournal 单调计数）与 Goal/Task frontier 变化 = 真实新证据；
- 异步 obligation 未结算 / 外部等待（Job、审批、CI、合并槽）= **正常等待，不计无进展**；
- 既有 stagnation 观测（重复精确调用、连续空结果）与上下文占用比 = 既有熔断/退避事实；
- 持久化降级（写入失败/磁盘压力）= 资源压力，停止新增有副作用工作。

阈值默认复用 ``convergence_boundary`` 既有机械阈值（重复精确调用 3、连续空结果 2、
高上下文占用 0.8 且轮次 ≥6），可由显式配置覆盖并随回执记录来源；本模块不引入
"另一个任意硬停轮数"——判定只由进展事实驱动，正常等待永不触发。

观测源不可读时按 ``evidence_unknown`` 处理：**不**据此累计无进展（不以自身遥测故障
误停合法任务），调用方必须在回执中如实暴露该未知。
"""

from __future__ import annotations

import contextlib
import json
from dataclasses import dataclass, field
from typing import Any

UNKNOWN = "unknown"

# 与 convergence_boundary.evaluate_convergence_boundary 同源的机械阈值。
REPEATED_CALL_THRESHOLD = 3
EMPTY_SEARCH_THRESHOLD = 2
CONTEXT_PRESSURE_RATIO = 0.8
CONTEXT_PRESSURE_MIN_ROUNDS = 6
# 连续无新证据轮数：默认复用重复精确调用阈值（同一量级的机械边界，非轮数硬停）。
NO_EVIDENCE_ROUND_THRESHOLD = 3
# 持续资源压力需连续成立的轮数（避免单轮抖动即让出）。
SUSTAINED_PRESSURE_ROUNDS = 3

REASON_REPEATED_FAILURE = "repeated_failure"
REASON_NO_NEW_EVIDENCE = "no_new_evidence"
REASON_RESOURCE_PRESSURE = "resource_pressure"
# 未知/过期句柄：既不是可信等待（不得继续无限轮询），也不是"重复失败"（不得误归因）。
REASON_AWAITING_UNVERIFIED = "awaiting_unverified_handle"

# JobRegistry 终态；其余非终态（running / orphaned / 任何未知值）一律需逐条判定。
# abandoned = 人工处置终态（结果未知，不宣称完成/失败），不再是未验证在飞句柄。
_TERMINAL_JOB_STATES = frozenset({"completed", "failed", "killed", "abandoned"})

# 让出类 run 终态：run 在**安全轮边界**主动结束并写 durable 交接事实，
# 本会话已授权的独立长任务必须存活到接续方读取既有句柄/终态（不重放、不接管）。
# 显式取消 / 授权撤销 / 异常终态不在此集合内，仍按既有结构化并发规则级联取消。
#
# 只含 ``yield_bounded_protection``：该终态由 ``_yield_at_round_boundary_if_tripped``
# 在 ``yield_allowed`` 子任务闸通过后才产生，即**未结算 subagent obligation 已为零**，
# 因此跳过 cancel_session 不会留下"parent 非 completed 仍继续产生副作用"的 structured
# child（``tests/unit/test_subagent_async_engine.py`` 明确守护该不变量）。
# ``max_iterations`` **不**纳入：轮预算边界不保证 obligation 已结算，保留会破坏
# "parent 非 completed 退出必须级联 cancel" 的既有安全契约。
_JOB_PRESERVING_RUN_END_REASONS = frozenset({"yield_bounded_protection"})


def preserves_authorized_jobs_on_run_end(run_end_reason: Any) -> bool:
    """该 run 终态是否必须保留本会话已授权的在飞后台 job（不触发 cancel_session）。

    只覆盖 ``yield_bounded_protection``：此时无在飞工具执行、未结算 subagent obligation
    已为零、交接事实已落盘，接续方按 ``JobRegistry.reconcile`` 先读既有句柄/终态
    （``may_replay`` 恒 False）。显式取消走 ``runner.stop`` →
    ``registry.cancel_session(run_generation=...)``，与本谓词无关，因此**不放宽**任何
    取消/撤销语义；``max_iterations``/``cancelled``/异常终态仍按既有规则级联取消。
    """

    return str(run_end_reason or "") in _JOB_PRESERVING_RUN_END_REASONS


@dataclass(frozen=True)
class ProtectionThresholds:
    """有界保护阈值；``source`` 随回执落盘（builtin_default / 显式配置来源）。"""

    repeated_call: int = REPEATED_CALL_THRESHOLD
    empty_search: int = EMPTY_SEARCH_THRESHOLD
    no_evidence_rounds: int = NO_EVIDENCE_ROUND_THRESHOLD
    context_ratio: float = CONTEXT_PRESSURE_RATIO
    context_min_rounds: int = CONTEXT_PRESSURE_MIN_ROUNDS
    sustained_pressure_rounds: int = SUSTAINED_PRESSURE_ROUNDS
    source: str = "builtin_default"

    def as_dict(self) -> dict[str, Any]:
        return {
            "repeated_call": int(self.repeated_call),
            "empty_search": int(self.empty_search),
            "no_evidence_rounds": int(self.no_evidence_rounds),
            "context_ratio": float(self.context_ratio),
            "context_min_rounds": int(self.context_min_rounds),
            "sustained_pressure_rounds": int(self.sustained_pressure_rounds),
            "source": str(self.source),
        }


@dataclass(frozen=True)
class RoundProgressFacts:
    """单轮机械进展事实（只读采集，缺失一律 unknown/None，不伪造）。"""

    round: int = 0
    receipts_committed_total: int | None = None
    frontier_total: int | None = None
    frontier_open: int | None = None
    obligations_outstanding: int = 0
    awaiting_external: bool = False
    # 程序验证的外部等待（JobRegistry 本地句柄 + running + 未请求取消 + durable）。
    # 只由 ``collect_round_facts`` 从注册表事实导出，**不采信**模型自报或工具名。
    verified_external_waiting: int = 0
    # 存在但无法验证为"仍在运行"的句柄（orphaned / 已请求取消 / 非 durable / 未知非终态）。
    unverified_external_handles: int = 0
    # 未验证句柄的精确身份集合（程序事实；用于接续侧"同一句柄集连续让出"有界判据）。
    unverified_external_job_refs: tuple[str, ...] = ()
    # 本轮被派发调用的精确指纹所引用的 job_id（"当前等待对象"，程序事实）。
    current_call_job_refs: tuple[str, ...] = ()
    # 当前等待对象与已验证/未验证句柄的交集：只有它能抑制对应判据。
    matched_verified_external_waiting: int = 0
    matched_unverified_external_handles: int = 0
    external_wait_source: str = "none"
    external_job_refs: tuple[str, ...] = ()
    repeated_exact_call_count: int = 0
    # 本轮被派发调用与上一次**精确相同调用**的结果指纹未变（同一调用+同指纹 =
    # 无新信息）。由执行层结构化事实给出（ToolResult.result_fingerprint /
    # 执行层回执指纹），不采信模型自报、不按工具名豁免。
    duplicate_result_unchanged: bool = False
    # 本轮被派发的重复精确调用其如实状态为失败（failure/error/timeout/blocked/
    # unauthorized）。真实失败不得被新增失败回执抵消：失败回执不是进展证据。
    repeated_call_result_failed: bool = False
    consecutive_empty_searches: int = 0
    context_ratio: float | None = None
    persistence_degraded: bool = False
    thresholds: ProtectionThresholds = field(default_factory=ProtectionThresholds)


@dataclass(frozen=True)
class BoundedProtectionVerdict:
    """有界保护判定；``trip=True`` 时调用方应在安全轮边界让出并写交接事实。"""

    trip: bool = False
    reasons: tuple[str, ...] = ()
    waiting: bool = False
    new_evidence: bool = False
    evidence_unknown: bool = False
    no_evidence_rounds: int = 0
    pressure_rounds: int = 0
    evidence: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "trip": bool(self.trip),
            "reasons": list(self.reasons),
            "waiting": bool(self.waiting),
            "new_evidence": bool(self.new_evidence),
            "evidence_unknown": bool(self.evidence_unknown),
            "no_evidence_rounds": int(self.no_evidence_rounds),
            "pressure_rounds": int(self.pressure_rounds),
            "evidence": dict(self.evidence),
        }


def _int_or_none(value: Any) -> int | None:
    try:
        if value is None:
            return None
        return int(value)
    except (TypeError, ValueError):
        return None


def _float_or_none(value: Any) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def new_ledger() -> dict[str, Any]:
    """空账本（每 run 独立；不继承上一 run 的进展/压力连击）。"""

    return {
        "rounds_observed": 0,
        "last_receipts_total": None,
        "last_frontier_total": None,
        "last_frontier_open": None,
        "no_evidence_rounds": 0,
        "pressure_rounds": 0,
        "last_round": None,
    }


def advance_ledger(
    ledger: dict[str, Any] | None, facts: RoundProgressFacts
) -> tuple[BoundedProtectionVerdict, dict[str, Any]]:
    """纯函数：推进一轮账本并返回判定（不读引擎、不写盘）。"""

    state = dict(new_ledger())
    if isinstance(ledger, dict):
        state.update({k: v for k, v in ledger.items() if k in state})

    thresholds = facts.thresholds
    receipts_total = _int_or_none(facts.receipts_committed_total)
    frontier_total = _int_or_none(facts.frontier_total)
    frontier_open = _int_or_none(facts.frontier_open)

    prev_receipts = _int_or_none(state.get("last_receipts_total"))
    prev_total = _int_or_none(state.get("last_frontier_total"))
    prev_open = _int_or_none(state.get("last_frontier_open"))

    receipts_delta: int | None = None
    if receipts_total is not None and prev_receipts is not None:
        receipts_delta = max(0, receipts_total - prev_receipts)

    frontier_changed = False
    frontier_known = (
        frontier_total is not None
        and frontier_open is not None
        and prev_total is not None
        and prev_open is not None
    )
    if frontier_known:
        frontier_changed = (frontier_total != prev_total) or (frontier_open != prev_open)

    # 证据可判定性：回执计数与 frontier 至少一路可读且有基线，才可判定"本轮无新证据"。
    evidence_unknown = receipts_delta is None and not frontier_known
    new_evidence = bool((receipts_delta or 0) > 0 or frontier_changed)
    # 同一调用+同结果指纹：本轮回执是重复信息，不构成新证据。重复**成功**调用
    # 不是失败（不得记 repeated_failure）；真实无进展由既有 no_new_evidence
    # 有界机制承载，归因准确且不放宽任何阈值。
    duplicate_unchanged = bool(facts.duplicate_result_unchanged)
    effective_new_evidence = bool(new_evidence and not duplicate_unchanged)

    verified_waiting = int(facts.verified_external_waiting or 0)
    unverified_handles = int(facts.unverified_external_handles or 0)
    matched_verified = int(facts.matched_verified_external_waiting or 0)
    matched_unverified = int(facts.matched_unverified_external_handles or 0)
    # 只有"本轮被派发调用确实在等一个已验证 durable 运行中 job"才解释本轮无进展。
    # 无关的在飞 job（matched_verified == 0）**不得**掩盖真实重复失败。
    waiting = bool(
        facts.obligations_outstanding > 0
        or facts.awaiting_external
        or matched_verified > 0
    )
    # 本轮调用等的是无法验证的句柄：连击由过期/未知句柄解释，不得误记 repeated_failure，
    # 但仍触发有界保护（不放宽护栏）。
    stale_wait = matched_unverified > 0

    no_evidence_rounds = _int_or_none(state.get("no_evidence_rounds")) or 0
    pressure_rounds = _int_or_none(state.get("pressure_rounds")) or 0
    ratio = _float_or_none(facts.context_ratio)
    high_pressure = bool(
        ratio is not None
        and ratio >= thresholds.context_ratio
        and int(facts.round or 0) >= thresholds.context_min_rounds
    )

    if waiting:
        # 正常等待不是无进展：连击既不累加也不清零（保守保持）。
        pass
    else:
        if effective_new_evidence:
            no_evidence_rounds = 0
        elif not evidence_unknown:
            no_evidence_rounds += 1
    # 资源压力是硬事实：等待解释的是"无进展"，不解释"上下文/持久化资源耗尽"。
    # 因此压力连击**始终**累计，不被任何外部等待（含已验证匹配等待）抑制。
    pressure_rounds = pressure_rounds + 1 if high_pressure else 0

    reasons: list[str] = []
    if facts.persistence_degraded or (
        pressure_rounds >= thresholds.sustained_pressure_rounds
        and not effective_new_evidence
    ):
        reasons.append(REASON_RESOURCE_PRESSURE)
    if stale_wait:
        # 只有**本轮调用确实在等**这个无法验证的句柄才触发（matched_unverified > 0）。
        # 仅存在无关的 orphan/过期句柄时不得每轮无条件 trip：否则模型做别的任何工具
        # 调用都会被轮边界切断并自动接续（2026-12-23 会话 896a6dce 活锁实证）。
        # 未知/过期句柄仍既不得当作可信等待，也不得被当作"没有句柄"而漏报。
        reasons.append(REASON_AWAITING_UNVERIFIED)
    if not waiting and not stale_wait:
        if int(facts.repeated_exact_call_count or 0) >= thresholds.repeated_call and (
            # 真实失败：新增的失败回执不是进展证据，不得抵消重复失败。
            bool(facts.repeated_call_result_failed) or not new_evidence
        ):
            reasons.append(REASON_REPEATED_FAILURE)
        if (
            int(facts.consecutive_empty_searches or 0) >= thresholds.empty_search
            or no_evidence_rounds >= thresholds.no_evidence_rounds
        ):
            reasons.append(REASON_NO_NEW_EVIDENCE)

    next_state = {
        "rounds_observed": int(state.get("rounds_observed") or 0) + 1,
        "last_receipts_total": receipts_total,
        "last_frontier_total": frontier_total,
        "last_frontier_open": frontier_open,
        "no_evidence_rounds": int(no_evidence_rounds),
        "pressure_rounds": int(pressure_rounds),
        "last_round": int(facts.round or 0),
    }

    evidence = {
        "round": int(facts.round or 0),
        "receipts_delta": receipts_delta if receipts_delta is not None else UNKNOWN,
        "frontier_changed": bool(frontier_changed),
        "frontier_total": frontier_total if frontier_total is not None else UNKNOWN,
        "frontier_open": frontier_open if frontier_open is not None else UNKNOWN,
        "obligations_outstanding": int(facts.obligations_outstanding or 0),
        "awaiting_external": bool(facts.awaiting_external),
        "verified_external_waiting": verified_waiting,
        "unverified_external_handles": unverified_handles,
        "unverified_external_job_refs": [
            str(ref) for ref in (facts.unverified_external_job_refs or ())
        ],
        "matched_verified_external_waiting": matched_verified,
        "matched_unverified_external_handles": matched_unverified,
        "current_call_job_refs": [str(ref) for ref in (facts.current_call_job_refs or ())],
        "stale_wait": bool(stale_wait),
        "external_wait_source": str(facts.external_wait_source or "none"),
        "external_job_refs": [str(ref) for ref in (facts.external_job_refs or ())],
        "repeated_exact_call_count": int(facts.repeated_exact_call_count or 0),
        "duplicate_result_unchanged": bool(duplicate_unchanged),
        "repeated_call_result_failed": bool(facts.repeated_call_result_failed),
        "consecutive_empty_searches": int(facts.consecutive_empty_searches or 0),
        "context_ratio": ratio if ratio is not None else UNKNOWN,
        "persistence_degraded": bool(facts.persistence_degraded),
        "thresholds": thresholds.as_dict(),
    }

    verdict = BoundedProtectionVerdict(
        trip=bool(reasons),
        reasons=tuple(reasons),
        waiting=waiting,
        new_evidence=new_evidence,
        evidence_unknown=evidence_unknown,
        no_evidence_rounds=int(no_evidence_rounds),
        pressure_rounds=int(pressure_rounds),
        evidence=evidence,
    )
    return verdict, next_state


def _journal_receipt_total(engine: Any) -> int | None:
    """run 级单调"新证据"计数（events.py 回执提交漏斗维护；每 run 归零）.

    不使用 ``ToolExecutionJournal.receipt_commit_count``：该计数是**实例**级，而
    ``_tool_execution_journal()`` 每次调用新建实例，跨轮不可比。
    """

    try:
        bucket = engine._run_state()
    except Exception:  # noqa: BLE001 — 无活跃 run 桶
        return None
    value = getattr(bucket, "round_progress_receipts", None)
    return _int_or_none(value)


def _frontier_counts(engine: Any, session_id: str) -> tuple[int | None, int | None]:
    try:
        total, open_count = engine._tool_cycle._goal_frontier_counts(session_id)
        return _int_or_none(total), _int_or_none(open_count)
    except Exception:  # noqa: BLE001 — 可选观测 fail-open
        return None, None


def _obligations(engine: Any, session_id: str) -> int | None:
    try:
        rows = engine.registry.async_obligations(session_id)
        return len(rows or ())
    except Exception:  # noqa: BLE001 — 生命周期源 fail-open
        return None


def _external_job_classification(
    session_id: str,
) -> tuple[frozenset[str], frozenset[str], str]:
    """本会话后台 job 的**程序验证**等待分类（不采信模型自报、不按工具名豁免）。

    返回 ``(verified_ids, unverified_ids, source)``：

    - verified_ids：本进程持有句柄、``state == "running"``、未请求取消 **且**
      ``state_durable`` 为真 → 正常等待的合法对象；
    - unverified_ids：句柄存在但无法验证为仍在运行（``orphaned``、已请求取消、
      **非 durable**、任何未知非终态、无精确 job_id）→ 既不是可信等待，也不得误归因
      为重复失败；
    - 终态（completed/failed/killed）两者都不计——已结算事实不是等待；
    - 读不到注册表 → ``(∅, ∅, "unreadable")``：fail-closed，不得据此取消保护。

    授权有效性只认注册表事实：``snapshots_for_session`` 已按 owner 作用域过滤，取消/
    撤销由 ``cancel_requested``（含 durable 取消事实）承载；任一不满足即降级为
    unverified。本函数**不**推断存活、不接管、不重放。
    """

    try:
        from llm_loop.tools.builtin.job_registry import JobRegistry

        snapshots = JobRegistry.instance().snapshots_for_session(session_id)
    except Exception:  # noqa: BLE001 — 观测源不可读：不伪造、不取消保护
        return frozenset(), frozenset(), "unreadable"

    verified: set[str] = set()
    unverified: set[str] = set()
    for index, snap in enumerate(snapshots or ()):
        if not isinstance(snap, dict):
            continue
        state = str(snap.get("state") or "")
        if state in _TERMINAL_JOB_STATES:
            continue
        job_id = str(snap.get("job_id") or "")
        if not job_id:
            # 无精确身份 → 永远无法与任何等待对象匹配，一律按未验证处理。
            unverified.add(f"unidentified:{index}")
            continue
        if (
            state == "running"
            and bool(snap.get("local_handle"))
            and not bool(snap.get("cancel_requested"))
            and bool(snap.get("state_durable"))
        ):
            verified.add(job_id)
        else:
            unverified.add(job_id)
    return frozenset(verified), frozenset(unverified), "job_registry"


def non_preservable_inflight_job_ids(session_id: str) -> tuple[frozenset[str], str]:
    """本会话在飞（非终态）且**不得随让出保留**的 job 身份集合 + 事实来源。

    两类在飞句柄不得保留，调用方须回落级联取消（fail-closed，不留未授权副作用）：

    - ``state_durable`` 为假：run 结束后接续方无法按 ``job_id`` 读回既有句柄/终态
      （不可对账），保留即留下无人对账的存活副作用；
    - ``cancel_requested`` 为真（含 durable 取消事实）：撤销已发生，保留即让撤销失效
      ——轮级分类器同样把该事实降级为 unverified（见 ``_external_job_classification``）。

    读不到注册表 → ``(∅, "unreadable")``，调用方同样 fail-closed。本函数只读注册表
    事实，不推断存活、不接管、不重放。
    """

    try:
        from llm_loop.tools.builtin.job_registry import JobRegistry

        snapshots = JobRegistry.instance().snapshots_for_session(session_id)
    except Exception:  # noqa: BLE001 — 观测源不可读：不伪造
        return frozenset(), "unreadable"
    out: set[str] = set()
    for index, snap in enumerate(snapshots or ()):
        if not isinstance(snap, dict):
            continue
        if str(snap.get("state") or "") in _TERMINAL_JOB_STATES:
            continue
        if bool(snap.get("cancel_requested")) or not bool(snap.get("state_durable")):
            job_id = str(snap.get("job_id") or "")
            out.add(job_id or f"unidentified:{index}")
    return frozenset(out), "job_registry"


def _current_call_job_refs(engine: Any) -> frozenset[str]:
    """当前被派发工具调用的精确指纹所引用的 job_id（程序事实，非模型自报）。

    指纹由 ``tool_cycle._stagnation_fingerprint`` 以 ``tool|canonical_json(args)`` 记录
    （``sort_keys=True`` 的规范 JSON），因此可机械还原"本轮到底在等哪个 job"——这正是
    "当前等待对象"。解析失败/无活跃桶一律返回空集：无法证明匹配即**不**抑制任何判据。
    """

    try:
        bucket = engine._run_state()
    except Exception:  # noqa: BLE001 — 无活跃 run 桶
        return frozenset()
    state = getattr(bucket, "stagnation_state", None)
    if not isinstance(state, dict):
        return frozenset()
    fp = state.get("fp")
    if not isinstance(fp, str) or "|" not in fp:
        return frozenset()
    _, _, raw_args = fp.partition("|")
    try:
        args = json.loads(raw_args)
    except (TypeError, ValueError):
        return frozenset()
    if not isinstance(args, dict):
        return frozenset()
    value = args.get("job_id")
    if isinstance(value, str) and value.strip():
        return frozenset({value.strip()})
    return frozenset()


def external_wait_evidence(session_id: str, engine: Any = None) -> dict[str, Any]:
    """供交接事实使用的外部等待快照（精确 job 身份；接续方先读既有句柄/终态）。"""

    verified_ids, unverified_ids, source = _external_job_classification(session_id)
    call_refs = _current_call_job_refs(engine) if engine is not None else frozenset()
    return {
        "verified_external_waiting": len(verified_ids),
        "unverified_external_handles": len(unverified_ids),
        "unverified_external_job_refs": sorted(unverified_ids),
        "external_wait_source": source,
        "external_job_refs": sorted(verified_ids | unverified_ids),
        "matched_verified_external_waiting": len(verified_ids & call_refs),
        "matched_unverified_external_handles": len(unverified_ids & call_refs),
        "current_call_job_refs": sorted(call_refs),
        "replay_authorized": False,
        "note": "接续方须先按 job_id 读既有句柄/终态；不重放已结算工具，killed/143 不作 PASS。",
    }


def collect_round_facts(
    engine: Any,
    session_id: str,
    rounds: Any,
    *,
    persistence_degraded: bool = False,
    awaiting_external: bool = False,
    thresholds: ProtectionThresholds | None = None,
) -> RoundProgressFacts:
    """从引擎既有机械事实源采集单轮事实（任何源失败 → unknown，不伪造）。"""

    try:
        bucket = engine._run_state()
    except Exception:  # noqa: BLE001 — 无活跃 run 桶
        bucket = None
    stagnation = getattr(bucket, "stagnation_state", None) or {}
    breakdown = getattr(bucket, "last_breakdown", None) or {}
    ratio = breakdown.get("ratio") if isinstance(breakdown, dict) else None
    total, open_count = _frontier_counts(engine, session_id)
    obligations = _obligations(engine, session_id)
    verified_ids, unverified_ids, wait_source = _external_job_classification(session_id)
    call_refs = _current_call_job_refs(engine)
    return RoundProgressFacts(
        round=int(rounds or 0),
        receipts_committed_total=_journal_receipt_total(engine),
        frontier_total=total,
        frontier_open=open_count,
        # 生命周期源不可读时按"存在等待"处理（保守：不触发让出）。
        obligations_outstanding=obligations if obligations is not None else 1,
        awaiting_external=bool(awaiting_external),
        verified_external_waiting=len(verified_ids),
        unverified_external_handles=len(unverified_ids),
        unverified_external_job_refs=tuple(sorted(unverified_ids)),
        current_call_job_refs=tuple(sorted(call_refs)),
        matched_verified_external_waiting=len(verified_ids & call_refs),
        matched_unverified_external_handles=len(unverified_ids & call_refs),
        external_wait_source=wait_source,
        external_job_refs=tuple(sorted(verified_ids | unverified_ids)),
        repeated_exact_call_count=int(stagnation.get("count", 0) or 0),
        duplicate_result_unchanged=bool(stagnation.get("result_unchanged", False)),
        repeated_call_result_failed=bool(stagnation.get("result_failed", False)),
        consecutive_empty_searches=int(stagnation.get("empty_count", 0) or 0),
        context_ratio=_float_or_none(ratio),
        persistence_degraded=bool(persistence_degraded),
        thresholds=thresholds or ProtectionThresholds(),
    )


def observe_round_progress(
    engine: Any,
    session_id: str,
    rounds: Any,
    *,
    persistence_degraded: bool = False,
    awaiting_external: bool = False,
    thresholds: ProtectionThresholds | None = None,
) -> BoundedProtectionVerdict:
    """采集 + 推进账本 + 返回判定；账本写回 run 状态桶（每 run 独立）。"""

    facts = collect_round_facts(
        engine,
        session_id,
        rounds,
        persistence_degraded=persistence_degraded,
        awaiting_external=awaiting_external,
        thresholds=thresholds,
    )
    try:
        bucket = engine._run_state()
    except Exception:  # noqa: BLE001 — 无活跃 run 桶：只判定不落账
        bucket = None
    ledger = getattr(bucket, "round_progress_ledger", None) if bucket is not None else None
    verdict, next_state = advance_ledger(ledger if isinstance(ledger, dict) else None, facts)
    if bucket is not None:
        # 账本写回失败不改变本轮判定
        with contextlib.suppress(Exception):
            bucket.round_progress_ledger = next_state
    return verdict
