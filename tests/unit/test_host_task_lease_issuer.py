"""Offline separated-UID Task Lease issuer: cross-library signatures and denial."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from Crypto.PublicKey import ECC
from Crypto.Signature import eddsa

from llm_loop.core.task_capabilities import CapabilityRequest
from llm_loop.tools.task_authority import TaskAuthorityError, verify_signed_task_lease
from scripts import host_task_lease_issuer as issuer

NOW = datetime(2026, 11, 19, 2, 0, tzinfo=UTC)


class _IssuerOsProxy:
    """只替换 issuer 模块命名空间里的 os.* 调用，不 monkeypatch 全局 os.

    全局 patch 会被同进程的其他线程（残留后台线程等）命中：例如其他线程调用
    os.fsync 会被记入 recorded_fsync，导致断言偶发 ['dir','dir'] != ['dir']
    （main push CI run 51345939797 实测）。代理对象只影响 issuer 自己的调用。
    """

    def __init__(self, **overrides):
        self._overrides = overrides

    def __getattr__(self, name):
        if name in self._overrides:
            return self._overrides[name]
        return getattr(os, name)


def test_mac_task_host_anchor_is_dedicated_and_matches_runtime():
    from llm_loop.tools.task_runtime import _MAC_AUTHORITY

    assert issuer._BASE == _MAC_AUTHORITY
    assert issuer._BASE.parent == Path("/Library/LFL-TaskHostIssuer")
    assert issuer._BASE.parent / "runtime" / "site" == issuer._TRUSTED_SITE
    assert "Application Support" not in str(issuer._BASE)


def test_crypto_import_denies_group_writable_dedicated_ancestor(monkeypatch):
    def fake_lstat(path):
        mode = 0o775 if str(path) == "/Library/LFL-TaskHostIssuer" else 0o755
        return SimpleNamespace(st_mode=stat.S_IFDIR | mode, st_uid=0, st_gid=80)

    with monkeypatch.context() as m:
        m.setattr(Path, "lstat", fake_lstat)
        with pytest.raises(issuer.IssuerHoldError, match="issuer_crypto_runtime_untrusted"):
            issuer._crypto()


@pytest.mark.parametrize(
    ("path", "mode", "uid", "gid", "platform", "allowed"),
    [
        ("/Library", 0o775, 0, 80, "darwin", True),
        ("/Library", 0o755, 0, 0, "darwin", True),
        ("/Library", 0o775, 0, 80, "linux", False),
        ("/Library", 0o775, 0, 20, "darwin", False),
        ("/Library", 0o773, 0, 80, "darwin", False),
        ("/Library", 0o777, 0, 80, "darwin", False),
        ("/Library", 0o775, 501, 80, "darwin", False),
        ("/Library/LFL-TaskHostIssuer", 0o775, 0, 80, "darwin", False),
        ("/", 0o755, 0, 0, "darwin", True),
    ],
)
def test_root_ancestor_exception_is_exact_mac_admin_library(
    monkeypatch, path, mode, uid, gid, platform, allowed
):
    import llm_loop.tools.task_authority as authority

    info = SimpleNamespace(st_mode=stat.S_IFDIR | mode, st_uid=uid, st_gid=gid)
    with monkeypatch.context() as m:
        m.setattr(issuer.sys, "platform", platform)
        assert issuer._trusted_root_ancestor(Path(path), info) is allowed
        assert authority._trusted_root_ancestor(Path(path), info) is allowed


def test_issuer_create_and_revoke_sync_parent_directory(tmp_path, monkeypatch):
    """No SIGNED/REVOKED acknowledgement before the directory entry is durable."""
    actual_fsync = os.fsync
    synced: list[str] = []

    def recorded_fsync(fd):
        synced.append("dir" if stat.S_ISDIR(os.fstat(fd).st_mode) else "file")
        actual_fsync(fd)

    with monkeypatch.context() as m:
        m.setattr(issuer, "os", _IssuerOsProxy(fsync=recorded_fsync))
        target = tmp_path / "lease.json"
        issuer._create(target, b"active", 0o600)
        assert synced == ["file", "dir"]
        temp = tmp_path / "revoked.tmp"
        issuer._create(temp, b"revoked", 0o600)
        synced.clear()
        issuer._replace_state_durable(temp, target)
        assert synced == ["dir"]
        assert target.read_bytes() == b"revoked"


def test_public_receipt_mode_survives_restrictive_host_umask(tmp_path):
    original = os.umask(0o077)
    try:
        public = tmp_path / "signed-public.json"
        private = tmp_path / "private-approval.json"
        issuer._create(public, b"public", 0o644)
        issuer._create(private, b"private", 0o600)
    finally:
        os.umask(original)
    assert stat.S_IMODE(public.stat().st_mode) == 0o644
    assert stat.S_IMODE(private.stat().st_mode) == 0o600


def test_session_binding_directory_public_despite_umask(tmp_path, monkeypatch):
    monkeypatch.setattr(issuer, "_ISSUER_UID", os.getuid())
    original = os.umask(0o077)
    try:
        directory = tmp_path / "session-hash"
        directory.mkdir(mode=0o755)
        assert stat.S_IMODE(directory.stat().st_mode) == 0o700
        issuer._publish_binding_directory(directory)
    finally:
        os.umask(original)
    assert stat.S_IMODE(directory.stat().st_mode) == 0o755
    directory.chmod(0o700)
    issuer._publish_binding_directory(directory)
    assert stat.S_IMODE(directory.stat().st_mode) == 0o755


def test_session_binding_directory_rejects_symlink(tmp_path, monkeypatch):
    monkeypatch.setattr(issuer, "_ISSUER_UID", os.getuid())
    target = tmp_path / "real"
    target.mkdir()
    link = tmp_path / "session-hash"
    link.symlink_to(target, target_is_directory=True)
    before = stat.S_IMODE(target.stat().st_mode)
    with pytest.raises(OSError):
        issuer._publish_binding_directory(link)
    assert stat.S_IMODE(target.stat().st_mode) == before


def test_revoke_parent_sync_failure_never_reports_success(tmp_path, monkeypatch):
    target, temporary = tmp_path / "lease.json", tmp_path / "revoke.tmp"
    target.write_bytes(b"active")
    temporary.write_bytes(b"revoked")

    def failed_sync(_path):
        raise OSError("directory fsync failed")

    monkeypatch.setattr(issuer, "_sync_parent_directory", failed_sync)
    with pytest.raises(OSError, match="directory fsync failed"):
        issuer._replace_state_durable(temporary, target)


@pytest.fixture
def approval(tmp_path):
    a, b = tmp_path / "project-a", tmp_path / "project-b"
    a.mkdir()
    b.mkdir()
    return {
        "schema": "lfl.task-approval/v1",
        "approval_id": "approval-12345678",
        "approved_at": NOW.isoformat(),
        "approved_by": "operator",
        "purpose": "one bounded two-project task",
        "goal_id": "GOAL-test",
        "task_id": "TASK-test",
        "owner_session_id": "owner-session",
        "agent_id": "agent-1",
        "lane_id": "lane-12345678",
        "revision": 1,
        "authority_epoch": 3,
        "ttl_seconds": 3600,
        "parent_lease_id": None,
        "resources": [
            {"kind": "project", "identity": str(a), "verbs": ["read", "write"]},
            {"kind": "project", "identity": str(b), "verbs": ["read", "write", "git_commit"]},
        ],
    }


def _request(approval):
    return CapabilityRequest(
        approval["goal_id"],
        approval["task_id"],
        approval["owner_session_id"],
        approval["agent_id"],
        approval["lane_id"],
        approval["revision"],
        "project",
        approval["resources"][1]["identity"],
        "write",
    )


def test_separate_uid_issuer_cross_crypto_valid_and_revoke(approval):
    key = ECC.generate(curve="Ed25519")
    lease, state, lease_id = issuer.issue_receipts(
        approval,
        key,
        eddsa,
        now=NOW,
        lease_id="lease-12345678",
    )
    public = key.public_key().export_key(format="PEM").encode()
    req = _request(approval)
    claims = verify_signed_task_lease(public, lease, state, req, now=NOW)
    assert claims.lease_id == lease_id
    assert len(claims.resources) == 2
    revoked, ident = issuer.revoked_state(lease, key, eddsa)
    assert ident == lease_id
    with pytest.raises(TaskAuthorityError, match="authority_lease_revoked"):
        verify_signed_task_lease(public, lease, revoked, req, now=NOW)


def test_invalid_approval_scope_ttl_and_staleness_rejected(approval):
    key = ECC.generate(curve="Ed25519")
    variants = [
        {**approval, "ttl_seconds": 86401},
        {**approval, "approved_at": (NOW - timedelta(minutes=11)).isoformat()},
        {**approval, "resources": [{"kind": "project", "identity": "/", "verbs": ["write"]}]},
        {**approval, "resources": [{"kind": "service", "identity": "*", "verbs": ["restart"]}]},
        {**approval, "allow_all_shell": True},
        {**approval, "revision": True},
        {**approval, "parent_lease_id": "lease-parent123"},
    ]
    for invalid in variants:
        with pytest.raises(issuer.IssuerHoldError):
            issuer.issue_receipts(invalid, key, eddsa, now=NOW)


def test_wrong_key_cannot_revoke_lease(approval):
    key = ECC.generate(curve="Ed25519")
    lease, _state, _ = issuer.issue_receipts(approval, key, eddsa, now=NOW)
    with pytest.raises(issuer.IssuerHoldError, match="lease_receipt_signature_invalid"):
        issuer.revoked_state(lease, ECC.generate(curve="Ed25519"), eddsa)


def test_tampered_signed_lease_rejected_by_runtime(approval):
    key = ECC.generate(curve="Ed25519")
    lease, state, _ = issuer.issue_receipts(approval, key, eddsa, now=NOW)
    forged = json.loads(lease)
    forged["payload"]["resources"][0]["verbs"].append("delete")
    public = key.public_key().export_key(format="PEM").encode()
    with pytest.raises(TaskAuthorityError, match="authority_signature_invalid"):
        verify_signed_task_lease(
            public,
            json.dumps(forged).encode(),
            state,
            _request(approval),
            now=NOW,
        )


def test_unprivileged_cli_fails_closed_without_side_effects(capsys):
    code = issuer.main(["--mode", "keygen"])
    result = json.loads(capsys.readouterr().out)
    assert code == 1
    assert result["decision"] == "HOLD"
    assert result["reason"] == "issuer_uid_invalid"


@pytest.fixture
def lane_request_fixture(tmp_path):
    from llm_loop.introspection.goal import GoalStore
    from llm_loop.introspection.lane import LaneStore
    from llm_loop.introspection.task_store import TaskStore

    repo = (tmp_path / "repo").resolve()
    repo.mkdir()

    def git(path, *args):
        return subprocess.run(
            ["/usr/bin/git", "-C", str(path), *args],
            capture_output=True, text=True, check=True,
        ).stdout.strip()

    git(repo, "init", "-q", "-b", "main")
    (repo / "source.txt").write_text("initial")
    git(repo, "add", "source.txt")
    git(repo, "-c", "user.name=test", "-c", "user.email=test@example.invalid",
        "commit", "-qm", "initial")
    worktree = repo / ".worktrees" / "ordinary"
    git(repo, "worktree", "add", "-qb", "fix/ordinary", str(worktree))
    head = git(worktree, "rev-parse", "HEAD")
    audit = repo / "data" / "audit"
    session = "owner-session"
    goal = GoalStore(audit).create("ordinary task", session_id=session)
    tasks = TaskStore(audit)
    task = tasks.create(goal.id, "edit", acceptance=["bounded edit"])
    tasks.update(goal.id, task.task_id, status="in_progress")
    lanes = LaneStore(audit, lock_strict=True, enforce_cross_goal=True, repo_root=repo)
    lane = lanes.create(
        branch="fix/ordinary", worktree=str(worktree), base_main_sha=head,
        goal_id=goal.id, owner_session_id=session, paths=["source.txt"],
    )
    row = lanes.update(lane.lane_id, expected_version=1, status="active", head_sha=head)
    args = dict(repo=str(repo), workspace=str(worktree), lane_id=lane.lane_id,
                task_id=task.task_id, session_id=session)
    return args, lanes, tasks, goal.id, row, git


def _draft(args):
    request = issuer.lane_request(**args, now=NOW)
    raw = issuer.canonical(request) + b"\n"
    return request, raw, hashlib.sha256(raw).hexdigest()


def test_lane_request_is_read_only_and_owner_approval_reuses_signed_schema(lane_request_fixture):
    args, _lanes, _tasks, _goal, row, git = lane_request_fixture
    request, raw, digest = _draft(args)
    assert request["snapshot"]["head_sha"] == row["head_sha"]
    assert request["snapshot"]["lane_version"] == row["version"]
    assert request["ttl_seconds"] == 14400
    assert "approved_at" not in request and "approved_by" not in request
    assert request["resources"] == [{"kind": "project", "identity": args["workspace"],
                                     "verbs": issuer._LANE_VERBS}]
    assert git(args["workspace"], "status", "--porcelain") == ""
    seen = []
    approval = issuer._owner_lane_approval(
        raw, digest, lambda r, d: seen.append((r, d)) or True, clock=lambda: NOW,
    )
    assert seen == [(request, digest)]
    assert approval["schema"] == "lfl.task-approval/v1"
    assert approval["owner_session_id"] == args["session_id"]
    assert approval["resources"] == request["resources"]
    key = ECC.generate(curve="Ed25519")
    lease, state, _ident = issuer.issue_receipts(approval, key, eddsa, now=NOW)
    public = key.public_key().export_key(format="PEM").encode()
    capability = CapabilityRequest(
        approval["goal_id"], approval["task_id"], approval["owner_session_id"],
        approval["agent_id"], approval["lane_id"], approval["revision"],
        "project", args["workspace"], "git_commit",
    )
    claims = verify_signed_task_lease(public, lease, state, capability, now=NOW)
    assert claims.owner_session_id == args["session_id"]
    assert claims.expires_at == NOW + timedelta(hours=4)


@pytest.mark.parametrize("change", ["digest", "resource", "approval", "expired", "declined"])
def test_lane_request_denies_tamper_expiry_or_no_owner(lane_request_fixture, change):
    args, *_ = lane_request_fixture
    request, raw, digest = _draft(args)
    clock = NOW
    def confirm(_r, _d):
        return change != "declined"

    if change == "digest":
        digest = "0" * 64
    elif change == "resource":
        request["resources"][0]["verbs"].append("git_push")
        raw = issuer.canonical(request) + b"\n"
        digest = hashlib.sha256(raw).hexdigest()
    elif change == "approval":
        request["approved_by"] = "fake"
        raw = issuer.canonical(request) + b"\n"
        digest = hashlib.sha256(raw).hexdigest()
    elif change == "expired":
        clock += timedelta(minutes=31)
    with pytest.raises(issuer.IssuerHoldError):
        issuer._owner_lane_approval(raw, digest, confirm, clock=lambda: clock)


@pytest.mark.parametrize("change", ["lane", "head", "task", "branch"])
def test_lane_request_rechecks_live_state_after_owner_confirmation(lane_request_fixture, change):
    args, lanes, tasks, goal, row, git = lane_request_fixture
    _request_doc, raw, digest = _draft(args)

    def confirm(_request, _digest):
        if change == "lane":
            lanes.update(args["lane_id"], expected_version=row["version"], head_sha=row["head_sha"])
        elif change == "head":
            git(args["workspace"], "-c", "user.name=test", "-c", "user.email=test@example.invalid",
                "commit", "--allow-empty", "-qm", "external")
        elif change == "task":
            tasks.update(goal, args["task_id"], status="done")
        else:
            git(args["workspace"], "switch", "-qc", "fix/other")
        return True

    with pytest.raises(issuer.IssuerHoldError):
        issuer._owner_lane_approval(raw, digest, confirm, clock=lambda: NOW)


def test_lane_request_rejects_main_wrong_owner_and_overlong_ttl(lane_request_fixture):
    args, *_ = lane_request_fixture
    for changes in (
        {"workspace": args["repo"]}, {"session_id": "other-session"},
        {"ttl_seconds": issuer._LANE_MAX_TTL + 1},
    ):
        with pytest.raises(issuer.IssuerHoldError):
            issuer.lane_request(**{**args, **changes})


def test_lane_issue_requires_installed_host_before_reading_request(capsys):
    assert issuer.main(["--mode", "issue-lane", "--request-sha256", "0" * 64]) == 1
    assert json.loads(capsys.readouterr().out)["reason"] == "issuer_uid_invalid"


def test_lane_issue_publishes_once_and_rejects_duplicate_session(
    lane_request_fixture, tmp_path, monkeypatch,
):
    args, *_ = lane_request_fixture
    base = tmp_path / "authority"
    for name in ("private/approvals", "private/consumed", "leases", "states", "bindings"):
        (base / name).mkdir(parents=True)
    monkeypatch.setattr(issuer, "_BASE", base)
    monkeypatch.setattr(issuer, "_ISSUER_UID", os.getuid())
    seen = []
    monkeypatch.setattr(issuer, "_owner_confirm", lambda r, d: seen.append(d) or True)
    request = issuer.lane_request(**args)
    raw = issuer.canonical(request) + b"\n"
    digest = hashlib.sha256(raw).hexdigest()
    key = ECC.generate(curve="Ed25519")
    result = issuer._issue_lane_request(raw, digest, key, eddsa)
    assert result["decision"] == "SIGNED"
    assert len(list((base / "private" / "approvals").glob("*.json"))) == 1
    assert len(list((base / "private" / "consumed").glob("*.used"))) == 1
    assert len(list((base / "bindings").glob("*/*.json"))) == 1
    second = issuer.canonical(issuer.lane_request(**args)) + b"\n"
    with pytest.raises(issuer.IssuerHoldError, match="issuer_session_already_authorized"):
        issuer._issue_lane_request(second, hashlib.sha256(second).hexdigest(), key, eddsa)
    assert seen == [digest]  # no second Owner prompt for an already active lease
    assert len(list((base / "leases").glob("*.json"))) == 1


def test_one_owner_approval_two_real_run_activations_and_revocation(
    lane_request_fixture, tmp_path, monkeypatch,
):
    from llm_loop.core.message import ToolResultStatus
    from llm_loop.core.run_context import (
        current_session_id,
        current_task_execution,
        current_workspace_root,
    )
    from llm_loop.tools import task_runtime
    from llm_loop.tools.builtin.task_git_commit import TaskGitCommitTool

    args, lanes, _tasks, _goal, row, git = lane_request_fixture
    worktree = Path(args["workspace"])
    data = Path(args["repo"]) / "data"
    (data / "audit" / "git-locks").mkdir()
    host = tmp_path / "test-authority"
    host.mkdir()
    (host / "trust.json").write_text("test-only anchor")
    (host / "bindings").mkdir()
    request = issuer.lane_request(**args)
    raw = issuer.canonical(request) + b"\n"
    approvals = []
    approval = issuer._owner_lane_approval(
        raw, hashlib.sha256(raw).hexdigest(),
        lambda _r, _d: approvals.append(True) or True,
    )
    key = ECC.generate(curve="Ed25519")
    lease, state, ident = issuer.issue_receipts(approval, key, eddsa)
    public = key.public_key().export_key(format="PEM").encode()
    capability = CapabilityRequest(
        approval["goal_id"], approval["task_id"], approval["owner_session_id"],
        approval["agent_id"], approval["lane_id"], approval["revision"],
        "project", str(worktree), "git_commit",
    )

    class TestAuthority:
        def __init__(self, root):
            self.root = root

        def discover_for_session(self, session_id):
            assert session_id == approval["owner_session_id"]
            return verify_signed_task_lease(public, lease, state, capability)

        def verify(self, lease_id, request):
            assert lease_id == ident
            return verify_signed_task_lease(public, lease, state, request)

    monkeypatch.setattr(task_runtime, "RootOwnedTaskAuthority", TestAuthority)
    sid = current_session_id.set(args["session_id"])
    ws = current_workspace_root.set(str(worktree))
    try:
        for i in range(2):
            ctx = task_runtime.resolve_task_execution_for_run(
                session_id=args["session_id"], workspace_root=str(worktree),
                data_dir=str(data), authority_root=host,
            )
            assert ctx is not None and ctx.lease_id == ident
            token = current_task_execution.set(ctx)
            try:
                (worktree / "source.txt").write_text(f"change {i}")
                result = TaskGitCommitTool().execute(paths=["source.txt"], message=f"feat: {i}")
                assert result.status == ToolResultStatus.SUCCESS, result.content
            finally:
                current_task_execution.reset(token)
        assert len(approvals) == 1
        assert lanes.get(args["lane_id"])["version"] == row["version"] + 2
        head = git(worktree, "rev-parse", "HEAD")
        ctx = task_runtime.resolve_task_execution_for_run(
            session_id=args["session_id"], workspace_root=str(worktree),
            data_dir=str(data), authority_root=host,
        )
        token = current_task_execution.set(ctx)
        try:
            state, _ = issuer.revoked_state(lease, key, eddsa)
            (worktree / "source.txt").write_text("must not commit")
            denied = TaskGitCommitTool().execute(paths=["source.txt"], message="feat: denied")
            assert denied.error_type == "authority_lease_revoked"
            assert git(worktree, "rev-parse", "HEAD") == head
            assert not git(worktree, "diff", "--cached", "--name-only")
        finally:
            current_task_execution.reset(token)
    finally:
        current_workspace_root.reset(ws)
        current_session_id.reset(sid)


def test_lane_gitconfig_bootstrap_create_once_and_preserve_existing(tmp_path, monkeypatch):
    monkeypatch.setattr(issuer, "_ISSUER_UID", os.getuid())
    monkeypatch.setattr(issuer, "_trusted_root_ancestor", lambda path, st: stat.S_ISDIR(st.st_mode))
    gid = os.getgid()
    target = tmp_path / "gitconfig-safe-directories"
    assert issuer._initialize_lane_gitconfig(tmp_path, gid) == "INITIALIZED"
    assert target.read_bytes() == b""
    assert stat.S_IMODE(target.stat().st_mode) == 0o644
    target.write_text("[safe]\n\tdirectory = /test/worktree\n")
    before = target.stat()
    assert issuer._initialize_lane_gitconfig(tmp_path, gid) == "ALREADY_INITIALIZED"
    assert target.read_text() == "[safe]\n\tdirectory = /test/worktree\n"
    assert target.stat().st_ino == before.st_ino
    assert target.stat().st_mtime_ns == before.st_mtime_ns
    target.chmod(0o666)
    with pytest.raises(issuer.IssuerHoldError, match="issuer_lane_gitconfig_untrusted"):
        issuer._initialize_lane_gitconfig(tmp_path, gid)
    assert stat.S_IMODE(target.stat().st_mode) == 0o666


def test_lane_gitconfig_bootstrap_denies_links_without_modifying_target(tmp_path, monkeypatch):
    monkeypatch.setattr(issuer, "_ISSUER_UID", os.getuid())
    monkeypatch.setattr(issuer, "_trusted_root_ancestor", lambda path, st: stat.S_ISDIR(st.st_mode))
    other = tmp_path / "untouched"
    other.write_text("unchanged")
    other.chmod(0o644)
    target = tmp_path / "gitconfig-safe-directories"
    target.symlink_to(other)
    with pytest.raises(OSError):
        issuer._initialize_lane_gitconfig(tmp_path, os.getgid())
    target.unlink()
    os.link(other, target)
    with pytest.raises(issuer.IssuerHoldError, match="issuer_lane_gitconfig_untrusted"):
        issuer._initialize_lane_gitconfig(tmp_path, os.getgid())
    assert other.read_text() == "unchanged"


def test_lane_gitconfig_bootstrap_nonroot_and_extra_args_denied(monkeypatch, capsys):
    monkeypatch.setattr(
        issuer, "os", _IssuerOsProxy(getuid=lambda: 501, geteuid=lambda: 501)
    )
    monkeypatch.setattr(issuer, "_crypto", lambda: pytest.fail("bootstrap must not load signing keys"))
    assert issuer.main(["--mode", "init-lane-gitconfig"]) == 1
    assert json.loads(capsys.readouterr().out)["reason"] == "issuer_uid_invalid"
    assert issuer.main(["--mode", "init-lane-gitconfig", "--workspace", "/tmp"]) == 1
    assert json.loads(capsys.readouterr().out)["reason"] == "issuer_bootstrap_arguments_invalid"


def test_lane_gitconfig_bootstrap_dispatch_never_loads_crypto(tmp_path, monkeypatch, capsys):
    import pwd

    monkeypatch.setattr(issuer, "_BASE", tmp_path)
    checks = []
    monkeypatch.setattr(issuer, "_check_installed", lambda **kwargs: checks.append(kwargs))
    monkeypatch.setattr(pwd, "getpwuid", lambda uid: SimpleNamespace(pw_name="_lfl_dual_witness", pw_gid=20))
    monkeypatch.setattr(issuer, "_initialize_lane_gitconfig", lambda directory, gid: "ALREADY_INITIALIZED" if directory == tmp_path and gid == 20 else pytest.fail("wrong bootstrap target"))
    monkeypatch.setattr(issuer, "_crypto", lambda: pytest.fail("bootstrap must not load signing keys"))
    assert issuer.main(["--mode", "init-lane-gitconfig"]) == 0
    assert json.loads(capsys.readouterr().out) == {"decision": "ALREADY_INITIALIZED"}
    assert checks == [{"bootstrap": True}]


def test_lane_snapshot_other_lane_relative_worktree_anchored_to_repo_root(
    lane_request_fixture, monkeypatch,
):
    """H15: a repo-relative other-lane worktree resolves against the trusted
    repo root for every CWD — never against the caller's CWD. Before the fix,
    resolving from inside the lane workspace mis-denied an unrelated lane as
    lane_request_other_lane_overlap."""
    args, lanes, *_ = lane_request_fixture
    lanes.create(
        branch="fix/rel-other",
        worktree=".worktrees/rel-other",
        base_main_sha="a" * 40,
        goal_id="GOAL-rel-other",
        owner_session_id="another-owner",
        paths=["rel.txt"],
    )
    request = None
    for cwd in (args["repo"], args["workspace"]):
        monkeypatch.chdir(cwd)
        request, _raw, _digest = _draft(args)
    assert request["snapshot"]["head_sha"]


def test_lane_snapshot_other_lane_true_overlap_still_denied(lane_request_fixture):
    """H15 non-weakening: a genuinely nested other-lane worktree is still
    rejected as lane_request_other_lane_overlap."""
    args, lanes, *_ = lane_request_fixture
    lanes.create(
        branch="fix/nested",
        worktree=args["workspace"] + "/nested",
        base_main_sha="b" * 40,
        goal_id="GOAL-nested",
        owner_session_id="another-owner",
        paths=["n.txt"],
    )
    with pytest.raises(issuer.IssuerHoldError, match="lane_request_other_lane_overlap"):
        issuer.lane_request(**args, now=NOW)


# --- V13 candidate (P0-1/2): shadow recovery plan counterexamples --------------


def _recovery_lane(**over):
    base = {
        "lane_id": "lane-12345678",
        "goal_id": "GOAL-test",
        "owner_session_id": "owner-session",
        "status": "verifying",
        "version": 4,
        "paths": ["src/a.py", "tests/test_a.py"],
    }
    base.update(over)
    return base


def _recovery_task(status="in_progress", **over):
    base = {"task_id": "TASK-test", "goal_id": "GOAL-test", "status": status}
    base.update(over)
    return base


def _recovery_request(kind="REWORK_FROM_VERIFYING", **over):
    base = {
        "schema": "lfl.lease-recovery-request/v1",
        "recovery_kind": kind,
        "lane_id": "lane-12345678",
        "goal_id": "GOAL-test",
        "task_id": "TASK-test",
        "owner_session_id": "owner-session",
        "evidence_digest": "a" * 64,
        "requested_paths": ["src/a.py"],
        "ttl_seconds": 3600,
    }
    base.update(over)
    return base


def _plan(facts, request):
    return issuer.v13_shadow_recovery_plan(facts, request, now=NOW)


def test_recovery_plan_accepts_verifying_expired_rework():
    facts = {
        "lane": _recovery_lane(),
        "task": _recovery_task(),
        "prior_lease_state": "expired",
        "revise_evidence_digest": "a" * 64,
    }
    plan = _plan(facts, _recovery_request())
    assert plan["decision"] == "PLAN_OK"
    assert plan["plan"]["scope"] == ["src/a.py"]
    assert plan["plan"]["task_id"] == "TASK-test"
    assert plan["plan"]["next_step"] == "host_lane_request"


def test_recovery_plan_rework_fails_closed_on_real_defects():
    healthy = {
        "lane": _recovery_lane(),
        "task": _recovery_task(),
        "prior_lease_state": "expired",
        "revise_evidence_digest": "a" * 64,
    }
    # prior lease still active: must revoke first, never rebind over it
    active_prior = dict(healthy, prior_lease_state="active")
    assert _plan(
        active_prior, _recovery_request()
    )["reason_code"] == "recovery_prior_lease_still_active"
    # Host evidence missing entirely
    assert _plan(
        dict(healthy, revise_evidence_digest=None), _recovery_request()
    )["reason_code"] == "recovery_evidence_missing"
    # draft digest does not match the Host-collected REVISE evidence
    assert _plan(
        healthy, _recovery_request(evidence_digest="b" * 64)
    )["reason_code"] == "recovery_evidence_mismatch"
    # scope expansion beyond the lane's registered paths
    assert _plan(
        healthy,
        _recovery_request(requested_paths=["src/a.py", "docs/extra.md"]),
    )["reason_code"] == "recovery_scope_expansion_denied"
    # lane no longer verifying (already back to active or closed)
    assert _plan(
        dict(healthy, lane=_recovery_lane(status="active")), _recovery_request()
    )["reason_code"] == "recovery_lane_state_invalid"
    # task left in_progress
    assert _plan(
        dict(healthy, task=_recovery_task(status="done")), _recovery_request()
    )["reason_code"] == "recovery_task_inactive"
    # identity drift: another session may never recover this lane
    other = _recovery_request(owner_session_id="someone-else")
    assert _plan(healthy, other)[
        "reason_code"
    ] == "recovery_identity_mismatch"


def test_recovery_plan_resume_requires_done_task_successor_and_released_lease():
    facts = {
        "lane": _recovery_lane(status="active"),
        "task": _recovery_task(status="done"),
        "successor_task": {
            "task_id": "TASK-test-002",
            "goal_id": "GOAL-test",
            "status": "in_progress",
        },
        "prior_lease_state": "expired",
    }
    request = _recovery_request(kind="RESUME_AFTER_TASK_DONE", evidence_digest="")
    plan = _plan(facts, request)
    assert plan["decision"] == "PLAN_OK"
    assert plan["plan"]["task_id"] == "TASK-test-002"
    assert plan["plan"]["next_step"] == "host_lane_request_after_successor_binding"
    # an ACTIVE prior lease must first be revoked via the real path
    assert _plan(
        dict(facts, prior_lease_state="active"), request
    )["reason_code"] == "recovery_prior_lease_still_active"
    # no real in_progress successor on the same goal
    assert _plan(
        dict(facts, successor_task=None), request
    )["reason_code"] == "recovery_successor_task_missing"
    # the done task itself is never revived as the binding target
    same_task = dict(facts, successor_task={"task_id": "TASK-test", "goal_id": "GOAL-test", "status": "in_progress"})
    assert _plan(
        same_task, request
    )["reason_code"] == "recovery_successor_task_missing"


def test_recovery_plan_rejects_malformed_requests_and_unknown_states():
    assert _plan(None, None)[
        "reason_code"
    ] == "recovery_request_invalid"
    assert _plan(
        {},
        _recovery_request(schema="lfl.unknown/v9"),
    )["reason_code"] == "recovery_request_invalid"
    assert _plan(
        {},
        _recovery_request(recovery_kind="SOMETHING_ELSE"),
    )["reason_code"] == "recovery_request_invalid"
    assert _plan(
        {},
        _recovery_request(ttl_seconds=issuer._LANE_MAX_TTL + 1),
    )["reason_code"] == "recovery_ttl_invalid"
    assert _plan(
        {},
        _recovery_request(requested_paths=["../escape"]),
    )["reason_code"] == "recovery_scope_invalid"
    healthy = {
        "lane": _recovery_lane(),
        "task": _recovery_task(),
        "prior_lease_state": "quantum",
        "revise_evidence_digest": "a" * 64,
    }
    assert _plan(healthy, _recovery_request())[
        "reason_code"
    ] == "recovery_prior_lease_state_unknown"


# --- V13 candidate real issuance: renewal / recovery ------------------------


def _v13_base(monkeypatch, tmp_path):
    """Isolated issuer store layout; the store uid is the test user.

    ``bindings/`` is created here because the installed-issuer contract
    provides it (same assumption as ``_issue_approved``); only the
    per-session subdirectory is issuer-created at publication time.
    """
    base = tmp_path / "task-authority"
    for rel in ("leases", "states", "bindings", "private"):
        (base / rel).mkdir(parents=True)
    monkeypatch.setattr(issuer, "_BASE", base)
    monkeypatch.setattr(issuer, "_ISSUER_UID", os.getuid())
    # V13 real-issuance gate marker (issuer-uid-owned, strict mode): the
    # isolated store enables it explicitly; default-denial tests build
    # stores WITHOUT this marker.
    marker = base / "v13-real-issuance-enabled"
    marker.write_bytes(b"enabled\n")
    marker.chmod(0o644)
    return base


def _v13_private_trust_base(monkeypatch, tmp_path, label):
    """Issuer store anchored under a genuinely trusted private chain.

    pytest ``tmp_path`` can sit under a world-writable ancestor such as
    ``/private/tmp`` (1777, the canonical R9 sandbox TMPDIR). The run-side
    traversal check legitimately rejects that chain, so this fixture
    anchors the store inside the run checkout itself (the ``tests`` tree's
    repository root), whose ancestor chain is the workspace and is never
    other-writable. Every ancestor is re-verified with a real ``lstat``
    (real directory, no ``0o002``) before the strict layout is created.
    Traversal logic and the ``0o002`` rejection stay untouched: the fix is
    the storage location, never the check. Caller removes the store root
    in ``finally`` (``base.parent``).
    """
    checkout_root = Path(__file__).resolve().parents[2]
    root = (
        checkout_root / ".tmp-v13-authority-test" / f"{label}-{os.getpid()}"
    )
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True)
    root.chmod(0o700)
    resolved = Path(os.path.realpath(str(root)))
    probe = resolved
    while True:
        info = os.lstat(probe)
        if not stat.S_ISDIR(info.st_mode) or info.st_mode & 0o002:
            raise AssertionError(f"private trust anchor chain polluted: {probe}")
        if probe == probe.parent:
            break
        probe = probe.parent
    base = resolved / "task-authority"
    for rel in ("leases", "states", "bindings", "private"):
        (base / rel).mkdir(parents=True)
    base.chmod(0o700)
    monkeypatch.setattr(issuer, "_BASE", base)
    monkeypatch.setattr(issuer, "_ISSUER_UID", os.getuid())
    marker = base / "v13-real-issuance-enabled"
    marker.write_bytes(b"enabled\n")
    marker.chmod(0o644)
    return base


def _v13_payload(worktree, **over):
    base = {
        "schema": "lfl.task-capability-lease/v1",
        "lease_id": "lease-v13prior00000000000000000000001",
        "goal_id": "GOAL-test",
        "task_id": "TASK-test",
        "owner_session_id": "owner-session",
        "agent_id": "lane-owner",
        "lane_id": "lane-12345678",
        "revision": 1,
        "issued_at": NOW.isoformat(),
        "expires_at": (NOW + timedelta(hours=2)).isoformat(),
        "authority_epoch": 3,
        "parent_lease_id": None,
        "resources": [
            {
                "kind": "project",
                "identity": str(worktree),
                "verbs": ["read", "write", "create", "rename", "build", "git_commit"],
            }
        ],
    }
    base.update(over)
    return base


def _v13_store(base, lease, key):
    lease_doc, state_doc, ident = issuer._v13_sign_lease_pair(lease, key, eddsa)
    (base / "leases" / f"{ident}.json").write_bytes(lease_doc)
    (base / "states" / f"{ident}.json").write_bytes(state_doc)
    return lease_doc, state_doc, ident


def _v13_successor_payload(base, lease_id):
    return json.loads((base / "leases" / f"{lease_id}.json").read_bytes())["payload"]


def test_v13_renewal_successor_pins_scope_and_revokes_prior(monkeypatch, tmp_path):
    base = _v13_base(monkeypatch, tmp_path)
    worktree = tmp_path / "wt"
    worktree.mkdir()
    key = ECC.generate(curve="Ed25519")
    prior = _v13_payload(worktree)
    lease_doc, state_doc, ident = _v13_store(base, prior, key)
    result = issuer.renew_lease_v13_candidate(
        lease_doc, state_doc, key, eddsa,
        now=NOW + timedelta(minutes=5), ttl_seconds=3600,
    )
    assert result["decision"] == "SIGNED"
    assert result["idempotent"] is False
    assert result["renewed_from"] == prior["lease_id"]
    successor = _v13_successor_payload(base, result["lease_id"])
    for field in (
        "goal_id", "task_id", "owner_session_id", "agent_id", "lane_id",
        "authority_epoch", "parent_lease_id", "resources",
    ):
        assert successor[field] == prior[field]
    assert successor["revision"] == prior["revision"] + 1
    assert successor["lease_id"] != prior["lease_id"]
    prior_state = json.loads((base / "states" / f"{prior['lease_id']}.json").read_bytes())["payload"]
    assert prior_state["status"] == "revoked"
    digest = hashlib.sha256(b"owner-session").hexdigest()
    binding = json.loads((base / "bindings" / digest / f"{result['lease_id']}.json").read_bytes())
    assert binding == {
        "schema": "lfl.task-session-binding/v1",
        "owner_session_id": "owner-session",
        "lease_id": result["lease_id"],
    }
    request = CapabilityRequest(
        prior["goal_id"], prior["task_id"], prior["owner_session_id"],
        prior["agent_id"], prior["lane_id"], successor["revision"],
        "project", str(worktree), "write",
    )
    pem = key.public_key().export_key(format="PEM").encode()
    claims = verify_signed_task_lease(
        pem,
        (base / "leases" / f"{result['lease_id']}.json").read_bytes(),
        (base / "states" / f"{result['lease_id']}.json").read_bytes(),
        request,
        now=NOW + timedelta(minutes=6),
    )
    assert claims.lease_id == result["lease_id"]
    assert claims.revision == 2


def test_v13_renewal_hold_matrix(monkeypatch, tmp_path):
    base = _v13_base(monkeypatch, tmp_path)
    worktree = tmp_path / "wt"
    worktree.mkdir()
    key = ECC.generate(curve="Ed25519")
    prior = _v13_payload(worktree)
    lease_doc, state_doc, ident = _v13_store(base, prior, key)

    def renew(now=NOW, ttl=3600, lease=lease_doc, state=state_doc):
        return issuer.renew_lease_v13_candidate(lease, state, key, eddsa, now=now, ttl_seconds=ttl)

    assert renew(ttl=0)["reason_code"] == "renewal_ttl_invalid"
    assert renew(ttl=issuer._LANE_MAX_TTL + 1)["reason_code"] == "renewal_ttl_invalid"
    assert renew(ttl=True)["reason_code"] == "renewal_ttl_invalid"
    forged = json.loads(lease_doc)
    forged["payload"]["goal_id"] = "GOAL-evil"
    assert renew(lease=json.dumps(forged).encode())["reason_code"] == "v13_lease_signature_invalid"
    assert renew(lease=b"{not json")["reason_code"] == "v13_lease_document_invalid"
    other = dict(_v13_payload(worktree), lease_id="lease-v13other0000000000000000000001")
    _, other_state, _ = issuer._v13_sign_lease_pair(other, key, eddsa)
    assert renew(state=other_state)["reason_code"] == "renewal_state_document_invalid"
    revoked_payload = dict(
        json.loads(state_doc)["payload"],
        status="revoked",
    )
    revoked_doc = json.loads(issuer._envelope(key, revoked_payload, b"lfl.task-lease-state.v1", eddsa))
    assert renew(state=json.dumps(revoked_doc).encode())["reason_code"] == "renewal_lease_revoked"
    expired = _v13_payload(worktree, expires_at=(NOW - timedelta(hours=1)).isoformat())
    e_doc, e_state, _ = _v13_store(base, expired, key)
    assert issuer.renew_lease_v13_candidate(
        e_doc, e_state, key, eddsa, now=NOW, ttl_seconds=3600,
    )["reason_code"] == "renewal_lease_expired"


def test_v13_renewal_idempotent_completes_binding(monkeypatch, tmp_path):
    base = _v13_base(monkeypatch, tmp_path)
    worktree = tmp_path / "wt"
    worktree.mkdir()
    key = ECC.generate(curve="Ed25519")
    prior = _v13_payload(worktree)
    lease_doc, state_doc, ident = _v13_store(base, prior, key)
    # Interrupted-crash shape: the successor pair already exists under the
    # deterministic intent identity, but no binding was published and the
    # prior state is still active.
    tentative, _digest, successor_id = _v13_renew_intent(prior)
    successor = dict(
        tentative,
        issued_at=NOW.isoformat(),
        expires_at=(NOW + timedelta(seconds=3600)).isoformat(),
    )
    s_doc, s_state, _ = issuer._v13_sign_lease_pair(successor, key, eddsa)
    (base / "leases" / f"{successor_id}.json").write_bytes(s_doc)
    (base / "states" / f"{successor_id}.json").write_bytes(s_state)
    result = issuer.renew_lease_v13_candidate(
        lease_doc, state_doc, key, eddsa, now=NOW, ttl_seconds=3600,
    )
    assert result == {
        "decision": "SIGNED",
        "lease_id": successor_id,
        "renewed_from": ident,
        "idempotent": True,
    }
    digest = hashlib.sha256(b"owner-session").hexdigest()
    assert (base / "bindings" / digest / f"{successor_id}.json").exists()


def _v13_recovery_facts(worktree, lease_doc, state_doc, **over):
    facts = {
        "lane": _recovery_lane(worktree=str(worktree)),
        "task": _recovery_task(),
        "prior_lease_state": "expired",
        "revise_evidence_digest": "a" * 64,
        "prior_lease_document": lease_doc,
        "prior_state_document": state_doc,
    }
    facts.update(over)
    return facts


def test_v13_recovery_rework_signs_verified_scope(monkeypatch, tmp_path):
    base = _v13_base(monkeypatch, tmp_path)
    worktree = tmp_path / "wt"
    worktree.mkdir()
    key = ECC.generate(curve="Ed25519")
    prior = _v13_payload(worktree, expires_at=(NOW - timedelta(minutes=1)).isoformat())
    lease_doc, state_doc, ident = _v13_store(base, prior, key)
    request = _recovery_request()
    result = issuer.issue_v13_recovery(
        _v13_recovery_facts(worktree, lease_doc, state_doc), request, key, eddsa, now=NOW,
    )
    assert result["decision"] == "SIGNED"
    assert result["plan"]["recovery_kind"] == "REWORK_FROM_VERIFYING"
    successor = _v13_successor_payload(base, result["lease_id"])
    assert successor["task_id"] == "TASK-test"
    assert successor["revision"] == 2
    assert successor["resources"] == prior["resources"]
    assert successor["authority_epoch"] == prior["authority_epoch"]
    assert successor["parent_lease_id"] is None
    digest = hashlib.sha256(b"owner-session").hexdigest()
    assert (base / "bindings" / digest / f"{result['lease_id']}.json").exists()


def test_v13_recovery_declared_state_must_match_reality(monkeypatch, tmp_path):
    base = _v13_base(monkeypatch, tmp_path)
    worktree = tmp_path / "wt"
    worktree.mkdir()
    key = ECC.generate(curve="Ed25519")
    request = _recovery_request()
    # Declared expired but actually live: the verified documents disagree.
    live = _v13_payload(worktree)
    l_doc, s_doc, l_id = _v13_store(base, live, key)
    lie = _v13_recovery_facts(worktree, l_doc, s_doc, prior_lease_state="expired")
    assert issuer.issue_v13_recovery(lie, request, key, eddsa, now=NOW)[
        "reason_code"
    ] == "recovery_prior_lease_state_mismatch"
    # Declared active never reaches signing (the pure plan holds first).
    truth = _v13_recovery_facts(worktree, l_doc, s_doc, prior_lease_state="active")
    assert issuer.issue_v13_recovery(truth, request, key, eddsa, now=NOW)[
        "reason_code"
    ] == "recovery_prior_lease_still_active"
    # Declared revoked must match a truly revoked state document.
    expired = _v13_payload(worktree, expires_at=(NOW - timedelta(hours=1)).isoformat())
    e_doc, e_state, e_id = _v13_store(base, expired, key)
    wrong = _v13_recovery_facts(worktree, e_doc, e_state, prior_lease_state="revoked")
    assert issuer.issue_v13_recovery(wrong, request, key, eddsa, now=NOW)[
        "reason_code"
    ] == "recovery_prior_lease_state_mismatch"


def test_v13_recovery_holds_on_ineligible_workspace_or_missing_documents(
    monkeypatch, tmp_path
):
    base = _v13_base(monkeypatch, tmp_path)
    worktree = tmp_path / "wt"
    worktree.mkdir()
    other = tmp_path / "other"
    other.mkdir()
    key = ECC.generate(curve="Ed25519")
    request = _recovery_request()
    # Prior lease binds a different worktree than the registering lane.
    prior = _v13_payload(other, expires_at=(NOW - timedelta(minutes=1)).isoformat())
    lease_doc, state_doc, _ = _v13_store(base, prior, key)
    facts = _v13_recovery_facts(worktree, lease_doc, state_doc)
    assert issuer.issue_v13_recovery(facts, request, key, eddsa, now=NOW)[
        "reason_code"
    ] == "recovery_workspace_owner_ineligible"
    # Verbs narrowed below the development set are ineligible too.
    narrowed = _v13_payload(
        worktree,
        expires_at=(NOW - timedelta(minutes=1)).isoformat(),
        resources=[{"kind": "project", "identity": str(worktree), "verbs": ["read"]}],
    )
    n_doc, n_state, _ = _v13_store(base, narrowed, key)
    assert issuer.issue_v13_recovery(
        _v13_recovery_facts(worktree, n_doc, n_state), request, key, eddsa, now=NOW,
    )["reason_code"] == "recovery_workspace_owner_ineligible"
    # Missing or forged prior documents are a HOLD, never a signing.
    assert issuer.issue_v13_recovery(
        _v13_recovery_facts(worktree, b"", state_doc), request, key, eddsa, now=NOW,
    )["reason_code"] == "v13_lease_document_invalid"
    # Pure-plan HOLDs pass through untouched.
    plan_hold = _v13_recovery_facts(
        worktree, lease_doc, state_doc, revise_evidence_digest="b" * 64,
    )
    assert issuer.issue_v13_recovery(plan_hold, request, key, eddsa, now=NOW)[
        "reason_code"
    ] == "recovery_evidence_mismatch"


def test_v13_recovery_is_idempotent(monkeypatch, tmp_path):
    base = _v13_base(monkeypatch, tmp_path)
    worktree = tmp_path / "wt"
    worktree.mkdir()
    key = ECC.generate(curve="Ed25519")
    prior = _v13_payload(worktree, expires_at=(NOW - timedelta(minutes=1)).isoformat())
    lease_doc, state_doc, ident = _v13_store(base, prior, key)
    request = _recovery_request()
    facts = _v13_recovery_facts(worktree, lease_doc, state_doc)
    first = issuer.issue_v13_recovery(facts, request, key, eddsa, now=NOW)
    assert first["decision"] == "SIGNED" and first["idempotent"] is False
    second = issuer.issue_v13_recovery(facts, request, key, eddsa, now=NOW)
    assert second == {
        "decision": "SIGNED",
        "lease_id": first["lease_id"],
        "idempotent": True,
        "plan": first["plan"],
    }


# --- V13 candidate CLI entries (main: renew-v13 / recovery-v13) --------------
#
# The CLI layer must prove the real call chain: installed-trust key load,
# real prior documents read from the store, Host-collected facts from the
# protected repo ledgers, digest-bound stdin request, and non-zero exit on
# every HOLD. Installation-shape and root-trust primitives are covered by
# their own cases, so they are stubbed here.


def _v13_cli_env(monkeypatch, tmp_path):
    base = _v13_base(monkeypatch, tmp_path)
    monkeypatch.setattr(issuer, "_check_installed", lambda *a, **k: None)
    monkeypatch.setattr(issuer, "_crypto", lambda: (ECC, eddsa))
    monkeypatch.setattr(issuer, "_verify_public_trust", lambda key, module: None)
    return base


def _v13_cli_key(base, key):
    private = base / "private" / "task-ed25519.pem"
    private.write_bytes(key.export_key(format="PEM").encode())
    os.chmod(private, 0o600)


def _v13_cli_repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["/usr/bin/git", "init", "-q", str(repo)], check=True,
                   capture_output=True)
    real = os.path.realpath(str(repo))
    audit = Path(real) / "data" / "audit"
    (audit / "tasks").mkdir(parents=True)
    return real, audit


def _v13_cli_ledgers(audit, *, lane_id, goal_id, task_id, worktree, revise_digest):
    lane_row = {
        "lane_id": lane_id, "goal_id": goal_id, "owner_session_id": "owner-session",
        "status": "verifying", "worktree": worktree, "paths": ["src/x.py"],
        "version": 7, "head_sha": "0" * 40,
    }
    (audit / "lanes.jsonl").write_text(json.dumps(lane_row) + "\n")
    task_row = {"task_id": task_id, "goal_id": goal_id, "status": "in_progress"}
    (audit / "tasks" / f"{goal_id}.jsonl").write_text(json.dumps(task_row) + "\n")
    if revise_digest:
        revise = {
            "lane_id": lane_id, "state": "revise_or_fail",
            "batch_diff_sha256": revise_digest,
            "recorded_at": "2026-12-07T01:00:00+08:00",
        }
        (audit / "review_obligations.jsonl").write_text(json.dumps(revise) + "\n")


def _v13_cli_recovery_request(**over):
    request = {
        "schema": issuer._RECOVERY_SCHEMA,
        "recovery_kind": "REWORK_FROM_VERIFYING",
        "lane_id": "lane-v13cli00001",
        "goal_id": "GOAL-v13clitst",
        "task_id": "TASK-v13clitst",
        "owner_session_id": "owner-session",
        "ttl_seconds": 3600,
        "requested_paths": ["src/x.py"],
        "evidence_digest": "a" * 64,
    }
    request.update(over)
    return request


def _v13_cli_stdin(monkeypatch, raw):
    monkeypatch.setattr(
        issuer.sys, "stdin",
        SimpleNamespace(buffer=SimpleNamespace(read=lambda limit: raw)),
    )


def test_v13_cli_renew_replaces_active_lease(monkeypatch, tmp_path, capsys):
    base = _v13_cli_env(monkeypatch, tmp_path)
    worktree = tmp_path / "wt"
    worktree.mkdir()
    key = ECC.generate(curve="Ed25519")
    _v13_cli_key(base, key)
    prior = _v13_payload(
        worktree, expires_at=(datetime.now(UTC) + timedelta(hours=2)).isoformat()
    )
    _v13_store(base, prior, key)
    rc = issuer.main(["--mode", "renew-v13", "--lease-id", prior["lease_id"],
                      "--ttl-seconds", "3600"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["decision"] == "SIGNED" and out["renewed_from"] == prior["lease_id"]
    assert len(list((base / "leases").glob("*.json"))) == 2
    successor = json.loads(
        (base / "leases" / f"{out['lease_id']}.json").read_bytes()
    )["payload"]
    assert successor["revision"] == prior["revision"] + 1
    assert successor["resources"] == prior["resources"]
    assert successor["goal_id"] == prior["goal_id"]
    prior_state = json.loads(
        (base / "states" / f"{prior['lease_id']}.json").read_bytes()
    )["payload"]
    assert prior_state["status"] == "revoked"


def test_v13_cli_renew_holds_expired_prior_without_side_effect(
    monkeypatch, tmp_path, capsys,
):
    base = _v13_cli_env(monkeypatch, tmp_path)
    worktree = tmp_path / "wt"
    worktree.mkdir()
    key = ECC.generate(curve="Ed25519")
    _v13_cli_key(base, key)
    prior = _v13_payload(worktree, expires_at=(NOW - timedelta(minutes=1)).isoformat())
    _v13_store(base, prior, key)
    rc = issuer.main(["--mode", "renew-v13", "--lease-id", prior["lease_id"],
                      "--ttl-seconds", "3600"])
    assert rc == 1
    assert json.loads(capsys.readouterr().out)["reason_code"] == "renewal_lease_expired"
    assert len(list((base / "leases").glob("*.json"))) == 1


def test_v13_cli_rejects_legacy_argument_mix(monkeypatch, tmp_path, capsys):
    _v13_cli_env(monkeypatch, tmp_path)
    assert issuer.main(["--mode", "renew-v13",
                        "--lease-id", "lease-v13prior00000000000000000000001",
                        "--repo", "x"]) == 1
    assert json.loads(capsys.readouterr().out)["reason"] == "v13_arguments_invalid"
    with pytest.raises(SystemExit):
        issuer.main(["--mode", "totally-unknown"])


def test_v13_cli_recovery_signs_rework_from_real_ledgers(
    monkeypatch, tmp_path, capsys,
):
    base = _v13_cli_env(monkeypatch, tmp_path)
    key = ECC.generate(curve="Ed25519")
    _v13_cli_key(base, key)
    repo, audit = _v13_cli_repo(tmp_path)
    _v13_cli_ledgers(audit, lane_id="lane-v13cli00001", goal_id="GOAL-v13clitst",
                     task_id="TASK-v13clitst", worktree=repo, revise_digest="a" * 64)
    prior = _v13_payload(
        repo, goal_id="GOAL-v13clitst", lane_id="lane-v13cli00001",
        owner_session_id="owner-session",
        expires_at=(NOW - timedelta(minutes=1)).isoformat(),
    )
    _v13_store(base, prior, key)
    request = _v13_cli_recovery_request()
    raw = (json.dumps(request) + "\n").encode()
    _v13_cli_stdin(monkeypatch, raw)
    rc = issuer.main(["--mode", "recovery-v13", "--lease-id", prior["lease_id"],
                      "--workspace", repo,
                      "--request-sha256", hashlib.sha256(raw).hexdigest()])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["decision"] == "SIGNED" and out["idempotent"] is False
    successor = json.loads(
        (base / "leases" / f"{out['lease_id']}.json").read_bytes()
    )["payload"]
    assert successor["task_id"] == "TASK-v13clitst"
    assert successor["revision"] == prior["revision"] + 1
    assert successor["resources"] == prior["resources"]
    prior_state = json.loads(
        (base / "states" / f"{prior['lease_id']}.json").read_bytes()
    )["payload"]
    # REWORK issues a successor for an already-expired prior; the prior
    # state stays untouched for audit and the runtime ignores expired
    # leases, so no revoke step runs on this path.
    assert prior_state["status"] == "active"


def test_v13_cli_recovery_holds_active_prior(monkeypatch, tmp_path, capsys):
    base = _v13_cli_env(monkeypatch, tmp_path)
    key = ECC.generate(curve="Ed25519")
    _v13_cli_key(base, key)
    repo, audit = _v13_cli_repo(tmp_path)
    _v13_cli_ledgers(audit, lane_id="lane-v13cli00001", goal_id="GOAL-v13clitst",
                     task_id="TASK-v13clitst", worktree=repo, revise_digest="a" * 64)
    prior = _v13_payload(repo, goal_id="GOAL-v13clitst",
                         lane_id="lane-v13cli00001",
                         owner_session_id="owner-session",
                         expires_at=(datetime.now(UTC) + timedelta(hours=2)).isoformat())
    _v13_store(base, prior, key)
    request = _v13_cli_recovery_request()
    raw = (json.dumps(request) + "\n").encode()
    _v13_cli_stdin(monkeypatch, raw)
    rc = issuer.main(["--mode", "recovery-v13", "--lease-id", prior["lease_id"],
                      "--workspace", repo,
                      "--request-sha256", hashlib.sha256(raw).hexdigest()])
    assert rc == 1
    assert json.loads(capsys.readouterr().out)["reason_code"] == (
        "recovery_prior_lease_state_mismatch"
    )
    assert len(list((base / "leases").glob("*.json"))) == 1


def test_v13_cli_recovery_rejects_digest_mismatch(monkeypatch, tmp_path, capsys):
    base = _v13_cli_env(monkeypatch, tmp_path)
    key = ECC.generate(curve="Ed25519")
    _v13_cli_key(base, key)
    repo, audit = _v13_cli_repo(tmp_path)
    _v13_cli_ledgers(audit, lane_id="lane-v13cli00001", goal_id="GOAL-v13clitst",
                     task_id="TASK-v13clitst", worktree=repo, revise_digest="a" * 64)
    prior = _v13_payload(repo, goal_id="GOAL-v13clitst",
                         lane_id="lane-v13cli00001",
                         owner_session_id="owner-session",
                         expires_at=(NOW - timedelta(minutes=1)).isoformat())
    _v13_store(base, prior, key)
    request = _v13_cli_recovery_request()
    raw = (json.dumps(request) + "\n").encode()
    _v13_cli_stdin(monkeypatch, raw)
    rc = issuer.main(["--mode", "recovery-v13", "--lease-id", prior["lease_id"],
                      "--workspace", repo,
                      "--request-sha256", "b" * 64])
    assert rc == 1
    assert json.loads(capsys.readouterr().out)["reason"] == "v13_request_digest_mismatch"


def test_v13_cli_recovery_rejects_goal_mismatch(monkeypatch, tmp_path, capsys):
    base = _v13_cli_env(monkeypatch, tmp_path)
    key = ECC.generate(curve="Ed25519")
    _v13_cli_key(base, key)
    repo, audit = _v13_cli_repo(tmp_path)
    _v13_cli_ledgers(audit, lane_id="lane-v13cli00001", goal_id="GOAL-v13clitst",
                     task_id="TASK-v13clitst", worktree=repo, revise_digest="a" * 64)
    prior = _v13_payload(repo, goal_id="GOAL-v13clitst",
                         lane_id="lane-v13cli00001",
                         owner_session_id="owner-session",
                         expires_at=(NOW - timedelta(minutes=1)).isoformat())
    _v13_store(base, prior, key)
    request = _v13_cli_recovery_request(goal_id="GOAL-v13other")
    raw = (json.dumps(request) + "\n").encode()
    _v13_cli_stdin(monkeypatch, raw)
    rc = issuer.main(["--mode", "recovery-v13", "--lease-id", prior["lease_id"],
                      "--workspace", repo,
                      "--request-sha256", hashlib.sha256(raw).hexdigest()])
    assert rc == 1
    assert json.loads(capsys.readouterr().out)["reason"] == "v13_prior_goal_mismatch"


def test_v13_cli_recovery_holds_without_revise_evidence(
    monkeypatch, tmp_path, capsys,
):
    base = _v13_cli_env(monkeypatch, tmp_path)
    key = ECC.generate(curve="Ed25519")
    _v13_cli_key(base, key)
    repo, audit = _v13_cli_repo(tmp_path)
    _v13_cli_ledgers(audit, lane_id="lane-v13cli00001", goal_id="GOAL-v13clitst",
                     task_id="TASK-v13clitst", worktree=repo, revise_digest="")
    prior = _v13_payload(repo, goal_id="GOAL-v13clitst",
                         lane_id="lane-v13cli00001",
                         owner_session_id="owner-session",
                         expires_at=(NOW - timedelta(minutes=1)).isoformat())
    _v13_store(base, prior, key)
    request = _v13_cli_recovery_request()
    raw = (json.dumps(request) + "\n").encode()
    _v13_cli_stdin(monkeypatch, raw)
    rc = issuer.main(["--mode", "recovery-v13", "--lease-id", prior["lease_id"],
                      "--workspace", repo,
                      "--request-sha256", hashlib.sha256(raw).hexdigest()])
    assert rc == 1
    assert json.loads(capsys.readouterr().out)["reason_code"] == (
        "recovery_evidence_missing"
    )
    assert len(list((base / "leases").glob("*.json"))) == 1


def test_v13_renew_then_discover_run_continuation_end_to_end(
    monkeypatch, tmp_path,
):
    """Real entry chain: issue -> discover -> renew-v13 -> discover again.

    The run-side consumer (RootOwnedTaskAuthority at the same trust root)
    must skip the revoked prior binding, find exactly the pinned successor,
    reject the revoked prior by lease id, and HOLD ambiguous if a second
    active binding appears. Only the OS privilege premises (root-owned
    trust files, distinct issuer uid, /Library ancestor) are relaxed to the
    test uid; signing, schemas, state binding and traversal run for real.
    The store is anchored under the run checkout root (never /private/tmp)
    so the genuine 0o002 ancestor traversal passes on its own merits.
    """
    base = _v13_private_trust_base(
        monkeypatch, tmp_path, "renew-then-discover-e2e")
    try:
        _v13_renew_then_discover_run_continuation_body(
            monkeypatch, tmp_path, base)
    finally:
        shutil.rmtree(base.parent, ignore_errors=True)


def _v13_renew_then_discover_run_continuation_body(
    monkeypatch, tmp_path, base,
):
    """Body of the E2E chain; ``base`` is the private trust anchor."""
    import llm_loop.tools.task_authority as task_authority

    worktree = tmp_path / "wt"
    worktree.mkdir()
    key = ECC.generate(curve="Ed25519")
    _v13_cli_key(base, key)
    session = "owner-session"
    real_uid = os.getuid()

    # Same-root trust anchor for the run-side consumer.
    public = key.public_key().export_key(format="PEM").encode()
    (base / "public_key.pem").write_bytes(public)
    os.chmod(base / "public_key.pem", 0o644)
    trust = {
        "schema": "lfl.task-authority-trust/v1",
        "issuer_uid": real_uid,
        "public_key_sha256": hashlib.sha256(public).hexdigest(),
    }
    (base / "trust.json").write_text(json.dumps(trust, sort_keys=True))
    os.chmod(base / "trust.json", 0o644)

    # Relax only the OS privilege premises of the read helpers.
    monkeypatch.setattr(task_authority.os, "getuid", lambda: 4294967294)

    def _relaxed_ancestor(path, info):
        return stat.S_ISDIR(info.st_mode) and not info.st_mode & 0o002

    monkeypatch.setattr(
        task_authority, "_trusted_root_ancestor", _relaxed_ancestor)

    def _relaxed_read_root(path):
        path = Path(path)
        parent = path.parent
        while True:
            info = os.lstat(parent)
            if not stat.S_ISDIR(info.st_mode) or info.st_mode & 0o002:
                raise task_authority.TaskAuthorityError(
                    "authority_store_untrusted")
            if parent == parent.parent:
                break
            parent = parent.parent
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            info = os.fstat(fd)
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid not in (0, real_uid)
                or info.st_mode & 0o022
                or info.st_nlink != 1
            ):
                raise task_authority.TaskAuthorityError(
                    "authority_store_untrusted")
            return path.read_bytes()
        finally:
            os.close(fd)

    monkeypatch.setattr(
        task_authority, "_read_root_owned", _relaxed_read_root)

    authority = task_authority.RootOwnedTaskAuthority(base)

    # v1 lease, published binding, discoverable (real wall-clock window).
    prior = _v13_payload(
        worktree, issued_at=datetime.now(UTC).isoformat(),
        expires_at=(datetime.now(UTC) + timedelta(hours=2)).isoformat(),
    )
    lease_doc, state_doc, prior_id = _v13_store(base, prior, key)
    issuer._v13_publish_binding(session, prior_id)
    claims = authority.discover_for_session(session)
    assert claims.lease_id == prior_id and claims.revision == 1

    # renew-v13 on the real signed documents; successor pins scope.
    result = issuer.renew_lease_v13_candidate(
        lease_doc, state_doc, key, eddsa,
        now=datetime.now(UTC) + timedelta(minutes=1), ttl_seconds=3600,
    )
    assert result["decision"] == "SIGNED"
    successor_id = result["lease_id"]

    # Run restart: revoked prior skipped, exactly the successor found.
    claims = authority.discover_for_session(session)
    assert claims.lease_id == successor_id
    assert claims.revision == 2
    assert claims.goal_id == prior["goal_id"]
    assert claims.task_id == prior["task_id"]
    assert claims.owner_session_id == session
    assert claims.resources[0].identity == str(worktree)
    with pytest.raises(task_authority.TaskAuthorityError) as exc:
        authority.load(prior_id)
    assert exc.value.reason_code == "authority_lease_revoked"

    # A second active binding for the same session is ambiguous: HOLD.
    twin = _v13_payload(worktree, lease_id="lease-v13twin0000000000000000001",
                        issued_at=(datetime.now(UTC) - timedelta(minutes=2)).isoformat(),
                        expires_at=(datetime.now(UTC) + timedelta(hours=3)).isoformat())
    _v13_store(base, twin, key)
    issuer._v13_publish_binding(session, twin["lease_id"])
    with pytest.raises(task_authority.TaskAuthorityError) as exc:
        authority.discover_for_session(session)
    assert exc.value.reason_code == "authority_bindings_ambiguous"


def test_v13_run_side_rejects_world_writable_store_ancestor(tmp_path, monkeypatch):
    """Negative: a world-writable store root must stay rejected.

    The relaxed-uid E2E patches above only drop the root-UID premise; the
    real ``0o002`` ancestor and file-mode checks stay active. This case
    proves it: a 0o777 store root is refused by the genuine traversal with
    ``authority_store_untrusted``, so the storage-location fix cannot be
    mistaken for a disabled check.
    """
    import llm_loop.tools.task_authority as task_authority

    real_uid = os.getuid()
    base = tmp_path / "task-authority"
    for rel in ("leases", "states", "bindings", "private"):
        (base / rel).mkdir(parents=True)
    key = ECC.generate(curve="Ed25519")
    public = key.public_key().export_key(format="PEM").encode()
    (base / "public_key.pem").write_bytes(public)
    os.chmod(base / "public_key.pem", 0o644)
    trust = {
        "schema": "lfl.task-authority-trust/v1",
        "issuer_uid": real_uid,
        "public_key_sha256": hashlib.sha256(public).hexdigest(),
    }
    (base / "trust.json").write_text(json.dumps(trust, sort_keys=True))
    os.chmod(base / "trust.json", 0o644)
    base.chmod(0o777)

    monkeypatch.setattr(task_authority.os, "getuid", lambda: 4294967294)

    def _relaxed_ancestor(path, info):
        return stat.S_ISDIR(info.st_mode) and not info.st_mode & 0o002

    monkeypatch.setattr(
        task_authority, "_trusted_root_ancestor", _relaxed_ancestor)

    def _relaxed_read_root(path):
        path = Path(path)
        parent = path.parent
        while True:
            info = os.lstat(parent)
            if not stat.S_ISDIR(info.st_mode) or info.st_mode & 0o002:
                raise task_authority.TaskAuthorityError(
                    "authority_store_untrusted")
            if parent == parent.parent:
                break
            parent = parent.parent
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            info = os.fstat(fd)
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid not in (0, real_uid)
                or info.st_mode & 0o022
                or info.st_nlink != 1
            ):
                raise task_authority.TaskAuthorityError(
                    "authority_store_untrusted")
            return path.read_bytes()
        finally:
            os.close(fd)

    monkeypatch.setattr(
        task_authority, "_read_root_owned", _relaxed_read_root)

    authority = task_authority.RootOwnedTaskAuthority(base)
    _v13_store(base, _v13_payload(tmp_path / "wt"), key)
    with pytest.raises(task_authority.TaskAuthorityError) as exc:
        authority.discover_for_session("owner-session")
    assert exc.value.reason_code == "authority_store_untrusted"


# --- P1 remediation (independent review pair0 subagent_044553fee610) ---------
# Crash-window convergence stays owner-bounded and double authority must be
# unreachable; the signed prior owner/lane pin every recovery request.


def test_v13_renewal_crash_window_converges_without_dual_authority(monkeypatch, tmp_path):
    """Successor persisted but prior still durably active (crash between the
    two writes) -> a replay finishes the prior revocation BEFORE publishing
    the binding, so only the successor is ever discoverable."""
    base = _v13_base(monkeypatch, tmp_path)
    worktree = tmp_path / "wt"
    worktree.mkdir()
    key = ECC.generate(curve="Ed25519")
    prior = _v13_payload(worktree)
    lease_doc, state_doc, ident = _v13_store(base, prior, key)
    tentative, _digest, successor_id = _v13_renew_intent(prior)
    # Simulate the crash window: successor documents persisted, prior state
    # still active, no binding published.
    successor = dict(
        tentative,
        issued_at=(NOW + timedelta(minutes=5)).isoformat(),
        expires_at=(NOW + timedelta(minutes=5) + timedelta(seconds=3600)).isoformat(),
    )
    successor_doc, successor_state_doc, _sid = issuer._v13_sign_lease_pair(successor, key, eddsa)
    (base / "leases" / f"{successor_id}.json").write_bytes(successor_doc)
    (base / "states" / f"{successor_id}.json").write_bytes(successor_state_doc)
    result = issuer.renew_lease_v13_candidate(
        lease_doc, state_doc, key, eddsa,
        now=NOW + timedelta(minutes=5), ttl_seconds=3600,
    )
    assert result["decision"] == "SIGNED"
    assert result["idempotent"] is True
    assert result["lease_id"] == successor_id
    # The prior is durably revoked before the binding exists: no dual authority.
    prior_state = json.loads((base / "states" / f"{ident}.json").read_bytes())["payload"]
    assert prior_state["status"] == "revoked"
    digest = hashlib.sha256(b"owner-session").hexdigest()
    binding = json.loads((base / "bindings" / digest / f"{successor_id}.json").read_bytes())
    assert binding["lease_id"] == successor_id


def test_v13_renewal_idempotent_rejects_cross_owner_successor(monkeypatch, tmp_path):
    """A validly-signed successor for a DIFFERENT owner is never converged:
    HOLD and no binding is published under this owner."""
    base = _v13_base(monkeypatch, tmp_path)
    worktree = tmp_path / "wt"
    worktree.mkdir()
    key = ECC.generate(curve="Ed25519")
    prior = _v13_payload(worktree)
    lease_doc, state_doc, ident = _v13_store(base, prior, key)
    tentative, _digest, successor_id = _v13_renew_intent(prior)
    foreign = dict(
        tentative,
        owner_session_id="foreign-session",
        issued_at=(NOW + timedelta(minutes=5)).isoformat(),
        expires_at=(NOW + timedelta(minutes=5) + timedelta(seconds=3600)).isoformat(),
    )
    foreign_doc, foreign_state_doc, _sid = issuer._v13_sign_lease_pair(foreign, key, eddsa)
    (base / "leases" / f"{successor_id}.json").write_bytes(foreign_doc)
    (base / "states" / f"{successor_id}.json").write_bytes(foreign_state_doc)
    result = issuer.renew_lease_v13_candidate(
        lease_doc, state_doc, key, eddsa,
        now=NOW + timedelta(minutes=5), ttl_seconds=3600,
    )
    assert result == {"decision": "HOLD", "reason_code": "renewal_successor_mismatch"}
    digest = hashlib.sha256(b"owner-session").hexdigest()
    assert not (base / "bindings" / digest / f"{successor_id}.json").exists()


def test_v13_renewal_idempotent_rejects_forged_successor(monkeypatch, tmp_path):
    """A successor document that does not verify against the issuer key is a
    forged artifact: fail closed, publish nothing."""
    base = _v13_base(monkeypatch, tmp_path)
    worktree = tmp_path / "wt"
    worktree.mkdir()
    key = ECC.generate(curve="Ed25519")
    prior = _v13_payload(worktree)
    lease_doc, state_doc, ident = _v13_store(base, prior, key)
    tentative, _digest, successor_id = _v13_renew_intent(prior)
    other_key = ECC.generate(curve="Ed25519")
    forged = dict(
        tentative,
        issued_at=(NOW + timedelta(minutes=5)).isoformat(),
        expires_at=(NOW + timedelta(minutes=5) + timedelta(seconds=3600)).isoformat(),
    )
    forged_doc, forged_state_doc, _sid = issuer._v13_sign_lease_pair(forged, other_key, eddsa)
    (base / "leases" / f"{successor_id}.json").write_bytes(forged_doc)
    (base / "states" / f"{successor_id}.json").write_bytes(forged_state_doc)
    # A forged successor document does not verify against the issuer key:
    # the convergence path raises (the CLI layer renders it as a HOLD) and
    # nothing is ever published.
    with pytest.raises(issuer.IssuerHoldError, match="v13_lease_signature_invalid"):
        issuer.renew_lease_v13_candidate(
            lease_doc, state_doc, key, eddsa,
            now=NOW + timedelta(minutes=5), ttl_seconds=3600,
        )
    digest = hashlib.sha256(b"owner-session").hexdigest()
    assert not (base / "bindings" / digest / f"{successor_id}.json").exists()


def test_v13_recovery_holds_on_prior_owner_or_lane_mismatch(monkeypatch, tmp_path):
    """P1-1: the signed prior owner/lane pin the recovery request. A request
    whose owner or lane differs from the verified prior documents must HOLD
    before anything is minted or published."""
    base = _v13_base(monkeypatch, tmp_path)
    worktree = tmp_path / "wt"
    worktree.mkdir()
    key = ECC.generate(curve="Ed25519")
    request = _recovery_request()
    # Signed prior belongs to another owner than the requesting lane/session.
    foreign_owner = _v13_payload(
        worktree,
        owner_session_id="prior-owner",
        expires_at=(NOW - timedelta(minutes=1)).isoformat(),
    )
    o_doc, o_state, _oid = _v13_store(base, foreign_owner, key)
    owner_facts = _v13_recovery_facts(worktree, o_doc, o_state)
    assert issuer.issue_v13_recovery(owner_facts, request, key, eddsa, now=NOW)[
        "reason_code"
    ] == "recovery_prior_owner_mismatch"
    # Signed prior belongs to another lane than the request names.
    foreign_lane = _v13_payload(
        worktree,
        lane_id="lane-99999999",
        expires_at=(NOW - timedelta(minutes=1)).isoformat(),
    )
    l_doc, l_state, _lid = _v13_store(base, foreign_lane, key)
    lane_facts = _v13_recovery_facts(worktree, l_doc, l_state)
    assert issuer.issue_v13_recovery(lane_facts, request, key, eddsa, now=NOW)[
        "reason_code"
    ] == "recovery_prior_lane_mismatch"
    # Nothing was published for either rejected request (the binding
    # directory may not even exist when the issuer held before publishing).
    digest = hashlib.sha256(b"owner-session").hexdigest()
    owner_dir = base / "bindings" / digest
    assert not owner_dir.exists() or not any(owner_dir.iterdir())


def test_v13_recovery_idempotent_rejects_cross_owner_successor(monkeypatch, tmp_path):
    """An existing successor document signed for a DIFFERENT owner is never
    converged into this owner's bindings."""
    base = _v13_base(monkeypatch, tmp_path)
    worktree = tmp_path / "wt"
    worktree.mkdir()
    key = ECC.generate(curve="Ed25519")
    prior = _v13_payload(worktree, expires_at=(NOW - timedelta(minutes=1)).isoformat())
    lease_doc, state_doc, ident = _v13_store(base, prior, key)
    tentative = {
        "schema": "lfl.task-capability-lease/v1",
        "lease_id": None,
        "goal_id": prior["goal_id"],
        "task_id": prior["task_id"],
        "owner_session_id": prior["owner_session_id"],
        "agent_id": prior["agent_id"],
        "lane_id": prior["lane_id"],
        "revision": prior["revision"] + 1,
        "authority_epoch": prior["authority_epoch"],
        "parent_lease_id": None,
        "resources": prior["resources"],
    }
    digest = issuer._v13_intent_digest("REWORK_FROM_VERIFYING", tentative)
    successor_id = issuer._v13_successor_id(prior["lease_id"], prior["revision"], digest)
    tentative["lease_id"] = successor_id
    foreign = dict(
        tentative,
        owner_session_id="foreign-session",
        issued_at=NOW.isoformat(),
        expires_at=(NOW + timedelta(seconds=3600)).isoformat(),
    )
    foreign_doc, foreign_state_doc, _sid = issuer._v13_sign_lease_pair(foreign, key, eddsa)
    (base / "leases" / f"{successor_id}.json").write_bytes(foreign_doc)
    (base / "states" / f"{successor_id}.json").write_bytes(foreign_state_doc)
    result = issuer.issue_v13_recovery(
        _v13_recovery_facts(worktree, lease_doc, state_doc),
        _recovery_request(), key, eddsa, now=NOW,
    )
    assert result == {"decision": "HOLD", "reason_code": "recovery_successor_mismatch"}
    digest = hashlib.sha256(b"owner-session").hexdigest()
    assert not (base / "bindings" / digest / f"{successor_id}.json").exists()


def test_v13_recovery_lock_cas_holds_on_concurrent_revoke(monkeypatch, tmp_path):
    """P1-2 (exact CAS): a revoke racing the plan gate flips the on-disk
    state to a genuinely signed revoked document while the verified
    prior_state still says active. The publication lock must HOLD on the
    moved baseline instead of minting a successor over it."""
    base = _v13_base(monkeypatch, tmp_path)
    worktree = tmp_path / "wt"
    worktree.mkdir()
    key = ECC.generate(curve="Ed25519")
    expired = _v13_payload(worktree, expires_at=(NOW - timedelta(hours=1)).isoformat())
    lease_doc, state_doc, l_id = _v13_store(base, expired, key)
    # Simulate the concurrent revoke: a real signed revoked state replaces
    # the on-disk state AFTER the facts (verified documents) were collected.
    revoked_doc, _ = issuer.revoked_state(lease_doc, key, eddsa)
    (base / "states" / f"{l_id}.json").write_bytes(revoked_doc)
    result = issuer.issue_v13_recovery(
        _v13_recovery_facts(worktree, lease_doc, state_doc),
        _recovery_request(), key, eddsa, now=NOW,
    )
    assert result["decision"] == "HOLD"
    assert result["reason_code"] == "recovery_prior_lease_state_mismatch"
    # No successor may exist for the raced lease.
    successor_id = issuer._v13_successor_id("recovery", l_id, expired["revision"])
    assert not (base / "leases" / f"{successor_id}.json").exists()


def test_v13_recovery_lock_cas_holds_on_state_sha_drift(monkeypatch, tmp_path):
    """P1-2 (exact CAS): a rewritten on-disk state document that keeps the
    same status but describes DIFFERENT lease bytes must HOLD (sha drift),
    not silently proceed to sign a successor over unknown state."""
    base = _v13_base(monkeypatch, tmp_path)
    worktree = tmp_path / "wt"
    worktree.mkdir()
    key = ECC.generate(curve="Ed25519")
    expired = _v13_payload(worktree, expires_at=(NOW - timedelta(hours=1)).isoformat())
    lease_doc, state_doc, l_id = _v13_store(base, expired, key)
    # Same lease id, same active status, different lease content: the drift
    # is visible only through the pinned lease_sha256.
    drifted = dict(expired)
    drifted["expires_at"] = (NOW + timedelta(hours=1)).isoformat()
    _v13_store(base, drifted, key)
    result = issuer.issue_v13_recovery(
        _v13_recovery_facts(worktree, lease_doc, state_doc),
        _recovery_request(), key, eddsa, now=NOW,
    )
    assert result["decision"] == "HOLD"
    assert result["reason_code"] == "recovery_prior_lease_state_mismatch"


def test_v13_cli_main_block_is_last_top_level_statement():
    """P1-1: a real ``python -I -S`` process executes module top-level
    statements in order, so the ``__main__`` guard must come after EVERY
    definition. The previous mid-file guard invoked main() before the V13
    renew/recovery helpers existed (NameError on every real invocation)."""
    import ast

    source = Path(issuer.__file__).read_text(encoding="utf-8")
    tail = ast.parse(source).body[-1]
    assert isinstance(tail, ast.If)
    compare = tail.test
    assert isinstance(compare, ast.Compare) and len(compare.ops) == 1
    assert isinstance(compare.left, ast.Name) and compare.left.id == "__name__"
    assert isinstance(compare.comparators[0], ast.Constant)
    assert compare.comparators[0].value == "__main__"


# --- V13 P1 remediation (2026-12-08): uniqueness ledger, gate, CAS, repair ----


def _v13_renew_intent(prior):
    """Deterministic renewal successor identity for one prior payload."""
    tentative = dict(prior)
    tentative["revision"] = int(prior["revision"]) + 1
    digest = issuer._v13_intent_digest("renewal", tentative)
    successor_id = issuer._v13_successor_id(
        prior["lease_id"], prior["revision"], digest
    )
    tentative["lease_id"] = successor_id
    return tentative, digest, successor_id


def test_v13_real_issuance_gate_state_matrix(monkeypatch, tmp_path):
    base = tmp_path / "task-authority"
    for rel in ("leases", "states", "bindings", "private"):
        (base / rel).mkdir(parents=True)
    monkeypatch.setattr(issuer, "_BASE", base)
    real_uid = os.getuid()
    monkeypatch.setattr(issuer, "_ISSUER_UID", real_uid)
    marker = base / "v13-real-issuance-enabled"
    assert issuer._v13_issuance_gate_state(marker) == "missing"
    assert issuer._v13_real_issuance_enabled() is False
    marker.write_bytes(b"on")
    marker.chmod(0o644)
    monkeypatch.setattr(issuer, "_ISSUER_UID", real_uid + 1017)
    assert issuer._v13_issuance_gate_state(marker) == "not_issuer_owned"
    assert issuer._v13_real_issuance_enabled() is False
    monkeypatch.setattr(issuer, "_ISSUER_UID", real_uid)
    marker.chmod(0o666)
    assert issuer._v13_issuance_gate_state(marker) == "group_other_writable"
    marker.unlink()
    marker.symlink_to(base / "leases")
    assert issuer._v13_issuance_gate_state(marker) == "symlink"
    assert issuer._v13_real_issuance_enabled() is False
    marker.unlink()
    marker.write_bytes(b"on")
    marker.chmod(0o644)
    assert issuer._v13_issuance_gate_state(marker) == "enabled"
    assert issuer._v13_real_issuance_enabled() is True


def test_v13_one_successor_slot_per_prior_across_intents(monkeypatch, tmp_path):
    base = _v13_base(monkeypatch, tmp_path)
    worktree = tmp_path / "wt"
    worktree.mkdir()
    key = ECC.generate(curve="Ed25519")
    prior = _v13_payload(worktree, expires_at=(NOW - timedelta(minutes=1)).isoformat())
    lease_doc, state_doc, ident = _v13_store(base, prior, key)
    facts = _v13_recovery_facts(worktree, lease_doc, state_doc)
    first = issuer.issue_v13_recovery(
        facts, _recovery_request(), key, eddsa, now=NOW,
    )
    assert first["decision"] == "SIGNED"
    # A DIFFERENT intent (renewal) over the same prior must HOLD, never
    # mint a second live successor (double authority).
    renewed = issuer.renew_lease_v13_candidate(
        lease_doc, state_doc, key, eddsa, now=NOW, ttl_seconds=3600,
    )
    assert renewed["decision"] == "HOLD"
    assert renewed["reason_code"] == "renewal_intent_conflict"
    # A different recovery KIND over the same prior must also HOLD at the
    # ledger, even when the plan itself would accept the RESUME facts.
    resume_facts = _v13_recovery_facts(
        worktree, lease_doc, state_doc,
        lane=_recovery_lane(status="active", worktree=str(worktree)),
        task=_recovery_task(status="done"),
        successor_task={
            "task_id": "TASK-test-002",
            "goal_id": "GOAL-test",
            "status": "in_progress",
        },
    )
    resumed = issuer.issue_v13_recovery(
        resume_facts,
        _recovery_request(kind="RESUME_AFTER_TASK_DONE", evidence_digest=""),
        key, eddsa, now=NOW,
    )
    assert resumed["decision"] == "HOLD"
    assert resumed["reason_code"] == "recovery_intent_conflict"
    # The original intent stays idempotent: same facts replay converges.
    replay = issuer.issue_v13_recovery(facts, _recovery_request(), key, eddsa, now=NOW)
    assert replay["decision"] == "SIGNED"
    assert replay["lease_id"] == first["lease_id"]
    assert replay["idempotent"] is True


def test_v13_renewal_replay_repairs_missing_state_document(monkeypatch, tmp_path):
    base = _v13_base(monkeypatch, tmp_path)
    worktree = tmp_path / "wt"
    worktree.mkdir()
    key = ECC.generate(curve="Ed25519")
    prior = _v13_payload(worktree)
    lease_doc, state_doc, ident = _v13_store(base, prior, key)
    first = issuer.renew_lease_v13_candidate(
        lease_doc, state_doc, key, eddsa, now=NOW, ttl_seconds=3600,
    )
    assert first["decision"] == "SIGNED"
    # P2-1 crash window: the successor STATE document is lost after the
    # lease half was persisted; the replayed renewal must repair the pair
    # to a fully signed, discoverable successor.
    (base / "states" / f"{first['lease_id']}.json").unlink()
    replay = issuer.renew_lease_v13_candidate(
        lease_doc, state_doc, key, eddsa, now=NOW, ttl_seconds=3600,
    )
    assert replay["decision"] == "SIGNED"
    assert replay["lease_id"] == first["lease_id"]
    assert replay["idempotent"] is True
    verified = issuer._v13_verify_state_document(
        (base / "states" / f"{first['lease_id']}.json").read_bytes(), key, eddsa
    )
    assert verified["lease_id"] == first["lease_id"]
    assert verified["status"] == "active"
    pem = key.public_key().export_key(format="PEM").encode()
    claims = verify_signed_task_lease(
        pem,
        (base / "leases" / f"{first['lease_id']}.json").read_bytes(),
        (base / "states" / f"{first['lease_id']}.json").read_bytes(),
        CapabilityRequest(
            prior["goal_id"], prior["task_id"], prior["owner_session_id"],
            prior["agent_id"], prior["lane_id"], 2,
            "project", str(worktree), "write",
        ),
        now=NOW + timedelta(minutes=6),
    )
    assert claims.lease_id == first["lease_id"]


def test_v13_recovery_replay_remints_missing_pair(monkeypatch, tmp_path):
    base = _v13_base(monkeypatch, tmp_path)
    worktree = tmp_path / "wt"
    worktree.mkdir()
    key = ECC.generate(curve="Ed25519")
    prior = _v13_payload(worktree, expires_at=(NOW - timedelta(minutes=1)).isoformat())
    lease_doc, state_doc, ident = _v13_store(base, prior, key)
    facts = _v13_recovery_facts(worktree, lease_doc, state_doc)
    first = issuer.issue_v13_recovery(facts, _recovery_request(), key, eddsa, now=NOW)
    assert first["decision"] == "SIGNED"
    # Crash between the ledger claim and the successor pair: replay must
    # deterministically re-mint the SAME successor id and complete.
    (base / "leases" / f"{first['lease_id']}.json").unlink()
    (base / "states" / f"{first['lease_id']}.json").unlink()
    replay = issuer.issue_v13_recovery(facts, _recovery_request(), key, eddsa, now=NOW)
    assert replay["decision"] == "SIGNED"
    assert replay["lease_id"] == first["lease_id"]
    assert replay["idempotent"] is True
    successor = _v13_successor_payload(base, first["lease_id"])
    assert successor["task_id"] == "TASK-test"
    assert successor["revision"] == 2


def test_v13_recovery_holds_when_fresh_state_rewritten(monkeypatch, tmp_path):
    base = _v13_base(monkeypatch, tmp_path)
    worktree = tmp_path / "wt"
    worktree.mkdir()
    key = ECC.generate(curve="Ed25519")
    prior = _v13_payload(worktree, expires_at=(NOW - timedelta(minutes=1)).isoformat())
    lease_doc, state_doc, ident = _v13_store(base, prior, key)
    # A validly signed but DIFFERENT state document (points at another lease
    # payload) sits on disk where the prior state belongs: the lock-free
    # read verified the original bytes, the in-lock re-verified fresh state
    # must mismatch and HOLD (P1-2 exact CAS, same-id-different-sha too).
    other = dict(prior, lease_id="lease-v13other00000000000000000000001")
    _, forged_state, _ = issuer._v13_sign_lease_pair(other, key, eddsa)
    (base / "states" / f"{ident}.json").write_bytes(forged_state)
    result = issuer.issue_v13_recovery(
        _v13_recovery_facts(worktree, lease_doc, state_doc),
        _recovery_request(), key, eddsa, now=NOW,
    )
    assert result["decision"] == "HOLD"
    assert result["reason_code"] == "recovery_prior_lease_state_mismatch"


def test_v13_successor_ledger_tamper_fails_closed(monkeypatch, tmp_path):
    base = _v13_base(monkeypatch, tmp_path)
    worktree = tmp_path / "wt"
    worktree.mkdir()
    key = ECC.generate(curve="Ed25519")
    prior = _v13_payload(worktree, expires_at=(NOW - timedelta(minutes=1)).isoformat())
    lease_doc, state_doc, ident = _v13_store(base, prior, key)
    facts = _v13_recovery_facts(worktree, lease_doc, state_doc)
    first = issuer.issue_v13_recovery(facts, _recovery_request(), key, eddsa, now=NOW)
    assert first["decision"] == "SIGNED"
    ledger = base / "v13-successors" / f"{ident}.json"
    assert ledger.exists()
    doc = json.loads(ledger.read_bytes())
    doc["payload"]["intent_digest"] = "f" * 64
    ledger.write_bytes(json.dumps(doc, sort_keys=True, separators=(",", ":")).encode())
    with pytest.raises(issuer.IssuerHoldError, match="v13_successor_ledger_corrupt"):
        issuer.issue_v13_recovery(facts, _recovery_request(), key, eddsa, now=NOW)
