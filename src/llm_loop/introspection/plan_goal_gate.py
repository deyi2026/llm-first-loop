"""Read-only completion checks for explicitly confirmed plan Goals."""
from __future__ import annotations

import hashlib
import json
import math

from llm_loop.introspection.goal import GoalStore
from llm_loop.introspection.task_evidence import _refs_digest
from llm_loop.introspection.task_store import TaskStore

# 跟进 attempt 上限（gate 是安全执行点；plan_dispatch/task_center_projection
# 从本常量 import，防止多字面量漂移）。
MAX_FOLLOWUP_ATTEMPTS = 3


def followup_next_due(receipt: dict, attempt: int, delay_s: float) -> float | None:
    """A new bounded evidence-only inquiry, never replay a terminal operation."""
    if not 1 <= attempt < MAX_FOLLOWUP_ATTEMPTS:
        return None
    status = receipt.get("status")
    if status != "completed" and not (
        status == "failed" and receipt.get("run_reason") in {"transport", "llm_error"}
    ):
        return None
    try:
        terminal = float(receipt.get("terminal_at") or 0)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(terminal) or terminal <= 0:
        return None
    return terminal + delay_s * (2 ** min(attempt - 1, 3))


def child_binding(parent: dict, task: dict) -> dict:
    return {"kind":"task", "scope":parent["dispatch_binding"]["scope"], "parent_goal_id":parent["id"],
            "parent_generation":GoalStore.generation_of(parent), "task_id":task["id"]}


def child_matches(parent: dict, child: dict, task: dict) -> bool:
    return (child.get("dispatch_binding") == child_binding(parent, task)
            and child.get("session_id") == task["target_session"]
            and child.get("objective") == task["instruction"])


def task_evidence_ready(store: TaskStore, gid: str, task: dict) -> bool:
    # TaskStore's general display replay skips corrupt lines. Scheduling is an
    # authority decision, so reject damaged/changed task ledgers rather than
    # accepting an older verified row. Reuse its canonical path and replay.
    path = store._path(gid)
    try:
        before = path.stat()
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                if not isinstance(row,dict) or row.get("goal_id") != gid or not row.get("task_id"):
                    return False
        rows = store.list_for_goal(gid)
        after = path.stat()
        if (before.st_ino,before.st_size,before.st_mtime_ns) != (after.st_ino,after.st_size,after.st_mtime_ns):
            return False
    except (OSError,ValueError,TypeError,AttributeError):
        return False
    def verified(t):
        return bool(t.evidence_refs and t.evidence_verification_status == "verified" and t.evidence_verified_at
                    and t.evidence_refs_digest == _refs_digest(t.evidence_refs) and not t.premise_stale
                    and not t.acceptance_revised)
    # Keep the ordinary Goal terminal semantics for auxiliary tasks. A
    # legitimately cancelled optional task or non-evidence bookkeeping must
    # not introduce a second, stricter completion policy. The exact confirmed
    # acceptance task itself must be done with valid evidence.
    # The confirmed graph, not the model-supplied evidence_required hint,
    # makes this exact acceptance task evidence-mandatory. Never reject a
    # genuinely verified receipt merely because that optional hint was omitted.
    return (bool(rows) and all(t.status in {"done","failed","cancelled"} for t in rows)
            and all(verified(t) for t in rows if t.evidence_required and t.status != "cancelled")
            and any(t.status == "done" and verified(t)
                    and t.title == task["title"] and t.acceptance == task["acceptance"] for t in rows))


def child_verified(store: TaskStore, parent: dict, child: dict, task: dict) -> bool:
    return child_matches(parent,child,task) and child.get("status") == "complete" and task_evidence_ready(store,child["id"],task)


def aggregate_receipt(store: TaskStore, parent: dict, snapshot: dict[str,dict]) -> tuple[dict,list] | None:
    """Mechanical aggregation of the exact user-confirmed acceptance graph.

    Child Goals have already passed their ordinary completion gates. Recheck
    ledger integrity and versions; no new model, evidence or claim is minted.
    """
    plan = parent["dispatch_binding"].get("tasks") or []
    if not plan:
        return None
    children = []
    stamps = []
    verified = set()
    try:
        for task in plan:
            gid = parent["id"]+"-"+task["id"]
            child = snapshot.get(gid)
            if task["id"] in verified or not set(task["depends_on"]) <= verified or not child:
                return None
            path = store._path(gid)
            before = path.stat()
            if not child_verified(store,parent,child,task):
                return None
            stamp = (before.st_ino,before.st_size,before.st_mtime_ns)
            stamps.append((path,stamp))
            children.append({"goal_id":gid,"generation":GoalStore.generation_of(child),"version":GoalStore.version_of(child),"task_ledger_sha256":hashlib.sha256(path.read_bytes()).hexdigest()})
            verified.add(task["id"])
        for path,stamp in stamps:
            st = path.stat()
            if stamp != (st.st_ino,st.st_size,st.st_mtime_ns):
                return None
    except (OSError,ValueError,TypeError,KeyError,AttributeError):
        return None
    return {"authority":"confirmed_graph_verified_children", "graph_sha256":hashlib.sha256(json.dumps(plan,sort_keys=True,ensure_ascii=False).encode()).hexdigest(),"children":children}, stamps


def dispatch_completion_reason(audit_dir: str, gid: str) -> str:
    """Additional gate; never substitutes for existing evidence/spec/REQ gates."""
    goals = GoalStore(audit_dir)
    goal = goals.get(gid)
    if goal is None:
        return ""
    binding = goal.get("dispatch_binding")
    if not binding:
        return ""
    tasks = TaskStore(audit_dir)
    if binding.get("kind") == "task":
        parent = goals.get(binding["parent_goal_id"])
        if not parent or parent.get("status") != "active":
            return "plan_parent_inactive"
        task = next((t for t in parent["dispatch_binding"]["tasks"] if t["id"] == binding["task_id"]), None)
        if not task or not child_matches(parent,goal,task) or not task_evidence_ready(tasks,gid,task):
            return "plan_task_evidence_missing"
        for dep in task["depends_on"]:
            predecessor = next(t for t in parent["dispatch_binding"]["tasks"] if t["id"] == dep)
            child = goals.get(parent["id"]+"-"+dep)
            if not child or not child_verified(tasks,parent,child,predecessor):
                return "plan_dependency_unverified"
        return ""
    if binding.get("kind") == "plan":
        return "aggregate_plan_requires_verified_graph"
    return "plan_binding_invalid"


def planned_queue_admission(audit_dir: str, item: dict) -> str:
    """Read-only check at the shared queue claim boundary. No goal lock acquired.

    A queued intent does not outlive its parent/child Goal authority. Existing
    accepted Runs are not cancelled or replayed by this check.
    """
    try:
        msg = json.loads(item["message"])
        goals = GoalStore(audit_dir)
        goal = goals.get(msg["goal_id"])
        if (not goal or goal.get("status") != "active" or goal.get("session_id") != item.get("session_id")
                or GoalStore.generation_of(goal) != msg.get("goal_generation")):
            return "plan_goal_inactive_or_changed"
        if goals.active_identity(goal["session_id"]) != (goal["id"],GoalStore.generation_of(goal)):
            return "plan_goal_owner_changed"
        binding = goal.get("dispatch_binding") or {}
        scope = binding.get("scope") or {}
        from pathlib import Path
        if not item.get("workspace_scope") or scope.get("workspace") != str(Path(item["workspace_scope"]).resolve()):
            return "plan_workspace_mismatch"
        if binding.get("kind") != "task" or item.get("origin_operation_id") != goal["id"] or msg.get("kind") != "confirmed_plan_task":
            return "plan_operation_mismatch"
        parent = goals.get(binding["parent_goal_id"])
        if not parent or parent.get("status") != "active":
            return "plan_parent_inactive"
        if parent.get("session_id") or (parent.get("dispatch_binding") or {}).get("acceptance_mode") != "confirmed_graph":
            return "plan_parent_binding_invalid"
        task = next((t for t in parent["dispatch_binding"]["tasks"] if t["id"] == binding["task_id"]),None)
        if not task or msg.get("task") != task or not child_matches(parent,goal,task):
            return "plan_binding_conflict"
        for dep in task["depends_on"]:
            pred = next(t for t in parent["dispatch_binding"]["tasks"] if t["id"] == dep)
            child = goals.get(parent["id"]+"-"+dep)
            if not child or not child_verified(TaskStore(audit_dir),parent,child,pred):
                return "plan_dependency_unverified"
        return ""
    except (OSError,RuntimeError,ValueError,TypeError,KeyError,AttributeError,StopIteration):
        return "plan_authority_unavailable"


def planned_followup_admission(audit_dir: str, item: dict) -> str:
    """Claim-boundary admission for a bounded acceptance follow-up item.

    Follow-up messages carry no new authorization, but they must still inherit
    the plan's authority chain: child Goal active and owned, scope unchanged,
    parent plan active with confirmed_graph, and the follow-up attempt key must
    match the persisted reservation in the parent's dispatch_binding (so a
    forged or replayed attempt cannot claim). Any mismatch holds the item.
    """
    try:
        msg = json.loads(item["message"])
        if msg.get("kind") != "plan_followup":
            return "plan_operation_mismatch"
        goals = GoalStore(audit_dir)
        child = goals.get(msg["goal_id"])
        # 跟进的两种合法子状态：active（Run 结束未验收）与 complete（结束但证据
        # 缺口）——confirmed_graph 绑定下 complete-未验收是声明的 P0-C 主场景。
        # owner 归属判定按状态分叉：active 要求 active_identity 精确指向本
        # Goal（owner 未切换）；complete 后该 Goal 已自然脱离 active 表，
        # 只要求该会话当前不持有**其他** dispatch Goal（无其他 active owner
        # 即无抢先者），不复活已关闭目标、不伪造证据。
        if (not child or child.get("status") not in {"active", "complete"} or child.get("session_id") != item.get("session_id")):
            return "plan_goal_inactive_or_changed"
        held = goals.active_identity(child["session_id"])
        generation = GoalStore.generation_of(child)
        if child.get("status") == "active":
            if held != (child["id"], generation):
                return "plan_goal_owner_changed"
        elif held is not None and held != (child["id"], generation):
            return "plan_goal_owner_changed"
        parent = goals.get(msg["parent_goal_id"])
        if not parent or parent.get("status") != "active" or parent.get("session_id"):
            return "plan_parent_inactive"
        if GoalStore.generation_of(parent) != msg.get("parent_generation"):
            return "plan_parent_inactive"
        binding = parent.get("dispatch_binding") or {}
        scope = binding.get("scope") or {}
        from pathlib import Path
        if not item.get("workspace_scope") or scope.get("workspace") != str(Path(item["workspace_scope"]).resolve()):
            return "plan_workspace_mismatch"
        if binding.get("kind") != "plan" or binding.get("acceptance_mode") != "confirmed_graph":
            return "plan_parent_binding_invalid"
        task = next((t for t in binding.get("tasks", []) if child["id"] == f"{parent['id']}-{t['id']}"), None)
        if not task or not child_matches(parent, child, task):
            return "plan_binding_conflict"
        # 依赖必须真实验收过（复用 child_verified，与 settle 同一口径）——仅
        # complete 不够：证据账本损坏/被篡改时不得放行依赖方跟进领取。
        from llm_loop.introspection.task_store import TaskStore
        dep_store = TaskStore(audit_dir)
        for dep in task["depends_on"]:
            pred = next(t for t in binding["tasks"] if t["id"] == dep)
            dep_child = goals.get(parent["id"]+"-"+dep)
            if not dep_child or not child_verified(dep_store, parent, dep_child, pred):
                return "plan_dependency_unverified"
        followups = binding.get("followups") or {}
        child_id = msg["goal_id"]
        entry = followups.get(child_id) or {}
        attempt = int(entry.get("attempt") or 0)
        # 上限与写入侧 MAX_FOLLOWUP_ATTEMPTS(=3) 统一，防止双口径。
        if not 1 <= attempt <= MAX_FOLLOWUP_ATTEMPTS or item.get("origin_operation_id") != f"{child_id}:followup:{attempt}":
            return "plan_operation_mismatch"
        if not entry.get("at"):
            return "plan_followup_reservation_missing"
        return ""
    except (OSError,RuntimeError,ValueError,TypeError,KeyError,AttributeError,StopIteration):
        return "plan_authority_unavailable"
