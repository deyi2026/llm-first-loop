"""Integration: persisted wake identity binding + real workspace owner.

Chain under test: a schedule entry created under lease revision N may only
be delivered by a lease of the same revision (a re-signed lease is a new
authorization), and dev writes additionally require the *real* workspace
owner eligibility — ledger lane row, Host-verified claims and the physical
worktree realpath must all agree.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta

from llm_loop.core.task_capabilities import CapabilityResource, TaskLeaseClaims
from llm_loop.tools.v13_trusted_projection import (
    verify_workspace_owner_eligibility,
)
from llm_loop.tools.v13_wake_eligibility import (
    WakeEligibilityRequest,
    evaluate_wake_eligibility,
)

NOW = datetime(2026, 12, 7, 1, 0, 0, tzinfo=UTC)
NOT_AFTER = NOW + timedelta(hours=1)
WORKTREE = "/tmp/v13-wake-identity-wt"


def _wake_request(**overrides) -> WakeEligibilityRequest:
    base = dict(
        session_id="sess-1",
        goal_id="GOAL-1",
        task_id="TASK-1",
        worktree=WORKTREE,
        wake_kind="task_once",
        signed_lease_present=True,
        signed_owner_session_id="sess-1",
        signed_goal_id="GOAL-1",
        signed_task_id="TASK-1",
        signed_worktrees=(WORKTREE,),
        lease_not_after=NOT_AFTER,
        lease_revoked=False,
        workspace_kind="task_isolated",
        signed_lease_revision=3,
        entry_revision=3,
    )
    base.update(overrides)
    return WakeEligibilityRequest(**base)


def _claims(identity: str, **overrides) -> TaskLeaseClaims:
    fields = dict(
        lease_id="lease-wake-1",
        goal_id="GOAL-1",
        task_id="TASK-1",
        owner_session_id="sess-1",
        agent_id="lane-owner",
        lane_id="lane-1",
        revision=3,
        expires_at=NOT_AFTER,
        resources=(
            CapabilityResource(
                "project", identity, frozenset({"read", "write"})
            ),
        ),
    )
    fields.update(overrides)
    return TaskLeaseClaims(**fields)


def _lane(identity: str, **overrides) -> dict:
    lane = {
        "status": "active",
        "goal_id": "GOAL-1",
        "owner_session_id": "sess-1",
        "worktree": identity,
        "version": 9,
        "head_sha": "c" * 40,
    }
    lane.update(overrides)
    return lane


def test_matching_revision_wake_is_eligible():
    verdict = evaluate_wake_eligibility(_wake_request(), now=NOW)
    assert verdict.eligible is True
    assert verdict.reason_code is None


def test_revision_mismatch_blocks_delivery():
    verdict = evaluate_wake_eligibility(
        _wake_request(signed_lease_revision=4), now=NOW
    )
    assert verdict.eligible is False
    assert verdict.reason_code == "wake_revision_binding_mismatch"
    verdict = evaluate_wake_eligibility(
        _wake_request(entry_revision=2), now=NOW
    )
    assert verdict.eligible is False
    assert verdict.reason_code == "wake_revision_binding_mismatch"


def test_legacy_entry_without_revision_fails_closed():
    verdict = evaluate_wake_eligibility(
        _wake_request(entry_revision=None), now=NOW
    )
    assert verdict.eligible is False
    assert verdict.reason_code == "wake_revision_binding_missing"


def test_workspace_owner_eligibility_full_pass(tmp_path):
    root = tmp_path / "wt"
    root.mkdir()
    identity = os.path.realpath(str(root))
    verdict = verify_workspace_owner_eligibility(
        lane=_lane(identity), claims=_claims(identity), worktree_realpath=identity, now=NOW
    )
    assert verdict.eligible is True
    assert verdict.reason_code == "workspace_owner_verified"


def test_workspace_owner_realpath_drift_rejected(tmp_path):
    root = tmp_path / "wt"
    root.mkdir()
    identity = os.path.realpath(str(root))
    verdict = verify_workspace_owner_eligibility(
        lane=_lane(identity + "-drift"),
        claims=_claims(identity),
        worktree_realpath=identity,
        now=NOW,
    )
    assert verdict.eligible is False
    assert verdict.reason_code == "workspace_owner_worktree_mismatch"


def test_workspace_owner_missing_write_verb_rejected(tmp_path):
    root = tmp_path / "wt"
    root.mkdir()
    identity = os.path.realpath(str(root))
    claims = _claims(
        identity,
        resources=(
            CapabilityResource("project", identity, frozenset({"read"})),
        ),
    )
    verdict = verify_workspace_owner_eligibility(
        lane=_lane(identity), claims=claims, worktree_realpath=identity, now=NOW
    )
    assert verdict.eligible is False
    assert verdict.reason_code == "workspace_owner_write_verb_missing"


def test_workspace_owner_unsigned_resource_rejected(tmp_path):
    root = tmp_path / "wt"
    root.mkdir()
    identity = os.path.realpath(str(root))
    # The real claims contract refuses to even construct with zero
    # resources; a claims object carrying only a non-project resource has
    # no signed workspace, so the owner gate must fail closed.
    claims = _claims(
        identity,
        resources=(
            CapabilityResource("service", "web", frozenset({"restart"})),
        ),
    )
    verdict = verify_workspace_owner_eligibility(
        lane=_lane(identity), claims=claims, worktree_realpath=identity, now=NOW
    )
    assert verdict.eligible is False
    assert verdict.reason_code == "workspace_owner_not_signed"


def test_workspace_owner_verifying_lane_and_expiry_rejected(tmp_path):
    root = tmp_path / "wt"
    root.mkdir()
    identity = os.path.realpath(str(root))
    verdict = verify_workspace_owner_eligibility(
        lane=_lane(identity, status="verifying"),
        claims=_claims(identity),
        worktree_realpath=identity,
        now=NOW,
    )
    assert verdict.eligible is False
    assert verdict.reason_code == "workspace_owner_lane_not_active"
    expired = _claims(identity, expires_at=NOW - timedelta(seconds=1))
    verdict = verify_workspace_owner_eligibility(
        lane=_lane(identity), claims=expired, worktree_realpath=identity, now=NOW
    )
    assert verdict.eligible is False
    assert verdict.reason_code == "workspace_owner_lease_expired"


def test_combined_wake_and_owner_gate(tmp_path):
    """Delivery needs BOTH gates: same-revision wake and real owner."""
    root = tmp_path / "wt"
    root.mkdir()
    identity = os.path.realpath(str(root))
    wake = evaluate_wake_eligibility(
        _wake_request(worktree=identity, signed_worktrees=(identity,)),
        now=NOW,
    )
    owner = verify_workspace_owner_eligibility(
        lane=_lane(identity), claims=_claims(identity), worktree_realpath=identity, now=NOW
    )
    assert wake.eligible is True and owner.eligible is True
    # Any single failure closes the combined gate.
    bad_wake = evaluate_wake_eligibility(
        _wake_request(
            worktree=identity, signed_worktrees=(identity,), entry_revision=9
        ),
        now=NOW,
    )
    assert bad_wake.eligible is False
    assert not (bad_wake.eligible and owner.eligible)
