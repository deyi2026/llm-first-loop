"""lane_* 工具的失败口径与门禁（A10 无凭证不合 / A9 CAS 回执 / V13 P0 冻结前门禁）."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from llm_loop.core.message import ToolResultStatus
from llm_loop.introspection.tools_lane import (
    run_lane_close,
    run_lane_merge_request,
    run_lane_open,
    run_lane_update,
)


class _R9Probe:
    """官方 R9 准入探针桩：记录被探测载荷；pinned 探针不可解析时抛错（环境不可用）。"""

    def __init__(self, pinned: dict | None = None, error: Exception | None = None) -> None:
        self.calls: list[dict] = []
        self._pinned = pinned
        self._error = error

    def preflight_args(self, payload: dict) -> dict | None:
        self.calls.append(payload)
        if self._error is not None:
            raise self._error
        return self._pinned


class _Host:
    def __init__(self, audit_dir: Path, review_admission: object | None = None) -> None:
        self.audit_dir = str(audit_dir)
        self.ctx = None
        if review_admission is not None:
            self.review_admission = review_admission


@pytest.fixture()
def host(tmp_path: Path) -> _Host:
    return _Host(tmp_path)


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    return proc.stdout.strip()


def _real_worktree(root: Path) -> tuple[Path, str, str]:
    """建一个真实、干净的 git 工作树，返回 (路径, 分支, HEAD)。"""
    repo = root / "wt"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@example.invalid")
    _git(repo, "config", "user.name", "t")
    _git(repo, "config", "commit.gpgsign", "false")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "base")
    return repo, "main", _git(repo, "rev-parse", "HEAD")


def _active_lane(host: _Host, worktree: str, branch: str, head: str) -> str:
    """登记并推进到 active + 精确候选身份 + 凭证（冻结前门禁的真实入口前置）。"""
    lane_id = _lane_id(_open(host, branch=branch, worktree=worktree, base_main_sha=head))
    updated = run_lane_update(
        None,
        host,
        {
            "lane_id": lane_id,
            "expected_version": 1,
            "status": "active",
            "head_sha": head,
            "verify_ref": "evidence://v1/abc",
        },
    )
    assert updated.status is ToolResultStatus.SUCCESS
    return lane_id


def _open(host: _Host, **kw):
    args = {"branch": "fix/x", "worktree": "/tmp/wt-x", "goal_id": "goal-9", "paths": ["src/x.py"]}
    args.update(kw)
    return run_lane_open(None, host, args)


def _lane_id(result) -> str:
    for token in result.content.split():
        if token.startswith("lane_id="):
            return token.split("=", 1)[1]
    raise AssertionError(f"no lane_id in: {result.content}")


def test_open_requires_mandatory_params(host: _Host) -> None:
    result = run_lane_open(None, host, {"branch": "fix/x"})
    assert result.status is ToolResultStatus.FAILURE
    assert "missing_param" in result.content


def test_merge_request_blocked_without_verify_ref(host: _Host) -> None:
    lane_id = _lane_id(_open(host))
    result = run_lane_merge_request(None, host, {"lane_id": lane_id, "expected_version": 1})
    assert result.status is ToolResultStatus.FAILURE
    assert "verify_required" in result.content


def test_merge_request_rejected_when_candidate_worktree_unresolved(
    host: _Host, tmp_path: Path
) -> None:
    """候选工作树不可解析：拒绝且零写入（保持 active、不消耗 CAS）。"""
    missing = str(tmp_path / "no-such-worktree")
    lane_id = _active_lane(host, missing, "fix/x", "0" * 40)
    result = run_lane_merge_request(None, host, {"lane_id": lane_id, "expected_version": 2})
    assert result.status is ToolResultStatus.FAILURE
    assert "candidate_worktree_unresolved" in result.content
    assert "零写入" in result.content
    # 零写入证据：预检失败不消耗 CAS，version 仍为 2
    after = run_lane_update(
        None, host, {"lane_id": lane_id, "expected_version": 2, "priority": "normal"}
    )
    assert after.status is ToolResultStatus.SUCCESS


def test_merge_request_freezes_on_real_clean_worktree_when_r9_ready(
    host: _Host, tmp_path: Path
) -> None:
    """真实干净工作树 + 官方 R9 环境可用：冻结通过（active→verifying）。"""
    probe = _R9Probe({"argv": ["python3", "-m", "pytest"]})
    host.review_admission = probe
    repo, branch, head = _real_worktree(tmp_path)
    worktree = str(repo.resolve())
    lane_id = _active_lane(host, worktree, branch, head)
    result = run_lane_merge_request(None, host, {"lane_id": lane_id, "expected_version": 2})
    assert result.status is ToolResultStatus.SUCCESS
    assert "status=verifying" in result.content
    # 真实入口：预检必须以官方 R9 门禁命令 + 精确工作树探测
    assert probe.calls, "冻结前预检未探测官方 R9 环境"
    payload = probe.calls[-1]
    assert payload["kind"] == "full_test"
    assert payload["command"] == "bash scripts/ci_gate.sh"
    assert payload["workdir"] == worktree


def test_merge_request_rejected_when_worktree_dirty(host: _Host, tmp_path: Path) -> None:
    """工作树不清洁：拒绝且零写入（R9 环境本身可用，隔离出清洁这一条件）。"""
    host.review_admission = _R9Probe({"argv": ["python3", "-m", "pytest"]})
    repo, branch, head = _real_worktree(tmp_path)
    worktree = str(repo.resolve())
    lane_id = _active_lane(host, worktree, branch, head)
    (repo / "untracked.txt").write_text("dirty\n", encoding="utf-8")
    result = run_lane_merge_request(None, host, {"lane_id": lane_id, "expected_version": 2})
    assert result.status is ToolResultStatus.FAILURE
    assert "worktree_dirty" in result.content
    assert "零写入" in result.content
    after = run_lane_update(
        None, host, {"lane_id": lane_id, "expected_version": 2, "priority": "normal"}
    )
    assert after.status is ToolResultStatus.SUCCESS


def test_merge_request_rejected_when_official_r9_env_unavailable(
    host: _Host, tmp_path: Path
) -> None:
    """官方 R9 环境不可用（pinned 探针不可解析）：拒绝且零写入，避免冻结后死锁。"""
    host.review_admission = _R9Probe(error=RuntimeError("pinned node unresolvable"))
    repo, branch, head = _real_worktree(tmp_path)
    worktree = str(repo.resolve())
    lane_id = _active_lane(host, worktree, branch, head)
    result = run_lane_merge_request(None, host, {"lane_id": lane_id, "expected_version": 2})
    assert result.status is ToolResultStatus.FAILURE
    assert "r9_env_unavailable" in result.content
    assert "零写入" in result.content
    after = run_lane_update(
        None, host, {"lane_id": lane_id, "expected_version": 2, "priority": "normal"}
    )
    assert after.status is ToolResultStatus.SUCCESS


def test_merge_request_rejected_when_candidate_head_drifts(
    host: _Host, tmp_path: Path
) -> None:
    """精确候选身份：账本 head 与工作树真实 HEAD 不一致 → 拒绝且零写入。"""
    host.review_admission = _R9Probe({"argv": ["python3", "-m", "pytest"]})
    repo, branch, head = _real_worktree(tmp_path)
    worktree = str(repo.resolve())
    lane_id = _active_lane(host, worktree, branch, "0" * 40)
    result = run_lane_merge_request(None, host, {"lane_id": lane_id, "expected_version": 2})
    assert result.status is ToolResultStatus.FAILURE
    assert "candidate_head_mismatch" in result.content
    assert "零写入" in result.content


def test_merge_request_rejected_when_candidate_branch_drifts(
    host: _Host, tmp_path: Path
) -> None:
    """精确候选身份：账本 branch 与工作树真实分支不一致 → 拒绝且零写入。"""
    host.review_admission = _R9Probe({"argv": ["python3", "-m", "pytest"]})
    repo, branch, head = _real_worktree(tmp_path)
    worktree = str(repo.resolve())
    lane_id = _active_lane(host, worktree, "fix/other", head)
    result = run_lane_merge_request(None, host, {"lane_id": lane_id, "expected_version": 2})
    assert result.status is ToolResultStatus.FAILURE
    assert "candidate_branch_mismatch" in result.content
    assert "零写入" in result.content


def test_cas_conflict_receipt_carries_current_version(host: _Host) -> None:
    lane_id = _lane_id(_open(host))
    run_lane_update(None, host, {"lane_id": lane_id, "expected_version": 1, "head_sha": "a" * 40})
    stale = run_lane_update(None, host, {"lane_id": lane_id, "expected_version": 1, "head_sha": "b" * 40})
    assert stale.status is ToolResultStatus.FAILURE
    assert "current=2" in stale.content


def test_close_requires_reason(host: _Host) -> None:
    lane_id = _lane_id(_open(host))
    result = run_lane_close(None, host, {"lane_id": lane_id, "expected_version": 1, "reason": " "})
    assert result.status is ToolResultStatus.FAILURE
    assert "reason" in result.content


def test_second_main_lane_for_same_goal_is_rejected(host: _Host) -> None:
    _open(host)
    result = _open(host, branch="fix/y", worktree="/tmp/wt-y")
    assert result.status is ToolResultStatus.FAILURE
    assert "constraint_violation" in result.content
