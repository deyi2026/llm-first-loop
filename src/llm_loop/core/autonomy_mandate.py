"""Autonomous goal facts and the public mandate API.

The ledger is independent of the goal graph so terminal writes can reconcile
the signed mandate without importing the graph back into GoalStore.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from llm_loop.core.autonomy_ledger import (
    CONSUMED_KEY_LIMIT,
    DEFAULT_EXPIRY_DAYS,
    DEFAULT_MAX_ROUNDS_PER_RUN,
    DEFAULT_MAX_RUNS,
    HEAD_NAME,
    KEY_NAME,
    LEDGER_NAME,
    LOCK_NAME,
    MAX_EXPIRY_DAYS,
    MAX_ROUNDS_PER_RUN_HARD,
    MAX_RUNS_HARD,
    NO_PROGRESS_LIMIT,
    SCHEMA,
    STATUS_ACTIVE,
    STATUS_COMPLETED,
    STATUS_EXHAUSTED,
    STATUS_EXPIRED,
    STATUS_REVOKED,
    STATUS_STALLED,
    AutonomyLedgerError,
    AutonomyMandateStore,
    effective_status,
)

__all__ = [
    "CONSUMED_KEY_LIMIT",
    "DEFAULT_EXPIRY_DAYS",
    "DEFAULT_MAX_ROUNDS_PER_RUN",
    "DEFAULT_MAX_RUNS",
    "HEAD_NAME",
    "KEY_NAME",
    "LEDGER_NAME",
    "LOCK_NAME",
    "MAX_EXPIRY_DAYS",
    "MAX_ROUNDS_PER_RUN_HARD",
    "MAX_RUNS_HARD",
    "NO_PROGRESS_LIMIT",
    "SCHEMA",
    "STATUS_ACTIVE",
    "STATUS_COMPLETED",
    "STATUS_EXHAUSTED",
    "STATUS_EXPIRED",
    "STATUS_REVOKED",
    "STATUS_STALLED",
    "AutonomyLedgerError",
    "AutonomyMandateStore",
    "effective_status",
    "goal_unfinished_facts",
    "progress_digest",
]


# ── 机械事实：目标是否未收口 / 是否有持久进展 ────────────────────────────────


def goal_unfinished_facts(audit_dir: str | Path, session_id: str, *, host: Any = None) -> dict[str, Any]:
    """Mechanical Goal/Task facts for one session. ``status`` is known/absent/unknown.

    ``completion_ready`` is the same mechanical gate the model must pass to write
    ``update_goal(complete)``; the program never weakens it.
    """

    out: dict[str, Any] = {
        "status": "unknown",
        "reason": "",
        "goal_id": "",
        "goal_generation": "",
        "goal_status": "",
        "goal_version": None,
        "open_count": None,
        "total": None,
        "ready_ids": [],
        "in_progress_ids": [],
        "completion_ready": False,
        "completion_gate": "",
    }
    try:
        from llm_loop.introspection.goal import GoalStore
        from llm_loop.introspection.task_store import TaskStore

        root = Path(audit_dir)
        goal = GoalStore(root).get(prefer_session_id=str(session_id), strict_session=True)
        if not isinstance(goal, dict) or not str(goal.get("id") or ""):
            out.update({"status": "absent", "reason": "no_session_goal"})
            return out
        goal_id = str(goal["id"])
        out["goal_id"] = goal_id
        out["goal_generation"] = str(GoalStore.generation_of(goal) or "")
        out["goal_status"] = str(goal.get("status") or "")
        out["goal_version"] = int(GoalStore.version_of(goal))
        frontier = TaskStore(root).compute_frontier(goal_id)
        out["open_count"] = int(frontier.get("open_count", 0) or 0)
        out["total"] = int(frontier.get("total", 0) or 0)

        def _ids(rows: Any) -> list[str]:
            ids: list[str] = []
            for item in rows or []:
                task = item.get("task") if isinstance(item, dict) and "task" in item else item
                if isinstance(task, dict):
                    ids.append(str(task.get("task_id") or task.get("id") or ""))
                else:
                    ids.append(str(getattr(task, "task_id", "") or getattr(task, "id", "")))
            return [i for i in ids if i][:12]

        out["ready_ids"] = _ids(frontier.get("ready"))
        out["in_progress_ids"] = _ids(frontier.get("in_progress"))
        if out["goal_status"] != "active":
            out.update({"status": "known", "reason": "goal_not_active"})
            return out
        if host is None:
            out["reason"] = "completion_gate_host_unavailable"
            return out
        from llm_loop.introspection.goal_gates import complete_gate_with_proof

        gate, proof = complete_gate_with_proof(host, goal_id, {"evidence_refs": []})
        if gate is None and proof is not None and not str(goal.get("spec_change_ref") or "").strip():
            out.update({"status": "known", "completion_ready": True})
            # 保存完成门同一版快照，供自动收口走共享短写入路径（不重新采样任务图）。
            out["completion_proof"] = proof
            out["goal_version"] = int(proof.goal_version)
            out["goal_generation"] = str(proof.goal_generation or out["goal_generation"])
        else:
            out.update(
                {
                    "status": "known",
                    "completion_ready": False,
                    "completion_gate": (
                        str(gate.content or "")[:400]
                        if gate is not None
                        else ("completion_proof_unavailable" if proof is None else "spec_archive_required")
                    ),
                }
            )
        return out
    except Exception as exc:  # noqa: BLE001 — 事实不可读即未知（调用方 fail-closed）
        out["reason"] = f"goal_facts_unreadable:{type(exc).__name__}"
        return out


_PROGRESS_FAILURE_STATUSES = frozenset(
    {"failure", "error", "timeout", "blocked", "unauthorized"}
)


def _progress_tool_event(event: Any) -> bool:
    return str(getattr(event, "type", "") or "") in {
        "tool.execution.declared",
        "tool.execution.receipt_committed",
    }


def _tool_outcome_fingerprints(event_store: Any, session_id: str) -> list[str] | None:
    """同一调用的有效结果指纹（按 call 身份汇总；失败回执不当作进展）.

    只认 receipt_committed 上持久化的稳定内容指纹 ``result_content_sha256``
    （不含 execution_id/代次/轮次）；旧记录缺字段或失败回执不进入映射，
    因此重复失败/重复同结果不改变摘要。来源不可读即 None（按未知处理）。
    """
    if not bool(getattr(event_store, "enabled", False)):
        return None
    try:
        if not bool(event_store.exists(session_id)):
            return None
        reader = getattr(event_store, "read_matching", None)
        if callable(reader):
            raw_events: Any = reader(session_id, _progress_tool_event)
            events = list(raw_events or [])
        else:
            events = [e for e in (event_store.read(session_id) or []) if _progress_tool_event(e)]
    except Exception:  # noqa: BLE001
        return None
    if int(getattr(event_store, "last_read_skipped", 0) or 0) > 0:
        return None
    declared: dict[str, tuple[str, str]] = {}
    outcomes: dict[str, str] = {}
    for event in events:
        payload = getattr(event, "payload", None) or {}
        if not isinstance(payload, dict):
            continue
        execution_id = str(payload.get("execution_id") or "")
        if not execution_id:
            continue
        etype = str(getattr(event, "type", "") or "")
        if etype == "tool.execution.declared":
            declared[execution_id] = (
                str(payload.get("tool_name") or ""),
                str(payload.get("args_sha256") or ""),
            )
            continue
        status = str(payload.get("result_status") or "").strip().lower()
        fingerprint = str(payload.get("result_content_sha256") or "")
        if not status or not fingerprint or status in _PROGRESS_FAILURE_STATUSES:
            continue  # 旧记录缺字段 / 失败回执 → 不伪装成进展
        tool_name, args_sha = declared.get(execution_id, ("", ""))
        tool_name = str(payload.get("tool_name") or "") or tool_name
        outcomes[f"{tool_name}\x00{args_sha}"] = fingerprint
    return sorted(f"{key}={value}" for key, value in outcomes.items())


def _job_progress_fingerprints(session_id: str) -> list[str] | None:
    """外部作业的稳定状态迁移指纹（只含 job_id/state/cancel 事实，不含时间戳）."""
    try:
        from llm_loop.tools.builtin.job_registry import JobRegistry

        snapshots = JobRegistry.instance().snapshots_for_session(str(session_id))
    except Exception:  # noqa: BLE001 — 观测源不可读即未知
        return None
    rows: list[str] = []
    for snap in snapshots or ():
        if not isinstance(snap, dict):
            continue
        rows.append(
            f"{str(snap.get('job_id') or '')}:{str(snap.get('state') or '')}:"
            f"{int(bool(snap.get('cancel_requested')))}"
        )
    return sorted(rows)


def _checkpoint_content_fingerprint(goal: dict[str, Any]) -> str:
    """最新检查点的内容指纹（排除 ts/count/version：同内容重复追加不改变指纹）."""
    checkpoints = goal.get("checkpoints") or []
    if not checkpoints or not isinstance(checkpoints[-1], dict):
        return ""
    last = checkpoints[-1]
    payload: dict[str, Any] = {k: str(last.get(k) or "") for k in ("what", "evidence", "path", "next")}
    payload["evidence_refs"] = [str(r) for r in (last.get("evidence_refs") or []) if str(r)]
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def progress_digest(
    audit_dir: str | Path, session_id: str, *, event_store: Any = None
) -> str | None:
    """Hash of durable progress facts; ``None`` when any source is unreadable.

    证据口径（REQ-PROGRESS-01）：
    - 任务状态 + 验收证据（refs 摘要/verified 状态/修订与 stale 标记）；
    - 最新检查点的内容（不是数量/时间戳/版本号）；
    - 外部作业状态迁移（job_id:state，非倒计时）；
    - 同一调用的有效结果变化（稳定内容指纹；失败/旧缺字段记录不改变摘要）。
    """
    try:
        from llm_loop.introspection.goal import GoalStore
        from llm_loop.introspection.task_store import TaskStore

        root = Path(audit_dir)
        goal = GoalStore(root).get(prefer_session_id=str(session_id), strict_session=True)
        if not isinstance(goal, dict) or not str(goal.get("id") or ""):
            return None
        goal_id = str(goal["id"])
        try:
            snap = TaskStore(root).snapshot(goal_id, strict=True)
        except Exception:  # noqa: BLE001 — 任务账本不完整/不可读即无法证明进展
            return None
        rows: list[str] = []
        for t in snap.tasks.values():
            refs = json.dumps(list(t.evidence_refs), ensure_ascii=False, separators=(",", ":"))
            rows.append(
                "|".join(
                    (
                        t.task_id,
                        t.status,
                        str(getattr(t, "evidence_verification_status", "") or ""),
                        hashlib.sha256(refs.encode("utf-8")).hexdigest()[:16],
                        "stale" if t.premise_stale else "fresh",
                        "revised" if t.acceptance_revised else "original",
                        "ev" if t.evidence_required else "noev",
                    )
                )
            )
        rows.sort()
        jobs = _job_progress_fingerprints(str(session_id))
        if jobs is None:
            return None
        parts: dict[str, Any] = {
            "goal_id": goal_id,
            "goal_status": str(goal.get("status") or ""),
            "checkpoint_content": _checkpoint_content_fingerprint(goal),
            "tasks": rows,
            "jobs": jobs,
        }
        if event_store is not None:
            tool_outcomes = _tool_outcome_fingerprints(event_store, str(session_id))
            if tool_outcomes is None:
                return None
            parts["tool_outcomes"] = tool_outcomes
        raw = json.dumps(parts, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()
    except Exception:  # noqa: BLE001 — 任何来源不可读即无法证明进展
        return None
