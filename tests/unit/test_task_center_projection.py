from pathlib import Path

from llm_loop.introspection.goal import GoalStore
from llm_loop.introspection.task_center_projection import (
    list_task_center_goals,
    task_center_goal_detail,
)
from llm_loop.introspection.task_store import TaskStore


def test_goal_list_scoped_and_bounded_without_task_replay(tmp_path: Path):
    audit = tmp_path / "audit"
    goals = GoalStore(audit)
    own = goals.create("Visible objective", session_id="own")
    goals.create("Foreign objective", session_id="foreign")
    goals.create("Unclaimed objective")
    result = list_task_center_goals(audit, allowed_session_ids={"own"})
    assert result["available"] and result["visible_count"] == 1
    assert result["goals"][0]["goal_id"] == own.id
    assert not (audit / "tasks").exists()
    assert task_center_goal_detail(audit, own.id, allowed_session_ids={"foreign"}) is None
    assert task_center_goal_detail(audit, own.id, allowed_session_ids={"own"})["task_data_available"] is False


def test_goal_detail_real_frontier_and_evidence(tmp_path: Path):
    audit = tmp_path / "audit"
    goal = GoalStore(audit).create("Goal", session_id="own")
    store = TaskStore(audit)
    first = store.create(goal.id, "First", acceptance=["verified"], evidence_required=True)
    second = store.create(goal.id, "Second", acceptance=["verified"], dependencies=[first.task_id])
    detail = task_center_goal_detail(audit, goal.id, allowed_session_ids={"own"})
    assert detail["task_data_available"] and detail["task_count"] == 2
    assert detail["ready_count"] == 1 and detail["done_count"] == 0
    by_id = {t["task_id"]: t for t in detail["tasks"]}
    assert by_id[first.task_id]["frontier_state"] == "ready"
    assert by_id[second.task_id]["frontier_state"] == "pending"
    assert by_id[first.task_id]["evidence_required"] is True
    assert detail["status"] == "active"


def test_missing_ledger_is_not_empty_success(tmp_path: Path):
    audit = tmp_path / "missing"
    assert list_task_center_goals(audit, allowed_session_ids={"own"})["available"] is False
    assert not audit.exists()
