"""终端沙盒额外可写根 + host_access 授权包自动签发放行/应拦单测。"""

import os
from pathlib import Path

import pytest

from llm_loop.core.autonomy_mandate import AutonomyMandateStore
from llm_loop.core.delivery_authorization import DeliveryAuthorizationStore
from llm_loop.core.run_context import current_session_id
from llm_loop.introspection.goal import GoalStore


def _active_env(audit: Path, caps: dict):
    gs = GoalStore(str(audit))
    goal = gs.create("终端授权门测试", session_id="s1")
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
    return goal, gen, mandate, store, rec


def test_terminal_extra_write_roots_resolved_only_with_valid_envelope(tmp_path):
    from llm_loop.tools.builtin.execute_command import ExecuteCommandTool

    audit = tmp_path / "audit"
    allowed = tmp_path / "allowed_root"
    allowed.mkdir()
    gs = GoalStore(str(audit))
    goal = gs.create("目标", session_id="s1")
    gen = GoalStore.generation_of(gs.get(goal.id))
    mandate = AutonomyMandateStore(str(audit)).issue(
        session_id="s1", goal_id=goal.id, goal_generation=gen,
        issuer={"human": True, "channel": "test"},
    )
    tool = ExecuteCommandTool(safety_audit_dir=str(audit))
    token = current_session_id.set("s1")
    try:
        assert tool._delivery_terminal_authorization() == ([], "")
        store = DeliveryAuthorizationStore(str(audit))
        rec = store.request(
            session_id="s1", goal_id=goal.id, goal_generation=gen,
            mandate_id=mandate["mandate_id"],
            capabilities={"terminal": {"extra_write_roots": [str(allowed)]}},
            reason="需要写工作区外目录",
        )
        # pending 不生效
        assert tool._delivery_terminal_authorization() == ([], "")
        store.approve(rec["envelope_id"])
        roots, env_id = tool._delivery_terminal_authorization()
        assert roots == [str(allowed)]
        assert env_id == rec["envelope_id"]
        # 撤销后立即失效
        store.revoke(rec["envelope_id"], reason="test")
        assert tool._delivery_terminal_authorization() == ([], "")
    finally:
        current_session_id.reset(token)


def test_apply_sandbox_policy_passes_envelope_roots(monkeypatch, tmp_path):
    from llm_loop.tools.builtin.execute_command import ExecuteCommandTool, _CommandSpec

    audit = tmp_path / "audit"
    allowed = tmp_path / "allowed_root"
    allowed.mkdir()
    _active_env(audit, {"terminal": {"extra_write_roots": [str(allowed)]}})
    seen: dict = {}

    import llm_loop.tools.sandbox as sandbox_mod

    def fake_argv(cmd, workdir, **kwargs):
        seen.update(kwargs)
        return (["fake-sandbox", cmd], "fake-note")

    monkeypatch.setattr(sandbox_mod, "sandbox_argv", fake_argv)
    tool = ExecuteCommandTool(safety_audit_dir=str(audit), sandbox_mode="sandbox-exec")
    spec = _CommandSpec("echo hi", None, "shell", False, False, False, "echo hi")
    token = current_session_id.set("s1")
    try:
        out = tool._apply_sandbox_policy(spec, str(tmp_path), lambda s: s)
    finally:
        current_session_id.reset(token)
    assert not isinstance(out, tuple) or not hasattr(out, "status")
    argv, note = out
    assert argv == ["fake-sandbox", "echo hi"]
    assert seen.get("writable_roots") == [str(allowed)]
    assert "delivery_authorization:" in note
    # 无 envelope 时 writable_roots 为空（默认权限不放宽）
    seen.clear()
    store = DeliveryAuthorizationStore(str(audit))
    for rec in store.list_for_session("s1"):
        if rec.get("effective_state") == "active":
            store.revoke(rec["envelope_id"], reason="test")
    token = current_session_id.set("s1")
    try:
        out2 = tool._apply_sandbox_policy(spec, str(tmp_path), lambda s: s)
    finally:
        current_session_id.reset(token)
    assert seen.get("writable_roots") == []
    assert out2[0] == ["fake-sandbox", "echo hi"]


def test_host_access_auto_grants_inside_envelope_and_falls_back_outside(monkeypatch, tmp_path):
    from llm_loop.tools.builtin.host_access import HostAccessRequestTool
    from llm_loop.tools.escalation import EscalationStore

    # 使用真实路径，避免 /private/tmp 与 /tmp 的 realpath 差异触发校验拒绝
    real_tmp = Path(os.path.realpath(tmp_path))
    host_file = real_tmp / "host_data.txt"
    host_file.write_text("hello", encoding="utf-8")
    outside_file = real_tmp / "outside.txt"
    outside_file.write_text("outside", encoding="utf-8")

    audit = real_tmp / "audit"
    _active_env(
        audit,
        {"terminal": {"host_files": [{"path": str(host_file), "mode": "write"}]}},
    )
    home = real_tmp / "grant_home"
    home.mkdir(mode=0o700)
    monkeypatch.setattr(
        "llm_loop.tools.escalation.host_grant_store_home", lambda: home
    )
    store = EscalationStore(str(audit / "escalation_requests.json"))
    tool = HostAccessRequestTool(store)
    token = current_session_id.set("s1")
    try:
        res = tool.execute(
            path=str(host_file),
            operation="write",
            command="echo ok",
            justification="需要写授权包内的宿主文件",
            ttl_seconds=60,
        )
        assert res.status.value == "success", res.content
        assert "授权包自动放行" in res.content
        assert "grant_id=" in res.content
        # 未创建待人工审批请求
        assert store.list(status="pending") == []
        audit_lines = (audit / "delivery_authorization_audit.jsonl").read_text(encoding="utf-8").splitlines()
        assert any("host_access_request" in line for line in audit_lines)
        # 范围外文件仍走人工申请，不被 envelope 放行
        res2 = tool.execute(
            path=str(outside_file),
            operation="write",
            command="echo outside",
            justification="范围外文件必须人工审批",
            ttl_seconds=60,
        )
        assert res2.status.value == "success", res2.content
        assert "已提交" in res2.content
        assert len(store.list(status="pending")) == 1
    finally:
        current_session_id.reset(token)


def test_symlink_root_and_unimplemented_read_roots_rejected(tmp_path):
    from llm_loop.core.delivery_authorization import (
        DeliveryAuthorizationError,
        normalize_capabilities,
    )

    real_dir = tmp_path / "real_dir"
    real_dir.mkdir()
    link_dir = tmp_path / "link_dir"
    link_dir.symlink_to(real_dir)
    with pytest.raises(DeliveryAuthorizationError):
        normalize_capabilities({"terminal": {"extra_write_roots": [str(link_dir)]}})
    real_file = tmp_path / "real.txt"
    real_file.write_text("x", encoding="utf-8")
    link_file = tmp_path / "link.txt"
    link_file.symlink_to(real_file)
    with pytest.raises(DeliveryAuthorizationError):
        normalize_capabilities(
            {"terminal": {"host_files": [{"path": str(link_file), "mode": "write"}]}}
        )
    with pytest.raises(DeliveryAuthorizationError):
        normalize_capabilities(
            {"terminal": {"extra_read_roots": [str(real_dir)]}}
        )


def test_e6_guard_blocks_even_with_active_envelope(tmp_path):
    from llm_loop.tools.builtin.execute_command import ExecuteCommandTool

    audit = tmp_path / "audit"
    allowed = tmp_path / "allowed_root"
    allowed.mkdir()
    _active_env(audit, {"terminal": {"extra_write_roots": [str(allowed)]}})
    tool = ExecuteCommandTool(safety_audit_dir=str(audit))
    decision = tool._guard().guard(
        "execute_command", {"command": "rm -rf /"}, workdir=str(tmp_path)
    )
    assert decision is not None and decision.blocked


def test_apply_sandbox_policy_fail_closed_on_non_sandbox_exec_backend(tmp_path):
    from llm_loop.tools.builtin.execute_command import ExecuteCommandTool, _CommandSpec

    audit = tmp_path / "audit"
    allowed = tmp_path / "allowed_root"
    allowed.mkdir()
    _active_env(audit, {"terminal": {"extra_write_roots": [str(allowed)]}})
    tool = ExecuteCommandTool(safety_audit_dir=str(audit), sandbox_mode="bwrap")
    spec = _CommandSpec("echo hi", None, "shell", False, False, False, "echo hi")
    token = current_session_id.set("s1")
    try:
        out = tool._apply_sandbox_policy(spec, str(tmp_path), lambda s: s)
    finally:
        current_session_id.reset(token)
    assert not isinstance(out, tuple)
    assert out.status.value == "error"
    assert out.error_type == "delivery_sandbox_backend_unsupported"

