"""P0-1 第二步（用户选定 Host 见证扩展）：CLI 普通提权申请跨进程验签与待审弹窗。

来源卡由另一个真实 OS 进程（独立随机的进程签名密钥）写入同一审批账本，本测试进程
扮演 Web 审批进程。Host 扩展见证信封用测试 Ed25519 密钥在临时信任根签发（属主
校验经 monkeypatch 指向当前用户；生产为 root/见证用户）。

RULE-AI-35：每条拒绝路径都是「应拦输入」实测——拒绝零副作用（审批账本字节不变、
零见证卡新增）；旧的外进程卡拒绝逻辑（list/pending_count/decide/consume）原样保留。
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
from llm_loop.tools import escalation as module
from llm_loop.tools.escalation import (
    ESCALATION_WITNESS_ENVELOPE_TYPE,
    ESCALATION_WITNESS_ORIGINATOR,
    EscalationStore,
    WitnessError,
    approval_resume_active,
    resume_enqueue_once,
)
from llm_loop.web.human_turn_queue import HumanTurnQueue

OWNER = "session-cli-owner-00000001"
COMMAND = "rm -rf /tmp/lfl-示例目录 --no-preserve-root"
APPROVER = "web:session:abcdef12"
_BINDINGS = (
    "request_kind", "tool_name", "source_request_id", "source_record_sha256",
    "command_sha256", "command_len", "session_id",
    "origin_goal_id", "origin_goal_generation", "origin_workspace", "host_request_sha256",
)

# 来源卡由子进程创建：它与本测试进程的 _STATE_SIGNING_KEY 必然不同（真实跨进程）。
_ORIGINATOR = '''
import hashlib, json, sys
from pathlib import Path
from llm_loop.core.run_context import current_session_id, current_workspace_root
from llm_loop.tools.escalation import EscalationStore, witness_record_digest

audit, kind, owner, goal, generation, workspace, managed, command = sys.argv[1:9]
store = EscalationStore(
    Path(audit) / "escalation_requests.json",
    goal_identity_getter=lambda sid: (goal, generation) if sid == owner else None,
)
sid_token = current_session_id.set(owner)
ws_token = current_workspace_root.set(workspace)
try:
    if kind == "command":
        rec = store.create(
            tool_name="execute_command", command=command,
            justification="共享文件需要人工批准后执行；无更安全等价做法。",
            session_id=owner, kind="command", requested_by="ai", origin_goal_id=goal,
        )
    else:
        display = (
            f"[host-grant:read] {workspace}/secret.txt\\nfile_sha256=" + "a" * 64
            + f"\\ncwd={workspace}\\ncommand={command}"
        )
        rec = store.create(
            tool_name="execute_command", command=display,
            justification="沙盒外读取单个原文文件以核对任务。",
            session_id=owner, kind="host_grant", requested_by="ai", origin_goal_id=goal,
            extra={
                "host_operation": "read",
                "host_canonical_path": workspace + "/secret.txt",
                "host_file_sha256": "a" * 64,
                "host_command_sha256": hashlib.sha256(command.encode("utf-8")).hexdigest(),
                "host_cwd": workspace, "host_session_id": owner,
                "host_ttl_s": 600, "host_command_text": command,
            },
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


@pytest.fixture
def env(tmp_path: Path) -> dict:
    tmp = tmp_path.resolve()
    data = tmp / "data"
    audit = data / "audit"
    workspace = tmp / "workspace"
    workspace.mkdir()
    goal = GoalStore(audit).create("origin objective for escalation request witness", OWNER)
    return {
        "tmp": tmp, "data_dir": data, "audit": audit,
        "workspace": str(workspace), "goal_id": goal.id, "generation": goal.generation,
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
    return {"root": root, "receipts": receipts, "public": public, "key": key}


def _foreign(env: dict, *, kind: str = "command", managed: bool = False,
             command: str = COMMAND) -> dict:
    script = env["tmp"] / "escalation_originator.py"
    script.write_text(_ORIGINATOR, encoding="utf-8")
    src_root = Path(module.__file__).resolve().parents[2]
    done = subprocess.run(
        [sys.executable, str(script), str(env["audit"]), kind, OWNER, env["goal_id"],
         env["generation"], env["workspace"], "1" if managed else "0", command],
        env={**os.environ, "PYTHONPATH": str(src_root), "PYTHONDONTWRITEBYTECODE": "1"},
        capture_output=True, text=True, timeout=120, check=True,
    )
    return json.loads(done.stdout.strip().splitlines()[-1])


def _state_bytes(env: dict) -> bytes:
    return (env["audit"] / "escalation_requests.json").read_bytes()


def _disk_record(env: dict, rid: str) -> dict:
    rows = json.loads((env["audit"] / "escalation_requests.json").read_text(encoding="utf-8"))
    return next(r for r in rows if r["id"] == rid)


def _witness_cards(store: EscalationStore) -> list[dict]:
    return [r for r in store._load() if module._is_escalation_witness_card(r)]


def _request(env: dict, source_id: str) -> dict:
    return env["store"].escalation_witness_request(source_id)


def _envelope(env: dict, trust: dict, source_id: str, *, ttl: float = 600,
              signer: Ed25519PrivateKey | None = None, **changes: object) -> str:
    request = _request(env, source_id)
    now = time.time()
    payload = {
        "type": request["type"], "repo": request["repo"], "scope": request["scope"],
        **{key: request[key] for key in _BINDINGS},
        "target_process_nonce": request["target_process_nonce"],
        "checked_at": now, "expires_at": now + ttl,
    }
    dropped = changes.pop("_drop", None)
    if dropped is not None:
        payload.pop(dropped)
    payload.update(changes)
    doc = {
        "key_id": hashlib.sha256(trust["public"]).hexdigest()[:16],
        "payload": payload,
        "signature_ed25519": base64.b64encode(
            (signer or trust["key"]).sign(module.witness_canonical(payload))).decode(),
    }
    (trust["receipts"] / request["envelope_name"]).write_text(json.dumps(doc), encoding="utf-8")
    return request["envelope_name"]


def _rejects(env: dict, source_id: str, name: str, code: str) -> None:
    before = _state_bytes(env)
    with pytest.raises(WitnessError) as info:
        env["store"].originate_witnessed_escalation(source_rid=source_id, witness_name=name)
    assert info.value.reason_code == code
    assert _state_bytes(env) == before  # 拒绝零副作用
    assert not _witness_cards(env["store"])


# ── 1. 无信封：只发布未签名待见证请求；来源卡仍不进待审队列/不弹窗 ──────────────


def test_scan_publishes_unsigned_request_and_source_stays_hidden(env, trust):
    store = env["store"]
    source = _foreign(env)
    assert store.pending_count() == 0 and store.list(status="pending") == []
    summary = store.scan_escalation_witness_requests(trust_root=trust["root"])
    assert summary["scanned"] == 1 and summary["held"] == [] and summary["originated"] == []
    assert summary["published"] == [source["id"]]
    request = _request(env, source["id"])
    path = (env["audit"] / module.ESCALATION_WITNESS_REQUEST_DIRNAME
            / (request["envelope_name"][: -len(".json")] + ".request.json"))
    assert path.is_file() and (path.stat().st_mode & 0o777) == 0o600
    assert json.loads(path.read_text(encoding="utf-8")) == request
    assert request["type"] == ESCALATION_WITNESS_ENVELOPE_TYPE
    assert request["source_record_sha256"] == source["source_sha"]
    # 未签名请求不是授权：外进程卡仍被排除、面板无待审
    assert store.pending_count() == 0 and store.list(status="pending") == []
    assert store.get(source["id"])["_sig_unverified"] is True
    again = store.scan_escalation_witness_requests(trust_root=trust["root"])
    assert again["published"] == [] and again["originated"] == []
    assert [p.name for p in path.parent.iterdir()] == [path.name]


# ── 2. 合法 command 正例：信封 → 同 kind 新卡 → 待审队列/弹窗 → 批准/接续 ────────


def test_valid_witness_adopts_command_card_pending_popup_and_resume(env, trust):
    store = env["store"]
    source = _foreign(env, managed=True)
    _envelope(env, trust, source["id"])
    summary = store.scan_escalation_witness_requests(trust_root=trust["root"])
    assert summary["held"] == [] and len(summary["originated"]) == 1
    card = store.get(summary["originated"][0])
    disk = _disk_record(env, source["id"])
    assert card["status"] == "pending" and card["request_kind"] == "command"
    assert card["requested_by"] == ESCALATION_WITNESS_ORIGINATOR == "web_host_witness"
    assert card["command"] == disk["command"] and card["command_sha256"] == disk["command_sha256"]
    assert card["session_id"] == OWNER and card["origin_goal_id"] == env["goal_id"]
    witness = card["host_witness"]
    assert witness["source_request_id"] == source["id"]
    assert witness["source_record_sha256"] == source["source_sha"]
    assert witness["target_process_nonce"] == module._WITNESS_PROCESS_NONCE
    raw = (trust["receipts"] / witness["envelope_name"]).read_bytes()
    assert witness["envelope_sha256"] == hashlib.sha256(raw).hexdigest()
    assert card["managed_wait"]["goal_id"] == env["goal_id"]
    assert card["managed_wait"]["generation"] == env["generation"]
    assert card["managed_wait"]["workspace"] == env["workspace"]
    # 待审队列/弹窗计数：新卡入列；原外进程卡仍被排除
    pending = store.list(status="pending")
    assert [r["id"] for r in pending] == [card["id"]]
    assert store.pending_count() == 1
    assert store.get(source["id"])["_sig_unverified"] is True
    # 原 request_id 在本审批进程解析到见证卡（pending → approved）
    assert store.wait_for_decision(source["id"], 0.05)["id"] == card["id"]
    decided, reason = store.decide(
        card["id"], "approved", decided_by=APPROVER, channel="web_session",
        note="ok", expected_sha256=card["command_sha256"], ttl_minutes=10,
    )
    assert reason == "" and decided["status"] == "approved"
    approved = store.get(card["id"])
    token = approved["token"]
    assert token and approved["token_expires_at"]
    assert approval_resume_active(approved, audit_dir=env["audit"]) is True
    got = store.wait_for_decision(source["id"], 0.05)
    assert got["id"] == card["id"] and got["status"] == "approved" and got["token"] == token
    queue = HumanTurnQueue(str(env["data_dir"]), workspace_scope=env["workspace"])
    assert resume_enqueue_once(store, queue, approved, audit_dir=str(env["audit"])) == "enqueued"
    items = [it for it in queue.snapshot_items() if it.get("origin") == "escalation_resume"]
    assert len(items) == 1 and items[0]["origin_operation_id"] == card["id"]
    assert items[0]["session_id"] == OWNER and "不含执行授权" in items[0]["message"]
    consumed, why = store.consume_for_execution(card["id"], token, card["command_sha256"])
    assert why == "" and consumed is not None and consumed["status"] == "consumed"


# ── 3. 合法 host_grant 正例：host_request 原样复制，仍走既有 host-grant 审批语义 ──


def test_valid_witness_adopts_host_grant_card_with_host_request_copy(env, trust):
    store = env["store"]
    source = _foreign(env, kind="host_grant")
    _envelope(env, trust, source["id"])
    summary = store.scan_escalation_witness_requests(trust_root=trust["root"])
    assert len(summary["originated"]) == 1 and summary["held"] == []
    card = store.get(summary["originated"][0])
    disk = _disk_record(env, source["id"])
    assert card["request_kind"] == "host_grant" and card["status"] == "pending"
    assert card["requested_by"] == ESCALATION_WITNESS_ORIGINATOR
    assert card["host_request"] == disk["host_request"]
    assert [r["id"] for r in store.list(status="pending")] == [card["id"]]
    decided, reason = store.decide(
        card["id"], "approved", decided_by=APPROVER, channel="web_session",
        expected_sha256=card["command_sha256"], host_grant_id="grant-stub-1",
    )
    assert reason == "" and decided["status"] == "approved"
    assert store.get(card["id"])["host_grant_id"] == "grant-stub-1"


# ── 4. 应拦输入：畸形/伪造信封一律拒绝且零副作用 ───────────────────────────────


@pytest.mark.parametrize("case,expected", [
    ("bad_signature", "witness_signature_invalid"),
    ("expired", "witness_expired_or_not_yet_valid"),
    ("wrong_nonce", "witness_process_mismatch"),
    ("wrong_type", "witness_binding_invalid"),
    ("wrong_scope", "witness_binding_invalid"),
    ("wrong_source_digest", "witness_binding_mismatch"),
    ("wrong_command_sha", "witness_binding_mismatch"),
    ("wrong_command_len", "witness_binding_mismatch"),
    ("wrong_session", "witness_binding_mismatch"),
    ("wrong_kind", "witness_binding_mismatch"),
    ("missing_binding", "witness_binding_invalid"),
    ("wrong_host_request_sha", "witness_binding_mismatch"),
])
def test_malformed_envelopes_are_rejected_zero_side_effect(env, trust, case, expected):
    source = _foreign(env)
    if case == "bad_signature":
        name = _envelope(env, trust, source["id"], signer=Ed25519PrivateKey.generate())
    elif case == "expired":
        name = _envelope(env, trust, source["id"], ttl=-5)
    elif case == "wrong_nonce":
        name = _envelope(env, trust, source["id"], target_process_nonce="0" * 32)
    elif case == "wrong_type":
        name = _envelope(env, trust, source["id"], type="lfl-verify-receipt-resume-v1")
    elif case == "wrong_scope":
        name = _envelope(env, trust, source["id"], scope="local_merge")
    elif case == "wrong_source_digest":
        name = _envelope(env, trust, source["id"], source_record_sha256="0" * 64)
    elif case == "wrong_command_sha":
        name = _envelope(env, trust, source["id"], command_sha256="0" * 64)
    elif case == "wrong_command_len":
        name = _envelope(env, trust, source["id"], command_len=1)
    elif case == "wrong_session":
        name = _envelope(env, trust, source["id"], session_id="session-other")
    elif case == "wrong_kind":
        name = _envelope(env, trust, source["id"], request_kind="host_grant")
    elif case == "missing_binding":
        name = _envelope(env, trust, source["id"], _drop="host_request_sha256")
    else:
        name = _envelope(env, trust, source["id"], host_request_sha256="a" * 64)
    _rejects(env, source["id"], name, expected)


def test_non_foreign_source_and_unsupported_or_non_pending_are_rejected(env, trust):
    store = env["store"]
    local = store.create(
        tool_name="execute_command", command=COMMAND, justification="x" * 24,
        session_id=OWNER, kind="command", requested_by="ai",
    )
    with pytest.raises(WitnessError) as info:
        store.escalation_witness_request(local["id"])
    assert info.value.reason_code == "source_not_foreign_signed"
    summary = store.scan_escalation_witness_requests(trust_root=trust["root"])
    assert summary["scanned"] == 0 and summary["originated"] == []

    # 不支持 kind（他进程 pending verify_receipt 卡）→ 不进入扩展见证路径
    path = env["audit"] / "escalation_requests.json"
    rows = json.loads(path.read_text(encoding="utf-8"))
    rows.append({
        "id": "ESC-20261221-deadbeef", "tool_name": "verify_receipt_issue",
        "command": "verify", "command_sha256": hashlib.sha256(b"verify").hexdigest(),
        "command_len": 6, "justification": "x", "session_id": OWNER,
        "requested_by": "ai", "status": "pending", "request_kind": "verify_receipt",
        "sig": "0" * 64,
    })
    path.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    with pytest.raises(WitnessError) as info:
        store.escalation_witness_request("ESC-20261221-deadbeef")
    assert info.value.reason_code == "source_request_kind_unsupported"

    # 非 pending 的外进程来源卡 → 拒绝
    source = _foreign(env)
    rows = json.loads(path.read_text(encoding="utf-8"))
    for row in rows:
        if row["id"] == source["id"]:
            row["status"] = "denied"
    path.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    with pytest.raises(WitnessError) as info:
        store.escalation_witness_request(source["id"])
    assert info.value.reason_code == "source_request_not_pending"


def test_missing_trust_root_is_inert(env):
    _foreign(env)
    summary = env["store"].scan_escalation_witness_requests(
        trust_root=env["tmp"] / "no-such-trust-root",
    )
    assert summary["trust_root"] == "witness_store_unavailable"
    assert summary["published"] == [] and summary["originated"] == [] and summary["held"] == []
    assert env["store"].pending_count() == 0


def test_scan_holds_when_envelope_exists_but_is_invalid(env, trust):
    source = _foreign(env)
    _envelope(env, trust, source["id"], ttl=-5)
    summary = env["store"].scan_escalation_witness_requests(trust_root=trust["root"])
    assert summary["scanned"] == 1 and summary["published"] == [] and summary["originated"] == []
    assert summary["held"] == [{"source_request_id": source["id"],
                                "reason": "witness_expired_or_not_yet_valid"}]
    assert not (env["audit"] / module.ESCALATION_WITNESS_REQUEST_DIRNAME).exists()


def test_pending_envelope_is_idempotent_and_decided_envelope_cannot_be_replayed(env, trust):
    store = env["store"]
    source = _foreign(env)
    name = _envelope(env, trust, source["id"])
    first = store.originate_witnessed_escalation(source_rid=source["id"], witness_name=name)
    second = store.originate_witnessed_escalation(source_rid=source["id"], witness_name=name)
    assert second["id"] == first["id"] and len(_witness_cards(store)) == 1
    decided, reason = store.decide(
        first["id"], "denied", decided_by=APPROVER, channel="web_session",
        expected_sha256=first["command_sha256"], note="no",
    )
    assert reason == "" and decided["status"] == "denied"
    before = _state_bytes(env)
    with pytest.raises(WitnessError) as info:
        store.originate_witnessed_escalation(source_rid=source["id"], witness_name=name)
    assert info.value.reason_code == "witness_already_claimed"
    assert _state_bytes(env) == before


# ── 5. 批准前二次复核：信封过期 / 来源卡变更 → 不批准、不铸造令牌 ──────────────


def test_approval_revalidates_expired_envelope(env, trust, monkeypatch):
    store = env["store"]
    source = _foreign(env)
    name = _envelope(env, trust, source["id"])
    card = store.originate_witnessed_escalation(source_rid=source["id"], witness_name=name)
    real_time = time.time
    monkeypatch.setattr(module.time, "time", lambda: real_time() + 1000)
    decided, reason = store.decide(
        card["id"], "approved", decided_by=APPROVER, channel="web_session",
        expected_sha256=card["command_sha256"],
    )
    assert decided is None and reason == "witness_revalidation_failed: witness_expired_or_not_yet_valid"
    monkeypatch.setattr(module.time, "time", real_time)
    after = store.get(card["id"])
    assert after["status"] == "pending" and after["token"] == ""


def test_approval_revalidates_changed_source(env, trust):
    store = env["store"]
    source = _foreign(env)
    name = _envelope(env, trust, source["id"])
    card = store.originate_witnessed_escalation(source_rid=source["id"], witness_name=name)
    path = env["audit"] / "escalation_requests.json"
    rows = json.loads(path.read_text(encoding="utf-8"))
    for row in rows:
        if row["id"] == source["id"]:
            row["justification"] += " tampered"
    path.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    decided, reason = store.decide(
        card["id"], "approved", decided_by=APPROVER, channel="web_session",
        expected_sha256=card["command_sha256"],
    )
    assert decided is None and reason == "witness_revalidation_failed: source_request_changed"
    assert store.get(card["id"])["status"] == "pending"
