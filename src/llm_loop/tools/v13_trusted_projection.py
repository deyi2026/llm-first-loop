"""V13 candidate: read-only trusted authority projection and handoff
classification (P0-1/2).

Shadow layer only. Every function here either classifies facts produced
by the independently verified Host runtime (``verify_signed_task_lease``)
or projects such verified claims into the candidate V13 contract with
strict narrowing. Nothing in this module signs, revokes, installs,
widens authority or bypasses the currently effective V12 gates; until
the V13 candidate is formally installed and enabled by the trusted Host,
importing this module must not change production behavior.

Unified deadlock classification (Owner-directed, 2026-12-06):

- Case-D1 ``DEADLOCK_TASK_DONE_LEASE_BOUND``: a Host lease is still
  ACTIVE while its task already reached ``done``. The issuer snapshot
  gate requires ``task.status == "in_progress"`` (scripts
  host_task_lease_issuer.py _lane_snapshot) and
  ``_require_no_active_binding`` refuses a session that still holds an
  unexpired binding, so the original owner cannot obtain a successor
  lease through the ordinary lane_request path. Recovery draft: revoke
  the prior lease through the issuer's real ``revoked_state`` path and
  finish the successor Task transition with the normal Task tools; the
  done task itself is never revived.

- Case-D2 ``DEADLOCK_VERIFYING_REWORK_HOLD``: a lane is parked in
  ``verifying`` (independent review returned REVISE) while its lease
  already expired. ``_lane_snapshot`` only accepts
  ``lane.status == "active"``, so the original owner cannot obtain a
  rework lease either. Recovery draft: an independent-Host validated
  rework lease that stays inside the lane's registered paths with the
  REVISE evidence digest bound.

Both drafts are requests (``lfl.lease-recovery-request/v1``): they
carry no authority and never mutate the ledger, the issuer or the
frozen V12 candidate.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from llm_loop.core.task_capabilities import TaskLeaseClaims
from llm_loop.tools.task_authority import TaskAuthorityError, verify_signed_task_lease
from llm_loop.tools.v13_shadow_authorization import (
    MIN_PROTECTED_CATEGORIES,
    AuthorizationRejectedError,
    DeliveryPreset,
    GoalAuthorization,
    _require_root_live,
    preset_actions,
)

# --- authority lifecycle states (fail-closed) -------------------------------

AUTHORITY_STATE_ACTIVE = "ACTIVE"
AUTHORITY_STATE_REVOKED = "REVOKED"
AUTHORITY_STATE_EXPIRED = "EXPIRED"
AUTHORITY_STATE_STALE = "STATE_STALE"
AUTHORITY_STATE_VERIFY_FAILED = "VERIFY_FAILED"
AUTHORITY_STATE_UNCLASSIFIED = "UNCLASSIFIED"

_VERIFY_FAILED_CODES = frozenset(
    {
        "authority_receipt_invalid",
        "authority_receipt_size_invalid",
        "authority_key_mismatch",
        "authority_signature_invalid",
        "authority_time_invalid",
        "authority_lease_schema_invalid",
        "authority_state_schema_invalid",
        "authority_public_key_invalid",
    }
)

_REASON_CLASS = {
    "authority_lease_revoked": AUTHORITY_STATE_REVOKED,
    "authority_state_stale": AUTHORITY_STATE_STALE,
    "authority_lease_expired_or_not_yet_valid": AUTHORITY_STATE_EXPIRED,
}


@dataclass(frozen=True)
class AuthorityState:
    """Lifecycle classification of one independently verified outcome."""

    state: str
    reason_code: str


def classify_authority_error(exc: TaskAuthorityError) -> AuthorityState:
    """Map a real TaskAuthorityError to its lifecycle state.

    Unknown reason codes classify as UNCLASSIFIED (fail-closed); they
    never collapse into ACTIVE.
    """
    reason = str(getattr(exc, "reason_code", ""))
    if reason in _REASON_CLASS:
        return AuthorityState(_REASON_CLASS[reason], reason)
    if reason in _VERIFY_FAILED_CODES:
        return AuthorityState(AUTHORITY_STATE_VERIFY_FAILED, reason)
    return AuthorityState(AUTHORITY_STATE_UNCLASSIFIED, reason)


# --- narrowing projection ----------------------------------------------------


def _projection_material_digest(claims: TaskLeaseClaims) -> str:
    material = {
        "lease_id": claims.lease_id,
        "goal_id": claims.goal_id,
        "task_id": claims.task_id,
        "owner_session_id": claims.owner_session_id,
        "lane_id": claims.lane_id,
        "revision": claims.revision,
        "expires_at": claims.expires_at.isoformat(),
        "resources": sorted(
            f"{r.kind}:{r.identity}:{','.join(sorted(r.verbs))}"
            for r in claims.resources
        ),
    }
    return hashlib.sha256(
        json.dumps(material, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def project_signed_lease(
    claims: TaskLeaseClaims,
    *,
    now: datetime,
    preset: DeliveryPreset = DeliveryPreset.LOCAL_DEV,
    path_domains: tuple[str, ...] = ("**",),
) -> GoalAuthorization:
    """Shrink-project verified claims into the candidate V13 contract.

    Narrowing invariants: preset defaults to LOCAL_DEV (the most
    restricted one); actions are the preset set intersected with the
    project verbs actually signed; only signed project resources become
    workspace roots; remote/deploy targets are always empty; approval
    identity is derived from the real lease_id (never model text); the
    validity window never extends beyond the signed expiry.
    """
    project_roots = tuple(
        r.identity for r in claims.resources if r.kind == "project"
    )
    if not project_roots:
        raise ValueError("projection_requires_project_resource")
    signed_verbs: set[str] = set()
    for resource in claims.resources:
        if resource.kind == "project":
            signed_verbs |= set(resource.verbs)
    verbs_to_actions = {
        "read": "develop",
        "write": "develop",
        "create": "develop",
        "rename": "develop",
        "build": "test",
        "git_commit": "commit",
    }
    actions = frozenset(
        action
        for verb, action in verbs_to_actions.items()
        if verb in signed_verbs and action in preset_actions(preset)
    )
    expires_ts = claims.expires_at.timestamp()
    issued_ts = float(now.timestamp())
    if expires_ts <= issued_ts:
        raise ValueError("projection_of_expired_lease")
    return GoalAuthorization(
        goal_id=claims.goal_id,
        repo_id=project_roots[0],
        owner_id=claims.owner_session_id,
        preset=preset,
        allowed_workspace_roots=project_roots,
        allowed_path_domains=tuple(path_domains),
        protected_categories=tuple(MIN_PROTECTED_CATEGORIES),
        actions=actions,
        remote_targets=(),
        deploy_targets=(),
        issued_at=issued_ts,
        not_after=expires_ts,
        limits={"max_concurrency": 1, "allow_force_push": False},
        policy_digest=_projection_material_digest(claims),
        approval_id=hashlib.sha256(
            f"projection:{claims.lease_id}".encode()
        ).hexdigest(),
        revocation_epoch=0,
        revoked_at=None,
    )


def verify_and_project_lease(
    *,
    public_key_pem: bytes,
    lease_document: Mapping[str, Any],
    state_document: Mapping[str, Any],
    request: Any,
    now: datetime,
    preset: DeliveryPreset = DeliveryPreset.LOCAL_DEV,
    path_domains: tuple[str, ...] = ("**",),
) -> tuple[AuthorityState, GoalAuthorization | None]:
    """Run the trusted runtime verifier, then shrink-project on success.

    The runtime verifier bytes must come from a trusted Host location
    (same contract as ``verify_signed_task_lease``). Any verification
    failure returns the classified state and ``None`` — never a
    projection.
    """
    try:
        claims = verify_signed_task_lease(
            public_key_pem,
            lease_document,  # type: ignore[arg-type]
            state_document,  # type: ignore[arg-type]
            request,
            now=now,
        )
    except TaskAuthorityError as exc:
        return classify_authority_error(exc), None
    return (
        AuthorityState(AUTHORITY_STATE_ACTIVE, "authority_verified"),
        project_signed_lease(claims, now=now, preset=preset, path_domains=path_domains),
    )


# --- unified deadlock classification (Case-D1 / Case-D2) ----------------------

DEADLOCK_TASK_DONE_LEASE_BOUND = "DEADLOCK_TASK_DONE_LEASE_BOUND"
DEADLOCK_VERIFYING_REWORK_HOLD = "DEADLOCK_VERIFYING_REWORK_HOLD"
DEADLOCK_UNCLASSIFIED = "DEADLOCK_UNCLASSIFIED"

RECOVERY_KIND_RESUME_AFTER_TASK_DONE = "RESUME_AFTER_TASK_DONE"
RECOVERY_KIND_REWORK_FROM_VERIFYING = "REWORK_FROM_VERIFYING"

RECOVERY_SCHEMA = "lfl.lease-recovery-request/v1"


@dataclass(frozen=True)
class RecoveryIntent:
    """A draft for the independent Host to validate and act on.

    Carries no authority. The Host (issuer side) re-checks every field
    against the protected ledgers before any lease is issued; this draft
    alone never mutates anything.
    """

    recovery_kind: str
    lane_id: str
    goal_id: str
    task_id: str
    owner_session_id: str
    prior_lease_state: str
    evidence_digest: str
    note: str
    #: P1-3 (full intent successor binding): a RESUME_AFTER_TASK_DONE draft
    #: must carry the REAL in_progress successor task the operator created;
    #: the issuer CLI rejects a recovery request whose successor id is
    #: missing or not a full-match id (``v13_request_invalid``), so a draft
    #: without it can never become a valid request. REWORK drafts keep None
    #: (they rebind the SAME task, the plan gates it via revise evidence).
    successor_task_id: str | None = None

    def to_request(
        self,
        *,
        requested_paths: tuple[str, ...],
        ttl_seconds: int,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "schema": RECOVERY_SCHEMA,
            "recovery_kind": self.recovery_kind,
            "lane_id": self.lane_id,
            "goal_id": self.goal_id,
            "task_id": self.task_id,
            "owner_session_id": self.owner_session_id,
            "prior_lease_state": self.prior_lease_state,
            "evidence_digest": self.evidence_digest,
            "requested_paths": list(requested_paths),
            "ttl_seconds": int(ttl_seconds),
        }
        if self.recovery_kind == "RESUME_AFTER_TASK_DONE":
            successor = str(self.successor_task_id or "").strip()
            if not successor:
                # Fail closed: an incomplete draft must never silently become
                # a request bound to the wrong (or no) successor task.
                raise ValueError("recovery_intent_successor_task_missing")
            payload["successor_task_id"] = successor
        return payload


@dataclass(frozen=True)
class DeadlockSignal:
    kind: str
    recovery_intent: RecoveryIntent | None


def classify_deadlock(
    *,
    task_status: str,
    lane_status: str,
    lease_state: str,
    revise_evidence_digest: str | None = None,
    owner_session_id: str = "",
) -> DeadlockSignal:
    """Classify the two real deadlocks observed on 2026-12-06.

    Case-D1: task done while the lease is still ACTIVE.
    Case-D2: lane verifying (REVISE rework pending) while the lease is
    EXPIRED and the task is still in_progress with review evidence.
    Everything else stays UNCLASSIFIED (fail-closed, no draft).
    """
    if task_status == "done" and lease_state == AUTHORITY_STATE_ACTIVE:
        return DeadlockSignal(
            DEADLOCK_TASK_DONE_LEASE_BOUND,
            RecoveryIntent(
                recovery_kind=RECOVERY_KIND_RESUME_AFTER_TASK_DONE,
                lane_id="",
                goal_id="",
                task_id="",
                owner_session_id=owner_session_id,
                prior_lease_state=lease_state,
                evidence_digest="",
                note=(
                    "revoke the prior lease via the issuer's real revoked_state "
                    "path, then finish the successor Task transition with normal "
                    "Task tools; never revive the done task"
                ),
            ),
        )
    if (
        lane_status == "verifying"
        and lease_state == AUTHORITY_STATE_EXPIRED
        and task_status == "in_progress"
        and revise_evidence_digest
    ):
        return DeadlockSignal(
            DEADLOCK_VERIFYING_REWORK_HOLD,
            RecoveryIntent(
                recovery_kind=RECOVERY_KIND_REWORK_FROM_VERIFYING,
                lane_id="",
                goal_id="",
                task_id="",
                owner_session_id=owner_session_id,
                prior_lease_state=lease_state,
                evidence_digest=revise_evidence_digest,
                note=(
                    "independent Host must re-validate owner identity, lane "
                    "verifying state, task in_progress and the REVISE evidence "
                    "digest before issuing a rework lease inside lane paths"
                ),
            ),
        )
    return DeadlockSignal(DEADLOCK_UNCLASSIFIED, None)


# --- handoff precheck --------------------------------------------------------

HANDOFF_CONTINUE_DEV = "CONTINUE_DEV"
HANDOFF_READ_ONLY_MANAGE = "READ_ONLY_MANAGE"
HANDOFF_FORMAL_HANDOFF = "FORMAL_HANDOFF"
HANDOFF_DEADLOCK_SIGNAL = "DEADLOCK_SIGNAL"


@dataclass(frozen=True)
class HandoffDecision:
    state: str
    deadlock: DeadlockSignal | None


def handoff_precheck(
    *,
    task_status: str,
    lease_state: str,
    successor_task_status: str = "none",
    lane_status: str = "",
    revise_evidence_digest: str | None = None,
    owner_session_id: str = "",
) -> HandoffDecision:
    """Decide the read-only-manage / formal-handoff boundary without
    downgrading a still-valid authorization.

    A done task with an ACTIVE lease keeps write capability alive until
    the successor task formally takes over (FORMAL_HANDOFF) or the lease
    is revoked/expired (READ_ONLY_MANAGE) — never silently downgraded.
    Unknown combinations return DEADLOCK_SIGNAL with a classified
    DeadlockSignal (fail-closed). ``lane_status`` feeds the unified
    deadlock classifier so a verifying lane with an expired lease is
    reported as Case-D2 instead of an unclassified hold.
    """
    deadlock = classify_deadlock(
        task_status=task_status,
        lane_status=lane_status,
        lease_state=lease_state,
        revise_evidence_digest=revise_evidence_digest,
        owner_session_id=owner_session_id,
    )
    if task_status == "in_progress" and lease_state == AUTHORITY_STATE_ACTIVE:
        return HandoffDecision(HANDOFF_CONTINUE_DEV, None)
    if task_status == "done" and lease_state == AUTHORITY_STATE_ACTIVE:
        if successor_task_status == "in_progress":
            return HandoffDecision(HANDOFF_FORMAL_HANDOFF, deadlock)
        return HandoffDecision(HANDOFF_READ_ONLY_MANAGE, deadlock)
    if task_status == "done" and lease_state != AUTHORITY_STATE_ACTIVE:
        return HandoffDecision(HANDOFF_READ_ONLY_MANAGE, None)
    return HandoffDecision(HANDOFF_DEADLOCK_SIGNAL, deadlock)


# --- CAS auto-continue (default fail-closed) ---------------------------------


def should_auto_continue_after_cas_change(
    *,
    claims: TaskLeaseClaims,
    lane: Mapping[str, Any],
    expected_version: int,
    expected_head_sha: str,
    enabled: bool = False,
) -> bool:
    """Decide whether an unchanged-identity lane version bump may be
    followed automatically.

    Default is disabled and returns False unconditionally. When the
    trusted assembler explicitly enables it, continue ONLY if: the lane
    is active, goal/session identity is unchanged, the bound worktree is
    unchanged, and HEAD is byte-identical — i.e. only the ledger version
    advanced with no candidate drift. A HEAD change is real candidate
    drift and must HOLD for a new formal Run.
    """
    if not enabled:
        return False
    if lane.get("status") != "active":
        return False
    if lane.get("goal_id") != claims.goal_id:
        return False
    if lane.get("owner_session_id") != claims.owner_session_id:
        return False
    project = next(
        (r for r in claims.resources if r.kind == "project"), None
    )
    if project is None or lane.get("worktree") != project.identity:
        return False
    if lane.get("version") == expected_version:
        return False
    return lane.get("head_sha") == expected_head_sha


# --- renewal decision (verified claims only, fail-closed) ---------------------


@dataclass(frozen=True)
class RenewalDecision:
    allowed: bool
    reason_code: str | None = None
    projected_expiry: float | None = None


def decide_lease_renewal(
    claims: TaskLeaseClaims | None,
    root_authorization: GoalAuthorization,
    *,
    now: datetime,
    requested_duration_s: int,
) -> RenewalDecision:
    """Decide a short-lease renewal from the *independently verified* claims.

    Fail-closed order: verified claims must exist (a revoked, tampered or
    otherwise failed verification yields ``None`` and can never be
    renewed); the verified window must still be open at ``now`` — an
    expired lease means a fresh Owner authorization is required, not a
    self-extension; the root authorization must be live; and the
    projected expiry is clamped to the root ``not_after`` so a renewal
    can never outlive the Owner-approved window. This decides nothing by
    itself: the actual successor lease still goes through the real Host
    issuer path.
    """
    if claims is None:
        return RenewalDecision(False, "authority_claims_missing")
    now_ts = now.timestamp()
    if now_ts >= claims.expires_at.timestamp():
        return RenewalDecision(False, "authority_lease_expired")
    try:
        _require_root_live(root_authorization, now_ts)
    except AuthorizationRejectedError as exc:
        return RenewalDecision(False, exc.reason_code)
    projected_expiry = min(
        claims.expires_at.timestamp() + max(int(requested_duration_s), 0),
        root_authorization.not_after,
    )
    if projected_expiry <= now_ts:
        return RenewalDecision(False, "renewal_window_empty")
    return RenewalDecision(True, "renewal_within_root_window", projected_expiry)


# --- rework reactivation plan (verifying → active, formal steps only) ---------

REWORK_REACTIVATION_SCHEMA = "lfl.rework-reactivation-plan/v1"

REWORK_STEP_FORMAL_LANE_UPDATE = "formal_lane_update_verifying_to_active"
REWORK_STEP_OWNER_REWORK_LEASE = "owner_lane_request_new_rework_lease"
REWORK_STEP_NARROW_REREVIEW = "narrow_rereview_of_revise_unit"


@dataclass(frozen=True)
class ReworkReactivationPlan:
    allowed: bool
    reason_code: str | None
    required_steps: tuple[str, ...]
    schema: str = REWORK_REACTIVATION_SCHEMA


def plan_rework_reactivation(
    *,
    lane_status: str,
    revise_resolved: bool,
    revise_evidence_digest: str | None,
    worktree_clean: bool,
    owner_session_id: str,
    requested_by_session_id: str,
) -> ReworkReactivationPlan:
    """Plan (never perform) the verifying→active rework reactivation.

    Fail-closed: only the lane's own owner session may request it; the
    lane must actually be parked in ``verifying``; any REVISE evidence
    must be explicitly resolved; and the worktree must be clean. The
    plan lists the ordinary formal steps — a CAS-protected lane_update,
    a fresh Owner-approved lane_request lease, and a narrow re-review
    of the revise unit — it never mutates the ledger and never grants
    write authority by itself.
    """
    def _reject(code: str) -> ReworkReactivationPlan:
        return ReworkReactivationPlan(False, code, ())

    if not owner_session_id or requested_by_session_id != owner_session_id:
        return _reject("rework_owner_session_mismatch")
    if lane_status != "verifying":
        return _reject("rework_lane_not_verifying")
    if revise_evidence_digest and not revise_resolved:
        return _reject("rework_revise_pending")
    if not worktree_clean:
        return _reject("rework_worktree_dirty")
    return ReworkReactivationPlan(
        True,
        "rework_reactivation_planned",
        (
            REWORK_STEP_FORMAL_LANE_UPDATE,
            REWORK_STEP_OWNER_REWORK_LEASE,
            REWORK_STEP_NARROW_REREVIEW,
        ),
    )


# --- real workspace-owner eligibility (dev writes) ----------------------------


@dataclass(frozen=True)
class WorkspaceOwnerVerdict:
    eligible: bool
    reason_code: str | None = None


def verify_workspace_owner_eligibility(
    *,
    lane: Mapping[str, Any],
    claims: TaskLeaseClaims,
    worktree_realpath: str,
    now: datetime,
) -> WorkspaceOwnerVerdict:
    """Check the real workspace-owner eligibility for development writes.

    Every input comes from an independently verified source: the ledger
    lane row, the Host-verified claims, and the physical ``realpath`` of
    the worktree (never a model-provided path). Fail-closed order: live
    lease window, active lane, goal/session identity, worktree realpath
    agreement, signed project resource carrying the write verb.
    """
    def _reject(code: str) -> WorkspaceOwnerVerdict:
        return WorkspaceOwnerVerdict(False, code)

    if now.timestamp() >= claims.expires_at.timestamp():
        return _reject("workspace_owner_lease_expired")
    if lane.get("status") != "active":
        return _reject("workspace_owner_lane_not_active")
    if lane.get("goal_id") != claims.goal_id:
        return _reject("workspace_owner_goal_mismatch")
    if lane.get("owner_session_id") != claims.owner_session_id:
        return _reject("workspace_owner_session_mismatch")
    lane_worktree = lane.get("worktree")
    if (
        not isinstance(lane_worktree, str)
        or not lane_worktree
        or os.path.realpath(lane_worktree) != worktree_realpath
    ):
        return _reject("workspace_owner_worktree_mismatch")
    project = next((r for r in claims.resources if r.kind == "project"), None)
    if project is None or project.identity != worktree_realpath:
        return _reject("workspace_owner_not_signed")
    if "write" not in project.verbs:
        return _reject("workspace_owner_write_verb_missing")
    return WorkspaceOwnerVerdict(True, "workspace_owner_verified")
