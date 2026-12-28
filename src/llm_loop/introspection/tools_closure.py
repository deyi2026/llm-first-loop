"""delivery_closure_check：最终交互前的只读交付闭环聚合（RULE-AI-39）.

只读原则：本工具不写 Goal/Task 账本、不修复、不取消作业；所有数据从既有
权威源读取，读不到按 fail-closed 记 unknown（不得当通过）。
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any

from llm_loop.core.message import ToolResult, ToolResultStatus
from llm_loop.core.run_context import current_session_id, workspace_base
from llm_loop.introspection.audit_projection import data_dir_for_audit
from llm_loop.introspection.goal import GoalStore
from llm_loop.introspection.task_store import TaskStore
from llm_loop.timekeeping import system_local_now

DELIVERY_CLOSURE_CHECK_TOOL_DEF: dict = {
    "name": "delivery_closure_check",
    "description": (
        "只读交付闭环检查：聚合 Goal/Task 证据门、Task 证据真实性、交付物存在性、"
        "工作树卫生、验证新鲜度、清理清单、后台 job/子代理、副作用登记、受管服务运行态与"
        "自主授权状态，返回 {ok, checks:[{id,state,detail}], blockers, summary}。"
        "最终回复前调用；fail 必须修复后重验，unknown 不得当 pass。只读、无副作用、不自动修复。"
        "deliverables 支持 file:<path> / dir:<path> / commit:<sha>（或裸路径）；"
        "services 传 web/feishu/wecom/learning/all；temp_paths 传自建临时路径（存在即 fail）。"
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "goal_id": {
                "type": "string",
                "description": "目标 id（可选；缺省当前会话活动 Goal）",
            },
            "deliverables": {
                "type": "array",
                "items": {"type": "string"},
                "description": "交付物引用：file:<path> / dir:<path> / commit:<sha> / 裸路径",
            },
            "services": {
                "type": "array",
                "items": {"type": "string"},
                "description": "需核对的受管服务：web / feishu / wecom / learning / all",
            },
            "temp_paths": {
                "type": "array",
                "items": {"type": "string"},
                "description": "自建临时文件/目录路径：仍存在即 fail（清理清单检查）",
            },
            "strict_workspace": {
                "type": "boolean",
                "description": "true 时未跟踪文件也判 fail；默认仅跟踪文件改动/暂存判 fail、未跟踪记 warn",
            },
            "repo_root": {
                "type": "string",
                "description": "git 工作树根（可选；缺省当前 workspace 根）",
            },
        },
        "required": [],
    },
}


def _check(
    check_id: str, state: str, detail: str, *, evidence_ref: str = ""
) -> dict[str, str]:
    row = {"id": check_id, "state": state, "detail": detail}
    if evidence_ref:
        row["evidence_ref"] = evidence_ref
    return row


def _run_git(repo_root: str, args: list[str], *, timeout: int = 15) -> subprocess.CompletedProcess:
    from llm_loop.tools.task_execution import _task_git_env

    env = _task_git_env()
    env["GIT_OPTIONAL_LOCKS"] = "0"
    return subprocess.run(
        ["git", "-C", repo_root, *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        env=env,
        check=False,
    )


def _check_goal(
    store: GoalStore, goal_id: str, session_id: str
) -> tuple[dict[str, str], dict | None]:
    try:
        goal = (
            store.get(goal_id)
            if goal_id
            else store.get(prefer_session_id=session_id, strict_session=True)
        )
    except Exception as exc:  # noqa: BLE001 - 读不到按 unknown，fail-closed
        return _check("goal", "unknown", f"Goal 账本不可读: {type(exc).__name__}: {exc}"), None
    if not isinstance(goal, dict):
        return _check("goal", "fail", f"Goal 不存在/本会话无活动 Goal（goal_id={goal_id or '<session>'}）"), None
    gid = str(goal.get("id") or "")
    owner = str(goal.get("session_id") or "")
    if session_id and owner and owner != session_id:
        return _check("goal", "fail", f"Goal {gid} 属于其他会话，不能作为当前会话交付闭环"), goal
    status = str(goal.get("status") or "")
    if status != "active":
        return _check("goal", "fail", f"Goal {gid} 状态={status}（非 active）"), goal
    return _check("goal", "pass", f"Goal {gid} active, generation={GoalStore.generation_of(goal)}"), goal


def _task_snapshot(audit_dir: str, goal_id: str, verifier: Any) -> tuple[str, Any]:
    tasks_dir = Path(audit_dir) / "tasks"
    if not tasks_dir.exists():
        return "absent", None
    store = TaskStore(audit_dir, evidence_verifier=verifier)
    return "ok", store.snapshot(goal_id)


def _check_tasks(goal_id: str, audit_dir: str, verifier: Any) -> tuple[dict[str, str], list[Any]]:
    try:
        state, snap = _task_snapshot(audit_dir, goal_id, verifier)
    except Exception as exc:  # noqa: BLE001
        return _check("tasks", "unknown", f"Task 账本不可读: {type(exc).__name__}: {exc}"), []
    if state == "absent" or snap is None:
        return _check("tasks", "pass", "无 Task 账本（未使用任务图）"), []
    if not snap.complete:
        return (
            _check(
                "tasks",
                "unknown",
                f"Task 账本不完整（bad_lines={snap.bad_lines}, reason={snap.reason}）",
            ),
            [],
        )
    tasks = list(snap.tasks.values())
    if not tasks:
        return _check("tasks", "pass", "Task 账本为空"), []
    open_tasks = [t for t in tasks if str(t.status) != "done"]
    if open_tasks:
        rows = ", ".join(f"{t.task_id}={t.status}" for t in open_tasks[:8])
        return (
            _check("tasks", "fail", f"未完成任务 {len(open_tasks)}/{len(tasks)}: {rows}"),
            tasks,
        )
    return _check("tasks", "pass", f"全部 {len(tasks)} 个 Task 均 done"), tasks


def _check_evidence(tasks: list[Any], verifier: Any) -> dict[str, str]:
    if not tasks:
        return _check("task_evidence", "pass", "无 Task（无需核对 Task 证据）")
    problems: list[str] = []
    checked = 0
    for t in tasks:
        if str(t.status) != "done":
            continue
        refs = list(getattr(t, "evidence_refs", []) or [])
        if not getattr(t, "evidence_required", False) and not refs:
            continue
        if not refs:
            problems.append(f"{t.task_id}: evidence_required=true 但 evidence_refs 为空")
            continue
        if verifier is not None:
            try:
                report = verifier.verify(refs)
            except Exception as exc:  # noqa: BLE001
                return _check(
                    "task_evidence",
                    "unknown",
                    f"{t.task_id} 证据校验器异常: {type(exc).__name__}: {exc}",
                )
            checked += 1
            if report.status != "verified":
                problems.append(f"{t.task_id}: evidence verify={report.status} ref={report.failing_ref}")
        else:
            status = str(getattr(t, "evidence_verification_status", "not_checked"))
            if status != "verified":
                return _check(
                    "task_evidence",
                    "unknown",
                    f"{t.task_id} 有 evidence_refs 但未装配 verify 且记录状态={status}",
                )
            checked += 1
    if problems:
        return _check("task_evidence", "fail", "; ".join(problems[:8]))
    return _check("task_evidence", "pass", f"Task 证据核对通过（检查 {checked} 个带证据任务）")


def _resolve_path(raw: str, repo_root: str) -> Path:
    p = Path(raw).expanduser()
    if not p.is_absolute():
        p = Path(repo_root) / p
    return p


def _check_deliverables(items: list[str], repo_root: str) -> dict[str, str]:
    if not items:
        return _check("deliverables", "warn", "未提供 deliverables（跳过交付物存在性核对）")
    failures: list[str] = []
    warnings: list[str] = []
    checked = 0
    for raw in items:
        ref = str(raw or "").strip()
        if not ref:
            continue
        if ref.startswith(("url:", "http://", "https://", "lane:", "service:")):
            return _check(
                "deliverables",
                "unknown",
                f"deliverables 引用类型不在本工具可核范围: {ref[:80]}；"
                "文件/目录用 file:/dir:，提交用 commit:<sha>，服务用 services 参数",
            )
        if ref.startswith(("commit:", "git:")):
            sha = ref.split(":", 1)[1].strip()
            try:
                exists = _run_git(repo_root, ["rev-parse", "--verify", f"{sha}^{{commit}}"])
            except Exception as exc:  # noqa: BLE001
                return _check("deliverables", "unknown", f"git 校验失败: {type(exc).__name__}: {exc}")
            if exists.returncode != 0:
                failures.append(f"commit 不存在: {sha[:16]}")
                continue
            checked += 1
            try:
                anc = _run_git(repo_root, ["merge-base", "--is-ancestor", sha, "HEAD"])
                if anc.returncode != 0:
                    warnings.append(f"commit {sha[:12]} 存在但不在 HEAD 祖先链")
            except Exception:  # noqa: BLE001 - 祖先关系是附加信息，不推翻存在性
                warnings.append(f"commit {sha[:12]} 祖先关系未核")
            continue
        kind = "file"
        target = ref
        if ref.startswith("file:"):
            kind, target = "file", ref.split(":", 1)[1]
        elif ref.startswith("dir:"):
            kind, target = "dir", ref.split(":", 1)[1]
        p = _resolve_path(target, repo_root)
        checked += 1
        if kind == "dir":
            if not p.is_dir():
                failures.append(f"目录不存在: {p}")
        elif not p.is_file():
            failures.append(f"文件不存在: {p}")
    if failures:
        return _check("deliverables", "fail", "; ".join(failures[:8]))
    detail = f"交付物存在性通过（{checked} 项）"
    if warnings:
        return _check("deliverables", "warn", detail + "；" + "; ".join(warnings[:4]))
    return _check("deliverables", "pass", detail)


def _check_workspace(repo_root: str, strict: bool) -> dict[str, str]:
    try:
        res = _run_git(repo_root, ["status", "--porcelain"])
    except Exception as exc:  # noqa: BLE001
        return _check("workspace", "unknown", f"git status 失败: {type(exc).__name__}: {exc}")
    if res.returncode != 0:
        return _check("workspace", "unknown", f"非 git 工作树或 git 报错: {res.stderr.strip()[:200]}")
    tracked: list[str] = []
    untracked: list[str] = []
    for line in res.stdout.splitlines():
        if not line.strip():
            continue
        if line.startswith("?? "):
            untracked.append(line[3:].strip())
        else:
            tracked.append(line.strip())
    if tracked:
        return _check(
            "workspace",
            "fail",
            f"工作树有未提交改动 {len(tracked)} 项: " + ", ".join(tracked[:8]),
        )
    if untracked:
        state = "fail" if strict else "warn"
        return _check(
            "workspace",
            state,
            f"存在未跟踪文件 {len(untracked)} 项"
            + ("（strict_workspace=true）" if strict else "（确认非自己遗留后清理）")
            + ": "
            + ", ".join(untracked[:8]),
        )
    return _check("workspace", "pass", "git 工作树干净")


def _check_jobs(ctx: Any, session_id: str) -> dict[str, str]:
    registry = getattr(ctx, "job_registry", None) if ctx is not None else None
    if registry is None:
        return _check("background_jobs", "unknown", "job_registry 未装配（不代表没有后台作业）")
    try:
        active: set[str] = set()
        for job in registry.active_all():
            if str(getattr(job, "session_id", "") or "") != session_id:
                continue
            if bool(getattr(job, "done", False)) or bool(getattr(job, "killed", False)):
                continue
            active.add(str(getattr(job, "id", "") or "?"))
        if hasattr(registry, "snapshots_for_session"):
            for snap in registry.snapshots_for_session(session_id):
                if str(snap.get("state") or "") == "running":
                    active.add(str(snap.get("job_id") or "?"))
    except Exception as exc:  # noqa: BLE001
        return _check("background_jobs", "unknown", f"后台作业采集失败: {type(exc).__name__}: {exc}")
    if active:
        return _check("background_jobs", "fail", "仍有运行中的后台作业: " + ", ".join(sorted(active)[:8]))
    return _check("background_jobs", "pass", "本会话无运行中的后台作业")


def _check_subagents(ctx: Any, session_id: str) -> dict[str, str]:
    runner = getattr(ctx, "subagent_runner", None) if ctx is not None else None
    if runner is None:
        return _check("subagents", "unknown", "subagent_runner 未装配（不代表没有子代理在跑）")
    try:
        active: set[str] = set()
        queried = False
        if hasattr(runner, "active_children"):
            queried = True
            active.update(str(x) for x in (runner.active_children(session_id) or []))
        if hasattr(runner, "pending_obligations"):
            queried = True
            for item in runner.pending_obligations(session_id) or []:
                if isinstance(item, dict):
                    active.add(str(item.get("id") or "?"))
                else:
                    active.add(str(item))
        if not queried:
            return _check("subagents", "unknown", "subagent_runner 缺少活动查询接口（无法确认无子代理在跑）")
    except Exception as exc:  # noqa: BLE001
        return _check("subagents", "unknown", f"子代理采集失败: {type(exc).__name__}: {exc}")
    if active:
        return _check("subagents", "fail", "仍有运行中的子代理/未收结果: " + ", ".join(sorted(active)[:8]))
    return _check("subagents", "pass", "本会话无运行中的子代理")


def _side_effect_snapshot(session_id: str) -> list[dict[str, Any]]:
    from llm_loop.core.loop.side_effects import SideEffectRegistry

    registry = SideEffectRegistry.instance()
    if getattr(registry, "_path", None) is None:
        raise RuntimeError("SideEffectRegistry 未绑定 data_dir")
    # 终态 job 的 revocable 副作用按只读投影显示为已结算，避免跨进程重启后
    # 已结束的 process_bg 永远显示为未决；本工具只读，不写 side_effects.json。
    return registry.snapshot_with_terminal_job_state(session_id)


def _check_side_effects(session_id: str) -> dict[str, str]:
    try:
        items = _side_effect_snapshot(session_id)
    except Exception as exc:  # noqa: BLE001
        return _check("side_effects", "unknown", f"副作用登记不可读/未装配: {type(exc).__name__}: {exc}")
    active = [it for it in items if not it.get("settled_at")]
    if active:
        rows = ", ".join(
            f"{it.get('id')}({it.get('tool')}/{it.get('kind')},revocable={it.get('revocable')})"
            for it in active[:6]
        )
        return _check("side_effects", "fail", f"未决副作用 {len(active)} 项: {rows}")
    return _check("side_effects", "pass", "无未决副作用登记")


def _check_services(data_dir: Path, services: list[str]) -> dict[str, str]:
    wanted = [str(s or "").strip().lower() for s in services if str(s or "").strip()]
    if not wanted:
        return _check("services", "warn", "未指定 services（跳过服务运行态核对）")
    try:
        from llm_loop.runtime.service_control import ManagedServiceDeploymentStore
        from llm_loop.tools.builtin.service_control import _compose_status_body
    except Exception as exc:  # noqa: BLE001
        return _check("services", "unknown", f"服务状态组件不可用: {type(exc).__name__}: {exc}")
    store = ManagedServiceDeploymentStore(data_dir)
    failures: list[str] = []
    unknowns: list[str] = []
    checked = 0
    for target in wanted:
        try:
            body = _compose_status_body(store, target, "targets")
        except Exception as exc:  # noqa: BLE001
            unknowns.append(f"{target}: status 不可读 {type(exc).__name__}: {exc}")
            continue
        svc_map = body.get("services") if isinstance(body, dict) else None
        if not isinstance(svc_map, dict) or not svc_map:
            unknowns.append(f"{target}: 无服务条目")
            continue
        for name, entry in svc_map.items():
            if not isinstance(entry, dict):
                unknowns.append(f"{name}: 条目形态不可解析")
                continue
            checked += 1
            alive = entry.get("alive")
            matches = entry.get("matches_desired_generation")
            restart_required = entry.get("restart_required")
            if alive is False or matches is False or restart_required is True:
                failures.append(
                    f"{name}: alive={alive} matches_desired_generation={matches} restart_required={restart_required}"
                )
            elif alive is not True or matches is not True:
                unknowns.append(f"{name}: alive={alive} matches_desired_generation={matches}")
    if failures:
        return _check("services", "fail", "; ".join(failures[:8]))
    if unknowns:
        return _check("services", "unknown", "; ".join(unknowns[:8]))
    return _check("services", "pass", f"受管服务运行态与 desired 代一致（{checked} 项）")


def _check_authorization(audit_dir: str, session_id: str, goal_id: str) -> dict[str, str]:
    ledger = Path(audit_dir) / "autonomy_mandates.jsonl"
    if not ledger.exists():
        return _check("authorization", "warn", "本会话无自主授权记录（非自主任务可忽略）")
    try:
        from llm_loop.core.autonomy_mandate import AutonomyMandateStore, effective_status
    except Exception as exc:  # noqa: BLE001
        return _check("authorization", "unknown", f"自主授权组件不可用: {type(exc).__name__}: {exc}")
    store = AutonomyMandateStore(audit_dir)
    try:
        rec = store.latest(session_id) if session_id else None
    except Exception as exc:  # noqa: BLE001
        return _check("authorization", "unknown", f"授权账本不可读: {type(exc).__name__}: {exc}")
    if not rec:
        return _check("authorization", "warn", "本会话无自主授权记录（非自主任务可忽略）")
    status = effective_status(rec)
    mid = str(rec.get("mandate_id") or "")
    if status != "active":
        return _check("authorization", "warn", f"mandate {mid} 状态={status}")
    if goal_id and str(rec.get("goal_id") or "") != goal_id:
        return _check("authorization", "warn", f"mandate {mid} 绑定 goal={rec.get('goal_id')} != {goal_id}")
    return _check("authorization", "pass", f"mandate {mid} active（goal 匹配，允许自动接续）")


def _check_envelopes(audit_dir: str, session_id: str, goal_id: str) -> dict[str, str]:
    ledger = Path(audit_dir) / "delivery_authorizations.json"
    if not ledger.exists():
        return _check("delivery_authorization", "warn", "无交付授权包记录（默认权限内任务可忽略）")
    try:
        from llm_loop.core.delivery_authorization import DeliveryAuthorizationStore

        store = DeliveryAuthorizationStore(audit_dir)
        records = store.list_for_session(session_id)
        active = store.resolve_active(session_id=session_id, goal_id=goal_id)
    except Exception as exc:  # noqa: BLE001
        return _check("delivery_authorization", "unknown", f"授权包账本不可读: {type(exc).__name__}: {exc}")
    if active:
        caps = ",".join(sorted((active.get("capabilities") or {}).keys()))
        return _check(
            "delivery_authorization",
            "pass",
            f"envelope {active.get('envelope_id')} active capabilities={caps} expires={active.get('expires_at')}",
        )
    states = ", ".join(f"{r.get('envelope_id')}={r.get('effective_state')}" for r in records[-4:])
    return _check("delivery_authorization", "warn", f"无有效活动授权包（记录: {states or '无'}）")


def _parse_ts(raw: Any) -> float | None:
    from datetime import datetime

    try:
        dt = datetime.fromisoformat(str(raw))
    except (TypeError, ValueError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=system_local_now().tzinfo)
    return dt.timestamp()


def _check_freshness(
    goal: dict | None, tasks: list[Any], deliverables: list[str], repo_root: str
) -> dict[str, str]:
    stamps: list[float] = []
    for task in tasks:
        ts = _parse_ts(getattr(task, "evidence_verified_at", ""))
        if ts is not None:
            stamps.append(ts)
    for cp in (goal or {}).get("checkpoints") or []:
        ts = _parse_ts(cp.get("ts", ""))
        if ts is not None:
            stamps.append(ts)
    evidence_ts = max(stamps) if stamps else None
    latest_file: float | None = None
    label = ""
    for raw in deliverables or []:
        ref = str(raw or "").strip()
        if not ref or ref.startswith(
            ("commit:", "git:", "url:", "http://", "https://", "lane:", "service:")
        ):
            continue
        target = ref.split(":", 1)[1] if ref.startswith(("file:", "dir:")) else ref
        p = Path(target).expanduser()
        if not p.is_absolute():
            p = Path(repo_root) / p
        try:
            mt = p.stat().st_mtime
        except OSError:
            continue
        if latest_file is None or mt > latest_file:
            latest_file = mt
            label = str(p)
    if latest_file is None:
        return _check("freshness", "pass", "无文件交付物 mtime（跳过新鲜度比较）")
    if evidence_ts is None:
        return _check("freshness", "warn", f"交付物存在但无 Task 证据/checkpoint 时间可比较: {label}")
    if latest_file > evidence_ts + 1.0:
        return _check("freshness", "fail", f"交付物最后修改晚于最近验证/checkpoint: {label}")
    return _check("freshness", "pass", f"交付物 mtime 不晚于最近验证/checkpoint: {label}")


def _check_cleanup(
    repo_root: str, strict: bool, temp_paths: list[str] | None
) -> dict[str, str]:
    leftovers: list[str] = []
    for raw in temp_paths or []:
        text = str(raw or "").strip()
        if not text:
            continue
        p = Path(text).expanduser()
        if not p.is_absolute():
            p = Path(repo_root) / p
        if p.exists():
            leftovers.append(str(p))
    if leftovers:
        return _check("cleanup", "fail", "临时路径仍存在: " + ", ".join(leftovers[:8]))
    try:
        res = _run_git(repo_root, ["status", "--porcelain"])
    except Exception as exc:  # noqa: BLE001
        return _check("cleanup", "unknown", f"git status 失败: {type(exc).__name__}")
    if res.returncode != 0:
        return _check("cleanup", "unknown", f"非 git 工作树: {res.stderr.strip()[:120]}")
    untracked = [
        line[3:].strip() for line in res.stdout.splitlines() if line.startswith("?? ")
    ]
    if untracked:
        state = "fail" if strict else "warn"
        return _check(
            "cleanup",
            state,
            f"未跟踪遗留文件 {len(untracked)} 项: " + ", ".join(untracked[:8]),
        )
    return _check("cleanup", "pass", "无临时路径遗留/未跟踪文件")


def build_closure_report(
    *,
    audit_dir: str,
    ctx: Any,
    host: Any,
    goal_id: str = "",
    deliverables: list[str] | None = None,
    services: list[str] | None = None,
    strict_workspace: bool = False,
    repo_root: str = "",
    session_id: str = "",
    temp_paths: list[str] | None = None,
) -> dict[str, Any]:
    audit = str(audit_dir)
    sid = session_id or str(current_session_id.get() or "")
    checks: list[dict[str, str]] = []
    goal_store = GoalStore(audit)
    goal_check, goal = _check_goal(goal_store, goal_id, sid)
    checks.append(goal_check)
    resolved_goal_id = str((goal or {}).get("id") or goal_id)
    verifier = getattr(ctx, "task_evidence_verifier", None) if ctx is not None else None
    task_check, tasks = _check_tasks(resolved_goal_id, audit, verifier)
    checks.append(task_check)
    checks.append(_check_evidence(tasks, verifier))
    root = repo_root or workspace_base()
    checks.append(_check_deliverables(list(deliverables or []), root))
    checks.append(_check_workspace(root, strict_workspace))
    checks.append(_check_freshness(goal, tasks, list(deliverables or []), root))
    checks.append(_check_cleanup(root, strict_workspace, temp_paths))
    checks.append(_check_jobs(ctx, sid))
    checks.append(_check_subagents(ctx, sid))
    checks.append(_check_side_effects(sid))
    checks.append(_check_services(data_dir_for_audit(audit), list(services or [])))
    checks.append(_check_authorization(audit, sid, resolved_goal_id))
    checks.append(_check_envelopes(audit, sid, resolved_goal_id))
    blockers = [c for c in checks if c["state"] in ("fail", "unknown")]
    counts = {state: sum(1 for c in checks if c["state"] == state) for state in ("pass", "warn", "fail", "unknown")}
    summary = (
        f"pass={counts['pass']} warn={counts['warn']} fail={counts['fail']} "
        f"unknown={counts['unknown']}；blockers={len(blockers)}"
    )
    return {
        "ok": not blockers,
        "goal_id": resolved_goal_id,
        "generated_at": system_local_now().isoformat(),
        "checks": checks,
        "blockers": blockers,
        "summary": summary,
    }


def run_delivery_closure_check(ctx: Any, host: Any, args: dict) -> ToolResult:
    name = "delivery_closure_check"
    audit = getattr(host, "audit_dir", None)
    if not audit:
        return ToolResult(ToolResultStatus.FAILURE, "[交付闭环检查不可用] audit_dir 未装配", "", name)
    deliverables = args.get("deliverables") or []
    services = args.get("services") or []
    temp_paths = args.get("temp_paths") or []
    if not isinstance(deliverables, list) or any(not isinstance(x, str) for x in deliverables):
        return ToolResult(ToolResultStatus.FAILURE, "[参数错误] deliverables 须为字符串数组", "", name)
    if not isinstance(services, list) or any(not isinstance(x, str) for x in services):
        return ToolResult(ToolResultStatus.FAILURE, "[参数错误] services 须为字符串数组", "", name)
    if not isinstance(temp_paths, list) or any(not isinstance(x, str) for x in temp_paths):
        return ToolResult(ToolResultStatus.FAILURE, "[参数错误] temp_paths 须为字符串数组", "", name)
    report = build_closure_report(
        audit_dir=str(audit),
        ctx=ctx,
        host=host,
        goal_id=str(args.get("goal_id") or "").strip(),
        deliverables=[str(x) for x in deliverables],
        services=[str(x) for x in services],
        strict_workspace=bool(args.get("strict_workspace") or False),
        repo_root=str(args.get("repo_root") or "").strip(),
        temp_paths=[str(x) for x in temp_paths],
    )
    return ToolResult(
        ToolResultStatus.SUCCESS,
        json.dumps(report, ensure_ascii=False, indent=2),
        "",
        name,
    )
