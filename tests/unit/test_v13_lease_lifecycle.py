"""V13 lease lifecycle on the REAL Host issuance path.

Root authorization cap (7 days default / 30 days large task, hard ceiling),
dual-lease exclusion and no-revival. Every "should block" case asserts a NAMED
refusal code, never a generic failure. The tests drive
``scripts/host_task_lease_issuer.py`` directly with an ephemeral test key;
production issuance stays Host-signed.
"""

from __future__ import annotations

import hashlib
import json
import os
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from Crypto.PublicKey import ECC
from Crypto.Signature import eddsa

from scripts import host_task_lease_issuer as issuer

NOW = datetime(2026, 12, 15, 10, 0, tzinfo=UTC)
GOAL_ID = "GOAL-20261215-7660f060"
TASK_ID = "TASK-7660f060-001"
LANE_ID = "lane-3d5940f3"
SESSION_ID = "41fb7eb9-cc20-4b1d-a26a-7f120a971dfc"
AGENT_ID = "lane-owner"
DAY = 24 * 3600


@pytest.fixture()
def env(tmp_path, monkeypatch):
    base = tmp_path / "authority"
    for name in ("leases", "states", "bindings", "private", "roots"):
        (base / name).mkdir(parents=True)
    worktree = tmp_path / "wt"
    worktree.mkdir()
    monkeypatch.setattr(issuer, "_BASE", base)
    monkeypatch.setattr(issuer, "_ISSUER_UID", os.getuid())
    return SimpleNamespace(
        base=base,
        worktree=str(worktree.resolve()),
        key=ECC.generate(curve="Ed25519"),
        eddsa=eddsa,
    )


def _approval(env, ttl_seconds, *, at=NOW, approval_id="approval-" + "a" * 32):
    return {
        "schema": "lfl.task-approval/v1",
        "approval_id": approval_id,
        "approved_at": at.isoformat(),
        "approved_by": "local-owner-tty",
        "purpose": "v13 lease lifecycle test",
        "goal_id": GOAL_ID,
        "task_id": TASK_ID,
        "owner_session_id": SESSION_ID,
        "agent_id": AGENT_ID,
        "lane_id": LANE_ID,
        "revision": 1,
        "authority_epoch": 1,
        "ttl_seconds": ttl_seconds,
        "parent_lease_id": None,
        "resources": [
            {
                "kind": "project",
                "identity": env.worktree,
                "verbs": list(issuer._LANE_VERBS),
            }
        ],
    }


def _root_request(
    term_seconds, *, large_task=False, at=NOW, lane_id=LANE_ID, session_id=SESSION_ID
):
    request = {
        "schema": issuer._ROOT_REQUEST_SCHEMA,
        "request_id": "rootreq-" + "c" * 16,
        "created_at": at.isoformat(),
        "goal_id": GOAL_ID,
        "task_id": TASK_ID,
        "lane_id": lane_id,
        "owner_session_id": session_id,
        "agent_id": AGENT_ID,
        "term_seconds": term_seconds,
        "large_task": large_task,
    }
    raw = issuer.canonical(request) + b"\n"
    return raw, hashlib.sha256(raw).hexdigest()


def _publish_root(env, term_seconds, *, large_task=False, at=NOW, **over):
    raw, digest = _root_request(term_seconds, large_task=large_task, at=at, **over)
    return issuer._issue_root_request(
        raw,
        digest,
        env.key,
        env.eddsa,
        confirm=lambda request, fingerprint: True,
        clock=lambda: at,
    )


def _store_prior(env, *, ttl_seconds=3600, lease_id="lease-" + "b" * 32, at=NOW):
    lease_doc, state_doc, ident = issuer.issue_receipts(
        _approval(env, ttl_seconds, at=at),
        env.key,
        env.eddsa,
        now=at,
        lease_id=lease_id,
    )
    issuer._create(env.base / "leases" / f"{ident}.json", lease_doc, 0o644)
    issuer._create(env.base / "states" / f"{ident}.json", state_doc, 0o644)
    return lease_doc, state_doc, ident


def test_root_term_caps_are_seven_and_thirty_days():
    assert issuer._ROOT_DEFAULT_TERM == 7 * DAY
    assert issuer._ROOT_MAX_TERM == 30 * DAY


def test_root_request_rejects_term_above_hard_cap(env):
    with pytest.raises(issuer.IssuerHoldError, match="root_term_exceeds_hard_cap"):
        _publish_root(env, 30 * DAY + 1, large_task=True)


def test_root_request_requires_large_task_above_default_cap(env):
    with pytest.raises(issuer.IssuerHoldError, match="root_term_requires_large_task"):
        _publish_root(env, 8 * DAY)
    assert _publish_root(env, 8 * DAY, large_task=True)["decision"] == "SIGNED"


def test_root_authorize_publishes_one_signed_record(env):
    result = _publish_root(env, 3600)
    assert result["decision"] == "SIGNED"
    path = env.base / "roots" / f"{result['root_id']}.json"
    payload = issuer._verify_root_document(path.read_bytes(), env.key, env.eddsa)
    assert payload["goal_id"] == GOAL_ID
    assert payload["lane_id"] == LANE_ID
    assert issuer._utc(payload["not_after"]) == NOW + timedelta(seconds=3600)


def test_second_live_root_for_one_identity_is_rejected(env):
    _publish_root(env, 3600)
    with pytest.raises(issuer.IssuerHoldError, match="root_already_in_force"):
        _publish_root(env, 3600, at=NOW + timedelta(minutes=1))


def test_issuance_beyond_root_window_is_rejected(env):
    _publish_root(env, 1800)
    with pytest.raises(issuer.IssuerHoldError, match="root_window_exceeded"):
        issuer.issue_receipts(_approval(env, 3600), env.key, env.eddsa, now=NOW)


def test_issuance_inside_root_window_is_signed(env):
    _publish_root(env, 7200)
    lease_doc, _state_doc, _ident = issuer.issue_receipts(
        _approval(env, 3600), env.key, env.eddsa, now=NOW
    )
    lease = json.loads(lease_doc)["payload"]
    assert issuer._utc(lease["expires_at"]) == NOW + timedelta(seconds=3600)


def test_issuance_stops_after_root_expiry(env):
    _publish_root(env, 1800)
    later = NOW + timedelta(hours=2)
    with pytest.raises(issuer.IssuerHoldError, match="root_authorization_expired"):
        issuer.issue_receipts(
            _approval(env, 3600, at=later), env.key, env.eddsa, now=later
        )


def test_identity_without_root_record_keeps_legacy_issuance(env):
    lease_doc, _state_doc, _ident = issuer.issue_receipts(
        _approval(env, issuer._LANE_MAX_TTL), env.key, env.eddsa, now=NOW
    )
    lease = json.loads(lease_doc)["payload"]
    assert issuer._utc(lease["expires_at"]) == NOW + timedelta(
        seconds=issuer._LANE_MAX_TTL
    )


def test_root_record_of_another_identity_does_not_cap(env):
    _publish_root(env, 1800, lane_id="lane-other0001")
    lease_doc, _state_doc, _ident = issuer.issue_receipts(
        _approval(env, 3600), env.key, env.eddsa, now=NOW
    )
    assert json.loads(lease_doc)["payload"]["lane_id"] == LANE_ID


def test_tampered_root_record_fails_closed(env):
    result = _publish_root(env, 3600)
    path = env.base / "roots" / f"{result['root_id']}.json"
    document = json.loads(path.read_bytes())
    document["payload"]["term_seconds"] = 30 * DAY
    path.write_bytes(issuer.canonical(document))
    with pytest.raises(issuer.IssuerHoldError, match="root_signature_invalid"):
        issuer.issue_receipts(_approval(env, 60), env.key, env.eddsa, now=NOW)


def test_renewal_beyond_root_window_holds(env):
    lease_doc, state_doc, ident = _store_prior(env, ttl_seconds=3600)
    _publish_root(env, 1800)
    result = issuer.renew_lease_v13_candidate(
        lease_doc, state_doc, env.key, env.eddsa, now=NOW, ttl_seconds=3600
    )
    assert result == {"decision": "HOLD", "reason_code": "root_window_exceeded"}
    assert [p.name for p in (env.base / "leases").iterdir()] == [f"{ident}.json"]


def test_renewal_stops_after_root_expiry(env):
    lease_doc, state_doc, _ident = _store_prior(env, ttl_seconds=issuer._LANE_MAX_TTL)
    _publish_root(env, 1800)
    result = issuer.renew_lease_v13_candidate(
        lease_doc,
        state_doc,
        env.key,
        env.eddsa,
        now=NOW + timedelta(hours=2),
        ttl_seconds=1800,
    )
    assert result == {"decision": "HOLD", "reason_code": "root_authorization_expired"}


def test_renewal_inside_root_window_signs_and_leaves_one_valid_lease(env):
    _publish_root(env, 7200)
    lease_doc, state_doc, ident = _store_prior(env, ttl_seconds=3600)
    moment = NOW + timedelta(minutes=10)
    result = issuer.renew_lease_v13_candidate(
        lease_doc, state_doc, env.key, env.eddsa, now=moment, ttl_seconds=1800
    )
    assert result["decision"] == "SIGNED"
    assert result["renewed_from"] == ident
    prior_state = json.loads(
        (env.base / "states" / f"{ident}.json").read_bytes()
    )["payload"]
    assert prior_state["status"] == "revoked"
    active = issuer._active_lease_ids(SESSION_ID, moment, env.key, env.eddsa)
    assert active == {result["lease_id"]}


def test_renewal_holds_when_identity_has_a_third_valid_lease(env):
    _publish_root(env, 7200)
    lease_doc, state_doc, _ident = _store_prior(env, ttl_seconds=3600)
    _store_prior(env, ttl_seconds=3600, lease_id="lease-" + "e" * 32)
    result = issuer.renew_lease_v13_candidate(
        lease_doc, state_doc, env.key, env.eddsa, now=NOW, ttl_seconds=1800
    )
    assert result == {"decision": "HOLD", "reason_code": "issuer_identity_dual_lease"}
    assert len(list((env.base / "leases").iterdir())) == 2


def test_revoked_prior_lease_is_never_renewed(env):
    _publish_root(env, 7200)
    lease_doc, _state_doc, ident = _store_prior(env, ttl_seconds=3600)
    revoked_doc, _revoked_id = issuer.revoked_state(lease_doc, env.key, env.eddsa)
    (env.base / "states" / f"{ident}.json").write_bytes(revoked_doc)
    result = issuer.renew_lease_v13_candidate(
        lease_doc, revoked_doc, env.key, env.eddsa, now=NOW, ttl_seconds=1800
    )
    assert result == {"decision": "HOLD", "reason_code": "renewal_lease_revoked"}
