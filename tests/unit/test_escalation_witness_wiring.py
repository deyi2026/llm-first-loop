"""T5（XP0-T5）：见证桥的 Web 宿主接线契约——存储层只发起，签发只经 HostVerifyAuthority。

发起入口＝Web 宿主既有恢复 tick 调用的 EscalationStore.pending_resumes()（生产唯一调用方
web/queue_recovery.py::_settle_approval_resumes）：开头做一次有界幂等见证补扫，只为「他进程
签名、pending、verify_receipt」来源卡发布未签名待见证请求、或依据既有 Host 见证信任根里的
有效信封发起一张**待审**新卡；绝不签发凭证（签发只经 HostVerifyAuthority.issue）。

Host 接线（host_verify_issuer.py / web/routes.py）仍被冻结 Lane 占用，本文件用两类契约实测
把它钉死：① 导入未改动的生产 web/routes.py 处理函数——见证卡以已登录会话批准，在接线落地前
如实得到 409 verify_receipt_requires_host_issuer；② 测试替身按 HostVerifyAuthority.issue 既有
契约实现（仅测试代码），store.decide(issue_verify=回调) 在同一把锁内复核后才签发。

来源卡由另一个真实 OS 进程写入（独立随机的进程签名密钥）；信封用测试 Ed25519 密钥在临时
信任根签发（属主校验经 monkeypatch 指向当前用户；生产为 root/见证用户）。RULE-AI-35：每条
拒绝路径都是「应拦输入」实测，拒绝零副作用（审批账本字节不变、零凭证、零义务行）。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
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
from fastapi.testclient import TestClient

from llm_loop.introspection.host_verify_issuer import (
    _OBLIGATION_PASS,
    HostVerifyAuthority,
    HostVerifyError,
    _FrozenReview,
    _parse_review,
)
from llm_loop.introspection.lane import LaneStore
from llm_loop.introspection.merge_queue import check_verify_covers_base, load_receipts
from llm_loop.tools import escalation as module
from llm_loop.tools.escalation import (
    WITNESS_KIND,
    WITNESS_REQUEST_DIRNAME,
    EscalationStore,
    witness_envelope_name,
)
from llm_loop.web import build_app
from llm_loop.web.auth import SESSION_COOKIE_NAME

OWNER = "session-cli-owner-00000001"
GOAL = "GOAL-test-witness-wiring"
MODEL = "glm/glm-5.3-flash"
BRANCH = "fix/candidate-witness-wiring"
CHILD = "subagent_22428ddb602f"
APPROVER = "web:session:abcdef12"
_REVIEW = "/api/v1/escalation/review"
_API_KEY = "test-web-api-key-witness-wiring"
_BINDING = (
    "lane_id", "base_sha", "head_sha", "branch", "worktree", "child_id", "review_sha256",
    "reviewer_model", "owner_session_id", "goal_id", "scope", "source_request_id",
    "source_record_sha256", "frozen_diff_sha256",
)

# 来源卡由子进程创建：它与本测试进程的 _STATE_SIGNING_KEY 必然不同（真实跨进程）。
_ORIGINATOR = '''
import hashlib, json, sys
from pathlib import Path
from llm_loop.tools.escalation import EscalationStore, witness_record_digest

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
print(json.dumps({"id": rec["id"], "source_sha": witness_record_digest(disk)}))
'''


def _git(repo: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()


def _make_env(data_dir: Path, repo: Path, *, owner: str = OWNER, goal: str = GOAL) -> dict:
    """真实仓库（main=base，候选分支=head）+ 真实 Lane 账本（verifying，绑定 owner/goal）。"""
    repo.mkdir(parents=True)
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
    audit = data_dir / "audit"
    lanes = LaneStore(audit)
    lane = lanes.create(branch=BRANCH, worktree=str(repo), base_main_sha=base,
                        goal_id=goal, owner_session_id=owner, paths=["a.py"])
    row = lanes.update(lane.lane_id, expected_version=1, status="active")
    lanes.update(lane.lane_id, expected_version=row["version"], status="verifying", head_sha=head)
    return {"repo": repo, "audit": audit, "base": base, "head": head, "lane_id": lane.lane_id,
            "store": EscalationStore(audit / "escalation_requests.json")}


@pytest.fixture
def env(tmp_path: Path) -> dict:
    return _make_env((tmp_path.resolve() / "data"), tmp_path.resolve() / "repo")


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

    def sign(payload: dict, *, name: str, signer: Ed25519PrivateKey = key) -> Path:
        doc = {
            "key_id": hashlib.sha256(public).hexdigest()[:16], "payload": payload,
            "signature_ed25519": base64.b64encode(signer.sign(module.witness_canonical(payload))).decode(),
        }
        path = receipts / name
        path.write_text(json.dumps(doc), encoding="utf-8")
        return path

    return {"root": root, "receipts": receipts, "public": public, "key": key, "sign": sign}


def _foreign_card(env: dict, *, owner: str = OWNER, goal: str = GOAL, scope: str = "local_merge",
                  review_sha: str = "") -> dict:
    """另一个真实 OS 进程写入来源卡；返回 (id, 磁盘摘要)。"""
    script = env["audit"].parent / "originator.py"
    script.write_text(_ORIGINATOR, encoding="utf-8")
    src_root = Path(module.__file__).resolve().parents[2]
    child_env = {**os.environ, "PYTHONPATH": str(src_root), "PYTHONDONTWRITEBYTECODE": "1"}
    review_sha = review_sha or hashlib.sha256(os.urandom(32)).hexdigest()
    done = subprocess.run(
        [sys.executable, str(script), str(env["audit"]), env["lane_id"], env["base"],
         env["head"], CHILD, review_sha, owner, goal, scope],
        env=child_env, capture_output=True, text=True, timeout=120, check=True,
    )
    return json.loads(done.stdout.strip().splitlines()[-1])


def _synthetic_foreign(env: dict, count: int, *, kind: str = "verify_receipt",
                       status: str = "pending", lane_id: str = "lane-00000000") -> list[str]:
    """直接写入「他进程签名」记录：MAC 用一次性随机密钥计算（本进程必然验签失败）。

    仅用于上限/过滤类用例；正例与安全反例一律用真实子进程写入（_foreign_card）。
    """
    path = env["audit"] / "escalation_requests.json"
    rows = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    key, ids = os.urandom(32), []
    for _ in range(count):
        rid = "ESC-synthetic-" + os.urandom(5).hex()
        command = f"[host-verify-receipt] lane={lane_id} base={env['base']} head={env['head']} child=x"
        rec = {
            "id": rid, "tool_name": "verify_receipt_issue", "command": command,
            "command_sha256": hashlib.sha256(command.encode()).hexdigest(),
            "command_len": len(command), "justification": "synthetic foreign record",
            "session_id": OWNER, "origin_goal_id": GOAL, "requested_by": "ai",
            "status": status, "created_at": "2026-12-07T00:00:00+08:00", "decided_at": "",
            "consumed_at": "", "decided_by": "", "decision_note": "", "token": "",
            "token_expires_at": "", "request_kind": kind,
        }
        if kind == "verify_receipt":
            rec["host_request"] = {
                "host_lane_id": lane_id, "host_base_sha": env["base"], "host_head_sha": env["head"],
                "host_child_id": "subagent_synthetic", "host_review_sha256": "a" * 64,
                "host_scope": "local_merge", "host_reviewer_model": MODEL,
                "host_review_expires_at": "", "host_approval_created_at": "",
                "host_approval_expires_at": "", "host_plan_id": "", "host_plan_mode": "",
            }
        payload = json.dumps(rec, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        rec["sig"] = hmac.new(key, payload, hashlib.sha256).hexdigest()
        rows.append(rec)
        ids.append(rid)
    path.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    return ids


def _pass_answer(env: dict) -> str:
    """原 Reviewer 的终态结论（生产由 runner.review_terminal_current 进程内证明；此处为测试输入）。"""
    return json.dumps({"gate": "merge", "verdict": "PASS", "p0": 0, "p1": 0,
                       "lane_id": env["lane_id"], "base_sha": env["base"], "head_sha": env["head"]})


def _envelope(env: dict, trust: dict, source: dict, *, ttl: float = 600,
              signer: Ed25519PrivateKey | None = None, **changes: object) -> str:
    """按「待见证请求」签发一份信封（changes 覆盖任意字段以构造反例）。"""
    request = env["store"].witness_resume_request(source["id"])
    now = time.time()
    payload = {
        "type": request["type"], "repo": request["repo"],
        **{key: request[key] for key in _BINDING},
        "target_process_nonce": request["target_process_nonce"],
        "checked_at": now, "expires_at": now + ttl,
    }
    payload.update(changes)
    trust["sign"](payload, name=request["envelope_name"], signer=signer or trust["key"])
    return request["envelope_name"]


def _request_file(env: dict, source: dict) -> Path:
    name = witness_envelope_name(source["source_sha"], module._WITNESS_PROCESS_NONCE)
    return env["audit"] / WITNESS_REQUEST_DIRNAME / (name[: -len(".json")] + ".request.json")


def _cards(store: EscalationStore) -> list[dict]:
    return [r for r in store._load() if r.get("request_kind") == WITNESS_KIND]


def _state_bytes(env: dict) -> bytes:
    return (env["audit"] / "escalation_requests.json").read_bytes()


def _audit_events(env: dict, event: str) -> list[dict]:
    path = env["audit"] / "escalation_log.jsonl"
    if not path.exists():
        return []
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [row for row in rows if row.get("event") == event]


def _ledger(env: dict, *rows: dict) -> None:
    (env["audit"] / "review_obligations.jsonl").write_text(
        "".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


def _pass_ledger(env: dict) -> None:
    """原审查在义务账本里的持久 PASS 行（durable PASS：仅对账，不是证明）。"""
    _ledger(env, {"child_id": CHILD, "lane_id": env["lane_id"], "base": env["base"],
                  "head": env["head"], "parent": OWNER, "model": MODEL,
                  "state": "pass", "receipt_ref": ""})


def _receipts(env: dict) -> dict:
    return load_receipts(env["audit"] / "verify_receipts.jsonl")


# ── 发起入口：Web 宿主既有恢复 tick（pending_resumes）里的有界幂等见证补扫 ──────────


def test_scan_publishes_unsigned_request_only_for_foreign_pending_verify_cards(env, trust):
    store, source = env["store"], _foreign_card(env)
    # 本进程签名的 verify_receipt 卡、他进程的普通命令卡、他进程已有决定的 verify_receipt 卡：
    # 都不是补扫对象。
    store.create(tool_name="verify_receipt_issue", command="[host-verify-receipt] own",
                 justification="j" * 20, session_id=OWNER, kind="verify_receipt",
                 extra={"host_lane_id": env["lane_id"], "host_base_sha": env["base"],
                        "host_head_sha": env["head"], "host_child_id": CHILD,
                        "host_review_sha256": "a" * 64, "host_scope": "local_merge",
                        "host_reviewer_model": MODEL})
    _synthetic_foreign(env, 1, kind="command")
    _synthetic_foreign(env, 1, status="approved")
    before = _state_bytes(env)

    summary = store.scan_witness_requests()

    assert summary == {"trust_root": "", "scanned": 1, "published": [source["id"]],
                       "originated": [], "held": []}
    path = _request_file(env, source)
    request = json.loads(path.read_text(encoding="utf-8"))
    assert request == store.witness_resume_request(source["id"])
    assert not {"signature_ed25519", "key_id"} & set(request) and "未签名" in request["note"]
    assert path.parent.name == WITNESS_REQUEST_DIRNAME
    assert path.parent.stat().st_mode & 0o777 == 0o700
    assert path.stat().st_mode & 0o777 == 0o600
    assert [row["id"] for row in _audit_events(env, "witness_request_published")] == [source["id"]]
    # 只发起不签发：审批账本、凭证账本、审查义务账本均未被触碰。
    assert _state_bytes(env) == before
    assert not _cards(store)
    assert not (env["audit"] / "verify_receipts.jsonl").exists()
    assert not (env["audit"] / "review_obligations.jsonl").exists()
    # 请求文件是可被同用户改写的提示：改写它不改变任何判定，旧卡照旧被拒。
    path.write_text(json.dumps({**request, "head_sha": "0" * 40}), encoding="utf-8")
    decided, reason = store.decide(source["id"], "approved", channel="web_session", decided_by=APPROVER)
    assert decided is None and "其他进程签名" in reason
    assert not _cards(store)


def test_pending_resumes_runs_scan_and_never_breaks_approval_resume(env, trust, monkeypatch):
    store, source = env["store"], _foreign_card(env)
    assert store.pending_resumes() == []
    assert _request_file(env, source).is_file()  # 补扫已由接续补扫入口执行
    own = store.create(tool_name="execute_command", command="echo x",
                       justification="j" * 20, session_id="s-owner")
    monkeypatch.setattr(module, "approval_resume_active", lambda rec, **_: rec.get("id") == own["id"])

    def boom(**_kwargs):
        raise RuntimeError("scan exploded")

    monkeypatch.setattr(EscalationStore, "scan_witness_requests", boom)
    # 补扫自身出错（例如未预期的实现缺陷）不得让审批接续补扫失效或抛异常。
    assert [r["id"] for r in store.pending_resumes()] == [own["id"]]


def test_scan_is_idempotent_throttled_and_bounded(env, trust):
    store, source = env["store"], _foreign_card(env)
    assert store.scan_witness_requests()["published"] == [source["id"]]
    path = _request_file(env, source)
    stamp = path.stat().st_mtime_ns
    assert store.scan_witness_requests()["published"] == []  # 节流窗口内不重复评估
    assert path.stat().st_mtime_ns == stamp
    assert store.scan_witness_requests(refresh_s=0)["published"] == [source["id"]]  # 窗口外重评
    assert path.stat().st_mtime_ns == stamp  # 内容未变：不重写
    assert len(_audit_events(env, "witness_request_published")) == 1
    path.unlink()
    assert store.scan_witness_requests()["published"] == [source["id"]]  # 被删：窗口内立即重发
    assert path.is_file()
    # 单次补扫有上限：13 张外进程来源卡（12 张事实不成立），limit=5 只评估最新 5 张。
    _synthetic_foreign(env, 12)
    summary = store.scan_witness_requests(limit=5)
    assert summary["scanned"] == 5
    assert [row["reason"] for row in summary["held"]] == ["lane_owner_or_identity_mismatch"] * 5
    assert summary["published"] == [] and summary["originated"] == []
    # 事实不成立的来源卡在窗口内不重复评估（不随 tick 重跑 git）。
    throttled = store.scan_witness_requests(limit=5, refresh_s=3600)
    assert throttled["scanned"] == 5 and throttled["held"] == []  # 窗口内：只计数，不重评
    assert not _cards(store)


def test_scan_originates_exactly_one_pending_card_and_never_writes_receipts(env, trust):
    store, source = env["store"], _foreign_card(env)
    _envelope(env, trust, source)
    summary = store.scan_witness_requests()
    assert summary["scanned"] == 1 and summary["held"] == [] and summary["published"] == []
    card = _cards(store)[0]
    assert summary["originated"] == [card["id"]]
    assert card["status"] == "pending" and card["request_kind"] == WITNESS_KIND
    assert card["session_id"] == OWNER and card["origin_goal_id"] == GOAL
    assert not card.get("_sig_unverified") and card["token"] == ""
    assert store.pending_count() == 1
    assert [r["id"] for r in store.list(status="pending")] == [card["id"]]
    stamp = (env["audit"] / "escalation_requests.json").stat().st_mtime_ns
    for _ in range(2):  # 幂等：同一份信封至多一张卡；待审卡已在时 tick 不抢锁、不重写账本。
        assert store.pending_resumes() == [] and len(_cards(store)) == 1
    assert (env["audit"] / "escalation_requests.json").stat().st_mtime_ns == stamp
    # 存储层永不签发：凭证账本与义务账本未被触碰；已有信封时不再发布请求。
    assert not (env["audit"] / "verify_receipts.jsonl").exists()
    assert not (env["audit"] / "review_obligations.jsonl").exists()
    assert not _request_file(env, source).exists()
    # 待审见证卡不占单次补扫上限（否则长期待审的卡会饿死更新的来源卡）。
    state = env["audit"] / "escalation_requests.json"
    _synthetic_foreign(env, 1)
    rows = json.loads(state.read_text(encoding="utf-8"))
    rows.insert(0, rows.pop())  # 把刚追加的合成来源卡置为最旧：排在真实来源卡之后被评估
    state.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    bounded = store.scan_witness_requests(limit=1)
    assert bounded["scanned"] == 1
    assert [row["reason"] for row in bounded["held"]] == ["lane_owner_or_identity_mismatch"]
    assert len(_cards(store)) == 1


@pytest.mark.parametrize(
    "changes, special, code",
    [
        ({"head_sha": "0" * 40}, "", "witness_binding_mismatch"),
        ({"scope": "merge"}, "", "witness_binding_mismatch"),
        ({"target_process_nonce": "0" * 32}, "", "witness_process_mismatch"),
        ({"extra_key": 1}, "", "witness_binding_invalid"),
        ({}, "expired", "witness_expired_or_not_yet_valid"),
        ({}, "untrusted_signer", "witness_signature_invalid"),
    ],
)
def test_scan_holds_invalid_envelopes_without_side_effects(env, trust, changes, special, code):
    store, source = env["store"], _foreign_card(env)
    signer = Ed25519PrivateKey.generate() if special == "untrusted_signer" else None
    _envelope(env, trust, source, ttl=-5 if special == "expired" else 600, signer=signer, **changes)
    before = _state_bytes(env)

    summary = store.scan_witness_requests()

    assert summary["held"] == [{"source_request_id": source["id"], "reason": code}]
    assert summary["published"] == [] and summary["originated"] == []
    assert _state_bytes(env) == before  # 拒绝零副作用
    assert not _cards(store)
    assert not _request_file(env, source).exists()  # 信封在但不被接受：不发布请求
    assert not (env["audit"] / "verify_receipts.jsonl").exists()


def test_scan_holds_owner_lane_and_obligation_violations_without_publishing(env, trust):
    store = env["store"]
    control = _foreign_card(env)
    assert store.scan_witness_requests()["published"] == [control["id"]]  # 对照组：合法来源才有请求
    assert _request_file(env, control).exists()

    def held(source: dict, code: str) -> None:
        before = _state_bytes(env)
        summary = store.scan_witness_requests(refresh_s=0)
        reasons = {row["source_request_id"]: row["reason"] for row in summary["held"]}
        assert reasons.get(source["id"]) == code
        assert _state_bytes(env) == before
        assert not _request_file(env, source).exists()
        assert not _cards(store)

    # owner 边界：非 owner 会话对同一 lane 发起的卡拿不到待见证请求（不得冒用）。
    impostor = _foreign_card(env, owner="session-non-owner")
    assert not _request_file(env, impostor).exists()
    held(impostor, "lane_owner_or_identity_mismatch")
    # 错误 scope：见证只覆盖本地合并资格。
    held(_foreign_card(env, scope="merge"), "source_scope_not_local_merge")
    # 旧 BLOCK 义务优先：同精确候选存在 REVISE 义务，后续 PASS 不覆盖，也不请运营者白签。
    blocked = _foreign_card(env)
    _ledger(env, {"child_id": "subagent_earlier", "lane_id": env["lane_id"], "base": env["base"],
                  "head": env["head"], "parent": OWNER, "model": MODEL, "state": "revise_or_fail"})
    held(blocked, "independent_review_obligation_unsettled")
    (env["audit"] / "review_obligations.jsonl").unlink()
    # Lane 不在 verifying：不得发起新卡。
    lanes = LaneStore(env["audit"])
    current = int(lanes.get(env["lane_id"])["version"])
    row = lanes.update(env["lane_id"], expected_version=current, status="active")
    held(_foreign_card(env), "lane_owner_or_identity_mismatch")
    lanes.update(env["lane_id"], expected_version=row["version"], status="verifying")
    # 工作树漂移 / main 已前进：实时 git 事实不成立。
    (env["repo"] / "a.py").write_text("VALUE = 3\n", encoding="utf-8")
    held(_foreign_card(env), "lane_worktree_dirty")
    _git(env["repo"], "checkout", "--", "a.py")
    _git(env["repo"], "checkout", "-q", "main")
    (env["repo"] / "a.py").write_text("VALUE = 9\n", encoding="utf-8")
    _git(env["repo"], "commit", "-qam", "main advanced")
    _git(env["repo"], "checkout", "-q", BRANCH)
    held(_foreign_card(env), "lane_base_stale")
    assert not (env["audit"] / "verify_receipts.jsonl").exists()


def test_scan_is_inert_without_trusted_root(env, trust, monkeypatch):
    store, source = env["store"], _foreign_card(env)
    before = _state_bytes(env)
    monkeypatch.setattr(module, "WITNESS_TRUST_ROOT", env["audit"] / "missing-root")
    assert store.scan_witness_requests() == {
        "trust_root": "witness_store_unavailable", "scanned": 0,
        "published": [], "originated": [], "held": [],
    }
    assert store.pending_resumes() == []
    assert _state_bytes(env) == before and not _request_file(env, source).exists()
    # 信任根在但 receipts/ 不归见证用户持有：同样整轮 inert，不发布任何请求。
    monkeypatch.setattr(module, "WITNESS_TRUST_ROOT", trust["root"])
    monkeypatch.setattr(module, "WITNESS_RECEIPTS_UID", os.geteuid() + 1)
    assert store.scan_witness_requests()["trust_root"] == "witness_trust_root_untrusted"
    assert not _request_file(env, source).exists() and not _cards(store)


def test_revoked_witness_key_holds_and_deleted_envelope_never_reoriginates(env, trust):
    store, source = env["store"], _foreign_card(env)
    name = _envelope(env, trust, source)
    # 见证密钥被撤销/轮换：旧信封不再被信任根接受，零副作用。
    pem = trust["receipts"].parent / "trust" / "host-ed25519.pub.pem"
    pem.write_bytes(Ed25519PrivateKey.generate().public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
    before = _state_bytes(env)
    summary = store.scan_witness_requests()
    assert summary["held"] == [{"source_request_id": source["id"], "reason": "witness_envelope_invalid"}]
    assert _state_bytes(env) == before and not _cards(store)
    pem.write_bytes(trust["public"])
    assert len(store.scan_witness_requests()["originated"]) == 1
    card = _cards(store)[0]
    # 信封被撤下（见证撤销）：待审卡还在时不发起第二张卡、也不重发请求；既有待审卡在批准时
    # 失败关闭、零凭证；卡落终态之后才重新发布待见证请求（供运营者重新见证）。
    (trust["receipts"] / name).unlink()
    assert store.scan_witness_requests(refresh_s=0) == {
        "trust_root": "", "scanned": 0, "published": [], "originated": [], "held": [],
    }
    assert len(_cards(store)) == 1
    decided, reason = store.decide(
        card["id"], "approved", channel="web_session", decided_by=APPROVER,
        expected_sha256=card["command_sha256"],
        issue_verify=lambda row: pytest.fail("信封被撤下后不得签发"),
    )
    assert decided is None and reason == "host_verify_issue_failed: witness_store_unavailable"
    assert store.get(card["id"])["status"] == "failed"
    assert not (env["audit"] / "verify_receipts.jsonl").exists()
    summary = store.scan_witness_requests(refresh_s=0)
    assert summary["published"] == [source["id"]] and summary["originated"] == []
    assert _request_file(env, source).is_file() and len(_cards(store)) == 1


# ── 真实路由契约：未改动的生产 web/routes.py，Host 接线落地前的精确障碍 ───────────────


def test_real_route_witness_approval_wires_host_callback(
    tmp_path, trust, monkeypatch, build_test_engine,
):
    env = _make_env(Path(os.environ["LFL_DATA_DIR"]), (tmp_path / "route-repo").resolve())
    source = _foreign_card(env)
    card = env["store"].originate_witnessed_verify(
        source_rid=source["id"], witness_name=_envelope(env, trust, source))
    monkeypatch.setenv("WEB_AUTH_REQUIRE", "1")
    monkeypatch.setenv("WEB_API_KEY", _API_KEY)
    monkeypatch.delenv("WEB_LOGIN_PASSWORD_HASH", raising=False)
    monkeypatch.delenv("WEB_ORIGIN_ALLOWLIST", raising=False)
    engine, _fake = build_test_engine([{"content": "ok"}])
    issued: list[tuple[dict, str]] = []
    engine.host_verify_authority = SimpleNamespace(  # 生产由 factory 装配 HostVerifyAuthority
        audit_dir=(Path(os.environ["LFL_DATA_DIR"]) / "audit").resolve(),
        issue=lambda row, approver: issued.append((row, approver)) or "lane-should-not-issue:00000000",
    )
    app = build_app(engine=engine)
    client = TestClient(app)
    body = {"id": card["id"], "decision": "approved", "expected_sha256": card["command_sha256"]}

    # ① Bearer（AI/自动化通道）不得批准：403，卡保持 pending。
    r = client.post(_REVIEW, headers={"Authorization": f"Bearer {_API_KEY}"}, json=body)
    assert r.status_code == 403 and r.json()["error"] == "human_channel_required"
    assert env["store"].get(card["id"])["status"] == "pending"
    # ② 未登录回环通道：见证卡属 host-grant 类，必须已登录浏览器会话 → 403 零副作用。
    monkeypatch.delenv("WEB_AUTH_REQUIRE")
    try:
        local = TestClient(app, client=("127.0.0.1", 50000))
    except TypeError:  # pragma: no cover - 旧版 Starlette 不支持自定义 peer
        local = TestClient(app)
    r = local.post("http://127.0.0.1" + _REVIEW, json=body)
    assert r.status_code == 403, r.text
    assert r.json()["error"] == "human_auth_required"
    assert env["store"].get(card["id"])["status"] == "pending"
    assert issued == []
    # ③ 已登录浏览器会话批准：路由为见证卡传入 Host 签发回调（authority.issue）。
    monkeypatch.setenv("WEB_AUTH_REQUIRE", "1")
    client.cookies.set(SESSION_COOKIE_NAME, app.state.web_sessions.create(ttl_seconds=3600))
    r = client.post(_REVIEW, json=body)
    assert r.status_code == 200, r.text
    approved = env["store"].get(card["id"])
    assert approved["status"] == "approved" and approved["token"] == ""
    assert approved["verify_receipt_id"] == "lane-should-not-issue:00000000"
    assert len(issued) == 1
    assert issued[0][0]["request_kind"] == WITNESS_KIND
    assert issued[0][1].startswith("web:session:")
    # ④ 旧的外进程卡仍被拒绝（未放宽旧卡验签）。
    foreign = env["store"].get(source["id"])
    r = client.post(_REVIEW, json={"id": source["id"], "decision": "approved",
                                   "expected_sha256": foreign["command_sha256"]})
    assert r.status_code == 409 and "其他进程签名" in r.json()["error"]
    assert len(issued) == 1  # 旧卡在 store 的 P0-5 防线处被拒，未到 Host 签发
    # ⑤ 拒绝不需要 Host 签发：另起一张待审见证卡，人工可随时拒绝且零签发。
    source2 = _foreign_card(env)
    card2 = env["store"].originate_witnessed_verify(
        source_rid=source2["id"], witness_name=_envelope(env, trust, source2))
    r = client.post(_REVIEW, json={"id": card2["id"], "decision": "denied",
                                   "expected_sha256": card2["command_sha256"], "note": "不合并"})
    assert r.status_code == 200, r.text
    assert env["store"].get(card2["id"])["status"] == "denied"
    assert len(issued) == 1


# ── Host 回调契约：测试替身按 HostVerifyAuthority.issue 既有契约实现（仅测试代码）──────


class _HostIssuerContract:
    """见证签发分支的调用契约替身（生产接线必须落在 HostVerifyAuthority 内，设计 v1 D6）。

    与生产 issue() 相同的拒绝顺序：已登录浏览器会话 → 卡型/状态 → 候选复核（复用未改动的
    HostVerifyAuthority._lane：清洁/祖先/同仓库/敏感路径/强密钥/二进制 diff）→ 模型策略 →
    原审查结论按 merge review 同一逐字判据解析并与摘要对账 → R6 阻断义务 → 凭证落账 + 义务行。
    """

    def __init__(self, env: dict, store: EscalationStore, *, answers: dict[str, str]) -> None:
        self.audit_dir = env["audit"]
        self.answers = answers
        self.calls: list[dict] = []
        self._authority = HostVerifyAuthority(
            audit_dir=self.audit_dir, repo_root=env["repo"], runner=None,
            escalation_store=store, reviewer_models_raw=MODEL,
        )

    def issue(self, rec: dict, *, approver: str) -> str:
        self.calls.append(dict(rec))
        if not approver.startswith("web:session:") or len(approver) < 20:
            raise HostVerifyError("human_browser_approval_required")
        if rec.get("request_kind") != WITNESS_KIND or rec.get("status") != "pending":
            raise HostVerifyError("verify_request_not_pending")
        request = rec.get("host_request")
        if not isinstance(request, dict):
            raise HostVerifyError("verify_request_missing_binding")
        lane, _changed, diff = self._authority._lane(str(request.get("host_lane_id") or ""))
        base, head = str(lane["base_main_sha"]), str(lane["head_sha"])
        if hashlib.sha256(diff.encode("utf-8")).hexdigest() != rec["host_witness"]["frozen_diff_sha256"]:
            raise HostVerifyError("review_diff_changed")
        model = str(request.get("host_reviewer_model") or "")
        if model not in self._authority._reviewer_models:
            raise HostVerifyError("review_model_policy_changed")
        child = str(request.get("host_child_id") or "")
        answer = str(self.answers.get(child) or "")
        _parse_review(answer, lane_id=str(lane["lane_id"]), base=base, head=head)
        digest = hashlib.sha256(answer.encode("utf-8")).hexdigest()
        if (request.get("host_review_sha256") != digest
                or (request.get("host_base_sha"), request.get("host_head_sha")) != (base, head)):
            raise HostVerifyError("verify_request_binding_mismatch")
        from llm_loop.tools.escalation import blocking_review_obligations

        if blocking_review_obligations(
            self.audit_dir, lane_id=str(lane["lane_id"]), base=base, head=head,
            pass_child_id=child,
        ):
            raise HostVerifyError("independent_review_obligation_unsettled")
        from llm_loop.introspection.merge_queue import issue_verify_receipt

        row = issue_verify_receipt(
            self.audit_dir / "verify_receipts.jsonl", lane_id=str(lane["lane_id"]),
            base_sha=base, head_sha=head, scope=str(request.get("host_scope") or ""),
            reviewer=model,
            evidence=f"host-review:witness:{child}:{digest}:request:{rec['id']}:approver:{approver}",
        )
        self._authority._record_obligation(
            child, _FrozenReview(
                parent=str(rec.get("session_id") or ""), lane_id=str(lane["lane_id"]), base=base,
                head=head, branch=str(lane["branch"]), worktree=str(lane["worktree"]), model=model,
                diff_sha256=hashlib.sha256(diff.encode("utf-8")).hexdigest(),
                created=time.monotonic(), expires_at="",
            ),
            state=_OBLIGATION_PASS, receipt_ref=str(row["receipt_id"]),
        )
        return str(row["receipt_id"])


def _approve_with(store: EscalationStore, card: dict, issue) -> tuple[dict | None, str]:
    """按生产路由的同款闭包绑定批准者：issue_verify 是单参回调（HostVerifyAuthority.issue 的
    keyword-only approver 由路由侧闭包注入，见 web/routes.py::_decide_escalation_with_host_verify）。"""
    bound = lambda row: issue(row, approver=APPROVER)  # noqa: E731
    return store.decide(card["id"], "approved", channel="web_session", decided_by=APPROVER,
                        expected_sha256=card["command_sha256"], issue_verify=bound)


def _originate_with_pass(env: dict, trust: dict) -> tuple[dict, dict]:
    source = _foreign_card(env, review_sha=hashlib.sha256(_pass_answer(env).encode()).hexdigest())
    _pass_ledger(env)
    card = env["store"].originate_witnessed_verify(
        source_rid=source["id"], witness_name=_envelope(env, trust, source))
    return source, card


def test_host_callback_contract_issues_receipt_inside_the_decision_lock(env, trust):
    store = env["store"]
    _source, card = _originate_with_pass(env, trust)
    host = _HostIssuerContract(env, store, answers={CHILD: _pass_answer(env)})
    state_path = env["audit"] / "escalation_requests.json"

    def observing_issue(rec: dict, *, approver: str) -> str:
        disk = next(r for r in json.loads(state_path.read_text(encoding="utf-8")) if r["id"] == card["id"])
        assert disk["status"] == "pending" and rec["status"] == "pending"  # 同一把锁内：决定尚未落库
        assert not (env["audit"] / "verify_receipts.jsonl").exists()  # 此前零凭证
        assert rec is not card and rec["id"] == card["id"]  # 回调收到的是卡的副本
        return host.issue(rec, approver=approver)

    approved, reason = _approve_with(store, card, observing_issue)

    assert reason == "" and len(host.calls) == 1
    ref = f"{env['lane_id']}:{env['base'][:8]}"
    assert approved["verify_receipt_id"] == ref and "token" not in approved
    receipts = _receipts(env)
    digest = hashlib.sha256(_pass_answer(env).encode()).hexdigest()
    row = receipts[ref]
    assert (row["scope"], row["base_sha"], row["head_sha"], row["reviewer"]) == (
        "local_merge", env["base"], env["head"], MODEL)
    # 证据落在既有白名单前缀族内（merge_queue / review_continuation 无需改动即可识别）。
    assert row["evidence"] == f"host-review:witness:{CHILD}:{digest}:request:{card['id']}:approver:{APPROVER}"
    entry = {"lane_id": env["lane_id"], "base_main_sha": env["base"], "head_sha": env["head"],
             "verify_ref": ref}
    assert check_verify_covers_base(entry, receipts)["verdict"] == "pass"
    drifted = check_verify_covers_base({**entry, "head_sha": "0" * 40}, receipts)
    assert (drifted["verdict"], drifted["reason_code"]) == ("fail", "verify_stale")
    obligations = [json.loads(line) for line in
                   (env["audit"] / "review_obligations.jsonl").read_text(encoding="utf-8").splitlines()
                   if line.strip()]
    issued = [r for r in obligations if r.get("child_id") == CHILD and r.get("receipt_ref") == ref]
    assert issued and issued[-1]["state"] == _OBLIGATION_PASS
    # 重放：已批准的卡不可二次批准，Host 回调不再被调用，凭证不重复。
    again, reason = _approve_with(store, card, host.issue)
    assert again is None and "仅 pending" in reason and len(host.calls) == 1
    assert len(_receipts(env)) == 1


def _never(row: dict, **_kwargs) -> str:
    pytest.fail("复核失败时不得调用 Host 签发回调")


@pytest.mark.parametrize("drift, code", [
    ("worktree_dirty", "lane_worktree_dirty"),
    ("main_advanced", "lane_base_stale"),
    ("blocking_obligation_appears", "independent_review_obligation_unsettled"),
])
def test_drift_after_origination_never_reaches_host_callback(env, trust, drift, code):
    store = env["store"]
    _source, card = _originate_with_pass(env, trust)
    if drift == "worktree_dirty":
        (env["repo"] / "a.py").write_text("VALUE = 3\n", encoding="utf-8")
    elif drift == "main_advanced":
        _git(env["repo"], "checkout", "-q", "main")
        (env["repo"] / "a.py").write_text("VALUE = 9\n", encoding="utf-8")
        _git(env["repo"], "commit", "-qam", "main advanced")
        _git(env["repo"], "checkout", "-q", BRANCH)
    else:
        _ledger(env, {
            "child_id": CHILD, "lane_id": env["lane_id"], "base": env["base"], "head": env["head"],
            "parent": OWNER, "model": MODEL, "state": "pass", "receipt_ref": "",
        }, {"child_id": "subagent_earlier_block", "lane_id": env["lane_id"], "base": env["base"],
            "head": env["head"], "parent": OWNER, "model": MODEL, "state": "in_flight"})
    assert not (env["audit"] / "verify_receipts.jsonl").exists()

    decided, reason = _approve_with(store, card, _never)

    assert decided is None and reason == f"host_verify_issue_failed: {code}", reason
    failed = store.get(card["id"])
    assert failed["status"] == "failed" and failed["last_issue_error"] == code
    assert failed["token"] == "" and not failed.get("verify_receipt_id")
    assert card["id"] not in {r["id"] for r in store.list(status="pending")}
    assert not (env["audit"] / "verify_receipts.jsonl").exists()


@pytest.mark.parametrize("answer_kind, code", [
    ("policy_revoked", "review_model_policy_changed"),
    ("answer_mismatch", "verify_request_binding_mismatch"),
    ("answer_revise", "review_identity_or_verdict_invalid"),
])
def test_host_rejection_settles_terminal_failed_with_zero_receipts(env, trust, monkeypatch,
                                                                    answer_kind, code):
    store = env["store"]
    _source, card = _originate_with_pass(env, trust)
    answer = _pass_answer(env)
    if answer_kind == "answer_mismatch":
        answer = json.dumps(json.loads(answer), indent=1)  # 身份一致但字节不同：摘要对账失败
    elif answer_kind == "answer_revise":
        answer = json.dumps({**json.loads(answer), "verdict": "REVISE", "p1": 1})
    host = _HostIssuerContract(env, store, answers={CHILD: answer})
    if answer_kind == "policy_revoked":  # 运营者撤销了该审查模型：既有证据不再可复用
        monkeypatch.setattr(host._authority, "_reviewer_models", ("glm/other-model",))

    decided, reason = _approve_with(store, card, host.issue)

    assert decided is None and reason == f"host_verify_issue_failed: {code}", reason
    assert len(host.calls) == 1 and store.get(card["id"])["status"] == "failed"
    assert not (env["audit"] / "verify_receipts.jsonl").exists()
    rows = [json.loads(line) for line in
            (env["audit"] / "review_obligations.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()]
    assert not [row for row in rows if row.get("receipt_ref")]  # 未签发 → 无带凭证引用的义务行


def test_time_expiry_between_origination_and_approval_never_reaches_host_callback(env, trust, monkeypatch):
    store = env["store"]
    source = _foreign_card(env, review_sha=hashlib.sha256(_pass_answer(env).encode()).hexdigest())
    card = store.originate_witnessed_verify(
        source_rid=source["id"], witness_name=_envelope(env, trust, source, ttl=30))
    real, real_time = time.time(), module.time
    monkeypatch.setattr(module, "time", SimpleNamespace(
        time=lambda: real + 60, monotonic=time.monotonic, sleep=time.sleep))
    decided, reason = _approve_with(store, card, _never)
    assert decided is None and reason == "host_verify_issue_failed: witness_expired_or_not_yet_valid"
    monkeypatch.setattr(module, "time", real_time)
    assert not (env["audit"] / "verify_receipts.jsonl").exists()


# ── 生产 Host 签发分支：HostVerifyAuthority.issue 的见证再证明（非测试替身）───────────


def _production_host(env: dict, store: EscalationStore) -> HostVerifyAuthority:
    return HostVerifyAuthority(
        audit_dir=env["audit"], repo_root=env["repo"], runner=None,
        escalation_store=store, reviewer_models_raw=MODEL,
    )


def test_production_host_authority_issues_witness_receipt(env, trust):
    store = env["store"]
    _source, card = _originate_with_pass(env, trust)
    host = _production_host(env, store)

    approved, reason = _approve_with(store, card, host.issue)

    ref = f"{env['lane_id']}:{env['base'][:8]}"
    assert reason == "" and approved["verify_receipt_id"] == ref
    receipts = _receipts(env)
    digest = hashlib.sha256(_pass_answer(env).encode()).hexdigest()
    row = receipts[ref]
    assert (row["scope"], row["base_sha"], row["head_sha"], row["reviewer"]) == (
        "local_merge", env["base"], env["head"], MODEL)
    assert row["evidence"] == (
        f"host-review:witness:{CHILD}:{digest}:request:{card['id']}:approver:{APPROVER}")
    entry = {"lane_id": env["lane_id"], "base_main_sha": env["base"],
             "head_sha": env["head"], "verify_ref": ref}
    assert check_verify_covers_base(entry, receipts)["verdict"] == "pass"
    obligations = [json.loads(line) for line in
                   (env["audit"] / "review_obligations.jsonl").read_text(encoding="utf-8").splitlines()
                   if line.strip()]
    issued = [r for r in obligations if r.get("child_id") == CHILD and r.get("receipt_ref") == ref]
    assert issued and issued[-1]["state"] == _OBLIGATION_PASS
    # 白名单同步：_issued_merge_receipt 以既有正则/模型白名单识别 witness 证据并复用。
    lane = LaneStore(env["audit"]).get(env["lane_id"])
    existing = host._issued_merge_receipt(lane)
    assert existing is not None and existing["existing_receipt"] is True


def test_production_witness_issue_rejects_policy_revoked_model(env, trust):
    store = env["store"]
    _source, card = _originate_with_pass(env, trust)
    host = HostVerifyAuthority(
        audit_dir=env["audit"], repo_root=env["repo"], runner=None,
        escalation_store=store, reviewer_models_raw="glm/other-model",
    )

    decided, reason = _approve_with(store, card, host.issue)

    assert decided is None
    assert reason == "host_verify_issue_failed: review_model_policy_changed", reason
    assert store.get(card["id"])["status"] == "failed"
    assert not (env["audit"] / "verify_receipts.jsonl").exists()


def test_production_witness_issue_rejects_blocking_obligation(env, trust):
    store = env["store"]
    _source, card = _originate_with_pass(env, trust)
    # 同候选追加「更晚的阻断态」义务行：后续 PASS 不覆盖旧 BLOCK 义务。
    with (env["audit"] / "review_obligations.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({
            "child_id": CHILD, "lane_id": env["lane_id"], "base": env["base"],
            "head": env["head"], "parent": OWNER, "model": MODEL,
            "state": "revise_or_fail", "receipt_ref": "",
        }) + "\n")
    host = _production_host(env, store)

    decided, reason = _approve_with(store, card, host.issue)

    assert decided is None
    assert reason == "host_verify_issue_failed: independent_review_obligation_unsettled", reason
    assert store.get(card["id"])["status"] == "failed"
    assert not (env["audit"] / "verify_receipts.jsonl").exists()


def test_production_witness_issue_settles_stale_in_flight_with_later_source_pass(env, trust):
    """进程重启遗留 in_flight：来源 child 的严格更晚 PASS 行结清，见证签发恢复（仍走人工批准）。"""
    store = env["store"]
    source = _foreign_card(env, review_sha=hashlib.sha256(_pass_answer(env).encode()).hexdigest())
    _ledger(env,
            {"child_id": "subagent-stale-old", "lane_id": env["lane_id"], "base": env["base"],
             "head": env["head"], "parent": OWNER, "model": MODEL, "state": "in_flight",
             "recorded_at": "2026-12-20T21:44:22+08:00"},
            {"child_id": CHILD, "lane_id": env["lane_id"], "base": env["base"],
             "head": env["head"], "parent": OWNER, "model": MODEL, "state": "pass",
             "receipt_ref": "", "recorded_at": "2026-12-20T22:26:59+08:00"})
    card = store.originate_witnessed_verify(
        source_rid=source["id"], witness_name=_envelope(env, trust, source))
    host = _production_host(env, store)

    approved, reason = _approve_with(store, card, host.issue)

    assert reason == "" and approved is not None
    assert approved["verify_receipt_id"] == f"{env['lane_id']}:{env['base'][:8]}"
    assert len(_receipts(env)) == 1
