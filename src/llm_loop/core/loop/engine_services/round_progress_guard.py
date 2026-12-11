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
    repeated_exact_call_count: int = 0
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

    waiting = bool(facts.obligations_outstanding > 0 or facts.awaiting_external)

    no_evidence_rounds = _int_or_none(state.get("no_evidence_rounds")) or 0
    pressure_rounds = _int_or_none(state.get("pressure_rounds")) or 0
    ratio = _float_or_none(facts.context_ratio)
    high_pressure = bool(
        ratio is not None
        and ratio >= thresholds.context_ratio
        and int(facts.round or 0) >= thresholds.context_min_rounds
    )

    if waiting:
        # 正常等待不是无进展：连击既不累加也不清零（保守保持），本轮绝不触发。
        pass
    else:
        if new_evidence:
            no_evidence_rounds = 0
        elif not evidence_unknown:
            no_evidence_rounds += 1
        pressure_rounds = pressure_rounds + 1 if high_pressure else 0

    reasons: list[str] = []
    if not waiting:
        if facts.persistence_degraded or (
            pressure_rounds >= thresholds.sustained_pressure_rounds and not new_evidence
        ):
            reasons.append(REASON_RESOURCE_PRESSURE)
        if int(facts.repeated_exact_call_count or 0) >= thresholds.repeated_call:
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
        "repeated_exact_call_count": int(facts.repeated_exact_call_count or 0),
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
    return RoundProgressFacts(
        round=int(rounds or 0),
        receipts_committed_total=_journal_receipt_total(engine),
        frontier_total=total,
        frontier_open=open_count,
        # 生命周期源不可读时按"存在等待"处理（保守：不触发让出）。
        obligations_outstanding=obligations if obligations is not None else 1,
        awaiting_external=bool(awaiting_external),
        repeated_exact_call_count=int(stagnation.get("count", 0) or 0),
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
