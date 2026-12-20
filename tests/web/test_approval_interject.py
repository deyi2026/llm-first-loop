"""Explicit live delivery of a managed approval never creates a second human turn."""

from pathlib import Path
from threading import Event
from types import SimpleNamespace

import pytest
from starlette.applications import Starlette

from llm_loop.core.history import build_history_messages
from llm_loop.core.loop.engine_services.interjection_consume import _consume_live_interjections
from llm_loop.core.loop.runner import BackgroundRunner
from llm_loop.core.reference_injection import is_human_user_message
from llm_loop.core.trace_leak.ingress_token import issue_test_ingress
from llm_loop.introspection.goal import GoalStore
from llm_loop.llm.client import LLMResponse
from llm_loop.web.human_turn_queue import HumanTurnQueue
from tests.unit.test_escalation_resume_claim_hold import _managed_request, _store
from tests.web.test_chat_queue import _make_client


class Mailbox:
    enabled = True
    acknowledge_interjection = staticmethod(BackgroundRunner.acknowledge_interjection)

    def __init__(self):
        self.rows = []
        self.generation = "live"

    def get_handle(self, sid):
        return {"run_generation": self.generation}

    def enqueue_interjection(self, sid, row, *, expected_run_generation):
        if self.generation != expected_run_generation:
            return False
        self.rows.append(row)
        return True

    def take_interjections(self, sid):
        rows, self.rows = self.rows, []
        return rows


@pytest.fixture
def case(build_test_engine):
    engine, _ = build_test_engine([{"content": "unused"}])
    return _queue_case(engine)


def _queue_case(engine):
    client = _make_client(engine)
    tmp_path = Path(engine.settings.data_dir)
    sid = engine.session.create()
    engine.runner = Mailbox()
    engine.workspace_root = str(tmp_path)
    store = _store(tmp_path)
    GoalStore(tmp_path / "audit").create("original goal", sid)
    rec = _managed_request(tmp_path, store, sid)
    rid = rec["id"]
    approved, reason = store.decide(rid, "approved", decided_by="test")
    assert approved, reason
    q = HumanTurnQueue(str(tmp_path), workspace_scope=str(tmp_path))
    assert isinstance(client.app, Starlette)
    client.app.state.human_turn_queues = {str(tmp_path.resolve()): q}
    q.enqueue_once(sid, "untrusted text", origin="escalation_resume", origin_operation_id=rid,
                   expected_workspace_scope=str(tmp_path))
    qid = q.list_active(sid)[0]["queue_id"]

    def send(queue_id=qid, generation="live"):
        return client.post("/api/v1/chat/queue/interject", json={
            "queue_id": queue_id, "session_id": sid, "run_generation": generation,
        })

    return SimpleNamespace(engine=engine, sid=sid, q=q, qid=qid, rid=rid, store=store, send=send)


def test_live_approval_only_once_at_boundary(case):
    c = case
    assert c.send(generation="old").status_code == 409
    result = c.send()
    assert result.status_code == 202, result.text
    assert c.send().status_code == 409
    assert len(c.engine.runner.rows) == 1
    assert "_ingress" not in c.engine.runner.rows[0]
    assert c.q.list_active(c.sid)[0]["status"] == "interject_pending"
    sess = c.engine.session.load(c.sid)
    before = len(sess.messages)
    assert _consume_live_interjections(c.engine, c.sid, sess, at_final_gate=True, via="final_gate")
    assert not _consume_live_interjections(c.engine, c.sid, sess)
    saved = c.engine.session.load(c.sid).messages
    assert len(saved) == before + 1
    assert saved[-1].metadata["ingress_delegated"] is True
    assert not is_human_user_message(saved[-1])
    assert "human_interjection" not in saved[-1].metadata
    wire = str(build_history_messages(saved, "system"))
    assert c.rid in wire and "untrusted text" not in wire
    assert c.store.get(c.rid)["token"] not in wire
    assert not c.store.get(c.rid)["consumed_at"]
    assert c.q.list_active(c.sid)[0]["status"] == "interject_received"
    assert c.send().status_code == 409


def test_expired_or_consumed_before_click_is_not_delivered(case):
    token = case.store.get(case.rid)["token"]
    assert case.store.consume(token, "execute_command", "true")[0]
    response = case.send()
    assert response.status_code == 409
    assert response.json()["error"] == "escalation_resume_expired_or_unbound"
    assert not case.engine.runner.rows
    assert case.q.list_active(case.sid)[0]["status"] == "queued"


def test_revalidate_while_waiting_for_safe_boundary(case):
    assert case.send().status_code == 202
    token = case.store.get(case.rid)["token"]
    assert case.store.consume(token, "execute_command", "true")[0]
    sess = case.engine.session.load(case.sid)
    before = list(sess.messages)
    assert not _consume_live_interjections(case.engine, case.sid, sess)
    assert sess.messages == before
    assert case.q.list_active(case.sid)[0]["status"] == "queued"


def test_other_system_origin_and_changed_workspace_are_not_eligible(case, monkeypatch):
    monkeypatch.setattr(case.q, "current_workspace_scope", lambda: "different")
    assert case.send().status_code == 409
    item = case.q.enqueue(case.sid, "dispatch", origin="task_center_plan")
    assert case.send(item["queue_id"]).status_code == 409
    assert not case.engine.runner.rows


def test_unavailable_ledger_keeps_approval_queued(case, monkeypatch):
    def unreadable(*args, **kwargs):
        raise OSError("ledger busy")

    monkeypatch.setattr(type(case.store), "get", unreadable)
    assert case.send().status_code == 503
    assert case.q.list_active(case.sid)[0]["status"] == "queued"
    assert not case.engine.runner.rows


def test_served_approval_and_claimed_approval_are_not_replayed(case, monkeypatch):
    from llm_loop.tools import escalation

    with monkeypatch.context() as patch:
        patch.setattr(escalation, "verify_receipt_served_fact", lambda *a, **k: {"verdict": "served"})
        assert case.send().json()["error"] == "escalation_resume_already_served"
    claimed = case.q.dispatch_claim(
        case.sid, claimed_by="server-fallback", expected_workspace_scope=case.q.current_workspace_scope()
    )
    assert claimed and claimed["queue_id"] == case.qid
    assert case.send().status_code == 409
    assert not case.engine.runner.rows


def test_run_changes_during_handoff_restores_approval(case, monkeypatch):
    monkeypatch.setattr(case.engine.runner, "enqueue_interjection", lambda *a, **k: False)
    assert case.send().json()["error"] == "interject_run_changed"
    assert case.q.list_active(case.sid)[0]["status"] == "queued"


def test_old_worker_cannot_acknowledge_or_release_new_handoff(case):
    assert case.send().status_code == 202
    old = case.engine.runner.rows.pop()
    assert case.q.reap_orphan_interjects(lambda sid: "new") == [case.qid]
    case.engine.runner.generation = "new"
    assert case.send(generation="new").status_code == 202
    assert not old["_approval_notice"]()
    assert not old["_on_received"]()
    assert not case.q.release_interject(case.sid, case.qid, expected_generation="live")
    assert case.q.list_active(case.sid)[0]["status"] == "interject_pending"
    assert _consume_live_interjections(case.engine, case.sid, case.engine.session.load(case.sid))
    assert case.q.list_active(case.sid)[0]["status"] == "interject_received"


def test_approval_reaches_next_provider_call_at_final_gate(build_test_engine):
    entered, proceed = Event(), Event()

    def first(calls):
        entered.set()
        assert proceed.wait(timeout=12)
        return LLMResponse(content="before-notice", tool_calls=[], provider="fake")

    engine, fake = build_test_engine([first, {"content": "accepted-at-final-gate"}])
    c = _queue_case(engine)
    runner = BackgroundRunner(engine)
    engine.runner = runner
    try:
        _, events = runner.start(c.sid, "请核对当前进度", ingress=issue_test_ingress())
        assert events is not None and entered.wait(timeout=10)
        generation = (runner.get_handle(c.sid) or {})["run_generation"]
        assert c.send(generation=generation).status_code == 202
        assert c.send(generation=generation).status_code == 409
        proceed.set()
        while (event := events.get(timeout=20)).get("type") not in ("done", "error"):
            pass
        assert event["type"] == "done"
        assert c.q.list_active(c.sid)[0]["status"] == "interject_received"
        assert len(fake.calls) == 2
        assert c.rid not in str(fake.calls[0]["messages"])
        wire = str(fake.calls[1]["messages"])
        assert wire.count(c.rid) == 1
        assert "untrusted text" not in wire and c.store.get(c.rid)["token"] not in wire
        assert not c.store.get(c.rid)["consumed_at"]
        messages = engine.session.load(c.sid).messages
        assert "accepted-at-final-gate" in str(messages[-1].content)
        assert [m.content for m in messages if is_human_user_message(m)] == ["请核对当前进度"]
    finally:
        proceed.set()
        runner.cancel(c.sid)
