"""Trusted Host Task activation: session binding, Lane/Git CAS and Run ContextVar."""

from __future__ import annotations

import json
import subprocess
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from llm_loop.core.message import ToolResultStatus
from llm_loop.core.run_context import (
    current_session_id,
    current_task_execution,
    current_workspace_root,
)
from llm_loop.core.task_capabilities import CapabilityResource, TaskLeaseClaims
from llm_loop.introspection.goal import GoalStore
from llm_loop.introspection.lane import LaneStore
from llm_loop.introspection.task_store import TaskStore
from llm_loop.tools.builtin.task_git_commit import TaskGitCommitTool
from llm_loop.tools.task_authority import TaskAuthorityError
from llm_loop.tools.task_execution import TaskExecutionError
from llm_loop.tools.task_runtime import (
    TaskRuntimeActivationError,
    resolve_signed_run_workspace,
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


def test_missing_installation_keeps_legacy_context(tmp_path):
    assert (
        resolve_task_execution_for_run(
            session_id="owner-1",
            workspace_root=str(tmp_path),
            data_dir=str(tmp_path),
            authority_root=tmp_path / "not-installed",
        )
        is None
    )


def test_partially_installed_host_keeps_legacy_without_grant(tmp_path):
    root = tmp_path / "host-partial"
    root.mkdir()
    assert (
        resolve_task_execution_for_run(
            session_id="owner-1",
            workspace_root=str(tmp_path),
            data_dir=str(tmp_path),
            authority_root=root,
        )
        is None
    )


def test_partial_host_anchor_never_downgrades_to_legacy(tmp_path):
    root = tmp_path / "host-partial"
    root.mkdir()
    (root / "trust.json").write_text("incomplete")
    with pytest.raises(TaskRuntimeActivationError, match="task_authority_bootstrap_incomplete"):
        resolve_task_execution_for_run(
            session_id="owner-1", workspace_root=str(tmp_path),
            data_dir=str(tmp_path), authority_root=root,
        )
    (root / "trust.json").unlink()
    (root / "bindings").mkdir()
    with pytest.raises(TaskRuntimeActivationError, match="task_authority_bootstrap_incomplete"):
        resolve_task_execution_for_run(
            session_id="owner-1", workspace_root=str(tmp_path),
            data_dir=str(tmp_path), authority_root=root,
        )


def test_signed_session_binding_activates_only_matching_lane_and_head(active_binding):
    a, b, host, data, _lanes, claims, row = active_binding
    ctx = resolve_task_execution_for_run(
        session_id="owner-1",
        workspace_root=str(a),
        data_dir=str(data),
        authority_root=host,
    )
    assert ctx is not None
    assert ctx.lease_id == claims.lease_id
    assert ctx.lane_version == row["version"]
    sid = current_session_id.set("owner-1")
    ws = current_workspace_root.set(str(a))
    task = current_task_execution.set(ctx)
    try:
        assert ctx.authorize_file(str(b / "new.txt"), "write") == str(b)
    finally:
        current_task_execution.reset(task)
        current_workspace_root.reset(ws)
        current_session_id.reset(sid)


def test_runtime_file_and_app_authorization_after_managed_commit(active_binding):
    a, b, host, data, lanes, _claims, row = active_binding
    (data / "audit" / "git-locks").mkdir()
    ctx = resolve_task_execution_for_run(
        session_id="owner-1", workspace_root=str(a), data_dir=str(data),
        authority_root=host,
    )
    assert ctx is not None
    sid = current_session_id.set("owner-1")
    ws = current_workspace_root.set(str(a))
    token = current_task_execution.set(ctx)
    try:
        (a / "source.txt").write_text("version two")
        result = TaskGitCommitTool().execute(paths=["source.txt"], message="feat: bounded")
        assert result.status == ToolResultStatus.SUCCESS, result.content
        assert ctx.git_cas == (row["version"] + 1, _git(a, "rev-parse", "HEAD"))
        assert ctx.authorize_file(str(b / "new.txt"), "write") == str(b)
        ctx.authorize_app("com.microsoft.VSCode", os_permission_granted=True, backend_supported=True)
        # A later external ledger change is NOT adopted into the Run cursor.
        lanes.update(ctx.lane_id, expected_version=ctx.git_cas[0], status="verifying")
        with pytest.raises(TaskExecutionError, match="task_lane_cas_conflict"):
            ctx.authorize_file(str(b / "new.txt"), "write")
    finally:
        current_task_execution.reset(token)
        current_workspace_root.reset(ws)
        current_session_id.reset(sid)


def test_wrong_workspace_or_git_head_fails_closed(active_binding):
    a, b, host, data, _lanes, _claims, _row = active_binding
    with pytest.raises(TaskRuntimeActivationError, match="task_lane_binding_mismatch"):
        resolve_task_execution_for_run(
            session_id="owner-1",
            workspace_root=str(b),
            data_dir=str(data),
            authority_root=host,
        )
    (a / "source.txt").write_text("version two")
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
        "new head",
    )
    with pytest.raises(TaskRuntimeActivationError, match="task_git_head_cas_conflict"):
        resolve_task_execution_for_run(
            session_id="owner-1",
            workspace_root=str(a),
            data_dir=str(data),
            authority_root=host,
        )


def test_signed_exact_app_requires_tcc_and_fresh_lane(active_binding):
    a, _b, host, data, lanes, _claims, row = active_binding
    ctx = resolve_task_execution_for_run(
        session_id="owner-1",
        workspace_root=str(a),
        data_dir=str(data),
        authority_root=host,
    )
    assert ctx is not None
    sid = current_session_id.set("owner-1")
    ws = current_workspace_root.set(str(a))
    task = current_task_execution.set(ctx)
    try:
        ctx.authorize_app("com.microsoft.VSCode", os_permission_granted=True, backend_supported=True)
        with pytest.raises(TaskExecutionError, match="task_os_tcc_required"):
            ctx.authorize_app("com.microsoft.VSCode", os_permission_granted=False, backend_supported=True)
        with pytest.raises(TaskExecutionError, match="capability_scope_missing"):
            ctx.authorize_app("com.apple.Terminal", os_permission_granted=True, backend_supported=True)
        lanes.update(ctx.lane_id, expected_version=row["version"], status="verifying")
        with pytest.raises(TaskExecutionError, match="task_lane_cas_conflict"):
            ctx.authorize_app("com.microsoft.VSCode", os_permission_granted=True, backend_supported=True)
    finally:
        current_task_execution.reset(task)
        current_workspace_root.reset(ws)
        current_session_id.reset(sid)


def test_task_terminal_transition_denies_all_new_effects(active_binding):
    a, b, host, data, _lanes, claims, _row = active_binding
    ctx = resolve_task_execution_for_run(
        session_id="owner-1", workspace_root=str(a),
        data_dir=str(data), authority_root=host,
    )
    assert ctx is not None
    sid = current_session_id.set("owner-1")
    ws = current_workspace_root.set(str(a))
    token = current_task_execution.set(ctx)
    try:
        TaskStore(data / "audit").update(
            claims.goal_id, claims.task_id, status="done",
        )
        with pytest.raises(TaskExecutionError, match="task_not_in_progress"):
            ctx.authorize_app("com.microsoft.VSCode", os_permission_granted=True, backend_supported=True)
        with pytest.raises(TaskExecutionError, match="task_not_in_progress"):
            ctx.authorize_file(str(b / "file.txt"), "write")
        with pytest.raises(TaskExecutionError, match="task_not_in_progress"):
            ctx.preflight("true", str(a), "sandbox-exec")
    finally:
        current_task_execution.reset(token)
        current_workspace_root.reset(ws)
        current_session_id.reset(sid)


def test_goal_blocked_or_task_done_denies_new_activation(active_binding):
    a, _b, host, data, _lanes, claims, _row = active_binding
    TaskStore(data / "audit").update(claims.goal_id, claims.task_id, status="done")
    with pytest.raises(TaskRuntimeActivationError, match="task_not_in_progress"):
        resolve_task_execution_for_run(
            session_id="owner-1", workspace_root=str(a),
            data_dir=str(data), authority_root=host,
        )
    GoalStore(data / "audit").update(
        claims.goal_id, "blocked", reason="Owner paused the Goal",
    )
    with pytest.raises(TaskRuntimeActivationError, match="task_goal_inactive_or_mismatch"):
        resolve_task_execution_for_run(
            session_id="owner-1", workspace_root=str(a),
            data_dir=str(data), authority_root=host,
        )


def test_loop_generator_resumes_with_task_context_and_resets(build_test_engine, monkeypatch):
    import llm_loop.tools.task_runtime as runtime

    sentinel = object()
    observed = []
    monkeypatch.setattr(runtime, "resolve_task_execution_for_run", lambda **kwargs: sentinel)
    engine, _llm = build_test_engine([{"content": "unused"}])

    def fake_inner(*args, **kwargs):
        observed.append(current_task_execution.get())
        yield "first"
        observed.append(current_task_execution.get())
        yield "second"
        observed.append(current_task_execution.get())
        return None

    monkeypatch.setattr(engine, "_run_stream_inner", fake_inner)
    stream = engine.run_stream("s1", "hello")
    assert next(stream) == "first"
    assert current_task_execution.get() is None
    assert next(stream) == "second"
    assert current_task_execution.get() is None
    with pytest.raises(StopIteration):
        next(stream)
    assert observed == [sentinel, sentinel, sentinel]
    assert current_task_execution.get() is None


def test_loop_invalid_binding_never_enters_provider(build_test_engine, monkeypatch):
    import llm_loop.tools.task_runtime as runtime

    def invalid(**kwargs):
        raise TaskRuntimeActivationError("authority_bindings_ambiguous")

    monkeypatch.setattr(runtime, "resolve_task_execution_for_run", invalid)
    engine, _llm = build_test_engine([{"content": "unused"}])
    entered = []
    monkeypatch.setattr(
        engine,
        "_run_stream_inner",
        lambda *args, **kwargs: entered.append(True),
    )
    with pytest.raises(TaskRuntimeActivationError, match="authority_bindings_ambiguous"):
        list(engine.run_stream("s1", "hello"))
    assert entered == []
    assert current_task_execution.get() is None


def _install_authority(monkeypatch, *, claims=None, error=None):
    """Swap the root-owned adapter for a deterministic test double."""
    import llm_loop.tools.task_runtime as runtime

    class Authority:
        def __init__(self, root):
            self.root = root

        def discover_for_session(self, session_id):
            if error is not None:
                raise error
            return claims

        def verify(self, lease_id, request):
            return claims

    monkeypatch.setattr(runtime, "RootOwnedTaskAuthority", Authority)


def _claims_with(claims, *, resources=None, parent_lease_id=None):
    return TaskLeaseClaims(
        claims.lease_id,
        claims.goal_id,
        claims.task_id,
        claims.owner_session_id,
        claims.agent_id,
        claims.lane_id,
        claims.revision,
        claims.expires_at,
        claims.resources if resources is None else resources,
        parent_lease_id=parent_lease_id,
    )


def test_bound_session_run_workspace_comes_from_signed_lane(active_binding):
    """The P0: a signed lane worktree that is not the ambient root must bind."""
    a, b, host, data, _lanes, claims, _row = active_binding
    # The wiring defect: the gate alone rejects any ambient root that is not
    # the lane worktree, so a signed lane in another worktree can never run.
    with pytest.raises(TaskRuntimeActivationError, match="task_lane_binding_mismatch"):
        resolve_task_execution_for_run(
            session_id="owner-1", workspace_root=str(b),
            data_dir=str(data), authority_root=host,
        )
    resolved = resolve_signed_run_workspace(
        session_id="owner-1", workspace_root=str(b),
        data_dir=str(data), authority_root=host,
    )
    assert resolved == str(a)
    ctx = resolve_task_execution_for_run(
        session_id="owner-1", workspace_root=resolved,
        data_dir=str(data), authority_root=host,
    )
    assert ctx is not None
    assert ctx.lane_id == claims.lane_id


def test_multi_resource_lease_binds_lane_worktree_not_ambient(active_binding):
    """Two writable signed roots stay legal; the trusted Lane decides which."""
    a, b, host, data, _lanes, _claims, _row = active_binding
    assert resolve_signed_run_workspace(
        session_id="owner-1", workspace_root=str(b),
        data_dir=str(data), authority_root=host,
    ) == str(a)


def test_unbound_session_keeps_ambient_workspace(active_binding, monkeypatch, tmp_path):
    _a, b, host, data, _lanes, _claims, _row = active_binding
    assert resolve_signed_run_workspace(
        session_id="owner-1", workspace_root=str(b),
        data_dir=str(data), authority_root=tmp_path / "not-installed",
    ) == str(b)
    empty = tmp_path / "host-empty"
    empty.mkdir()
    assert resolve_signed_run_workspace(
        session_id="owner-1", workspace_root=str(b),
        data_dir=str(data), authority_root=empty,
    ) == str(b)
    _install_authority(monkeypatch, claims=None)
    assert resolve_signed_run_workspace(
        session_id="owner-1", workspace_root=str(b),
        data_dir=str(data), authority_root=host,
    ) == str(b)


def test_partial_host_anchor_holds_workspace(active_binding, tmp_path):
    _a, b, _host, data, _lanes, _claims, _row = active_binding
    root = tmp_path / "host-partial"
    root.mkdir()
    (root / "trust.json").write_text("incomplete")
    with pytest.raises(TaskRuntimeActivationError, match="task_authority_bootstrap_incomplete"):
        resolve_signed_run_workspace(
            session_id="owner-1", workspace_root=str(b),
            data_dir=str(data), authority_root=root,
        )


@pytest.mark.parametrize(
    "reason_code",
    [
        "authority_lease_revoked",
        "authority_lease_expired_or_not_yet_valid",
        "authority_no_active_lease",
        "authority_lease_signature_invalid",
        "authority_bindings_ambiguous",
        "authority_binding_identity_invalid",
    ],
)
def test_bound_session_never_downgrades_to_ambient(active_binding, monkeypatch, reason_code):
    _a, b, host, data, _lanes, _claims, _row = active_binding
    _install_authority(monkeypatch, error=TaskAuthorityError(reason_code))
    with pytest.raises(TaskRuntimeActivationError, match=reason_code):
        resolve_signed_run_workspace(
            session_id="owner-1", workspace_root=str(b),
            data_dir=str(data), authority_root=host,
        )


def test_other_session_never_binds_lane_workspace(active_binding):
    _a, b, host, data, _lanes, _claims, _row = active_binding
    with pytest.raises(TaskRuntimeActivationError, match="task_lane_binding_mismatch"):
        resolve_signed_run_workspace(
            session_id="owner-2", workspace_root=str(b),
            data_dir=str(data), authority_root=host,
        )


def test_lane_worktree_must_be_signed_writable(active_binding, monkeypatch):
    """Ambient may be signed and writable; an unsigned lane root still HOLDs."""
    a, b, host, data, _lanes, claims, _row = active_binding
    readonly = _claims_with(
        claims,
        resources=(
            CapabilityResource("project", str(a), frozenset({"read"})),
            CapabilityResource("project", str(b), frozenset({"read", "write"})),
        ),
    )
    _install_authority(monkeypatch, claims=readonly)
    with pytest.raises(TaskRuntimeActivationError, match="task_workspace_not_signed"):
        resolve_signed_run_workspace(
            session_id="owner-1", workspace_root=str(b),
            data_dir=str(data), authority_root=host,
        )


def test_parent_lease_chain_holds_workspace(active_binding, monkeypatch):
    _a, b, host, data, _lanes, claims, _row = active_binding
    _install_authority(monkeypatch, claims=_claims_with(claims, parent_lease_id="lease-87654321"))
    with pytest.raises(TaskRuntimeActivationError, match="task_parent_lease_chain_unverified"):
        resolve_signed_run_workspace(
            session_id="owner-1", workspace_root=str(b),
            data_dir=str(data), authority_root=host,
        )


def test_resolver_rereads_authority_per_run(active_binding, monkeypatch):
    """No memoised authority or lane state: a later Run sees the new fact."""
    a, b, host, data, _lanes, _claims, _row = active_binding
    assert resolve_signed_run_workspace(
        session_id="owner-1", workspace_root=str(b),
        data_dir=str(data), authority_root=host,
    ) == str(a)
    _install_authority(monkeypatch, error=TaskAuthorityError("authority_lease_revoked"))
    with pytest.raises(TaskRuntimeActivationError, match="authority_lease_revoked"):
        resolve_signed_run_workspace(
            session_id="owner-1", workspace_root=str(b),
            data_dir=str(data), authority_root=host,
        )


def test_resolver_does_not_bypass_gate_head_cas(active_binding):
    """Binding the Run workspace never weakens the unchanged activation gate."""
    a, b, host, data, _lanes, _claims, _row = active_binding
    resolved = resolve_signed_run_workspace(
        session_id="owner-1", workspace_root=str(b),
        data_dir=str(data), authority_root=host,
    )
    assert resolved == str(a)
    (a / "source.txt").write_text("version two")
    _git(a, "add", "source.txt")
    _git(
        a, "-c", "user.name=test", "-c", "user.email=test@example.invalid",
        "commit", "-q", "-m", "second",
    )
    with pytest.raises(TaskRuntimeActivationError, match="task_git_head_cas_conflict"):
        resolve_task_execution_for_run(
            session_id="owner-1", workspace_root=resolved,
            data_dir=str(data), authority_root=host,
        )


def test_loop_run_workspace_follows_signed_lane(build_test_engine, monkeypatch, tmp_path):
    """Tool root, dispatch context and the gate all see the same signed root."""
    import llm_loop.tools.task_runtime as runtime

    signed = str(tmp_path)
    sentinel = object()
    captured = []
    observed = []

    def fake_resolver(**kwargs):
        return signed

    def fake_gate(**kwargs):
        captured.append(kwargs)
        return sentinel

    monkeypatch.setattr(runtime, "resolve_signed_run_workspace", fake_resolver)
    monkeypatch.setattr(runtime, "resolve_task_execution_for_run", fake_gate)
    engine, _llm = build_test_engine([{"content": "unused"}])

    def fake_inner(*args, **kwargs):
        observed.append((current_workspace_root.get(), current_task_execution.get()))
        yield "only"
        return None

    monkeypatch.setattr(engine, "_run_stream_inner", fake_inner)
    assert list(engine.run_stream("s1", "hello")) == ["only"]
    assert captured[0]["workspace_root"] == signed
    assert observed == [(signed, sentinel)]
    assert current_workspace_root.get() == ""


def test_loop_unbound_session_keeps_engine_workspace(build_test_engine, monkeypatch):
    """An unbound session keeps the ambient engine root, byte for byte."""
    import llm_loop.tools.task_runtime as runtime

    sentinel = object()
    captured = []
    observed = []

    def fake_resolver(**kwargs):
        return kwargs["workspace_root"]

    def fake_gate(**kwargs):
        captured.append(kwargs)
        return sentinel

    monkeypatch.setattr(runtime, "resolve_signed_run_workspace", fake_resolver)
    monkeypatch.setattr(runtime, "resolve_task_execution_for_run", fake_gate)
    engine, _llm = build_test_engine([{"content": "unused"}])

    def fake_inner(*args, **kwargs):
        observed.append(current_workspace_root.get())
        yield "only"
        return None

    monkeypatch.setattr(engine, "_run_stream_inner", fake_inner)
    assert list(engine.run_stream("s1", "hello")) == ["only"]
    ambient = engine.workspace_root or ""
    assert captured[0]["workspace_root"] == ambient
    assert observed == [ambient]


# --- V13 Stage 2: same-owner forward Lane advance re-binds the Run cursor ---


@contextmanager
def _bound_run(ctx, a):
    sid = current_session_id.set("owner-1")
    ws = current_workspace_root.set(str(a))
    token = current_task_execution.set(ctx)
    try:
        yield ctx
    finally:
        current_task_execution.reset(token)
        current_workspace_root.reset(ws)
        current_session_id.reset(sid)


def _raw_commit(repo: Path, name: str, text: str, message: str) -> str:
    """Commit outside the managed adapter, as another writer of the same owner would."""
    (repo / name).write_text(text)
    _git(repo, "add", name)
    _git(
        repo, "-c", "user.name=test", "-c", "user.email=test@example.invalid",
        "commit", "-q", "-m", message,
    )
    return _git(repo, "rev-parse", "HEAD")


def _rewrite_lane_row(data: Path, lane_id: str, **fields) -> dict:
    """Test-only ledger surgery: raw fields, no store CAS or constraints."""
    path = data / "audit" / "lanes.jsonl"
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if row.get("lane_id") == lane_id:
            row.update(fields)
        rows.append(row)
    path.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
        encoding="utf-8",
    )
    return next(row for row in rows if row.get("lane_id") == lane_id)


def _active_ctx(active_binding):
    a, _b, host, data, _lanes, _claims, _row = active_binding
    ctx = resolve_task_execution_for_run(
        session_id="owner-1", workspace_root=str(a), data_dir=str(data),
        authority_root=host,
    )
    assert ctx is not None
    return ctx


def test_same_owner_forward_version_rebinds_cursor(active_binding):
    a, b, host, data, lanes, claims, row = active_binding
    ctx = _active_ctx(active_binding)
    with _bound_run(ctx, a):
        before = ctx.git_cas
        assert before == (row["version"], row["head_sha"])
        advanced = lanes.update(claims.lane_id, expected_version=before[0], priority="hotfix")
        assert ctx.authorize_file(str(b / "new.txt"), "write") == str(b)
        assert ctx.git_cas == (advanced["version"], before[1])
        ctx.authorize_app("com.microsoft.VSCode", os_permission_granted=True, backend_supported=True)


def test_preflight_adopts_only_after_every_validation_passes(active_binding):
    """P1 (Owner 2026-12-15): a denied preflight leaves the Run cursor untouched.

    Compilation is the last gate, so on a host without the sandbox backend the
    call is denied after every other check passed: the cursor must still be the
    one this Run started with, never the forward Lane state it only observed.
    """
    a, _b, _host, _data, lanes, claims, _row = active_binding
    ctx = _active_ctx(active_binding)
    with _bound_run(ctx, a):
        before = ctx.git_cas
        advanced = lanes.update(claims.lane_id, expected_version=before[0], priority="hotfix")
        try:
            ctx.preflight("true", str(a), "sandbox-exec")
        except TaskExecutionError as exc:
            assert exc.reason_code == "task_sandbox_backend_or_roots_unsupported"
            assert ctx.git_cas == before
        else:
            assert ctx.git_cas == (advanced["version"], before[1])


def test_preflight_head_advance_denied_leaves_cursor_unchanged(active_binding):
    """P1: never ratchet onto a head this Run never observed as physical HEAD."""
    a, _b, _host, _data, lanes, claims, _row = active_binding
    ctx = _active_ctx(active_binding)
    with _bound_run(ctx, a):
        before = ctx.git_cas
        descendant = _raw_commit(a, "source.txt", "version two", "descendant")
        # The ledger names a real descendant, but the worktree moved past it.
        _raw_commit(a, "source.txt", "version three", "further ahead")
        lanes.update(claims.lane_id, expected_version=before[0], head_sha=descendant)
        with pytest.raises(TaskExecutionError, match="task_git_head_cas_conflict"):
            ctx.preflight("true", str(a), "sandbox-exec")
        assert ctx.git_cas == before


def test_same_owner_descendant_head_rebinds_and_managed_commit_continues(active_binding):
    a, b, _host, data, lanes, claims, _row = active_binding
    (data / "audit" / "git-locks").mkdir()
    ctx = _active_ctx(active_binding)
    with _bound_run(ctx, a):
        before = ctx.git_cas
        new_head = _raw_commit(a, "source.txt", "version two", "external advance")
        advanced = lanes.update(claims.lane_id, expected_version=before[0], head_sha=new_head)
        assert ctx.authorize_file(str(b / "new.txt"), "write") == str(b)
        assert ctx.git_cas == (advanced["version"], new_head)
        (a / "source.txt").write_text("version three")
        result = TaskGitCommitTool().execute(paths=["source.txt"], message="feat: after rebind")
        assert result.status == ToolResultStatus.SUCCESS, result.content
        assert ctx.git_cas == (advanced["version"] + 1, _git(a, "rev-parse", "HEAD"))


@pytest.mark.parametrize("mutation", [
    "rollback", "rewrite_without_bump", "rewound_head", "side_head",
    "head_not_checked_out", "bad_version_type",
])
def test_forward_rebind_requires_provable_facts(active_binding, mutation):
    a, b, _host, data, lanes, claims, row = active_binding
    ctx = _active_ctx(active_binding)
    base_head = row["head_sha"]
    descendant = _raw_commit(a, "source.txt", "version two", "descendant")
    with _bound_run(ctx, a):
        before = ctx.git_cas
        if mutation == "rollback":
            _rewrite_lane_row(data, claims.lane_id, version=before[0] - 1, head_sha=before[1])
            code = "task_lane_cas_conflict"
        elif mutation == "rewrite_without_bump":
            _rewrite_lane_row(data, claims.lane_id, head_sha=descendant)
            code = "task_lane_cas_conflict"
        elif mutation == "rewound_head":
            # First re-bind legitimately onto the descendant, then rewind the ledger
            # to the strictly older commit under a still-forward version.
            advanced = lanes.update(claims.lane_id, expected_version=before[0], head_sha=descendant)
            assert ctx.authorize_file(str(b / "ratchet.txt"), "write") == str(b)
            assert ctx.git_cas == (advanced["version"], descendant)
            before = ctx.git_cas
            _rewrite_lane_row(data, claims.lane_id, version=before[0] + 1, head_sha=base_head)
            code = "task_lane_cas_conflict"
        elif mutation == "side_head":
            # An orphan commit shares no history with the cursor head.
            _git(a, "checkout", "-q", "--orphan", "side")
            side = _raw_commit(a, "side.txt", "side", "side commit")
            _rewrite_lane_row(data, claims.lane_id, version=before[0] + 1, head_sha=side)
            code = "task_lane_cas_conflict"
        elif mutation == "head_not_checked_out":
            # The ledger names a real descendant, but the worktree moved past it.
            _raw_commit(a, "source.txt", "version three", "further ahead")
            _rewrite_lane_row(data, claims.lane_id, version=before[0] + 1, head_sha=descendant)
            code = "task_git_head_cas_conflict"
        else:
            _rewrite_lane_row(
                data, claims.lane_id, version=str(before[0] + 1), head_sha=descendant,
            )
            code = "task_lane_cas_conflict"
        with pytest.raises(TaskExecutionError, match=code):
            ctx.authorize_file(str(b / "new.txt"), "write")
        assert ctx.git_cas == before


def test_cross_owner_lane_never_rebinds(active_binding):
    a, b, _host, data, _lanes, claims, _row = active_binding
    ctx = _active_ctx(active_binding)
    with _bound_run(ctx, a):
        before = ctx.git_cas
        _rewrite_lane_row(
            data, claims.lane_id, version=before[0] + 1, owner_session_id="owner-2",
        )
        with pytest.raises(TaskExecutionError, match="task_lane_cas_conflict"):
            ctx.authorize_file(str(b / "new.txt"), "write")
        assert ctx.git_cas == before


def test_rebind_ratchets_so_later_rollback_conflicts(active_binding):
    a, b, _host, _data, lanes, claims, _row = active_binding
    ctx = _active_ctx(active_binding)
    with _bound_run(ctx, a):
        before = ctx.git_cas
        advanced = lanes.update(claims.lane_id, expected_version=before[0], priority="hotfix")
        assert ctx.authorize_file(str(b / "new.txt"), "write") == str(b)
        assert ctx.git_cas == (advanced["version"], before[1])
        _rewrite_lane_row(data=active_binding[3], lane_id=claims.lane_id,
                          version=before[0], head_sha=before[1])
        with pytest.raises(TaskExecutionError, match="task_lane_cas_conflict"):
            ctx.authorize_file(str(b / "other.txt"), "write")


def test_revoked_lease_denies_rebind_and_keeps_cursor(active_binding, monkeypatch):
    a, b, _host, _data, lanes, claims, _row = active_binding
    ctx = _active_ctx(active_binding)
    with _bound_run(ctx, a):
        before = ctx.git_cas
        lanes.update(claims.lane_id, expected_version=before[0], priority="hotfix")

        def revoked(*_args, **_kwargs):
            raise TaskAuthorityError("authority_lease_revoked")

        with monkeypatch.context() as m:
            m.setattr(ctx.authority, "verify", revoked)
            with pytest.raises(TaskExecutionError, match="authority_lease_revoked"):
                ctx.authorize_file(str(b / "new.txt"), "write")
        assert ctx.git_cas == before
