"""Shared, read-only decision for Web and the existing continuation dispatcher."""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from llm_loop.core.autonomy_mandate import AutonomyMandateStore, effective_status
from llm_loop.introspection.goal import GoalStore
from llm_loop.introspection.task_store import TaskStore


@dataclass(frozen=True)
class Decision:
    mandate_id: str
    state: str
    reason: str
    revision: int = 0


def _review_running(sid: str) -> bool:
    from llm_loop.tools.review_host_admission import HostReviewAdmission

    host = HostReviewAdmission.current()
    if host is None:
        return False
    # Only snapshot owner handles under the existing Host lock. Never mint a
    # permit or equate child exit (including REVISE) with review success.
    with host._guard:
        children = [r.child_id for r in host._records.values()
                    if r.parent == sid and r.state == "running" and r.deadline_at > time.time()]
    return any(host.snapshot_child_state(cid) == "running" for cid in children)


def wait_reason(audit: Path, queue: Any, record: dict[str, Any]) -> str:
    from llm_loop.core.loop.engine_services.round_progress_guard import external_wait_evidence
    from llm_loop.tools.escalation import EscalationStore, approval_resume_active

    sid, gid = record["session_id"], record["goal_id"]
    items = [it for it in queue.snapshot_items() if it.get("session_id") == sid]
    # A dedicated wake already owns the next turn, even between promotion
    # and attach. Do not spend a second authorization on that event.
    if any(it.get("origin") in {"escalation_resume", "coordinator_light_resume"}
           and it.get("status") in {"queued", "claimed", "interject_pending"} for it in items):
        return "event_queued"
    path = audit / "escalation_requests.json"
    pending = False
    if path.is_file():
        # A valid approved wait may not be enqueued until later in this tick.
        # Reserve that turn for the existing signed approval dispatcher.
        served = {it.get("origin_operation_id") for it in items if it.get("origin") == "escalation_resume"}
        for rec in EscalationStore(str(path)).list(limit=512):
            wait = rec.get("managed_wait") or {}
            if (rec.get("_sig_unverified") or rec.get("session_id") != sid
                    or wait.get("goal_id") != gid or wait.get("generation") != record["goal_generation"]):
                continue
            if rec.get("id") not in served and approval_resume_active(rec, audit_dir=audit):
                return "event_pending"
            pending |= rec.get("status") == "pending"
    frontier = TaskStore(audit).compute_frontier(gid)
    if frontier.get("ready"):
        return ""
    if any(it.get("registered_ci_wait") and not it.get("resumed_job_id")
           and not it.get("ci_wait_hold_reason") for it in items):
        return "ci"
    if pending:
        return "approval"
    if _review_running(sid):
        return "review"
    jobs = external_wait_evidence(sid)
    if jobs["verified_external_waiting"]:
        return "job"
    if jobs["external_wait_source"] == "unreadable" or jobs["unverified_external_handles"]:
        return "unverified"
    # After external work settles, one ordinary turn must collect its result
    # even if the task was explicitly marked blocked while waiting.
    if record.get("waiting_for") in ("review", "job"):
        return ""
    if frontier.get("open_count") and not frontier.get("in_progress"):
        return "dependency"
    return ""


def decide(audit: Path, queue: Any, record: dict[str, Any]) -> Decision:
    mid = record["mandate_id"]
    state = effective_status(record)
    if state != "active":
        return Decision(mid, state, record.get("status_reason", ""))
    if GoalStore(audit).active_identity(record["session_id"]) != (
        record["goal_id"], record["goal_generation"]
    ):
        return Decision(mid, "inactive", "goal_changed")
    if record.get("paused"):
        return Decision(mid, "paused", "user_pause")
    reason = wait_reason(audit, queue, record)
    return Decision(mid, "waiting" if reason else "active", reason, record["revision"])


def probe(audit: Path, queue: Any, sid: str, gid: str) -> Decision | bool:
    row = AutonomyMandateStore(audit).latest(sid, gid)
    return decide(audit, queue, row) if row else False


def projection(engine: Any, queue: Any, sid: str) -> dict[str, Any] | None:
    audit = Path(engine.corrections.audit_dir)
    row = AutonomyMandateStore(audit).latest(sid)
    if not row:
        return None
    decision = decide(audit, queue, row)
    state, reason = decision.state, decision.reason
    recheck = 0.0
    if state == "active":
        runner = getattr(engine, "runner", None)
        if runner and (runner.is_running(sid) or runner.is_sync_active(sid)):
            state = "running"
        else:
            for item in queue.snapshot_items():
                if item.get("session_id") != sid or item.get("origin") != "yield_continuation":
                    continue
                if item.get("status") in ("queued", "claimed"):
                    state = "queued"
                    break
                if item.get("status") == "handoff_pending":
                    recheck = float(item.get("recheck_at") or 0)
                    state, reason = "waiting", "recheck" if recheck else "held"
    public = {k: row[k] for k in (
        "mandate_id", "goal_id", "revision", "runs_used", "max_runs", "expires_at",
        "no_progress_streak", "no_progress_limit",
    )}
    return {**public, "state": state, "reason": reason if decision.state in
            ("waiting", "paused", "active", "inactive") else "", "recheck_at": recheck,
            "controllable": decision.state in {"active", "paused", "waiting"}}
