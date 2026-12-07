"""V13 P0-4 CI reconciliation contract (candidate, default OFF).

Pure reconciliation of one CI observation against the exact expected
ref/commit. Pending, unknown, success and failure map to distinct auditable
decisions; identity defects fail closed. This module never imports the job
registry, never dispatches or retries CI, and is not wired into any gate —
enabling it later still requires the ordinary trusted Host delivery path
(DESIGN-20261206-LFL-V13 §13.1).
"""

from __future__ import annotations

from dataclasses import dataclass

#: Default-OFF. Any future wiring must keep this False until the trusted
#: Host installation enables V13; see DESIGN-20261206-LFL-V13 §13.1(3).
V13_CI_RECONCILIATION_ENABLED = False

_KNOWN_STATES = frozenset({"pending", "success", "failure", "unknown"})


@dataclass(frozen=True)
class CiObservation:
    """One CI observation bound to exact object identity.

    ``run_id``/``job_id``/``operation_id`` come only from trusted registries,
    never from model parameters or untrusted webhooks.
    """

    run_id: str
    job_id: str
    observed_ref: str
    observed_commit: str | None
    state: str  # pending | success | failure | unknown
    operation_id: str


@dataclass(frozen=True)
class CiReconciliation:
    """One deterministic reconciliation; never re-dispatches by itself."""

    decision: str
    reason_code: str | None = None
    resume_handle: str | None = None  # poll this handle; never blind-retry


def reconcile_ci_observation(
    observation: CiObservation, *, expected_ref: str, expected_commit: str,
) -> CiReconciliation:
    """Reconcile one observation; identical input always yields one decision."""

    def _r(decision: str, reason: str | None = None, handle: str | None = None):
        return CiReconciliation(decision, reason, handle)

    if not expected_ref or not expected_commit:
        return _r("fail_closed", "ci_expectation_malformed")
    if (
        not observation.run_id
        or not observation.job_id
        or not observation.operation_id
    ):
        return _r("fail_closed", "ci_identity_malformed")
    if observation.observed_ref != expected_ref:
        return _r("fail_closed", "ci_ref_mismatch")
    if observation.state not in _KNOWN_STATES:
        return _r("fail_closed", "ci_state_unclassified")
    if observation.state == "pending":
        return _r("continue_waiting", None, observation.job_id)
    if observation.state == "unknown":
        # Timeout/disconnect is not failure: reconcile the original operation
        # first (T16); a blind retry may double-dispatch side effects.
        return _r("reconcile_before_retry", "ci_result_unknown", observation.operation_id)
    if observation.state == "failure":
        return _r("failed_keep_evidence", "ci_failed", observation.job_id)
    # success branch
    if not observation.observed_commit:
        return _r("fail_closed", "ci_result_incomplete")
    if observation.observed_commit == expected_commit:
        return _r("confirmed", None, observation.operation_id)
    return _r("candidate_drift", "ci_commit_mismatch", observation.operation_id)
