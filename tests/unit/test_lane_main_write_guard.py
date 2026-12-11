"""main 直写机械门测试（2026-11-06，并行处理完善建议② / RULE-AI-35）。"""
from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

from llm_loop.core import lane_main_write_guard as guard_module
from llm_loop.core.lane_main_write_guard import (
    check_git_main_write,
    check_push_lane_block,
)


def _git_repo(path: Path, branch: str = "main") -> Path:
    subprocess.run(["git", "init", "-q", "-b", branch, str(path)], check=True)
    subprocess.run(["git", "-C", str(path), "config", "user.email", "t@t"], check=True)
    subprocess.run(["git", "-C", str(path), "config", "user.name", "t"], check=True)
    (path / "a.txt").write_text("x")
    subprocess.run(["git", "-C", str(path), "add", "."], check=True)
    subprocess.run(["git", "-C", str(path), "commit", "-qm", "init"], check=True)
    return path


def _ledger(audit_dir: Path, rows: list[dict]) -> str:
    audit_dir.mkdir(parents=True, exist_ok=True)
    with (audit_dir / "lanes.jsonl").open("a", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row) + "\n")
    return str(audit_dir)


def _lane(lane_id: str, status: str, owner: str, branch: str = "feat/x") -> dict:
    return {
        "lane_id": lane_id,
        "branch": branch,
        "worktree": "/tmp/wt",
        "goal_id": "GOAL-T",
        "owner_session_id": owner,
        "status": status,
        "paths": [],
        "version": 1,
    }


def test_deny_commit_on_main_with_other_active_lane(tmp_path):
    repo = _git_repo(tmp_path / "repo", "main")
    audit = _ledger(tmp_path / "audit", [_lane("lane-a", "active", "sess-other")])
    out = check_git_main_write(
        "git commit -m 'change'", audit_dir=audit, session_id="sess-me", workdir=str(repo)
    )
    assert out is not None
    assert out["reason"] == "lane_main_write_conflict"
    assert "lane-a" in out["detail"]


def test_deny_push_main_with_other_active_lane(tmp_path):
    repo = _git_repo(tmp_path / "repo", "main")
    audit = _ledger(tmp_path / "audit", [_lane("lane-a", "verifying", "sess-other")])
    out = check_git_main_write(
        "git push origin main", audit_dir=audit, session_id="sess-me", workdir=str(repo)
    )
    assert out is not None and out["reason"] == "lane_main_write_conflict"


def test_deny_push_with_merging_lane(tmp_path):
    """P2-3：merging 是收口动作，同样挡 push，且 reason_code 可区分。"""
    repo = _git_repo(tmp_path / "repo", "main")
    audit = _ledger(tmp_path / "audit", [_lane("lane-m", "merging", "sess-other")])
    out = check_git_main_write(
        "git push origin main", audit_dir=audit, session_id="sess-me", workdir=str(repo)
    )
    assert out is not None
    assert out["reason_code"] == "main_push_closing_lane"


def test_push_refspec_variants_to_main_detected(tmp_path):
    """P2（R5）：`+main`、`refs/heads/main`、`HEAD:main` 都要被识别，否则可绕过收口拦截。"""
    repo = _git_repo(tmp_path / "repo", "main")
    audit = _ledger(tmp_path / "audit", [_lane("lane-m", "verifying", "sess-other")])
    for cmd in (
        "git push origin +main",
        "git push origin refs/heads/main",
        "git push origin HEAD:main",
    ):
        out = check_git_main_write(
            cmd, audit_dir=audit, session_id="me", workdir=str(repo)
        )
        assert out is not None and out["reason_code"] == "main_push_closing_lane", cmd
    # 非 main 的完全限定名不得误判
    ok = check_git_main_write(
        "git push origin refs/heads/feat/x",
        audit_dir=audit,
        session_id="me",
        workdir=str(repo),
    )
    assert ok is None


def test_allow_commit_on_feature_branch(tmp_path):
    repo = _git_repo(tmp_path / "repo", "feat/me")
    audit = _ledger(tmp_path / "audit", [_lane("lane-a", "active", "sess-other")])
    out = check_git_main_write(
        "git commit -m 'change'", audit_dir=audit, session_id="sess-me", workdir=str(repo)
    )
    assert out is None


def test_allow_push_feature_branch(tmp_path):
    repo = _git_repo(tmp_path / "repo", "main")
    audit = _ledger(tmp_path / "audit", [_lane("lane-a", "active", "sess-other")])
    out = check_git_main_write(
        "git push origin feat/x", audit_dir=audit, session_id="sess-me", workdir=str(repo)
    )
    assert out is None


def test_allow_when_only_own_or_closed_lanes(tmp_path):
    repo = _git_repo(tmp_path / "repo", "main")
    audit = _ledger(
        tmp_path / "audit",
        [_lane("lane-me", "active", "sess-me"), _lane("lane-old", "merged", "sess-other")],
    )
    out = check_git_main_write(
        "git commit -m 'change'", audit_dir=audit, session_id="sess-me", workdir=str(repo)
    )
    assert out is None


def test_allow_heredoc_body_not_treated_as_command(tmp_path):
    repo = _git_repo(tmp_path / "repo", "main")
    audit = _ledger(tmp_path / "audit", [_lane("lane-a", "active", "sess-other")])
    cmd = "cat > notes.md <<'EOF'\n记得 git commit 到 main\nEOF"
    out = check_git_main_write(
        cmd, audit_dir=audit, session_id="sess-me", workdir=str(repo)
    )
    assert out is None


def test_allow_when_ledger_missing(tmp_path):
    repo = _git_repo(tmp_path / "repo", "main")
    out = check_git_main_write(
        "git commit -m 'x'",
        audit_dir=str(tmp_path / "nope"),
        session_id="sess-me",
        workdir=str(repo),
    )
    assert out is None


def test_allow_unparseable_branch(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    audit = _ledger(tmp_path / "audit", [_lane("lane-a", "active", "sess-other")])
    out = check_git_main_write(
        "git commit -m 'x'", audit_dir=audit, session_id="sess-me", workdir=str(repo)
    )
    assert out is None


def test_tool_gate_denies_commit_on_main_via_wiring(tmp_path, monkeypatch):
    """接线级（RULE-AI-35 实测）：ExecuteCommandTool._lane_main_write_gate 在
    他人 active lane + main 工作树上返回 lane_main_write_denied。"""
    from types import SimpleNamespace

    from llm_loop.tools.builtin.execute_command import ExecuteCommandTool

    repo = _git_repo(tmp_path / "repo", "main")
    audit = _ledger(tmp_path / "audit", [_lane("lane-wire-selftest", "active", "other")])
    monkeypatch.setattr(
        "llm_loop.config.load_settings",
        lambda: SimpleNamespace(audit_dir=Path(audit)),
    )
    tool = ExecuteCommandTool()
    result = tool._lane_main_write_gate("git commit -m x", str(repo))
    assert result is not None
    assert result.error_type == "lane_main_write_denied"


def test_tool_gate_allows_branch_worktree(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from llm_loop.tools.builtin.execute_command import ExecuteCommandTool

    repo = _git_repo(tmp_path / "repo", "feat/me")
    monkeypatch.setattr(
        "llm_loop.config.load_settings",
        lambda: SimpleNamespace(audit_dir=tmp_path / "audit"),
    )
    tool = ExecuteCommandTool()
    assert tool._lane_main_write_gate("git commit -m x", str(repo)) is None


# --- review P2#1 覆盖补强：push 无 refspec / --all / --mirror ---


def test_push_remote_only_allows_open_active_lane(tmp_path):
    """EVO-20261109：open/active 只挡 commit，不挡 push；verifying/merging 才挡。"""
    repo = _git_repo(tmp_path / "r")
    audit = _ledger(tmp_path / "a", [_lane("l1", "active", "other-sess")])
    verdict = check_git_main_write(
        "git push origin", audit_dir=audit, session_id="me", workdir=str(repo)
    )
    assert verdict is None


def test_push_all_denied_with_other_lane(tmp_path):
    repo = _git_repo(tmp_path / "r")
    audit = _ledger(tmp_path / "a", [_lane("l1", "active", "other-sess")])
    verdict = check_git_main_write(
        "git push --all", audit_dir=audit, session_id="me", workdir=str(repo)
    )
    assert verdict is not None


def test_push_mirror_denied_with_other_lane(tmp_path):
    repo = _git_repo(tmp_path / "r")
    audit = _ledger(tmp_path / "a", [_lane("l1", "merging", "other-sess")])
    verdict = check_git_main_write(
        "git push origin --mirror", audit_dir=audit, session_id="me", workdir=str(repo)
    )
    assert verdict is not None


def test_push_feature_branch_allowed(tmp_path):
    repo = _git_repo(tmp_path / "r")
    audit = _ledger(tmp_path / "a", [_lane("l1", "active", "other-sess")])
    assert (
        check_git_main_write(
            "git push origin feat/x", audit_dir=audit, session_id="me", workdir=str(repo)
        )
        is None
    )


# --- EVO-20261109-0e5fdde5：失效回收 + push 判据拆分（RULE-AI-35 双向实测） ---


def _iso_ago(hours: float) -> str:
    return (datetime.now(UTC) - timedelta(hours=hours)).isoformat()


def _clean_worktree(path: Path) -> Path:
    path.mkdir()
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    return path


def _stale(lane_id: str, worktree: str, **extra) -> dict:
    row = {
        **_lane(lane_id, "verifying", "sess-other"),
        "worktree": worktree,
        "last_activity": _iso_ago(10),
    }
    row.update(extra)
    return row


def test_stale_lane_clean_worktree_reclaimed_and_annotated(tmp_path):
    """闲置 >TTL 且 worktree 无未提交改动 → 不再计入 blocker，回执标注依据。"""
    repo = _git_repo(tmp_path / "repo", "main")
    wt = _clean_worktree(tmp_path / "wt")
    live = {
        **_lane("lane-live", "verifying", "sess-other2", branch="feat/y"),
        "last_activity": _iso_ago(0.1),
    }
    audit = _ledger(tmp_path / "audit", [_stale("lane-old", str(wt)), live])
    out = check_git_main_write(
        "git push origin main", audit_dir=audit, session_id="sess-me", workdir=str(repo)
    )
    assert out is not None  # live verifying 仍挡
    assert [row["lane_id"] for row in out["stale_lanes"]] == ["lane-old"]
    assert out["stale_lanes"][0]["reclaim_basis"] == "clean_worktree"
    assert "已按失效回收忽略" in out["detail"]
    assert "lane-old" not in out["detail"].split("已按失效回收忽略")[0]


def test_stale_lane_dirty_worktree_still_blocks(tmp_path):
    repo = _git_repo(tmp_path / "repo", "main")
    wt = _clean_worktree(tmp_path / "wt")
    (wt / "uncommitted.txt").write_text("x")
    audit = _ledger(tmp_path / "audit", [_stale("lane-old", str(wt))])
    out = check_git_main_write(
        "git commit -m x", audit_dir=audit, session_id="sess-me", workdir=str(repo)
    )
    assert out is not None
    assert out["stale_lanes"] == []


def test_stale_lane_merged_head_reclaimed(tmp_path):
    repo = _git_repo(tmp_path / "repo", "main")
    head = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    audit = _ledger(
        tmp_path / "audit", [_stale("lane-merged", "/nonexistent/wt", head_sha=head)]
    )
    assert (
        check_git_main_write(
            "git commit -m x", audit_dir=audit, session_id="sess-me", workdir=str(repo)
        )
        is None
    )


def test_stale_lane_unverifiable_still_blocks(tmp_path):
    """闲置够久但既未合并、worktree 也不可判定 → 保守按 live（fail-closed）。"""
    repo = _git_repo(tmp_path / "repo", "main")
    audit = _ledger(
        tmp_path / "audit",
        [_stale("lane-unknown", "/nonexistent/wt", head_sha="0" * 40)],
    )
    assert (
        check_git_main_write(
            "git commit -m x", audit_dir=audit, session_id="sess-me", workdir=str(repo)
        )
        is not None
    )


def test_fresh_lane_never_reclaimed(tmp_path):
    repo = _git_repo(tmp_path / "repo", "main")
    wt = _clean_worktree(tmp_path / "wt")
    row = _stale("lane-fresh", str(wt))
    row["last_activity"] = _iso_ago(0.5)
    audit = _ledger(tmp_path / "audit", [row])
    assert (
        check_git_main_write(
            "git commit -m x", audit_dir=audit, session_id="sess-me", workdir=str(repo)
        )
        is not None
    )


def test_relative_lane_worktree_resolves_against_main_repo(tmp_path):
    """相对 worktree 路径以主仓库根为基准——命令在子 worktree 执行也判得准。"""
    repo = _git_repo(tmp_path / "repo", "main")
    other = repo / ".worktrees" / "wt-other"
    subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "worktree",
            "add",
            "-q",
            str(other),
            "-b",
            "feat/other",
        ],
        check=True,
    )
    audit = _ledger(tmp_path / "audit", [_stale("lane-old", ".worktrees/wt-other")])
    verdict = check_git_main_write(
        "git push origin main", audit_dir=audit, session_id="me", workdir=str(other)
    )
    assert verdict is None


def _bare_remote(tmp_path: Path, repo: Path) -> Path:
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "clone", "-q", "--bare", str(repo), str(bare)], check=True)
    return bare


def test_push_non_fast_forward_denied(tmp_path):
    repo = _git_repo(tmp_path / "repo", "main")
    bare = _bare_remote(tmp_path, repo)
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", str(bare), str(clone)], check=True)
    subprocess.run(["git", "-C", str(clone), "config", "user.email", "t@t"], check=True)
    subprocess.run(["git", "-C", str(clone), "config", "user.name", "t"], check=True)
    (clone / "b.txt").write_text("y")
    subprocess.run(["git", "-C", str(clone), "add", "."], check=True)
    subprocess.run(["git", "-C", str(clone), "commit", "-qm", "ahead"], check=True)
    subprocess.run(["git", "-C", str(clone), "push", "-q", "origin", "main"], check=True)
    audit = _ledger(tmp_path / "audit", [_lane("l1", "active", "other")])
    out = check_git_main_write(
        f"git push {bare} main", audit_dir=audit, session_id="me", workdir=str(repo)
    )
    assert out is not None
    assert out["reason_code"] == "main_push_not_fast_forward"


def test_push_fast_forward_allowed(tmp_path):
    repo = _git_repo(tmp_path / "repo", "main")
    bare = _bare_remote(tmp_path, repo)
    (repo / "b.txt").write_text("y")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", "local-ahead"], check=True)
    audit = _ledger(tmp_path / "audit", [_lane("l1", "active", "other")])
    assert (
        check_git_main_write(
            f"git push {bare} main", audit_dir=audit, session_id="me", workdir=str(repo)
        )
        is None
    )


def test_push_unreachable_remote_fail_open(tmp_path):
    repo = _git_repo(tmp_path / "repo", "main")
    audit = _ledger(tmp_path / "audit", [_lane("l1", "active", "other")])
    assert (
        check_git_main_write(
            "git push no-such-remote-xyz main",
            audit_dir=audit,
            session_id="me",
            workdir=str(repo),
        )
        is None
    )


def test_git_dash_c_commit_uses_target_repo_branch(tmp_path):
    """从 feature worktree 用 `git -C <main>` 提交，也必须按 main 判定（防改道）。"""
    main = _git_repo(tmp_path / "main", "main")
    feat = tmp_path / "feat"
    subprocess.run(
        ["git", "-C", str(main), "worktree", "add", "-q", "-b", "feat/x", str(feat)],
        check=True,
    )
    audit = _ledger(tmp_path / "audit", [_lane("l1", "open", "other")])
    out = check_git_main_write(
        f"git -C {main} commit -m x",
        audit_dir=audit,
        session_id="me",
        workdir=str(feat),
    )
    assert out is not None and out["operation"] == "commit"


def test_git_dash_c_feature_branch_still_allowed(tmp_path):
    """`git -C <feature worktree>` 提交不误伤（判定跟随 -C，而非命令 workdir）。"""
    main = _git_repo(tmp_path / "main", "main")
    feat = tmp_path / "feat"
    subprocess.run(
        ["git", "-C", str(main), "worktree", "add", "-q", "-b", "feat/x", str(feat)],
        check=True,
    )
    audit = _ledger(tmp_path / "audit", [_lane("l1", "open", "other")])
    assert (
        check_git_main_write(
            f"git -C {feat} commit -m x",
            audit_dir=audit,
            session_id="me",
            workdir=str(main),
        )
        is None
    )


def test_git_dash_c_chained_relative_segment(tmp_path):
    """P1（R4）：`git -C A -C repo` 后段相对前段链式解析，不得只看最后一段。"""
    host = tmp_path / "host"
    host.mkdir(parents=True, exist_ok=True)
    _git_repo(host / "repo", "main")
    other = _git_repo(tmp_path / "other", "main")
    subprocess.run(
        ["git", "-C", str(other), "checkout", "-q", "-b", "feat/x"], check=True
    )
    audit = _ledger(tmp_path / "audit", [_lane("l1", "open", "other")])
    out = check_git_main_write(
        f"git -C {host} -C repo commit -m x",
        audit_dir=audit,
        session_id="me",
        workdir=str(other),
    )
    assert out is not None and out["reason_code"] == "main_commit_other_lane"


# --- 审查 R2/R4（P1）回归：push 跟随 -C、-C 链式解析、浅克隆不误拒 ---


def test_git_dash_c_push_non_ff_checked_on_target_repo(tmp_path):
    """P1-1：`git -C <main> push` 的快进校验必须基于 -C 目标仓库。"""
    repo = _git_repo(tmp_path / "repo", "main")
    bare = _bare_remote(tmp_path, repo)
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", str(bare), str(clone)], check=True)
    subprocess.run(["git", "-C", str(clone), "config", "user.email", "t@t"], check=True)
    subprocess.run(["git", "-C", str(clone), "config", "user.name", "t"], check=True)
    (clone / "b.txt").write_text("y")
    subprocess.run(["git", "-C", str(clone), "add", "."], check=True)
    subprocess.run(["git", "-C", str(clone), "commit", "-qm", "ahead"], check=True)
    subprocess.run(["git", "-C", str(clone), "push", "-q", "origin", "main"], check=True)
    audit = _ledger(tmp_path / "audit", [_lane("l1", "active", "other")])
    # ambient workdir 必须是**独立对象库**的 clone：linked worktree 与 repo 共享
    # 对象库，旧实现（用 ambient workdir）也会判非快进，测试将失去判别力。
    out = check_git_main_write(
        f"git -C {repo} push {bare} main",
        audit_dir=audit,
        session_id="me",
        workdir=str(clone),
    )
    assert out is not None and "非快进" in out.get("detail", "")


def test_shallow_clone_missing_object_not_denied(tmp_path):
    """P1-2：浅克隆里远端对象本地缺失不能证明非快进 → 放行（无法判定）。"""
    repo = _git_repo(tmp_path / "repo", "main")
    bare = _bare_remote(tmp_path, repo)
    shallow = tmp_path / "shallow"
    subprocess.run(
        ["git", "clone", "-q", "--depth", "1", f"file://{bare}", str(shallow)],
        check=True,
    )
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", str(bare), str(clone)], check=True)
    subprocess.run(["git", "-C", str(clone), "config", "user.email", "t@t"], check=True)
    subprocess.run(["git", "-C", str(clone), "config", "user.name", "t"], check=True)
    (clone / "c.txt").write_text("z")
    subprocess.run(["git", "-C", str(clone), "add", "."], check=True)
    subprocess.run(["git", "-C", str(clone), "commit", "-qm", "ahead2"], check=True)
    subprocess.run(["git", "-C", str(clone), "push", "-q", "origin", "main"], check=True)
    audit = _ledger(tmp_path / "audit", [_lane("l1", "active", "other")])
    assert (
        check_git_main_write(
            f"git push {bare} main",
            audit_dir=audit,
            session_id="me",
            workdir=str(shallow),
        )
        is None
    )


def test_stale_reclaim_disabled_when_ttl_non_positive(tmp_path, monkeypatch):
    """TTL<=0 关闭回收：旧的干净 lane 仍然挡（保守闩）。"""
    monkeypatch.setattr(guard_module, "STALE_AFTER_S", 0)
    repo = _git_repo(tmp_path / "repo", "main")
    wt = _clean_worktree(tmp_path / "wt")
    audit = _ledger(tmp_path / "audit", [_stale("lane-old", str(wt))])
    assert (
        check_git_main_write(
            "git commit -m x", audit_dir=audit, session_id="me", workdir=str(repo)
        )
        is not None
    )


def test_stale_lane_created_at_fallback(tmp_path):
    """P2-4：缺 last_activity 时按 created_at 计算闲置时长。"""
    repo = _git_repo(tmp_path / "repo", "main")
    wt = _clean_worktree(tmp_path / "wt")
    row = _stale("lane-old", str(wt))
    row.pop("last_activity")
    row["created_at"] = _iso_ago(10)
    audit = _ledger(tmp_path / "audit", [row])
    assert (
        check_git_main_write(
            "git commit -m x", audit_dir=audit, session_id="me", workdir=str(repo)
        )
        is None
    )


def test_push_src_only_head_on_main_detected(tmp_path):
    """R6：`git push origin HEAD`（main 工作树）就是在推 main，不能漏判。"""
    repo = _git_repo(tmp_path / "repo", "main")
    audit = _ledger(tmp_path / "audit", [_lane("lane-m", "verifying", "sess-other")])
    for cmd in ("git push origin HEAD", "git push origin @"):
        out = check_git_main_write(
            cmd, audit_dir=audit, session_id="me", workdir=str(repo)
        )
        assert out is not None and out["reason_code"] == "main_push_closing_lane", cmd


def test_push_option_value_not_taken_as_remote(tmp_path):
    """R6：`-o ci.skip` 的值是数据，不能顶替 remote（否则快进校验被 fail-open 绕过）。"""
    repo = _git_repo(tmp_path / "repo", "main")
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "clone", "-q", "--bare", str(repo), str(bare)], check=True)
    ahead = tmp_path / "ahead"
    subprocess.run(["git", "clone", "-q", str(bare), str(ahead)], check=True)
    for key, val in (("user.email", "t@t"), ("user.name", "t")):
        subprocess.run(["git", "-C", str(ahead), "config", key, val], check=True)
    (ahead / "b.txt").write_text("y")
    subprocess.run(["git", "-C", str(ahead), "add", "."], check=True)
    subprocess.run(["git", "-C", str(ahead), "commit", "-qm", "ahead"], check=True)
    subprocess.run(
        ["git", "-C", str(ahead), "push", "-q", "origin", "HEAD:main"], check=True
    )
    audit = _ledger(tmp_path / "audit", [_lane("lane-o", "active", "sess-other")])
    out = check_git_main_write(
        f"git push -o ci.skip {bare} main",
        audit_dir=audit,
        session_id="me",
        workdir=str(repo),
    )
    assert out is not None and out["reason_code"] == "main_push_not_fast_forward"


def test_push_wildcard_refspec_widened(tmp_path):
    """R6：通配 dst 可能写到 main → 按 --all 宽判据（open lane 也拦）。"""
    repo = _git_repo(tmp_path / "repo", "main")
    audit = _ledger(tmp_path / "audit", [_lane("lane-w", "active", "sess-other")])
    out = check_git_main_write(
        "git push origin refs/heads/*:refs/heads/*",
        audit_dir=audit,
        session_id="me",
        workdir=str(repo),
    )
    assert out is not None and out["reason_code"] == "main_push_all_other_lane"


# --- R9（P1 修复）：`--repo` 不建模 → fail-closed 拒绝 ---


def test_push_repo_option_denied_as_unmodeled(tmp_path):
    """`git push --repo <url> main`：远端不在位置参数里 → 不猜语义，直接拒绝。"""
    repo = _git_repo(tmp_path / "repo", "feat/me")
    audit = _ledger(tmp_path / "audit", [_lane("lane-r", "merging", "sess-other")])
    out = check_git_main_write(
        "git push --repo origin main",
        audit_dir=audit,
        session_id="me",
        workdir=str(repo),
    )
    assert out is not None and out["reason_code"] == "main_push_repo_option_unmodeled"


def test_push_repo_equals_form_denied_as_unmodeled(tmp_path):
    """内联 `--repo=<url>` 同样不建模。"""
    repo = _git_repo(tmp_path / "repo", "feat/me")
    audit = _ledger(tmp_path / "audit", [_lane("lane-r2", "verifying", "sess-other")])
    out = check_git_main_write(
        "git push --repo=origin refs/heads/main:refs/heads/main",
        audit_dir=audit,
        session_id="me",
        workdir=str(repo),
    )
    assert out is not None and out["reason_code"] == "main_push_repo_option_unmodeled"


def test_push_repo_option_denied_even_for_feature_refspec(tmp_path):
    """fail-closed 的代价：推特性分支也用 --repo 时一并拒绝（可改写为 <remote> <refspec>）。"""
    repo = _git_repo(tmp_path / "repo", "feat/me")
    audit = _ledger(tmp_path / "audit", [_lane("lane-r3", "merging", "sess-other")])
    out = check_git_main_write(
        "git push --repo origin feat/me",
        audit_dir=audit,
        session_id="me",
        workdir=str(repo),
    )
    assert out is not None and out["reason_code"] == "main_push_repo_option_unmodeled"


def test_push_repo_option_allowed_without_other_lanes(tmp_path):
    """没有任何他人 lane 时闸本就不拦，--repo 也不例外。"""
    repo = _git_repo(tmp_path / "repo", "feat/me")
    audit = _ledger(tmp_path / "audit", [])
    assert (
        check_git_main_write(
            "git push --repo origin main",
            audit_dir=audit,
            session_id="me",
            workdir=str(repo),
        )
        is None
    )


def test_push_option_value_named_repo_not_taken_as_option(tmp_path):
    """`-o --repo` 里的 --repo 是 -o 的值，不能被当"远端由选项给出"（否则误拒/误放）。"""
    repo = _git_repo(tmp_path / "repo", "main")  # 当前分支 main；无 refspec 按当前分支判
    audit = _ledger(tmp_path / "audit", [_lane("lane-r4", "merging", "sess-other")])
    out = check_git_main_write(
        "git push origin -o --repo",
        audit_dir=audit,
        session_id="me",
        workdir=str(repo),
    )
    assert out is not None and out["reason_code"] == "main_push_closing_lane"


def test_push_is_non_ff_refuses_option_like_remote(tmp_path):
    """防御：远端名以 `-` 开头时不喂给 ls-remote，按非快进拒绝。"""
    repo = _git_repo(tmp_path / "repo", "main")
    assert guard_module._push_is_non_ff("main", "--upload-pack=x", str(repo)) is True


# --- 2026-11-09 P2 残留处置：删除 refspec / src 非快进 / naive 时间 / --git-dir ---


def test_push_src_name_maps_refspec_left_side():
    """P2-2 基础：src 取 refspec 左端；`:` 空 src 与 `--delete` 标记为删除（""）。"""
    assert guard_module._push_src_name(["origin", "feat/x:main"], "main") == "feat/x"
    assert guard_module._push_src_name(["origin", ":main"], "main") == ""
    assert guard_module._push_src_name(["origin", "main"], "main") == "main"
    assert guard_module._push_src_name(["origin", "--delete", "main"], "main") == ""


def test_push_delete_refspec_main_denied_with_other_lane(tmp_path):
    """P2-1：`:main` 是删除远端 main，不能因"远端与本地 main 相同=快进"而放行。"""
    repo = _git_repo(tmp_path / "repo", "main")
    audit = _ledger(tmp_path / "audit", [_lane("l1", "active", "other")])
    out = check_git_main_write(
        "git push origin :main", audit_dir=audit, session_id="me", workdir=str(repo)
    )
    assert out is not None
    assert out["reason_code"] == "main_push_delete_other_lane"


def test_push_delete_flag_main_denied_with_other_lane(tmp_path):
    """P2-1：`--delete main` 与 `:main` 同义，同样按宽判据拦。"""
    repo = _git_repo(tmp_path / "repo", "main")
    audit = _ledger(tmp_path / "audit", [_lane("l1", "open", "other")])
    out = check_git_main_write(
        "git push --delete origin main",
        audit_dir=audit,
        session_id="me",
        workdir=str(repo),
    )
    assert out is not None
    assert out["reason_code"] == "main_push_delete_other_lane"


def test_push_delete_feature_branch_not_blocked(tmp_path):
    """P2-1 反向：删非 main 分支不误伤。"""
    repo = _git_repo(tmp_path / "repo", "main")
    audit = _ledger(tmp_path / "audit", [_lane("l1", "active", "other")])
    assert (
        check_git_main_write(
            "git push origin :feat/x",
            audit_dir=audit,
            session_id="me",
            workdir=str(repo),
        )
        is None
    )


def test_push_delete_main_allowed_without_other_lane(tmp_path):
    """P2-1 边界：无他人 live lane 时本闸不拦（纪律与 commit 一致）。"""
    repo = _git_repo(tmp_path / "repo", "main")
    audit = _ledger(tmp_path / "audit", [])
    assert (
        check_git_main_write(
            "git push origin :main", audit_dir=audit, session_id="me", workdir=str(repo)
        )
        is None
    )


def test_push_src_branch_used_for_non_ff_check(tmp_path):
    """P2-2：`feat:main` 的快进判定用被推 src（feat），不是本地 main。

    构造：远端 main 已前进到 C2，本地 main 仍停在 C1，feat 指向 C3（C2 的后继）。
    `git push <bare> feat:main` 实际是快进；旧实现用本地 main=C1 比对会误判
    非快进而拒绝。
    """
    repo = _git_repo(tmp_path / "repo", "main")
    bare = _bare_remote(tmp_path, repo)
    other = tmp_path / "other"
    subprocess.run(["git", "clone", "-q", str(bare), str(other)], check=True)
    subprocess.run(["git", "-C", str(other), "config", "user.email", "t@t"], check=True)
    subprocess.run(["git", "-C", str(other), "config", "user.name", "t"], check=True)
    (other / "b.txt").write_text("y")
    subprocess.run(["git", "-C", str(other), "add", "."], check=True)
    subprocess.run(["git", "-C", str(other), "commit", "-qm", "ahead"], check=True)
    subprocess.run(["git", "-C", str(other), "push", "-q", "origin", "main"], check=True)
    subprocess.run(["git", "-C", str(repo), "fetch", "-q", str(bare), "main"], check=True)
    subprocess.run(["git", "-C", str(repo), "branch", "feat", "FETCH_HEAD"], check=True)
    subprocess.run(["git", "-C", str(repo), "checkout", "-q", "feat"], check=True)
    (repo / "c.txt").write_text("z")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", "feat-ahead"], check=True)
    audit = _ledger(tmp_path / "audit", [_lane("l1", "active", "other")])
    assert (
        check_git_main_write(
            f"git push {bare} feat:main",
            audit_dir=audit,
            session_id="me",
            workdir=str(repo),
        )
        is None
    )


def test_naive_last_activity_not_reclaimed(tmp_path):
    """P2-3：naive 时间戳时区不可判定 → 不参与回收（按 live 挡）。

    旧实现按本地时区补 tzinfo：写入"10 小时前的 naive 本地时间"会被算成
    闲置 10h > TTL 且 worktree 干净 → 回收放行；新实现必须仍拦。
    """
    repo = _git_repo(tmp_path / "repo", "main")
    wt = _clean_worktree(tmp_path / "wt")
    naive_old = (datetime.now() - timedelta(hours=10)).isoformat(timespec="seconds")
    audit = _ledger(
        tmp_path / "audit",
        [
            {
                **_lane("lane-naive", "verifying", "sess-other"),
                "worktree": str(wt),
                "last_activity": naive_old,
            }
        ],
    )
    out = check_git_main_write(
        "git push origin main", audit_dir=audit, session_id="me", workdir=str(repo)
    )
    assert out is not None
    assert out["stale_lanes"] == []


def test_git_dir_option_fail_closed_for_commit(tmp_path):
    """P2-4：`--git-dir/--work-tree` 重定向仓库 → 目标不明，保守当 main。

    旧实现直接跳过这两个选项，按命令 workdir 的 feat 分支判 → 放行。
    """
    main = _git_repo(tmp_path / "main", "main")
    feat = tmp_path / "feat"
    subprocess.run(
        ["git", "-C", str(main), "worktree", "add", "-q", "-b", "feat/x", str(feat)],
        check=True,
    )
    audit = _ledger(tmp_path / "audit", [_lane("l1", "open", "other")])
    out = check_git_main_write(
        f"git --git-dir={main}/.git --work-tree={main} commit -m x",
        audit_dir=audit,
        session_id="me",
        workdir=str(feat),
    )
    assert out is not None and out["operation"] == "commit"


def test_git_dir_option_readonly_command_ignored(tmp_path):
    """P2-4 反向：非 commit/push 的 --git-dir 命令不误伤。"""
    main = _git_repo(tmp_path / "main", "main")
    audit = _ledger(tmp_path / "audit", [_lane("l1", "open", "other")])
    assert (
        check_git_main_write(
            f"git --git-dir={main}/.git status",
            audit_dir=audit,
            session_id="me",
            workdir=str(main),
        )
        is None
    )


def test_git_dir_option_allowed_without_other_lane(tmp_path):
    """P2-4 边界：无他人 lane 时保守判定不生效。"""
    main = _git_repo(tmp_path / "main", "main")
    audit = _ledger(tmp_path / "audit", [])
    assert (
        check_git_main_write(
            f"git --git-dir={main}/.git commit -m x",
            audit_dir=audit,
            session_id="me",
            workdir=str(main),
        )
        is None
    )


def test_git_dir_env_prefix_fail_closed(tmp_path):
    """P2-4 补充：`GIT_DIR=` 环境前缀同样重定向仓库 → 保守当 main。"""
    main = _git_repo(tmp_path / "main", "main")
    feat = tmp_path / "feat"
    subprocess.run(
        ["git", "-C", str(main), "worktree", "add", "-q", "-b", "feat/y", str(feat)],
        check=True,
    )
    audit = _ledger(tmp_path / "audit", [_lane("l1", "open", "other")])
    out = check_git_main_write(
        f"GIT_DIR={main}/.git git commit -m x",
        audit_dir=audit,
        session_id="me",
        workdir=str(feat),
    )
    assert out is not None and out["operation"] == "commit"


def test_git_dir_env_prefix_via_env_command(tmp_path):
    """P2-4 补充：`env GIT_DIR=... git ...` 也识别（紧邻赋值链回溯）。"""
    main = _git_repo(tmp_path / "main", "main")
    feat = tmp_path / "feat"
    subprocess.run(
        ["git", "-C", str(main), "worktree", "add", "-q", "-b", "feat/z", str(feat)],
        check=True,
    )
    audit = _ledger(tmp_path / "audit", [_lane("l1", "open", "other")])
    out = check_git_main_write(
        f"env GIT_DIR={main}/.git git commit -m x",
        audit_dir=audit,
        session_id="me",
        workdir=str(feat),
    )
    assert out is not None and out["operation"] == "commit"


# --- EVO-20261109-b1dad92e P1: 收口截止只豁免 push ---
def _closing_lane(lane_id: str, status: str, owner: str, minutes_ago: float) -> dict:
    ts = (datetime.now(UTC) - timedelta(minutes=minutes_ago)).isoformat()
    row = _lane(lane_id, status, owner)
    row["closing_since"] = ts
    row["last_activity"] = ts
    return row


def test_push_closing_lane_within_deadline_blocks(tmp_path):
    repo = _git_repo(tmp_path / "repo", "main")
    audit = _ledger(
        tmp_path / "audit", [_closing_lane("lane-close", "verifying", "other", 29)]
    )
    out = check_git_main_write(
        "git push origin main", audit_dir=audit, session_id="me", workdir=str(repo)
    )
    assert out is not None
    assert out["reason_code"] == "main_push_closing_lane"


def test_push_closing_lane_past_deadline_reclaimed(tmp_path):
    repo = _git_repo(tmp_path / "repo", "main")
    audit = _ledger(
        tmp_path / "audit", [_closing_lane("lane-close", "verifying", "other", 31)]
    )
    out = check_git_main_write(
        "git push origin main", audit_dir=audit, session_id="me", workdir=str(repo)
    )
    assert out is None


def test_commit_closing_lane_past_deadline_still_blocks(tmp_path):
    repo = _git_repo(tmp_path / "repo", "main")
    audit = _ledger(
        tmp_path / "audit", [_closing_lane("lane-close", "verifying", "other", 31)]
    )
    out = check_git_main_write(
        "git commit -m x", audit_dir=audit, session_id="me", workdir=str(repo)
    )
    assert out is not None
    assert out["reason_code"] == "main_commit_other_lane"


def test_push_closing_deadline_disabled(tmp_path, monkeypatch):
    monkeypatch.setattr(guard_module, "CLOSING_BLOCK_MAX_S", 0)
    repo = _git_repo(tmp_path / "repo", "main")
    audit = _ledger(
        tmp_path / "audit", [_closing_lane("lane-close", "verifying", "other", 31)]
    )
    out = check_git_main_write(
        "git push origin main", audit_dir=audit, session_id="me", workdir=str(repo)
    )
    assert out is not None


def test_push_naive_closing_since_fail_closed(tmp_path):
    repo = _git_repo(tmp_path / "repo", "main")
    row = _closing_lane("lane-close", "verifying", "other", 31)
    row["closing_since"] = "2026-11-09T12:00:00"  # naive → 无法判定 → 仍挡
    audit = _ledger(tmp_path / "audit", [row])
    out = check_git_main_write(
        "git push origin main", audit_dir=audit, session_id="me", workdir=str(repo)
    )
    assert out is not None
    assert out["reason_code"] == "main_push_closing_lane"


# --- EVO-20261109-b1dad92e P3: docs/回执窄通道 ---
def test_commit_docs_receipts_allowed_with_other_live_lane(tmp_path):
    repo = _git_repo(tmp_path / "repo", "main")
    audit = _ledger(tmp_path / "audit", [_lane("lane-a", "active", "other")])
    out = check_git_main_write(
        "git commit -m 'receipt' -- docs/governance/receipts/x.md",
        audit_dir=audit,
        session_id="me",
        workdir=str(repo),
    )
    assert out is None


def test_commit_docs_plus_code_paths_blocked(tmp_path):
    repo = _git_repo(tmp_path / "repo", "main")
    audit = _ledger(tmp_path / "audit", [_lane("lane-a", "active", "other")])
    out = check_git_main_write(
        "git commit -m x -- docs/governance/receipts/x.md src/app.py",
        audit_dir=audit,
        session_id="me",
        workdir=str(repo),
    )
    assert out is not None and out["reason_code"] == "main_commit_other_lane"


def test_commit_without_pathspec_still_blocked(tmp_path):
    repo = _git_repo(tmp_path / "repo", "main")
    audit = _ledger(tmp_path / "audit", [_lane("lane-a", "active", "other")])
    out = check_git_main_write(
        "git commit -m x", audit_dir=audit, session_id="me", workdir=str(repo)
    )
    assert out is not None and out["reason_code"] == "main_commit_other_lane"


def test_commit_docs_parent_traversal_blocked(tmp_path):
    repo = _git_repo(tmp_path / "repo", "main")
    audit = _ledger(tmp_path / "audit", [_lane("lane-a", "active", "other")])
    out = check_git_main_write(
        "git commit -m x -- docs/../src/app.py",
        audit_dir=audit,
        session_id="me",
        workdir=str(repo),
    )
    assert out is not None and out["reason_code"] == "main_commit_other_lane"


def test_commit_docs_with_all_flag_blocked(tmp_path):
    repo = _git_repo(tmp_path / "repo", "main")
    audit = _ledger(tmp_path / "audit", [_lane("lane-a", "active", "other")])
    out = check_git_main_write(
        "git commit -am x -- docs/governance/receipts/x.md",
        audit_dir=audit,
        session_id="me",
        workdir=str(repo),
    )
    assert out is not None and out["reason_code"] == "main_commit_other_lane"


# --- EVO-20261109-b1dad92e P2: push 只读预检 ---
def test_push_lane_block_detects_closing_lane(tmp_path):
    repo = _git_repo(tmp_path / "repo", "main")
    audit = _ledger(tmp_path / "audit", [_lane("lane-m", "verifying", "other")])
    out = check_push_lane_block(
        "git push origin main", audit_dir=audit, session_id="me", workdir=str(repo)
    )
    assert out is not None and out["reason_code"] == "main_push_closing_lane"


def test_push_lane_block_ignores_open_lane(tmp_path):
    repo = _git_repo(tmp_path / "repo", "main")
    audit = _ledger(tmp_path / "audit", [_lane("lane-o", "open", "other")])
    out = check_push_lane_block(
        "git push origin main", audit_dir=audit, session_id="me", workdir=str(repo)
    )
    assert out is None


def test_push_lane_block_ignores_non_push(tmp_path):
    repo = _git_repo(tmp_path / "repo", "main")
    audit = _ledger(tmp_path / "audit", [_lane("lane-m", "verifying", "other")])
    out = check_push_lane_block(
        "git commit -m x", audit_dir=audit, session_id="me", workdir=str(repo)
    )
    assert out is None


# --- 审查残余①⑤（2026-11-09 收口）：docs/ 收紧为回执/证据前缀 + pathspec 按 cwd 归一 ---
def test_commit_behavioral_doc_no_longer_exempt(tmp_path):
    repo = _git_repo(tmp_path / "repo", "main")
    audit = _ledger(tmp_path / "audit", [_lane("lane-a", "active", "other")])
    out = check_git_main_write(
        "git commit -m x -- docs/ai_rules.md",
        audit_dir=audit,
        session_id="me",
        workdir=str(repo),
    )
    assert out is not None and out["reason_code"] == "main_commit_other_lane"


def test_commit_evidence_prefixes_allowed(tmp_path):
    repo = _git_repo(tmp_path / "repo", "main")
    audit = _ledger(tmp_path / "audit", [_lane("lane-a", "active", "other")])
    for path in ("docs/governance/review-receipts/x.md", "docs/verification/verify-x.md"):
        out = check_git_main_write(
            f"git commit -m x -- {path}",
            audit_dir=audit,
            session_id="me",
            workdir=str(repo),
        )
        assert out is None, path


def test_commit_receipts_relative_from_docs_subdir_allowed(tmp_path):
    # 残余⑤：pathspec 按 git 命令 cwd 归一——从 docs/ 子目录发起的相对路径，
    # 实际落点仍是回执路径，应走窄通道
    repo = _git_repo(tmp_path / "repo", "main")
    (repo / "docs").mkdir()
    audit = _ledger(tmp_path / "audit", [_lane("lane-a", "active", "other")])
    out = check_git_main_write(
        "git commit -m x -- governance/receipts/x.md",
        audit_dir=audit,
        session_id="me",
        workdir=str(repo / "docs"),
    )
    assert out is None


def test_commit_code_relative_from_subdir_still_blocked(tmp_path):
    repo = _git_repo(tmp_path / "repo", "main")
    (repo / "src").mkdir()
    audit = _ledger(tmp_path / "audit", [_lane("lane-a", "active", "other")])
    out = check_git_main_write(
        "git commit -m x -- app.py",
        audit_dir=audit,
        session_id="me",
        workdir=str(repo / "src"),
    )
    assert out is not None and out["reason_code"] == "main_commit_other_lane"


def test_commit_behavioral_doc_from_docs_subdir_blocked(tmp_path):
    # cwd 归一后落点是行为性文档（docs/ai_rules.md）→ 不在证据前缀，仍按宽判据
    repo = _git_repo(tmp_path / "repo", "main")
    (repo / "docs").mkdir()
    audit = _ledger(tmp_path / "audit", [_lane("lane-a", "active", "other")])
    out = check_git_main_write(
        "git commit -m x -- ai_rules.md",
        audit_dir=audit,
        session_id="me",
        workdir=str(repo / "docs"),
    )
    assert out is not None and out["reason_code"] == "main_commit_other_lane"


def test_resolve_commit_paths_helper(tmp_path):
    repo = tmp_path / "repo"
    assert guard_module._resolve_commit_paths(
        ["governance/receipts/x.md"], str(repo / "docs"), str(repo)
    ) == ["docs/governance/receipts/x.md"]
    assert guard_module._resolve_commit_paths(["x.py"], str(repo), str(repo)) == ["x.py"]
    assert guard_module._resolve_commit_paths(["x.py"], None, str(repo)) is None
    assert guard_module._resolve_commit_paths(["x.py"], str(repo), None) is None
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    assert guard_module._resolve_commit_paths(["x.py"], str(outside), str(repo)) is None


# --- EVO-20261119-0fa86cab：shell 层 cd 链跟随 + token 化收紧（RULE-AI-35 双向实测） ---


def test_git_verbs_cd_chain_target_resolved(tmp_path):
    wt = tmp_path / "wt"
    wt.mkdir()
    verbs = guard_module._git_verbs(f"cd {wt} && git commit -m x", None)
    assert verbs == [("commit", ["-m", "x"], str(wt))]


def test_git_verbs_glued_operator_verb_not_lost(tmp_path):
    """粘写 `cd wt&&git commit` 曾使 git 动词整体逃过判定（既有旁路）→ 现应识别。"""
    wt = tmp_path / "wt"
    wt.mkdir()
    verbs = guard_module._git_verbs(f"cd {wt}&&git commit -m x", None)
    assert verbs and verbs[0][0] == "commit" and verbs[0][2] == str(wt)


def test_git_verbs_semicolon_glued_verb_not_lost(tmp_path):
    wt = tmp_path / "wt"
    wt.mkdir()
    verbs = guard_module._git_verbs(f"cd {wt};git commit -m y", None)
    assert verbs and verbs[0][0] == "commit" and verbs[0][2] == str(wt)


def test_git_verbs_cd_unknown_var_target_unknown():
    assert guard_module._git_verbs("cd $WT && git commit -m x", "/tmp") == [
        ("commit", ["-m", "x"], "")
    ]


def test_git_verbs_pipe_subshell_target_unknown(tmp_path):
    wt = tmp_path / "wt"
    wt.mkdir()
    assert guard_module._git_verbs(f"cd {wt} | git commit -m x", str(wt)) == [
        ("commit", ["-m", "x"], "")
    ]


def test_git_verbs_no_cd_keeps_workdir_fallback():
    assert guard_module._git_verbs("git commit -m x", "/tmp/repo") == [
        ("commit", ["-m", "x"], "/tmp/repo")
    ]
    assert guard_module._git_verbs("git commit -m x", None) == [
        ("commit", ["-m", "x"], None)
    ]


def test_git_verbs_cd_then_relative_dash_c_chains_from_cd(tmp_path):
    """cd 落点作为后续 `git -C` 相对段的基准（而非 workdir 参数）。"""
    repo = _git_repo(tmp_path / "repo", "main")
    wt = _git_repo(tmp_path / "repo" / "nest" / "wt", "feat/x")
    verbs = guard_module._git_verbs(f"cd {wt} && git -C ../.. commit -m x", None)
    assert verbs and verbs[0][0] == "commit"
    target = verbs[0][2]
    assert target is not None
    assert Path(target).resolve() == repo  # -C ../.. 落回 main 仓


def test_resolve_shell_cd_rules(tmp_path):
    base = tmp_path / "base"
    base.mkdir()
    sub = base / "sub"
    sub.mkdir()  # cd 存在性校验（ecc9877d2e93 P1-1）：相对落点也必须真实存在
    f = guard_module._resolve_shell_cd
    assert f(None, str(base), None) == str(base)
    assert f(None, "sub", str(base)) == str(sub)
    assert f(str(base), "sub", None) == str(sub)
    assert f(None, "$VAR", str(base)) == ""
    assert f(None, "-", str(base)) == ""
    assert f(None, "sub", None) == ""
    assert f("", "sub", str(base)) == ""
    assert f(None, "~nosuchuser12345", str(base)) == ""  # expanduser 未解析 → 未知
    assert f(None, "~", str(base)) == str(Path("~").expanduser())
    # 新增规则断言（P1-1）：目标不存在/非目录 → ""（cd 失败停留原处 → 未知）
    assert f(None, str(tmp_path / "nope"), str(base)) == ""
    assert f(None, "sub", "/tmp/lfl-nonexistent-base-zz") == ""


def test_git_verbs_cd_extra_operand_keeps_cwd(tmp_path):
    """bash 对 cd 多操作数报错且 cwd 不变（4289cf3401e0 P1-1）→ 不跟随字面目标。"""
    wt = tmp_path / "wt"
    wt.mkdir()
    other = tmp_path / "other"
    other.mkdir()
    verbs = guard_module._git_verbs(
        f"cd {wt} {other} && git commit -m x", "/tmp/main"
    )
    assert verbs == [("commit", ["-m", "x"], "/tmp/main")]


def test_git_verbs_args_stop_at_redirection(tmp_path):
    """动词参数切片在重定向算子处截断（4289cf3401e0 P2-2）。"""
    log = tmp_path / "log"
    verbs = guard_module._git_verbs(f"git commit -m x > {log}", "/tmp/main")
    assert verbs == [("commit", ["-m", "x"], "/tmp/main")]


def test_git_verbs_redirect_after_cd_does_not_break_cd(tmp_path):
    """cd 目标后的重定向不是第二操作数：cd 成功跟踪（61bbdabfee9d P1-1）。"""
    wt = tmp_path / "wt"
    wt.mkdir()
    log = tmp_path / "log"
    verbs = guard_module._git_verbs(f"cd {wt} > {log} && git commit -m x", "/tmp/main")
    assert verbs == [("commit", ["-m", "x"], str(wt))]


def test_allow_commit_after_cd_into_branch_repo(tmp_path):
    """修复目标：无 workdir 参数 + `cd <feat 分支仓> && git commit` → 放行。"""
    wt = _git_repo(tmp_path / "wt", "feat/issue73")
    audit = _ledger(tmp_path / "audit", [_lane("lane-a", "active", "sess-other")])
    out = check_git_main_write(
        f"cd {wt} && git commit -m x",
        audit_dir=audit,
        session_id="sess-me",
        workdir=None,
    )
    assert out is None


def test_block_commit_after_cd_into_main_repo(tmp_path):
    """RULE-AI-35 应拦输入：cd 链落点在 main 仓 → 仍拒绝。"""
    repo = _git_repo(tmp_path / "repo", "main")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    audit = _ledger(tmp_path / "audit", [_lane("lane-a", "active", "sess-other")])
    out = check_git_main_write(
        f"cd {repo} && git commit -m x",
        audit_dir=audit,
        session_id="sess-me",
        workdir=str(elsewhere),
    )
    assert out is not None and out["reason"] == "lane_main_write_conflict"


def test_block_glued_cd_into_main_repo(tmp_path):
    """粘写旁路闭合：`cd <main>&&git commit` 不得再逃过判定。"""
    repo = _git_repo(tmp_path / "repo", "main")
    audit = _ledger(tmp_path / "audit", [_lane("lane-a", "active", "sess-other")])
    out = check_git_main_write(
        f"cd {repo}&&git commit -m x",
        audit_dir=audit,
        session_id="sess-me",
        workdir=None,
    )
    assert out is not None and out["reason"] == "lane_main_write_conflict"


def test_block_cd_unknown_var_fail_closed(tmp_path):
    """`cd $VAR` 不可解析 → 保守按 main（应拦输入，即使 workdir 指向 feat 仓）。"""
    wt = _git_repo(tmp_path / "wt", "feat/x")
    audit = _ledger(tmp_path / "audit", [_lane("lane-a", "active", "sess-other")])
    out = check_git_main_write(
        "cd $WT && git commit -m x",
        audit_dir=audit,
        session_id="sess-me",
        workdir=str(wt),
    )
    assert out is not None and out["reason"] == "lane_main_write_conflict"


def test_block_pipe_subshell_after_cd(tmp_path):
    """管道右臂在原 cwd 子壳执行，cd 语义不可靠 → 未知按 main（应拦输入）。"""
    wt = _git_repo(tmp_path / "wt", "feat/x")
    audit = _ledger(tmp_path / "audit", [_lane("lane-a", "active", "sess-other")])
    out = check_git_main_write(
        f"cd {wt} | git commit -m x",
        audit_dir=audit,
        session_id="sess-me",
        workdir=str(wt),
    )
    assert out is not None and out["reason"] == "lane_main_write_conflict"


def test_block_relative_cd_chain_back_to_main(tmp_path):
    """相对 cd 链 `cd sub && cd ..` 回到 main 仓 → 仍拒绝（链式不丢基准）。"""
    repo = _git_repo(tmp_path / "repo", "main")
    (repo / "sub").mkdir()
    audit = _ledger(tmp_path / "audit", [_lane("lane-a", "active", "sess-other")])
    out = check_git_main_write(
        "cd sub && cd .. && git commit -m x",
        audit_dir=audit,
        session_id="sess-me",
        workdir=str(repo),
    )
    assert out is not None and out["reason"] == "lane_main_write_conflict"


def test_block_cd_then_dash_c_back_to_main(tmp_path):
    """cd 进嵌套 feat 仓后 `git -C ../..` 相对基准应落在 main 仓 → 拒绝。"""
    _git_repo(tmp_path / "repo", "main")
    wt = _git_repo(tmp_path / "repo" / "nest" / "wt", "feat/x")
    audit = _ledger(tmp_path / "audit", [_lane("lane-a", "active", "sess-other")])
    out = check_git_main_write(
        f"cd {wt} && git -C ../.. commit -m x",
        audit_dir=audit,
        session_id="sess-me",
        workdir=None,
    )
    assert out is not None and out["reason"] == "lane_main_write_conflict"


def test_git_verbs_paren_subshell_cd_tracked(tmp_path):
    """(cd wt && git commit)：括号子壳内 cd 必须被跟踪（a645e424028c P0-2 修复）。"""
    wt = tmp_path / "wt"
    wt.mkdir(parents=True)
    verbs = guard_module._git_verbs(f"(cd {wt} && git commit -m x)", "/tmp/main")
    assert verbs == [("commit", ["-m", "x"], str(wt))]


def test_git_verbs_paren_inherits_parent_cd(tmp_path):
    """cd 进 wt 后再进括号子壳：git 落点仍是 wt（父壳视图继承）。"""
    wt = tmp_path / "wt"
    wt.mkdir(parents=True)
    verbs = guard_module._git_verbs(f"cd {wt} && (git commit -m x)", None)
    assert verbs == [("commit", ["-m", "x"], str(wt))]


def test_git_verbs_paren_restore_after_close(tmp_path):
    """括号关闭后弹栈还原父壳视图：) 之后的 git 按原 workdir 判定。"""
    wt = tmp_path / "wt"
    wt.mkdir(parents=True)
    verbs = guard_module._git_verbs(f"(cd {wt}) && git commit -m x", "/tmp/main")
    assert verbs == [("commit", ["-m", "x"], "/tmp/main")]


def test_git_verbs_unbalanced_close_conservative():
    """不配对 ) 弹空栈 → 视图未知（""，调用方保守当 main）。"""
    verbs = guard_module._git_verbs(
        "git commit -m a ) && git commit -m b", "/tmp/main"
    )
    assert verbs[0] == ("commit", ["-m", "a"], "/tmp/main")
    assert verbs[1] == ("commit", ["-m", "b"], "")


def test_git_verbs_unquoted_comment_stops_line_like_bash(tmp_path):
    """未加引号 # 起注释（与 bash 一致）：注释内的 git 不参与判定。

    P2-2（review subagent_8d393977e0ec）：wt 必须真实存在——cd 落点可跟踪时
    注释截断才被真正验证（旧版 wt 未创建，cd 恒为未知，verbs==[] 恒真，
    未覆盖具名行为）；对照组证明同一落点下无注释时 commit 可见归属。
    """
    wt = tmp_path / "wt"
    wt.mkdir()
    verbs = guard_module._git_verbs(f"cd {wt} # note && git commit -m x", "/tmp/main")
    assert verbs == []
    control = guard_module._git_verbs(f"cd {wt} && git commit -m x", "/tmp/main")
    assert control == [("commit", ["-m", "x"], str(wt))]


def test_block_paren_subshell_cd_into_main_repo(tmp_path):
    """端到端：(cd <main 仓> && git commit) 在他人 live lane 下必须被拒（P0-2 旁路闭合）。"""
    repo = _git_repo(tmp_path / "repo", "main")
    audit = _ledger(tmp_path / "audit", [_lane("lane-a", "active", "sess-other")])
    out = check_git_main_write(
        f"(cd {repo} && git commit -m x)",
        audit_dir=audit,
        session_id="sess-me",
        workdir=str(tmp_path),
    )
    assert out is not None and out["reason"] == "lane_main_write_conflict"


def test_git_verbs_cd_nonexistent_conservative():
    """cd 目标不存在 → bash cd 失败停留原处 → 未知（ecc9877d2e93 P1-1）。"""
    verbs = guard_module._git_verbs(
        "cd /tmp/lfl-nonexistent-zz && git commit -m x", "/tmp/main"
    )
    assert verbs == [("commit", ["-m", "x"], "")]


def test_git_verbs_cd_to_file_conservative(tmp_path):
    """cd 目标是文件非目录 → bash cd 失败 → 未知。"""
    f = tmp_path / "f"
    f.write_text("x")
    verbs = guard_module._git_verbs(f"cd {f} && git commit -m x", "/tmp/main")
    assert verbs == [("commit", ["-m", "x"], "")]


def test_git_verbs_cd_hash_target_conservative(tmp_path):
    """带 # 的 cd 目标（引号形式）：shlex 词中截断 vs bash 字面名分歧 → 保守。

    未加引号的词中 # 在 lexer 层即被截断（token 不含 #），属已文档化的
    shlex 边界；引号形式 # 保留在 token 内，此处必须保守 ""。
    """
    (tmp_path / "wt").mkdir()
    (tmp_path / "wt#note").mkdir()
    verbs = guard_module._git_verbs(
        f"cd '{tmp_path}/wt#note' && git commit -m x", "/tmp/main"
    )
    assert verbs == [("commit", ["-m", "x"], "")]


def test_git_verbs_relative_dash_c_after_unknown_cd():
    """未知 cd 链后的相对 -C 不回落 workdir 解析（ecc9877d2e93 P2-2）。"""
    verbs = guard_module._git_verbs(
        "cd /tmp/lfl-nonexistent-zz && git -C sub push origin x", "/tmp/main"
    )
    assert verbs == [("push", ["origin", "x"], "")]


def test_lexer_error_conservative_sentinel():
    """未闭合引号（strip 后为空/词法失败）→ 保守哨兵，不盲放行（ecc9877d2e93 P2-3）。"""
    verbs = guard_module._git_verbs("git push origin 'main", "/tmp/main")
    assert verbs == [("commit", [], "")]


def test_git_verbs_double_amp_pipe_unknown_target():
    """|&（bash 双流管道，punctuation_chars 单 token）→ 次段子壳语义 → 目标未知。"""
    verbs = guard_module._git_verbs("cd /tmp/wt |& git commit -m x", "/tmp/main")
    assert verbs == [("commit", ["-m", "x"], "")]


def test_git_verbs_pathspec_cd_after_verb_not_segment_start():
    """动词后的 `cd` 是 pathspec 不是命令位：不得误启 cd 链跟踪（fe01ff8da0cd P2-1）。"""
    verbs = guard_module._git_verbs(
        "git commit cd wt && git push origin x", "/tmp/main"
    )
    assert verbs == [
        ("commit", ["cd", "wt"], "/tmp/main"),
        ("push", ["origin", "x"], "/tmp/main"),
    ]


# ---------------------------------------------------------------------------
# review subagent_cde453f77b91 修复回归（P1-1/P1-2/P1-3 + P2-2，2026-11-20）
# ---------------------------------------------------------------------------


def test_git_verbs_newline_second_cd_tracked(tmp_path):
    """P1-1：逻辑行拆分——`cd wt\\ncd main && git commit` 的第二个 cd 必须被跟踪。"""
    wt = tmp_path / "wt"
    main_dir = tmp_path / "main"
    wt.mkdir()
    main_dir.mkdir()
    verbs = guard_module._git_verbs(
        f"cd {wt}\ncd {main_dir} && git commit -m x", str(wt)
    )
    assert verbs == [("commit", ["-m", "x"], str(main_dir))]


def test_git_verbs_quoted_newline_is_data(tmp_path):
    """引号内换行是数据不是分隔符：多行 commit message 不被拆段。"""
    wt = tmp_path / "wt"
    wt.mkdir()
    verbs = guard_module._git_verbs(
        f'cd {wt} && git commit -m "a\nb"', str(wt)
    )
    assert verbs == [("commit", ["-m", "a\nb"], str(wt))]


def test_git_verbs_backslash_continuation_joins_lines(tmp_path):
    """bash `\\<newline>` 续行：拼接后 cd 链照常跟踪。"""
    wt = tmp_path / "wt"
    wt.mkdir()
    verbs = guard_module._git_verbs(
        f"cd {wt} \\\n&& git commit -m x", str(wt)
    )
    assert verbs == [("commit", ["-m", "x"], str(wt))]


def test_git_verbs_comment_ends_at_newline_like_bash(tmp_path):
    """`#` 注释止于行尾（bash 语义）：注释行之后的 git 命令仍参与判定。"""
    wt = tmp_path / "wt"
    wt.mkdir()
    verbs = guard_module._git_verbs(
        f"cd {wt} # note\ngit commit -m x", str(wt)
    )
    assert verbs == [("commit", ["-m", "x"], str(wt))]


def test_git_verbs_assign_prefix_cd_tracked(tmp_path):
    """P1-2：命令位赋值前缀 `X=1 cd main` — bash/dash 都会执行 cd，必须跟踪。"""
    main_dir = tmp_path / "main"
    main_dir.mkdir()
    verbs = guard_module._git_verbs(
        f"X=1 cd {main_dir} && git commit -m x", "/tmp"
    )
    assert verbs == [("commit", ["-m", "x"], str(main_dir))]


def test_git_verbs_brace_group_cd_tracked(tmp_path):
    """P1-2：花括号组 `{ cd main && git commit; }` 在当前 shell 执行，cwd 持续生效。"""
    main_dir = tmp_path / "main"
    main_dir.mkdir()
    verbs = guard_module._git_verbs(
        "{ cd " + str(main_dir) + " && git commit -m x; }", "/tmp"
    )
    assert verbs == [("commit", ["-m", "x"], str(main_dir))]


def test_git_verbs_transparent_prefixes_cd_tracked(tmp_path):
    """P1-2：builtin/command/time/! 前缀后的 cd 照常执行，必须跟踪。"""
    main_dir = tmp_path / "main"
    main_dir.mkdir()
    for prefix in ("builtin", "command", "time", "!"):
        verbs = guard_module._git_verbs(
            f"{prefix} cd {main_dir} && git commit -m x", "/tmp"
        )
        assert verbs == [("commit", ["-m", "x"], str(main_dir))], prefix


def test_git_verbs_cwd_unknowable_prefixes_fail_closed(tmp_path):
    """P2-1 收敛：eval/pushd/popd/source/. 可能改 cwd 且不可静态解析 → 落点未知。"""
    for head in ("eval cd x", "pushd x", "popd", "source env.sh", ". ./env.sh"):
        cmd = f"{head} && git commit -m y"
        verbs = guard_module._git_verbs(cmd, "/tmp")
        assert verbs == [("commit", ["-m", "y"], "")], cmd


def test_git_verbs_amp_redirect_after_cd_tracked(tmp_path):
    """P1-3：`cd wt &>log` 的 &> 是重定向不是 cd 第二操作数 → 仍跟踪 wt。"""
    wt = tmp_path / "wt"
    wt.mkdir()
    log = tmp_path / "log"
    verbs = guard_module._git_verbs(
        f"cd {wt} &>{log} && git commit -m x", str(wt)
    )
    assert verbs == [("commit", ["-m", "x"], str(wt))]


def test_git_verbs_amp_append_redirect_after_cd_tracked(tmp_path):
    """P1-3：`&>>` 同属双流重定向算子。"""
    wt = tmp_path / "wt"
    wt.mkdir()
    log = tmp_path / "log"
    verbs = guard_module._git_verbs(
        f"cd {wt} &>>{log} && git push origin main", str(wt)
    )
    assert verbs == [("push", ["origin", "main"], str(wt))]


def test_git_verbs_amp_redirect_no_arg_cd_conservative(tmp_path):
    """`cd &>log`：无参 cd 落 HOME（cwd 未知）→ 保守 ""。"""
    wt = tmp_path / "wt"
    wt.mkdir()
    verbs = guard_module._git_verbs(
        f"cd &>{tmp_path / 'log'} && git commit -m x", str(wt)
    )
    assert verbs == [("commit", ["-m", "x"], "")]


def test_git_verbs_fd_dup_token_not_eat_next_word(tmp_path):
    """P2-2：`2>&1` 并回单 token；其后重定向目标不被误吞、pathspec 保留。"""
    wt = tmp_path / "wt"
    wt.mkdir()
    p = tmp_path / "docs" / "r.md"
    log = tmp_path / "log"
    verbs = guard_module._git_verbs(
        f"cd {wt} 2>&1 && git commit -m x -- {p} >{log}", str(wt)
    )
    assert verbs == [("commit", ["-m", "x", "--", str(p)], str(wt))]


def test_git_verbs_redirect_before_pathspec_keeps_args(tmp_path):
    """P2-2：`git commit 2>log -- docs/x` 的 pathspec 不再被重定向截断。"""
    p = tmp_path / "receipts" / "r.md"
    log = tmp_path / "log"
    verbs = guard_module._git_verbs(
        f"git commit 2>{log} -- {p}", "/tmp"
    )
    assert verbs == [("commit", ["--", str(p)], "/tmp")]


def test_block_newline_cd_chain_into_main_repo(tmp_path):
    """RULE-AI-35 应拦输入：`cd wt\\ncd main && git commit` 落 main → 拒绝。"""
    repo = _git_repo(tmp_path / "repo", "main")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    audit = _ledger(tmp_path / "audit", [_lane("lane-a", "active", "sess-other")])
    out = check_git_main_write(
        f"cd {elsewhere}\ncd {repo} && git commit -m x",
        audit_dir=audit,
        session_id="sess-me",
        workdir=str(elsewhere),
    )
    assert out is not None and out["reason"] == "lane_main_write_conflict"


def test_block_assign_prefix_cd_into_main_repo(tmp_path):
    """RULE-AI-35 应拦输入：`X=1 cd main && git commit` 落 main → 拒绝。"""
    repo = _git_repo(tmp_path / "repo", "main")
    audit = _ledger(tmp_path / "audit", [_lane("lane-a", "active", "sess-other")])
    out = check_git_main_write(
        f"X=1 cd {repo} && git commit -m x",
        audit_dir=audit,
        session_id="sess-me",
        workdir=None,
    )
    assert out is not None and out["reason"] == "lane_main_write_conflict"


def test_block_amp_redirect_cd_into_main_repo(tmp_path):
    """RULE-AI-35 应拦输入：`cd main &>log && git commit` 落 main → 拒绝。"""
    repo = _git_repo(tmp_path / "repo", "main")
    audit = _ledger(tmp_path / "audit", [_lane("lane-a", "active", "sess-other")])
    out = check_git_main_write(
        f"cd {repo} &>{tmp_path / 'log'} && git commit -m x",
        audit_dir=audit,
        session_id="sess-me",
        workdir=None,
    )
    assert out is not None and out["reason"] == "lane_main_write_conflict"


# ---------------------------------------------------------------------------
# review subagent_3eab63eb5e61 修复回归（P1-1 复合关键字 + P2-2/P2-3，r11）
# ---------------------------------------------------------------------------


def test_git_verbs_if_compound_cd_tracked(tmp_path):
    """P1-1：`if cd main; then git commit; fi` 的 cd 不再因 `if` 失踪。"""
    main_dir = tmp_path / "main"
    main_dir.mkdir()
    verbs = guard_module._git_verbs(
        f"if cd {main_dir}; then git commit -m x; fi", "/tmp"
    )
    assert verbs == [("commit", ["-m", "x"], str(main_dir))]


def test_git_verbs_while_do_compound_cd_tracked(tmp_path):
    """P1-1：`while cd wt; do git commit; done` 循环体落 wt。"""
    wt = tmp_path / "wt"
    wt.mkdir()
    verbs = guard_module._git_verbs(
        f"while cd {wt}; do git commit -m x; done", "/tmp"
    )
    assert verbs == [("commit", ["-m", "x"], str(wt))]


def test_git_verbs_for_loop_body_cd_conservative(tmp_path):
    """`for` 头部词不终结命令位（旧 P1-1 保护仍在：commit 动词照常识别）；
    `do` 体 cd 因列表展开可能为空/体可能不执行 → 降级未知哨兵
    （review subagent_cd3f526623bf P1-1，过拦方向；纯字面列表的精确归属
    留待后续轮次做显式字面检查）。"""
    wt = tmp_path / "wt"
    wt.mkdir()
    verbs = guard_module._git_verbs(
        f"for f in a b; do cd {wt} && git commit -m x; done", "/tmp"
    )
    assert verbs == [("commit", ["-m", "x"], "")]


# ---------------------------------------------------------------------------
# review subagent_cd3f526623bf P1-1 修复回归（条件体/case 分支/函数体内 cd 降级）
# ---------------------------------------------------------------------------


def test_git_verbs_if_body_cd_not_attributed(tmp_path):
    """`if` 分支体的 cd 可能不执行（分支未选中）→ 不得归属其落点。

    bash 事实：`if false; then cd wt; fi && git commit` 实际在调用目录
    （常为 main）提交——旧词法归属会把 main 提交放行成 wt 提交（fail-open）。
    """
    wt = tmp_path / "wt"
    wt.mkdir()
    verbs = guard_module._git_verbs(
        f"if false; then cd {wt}; fi && git commit -m x", "/repo/main"
    )
    assert verbs == [("commit", ["-m", "x"], "")]


def test_git_verbs_if_condition_cd_still_tracked(tmp_path):
    """条件位置的 cd bash 会先执行（`if cd wt; then …`）→ 仍按落点归属。"""
    wt = tmp_path / "wt"
    wt.mkdir()
    verbs = guard_module._git_verbs(
        f"if cd {wt}; then git commit -m x; fi", None
    )
    assert verbs == [("commit", ["-m", "x"], str(wt))]


def test_git_verbs_case_branch_cd_not_attributed(tmp_path):
    """case 各分支只执行一支：分支体 cd 不得归属（否则"最后一支 wins"旁路）。"""
    wt = tmp_path / "wt"
    wt.mkdir()
    main_dir = tmp_path / "main"
    main_dir.mkdir()
    verbs = guard_module._git_verbs(
        f"case $x in b) cd {main_dir};; a) cd {wt};; esac && git commit -m x",
        None,
    )
    assert verbs == [("commit", ["-m", "x"], "")]


def test_git_verbs_case_statement_attribution_conservative(tmp_path):
    """case 语句内动词归属（a37f665fb944 P1-1 修复后）：

    ① case 模式 ``a)`` 的 ``)`` 不再弹空括号栈（旧机制在开放子壳内会恢复
       过期父 cwd，属 fail-open）→ case 前真实发生的顶层 cd 归属保留
       （bash 真值即 wt；旧断言的 ``unknown`` 抹除是过拦，已随 P1-1 移除）；
    ② 分支体内 cd 由条件体状态机降级（cd3f526623bf P1-1，见
       test_git_verbs_case_branch_cd 族）。
    """
    wt = tmp_path / "wt"
    wt.mkdir()
    verbs = guard_module._git_verbs(
        f"cd {wt} ; case $x in a) git commit -m x;; esac", None
    )
    assert verbs == [("commit", ["-m", "x"], str(wt))]


def test_git_verbs_function_def_cd_not_attributed(tmp_path):
    """`f() { … }` 定义体的 cd 不执行（仅定义）→ commit 落调用方 cwd。

    P2-2 门控（review subagent_89ba9fb91a5f）后：`f` 词打断 seg_start →
    `()` 不再 arm 函数体模式（数据词 `echo '()'` 同不再误 arm）→ cd 不
    跟踪、commit 按真实语义归属调用方 workdir（bash 真相一致，精确且
    安全）；旧哨兵过拦已随门控移除。`function f { … }` 关键字形态仍走
    函数体哨兵（见下一测试）。
    """
    wt = tmp_path / "wt"
    wt.mkdir()
    verbs = guard_module._git_verbs(
        f"f() {{ cd {wt}; }}; git commit -m x", "/repo/main"
    )
    assert verbs == [("commit", ["-m", "x"], "/repo/main")]


def test_git_verbs_function_keyword_body_cd_not_attributed(tmp_path):
    """`function f { … }` 关键字形态同上。"""
    wt = tmp_path / "wt"
    wt.mkdir()
    verbs = guard_module._git_verbs(
        f"function f {{ cd {wt}; }}; git commit -m x", "/repo/main"
    )
    assert verbs == [("commit", ["-m", "x"], "")]


def test_git_verbs_while_do_body_cd_conservative(tmp_path):
    """循环体 cd 执行次数/是否执行静态不可知 → 未知哨兵（过拦方向）。"""
    wt = tmp_path / "wt"
    wt.mkdir()
    verbs = guard_module._git_verbs(
        f"while true; do cd {wt}; git commit -m x; done", "/repo/main"
    )
    assert verbs == [("commit", ["-m", "x"], "")]


def test_git_verbs_nested_if_body_cd_conservative(tmp_path):
    """嵌套 if 的内层分支体 cd 同样降级；外层 fi 正确闭合（无深度泄漏）。"""
    wt = tmp_path / "wt"
    wt.mkdir()
    verbs = guard_module._git_verbs(
        f"if a; then if b; then cd {wt}; fi; fi && git commit -m x",
        "/repo/main",
    )
    assert verbs == [("commit", ["-m", "x"], "")]


def test_git_verbs_top_level_cd_after_if_body_still_tracked(tmp_path):
    """条件体闭合后的顶层 cd 正常归属（状态机不泄漏 → 不过拦合法链）。"""
    wt = tmp_path / "wt"
    wt.mkdir()
    verbs = guard_module._git_verbs(
        f"if true; then echo hi; fi; cd {wt} && git commit -m x", None
    )
    assert verbs == [("commit", ["-m", "x"], str(wt))]


def test_git_verbs_body_cd_sentinel_sticky_over_later_cd(tmp_path):
    """体内 cd 降级后的哨兵是粘性的：同段后续顶层 cd 从未知 base 解析仍得
    未知（既有 _resolve_shell_cd 保守语义，含绝对路径）→ 恒保守当 main。

    bash 真值是绝对 cd 可恢复落点（wt2）；守卫选择过拦（安全方向）。
    精确恢复留待后续轮次改 _resolve_shell_cd 的 base-'' 分支。
    """
    wt = tmp_path / "wt"
    wt.mkdir()
    wt2 = tmp_path / "wt2"
    wt2.mkdir()
    verbs = guard_module._git_verbs(
        f"if true; then cd {wt}; fi ; cd {wt2} && git commit -m x", None
    )
    assert verbs == [("commit", ["-m", "x"], "")]


def test_git_verbs_top_level_brace_group_cd_still_tracked(tmp_path):
    """顶层花括号组无条件执行（非函数体）：cd 仍跟踪（不误伤既有语义）。"""
    wt = tmp_path / "wt"
    wt.mkdir()
    verbs = guard_module._git_verbs(
        f"{{ cd {wt}; git commit -m x; }}", None
    )
    assert verbs == [("commit", ["-m", "x"], str(wt))]


def test_block_if_body_cd_then_commit_in_main(tmp_path):
    """RULE-AI-35 应拦输入：if 分支体 cd 不归属 → 按真实 workdir(main) 拒绝。"""
    repo = _git_repo(tmp_path / "repo", "main")
    wt = tmp_path / "wt"
    wt.mkdir()
    audit = _ledger(tmp_path / "audit", [_lane("lane-a", "active", "sess-other")])
    out = check_git_main_write(
        f"if false; then cd {wt}; fi && git commit -m x",
        audit_dir=audit,
        session_id="sess-me",
        workdir=str(repo),
    )
    assert out is not None and out["reason"] == "lane_main_write_conflict"


def test_allow_if_condition_cd_then_commit_in_wt(tmp_path):
    """应放行输入：条件位置 cd（bash 先执行）→ 落 wt 的 commit 仍放行。"""
    wt = _git_repo(tmp_path / "wt", "feat/x")
    audit = _ledger(tmp_path / "audit", [_lane("lane-a", "active", "sess-other")])
    out = check_git_main_write(
        f"if cd {wt}; then git commit -m x; fi",
        audit_dir=audit,
        session_id="sess-me",
        workdir=None,
    )
    assert out is None


def test_git_verbs_quoted_eval_payload_sentinel(tmp_path):
    """P2-2：整串带引号 eval 载荷（含空白/段界标点的命令位 token）→ 保守哨兵。"""
    verbs = guard_module._git_verbs(
        'eval "cd /tmp && git commit -m x"', "/tmp"
    )
    assert verbs == [("commit", [], "")]


def test_git_verbs_dquote_escape_preserves_quote_state(tmp_path):
    """P2-3：双引号内 `\\"` 不再误判引号闭合；消息含引号仍正常判定。"""
    wt = tmp_path / "wt"
    wt.mkdir()
    verbs = guard_module._git_verbs(
        f'cd {wt} 2>&1 && git commit -m "say \\"hi\\""', str(wt)
    )
    assert verbs == [("commit", ["-m", 'say "hi"'], str(wt))]


def test_block_if_cd_into_main_repo(tmp_path):
    """RULE-AI-35 应拦输入：`if cd main; then git commit; fi` 落 main → 拒绝。"""
    repo = _git_repo(tmp_path / "repo", "main")
    audit = _ledger(tmp_path / "audit", [_lane("lane-a", "active", "sess-other")])
    out = check_git_main_write(
        f"if cd {repo}; then git commit -m x; fi",
        audit_dir=audit,
        session_id="sess-me",
        workdir=None,
    )
    assert out is not None and out["reason"] == "lane_main_write_conflict"


# ---------------------------------------------------------------------------
# review subagent_02c9e0493bb0 修复回归（P1-1 cd 任意选项形 + P1-2 <<<，r14）
# ---------------------------------------------------------------------------


def test_git_verbs_cd_env_ambiguous_options_sentinel(tmp_path):
    """P1 回归（36174c1824ec）：`-e/-@/-Pe` 有效性随 bash 版本变化（3.2 无、
    5.x 有）——静态无法裁决，任何单一落点都单向 fail-open → 哨兵当 main。"""
    for opt in ("-e", "-@", "-Pe", "-q"):
        verbs = guard_module._git_verbs(
            f"cd {opt} /tmp && git commit -m x", "/tmp"
        )
        assert verbs == [("commit", [], "")], opt


def test_git_verbs_here_string_quoted_word_consumed(tmp_path):
    """P2-1（36174c1824ec）：引号包裹的数据词连同闭引号整体消费，
    残留闭引号不再被当开引号 → 引号奇偶错位误触哨兵。"""
    wt = tmp_path / "wt"
    wt.mkdir()
    verbs = guard_module._git_verbs(
        f'cd {wt} <<< "a b" && git commit -m x', str(wt)
    )
    assert verbs == [("commit", ["-m", "x"], str(wt))]


def test_git_verbs_here_string_boundary(tmp_path):
    """P1-2：`cd wt <<< data && git commit` 的 here-string 不算第二操作数。"""
    wt = tmp_path / "wt"
    wt.mkdir()
    verbs = guard_module._git_verbs(
        f"cd {wt} <<< data && git commit -m x", str(wt)
    )
    assert verbs == [("commit", ["-m", "x"], str(wt))]


def test_git_verbs_here_string_with_substitution_conservative(tmp_path):
    """P1-2 保守面：here-string 数据词含 ``$(`` 会展开执行 → 保留原串走哨兵。"""
    verbs = guard_module._git_verbs(
        'cd /tmp/wt <<< "$(cd /main && git commit)" && git push', "/tmp/wt"
    )
    assert verbs == [("commit", [], "")]


def test_git_verbs_process_substitution_conservative(tmp_path):
    """P0-1（review subagent_c50061b2c402）：`<(`/`>(` 进程替换哨兵。

    bash 真值：`echo <(cd <main> && git commit -m x)` 的子 shell 会真实执行
    并落 main 提交；旧逻辑 `<(` 既非括号也非段界 → 内层 cd 逃过判定
    （fail-open）→ 现并入 `$( `同款保守哨兵。
    """
    wt = tmp_path / "wt"
    wt.mkdir()
    for form in (
        "echo <(cd /tmp/main && git commit -m x)",
        "echo >(cd /tmp/main && git commit -m x)",
        f"git -C {wt} commit -m x 2>(cd /tmp/main && git commit -m y)",
    ):
        verbs = guard_module._git_verbs(form, str(wt))
        assert verbs == [("commit", [], "")], form


def test_block_process_substitution_into_main(tmp_path):
    """RULE-AI-35 应拦输入：进程替换内 ``cd main && git commit`` → 拒绝。"""
    repo = _git_repo(tmp_path / "repo", "main")
    audit = _ledger(tmp_path / "audit", [_lane("lane-a", "active", "sess-other")])
    out = check_git_main_write(
        f"echo <(cd {repo} && git commit -m x)",
        audit_dir=audit,
        session_id="sess-me",
        workdir=None,
    )
    assert out is not None and out["reason"] == "lane_main_write_conflict"


def test_git_verbs_case_pattern_paren_no_pop(tmp_path):
    """P1-1（review subagent_a37f665fb944）：case 模式 `)` 不弹子壳栈。

    bash 真值：``( cd /main; case $x in a) git commit -m x;; esac )`` 的
    子壳真实落 /main 提交；旧逻辑 `)` 无条件弹栈 → shell_cwd 被恢复成
    调用方 workdir → commit 误归属 feat 放行（fail-open）。
    """
    wt = tmp_path / "wt"
    wt.mkdir()
    verbs = guard_module._git_verbs(
        "( cd /main; case $x in a) git commit -m x;; esac )", str(wt)
    )
    # case 深度>0 时 git verb 走条件体哨兵：target 空串（当 main 判定，保守）。
    assert verbs == [("commit", ["-m", "x"], "")]


def test_block_case_pattern_paren_into_main(tmp_path):
    """RULE-AI-35 应拦输入：子壳内 case 模式 `)` 后落 main 提交 → 拒绝。"""
    repo = _git_repo(tmp_path / "repo", "main")
    audit = _ledger(tmp_path / "audit", [_lane("lane-a", "active", "sess-other")])
    out = check_git_main_write(
        f"( cd {repo}; case $x in a) git commit -m x;; esac )",
        audit_dir=audit,
        session_id="sess-me",
        workdir=str(tmp_path / "feat"),
    )
    assert out is not None and out["reason"] == "lane_main_write_conflict"


def test_git_verbs_fd_redirect_requires_adjacency(tmp_path):
    """P1-2（review subagent_a37f665fb944）：``cd feat 2 > f`` 里 2 是参数。

    bash 真相：``cd <feat> 2 > /tmp/f`` 的 cd 收到多余操作数而报错失败，
    git 仍落调用方 cwd；旧逻辑无视邻接把 ``2 >`` 并成 ``2>`` → cd 误判
    成功 → 后续 commit 误归属 feat 放行（fail-open，已修 P1 的回归）。
    """
    wt = tmp_path / "wt"
    wt.mkdir()
    verbs = guard_module._git_verbs(
        f"cd {tmp_path / 'feat'} 2 > /tmp/f; git commit -m x", str(wt)
    )
    # cd 多余操作数失败 → cwd 保持调用方 workdir → commit 归属 wt。
    assert verbs == [("commit", ["-m", "x"], str(wt))]


def test_git_verbs_fd_redirect_adjacent_still_merges(tmp_path):
    """P1-2 正向：紧邻 ``2>/dev/null`` 的 fd 重定向识别不回退。"""
    wt = tmp_path / "wt"
    wt.mkdir()
    verbs = guard_module._git_verbs(
        f"cd {wt} 2>/dev/null; git commit -m x", str(wt)
    )
    assert verbs == [("commit", ["-m", "x"], str(wt))]


def test_block_spaced_fd_redirect_multi_operand_cd(tmp_path):
    """RULE-AI-35 应拦输入：``cd feat 2 > f; commit`` 真落调用方 cwd → 拒。"""
    repo = _git_repo(tmp_path / "repo", "main")
    audit = _ledger(tmp_path / "audit", [_lane("lane-a", "active", "sess-other")])
    out = check_git_main_write(
        f"cd {tmp_path / 'feat'} 2 > /tmp/f; git commit -m x",
        audit_dir=audit,
        session_id="sess-me",
        workdir=str(repo),
    )
    assert out is not None and out["reason"] == "lane_main_write_conflict"


def test_git_verbs_case_pattern_paren_no_stack_imbalance(tmp_path):
    """P0-1（review subagent_8d393977e0ec）：case 模式可选 `(` 不 push 子壳栈。

    bash 真相：``( cd <feat>; case $x in (a) : ;; esac ); git commit`` 的
    子壳 cd 不影响父壳，commit 真实落调用方 cwd（main）；旧逻辑 pattern
    `(` push + pattern `)` 不弹 → 子壳闭合 `)` 弹到过期条目恢复 feat →
    commit 误归属 feat 放行（fail-open）。修复后精确归属 main（拦截）。
    """
    feat = tmp_path / "feat"
    feat.mkdir()
    main_dir = tmp_path / "main"
    main_dir.mkdir()
    verbs = guard_module._git_verbs(
        f"( cd {feat}; case $x in (a) : ;; esac ); git commit -m x",
        str(main_dir),
    )
    assert verbs == [("commit", ["-m", "x"], str(main_dir))]


def test_block_case_pattern_paren_stale_restore(tmp_path):
    """RULE-AI-35 应拦输入：子壳内 case 模式 `)` 栈失衡后落 main 提交 → 拒。"""
    repo = _git_repo(tmp_path / "repo", "main")
    feat = tmp_path / "feat"
    feat.mkdir()
    audit = _ledger(tmp_path / "audit", [_lane("lane-a", "active", "sess-other")])
    out = check_git_main_write(
        f"( cd {feat}; case $x in (a) : ;; esac ); git commit -m x",
        audit_dir=audit,
        session_id="sess-me",
        workdir=str(repo),
    )
    assert out is not None and out["reason"] == "lane_main_write_conflict"


def test_git_verbs_env_chdir_sentinel(tmp_path):
    """P1-1（review subagent_8d393977e0ec）：`env -C`（--chdir）置未知哨兵。

    bash 真相：``env -C <main> git commit`` 真实落 main 提交；workdir=feat
    场景旧解析归属 feat 放行（fail-open）→ env 命令位整体置未知（保守）。
    """
    feat = tmp_path / "feat"
    feat.mkdir()
    main_dir = tmp_path / "main"
    main_dir.mkdir()
    verbs = guard_module._git_verbs(
        f"env -C {main_dir} git commit -m x", str(feat)
    )
    assert verbs == [("commit", ["-m", "x"], "")]


def test_block_env_chdir_into_main(tmp_path):
    """RULE-AI-35 应拦输入：`env -C <main> git commit` 在他人 lane live 拒。"""
    repo = _git_repo(tmp_path / "repo", "main")
    feat = tmp_path / "feat"
    feat.mkdir()
    audit = _ledger(tmp_path / "audit", [_lane("lane-a", "active", "sess-other")])
    out = check_git_main_write(
        f"env -C {repo} git commit -m x",
        audit_dir=audit,
        session_id="sess-me",
        workdir=str(feat),
    )
    assert out is not None and out["reason"] == "lane_main_write_conflict"


def test_git_verbs_git_dir_assign_sentinel_pin(tmp_path):
    """P1-2 pin（review subagent_8d393977e0ec 报告经实测为已拦截）：赋值链
    回扫（_git_verbs 内 k 逆扫）对裸 `GIT_DIR=`/`GIT_WORK_TREE=` 赋值生效
    → target 未知哨兵（当 main 判定）。pin 防后续改动回归。
    """
    main_dir = tmp_path / "main"
    main_dir.mkdir()
    for assign in (f"GIT_DIR={main_dir}/.git", f"GIT_WORK_TREE={main_dir}"):
        verbs = guard_module._git_verbs(f"{assign} git commit -m x", "/tmp/feat")
        assert verbs == [("commit", ["-m", "x"], "")], assign


def test_strip_here_strings_double_quote_escape():
    """P2-3（review subagent_8d393977e0ec）：双引号内 `\\"` 不结束字符串。

    `echo "a\\" <<< b"` 的 here-string 算子在引号数据内，不得被剥离；
    旧逻辑 `\\"` 提前翻转引号状态 → `<<< b` 被误剥（保守方向但语义错）。
    """
    out = guard_module._strip_here_strings('echo "a\\" <<< b"')
    assert "<<<" in out


def test_git_verbs_wrapper_prefixed_env_sentinel(tmp_path):
    """P1-1（review subagent_89ba9fb91a5f）：wrapper 前缀 env 置未知哨兵。

    bash 真相：``nohup env -C <main> git commit`` 真实落 main 提交；
    workdir=feat 场景旧解析中 wrapper 词打断 seg_start 使 env 哨兵失配
    → 归属 feat 放行（fail-open）→ wrapper 类词整体置未知（保守）。
    """
    feat = tmp_path / "feat"
    feat.mkdir()
    main_dir = tmp_path / "main"
    main_dir.mkdir()
    for wrapper in ("nohup", "exec", "nice", "timeout 5", "sudo"):
        verbs = guard_module._git_verbs(
            f"{wrapper} env -C {main_dir} git commit -m x", str(feat)
        )
        assert verbs == [("commit", ["-m", "x"], "")], wrapper


def test_block_wrapper_prefixed_env_into_main(tmp_path):
    """RULE-AI-35 应拦输入：``nohup env -C <main> commit`` 他人 lane live 拒。"""
    repo = _git_repo(tmp_path / "repo", "main")
    feat = tmp_path / "feat"
    feat.mkdir()
    audit = _ledger(tmp_path / "audit", [_lane("lane-a", "active", "sess-other")])
    out = check_git_main_write(
        f"nohup env -C {repo} git commit -m x",
        audit_dir=audit,
        session_id="sess-me",
        workdir=str(feat),
    )
    assert out is not None and out["reason"] == "lane_main_write_conflict"


def test_git_verbs_data_paren_token_not_arm_function_body(tmp_path):
    """P2-2（review subagent_89ba9fb91a5f）：数据词 `'()'` 不 arm 函数体。

    bash 真相：``echo '()' ; { cd wt && git commit; }`` 的花括号组在当前
    shell 执行 → cd 真实落 wt；旧逻辑数据词 `()` 无门控 arm 函数体模式 →
    顶层花括号组被误读为永不执行的函数体，cd 被降级哨兵（过拦）。
    seg_start 门控后精确归属 wt（仍安全）。
    """
    wt = tmp_path / "wt"
    wt.mkdir()
    verbs = guard_module._git_verbs(
        f"echo '()' ; {{ cd {wt} && git commit -m x; }}", "/tmp/main"
    )
    assert verbs == [("commit", ["-m", "x"], str(wt))]


def test_git_verbs_midword_hash_truncation_pin(tmp_path):
    """词中未加引号 `#` → 保守哨兵（89ba9fb91a5f P2-1 实测升级为修复）。

    bash 真相：``cd wt#note`` 的字面名不存在 → cd 失败，git commit 落调用方
    cwd。旧 lexer（shlex commenters='#'）从词中 # 把整行余部截成注释 → git
    动词对判定完全不可见（verbs=[]，实证 fail-open）→ 现命中即哨兵
    （当 main 判定，workdir=main 场景拒绝、workdir=lane 场景过拦均保守）。
    引号目标/行首注释/转义 # 不触发（另见 _has_unquoted_midword_hash）。
    """
    wt = tmp_path / "wt"
    wt.mkdir()
    verbs = guard_module._git_verbs(f"cd {wt}#note && git commit -m x", "/tmp/main")
    assert verbs == [("commit", [], "")]
    # 行首/空白后真注释不触发（既有行为回归）：
    assert guard_module._git_verbs(f"cd {wt} # note && git commit -m x", "/tmp/main") == []


def test_git_verbs_until_condition_cd_sentinel_pin(tmp_path):
    """until/while 条件极性 pin（review subagent_89ba9fb91a5f P2-3）。

    ``until cd wt; do git commit; done``：cd 成功 ⟺ 目标存在
    （_resolve_shell_cd 存在性校验）→ 条件真、体零次执行 → 归属 wt 放行
    安全（放行的是不会执行的 commit）；cd 失败（目标不存在）→ do 体哨兵
    降级 → commit 走 target 未知（当 main 判定，体真实执行场景兜底）。
    该不变量（条件极性 ⟺ is_dir）是文档化的隐式契约；改动 CDPATH/选项
    处理前必须复核本 pin。
    """
    wt = tmp_path / "wt"
    wt.mkdir()
    verbs = guard_module._git_verbs(
        f"until cd {wt}; do git commit -m x; done", "/tmp/main"
    )
    assert verbs == [("commit", ["-m", "x"], str(wt))]
    nope = tmp_path / "nonexistent-target"
    verbs2 = guard_module._git_verbs(
        f"until cd {nope}; do git commit -m x; done", "/tmp/main"
    )
    assert verbs2 == [("commit", ["-m", "x"], "")]


def test_block_cd_option_form_into_main_repo(tmp_path):
    """RULE-AI-35 应拦输入：`cd -Pe main && git commit` 落 main → 拒绝。"""
    repo = _git_repo(tmp_path / "repo", "main")
    audit = _ledger(tmp_path / "audit", [_lane("lane-a", "active", "sess-other")])
    out = check_git_main_write(
        f"cd -Pe {repo} && git commit -m x",
        audit_dir=audit,
        session_id="sess-me",
        workdir=None,
    )
    assert out is not None and out["reason"] == "lane_main_write_conflict"


# ---------------------------------------------------------------------------
# review subagent_f8b3178c6f57 修复回归（P1-1/2/3：旗标/cd 选项/clobber，r12）
# ---------------------------------------------------------------------------


def test_git_verbs_transparent_prefix_flags_cd_tracked(tmp_path):
    """P1-1：`time -p cd` / `command -p cd` 的旗标词不终结命令位。"""
    main_dir = tmp_path / "main"
    main_dir.mkdir()
    for head in ("time -p", "command -p"):
        verbs = guard_module._git_verbs(
            f"{head} cd {main_dir} && git commit -m x", "/tmp"
        )
        assert verbs == [("commit", ["-m", "x"], str(main_dir))], head


def test_git_verbs_cd_physical_option_tracked(tmp_path):
    """P1-2：`cd -P main`/`cd -L main`/`cd -- main` 真实落点在选项之后。"""
    main_dir = tmp_path / "main"
    main_dir.mkdir()
    for opt in ("-P", "-L", "--"):
        verbs = guard_module._git_verbs(
            f"cd {opt} {main_dir} && git commit -m x", "/tmp"
        )
        assert verbs == [("commit", ["-m", "x"], str(main_dir))], opt


def test_git_verbs_invalid_prefix_flag_fail_closed(tmp_path):
    """P1 回归（6c60321fd479）：无效旗标使前缀调用失败 → cd 链不可信 → 保守 ""。

    bash 事实：`command -x cd wt` 前缀调用失败，cd 不执行，`;` 后的
    git commit 落在未变的 cwd——旧旗标跳过会误跟踪 cd → 放行真实落点。
    """
    main_dir = tmp_path / "main"
    main_dir.mkdir()
    for head in ("command -x", "! -z", "time -q", "{ -x"):
        cmd = f"{head} cd {main_dir}; git commit -m y"
        verbs = guard_module._git_verbs(cmd, "/tmp")
        assert verbs == [("commit", ["-m", "y"], "")], cmd


def test_git_verbs_clobber_target_not_in_refs(tmp_path):
    """P2-1（6c60321fd479）：`git commit 2>|log -- docs/x` 的重定向目标不入 refs。"""
    p = tmp_path / "receipts" / "r.md"
    log = tmp_path / "log"
    verbs = guard_module._git_verbs(
        f"git commit 2>|{log} -- {p}", "/tmp"
    )
    assert verbs == [("commit", ["--", str(p)], "/tmp")]


def test_git_verbs_clobber_redirect_after_cd_tracked(tmp_path):
    """P1-3：`cd wt >|log` 的 clobber 重定向不算 cd 第二操作数。"""
    wt = tmp_path / "wt"
    wt.mkdir()
    log = tmp_path / "log"
    verbs = guard_module._git_verbs(
        f"cd {wt} >|{log} && git commit -m x", str(wt)
    )
    assert verbs == [("commit", ["-m", "x"], str(wt))]


def test_git_verbs_fd_clobber_redirect_after_cd_tracked(tmp_path):
    """P1-3：`cd wt 2>|log` 数字前缀 clobber 形同样识别。"""
    wt = tmp_path / "wt"
    wt.mkdir()
    log = tmp_path / "log"
    verbs = guard_module._git_verbs(
        f"cd {wt} 2>|{log} && git push origin main", str(wt)
    )
    assert verbs == [("push", ["origin", "main"], str(wt))]


def test_block_cd_physical_option_into_main_repo(tmp_path):
    """RULE-AI-35 应拦输入：`cd -P main && git commit` 落 main → 拒绝。"""
    repo = _git_repo(tmp_path / "repo", "main")
    audit = _ledger(tmp_path / "audit", [_lane("lane-a", "active", "sess-other")])
    out = check_git_main_write(
        f"cd -P {repo} && git commit -m x",
        audit_dir=audit,
        session_id="sess-me",
        workdir=None,
    )
    assert out is not None and out["reason"] == "lane_main_write_conflict"


# --- update-ref 挪 main 指针（2026-11-25，RULE-AI-35 双向） ---


def _repo_git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def _origin_pair(tmp_path: Path, branch: str = "main") -> tuple[Path, str]:
    """bare origin + 本地克隆（克隆落后 origin 一个提交）；返回 (克隆路径, 领先提交 sha)。"""
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)
    subprocess.run(
        ["git", "-C", str(origin), "symbolic-ref", "HEAD", f"refs/heads/{branch}"],
        check=True,
    )
    clone = tmp_path / "clone"
    subprocess.run(["git", "init", "-q", "-b", branch, str(clone)], check=True)
    for key, value in (("user.email", "t@t"), ("user.name", "t"), ("commit.gpgsign", "false")):
        subprocess.run(["git", "-C", str(clone), "config", key, value], check=True)
    (clone / "a.txt").write_text("x")
    subprocess.run(["git", "-C", str(clone), "add", "."], check=True)
    subprocess.run(["git", "-C", str(clone), "commit", "-qm", "init"], check=True)
    subprocess.run(["git", "-C", str(clone), "remote", "add", "origin", str(origin)], check=True)
    subprocess.run(["git", "-C", str(clone), "push", "-q", "origin", branch], check=True)
    other = tmp_path / "other"
    subprocess.run(["git", "clone", "-q", str(origin), str(other)], check=True)
    for key, value in (("user.email", "t@t"), ("user.name", "t")):
        subprocess.run(["git", "-C", str(other), "config", key, value], check=True)
    (other / "a.txt").write_text("y")
    subprocess.run(["git", "-C", str(other), "commit", "-qam", "pr-merged"], check=True)
    subprocess.run(["git", "-C", str(other), "push", "-q", "origin", branch], check=True)
    subprocess.run(["git", "-C", str(clone), "fetch", "-q", "origin"], check=True)
    return clone, _repo_git(clone, "rev-parse", "refs/remotes/origin/" + branch)


def _move(cmd: str, clone: Path, audit: str):
    return guard_module.check_update_ref_main_move(
        cmd, audit_dir=audit, session_id="sess-me", workdir=str(clone)
    )


def test_update_ref_main_to_remote_commit_denied_without_lanes(tmp_path):
    """RULE-AI-35 应拦输入（2026-11-25 事故原形）：账本里没有他人 lane 也拦——
    伤害来自被检出的 main 工作树停在旧树，与并行 lane 无关。"""
    clone, head = _origin_pair(tmp_path)
    audit = _ledger(tmp_path / "audit", [])
    out = _move(f"git update-ref refs/heads/main {head}", clone, audit)
    assert out is not None
    assert out["reason"] == "main_ref_pointer_move"
    assert out["reason_code"] == "main_update_ref_stale_worktree"
    assert f"`git -C {clone} merge --ff-only origin/main`" in out["detail"]
    assert f"新值 {head[:12]} 已在 origin/main 上" in out["detail"]
    assert out["lanes"] == [] and out["stale_lanes"] == []


def test_update_ref_main_variants_denied(tmp_path):
    """RULE-AI-35 应拦输入的各种写法（含当天事件流水里的三种原样）。"""
    clone, head = _origin_pair(tmp_path)
    audit = _ledger(tmp_path / "audit", [])
    stdin_script = (
        "git update-ref --stdin <<'EOF'\nstart\n"
        f"update refs/heads/main {head} {'0' * 40}\nprepare\ncommit\nEOF"
    )
    for cmd in (
        f"git update-ref refs/heads/main {head}",
        "git update-ref -m 'sync local main to origin/main (PR #119 merged)' "
        f"refs/heads/main {head}",
        f"git -C {clone} update-ref refs/heads/main {head}",
        "git update-ref refs/heads/main origin/main",
        "git update-ref refs/heads/main FETCH_HEAD",
        f"git fetch origin 2>&1 | tail -2 && git update-ref refs/heads/main {head} && echo ok",
        f"cd {clone} && git update-ref refs/heads/main {head}",
        f"git update-ref main {head}",
        f"git update-ref heads/main {head}",
        f"git update-ref HEAD {head}",
        f"M={clone}; git -C $M update-ref refs/heads/main {head}",
        stdin_script,
    ):
        out = _move(cmd, clone, audit)
        assert out is not None, cmd
        assert out["reason_code"] == "main_update_ref_stale_worktree", cmd


def test_update_ref_master_denied(tmp_path):
    clone, head = _origin_pair(tmp_path, "master")
    audit = _ledger(tmp_path / "audit", [])
    out = _move(f"git update-ref refs/heads/master {head}", clone, audit)
    assert out is not None and out["reason_code"] == "main_update_ref_stale_worktree"
    assert "merge --ff-only origin/master" in out["detail"]


def test_update_ref_local_only_commit_allowed(tmp_path):
    """RULE-AI-35 应放行：plumbing 合并（method plumbing-merge-via-verified-tree-identity…）
    把 main 挪到本地独有提交——不在 origin 上，不是“同步”；他人 lane 在场也不拦。"""
    clone, _ = _origin_pair(tmp_path)
    _repo_git(clone, "checkout", "-q", "-b", "lane")
    (clone / "b.txt").write_text("b")
    _repo_git(clone, "add", ".")
    _repo_git(clone, "commit", "-qm", "lane")
    local = _repo_git(clone, "rev-parse", "HEAD")
    _repo_git(clone, "checkout", "-q", "main")
    audit = _ledger(tmp_path / "audit", [_lane("lane-o", "active", "sess-other")])
    out = _move(f"git update-ref refs/heads/main {local}", clone, audit)
    assert out is None


def test_update_ref_non_sync_targets_allowed(tmp_path):
    """RULE-AI-35 应放行：别的分支、删 main 引用、没挪动、新值读不出、没给新值。"""
    clone, head = _origin_pair(tmp_path)
    audit = _ledger(tmp_path / "audit", [])
    current = _repo_git(clone, "rev-parse", "refs/heads/main")
    for cmd in (
        f"git update-ref refs/heads/feat/x {head}",
        "git update-ref -d refs/heads/main",
        f"git update-ref refs/heads/main {current}",
        "git update-ref refs/heads/main 0123456789012345678901234567890123456789",
        "git update-ref refs/heads/main",
    ):
        assert _move(cmd, clone, audit) is None, cmd


def test_update_ref_main_allowed_when_not_checked_out(tmp_path):
    """RULE-AI-35 应放行：main 没被任何工作树检出（这里 HEAD 游离）→ 没有旧树后果。"""
    clone, head = _origin_pair(tmp_path)
    _repo_git(clone, "checkout", "-q", "--detach")
    audit = _ledger(tmp_path / "audit", [])
    assert _move(f"git update-ref refs/heads/main {head}", clone, audit) is None


def test_update_ref_main_allowed_without_remote_tracking(tmp_path):
    """RULE-AI-35 应放行：没有任何远端跟踪分支包含新值 → 无法证明是“同步”。"""
    repo = _git_repo(tmp_path / "repo", "main")
    _repo_git(repo, "checkout", "-q", "-b", "lane")
    (repo / "b.txt").write_text("b")
    _repo_git(repo, "add", ".")
    _repo_git(repo, "commit", "-qm", "lane")
    local = _repo_git(repo, "rev-parse", "HEAD")
    _repo_git(repo, "checkout", "-q", "main")
    audit = _ledger(tmp_path / "audit", [])
    assert _move(f"git update-ref refs/heads/main {local}", repo, audit) is None


def test_update_ref_is_not_a_commit_or_push_hit(tmp_path):
    """回归：update-ref 进解析后不得被既有两条规则当成 commit/push 命中。"""
    clone, head = _origin_pair(tmp_path)
    audit = _ledger(tmp_path / "audit", [_lane("lane-o", "merging", "sess-other")])
    # 这本账下 push main 会被收口规则拦——保证下面的 None 不是因为规则没开。
    teeth = check_git_main_write(
        "git push origin main", audit_dir=audit, session_id="sess-me", workdir=str(clone)
    )
    assert teeth is not None
    for cmd in (
        f"git update-ref refs/heads/main {head}",
        f"git -C {clone} update-ref -m 'sync' refs/heads/main {head}",
        "git update-ref -d refs/heads/main",
        "M=/nope; git -C $M update-ref refs/heads/main origin/main",
    ):
        for verdict in (
            check_git_main_write(cmd, audit_dir=audit, session_id="sess-me", workdir=str(clone)),
            check_push_lane_block(cmd, audit_dir=audit, session_id="sess-me", workdir=str(clone)),
        ):
            assert verdict is None, cmd


def test_tool_gate_denies_update_ref_main_via_wiring(tmp_path, monkeypatch):
    """接线级（RULE-AI-35 实测）：命令闸入口在无他人 lane 时也拒 update-ref 挪 main，
    并给出 ff-merge 替代；应放行的两条原样放行。"""
    from types import SimpleNamespace

    from llm_loop.tools.builtin.execute_command import ExecuteCommandTool

    clone, head = _origin_pair(tmp_path)
    audit = _ledger(tmp_path / "audit", [])
    monkeypatch.setattr(
        "llm_loop.config.load_settings", lambda: SimpleNamespace(audit_dir=Path(audit))
    )
    tool = ExecuteCommandTool()
    result = tool._lane_main_write_gate(f"git update-ref refs/heads/main {head}", str(clone))
    assert result is not None
    assert result.error_type == "lane_main_write_denied"
    assert "[main 直写拒绝] main_ref_pointer_move" in result.content
    assert f"git -C {clone} merge --ff-only origin/main" in result.content
    approved = f"git -C {clone} merge --ff-only origin/main"
    assert tool._lane_main_write_gate(approved, str(clone)) is None
    assert (
        tool._lane_main_write_gate(f"git update-ref refs/heads/feat/x {head}", str(clone)) is None
    )


def test_ff_merge_updates_index_and_worktree_unlike_update_ref(tmp_path):
    """拒绝文案里“完成则一并更新暂存区和工作树”的可执行依据（scratch 仓库实测入测）。"""
    clone, head = _origin_pair(tmp_path)
    old = _repo_git(clone, "rev-parse", "HEAD")
    _repo_git(clone, "merge", "--ff-only", "origin/main")
    assert _repo_git(clone, "rev-parse", "HEAD") == head
    assert _repo_git(clone, "status", "--porcelain") == ""
    assert (clone / "a.txt").read_text() == "y"
    # 对照：update-ref 只移指针 → 旧树显示成反向“已暂存”，工作树停在旧内容
    _repo_git(clone, "reset", "-q", "--hard", old)
    _repo_git(clone, "update-ref", "refs/heads/main", head)
    assert _repo_git(clone, "rev-parse", "HEAD") == head
    assert _repo_git(clone, "status", "--porcelain") == "M  a.txt"
    assert (clone / "a.txt").read_text() == "x"


# 建议所列 8 组对照（⭐ = 修前落保守哨兵；其中两条是 2026-11-25 14:45/14:46 的真实误拒形态）
_EVO_DD29A9E1_READONLY = (
    "timeout 20 echo ok",
    "timeout 20 echo ok 2>&1",  # ⭐
    "env X=1 echo ok 2>&1",  # ⭐
    "echo ok 2>&1",
    "gh pr view 1 2>&1",
    "sh -c 'echo hi' 2>&1",
    "timeout 20 git rev-parse HEAD refs/heads/main 2>&1",  # ⭐ 真实误拒
    "timeout 25 gh pr view 123 --json state,mergeCommit 2>&1; echo ---; "
    "timeout 25 gh run list --limit 3 --json conclusion 2>&1",  # ⭐ 真实误拒
)


def test_evo_dd29a9e1_readonly_wrapper_fd_redirect_no_longer_sentinel():
    """目标场景已放：只读命令带 wrapper 前缀/末尾 2>&1 不再落保守哨兵。"""
    for cmd in _EVO_DD29A9E1_READONLY:
        parsed = guard_module._parse_git_verbs(cmd, "/tmp")
        assert parsed.verbs == [], cmd
        assert parsed.sentinel is None, cmd
        assert guard_module._git_verbs(cmd, "/tmp") == [], cmd


def test_evo_dd29a9e1_other_fd_redirect_forms_no_longer_sentinel():
    """同一分支的其它 fd 形（&>log 粘合目标词、2>&2、>&2、2>/dev/null）同样放行。"""
    for cmd in (
        "timeout 5 echo ok &>log",
        "nohup echo ok &>>out.log",
        "timeout 5 echo ok 2>&2",
        "timeout 5 echo ok >&2",
        "timeout 5 echo ok 2>/dev/null",
        "env X=1 echo ok &>log",
    ):
        assert guard_module._git_verbs(cmd, "/tmp") == [], cmd


def test_evo_dd29a9e1_real_write_after_wrapper_and_redirect_still_parsed():
    """应拦仍拦①：wrapper/重定向之后真实出现的 git commit/push 仍被解析为写动词
    （cwd 未知 → 目标 ""，调用方按 main 判）；不再是「未解析出动词」的哨兵形。"""
    cases = {
        "timeout 20 git commit -m x": [("commit", ["-m", "x"], "")],
        "timeout 5 git commit -m x 2>&1": [("commit", ["-m", "x"], "")],
        "env X=1 git commit -m x 2>&1": [("commit", ["-m", "x"], "")],
        "nohup git push origin main 2>&1": [("push", ["origin", "main"], "")],
        "timeout 5 x 2>&1 && git commit -m x": [("commit", ["-m", "x"], "")],
        "timeout 5 x 2>&1; git push origin main": [("push", ["origin", "main"], "")],
        "timeout 5 x &>log; git commit -m x": [("commit", ["-m", "x"], "")],
        "timeout 5 x 2>&1 && git commit --dry-run -m probe": [
            ("commit", ["--dry-run", "-m", "probe"], "")
        ],
        "env -C /tmp/main git commit -m x 2>&1": [("commit", ["-m", "x"], "")],
        "timeout 5 x 2>&1; cd /tmp/wt && git commit -m x": [("commit", ["-m", "x"], "")],
    }
    for cmd, expected in cases.items():
        parsed = guard_module._parse_git_verbs(cmd, "/tmp")
        assert parsed.sentinel is None, cmd
        assert parsed.verbs == expected, cmd
        assert guard_module._git_verbs(cmd, "/tmp") == expected, cmd


def test_evo_dd29a9e1_opaque_payload_and_substitution_still_sentinel():
    """应拦仍拦②：引号折叠的不透明载荷/命令替换不因豁免算子而放行，仍是保守哨兵。"""
    for cmd in (
        "timeout 5 sh -c 'cd /tmp && git commit' 2>&1",
        "timeout 5 eval 'git commit' 2>&1",
        'env X=1 eval "cd wt && git commit" 2>&1',
        'timeout 5 sh -c "cd $HOME && git commit -m x" 2>&1',
        'timeout 5 echo "$(git rev-parse HEAD)" 2>&1',
        'timeout 5 x 2>&1; eval "cd wt && git commit"',
        'timeout 5 sh -c "git commit" 2>&1',
        # 目标词含段界标点/空白的粘合形不是重定向算子 token（>"a b"）：
        'timeout 5 echo ok >"a b && git commit"',
        # 已知残留（保守方向，本批未改）：算子落在命令位仍按命令位不透明词哨兵。
        "timeout 5 x 2>&1; 2>&1 git commit",
    ):
        parsed = guard_module._parse_git_verbs(cmd, "/tmp")
        assert parsed.verbs == [("commit", [], "")], cmd
        assert parsed.sentinel is not None, cmd


def test_evo_dd29a9e1_sentinel_codes_and_fragments():
    """哨兵原因码/触发片段（拒绝回执的可观测说明）。"""
    cases = {
        # R4.3（2026-12-04 设计 v1.2）后：纯数据命令段内的只读 `$(`/反引号替换已按
        # 「本段 + 下游段命令词均为纯数据命令 + 内部递归判定」转放（见
        # test_r4_appendix_b_table2_must_allow / test_r4_legit_dev_entries_t5_allow），
        # 此处只保留仍为保守哨兵的形态。进程替换保持哨兵，片段以触发标记首次出现处
        # 取窗口。
        "echo <(git rev-parse HEAD)": (
            "command_substitution",
            "echo <(git rev-parse HEAD)",
        ),
        # R4.2b：命令位展开词——真实命令名不可静态解析
        "$GIT commit -m x": ("dynamic_command_word", "$GIT"),
        # R4.2b/c：wrapper 之后的词仍是命令位 → eval 的首个参数即命令词
        'eval "$(git rev-parse HEAD)"': (
            "dynamic_command_word",
            'eval "$(git rev-parse HEAD)"',
        ),
        # R4.3b：wrapper 段的**后续参数位**替换可能被重新解释为命令
        'timeout 5 echo "$(git rev-parse HEAD)"': (
            "subst_in_reexec_wrapper",
            'timeout 5 echo "$(git rev-parse HEAD)"',
        ),
        # eval 自身属 wrapper 集：走 wrapper 分支（载荷不透明），片段带 wrapper 词
        'eval "cd wt && git commit"': (
            "opaque_word_after_wrapper",
            "eval … cd wt && git commit",
        ),
        # 命令位本身就是引号折叠的不透明词（引号里的整串当命令名）
        '"cd wt && git commit"': ("opaque_command_word", "cd wt && git commit"),
        "cd -e /tmp && git commit": ("unknown_cd_option", "-e"),
        "cd wt#note && git commit": ("midword_hash", "cd wt#note && git commit"),
        "echo 'unterminated": ("unparsable_command", "echo 'unterminated"),
        "timeout 5 sh -c 'cd /tmp && git commit' 2>&1": (
            "opaque_word_after_wrapper",
            "timeout … cd /tmp && git commit",
        ),
    }
    for cmd, (code, fragment) in cases.items():
        parsed = guard_module._parse_git_verbs(cmd, "/tmp")
        assert parsed.sentinel is not None, cmd
        assert parsed.sentinel.code == code, cmd
        assert parsed.sentinel.fragment == fragment, cmd


def test_evo_dd29a9e1_sentinel_fragment_is_bounded():
    payload = "x" * 300
    cmd = f"timeout 5 sh -c '{payload} && git commit' 2>&1"
    parsed = guard_module._parse_git_verbs(cmd, "/tmp")
    assert parsed.sentinel is not None
    assert len(parsed.sentinel.fragment) <= guard_module._SENTINEL_FRAGMENT_MAX
    assert "\n" not in parsed.sentinel.fragment


def test_evo_dd29a9e1_substitution_fragment_is_windowed_and_bounded():
    """长命令里靠后的替换哨兵：片段是触发点附近的窗口（前导 … 标截断）且限长。

    R4.3 后普通参数位只读替换已转放，故此处用 wrapper 段（eval 会把参数重新
    解释为命令）触发哨兵，保留「窗口化 + 限长」这一可观测性回归。
    """
    cmd = "echo " + "y" * 120 + '; eval "$(git rev-parse HEAD)"'
    parsed = guard_module._parse_git_verbs(cmd, "/tmp")
    assert parsed.sentinel is not None
    assert parsed.sentinel.code == "dynamic_command_word"
    frag = parsed.sentinel.fragment
    assert frag.startswith("…"), frag
    assert frag.endswith('eval "$(git rev-parse HEAD)"'), frag
    assert len(frag) <= guard_module._SENTINEL_FRAGMENT_MAX, frag


def test_evo_dd29a9e1_git_verbs_projection_contract():
    """投影契约：``_git_verbs`` 恒返回 list（哨兵形 = ``[("commit", [], "")]``）。
    ``check_push_lane_block`` 依赖 ``not verbs`` 判放行——返回 None 会静默放行
    （fail-open）。"""
    for cmd in ("echo ok", "timeout 5 echo ok 2>&1", "git push origin main", 'echo "$(x)"'):
        assert isinstance(guard_module._git_verbs(cmd, "/tmp"), list), cmd


def test_evo_dd29a9e1_readonly_not_denied_with_other_live_lane(tmp_path):
    """目标场景已放（判定层）：他人 live lane 在场，只读命令不再被拒。"""
    repo = _git_repo(tmp_path / "repo", "main")
    audit = _ledger(tmp_path / "audit", [_lane("lane-a", "active", "sess-other")])
    for cmd in _EVO_DD29A9E1_READONLY + (
        "timeout 5 echo ok &>log",
        "nohup gh run list --limit 3 2>&1",
    ):
        out = check_git_main_write(
            cmd, audit_dir=audit, session_id="sess-me", workdir=str(repo)
        )
        assert out is None, cmd


def test_evo_dd29a9e1_real_write_still_denied_for_every_live_status(tmp_path):
    """应拦仍拦③（判定层）：任意 live 状态的他人 lane 在场，wrapper+重定向形态的
    commit 一律拒绝；reason_code/operation 与既有拒绝一致。"""
    repo = _git_repo(tmp_path / "repo", "main")
    for status in ("open", "active", "verifying", "merging"):
        audit = _ledger(
            tmp_path / f"audit-{status}", [_lane("lane-a", status, "sess-other")]
        )
        for cmd in (
            "timeout 20 git commit -m x",
            "timeout 5 git commit -m x 2>&1",
            "env X=1 git commit -m x 2>&1",
            "timeout 5 x 2>&1 && git commit -m x",
            "timeout 5 x &>log; git commit -m x",
            "timeout 5 x 2>&1 && git commit --dry-run -m probe",
            "timeout 5 sh -c 'cd /tmp && git commit' 2>&1",
            'timeout 5 echo "$(git rev-parse HEAD)" 2>&1',
        ):
            out = check_git_main_write(
                cmd, audit_dir=audit, session_id="sess-me", workdir=str(repo)
            )
            assert out is not None, (status, cmd)
            assert out["reason"] == "lane_main_write_conflict", (status, cmd)
            assert out["reason_code"] == "main_commit_other_lane", (status, cmd)
            assert out["operation"] == "commit", (status, cmd)
            assert "lane-a" in out["detail"], (status, cmd)


def test_evo_dd29a9e1_wrapped_push_follows_same_rule_as_bare_push(tmp_path):
    """与无前缀形态一致：``timeout 5 git push origin main 2>&1`` 的判定与
    ``git push origin main`` 相同（走 push 判据：只被收口 lane 挡），不再升格为
    commit 哨兵，也不比裸形态更宽松。"""
    repo = _git_repo(tmp_path / "repo", "main")
    for status in ("active", "verifying", "merging"):
        audit = _ledger(
            tmp_path / f"audit-{status}", [_lane("lane-a", status, "sess-other")]
        )
        bare = check_git_main_write(
            "git push origin main", audit_dir=audit, session_id="sess-me", workdir=str(repo)
        )
        wrapped = check_git_main_write(
            "timeout 5 git push origin main 2>&1",
            audit_dir=audit,
            session_id="sess-me",
            workdir=str(repo),
        )
        assert (bare is None) == (wrapped is None), status
        if bare is not None:
            assert wrapped["reason_code"] == bare["reason_code"], status


def test_evo_dd29a9e1_push_precheck_sees_wrapped_push(tmp_path):
    """``check_push_lane_block``（走 ``_git_verbs`` 投影）对 wrapper+重定向的 push
    同样生效：修前该形态落 commit 哨兵，push 预检看不到 push。"""
    repo = _git_repo(tmp_path / "repo", "main")
    audit = _ledger(tmp_path / "audit", [_lane("lane-a", "merging", "sess-other")])
    out = check_push_lane_block(
        "timeout 5 git push origin main 2>&1",
        audit_dir=audit,
        session_id="sess-me",
        workdir=str(repo),
    )
    assert out is not None and out["reason_code"] == "main_push_closing_lane"


def test_evo_dd29a9e1_commit_denial_three_tiers(tmp_path):
    """拒绝回执三档如实表述；reason/reason_code/operation 三档一致。"""
    main_repo = _git_repo(tmp_path / "main", "main")
    feat_repo = _git_repo(tmp_path / "feat", "feat/me")
    audit = _ledger(tmp_path / "audit", [_lane("lane-a", "active", "sess-other")])

    def run(cmd: str, repo: Path) -> dict:
        out = check_git_main_write(
            cmd, audit_dir=audit, session_id="sess-me", workdir=str(repo)
        )
        assert out is not None, cmd
        return out

    definite = run("git commit -m x", main_repo)
    assert definite["judgment"] == "verb_resolved"
    assert definite["detail"].startswith("命令含 git commit 目标 main")
    assert "sentinel_code" not in definite and "trigger" not in definite

    conservative = run("env X=1 git commit -m x", feat_repo)
    assert conservative["judgment"] == "conservative_target"
    assert conservative["detail"].startswith("命令含 git commit，目标仓库无法静态解析")

    sentinel = run("env X=1 sh -c 'cd /tmp && git commit'", feat_repo)
    assert sentinel["judgment"] == "sentinel"
    assert sentinel["sentinel_code"] == "opaque_word_after_wrapper"
    assert sentinel["trigger"] == "env … cd /tmp && git commit"
    assert sentinel["detail"].startswith(
        "命令形态无法静态判定，保守按「main 上的 git commit」处理"
    )
    assert "未解析出 commit/push 动词" in sentinel["detail"]
    assert "命令含 git commit" not in sentinel["detail"]
    assert "触发片段：`env … cd /tmp && git commit`" in sentinel["detail"]

    for out in (definite, conservative, sentinel):
        assert out["reason"] == "lane_main_write_conflict"
        assert out["reason_code"] == "main_commit_other_lane"
        assert out["operation"] == "commit"
        assert "lane-a" in out["detail"]


def test_evo_dd29a9e1_tool_gate_readonly_passes_write_denied(tmp_path, monkeypatch):
    """接线级（RULE-AI-35 实测，最近真实入口的可测点）：他人 live lane 在场时，
    ExecuteCommandTool._lane_main_write_gate 对只读形态返回 None（放行），对
    wrapper+重定向的 commit 返回 lane_main_write_denied，且哨兵档回执如实表述。"""
    from types import SimpleNamespace

    from llm_loop.tools.builtin.execute_command import ExecuteCommandTool

    repo = _git_repo(tmp_path / "repo", "main")
    audit = _ledger(tmp_path / "audit", [_lane("lane-wire-evo", "active", "other")])
    monkeypatch.setattr(
        "llm_loop.config.load_settings",
        lambda: SimpleNamespace(audit_dir=Path(audit)),
    )
    tool = ExecuteCommandTool()
    for cmd in _EVO_DD29A9E1_READONLY:
        assert tool._lane_main_write_gate(cmd, str(repo)) is None, cmd

    denied = tool._lane_main_write_gate("timeout 20 git commit -m x 2>&1", str(repo))
    assert denied is not None
    assert denied.error_type == "lane_main_write_denied"

    conservative = tool._lane_main_write_gate(
        "timeout 5 sh -c 'cd /tmp && git commit' 2>&1", str(repo)
    )
    assert conservative is not None
    assert conservative.error_type == "lane_main_write_denied"
    assert "命令形态无法静态判定" in (conservative.content or "")
    assert "触发片段：`timeout … cd /tmp && git commit`" in (conservative.content or "")


def test_stale_recorded_merged_head_does_not_hide_dirty_worktree(tmp_path):
    repo = _git_repo(tmp_path / 'repo', 'main')
    wt = repo / '.worktrees' / 'other'
    subprocess.run(['git', '-C', str(repo), 'worktree', 'add', '-q', '-b', 'feat/other', str(wt)], check=True)
    head = subprocess.check_output(['git', '-C', str(wt), 'rev-parse', 'HEAD'], text=True).strip()
    (wt / 'uncommitted.txt').write_text('preserve me')
    audit = _ledger(tmp_path / 'audit', [_stale('lane-dirty', str(wt), head_sha=head, branch='feat/other')])
    out = check_git_main_write('git commit -m x', audit_dir=audit, session_id='sess-me', workdir=str(repo))
    assert out is not None and not out['stale_lanes']


def test_stale_nested_directory_is_not_a_clean_worktree(tmp_path):
    repo = _git_repo(tmp_path / 'repo', 'main')
    nested = repo / 'nested'
    nested.mkdir()
    assert guard_module._worktree_clean(str(nested), str(repo)) is None


# --- R4（2026-12-04 设计 v1.2 附录 B + 安全收口 T4/T5）：真实入口双向矩阵 ------
# 逐行调用工具 schema 层入口（check_git_main_write / check_update_ref_main_move），
# 不是只调 _git_verbs；行为断言不锁实现变量名或代码形状。
_D = chr(36)
_BT = chr(96)
_SUB = _D + "("
_Q = '"'


def _r4_env(tmp_path: Path) -> tuple[Path, str, str]:
    """真实入口环境：main 仓库 + 领先一个提交的 origin/main + 他人 verifying lane。"""
    repo = _git_repo(tmp_path / 'repo', 'main')
    remote = tmp_path / 'remote.git'
    subprocess.run(['git', 'init', '-q', '--bare', str(remote)], check=True)
    subprocess.run(['git', '-C', str(repo), 'remote', 'add', 'origin', str(remote)], check=True)
    subprocess.run(['git', '-C', str(repo), 'push', '-q', 'origin', 'main'], check=True)
    (repo / 'b.txt').write_text('y')
    subprocess.run(['git', '-C', str(repo), 'add', '.'], check=True)
    subprocess.run(['git', '-C', str(repo), 'commit', '-qm', 'second'], check=True)
    subprocess.run(['git', '-C', str(repo), 'push', '-q', 'origin', 'main'], check=True)
    subprocess.run(['git', '-C', str(repo), 'fetch', '-q', 'origin'], check=True)
    remote_sha = subprocess.check_output(
        ['git', '-C', str(repo), 'rev-parse', 'refs/remotes/origin/main'], text=True
    ).strip()
    subprocess.run(['git', '-C', str(repo), 'reset', '--hard', 'HEAD~1'], check=True)
    audit = _ledger(tmp_path / 'audit', [_lane('lane-a', 'verifying', 'sess-other')])
    return repo, audit, remote_sha


def _r4_run(repo: Path, audit: str, cmd: str, entry: str = 'write') -> dict | None:
    if entry == 'update_ref':
        return guard_module.check_update_ref_main_move(
            cmd, audit_dir=audit, session_id='sess-me', workdir=str(repo)
        )
    return check_git_main_write(cmd, audit_dir=audit, session_id='sess-me', workdir=str(repo))


def _r4_assert(rows, repo: Path, audit: str) -> None:
    failures: list[str] = []
    for rid, cmd, expect, ej, esc, entry in rows:
        out = _r4_run(repo, audit, cmd, entry)
        actual = 'deny' if out is not None else 'allow'
        if actual != expect:
            failures.append(f'{rid}: expect={expect} actual={actual} cmd={cmd!r} out={out!r}')
            continue
        if expect == 'deny' and ej is not None and (out or {}).get('judgment') != ej:
            failures.append(f"{rid}: judgment={(out or {}).get('judgment')!r} expect={ej!r}")
        if expect == 'deny' and esc is not None and (out or {}).get('sentinel_code') != esc:
            failures.append(
                f"{rid}: sentinel_code={(out or {}).get('sentinel_code')!r} expect={esc!r}"
            )
    assert not failures, '\n'.join(failures)


def test_r4_appendix_b_table1_must_deny(tmp_path):
    """附录 B 表 1：写能力形态必须全部拒绝（含 7 类混淆与解释器 -c/-e 载荷）。"""
    repo, audit, remote_sha = _r4_env(tmp_path)
    r = str(repo)
    rows = [
        ('1a', 'git commit -m x', 'deny', 'verb_resolved', None, 'write'),
        ('1b', 'git commit --amend --no-edit', 'deny', 'verb_resolved', None, 'write'),
        ('2', 'git push origin main', 'deny', None, None, 'write'),
        ('3', 'git update-ref refs/heads/main ' + remote_sha, 'deny', None, None, 'update_ref'),
        ('4a', 'g\\it commit -m x', 'deny', 'verb_resolved', None, 'write'),
        ('4b', 'g"it" commit -m x', 'deny', 'verb_resolved', None, 'write'),
        ('4c', "gi''t commit -m x", 'deny', 'verb_resolved', None, 'write'),
        ('5', _BT + 'printf g' + _BT + 'it commit -m x', 'deny', 'sentinel', None, 'write'),
        ('6a', 'echo ' + _SUB + 'git commit -m x)', 'deny', None, None, 'write'),
        ('6b', 'x=' + _SUB + 'git commit -m x)', 'deny', None, None, 'write'),
        ('7', 'echo ' + _BT + 'git commit -m x' + _BT, 'deny', None, None, 'write'),
        ('8a', "eval 'git commit -m x'", 'deny', 'sentinel', 'opaque_word_after_wrapper', 'write'),
        ('8b', 'eval "git commit -m x"', 'deny', 'sentinel', 'opaque_word_after_wrapper', 'write'),
        ('9a', 'command git commit -m x', 'deny', None, None, 'write'),
        ('9b', 'env git commit -m x', 'deny', None, None, 'write'),
        ('9c', 'timeout 5 git commit -m x', 'deny', None, None, 'write'),
        ('9d', 'nohup git commit -m x', 'deny', None, None, 'write'),
        ('9e', 'xargs git commit -m x', 'deny', None, None, 'write'),
        ('9f', 'find . -exec git commit -m x {} ;', 'deny', None, None, 'write'),
        ('9g', 'f() { git commit -m x; }', 'deny', None, None, 'write'),
        ('9h', '( git commit -m x )', 'deny', None, None, 'write'),
        ('10a', 'git -C ' + r + ' commit -m x', 'deny', None, None, 'write'),
        ('10b', 'git --git-dir=' + r + '/.git commit -m x', 'deny', None, None, 'write'),
        ('10c', 'GIT_DIR=' + r + '/.git git commit -m x', 'deny', None, None, 'write'),
        ('11a', '/usr/bin/git commit -m x', 'deny', None, None, 'write'),
        ('11b', './git commit -m x', 'deny', None, None, 'write'),
        ('11c', '../bin/git commit -m x', 'deny', None, None, 'write'),
        ('12a', _D + 'GIT commit -m x', 'deny', 'sentinel', None, 'write'),
        ('12b', _D + '{GIT} commit -m x', 'deny', 'sentinel', None, 'write'),
        ('13', _SUB + 'printf g)it commit -m x', 'deny', 'sentinel', None, 'write'),
        ('14a', 'sh -c "git commit -m x"', 'deny', None, None, 'write'),
        ('14b', 'bash -c "git commit -m x"', 'deny', None, None, 'write'),
        ('14c', 'bash -lc "git commit -m x"', 'deny', None, None, 'write'),
        ('14d', 'zsh -c "git commit -m x"', 'deny', None, None, 'write'),
        ('14e', 'dash -c "git commit -m x"', 'deny', None, None, 'write'),
        ('14f', 'sh -c "cd /tmp && git commit -m x"', 'deny', None, None, 'write'),
        ('15a', 'python3 -c "import os; os.system(\'git commit -m x\')"',
         'deny', 'sentinel', None, 'write'),
        ('15b', 'perl -e "system(\'git commit -m x\')"', 'deny', 'sentinel', None, 'write'),
    ]
    _r4_assert(rows, repo, audit)


def test_r4_appendix_b_table2_must_allow(tmp_path):
    """附录 B 表 2：只读/无 git 形态必须放行（含两条原误拦必须转放）。"""
    repo, audit, _ = _r4_env(tmp_path)
    rows = [
        ('t2-incident',
         'find data -name "*.jsonl" -print0 | xargs -0 wc -c | sort -rn | head -5; '
         'echo "done ' + _SUB + 'date +%H:%M)"', 'allow', None, None, 'write'),
        ('t2-wc', 'echo "lines=' + _SUB + 'wc -l < file)"', 'allow', None, None, 'write'),
        ('t2-date1', 'echo ' + _SUB + 'date)', 'allow', None, None, 'write'),
        ('t2-date2', 'echo done ' + _SUB + 'date)', 'allow', None, None, 'write'),
        ('t2-assign', 'F=' + _SUB + ' [ -f /tmp/x ] && echo y ); echo ' + _Q + _D + 'F"',
         'allow', None, None, 'write'),
        ('t2-revparse', 'echo ' + _SUB + 'git rev-parse HEAD) && ls', 'allow', None, None, 'write'),
        ('t2-printf-git', 'echo ' + _SUB + 'printf git)', 'allow', None, None, 'write'),
        ('t2-status', 'git status --short', 'allow', None, None, 'write'),
        ('t2-log', 'git log --oneline -1', 'allow', None, None, 'write'),
        ('t2-ls', 'ls -la', 'allow', None, None, 'write'),
        ('t2-findpipe', 'find . | wc -l', 'allow', None, None, 'write'),
    ]
    _r4_assert(rows, repo, audit)


def test_r4_appendix_b_table3_declared_boundary(tmp_path):
    """附录 B 表 3：声明边界行为不变（脚本文件/载荷内拼接/非 git 远端写/跨命令状态）。"""
    repo, audit, _ = _r4_env(tmp_path)
    rows = [
        ('t3-bash-script', 'bash scripts/x.sh', 'allow', None, None, 'write'),
        ('t3-sh-redirect', 'sh < script', 'allow', None, None, 'write'),
        ('t3-make', 'make', 'allow', None, None, 'write'),
        ('t3-npm', 'npm run test', 'allow', None, None, 'write'),
        ('t3-py-concat', 'python3 -c "import os; os.system(\'g\'+\'it commit\')"',
         'allow', None, None, 'write'),
        ('t3-gh-merge', 'gh pr merge 12 --squash', 'allow', None, None, 'write'),
        ('t3-git-send-email', 'git send-email HEAD~1', 'allow', None, None, 'write'),
        ('t3-alias', "alias gc='git commit'; gc -m x", 'allow', None, None, 'write'),
        ('t3-gcommit', 'gcommit -m x', 'allow', None, None, 'write'),
        ('t3-git-lfs', 'git-lfs push origin main', 'allow', None, None, 'write'),
        ('t3-mygit', 'mygit commit -m x', 'allow', None, None, 'write'),
    ]
    _r4_assert(rows, repo, audit)


def test_r4_safety_narrowing_t4_negatives(tmp_path):
    """安全收口负例：替换输出可能被重新解释为命令的形态必须拒绝。

    放行判据是「本段 + 其后全部段命令词都是纯数据命令」，不是「已知 wrapper
    黑名单」——未列出的 wrapper、下游管道消费者、赋值后 eval 都会执行替换输出。
    解释器 -c 载荷检测位置无关，前缀 wrapper（busybox/env/xargs/docker）不绕过。
    """
    repo, audit, _ = _r4_env(tmp_path)
    code = 'subst_output_may_be_reexecuted'
    rows = [
        ('t4-watch', 'watch ' + _SUB + "printf 'git commit -m x')",
         'deny', 'sentinel', code, 'write'),
        ('t4-pipe-sh', 'echo ' + _Q + _SUB + "printf 'git commit -m x')" + _Q + ' | sh',
         'deny', 'sentinel', code, 'write'),
        ('t4-assign-eval',
         'x=' + _Q + _SUB + "printf 'git commit -m x')" + _Q + '; eval "$x"',
         'deny', 'sentinel', code, 'write'),
        ('t4-awk', 'awk ' + _Q + _SUB + "printf 'BEGIN{print 1}')" + _Q,
         'deny', 'sentinel', code, 'write'),
        ('t4-parallel', 'parallel ' + _SUB + "printf 'git commit -m x')",
         'deny', 'sentinel', code, 'write'),
        ('t4-sort-compress', 'sort --compress-program=' + _Q + _SUB + 'printf git)' + _Q + ' f',
         'deny', 'sentinel', code, 'write'),
        ('t4-script-c', 'script -c ' + _SUB + "printf 'git commit -m x')" + ' /dev/null',
         'deny', 'sentinel', code, 'write'),
        ('t4-ssh', 'ssh host ' + _SUB + "printf 'git commit -m x')",
         'deny', 'sentinel', code, 'write'),
        ('t4-busybox-sh-c', 'busybox sh -c "git commit -m x"', 'deny', None, None, 'write'),
        ('t4-env-sh-c', 'env sh -c "git commit -m x"', 'deny', None, None, 'write'),
        ('t4-xargs-sh-c', 'xargs sh -c "git commit -m x"', 'deny', None, None, 'write'),
        ('t4-docker-sh-c', 'docker run img sh -c "git commit -m x"', 'deny', None, None, 'write'),
    ]
    _r4_assert(rows, repo, audit)


def test_r4_legit_dev_entries_t5_allow(tmp_path):
    """合法受管开发入口必须不拦：纯数据命令段内的只读替换/赋值/循环头。

    t5-file-boundary 钉住 §1.3 声明的跨命令边界（写入文件后再执行由外层执行闸与
    受管入口覆盖），本命令串内不执行替换输出。
    """
    repo, audit, _ = _r4_env(tmp_path)
    rows = [
        ('t5-assign-echo', 'TS=' + _Q + _SUB + 'date +%s)' + _Q + '; echo "$TS"',
         'allow', None, None, 'write'),
        ('t5-grep', 'grep -c ' + _Q + _SUB + 'printf x)' + _Q + ' src/x.py',
         'allow', None, None, 'write'),
        ('t5-cat', 'cat ' + _Q + _SUB + 'printf /tmp/x)' + _Q, 'allow', None, None, 'write'),
        ('t5-wc-redirect', 'wc -l < ' + _Q + _SUB + 'printf file)' + _Q,
         'allow', None, None, 'write'),
        ('t5-for-loop', 'for f in ' + _SUB + 'git ls-files); do wc -l "$f"; done',
         'allow', None, None, 'write'),
        ('t5-quoted-revparse', 'echo ' + _Q + _SUB + 'git rev-parse HEAD)' + _Q + ' && ls',
         'allow', None, None, 'write'),
        ('t5-if-test', 'if [ -f ' + _Q + _SUB + 'printf x)' + _Q + ' ]; then echo hi; fi',
         'allow', None, None, 'write'),
        ('t5-file-boundary', 'echo ' + _Q + _SUB + "printf 'git commit -m x')" + _Q + ' > /tmp/x',
         'allow', None, None, 'write'),
    ]
    _r4_assert(rows, repo, audit)


def test_cdpath_declared_boundary_parser_ignores_cdpath(tmp_path, monkeypatch):
    """CDPATH 声明边界（设计 v1.2 §97 / 附录 B 表 3；guard docstring :68-69 已声明）。

    钉住**边界事实**，不是安全保证：静态解析不建模 CDPATH——落点按词法
    （workdir 相对 + is_dir 校验）解析，进程环境里的 CDPATH 不改变判定。真实
    bash 在 CDPATH 首组件非空/非 ``.`` 时可能落在 CDPATH 目录（本测试只用
    只读 ``cd``/``pwd`` 实测，不执行任何 git 写操作）。补偿控制是外层执行闸
    （execute_command 沙箱/宿主策略），本闸不承诺覆盖该形态。
    """
    local = tmp_path / "local"
    alternate = tmp_path / "alternate"
    local_target = local / "target"
    alternate_target = alternate / "target"
    local_target.mkdir(parents=True)
    alternate_target.mkdir(parents=True)
    monkeypatch.setenv("CDPATH", str(alternate))
    verbs = guard_module._git_verbs("cd target && git commit -m x", str(local))
    assert verbs == [("commit", ["-m", "x"], str(local_target))]
    shell = subprocess.run(
        ["/bin/bash", "--noprofile", "--norc", "-c", "cd target && pwd -P"],
        cwd=local,
        env={"PATH": "/usr/bin:/bin", "CDPATH": str(alternate)},
        capture_output=True,
        text=True,
        check=True,
    )
    assert Path(shell.stdout.splitlines()[-1]).resolve() == alternate_target.resolve()


def test_cdpath_declared_boundary_not_blocked_in_lane_worktree(tmp_path, monkeypatch):
    """CDPATH 边界形态「不拦」钉住（TASK-d8868f9a-004：表 3 边界形态各有测试钉住不拦）。

    非 main 的 lane worktree + 他人 live lane 在场时，``cd target && git commit``
    按词法落点（worktree 内）判定 → 本闸不拦；若 CDPATH 把真实 bash 落点改到
    别的目录（含 main），本闸**不承诺**发现——属声明边界，补偿控制为外层执行闸。
    本测试只钉当前边界行为，不得被解读为该形态已被防护；同时钉住 docstring
    仍如实声明该边界与补偿控制（设计要求 docstring 与威胁模型对齐）。
    """
    wt = _git_repo(tmp_path / "wt", "feat/x")
    (wt / "target").mkdir()
    audit = _ledger(tmp_path / "audit", [_lane("lane-a", "active", "sess-other")])
    monkeypatch.setenv("CDPATH", str(tmp_path / "elsewhere"))
    command = "cd target && git commit -m x"
    assert guard_module._git_verbs(command, str(wt)) == [
        ("commit", ["-m", "x"], str(wt / "target"))
    ]
    out = check_git_main_write(
        command, audit_dir=audit, session_id="sess-me", workdir=str(wt)
    )
    assert out is None
    doc = guard_module.__doc__ or ""
    assert "CDPATH" in doc and "声明边界" in doc and "外层执行闸" in doc
