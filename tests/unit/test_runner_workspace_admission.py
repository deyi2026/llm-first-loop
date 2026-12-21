"""Distinct epoch-bound Run admissions must not be lost to short workspace locks."""

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from llm_loop.core.loop.runner import BackgroundRunner, WorkspaceAdmissionBusyError
from llm_loop.workspace.store import WorkspaceChangedError


class _ObservedGuard:
    def __init__(self):
        self.lock = threading.RLock()
        self.condition = threading.Condition()
        self.attempts = 0

    def acquire(self, blocking=True, timeout=-1):
        with self.condition:
            self.attempts += 1
            self.condition.notify_all()
        return self.lock.acquire(blocking=blocking, timeout=timeout)

    def release(self):
        self.lock.release()

    def wait_attempts(self, count):
        with self.condition:
            return self.condition.wait_for(lambda: self.attempts >= count, timeout=0.8)


class _Engine:
    def __init__(self):
        self._workspace_transition_guard = _ObservedGuard()
        self._workspace_epoch = 1
        self.finish = threading.Event()

    def run_stream(self, session_id, user_text, model=None):
        assert self.finish.wait(5)
        yield SimpleNamespace(text="ok")
        return SimpleNamespace(session_id=session_id, final_answer="ok")


@pytest.mark.parametrize("count", [4, 8])
def test_epoch_bound_distinct_runs_wait_for_short_workspace_snapshot(count):
    engine = _Engine()
    runner = BackgroundRunner(engine, enabled=True)
    guard = engine._workspace_transition_guard
    with ThreadPoolExecutor(max_workers=count) as pool:
        guard.lock.acquire()
        try:
            futures = [
                pool.submit(runner.start, f"s-{i}", "go", expected_workspace_epoch=1)
                for i in range(count)
            ]
            assert guard.wait_attempts(count)
        finally:
            guard.lock.release()
        try:
            started = [future.result(timeout=3) for future in futures]
            assert all(handle is not None and q is not None for handle, q in started)
            assert runner.start("s-0", "duplicate", expected_workspace_epoch=1) == (None, None)
        finally:
            engine.finish.set()
        for _, q in started:
            assert q.get(timeout=5)["type"] == "delta"
            assert q.get(timeout=5)["type"] == "done"


def test_epoch_change_while_waiting_refuses_old_workspace():
    engine = _Engine()
    runner = BackgroundRunner(engine, enabled=True)
    guard = engine._workspace_transition_guard
    with ThreadPoolExecutor(max_workers=1) as pool:
        guard.lock.acquire()
        try:
            future = pool.submit(runner.start, "old", "go", expected_workspace_epoch=1)
            assert guard.wait_attempts(1)
            engine._workspace_epoch = 2
        finally:
            guard.lock.release()
        with pytest.raises(WorkspaceChangedError):
            future.result(timeout=3)
    assert not runner.is_running("old")


def test_unbound_start_still_fails_closed_under_workspace_contention():
    engine = _Engine()
    runner = BackgroundRunner(engine, enabled=True)
    guard = engine._workspace_transition_guard
    with ThreadPoolExecutor(max_workers=1) as pool:
        guard.lock.acquire()
        try:
            future = pool.submit(runner.start, "unbound", "go")
            assert future.result(timeout=0.8) == (None, None)
        finally:
            guard.lock.release()
    assert not runner.is_running("unbound")



def test_epoch_bound_wait_is_bounded_and_fail_closed(monkeypatch):
    from llm_loop.core.loop import runner as runner_module

    monkeypatch.setattr(runner_module, "_WORKSPACE_ADMISSION_WAIT_S", 0.05)
    engine = _Engine()
    runner = BackgroundRunner(engine, enabled=True)
    guard = engine._workspace_transition_guard
    with ThreadPoolExecutor(max_workers=1) as pool:
        guard.lock.acquire()
        try:
            future = pool.submit(runner.start, "held", "go", expected_workspace_epoch=1)
            with pytest.raises(WorkspaceAdmissionBusyError):
                future.result(timeout=0.8)
        finally:
            guard.lock.release()
    assert not runner.is_running("held")


def test_epoch_bound_burst_outlives_former_one_second_contention_budget():
    """实机 8 路并发 new_session 的 snapshot 排队可超过旧 1.0s 上限：epoch-bound 准入必须全部成功。

    旧实现（_WORKSPACE_ADMISSION_WAIT_S=1.0）在 guard 被持有 1.2s 时全部返回
    (None, None)（被误报为 session_busy）；现在必须等到锁释放并正常准入。
    """
    engine = _Engine()
    runner = BackgroundRunner(engine, enabled=True)
    guard = engine._workspace_transition_guard
    holding = threading.Event()

    def hold_guard_then_release():
        guard.lock.acquire()
        holding.set()
        time.sleep(1.2)
        guard.lock.release()

    holder = threading.Thread(target=hold_guard_then_release, daemon=True)
    holder.start()
    assert holding.wait(1.0)
    try:
        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = [
                pool.submit(runner.start, f"burst-{i}", "go", expected_workspace_epoch=1)
                for i in range(8)
            ]
            started = [future.result(timeout=5) for future in futures]
            assert all(handle is not None and q is not None for handle, q in started)
    finally:
        engine.finish.set()
    holder.join(timeout=2.0)
    for _, q in started:
        assert q.get(timeout=5)["type"] == "delta"
        assert q.get(timeout=5)["type"] == "done"
