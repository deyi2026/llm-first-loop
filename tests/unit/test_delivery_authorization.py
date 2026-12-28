"""交付授权包账本/工具/审批生命周期单测（RULE-AI-39）。"""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from llm_loop.core.autonomy_mandate import AutonomyMandateStore
from llm_loop.core.delivery_authorization import (
    DeliveryAuthorizationError,
    DeliveryAuthorizationStore,
    is_path_under_roots,
    normalize_capabilities,
)
from llm_loop.core.message import ToolResultStatus
from llm_loop.core.run_context import current_session_id
from llm_loop.core.trace_leak.ingress_token import (
    current_ingress_session_id,
    current_ingress_token,
    delegate_ingress,
    issue_test_ingress,
)
from llm_loop.introspection.goal import GoalStore


def _env(tmp_path: Path):
    audit = tmp_path / "audit"
    goal_store = GoalStore(str(audit))
    goal = goal_store.create("授权包测试目标", session_id="s1")
    generation = GoalStore.generation_of(goal_store.get(goal.id))
    mandate = AutonomyMandateStore(str(audit)).issue(
        session_id="s1",
        goal_id=goal.id,
        goal_generation=generation,
        issuer={"human": True, "channel": "test"},
    )
    return audit, goal, generation, mandate


def _request(store: DeliveryAuthorizationStore, goal, generation, mandate, caps=None, **kw):
    return store.request(
        session_id="s1",
        goal_id=goal.id,
        goal_generation=generation,
        mandate_id=mandate["mandate_id"],
        capabilities=caps or {"browser": {"upload_roots": [str(Path("/tmp").resolve())]}},
        reason="用户一次授权",
        **kw,
    )


def test_request_approve_resolve_and_audit(tmp_path):
    audit, goal, generation, mandate = _env(tmp_path)
    store = DeliveryAuthorizationStore(str(audit))
    rec = _request(store, goal, generation, mandate)
    assert rec["status"] == "requested"
    assert store.resolve_active(session_id="s1") is None
    approved = store.approve(rec["envelope_id"], channel="web", approved_by="tester")
    assert approved["status"] == "active"
    got = store.resolve_active(
        session_id="s1", goal_id=goal.id, goal_generation=generation,
        mandate_id=mandate["mandate_id"],
    )
    assert got and got["envelope_id"] == rec["envelope_id"]
    assert got["capabilities"]["browser"]["upload_roots"]
    store.record_use(rec["envelope_id"], "browser", "upload", detail="x", session_id="s1")
    audit_lines = (audit / "delivery_authorization_audit.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(audit_lines) == 1
    assert json.loads(audit_lines[0])["envelope_id"] == rec["envelope_id"]
    listed = store.list_for_session("s1")
    assert listed[-1]["effective_state"] == "active"


@pytest.mark.parametrize(
    "caps",
    [
        {"git_push": True},
        {"payment": {"amount": 1}},
        {"terminal": {"extra_write_roots": ["relative/path"]}},
        {"terminal": {"extra_write_roots": ["/"]}},
        {"terminal": {"extra_write_roots": ["/a/../b"]}},
        {"desktop": {"write": True, "apps": []}},
        {"desktop": {"write": True, "apps": ["com.apple.finder"], "extra": 1}},
        {"browser": {"origins": ["*"]}},
        {"browser": {"origins": ["https://a.com/path"]}},
        {"local_integration": {"restart_services": ["db"]}},
        {"super_agent": {"auto_confirm_plan": "yes"}},
        {"unknown": {}},
        {},
    ],
)
def test_capability_validation_rejects_hard_boundaries(caps):
    with pytest.raises(DeliveryAuthorizationError):
        normalize_capabilities(caps)


def test_expired_revoked_and_mandate_invalid_fail_closed(tmp_path):
    audit, goal, generation, mandate = _env(tmp_path)
    store = DeliveryAuthorizationStore(str(audit))
    rec = _request(store, goal, generation, mandate, expires_in_days=1)
    store.approve(rec["envelope_id"])
    exp_ts = rec["expires_at_ts"]
    assert store.resolve_active(session_id="s1", now=exp_ts + 1) is None
    store.revoke(rec["envelope_id"], reason="free binding")
    # 撤销后立即失效；重复批准同一 active 申请被拒
    rec2 = _request(store, goal, generation, mandate)
    store.approve(rec2["envelope_id"])
    with pytest.raises(DeliveryAuthorizationError):
        store.approve(rec2["envelope_id"])
    store.revoke(rec2["envelope_id"], reason="test")
    assert store.resolve_active(session_id="s1") is None
    # 旧的第一张已过期；重开一张验证 mandate 撤销连带失效
    rec3 = _request(store, goal, generation, mandate)
    store.approve(rec3["envelope_id"])
    assert store.resolve_active(session_id="s1") is not None
    assert store.revoke_for_mandate(mandate["mandate_id"], reason="mandate_revoked") == 1
    assert store.resolve_active(session_id="s1") is None


def test_binding_mismatch_and_tamper_fail_closed(tmp_path):
    audit, goal, generation, mandate = _env(tmp_path)
    store = DeliveryAuthorizationStore(str(audit))
    rec = _request(store, goal, generation, mandate)
    with pytest.raises(DeliveryAuthorizationError):
        store.approve(rec["envelope_id"], canonical_sha256="0" * 64)
    store.approve(rec["envelope_id"])
    assert store.resolve_active(session_id="s2") is None
    assert store.resolve_active(session_id="s1", goal_id="GOAL-other") is None
    # 篡改账本记录 → 签名校验失败（fail-closed）
    path = audit / "delivery_authorizations.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data[0]["capabilities"] = {"desktop": {"write": True, "apps": ["com.apple.finder"]}}
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(DeliveryAuthorizationError):
        store.list_for_session("s1")
    assert store.resolve_active(session_id="s1") is None


def test_is_path_under_roots_rejects_symlink_escape(tmp_path):
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("x", encoding="utf-8")
    (allowed / "link").symlink_to(outside)
    assert is_path_under_roots(allowed / "ok.txt", [str(allowed)]) is True
    assert is_path_under_roots(allowed / "link" / "secret.txt", [str(allowed)]) is False
    assert is_path_under_roots("/etc/passwd", ["/"]) is False


def _bind_ingress(session: str, token):
    return [
        current_session_id.set(session),
        current_ingress_session_id.set(session),
        current_ingress_token.set(token),
    ]


def _reset(tokens):
    current_ingress_token.reset(tokens[2])
    current_ingress_session_id.reset(tokens[1])
    current_session_id.reset(tokens[0])


def test_authorize_tool_requires_human_ingress_and_creates_pending_only(tmp_path):
    from llm_loop.introspection.tools_autonomy import (
        run_autonomy_authorize,
        run_autonomy_status,
    )

    audit, goal, generation, mandate = _env(tmp_path)
    host = SimpleNamespace(audit_dir=str(audit))
    caps = {"browser": {"upload_roots": [str(audit.resolve())]}}
    # 无 ingress → 拒绝
    tokens = _bind_ingress("s1", None)
    try:
        assert run_autonomy_authorize(None, host, {"action": "request", "capabilities": caps, "reason": "r"}).status == ToolResultStatus.UNAUTHORIZED
    finally:
        _reset(tokens)
    # 委派 ingress → 拒绝
    tokens = _bind_ingress("s1", delegate_ingress(issue_test_ingress(), entry="wake"))
    try:
        assert run_autonomy_authorize(None, host, {"action": "request", "capabilities": caps, "reason": "r"}).status == ToolResultStatus.UNAUTHORIZED
    finally:
        _reset(tokens)
    # 真人同会话 → 只生成待批，不生效
    tokens = _bind_ingress("s1", issue_test_ingress())
    try:
        res = run_autonomy_authorize(None, host, {"action": "request", "capabilities": caps, "reason": "用户同意一次授权"})
        assert res.status == ToolResultStatus.SUCCESS, res.content
        assert "待用户批准" in res.content
        assert "request_id=" in res.content
        store = DeliveryAuthorizationStore(str(audit))
        recs = store.list_for_session("s1")
        assert len(recs) == 1 and recs[0]["effective_state"] == "requested"
        assert store.resolve_active(session_id="s1") is None
        status = run_autonomy_status(None, host, {})
        assert status.status == ToolResultStatus.SUCCESS
        assert "requested" in status.content
    finally:
        _reset(tokens)


def test_authorize_tool_rejects_without_mandate(tmp_path):
    from llm_loop.introspection.tools_autonomy import run_autonomy_authorize

    audit = tmp_path / "audit"
    GoalStore(str(audit)).create("无 mandate 目标", session_id="s1")
    host = SimpleNamespace(audit_dir=str(audit))
    tokens = _bind_ingress("s1", issue_test_ingress())
    try:
        res = run_autonomy_authorize(
            None,
            host,
            {
                "action": "request",
                "capabilities": {"browser": {"upload_roots": [str(audit)]}},
                "reason": "r",
            },
        )
        assert res.status == ToolResultStatus.FAILURE
        assert "mandate" in res.content
    finally:
        _reset(tokens)



def test_approve_and_projection_reject_when_mandate_revoked(tmp_path):
    audit, goal, generation, mandate = _env(tmp_path)
    store = DeliveryAuthorizationStore(str(audit))
    rec = _request(store, goal, generation, mandate)
    AutonomyMandateStore(str(audit)).revoke(mandate["mandate_id"], reason="test_revoke")
    with pytest.raises(DeliveryAuthorizationError, match="mandate"):
        store.approve(rec["envelope_id"], channel="web", approved_by="tester")
    listed = {row["envelope_id"]: row for row in store.list_for_session("s1")}
    assert listed[rec["envelope_id"]]["effective_state"] == "invalidated"
