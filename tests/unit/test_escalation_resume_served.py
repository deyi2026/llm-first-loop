"""审批接续通知「已生效」机械对账（Owner 2026-12-12 03:08 P0，TASK-e45cd68b-008）.

覆盖 Owner 指令的反例矩阵：真实执行回执链（request approved + verify_receipts
scope=merge PASS + lane head 可达 main）成立才落 served 终态；重启/重复幂等不重、
账本不可读/签名不可核/未合并/未批准一律 HOLD 零写入；终态与身份不匹配拒绝。
判据与写入分层：verify_receipt_served_fact（事实判定，锁外）→
settle_escalation_resume_served（账本 CAS，锁内）→ reconcile_served_escalation_resumes
（有界扫，tick 复用）。
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from llm_loop.tools.escalation import EscalationStore, verify_receipt_served_fact
from llm_loop.web.human_turn_queue import HumanTurnQueue
from llm_loop.web.queue_recovery import reconcile_served_escalation_resumes

_REVIEWER = "glm/glm-5.3-flash"


def _git(repo: Path, *args: str) -> str:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@t",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@t",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_SYSTEM": "/dev/null",
    }
    proc = subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True, env=env
    )
    return proc.stdout.strip()


def _repo_with_lane(tmp_path: Path, *, merged: bool) -> tuple[Path, str, str]:
    """真实 git 夹具：main 上一笔 base；lane 分支上一笔 head；merged=True 时并入 main。"""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    (repo / "base.txt").write_text("base\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "base")
    base = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "-b", "lane")
    (repo / "lane.txt").write_text("lane content\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "lane head")
    head = _git(repo, "rev-parse", "HEAD")
    if merged:
        _git(repo, "checkout", "main")
        _git(repo, "merge", "--no-ff", "-m", "merge lane", "lane")
    return repo, base, head


def _receipt_row(
    receipt_id: str, base: str, head: str, rid: str, *, created_old: bool = False
) -> dict:
    evidence = (
        f"host-review:subagent_test:{'a' * 64}:request:{rid}:approver:web:session:0123456789abcdef"
    )
    return {
        "receipt_id": receipt_id,
        "lane_id": "lane-test000",
        "scope": "merge",
        "result": "pass",
        "created_at": "2020-01-01T00:00:00+08:00" if created_old else "2026-12-12T03:00:00+08:00",
        "ttl_s": 3600,
        "base_sha": base,
        "head_sha": head,
        "reviewer": _REVIEWER,
        "evidence": evidence,
    }


def _approved_request(
    tmp_path: Path,
    base: str,
    head: str,
    *,
    receipt_id: str = "lane-test000:12345678",
    with_receipt_row: bool = True,
    created_old: bool = False,
) -> str:
    """创建 kind=verify_receipt 的 approved 请求 + 匹配回执行；返回 request id。"""
    audit = tmp_path / "audit"
    store = EscalationStore(str(audit / "escalation_requests.json"))
    rec = store.create(
        tool_name="verify_receipt_issue",
        command="issue verify receipt",
        justification="j",
        session_id="owner-1",
        kind="verify_receipt",
        extra={
            "host_lane_id": "lane-test000",
            "host_base_sha": base,
            "host_head_sha": head,
            "host_child_id": "subagent_test",
            "host_review_sha256": "a" * 64,
            "host_scope": "merge",
            "host_reviewer_model": _REVIEWER,
            "host_approval_created_at": "2026-12-12T03:00:00+08:00",
        },
    )
    rid = str(rec["id"])

    def fake_issue(r: dict) -> str:
        assert r.get("id") == rid
        return receipt_id

    decided, reason = store.decide(
        rid,
        "approved",
        decided_by="web:session:0123456789abcdef",
        channel="web_session",
        issue_verify=fake_issue,
    )
    assert decided is not None and decided.get("status") == "approved", reason
    assert str(decided.get("verify_receipt_id") or "") == receipt_id
    if with_receipt_row:
        path = audit / "verify_receipts.jsonl"
        rows = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x] if path.exists() else []
        rows.append(_receipt_row(receipt_id, base, head, rid, created_old=created_old))
        path.write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8"
        )
    return rid


def _enqueue(queue: HumanTurnQueue, tmp_path: Path, rid: str, sid: str = "owner-1") -> dict:
    outcome = queue.enqueue_once(
        sid,
        "resume hint",
        origin="escalation_resume",
        origin_operation_id=rid,
        expected_workspace_scope=str(tmp_path),
    )
    assert outcome.get("conflict") is False
    item = outcome.get("item")
    assert isinstance(item, dict)
    return item


def _item(queue: HumanTurnQueue, rid: str) -> dict | None:
    for it in queue.snapshot_items():
        if it.get("origin_operation_id") == rid:
            return it
    return None


def test_served_happy_path_idempotent_and_exits_pending_queue(tmp_path: Path) -> None:
    repo, base, head = _repo_with_lane(tmp_path, merged=True)
    rid = _approved_request(tmp_path, base, head)
    queue = HumanTurnQueue(str(tmp_path), workspace_scope=str(tmp_path))
    entry = _enqueue(queue, tmp_path, rid)
    assert entry.get("status") == "queued"
    assert any(it["queue_id"] == entry["queue_id"] for it in queue.list_active("owner-1"))

    fact = verify_receipt_served_fact(
        rid, audit_dir=str(tmp_path / "audit"), repo_root=str(repo)
    )
    assert fact["verdict"] == "served"
    receipt = queue.settle_escalation_resume_served(
        entry["queue_id"],
        expected_request_id=rid,
        receipt_id=fact["receipt_id"],
        served_evidence=fact["evidence"],
        served_by="test",
        now=1_000.0,
    )
    assert receipt["applied"] is True
    item = receipt["item"]
    assert item["status"] == "served"
    assert item["served_receipt_id"] == fact["receipt_id"]
    assert item["served_evidence"]
    assert item["served_at"] == 1_000.0
    assert item["origin"] == "escalation_resume"  # 审计保留
    # 已生效立即退出待发队列（list_active 只含 queued+claimed）。
    assert not any(it["queue_id"] == entry["queue_id"] for it in queue.list_active("owner-1"))
    # 幂等：同一 request+receipt 重复结算 → already_served，不重复处置。
    again = queue.settle_escalation_resume_served(
        entry["queue_id"],
        expected_request_id=rid,
        receipt_id=fact["receipt_id"],
        served_evidence=fact["evidence"],
        now=2_000.0,
    )
    assert again["applied"] is True and again.get("already_served") is True
    assert _item(queue, rid)["served_at"] == 1_000.0  # 首次事实不被覆盖


def test_receipt_ttl_expiry_still_proves_served_fact(tmp_path: Path) -> None:
    """回执是执行证据而非活凭据：TTL 过期不改变「已合并」事实（与 claim 闸分工）。"""
    repo, base, head = _repo_with_lane(tmp_path, merged=True)
    rid = _approved_request(tmp_path, base, head, created_old=True)
    fact = verify_receipt_served_fact(
        rid, audit_dir=str(tmp_path / "audit"), repo_root=str(repo)
    )
    assert fact["verdict"] == "served"


def test_not_merged_holds_and_queue_untouched(tmp_path: Path) -> None:
    repo, base, head = _repo_with_lane(tmp_path, merged=False)
    rid = _approved_request(tmp_path, base, head)
    queue = HumanTurnQueue(str(tmp_path), workspace_scope=str(tmp_path))
    _enqueue(queue, tmp_path, rid)
    fact = verify_receipt_served_fact(
        rid, audit_dir=str(tmp_path / "audit"), repo_root=str(repo)
    )
    assert fact["verdict"] == "held"
    assert fact["reason"] == "lane_head_not_reachable_from_main"
    settled = reconcile_served_escalation_resumes(
        queue, audit_dir=tmp_path / "audit", repo_root=str(repo)
    )
    assert settled == 0
    assert _item(queue, rid)["status"] == "queued"  # 未合并 → 保持 queued（唤醒提示仍有效）


def test_signature_tamper_unreadable_holds(tmp_path: Path) -> None:
    """签发失败/签名不可核反例：账本记录被篡改 → _sig_unverified → HOLD 零写入。"""
    repo, base, head = _repo_with_lane(tmp_path, merged=True)
    rid = _approved_request(tmp_path, base, head)
    path = tmp_path / "audit" / "escalation_requests.json"
    records = json.loads(path.read_text(encoding="utf-8"))
    for r in records:
        if r.get("id") == rid:
            r["host_head_sha"] = "f" * 64  # 实质篡改载荷 → MAC 失配（同值重写不算篡改）
    path.write_text(json.dumps(records, ensure_ascii=False), encoding="utf-8")
    queue = HumanTurnQueue(str(tmp_path), workspace_scope=str(tmp_path))
    _enqueue(queue, tmp_path, rid)
    fact = verify_receipt_served_fact(
        rid, audit_dir=str(tmp_path / "audit"), repo_root=str(repo)
    )
    assert fact["verdict"] == "unreadable"
    assert reconcile_served_escalation_resumes(
        queue, audit_dir=tmp_path / "audit", repo_root=str(repo)
    ) == 0
    assert _item(queue, rid)["status"] == "queued"


def test_receipt_missing_and_unapproved_hold(tmp_path: Path) -> None:
    repo, base, head = _repo_with_lane(tmp_path, merged=True)
    rid_missing = _approved_request(tmp_path, base, head, receipt_id="lane-test000:aaa11111", with_receipt_row=False)
    fact = verify_receipt_served_fact(
        rid_missing, audit_dir=str(tmp_path / "audit"), repo_root=str(repo)
    )
    assert fact["verdict"] == "held"
    assert fact["reason"] == "receipt_identity_mismatch"  # 账本无该回执行
    # 未批准（pending）反例：另建一笔并保持 pending。
    store = EscalationStore(str(tmp_path / "audit" / "escalation_requests.json"))
    rec = store.create(
        tool_name="verify_receipt_issue", command="c", justification="j",
        session_id="owner-1", kind="verify_receipt",
        extra={"host_lane_id": "lane-x", "host_base_sha": base, "host_head_sha": head,
               "host_child_id": "s", "host_review_sha256": "b" * 64, "host_scope": "merge",
               "host_reviewer_model": _REVIEWER},
    )
    fact2 = verify_receipt_served_fact(
        str(rec["id"]), audit_dir=str(tmp_path / "audit"), repo_root=str(repo)
    )
    assert fact2["verdict"] == "held"
    assert fact2["reason"] == "request_not_approved"


def test_terminal_and_identity_rejected_zero_write(tmp_path: Path) -> None:
    repo, base, head = _repo_with_lane(tmp_path, merged=True)
    rid = _approved_request(tmp_path, base, head)
    queue = HumanTurnQueue(str(tmp_path), workspace_scope=str(tmp_path))
    entry = _enqueue(queue, tmp_path, rid)
    # 终态（cancelled）不可结：先取消再结算 → not_eligible，零写入。
    assert queue.cancel_with_item("owner-1", entry["queue_id"], cancelled_by="user") is not None
    receipt = queue.settle_escalation_resume_served(
        entry["queue_id"], expected_request_id=rid,
        receipt_id="lane-test000:12345678", served_evidence="e", now=1.0,
    )
    assert receipt["applied"] is False
    assert receipt["reason_code"] == "escalation_resume_served_not_eligible"
    assert _item(queue, rid)["status"] == "cancelled"
    # 身份不匹配：origin_operation_id 与 expected_request_id 不一致 → identity_changed。
    other_outcome = queue.enqueue_once(
        "owner-1", "resume hint 2", origin="escalation_resume",
        origin_operation_id="ESC-other", expected_workspace_scope=str(tmp_path),
    )
    other = other_outcome["item"]
    receipt2 = queue.settle_escalation_resume_served(
        other["queue_id"], expected_request_id=rid,
        receipt_id="lane-test000:12345678", served_evidence="e", now=1.0,
    )
    assert receipt2["applied"] is False
    assert receipt2["reason_code"] == "escalation_resume_served_identity_changed"


def test_settle_rejects_claimed_item(tmp_path: Path, monkeypatch) -> None:
    repo, base, head = _repo_with_lane(tmp_path, merged=True)
    rid = _approved_request(tmp_path, base, head)
    queue = HumanTurnQueue(str(tmp_path), workspace_scope=str(tmp_path))
    entry = _enqueue(queue, tmp_path, rid)
    # 让既有领取闸放行（本测试只验「claimed 不可结」，不验闸本身）。
    monkeypatch.setattr(
        "llm_loop.web.human_turn_queue._escalation_resume_claim_gate",
        lambda audit_dir, head_: ("", False),
    )
    claimed = queue.dispatch_claim(
        "owner-1", claimed_by="server-fallback", expected_workspace_scope=str(tmp_path)
    )
    assert claimed is not None and claimed["queue_id"] == entry["queue_id"]
    receipt = queue.settle_escalation_resume_served(
        entry["queue_id"], expected_request_id=rid,
        receipt_id="lane-test000:12345678", served_evidence="e", now=1.0,
    )
    assert receipt["applied"] is False
    assert receipt["reason_code"] == "escalation_resume_served_not_eligible"
    assert _item(queue, rid)["status"] == "claimed"


def test_sweep_bounded_and_no_duplicate(tmp_path: Path) -> None:
    repo, base, head = _repo_with_lane(tmp_path, merged=True)
    audit = tmp_path / "audit"
    queue = HumanTurnQueue(str(tmp_path), workspace_scope=str(tmp_path))
    rids = []
    for i in range(3):
        rids.append(
            _approved_request(tmp_path, base, head, receipt_id=f"lane-test000:0000000{i}")
        )
        _enqueue(queue, tmp_path, rids[-1])
    # 有界：max_items=2 → 首轮只收敛 2 条；下一轮收敛剩余 1 条（不漏）。
    assert reconcile_served_escalation_resumes(
        queue, audit_dir=audit, repo_root=str(repo), max_items=2
    ) == 2
    assert reconcile_served_escalation_resumes(
        queue, audit_dir=audit, repo_root=str(repo), max_items=8
    ) == 1
    for rid in rids:
        assert _item(queue, rid)["status"] == "served"
    # 重复对账幂等：不再产生重复副作用（不重不漏）。
    assert reconcile_served_escalation_resumes(
        queue, audit_dir=audit, repo_root=str(repo), max_items=8
    ) == 0
    # 重启（fresh reload）后对账仍幂等：served 事实保留、不重处置。
    queue2 = HumanTurnQueue(str(tmp_path), workspace_scope=str(tmp_path))
    assert reconcile_served_escalation_resumes(
        queue2, audit_dir=audit, repo_root=str(repo), max_items=8
    ) == 0
    for rid in rids:
        assert _item(queue2, rid)["status"] == "served"


def test_sweep_ignores_other_origins_and_human_items(tmp_path: Path) -> None:
    repo, base, head = _repo_with_lane(tmp_path, merged=True)
    rid = _approved_request(tmp_path, base, head)
    queue = HumanTurnQueue(str(tmp_path), workspace_scope=str(tmp_path))
    _enqueue(queue, tmp_path, rid)
    queue.enqueue_once("owner-1", "plain human msg", expected_workspace_scope=str(tmp_path))
    assert reconcile_served_escalation_resumes(
        queue, audit_dir=tmp_path / "audit", repo_root=str(repo)
    ) == 1
    states = {it.get("origin"): it.get("status") for it in queue.snapshot_items()}
    assert states.get("escalation_resume") == "served"
    human = [it for it in queue.snapshot_items() if not it.get("origin")]
    assert human and human[0]["status"] == "queued"  # 人类消息不受影响


@pytest.mark.parametrize("missing", ["request", "receipts"])
def test_ledger_missing_is_unreadable_hold(tmp_path: Path, missing: str) -> None:
    repo, base, head = _repo_with_lane(tmp_path, merged=True)
    audit = tmp_path / "audit"
    rid = _approved_request(tmp_path, base, head)
    if missing == "request":
        (audit / "escalation_requests.json").unlink()
    else:
        (audit / "verify_receipts.jsonl").unlink()
    fact = verify_receipt_served_fact(rid, audit_dir=str(audit), repo_root=str(repo))
    assert fact["verdict"] in ("unreadable", "held")
    if missing == "request":
        assert fact["verdict"] == "unreadable"  # 整账本缺失：无法证明 → HOLD
