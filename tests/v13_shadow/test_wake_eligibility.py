"""V13 P0-5 wake eligibility shadow contract: positive and negative cases.

Every guard reason code has a real rejection case; the only eligible case is
an exact same-session/goal/task/task-isolated-worktree, unexpired, unrevoked,
signed wake. Default-OFF is asserted so the candidate cannot silently enable
anything (design §13.1: shadow first, enablement needs the trusted Host).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from llm_loop.tools.v13_wake_eligibility import (
    V13_WAKE_ELIGIBILITY_ENABLED,
    WakeEligibilityRequest,
    classify_workspace_kind,
    evaluate_wake_eligibility,
)

NOW = datetime(2026, 12, 7, 1, 0, 0, tzinfo=UTC)
LEASE_NOT_AFTER = NOW + timedelta(hours=1)
WORKTREE = "/tmp/v13-task-isolated-wt"

def _request(**overrides) -> WakeEligibilityRequest:
    base = dict(
        session_id="sess-1",
        goal_id="GOAL-1",
        task_id="TASK-1",
        worktree=WORKTREE,
        wake_kind="standing",
        signed_lease_present=True,
        signed_owner_session_id="sess-1",
        signed_goal_id="GOAL-1",
        signed_task_id="TASK-1",
        signed_worktrees=(WORKTREE,),
        lease_not_after=LEASE_NOT_AFTER,
        lease_revoked=False,
        workspace_kind="task_isolated",
        signed_lease_revision=1,
        entry_revision=1,
    )
    base.update(overrides)
    return WakeEligibilityRequest(**base)

def test_default_off():
    assert V13_WAKE_ELIGIBILITY_ENABLED is False

def test_legal_same_session_standing_wake_is_eligible():
    verdict = evaluate_wake_eligibility(_request(), now=NOW)
    assert verdict.eligible is True
    assert verdict.reason_code is None

def test_evaluator_is_deterministic():
    first = evaluate_wake_eligibility(_request(), now=NOW)
    second = evaluate_wake_eligibility(_request(), now=NOW)
    assert first == second

def test_symlink_equivalent_worktree_passes():
    verdict = evaluate_wake_eligibility(
        _request(worktree="/tmp/link/../v13-task-isolated-wt"), now=NOW
    )
    assert verdict.eligible is True

def test_malformed_request_rejected():
    # 空持久 task 绑定不再是 malformed，而是独立的 fail-closed 缺口2 reason
    verdict = evaluate_wake_eligibility(_request(task_id=""), now=NOW)
    assert verdict.reason_code == "wake_task_binding_missing"
    verdict = evaluate_wake_eligibility(_request(wake_kind="wake_pool"), now=NOW)
    assert verdict.reason_code == "wake_request_malformed"

def test_missing_signature_rejected():
    verdict = evaluate_wake_eligibility(_request(signed_lease_present=False), now=NOW)
    assert verdict.reason_code == "wake_signature_missing"

def test_service_workspace_rejected():
    verdict = evaluate_wake_eligibility(
        _request(workspace_kind="service"), now=NOW
    )
    assert verdict.reason_code == "wake_workspace_not_task_isolated"

def test_unknown_workspace_kind_fails_closed():
    verdict = evaluate_wake_eligibility(
        _request(workspace_kind="some-new-kind"), now=NOW
    )
    assert verdict.reason_code == "wake_workspace_not_task_isolated"

def test_owner_mismatch_rejected():
    verdict = evaluate_wake_eligibility(
        _request(signed_owner_session_id="sess-other"), now=NOW
    )
    assert verdict.reason_code == "wake_owner_mismatch"

def test_goal_mismatch_rejected():
    verdict = evaluate_wake_eligibility(_request(signed_goal_id="GOAL-other"), now=NOW)
    assert verdict.reason_code == "wake_goal_mismatch"

def test_task_mismatch_rejected():
    verdict = evaluate_wake_eligibility(_request(signed_task_id="TASK-other"), now=NOW)
    assert verdict.reason_code == "wake_task_binding_mismatch"

def test_worktree_mismatch_rejected():
    verdict = evaluate_wake_eligibility(
        _request(signed_worktrees=("/tmp/other-wt",)), now=NOW
    )
    assert verdict.reason_code == "wake_worktree_mismatch"

def test_relative_worktree_rejected():
    verdict = evaluate_wake_eligibility(_request(worktree="relative/wt"), now=NOW)
    assert verdict.reason_code == "wake_worktree_malformed"

def test_expired_lease_rejected():
    verdict = evaluate_wake_eligibility(
        _request(lease_not_after=NOW - timedelta(seconds=1)), now=NOW
    )
    assert verdict.reason_code == "wake_lease_expired"

def test_boundary_expiry_at_exact_not_after_rejected():
    verdict = evaluate_wake_eligibility(_request(lease_not_after=NOW), now=NOW)
    assert verdict.reason_code == "wake_lease_expired"

def test_revoked_lease_rejected():
    verdict = evaluate_wake_eligibility(_request(lease_revoked=True), now=NOW)
    assert verdict.reason_code == "wake_lease_revoked"

def test_revision_binding_missing_fails_closed():
    # Legacy rows without a persisted revision can never ride a fresh lease.
    verdict = evaluate_wake_eligibility(_request(entry_revision=None), now=NOW)
    assert verdict.reason_code == "wake_revision_binding_missing"
    verdict = evaluate_wake_eligibility(
        _request(signed_lease_revision=None), now=NOW
    )
    assert verdict.reason_code == "wake_revision_binding_missing"

def test_revision_binding_mismatch_rejected():
    # A re-signed lease is a new authorization: an entry created under
    # revision 1 must never be delivered by a revision-2 lease.
    verdict = evaluate_wake_eligibility(_request(entry_revision=2), now=NOW)
    assert verdict.reason_code == "wake_revision_binding_mismatch"
    verdict = evaluate_wake_eligibility(
        _request(signed_lease_revision=2), now=NOW
    )
    assert verdict.reason_code == "wake_revision_binding_mismatch"

def test_classify_workspace_kind_is_total():
    assert classify_workspace_kind("service") == "service"
    assert classify_workspace_kind("runtime_root") == "service"
    assert classify_workspace_kind("deployment") == "service"
    assert classify_workspace_kind("task_isolated") == "task_isolated"
    assert classify_workspace_kind("banana") == "unknown"
