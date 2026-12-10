"""V13 P0-1/2 candidate: minimal authorization handoff state machine (shadow).

Post-task lifecycle: DEVELOPING -> READ_ONLY_MANAGEMENT (writes denied, reads
allowed) -> HANDED_OFF (a formal successor task keeps its write access within
the same root authorization) -> CLOSED. Also hosts the Lane CAS refresh rule,
the §5.3 harmless-command mis-rejection classifier and task-isolated temporary
resources. Shadow only: no enforcement, no real credential, no installed-host
effect.
"""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum

from llm_loop.tools.v13_shadow_authorization import (
    GoalAuthorization,
    TaskLease,
    authority_identity_digest,
    derive_task_lease,
    renew_lease,
)


class TaskPhase(StrEnum):
    DEVELOPING = "developing"
    READ_ONLY_MANAGEMENT = "read_only_management"
    PAUSED = "paused"
    HANDED_OFF = "handed_off"
    GOAL_TERMINAL = "goal_terminal"
    CLOSED = "closed"


READ_ACTIONS = frozenset({"status", "diff", "log", "inspect", "observe", "review"})


class CasHoldError(Exception):
    """Structured HOLD: identity/revocation/conflict — not a generic failure."""

    def __init__(self, reason_code: str, detail: str = "") -> None:
        super().__init__(f"{reason_code}: {detail}" if detail else reason_code)
        self.reason_code = reason_code
        self.detail = detail


def _require_root_live_hold(root: GoalAuthorization, now: float) -> None:
    if root.revocation_epoch > 0:
        raise CasHoldError("root_invalid", f"epoch={root.revocation_epoch}")
    if now < root.issued_at:
        raise CasHoldError("root_invalid", f"issued_at={root.issued_at} now={now}")
    if now >= root.not_after:
        raise CasHoldError("root_invalid", f"now={now} not_after={root.not_after}")


class TaskHandoffMachine:
    """Single-task lifecycle over one root authorization.

    ``complete_development`` downgrades *this task* to read-only management;
    a formal handoff to a successor task inside the same root authorization
    keeps full write access (no downgrade of the authorization itself).
    """

    def __init__(self, root: GoalAuthorization, lease: TaskLease, *, now: float) -> None:
        if authority_identity_digest(root) != lease.root_authority_digest:
            raise CasHoldError("lease_root_mismatch", lease.lease_id)
        if root.goal_id != lease.goal_id:
            raise CasHoldError("lease_root_mismatch", lease.goal_id)
        _require_root_live_hold(root, now)
        self._root = root
        self._lease = lease
        self._phase = TaskPhase.DEVELOPING

    @property
    def phase(self) -> TaskPhase:
        return self._phase

    def complete_development(self, *, now: float) -> None:
        if self._phase is not TaskPhase.DEVELOPING:
            raise CasHoldError("invalid_transition", str(self._phase))
        self._phase = TaskPhase.READ_ONLY_MANAGEMENT

    def pause_goal(self, *, now: float) -> None:
        if self._phase not in (TaskPhase.DEVELOPING, TaskPhase.READ_ONLY_MANAGEMENT):
            raise CasHoldError("invalid_transition", str(self._phase))
        self._phase = TaskPhase.PAUSED

    def resume_goal(self) -> None:
        if self._phase is not TaskPhase.PAUSED:
            raise CasHoldError("invalid_transition", str(self._phase))
        self._phase = TaskPhase.DEVELOPING

    def terminate_goal(self, *, now: float) -> None:
        if self._phase in (TaskPhase.HANDED_OFF, TaskPhase.CLOSED):
            raise CasHoldError("invalid_transition", str(self._phase))
        self._phase = TaskPhase.GOAL_TERMINAL

    def can_write(self, action: str, *, now: float) -> tuple[bool, str]:
        # 1) authorization/lease validity FIRST: a stale clock must never pass
        #    just because the lifecycle phase looks permissive.
        root, lease = self._root, self._lease
        if root.revocation_epoch > 0:
            return False, "root_revoked"
        if now < root.issued_at:
            return False, "root_not_yet_valid"
        if now >= root.not_after:
            return False, "root_expired"
        if now < lease.issued_at:
            return False, "lease_not_yet_valid"
        if now >= lease.not_after:
            return False, "lease_expired"
        # 2) lifecycle phase
        if self._phase is TaskPhase.READ_ONLY_MANAGEMENT:
            return False, "post_task_read_only"
        if self._phase is TaskPhase.PAUSED:
            return False, "goal_paused"
        if self._phase is TaskPhase.GOAL_TERMINAL:
            return False, "goal_terminal"
        if self._phase is TaskPhase.HANDED_OFF:
            return False, "handoff_completed_use_successor_task"
        # 3) action scope
        if action not in lease.actions:
            return False, "action_not_in_lease"
        return True, ""

    def can_read(self, action: str) -> bool:
        return action in READ_ACTIONS

    def start_formal_handoff(
        self,
        new_task_id: str,
        *,
        root: GoalAuthorization,
        now: float,
        session_id: str,
        lane_id: str,
        worktree: str,
        duration_s: float,
        generation: int,
    ) -> TaskLease:
        if self._phase not in (TaskPhase.DEVELOPING, TaskPhase.READ_ONLY_MANAGEMENT):
            raise CasHoldError("invalid_transition", str(self._phase))
        _require_root_live_hold(root, now)
        if authority_identity_digest(root) != self._lease.root_authority_digest:
            raise CasHoldError("different_root_authorization", "successor must inherit same owner grant")
        successor = derive_task_lease(
            root,
            task_id=new_task_id,
            session_id=session_id,
            worktree=worktree,
            lane_id=lane_id,
            generation=int(generation),
            duration_s=float(duration_s),
            now=now,
            requested_actions=set(self._lease.actions),
        )
        self._phase = TaskPhase.HANDED_OFF
        return successor


def cas_refresh(
    lease: TaskLease,
    *,
    root: GoalAuthorization,
    observed_lane_version: int,
    current_lane_version: int,
    identity: Mapping[str, str] | None,
    real_conflicts: Sequence[str] = (),
    now: float,
    duration_s: float,
) -> TaskLease:
    """Real Lane CAS: refresh only on a fresh observation of the live version.

    - ``identity`` must be an explicit owner/goal/task/session/worktree/lane
      mapping equal to the lease binding; a bare boolean is not trusted.
    - An expired lease is never returned as a writable qualification: renew it
      through the trusted-state verification path (``renew_lease``) instead.
    - A stale observation (observed != current) or a version regression means
      HOLD: re-read the lane; never continue writing on the old view.
    - Real conflicts, revoked roots or a different full-scope root mean HOLD.
    """
    if identity is None:
        raise CasHoldError("identity_required", "explicit identity mapping is mandatory")
    expected = {
        "goal_id": lease.goal_id,
        "task_id": lease.task_id,
        "session_id": lease.session_id,
        "worktree": lease.worktree,
        "lane_id": lease.lane_id,
    }
    normalized = dict(identity)
    if "worktree" in normalized:
        normalized["worktree"] = str(os.path.realpath(str(normalized["worktree"])))
    if normalized != expected:
        raise CasHoldError("identity_changed", "owner/goal/task/worktree identity moved")
    _require_root_live_hold(root, now)
    if authority_identity_digest(root) != lease.root_authority_digest:
        raise CasHoldError("different_root_authorization", lease.lease_id)
    if now >= lease.not_after:
        raise CasHoldError("lease_expired_not_writable", "renew through trusted state, not CAS")
    if now < lease.issued_at:
        raise CasHoldError("lease_not_yet_valid", "lease clock outside its window")
    if real_conflicts:
        raise CasHoldError("real_conflict", ", ".join(real_conflicts))
    observed, current = int(observed_lane_version), int(current_lane_version)
    if observed != current:
        raise CasHoldError(
            "lane_cas_stale_re_read_required", f"observed={observed} current={current}"
        )
    if current < lease.generation:
        raise CasHoldError("lane_version_regressed", f"current={current} lease={lease.generation}")
    if current == lease.generation:
        return lease
    return renew_lease(
        lease, root, now=now, duration_s=float(duration_s), generation=current
    )


class FailureClass(StrEnum):
    RECOVERABLE_RETRY = "recoverable_retry"
    WAITING_COORDINATION = "waiting_coordination"
    NEEDS_OWNER = "needs_owner"
    DENIED = "denied"


@dataclass(frozen=True)
class RejectionClassification:
    error_kind: str
    failure_class: FailureClass
    reason_code: str
    requires_owner: bool
    recoverable: bool
    guidance: str


# §5.3 error contract: do not wrap every problem into "needs approval".
_FAILURE_CONTRACT: dict[str, tuple[FailureClass, str, bool, bool, str]] = {
    "env_missing": (
        FailureClass.RECOVERABLE_RETRY,
        "ENV_PRECHECK_FAILED",
        False,
        True,
        "fix the task environment precheck, then retry; not an approval question",
    ),
    "tool_timeout": (
        FailureClass.RECOVERABLE_RETRY,
        "EXECUTION_PENDING",
        False,
        True,
        "reconcile the original operation handle before any retry",
    ),
    "lane_cas_stale_no_conflict": (
        FailureClass.RECOVERABLE_RETRY,
        "EXECUTION_PENDING",
        False,
        True,
        "re-read lane and CAS-refresh within the same authorization",
    ),
    "remote_diverged": (
        FailureClass.RECOVERABLE_RETRY,
        "REMOTE_DIVERGED",
        False,
        True,
        "recompute the push set against the actual remote ref",
    ),
    "real_conflict": (
        FailureClass.WAITING_COORDINATION,
        "REAL_CONFLICT",
        False,
        False,
        "wait/coordinate with the conflicting lane; do not preempt",
    ),
    "evidence_missing": (
        FailureClass.WAITING_COORDINATION,
        "EVIDENCE_MISSING",
        False,
        False,
        "complete required delivery evidence before proceeding",
    ),
    "candidate_drift": (
        FailureClass.WAITING_COORDINATION,
        "CANDIDATE_DRIFT",
        False,
        False,
        "re-freeze the candidate before further delivery",
    ),
    "scope_missing": (
        FailureClass.NEEDS_OWNER,
        "AUTH_SCOPE_REQUIRED",
        True,
        False,
        "request a minimal incremental owner authorization",
    ),
    "revoked": (
        FailureClass.NEEDS_OWNER,
        "REVOKED",
        True,
        False,
        "authorization revoked; stop writes and reconcile completed actions",
    ),
    "lease_expired": (
        FailureClass.RECOVERABLE_RETRY,
        "LEASE_EXPIRED_RENEW_VIA_TRUSTED_STATE",
        False,
        True,
        "lease expired: renew through trusted-state verification, never reuse the stale lease",
    ),
    "goal_paused": (
        FailureClass.WAITING_COORDINATION,
        "GOAL_PAUSED",
        False,
        False,
        "goal is paused; reads allowed, writes wait for resume",
    ),
    "goal_terminal": (
        FailureClass.NEEDS_OWNER,
        "GOAL_TERMINAL",
        True,
        False,
        "goal reached terminal state; no further derivation without a new authorization",
    ),
}


def classify_rejection(error_kind: str) -> RejectionClassification:
    entry = _FAILURE_CONTRACT.get(error_kind)
    if entry is None:
        # Fail closed on unknown failure kinds (RULE-AI-30 discipline).
        return RejectionClassification(
            error_kind=error_kind,
            failure_class=FailureClass.DENIED,
            reason_code="unknown_failure_fail_closed",
            requires_owner=True,
            recoverable=False,
            guidance="unknown failure kind; do not retry blindly",
        )
    failure_class, reason_code, requires_owner, recoverable, guidance = entry
    return RejectionClassification(
        error_kind=error_kind,
        failure_class=failure_class,
        reason_code=reason_code,
        requires_owner=requires_owner,
        recoverable=recoverable,
        guidance=guidance,
    )


@dataclass(frozen=True)
class TaskTempResources:
    """Task-isolated temporary resources: independent TMP/cache/ports."""

    task_id: str
    tmp_dir: str
    cache_dir: str
    ports: tuple[int, ...]

    def conflicts_with(self, other: TaskTempResources) -> tuple[str, ...]:
        found: list[str] = []
        for label, mine, theirs in (
            ("tmp_dir", self.tmp_dir, other.tmp_dir),
            ("cache_dir", self.cache_dir, other.cache_dir),
        ):
            a = os.path.realpath(mine)
            b = os.path.realpath(theirs)
            if a == b:
                found.append(label)
            elif a.startswith(b + os.sep) or b.startswith(a + os.sep):
                # Nested roots: cleaning one task's tree could delete the
                # other task's isolated resources.
                found.append(f"{label}_nested")
        for port in self.ports:
            if port in other.ports:
                found.append(f"port:{port}")
        return tuple(found)

    def cleanup_scope(self) -> tuple[str, ...]:
        """Only this task's own resources are ever in the cleanup set."""
        return (self.tmp_dir, self.cache_dir)
