"""Regression coverage for recovery state and persisted Web inputs."""

import json

import pytest

from llm_loop.core.loop.runstate import _RunState
from llm_loop.event_log.store import EventStore
from llm_loop.runtime.service_control import _bridge_heartbeat_health_problems
from llm_loop.web.human_turn_queue import HumanTurnQueue


def test_nonconvergence_recovery_is_per_run():
    active = _RunState()
    assert active.nonconvergence_recovery_used is False
    active.nonconvergence_recovery_used = True
    assert _RunState().nonconvergence_recovery_used is False


def test_incremental_offsets_round_trip_and_legacy(tmp_path):
    store = EventStore(tmp_path / "events")
    store.append("run-1", "message.appended", {"role": "user"})
    _, offsets, _ = store.read_after("run-1", {})
    name, pair = next(iter(json.loads(json.dumps(offsets)).items()))
    store.append("run-1", "run.end", {"reason": "done"})
    for record in (pair, tuple(pair), pair[0]):
        events, _, skipped = store.read_after("run-1", {name: record})
        assert [event.seq for event in events] == [2]
        assert skipped == 0


@pytest.mark.parametrize("record", [[], [1], -1, True, "1", [1, None], [1, None, 2]])
def test_invalid_offsets_require_full_read(tmp_path, record):
    store = EventStore(tmp_path / "events")
    store.append("run-1", "message.appended", {"role": "user"})
    _, offsets, _ = store.read_after("run-1", {})
    assert store.read_after("run-1", {next(iter(offsets)): record}) is None


def test_missing_bridge_pid_is_unhealthy(tmp_path):
    (tmp_path / "data").mkdir(exist_ok=True)
    (tmp_path / "data/feishu_heartbeat.json").write_text('{"state":"connected"}')
    assert _bridge_heartbeat_health_problems(tmp_path, "feishu", 42) == ["heartbeat_pid_missing"]


def test_missing_handoff_has_no_public_id():
    assert HumanTurnQueue._public({"handoff": None})["handoff_id"] == ""
