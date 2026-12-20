"""BranchLane 工具实现（DESIGN-20261105 §4.2 / §11 裁决，2026-11-05）.

4 个工具:
- lane_open: 登记一条 lane（分支 × worktree × goal，裁决强制 1:1）
- lane_update: 按 version CAS 更新可变字段
- lane_close: 终态收敛（merged/closed/abandoned，必须给 reason）
- lane_merge_request: 申请合入 main（无有效凭证一律拒绝，A10）

单一数据源: audit_dir/lanes.jsonl（当前态）+ lane_events.jsonl（只追加历史）。
失败口径: 参数缺失 / 1:1 违约 / CAS 冲突 / 损坏 一律 FAILURE 并带 reason_code，不静默降级。
"""

from __future__ import annotations

import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any

from llm_loop.core.lane_main_write_guard import STALE_AFTER_S
from llm_loop.core.message import ToolResult, ToolResultStatus
from llm_loop.introspection.lane import (
    LaneConstraintError,
    LaneFreezePrecheckError,
    LanePathConflict,
    LanePathConflictUnknown,
    LaneStore,
    LaneStoreConfigError,
    LaneStoreCorruptionError,
    LaneStoreLockUnavailable,
    LaneVersionConflictError,
)

LANE_OPEN_TOOL_DEF: dict = {
    "name": "lane_open",
    "description": (
        "登记一条可合并分支 lane（main 主线多 lane 并行的唯一入口，DESIGN-20261105 §4.2）。"
        "何时用: 在独立 worktree/分支上开工一个可交付改动、且最终要合回 main 时。"
        "硬约束（裁决）: lane 与 goal 强制 1:1——同一 goal 至多一条在途 main lane；"
        "并行拆分用 lane_role=sub 并复用同一 goal。subagent 的 --detach 隔离 worktree "
        "不登记（私有中间态，由父会话收口）。何时不用: 只读分析、或产出不打算合入 main。"
        "失败对策: branch/worktree/goal 占用冲突会如实返回已占用 lane_id。"
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "branch": {"type": "string", "description": "分支名（必填，在途唯一）"},
            "worktree": {"type": "string", "description": "工作树绝对路径（必填，在途唯一）"},
            "goal_id": {"type": "string", "description": "绑定的 goal id（必填，裁决 1:1）"},
            "base_main_sha": {
                "type": "string",
                "description": "分叉点 main sha（可选；缺省从 worktree HEAD 自动探测）",
            },
            "lane_role": {
                "type": "string",
                "enum": ["main", "sub"],
                "description": "main=该 goal 的唯一主 lane（默认）；sub=并行拆分，由 main 汇总",
            },
            "paths": {
                "type": "array",
                "items": {"type": "string"},
                "description": "本 lane 声明会改的路径（用于重叠检测与受影响验证；强烈建议填）",
            },
            "contract_changes": {
                "type": "array",
                "items": {"type": "string"},
                "description": "对外契约变更点（接口/协议/字段），会广播给其他在途 lane",
            },
            "priority": {"type": "string", "enum": ["normal", "hotfix"], "description": "hotfix 可插队"},
        },
        "required": ["branch", "worktree", "goal_id"],
    },
}

LANE_UPDATE_TOOL_DEF: dict = {
    "name": "lane_update",
    "description": (
        "按 version CAS 更新 lane 可变字段（设计 §4.2 / A9）。何时用: 推进状态、更新 head_sha、"
        "补充 paths/contract_changes、挂验证凭证 verify_ref。何时不用: 终态收敛用 lane_close。"
        "并发语义: expected_version 必须传上次回执的 version；冲突时回执带 current_version，"
        "重新读取后重试即可（在 flock 内检出，冲突不写入）。"
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "lane_id": {"type": "string", "description": "lane id（lane_open 回执）"},
            "expected_version": {"type": "integer", "description": "上次回执的 version（CAS）"},
            "status": {
                "type": "string",
                "enum": ["open", "active", "verifying", "merging"],
                "description": "在途状态（终态必须走 lane_close）",
            },
            "head_sha": {"type": "string", "description": "当前分支 head"},
            "paths": {"type": "array", "items": {"type": "string"}, "description": "替换声明路径集"},
            "contract_changes": {"type": "array", "items": {"type": "string"}},
            "verify_ref": {"type": "string", "description": "验证凭证引用（evidence:// 或凭证 id）"},
            "priority": {"type": "string", "enum": ["normal", "hotfix"]},
            "base_main_sha": {"type": "string", "description": "rebase 后新的分叉点"},
        },
        "required": ["lane_id", "expected_version"],
    },
}

LANE_CLOSE_TOOL_DEF: dict = {
    "name": "lane_close",
    "description": (
        "把 lane 收敛到终态（merged/closed/abandoned），必须给非空 reason（终态可归因）。"
        "何时用: 合并完成、主动放弃、或转交他人。何时不用: 仍在途（用 lane_update）。"
        "语义: 终态不可逆；重复提交同 status+reason 幂等返回。"
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "lane_id": {"type": "string"},
            "expected_version": {"type": "integer"},
            "status": {"type": "string", "enum": ["merged", "closed", "abandoned"]},
            "reason": {"type": "string", "description": "终态原因（必填，可归因）"},
        },
        "required": ["lane_id", "expected_version", "reason"],
    },
}

LANE_MERGE_REQUEST_TOOL_DEF: dict = {
    "name": "lane_merge_request",
    "description": (
        "申请把 lane 合入 main（设计 §4.4 / A10）。何时用: 分支已完成且验证通过。"
        "门禁: 无有效 verify_ref 一律拒绝（reason_code=verify_required）——先写验证凭证再申请。"
        "语义: 只把状态推进到 verifying 并入队，不执行 merge（执行权在合并队列/人）。"
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "lane_id": {"type": "string"},
            "expected_version": {"type": "integer"},
        },
        "required": ["lane_id", "expected_version"],
    },
}

LANE_REAP_TOOL_DEF: dict = {
    "name": "lane_reap",
    "description": (
        "收尾长期不动的 lane（DESIGN-20261114 §4.3）。"
        "何时用: 发现 lane 卡在非终态（如停在 verifying）数日，需要按可证判据收敛时。"
        "硬约束（裁决）: 三判据必须同时成立才收口——超时 + 注入式 liveness 探针判 dead + 工作树干净；"
        "判死只认探针，「超时」只是筛候选（超时≠死亡）。"
        "liveness 谓词不可用时一律不收口（fail-closed），只输出 liveness_unavailable。"
        "收口状态固定 abandoned。收口不等于清理（D2）：工作树删除是独立的不可逆第二步，"
        "默认不执行，只在回执里给出可粘贴的 git worktree remove 命令；"
        "确需自动删除时必须同时传 remove_worktree=true 与 confirm=true。"
        "何时不用: 只想看谁在途用 coordination_status；带 --force 的清理不在本工具权限内。"
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "dry_run": {"type": "boolean", "description": "只报告不动作（默认 true）"},
            "ttl_hours": {"type": "number", "description": "闲置判据阈值小时数（默认 168）"},
            "limit": {"type": "integer", "description": "本次最多处理候选数（默认 20）"},
            "remove_worktree": {
                "type": "boolean",
                "description": "收口后是否回收工作树目录（不可逆；默认 false，且需 confirm=true）",
            },
            "confirm": {
                "type": "boolean",
                "description": "不可逆动作（删工作树）的显式二次确认（默认 false）",
            },
        },
    },
}

LANE_TOOL_DEFS = [
    LANE_OPEN_TOOL_DEF,
    LANE_REAP_TOOL_DEF,
    LANE_UPDATE_TOOL_DEF,
    LANE_CLOSE_TOOL_DEF,
    LANE_MERGE_REQUEST_TOOL_DEF,
]


def lane_store_from_host(host: Any) -> LaneStore | None:
    """M2-A 共享构造（P1-B: 工具入口与 merge queue 同一配置源）：经宿主显式
    注入的 lane_lock_strict / lane_enforce_cross_goal / lane_repo_root 构造
    store（默认全关=历史行为）。INV-1/INV-2 配置非法时显式抛
    LaneStoreConfigError，不静默降级为 store_unavailable。生产 enforce 由宿主
    配置开启——工具层不自行升级模式。"""
    audit_dir = str(host.audit_dir) if getattr(host, "audit_dir", None) else ""
    if not audit_dir:
        return None
    try:
        return LaneStore(
            audit_dir,
            lock_strict=bool(getattr(host, "lane_lock_strict", False)),
            enforce_cross_goal=bool(getattr(host, "lane_enforce_cross_goal", False)),
            repo_root=str(getattr(host, "lane_repo_root", "") or "") or None,
        )
    except LaneStoreConfigError:
        raise
    except OSError:
        return None


def _store(host: Any) -> LaneStore | None:
    return lane_store_from_host(host)


def _render_write_diagnostics(store: LaneStore) -> str:
    """M2-A 写后诊断（best-effort，仅最近一次写操作）：跨 Goal warn 提示与
    event_append_failed 披露（§3.2-6 双事实）。strict 未启用时通常为空。"""
    lines: list[str] = []
    report = getattr(store, "last_cross_goal_report", None) or {}
    for item in (report.get("conflicts") or [])[:5]:
        tag = "（realpath 辅助，best-effort）" if item.get("best_effort") else ""
        lines.append(
            f"\n⚠ 跨 Goal 路径重叠{tag}: lane={item.get('lane_id')} "
            f"goal={item.get('goal_id')} shared={','.join(item.get('shared') or [])}"
        )
    for item in (report.get("unknowns") or [])[:5]:
        lines.append(
            f"\n⚠ 冲突面 unknown: lane={item.get('lane_id')} goal={item.get('goal_id')} {item.get('reason')}"
        )
    for item in (report.get("same_goal_overlaps") or [])[:5]:
        lines.append(
            f"\nℹ 同 Goal 路径重叠（main/sub 合法并行，仅提示）: lane={item.get('lane_id')} "
            f"shared={','.join(item.get('shared') or [])}"
        )
    if getattr(store, "last_event_append_failed", False):
        lines.append(
            "\n⚠ event_append_failed: lane 事件写入失败，主账本已提交——两个独立事实"
            "（§3.2-6），请复核 lane_events.jsonl"
        )
    return "".join(lines)


def _fail(message: str, tool: str, reason_code: str) -> ToolResult:
    return ToolResult(
        ToolResultStatus.FAILURE, f"[{reason_code}] {message}", "", tool
    )


def _require_goal_enabled(host: Any) -> bool:
    """lane_require_goal 开关（默认 false）：由宿主显式注入，不直接读环境。

    与 merge_queue.auto_merge_enabled 同口径：新增直接环境访问会撞
    runtime_env_access_gate 的单向棘轮，也会制造「工具认为开了、宿主认为关」
    两处口径。默认 false 是硬要求——§1 E19 有 6 条已合并的真实 lane 用
    不在账本的 goal_id，硬拒会切断这类合法用法。
    """
    return bool(getattr(host, "lane_require_goal", False))


def _render_precheck_notes(precheck: dict) -> str:
    """把 precheck 结果渲染成回执附加段；无告警时返回空串（零噪声）。"""
    lines: list[str] = []
    overlaps = precheck.get("overlap_warning") or []
    if overlaps:
        detail = "; ".join(
            f"{o.get('lane_id')}({o.get('status')}) 共享 {','.join(o.get('shared_paths') or [])}"
            for o in overlaps[:5]
        )
        lines.append(f"路径重叠告警: {detail}（已登记；开工前确认是否重复开发）")
    if precheck.get("goal_unknown"):
        lines.append(
            f"goal 告警: {precheck.get('goal_id')} 不在 goals.jsonl"
            "（可能是探针或账本已轮转；lane_require_goal=true 时会硬拒）"
        )
    # M4-A（DESIGN-20261116 §6）: contract_changes 同键声明提示——纯提示、零阻断、
    # 零审批；同键 ≠ 设计冲突（语义由模型/人判）；不读 approved_by/自报理由。
    same_keys = precheck.get("contract_same_key_warning") or []
    if same_keys:
        parts = []
        for h in same_keys[:8]:
            key = str(h.get("key") or "")
            lane = str(h.get("lane_id") or "")
            goal = str(h.get("goal_id") or "")
            parts.append(f"{key} ← {lane}(goal={goal})")
        lines.append(
            "contract 同键声明提示（非冲突结论）: "
            + "; ".join(parts)
            + "（同键≠设计冲突，语义由模型/人判；纯提示，不阻断、不审批）"
        )
    err = precheck.get("error")
    if err:
        lines.append(f"预检不可用: {err}（已按无告警继续登记）")
    return ("\n" + "\n".join(lines)) if lines else ""


def _probe_head(worktree: str) -> str:
    """从工作树探测 HEAD；失败返回空（不阻断登记，但回执提示）。"""
    try:
        proc = subprocess.run(
            ["git", "-C", worktree, "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    if proc.returncode != 0:
        return ""
    return proc.stdout.strip()


def _inflight_note(store: LaneStore, exclude: str = "") -> str:
    """在途 lane 概览（U5：让并发方看见是否有人已改同一片）。摘要失败不得阻断主操作。"""
    try:
        rows = [row for row in store.list() if row.get("lane_id") != exclude]
    except Exception:  # noqa: BLE001 — 概览属附加信息
        return ""
    if not rows:
        return "\n在途 lane: 无（当前唯一）"
    lines = [
        f"{row.get('lane_id')} {row.get('branch')} goal={row.get('goal_id')} "
        f"paths={','.join(row.get('paths') or []) or '-'}"
        for row in rows[:5]
    ]
    return "\n在途 lane（开工前先查重叠，避免重复开发）:\n  " + "\n  ".join(lines)


def run_lane_open(ctx: Any, host: Any, args: dict) -> ToolResult:
    try:
        store = _store(host)
    except LaneStoreConfigError as exc:
        return _fail(f"[invalid_config] {exc}", "lane_open", "invalid_config")
    if store is None:
        return _fail("audit_dir 未装配，lane 账本不可用", "lane_open", "store_unavailable")
    branch = str(args.get("branch", "") or "").strip()
    worktree = str(args.get("worktree", "") or "").strip()
    goal_id = str(args.get("goal_id", "") or "").strip()
    missing = [n for n, v in (("branch", branch), ("worktree", worktree), ("goal_id", goal_id)) if not v]
    if missing:
        return _fail(f"缺少必填参数 {missing}", "lane_open", "missing_param")

    base_sha = str(args.get("base_main_sha", "") or "").strip() or _probe_head(worktree)
    owner_sid = ""
    try:
        from llm_loop.introspection.tools_status import bound_session_id

        owner_sid = bound_session_id() or ""
    except Exception:  # noqa: BLE001 — 会话绑定仅用于显示
        owner_sid = ""

    # P4 开门预检（R4）：纯读、只加提示，绝不让它阻断合法登记。
    precheck: dict = {}
    try:
        precheck = store.precheck(
            branch=branch,
            worktree=worktree,
            goal_id=goal_id,
            paths=args.get("paths") or [],
            contract_changes=args.get("contract_changes") or [],
        )
    except Exception as exc:  # noqa: BLE001 — 预检是附加信息，失败降级为提示
        precheck = {"error": f"{type(exc).__name__}: {exc}"}
    if precheck.get("goal_unknown") and _require_goal_enabled(host):
        return _fail(
            f"goal_id 不在 goals.jsonl 且 lane_require_goal=true: {goal_id}",
            "lane_open",
            "goal_not_found",
        )

    try:
        lane = store.create(
            branch=branch,
            worktree=worktree,
            base_main_sha=base_sha,
            goal_id=goal_id,
            owner_session_id=owner_sid,
            lane_role=str(args.get("lane_role", "main") or "main"),
            paths=args.get("paths") or [],
            contract_changes=args.get("contract_changes") or [],
            priority=str(args.get("priority", "normal") or "normal"),
        )
    except LaneStoreLockUnavailable as exc:
        return _fail(f"[lock_unavailable] strict 模式锁不可用，未写入: {exc}", "lane_open", "lock_unavailable")
    except LanePathConflict as exc:
        shared = "; ".join(
            f"{c['lane_id']}(goal={c['goal_id']}) shared={','.join(c['shared'])}" for c in exc.conflicts
        )
        return _fail(
            f"[path_conflict] 跨 Goal 路径确证重叠（enforce 硬拒），未写入: {shared}",
            "lane_open",
            "path_conflict",
        )
    except LanePathConflictUnknown as exc:
        items = "; ".join(f"{u['lane_id']}(goal={u['goal_id']}): {u['reason']}" for u in exc.unknowns)
        return _fail(
            f"[path_conflict_unknown] 冲突面不可判定（enforce fail-closed），未写入: {items}",
            "lane_open",
            "path_conflict_unknown",
        )
    except LaneStoreConfigError as exc:
        return _fail(f"[invalid_config] {exc}", "lane_open", "invalid_config")
    except LaneConstraintError as exc:
        return _fail(str(exc), "lane_open", "constraint_violation")
    except LaneStoreCorruptionError as exc:
        return _fail(str(exc), "lane_open", "store_corruption")
    except OSError as exc:
        return _fail(f"账本写入失败: {exc}", "lane_open", "io_error")

    base_note = "" if base_sha else "\n注意: base_main_sha 未探测到，合并前必须补（否则无法判断落后度）。"
    return ToolResult(
        ToolResultStatus.SUCCESS,
        f"[lane 已登记] lane_id={lane.lane_id} version={lane.version} status={lane.status}\n"
        f"branch={lane.branch} role={lane.lane_role} goal={lane.goal_id}\n"
        f"base_main_sha={lane.base_main_sha or '-'} paths={','.join(lane.paths) or '-'}{base_note}"
        f"{_render_precheck_notes(precheck)}"
        f"{_render_write_diagnostics(store)}"
        f"{_inflight_note(store, exclude=lane.lane_id)}",
        "",
        "lane_open",
    )


def run_lane_update(ctx: Any, host: Any, args: dict) -> ToolResult:
    try:
        store = _store(host)
    except LaneStoreConfigError as exc:
        return _fail(f"[invalid_config] {exc}", "lane_update", "invalid_config")
    if store is None:
        return _fail("audit_dir 未装配，lane 账本不可用", "lane_update", "store_unavailable")
    lane_id = str(args.get("lane_id", "") or "").strip()
    if not lane_id:
        return _fail("缺少必填参数 ['lane_id']", "lane_update", "missing_param")
    raw_expected = args.get("expected_version")
    if raw_expected is None:
        return _fail("expected_version 必须是整数（CAS）", "lane_update", "missing_param")
    try:
        expected = int(raw_expected)
    except (TypeError, ValueError):
        return _fail("expected_version 必须是整数（CAS）", "lane_update", "missing_param")

    fields: dict[str, Any] = {}
    for key in ("status", "head_sha", "paths", "contract_changes", "verify_ref", "priority", "base_main_sha"):
        if key in args and args[key] is not None:
            fields[key] = args[key]
    if not fields:
        return _fail("至少提供一个待更新字段", "lane_update", "missing_param")

    try:
        entry = store.update(lane_id, expected_version=expected, **fields)
    except LaneVersionConflictError as exc:
        return ToolResult(
            ToolResultStatus.FAILURE,
            f"[version_conflict] lane={exc.lane_id} expected={exc.expected} "
            f"current={exc.current}；未写入。重新读取后用 current 重试。",
            "",
            "lane_update",
        )
    except LaneStoreLockUnavailable as exc:
        return _fail(f"[lock_unavailable] strict 模式锁不可用，未写入: {exc}", "lane_update", "lock_unavailable")
    except LanePathConflict as exc:
        shared = "; ".join(
            f"{c['lane_id']}(goal={c['goal_id']}) shared={','.join(c['shared'])}" for c in exc.conflicts
        )
        return _fail(
            f"[path_conflict] 跨 Goal 路径确证重叠（enforce 硬拒），未写入: {shared}",
            "lane_update",
            "path_conflict",
        )
    except LanePathConflictUnknown as exc:
        items = "; ".join(f"{u['lane_id']}(goal={u['goal_id']}): {u['reason']}" for u in exc.unknowns)
        return _fail(
            f"[path_conflict_unknown] 冲突面不可判定（enforce fail-closed），未写入: {items}",
            "lane_update",
            "path_conflict_unknown",
        )
    except LaneStoreConfigError as exc:
        return _fail(f"[invalid_config] {exc}", "lane_update", "invalid_config")
    except LaneConstraintError as exc:
        return _fail(str(exc), "lane_update", "constraint_violation")
    except LaneStoreCorruptionError as exc:
        return _fail(str(exc), "lane_update", "store_corruption")
    except OSError as exc:
        return _fail(f"账本写入失败: {exc}", "lane_update", "io_error")

    return ToolResult(
        ToolResultStatus.SUCCESS,
        f"[lane 已更新] lane_id={entry['lane_id']} version={entry['version']} "
        f"status={entry['status']} head={str(entry.get('head_sha') or '-')[:12]}"
        f"{_render_write_diagnostics(store)}",
        "",
        "lane_update",
    )


def _close_idle_hours(entry: dict) -> float | None:
    """距 last_activity 的小时数；naive/不可解析返回 None（不据此授权）。"""
    raw = str(entry.get("last_activity") or "").strip()
    if not raw:
        return None
    try:
        ts = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if ts.tzinfo is None:
        return None
    return (datetime.now().astimezone() - ts).total_seconds() / 3600.0


def _close_authorization(store: LaneStore, host: Any, lane_id: str) -> str:
    """非属主 lane_close 的机械授权判据（收口治理③b，2026-11-10）。

    返回空串=放行；非空=拒绝说明。无属主/无会话身份/属主本人不设限；属主
    失配时只认两类**可证事实**：该 lane 的合并队列已 merged，或闲置 ≥ 守卫的
    STALE_AFTER_S（4h）。都不满足则拒绝——堵「任何会话可 close 任何 lane」的
    治理缺口（2026-11-10 复核：close 仅 CAS，无属主判定；2026-11-09 曾靠该缺口
    人工代收口僵尸 lane，属应急通道，不应常开）。读不到判定材料时放行，由
    store.close 的 CAS/终态不可逆约束兜底（拒绝须基于已证事实）。
    """
    try:
        entry = store.get(lane_id)
    except Exception:  # noqa: BLE001 — 判定材料读不到：保持既有语义
        return ""
    if entry is None:
        return ""
    owner = str(entry.get("owner_session_id") or "")
    if not owner:
        return ""
    try:
        from llm_loop.introspection.tools_status import bound_session_id

        caller = str(bound_session_id() or "")
    except Exception:  # noqa: BLE001
        caller = ""
    if not caller or caller == owner:
        return ""
    queue_row = None
    try:
        from llm_loop.introspection.merge_queue import MergeQueueStore

        audit_dir = str(host.audit_dir) if getattr(host, "audit_dir", None) else ""
        if audit_dir:
            queue_row = MergeQueueStore(audit_dir, create=False).get(lane_id)
    except Exception:  # noqa: BLE001 — 队列不可读不构成放行依据，继续看闲置事实
        queue_row = None
    if queue_row is not None and str(queue_row.get("status")) == "merged":
        return ""
    idle = _close_idle_hours(entry)
    if idle is not None and idle * 3600.0 >= STALE_AFTER_S:
        return ""
    return (
        f"lane 属主为其他会话（{owner[:8]}…），且无可证收口事实"
        f"（队列未 merged；闲置 {f'{idle:.1f}h' if idle is not None else '不可判定'}"
        f" < {STALE_AFTER_S / 3600.0:.0f}h）。"
        "请协调属主收口，或等事实成立（队列 merged / 闲置超时）后重试；"
        "reason 需引用事实。"
    )


def _lane_close_repo_root(store: LaneStore, host: Any, entry: dict) -> str:
    """定位能核验 refs/heads/main 的仓库根（空串=不可判定，调用方 fail-closed）。"""
    candidates: list[str] = []
    raw = str(getattr(host, "lane_repo_root", "") or "").strip()
    if raw:
        candidates.append(raw)
    store_root = getattr(store, "_repo_root", None)
    if store_root:
        candidates.append(str(store_root))
    worktree = str(entry.get("worktree") or "")
    if worktree:
        resolved = _resolve_lane_worktree(worktree, raw or str(store_root or ""))
        if resolved:
            from llm_loop.core.lane_main_write_guard import _main_repo_root

            root = _main_repo_root(resolved)
            if root:
                candidates.append(root)
    for cand in candidates:
        try:
            path = Path(str(cand)).expanduser()
            if path.is_dir():
                return str(path.resolve())
        except (OSError, RuntimeError):
            continue
    return ""


def _merged_close_proof(store: LaneStore, host: Any, lane_id: str) -> tuple[str, str]:
    """lane_close(status=merged) 的真实 main 核验：返回 (reason_code, detail)，空=通过。

    P0-3：合并登记必须证明 lane 候选 head_sha 已在真实 refs/heads/main 历史中；
    detached HEAD 上 merge --ff-only 只移动 HEAD 不算完成。无法判定按未通过处理。
    """
    try:
        entry = store.get(lane_id)
    except Exception as exc:  # noqa: BLE001 — 读不到 lane 不构成放行依据
        return "lane_unreadable", f"无法读取 lane 记录：{exc}"
    if entry is None:
        # lane 不存在：交给 store.close 的既有约束回执处理，不在这里抢答
        return "", ""
    from llm_loop.introspection.merge_queue import verify_head_on_main

    repo_root = _lane_close_repo_root(store, host, entry)
    proof = verify_head_on_main(repo_root, str(entry.get("head_sha") or ""))
    if proof.get("ok"):
        return "", ""
    code = str(proof.get("reason_code") or "merge_not_on_main")
    detail = str(proof.get("detail") or code)
    return code, f"lane 不能标记 merged：{detail}"


def run_lane_close(ctx: Any, host: Any, args: dict) -> ToolResult:
    try:
        store = _store(host)
    except LaneStoreConfigError as exc:
        return _fail(f"[invalid_config] {exc}", "lane_close", "invalid_config")
    if store is None:
        return _fail("audit_dir 未装配，lane 账本不可用", "lane_close", "store_unavailable")
    lane_id = str(args.get("lane_id", "") or "").strip()
    reason = str(args.get("reason", "") or "").strip()
    if not lane_id:
        return _fail("缺少必填参数 ['lane_id']", "lane_close", "missing_param")
    if not reason:
        return _fail("reason 必填（终态可归因）", "lane_close", "missing_param")
    raw_expected = args.get("expected_version")
    if raw_expected is None:
        return _fail("expected_version 必须是整数（CAS）", "lane_close", "missing_param")
    try:
        expected = int(raw_expected)
    except (TypeError, ValueError):
        return _fail("expected_version 必须是整数（CAS）", "lane_close", "missing_param")

    denial = _close_authorization(store, host, lane_id)
    if denial:
        return _fail(
            f"[close_not_authorized] {denial}",
            "lane_close",
            "close_not_authorized",
        )

    target_status = str(args.get("status", "closed") or "closed")
    if target_status == "merged":
        # P0-3：merged 终态必须证明候选已在真实 refs/heads/main 上（fail-closed）
        proof_code, proof_detail = _merged_close_proof(store, host, lane_id)
        if proof_code:
            return _fail(proof_detail, "lane_close", proof_code)

    try:
        entry = store.close(
            lane_id,
            expected_version=expected,
            status=target_status,
            reason=reason,
        )
    except LaneVersionConflictError as exc:
        return ToolResult(
            ToolResultStatus.FAILURE,
            f"[version_conflict] lane={exc.lane_id} expected={exc.expected} "
            f"current={exc.current}；未写入。重新读取后用 current 重试。",
            "",
            "lane_close",
        )
    except LaneStoreLockUnavailable as exc:
        # BUG-09: close 不做重叠检查，但 strict 锁保护仍生效（锁不可用→拒写）。
        return _fail(f"[lock_unavailable] strict 模式锁不可用，未写入: {exc}", "lane_close", "lock_unavailable")
    except LaneStoreConfigError as exc:
        return _fail(f"[invalid_config] {exc}", "lane_close", "invalid_config")
    except LaneConstraintError as exc:
        return _fail(str(exc), "lane_close", "constraint_violation")
    except LaneStoreCorruptionError as exc:
        return _fail(str(exc), "lane_close", "store_corruption")
    except OSError as exc:
        return _fail(f"账本写入失败: {exc}", "lane_close", "io_error")

    return ToolResult(
        ToolResultStatus.SUCCESS,
        f"[lane 已收敛] lane_id={entry['lane_id']} status={entry['status']} "
        f"reason={entry.get('close_reason')} version={entry['version']}"
        f"{_render_write_diagnostics(store)}",
        "",
        "lane_close",
    )


_OFFICIAL_R9_GATE_COMMAND = "bash scripts/ci_gate.sh"


def _probe_branch(worktree: str) -> str:
    """从工作树探测当前分支；失败返回空串（调用方 fail-closed）。"""
    try:
        proc = subprocess.run(
            ["git", "--no-optional-locks", "-C", worktree, "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    if proc.returncode != 0:
        return ""
    return proc.stdout.strip()


def _r9_env_precheck(host: Any, worktree: str) -> str:
    """官方 R9 环境准入预检（只读；不启动审查员）。空串=可用，否则 reason_code。

    口径与 registry 的 R9 探针一致：Host 审查权威必须存在并暴露 pinned 探针
    选择器；选择器抛异常=环境不可用（pinned 探针/node 不可解析），返回 None=
    该候选不适用 pinned 探针。两者都无法证明"冻结后审查能启动"，一律按未通过
    处理（fail-closed），避免再次出现冻结后才发现 R9 不可用的死锁。
    """
    authority = getattr(host, "review_admission", None)
    if authority is None:
        # R9 并行回归修复（run4 实证）：此处不得回退到进程级全局单例
        # （HostReviewAdmission.current()）——xdist 同 worker 上先跑的测试建立全局
        # 单例后，「host 未装配审查授权」的 fail-closed 场景会被全局探针误判为
        # r9_env_not_applicable（pinned 对未装配 worktree 恒 None），两轮 ci_gate
        # 均红。审查权威必须来自 host 装配本身：缺失即环境不可用（fail-closed）。
        # 生产 host 装配齐全，不受影响。
        return "r9_env_unavailable"
    selector = getattr(authority, "preflight_args", None)
    if not callable(selector):
        return "r9_env_unavailable"
    try:
        pinned = selector(
            {
                "action": "start",
                "kind": "full_test",
                "workdir": worktree,
                "command": _OFFICIAL_R9_GATE_COMMAND,
            }
        )
    except Exception:  # noqa: BLE001 — 探针/node 不可解析即环境不可用
        return "r9_env_unavailable"
    if pinned is None:
        return "r9_env_not_applicable"
    if not isinstance(pinned, dict) or not (pinned.get("argv") or []):
        return "r9_env_invalid"
    return ""


def _freeze_precheck(host: Any):
    """构造 active→verifying 的冻结前门禁（纯读；未通过即零写入）。

    依次核：精确候选身份（工作树可解析 / 分支 / HEAD / base 齐备且与账本一致）
    → 工作树清洁（只认精确工作树根）→ 官方 R9 环境准入。任一项无法证明即拒绝。
    """

    def precheck(entry: dict) -> str:
        repo_root = str(getattr(host, "lane_repo_root", "") or "")
        worktree = _resolve_lane_worktree(str(entry.get("worktree") or ""), repo_root)
        if not worktree:
            return "candidate_worktree_unresolved"
        branch = str(entry.get("branch") or "")
        head = str(entry.get("head_sha") or "")
        base = str(entry.get("base_main_sha") or "")
        if not branch or not head or not base:
            return "candidate_identity_incomplete"
        if _probe_branch(worktree) != branch:
            return "candidate_branch_mismatch"
        if _probe_head(worktree) != head:
            return "candidate_head_mismatch"
        state = _probe_tree_state(worktree)
        if state != "clean":
            return f"worktree_{state}"
        return _r9_env_precheck(host, worktree)

    return precheck


def run_lane_merge_request(ctx: Any, host: Any, args: dict) -> ToolResult:
    try:
        store = _store(host)
    except LaneStoreConfigError as exc:
        return _fail(f"[invalid_config] {exc}", "lane_merge_request", "invalid_config")
    if store is None:
        return _fail("audit_dir 未装配，lane 账本不可用", "lane_merge_request", "store_unavailable")
    lane_id = str(args.get("lane_id", "") or "").strip()
    if not lane_id:
        return _fail("缺少必填参数 ['lane_id']", "lane_merge_request", "missing_param")
    raw_expected = args.get("expected_version")
    if raw_expected is None:
        return _fail("expected_version 必须是整数（CAS）", "lane_merge_request", "missing_param")
    try:
        expected = int(raw_expected)
    except (TypeError, ValueError):
        return _fail("expected_version 必须是整数（CAS）", "lane_merge_request", "missing_param")

    try:
        current = store.get(lane_id)
    except LaneStoreCorruptionError as exc:
        return _fail(str(exc), "lane_merge_request", "store_corruption")
    if current is None:
        return _fail(f"lane 不存在: {lane_id}", "lane_merge_request", "not_found")
    if not str(current.get("verify_ref") or "").strip():
        return _fail(
            "无有效验证凭证（A10：无凭证不合）。先用 lane_update 写 verify_ref 再申请。",
            "lane_merge_request",
            "verify_required",
        )
    try:
        entry = store.request_merge(
            lane_id, expected_version=expected, precheck=_freeze_precheck(host)
        )
    except LaneFreezePrecheckError as exc:
        detail = f" — {exc.detail}" if exc.detail else ""
        return _fail(
            f"冻结前预检未通过，lane 保持 {current.get('status')}（零写入）: "
            f"{exc.reason_code}{detail}",
            "lane_merge_request",
            exc.reason_code,
        )
    except LaneVersionConflictError as exc:
        return ToolResult(
            ToolResultStatus.FAILURE,
            f"[version_conflict] lane={exc.lane_id} expected={exc.expected} "
            f"current={exc.current}；未写入。",
            "",
            "lane_merge_request",
        )
    except LaneConstraintError as exc:
        return _fail(str(exc), "lane_merge_request", "constraint_violation")
    except OSError as exc:
        return _fail(f"账本写入失败: {exc}", "lane_merge_request", "io_error")

    return ToolResult(
        ToolResultStatus.SUCCESS,
        f"[已申请合并] lane_id={entry['lane_id']} status={entry['status']} version={entry['version']} "
        f"verify_ref={entry.get('verify_ref')}\n"
        "说明: lane 已转入 merging 态；尚未进入合并队列"
        "（需另行 lane_queue_submit 才会入队），也未执行任何 merge。",
        "",
        "lane_merge_request",
    )


# ---------------- lane 生命周期收尾（P2，DESIGN-20261114 §4.3） ----------------


def _resolve_lane_worktree(worktree: str, repo_root: str = "") -> str:
    """Resolve legacy ~/ and relative paths without using the Agent's cwd."""
    if not worktree:
        return ""
    try:
        path = Path(worktree).expanduser()
        if not path.is_absolute():
            if not repo_root:
                return ""
            path = Path(repo_root).expanduser() / path
        return str(path.resolve(strict=True)) if path.is_dir() else ""
    except (OSError, RuntimeError):
        return ""


def _probe_tree_state(worktree: str) -> str:
    """Only the exact Git worktree root can prove clean; never a parent repo."""
    if not worktree:
        return "unknown"
    try:
        top = subprocess.run(
            ["git", "--no-optional-locks", "-C", worktree, "rev-parse", "--show-toplevel"],
            capture_output=True, text=True, timeout=5, check=False,
        )
        if top.returncode != 0 or Path(top.stdout.strip()).resolve() != Path(worktree).resolve():
            return "unknown"
        proc = subprocess.run(
            ["git", "--no-optional-locks", "-C", worktree, "status", "--porcelain", "--untracked-files=all"],
            capture_output=True, text=True, timeout=15, check=False,
        )
    except (OSError, RuntimeError, subprocess.SubprocessError):
        return "unknown"
    if proc.returncode != 0:
        return "unknown"
    return "clean" if not (proc.stdout or "").strip() else "dirty"


def _liveness_probe(host: Any):
    """Prefer durable global deletion evidence; metadata alone proves only life.

    Archived/missing/unreadable sessions and an idle run lock are not death.
    Reuse the existing recovery SessionStore rather than another watcher.
    """
    probe = getattr(host, "lane_liveness_probe", None)
    if callable(probe):
        return probe
    store = getattr(host, "recovery_session_store", None)
    presence = getattr(store, "global_presence_state", None)
    if callable(presence):
        def global_liveness(owner: str) -> str:
            try:
                state = presence(owner)
                if not isinstance(state, str):
                    return "unknown"
                return {"deleted": "dead", "present": "alive"}.get(state, "unknown")
            except Exception:  # noqa: BLE001 - corrupt or unavailable identity
                return "unknown"

        return global_liveness
    get_meta = getattr(store, "get_meta", None)
    if not callable(get_meta):
        return None

    def session_liveness(owner: str) -> str:
        try:
            meta = get_meta(owner)
            return "alive" if getattr(meta, "status", None) == "active" else "unknown"
        except Exception:  # noqa: BLE001 - no proof of death
            return "unknown"

    return session_liveness


def _remove_worktree(worktree: str) -> tuple[bool, str]:
    """回收工作树目录（不带 --force）；失败只回报事实，不回滚已完成的收口。"""
    try:
        proc = subprocess.run(
            ["git", "worktree", "remove", worktree],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)[:200]
    if proc.returncode != 0:
        return False, ((proc.stderr or proc.stdout or "").strip())[:200]
    return True, ""


def _reap_store_or_failure(host: Any) -> LaneStore | ToolResult:
    """Resolve the reap store without hiding invalid Host lock configuration."""
    try:
        store = _store(host)
    except LaneStoreConfigError as exc:
        return _fail(f"[invalid_config] {exc}", "lane_reap", "invalid_config")
    if store is None:
        return _fail("audit_dir 未装配，lane 账本不可用", "lane_reap", "store_unavailable")
    return store


def run_lane_reap(ctx: Any, host: Any, args: dict) -> ToolResult:
    """lane 生命周期收尾（P2）。默认 dry_run=true：零写账本、零动工作树。"""
    store = _reap_store_or_failure(host)
    if isinstance(store, ToolResult):
        return store
    dry_run = bool(args.get("dry_run", True))
    remove_worktree = bool(args.get("remove_worktree", False))
    confirm = bool(args.get("confirm", False))
    try:
        ttl_hours = float(args.get("ttl_hours", 168))
    except (TypeError, ValueError):
        return _fail("ttl_hours 必须是数字（小时）", "lane_reap", "invalid_param")
    try:
        limit = int(args.get("limit", 20))
    except (TypeError, ValueError):
        return _fail("limit 必须是整数", "lane_reap", "invalid_param")
    probe = _liveness_probe(host)
    repo_root = str(getattr(host, "lane_repo_root", "") or "")
    def tree_probe(worktree: str) -> str:
        return _probe_tree_state(_resolve_lane_worktree(worktree, repo_root))

    try:
        result = store.reap_candidates(
            ttl_hours=ttl_hours,
            limit=limit,
            liveness_probe=probe,
            tree_probe=tree_probe,
        )
    except LaneStoreCorruptionError as exc:
        return _fail(str(exc), "lane_reap", "store_corruption")
    except OSError as exc:
        return _fail(f"账本读取失败: {exc}", "lane_reap", "io_error")

    candidates = result.get("candidates") or []
    counts = result.get("counts") or {}
    scanned = result.get("scanned")
    liveness_ok = bool(result.get("liveness_available"))

    if dry_run:
        lines = [
            f"[lane_reap dry-run] 扫描在途 {scanned} 条，超时候选 {len(candidates)} 条"
            f"（conclusive {counts.get('conclusive', 0)} / suspect {counts.get('suspect', 0)}"
            f" / unavailable {counts.get('unavailable', 0)}）；"
            f"liveness_available={liveness_ok}；dry_run 不写账本、不动工作树。"
        ]
        for cand in candidates[:10]:
            lines.append(
                f"  - {cand.get('lane_id')} idle={cand.get('idle_hours')}h"
                f" liveness={cand.get('liveness')} tree={cand.get('tree_state')}"
                f" → {cand.get('verdict')}"
            )
        return ToolResult(ToolResultStatus.SUCCESS, "\n".join(lines), "", "lane_reap")

    if not liveness_ok:
        return ToolResult(
            ToolResultStatus.SUCCESS,
            "[liveness_unavailable] 无可用 liveness 谓词，零动作（fail-closed："
            "超时≠死亡，探不到不等于已死）。"
            f"扫描在途 {scanned} 条，超时候选 {len(candidates)} 条，全部未处理。",
            "",
            "lane_reap",
        )

    closed: list[str] = []
    flagged: list[str] = []
    kept: list[dict] = []
    removed: list[str] = []
    pending_remove: list[dict] = []
    conflicts: list[dict] = []
    for cand in candidates:
        lane_id = str(cand.get("lane_id") or "")
        verdict = str(cand.get("verdict") or "")
        if verdict == "conclusive":
            reason = f"reaped:idle={cand.get('idle_hours')}h;liveness=dead;tree=clean"
            # The verdict belongs to the scanned version, not to whichever
            # version happens to exist when a retry reads the ledger. A resumed
            # owner must never be closed on stale idle/death/clean evidence.
            worktree = _resolve_lane_worktree(str(cand.get("worktree") or ""), repo_root)
            owner = str(cand.get("owner_session_id") or "")
            try:
                still_dead = bool(owner and probe and str(probe(owner)).strip().lower() == "dead")
                still_clean = _probe_tree_state(worktree) == "clean"
            except Exception:  # noqa: BLE001 - unavailable evidence is not death
                still_dead = still_clean = False
            if not (still_dead and still_clean):
                conflicts.append({"lane_id": lane_id, "result": "evidence_changed"})
                continue
            try:
                # Reuse the existing queue lock: a concurrent confirmation
                # cannot acquire a merge slot between this check and closure.
                from llm_loop.introspection.merge_queue import MergeQueueStore

                queue = MergeQueueStore(store._dir, create=False)
                with queue._file_lock():
                    if any(row.get("lane_id") == lane_id for row in queue.list()):
                        conflicts.append({"lane_id": lane_id, "result": "queue_inflight"})
                        continue
                    store.close(
                        lane_id, expected_version=int(cand["version"]),
                        status="abandoned", reason=reason,
                    )
            except LaneVersionConflictError:
                conflicts.append({"lane_id": lane_id, "result": "version_conflict"})
                continue
            except LaneConstraintError as exc:
                conflicts.append(
                    {"lane_id": lane_id, "result": "constraint_violation", "detail": str(exc)}
                )
                continue
            except (OSError, RuntimeError, ValueError, TypeError, AttributeError) as exc:
                # Corrupt/unavailable queue or Lane evidence cannot authorize closure.
                conflicts.append({"lane_id": lane_id, "result": "io_error", "detail": str(exc)})
                continue
            closed.append(lane_id)
            if remove_worktree and confirm and worktree:
                ok, detail = _remove_worktree(worktree)
                if ok:
                    removed.append(lane_id)
                else:
                    store.append_lane_event(
                        "lane.worktree_kept", lane_id=lane_id, detail=detail
                    )
                    kept.append({"lane_id": lane_id, "detail": detail})
            else:
                pending_remove.append({"lane_id": lane_id, "worktree": worktree})
        elif verdict == "suspect":
            store.append_lane_event(
                "lane.stale_suspected",
                lane_id=lane_id,
                idle_hours=cand.get("idle_hours"),
                liveness=cand.get("liveness"),
                tree_state=cand.get("tree_state"),
            )
            flagged.append(lane_id)

    lines = [
        f"[lane_reap applied] 扫描在途 {scanned} 条，超时候选 {len(candidates)} 条；"
        f"已收口 {len(closed)}、标疑 {len(flagged)}、未处理/冲突 {len(conflicts)}、"
        f"已回收工作树 {len(removed)}、待人工清理 {len(pending_remove)}、工作树保留 {len(kept)}。"
    ]
    for lane_id in closed:
        lines.append(f"  - 已收口 abandoned: {lane_id}")
    for lane_id in flagged:
        lines.append(f"  - 标疑（状态与目录均未动）: {lane_id}")
    for item in conflicts:
        lines.append(f"  - 未处理 {item.get('result')}: {item.get('lane_id')}")
    for item in kept:
        lines.append(f"  - 工作树保留: {item.get('lane_id')}（{item.get('detail')}）")
    for lane_id in removed:
        lines.append(f"  - 工作树已回收: {lane_id}")
    for item in pending_remove:
        lines.append(
            f"  - 待人工清理（D2：收口≠清理，默认不删目录）: git worktree remove "
            f"{item.get('worktree')}  # lane {item.get('lane_id')}"
        )
    return ToolResult(ToolResultStatus.SUCCESS, "\n".join(lines), "", "lane_reap")
