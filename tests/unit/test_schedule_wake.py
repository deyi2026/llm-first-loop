"""schedule wake: delegated one-shot continuation without reopening INBOX_WAKEUP."""

from __future__ import annotations

import json
import os
import time

from llm_loop.core.run_context import current_session_id
from llm_loop.core.scheduler import (
    WAKE_DEFERRED,
    WAKE_MAX_RETRIES,
    ScheduleCommitUncertainError,
    ScheduleEntry,
    SchedulerThread,
    ScheduleStore,
    rearm_wake_grants,
    wake_goal_binding_state,
)
from llm_loop.core.trace_leak.ingress_token import (
    current_ingress_session_id,
    current_ingress_token,
    delegate_ingress,
    issue_test_ingress,
)
from llm_loop.introspection.goal import GoalStore
from llm_loop.tools.builtin.schedule import ScheduleTool


def _inbox_files(tmp_path) -> list[dict]:
    inbox = tmp_path / "interop" / "lfl_to_dsh" / "pending"
    files = sorted(inbox.glob("*.json")) if inbox.exists() else []
    return [json.loads(f.read_text(encoding="utf-8")) for f in files]


def test_default_schedule_still_notifies_only(tmp_path, monkeypatch):
    e = ScheduleEntry(sid="sched-x1", message="m", trigger_at=0)
    assert e.wake is False
    SchedulerThread._notify_via_interop(e, data_dir=tmp_path)
    (msg,) = _inbox_files(tmp_path)
    assert msg["topic"] == "notify"
    assert msg["body"].startswith("[定时提醒] ")


def test_wake_without_human_ingress_is_unauthorized(tmp_path):
    tool = ScheduleTool(store=ScheduleStore(tmp_path / "schedule.json"))
    result = tool.execute(message="复查", after=30, wake=True)
    assert result.status.value == "unauthorized"
    assert "真实用户输入" in result.content
    assert tool._store.list() == []


def test_wake_grant_is_bound_to_same_session_and_not_persisted(tmp_path):
    store = ScheduleStore(tmp_path / "schedule.json")
    tool = ScheduleTool(store=store)
    ingress = issue_test_ingress()
    sid_tok = current_session_id.set("sess-wake")
    ing_tok = current_ingress_token.set(ingress)
    ing_sid_tok = current_ingress_session_id.set("sess-wake")
    try:
        result = tool.execute(message="复查 job", after=30, wake=True)
    finally:
        current_ingress_session_id.reset(ing_sid_tok)
        current_ingress_token.reset(ing_tok)
        current_session_id.reset(sid_tok)

    assert result.status.value == "success"
    entry = store.list()[0]
    assert entry["wake"] is True
    assert entry["session_id"] == "sess-wake"
    assert entry["wake_owner_pid"] == os.getpid()
    grant = store.wake_grant(entry["sid"])
    assert grant is not None and grant.delegated is True

    # grant 是 process-local capability，而不是 Store-instance-local。相同 SoT 的同进程
    # Store 必须共享它，避免 same-PID scheduler 抢到 entry 却看不到授权。
    same_process = ScheduleStore(tmp_path / "schedule.json")
    assert same_process.list()[0]["wake"] is True
    assert same_process.wake_grant(entry["sid"]) is grant

    # 模拟进程重启：process-local registry 消失后，磁盘只恢复 wake 意图，不恢复授权。
    import llm_loop.core.scheduler as scheduler_mod
    with scheduler_mod._WAKE_GRANT_LOCK:
        scheduler_mod._WAKE_GRANTS.clear()
    restarted = ScheduleStore(tmp_path / "schedule.json")
    assert restarted.list()[0]["wake"] is True
    assert restarted.wake_grant(entry["sid"]) is None


def test_delegated_wake_cannot_recursively_schedule_another_wake(tmp_path):
    store = ScheduleStore(tmp_path / "schedule.json")
    tool = ScheduleTool(store=store)
    ingress = issue_test_ingress()
    sid_tok = current_session_id.set("sess-wake")
    ing_tok = current_ingress_token.set(ingress)
    ing_sid_tok = current_ingress_session_id.set("sess-wake")
    try:
        first = tool.execute(message="第一次", after=30, wake=True)
        assert first.status.value == "success"
        grant = store.wake_grant(store.list()[0]["sid"])
        current_ingress_token.set(grant)
        second = tool.execute(message="递归", after=30, wake=True)
    finally:
        current_ingress_session_id.reset(ing_sid_tok)
        current_ingress_token.reset(ing_tok)
        current_session_id.reset(sid_tok)

    assert second.status.value == "unauthorized"
    assert len(store.list()) == 1


def test_wake_rejects_recurring_autonomous_runs(tmp_path):
    store = ScheduleStore(tmp_path / "schedule.json")
    tool = ScheduleTool(store=store)
    ingress = issue_test_ingress()
    sid_tok = current_session_id.set("sess-wake")
    ing_tok = current_ingress_token.set(ingress)
    ing_sid_tok = current_ingress_session_id.set("sess-wake")
    try:
        result = tool.execute(
            message="周期自动跑", after=30, wake=True, repeat_interval=60, max_count=3
        )
    finally:
        current_ingress_session_id.reset(ing_sid_tok)
        current_ingress_token.reset(ing_tok)
        current_session_id.reset(sid_tok)
    assert result.status.value == "failure"
    # 设计 20261019：周期续跑必须显式 task_mode=task_recurring（创建时签发常驻
    # 授权）；裸 wake=true + repeat 仍被拒绝，防「通知被误当执行入口」。
    assert "task_recurring" in result.content


def test_wake_grant_exists_before_immediate_entry_can_be_claimed(tmp_path):
    """after=0 entry 不得先于 process-local grant 对 scheduler 可见。"""
    store = ScheduleStore(tmp_path / "schedule.json")
    grant = object()
    observed: list[object | None] = []
    original_mutate = store._mutate

    def mutate_then_probe(fn):
        original_mutate(fn)
        probe = ScheduleStore(tmp_path / "schedule.json")
        claimed = probe.claim_due("probe", now=time.time() + 0.01, lease_s=30)
        observed.extend(probe.wake_grant(entry.sid) for entry in claimed)

    store._mutate = mutate_then_probe  # type: ignore[method-assign]
    store.add("immediate", after=0, wake=True, session_id="sess", wake_grant=grant)
    assert observed == [grant]


def test_same_process_store_cannot_lose_wake_grant(tmp_path):
    """同进程第二 Store 可 claim 同一 SoT，但必须看到同一个 process-local grant。"""
    path = tmp_path / "schedule.json"
    first = ScheduleStore(path)
    second = ScheduleStore(path)
    grant = object()
    sid = first.add("once", after=0, wake=True, session_id="sess", wake_grant=grant)
    claimed = second.claim_due("second", now=time.time() + 0.01, lease_s=30)
    assert [entry.sid for entry in claimed] == [sid]
    assert second.wake_grant(sid) is grant


def test_scheduler_false_delivery_retries_without_losing_entry(tmp_path):
    store = ScheduleStore(tmp_path / "schedule.json")
    sid = store.add("busy", after=0)
    calls: list[str] = []

    def busy(entry):
        calls.append(entry.sid)
        return False

    th = SchedulerThread(store, tick_interval=0.02, notify=busy)
    th.start()
    try:
        deadline = time.time() + 1
        while not calls and time.time() < deadline:
            time.sleep(0.01)
        assert calls == [sid]
        # notify() 在 retry_later() 之前返回：calls 非空只说明 notify 被调用，
        # 退避尚未落盘时读盘会看到 add(after=0) 的旧 trigger_at（CI 负载下竞态失败：
        # run 50505573705 实测 trigger_at 比断言时刻早 18.7ms）。有界等待退避落盘后
        # 再断言——retry_later 把 trigger_at 推到 now+5s。
        retry_deadline = time.time() + 2
        entries = store.list()
        while time.time() < retry_deadline and (
            len(entries) != 1 or entries[0]["trigger_at"] <= time.time()
        ):
            time.sleep(0.01)
            entries = store.list()
        assert len(entries) == 1 and entries[0]["sid"] == sid
        assert entries[0]["trigger_at"] > time.time()
        assert entries[0]["lease_owner"] == ""
    finally:
        th.stop()


def test_scheduler_uncertain_ack_does_not_blind_retry_later(tmp_path, monkeypatch):
    """ack outcome uncertain 时不得再做 retry_later 二次语义变更；下 tick 从磁盘 reconcile."""
    path = tmp_path / "schedule.json"
    store = ScheduleStore(path)
    sid = store.add("once", after=0)
    retry_calls: list[str] = []
    notified: list[str] = []

    def notify(entry):
        notified.append(entry.sid)
        return True

    def uncertain_ack(_sid, now=None, *, owner=""):
        raise ScheduleCommitUncertainError(
            path=path,
            expected_sha256="deadbeef",
            visible_state="matches",
            cause=OSError(5, "dir fsync failed"),
        )

    def forbidden_retry(sid_arg, owner, *, delay_s=5.0):
        retry_calls.append(sid_arg)

    monkeypatch.setattr(store, "mark_triggered", uncertain_ack)
    monkeypatch.setattr(store, "retry_later", forbidden_retry)
    th = SchedulerThread(store, tick_interval=0.02, notify=notify)
    th.start()
    try:
        deadline = time.time() + 1
        while not notified and time.time() < deadline:
            time.sleep(0.01)
        time.sleep(0.05)
        assert notified == [sid]
        assert retry_calls == []
    finally:
        th.stop()


def test_claim_due_is_single_owner_until_ack(tmp_path):
    store_a = ScheduleStore(tmp_path / "schedule.json")
    store_b = ScheduleStore(tmp_path / "schedule.json")
    sid = store_a.add("once", after=0)
    a = store_a.claim_due("owner-a", lease_s=30)
    b = store_b.claim_due("owner-b", lease_s=30)
    assert [e.sid for e in a] == [sid]
    assert b == []
    store_a.mark_triggered(sid, owner="owner-a")
    assert store_b.list() == []


def test_legacy_json_without_wake_fields_defaults_safe(tmp_path):
    legacy = [{
        "sid": "sched-old", "message": "m", "trigger_at": 1.0,
        "repeat_interval": 0, "max_count": 1, "created_at": 1.0, "count": 0,
    }]
    p = tmp_path / "schedule.json"
    p.write_text(json.dumps(legacy), encoding="utf-8")
    store = ScheduleStore(p)
    (entry,) = store.due(now=2)
    assert entry.wake is False
    assert entry.session_id == ""
    assert entry.wake_owner_pid == 0


def test_schedule_schema_exposes_wake():
    props = ScheduleTool.parameters["properties"]
    assert props["wake"]["type"] == "boolean"
    assert props["message"]["maxLength"] == 4000


def test_schedule_message_has_mechanical_context_bound(tmp_path):
    tool = ScheduleTool(store=ScheduleStore(tmp_path / "schedule.json"))
    result = tool.execute(message="x" * 4001, after=30)
    assert result.status.value == "failure"
    assert "4000" in result.content
    assert tool._store.list() == []


# ── EVO-20260919-f119847d: 有界退避 + re-arm ──────────────────────────────


def test_defer_wake_retry_exponential_then_caps(tmp_path):
    store = ScheduleStore(tmp_path / "schedule.json")
    grant = object()
    sid = store.add("w", after=0, wake=True, session_id="s", wake_grant=grant)
    store.claim_due("owner-x", lease_s=30)

    r1 = store.defer_wake_retry(sid, owner="owner-x")
    assert r1.present and not r1.exhausted
    assert r1.retry_count == 1 and r1.next_delay_s == 30.0
    snap = {x["sid"]: x for x in store.list()}[sid]
    assert snap["retry_count"] == 1
    assert snap["trigger_at"] > time.time()
    assert snap["retry_deadline_at"] > time.time()
    assert snap["lease_owner"] == ""  # 已释放，等下次到点重新 claim

    # 次数上限：逼近上限后 exhausted，且保留 lease 供降级路径 mark_triggered ack。
    def _force_count(entries):
        e = entries[sid]
        e.retry_count = WAKE_MAX_RETRIES - 1
        e.lease_owner = "owner-x"
        e.lease_until = time.time() + 30

    store._mutate(_force_count)
    r2 = store.defer_wake_retry(sid, owner="owner-x")
    assert r2.exhausted
    snap2 = {x["sid"]: x for x in store.list()}[sid]
    assert snap2["lease_owner"] == "owner-x"

    # 窗口上限：deadline 已过 → exhausted。
    def _force_window(entries):
        e = entries[sid]
        e.retry_count = 1
        e.retry_deadline_at = time.time() - 1
        e.lease_owner = "owner-x"

    store._mutate(_force_window)
    r3 = store.defer_wake_retry(sid, owner="owner-x")
    assert r3.exhausted

    # 条目已消费 → present=False（调用方无需处理）。
    store.mark_triggered(sid, owner="owner-x")
    r4 = store.defer_wake_retry(sid, owner="owner-x")
    assert not r4.present and not r4.exhausted


def test_scheduler_wake_deferred_sentinel_keeps_entry_without_ack(tmp_path):
    store = ScheduleStore(tmp_path / "schedule.json")
    grant = object()
    sid = store.add("w", after=0, wake=True, session_id="s", wake_grant=grant)
    seen: list[str] = []

    def defer_delivery(entry):
        seen.append(entry.sid)
        res = store.defer_wake_retry(entry.sid)
        assert res.present and not res.exhausted
        return WAKE_DEFERRED

    th = SchedulerThread(store, tick_interval=0.02, notify=defer_delivery)
    th.start()
    try:
        deadline = time.time() + 1
        while not seen and time.time() < deadline:
            time.sleep(0.01)
        assert seen == [sid]
        time.sleep(0.05)
        snap = {x["sid"]: x for x in store.list()}[sid]
        # 不 ack：条目保留、count 不变；不 retry_later：退避节奏不被覆盖。
        assert snap["count"] == 0
        assert snap["retry_count"] == 1
        assert snap["trigger_at"] > time.time()
        assert snap["lease_owner"] == ""
    finally:
        th.stop()


def test_note_wake_started_marks_entry_idempotently(tmp_path):
    store = ScheduleStore(tmp_path / "schedule.json")
    grant = object()
    sid = store.add("w", after=0, wake=True, session_id="s", wake_grant=grant)
    store.note_wake_started(sid)
    snap = {x["sid"]: x for x in store.list()}[sid]
    assert snap["wake_started_at"] > 0
    store.note_wake_started(sid)
    snap2 = {x["sid"]: x for x in store.list()}[sid]
    assert snap2["wake_started_at"] == snap["wake_started_at"]


def test_rearm_wake_grants_rebuilds_after_owner_process_death(tmp_path):
    import llm_loop.core.scheduler as scheduler_mod

    store = ScheduleStore(tmp_path / "schedule.json")
    tool = ScheduleTool(store=store)
    ingress = issue_test_ingress()
    sid_tok = current_session_id.set("sess-r")
    ing_tok = current_ingress_token.set(ingress)
    ing_sid_tok = current_ingress_session_id.set("sess-r")
    try:
        result = tool.execute(message="续跑", after=30, wake=True)
    finally:
        current_ingress_session_id.reset(ing_sid_tok)
        current_ingress_token.reset(ing_tok)
        current_session_id.reset(sid_tok)
    assert result.status.value == "success"
    entry = store.list()[0]
    sid = entry["sid"]

    # 模拟 owner 进程死亡：pid 指向不存在的进程 + 本进程 grant 丢失。
    def _kill(entries):
        entries[sid].wake_owner_pid = 999_999_999

    store._mutate(_kill)
    with scheduler_mod._WAKE_GRANT_LOCK:
        scheduler_mod._WAKE_GRANTS.clear()
    assert store.wake_grant(sid) is None

    # 他会话 / 委派 token 均不重铸（授权边界与递归禁令不变）。
    assert rearm_wake_grants(store, "other-sess", ingress) == 0
    delegated = delegate_ingress(ingress, entry="schedule_wake")
    assert rearm_wake_grants(store, "sess-r", delegated) == 0
    assert store.wake_grant(sid) is None

    # 同会话真人 run → 重铸成功，owner 迁移到当前进程并重置退避预算。
    assert rearm_wake_grants(store, "sess-r", ingress) == 1
    grant = store.wake_grant(sid)
    assert grant is not None and grant.delegated is True
    snap = {x["sid"]: x for x in store.list()}[sid]
    assert snap["wake_owner_pid"] == os.getpid()
    assert snap["retry_count"] == 0 and snap["retry_deadline_at"] == 0.0
    # 幂等：grant 已存在时不重复重铸。
    assert rearm_wake_grants(store, "sess-r", ingress) == 0


def test_rearm_skips_already_started_wake(tmp_path):
    import llm_loop.core.scheduler as scheduler_mod

    store = ScheduleStore(tmp_path / "schedule.json")
    ingress = issue_test_ingress()
    grant = object()
    sid = store.add("续跑", after=30, wake=True, session_id="sess-r", wake_grant=grant)
    store.note_wake_started(sid)

    def _kill(entries):
        entries[sid].wake_owner_pid = 999_999_999

    store._mutate(_kill)
    with scheduler_mod._WAKE_GRANT_LOCK:
        scheduler_mod._WAKE_GRANTS.clear()

    # run 已启动过的条目绝不 re-arm——不允许二次自治 run。
    assert rearm_wake_grants(store, "sess-r", ingress) == 0
    assert store.wake_grant(sid) is None


def test_wake_binds_strict_session_goal_identity_and_terminal_becomes_stale(tmp_path):
    audit_dir = tmp_path / "audit"
    goals = GoalStore(audit_dir)
    goal = goals.create("bounded work", session_id="sess-g")
    store = ScheduleStore(tmp_path / "schedule.json")
    tool = ScheduleTool(store=store, goal_binding_resolver=goals.active_identity)
    ingress = issue_test_ingress()
    sid_tok = current_session_id.set("sess-g")
    ing_tok = current_ingress_token.set(ingress)
    ing_sid_tok = current_ingress_session_id.set("sess-g")
    try:
        result = tool.execute(message="verify later", after=30, wake=True)
    finally:
        current_ingress_session_id.reset(ing_sid_tok)
        current_ingress_token.reset(ing_tok)
        current_session_id.reset(sid_tok)

    assert result.status.value == "success"
    raw = store.list()[0]
    assert raw["goal_id"] == goal.id
    assert raw["goal_generation"] == goal.generation
    entry = ScheduleEntry.from_dict(raw)
    assert wake_goal_binding_state(entry, goals.active_identity) == "active"

    goals.update(goal.id, "complete")
    assert wake_goal_binding_state(entry, goals.active_identity) == "stale"


def test_goal_generation_mismatch_is_stale_even_when_goal_id_matches(tmp_path):
    goals = GoalStore(tmp_path / "audit")
    goal = goals.create("bounded work", session_id="sess-g")
    entry = ScheduleEntry(
        sid="sched-g",
        message="later",
        trigger_at=time.time() + 10,
        wake=True,
        session_id="sess-g",
        goal_id=goal.id,
        goal_generation="wrong-generation",
    )
    assert wake_goal_binding_state(entry, goals.active_identity) == "stale"


def test_rearm_consumes_terminal_goal_wake_as_noop(tmp_path):
    import llm_loop.core.scheduler as scheduler_mod

    goals = GoalStore(tmp_path / "audit")
    goal = goals.create("bounded work", session_id="sess-g")
    store = ScheduleStore(tmp_path / "schedule.json")
    tool = ScheduleTool(store=store, goal_binding_resolver=goals.active_identity)
    ingress = issue_test_ingress()
    sid_tok = current_session_id.set("sess-g")
    ing_tok = current_ingress_token.set(ingress)
    ing_sid_tok = current_ingress_session_id.set("sess-g")
    try:
        result = tool.execute(message="verify later", after=30, wake=True)
    finally:
        current_ingress_session_id.reset(ing_sid_tok)
        current_ingress_token.reset(ing_tok)
        current_session_id.reset(sid_tok)
    assert result.status.value == "success"
    sid = store.list()[0]["sid"]

    # Simulate owner loss, then terminal Goal before a later human run tries re-arm.
    def _kill(entries):
        entries[sid].wake_owner_pid = 999_999_999

    store._mutate(_kill)
    with scheduler_mod._WAKE_GRANT_LOCK:
        scheduler_mod._WAKE_GRANTS.clear()
    goals.update(goal.id, "complete")

    assert rearm_wake_grants(
        store,
        "sess-g",
        ingress,
        goal_binding_resolver=goals.active_identity,
    ) == 0
    assert store.list() == []


def test_legacy_unbound_wake_remains_compatible(tmp_path):
    entry = ScheduleEntry(
        sid="sched-legacy",
        message="legacy",
        trigger_at=time.time() + 10,
        wake=True,
        session_id="sess-legacy",
    )
    assert wake_goal_binding_state(entry, lambda _sid: None) == "unbound"

def test_schedule_subject_refs_closed_enum_rejects_unknown(tmp_path):
    """T3-2 (antidrift R1): 未知 refs 类型 → 参数级 FAILURE，不落条目（封闭集纪律）."""
    store = ScheduleStore(tmp_path / "schedule.json")
    tool = ScheduleTool(store=store)
    r = tool.execute(
        message="带坏 refs",
        after=30,
        subject_refs=[{"type": "bogus", "id": "x"}],
    )
    assert r.status.value == "failure"
    assert "subject_refs" in r.content and "未知类型" in r.content
    assert store.list() == []


def test_schedule_subject_refs_valid_passthrough(tmp_path):
    """T3-2 附属: 合法 refs → 条目持久化含规范化 refs；不带 refs 行为不变（既有测试覆盖）."""
    store = ScheduleStore(tmp_path / "schedule.json")
    tool = ScheduleTool(store=store)
    refs = [
        {"type": "job_id", "id": "job-9"},
        {"type": "expected_generation", "id": "66"},
        {"type": "action_id", "id": "act-9"},
    ]
    r = tool.execute(message="带 refs", after=30, subject_refs=refs)
    assert r.status.value == "success"
    assert store.list()[0]["subject_refs"] == refs

# ── antidrift R5: wake 子任务会话分叉协议 ────────────────────────────────────


def test_wake_fork_protocol_doc_has_three_elements():
    """T5-1 (antidrift R5): 协议文档存在且三要素标题/关键词齐备."""
    from pathlib import Path

    doc = Path(__file__).resolve().parents[2] / "docs" / "wake-fork-protocol.md"
    assert doc.exists(), "docs/wake-fork-protocol.md 不存在"
    text = doc.read_text(encoding="utf-8")
    assert "适用任务类型" in text, "缺要素一：适用任务类型"
    assert "独立验证" in text and "巡检" in text, "适用任务类型须点名独立验证/巡检类"
    assert "分叉操作指引" in text, "缺要素二：分叉操作指引"
    assert "父会话回摘" in text, "缺要素三：父会话回摘要求"


def test_wake_same_session_receipt_discloses_fork_option(tmp_path):
    """T5-2 (antidrift R5): wake=true 同会话成功回执含分叉选项披露行，排程照常生效."""
    store = ScheduleStore(tmp_path / "schedule.json")
    tool = ScheduleTool(store=store)
    ingress = issue_test_ingress()
    sid_tok = current_session_id.set("sess-fork")
    ing_tok = current_ingress_token.set(ingress)
    ing_sid_tok = current_ingress_session_id.set("sess-fork")
    try:
        result = tool.execute(message="独立巡检复核", after=30, wake=True)
    finally:
        current_ingress_session_id.reset(ing_sid_tok)
        current_ingress_token.reset(ing_tok)
        current_session_id.reset(sid_tok)
    assert result.status.value == "success"
    assert "建议排程至分叉会话" in result.content
    assert "docs/wake-fork-protocol.md" in result.content
    assert "排程已照常生效" in result.content
    entry = store.list()[0]
    assert entry["wake"] is True
    assert entry["session_id"] == "sess-fork"


def test_notify_only_schedule_receipt_has_no_fork_hint(tmp_path):
    """T5-2 负测 (antidrift R5): wake=false（或分叉目标）回执无分叉提示行."""
    store = ScheduleStore(tmp_path / "schedule.json")
    tool = ScheduleTool(store=store)
    r = tool.execute(message="普通提醒", after=30)
    assert r.status.value == "success"
    assert "分叉会话" not in r.content
    assert store.list()[0]["wake"] is False


# ── V13 P0-5 wake eligibility gate（默认 OFF 的候选接线，DESIGN §13.1）──────
# 契约：OFF=现行准入逐字节不变；ON=fail-closed，签名字段只来自注入 resolver
# （装配层 RootOwnedTaskAuthority.discover_for_session），绝不取自 entry
# payload/env/模型参数；resolver 缺失/异常/None 一律 defer；R7 检查原样保留。


def _v13_claims(tmp_path, *, goal_id="GOAL-v13", session_id="sess-v13",
                expires_hours=1.0, resources=None):
    from datetime import UTC, datetime, timedelta

    from llm_loop.core.task_capabilities import CapabilityResource, TaskLeaseClaims

    worktree = tmp_path / "wt"
    worktree.mkdir(parents=True, exist_ok=True)
    if resources is None:
        resources = (CapabilityResource(
            kind="project",
            identity=os.path.realpath(worktree),
            verbs=frozenset({"read", "write", "create", "rename", "build", "git_commit"}),
        ),)
    claims = TaskLeaseClaims(
        lease_id="lease-v13",
        goal_id=goal_id,
        task_id="TASK-v13",
        owner_session_id=session_id,
        agent_id="agent-v13",
        lane_id="lane-v13",
        revision=1,
        expires_at=datetime.now(UTC) + timedelta(hours=expires_hours),
        resources=resources,
    )
    return claims, worktree


def _v13_delivery(tmp_path, *, resolver=None):
    from types import SimpleNamespace

    from llm_loop.core.schedule_delivery import ScheduleWakeDelivery

    store = ScheduleStore(tmp_path / "schedule.json")
    runner = SimpleNamespace(
        enabled=True, is_running=lambda s: False, is_sync_active=lambda s: False,
    )
    captured: list[tuple] = []
    delivery = ScheduleWakeDelivery(
        store, runner, data_dir=str(tmp_path),
        record_action=lambda event, outcome, detail="": captured.append(
            (event, outcome, detail)
        ),
        goal_binding_resolver=lambda s: ("GOAL-v13", "gen-1"),
        workspace_root=str(tmp_path / "wt"),
        wake_eligibility_facts=resolver,
    )
    return store, delivery, captured


def _v13_entry(store):
    """Register a real task_once wake entry so defer paths hit the store."""
    store.add(
        message="continue", after=10, wake=True, session_id="sess-v13",
        goal_id="GOAL-v13", goal_generation="gen-1", task_mode="task_once",
    )
    return ScheduleEntry.from_dict(store.list()[0])


def test_v13_gate_off_keeps_default_admission(tmp_path):
    """默认 OFF：无注入 resolver 也必须与现行准入一致（放行且零 defer）。"""
    import llm_loop.tools.v13_wake_eligibility as v13_we

    assert v13_we.V13_WAKE_ELIGIBILITY_ENABLED is False
    store, delivery, captured = _v13_delivery(tmp_path, resolver=None)
    entry = _v13_entry(store)
    store._set_wake_grant(entry.sid, object())
    result, grant, standing = delivery._admission_preflight(entry)
    assert result is None
    assert grant is not None and standing is False
    assert captured == []


def test_v13_gate_enabled_without_resolver_defers_fail_closed(tmp_path, monkeypatch):
    import llm_loop.tools.v13_wake_eligibility as v13_we

    monkeypatch.setattr(v13_we, "V13_WAKE_ELIGIBILITY_ENABLED", True)
    store, delivery, captured = _v13_delivery(tmp_path, resolver=None)
    entry = _v13_entry(store)
    store._set_wake_grant(entry.sid, object())
    result, grant, standing = delivery._admission_preflight(entry)
    assert result is WAKE_DEFERRED and grant is None and standing is False
    assert any("v13_facts_resolver_missing" in detail for _, _, detail in captured)


def test_v13_gate_enabled_resolver_error_defers_fail_closed(tmp_path, monkeypatch):
    import llm_loop.tools.v13_wake_eligibility as v13_we

    def _boom(session_id):
        raise RuntimeError("authority unavailable")

    monkeypatch.setattr(v13_we, "V13_WAKE_ELIGIBILITY_ENABLED", True)
    store, delivery, captured = _v13_delivery(tmp_path, resolver=_boom)
    entry = _v13_entry(store)
    store._set_wake_grant(entry.sid, object())
    result, _, _ = delivery._admission_preflight(entry)
    assert result is WAKE_DEFERRED
    assert any("v13_facts_resolver_error" in detail for _, _, detail in captured)


def test_v13_gate_enabled_passes_with_matching_signed_lease(tmp_path, monkeypatch):
    """合同修正后：entry 必须带持久 task 绑定（模拟已登记的创建路径产物）。"""
    import llm_loop.tools.v13_wake_eligibility as v13_we

    claims, _ = _v13_claims(tmp_path)
    monkeypatch.setattr(v13_we, "V13_WAKE_ELIGIBILITY_ENABLED", True)
    store, delivery, captured = _v13_delivery(tmp_path, resolver=lambda s: claims)
    entry = _v13_entry(store)
    entry.wake_task_id = "TASK-v13"  # persisted binding from the registered creation path
    entry.wake_lease_revision = 1  # pinned at creation (matches claims.revision)
    store._set_wake_grant(entry.sid, object())
    result, grant, standing = delivery._admission_preflight(entry)
    assert result is None and grant is not None and standing is False
    assert captured == []


def test_v13_gate_defers_on_goal_mismatch(tmp_path, monkeypatch):
    import llm_loop.tools.v13_wake_eligibility as v13_we

    claims, _ = _v13_claims(tmp_path, goal_id="GOAL-other")
    monkeypatch.setattr(v13_we, "V13_WAKE_ELIGIBILITY_ENABLED", True)
    store, delivery, captured = _v13_delivery(tmp_path, resolver=lambda s: claims)
    entry = _v13_entry(store)
    store._set_wake_grant(entry.sid, object())
    result, _, _ = delivery._admission_preflight(entry)
    assert result is WAKE_DEFERRED
    assert any(
        "v13_wake_rejected:wake_goal_mismatch" in detail for _, _, detail in captured
    )


def test_v13_gate_defers_on_expired_lease(tmp_path, monkeypatch):
    import llm_loop.tools.v13_wake_eligibility as v13_we

    claims, _ = _v13_claims(tmp_path, expires_hours=-1.0)
    monkeypatch.setattr(v13_we, "V13_WAKE_ELIGIBILITY_ENABLED", True)
    store, delivery, captured = _v13_delivery(tmp_path, resolver=lambda s: claims)
    entry = _v13_entry(store)
    entry.wake_task_id = "TASK-v13"  # 持久绑定一致，隔离过期语义本身
    entry.wake_lease_revision = 1  # pinned at creation (matches claims.revision)
    store._set_wake_grant(entry.sid, object())
    result, _, _ = delivery._admission_preflight(entry)
    assert result is WAKE_DEFERRED
    assert any(
        "v13_wake_rejected:wake_lease_expired" in detail for _, _, detail in captured
    )


def test_v13_gate_defers_when_revoked_lease_is_filtered_by_discover(
    tmp_path, monkeypatch,
):
    """撤销租约在真实 discover_for_session 中返回 None——门必须 fail-closed defer。"""
    import llm_loop.tools.v13_wake_eligibility as v13_we

    monkeypatch.setattr(v13_we, "V13_WAKE_ELIGIBILITY_ENABLED", True)
    store, delivery, captured = _v13_delivery(tmp_path, resolver=lambda s: None)
    entry = _v13_entry(store)
    store._set_wake_grant(entry.sid, object())
    result, _, _ = delivery._admission_preflight(entry)
    assert result is WAKE_DEFERRED
    assert any("v13_signature_lease_missing" in detail for _, _, detail in captured)


def test_v13_gate_defers_on_service_workspace(tmp_path, monkeypatch):
    import llm_loop.tools.v13_wake_eligibility as v13_we
    from llm_loop.core.task_capabilities import CapabilityResource

    claims, _ = _v13_claims(
        tmp_path,
        resources=(CapabilityResource(
            kind="service", identity="web", verbs=frozenset({"status", "restart"}),
        ),),
    )
    monkeypatch.setattr(v13_we, "V13_WAKE_ELIGIBILITY_ENABLED", True)
    store, delivery, captured = _v13_delivery(tmp_path, resolver=lambda s: claims)
    entry = _v13_entry(store)
    store._set_wake_grant(entry.sid, object())
    result, _, _ = delivery._admission_preflight(entry)
    assert result is WAKE_DEFERRED
    assert any(
        "v13_wake_rejected:wake_workspace_not_task_isolated" in detail
        for _, _, detail in captured
    )


def test_v13_gate_defers_on_unsigned_workdir(tmp_path, monkeypatch):
    """陌生/未签名 wake_workdir：非签名 project 集 → fail-closed 陌生工作区拒绝。

    语义：无法证明 claimed 是签名 task-isolated 工作区（服务工作区、任意
    未授权路径同此），先于 worktree 比对被 workspace_kind 门拒绝。
    """
    import llm_loop.tools.v13_wake_eligibility as v13_we

    claims, _ = _v13_claims(tmp_path)
    monkeypatch.setattr(v13_we, "V13_WAKE_ELIGIBILITY_ENABLED", True)
    store, delivery, captured = _v13_delivery(tmp_path, resolver=lambda s: claims)
    entry = _v13_entry(store)
    entry.wake_workdir = str(tmp_path / "elsewhere")
    store._set_wake_grant(entry.sid, object())
    result, _, _ = delivery._admission_preflight(entry)
    assert result is WAKE_DEFERRED
    assert any(
        "v13_wake_rejected:wake_workspace_not_task_isolated" in detail
        for _, _, detail in captured
    )


def test_v13_gate_fails_closed_without_persisted_task_binding(tmp_path, monkeypatch):
    """缺口2：缺持久 task 绑定的 entry fail closed，绝不用签名 lease 字段自证。"""
    import llm_loop.tools.v13_wake_eligibility as v13_we

    claims, _ = _v13_claims(tmp_path)
    monkeypatch.setattr(v13_we, "V13_WAKE_ELIGIBILITY_ENABLED", True)
    store, delivery, captured = _v13_delivery(tmp_path, resolver=lambda s: claims)
    entry = _v13_entry(store)  # ScheduleEntry 今日无持久 task 列 → 无绑定
    store._set_wake_grant(entry.sid, object())
    result, _, _ = delivery._admission_preflight(entry)
    assert result is WAKE_DEFERRED
    assert any(
        "v13_wake_rejected:wake_task_binding_missing" in detail
        for _, _, detail in captured
    )


def test_v13_gate_rejects_same_goal_different_task(tmp_path, monkeypatch):
    """缺口2：同 Goal 下新 Task 不能复用陈旧排程——持久 task 绑定必须一致。"""
    import llm_loop.tools.v13_wake_eligibility as v13_we

    claims, _ = _v13_claims(tmp_path)
    monkeypatch.setattr(v13_we, "V13_WAKE_ELIGIBILITY_ENABLED", True)
    store, delivery, captured = _v13_delivery(tmp_path, resolver=lambda s: claims)
    entry = _v13_entry(store)
    entry.wake_task_id = "TASK-new"  # 同 Goal 新 Task 的持久绑定 ≠ 签名 TASK-v13
    store._set_wake_grant(entry.sid, object())
    result, _, _ = delivery._admission_preflight(entry)
    assert result is WAKE_DEFERRED
    assert any(
        "v13_wake_rejected:wake_task_binding_mismatch" in detail
        for _, _, detail in captured
    )


def test_v13_gate_allows_reissued_lease_for_same_task(tmp_path, monkeypatch):
    """同 (session, goal, task) 换发新 lease 不构成漂移——绑定不针对 lease_id。"""
    import dataclasses

    import llm_loop.tools.v13_wake_eligibility as v13_we

    claims, _ = _v13_claims(tmp_path)
    reissued = dataclasses.replace(claims, lease_id="lease-v13-reissued")
    monkeypatch.setattr(v13_we, "V13_WAKE_ELIGIBILITY_ENABLED", True)
    store, delivery, captured = _v13_delivery(tmp_path, resolver=lambda s: reissued)
    entry = _v13_entry(store)
    entry.wake_task_id = claims.task_id
    entry.wake_lease_revision = 1
    store._set_wake_grant(entry.sid, object())
    result, _, _ = delivery._admission_preflight(entry)
    assert result is None
    assert not any("v13_wake_rejected" in detail for _, _, detail in captured)


def test_v13_gate_defers_on_revision_binding_mismatch(tmp_path, monkeypatch):
    """同 task 但 revision 漂移的重签 lease 不得服务旧条目（fail closed）。"""
    import dataclasses

    import llm_loop.tools.v13_wake_eligibility as v13_we

    claims, _ = _v13_claims(tmp_path)
    bumped = dataclasses.replace(claims, lease_id="lease-v13-newgen", revision=2)
    monkeypatch.setattr(v13_we, "V13_WAKE_ELIGIBILITY_ENABLED", True)
    store, delivery, captured = _v13_delivery(tmp_path, resolver=lambda s: bumped)
    entry = _v13_entry(store)
    entry.wake_task_id = claims.task_id
    entry.wake_lease_revision = 1  # entry pinned at revision 1
    store._set_wake_grant(entry.sid, object())
    result, _, _ = delivery._admission_preflight(entry)
    assert result is WAKE_DEFERRED
    assert any(
        "v13_wake_rejected:wake_revision_binding_mismatch" in detail
        for _, _, detail in captured
    )


def test_v13_reverify_rejects_lease_revoked_while_queueing(tmp_path, monkeypatch):
    """排队期间撤销：admission 边界复验 fail closed，不消费旧授权。"""
    import llm_loop.tools.v13_wake_eligibility as v13_we

    monkeypatch.setattr(v13_we, "V13_WAKE_ELIGIBILITY_ENABLED", True)
    store, delivery, captured = _v13_delivery(tmp_path, resolver=lambda s: None)
    entry = _v13_entry(store)
    reason = delivery._v13_reverify_before_admission(entry, standing=False)
    assert reason == "v13_signature_invalidated"
    assert any("v13_signature_lease_missing" in d for _, _, d in captured)


def test_v13_reverify_rejects_lease_expired_while_queueing(tmp_path, monkeypatch):
    """排队期间过期：同一边界 fail closed。"""
    import llm_loop.tools.v13_wake_eligibility as v13_we

    expired, _ = _v13_claims(tmp_path, expires_hours=-1.0)
    monkeypatch.setattr(v13_we, "V13_WAKE_ELIGIBILITY_ENABLED", True)
    store, delivery, captured = _v13_delivery(tmp_path, resolver=lambda s: expired)
    entry = _v13_entry(store)
    reason = delivery._v13_reverify_before_admission(entry, standing=False)
    assert reason == "v13_signature_invalidated"


def test_v13_reverify_is_neutral_when_gate_disabled(tmp_path):
    """OFF：复验恒 None，现行准入路径零变化。"""
    store, delivery, _ = _v13_delivery(tmp_path, resolver=lambda s: None)
    entry = _v13_entry(store)
    assert delivery._v13_reverify_before_admission(entry, standing=False) is None


def test_v13_gate_on_leaves_plain_reminders_untouched(tmp_path, monkeypatch):
    """ON 只约束开发唤醒：普通非开发提醒（wake=False）不进 gate、照常通知。"""
    import llm_loop.tools.v13_wake_eligibility as v13_we

    monkeypatch.setattr(v13_we, "V13_WAKE_ELIGIBILITY_ENABLED", True)
    e = ScheduleEntry(sid="sched-plain", message="m", trigger_at=0)
    assert e.wake is False
    SchedulerThread._notify_via_interop(e, data_dir=tmp_path)
    (msg,) = _inbox_files(tmp_path)
    assert msg["topic"] == "notify"


# ---------------------------------------------------------------------------
# V13 P0-5 集成三例（Owner 语义修正版）：创建路径持久任务绑定 → 签名 record
# 固化 → 篡改/换绑 fail closed。绑定只来自运行时真实签名 task context（注册
# 创建路径），绝不接受模型参数自报；无绑定条目形态与现行行为逐字不变；
# 默认 OFF 下不改变任何现行准入，以下测试全部在现行（未启用）策略下运行。


def _v13_session_contexts(session_id="sess-v13"):
    ingress = issue_test_ingress()
    return (
        current_session_id.set(session_id),
        current_ingress_token.set(ingress),
        current_ingress_session_id.set(session_id),
    )


def _reset_session_contexts(tokens):
    current_ingress_session_id.reset(tokens[2])
    current_ingress_token.reset(tokens[1])
    current_session_id.reset(tokens[0])


def test_v13_creation_binding_signed_and_tamper_fails_closed(tmp_path, monkeypatch):
    """创建绑定固化进签名 record；篡改绑定 fail closed；legacy 条目不变。

    测试凭据不在宿主白名单（现行设计：opaque test grants 保持 process-local、
    不落持久账本），patch ``is_whitelisted`` 仅用于让真实创建路径的委派能写入
    持久签名 record 以便核验固化语义；绑定校验本身不在白名单路径上。
    """
    from types import SimpleNamespace

    from llm_loop.core.run_context import current_task_execution
    from llm_loop.core.trace_leak import wake_authority as wa_mod

    monkeypatch.setattr(wa_mod, "is_whitelisted", lambda token: True)
    store = ScheduleStore(tmp_path / "schedule.json")
    tool = ScheduleTool(store=store, goal_binding_resolver=lambda s: ("GOAL-v13", "gen-1"))
    fake = SimpleNamespace(goal_id="GOAL-v13", task_id="TASK-v13")
    tokens = _v13_session_contexts()
    exec_tok = current_task_execution.set(fake)
    try:
        assert tool.execute(
            message="继续任务", after=30, wake=True, task_mode="task_once",
        ).status.value == "success"
        current_task_execution.reset(exec_tok)
        # 同一注册创建路径，但运行时无签名 task context：保持 legacy（无绑定字段）
        assert tool.execute(
            message="legacy委派", after=30, wake=True, task_mode="task_once",
        ).status.value == "success"
    finally:
        _reset_session_contexts(tokens)

    rows = {row["message"]: row for row in store.list()}
    bound, legacy = rows["继续任务"], rows["legacy委派"]
    assert bound["wake_task_id"] == "TASK-v13"
    assert "wake_task_id" not in legacy  # 无绑定条目持久形态逐字不变
    authority = wa_mod.WakeAuthorizationStore(tmp_path / "schedule.json")
    entry = ScheduleEntry.from_dict(bound)
    assert store.authority_state(entry.sid) == "pending"  # 创建路径已固化签名 record
    tampered = ScheduleEntry.from_dict({**bound, "wake_task_id": "TASK-evil"})
    assert authority.state(tampered.to_dict()) == "invalid"  # scope+固化 record 双通道
    assert authority.recover(tampered.to_dict()) is None  # 恢复投递拒绝篡改绑定
    assert authority.state(ScheduleEntry.from_dict(legacy).to_dict()) == "pending"


def test_v13_binding_scope_roundtrip_stable_and_legacy_byte_identical(tmp_path):
    """绑定 scope 持久往返逐字节稳定；无绑定条目 scope 与历史算法逐字节一致。"""
    import hashlib
    import json

    from llm_loop.core.trace_leak import wake_authority as wa

    row = {
        "sid": "sched-a", "message": "m", "trigger_at": 1.0, "created_at": 1.0,
        "count": 0, "repeat_interval": 0.0, "max_count": 1, "session_id": "sess-v13",
        "goal_id": "GOAL-v13", "goal_generation": "gen-1",
        "task_mode": "task_once", "wake_task_id": "TASK-v13",
        "scheduled_trigger_at": 1.0, "wake": True,
    }
    direct = wa._scope(row)
    assert direct == wa._scope(ScheduleEntry.from_dict(row).to_dict())

    def _digest(fields):
        return hashlib.sha256(
            json.dumps(fields, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()

    legacy = {k: v for k, v in row.items() if k != "wake_task_id"}
    fields = {k: legacy.get(k) for k in (
        "sid", "session_id", "message", "created_at", "repeat_interval",
        "max_count", "goal_id", "goal_generation",
    )}
    fields["subject_refs"] = legacy.get("subject_refs") or []
    for name in ("created_at", "repeat_interval"):
        fields[name] = float(fields.get(name) or 0.0)
    # 既有算法（本次改动前）：非 standing 条目本就绑定 scheduled_trigger_at
    fields["scheduled_trigger_at"] = float(legacy.get("scheduled_trigger_at") or 0.0)
    fields["max_count"] = int(fields.get("max_count") or 1)
    assert wa._scope(legacy) == _digest(fields)  # legacy scope 逐字节不变
    fields["wake_task_id"] = "TASK-v13"
    assert direct == _digest(fields)  # 绑定真实进入签名 scope


def test_v13_standing_rearm_same_task_and_task_swap_fails_closed(tmp_path, monkeypatch):
    """常驻条目：同任务授权保持 pending；换绑另一任务 fail closed。"""
    from types import SimpleNamespace

    from llm_loop.core.run_context import current_task_execution
    from llm_loop.core.trace_leak import wake_authority as wa_mod

    monkeypatch.setattr(wa_mod, "is_whitelisted", lambda token: True)

    store = ScheduleStore(tmp_path / "schedule.json")
    tool = ScheduleTool(store=store, goal_binding_resolver=lambda s: ("GOAL-v13", "gen-1"))
    fake = SimpleNamespace(goal_id="GOAL-v13", task_id="TASK-v13")
    tokens = _v13_session_contexts()
    exec_tok = current_task_execution.set(fake)
    try:
        result = tool.execute(
            message="常驻任务", repeat_interval=60, wake=True,
            task_mode="task_recurring", wake_fires=3, wake_expires_in_days=1,
        )
        assert result.status.value == "success"
    finally:
        current_task_execution.reset(exec_tok)
        _reset_session_contexts(tokens)

    row = store.list()[0]
    assert row["wake_task_id"] == "TASK-v13"
    authority = wa_mod.WakeAuthorizationStore(tmp_path / "schedule.json")
    assert authority.state(dict(row)) == "pending"  # 常驻授权未消费、未过期
    assert store.authority_state(row["sid"]) == "pending"  # 绑定一致 → 恢复投递前提成立
    assert authority.state(dict(row, wake_task_id="TASK-other")) == "invalid"  # 换绑拒绝
    assert authority.recover(dict(row, wake_task_id="TASK-other")) is None  # 恢复拒绝换绑
