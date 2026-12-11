"""R3 合并队列恢复路径定向回归（refresh_baseline / 重复提交三态 / 读侧 stale 三态）.

全部用 tmp_path 造账本与临时 git 仓库（git init + 若干 commit），不碰真实仓库与 data/。
对应设计：docs/DESIGN-20261204-code-update-remediation.md v1.2 §R3 / §3.3 / §5.2。
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from llm_loop.core.message import ToolResultStatus
from llm_loop.introspection.lane import LaneStore
from llm_loop.introspection.merge_queue import MergeQueueStore
from llm_loop.introspection.tools_merge_queue import (
    MERGE_QUEUE_TOOL_DEFS,
    run_lane_queue_confirm,
    run_lane_queue_status,
    run_lane_queue_submit,
)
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


@pytest.fixture()
def audit(tmp_path: Path) -> Path:
    d = tmp_path / "audit"
    d.mkdir()
    return d


class _Host:
    """最小宿主桩：audit_dir + repo_root（lane 配置项走默认）。"""

    def __init__(self, audit_dir: Path, repo_root: Path) -> None:
        self.audit_dir = str(audit_dir)
        self.repo_root = str(repo_root)
        self.ctx = None


def _head(repo: Path) -> str:
    return _git(repo, "rev-parse", "main")


def _branch_commit(repo: Path, branch: str, rel: str, content: str) -> str:
    _git(repo, "checkout", "-b", branch, "main")
    target = repo / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    _git(repo, "add", rel)
    _git(repo, "commit", "-m", f"change {rel}")
    sha = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "main")
    return sha


def _advance_main(repo: Path, rel: str, content: str) -> str:
    target = repo / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    _git(repo, "add", rel)
    _git(repo, "commit", "-m", f"main: change {rel}")
    return _head(repo)


def _write_receipt(store: MergeQueueStore, receipt_id: str, lane_id: str, base_sha: str) -> None:
    row = {
        "receipt_id": receipt_id,
        "lane_id": lane_id,
        "base_sha": base_sha,
        "result": "pass",
        "created_at": system_local_now().isoformat(),
        "ttl_s": 3600,
    }
    path = Path(store.receipts_path)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def _make_lane(
    audit: Path,
    *,
    branch: str,
    worktree: str,
    base: str,
    head: str,
    paths: list[str],
    verify_ref: str,
    goal_id: str,
) -> tuple[LaneStore, str]:
    lanes = LaneStore(audit)
    lane = lanes.create(
        branch=branch,
        worktree=worktree,
        base_main_sha=base,
        goal_id=goal_id,
        owner_session_id="sess-1",
        paths=paths,
    )
    lanes.update(
        lane.lane_id,
        expected_version=1,
        status="verifying",
        head_sha=head,
        verify_ref=verify_ref,
    )
    return lanes, lane.lane_id


def _ready_entry(
    store: MergeQueueStore, lane_id: str, *, head: str, base: str, paths: list[str], verify_ref: str
) -> dict:
    entry = store.enqueue(
        lane_id=lane_id,
        branch=f"fix/{lane_id}",
        head_sha=head,
        base_main_sha=base,
        paths=paths,
        verify_ref=verify_ref,
    )
    staged = store.request_preflight(lane_id, expected_version=entry["version"])
    assert staged.get("ok"), staged
    result = store.run_preflight(lane_id, expected_version=staged["entry"]["version"])
    assert result["verdict"] == "pass", result
    return store.get(lane_id)


# ---------------- R3.4 读侧 stale 三态 ----------------


def test_status_reports_stale_true_when_main_advanced(audit: Path, repo: Path) -> None:
    store = MergeQueueStore(audit, repo_root=str(repo))
    base = _head(repo)
    head = _branch_commit(repo, "feat-a", "src/a.py", "a\n")
    entry = store.enqueue(
        lane_id="lane-a", branch="fix/a", head_sha=head, base_main_sha=base,
        paths=["src/a.py"], verify_ref="",
    )
    _advance_main(repo, "src/other.py", "o\n")
    result = run_lane_queue_status(None, _Host(audit, repo), {})
    assert result.status is ToolResultStatus.SUCCESS
    assert '"stale": true' in result.content
    assert entry["lane_id"] in result.content


def test_status_reports_stale_unknown_when_probe_unavailable(audit: Path, repo: Path, tmp_path: Path) -> None:
    """探针不可用时读侧必须报未知，不得 fail-open 报 false（R3.4）。"""
    store = MergeQueueStore(audit, repo_root=str(repo))
    base = _head(repo)
    head = _branch_commit(repo, "feat-a", "src/a.py", "a\n")
    store.enqueue(
        lane_id="lane-a", branch="fix/a", head_sha=head, base_main_sha=base,
        paths=["src/a.py"], verify_ref="",
    )
    not_a_repo = tmp_path / "not-a-repo"
    not_a_repo.mkdir()
    result = run_lane_queue_status(None, _Host(audit, not_a_repo), {})
    assert result.status is ToolResultStatus.SUCCESS
    assert '"stale": null' in result.content
    assert '"stale": false' not in result.content
    assert "main_head_unknown" in result.content


# ---------------- R3.2 重复提交三态 ----------------


def _prepare_ready(audit: Path, repo: Path) -> tuple[MergeQueueStore, str, str, str]:
    store = MergeQueueStore(audit, repo_root=str(repo))
    base = _head(repo)
    head = _branch_commit(repo, "feat-a", "src/a.py", "a\n")
    _lanes, lane_id = _make_lane(
        audit, branch="fix/a", worktree=str(repo), base=base, head=head,
        paths=["src/a.py"], verify_ref="vr-a", goal_id="GOAL-T1",
    )
    _write_receipt(store, "vr-a", lane_id, base)
    _ready_entry(store, lane_id, head=head, base=base, paths=["src/a.py"], verify_ref="vr-a")
    return store, lane_id, base, head


def test_duplicate_submit_ready_for_confirm_is_idempotent_when_baseline_valid(
    audit: Path, repo: Path
) -> None:
    _store, lane_id, _base, _head_sha = _prepare_ready(audit, repo)
    result = run_lane_queue_submit(None, _Host(audit, repo), {"lane_id": lane_id})
    assert result.status is ToolResultStatus.SUCCESS
    assert '"duplicate_state": "already_queued"' in result.content
    assert "未重跑预检" in result.content


def test_duplicate_submit_ready_for_confirm_requires_refresh_when_baseline_expired(
    audit: Path, repo: Path
) -> None:
    _store, lane_id, _base, _head_sha = _prepare_ready(audit, repo)
    _advance_main(repo, "src/other.py", "o\n")
    result = run_lane_queue_submit(None, _Host(audit, repo), {"lane_id": lane_id})
    assert result.status is ToolResultStatus.FAILURE
    assert "preflight_baseline_changed" in result.content
    assert "refresh_baseline" in result.content


def test_duplicate_submit_ready_for_confirm_reports_unknown_when_probe_unavailable(
    audit: Path, repo: Path, tmp_path: Path
) -> None:
    _store, lane_id, _base, _head_sha = _prepare_ready(audit, repo)
    not_a_repo = tmp_path / "not-a-repo"
    not_a_repo.mkdir()
    result = run_lane_queue_submit(None, _Host(audit, not_a_repo), {"lane_id": lane_id})
    assert result.status is ToolResultStatus.FAILURE
    assert "main_head_unknown" in result.content


# ---------------- R3.1 refresh_baseline ----------------


def test_confirm_tool_exposes_refresh_baseline_action() -> None:
    defs = {d["name"]: d for d in MERGE_QUEUE_TOOL_DEFS}
    enum = defs["lane_queue_confirm"]["parameters"]["properties"]["action"]["enum"]
    assert "refresh_baseline" in enum
    assert "expected_lane_version" in defs["lane_queue_confirm"]["parameters"]["properties"]


def _align_lane(lanes: LaneStore, lane_id: str, *, base: str, head: str, verify_ref: str) -> int:
    current = lanes.get(lane_id)
    lanes.update(
        lane_id,
        expected_version=current["version"],
        base_main_sha=base,
        head_sha=head,
        verify_ref=verify_ref,
    )
    return int(lanes.get(lane_id)["version"])


def test_refresh_baseline_returns_entry_to_queued_and_keeps_queue_id(
    audit: Path, repo: Path
) -> None:
    store, lane_id, base, head = _prepare_ready(audit, repo)
    queue_id = store.get(lane_id)["queue_id"]
    new_main = _advance_main(repo, "src/other.py", "o\n")
    lanes = LaneStore(audit)
    lane_version = _align_lane(lanes, lane_id, base=new_main, head=head, verify_ref="vr-a2")
    _write_receipt(store, "vr-a2", lane_id, new_main)

    result = run_lane_queue_confirm(
        None,
        _Host(audit, repo),
        {
            "lane_id": lane_id,
            "action": "refresh_baseline",
            "expected_version": store.get(lane_id)["version"],
            "expected_lane_version": lane_version,
        },
    )
    assert result.status is ToolResultStatus.SUCCESS, result.content
    assert "baseline_refreshed" in result.content
    entry = store.get(lane_id)
    assert entry["status"] == "queued"
    assert entry["queue_id"] == queue_id
    assert entry["base_main_sha"] == new_main
    assert entry["verify_ref"] == "vr-a2"
    assert entry["verify_ref_invalidated"]["ref"] == "vr-a"
    assert entry["last_preflight"]["verdict"] == "pass"  # 历史预检保留为审计


def test_refresh_baseline_then_request_merge_is_rejected(audit: Path, repo: Path) -> None:
    """场景 D：refresh_baseline 之后不跑预检直接 request_merge 仍被拒。"""
    store, lane_id, base, head = _prepare_ready(audit, repo)
    new_main = _advance_main(repo, "src/other.py", "o\n")
    lanes = LaneStore(audit)
    lane_version = _align_lane(lanes, lane_id, base=new_main, head=head, verify_ref="vr-a2")
    _write_receipt(store, "vr-a2", lane_id, new_main)
    run_lane_queue_confirm(
        None,
        _Host(audit, repo),
        {
            "lane_id": lane_id,
            "action": "refresh_baseline",
            "expected_version": store.get(lane_id)["version"],
            "expected_lane_version": lane_version,
        },
    )
    res = store.request_merge(lane_id, expected_version=store.get(lane_id)["version"])
    assert not res["ok"]
    assert res["reason_code"] == "not_ready_for_confirm"


def test_refresh_baseline_then_resubmit_reruns_preflight_on_same_queue_id(
    audit: Path, repo: Path
) -> None:
    """场景 A：刷新 → 重新机检 → 可确认；queue_id 连续、无新增队列项。"""
    store, lane_id, base, head = _prepare_ready(audit, repo)
    queue_id = store.get(lane_id)["queue_id"]
    new_main = _advance_main(repo, "src/other.py", "o\n")
    lanes = LaneStore(audit)
    lane_version = _align_lane(lanes, lane_id, base=new_main, head=head, verify_ref="vr-a2")
    _write_receipt(store, "vr-a2", lane_id, new_main)
    run_lane_queue_confirm(
        None,
        _Host(audit, repo),
        {
            "lane_id": lane_id,
            "action": "refresh_baseline",
            "expected_version": store.get(lane_id)["version"],
            "expected_lane_version": lane_version,
        },
    )
    resubmit = run_lane_queue_submit(None, _Host(audit, repo), {"lane_id": lane_id})
    assert resubmit.status is ToolResultStatus.SUCCESS, resubmit.content
    entry = store.get(lane_id)
    assert entry["status"] == "ready_for_confirm"
    assert entry["queue_id"] == queue_id
    assert entry["last_preflight"]["main_head"] == new_main
    assert len(store.list(include_terminal=True)) == 1


def test_refresh_baseline_rejects_unknown_probe_without_mutating_entry(
    audit: Path, repo: Path, tmp_path: Path
) -> None:
    store, lane_id, base, head = _prepare_ready(audit, repo)
    before = store.get(lane_id)
    lanes = LaneStore(audit)
    lane_version = _align_lane(lanes, lane_id, base=base, head=head, verify_ref="vr-a")
    not_a_repo = tmp_path / "not-a-repo"
    not_a_repo.mkdir()
    result = run_lane_queue_confirm(
        None,
        _Host(audit, not_a_repo),
        {
            "lane_id": lane_id,
            "action": "refresh_baseline",
            "expected_version": before["version"],
            "expected_lane_version": lane_version,
        },
    )
    assert "main_head_unknown" in result.content
    assert result.status is ToolResultStatus.FAILURE, result.content
    after = store.get(lane_id)
    assert after == before


def test_refresh_baseline_requires_aligned_lane_base(audit: Path, repo: Path) -> None:
    """queue 不得单独改 base：Lane 未对齐新 main 时必须拒绝并指出受管入口。"""
    store, lane_id, _base, head = _prepare_ready(audit, repo)
    _advance_main(repo, "src/other.py", "o\n")
    lanes = LaneStore(audit)
    lane_version = int(lanes.get(lane_id)["version"])
    result = run_lane_queue_confirm(
        None,
        _Host(audit, repo),
        {
            "lane_id": lane_id,
            "action": "refresh_baseline",
            "expected_version": store.get(lane_id)["version"],
            "expected_lane_version": lane_version,
        },
    )
    assert "lane_base_not_aligned" in result.content
    assert result.status is ToolResultStatus.FAILURE, result.content
    assert store.get(lane_id)["status"] == "ready_for_confirm"


def test_refresh_baseline_rejects_stale_lane_version(audit: Path, repo: Path) -> None:
    store, lane_id, base, head = _prepare_ready(audit, repo)
    new_main = _advance_main(repo, "src/other.py", "o\n")
    lanes = LaneStore(audit)
    _align_lane(lanes, lane_id, base=new_main, head=head, verify_ref="vr-a2")
    result = run_lane_queue_confirm(
        None,
        _Host(audit, repo),
        {
            "lane_id": lane_id,
            "action": "refresh_baseline",
            "expected_version": store.get(lane_id)["version"],
            "expected_lane_version": 1,  # 过期 Lane 版本
        },
    )
    assert "lane_version_conflict" in result.content
    assert result.status is ToolResultStatus.FAILURE, result.content
    assert store.get(lane_id)["status"] == "ready_for_confirm"


def test_refresh_baseline_rejects_wrong_queue_version(audit: Path, repo: Path) -> None:
    store, lane_id, base, head = _prepare_ready(audit, repo)
    new_main = _advance_main(repo, "src/other.py", "o\n")
    lanes = LaneStore(audit)
    lane_version = _align_lane(lanes, lane_id, base=new_main, head=head, verify_ref="vr-a2")
    result = run_lane_queue_confirm(
        None,
        _Host(audit, repo),
        {
            "lane_id": lane_id,
            "action": "refresh_baseline",
            "expected_version": 999,
            "expected_lane_version": lane_version,
        },
    )
    assert "version_conflict" in result.content
    assert store.get(lane_id)["status"] == "ready_for_confirm"


def test_refresh_baseline_requires_expected_lane_version(audit: Path, repo: Path) -> None:
    store, lane_id, base, head = _prepare_ready(audit, repo)
    new_main = _advance_main(repo, "src/other.py", "o\n")
    lanes = LaneStore(audit)
    _align_lane(lanes, lane_id, base=new_main, head=head, verify_ref="vr-a2")
    result = run_lane_queue_confirm(
        None,
        _Host(audit, repo),
        {
            "lane_id": lane_id,
            "action": "refresh_baseline",
            "expected_version": store.get(lane_id)["version"],
        },
    )
    assert "missing_param" in result.content
    assert store.get(lane_id)["status"] == "ready_for_confirm"


def test_refresh_baseline_not_blocked_by_other_lane_holding_slot(audit: Path, repo: Path) -> None:
    """他人持槽不得阻止本项刷新（R3.1）。"""
    store, lane_id, base, head = _prepare_ready(audit, repo)
    other_head = _branch_commit(repo, "feat-b", "src/b.py", "b\n")
    _lanes_b, other_lane = _make_lane(
        audit, branch="fix/b", worktree=f"{repo}-b", base=base, head=other_head,
        paths=["src/b.py"], verify_ref="vr-b", goal_id="GOAL-T2",
    )
    _write_receipt(store, "vr-b", other_lane, base)
    _ready_entry(store, other_lane, head=other_head, base=base, paths=["src/b.py"], verify_ref="vr-b")
    merged = store.request_merge(other_lane, expected_version=store.get(other_lane)["version"])
    assert merged.get("ok"), merged

    new_main = _advance_main(repo, "src/other.py", "o\n")
    lanes = LaneStore(audit)
    lane_version = _align_lane(lanes, lane_id, base=new_main, head=head, verify_ref="vr-a2")
    _write_receipt(store, "vr-a2", lane_id, new_main)
    result = run_lane_queue_confirm(
        None,
        _Host(audit, repo),
        {
            "lane_id": lane_id,
            "action": "refresh_baseline",
            "expected_version": store.get(lane_id)["version"],
            "expected_lane_version": lane_version,
        },
    )
    assert "baseline_refreshed" in result.content, result.content
    assert store.get(lane_id)["status"] == "queued"
