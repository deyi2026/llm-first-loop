"""P0-3 回归：登记「已合并」前必须核验真实 refs/heads/main。

事故路径（2026-12-20/21）：工作树处于 detached HEAD 时执行 `git merge --ff-only <sha>`
只移动了 HEAD，refs/heads/main 未移动；`lane_queue_confirm action=done` 只把调用方
自报的 merge_commit 抄进队列账本并把队列项标为 merged，于是「未真正合入 main」被误判
完成。lane_close(status=merged) 同样没有核验，可以手工绕过。

本文件覆盖：
1. mark_merged / complete_merged：merge_commit 必须真实落在 refs/heads/main 上，
   且包含 lane 候选 head_sha；不满足拒绝且零写入（队列/槽位原样）。
2. lane_queue_confirm(action=done)：把上述失败以确定性 reason_code 回执出来。
3. lane_close(status=merged)：lane 候选未进真实 main 时拒绝；已进 main 才放行；
   无法定位仓库（不可判定）时 fail-closed 拒绝。
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from llm_loop.introspection.lane import LaneStore
from llm_loop.introspection.merge_queue import (
    MergeQueueConstraintError,
    MergeQueueStore,
)
from llm_loop.introspection.tools_lane import run_lane_close
from llm_loop.introspection.tools_merge_queue import run_lane_queue_confirm
from llm_loop.timekeeping import system_local_now


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=False
    )
    assert proc.returncode == 0, f"git {args} 失败: {proc.stderr.strip()}"
    return proc.stdout.strip()


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-b", "main")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    (root / "README.md").write_text("base\n", encoding="utf-8")
    _git(root, "add", "README.md")
    _git(root, "commit", "-m", "base")
    return root


def _write_receipt(store: MergeQueueStore, receipt_id: str, lane_id: str, base_sha: str) -> None:
    row = {
        "receipt_id": receipt_id,
        "lane_id": lane_id,
        "base_sha": base_sha,
        "result": "pass",
        "created_at": system_local_now().isoformat(),
        "ttl_s": 3600,
    }
    with Path(store.receipts_path).open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def _merge_ready_entry(store: MergeQueueStore, repo: Path, lane_id: str = "lane-x") -> dict:
    """把一条 lane 推进到 merging 态（真实 git 仓库 + 预检凭证）。"""
    base = _git(repo, "rev-parse", "refs/heads/main")
    branch = f"fix/{lane_id}"
    _git(repo, "checkout", "-b", branch, "main")
    (repo / f"{lane_id}.txt").write_text(f"{lane_id}\n", encoding="utf-8")
    _git(repo, "add", f"{lane_id}.txt")
    _git(repo, "commit", "-m", f"candidate {lane_id}")
    head = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "main")
    _write_receipt(store, f"vr-{lane_id}", lane_id, base)
    entry = store.enqueue(
        lane_id=lane_id,
        branch=branch,
        head_sha=head,
        base_main_sha=base,
        paths=[f"{lane_id}.txt"],
        verify_ref=f"vr-{lane_id}",
    )
    started = store.request_preflight(lane_id, expected_version=entry["version"])
    assert started["ok"], started
    passed = store.run_preflight(lane_id, expected_version=started["entry"]["version"])
    assert passed["verdict"] == "pass", passed
    confirmed = store.request_merge(lane_id, expected_version=store.get(lane_id)["version"])
    assert confirmed["ok"], confirmed
    return {"lane_id": lane_id, "head": head, "base": base, "entry": confirmed["entry"]}


def _detached_head_merge(repo: Path, head: str, base: str) -> None:
    """事故复现：detached HEAD 上 merge --ff-only，只移动 HEAD，refs/heads/main 不动。"""
    _git(repo, "checkout", "--detach", base)
    _git(repo, "merge", "--ff-only", head)
    assert _git(repo, "rev-parse", "HEAD") == head
    assert _git(repo, "rev-parse", "refs/heads/main") == base


# ---- 1. mark_merged / complete_merged：真实 main 核验 -----------------------


def test_mark_merged_rejects_detached_head_merge_not_on_refs_heads_main(
    tmp_path: Path, repo: Path
) -> None:
    store = MergeQueueStore(tmp_path / "audit", repo_root=str(repo))
    ctx = _merge_ready_entry(store, repo)
    lane_id, head = ctx["lane_id"], ctx["head"]

    _detached_head_merge(repo, head, ctx["base"])

    with pytest.raises(MergeQueueConstraintError) as excinfo:
        store.mark_merged(lane_id, expected_version=ctx["entry"]["version"], merge_commit=head)
    assert getattr(excinfo.value, "reason_code", "") == "merge_not_on_main"
    assert "refs/heads/main" in str(excinfo.value)

    # 零写入：队列项仍 merging，槽位仍被占用
    row = store.get(lane_id)
    assert row["status"] == "merging"
    assert store.slot_holder()["lane_id"] == lane_id

    # 真正让 main 前进后，同一登记才被接受
    _git(repo, "checkout", "main")
    _git(repo, "merge", "--ff-only", head)
    merged = store.mark_merged(lane_id, expected_version=row["version"], merge_commit=head)
    assert merged["status"] == "merged"
    assert store.slot_holder() is None


def test_mark_merged_rejects_merge_commit_not_containing_lane_head(
    tmp_path: Path, repo: Path
) -> None:
    store = MergeQueueStore(tmp_path / "audit", repo_root=str(repo))
    ctx = _merge_ready_entry(store, repo)

    # main 前进了一个无关提交：它在 main 上，但不包含 lane 候选
    (repo / "other.txt").write_text("other\n", encoding="utf-8")
    _git(repo, "add", "other.txt")
    _git(repo, "commit", "-m", "unrelated main commit")
    other = _git(repo, "rev-parse", "refs/heads/main")

    with pytest.raises(MergeQueueConstraintError) as excinfo:
        store.mark_merged(
            ctx["lane_id"], expected_version=ctx["entry"]["version"], merge_commit=other
        )
    assert getattr(excinfo.value, "reason_code", "") == "merge_commit_missing_candidate"
    assert store.get(ctx["lane_id"])["status"] == "merging"


def test_mark_merged_rejects_missing_or_malformed_merge_commit(tmp_path: Path, repo: Path) -> None:
    store = MergeQueueStore(tmp_path / "audit", repo_root=str(repo))
    ctx = _merge_ready_entry(store, repo)

    with pytest.raises(MergeQueueConstraintError) as missing:
        store.mark_merged(ctx["lane_id"], expected_version=ctx["entry"]["version"], merge_commit="")
    assert getattr(missing.value, "reason_code", "") == "merge_commit_missing"

    with pytest.raises(MergeQueueConstraintError) as malformed:
        store.mark_merged(
            ctx["lane_id"], expected_version=ctx["entry"]["version"], merge_commit="deadbeef"
        )
    assert getattr(malformed.value, "reason_code", "") == "merge_commit_invalid"

    assert store.get(ctx["lane_id"])["status"] == "merging"


def test_complete_merged_requires_merge_commit_actually_on_main(tmp_path: Path, repo: Path) -> None:
    store = MergeQueueStore(tmp_path / "audit", repo_root=str(repo))
    ctx = _merge_ready_entry(store, repo)

    with pytest.raises(MergeQueueConstraintError) as excinfo:
        store.complete_merged(
            ctx["lane_id"],
            expected_version=ctx["entry"]["version"],
            merge_sha="f" * 40,
        )
    assert getattr(excinfo.value, "reason_code", "") in (
        "merge_commit_unknown",
        "merge_not_on_main",
    )
    assert store.get(ctx["lane_id"])["status"] == "merging"

    _git(repo, "merge", "--ff-only", ctx["head"])
    done = store.complete_merged(
        ctx["lane_id"], expected_version=ctx["entry"]["version"], merge_sha=ctx["head"]
    )
    assert done["status"] == "merged"


# ---- 2. lane_queue_confirm(action=done) 回执 --------------------------------


def test_lane_queue_confirm_done_reports_merge_not_on_main(tmp_path: Path, repo: Path) -> None:
    audit = tmp_path / "audit"
    store = MergeQueueStore(audit, repo_root=str(repo))
    ctx = _merge_ready_entry(store, repo)
    host = SimpleNamespace(audit_dir=str(audit), repo_root=str(repo))

    _detached_head_merge(repo, ctx["head"], ctx["base"])

    result = run_lane_queue_confirm(
        None,
        host,
        {
            "action": "done",
            "lane_id": ctx["lane_id"],
            "expected_version": ctx["entry"]["version"],
            "merge_commit": ctx["head"],
        },
    )
    assert result.status.value == "failure", result.content
    assert "merge_not_on_main" in result.content
    assert "refs/heads/main" in result.content
    assert store.get(ctx["lane_id"])["status"] == "merging"
    assert store.slot_holder()["lane_id"] == ctx["lane_id"]


# ---- 3. lane_close(status=merged) 也必须核验真实 main ------------------------


def _lane_in_verifying(
    audit: Path, repo: Path, *, branch: str, head: str
) -> tuple[LaneStore, dict]:
    base = _git(repo, "rev-parse", "refs/heads/main")
    lanes = LaneStore(str(audit), repo_root=str(repo))
    lane = lanes.create(
        branch=branch,
        worktree=str(repo),
        base_main_sha=base,
        goal_id="GOAL-TEST",
        owner_session_id="",
        lane_role="sub",
        paths=[],
        contract_changes=[],
        priority="normal",
    )
    row = lanes.update(lane.lane_id, expected_version=1, status="verifying", head_sha=head)
    return lanes, row


def test_lane_close_merged_rejected_until_candidate_is_on_main(tmp_path: Path, repo: Path) -> None:
    audit = tmp_path / "audit"
    audit.mkdir()
    _git(repo, "checkout", "-b", "feat/close-proof", "main")
    (repo / "close-proof.txt").write_text("candidate\n", encoding="utf-8")
    _git(repo, "add", "close-proof.txt")
    _git(repo, "commit", "-m", "candidate")
    head = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "main")

    lanes, row = _lane_in_verifying(audit, repo, branch="feat/close-proof", head=head)
    host = SimpleNamespace(audit_dir=str(audit), lane_repo_root=str(repo))

    denied = run_lane_close(
        None,
        host,
        {
            "lane_id": row["lane_id"],
            "expected_version": row["version"],
            "status": "merged",
            "reason": "声称已合并",
        },
    )
    assert denied.status.value == "failure", denied.content
    assert "merge_not_on_main" in denied.content
    assert lanes.get(row["lane_id"])["status"] == "verifying"

    # 真正把 main 前进到候选后，merged 才被接受
    _git(repo, "merge", "--ff-only", head)
    ok = run_lane_close(
        None,
        host,
        {
            "lane_id": row["lane_id"],
            "expected_version": row["version"],
            "status": "merged",
            "reason": "refs/heads/main 已含候选",
        },
    )
    assert ok.status.value == "success", ok.content
    assert lanes.get(row["lane_id"])["status"] == "merged"


def test_lane_close_merged_accepts_no_ff_merge_commit_containing_candidate(
    tmp_path: Path, repo: Path
) -> None:
    audit = tmp_path / "audit"
    audit.mkdir()
    _git(repo, "checkout", "-b", "feat/noff", "main")
    (repo / "noff.txt").write_text("candidate\n", encoding="utf-8")
    _git(repo, "add", "noff.txt")
    _git(repo, "commit", "-m", "candidate")
    head = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "main")
    (repo / "main-advance.txt").write_text("advance\n", encoding="utf-8")
    _git(repo, "add", "main-advance.txt")
    _git(repo, "commit", "-m", "main advance")
    _git(repo, "merge", "--no-ff", "-m", "merge feat/noff", "feat/noff")
    assert _git(repo, "rev-parse", "HEAD") != head

    lanes, row = _lane_in_verifying(audit, repo, branch="feat/noff", head=head)
    host = SimpleNamespace(audit_dir=str(audit), lane_repo_root=str(repo))
    ok = run_lane_close(
        None,
        host,
        {
            "lane_id": row["lane_id"],
            "expected_version": row["version"],
            "status": "merged",
            "reason": "no-ff merge 已入 main",
        },
    )
    assert ok.status.value == "success", ok.content
    assert lanes.get(row["lane_id"])["status"] == "merged"


def test_lane_close_merged_fail_closed_when_main_unverifiable(tmp_path: Path) -> None:
    audit = tmp_path / "audit"
    audit.mkdir()
    lanes = LaneStore(str(audit))
    lane = lanes.create(
        branch="feat/ghost-merge",
        worktree="/nonexistent/wt-ghost-merge",
        base_main_sha="1" * 40,
        goal_id="GOAL-TEST",
        owner_session_id="",
        lane_role="sub",
        paths=[],
        contract_changes=[],
        priority="normal",
    )
    row = lanes.update(lane.lane_id, expected_version=1, status="verifying", head_sha="2" * 40)
    host = SimpleNamespace(audit_dir=str(audit))
    res = run_lane_close(
        None,
        host,
        {
            "lane_id": lane.lane_id,
            "expected_version": row["version"],
            "status": "merged",
            "reason": "无仓库可核验",
        },
    )
    assert res.status.value == "failure", res.content
    assert "repo_root_unavailable" in res.content
    assert lanes.get(lane.lane_id)["status"] == "verifying"
