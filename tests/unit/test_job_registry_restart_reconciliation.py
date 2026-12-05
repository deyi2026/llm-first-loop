"""L03/L04 重启/断连四类对账（JobRegistry.reconcile，纯只读）。

四类判据（设计 §11.3）：
  ① 真实执行仍在进行 → still_running：观察原 job；客户端/连接器超时不等于失败。
  ② 已完成且证据可信 → completed_trusted：按原 job_id 结算一次，不重提。
  ③ 明确未执行 → not_executed：由原授权方走受管入口接续；本接口不提交、不重放。
  ④ 结果未知 → unknown：HOLD；不得凭 PID/PGID/日志/超时接管、杀死、重启或重放。

对账本身零写副作用：不写账本、不产生新执行、不遗留锁。
"""

from __future__ import annotations

import pytest

from llm_loop.event_log.store import EventStore
from llm_loop.tools.builtin.job_registry import JobRegistry

OWNER = "owner-session"
UNLAUNCHED = "job-" + "0" * 20


class _FakeProc:
    def __init__(self, *, pid: int = 99991, exit_code: int = 0) -> None:
        self.pid = pid
        self.returncode = exit_code
        self.stdout = None
        self.stderr = None
        self.terminated = False

    def wait(self) -> int:
        return self.returncode

    def terminate(self) -> None:
        self.terminated = True
        self.returncode = -15


class _UnreadableStore(EventStore):
    def read(self, session_id):  # noqa: ANN001 - test double
        raise OSError("event log unreadable")

    def read_matching(self, session_id, predicate):  # noqa: ANN001 - test double
        raise OSError("event log unreadable")


def _registry(events) -> JobRegistry:  # noqa: ANN001 - EventStore | None
    return JobRegistry(event_store=events)


def _create(reg: JobRegistry, tmp_path, *, pid: int = 99991, exit_code: int = 0, command: str = "long") -> str:
    return reg.create(
        _FakeProc(pid=pid, exit_code=exit_code), command, session_id=OWNER,
        workspace_root=str(tmp_path), executor="execute_command",
    )


def _assert_never_acts(result: dict) -> None:
    assert result["may_takeover"] is False
    assert result["may_kill"] is False
    assert result["may_restart"] is False
    assert result["may_replay"] is False
    assert result["auto_reclaim"] is False
    assert result["client_timeout_is_failure"] is False


def test_running_job_is_observed_by_original_id_not_treated_as_failed(tmp_path):
    """① 客户端超时/断连后按原 job_id 重连：仍在进行 → 观察，不是失败。"""
    events = EventStore(tmp_path / "events", enabled=True)
    reg = _registry(events)
    job_id = _create(reg, tmp_path, command="sleep 600")

    result = reg.reconcile(job_id, session_id=OWNER)

    assert result["classification"] == "still_running"
    assert result["reason_code"] == "local_handle_active"
    assert result["observed_state"] == "running"
    assert result["job_id"] == job_id and result["local_handle"] is True
    assert result["may_observe"] is True
    assert result["may_settle"] is False and result["may_continue"] is False
    assert result["settle_once_key"] == ""
    assert result["recovery"] and result["next_check"]
    _assert_never_acts(result)

    again = reg.reconcile(job_id, session_id=OWNER)
    assert again["classification"] == "still_running"
    assert reg.active_count() == 1


def test_terminal_job_is_settled_once_across_restart(tmp_path):
    """② 已完成且证据可信 → 结算一次；重启后仍按原 job_id 结算一次。"""
    events = EventStore(tmp_path / "events", enabled=True)
    reg = _registry(events)
    job_id = _create(reg, tmp_path, exit_code=0, command="true")
    reg._watch_completion(job_id)  # noqa: SLF001 - deterministic watcher transition

    local = reg.reconcile(job_id, session_id=OWNER)
    assert local["classification"] == "completed_trusted"
    assert local["reason_code"] == "local_terminal_observed"
    assert local["may_settle"] is True and local["settle_once_key"] == job_id
    assert local["exit_code"] == 0
    _assert_never_acts(local)

    fresh = _registry(events)
    durable = fresh.reconcile(job_id, session_id=OWNER)
    assert durable["classification"] == "completed_trusted"
    assert durable["reason_code"] == "durable_terminal_recorded"
    assert durable["may_settle"] is True and durable["settle_once_key"] == job_id
    assert durable["local_handle"] is False and durable["state_durable"] is True
    _assert_never_acts(durable)


def test_orphaned_job_is_hold_and_never_taken_over(tmp_path):
    """④ 无句柄且无可信终态 → HOLD：不凭 PID/日志/超时接管、杀死、重启或重放。"""
    events = EventStore(tmp_path / "events", enabled=True)
    reg = _registry(events)
    job_id = _create(reg, tmp_path, pid=4242, command="long")

    fresh = _registry(events)
    result = fresh.reconcile(job_id, session_id=OWNER)

    assert result["classification"] == "unknown"
    assert result["reason_code"] == "orphaned_without_trusted_terminal"
    assert result["observed_state"] == "orphaned"
    assert result["may_observe"] is False
    assert result["may_settle"] is False and result["may_continue"] is False
    assert result["recovery"] and result["next_check"]
    _assert_never_acts(result)
    assert fresh.active_count() == 0
    ok, message = fresh.kill(job_id, requester_session_id=OWNER)
    assert ok is False and "auto_reclaim=false" in message


def test_cancel_requested_without_terminal_stays_hold(tmp_path):
    """④ 已请求取消但无可信终态 → 仍 HOLD。"""
    events = EventStore(tmp_path / "events", enabled=True)
    reg = _registry(events)
    job_id = _create(reg, tmp_path, command="long")
    assert reg.kill(job_id, requester_session_id=OWNER)[0] is True

    fresh = _registry(events)
    result = fresh.reconcile(job_id, session_id=OWNER)
    assert result["classification"] == "unknown"
    assert result["reason_code"] == "orphaned_without_trusted_terminal"
    assert result["cancel_requested"] is True
    _assert_never_acts(result)


def test_unlaunched_durable_job_id_is_not_executed(tmp_path):
    """③ 权威事件流确无 launch 事实 → not_executed：受管接续由原授权方决定。"""
    events = EventStore(tmp_path / "events", enabled=True)
    reg = _registry(events)
    _create(reg, tmp_path, command="other")

    result = reg.reconcile(UNLAUNCHED, session_id=OWNER)

    assert result["classification"] == "not_executed"
    assert result["reason_code"] == "no_launch_fact_in_owner_stream"
    assert result["may_continue"] is True
    assert result["may_observe"] is False and result["may_settle"] is False
    assert result["recovery"] and result["next_check"]
    _assert_never_acts(result)
    assert reg.active_count() == 1


@pytest.mark.parametrize("job_id,reason_code", [
    ("job-1", "non_durable_job_id_unverifiable"),
    ("", "job_id_required"),
])
def test_unverifiable_ids_are_hold(tmp_path, job_id, reason_code):
    """④ 非持久 id（重启后可复用）与空 id → HOLD，不得当作未执行。"""
    events = EventStore(tmp_path / "events", enabled=True)
    reg = _registry(events)
    _create(reg, tmp_path, command="other")

    result = reg.reconcile(job_id, session_id=OWNER)
    assert result["classification"] == "unknown"
    assert result["reason_code"] == reason_code
    assert result["may_continue"] is False
    _assert_never_acts(result)


def test_missing_durable_facts_are_hold(tmp_path):
    """④ 无持久事实（未配置 store）→ HOLD。"""
    reg = JobRegistry(event_store=None)
    result = reg.reconcile("job-1", session_id=OWNER)
    assert result["classification"] == "unknown"
    assert result["reason_code"] == "no_durable_facts_for_owner"
    _assert_never_acts(result)


def test_owner_mismatch_is_hold(tmp_path):
    """④ 句柄不属于请求会话 → HOLD，不泄露也不动作。"""
    events = EventStore(tmp_path / "events", enabled=True)
    reg = _registry(events)
    job_id = _create(reg, tmp_path)

    result = reg.reconcile(job_id, session_id="other-session")
    assert result["classification"] == "unknown"
    assert result["reason_code"] == "job_owner_mismatch"
    _assert_never_acts(result)


def test_skipped_corrupt_rows_are_hold(tmp_path):
    """④ 事件日志有损坏行被跳过时，不得把"读不到 launch"当成未执行。"""
    events = EventStore(tmp_path / "events", enabled=True)
    reg = _registry(events)
    _create(reg, tmp_path, command="other")
    with open(events._path(OWNER), "a", encoding="utf-8") as handle:  # noqa: SLF001
        handle.write("{not-json\n")

    result = reg.reconcile(UNLAUNCHED, session_id=OWNER)
    assert result["classification"] == "unknown"
    assert result["reason_code"] == "durable_read_skipped_rows"
    _assert_never_acts(result)


def test_unreadable_event_log_is_hold(tmp_path):
    """④ 权威读失败 → HOLD。"""
    events = _UnreadableStore(tmp_path / "events", enabled=True)
    reg = _registry(events)
    _create(reg, tmp_path, command="other")

    result = reg.reconcile(UNLAUNCHED, session_id=OWNER)
    assert result["classification"] == "unknown"
    assert result["reason_code"] == "durable_read_failed"
    _assert_never_acts(result)
