"""审计账本只读投影（goals.jsonl / lanes.jsonl）共享层（review F7）.

Board 与 help_reconcile 对同一账本必须得出同一结论：把「按账本归约出每个 id 的
最新状态/终态」的逻辑与终态常量收敛到这里，避免两份实现漂移。
"""

from __future__ import annotations

import json
from pathlib import Path

# 终态 Goal 状态（complete/archived）与终态 Lane 状态单一来源。
# 注意：本模块必须是叶子（不得 import lane）：lane → task_claim → task_store →
# goal → help_reconcile → 本模块 会构成 runtime import 环（R9 arch guard）。
# 因此 Lane 终态常量在本模块定义，lane.py 反向复用。
TERMINAL_GOAL_STATUSES = ("complete", "archived")
TERMINAL_LANE_STATUSES = ("merged", "closed", "abandoned")
LANE_FINGERPRINT_FIELDS = (
    "goal_id",
    "branch",
    "worktree",
    "status",
    "base_main_sha",
    "head_sha",
    "verify_ref",
    "paths",
    "contract_changes",
    "lane_role",
    "priority",
    "owner_session_id",
)


def lane_fingerprint(row: dict) -> str:
    """同版本 lane 行是否同一事实的指纹（有意义字段全集）."""
    return json.dumps(
        {field: row.get(field) for field in LANE_FINGERPRINT_FIELDS},
        sort_keys=True,
        ensure_ascii=False,
        default=str,
    )


def load_goal_statuses(audit_dir: str | Path) -> tuple[dict[str, str], list[str]]:
    """读 goals.jsonl（last-write-wins）→ ({goal_id: status}, degraded).

    degraded 含: goal_ledger_missing / goal_ledger_unreadable / goal_ledger_bad_rows:N。
    坏行（非法 JSON/非 dict/缺 id）如实计数进 degraded（不静默），其余按合法行继续。
    """
    path = Path(audit_dir) / "goals.jsonl"
    if not path.is_file():
        return {}, ["goal_ledger_missing"]
    statuses: dict[str, str] = {}
    parsed = 0
    bad_rows = 0
    try:
        with path.open("r", encoding="utf-8") as fh:
            for line in fh:
                raw = line.strip()
                if not raw:
                    continue
                try:
                    row = json.loads(raw)
                except json.JSONDecodeError:
                    bad_rows += 1
                    continue
                if not isinstance(row, dict):
                    bad_rows += 1
                    continue
                gid = str(row.get("id") or "").strip()
                if not gid:
                    bad_rows += 1
                    continue
                statuses[gid] = str(row.get("status") or "")
                parsed += 1
    except (OSError, UnicodeDecodeError):
        return {}, ["goal_ledger_unreadable"]
    degraded: list[str] = []
    if bad_rows:
        degraded.append(f"goal_ledger_bad_rows:{bad_rows}")
    if parsed == 0 and bad_rows == 0:
        try:
            if path.stat().st_size > 0:
                degraded.append("goal_ledger_unreadable")
        except OSError:
            degraded.append("goal_ledger_unreadable")
    return statuses, degraded


def load_lane_rows(audit_dir: str | Path) -> tuple[list[dict], list[str]]:
    """读 lanes.jsonl 原始行 → (rows, degraded).

    缺失/不可读 → ([], [lane_ledger_missing | lane_ledger_unreadable])。
    坏 JSON / 非 dict 行跳过并计数（lane_ledger_bad_rows:N）。
    """
    path = Path(audit_dir) / "lanes.jsonl"
    if not path.is_file():
        return [], ["lane_ledger_missing"]
    rows: list[dict] = []
    bad_rows = 0
    try:
        with path.open("r", encoding="utf-8") as fh:
            for line in fh:
                raw = line.strip()
                if not raw:
                    continue
                try:
                    row = json.loads(raw)
                except json.JSONDecodeError:
                    bad_rows += 1
                    continue
                if not isinstance(row, dict):
                    bad_rows += 1
                    continue
                rows.append(row)
    except (OSError, UnicodeDecodeError):
        return [], ["lane_ledger_unreadable"]
    if not rows and bad_rows == 0:
        try:
            if path.stat().st_size > 0:
                return [], ["lane_ledger_unreadable"]
        except OSError:
            return [], ["lane_ledger_unreadable"]
    degraded = [f"lane_ledger_bad_rows:{bad_rows}"] if bad_rows else []
    return rows, degraded


def reduce_lane_rows(
    rows: list[dict], degraded: list[str]
) -> tuple[dict[str, dict], dict]:
    """按 lane_id 最高 version 归约 → ({lane_id: latest_row}, meta)。

    与既有 Board 口径一致（fail-closed）：
    - 非法 version（非 int / bool / <1）的 lane 不给结论（lane_version_invalid:<id>）；
    - 同版本有意义字段不同（分叉）→ 最高版本分叉的 lane 不给结论
      （lane_version_conflict:<id>）；低版本历史分叉只留证据
      （lane_version_conflict_history:<id>:vN）；
    - meta: lane_rows_total / duplicate_lane_ids / lane_conflicts。
    """
    latest: dict[str, dict] = {}
    totals: dict[str, int] = {}
    seen_fingerprints: dict[str, dict[int, str]] = {}
    conflicted: dict[str, set[int]] = {}
    invalid: set[str] = set()
    for row in rows:
        lane_id = str(row.get("lane_id") or "").strip()
        if not lane_id:
            degraded.append("lane_row_without_id")
            continue
        version = row.get("version")
        if not isinstance(version, int) or isinstance(version, bool) or version < 1:
            degraded.append(f"lane_version_invalid:{lane_id}")
            invalid.add(lane_id)
            continue
        totals[lane_id] = totals.get(lane_id, 0) + 1
        fingerprint = lane_fingerprint(row)
        per_version = seen_fingerprints.setdefault(lane_id, {})
        if version in per_version:
            if per_version[version] != fingerprint:
                conflicted.setdefault(lane_id, set()).add(version)
        else:
            per_version[version] = fingerprint
        prev = latest.get(lane_id)
        if prev is None or version > int(prev["version"]):
            latest[lane_id] = {"version": version, "row": row}
    unresolved = set(invalid)
    for lane_id, versions in conflicted.items():
        if int(latest[lane_id]["version"]) in versions:
            degraded.append(f"lane_version_conflict:{lane_id}")
            unresolved.add(lane_id)
        else:
            degraded.append(f"lane_version_conflict_history:{lane_id}:v{max(versions)}")
    resolved = {
        lane_id: entry["row"]
        for lane_id, entry in latest.items()
        if lane_id not in unresolved
    }
    meta = {
        "lane_rows_total": len(rows),
        "duplicate_lane_ids": sorted(k for k, v in totals.items() if v > 1),
        "lane_conflicts": sorted(unresolved),
    }
    return resolved, meta


def load_lane_statuses(audit_dir: str | Path, degraded: list[str]) -> dict[str, str]:
    """共享入口: 读 lanes.jsonl 并归约 → {lane_id: status}（degraded 追加原因）."""
    rows, load_degraded = load_lane_rows(audit_dir)
    degraded.extend(load_degraded)
    if not rows:
        return {}
    resolved, _meta = reduce_lane_rows(rows, degraded)
    return {lid: str(row.get("status") or "") for lid, row in resolved.items()}


def terminal_goal_ids(statuses: dict[str, str]) -> frozenset[str]:
    """终态 Goal id 集合（complete/archived，单一常量来源）."""
    return frozenset(
        gid for gid, status in statuses.items()
        if str(status) in TERMINAL_GOAL_STATUSES
    )


def data_dir_for_audit(audit_dir: str | Path) -> Path:
    """<data_dir>/audit 的父目录即 data_dir（末段不是 audit 时视作 data_dir 本身）。

    单一实现：help_reconcile 与 tools_help 共用（review F9-9）。
    """
    audit = Path(audit_dir)
    return audit.parent if audit.name == "audit" else audit


def terminal_lane_ids(lanes: dict[str, dict]) -> frozenset[str]:
    """终态 Lane id 集合（lane.TERMINAL_STATUSES 单一来源）."""
    return frozenset(
        lid for lid, row in lanes.items()
        if str(row.get("status") or "") in TERMINAL_LANE_STATUSES
    )
