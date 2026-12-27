"""Human-confirmed DAG dispatch using GoalStore, owner task tools and HumanTurnQueue.

No task writes, claim grants, model calls, new scheduler thread or second ledger.
The existing recovery tick reconciles durable intent with durable queue receipts.
"""
from __future__ import annotations

import hashlib
import json
import logging
import time
from pathlib import Path
from typing import Any

from llm_loop.core.session import SessionMutationBusyError, web_shareable_ingress
from llm_loop.introspection import plan_goal_gate as _plan_goal_gate
from llm_loop.introspection.goal import GoalStore
from llm_loop.introspection.plan_goal_gate import (
    child_binding,
    child_matches,
    child_verified,
    followup_next_due,
)
from llm_loop.introspection.task_store import TaskStore
from llm_loop.web.human_turn_queue import (
    COORDINATION_FOLLOWUP_S,
    TASK_CENTER_FOLLOWUP_ORIGIN,
    TASK_CENTER_PLAN_ORIGIN,
)
from llm_loop.web.short_router import RouterError, validate_plan

ORIGIN = TASK_CENTER_PLAN_ORIGIN
FOLLOWUP_ORIGIN = TASK_CENTER_FOLLOWUP_ORIGIN
MAX_CONFIRMED_BYTES = 256 * 1024
DISPATCH_BATCH = 8
logger = logging.getLogger(__name__)


def scope_binding(engine: Any) -> dict[str, str]:
    root = str(getattr(engine, "workspace_root", "") or "")
    session_root = str(getattr(engine.session, "root", "") or "")
    if not root or not session_root:
        raise ValueError("workspace_unbound")
    return {"workspace": str(Path(root).resolve()), "session_root": str(Path(session_root).resolve())}


def scope_token(engine: Any) -> str:
    return hashlib.sha256(json.dumps([scope_binding(engine), getattr(engine, "_workspace_epoch", None)], sort_keys=True).encode()).hexdigest()


def eligible_session(meta: Any) -> bool:
    if meta is None or getattr(meta, "status", "") != "active":
        return False
    return web_shareable_ingress(
        str(getattr(meta, "origin_channel", "") or "").strip(),
        str(getattr(meta, "channel", "") or "").strip(),
    )


def enabled(engine: Any) -> bool:
    # Human-authenticated plan confirmation is independent of the optional
    # token-protected LLM coordinator role. No new privilege is granted.
    return callable(getattr(engine,"workspace_snapshot",None)) and bool(getattr(engine,"workspace_root",None))


def _audit_dir(engine: Any) -> Path:
    audit = getattr(getattr(engine, "corrections", None), "audit_dir", None)
    return Path(audit) if audit else Path(engine.settings.data_dir) / "audit"


def plan_auto_confirm_authorization(engine: Any, session_id: str) -> dict | None:
    """RULE-AI-39：返回允许自动确认计划的 active envelope；不满足返回 None。"""
    try:
        from llm_loop.core.delivery_authorization import resolve_session_envelope

        env = resolve_session_envelope(
            _audit_dir(engine), str(session_id or ""), capability="super_agent"
        )
        super_agent = (env.get("capabilities") or {}).get("super_agent") if env else None
        if env and isinstance(super_agent, dict) and super_agent.get("auto_confirm_plan"):
            return env
    except Exception:  # noqa: BLE001 - 授权不可读按未授权
        return None
    return None


def confirm_plan_auto(
    engine: Any,
    operation_id: str,
    objective: str,
    tasks: list[dict],
    expected_scope: str,
    *,
    session_id: str,
) -> dict:
    """有效 mandate + envelope.super_agent.auto_confirm_plan 时复用同一确认校验。"""
    env = plan_auto_confirm_authorization(engine, session_id)
    if env is None:
        raise ValueError("delivery_authorization_required")
    parent = confirm_plan(engine, operation_id, objective, tasks, expected_scope)
    try:
        from llm_loop.core.delivery_authorization import DeliveryAuthorizationStore

        env_id = str(env.get("envelope_id") or "")
        DeliveryAuthorizationStore(_audit_dir(engine)).record_use(
            env_id,
            "super_agent",
            "plan_confirm",
            detail=f"operation_id={operation_id}",
            session_id=str(session_id or ""),
        )
    except Exception:  # noqa: BLE001 - 审计 best-effort
        pass
    return parent


def _allowed(engine: Any) -> set[str]:
    return {m.session_id for m in engine.session.list_sessions(include_archived=False, display_only=True) if eligible_session(m)}


def normalize_tasks(tasks: list[dict], allowed: set[str]) -> list[dict]:
    # A confirmed plan is human input, not model authority. Revalidate the full
    # graph and exact current session allowlist even if it came from our preview.
    try:
        if any(set(t) != {"id", "title", "instruction", "acceptance", "depends_on", "target_session"} for t in tasks):
            raise ValueError("invalid_plan")
        targets = {t["target_session"] for t in tasks}
        if not targets <= allowed:
            raise ValueError("invalid_worker_scope")
        raw = json.dumps({"tasks": [{**{k:v for k,v in t.items() if k != "target_session"}, "target":t["target_session"]} for t in tasks]}, ensure_ascii=False)
        return validate_plan(raw, {sid:sid for sid in targets}, max_tasks=None,max_bytes=MAX_CONFIRMED_BYTES)
    except (RouterError, TypeError, KeyError) as exc:
        raise ValueError("invalid_plan") from exc


def confirm_plan(engine: Any, operation_id: str, objective: str, tasks: list[dict], expected_scope: str) -> dict:
    """Authenticated human confirmation of the complete acceptance graph.

    The aggregate has no owner session and cannot claim work or hold a Run.
    Only actual worker Goal creation needs a session management lease.
    """
    if not enabled(engine):
        raise ValueError("dispatch_disabled")
    if scope_token(engine) != expected_scope:
        raise ValueError("workspace_changed_retry")
    if not objective.strip() or len(objective) > 4000:
        raise ValueError("invalid_objective")
    store = GoalStore(Path(engine.settings.data_dir)/"audit")
    gid = "GOAL-PLAN-"+operation_id
    existing = store.get(gid)
    # An uncertain receipt remains recoverable even after a worker archives.
    # New plans still require every target in the current allowlist.
    allowed = _allowed(engine) if existing is None else {t["target_session"] for t in (existing.get("dispatch_binding") or {}).get("tasks",[])}
    normalized = normalize_tasks(tasks, allowed)
    binding = {"kind":"plan", "scope":scope_binding(engine), "tasks":normalized,"acceptance_mode":"confirmed_graph"}
    return store.create_dispatch_goal(gid,objective.strip(),"",binding=binding)


def _child_id(parent: dict, task: dict) -> str:
    return parent["id"]+"-"+task["id"]


def _message(parent: dict, child: dict, task: dict) -> str:
    return json.dumps({"kind":"confirmed_plan_task", "parent_goal_id":parent["id"], "goal_id":child["id"],
        "goal_generation":GoalStore.generation_of(child), "task":task,
        "dependency_goals":[parent["id"]+"-"+d for d in task["depends_on"]],
        "instructions":"本会话是该 Goal 的 owner。使用现有 task_create 创建精确 title/acceptance 且 evidence_required=true 的任务；已有任务先核对复用。按既有 claim、审批、独审、测试与证据门执行。仅在真实验收后 task_update 并通过 update_goal 完成该 Goal；阻塞如实记录。不得凭此派工提升权限或跨会话代写。"}, ensure_ascii=False, sort_keys=True)


def _enqueue(queue: Any, sid: str, operation_id: str, message: str, poke: Any) -> dict:
    outcome = queue.enqueue_once(sid, message, origin=ORIGIN, origin_operation_id=operation_id)
    if outcome["conflict"]:
        return {"state":"hold", "reason":"queue_operation_conflict"}
    item = outcome["item"]
    if not outcome["duplicate"]:
        poke(sid)
    state = "queued" if item.get("status") in {"queued","claimed","interject_pending"} else "delivered_unverified"
    if item.get("status") in {"failed","cancelled","canceled"}:
        state = "hold"
    return {"state":state,
            "queue_id":item.get("queue_id"), "queue_status":item.get("status"), "duplicate":outcome["duplicate"]}


def _followup_message(parent: dict, child: dict, task: dict) -> str:
    """证据驱动验收跟进：只指出验收缺口与合规动作。

    不含原始指令（禁止盲目重放）、不含任何新授权（不得执行副作用/不得撤销
    或取消既有审批）；owner 在原授权内核对证据并如实 task_update 或 blocked。
    """
    return json.dumps({"kind":"plan_followup", "parent_goal_id":parent["id"], "parent_generation":GoalStore.generation_of(parent), "goal_id":child["id"],
        "task":{"id":str(task.get("id") or ""), "title":str(task.get("title") or "")},
        "followup":"该子 Goal 已结束但验收未通过：核对 evidence_refs 是否真实达标，"
        "补齐后 task_update done；确实无法达标则如实 blocked 并写明原因。"
        "本消息是验收跟进，不含新授权：不得重放原始指令、不得执行新的副作用、"
        "不得撤销或取消已有审批。"}, ensure_ascii=False, sort_keys=True)


def _enqueue_followup(queue: Any, sid: str, gid: str, parent: dict, child: dict, task: dict, poke: Any, attempt: int) -> dict:
    """跟进幂等键含 attempt：每次有界尝试独立去重，重复巡查不重发。"""
    outcome = queue.enqueue_once(sid, _followup_message(parent, child, task),
                                 origin=FOLLOWUP_ORIGIN, origin_operation_id=f"{gid}:followup:{attempt}")
    if outcome["conflict"]:
        return {"state":"hold", "reason":"followup_queue_conflict"}
    item = outcome["item"]
    if not outcome["duplicate"]:
        poke(sid)
    state = "followup_sent" if not outcome["duplicate"] else "followup_deduped"
    if item.get("status") in {"failed","cancelled","canceled"}:
        state = "hold"
    return {"state":state, "queue_id":item.get("queue_id"), "duplicate":outcome["duplicate"]}


def _followup_attempt(queue: Any, sid: str, gid: str, binding: dict, workspace: str) -> int:
    """有界幂等的下一跟进 attempt：0=本轮不跟进（超限/在途/退避未到/不可信）。

    已终态的 operation_id 不可重放。completed 或明确 transport/llm_error
    失败后，按既有退避和上限创建下一条只核验证据的询问；仅 reservation 已写
    但入队记录缺失时恢复同 attempt。取消、未知失败、撤权不自动重发。
    """
    followups = (binding.get("followups") or {}).get(gid) or {}
    prev = int(followups.get("attempt") or 0)
    if prev == 0:
        # 首次跟进的前置：原派工条目（ORIGIN）必须已到可信 completed 终态。
        # 在途/不存在 = 首次派工尚未发生或仍待执行 → 0（不劫持首次派工）；
        # 缺 terminal_at = fail closed；failed/cancelled/撤权类一律不自动跟进
        # （外部契约：dispatch_terminal_unverified 投影 + settle hold，由 owner
        # 主动处置，不自动重试）。
        try:
            orig = (queue.operation_statuses([(sid, gid)], origin=ORIGIN,
                    workspace_scope=workspace) or {}).get(gid) or {}
        except (OSError, RuntimeError, ValueError, AttributeError):
            return 0
        if str(orig.get("status") or "") == "completed" and orig.get("terminal_at"):
            return 1
        return 0
    key = f"{gid}:followup:{prev}"
    try:
        statuses = queue.operation_statuses([(sid, key)], origin=FOLLOWUP_ORIGIN, workspace_scope=workspace)
        last = (statuses or {}).get(key) or {}
    except (OSError, RuntimeError, ValueError, AttributeError):
        return 0
    status = str(last.get("status") or "")
    if not status:
        # 持久化 reservation 已存在（binding.followups）而队列条目缺失 = mark
        # 与 enqueue 之间崩溃/重启 → 同 attempt 幂等恢复。上限检查不得拦截
        # 该恢复（prev==MAX 时条目缺失同理可恢复，否则最后一次永久丢失）。
        return prev
    if status == "hold":
        # 门禁类 hold（plan_goal_inactive_or_changed 等）≠ owner 拒绝：准入
        # 修复后允许同 attempt 幂等重发；撤权/取消类 hold_reason 不在此列。
        reason = str(last.get("hold_reason") or "")
        if reason.startswith("plan_"):
            return prev
        return 0
    due = followup_next_due(last, prev, COORDINATION_FOLLOWUP_S)
    if due is not None and time.time() >= due:
        return prev + 1
    return 0  # queued/claimed/interject_pending 在途或状态不可信


def _binding_core_matches(binding: dict, expected_scope: dict) -> bool:
    """忽略 followups 演进字段（mark_plan_followup 持久化产生），核心字段与
    原 `binding.get("scope") != scope_binding(engine)` 校验同口径。"""
    if binding.get("kind") != "plan" or binding.get("acceptance_mode") != "confirmed_graph":
        return False
    return binding.get("scope") == expected_scope


def settle_plan(engine: Any, queue: Any, parent: dict, poke: Any, *, budget: int = DISPATCH_BATCH) -> dict:
    """Caller holds workspace_snapshot and has checked the existing admission barrier."""
    binding = parent.get("dispatch_binding") or {}
    if not enabled(engine) or binding.get("kind") != "plan" or not _binding_core_matches(binding, scope_binding(engine)) or binding.get("acceptance_mode") != "confirmed_graph" or parent.get("session_id"):
        return {"state":"hold", "reason":"plan_scope_or_binding_changed"}
    store = GoalStore(Path(engine.settings.data_dir)/"audit")
    tasks = TaskStore(Path(engine.settings.data_dir)/"audit")
    snapshot = store.dispatch_snapshot()
    active = {r.get("session_id"):r for r in snapshot.values() if r.get("status") == "active"}
    current = snapshot.get(parent["id"])
    if not current or current.get("status") != "active":
        return {"state":"hold", "reason":"parent_inactive"}
    # followups 演进字段忽略：mark_plan_followup 持久化 followups 后，调用方的
    # 旧快照 parent 与 store 最新行在 followups 上必然不同，不属于绑定变更。
    def _core(b):
        return {k: v for k, v in (b or {}).items() if k != "followups"}
    if _core(current.get("dispatch_binding")) != _core(binding):
        return {"state":"hold", "reason":"parent_inactive"}
    allowed = _allowed(engine)
    # Revalidate the frozen graph separately from current eligibility. A single
    # archived/foreign worker must not stop unrelated in-scope tasks.
    plan = normalize_tasks(binding["tasks"], {t["target_session"] for t in binding["tasks"]})
    result: dict[str, dict] = {}
    new_dispatches = 0
    for task in plan:
        tid, sid = task["id"], task["target_session"]
        gid = _child_id(parent, task)
        row = {"task_id":tid,"goal_id":gid,"target_session":sid}
        result[tid] = row
        if any(result[d]["state"] != "verified" for d in task["depends_on"]):
            row.update(state="waiting_dependencies")
            continue
        child = snapshot.get(gid)
        expected = child_binding(parent, task)
        # A completed worker can go offline/archive without invalidating its
        # already verified receipt. Eligibility only gates new execution.
        if child and child_verified(tasks,parent,child,task):
            row.update(state="verified")
            continue
        if sid not in allowed:
            row.update(state="hold",reason="worker_scope_unavailable")
            continue
        if new_dispatches >= budget:
            row.update(state="waiting_batch")
            continue
        if child is None:
            try:
                # Never change a session's active Goal while an unrelated Run
                # or an older queue item is still in flight. Reuse the actual
                # cross-process whole-Run management lease, not a local flag.
                with engine.session.management_lease(sid):
                    if queue.list_active(sid):
                        row.update(state="hold",reason="session_has_pending_queue")
                        continue
                    child = store.create_dispatch_goal(gid, task["instruction"], sid, binding=expected)
                snapshot[gid] = child
                if child.get("status") == "active":
                    active[sid] = child
            except SessionMutationBusyError:
                row.update(state="hold",reason="session_has_active_run")
                continue
            except ValueError as exc:
                row.update(state="hold",reason=str(exc))
                continue
        if not child_matches(parent,child,task):
            row.update(state="hold",reason="child_binding_conflict")
            continue
        if child.get("status") in {"active", "complete"}:
            # run_ended_unverified 主场景（P0-C 复核①）：Run 已结束（队列终态）或
            # 子 Goal 已 complete 但未验收 → 有界幂等证据驱动跟进（attempt 区分
            # 去重、退避节奏、非原指令重放、无新授权、不抢占其他任务派工——
            # 跟进计入本轮 DISPATCH_BATCH）。owner 已切换其他 Goal 时不派。
            workspace = queue.current_workspace_scope() or str((binding.get("scope") or {}).get("workspace", ""))
            # complete 子 Goal 的跟进发回原 target session（owner active 检查只
            # 适用于 active 子 Goal——complete 后该会话自然不再持有本 Goal）。
            attempt = _followup_attempt(queue, sid, gid, binding, workspace) if child.get("status") == "active" and active.get(sid, {}).get("id") == gid else (_followup_attempt(queue, sid, gid, binding, workspace) if child.get("status") == "complete" else 0)
            if attempt:
                if new_dispatches >= budget:
                    row.update(state="waiting_batch")  # batch 满如实标注，不冒充活动问题
                    continue
                new_attempt = store.mark_plan_followup(parent["id"], gid, scope=binding["scope"],
                                                       generation=GoalStore.generation_of(parent),
                                                       desired_attempt=attempt)
                if new_attempt is None:
                    # CAS 失败（parent/binding/scope/generation 不再匹配）：不设
                    # reservation 就入队会产生无据可依的队列项——本轮 hold，下轮
                    # 巡查以新事实重判。仅已有有效 reservation 的同 attempt 才
                    # 恢复入队（attempt==binding.followups 持久值时无需 mark）。
                    persisted = int((binding.get("followups") or {}).get(gid, {}).get("attempt") or 0)
                    if persisted != attempt:
                        row.update(state="hold", reason="followup_reservation_failed")
                        continue
                    new_attempt = attempt
                row.update(_enqueue_followup(queue,sid,gid,parent,child,task,poke,new_attempt))
                new_dispatches += 1
                continue
            # attempt=0（在途/退避未到/超限/owner 已切换）→ 落回既有 queued/hold 路径：
            # owner 仍持有时原 _enqueue 幂等去重保序，不重放已终态的操作。
        if child.get("status") != "active" or active.get(sid,{}).get("id") != gid:
            row.update(state="hold",reason="child_not_active_or_unverified")
            continue
        # Do not start a second run or retry a terminal operation. Queue authority
        # preserves terminal receipts even after compaction/restart.
        row.update(_enqueue(queue,sid,gid,_message(parent,child,task),poke))
        if row.get("duplicate") is False:
            new_dispatches += 1
    state = "active"
    if result and all(r["state"] == "verified" for r in result.values()):
        # Evidence aggregation lives here (caller side) — dependency inversion
        # breaks the former goal<->plan_goal_gate<->task_store runtime cycle.
        # Attribute access keeps monkeypatching in tests effective.
        audit_dir = Path(engine.settings.data_dir) / "audit"
        task_store = TaskStore(audit_dir)
        verified = _plan_goal_gate.aggregate_receipt(task_store, parent, snapshot)
        if verified is not None:
            closed = store.finalize_dispatch_plan(parent["id"],scope=binding["scope"],generation=GoalStore.generation_of(parent),verified=verified,task_store=task_store)
            state = "complete" if closed else "hold"
    return {"state":state,"goal_id":parent["id"],"tasks":list(result.values()),"new_dispatches":new_dispatches}


def settle_pending_plans(engine: Any, queue: Any, poke: Any, *, cursor: str = "") -> str:
    if not enabled(engine):
        return cursor
    # Rotate a bounded batch, not an admission quota. A large or blocked plan
    # cannot monopolize all later plans. Cursor is only a scheduling hint;
    # durable Goal and queue receipts remain authoritative after restart.
    store = GoalStore(Path(engine.settings.data_dir)/"audit")
    plans = sorted(store.active_dispatch_plans(),key=lambda r:r["id"])
    plans = [r for r in plans if r["id"] > cursor]+[r for r in plans if r["id"] <= cursor]
    remaining = DISPATCH_BATCH
    for parent in plans[:DISPATCH_BATCH]:
        cursor = parent["id"]
        try:
            with engine.workspace_snapshot():
                if parent["dispatch_binding"].get("scope") == scope_binding(engine):
                    result = settle_plan(engine,queue,parent,poke,budget=remaining)
                    remaining -= result.get("new_dispatches",0)
        except (OSError,RuntimeError,ValueError):
            logger.exception("confirmed plan held: %s",parent.get("id"))
        if remaining <= 0:
            break
    return cursor


def coordination_feedback(event_store: Any, sid: str, queue_id: str) -> dict:
    """Bounded exact ingress -> provider -> final reply -> terminal projection.

    Missing/rotated/corrupt evidence stays unconfirmed. Never use an unrelated
    assistant reply or infer business completion from a model's status hint.
    """
    if not event_store or not getattr(event_store, "enabled", False) or not queue_id:
        return {}
    try:
        paths = event_store._all_segment_paths(sid) if event_store._is_multi_segment(sid) else [event_store._path(sid)]
        remaining = 2 * 1024 * 1024
        chunks = []
        for name in reversed(paths[-2:]):
            with open(name, "rb") as stream:
                size = stream.seek(0, 2)
                start = max(0, size - remaining)
                stream.seek(start)
                raw = stream.read(remaining)
                remaining -= len(raw)
                if start:
                    raw = raw.partition(b"\n")[2]
                # A concurrently appended partial last line is not a receipt.
                chunks.append(raw[:raw.rfind(b"\n") + 1])
            if remaining <= 0:
                break
        proof: dict = {}
        final = None
        last_seq = 0
        for raw in reversed(chunks):
            for line in raw.splitlines():
                try:
                    event = json.loads(line)
                    seq = int(event["seq"])
                    payload = event.get("payload") or {}
                    typ = event.get("type")
                    if event.get("session_id") != sid or seq <= last_seq or not isinstance(payload, dict):
                        return {}
                    last_seq = seq
                except (ValueError, TypeError, KeyError, AttributeError):
                    # Corruption inside the matched turn makes its receipt uncertain.
                    if proof:
                        return {}
                    continue
                if typ == "message.appended" and payload.get("role") == "user":
                    if proof:
                        return proof  # never attribute a later user's response
                    if (payload.get("metadata") or {}).get("human_turn_queue_id") == queue_id:
                        proof = {"user_event_seq": seq}
                elif proof and typ == "provider.transport.opened":
                    proof["model_request_seq"] = seq
                elif proof and typ == "provider.transport.settled" and payload.get("outcome") == "success" and payload.get("status_code") == 200:
                    proof.update(model_feedback_seq=seq, model=str(payload.get("model_id") or "")[:128])
                elif proof and typ == "message.appended" and payload.get("role") == "assistant" and payload.get("content") and not payload.get("tool_calls"):
                    lines = str(payload["content"]).strip().splitlines()
                    if lines:
                        final = (seq, lines[-1].strip())
                elif proof and typ == "run.end":
                    proof.update(run_end_seq=seq, run_end_reason=str(payload.get("reason") or "")[:64])
                    if final and proof.get("model_feedback_seq") and final[0] > proof["model_feedback_seq"] and payload.get("reason") == "completed":
                        proof.update(final_reply_seq=final[0], final_reply_verified=True)
                        if final[1] in {"COORDINATION_STATUS=DONE", "COORDINATION_STATUS=WAITING", "COORDINATION_STATUS=IN_PROGRESS"}:
                            proof["status_hint"] = final[1].split("=")[1]
                    return proof
        return proof
    except (OSError, ValueError, TypeError, AttributeError):
        return {}


def settle_coordination_cases(engine: Any, queue: Any, poke: Any) -> None:
    """Reuse existing recovery tick; no coordinator model or new polling thread."""
    if not callable(getattr(engine, "workspace_snapshot", None)):
        return
    with engine.workspace_snapshot():
        scope = scope_binding(engine)["workspace"]
        cases = queue.coordination_cases(scope, due_only=True, limit=DISPATCH_BATCH)
        if not cases:
            return
        allowed = _allowed(engine)
        for case in cases:
            sid = case["session_id"]
            if sid not in allowed:
                queue.reconcile_coordination(case, {}, may_follow=False, eligible=False)
                continue
            try:
                proof = coordination_feedback(getattr(engine, "_event_store", None), sid, case.get("queue_id") or "") if case.get("queue_status") != "queued" else {}
                runner = getattr(engine, "runner", None)
                may_follow = runner is not None and not runner.is_running(sid) and not runner.is_sync_active(sid)
                result = queue.reconcile_coordination(case, proof, may_follow=may_follow)
                if result == "followup_queued":
                    poke(sid)
            except (OSError, RuntimeError, ValueError):
                logger.exception("coordination case held: %s", case.get("case_id"))
