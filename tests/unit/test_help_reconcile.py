"""协助收件箱收口对账测试：auto_settle / 终态联动 / TTL / Board 过滤 / S1-08.

核心不变量：Goal complete|archived 或 Lane merged|closed|abandoned 之后，
关联 pending 协助请求立即移入 done（state=closed）；无关联超 TTL → expired；
Board/任务中心计数只看未收口且未过期的 pending；S1-08 阻塞随收口解除。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from llm_loop.core.message import ToolResultStatus
from llm_loop.introspection.goal import GoalStore
from llm_loop.introspection.help_inbox import HelpInbox, HelpInboxError
from llm_loop.introspection.help_reconcile import (
    reconcile_help_for_goal,
    reconcile_help_for_lane,
    reconcile_help_inbox,
)
from llm_loop.introspection.lane import LaneStore
from llm_loop.introspection.lane_board import build_board
from llm_loop.introspection.tools_merge_queue import run_lane_gate_check

NOW = datetime(2026, 12, 22, 16, 0, tzinfo=timezone(timedelta(hours=8)))


def _write_goal(audit: Path, gid: str, status: str) -> None:
    audit.mkdir(parents=True, exist_ok=True)
    row = {"id": gid, "status": status, "version": 1, "objective": "x", "session_id": "s"}
    with (audit / "goals.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def _append_lane(audit: Path, lane_id: str, version: int, status: str) -> None:
    audit.mkdir(parents=True, exist_ok=True)
    row = {
        "lane_id": lane_id, "version": version, "status": status, "goal_id": "",
        "branch": "b", "worktree": "w", "owner_session_id": "s",
        "base_main_sha": "a" * 40, "head_sha": "b" * 40, "paths": [],
    }
    with (audit / "lanes.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def _set_ts(inbox: HelpInbox, msg_id: str, ts: str) -> None:
    path = inbox.pending_path(msg_id)
    row = json.loads(path.read_text(encoding="utf-8"))
    row["ts"] = ts
    path.write_text(json.dumps(row, ensure_ascii=False), encoding="utf-8")


def test_reconcile_closes_terminal_refs_and_expires_ttl(tmp_path: Path) -> None:
    audit = tmp_path / "audit"
    inbox = HelpInbox(tmp_path)
    _write_goal(audit, "G-DONE", "complete")
    _write_goal(audit, "G-ARCH", "archived")
    _write_goal(audit, "G-BLOCKED", "blocked")
    _write_goal(audit, "G-ACTIVE", "active")
    _append_lane(audit, "L-MERGED", 1, "active")
    _append_lane(audit, "L-MERGED", 2, "merged")
    _append_lane(audit, "L-CLOSED", 1, "closed")
    _append_lane(audit, "L-ACTIVE", 1, "active")

    old = (NOW - timedelta(days=8)).isoformat()
    fresh = (NOW - timedelta(days=1)).isoformat()
    cases = {
        "goal_done": ({"goal_id": "G-DONE", "need": "block"}, old),
        "goal_arch": ({"goal_id": "G-ARCH"}, old),
        "goal_blocked": ({"goal_id": "G-BLOCKED"}, fresh),
        "lane_merged": ({"lane_id": "L-MERGED", "need": "block"}, old),
        "lane_closed": ({"lane_id": "L-CLOSED"}, old),
        "active_old": ({"goal_id": "G-ACTIVE"}, old),
        "unlinked_old": ({}, old),
        "unlinked_fresh": ({}, fresh),
    }
    ids = {}
    for name, (kw, ts) in cases.items():
        msg = inbox.post(topic=name, body="body", **kw)
        _set_ts(inbox, msg["id"], ts)
        ids[name] = msg["id"]
    broken = tmp_path / "interop" / "session" / "pending" / "broken.json"
    broken.write_text("{not-json", encoding="utf-8")

    result = reconcile_help_inbox(audit, now=NOW, max_age_s=7 * 86400)

    assert result["mode"] == "apply"
    assert result["scanned"] == len(cases)
    assert result["matched"] == 6
    assert result["closed"] == 4
    assert result["expired"] == 2
    assert result["settled"] == 6
    assert result["skipped"] == 0
    assert result["corrupted"] == 1
    assert result["by_reason"] == {
        "goal_complete": 1, "goal_archived": 1, "lane_merged": 1,
        "lane_closed": 1, "ttl_expired": 2,
    }
    assert result["degraded"] == []

    # 剩余：blocked 不是收口（可能正等协助）→ 保留；fresh 无关联 → 保留。
    remaining = {row["id"] for row in inbox.list_pending()}
    assert remaining == {ids["goal_blocked"], ids["unlinked_fresh"]}
    assert broken.exists()  # 损坏文件不删

    for name, state, reason in (
        ("goal_done", "closed", "goal_complete"),
        ("goal_arch", "closed", "goal_archived"),
        ("lane_merged", "closed", "lane_merged"),
        ("lane_closed", "closed", "lane_closed"),
        ("active_old", "expired", "ttl_expired"),
        ("unlinked_old", "expired", "ttl_expired"),
    ):
        mid = ids[name]
        assert not inbox.pending_path(mid).exists(), name
        done = json.loads(inbox.done_path(mid).read_text(encoding="utf-8"))
        assert done["state"] == state, name
        assert done["reason_code"] == reason, name
        assert done["auto_settled"] is True
        assert done["by_session"] == "system:help-reconcile"
        assert done["resolved_at"] == NOW.isoformat()
        assert done["topic"] == name and done["body"] == "body"  # 原字段保留
        assert done["id"] == mid

    # 幂等：再次对账不产生新动作。
    again = reconcile_help_inbox(audit, now=NOW, max_age_s=7 * 86400)
    assert again["settled"] == 0 and again["matched"] == 0
    assert again["corrupted"] == 1


def test_reconcile_dry_run_makes_no_writes(tmp_path: Path) -> None:
    audit = tmp_path / "audit"
    inbox = HelpInbox(tmp_path)
    _write_goal(audit, "G-DONE", "complete")
    msg = inbox.post(topic="t", body="b", goal_id="G-DONE")
    result = reconcile_help_inbox(audit, now=NOW, dry_run=True)
    assert result["mode"] == "dry_run"
    assert result["closed"] == 1 and result["settled"] == 1
    assert inbox.pending_path(msg["id"]).exists()
    assert not inbox.done_path(msg["id"]).exists()


def test_reconcile_missing_pending_dir_is_zero_side_effect(tmp_path: Path) -> None:
    audit = tmp_path / "audit"
    audit.mkdir()
    result = reconcile_help_inbox(audit, now=NOW)
    assert result["scanned"] == 0 and result["settled"] == 0
    assert result["pending_dir_exists"] is False  # F9-1: 缺目录与「无 pending」可区分
    assert not (tmp_path / "interop").exists()


def test_reconcile_actions_outcome_and_pending_dir_flag(tmp_path: Path) -> None:
    """F9-1/F9-2: pending_dir_exists 标志 + apply actions 只含成功项并带 outcome。"""
    audit = tmp_path / "audit"
    audit.mkdir(parents=True)
    inbox = HelpInbox(tmp_path)
    _write_goal(audit, "G-DONE", "complete")
    msg = inbox.post(topic="t", body="b", goal_id="G-DONE")

    dry = reconcile_help_inbox(audit, now=NOW, dry_run=True)
    assert dry["pending_dir_exists"] is True
    assert [a["outcome"] for a in dry["actions"]] == ["planned"]

    applied = reconcile_help_inbox(audit, now=NOW)
    assert [a["outcome"] for a in applied["actions"]] == ["settled"]
    assert applied["actions"][0]["id"] == msg["id"]


def test_reconcile_conflicting_lane_version_is_not_terminal(tmp_path: Path) -> None:
    audit = tmp_path / "audit"
    inbox = HelpInbox(tmp_path)
    _append_lane(audit, "L-CONFLICT", 1, "active")
    _append_lane(audit, "L-CONFLICT", 2, "merged")
    _append_lane(audit, "L-CONFLICT", 2, "active")  # 同版本分叉 → 不给结论
    msg = inbox.post(topic="t", body="b", lane_id="L-CONFLICT")
    result = reconcile_help_inbox(audit, now=NOW, max_age_s=None)
    assert result["settled"] == 0
    assert inbox.pending_path(msg["id"]).exists()


def test_targeted_goal_and_lane_reconcile(tmp_path: Path) -> None:
    audit = tmp_path / "audit"
    inbox = HelpInbox(tmp_path)
    g1 = inbox.post(topic="g1", body="b", goal_id="G1")
    g2 = inbox.post(topic="g2", body="b", goal_id="G2")
    l1 = inbox.post(topic="l1", body="b", lane_id="L1")

    assert reconcile_help_for_goal(audit, "G1", "complete")["settled"] == 1
    assert reconcile_help_for_goal(audit, "G2", "active")["settled"] == 0
    assert reconcile_help_for_lane(audit, "L1", "merged")["settled"] == 1

    assert not inbox.pending_path(g1["id"]).exists()
    assert inbox.pending_path(g2["id"]).exists()
    assert not inbox.pending_path(l1["id"]).exists()
    assert json.loads(inbox.done_path(g1["id"]).read_text())["reason_code"] == "goal_complete"
    assert json.loads(inbox.done_path(l1["id"]).read_text())["reason_code"] == "lane_merged"


def test_goal_store_update_and_archive_close_related_help(tmp_path: Path) -> None:
    audit = tmp_path / "audit"
    store = GoalStore(audit)
    inbox = HelpInbox(tmp_path)
    done_goal = store.create("done", session_id="s1")
    archived_goal = store.create("archive", session_id="s1")
    blocked_goal = store.create("blocked", session_id="s1")
    msg_done = inbox.post(topic="a", body="b", goal_id=done_goal.id, need="block")
    msg_arch = inbox.post(topic="b", body="b", goal_id=archived_goal.id)
    msg_block = inbox.post(topic="c", body="b", goal_id=blocked_goal.id)

    store.update(done_goal.id, "complete")
    store.update(archived_goal.id, "blocked", reason="waiting")
    store.update(archived_goal.id, "archived", reason="old")
    store.update(blocked_goal.id, "blocked", reason="waiting")

    done_entry = json.loads(inbox.done_path(msg_done["id"]).read_text())
    assert done_entry["state"] == "closed" and done_entry["reason_code"] == "goal_complete"
    arch_entry = json.loads(inbox.done_path(msg_arch["id"]).read_text())
    assert arch_entry["state"] == "closed" and arch_entry["reason_code"] == "goal_archived"
    assert inbox.pending_path(msg_block["id"]).exists()  # blocked 不收口


def test_lane_store_close_closes_related_help(tmp_path: Path) -> None:
    audit = tmp_path / "audit"
    store = LaneStore(audit)
    lane = store.create(
        branch="fix/x", worktree=str(tmp_path / "wt-x"),
        base_main_sha="a" * 40, goal_id="G-LANE", owner_session_id="s1",
    )
    inbox = HelpInbox(tmp_path)
    msg = inbox.post(topic="lane blocked", body="b", need="block", lane_id=lane.lane_id)
    store.close(lane.lane_id, expected_version=lane.version, status="closed", reason="done")

    assert not inbox.pending_path(msg["id"]).exists()
    entry = json.loads(inbox.done_path(msg["id"]).read_text())
    assert entry["state"] == "closed" and entry["reason_code"] == "lane_closed"


def test_auto_settle_idempotent_and_never_overwrites_resolved(tmp_path: Path) -> None:
    inbox = HelpInbox(tmp_path)
    msg = inbox.post(topic="t", body="b", need="block", goal_id="G")
    first = inbox.auto_settle(
        msg, state="closed", reason_code="goal_complete", response="auto",
        now=NOW.isoformat(),
    )
    assert first is not None and first["state"] == "closed" and first["auto_settled"] is True
    assert inbox.auto_settle(msg, state="expired", reason_code="x", response="y") is None
    assert json.loads(inbox.done_path(msg["id"]).read_text())["state"] == "closed"
    with pytest.raises(HelpInboxError):
        inbox.auto_settle(msg, state="resolved", reason_code="x", response="y")

    other = inbox.post(topic="t2", body="b")
    inbox.resolve(other["id"], "answered", by_session="s2")
    assert inbox.auto_settle(other, state="closed", reason_code="goal_complete", response="x") is None
    assert json.loads(inbox.done_path(other["id"]).read_text())["state"] == "resolved"


def test_board_channel_excludes_terminal_linked_help(tmp_path: Path) -> None:
    audit = tmp_path / "audit"
    _write_goal(audit, "G-DONE", "complete")
    _write_goal(audit, "G-ACTIVE", "active")
    _append_lane(audit, "L-MERGED", 1, "active")
    _append_lane(audit, "L-MERGED", 2, "merged")
    _append_lane(audit, "L-ACTIVE", 1, "active")
    pending = tmp_path / "interop" / "session" / "pending"
    pending.mkdir(parents=True)
    rows = {
        "g-done": {"id": "g-done", "state": "pending", "need": "block", "goal_id": "G-DONE"},
        "l-done": {"id": "l-done", "state": "pending", "need": "block", "lane_id": "L-MERGED"},
        "g-active": {"id": "g-active", "state": "pending", "need": "block", "goal_id": "G-ACTIVE"},
    }
    for name, row in rows.items():
        (pending / f"{name}.json").write_text(json.dumps(row), encoding="utf-8")

    channel = build_board(audit, main_head="a" * 40)["channel"]
    assert channel["pending_help"] == 1
    assert channel["blocking_help"] == 1
    assert channel["stale_help"] == 2
    assert [item["id"] for item in channel["help_items"]] == ["g-active"]
    assert channel["active_lanes"] == 1


def test_board_accepts_auto_terminal_done_receipts(tmp_path: Path) -> None:
    audit = tmp_path / "audit"
    audit.mkdir()
    pending = tmp_path / "interop" / "session" / "pending"
    done = tmp_path / "interop" / "session" / "done"
    pending.mkdir(parents=True)
    done.mkdir()
    for mid, state in (("closed", "closed"), ("expired", "expired")):
        (pending / f"{mid}.json").write_text(
            json.dumps({"id": mid, "state": "pending", "need": "block"}), encoding="utf-8"
        )
        (done / f"{mid}.json").write_text(
            json.dumps({"id": mid, "state": state}), encoding="utf-8"
        )
    board = build_board(audit, main_head="a" * 40)
    assert board["channel"]["pending_help"] == 0
    assert board["channel"]["blocking_help"] == 0
    assert "help_terminal_unconfirmed" not in board["degraded"]


class _Host:
    def __init__(self, data: Path, root: Path) -> None:
        self.audit_dir = str(data / "audit")
        self.ctx = None
        self.workspace_root = str(root)


def _s1_08(host: _Host) -> dict:
    result = run_lane_gate_check(None, host, {"evidence": {"lane": {}, "main": {}}})
    assert result.status is ToolResultStatus.SUCCESS
    payload = json.loads(result.content.split("\n", 1)[1])
    return {c["check_id"]: c for c in payload["gate"]["checks"]}["s1_08"]


def test_goal_complete_clears_s1_08_blocking(tmp_path: Path) -> None:
    data = tmp_path / "data"
    audit = data / "audit"
    store = GoalStore(audit)
    goal = store.create("obj", session_id="s1")
    HelpInbox(data).post(topic="blocked", body="b", need="block", goal_id=goal.id)
    host = _Host(data, tmp_path)
    assert _s1_08(host)["verdict"] == "fail"

    store.update(goal.id, "complete")
    assert _s1_08(host)["verdict"] == "pass"


def test_queue_recovery_periodic_reconcile_is_throttled(tmp_path: Path) -> None:
    from llm_loop.web.queue_recovery import QueueServerFallback

    data = tmp_path / "data"
    audit = data / "audit"
    _write_goal(audit, "G-DONE", "complete")
    inbox = HelpInbox(data)
    first = inbox.post(topic="a", body="b", goal_id="G-DONE")
    fb = QueueServerFallback(None, None)  # 仅验证对账方法，不启动巡检线程

    fb._reconcile_help_inbox_once(str(data))
    assert not inbox.pending_path(first["id"]).exists()

    second = inbox.post(topic="b", body="b", goal_id="G-DONE")
    fb._reconcile_help_inbox_once(str(data))  # 60s 节流窗口内不重复扫描
    assert inbox.pending_path(second["id"]).exists()
    fb._help_reconcile_at = 0.0
    fb._reconcile_help_inbox_once(str(data))
    assert not inbox.pending_path(second["id"]).exists()


def test_commit_goal_completion_closes_related_help(tmp_path: Path) -> None:
    from types import SimpleNamespace

    from llm_loop.introspection.goal_gates import CompletionProof, commit_goal_completion
    from llm_loop.introspection.task_store import TaskStore

    audit = tmp_path / "audit"
    store = GoalStore(audit)
    inbox = HelpInbox(tmp_path)
    goal = store.create("done via gate", session_id="s1")
    msg = inbox.post(topic="blocked", body="b", need="block", goal_id=goal.id)
    snap = TaskStore(audit).snapshot(goal.id, strict=True)
    current = store.get(goal.id)
    assert current is not None
    proof = CompletionProof(
        goal_id=goal.id,
        goal_generation=GoalStore.generation_of(current),
        goal_version=GoalStore.version_of(current),
        task_exists=snap.exists,
        task_stamp=snap.stamp,
        task_sha256=snap.sha256,
    )
    result = commit_goal_completion(
        SimpleNamespace(audit_dir=str(audit)), goal.id, proof=proof, reason="done"
    )
    assert result.outcome == "completed"
    assert not inbox.pending_path(msg["id"]).exists()
    done = json.loads(inbox.done_path(msg["id"]).read_text())
    assert done["state"] == "closed" and done["reason_code"] == "goal_complete"


def test_reconcile_dry_run_does_not_create_done_dir(tmp_path: Path) -> None:
    audit = tmp_path / "audit"
    audit.mkdir()
    (audit / "goals.jsonl").write_text(
        json.dumps({"id": "G-DONE", "status": "complete"}) + "\n", encoding="utf-8"
    )
    pending = tmp_path / "interop" / "session" / "pending"
    pending.mkdir(parents=True)
    (pending / "m1.json").write_text(
        json.dumps(
            {"id": "m1", "state": "pending", "need": "info",
             "goal_id": "G-DONE", "ts": NOW.isoformat()}
        ),
        encoding="utf-8",
    )
    result = reconcile_help_inbox(audit, now=NOW, dry_run=True)
    assert result["closed"] == 1
    assert not (tmp_path / "interop" / "session" / "done").exists()


def test_lane_store_idempotent_close_retries_help_reconcile(tmp_path: Path) -> None:
    audit = tmp_path / "audit"
    store = LaneStore(audit)
    lane = store.create(
        branch="fix/y", worktree=str(tmp_path / "wt-y"),
        base_main_sha="a" * 40, goal_id="G-LANE", owner_session_id="s1",
    )
    inbox = HelpInbox(tmp_path)
    closed = store.close(
        lane.lane_id, expected_version=lane.version, status="closed", reason="done"
    )
    late = inbox.post(topic="late", body="b", need="block", lane_id=lane.lane_id)
    again = store.close(
        lane.lane_id, expected_version=closed["version"], status="closed", reason="done"
    )
    assert again["version"] == closed["version"]
    assert not inbox.pending_path(late["id"]).exists()
    done = json.loads(inbox.done_path(late["id"]).read_text())
    assert done["state"] == "closed" and done["reason_code"] == "lane_closed"


# ---------------- F1: done+pending 崩溃残留态（读跳过 / 不阻塞 / 不唤醒 / 对账清理） ----------------

def test_crashed_residue_done_plus_pending_reconciled(tmp_path: Path) -> None:
    """F1 实测场景：done 已落盘、pending 残留 → 读路径跳过、S1-08 pass、patrol 不唤醒、apply 清理。"""
    from llm_loop.introspection.session_wake import patrol_pending_help_wakes

    data = tmp_path / "data"
    audit = data / "audit"
    audit.mkdir(parents=True)
    inbox = HelpInbox(data)
    msg = inbox.post(topic="crash", body="b", need="block", to_session="sidweb")
    row = dict(msg)
    row["state"] = "closed"
    row["auto_settled"] = True
    inbox.done_path(msg["id"]).write_text(json.dumps(row, ensure_ascii=False), encoding="utf-8")
    assert inbox.pending_path(msg["id"]).exists()

    assert inbox.list_pending() == []
    assert inbox.counts() == {"pending": 0, "blocking": 0}
    assert inbox.pending_path(msg["id"]).exists()  # 读路径零写副作用

    host = _Host(data, tmp_path)
    assert _s1_08(host)["verdict"] == "pass"

    patrol = patrol_pending_help_wakes(str(data))
    assert patrol["attempted"] == 0 and patrol["scanned"] == 0

    result = reconcile_help_inbox(audit, now=NOW)
    assert result["cleaned"] == 1
    assert result["settled"] == 0 and result["matched"] == 0
    assert not inbox.pending_path(msg["id"]).exists()
    assert json.loads(inbox.done_path(msg["id"]).read_text())["state"] == "closed"


def test_corrupt_done_receipt_reports_degraded_and_keeps_pending(tmp_path: Path) -> None:
    """F1 fail-closed：损坏 done 不算权威 → 仍计 pending、degraded 如实报告、不误删。"""
    audit = tmp_path / "audit"
    audit.mkdir(parents=True)
    inbox = HelpInbox(tmp_path)
    msg = inbox.post(topic="t", body="b", need="block")
    inbox.done_path(msg["id"]).write_text("{broken", encoding="utf-8")

    assert inbox.counts() == {"pending": 1, "blocking": 1}
    assert inbox.receipt_unconfirmed_count() == 1

    result = reconcile_help_inbox(audit, now=NOW, max_age_s=None)
    assert "help_terminal_unconfirmed" in result["degraded"]
    assert result["cleaned"] == 0
    assert inbox.pending_path(msg["id"]).exists()  # 不被误删


def test_reconcile_dry_run_reports_residue_without_deleting(tmp_path: Path) -> None:
    audit = tmp_path / "audit"
    audit.mkdir(parents=True)
    inbox = HelpInbox(tmp_path)
    msg = inbox.post(topic="t", body="b")
    row = dict(msg)
    row["state"] = "closed"
    inbox.done_path(msg["id"]).write_text(json.dumps(row), encoding="utf-8")

    result = reconcile_help_inbox(audit, now=NOW, dry_run=True)
    assert result["cleaned"] == 1
    assert result["scanned"] == 1
    assert inbox.pending_path(msg["id"]).exists()  # dry-run 零写


# ---------------- F4: finalize_dispatch_plan 收口钩子 ----------------

def test_finalize_dispatch_plan_closes_related_help(tmp_path: Path) -> None:
    """F4: 聚合计划 Goal 经 finalize_dispatch_plan 收口后，关联 pending 立即 closed。"""
    from llm_loop.introspection.task_store import TaskStore

    audit = tmp_path / "audit"
    audit.mkdir(parents=True)
    scope = {"workspace": "ws1"}
    gid = "GOAL-PLAN-1"
    row = {
        "id": gid, "objective": "plan", "session_id": "", "status": "active",
        "version": 1, "created_at": "2026-12-22T10:00:00+08:00",
        "updated_at": "2026-12-22T10:00:00+08:00",
        "generation": "gen-plan-1",
        "dispatch_binding": {
            "kind": "plan", "scope": scope, "acceptance_mode": "confirmed_graph",
        },
    }
    (audit / "goals.jsonl").write_text(json.dumps(row) + "\n", encoding="utf-8")

    inbox = HelpInbox(tmp_path)
    msg = inbox.post(topic="waiting", body="b", need="block", goal_id=gid)

    store = GoalStore(audit)
    closed = store.finalize_dispatch_plan(
        gid,
        scope=scope,
        generation="gen-plan-1",
        verified=({"children": []}, []),
        task_store=TaskStore(audit),
    )
    assert closed is not None and closed["status"] == "complete"
    assert not inbox.pending_path(msg["id"]).exists()
    done = json.loads(inbox.done_path(msg["id"]).read_text(encoding="utf-8"))
    assert done["state"] == "closed" and done["reason_code"] == "goal_complete"


# ---------------- F6: TTL 过期可见性（含 need=block 超时解除阻塞） ----------------

def test_board_reports_recent_expired_help_counts(tmp_path: Path) -> None:
    from llm_loop.timekeeping import system_local_now

    audit = tmp_path / "audit"
    audit.mkdir(parents=True)
    inbox_session = tmp_path / "interop" / "session"
    pending = inbox_session / "pending"
    done = inbox_session / "done"
    pending.mkdir(parents=True)
    done.mkdir(parents=True)
    now = system_local_now()
    recent = now.isoformat()
    old = (now - timedelta(days=8)).isoformat()
    rows = {
        "exp-block": {"id": "exp-block", "state": "expired", "need": "block",
                      "resolved_at": recent},
        "exp-info": {"id": "exp-info", "state": "expired", "need": "info",
                     "resolved_at": recent},
        "exp-old": {"id": "exp-old", "state": "expired", "need": "block",
                    "resolved_at": old},
        "resolved": {"id": "resolved", "state": "resolved", "need": "block",
                     "resolved_at": recent},
    }
    for mid, row in rows.items():
        (done / f"{mid}.json").write_text(json.dumps(row), encoding="utf-8")

    channel = build_board(audit, main_head="a" * 40)["channel"]
    assert channel["expired_help"] == 2
    assert channel["expired_block_help"] == 1


# ---------------- F7: 共享账本投影 parity（Board 与 reconcile 同结论） ----------------

def test_shared_audit_projection_parity_between_board_and_reconcile(tmp_path: Path) -> None:
    """F7: 同一账本（含非法 version 行）→ Board 与 reconcile 对终态 lane 的结论一致。"""
    from llm_loop.introspection.audit_projection import load_lane_statuses

    audit = tmp_path / "audit"
    audit.mkdir(parents=True)
    inbox = HelpInbox(tmp_path)
    _append_lane(audit, "L-OK", 1, "active")
    _append_lane(audit, "L-OK", 2, "merged")
    _append_lane(audit, "L-BAD", 1, "merged")
    with (audit / "lanes.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(
            {"lane_id": "L-BAD", "version": "x", "status": "merged"}
        ) + "\n")

    msg_ok = inbox.post(topic="ok", body="b", lane_id="L-OK")
    msg_bad = inbox.post(topic="bad", body="b", lane_id="L-BAD")

    channel = build_board(audit, main_head="a" * 40)["channel"]
    assert channel["stale_help"] == 1
    assert [it["id"] for it in channel["help_items"]] == [msg_bad["id"]]

    result = reconcile_help_inbox(audit, now=NOW, max_age_s=None)
    assert result["settled"] == 1
    assert not inbox.pending_path(msg_ok["id"]).exists()
    assert inbox.pending_path(msg_bad["id"]).exists()

    degraded: list[str] = []
    statuses = load_lane_statuses(audit, degraded)
    assert statuses.get("L-OK") == "merged"
    assert "L-BAD" not in statuses  # 非法 version 行 → fail-closed 不给结论
    assert "lane_version_invalid:L-BAD" in degraded


def test_bad_ledger_rows_are_reported_in_degraded(tmp_path: Path) -> None:
    """F9-4: 坏 JSON 行不再静默跳过——如实计数进 degraded。"""
    audit = tmp_path / "audit"
    audit.mkdir(parents=True)
    inbox = HelpInbox(tmp_path)
    (audit / "goals.jsonl").write_text(
        json.dumps({"id": "G-BAD", "status": "complete"}) + "\nnot-json\n",
        encoding="utf-8",
    )
    _append_lane(audit, "L-1", 1, "merged")
    with (audit / "lanes.jsonl").open("a", encoding="utf-8") as fh:
        fh.write("{broken\n")
    msg = inbox.post(topic="t", body="b", goal_id="G-BAD")

    result = reconcile_help_inbox(audit, now=NOW, max_age_s=None)
    assert "goal_ledger_bad_rows:1" in result["degraded"]
    assert "lane_ledger_bad_rows:1" in result["degraded"]
    assert result["settled"] == 1  # 合法行仍生效
    assert not inbox.pending_path(msg["id"]).exists()
