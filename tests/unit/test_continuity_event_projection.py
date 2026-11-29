"""Display projection must preserve the existing canonical continuity fold."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from llm_loop.event_log.store import EventStore
from llm_loop.web.continuity_view import continuity_facts


def _row(sid, seq, kind, payload):
    return json.dumps({"event_id": f"e{seq}", "session_id": sid, "seq": seq,
                       "type": kind, "ts": "2026-01-01T00:00:00", "payload": payload}) + "\n"


def test_compact_continuity_matches_full_replay_and_reuses_segments(tmp_path, monkeypatch):
    store = EventStore(tmp_path)
    sid = "continuity"
    directory = tmp_path / sid
    directory.mkdir()
    first = directory / "1.jsonl"
    second = directory / "2.jsonl"
    first.write_text(
        _row(sid, 1, "external.execution.launched", {"job_id": "j", "executor": "host"})
        + _row(sid, 2, "run.end", {})
        + _row(sid, 3, "message.appended", {"role": "user", "content": "x" * 1000000}),
        encoding="utf-8",
    )
    second.write_text(
        _row(sid, 4, "request.meta", {"model": "m"})
        + _row(sid, 5, "llm.partial_checkpoint", {"model": "m", "text_tail": "x" * 1000000})
        + _row(sid, 6, "llm.partial_checkpoint", {"model": "other", "tool_drafts": "x" * 1000000})
        + _row(sid, 7, "tool.execution.started", {"execution_id": "t", "round": 1, "tool_name": "wait"}),
        encoding="utf-8",
    )
    canonical = SimpleNamespace(read=store.read)
    expected = continuity_facts(canonical, sid)
    assert expected["checkpoint_seq"] == 5
    assert expected["mechanical_execution"]["external_executions"][0]["job_id"] == "j"
    assert continuity_facts(store, sid) == expected
    assert store._continuity_projection._bytes < 4096
    assert not store._read_cache
    scans = []
    original = store._continuity_projection._scan

    def record(path, before, parse):
        scans.append(Path(path).name)
        return original(path, before, parse)

    monkeypatch.setattr(store._continuity_projection, "_scan", record)
    assert continuity_facts(store, sid) == expected
    assert scans == []
    with second.open("a", encoding="utf-8") as stream:
        stream.write(_row(sid, 8, "message.appended", {
            "role": "assistant", "content": "x" * 1000000,
            "metadata": {"answer_origin": "model", "run_end_reason": "completed"},
        }))
    assert continuity_facts(store, sid) == continuity_facts(canonical, sid)
    assert scans == ["2.jsonl"]
    with second.open("a", encoding="utf-8") as stream:
        stream.write(_row(sid, 9, "tool.execution.receipt_committed", {"execution_id": "t"}))
        stream.write(_row(sid, 10, "external.execution.terminal", {"job_id": "j"}))
        stream.write(_row(sid, 11, "run.end", {}))
    assert continuity_facts(store, sid) == continuity_facts(canonical, sid) == {"available": True, "open": False}
    store.delete_session(sid)
    assert not store._continuity_projection._cache


def test_continuity_escaped_marker_and_unstable_layout_fallback(tmp_path, monkeypatch):
    store = EventStore(tmp_path)
    sid = "escaped"
    path = tmp_path / (sid + ".jsonl")
    path.write_text(
        _row(sid, 1, "llm.partial_checkpoint", {"reasoning_chars": 2}).replace(
            "llm.partial_checkpoint", r"llm.partial_\u0063heckpoint")
        + _row(sid, 2, "message.appended", {"role": "assistant",
            "metadata": [["answer_origin", "model"], ["run_end_reason", "completed"]]}).replace(
                "answer_origin", r"answer_\u006frigin"),
        encoding="utf-8",
    )
    expected = continuity_facts(SimpleNamespace(read=store.read), sid)
    assert continuity_facts(store, sid) == expected
    monkeypatch.setattr(store, "history_source_stamp", lambda _: None)
    assert continuity_facts(store, sid) == expected
    assert not store._read_cache


@pytest.mark.parametrize("segmented", [False, True])
@pytest.mark.parametrize("fallback", [False, True])
def test_continuity_retraction_and_truthiness_parity(tmp_path, monkeypatch, segmented, fallback):
    """Raw replay retains retracted messages; continuity is not a transcript filter."""
    store = EventStore(tmp_path)
    sid = "parity"
    if segmented:
        directory = tmp_path / sid
        directory.mkdir()
        first, second = directory / "1.jsonl", directory / "2.jsonl"
    else:
        first = second = tmp_path / (sid + ".jsonl")
    first.write_text(
        _row(sid, 1, "run.end", {"reason": "completed", "ignored": "previous run"})
        + _row(sid, 2, "request.meta", {"provider": "p", "model": "m", "ignored": [1, 2]})
        + _row(sid, 3, "llm.partial_checkpoint", {"model": "m", "text_tail": "  "}).replace(
            "llm.partial_checkpoint", r"llm.partial_\u0063heckpoint"),
        encoding="utf-8",
    )
    with second.open("a", encoding="utf-8") as stream:
        stream.write(_row(sid, 4, "llm.partial_checkpoint", {"model": "draft", "tool_drafts": [1]}))
        stream.write(_row(sid, 5, "message.appended", {
            "role": "assistant", "metadata": {"answer_origin": "model", "run_end_reason": "completed"},
            "tool_calls": [{"id": "call", "name": "wait"}],
        }))
        stream.write(_row(sid, 6, "message.appended", {
            "role": "assistant", "metadata": {"answer_origin": "model", "run_end_reason": "completed",
                                              "llm_interrupted": True},
        }))
        stream.write(_row(sid, 7, "message.appended", {
            "role": "assistant", "metadata": {"answer_origin": "model"},
        }))
    assert r"llm.partial_\u0063heckpoint" in first.read_text(encoding="utf-8")
    if fallback:
        monkeypatch.setattr(store, "history_source_stamp", lambda _: None)
    else:
        assert store.history_source_stamp(sid) is not None
    canonical = SimpleNamespace(read=store.read)
    expected = continuity_facts(canonical, sid)
    assert expected["open"] is True
    assert expected["checkpoint_seq"] == 3
    assert continuity_facts(store, sid) == expected
    assert bool(store._continuity_projection._cache) is not fallback

    with second.open("a", encoding="utf-8") as stream:
        stream.write(_row(sid, 8, "message.appended", {
            "role": "assistant", "content": "terminal answer",
            "metadata": [["answer_origin", "model"], ["run_end_reason", "completed"]],
        }).replace("answer_origin", r"answer_\u006frigin"))
        stream.write(_row(sid, 9, "message.retracted", {"source_id": "e8", "source_seq": 8}))
    assert [event.seq for event in store.read(sid)] == list(range(1, 10))
    assert [event.seq for event in store.read_message_retractions(sid)] == [9]
    expected = continuity_facts(canonical, sid)
    assert expected["open"] is False
    assert expected["checkpoint_seq"] == 0
    assert continuity_facts(store, sid) == expected
    assert not store._read_cache
