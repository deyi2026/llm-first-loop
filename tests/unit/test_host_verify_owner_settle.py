"""EVO-20261210-0138dec6：owner 失效单元义务人工结清入口的单元测试。

覆盖：owner 激活必失败（与激活同源的 authority_no_active_lease 判据）→ 审批卡
创建 → web 决策锁内 settle_issue 落 append-only 结清行（原 REVISE 行保留、
approver/probe 留痕）→ _observe_obligation 结清短路、_plan_blocked_by_verdict
解除、start 推进时该单元重派全新独立 Reviewer。应拦输入（RULE-AI-35）：
owner 有活跃 lease、探测不可用（root 缺失/绑定损坏）、owner 在场、非 REVISE 行、
重复结清、非浏览器审批、绑定/候选变更、未批准卡不产生结清行。
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from llm_loop.core.run_context import current_session_id
from llm_loop.introspection.host_verify_issuer import HostVerifyAuthority, HostVerifyError
from llm_loop.introspection.lane import LaneStore
from llm_loop.tools.escalation import EscalationStore
from llm_loop.tools.task_authority import TaskAuthorityError


def git(repo: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()


class MergeRunner:
    """单元 Reviewer 替身：verdict 可切换；终态按任务内冻结身份逐字回显。"""

    def __init__(self) -> None:
        self.tasks: dict[str, dict] = {}
        self.counter = 0
        self.verdict_overrides: dict[str, str] = {}

    def start(self, **kwargs):
        self.counter += 1
        child = f"subagent-unit-{self.counter}"
        self.tasks[child] = dict(kwargs)
        return {"accepted": True, "child_id": child, "model": kwargs.get("model")}

    def _merge_answer(self, task: str, child_id: str) -> str:
        verdict = self.verdict_overrides.get(child_id, "PASS")
        facts: dict[str, object] = {}
        for line in task.splitlines():
            for key in ("lane_id", "base_sha", "head_sha", "plan_id", "batch_kind",
                        "batch_paths_sha256", "batch_diff_sha256", "frozen_diff_sha256"):
                if line.startswith(key + "="):
                    facts[key] = line.split("=", 1)[1]
        facts["batch_index"] = int(task.split("batch_index=", 1)[1].split("\n", 1)[0])
        facts["full_diff_sha256"] = facts.pop("frozen_diff_sha256", "")
        payload: dict[str, object] = {
            "gate": "merge", "verdict": verdict, "p0": 0, "p1": 0,
            "lane_id": facts.get("lane_id"), "base_sha": facts.get("base_sha"),
            "head_sha": facts.get("head_sha"),
        }
        for key in ("plan_id", "batch_kind", "batch_index", "batch_paths_sha256",
                    "batch_diff_sha256", "full_diff_sha256"):
            payload[key] = facts.get(key)
        if verdict != "PASS":
            payload["p1"] = 1
            payload["findings"] = [{
                "severity": "P1", "path": "src/a.py", "line": 1,
                "summary": "unchecked input reaches eval",
                "evidence": "a.py:1 eval(user_input) runs attacker-controlled text",
            }]
        return json.dumps(payload)

    def review_terminal_current(self, child_id, parent):
        if parent != "backup-session" or child_id not in self.tasks:
            return None
        return {"review_isolated": True,
                "final_answer": self._merge_answer(
                    str(self.tasks[child_id].get("task") or ""), child_id)}


class FakeRootOwnedTaskAuthority:
    """owner 激活探测替身：mode 决定 discover_for_session 行为。"""

    def __init__(self, mode: str = "no_active_lease") -> None:
        self.mode = mode
        self.probed: list[str] = []

    def discover_for_session(self, session_id: str):
        self.probed.append(session_id)
        if self.mode == "no_active_lease":
            raise TaskAuthorityError("authority_no_active_lease")
        if self.mode == "broken":
            raise TaskAuthorityError("authority_binding_invalid")
        return object()  # 有活跃 lease


@pytest.fixture
def settle_host(tmp_path, monkeypatch):
    # 分批机制夹具（8 路径 × 60K，冻结 diff ≈482K）：冻结上限提到 1M 后该规模在生产
    # 配置下走单审；本夹具只测分批单元的结清/重派机制，故把阈值钉回 400K。
    import llm_loop.introspection.host_verify_issuer as hvi

    monkeypatch.setattr(hvi, "_FROZEN_DIFF_LIMIT", 400_000)
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    git(repo, "config", "user.email", "test@example.org")
    git(repo, "config", "user.name", "Test")
    names = [f"src/f{i}.py" for i in range(8)]
    for name in names:
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("base\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "base")
    base = git(repo, "rev-parse", "HEAD")
    git(repo, "update-ref", "refs/remotes/origin/main", base)
    worktree = tmp_path / "lane"
    git(repo, "worktree", "add", "-b", "fix/owner-settle", str(worktree))
    for name in names:
        (worktree / name).write_text("".join("x" * 1000 + "\n" for _ in range(60)),
                                     encoding="utf-8")
    git(worktree, "add", ".")
    git(worktree, "commit", "-m", "big")
    head = git(worktree, "rev-parse", "HEAD")
    audit = tmp_path / "data" / "audit"
    lane_store = LaneStore(audit)
    lane = lane_store.create(
        branch="fix/owner-settle", worktree=str(worktree),
        base_main_sha=base, goal_id="goal-test", paths=names,
        owner_session_id="owner-session",
    )
    lane_store.update(lane.lane_id, expected_version=1, status="verifying", head_sha=head)
    escalation = EscalationStore(audit / "escalation_requests.json")
    runner = MergeRunner()
    authority = HostVerifyAuthority(
        audit_dir=audit, repo_root=repo, runner=runner, escalation_store=escalation,
        reviewer_models_raw="glm/glm-5.3-flash",
    )
    fake = FakeRootOwnedTaskAuthority()
    (tmp_path / "authority-root").mkdir(exist_ok=True)  # 实现要求 root 存在
    monkeypatch.setattr("llm_loop.tools.task_runtime._installed_authority_root",
                        lambda: tmp_path / "authority-root")
    monkeypatch.setattr("llm_loop.tools.task_authority.RootOwnedTaskAuthority",
                        lambda root: fake)
    tok = current_session_id.set("backup-session")
    try:
        yield authority, runner, lane.lane_id, repo, audit, str(worktree), fake, escalation
    finally:
        current_session_id.reset(tok)


def _ledger_rows(audit: Path) -> list[dict]:
    path = audit / "review_obligations.jsonl"
    return [json.loads(line) for line in
            path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _revise_first_unit(authority, runner, lane_id) -> str:
    out = authority.start_review(lane_id)
    victim = out["spawned"][0]["child_id"]
    runner.verdict_overrides[victim] = "REVISE"
    assert authority._observe_obligation(
        victim, authority._reviews[victim], "backup-session",
    ) == "revise_or_fail"
    return victim


def _request_settle(authority, lane_id, victim) -> dict:
    return authority.request_owner_unavailable_settle(
        lane_id, victim, "owner 唤醒失败（authority_no_active_lease），"
        "counter_review 不可达；pair 反证材料已留档")


def test_request_creates_pending_card_without_settling(settle_host):
    authority, runner, lane_id, repo, audit, worktree, fake, escalation = settle_host
    victim = _revise_first_unit(authority, runner, lane_id)
    rec = _request_settle(authority, lane_id, victim)
    assert rec["status"] == "pending"
    assert rec["request_kind"] == "obligation_settle"
    frozen = rec["host_request"]
    assert frozen["host_child_id"] == victim
    assert frozen["host_owner_session_id"] == "owner-session"
    assert frozen["host_probe_reason"] == "authority_no_active_lease"
    assert fake.probed == ["owner-session"]
    states = [row.get("state") for row in _ledger_rows(audit)]
    assert "owner_unavailable_settled" not in states  # 未批准不结清


def test_settle_issue_flips_ledger_and_redispatches_on_start(settle_host):
    authority, runner, lane_id, repo, audit, worktree, fake, escalation = settle_host
    victim = _revise_first_unit(authority, runner, lane_id)
    rec = _request_settle(authority, lane_id, victim)
    rows_before = len(_ledger_rows(audit))
    receipt = authority.settle_issue(dict(rec), approver="web:session:0123456789abcdef")
    assert receipt == f"owner_settled:{victim}"
    rows = _ledger_rows(audit)
    assert len(rows) == rows_before + 1  # append-only：一行结清，旧行原样保留
    assert any(row.get("state") == "revise_or_fail" for row in rows)
    last = rows[-1]
    assert last["state"] == "owner_unavailable_settled"
    assert last["detail"] == "owner_session_unavailable_human_settled"
    assert last["settle_approver"] == "web:session:0123456789abcdef"
    assert last["owner_probe"] == "authority_no_active_lease"
    revise_rows = [r for r in rows if r.get("state") == "revise_or_fail"]
    assert revise_rows and all(
        r.get("plan_id") == last["plan_id"] for r in revise_rows)
    # 结清短路：_observe_obligation 不再返回 revise_or_fail
    assert authority._observe_obligation(
        victim, authority._reviews[victim], "backup-session",
    ) == "owner_unavailable_settled"
    plan_id = str(last.get("plan_id") or "")
    assert authority._plan_blocked_by_verdict(plan_id, "backup-session") is False
    # start 推进：该单元被重派全新独立 Reviewer（新 child），不再 requires_rereview
    before = runner.counter
    out = authority.start_review(lane_id)
    assert runner.counter > before
    assert out.get("batched") or out.get("child_id") or out.get("spawned")


def test_owner_active_or_unprovable_rejected(settle_host, monkeypatch):
    authority, runner, lane_id, repo, audit, worktree, fake, escalation = settle_host
    victim = _revise_first_unit(authority, runner, lane_id)
    fake.mode = "active"
    with pytest.raises(HostVerifyError, match="owner_settle_owner_not_proven_unavailable"):
        _request_settle(authority, lane_id, victim)
    fake.mode = "broken"
    with pytest.raises(HostVerifyError, match="owner_settle_owner_not_proven_unavailable"):
        _request_settle(authority, lane_id, victim)
    monkeypatch.setattr("llm_loop.tools.task_runtime._installed_authority_root",
                        lambda: None)
    fake.mode = "no_active_lease"
    with pytest.raises(HostVerifyError, match="owner_settle_owner_not_proven_unavailable"):
        _request_settle(authority, lane_id, victim)
    # owner 在场（发起者==登记 owner）：应走 counter_review 而非兜底结清
    tok = current_session_id.set("owner-session")
    try:
        with pytest.raises(HostVerifyError, match="owner_settle_owner_active_session"):
            _request_settle(authority, lane_id, victim)
    finally:
        current_session_id.reset(tok)


def test_input_validation_and_binding_guard(settle_host):
    authority, runner, lane_id, repo, audit, worktree, fake, escalation = settle_host
    with pytest.raises(HostVerifyError, match="owner_settle_justification_invalid"):
        authority.request_owner_unavailable_settle(lane_id, "x", "")
    out = authority.start_review(lane_id)
    passer = out["spawned"][0]["child_id"]
    with pytest.raises(HostVerifyError, match="counter_review_requires_revise_obligation"):
        _request_settle(authority, lane_id, passer)
    victim = _revise_first_unit(authority, runner, lane_id)
    rec = _request_settle(authority, lane_id, victim)
    with pytest.raises(HostVerifyError, match="human_browser_approval_required"):
        authority.settle_issue(dict(rec), approver="loopback:cli")
    # 绑定变更（head 漂移）→ 拒绝结清
    store = LaneStore(Path(str(audit)))
    head_now = git(Path(worktree), "rev-parse", "HEAD")
    new_head = subprocess.check_output(
        ["git", "-C", str(worktree), "commit-tree", head_now + "^{tree}", "-m", "drift",
         "-p", head_now], text=True).strip()
    store.update(lane_id, expected_version=store.get(lane_id)["version"],
                 status="verifying", head_sha=new_head)
    with pytest.raises(HostVerifyError, match="owner_settle_binding_changed|lane_base_or_head_stale"):
        authority.settle_issue(dict(rec), approver="web:session:0123456789abcdef")


def test_expired_approval_card_fails_closed(settle_host):
    authority, runner, lane_id, repo, audit, worktree, fake, escalation = settle_host
    victim = _revise_first_unit(authority, runner, lane_id)
    rec = _request_settle(authority, lane_id, victim)
    stale = dict(rec)
    stale["host_request"] = dict(rec["host_request"])
    stale["host_request"]["host_approval_created_at"] = "2026-12-01T00:00:00+08:00"
    with pytest.raises(HostVerifyError, match="owner_settle_approval_expired"):
        authority.settle_issue(stale, approver="web:session:0123456789abcdef")
    states = [row.get("state") for row in _ledger_rows(audit)]
    assert "owner_unavailable_settled" not in states


def test_production_decide_chain_end_to_end(settle_host):
    """生产链路：EscalationStore.decide(web 决策锁) → settle_issue → 账本回写。"""
    authority, runner, lane_id, repo, audit, worktree, fake, escalation = settle_host
    victim = _revise_first_unit(authority, runner, lane_id)
    rec = _request_settle(authority, lane_id, victim)
    approver = "web:session:0123456789abcdef"
    decided, reason = escalation.decide(
        rec["id"], "approved", decided_by=approver, channel="web_session",
        issue_verify=lambda row: authority.settle_issue(row, approver=approver),
    )
    assert decided is not None and decided.get("status") == "approved"
    assert decided.get("obligation_settle_id") == f"owner_settled:{victim}"
    rows = _ledger_rows(audit)
    assert rows[-1]["state"] == "owner_unavailable_settled"


def test_repeated_settle_rejected(settle_host):
    authority, runner, lane_id, repo, audit, worktree, fake, escalation = settle_host
    victim = _revise_first_unit(authority, runner, lane_id)
    rec = _request_settle(authority, lane_id, victim)
    authority.settle_issue(dict(rec), approver="web:session:0123456789abcdef")
    with pytest.raises(HostVerifyError, match="counter_review_requires_revise_obligation"):
        authority.settle_issue(dict(rec), approver="web:session:0123456789abcdef")
