"""Real Ed25519 one-use Host grant tests, with disposable local identities."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import dev_commit_host_authority as host

GRANT = "dev-commit-test-0123456789abcdef"
GOAL = "GOAL-20261120-022593f7"
REQ = "REQ-FLOW-004"
BASE = "a" * 40
HEAD = "b" * 40
TREE = "c" * 40


@pytest.fixture
def keys(monkeypatch):
    from Crypto.PublicKey import ECC
    from Crypto.Signature import eddsa

    monkeypatch.setattr(host, "_crypto", lambda: (ECC, eddsa))
    key = ECC.generate(curve="Ed25519")
    return key.export_key(format="PEM").encode(), key.public_key().export_key(format="PEM").encode()


@pytest.fixture
def store(tmp_path: Path):
    ledger = tmp_path / "dev-commit-ledger.jsonl"
    ledger.write_bytes(b"")
    ledger.chmod(0o600)
    receipts = tmp_path / "receipts"
    receipts.mkdir()
    return ledger, receipts


def _context() -> dict:
    return {
        "repo": host.REPO, "worktree": "/test/worktree", "branch": "feat/test",
        "head": HEAD, "tree": TREE, "base": BASE, "goal": GOAL, "req": REQ,
        "lane_id": "lane-123", "lane_version": 1, "message_sha256": "d" * 64,
        "paths": ["src/llm_loop/pkg/feature.py"],
    }


def _approval(ctx: dict, now: float) -> dict:
    return {
        "schema": "lfl.dev_commit.approval.v1", "approval_id": GRANT,
        "context": ctx, "expires_at": now + 240,
    }


def _receipt(ctx: dict, now: float) -> dict:
    return {
        "schema": "lfl.dev_gate.v1", "status": "PASS",
        "release_qualified": False, "goal_id": ctx["goal"],
        "req_id": ctx["req"], "base": ctx["base"], "head": ctx["head"],
        "staged_tree": ctx["tree"], "input_fingerprint": "e" * 64,
        "selected_tests": ["tests/unit/test_feature.py"],
        "checks": [
            {"exit_code": 0, "argv": ["-m", "ruff", "check"]},
            {"exit_code": 0, "argv": ["-m", "pyright"]},
            {"exit_code": 0, "argv": ["-m", "pytest", "-q"]},
        ],
        "completed_at": now - 1, "blockers": [],
    }


def _issue(keys, store, ctx, now):
    private, _ = keys
    ledger, receipts = store
    result = host.issue_grant(
        approval=_approval(ctx, now), context=ctx, private_pem=private,
        ledger=ledger, receipts=receipts, now=now, ledger_owner=os.geteuid(),
    )
    envelope = json.loads((receipts / f"{GRANT}.json").read_text())
    return result, envelope


def _consume(keys, store, ctx, receipt, envelope, now):
    _, public = keys
    ledger, _ = store
    return host.consume_grant(
        grant_id=GRANT, context=ctx, receipt=receipt, envelope=envelope,
        public_pem=public, ledger=ledger, now=now, ledger_owner=os.geteuid(),
    )


def test_real_ed25519_issue_consume_once(keys, store):
    now = time.time()
    ctx = _context()
    issued, envelope = _issue(keys, store, ctx, now)
    assert issued["decision"] == "SIGNED"
    result = _consume(keys, store, ctx, _receipt(ctx, now), envelope, now)
    assert result == {
        "decision": "CONSUMED", "grant_id": GRANT, "tree": TREE,
        "release_qualified": False,
    }
    with pytest.raises(host.HostHoldError, match="dev_grant_replayed"):
        _consume(keys, store, ctx, _receipt(ctx, now), envelope, now)
    with pytest.raises(host.HostHoldError, match="dev_approval_already_used"):
        _issue(keys, store, ctx, now)


@pytest.mark.parametrize("field", [
    "tree", "head", "base", "goal", "req", "branch", "lane_id",
    "lane_version", "message_sha256", "worktree",
])
def test_any_signed_context_change_denied(keys, store, field):
    now = time.time()
    ctx = _context()
    _, envelope = _issue(keys, store, ctx, now)
    changed = dict(ctx)
    changed[field] = "modified"
    with pytest.raises(host.HostHoldError, match="dev_grant_context_or_expiry_invalid"):
        _consume(keys, store, changed, _receipt(changed, now), envelope, now)


@pytest.mark.parametrize("field,value", [
    ("status", "DRY_RUN"),
    ("release_qualified", True),
    ("staged_tree", "0" * 40),
    ("input_fingerprint", "invalid"),
    ("selected_tests", []),
    ("checks", [{"exit_code": 1}]),
    ("checks", [{"exit_code": 0, "argv": ["-m", "pytest", "-q"]}]),
    ("completed_at", 0),
])
def test_untrusted_dev_receipt_denied(keys, store, field, value):
    now = time.time()
    ctx = _context()
    _, envelope = _issue(keys, store, ctx, now)
    receipt = _receipt(ctx, now)
    receipt[field] = value
    with pytest.raises(host.HostHoldError, match="dev_test_receipt_invalid"):
        _consume(keys, store, ctx, receipt, envelope, now)


def test_signature_tamper_and_wrong_public_key_denied(keys, store, monkeypatch):
    from Crypto.PublicKey import ECC

    now = time.time()
    ctx = _context()
    _, envelope = _issue(keys, store, ctx, now)
    tampered = json.loads(json.dumps(envelope))
    tampered["payload"]["context"]["tree"] = "0" * 40
    with pytest.raises(host.HostHoldError, match="dev_grant_signature_invalid"):
        _consume(keys, store, ctx, _receipt(ctx, now), tampered, now)
    wrong = ECC.generate(curve="Ed25519").public_key().export_key(format="PEM").encode()
    with pytest.raises(host.HostHoldError, match="dev_key_id_mismatch"):
        host.consume_grant(
            grant_id=GRANT, context=ctx, receipt=_receipt(ctx, now),
            envelope=envelope, public_pem=wrong, ledger=store[0],
            now=now, ledger_owner=os.geteuid(),
        )


def test_expiry_and_missing_ledger_fail_closed(keys, store):
    now = time.time()
    ctx = _context()
    _, envelope = _issue(keys, store, ctx, now)
    with pytest.raises(host.HostHoldError, match="dev_grant_context_or_expiry_invalid"):
        _consume(keys, store, ctx, _receipt(ctx, now + 301), envelope, now + 301)
    store[0].unlink()
    with pytest.raises(FileNotFoundError):
        _consume(keys, store, ctx, _receipt(ctx, now), envelope, now)


def test_root_approval_must_match_exact_context_and_freshness(keys, store):
    now = time.time()
    ctx = _context()
    bad = _approval(ctx, now)
    bad["context"] = {**ctx, "tree": "0" * 40}
    with pytest.raises(host.HostHoldError, match="owner_approval_invalid_or_stale"):
        host.issue_grant(
            approval=bad, context=ctx, private_pem=keys[0],
            ledger=store[0], receipts=store[1], now=now,
            ledger_owner=os.geteuid(),
        )
    bad = _approval(ctx, now)
    bad["expires_at"] = now + 900
    with pytest.raises(host.HostHoldError, match="owner_approval_invalid_or_stale"):
        host.issue_grant(
            approval=bad, context=ctx, private_pem=keys[0],
            ledger=store[0], receipts=store[1], now=now,
            ledger_owner=os.geteuid(),
        )
    assert store[0].read_bytes() == b""


def test_ledger_truncation_and_mode_refused(keys, store):
    now = time.time()
    ctx = _context()
    store[0].write_bytes(b'{"event":"issued"')
    with pytest.raises(host.HostHoldError, match="dev_ledger_truncated"):
        _issue(keys, store, ctx, now)
    store[0].write_bytes(b"")
    store[0].chmod(0o644)
    with pytest.raises(host.HostHoldError, match="dev_ledger_untrusted"):
        _issue(keys, store, ctx, now)


def _git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=True
    )
    return result.stdout.strip()


@pytest.fixture
def live_repo(tmp_path: Path):
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "feat/host-test")
    _git(root, "config", "user.email", "host@example.invalid")
    _git(root, "config", "user.name", "Host Test")
    _git(root, "remote", "add", "origin", f"https://github.com/{host.REPO}.git")
    (root / ".gitignore").write_text("data/audit/\n")
    source = root / "src" / "llm_loop" / "pkg" / "feature.py"
    source.parent.mkdir(parents=True)
    source.write_text("x = 1\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "initial")
    base = _git(root, "rev-parse", "HEAD")
    _git(root, "update-ref", "refs/heads/main", base)
    _git(root, "update-ref", "refs/remotes/origin/main", base)
    source.write_text("x = 2\n")
    _git(root, "add", "src/llm_loop/pkg/feature.py")
    audit = root / "data" / "audit"
    audit.mkdir(parents=True)
    lane = {
        "lane_id": "lane-host-test", "status": "active",
        "goal_id": GOAL, "branch": "feat/host-test",
        "worktree": str(root.resolve()), "base_main_sha": base,
        "version": 1, "paths": ["src/llm_loop/pkg/feature.py"],
    }
    (audit / "lanes.jsonl").write_text(json.dumps(lane) + "\n")
    return root, base


def test_host_rederives_exact_git_tree_and_lane(live_repo):
    root, base = live_repo
    ctx = host.inspect_repo(
        root, goal=GOAL, req=REQ, base=base,
        message_sha256="d" * 64, owner_uid=os.geteuid(),
    )
    assert ctx["tree"] == _git(root, "write-tree")
    assert ctx["lane_id"] == "lane-host-test"
    assert ctx["paths"] == ["src/llm_loop/pkg/feature.py"]


def test_host_tree_requires_no_write_to_owner_git_index_or_objects(live_repo):
    root, base = live_repo
    expected = _git(root, "write-tree")
    git_dir = root / ".git"
    objects = git_dir / "objects"
    original_git_mode = git_dir.stat().st_mode & 0o777
    original_objects_mode = objects.stat().st_mode & 0o777
    try:
        # Simulate an independent UID: reading is allowed, writing index.lock
        # or new tree objects into the developer's .git is not.
        git_dir.chmod(0o555)
        objects.chmod(0o555)
        ctx = host.inspect_repo(
            root, goal=GOAL, req=REQ, base=base,
            message_sha256="d" * 64, owner_uid=os.geteuid(),
        )
        assert ctx["tree"] == expected
        assert not (git_dir / "index.lock").exists()
    finally:
        objects.chmod(original_objects_mode)
        git_dir.chmod(original_git_mode)


def test_host_private_index_ignores_caller_tempdir(live_repo, tmp_path, monkeypatch):
    root, _ = live_repo
    untrusted_temp = tmp_path / "caller-controlled-tmp"
    untrusted_temp.mkdir()
    monkeypatch.setenv("TMPDIR", str(untrusted_temp))
    original_run = host.subprocess.run
    seen = []

    def check_private_git_index(args, **kwargs):
        env = kwargs.get("env") or {}
        if args[-1] == "write-tree" and "GIT_INDEX_FILE" in env:
            private_dir = Path(env["GIT_INDEX_FILE"]).parent
            assert private_dir.parent == Path("/tmp")
            assert private_dir.stat().st_mode & 0o777 == 0o700
            seen.append(private_dir)
        return original_run(args, **kwargs)

    monkeypatch.setattr(host.subprocess, "run", check_private_git_index)
    tree, _ = host._staged_tree_readonly(root, owner_uid=os.geteuid())
    assert tree == _git(root, "write-tree")
    assert len(seen) == 1
    assert not seen[0].exists()
    assert list(untrusted_temp.iterdir()) == []


def test_host_tree_in_linked_git_worktree(live_repo, tmp_path):
    root, base = live_repo
    linked = tmp_path / "linked"
    _git(root, "worktree", "add", "-q", "-b", "feat/host-linked", str(linked), base)
    source = linked / "src" / "llm_loop" / "pkg" / "feature.py"
    source.write_text("x = 3\n")
    _git(linked, "add", "src/llm_loop/pkg/feature.py")
    tree, paths = host._staged_tree_readonly(linked, owner_uid=os.geteuid())
    assert tree == _git(linked, "write-tree")
    assert paths == ["src/llm_loop/pkg/feature.py"]


def test_host_snapshot_paths_include_both_rename_sides_and_unicode(live_repo):
    root, _ = live_repo
    (root / "docs").mkdir(exist_ok=True)
    _git(root, "mv", "src/llm_loop/pkg/feature.py", "docs/重命名.py")
    tree, paths = host._staged_tree_readonly(root, owner_uid=os.geteuid())
    assert tree == _git(root, "write-tree")
    assert set(paths) == {"src/llm_loop/pkg/feature.py", "docs/重命名.py"}


def test_host_detects_index_inplace_change_even_if_mtime_restored(
    live_repo, monkeypatch
):
    root, _ = live_repo
    index = root / ".git" / "index"
    original_run = host.subprocess.run
    triggered = False

    def change_index_during_tree(args, **kwargs):
        nonlocal triggered
        if args[-1] == "write-tree" and not triggered:
            triggered = True
            previous = index.stat()
            changed = bytearray(index.read_bytes())
            changed[-1] ^= 1
            index.write_bytes(changed)
            os.utime(index, ns=(previous.st_atime_ns, previous.st_mtime_ns))
        return original_run(args, **kwargs)

    monkeypatch.setattr(host.subprocess, "run", change_index_during_tree)
    with pytest.raises(host.HostHoldError, match="host_git_index_changed"):
        host._staged_tree_readonly(root, owner_uid=os.geteuid())
    assert triggered


def test_host_denies_protected_change_already_committed_since_base(live_repo):
    root, base = live_repo
    protected = root / "scripts" / "ci_gate.sh"
    protected.parent.mkdir(exist_ok=True)
    protected.write_text("echo unreviewed\n")
    _git(root, "add", "scripts/ci_gate.sh")
    _git(root, "commit", "-qm", "unreviewed protected change")
    feature = root / "src" / "llm_loop" / "pkg" / "feature.py"
    feature.write_text("x = 4\n")
    _git(root, "add", "src/llm_loop/pkg/feature.py")
    with pytest.raises(host.HostHoldError, match="protected_change_requires_full_r9"):
        host.inspect_repo(
            root, goal=GOAL, req=REQ, base=base,
            message_sha256="d" * 64, owner_uid=os.geteuid(),
        )


def test_host_denies_head_change_during_private_index_snapshot(
    live_repo, monkeypatch
):
    root, base = live_repo
    original = host._staged_tree_readonly
    new_head = _git(root, "commit-tree", _git(root, "write-tree"),
                    "-p", base, "-m", "alternate head")

    def change_head_after_snapshot(*args, **kwargs):
        result = original(*args, **kwargs)
        _git(root, "update-ref", "HEAD", new_head)
        return result

    monkeypatch.setattr(host, "_staged_tree_readonly", change_head_after_snapshot)
    with pytest.raises(host.HostHoldError, match="host_git_refs_changed"):
        host.inspect_repo(
            root, goal=GOAL, req=REQ, base=base,
            message_sha256="d" * 64, owner_uid=os.geteuid(),
        )


def test_host_rejects_symlinked_object_store(live_repo):
    root, _ = live_repo
    objects = root / ".git" / "objects"
    saved = objects.with_name("objects.saved")
    objects.rename(saved)
    try:
        objects.symlink_to(saved.name, target_is_directory=True)
        with pytest.raises(host.HostHoldError, match="host_git_objects_untrusted"):
            host._staged_tree_readonly(root, owner_uid=os.geteuid())
    finally:
        objects.unlink(missing_ok=True)
        saved.rename(objects)


def test_host_rejects_git_alternate_object_injection(live_repo):
    root, _ = live_repo
    alternates = root / ".git" / "objects" / "info" / "alternates"
    alternates.parent.mkdir(exist_ok=True)
    alternates.write_text("/private/tmp/attacker-objects\n")
    with pytest.raises(host.HostHoldError, match="host_git_objects_untrusted"):
        host._staged_tree_readonly(root, owner_uid=os.geteuid())


def test_host_rejects_corrupted_base_tree_under_unchanged_oid(live_repo):
    root, base = live_repo
    candidate = _git(root, "write-tree")
    base_tree = _git(root, "rev-parse", f"{base}^{{tree}}")
    obj = root / ".git" / "objects" / base_tree[:2] / base_tree[2:]
    replacement = root / ".git" / "objects" / candidate[:2] / candidate[2:]
    original = obj.read_bytes()
    mode = obj.stat().st_mode & 0o777
    try:
        obj.chmod(0o644)
        obj.write_bytes(replacement.read_bytes())
        with pytest.raises(host.HostHoldError, match="host_git_object_integrity_failed"):
            host._verified_protected_tree_unchanged(
                base=base, candidate=candidate,
                git_cmd=["/usr/bin/git", "-C", str(root)],
                env={"PATH": "/usr/bin:/bin", "HOME": "/var/empty"},
            )
    finally:
        obj.write_bytes(original)
        obj.chmod(mode)


@pytest.mark.parametrize("corrupt_kind", ["blob", "nested_tree"])
def test_host_rejects_corrupted_protected_object_closure(live_repo, corrupt_kind):
    root, _ = live_repo
    protected = root / "scripts" / "subdir" / "keep.sh"
    protected.parent.mkdir(parents=True)
    protected.write_text("echo protected\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "protected baseline")
    base = _git(root, "rev-parse", "HEAD")
    candidate = _git(root, "write-tree")
    if corrupt_kind == "blob":
        original_oid = _git(root, "rev-parse", "HEAD:scripts/subdir/keep.sh")
        replacement_oid = _git(root, "rev-parse", "HEAD:src/llm_loop/pkg/feature.py")
    else:
        original_oid = _git(root, "rev-parse", "HEAD:scripts/subdir")
        replacement_oid = _git(root, "rev-parse", "HEAD:src/llm_loop/pkg")
    objects = root / ".git" / "objects"
    original_path = objects / original_oid[:2] / original_oid[2:]
    replacement_path = objects / replacement_oid[:2] / replacement_oid[2:]
    saved = original_path.read_bytes()
    mode = original_path.stat().st_mode & 0o777
    try:
        original_path.chmod(0o644)
        original_path.write_bytes(replacement_path.read_bytes())
        with pytest.raises(host.HostHoldError, match="host_git_object_integrity_failed"):
            host._verified_protected_tree_unchanged(
                base=base, candidate=candidate,
                git_cmd=["/usr/bin/git", "-C", str(root)],
                env={"PATH": "/usr/bin:/bin", "HOME": "/var/empty"},
            )
    finally:
        original_path.write_bytes(saved)
        original_path.chmod(mode)


def test_host_rejects_symlinked_git_metadata_and_info_directory(live_repo):
    root, _ = live_repo
    git_dir = root / ".git"
    saved_git = root / ".git.saved"
    git_dir.rename(saved_git)
    try:
        git_dir.symlink_to(saved_git.name, target_is_directory=True)
        with pytest.raises(host.HostHoldError, match="host_git_metadata_untrusted"):
            host._staged_tree_readonly(root, owner_uid=os.geteuid())
    finally:
        git_dir.unlink(missing_ok=True)
        saved_git.rename(git_dir)

    info = git_dir / "objects" / "info"
    info.mkdir(exist_ok=True)
    saved_info = info.with_name("info.saved")
    info.rename(saved_info)
    try:
        info.symlink_to(saved_info.name, target_is_directory=True)
        with pytest.raises(host.HostHoldError, match="host_git_objects_untrusted"):
            host._staged_tree_readonly(root, owner_uid=os.geteuid())
    finally:
        info.unlink(missing_ok=True)
        saved_info.rename(info)


def test_host_rejects_group_writable_or_symlinked_git_index(live_repo):
    root, base = live_repo
    index = root / ".git" / "index"
    original_mode = index.stat().st_mode & 0o777
    try:
        index.chmod(0o664)
        with pytest.raises(host.HostHoldError, match="host_git_index_untrusted"):
            host.inspect_repo(
                root, goal=GOAL, req=REQ, base=base,
                message_sha256="d" * 64, owner_uid=os.geteuid(),
            )
    finally:
        index.chmod(original_mode)
    saved = index.with_name("index.saved")
    index.rename(saved)
    try:
        index.symlink_to(saved.name)
        with pytest.raises(OSError):
            host._staged_tree_readonly(root, owner_uid=os.geteuid())
    finally:
        index.unlink(missing_ok=True)
        saved.rename(index)


@pytest.mark.parametrize("change", ["untracked", "unstaged", "protected", "case_protected", "base", "origin", "lane"])
def test_host_rejects_untrusted_git_or_lane_state(live_repo, change):
    root, base = live_repo
    if change == "untracked":
        (root / "extra.txt").write_text("unexpected")
    elif change == "unstaged":
        (root / "src/llm_loop/pkg/feature.py").write_text("x = 3\n")
    elif change == "protected":
        script = root / "scripts" / "ci_gate.sh"
        script.parent.mkdir()
        script.write_text("echo bypass\n")
        _git(root, "add", "scripts/ci_gate.sh")
    elif change == "case_protected":
        script = root / "ScRiPtS" / "ci_gate.sh"
        script.parent.mkdir()
        script.write_text("echo case bypass\n")
        _git(root, "add", "ScRiPtS/ci_gate.sh")
    elif change == "base":
        _git(root, "commit", "--allow-empty", "-qm", "local main advanced")
        _git(root, "update-ref", "refs/heads/main", "HEAD")
    elif change == "origin":
        _git(root, "remote", "set-url", "origin", "https://example.com/evil.git")
    elif change == "lane":
        lane = root / "data" / "audit" / "lanes.jsonl"
        lane.write_text(lane.read_text().replace("feat/host-test", "main"))
    with pytest.raises(host.HostHoldError):
        host.inspect_repo(
            root, goal=GOAL, req=REQ, base=base,
            message_sha256="d" * 64, owner_uid=os.geteuid(),
        )


def test_uninstalled_runtime_denied_without_host_uid():
    if os.geteuid() != host.HOST_UID:
        with pytest.raises(host.HostHoldError, match="independent_host_runtime_required"):
            host._require_installed()


@pytest.mark.parametrize("tracking", ["advanced", "missing"])
def test_host_dev_commit_uses_local_main_not_remote_tracking(live_repo, tracking):
    root, base = live_repo
    if tracking == "advanced":
        tree = _git(root, "rev-parse", f"{base}^{{tree}}")
        remote = _git(root, "commit-tree", tree, "-p", base, "-m", "unrelated remote advance")
        _git(root, "update-ref", "refs/remotes/origin/main", remote)
    else:
        _git(root, "update-ref", "-d", "refs/remotes/origin/main")
    ctx = host.inspect_repo(root, goal=GOAL, req=REQ, base=base,
                            message_sha256="d" * 64, owner_uid=os.geteuid())
    assert ctx["base"] == base and ctx["paths"] == ["src/llm_loop/pkg/feature.py"]
    assert _git(root, "rev-parse", "refs/heads/main") == base


def test_host_uses_latest_lane_version_and_ignores_terminal_historical_claim(live_repo):
    root, base = live_repo
    path = root / "data/audit/lanes.jsonl"
    row = json.loads(path.read_text())
    other = {**row, "lane_id": "lane-other", "branch": "fix/other", "goal_id": "GOAL-other-test"}
    rows = [row, {**row, "version": 2, "status": "active"}, other,
            {**other, "version": 2, "status": "closed"}]
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    ctx = host.inspect_repo(root, goal=GOAL, req=REQ, base=base,
                            message_sha256="d" * 64, owner_uid=os.geteuid())
    assert ctx["lane_version"] == 2


@pytest.mark.parametrize("status", ["open", "active", "verifying", "merging"])
def test_host_refuses_all_current_overlapping_live_claims(live_repo, status):
    root, base = live_repo
    path = root / "data/audit/lanes.jsonl"
    row = json.loads(path.read_text())
    with path.open("a") as f:
        f.write(json.dumps({**row, "lane_id": "lane-other", "branch": "fix/other",
                            "goal_id": "GOAL-other-test", "status": status}) + "\n")
    with pytest.raises(host.HostHoldError, match="cross_lane_path_conflict"):
        host.inspect_repo(root, goal=GOAL, req=REQ, base=base,
                          message_sha256="d" * 64, owner_uid=os.geteuid())


@pytest.mark.parametrize("change", ["terminal", "duplicate", "backwards", "bad_status", "bad_paths", "reopen"])
def test_host_refuses_invalid_or_terminal_current_lane_history(live_repo, change):
    root, base = live_repo
    path = root / "data/audit/lanes.jsonl"
    row = json.loads(path.read_text())
    rows = [row]
    if change == "terminal":
        rows.append({**row, "version": 2, "status": "merged"})
    elif change == "duplicate":
        rows.append(row)
    elif change == "backwards":
        rows.extend([{**row, "version": 3}, {**row, "version": 2}])
    elif change == "bad_status":
        rows.append({**row, "version": 2, "status": "unknown"})
    elif change == "bad_paths":
        rows.append({**row, "version": 2, "paths": "src/llm_loop/pkg/feature.py"})
    else:
        rows.extend([{**row, "version": 2, "status": "closed"}, {**row, "version": 3}])
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    with pytest.raises(host.HostHoldError):
        host.inspect_repo(root, goal=GOAL, req=REQ, base=base,
                          message_sha256="d" * 64, owner_uid=os.geteuid())


RECOVERY_SHA = "e" * 64


def _recovery_context() -> dict:
    return {**_context(), "r9_evidence_sha256": RECOVERY_SHA}


def _recovery_approval(ctx: dict, now: float) -> dict:
    return {
        **_approval(ctx, now),
        "schema": "lfl.r9_resume.approval.v1",
        "evidence": {"sha256": RECOVERY_SHA, "owner_verified": True,
                     "release_qualified": False},
    }


def _recovery_receipt(ctx: dict) -> dict:
    return {"schema": "lfl.r9_resume.v1", "evidence_sha256": ctx["r9_evidence_sha256"],
            "release_qualified": False}


def test_r9_resume_requires_explicit_owner_attestation_and_is_one_use(keys, store):
    now = time.time()
    ctx = _recovery_context()
    private, _ = keys
    ledger, receipts = store
    for approval in (_approval(ctx, now), {**_recovery_approval(ctx, now), "evidence": {}}):
        with pytest.raises(host.HostHoldError):
            host.issue_grant(approval=approval, context=ctx, private_pem=private,
                             ledger=ledger, receipts=receipts, now=now, ledger_owner=os.geteuid())
    host.issue_grant(approval=_recovery_approval(ctx, now), context=ctx, private_pem=private,
                     ledger=ledger, receipts=receipts, now=now, ledger_owner=os.geteuid())
    envelope = json.loads((receipts / f"{GRANT}.json").read_text())
    assert envelope["payload"]["domain"] == "lfl.r9_resume.grant.v1"
    for receipt in (_receipt(ctx, now), {**_recovery_receipt(ctx), "evidence_sha256": "f" * 64},
                    {**_recovery_receipt(ctx), "release_qualified": True}):
        with pytest.raises(host.HostHoldError):
            _consume(keys, store, ctx, receipt, envelope, now)
    result = _consume(keys, store, ctx, _recovery_receipt(ctx), envelope, now)
    assert result["decision"] == "CONSUMED"
    assert result["release_qualified"] is False
    assert result["evidence_sha256"] == RECOVERY_SHA
    with pytest.raises(host.HostHoldError, match="dev_grant_replayed"):
        _consume(keys, store, ctx, _recovery_receipt(ctx), envelope, now)


def test_r9_resume_rederives_protected_candidate_and_verifying_lane(live_repo):
    root, base = live_repo
    protected = root / "scripts" / "ci_gate.sh"
    protected.parent.mkdir()
    protected.write_text("echo reviewed\n")
    _git(root, "add", "scripts/ci_gate.sh")
    ledger = root / "data/audit/lanes.jsonl"
    lane = json.loads(ledger.read_text())
    lane.update(status="verifying", head_sha=base, paths=[*lane["paths"], "scripts/ci_gate.sh"])
    ledger.write_text(json.dumps(lane) + "\n")
    kwargs = dict(goal=GOAL, req=REQ, base=base, message_sha256="d" * 64,
                  owner_uid=os.geteuid())
    with pytest.raises(host.HostHoldError, match="protected_change_requires_full_r9"):
        host.inspect_repo(root, **kwargs)
    ctx = host.inspect_repo(root, **kwargs, recovery_evidence_sha256=RECOVERY_SHA)
    assert ctx["tree"] == _git(root, "write-tree")
    assert ctx["r9_evidence_sha256"] == RECOVERY_SHA
    assert ctx["paths"] == sorted(lane["paths"])
    lane["paths"].append("unrelated.py")
    ledger.write_text(json.dumps(lane) + "\n")
    with pytest.raises(host.HostHoldError, match="lane_scope_or_base_changed"):
        host.inspect_repo(root, **kwargs, recovery_evidence_sha256=RECOVERY_SHA)


def test_r9_resume_rejects_corrupt_changed_blob(live_repo):
    root, base = live_repo
    candidate = _git(root, "write-tree")
    changed_oid = _git(root, "rev-parse", f"{candidate}:src/llm_loop/pkg/feature.py")
    old_oid = _git(root, "rev-parse", f"{base}:src/llm_loop/pkg/feature.py")
    objects = root / ".git" / "objects"
    path = objects / changed_oid[:2] / changed_oid[2:]
    original = path.read_bytes()
    mode = path.stat().st_mode & 0o777
    try:
        path.chmod(0o644)
        path.write_bytes((objects / old_oid[:2] / old_oid[2:]).read_bytes())
        with pytest.raises(host.HostHoldError, match="host_git_object_integrity_failed"):
            host._verified_protected_tree_unchanged(
                base=base, candidate=candidate,
                git_cmd=["/usr/bin/git", "-C", str(root)],
                env={"PATH": "/usr/bin:/bin", "HOME": "/var/empty"},
                recovery_paths=["src/llm_loop/pkg/feature.py"],
            )
    finally:
        path.write_bytes(original)
        path.chmod(mode)


# --- R5.1（2026-12-04 设计 v1.2 §3.5）：受保护路径 symlink 信任根 --------------
def _r51_repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", "-b", "main", str(root)], check=True)
    subprocess.run(["git", "-C", str(root), "config", "user.email", "t@t"], check=True)
    subprocess.run(["git", "-C", str(root), "config", "user.name", "t"], check=True)
    (root / "scripts").mkdir()
    (root / "scripts" / "ci_gate.sh").write_text("echo gate")
    (root / "a.txt").write_text("x")
    return root


def _r51_commit(root: Path, message: str) -> str:
    subprocess.run(["git", "-C", str(root), "add", "."], check=True)
    subprocess.run(["git", "-C", str(root), "commit", "-qm", message], check=True)
    return subprocess.check_output(
        ["git", "-C", str(root), "rev-parse", "HEAD"], text=True
    ).strip()


def _r51_tree(root: Path, commit: str) -> str:
    return subprocess.check_output(
        ["git", "-C", str(root), "rev-parse", commit + "^{tree}"], text=True
    ).strip()


def _r51_check(root: Path, *, base: str, candidate: str, recovery_paths):
    host._verified_protected_tree_unchanged(
        base=base, candidate=candidate,
        git_cmd=["/usr/bin/git", "-C", str(root)],
        env={"PATH": "/usr/bin:/bin", "HOME": "/var/empty"},
        recovery_paths=recovery_paths,
    )


def test_r51_protected_path_new_symlink_is_denied(tmp_path):
    """候选在受保护路径引入 120000 条目 → 独立错误码拒绝（应拦输入）。"""
    root = _r51_repo(tmp_path)
    base = _r51_commit(root, "base")
    gate = root / "scripts" / "ci_gate.sh"
    gate.unlink()
    gate.symlink_to("/bin/sh")
    candidate = _r51_tree(root, _r51_commit(root, "candidate-symlink"))
    with pytest.raises(host.HostHoldError, match="host_git_protected_symlink_denied"):
        _r51_check(root, base=base, candidate=candidate,
                   recovery_paths=["scripts/ci_gate.sh"])


def test_r51_regular_change_and_baseline_symlink_are_not_rejected(tmp_path):
    """双向：常规 100644 变更放行；基线既有 symlink（未变）不被误拒。"""
    root = _r51_repo(tmp_path)
    base = _r51_commit(root, "base")
    gate = root / "scripts" / "ci_gate.sh"
    gate.write_text("echo gate2")
    regular = _r51_tree(root, _r51_commit(root, "candidate-regular"))
    _r51_check(root, base=base, candidate=regular, recovery_paths=["scripts/ci_gate.sh"])

    gate.unlink()
    gate.symlink_to("/bin/sh")
    baseline = _r51_commit(root, "baseline-symlink")
    baseline_tree = _r51_tree(root, baseline)
    _r51_check(root, base=baseline, candidate=baseline_tree, recovery_paths=[])
    _r51_check(root, base=baseline, candidate=baseline_tree, recovery_paths=None)


def test_r51_mixed_subtree_change_keeps_unchanged_baseline_symlink(tmp_path):
    """V12-C58 P1 回归：子树内改另一文件 + 保留基线既有 symlink → 不误拒。

    修复前：verify_subtree 的 allow_symlink 只在整棵子树 OID 相同时豁免，
    子树内其他文件（helper.sh）变更会连带把基线既有 symlink（ci_gate.sh 未变）
    误拒为 host_git_protected_symlink_denied——与 R5.1 注释承诺的语义矛盾。
    修复后：豁免细化到逐条目 blob OID 对照，历史 symlink 不被误拒。
    """
    root = _r51_repo(tmp_path)
    base = _r51_commit(root, "base")
    gate = root / "scripts" / "ci_gate.sh"
    gate.unlink()
    gate.symlink_to("/bin/sh")
    baseline = _r51_commit(root, "baseline-symlink")
    helper = root / "scripts" / "helper.sh"
    helper.write_text("#!/bin/sh\ntrue\n")
    mixed = _r51_tree(root, _r51_commit(root, "candidate-mixed"))
    _r51_check(root, base=baseline, candidate=mixed,
               recovery_paths=["scripts/helper.sh"])


def test_r51_changed_baseline_symlink_is_still_denied(tmp_path):
    """V12-C58 P1 回归：基线既有 symlink 被变更（指向另一目标）→ 仍拒绝。"""
    root = _r51_repo(tmp_path)
    base = _r51_commit(root, "base")
    gate = root / "scripts" / "ci_gate.sh"
    gate.unlink()
    gate.symlink_to("/bin/sh")
    baseline = _r51_commit(root, "baseline-symlink")
    gate.unlink()
    gate.symlink_to("/bin/ls")
    changed_link = _r51_tree(root, _r51_commit(root, "candidate-changed-link"))
    with pytest.raises(host.HostHoldError, match="host_git_protected_symlink_denied"):
        _r51_check(root, base=baseline, candidate=changed_link,
                   recovery_paths=["scripts/ci_gate.sh"])
