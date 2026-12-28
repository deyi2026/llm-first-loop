"""任务级 Goal 状态机 + checkpoint 四要素（EVO-20260824-3cd4d74b，MCP Console Goal workflow 借鉴）.

设计约束（评估产出，有界推进改造）:
- 状态机: active → complete/blocked（blocked 仅严格条件：外部阻塞/安全边界/等人工）
- checkpoint 四要素: What（变化）/ Evidence（权威证据）/ Path（影响路径或外部状态）/ Next（确切下一步）
- 有界推进: 不引入"永不结束"语义；里程碑 checkpoint + 简报，遇成本/方向/安全边界即暂停等确认
- 单一数据源: 落盘 audit_dir/goals.jsonl + event_logs 事件（goal.created/checkpoint/updated）；
  不另起第二套持久化（LFL 已有 event_logs 每轮自动 append-only）
- 恢复: get_goal 返回最近 checkpoints 作 handoff 上下文；恢复时先验证 worktree/外部状态再依赖
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from llm_loop.timekeeping import system_local_now

if TYPE_CHECKING:
    from llm_loop.introspection.task_store import TaskStore

logger = logging.getLogger(__name__)

_FALLBACK_LOCK = threading.Lock()

GOAL_STATUSES = ("active", "complete", "blocked", "archived")
CHECKPOINT_FIELDS = ("what", "evidence", "path", "next")
_DECISION_KINDS = ("routine", "material", "boundary")
_DECISION_FIELDS = {
    "kind",
    "question",
    "options",
    "chosen",
    "reason",
    "reversible",
    "basis_refs",
    "needs_human",
}


def normalize_decision(value: Any) -> dict:
    """校验并归一化 checkpoint 的决策记录（RULE-AI-39）。"""
    if not isinstance(value, dict):
        raise ValueError("decision 须为对象")
    extra = sorted(set(value) - _DECISION_FIELDS)
    if extra:
        raise ValueError(f"decision 含未知字段: {extra}")
    kind = str(value.get("kind") or "").strip()
    if kind not in _DECISION_KINDS:
        raise ValueError(f"decision.kind 须为 {_DECISION_KINDS} 之一")
    question = str(value.get("question") or "").strip()
    chosen = str(value.get("chosen") or "").strip()
    reason = str(value.get("reason") or "").strip()
    if not question or not chosen or not reason:
        raise ValueError("decision 必填非空 question/chosen/reason")
    options_raw = value.get("options", [])
    if not isinstance(options_raw, list) or len(options_raw) > 16:
        raise ValueError("decision.options 须为数组且不超过 16 项")
    options: list[dict] = []
    for item in options_raw:
        if not isinstance(item, dict):
            raise ValueError("decision.options 每项须为对象")
        opt_extra = sorted(set(item) - {"label", "tradeoff"})
        if opt_extra:
            raise ValueError(f"decision.options 含未知字段: {opt_extra}")
        label = str(item.get("label") or "").strip()
        if not label:
            raise ValueError("decision.options 每项须有非空 label")
        opt: dict[str, str] = {"label": label[:300]}
        tradeoff = str(item.get("tradeoff") or "").strip()
        if tradeoff:
            opt["tradeoff"] = tradeoff[:500]
        options.append(opt)
    reversible = value.get("reversible", True)
    if not isinstance(reversible, bool):
        raise ValueError("decision.reversible 须为布尔值")
    needs_human = value.get("needs_human", kind == "boundary")
    if not isinstance(needs_human, bool):
        raise ValueError("decision.needs_human 须为布尔值")
    if kind == "boundary" and not needs_human:
        raise ValueError("boundary 决策必须 needs_human=true")
    if kind != "boundary" and needs_human:
        raise ValueError("只有 boundary 决策可设 needs_human=true")
    refs_raw = value.get("basis_refs", [])
    if not isinstance(refs_raw, list) or any(not isinstance(r, str) for r in refs_raw):
        raise ValueError("decision.basis_refs 须为 evidence:// 字符串数组")
    refs = [r.strip() for r in refs_raw if r.strip()]
    bad = [r for r in refs if not re.match(r"^evidence://\S+$", r)]
    if bad:
        raise ValueError(f"decision.basis_refs 格式非法（须 evidence:// 开头）: {bad[:2]}")
    return {
        "kind": kind,
        "question": question[:1000],
        "options": options,
        "chosen": chosen[:1000],
        "reason": reason[:4000],
        "reversible": reversible,
        "basis_refs": refs[:8],
        "needs_human": needs_human,
    }


class GoalStoreCorruptionError(RuntimeError):
    """Goal JSONL 存在损坏记录，当前查询无法安全判定。"""


class GoalVersionConflictError(RuntimeError):
    """expected_version CAS 冲突（DESIGN-20261101 §4.6）：在 flock 内检出，写入未发生。"""

    def __init__(
        self,
        *,
        goal_id: str,
        expected: int,
        current: int,
        owner_session_id: str = "",
        last_checkpoint: dict | None = None,
    ) -> None:
        self.goal_id = goal_id
        self.expected = expected
        self.current = current
        self.owner_session_id = owner_session_id
        self.last_checkpoint = last_checkpoint or {}
        super().__init__(f"version_conflict goal={goal_id} expected={expected} current={current}")


# 兼容旧名：本轮新增异常，保留别名以免既有 import 与测试断链
GoalVersionConflict = GoalVersionConflictError


@dataclass
class Goal:
    """任务级目标记录（有界推进 + checkpoint 四要素）."""

    id: str
    objective: str
    status: str = "active"  # active|complete|blocked|archived
    generation: str = ""  # one lifecycle incarnation; immutable across checkpoints
    created_at: str = ""
    updated_at: str = ""
    session_id: str = ""
    checkpoints: list[dict] = field(default_factory=list)  # [{ts, what, evidence, path, next}]
    completed_at: str = ""
    blocked_reason: str = ""
    # DESIGN-20261220-goal-blocked-archive-v1: blocked→archived 归档出口（结束跟踪，
    # 不代表交付成功）。仅 archived 行有值；旧记录缺字段按空串读取，不重写历史。
    archived_at: str = ""
    archive_reason: str = ""
    # EVO-20261002-daa84575: spec 吸收源声明（可选；惯例 .codeartsdoer/specs/<id>/ 路径）。
    # 声明后 complete 须过 spec_archive 归档门（归档清单或显式不适用）；
    # 未声明的旧 Goal 零行为变化（仅 complete 时一次性提示补充）。
    spec_change_ref: str = ""
    # One-time owner/CAS-bound REQ scope. Legacy Goals have no binding.
    requirements_scope: dict[str, str] = field(default_factory=dict)
    # DESIGN-20261101 §2.4 (L4): 乐观并发版本号。每次 checkpoint/update 成功后 +1，
    # 供跨会话写侧 CAS（expected_version）。旧记录缺字段按 1 起算，不重写历史。
    version: int = 1

    def to_dict(self) -> dict:
        return asdict(self)


class GoalStore:
    """任务级 Goal 存储（JSONL + flock，对齐 EvolutionStore 模式）."""

    def __init__(self, audit_dir: str | Path) -> None:
        self._dir = Path(audit_dir)
        self._dir.mkdir(parents=True, exist_ok=True)
        self._path = self._dir / "goals.jsonl"

    def create(
        self,
        objective: str,
        session_id: str = "",
        *,
        spec_change_ref: str = "",
    ) -> Goal:
        """创建任务目标（active 初始态；与checkpoint/update共享同一写锁）."""
        now = system_local_now().isoformat()
        goal = Goal(
            id=f"GOAL-{system_local_now().strftime('%Y%m%d')}-{uuid.uuid4().hex[:8]}",
            objective=objective,
            status="active",
            generation=f"gen-{uuid.uuid4().hex}",
            created_at=now,
            updated_at=now,
            session_id=session_id,
            spec_change_ref=spec_change_ref,
            version=1,
        )
        with self._file_lock():
            lines = self._read_lines()
            lines.append(json.dumps(goal.to_dict(), ensure_ascii=False))
            self._atomic_rewrite(lines)
        return goal

    def create_dispatch_goal(self, goal_id: str, objective: str, session_id: str, *, binding: dict) -> dict:
        """Explicit human-confirmed plan only; idempotent creation under the existing Goal lock.

        Never replace or adopt an existing goal. A worker can have only one active
        planned goal at a time; unrelated active goals remain authoritative.
        """
        if not re.fullmatch(r"GOAL-PLAN-[0-9a-f]{32}(?:-T[1-9][0-9]{0,5})?", goal_id) or not objective:
            raise ValueError("invalid_dispatch_goal")
        kind = binding.get("kind")
        if kind not in {"plan", "task"} or (kind == "plan" and (session_id or binding.get("acceptance_mode") != "confirmed_graph" or not binding.get("tasks") or "-T" in goal_id)) or (kind == "task" and (not session_id or "-T" not in goal_id)):
            raise ValueError("invalid_dispatch_binding")
        with self._file_lock(required=True):
            lines = self._read_lines()
            rows = list(self._dispatch_rows(lines).values())
            existing = next((r for r in rows if r.get("id") == goal_id), None)
            if existing is not None:
                if existing.get("session_id") != session_id or existing.get("objective") != objective or existing.get("dispatch_binding") != binding:
                    raise ValueError("dispatch_operation_conflict")
                return existing
            if session_id and any(r.get("session_id") == session_id and r.get("status") == "active" for r in rows):
                raise ValueError("session_has_active_goal")
            if kind == "task":
                parent = next((r for r in rows if r.get("id") == binding.get("parent_goal_id")), None)
                if not parent or parent.get("status") != "active" or self.generation_of(parent) != binding.get("parent_generation"):
                    raise ValueError("dispatch_parent_inactive")
            now = system_local_now().isoformat()
            row = Goal(id=goal_id, objective=objective, session_id=session_id,
                       generation=f"gen-{uuid.uuid4().hex}", created_at=now, updated_at=now).to_dict()
            row["dispatch_binding"] = binding
            lines.append(json.dumps(row, ensure_ascii=False))
            self._atomic_rewrite(lines)
            return row

    def _dispatch_rows(self, lines: list[str]) -> dict[str, dict]:
        rows = {}
        for i, line in enumerate(lines, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
                if not isinstance(row, dict) or not row.get("id") or row["id"] in rows:
                    raise ValueError("invalid or duplicate goal")
                if "dispatch_binding" in row and not isinstance(row["dispatch_binding"],dict):
                    raise ValueError("invalid dispatch binding")
            except (ValueError,TypeError) as exc:
                raise self._corruption_error([i], "dispatch goal read") from exc
            rows[row["id"]] = row
        return rows

    def dispatch_snapshot(self) -> dict[str, dict]:
        """One strict read per reconciliation, not a persistent cache."""
        return self._dispatch_rows(self._read_lines())

    @staticmethod
    def is_dispatch_plan(row: dict) -> bool:
        return (row.get("dispatch_binding") or {}).get("kind") == "plan"

    def active_dispatch_plans(self) -> list[dict]:
        """No global admission cap; the recovery tick bounds work, not plans."""
        return [r for r in self.dispatch_snapshot().values()
                if r.get("status") == "active" and self.is_dispatch_plan(r)]

    def finalize_dispatch_plan(
        self, goal_id: str, *, scope: dict, generation: str,
        verified: tuple[dict, list], task_store: TaskStore,
    ) -> dict | None:
        """Close only a human-confirmed aggregate, never a session-owned Goal.

        Evidence aggregation (aggregate_receipt) runs in the caller before
        this method; `verified` is its (receipt, stamps) result and
        `task_store` is the caller-built store. Dependency inversion keeps
        goal.py free of plan_goal_gate/task_store runtime imports (the
        former goal<->plan_goal_gate<->task_store cycle). Inside, CAS the
        exact parent/child snapshots and file stamps. No caller completion
        assertion.
        """
        snapshot = self.dispatch_snapshot()
        parent = snapshot.get(goal_id)
        if not parent or not self.is_dispatch_plan(parent) or parent.get("session_id") or self.generation_of(parent) != generation:
            return None
        binding = parent["dispatch_binding"]
        if binding.get("scope") != scope or binding.get("acceptance_mode") != "confirmed_graph":
            return None
        if parent.get("status") == "complete":
            if not parent.get("plan_completion_receipt"):
                return None
            # 幂等分支同样补 reconcile（历史 finalize 路径未挂钩子，残留由这里/周期对账清理）。
            self._reconcile_help_on_complete(goal_id)
            return parent
        if parent.get("status") != "active" or parent.get("requirements_scope") or parent.get("spec_change_ref"):
            return None
        if task_store._path(goal_id).exists():
            return None  # no second independent task graph
        receipt, stamps = verified
        result: dict | None = None
        with self._file_lock(required=True):
            rows = self._dispatch_rows(self._read_lines())
            current = rows.get(goal_id)
            if current is None:
                return None
            if current != parent:
                result = current if current and current.get("status") == "complete" and current.get("plan_completion_receipt") and self.generation_of(current) == generation and current.get("dispatch_binding") == binding else None
            else:
                if task_store._path(goal_id).exists() or any(rows.get(c["goal_id"]) != snapshot.get(c["goal_id"]) for c in receipt["children"]):
                    return None
                try:
                    for path, stamp in stamps:
                        st = path.stat()
                        if stamp != (st.st_ino,st.st_size,st.st_mtime_ns):
                            return None
                except OSError:
                    return None
                now = system_local_now().isoformat()
                current.update(status="complete",completed_at=now,updated_at=now,
                               version=self.version_of(current)+1,plan_completion_receipt=receipt)
                self._atomic_rewrite([json.dumps(r,ensure_ascii=False) for r in rows.values()])
                result = current
        # 文件锁释放后再做收口联动（与 GoalStore.update 同构；异常不反向阻断终态）。
        if result is not None and str(result.get("status") or "") == "complete":
            self._reconcile_help_on_complete(goal_id)
        return result

    def _reconcile_help_on_complete(self, goal_id: str) -> None:
        """Goal 终态后的协助收口联动（失败留给周期对账重试，不反向阻断终态）."""
        try:
            from llm_loop.introspection.help_reconcile import reconcile_help_for_goal

            reconcile_help_for_goal(self._dir, goal_id, "complete")
        except Exception:  # noqa: BLE001 — Goal 已提交，协助收口不反向阻断终态
            logger.exception("help inbox reconciliation deferred for %s", goal_id)

    def mark_plan_followup(self, goal_id: str, child_id: str, *, scope: dict, generation: str, desired_attempt: int) -> int | None:
        """Persist one bounded follow-up attempt for an unverified dispatched child.

        Same CAS + rewrite path as finalize_dispatch_plan (registered write
        surface); returns the new attempt number (1-based) or None when the
        parent/binding no longer matches. Bounded by the caller's attempt cap.
        """
        snapshot = self.dispatch_snapshot()
        parent = snapshot.get(goal_id)
        if not parent or not self.is_dispatch_plan(parent) or self.generation_of(parent) != generation:
            return None
        binding = parent["dispatch_binding"]
        if binding.get("scope") != scope:
            return None
        with self._file_lock(required=True):
            rows = self._dispatch_rows(self._read_lines())
            current = rows.get(goal_id)
            if current is None or current != parent:
                return None
            followups = dict(binding.get("followups") or {})
            entry = dict(followups.get(child_id) or {})
            # 幂等：desired 已持久化（mark 与 enqueue 间崩溃恢复）时保持原值。
            attempt = max(int(entry.get("attempt") or 0), int(desired_attempt))
            followups[child_id] = {"attempt": attempt, "at": system_local_now().isoformat()}
            current.setdefault("dispatch_binding", {})["followups"] = followups
            self._atomic_rewrite([json.dumps(r, ensure_ascii=False) for r in rows.values()])
            return attempt

    @staticmethod
    def version_of(goal: dict) -> int:
        """Record version（缺字段的旧记录按 1 起算，兼容读取不重写）."""
        raw = (goal or {}).get("version", 1)
        try:
            return max(1, int(raw))
        except (TypeError, ValueError):
            return 1

    @staticmethod
    def generation_of(goal: dict) -> str:
        """Stable lifecycle identity; legacy rows derive one without rewriting storage."""
        explicit = str(goal.get("generation") or "").strip()
        if explicit:
            return explicit
        seed = f"{goal.get('id', '')}|{goal.get('created_at', '')}"
        return f"legacy-{uuid.uuid5(uuid.NAMESPACE_URL, seed).hex[:16]}"

    def active_identity(self, session_id: str) -> tuple[str, str] | None:
        """Strict-session active Goal identity for delegated lifecycle binding."""
        goal = self.get(prefer_session_id=session_id, strict_session=True)
        if not goal or str(goal.get("status") or "") != "active":
            return None
        goal_id = str(goal.get("id") or "").strip()
        if not goal_id:
            return None
        return goal_id, self.generation_of(goal)

    def checkpoint(
        self,
        goal_id: str,
        *,
        what: str,
        evidence: str = "",
        path: str = "",
        next_step: str = "",
        expected_version: int | None = None,
        requirements_scope: dict[str, str] | None = None,
        evidence_refs: list[str] | None = None,
        decision: dict | None = None,
    ) -> dict | None:
        """里程碑 checkpoint（四要素: What/Evidence/Path/Next）.

        仅 active 目标可 checkpoint；complete/blocked 返回 None（如实不写入）。
        返回更新后的 goal dict（含新 checkpoint），无此 goal 返回 None。
        ``evidence_refs`` 可选：保存可回读的证据引用（供接手读取，不是授权）。
        ``decision`` 可选：RULE-AI-39 决策记录（routine/material/boundary）。
        """
        if not what:
            raise ValueError("checkpoint 必填 'what'（本里程碑变化）")
        refs: list[str] = []
        if evidence_refs is not None:
            refs = [str(r).strip() for r in evidence_refs if str(r).strip()]
            bad = [r for r in refs if not re.match(r"^evidence://\S+$", r)]
            if bad:
                raise ValueError(f"evidence_refs 格式非法（须 evidence:// 开头）: {bad[:2]}")
            refs = refs[:8]
        decision_norm: dict | None = None
        if decision is not None:
            decision_norm = normalize_decision(decision)
        if requirements_scope is not None:
            if expected_version is None:
                raise ValueError("requirements_scope binding requires expected_version CAS")
            if (
                not isinstance(requirements_scope, dict)
                or set(requirements_scope) != {"design_path", "design_sha256"}
                or not isinstance(requirements_scope.get("design_path"), str)
                or not isinstance(requirements_scope.get("design_sha256"), str)
                or not requirements_scope["design_path"].startswith("docs/design/")
                or not requirements_scope["design_path"].endswith(".md")
                or ".." in Path(requirements_scope["design_path"]).parts
                or not re.fullmatch(r"[0-9a-f]{64}", requirements_scope["design_sha256"])
            ):
                raise ValueError("requirements_scope must pin safe design path and SHA256")
        with self._file_lock():
            lines = self._read_lines()
            out: list[str] = []
            target: dict | None = None
            matched = False
            malformed_lines: list[int] = []
            for line_no, line in enumerate(lines, start=1):
                raw = line.strip()
                if not raw:
                    continue
                try:
                    entry = json.loads(raw)
                except json.JSONDecodeError:
                    malformed_lines.append(line_no)
                    out.append(raw)
                    continue
                if entry.get("id") == goal_id:
                    matched = True
                    if self.is_dispatch_plan(entry):
                        raise ValueError("aggregate_plan_not_session_goal")
                    if entry.get("status") != "active":
                        out.append(json.dumps(entry, ensure_ascii=False))
                        continue  # 非active明确拒绝：返回None，工具层不得误报已记录
                    if expected_version is not None and self.version_of(entry) != int(expected_version):
                        # CAS 在读-比-写同一 flock 内完成；抛出不重写文件
                        raise GoalVersionConflictError(
                            goal_id=goal_id,
                            expected=int(expected_version),
                            current=self.version_of(entry),
                            owner_session_id=str(entry.get("session_id") or ""),
                            last_checkpoint=(entry.get("checkpoints") or [{}])[-1],
                        )
                    if requirements_scope is not None:
                        if entry.get("requirements_scope"):
                            raise ValueError("requirements_scope is immutable once bound")
                        entry["requirements_scope"] = dict(requirements_scope)
                    cp: dict[str, Any] = {
                        "ts": system_local_now().isoformat(),
                        "what": what,
                        "evidence": evidence,
                        "path": path,
                        "next": next_step,
                    }
                    if refs:
                        cp["evidence_refs"] = list(refs)
                    if decision_norm is not None:
                        cp["decision"] = dict(decision_norm)
                    entry.setdefault("checkpoints", []).append(cp)
                    entry["updated_at"] = system_local_now().isoformat()
                    entry["version"] = self.version_of(entry) + 1
                    target = entry
                out.append(json.dumps(entry, ensure_ascii=False))
            if not matched and malformed_lines:
                raise self._corruption_error(malformed_lines, "checkpoint 目标未命中")
            if target is not None:
                self._atomic_rewrite(out)
            return target

    def update(
        self,
        goal_id: str,
        status: str,
        reason: str = "",
        *,
        spec_archive: dict | None = None,
        expected_version: int | None = None,
        reconcile: bool = True,
    ) -> dict | None:
        """状态流转: active→complete/blocked；blocked→archived（归档出口）；terminal 同状态幂等、跨终态拒绝。"""
        if status not in {"complete", "blocked", "archived"}:
            raise ValueError("status 仅允许 complete / blocked / archived")
        reason = reason.strip()
        if status == "blocked" and not reason:
            raise ValueError("blocked 必须提供非空 reason（严格阻塞证据）")
        if status == "archived" and not reason:
            raise ValueError("archived 必须提供非空 reason（归档依据）")
        with self._file_lock():
            lines = self._read_lines()
            out: list[str] = []
            target: dict | None = None
            changed = False
            matched = False
            malformed_lines: list[int] = []
            for line_no, line in enumerate(lines, start=1):
                raw = line.strip()
                if not raw:
                    continue
                try:
                    entry = json.loads(raw)
                except json.JSONDecodeError:
                    malformed_lines.append(line_no)
                    out.append(raw)
                    continue
                if entry.get("id") == goal_id:
                    matched = True
                    if self.is_dispatch_plan(entry) and status == "complete":
                        raise ValueError("aggregate_plan_requires_verified_graph")
                    if self.is_dispatch_plan(entry) and status == "archived":
                        # 聚合计划只由真实验收证据自动收口，无 blocked 出口也不可归档。
                        raise ValueError("aggregate_plan_not_archivable")
                    current = str(entry.get("status", "active"))
                    if current == status:
                        target = entry  # 幂等重复提交同一终态，不重写时间戳/理由
                        out.append(json.dumps(entry, ensure_ascii=False))
                        continue
                    if status == "archived":
                        if current != "blocked":
                            raise ValueError(
                                f"Goal 仅允许 blocked → archived（当前 {current}，不可归档）"
                            )
                    elif current != "active":
                        raise ValueError(f"Goal 终态不可逆: {current} → {status}")
                    if expected_version is not None and self.version_of(entry) != int(expected_version):
                        raise GoalVersionConflictError(
                            goal_id=goal_id,
                            expected=int(expected_version),
                            current=self.version_of(entry),
                            owner_session_id=str(entry.get("session_id") or ""),
                            last_checkpoint=(entry.get("checkpoints") or [{}])[-1],
                        )
                    now = system_local_now().isoformat()
                    entry["status"] = status
                    entry["updated_at"] = now
                    entry["version"] = self.version_of(entry) + 1
                    if status == "complete":
                        entry["completed_at"] = now
                        if spec_archive is not None:
                            # EVO-20261002-daa84575: spec 吸收归档声明随终局落账
                            # （含旧 Goal 在 complete 补充声明的路径）。
                            entry["spec_archive"] = spec_archive
                    elif status == "archived":
                        # DESIGN-20261220-goal-blocked-archive-v1: 归档=结束跟踪，
                        # 不代表交付成功；不改 blocked_reason/completed_at/checkpoints。
                        entry["archived_at"] = now
                        entry["archive_reason"] = reason
                    else:
                        entry["blocked_reason"] = reason
                    target = entry
                    changed = True
                out.append(json.dumps(entry, ensure_ascii=False))
            if not matched and malformed_lines:
                raise self._corruption_error(malformed_lines, "update 目标未命中")
            if changed:
                self._atomic_rewrite(out)
        # 授权对账在 Goal 文件锁释放之后执行；调用方若还持有 Task 写锁（完成短写入
        # 路径）须传 reconcile=False，由其在释放全部锁后调用同一 reconcile。
        if target and reconcile:
            try:
                from llm_loop.core.autonomy_ledger import AutonomyMandateStore

                AutonomyMandateStore(self._dir).reconcile(target, generation=self.generation_of(target))
            except Exception:  # noqa: BLE001 — Goal 已提交，恢复巡检按同一代次重试
                logger.exception("autonomy reconciliation deferred for %s", goal_id)
            if str(status) in ("complete", "archived"):
                # 收口联动：关联的未决协助请求随 Goal 终态自动关闭（失败留给周期对账重试）
                try:
                    from llm_loop.introspection.help_reconcile import reconcile_help_for_goal

                    reconcile_help_for_goal(self._dir, goal_id, str(status))
                except Exception:  # noqa: BLE001 — Goal 已提交，协助收口不反向阻断终态
                    logger.exception("help inbox reconciliation deferred for %s", goal_id)
        return target

    def get(
        self,
        goal_id: str | None = None,
        *,
        prefer_session_id: str = "",
        strict_session: bool = False,
    ) -> dict | None:
        """获取目标：显式id精确匹配；否则当前session active优先，再回退全局active/latest。

        strict_session=True（CR-R1.1）：只返回 session_id 严格匹配 prefer_session_id
        的候选（preferred active → preferred latest），禁止跨会话全局回退——供
        Cognitive Runtime 等会话隔离读取方使用；恢复性读取（CLI 展示等）保持默认。

        JSONL 若有损坏记录，禁止把较旧可解析 Goal 猜成当前目标：
        - 显式 id 已解析命中：直接返回（已知事实可用）；
        - 显式 id 未命中但存在损坏行：无法证明“不存在”，fail-closed；
        - 隐式恢复：只有当所选候选比所有损坏行都更新时才可返回。
        """
        if not self._path.exists():
            return None
        active: tuple[int, dict] | None = None
        active_preferred: tuple[int, dict] | None = None
        latest: tuple[int, dict] | None = None
        latest_preferred: tuple[int, dict] | None = None
        malformed_lines: list[int] = []
        with self._path.open("r", encoding="utf-8") as f:
            for line_no, line in enumerate(f, start=1):
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                except json.JSONDecodeError:
                    malformed_lines.append(line_no)
                    continue
                if goal_id is not None and entry.get("id") == goal_id:
                    return entry
                if self.is_dispatch_plan(entry):
                    continue  # aggregate never becomes an implicit session Goal
                item = (line_no, entry)
                latest = item
                if prefer_session_id and entry.get("session_id") == prefer_session_id:
                    latest_preferred = item
                if entry.get("status") == "active":
                    active = item
                    if prefer_session_id and entry.get("session_id") == prefer_session_id:
                        active_preferred = item
        if goal_id is not None:
            if malformed_lines:
                raise self._corruption_error(malformed_lines, "显式 goal_id 未命中")
            return None
        if strict_session and prefer_session_id:
            # CR-R1.1: 严格会话读——禁止跨会话回退（全局 active/latest 均不可见）
            selected = active_preferred or latest_preferred
        else:
            selected = active_preferred or active or latest_preferred or latest
        if selected is None:
            if malformed_lines:
                raise self._corruption_error(malformed_lines, "无可解析 Goal")
            return None
        selected_line, entry = selected
        newer_malformed = [n for n in malformed_lines if n > selected_line]
        if newer_malformed:
            raise self._corruption_error(newer_malformed, "候选之后存在更新的损坏记录")
        if malformed_lines:
            logger.warning(
                "Goal 存储含较旧损坏行但已有更新的有效 Goal，可安全恢复: %s lines=%s",
                self._path,
                malformed_lines,
            )
        return entry

    def _corruption_error(self, lines: list[int], reason: str) -> GoalStoreCorruptionError:
        shown = ",".join(str(n) for n in lines[:8])
        suffix = "..." if len(lines) > 8 else ""
        return GoalStoreCorruptionError(
            f"Goal 存储损坏: {self._path} 存在不可解析 JSONL 行 {shown}{suffix}（{reason}）"
        )

    def list(self, status: str | None = None, limit: int = 20, *, include_dispatch_plans: bool = False) -> list[dict]:
        """列出目标（可按状态过滤，最近优先）."""
        if not self._path.exists():
            return []
        out: list[dict] = []
        with self._path.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not include_dispatch_plans and self.is_dispatch_plan(entry):
                    continue
                if status and entry.get("status") != status:
                    continue
                out.append(entry)
        return out[-limit:][::-1]

    def count(self) -> int:
        """可解析行数（与 list 同口径：空行/坏行不计），用于视图截断自证.

        存在的理由: list(limit=N) 只回最新 N 条，调用方无法得知账本是否更长；
        没有 count 就分不清「只有 200 条」和「有 600 条但只给了 500」。
        """
        if not self._path.exists():
            return 0
        n = 0
        with self._path.open("r", encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                try:
                    entry = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not self.is_dispatch_plan(entry):
                    n += 1
        return n

    def _read_lines(self) -> list[str]:
        if not self._path.exists():
            return []
        return self._path.read_text(encoding="utf-8").splitlines()

    def _atomic_rewrite(self, lines: list[str]) -> None:
        """原子提交完整goals快照；锁外reader只会看到旧版或新版，不见truncate半态。"""
        tmp = self._dir / f".{self._path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp"
        try:
            with tmp.open("w", encoding="utf-8") as f:
                if lines:
                    f.write("\n".join(lines) + "\n")
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self._path)
            dir_fd: int | None = None
            try:
                flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
                dir_fd = os.open(self._dir, flags)
                os.fsync(dir_fd)
            except OSError:
                # rename 已成功；目录fsync只补崩溃/掉电耐久性，平台不支持时不伪装主写失败。
                logger.warning("Goal 目录 fsync 失败（写入已完成，耐久性降级）: %s", self._dir, exc_info=True)
            finally:
                if dir_fd is not None:
                    os.close(dir_fd)
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                logger.debug("Goal 临时文件清理失败: %s", tmp, exc_info=True)

    @contextmanager
    def _file_lock(self, *, required: bool = False) -> Iterator[None]:
        """goals.jsonl 跨进程写锁；仅锁获取失败时fail-open，业务I/O异常原样传播。"""
        lock_path = self._path.with_suffix(self._path.suffix + ".lock")
        try:
            import fcntl
        except ImportError as exc:
            if required:
                raise OSError("dispatch_goal_lock_unavailable") from exc
            with _FALLBACK_LOCK:
                yield
            return

        lock_file = None
        try:
            lock_file = lock_path.open("a", encoding="utf-8")
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        except OSError as exc:
            if lock_file is not None:
                lock_file.close()
            if required:
                raise
            logger.warning("Goal 存储锁不可用（fail-open，并发保护降级）: %s: %s", lock_path, exc)
            yield
            return

        try:
            yield
        finally:
            try:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
            except OSError:
                logger.warning("Goal 存储解锁失败: %s", lock_path, exc_info=True)
            finally:
                lock_file.close()


def _now() -> str:
    return system_local_now().isoformat()
