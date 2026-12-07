"""V13 P0-4 shadow push-preflight contract (candidate, default OFF).

Pure classification and checklist helpers for the approved design §7.2 push
discipline: exact target authorization, non-force ancestry check, deterministic
pending-set binding, first-push full-history scan, secrets scan and required
receipt closure. This is a candidate module:

- it never runs git itself: ancestry and head facts must come from the
  caller's real, trusted git queries (never model-declared);
- it never touches a remote and never relaxes the live pre-push gate;
- V13_PUSH_PREFLIGHT_ENABLED stays False until the trusted Host installation
  enables V13; see DESIGN-20261206-LFL-V13 §13.1(3).
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

#: Default-OFF. Any future wiring must keep this False until the trusted
#: Host installation enables V13; see DESIGN-20261206-LFL-V13 §13.1(3).
V13_PUSH_PREFLIGHT_ENABLED = False

UPDATE_FAST_FORWARD = "fast_forward"
UPDATE_UP_TO_DATE = "up_to_date"
UPDATE_NON_FF = "non_fast_forward_hold"
UPDATE_FORCE_REJECTED = "force_rejected"
UPDATE_DELETE_REJECTED = "ref_delete_rejected"


@dataclass(frozen=True)
class UpdateClassification:
    kind: str
    allowed: bool
    reason_code: str | None


def classify_update(
    *,
    local_head: str,
    remote_head: str,
    ancestry_is_fast_forward: bool,
    force: bool = False,
    delete_ref: bool = False,
) -> UpdateClassification:
    """Classify one push of ``local_head`` onto ``remote_head``.

    ``ancestry_is_fast_forward`` is a trusted caller fact — the real
    ``git merge-base --is-ancestor remote_head local_head`` outcome. Force
    pushes and ref deletions are rejected by contract, never classified as
    allowed updates.
    """
    if delete_ref:
        return UpdateClassification(UPDATE_DELETE_REJECTED, False, "push_ref_delete_rejected")
    if force:
        return UpdateClassification(UPDATE_FORCE_REJECTED, False, "push_force_rejected")
    if not local_head or not remote_head:
        return UpdateClassification(UPDATE_NON_FF, False, "push_head_missing")
    if local_head == remote_head:
        return UpdateClassification(UPDATE_UP_TO_DATE, False, "push_up_to_date")
    if ancestry_is_fast_forward:
        return UpdateClassification(UPDATE_FAST_FORWARD, True, None)
    return UpdateClassification(UPDATE_NON_FF, False, "push_non_fast_forward")


@dataclass(frozen=True)
class PendingSetBinding:
    commit_ids: tuple[str, ...]
    commit_count: int
    binding_digest: str
    first_push: bool


def bind_pending_set(commit_ids, *, first_push: bool) -> PendingSetBinding:
    """Bind the exact pending commit set deterministically.

    The binding is order-independent (sorted, deduplicated): two callers that
    observe the same pending set compute the same digest, so a later
    pre-flight or post-push reconciliation can compare bindings instead of
    trusting prose.
    """
    normalized = tuple(sorted({str(c).strip() for c in commit_ids if str(c).strip()}))
    digest = hashlib.sha256("\n".join(normalized).encode("utf-8")).hexdigest()
    return PendingSetBinding(normalized, len(normalized), digest, bool(first_push))


@dataclass(frozen=True)
class PushPreflightVerdict:
    allowed: bool
    reason_code: str | None
    required_actions: tuple[str, ...]


def push_preflight_checklist(
    *,
    target_identity: str,
    authorized_targets,
    pending_set: PendingSetBinding,
    ancestry_is_fast_forward: bool,
    history_scan_passed: bool | None,
    secrets_scan_passed: bool,
    receipts_closed: bool,
) -> PushPreflightVerdict:
    """Evaluate the §7.2 minimum checks; any miss is a HOLD with a stable code.

    Order is deterministic: target authorization, pending set, ancestry,
    first-push history scan, secrets scan, receipt closure. A first push whose
    full-history scan has not demonstrably passed is held until it does; a
    passed scan stays listed in ``required_actions`` as the evidence binding.
    """
    required: list[str] = []
    if target_identity not in set(authorized_targets):
        return PushPreflightVerdict(False, "push_target_not_authorized", ())
    if not pending_set.commit_ids:
        return PushPreflightVerdict(False, "push_pending_set_empty", ())
    if not ancestry_is_fast_forward:
        return PushPreflightVerdict(False, "push_non_fast_forward", ())
    if pending_set.first_push and history_scan_passed is not True:
        return PushPreflightVerdict(
            False, "push_full_history_scan_required", ("full_history_scan",)
        )
    if not secrets_scan_passed:
        return PushPreflightVerdict(False, "push_secrets_scan_failed", ())
    if not receipts_closed:
        return PushPreflightVerdict(False, "push_required_receipts_missing", ())
    if pending_set.first_push:
        required.append("full_history_scan")
    return PushPreflightVerdict(True, None, tuple(required))


__all__ = [
    "V13_PUSH_PREFLIGHT_ENABLED",
    "UPDATE_FAST_FORWARD",
    "UPDATE_UP_TO_DATE",
    "UPDATE_NON_FF",
    "UPDATE_FORCE_REJECTED",
    "UPDATE_DELETE_REJECTED",
    "UpdateClassification",
    "classify_update",
    "PendingSetBinding",
    "bind_pending_set",
    "PushPreflightVerdict",
    "push_preflight_checklist",
]
