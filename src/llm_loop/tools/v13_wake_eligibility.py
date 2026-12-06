"""V13 P0-5 wake eligibility shadow contract (candidate, default OFF).

Pure evaluation of whether a scheduled ``task_once``/standing wake may be
honoured for a Host-signed task Run. This is a V13 candidate module:

- it never imports the live scheduler and is not wired into any dispatch path;
- it never relaxes the existing R7/permission admission checks;
- it grants nothing by itself: enabling it later still requires the ordinary
  trusted Host delivery path (design §13.1: shadow first, real signature).

Contract: a wake request may only be honoured when the exact signed lease
still binds the same session, goal, task and a *task-isolated* workspace,
the lease revision matches the one persisted at entry creation, and the
lease is unrevoked and unexpired at evaluation time. Service runtimes
(web/feishu/... deployment roots) are a different workspace kind and are
never eligible for task standing wakes under this contract.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime

#: Default-OFF. Any future wiring must keep this False until the trusted
#: Host installation enables V13; see DESIGN-20261206-LFL-V13 §13.1(3).
V13_WAKE_ELIGIBILITY_ENABLED = False

#: Workspace kinds that belong to live services / deployment roots.
SERVICE_WORKSPACE_KINDS = frozenset({"service", "runtime_root", "deployment"})

#: Workspace kinds that belong to an isolated task worktree.
TASK_WORKSPACE_KINDS = frozenset({"task_isolated"})

WAKE_KINDS = frozenset({"task_once", "standing"})


@dataclass(frozen=True)
class WakeEligibilityRequest:
    """One wake claim plus the facts observed from trusted sources.

    The ``signed_*`` fields come only from the verified lease document
    (never from the wake payload or model parameters). The wake-side
    ``session_id``/``goal_id``/``task_id``/``worktree`` are the claim the
    scheduler would act on; both sides must agree exactly.
    """

    session_id: str
    goal_id: str
    task_id: str
    worktree: str
    wake_kind: str
    signed_lease_present: bool
    signed_owner_session_id: str | None
    signed_goal_id: str | None
    signed_task_id: str | None
    signed_worktrees: tuple[str, ...] = ()
    lease_not_after: datetime | None = None
    lease_revoked: bool = False
    workspace_kind: str = "task_isolated"
    signed_lease_revision: int | None = None
    entry_revision: int | None = None


@dataclass(frozen=True)
class WakeEligibilityVerdict:
    eligible: bool
    reason_code: str | None = None


def classify_workspace_kind(workspace_kind: str) -> str:
    """Deterministic split between service and task-isolated workspaces.

    Returns ``"service"``, ``"task_isolated"`` or ``"unknown"``. Unknown is
    a fail-closed answer: callers must treat it as not task-isolated.
    """
    if workspace_kind in SERVICE_WORKSPACE_KINDS:
        return "service"
    if workspace_kind in TASK_WORKSPACE_KINDS:
        return "task_isolated"
    return "unknown"


def _canonical_worktree(path: str) -> str | None:
    if not path or not os.path.isabs(path):
        return None
    try:
        resolved = os.path.realpath(path)
    except (OSError, ValueError):
        return None
    return resolved or None


def evaluate_wake_eligibility(
    request: WakeEligibilityRequest, *, now: datetime
) -> WakeEligibilityVerdict:
    """Decide one wake request; never mutates state and never signs anything.

    Order is deterministic: shape, signature, workspace kind, owner, goal,
    task, worktree, expiry, revocation. Any failure is a rejection with a
    stable reason code; only a full pass is ``eligible``.
    """
    def _reject(code: str) -> WakeEligibilityVerdict:
        return WakeEligibilityVerdict(False, code)

    if (
        not request.session_id
        or not request.goal_id
        or request.wake_kind not in WAKE_KINDS
    ):
        return _reject("wake_request_malformed")
    if not request.signed_lease_present:
        return _reject("wake_signature_missing")
    if classify_workspace_kind(request.workspace_kind) != "task_isolated":
        return _reject("wake_workspace_not_task_isolated")
    if request.signed_owner_session_id != request.session_id:
        return _reject("wake_owner_mismatch")
    if request.signed_goal_id != request.goal_id:
        return _reject("wake_goal_mismatch")
    # Task identity must come from the persisted schedule entry (bound at
    # creation time). Echoing the signed lease's own task id back as proof
    # is self-attestation and proves nothing: a stale entry must not ride a
    # fresh lease of the same goal, and a same-goal new task must not consume
    # an old entry. Legacy rows without a persisted binding fail closed.
    if not request.task_id:
        return _reject("wake_task_binding_missing")
    if request.signed_task_id != request.task_id:
        return _reject("wake_task_binding_mismatch")
    # Lease revision binding: an entry created under revision N must never
    # ride a different revision of the lease — a re-signed lease is a new
    # authorization, not an extension of the old one. Legacy rows without a
    # persisted revision fail closed (same precedent as the task binding).
    if request.signed_lease_revision is None or request.entry_revision is None:
        return _reject("wake_revision_binding_missing")
    if request.signed_lease_revision != request.entry_revision:
        return _reject("wake_revision_binding_mismatch")
    claimed = _canonical_worktree(request.worktree)
    if claimed is None:
        return _reject("wake_worktree_malformed")
    signed = {_canonical_worktree(item) for item in request.signed_worktrees}
    signed.discard(None)
    if claimed not in signed:
        return _reject("wake_worktree_mismatch")
    if request.lease_not_after is None or now >= request.lease_not_after:
        return _reject("wake_lease_expired")
    if request.lease_revoked:
        return _reject("wake_lease_revoked")
    return WakeEligibilityVerdict(True, None)


__all__ = [
    "V13_WAKE_ELIGIBILITY_ENABLED",
    "SERVICE_WORKSPACE_KINDS",
    "TASK_WORKSPACE_KINDS",
    "WAKE_KINDS",
    "WakeEligibilityRequest",
    "WakeEligibilityVerdict",
    "classify_workspace_kind",
    "evaluate_wake_eligibility",
]
