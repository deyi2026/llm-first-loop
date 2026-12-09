"""V13 wiring tests: CI reconciliation rides the trusted CI wake, default OFF."""

from __future__ import annotations

import json
import time
from threading import Event
from types import SimpleNamespace

from llm_loop.web import coordinator_ci


def _wait(**overrides):
    base = {
        "job_id": "job-1", "expires_at": time.time() + 9999,
        "command_sha256": "a" * 64,
        "repo": "owner/repo", "pr": 7, "base": "b" * 40, "head": "c" * 40,
    }
    base.update(overrides)
    return base


def _item(wait, **overrides):
    base = {
        "queue_id": "q-1", "registered_ci_wait": wait,
        "resumed_job_id": None, "ci_wait_hold_reason": None,
        "workspace_scope": "/ws", "session_id": "s1",
        "accepted_run_generation": "gen-1", "origin_operation_id": "op-1",
    }
    base.update(overrides)
    return base


def _snap(output, **overrides):
    base = {
        "session_id": "s1", "origin_run_generation": "gen-1",
        "origin_operation_id": "op-1", "command_sha256": "a" * 64,
        "workspace_root": "/ws", "state": "completed", "state_durable": True,
        "exit_code": 0, "output": output,
    }
    base.update(overrides)
    return base


class _Registry:
    def __init__(self, snap):
        self._snap = snap

    def get(self, job_id):
        event = Event()
        event.set()  # terminal: the observer job already finished
        return SimpleNamespace(completion_event=event)

    def snapshot(self, job_id, session_id=None):
        return self._snap


class _Queue:
    def __init__(self):
        self.holds = []
        self.resumed = None

    def same_workspace_scope(self, a, b):
        return a == b

    def hold_ci_wait(self, queue_id, job_id, generation, reason):
        self.holds.append(reason)

    def mark_resumed_once(self, queue_id, job_id, *, expected_generation,
                          continuation_message, require_ci_registration):
        self.resumed = json.loads(continuation_message)
        return {"marked": True}


def _receipt_line(state="terminal", workflows=None, pr=7, head=None):
    payload = {
        "state": state, "authority": "ci_wake_hint_only",
        "merge_authorized": False, "pr": pr, "base": "b" * 40,
        "head": head or ("c" * 40),
    }
    if workflows is not None:
        payload["workflows"] = workflows
    return json.dumps(payload)


def test_default_off_message_has_no_reconciliation_key():
    queue, registry = _Queue(), _Registry(_snap([_receipt_line(workflows={101: "success"})]))
    result = coordinator_ci.settle_ci_wait(queue, _item(_wait()), registry, "/ws")
    assert result["state"] == "queued"
    assert "reconciliation" not in queue.resumed


def test_enabled_terminal_success_confirms_with_writer_receipt_run_ids(monkeypatch):
    """scripts/ci_terminal_wait.py 真实写入格式：run id 在 value["run_id"]，key 是 workflow id。"""
    import llm_loop.tools.v13_ci_reconciliation as recon

    monkeypatch.setattr(recon, "V13_CI_RECONCILIATION_ENABLED", True)
    queue = _Queue()
    registry = _Registry(_snap(["noise", _receipt_line(workflows={
        "102": {"run_id": 9002, "conclusion": "success"},
        "101": {"run_id": 9001, "conclusion": "success"},
    })]))
    result = coordinator_ci.settle_ci_wait(queue, _item(_wait()), registry, "/ws")
    assert result["state"] == "queued"
    reconciliation = queue.resumed["reconciliation"]
    assert reconciliation["decision"] == "confirmed"
    assert reconciliation["run_ids"] == [9001, 9002]


def test_enabled_terminal_legacy_string_format_stays_compatible(monkeypatch):
    import llm_loop.tools.v13_ci_reconciliation as recon

    monkeypatch.setattr(recon, "V13_CI_RECONCILIATION_ENABLED", True)
    queue = _Queue()
    registry = _Registry(_snap(["noise", _receipt_line(workflows={102: "success", 101: "success"})]))
    result = coordinator_ci.settle_ci_wait(queue, _item(_wait()), registry, "/ws")
    assert result["state"] == "queued"
    reconciliation = queue.resumed["reconciliation"]
    assert reconciliation["decision"] == "confirmed"
    assert reconciliation["run_ids"] == [101, 102]


def test_enabled_terminal_failure_maps_to_failed_keep_evidence(monkeypatch):
    import llm_loop.tools.v13_ci_reconciliation as recon

    monkeypatch.setattr(recon, "V13_CI_RECONCILIATION_ENABLED", True)
    queue = _Queue()
    registry = _Registry(_snap([_receipt_line(workflows={
        "101": {"run_id": 9001, "conclusion": "failure"},
    })]))
    coordinator_ci.settle_ci_wait(queue, _item(_wait()), registry, "/ws")
    reconciliation = queue.resumed["reconciliation"]
    assert reconciliation["decision"] == "failed_keep_evidence"
    assert reconciliation["reason_code"] == "ci_failed"


def test_enabled_terminal_writer_entry_missing_conclusion_fails_closed(monkeypatch):
    import llm_loop.tools.v13_ci_reconciliation as recon

    monkeypatch.setattr(recon, "V13_CI_RECONCILIATION_ENABLED", True)
    queue = _Queue()
    registry = _Registry(_snap([_receipt_line(workflows={
        "101": {"run_id": 9001},
    })]))
    coordinator_ci.settle_ci_wait(queue, _item(_wait()), registry, "/ws")
    reconciliation = queue.resumed["reconciliation"]
    assert reconciliation["decision"] == "fail_closed"
    assert reconciliation["reason_code"] == "ci_receipt_incomplete"
    assert reconciliation["run_ids"] == []


def test_enabled_timeout_maps_to_reconcile_before_retry(monkeypatch):
    import llm_loop.tools.v13_ci_reconciliation as recon

    monkeypatch.setattr(recon, "V13_CI_RECONCILIATION_ENABLED", True)
    queue = _Queue()
    registry = _Registry(_snap([_receipt_line(state="timeout")]))
    coordinator_ci.settle_ci_wait(queue, _item(_wait()), registry, "/ws")
    reconciliation = queue.resumed["reconciliation"]
    assert reconciliation["decision"] == "reconcile_before_retry"
    assert reconciliation["resume_handle"] == "op-1"


def test_enabled_missing_receipt_fails_closed(monkeypatch):
    import llm_loop.tools.v13_ci_reconciliation as recon

    monkeypatch.setattr(recon, "V13_CI_RECONCILIATION_ENABLED", True)
    queue = _Queue()
    registry = _Registry(_snap(["plain text", "{not json"]))
    coordinator_ci.settle_ci_wait(queue, _item(_wait()), registry, "/ws")
    reconciliation = queue.resumed["reconciliation"]
    assert reconciliation["decision"] == "fail_closed"
    assert reconciliation["reason_code"] == "ci_receipt_unavailable"


def test_enabled_ref_mismatch_fails_closed(monkeypatch):
    import llm_loop.tools.v13_ci_reconciliation as recon

    monkeypatch.setattr(recon, "V13_CI_RECONCILIATION_ENABLED", True)
    queue = _Queue()
    registry = _Registry(_snap([_receipt_line(workflows={101: "success"}, pr=8)]))
    coordinator_ci.settle_ci_wait(queue, _item(_wait()), registry, "/ws")
    reconciliation = queue.resumed["reconciliation"]
    assert reconciliation["decision"] == "fail_closed"
    assert reconciliation["reason_code"] == "ci_ref_mismatch"


def test_pending_wait_stays_pending_with_wiring_enabled(monkeypatch):
    import llm_loop.tools.v13_ci_reconciliation as recon

    monkeypatch.setattr(recon, "V13_CI_RECONCILIATION_ENABLED", True)
    queue = _Queue()
    registry = _Registry(_snap([]))
    entry = SimpleNamespace(completion_event=Event())
    registry.get = lambda job_id: entry  # still running -> pending, no wake
    result = coordinator_ci.settle_ci_wait(queue, _item(_wait()), registry, "/ws")
    assert result["state"] == "pending"
    assert queue.resumed is None
