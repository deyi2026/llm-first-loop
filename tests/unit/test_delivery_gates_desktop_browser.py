"""桌面操控/浏览器门禁的授权包放行与硬边界应拦单测。"""

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from llm_loop.core.autonomy_mandate import AutonomyMandateStore
from llm_loop.core.delivery_authorization import DeliveryAuthorizationStore
from llm_loop.core.run_context import current_session_id
from llm_loop.introspection.goal import GoalStore


def _envelope(tmp_path: Path, caps: dict):
    audit = tmp_path / "audit"
    gs = GoalStore(str(audit))
    goal = gs.create("桌面/浏览器门测试", session_id="s1")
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
    return audit, store, rec


def test_desktop_writes_gate_envelope_and_exec_mode_boundary(tmp_path):
    from llm_loop.tools.builtin.desktop_operate import DesktopOperateTool, _ActFlow

    audit, store, rec = _envelope(
        tmp_path,
        {"desktop": {"write": True, "apps": ["com.google.Chrome"]}},
    )
    tool = DesktopOperateTool(
        writes_enabled=False,
        session_id_getter=lambda: "s1",
        audit_dir=str(audit),
    )

    def _flow(bundle: str) -> _ActFlow:
        return _ActFlow(
            do="click",
            options={},
            backend=None,
            base={},
            started=0.0,
            window=SimpleNamespace(bundle_id=bundle),
            audit={},
        )

    flow = _flow("com.google.Chrome")
    assert tool._gate_writes_switch(flow) is None
    assert flow.audit.get("authorization") == f"envelope:{rec['envelope_id']}"
    # 未列入 app 白名单：仍 writes_disabled
    bad = tool._gate_writes_switch(_flow("com.apple.Safari"))
    assert bad is not None and "writes_disabled" in bad.content
    # 撤销后立即恢复 writes_disabled
    store.revoke(rec["envelope_id"], reason="test")
    revoked = tool._gate_writes_switch(_flow("com.google.Chrome"))
    assert revoked is not None and "writes_disabled" in revoked.content
    # EXEC_MODE 是独立硬边界：即使有 envelope 仍拒（已撤销场景下单独验证门函数）
    _envelope(tmp_path, {"desktop": {"write": True, "apps": ["com.google.Chrome"]}})
    tool2 = DesktopOperateTool(
        writes_enabled=False,
        exec_mode="blocked",
        session_id_getter=lambda: "s1",
        audit_dir=str(audit),
    )
    flow2 = _flow("com.google.Chrome")
    assert tool2._gate_writes_switch(flow2) is None
    refused = tool2._gate_exec_mode(flow2)
    assert refused is not None and "exec_mode_blocked" in refused.content


def test_browser_upload_roots_and_origin_policy(monkeypatch, tmp_path):
    import shutil
    import tempfile

    from llm_loop.browser import action

    real_tmp = Path(os.path.realpath(tmp_path))
    # pytest cwd = tmp_path（默认上传根）；授权包根与范围外目录都放到 cwd 之外
    allowed_root = real_tmp.parent / (real_tmp.name + "-browser-allowed")
    allowed_root.mkdir()
    inside = allowed_root / "file.txt"
    inside.write_text("ok", encoding="utf-8")
    outside_dir = Path(tempfile.mkdtemp(prefix="lfl-browser-outside-"))
    outside = outside_dir / "browser_outside.txt"
    outside.write_text("no", encoding="utf-8")
    audit, store, rec = _envelope(
        real_tmp,
        {"browser": {"upload_roots": [str(allowed_root)], "origins": ["https://allowed.example"]}},
    )
    monkeypatch.setattr(
        "llm_loop.config.load_settings",
        lambda: SimpleNamespace(audit_dir=str(audit)),
    )
    token = current_session_id.set("s1")
    try:
        # 授权包根内允许，根外仍 path_not_allowed
        assert action.upload_paths_policy_error([str(inside)]) is None
        assert action.upload_paths_policy_error([str(outside)]) == "path_not_allowed"
        roots, origins, env_id = action.delivery_browser_capabilities("s1")
        assert roots == [str(allowed_root)]
        assert origins == ["https://allowed.example"]
        assert env_id == rec["envelope_id"]
        # 撤销后不再扩根/origin
        store.revoke(rec["envelope_id"], reason="test")
        assert action.upload_paths_policy_error([str(inside)]) == "path_not_allowed"
        roots2, origins2, env_id2 = action.delivery_browser_capabilities("s1")
        assert roots2 == [] and origins2 == [] and env_id2 == ""
    finally:
        current_session_id.reset(token)
        shutil.rmtree(allowed_root, ignore_errors=True)
        shutil.rmtree(outside_dir, ignore_errors=True)


def test_browser_origin_gate_rejects_disallowed_navigate(monkeypatch, tmp_path):
    from llm_loop.browser.action import url_origin
    from llm_loop.tools.builtin.browser_semantic_operation import (
        BrowserSemanticOperationContractError,
        BrowserSemanticOperationTool,
    )

    audit, _store, _rec = _envelope(
        tmp_path,
        {"browser": {"origins": ["https://allowed.example"]}},
    )
    monkeypatch.setattr(
        "llm_loop.config.load_settings",
        lambda: SimpleNamespace(audit_dir=str(audit)),
    )
    perception = SimpleNamespace(
        latest_world_version=lambda sid: None,
        store=SimpleNamespace(load_snapshot_bundle=lambda sid, ver: {}),
    )
    tool = BrowserSemanticOperationTool(
        perception=perception,
        capture_backend=None,
        semantic_execute=None,
        receipt_store=None,
        session_id_getter=lambda: "s1",
    )
    token = current_session_id.set("s1")
    try:
        with pytest.raises(BrowserSemanticOperationContractError) as exc:
            tool.execute_request("s1", {"do": "navigate", "url": "https://evil.example/x"})
        assert "delivery_origin_not_allowed" in str(exc.value)
        assert url_origin("https://allowed.example/path") == "https://allowed.example"
    finally:
        current_session_id.reset(token)


def test_browser_origin_is_rechecked_before_each_mutate_clause(monkeypatch, tmp_path):
    from llm_loop.tools.builtin.browser_semantic_operation import (
        BrowserSemanticOperationContractError,
        BrowserSemanticOperationTool,
    )

    audit, _store, _rec = _envelope(
        tmp_path, {"browser": {"origins": ["https://allowed.example"]}},
    )
    monkeypatch.setattr(
        "llm_loop.config.load_settings",
        lambda: SimpleNamespace(audit_dir=str(audit)),
    )
    calls: list[dict] = []

    class _Exec:
        def execute_request(self, sid, payload):
            calls.append(payload)
            return {"status": "ok", "action_receipt": {}}

    perception = SimpleNamespace(
        latest_world_version=lambda sid: None,
        store=SimpleNamespace(load_snapshot_bundle=lambda sid, ver: {}),
    )
    tool = BrowserSemanticOperationTool(
        perception=perception,
        capture_backend=None,
        semantic_execute=_Exec(),
        receipt_store=None,
        session_id_getter=lambda: "s1",
    )
    monkeypatch.setattr(tool, "_fresh_current_page_origin", lambda sid: "https://evil.example")
    monkeypatch.setattr(tool, "_ground_page", lambda sid, target: ("page-ref", {}))
    monkeypatch.setattr(
        tool, "_ground_object",
        lambda sid, target: ("obj-ref", 1, {"kind": "button", "name": "go"}, {}, {}),
    )
    monkeypatch.setattr(tool, "_register_mutation_side_effects", lambda clauses, sid: 0)
    token = current_session_id.set("s1")
    try:
        with pytest.raises(BrowserSemanticOperationContractError) as exc:
            tool.execute_request("s1", {"clauses": [
                {"kind": "mutate", "verb": "navigate",
                 "target": {"kind": "page"}, "args": {"url": "https://allowed.example/next"}},
                {"kind": "mutate", "verb": "click",
                 "target": {"kind": "button", "name": "go"}, "args": {}},
            ]})
        assert "delivery_origin_not_allowed" in str(exc.value)
        # The navigate executed; the follow-up click was blocked against the
        # post-navigate live origin instead of the pre-request origin.
        assert len(calls) == 1
    finally:
        current_session_id.reset(token)


def test_browser_current_page_origin_from_snapshot_bundle():
    from llm_loop.tools.builtin.browser_semantic_operation import BrowserSemanticOperationTool

    bundle = {
        "private_capture": {
            "frames": [
                {"frame_token": "frame:x", "url": "https://iframe.example/a"},
                {"url": "https://main.example/page"},
            ]
        }
    }
    perception = SimpleNamespace(
        latest_world_version=lambda sid: "v1",
        store=SimpleNamespace(load_snapshot_bundle=lambda sid, ver: bundle),
    )
    tool = object.__new__(BrowserSemanticOperationTool)
    tool._perception = perception
    assert tool._current_page_origin("s1") == "https://main.example"


def test_desktop_hard_boundaries_unchanged_with_active_envelope(tmp_path):
    from llm_loop.tools.builtin.desktop_operate import DesktopOperateTool, _ActFlow

    audit, _store, _rec = _envelope(
        tmp_path,
        {"desktop": {"write": True, "apps": ["com.google.Chrome"]}},
    )
    tool = DesktopOperateTool(
        writes_enabled=False,
        session_id_getter=lambda: "s1",
        audit_dir=str(audit),
    )

    def _flow(**kw) -> _ActFlow:
        params = {
            "do": "click",
            "options": {},
            "backend": None,
            "base": {},
            "started": 0.0,
            "window": SimpleNamespace(bundle_id="com.google.Chrome", title=""),
            "audit": {},
        }
        params.update(kw)
        return _ActFlow(**params)

    # 隐私核心 app：envelope 不能覆盖 privacy_blocked
    priv = _flow(window=SimpleNamespace(bundle_id="com.apple.keychainaccess", title="Keychain"))
    refused_priv = tool._gate_app_allowance(priv)
    assert refused_priv is not None and "privacy_blocked" in refused_priv.content
    # 发布/支付类目标：review_required 不受 envelope 影响
    rev = _flow(
        options={"target": {"ax_ref": "0.1"}},
        window=SimpleNamespace(bundle_id="com.google.Chrome", title="发布"),
        target_identity={"kind": "ax_ref", "title": "发布", "subrole": None},
    )
    refused_rev = tool._gate_review_web(rev)
    assert refused_rev is not None and "review_required" in refused_rev.content
    # user_present 门在 envelope 之前，仍拒绝 mutate
    up = _flow(backend=SimpleNamespace(hid_idle_ms=lambda: 100))
    refused_up = tool._gate_hid_user_present(up)
    assert refused_up is not None and "user_present" in refused_up.content



def test_browser_origin_gate_fails_closed_without_live_page_binding(monkeypatch, tmp_path):
    from llm_loop.tools.builtin.browser_semantic_operation import (
        BrowserSemanticOperationContractError,
        BrowserSemanticOperationTool,
    )

    audit, _store, _rec = _envelope(
        tmp_path, {"browser": {"origins": ["https://allowed.example"]}},
    )
    monkeypatch.setattr(
        "llm_loop.config.load_settings",
        lambda: SimpleNamespace(audit_dir=str(audit)),
    )
    bundle = {"private_capture": {"frames": [{"url": "https://allowed.example/stale"}]}}
    perception = SimpleNamespace(
        latest_world_version=lambda sid: "v1",
        store=SimpleNamespace(load_snapshot_bundle=lambda sid, ver: bundle),
    )
    tool = BrowserSemanticOperationTool(
        perception=perception,
        capture_backend=None,
        semantic_execute=SimpleNamespace(execute_request=lambda sid, payload: {"status": "ok"}),
        receipt_store=None,
        session_id_getter=lambda: "s1",
    )
    monkeypatch.setattr(tool, "_ground_object",
                        lambda sid, target: ("obj-ref", 1, {"kind": "button", "name": "go"}, {}, {}))
    monkeypatch.setattr(tool, "_register_mutation_side_effects", lambda clauses, sid: 0)
    token = current_session_id.set("s1")
    try:
        with pytest.raises(BrowserSemanticOperationContractError) as exc:
            tool.execute_request("s1", {"clauses": [
                {"kind": "mutate", "verb": "click",
                 "target": {"kind": "button", "name": "go"}, "args": {}},
            ]})
        assert "delivery_origin_unknown" in str(exc.value)
    finally:
        current_session_id.reset(token)
