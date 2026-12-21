"""P0-1（第一步）回归：见证卡继承受管等待（managed_wait）并在批准后自动接续。

背景：CLI 进程发起的 verify_receipt 申请在 Web 审批进程是他进程签名卡；见证桥
会由 Web 进程签发一张 verify_receipt_witness 新卡。改造前新卡不携带 managed_wait，
approval_resume_active() 也不接受 WITNESS_KIND —— 人工批准后不会唤醒原 owner 会话
（docs/governance/VERIFY-RECEIPT-WITNESS-RESUME-20261207.md §10 已记的限制）。

本文件实测：
1. 来源卡有受管等待登记时，见证卡逐字段继承同一绑定（goal/generation/workspace），
   并把 origin_workspace 对齐到绑定的 workspace；
2. 来源卡无该登记、或绑定与见证事实不一致 → 不继承（fail-closed，不退化为无绑定唤醒）；
3. 见证卡批准 + Host 签发回执有效 → approval_resume_active 为真，
   resume_enqueue_once 入队 escalation_resume 唤醒 owner（幂等 duplicate）；
4. 未继承绑定的见证卡批准后仍不接续（不放宽原有门）。
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from llm_loop.introspection.goal import GoalStore
from llm_loop.introspection.lane import LaneStore
from llm_loop.introspection.merge_queue import issue_verify_receipt
from llm_loop.tools import escalation as module
from llm_loop.tools.escalation import (
    WITNESS_KIND,
    EscalationStore,
    approval_resume_active,
    resume_enqueue_once,
    witness_record_digest,
)
from llm_loop.web.human_turn_queue import HumanTurnQueue

OWNER = "session-cli-owner-00000001"
MODEL = "glm/glm-5.3-flash"
BRANCH = "fix/candidate-witness-resume"
CHILD = "subagent_22428ddb602f"
APPROVER = "web:session:abcdef12"
_BINDING = (
    "lane_id", "base_sha", "head_sha", "branch", "worktree", "child_id", "review_sha256",
    "reviewer_model", "owner_session_id", "goal_id", "scope", "source_request_id",
    "source_record_sha256", "frozen_diff_sha256",
)

# 来源卡由另一个真实 OS 进程（独立随机的进程签名密钥）写入同一审批账本。
_ORIGINATOR = '''
import json, sys
from pathlib import Path
from llm_loop.core.run_context import current_session_id, current_workspace_root
from llm_loop.tools.escalation import EscalationStore, witness_record_digest

audit, lane_id, base, head, child, review_sha, owner, goal, generation, workspace, managed = sys.argv[1:12]
store = EscalationStore(
    Path(audit) / "escalation_requests.json",
    goal_identity_getter=lambda sid: (goal, generation) if sid == owner else None,
)
sid_token = current_session_id.set(owner)
ws_token = current_workspace_root.set(workspace)
try:
    command = (f"[host-verify-receipt] lane={lane_id} base={base} head={head} child={child} "
               f"review_sha256={review_sha} scope=local_merge")
    rec = store.create(
        tool_name="verify_receipt_issue", command=command,
        justification="独立只读 merge Reviewer 已 PASS；请求浏览器人工批准 Host 签发验证凭证。",
        session_id=owner, kind="verify_receipt", origin_goal_id=goal,
        extra={"host_lane_id": lane_id, "host_base_sha": base, "host_head_sha": head,
               "host_child_id": child, "host_review_sha256": review_sha,
               "host_scope": "local_merge", "host_reviewer_model": "glm/glm-5.3-flash",
               "host_review_expires_at": "", "host_approval_created_at": "",
               "host_approval_expires_at": "", "host_plan_id": "", "host_plan_mode": ""},
    )
    if managed == "1":
        assert store.register_managed_wait(rec["id"])
finally:
    current_workspace_root.reset(ws_token)
    current_session_id.reset(sid_token)
disk = next(r for r in json.loads((Path(audit) / "escalation_requests.json").read_text(encoding="utf-8"))
            if r["id"] == rec["id"])
print(json.dumps({"id": rec["id"], "source_sha": witness_record_digest(disk)}))
'''


def _git(repo: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()


@pytest.fixture
def env(tmp_path: Path) -> dict:
    """真实仓库（main=base，候选分支=head）+ active Goal + 真实 Lane 账本（verifying）。"""
    tmp = tmp_path.resolve()
    repo = tmp / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Test")
    _git(repo, "config", "user.email", "test@example.invalid")
    (repo / "a.py").write_text("VALUE = 1\n", encoding="utf-8")
    _git(repo, "add", "a.py")
    _git(repo, "commit", "-qm", "base")
    base = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "-qb", BRANCH)
    (repo / "a.py").write_text("VALUE = 2\n", encoding="utf-8")
    _git(repo, "commit", "-qam", "candidate")
    head = _git(repo, "rev-parse", "HEAD")
    audit = tmp / "data" / "audit"
    goal = GoalStore(audit).create("origin objective for witness resume", OWNER)
    lanes = LaneStore(audit)
    lane = lanes.create(branch=BRANCH, worktree=str(repo), base_main_sha=base,
                        goal_id=goal.id, owner_session_id=OWNER, paths=["a.py"])
    row = lanes.update(lane.lane_id, expected_version=1, status="active")
    lanes.update(lane.lane_id, expected_version=row["version"], status="verifying", head_sha=head)
    return {
        "repo": repo, "audit": audit, "data_dir": tmp / "data",
        "base": base, "head": head, "lane_id": lane.lane_id,
        "goal_id": goal.id, "generation": goal.generation,
        "workspace": str(tmp),
        "store": EscalationStore(audit / "escalation_requests.json"),
    }


@pytest.fixture
def trust(tmp_path: Path, monkeypatch) -> dict:
    """临时信任根（目录/属主规则照生产，属主经 monkeypatch 指向当前用户）。"""
    root = tmp_path.resolve() / "host"
    trust_dir, receipts = root / "trust", root / "receipts"
    trust_dir.mkdir(parents=True)
    receipts.mkdir()
    monkeypatch.setattr(module, "WITNESS_TRUST_ROOT", root)
    monkeypatch.setattr(module, "WITNESS_RECEIPTS_UID", os.geteuid())
    monkeypatch.setattr(module, "WITNESS_TRUST_UID", os.geteuid())
    key = Ed25519PrivateKey.generate()
    public = key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    (trust_dir / "host-ed25519.pub.pem").write_bytes(public)

    def sign(payload: dict, *, name: str) -> Path:
        doc = {
            "key_id": hashlib.sha256(public).hexdigest()[:16], "payload": payload,
            "signature_ed25519": base64.b64encode(
                key.sign(module.witness_canonical(payload))).decode(),
        }
        path = receipts / name
        path.write_text(json.dumps(doc), encoding="utf-8")
        return path

    return {"root": root, "receipts": receipts, "public": public, "sign": sign}


def _foreign_card(env: dict, *, managed: bool = True) -> dict:
    script = env["audit"].parent / "originator_resume.py"
    script.write_text(_ORIGINATOR, encoding="utf-8")
    src_root = Path(module.__file__).resolve().parents[2]
    child_env = {**os.environ, "PYTHONPATH": str(src_root), "PYTHONDONTWRITEBYTECODE": "1"}
    review_sha = hashlib.sha256(os.urandom(32)).hexdigest()
    done = subprocess.run(
        [sys.executable, str(script), str(env["audit"]), env["lane_id"], env["base"],
         env["head"], CHILD, review_sha, OWNER, env["goal_id"], env["generation"],
         env["workspace"], "1" if managed else "0"],
        env=child_env, capture_output=True, text=True, timeout=120, check=True,
    )
    return json.loads(done.stdout.strip().splitlines()[-1])


def _envelope(env: dict, trust: dict, source: dict) -> str:
    request = env["store"].witness_resume_request(source["id"])
    assert request["source_record_sha256"] == source["source_sha"]
    now = time.time()
    payload = {
        "type": request["type"], "repo": request["repo"],
        **{key: request[key] for key in _BINDING},
        "target_process_nonce": request["target_process_nonce"],
        "checked_at": now, "expires_at": now + 600,
    }
    trust["sign"](payload, name=request["envelope_name"])
    return request["envelope_name"]


def _issue_receipt(env: dict, card: dict, approver: str) -> str:
    request = card["host_request"]
    row = issue_verify_receipt(
        env["audit"] / "verify_receipts.jsonl",
        lane_id=request["host_lane_id"],
        base_sha=request["host_base_sha"],
        head_sha=request["host_head_sha"],
        scope=request["host_scope"],
        reviewer=request["host_reviewer_model"],
        evidence=(
            f"host-review:witness:{CHILD}:{request['host_review_sha256']}:"
            f"request:{card['id']}:approver:{approver}"
        ),
        ttl_s=3600,
    )
    return str(row["receipt_id"])


def _approve(store: EscalationStore, env: dict, card: dict) -> dict:
    approved, reason = store.decide(
        card["id"], "approved", channel="web_session", decided_by=APPROVER,
        expected_sha256=card["command_sha256"],
        issue_verify=lambda row: _issue_receipt(env, row, APPROVER),
    )
    assert reason == "" and approved is not None, reason
    assert approved["status"] == "approved"
    return approved


# ── 1. 继承绑定 ──────────────────────────────────────────────────────────────


def test_witness_card_inherits_source_managed_wait(env, trust):
    store = env["store"]
    source = _foreign_card(env)
    card = store.originate_witnessed_verify(
        source_rid=source["id"], witness_name=_envelope(env, trust, source),
    )
    assert card["request_kind"] == WITNESS_KIND and card["status"] == "pending"
    wait = card.get("managed_wait") or {}
    assert wait.get("goal_id") == env["goal_id"]
    assert wait.get("generation") == env["generation"]
    assert wait.get("workspace") == env["workspace"]
    # origin_workspace 对齐到绑定 workspace（approval_resume_active 的逐项相等前提）
    assert card["origin_workspace"] == env["workspace"]
    assert card["session_id"] == OWNER and card["origin_goal_id"] == env["goal_id"]


# ── 2. 不继承（fail-closed）───────────────────────────────────────────────────


def test_witness_card_without_source_managed_wait_gets_no_binding(env, trust):
    store = env["store"]
    source = _foreign_card(env, managed=False)
    card = store.originate_witnessed_verify(
        source_rid=source["id"], witness_name=_envelope(env, trust, source),
    )
    assert not card.get("managed_wait")
    assert card["origin_workspace"] == str(env["repo"])  # 原行为：worktree 事实
    _approve(store, env, card)
    assert approval_resume_active(store.get(card["id"]), audit_dir=env["audit"]) is False


def test_witness_card_refuses_inconsistent_source_managed_wait(env, trust):
    store = env["store"]
    source = _foreign_card(env)
    path = env["audit"] / "escalation_requests.json"
    rows = json.loads(path.read_text(encoding="utf-8"))
    for row in rows:
        if row["id"] == source["id"]:
            row["managed_wait"]["goal_id"] = "GOAL-someone-else"
    path.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    tampered = next(row for row in rows if row["id"] == source["id"])
    rebuilt = {"id": source["id"], "source_sha": witness_record_digest(tampered)}
    card = store.originate_witnessed_verify(
        source_rid=source["id"], witness_name=_envelope(env, trust, rebuilt),
    )
    assert not card.get("managed_wait")
    _approve(store, env, card)
    assert approval_resume_active(store.get(card["id"]), audit_dir=env["audit"]) is False


# ── 3. 批准后自动接续（WITNESS_KIND + managed_wait）───────────────────────────


def test_approved_witness_card_resumes_owner_via_managed_wait(env, trust):
    store = env["store"]
    source = _foreign_card(env)
    card = store.originate_witnessed_verify(
        source_rid=source["id"], witness_name=_envelope(env, trust, source),
    )
    approved = _approve(store, env, card)
    ref = f"{env['lane_id']}:{env['base'][:8]}"
    assert approved["verify_receipt_id"] == ref
    assert approval_resume_active(store.get(card["id"]), audit_dir=env["audit"]) is True

    queue = HumanTurnQueue(str(env["data_dir"]), workspace_scope=env["workspace"])
    assert resume_enqueue_once(
        store, queue, store.get(card["id"]), audit_dir=str(env["audit"]),
    ) == "enqueued"
    items = [it for it in queue.snapshot_items() if it.get("origin") == "escalation_resume"]
    assert len(items) == 1
    assert items[0]["origin_operation_id"] == card["id"]
    assert items[0]["session_id"] == OWNER
    assert "不含执行授权" in items[0]["message"]
    # 幂等：同一 request id 不重复入队
    assert resume_enqueue_once(
        store, queue, store.get(card["id"]), audit_dir=str(env["audit"]),
    ) == "duplicate"
