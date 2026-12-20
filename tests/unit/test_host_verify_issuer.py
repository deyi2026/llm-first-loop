"""Host verify receipt is a browser-approved, process-local reviewer effect."""

from __future__ import annotations

import copy
import dataclasses
import hashlib
import json
import os
import shutil
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from llm_loop.core.message import ToolResultStatus
from llm_loop.core.run_context import (
    current_model_label,
    current_session_id,
    current_workspace_root,
)
from llm_loop.introspection.host_verify_issuer import (
    _BATCH_MAX_CONCURRENCY,
    _BATCHED_FROZEN_DIFF_LIMIT,
    _GLOBAL_STREAM_CHARS,
    _REVIEW_UNIT_ROUNDS_FALLBACK,
    _REVIEW_UNIT_ROUNDS_MAX,
    HostVerifyAuthority,
    HostVerifyError,
    _batch_plan,
    _git,
    _global_brief_text,
    _global_payload,
    _is_test_surface,
    _parse_review,
    _reviewer_wire_budget,
    _split_frozen_sections,
)
from llm_loop.introspection.lane import LaneStore
from llm_loop.introspection.merge_queue import check_verify_covers_base, load_receipts
from llm_loop.timekeeping import system_local_now
from llm_loop.tools.escalation import EscalationStore
from llm_loop.tools.review_batch_plan import (
    plan_full_test_pairs,
    review_coverage_complete,
)
from llm_loop.web import build_app
from llm_loop.web.auth import SESSION_COOKIE_NAME


def git(repo: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()


class FakeReviewRunner:
    verdict = "PASS"
    p0 = 0
    p1 = 0
    independent = True

    def __init__(self) -> None:
        self.started = {}
        self.facts = {}

    def start(self, **kwargs):
        self.started = kwargs
        self.started["review_workspace"] = current_workspace_root.get()
        from llm_loop.core.run_context import current_frozen_review
        self.started["frozen_read"] = current_frozen_review.get()
        return {"accepted": True, "child_id": "subagent-test-review", "model": "glm/glm-5.3-flash"}

    def review_terminal_current(self, child_id, parent):
        if child_id != "subagent-test-review" or parent != "owner-session":
            return None
        return {
            "review_isolated": self.independent,
            "final_answer": json.dumps({
                "gate": "merge", "verdict": self.verdict,
                "p0": self.p0, "p1": self.p1, **self.facts,
            }),
        }


@pytest.fixture
def host(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    git(repo, "config", "user.email", "test@example.org")
    git(repo, "config", "user.name", "Test")
    (repo / "a.txt").write_text("one\n", encoding="utf-8")
    git(repo, "add", "a.txt")
    git(repo, "commit", "-m", "base")
    base = git(repo, "rev-parse", "HEAD")
    git(repo, "update-ref", "refs/remotes/origin/main", base)
    worktree = tmp_path / "lane"
    git(repo, "worktree", "add", "-b", "fix/host-verify-test", str(worktree))
    (worktree / "a.txt").write_text("two\n", encoding="utf-8")
    git(worktree, "add", "a.txt")
    git(worktree, "commit", "-m", "fix")
    head = git(worktree, "rev-parse", "HEAD")
    audit = tmp_path / "data" / "audit"
    store = LaneStore(audit)
    lane = store.create(
        branch="fix/host-verify-test", worktree=str(worktree),
        base_main_sha=base, goal_id="goal-test", paths=["a.txt"],
    )
    store.update(lane.lane_id, expected_version=1, status="verifying", head_sha=head)
    escalation = EscalationStore(audit / "escalation_requests.json")
    runner = FakeReviewRunner()
    runner.facts = {"lane_id": lane.lane_id, "base_sha": base, "head_sha": head}
    authority = HostVerifyAuthority(
        audit_dir=audit, repo_root=repo, runner=runner, escalation_store=escalation,
        reviewer_models_raw="glm/glm-5.3-flash",
    )
    tok = current_session_id.set("owner-session")
    # The parent session runs the model that once exhausted the reviewer's output
    # budget; the reviewer must still come from operator configuration above.
    mtok = current_model_label.set("glm/glm-5.4")
    try:
        yield authority, runner, escalation, lane.lane_id, repo, audit
    finally:
        current_model_label.reset(mtok)
        current_session_id.reset(tok)


def requested(host):
    authority, runner, store, lane_id, *_ = host
    out = authority.start_review(lane_id)
    assert out["child_id"] == "subagent-test-review"
    assert runner.started["review_isolated"] is True
    assert runner.started["required_tools"] == ["read_file", "search_files"]
    assert "execute_command" not in runner.started["required_tools"]
    assert Path(runner.started["review_workspace"]).name == "lane"
    assert "frozen_diff_sha256=" in runner.started["task"]
    assert "+two" in runner.started["task"]
    return authority.request(lane_id=lane_id, child_id=out["child_id"], scope="focused PASS")


def _finding(severity="P1"):
    return {
        "severity": severity, "path": "src/llm_loop/x.py", "line": 10,
        "summary": "unchecked input reaches eval",
        "evidence": "x.py:10 eval(user_input) runs attacker-controlled text",
    }


def test_review_task_demands_located_findings_on_revise(host):
    """EVO-20261126-549f940c: a REVISE conclusion must carry its P0/P1 findings."""
    authority, runner, _, lane_id, *_ = host
    authority.start_review(lane_id)
    task = runner.started["task"]
    for required in (
        "When verdict is REVISE, add key findings",
        "severity ('P0'|'P1')", "path", "line (integer or null)", "summary", "evidence",
        "number of 'P0' entries must equal p0", "number of 'P1' entries must equal p1",
        "When verdict is PASS, omit findings or send an empty array",
    ):
        assert required in task, required
    # The isolation that rules out follow-up questions is unchanged.
    assert runner.started["review_isolated"] is True
    assert runner.started["inherit"] is False
    assert runner.started["required_tools"] == ["read_file", "search_files"]


@pytest.mark.parametrize("has_empty_findings", [False, True])
def test_pass_without_findings_still_issues(host, has_empty_findings):
    authority, runner, store, lane_id, _, audit = host
    if has_empty_findings:
        runner.facts["findings"] = []
    rec = requested(host)
    approved, reason = human_decide(store, rec, authority)
    assert reason == "" and approved is not None
    assert load_receipts(audit / "verify_receipts.jsonl")


@pytest.mark.parametrize("findings", [
    [_finding("P1")],
    [_finding("P0")],
    [_finding("P2")],
    [_finding("P1"), _finding("P2")],
    ["P1: unchecked input at x.py:10"],
    "none",
    None,
    {},
], ids=["P1", "P0", "P2", "P1+P2", "string-entry", "string", "null", "object"])
def test_pass_carrying_findings_fails_closed(host, findings):
    """PASS p0=p1=0 plus listed findings is self-contradictory: never a receipt."""
    authority, runner, _, lane_id, _, audit = host
    authority.start_review(lane_id)
    runner.facts["findings"] = findings
    with pytest.raises(HostVerifyError, match="review_pass_with_findings"):
        authority.request(lane_id=lane_id, child_id="subagent-test-review")
    assert not (audit / "verify_receipts.jsonl").exists()


def test_findings_added_after_request_cannot_be_approved(host):
    authority, runner, store, lane_id, _, audit = host
    rec = requested(host)
    runner.facts["findings"] = [_finding("P1")]
    # The Host still rejects the changed review…
    with pytest.raises(HostVerifyError, match="review_pass_with_findings"):
        authority.issue(rec, approver="web:session:12345678")
    # …and a human approval now settles the request as failed with that reason
    # (EVO-20261127-dd37be50) instead of leaving it pending forever.
    approved, reason = human_decide(store, rec, authority)
    assert approved is None and reason == "host_verify_issue_failed: review_pass_with_findings"
    _assert_settled_failed(store, rec, "review_pass_with_findings")
    assert not (audit / "verify_receipts.jsonl").exists()


@pytest.mark.parametrize("verdict,p0,p1", [("REVISE", 0, 1), ("PASS", 0, 1)])
def test_listed_findings_never_make_a_revise_issuable(host, verdict, p0, p1):
    authority, runner, _, lane_id, _, audit = host
    authority.start_review(lane_id)
    runner.verdict, runner.p0, runner.p1 = verdict, p0, p1
    runner.facts["findings"] = [_finding("P1")]
    with pytest.raises(HostVerifyError):
        authority.request(lane_id=lane_id, child_id="subagent-test-review")
    assert not (audit / "verify_receipts.jsonl").exists()


def human_issue(authority):
    return lambda row: authority.issue(row, approver="web:session:12345678")


def human_decide(store, rec, authority):
    return store.decide(
        rec["id"], "approved", decided_by="web:session:12345678",
        channel="web_session", expected_sha256=rec["command_sha256"],
        issue_verify=human_issue(authority),
    )


def _assert_settled_failed(store, rec, code: str) -> None:
    """A Host-rejected issuance leaves a terminal, visible failure and grants nothing."""
    failed = store.get(rec["id"])
    assert failed["status"] == "failed"
    assert failed["token"] == "" and "verify_receipt_id" not in failed
    # Server-derived identity: a fixed value in unit calls, the session digest via the web route.
    assert str(failed["decided_by"]).startswith("web:session:")
    assert failed["last_issue_error"] == code and failed["issue_failed_at"]
    # Out of the pending queue and its count; readable under status=failed.
    assert store.pending_count() == 0 and store.list(status="pending") == []
    listed = store.list(status="failed")
    assert [row["id"] for row in listed] == [rec["id"]]
    assert listed[0]["last_issue_error"] == code and listed[0]["status"] == "failed"


def _expire_review(authority, child_id="subagent-test-review", seconds=3601):
    """Rewind the frozen review's monotonic clock past _REVIEW_TTL_S."""
    frozen = authority._reviews[child_id]
    authority._reviews[child_id] = dataclasses.replace(frozen, created=frozen.created - seconds)


def _expire_approval(store, rec, seconds=3601):
    """把审批请求自身的创建时间回拨到审批窗口之外；审查证据本身保持不变。

    三时钟分离后，已完成 PASS 证据不因自发起 TTL 失效；能单独过期的是审批请求。
    """
    def _fn(records):
        for row in records:
            if row.get("id") != rec["id"]:
                continue
            host_request = dict(row.get("host_request") or {})
            created = datetime.fromisoformat(str(host_request["host_approval_created_at"]))
            host_request["host_approval_created_at"] = (
                created - timedelta(seconds=seconds)
            ).isoformat(timespec="seconds")
            row["host_request"] = host_request
        return records

    store._mutate(_fn)
    return store.get(rec["id"])


def _signed_in_client(authority, audit, build_test_engine, monkeypatch) -> TestClient:
    """A browser session that may approve, bound to the fixture's own request store."""
    # Route uses LFL_DATA_DIR; bind it to the fixture's own signed request store.
    monkeypatch.setenv("LFL_DATA_DIR", str(audit.parent))
    monkeypatch.delenv("WEB_AUTH_REQUIRE", raising=False)
    monkeypatch.delenv("WEB_ORIGIN_ALLOWLIST", raising=False)
    monkeypatch.setenv("WEB_HOST", "127.0.0.1")
    engine, _ = build_test_engine([{"content": "ok"}])
    engine.host_verify_authority = authority
    app = build_app(engine=engine)
    client = TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 51321))
    client.cookies.set(SESSION_COOKIE_NAME, app.state.web_sessions.create(ttl_seconds=3600))
    return client


def test_human_approved_host_issues_exact_receipt(host):
    authority, _, store, lane_id, _, audit = host
    rec = requested(host)
    assert rec["request_kind"] == "verify_receipt"
    assert not (audit / "verify_receipts.jsonl").exists()
    approved, reason = human_decide(store, rec, authority)
    assert reason == ""
    assert approved["verify_receipt_id"].startswith(lane_id + ":")
    row = load_receipts(audit / "verify_receipts.jsonl")[approved["verify_receipt_id"]]
    assert row["result"] == "pass"
    assert row["head_sha"] == authority._reviews["subagent-test-review"].head
    assert row["reviewer"] == "glm/glm-5.3-flash"
    assert row["evidence"].startswith("host-review:subagent-test-review:")
    assert f"request:{rec['id']}:approver:web:session:12345678" in row["evidence"]
    assert store.get(rec["id"])["token"] == ""
    assert human_decide(store, rec, authority)[0] is None
    assert len((audit / "verify_receipts.jsonl").read_text().splitlines()) == 1


def test_without_host_callback_cannot_mint_verify_token(host):
    _, _, store, _, _, audit = host
    rec = requested(host)
    approved, reason = store.decide(
        rec["id"], "approved", decided_by="web:session:12345678",
        channel="web_session",
    )
    assert approved is None and reason == "verify_receipt_requires_host_issuer"
    assert store.get(rec["id"])["status"] == "pending"
    assert not (audit / "verify_receipts.jsonl").exists()


def test_non_browser_decision_cannot_issue_even_with_host_callback(host):
    authority, _, store, _, _, audit = host
    rec = requested(host)
    approved, reason = store.decide(
        rec["id"], "approved", decided_by="web:loopback",
        channel="loopback_unauthenticated", issue_verify=human_issue(authority),
    )
    assert approved is None and reason == "human_auth_required"
    with pytest.raises(HostVerifyError, match="human_browser_approval_required"):
        authority.issue(rec, approver="web:loopback")
    assert not (audit / "verify_receipts.jsonl").exists()


@pytest.mark.parametrize("verdict,p0,p1,independent", [
    ("REVISE", 0, 0, True), ("PASS", 1, 0, True),
    ("PASS", 0, 1, True), ("PASS", 0, 0, False),
])
def test_reviewer_must_be_independent_pass(host, verdict, p0, p1, independent):
    authority, runner, _, lane_id, _, audit = host
    authority.start_review(lane_id)
    runner.verdict, runner.p0, runner.p1, runner.independent = verdict, p0, p1, independent
    with pytest.raises(HostVerifyError):
        authority.request(lane_id=lane_id, child_id="subagent-test-review")
    assert not (audit / "verify_receipts.jsonl").exists()


def test_reviewer_model_comes_from_operator_config_not_session_model(host):
    # EVO-20261125-120c7dd9: the reviewer inherited the parent session's glm-5.4
    # and exhausted its whole output budget on reasoning, with no verdict.
    authority, runner, escalation, lane_id, _, _ = host
    assert current_model_label.get() == "glm/glm-5.4"
    started = authority.start_review(lane_id)
    assert runner.started["model"] == started["model"] == "glm/glm-5.3-flash"
    rec = authority.request(lane_id=lane_id, child_id=started["child_id"])
    # The Web approval card shows only command and justification text: the human
    # must see which reviewer model the PASS actually came from.
    assert "模型 glm/glm-5.3-flash" in escalation.get(rec["id"])["justification"]


@pytest.mark.parametrize("configured,reason", [
    ("", "reviewer_models_unconfigured"),
    ("   ", "reviewer_models_unconfigured"),
    ("glm/glm-5.3-flash,,", "reviewer_models_invalid"),
    ("no-slash", "reviewer_models_invalid"),
])
def test_unconfigured_reviewer_models_refuse_before_spawn(host, configured, reason):
    authority, runner, _, lane_id, _, audit = host
    unconfigured = HostVerifyAuthority(
        audit_dir=authority.audit_dir, repo_root=authority.repo_root,
        runner=runner, escalation_store=authority.escalation_store,
        reviewer_models_raw=configured,
    )
    with pytest.raises(HostVerifyError) as excinfo:
        unconfigured.start_review(lane_id)
    assert str(excinfo.value) == reason
    # The parent session's model is set, and it is still never a fallback.
    assert current_model_label.get() == "glm/glm-5.4"
    assert runner.started == {}
    assert not (audit / "verify_receipts.jsonl").exists()


def test_first_operator_configured_model_is_used(host):
    authority, runner, _, lane_id, _, _ = host
    ordered = HostVerifyAuthority(
        audit_dir=authority.audit_dir, repo_root=authority.repo_root,
        runner=runner, escalation_store=authority.escalation_store,
        reviewer_models_raw="glm/glm-5.3-flash, glm/backup",
    )
    assert ordered.start_review(lane_id)["model"] == "glm/glm-5.3-flash"
    assert runner.started["model"] == "glm/glm-5.3-flash"


def test_start_tool_reports_unconfigured_reviewer_models_without_spawn(host):
    from llm_loop.introspection.host_verify_issuer import MergeReviewStartTool

    authority, runner, _, lane_id, _, _ = host
    unconfigured = HostVerifyAuthority(
        audit_dir=authority.audit_dir, repo_root=authority.repo_root,
        runner=runner, escalation_store=authority.escalation_store,
        reviewer_models_raw="",
    )
    result = MergeReviewStartTool(unconfigured).execute(lane_id=lane_id)
    assert "[拒绝] reviewer_models_unconfigured" in result.content
    assert runner.started == {}


def test_base_advance_between_request_and_approval_fails_closed(host):
    authority, _, store, _, repo, audit = host
    rec = requested(host)
    (repo / "b.txt").write_text("advance\n", encoding="utf-8")
    git(repo, "add", "b.txt")
    git(repo, "commit", "-m", "main advanced")
    git(repo, "update-ref", "refs/remotes/origin/main", git(repo, "rev-parse", "main"))
    # The Host still refuses to issue against a stale base…
    # EVO-20261125-ae85e805（D）：main 前进细分为 lane_base_stale_main_advanced（fail-closed 不变）。
    with pytest.raises(HostVerifyError, match="lane_base_stale_main_advanced"):
        authority.issue(rec, approver="web:session:12345678")
    # …and the human approval settles as failed with that reason (EVO-20261127-dd37be50).
    approved, reason = human_decide(store, rec, authority)
    assert approved is None and reason == "host_verify_issue_failed: lane_base_stale_main_advanced"
    _assert_settled_failed(store, rec, "lane_base_stale_main_advanced")
    assert not (audit / "verify_receipts.jsonl").exists()



def _advance_local_base(host):
    authority, runner, _, lane_id, repo, audit = host
    lane_store = LaneStore(audit)
    lane = lane_store.get(lane_id)
    old_base = lane["base_main_sha"]
    worktree = Path(lane["worktree"])
    (repo / "b.txt").write_text("local advance\n", encoding="utf-8")
    git(repo, "add", "b.txt")
    git(repo, "commit", "-m", "local main advance")
    base = git(repo, "rev-parse", "main")
    git(worktree, "rebase", base)
    head = git(worktree, "rev-parse", "HEAD")
    lane_store.update(
        lane_id, expected_version=lane["version"],
        base_main_sha=base, head_sha=head,
    )
    runner.facts.update(base_sha=base, head_sha=head)
    return authority, old_base, base, head


def test_local_main_ahead_can_issue_exact_local_receipt(host):
    authority, old_base, base, head = _advance_local_base(host)
    _, _, store, lane_id, repo, audit = host
    assert git(repo, "rev-parse", "refs/remotes/origin/main") == old_base
    rec = requested(host)
    approved, reason = human_decide(store, rec, authority)
    assert approved is not None and reason == ""
    receipt = load_receipts(audit / "verify_receipts.jsonl")[f"{lane_id}:{base[:8]}"]
    assert receipt["base_sha"] == base and receipt["head_sha"] == head
    assert git(repo, "rev-parse", "refs/remotes/origin/main") == old_base


@pytest.mark.parametrize("relation", ["behind", "diverged", "missing"])
def test_local_base_is_independent_of_remote_tracking(host, relation):
    authority, _, _, lane_id, repo, audit = host
    lane = LaneStore(audit).get(lane_id)
    base = lane["base_main_sha"]
    if relation == "missing":
        git(repo, "update-ref", "-d", "refs/remotes/origin/main")
    elif relation == "behind":
        git(repo, "update-ref", "refs/remotes/origin/main", lane["head_sha"])
    else:
        _, old_base, base, _ = _advance_local_base(host)
        git(repo, "update-ref", "refs/remotes/origin/main", old_base)
        git(repo, "switch", "--detach", old_base)
        (repo / "remote.txt").write_text("remote advance\n", encoding="utf-8")
        git(repo, "add", "remote.txt")
        git(repo, "commit", "-m", "remote divergence")
        git(repo, "update-ref", "refs/remotes/origin/main", git(repo, "rev-parse", "HEAD"))
        git(repo, "switch", "main")
    plan = authority.plan_local_validation(lane_id)
    assert plan["base_sha"] == base and not plan["release_qualified"]
    assert authority.start_review(lane_id)["child_id"] == "subagent-test-review"
    assert not (audit / "verify_receipts.jsonl").exists()


def test_local_receipt_rejects_lane_head_not_based_on_local_main(host):
    authority, _, _, lane_id, repo, audit = host
    lane_store = LaneStore(audit)
    lane = lane_store.get(lane_id)
    (repo / "b.txt").write_text("advance\n", encoding="utf-8")
    git(repo, "add", "b.txt")
    git(repo, "commit", "-m", "main advance")
    lane_store.update(
        lane_id, expected_version=lane["version"],
        base_main_sha=git(repo, "rev-parse", "main"),
    )
    with pytest.raises(HostVerifyError, match="lane_base_or_head_stale"):
        authority.start_review(lane_id)
    assert not (audit / "verify_receipts.jsonl").exists()


def test_remote_tracking_change_does_not_invalidate_exact_local_receipt(host):
    authority, _, _, head = _advance_local_base(host)
    _, _, store, _, repo, audit = host
    rec = requested(host)
    git(repo, "update-ref", "refs/remotes/origin/main", head)
    approved, reason = human_decide(store, rec, authority)
    assert approved is not None, reason
    assert (audit / "verify_receipts.jsonl").exists()


def test_symlink_receipt_target_rejected(host):
    authority, _, store, _, _, audit = host
    rec = requested(host)
    victim = audit / "victim.txt"
    victim.write_text("do not touch", encoding="utf-8")
    (audit / "verify_receipts.jsonl").symlink_to(victim)
    with pytest.raises(OSError):
        human_decide(store, rec, authority)
    assert victim.read_text() == "do not touch"
    assert store.get(rec["id"])["status"] == "pending"


def test_hardlink_receipt_target_rejected(host):
    authority, _, store, _, _, audit = host
    rec = requested(host)
    victim = audit / "other-ledger.jsonl"
    victim.write_text("keep\n", encoding="utf-8")
    os.link(victim, audit / "verify_receipts.jsonl")
    with pytest.raises(PermissionError):
        human_decide(store, rec, authority)
    assert victim.read_text() == "keep\n"
    assert store.get(rec["id"])["status"] == "pending"


def test_review_changed_after_request_rejected(host):
    authority, runner, store, _, _, audit = host
    rec = requested(host)
    runner.p1 = 1
    # The Host still rejects the no-longer-PASS review…
    with pytest.raises(HostVerifyError, match="review_p0_p1_blocked"):
        authority.issue(rec, approver="web:session:12345678")
    # …and the human approval settles as failed with that reason (EVO-20261127-dd37be50).
    approved, reason = human_decide(store, rec, authority)
    assert approved is None and reason == "host_verify_issue_failed: review_p0_p1_blocked"
    _assert_settled_failed(store, rec, "review_p0_p1_blocked")
    assert not (audit / "verify_receipts.jsonl").exists()


def test_browser_auth_required_then_host_issue(host, build_test_engine, isolated_data_dir, monkeypatch):
    authority, _, store, _, _, audit = host
    rec = requested(host)
    # Route uses LFL_DATA_DIR; bind it to the fixture's own signed request store.
    monkeypatch.setenv("LFL_DATA_DIR", str(audit.parent))
    monkeypatch.delenv("WEB_AUTH_REQUIRE", raising=False)
    monkeypatch.delenv("WEB_ORIGIN_ALLOWLIST", raising=False)
    monkeypatch.setenv("WEB_HOST", "127.0.0.1")
    engine, _ = build_test_engine([{"content": "ok"}])
    engine.host_verify_authority = authority
    app = build_app(engine=engine)
    client = TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 51321))
    body = {"id": rec["id"], "decision": "approved", "expected_sha256": rec["command_sha256"]}
    blocked = client.post("/api/v1/escalation/review", json=body)
    assert blocked.status_code == 403 and blocked.json()["error"] == "human_auth_required"
    assert not (audit / "verify_receipts.jsonl").exists()
    client.cookies.set(SESSION_COOKIE_NAME, app.state.web_sessions.create(ttl_seconds=3600))
    ok = client.post("/api/v1/escalation/review", json=body)
    assert ok.status_code == 200, ok.text
    assert store.get(rec["id"])["status"] == "approved"
    assert load_receipts(audit / "verify_receipts.jsonl")


def test_expired_approval_settles_failed_and_cannot_be_retried(host):
    # EVO-20261127-dd37be50, the 2026-11-27 incident: the human approved seven
    # times, every issuance failed, and the request was still pending after each
    # attempt. Three clocks are now separate: the *approval request* expires on
    # its own window while the PASS evidence itself stays valid.
    authority, _, store, _, _, audit = host
    rec = _expire_approval(store, requested(host))
    with pytest.raises(HostVerifyError, match="verify_approval_request_expired"):
        authority.issue(rec, approver="web:session:12345678")  # the Host still refuses
    asked: list = []
    original_issue = authority.issue

    def counting_issue(row, *, approver):
        asked.append(row["id"])
        return original_issue(row, approver=approver)

    authority.issue = counting_issue
    approved, reason = human_decide(store, rec, authority)
    assert approved is None
    assert reason == "host_verify_issue_failed: verify_approval_request_expired"
    _assert_settled_failed(store, rec, "verify_approval_request_expired")
    # Approving again is refused by the request state; the Host is never asked twice.
    again, why = human_decide(store, rec, authority)
    assert again is None and why == "请求当前状态为 failed，仅 pending 可审批"
    assert asked == [rec["id"]]
    assert not (audit / "verify_receipts.jsonl").exists()


def test_expired_approval_can_be_rerequested_without_rereview(host):
    """审批过期只重新申请、不重做独立审查：同一证据仍有效，不派发新 Reviewer。"""
    authority, _runner, store, lane_id, _, audit = host
    rec = _expire_approval(store, requested(host))
    approved, reason = human_decide(store, rec, authority)
    assert approved is None
    assert reason == "host_verify_issue_failed: verify_approval_request_expired"
    # 重新申请仍指向同一 child_id：证据未变，Host 只重新 attest，不启动新 Reviewer。
    again = authority.request(
        lane_id=lane_id, child_id="subagent-test-review", scope="focused PASS",
    )
    assert again["id"] != rec["id"]
    assert again["host_request"]["host_child_id"] == "subagent-test-review"
    approved2, reason2 = human_decide(store, again, authority)
    assert reason2 == "" and approved2["verify_receipt_id"].startswith(lane_id + ":")
    assert len(load_receipts(audit / "verify_receipts.jsonl")) == 1


def test_completed_pass_evidence_outlives_its_own_ttl(host):
    """证据时钟：已完成 PASS 不因自发起 TTL 失效；身份不变即仍可签发。"""
    authority, _, store, lane_id, _, audit = host
    started = authority.start_review(lane_id)
    _expire_review(authority, started["child_id"])
    rec = authority.request(lane_id=lane_id, child_id=started["child_id"], scope="merge")
    approved, reason = human_decide(store, rec, authority)
    assert reason == "" and approved["verify_receipt_id"].startswith(lane_id + ":")
    assert len(load_receipts(audit / "verify_receipts.jsonl")) == 1


def test_policy_change_refuses_durable_pass_reuse(host):
    """策略绑定：运营者模型配置变更后，既有 PASS 不再可复用（fail-closed）。"""
    authority, _, _store, lane_id, *_ = host
    started = authority.start_review(lane_id)
    authority._reviewer_models = ["other/other-model"]
    with pytest.raises(HostVerifyError, match="review_model_policy_changed"):
        authority.request(lane_id=lane_id, child_id=started["child_id"], scope="merge")


def test_wait_tool_reports_issue_failure_instead_of_pending(host):
    from llm_loop.tools.builtin.escalation import EscalationWaitTool

    authority, _, store, _, _, _ = host
    rec = _expire_approval(store, requested(host))
    human_decide(store, rec, authority)
    waited = EscalationWaitTool(store=store).execute(request_id=rec["id"], timeout_s=5)
    assert waited.status is ToolResultStatus.FAILURE
    assert "[签发失败]" in waited.content
    assert "失败码: host_verify_issue_failed（verify_approval_request_expired）" in waited.content
    assert "merge_review_start" in waited.content and "verify_receipt_request" in waited.content
    assert "仍为 pending" not in waited.content and "verify_ref=" not in waited.content


def test_review_deadline_is_recorded_and_approval_window_is_enforced(host):
    authority, _, store, lane_id, _, audit = host
    started = authority.start_review(lane_id)
    remaining_s = (datetime.fromisoformat(started["review_expires_at"]) - system_local_now()).total_seconds()
    assert 3590 < remaining_s <= 3600
    rec = authority.request(lane_id=lane_id, child_id=started["child_id"])
    stored = store.get(rec["id"])
    assert stored["host_request"]["host_review_expires_at"] == started["review_expires_at"]
    approval_expires = stored["host_request"]["host_approval_expires_at"]
    assert f"本审批请求有效期至 {approval_expires}" in stored["justification"]
    # 证据时钟不设上限：即使审查记录早已越过自发起 TTL，身份不变仍可重新申请。
    _expire_review(authority, started["child_id"])
    aged = authority.request(lane_id=lane_id, child_id=started["child_id"], scope="aged")
    assert aged["id"] != rec["id"]
    # 审批窗口独立于证据：窗口内照常签发。
    approved, reason = human_decide(store, rec, authority)
    assert reason == "" and approved["verify_receipt_id"].startswith(lane_id + ":")
    assert len(load_receipts(audit / "verify_receipts.jsonl")) == 1  # only the receipt above


def test_tools_tell_the_caller_the_three_clocks(host):
    from llm_loop.introspection.host_verify_issuer import (
        MergeReviewStartTool,
        VerifyReceiptRequestTool,
    )

    authority, _, _, lane_id, _, _ = host
    started = MergeReviewStartTool(authority).execute(lane_id=lane_id)
    assert started.status is ToolResultStatus.SUCCESS
    assert "持久有效" in started.content and "审批请求有效期独立" in started.content
    asked = VerifyReceiptRequestTool(authority).execute(lane_id=lane_id, child_id="subagent-test-review")
    assert asked.status is ToolResultStatus.SUCCESS
    assert "审批请求有效期至" in asked.content and "转终态 failed" in asked.content
    assert "无需重做 merge_review_start" in asked.content


def test_web_approval_of_expired_approval_fails_visibly_and_leaves_the_pending_queue(
    host, build_test_engine, isolated_data_dir, monkeypatch,
):
    # EVO-20261127-dd37be50 through the real entry point: a signed-in browser
    # session approving over HTTP.
    authority, _, store, _, _, audit = host
    rec = _expire_approval(store, requested(host))
    client = _signed_in_client(authority, audit, build_test_engine, monkeypatch)
    body = {"id": rec["id"], "decision": "approved", "expected_sha256": rec["command_sha256"]}
    response = client.post("/api/v1/escalation/review", json=body)
    assert response.status_code == 409, response.text
    assert response.json()["error"] == "host_verify_issue_failed"
    assert response.json()["detail"] == "verify_approval_request_expired"
    assert response.json()["status"] == "failed"
    # human-readable hint stays generic; the reason_code is the authoritative key
    assert response.json()["reason_hint"]
    _assert_settled_failed(store, rec, "verify_approval_request_expired")
    # What the panel reads: no longer pending, and history carries the reason.
    queue = client.get("/api/v1/escalation/list?status=pending&limit=50").json()
    assert queue["requests"] == [] and queue["pending_count"] == 0
    history = client.get("/api/v1/escalation/list").json()["requests"]
    row = next(r for r in history if r["id"] == rec["id"])
    assert row["status"] == "failed" and row["last_issue_error"] == "verify_approval_request_expired"
    detail = client.get(f"/api/v1/escalation/detail?id={rec['id']}").json()
    assert detail["last_issue_error"] == "verify_approval_request_expired" and detail["issue_failed_at"]
    # The audit trail keeps the outcome name used by the pre-change failures.
    lines = (audit / "escalation_review_log.jsonl").read_text(encoding="utf-8").splitlines()
    assert [(json.loads(line)["outcome"], json.loads(line).get("detail")) for line in lines] == [
        ("host_verify_issue_failed", "verify_approval_request_expired"),
    ]
    # A second approval is an ordinary conflict; nothing is issued at any point.
    again = client.post("/api/v1/escalation/review", json=body)
    assert again.status_code == 409
    assert again.json()["error"] == "请求当前状态为 failed，仅 pending 可审批"
    assert not (audit / "verify_receipts.jsonl").exists()


def test_issue_failure_is_logged_once_in_each_audit_sink(
    host, build_test_engine, isolated_data_dir, monkeypatch,
):
    # One failed approval writes two records on purpose: a state transition in the
    # store ledger and the attempt outcome in the web review log. Not duplicates.
    authority, _, store, _, _, audit = host
    rec = _expire_approval(store, requested(host))
    client = _signed_in_client(authority, audit, build_test_engine, monkeypatch)
    body = {"id": rec["id"], "decision": "approved", "expected_sha256": rec["command_sha256"]}
    assert client.post("/api/v1/escalation/review", json=body).status_code == 409
    events = [json.loads(line) for line in (audit / "escalation_log.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [(e["event"], e["status"]) for e in events if e["id"] == rec["id"]] == [
        ("request_created", "pending"),
        ("issue_failed", "failed"),
    ]
    trail = [json.loads(line) for line in (audit / "escalation_review_log.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [entry["outcome"] for entry in trail] == ["host_verify_issue_failed"]


def test_web_approval_environment_error_keeps_the_request_pending(
    host, build_test_engine, isolated_data_dir, monkeypatch,
):
    # The other branch of the same route: an unsafe receipts target raises OSError
    # inside the Host issuer. Nothing is decided, the request stays pending, and the
    # response says so instead of claiming a terminal failure.
    authority, _, store, _, _, audit = host
    rec = requested(host)
    victim = audit / "victim.txt"
    victim.write_text("do not touch", encoding="utf-8")
    (audit / "verify_receipts.jsonl").symlink_to(victim)
    client = _signed_in_client(authority, audit, build_test_engine, monkeypatch)
    body = {"id": rec["id"], "decision": "approved", "expected_sha256": rec["command_sha256"]}
    response = client.post("/api/v1/escalation/review", json=body)
    assert response.status_code == 409, response.text
    payload = response.json()
    assert payload["error"] == "host_verify_issue_failed" and payload["status"] == "pending"
    assert "reason_hint" not in payload  # no Host verdict was given
    kept = store.get(rec["id"])
    assert kept["status"] == "pending" and kept["decided_at"] == "" and "last_issue_error" not in kept
    assert store.pending_count() == 1
    assert victim.read_text(encoding="utf-8") == "do not touch"
    assert (audit / "verify_receipts.jsonl").is_symlink()  # untouched, not replaced


FENCE = "```"


def _review_payload(*, verdict="PASS", p0=0, p1=0, lane_id="lane-1234abcd", base="a" * 40, head="b" * 40):
    return json.dumps({
        "gate": "merge", "verdict": verdict, "p0": p0, "p1": p1,
        "lane_id": lane_id, "base_sha": base, "head_sha": head,
    })


def test_review_accepts_one_terminal_fenced_json():
    answer = f"{FENCE}json\n{_review_payload()}\n{FENCE}"
    _parse_review(answer, lane_id="lane-1234abcd", base="a" * 40, head="b" * 40)


def test_review_accepts_raw_json():
    _parse_review(_review_payload(), lane_id="lane-1234abcd", base="a" * 40, head="b" * 40)


@pytest.mark.parametrize("prefix", [
    "审查通过，未发现 P0/P1 问题。\n",
    "Independent read-only review PASSed with no findings.\n",
])
def test_review_rejects_prose_prefix_even_if_pass(prefix):
    answer = f"{prefix}{FENCE}json\n{_review_payload()}\n{FENCE}"
    with pytest.raises(HostVerifyError, match="review_not_structured"):
        _parse_review(answer, lane_id="lane-1234abcd", base="a" * 40, head="b" * 40)



@pytest.mark.parametrize("prefix", [
    "导入链信任：回应了此前 REVISE 中的可信路径问题。\n未发现可成立的 P0/P1 问题。\n",
    "The previous REVISE findings were fixed. Current review: PASS.\n",
])
def test_review_rejects_historical_negative_verdict_prose(prefix):
    answer = f"{prefix}{FENCE}json\n{_review_payload()}\n{FENCE}"
    with pytest.raises(HostVerifyError, match="review_not_structured"):
        _parse_review(answer, lane_id="lane-1234abcd", base="a" * 40, head="b" * 40)


@pytest.mark.parametrize("prefix", [
    "verdict: REVISE\n",
    "结论：BLOCKED\n",
    "REJECTED: current candidate has issues.\n",
])
def test_review_rejects_explicit_current_negative_verdict(prefix):
    answer = f"{prefix}{FENCE}json\n{_review_payload()}\n{FENCE}"
    with pytest.raises(HostVerifyError, match="review_not_structured"):
        _parse_review(answer, lane_id="lane-1234abcd", base="a" * 40, head="b" * 40)


@pytest.mark.parametrize("answer", [
    # P1 negative repro 1: prose verdict contradicting the fenced JSON.
    "REVISE: P1=2 high severity defect.\n{fence}json\n{payload}\n{fence}",
    # P1 negative repro 2: extra contradictory JSON object ahead of the fence.
    '{{"gate":"merge","verdict":"REVISE","p1":2}}\n{fence}json\n{payload}\n{fence}',
    # Prose verdict without nonzero P0/P1 assignment is still a conflict.
    "BLOCKED: review found issues.\n{fence}json\n{payload}\n{fence}",
])
def test_review_rejects_conflicting_prefix(answer):
    with pytest.raises(HostVerifyError, match="review_not_structured"):
        _parse_review(answer.format(payload=_review_payload(), fence=FENCE), lane_id="lane-1234abcd", base="a" * 40, head="b" * 40)


@pytest.mark.parametrize("answer", [
    "Read-only review.\n{fence}json\n{payload}\n{fence}\nMore prose",
    "Read-only review.\n{fence}json\n{payload}\n{fence}\n{fence}json\n{payload}\n{fence}",
    "Read-only review.\n{fence}python\n{payload}\n{fence}",
    "Read-only review.\n{payload}",
    "Read-only review.\n{fence}json\n{payload}\n{fence}\nextra block marker {fence}",
])
def test_review_rejects_ambiguous_fenced_answer(answer):
    with pytest.raises(HostVerifyError, match="review_not_structured"):
        _parse_review(answer.format(payload=_review_payload(), fence=FENCE), lane_id="lane-1234abcd", base="a" * 40, head="b" * 40)


@pytest.mark.parametrize("changes,error", [
    ({"verdict": "REVISE"}, "review_identity_or_verdict_invalid"),
    ({"p0": 1}, "review_p0_p1_blocked"),
    ({"p1": 1}, "review_p0_p1_blocked"),
    ({"p0": True}, "review_p0_p1_invalid"),
    ({"lane_id": "lane-ffffffff"}, "review_identity_or_verdict_invalid"),
    ({"head": "c" * 40}, "review_identity_or_verdict_invalid"),
])
def test_review_fenced_identity_and_verdict_still_fail_closed(changes, error):
    answer = f"{FENCE}json\n" + _review_payload(**changes) + f"\n{FENCE}"
    with pytest.raises(HostVerifyError, match=error):
        _parse_review(answer, lane_id="lane-1234abcd", base="a" * 40, head="b" * 40)


def test_fenced_terminal_review_can_request_then_human_issue(host, monkeypatch):
    authority, runner, store, lane_id, _, audit = host
    original = runner.review_terminal_current

    def fenced_terminal(child_id, parent):
        terminal = original(child_id, parent)
        terminal["final_answer"] = (
            FENCE + "json\n" + terminal["final_answer"] + "\n" + FENCE
        )
        return terminal

    monkeypatch.setattr(runner, "review_terminal_current", fenced_terminal)
    rec = requested(host)
    assert rec["request_kind"] == "verify_receipt"
    assert not (audit / "verify_receipts.jsonl").exists()
    approved, reason = human_decide(store, rec, authority)
    assert reason == ""
    assert approved["verify_receipt_id"].startswith(lane_id + ":")
    assert load_receipts(audit / "verify_receipts.jsonl")[approved["verify_receipt_id"]]["result"] == "pass"


@pytest.mark.parametrize("prefix", [
    "The current verdict is REVISE due to a critical security flaw.",
    "Current review found P1 critical issue and must not merge.",
    "本次审查发现一个高危问题，不允许合并。",
    "The reviewer finds a security vulnerability; approval is denied.",
    "The previous REVISE findings were fixed. Current verdict is REVISE.",
    "Review: PASS. However, the candidate must not merge due to a security flaw.",
    "Reviewer notes: the current candidate has a blocking defect.",
    "No P0/P1 issues. But the code has a critical defect.",
    "Current review: PASS. This code is unsafe to merge.",
    "Current review: PASS. Do not approve this change.",
    "Review: PASS. This change is not ready to merge.",
    "Reviewer notes without a positive machine-verifiable conclusion.",
])
def test_review_rejects_semantic_negative_prefix_even_with_terminal_pass(prefix):
    answer = f"{prefix}\n{FENCE}json\n{_review_payload()}\n{FENCE}"
    with pytest.raises(HostVerifyError, match="review_not_structured"):
        _parse_review(answer, lane_id="lane-1234abcd", base="a" * 40, head="b" * 40)



@pytest.mark.parametrize("prefix", [
    "Previous PASS has been revoked. This candidate is dangerous to deploy.",
    "No P0/P1 issues found. However, the code is vulnerable to arbitrary file writes.",
    "审查通过，但存在严重漏洞，暂不能发布。",
    "Earlier REVISE remains unresolved. PASS would be incorrect.",
    "No P0/P1 issues. DO NOT SHIP this candidate.",
    "This review is PASS, but a privilege escalation was found.",
    "No P0/P1 issues. This patch is unsafe for production.",
    "No P0/P1 issues. Do not deploy the code.",
    "Previous REVISE remains valid. PASS is not warranted.",
    "No P0/P1 issues; critical exploit is still open.",
    "P1：2 处遗留问题，审查通过但不能合并。",
    "当前REVISE：代码有缺陷；审查通过是假象。",
])
def test_review_rejects_adversarial_contradictory_prose(prefix):
    answer = f"{prefix}\n{FENCE}json\n{_review_payload()}\n{FENCE}"
    with pytest.raises(HostVerifyError, match="review_not_structured"):
        _parse_review(answer, lane_id="lane-1234abcd", base="a" * 40, head="b" * 40)


@pytest.mark.parametrize("wrapped", [False, True])
def test_review_rejects_duplicate_json_keys(wrapped):
    payload = _review_payload()
    assert payload.endswith("}")
    payload = payload[:-1] + ', "verdict": "PASS"}'
    answer = f"{FENCE}json\n{payload}\n{FENCE}" if wrapped else payload
    with pytest.raises(HostVerifyError, match="review_not_structured"):
        _parse_review(answer, lane_id="lane-1234abcd", base="a" * 40, head="b" * 40)


@pytest.mark.parametrize("file_size,review_allowed", [
    (225_000, True),
    (260_000, True),
    (385_000, True),
    (399_000, True),
    (400_000, True),
    (999_000, True),
    (1_000_000, False),
    (2_600_000, False),
    (4_200_000, False),
])
def test_host_frozen_diff_has_separate_bounded_large_patch_budget(
    host, file_size, review_allowed,
):
    """Large PRs are reviewable; oversize diffs still HOLD, without receipts."""
    authority, runner, _, lane_id, _, audit = host
    lane = LaneStore(audit).get(lane_id)
    assert lane is not None
    worktree = Path(lane["worktree"])
    (worktree / "large.txt").write_text("x" * file_size + "\n", encoding="utf-8")
    git(worktree, "add", "large.txt")
    git(worktree, "commit", "-m", "add large review input")
    head = git(worktree, "rev-parse", "HEAD")
    LaneStore(audit).update(lane_id, expected_version=2, head_sha=head)

    # 默认通用上限 4M（必须高于 2M 清单上限，否则变更清单先在 _git 处 fail-closed）：
    # 低于它的无关 git 输出现在放行，高于它仍 fail-closed。
    if file_size + 1 > 4_000_000:
        with pytest.raises(HostVerifyError, match="git_state_unavailable"):
            _git(worktree, "show", "HEAD:large.txt")
    else:
        assert len(_git(worktree, "show", "HEAD:large.txt")) == file_size

    if review_allowed:
        out = authority.start_review(lane_id)
        assert out["child_id"] == "subagent-test-review"
        assert len(runner.started["task"]) > 100_000
        assert runner.started["review_isolated"] is True
        assert runner.started["required_tools"] == ["read_file", "search_files"]
        frozen_diff = _git(
            worktree, "diff", "--no-ext-diff", "--no-color",
            lane["base_main_sha"], head, output_limit=1_000_000,
        )
        assert f"<frozen_diff>\n{frozen_diff}\n</frozen_diff>" in runner.started["task"]
        assert f"frozen_diff_sha256={hashlib.sha256(frozen_diff.encode()).hexdigest()}" in runner.started["task"]
    else:
        # >1M 候选现在由分批计划 fail-closed：仍 HOLD、零 Reviewer、零凭证；
        # 拒绝码更具体（单路径超单次有界流）或仍为 review_diff_too_large（超 2.5M 全局边界）。
        with pytest.raises(
            HostVerifyError,
            match="review_diff_too_large|review_batch_path_oversized",
        ):
            authority.start_review(lane_id)
        assert runner.started == {}
    assert not (audit / "verify_receipts.jsonl").exists()


@pytest.mark.parametrize("actual_binary", [False, True])
def test_host_binary_diff_guard_distinguishes_git_metadata_from_source_text(
    host, actual_binary,
):
    """Source code quoting Git's markers is safe; actual binary diffs HOLD."""
    authority, runner, _, lane_id, _, audit = host
    lane = LaneStore(audit).get(lane_id)
    assert lane is not None
    worktree = Path(lane["worktree"])
    if actual_binary:
        (worktree / "blob.bin").write_bytes(b"\x00\x01\x02")
        git(worktree, "add", "blob.bin")
    else:
        (worktree / "a.txt").write_text(
            "two\nGIT binary patch\nBinary files a/x and b/x differ\n",
            encoding="utf-8",
        )
        git(worktree, "add", "a.txt")
    git(worktree, "commit", "-m", "test binary marker handling")
    head = git(worktree, "rev-parse", "HEAD")
    LaneStore(audit).update(lane_id, expected_version=2, head_sha=head)

    if actual_binary:
        with pytest.raises(HostVerifyError, match="review_diff_unavailable_or_sensitive"):
            authority.start_review(lane_id)
        assert runner.started == {}
    else:
        out = authority.start_review(lane_id)
        assert out["child_id"] == "subagent-test-review"
        assert runner.started["review_isolated"] is True
        assert "+GIT binary patch" in runner.started["task"]
    assert not (audit / "verify_receipts.jsonl").exists()


def test_merge_reuses_existing_exact_code_review_and_revalidates_it(host):
    authority, runner, _, lane_id, *_ = host

    class ExistingCodeReview:
        def __init__(self):
            self.valid = True
            self.calls = []
        def reusable_push_pass_for_merge(self, **kwargs):
            self.calls.append(kwargs)
            if not self.valid:
                return None
            return {
                "source_child_id": "push-review-1",
                "candidate_sha256": "candidate-digest",
                "base_sha": kwargs["base_sha"], "head_sha": kwargs["head_sha"],
                "worktree": str(Path(kwargs["worktree"]).resolve()),
                "content_fingerprint": "content-fingerprint",
                "reviewer_model": "glm/glm-5.3-flash",
                "reviewer_observed_model": "glm-5.3-flash",
                "policy_digest": "policy-digest", "scope": "tree", "created_at": 1.0,
            }

    existing = ExistingCodeReview()
    reuse_authority = HostVerifyAuthority(
        audit_dir=authority.audit_dir, repo_root=authority.repo_root,
        runner=runner, escalation_store=authority.escalation_store,
        reviewer_models_raw="glm/glm-5.3-flash", code_review_authority=existing,
    )
    started = reuse_authority.start_review(lane_id)
    assert started["accepted"] is True and started["reused"] is True
    assert started["reused_from_child_id"] == "push-review-1"
    assert runner.started == {}  # no second model call
    frozen, digest = reuse_authority._attest(started["child_id"], "owner-session")
    assert frozen.reused_from == "push-review-1" and digest
    request = reuse_authority.request(lane_id=lane_id, child_id=started["child_id"])
    assert "复用同一精确候选" in request["justification"]
    assert existing.calls[-1]["source_child_id"] == "push-review-1"
    pending = reuse_authority.escalation_store.get(request["id"])
    assert pending is not None
    receipt_id = reuse_authority.issue(pending, approver="web:session:12345678")
    receipts = load_receipts(authority.audit_dir / "verify_receipts.jsonl")
    issued = receipts[receipt_id]
    assert "host-code-review-reuse:push-review-1:" in issued["evidence"]

    existing.valid = False
    with pytest.raises(HostVerifyError, match="reused_code_review_no_longer_valid"):
        reuse_authority._attest(started["child_id"], "owner-session")



def test_terminal_merge_review_retry_does_not_spawn_or_extend_deadline(host, monkeypatch):
    authority, runner, _, lane_id, *_ = host
    first = authority.start_review(lane_id)
    monkeypatch.setattr(runner, "start", lambda **kwargs: pytest.fail("duplicate Reviewer"))
    resumed = authority.start_review(lane_id)
    assert resumed["resumed_terminal"] is True
    assert resumed["child_id"] == first["child_id"]
    assert resumed["review_expires_at"] == first["review_expires_at"]
    assert authority.request(lane_id=lane_id, child_id=resumed["child_id"])["request_kind"] == "verify_receipt"


def test_terminal_merge_review_does_not_recover_authority_from_disk(host):
    authority, runner, store, lane_id, repo, audit = host
    first = authority.start_review(lane_id)
    restarted = HostVerifyAuthority(audit_dir=audit, repo_root=repo, runner=runner,
                                    escalation_store=store, reviewer_models_raw="glm/glm-5.3-flash")
    lane, _, diff = restarted._lane(lane_id)
    assert restarted._resume_terminal_review(lane, "owner-session", diff) is None
    with pytest.raises(HostVerifyError, match="review_not_host_owned_or_expired"):
        restarted.request(lane_id=lane_id, child_id=first["child_id"])


def test_host_verify_receipt_cannot_resume_on_different_head(host):
    authority, runner, store, lane_id, *_ = host
    rec = requested(host)
    receipt_id = authority.issue(store.get(rec["id"]), approver="web:session:12345678")
    receipts = load_receipts(authority.audit_dir / "verify_receipts.jsonl")
    entry = {"lane_id": lane_id, "verify_ref": receipt_id,
             "base_main_sha": runner.facts["base_sha"], "head_sha": runner.facts["head_sha"]}
    assert check_verify_covers_base(entry, receipts)["verdict"] == "pass"
    assert check_verify_covers_base({**entry, "head_sha": "f" * 40}, receipts)["reason_code"] == "verify_stale"
    receipts[receipt_id]["head_sha"] = ""
    assert check_verify_covers_base(entry, receipts)["reason_code"] == "verify_stale"


def test_host_binds_exact_frozen_read_scope_and_restores_parent(host):
    from llm_loop.core.run_context import current_frozen_review
    from llm_loop.tools.frozen_review_read import FrozenReviewRead

    authority, runner, _, lane_id, _, _ = host
    assert current_frozen_review.get() is None
    out = authority.start_review(lane_id)
    scope = runner.started["frozen_read"]
    assert isinstance(scope, FrozenReviewRead)
    assert scope.head == authority._reviews[out["child_id"]].head
    assert scope.root == Path(runner.started["review_workspace"])
    assert scope.parent == "owner-session"
    assert current_frozen_review.get() is None


def test_running_review_is_resumed_without_new_child_or_receipt(host, monkeypatch):
    authority, runner, _, lane_id, _, _ = host
    first = authority.start_review(lane_id)
    monkeypatch.setattr(runner, "review_terminal_current", lambda *_: None)
    monkeypatch.setattr(runner, "result_current", lambda *_a, **_k: (
        True, "ok", {"parent_id": "owner-session", "state": "running", "local_active": True}
    ), raising=False)
    def forbidden_start(**_kwargs):
        pytest.fail("duplicate reviewer")
    monkeypatch.setattr(runner, "start", forbidden_start)
    resumed = authority.start_review(lane_id)
    assert resumed["resumed_running"] is True
    assert resumed["child_id"] == first["child_id"]
    assert resumed["review_expires_at"] == first["review_expires_at"]
    with pytest.raises(HostVerifyError):
        authority.request(lane_id=lane_id, child_id=first["child_id"])


def test_local_validation_plan_does_not_spawn_or_issue_receipt(host):
    from llm_loop.introspection.host_verify_issuer import MergeReviewStartTool

    authority, runner, _, lane_id, repo, audit = host
    tool = MergeReviewStartTool(authority)
    before = set(audit.glob("*"))
    out = tool.execute(action="plan", lane_id=lane_id)
    plan = json.loads(out.content)
    assert plan["lane_id"] == lane_id and plan["base_sha"] == git(repo, "rev-parse", "main")
    assert plan["candidate_sha"] == runner.facts["head_sha"]
    assert plan["full_r9"] == "required"  # unclassified a.txt
    assert plan["review_required"] and not plan["execution_qualified"]
    assert runner.started == {} and authority._reviews == {}
    assert set(audit.glob("*")) == before
    with pytest.raises(HostVerifyError):
        authority.request(lane_id=lane_id, child_id="plan", scope="local_merge")


def test_local_validation_plan_rejects_dirty_or_stale_candidate(host):
    from llm_loop.introspection.host_verify_issuer import MergeReviewStartTool

    authority, runner, _, lane_id, repo, _ = host
    tool = MergeReviewStartTool(authority)
    lane = LaneStore(authority.audit_dir).get(lane_id)
    path = Path(lane["worktree"]) / "a.txt"
    path.write_text("dirty\n")
    assert "lane_worktree_dirty" in tool.execute(action="plan", lane_id=lane_id).content
    git(path.parent, "restore", "a.txt")
    git(repo, "commit", "--allow-empty", "-m", "advance main")
    # EVO-ae85e805（D）：main 已前进 → 细分原因码 + 处置提示（仍拒绝）。
    plan_out = tool.execute(action="plan", lane_id=lane_id).content
    assert "lane_base_stale_main_advanced" in plan_out
    assert "main 已前进" in plan_out
    assert runner.started == {} and authority._reviews == {}


@pytest.mark.parametrize("remove_receipt", [False, True])
def test_real_verify_request_registers_and_wakes_only_for_issued_receipt(host, remove_receipt):
    from llm_loop.core.run_context import current_workspace_root
    from llm_loop.introspection.goal import GoalStore
    from llm_loop.introspection.host_verify_issuer import VerifyReceiptRequestTool
    from llm_loop.tools.escalation import resume_enqueue_once
    from llm_loop.web.human_turn_queue import HumanTurnQueue

    authority, _, store, lane_id, repo, audit = host
    goals = GoalStore(audit)
    goals.create("deliver verified candidate", "owner-session")
    store._goal_identity_getter = goals.active_identity
    tok = current_workspace_root.set(str(repo))
    try:
        out = authority.start_review(lane_id)
        result = VerifyReceiptRequestTool(authority).execute(lane_id=lane_id, child_id=out["child_id"], scope="merge")
        assert "已登记原 Goal 的审批接续" in result.content
    finally:
        current_workspace_root.reset(tok)
    rec = store.list()[0]
    approved, reason = human_decide(store, rec, authority)
    assert approved, reason
    queue = HumanTurnQueue(str(audit.parent), workspace_scope=str(repo))
    assert len(store.pending_resumes()) == 1
    assert resume_enqueue_once(store, queue, store.get(rec["id"]), audit_dir=str(audit)) == "enqueued"
    assert resume_enqueue_once(store, queue, store.get(rec["id"]), audit_dir=str(audit)) == "duplicate"
    if not remove_receipt:
        claimed = queue.dispatch_claim("owner-session", claimed_by="server-fallback", expected_workspace_scope=str(repo))
        assert claimed and claimed["origin_operation_id"] == rec["id"]
        return
    # Removing the receipt cannot authorize a wake or a merge.
    (audit / "verify_receipts.jsonl").unlink()
    assert not store.pending_resumes()
    assert queue.dispatch_claim("owner-session", claimed_by="server-fallback", expected_workspace_scope=str(repo)) is None
    assert queue.snapshot_items()[0]["status"] == "cancelled"


def test_issued_merge_receipt_reused_after_restart_without_new_authority(host, monkeypatch):
    from llm_loop.introspection.host_verify_issuer import MergeReviewStartTool

    authority, runner, store, lane_id, repo, audit = host
    first = authority.start_review(lane_id)
    rec = authority.request(lane_id=lane_id, child_id=first["child_id"], scope="merge")
    ok, reason = human_decide(store, rec, authority)
    assert ok, reason
    path = audit / "verify_receipts.jsonl"
    before = path.read_bytes()
    approved = store.get(rec["id"])
    restarted = HostVerifyAuthority(audit_dir=audit, repo_root=repo, runner=runner,
                                    escalation_store=store, reviewer_models_raw="glm/glm-5.3-flash")
    monkeypatch.setattr(runner, "start", lambda **kw: pytest.fail("duplicate Reviewer"))
    out = restarted.start_review(lane_id)
    assert out["existing_receipt"] and out["verify_ref"] == approved["verify_receipt_id"]
    assert "child_id" not in out and restarted._reviews == {}
    result = MergeReviewStartTool(restarted).execute(lane_id=lane_id)
    assert result.status == ToolResultStatus.SUCCESS
    assert out["verify_ref"] in result.content and "未重审" in result.content
    assert path.read_bytes() == before and store.pending_count() == 0
    with pytest.raises(HostVerifyError, match="review_not_host_owned_or_expired"):
        restarted.request(lane_id=lane_id, child_id=first["child_id"])


@pytest.mark.parametrize("changes", [
    {"head_sha": "f" * 40}, {"base_sha": "e" * 40}, {"lane_id": "lane-ffffffff"},
    {"scope": "focused"}, {"reviewer": "other/model"}, {"result": "fail"},
    {"created_at": "2000-01-01T00:00:00+00:00"}, {"ttl_s": 0},
    {"evidence": "legacy"}, {"evidence": "host-review:fake"},
])
def test_issued_merge_receipt_lookup_rejects_invalid_or_stale_receipt(host, changes):
    authority, runner, store, lane_id, repo, audit = host
    first = authority.start_review(lane_id)
    rec = authority.request(lane_id=lane_id, child_id=first["child_id"], scope="merge")
    ok, reason = human_decide(store, rec, authority)
    assert ok, reason
    path = audit / "verify_receipts.jsonl"
    ref = store.get(rec["id"])["verify_receipt_id"]
    row = load_receipts(path)[ref]
    with path.open("a") as f:
        f.write(json.dumps({**row, **changes}) + "\n")
    restarted = HostVerifyAuthority(audit_dir=audit, repo_root=repo, runner=runner,
                                    escalation_store=store, reviewer_models_raw="glm/glm-5.3-flash")
    out = restarted.start_review(lane_id)
    assert out["child_id"] == first["child_id"] and not out.get("existing_receipt")


def test_merge_review_start_same_candidate_reservation_is_released_on_failure(host, monkeypatch):
    authority, runner, _, lane_id, *_ = host
    original = runner.start
    calls = []

    def refuse(**kwargs):
        calls.append(1)
        with pytest.raises(HostVerifyError, match="review_start_in_progress_same_candidate"):
            authority.start_review(lane_id)
        return {"accepted": False, "detail": "test refusal"}

    monkeypatch.setattr(runner, "start", refuse)
    with pytest.raises(HostVerifyError, match="review_start_refused"):
        authority.start_review(lane_id)
    assert calls == [1] and not authority._starting
    monkeypatch.setattr(runner, "start", original)
    assert authority.start_review(lane_id)["child_id"] == "subagent-test-review"
    assert not authority._starting


@pytest.fixture
def local_validation_host(host):
    authority, runner, store, lane_id, repo, audit = host
    # Create a genuine exact low-risk range in the existing repository fixture.
    git(repo, "checkout", "main")
    (repo / "README.md").write_text("Original documentation.\n")
    git(repo, "add", "README.md")
    git(repo, "commit", "-m", "documentation base")
    base = git(repo, "rev-parse", "HEAD")
    lane = LaneStore(audit).get(lane_id)
    wt = Path(lane["worktree"])
    git(wt, "reset", "--hard", base)
    (wt / "README.md").write_text("Updated documentation.\n")
    git(wt, "add", "README.md")
    git(wt, "commit", "-m", "documentation correction")
    head = git(wt, "rev-parse", "HEAD")
    LaneStore(audit).update(lane_id, expected_version=lane["version"],
                            base_main_sha=base, head_sha=head, paths=["README.md"])
    return host


def test_local_validation_uses_real_host_approval_and_exact_receipt(local_validation_host, monkeypatch):
    from llm_loop.introspection.host_verify_issuer import MergeReviewStartTool
    from llm_loop.tools.review_risk import LOCAL_VALIDATOR

    authority, runner, store, lane_id, repo, audit = local_validation_host
    monkeypatch.setattr(runner, "start", lambda **kw: pytest.fail("unexpected independent reviewer"))
    result = MergeReviewStartTool(authority).execute(action="validate", lane_id=lane_id)
    assert result.status == ToolResultStatus.SUCCESS and "非独审 PASS" in result.content
    out = authority.start_local_validation(lane_id)
    assert out["local_validation_only"] and not out["proof"]["independent_review"]
    assert not out["proof"]["release_qualified"]
    with pytest.raises(HostVerifyError, match="local_validation_scope_required"):
        authority.request(lane_id=lane_id, child_id=out["child_id"], scope="merge")
    rec = authority.request(lane_id=lane_id, child_id=out["child_id"], scope="local_merge")
    assert not (audit / "verify_receipts.jsonl").exists()
    assert "非 Reviewer PASS" in rec["justification"]
    ok, reason = human_decide(store, rec, authority)
    assert ok, reason
    ref = store.get(rec["id"])["verify_receipt_id"]
    path = audit / "verify_receipts.jsonl"
    before = path.read_bytes()
    rows = load_receipts(path)
    row = rows[ref]
    assert row["reviewer"] == LOCAL_VALIDATOR and row["scope"] == "local_merge"
    entry = {"lane_id": lane_id, "base_main_sha": row["base_sha"], "head_sha": row["head_sha"], "verify_ref": ref}
    assert check_verify_covers_base(entry, rows)["verdict"] == "pass"
    assert check_verify_covers_base({**entry, "head_sha": ""}, rows)["verdict"] == "fail"
    assert check_verify_covers_base(entry, {ref: {**row, "scope": "merge"}})["verdict"] == "fail"
    assert check_verify_covers_base(entry, {ref: {**row, "carryover_of": "old"}})["verdict"] == "fail"
    restarted = HostVerifyAuthority(audit_dir=audit, repo_root=repo, runner=runner,
                                    escalation_store=store, reviewer_models_raw="glm/glm-5.3-flash")
    reused = restarted.start_local_validation(lane_id)
    assert reused["existing_receipt"] and reused["local_validation_only"] and reused["verify_ref"] == ref
    assert path.read_bytes() == before


def test_local_validation_rejects_unclassified_candidate(host):
    authority, runner, _, lane_id, _, audit = host
    with pytest.raises(HostVerifyError, match="local_validation_proof_unavailable_review_required"):
        authority.start_local_validation(lane_id)
    assert not authority._reviews and not runner.started
    assert not (audit / "verify_receipts.jsonl").exists()


def test_local_validation_cannot_replace_existing_independent_review(local_validation_host):
    authority, runner, _, lane_id, *_ = local_validation_host
    authority.start_review(lane_id)
    # R6.1：拒绝方向不变，reason_code 改为按真实义务状态给出。该 fixture 的 Reviewer
    # 终态身份与冻结候选不一致 → 属阻断性结论（含过期也不得降级），不再是"必须 settle"。
    with pytest.raises(HostVerifyError, match="independent_review_verdict_requires_rereview"):
        authority.start_local_validation(lane_id)


def test_explicit_independent_review_not_replaced_by_local_proof(local_validation_host):
    authority, runner, store, lane_id, repo, audit = local_validation_host
    out = authority.start_local_validation(lane_id)
    rec = authority.request(lane_id=lane_id, child_id=out["child_id"], scope="local_merge")
    ok, reason = human_decide(store, rec, authority)
    assert ok, reason
    independent = authority.start_review(lane_id)
    assert independent["child_id"] == "subagent-test-review"
    assert not independent.get("existing_receipt") and runner.started
    # R6.1：已签发的 local_merge 凭证也不能让独立审查义务降级；reason_code 按真实状态给出。
    with pytest.raises(HostVerifyError, match="independent_review_verdict_requires_rereview"):
        authority.start_local_validation(lane_id)


def test_local_validation_expiry_never_revives_old_pending_request(local_validation_host, monkeypatch):
    import dataclasses

    authority, runner, store, lane_id, *_ = local_validation_host
    first = authority.start_local_validation(lane_id)
    child = first["child_id"]
    rec = authority.request(lane_id=lane_id, child_id=child, scope="local_merge")
    frozen = authority._reviews[child]
    authority._reviews[child] = dataclasses.replace(frozen, created=frozen.created - 7200)
    second = authority.start_local_validation(lane_id)
    assert second["child_id"] != child
    with pytest.raises(HostVerifyError, match="review_not_host_owned_or_expired"):
        authority.issue(store.get(rec["id"]), approver="web:session:12345678")


def test_local_validation_approval_wake_uses_actual_issued_receipt(local_validation_host):
    from llm_loop.introspection.goal import GoalStore
    from llm_loop.introspection.host_verify_issuer import VerifyReceiptRequestTool
    from llm_loop.tools.escalation import resume_enqueue_once
    from llm_loop.web.human_turn_queue import HumanTurnQueue

    authority, runner, store, lane_id, repo, audit = local_validation_host
    goals = GoalStore(audit)
    goals.create("local validation delivery", "owner-session")
    store._goal_identity_getter = goals.active_identity
    tok = current_workspace_root.set(str(repo))
    try:
        out = authority.start_local_validation(lane_id)
        result = VerifyReceiptRequestTool(authority).execute(lane_id=lane_id, child_id=out["child_id"], scope="local_merge")
        assert "已登记原 Goal 的审批接续" in result.content
    finally:
        current_workspace_root.reset(tok)
    rec = store.list()[0]
    approved, reason = human_decide(store, rec, authority)
    assert approved, reason
    queue = HumanTurnQueue(str(audit.parent), workspace_scope=str(repo))
    assert resume_enqueue_once(store, queue, store.get(rec["id"]), audit_dir=str(audit)) == "enqueued"
    assert resume_enqueue_once(store, queue, store.get(rec["id"]), audit_dir=str(audit)) == "duplicate"
    claimed = queue.dispatch_claim("owner-session", claimed_by="server-fallback", expected_workspace_scope=str(repo))
    assert claimed and claimed["origin_operation_id"] == rec["id"]


# ---------------------------------------------- 大型候选分批独立审查（正式分批独审）


class BatchedReviewRunner:
    """多单元 Reviewer 替身：逐字回显任务内冻结身份，便于验证绑定与各类拒绝。"""

    def __init__(self) -> None:
        self.tasks: dict[str, dict] = {}
        self.verdict = "PASS"
        self.independent = True
        self.override: dict[str, object] = {}
        self.drop: set[str] = set()
        self.counter = 0

    def start(self, **kwargs):
        self.counter += 1
        child = f"subagent-unit-{self.counter}"
        self.tasks[child] = dict(kwargs)
        return {"accepted": True, "child_id": child, "model": kwargs.get("model")}

    def review_terminal_current(self, child_id, parent):
        if parent != "owner-session" or child_id not in self.tasks:
            return None
        task = str(self.tasks[child_id].get("task") or "")
        facts: dict[str, object] = {}
        for line in task.splitlines():
            for key in ("lane_id", "base_sha", "head_sha", "plan_id", "batch_kind",
                        "batch_paths_sha256", "batch_diff_sha256", "frozen_diff_sha256"):
                if line.startswith(key + "="):
                    facts[key] = line.split("=", 1)[1]
        facts["batch_index"] = int(task.split("batch_index=", 1)[1].split("\n", 1)[0])
        facts["full_diff_sha256"] = facts.pop("frozen_diff_sha256", "")
        payload: dict[str, object] = {
            "gate": "merge", "verdict": self.verdict, "p0": 0, "p1": 0,
            "lane_id": facts.get("lane_id"), "base_sha": facts.get("base_sha"),
            "head_sha": facts.get("head_sha"),
        }
        for key in ("plan_id", "batch_kind", "batch_index", "batch_paths_sha256",
                    "batch_diff_sha256", "full_diff_sha256"):
            payload[key] = facts.get(key)
        payload.update(self.override)
        for key in self.drop:
            payload.pop(key, None)
        if self.verdict != "PASS":
            payload["p1"] = 1
            payload["findings"] = [_finding("P1")]
        return {"review_isolated": self.independent, "final_answer": json.dumps(payload)}


@pytest.fixture
def batched_host(tmp_path, monkeypatch):
    """分批机制夹具：4 路径 × 120K（冻结 diff ≈480K）。

    冻结上限 2026-12-18 提到 1M 后，该规模在生产配置下走单审；本夹具只测分批
    机制本身，故把阈值钉回 400K 保持原计划形状（pair 单元数随路径数平方增长：
    放大到 >1M 至少要 6 路径，6 对会变成 15 对并冲掉多个循环上限）。真实新边界由
    test_host_frozen_diff_has_separate_bounded_large_patch_budget 覆盖，>1M 真实
    走分批由 scale51_host 覆盖。
    """
    import llm_loop.introspection.host_verify_issuer as hvi

    monkeypatch.setattr(hvi, "_FROZEN_DIFF_LIMIT", 400_000)
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    git(repo, "config", "user.email", "test@example.org")
    git(repo, "config", "user.name", "Test")
    names = ["src/a.py", "src/b.py", "src/c.py", "src/d.py"]
    for name in names:
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("base\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "base")
    base = git(repo, "rev-parse", "HEAD")
    git(repo, "update-ref", "refs/remotes/origin/main", base)
    worktree = tmp_path / "lane"
    git(repo, "worktree", "add", "-b", "fix/host-verify-batched", str(worktree))
    for name in names:
        (worktree / name).write_text("x" * 120000 + "\n", encoding="utf-8")
    git(worktree, "add", ".")
    git(worktree, "commit", "-m", "big")
    head = git(worktree, "rev-parse", "HEAD")
    audit = tmp_path / "data" / "audit"
    lane_store = LaneStore(audit)
    lane = lane_store.create(
        branch="fix/host-verify-batched", worktree=str(worktree),
        base_main_sha=base, goal_id="goal-test", paths=names,
    )
    lane_store.update(lane.lane_id, expected_version=1, status="verifying", head_sha=head)
    escalation = EscalationStore(audit / "escalation_requests.json")
    runner = BatchedReviewRunner()
    authority = HostVerifyAuthority(
        audit_dir=audit, repo_root=repo, runner=runner, escalation_store=escalation,
        reviewer_models_raw="glm/glm-5.3-flash",
    )
    tok = current_session_id.set("owner-session")
    try:
        yield authority, runner, escalation, lane.lane_id, repo, audit
    finally:
        current_session_id.reset(tok)


def _binding(lane, models=("glm/glm-5.3-flash",)):
    return {
        "lane_id": str(lane["lane_id"]), "base": str(lane["base_main_sha"]),
        "head": str(lane["head_sha"]), "owner": str(lane.get("owner_session_id") or ""),
        "models": list(models),
    }


def _plan_of(authority, lane_id):
    lane, changed, diff = authority._lane(lane_id, diff_limit=_BATCHED_FROZEN_DIFF_LIMIT)
    names = changed.splitlines()
    return lane, names, diff, _batch_plan(diff, names, _binding(lane))


def _drive(authority, lane_id, limit=8):
    """逐轮 start 直到全局整合单元已派发（并发上限外的单元在后续轮次推进）。"""
    out = authority.start_review(lane_id)
    for _ in range(limit):
        if out.get("global_unit_state") in ("spawned", "pass"):
            return out
        out = authority.start_review(lane_id)
    raise AssertionError("plan did not reach the global integration unit")


def _synthetic_candidate(path_count, per_path_lines, decl_every=31):
    """合成大候选：decl_every 控制变更声明密度（真实 B18 约 17.5% 契约占比）。"""
    names = [f"src/pkg/mod_{i:03d}.py" for i in range(path_count)]
    parts = []
    for name in names:
        rows = []
        for i in range(per_path_lines):
            if i % decl_every == 0:
                rows.append(f"+def handler_{i}(arg):\n")
            elif i % decl_every == 1:
                rows.append(f"+CONST_{i} = {i}\n")
            else:
                rows.append(f"+value_{i} = {i}\n")
        body = "".join(rows)
        parts.append(
            f"diff --git a/{name} b/{name}\n--- a/{name}\n+++ b/{name}\n"
            f"@@ -0,0 +1,{per_path_lines} @@\n{body}"
        )
    return "".join(parts), names


def test_batched_sections_partition_frozen_diff_without_truncation(batched_host):
    authority, _, _, lane_id, *_ = batched_host
    _lane, names, diff, (plan_id, mode, ceiling, units, brief) = _plan_of(authority, lane_id)
    assert len(diff) > 400_000
    sections = _split_frozen_sections(diff, names)
    assert "".join(sections[name] for name in names) == diff
    assert mode == "batch_pair_global"
    assert {u.kind for u in units} == {"batch", "pair"}
    assert sorted(p for u in units if u.kind == "batch" for p in u.paths) == sorted(names)
    assert all(len(u.material) <= ceiling for u in units)
    assert review_coverage_complete(names, [u.paths for u in units if u.kind == "batch"])
    assert brief.paths == tuple(names)
    assert len(brief.paths_sha256) == 64 and len(brief.contracts_sha256) == 64
    assert plan_id


def test_batched_plan_covers_real_scale_candidate(batched_host):
    """真实规模（117 路径 / ~1.6M chars）：旧 max_groups=6 必然拒绝，新策略常量可覆盖。"""
    authority, _, _, lane_id, *_ = batched_host
    lane, _names, _diff, (_pid, _mode, ceiling, _units, _brief) = _plan_of(authority, lane_id)
    diff, names = _synthetic_candidate(117, 800)
    assert len(diff) > 1_500_000
    sections = _split_frozen_sections(diff, names)
    sizes = [(name, len(text)) for name, text in sections.items()]
    with pytest.raises(ValueError, match="review_batch_count_exceeded"):
        plan_full_test_pairs(sizes, ceiling_chars=ceiling, max_groups=6)
    plan_id, mode, ceiling2, units, brief = _batch_plan(diff, names, _binding(lane))
    batches = [u for u in units if u.kind == "batch"]
    pairs = [u for u in units if u.kind == "pair"]
    assert mode == "batch_pair_global"
    assert len(batches) >= 5 and len(pairs) >= 1
    assert all(len(u.material) <= ceiling2 for u in units)
    assert review_coverage_complete(names, [u.paths for u in batches])
    evidence = [
        {"kind": u.kind, "index": u.index, "child_id": f"c{i}",
         "paths_sha256": u.paths_sha256, "material_sha256": u.material_sha256,
         "answer_sha256": "0" * 64}
        for i, u in enumerate(units)
    ]
    payload = _global_payload(
        paths_sha256=brief.paths_sha256, contracts_sha256=brief.contracts_sha256,
        contracts_chars=len(brief.contracts), evidence=evidence,
        full_diff_sha256="a" * 64,
    )
    text = _global_brief_text(
        lane_id=str(lane["lane_id"]), base=str(lane["base_main_sha"]),
        head=str(lane["head_sha"]), worktree="/", plan_id=plan_id, owner="",
        models=("glm/glm-5.3-flash",), paths=brief.paths,
        paths_sha256=brief.paths_sha256, contracts=brief.contracts,
        contracts_sha256=brief.contracts_sha256, evidence=evidence,
        full_diff_sha256="a" * 64,
        payload_sha256=hashlib.sha256(payload.encode()).hexdigest(),
        total_units=len(units) + 1,
    )
    assert 100_000 < len(brief.contracts) < 350_000
    assert len(text) <= ceiling2
    assert plan_id


def test_batched_global_brief_over_budget_is_fail_closed(batched_host):
    """契约密度过高时全局简报超单次预算：必须 fail-closed，绝不截断契约。"""
    authority, _, _, lane_id, *_ = batched_host
    lane, _names, _diff, (_pid, _mode, ceiling, _units, _brief) = _plan_of(authority, lane_id)
    diff, names = _synthetic_candidate(117, 800, decl_every=2)
    sections = _split_frozen_sections(diff, names)
    contracts = "\n".join(
        f"{name}\t{line}"
        for name in names for line in sections[name].splitlines()
        if line.startswith("+def ") or line.startswith("+CONST_")
    )
    text = _global_brief_text(
        lane_id=str(lane["lane_id"]), base=str(lane["base_main_sha"]),
        head=str(lane["head_sha"]), worktree="/", plan_id="0" * 64, owner="",
        models=("glm/glm-5.3-flash",), paths=tuple(names),
        paths_sha256="a" * 64, contracts=contracts, contracts_sha256="b" * 64,
        evidence=[], full_diff_sha256="c" * 64, payload_sha256="d" * 64,
        total_units=1,
    )
    assert len(text) > ceiling


def test_batched_plan_identity_binds_lane_owner_and_models(batched_host):
    authority, _, _, lane_id, *_ = batched_host
    lane, names, diff, (plan_id, *_rest) = _plan_of(authority, lane_id)
    other_owner = dict(_binding(lane), owner="another-session")
    other_model = dict(_binding(lane), models=["other/model"])
    other_lane = dict(_binding(lane), lane_id="lane-00000000")
    assert _batch_plan(diff, names, other_owner)[0] != plan_id
    assert _batch_plan(diff, names, other_model)[0] != plan_id
    assert _batch_plan(diff, names, other_lane)[0] != plan_id


def test_batched_start_respects_concurrency_cap(batched_host):
    authority, _runner, _, lane_id, *_ = batched_host
    out = authority.start_review(lane_id)
    assert out["concurrency_cap"] == _BATCH_MAX_CONCURRENCY
    assert len(out["spawned"]) == _BATCH_MAX_CONCURRENCY
    assert len(out["pending"]) == out["plan_units"] - 1 - _BATCH_MAX_CONCURRENCY
    assert {u["reason"] for u in out["pending"]} == {"concurrency_cap"}
    assert out["global_unit_state"] == "blocked_by_incomplete_units"
    for unit in out["spawned"]:
        started = authority.runner.tasks[unit["child_id"]]
        task = started["task"]
        assert f"plan_id={out['plan_id']}" in task
        assert f"batch_kind={unit['kind']}" in task
        assert f"batch_index={unit['index']}" in task
        assert f"frozen_diff_sha256={out['frozen_diff_sha256']}" in task
        assert "<frozen_diff>" in task and "</frozen_diff>" in task
        assert started["review_isolated"] is True
        assert started["required_tools"] == ["read_file", "search_files"]


def test_batched_all_units_pass_then_human_issues_plan_receipt(batched_host):
    authority, _, store, lane_id, _, audit = batched_host
    out = _drive(authority, lane_id)
    assert out["global_unit_state"] == "spawned"
    rec = authority.request(lane_id=lane_id, child_id=out["child_id"], scope="merge")
    blob = json.dumps(rec, ensure_ascii=False)
    assert "分批独立审查已全部 PASS" in blob
    assert "非单一整候选 Reviewer PASS" in blob
    assert "全局整合单元" in blob
    approved, reason = human_decide(store, rec, authority)
    assert reason == ""
    row = load_receipts(audit / "verify_receipts.jsonl")[approved["verify_receipt_id"]]
    assert row["evidence"].startswith(f"host-review:batched:{out['plan_id']}:")
    assert row["reviewer"] == "glm/glm-5.3-flash"


def test_batched_resume_reuses_pass_units_without_respawn(batched_host):
    authority, runner, _, lane_id, *_ = batched_host
    out = _drive(authority, lane_id)
    before = runner.counter
    again = authority.start_review(lane_id)
    assert again["spawned"] == []
    assert len(again["resumed_pass"]) == out["plan_units"] - 1
    assert runner.counter == before
    assert again["global_unit_state"] == "pass"


def test_batched_missing_global_unit_blocks_issuance(batched_host):
    """缺全局反例：批/对全 PASS 但全局整合单元缺失 → 拒绝签发。"""
    authority, _, _, lane_id, *_ = batched_host
    out = _drive(authority, lane_id)
    gchild = out["global_unit_child_id"]
    del authority._reviews[gchild]
    authority._obligation_rows.pop(gchild, None)
    with pytest.raises(HostVerifyError, match="review_global_unit_missing"):
        authority.request(lane_id=lane_id, child_id=out["child_id"], scope="merge")


def test_batched_global_material_tamper_blocks_issuance(batched_host):
    authority, _, _, lane_id, *_ = batched_host
    out = _drive(authority, lane_id)
    gchild = out["global_unit_child_id"]
    frozen = authority._reviews[gchild]
    authority._reviews[gchild] = dataclasses.replace(frozen, batch_diff_sha256="0" * 64)
    with pytest.raises(HostVerifyError, match="review_global_material_changed"):
        authority.request(lane_id=lane_id, child_id=out["child_id"], scope="merge")


def test_batched_missing_unit_blocks_issuance(batched_host):
    authority, _, _, lane_id, *_ = batched_host
    out = _drive(authority, lane_id)
    victim = out["resumed_pass"][0]["child_id"]
    del authority._reviews[victim]
    authority._obligation_rows.pop(victim, None)
    with pytest.raises(HostVerifyError, match="review_batch_unit_missing"):
        authority.request(lane_id=lane_id, child_id=out["child_id"], scope="merge")


def test_batched_unit_material_tamper_blocks_issuance(batched_host):
    authority, _, _, lane_id, *_ = batched_host
    out = _drive(authority, lane_id)
    victim = out["resumed_pass"][0]["child_id"]
    frozen = authority._reviews[victim]
    authority._reviews[victim] = dataclasses.replace(frozen, batch_diff_sha256="0" * 64)
    with pytest.raises(HostVerifyError, match="review_batch_material_changed"):
        authority.request(lane_id=lane_id, child_id=out["child_id"], scope="merge")


def test_batched_unit_identity_forgery_rejected(batched_host):
    authority, runner, _, lane_id, *_ = batched_host
    out = _drive(authority, lane_id)
    runner.override = {"batch_index": 99}
    with pytest.raises(HostVerifyError, match="review_batch_identity_invalid"):
        authority.request(lane_id=lane_id, child_id=out["child_id"], scope="merge")


def test_batched_single_unit_is_not_issuable(batched_host):
    authority, _, _, lane_id, *_ = batched_host
    out = _drive(authority, lane_id)
    unit_child = out["resumed_pass"][0]["child_id"]
    with pytest.raises(HostVerifyError, match="review_batch_unit_not_issuable"):
        authority.request(lane_id=lane_id, child_id=unit_child, scope="merge")


def test_batched_wrong_lane_rejected(batched_host):
    authority, _, _, lane_id, *_ = batched_host
    out = _drive(authority, lane_id)
    with pytest.raises(HostVerifyError, match="review_lane_mismatch"):
        authority.request(lane_id="lane-00000000", child_id=out["child_id"], scope="merge")


def test_batched_revise_unit_blocks_and_cannot_be_respawned(batched_host):
    authority, runner, _, lane_id, *_ = batched_host
    out = _drive(authority, lane_id)
    runner.verdict = "REVISE"
    with pytest.raises(HostVerifyError):
        authority.request(lane_id=lane_id, child_id=out["child_id"], scope="merge")
    with pytest.raises(HostVerifyError, match="independent_review_verdict_requires_rereview"):
        authority.start_review(lane_id)


def test_batched_aged_plan_evidence_still_issues(batched_host):
    """证据时钟：整计划 PASS 后，即使计划记录早已越过自发起 TTL 仍可签发。"""
    authority, _, store, lane_id, *_ = batched_host
    out = _drive(authority, lane_id)
    frozen = authority._reviews[out["child_id"]]
    authority._reviews[out["child_id"]] = dataclasses.replace(frozen, created=frozen.created - 3601)
    rec = authority.request(lane_id=lane_id, child_id=out["child_id"], scope="merge")
    approved, reason = human_decide(store, rec, authority)
    assert reason == "" and approved["verify_receipt_id"]


def test_batched_expired_approval_cannot_issue_but_can_rerequest(batched_host):
    """审批窗口：整计划 PASS 但审批请求过期 → 拒绝签发；证据仍有效，可重新申请。"""
    authority, _, store, lane_id, *_ = batched_host
    out = _drive(authority, lane_id)
    rec = _expire_approval(
        store, authority.request(lane_id=lane_id, child_id=out["child_id"], scope="merge"),
    )
    # 真实流程：人工批准 → Host 因审批窗口过期拒绝 → 申请落终态 failed。
    approved, reason = human_decide(store, rec, authority)
    assert approved is None
    assert reason == "host_verify_issue_failed: verify_approval_request_expired"
    # 重新申请（此时旧卡已非 pending，不会被幂等复用）：同一证据仍有效，无需重做独审。
    again = authority.request(lane_id=lane_id, child_id=out["child_id"], scope="merge")
    assert again["id"] != rec["id"]
    approved2, reason2 = human_decide(store, again, authority)
    assert reason2 == "" and approved2["verify_receipt_id"]


def test_batched_unfinished_unit_past_execution_window_is_redispatched(batched_host):
    """执行窗口：仍在跑但已超窗口的单元按代数重派，不再永久占用并发槽位。"""
    authority, runner, _, lane_id, *_ = batched_host
    runner.independent = False  # 取不到真实隔离终态 → 一律视为未完成
    runner.result_current = lambda child, wait_seconds=0: (
        True, "", {
            "parent_id": "owner-session", "local_active": True,
            "state": "running", "cancel_requested": False,
        },
    )
    out = authority.start_review(lane_id)
    first = out["spawned"][0]
    # 未超窗口：仍在跑的单元只接续、不重派，也不占新槽位。
    live = authority.start_review(lane_id)
    assert any(u["child_id"] == first["child_id"] for u in live["resumed_running"])
    assert live["spawned"] == []
    # 超窗口：同一单元改为按代数重派，旧记录保留为证据（不再 ambiguous）。
    frozen = authority._reviews[first["child_id"]]
    authority._reviews[first["child_id"]] = dataclasses.replace(
        frozen, created=frozen.created - 3601,
    )
    again = authority.start_review(lane_id)
    replacement = [
        u for u in again["spawned"]
        if (u["kind"], u["index"]) == (first["kind"], first["index"])
    ]
    assert len(replacement) == 1
    assert replacement[0]["child_id"] != first["child_id"]
    assert again["plan_id"] == out["plan_id"]


def test_batched_aged_pass_unit_is_reused_not_redispatched(batched_host):
    """证据时钟：已完成 PASS 的单元越过自发起 TTL 仍按原 child 复用，不重派。"""
    authority, runner, _, lane_id, *_ = batched_host
    out = authority.start_review(lane_id)
    first = out["spawned"][0]
    frozen = authority._reviews[first["child_id"]]
    authority._reviews[first["child_id"]] = dataclasses.replace(
        frozen, created=frozen.created - 3601,
    )
    before = runner.counter
    again = authority.start_review(lane_id)
    assert again["plan_id"] == out["plan_id"]
    assert any(u["child_id"] == first["child_id"] for u in again["resumed_pass"])
    # 已结清单元一律不重派；本轮新派发的只可能是尚未完成的单元。
    passed = {(u["kind"], u["index"]) for u in again["resumed_pass"]}
    assert not [
        u for u in again["spawned"] if (u["kind"], u["index"]) in passed
    ]
    assert not [
        u for u in again["spawned"]
        if (u["kind"], u["index"]) == (first["kind"], first["index"])
    ]
    assert runner.counter > before  # 未完成单元照常推进


def test_batched_duplicate_plan_receipt_rejected(batched_host):
    """已签发后不再新建审批卡（前置拒绝）；签发索引不受账本"末行胜出"覆盖影响。"""
    authority, _, store, lane_id, _, _ = batched_host
    out = _drive(authority, lane_id)
    rec = authority.request(lane_id=lane_id, child_id=out["child_id"], scope="merge")
    approved, reason = human_decide(store, rec, authority)
    assert reason == "" and approved["verify_receipt_id"]
    assert out["plan_id"] in authority._plan_receipts
    with pytest.raises(HostVerifyError, match="review_plan_already_issued"):
        authority.request(lane_id=lane_id, child_id=out["child_id"], scope="merge")


def test_batched_two_cards_second_issue_rejected(batched_host):
    """两张不同审批卡在签发前同时存在：第二张必须在签发临界区内被拒（TOCTOU 兜底）。"""
    authority, _, store, lane_id, _, _ = batched_host
    out = _drive(authority, lane_id)
    first = authority.request(lane_id=lane_id, child_id=out["child_id"], scope="merge")
    second = authority.request(
        lane_id=lane_id, child_id=out["child_id"], scope="merge-second-card",
    )
    assert first["id"] != second["id"]
    approved, reason = human_decide(store, first, authority)
    assert reason == "" and approved["verify_receipt_id"]
    assert human_decide(store, second, authority)[0] is None
    _assert_settled_failed(store, second, "review_plan_already_issued")


def _fresh_authority(repo, audit, runner):
    return HostVerifyAuthority(
        audit_dir=audit, repo_root=repo, runner=runner,
        escalation_store=EscalationStore(audit / "escalation_requests.json"),
        reviewer_models_raw="glm/glm-5.3-flash",
    )


def _unit_count(authority, lane_id):
    _lane, _names, _diff, (_pid, _mode, _ceiling, units, _brief) = _plan_of(authority, lane_id)
    return len(units)


def test_batched_restart_cannot_issue_from_durable_rows(batched_host):
    authority, runner, _, lane_id, repo, audit = batched_host
    out = _drive(authority, lane_id)
    fresh = _fresh_authority(repo, audit, runner)
    with pytest.raises(HostVerifyError, match="review_not_host_owned_or_expired"):
        fresh.request(lane_id=lane_id, child_id=out["child_id"], scope="merge")


def test_batched_durable_revise_blocks_respawn_after_restart(batched_host):
    authority, runner, _, lane_id, repo, audit = batched_host
    out = authority.start_review(lane_id)
    runner.verdict = "REVISE"
    victim = out["spawned"][0]["child_id"]
    assert authority._observe_obligation(
        victim, authority._reviews[victim], "owner-session",
    ) == "revise_or_fail"
    fresh = _fresh_authority(repo, audit, runner)
    with pytest.raises(HostVerifyError, match="independent_review_verdict_requires_rereview"):
        fresh.start_review(lane_id)


def test_batched_restart_reuses_durable_pass_only_with_real_terminal(batched_host):
    """持久终态复用：重启后只有 runner 返回真实隔离终态才复用，否则重派。"""
    authority, runner, _, lane_id, repo, audit = batched_host
    out = _drive(authority, lane_id)
    before = runner.counter
    fresh = _fresh_authority(repo, audit, runner)
    again = fresh.start_review(lane_id)
    assert len(again["resumed_pass"]) == out["plan_units"] - 1
    assert [u["kind"] for u in again["spawned"]] == ["global"]
    assert again["global_unit_state"] == "spawned"
    assert runner.counter == before + 1


def test_batched_restart_without_real_terminal_respawns_units(batched_host):
    authority, runner, _, lane_id, repo, audit = batched_host
    _drive(authority, lane_id)
    runner.independent = False
    fresh = _fresh_authority(repo, audit, runner)
    again = fresh.start_review(lane_id)
    assert again["resumed_pass"] == []
    assert len(again["spawned"]) == _BATCH_MAX_CONCURRENCY
    assert len(again["pending"]) == _unit_count(fresh, lane_id) - _BATCH_MAX_CONCURRENCY
    assert again["global_unit_state"] == "blocked_by_incomplete_units"


def test_batched_stale_global_binding_is_redispatched_not_dead_end(batched_host):
    """P1：单元重派会改变全局载荷；过期绑定的全局单元必须按新载荷重派，而不是永久拒绝。"""
    authority, runner, _, lane_id, *_ = batched_host
    out = _drive(authority, lane_id)
    stale_global = out["global_unit_child_id"]
    victim = out["resumed_pass"][0]["child_id"]
    # 该单元取不到真实终态 → 必须重派；重派会改变全局载荷。
    original = runner.review_terminal_current
    runner.review_terminal_current = lambda child, parent: (
        None if child == victim else original(child, parent)
    )
    redispatch = authority.start_review(lane_id)
    assert redispatch["global_unit_state"] == "blocked_by_incomplete_units"
    final = authority.start_review(lane_id)
    assert final["global_unit_state"] == "spawned"
    assert final["global_unit_child_id"] != stale_global
    assert stale_global in authority._obligation_rows


def test_batched_projection_reports_queryable_child_then_settled_plan(batched_host):
    """P2-1：未结清时给出可查询的真实单元 child；整计划结清后不再 phantom in_flight。"""
    authority, _, _, lane_id, *_ = batched_host
    lane, _changed, _diff = authority._lane(lane_id, diff_limit=_BATCHED_FROZEN_DIFF_LIMIT)
    key = (lane_id, str(lane["base_main_sha"]), str(lane["head_sha"]))
    authority.start_review(lane_id)
    pending = authority._obligation_projection(key, "owner-session")
    assert pending["state"] == "in_flight"
    assert not pending["child_id"].startswith("batched-review:")
    assert pending["child_id"] in authority._reviews
    out = _drive(authority, lane_id)
    authority.request(lane_id=lane_id, child_id=out["child_id"], scope="merge")
    settled = authority._obligation_projection(key, "owner-session")
    assert settled["state"] == "pass"
    assert settled["reason_code"] == "independent_review_pass_use_trusted_reuse"


def test_obligation_ledger_dedupes_identical_rows(batched_host):
    """P2-3：同一事实重复落盘不再让账本无界增长（末行胜出语义不变）。"""
    authority, _, _, lane_id, *_ = batched_host
    out = authority.start_review(lane_id)
    child = out["spawned"][0]["child_id"]
    frozen = authority._reviews[child]
    path = authority._obligation_ledger_path()
    before = len([row for row in path.read_text(encoding="utf-8").splitlines() if row.strip()])
    for _ in range(5):
        authority._record_obligation(child, frozen, state="in_flight")
    after = len([row for row in path.read_text(encoding="utf-8").splitlines() if row.strip()])
    assert after == before
    assert authority._obligation_rows[child]["state"] == "in_flight"


def test_obligation_ledger_concurrent_appends_stay_parseable(batched_host):
    """P2-3：并发追加不得撕裂行——撕裂行会让账本永久 fail-closed 且无修复路径。"""
    import threading

    authority, _, _, lane_id, *_ = batched_host
    path = authority._obligation_ledger_path()

    def worker(tag: int) -> None:
        for index in range(20):
            authority._append_obligation({
                "child_id": f"probe-{tag}-{index}", "state": "in_flight",
                "note": "x" * 400,
            })

    threads = [threading.Thread(target=worker, args=(tag,)) for tag in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            json.loads(line)


def test_plan_projection_reaches_large_candidate(scale51_host):
    """P2-4：>1M 候选的只读投影必须可达（不放松单单元 Reviewer 材料上限）。"""
    authority, _, _, lane_id, *_ = scale51_host
    with pytest.raises(HostVerifyError, match="review_diff_too_large"):
        authority._lane(lane_id)
    lane = authority._lane_for_projection(lane_id)
    assert str(lane["lane_id"]) == lane_id


def test_batched_omitted_identity_field_is_retryable_not_blocking(batched_host):
    """P2-5：仅缺身份回显字段属未结清（可重派），不得被当成 REVISE 永久阻断。"""
    authority, runner, _, lane_id, *_ = batched_host
    out = _drive(authority, lane_id)
    runner.drop = {"batch_paths_sha256"}
    with pytest.raises(HostVerifyError) as exc:
        authority.request(lane_id=lane_id, child_id=out["child_id"], scope="merge")
    assert "independent_review_verdict_requires_rereview" not in str(exc.value)
    runner.drop = set()
    again = authority.start_review(lane_id)
    assert again["plan_id"] == out["plan_id"]


def test_batched_revise_at_issuance_records_blocking_obligation(batched_host):
    """P2-5：签发路径发现 REVISE 必须落阻断义务并给 R6 拒绝原因。"""
    authority, runner, _, lane_id, *_ = batched_host
    out = _drive(authority, lane_id)
    runner.verdict = "REVISE"
    with pytest.raises(HostVerifyError, match="independent_review_verdict_requires_rereview"):
        authority.request(lane_id=lane_id, child_id=out["child_id"], scope="merge")
    assert any(
        str(row.get("plan_id") or "") == out["plan_id"]
        and str(row.get("state") or "") == "revise_or_fail"
        for row in authority._obligation_rows.values()
    )


# ------------------------- 51 单元大候选：三时钟跨 1h 与重启（真实规模回归）


@pytest.fixture
def scale51_host(tmp_path):
    """50 路径 × 约 32K diff → 5 批 + 45 对 = 50 单元 + 1 必需全局 = 51 单元。"""
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    git(repo, "config", "user.email", "test@example.org")
    git(repo, "config", "user.name", "Test")
    (repo / "seed.txt").write_text("seed\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "base")
    base = git(repo, "rev-parse", "HEAD")
    git(repo, "update-ref", "refs/remotes/origin/main", base)
    worktree = tmp_path / "lane"
    git(repo, "worktree", "add", "-b", "fix/host-verify-scale51", str(worktree))
    names = [f"src/pkg/mod_{i:03d}.py" for i in range(50)]
    for name in names:
        path = worktree / name
        path.parent.mkdir(parents=True, exist_ok=True)
        # Retain all 59 declaration pairs and the original diff volume. Thousands
        # of unrelated assignments only inflated repeated contract extraction.
        decls = "".join(
            f"def handler_{i}(arg):\n    pass\nCONST_{i + 1} = {i + 1}\n"
            for i in range(0, 1800, 31)
        )
        padding = 32_313 - len(decls) - decls.count("\n") - 3  # '+' + '#' + LF
        path.write_text(decls + "#" + "x" * padding + "\n", encoding="utf-8")
    git(worktree, "add", ".")
    git(worktree, "commit", "-m", "big")
    head = git(worktree, "rev-parse", "HEAD")
    audit = tmp_path / "data" / "audit"
    lane_store = LaneStore(audit)
    lane = lane_store.create(
        branch="fix/host-verify-scale51", worktree=str(worktree),
        base_main_sha=base, goal_id="goal-test", paths=names,
    )
    lane_store.update(lane.lane_id, expected_version=1, status="verifying", head_sha=head)
    escalation = EscalationStore(audit / "escalation_requests.json")
    runner = BatchedReviewRunner()
    authority = HostVerifyAuthority(
        audit_dir=audit, repo_root=repo, runner=runner, escalation_store=escalation,
        reviewer_models_raw="glm/glm-5.3-flash",
    )
    tok = current_session_id.set("owner-session")
    try:
        yield authority, runner, escalation, lane.lane_id, repo, audit
    finally:
        current_session_id.reset(tok)


def _drive_all_units(authority, lane_id, unit_count, limit=40):
    """逐轮 start（并发上限外逐批推进）直到全部批/对单元结清且全局单元已派发。"""
    out = authority.start_review(lane_id)
    for _ in range(limit):
        if len(out["resumed_pass"]) >= unit_count and out["global_unit_state"] in ("spawned", "pass"):
            return out
        out = authority.start_review(lane_id)
    raise AssertionError("plan did not settle all units")


def test_scale51_units_across_ttl_and_restart(scale51_host):
    """51 单元 4 并发：跨 1h 与重启后早期 PASS 持久复用，只重派未完成单元。"""
    authority, runner, store, lane_id, repo, audit = scale51_host
    first = authority.start_review(lane_id)
    assert first["plan_units"] == 51
    assert first["concurrency_cap"] == _BATCH_MAX_CONCURRENCY == 4
    assert len(first["spawned"]) == 4
    assert first["global_unit_state"] == "blocked_by_incomplete_units"

    out = _drive_all_units(authority, lane_id, 50)
    assert len(out["resumed_pass"]) == 50
    # 全局整合单元是必需项：全部批/对结清后才派发。
    settled = authority.start_review(lane_id)
    assert settled["global_unit_state"] == "pass"
    before = runner.counter

    # 从同一次真正结清的 51 单元分叉。另用测试账本副本和独立 runner，
    # 在发起任何审批前模拟一项终态丢失，重派不能污染后续正常重启。
    snapshot = audit.parent / "missing-terminal" / "audit"
    shutil.copytree(audit, snapshot)
    _assert_restart_redispatches_only_unfinished_unit(
        repo, snapshot, copy.deepcopy(runner), lane_id, out
    )
    assert runner.counter == before

    # 跨 1h：把所有进程内记录回拨到执行窗口之外。已完成 PASS 证据不得因此重跑。
    for child, frozen in list(authority._reviews.items()):
        authority._reviews[child] = dataclasses.replace(frozen, created=frozen.created - 3601)
    aged = authority.start_review(lane_id)
    assert len(aged["resumed_pass"]) == 50
    assert aged["global_unit_state"] == "pass"
    assert aged["spawned"] == []
    assert runner.counter == before

    # 重启：新进程只凭持久账本 + runner 真实终态复用，不重跑任何已结清单元。
    fresh = _fresh_authority(repo, audit, runner)
    restarted = fresh.start_review(lane_id)
    assert restarted["plan_id"] == out["plan_id"]
    assert len(restarted["resumed_pass"]) == 50
    assert restarted["global_unit_state"] == "pass"
    assert restarted["spawned"] == []
    assert runner.counter == before

    # 覆盖完整性：批单元必须无重叠地覆盖全部路径。
    lane, changed, _diff = fresh._lane(lane_id, diff_limit=_BATCHED_FROZEN_DIFF_LIMIT)
    _pid, _mode, _ceil, units, _brief = _batch_plan(
        _diff, changed.splitlines(), _binding(lane),
    )
    assert review_coverage_complete(
        changed.splitlines(), [u.paths for u in units if u.kind == "batch"],
    )

    # 全局证据绑定 + 签发：整计划 PASS 后可申请并签发。
    rec = fresh.request(lane_id=lane_id, child_id=restarted["child_id"], scope="merge")
    approved, reason = human_decide(store, rec, fresh)
    assert reason == "" and approved["verify_receipt_id"]


def _assert_restart_redispatches_only_unfinished_unit(repo, audit, runner, lane_id, out):
    """重启后只有取不到真实终态的单元被重派；其余 49 个 PASS 单元原样复用。"""
    victim = out["resumed_pass"][0]["child_id"]
    before = runner.counter

    original = runner.review_terminal_current
    runner.review_terminal_current = lambda child, parent: (
        None if child == victim else original(child, parent)
    )
    fresh = _fresh_authority(repo, audit, runner)
    again = fresh.start_review(lane_id)
    assert len(again["resumed_pass"]) == 49
    redispatched = [
        u for u in again["spawned"]
        if (u["kind"], u["index"]) == (out["resumed_pass"][0]["kind"], out["resumed_pass"][0]["index"])
    ]
    assert len(redispatched) == 1
    assert redispatched[0]["child_id"] != victim
    assert again["global_unit_state"] == "blocked_by_incomplete_units"
    assert runner.counter == before + 1


# ---------------------------------------------------------------------------
# B35：结构化执行失败 ≠ Reviewer 结论。真实 failed/no-verdict 必须 UNAVAILABLE
# （可按代数重派），真实 REVISE / 身份矛盾 / 未知事实仍然 fail-closed。
# ---------------------------------------------------------------------------


class _FailedChildResult:
    """runner 结构化终态：执行失败且带失败串（batch1 的真实形态）。"""

    outcome = "failed"
    final_answer = (
        "[状态: failure] 子代理上下文预检: 模型输入接近实际窗口，但当前子代理没有"
        "可调用的 search_archive 或持久 ArchiveStore；已保留完整会话，拒绝静默截断"
    )


def _structured_state(child, *, outcome="failed", result=None, local_active=False):
    return (
        True, "ok",
        {
            "child_id": child, "parent_id": "owner-session", "state": outcome,
            "local_active": local_active, "result": result,
        },
    )


def _identity_of(authority, lane_id):
    lane = LaneStore(authority.audit_dir).get(lane_id)
    return (lane_id, str(lane["base_main_sha"]), str(lane["head_sha"]))


def test_structured_execution_failure_is_unavailable_not_revise_or_fail(
    batched_host, monkeypatch,
):
    from llm_loop.introspection.host_verify_issuer import _OBLIGATION_UNAVAILABLE

    authority, runner, _store, lane_id, *_ = batched_host
    monkeypatch.setattr(
        runner, "result_current",
        lambda child, wait_seconds=0: _structured_state(
            child, outcome="failed", result=_FailedChildResult(),
        ),
        raising=False,
    )
    monkeypatch.setattr(runner, "review_terminal_current", lambda *_a: None)
    state = authority._probe_obligation(
        "subagent-failed-unit", _identity_of(authority, lane_id), "owner-session", None,
    )
    assert state == _OBLIGATION_UNAVAILABLE


def test_completed_child_with_unparsable_answer_still_blocks(batched_host, monkeypatch):
    from llm_loop.introspection.host_verify_issuer import _OBLIGATION_REVISE_OR_FAIL

    authority, runner, _store, lane_id, *_ = batched_host
    monkeypatch.setattr(
        runner, "result_current",
        lambda child, wait_seconds=0: _structured_state(child, outcome="completed"),
        raising=False,
    )
    monkeypatch.setattr(
        runner, "review_terminal_current",
        lambda *_a: {"review_isolated": True, "final_answer": "I refuse to answer."},
    )
    state = authority._probe_obligation(
        "subagent-prose-unit", _identity_of(authority, lane_id), "owner-session", None,
    )
    assert state == _OBLIGATION_REVISE_OR_FAIL


def test_real_revise_verdict_still_blocks(batched_host, monkeypatch):
    from llm_loop.introspection.host_verify_issuer import _OBLIGATION_REVISE_OR_FAIL

    authority, runner, _store, lane_id, *_ = batched_host
    lane_id_, base, head = _identity_of(authority, lane_id)
    payload = {
        "gate": "merge", "verdict": "REVISE", "p0": 1, "p1": 0,
        "lane_id": lane_id_, "base_sha": base, "head_sha": head,
        "findings": [_finding("P0")],
    }
    monkeypatch.setattr(
        runner, "review_terminal_current",
        lambda *_a: {"review_isolated": True, "final_answer": json.dumps(payload)},
    )
    state = authority._probe_obligation(
        "subagent-revise-unit", (lane_id_, base, head), "owner-session", None,
    )
    assert state == _OBLIGATION_REVISE_OR_FAIL


def test_identity_contradiction_still_blocks(batched_host, monkeypatch):
    from llm_loop.introspection.host_verify_issuer import _OBLIGATION_REVISE_OR_FAIL

    authority, runner, _store, lane_id, *_ = batched_host
    lane_id_, base, head = _identity_of(authority, lane_id)
    payload = {
        "gate": "merge", "verdict": "PASS", "p0": 0, "p1": 0,
        "lane_id": lane_id_, "base_sha": base, "head_sha": "c" * 40,
    }
    monkeypatch.setattr(
        runner, "review_terminal_current",
        lambda *_a: {"review_isolated": True, "final_answer": json.dumps(payload)},
    )
    state = authority._probe_obligation(
        "subagent-contradiction-unit", (lane_id_, base, head), "owner-session", None,
    )
    assert state == _OBLIGATION_REVISE_OR_FAIL


def _seed_wrong_revise_row(authority, lane_id, child="subagent-wrong-unit"):
    """落一条「把结构化执行失败错记成 revise_or_fail」的既有账本行。"""
    from llm_loop.introspection.host_verify_issuer import _OBLIGATION_REVISE_OR_FAIL

    lane_id_, base, head = _identity_of(authority, lane_id)
    row = {
        "child_id": child, "lane_id": lane_id_, "base": base, "head": head,
        "branch": "fix/host-verify-batched", "worktree": str(lane_id),
        "parent": "owner-session", "model": "glm/glm-5.3-flash",
        "diff_sha256": "0" * 64, "expires_at": "2026-12-06T00:00:00",
        "reused_from": "", "state": _OBLIGATION_REVISE_OR_FAIL,
        "receipt_ref": "", "detail": "",
        "recorded_at": "2026-12-06T00:00:00",
        "plan_id": "p" * 64, "plan_mode": "batched", "batch_kind": "batch",
        "batch_index": 1, "batch_paths_sha256": "1" * 64,
        "batch_diff_sha256": "2" * 64, "full_diff_sha256": "3" * 64,
        "generation": 0,
    }
    assert authority._append_obligation(row) is True
    return row


def test_wrong_revise_row_is_reclassified_append_only_and_unblocks_plan(
    batched_host, monkeypatch,
):
    from llm_loop.introspection.host_verify_issuer import (
        _OBLIGATION_REVISE_OR_FAIL,
        _OBLIGATION_UNAVAILABLE,
    )

    authority, runner, _store, lane_id, _repo, audit = batched_host
    _seed_wrong_revise_row(authority, lane_id)
    ledger = audit / "review_obligations.jsonl"
    before_lines = ledger.read_text(encoding="utf-8").splitlines()
    monkeypatch.setattr(
        runner, "result_current",
        lambda child, wait_seconds=0: _structured_state(
            child, outcome="failed", result=_FailedChildResult(),
        ),
        raising=False,
    )
    blocked = authority._plan_blocked_by_verdict("p" * 64, "owner-session")
    assert blocked is False
    after_lines = ledger.read_text(encoding="utf-8").splitlines()
    # append-only：旧错分行逐字保留，只追加一条新行。
    assert after_lines[: len(before_lines)] == before_lines
    assert len(after_lines) == len(before_lines) + 1
    newest = json.loads(after_lines[-1])
    assert newest["state"] == _OBLIGATION_UNAVAILABLE
    assert newest["reclassified_from"] == _OBLIGATION_REVISE_OR_FAIL
    assert newest["structured_outcome"] == "failed"
    assert newest["child_id"] == "subagent-wrong-unit"


def test_unknown_facts_never_downgrade_a_recorded_verdict(batched_host, monkeypatch):
    authority, runner, _store, lane_id, _repo, audit = batched_host
    _seed_wrong_revise_row(authority, lane_id)
    ledger = audit / "review_obligations.jsonl"
    before = ledger.read_text(encoding="utf-8").splitlines()
    monkeypatch.setattr(
        runner, "result_current",
        lambda *_a, **_k: (False, "child handle 不存在", {}), raising=False,
    )
    assert authority._plan_blocked_by_verdict("p" * 64, "owner-session") is True
    assert ledger.read_text(encoding="utf-8").splitlines() == before


def test_reclassification_is_idempotent_and_never_spawns_a_reviewer(
    batched_host, monkeypatch,
):
    authority, runner, _store, lane_id, _repo, audit = batched_host
    _seed_wrong_revise_row(authority, lane_id)
    ledger = audit / "review_obligations.jsonl"
    monkeypatch.setattr(
        runner, "result_current",
        lambda child, wait_seconds=0: _structured_state(
            child, outcome="failed", result=_FailedChildResult(),
        ),
        raising=False,
    )
    for _ in range(4):
        assert authority._plan_blocked_by_verdict("p" * 64, "owner-session") is False
    lines = ledger.read_text(encoding="utf-8").splitlines()
    reclassified = [json.loads(x) for x in lines if "reclassified_from" in x]
    assert len(reclassified) == 1
    assert runner.counter == 0 and runner.tasks == {}


def test_recovery_survives_restart_from_durable_ledger(batched_host, monkeypatch):
    from llm_loop.introspection.host_verify_issuer import _OBLIGATION_UNAVAILABLE

    authority, runner, escalation, lane_id, repo, audit = batched_host
    _seed_wrong_revise_row(authority, lane_id)
    monkeypatch.setattr(
        runner, "result_current",
        lambda child, wait_seconds=0: _structured_state(
            child, outcome="failed", result=_FailedChildResult(),
        ),
        raising=False,
    )
    # 重启后的新 Host：进程内 _reviews 为空，只能凭持久账本 + runner 真实终态对账。
    restarted = HostVerifyAuthority(
        audit_dir=audit, repo_root=repo, runner=runner, escalation_store=escalation,
        reviewer_models_raw="glm/glm-5.3-flash",
    )
    assert restarted._reviews == {}
    state, _detail = restarted._independent_review_obligation(
        _identity_of(authority, lane_id), "owner-session",
    )
    assert state == _OBLIGATION_UNAVAILABLE


def test_recovered_unit_respawns_without_touching_sibling_pass_units(
    batched_host, monkeypatch,
):
    """同 plan 已结清兄弟单元的 PASS 持久复用：只重派被复核恢复的那一个单元。"""
    from llm_loop.introspection.host_verify_issuer import _OBLIGATION_REVISE_OR_FAIL

    authority, runner, _store, lane_id, *_ = batched_host
    out = _drive(authority, lane_id)
    passed = {unit["child_id"] for unit in out["resumed_pass"]}
    assert len(passed) >= 2
    victim = sorted(passed)[0]
    frozen = authority._reviews[victim]
    # 模拟旧缺陷：把一个「结构化执行失败」的单元错记成 revise_or_fail。
    authority._record_obligation(victim, frozen, state=_OBLIGATION_REVISE_OR_FAIL)
    with authority._lock:
        authority._obligation_states[victim] = _OBLIGATION_REVISE_OR_FAIL
    original_terminal = runner.review_terminal_current
    monkeypatch.setattr(
        runner, "review_terminal_current",
        lambda child, parent: None if child == victim else original_terminal(child, parent),
    )
    monkeypatch.setattr(
        runner, "result_current",
        lambda child, wait_seconds=0: (
            _structured_state(child, outcome="failed", result=_FailedChildResult())
            if child == victim else (False, "child handle 不存在", {})
        ),
        raising=False,
    )
    recovered = authority.start_review(lane_id)
    assert {unit["child_id"] for unit in recovered["resumed_pass"]} == passed - {victim}
    assert len(recovered["spawned"]) == 1
    assert recovered["spawned"][0]["child_id"] not in passed
    assert recovered["global_unit_state"] == "blocked_by_incomplete_units"


def test_real_revise_is_never_downgraded_by_structured_failure(batched_host, monkeypatch):
    """B37 RED→GREEN：结构化失败（truncated）不得把已存在的真实 REVISE 降级为可重派。"""
    from llm_loop.introspection.host_verify_issuer import (
        _OBLIGATION_REVISE_OR_FAIL,
        _OBLIGATION_UNAVAILABLE,
    )

    authority, runner, _store, lane_id, *_ = batched_host
    lane_id_, base, head = _identity_of(authority, lane_id)
    payload = {
        "gate": "merge", "verdict": "REVISE", "p0": 1, "p1": 0,
        "lane_id": lane_id_, "base_sha": base, "head_sha": head,
        "findings": [_finding("P0")],
    }
    monkeypatch.setattr(
        runner, "result_current",
        lambda child, wait_seconds=0: _structured_state(child, outcome="truncated"),
        raising=False,
    )
    monkeypatch.setattr(
        runner, "review_terminal_current",
        lambda *_a: {"review_isolated": True, "final_answer": json.dumps(payload)},
    )
    state = authority._probe_obligation(
        "subagent-revise-truncated", (lane_id_, base, head), "owner-session", None,
    )
    assert state != _OBLIGATION_UNAVAILABLE
    assert state == _OBLIGATION_REVISE_OR_FAIL


def test_identity_contradiction_is_never_downgraded_by_structured_failure(
    batched_host, monkeypatch,
):
    """B37：身份矛盾（head 不符）在结构化失败下仍永久阻断，不得降级。"""
    from llm_loop.introspection.host_verify_issuer import (
        _OBLIGATION_REVISE_OR_FAIL,
        _OBLIGATION_UNAVAILABLE,
    )

    authority, runner, _store, lane_id, *_ = batched_host
    lane_id_, base, head = _identity_of(authority, lane_id)
    payload = {
        "gate": "merge", "verdict": "PASS", "p0": 0, "p1": 0,
        "lane_id": lane_id_, "base_sha": base, "head_sha": "c" * 40,
    }
    monkeypatch.setattr(
        runner, "result_current",
        lambda child, wait_seconds=0: _structured_state(child, outcome="failed"),
        raising=False,
    )
    monkeypatch.setattr(
        runner, "review_terminal_current",
        lambda *_a: {"review_isolated": True, "final_answer": json.dumps(payload)},
    )
    state = authority._probe_obligation(
        "subagent-contradiction-failed", (lane_id_, base, head), "owner-session", None,
    )
    assert state != _OBLIGATION_UNAVAILABLE
    assert state == _OBLIGATION_REVISE_OR_FAIL


def test_untrusted_terminal_does_not_unlock_recovery(batched_host, monkeypatch):
    """B37：终态记录非 review_isolated（不可信）时不得据此恢复，按未知 fail-closed。"""
    from llm_loop.introspection.host_verify_issuer import (
        _OBLIGATION_UNAVAILABLE,
        _OBLIGATION_UNKNOWN,
    )

    authority, runner, _store, lane_id, *_ = batched_host
    monkeypatch.setattr(
        runner, "result_current",
        lambda child, wait_seconds=0: _structured_state(child, outcome="failed"),
        raising=False,
    )
    monkeypatch.setattr(
        runner, "review_terminal_current",
        lambda *_a: {"review_isolated": False, "final_answer": "{}"},
    )
    state = authority._probe_obligation(
        "subagent-untrusted-terminal", _identity_of(authority, lane_id),
        "owner-session", None,
    )
    assert state != _OBLIGATION_UNAVAILABLE
    assert state == _OBLIGATION_UNKNOWN


def test_wrong_revise_row_with_real_verdict_is_not_reclassified(batched_host, monkeypatch):
    """B37：既有 revise_or_fail 行若已有真实结论，append-only 复核不得改写、不得解锁计划。"""
    authority, runner, _store, lane_id, _repo, audit = batched_host
    row = _seed_wrong_revise_row(authority, lane_id)
    ledger = audit / "review_obligations.jsonl"
    before_lines = ledger.read_text(encoding="utf-8").splitlines()
    payload = {
        "gate": "merge", "verdict": "REVISE", "p0": 1, "p1": 0,
        "lane_id": row["lane_id"], "base_sha": row["base"], "head_sha": row["head"],
        "findings": [_finding("P0")],
    }
    monkeypatch.setattr(
        runner, "result_current",
        lambda child, wait_seconds=0: _structured_state(child, outcome="failed"),
        raising=False,
    )
    monkeypatch.setattr(
        runner, "review_terminal_current",
        lambda *_a: {"review_isolated": True, "final_answer": json.dumps(payload)},
    )
    assert authority._plan_blocked_by_verdict("p" * 64, "owner-session") is True
    after_lines = ledger.read_text(encoding="utf-8").splitlines()
    assert after_lines == before_lines


# ---------------------------------------------------------------------------
# B39：Host 门禁容量修复——Reviewer 实测 wire 预算派生 ceiling/轮次 + 全局契约分片。
# 硬不变量：不截断任何材料或契约；静态上界（3600s × 100 chars/s）与 8 轮上界不放宽；
# wire 事实测不到只退回静态上界 + 最保守轮次；新拒绝路径全部 fail-closed 且带精确
# reason_code；全局每片都是必需单元（缺任一片即拒绝签发）。
# ---------------------------------------------------------------------------


class _ReadOnlyRegistry:
    """只读工具面替身：schemas(lazy=True) 返回 runner 子代理同形的工具 schema。"""

    def __init__(self, *, names=("read_file", "search_files"), result=None, raises=False):
        self._names = tuple(names)
        self._result = result
        self._raises = raises
        self.calls = 0

    def schemas(self, lazy=False):
        self.calls += 1
        if lazy is not True:
            raise AssertionError("wire probe must read the lazy tool surface")
        if self._raises:
            raise RuntimeError("tool surface unavailable")
        if self._result is not None:
            return self._result
        return [
            {"name": name, "description": "read-only tool",
             "parameters": {"type": "object", "properties": {}}}
            for name in self._names
        ]


class WireBatchedReviewRunner(BatchedReviewRunner):
    """可测 wire 事实的 Reviewer 替身：live 输入预算 + 只读工具面。"""

    def __init__(self, *, live_budget_chars=540_000, registry=None):
        super().__init__()
        self.live_budget_chars = live_budget_chars
        self.registry = _ReadOnlyRegistry() if registry is None else registry

    def child_input_budget_chars(self, model):
        if self.live_budget_chars is None:
            raise RuntimeError("live input budget unavailable")
        return self.live_budget_chars


def _wire_runner_for(shape):
    """按 shape 构造「wire 事实不可测」的 runner；每一种都必须退回静态上界。"""
    if shape == "no_getter":
        return BatchedReviewRunner()
    runner = WireBatchedReviewRunner(live_budget_chars=540_000)
    if shape == "getter_raises":
        runner.live_budget_chars = None
    elif shape == "live_not_int":
        runner.live_budget_chars = "540000"
    elif shape == "live_bool":
        runner.live_budget_chars = True
    elif shape == "live_non_positive":
        runner.live_budget_chars = 0
    elif shape == "no_registry":
        runner.registry = None
    elif shape == "schemas_raises":
        runner.registry = _ReadOnlyRegistry(raises=True)
    elif shape == "schemas_not_list":
        runner.registry = _ReadOnlyRegistry(result={"read_file": {}})
    elif shape == "no_read_only_tools":
        runner.registry = _ReadOnlyRegistry(names=("write_file", "shell"))
    else:  # 参数表与实现必须一致
        raise AssertionError(shape)
    return runner


@pytest.fixture
def dense_shard_host(tmp_path, monkeypatch):
    """12 路径 × 1800 行（每行都是变更声明）：契约密度高 → 全局整合必须分片（>1 片）。

    与 batched_host 同理：阈值钉回 400K 保持分批路径可达（真实新边界另有覆盖）。
    """
    import llm_loop.introspection.host_verify_issuer as hvi

    monkeypatch.setattr(hvi, "_FROZEN_DIFF_LIMIT", 400_000)
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    git(repo, "config", "user.email", "test@example.org")
    git(repo, "config", "user.name", "Test")
    (repo / "seed.txt").write_text("seed\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "base")
    base = git(repo, "rev-parse", "HEAD")
    git(repo, "update-ref", "refs/remotes/origin/main", base)
    worktree = tmp_path / "lane"
    git(repo, "worktree", "add", "-b", "fix/host-verify-dense", str(worktree))
    names = [f"src/pkg/mod_{i:03d}.py" for i in range(12)]
    for name in names:
        path = worktree / name
        path.parent.mkdir(parents=True, exist_ok=True)
        rows = []
        for i in range(1800):
            if i % 2 == 0:
                rows.append(f"def handler_{i}(arg):\n")
            else:
                rows.append(f"CONST_{i} = {i}\n")
        path.write_text("".join(rows), encoding="utf-8")
    git(worktree, "add", ".")
    git(worktree, "commit", "-m", "dense")
    head = git(worktree, "rev-parse", "HEAD")
    audit = tmp_path / "data" / "audit"
    lane_store = LaneStore(audit)
    lane = lane_store.create(
        branch="fix/host-verify-dense", worktree=str(worktree),
        base_main_sha=base, goal_id="goal-test", paths=names,
    )
    lane_store.update(lane.lane_id, expected_version=1, status="verifying", head_sha=head)
    escalation = EscalationStore(audit / "escalation_requests.json")
    runner = BatchedReviewRunner()
    authority = HostVerifyAuthority(
        audit_dir=audit, repo_root=repo, runner=runner, escalation_store=escalation,
        reviewer_models_raw="glm/glm-5.3-flash",
    )
    tok = current_session_id.set("owner-session")
    try:
        yield authority, runner, escalation, lane.lane_id, repo, audit
    finally:
        current_session_id.reset(tok)


def _drive_to_global_pass(authority, lane_id, limit=24):
    """逐轮 start 直到全部全局分片都已核验 PASS。"""
    out = authority.start_review(lane_id)
    for _ in range(limit):
        if out["global_unit_state"] == "pass":
            return out
        out = authority.start_review(lane_id)
    raise AssertionError("plan did not settle every global shard")


def _task_kind(task):
    """任务文本里的 batch_kind 行（逐行解析，避免命中提示词里的 batch_kind='global'）。"""
    for line in str(task).splitlines():
        if line.startswith("batch_kind="):
            return line.split("=", 1)[1]
    raise AssertionError("task carries no batch_kind line")


def _global_tasks(runner):
    return [
        started["task"] for started in runner.tasks.values()
        if _task_kind(started["task"]) == "global"
    ]


def test_b39_wire_budget_derives_ceiling_rounds_and_plan_identity(batched_host):
    """(a) 正例：实测 wire 预算派生 ceiling/轮次；静态上界与 8 轮上界都不放宽。"""
    authority, _runner, _, lane_id, *_ = batched_host
    lane, names, diff, (static_id, _mode, static_ceiling, _units, _brief) = _plan_of(
        authority, lane_id,
    )
    binding = _binding(lane)
    runner = WireBatchedReviewRunner(live_budget_chars=540_000)
    wb = _reviewer_wire_budget(runner, "glm/glm-5.3-flash")
    assert wb is not None
    assert (wb.live_budget_chars, wb.tool_count) == (540_000, 2)
    assert wb.tool_schema_chars > 0 and wb.receipt_cap_chars > 0
    assert wb.per_round_reserve == wb.tool_count * wb.receipt_cap_chars
    plan_id, mode, ceiling, units, brief = _batch_plan(diff, names, binding, wire_budget=wb)
    assert mode == "batch_pair_global"
    assert 0 < ceiling <= static_ceiling <= _GLOBAL_STREAM_CHARS
    assert 1 <= brief.unit_rounds <= _REVIEW_UNIT_ROUNDS_MAX
    assert {u.kind for u in units} == {"batch", "pair"} and len(brief.shards) >= 1
    assert all(len(u.material) <= ceiling for u in units)
    assert review_coverage_complete(names, [u.paths for u in units if u.kind == "batch"])
    # wire 事实进入计划身份：测不到与测得到、live 预算不同，都是不同计划。
    assert plan_id != static_id
    smaller = _reviewer_wire_budget(
        WireBatchedReviewRunner(live_budget_chars=400_000), "glm/glm-5.3-flash",
    )
    other_id, _m, other_ceiling, _u, other_brief = _batch_plan(
        diff, names, binding, wire_budget=smaller,
    )
    assert other_id != plan_id and 0 < other_ceiling <= ceiling
    assert 1 <= other_brief.unit_rounds <= brief.unit_rounds


def test_b39_wire_rounds_reach_every_spawned_unit(batched_host):
    """(a) 派发接线：批/对单元用计划轮次，全局分片用整段文本可用的轮次。"""
    authority, _runner, _, lane_id, *_ = batched_host
    runner = WireBatchedReviewRunner(live_budget_chars=540_000)
    authority.runner = runner
    lane, names, diff, *_ = _plan_of(authority, lane_id)
    wb = _reviewer_wire_budget(runner, "glm/glm-5.3-flash")
    _pid, _mode, _ceiling, units, brief = _batch_plan(
        diff, names, _binding(lane), wire_budget=wb,
    )
    out = _drive(authority, lane_id)
    assert out["plan_units"] == len(units) + len(brief.shards)
    assert out["global_unit_state"] == "spawned"
    kinds = set()
    for child, started in runner.tasks.items():
        kind = _task_kind(started["task"])
        kinds.add(kind)
        rounds = started["max_rounds"]
        assert 1 <= rounds <= _REVIEW_UNIT_ROUNDS_MAX
        if kind == "global":
            assert rounds == wb.rounds_for_text(text_chars=len(started["task"]))
        else:
            assert rounds == brief.unit_rounds
        assert authority._reviews[child].plan_units == out["plan_units"]
    assert kinds == {"batch", "pair", "global"}


@pytest.mark.parametrize(("live", "reason"), [
    (10_000, "review_batch_capacity_unsatisfiable"),
    (200_000, "review_batch_path_oversized:src/a.py"),
])
def test_b39_too_small_live_budget_fails_closed_before_any_spawn(batched_host, live, reason):
    """(b) 反例：live 预算过小 → 精确 reason_code，且绝不静默截断后派发任何单元。"""
    authority, _runner, _, lane_id, *_ = batched_host
    runner = WireBatchedReviewRunner(live_budget_chars=live)
    authority.runner = runner
    with pytest.raises(HostVerifyError) as exc:
        authority.start_review(lane_id)
    assert str(exc.value) == reason
    assert runner.counter == 0 and runner.tasks == {}
    assert not any(row.plan_id for row in authority._reviews.values())


@pytest.mark.parametrize("shape", [
    "no_getter", "getter_raises", "live_not_int", "live_bool", "live_non_positive",
    "no_registry", "schemas_raises", "schemas_not_list", "no_read_only_tools",
])
def test_b39_unmeasurable_wire_falls_back_to_static_ceiling_and_min_rounds(batched_host, shape):
    """(c) 反例：wire 事实测不到 → 静态 ceiling + 最保守轮次（绝不放宽）。"""
    authority, _runner, _, lane_id, *_ = batched_host
    lane, names, diff, (static_id, _mode, static_ceiling, _units, _brief) = _plan_of(
        authority, lane_id,
    )
    runner = _wire_runner_for(shape)
    wb = _reviewer_wire_budget(runner, "glm/glm-5.3-flash")
    assert wb is None
    plan_id, _mode, ceiling, units, brief = _batch_plan(
        diff, names, _binding(lane), wire_budget=wb,
    )
    assert plan_id == static_id and ceiling == static_ceiling <= _GLOBAL_STREAM_CHARS
    assert brief.unit_rounds == _REVIEW_UNIT_ROUNDS_FALLBACK == 1
    assert review_coverage_complete(names, [u.paths for u in units if u.kind == "batch"])


def test_b39_unmeasurable_runner_spawns_units_with_fallback_rounds(batched_host):
    """(c) 派发接线：测不到 wire 事实时每个单元（含全局分片）都只用最保守轮次。"""
    authority, runner, _, lane_id, *_ = batched_host
    out = _drive(authority, lane_id)
    assert out["global_unit_state"] == "spawned"
    assert {started["max_rounds"] for started in runner.tasks.values()} == {
        _REVIEW_UNIT_ROUNDS_FALLBACK,
    }


def test_b39_dense_contracts_split_into_exact_global_shards(dense_shard_host):
    """(d) 正例：契约密度高 → 多分片；拼接逐字等于全量契约、路径无重叠全覆盖、每片 ≤ 流式上界。"""
    authority, _runner, _, lane_id, *_ = dense_shard_host
    lane, names, diff, (plan_id, _mode, ceiling, units, brief) = _plan_of(authority, lane_id)
    assert len(brief.shards) > 1
    assert "\n".join(brief.shard_contracts) == brief.contracts
    assert [path for shard in brief.shards for path in shard] == names
    assert review_coverage_complete(names, list(brief.shards))
    assert len(brief.shard_contracts_sha256) == len(brief.shards)
    evidence = [
        {"kind": u.kind, "index": u.index, "child_id": f"c{i}",
         "paths_sha256": u.paths_sha256, "material_sha256": u.material_sha256,
         "answer_sha256": "0" * 64}
        for i, u in enumerate(units)
    ]
    for index, shard_paths in enumerate(brief.shards):
        contracts = brief.shard_contracts[index]
        contracts_sha = brief.shard_contracts_sha256[index]
        paths_sha = hashlib.sha256(
            json.dumps(list(shard_paths), ensure_ascii=False).encode()
        ).hexdigest()
        payload = _global_payload(
            paths_sha256=brief.paths_sha256, contracts_sha256=contracts_sha,
            contracts_chars=len(contracts), evidence=evidence,
            full_diff_sha256="a" * 64, shard_paths_sha256=paths_sha, shard_index=index,
        )
        text = _global_brief_text(
            lane_id=str(lane["lane_id"]), base=str(lane["base_main_sha"]),
            head=str(lane["head_sha"]), worktree="/", plan_id=plan_id, owner="",
            models=("glm/glm-5.3-flash",), paths=brief.paths,
            paths_sha256=brief.paths_sha256, contracts=contracts,
            contracts_sha256=contracts_sha, evidence=evidence,
            full_diff_sha256="a" * 64,
            payload_sha256=hashlib.sha256(payload.encode()).hexdigest(),
            total_units=len(units) + len(brief.shards),
            shard_paths_sha256=paths_sha, shard_index=index,
        )
        assert len(text) <= _GLOBAL_STREAM_CHARS
        assert f"batch_index={index}" in text
        assert f"global_shard_paths_sha256={paths_sha}" in text
    out = authority.start_review(lane_id)
    assert out["plan_units"] == len(units) + len(brief.shards)
    assert out["ceiling_chars"] == ceiling
    assert out["global_unit_state"] == "blocked_by_incomplete_units"


def test_b39_every_global_shard_is_dispatched_and_required_for_issuance(dense_shard_host):
    """(d) 端到端：每片都独立派发且契约逐字不截断；全片 PASS 后才可签发整计划凭证。"""
    authority, runner, store, lane_id, *_ = dense_shard_host
    _lane, _names, _diff, (_pid, _mode, _ceiling, _units, brief) = _plan_of(
        authority, lane_id,
    )
    out = _drive_to_global_pass(authority, lane_id)
    children = out["global_unit_children"]
    assert len(children) == len(brief.shards) > 1
    assert out["global_unit_child_id"] == children[0]
    assert len(set(children)) == len(children)
    dispatched = {}
    for child in children:
        task = str(runner.tasks[child]["task"])
        index = int(task.split("batch_index=", 1)[1].split("\n", 1)[0])
        body = task.split("<interface_contracts>\n", 1)[1]
        contracts = body[: body.rindex("\n</interface_contracts>")]
        assert contracts == brief.shard_contracts[index]
        assert len(task) <= _GLOBAL_STREAM_CHARS
        dispatched[index] = child
    assert sorted(dispatched) == list(range(len(brief.shards)))
    rec = authority.request(lane_id=lane_id, child_id=out["child_id"], scope="merge")
    approved, reason = human_decide(store, rec, authority)
    assert reason == "" and approved["verify_receipt_id"]


def test_b39_missing_one_global_shard_blocks_issuance(dense_shard_host):
    """(d) 反例：缺任一全局分片 → review_global_unit_missing（每片都是必需单元）。"""
    authority, _runner, _, lane_id, *_ = dense_shard_host
    out = _drive_to_global_pass(authority, lane_id)
    victim = out["global_unit_children"][-1]
    del authority._reviews[victim]
    authority._obligation_rows.pop(victim, None)
    with pytest.raises(HostVerifyError, match="review_global_unit_missing"):
        authority.request(lane_id=lane_id, child_id=out["child_id"], scope="merge")


def test_b39_tampered_global_shard_binding_blocks_issuance(dense_shard_host):
    """(d) 反例：任一分片绑定被改 → review_global_material_changed。"""
    authority, _runner, _, lane_id, *_ = dense_shard_host
    out = _drive_to_global_pass(authority, lane_id)
    victim = out["global_unit_children"][1]
    frozen = authority._reviews[victim]
    authority._reviews[victim] = dataclasses.replace(frozen, batch_diff_sha256="0" * 64)
    with pytest.raises(HostVerifyError, match="review_global_material_changed"):
        authority.request(lane_id=lane_id, child_id=out["child_id"], scope="merge")


def test_b39_single_path_contracts_over_budget_is_fail_closed(batched_host):
    """(e) 反例：单路径契约超分片预算 → 精确拒绝，绝不截断契约。"""
    authority, _, _, lane_id, *_ = batched_host
    lane, *_ = _plan_of(authority, lane_id)
    name = "src/pkg/mod_000.py"
    body = "".join("+@\n" for _ in range(20_000))
    diff = (
        f"diff --git a/{name} b/{name}\n--- a/{name}\n+++ b/{name}\n"
        f"@@ -0,0 +1,20000 @@\n{body}"
    )
    with pytest.raises(HostVerifyError) as exc:
        _batch_plan(diff, [name], _binding(lane))
    assert str(exc.value) == "review_global_contract_path_oversized"


@pytest.mark.parametrize("loss", ["drop_contract_bytes", "drop_shard_path"])
def test_b39_global_contracts_must_rejoin_exactly(dense_shard_host, monkeypatch, loss):
    """(e) 反例：分片契约拼接不精确 / 分片路径覆盖不全 → review_global_contracts_not_exact。"""
    import llm_loop.introspection.host_verify_issuer as hvi

    authority, _runner, _, lane_id, *_ = dense_shard_host
    lane, names, diff, *_ = _plan_of(authority, lane_id)
    real = hvi._shard_global_contracts

    def lossy(by_path, all_names, binding, unit_count):
        shards, contracts = real(by_path, all_names, binding, unit_count)
        if loss == "drop_contract_bytes":
            return shards, tuple(text[:-1] for text in contracts)
        return shards[:-1] + (shards[-1][:-1],), contracts[:-1] + (contracts[-1],)

    monkeypatch.setattr(hvi, "_shard_global_contracts", lossy)
    with pytest.raises(HostVerifyError) as exc:
        _batch_plan(diff, names, _binding(lane))
    assert str(exc.value) == "review_global_contracts_not_exact"


def test_b39_global_shard_text_over_stream_bound_is_fail_closed(dense_shard_host, monkeypatch):
    """(f) 反例：派发前整段全局文本超静态流式上界 → 精确拒绝，绝不截断后派发。"""
    import llm_loop.introspection.host_verify_issuer as hvi

    authority, runner, _, lane_id, *_ = dense_shard_host
    real = hvi._global_brief_text

    def padded(**kwargs):
        text = real(**kwargs)
        if kwargs.get("contracts"):
            return text + "x" * (_GLOBAL_STREAM_CHARS - len(text) + 1)
        return text

    monkeypatch.setattr(hvi, "_global_brief_text", padded)
    codes = []
    for _ in range(24):
        try:
            authority.start_review(lane_id)
        except HostVerifyError as exc:
            codes.append(str(exc))
            break
    assert codes == ["review_global_brief_over_budget"]
    assert _global_tasks(runner) == []


def test_b39_global_shard_text_without_one_wire_round_is_fail_closed(dense_shard_host):
    """(f) 反例：live 预算下整段全局文本连 1 轮都放不下 → 同一 reason_code，绝不派发。"""
    authority, _runner, _, lane_id, *_ = dense_shard_host
    runner = WireBatchedReviewRunner(live_budget_chars=200_000)
    authority.runner = runner
    codes = []
    for _ in range(24):
        try:
            authority.start_review(lane_id)
        except HostVerifyError as exc:
            codes.append(str(exc))
            break
    assert codes == ["review_global_brief_over_budget"]
    assert _global_tasks(runner) == []
    assert runner.tasks  # 批/对单元照常推进：拒绝只发生在放不下的全局分片上


def test_b39_wire_facts_change_between_start_and_issue_is_fail_closed(batched_host):
    """签发前同式重算：wire 事实（live 预算）变化 → 计划身份变化 → review_plan_changed。"""
    authority, _runner, _, lane_id, *_ = batched_host
    runner = WireBatchedReviewRunner(live_budget_chars=540_000)
    authority.runner = runner
    out = _drive(authority, lane_id)
    assert out["global_unit_state"] == "spawned"
    runner.live_budget_chars = 400_000
    with pytest.raises(HostVerifyError, match="review_plan_changed"):
        authority.request(lane_id=lane_id, child_id=out["child_id"], scope="merge")


# ---------------------------------------------------------------------------
# B40：可证明格式错误 ≠ 真实 REVISE。
# 真实 batch1 终态（63 字符 full_diff_sha256，漏一个 c）绑定权威账本身份做
# RED→GREEN；真实 REVISE / 合法但不同的身份 / 跨单元跨计划冒充 / 不可信或缺失终态 /
# 伪造账本身份一律不降级；重派有界；已结清兄弟单元与旧记录不受影响。
# ---------------------------------------------------------------------------

_B40_LANE = "lane-62511115"
_B40_BASE = "4ad52c92563da4e73c81bf75916bf26847f8d110"
_B40_HEAD = "3d912dc47f42d690fc83d17edff51331d018ca15"
_B40_PLAN = "9c53018c05db0f49b126021c793c549b71c8948a01b78c41983ee0574f0696a6"
_B40_PATHS_SHA = "0f12f0de76220ad6fe0370b82bd76d071ce7cbafdba842f60ae8b61267e55e4c"
_B40_DIFF_SHA = "611dc21ba4719eb65b242a9ca86fdb96854d107c26d2bfd4dd768a48961eac5b"
_B40_FULL_SHA = "96bd53cf76654372f3ca3fa0bc1cc1e93edea376e3000a61e38d26c99a8eec91"
# 真实 child subagent_8d1c942ec0af 的终态原文：full_diff_sha256 只有 63 个字符。
_B40_REAL_ANSWER = (
    '{"gate":"merge","verdict":"PASS","p0":0,"p1":0,"lane_id":"lane-62511115",'
    '"base_sha":"4ad52c92563da4e73c81bf75916bf26847f8d110",'
    '"head_sha":"3d912dc47f42d690fc83d17edff51331d018ca15",'
    '"plan_id":"9c53018c05db0f49b126021c793c549b71c8948a01b78c41983ee0574f0696a6",'
    '"batch_kind":"batch","batch_index":1,'
    '"batch_paths_sha256":"0f12f0de76220ad6fe0370b82bd76d071ce7cbafdba842f60ae8b61267e55e4c",'
    '"batch_diff_sha256":"611dc21ba4719eb65b242a9ca86fdb96854d107c26d2bfd4dd768a48961eac5b",'
    '"full_diff_sha256":"96bd53cf76654372f3ca3fa0bc1c1e93edea376e3000a61e38d26c99a8eec91"}'
)


def _b40_identity():
    return {
        "plan_id": _B40_PLAN, "batch_kind": "batch", "batch_index": 1,
        "batch_paths_sha256": _B40_PATHS_SHA, "batch_diff_sha256": _B40_DIFF_SHA,
        "full_diff_sha256": _B40_FULL_SHA,
    }


def _b40_answer(**overrides):
    payload = json.loads(_B40_REAL_ANSWER)
    for key, value in overrides.items():
        if value is None:
            payload.pop(key, None)
        else:
            payload[key] = value
    return json.dumps(payload)


def _b40_row(state="revise_or_fail", child="subagent_8d1c942ec0af", **overrides):
    row = {
        "child_id": child, "lane_id": _B40_LANE, "base": _B40_BASE, "head": _B40_HEAD,
        "branch": "fix/v12-c20-final-combo-20261205", "worktree": "/tmp/c20",
        "parent": "owner-session", "model": "glm/glm-5.3-flash",
        "diff_sha256": _B40_FULL_SHA, "expires_at": "2026-12-06T12:50:11",
        "reused_from": "", "state": state, "receipt_ref": "", "detail": "",
        "recorded_at": "2026-12-06T11:59:58",
        "plan_id": _B40_PLAN, "plan_mode": "batch_pair_global", "batch_kind": "batch",
        "batch_index": 1, "batch_paths_sha256": _B40_PATHS_SHA,
        "batch_diff_sha256": _B40_DIFF_SHA, "full_diff_sha256": _B40_FULL_SHA,
        "generation": 0,
    }
    row.update(overrides)
    return row


def _b40_classify(text):
    from llm_loop.introspection.host_verify_issuer import _classify_review_answer

    return _classify_review_answer(
        text, lane_id=_B40_LANE, base=_B40_BASE, head=_B40_HEAD, **_b40_identity(),
    )


def _b40_break_unit_hash(runner, index):
    """让指定单元的每个 child 都回显 63 字符 full_diff_sha256（可证明格式错误）。"""
    original = runner.review_terminal_current

    def terminal(child, parent):
        out = original(child, parent)
        if not isinstance(out, dict) or not out.get("final_answer"):
            return out
        task = str(runner.tasks.get(child, {}).get("task") or "")
        if "batch_index=" not in task:
            return out
        unit_index = int(task.split("batch_index=", 1)[1].split("\n", 1)[0])
        if unit_index != index:
            return out
        payload = json.loads(out["final_answer"])
        payload["full_diff_sha256"] = str(payload.get("full_diff_sha256") or "")[:63]
        return {**out, "final_answer": json.dumps(payload)}

    runner.review_terminal_current = terminal


def test_b40_real_63_char_hash_is_unsettled_and_never_issuable():
    """真实 batch1：63 字符 hash 是可证明格式错误 → 未结清；签发仍逐字拒绝。"""
    payload = json.loads(_B40_REAL_ANSWER)
    assert len(_B40_FULL_SHA) == 64
    assert len(payload["full_diff_sha256"]) == 63
    assert _b40_classify(_B40_REAL_ANSWER) == "unsettled"
    with pytest.raises(HostVerifyError, match="review_batch_identity_invalid"):
        _parse_review(
            _B40_REAL_ANSWER, lane_id=_B40_LANE, base=_B40_BASE, head=_B40_HEAD,
            **_b40_identity(),
        )


def test_b40_legal_64_hex_wrong_hash_is_still_contradiction():
    """合法但不同的完整身份（64 位 sha256）必须继续 fail-closed。"""
    wrong = "a" * 64
    text = _b40_answer(full_diff_sha256=wrong)
    assert _b40_classify(text) == "contradiction"
    with pytest.raises(HostVerifyError, match="review_batch_identity_invalid"):
        _parse_review(
            text, lane_id=_B40_LANE, base=_B40_BASE, head=_B40_HEAD, **_b40_identity(),
        )


def test_b40_cross_plan_and_cross_unit_impersonation_still_contradiction():
    assert _b40_classify(_b40_answer(plan_id="b" * 64)) == "contradiction"
    assert _b40_classify(_b40_answer(batch_index=2)) == "contradiction"
    assert _b40_classify(_b40_answer(batch_kind="pair")) == "contradiction"
    assert _b40_classify(_b40_answer(batch_paths_sha256="c" * 64)) == "contradiction"
    assert _b40_classify(_b40_answer(head_sha="d" * 40)) == "contradiction"


def test_b40_negative_conclusion_is_never_downgraded_by_format_error():
    """格式错误不能洗掉真实负面结论：verdict/p0/p1/findings 一律继续阻断。"""
    assert _b40_classify(_b40_answer(verdict="REVISE", p0=1)) == "verdict"
    assert _b40_classify(_b40_answer(p0=1)) == "verdict"
    assert _b40_classify(_b40_answer(p1=2)) == "verdict"
    assert _b40_classify(_b40_answer(findings=[{"severity": "P1"}])) == "verdict"
    # 结论字段类型非法：无法证明「无负面结论」，继续按矛盾阻断。
    assert _b40_classify(_b40_answer(p0="0")) == "contradiction"
    assert _b40_classify(_b40_answer(verdict=None)) == "contradiction"


def test_b40_missing_identity_field_stays_unsettled():
    assert _b40_classify(_b40_answer(full_diff_sha256=None)) == "unsettled"
    assert _b40_classify(_b40_answer(batch_index=None)) == "unsettled"
    assert _b40_classify(_b40_answer(batch_index="1")) == "unsettled"
    assert _b40_classify(_b40_answer(gate=7)) == "unsettled"


def test_b40_probe_never_records_blocking_obligation_for_format_error(
    batched_host, monkeypatch,
):
    from llm_loop.introspection.host_verify_issuer import (
        _OBLIGATION_REVISE_OR_FAIL,
        _OBLIGATION_UNKNOWN,
    )

    authority, runner, _store, _lane_id, _repo, _audit = batched_host
    monkeypatch.setattr(
        runner, "review_terminal_current",
        lambda *_a: {"review_isolated": True, "final_answer": _B40_REAL_ANSWER},
    )
    state = authority._probe_obligation(
        "subagent_8d1c942ec0af", (_B40_LANE, _B40_BASE, _B40_HEAD),
        "owner-session", _b40_identity(),
    )
    assert state != _OBLIGATION_REVISE_OR_FAIL
    assert state == _OBLIGATION_UNKNOWN


def test_b40_existing_revise_row_is_reclassified_append_only(batched_host, monkeypatch):
    from llm_loop.introspection.host_verify_issuer import (
        _FORMAT_ERROR_RECLASSIFY_DETAIL,
        _OBLIGATION_REVISE_OR_FAIL,
        _OBLIGATION_UNAVAILABLE,
    )

    authority, runner, _store, _lane_id, _repo, audit = batched_host
    assert authority._append_obligation(_b40_row()) is True
    ledger = audit / "review_obligations.jsonl"
    before = ledger.read_text(encoding="utf-8").splitlines()
    monkeypatch.setattr(
        runner, "review_terminal_current",
        lambda *_a: {"review_isolated": True, "final_answer": _B40_REAL_ANSWER},
    )
    assert authority._plan_blocked_by_verdict(_B40_PLAN, "owner-session") is False
    after = ledger.read_text(encoding="utf-8").splitlines()
    # append-only：旧错分行逐字保留，只追加一条新行。
    assert after[: len(before)] == before
    assert len(after) == len(before) + 1
    newest = json.loads(after[-1])
    assert newest["state"] == _OBLIGATION_UNAVAILABLE
    assert newest["detail"] == _FORMAT_ERROR_RECLASSIFY_DETAIL
    assert newest["reclassified_from"] == _OBLIGATION_REVISE_OR_FAIL
    assert json.loads(before[-1])["state"] == _OBLIGATION_REVISE_OR_FAIL
    # 幂等：同一 child 至多追加一次。
    assert authority._plan_blocked_by_verdict(_B40_PLAN, "owner-session") is False
    assert len(ledger.read_text(encoding="utf-8").splitlines()) == len(after)


def test_b40_untrusted_or_absent_terminal_never_reclassifies(batched_host, monkeypatch):
    authority, runner, _store, _lane_id, _repo, audit = batched_host
    assert authority._append_obligation(_b40_row()) is True
    ledger = audit / "review_obligations.jsonl"
    before = ledger.read_text(encoding="utf-8").splitlines()
    for terminal in (None, {"review_isolated": False, "final_answer": _B40_REAL_ANSWER}):
        monkeypatch.setattr(runner, "review_terminal_current", lambda *_a, t=terminal: t)
        assert authority._plan_blocked_by_verdict(_B40_PLAN, "owner-session") is True
    assert ledger.read_text(encoding="utf-8").splitlines() == before


def test_b40_real_negative_and_wrong_identity_rows_stay_blocked(batched_host, monkeypatch):
    authority, runner, _store, _lane_id, _repo, audit = batched_host
    assert authority._append_obligation(_b40_row()) is True
    ledger = audit / "review_obligations.jsonl"
    before = ledger.read_text(encoding="utf-8").splitlines()
    answers = (
        _b40_answer(full_diff_sha256="a" * 64),          # 合法但不同的身份
        _b40_answer(plan_id="b" * 64),                  # 跨计划冒充
        _b40_answer(verdict="REVISE", p0=1),            # 真实负面结论
        _b40_answer(p1=1),                              # 真实 P1
        "I refuse to answer.",                          # 不可解析
    )
    for answer in answers:
        monkeypatch.setattr(
            runner, "review_terminal_current",
            lambda *_a, a=answer: {"review_isolated": True, "final_answer": a},
        )
        assert authority._plan_blocked_by_verdict(_B40_PLAN, "owner-session") is True
    assert ledger.read_text(encoding="utf-8").splitlines() == before


def test_b40_malformed_frozen_row_identity_stays_blocked(batched_host, monkeypatch):
    """账本行自身的冻结身份格式非法 → 精确冻结绑定不成立，不得重分类。"""
    authority, runner, _store, _lane_id, _repo, audit = batched_host
    assert authority._append_obligation(_b40_row(full_diff_sha256=_B40_FULL_SHA[:63])) is True
    ledger = audit / "review_obligations.jsonl"
    before = ledger.read_text(encoding="utf-8").splitlines()
    monkeypatch.setattr(
        runner, "review_terminal_current",
        lambda *_a: {"review_isolated": True, "final_answer": _B40_REAL_ANSWER},
    )
    assert authority._plan_blocked_by_verdict(_B40_PLAN, "owner-session") is True
    assert ledger.read_text(encoding="utf-8").splitlines() == before


def test_b40_format_error_redispatch_is_bounded_and_siblings_survive(batched_host):
    """有界重派：超限即 fail-closed；兄弟单元 PASS 与既有记录原样保留。"""
    from llm_loop.introspection.host_verify_issuer import (
        _FORMAT_ERROR_RECLASSIFY_DETAIL,
        _UNIT_FORMAT_ERROR_REDISPATCH_MAX,
    )

    authority, runner, _store, lane_id, _repo, audit = batched_host
    authority.start_review(lane_id)
    ledger = audit / "review_obligations.jsonl"
    before = ledger.read_text(encoding="utf-8").splitlines()
    _b40_break_unit_hash(runner, index=0)
    codes = []
    for _ in range(12):
        try:
            authority.start_review(lane_id)
        except HostVerifyError as exc:
            codes.append(str(exc))
            break
    assert codes == ["review_unit_format_error_redispatch_exhausted"]
    after = ledger.read_text(encoding="utf-8").splitlines()
    # append-only：既有行逐字保留。
    assert after[: len(before)] == before
    rows = [json.loads(line) for line in after if line.strip()]
    # 格式错误绝不落成阻断义务。
    assert not [r for r in rows if r.get("state") == "revise_or_fail"]
    markers = [
        r for r in rows
        if r.get("detail") == _FORMAT_ERROR_RECLASSIFY_DETAIL
        and r.get("batch_kind") == "batch" and r.get("batch_index") == 0
    ]
    # 上限按（plan_id, kind, index）分别计数：同索引的 pair 单元另有自己的有界额度。
    assert len(markers) == _UNIT_FORMAT_ERROR_REDISPATCH_MAX
    assert all(
        sum(
            1 for r in rows
            if r.get("detail") == _FORMAT_ERROR_RECLASSIFY_DETAIL
            and r.get("batch_kind") == kind and r.get("batch_index") == index
        ) <= _UNIT_FORMAT_ERROR_REDISPATCH_MAX
        for kind, index in {(r.get("batch_kind"), r.get("batch_index")) for r in rows}
    )
    # 兄弟单元的 PASS 不受重派影响。
    passes = [r for r in rows if r.get("state") == "pass"]
    assert passes
    assert all(r.get("batch_index") != 0 for r in passes)


# ── Gen498（GOAL-20261210-e45cd68b）：测试面投影与 joint 计划帽豁免 ──

def _mixed_surface_diff() -> tuple[list[str], str]:
    names = ["src/app.py", "tests/unit/test_app.py"]
    diff = (
        "diff --git a/src/app.py b/src/app.py\n"
        "index 1111111..2222222 100644\n"
        "--- a/src/app.py\n"
        "+++ b/src/app.py\n"
        "@@ -1 +1,2 @@\n"
        "+VALUE = 1\n"
        "diff --git a/tests/unit/test_app.py b/tests/unit/test_app.py\n"
        "index 3333333..4444444 100644\n"
        "--- a/tests/unit/test_app.py\n"
        "+++ b/tests/unit/test_app.py\n"
        "@@ -1 +1,2 @@\n"
        "+def test_value():\n"
        "+    assert VALUE == 1\n"
    )
    return names, diff


def _plain_binding() -> dict[str, object]:
    return {
        "lane_id": "lane-000000ff", "base": "0" * 40, "head": "1" * 40,
        "owner": "owner-session", "models": ["glm/glm-5.3-flash"],
    }


def test_batch_plan_projects_test_surface_and_binds_it_into_plan_id():
    """Gen498 Fix1：units/coverage/契约/全局骨架只含运行面；测试面投影且其
    diff blob sha256 绑定 plan_id——测试面任何字节变化都改变 plan_id。"""
    names, diff = _mixed_surface_diff()
    plan_id, _mode, _ceiling, units, brief = _batch_plan(diff, names, _plain_binding())
    assert all("tests/" not in p for u in units for p in u.paths)
    assert brief.paths == ("src/app.py",)
    mutated_test = diff.replace("assert VALUE == 1", "assert VALUE == 2")
    pid2, _m, _c, _u, _b = _batch_plan(mutated_test, names, _plain_binding())
    assert pid2 != plan_id
    mutated_run = diff.replace("+VALUE = 1", "+VALUE = 42")
    pid3, _m, _c, _u, _b = _batch_plan(mutated_run, names, _plain_binding())
    assert pid3 != plan_id


def test_batch_plan_run_surface_empty_fail_closed():
    """Gen498 Fix1：全测试面候选 fail-closed（独审无运行面可审）。"""
    names = ["tests/unit/test_only.py"]
    diff = (
        "diff --git a/tests/unit/test_only.py b/tests/unit/test_only.py\n"
        "index 5555555..6666666 100644\n"
        "--- a/tests/unit/test_only.py\n"
        "+++ b/tests/unit/test_only.py\n"
        "@@ -1 +1,2 @@\n"
        "+def test_x():\n"
        "+    assert True\n"
    )
    with pytest.raises(HostVerifyError, match="review_material_run_surface_empty"):
        _batch_plan(diff, names, _plain_binding())


def test_source_snapshot_planning_allows_over_cap_default_refuses(
    monkeypatch, tmp_path
):
    """Gen498 Fix2：allow_over_cap_for_planning=True 仅限联合「计划」阶段
    （identity/sizes/分片计算，材料不下发 Reviewer）；默认路径超帽仍 fail-closed。
    用小帽模拟超限，不构造真实 3MB 材料。"""
    from llm_loop.tools import review_host_admission as rha

    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@t"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "t"], check=True)
    big = repo / "src"
    big.mkdir()
    (big / "big.py").write_text("x = 1\n" * 8000)
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", "base"], check=True)
    (big / "big.py").write_text("x = 2\n" * 8000)
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", "delta"], check=True)
    base = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD~1"],
        check=True, capture_output=True, text=True,
    ).stdout.strip()
    monkeypatch.setattr(rha, "_REVIEWER_STATIC_MATERIAL_CAP_BYTES", 512)
    with pytest.raises(ValueError, match="review_artifact_exceeds_cap"):
        rha._source_snapshot_sections(
            str(repo), push_base=base, push_head="HEAD",
            require_material=rha._FULL_TEST_NO_DELTA,
            committed_projection="full",
        )
    sha, material, sections, _reviewed, _pushed = rha._source_snapshot_sections(
        str(repo), push_base=base, push_head="HEAD",
        require_material=rha._FULL_TEST_NO_DELTA, committed_projection="full",
        allow_over_cap_for_planning=True,
    )
    assert sha and material and sections


def test_full_test_joint_slice_over_cap_refused(monkeypatch, tmp_path):
    """Gen498-F1 修订反例（Owner 现场核实）：联合分片的「下发切片」不受计划
    豁免保护（豁免不得经 kwargs 连带泄露到切片）。joint 路径未传 push_head，
    片材料=片内 committed delta（≤ceiling）；用小帽（512B）+ 大于帽的片 delta
    构造超帽场景：修复后切片 fail-closed 拒绝；修复前豁免连带放行（缺陷已修）。"""
    from llm_loop.tools import review_host_admission as rha

    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@t"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "t"], check=True)
    src = repo / "src"
    src.mkdir()
    for name in ("a.py", "b.py", "c.py"):
        (src / name).write_text("v = 1\n" * 40)
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", "base"], check=True)
    for name in ("a.py", "b.py", "c.py"):
        (src / name).write_text("v = 2\n" * 40)
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", "delta"], check=True)
    base = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD~1"],
        check=True, capture_output=True, text=True,
    ).stdout.strip()
    # 计划阶段：full_text=committed delta（~4KB）> 1024 → 不判 not_required；
    # 每文件段 ~1.3KB ≤ 2000 → 有序装箱每段一组 = 3 组 ≥3 → pairs 可生成。
    monkeypatch.setattr(rha, "_REVIEWER_STATIC_MATERIAL_CAP_BYTES", 512)
    monkeypatch.setattr(rha, "_STREAM_REVIEW_TASK_CHARS", 1024)
    monkeypatch.setattr(rha, "_STREAM_REVIEW_BODY_CHARS", 2000)
    meta_plan = rha._full_test_joint_snapshot(str(repo), base, "HEAD", (), None)
    chunk_paths = tuple(meta_plan[3]["full_test_joint_plan"][0]["paths"])
    assert chunk_paths, "joint plan must produce at least one slice"
    # 下发切片：片 delta ~630B > 帽 512B → 无豁免 → 必须 fail-closed 拒绝
    with pytest.raises(ValueError, match="review_artifact_exceeds_cap"):
        rha._full_test_joint_snapshot(str(repo), base, "HEAD", chunk_paths, None)


def test_verify_coverage_baseline_is_run_surface():
    """Gen498-F2：verify_receipt 的 coverage 基准与 _batch_plan 测试面投影对齐。
    batch 单元只含运行面时：全量 names（含测试面）作基准必然
    coverage_incomplete（F1 遗漏 bug 签名）；run_names 作基准必然通过（修复语义）。
    测试面由 R9 全量真实运行兜底（R9 材料含全量 diff 并绑定整树）。"""
    from llm_loop.tools.review_batch_plan import review_coverage_complete

    names, diff = _mixed_surface_diff()
    _pid, _mode, _ceiling, units, _brief = _batch_plan(diff, names, _plain_binding())
    batch_paths = [p for u in units if u.kind == "batch" for p in u.paths]
    run_names = [n for n in names if not _is_test_surface(n)]
    assert batch_paths == ["src/app.py"]
    assert not review_coverage_complete(names, [tuple(batch_paths)])
    assert review_coverage_complete(run_names, [tuple(batch_paths)])


def test_full_test_joint_doc_surface_oversized_projected(monkeypatch, tmp_path):
    """Gen499-F3/F3b：joint 计划的纯文档面投影（三重客观条件：docs/ 前缀+
    非可执行后缀+段>half-ceiling）。超大 .md 治理文档投影进 digest 绑定+披露，
    剩余代码段按 batch 级分片（每片 ≤BODY）；docs/ 下的 .py 大文件按 Owner
    禁令绝不投影（oversized fail-closed）；src/ 同尺寸段同样 fail-closed。"""
    from llm_loop.tools import review_host_admission as rha

    def _make_repo(root: Path, docs_name: str | None) -> str:
        root.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", "-q", str(root)], check=True)
        subprocess.run(["git", "-C", str(root), "config", "user.email", "t@t"], check=True)
        subprocess.run(["git", "-C", str(root), "config", "user.name", "t"], check=True)
        for name in ("a", "b", "c", "d", "e", "f"):
            p = root / "src" / f"{name}.py"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("v = 1\n")
        subprocess.run(["git", "-C", str(root), "add", "."], check=True)
        subprocess.run(["git", "-C", str(root), "commit", "-qm", "base"], check=True)
        for name in ("a", "b", "c", "d", "e", "f"):
            (root / "src" / f"{name}.py").write_text("v = 2\n" * 3)
        if docs_name:
            big = root / "docs" / "governance" / "submissions"
            big.mkdir(parents=True, exist_ok=True)
            (big / docs_name).write_text("# 治理文档\n" + "x = 1\n" * 4000)
        subprocess.run(["git", "-C", str(root), "add", "."], check=True)
        subprocess.run(["git", "-C", str(root), "commit", "-qm", "delta"], check=True)
        return subprocess.run(
            ["git", "-C", str(root), "rev-parse", "HEAD~1"],
            check=True, capture_output=True, text=True,
        ).stdout.strip()

    monkeypatch.setattr(rha, "_STREAM_REVIEW_TASK_CHARS", 1024)
    monkeypatch.setattr(rha, "_STREAM_REVIEW_BODY_CHARS", 500)
    # 正例：纯文档 .md 大段（~41KB）投影；6 个小代码段（各 ~230B ≤ half 250B）
    # batch 级装箱（每片 ≤BODY=500）→ 完整覆盖 + 披露摘要
    repo = tmp_path / "repo_docs"
    base = _make_repo(repo, "stage_isolation.md")
    meta = rha._full_test_joint_snapshot(str(repo), base, "HEAD", (), None)
    plan_meta = meta[3]
    assert plan_meta["full_test_joint_doc_projected"] == [
        "docs/governance/submissions/stage_isolation.md"]
    assert plan_meta["full_test_joint_doc_backlog_sha256"]
    plan = plan_meta["full_test_joint_plan"]
    flat = [p for item in plan for p in item["paths"]]
    assert flat and all(p.startswith("src/") for p in flat)
    assert all(item["est_chars"] <= 500 for item in plan)
    # Gen501-F4 语义：≤360K 流式边界的单文件段（无论 docs/ 还是 src/）→ solo
    # batch 进入审查面（被一个 Reviewer 完整审查，绝不因目录/尺寸跳过）；
    # doc_projected 清单只含纯 .md 文档。
    # 反例 1（Owner 禁令）：docs/ 下的 .py 大文件 → 不投影（白名单排除）→
    # solo 成片被完整审查（在 plan 中可见，不是跳过）
    repo2 = tmp_path / "repo_docs_py"
    base2 = _make_repo(repo2, "stage_isolation.py")
    meta2 = rha._full_test_joint_snapshot(str(repo2), base2, "HEAD", (), None)
    assert meta2[3]["full_test_joint_doc_projected"] == []
    flat2 = [p for item in meta2[3]["full_test_joint_plan"] for p in item["paths"]]
    assert "docs/governance/submissions/stage_isolation.py" in flat2
    # 反例 1b（P1 修复 subagent_5d25fb79f737）：.ipynb 同样不投影 → solo 成片被审
    repo2b = tmp_path / "repo_docs_ipynb"
    base2b = _make_repo(repo2b, "notebook.ipynb")
    meta2b = rha._full_test_joint_snapshot(str(repo2b), base2b, "HEAD", (), None)
    assert meta2b[3]["full_test_joint_doc_projected"] == []
    flat2b = [p for item in meta2b[3]["full_test_joint_plan"] for p in item["paths"]]
    assert "docs/governance/submissions/notebook.ipynb" in flat2b
    # 反例 2（solo 上界）：单文件段 >360K 流式边界 → oversized fail-closed。
    # 单次 delta 只含 huge.py（62000 行 ×6B = 372K chars：>360K solo 上界）。
    # 放宽 per-path 获取帽到 500K，隔离「solo 上界判定」与「git 获取帽」两个
    # 独立约束（真实 400K 帽在 material 获取层独立生效，属另一层 fail-closed）。
    repo3 = tmp_path / "repo_src_big"
    base3 = _make_repo(repo3, None)
    (repo3 / "src" / "huge.py").write_text("w = 1\n" * 62000)
    monkeypatch.setattr(rha, "_GIT_OUTPUT_MAX_BYTES", 500_000)
    subprocess.run(["git", "-C", str(repo3), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo3), "commit", "-qm", "delta2"], check=True)
    with pytest.raises(ValueError, match="review_batch_path_oversized"):
        rha._full_test_joint_snapshot(str(repo3), base3, "HEAD", (), None)


def test_planning_cap_is_explicit_not_unbounded(monkeypatch, tmp_path):
    """Gen499-F3b：计划阶段帽收敛为显式 _PLANNING_MATERIAL_CAP（16MiB），
    可规划 ≠ 无界——超 planning 帽的候选仍 fail-closed；下发帽（2.5M）独立。"""
    from llm_loop.tools import review_host_admission as rha

    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@t"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "t"], check=True)
    big = repo / "src"
    big.mkdir()
    (big / "big.py").write_text("x = 1\n" * 2000)
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", "base"], check=True)
    (big / "big.py").write_text("x = 2\n" * 2000)
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", "delta"], check=True)
    base = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD~1"],
        check=True, capture_output=True, text=True,
    ).stdout.strip()
    monkeypatch.setattr(rha, "_PLANNING_MATERIAL_CAP_BYTES", 512)
    with pytest.raises(ValueError, match="review_artifact_exceeds_cap"):
        rha._source_snapshot_sections(
            str(repo), push_base=base, push_head="HEAD",
            require_material=rha._FULL_TEST_NO_DELTA,
            committed_projection="full", allow_over_cap_for_planning=True,
        )


def test_plan_review_batches_solo_batch_and_stream_boundary():
    """Gen501-F4：单文件段 >ceiling 但 ≤solo_max_chars（360K 流式边界）→
    solo batch（材料完整不截断、覆盖完整）；>solo_max_chars 仍 oversized
    fail-closed；默认 solo_max_chars=0 保持既有 raise（未选入的调用方零变化）。"""
    from llm_loop.tools.review_batch_plan import plan_review_batches

    sections = [("src/big.py", 200_000), ("src/a.py", 100), ("src/b.py", 100)]
    batches = plan_review_batches(
        sections, ceiling_chars=144_000, max_batches=128, solo_max_chars=360_000)
    solo = [b for b in batches if b.paths == ("src/big.py",)]
    assert len(solo) == 1 and solo[0].material_chars == 200_000
    covered = [p for b in batches for p in b.paths]
    assert sorted(covered) == ["src/a.py", "src/b.py", "src/big.py"]
    # 边界反例：> solo_max_chars → 仍 fail-closed
    with pytest.raises(ValueError, match="review_batch_path_oversized"):
        plan_review_batches(
            [("src/huge.py", 400_000)], ceiling_chars=144_000,
            max_batches=128, solo_max_chars=360_000)
    # 默认 0：未选入的调用方保持既有 raise（行为零变化）
    with pytest.raises(ValueError, match="review_batch_path_oversized"):
        plan_review_batches(
            [("src/big.py", 200_000)], ceiling_chars=144_000, max_batches=128)


def test_stream_task_budget_covers_body_and_header():
    """Gen502-F5：规划/下发/solo 三层预算一致性不变量——TASK（单流任务总预算）
    ≥ SOLO_MAX（solo 片上界）≥ BODY+6K。实测暴露链：F3b 只扩 BODY→joint 片
    下发（TASK 检查）拒 117K 片（初版 150K 对齐）→ solo 片 194KB 仍被 150K 拒
    （终版 360K 流式边界对齐）。三层对齐锚定防再发。"""
    from llm_loop.tools import review_host_admission as rha

    assert rha._STREAM_REVIEW_TASK_CHARS >= rha._REVIEW_SOLO_BATCH_MAX_CHARS
    assert rha._REVIEW_SOLO_BATCH_MAX_CHARS >= rha._STREAM_REVIEW_BODY_CHARS + 6_000
    # 下发预算覆盖规划侧分片：joint 片 est ≤ BODY ≤ SOLO ≤ TASK，规划出的片必可下发
    assert rha._STREAM_REVIEW_BODY_CHARS <= rha._STREAM_REVIEW_TASK_CHARS


# ---------------------------------------------------------------------------
# EVO-20261125-ae85e805 适配当前主线（TASK-10c9004a-005 / N4）：
# A) 被审 head 的远端 CI 证据（Host 取证、按 head_sha 绑定、有界、取不到明示）；
# B) 输出预算/结论先行 + 无结构化结论 review_no_conclusion；
# C) REVISE findings/gaps 契约与宿主回传（缺 gaps 无效回执）；
# D) lane base 与 main 不一致的原因码细分。
# ---------------------------------------------------------------------------


def test_ae85_github_slug_only_accepts_plain_github_push_urls():
    from llm_loop.introspection.host_verify_issuer import _github_slug_from_push_url

    assert _github_slug_from_push_url(
        "https://github.com/deyi2026/llm-first-loop.git"
    ) == "deyi2026/llm-first-loop"
    assert _github_slug_from_push_url(
        "https://github.com/deyi2026/llm-first-loop"
    ) == "deyi2026/llm-first-loop"
    assert _github_slug_from_push_url(
        "git@github.com:deyi2026/llm-first-loop.git"
    ) == "deyi2026/llm-first-loop"
    assert _github_slug_from_push_url(
        "ssh://git@github.com/deyi2026/llm-first-loop.git"
    ) == "deyi2026/llm-first-loop"
    for bad in (
        "https://user:token@github.com/deyi2026/llm-first-loop.git",
        "https://github.com/deyi2026/llm-first-loop?x=1",
        "https://gitlab.com/deyi2026/llm-first-loop.git",
        "/local/path/repo",
        "",
    ):
        assert _github_slug_from_push_url(bad) is None


@pytest.mark.parametrize("runs,status,expected", [
    ({"check_runs": [
        {"name": "CI / test", "head_sha": "a" * 40, "status": "completed", "conclusion": "success"},
    ]}, {"state": "success", "total_count": 1}, "green"),
    ({"check_runs": [
        {"name": "CI / test", "head_sha": "a" * 40, "status": "in_progress", "conclusion": None},
    ]}, {"state": "pending", "total_count": 1}, "pending"),
    ({"check_runs": [
        {"name": "CI / test", "head_sha": "a" * 40, "status": "completed", "conclusion": "failure"},
    ]}, {"state": "failure", "total_count": 1}, "not_green"),
    ({"check_runs": []}, {"state": "success", "total_count": 0}, "no_checks"),
    ({"check_runs": "bad"}, {"state": "success"}, "unavailable"),
])
def test_ae85_ci_summary_states(runs, status, expected):
    from llm_loop.introspection.host_verify_issuer import _summarize_ci

    out = {"head_sha": "a" * 40, "state": "unavailable", "reason": None}
    result = _summarize_ci(out, runs, status, "a" * 40)
    assert result["state"] == expected
    if expected == "unavailable":
        assert result["reason"] == "check_runs_malformed"


def test_ae85_ci_summary_is_bounded_and_marks_omitted_checks():
    from llm_loop.introspection.host_verify_issuer import (
        _CI_EVIDENCE_MAX_CHARS,
        _ci_evidence_json,
        _summarize_ci,
    )

    head = "a" * 40
    many = {"check_runs": [
        {"name": f"very-long-check-name-{i}-" + "x" * 100, "head_sha": head,
         "status": "completed", "conclusion": "success",
         "details_url": "https://example.invalid/" + "y" * 200}
        for i in range(80)
    ]}
    result = _summarize_ci(
        {"head_sha": head, "state": "unavailable", "reason": None},
        many, {"state": "success", "total_count": 80}, head,
    )
    assert result["state"] == "green" and result["check_count"] == 80
    assert result["checks_omitted"] > 0
    assert len(_ci_evidence_json(result)) <= _CI_EVIDENCE_MAX_CHARS


def test_ae85_single_review_task_carries_ci_evidence_and_budget_contract(host, monkeypatch):
    import llm_loop.introspection.host_verify_issuer as hvi

    authority, runner, _, lane_id, repo, audit = host
    head = LaneStore(audit).get(lane_id)["head_sha"]
    git(repo, "remote", "add", "origin", "https://github.com/example/repo.git")
    calls = []

    def fake_gh(args):
        calls.append(list(args))
        if "check-runs" in args[0]:
            return json.dumps({"check_runs": [
                {"name": "CI / test", "head_sha": head, "status": "completed",
                 "conclusion": "success", "details_url": "https://ci.invalid/1"},
                {"name": "other-head", "head_sha": "c" * 40, "status": "completed",
                 "conclusion": "failure"},
            ]})
        return json.dumps({"state": "success", "total_count": 1})

    monkeypatch.setattr(hvi, "_run_gh", fake_gh)
    out = authority.start_review(lane_id)
    ci = out["ci_evidence"]
    assert ci["state"] == "green" and ci["head_sha"] == head
    assert ci["repo"] == "example/repo" and ci["other_head_runs_ignored"] == 1
    assert len(calls) == 2 and all(
        c[0].startswith(f"repos/example/repo/commits/{head}/") for c in calls
    )
    task = runner.started["task"]
    assert "<ci_evidence>" in task and '"state": "green"' in task
    assert f'"head_sha": "{head}"' in task
    assert "A REVISE must carry a non-empty findings array" in task
    assert "Budget your output" in task and "stating what remains unverified" in task
    assert "The <ci_evidence> block below was fetched by the Host" in task
    assert "do not assume tests ran" in task


def test_ae85_ci_unavailable_for_non_github_remote_is_explicit(host, monkeypatch):
    import llm_loop.introspection.host_verify_issuer as hvi

    authority, runner, _, lane_id, repo, _ = host
    git(repo, "remote", "add", "origin", "https://gitlab.com/example/repo.git")

    def must_not_call(*_a):
        raise AssertionError("non-github remote must not call gh")

    monkeypatch.setattr(hvi, "_run_gh", must_not_call)
    out = authority.start_review(lane_id)
    ci = out["ci_evidence"]
    assert ci["state"] == "unavailable" and ci["reason"] == "remote_not_github"
    task = runner.started["task"]
    assert "<ci_evidence>" in task and "remote_not_github" in task
    assert "unavailable" in task


def test_ae85_ci_fetch_failure_is_reported_not_blocking(host, monkeypatch):
    import llm_loop.introspection.host_verify_issuer as hvi

    authority, runner, _, lane_id, repo, _ = host
    git(repo, "remote", "add", "origin", "git@github.com:example/repo.git")

    def broken(_args):
        raise RuntimeError("gh_exit_1")

    monkeypatch.setattr(hvi, "_run_gh", broken)
    out = authority.start_review(lane_id)
    ci = out["ci_evidence"]
    assert ci["state"] == "unavailable"
    assert str(ci["reason"]).startswith("fetch_failed:RuntimeError:")
    assert "fetch_failed" in runner.started["task"]
    assert out["child_id"] == "subagent-test-review"  # 仍可启动审查：CI 不是签发条件


def test_ae85_batched_tasks_carry_ci_evidence_and_budget_contract(batched_host, monkeypatch):
    import llm_loop.introspection.host_verify_issuer as hvi

    authority, runner, _, lane_id, repo, audit = batched_host
    head = LaneStore(audit).get(lane_id)["head_sha"]
    git(repo, "remote", "add", "origin", "https://github.com/example/repo.git")

    def fake_gh(args):
        if "check-runs" in args[0]:
            return json.dumps({"check_runs": [
                {"name": "CI / test", "head_sha": head, "status": "completed",
                 "conclusion": "success"},
            ]})
        return json.dumps({"state": "success", "total_count": 1})

    monkeypatch.setattr(hvi, "_run_gh", fake_gh)
    out = _drive(authority, lane_id)
    assert out["ci_evidence"]["state"] == "green"
    assert out["ci_evidence"]["head_sha"] == head
    tasks = [str(row.get("task") or "") for row in runner.tasks.values()]
    assert tasks  # 批 + 对 + 全局分片均已派发
    assert all("<ci_evidence>" in task for task in tasks)
    assert all('"state": "green"' in task for task in tasks)
    assert all("Budget your output" in task for task in tasks)
    assert all("A REVISE must carry a non-empty findings array" in task for task in tasks)


def test_ae85_pass_still_issues_when_ci_is_unavailable(host):
    authority, _, store, lane_id, _, audit = host
    out = authority.start_review(lane_id)
    assert out["ci_evidence"]["state"] == "unavailable"
    rec = authority.request(lane_id=lane_id, child_id=out["child_id"], scope="merge")
    approved, reason = human_decide(store, rec, authority)
    assert approved is not None and reason == ""
    assert load_receipts(audit / "verify_receipts.jsonl")


def test_ae85_revise_with_findings_relays_gaps_verbatim_and_never_issues(host):
    from llm_loop.introspection.host_verify_issuer import (
        HostReviewReviseError,
        VerifyReceiptRequestTool,
    )

    authority, runner, store, lane_id, _, audit = host
    out = authority.start_review(lane_id)
    runner.verdict, runner.p0, runner.p1 = "REVISE", 0, 1
    runner.facts["findings"] = [_finding("P1")]
    res = VerifyReceiptRequestTool(authority).execute(
        lane_id=lane_id, child_id=out["child_id"], scope="merge",
    )
    assert res.status == ToolResultStatus.FAILURE
    assert "[审查结论 REVISE·不签发]" in res.content
    assert "P0=0 P1=1" in res.content
    assert "unchecked input reaches eval" in res.content
    assert "按 gaps 修正" in res.content
    with pytest.raises(HostReviewReviseError) as exc:
        authority.request(lane_id=lane_id, child_id=out["child_id"], scope="merge")
    assert exc.value.p0 == 0 and exc.value.p1 == 1 and len(exc.value.gaps) == 1
    assert not (audit / "verify_receipts.jsonl").exists()
    assert store.list() == []


def test_ae85_revise_without_findings_is_invalid_receipt(host):
    from llm_loop.introspection.host_verify_issuer import VerifyReceiptRequestTool

    authority, runner, _, lane_id, _, audit = host
    out = authority.start_review(lane_id)
    runner.verdict, runner.p0, runner.p1 = "REVISE", 0, 1
    runner.facts.pop("findings", None)
    with pytest.raises(HostVerifyError, match="review_revise_gaps_missing"):
        authority.request(lane_id=lane_id, child_id=out["child_id"], scope="merge")
    res = VerifyReceiptRequestTool(authority).execute(
        lane_id=lane_id, child_id=out["child_id"], scope="merge",
    )
    assert "review_revise_gaps_missing" in res.content
    assert "REVISE 未带非空 findings/gaps" in res.content
    assert not (audit / "verify_receipts.jsonl").exists()


def test_ae85_revise_accepts_legacy_gaps_key_but_never_issues():
    from llm_loop.introspection.host_verify_issuer import _review_receipt_outcome

    payload = {
        "gate": "merge", "verdict": "REVISE", "p0": 0, "p1": 1,
        "lane_id": "lane-1234abcd", "base_sha": "a" * 40, "head_sha": "b" * 40,
        "gaps": ["src/x.py:10 fix unchecked input"],
    }
    out = _review_receipt_outcome(
        json.dumps(payload), lane_id="lane-1234abcd", base="a" * 40, head="b" * 40,
    )
    assert out.kind == "revise" and out.gaps == ("src/x.py:10 fix unchecked input",)
    with pytest.raises(HostVerifyError):
        _parse_review(json.dumps(payload), lane_id="lane-1234abcd", base="a" * 40, head="b" * 40)


def test_ae85_empty_final_answer_is_no_conclusion_and_never_issues(host, monkeypatch):
    from llm_loop.introspection.host_verify_issuer import (
        VerifyReceiptRequestTool,
        _classify_review_answer,
    )

    authority, runner, _, lane_id, _, audit = host
    out = authority.start_review(lane_id)
    assert _classify_review_answer(
        "  \n", lane_id="lane-1234abcd", base="a" * 40, head="b" * 40,
    ) == "no_conclusion"
    monkeypatch.setattr(
        runner, "review_terminal_current",
        lambda *_a: {"review_isolated": True, "final_answer": "   "},
    )
    with pytest.raises(HostVerifyError, match="review_no_conclusion"):
        authority.request(lane_id=lane_id, child_id=out["child_id"], scope="merge")
    res = VerifyReceiptRequestTool(authority).execute(
        lane_id=lane_id, child_id=out["child_id"], scope="merge",
    )
    assert "review_no_conclusion" in res.content
    assert "输出预算" in res.content and "重新 merge_review_start" in res.content
    assert not (audit / "verify_receipts.jsonl").exists()


def test_ae85_base_advanced_is_distinguished_from_not_on_main(host):
    from llm_loop.introspection.host_verify_issuer import MergeReviewStartTool

    authority, runner, _, lane_id, repo, _ = host
    (repo / "b.txt").write_text("advance\n", encoding="utf-8")
    git(repo, "add", "b.txt")
    git(repo, "commit", "-m", "main advanced")
    with pytest.raises(HostVerifyError, match="lane_base_stale_main_advanced"):
        authority.start_review(lane_id)
    res = MergeReviewStartTool(authority).execute(action="start", lane_id=lane_id)
    assert "lane_base_stale_main_advanced" in res.content
    assert "main 已前进" in res.content
    assert runner.started == {}


def test_ae85_base_not_on_main_is_distinguished(host):
    from llm_loop.introspection.host_verify_issuer import MergeReviewStartTool

    authority, runner, _, lane_id, repo, audit = host
    base = git(repo, "rev-parse", "main")
    git(repo, "switch", "-c", "side", base)
    (repo / "side.txt").write_text("side\n", encoding="utf-8")
    git(repo, "add", "side.txt")
    git(repo, "commit", "-m", "side commit not on main")
    side = git(repo, "rev-parse", "HEAD")
    git(repo, "switch", "main")
    lane = LaneStore(audit).get(lane_id)
    worktree = Path(lane["worktree"])
    git(worktree, "reset", "--hard", side)
    (worktree / "side.txt").write_text("side 2\n", encoding="utf-8")
    git(worktree, "add", "side.txt")
    git(worktree, "commit", "-m", "stacked on side")
    head = git(worktree, "rev-parse", "HEAD")
    LaneStore(audit).update(
        lane_id, expected_version=lane["version"],
        base_main_sha=side, head_sha=head,
    )
    with pytest.raises(HostVerifyError, match="lane_base_not_on_main"):
        authority.start_review(lane_id)
    res = MergeReviewStartTool(authority).execute(action="start", lane_id=lane_id)
    assert "lane_base_not_on_main" in res.content
    assert "叠在未合入的分支上" in res.content
    assert runner.started == {}


# ---------------------------------------------------------------------------
# EVO-20261125-120c7dd9（2）-（5）：任务书边界/unverified/空白结论/审批说明
# ---------------------------------------------------------------------------


def _pass_payload(lane_id, base, head, **over):
    payload = {
        "gate": "merge", "verdict": "PASS", "p0": 0, "p1": 0,
        "lane_id": lane_id, "base_sha": base, "head_sha": head,
    }
    payload.update(over)
    return payload


def test_120c7dd9_blank_verdict_is_review_no_verdict_and_never_pass():
    from llm_loop.introspection.host_verify_issuer import _review_receipt_outcome

    lane_id, base, head = "lane-1234abcd", "a" * 40, "b" * 40
    # 空白结论（空串）在宿主回执分类中单独归类 review_no_verdict，绝不构成 PASS；
    # 探针快路径仍按既有 B40 契约 fail-closed（contradiction），不改判为可重派。
    for blank in ({"verdict": "   "}, {"verdict": ""}):
        payload = _pass_payload(lane_id, base, head)
        payload.update(blank)
        text = json.dumps(payload)
        out = _review_receipt_outcome(text, lane_id=lane_id, base=base, head=head)
        assert out.kind == "invalid" and out.code == "review_no_verdict"
        with pytest.raises(HostVerifyError, match="review_identity_or_verdict_invalid"):
            _parse_review(text, lane_id=lane_id, base=base, head=head)
    missing = _pass_payload(lane_id, base, head)
    missing.pop("verdict")
    out = _review_receipt_outcome(json.dumps(missing), lane_id=lane_id, base=base, head=head)
    assert out.kind == "invalid" and out.code == "review_no_verdict"


def test_120c7dd9_pass_unverified_is_returned_and_never_relaxes_p0_p1():
    from llm_loop.introspection.host_verify_issuer import _review_receipt_outcome

    lane_id, base, head = "lane-1234abcd", "a" * 40, "b" * 40
    text = json.dumps(_pass_payload(lane_id, base, head, unverified=["tests could not be run"]))
    assert _parse_review(text, lane_id=lane_id, base=base, head=head) == ("tests could not be run",)
    out = _review_receipt_outcome(text, lane_id=lane_id, base=base, head=head)
    assert out.kind == "pass" and out.unverified == ("tests could not be run",)
    for bad in ("tests could not be run", [""], [1]):
        bad_text = json.dumps(_pass_payload(lane_id, base, head, unverified=bad))
        with pytest.raises(HostVerifyError, match="review_unverified_invalid"):
            _parse_review(bad_text, lane_id=lane_id, base=base, head=head)
        assert _review_receipt_outcome(
            bad_text, lane_id=lane_id, base=base, head=head,
        ).kind == "invalid"
    blocked = json.dumps(_pass_payload(lane_id, base, head, p0=1, unverified=[]))
    with pytest.raises(HostVerifyError, match="review_p0_p1_blocked"):
        _parse_review(blocked, lane_id=lane_id, base=base, head=head)


def test_120c7dd9_review_task_carries_means_commits_and_declared_paths(host):
    authority, runner, _, lane_id, *_ = host
    authority.start_review(lane_id)
    task = runner.started["task"]
    for required in (
        "Your means are read-only",
        "'unverified' array",
        "never as a P0/P1 finding",
        "Convergence contract",
        "commits_json=",
        "lane_declared_paths_json=",
        '"a.txt"',
    ):
        assert required in task, required


def test_120c7dd9_approval_note_names_unverified_without_changing_issue(host):
    authority, runner, escalation, lane_id, *_ = host
    runner.facts["unverified"] = ["network CI evidence could not be checked"]
    out = authority.start_review(lane_id)
    rec = authority.request(lane_id=lane_id, child_id=out["child_id"], scope="merge")
    stored = escalation.get(rec["id"])
    assert stored["host_request"]["host_reviewer_unverified"] == [
        "network CI evidence could not be checked",
    ]
    assert "模型 glm/glm-5.3-flash" in stored["justification"]
    assert "network CI evidence could not be checked" in stored["justification"]
