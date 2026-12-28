"""delivery_closure_check 只读聚合工具单测（RULE-AI-39）。"""

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

from llm_loop.core.run_context import current_session_id
from llm_loop.introspection.goal import GoalStore
from llm_loop.introspection.task_store import TaskStore
from llm_loop.introspection.tools_closure import (
    build_closure_report,
    run_delivery_closure_check,
)


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=False,
    )


def _clean_env(tmp_path: Path, *, create_task: bool = True):
    audit = tmp_path / "audit"
    audit.mkdir()
    goal_store = GoalStore(str(audit))
    goal = goal_store.create("交付闭环测试目标", session_id="s1")
    if create_task:
        ts = TaskStore(str(audit))
        task = ts.create(goal.id, "完成任务", acceptance=["结果可验证"])
        ts.update(goal.id, task.task_id, status="in_progress")
        ts.update(goal.id, task.task_id, status="done")
    repo = tmp_path / "repo"
    repo.mkdir()
    assert _git(repo, "init", "-q").returncode == 0
    ctx = SimpleNamespace(
        session_id="s1",
        job_registry=SimpleNamespace(
            active_all=lambda: (),
            snapshots_for_session=lambda sid: (),
        ),
        subagent_runner=SimpleNamespace(
            active_children=lambda sid: [],
            pending_obligations=lambda sid: [],
        ),
        task_evidence_verifier=None,
    )
    host = SimpleNamespace(audit_dir=str(audit))
    return goal, audit, repo, ctx, host


def _report(monkeypatch, ctx, host, args):
    monkeypatch.setattr(
        "llm_loop.introspection.tools_closure._side_effect_snapshot",
        lambda sid: [],
    )
    result = run_delivery_closure_check(ctx, host, args)
    assert result.status.value == "success"
    return json.loads(result.content)


def test_closure_check_clean_sample_passes(monkeypatch, tmp_path):
    token = current_session_id.set("s1")
    try:
        goal, audit, repo, ctx, host = _clean_env(tmp_path)
        out_file = tmp_path / "deliverable.txt"
        out_file.write_text("ok", encoding="utf-8")
        report = _report(
            monkeypatch,
            ctx,
            host,
            {
                "goal_id": goal.id,
                "repo_root": str(repo),
                "deliverables": [f"file:{out_file}"],
            },
        )
        assert report["ok"] is True
        assert report["blockers"] == []
        by_id = {c["id"]: c for c in report["checks"]}
        assert by_id["goal"]["state"] == "pass"
        assert by_id["tasks"]["state"] == "pass"
        assert by_id["deliverables"]["state"] == "pass"
        assert by_id["workspace"]["state"] == "pass"
        assert by_id["background_jobs"]["state"] == "pass"
        assert by_id["subagents"]["state"] == "pass"
        assert by_id["services"]["state"] == "warn"
    finally:
        current_session_id.reset(token)


def test_closure_check_missing_deliverable_and_open_task_fail(monkeypatch, tmp_path):
    token = current_session_id.set("s1")
    try:
        goal, audit, repo, ctx, host = _clean_env(tmp_path, create_task=False)
        ts = TaskStore(str(audit))
        ts.create(goal.id, "未完成任务", acceptance=["x"])
        report = _report(
            monkeypatch,
            ctx,
            host,
            {
                "goal_id": goal.id,
                "repo_root": str(repo),
                "deliverables": [f"file:{repo / 'missing.txt'}"],
            },
        )
        assert report["ok"] is False
        by_id = {c["id"]: c for c in report["checks"]}
        assert by_id["tasks"]["state"] == "fail"
        assert by_id["deliverables"]["state"] == "fail"
        blocked_ids = {b["id"] for b in report["blockers"]}
        assert {"tasks", "deliverables"} <= blocked_ids
    finally:
        current_session_id.reset(token)


def test_closure_check_missing_job_registry_is_unknown_not_pass(monkeypatch, tmp_path):
    token = current_session_id.set("s1")
    try:
        goal, audit, repo, ctx, host = _clean_env(tmp_path)
        ctx.job_registry = None
        report = _report(
            monkeypatch,
            ctx,
            host,
            {"goal_id": goal.id, "repo_root": str(repo)},
        )
        assert report["ok"] is False
        by_id = {c["id"]: c for c in report["checks"]}
        assert by_id["background_jobs"]["state"] == "unknown"
        assert "background_jobs" in {b["id"] for b in report["blockers"]}
    finally:
        current_session_id.reset(token)


def test_closure_check_dirty_workspace_fails(monkeypatch, tmp_path):
    token = current_session_id.set("s1")
    try:
        goal, audit, repo, ctx, host = _clean_env(tmp_path)
        (repo / "tracked.txt").write_text("x", encoding="utf-8")
        assert _git(repo, "add", "tracked.txt").returncode == 0
        report = _report(
            monkeypatch,
            ctx,
            host,
            {"goal_id": goal.id, "repo_root": str(repo), "strict_workspace": True},
        )
        assert report["ok"] is False
        by_id = {c["id"]: c for c in report["checks"]}
        assert by_id["workspace"]["state"] == "fail"
    finally:
        current_session_id.reset(token)


def test_closure_check_is_read_only_on_audit_dir(monkeypatch, tmp_path):
    token = current_session_id.set("s1")
    try:
        goal, audit, repo, ctx, host = _clean_env(tmp_path)

        def digest_tree(root: Path) -> dict[str, tuple[int, bytes]]:
            out = {}
            for p in sorted(root.rglob("*")):
                if p.is_file():
                    out[str(p.relative_to(root))] = (p.stat().st_size, p.read_bytes())
            return out

        before = digest_tree(audit)
        _report(monkeypatch, ctx, host, {"goal_id": goal.id, "repo_root": str(repo)})
        after = digest_tree(audit)
        assert before == after
    finally:
        current_session_id.reset(token)


def test_closure_check_goal_missing_fails(monkeypatch, tmp_path):
    token = current_session_id.set("s1")
    try:
        _, audit, repo, ctx, host = _clean_env(tmp_path)
        report = build_closure_report(
            audit_dir=str(audit),
            ctx=ctx,
            host=host,
            goal_id="GOAL-NOT-EXIST",
            repo_root=str(repo),
            session_id="s1",
        )
        assert report["ok"] is False
        assert report["checks"][0]["id"] == "goal"
        assert report["checks"][0]["state"] == "fail"
    finally:
        current_session_id.reset(token)


def test_closure_check_freshness_and_cleanup_fail(monkeypatch, tmp_path):
    token = current_session_id.set("s1")
    try:
        goal, audit, repo, ctx, host = _clean_env(tmp_path)
        out_file = tmp_path / "artifact.txt"
        out_file.write_text("ok", encoding="utf-8")
        # 先有文件，再写 checkpoint；随后把文件 mtime 推到 checkpoint 之后
        GoalStore(str(audit)).checkpoint(goal.id, what="验证完成", evidence="pytest ok")
        import os
        import time

        future = time.time() + 100
        os.utime(out_file, (future, future))
        leftover = tmp_path / "leftover.tmp"
        leftover.write_text("tmp", encoding="utf-8")
        report = _report(
            monkeypatch,
            ctx,
            host,
            {
                "goal_id": goal.id,
                "repo_root": str(repo),
                "deliverables": [f"file:{out_file}"],
                "temp_paths": [str(leftover)],
            },
        )
        assert report["ok"] is False
        by_id = {c["id"]: c for c in report["checks"]}
        assert by_id["freshness"]["state"] == "fail"
        assert by_id["cleanup"]["state"] == "fail"
    finally:
        current_session_id.reset(token)


def test_closure_check_rejects_goal_of_other_session(monkeypatch, tmp_path):
    _, audit, repo, ctx, host = _clean_env(tmp_path)
    other = GoalStore(str(audit)).create("其他会话目标", session_id="s2")
    report = build_closure_report(
        audit_dir=str(audit),
        ctx=ctx,
        host=host,
        goal_id=other.id,
        repo_root=str(repo),
        session_id="s1",
    )
    assert report["ok"] is False
    by_id = {c["id"]: c for c in report["checks"]}
    assert by_id["goal"]["state"] == "fail"
    assert "其他会话" in by_id["goal"]["detail"]


def test_closure_side_effect_snapshot_settles_terminal_job_only_with_session_scope(
    monkeypatch, tmp_path
):
    """跨进程重启后：durable 终态 job 才能结算；orphaned 存活未知不得当终态."""
    from llm_loop.core.loop.side_effects import SideEffectRegistry
    from llm_loop.introspection.tools_closure import _side_effect_snapshot
    from llm_loop.tools.builtin.job_registry import JobRegistry

    reg = SideEffectRegistry(data_dir=str(tmp_path / "data"))
    done_id = reg.register("s1", "execute_command", "job:job-0123456789abcdef0123 cmd",
                           "process_bg", revocable=True)
    orphan_id = reg.register("s1", "execute_command", "job:job-fedcba9876543210fedc cmd",
                             "process_bg", revocable=True)
    assert done_id and orphan_id
    seen: list[tuple[str, str]] = []

    class _FakeJR:
        def snapshot(self, job_id, *, session_id="", for_display=False):
            seen.append((job_id, session_id))
            return {"state": "completed" if job_id.endswith("0123") else "orphaned"}

    monkeypatch.setattr(SideEffectRegistry, "instance", classmethod(lambda cls: reg))
    monkeypatch.setattr(JobRegistry, "instance", classmethod(lambda cls: _FakeJR()))

    side_effects_file = tmp_path / "data" / "side_effects.json"
    before = side_effects_file.read_bytes()
    items = {it["id"]: it for it in _side_effect_snapshot("s1")}
    assert items[done_id]["settled_at"] is not None
    assert items[orphan_id]["settled_at"] is None
    assert side_effects_file.read_bytes() == before
    assert seen == [
        ("job-0123456789abcdef0123", "s1"),
        ("job-fedcba9876543210fedc", "s1"),
    ]


def test_closure_subagents_unknown_when_runner_has_no_query_api():
    from llm_loop.introspection.tools_closure import _check_subagents

    ctx = SimpleNamespace(subagent_runner=object())
    check = _check_subagents(ctx, "s1")
    assert check["state"] == "unknown"

