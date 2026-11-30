"""Board 聚合：部署条带必须给、重叠可见、**零写副作用**（A6）."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from llm_loop.introspection.lane import LaneStore
from llm_loop.introspection.lane_board import build_board


def _snapshot(root: Path) -> dict[str, str]:
    """目录快照：相对路径 -> sha256；用于证明 Board 零写。"""
    out: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            out[str(path.relative_to(root))] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


@pytest.fixture()
def seeded(tmp_path: Path) -> Path:
    # audit 目录独立一层：restart-receipt 必须落在它的父目录（data/ 语义）。
    audit = tmp_path / "audit"
    store = LaneStore(audit)
    store.create(
        branch="fix/a",
        worktree="/tmp/wt-a",
        base_main_sha="a" * 40,
        goal_id="goal-1",
        paths=["src/llm_loop/web"],
    )
    store.create(
        branch="fix/b",
        worktree="/tmp/wt-b",
        base_main_sha="a" * 40,
        goal_id="goal-2",
        paths=["src/llm_loop/web/routes.py"],
        lane_role="main",
    )
    # 权威 live 源与历史部署行分开落盘：restart-receipt 位于 audit 的父目录。
    # 历史 deployments 行只能"可看"，不足以证明"实际在跑"（P1-A）。
    dep = audit / "deployments"
    dep.mkdir(parents=True)
    rows = [
        {"ts": "2026-09-16T06:00:00+00:00", "phase": "pre_deploy", "target_sha": "old" * 10},
        {"ts": "2026-11-05T01:00:00+00:00", "phase": "pre_deploy", "target_sha": "b" * 40},
    ]
    (dep / "batch.jsonl").write_text(
        "\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8"
    )
    # 权威回执：service_control 重启后写入，"现在实际在跑的就是 b*40"。
    (tmp_path / "restart-receipt.json").write_text(
        json.dumps(
            {
                "ts": "2026-11-05T01:00:00+00:00",
                "action": "web",
                "git_head_full": "b" * 40,
                "authoritative": True,
            }
        ),
        encoding="utf-8",
    )
    return audit


def test_board_is_zero_write(seeded: Path) -> None:
    # 目录快照覆盖 audit（账本）与父目录（restart-receipt）——两处都不许被写。
    before = _snapshot(seeded.parent)
    build_board(seeded, main_head="b" * 40)
    after = _snapshot(seeded.parent)
    assert before == after, "Board 必须零写副作用（A6）"


def test_board_reports_deployment_strip(seeded: Path) -> None:
    board = build_board(seeded, main_head="b" * 40)
    assert board["deployment"]["deployed_sha"] == "b" * 40
    assert board["deployment"]["in_sync"] is True
    assert board["main_head"] == "b" * 40


def test_board_detects_path_overlap(seeded: Path) -> None:
    board = build_board(seeded, main_head="b" * 40)
    overlaps = board["summary"]["overlaps"]
    assert len(overlaps) == 1
    assert set(overlaps[0]["shared_paths"]) == {"src/llm_loop/web", "src/llm_loop/web/routes.py"}


def test_board_survives_without_any_data(tmp_path: Path) -> None:
    board = build_board(tmp_path)
    assert board["lanes"] == []
    assert "deployments_missing" in board["degraded"]
    assert "main_head_unknown" in board["degraded"]


def test_board_never_creates_audit_dir(tmp_path: Path) -> None:
    missing = tmp_path / "no-such-audit"
    board = build_board(missing)
    assert not missing.exists(), "A6：目录不存在时不得创建"
    assert "audit_missing" in board["degraded"]


def _seed_deployments(audit: Path) -> None:
    dep = audit / "deployments"
    dep.mkdir(parents=True, exist_ok=True)
    (dep / "hist.jsonl").write_text(
        json.dumps({"ts": "2026-09-16T06:00:00+00:00", "target_sha": "o" * 40}) + "\n",
        encoding="utf-8",
    )


def _write_receipt(root: Path, **over) -> None:
    row = {
        "ts": "2026-11-05T12:44:02+08:00",
        "action": "web",
        "git_head_full": "c" * 40,
        "authoritative": True,
        "authority": "service_control",
    }
    row.update(over)
    (root / "restart-receipt.json").write_text(json.dumps(row), encoding="utf-8")


def test_board_prefers_authoritative_restart_receipt(tmp_path: Path) -> None:
    """部署事实以 restart-receipt 为准：历史 deployments 停旧 sha 时不得冒充。"""
    audit = tmp_path / "audit"
    audit.mkdir()
    _seed_deployments(audit)
    _write_receipt(tmp_path)
    board = build_board(audit, main_head="c" * 40)
    assert board["deployment"]["deployed_sha"] == "c" * 40
    assert board["deployment"]["source"] == "restart-receipt"
    assert board["deployment"]["in_sync"] is True
    assert board["deployment"]["sync_state"] == "exact"


def test_board_ignores_non_authoritative_receipt(tmp_path: Path) -> None:
    """非 authoritative 回执（手工脚本留下的）不能冒充部署事实。"""
    audit = tmp_path / "audit"
    audit.mkdir()
    _seed_deployments(audit)
    _write_receipt(tmp_path, authoritative=False)
    board = build_board(audit, main_head="o" * 40)
    assert board["deployment"]["source"] == "audit/deployments"
    assert "restart_receipt_not_authoritative" in board["degraded"]


def test_board_receipt_without_full_sha_falls_back(tmp_path: Path) -> None:
    """只有短 sha 或空 sha 的回执不足以判定部署事实。"""
    audit = tmp_path / "audit"
    audit.mkdir()
    _seed_deployments(audit)
    _write_receipt(tmp_path, git_head_full="")
    board = build_board(audit, main_head="o" * 40)
    assert board["deployment"]["source"] == "audit/deployments"
    assert "restart_receipt_no_sha" in board["degraded"]


def test_channel_tolerates_non_utf8_corruption(tmp_path: Path) -> None:
    """P1 回归：半个 UTF-8 字符的协助消息不得拖垮整个 board。

    UnicodeDecodeError 不是 JSONDecodeError/OSError 的子类，漏捕会让
    一条坏文件把 lanes + channel 一起打掉（跨会话通道里这是现实输入）。
    """
    audit = tmp_path / "audit"
    audit.mkdir()
    pending = tmp_path / "interop" / "session" / "pending"
    pending.mkdir(parents=True)
    (pending / "bad.json").write_bytes(b"\xff\xfe\x00bad")
    (pending / "ok.json").write_text(
        json.dumps({"id": "ok", "need": "block", "state": "pending"}), "utf-8"
    )
    board = build_board(audit, main_head="abc")
    assert board["channel"]["pending_help"] == 1
    assert board["channel"]["blocking_help"] == 1
    assert board["channel"]["help_available"] is True


def test_channel_splits_needs_decision_into_three_counts(tmp_path: Path) -> None:
    # 三类「需决策」性质不同，必须分开计数：
    # 合并中＝卡在队列等 slot（该看队列）；基线落后＝自己该 rebase（该自己动）；
    # 等答复＝别人被挡（该回复）。只给合计会让读者误判先处理哪个。
    from llm_loop.introspection.lane import LaneStore

    audit = tmp_path / "audit"
    audit.mkdir()
    pending = tmp_path / "interop" / "session" / "pending"
    pending.mkdir(parents=True)
    (pending / "h1.json").write_text(
        json.dumps({"id": "h1", "need": "block", "state": "pending"}), "utf-8"
    )

    # 显式 main_head 与 lane 基线都必须是与 service_control 同形状的 40 位十六进制；
    # 换掉旧 fixture 的 "head1"/"oldsha" 占位符（断言不变）。
    head_sha = "1" * 40
    stale_sha = "2" * 40

    store = LaneStore(audit)
    merging = store.create(
        branch="fix/merging",
        worktree=str(tmp_path / "wt-m"),
        base_main_sha=head_sha,
        goal_id="G1",
        owner_session_id="s1",
    )
    # 状态机不允许 open→merging 跳跃（这正是护栏），必须逐级迁移
    expected = 1
    for st in ("active", "verifying", "merging"):
        store.update(merging.lane_id, expected_version=expected, status=st)
        expected += 1
    store.create(
        branch="fix/stale",
        worktree=str(tmp_path / "wt-s"),
        base_main_sha=stale_sha,
        goal_id="G2",
        owner_session_id="s2",
    )

    ch = build_board(audit, main_head=head_sha)["channel"]
    assert ch["merging_pending"] == 1
    assert ch["baseline_stale"] == 1
    assert ch["blocking_help"] == 1
    # 合计仍保留给旧消费方，且必须等于三项之和
    assert ch["needs_decision"] == 3 == (
        ch["merging_pending"] + ch["baseline_stale"] + ch["blocking_help"]
    )


def test_help_done_receipt_wins_over_pending_residue(tmp_path: Path) -> None:
    audit = tmp_path / "audit"
    audit.mkdir()
    pending = tmp_path / "interop" / "session" / "pending"
    done = pending.parent / "done"
    pending.mkdir(parents=True)
    done.mkdir()
    for mid in ("resolved", "unknown", "live"):
        (pending / f"{mid}.json").write_text(json.dumps({"id": mid, "state": "pending", "need": "block", "goal_id": "G1"}), "utf-8")
    (done / "resolved.json").write_text(json.dumps({"id": "resolved", "state": "resolved"}), "utf-8")
    (done / "unknown.json").write_text("{broken", "utf-8")
    board = build_board(audit, main_head="a" * 40)
    channel = board["channel"]
    assert channel["blocking_help"] == 2
    assert {h["id"] for h in channel["help_items"]} == {"unknown", "live"}
    assert all(h["goal_id"] == "G1" for h in channel["help_items"])
    assert {h["id"]: h["terminal_unconfirmed"] for h in channel["help_items"]} == {"unknown": True, "live": False}
    assert "help_terminal_unconfirmed" in board["degraded"]
    assert (pending / "resolved.json").exists()  # read-only projection
