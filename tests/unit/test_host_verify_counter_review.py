"""EVO-20261209-ecc6225c：同候选 REVISE 单元的作者反证复审（counter review）。

覆盖：UPHELD 翻转端到端（gate 解除 + 单元以 counter 证据结清 + 计划聚合）、
CONFIRMED 维持义务、坏引文/坏身份 fail-closed 与每单元次数上限、证据入参校验、
重启后「可当场重证复用 / 不可重证降级重派」两态、_observe_obligation 防复活、
引文按冻结 head blob 校验（live worktree 隐身改写不成立、冻结引用不误伤）。
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from llm_loop.core.run_context import current_session_id
from llm_loop.introspection.host_verify_issuer import (
    HostVerifyAuthority,
    HostVerifyError,
    _verify_rebuttal_quotes,
)
from llm_loop.introspection.lane import LaneStore
from llm_loop.tools.escalation import EscalationStore


def git(repo: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()


class CountingReviewRunner:
    """merge 单元与反证复审 child 的双面替身：逐字回显任务内冻结身份。"""

    def __init__(self) -> None:
        self.tasks: dict[str, dict] = {}
        self.verdict = "PASS"
        self.independent = True
        self.counter = 0
        self.counter_children: set[str] = set()
        self.counter_mode = "upheld"
        self.counter_settled = False
        self.counter_untrusted = False
        # 终态冻结：child 一旦取得终态，其 verdict 不随后续全局开关漂移。
        self.verdict_overrides: dict[str, str] = {}

    def start(self, **kwargs):
        self.counter += 1
        child = f"subagent-unit-{self.counter}"
        self.tasks[child] = dict(kwargs)
        if "gate='counter_review'" in str(kwargs.get("task") or ""):
            self.counter_children.add(child)
        return {"accepted": True, "child_id": child, "model": kwargs.get("model")}

    def _merge_answer(self, task: str, child_id: str) -> str:
        verdict = self.verdict_overrides.get(child_id, self.verdict)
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

    def _counter_answer(self, task: str) -> str:
        facts: dict[str, object] = {}
        for line in task.splitlines():
            for key in ("lane_id", "base_sha", "head_sha", "plan_id", "unit_kind",
                        "batch_paths_json", "batch_paths_sha256", "batch_diff_sha256",
                        "frozen_diff_sha256", "counter_of_child",
                        "counter_evidence_sha256", "model", "candidate_worktree"):
                if line.startswith(key + "="):
                    facts[key] = line.split("=", 1)[1]
        facts["unit_index"] = int(task.split("unit_index=", 1)[1].split("\n", 1)[0])
        facts["full_diff_sha256"] = facts.pop("frozen_diff_sha256", "")
        code_line, quote_path = "", "src/f0.py"
        worktree_root = Path(str(facts.get("candidate_worktree")))
        try:
            quote_path = json.loads(str(facts.get("batch_paths_json") or "[]"))[0]
            if self.counter_mode == "frozen_quote":
                # 冻结绑定 reviewer 的取数方式：只看到 head_sha 的 blob。
                code_line = subprocess.check_output(
                    ["git", "-C", str(worktree_root), "show", f"HEAD:{quote_path}"],
                    text=True,
                ).splitlines()[0]
            else:
                code_line = (worktree_root / quote_path).read_text(
                    encoding="utf-8"
                ).splitlines()[0]
        except (OSError, IndexError, ValueError, subprocess.CalledProcessError):
            code_line = ""
        if self.counter_mode == "confirmed":
            dispositions = [{"index": 0, "severity": "P1", "disposition": "ACCEPTED",
                             "justification": "defect confirmed by inspection"}]
            verdict = "CONFIRMED"
        elif self.counter_mode == "mismatch":
            dispositions = [{"index": 0, "severity": "P1", "disposition": "ACCEPTED",
                             "justification": "accepted but claims upheld"}]
            verdict = "UPHELD"
        else:
            code = "NOT-THE-REAL-LINE" if self.counter_mode == "wrong_quote" else code_line
            dispositions = [{"index": 0, "severity": "P1", "disposition": "REJECTED",
                             "justification": "false positive: kwarg injected in factory",
                             "rebuttal": {"path": quote_path, "line": 1, "code": code}}]
            verdict = "UPHELD"
        payload: dict[str, object] = {
            "gate": "counter_review",
            "counter_of_child": facts.get("counter_of_child"),
            "lane_id": facts.get("lane_id"), "base_sha": facts.get("base_sha"),
            "head_sha": facts.get("head_sha"), "plan_id": facts.get("plan_id"),
            "unit_kind": facts.get("unit_kind"), "unit_index": facts["unit_index"],
            "batch_paths_sha256": facts.get("batch_paths_sha256"),
            "batch_diff_sha256": facts.get("batch_diff_sha256"),
            "full_diff_sha256": facts.get("full_diff_sha256"),
            "counter_evidence_sha256": facts.get("counter_evidence_sha256"),
            "model": facts.get("model"),
            "dispositions": dispositions, "counter_verdict": verdict,
        }
        if self.counter_mode == "bad_identity":
            payload["plan_id"] = "0" * 64
        return json.dumps(payload)

    def review_terminal_current(self, child_id, parent):
        if parent != "owner-session" or child_id not in self.tasks:
            return None
        task = str(self.tasks[child_id].get("task") or "")
        if child_id in self.counter_children:
            if not self.counter_settled or self.counter_untrusted:
                return None
            return {"review_isolated": True, "final_answer": self._counter_answer(task)}
        if not self.independent:
            return None
        return {"review_isolated": True,
                "final_answer": self._merge_answer(task, child_id)}


@pytest.fixture
def counter_host(tmp_path, monkeypatch):
    # 分批机制夹具（8 路径 × 60K，冻结 diff ≈482K）：冻结上限提到 1M 后该规模在生产
    # 配置下走单审；本夹具只测分批单元的反证复审机制，故把阈值钉回 400K。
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
    git(repo, "worktree", "add", "-b", "fix/counter-review", str(worktree))
    for name in names:
        (worktree / name).write_text("".join("x" * 1000 + "\n" for _ in range(60)),
                                     encoding="utf-8")
    git(worktree, "add", ".")
    git(worktree, "commit", "-m", "big")
    head = git(worktree, "rev-parse", "HEAD")
    audit = tmp_path / "data" / "audit"
    lane_store = LaneStore(audit)
    lane = lane_store.create(
        branch="fix/counter-review", worktree=str(worktree),
        base_main_sha=base, goal_id="goal-test", paths=names,
    )
    lane_store.update(lane.lane_id, expected_version=1, status="verifying", head_sha=head)
    escalation = EscalationStore(audit / "escalation_requests.json")
    runner = CountingReviewRunner()
    authority = HostVerifyAuthority(
        audit_dir=audit, repo_root=repo, runner=runner, escalation_store=escalation,
        reviewer_models_raw="glm/glm-5.3-flash",
    )
    tok = current_session_id.set("owner-session")
    try:
        yield authority, runner, lane.lane_id, repo, audit, str(worktree)
    finally:
        current_session_id.reset(tok)


def _drive(authority, lane_id, limit=10):
    out = authority.start_review(lane_id)
    for _ in range(limit):
        if out.get("global_unit_state") in ("spawned", "pass"):
            return out
        out = authority.start_review(lane_id)
    raise AssertionError("plan did not reach the global integration unit")


def _ledger_rows(audit: Path) -> list[dict]:
    path = audit / "review_obligations.jsonl"
    return [json.loads(line) for line in
            path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _revise_first_unit(authority, runner, lane_id) -> str:
    out = authority.start_review(lane_id)
    runner.verdict = "REVISE"
    victim = out["spawned"][0]["child_id"]
    assert authority._observe_obligation(
        victim, authority._reviews[victim], "owner-session",
    ) == "revise_or_fail"
    runner.verdict_overrides[victim] = "REVISE"
    runner.verdict = "PASS"
    return victim


def test_counter_review_upheld_flips_unit_and_plan_proceeds(counter_host):
    authority, runner, lane_id, repo, audit, worktree = counter_host
    victim = _revise_first_unit(authority, runner, lane_id)
    with pytest.raises(HostVerifyError, match="independent_review_verdict_requires_rereview"):
        authority.start_review(lane_id)
    spawned = authority.counter_review(lane_id, victim, "factory injects record_action")
    assert spawned["outcome"] == "spawned"
    counter_child = spawned["counter_child_id"]
    assert runner.tasks[counter_child]["review_isolated"] is True
    assert runner.tasks[counter_child]["required_tools"] == ["read_file", "search_files"]
    with pytest.raises(HostVerifyError, match="independent_review_verdict_requires_rereview"):
        authority.start_review(lane_id)
    runner.counter_settled = True
    resolved = authority.counter_review(lane_id, victim, "factory injects record_action")
    assert resolved["outcome"] == "upheld"
    rows = [r for r in _ledger_rows(audit) if r.get("child_id") == victim]
    assert [r["state"] for r in rows] == [
        "in_flight", "revise_or_fail", "counter_upheld",
    ]
    assert rows[-1]["reclassified_from"] == "revise_or_fail"
    assert rows[-1]["counter_child"] == counter_child
    # 计划未完成时投影仍按优先级报 in_flight（伪 child 在途）；gate 级事实是
    # 翻转后计划不再被 REVISE 阻断。
    assert not authority._plan_blocked_by_verdict(
        rows[0]["plan_id"], "owner-session",
    )
    out = _drive(authority, lane_id)
    assert any(e["child_id"] == victim for e in out["resumed_pass"])
    plan_id = out["plan_id"]
    again = authority.counter_review(lane_id, victim, "factory injects record_action")
    assert again["outcome"] == "upheld" and again["counter_child_id"] == counter_child
    frozen, digest = authority._attest_plan("batched-review:" + plan_id, "owner-session")
    assert digest and frozen.plan_id == plan_id


def test_counter_review_confirmed_keeps_obligation(counter_host):
    authority, runner, lane_id, repo, audit, worktree = counter_host
    victim = _revise_first_unit(authority, runner, lane_id)
    authority.counter_review(lane_id, victim, "author claims false positive")
    runner.counter_mode = "confirmed"
    runner.counter_settled = True
    resolved = authority.counter_review(lane_id, victim, "author claims false positive")
    assert resolved["outcome"] == "confirmed"
    rows = [r for r in _ledger_rows(audit) if r.get("child_id") == victim]
    assert [r["state"] for r in rows] == ["in_flight", "revise_or_fail"]
    counter_rows = [r for r in _ledger_rows(audit) if r.get("counter_kind")]
    assert counter_rows[-1]["state"] == "counter_confirmed"
    with pytest.raises(HostVerifyError, match="independent_review_verdict_requires_rereview"):
        authority.start_review(lane_id)


def test_counter_review_bad_verdicts_fail_closed_and_bounded(counter_host):
    authority, runner, lane_id, repo, audit, worktree = counter_host
    victim = _revise_first_unit(authority, runner, lane_id)
    runner.counter_mode = "wrong_quote"
    authority.counter_review(lane_id, victim, "evidence one")
    runner.counter_settled = True
    first = authority.counter_review(lane_id, victim, "evidence one")
    assert first["outcome"] == "failed"
    runner.counter_mode = "bad_identity"
    authority.counter_review(lane_id, victim, "evidence two")
    second = authority.counter_review(lane_id, victim, "evidence two")
    assert second["outcome"] == "failed"
    with pytest.raises(HostVerifyError, match="counter_review_attempts_exhausted"):
        authority.counter_review(lane_id, victim, "evidence three")
    rows = [r for r in _ledger_rows(audit) if r.get("child_id") == victim]
    assert [r["state"] for r in rows] == ["in_flight", "revise_or_fail"]
    with pytest.raises(HostVerifyError, match="independent_review_verdict_requires_rereview"):
        authority.start_review(lane_id)


def test_counter_review_input_validation(counter_host):
    authority, runner, lane_id, repo, audit, worktree = counter_host
    with pytest.raises(HostVerifyError, match="counter_review_evidence_invalid"):
        authority.counter_review(lane_id, "subagent-unit-1", "  ")
    with pytest.raises(HostVerifyError, match="counter_review_evidence_invalid"):
        authority.counter_review(lane_id, "subagent-unit-1", "x" * 8001)
    with pytest.raises(HostVerifyError, match="counter_review_child_unknown"):
        authority.counter_review(lane_id, "missing-child", "evidence")
    victim = _revise_first_unit(authority, runner, lane_id)
    authority.counter_review(lane_id, victim, "evidence")
    with pytest.raises(HostVerifyError, match="counter_review_child_not_unit"):
        authority.counter_review(lane_id, "subagent-unit-5", "evidence")


def test_counter_review_restart_reuses_only_with_provable_terminal(counter_host):
    authority, runner, lane_id, repo, audit, worktree = counter_host
    victim = _revise_first_unit(authority, runner, lane_id)
    authority.counter_review(lane_id, victim, "factory injects record_action")
    runner.counter_settled = True
    assert authority.counter_review(
        lane_id, victim, "factory injects record_action",
    )["outcome"] == "upheld"
    fresh = HostVerifyAuthority(
        audit_dir=audit, repo_root=repo, runner=runner,
        escalation_store=EscalationStore(audit / "escalation_requests.json"),
        reviewer_models_raw="glm/glm-5.3-flash",
    )
    out = fresh.start_review(lane_id)
    assert any(e["child_id"] == victim for e in out["resumed_pass"])
    assert not any(
        u["kind"] == authority._reviews[victim].batch_kind
        and u["index"] == authority._reviews[victim].batch_index
        for u in out["spawned"]
    )
    degraded = HostVerifyAuthority(
        audit_dir=audit, repo_root=repo, runner=runner,
        escalation_store=EscalationStore(audit / "escalation_requests.json"),
        reviewer_models_raw="glm/glm-5.3-flash",
    )
    runner.counter_untrusted = True
    out2 = degraded.start_review(lane_id)
    victim_unit = authority._reviews[victim]
    assert any(
        u["kind"] == victim_unit.batch_kind and u["index"] == victim_unit.batch_index
        for u in out2["spawned"]
    )


def test_observe_does_not_resurrect_flipped_unit(counter_host):
    authority, runner, lane_id, repo, audit, worktree = counter_host
    victim = _revise_first_unit(authority, runner, lane_id)
    authority.counter_review(lane_id, victim, "factory injects record_action")
    runner.counter_settled = True
    authority.counter_review(lane_id, victim, "factory injects record_action")
    for _ in range(3):
        assert authority._observe_obligation(
            victim, authority._reviews[victim], "owner-session",
        ) == "counter_upheld"
    rows = [r for r in _ledger_rows(audit) if r.get("child_id") == victim]
    assert len(rows) == 3


def _counter_quote_path(runner, counter_child: str) -> str:
    task = str(runner.tasks[counter_child].get("task") or "")
    line = next(
        row for row in task.splitlines() if row.startswith("batch_paths_json=")
    )
    return json.loads(line.split("=", 1)[1])[0]


def _hide_uncommitted_rewrite(worktree: str, quote_path: str, first_line: str) -> None:
    """把未提交改写藏过 `git status`（assume-unchanged），模拟 lane owner 预置内容。"""
    git(Path(worktree), "update-index", "--assume-unchanged", quote_path)
    target = Path(worktree) / quote_path
    target.write_text(
        first_line + "\n" + target.read_text(encoding="utf-8"), encoding="utf-8",
    )


def test_counter_review_rejects_quote_matching_only_hidden_worktree_edit(counter_host):
    """P1：引用只匹配未提交改写（对 git status 隐身）时必须 fail-closed。

    修复前按 live worktree 校验，这条路径会给出 UPHELD——被审方自己定义
    「真实代码行」。lane 清洁检查（lane_worktree_dirty）挡不住 assume-unchanged。
    """
    authority, runner, lane_id, repo, audit, worktree = counter_host
    victim = _revise_first_unit(authority, runner, lane_id)
    spawned = authority.counter_review(lane_id, victim, "factory injects record_action")
    quote_path = _counter_quote_path(runner, spawned["counter_child_id"])
    _hide_uncommitted_rewrite(worktree, quote_path, "FABRICATED-BY-LANE-OWNER")
    runner.counter_settled = True
    resolved = authority.counter_review(lane_id, victim, "factory injects record_action")
    assert resolved["outcome"] == "failed"
    assert "counter_review_rebuttal_mismatch" in resolved["reason"]
    rows = [r for r in _ledger_rows(audit) if r.get("child_id") == victim]
    assert [r["state"] for r in rows] == ["in_flight", "revise_or_fail"]
    with pytest.raises(HostVerifyError, match="independent_review_verdict_requires_rereview"):
        authority.start_review(lane_id)


def test_counter_review_accepts_frozen_head_quote_while_worktree_diverges(counter_host):
    """worktree 与冻结 head 分叉时，引用冻结 head 真实行的判决仍成立（不误伤）。"""
    authority, runner, lane_id, repo, audit, worktree = counter_host
    victim = _revise_first_unit(authority, runner, lane_id)
    spawned = authority.counter_review(lane_id, victim, "factory injects record_action")
    quote_path = _counter_quote_path(runner, spawned["counter_child_id"])
    _hide_uncommitted_rewrite(worktree, quote_path, "OWNER-DRAFT-NOT-IN-HEAD")
    runner.counter_mode = "frozen_quote"
    runner.counter_settled = True
    resolved = authority.counter_review(lane_id, victim, "factory injects record_action")
    assert resolved["outcome"] == "upheld"
    rows = [r for r in _ledger_rows(audit) if r.get("child_id") == victim]
    assert [r["state"] for r in rows] == ["in_flight", "revise_or_fail", "counter_upheld"]


def test_verify_rebuttal_quotes_reads_frozen_head_not_live_worktree(counter_host):
    authority, runner, lane_id, repo, audit, worktree = counter_host
    head = git(Path(worktree), "rev-parse", "HEAD")
    target = Path(worktree) / "src/f0.py"
    frozen_line = target.read_text(encoding="utf-8").splitlines()[0]
    target.write_text(
        "LIVE-ONLY\n" + target.read_text(encoding="utf-8"), encoding="utf-8",
    )
    _verify_rebuttal_quotes(
        [{"index": 0, "disposition": "REJECTED",
          "rebuttal": {"path": "src/f0.py", "line": 1, "code": frozen_line}}],
        worktree, head,
    )
    with pytest.raises(HostVerifyError, match="counter_review_rebuttal_mismatch"):
        _verify_rebuttal_quotes(
            [{"index": 0, "disposition": "REJECTED",
              "rebuttal": {"path": "src/f0.py", "line": 1, "code": "LIVE-ONLY"}}],
            worktree, head,
        )


def test_verify_rebuttal_quotes_rejects_paths_and_heads_outside_candidate(counter_host):
    authority, runner, lane_id, repo, audit, worktree = counter_host
    head = git(Path(worktree), "rev-parse", "HEAD")
    (Path(worktree) / "src/owner_only.py").write_text("FABRICATED\n", encoding="utf-8")
    fabricated = [{"index": 0, "disposition": "REJECTED",
                   "rebuttal": {"path": "src/owner_only.py", "line": 1,
                                "code": "FABRICATED"}}]
    with pytest.raises(HostVerifyError, match="counter_review_rebuttal_unverifiable"):
        _verify_rebuttal_quotes(fabricated, worktree, head)
    with pytest.raises(HostVerifyError, match="counter_review_rebuttal_head_invalid"):
        _verify_rebuttal_quotes(fabricated, worktree, "not-a-sha")
    with pytest.raises(HostVerifyError, match="counter_review_rebuttal_path_invalid"):
        _verify_rebuttal_quotes(
            [{"index": 0, "disposition": "REJECTED",
              "rebuttal": {"path": "../outside.py", "line": 1, "code": "x"}}],
            worktree, head,
        )
