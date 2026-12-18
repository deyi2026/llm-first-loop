"""Autonomous Mandate 回归：账本完整性/工具门/引擎接线/接续判据（零网络）."""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from llm_loop.core.autonomy_mandate import (
    LEDGER_NAME,
    AutonomyLedgerError,
    AutonomyMandateStore,
    effective_status,
    goal_unfinished_facts,
    progress_digest,
)
from llm_loop.core.message import ToolResultStatus
from llm_loop.core.run_context import current_session_id
from llm_loop.core.trace_leak.ingress_token import (
    current_ingress_session_id,
    current_ingress_token,
    delegate_ingress,
    issue_test_ingress,
)


def _store(tmp_path: Path) -> AutonomyMandateStore:
    return AutonomyMandateStore(tmp_path / "audit")


def _issue(store: AutonomyMandateStore, **overrides: Any) -> dict[str, Any]:
    args: dict[str, Any] = {
        "session_id": "s1",
        "goal_id": "G1",
        "goal_generation": "gen-1",
        "issuer": {"channel": "web", "entry": "chat", "human": True},
    }
    args.update(overrides)
    return store.issue(**args)


# ── 账本 ────────────────────────────────────────────────────────────────────


def test_issue_requires_human_issuer_and_enforces_bounds(tmp_path):
    store = _store(tmp_path)
    with pytest.raises(ValueError):
        _issue(store, issuer={"channel": "web", "entry": "chat", "human": False})
    with pytest.raises(ValueError):
        _issue(store, max_runs=0)
    with pytest.raises(ValueError):
        _issue(store, max_runs=201)
    with pytest.raises(ValueError):
        _issue(store, max_rounds_per_run=501)
    with pytest.raises(ValueError):
        _issue(store, expires_in_days=91)
    record = _issue(store)
    assert record["status"] == "active"
    assert record["runs_used"] == 0
    assert store.active_for_session("s1") is not None
    assert store.active_for_session("other") is None


def test_single_active_mandate_per_goal_and_revoke(tmp_path):
    store = _store(tmp_path)
    record = _issue(store)
    with pytest.raises(ValueError):
        _issue(store)
    revoked = store.revoke(record["mandate_id"], reason="user_stop")
    assert revoked["status"] == "revoked"
    assert store.active_for_session("s1") is None
    # 撤销后可以重新签发
    again = _issue(store)
    assert again["mandate_id"] != record["mandate_id"]


def test_tampered_ledger_fails_closed(tmp_path):
    store = _store(tmp_path)
    _issue(store)
    path = tmp_path / "audit" / LEDGER_NAME
    lines = path.read_text(encoding="utf-8").splitlines()
    row = json.loads(lines[0])
    row["max_runs"] = 999
    lines[0] = json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    with pytest.raises(AutonomyLedgerError):
        store.active_for_session("s1")


def test_truncated_tail_is_detected(tmp_path):
    store = _store(tmp_path)
    _issue(store)
    path = tmp_path / "audit" / LEDGER_NAME
    path.write_text("", encoding="utf-8")
    with pytest.raises(AutonomyLedgerError):
        store.list_active()


def test_expiry_exhaustion_and_idempotent_consume(tmp_path):
    store = _store(tmp_path)
    now = time.time()
    record = _issue(store, max_runs=1, expires_in_days=1, now=now)
    consumed = store.consume_run(record["mandate_id"], handoff_key="k1", now=now)
    assert consumed["runs_used"] == 1
    # 同一交接幂等：不重复计数
    again = store.consume_run(record["mandate_id"], handoff_key="k1", now=now)
    assert again["runs_used"] == 1
    assert again["revision"] == consumed["revision"]
    assert effective_status(again, now=now) == "exhausted"
    with pytest.raises(ValueError):
        store.consume_run(record["mandate_id"], handoff_key="k2", now=now)
    expired = _issue(store, goal_id="G2", goal_generation="gen-2", expires_in_days=1, now=now)
    assert effective_status(expired, now=now + 2 * 86400) == "expired"
    assert store.active_for_session("s1", goal_id="G2", now=now + 2 * 86400) is None


def test_no_progress_fuse_stalls_mandate(tmp_path):
    store = _store(tmp_path)
    record = _issue(store)
    mid = record["mandate_id"]
    first = store.note_run_end(mid, progress_digest="d1", rounds=3)
    assert first["no_progress_streak"] == 0
    second = store.note_run_end(mid, progress_digest="d1", rounds=3)
    assert second["no_progress_streak"] == 1
    assert second["status"] == "active"
    third = store.note_run_end(mid, progress_digest="d1", rounds=3)
    assert third["no_progress_streak"] == 2
    assert third["status"] == "stalled"
    assert store.active_for_session("s1") is None
    # 有新进展即清零
    fresh = _issue(store, goal_id="G3", goal_generation="gen-3")
    assert store.note_run_end(fresh["mandate_id"], progress_digest="a", rounds=1)["no_progress_streak"] == 0
    assert store.note_run_end(fresh["mandate_id"], progress_digest="b", rounds=1)["no_progress_streak"] == 0


# ── 工具门 ──────────────────────────────────────────────────────────────────


class _Host:
    def __init__(self, audit_dir: Path) -> None:
        self.audit_dir = audit_dir


def _bind_ingress(session: str, token: Any) -> list[Any]:
    return [
        current_session_id.set(session),
        current_ingress_session_id.set(session),
        current_ingress_token.set(token),
    ]


def test_grant_tool_requires_human_ingress(tmp_path):
    from llm_loop.introspection.goal import GoalStore
    from llm_loop.introspection.tools_autonomy import run_autonomy_grant

    audit = tmp_path / "audit"
    host = _Host(audit)
    GoalStore(audit).create("目标", session_id="s1")
    # 无 ingress
    assert run_autonomy_grant(None, host, {}).status == ToolResultStatus.UNAUTHORIZED
    # 委派 ingress（后台/续跑）不得签发
    tokens = _bind_ingress("s1", delegate_ingress(issue_test_ingress(), entry="wake"))
    try:
        assert run_autonomy_grant(None, host, {}).status == ToolResultStatus.UNAUTHORIZED
    finally:
        current_ingress_token.reset(tokens[2])
        current_ingress_session_id.reset(tokens[1])
        current_session_id.reset(tokens[0])
    # 其他会话的真人 ingress 不得为本会话签发（该会话没有活动 Goal → 拒绝）
    tokens = _bind_ingress("other", issue_test_ingress())
    try:
        assert run_autonomy_grant(None, host, {}).status == ToolResultStatus.FAILURE
    finally:
        current_ingress_token.reset(tokens[2])
        current_ingress_session_id.reset(tokens[1])
        current_session_id.reset(tokens[0])
    # 真人同会话可签发
    tokens = _bind_ingress("s1", issue_test_ingress())
    try:
        result = run_autonomy_grant(None, host, {"max_runs": 3})
    finally:
        current_ingress_token.reset(tokens[2])
        current_ingress_session_id.reset(tokens[1])
        current_session_id.reset(tokens[0])
    assert result.status == ToolResultStatus.SUCCESS, result.content
    assert AutonomyMandateStore(audit).active_for_session("s1") is not None


def test_grant_tool_rejects_foreign_goal_and_missing_goal(tmp_path):
    from llm_loop.introspection.goal import GoalStore
    from llm_loop.introspection.tools_autonomy import run_autonomy_grant

    audit = tmp_path / "audit"
    host = _Host(audit)
    tokens = _bind_ingress("s1", issue_test_ingress())
    try:
        assert run_autonomy_grant(None, host, {}).status == ToolResultStatus.FAILURE
        GoalStore(audit).create("目标", session_id="s1")
        assert (
            run_autonomy_grant(None, host, {"goal_id": "GOAL-other"}).status
            == ToolResultStatus.FAILURE
        )
    finally:
        current_ingress_token.reset(tokens[2])
        current_ingress_session_id.reset(tokens[1])
        current_session_id.reset(tokens[0])


# ── 机械事实 ────────────────────────────────────────────────────────────────


def test_goal_facts_and_progress_digest(tmp_path):
    from llm_loop.introspection.goal import GoalStore
    from llm_loop.introspection.task_store import TaskStore

    audit = tmp_path / "audit"
    goal = GoalStore(audit).create("目标", session_id="s1")
    gid = goal.id
    facts = goal_unfinished_facts(audit, "s1", host=_Host(audit))
    assert facts["status"] == "known"
    assert facts["goal_id"] == gid
    assert facts["completion_ready"] is False  # 空任务图需自报证据
    before = progress_digest(audit, "s1")
    assert before is not None
    tasks = TaskStore(audit)
    task = tasks.create(gid, "t1", acceptance=["a"])
    tasks.update(gid, task.task_id, status="in_progress")
    tasks.update(gid, task.task_id, status="done")
    after = progress_digest(audit, "s1")
    assert after is not None and after != before
    ready = goal_unfinished_facts(audit, "s1", host=_Host(audit))
    assert ready["completion_ready"] is True
    assert goal_unfinished_facts(audit, "nobody", host=_Host(audit))["status"] == "absent"


# ── 引擎接线 ────────────────────────────────────────────────────────────────


def _required(row: dict | None) -> dict:
    assert row is not None
    return row


class _Event:
    ts: str
    def __init__(self, seq: int, type_: str, payload: dict) -> None:
        self.seq = seq
        self.type = type_
        self.payload = payload


class _Store:
    enabled = True

    def __init__(self) -> None:
        self.events: list[_Event] = []
        self.rows: list[tuple[str, str, dict]] = []
        self._seq = 0
        self.last_read_skipped = 0

    def append(self, session_id: str, event_type: str, payload: dict) -> _Event:
        self.rows.append((session_id, event_type, dict(payload)))
        self._seq += 1
        event = _Event(self._seq, event_type, dict(payload))
        self.events.append(event)
        return event

    def exists(self, session_id: str) -> bool:
        return True

    def read(self, session_id: str) -> list[_Event]:
        return list(self.events)

    def read_matching(self, session_id: str, predicate: Any) -> list[_Event]:
        return [e for e in self.events if predicate(e)]

    def last_seq(self, session_id: str) -> int:
        return self._seq

    def payloads(self, event_type: str) -> list[dict]:
        return [row[2] for row in self.rows if row[1] == event_type]


class _FinalLLM:
    """首轮即返回无工具终答（模拟模型自认为「本阶段完成」）。"""

    def __init__(self) -> None:
        self.model = "fake"
        self.timeout_s = 60.0
        self.max_tokens = None
        self.wire_protocol = "openai"
        self.calls = 0

    def _resp(self) -> Any:
        from llm_loop.llm.client import LLMResponse

        self.calls += 1
        return LLMResponse(content="阶段性完成", tool_calls=[], provider="fake")

    def chat(self, messages: Any, tools: Any, **kwargs: Any) -> Any:
        return self._resp()

    def chat_stream(self, messages: Any, tools: Any, **kwargs: Any) -> Any:
        def _gen() -> Any:
            yield from ()
            return self._resp()

        return _gen()

    def close(self) -> None:
        pass


def _engine(tmp_path: Path, store: _Store) -> Any:
    from llm_loop.config import Settings
    from llm_loop.core.loop.engine import LoopEngine
    from llm_loop.core.session import SessionStore
    from llm_loop.introspection.corrections import CorrectionContext, CorrectionToolRegistry
    from llm_loop.tools.registry import ToolRegistry

    audit = tmp_path / "audit"
    engine = LoopEngine(
        llm_client=_FinalLLM(),  # type: ignore[arg-type]
        registry=ToolRegistry(),  # type: ignore[arg-type]
        memory=None,  # type: ignore[arg-type]
        session=SessionStore(tmp_path / "sessions"),
        settings=Settings(
            llm_api_key="k",
            llm_base_url="http://t",
            llm_model="m",
            data_dir=str(tmp_path / "data"),
            extract_enabled=False,
            summary_mode="off",
            max_iterations=50,
        ),
        episode_store=None,
        correction_registry=CorrectionToolRegistry(CorrectionContext(), audit_dir=audit),
    )
    engine._event_store = store
    return engine


def _seed_goal(tmp_path: Path, sid: str, *, done: bool = False) -> tuple[str, str]:
    from llm_loop.introspection.goal import GoalStore
    from llm_loop.introspection.task_store import TaskStore

    audit = tmp_path / "audit"
    goal = GoalStore(audit).create("目标", session_id=sid)
    tasks = TaskStore(audit)
    task = tasks.create(goal.id, "t1", acceptance=["a"])
    if done:
        tasks.update(goal.id, task.task_id, status="in_progress")
        tasks.update(goal.id, task.task_id, status="done")
    return goal.id, str(GoalStore.generation_of(goal.to_dict()))


def test_completed_run_with_unfinished_goal_writes_autonomy_handoff(tmp_path):
    store = _Store()
    engine = _engine(tmp_path, store)
    sid = engine.session.create()
    gid, gen = _seed_goal(tmp_path, sid)
    mandate = _store(tmp_path).issue(
        session_id=sid,
        goal_id=gid,
        goal_generation=gen,
        issuer={"channel": "web", "entry": "chat", "human": True},
        max_runs=5,
        max_rounds_per_run=7,
    )
    engine.run(sid, "任务", ingress=issue_test_ingress())
    handoffs = store.payloads("run.yield_handoff")
    assert len(handoffs) == 1, store.rows
    payload = handoffs[0]
    assert payload["reason_codes"] == ["goal_unfinished"]
    assert payload["autonomy"]["status"] == "known"
    assert payload["autonomy"]["mandate_id"] == mandate["mandate_id"]
    assert payload["round_budget"]["source"] == "autonomy_mandate"
    assert payload["round_budget"]["max_iterations"] == 7
    assert payload["continuation"]["requires_continuation_claim"] is True


def test_no_mandate_means_no_goal_handoff(tmp_path):
    store = _Store()
    engine = _engine(tmp_path, store)
    sid = engine.session.create()
    _seed_goal(tmp_path, sid)
    engine.run(sid, "任务", ingress=issue_test_ingress())
    assert store.payloads("run.yield_handoff") == []


def test_autonomy_continuation_attaches_consumes_once_and_respects_revoke(tmp_path):
    from llm_loop.core.loop.engine_services import run_yield_handoff as yield_mod
    from llm_loop.core.run_context import current_run_generation

    store = _Store()
    engine = _engine(tmp_path, store)
    sid = engine.session.create()
    gid, gen = _seed_goal(tmp_path, sid)
    ledger = _store(tmp_path)
    mandate = ledger.issue(
        session_id=sid,
        goal_id=gid,
        goal_generation=gen,
        issuer={"channel": "web", "entry": "chat", "human": True},
        max_runs=5,
        max_rounds_per_run=7,
    )
    engine.run(sid, "任务", ingress=issue_test_ingress())
    handoffs = [e for e in store.events if e.type == yield_mod.EVENT_TYPE]
    assert handoffs
    receipt = yield_mod.issue_continuation_claim(
        engine,
        session_id=sid,
        handoff_seq=handoffs[-1].seq,
        issuer="human_turn_queue",
        operation_id="op-1",
    )
    assert receipt["issued"] is True, receipt
    token = current_run_generation.set("gen-next-1")
    try:
        out = engine._attach_pending_yield(sid, claim=receipt["claim"])
    finally:
        current_run_generation.reset(token)
    assert out["attached"] is True, out
    assert out["effective_round_budget"] == 7
    assert _required(ledger.get(mandate["mandate_id"]))["runs_used"] == 1
    # 同一 handoff 不得二次接续/二次消费
    token = current_run_generation.set("gen-next-2")
    try:
        again = engine._attach_pending_yield(sid, claim=receipt["claim"])
    finally:
        current_run_generation.reset(token)
    assert again["attached"] is False and again["reason"] == "already_attached"
    assert _required(ledger.get(mandate["mandate_id"]))["runs_used"] == 1


def test_revoked_mandate_blocks_attach(tmp_path):
    from llm_loop.core.loop.engine_services import run_yield_handoff as yield_mod
    from llm_loop.core.run_context import current_run_generation

    store = _Store()
    engine = _engine(tmp_path, store)
    sid = engine.session.create()
    gid, gen = _seed_goal(tmp_path, sid)
    ledger = _store(tmp_path)
    mandate = ledger.issue(
        session_id=sid,
        goal_id=gid,
        goal_generation=gen,
        issuer={"channel": "web", "entry": "chat", "human": True},
    )
    engine.run(sid, "任务", ingress=issue_test_ingress())
    handoffs = [e for e in store.events if e.type == yield_mod.EVENT_TYPE]
    receipt = yield_mod.issue_continuation_claim(
        engine,
        session_id=sid,
        handoff_seq=handoffs[-1].seq,
        issuer="human_turn_queue",
        operation_id="op-2",
    )
    ledger.revoke(mandate["mandate_id"], reason="user_stop")
    token = current_run_generation.set("gen-next-3")
    try:
        out = engine._attach_pending_yield(sid, claim=receipt["claim"])
    finally:
        current_run_generation.reset(token)
    assert out["attached"] is False
    assert out["reason"] == "autonomy_mandate_inactive"


def test_no_progress_fuse_stops_after_two_idle_runs(tmp_path):
    store = _Store()
    engine = _engine(tmp_path, store)
    sid = engine.session.create()
    gid, gen = _seed_goal(tmp_path, sid)
    ledger = _store(tmp_path)
    mandate = ledger.issue(
        session_id=sid,
        goal_id=gid,
        goal_generation=gen,
        issuer={"channel": "web", "entry": "chat", "human": True},
    )
    engine.run(sid, "任务", ingress=issue_test_ingress())
    engine.run(sid, "任务", ingress=issue_test_ingress())
    assert len(store.payloads("run.yield_handoff")) == 2
    engine.run(sid, "任务", ingress=issue_test_ingress())
    assert len(store.payloads("run.yield_handoff")) == 2
    assert _required(ledger.get(mandate["mandate_id"]))["status"] == "stalled"


def test_goal_auto_closes_when_completion_gate_passes(tmp_path):
    from llm_loop.introspection.goal import GoalStore

    store = _Store()
    engine = _engine(tmp_path, store)
    sid = engine.session.create()
    gid, gen = _seed_goal(tmp_path, sid, done=True)
    ledger = _store(tmp_path)
    mandate = ledger.issue(
        session_id=sid,
        goal_id=gid,
        goal_generation=gen,
        issuer={"channel": "web", "entry": "chat", "human": True},
    )
    engine.run(sid, "任务", ingress=issue_test_ingress())
    assert _required(GoalStore(tmp_path / "audit").get(gid))["status"] == "complete"
    assert _required(ledger.get(mandate["mandate_id"]))["status"] == "completed"
    assert store.payloads("autonomy.goal_completed")
    assert store.payloads("run.yield_handoff") == []


# ── 接续判据（web 侧只读）───────────────────────────────────────────────────


def test_verdict_requires_live_mandate(tmp_path):
    from llm_loop.web.yield_continuation import (
        RC_AUTONOMY_MANDATE_INACTIVE,
        RC_AUTONOMY_MANDATE_UNKNOWN,
        yield_fact_verdict,
    )

    store = _Store()
    engine = _engine(tmp_path, store)
    sid = engine.session.create()
    gid, gen = _seed_goal(tmp_path, sid)
    _store(tmp_path).issue(
        session_id=sid,
        goal_id=gid,
        goal_generation=gen,
        issuer={"channel": "web", "entry": "chat", "human": True},
    )
    engine.run(sid, "任务", ingress=issue_test_ingress())
    admitted = yield_fact_verdict(store, sid, mandate_probe=lambda _s, _g: True)
    assert admitted["admit"] is True, admitted
    assert admitted["autonomy"]["status"] == "known"
    assert admitted["remaining_budget"] == admitted["round_budget"]["max_iterations"]
    missing = yield_fact_verdict(store, sid)
    assert missing["admit"] is False and missing["reason_code"] == RC_AUTONOMY_MANDATE_UNKNOWN
    revoked = yield_fact_verdict(store, sid, mandate_probe=lambda _s, _g: False)
    assert revoked["admit"] is False and revoked["reason_code"] == RC_AUTONOMY_MANDATE_INACTIVE


def test_autonomy_handoff_carries_outstanding_obligations(tmp_path):
    """未结算子任务在自主授权下随交接移交（接续方先收集），无授权时不产生交接。"""

    store = _Store()
    engine = _engine(tmp_path, store)
    sid = engine.session.create()
    gid, gen = _seed_goal(tmp_path, sid)
    ledger = _store(tmp_path)
    ledger.issue(
        session_id=sid,
        goal_id=gid,
        goal_generation=gen,
        issuer={"channel": "web", "entry": "chat", "human": True},
    )
    engine.registry.async_obligations = lambda _sid, **_kw: [{"id": "child-1"}]  # type: ignore[method-assign]
    engine.run(sid, "任务", ingress=issue_test_ingress())
    handoffs = store.payloads("run.yield_handoff")
    assert len(handoffs) == 1, store.rows
    payload = handoffs[0]
    assert payload["reason_codes"] == ["goal_unfinished"]
    assert payload["obligations"]["outstanding"] == 1
    assert payload["autonomy"]["pending_obligations"] == ["child-1"]

    from llm_loop.web.yield_continuation import (
        RC_OBLIGATIONS_OUTSTANDING,
        yield_fact_verdict,
    )

    admitted = yield_fact_verdict(store, sid, mandate_probe=lambda _s, _g: True)
    assert admitted["admit"] is True, admitted
    # 同一事实若没有自主授权块，仍按既有规则拒绝（未结算 obligation 不得让出）。
    plain = dict(payload)
    plain["reason_codes"] = ["bounded_protection"]
    plain["autonomy"] = {"status": "absent", "reason": "not_provided"}
    store.events[-1].payload = plain
    for event in store.events:
        if event.type == "run.yield_handoff":
            event.payload = plain
    rejected = yield_fact_verdict(store, sid)
    assert rejected["admit"] is False
    assert rejected["reason_code"] == RC_OBLIGATIONS_OUTSTANDING


# ── run 中途重启恢复 ────────────────────────────────────────────────────────


def test_crash_recovery_enqueues_once_per_crashed_generation(tmp_path):
    from llm_loop.web.autonomy_recovery import (
        RECOVERY_ORIGIN,
        crashed_generation,
        crashed_run_identity,
        settle_autonomy_crash_recovery,
    )

    class _CrashStore:
        enabled = True

        def __init__(self, events):
            self._events = events

        def exists(self, session_id):
            return True

        def read(self, session_id):
            return list(self._events)

    class _Queue:
        def __init__(self):
            self.items = []
            self.calls = 0

        def snapshot_items(self):
            return list(self.items)

        def settle_crashed_claims(self, sid, *, now=None):
            changed = 0
            for item in self.items:
                if item.get("session_id") == sid and item.get("status") == "claimed":
                    item["status"] = "failed"
                    changed += 1
            return changed

        def enqueue_once(self, sid, message, *, origin, origin_operation_id):
            self.calls += 1
            item = {"queue_id": f"q{self.calls}", "session_id": sid, "status": "queued"}
            self.items.append(item)
            return {"item": item, "duplicate": False, "conflict": False}

    class _Runner:
        def is_running(self, sid):
            return False

        def is_sync_active(self, sid):
            return False

    class _Lease:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    class _Session:
        def management_lease(self, sid):
            return _Lease()

    class _Engine:
        runner = _Runner()
        session = _Session()

    now = time.time()
    old = now - 1000.0
    events = [
        _Event(1, "provider.call.opened", {"run_generation": "g1"}),
        _Event(2, "run.end", {"run_generation": "g1", "reason": "completed"}),
        _Event(3, "provider.call.opened", {"run_generation": "g2"}),
    ]
    for event in events:
        event.ts = datetime.fromtimestamp(old, tz=UTC).isoformat()
    store = _CrashStore(events)
    engine = _Engine()
    engine._event_store = store  # type: ignore[attr-defined]
    assert crashed_generation(store, "s1", now=now) == "g2"
    bad_time = _Event(4, "provider.call.opened", {"run_generation": "g3"})
    bad_time.ts = "invalid"
    assert not crashed_run_identity(_CrashStore([bad_time]), "s1", now=now)
    assert crashed_run_identity(store, "s1", now=now) == "gen:g2"
    # 队列派发的用户消息已落盘、之后无 run.end（首个 provider 调用前崩溃）
    ingress_only = [
        _Event(1, "run.end", {"run_generation": "g1", "reason": "completed"}),
        _Event(
            2,
            "message.appended",
            {"role": "user", "metadata": {"human_turn_queue_id": "q9"}},
        ),
    ]
    for event in ingress_only:
        event.ts = datetime.fromtimestamp(old, tz=UTC).isoformat()
    assert crashed_run_identity(_CrashStore(ingress_only), "s1", now=now) == "ingress:q9"
    assert crashed_generation(_CrashStore(ingress_only), "s1", now=now) == ""
    assert crashed_generation(_CrashStore(events[:2]), "s1", now=now) == ""
    assert crashed_generation(store, "s1", now=old + 10.0) == ""

    audit = tmp_path / "audit"
    ledger = AutonomyMandateStore(audit)
    gid, gen = _seed_goal(tmp_path, "s1")
    ledger.issue(
        session_id="s1",
        goal_id=gid,
        goal_generation=gen,
        issuer={"channel": "web", "entry": "chat", "human": True},
    )
    queue = _Queue()
    rows = settle_autonomy_crash_recovery(queue, engine=engine, audit_dir=audit, now=now)
    assert len(rows) == 1 and rows[0]["generation"] == "gen:g2"
    assert queue.items and queue.items[0]["status"] == "queued"
    assert _required(ledger.active_for_session("s1"))["runs_used"] == 1
    again = settle_autonomy_crash_recovery(queue, engine=engine, audit_dir=audit, now=now)
    assert again == []
    assert _required(ledger.active_for_session("s1"))["runs_used"] == 1
    assert RECOVERY_ORIGIN == "autonomy_recovery"


def test_web_control_is_bound_and_model_cannot_revoke(tmp_path):
    from llm_loop.introspection.tools_autonomy import run_autonomy_revoke

    ledger = _store(tmp_path)
    mid = _issue(ledger)["mandate_id"]
    token = current_session_id.set("s1")
    try:
        result = run_autonomy_revoke(None, None, {
            "mandate_id": mid, "confirm": True, "reason": "REVISE，节约预算",
        })
        assert result.status == ToolResultStatus.FAILURE
    finally:
        current_session_id.reset(token)
    with pytest.raises(ValueError):
        ledger.control(mid, "other", 1, "revoke")
    ledger.control(mid, "s1", 1, "pause")
    with pytest.raises(ValueError):
        ledger.consume_run(mid, handoff_key="k")
    with pytest.raises(ValueError):
        ledger.control(mid, "s1", 1, "resume")
    assert ledger.control(mid, "s1", 2, "resume")["runs_used"] == 0
    ledger.control(mid, "s1", 3, "revoke")
    assert ledger.mark_completed(mid, reason="late_completion")["status"] == "revoked"
    assert ledger.note_run_end(mid, progress_digest="late", rounds=2)["revision"] == 4
    with pytest.raises(ValueError):
        ledger.control(mid, "s1", 4, "resume")


def test_goal_terminal_reconciles_exact_generation_once(tmp_path):
    from llm_loop.introspection.goal import GoalStore

    goals = GoalStore(tmp_path / "audit")
    gid, gen = _seed_goal(tmp_path, "s1", done=True)
    ledger = _store(tmp_path)
    wrong = _issue(ledger, goal_id=gid, goal_generation="other")
    m = _issue(ledger, goal_id=gid, goal_generation=gen, max_runs=1)
    ledger.consume_run(m["mandate_id"], handoff_key="last")
    for _ in range(2):
        goals.update(gid, "complete")
    current = ledger.get(m["mandate_id"])
    assert current is not None
    assert (current["status"], current["revision"]) == ("completed", 3)
    assert _required(ledger.get(wrong["mandate_id"]))["status"] == "active"


def test_wait_recheck_uses_persisted_handoff_and_never_rebinds(tmp_path, monkeypatch):
    from llm_loop.introspection.task_store import TaskStore
    from llm_loop.web import autonomy_runtime as runtime
    from llm_loop.web.human_turn_queue import HumanTurnQueue
    from llm_loop.web.queue_recovery import QueueServerFallback
    from llm_loop.web.yield_continuation import (
        FINAL_HOLD_REASONS,
        RC_AUTONOMY_MANDATE_INACTIVE,
        RC_AUTONOMY_WAIT,
        yield_fact_verdict,
    )

    events = _Store()
    engine = _engine(tmp_path, events)
    sid = engine.session.create()
    gid, gen = _seed_goal(tmp_path, sid)
    ledger = _store(tmp_path)
    m = _issue(ledger, session_id=sid, goal_id=gid, goal_generation=gen)
    tasks = TaskStore(tmp_path / "audit")
    tid = tasks.list_for_goal(gid)[0].task_id
    tasks.update(gid, tid, status="in_progress")
    engine.run(sid, "任务", ingress=issue_test_ingress())
    queue = HumanTurnQueue(str(tmp_path), workspace_scope=str(tmp_path))
    fb = QueueServerFallback(engine, queue)

    def verdict():
        return yield_fact_verdict(events, sid, mandate_probe=fb._autonomy_mandate_probe())

    assert RC_AUTONOMY_WAIT not in FINAL_HOLD_REASONS
    monkeypatch.setattr(runtime, "_review_running", lambda owner: owner == sid)
    assert verdict()["detail"] == "review"
    for _ in range(2):
        fb._settle_yield_continuations(engine.settings)
    assert not queue.snapshot_items() and _required(ledger.latest(sid))["runs_used"] == 0
    monkeypatch.setattr(runtime, "_review_running", lambda owner: False)
    assert verdict()["admit"]
    tasks.update(gid, tid, status="blocked", blocked_reason="upstream")
    # Recovery must collect the completed review once, even for a blocked task.
    assert verdict()["admit"]
    ledger.note_run_end(m["mandate_id"], progress_digest="collected", rounds=1)
    assert verdict()["detail"] == "dependency"
    tasks.update(gid, tid, status="in_progress")
    items = [{"session_id": sid, "registered_ci_wait": {"job_id": "j"}}]
    monkeypatch.setattr(queue, "snapshot_items", lambda: items)
    assert verdict()["detail"] == "ci"
    items[0]["resumed_job_id"] = "j"
    items.append({"session_id": sid, "origin": "coordinator_light_resume", "status": "queued"})
    assert verdict()["detail"] == "event_queued"
    items.clear()
    ledger.control(m["mandate_id"], sid, _required(ledger.latest(sid))["revision"], "pause")
    assert verdict()["reason_code"] == RC_AUTONOMY_WAIT
    ledger.control(m["mandate_id"], sid, _required(ledger.latest(sid))["revision"], "resume")
    assert verdict()["admit"]
    ledger.revoke(m["mandate_id"], reason="user_stop")
    _issue(ledger, session_id=sid, goal_id=gid, goal_generation=gen)
    assert verdict()["reason_code"] == RC_AUTONOMY_MANDATE_INACTIVE


def test_approval_reserves_exactly_one_turn_but_pending_allows_ready_work(tmp_path):
    from llm_loop.core.run_context import current_run_generation, current_workspace_root
    from llm_loop.introspection.goal import GoalStore
    from llm_loop.introspection.task_store import TaskStore
    from llm_loop.tools.builtin.escalation import EscalationWaitTool
    from llm_loop.tools.escalation import EscalationStore, resume_enqueue_once
    from llm_loop.web.autonomy_runtime import wait_reason
    from llm_loop.web.human_turn_queue import HumanTurnQueue

    sid = "owner-approval"
    audit = tmp_path / "audit"
    gid, gen = _seed_goal(tmp_path, sid)
    record = _issue(_store(tmp_path), session_id=sid, goal_id=gid, goal_generation=gen)
    queue = HumanTurnQueue(str(tmp_path), workspace_scope=str(tmp_path))
    store = EscalationStore(str(audit / "escalation_requests.json"),
                            goal_identity_getter=GoalStore(audit).active_identity)
    session = current_session_id.set(sid)
    root = current_workspace_root.set(str(tmp_path))
    run = current_run_generation.set("owner-run")
    try:
        rid = store.create(tool_name="execute_command", command="true", justification="test",
                           session_id=sid, requested_by="ai")["id"]
        EscalationWaitTool(store).execute(request_id=rid, timeout_s=1)
    finally:
        current_run_generation.reset(run)
        current_workspace_root.reset(root)
        current_session_id.reset(session)
    assert wait_reason(audit, queue, record) == ""
    tasks = TaskStore(audit)
    tasks.update(gid, tasks.list_for_goal(gid)[0].task_id, status="in_progress")
    assert wait_reason(audit, queue, record) == "approval"
    assert store.decide(rid, "approved", decided_by="human")[0]
    assert wait_reason(audit, queue, record) == "event_pending"
    approved = _required(store.get(rid))
    assert resume_enqueue_once(store, queue, approved, audit_dir=str(audit)) == "enqueued"
    assert wait_reason(audit, queue, record) == "event_queued"
    claim = queue.dispatch_claim(sid, claimed_by="server-fallback", expected_workspace_scope=str(tmp_path))
    assert claim and claim["origin_operation_id"] == rid
    assert wait_reason(audit, queue, record) == "event_queued"
    assert queue.mark_terminal(sid, claim["queue_id"], "completed")
    assert wait_reason(audit, queue, record) == ""
    assert resume_enqueue_once(store, queue, approved, audit_dir=str(audit)) == "duplicate"
    assert len(queue.snapshot_items()) == 1
