"""V13 candidate tests: trusted authority projection and the unified
deadlock classification (Case-D1 / Case-D2). Shadow layer only: real
Host-signed leases are constructed with the issuer's own receipts and
verified through the real runtime verifier; every negative case must
fail closed without any projection."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest
from Crypto.PublicKey import ECC
from Crypto.Signature import eddsa

from llm_loop.core.task_capabilities import (
    CapabilityRequest,
    CapabilityResource,
    TaskLeaseClaims,
)
from llm_loop.tools.task_authority import TaskAuthorityError
from llm_loop.tools.v13_shadow_authorization import DeliveryPreset, preset_actions
from llm_loop.tools.v13_trusted_projection import (
    AUTHORITY_STATE_ACTIVE,
    AUTHORITY_STATE_EXPIRED,
    AUTHORITY_STATE_REVOKED,
    AUTHORITY_STATE_UNCLASSIFIED,
    AUTHORITY_STATE_VERIFY_FAILED,
    DEADLOCK_TASK_DONE_LEASE_BOUND,
    DEADLOCK_UNCLASSIFIED,
    DEADLOCK_VERIFYING_REWORK_HOLD,
    HANDOFF_CONTINUE_DEV,
    HANDOFF_DEADLOCK_SIGNAL,
    HANDOFF_FORMAL_HANDOFF,
    HANDOFF_READ_ONLY_MANAGE,
    RECOVERY_KIND_RESUME_AFTER_TASK_DONE,
    RECOVERY_KIND_REWORK_FROM_VERIFYING,
    RECOVERY_SCHEMA,
    classify_authority_error,
    classify_deadlock,
    handoff_precheck,
    project_signed_lease,
    should_auto_continue_after_cas_change,
    verify_and_project_lease,
)
from scripts import host_task_lease_issuer as issuer  # noqa: I001

NOW = datetime(2026, 12, 6, 12, 0, 0, tzinfo=UTC)
_EXAMPLE_REVISE_DIGEST = "a" * 64


def _approval(tmp_path):
    root = tmp_path / "wt-main"
    root.mkdir()
    return {
        "schema": "lfl.task-approval/v1",
        "approval_id": "approval-12345678",
        "approved_at": NOW.isoformat(),
        "approved_by": "operator",
        "purpose": "shadow projection test",
        "goal_id": "GOAL-test",
        "task_id": "TASK-test",
        "owner_session_id": "owner-session",
        "agent_id": "agent-1",
        "lane_id": "lane-1",
        "revision": 1,
        "authority_epoch": 3,
        "ttl_seconds": 3600,
        "parent_lease_id": None,
        "resources": [
            {
                "kind": "project",
                "identity": str(root),
                "verbs": ["read", "write", "git_commit"],
            }
        ],
    }


def _request(approval):
    return CapabilityRequest(
        approval["goal_id"],
        approval["task_id"],
        approval["owner_session_id"],
        approval["agent_id"],
        approval["lane_id"],
        approval["revision"],
        "project",
        approval["resources"][0]["identity"],
        "write",
    )


def _signed(approval, lease_id="lease-12345678"):
    key = ECC.generate(curve="Ed25519")
    lease, state, returned = issuer.issue_receipts(
        approval, key, eddsa, now=NOW, lease_id=lease_id
    )
    public = key.public_key().export_key(format="PEM").encode()
    return public, lease, state, returned


# --- verified projection narrows ---------------------------------------------


def test_verified_lease_projects_active_and_narrows(tmp_path):
    approval = _approval(tmp_path)
    public, lease, state, lease_id = _signed(approval)
    auth_state, projected = verify_and_project_lease(
        public_key_pem=public,
        lease_document=lease,
        state_document=state,
        request=_request(approval),
        now=NOW,
    )
    assert auth_state.state == AUTHORITY_STATE_ACTIVE
    assert auth_state.reason_code == "authority_verified"
    assert projected is not None
    assert projected.goal_id == "GOAL-test"
    assert projected.preset == DeliveryPreset.LOCAL_DEV
    # only the signed verbs map into preset actions: read/write -> develop,
    # git_commit -> commit; no build verb -> no "test"
    assert projected.actions == frozenset({"develop", "commit"})
    assert projected.actions <= preset_actions(DeliveryPreset.LOCAL_DEV)
    assert projected.remote_targets == ()
    assert projected.deploy_targets == ()
    assert projected.allowed_workspace_roots == (
        approval["resources"][0]["identity"],
    )
    assert projected.not_after == (NOW + timedelta(seconds=3600)).timestamp()
    assert projected.revocation_epoch == 0 and projected.revoked_at is None
    assert projected.approval_id != lease_id  # derived, never copied text


def test_projection_never_exceeds_signed_verbs_even_with_full_preset(tmp_path):
    approval = _approval(tmp_path)
    public, lease, state, _ = _signed(approval)
    auth_state, projected = verify_and_project_lease(
        public_key_pem=public,
        lease_document=lease,
        state_document=state,
        request=_request(approval),
        now=NOW,
        preset=DeliveryPreset.FULL_DELIVERY,
    )
    assert auth_state.state == AUTHORITY_STATE_ACTIVE
    assert projected is not None
    # requesting a wider preset cannot widen the projection beyond the
    # signed verbs: no push/pr/deploy can appear from read/write/git_commit
    assert projected.actions == frozenset({"develop", "commit"})
    assert "push" not in projected.actions and "pr" not in projected.actions
    assert projected.remote_targets == () and projected.deploy_targets == ()


# --- negative classification (fail-closed) ------------------------------------


def test_tampered_lease_is_verify_failed_and_no_projection(tmp_path):
    approval = _approval(tmp_path)
    public, lease, state, _ = _signed(approval)
    forged_doc = json.loads(lease)
    forged_doc["payload"]["resources"][0]["verbs"].append("delete")
    forged = json.dumps(forged_doc).encode()
    auth_state, projected = verify_and_project_lease(
        public_key_pem=public,
        lease_document=forged,
        state_document=state,
        request=_request(approval),
        now=NOW,
    )
    assert auth_state.state == AUTHORITY_STATE_VERIFY_FAILED
    assert auth_state.reason_code == "authority_signature_invalid"
    assert projected is None


def test_revoked_state_classifies_revoked(tmp_path):
    approval = _approval(tmp_path)
    key = ECC.generate(curve="Ed25519")
    lease, state, _ = issuer.issue_receipts(
        approval, key, eddsa, now=NOW, lease_id="lease-12345678"
    )
    public = key.public_key().export_key(format="PEM").encode()
    revoked, ident = issuer.revoked_state(lease, key, eddsa)
    assert ident == "lease-12345678"
    auth_state, projected = verify_and_project_lease(
        public_key_pem=public,
        lease_document=lease,
        state_document=revoked,
        request=_request(approval),
        now=NOW,
    )
    assert auth_state.state == AUTHORITY_STATE_REVOKED
    assert projected is None


def test_expired_lease_classifies_expired(tmp_path):
    approval = _approval(tmp_path)
    public, lease, state, _ = _signed(approval)
    auth_state, projected = verify_and_project_lease(
        public_key_pem=public,
        lease_document=lease,
        state_document=state,
        request=_request(approval),
        now=NOW + timedelta(hours=2),
    )
    assert auth_state.state == AUTHORITY_STATE_EXPIRED
    assert auth_state.reason_code == "authority_lease_expired_or_not_yet_valid"
    assert projected is None


def test_unknown_reason_code_is_unclassified_fail_closed():
    state = classify_authority_error(TaskAuthorityError("authority_future_unknown"))
    assert state.state == AUTHORITY_STATE_UNCLASSIFIED
    assert state.reason_code == "authority_future_unknown"


def test_expired_lease_cannot_be_projected_directly(tmp_path):
    approval = _approval(tmp_path)
    public, lease, state, _ = _signed(approval)
    claims = __import__(
        "llm_loop.tools.task_authority", fromlist=["verify_signed_task_lease"]
    ).verify_signed_task_lease(public, lease, state, _request(approval), now=NOW)
    with pytest.raises(ValueError, match="projection_of_expired_lease"):
        project_signed_lease(claims, now=NOW + timedelta(hours=2))


# --- unified deadlock classification (Case-D1 / Case-D2) -----------------------


def test_case_d1_done_task_with_active_lease_yields_resume_draft():
    signal = classify_deadlock(
        task_status="done", lane_status="active", lease_state=AUTHORITY_STATE_ACTIVE,
        owner_session_id="sess-a",
    )
    assert signal.kind == DEADLOCK_TASK_DONE_LEASE_BOUND
    assert signal.recovery_intent is not None
    intent = signal.recovery_intent
    assert intent.recovery_kind == RECOVERY_KIND_RESUME_AFTER_TASK_DONE
    assert intent.prior_lease_state == AUTHORITY_STATE_ACTIVE
    assert intent.owner_session_id == "sess-a"
    # P1-3: the classify-produced draft carries NO successor yet; a RESUME
    # request may only be formed after the operator binds the real
    # in_progress successor task. Fail closed, then succeed when bound.
    import dataclasses

    import pytest

    with pytest.raises(ValueError):
        intent.to_request(requested_paths=("src/x.py",), ttl_seconds=3600)
    bound = dataclasses.replace(intent, successor_task_id="TASK-next")
    request = bound.to_request(requested_paths=("src/x.py",), ttl_seconds=3600)
    assert request["schema"] == RECOVERY_SCHEMA
    assert request["requested_paths"] == ["src/x.py"]
    assert request["successor_task_id"] == "TASK-next"


def test_case_d2_verifying_expired_with_revise_evidence_yields_rework_draft():
    signal = classify_deadlock(
        task_status="in_progress",
        lane_status="verifying",
        lease_state=AUTHORITY_STATE_EXPIRED,
        revise_evidence_digest=_EXAMPLE_REVISE_DIGEST,
        owner_session_id="sess-b",
    )
    assert signal.kind == DEADLOCK_VERIFYING_REWORK_HOLD
    intent = signal.recovery_intent
    assert intent is not None
    assert intent.recovery_kind == RECOVERY_KIND_REWORK_FROM_VERIFYING
    assert intent.evidence_digest == _EXAMPLE_REVISE_DIGEST
    assert intent.prior_lease_state == AUTHORITY_STATE_EXPIRED


def test_healthy_and_unevidenced_states_stay_unclassified():
    healthy = classify_deadlock(
        task_status="in_progress", lane_status="active",
        lease_state=AUTHORITY_STATE_ACTIVE,
    )
    assert healthy.kind == DEADLOCK_UNCLASSIFIED
    assert healthy.recovery_intent is None
    no_evidence = classify_deadlock(
        task_status="in_progress", lane_status="verifying",
        lease_state=AUTHORITY_STATE_EXPIRED,
    )
    assert no_evidence.kind == DEADLOCK_UNCLASSIFIED
    assert no_evidence.recovery_intent is None


# --- handoff precheck ----------------------------------------------------------


def test_handoff_precheck_full_state_matrix():
    running = handoff_precheck(task_status="in_progress", lease_state=AUTHORITY_STATE_ACTIVE)
    assert running.state == HANDOFF_CONTINUE_DEV and running.deadlock is None

    formal = handoff_precheck(
        task_status="done", lease_state=AUTHORITY_STATE_ACTIVE,
        successor_task_status="in_progress",
    )
    assert formal.state == HANDOFF_FORMAL_HANDOFF
    assert formal.deadlock is not None
    assert formal.deadlock.kind == DEADLOCK_TASK_DONE_LEASE_BOUND

    readonly = handoff_precheck(task_status="done", lease_state=AUTHORITY_STATE_ACTIVE)
    assert readonly.state == HANDOFF_READ_ONLY_MANAGE

    released = handoff_precheck(task_status="done", lease_state=AUTHORITY_STATE_EXPIRED)
    assert released.state == HANDOFF_READ_ONLY_MANAGE and released.deadlock is None

    rework = handoff_precheck(
        task_status="in_progress", lease_state=AUTHORITY_STATE_EXPIRED,
        lane_status="verifying", revise_evidence_digest=_EXAMPLE_REVISE_DIGEST,
    )
    assert rework.state == HANDOFF_DEADLOCK_SIGNAL
    assert rework.deadlock is not None
    assert rework.deadlock.kind == DEADLOCK_VERIFYING_REWORK_HOLD


# --- CAS auto-continue (default fail-closed) -----------------------------------


def _claims(session="sess-a", goal="GOAL-a", identity=""):
    return TaskLeaseClaims(
        lease_id="lease-x",
        goal_id=goal,
        task_id="TASK-a",
        owner_session_id=session,
        agent_id="agent-1",
        lane_id="lane-a",
        revision=1,
        expires_at=NOW + timedelta(hours=1),
        resources=(CapabilityResource("project", identity, frozenset({"write"})),),
    )


def _lane_for(identity, **overrides):
    lane = {
        "status": "active",
        "goal_id": "GOAL-a",
        "owner_session_id": "sess-a",
        "worktree": identity,
        "version": 6,
        "head_sha": "a" * 40,
    }
    lane.update(overrides)
    return lane


def test_cas_auto_continue_defaults_to_fail_closed(tmp_path):
    root = tmp_path / "wt-a"
    root.mkdir()
    assert (
        should_auto_continue_after_cas_change(
            claims=_claims(identity=str(root)), lane=_lane_for(str(root)),
            expected_version=5, expected_head_sha="a" * 40,
        )
        is False
    )


def test_cas_auto_continue_requires_same_identity_and_unchanged_head(tmp_path):
    root = tmp_path / "wt-a"
    root.mkdir()
    identity = str(root)
    lane = _lane_for(identity)
    enabled = dict(enabled=True)
    # same identity, only ledger version advanced, head identical -> allow
    assert (
        should_auto_continue_after_cas_change(
            claims=_claims(identity=identity), lane=lane,
            expected_version=5, expected_head_sha="a" * 40, **enabled,
        )
        is True
    )
    # head drift is real candidate drift -> HOLD
    assert (
        should_auto_continue_after_cas_change(
            claims=_claims(identity=identity), lane=_lane_for(identity, head_sha="b" * 40),
            expected_version=5, expected_head_sha="a" * 40, **enabled,
        )
        is False
    )
    # session identity drift -> HOLD
    assert (
        should_auto_continue_after_cas_change(
            claims=_claims(session="sess-other", identity=identity), lane=lane,
            expected_version=5, expected_head_sha="a" * 40, **enabled,
        )
        is False
    )
    # non-active lane -> HOLD
    assert (
        should_auto_continue_after_cas_change(
            claims=_claims(identity=identity), lane=_lane_for(identity, status="verifying"),
            expected_version=5, expected_head_sha="a" * 40, **enabled,
        )
        is False
    )
    # worktree drift -> HOLD
    assert (
        should_auto_continue_after_cas_change(
            claims=_claims(identity=identity + "-b"), lane=lane,
            expected_version=5, expected_head_sha="a" * 40, **enabled,
        )
        is False
    )
    # no version change -> nothing to continue
    assert (
        should_auto_continue_after_cas_change(
            claims=_claims(identity=identity), lane=lane,
            expected_version=6, expected_head_sha="a" * 40, **enabled,
        )
        is False
    )


# --- runtime wiring: observation-only probe -----------------------------------
# P1-4: activation moved from the (untrusted) LFL_V13_PROJECTION env var to a
# root-owned marker file inside the installed authority root. Tests point
# ``_MAC_AUTHORITY`` at tmp_path and create/omit the marker there.


def test_runtime_probe_is_noop_by_default(monkeypatch, tmp_path):
    from llm_loop.tools import task_runtime

    monkeypatch.setattr(task_runtime, "_MAC_AUTHORITY", tmp_path)
    assert not (tmp_path / "v13_shadow_probe_enabled").exists()
    # No activation marker: the probe is a pure no-op even for garbage input,
    # the projection module is never touched, and env vars are irrelevant.
    monkeypatch.setenv("LFL_V13_PROJECTION", "1")
    task_runtime._v13_shadow_probe(object())


def test_runtime_probe_enabled_swallows_malformed_input(monkeypatch, tmp_path):
    from llm_loop.tools import task_runtime

    monkeypatch.setattr(task_runtime, "_MAC_AUTHORITY", tmp_path)
    (tmp_path / "v13_shadow_probe_enabled").write_text("")
    # Shadow observation is fail-silent by contract: malformed claims must
    # never break the real Host-signed activation path.
    task_runtime._v13_shadow_probe(object())


def test_runtime_probe_enabled_projects_verified_claims(monkeypatch, tmp_path):
    from llm_loop.tools import task_runtime
    from llm_loop.tools.task_authority import verify_signed_task_lease

    approval = _approval(tmp_path)
    public, lease, state, _ = _signed(approval)
    claims = verify_signed_task_lease(
        public, lease, state, _request(approval), now=NOW
    )
    assert claims.goal_id == "GOAL-test"
    monkeypatch.setattr(task_runtime, "_MAC_AUTHORITY", tmp_path)
    (tmp_path / "v13_shadow_probe_enabled").write_text("")
    # Real issuer-signed claims run the full shrink-projection inside the
    # probe; the probe itself has no effect on the caller.
    task_runtime._v13_shadow_probe(claims)


# --- P1-3: full intent successor binding ---------------------------------------


def _resume_intent(**over):
    from llm_loop.tools.v13_trusted_projection import RecoveryIntent

    fields = dict(
        recovery_kind="RESUME_AFTER_TASK_DONE",
        lane_id="lane-1",
        goal_id="GOAL-g",
        task_id="TASK-done",
        owner_session_id="s1",
        prior_lease_state="expired",
        evidence_digest="a" * 64,
        note="draft",
        successor_task_id="TASK-next",
    )
    fields.update(over)
    return RecoveryIntent(**fields)


def test_resume_intent_to_request_binds_real_successor():
    request = _resume_intent().to_request(
        requested_paths=("src/x.py",), ttl_seconds=3600
    )
    assert request["schema"] == RECOVERY_SCHEMA
    assert request["successor_task_id"] == "TASK-next"
    assert request["recovery_kind"] == "RESUME_AFTER_TASK_DONE"


def test_resume_intent_without_successor_fails_closed():
    import pytest

    with pytest.raises(ValueError):
        _resume_intent(successor_task_id=None).to_request(
            requested_paths=("src/x.py",), ttl_seconds=3600
        )
    with pytest.raises(ValueError):
        _resume_intent(successor_task_id="   ").to_request(
            requested_paths=("src/x.py",), ttl_seconds=3600
        )


def test_rework_intent_rebinds_same_task_without_successor_field():
    intent = _resume_intent(
        recovery_kind="REWORK_FROM_VERIFYING", successor_task_id=None
    )
    request = intent.to_request(requested_paths=("src/x.py",), ttl_seconds=3600)
    assert "successor_task_id" not in request
    assert request["task_id"] == "TASK-done"
