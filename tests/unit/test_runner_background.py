"""后台 run 执行器单测（EVO 后台 run 改造，设计 v0.3）.

覆盖: 启动返回 handle+queue / delta+done 广播 / 同会话拒绝 / 订阅者退出不炸 /
异常广播 / 多订阅者全收 / disabled 回退 / 只读快照.
FakeEngine 提供 run_stream 生成器（yield delta + return result），不依赖真实引擎.
"""

from __future__ import annotations

import asyncio
import queue
import threading
import time
from types import SimpleNamespace

from llm_loop.core.loop.runner import (
    BackgroundRunner,
    EventBus,
    RunGenerationMismatchError,
    RunHandle,
)


class FakeEngine:
    """最小桩：run_stream 生成器（3 个 delta + return result）.

    delay: 每个 delta 前 sleep，制造 running 窗口（后台线程过快完成会破坏时序断言）.
    """

    def __init__(self, deltas: int = 3, *, fail: bool = False, delay: float = 0.0) -> None:
        self._deltas = deltas
        self._fail = fail
        self._delay = delay
        self.called = 0

    def run_stream(self, session_id: str, user_text: str, model: str | None = None):
        self.called += 1
        if self._fail:
            raise RuntimeError("llm boom")
        for i in range(self._deltas):
            if self._delay:
                time.sleep(self._delay)
            yield SimpleNamespace(
                text=f"t{i}", reasoning=f"r{i}", tool_round=None
            )
        return SimpleNamespace(
            session_id=session_id,
            final_answer="final",
            rounds=self._deltas,
            tool_calls=0,
        )


def _drain(q: queue.Queue, n: int, timeout: float = 5.0) -> list[dict]:
    out = []
    for _ in range(n):
        out.append(q.get(timeout=timeout))
    return out


def test_start_returns_handle_and_queue():
    eng = FakeEngine(delay=0.05)
    r = BackgroundRunner(eng)
    handle, q = r.start("s1", "hi")
    assert handle is not None and q is not None
    assert handle.status == "running"
    assert r.is_running("s1") is True
    # 收 3 delta + 1 done
    evs = _drain(q, 4)
    assert [e["type"] for e in evs] == ["delta", "delta", "delta", "done"]
    assert evs[-1]["result"].final_answer == "final"
    # 终态: handle done + registry 移除
    deadline = time.time() + 5
    while r.is_running("s1") and time.time() < deadline:
        time.sleep(0.01)
    assert r.is_running("s1") is False
    assert handle.status == "done"
    assert eng.called == 1


def test_background_worker_binds_exact_run_generation_context():
    """P3: worker callbacks/futures inherit the exact RunHandle generation."""
    from llm_loop.core import run_context

    observed: list[str] = []

    class _GenerationEngine(FakeEngine):
        def run_stream(self, session_id: str, user_text: str, model: str | None = None):
            generation_var = getattr(run_context, "current_run_generation", None)
            observed.append(generation_var.get() if generation_var is not None else "")
            yield SimpleNamespace(text="ok", reasoning="", tool_round=None)
            return SimpleNamespace(session_id=session_id, final_answer="done", rounds=1, tool_calls=0)

    runner = BackgroundRunner(_GenerationEngine())
    handle, q = runner.start("s-p3-generation", "go")
    assert handle is not None and q is not None
    _drain(q, 2)

    assert observed == [handle.run_generation]


def test_double_start_rejected():
    eng = FakeEngine(deltas=10, delay=0.05)
    r = BackgroundRunner(eng)
    h1, q1 = r.start("s1", "hi")
    assert h1 is not None
    # 同会话第二次 start → 拒绝（B3）
    h2, q2 = r.start("s1", "again")
    assert h2 is None and q2 is None
    _drain(q1, 11)  # 10 delta + done


def test_interjection_handoff_rejects_stale_run_generation():
    eng = FakeEngine(deltas=10, delay=0.03)
    runner = BackgroundRunner(eng)
    handle, q = runner.start("s-steer-generation", "hi")
    assert handle is not None and q is not None
    assert (
        runner.enqueue_interjection(
            "s-steer-generation",
            {"message": "wrong generation"},
            expected_run_generation="stale-generation",
        )
        is False
    )
    snapshot = runner.get_handle("s-steer-generation")
    assert snapshot is not None and snapshot["interjection_pending"] == 0
    assert (
        runner.enqueue_interjection(
            "s-steer-generation",
            {"message": "right generation"},
            expected_run_generation=handle.run_generation,
        )
        is True
    )
    snapshot = runner.get_handle("s-steer-generation")
    assert snapshot is not None and snapshot["interjection_pending"] == 1
    _drain(q, 11)


def test_subscriber_exit_no_crash():
    """订阅者退出（unsubscribe）后，后台继续完成不炸（B6）."""
    eng = FakeEngine(deltas=5, delay=0.05)
    r = BackgroundRunner(eng)
    handle, q = r.start("s1", "hi")
    # 收 2 个 delta 后退出
    _drain(q, 2)
    # 模拟 SSE 断连：unsubscribe 后不再 put 本队列
    # （EventBus.subscribe 返回的 q 在 start 内已注册；此处直接测：再开新订阅者收剩余）
    h2, q2 = r.start("s1", "x")
    assert h2 is None  # 同会话 running 拒绝（不影响原 run）
    # 原队列继续收剩余（unsubscribe 未调用仍可收；验证后台未中断）
    evs = _drain(q, 4)  # 剩余 3 delta + done
    assert evs[-1]["type"] == "done"
    deadline = time.time() + 5
    while r.is_running("s1") and time.time() < deadline:
        time.sleep(0.01)
    assert handle.status == "done"


def test_error_broadcast():
    eng = FakeEngine(fail=True)
    r = BackgroundRunner(eng)
    handle, q = r.start("s1", "hi")
    ev = q.get(timeout=5)
    assert ev["type"] == "error"
    assert "llm boom" in ev["error"]
    deadline = time.time() + 5
    while r.is_running("s1") and time.time() < deadline:
        time.sleep(0.01)
    assert handle.status == "error"
    assert "llm boom" in handle.error
    assert r.get_handle("s1") is None  # registry 已移除


def test_multiple_subscribers_all_receive():
    """多订阅者各收全部事件（B6 广播语义）."""
    eng = FakeEngine(deltas=2)
    r = BackgroundRunner(eng)
    handle, q1 = r.start("s1", "hi")
    # 模拟第二个订阅者：从 bus 再 subscribe（start 已建 bus——此处直接新起一个 run 测广播）
    # 直接验证: 一个 run 两个队列（EventBus 手动测）
    bus = EventBus()
    qa = bus.subscribe()
    qb = bus.subscribe()
    for i in range(3):
        bus.emit({"type": "delta", "i": i})
    bus.emit({"type": "done", "result": "R"})
    ea = _drain(qa, 4)
    eb = _drain(qb, 4)
    assert [e["type"] for e in ea] == ["delta", "delta", "delta", "done"]
    assert ea == eb  # 两订阅者收到相同事件
    # 收完原 run 队列
    _drain(q1, 3)


def test_unsubscribe_stops_delivery():
    """订阅者 unsubscribe（SSE 断连）后不再收到后续事件（B6 释放语义）."""
    eng = FakeEngine(deltas=10, delay=0.03)
    r = BackgroundRunner(eng)
    handle, q = r.start("s1", "hi")
    # 收 2 个 delta 后模拟断连：unsubscribe
    _drain(q, 2)
    r.unsubscribe("s1", q)
    # 后台继续完成（不受影响）
    deadline = time.time() + 5
    while r.is_running("s1") and time.time() < deadline:
        time.sleep(0.01)
    assert handle.status == "done"
    # 断连的队列不再收到事件（空）
    assert q.empty()



def test_terminal_callback_survives_subscriber_disconnect():
    """终态 owner 是 runner，不是 SSE subscriber；断连后 callback 仍必须执行。"""
    eng = FakeEngine(deltas=8, delay=0.02)
    r = BackgroundRunner(eng)
    terminals: list[tuple[str, str | None]] = []
    handle, q = r.start(
        "s-terminal-owner",
        "hi",
        terminal_callback=lambda status, detail: terminals.append((status, detail)),
    )
    assert handle is not None and q is not None
    _drain(q, 1)
    r.unsubscribe("s-terminal-owner", q)
    deadline = time.time() + 5
    while r.is_running("s-terminal-owner") and time.time() < deadline:
        time.sleep(0.01)
    assert handle.status == "done"
    assert terminals == [("completed", None)]


def test_terminal_callback_reports_background_error():
    eng = FakeEngine(fail=True)
    r = BackgroundRunner(eng)
    terminals: list[tuple[str, str | None]] = []
    handle, _q = r.start(
        "s-terminal-error",
        "hi",
        terminal_callback=lambda status, detail: terminals.append((status, detail)),
    )
    deadline = time.time() + 5
    while r.is_running("s-terminal-error") and time.time() < deadline:
        time.sleep(0.01)
    assert handle is not None and handle.status == "error"
    assert len(terminals) == 1
    assert terminals[0][0] == "failed"
    assert "llm boom" in str(terminals[0][1])

def test_resume_subscribes_existing_run():
    """resume=True 且同会话已有 running → 返回 (None, 新订阅队列)（重连订阅已有 run）."""
    eng = FakeEngine(deltas=8, delay=0.03)
    r = BackgroundRunner(eng)
    h1, q1 = r.start("s1", "hi")
    assert h1 is not None
    assert h1.run_generation
    # resume 订阅（模拟刷新/切回）
    h2, q2 = r.start(
        "s1", "", resume=True, expected_run_generation=h1.run_generation
    )
    assert h2 is None and q2 is not None
    # 两个订阅者都收到全部事件（广播）
    evs1 = _drain(q1, 9)  # 8 delta + done
    evs2 = _drain(q2, 9)
    assert evs1[-1]["type"] == "done" and evs2[-1]["type"] == "done"
    assert [e["type"] for e in evs1] == [e["type"] for e in evs2]
    deadline = time.time() + 5
    while r.is_running("s1") and time.time() < deadline:
        time.sleep(0.01)
    assert h1.status == "done"
    # done 后 resume → 无 handle → (None, None)
    h3, q3 = r.start(
        "s1", "", resume=True, expected_run_generation=h1.run_generation
    )
    assert h3 is None and q3 is None


def test_resume_rejects_stale_or_missing_run_generation_before_subscribe():
    """resume 必须精确绑定本次 run；同 session 的旧标签页不能订阅后续 generation。"""
    eng = FakeEngine(deltas=20, delay=0.02)
    r = BackgroundRunner(eng)
    h1, q1 = r.start("s-generation", "first")
    assert h1 is not None and q1 is not None and h1.run_generation

    for expected in (None, "stale-generation"):
        try:
            r.start(
                "s-generation",
                "",
                resume=True,
                expected_run_generation=expected,
            )
        except RunGenerationMismatchError as exc:
            assert exc.actual_run_generation == h1.run_generation
        else:  # pragma: no cover - safety assertion
            raise AssertionError("resume generation mismatch must fail closed")

    _h2, q2 = r.start(
        "s-generation",
        "",
        resume=True,
        expected_run_generation=h1.run_generation,
    )
    assert q2 is not None
    r.unsubscribe("s-generation", q2)
    _drain(q1, 21)


def test_new_run_generation_changes_when_same_session_runs_again():
    eng = FakeEngine(deltas=1, delay=0.01)
    r = BackgroundRunner(eng)
    h1, q1 = r.start("s-reuse", "first")
    assert h1 is not None and q1 is not None
    _drain(q1, 2)
    deadline = time.time() + 5
    while r.is_running("s-reuse") and time.time() < deadline:
        time.sleep(0.01)

    h2, q2 = r.start("s-reuse", "second")
    assert h2 is not None and q2 is not None
    assert h2.run_generation and h2.run_generation != h1.run_generation
    _drain(q2, 2)


def test_disabled_returns_none():
    r = BackgroundRunner(FakeEngine(), enabled=False)
    handle, q = r.start("s1", "hi")
    assert handle is None and q is None
    assert r.is_running("s1") is False


def test_handle_snapshot_readonly():
    handle = RunHandle(session_id="s1")
    snap = handle.snapshot()
    assert snap["run_generation"] == handle.run_generation
    snap["status"] = "hacked"
    assert handle.status == "running"  # 快照修改不影响原 handle


# ── EVO-20260825（任务12 §5.12）: 压测残留 run 清理 + 巡检 ──

class _OpsEngine(FakeEngine):
    """带 cache monitor + 审计记录的 engine 桩（验证 stop 清理侧链）."""

    def __init__(self, **kw) -> None:
        super().__init__(**kw)
        from llm_loop.core.cache_health import CacheHealthMonitor

        self._cache_monitor = CacheHealthMonitor(min_runs=2, min_tokens=1000)
        self.audit_events: list[tuple[str, str, str]] = []

    def _record_action(self, phase: str, action_type: str, detail: str) -> None:
        self.audit_events.append((phase, action_type, detail))


def test_stop_unknown_run_skipped():
    """run 不存在或已结束 → skipped（异常场景 §5.12.3-1）."""
    r = BackgroundRunner(FakeEngine())
    result = asyncio.run(r.stop("ghost-run"))
    assert result == {"run_id": "ghost-run", "status": "skipped", "reason": "not_found_or_ended"}


def test_stop_active_run_cleans_registry_and_sessions():
    """stop 活跃 run → cancelled + registry 移除 + monitor reset_session（分桶惰性清理）."""
    eng = _OpsEngine(deltas=50, delay=0.02)
    r = BackgroundRunner(eng)
    handle, q = r.start("sess-70766073", "hi")
    assert handle is not None
    # 预热 monitor 分桶（模拟压测残留统计）
    for _ in range(3):
        eng._cache_monitor.record(20000, 2000, session_id="sess-70766073")
    assert eng._cache_monitor.snapshot("sess-70766073")["win_runs"] == 3
    r.note_active("sess-70766073", round_no=2)
    assert handle.current_round == 2

    result = asyncio.run(r.stop("sess-70766073", operator="ops"))
    assert result["status"] == "stopped"
    # 后台线程在轮次检查点退出 → registry 已清
    deadline = time.time() + 5
    while r.is_running("sess-70766073") and time.time() < deadline:
        time.sleep(0.01)
    assert r.is_running("sess-70766073") is False
    # monitor 分桶惰性移除
    snap = eng._cache_monitor.snapshot("sess-70766073")
    assert snap["win_runs"] == 0 and snap["win_in"] == 0
    # 审计事件（engine._record_action 可用时）
    assert any(a[0] == "runner" and a[1] == "stop" for a in eng.audit_events)


def test_stop_broadcasts_cancelled_terminal():
    """stop 后 run 以 cancelled 语义结束（done 广播 + handle 终态），不残留运行态."""
    eng = FakeEngine(deltas=100, delay=0.01)
    r = BackgroundRunner(eng)
    handle, q = r.start("sess-cancel", "hi")
    assert handle is not None
    asyncio.run(r.stop("sess-cancel"))
    deadline = time.time() + 5
    while r.is_running("sess-cancel") and time.time() < deadline:
        time.sleep(0.01)
    assert r.is_running("sess-cancel") is False
    # 终态 handle（done/error 均可），非 running
    assert handle.status in ("done", "error")


def test_stop_timeout_keeps_still_running_handle_visible(monkeypatch):
    """P4: forced cleanup timeout must not hide a worker that is still alive."""
    import llm_loop.core.loop.runner as runner_mod

    entered = threading.Event()
    release = threading.Event()

    class _BlockedEngine(FakeEngine):
        def run_stream(self, session_id: str, user_text: str, model: str | None = None):
            entered.set()
            assert release.wait(timeout=5.0)
            if False:  # pragma: no cover - keep generator shape
                yield None
            return SimpleNamespace(session_id=session_id, final_answer="done", rounds=0, tool_calls=0)

    monkeypatch.setattr(runner_mod, "_RUN_CLEANUP_SHUTDOWN_TIMEOUT_SEC", 0.02)
    r = BackgroundRunner(_BlockedEngine())
    handle, _q = r.start("sess-stuck", "hi")
    assert handle is not None
    assert entered.wait(timeout=1.0)
    try:
        result = asyncio.run(r.stop("sess-stuck", operator="ops"))
        assert result["status"] == "shutdown_timeout"
        assert r.is_running("sess-stuck") is True
        assert handle.status == "running"
    finally:
        release.set()
        deadline = time.time() + 2
        while r.is_running("sess-stuck") and time.time() < deadline:
            time.sleep(0.01)
        assert r.is_running("sess-stuck") is False


def test_sequential_background_runs_release_registry_workers_and_replay_spools():
    """P4: completed background runs leave no runner-owned registry/worker/spool state."""
    r = BackgroundRunner(FakeEngine(deltas=1))
    handles: list[RunHandle] = []
    for i in range(100):
        handle, q = r.start(f"plateau-{i:04d}", "hi")
        assert handle is not None and q is not None
        handles.append(handle)
        events = _drain(q, 2)
        assert events[-1]["type"] == "done"
    deadline = time.time() + 2
    while (r.has_running() or r._worker_idents) and time.time() < deadline:  # noqa: SLF001
        time.sleep(0.01)
    assert r.has_running() is False
    assert r._worker_idents == set()  # noqa: SLF001
    assert all(handle._bus._replay.closed for handle in handles)  # noqa: SLF001


def test_inspect_stale_runs_detects_idle_only():
    """巡检：仅超过阈值无活跃的 run 被列为残留；活跃 run 不受影响."""
    eng = FakeEngine(deltas=100, delay=0.05)
    r = BackgroundRunner(eng)
    h_active, _ = r.start("sess-active", "hi")
    h_idle, _ = r.start("sess-idle", "hi")
    assert h_active is not None and h_idle is not None
    r.note_active("sess-active", round_no=3)
    # 模拟 sess-idle 长期无活跃（回拨 last_active_ts 到阈值之前）
    with r._guard:
        r._registry["sess-idle"].last_active_ts = time.time() - 25 * 3600
        r._registry["sess-idle"].started_at = time.time() - 25 * 3600
        r._registry["sess-idle"].current_round = 1
    stale = r.inspect_stale_runs()
    stale_ids = {s["run_id"] for s in stale}
    assert "sess-idle" in stale_ids
    assert "sess-active" not in stale_ids
    # 字段齐备（run_id + 运行时长 + 轮数）
    idle = next(s for s in stale if s["run_id"] == "sess-idle")
    assert idle["rounds"] == 1 and idle["running_hours"] >= 24
    # 清理后台线程，避免泄漏
    asyncio.run(r.stop("sess-active"))
    asyncio.run(r.stop("sess-idle"))


def test_note_active_updates_handle():
    """note_active 刷新 last_active_ts 与 current_round（巡检数据源）."""
    eng = FakeEngine(deltas=50, delay=0.02)
    r = BackgroundRunner(eng)
    handle, q = r.start("sess-note", "hi")
    assert handle is not None
    ts0 = handle.last_active_ts
    time.sleep(0.01)
    r.note_active("sess-note", round_no=7)
    assert handle.current_round == 7
    assert handle.last_active_ts > ts0
    asyncio.run(r.stop("sess-note"))


# ── EVO-20260817 审查 P0-3: 同步 vs 后台并发互斥（双向） ──

class _SyncEngine(FakeEngine):
    """带同步活跃注册表的 engine 桩（模拟真实 engine._sync_active）."""

    def __init__(self, **kw) -> None:
        super().__init__(**kw)
        self._sync_guard = threading.Lock()
        self._sync_active: set[str] = set()


def test_sync_active_blocks_background_start():
    """同步 run 活跃时，后台 start 同会话 → (None, None) 拒绝（竞写防护）."""
    eng = _SyncEngine()
    with eng._sync_guard:
        eng._sync_active.add("sess-1")  # 模拟同步 run 进行中
    r = BackgroundRunner(eng)
    handle, q = r.start("sess-1", "hi")
    assert handle is None and q is None
    # 其他会话不受影响
    handle2, q2 = r.start("sess-2", "hi")
    assert handle2 is not None and q2 is not None
    r.unsubscribe("sess-2", q2)


def test_resume_after_done_returns_none(monkeypatch):
    """审查中危: done 广播后 registry pop 前 resume → (None, None)，不订阅空队列.

    修复前该窗口 resume 返回新订阅队列 → SSE 连接永不终结（空队列永挂）。
    """
    eng = FakeEngine(delay=0.05)
    r = BackgroundRunner(eng)
    handle, q = r.start("sess-d", "hi")
    assert handle is not None
    # 等 run 完成（drain 全部事件）——完成后 _consume 设置 status=done 后 pop
    _drain(q, 3)  # 3 个 delta
    done_evt = q.get(timeout=5.0)
    assert done_evt["type"] == "done"
    # 此刻 handle 已 done，但 pop 可能尚未执行（竞态窗口）——直接模拟该窗口状态
    with r._guard:
        # 手动把 handle 放回 registry（模拟 done 后未 pop 的窗口）
        r._registry["sess-d"] = handle
    handle2, q2 = r.start(
        "sess-d",
        "hi",
        resume=True,
        expected_run_generation=handle.run_generation,
    )
    assert handle2 is None and q2 is None, "终态 run 不应可订阅"
    # 清理
    with r._guard:
        r._registry.pop("sess-d", None)


def test_eventbus_replay_history():
    """EVO-20260818（DSH 014）: EventBus 重放缓冲——新订阅者先收到已生成事件.

    刷新/切回场景：resume 订阅先重放 run 期间 delta，再收实时。缓存零影响（不改历史序列）.
    """
    bus = EventBus()
    # 先 emit 2 条（run 期间产生）
    bus.emit({"type": "answer_delta", "data": "你好"})
    bus.emit({"type": "answer_delta", "data": "世界"})
    # 新订阅者（模拟刷新后 resume）→ 应先收到已生成 2 条
    q = bus.subscribe()
    first = q.get(timeout=1.0)
    second = q.get(timeout=1.0)
    assert first["data"] == "你好"
    assert second["data"] == "世界"
    # 之后实时事件也能收到
    bus.emit({"type": "answer_delta", "data": "!"})
    third = q.get(timeout=1.0)
    assert third["data"] == "!"


def test_eventbus_replay_reasoning_is_lossless_past_legacy_history_limit():
    """长 reasoning 重连必须保留完整前缀，不能按 500 个原始 delta 截头。"""
    from llm_loop.llm.client import StreamDelta

    bus = EventBus()
    expected = []
    for i in range(EventBus._HISTORY_MAX + 50):
        piece = f"r{i}|"
        expected.append(piece)
        bus.emit({"type": "delta", "delta": StreamDelta(reasoning=piece)})

    q = bus.subscribe()
    replayed = []
    while not q.empty():
        event = q.get_nowait()
        assert event["type"] == "delta"
        delta = event["delta"]
        assert not delta.text
        assert delta.tool_round is None
        assert delta.tool_result is None
        replayed.append(delta.reasoning or "")

    assert "".join(replayed) == "".join(expected)


def test_eventbus_replay_spills_long_reasoning_and_preserves_tool_boundaries():
    """长 replay 溢出内存阈值后仍保序；工具事实不与 reasoning 合并。"""
    from llm_loop.llm.client import StreamDelta, ToolResultInfo, ToolRoundInfo

    bus = EventBus()
    before = "甲" * (EventBus._REPLAY_SPOOL_MAX_BYTES // 2)
    after = "乙" * (EventBus._REPLAY_SPOOL_MAX_BYTES // 2)
    bus.emit({"type": "delta", "delta": StreamDelta(reasoning=before)})
    bus.emit({
        "type": "delta",
        "delta": StreamDelta(
            tool_round=ToolRoundInfo(
                tool_name="read_file",
                round_index=3,
                args_summary='{"path":"x"}',
                tool_call_id="call-1",
            )
        ),
    })
    bus.emit({
        "type": "delta",
        "delta": StreamDelta(
            tool_result=ToolResultInfo(
                tool_name="read_file",
                tool_call_id="call-1",
                status="success",
                duration_ms=12.5,
            )
        ),
    })
    bus.emit({"type": "delta", "delta": StreamDelta(reasoning=after)})

    assert getattr(bus._replay, "_rolled", False) is True
    q = bus.subscribe()
    events = []
    while not q.empty():
        events.append(q.get_nowait())

    reasoning = []
    controls = []
    for event in events:
        delta = event["delta"]
        if delta.reasoning:
            reasoning.append(delta.reasoning)
        elif delta.tool_round is not None:
            controls.append(("round", delta.tool_round.tool_call_id))
        elif delta.tool_result is not None:
            controls.append(("result", delta.tool_result.tool_call_id))

    assert "".join(reasoning) == before + after
    assert controls == [("round", "call-1"), ("result", "call-1")]


def test_eventbus_replay_more_than_subscriber_limit_keeps_oldest_fact():
    """大量不可合并控制事实的重放也不能因 live queue 上限再次截头。"""
    bus = EventBus()
    total = EventBus._SUBSCRIBER_MAX + 77
    for i in range(total):
        bus.emit({"type": "control", "index": i})

    q = bus.subscribe()
    assert q.qsize() == total
    assert q.get_nowait() == {"type": "control", "index": 0}


def test_eventbus_replay_after_subscribe_live_only():
    """订阅后 emit → 只实时收（不重复重放）."""
    bus = EventBus()
    q = bus.subscribe()
    assert q.empty()
    bus.emit({"type": "answer_delta", "data": "live"})
    got = q.get(timeout=1.0)
    assert got["data"] == "live"
    # 不会重复收到旧事件
    assert q.empty()


def test_eventbus_subscriber_queue_bounded_keeps_terminal():
    """慢消费者不应无限吃内存；满时丢最旧但 done 必须保留。"""
    bus = EventBus()
    q = bus.subscribe()
    assert q.maxsize == EventBus._SUBSCRIBER_MAX

    for i in range(EventBus._SUBSCRIBER_MAX + 200):
        bus.emit({"type": "delta", "i": i})
    bus.emit({"type": "done", "result": "FINAL"})

    assert q.qsize() <= EventBus._SUBSCRIBER_MAX
    events = []
    while not q.empty():
        events.append(q.get_nowait())
    assert events[-1] == {"type": "done", "result": "FINAL"}
    assert events[0].get("i", 0) > 0, "队列超限后应淘汰最旧 delta"


def test_background_active_blocks_workspace_switch(build_test_engine, tmp_path):
    """EVO-20260920（灵活切换）: 后台handle存续期间可切换 workspace；run 完成后
    旧分区仍是唯一 session 落点（sid 归属 pin 保证落盘不漂移）。"""
    from llm_loop.llm.client import LLMResponse, StreamDelta

    engine, fake = build_test_engine([])
    workspace_a = tmp_path / "workspace-a"
    workspace_b = tmp_path / "workspace-b"
    workspace_a.mkdir()
    workspace_b.mkdir()
    engine.set_workspace(str(workspace_a), "ws-a")
    sid = engine.session.create()
    root_a = engine.session.root
    release = threading.Event()

    def slow_stream(**_kwargs):
        yield StreamDelta(text="A")
        assert release.wait(5), "test release timeout"
        yield StreamDelta(text="B")
        return LLMResponse(content="AB", tool_calls=[], provider="fake")

    fake.chat_stream = slow_stream
    runner = BackgroundRunner(engine)
    engine.runner = runner
    handle, q = runner.start(sid, "hello")
    assert handle is not None and q is not None
    first = q.get(timeout=5)
    assert first["type"] == "delta" and first["delta"].text == "A"

    try:
        # EVO-20260920: 切换成功（不再 fail-fast），run 不被打断。
        engine.set_workspace(str(workspace_b), "ws-b")
        assert engine.session.root != root_a
        assert engine.session.load(sid) is not None
    finally:
        release.set()

    deadline = time.time() + 5
    while runner.is_running(sid) and time.time() < deadline:
        time.sleep(0.01)
    assert runner.is_running(sid) is False
    assert handle.status == "done"
    # 切换后 load 经归属 pin 仍读到原分区会话
    stored = engine.session.load(sid)
    assert any(m.role == "assistant" and "AB" in m.content for m in stored.messages)
    assert not (engine.settings.sessions_dir / "ws-b" / f"{sid}.json").exists()


def test_live_interjection_reaches_same_run_before_stale_final_settles(build_test_engine):
    """Human steer arriving during provider output continues the same run at a safe boundary."""
    from llm_loop.core.trace_leak.ingress_token import issue_ingress
    from llm_loop.llm.client import LLMResponse, StreamDelta

    engine, fake = build_test_engine([])
    sid = engine.session.create()
    first_provider_entered = threading.Event()
    release_first = threading.Event()
    received = threading.Event()
    calls: list[list[dict]] = []

    def controlled_stream(**kwargs):
        messages = list(kwargs.get("messages") or [])
        calls.append(messages)
        if len(calls) == 1:
            first_provider_entered.set()
            yield StreamDelta(text="旧回答")
            assert release_first.wait(5), "test release timeout"
            return LLMResponse(content="旧回答", tool_calls=[], provider="fake")
        yield StreamDelta(text="新回答")
        return LLMResponse(content="新回答", tool_calls=[], provider="fake")

    fake.chat_stream = controlled_stream
    runner = BackgroundRunner(engine)
    engine.runner = runner
    handle, q = runner.start(sid, "原始问题", ingress=issue_ingress("web"))
    assert handle is not None and q is not None
    assert first_provider_entered.wait(5)

    assert runner.enqueue_interjection(
        sid,
        {
            "queue_id": "q-live-steer",
            "message": "改按新要求继续",
            "attachment_facts": [],
            "_ingress": issue_ingress("web"),
            "_on_received": received.set,
        },
    )
    release_first.set()

    deadline = time.time() + 5
    events: list[dict] = []
    while time.time() < deadline:
        event = q.get(timeout=5)
        events.append(event)
        if event["type"] == "done":
            break

    assert received.wait(1)
    assert len(calls) == 2, "late steer must prevent the stale no-tool response from settling"
    second_users = [m.get("content") for m in calls[1] if m.get("role") == "user"]
    assert "改按新要求继续" in second_users
    assert events[-1]["type"] == "done"
    assert events[-1]["result"].final_answer == "新回答"
    stored = engine.session.load(sid)
    assert any(m.role == "user" and m.content == "改按新要求继续" for m in stored.messages)


def test_submission_correlation_is_bound_to_actual_run_registration():
    engine = FakeEngine(delay=0.05)
    runner = BackgroundRunner(engine, enabled=True)
    token = "c" * 32
    handle, q = runner.start("submission-session", "hello", submission_id=token)
    assert handle is not None and q is not None
    assert runner.get_submission_handle(token, "submission-session") == {
        "session_id": "submission-session", "run_generation": handle.run_generation,
        "submission_id": token,
    }
    assert runner.get_submission_handle("d" * 32) is None
    assert runner.get_submission_handle(token, "wrong-session") is None
    # A busy submission cannot replace the accepted request's correlation.
    assert runner.start("submission-session", "other", submission_id="d" * 32) == (None, None)
    assert runner.get_submission_handle("d" * 32) is None
    _drain(q, 4)
    deadline = time.monotonic() + 2
    while runner.is_running("submission-session") and time.monotonic() < deadline:
        time.sleep(0.01)
    assert runner.get_submission_handle(token) is None
    assert engine.called == 1


def test_handled_incomplete_run_is_not_successful_queue_terminal():
    class HandledErrorEngine(FakeEngine):
        def run_stream(self,*args,**kwargs):
            yield SimpleNamespace(text="",reasoning="",tool_round=None)
            return SimpleNamespace(final_answer="provider failed",run_incomplete=True,run_end_reason="llm_error")
    r=BackgroundRunner(HandledErrorEngine())
    terminals=[]
    handle,q=r.start("s-handled-error","hi",terminal_callback=lambda status,detail:terminals.append((status,detail)))
    assert _drain(q,2)[-1]["type"]=="done"  # keep existing SSE result contract
    assert terminals==[("failed","run_incomplete:llm_error")]
