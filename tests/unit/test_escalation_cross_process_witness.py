"""跨进程 verify-receipt 审批：Web 可信发起新卡（见证桥）的真实双进程正反例。

来源卡由**另一个真实 OS 进程**（独立随机的进程签名密钥）写入同一审批账本，本测试
进程扮演 Web 审批进程。信封用测试 Ed25519 密钥在临时信任根签发（属主校验经
monkeypatch 指向当前用户；生产为 root/见证用户）。

RULE-AI-35：每条拒绝路径都是一次「应拦输入」实测——拒绝必须零副作用（审批账本
字节不变），旧的外进程卡拒绝逻辑原样保留（不放宽旧卡验签）。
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
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from llm_loop.introspection.lane import LaneStore
from llm_loop.tools import escalation as module
from llm_loop.tools.escalation import (
    WITNESS_KIND,
    EscalationStore,
    WitnessError,
    _effective_status,
    blocking_review_obligations,
    witness_candidate_facts,
    witness_envelope_name,
)

OWNER = "session-cli-owner-00000001"
GOAL = "GOAL-test-cross-process-witness"
MODEL = "glm/glm-5.3-flash"
BRANCH = "fix/candidate-witness"
CHILD = "subagent_22428ddb602f"
APPROVER = "web:session:abcdef12"
_BINDING = (
    "lane_id", "base_sha", "head_sha", "branch", "worktree", "child_id", "review_sha256",
    "reviewer_model", "owner_session_id", "goal_id", "scope", "source_request_id",
    "source_record_sha256", "frozen_diff_sha256",
)

# 来源卡由子进程创建：它与本测试进程的 _STATE_SIGNING_KEY 必然不同（真实跨进程）。
_ORIGINATOR = '''
import hashlib, json, sys
from pathlib import Path
from llm_loop.tools.escalation import EscalationStore, witness_record_digest, _STATE_SIGNING_KEY

audit, lane_id, base, head, child, review_sha, owner, goal, scope = sys.argv[1:10]
store = EscalationStore(Path(audit) / "escalation_requests.json")
command = (f"[host-verify-receipt] lane={lane_id} base={base} head={head} child={child} "
           f"review_sha256={review_sha} scope={scope}")
rec = store.create(
    tool_name="verify_receipt_issue", command=command,
    justification="独立只读 merge Reviewer 已 PASS；请求浏览器人工批准 Host 签发验证凭证。",
    session_id=owner, kind="verify_receipt", origin_goal_id=goal,
    extra={"host_lane_id": lane_id, "host_base_sha": base, "host_head_sha": head,
           "host_child_id": child, "host_review_sha256": review_sha, "host_scope": scope,
           "host_reviewer_model": "glm/glm-5.3-flash", "host_review_expires_at": "",
           "host_approval_created_at": "", "host_approval_expires_at": "",
           "host_plan_id": "", "host_plan_mode": ""},
)
disk = next(r for r in json.loads((Path(audit) / "escalation_requests.json").read_text(encoding="utf-8"))
            if r["id"] == rec["id"])
print(json.dumps({"id": rec["id"], "source_sha": witness_record_digest(disk),
                  "key": hashlib.sha256(_STATE_SIGNING_KEY).hexdigest()[:16]}))
'''


def _git(repo: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()


def _state_bytes(env: dict) -> bytes:
    return (env["audit"] / "escalation_requests.json").read_bytes()


def _disk_record(env: dict, rid: str) -> dict:
    rows = json.loads((env["audit"] / "escalation_requests.json").read_text(encoding="utf-8"))
    return next(r for r in rows if r["id"] == rid)


def _witness_cards(store: EscalationStore) -> list[dict]:
    return [r for r in store._load() if r.get("request_kind") == WITNESS_KIND]


def _foreign_card(env: dict, *, scope: str = "local_merge", owner: str = OWNER, goal: str = GOAL) -> dict:
    """另一个真实 OS 进程写入来源卡；返回 (id, 磁盘摘要, 对方密钥指纹)。"""
    script = env["audit"].parent / "originator.py"
    script.write_text(_ORIGINATOR, encoding="utf-8")
    src_root = Path(module.__file__).resolve().parents[2]
    child_env = {**os.environ, "PYTHONPATH": str(src_root), "PYTHONDONTWRITEBYTECODE": "1"}
    review_sha = hashlib.sha256(os.urandom(32)).hexdigest()  # 非确定性：不固定伪造摘要字面量
    done = subprocess.run(
        [sys.executable, str(script), str(env["audit"]), env["lane_id"], env["base"],
         env["head"], CHILD, review_sha, owner, goal, scope],
        env=child_env, capture_output=True, text=True, timeout=120, check=True,
    )
    return json.loads(done.stdout.strip().splitlines()[-1])


def _payload(store: EscalationStore, source: dict, *, ttl: float = 600, **changes: object) -> tuple[dict, str]:
    request = store.witness_resume_request(source["id"])
    assert request["source_record_sha256"] == source["source_sha"]
    now = time.time()
    payload = {
        "type": request["type"], "repo": request["repo"],
        **{key: request[key] for key in _BINDING},
        "target_process_nonce": request["target_process_nonce"],
        "checked_at": now, "expires_at": now + ttl,
    }
    dropped = changes.pop("_drop", None)
    if dropped is not None:
        payload.pop(dropped)
    payload.update(changes)
    return payload, request["envelope_name"]


def _envelope(env: dict, trust: dict, source: dict, *, ttl: float = 600, **changes: object) -> str:
    """按「待见证请求」签发一份有效信封（changes 覆盖任意字段以构造反例）。"""
    payload, name = _payload(env["store"], source, ttl=ttl, **changes)
    trust["sign"](payload, name=name)
    return name


def _rejects(env: dict, source_id: str, name: str, code: str) -> None:
    before = _state_bytes(env)
    with pytest.raises(WitnessError) as info:
        env["store"].originate_witnessed_verify(source_rid=source_id, witness_name=name)
    assert info.value.reason_code == code
    assert _state_bytes(env) == before  # 拒绝零副作用
    assert not _witness_cards(env["store"])


@pytest.fixture
def env(tmp_path: Path) -> dict:
    """真实仓库（main=base，候选分支=head）+ 真实 Lane 账本（verifying，绑定 owner/goal）。"""
    repo = tmp_path.resolve() / "repo"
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
    audit = tmp_path.resolve() / "data" / "audit"
    lanes = LaneStore(audit)
    lane = lanes.create(branch=BRANCH, worktree=str(repo), base_main_sha=base,
                        goal_id=GOAL, owner_session_id=OWNER, paths=["a.py"])
    row = lanes.update(lane.lane_id, expected_version=1, status="active")
    lanes.update(lane.lane_id, expected_version=row["version"], status="verifying", head_sha=head)
    return {"repo": repo, "audit": audit, "base": base, "head": head, "lane_id": lane.lane_id,
            "store": EscalationStore(audit / "escalation_requests.json")}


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

    def sign(payload: dict, *, name: str, signer: Ed25519PrivateKey = key,
             key_id: str = "", tamper=None) -> Path:
        doc = {
            "key_id": key_id or hashlib.sha256(public).hexdigest()[:16], "payload": payload,
            "signature_ed25519": base64.b64encode(signer.sign(module.witness_canonical(payload))).decode(),
        }
        if tamper is not None:
            doc = tamper(doc)
        path = receipts / name
        path.write_text(json.dumps(doc), encoding="utf-8")
        return path

    return {"root": root, "receipts": receipts, "public": public, "sign": sign}


# ── 正例：真实双进程 + 有效见证 → 新卡由本进程签发并经人工批准签发凭证 ──────────


def test_real_cross_process_source_stays_rejected_and_witness_card_is_issued(env, trust):
    store, source = env["store"], _foreign_card(env)
    # 屏障原样保留：外进程卡不可批、不进待审队列；对方签名密钥确实不同于本进程。
    foreign = store.get(source["id"])
    assert foreign["_sig_unverified"] is True and foreign["status"] == "pending"
    assert hashlib.sha256(module._STATE_SIGNING_KEY).hexdigest()[:16] != source["key"]
    decided, reason = store.decide(source["id"], "approved", channel="web_session", decided_by=APPROVER)
    assert decided is None and "其他进程签名" in reason
    assert source["id"] not in {r["id"] for r in store.list(status="pending")}
    source_before = _disk_record(env, source["id"])

    name = _envelope(env, trust, source)
    card = store.originate_witnessed_verify(source_rid=source["id"], witness_name=name)
    assert card["request_kind"] == WITNESS_KIND and card["requested_by"] == "web_host_witness"
    assert card["status"] == "pending" and "token" not in card
    # owner 边界：新卡归属原 owner 会话与原 Goal，不是发起方自报的身份。
    assert card["session_id"] == OWNER and card["origin_goal_id"] == GOAL
    assert card["origin_workspace"] == str(env["repo"])
    assert card["command"] == foreign["command"] and card["command_sha256"] == foreign["command_sha256"]
    assert "【Web 宿主见证再发起】" in card["justification"]
    assert not store.get(card["id"]).get("_sig_unverified")  # 本进程签名，面板可审
    assert {r["id"] for r in store.list(status="pending")} == {card["id"]}
    assert store.pending_count() == 1
    # 旧卡磁盘字节原样保留（不改签名、不丢弃、不混入派生字段）。
    assert _disk_record(env, source["id"]) == source_before
    assert store.get(source["id"])["_sig_unverified"] is True

    seen: list[dict] = []
    approved, reason = store.decide(
        card["id"], "approved", channel="web_session", decided_by=APPROVER,
        expected_sha256=card["command_sha256"],
        issue_verify=lambda row: seen.append(row) or "lane-x:abcdef01",
    )
    assert reason == "" and approved is not None
    assert approved["status"] == "approved" and "token" not in approved
    assert approved["verify_receipt_id"] == "lane-x:abcdef01"
    assert seen[0]["host_witness"]["source_request_id"] == source["id"]
    assert seen[0]["host_request"]["host_child_id"] == CHILD
    assert _effective_status(store.get(card["id"])) == "approved"
    again, reason = store.decide(card["id"], "approved", channel="web_session", decided_by=APPROVER)
    assert again is None and "仅 pending" in reason
    events = [json.loads(line) for line in
              (env["audit"] / "escalation_log.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [e for e in events if e["event"] == "request_originated" and e["id"] == card["id"]]
    assert [e for e in events if e["event"] == "decided" and e["id"] == card["id"]
            and e.get("via") == "web_host_witness"]


def test_witness_card_requires_human_browser_session_and_host_issuer(env, trust):
    store, source = env["store"], _foreign_card(env)
    card = store.originate_witnessed_verify(
        source_rid=source["id"], witness_name=_envelope(env, trust, source))
    never = lambda row: pytest.fail("签发回调不得被调用")  # noqa: E731
    # Bearer/自动化通道不得批准（与 host_grant、verify_receipt 同等人类因子要求）。
    decided, reason = store.decide(card["id"], "approved", channel="bearer_api_key", issue_verify=never)
    assert decided is None and reason == "human_auth_required"
    decided, reason = store.decide(card["id"], "approved", channel="loopback_unauthenticated",
                                   decided_by="web:loopback", issue_verify=never)
    assert decided is None and reason == "human_auth_required"
    # 没有 Host 签发回调（例如 Web 路由尚未接线）→ 保持待审、绝不铸通用令牌。
    decided, reason = store.decide(card["id"], "approved", channel="web_session", decided_by=APPROVER)
    assert decided is None and reason == "verify_receipt_requires_host_issuer"
    pending = store.get(card["id"])
    assert pending["status"] == "pending" and pending["token"] == ""
    # 通用 create() 不能伪造见证卡。
    with pytest.raises(ValueError, match="unknown escalation kind"):
        store.create(tool_name="verify_receipt_issue", command="x", justification="j" * 20, kind=WITNESS_KIND)
    # 通用令牌通道对见证卡恒不可用。
    used, reason = store.consume("", "execute_command", "x")
    assert used is None and "令牌不存在" in reason


# ── 反例：信封任一绑定被改/缺失/越界 → 拒绝且零副作用（RULE-AI-35 应拦实测）──────


@pytest.mark.parametrize(
    "changes, code",
    [
        ({"head_sha": "0" * 40}, "witness_binding_mismatch"),
        ({"base_sha": "0" * 40}, "witness_binding_mismatch"),
        ({"child_id": "subagent_other"}, "witness_binding_mismatch"),
        ({"review_sha256": "f" * 64}, "witness_binding_mismatch"),
        ({"reviewer_model": "other/model"}, "witness_binding_mismatch"),
        ({"owner_session_id": "session-attacker"}, "witness_binding_mismatch"),
        ({"goal_id": "GOAL-other"}, "witness_binding_mismatch"),
        ({"source_record_sha256": "a" * 64}, "witness_binding_mismatch"),
        ({"source_request_id": "ESC-other"}, "witness_binding_mismatch"),
        ({"frozen_diff_sha256": "b" * 64}, "witness_binding_mismatch"),
        ({"worktree": "/tmp/elsewhere"}, "witness_binding_mismatch"),
        ({"branch": "fix/other"}, "witness_binding_mismatch"),
        ({"scope": "merge"}, "witness_binding_mismatch"),
        ({"target_process_nonce": "0" * 32}, "witness_process_mismatch"),
        ({"type": "lfl-review-execution-resume-v1"}, "witness_binding_invalid"),
        ({"repo": "other/repo"}, "witness_binding_invalid"),
        ({"extra_key": 1}, "witness_binding_invalid"),
        ({"_drop": "branch"}, "witness_binding_invalid"),
    ],
)
def test_envelope_tamper_or_rebinding_is_rejected_without_side_effect(env, trust, changes, code):
    source = _foreign_card(env)
    name = _envelope(env, trust, source, **changes)
    _rejects(env, source["id"], name, code)
    # 旧卡本身仍然不可批（未放宽）。
    assert env["store"].get(source["id"])["_sig_unverified"] is True


def test_envelope_signature_and_trust_root_negatives(env, trust):
    store, source = env["store"], _foreign_card(env)
    payload, name = _payload(store, source)
    path = trust["receipts"] / name
    trust["sign"](payload, name=name, signer=Ed25519PrivateKey.generate())  # 非信任密钥
    _rejects(env, source["id"], name, "witness_signature_invalid")
    trust["sign"](payload, name=name, key_id="0" * 16)  # key_id 与信任根公钥不符
    _rejects(env, source["id"], name, "witness_envelope_invalid")
    trust["sign"](payload, name=name,  # 签名后被改写载荷
                  tamper=lambda d: {**d, "payload": {**d["payload"], "head_sha": "0" * 40}})
    _rejects(env, source["id"], name, "witness_signature_invalid")
    trust["sign"](payload, name=name,  # 签名长度非法
                  tamper=lambda d: {**d, "signature_ed25519": base64.b64encode(b"\x01" * 63).decode()})
    _rejects(env, source["id"], name, "witness_signature_invalid")
    path.write_text(json.dumps({"key_id": "x", "payload": {}}), encoding="utf-8")  # 非信封结构
    _rejects(env, source["id"], name, "witness_envelope_invalid")
    path.write_bytes(b"x" * (module.WITNESS_MAX_BYTES + 1))  # 超大小上限
    _rejects(env, source["id"], name, "witness_file_untrusted")  # 文件级大小上限先于信封解析
    path.unlink()
    path.symlink_to(trust["root"] / "trust" / "host-ed25519.pub.pem")  # 符号链接
    _rejects(env, source["id"], name, "witness_store_unavailable")
    path.unlink()
    trust["sign"](payload, name=name)
    os.link(path, trust["receipts"] / "hardlink.json")  # 硬链接（可被别名改写）
    try:
        _rejects(env, source["id"], name, "witness_file_untrusted")
    finally:
        (trust["receipts"] / "hardlink").with_suffix(".json").unlink()
    path.chmod(0o660)  # 组可写
    _rejects(env, source["id"], name, "witness_file_untrusted")
    path.chmod(0o600)
    for bad in ("../trust/host-ed25519.pub.pem", "/etc/passwd", "review-execution-resume-x.json",
                name + "/x", "", "verify-receipt-resume-zzzz.json"):
        _rejects(env, source["id"], bad, "witness_name_invalid")


def test_trust_root_ownership_is_enforced(env, trust, monkeypatch):
    source = _foreign_card(env)
    name = _envelope(env, trust, source)
    uid = os.geteuid()
    for attr in ("WITNESS_RECEIPTS_UID", "WITNESS_TRUST_UID"):
        monkeypatch.setattr(module, attr, uid)
    monkeypatch.setattr(module, "WITNESS_RECEIPTS_UID", uid + 1)  # receipts/ 属主不符
    _rejects(env, source["id"], name, "witness_trust_root_untrusted")
    monkeypatch.setattr(module, "WITNESS_RECEIPTS_UID", uid)
    monkeypatch.setattr(module, "WITNESS_TRUST_UID", uid + 1)  # 公钥属主不符
    _rejects(env, source["id"], name, "witness_trust_root_untrusted")
    monkeypatch.setattr(module, "WITNESS_TRUST_UID", uid)
    receipts = trust["receipts"]
    (receipts / "nested").mkdir()
    monkeypatch.setattr(module, "WITNESS_TRUST_ROOT", receipts / "nested")  # 缺 trust/ 的假根
    _rejects(env, source["id"], name, "witness_store_unavailable")


@pytest.mark.parametrize(
    "checked, expiry, code",
    [
        (lambda now: now - 950, lambda now: now - 1, "witness_expired_or_not_yet_valid"),
        (lambda now: now + 50, lambda now: now + 600, "witness_expired_or_not_yet_valid"),
        (lambda now: now, lambda now: now + 901, "witness_expired_or_not_yet_valid"),
        (lambda now: True, lambda now: now + 600, "witness_expired_or_not_yet_valid"),
        (lambda now: now, lambda now: now, "witness_expired_or_not_yet_valid"),
    ],
)
def test_envelope_time_window_is_bounded(env, trust, checked, expiry, code):
    source = _foreign_card(env)
    now = time.time()
    name = _envelope(env, trust, source, checked_at=checked(now), expires_at=expiry(now))
    _rejects(env, source["id"], name, code)


def test_envelope_binds_this_approval_process(env, trust, monkeypatch):
    source = _foreign_card(env)
    name = _envelope(env, trust, source)
    monkeypatch.setattr(module, "_WITNESS_PROCESS_STARTED_AT", time.time() + 5)  # 进程更换/更早签发
    try:
        _rejects(env, source["id"], name, "witness_expired_or_not_yet_valid")
    finally:
        monkeypatch.undo()
    # 信封文件名本身绑定目标进程 nonce：别的进程连这份信封都寻址不到。
    monkeypatch.setattr(module, "_WITNESS_PROCESS_NONCE", "f" * 32)
    _rejects(env, source["id"], name, "witness_store_unavailable")


# ── 反例：重放、owner 边界、Lane/git 漂移、R6 义务、发起后漂移 ────────────────────


def _approve_fails(env: dict, card_id: str, code: str) -> dict:
    """批准时复核失败 → 终态 failed、原因可见、未签发任何凭证（既有 verify_receipt 语义）。"""
    decided, reason = env["store"].decide(
        card_id, "approved", channel="web_session", decided_by=APPROVER,
        issue_verify=lambda row: pytest.fail("复核失败时不得签发"),
    )
    assert decided is None and reason == f"host_verify_issue_failed: {code}", reason
    failed = env["store"].get(card_id)
    assert failed["status"] == "failed" and failed["last_issue_error"] == code
    assert failed["token"] == "" and not failed.get("verify_receipt_id")
    assert card_id not in {r["id"] for r in env["store"].list(status="pending")}
    return failed


def _ledger(env: dict, *rows: dict) -> None:
    (env["audit"] / "review_obligations.jsonl").write_text(
        "".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


def test_one_envelope_claims_at_most_one_card(env, trust):
    store, source = env["store"], _foreign_card(env)
    name = _envelope(env, trust, source)
    first = store.originate_witnessed_verify(source_rid=source["id"], witness_name=name)
    again = store.originate_witnessed_verify(source_rid=source["id"], witness_name=name)
    assert again["id"] == first["id"] and len(_witness_cards(store)) == 1
    decided, _ = store.decide(first["id"], "denied", channel="web_session", decided_by=APPROVER, note="no")
    assert decided["status"] == "denied"
    with pytest.raises(WitnessError) as info:
        store.originate_witnessed_verify(source_rid=source["id"], witness_name=name)
    assert info.value.reason_code == "witness_already_claimed"
    assert len(_witness_cards(store)) == 1


def test_owner_boundary_non_owner_cannot_impersonate(env, trust):
    store = env["store"]
    request = store.witness_resume_request(_foreign_card(env)["id"])
    # ① 非 owner 会话（另一进程）对同一 lane 发起的卡：拿不到待见证请求。
    impostor = _foreign_card(env, owner="session-non-owner")
    with pytest.raises(WitnessError) as info:
        store.witness_resume_request(impostor["id"])
    assert info.value.reason_code == "lane_owner_or_identity_mismatch"
    # ② 即便见证人对「非 owner 来源」签了名，owner 边界仍在 Lane 账本处拒绝。
    now = time.time()
    payload = {
        "type": request["type"], "repo": request["repo"],
        **{key: request[key] for key in _BINDING},
        "owner_session_id": "session-non-owner", "source_request_id": impostor["id"],
        "source_record_sha256": impostor["source_sha"],
        "target_process_nonce": request["target_process_nonce"],
        "checked_at": now, "expires_at": now + 600,
    }
    name = witness_envelope_name(impostor["source_sha"], request["target_process_nonce"])
    trust["sign"](payload, name=name)
    _rejects(env, impostor["id"], name, "lane_owner_or_identity_mismatch")
    # ③ 同进程签名的卡、不存在的卡、非本地合并范围都不是合法来源。
    local = store.create(
        tool_name="verify_receipt_issue", command="[host-verify-receipt] local", justification="j" * 20,
        session_id=OWNER, kind="verify_receipt",
        extra={"host_lane_id": env["lane_id"], "host_base_sha": env["base"], "host_head_sha": env["head"],
               "host_child_id": CHILD, "host_review_sha256": "c" * 64, "host_scope": "local_merge",
               "host_reviewer_model": MODEL},
    )
    _rejects(env, local["id"], name, "source_not_foreign_signed")
    _rejects(env, "ESC-20261207-missing", name, "source_request_not_found")
    publish = _foreign_card(env, scope="merge")  # 发布资格不在见证覆盖内
    with pytest.raises(WitnessError) as info:
        store.witness_resume_request(publish["id"])
    assert info.value.reason_code == "source_scope_not_local_merge"
    # ④ Lane 账本身份/状态与来源卡不一致。
    lanes = LaneStore(env["audit"])

    def relane(**fields: object) -> dict:
        row = lanes.get(env["lane_id"])
        return lanes.update(env["lane_id"], expected_version=row["version"], **fields)

    assert store.witness_resume_request(request["source_request_id"])["lane_id"] == env["lane_id"]
    relane(head_sha="0" * 40)
    with pytest.raises(WitnessError) as info:
        store.witness_resume_request(request["source_request_id"])
    assert info.value.reason_code == "lane_owner_or_identity_mismatch"
    relane(head_sha=env["head"])
    row = lanes.get(env["lane_id"])
    lanes.close(env["lane_id"], expected_version=row["version"], status="closed", reason="test")
    with pytest.raises(WitnessError) as info:
        store.witness_resume_request(request["source_request_id"])
    assert info.value.reason_code == "lane_owner_or_identity_mismatch"


@pytest.mark.parametrize("field", ["command", "command_len"])
def test_source_display_text_inconsistent_with_its_digest_is_rejected(env, trust, field):
    """来源卡展示文本与自带摘要/长度不自洽（账本可被改写）→ 拿不到待见证请求；
    即便见证人对改写前的来源签了有效信封，也无法据此发起（新卡不照抄失真的展示）。"""
    store, source = env["store"], _foreign_card(env)
    name = _envelope(env, trust, source)
    path = env["audit"] / "escalation_requests.json"
    rows = json.loads(path.read_text(encoding="utf-8"))
    row = next(r for r in rows if r["id"] == source["id"])
    if field == "command":
        row["command"] = row["command"].replace(f"head={env['head']}", f"head={'0' * 40}")
    else:
        row["command_len"] = int(row["command_len"]) + 1
    path.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    assert store.get(source["id"])["_sig_unverified"] is True  # 仍是他进程签名卡
    with pytest.raises(WitnessError) as info:
        store.witness_resume_request(source["id"])
    assert info.value.reason_code == "source_command_binding_invalid"
    _rejects(env, source["id"], name, "source_command_binding_invalid")


def test_live_git_drift_blocks_originating_and_approval(env, trust):
    store, source, repo = env["store"], _foreign_card(env), env["repo"]

    def resume_code() -> str:
        try:
            store.witness_resume_request(source["id"])
            return ""
        except WitnessError as exc:
            return exc.reason_code

    assert resume_code() == ""
    # 发起后工作树变脏 → 批准时复核失败、落终态 failed、未签发。
    card = store.originate_witnessed_verify(
        source_rid=source["id"], witness_name=_envelope(env, trust, source))
    (repo / "dirty.txt").write_text("x", encoding="utf-8")
    _approve_fails(env, card["id"], "lane_worktree_dirty")
    (repo / "dirty.txt").unlink()
    assert resume_code() == ""
    (repo / "a.py").write_text("VALUE = 3\n", encoding="utf-8")  # 分支前进
    _git(repo, "commit", "-qam", "drift")
    assert resume_code() == "lane_head_drift"
    _git(repo, "reset", "-q", "--hard", env["head"])
    _git(repo, "checkout", "-q", "--detach", env["head"])  # 分支引用指向别处
    _git(repo, "branch", "-f", BRANCH, env["base"])
    assert resume_code() == "lane_branch_drift"
    _git(repo, "branch", "-f", BRANCH, env["head"])
    _git(repo, "checkout", "-q", BRANCH)
    _git(repo, "checkout", "-q", "main")  # main 前进 → base 过期
    (repo / "b.py").write_text("x\n", encoding="utf-8")
    _git(repo, "add", "b.py")
    _git(repo, "commit", "-qm", "main moves")
    _git(repo, "checkout", "-q", BRANCH)
    assert resume_code() == "lane_base_stale"
    assert not _witness_cards(store) or all(c["status"] == "failed" for c in _witness_cards(store))


@pytest.mark.parametrize(
    "state", ["revise_or_fail", "in_flight", "unknown_after_restart", "unavailable"],
)
def test_blocking_review_obligation_rejects_originating_and_approval(env, trust, state):
    store, source = env["store"], _foreign_card(env)
    row = {"child_id": "subagent_3261a1082293", "lane_id": env["lane_id"],
           "base": env["base"], "head": env["head"], "state": state}
    _ledger(env, row)
    args = {"lane_id": env["lane_id"], "base": env["base"], "head": env["head"]}
    assert [r["child_id"] for r in blocking_review_obligations(env["audit"], **args)] == [row["child_id"]]
    name = _envelope(env, trust, source)
    _rejects(env, source["id"], name, "independent_review_obligation_unsettled")
    # 义务按现行规则处理完毕（同一 child 末行胜出）后才可发起。
    _ledger(env, row, {**row, "state": "pass"})
    card = store.originate_witnessed_verify(source_rid=source["id"], witness_name=name)
    # 发起后出现新的阻断义务 → 批准落终态 failed、不签发。
    _ledger(env, row, {**row, "state": "pass"},
            {**row, "child_id": "subagent_883c9dedbd81", "state": "in_flight"})
    _approve_fails(env, card["id"], "independent_review_obligation_unsettled")


def test_later_pass_does_not_clear_earlier_block_on_same_candidate(env, trust):
    store, source = env["store"], _foreign_card(env)
    block = {"child_id": "subagent_3261a1082293", "lane_id": env["lane_id"],
             "base": env["base"], "head": env["head"], "state": "revise_or_fail"}
    later_pass = {**block, "child_id": CHILD, "state": "pass"}
    _ledger(env, block, later_pass)  # 真实事故形态：前一 reviewer BLOCK，后一 reviewer PASS
    _rejects(env, source["id"], _envelope(env, trust, source), "independent_review_obligation_unsettled")
    # 其他候选（不同 head）的阻断义务不误伤本候选；仅有 PASS 不阻断。
    _ledger(env, {**block, "head": "0" * 40}, later_pass)
    card = store.originate_witnessed_verify(
        source_rid=source["id"], witness_name=_envelope(env, trust, source))
    assert card["request_kind"] == WITNESS_KIND


@pytest.mark.parametrize("state", ["in_flight", "unknown_after_restart", "unavailable"])
def test_later_pass_of_source_child_settles_stale_non_conclusion_obligation(env, trust, state):
    """应放：进程重启遗留的非结论性阻断义务（in_flight/unknown_after_restart/unavailable）
    由来源 child 的严格更晚 PASS 行结清，见证桥恢复发起。"""
    store, source = env["store"], _foreign_card(env)
    old = {"child_id": "subagent-stale-old", "lane_id": env["lane_id"], "base": env["base"],
           "head": env["head"], "state": state,
           "recorded_at": "2026-12-20T21:44:22+08:00"}
    passed = {**old, "child_id": CHILD, "state": "pass",
              "recorded_at": "2026-12-20T22:26:59+08:00"}
    _ledger(env, old, passed)
    args = {"lane_id": env["lane_id"], "base": env["base"], "head": env["head"]}
    assert blocking_review_obligations(env["audit"], **args, pass_child_id=CHILD) == []
    # 缺省 pass_child_id = 不应用结清（最严格口径），既有调用方行为不变。
    assert [r["child_id"] for r in blocking_review_obligations(env["audit"], **args)] == [
        old["child_id"],
    ]
    card = store.originate_witnessed_verify(
        source_rid=source["id"], witness_name=_envelope(env, trust, source))
    assert card["request_kind"] == WITNESS_KIND and card["status"] == "pending"


@pytest.mark.parametrize("block_at, pass_at", [
    ("2026-12-20T21:44:22+08:00", "2026-12-20T21:44:22+08:00"),  # 同秒并列
    ("2026-12-20T21:44:22+08:00", "2026-12-20T21:44:21+08:00"),  # PASS 更早
    ("2026-12-20T21:44:22+08:00", None),                          # PASS 缺时间戳
    (None, "2026-12-20T22:26:59+08:00"),                          # 旧义务缺时间戳
])
def test_later_pass_settlement_requires_strictly_later_timestamps(env, block_at, pass_at):
    """应拦：无法证明「严格更晚」时维持阻断（fail-closed）。"""
    old = {"child_id": "subagent-stale-old", "lane_id": env["lane_id"], "base": env["base"],
           "head": env["head"], "state": "in_flight"}
    passed = {"child_id": CHILD, "lane_id": env["lane_id"], "base": env["base"],
              "head": env["head"], "state": "pass"}
    if block_at is not None:
        old["recorded_at"] = block_at
    if pass_at is not None:
        passed["recorded_at"] = pass_at
    _ledger(env, old, passed)
    rows = blocking_review_obligations(
        env["audit"], lane_id=env["lane_id"], base=env["base"], head=env["head"],
        pass_child_id=CHILD,
    )
    assert [r["child_id"] for r in rows] == [old["child_id"]]


def test_later_pass_does_not_settle_revise_or_newer_non_conclusion(env):
    """应拦：负面结论（REVISE）不被 PASS 覆盖；PASS 之后更晚的非 PASS 行同样阻断。"""
    args = {"lane_id": env["lane_id"], "base": env["base"], "head": env["head"]}
    old_revise = {"child_id": "subagent-old-revise", "state": "revise_or_fail",
                  "lane_id": env["lane_id"], "base": env["base"], "head": env["head"],
                  "recorded_at": "2026-12-20T21:44:22+08:00"}
    passed = {"child_id": CHILD, "state": "pass",
              "lane_id": env["lane_id"], "base": env["base"], "head": env["head"],
              "recorded_at": "2026-12-20T22:26:59+08:00"}
    _ledger(env, old_revise, passed)
    rows = blocking_review_obligations(env["audit"], **args, pass_child_id=CHILD)
    assert [r["child_id"] for r in rows] == ["subagent-old-revise"]
    stale = {"child_id": "subagent-stale-old", "state": "in_flight",
             "lane_id": env["lane_id"], "base": env["base"], "head": env["head"],
             "recorded_at": "2026-12-20T21:44:22+08:00"}
    later = {"child_id": "subagent-after-pass", "state": "in_flight",
             "lane_id": env["lane_id"], "base": env["base"], "head": env["head"],
             "recorded_at": "2026-12-20T22:40:00+08:00"}
    _ledger(env, stale, passed, later)
    rows = blocking_review_obligations(env["audit"], **args, pass_child_id=CHILD)
    assert {r["child_id"] for r in rows} == {"subagent-stale-old", "subagent-after-pass"}


def test_unreadable_obligation_ledger_fails_closed(env, trust):
    store, source = env["store"], _foreign_card(env)
    name = _envelope(env, trust, source)
    ledger = env["audit"] / "review_obligations.jsonl"
    ledger.write_text('{"child_id": "x", \n', encoding="utf-8")  # 撕裂行
    _rejects(env, source["id"], name, "obligation_ledger_corrupt")
    ledger.unlink()
    ledger.symlink_to(env["audit"] / "escalation_requests.json")
    _rejects(env, source["id"], name, "obligation_ledger_untrusted")
    ledger.unlink()
    ledger.write_text("{}\n", encoding="utf-8")
    ledger.chmod(0o000)
    try:
        _rejects(env, source["id"], name, "obligation_ledger_unavailable")
    finally:
        ledger.chmod(0o600)
    ledger.unlink()  # 从未有审查义务：不构成阻断，信封绑定仍是硬门
    assert store.originate_witnessed_verify(source_rid=source["id"], witness_name=name)["status"] == "pending"


def test_drift_between_origination_and_approval_fails_closed(env, trust, monkeypatch):
    store, source, real = env["store"], _foreign_card(env), time.time()
    real_time, real_nonce = module.time, module._WITNESS_PROCESS_NONCE
    card = store.originate_witnessed_verify(
        source_rid=source["id"], witness_name=_envelope(env, trust, source, ttl=30))
    monkeypatch.setattr(module, "time", SimpleNamespace(  # ① 批准时信封已过期
        time=lambda: real + 60, monotonic=time.monotonic, sleep=time.sleep))
    _approve_fails(env, card["id"], "witness_expired_or_not_yet_valid")
    monkeypatch.setattr(module, "time", real_time)
    name = _envelope(env, trust, source)
    card = store.originate_witnessed_verify(source_rid=source["id"], witness_name=name)
    _envelope(env, trust, source)  # ② 同名信封被另一份替换
    _approve_fails(env, card["id"], "witness_envelope_changed")
    card = store.originate_witnessed_verify(source_rid=source["id"], witness_name=name)
    (trust["receipts"] / name).unlink()  # ③ 信封被删除
    _approve_fails(env, card["id"], "witness_store_unavailable")
    name = _envelope(env, trust, source)
    card = store.originate_witnessed_verify(source_rid=source["id"], witness_name=name)
    state = env["audit"] / "escalation_requests.json"
    original = state.read_bytes()
    rows = json.loads(original)
    next(r for r in rows if r["id"] == source["id"])["justification"] += "（被改写）"
    state.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")  # ④ 来源卡被改写
    _approve_fails(env, card["id"], "source_request_changed")
    state.write_bytes(original)
    name = _envelope(env, trust, source)
    card = store.originate_witnessed_verify(source_rid=source["id"], witness_name=name)
    monkeypatch.setattr(module, "_WITNESS_PROCESS_NONCE", "0" * 32)  # ⑤ 审批进程已更换
    _approve_fails(env, card["id"], "witness_process_changed")
    monkeypatch.setattr(module, "_WITNESS_PROCESS_NONCE", real_nonce)
    # ⑥ Host 签发方自身的拒绝沿用既有终态语义（可见原因、未签发）。
    name = _envelope(env, trust, source)
    card = store.originate_witnessed_verify(source_rid=source["id"], witness_name=name)

    def refuse(row: dict) -> str:
        raise module.IssueVerifyError("review_model_policy_changed")

    decided, reason = store.decide(card["id"], "approved", channel="web_session",
                                   decided_by=APPROVER, issue_verify=refuse)
    assert decided is None and reason == "host_verify_issue_failed: review_model_policy_changed"
    assert store.get(card["id"])["status"] == "failed"


def test_witness_resume_request_is_unsigned_and_matches_independent_facts(env):
    store, source = env["store"], _foreign_card(env)
    request = store.witness_resume_request(source["id"])
    assert set(request) == {"type", "repo", "envelope_name", "note", "target_process_nonce", *_BINDING}
    assert not {"signature_ed25519", "key_id"} & set(request) and "未签名" in request["note"]
    assert module.WITNESS_NAME_RE.fullmatch(request["envelope_name"])
    assert request["envelope_name"] == witness_envelope_name(
        source["source_sha"], request["target_process_nonce"])
    # 冻结 diff 摘要与独立计算一致（口径：git diff 去首尾空白后的 UTF-8 文本）。
    diff = subprocess.check_output(
        ["git", "-C", str(env["repo"]), "diff", "--no-ext-diff", "--no-color", env["base"], env["head"]],
    ).decode("utf-8").strip()
    assert request["frozen_diff_sha256"] == hashlib.sha256(diff.encode("utf-8")).hexdigest()
    assert request["frozen_diff_sha256"] == witness_candidate_facts(
        str(env["repo"]), base=env["base"], head=env["head"], branch=BRANCH)
    assert request["owner_session_id"] == OWNER and request["goal_id"] == GOAL
    assert request["worktree"] == str(env["repo"]) and request["scope"] == "local_merge"
    assert request["child_id"] == CHILD and request["source_request_id"] == source["id"]


def test_state_and_audit_never_persist_secret_or_envelope_material(env, trust):
    store, source = env["store"], _foreign_card(env)
    card = store.originate_witnessed_verify(
        source_rid=source["id"], witness_name=_envelope(env, trust, source))
    store.decide(card["id"], "approved", channel="web_session", decided_by=APPROVER,
                 issue_verify=lambda row: "lane-x:abcdef01")
    audit = env["audit"]
    for path in (audit / "escalation_requests.json", audit / "escalation_log.jsonl"):
        text = path.read_text(encoding="utf-8")
        assert "signature_ed25519" not in text and "BEGIN PUBLIC KEY" not in text
        assert "PRIVATE KEY" not in text
    disk = _disk_record(env, card["id"])
    assert disk["token"] == "" and disk["verify_receipt_id"] == "lane-x:abcdef01"
    assert set(disk["host_witness"]) == {
        "envelope_sha256", "envelope_name", "source_request_id", "source_record_sha256",
        "checked_at", "expires_at", "target_process_nonce", "frozen_diff_sha256",
    }
    assert module.ISSUE_FAIL_REASON_HINTS["independent_review_obligation_unsettled"]
