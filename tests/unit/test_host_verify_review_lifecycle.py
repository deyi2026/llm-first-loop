"""R6 独审记录生命周期：TTL 与重启都不得消除独立审查义务。

每个用例都走真实 HostVerifyAuthority 入口（start_review / start_local_validation /
plan_local_validation / merge_review_start 工具回执），不锁死内部实现形状。
"""

from __future__ import annotations

import dataclasses
import json
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from llm_loop.core.message import ToolResultStatus
from llm_loop.core.run_context import current_session_id
from llm_loop.introspection.host_verify_issuer import (
    HostVerifyAuthority,
    HostVerifyError,
    MergeReviewStartTool,
)
from llm_loop.introspection.lane import LaneStore
from llm_loop.tools.escalation import EscalationStore

PARENT = "owner-session"
REVIEWER = "glm/glm-5.3-flash"
CHILD = "subagent-test-review"


def git(repo: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()


def review_answer(lane_id: str, base: str, head: str, *, verdict: str = "PASS") -> str:
    payload = {
        "gate": "merge", "verdict": verdict, "p0": 0, "p1": 0,
        "lane_id": lane_id, "base_sha": base, "head_sha": head,
    }
    if verdict != "PASS":
        payload["p0"] = 1
        payload["findings"] = [{
            "severity": "P0", "path": "README.md", "line": 1,
            "summary": "blocking defect",
            "evidence": "README.md:1 breaks the reviewed contract",
        }]
    return json.dumps(payload)


class FakeRunner:
    """Process-local runner double: terminal facts exist only while this object does."""

    def __init__(self, *, terminal: dict | None = None, running: bool = False) -> None:
        self.terminal = terminal
        self.running = running
        self.start_calls = 0
        self.started: dict = {}

    def start(self, **kwargs):
        self.start_calls += 1
        self.started = kwargs
        return {"accepted": True, "child_id": CHILD, "model": REVIEWER}

    def review_terminal_current(self, child_id, parent):
        if child_id != CHILD or parent != PARENT:
            return None
        return self.terminal

    def result_current(self, child_id, wait_seconds=0.0):
        if child_id != CHILD:
            return False, "child handle 不存在", {}
        if self.running:
            return True, "ok", {
                "child_id": child_id, "parent_id": PARENT, "state": "running",
                "local_active": True, "cancel_requested": False, "result": None,
            }
        if self.terminal is not None:
            return True, "ok", {
                "child_id": child_id, "parent_id": PARENT, "state": "completed",
                "local_active": True, "cancel_requested": False, "result": None,
            }
        # A restarted process holds no handle and no trusted terminal.
        return True, "ok", {
            "child_id": child_id, "parent_id": PARENT, "state": "orphaned",
            "local_active": False, "cancel_requested": False, "result": None,
        }


@pytest.fixture
def candidate(tmp_path):
    """A genuine low-risk documentation candidate that is local-validation eligible."""
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    git(repo, "config", "user.email", "test@example.org")
    git(repo, "config", "user.name", "Test")
    (repo / "a.txt").write_text("one\n", encoding="utf-8")
    git(repo, "add", "a.txt")
    git(repo, "commit", "-m", "base")
    (repo / "README.md").write_text("Original documentation.\n", encoding="utf-8")
    git(repo, "add", "README.md")
    git(repo, "commit", "-m", "documentation base")
    base = git(repo, "rev-parse", "HEAD")
    worktree = tmp_path / "lane"
    git(repo, "worktree", "add", "-b", "fix/host-verify-lifecycle", str(worktree), base)
    (worktree / "README.md").write_text("Updated documentation.\n", encoding="utf-8")
    git(worktree, "add", "README.md")
    git(worktree, "commit", "-m", "documentation correction")
    head = git(worktree, "rev-parse", "HEAD")
    audit = tmp_path / "data" / "audit"
    store = LaneStore(audit)
    lane = store.create(
        branch="fix/host-verify-lifecycle", worktree=str(worktree),
        base_main_sha=base, goal_id="goal-test", paths=["README.md"],
    )
    store.update(lane.lane_id, expected_version=1, status="verifying", head_sha=head)
    escalation = EscalationStore(audit / "escalation_requests.json")
    tok = current_session_id.set(PARENT)
    try:
        yield {
            "repo": repo, "worktree": worktree, "audit": audit, "lane_id": lane.lane_id,
            "base": base, "head": head, "escalation": escalation,
        }
    finally:
        current_session_id.reset(tok)


def build_authority(candidate, runner):
    return HostVerifyAuthority(
        audit_dir=candidate["audit"], repo_root=candidate["repo"], runner=runner,
        escalation_store=candidate["escalation"], reviewer_models_raw=REVIEWER,
    )


def answer_for(candidate, verdict: str = "PASS") -> str:
    return review_answer(
        candidate["lane_id"], candidate["base"], candidate["head"], verdict=verdict,
    )


def terminal_for(candidate, verdict: str = "PASS") -> dict:
    return {"review_isolated": True, "final_answer": answer_for(candidate, verdict)}


def expire(authority, child_id: str, seconds: int = 7200) -> None:
    frozen = authority._reviews[child_id]
    authority._reviews[child_id] = dataclasses.replace(frozen, created=frozen.created - seconds)


def test_low_risk_candidate_without_obligation_still_validates(candidate):
    """双向：原本合格的本地验证不受新判据影响。"""
    runner = FakeRunner()
    authority = build_authority(candidate, runner)
    out = authority.start_local_validation(candidate["lane_id"])
    assert out["local_validation_only"] is True
    assert runner.start_calls == 0


def test_restart_does_not_clear_independent_review_obligation(candidate):
    """R6.2：进程重启清空进程内记录后，不得获得原本不具备的 local_validation 资格。"""
    first = build_authority(candidate, FakeRunner())
    started = first.start_review(candidate["lane_id"])
    assert started["child_id"] == CHILD
    restarted = build_authority(candidate, FakeRunner())
    with pytest.raises(HostVerifyError, match="independent_review_obligation_unknown_after_restart"):
        restarted.start_local_validation(candidate["lane_id"])


def test_revise_verdict_never_downgrades_to_local_validation(candidate):
    authority = build_authority(candidate, FakeRunner(terminal=terminal_for(candidate, "REVISE")))
    authority.start_review(candidate["lane_id"])
    with pytest.raises(HostVerifyError, match="independent_review_verdict_requires_rereview"):
        authority.start_local_validation(candidate["lane_id"])


def test_expired_revise_still_blocks_local_validation_and_survives_restart(candidate):
    authority = build_authority(candidate, FakeRunner(terminal=terminal_for(candidate, "REVISE")))
    out = authority.start_review(candidate["lane_id"])
    expire(authority, out["child_id"])
    with pytest.raises(HostVerifyError, match="independent_review_verdict_requires_rereview"):
        authority.start_local_validation(candidate["lane_id"])
    restarted = build_authority(candidate, FakeRunner())
    with pytest.raises(HostVerifyError, match="independent_review_verdict_requires_rereview"):
        restarted.start_local_validation(candidate["lane_id"])


def test_expired_settled_pass_stays_trusted_reuse_and_never_local_validation(candidate):
    """R6.4：已结清 PASS 的**证据**时钟不设上限（执行窗口与审批时钟独立）——
    超时后仍按可信复用处理，绝不降级为 local_validation，也不得另起 Reviewer。

    旧断言 ``independent_review_expired_rereview_required`` 与真实安全边界不符：
    过期只作用于**未完成单元**（见下一用例）；已结清 PASS 的有效性由精确冻结身份
    （lane/base/head/worktree/diff_sha256）绑定决定，不由时间决定。
    """
    runner = FakeRunner(terminal=terminal_for(candidate))
    authority = build_authority(candidate, runner)
    out = authority.start_review(candidate["lane_id"])
    expire(authority, out["child_id"])
    obligation = authority.plan_local_validation(candidate["lane_id"])["independent_review_obligation"]
    assert obligation["state"] == "pass"
    assert obligation["reason_code"] == "independent_review_pass_use_trusted_reuse"
    with pytest.raises(HostVerifyError, match="independent_review_pass_use_trusted_reuse"):
        authority.start_local_validation(candidate["lane_id"])
    again = authority.start_review(candidate["lane_id"])
    assert again["child_id"] == out["child_id"] and again.get("resumed_terminal") is True
    assert runner.start_calls == 1, "可信复用不得另起 Reviewer"


def test_expired_incomplete_unit_still_requires_rereview_not_local_validation(candidate):
    """未完成单元已过执行窗口 → 必须重审；义务不因超时消失，也不得降级本地验证。"""
    runner = FakeRunner()  # 无可信终态（orphaned）
    authority = build_authority(candidate, runner)
    out = authority.start_review(candidate["lane_id"])
    expire(authority, out["child_id"])
    obligation = authority.plan_local_validation(candidate["lane_id"])["independent_review_obligation"]
    assert obligation["state"] == "expired"
    assert obligation["reason_code"] == "independent_review_expired_rereview_required"
    with pytest.raises(HostVerifyError, match="independent_review_expired_rereview_required"):
        authority.start_local_validation(candidate["lane_id"])


def test_disk_pass_row_without_trusted_terminal_is_not_evidence(candidate):
    """磁盘上的 PASS 本身不是证明：重启后无真实 Host 终态 → 义务未知，禁止本地验证。"""
    runner = FakeRunner(terminal=terminal_for(candidate))
    authority = build_authority(candidate, runner)
    authority.start_review(candidate["lane_id"])
    restarted = build_authority(candidate, FakeRunner())
    obligation = restarted.plan_local_validation(candidate["lane_id"])["independent_review_obligation"]
    assert obligation["state"] == "unknown_after_restart"
    with pytest.raises(HostVerifyError, match="independent_review_obligation_unknown_after_restart"):
        restarted.start_local_validation(candidate["lane_id"])


def test_policy_change_after_pass_does_not_reuse_durable_pass(candidate):
    """当前 Reviewer 模型策略变更 → 持久 PASS 不得按可信复用，必须重审/按未知处理。"""
    runner = FakeRunner(terminal=terminal_for(candidate))
    authority = build_authority(candidate, runner)
    authority.start_review(candidate["lane_id"])
    other = HostVerifyAuthority(
        audit_dir=candidate["audit"], repo_root=candidate["repo"],
        runner=FakeRunner(terminal=terminal_for(candidate)),
        escalation_store=candidate["escalation"], reviewer_models_raw="other/model",
    )
    obligation = other.plan_local_validation(candidate["lane_id"])["independent_review_obligation"]
    assert obligation["state"] != "pass", "策略变更后不得复用旧 PASS"
    with pytest.raises(HostVerifyError):
        other.start_local_validation(candidate["lane_id"])


def test_valid_pass_points_to_trusted_reuse_without_new_reviewer(candidate):
    runner = FakeRunner(terminal=terminal_for(candidate))
    authority = build_authority(candidate, runner)
    first = authority.start_review(candidate["lane_id"])
    assert first["child_id"] == CHILD and runner.start_calls == 1
    with pytest.raises(HostVerifyError, match="independent_review_pass_use_trusted_reuse"):
        authority.start_local_validation(candidate["lane_id"])
    again = authority.start_review(candidate["lane_id"])
    assert again.get("resumed_terminal") is True and again["child_id"] == first["child_id"]
    assert runner.start_calls == 1


def test_in_flight_review_keeps_must_settle_and_dedupes_reviewer(candidate):
    runner = FakeRunner(running=True)
    authority = build_authority(candidate, runner)
    first = authority.start_review(candidate["lane_id"])
    with pytest.raises(HostVerifyError, match="existing_independent_review_must_settle"):
        authority.start_local_validation(candidate["lane_id"])
    again = authority.start_review(candidate["lane_id"])
    assert again.get("resumed_running") is True and again["child_id"] == first["child_id"]
    assert runner.start_calls == 1


def test_failed_review_without_terminal_is_unavailable_not_local_validation(candidate):
    """R6.1：原审查确证失败且无可信终态 → unavailable，必须重审，不得降级为本地验证。"""

    class FailedRunner(FakeRunner):
        def result_current(self, child_id, wait_seconds=0.0):
            if child_id != CHILD:
                return False, "child handle 不存在", {}
            return True, "ok", {
                "child_id": child_id, "parent_id": PARENT, "state": "failed",
                "local_active": False, "cancel_requested": False, "result": None,
            }

    authority = build_authority(candidate, FailedRunner())
    authority.start_review(candidate["lane_id"])
    with pytest.raises(HostVerifyError, match="independent_review_unavailable_rereview_required"):
        authority.start_local_validation(candidate["lane_id"])
    obligation = authority.plan_local_validation(candidate["lane_id"])["independent_review_obligation"]
    assert obligation["state"] == "unavailable"
    assert obligation["child_id"] == CHILD and obligation["recovery"]
    # 恢复入口仍是既有正式路径：重开独立审查，不经本地验证。
    restarted = build_authority(candidate, FakeRunner(running=True))
    assert restarted.start_review(candidate["lane_id"])["child_id"] == CHILD


def test_concurrent_start_review_launches_single_reviewer(candidate):
    """R6.3：同一冻结候选的并发请求只启动一次 Reviewer；冲突方按真实原因拒绝。"""
    import threading

    runner = FakeRunner(running=True)
    entered = threading.Event()
    release = threading.Event()
    original_start = runner.start

    def slow_start(**kwargs):
        entered.set()
        assert release.wait(10), "首个 Reviewer 启动未在预算内放行"
        return original_start(**kwargs)

    runner.start = slow_start
    authority = build_authority(candidate, runner)
    outcomes: list[tuple[str, object]] = []

    def launch() -> None:
        # 新线程不继承 ContextVar；显式绑定同一 parent 身份。
        current_session_id.set(PARENT)
        try:
            outcomes.append(("ok", authority.start_review(candidate["lane_id"])))
        except HostVerifyError as exc:
            outcomes.append(("error", str(exc)))

    first = threading.Thread(target=launch)
    first.start()
    assert entered.wait(10), "首个请求未进入 Reviewer 启动"
    second = threading.Thread(target=launch)
    second.start()
    second.join(10)
    release.set()
    first.join(10)
    assert not first.is_alive() and not second.is_alive()
    assert runner.start_calls == 1
    assert sorted(kind for kind, _ in outcomes) == ["error", "ok"]
    assert next(payload for kind, payload in outcomes if kind == "ok")["child_id"] == CHILD
    assert next(payload for kind, payload in outcomes if kind == "error") == (
        "review_start_in_progress_same_candidate"
    )
    # 冲突方不得另起 Reviewer；冲突结束后按原 child 接续观察。
    again = authority.start_review(candidate["lane_id"])
    assert again.get("resumed_running") is True and again["child_id"] == CHILD
    assert runner.start_calls == 1


def test_corrupt_obligation_ledger_fails_closed(candidate):
    build_authority(candidate, FakeRunner())
    ledger = candidate["audit"] / "review_obligations.jsonl"
    assert ledger.exists()
    ledger.write_text('{"child_id": "torn"\n', encoding="utf-8")
    restarted = build_authority(candidate, FakeRunner())
    with pytest.raises(HostVerifyError, match="independent_review_obligation_unknown_after_restart"):
        restarted.start_local_validation(candidate["lane_id"])


def test_issued_independent_receipt_without_obligation_row_is_unknown(candidate):
    """账本缺失时，已签发的独立审查凭证仍不得被本地验证替换。"""
    runner = FakeRunner(terminal=terminal_for(candidate))
    authority = build_authority(candidate, runner)
    out = authority.start_review(candidate["lane_id"])
    rec = authority.request(lane_id=candidate["lane_id"], child_id=out["child_id"], scope="merge")
    approved, reason = candidate["escalation"].decide(
        rec["id"], "approved", decided_by="web:session:12345678",
        channel="web_session", expected_sha256=rec["command_sha256"],
        issue_verify=lambda row: authority.issue(row, approver="web:session:12345678"),
    )
    assert reason == "" and approved is not None
    (candidate["audit"] / "review_obligations.jsonl").unlink()
    restarted = build_authority(candidate, FakeRunner())
    with pytest.raises(HostVerifyError, match="independent_review_obligation_unknown_after_restart"):
        restarted.start_local_validation(candidate["lane_id"])


def test_plan_projects_obligation_state_reason_and_recovery(candidate):
    """UI 接线事实：状态、reason_code、原 child 与恢复入口可只读投影。"""
    authority = build_authority(candidate, FakeRunner(terminal=terminal_for(candidate, "REVISE")))
    authority.start_review(candidate["lane_id"])
    plan = authority.plan_local_validation(candidate["lane_id"])
    obligation = plan["independent_review_obligation"]
    assert obligation["state"] == "revise_or_fail"
    assert obligation["reason_code"] == "independent_review_verdict_requires_rereview"
    assert obligation["child_id"] == CHILD
    assert obligation["recovery"]
    result = MergeReviewStartTool(authority).execute(
        action="validate", lane_id=candidate["lane_id"],
    )
    assert result.status == ToolResultStatus.FAILURE
    assert "independent_review_verdict_requires_rereview" in result.content


def test_new_candidate_head_has_no_inherited_obligation(candidate):
    """义务按精确候选绑定：head 变化仍是既有恢复路径，不得误判为同一候选。"""
    authority = build_authority(candidate, FakeRunner(terminal=terminal_for(candidate, "REVISE")))
    authority.start_review(candidate["lane_id"])
    worktree = candidate["worktree"]
    (worktree / "README.md").write_text("Updated documentation again.\n", encoding="utf-8")
    git(worktree, "add", "README.md")
    git(worktree, "commit", "-m", "second correction")
    head = git(worktree, "rev-parse", "HEAD")
    lane = LaneStore(candidate["audit"]).get(candidate["lane_id"])
    LaneStore(candidate["audit"]).update(
        candidate["lane_id"], expected_version=lane["version"], head_sha=head,
    )
    out = authority.start_local_validation(candidate["lane_id"])
    assert out["local_validation_only"] is True


class SequentialRunner:
    """两轮独立审查：按序发放不同 child id，每个 child 各有自己的受信终态。

    真实账本样本：同一候选上 subagent_d0470edaf96b 判 REVISE（p1=1），随后
    subagent_de858dbd4331 判 PASS（p0=0/p1=0）。
    """

    def __init__(self, terminals: dict[str, dict]) -> None:
        self.terminals = terminals
        self.order = list(terminals)
        self.start_calls = 0

    def start(self, **kwargs):
        child = self.order[min(self.start_calls, len(self.order) - 1)]
        self.start_calls += 1
        return {"accepted": True, "child_id": child, "model": REVIEWER}

    def review_terminal_current(self, child_id, parent):
        if parent != PARENT:
            return None
        return self.terminals.get(child_id)

    def result_current(self, child_id, wait_seconds=0.0):
        if child_id not in self.terminals:
            return False, "child handle 不存在", {}
        return True, "ok", {
            "child_id": child_id, "parent_id": PARENT, "state": "completed",
            "local_active": True, "cancel_requested": False, "result": None,
        }


def review_clock(monkeypatch):
    """受控宿主墙钟：recorded_at 排序是待测对象本身。"""
    import llm_loop.introspection.host_verify_issuer as hvi

    class Clock:
        def __init__(self) -> None:
            self.now = datetime(2026, 12, 18, 10, 0, 0)

        def __call__(self):
            return self.now

        def advance(self, seconds: int) -> None:
            self.now = self.now + timedelta(seconds=seconds)

    clock = Clock()
    monkeypatch.setattr(hvi, "system_local_now", clock)
    return clock


def test_later_trusted_pass_settles_earlier_revise_on_same_candidate(candidate, monkeypatch):
    """应放：同一精确候选先 REVISE 后独立 PASS → 义务按更晚的 PASS 结清。

    修复前 ``_OBLIGATION_PRECEDENCE`` 把 revise_or_fail 排在最前，账本里更晚的
    独立 PASS 永远压不过历史 REVISE → plan 仍返回 revise_or_fail 且 child_id
    指向旧的 REVISE 子代理。
    """
    clock = review_clock(monkeypatch)
    old, later = "subagent-old-revise", "subagent-later-pass"
    runner = SequentialRunner({
        old: terminal_for(candidate, "REVISE"),
        later: terminal_for(candidate, "PASS"),
    })
    authority = build_authority(candidate, runner)
    first = authority.start_review(candidate["lane_id"])
    assert first["child_id"] == old
    stale = authority.plan_local_validation(candidate["lane_id"])["independent_review_obligation"]
    assert stale["state"] == "revise_or_fail"
    assert stale["child_id"] == old
    clock.advance(60)
    second = authority.start_review(candidate["lane_id"])
    assert second["child_id"] == later
    obligation = authority.plan_local_validation(candidate["lane_id"])["independent_review_obligation"]
    assert obligation["state"] == "pass"
    assert obligation["child_id"] == later
    assert obligation["reason_code"] == "independent_review_pass_use_trusted_reuse"


def test_unsettled_revise_without_later_pass_still_blocks(candidate, monkeypatch):
    """应拦（RULE-AI-35 双向）：真实未结清的 REVISE（无后续可信 PASS）仍拦。"""
    review_clock(monkeypatch)
    only = "subagent-only-revise"
    authority = build_authority(
        candidate, SequentialRunner({only: terminal_for(candidate, "REVISE")}),
    )
    authority.start_review(candidate["lane_id"])
    obligation = authority.plan_local_validation(candidate["lane_id"])["independent_review_obligation"]
    assert obligation["state"] == "revise_or_fail"
    assert obligation["child_id"] == only
    assert obligation["reason_code"] == "independent_review_verdict_requires_rereview"
    with pytest.raises(HostVerifyError, match="independent_review_verdict_requires_rereview"):
        authority.start_local_validation(candidate["lane_id"])


def test_same_second_pass_does_not_settle_revise(candidate, monkeypatch):
    """同秒并列无法证明「更晚」→ 退回既有最严格优先（fail-closed，不得结清）。"""
    review_clock(monkeypatch)  # 不推进时钟：两次观测共用同一 recorded_at
    old, later = "subagent-old-revise", "subagent-later-pass"
    runner = SequentialRunner({
        old: terminal_for(candidate, "REVISE"),
        later: terminal_for(candidate, "PASS"),
    })
    authority = build_authority(candidate, runner)
    authority.start_review(candidate["lane_id"])
    authority.plan_local_validation(candidate["lane_id"])
    authority.start_review(candidate["lane_id"])
    obligation = authority.plan_local_validation(candidate["lane_id"])["independent_review_obligation"]
    assert obligation["state"] == "revise_or_fail"
    assert obligation["child_id"] == old


class _RestartRunner:
    """重启后的 runner：无进程内句柄，逐 child 返回受信终态或 running 事实。"""

    def __init__(self, terminals: dict[str, dict], running: str) -> None:
        self.terminals = terminals
        self.running = running
        self.start_calls = 0

    def start(self, **kwargs):
        self.start_calls += 1
        return {"accepted": True, "child_id": self.running, "model": REVIEWER}

    def review_terminal_current(self, child_id, parent):
        if parent != PARENT:
            return None
        return self.terminals.get(child_id)

    def result_current(self, child_id, wait_seconds=0.0):
        if child_id == self.running:
            return True, "ok", {
                "child_id": child_id, "parent_id": PARENT, "state": "running",
                "local_active": True, "cancel_requested": False, "result": None,
            }
        if child_id not in self.terminals:
            return False, "child handle 不存在", {}
        return True, "ok", {
            "child_id": child_id, "parent_id": PARENT, "state": "completed",
            "local_active": True, "cancel_requested": False, "result": None,
        }


def test_later_non_pass_state_after_pass_blocks_settlement(candidate, monkeypatch):
    """复审 P1 共存场景：PASS 之后还有更晚的非 PASS 义务态 → 不得被结清吞掉。

    同一精确候选：REVISE(t0) → 独立 PASS(t1) → 重启后在途审查(t2)。修复前的结清
    早退只看「最新 PASS 晚于最新 REVISE」，会跳过 t2 的 in_flight 并返回 pass，
    违反 L123「阻断性结论与未知义务绝不被更新的记录覆盖」。
    """
    clock = review_clock(monkeypatch)
    old, later = "subagent-old-revise", "subagent-later-pass"
    first = build_authority(candidate, SequentialRunner({
        old: terminal_for(candidate, "REVISE"),
        later: terminal_for(candidate, "PASS"),
    }))
    assert first.start_review(candidate["lane_id"])["child_id"] == old
    observed = first.plan_local_validation(candidate["lane_id"])["independent_review_obligation"]
    assert observed["state"] == "revise_or_fail"
    clock.advance(60)
    assert first.start_review(candidate["lane_id"])["child_id"] == later
    settled = first.plan_local_validation(candidate["lane_id"])["independent_review_obligation"]
    assert settled["state"] == "pass"

    clock.advance(60)  # t2 > t1 > t0：重启后在途审查晚于 PASS
    restart_child = "subagent-after-restart"
    restarted = build_authority(candidate, _RestartRunner(
        {old: terminal_for(candidate, "REVISE"), later: terminal_for(candidate, "PASS")},
        restart_child,
    ))
    assert restarted.start_review(candidate["lane_id"])["child_id"] == restart_child
    obligation = restarted.plan_local_validation(candidate["lane_id"])["independent_review_obligation"]
    assert obligation["state"] == "revise_or_fail"
    assert obligation["child_id"] == old
    assert obligation["reason_code"] == "independent_review_verdict_requires_rereview"


# ── 进程重启后 stale in_flight 义务的可恢复性（更晚可信 PASS 结清）────────────────


def _write_ledger(candidate, *rows: dict) -> None:
    path = candidate["audit"] / "review_obligations.jsonl"
    path.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
        encoding="utf-8",
    )


def _ledger_row(candidate, child: str, state: str, recorded_at: str | None) -> dict:
    row = {
        "child_id": child, "lane_id": candidate["lane_id"], "base": candidate["base"],
        "head": candidate["head"], "parent": PARENT, "model": REVIEWER, "state": state,
    }
    if recorded_at is not None:
        row["recorded_at"] = recorded_at
    return row


def test_later_trusted_pass_settles_stale_in_flight_after_restart(candidate, monkeypatch):
    """应放：进程重启遗留的 in_flight 义务被同候选更晚的可信独立 PASS 结清。

    修复前该旧 in_flight 行被投影成 unknown_after_restart 并因优先级排在 pass 前
    永久阻断（恢复指引「重开独立审查」无法兑现）。
    """
    clock = review_clock(monkeypatch)
    stale, later = "subagent-stale-in-flight", "subagent-later-pass"

    class _StaleRunner(FakeRunner):
        def start(self, **kwargs):
            self.start_calls += 1
            return {"accepted": True, "child_id": stale, "model": REVIEWER}

    first = build_authority(candidate, _StaleRunner())
    assert first.start_review(candidate["lane_id"])["child_id"] == stale  # in_flight @t0
    clock.advance(60)

    class _RestartRunner(FakeRunner):
        def start(self, **kwargs):
            self.start_calls += 1
            return {"accepted": True, "child_id": later, "model": REVIEWER}

        def review_terminal_current(self, child_id, parent):
            if child_id == later and parent == PARENT:
                return terminal_for(candidate)
            return None

        def result_current(self, child_id, wait_seconds=0.0):
            if child_id == later:
                return True, "ok", {
                    "child_id": child_id, "parent_id": PARENT, "state": "completed",
                    "local_active": True, "cancel_requested": False, "result": None,
                }
            return False, "child handle 不存在", {}

    restarted = build_authority(candidate, _RestartRunner())
    assert restarted.start_review(candidate["lane_id"])["child_id"] == later  # in_flight @t1
    obligation = restarted.plan_local_validation(candidate["lane_id"])["independent_review_obligation"]
    assert obligation["state"] == "pass"
    assert obligation["child_id"] == later
    assert obligation["reason_code"] == "independent_review_pass_use_trusted_reuse"
    # 结清不是本地验证资格：仍必须走既有可信复用/签发入口。
    with pytest.raises(HostVerifyError, match="independent_review_pass_use_trusted_reuse"):
        restarted.start_local_validation(candidate["lane_id"])


@pytest.mark.parametrize("stale_state", ["in_flight", "unavailable"])
def test_later_pass_settles_durable_non_conclusion_obligations(candidate, stale_state):
    """应放（账本投影）：旧 in_flight / unavailable 义务同样被严格更晚 PASS 结清。"""
    _write_ledger(
        candidate,
        _ledger_row(candidate, "subagent-stale-old", stale_state, "2026-12-20T21:44:22+08:00"),
        _ledger_row(candidate, "subagent-later-pass", "pass", "2026-12-20T22:26:59+08:00"),
    )
    authority = build_authority(candidate, FakeRunner())
    obligation = authority.plan_local_validation(candidate["lane_id"])["independent_review_obligation"]
    assert obligation["state"] == "pass"
    assert obligation["child_id"] == "subagent-later-pass"


@pytest.mark.parametrize("stale_at, pass_at", [
    ("2026-12-20T21:44:22+08:00", "2026-12-20T21:44:22+08:00"),  # 同秒并列
    ("2026-12-20T21:44:22+08:00", "2026-12-20T21:44:21+08:00"),  # PASS 更早
    ("2026-12-20T21:44:22+08:00", None),                          # PASS 缺时间戳
    (None, "2026-12-20T22:26:59+08:00"),                          # 旧义务缺时间戳
])
def test_pass_not_strictly_later_does_not_settle_stale_in_flight(candidate, stale_at, pass_at):
    """应拦：无法证明「更晚」（同秒/更早/缺时间戳）一律维持阻断（fail-closed）。"""
    _write_ledger(
        candidate,
        _ledger_row(candidate, "subagent-stale-old", "in_flight", stale_at),
        _ledger_row(candidate, "subagent-later-pass", "pass", pass_at),
    )
    authority = build_authority(candidate, FakeRunner())
    obligation = authority.plan_local_validation(candidate["lane_id"])["independent_review_obligation"]
    assert obligation["state"] == "unknown_after_restart"
    with pytest.raises(HostVerifyError, match="independent_review_obligation_unknown_after_restart"):
        authority.start_local_validation(candidate["lane_id"])


def test_newer_non_conclusion_state_after_pass_blocks_settlement(candidate):
    """应拦：PASS 之后还有更晚的非 PASS 义务态（新 in_flight）→ 不得结清（L123）。"""
    _write_ledger(
        candidate,
        _ledger_row(candidate, "subagent-stale-old", "in_flight", "2026-12-20T21:44:22+08:00"),
        _ledger_row(candidate, "subagent-later-pass", "pass", "2026-12-20T22:26:59+08:00"),
        _ledger_row(candidate, "subagent-after-pass", "in_flight", "2026-12-20T22:40:00+08:00"),
    )
    authority = build_authority(candidate, FakeRunner())
    obligation = authority.plan_local_validation(candidate["lane_id"])["independent_review_obligation"]
    assert obligation["state"] == "unknown_after_restart"
    with pytest.raises(HostVerifyError, match="independent_review_obligation_unknown_after_restart"):
        authority.start_local_validation(candidate["lane_id"])
