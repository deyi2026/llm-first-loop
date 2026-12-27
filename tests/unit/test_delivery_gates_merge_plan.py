"""merge verify_ref 自动签发 + 任务中心计划自动确认门禁单测（RULE-AI-39）。"""

from pathlib import Path
from types import SimpleNamespace

import pytest

from llm_loop.core.autonomy_mandate import AutonomyMandateStore
from llm_loop.core.delivery_authorization import DeliveryAuthorizationStore
from llm_loop.introspection.goal import GoalStore


def _envelope(audit: Path, caps: dict):
    gs = GoalStore(str(audit))
    goal = gs.create("合并/计划门测试", session_id="s1")
    gen = GoalStore.generation_of(gs.get(goal.id))
    mandate = AutonomyMandateStore(str(audit)).issue(
        session_id="s1",
        goal_id=goal.id,
        goal_generation=gen,
        issuer={"human": True, "channel": "test"},
    )
    store = DeliveryAuthorizationStore(str(audit))
    rec = store.request(
        session_id="s1",
        goal_id=goal.id,
        goal_generation=gen,
        mandate_id=mandate["mandate_id"],
        capabilities=caps,
        reason="用户一次授权",
    )
    store.approve(rec["envelope_id"])
    return store, rec


def _pending_verify_request(store):
    return store.create(
        tool_name="verify_receipt_issue",
        command="[host-verify-receipt] lane=L base=b head=h child=c review_sha256=d scope=",
        justification="独立 Reviewer PASS；请求 Host 签发验证凭证",
        session_id="s1",
        kind="verify_receipt",
        extra={
            "host_lane_id": "L",
            "host_base_sha": "b",
            "host_head_sha": "h",
            "host_child_id": "c",
            "host_review_sha256": "d",
            "host_scope": "",
        },
    )


def test_escalation_decide_requires_envelope_for_delivery_authorization_channel(tmp_path):
    from llm_loop.tools.escalation import EscalationStore

    audit = tmp_path / "audit"
    audit.mkdir()
    estore = EscalationStore(str(audit / "escalation_requests.json"))
    rec = _pending_verify_request(estore)
    rid = str(rec["id"])

    # 无 envelope：非 web_session 通道一律拒绝
    decided, reason = estore.decide(
        rid,
        "approved",
        decided_by="delivery_authorization:FAKE",
        channel="delivery_authorization",
        issue_verify=lambda row: "VR-FAKE",
    )
    assert decided is None and reason == "delivery_authorization_required"
    # 其他非人工渠道仍 human_auth_required
    decided2, reason2 = estore.decide(
        rid,
        "approved",
        decided_by="robot:1",
        channel="bot",
        issue_verify=lambda row: "VR-FAKE",
    )
    assert decided2 is None and reason2 == "human_auth_required"

    store, env = _envelope(audit, {"local_integration": {"merge_to_main": True}})
    env_id = env["envelope_id"]
    # approver id 不匹配 → 仍拒绝
    decided3, reason3 = estore.decide(
        rid,
        "approved",
        decided_by="delivery_authorization:WRONG",
        channel="delivery_authorization",
        issue_verify=lambda row: "VR-FAKE",
    )
    assert decided3 is None and reason3 == "delivery_authorization_required"
    # 正确 envelope → 同一 decide 路径批准并落 verify_receipt_id
    decided4, reason4 = estore.decide(
        rid,
        "approved",
        decided_by=f"delivery_authorization:{env_id}",
        channel="delivery_authorization",
        issue_verify=lambda row: "VR-OK",
    )
    assert reason4 == ""
    assert decided4 is not None
    assert decided4["status"] == "approved"
    assert decided4["verify_receipt_id"] == "VR-OK"


def test_verify_receipt_request_tool_auto_issues_only_with_merge_envelope(tmp_path):
    from llm_loop.introspection.host_verify_issuer import VerifyReceiptRequestTool
    from llm_loop.tools.escalation import EscalationStore

    audit = tmp_path / "audit"
    audit.mkdir()
    estore = EscalationStore(str(audit / "escalation_requests.json"))

    class FakeAuthority:
        def __init__(self) -> None:
            self.audit_dir = audit
            self.escalation_store = estore
            self.approver = ""

        def request(self, *, lane_id: str, child_id: str, scope: str = ""):
            return _pending_verify_request(estore)

        def issue(self, rec: dict, *, approver: str) -> str:
            self.approver = approver
            return "VR-AUTO"

    # 无 envelope：保持待人工审批，不签发
    auth0 = FakeAuthority()
    out0 = VerifyReceiptRequestTool(auth0).execute(lane_id="L", child_id="c")
    assert out0.status.value == "success"
    assert "待人工审批" in out0.content

    store, env = _envelope(audit, {"local_integration": {"merge_to_main": True}})
    auth = FakeAuthority()
    out = VerifyReceiptRequestTool(auth).execute(lane_id="L", child_id="c")
    assert out.status.value == "success", out.content
    assert "授权包自动放行" in out.content
    assert "verify_ref=VR-AUTO" in out.content
    assert auth.approver == f"delivery_authorization:{env['envelope_id']}"
    audit_lines = (audit / "delivery_authorization_audit.jsonl").read_text(encoding="utf-8").splitlines()
    assert any("merge_verify_ref" in line for line in audit_lines)


def test_host_verify_issue_delivery_approver_validation(tmp_path):
    from llm_loop.introspection.host_verify_issuer import HostVerifyAuthority, HostVerifyError

    audit = tmp_path / "audit"
    audit.mkdir()
    authority = object.__new__(HostVerifyAuthority)
    authority.audit_dir = audit
    rec = {
        "request_kind": "verify_receipt",
        "status": "pending",
        "session_id": "s1",
        "host_request": None,
    }
    # 随机 approver 仍要求人工浏览器身份
    with pytest.raises(HostVerifyError) as exc:
        authority.issue(rec, approver="not-a-human")
    assert str(exc.value) == "human_browser_approval_required"
    # delivery_authorization 前缀但无有效 envelope → 拒绝
    with pytest.raises(HostVerifyError) as exc2:
        authority.issue(rec, approver="delivery_authorization:FAKE")
    assert str(exc2.value) == "delivery_authorization_required"
    # 有效 envelope 通过 approver 门，但仍走原有绑定校验（缺 host_request 被拒）
    _store, env = _envelope(audit, {"local_integration": {"merge_to_main": True}})
    with pytest.raises(HostVerifyError) as exc3:
        authority.issue(rec, approver=f"delivery_authorization:{env['envelope_id']}")
    assert str(exc3.value) == "verify_request_missing_binding"


def test_plan_auto_confirm_authorization_gate(monkeypatch, tmp_path):
    from llm_loop.web import plan_dispatch

    audit = tmp_path / "audit"
    engine = SimpleNamespace(settings=SimpleNamespace(data_dir=str(tmp_path)))
    # 无 envelope：不授权
    assert plan_dispatch.plan_auto_confirm_authorization(engine, "s1") is None
    with pytest.raises(ValueError, match="delivery_authorization_required"):
        plan_dispatch.confirm_plan_auto(
            engine, "0" * 32, "目标", [], "0" * 64, session_id="s1"
        )
    store, env = _envelope(audit, {"super_agent": {"auto_confirm_plan": True}})
    got = plan_dispatch.plan_auto_confirm_authorization(engine, "s1")
    assert got and got["envelope_id"] == env["envelope_id"]
    # 复用同一 confirm_plan 校验路径并记录授权依据
    calls = {}

    def fake_confirm(engine_, op, objective, tasks, scope):
        calls["args"] = (op, objective, tasks, scope)
        return {"id": "GOAL-PLAN-" + op, "status": "active"}

    monkeypatch.setattr(plan_dispatch, "confirm_plan", fake_confirm)
    parent = plan_dispatch.confirm_plan_auto(
        engine, "a" * 32, "目标", [{"id": "T1"}], "b" * 64, session_id="s1"
    )
    assert parent["id"] == "GOAL-PLAN-" + "a" * 32
    assert calls["args"] == ("a" * 32, "目标", [{"id": "T1"}], "b" * 64)
    audit_lines = (audit / "delivery_authorization_audit.jsonl").read_text(encoding="utf-8").splitlines()
    assert any("plan_confirm" in line for line in audit_lines)
    # 撤销后不再自动确认
    store.revoke(env["envelope_id"], reason="test")
    assert plan_dispatch.plan_auto_confirm_authorization(engine, "s1") is None


def test_delivery_authorization_channel_scope_is_verify_receipt_only(tmp_path):
    from llm_loop.introspection.host_verify_issuer import HostVerifyAuthority, HostVerifyError
    from llm_loop.tools.escalation import EscalationStore

    audit = tmp_path / "audit"
    audit.mkdir()
    estore = EscalationStore(str(audit / "escalation_requests.json"))
    rec = estore.create(
        tool_name="obligation_settle",
        command="settle obligation",
        justification="test",
        session_id="s1",
        kind="obligation_settle",
        extra={},
    )
    _store, env = _envelope(audit, {"local_integration": {"merge_to_main": True}})
    decided, reason = estore.decide(
        str(rec["id"]),
        "approved",
        decided_by=f"delivery_authorization:{env['envelope_id']}",
        channel="delivery_authorization",
        issue_verify=lambda row: "X",
    )
    assert decided is None and reason == "human_auth_required"

    authority = object.__new__(HostVerifyAuthority)
    authority.audit_dir = audit
    decoy = {
        "request_kind": "decoy",
        "status": "pending",
        "session_id": "s1",
        "host_request": {},
    }
    with pytest.raises(HostVerifyError) as exc:
        authority.issue(decoy, approver=f"delivery_authorization:{env['envelope_id']}")
    assert str(exc.value) == "delivery_authorization_required"


def test_resolve_active_rejects_wrong_generation(tmp_path):
    audit = tmp_path / "audit"
    store, env = _envelope(audit, {"super_agent": {"auto_confirm_plan": True}})
    got = store.resolve_active(session_id="s1", goal_generation="gen-wrong")
    assert got is None
    assert store.resolve_active(session_id="s1") is not None

