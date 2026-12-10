"""Integration: real issuer-signed lease → verified claims → renewal decision.

Chain under test (all independently verified, no self-attestation):
issuer.issue_receipts signs the lease/state documents; the trusted runtime
verifier (``verify_signed_task_lease``) yields claims; the shrink projection
turns claims into a candidate root authorization; and ``decide_lease_renewal``
fails closed on every path that would extend authority without the Owner
(expired, revoked, tampered, root-window overflow).
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta

from Crypto.PublicKey import ECC
from Crypto.Signature import eddsa

from llm_loop.core.task_capabilities import CapabilityRequest
from llm_loop.tools.task_authority import verify_signed_task_lease
from llm_loop.tools.v13_trusted_projection import (
    AUTHORITY_STATE_REVOKED,
    AUTHORITY_STATE_VERIFY_FAILED,
    decide_lease_renewal,
    project_signed_lease,
    verify_and_project_lease,
)
from scripts import host_task_lease_issuer as issuer  # noqa: I001

NOW = datetime(2026, 12, 6, 12, 0, 0, tzinfo=UTC)


def _approval(tmp_path):
    root = tmp_path / "wt-main"
    root.mkdir()
    return {
        "schema": "lfl.task-approval/v1",
        "approval_id": "approval-renew-01",
        "approved_at": NOW.isoformat(),
        "approved_by": "operator",
        "purpose": "integration lease lifecycle",
        "goal_id": "GOAL-renew",
        "task_id": "TASK-renew",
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


def _signed(approval):
    key = ECC.generate(curve="Ed25519")
    lease, state, _ = issuer.issue_receipts(
        approval, key, eddsa, now=NOW, lease_id="lease-renew-0001"
    )
    public = key.public_key().export_key(format="PEM").encode()
    return public, lease, state


def _claims_and_root(tmp_path):
    approval = _approval(tmp_path)
    public, lease, state = _signed(approval)
    claims = verify_signed_task_lease(
        public, lease, state, _request(approval), now=NOW
    )
    root = project_signed_lease(claims, now=NOW)
    return claims, root


def test_active_lease_renewal_allowed_and_clamped_to_root_window(tmp_path):
    claims, root = _claims_and_root(tmp_path)
    decision = decide_lease_renewal(
        claims, root, now=NOW, requested_duration_s=10 * 3600
    )
    assert decision.allowed is True
    assert decision.reason_code == "renewal_within_root_window"
    # A renewal may never outlive the projected root window, even when the
    # requested duration is far longer than the remaining lease.
    assert decision.projected_expiry == root.not_after
    assert decision.projected_expiry <= claims.expires_at.timestamp()


def test_active_lease_renewal_stays_inside_requested_window(tmp_path):
    claims, root = _claims_and_root(tmp_path)
    # The projected root window equals the signed expiry; widen it to prove
    # the requested window (not the clamp) is honoured when there is room.
    wider = replace(
        root, not_after=claims.expires_at.timestamp() + 7200
    )
    decision = decide_lease_renewal(
        claims, wider, now=NOW, requested_duration_s=600
    )
    assert decision.allowed is True
    assert decision.projected_expiry == (
        claims.expires_at.timestamp() + 600
    )
    # With the same wide root, an oversized request clamps to the root.
    oversized = decide_lease_renewal(
        claims, wider, now=NOW, requested_duration_s=10 * 3600
    )
    assert oversized.allowed is True
    assert oversized.projected_expiry == wider.not_after


def test_expired_verified_lease_cannot_self_renew(tmp_path):
    claims, root = _claims_and_root(tmp_path)
    # The lease verified fine at NOW but renewal time is past its expiry:
    # an expired lease means a fresh Owner authorization, not an extension.
    decision = decide_lease_renewal(
        claims, root, now=NOW + timedelta(hours=2), requested_duration_s=3600
    )
    assert decision.allowed is False
    assert decision.reason_code == "authority_lease_expired"
    assert decision.projected_expiry is None


def test_revoked_lease_yields_no_claims_and_no_renewal(tmp_path):
    approval = _approval(tmp_path)
    key = ECC.generate(curve="Ed25519")
    lease, state, _ = issuer.issue_receipts(
        approval, key, eddsa, now=NOW, lease_id="lease-renew-0002"
    )
    public = key.public_key().export_key(format="PEM").encode()
    revoked, _ident = issuer.revoked_state(lease, key, eddsa)
    auth_state, projected = verify_and_project_lease(
        public_key_pem=public,
        lease_document=lease,
        state_document=revoked,
        request=_request(approval),
        now=NOW,
    )
    assert auth_state.state == AUTHORITY_STATE_REVOKED
    assert projected is None
    decision = decide_lease_renewal(
        None, projected, now=NOW, requested_duration_s=3600
    )
    assert decision.allowed is False
    assert decision.reason_code == "authority_claims_missing"


def test_tampered_lease_yields_verify_failed_and_no_renewal(tmp_path):
    approval = _approval(tmp_path)
    public, lease, state = _signed(approval)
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
    assert projected is None
    decision = decide_lease_renewal(
        None, projected, now=NOW, requested_duration_s=3600
    )
    assert decision.allowed is False
    assert decision.reason_code == "authority_claims_missing"


def test_expired_root_authorization_rejects_renewal(tmp_path):
    claims, root = _claims_and_root(tmp_path)
    # Keep the window internally valid (issued_at < not_after) but already
    # past at renewal time: the root has expired even though the lease has.
    shrunk = replace(
        root,
        issued_at=(NOW - timedelta(hours=2)).timestamp(),
        not_after=(NOW - timedelta(minutes=1)).timestamp(),
    )
    decision = decide_lease_renewal(
        claims, shrunk, now=NOW, requested_duration_s=3600
    )
    assert decision.allowed is False
    assert decision.reason_code == "root_authorization_expired"


def test_revoked_root_authorization_rejects_renewal(tmp_path):
    claims, root = _claims_and_root(tmp_path)
    revoked_root = replace(root, revocation_epoch=1)
    decision = decide_lease_renewal(
        claims, revoked_root, now=NOW, requested_duration_s=3600
    )
    assert decision.allowed is False
    assert decision.reason_code == "root_revoked"


# --- V13 candidate renewal: real issuer → real runtime discovery ------------


def test_candidate_renewal_full_chain_is_discoverable_by_runtime(tmp_path, monkeypatch):
    """issue → renew → ``RootOwnedTaskAuthority.discover_for_session`` sees
    exactly the successor; the revoked prior lease is skipped by the real
    loader, and the successor verifies under the runtime verifier."""
    import hashlib
    import os
    from datetime import datetime as _dt

    from llm_loop.tools.task_authority import RootOwnedTaskAuthority

    real_now = _dt.now(UTC)
    root = tmp_path / "task-authority"
    for rel in ("leases", "states", "bindings", "private"):
        (root / rel).mkdir(parents=True)
    worktree = tmp_path / "wt"
    worktree.mkdir()
    key = ECC.generate(curve="Ed25519")
    pem = key.public_key().export_key(format="PEM").encode()
    monkeypatch.setattr(
        RootOwnedTaskAuthority, "_trust", lambda self: (os.getuid(), pem)
    )
    monkeypatch.setattr(issuer, "_BASE", root)
    monkeypatch.setattr(issuer, "_ISSUER_UID", os.getuid())

    session = "owner-session-int"
    prior = {
        "schema": "lfl.task-capability-lease/v1",
        "lease_id": "lease-integprior000000000000000000001",
        "goal_id": "GOAL-20261206-5f9fcaa8",
        "task_id": "TASK-5f9fcaa8-001",
        "owner_session_id": session,
        "agent_id": "lane-owner",
        "lane_id": "lane-7c2cfa52",
        "revision": 1,
        "issued_at": (real_now - timedelta(hours=1)).isoformat(),
        "expires_at": (real_now + timedelta(hours=2)).isoformat(),
        "authority_epoch": 1,
        "parent_lease_id": None,
        "resources": [
            {
                "kind": "project",
                "identity": str(worktree),
                "verbs": ["read", "write", "create", "rename", "build", "git_commit"],
            }
        ],
    }
    lease_doc, state_doc, ident = issuer._v13_sign_lease_pair(prior, key, eddsa)
    (root / "leases" / f"{ident}.json").write_bytes(lease_doc)
    (root / "states" / f"{ident}.json").write_bytes(state_doc)
    binding_dir = root / "bindings" / hashlib.sha256(session.encode()).hexdigest()
    binding_dir.mkdir()
    (binding_dir / f"{ident}.json").write_bytes(
        issuer.canonical(
            {
                "schema": "lfl.task-session-binding/v1",
                "owner_session_id": session,
                "lease_id": ident,
            }
        )
    )

    authority = RootOwnedTaskAuthority(root)
    claims_before = authority.discover_for_session(session)
    assert claims_before.lease_id == ident
    assert claims_before.revision == 1

    result = issuer.renew_lease_v13_candidate(
        lease_doc, state_doc, key, eddsa,
        now=real_now, ttl_seconds=3600,
    )
    assert result["decision"] == "SIGNED"
    assert result["idempotent"] is False

    claims_after = authority.discover_for_session(session)
    assert claims_after.lease_id == result["lease_id"]
    assert claims_after.revision == 2
    request = CapabilityRequest(
        prior["goal_id"], prior["task_id"], session, prior["agent_id"],
        prior["lane_id"], 2, "project", str(worktree), "write",
    )
    verdict = verify_signed_task_lease(
        pem,
        (root / "leases" / f"{result['lease_id']}.json").read_bytes(),
        (root / "states" / f"{result['lease_id']}.json").read_bytes(),
        request,
        now=real_now + timedelta(minutes=6),
    )
    assert verdict.revision == 2
