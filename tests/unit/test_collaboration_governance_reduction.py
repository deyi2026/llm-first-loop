"""Regression tests for evidence-bound cleanup and current-only queue work."""
import json

from llm_loop.introspection.goal_coordination import _collect_merge_queue
from llm_loop.introspection.tools_lane import _probe_tree_state, _resolve_lane_worktree


def test_old_queue_failure_is_not_a_new_action(tmp_path):
    (tmp_path / "lanes.jsonl").write_text(json.dumps({"lane_id": "lane-a", "status": "active"}) + "\n")
    rows = [
        {"lane_id": "lane-a", "queue_id": "mq-old", "status": "failed", "failure_reasons": ["verify_required"]},
        {"lane_id": "lane-a", "queue_id": "mq-new", "status": "ready_for_confirm"},
    ]
    (tmp_path / "merge_queue.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    view, _ = _collect_merge_queue(str(tmp_path))
    mq = view["merge_queue"]
    assert mq["failed_total"] == 1
    assert mq["actionable_total"] == 0
    assert mq["superseded_total"] == 1
    assert mq["actionable_next_command"] == []
    assert mq["overall_view_ok"]


def test_relative_tree_requires_explicit_root(tmp_path):
    import subprocess
    root = tmp_path / "repo"
    root.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    nested = root / "nested"
    nested.mkdir()
    assert _resolve_lane_worktree("repo", str(tmp_path)) == str(root.resolve())
    assert _resolve_lane_worktree("repo") == ""
    assert _probe_tree_state(str(root)) == "clean"
    assert _probe_tree_state(str(nested)) == "unknown"


def test_production_session_probe_never_infers_death_from_missing_or_archived():
    from types import SimpleNamespace

    from llm_loop.introspection.tools_lane import _liveness_probe
    sessions = {"active": SimpleNamespace(status="active"), "archived": SimpleNamespace(status="archived")}
    probe = _liveness_probe(SimpleNamespace(recovery_session_store=SimpleNamespace(get_meta=sessions.get)))
    assert probe("active") == "alive"
    assert probe("archived") == "unknown"
    assert probe("missing") == "unknown"


def test_global_session_tombstone_is_only_death_evidence():
    from types import SimpleNamespace

    from llm_loop.introspection.tools_lane import _liveness_probe

    def presence(owner):
        if owner == 'corrupt':
            raise ValueError('corrupt identity')
        return owner

    probe = _liveness_probe(SimpleNamespace(recovery_session_store=SimpleNamespace(global_presence_state=presence)))
    assert probe('deleted') == 'dead'
    assert probe('present') == 'alive'
    for state in ('reserved', 'missing', 'corrupt', 'unexpected'):
        assert probe(state) == 'unknown'
