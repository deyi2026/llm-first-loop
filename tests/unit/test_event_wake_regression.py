"""M1 event-wake durable authority and actual admission regressions.

All schedule data, ingress fixtures and authority keys are synthetic and scoped
to pytest's tmp_path. No provider call, production ledger or service mutation.

"""
from __future__ import annotations

import time

from llm_loop.core import scheduler
from llm_loop.core.scheduler import ScheduleStore
from llm_loop.core.trace_leak.ingress_token import delegate_ingress, issue_ingress


def _event_store(tmp_path, monkeypatch):
    store = ScheduleStore(tmp_path / "schedule.json")
    monkeypatch.setitem(
        scheduler._EVENT_PREDICATES, "job_terminal",
        lambda ref: ref == "synthetic-job",
    )
    grant = delegate_ingress(issue_ingress("web"), entry="schedule_wake")
    sid = store.add(
        "synthetic event regression", after=3600, wake=True,
        session_id="synthetic-session", wake_grant=grant,
        event_predicate="job_terminal", predicate_ref="synthetic-job",
    )
    assert store.authority_state(sid) == "pending"
    return store, sid


def test_event_reference_is_bound_to_durable_authority(tmp_path, monkeypatch):
    store, _sid = _event_store(tmp_path, monkeypatch)
    row = store.list()[0]
    for changed in (
        dict(row, predicate_ref="other-job"),
        dict(row, event_predicate="action_settled"),
        dict(row, event_predicate="action_settled", predicate_ref="other-action"),
    ):
        assert store._authority.state(changed) == "invalid"


def test_early_event_can_admit_exactly_one_run(tmp_path, monkeypatch):
    store, sid = _event_store(tmp_path, monkeypatch)
    claimed = store.claim_due("synthetic-owner")
    assert [entry.sid for entry in claimed] == [sid]
    assert claimed[0].event_won == "event"
    assert claimed[0].scheduled_trigger_at > time.time()
    # This is the real durable admission boundary, not just claim or UI state.
    store.note_wake_started(sid, owner="synthetic-owner")
    assert store.authority_state(sid) == "started"
    store.mark_triggered(sid, owner="synthetic-owner")
    assert store.claim_due("another-owner") == []


def test_event_claim_can_recover_before_original_timeout(tmp_path, monkeypatch):
    store, sid = _event_store(tmp_path, monkeypatch)
    now = time.time()
    claimed = store.claim_due("first-owner", now=now, lease_s=1)
    assert [entry.sid for entry in claimed] == [sid]
    # Simulate expiry before admission. The event is still terminal, and no
    # authority has been consumed. Recovery must not wait an additional hour.
    assert store.authority_state(sid) == "pending"
    reclaimed = store.claim_due("second-owner", now=now + 2)
    assert [entry.sid for entry in reclaimed] == [sid]
    assert reclaimed[0].event_won == "event"


def test_ordinary_timed_wake_remains_admissible(tmp_path):
    store = ScheduleStore(tmp_path / "schedule.json")
    grant = delegate_ingress(issue_ingress("web"), entry="schedule_wake")
    sid = store.add(
        "synthetic timed regression", after=0, wake=True,
        session_id="synthetic-session", wake_grant=grant,
    )
    assert store.authority_state(sid) == "pending"
    assert [entry.sid for entry in store.claim_due("owner")] == [sid]
    store.note_wake_started(sid, owner="owner")
    assert store.authority_state(sid) == "started"
    store.mark_triggered(sid, owner="owner")
    assert store.claim_due("another-owner") == []


def test_legacy_event_cannot_be_silently_upgraded(tmp_path, monkeypatch):
    from llm_loop.core.trace_leak.wake_authority import _scope

    store, sid = _event_store(tmp_path, monkeypatch)
    row = store.list()[0]
    # Construct the exact pre-event-binding signature in the isolated fixture.
    with store._authority._locked():
        records = store._authority._read()
        record = records[sid]
        record["scope"] = _scope(row, bind_event=False)
        for key in ("event_predicate", "predicate_ref", "armed", "event_won", "event_fired_at"):
            record["projection"].pop(key, None)
        record["signature"] = store._authority._sign(record, store._authority._key())
        store._authority._write(records)
    assert store.authority_state(sid) == "pending"
    assert not store._authority.event_bound(row)
    assert store.claim_due("early-owner") == []
    assert store._authority.issue(row, store.wake_grant(sid))
    assert not store._authority.event_bound(row)
    # The original signed timeout remains usable, without authorizing an event.
    monkeypatch.setattr(scheduler.time, "time", lambda: row["scheduled_trigger_at"] + 1)
    assert [entry.sid for entry in store.claim_due("timer-owner")] == [sid]
    store.note_wake_started(sid, owner="timer-owner")
    assert store.authority_state(sid) == "started"


def test_event_fact_rechecked_before_actual_admission(tmp_path, monkeypatch):
    import pytest

    store, sid = _event_store(tmp_path, monkeypatch)
    assert [entry.sid for entry in store.claim_due("owner")] == [sid]
    monkeypatch.setitem(scheduler._EVENT_PREDICATES, "job_terminal", lambda ref: False)
    with pytest.raises(ValueError):
        store.note_wake_started(sid, owner="owner")
    assert store.authority_state(sid) == "pending"


def test_event_retry_respects_existing_backoff(tmp_path, monkeypatch):
    store, sid = _event_store(tmp_path, monkeypatch)
    assert [entry.sid for entry in store.claim_due("owner")] == [sid]
    result = store.defer_wake_retry(sid, owner="owner", reason="session_busy")
    assert result.present and not result.exhausted
    row = store.list()[0]
    assert store.claim_due("retry-owner", now=row["trigger_at"] - 1) == []
    assert [entry.sid for entry in store.claim_due("retry-owner", now=row["trigger_at"] + 1)] == [sid]


def test_signed_event_reference_survives_old_writer(tmp_path, monkeypatch):
    import json

    store, sid = _event_store(tmp_path, monkeypatch)
    path = tmp_path / "schedule.json"
    rows = json.loads(path.read_text())
    for name in ("event_predicate", "predicate_ref", "armed"):
        rows[0].pop(name, None)
    path.write_text(json.dumps(rows))
    store.clear_wake_grant(sid)
    restarted = ScheduleStore(path)
    row = restarted.list()[0]
    assert row["event_predicate"] == "job_terminal"
    assert row["predicate_ref"] == "synthetic-job"
    assert restarted._authority.event_bound(row)
    assert [entry.sid for entry in restarted.claim_due("recovered")] == [sid]
    restarted.note_wake_started(sid, owner="recovered")
    assert restarted.authority_state(sid) == "started"


def test_action_settled_drives_actual_delivery_callback(tmp_path, monkeypatch):
    import dataclasses
    import json

    from llm_loop.core.schedule_delivery import ScheduleWakeDelivery
    from llm_loop.factory import _register_runtime_event_predicates
    from llm_loop.runtime.service_control import ManagedServiceDeploymentStore, ServiceControlAction

    # Preserve process-global predicate registry across factory tests.
    monkeypatch.setattr(scheduler, "_EVENT_PREDICATES", dict(scheduler._EVENT_PREDICATES))
    _register_runtime_event_predicates(tmp_path)
    actions = ManagedServiceDeploymentStore(tmp_path)
    action = ServiceControlAction(
        schema="service-control-action/v1", action_id="synthetic-action",
        action="restart", target="web", deployment_id="synthetic-deployment",
        deployment_generation=1, requester_session_id="synthetic-session",
        status="running", created_at="2026-12-03T00:00:00+08:00",
        updated_at="2026-12-03T00:00:00+08:00",
    )
    path = actions.action_path(action.action_id)
    path.parent.mkdir(parents=True)
    def write_action(value):
        path.write_text(json.dumps(value.to_dict()))
    write_action(action)
    predicate = scheduler._EVENT_PREDICATES["action_settled"]
    assert not predicate(action.action_id)
    assert not predicate("missing-action")
    assert not predicate("../invalid")
    path.write_text("{invalid")
    assert not predicate(action.action_id)
    write_action(dataclasses.replace(action, action_id="other-action", status="succeeded"))
    assert not predicate(action.action_id)
    for status in ("accepted", "waiting_for_idle", "restarted", "verify_evidence_ready"):
        write_action(dataclasses.replace(action, status=status))
        assert not predicate(action.action_id)
    write_action(dataclasses.replace(action, status="failed"))
    assert predicate(action.action_id)
    write_action(action)

    store = ScheduleStore(tmp_path / "schedule.json")
    grant = delegate_ingress(issue_ingress("web"), entry="schedule_wake")
    sid = store.add(
        "synthetic action followup", after=3600, wake=True,
        session_id="synthetic-session", wake_grant=grant,
        event_predicate="action_settled", predicate_ref=action.action_id,
    )
    assert store.claim_due("owner") == []
    write_action(dataclasses.replace(action, status="succeeded"))
    entry, = store.claim_due("owner")
    assert entry.sid == sid and entry.event_won == "event"

    class Runner:
        enabled = True
        calls = 0
        def start(self, session_id, prompt, **kwargs):
            assert session_id == "synthetic-session"
            kwargs["before_start"](object())
            self.calls += 1
            kwargs["terminal_callback"]("completed", None)
            return object(), None

    runner = Runner()
    receipts = []
    delivery = ScheduleWakeDelivery(
        store, runner, data_dir=str(tmp_path),
        record_action=lambda *args: receipts.append(args),
    )
    assert delivery(entry) is scheduler.WAKE_DEFERRED
    assert runner.calls == 1
    assert any(row[0:2] == ("schedule.wake", "started") for row in receipts)
    assert store.list() == []
    assert store.claim_due("other-owner") == []


def test_event_revoke_before_admission_is_fail_closed(tmp_path, monkeypatch):
    import pytest
    store, sid = _event_store(tmp_path, monkeypatch)
    assert [entry.sid for entry in store.claim_due("owner")] == [sid]
    store.revoke_wake_grant(sid)
    with pytest.raises(ValueError):
        store.note_wake_started(sid, owner="owner")
    assert store.authority_state(sid) in {"revoked", "missing"}
