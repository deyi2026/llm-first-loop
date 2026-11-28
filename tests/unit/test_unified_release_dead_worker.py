"""Gen464: recover a successful physical all restart without replay."""
from __future__ import annotations

import dataclasses
import json
from datetime import datetime, timedelta

import pytest

from llm_loop.runtime import service_control as sc
from llm_loop.runtime import unified_release as ur


@pytest.fixture
def dead_phase1(tmp_path, monkeypatch):
    store = sc.ManagedServiceDeploymentStore(tmp_path / "data")
    dep = sc.ManagedServiceDeployment(
        schema=sc._DEPLOYMENT_SCHEMA, deployment_id="deploy-recovery", generation=1,
        git_head="a" * 40, code_root=str(tmp_path), runtime_root=str(tmp_path),
        webui_artifact_sha256="b" * 64,
    )
    store.compare_and_swap(dep, expected_generation=0)
    action = store.accept_restart(
        target="all", expected_generation=1, requester_session_id="test",
        origin="unified-release:release-test:phase1",
    )
    began = datetime.now().astimezone() - timedelta(seconds=30)
    action = dataclasses.replace(action, status="running", worker_pid=12345, updated_at=began.isoformat())
    with store.lease():
        store._write_action_unlocked(action)
    manifests = {
        name: {"pid": 200 + i, "git_head": dep.git_head, "started_at": began.isoformat()}
        for i, name in enumerate(("web", "feishu", "learning"))
    }
    receipt = {
        "ts": datetime.now().astimezone().isoformat(), "action_id": action.action_id,
        "action": "all", "authority": "service_control", "authoritative": True,
        "rc": 0, "stage_fact": "started", "git_head_full": dep.git_head,
        **{name + "_pid": row["pid"] for name, row in manifests.items()},
    }
    path = tmp_path / "data" / "restart-receipt.json"
    path.write_text(json.dumps(receipt))
    monkeypatch.setattr(sc, "_pid_dead", lambda pid: pid == 12345)
    monkeypatch.setattr(sc, "_pid_alive", lambda pid: pid in {200, 201, 202})
    monkeypatch.setattr(sc, "_binding_problems_structured", lambda *a, **kw: [])
    monkeypatch.setattr(sc, "_read_runtime_manifest", lambda store, name: manifests.get(name))
    monkeypatch.setattr(sc, "spawn_service_control_worker", lambda *a: pytest.fail("physical replay"))
    return store, dep, action, receipt, path, manifests


def test_dead_phase1_exact_receipt_recovers_once(dead_phase1):
    store, dep, action, _, _, _ = dead_phase1
    result = ur._await_action(store, dep, action.action_id, timeout_s=1, poll_s=0)
    assert result.status == "succeeded"
    assert result.verify_verdict == "confirmed_ok"
    assert "dead worker recovered" in result.detail
    assert not store.barriers.snapshot()
    assert ur._await_action(store, dep, action.action_id, timeout_s=1, poll_s=0) == result
    assert len(sc.read_all_actions(store)) == 1


@pytest.mark.parametrize(("field", "value"), [
    ("action_id", "other"), ("action", "web"), ("authority", "direct-non-authoritative"),
    ("authoritative", False), ("rc", 1), ("rc", False), ("stage_fact", "not_started"),
    ("git_head_full", "b" * 40), ("learning_pid", 999),
    ("ts", "2000-01-01T00:00:00+00:00"),
])
def test_wrong_receipt_stays_closed(dead_phase1, field, value):
    store, dep, action, receipt, path, _ = dead_phase1
    receipt[field] = value
    path.write_text(json.dumps(receipt))
    assert not ur._reconcile_dead_phase1(store, dep, action)
    assert store.read_action(action.action_id) == action
    assert len(store.barriers.snapshot()) == 4


def test_missing_receipt_stays_closed(dead_phase1):
    store, dep, action, _, path, _ = dead_phase1
    path.unlink()
    assert not ur._reconcile_dead_phase1(store, dep, action)
    assert len(store.barriers.snapshot()) == 4


def test_alive_worker_not_reconciled(dead_phase1, monkeypatch):
    store, dep, action, _, _, _ = dead_phase1
    monkeypatch.setattr(sc, "_pid_dead", lambda pid: False)
    assert not ur._reconcile_dead_phase1(store, dep, action)
    assert store.read_action(action.action_id) == action


def test_incomplete_manifest_not_reconciled(dead_phase1):
    store, dep, action, _, _, manifests = dead_phase1
    del manifests["learning"]
    assert not ur._reconcile_dead_phase1(store, dep, action)
    assert len(store.barriers.snapshot()) == 4


def test_failed_binding_not_reconciled(dead_phase1, monkeypatch):
    store, dep, action, _, _, _ = dead_phase1
    monkeypatch.setattr(sc, "_binding_problems_structured", lambda *a, **kw: ["mismatch"])
    assert not ur._reconcile_dead_phase1(store, dep, action)
    assert len(store.barriers.snapshot()) == 4


def test_concurrent_action_change_not_overwritten(dead_phase1, monkeypatch):
    store, dep, action, _, _, _ = dead_phase1
    original = sc._verify_restart_targets

    def verify(*args):
        result = original(*args)
        store.update_action(action.action_id, status="verify_evidence_ready")
        return result

    monkeypatch.setattr(sc, "_verify_restart_targets", verify)
    assert not ur._reconcile_dead_phase1(store, dep, action)
    assert store.read_action(action.action_id).status == "verify_evidence_ready"
    assert len(store.barriers.snapshot()) == 4
