"""goal 收口前置门（自 tools_goal.run_update_goal 抽出，控制单函数行长棘轮）.

语义与 EVO-20260923-6bcc4880 完全一致：complete 是终局裁决书写，任务图未收口或
证据未过真实性校验一律拒绝书写；账本不可读时 fail-closed（拒绝而非照写）。

REQ-CLOSE-01：complete_gate 在调用边界捕获同一版任务图与 Goal 的一致快照
（CompletionProof）；两个普通完成入口（模型 update_goal 与自动收口）共用
commit_goal_completion 短写入路径：在 Task 写锁内复核快照与版本后做 Goal
版本条件写，授权对账在锁外执行。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from llm_loop.core.message import ToolResult, ToolResultStatus

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CompletionProof:
    """完成门的已验证快照绑定（Goal 身份/版本 + Task 账本文件标记）."""

    goal_id: str
    goal_generation: str
    goal_version: int
    task_exists: bool
    task_stamp: tuple[int, int, int] | None
    task_sha256: str


@dataclass(frozen=True)
class CompletionCommitResult:
    """短写入路径结果；outcome 为机器可判定的分类，不伪造成功."""

    outcome: str  # completed|already_complete|version_conflict|task_ledger_changed|goal_changed|goal_inactive|lock_unavailable|error
    goal: dict | None = None
    expected: int | None = None
    current: int | None = None
    owner_session_id: str = ""
    last_checkpoint: dict | None = None
    detail: str = ""


def _host_verifier(host: Any) -> Any:
    """证据校验器（工具宿主挂 host.ctx.task_evidence_verifier；引擎宿主可直接挂载）."""
    verifier = getattr(getattr(host, "ctx", None), "task_evidence_verifier", None)
    if verifier is None:
        verifier = getattr(host, "task_evidence_verifier", None)
    return verifier


def _last_checkpoint(goal: dict) -> dict:
    cps = goal.get("checkpoints") or []
    return cps[-1] if cps and isinstance(cps[-1], dict) else {}


def complete_gate(host: Any, gid: str, args: dict) -> ToolResult | None:
    """complete 前置两道门（任务图收口 + 终局证据）；None = 放行."""
    gate, _proof = complete_gate_with_proof(host, gid, args)
    return gate


def complete_gate_with_proof(
    host: Any, gid: str, args: dict
) -> tuple[ToolResult | None, CompletionProof | None]:
    """执行完成门并捕获一致快照；门拒绝时返回 (ToolResult, None)."""
    if not getattr(host, "audit_dir", None):
        return None, None
    try:
        from llm_loop.introspection.goal import GoalStore
        from llm_loop.introspection.plan_goal_gate import dispatch_completion_reason
        from llm_loop.introspection.task_store import (
            TaskLedgerInconsistentError,
            TaskStore,
        )

        audit_dir = str(host.audit_dir)
        plan_reason = dispatch_completion_reason(audit_dir, gid)
        if plan_reason:
            return ToolResult(
                ToolResultStatus.BLOCKED,
                f"[计划验收门] reason_code={plan_reason}",
                "",
                "update_goal",
            ), None
        goal_store = GoalStore(audit_dir)
        goal_before = goal_store.get(gid)
        if not isinstance(goal_before, dict):
            return ToolResult(
                ToolResultStatus.BLOCKED,
                "[终局证据门] reason_code=probe_unavailable\n"
                f"goal {gid} 目标记录不存在或不可读；complete 拒绝书写（fail-closed）。",
                "",
                "update_goal",
            ), None
        _ts = TaskStore(audit_dir)
        try:
            # 同一版任务图：严格读取（坏行/所属目标不符/读前后文件变化一律拒绝）。
            snap = _ts.snapshot(gid, strict=True)
        except TaskLedgerInconsistentError as exc:
            return ToolResult(
                ToolResultStatus.BLOCKED,
                "[终局证据门] reason_code=probe_unavailable\n"
                f"goal {gid} 任务账本严格读取失败（{exc}）；complete 拒绝书写（fail-closed）。\n"
                "出口: 修复账本可读性/损坏行后重试，或请人工确认 waive。",
                "",
                "update_goal",
            ), None
        _ok, _detail = _ts.goal_completion_ready(gid, snapshot=snap)
        if not _ok:
            return ToolResult(
                ToolResultStatus.FAILURE,
                f"[收口拒绝] goal {gid} 任务图仍有 open 任务（{_detail}）。\n"
                "先 task_update 推进终态（done/failed/cancelled）；blocked/failed 的"
                "残留如需放弃，转 cancelled 并在 goal reason 说明，或请人工确认 waive。",
                "",
                "update_goal",
            ), None
        _tasks = list(snap.tasks.values())
        # EVO-20261105-b86bda1c（人工批准 executing）: cancelled 任务豁免
        # evidence verified 要求——supersede/放弃语义下被取代任务本无"完成
        # 证据"可言，且验证器只在 →done 时置位（task_store），对 cancelled
        # 恒为 not_checked，旧逻辑造成 owner 死亡后 goal 永久 open 的死角。
        # 防漏网不变：done 任务仍须 verified（G3 语义保留）；零 done 终局仍走
        # 自报 evidence_refs 过 verifier 的 G4 门——豁免只解除"不可能满足"的
        # 逐任务要求，不放开无证据收口。
        _unverified = [
            t.task_id
            for t in _tasks
            if t.evidence_required
            and t.status != "cancelled"
            and t.evidence_verification_status != "verified"
        ]
        if _unverified:
            return ToolResult(
                ToolResultStatus.BLOCKED,
                "[终局证据门] reason_code=evidence_unverified\n"
                f"goal {gid} 存在 evidence_required 任务未过真实性校验: "
                f"{', '.join(_unverified[:5])}\n"
                "出口: 补齐 evidence_refs 重新验证，或请人工确认 waive；"
                "证据 verified 前 complete 拒绝书写。",
                "",
                "update_goal",
            ), None
        if not any(t.status == "done" for t in _tasks):
            # 零依托终局（空任务图/全非 done）: 自报 evidence_refs 过 verifier 才可书写
            _refs = [str(r) for r in args["evidence_refs"]] if args.get("evidence_refs") else []
            if not _refs:
                return ToolResult(
                    ToolResultStatus.BLOCKED,
                    "[终局证据门] reason_code=no_finality_evidence\n"
                    f"goal {gid} 无 done 任务依托，complete 需自报 evidence_refs"
                    "（evidence:// 引用）并通过真实性校验。\n"
                    "出口: 带已核验证据 refs 重试、建任务图推进后收口，或请人工确认 waive。",
                    "",
                    "update_goal",
                ), None
            _verifier = _host_verifier(host)
            if _verifier is None:
                return ToolResult(
                    ToolResultStatus.BLOCKED,
                    "[终局证据门] reason_code=probe_unavailable\n"
                    "task_evidence_verifier 未装配，无法校验自报 evidence_refs；"
                    "complete 拒绝书写（fail-closed）。\n出口: 修复装配后重试，或请人工确认 waive。",
                    "",
                    "update_goal",
                ), None
            _report = _verifier.verify(_refs)
            if getattr(_report, "status", "") != "verified":
                return ToolResult(
                    ToolResultStatus.BLOCKED,
                    "[终局证据门] reason_code=evidence_below_threshold\n"
                    f"自报 evidence_refs 校验未通过（status={getattr(_report, 'status', '')}）。\n"
                    "出口: 修正引用后重试，或请人工确认 waive。",
                    "",
                    "update_goal",
                ), None
        _req = _requirements_completion_gate(host, gid)
        if _req is not None:
            return _req, None
        # 检查期间 Goal 被并发修改 → 已验证快照作废（不覆盖新版本、不静默刷新）。
        goal_after = goal_store.get(gid)
        if (
            not isinstance(goal_after, dict)
            or GoalStore.generation_of(goal_after) != GoalStore.generation_of(goal_before)
            or GoalStore.version_of(goal_after) != GoalStore.version_of(goal_before)
            or str(goal_after.get("status") or "") != str(goal_before.get("status") or "")
        ):
            return ToolResult(
                ToolResultStatus.FAILURE,
                "[收口拒绝] reason_code=goal_changed\n"
                f"goal {gid} 在验收检查期间发生变化（版本/代次/状态）；本次未写入。\n"
                "出口: get_goal 重新读取最新版本与事实后重试。",
                "",
                "update_goal",
            ), None
        proof = CompletionProof(
            goal_id=gid,
            goal_generation=GoalStore.generation_of(goal_before),
            goal_version=GoalStore.version_of(goal_before),
            task_exists=snap.exists,
            task_stamp=snap.stamp,
            task_sha256=snap.sha256,
        )
        return None, proof
    except Exception as exc:  # noqa: BLE001 — EVO-20260923: 账本不可读 → 不写终局（fail-closed）
        return ToolResult(
            ToolResultStatus.BLOCKED,
            f"[终局证据门] reason_code=probe_unavailable\n任务账本不可读（{exc}）；"
            "complete 拒绝书写（fail-closed）。\n出口: 修复账本可读性后重试，或请人工确认 waive。",
            "",
            "update_goal",
        ), None


def commit_goal_completion(
    host: Any,
    gid: str,
    *,
    proof: CompletionProof | None,
    expected_version: int | None = None,
    reason: str = "",
    spec_archive: dict | None = None,
) -> CompletionCommitResult:
    """两条普通完成入口共用的短写入路径（REQ-CLOSE-01）.

    锁序：Task 写锁（与 task_create/task_update 共用）→ Goal 文件锁（update 内部）。
    锁内只做快照标记/Goal 版本核对与必要写入；授权对账（reconcile）在 Task 锁
    释放后执行。任何核验失败都不写 Goal，不静默刷新调用方或已验证快照的版本。
    """
    if proof is None or proof.goal_id != gid:
        return CompletionCommitResult("goal_changed", detail="completion_proof_missing")
    audit_dir = str(getattr(host, "audit_dir", "") or "")
    if not audit_dir:
        return CompletionCommitResult("lock_unavailable", detail="audit_dir_missing")
    from llm_loop.introspection.goal import GoalStore, GoalVersionConflictError
    from llm_loop.introspection.task_store import (
        TaskLedgerInconsistentError,
        TaskStore,
        TaskStoreLockUnavailableError,
    )

    goal_store = GoalStore(audit_dir)
    task_store = TaskStore(audit_dir)
    completed: dict | None = None
    already = False
    try:
        with task_store.completion_lock(gid):
            try:
                snap = task_store.snapshot(gid, strict=True)
            except TaskLedgerInconsistentError as exc:
                return CompletionCommitResult("task_ledger_changed", detail=str(exc))
            if (
                snap.exists != proof.task_exists
                or snap.stamp != proof.task_stamp
                or snap.sha256 != proof.task_sha256
            ):
                return CompletionCommitResult(
                    "task_ledger_changed",
                    detail="任务图在验收后发生变化（账本标记不一致）；本次未写入",
                )
            current = goal_store.get(gid)
            if not isinstance(current, dict):
                return CompletionCommitResult("goal_changed", detail="goal_missing")
            current_version = GoalStore.version_of(current)
            if GoalStore.generation_of(current) != proof.goal_generation:
                return CompletionCommitResult("goal_changed", detail="goal_generation_changed")
            status = str(current.get("status") or "")
            if status == "complete":
                completed = current
                already = True
            elif status != "active":
                return CompletionCommitResult("goal_inactive", detail=f"status={status}")
            else:
                if expected_version is not None and current_version != int(expected_version):
                    return CompletionCommitResult(
                        "version_conflict",
                        expected=int(expected_version),
                        current=current_version,
                        owner_session_id=str(current.get("session_id") or ""),
                        last_checkpoint=_last_checkpoint(current),
                    )
                if current_version != proof.goal_version:
                    return CompletionCommitResult(
                        "version_conflict",
                        expected=int(proof.goal_version),
                        current=current_version,
                        owner_session_id=str(current.get("session_id") or ""),
                        last_checkpoint=_last_checkpoint(current),
                        detail="verified_snapshot_stale",
                    )
                try:
                    updated = goal_store.update(
                        gid,
                        "complete",
                        reason=reason,
                        spec_archive=spec_archive,
                        expected_version=current_version,
                        reconcile=False,
                    )
                except GoalVersionConflictError as exc:
                    return CompletionCommitResult(
                        "version_conflict",
                        expected=exc.expected,
                        current=exc.current,
                        owner_session_id=exc.owner_session_id,
                        last_checkpoint=exc.last_checkpoint,
                    )
                except ValueError as exc:
                    return CompletionCommitResult("goal_inactive", detail=str(exc))
                if not isinstance(updated, dict):
                    return CompletionCommitResult("goal_changed", detail="update_returned_none")
                completed = updated
    except TaskStoreLockUnavailableError as exc:
        return CompletionCommitResult("lock_unavailable", detail=str(exc))
    except Exception as exc:  # noqa: BLE001 — 写入失败如实返回，不宣称完成
        logger.warning("goal completion write failed for %s", gid, exc_info=True)
        return CompletionCommitResult("error", detail=f"{type(exc).__name__}: {exc}")
    # 授权对账：Task 写锁与 Goal 写锁均已释放；失败不撤销已提交的 Goal complete。
    reconcile_error = ""
    try:
        from llm_loop.core.autonomy_ledger import AutonomyMandateStore

        AutonomyMandateStore(audit_dir).reconcile(
            completed, generation=GoalStore.generation_of(completed)
        )
    except Exception as exc:  # noqa: BLE001 — Goal 已提交，恢复巡检按同一代次重试
        reconcile_error = f"{type(exc).__name__}: {exc}"
        logger.exception("autonomy reconciliation deferred for %s", gid)
    # 协助收口联动：与授权对账同处 Task/Goal 锁释放后；失败留给周期对账重试。
    try:
        from llm_loop.introspection.help_reconcile import reconcile_help_for_goal

        completed_status = str(completed.get("status") or "")
        if completed_status in ("complete", "archived"):
            reconcile_help_for_goal(audit_dir, gid, completed_status)
    except Exception as exc:  # noqa: BLE001 — Goal 已提交，协助收口不反向阻断终态
        if not reconcile_error:
            reconcile_error = f"{type(exc).__name__}: {exc}"
        logger.exception("help inbox reconciliation deferred for %s", gid)
    return CompletionCommitResult(
        "already_complete" if already else "completed",
        goal=completed,
        detail=(f"reconcile_failed:{reconcile_error}" if reconcile_error else ""),
    )


def _requirements_completion_gate(host: Any, gid: str) -> ToolResult | None:
    """Extra fail-closed REQ gate only for Goals with a pinned scope.

    Legacy Goals without requirements_scope retain their original semantics.
    The scope is immutable in GoalStore; no user-supplied complete args can
    select a weaker design or turn this check off.
    """
    try:
        from llm_loop.introspection.goal import GoalStore
        from llm_loop.introspection.goal_coverage import (
            audit_coverage,
            resolve_design_path,
        )

        audit_dir = str(host.audit_dir)
        goal = GoalStore(audit_dir).get(gid)
        scope = (goal or {}).get("requirements_scope")
        if not scope:
            return None
        if not isinstance(scope, dict) or set(scope) != {"design_path", "design_sha256"}:
            raise ValueError("pinned requirements scope malformed")
        verifier = _host_verifier(host)
        if verifier is None:
            raise ValueError("trusted evidence verifier unavailable")
        design = resolve_design_path(audit_dir, scope["design_path"])
        report = audit_coverage(
            design_path=design,
            audit_dir=audit_dir,
            goal_id=gid,
            required_design_sha256=scope["design_sha256"],
            evidence_verifier=verifier,
        )
        if report["status"] != "PASS":
            codes = sorted({item["code"] for item in report["issues"]})
            return ToolResult(
                ToolResultStatus.BLOCKED,
                "[REQ完成门] reason_code=requirement_coverage_unverified\n"
                f"goal {gid} REQ覆盖/可信证据未通过: {', '.join(codes[:10])}; "
                f"verified={report['requirements_verified']}/{report['requirements_total']}。"
                "\n出口: 核实批准设计SHA、全部必需Task、实时证据与范围批准，"
                "然后用相同Goal重验；不得以取消Task或自报完成绕过。",
                "",
                "update_goal",
            )
    except Exception as exc:  # noqa: BLE001 — 审计或verifier不可用必须拒绝写终局
        return ToolResult(
            ToolResultStatus.BLOCKED,
            "[REQ完成门] reason_code=requirement_scope_unavailable\n"
            f"goal {gid} 无法验证已绑定需求范围: {type(exc).__name__}: {exc}。"
            "\n出口: 修复受管设计/证据读取后重验，不能降级为旧Goal门禁。",
            "",
            "update_goal",
        )
    return None


def archive_gate(host: Any, gid: str, args: dict, goal: dict | None = None) -> ToolResult | None:
    """blocked→archived 归档出口前置门（DESIGN-20261220-goal-blocked-archive-v1）.

    归档 = 结束跟踪，不代表交付成功：**不**走 complete 证据门 / spec 归档门 /
    REQ 覆盖门。只校验: reason 非空 + 目标当前为 blocked（已 archived 幂等放行）。
    账本不可读时 fail-closed。
    """
    if str(args.get("status", "")).strip() != "archived":
        return None
    if not str(args.get("reason", "") or "").strip():
        return ToolResult(
            ToolResultStatus.BLOCKED,
            "[归档门] reason_code=archive_reason_missing\n"
            f"goal {gid} 归档须提供非空 reason（归档依据：重复/已交付/已迁移/已交接等，附精确引用）。\n"
            "出口: 补齐 reason 后重试。",
            "",
            "update_goal",
        )
    if goal is None and not getattr(host, "audit_dir", None):
        return ToolResult(
            ToolResultStatus.BLOCKED,
            "[归档门] reason_code=archive_probe_unavailable\n"
            f"goal {gid} 无法读取目标账本；拒绝书写（fail-closed）。",
            "",
            "update_goal",
        )
    from llm_loop.introspection.goal import GoalStore

    if goal is None:
        try:
            goal = GoalStore(str(host.audit_dir)).get(gid)
        except Exception as exc:  # noqa: BLE001 — 账本不可读 → fail-closed
            return ToolResult(
                ToolResultStatus.BLOCKED,
                "[归档门] reason_code=archive_probe_unavailable\n"
                f"目标账本不可读（{exc}）；拒绝书写（fail-closed）。",
                "",
                "update_goal",
            )
    if not isinstance(goal, dict):
        return ToolResult(
            ToolResultStatus.BLOCKED,
            "[归档门] reason_code=archive_probe_unavailable\n"
            f"goal {gid} 不存在或账本不可读；拒绝书写（fail-closed）。",
            "",
            "update_goal",
        )
    if GoalStore.is_dispatch_plan(goal):
        return ToolResult(
            ToolResultStatus.BLOCKED,
            "[归档门] reason_code=archive_dispatch_plan_not_allowed\n"
            f"goal {gid} 是聚合计划（dispatch plan）：只由已确认任务图的真实验收证据自动收口，不可归档。",
            "",
            "update_goal",
        )
    current = str(goal.get("status") or "")
    if current not in {"blocked", "archived"}:
        return ToolResult(
            ToolResultStatus.BLOCKED,
            "[归档门] reason_code=archive_requires_blocked\n"
            f"goal {gid} 当前 status={current or 'unknown'}；仅 blocked → archived（已归档幂等）。\n"
            "出口: active 请按 complete/blocked 原有路径处理；complete 为不可逆终态，不可归档。",
            "",
            "update_goal",
        )
    return None
