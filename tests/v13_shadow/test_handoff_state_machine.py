"""Candidate tests for the V13 shadow minimal handoff state machine.

Covers: post-task read-only management vs formal handoff (no write downgrade
within the same root authorization), Lane CAS refresh, harmless-command
mis-rejection classification and task-isolated temporary resources.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from llm_loop.tools.v13_handoff_state import (
    CasHoldError,
    FailureClass,
    TaskHandoffMachine,
    TaskPhase,
    TaskTempResources,
    cas_refresh,
    classify_rejection,
)
from llm_loop.tools.v13_shadow_authorization import (
    LEASE_MAX_S,
    DeliveryPreset,
    derive_task_lease,
    preset_actions,
    revoke_root,
)
from tests.v13_shadow.test_goal_authorization_contract import NOW, ROOT_TTL, make_root


def lane_identity(lease) -> dict[str, str]:
    return {
        "goal_id": lease.goal_id,
        "task_id": lease.task_id,
        "session_id": lease.session_id,
        "worktree": lease.worktree,
        "lane_id": lease.lane_id,
    }


def make_machine(tmp_path: Path):
    root = make_root(tmp_path)
    lease = derive_task_lease(
        root,
        task_id="TASK-5f9fcaa8-001",
        session_id="sess-1",
        worktree=str(tmp_path / "worktrees" / "laneA"),
        lane_id="lane-7c2cfa52",
        generation=3,
        duration_s=4 * 3600,
        now=NOW,
    )
    return root, TaskHandoffMachine(root, lease, now=NOW), lease


def test_developing_phase_allows_write_actions(tmp_path: Path):
    _, machine, _ = make_machine(tmp_path)
    assert machine.phase is TaskPhase.DEVELOPING
    allowed, reason = machine.can_write("commit", now=NOW)
    assert allowed and reason == ""


def test_complete_development_enters_readonly_management(tmp_path: Path):
    _, machine, _ = make_machine(tmp_path)
    machine.complete_development(now=NOW + 3600)
    assert machine.phase is TaskPhase.READ_ONLY_MANAGEMENT
    allowed, reason = machine.can_write("commit", now=NOW + 3601)
    assert not allowed
    assert reason == "post_task_read_only"
    assert machine.can_read("status")


def test_formal_handoff_preserves_write_access_same_root(tmp_path: Path):
    root, machine, lease = make_machine(tmp_path)
    machine.complete_development(now=NOW + 3600)
    new_lease = machine.start_formal_handoff(
        "TASK-5f9fcaa8-002",
        root=root,
        now=NOW + 3601,
        session_id="sess-2",
        lane_id="lane-7c2cfa52",
        worktree=str(tmp_path / "worktrees" / "laneA"),
        duration_s=4 * 3600,
        generation=4,
    )
    assert machine.phase is TaskPhase.HANDED_OFF
    assert new_lease.task_id == "TASK-5f9fcaa8-002"
    assert new_lease.actions == lease.actions  # no write downgrade
    assert new_lease.actions <= preset_actions(DeliveryPreset.LOCAL_DEV)
    successor = TaskHandoffMachine(root, new_lease, now=NOW + 3602)
    allowed, reason = successor.can_write("commit", now=NOW + 3602)
    assert allowed and reason == ""


def test_formal_handoff_rejects_different_root(tmp_path: Path):
    root, machine, _ = make_machine(tmp_path)
    machine.complete_development(now=NOW + 3600)
    other_root = make_root(tmp_path, policy_digest="ee" * 32)
    with pytest.raises(CasHoldError) as ei:
        machine.start_formal_handoff(
            "TASK-5f9fcaa8-002",
            root=other_root,
            now=NOW + 3601,
            session_id="sess-2",
            lane_id="lane-7c2cfa52",
            worktree=str(tmp_path / "worktrees" / "laneA"),
            duration_s=60,
            generation=4,
        )
    assert ei.value.reason_code == "different_root_authorization"


def test_formal_handoff_rejects_revoked_or_expired_root(tmp_path: Path):
    root, machine, _ = make_machine(tmp_path)
    machine.complete_development(now=NOW + 3600)
    with pytest.raises(CasHoldError) as ei_rev:
        machine.start_formal_handoff(
            "TASK-5f9fcaa8-002",
            root=revoke_root(root, now=NOW + 3601),
            now=NOW + 3602,
            session_id="sess-2",
            lane_id="lane-7c2cfa52",
            worktree=str(tmp_path / "worktrees" / "laneA"),
            duration_s=60,
            generation=4,
        )
    assert ei_rev.value.reason_code == "root_invalid"
    with pytest.raises(CasHoldError) as ei_exp:
        machine.start_formal_handoff(
            "TASK-5f9fcaa8-002",
            root=root,
            now=NOW + ROOT_TTL + 1,
            session_id="sess-2",
            lane_id="lane-7c2cfa52",
            worktree=str(tmp_path / "worktrees" / "laneA"),
            duration_s=60,
            generation=4,
        )
    assert ei_exp.value.reason_code == "root_invalid"


# --- Lane CAS refresh within the same authorization --------------------------


def test_cas_refresh_no_conflict_auto_passes(tmp_path: Path):
    root, _, lease = make_machine(tmp_path)
    refreshed = cas_refresh(
        lease,
        root=root,
        observed_lane_version=5,
        current_lane_version=5,
        identity=lane_identity(lease),
        real_conflicts=(),
        now=NOW + 120,
        duration_s=4 * 3600,
    )
    assert refreshed.generation == 5
    assert refreshed.actions == lease.actions


def test_cas_refresh_same_version_is_noop(tmp_path: Path):
    root, _, lease = make_machine(tmp_path)
    same = cas_refresh(
        lease,
        root=root,
        observed_lane_version=3,
        current_lane_version=3,
        identity=lane_identity(lease),
        real_conflicts=(),
        now=NOW,
        duration_s=60,
    )
    assert same == lease


def test_cas_refresh_holds_on_real_conflict(tmp_path: Path):
    root, _, lease = make_machine(tmp_path)
    with pytest.raises(CasHoldError) as ei:
        cas_refresh(
            lease,
            root=root,
            observed_lane_version=5,
            current_lane_version=5,
            identity=lane_identity(lease),
            real_conflicts=("src/llm_loop/tools/v13_shadow_authorization.py",),
            now=NOW + 120,
            duration_s=60,
        )
    assert ei.value.reason_code == "real_conflict"
    assert "v13_shadow_authorization.py" in (ei.value.detail or "")


def test_cas_refresh_holds_on_identity_change_or_root_invalid(tmp_path: Path):
    root, _, lease = make_machine(tmp_path)
    moved = dict(lane_identity(lease), task_id="TASK-other")
    with pytest.raises(CasHoldError) as ei_id:
        cas_refresh(
            lease,
            root=root,
            observed_lane_version=5,
            current_lane_version=5,
            identity=moved,
            real_conflicts=(),
            now=NOW,
            duration_s=60,
        )
    assert ei_id.value.reason_code == "identity_changed"
    with pytest.raises(CasHoldError) as ei_req:
        cas_refresh(
            lease,
            root=root,
            observed_lane_version=5,
            current_lane_version=5,
            identity=None,
            real_conflicts=(),
            now=NOW,
            duration_s=60,
        )
    assert ei_req.value.reason_code == "identity_required"
    with pytest.raises(CasHoldError) as ei_rev:
        cas_refresh(
            lease,
            root=revoke_root(root, now=NOW),
            observed_lane_version=5,
            current_lane_version=5,
            identity=lane_identity(lease),
            real_conflicts=(),
            now=NOW,
            duration_s=60,
        )
    assert ei_rev.value.reason_code == "root_invalid"


# --- harmless-command mis-rejection classification (fail closed only for
# --- security identity questions, recoverable for environment failures) -----


def test_classify_environment_failures_are_recoverable_not_owner():
    for kind, reason in (
        ("env_missing", "ENV_PRECHECK_FAILED"),
        ("tool_timeout", "EXECUTION_PENDING"),
        ("lane_cas_stale_no_conflict", "EXECUTION_PENDING"),
        ("remote_diverged", "REMOTE_DIVERGED"),
    ):
        verdict = classify_rejection(kind)
        assert verdict.requires_owner is False, kind
        assert verdict.failure_class is FailureClass.RECOVERABLE_RETRY, kind
        assert verdict.reason_code == reason, kind


def test_classify_real_conflict_waits_without_owner():
    verdict = classify_rejection("real_conflict")
    assert verdict.requires_owner is False
    assert verdict.reason_code == "REAL_CONFLICT"
    assert verdict.failure_class is FailureClass.WAITING_COORDINATION


def test_classify_scope_and_revocation_fail_closed_to_owner():
    scope = classify_rejection("scope_missing")
    assert scope.failure_class is FailureClass.NEEDS_OWNER
    assert scope.requires_owner is True
    assert scope.reason_code == "AUTH_SCOPE_REQUIRED"
    revoked = classify_rejection("revoked")
    assert revoked.requires_owner is True
    assert revoked.reason_code == "REVOKED"


def test_classify_candidate_drift_and_evidence_missing_hold_delivery():
    drift = classify_rejection("candidate_drift")
    assert drift.reason_code == "CANDIDATE_DRIFT"
    assert drift.failure_class is FailureClass.WAITING_COORDINATION
    missing = classify_rejection("evidence_missing")
    assert missing.reason_code == "EVIDENCE_MISSING"
    assert missing.failure_class is FailureClass.WAITING_COORDINATION


def test_classify_unknown_kind_fails_closed():
    verdict = classify_rejection("something_unheard_of")
    assert verdict.failure_class is FailureClass.DENIED
    assert verdict.reason_code == "unknown_failure_fail_closed"
    assert verdict.requires_owner is True


# --- task-isolated temporary resources ---------------------------------------


def test_temp_resources_conflict_detection():
    mine = TaskTempResources(task_id="TASK-A", tmp_dir="/tmp/t-a", cache_dir="/tmp/c-a", ports=(8100, 8101))
    other_port = TaskTempResources(task_id="TASK-B", tmp_dir="/tmp/t-b", cache_dir="/tmp/c-b", ports=(8101, 8200))
    other_dir = TaskTempResources(task_id="TASK-B", tmp_dir="/tmp/t-a", cache_dir="/tmp/c-b", ports=(8300,))
    assert "port:8101" in mine.conflicts_with(other_port)
    assert "tmp_dir" in mine.conflicts_with(other_dir)
    clean = TaskTempResources(task_id="TASK-B", tmp_dir="/tmp/t-b", cache_dir="/tmp/c-b", ports=(8300,))
    assert mine.conflicts_with(clean) == ()


def test_temp_resources_cleanup_scope_is_task_isolated():
    mine = TaskTempResources(task_id="TASK-A", tmp_dir="/tmp/t-a", cache_dir="/tmp/c-a", ports=(8100,))
    scope = mine.cleanup_scope()
    assert scope == ("/tmp/t-a", "/tmp/c-a")
    assert all(str(p).startswith("/tmp/t") or str(p).startswith("/tmp/c") for p in scope)


# --- probe RED cases: state-machine defects found by external read-only probes.


def test_can_write_rejects_clock_outside_lease_window(tmp_path: Path):
    # Probe 1: writes after lease.not_after must be denied.
    _, machine, lease = make_machine(tmp_path)
    allowed, reason = machine.can_write("commit", now=lease.not_after + 1)
    assert not allowed
    assert reason == "lease_expired"
    allowed_early, reason_early = machine.can_write("commit", now=lease.issued_at - 1)
    assert not allowed_early
    assert reason_early in {"lease_not_yet_valid", "root_not_yet_valid"}


def test_cas_refresh_rejects_stale_observation(tmp_path: Path):
    # Probe 5: observed 2 < in-lease generation 3 must HOLD, not re-issue.
    root, _, lease = make_machine(tmp_path)
    with pytest.raises(CasHoldError) as ei:
        cas_refresh(
            lease,
            root=root,
            observed_lane_version=2,
            current_lane_version=5,
            identity=lane_identity(lease),
            real_conflicts=(),
            now=NOW + 60,
            duration_s=3600,
        )
    assert ei.value.reason_code == "lane_cas_stale_re_read_required"


def test_cas_refresh_never_returns_expired_lease(tmp_path: Path):
    # Probe 6: an expired lease may not come back as a writable qualification.
    root, _, lease = make_machine(tmp_path)
    with pytest.raises(CasHoldError) as ei_same:
        cas_refresh(
            lease,
            root=root,
            observed_lane_version=3,
            current_lane_version=3,
            identity=lane_identity(lease),
            real_conflicts=(),
            now=lease.not_after + 1,
            duration_s=3600,
        )
    assert ei_same.value.reason_code == "lease_expired_not_writable"
    with pytest.raises(CasHoldError) as ei_move:
        cas_refresh(
            lease,
            root=root,
            observed_lane_version=5,
            current_lane_version=5,
            identity=lane_identity(lease),
            real_conflicts=(),
            now=lease.not_after + 1,
            duration_s=3600,
        )
    assert ei_move.value.reason_code == "lease_expired_not_writable"


def test_cas_refresh_rejects_version_regression_and_foreign_root(tmp_path: Path):
    root, _, lease = make_machine(tmp_path)
    with pytest.raises(CasHoldError) as ei_regress:
        cas_refresh(
            lease,
            root=root,
            observed_lane_version=2,
            current_lane_version=2,
            identity=lane_identity(lease),
            real_conflicts=(),
            now=NOW + 60,
            duration_s=3600,
        )
    assert ei_regress.value.reason_code == "lane_version_regressed"
    foreign = make_root(tmp_path, goal_id="GOAL-other-session")
    with pytest.raises(CasHoldError) as ei_root:
        cas_refresh(
            lease,
            root=foreign,
            observed_lane_version=5,
            current_lane_version=5,
            identity=lane_identity(lease),
            real_conflicts=(),
            now=NOW + 60,
            duration_s=3600,
        )
    assert ei_root.value.reason_code == "different_root_authorization"


def test_readonly_management_denies_writes_even_with_valid_clock(tmp_path: Path):
    _, machine, lease = make_machine(tmp_path)
    machine.complete_development(now=NOW + 3600)
    allowed, reason = machine.can_write("commit", now=NOW + 3601)
    assert not allowed and reason == "post_task_read_only"
    allowed_expired, reason_expired = machine.can_write("commit", now=lease.not_after + 1)
    assert not allowed_expired
    assert reason_expired in {"lease_expired", "post_task_read_only"}
    assert machine.can_read("status")


def test_goal_pause_resume_and_terminal(tmp_path: Path):
    root, machine, lease = make_machine(tmp_path)
    machine.pause_goal(now=NOW + 10)
    assert machine.phase is TaskPhase.PAUSED
    allowed, reason = machine.can_write("commit", now=NOW + 11)
    assert not allowed and reason == "goal_paused"
    assert machine.can_read("status")
    with pytest.raises(CasHoldError):
        machine.start_formal_handoff(
            "TASK-x",
            root=root,
            now=NOW + 12,
            session_id="s",
            lane_id="lane-7c2cfa52",
            worktree=lease.worktree,
            duration_s=60,
            generation=4,
        )
    machine.resume_goal()
    assert machine.phase is TaskPhase.DEVELOPING
    machine.terminate_goal(now=NOW + 20)
    allowed_t, reason_t = machine.can_write("commit", now=NOW + 21)
    assert not allowed_t and reason_t == "goal_terminal"
    with pytest.raises(CasHoldError):
        machine.start_formal_handoff(
            "TASK-y",
            root=root,
            now=NOW + 22,
            session_id="s",
            lane_id="lane-7c2cfa52",
            worktree=lease.worktree,
            duration_s=60,
            generation=4,
        )


def test_formal_handoff_caps_successor_duration(tmp_path: Path):
    root, machine, lease = make_machine(tmp_path)
    successor = machine.start_formal_handoff(
        "TASK-5f9fcaa8-002",
        root=root,
        now=NOW + 60,
        session_id="sess-2",
        lane_id="lane-7c2cfa52",
        worktree=lease.worktree,
        duration_s=24 * 3600,
        generation=4,
    )
    assert successor.not_after == NOW + 60 + LEASE_MAX_S


def test_temp_resources_nested_directories_conflict():
    outer = TaskTempResources(task_id="TASK-A", tmp_dir="/tmp/t-a", cache_dir="/tmp/c-a", ports=(8100,))
    inner = TaskTempResources(task_id="TASK-B", tmp_dir="/tmp/t-a/sub", cache_dir="/tmp/c-b", ports=(8200,))
    assert "tmp_dir_nested" in outer.conflicts_with(inner)
    clean = TaskTempResources(task_id="TASK-B", tmp_dir="/tmp/t-b", cache_dir="/tmp/c-b", ports=(8200,))
    assert outer.conflicts_with(clean) == ()


def test_classify_lease_expired_is_renewable_without_owner():
    verdict = classify_rejection("lease_expired")
    assert verdict.failure_class is FailureClass.RECOVERABLE_RETRY
    assert verdict.requires_owner is False
    assert verdict.reason_code == "LEASE_EXPIRED_RENEW_VIA_TRUSTED_STATE"


def test_classify_goal_pause_and_terminal():
    paused = classify_rejection("goal_paused")
    assert paused.failure_class is FailureClass.WAITING_COORDINATION
    assert paused.requires_owner is False
    terminal = classify_rejection("goal_terminal")
    assert terminal.failure_class is FailureClass.NEEDS_OWNER
    assert terminal.requires_owner is True
