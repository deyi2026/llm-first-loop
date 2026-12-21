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


def progress_digest(
    audit_dir: str | Path, session_id: str, *, event_store: Any = None
) -> str | None:
    """Hash of durable progress facts; ``None`` when any source is unreadable."""

    try:
        from llm_loop.introspection.goal import GoalStore
        from llm_loop.introspection.task_store import TaskStore

        root = Path(audit_dir)
        goal = GoalStore(root).get(prefer_session_id=str(session_id), strict_session=True)
        if not isinstance(goal, dict) or not str(goal.get("id") or ""):
            return None
        goal_id = str(goal["id"])
        tasks = TaskStore(root).list_for_goal(goal_id)
        rows = sorted(
            f"{t.task_id}:{t.status}:{getattr(t, 'evidence_verification_status', '')}"
            for t in tasks
        )
        parts: dict[str, Any] = {
            "goal_id": goal_id,
            "goal_version": int(GoalStore.version_of(goal)),
            "goal_status": str(goal.get("status") or ""),
            "checkpoints": len(goal.get("checkpoints") or []),
            "tasks": rows,
        }
        if event_store is not None:
            from llm_loop.core.loop.engine_services.overload_exhausted_fact import (
                scan_tool_settlement,
            )

            settlement = scan_tool_settlement(event_store, str(session_id), ref_limit=1)
            if str(settlement.get("status") or "") != "known":
                return None
            parts["settled_tool_count"] = int(settlement.get("settled_count") or 0)
        raw = json.dumps(parts, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()
    except Exception:  # noqa: BLE001 — 任何来源不可读即无法证明进展
        return None
