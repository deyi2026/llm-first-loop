"""Canonical matching reads retain only selected events without changing facts."""
from __future__ import annotations

import json
import tracemalloc

import pytest

from llm_loop.event_log.store import EventStore


def _row(seq, *, call_id="other", text=""):
    return json.dumps({
        "event_id": f"event-{seq}", "session_id": "session",
        "seq": seq, "type": "provider.call.opened",
        "ts": "2026-11-28T00:00:00+00:00",
        "payload": {"call_id": call_id, "text": text},
    })


def _matches(event):
    return event.payload.get("call_id") == "wanted"


@pytest.mark.parametrize("segmented", [False, True])
def test_matching_preserves_order_and_corruption_counts(tmp_path, segmented):
    store = EventStore(tmp_path, enabled=True)
    if segmented:
        root = tmp_path / "session"
        root.mkdir()
        (root / "1.jsonl").write_text(_row(4, call_id="wanted") + "\nnot json\n" + _row(2) + "\n")
        (root / "2.jsonl").write_text(_row(1, call_id="wanted") + "\n" + _row(3) + "\n")
    else:
        (tmp_path / "session.jsonl").write_text(
            _row(4, call_id="wanted") + "\nnot json\n" + _row(2) + "\n"
            + _row(1, call_id="wanted") + "\n" + _row(3) + "\n"
        )
    expected = [e for e in store.read("session") if _matches(e)]
    assert store.last_read_skipped == 1
    assert store.read_matching("session", _matches) == expected
    assert [e.seq for e in expected] == [1, 4]
    assert store.last_read_skipped == 1
    assert store.read_matching("../invalid", _matches) == []
    assert store.last_read_skipped == 0


def test_matching_fresh_read_observes_append(tmp_path):
    store = EventStore(tmp_path, enabled=True)
    path = tmp_path / "session.jsonl"
    path.write_text(_row(1) + "\n")
    assert store.read_matching("session", _matches) == []
    with path.open("a") as stream:
        stream.write(_row(2, call_id="wanted") + "\n")
    assert [e.seq for e in store.read_matching("session", _matches)] == [2]


def test_matching_does_not_retain_large_unrelated_payloads(tmp_path):
    store = EventStore(tmp_path, enabled=True)
    path = tmp_path / "session.jsonl"
    with path.open("w") as stream:
        for i in range(160):
            stream.write(_row(i + 1, text="x" * 65536) + "\n")
        stream.write(_row(161, call_id="wanted") + "\n")
    tracemalloc.start()
    try:
        result = store.read_matching("session", _matches)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert [e.seq for e in result] == [161]
    assert peak < 2 * 1024 * 1024
