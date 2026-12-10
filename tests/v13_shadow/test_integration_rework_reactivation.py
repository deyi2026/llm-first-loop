"""Integration: verifying→REWORK reactivation plan (formal steps only).

Chain under test: the unified deadlock classifier recognises the real
Case-D2 hold (lane verifying + expired lease + REVISE evidence), and
``plan_rework_reactivation`` decides whether the *ordinary formal* path
back to development may proceed — CAS-protected lane_update, a fresh
Owner-approved lane_request lease, narrow re-review. The plan never
mutates the ledger and never grants write authority by itself; the
q_25b3b9100f02 regression pins the no-active-lease dead end closed.
"""

from __future__ import annotations

from datetime import UTC, datetime

from llm_loop.tools.v13_trusted_projection import (
    AUTHORITY_STATE_EXPIRED,
    DEADLOCK_UNCLASSIFIED,
    DEADLOCK_VERIFYING_REWORK_HOLD,
    RECOVERY_KIND_REWORK_FROM_VERIFYING,
    REWORK_REACTIVATION_SCHEMA,
    REWORK_STEP_FORMAL_LANE_UPDATE,
    REWORK_STEP_NARROW_REREVIEW,
    REWORK_STEP_OWNER_REWORK_LEASE,
    classify_deadlock,
    decide_lease_renewal,
    plan_rework_reactivation,
)

NOW = datetime(2026, 12, 7, 1, 0, 0, tzinfo=UTC)
_REVISE_DIGEST = "b" * 64
_OWNER = "sess-owner"


def _plan(**overrides):
    base = dict(
        lane_status="verifying",
        revise_resolved=True,
        revise_evidence_digest=_REVISE_DIGEST,
        worktree_clean=True,
        owner_session_id=_OWNER,
        requested_by_session_id=_OWNER,
    )
    base.update(overrides)
    return plan_rework_reactivation(**base)


def test_case_d2_hold_then_resolved_revise_plans_reactivation():
    signal = classify_deadlock(
        task_status="in_progress",
        lane_status="verifying",
        lease_state="EXPIRED",
        revise_evidence_digest=_REVISE_DIGEST,
        owner_session_id=_OWNER,
    )
    assert signal.kind == DEADLOCK_VERIFYING_REWORK_HOLD
    assert signal.recovery_intent is not None
    assert signal.recovery_intent.recovery_kind == RECOVERY_KIND_REWORK_FROM_VERIFYING
    plan = _plan()
    assert plan.allowed is True
    assert plan.reason_code == "rework_reactivation_planned"
    assert plan.schema == REWORK_REACTIVATION_SCHEMA
    assert plan.required_steps == (
        REWORK_STEP_FORMAL_LANE_UPDATE,
        REWORK_STEP_OWNER_REWORK_LEASE,
        REWORK_STEP_NARROW_REREVIEW,
    )


def test_pending_revise_blocks_reactivation():
    plan = _plan(revise_resolved=False)
    assert plan.allowed is False
    assert plan.reason_code == "rework_revise_pending"
    assert plan.required_steps == ()


def test_dirty_worktree_blocks_reactivation():
    plan = _plan(worktree_clean=False)
    assert plan.allowed is False
    assert plan.reason_code == "rework_worktree_dirty"


def test_cross_session_and_anonymous_requester_rejected():
    plan = _plan(requested_by_session_id="sess-other")
    assert plan.allowed is False
    assert plan.reason_code == "rework_owner_session_mismatch"
    plan = _plan(owner_session_id="")
    assert plan.allowed is False
    assert plan.reason_code == "rework_owner_session_mismatch"


def test_non_verifying_lane_rejected():
    plan = _plan(lane_status="active")
    assert plan.allowed is False
    assert plan.reason_code == "rework_lane_not_verifying"
    plan = _plan(lane_status="merging")
    assert plan.allowed is False
    assert plan.reason_code == "rework_lane_not_verifying"


def test_healthy_state_stays_unclassified_and_needs_no_plan():
    signal = classify_deadlock(
        task_status="in_progress",
        lane_status="active",
        lease_state="ACTIVE",
        revise_evidence_digest=None,
        owner_session_id=_OWNER,
    )
    assert signal.kind == DEADLOCK_UNCLASSIFIED
    assert signal.recovery_intent is None


def test_q_25b3b9100f02_no_active_lease_regression():
    """Regression for q_25b3b9100f02 (authority_no_active_lease dead end).

    With no verified claims at all, every renewal attempt must fail
    closed, and the only formal way back is the Owner-issued rework
    lease listed in the plan — never a self-revival of authority.
    """
    decision = decide_lease_renewal(
        None, None, now=NOW, requested_duration_s=3600
    )
    assert decision.allowed is False
    assert decision.reason_code == "authority_claims_missing"
    plan = _plan()
    assert plan.allowed is True
    assert REWORK_STEP_OWNER_REWORK_LEASE in plan.required_steps
    assert REWORK_STEP_FORMAL_LANE_UPDATE in plan.required_steps


# --- V13 candidate recovery: C20 case → real signing → runtime eligibility --


def test_candidate_recovery_c20_full_chain(tmp_path, monkeypatch):
    """The real Case-D2 shape (lane verifying + expired lease + REVISE
    evidence) flows end to end: unified classification → RecoveryIntent
    request → real issuer recovery signing → runtime discovery of exactly
    the recovery lease → workspace-owner eligibility restored after the
    formal lane reactivation. No step reads or mutates the real ledger."""
    import hashlib
    import os
    from datetime import timedelta

    from Crypto.PublicKey import ECC
    from Crypto.Signature import eddsa

    from llm_loop.tools.task_authority import RootOwnedTaskAuthority
    from llm_loop.tools.v13_trusted_projection import verify_workspace_owner_eligibility
    from scripts import host_task_lease_issuer as recovery_issuer

    real_now = datetime.now(UTC)
    root = tmp_path / "task-authority"
    for rel in ("leases", "states", "bindings", "private"):
        (root / rel).mkdir(parents=True)
    worktree = tmp_path / "wt-v13"
    worktree.mkdir()
    key = ECC.generate(curve="Ed25519")
    pem = key.public_key().export_key(format="PEM").encode()
    monkeypatch.setattr(
        RootOwnedTaskAuthority, "_trust", lambda self: (os.getuid(), pem)
    )
    monkeypatch.setattr(recovery_issuer, "_BASE", root)
    monkeypatch.setattr(recovery_issuer, "_ISSUER_UID", os.getuid())

    session = "owner-session-c20"
    lane_id = "lane-7c2cfa52"
    goal_id = "GOAL-20261206-5f9fcaa8"
    task_id = "TASK-5f9fcaa8-001"
    path = "src/llm_loop/tools/v13_trusted_projection.py"
    prior = {
        "schema": "lfl.task-capability-lease/v1",
        "lease_id": "lease-c20prior0000000000000000000001",
        "goal_id": goal_id,
        "task_id": task_id,
        "owner_session_id": session,
        "agent_id": "lane-owner",
        "lane_id": lane_id,
        "revision": 1,
        "issued_at": (real_now - timedelta(hours=9)).isoformat(),
        "expires_at": (real_now - timedelta(hours=1)).isoformat(),
        "authority_epoch": 1,
        "parent_lease_id": None,
        "resources": [
            {
                "kind": "project",
                "identity": str(worktree),
                "verbs": ["read", "write", "create", "rename", "build", "git_commit"],
            }
        ],
    }
    lease_doc, state_doc, ident = recovery_issuer._v13_sign_lease_pair(prior, key, eddsa)
    (root / "leases" / f"{ident}.json").write_bytes(lease_doc)
    (root / "states" / f"{ident}.json").write_bytes(state_doc)
    binding_dir = root / "bindings" / hashlib.sha256(session.encode()).hexdigest()
    binding_dir.mkdir()
    (binding_dir / f"{ident}.json").write_bytes(
        recovery_issuer.canonical(
            {
                "schema": "lfl.task-session-binding/v1",
                "owner_session_id": session,
                "lease_id": ident,
            }
        )
    )

    # 1. The unified classifier recognises the C20 hold and drafts intent.
    signal = classify_deadlock(
        task_status="in_progress",
        lane_status="verifying",
        lease_state=AUTHORITY_STATE_EXPIRED,
        revise_evidence_digest=_REVISE_DIGEST,
        owner_session_id=session,
    )
    assert signal.kind == DEADLOCK_VERIFYING_REWORK_HOLD
    intent = signal.recovery_intent
    assert intent is not None
    assert intent.recovery_kind == RECOVERY_KIND_REWORK_FROM_VERIFYING

    # 2. The draft carries no lane/goal/task identity by design (a draft
    # proves nothing); the Host fills those in from the protected ledgers
    # before the issuer validates the request.
    request = intent.to_request(requested_paths=(path,), ttl_seconds=3600)
    request["lane_id"] = lane_id
    request["goal_id"] = goal_id
    request["task_id"] = task_id

    # 3. Host-collected facts + the real issuer signing.
    facts = {
        "lane": {
            "lane_id": lane_id,
            "goal_id": goal_id,
            "owner_session_id": session,
            "status": "verifying",
            "version": 4,
            "paths": [path],
            "worktree": str(worktree),
        },
        "task": {"task_id": task_id, "goal_id": goal_id, "status": "in_progress"},
        "prior_lease_state": "expired",
        "revise_evidence_digest": _REVISE_DIGEST,
        "prior_lease_document": lease_doc,
        "prior_state_document": state_doc,
    }
    result = recovery_issuer.issue_v13_recovery(facts, request, key, eddsa, now=real_now)
    assert result["decision"] == "SIGNED", result
    assert result["idempotent"] is False

    # 4. The runtime discovers exactly the recovery lease.
    authority = RootOwnedTaskAuthority(root)
    claims = authority.discover_for_session(session)
    assert claims.lease_id == result["lease_id"]
    assert claims.revision == 2

    # 5. After the formal lane reactivation (the ordinary CAS-protected
    # lane_update path, performed by the session outside this candidate),
    # the workspace-owner eligibility for development writes is restored.
    lane_row = {
        "status": "active",
        "owner_session_id": session,
        "goal_id": goal_id,
        "worktree": str(worktree),
    }
    verdict = verify_workspace_owner_eligibility(
        lane=lane_row,
        claims=claims,
        worktree_realpath=str(worktree),
        now=real_now + timedelta(minutes=1),
    )
    assert verdict.eligible is True

    # 6. While the lane is still verifying the eligibility stays closed.
    verifying_row = dict(lane_row, status="verifying")
    held = verify_workspace_owner_eligibility(
        lane=verifying_row,
        claims=claims,
        worktree_realpath=str(worktree),
        now=real_now + timedelta(minutes=1),
    )
    assert held.eligible is False
