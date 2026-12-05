"""V12-P0-529-B：bounded tick 到期提升与派发（真实 HumanTurnQueue + 真实 EventStore）.

覆盖：未到期不派发、到期提升后经既有 server-fallback 路径派发、接续轮再次过载的
D→B 联合路径、HOLD 不紧轮询、重启按原事实恢复、授权负例、人工取消。
"""

from __future__ import annotations

import queue as _queue
import time

import pytest

from llm_loop.event_log.store import EventStore
from llm_loop.web import overload_handoff as oh
from llm_loop.web import yield_continuation as yc
from llm_loop.web.human_turn_queue import HumanTurnQueue
from llm_loop.web.queue_recovery import QueueServerFallback

SID = "sess-overload-tick"


class _Runner:
    enabled = True

    def __init__(self) -> None:
        self.starts: list[dict] = []
        self.busy = False
        self.last_terminal = None

    def is_running(self, sid: str) -> bool:
        return self.busy

    def is_sync_active(self, sid: str) -> bool:
        return False

    def get_handle(self, sid: str) -> dict:
        return {}

    def start(self, sid, message, **kw):
        self.starts.append({"sid": sid, "message": message, **kw})
        self.last_terminal = kw.get("terminal_callback")
        return object(), _queue.Queue()


class _Settings:
    def __init__(self, data_dir) -> None:
        self.data_dir = str(data_dir)
        self.coordinator_light_role = ""
        self.coordinator_light_token = ""


class _Engine:
    def __init__(self, settings, event_store) -> None:
        self.settings = settings
        self.runner = _Runner()
        self._event_store = event_store
        self.workspace_root = ""
        self._workspace_epoch = None


class _CountingStore:
    def __init__(self, inner) -> None:
        self._inner = inner
        self.reads = 0

    @property
    def enabled(self) -> bool:
        return self._inner.enabled

    @property
    def last_read_skipped(self) -> int:
        return self._inner.last_read_skipped

    def exists(self, session_id: str) -> bool:
        return self._inner.exists(session_id)

    def read(self, session_id: str):
        self.reads += 1
        return self._inner.read(session_id)


@pytest.fixture()
def store(tmp_path):
    return EventStore(tmp_path / "events")


def _settled_execution(store, sid=SID, execution_id="ex-1"):
    for etype, extra in (
        ("tool.execution.declared", {"round": 1, "tool_call_id": "call-1", "tool_name": "read_file"}),
        ("tool.execution.started", {"round": 1, "tool_call_id": "call-1", "tool_name": "read_file"}),
        ("tool.execution.finished", {"result_state_sha256": "sha"}),
        ("tool.execution.receipt_committed", {"result_state_sha256": "sha"}),
    ):
        store.append(sid, etype, {"execution_id": execution_id, **extra})


def _unsettled_execution(store, sid=SID, execution_id="ex-open"):
    store.append(sid, "tool.execution.declared", {"execution_id": execution_id, "round": 2, "tool_call_id": "call-open", "tool_name": "execute_command"})
    store.append(sid, "tool.execution.started", {"execution_id": execution_id, "round": 2, "tool_call_id": "call-open", "tool_name": "execute_command"})


def _claimed(hq, message="原始任务", origin="", op=""):
    item = hq.enqueue(SID, message, origin=origin, origin_operation_id=op)
    claimed = hq.dispatch_claim(SID, claimed_by="server-fallback")
    assert claimed is not None and claimed["queue_id"] == item["queue_id"]
    return claimed


def _seed_fact(store, *, queue_id, generation="gen-1", retry_after_s=12.0, allow_duplicate=False):
    """按 D 的真实顺序落权威事实（durable human ingress → overload.exhausted）。

    同一代次默认只落一条（对齐 D 侧「每 run 至多一条」）；已存在则返回 None。
    """
    if not allow_duplicate:
        for event in list(store.read(SID) or []):
            payload = getattr(event, "payload", None) or {}
            if str(getattr(event, "type", "")) == "overload.exhausted" and str(
                payload.get("run_generation") or ""
            ) == generation:
                return None
    ingress = store.append(SID, "message.appended", {"role": "user"})
    payload = {
        "schema": "overload.exhausted/v1",
        "fact_source": "engine:overload.exhausted",
        "recorded_at": 0.0,
        "session_id": SID,
        "run_generation": generation,
        "ingress": {
            "queue_id": queue_id,
            "channel": "web",
            "entry": "web",
            "turn_ref": 0,
            "event_seq": int(ingress.seq),
            "kind": "human",
            "credible": True,
            "source": "engine:turn_metadata",
        },
        "request": {
            "model": "minimax/M4",
            "provider": "minimax",
            "wire_protocol": "openai",
            "session_model_override": None,
            "override_strict": False,
            "fallback_receipt": None,
            "status_code": 529,
            "provider_code": "overloaded_error",
            "abort_reason": "exhausted",
            "physical_attempts": 3,
            "overload_retries_used": 2,
            "overload_retry_max": 2,
            "attempt_cap": 3,
            "retry_after_s": retry_after_s,
            "retry_after_status": "present" if retry_after_s is not None else "absent",
            "output_before_rejection": False,
            "output_seen_source": "observed",
            "tool_dispatch_this_round": "not_reached",
        },
        "round": {"unfinished_round": 47, "rounds_used": 47},
        "goal_id": "unknown",
        "task_id": "unknown",
        "goal_task_source": "engine:no_authoritative_source",
        "budget": {
            "status": "known",
            "output_budget": {
                "output_budget_tokens": None,
                "output_budget_source": "model_default",
            },
            "rounds": {
                "status": "known",
                "rounds_used": 47,
                "max_iterations": 500,
                "source": "historical_default",
                "runtime_override": False,
                "rounds_remaining": 453,
            },
            "task_budget": {"status": "not_bound", "budget_id": "unknown", "phase": "not_bound"},
        },
        "permission": {
            "status": "known",
            "ingress_credential": True,
            "run_cancelled": False,
            "task_budget_phase": "not_bound",
        },
        "tool_receipts": {
            "status": "known",
            "reason": "",
            "stream_last_seq": 10,
            "tool_events_max_seq": 4,
            "settled_count": 1,
            "settled_refs": [],
            "refs_truncated": False,
            "unsettled": [],
            "pending_receipt_recovery": [],
            "this_round": "not_reached",
        },
        "auto_recoverable": True,
        "not_recoverable_reasons": [],
    }
    fact = store.append(SID, "overload.exhausted", payload)
    return {"fact_seq": int(fact.seq), "payload": payload}


def _record(hq, store, qid, *, gen="gen-1", now=None, fact=True, **kw):
    if fact:
        _seed_fact(store, queue_id=qid, generation=gen, retry_after_s=kw.get("retry_after_s"))
    return oh.record_overload_handoff(
        hq,
        session_id=SID,
        queue_id=qid,
        run_generation=gen,
        reason=kw.pop("reason", "overload_exhausted"),
        retry_after_s=kw.pop("retry_after_s", None),
        event_store=store,
        now=now if now is not None else time.time(),
        **kw,
    )


def _fallback(tmp_path, store, hq=None):
    hq = hq or HumanTurnQueue(tmp_path / "queue")
    engine = _Engine(_Settings(tmp_path / "data"), store)
    return hq, engine, QueueServerFallback(engine, hq, tick_s=15.0, min_age_s=0.0)


def test_tick_does_not_dispatch_before_next_at(tmp_path, store):
    hq, engine, fb = _fallback(tmp_path, store)
    _settled_execution(store)
    claimed = _claimed(hq)
    receipt = _record(hq, store, claimed["queue_id"], retry_after_s=1800.0)
    assert receipt["recorded"] is True
    assert fb.tick_once() == 0
    assert engine.runner.starts == []
    assert hq.pending_handoffs()[0]["status"] == oh.HANDOFF_PENDING_STATUS


def test_tick_observes_and_never_dispatches_overload_handoff(tmp_path, store):
    hq, engine, fb = _fallback(tmp_path, store)
    _settled_execution(store)
    claimed = _claimed(hq)
    receipt = _record(hq, store, claimed["queue_id"], now=time.time() - 3600.0, retry_after_s=1800.0)
    assert receipt["recorded"] is True
    # V12-B6（D8 §4.2）：过载账本条目只观测/绑定，绝不经普通 runner.start 派发
    # （那会刷新预算、绕过凭据验真、可能重放已结算回执）。
    assert fb.tick_once() == 0
    assert engine.runner.starts == []
    item = next(it for it in hq.snapshot_items() if it["queue_id"] == receipt["queue_id"])
    assert item["status"] == oh.HANDOFF_PENDING_STATUS
    assert item["handoff_observation_only"] is True
    assert item["handoff_hold_final"] is True
    assert int(item.get("handoff_start_attempts") or 0) == 0


def test_second_overload_handoff_cannot_chain_without_dispatch(tmp_path, store):
    hq, engine, fb = _fallback(tmp_path, store)
    _settled_execution(store)
    claimed = _claimed(hq)
    first = _record(hq, store, claimed["queue_id"], now=time.time() - 3600.0, retry_after_s=1800.0)
    assert fb.tick_once() == 0
    assert engine.runner.starts == []
    # 过载条目永不可领取 → 无法作为下一跳的原 claimed 条目（链式重接续不可达，零副作用）。
    second = _record(hq, store, first["queue_id"], gen="gen-2")
    assert second["recorded"] is False
    assert second["reason_code"] == oh.RC_ITEM_NOT_CLAIMED
    assert len(hq.pending_handoffs()) == 1


def test_observed_handoff_is_not_tightly_polled(tmp_path, store):
    hq, engine, fb = _fallback(tmp_path, store)
    _settled_execution(store)
    claimed = _claimed(hq)
    receipt = _record(hq, store, claimed["queue_id"], now=time.time() - 3600.0)
    assert receipt["recorded"] is True
    _unsettled_execution(store)  # 记录之后出现的未结算副作用（观测化不重放、不派发）
    counting = _CountingStore(store)
    engine._event_store = counting
    assert fb.tick_once() == 0
    reads_after_first = counting.reads
    assert reads_after_first >= 1
    for _ in range(20):
        assert fb.tick_once() == 0
    assert counting.reads == reads_after_first
    item = hq.pending_handoffs()[0]
    assert item["handoff_observation_only"] is True
    assert item["hold_reason"] == yc.RC_OVERLOAD_OBS_NO_HANDOFF


def test_restart_recovers_handoff_as_observation_only(tmp_path, store):
    hq, engine, fb = _fallback(tmp_path, store)
    _settled_execution(store)
    claimed = _claimed(hq)
    receipt = _record(hq, store, claimed["queue_id"], now=time.time() - 3600.0, retry_after_s=1800.0)
    restarted_hq = HumanTurnQueue(tmp_path / "queue")
    restarted_engine = _Engine(_Settings(tmp_path / "data"), store)
    restarted = QueueServerFallback(restarted_engine, restarted_hq, tick_s=15.0, min_age_s=0.0)
    # 重启后按 durable 账本重新判据：仍只观测，绝不派发。
    assert restarted.tick_once() == 0
    assert restarted_engine.runner.starts == []
    item = next(it for it in restarted_hq.snapshot_items() if it["queue_id"] == receipt["queue_id"])
    assert item["handoff_observation_only"] is True
    assert item["handoff"]["handoff_id"] == receipt["handoff_id"]


def test_coordinator_authorization_revoked_never_dispatches_in_tick(tmp_path, store):
    hq, engine, fb = _fallback(tmp_path, store)
    _settled_execution(store)
    claimed = _claimed(hq, message="协调任务", origin="coordinator_light", op="op-1")
    _record(hq, store, claimed["queue_id"], now=time.time() - 3600.0)
    assert fb.tick_once() == 0
    assert engine.runner.starts == []
    item = hq.pending_handoffs()[0]
    # V12-B6：过载条目只观测（授权探针不再参与过载放行）；委派授权闸在统一接续判据里。
    assert item["handoff_observation_only"] is True
    assert item["hold_reason"] == yc.RC_OVERLOAD_OBS_NO_HANDOFF


def test_user_cancel_stops_handoff_in_tick(tmp_path, store):
    hq, engine, fb = _fallback(tmp_path, store)
    _settled_execution(store)
    claimed = _claimed(hq)
    receipt = _record(hq, store, claimed["queue_id"], now=time.time() - 3600.0)
    assert hq.cancel_with_item(SID, receipt["queue_id"], cancelled_by="user") is not None
    assert fb.tick_once() == 0
    assert engine.runner.starts == []
    view = oh.overload_handoff_view(hq, now=time.time())[0]
    assert view["state"] == "cancelled"
