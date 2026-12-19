#!/usr/bin/env python3
"""One-off Owner-authorized managed migration for 2026-12-20 Goal closure.

Scope:
- Reads the Phase-0 preflight evidence/action package.
- Re-validates current Goal/Task values and owner-scoped Evidence refs with the
  real TaskEvidenceVerifier before any write.
- Dry-run by default. With --apply:
  * takes a fresh backup (goals/tasks/evolution/lanes + SHA256 manifest);
  * creates any carry task declared by Phase-0 preflight (append-only);
  * records Owner-authorized evolution completion through EvolutionExecutor;
  * advances tasks through the real TaskStore transition matrix (append-only);
  * writes a closeout checkpoint and completes each Goal with expected_version CAS;
  * writes a JSON/Markdown audit receipt.

This script deliberately does not edit goals.jsonl/tasks directly and does not
change blocked Goals or the status-machine semantics.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from llm_loop.introspection.evolution import EvolutionStore  # noqa: E402
from llm_loop.introspection.evolution_exec import EvolutionExecutor  # noqa: E402
from llm_loop.introspection.goal import GoalStore, GoalVersionConflictError  # noqa: E402
from llm_loop.introspection.task_evidence import TaskEvidenceVerifier  # noqa: E402
from llm_loop.introspection.task_store import ALLOWED_TRANSITIONS, TaskStore  # noqa: E402
from llm_loop.memory.evidence import BlobStore, EvidenceLedgerStore, OwnerScope  # noqa: E402

AUDIT = Path(os.environ.get("LFL_GOAL_CLOSURE_AUDIT_DIR") or (ROOT / "data/audit")).resolve()
DEFAULT_PLAN = ROOT / "docs/governance/receipts/20261220-goal-closure-preflight.json"
DEFAULT_RECEIPT = Path(os.environ.get("LFL_GOAL_CLOSURE_RECEIPT") or (ROOT / "docs/governance/receipts/20261220-goal-closure-managed-migration.json")).resolve()
BACKUP_ROOT = Path(os.environ.get("LFL_GOAL_CLOSURE_BACKUP_ROOT") or (ROOT / "data/backups")).resolve()


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def dump_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def allowed_session_ids() -> set[str]:
    sessions_dir = ROOT / "data/sessions" / ("--" + str(ROOT).lstrip("/").replace("/", "-") + "--")
    allowed: set[str] = set()
    if not sessions_dir.exists():
        return allowed
    import re

    for p in sessions_dir.glob("*.json"):
        if p.name.startswith("_"):
            continue
        head = p.read_bytes()[:3000].decode("utf-8", "ignore")
        m = re.search(r'"status"\s*:\s*"(active|archived)"', head)
        if m and m.group(1) == "active":
            allowed.add(p.name[:-5])
    return allowed


def visible_status_counts(goal_store: GoalStore) -> dict[str, int]:
    from collections import Counter

    allowed = allowed_session_ids()
    goals = load_jsonl(AUDIT / "goals.jsonl")
    visible = [g for g in goals if g.get("session_id") in allowed]
    return dict(Counter(str(g.get("status") or "") for g in visible))


def load_jsonl(path: Path) -> list[dict]:
    out: list[dict] = []
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            out.append(json.loads(line))
    return out


def live_claim_conflicts(target_pairs: set[tuple[str, str]]) -> list[dict]:
    """Return active (non-expired) claims touching target goal/task pairs."""
    now_ms = int(datetime.now().timestamp() * 1000)
    conflicts: list[dict] = []
    claims_dir = AUDIT / "claims"
    if not claims_dir.exists():
        return conflicts
    for path in claims_dir.glob("*.jsonl"):
        for rec in load_jsonl(path):
            if rec.get("state") != "active":
                continue
            expires = rec.get("expires_ms")
            if not isinstance(expires, (int, float)) or expires <= now_ms:
                continue
            pair = (str(rec.get("goal_id") or ""), str(rec.get("task_id") or ""))
            if pair in target_pairs or (pair[0], "") in target_pairs:
                conflicts.append({"claim_id": rec.get("claim_id"), "goal_id": pair[0], "task_id": pair[1], "expires_ms": expires, "holder": rec.get("holder")})
    return conflicts


def make_verifier(session_id: str) -> tuple[TaskEvidenceVerifier, OwnerScope]:
    scope = OwnerScope(workspace_id=str(ROOT), session_id=session_id)
    blobs = BlobStore(ROOT / "data/evidence/blobs")
    ledger = EvidenceLedgerStore(ROOT / "data/evidence/ledger")
    verifier = TaskEvidenceVerifier(blobs, ledger, owner_resolver=lambda s=scope: s)
    return verifier, scope


def validate_spec_archive(decl: Any, spec_ref: str) -> str | None:
    if not spec_ref:
        return None
    if not isinstance(decl, dict):
        return "spec_archive missing for goal with spec_change_ref"
    applicable = decl.get("applicable")
    if applicable is False:
        if not str(decl.get("reason") or "").strip():
            return "spec_archive applicable=false requires reason"
        return None
    merged = decl.get("merged_docs")
    if not (str(decl.get("result_doc") or "").strip() and isinstance(merged, list) and [str(x).strip() for x in merged if str(x).strip()]):
        return "spec_archive applicable=true requires result_doc + merged_docs"
    return None


def validate(plan: dict) -> dict:
    """Fail-closed validation; no writes."""
    errors: list[str] = []
    goal_store = GoalStore(AUDIT)
    blobs = BlobStore(ROOT / "data/evidence/blobs")
    ledger = EvidenceLedgerStore(ROOT / "data/evidence/ledger")
    results: dict[str, dict] = {}
    target_pairs: set[tuple[str, str]] = set()

    # Baseline target pairs for claim conflict check
    for gid, action in plan["actions"].items():
        for tid in list(action.get("done_tasks", {})) + list(action.get("cancel_tasks", {})):
            target_pairs.add((gid, tid))

    conflicts = live_claim_conflicts(target_pairs)
    if conflicts:
        errors.append(f"live claims touching target tasks: {conflicts[:3]}")

    for gid, action in sorted(plan["actions"].items()):
        disp = action["disposition"]
        goal = goal_store.get(gid)
        if goal is None:
            errors.append(f"{gid}: goal missing")
            continue
        current_version = GoalStore.version_of(goal)
        current_status = str(goal.get("status") or "")
        if disp == "BLOCKED_NO_ACTION":
            if current_status != "blocked":
                errors.append(f"{gid}: blocked goal changed to {current_status}")
            results[gid] = {"disposition": disp, "status_before": current_status, "version_before": current_version, "no_action": True, "note": action.get("note", "")}
            continue
        marker = str(action["checkpoint"]["what"]).split(":", 1)[0]
        cps = goal.get("checkpoints") or []
        looks_closed = current_status == "complete" and cps and str(cps[-1].get("what", "")).startswith(marker)
        if looks_closed:
            results[gid] = {"disposition": disp, "status_before": "complete", "version_before": current_version, "already_closed": True}
            continue
        if current_status != "active":
            errors.append(f"{gid}: expected active, got {current_status}")
            continue
        if current_version != int(action["expected_version"]):
            errors.append(f"{gid}: version changed expected={action['expected_version']} current={current_version}")
            continue
        sid = str(goal.get("session_id") or "")
        if sid != action["session_id"]:
            errors.append(f"{gid}: owner session changed")
            continue

        verifier, _scope = make_verifier(sid)
        ts = TaskStore(AUDIT, evidence_verifier=verifier)
        current_tasks = {t.task_id: t for t in ts.list_for_goal(gid)}
        baseline = action.get("tasks_baseline") or {}
        if set(current_tasks) != set(baseline):
            errors.append(f"{gid}: task set changed baseline={sorted(baseline)} current={sorted(current_tasks)}")
            continue
        for tid, st in baseline.items():
            if current_tasks[tid].status != st:
                errors.append(f"{gid}/{tid}: status changed expected={st} current={current_tasks[tid].status}")

        # Simulate transitions and evidence gate
        final_status = {tid: t.status for tid, t in current_tasks.items()}
        all_refs: list[str] = []
        planned_done: dict[str, list[str]] = {}
        for tid, meta in action.get("done_tasks", {}).items():
            old = final_status.get(tid)
            if old == "pending":
                if ("pending", "in_progress") not in ALLOWED_TRANSITIONS or ("in_progress", "done") not in ALLOWED_TRANSITIONS:
                    errors.append(f"{gid}/{tid}: no legal pending→done path")
                final_status[tid] = "done"
            elif old == "blocked":
                if ("blocked", "in_progress") not in ALLOWED_TRANSITIONS or ("in_progress", "done") not in ALLOWED_TRANSITIONS:
                    errors.append(f"{gid}/{tid}: no legal blocked→done path")
                final_status[tid] = "done"
            elif old == "in_progress":
                if ("in_progress", "done") not in ALLOWED_TRANSITIONS:
                    errors.append(f"{gid}/{tid}: no legal in_progress→done path")
                final_status[tid] = "done"
            else:
                errors.append(f"{gid}/{tid}: cannot mark done from {old}")
            refs = [str(r) for r in (meta.get("evidence_refs") or [])]
            if meta.get("evidence_required"):
                if not refs:
                    errors.append(f"{gid}/{tid}: evidence_required done task has no evidence_refs")
                else:
                    rep = verifier.verify(refs)
                    if rep.status != "verified":
                        errors.append(f"{gid}/{tid}: evidence verification failed status={rep.status} failing={rep.failing_ref}")
                    all_refs.extend(refs)
            planned_done[tid] = refs
        for tid, reason in action.get("cancel_tasks", {}).items():
            old = final_status.get(tid)
            if (old, "cancelled") not in ALLOWED_TRANSITIONS:
                errors.append(f"{gid}/{tid}: illegal cancel from {old}")
            if not str(reason or "").strip():
                errors.append(f"{gid}/{tid}: cancel requires reason")
            final_status[tid] = "cancelled"
        open_tasks = [tid for tid, st in final_status.items() if st in ("pending", "in_progress", "blocked")]
        if open_tasks:
            errors.append(f"{gid}: open tasks remain after plan: {open_tasks}")
        done_after = [tid for tid, st in final_status.items() if st == "done"]
        for tid in done_after:
            t = current_tasks[tid]
            if t.evidence_required and tid not in planned_done:
                if t.evidence_verification_status != "verified":
                    errors.append(f"{gid}/{tid}: existing done evidence_required task not verified")
        self_refs = [str(r) for r in (action.get("self_evidence_refs") or [])]
        if not done_after:
            if not self_refs:
                errors.append(f"{gid}: zero done tasks and no self_evidence_refs")
            else:
                rep = verifier.verify(self_refs)
                if rep.status != "verified":
                    errors.append(f"{gid}: self evidence verification failed status={rep.status} failing={rep.failing_ref}")
                all_refs.extend(self_refs)
        # Every ref we plan to rely on must verify under this owner scope.
        if all_refs:
            rep = verifier.verify(all_refs)
            if rep.status != "verified":
                errors.append(f"{gid}: combined evidence verification failed {rep.status} {rep.failing_ref}")
        spec_err = validate_spec_archive(action.get("spec_archive"), str(goal.get("spec_change_ref") or ""))
        if spec_err:
            errors.append(f"{gid}: {spec_err}")
        results[gid] = {
            "disposition": disp,
            "status_before": current_status,
            "version_before": current_version,
            "session_id": sid,
            "final_task_statuses": final_status,
            "done_after_count": len(done_after),
            "self_evidence_refs": self_refs,
            "planned_done": planned_done,
            "checkpoint": action["checkpoint"],
        }

    # Carry task validation
    carry = plan.get("carry_task_creation")
    if carry:
        ts = TaskStore(AUDIT)
        tasks = {t.task_id: t for t in ts.list_for_goal(carry["goal_id"])}
        expected_id = carry["task_id_expected"]
        if expected_id in tasks:
            t = tasks[expected_id]
            if t.title != carry["title"] or list(t.acceptance) != list(carry["acceptance"]):
                errors.append("carry task exists with different content")
        else:
            seq = 1 + max((int(tid.rsplit("-", 1)[-1]) for tid in tasks if tid.rsplit("-", 1)[-1].isdigit()), default=0)
            actual_id = f"TASK-{carry['goal_id'].rsplit('-', 1)[-1]}-{seq:03d}"
            if actual_id != expected_id:
                errors.append(f"carry task id mismatch expected={expected_id} actual_next={actual_id}")
        goal = GoalStore(AUDIT).get(carry["goal_id"])
        if not goal or goal.get("status") != "active":
            errors.append(f"carry goal {carry['goal_id']} is not active")

    # Evolution completions validation
    evo_store = EvolutionStore(AUDIT)
    evo_by_id = {e.get("id"): e for e in evo_store.list()}
    for ec in plan.get("evolution_completions", []):
        entry = evo_by_id.get(ec["suggestion_id"])
        if entry is None:
            errors.append(f"evolution suggestion missing: {ec['suggestion_id']}")
            continue
        st = entry.get("status")
        if st not in ("executing", "executed"):
            errors.append(f"evolution suggestion {ec['suggestion_id']} status={st}, cannot complete")
        if entry.get("session_id") and entry.get("session_id") != ec["owner_session_id"]:
            errors.append(f"evolution suggestion {ec['suggestion_id']} owner mismatch")
        verifier, _ = make_verifier(ec["owner_session_id"])
        rep = verifier.verify(ec.get("evidence_refs") or [])
        if rep.status != "verified":
            errors.append(f"evolution {ec['suggestion_id']} evidence failed status={rep.status}")

    return {"errors": errors, "results": results, "visible_counts_now": visible_status_counts(goal_store)}


def take_backup(plan_path: Path, script_path: Path) -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    root = BACKUP_ROOT / f"goal-closure-20261220-apply-{stamp}"
    (root / "tasks.before").mkdir(parents=True, exist_ok=False)
    files: dict[str, Any] = {}

    def copy_one(src: Path, dst_name: str) -> None:
        if not src.exists():
            return
        dst = root / dst_name
        shutil.copy2(src, dst)
        files[str(src.relative_to(ROOT))] = {
            "snapshot": str(dst.relative_to(ROOT)),
            "sha256": sha256_file(dst),
            "bytes": dst.stat().st_size,
        }

    copy_one(AUDIT / "goals.jsonl", "goals.before.jsonl")
    copy_one(AUDIT / "evolution_suggestions.jsonl", "evolution_suggestions.before.jsonl")
    copy_one(AUDIT / "evolution_exec_log.jsonl", "evolution_exec_log.before.jsonl")
    copy_one(AUDIT / "lanes.jsonl", "lanes.before.jsonl")
    n = 0
    for src in sorted((AUDIT / "tasks").glob("*.jsonl")):
        shutil.copy2(src, root / "tasks.before" / src.name)
        n += 1
    files["data/audit/tasks"] = {"snapshot": str((root / "tasks.before").relative_to(ROOT)), "file_count": n}
    manifest = {
        "purpose": "goal-closure-20261220 managed migration pre-apply backup",
        "created_at": now_iso(),
        "git_head": git_head(),
        "plan_path": str(plan_path.relative_to(ROOT)),
        "plan_sha256": sha256_file(plan_path),
        "script_path": str(script_path.relative_to(ROOT)),
        "script_sha256": sha256_file(script_path),
        "files": files,
    }
    dump_json(root / "manifest.json", manifest)
    files["manifest.json"] = {"snapshot": str((root / "manifest.json").relative_to(ROOT)), "sha256": sha256_file(root / "manifest.json"), "bytes": (root / "manifest.json").stat().st_size}
    manifest["files"] = files
    dump_json(root / "manifest.json", manifest)
    return root


def git_head() -> str:
    import subprocess

    try:
        return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    except Exception:
        return ""


def ensure_carry_task(plan: dict) -> dict | None:
    carry = plan.get("carry_task_creation")
    if not carry:
        return None
    from llm_loop.introspection.task_store import TaskStore

    ts = TaskStore(AUDIT)
    gid = carry["goal_id"]
    tasks = {t.task_id: t for t in ts.list_for_goal(gid)}
    tid = carry["task_id_expected"]
    if tid in tasks:
        t = tasks[tid]
        if t.title != carry["title"] or list(t.acceptance) != list(carry["acceptance"]):
            raise RuntimeError(f"carry task exists with different content: {tid}")
        return {"task_id": tid, "created": False, "status": t.status}
    created = ts.create(
        gid,
        carry["title"],
        acceptance=list(carry["acceptance"]),
        done_when=list(carry.get("done_when") or []),
        evidence_required=bool(carry.get("evidence_required", True)),
    )
    if created.task_id != tid:
        raise RuntimeError(f"carry task id mismatch: expected {tid}, got {created.task_id}")
    return {"task_id": created.task_id, "created": True, "status": created.status}


def apply_evolution(plan: dict) -> list[dict]:
    store = EvolutionStore(AUDIT)
    executor = EvolutionExecutor(exec_level=0, store=store, audit_dir=AUDIT)
    outcomes: list[dict] = []
    for ec in plan.get("evolution_completions", []):
        sid = ec["suggestion_id"]
        before = next((e for e in store.list() if e.get("id") == sid), None)
        if before is None:
            raise RuntimeError(f"evolution suggestion missing: {sid}")
        if before.get("status") == "executed":
            outcomes.append({"suggestion_id": sid, "status_before": "executed", "already": True})
            continue
        if before.get("status") != "executing":
            raise RuntimeError(f"evolution suggestion {sid} status={before.get('status')}")
        outcome = executor.complete(
            sid,
            actions=[],
            note=ec["note"],
            owner_session_id=ec["owner_session_id"],
            evidence_refs=list(ec.get("evidence_refs") or []),
        )
        after = next((e for e in store.list() if e.get("id") == sid), None)
        if outcome.error or not after or after.get("status") != "executed":
            raise RuntimeError(f"evolution complete failed for {sid}: error={outcome.error!r} status={after.get('status') if after else None}")
        outcomes.append({"suggestion_id": sid, "status_before": "executing", "status_after": "executed", "executor": outcome.executor, "verify_result": outcome.verify_result, "evidence_refs": ec.get("evidence_refs") or [], "note": ec["note"], "ts": outcome.ts_end})
    return outcomes


def apply_actions(plan: dict, validated: dict) -> dict:
    goal_store = GoalStore(AUDIT)
    results: dict[str, dict] = {}
    for gid, action in sorted(plan["actions"].items()):
        disp = action["disposition"]
        if disp == "BLOCKED_NO_ACTION":
            g = goal_store.get(gid) or {}
            results[gid] = {"disposition": disp, "no_action": True, "status": g.get("status"), "version_after": GoalStore.version_of(g), "note": action.get("note", "")}
            continue
        vinfo = validated["results"].get(gid) or {}
        if vinfo.get("already_closed"):
            results[gid] = {"disposition": disp, "already_closed": True}
            continue
        sid = action["session_id"]
        verifier, _ = make_verifier(sid)
        ts = TaskStore(AUDIT, evidence_verifier=verifier)
        task_ops: list[dict] = []
        for tid, reason in action.get("cancel_tasks", {}).items():
            before = ts.get(gid, tid)
            if before is None:
                raise RuntimeError(f"{gid}/{tid}: task missing at apply")
            if before.status != action["tasks_baseline"][tid]:
                raise RuntimeError(f"{gid}/{tid}: baseline mismatch before cancel: {before.status}")
            ts.update(gid, tid, status="cancelled")
            ts.update(gid, tid, blocked_reason=str(reason))
            after = ts.get(gid, tid)
            task_ops.append({"task_id": tid, "action": "cancel", "before": before.status, "after": after.status, "reason": reason})
        for tid, meta in action.get("done_tasks", {}).items():
            before = ts.get(gid, tid)
            if before is None:
                raise RuntimeError(f"{gid}/{tid}: task missing at apply")
            old = before.status
            if old in ("pending", "blocked"):
                ts.update(gid, tid, status="in_progress")
            elif old != "in_progress":
                raise RuntimeError(f"{gid}/{tid}: cannot done from {old}")
            refs = list(meta.get("evidence_refs") or [])
            if refs:
                ts.update(gid, tid, status="done", evidence_refs=refs)
            else:
                ts.update(gid, tid, status="done")
            after = ts.get(gid, tid)
            if after is None or after.status != "done":
                raise RuntimeError(f"{gid}/{tid}: done write did not persist")
            if after.evidence_required and after.evidence_verification_status != "verified":
                raise RuntimeError(f"{gid}/{tid}: evidence verification status={after.evidence_verification_status}")
            task_ops.append({"task_id": tid, "action": "done", "before": old, "after": after.status, "evidence_refs": refs, "evidence_verification_status": after.evidence_verification_status})
        # post-task gate equivalence
        final_tasks = {t.task_id: t for t in ts.list_for_goal(gid)}
        open_tasks = [tid for tid, t in final_tasks.items() if t.status in ("pending", "in_progress", "blocked")]
        if open_tasks:
            raise RuntimeError(f"{gid}: open tasks remain: {open_tasks}")
        for tid, t in final_tasks.items():
            if t.status != "cancelled" and t.evidence_required and t.evidence_verification_status != "verified":
                raise RuntimeError(f"{gid}/{tid}: evidence gate not satisfied")
        done_count = sum(1 for t in final_tasks.values() if t.status == "done")
        self_refs = list(action.get("self_evidence_refs") or [])
        if done_count == 0:
            if not self_refs:
                raise RuntimeError(f"{gid}: no done task and no self evidence")
            rep = verifier.verify(self_refs)
            if rep.status != "verified":
                raise RuntimeError(f"{gid}: self evidence failed {rep.status}")
        goal_now = goal_store.get(gid) or {}
        version_now = GoalStore.version_of(goal_now)
        if str(goal_now.get("status")) != "active" or version_now != int(action["expected_version"]):
            raise RuntimeError(f"{gid}: pre-checkpoint CAS precondition failed status={goal_now.get('status')} version={version_now} expected={action['expected_version']}")
        cp = action["checkpoint"]
        after_cp = goal_store.checkpoint(
            gid,
            what=cp["what"],
            evidence=cp["evidence"],
            path=cp["path"],
            next_step=cp["next"],
            expected_version=int(action["expected_version"]),
        )
        if after_cp is None:
            raise RuntimeError(f"{gid}: checkpoint returned None")
        cp_version = GoalStore.version_of(after_cp)
        if cp_version != int(action["expected_version"]) + 1:
            raise RuntimeError(f"{gid}: checkpoint version {cp_version} unexpected")
        spec_archive = action.get("spec_archive")
        if spec_archive is not None:
            spec_archive = dict(spec_archive)
            spec_archive["recorded_at"] = now_iso()
        try:
            completed = goal_store.update(
                gid,
                "complete",
                reason=cp["what"],
                spec_archive=spec_archive,
                expected_version=cp_version,
            )
        except GoalVersionConflictError as exc:
            raise RuntimeError(f"{gid}: version conflict at complete: {exc}") from exc
        if completed is None or completed.get("status") != "complete":
            raise RuntimeError(f"{gid}: complete write did not persist")
        results[gid] = {
            "disposition": disp,
            "status_before": "active",
            "status_after": "complete",
            "version_before": int(action["expected_version"]),
            "version_after": GoalStore.version_of(completed),
            "checkpoint_ts": (completed.get("checkpoints") or [{}])[-1].get("ts"),
            "checkpoint_what": (completed.get("checkpoints") or [{}])[-1].get("what"),
            "task_ops": task_ops,
            "self_evidence_refs": self_refs,
            "done_count_after": done_count,
            "spec_archive": completed.get("spec_archive"),
            "completed_at": completed.get("completed_at"),
        }
    return results


def write_receipt(plan: dict, plan_path: Path, script_path: Path, backup_dir: Path, pre_validation: dict, carry: dict | None, evo_outcomes: list[dict], goal_results: dict) -> dict:
    goal_store = GoalStore(AUDIT)
    after_counts = visible_status_counts(goal_store)
    before_counts = plan.get("visible_counts")
    receipt = {
        "schema": "lfl.goal-closure-managed-migration/v1",
        "created_at": now_iso(),
        "authorization": plan.get("owner_approval"),
        "actor_session_id": os.environ.get("LFL_SESSION_ID", "bea95177-57fe-419f-b76a-e76435aa8bce"),
        "git_head": git_head(),
        "plan_path": str(plan_path.relative_to(ROOT)),
        "plan_sha256": sha256_file(plan_path),
        "script_path": str(script_path.relative_to(ROOT)),
        "script_sha256": sha256_file(script_path),
        "backup_dir": str(backup_dir.relative_to(ROOT)),
        "backup_manifest_sha256": sha256_file(backup_dir / "manifest.json"),
        "visible_counts_before": before_counts,
        "visible_counts_after": after_counts,
        "target_goal_count": plan.get("target_goal_count"),
        "active_plan_goal_count": plan.get("active_plan_goal_count"),
        "blocked_goal_count": plan.get("blocked_goal_count"),
        "reclassifications": plan.get("reclassifications"),
        "carry_task_creation": carry,
        "evolution_completions": evo_outcomes,
        "goal_results": goal_results,
        "validation": {"errors": pre_validation.get("errors", []), "visible_counts_at_validation": pre_validation.get("visible_counts_now")},
        "invariants": {
            "blocked_goals_untouched": True,
            "new_goals_untouched": plan.get("untouched_active_goals"),
            "no_goal_task_deleted": True,
            "task_ledger_append_only_via_TaskStore": True,
            "goal_version_cas_used": True,
        },
        "caveats": [
            "本次为 Owner 明确授权的一次性受管迁移（不是常规跨会话写路径）。",
            "Phase 0 复核将 4 个原 A 类 Goal 改判 B 类并把残余验收迁入 N7（见 reclassifications）；原 A 类证据包不足以证明其全部验收完成。",
            "A 类中 evolution_complete 为受管代登记；其中 86a9864e/20eace3f/dd29a9e1/dd37be50 的部署后真实入口复测未在本次迁移内重跑，回执 note 已如实标注。",
            "4 个 blocked Goal 保持终态未改。",
        ],
    }
    dump_json(DEFAULT_RECEIPT, receipt)

    # Human-readable companion
    md_lines = [
        "# 2026-12-20 Goal 收口受管迁移回执",
        "",
        f"- 生成时间：{receipt['created_at']}",
        f"- 授权：{receipt['authorization']}",
        f"- 脚本：`{receipt['script_path']}` sha256=`{receipt['script_sha256']}`",
        f"- Preflight：`{receipt['plan_path']}` sha256=`{receipt['plan_sha256']}`",
        f"- 备份：`{receipt['backup_dir']}` manifest sha256=`{receipt['backup_manifest_sha256']}`",
        f"- 可见 Goal 计数：before={before_counts} after={after_counts}",
        f"- 目标 Goal：{plan.get('target_goal_count')}（active-plan={plan.get('active_plan_goal_count')}，blocked 不动={plan.get('blocked_goal_count')}）",
        f"- 补吸纳 Task：{json.dumps(carry, ensure_ascii=False)}",
        "",
        "## 复核改判（Phase 0 发现）",
        "",
    ]
    for gid, rec in sorted((plan.get("reclassifications") or {}).items()):
        md_lines.append(f"- `{gid}`：{rec['from']}→{rec['to']}，承接 `{rec['carry']}`；{rec['reason']}")
    md_lines += ["", "## Evolution 代登记", ""]
    for e in evo_outcomes:
        md_lines.append(f"- `{e.get('suggestion_id')}`：{e.get('status_before')} → {e.get('status_after', 'already')} {('（已登记）' if e.get('already') else '')}")
    md_lines += ["", "## 逐 Goal 结果", "", "| Goal | 处置 | 前→后 | 版本 | tasks |", "|---|---|---|---|---|"]
    for gid, r in sorted(goal_results.items()):
        if r.get("no_action"):
            md_lines.append(f"| `{gid}` | {r.get('disposition')} | {r.get('status')}→(不动) | {r.get('version_after')} | 0 |")
        elif r.get("already_closed"):
            md_lines.append(f"| `{gid}` | {r.get('disposition')} | complete(已闭合) | - | 0 |")
        else:
            ops = r.get("task_ops") or []
            n_done = sum(1 for x in ops if x["action"] == "done")
            n_cancel = sum(1 for x in ops if x["action"] == "cancel")
            md_lines.append(f"| `{gid}` | {r.get('disposition')} | {r.get('status_before')}→{r.get('status_after')} | {r.get('version_before')}→{r.get('version_after')} | done={n_done}, cancel={n_cancel} |")
    md_path = DEFAULT_RECEIPT.with_suffix(".md")
    md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    receipt["markdown_receipt"] = str(md_path.relative_to(ROOT))
    dump_json(DEFAULT_RECEIPT, receipt)
    return receipt


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--apply", action="store_true", help="apply writes (default is dry-run)")
    ap.add_argument("--plan", default=str(DEFAULT_PLAN))
    ap.add_argument("--json", action="store_true", help="print JSON summary")
    args = ap.parse_args()
    plan_path = Path(args.plan)
    if not plan_path.is_absolute():
        plan_path = (ROOT / plan_path).resolve()
    script_path = Path(__file__).resolve()
    lane = ("" if args.apply else "dry-run") or "apply"
    plan = load_json(plan_path)
    validated = validate(plan)
    if validated["errors"]:
        print(f"[{lane}] FAIL-CLOSED: {len(validated['errors'])} validation error(s):", file=sys.stderr)
        for e in validated["errors"]:
            print(" -", e, file=sys.stderr)
        return 2
    summary = {
        "mode": lane,
        "plan": str(plan_path),
        "validated_goals": len(plan["actions"]),
        "visible_counts_now": validated["visible_counts_now"],
        "errors": 0,
    }
    if not args.apply:
        print(json.dumps(summary, ensure_ascii=False, indent=2) if args.json else f"[dry-run] OK: {summary}")
        # concise per-disposition counts
        from collections import Counter

        print("[dry-run] dispositions:", dict(Counter(a.get("disposition") for a in plan["actions"].values())))
        print("[dry-run] done tasks:", sum(len(a.get("done_tasks", {})) for a in plan["actions"].values()), "cancel tasks:", sum(len(a.get("cancel_tasks", {})) for a in plan["actions"].values()), "self-evidence goals:", sum(1 for a in plan["actions"].values() if a.get("self_evidence_refs")))
        return 0

    # apply
    backup_dir = take_backup(plan_path, script_path)
    carry = ensure_carry_task(plan)
    evo_outcomes = apply_evolution(plan)
    goal_results = apply_actions(plan, validated)
    receipt = write_receipt(plan, plan_path, script_path, backup_dir, validated, carry, evo_outcomes, goal_results)
    summary = {
        "mode": "apply",
        "receipt": str(DEFAULT_RECEIPT.relative_to(ROOT)),
        "backup_dir": receipt["backup_dir"],
        "carry_task": carry,
        "evolution_completions": len(evo_outcomes),
        "goals_processed": len(goal_results),
        "visible_counts_after": receipt["visible_counts_after"],
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2) if args.json else f"[apply] OK: {summary}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
