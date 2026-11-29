from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from llm_loop.core.session import SessionStore
from llm_loop.core.subagent_topology import SubAgentTopologyJournal
from llm_loop.event_log.store import EventStore
from llm_loop.subagent.runner import SubAgentRunner
from llm_loop.tools.registry import ToolRegistry


def _row(sid, seq, kind, payload):
    return json.dumps({"event_id": f"e{seq}", "session_id": sid, "seq": seq,
                       "type": kind, "ts": "2026-01-01T00:00:00", "payload": payload}) + "\n"


def test_display_matches_generation_fenced_replay_and_reuses_segments(tmp_path, monkeypatch):
    store = EventStore(tmp_path, enabled=True)
    journal = SubAgentTopologyJournal(store)
    sid = "subagent-projection"
    directory = tmp_path / sid
    directory.mkdir()
    first, tail = directory / "1.jsonl", directory / "2.jsonl"
    p = {"child_id": sid, "parent_id": "parent", "generation": "g1", "depth": 1}
    first.write_text(
        _row(sid, 1, "subagent.linked", p)
        + _row(sid, 2, "subagent.generation.started", {**p, "owner_id": "a"})
        + _row(sid, 3, "message.appended", {"role": "assistant", "content": "x" * 1000000}),
        encoding="utf-8",
    )
    newer = {**p, "generation": "g2", "owner_id": "b"}
    tail.write_text(
        _row(sid, 4, "subagent.generation.started", newer)
        + _row(sid, 5, "subagent.terminal", {**p, "outcome": "failed"})
        + _row(sid, 6, "subagent.generation.released", {**newer, "owner_id": "foreign"}),
        encoding="utf-8",
    )
    expected = journal.recover(sid)
    assert expected is not None and expected.generation == "g2" and not expected.terminal
    assert journal.recover_for_display(sid) == expected
    assert store._topology_projection._bytes < 4096
    assert not store._read_cache
    scans = []
    original = store._topology_projection._scan

    def record(path, before, parse):
        scans.append(Path(path).name)
        return original(path, before, parse)

    monkeypatch.setattr(store._topology_projection, "_scan", record)
    assert journal.recover_for_display(sid) == expected
    assert scans == []
    with tail.open("a", encoding="utf-8") as stream:
        stream.write(_row(sid, 7, "subagent.terminal", {**newer, "outcome": "completed"}))
    actual = journal.recover_for_display(sid)
    assert actual == journal.recover(sid)
    assert actual is not None and actual.terminal and actual.outcome == "completed"
    assert scans == ["2.jsonl"]
    store.delete_session(sid)
    assert not store._topology_projection._cache
    assert journal.recover_for_display(sid) is None


def test_empty_and_escaped_topology_rows_are_cached_and_invalidated(tmp_path, monkeypatch):
    store = EventStore(tmp_path, enabled=True)
    journal = SubAgentTopologyJournal(store)
    sid = "subagent-empty"
    path = tmp_path / f"{sid}.jsonl"
    path.write_text(_row(sid, 1, "message.appended", {"content": "x" * 1000000}), encoding="utf-8")
    assert journal.recover_for_display(sid) is None
    assert len(store._topology_projection._cache) == 1
    original = store._topology_projection._scan
    scans = []

    def record(path, before, parse):
        scans.append(path)
        return original(path, before, parse)

    monkeypatch.setattr(store._topology_projection, "_scan", record)
    assert journal.recover_for_display(sid) is None
    assert scans == []
    row = _row(sid, 2, "subagent.linked", {"parent_id": "p", "generation": "g"})
    with path.open("a", encoding="utf-8") as stream:
        stream.write(row.replace("subagent.linked", r"subagent.\u006cinked"))
    assert journal.recover_for_display(sid) == journal.recover(sid)
    assert len(scans) == 1


def test_display_facts_never_populate_authoritative_runner_cache(tmp_path, monkeypatch):
    events = EventStore(tmp_path / "events", enabled=True)
    store = SessionStore(tmp_path / "sessions", event_store=events)
    runner = SubAgentRunner(llm=SimpleNamespace(), registry=ToolRegistry(), session_store=store)
    sid = "subagent-display-only"
    assert runner._topology_journal.linked(child_id=sid, parent_id="p", generation="g", depth=1)
    monkeypatch.setattr(store, "parent_id_of", lambda child: "p")
    canonical = runner._topology_journal.recover(sid)
    assert canonical is not None
    original = events.read
    monkeypatch.setattr(events, "read", lambda child: (_ for _ in ()).throw(AssertionError("full replay")))
    facts = runner.topology_display_snapshot(sid)
    assert facts is not None and facts["parent_id"] == "p" and not facts["local_active"]
    assert sid not in runner._durable_topology
    monkeypatch.setattr(events, "read", original)
    assert runner._durable_state(sid) == canonical
    assert sid in runner._durable_topology
    monkeypatch.setattr(store, "parent_id_of", lambda child: "other")
    assert runner.topology_display_snapshot(sid) is None


def test_fleet_larger_than_generic_segment_limit_reuses_empty_projections(tmp_path, monkeypatch):
    store = EventStore(tmp_path, enabled=True)
    journal = SubAgentTopologyJournal(store)
    sids = [f"subagent-fleet-{i}" for i in range(140)]
    for sid in sids:
        (tmp_path / f"{sid}.jsonl").write_text(
            _row(sid, 1, "message.appended", {"content": "not a topology event"}),
            encoding="utf-8",
        )
    assert all(journal.recover_for_display(sid) is None for sid in sids)
    assert len(store._topology_projection._cache) == len(sids)
    monkeypatch.setattr(store._topology_projection, "_scan",
                        lambda *args: (_ for _ in ()).throw(AssertionError("rescan")))
    assert all(journal.recover_for_display(sid) is None for sid in sids)


def test_display_result_identity_compact_and_generation_fenced(tmp_path, monkeypatch):
    from llm_loop.core.subagent_delivery import SubAgentDeliveryJournal

    store = EventStore(tmp_path, enabled=True)
    journal = SubAgentDeliveryJournal(store)
    sid = "subagent-result-display"
    path = tmp_path / f"{sid}.jsonl"
    binding = {"child_id": sid, "parent_id": "parent", "generation": "g1"}
    body = {"content": "x" * 2000000}
    path.write_text(
        _row(sid, 1, "subagent.result.available", {**binding, "result_id": "r1", "result": body})
        + _row(sid, 2, "subagent.result.available", {**binding, "result_id": "invalid", "result": []})
        + _row(sid, 3, "subagent.result.available", {**binding, "generation": "g2", "result_id": "r2", "result": body}),
        encoding="utf-8",
    )
    canonical = journal.result(sid, "g1")
    assert canonical is not None and canonical.result_id == "r1" and canonical.payload == body
    monkeypatch.setattr(store, "read", lambda *_: (_ for _ in ()).throw(AssertionError("full replay")))
    assert journal.result_id_for_display(sid, "g1") == "r1"
    assert journal.result_id_for_display(sid, "g2") == "r2"
    assert journal.result_id_for_display(sid, "g3") is None
    assert store._topology_projection._bytes < 4096
    with path.open("a", encoding="utf-8") as stream:
        stream.write(_row(sid, 4, "subagent.result.available", {**binding, "result_id": "r3", "result": {}}))
    assert journal.result_id_for_display(sid, "g1") == "r3"
    store.delete_session(sid)
    assert journal.result_id_for_display(sid, "g1") is None
