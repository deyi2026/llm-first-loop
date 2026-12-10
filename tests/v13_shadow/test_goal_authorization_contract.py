"""Candidate contract tests for the V13 shadow goal-authorization schema.

Scope guard: these tests exercise pure, in-memory candidate code only. They
issue no real credential, touch no installed host, and prove nothing about
currently enforced production gates (V13 is not enabled).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from llm_loop.tools.v13_shadow_authorization import (
    LEASE_MAX_S,
    ApprovalCredential,
    AuthorizationRejectedError,
    DeliveryPreset,
    GoalAuthorization,
    MemoryNonceGuard,
    TaskLease,
    authority_identity_digest,
    check_write_path,
    derive_task_lease,
    expand_scope_same_domain,
    preset_actions,
    renew_lease,
    revoke_root,
)

NOW = 1_800_000_000.0
HOST_APPROVAL_ID = "ab" * 32
HOST_DIGEST = "cd" * 32
ROOT_TTL = 7 * 24 * 3600
FULL_PROTECTED = ["host-authority", "secrets", "production-data"]


def make_root(tmp_path: Path, **overrides) -> GoalAuthorization:
    workspace = tmp_path / "worktrees" / "laneA"
    workspace.mkdir(parents=True, exist_ok=True)
    payload: dict = {
        "schema": "lfl.goal-authorization/v1",
        "goal_id": "GOAL-20261206-5f9fcaa8",
        "repo_id": "llm-first-loop@local",
        "owner_id": "owner-real",
        "preset": DeliveryPreset.LOCAL_DEV.value,
        "allowed_workspace_roots": [str(workspace)],
        "allowed_path_domains": ["src/**", "tests/**"],
        "protected_categories": ["host-authority", "secrets", "production-data"],
        "actions": sorted(preset_actions(DeliveryPreset.LOCAL_DEV)),
        "remote_targets": [],
        "deploy_targets": [],
        "issued_at": NOW,
        "not_after": NOW + ROOT_TTL,
        "limits": {"max_concurrency": 8, "allow_force_push": False},
        "policy_digest": HOST_DIGEST,
        "approval_id": HOST_APPROVAL_ID,
        "revocation_epoch": 0,
    }
    payload.update(overrides)
    return GoalAuthorization.from_dict(payload)


def make_lease(root: GoalAuthorization, tmp_path: Path, **overrides):
    kwargs: dict = {
        "task_id": "TASK-5f9fcaa8-001",
        "session_id": "sess-1",
        "worktree": str(tmp_path / "worktrees" / "laneA"),
        "lane_id": "lane-7c2cfa52",
        "generation": 1,
        "duration_s": 4 * 3600,
        "now": NOW,
    }
    kwargs.update(overrides)
    return derive_task_lease(root, **kwargs)


# --- REQ-A01: three presets -------------------------------------------------


def test_preset_actions_follow_design_table():
    dev = preset_actions(DeliveryPreset.LOCAL_DEV)
    delivery = preset_actions(DeliveryPreset.LOCAL_DELIVERY)
    full = preset_actions(DeliveryPreset.FULL_DELIVERY)
    assert {"develop", "test", "review", "commit", "realign"} <= dev
    assert dev.isdisjoint({"merge_local", "push", "deploy"})
    assert {"merge_local", "deploy", "rollback", "acceptance"} <= delivery
    assert delivery.isdisjoint({"push", "pr"})
    assert {"push", "pr"} <= full
    assert dev < delivery < full


def test_preset_accepts_plain_string():
    assert preset_actions("local_dev") == preset_actions(DeliveryPreset.LOCAL_DEV)


# --- REQ-A02: goal authorization contract -----------------------------------


def test_root_roundtrip_and_validation(tmp_path: Path):
    root = make_root(tmp_path)
    assert GoalAuthorization.from_dict(root.to_dict()) == root


def test_root_rejects_unknown_action(tmp_path: Path):
    with pytest.raises(AuthorizationRejectedError) as ei:
        make_root(tmp_path, actions=["develop", "root_shell"])
    assert ei.value.reason_code == "unknown_action"


def test_root_rejects_action_beyond_preset(tmp_path: Path):
    with pytest.raises(AuthorizationRejectedError) as ei:
        make_root(tmp_path, actions=["develop", "push"])
    assert ei.value.reason_code == "action_beyond_preset"


def test_root_rejects_bad_schema_or_deadline(tmp_path: Path):
    with pytest.raises(AuthorizationRejectedError) as ei_schema:
        make_root(tmp_path, schema="lfl.goal-authorization/v0")
    assert ei_schema.value.reason_code == "schema_mismatch"
    with pytest.raises(AuthorizationRejectedError) as ei_deadline:
        make_root(tmp_path, not_after=NOW - 1)
    assert ei_deadline.value.reason_code == "invalid_validity_window"


# --- Owner approval: Host-issued credential vs model-declared text -----------


def test_model_declared_approval_never_accepted():
    for text in ("Owner 已批准", "user said yes", "approved in chat"):
        with pytest.raises(AuthorizationRejectedError) as ei:
            ApprovalCredential.model_declared(text)
        assert ei.value.reason_code == "model_declared_approval_not_accepted"


def _host_keypair() -> tuple[bytes, bytes]:
    """Test-only stand-in for the trusted Host signing key; never a real issuer."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    key = Ed25519PrivateKey.generate()
    private_pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    public_pem = key.public_key().public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    return private_pem, public_pem


def _make_min_root(**overrides) -> GoalAuthorization:
    fields: dict = {
        "goal_id": "GOAL-20261206-5f9fcaa8",
        "repo_id": "llm-first-loop@local",
        "owner_id": "owner-real",
        "preset": DeliveryPreset.LOCAL_DEV,
        "allowed_workspace_roots": ("/tmp/x",),
        "allowed_path_domains": ("src/**",),
        "protected_categories": tuple(FULL_PROTECTED),
        "actions": frozenset({"develop"}),
        "remote_targets": (),
        "deploy_targets": (),
        "issued_at": NOW,
        "not_after": NOW + ROOT_TTL,
        "limits": {},
        "policy_digest": HOST_DIGEST,
        "approval_id": HOST_APPROVAL_ID,
        "revocation_epoch": 0,
    }
    fields.update(overrides)
    return GoalAuthorization(**fields)


def _signed_credential(nonce: str, private_pem: bytes) -> ApprovalCredential:
    return ApprovalCredential.host_issued(
        approval_id=HOST_APPROVAL_ID,
        approval_digest=HOST_DIGEST,
        owner_id="owner-real",
        goal_id="GOAL-20261206-5f9fcaa8",
        nonce=nonce,
    ).signed_by(private_pem)


def test_host_issued_credential_verifies_and_replay_rejected():
    private_pem, public_pem = _host_keypair()
    cred = _signed_credential("nonce-1", private_pem)
    root = _make_min_root()
    guard = MemoryNonceGuard()
    assert cred.verify_against(root, public_key_pem=public_pem, replay_guard=guard)
    with pytest.raises(AuthorizationRejectedError) as ei:
        cred.verify_against(root, public_key_pem=public_pem, replay_guard=guard)
    assert ei.value.reason_code == "replay_detected"


def test_unsigned_or_unanchored_credential_never_verifies():
    private_pem, public_pem = _host_keypair()
    _other_private, other_public = _host_keypair()
    bare = ApprovalCredential.host_issued(
        approval_id=HOST_APPROVAL_ID,
        approval_digest=HOST_DIGEST,
        owner_id="owner-real",
        goal_id="GOAL-20261206-5f9fcaa8",
        nonce="nonce-1",
    )
    root = _make_min_root()
    with pytest.raises(AuthorizationRejectedError) as ei_unsigned:
        bare.verify_against(
            root, public_key_pem=public_pem, replay_guard=MemoryNonceGuard()
        )
    assert ei_unsigned.value.reason_code == "approval_credential_unsigned"
    signed = _signed_credential("nonce-2", private_pem)
    with pytest.raises(AuthorizationRejectedError) as ei_anchor:
        signed.verify_against(root, public_key_pem=None, replay_guard=MemoryNonceGuard())
    assert ei_anchor.value.reason_code == "trust_anchor_required"
    with pytest.raises(AuthorizationRejectedError) as ei_key:
        signed.verify_against(root, public_key_pem=other_public, replay_guard=MemoryNonceGuard())
    assert ei_key.value.reason_code in {"authority_signature_invalid", "authority_key_mismatch"}
    with pytest.raises(AuthorizationRejectedError) as ei_guard:
        signed.verify_against(root, public_key_pem=public_pem, replay_guard=None)
    assert ei_guard.value.reason_code == "replay_guard_required"


def test_host_credential_rejects_digest_or_owner_mismatch():
    private_pem, public_pem = _host_keypair()
    cred = _signed_credential("nonce-2", private_pem)
    root = _make_min_root(owner_id="owner-other")
    with pytest.raises(AuthorizationRejectedError) as ei:
        cred.verify_against(root, public_key_pem=public_pem, replay_guard=MemoryNonceGuard())
    assert ei.value.reason_code == "approval_digest_mismatch"


# --- REQ-A03/A04: derive / renew / revoke ------------------------------------


def test_derive_lease_is_subset_and_capped(tmp_path: Path):
    root = make_root(tmp_path)
    lease = make_lease(root, tmp_path, requested_actions=frozenset({"develop", "test", "push"}))
    assert lease.actions == {"develop", "test"}
    assert lease.not_after <= root.not_after
    assert lease.goal_id == root.goal_id
    assert lease.root_revocation_epoch == 0


def test_derive_rejects_foreign_worktree(tmp_path: Path):
    root = make_root(tmp_path)
    foreign = tmp_path / "elsewhere"
    foreign.mkdir()
    with pytest.raises(AuthorizationRejectedError) as ei:
        make_lease(root, tmp_path, worktree=str(foreign))
    assert ei.value.reason_code == "worktree_outside_root"


def test_derive_rejects_after_root_expiry_or_revocation(tmp_path: Path):
    root = make_root(tmp_path)
    with pytest.raises(AuthorizationRejectedError) as ei_exp:
        make_lease(root, tmp_path, now=root.not_after)
    assert ei_exp.value.reason_code == "root_authorization_expired"
    revoked = revoke_root(root, now=NOW + 1)
    with pytest.raises(AuthorizationRejectedError) as ei_rev:
        make_lease(revoked, tmp_path)
    assert ei_rev.value.reason_code == "root_revoked"


def test_renew_within_root_allowed_and_identity_kept(tmp_path: Path):
    root = make_root(tmp_path)
    lease = make_lease(root, tmp_path)
    renewed = renew_lease(lease, root, now=NOW + 3 * 3600, duration_s=4 * 3600)
    assert renewed.task_id == lease.task_id
    assert renewed.session_id == lease.session_id
    assert renewed.lane_id == lease.lane_id
    assert renewed.issued_at == NOW + 3 * 3600


def test_renew_capped_at_root_deadline(tmp_path: Path):
    root = make_root(tmp_path)
    lease = make_lease(root, tmp_path)
    renewed = renew_lease(lease, root, now=NOW + ROOT_TTL - 3600, duration_s=30 * 24 * 3600)
    assert renewed.not_after == root.not_after


def test_renew_rejects_identity_change(tmp_path: Path):
    root = make_root(tmp_path)
    lease = make_lease(root, tmp_path)
    with pytest.raises(AuthorizationRejectedError) as ei:
        renew_lease(lease, root, now=NOW + 60, duration_s=3600, task_id="TASK-other")
    assert ei.value.reason_code == "lease_identity_mismatch"


def test_renew_rejects_after_root_expiry_or_revocation(tmp_path: Path):
    root = make_root(tmp_path)
    lease = make_lease(root, tmp_path)
    with pytest.raises(AuthorizationRejectedError) as ei_exp:
        renew_lease(lease, root, now=root.not_after + 1, duration_s=60)
    assert ei_exp.value.reason_code == "root_authorization_expired"
    revoked = revoke_root(root, now=NOW + 1)
    with pytest.raises(AuthorizationRejectedError) as ei_rev:
        renew_lease(lease, revoked, now=NOW + 2, duration_s=60)
    assert ei_rev.value.reason_code == "root_revoked"


# --- unified path matching / scope expansion ---------------------------------


def test_write_path_allows_relative_and_absolute_within_domain(tmp_path: Path):
    root = make_root(tmp_path)
    base = tmp_path / "worktrees" / "laneA"
    assert check_write_path(make_lease(root, tmp_path), path="tests/v13/new_case.py", worktree_base=str(base)) == "tests/v13/new_case.py"
    assert check_write_path(root, path=str(base / "src/pkg/mod.py"), worktree_base=str(base)) == "src/pkg/mod.py"


def test_write_path_rejects_parent_escape_and_symlink_escape(tmp_path: Path):
    root = make_root(tmp_path)
    base = tmp_path / "worktrees" / "laneA"
    outside = tmp_path / "outside.txt"
    outside.write_text("x", encoding="utf-8")
    link = base / "link.txt"
    link.symlink_to(outside)
    with pytest.raises(AuthorizationRejectedError) as ei_parent:
        check_write_path(root, path="../outside.txt", worktree_base=str(base))
    assert ei_parent.value.reason_code == "path_escape"
    with pytest.raises(AuthorizationRejectedError) as ei_link:
        check_write_path(root, path="link.txt", worktree_base=str(base))
    assert ei_link.value.reason_code == "path_escape"


def test_write_path_rejects_protected_categories(tmp_path: Path):
    root = make_root(tmp_path)
    base = tmp_path / "worktrees" / "laneA"
    for rel in (
        "scripts/host_task_lease_issuer.py",
        "src/llm_loop/tools/.env.local",
        "data/audit/ledger.jsonl",
    ):
        with pytest.raises(AuthorizationRejectedError) as ei:
            check_write_path(root, path=rel, worktree_base=str(base))
        assert ei.value.reason_code in {"protected_category", "protected_baseline"}


def test_write_path_rejects_outside_domain(tmp_path: Path):
    root = make_root(tmp_path)
    base = tmp_path / "worktrees" / "laneA"
    with pytest.raises(AuthorizationRejectedError) as ei:
        check_write_path(root, path="docs/design/extra.md", worktree_base=str(base))
    assert ei.value.reason_code == "path_outside_approved_domain"


def test_same_domain_expansion_allowed_without_owner(tmp_path: Path):
    root = make_root(tmp_path)
    lease = make_lease(root, tmp_path)
    expanded = expand_scope_same_domain(
        lease,
        root,
        ["tests/v13_shadow/more_cases.py", "src/llm_loop/tools/v13_extra_helper.py"],
        now=NOW + 60,
        worktree_base=str(tmp_path / "worktrees" / "laneA"),
    )
    assert expanded == ("src/llm_loop/tools/v13_extra_helper.py", "tests/v13_shadow/more_cases.py")


def test_cross_domain_expansion_requires_owner(tmp_path: Path):
    root = make_root(tmp_path)
    lease = make_lease(root, tmp_path)
    with pytest.raises(AuthorizationRejectedError) as ei:
        expand_scope_same_domain(
            lease, root, ["docs/design/new.md"], now=NOW + 60, worktree_base=str(tmp_path / "worktrees" / "laneA")
        )
    # Layered semantics: outside the LEASE domain but inside the ROOT domain
    # means a same-root scope increase (owner approval); outside the ROOT
    # domain entirely is beyond the authorization itself.
    assert ei.value.reason_code == "path_outside_root_domain"


# --- probe RED cases: candidate-contract defects found by external read-only
# --- probes (all fixed to fail closed; see TaskHandoffMachine file for the
# --- state-machine side). Each case below must stay green after the fix. -----


def test_renew_rejects_swapped_root_identity(tmp_path: Path):
    # Probe 2: renew with a different goal/repo/owner root must not re-issue.
    root = make_root(tmp_path)
    lease = make_lease(root, tmp_path)
    foreign = make_root(tmp_path, goal_id="GOAL-other-session", owner_id="owner-other")
    with pytest.raises(AuthorizationRejectedError) as ei:
        renew_lease(lease, foreign, now=NOW + 60, duration_s=3600)
    assert ei.value.reason_code == "different_root_authorization"


def test_derive_lease_capped_at_eight_hours(tmp_path: Path):
    # Probe 3: duration 24h must clamp to the 8h design cap (F01).
    root = make_root(tmp_path)
    lease = make_lease(root, tmp_path, duration_s=24 * 3600)
    assert lease.not_after == NOW + LEASE_MAX_S


def test_write_path_binds_lease_worktree(tmp_path: Path):
    # Probe 4: a second worktree must not be writable under this lease.
    root = make_root(tmp_path)
    lease = make_lease(root, tmp_path)
    other_wt = tmp_path / "worktrees" / "laneB"
    other_wt.mkdir(parents=True)
    with pytest.raises(AuthorizationRejectedError) as ei_lease:
        check_write_path(lease, path="src/test.py", worktree_base=str(other_wt))
    assert ei_lease.value.reason_code == "worktree_mismatch"
    root2 = make_root(tmp_path, allowed_workspace_roots=[str(tmp_path / "worktrees" / "laneA")])
    with pytest.raises(AuthorizationRejectedError) as ei_root:
        check_write_path(root2, path="src/test.py", worktree_base=str(other_wt))
    assert ei_root.value.reason_code == "worktree_outside_root"


def test_derive_rejects_clock_before_root_issued(tmp_path: Path):
    # Probe 7: derive before root.issued_at must be rejected.
    root = make_root(tmp_path, issued_at=NOW + 3600, not_after=NOW + ROOT_TTL)
    with pytest.raises(AuthorizationRejectedError) as ei:
        make_lease(root, tmp_path, now=NOW)
    assert ei.value.reason_code == "root_not_yet_valid"


def test_from_dict_rejects_non_finite_clock_fields(tmp_path: Path):
    # Probe 8: NaN/Inf validity fields must fail closed.
    with pytest.raises(AuthorizationRejectedError) as ei_nan:
        make_root(tmp_path, not_after=float("nan"))
    assert ei_nan.value.reason_code == "invalid_validity_window"
    with pytest.raises(AuthorizationRejectedError) as ei_inf:
        make_root(tmp_path, issued_at=float("inf"))
    assert ei_inf.value.reason_code == "invalid_validity_window"


def test_protected_categories_cannot_be_dropped(tmp_path: Path):
    # Probe 9: empty categories + '**' domain must not expose audit ledgers.
    with pytest.raises(AuthorizationRejectedError) as ei:
        make_root(tmp_path, protected_categories=[])
    assert ei.value.reason_code == "protected_categories_not_negotiable"
    root = make_root(tmp_path, allowed_path_domains=["**"])
    base = tmp_path / "worktrees" / "laneA"
    with pytest.raises(AuthorizationRejectedError) as ei_ledger:
        check_write_path(root, path="data/audit/lanes.jsonl", worktree_base=str(base))
    assert ei_ledger.value.reason_code in {"protected_baseline", "protected_category"}


def test_hardlink_to_protected_target_rejected(tmp_path: Path):
    # Hardlinking a protected ledger file into an allowed domain must fail closed.
    import os

    root = make_root(tmp_path)
    base = tmp_path / "worktrees" / "laneA"
    protected_dir = base / "data" / "audit"
    protected_dir.mkdir(parents=True)
    ledger = protected_dir / "lanes.jsonl"
    ledger.write_text("{}", encoding="utf-8")
    alias = base / "src_alias.jsonl"
    os.link(ledger, alias)
    with pytest.raises(AuthorizationRejectedError) as ei:
        check_write_path(root, path="src_alias.jsonl", worktree_base=str(base))
    assert ei.value.reason_code == "hardlink_ambiguous"


def test_identity_digest_binds_full_normalized_scope(tmp_path: Path):
    # Source defect: digest previously bound only 5 identity fields.
    base_root = make_root(tmp_path)
    anchor = authority_identity_digest(base_root)
    for changed in (
        {"limits": {"max_concurrency": 7, "allow_force_push": False}},
        {"allowed_path_domains": ["src/**", "tests/**", "docs/**"]},
        {"not_after": base_root.not_after - 1},
        {"actions": sorted(preset_actions(DeliveryPreset.LOCAL_DEV) - {"realign"})},
        {"remote_targets": [{"identity": "other", "refs": ["*"]}]},
    ):
        assert authority_identity_digest(make_root(tmp_path, **changed)) != anchor, changed


def test_renew_intersects_actions_with_current_root(tmp_path: Path):
    # Source defect: renew inherited lease actions without re-checking the root.
    root = make_root(tmp_path)
    lease = make_lease(root, tmp_path, requested_actions=frozenset({"develop", "test"}))
    forged = TaskLease(
        lease_id=lease.lease_id,
        goal_id=lease.goal_id,
        task_id=lease.task_id,
        session_id=lease.session_id,
        worktree=lease.worktree,
        lane_id=lease.lane_id,
        generation=lease.generation,
        actions=frozenset({"push"}),
        path_domains=lease.path_domains,
        protected_categories=lease.protected_categories,
        issued_at=lease.issued_at,
        not_after=lease.not_after,
        root_revocation_epoch=lease.root_revocation_epoch,
        root_authority_digest=authority_identity_digest(root),
    )
    with pytest.raises(AuthorizationRejectedError) as ei:
        renew_lease(forged, root, now=NOW + 60, duration_s=3600)
    assert ei.value.reason_code == "lease_action_intersection_empty"


def test_derive_enforces_concurrency_limit(tmp_path: Path):
    root = make_root(tmp_path, limits={"max_concurrency": 1, "allow_force_push": False})
    make_lease(root, tmp_path, task_id="TASK-a", session_id="s-a", lane_id="lane-a")
    with pytest.raises(AuthorizationRejectedError) as ei:
        make_lease(root, tmp_path, task_id="TASK-b", session_id="s-b", lane_id="lane-b", active_leases=1)
    assert ei.value.reason_code == "concurrency_limit_reached"


def test_expand_scope_rejects_expired_lease_and_mismatched_worktree(tmp_path: Path):
    # Source defect: expand ignored root validity, lease validity and worktree.
    root = make_root(tmp_path)
    lease = make_lease(root, tmp_path)
    with pytest.raises(AuthorizationRejectedError) as ei_exp:
        expand_scope_same_domain(
            lease, root, ["tests/extra_case.py"], now=lease.not_after + 1, worktree_base=lease.worktree
        )
    assert ei_exp.value.reason_code == "lease_expired"
    other_wt = tmp_path / "worktrees" / "laneB"
    other_wt.mkdir(parents=True)
    with pytest.raises(AuthorizationRejectedError) as ei_wt:
        expand_scope_same_domain(
            lease, root, ["tests/extra_case.py"], now=NOW + 60, worktree_base=str(other_wt)
        )
    assert ei_wt.value.reason_code == "worktree_mismatch"


def test_expand_scope_layers_lease_vs_root_domains(tmp_path: Path):
    # Source defect: expand never consulted the root at all.
    root = make_root(tmp_path, allowed_path_domains=["src/**", "tests/**", "docs/**"])
    lease = make_lease(root, tmp_path)
    narrow = TaskLease(
        lease_id=lease.lease_id,
        goal_id=lease.goal_id,
        task_id=lease.task_id,
        session_id=lease.session_id,
        worktree=lease.worktree,
        lane_id=lease.lane_id,
        generation=lease.generation,
        actions=lease.actions,
        path_domains=("src/**",),
        protected_categories=lease.protected_categories,
        issued_at=lease.issued_at,
        not_after=lease.not_after,
        root_revocation_epoch=lease.root_revocation_epoch,
        root_authority_digest=authority_identity_digest(root),
    )
    with pytest.raises(AuthorizationRejectedError) as ei_cross:
        expand_scope_same_domain(
            narrow, root, ["tests/x.py"], now=NOW + 60, worktree_base=narrow.worktree
        )
    assert ei_cross.value.reason_code == "cross_domain_scope_increase_requires_owner"
    with pytest.raises(AuthorizationRejectedError) as ei_out:
        expand_scope_same_domain(
            narrow, root, ["docs/design/x.md"], now=NOW + 60, worktree_base=narrow.worktree
        )
    assert ei_out.value.reason_code == "cross_domain_scope_increase_requires_owner"
    with pytest.raises(AuthorizationRejectedError) as ei_root_out:
        expand_scope_same_domain(
            narrow,
            root,
            ["web/x.py"],
            now=NOW + 60,
            worktree_base=narrow.worktree,
        )
    assert ei_root_out.value.reason_code == "path_outside_root_domain"
