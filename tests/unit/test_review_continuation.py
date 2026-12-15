"""Trusted Host Task activation: session binding, Lane/Git CAS and Run ContextVar."""

from __future__ import annotations

import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from llm_loop.core.message import ToolResultStatus
from llm_loop.core.run_context import (
    current_session_id,
    current_task_execution,
)
from llm_loop.core.task_capabilities import CapabilityResource, TaskLeaseClaims
from llm_loop.introspection.goal import GoalStore
from llm_loop.introspection.lane import LaneStore
from llm_loop.introspection.merge_queue import MergeQueueStore, issue_verify_receipt
from llm_loop.introspection.task_store import TaskStore
from llm_loop.introspection.tools_merge_queue import run_lane_queue_confirm, run_lane_queue_submit
from llm_loop.tools.review_continuation import ReviewContinuationExecution
from llm_loop.tools.task_execution import TaskExecutionError
from llm_loop.tools.task_runtime import (
    resolve_task_execution_for_run,
)


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


@pytest.fixture
def active_binding(tmp_path, monkeypatch):
    import llm_loop.tools.task_runtime as runtime

    a, b, host, data = (tmp_path / name for name in ("project-a", "project-b", "host", "data"))
    for path in (a, b, host, data):
        path.mkdir(exist_ok=True)
    a, b, host, data = (p.resolve() for p in (a, b, host, data))
    (host / "trust.json").write_text("test-only fake trust")
    (host / "bindings").mkdir()
    _git(a, "init", "-q")
    # The Lane is registered with branch="task"; modern managed_git hard-checks
    # refs/heads/<branch> == HEAD before any write, so the fixture repo must
    # actually sit on that branch (CI default branch differs across runners).
    _git(a, "checkout", "-q", "-b", "task")
    (a / "source.txt").write_text("version one")
    _git(a, "add", "source.txt")
    _git(
        a,
        "-c",
        "user.name=test",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "-q",
        "-m",
        "initial",
    )
    head = _git(a, "rev-parse", "HEAD")
    audit = data / "audit"
    audit.mkdir()
    goal = GoalStore(audit).create("Task capability test", session_id="owner-1")
    tasks = TaskStore(audit)
    task = tasks.create(goal.id, "Test Task", acceptance=["bounded edit"])
    tasks.update(goal.id, task.task_id, status="in_progress")
    lanes = LaneStore(audit, lock_strict=True, enforce_cross_goal=True, repo_root=tmp_path)
    lane = lanes.create(
        branch="task",
        worktree=str(a),
        base_main_sha=head,
        goal_id=goal.id,
        owner_session_id="owner-1",
        paths=["source.txt"],
    )
    row = lanes.update(lane.lane_id, expected_version=1, status="active", head_sha=head)
    claims = TaskLeaseClaims(
        "lease-12345678",
        goal.id,
        task.task_id,
        "owner-1",
        "agent-1",
        lane.lane_id,
        1,
        datetime.now(UTC) + timedelta(hours=1),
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
    return a, b, host, data, lanes, claims, row


@pytest.mark.parametrize("status", ["verifying", "merging"])
def test_closing_lane_resumes_review_only_and_never_development(active_binding, status):
    from llm_loop.core.message import ToolCall
    from llm_loop.tools.registry import ToolRegistry

    a, b, host, data, lanes, claims, row = active_binding
    row = lanes.update(claims.lane_id, expected_version=row["version"], status="verifying")
    if status == "merging":
        row = lanes.update(claims.lane_id, expected_version=row["version"], status="merging")
    ctx = resolve_task_execution_for_run(
        session_id="owner-1", workspace_root=str(a), data_dir=str(data), authority_root=host,
    )
    assert isinstance(ctx, ReviewContinuationExecution)
    sid = current_session_id.set("owner-1")
    token = current_task_execution.set(ctx)
    try:
        ctx.authorize_review_tool("subagent_result", {"child_id": "existing"})
        ctx.authorize_review_tool("verify_receipt_request", {"lane_id": claims.lane_id})
        with pytest.raises(TaskExecutionError, match="task_review_only"):
            ctx.authorize_review_tool("verify_receipt_request", {"lane_id": "another"})
        with pytest.raises(TaskExecutionError, match="task_lane_cas_conflict"):
            ctx.authorize_file(str(b / "new.txt"), "write")
        result = ToolRegistry().execute(ToolCall("denied", "execute_command", {"command": "echo denied"}))
        assert result.status == ToolResultStatus.UNAUTHORIZED
        assert "task_review_only" in result.content
        with pytest.raises(TaskExecutionError, match="task_review_only"):
            ctx.authorize_review_tool("lane_update", {"lane_id": claims.lane_id, "status": "active"})
    finally:
        current_task_execution.reset(token)
        current_session_id.reset(sid)


def test_closing_review_continuation_rechecks_revocation_and_lane_cas(active_binding, monkeypatch):
    from llm_loop.tools.task_authority import TaskAuthorityError

    a, _, host, data, lanes, claims, row = active_binding
    row = lanes.update(claims.lane_id, expected_version=row["version"], status="verifying")
    ctx = resolve_task_execution_for_run(
        session_id="owner-1", workspace_root=str(a), data_dir=str(data), authority_root=host,
    )
    assert isinstance(ctx, ReviewContinuationExecution)
    sid = current_session_id.set("owner-1")
    token = current_task_execution.set(ctx)
    try:
        with monkeypatch.context() as m:
            def revoked(*_args):
                raise TaskAuthorityError("authority_no_active_lease")
            m.setattr(ctx.authority, "discover_for_session", revoked)
            with pytest.raises(TaskExecutionError, match="authority_no_active_lease"):
                ctx.authorize_review_tool("subagent_result", {})
        # Owner 2026-12-15: this Run's own provable rework (verifying → active,
        # same candidate head, exactly one forward CAS version) re-binds the
        # cursor for the bounded review surface instead of locking the Run out.
        reworked = lanes.update(claims.lane_id, expected_version=row["version"], status="active")
        assert ctx.authorize_review_tool("subagent_result", {}) is None
        assert ctx.git_cas == (reworked["version"], row["head_sha"])
        # A candidate move is still never adopted: real drift stays a hard denial.
        lanes.update(claims.lane_id, expected_version=reworked["version"], head_sha="f" * 40)
        with pytest.raises(TaskExecutionError, match="task_lane_cas_conflict"):
            ctx.authorize_review_tool("subagent_result", {})
    finally:
        current_task_execution.reset(token)
        current_session_id.reset(sid)


def test_own_rework_keeps_bounded_review_surface_and_denies_development(active_binding):
    ctx, claims, row, sid, token = _verifying_continuation(active_binding)
    lanes = active_binding[4]
    try:
        reworked = lanes.update(claims.lane_id, expected_version=row["version"], status="active")
        # Waiting on an existing child / human decision is zero-effect.
        assert ctx.authorize_review_tool("subagent_result", {"child_id": "c"}) is None
        assert ctx.authorize_review_tool("escalation_wait", {"request_id": "r"}) is None
        assert ctx.git_cas == (reworked["version"], row["head_sha"])
        # Frozen-candidate operations and every development call stay denied.
        for name, args in (
            ("lane_queue_submit", {"lane_id": claims.lane_id}),
            ("lane_queue_confirm", {"lane_id": claims.lane_id, "action": "confirm"}),
            ("merge_review_start", {"lane_id": claims.lane_id}),
            ("verify_receipt_request", {"lane_id": claims.lane_id}),
            ("execute_command", {"command": "echo hi"}),
            ("edit_file", {"path": "source.txt"}),
            ("task_git_commit", {"paths": ["source.txt"], "message": "x"}),
        ):
            with pytest.raises(TaskExecutionError, match="task_review_only"):
                ctx.authorize_review_tool(name, args)
        # A candidate move after the rework is not a provable rework receipt.
        lanes.update(claims.lane_id, expected_version=reworked["version"], head_sha="f" * 40)
        with pytest.raises(TaskExecutionError, match="task_lane_cas_conflict"):
            ctx.authorize_review_tool("subagent_result", {"child_id": "c"})
    finally:
        current_task_execution.reset(token)
        current_session_id.reset(sid)


def test_closing_run_reads_frozen_candidate_but_never_writes(active_binding):
    ctx, claims, row, sid, token = _verifying_continuation(active_binding)
    a, _b, _host, _data, lanes, _claims, _row = active_binding
    try:
        # The review surface already admits read_file for a frozen Lane; the file
        # layer must not contradict it with an active-only status gate.
        assert ctx.authorize_file(str(a / "source.txt"), "read") == str(a)
        assert ctx.git_cas == (row["version"], row["head_sha"])
        for verb in ("write", "create", "rename", "delete"):
            with pytest.raises(TaskExecutionError, match="task_lane_cas_conflict"):
                ctx.authorize_file(str(a / "source.txt"), verb)
        # A closing Run never adopts a different candidate head, not even to read.
        lanes.update(claims.lane_id, expected_version=ctx.git_cas[0], head_sha="f" * 40)
        with pytest.raises(TaskExecutionError, match="task_lane_cas_conflict"):
            ctx.authorize_file(str(a / "source.txt"), "read")
    finally:
        current_task_execution.reset(token)
        current_session_id.reset(sid)


def test_closing_run_read_denied_when_lease_revoked(active_binding, monkeypatch):
    from llm_loop.tools.task_authority import TaskAuthorityError

    ctx, _claims, _row, sid, token = _verifying_continuation(active_binding)
    a = active_binding[0]
    try:
        def revoked(*_args, **_kwargs):
            raise TaskAuthorityError("authority_lease_revoked")

        # A revoked lease denies even a read: the file layer re-verifies the
        # signed lease for the exact target and verb.
        monkeypatch.setattr(ctx.authority, "verify", revoked)
        with pytest.raises(TaskExecutionError, match="authority_lease_revoked"):
            ctx.authorize_file(str(a / "source.txt"), "read")
    finally:
        current_task_execution.reset(token)
        current_session_id.reset(sid)


@pytest.fixture
def closing_delivery(active_binding):
    a, _, host, data, lanes, claims, row = active_binding
    base = row["head_sha"]
    _git(a, "branch", "main", base)
    (a / "source.txt").write_text("version two")
    _git(a, "add", "source.txt")
    _git(a, "-c", "user.name=test", "-c", "user.email=test@example.invalid",
         "commit", "-q", "-m", "candidate")
    head = _git(a, "rev-parse", "HEAD")
    row = lanes.update(claims.lane_id, expected_version=row["version"],
                       status="verifying", head_sha=head)
    ctx = resolve_task_execution_for_run(
        session_id="owner-1", workspace_root=str(a), data_dir=str(data), authority_root=host,
    )
    assert isinstance(ctx, ReviewContinuationExecution)
    audit = data / "audit"
    queue = MergeQueueStore(audit, repo_root=str(a), main_ref="refs/heads/main")
    ref = f"{claims.lane_id}:{base[:8]}"
    args = {"lane_id": claims.lane_id, "verify_ref": ref}
    sid = current_session_id.set("owner-1")
    token = current_task_execution.set(ctx)
    try:
        yield SimpleNamespace(a=a, audit=audit, data=data, host=host, lanes=lanes, row=row, ctx=ctx,
                              base=base, head=head, ref=ref, args=args, queue=queue)
    finally:
        current_task_execution.reset(token)
        current_session_id.reset(sid)


def _delivery_receipt(d, **overrides):
    fields = dict(lane_id=d.row["lane_id"], base_sha=d.base, head_sha=d.head,
                  scope="local_merge", result="pass", ttl_s=3600,
                  reviewer="test-independent-reviewer", evidence="host-review:test:approved")
    fields.update(overrides)
    return issue_verify_receipt(d.audit / "verify_receipts.jsonl", **fields)


def test_signed_closing_delivery_runs_real_queue_and_exact_git_postcondition(closing_delivery):
    from llm_loop.core.message import ToolCall
    from llm_loop.tools.registry import ToolRegistry

    d = closing_delivery
    _delivery_receipt(d)
    # Deliberately supply a different Host default. The restricted path must
    # use the actual signed worktree and audit store, never this default.
    host = SimpleNamespace(workspace_root="/not-the-signed-repo", audit_dir="/not-the-signed-audit")
    registry = ToolRegistry()
    registry.register(SimpleNamespace(
        name="lane_queue_submit", execute=lambda **args: run_lane_queue_submit(None, host, args),
    ))
    registry.register(SimpleNamespace(
        name="lane_queue_confirm", execute=lambda **args: run_lane_queue_confirm(None, host, args),
    ))
    assert registry.execute(ToolCall("submit", "lane_queue_submit", d.args)).status == ToolResultStatus.SUCCESS
    row = d.queue.get(d.row["lane_id"])
    assert row["status"] == "ready_for_confirm"
    assert row["last_preflight"]["verdict"] == "pass"
    confirm = dict(lane_id=d.row["lane_id"], action="confirm", expected_version=row["version"])
    # Reconstruct the signed closing context in a fresh Run.
    resumed = resolve_task_execution_for_run(
        session_id="owner-1", workspace_root=str(d.a), data_dir=str(d.data), authority_root=d.host,
    )
    current_task_execution.set(resumed)
    assert registry.execute(ToolCall("confirm", "lane_queue_confirm", confirm)).status == ToolResultStatus.SUCCESS
    row = d.queue.get(d.row["lane_id"])
    assert row["status"] == "merging"
    done = dict(lane_id=d.row["lane_id"], action="done", expected_version=row["version"],
                merge_commit=d.head)
    assert run_lane_queue_confirm(None, host, done).status != ToolResultStatus.SUCCESS
    assert d.queue.get(d.row["lane_id"])["status"] == "merging"
    # Trusted operator's exact CAS, not an Agent shell capability.
    _git(d.a, "update-ref", "refs/heads/main", d.head, d.base)
    resumed = resolve_task_execution_for_run(
        session_id="owner-1", workspace_root=str(d.a), data_dir=str(d.data), authority_root=d.host,
    )
    current_task_execution.set(resumed)
    assert registry.execute(ToolCall("done", "lane_queue_confirm", done)).status == ToolResultStatus.SUCCESS
    assert d.queue.get(d.row["lane_id"])["status"] == "merged"
    assert d.lanes.get(d.row["lane_id"])["status"] == "merged"
    assert _git(d.a, "rev-parse", "refs/heads/main") == d.head


@pytest.mark.parametrize("overrides", [
    None, {"scope": "remote_merge"}, {"head_sha": "a" * 40},
    {"result": "fail"}, {"ttl_s": -1}, {"evidence": "legacy-self-report"},
])
def test_closing_delivery_rejects_unqualified_receipt(closing_delivery, overrides):
    d = closing_delivery
    if overrides is not None:
        _delivery_receipt(d, **overrides)
    with pytest.raises(TaskExecutionError, match="task_delivery_receipt_invalid"):
        d.ctx.authorize_review_tool("lane_queue_submit", d.args)
    assert d.queue.get(d.row["lane_id"]) is None


@pytest.mark.parametrize("override", [
    {"lane_id": "lane-00000000"}, {"repo_root": "/tmp"},
    {"head_sha": "a" * 40}, {"base_main_sha": "a" * 40},
    {"paths": []}, {"branch": "main"}, {"verify_ref": "other"},
    {"slot_owner": "other"},
])
def test_closing_delivery_rejects_argument_substitution(closing_delivery, override):
    d = closing_delivery
    _delivery_receipt(d)
    with pytest.raises(TaskExecutionError):
        d.ctx.authorize_review_tool("lane_queue_submit", {**d.args, **override})
    assert d.queue.get(d.row["lane_id"]) is None


@pytest.mark.parametrize("mutation", ["dirty", "main", "branch", "head"])
def test_closing_delivery_rechecks_physical_git(closing_delivery, mutation):
    d = closing_delivery
    _delivery_receipt(d)
    if mutation == "dirty":
        (d.a / "source.txt").write_text("unreviewed")
    elif mutation == "main":
        _git(d.a, "update-ref", "refs/heads/main", d.head, d.base)
    elif mutation == "branch":
        _git(d.a, "checkout", "-q", "--detach", d.head)
        _git(d.a, "update-ref", "refs/heads/task", d.base, d.head)
    else:
        _git(d.a, "checkout", "-q", "--detach", d.base)
    with pytest.raises(TaskExecutionError, match="task_delivery_git_cas_conflict"):
        d.ctx.authorize_review_tool("lane_queue_submit", d.args)


def test_closing_delivery_rejects_stale_queue_and_false_done(closing_delivery):
    d = closing_delivery
    _delivery_receipt(d)
    host = SimpleNamespace()
    assert run_lane_queue_submit(None, host, d.args).status == ToolResultStatus.SUCCESS
    row = d.queue.get(d.row["lane_id"])
    confirm = dict(lane_id=d.row["lane_id"], action="confirm", expected_version=row["version"])
    with pytest.raises(TaskExecutionError, match="task_delivery_queue_cas_conflict"):
        d.ctx.authorize_review_tool("lane_queue_confirm", {**confirm, "expected_version": 1})
    with pytest.raises(TaskExecutionError):
        d.ctx.authorize_review_tool("lane_queue_confirm", {**confirm, "action": "done",
                                                          "merge_commit": d.head})
    _delivery_receipt(d, ttl_s=-1)
    with pytest.raises(TaskExecutionError, match="task_delivery_receipt_invalid"):
        d.ctx.authorize_review_tool("lane_queue_confirm", confirm)
    assert d.queue.get(d.row["lane_id"])["status"] == "ready_for_confirm"


# --- V13 P0-3 narrow re-review reuse contract (pure, default OFF) ---

from llm_loop.tools.review_continuation import (  # noqa: E402
    ReviewUnitEvidence,
    plan_narrow_rereview,
)

_HEAD = "a" * 40
_TREE = "t" * 64


def _unit(oid="u1", head=_HEAD, material="m" * 8, policy="p1", verdict="pass", p0=0, p1=0):
    return ReviewUnitEvidence(
        obligation_id=oid, candidate_head_sha=head, material_sha256=material,
        policy_version=policy, verdict=verdict, p0_count=p0, p1_count=p1,
    )


def _plan(units, **overrides):
    kwargs = dict(
        prior_units=units, current_head_sha=_HEAD, current_tree_sha256=_TREE,
        policy_version="p1", base_advanced=False,
    )
    kwargs.update(overrides)
    return plan_narrow_rereview(**kwargs)


def test_narrow_rereview_reuses_identical_candidate_and_policy():
    plan = _plan((_unit("u1"), _unit("u2")))
    assert plan.reuse_units == ("u1", "u2")
    assert plan.rereview_units == () and plan.allowed


def test_narrow_rereview_missing_candidate_identity_fails_closed():
    plan = _plan((_unit("u1"),), current_head_sha="")
    assert plan.reuse_units == () and plan.rereview_units == ("u1",)
    assert plan.reason_codes == ("candidate_identity_missing",) and not plan.allowed


def test_narrow_rereview_empty_prior_evidence_fails_closed():
    plan = _plan(())
    assert (plan.reuse_units, plan.rereview_units) == ((), ())
    assert plan.reason_codes == ("no_prior_evidence",) and not plan.allowed


@pytest.mark.parametrize("unit", [
    _unit("u1", verdict="revise"),
    _unit("u1", p0=1),
    _unit("u1", p1=1),
])
def test_narrow_rereview_non_pass_or_open_findings_must_be_rereviewed(unit):
    plan = _plan((unit,))
    assert plan.reuse_units == () and plan.rereview_units == ("u1",)
    assert plan.reason_codes == ("u1:prior_verdict_not_pass",)


def test_narrow_rereview_malformed_identity_fails_closed_per_unit():
    plan = _plan((_unit("u1", head=""), _unit("u2")))
    assert plan.reuse_units == ("u2",)
    assert plan.rereview_units == ("u1",)
    assert plan.reason_codes == ("u1:unit_identity_malformed",)


def test_narrow_rereview_policy_change_rereviews_affected_unit():
    plan = _plan((_unit("u1", policy="p0"), _unit("u2")))
    assert plan.reuse_units == ("u2",)
    assert plan.rereview_units == ("u1",)
    assert plan.reason_codes == ("u1:policy_version_changed",)


def test_narrow_rereview_candidate_change_without_base_advance_rereviews():
    plan = _plan((_unit("u1"),), current_head_sha="b" * 40)
    assert plan.reuse_units == () and plan.rereview_units == ("u1",)
    assert plan.reason_codes == ("u1:candidate_changed_not_base_advance",)


def test_narrow_rereview_disjoint_base_advance_reuses_only_provable_units():
    plan = _plan(
        (_unit("keep"), _unit("touch"), _unit("unknown")),
        current_head_sha="b" * 40, base_advanced=True,
        unit_paths_by_obligation={
            "keep": ("docs/x.md",),
            "touch": ("src/llm_loop/tools/review_continuation.py",),
        },
        current_changed_paths=("src/llm_loop/tools/review_continuation.py",),
    )
    assert plan.reuse_units == ("keep",)
    assert plan.rereview_units == ("touch", "unknown")
    assert plan.reason_codes == (
        "touch:affected_by_base_advance", "unknown:unit_paths_unknown_fail_closed",
    )


def test_narrow_rereview_default_constant_stays_off():
    from llm_loop.tools.review_continuation import V13_NARROW_REREVIEW_ENABLED
    assert V13_NARROW_REREVIEW_ENABLED is False


# --- V13 narrow re-review runtime identity binding (candidate, default OFF) ---


def _verifying_ctx(active_binding):
    a, _, host, data, lanes, claims, row = active_binding
    row = lanes.update(claims.lane_id, expected_version=row["version"], status="verifying")
    ctx = resolve_task_execution_for_run(
        session_id="owner-1", workspace_root=str(a), data_dir=str(data), authority_root=host,
    )
    assert isinstance(ctx, ReviewContinuationExecution)
    return a, lanes, claims, row, ctx


def test_narrow_rereview_identity_disabled_by_default(active_binding):
    _, lanes, claims, _, ctx = _verifying_ctx(active_binding)
    sid = current_session_id.set("owner-1")
    token = current_task_execution.set(ctx)
    try:
        with pytest.raises(TaskExecutionError, match="task_narrow_rereview_disabled"):
            ctx.narrow_rereview_identity(policy_version="p1")
    finally:
        current_task_execution.reset(token)
        current_session_id.reset(sid)


def test_narrow_rereview_identity_freezes_live_head_and_tree(active_binding, monkeypatch):
    import llm_loop.tools.review_continuation as module

    a, _, claims, _, ctx = _verifying_ctx(active_binding)
    monkeypatch.setattr(module, "V13_NARROW_REREVIEW_ENABLED", True)
    sid = current_session_id.set("owner-1")
    token = current_task_execution.set(ctx)
    try:
        identity = ctx.narrow_rereview_identity(policy_version="p1")
    finally:
        current_task_execution.reset(token)
        current_session_id.reset(sid)
    assert identity["lane_id"] == claims.lane_id
    assert identity["head_sha"] == _git(a, "rev-parse", "HEAD")
    assert identity["tree_sha256"] == _git(a, "rev-parse", "HEAD^{tree}")
    assert identity["paths"] == ["source.txt"]
    assert identity["policy_version"] == "p1"


def test_narrow_rereview_identity_rejects_lane_cas_drift(active_binding, monkeypatch):
    import llm_loop.tools.review_continuation as module

    _, lanes, claims, row, ctx = _verifying_ctx(active_binding)
    lanes.update(claims.lane_id, expected_version=row["version"], head_sha="f" * 40)
    monkeypatch.setattr(module, "V13_NARROW_REREVIEW_ENABLED", True)
    sid = current_session_id.set("owner-1")
    token = current_task_execution.set(ctx)
    try:
        with pytest.raises(TaskExecutionError, match="task_lane_cas_conflict"):
            ctx.narrow_rereview_identity(policy_version="p1")
    finally:
        current_task_execution.reset(token)
        current_session_id.reset(sid)


def test_bind_narrow_rereview_round_trip():
    from llm_loop.tools.review_continuation import (
        NarrowRereviewerBinding,
        NarrowRereviewPlan,
        bind_narrow_rereview,
    )

    plan = NarrowRereviewPlan(reuse_units=("u0",), rereview_units=("u1",),
                              reason_codes=(), allowed=True)
    identity = {"lane_id": "lane-x", "head_sha": "h" * 40,
                "tree_sha256": "t" * 40, "policy_version": "p1"}
    binding = NarrowRereviewerBinding(
        lane_id="lane-x", head_sha="h" * 40, tree_sha256="t" * 40,
        rereview_units=("u1",), policy_version="p1")
    assert bind_narrow_rereview(plan, identity, binding) == (True, ())


def test_bind_narrow_rereview_mismatches_fail_closed():
    from llm_loop.tools.review_continuation import (
        NarrowRereviewerBinding,
        NarrowRereviewPlan,
        bind_narrow_rereview,
    )

    plan = NarrowRereviewPlan(reuse_units=(), rereview_units=("u1",),
                              reason_codes=(), allowed=True)
    identity = {"lane_id": "lane-x", "head_sha": "h" * 40,
                "tree_sha256": "t" * 40, "policy_version": "p1"}
    base = dict(lane_id="lane-x", head_sha="h" * 40, tree_sha256="t" * 40,
                rereview_units=("u1",), policy_version="p1")
    assert bind_narrow_rereview(
        plan, identity, NarrowRereviewerBinding(**{**base, "lane_id": "other"}),
    ) == (False, ("lane_id_mismatch",))
    assert bind_narrow_rereview(
        plan, identity, NarrowRereviewerBinding(**{**base, "head_sha": "0" * 40}),
    ) == (False, ("head_sha_mismatch",))
    assert bind_narrow_rereview(
        plan, identity, NarrowRereviewerBinding(**{**base, "tree_sha256": "0" * 40}),
    ) == (False, ("tree_sha256_mismatch",))
    assert bind_narrow_rereview(
        plan, identity, NarrowRereviewerBinding(**{**base, "rereview_units": ("u2",)}),
    ) == (False, ("rereview_scope_mismatch",))
    assert bind_narrow_rereview(
        plan, identity, NarrowRereviewerBinding(**{**base, "policy_version": "p2"}),
    ) == (False, ("policy_version_mismatch",))
    not_allowed = NarrowRereviewPlan(reuse_units=(), rereview_units=("u1",),
                                     reason_codes=("x",), allowed=False)
    bound, reasons = bind_narrow_rereview(
        not_allowed, identity, NarrowRereviewerBinding(**base))
    assert bound is False
    assert reasons == ("plan_not_allowed",)


def _verdict_binding():
    from llm_loop.tools.review_continuation import NarrowRereviewerBinding

    return NarrowRereviewerBinding(
        lane_id="lane-x", head_sha="a" * 40, tree_sha256="b" * 64,
        rereview_units=("u1", "u2"), policy_version="p1",
    )


def test_narrow_rereview_verdict_binds_dispatched_identity():
    from llm_loop.tools.review_continuation import (
        NarrowRereviewVerdict,
        verify_narrow_rereview_verdict,
    )

    verdict = NarrowRereviewVerdict(
        lane_id="lane-x", head_sha="a" * 40, tree_sha256="b" * 64,
        policy_version="p1", unit_verdicts={"u1": "pass", "u2": "revise"},
        p0_count=0, p1_count=1,
    )
    ok, reasons = verify_narrow_rereview_verdict(_verdict_binding(), verdict)
    assert ok is True
    assert reasons == ()


def test_narrow_rereview_verdict_drift_fails_closed_per_key():
    from llm_loop.tools.review_continuation import (
        NarrowRereviewVerdict,
        verify_narrow_rereview_verdict,
    )

    binding = _verdict_binding()
    base = {
        "lane_id": "lane-x", "head_sha": "a" * 40, "tree_sha256": "b" * 64,
        "policy_version": "p1",
        "unit_verdicts": {"u1": "pass", "u2": "revise"},
        "p0_count": 0, "p1_count": 1,
    }
    drifts = {
        "lane_id": "lane-y",
        "head_sha": "c" * 40,
        "tree_sha256": "d" * 64,
        "policy_version": "p2",
    }
    for field, wrong in drifts.items():
        verdict = NarrowRereviewVerdict(**{**base, field: wrong})
        ok, reasons = verify_narrow_rereview_verdict(binding, verdict)
        assert ok is False and reasons == (f"{field}_mismatch",), (field, reasons)
    verdict = NarrowRereviewVerdict(
        **{**base, "unit_verdicts": {"u1": "pass"}})
    ok, reasons = verify_narrow_rereview_verdict(binding, verdict)
    assert ok is False and reasons == ("verdict_scope_mismatch",)
    verdict = NarrowRereviewVerdict(
        **{**base, "unit_verdicts": {"u1": "pass", "u2": "maybe"}})
    ok, reasons = verify_narrow_rereview_verdict(binding, verdict)
    assert ok is False and reasons == ("unit_verdict_invalid",)
    verdict = NarrowRereviewVerdict(**{**base, "p1_count": -1})
    ok, reasons = verify_narrow_rereview_verdict(binding, verdict)
    assert ok is False and reasons == ("verdict_counts_invalid",)
    ok, reasons = verify_narrow_rereview_verdict(binding, {"lane_id": "lane-x"})
    assert ok is False and reasons == ("verdict_malformed",)


# --- Owner 2026-12-15: a signed Run that moved its own Lane back to ``active``
# must still be able to observe state and settle its obligations. Blocking
# read-only state/settlement queries is a false denial; identity, lease,
# Goal/Task state, Lane ownership and every effectful tool stay security-
# necessary denials.


def _verifying_continuation(active_binding):
    a, _, host, data, lanes, claims, _row = active_binding
    current = lanes.get(claims.lane_id)
    row = lanes.update(claims.lane_id, expected_version=current["version"], status="verifying")
    ctx = resolve_task_execution_for_run(
        session_id="owner-1", workspace_root=str(a), data_dir=str(data), authority_root=host,
    )
    assert isinstance(ctx, ReviewContinuationExecution)
    sid = current_session_id.set("owner-1")
    token = current_task_execution.set(ctx)
    return ctx, claims, row, sid, token


def test_observation_and_settlement_survive_review_to_active_rework(active_binding):
    ctx, claims, row, sid, token = _verifying_continuation(active_binding)
    try:
        # The Run itself moves its Lane back to active so the rework can start.
        active_binding[4].update(claims.lane_id, expected_version=ctx.git_cas[0], status="active")
        for name, args in (
            ("task_state", {"action": "read"}),
            ("task_state", {"action": "recent_tools"}),
            ("job_output", {"job_id": "job-1"}),
            ("settlement_pending", {}),
            ("settlement_submit", {"work_unit_id": "TASK-1", "items": []}),
            ("search_records", {"kind": "all", "query": "x"}),
            ("event_stream", {}),
            ("get_goal", {}),
            ("task_frontier", {}),
            ("task_get", {"task_id": "t"}),
            ("coordination_status", {}),
            ("lane_queue_status", {}),
            ("verify_path_scope", {}),
            ("read_file", {"path": "source.txt"}),
            ("get_tool_schema", {"tool_name": "x"}),
        ):
            assert ctx.authorize_review_tool(name, args) is None, name
        # Security-necessary denials: every effectful / state-changing call.
        for name, args in (
            ("execute_command", {"command": "echo hi"}),
            ("edit_file", {"path": "source.txt"}),
            ("task_git_commit", {"paths": ["source.txt"], "message": "x"}),
            ("task_state", {"action": "save", "state": "x"}),
            ("task_state", {"action": "clear"}),
            ("lane_queue_confirm", {"lane_id": claims.lane_id, "action": "done"}),
            ("review_admission", {"action": "status", "child_id": "c"}),
            ("lane_update", {"lane_id": claims.lane_id, "status": "active"}),
        ):
            with pytest.raises(TaskExecutionError):
                ctx.authorize_review_tool(name, args)
        # No denied call moved the Run cursor.
        assert ctx.git_cas == (row["version"], row["head_sha"])
    finally:
        current_task_execution.reset(token)
        current_session_id.reset(sid)


def test_observation_still_requires_signed_lease_and_lane_ownership(active_binding):
    from llm_loop.tools.task_authority import TaskAuthorityError

    ctx, _claims, _row, sid, token = _verifying_continuation(active_binding)
    try:
        class _Refusing:
            def discover_for_session(self, session_id):
                raise TaskAuthorityError("authority_lease_revoked")

            def verify(self, lease_id, request):
                raise TaskAuthorityError("authority_lease_revoked")

        object.__setattr__(ctx, "authority", _Refusing())
        for name, args in (
            ("settlement_pending", {}),
            ("task_state", {"action": "read"}),
            ("get_goal", {}),
        ):
            with pytest.raises(TaskExecutionError, match="authority_lease_revoked"):
                ctx.authorize_review_tool(name, args)
    finally:
        current_task_execution.reset(token)
        current_session_id.reset(sid)

    ctx2, _claims2, _row2, sid2, token2 = _verifying_continuation(active_binding)
    try:
        class _ForeignLanes:
            """The same ledger, as observed by a lane that is no longer ours."""

            def __init__(self, inner):
                self._inner = inner

            def get(self, lane_id):
                row = self._inner.get(lane_id)
                return {**row, "owner_session_id": "owner-2"} if row else row

        object.__setattr__(ctx2, "lanes", _ForeignLanes(ctx2.lanes))
        with pytest.raises(TaskExecutionError, match="task_lane_cas_conflict"):
            ctx2.authorize_review_tool("settlement_pending", {})
    finally:
        current_task_execution.reset(token2)
        current_session_id.reset(sid2)
