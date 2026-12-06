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
