"""V13 P0-4 CI reconciliation contract: positive and negative cases."""

from __future__ import annotations

from llm_loop.tools.v13_ci_reconciliation import (
    CiObservation,
    reconcile_ci_observation,
)

_RUN = "run-1"
_JOB = "job-1"
_OP = "op-1"
_REF = "refs/heads/main"
_COMMIT = "a" * 40


def _obs(**overrides):
    base = dict(
        run_id=_RUN, job_id=_JOB, observed_ref=_REF,
        observed_commit=_COMMIT, state="success", operation_id=_OP,
    )
    base.update(overrides)
    return CiObservation(**base)


def test_pending_waits_on_original_job_handle():
    r = reconcile_ci_observation(_obs(state="pending", observed_commit=None),
                                 expected_ref=_REF, expected_commit=_COMMIT)
    assert r.decision == "continue_waiting"
    assert r.resume_handle == _JOB


def test_unknown_requires_reconciling_original_operation_first():
    r = reconcile_ci_observation(_obs(state="unknown", observed_commit=None),
                                 expected_ref=_REF, expected_commit=_COMMIT)
    assert r.decision == "reconcile_before_retry"
    assert r.reason_code == "ci_result_unknown"
    assert r.resume_handle == _OP


def test_success_with_matching_commit_confirms():
    r = reconcile_ci_observation(_obs(), expected_ref=_REF, expected_commit=_COMMIT)
    assert r.decision == "confirmed"
    assert r.resume_handle == _OP


def test_success_with_foreign_commit_is_candidate_drift():
    r = reconcile_ci_observation(_obs(observed_commit="b" * 40),
                                 expected_ref=_REF, expected_commit=_COMMIT)
    assert r.decision == "candidate_drift"
    assert r.reason_code == "ci_commit_mismatch"


def test_success_without_commit_fails_closed():
    r = reconcile_ci_observation(_obs(observed_commit=None),
                                 expected_ref=_REF, expected_commit=_COMMIT)
    assert r.decision == "fail_closed"
    assert r.reason_code == "ci_result_incomplete"


def test_failure_keeps_real_red_and_handle():
    r = reconcile_ci_observation(_obs(state="failure", observed_commit=None),
                                 expected_ref=_REF, expected_commit=_COMMIT)
    assert r.decision == "failed_keep_evidence"
    assert r.reason_code == "ci_failed"
    assert r.resume_handle == _JOB


def test_identity_defects_fail_closed():
    for kwargs in (
        {"run_id": ""}, {"job_id": ""}, {"operation_id": ""},
    ):
        r = reconcile_ci_observation(_obs(**kwargs), expected_ref=_REF,
                                     expected_commit=_COMMIT)
        assert r.decision == "fail_closed"
        assert r.reason_code == "ci_identity_malformed"


def test_wrong_ref_or_unknown_state_or_bad_expectation_fail_closed():
    r = reconcile_ci_observation(_obs(observed_ref="refs/heads/other"),
                                 expected_ref=_REF, expected_commit=_COMMIT)
    assert (r.decision, r.reason_code) == ("fail_closed", "ci_ref_mismatch")
    r = reconcile_ci_observation(_obs(state="weird"), expected_ref=_REF,
                                 expected_commit=_COMMIT)
    assert (r.decision, r.reason_code) == ("fail_closed", "ci_state_unclassified")
    r = reconcile_ci_observation(_obs(), expected_ref="", expected_commit=_COMMIT)
    assert (r.decision, r.reason_code) == ("fail_closed", "ci_expectation_malformed")
    r = reconcile_ci_observation(_obs(), expected_ref=_REF, expected_commit="")
    assert (r.decision, r.reason_code) == ("fail_closed", "ci_expectation_malformed")
