"""V13 Stage 3: non-fast-forward merge reconciliation by provable facts.

Owner-approved 2026-12-15. When the merge commit differs from the reviewed
candidate head, queue ``merged`` and Lane closure are decided by facts that can
be proven: the candidate is an ancestor of the merge commit, the merge commit is
already in main, the worktree is clean and queue/Lane identities agree. The
worktree is no longer required to sit on the candidate head, but it must be on
the lane branch at the candidate or at that merge commit, so an unmerged extra
commit can never be swept as merged. Every should-block input asserts a NAMED
refusal, never a generic failure.
"""

from __future__ import annotations

import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from llm_loop.core.message import ToolResultStatus
from llm_loop.core.run_context import current_session_id, current_task_execution
from llm_loop.core.task_capabilities import CapabilityResource, TaskLeaseClaims
from llm_loop.introspection.goal import GoalStore
from llm_loop.introspection.lane import LaneStore
from llm_loop.introspection.merge_queue import MergeQueueStore, issue_verify_receipt
from llm_loop.introspection.task_store import TaskStore
from llm_loop.introspection.tools_merge_queue import (
    _verified_merge_lane,
    run_lane_queue_confirm,
    run_lane_queue_submit,
)
from llm_loop.tools.review_continuation import ReviewContinuationExecution
from llm_loop.tools.task_execution import TaskExecutionError
from llm_loop.tools.task_runtime import resolve_task_execution_for_run

_ID = ("-c", "user.name=test", "-c", "user.email=test@example.invalid")


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def _commit(repo: Path, name: str, text: str, message: str) -> str:
    (repo / name).write_text(text)
    _git(repo, "add", name)
    _git(repo, *_ID, "commit", "-q", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture
def nonff_delivery(tmp_path, monkeypatch):
    """A signed closing lane frozen on its candidate, with a live review Run."""
    import llm_loop.tools.task_runtime as runtime

    a, b, host, data = (tmp_path / name for name in ("project-a", "project-b", "host", "data"))
    for path in (a, b, host, data):
        path.mkdir(exist_ok=True)
    a, b, host, data = (p.resolve() for p in (a, b, host, data))
    (host / "trust.json").write_text("test-only fake trust")
    (host / "bindings").mkdir()
    _git(a, "init", "-q")
    _git(a, "checkout", "-q", "-b", "task")
    base = _commit(a, "source.txt", "version one", "initial")
    audit = data / "audit"
    audit.mkdir()
    goal = GoalStore(audit).create("Task capability test", session_id="owner-1")
    tasks = TaskStore(audit)
    task = tasks.create(goal.id, "Test Task", acceptance=["bounded edit"])
    tasks.update(goal.id, task.task_id, status="in_progress")
    lanes = LaneStore(audit, lock_strict=True, enforce_cross_goal=True, repo_root=tmp_path)
    lane = lanes.create(
        branch="task", worktree=str(a), base_main_sha=base, goal_id=goal.id,
        owner_session_id="owner-1", paths=["source.txt"],
    )
    row = lanes.update(lane.lane_id, expected_version=1, status="active", head_sha=base)
    claims = TaskLeaseClaims(
        "lease-12345678", goal.id, task.task_id, "owner-1", "agent-1",
        lane.lane_id, 1, datetime.now(UTC) + timedelta(hours=1),
        (
            CapabilityResource("project", str(a), frozenset({"read", "write", "git_commit"})),
            CapabilityResource("project", str(b), frozenset({"read", "write"})),
            CapabilityResource("app", "com.microsoft.VSCode", frozenset({"edit"})),
        ),
    )

    class Authority:
        def __init__(self, root):
            self.root = root

        def discover_for_session(self, session_id):
            return claims

        def verify(self, lease_id, request):
            assert lease_id == claims.lease_id
            return claims

    monkeypatch.setattr(runtime, "RootOwnedTaskAuthority", Authority)
    _git(a, "branch", "main", base)
    head = _commit(a, "source.txt", "version two", "candidate")
    row = lanes.update(lane.lane_id, expected_version=row["version"], status="verifying", head_sha=head)
    ctx = resolve_task_execution_for_run(
        session_id="owner-1", workspace_root=str(a), data_dir=str(data), authority_root=host,
    )
    assert isinstance(ctx, ReviewContinuationExecution)
    queue = MergeQueueStore(audit, repo_root=str(a), main_ref="refs/heads/main")
    ref = f"{lane.lane_id}:{base[:8]}"
    args = {"lane_id": lane.lane_id, "verify_ref": ref}
    sid = current_session_id.set("owner-1")
    token = current_task_execution.set(ctx)
    try:
        yield SimpleNamespace(
            a=a, audit=audit, data=data, host=host, lanes=lanes, row=row, ctx=ctx,
            base=base, head=head, ref=ref, args=args, queue=queue, lane_id=lane.lane_id,
        )
    finally:
        current_task_execution.reset(token)
        current_session_id.reset(sid)


def _receipt(d, **overrides):
    fields = dict(
        lane_id=d.lane_id, base_sha=d.base, head_sha=d.head, scope="local_merge",
        result="pass", ttl_s=3600, reviewer="test-independent-reviewer",
        evidence="host-review:test:approved",
    )
    fields.update(overrides)
    return issue_verify_receipt(d.audit / "verify_receipts.jsonl", **fields)


def _to_merging(d):
    """Real queue submit + confirm through the signed continuation."""
    host = SimpleNamespace(workspace_root="/not-the-signed-repo", audit_dir="/not-the-signed-audit")
    _receipt(d)
    assert run_lane_queue_submit(None, host, d.args).status == ToolResultStatus.SUCCESS
    row = d.queue.get(d.lane_id)
    confirm = dict(lane_id=d.lane_id, action="confirm", expected_version=row["version"])
    assert run_lane_queue_confirm(None, host, confirm).status == ToolResultStatus.SUCCESS
    row = d.queue.get(d.lane_id)
    assert row["status"] == "merging"
    return host, row


def _merge_noff_into_main(d) -> str:
    """Same-tree non-ff merge: main gains a merge commit; the lane branch stays at head."""
    _git(d.a, "checkout", "-q", "main")
    _git(d.a, *_ID, "merge", "--no-ff", "-m", "merge lane", "task")
    merge = _git(d.a, "rev-parse", "HEAD")
    _git(d.a, "checkout", "-q", "task")
    return merge


def _done(d, row, merge_commit, **extra):
    return {
        "lane_id": d.lane_id, "action": "done", "expected_version": row["version"],
        "merge_commit": merge_commit, **extra,
    }


def test_nonff_merge_in_main_authorizes_done_and_closes_lane(nonff_delivery):
    d = nonff_delivery
    host, row = _to_merging(d)
    merge = _merge_noff_into_main(d)
    assert merge != d.head
    result = run_lane_queue_confirm(None, host, _done(d, row, merge))
    assert result.status == ToolResultStatus.SUCCESS, result.content
    assert d.queue.get(d.lane_id)["status"] == "merged"
    assert d.lanes.get(d.lane_id)["status"] == "merged"


def test_nonff_merge_on_lane_branch_authorizes_done(nonff_delivery):
    d = nonff_delivery
    _host, row = _to_merging(d)
    _git(d.a, "checkout", "-q", "main")
    advanced_main = _commit(d.a, "main.txt", "main moves on", "main advance")
    _git(d.a, "checkout", "-q", "task")
    _git(d.a, *_ID, "merge", "--no-ff", "-m", "merge main", "main")
    merge = _git(d.a, "rev-parse", "HEAD")
    _git(d.a, "update-ref", "refs/heads/main", merge, advanced_main)
    assert merge != d.head
    assert d.ctx.authorize_review_tool("lane_queue_confirm", _done(d, row, merge)) is not None


def test_nonff_done_closes_lane_after_same_head_version_bump(nonff_delivery):
    """Stage 2 on the closing path: a same-head version bump re-binds, closure still CASes."""
    d = nonff_delivery
    host, row = _to_merging(d)
    advanced = d.lanes.update(d.lane_id, expected_version=d.ctx.git_cas[0], verify_ref=d.ref)
    assert d.ctx.git_cas[0] != advanced["version"]  # stale until the next authorization
    merge = _merge_noff_into_main(d)
    result = run_lane_queue_confirm(None, host, _done(d, row, merge))
    assert result.status == ToolResultStatus.SUCCESS, result.content
    # The closure CASed on the re-bound version, not on the stale one.
    assert d.ctx.git_cas == (advanced["version"], d.head)
    assert d.lanes.get(d.lane_id)["status"] == "merged"


def test_review_continuation_rebinds_same_head_but_never_a_new_head(nonff_delivery):
    d = nonff_delivery
    before = d.ctx.git_cas
    advanced = d.lanes.update(d.lane_id, expected_version=before[0], verify_ref=d.ref)
    assert d.ctx.authorize_review_tool("subagent_result", {"child_id": "existing"}) is None
    assert d.ctx.git_cas == (advanced["version"], before[1])
    d.lanes.update(d.lane_id, expected_version=advanced["version"], head_sha="f" * 40)
    with pytest.raises(TaskExecutionError, match="task_lane_cas_conflict"):
        d.ctx.authorize_review_tool("subagent_result", {"child_id": "existing"})


def test_done_rejects_head_not_ancestor_of_merge_commit(nonff_delivery):
    d = nonff_delivery
    _host, row = _to_merging(d)
    _git(d.a, "checkout", "-q", "main")
    unrelated = _commit(d.a, "other.txt", "unrelated", "unrelated")
    _git(d.a, "checkout", "-q", "task")
    with pytest.raises(TaskExecutionError, match="task_delivery_git_cas_conflict"):
        d.ctx.authorize_review_tool("lane_queue_confirm", _done(d, row, unrelated))
    assert d.queue.get(d.lane_id)["status"] == "merging"


def test_done_rejects_merge_commit_not_in_main(nonff_delivery):
    d = nonff_delivery
    _host, row = _to_merging(d)
    _git(d.a, "checkout", "-q", "-b", "sandbox", d.base)
    _git(d.a, *_ID, "merge", "--no-ff", "-m", "side merge", "task")
    merge = _git(d.a, "rev-parse", "HEAD")
    _git(d.a, "checkout", "-q", "task")
    assert _git(d.a, "rev-parse", "refs/heads/main") == d.base
    with pytest.raises(TaskExecutionError, match="task_delivery_git_cas_conflict"):
        d.ctx.authorize_review_tool("lane_queue_confirm", _done(d, row, merge))
    assert d.queue.get(d.lane_id)["status"] == "merging"


def test_done_rejects_dirty_worktree(nonff_delivery):
    d = nonff_delivery
    _host, row = _to_merging(d)
    merge = _merge_noff_into_main(d)
    (d.a / "source.txt").write_text("uncommitted")
    with pytest.raises(TaskExecutionError, match="task_delivery_git_cas_conflict"):
        d.ctx.authorize_review_tool("lane_queue_confirm", _done(d, row, merge))
    assert d.queue.get(d.lane_id)["status"] == "merging"


def test_done_rejects_identity_mismatch(nonff_delivery):
    d = nonff_delivery
    _host, row = _to_merging(d)
    merge = _merge_noff_into_main(d)
    with pytest.raises(TaskExecutionError, match="task_delivery_identity_invalid"):
        d.ctx.authorize_review_tool(
            "lane_queue_confirm", _done(d, row, merge, repo_root="/tmp"),
        )
    with pytest.raises(TaskExecutionError, match="task_review_only"):
        d.ctx.authorize_review_tool(
            "lane_queue_confirm", {**_done(d, row, merge), "lane_id": "lane-00000000"},
        )
    assert d.queue.get(d.lane_id)["status"] == "merging"


def test_done_rejects_malformed_merge_commit(nonff_delivery):
    d = nonff_delivery
    _host, row = _to_merging(d)
    _merge_noff_into_main(d)
    with pytest.raises(TaskExecutionError, match="task_delivery_merge_unverified"):
        d.ctx.authorize_review_tool("lane_queue_confirm", _done(d, row, "not-a-sha"))


def test_done_rejects_unmerged_extra_commit_on_lane_branch(nonff_delivery):
    d = nonff_delivery
    _host, row = _to_merging(d)
    merge = _merge_noff_into_main(d)
    _commit(d.a, "source.txt", "version three", "extra beyond the merge")
    with pytest.raises(TaskExecutionError, match="task_delivery_git_cas_conflict"):
        d.ctx.authorize_review_tool("lane_queue_confirm", _done(d, row, merge))
    assert d.queue.get(d.lane_id)["status"] == "merging"


# --- Non-leased auto-sweep proof (_verified_merge_lane) ---


@pytest.fixture
def queue_repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    repo = repo.resolve()
    _git(repo, "init", "-q")
    _git(repo, "checkout", "-q", "-b", "main")
    base = _commit(repo, "base.txt", "base", "base")
    _git(repo, "checkout", "-q", "-b", "task")
    head = _commit(repo, "source.txt", "candidate", "candidate")
    audit = tmp_path / "audit"
    audit.mkdir()
    store = MergeQueueStore(audit, repo_root=str(repo), main_ref="refs/heads/main")
    lane = {
        "lane_id": "lane-nonff", "branch": "task", "worktree": str(repo),
        "base_main_sha": base, "head_sha": head, "paths": ["source.txt"],
        "status": "merging", "version": 7,
    }

    def entry(merge_commit: str) -> dict:
        return {
            "lane_id": "lane-nonff", "branch": "task", "head_sha": head,
            "base_main_sha": base, "paths": ["source.txt"], "status": "merged",
            "version": 3, "lane_version": 7, "merge_commit": merge_commit,
        }

    return SimpleNamespace(
        repo=repo, store=store, base=base, head=head, lane=lane, entry=entry,
    )


def _repo_merge_noff(q) -> str:
    _git(q.repo, "checkout", "-q", "main")
    _git(q.repo, *_ID, "merge", "--no-ff", "-m", "merge lane", "task")
    merge = _git(q.repo, "rev-parse", "HEAD")
    _git(q.repo, "checkout", "-q", "task")
    return merge


def test_verified_merge_lane_accepts_nonff_merge_commit(queue_repo):
    q = queue_repo
    merge = _repo_merge_noff(q)
    assert merge != q.head
    assert _verified_merge_lane(q.lane, q.entry(merge), q.store) is True
    # Same-tree variant: the lane worktree itself sits on the merge commit.
    _git(q.repo, "update-ref", "refs/heads/task", merge, q.head)
    _git(q.repo, "reset", "-q", "--hard", merge)
    assert _verified_merge_lane(q.lane, q.entry(merge), q.store) is True


def test_verified_merge_lane_still_accepts_fast_forward(queue_repo):
    q = queue_repo
    _git(q.repo, "update-ref", "refs/heads/main", q.head, q.base)
    assert _verified_merge_lane(q.lane, q.entry(q.head), q.store) is True


@pytest.mark.parametrize("mutation", [
    "head_not_ancestor", "merge_not_in_main", "dirty", "identity", "unrelated_tip",
])
def test_verified_merge_lane_rejects_unprovable_inputs(queue_repo, mutation):
    q = queue_repo
    merge = _repo_merge_noff(q)
    entry = q.entry(merge)
    if mutation == "head_not_ancestor":
        # main is rewound to the base and gains an unrelated commit that never
        # contains the candidate; that commit is reported as the merge.
        _git(q.repo, "checkout", "-q", "main")
        _git(q.repo, "reset", "-q", "--hard", q.base)
        entry = q.entry(_commit(q.repo, "other.txt", "unrelated", "unrelated"))
        _git(q.repo, "checkout", "-q", "task")
    elif mutation == "merge_not_in_main":
        _git(q.repo, "update-ref", "refs/heads/main", q.base, merge)
    elif mutation == "dirty":
        (q.repo / "source.txt").write_text("uncommitted")
    elif mutation == "identity":
        entry = {**entry, "head_sha": "a" * 40}
    else:
        _commit(q.repo, "source.txt", "extra", "extra beyond the merge")
    assert _verified_merge_lane(q.lane, entry, q.store) is False


# --- D scenario (Owner 2026-12-15): Run activation for a REAL same-tree non-ff
# terminal reconciliation. The lane worktree itself already sits on the merge
# commit that main contains, so activation must not demand HEAD == candidate.
# The only legal effect is the terminal ``done`` reconciliation: exact reviewed
# candidate, exact queue entry, valid Host receipt, main parent chain, clean
# branch. Development authority stays refused; every other shape is denied.


def _same_tree_merge(d) -> str:
    """Real same-tree non-ff merge: the lane worktree itself sits on the merge commit."""
    merge = _merge_noff_into_main(d)
    _git(d.a, "reset", "-q", "--hard", merge)
    return merge


def _reconciliation_ctx(d):
    from llm_loop.tools.review_continuation import TerminalReconciliationExecution

    ctx = resolve_task_execution_for_run(
        session_id="owner-1", workspace_root=str(d.a), data_dir=str(d.data),
        authority_root=d.host,
    )
    assert isinstance(ctx, TerminalReconciliationExecution)
    return ctx


def _bound(ctx):
    from contextlib import contextmanager

    @contextmanager
    def _inner():
        sid = current_session_id.set("owner-1")
        token = current_task_execution.set(ctx)
        try:
            yield ctx
        finally:
            current_task_execution.reset(token)
            current_session_id.reset(sid)

    return _inner()


def test_same_tree_nonff_terminal_reconciliation_activates_run(nonff_delivery):
    d = nonff_delivery
    _host, row = _to_merging(d)
    merge = _same_tree_merge(d)
    assert merge != d.head
    ctx = _reconciliation_ctx(d)
    with _bound(ctx):
        assert ctx.authorize_review_tool("lane_queue_confirm", _done(d, row, merge)) is not None
        assert ctx.authorize_review_tool("settlement_pending", {}) is None
        with pytest.raises(TaskExecutionError, match="task_terminal_reconciliation_only"):
            ctx.authorize_review_tool(
                "lane_queue_confirm", {"lane_id": d.lane_id, "action": "confirm"},
            )
        with pytest.raises(TaskExecutionError, match="task_terminal_reconciliation_only"):
            ctx.authorize_review_tool("lane_queue_submit", d.args)
        with pytest.raises(TaskExecutionError, match="task_terminal_reconciliation_only"):
            ctx.authorize_review_tool("merge_review_start", {"lane_id": d.lane_id})


def test_same_tree_nonff_done_closes_queue_and_lane(nonff_delivery):
    d = nonff_delivery
    host, row = _to_merging(d)
    merge = _same_tree_merge(d)
    ctx = _reconciliation_ctx(d)
    with _bound(ctx):
        result = run_lane_queue_confirm(None, host, _done(d, row, merge))
        assert result.status == ToolResultStatus.SUCCESS, result.content
        assert d.queue.get(d.lane_id)["status"] == "merged"
        assert d.lanes.get(d.lane_id)["status"] == "merged"


def test_terminal_reconciliation_never_grants_development(nonff_delivery):
    d = nonff_delivery
    _host, _row = _to_merging(d)
    _same_tree_merge(d)
    ctx = _reconciliation_ctx(d)
    with _bound(ctx):
        for call in (
            lambda: ctx.preflight("true", str(d.a), "sandbox-exec"),
            lambda: ctx.authorize_file(str(d.a / "source.txt"), "write"),
            lambda: ctx.authorize_app(
                "com.microsoft.VSCode", os_permission_granted=True, backend_supported=True,
            ),
            lambda: ctx.authorize_service(
                "web", os_permission_granted=True, backend_supported=True,
            ),
        ):
            with pytest.raises(TaskExecutionError, match="task_terminal_reconciliation_only"):
                call()


@pytest.mark.parametrize("mutation", [
    "merge_not_in_main", "dirty", "extra_commit", "receipt_removed", "queue_not_merging",
])
def test_terminal_reconciliation_activation_denies_unprovable_shapes(nonff_delivery, mutation):
    d = nonff_delivery
    _host, _row = _to_merging(d)
    if mutation == "queue_not_merging":
        # The queue entry is not in the terminal stage, so no reconciliation
        # can be proven no matter where the worktree sits.
        _same_tree_merge(d)
        d.queue.abort(d.lane_id, expected_version=_row["version"], reason="not merging")
    else:
        merge = _same_tree_merge(d)
        if mutation == "merge_not_in_main":
            _git(d.a, "update-ref", "refs/heads/main", d.base, merge)
        elif mutation == "dirty":
            (d.a / "source.txt").write_text("uncommitted")
        elif mutation == "extra_commit":
            _commit(d.a, "source.txt", "version three", "extra beyond the merge")
        else:
            (d.audit / "verify_receipts.jsonl").write_text("", encoding="utf-8")
    with pytest.raises(Exception) as exc:
        resolve_task_execution_for_run(
            session_id="owner-1", workspace_root=str(d.a), data_dir=str(d.data),
            authority_root=d.host,
        )
    assert "task_git_head_cas_conflict" in str(exc.value)
