from llm_loop.web.human_turn_queue import HumanTurnQueue


def test_terminal_operation_dedup_after_restart_and_compaction(tmp_path):
    q = HumanTurnQueue(tmp_path, workspace_scope="/own")
    first = q.enqueue_once("s", "task", origin="coordinator_light", origin_operation_id="op")
    qid = first["item"]["queue_id"]
    assert q.cancel("s", qid)
    assert q.enqueue_once("s", "task", origin="coordinator_light", origin_operation_id="op")["duplicate"]
    q.compact(keep_n=0)
    other = HumanTurnQueue(tmp_path, workspace_scope="/own")
    replay = other.enqueue_once("s", "task", origin="coordinator_light", origin_operation_id="op")
    assert replay["duplicate"] and replay["item"]["queue_id"] == qid
    assert replay["item"]["status"] == "cancelled" and replay["item"]["compacted"]
    assert other.snapshot_items() == []
    assert other.enqueue_once("s", "changed", origin="coordinator_light", origin_operation_id="op")["conflict"]
    foreign = HumanTurnQueue(tmp_path, workspace_scope="/foreign")
    denied = foreign.enqueue_once("s", "task", origin="coordinator_light", origin_operation_id="op")
    assert denied["conflict"] and denied["item"] == {"status": "scope_conflict"}
