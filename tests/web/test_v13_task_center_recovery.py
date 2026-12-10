"""V13 wiring tests: task-center recovery projection, default OFF."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from llm_loop.introspection.goal import GoalStore
from llm_loop.introspection.task_center_projection import (
    goal_recovery_projection,
)
from llm_loop.introspection.task_store import TaskStore
from llm_loop.tools.v13_trusted_projection import (
    AUTHORITY_STATE_EXPIRED,
    DEADLOCK_UNCLASSIFIED,
    DEADLOCK_VERIFYING_REWORK_HOLD,
    RECOVERY_KIND_REWORK_FROM_VERIFYING,
)
from llm_loop.web.task_center_routes import router

# Frozen deterministic fixture values. The tracked fixture is a read-only
# sample for the TS parser; pytest normalizes these two dynamic fields and
# must never rewrite the tracked file.
FROZEN_FIXTURE_GOAL_ID = "GOAL-fixture-d2-rework-example"
FROZEN_FIXTURE_GENERATED_AT = "2026-12-08T00:00:00+08:00"


def _audit(tmp_path):
    audit = tmp_path / "audit"
    audit.mkdir(exist_ok=True)
    goal = GoalStore(audit).create("recovery case", session_id="s1")
    return audit, goal.id


def _case_d2_ledger(audit, goal_id, lane_status="verifying"):
    (audit / "lanes.jsonl").write_text(
        json.dumps({"lane_id": "lane-x", "goal_id": goal_id,
                    "status": lane_status, "owner_session_id": "s1"}) + "\n",
        encoding="utf-8")
    tasks = TaskStore(audit)
    task = tasks.create(goal_id, "impl", acceptance=["bounded edit"])
    tasks.update(goal_id, task.task_id, status="in_progress")


def test_projection_disabled_by_default(tmp_path):
    audit, goal_id = _audit(tmp_path)
    with pytest.raises(ValueError, match="recovery_projection_disabled"):
        goal_recovery_projection(audit, goal_id, allowed_session_ids={"s1"})


def test_case_d2_shape_classifies_rework_hold_with_draft(tmp_path, monkeypatch):
    audit, goal_id = _audit(tmp_path)
    _case_d2_ledger(audit, goal_id)
    monkeypatch.setattr(
        "llm_loop.introspection.task_center_projection.V13_TASK_CENTER_RECOVERY_ENABLED", True)
    result = goal_recovery_projection(
        audit, goal_id, allowed_session_ids={"s1"}, lane_id="lane-x",
        lease_state=AUTHORITY_STATE_EXPIRED, revise_evidence_digest="rev-1")
    assert result is not None
    assert result["deadlock_class"] == DEADLOCK_VERIFYING_REWORK_HOLD
    assert result["recovery"] is not None
    assert result["recovery"]["kind"] == RECOVERY_KIND_REWORK_FROM_VERIFYING
    assert result["lane_id"] == "lane-x"
    assert result["lane_status"] == "verifying"
    assert result["task_counts"].get("in_progress") == 1
    assert result["lease_state_source"] == \
        "caller_supplied_trusted_binding_not_request_payload"
    assert result["authority"] == "display_only_not_signing_or_dispatch_authority"


def test_unknown_lease_state_stays_unclassified_fail_closed(tmp_path, monkeypatch):
    audit, goal_id = _audit(tmp_path)
    _case_d2_ledger(audit, goal_id)
    monkeypatch.setattr(
        "llm_loop.introspection.task_center_projection.V13_TASK_CENTER_RECOVERY_ENABLED", True)
    result = goal_recovery_projection(
        audit, goal_id, allowed_session_ids={"s1"}, lease_state="unknown")
    assert result["deadlock_class"] == DEADLOCK_UNCLASSIFIED
    assert result["recovery"] is None


def test_invisible_goal_is_not_found(tmp_path, monkeypatch):
    audit, goal_id = _audit(tmp_path)
    monkeypatch.setattr(
        "llm_loop.introspection.task_center_projection.V13_TASK_CENTER_RECOVERY_ENABLED", True)
    assert goal_recovery_projection(audit, goal_id, allowed_session_ids={"other"}) is None


def test_missing_goal_ledger_is_not_found(tmp_path, monkeypatch):
    audit = tmp_path / "audit"
    audit.mkdir()
    monkeypatch.setattr(
        "llm_loop.introspection.task_center_projection.V13_TASK_CENTER_RECOVERY_ENABLED", True)
    assert goal_recovery_projection(audit, "GOAL-x", allowed_session_ids={"s1"}) is None


def _client(tmp_path, own_goal_id=None):
    if own_goal_id is not None:
        GoalStore(tmp_path / "audit").create("own", session_id="s1")
    store = SimpleNamespace(root=tmp_path / "sessions",
                            list_sessions=lambda **kw: [SimpleNamespace(session_id="s1")])
    app = FastAPI()
    app.state.engine = SimpleNamespace(
        session=store, workspace_root=str(tmp_path),
        settings=SimpleNamespace(data_dir=tmp_path))
    app.include_router(router)
    return TestClient(app)


def test_route_disabled_returns_503(tmp_path):
    client = _client(tmp_path, own_goal_id="seed")
    response = client.get("/api/v1/task-center/goals/G-x/recovery-projection")
    assert response.status_code == 503
    assert response.json()["detail"] == "recovery_projection_disabled"


def test_route_enabled_returns_projection(tmp_path, monkeypatch):
    client = _client(tmp_path)
    goal = GoalStore(tmp_path / "audit").create("own", session_id="s1")
    _case_d2_ledger(tmp_path / "audit", goal.id)
    monkeypatch.setattr(
        "llm_loop.introspection.task_center_projection.V13_TASK_CENTER_RECOVERY_ENABLED", True)
    response = client.get(f"/api/v1/task-center/goals/{goal.id}/recovery-projection")
    assert response.status_code == 200
    body = response.json()
    # The route supplies no trusted lease_state: the display stays
    # conservatively unclassified instead of inventing a deadlock class.
    assert body["deadlock_class"] == DEADLOCK_UNCLASSIFIED
    assert body["recovery"] is None
    assert body["authority"] == "display_only_not_signing_or_dispatch_authority"


def test_route_invalid_goal_id_returns_400(tmp_path, monkeypatch):
    client = _client(tmp_path)
    monkeypatch.setattr(
        "llm_loop.introspection.task_center_projection.V13_TASK_CENTER_RECOVERY_ENABLED", True)
    response = client.get("/api/v1/task-center/goals/bad%20id/recovery-projection")
    assert response.status_code == 400
    assert response.json()["detail"] == "invalid_goal_id"


def test_route_foreign_goal_returns_404(tmp_path, monkeypatch):
    client = _client(tmp_path)
    foreign = GoalStore(tmp_path / "audit").create("foreign", session_id="s2")
    monkeypatch.setattr(
        "llm_loop.introspection.task_center_projection.V13_TASK_CENTER_RECOVERY_ENABLED", True)
    response = client.get(f"/api/v1/task-center/goals/{foreign.id}/recovery-projection")
    assert response.status_code == 404


def test_python_payload_matches_frozen_ts_contract_fixture(tmp_path, monkeypatch):
    """P1-5 cross-boundary: assert the live projection against the frozen fixture.

    The tracked fixture is a read-only deterministic sample for the TS
    parser (frozen goal id and timestamp). Pytest must never rewrite it:
    the live payload is fully asserted here, its dynamic fields are
    normalized to the frozen constants, everything else must be deep-equal
    to the committed fixture, and the raw copy goes to tmp_path only.
    Repeated runs therefore leave ``git status`` unchanged.
    """
    audit, goal_id = _audit(tmp_path)
    _case_d2_ledger(audit, goal_id)
    monkeypatch.setattr(
        "llm_loop.introspection.task_center_projection.V13_TASK_CENTER_RECOVERY_ENABLED", True)
    result = goal_recovery_projection(
        audit, goal_id, allowed_session_ids={"s1"}, lane_id="lane-x",
        lease_state=AUTHORITY_STATE_EXPIRED, revise_evidence_digest="rev-1")
    assert result is not None
    for field in (
        "goal_id", "lane_id", "lane_status", "task_counts", "deadlock_class",
        "recovery", "lease_state_source", "authority", "generated_at",
    ):
        assert field in result
    assert result["goal_id"] == goal_id
    assert isinstance(result["generated_at"], str) and result["generated_at"]
    assert result["recovery"] is not None
    assert isinstance(result["recovery"]["note"], str) and result["recovery"]["note"]
    tmp_copy = tmp_path / "v13_recovery_projection_payload.json"
    tmp_copy.write_text(
        json.dumps(result, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    fixture_path = (
        Path(__file__).resolve().parents[1]
        / "fixtures" / "v13_recovery_projection_payload.json"
    )
    normalized = dict(result)
    normalized["goal_id"] = FROZEN_FIXTURE_GOAL_ID
    normalized["generated_at"] = FROZEN_FIXTURE_GENERATED_AT
    assert normalized == json.loads(fixture_path.read_text(encoding="utf-8"))
