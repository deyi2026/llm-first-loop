"""Shared, read-only decision for Web and the existing continuation dispatcher."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from llm_loop.core.autonomy_mandate import AutonomyMandateStore, effective_status
from llm_loop.introspection.goal import GoalStore
from llm_loop.introspection.task_store import TaskStore
from llm_loop.web.autonomy_decision import Decision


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


def _matching_handoffs(scan: dict[str, Any], sid: str, gid: str, gen: str) -> list[dict]:
    out: list[dict] = []
    for row in scan.get("handoffs") or []:
        payload = row.get("payload") if isinstance(row, dict) else None
        if not isinstance(payload, dict):
            continue
        raw_auto = payload.get("autonomy")
        auto: dict[str, Any] = raw_auto if isinstance(raw_auto, dict) else {}
        if (
            str(payload.get("session_id") or "") == sid
            and str(auto.get("status") or "") == "known"
            and str(auto.get("goal_id") or "") == gid
            and str(auto.get("goal_generation") or "") == gen
        ):
            out.append(row)
    return out


def _matching_notices(scan: dict[str, Any], sid: str, gid: str, gen: str) -> list[dict]:
    out: list[dict] = []
    for row in scan.get("autonomy_notices") or []:
        payload = row.get("payload") if isinstance(row, dict) else None
        if not isinstance(payload, dict):
            continue
        if (
            str(payload.get("session_id") or "") == sid
            and str(payload.get("goal_id") or "") == gid
            and str(payload.get("goal_generation") or "") == gen
        ):
            out.append(row)
    return out


def _handoff_link_state(
    scan: dict[str, Any], sid: str, handoff_seq: int, queue: Any
) -> tuple[bool, bool, bool]:
    """(queue_known, queued_for_handoff, continued)：精确 handoff_seq 关联，不猜。"""
    from llm_loop.web.yield_continuation import YIELD_CONTINUATION_ORIGIN

    queue_known = False
    queued_for_handoff = False
    items: list[Any] = []
    if queue is not None:
        try:
            items = list(queue.snapshot_items() or [])
            queue_known = True
        except Exception:  # noqa: BLE001
            items = []
    if queue_known:
        for item in items:
            if not isinstance(item, dict) or str(item.get("session_id") or "") != sid:
                continue
            if str(item.get("origin") or "") != YIELD_CONTINUATION_ORIGIN:
                continue
            raw_handoff = item.get("handoff")
            handoff: dict[str, Any] = raw_handoff if isinstance(raw_handoff, dict) else {}
            try:
                seq = int(handoff.get("handoff_seq") or 0)
            except (TypeError, ValueError):
                seq = 0
            if handoff_seq and seq == handoff_seq:
                queued_for_handoff = True
                break
    continued = False
    if handoff_seq:
        for row in scan.get("continuations") or []:
            payload = row.get("payload") if isinstance(row, dict) else None
            if not isinstance(payload, dict):
                continue
            try:
                seq = int(payload.get("handoff_seq") or 0)
            except (TypeError, ValueError):
                seq = 0
            if seq == handoff_seq:
                continued = True
                break
    return queue_known, queued_for_handoff, continued


def continuation_view(
    audit: Path | str,
    *,
    session_id: str,
    goal: dict[str, Any] | None,
    queue: Any = None,
    event_store: Any = None,
) -> dict[str, str]:
    """同会话/同目标/同代次的接续展示事实（只读；无法可靠关联时返回空 dict）.

    复用 scan_yield_facts 的增量扫描与 ChatQueue 上精确 handoff_seq 关联：
    - 不把“授权有效”当作“已排队”；
    - 只用同一 Goal + 同一代次 + 对应 handoff 的事实，不合并历史答复；
    - 无法证明（队列/事件不可读）时返回空，不伪造状态。
    """
    sid = str(session_id or "")
    if not sid or not isinstance(goal, dict) or str(goal.get("session_id") or "") != sid:
        return {}
    gid = str(goal.get("id") or "")
    if not gid or str(goal.get("status") or "") == "complete":
        return {}
    gen = GoalStore.generation_of(goal)
    try:
        from llm_loop.web.yield_continuation import scan_yield_facts
    except Exception:  # noqa: BLE001 — 展示事实不可得即不展示
        return {}
    scan = scan_yield_facts(event_store, sid)
    if str(scan.get("status") or "") != "known":
        return {}
    handoffs = _matching_handoffs(scan, sid, gid, gen)
    latest_handoff = handoffs[-1] if handoffs else None
    notices = _matching_notices(scan, sid, gid, gen)
    latest_notice = notices[-1] if notices else None
    notice_type = str(latest_notice.get("type") or "") if latest_notice else ""
    if notice_type == "autonomy.goal_completed":
        return {}
    handoff_seq = int(latest_handoff.get("seq") or 0) if latest_handoff else 0
    notice_seq = int(latest_notice.get("seq") or 0) if latest_notice else 0
    queue_known, queued_for_handoff, continued = _handoff_link_state(
        scan, sid, handoff_seq, queue
    )
    conflict_notice = {
        "notice_code": "completion_conflict",
        "notice": "目标仍在进行，完成状态写入冲突。尚未确认下一次接续。",
    }
    handoff_waiting = {
        "notice_code": "handoff_written_not_queued",
        "notice": "本轮结束，目标未完成。已记录接续，等待队列确认。",
    }
    if notice_type in {
        "autonomy.goal_completion_conflict",
        "autonomy.continuation_handoff_not_recorded",
    }:
        if latest_handoff is not None and handoff_seq > notice_seq:
            if not queue_known or queued_for_handoff or continued:
                return {}
            return handoff_waiting
        return conflict_notice
    if notice_type == "autonomy.goal_completion_blocked" and notice_seq > handoff_seq:
        payload = latest_notice.get("payload") if isinstance(latest_notice, dict) else {}
        code = str((payload or {}).get("reason_code") or "")
        if code in {"mandate_inactive_or_changed", "goal_changed"}:
            return {}
        return {
            "notice_code": "completion_blocked",
            "notice": f"目标仍在进行，自动收口尚未确认（{code or 'blocked'}）。",
        }
    if notice_type == "autonomy.goal_facts_unavailable" and notice_seq > handoff_seq:
        return {
            "notice_code": "facts_unavailable",
            "notice": "目标仍未收口；本轮进展/完成事实未能核实，尚未确认下一次接续。",
        }
    if (
        latest_handoff is not None
        and queue_known
        and not queued_for_handoff
        and not continued
        and handoff_seq > notice_seq
    ):
        return handoff_waiting
    return {}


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
    cont: dict[str, str] = {}
    try:
        goal = GoalStore(audit).get(str(row.get("goal_id") or ""))
        cont = continuation_view(
            audit,
            session_id=sid,
            goal=goal,
            queue=queue,
            event_store=getattr(engine, "_event_store", None),
        )
    except Exception:  # noqa: BLE001 — 展示附加信息不可得即不展示
        cont = {}
    if not cont and state == "waiting" and decision.reason == "ci":
        cont = {"notice_code": "ci_wait", "notice": "已提交检查，正在等待 CI 回执。"}
    public = {k: row[k] for k in (
        "mandate_id", "goal_id", "revision", "runs_used", "max_runs", "expires_at",
        "no_progress_streak", "no_progress_limit",
    )}
    envelopes: list[dict[str, Any]] = []
    try:
        from llm_loop.core.delivery_authorization import DeliveryAuthorizationStore

        estore = DeliveryAuthorizationStore(str(audit))
        for rec in estore.list_for_session(sid)[-5:]:
            item = estore.summary(rec)
            item["reason"] = str(rec.get("reason") or "")
            envelopes.append(item)
    except Exception:  # noqa: BLE001 - 展示附加信息不可得即不展示
        envelopes = []
    return {**public, "state": state, "reason": reason if decision.state in
            ("waiting", "paused", "active", "inactive") else "", "recheck_at": recheck,
            "controllable": decision.state in {"active", "paused", "waiting"},
            "goal_generation": str(row.get("goal_generation") or ""),
            "notice_code": str(cont.get("notice_code") or ""),
            "notice": str(cont.get("notice") or ""),
            "delivery_authorizations": envelopes}
