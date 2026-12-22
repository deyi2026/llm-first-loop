"""协助收件箱收口对账（closure-linked lifecycle reconciliation）.

问题: 协助请求原先只能由人工 help_resolve 结束。关联 Goal 已 complete/archived、
关联 Lane 已 merged/closed/abandoned，或无关联的陈旧请求长期无人应答时，pending
会永久滞留，导致任务中心「待协助 / 等答复」计数与 S1-08 阻塞判定停在旧账。

口径（全部是账本可证的机械事实，不做语义判断）:
- Goal status ∈ {"complete","archived"} → 关联请求 state="closed", reason_code="goal_<status>"；
- Lane status ∈ {"merged","closed","abandoned"} → state="closed", reason_code="lane_<status>"；
- 以上都不命中、且 ts 可解析并超过 TTL（默认 HELP_PENDING_TTL_S=7d）→ state="expired",
  reason_code="ttl_expired"；
- 其余不动；ts 缺失/非法不按年龄收口（无法证明超时）。

写侧只经 HelpInbox.auto_settle（先 done 独占落盘再删 pending，原字段保留）；
pending 残留 + 合法 done 终态回执（崩溃窗口）由 apply 模式幂等补删并计入 cleaned；
损坏文件不删、不改，计入 corrupted 如实上报；done 回执校验不过如实记 degraded
（help_terminal_unconfirmed，fail-closed 仍按 pending 计）；账本不可读时跳过对应规则并记 degraded。
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from llm_loop.introspection.help_inbox import (
    HELP_PENDING_TTL_S,
    HelpInbox,
    HelpInboxError,
)
from llm_loop.timekeeping import system_local_now

logger = logging.getLogger(__name__)

HELP_RECONCILE_ACTOR = "system:help-reconcile"
TERMINAL_GOAL_STATUSES = ("complete", "archived")
TERMINAL_LANE_STATUSES = ("merged", "closed", "abandoned")
_MAX_ACTIONS = 100
_LANE_FINGERPRINT_FIELDS = (
    "goal_id", "branch", "worktree", "status", "base_main_sha", "head_sha",
    "verify_ref", "paths", "contract_changes", "lane_role", "priority",
    "owner_session_id",
)


def data_dir_for_audit(audit_dir: str | Path) -> Path:
    """与 tools_help 同口径: <data_dir>/audit 的父目录即 data_dir。"""
    audit = Path(audit_dir)
    return audit.parent if audit.name == "audit" else audit


def _pending_dir(data_dir: Path) -> Path:
    return data_dir / "interop" / "session" / "pending"


def _load_goal_statuses(audit: Path, degraded: list[str]) -> dict[str, str]:
    """读 goals.jsonl（last-write-wins）→ {goal_id: status}；不可读如实降级。"""
    path = audit / "goals.jsonl"
    if not path.is_file():
        degraded.append("goal_ledger_missing")
        return {}
    statuses: dict[str, str] = {}
    parsed = 0
    try:
        with path.open("r", encoding="utf-8") as fh:
            for line in fh:
                raw = line.strip()
                if not raw:
                    continue
                try:
                    row = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if not isinstance(row, dict):
                    continue
                gid = str(row.get("id") or "").strip()
                if not gid:
                    continue
                statuses[gid] = str(row.get("status") or "")
                parsed += 1
    except (OSError, UnicodeDecodeError):
        degraded.append("goal_ledger_unreadable")
        return {}
    if parsed == 0 and path.stat().st_size > 0:
        degraded.append("goal_ledger_unreadable")
    return statuses


def _lane_fingerprint(row: dict) -> str:
    return json.dumps(
        {key: row.get(key) for key in _LANE_FINGERPRINT_FIELDS},
        sort_keys=True, ensure_ascii=False, default=str,
    )


def _load_lane_statuses(audit: Path, degraded: list[str]) -> dict[str, str]:
    """读 lanes.jsonl 按最高 version 收敛 → {lane_id: status}；分叉 lane 不给结论。"""
    path = audit / "lanes.jsonl"
    if not path.is_file():
        degraded.append("lane_ledger_missing")
        return {}
    latest: dict[str, tuple[int, str, str]] = {}
    conflicts: set[str] = set()
    parsed = 0
    try:
        with path.open("r", encoding="utf-8") as fh:
            for line in fh:
                raw = line.strip()
                if not raw:
                    continue
                try:
                    row = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if not isinstance(row, dict):
                    continue
                lid = str(row.get("lane_id") or "").strip()
                version = row.get("version")
                if (not lid or not isinstance(version, int) or isinstance(version, bool)
                        or version < 1):
                    continue
                parsed += 1
                fingerprint = _lane_fingerprint(row)
                status = str(row.get("status") or "")
                prev = latest.get(lid)
                if prev is None or version > prev[0]:
                    latest[lid] = (version, fingerprint, status)
                    conflicts.discard(lid)
                elif version == prev[0] and fingerprint != prev[1]:
                    conflicts.add(lid)
    except (OSError, UnicodeDecodeError):
        degraded.append("lane_ledger_unreadable")
        return {}
    if parsed == 0 and path.stat().st_size > 0:
        degraded.append("lane_ledger_unreadable")
    return {lid: status for lid, (_version, _fp, status) in latest.items()
            if lid not in conflicts}


def _parse_timestamp(value: Any) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    return dt if dt.tzinfo is not None else dt.astimezone()


def _normalize_now(now: datetime | str | None) -> datetime:
    if now is None:
        return system_local_now()
    if isinstance(now, datetime):
        return now if now.tzinfo is not None else now.astimezone()
    return _parse_timestamp(now) or system_local_now()


def _classify(
    msg: dict,
    goal_statuses: dict[str, str],
    lane_statuses: dict[str, str],
    now: datetime,
    max_age_s: float | None,
) -> tuple[str, str, str] | None:
    """返回 (state, reason_code, response) 或 None（不动）。"""
    gid = str(msg.get("goal_id") or "").strip()
    if gid:
        goal_status = goal_statuses.get(gid)
        if goal_status in TERMINAL_GOAL_STATUSES:
            return ("closed", f"goal_{goal_status}",
                    f"关联 Goal {gid} 状态={goal_status}，协助请求由收口对账自动关闭")
    lid = str(msg.get("lane_id") or "").strip()
    if lid:
        lane_status = lane_statuses.get(lid)
        if lane_status in TERMINAL_LANE_STATUSES:
            return ("closed", f"lane_{lane_status}",
                    f"关联 Lane {lid} 状态={lane_status}，协助请求由收口对账自动关闭")
    if max_age_s is not None and max_age_s > 0:
        ts = _parse_timestamp(msg.get("ts"))
        if ts is not None:
            age_s = (now - ts).total_seconds()
            if age_s > max_age_s:
                return ("expired", "ttl_expired",
                        f"pending 已 {age_s / 86400.0:.1f} 天未应答"
                        f"（TTL {max_age_s / 86400.0:g} 天），自动过期")
    return None


def reconcile_help_inbox(
    audit_dir: str | Path,
    *,
    now: datetime | str | None = None,
    max_age_s: float | None = HELP_PENDING_TTL_S,
    dry_run: bool = False,
    goal_statuses: dict[str, str] | None = None,
    lane_statuses: dict[str, str] | None = None,
) -> dict[str, Any]:
    """全量收口对账: 终态 Goal/Lane 关联请求 → closed；超 TTL → expired。

    dry_run=True 只产出将发生的动作，不写文件。账本状态可用调用方注入
    （测试/批处理）；缺省从 audit 账本读取。pending 目录不存在时零副作用返回。
    """
    audit = Path(audit_dir)
    data_dir = data_dir_for_audit(audit)
    pending_dir = _pending_dir(data_dir)
    base: dict[str, Any] = {
        "mode": "dry_run" if dry_run else "apply", "dry_run": bool(dry_run),
        "scanned": 0, "matched": 0, "settled": 0, "closed": 0, "expired": 0,
        "skipped": 0, "cleaned": 0, "corrupted": 0, "by_reason": {}, "actions": [],
        "actions_truncated": False, "degraded": [],
    }
    if not pending_dir.is_dir():
        return base
    degraded: list[str] = []
    if goal_statuses is None:
        goal_statuses = _load_goal_statuses(audit, degraded)
    if lane_statuses is None:
        lane_statuses = _load_lane_statuses(audit, degraded)
    try:
        inbox = HelpInbox(data_dir, create=not dry_run)
        scan = inbox.scan_pending()
    except OSError as exc:
        return {**base, "degraded": [*degraded, f"help_inbox_unreadable:{type(exc).__name__}"]}
    messages = sorted(
        scan.pending, key=lambda m: (str(m.get("ts") or ""), str(m.get("id") or ""))
    )
    residues = scan.settled_residue
    corrupted = scan.corrupted
    if scan.unconfirmed_ids:
        degraded.append("help_terminal_unconfirmed")

    now_dt = _normalize_now(now)
    actions: list[dict] = []
    counts = {"closed": 0, "expired": 0}
    by_reason: dict[str, int] = {}
    skipped = 0
    matched = 0
    cleaned = 0
    # F1: pending 残留 + 合法 done 终态回执 → 幂等补删（读路径不删；apply 对账自愈）。
    for msg in residues:
        if dry_run:
            cleaned += 1
            continue
        if inbox.cleanup_settled_residue(str(msg.get("id") or "")):
            cleaned += 1
    for msg in messages:
        verdict = _classify(msg, goal_statuses, lane_statuses, now_dt, max_age_s)
        if verdict is None:
            continue
        matched += 1
        state, reason_code, response = verdict
        if len(actions) < _MAX_ACTIONS:
            actions.append({
                "id": str(msg.get("id") or ""), "need": str(msg.get("need") or ""),
                "state": state, "reason_code": reason_code,
                "goal_id": str(msg.get("goal_id") or ""),
                "lane_id": str(msg.get("lane_id") or ""),
            })
        if dry_run:
            counts[state] += 1
            by_reason[reason_code] = by_reason.get(reason_code, 0) + 1
            continue
        try:
            settled = inbox.auto_settle(
                msg, state=state, reason_code=reason_code, response=response,
                by_session=HELP_RECONCILE_ACTOR, now=now_dt.isoformat(),
            )
        except (OSError, HelpInboxError):
            logger.warning("help reconcile settle failed id=%s", msg.get("id"), exc_info=True)
            skipped += 1
            continue
        if settled is None:
            # 并发/已终态：合法 done 回执存在时补删残留 pending；仍有残留（如 done 损坏）计 skipped。
            if inbox.cleanup_settled_residue(str(msg.get("id") or "")):
                cleaned += 1
            else:
                skipped += 1
            continue
        counts[state] += 1
        by_reason[reason_code] = by_reason.get(reason_code, 0) + 1

    return {
        **base,
        "scanned": len(messages) + len(residues), "matched": matched,
        "settled": counts["closed"] + counts["expired"],
        "closed": counts["closed"], "expired": counts["expired"],
        "skipped": skipped, "cleaned": cleaned, "corrupted": corrupted,
        "by_reason": by_reason,
        "actions": actions, "actions_truncated": matched > len(actions),
        "degraded": degraded,
    }


def _settle_matching(
    audit_dir: str | Path,
    predicate: Callable[[dict], bool],
    *,
    state: str,
    reason_code: str,
    response: str,
) -> dict[str, int]:
    """对匹配 predicate 的 pending 消息执行 auto_settle（钩子/定向收口共用）。"""
    result = {"scanned": 0, "settled": 0, "skipped": 0, "cleaned": 0, "errors": 0}
    audit = Path(audit_dir)
    data_dir = data_dir_for_audit(audit)
    if not _pending_dir(data_dir).is_dir():
        return result
    try:
        inbox = HelpInbox(data_dir)
        messages = inbox.list_pending()
    except OSError:
        result["errors"] += 1
        return result
    result["scanned"] = len(messages)
    for msg in messages:
        if not predicate(msg):
            continue
        try:
            settled = inbox.auto_settle(
                msg, state=state, reason_code=reason_code, response=response,
                by_session=HELP_RECONCILE_ACTOR,
            )
        except (OSError, HelpInboxError):
            logger.warning("help reconcile targeted settle failed id=%s", msg.get("id"), exc_info=True)
            result["errors"] += 1
            continue
        if settled is None:
            # 并发/已终态：合法 done 回执存在时补删残留 pending，否则如实计 skipped。
            if inbox.cleanup_settled_residue(str(msg.get("id") or "")):
                result["cleaned"] += 1
            else:
                result["skipped"] += 1
        else:
            result["settled"] += 1
    return result


def reconcile_help_for_goal(audit_dir: str | Path, goal_id: str, goal_status: str) -> dict[str, int]:
    """Goal 收口钩子: 只关闭 goal_id 相同的 pending 请求；非终态不改。"""
    gid = str(goal_id or "").strip()
    status = str(goal_status or "").strip()
    if not gid or status not in TERMINAL_GOAL_STATUSES:
        return {"scanned": 0, "settled": 0, "skipped": 0, "cleaned": 0, "errors": 0}
    return _settle_matching(
        audit_dir,
        lambda m: str(m.get("goal_id") or "").strip() == gid,
        state="closed", reason_code=f"goal_{status}",
        response=f"关联 Goal {gid} 状态={status}，协助请求由收口对账自动关闭",
    )


def reconcile_help_for_lane(audit_dir: str | Path, lane_id: str, lane_status: str) -> dict[str, int]:
    """Lane 收口钩子: 只关闭 lane_id 相同的 pending 请求；非终态不改。"""
    lid = str(lane_id or "").strip()
    status = str(lane_status or "").strip()
    if not lid or status not in TERMINAL_LANE_STATUSES:
        return {"scanned": 0, "settled": 0, "skipped": 0, "cleaned": 0, "errors": 0}
    return _settle_matching(
        audit_dir,
        lambda m: str(m.get("lane_id") or "").strip() == lid,
        state="closed", reason_code=f"lane_{status}",
        response=f"关联 Lane {lid} 状态={status}，协助请求由收口对账自动关闭",
    )
