"""Bounded, read-only Goal-first task center projection.

The HTTP adapter must supply the server-verified workspace session allowlist.
A caller-provided session ID is never an authorization source. This module
neither claims tasks nor dispatches runs; existing Goal/Task stores own facts.
"""
from __future__ import annotations

import json
import re
from collections.abc import Collection
from pathlib import Path
from typing import Any

from llm_loop.introspection.goal import GoalStore
from llm_loop.introspection.plan_goal_gate import (
    MAX_FOLLOWUP_ATTEMPTS,
    child_matches,
    child_verified,
    followup_next_due,
)
from llm_loop.introspection.task_store import TaskStore
from llm_loop.timekeeping import system_local_now
from llm_loop.tools.v13_trusted_projection import classify_deadlock
from llm_loop.web.human_turn_queue import COORDINATION_FOLLOWUP_S, TASK_CENTER_FOLLOWUP_ORIGIN

_GOAL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}\Z")
_WINDOW = 500
_PAGE = 50


def _summary(row: dict[str, Any]) -> dict[str, Any]:
    cps = row.get("checkpoints") or []
    cp = cps[-1] if isinstance(cps, list) and cps and isinstance(cps[-1], dict) else {}
    return {
        "goal_id": str(row.get("id") or ""),
        "aggregate_plan": GoalStore.is_dispatch_plan(row),
        "objective": str(row.get("objective") or "")[:500],
        "status": str(row.get("status") or "unknown"),
        "owner_session_id": str(row.get("session_id") or ""),
        "version": GoalStore.version_of(row),
        "updated_at": str(row.get("updated_at") or ""),
        "blocked_reason": str(row.get("blocked_reason") or "")[:500],
        "last_checkpoint": {"ts": str(cp.get("ts") or ""), "what": str(cp.get("what") or "")[:500], "next": str(cp.get("next") or "")[:500]},
        "completed_at": str(row.get("completed_at") or ""),
        # DESIGN-20261220-goal-blocked-archive-v1: 归档出口（结束跟踪 ≠ 交付成功）
        "archived_at": str(row.get("archived_at") or ""),
        "archive_reason": str(row.get("archive_reason") or "")[:500],
    }


def _plan_dispatch_projection(result, binding, goal_id, snapshot, task_store, queue, plan_scope, allowed_session_ids, row, states, plan_rows):
    queue_states = {}
    if queue is not None and plan_scope:
        try:
            queue_states = queue.operation_statuses([(t["target_session"],goal_id+"-"+t["id"]) for t in binding.get("tasks",[]) if t["target_session"] in allowed_session_ids],origin="task_center_plan",workspace_scope=plan_scope["workspace"])
        except (OSError,RuntimeError,ValueError):
            result["degraded"].append("queue_status_unavailable")
    for planned in binding.get("tasks", []):
        tid = planned["id"]
        sid = planned["target_session"]
        if sid not in allowed_session_ids:
            states[tid] = "scope_unavailable"
            plan_rows.append({"id":tid,"state":"scope_unavailable"})
            continue
        child_id = goal_id+"-"+tid
        child = snapshot.get(child_id)
        state = "waiting_dependencies" if any(states.get(d) != "verified" for d in planned["depends_on"]) else "awaiting_dispatch"
        if child:
            if not child_matches(row,child,planned):
                state = "binding_conflict"
            elif task_store is not None and child_verified(task_store,row,child,planned):
                state = "verified"
            else:
                state = "goal_"+str(child.get("status") or "unknown")
        receipt = queue_states.get(child_id,{})
        reason = str((child or {}).get("blocked_reason") or receipt.get("hold_reason") or receipt.get("run_reason") or "")[:500]
        # 跟进真实投影（P0-C/P1）：attempt 来自持久 reservation，next_due 由
        # 最近送达的 terminal_at + 指数退避推导；queue_status 为最近一次
        # 跟进条目状态（与前端 followup_* 文案对齐；真实投递状态，不虚报送达）。
        followup_attempt, followup_status, next_due, fu_degraded, fu_reason = _followup_projection(queue, plan_scope, sid, child_id, (binding.get("followups") or {}).get(child_id) or {})
        if fu_degraded:
            result["degraded"].append("followup_status_unavailable")
        if state == "goal_active":
            if receipt.get("status") == "completed":
                state = "run_ended_unverified"
            elif receipt.get("status") in {"failed","cancelled","canceled"}:
                state = "dispatch_terminal_unverified"
            elif receipt.get("hold_reason"):
                state = "dispatch_hold"
            elif receipt.get("status") == "queued":
                state = "queued"
        if state in {"goal_complete", "run_ended_unverified"} and followup_status:
            # A terminal failure is not a delivery receipt. Only a real next
            # due time means another bounded inquiry is eligible.
            state = {"queued":"followup_in_flight","claimed":"followup_in_flight",
                     "interject_pending":"followup_in_flight","completed":"followup_sent",
                     "failed":"followup_retry_due" if next_due is not None else "followup_hold",
                     "hold":"followup_hold"}.get(followup_status, state)
        if state == "verified":
            next_due = None
        elif followup_status in {"failed", "hold"}:
            reason = fu_reason or reason
        states[tid] = state
        plan_rows.append({"id":tid,"title":planned["title"],"state":state,"target_session":sid,
                          "child_goal_id":child_id if child else None,"depends_on":planned["depends_on"],
                          "queue_status":receipt.get("status"),"blocked_reason":reason,
                          "followup_attempt":followup_attempt or None,"followup_queue_status":followup_status or None,
                          # 次数耗尽按持久 reservation 的 attempt 判定，不凭 next_due 为空推断。
                          "followup_exhausted": bool(followup_attempt >= MAX_FOLLOWUP_ATTEMPTS and state != "verified"),
                          "next_due":next_due})

def _followup_projection(queue, plan_scope, sid, child_id, followup_entry):
    """跟进真实投影字段（attempt/queue_status/next_due；与 settle 同一退避式）。"""
    attempt = int(followup_entry.get("attempt") or 0)
    status = ""
    next_due = None
    degraded = False
    reason = ""
    if queue is not None and plan_scope and attempt:
        try:
            states = queue.operation_statuses([(sid,f"{child_id}:followup:{attempt}")],origin=TASK_CENTER_FOLLOWUP_ORIGIN,workspace_scope=plan_scope["workspace"])
            fu = (states or {}).get(f"{child_id}:followup:{attempt}") or {}
            status = str(fu.get("status") or "")
            reason = str(fu.get("hold_reason") or fu.get("run_reason") or "")[:500]
            next_due = followup_next_due(fu, attempt, COORDINATION_FOLLOWUP_S)
        except (OSError,RuntimeError,ValueError):
            degraded = True
    return attempt, status, next_due, degraded, reason


def _visible(row: dict, allowed: Collection[str], plan_scope: dict | None) -> bool:
    if GoalStore.is_dispatch_plan(row):
        return bool(plan_scope and row["dispatch_binding"].get("scope") == plan_scope)
    return bool(row.get("session_id") and row["session_id"] in allowed)


def list_task_center_goals(audit_dir: str | Path, *, allowed_session_ids: Collection[str],
                           offset: int = 0, limit: int = 30, status: str = "all", plan_scope: dict | None = None) -> dict[str, Any]:
    """One GoalStore list read; bound returned window, no per-goal task replay."""
    if offset < 0 or not 1 <= limit <= _PAGE or status not in {"all", "active", "blocked", "complete", "archived", "aborted", "paused"}:
        raise ValueError("invalid goal page")
    audit = Path(audit_dir)
    base = {"generated_at": system_local_now().isoformat(), "offset": offset, "limit": limit}
    if not (audit / "goals.jsonl").is_file():
        return {**base, "available": False, "goals": [], "degraded": ["goal_ledger_unavailable"]}
    allowed = set(allowed_session_ids) - {""}
    try:
        rows = GoalStore(audit).list(limit=_WINDOW + 1,include_dispatch_plans=True)
        truncated = len(rows) > _WINDOW
        visible = [_summary(row) for row in rows[:_WINDOW]
                   if isinstance(row, dict) and _visible(row,allowed,plan_scope)
                   and (status == "all" or row.get("status") == status)]
    except (OSError, ValueError, TypeError, AttributeError):
        return {**base, "available": False, "goals": [], "degraded": ["goal_ledger_unreadable"]}
    return {**base, "available": True, "goals": visible[offset:offset + limit],
            "visible_count": len(visible), "has_more": offset + limit < len(visible),
            "window_truncated": truncated, "window_limit": _WINDOW,
            "authority": "display_only_valid_goal_rows",
            "degraded": ["goal_window_truncated"] if truncated else []}


def task_center_goal_detail(audit_dir: str | Path, goal_id: str, *,
                            allowed_session_ids: Collection[str], plan_scope: dict | None = None, queue: Any = None,
                            event_store: Any = None) -> dict[str, Any] | None:
    """Exact goal detail. Missing and unauthorized use the same not-found result."""
    if not _GOAL_ID.fullmatch(goal_id):
        raise ValueError("invalid goal id")
    audit = Path(audit_dir)
    if not (audit / "goals.jsonl").is_file():
        return None
    row = GoalStore(audit).get(goal_id)
    if not row or not _visible(row,allowed_session_ids,plan_scope):
        return None
    result = {**_summary(row), "generated_at": system_local_now().isoformat(),
              "task_data_available": False, "tasks": [], "degraded": [],
              # 补证询问上限由后端唯一常量下发，前端不再硬编码次数。
              "followup_limit": MAX_FOLLOWUP_ATTEMPTS,
              "authority": "display_only_not_completion_or_dispatch_authority"}
    # 接续状态只并入同会话/同目标/同代次的权威事实（复用 autonomy_runtime 投影；
    # 不可证明时留空，不伪造已排队或已收口）。
    _cont: dict[str, str] = {}
    if not GoalStore.is_dispatch_plan(row):
        try:
            from llm_loop.web.autonomy_runtime import continuation_view

            _cont = continuation_view(
                audit,
                session_id=str(row.get("session_id") or ""),
                goal=row,
                queue=queue,
                event_store=event_store,
            )
        except Exception:  # noqa: BLE001 — 展示附加信息不可得即留空
            _cont = {}
    result["continuation_notice_code"] = str(_cont.get("notice_code") or "")
    result["continuation_notice"] = str(_cont.get("notice") or "")
    binding = row.get("dispatch_binding") or {}
    if binding.get("kind") == "plan":
        # A bounded read-only view of the existing child Goal/Task ledgers.
        # Never expose a child outside the current session allowlist.
        plan_rows = []
        task_store = TaskStore(audit) if (audit / "tasks").is_dir() else None
        states = {}
        snapshot = GoalStore(audit).dispatch_snapshot()
        _plan_dispatch_projection(result, binding, goal_id, snapshot, task_store, queue, plan_scope,
                             allowed_session_ids, row, states, plan_rows)
        result["dispatch_plan"] = plan_rows
        result["plan_completion_receipt"] = bool(row.get("plan_completion_receipt"))
        result["plan_verified_count"] = sum(t["state"] == "verified" for t in plan_rows)
        return result  # aggregate has no separate owner task ledger
    if not (audit / "tasks").is_dir():
        result["degraded"] = ["task_ledger_unavailable"]
        return result
    store = TaskStore(audit)
    try:
        frontier = store.compute_frontier(goal_id, now_ts=result["generated_at"])
        tasks = store.list_for_goal(goal_id)
    except (OSError, ValueError, TypeError, RuntimeError):
        result["degraded"] = ["task_ledger_unreadable"]
        return result
    ready = {t.task_id for t in frontier["ready"]}
    unreachable = {t.task_id for t in frontier["unreachable"]}
    waiting = {e["task"].task_id: e for e in frontier["waiting_cross_goal"]}
    upstream = {e["task"].task_id: e for e in frontier["blocked_upstream"]}
    stalled = {e["task"].task_id for e in frontier["in_progress"] if e["stalled"]}
    def project(t):
        state = t.status
        if t.task_id in unreachable:
            state = "unreachable"
        elif t.task_id in upstream:
            state = "blocked_upstream"
        elif t.task_id in waiting:
            state = "waiting_cross_goal"
        elif t.task_id in ready:
            state = "ready"
        dep = upstream.get(t.task_id) or waiting.get(t.task_id) or {}
        return {"task_id": t.task_id, "title": t.title[:500], "status": t.status,
                "frontier_state": state, "stalled_hint": t.task_id in stalled,
                "blocked_reason": str(t.blocked_reason or dep.get("detail") or "")[:500],
                "dependencies": t.dependencies, "blocked_by_goals": t.blocked_by_goals,
                "acceptance": [str(x)[:500] for x in t.acceptance[:20]], "acceptance_truncated": len(t.acceptance) > 20,
                "evidence_verification_status": t.evidence_verification_status,
                "evidence_required": t.evidence_required, "evidence_ref_count": len(t.evidence_refs),
                "premise_stale": t.premise_stale, "updated_at": t.updated_at}
    # The full graph is needed for authoritative dependency evaluation, but only
    # a bounded page of task rows is returned. Never infer completion from count.
    result.update(task_data_available=True, tasks=[project(t) for t in tasks[:100]],
                  task_count=len(tasks), tasks_truncated=len(tasks) > 100,
                  ready_count=len(ready), done_count=len(frontier["completed"]),
                  open_count=frontier["open_count"], unreachable_count=len(unreachable),
                  degraded=list(frontier.get("cross_goal_degraded") or []))
    return result


#: Default-OFF. Recovery projection is display-only; enabling it follows the
#: ordinary trusted V13 delivery path (DESIGN-20261206-LFL-V13 §13.1(3)).
V13_TASK_CENTER_RECOVERY_ENABLED = False


def goal_recovery_projection(
    audit_dir: str | Path,
    goal_id: str,
    *,
    allowed_session_ids: Collection[str],
    lane_id: str | None = None,
    lease_state: str = "unknown",
    revise_evidence_digest: str | None = None,
) -> dict[str, Any] | None:
    """Read-only recovery projection for one visible Goal (display only).

    Classifies the two real 2026-12-06 deadlock shapes for the task center
    so an operator can see WHY a lane is held and which formal recovery
    draft applies. ``lease_state`` is caller-supplied from a trusted Host
    binding read, never from a request payload; this function carries no
    signing, dispatch or completion authority and mutates nothing.
    """
    if not V13_TASK_CENTER_RECOVERY_ENABLED:
        raise ValueError("recovery_projection_disabled")
    if not _GOAL_ID.fullmatch(goal_id):
        raise ValueError("invalid goal id")
    audit = Path(audit_dir)
    if not (audit / "goals.jsonl").is_file():
        return None
    row = GoalStore(audit).get(goal_id)
    if not row or not _visible(row, allowed_session_ids, None):
        return None
    lane = None
    lanes_path = audit / "lanes.jsonl"
    if lanes_path.is_file():
        try:
            for line in lanes_path.read_text(encoding="utf-8").splitlines():
                try:
                    entry = json.loads(line)
                except (json.JSONDecodeError, TypeError, ValueError):
                    continue
                if (
                    isinstance(entry, dict)
                    and entry.get("goal_id") == goal_id
                    and entry.get("status") not in ("merged", "closed", "abandoned")
                    and (lane_id is None or entry.get("lane_id") == lane_id)
                ):
                    lane = entry  # last-write-wins
        except OSError:
            lane = None
    task_counts: dict[str, int] = {}
    task_status = "other"
    if (audit / "tasks").is_dir():
        try:
            tasks = TaskStore(audit).list_for_goal(goal_id)
        except (OSError, ValueError, TypeError, RuntimeError):
            tasks = []
        for task in tasks:
            task_counts[task.status] = task_counts.get(task.status, 0) + 1
        if any(task.status == "in_progress" for task in tasks):
            task_status = "in_progress"
        elif tasks and all(task.status == "done" for task in tasks):
            task_status = "done"
    signal = classify_deadlock(
        task_status=task_status,
        lane_status=str((lane or {}).get("status") or ""),
        lease_state=str(lease_state or "unknown"),
        revise_evidence_digest=revise_evidence_digest,
        owner_session_id=str((lane or {}).get("owner_session_id") or ""),
    )
    intent = signal.recovery_intent
    recovery = (
        {"kind": intent.recovery_kind, "note": str(getattr(intent, "note", "") or "")}
        if intent is not None else None
    )
    return {
        "goal_id": goal_id,
        "lane_id": str((lane or {}).get("lane_id") or "") or None,
        "lane_status": str((lane or {}).get("status") or ""),
        "task_counts": task_counts,
        "deadlock_class": signal.kind,
        "recovery": recovery,
        "lease_state_source": "caller_supplied_trusted_binding_not_request_payload",
        "authority": "display_only_not_signing_or_dispatch_authority",
        # P1-5 (real generated_at contract): the displayed timestamp is ALWAYS
        # the host-local clock authority (llm_loop.timekeeping). The previous
        # caller-injectable ``now`` string let any route/test forge the
        # displayed capture time; tests needing a frozen clock must patch
        # ``system_local_now`` instead.
        "generated_at": system_local_now().isoformat(),
    }
