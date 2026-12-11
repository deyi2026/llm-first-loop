"""R8.2 escalation resume claim 三态：账本缺失/损坏/暂不可读 → HOLD（不执行、不误取消）。

对应设计 docs/DESIGN-20261204-code-update-remediation.md v1.2 §R8.2 / §5.3：
身份已验证一致 → 按既有准入执行；已证明不一致/撤销/过期 → 拒绝并记录（保持终态）；
账本缺失、损坏或暂不可读 → hold/退避，禁止执行且不误取消。
"""

from __future__ import annotations

import json
from contextlib import contextmanager
from pathlib import Path

from llm_loop.core.run_context import (
    current_run_generation,
    current_session_id,
    current_workspace_root,
)
from llm_loop.introspection.goal import GoalStore
from llm_loop.tools.builtin.escalation import EscalationWaitTool
from llm_loop.tools.escalation import EscalationStore
from llm_loop.web.human_turn_queue import HumanTurnQueue


def _audit(tmp_path: Path) -> Path:
    return Path(tmp_path) / "audit"


def _store(tmp_path: Path) -> EscalationStore:
    audit = _audit(tmp_path)
    return EscalationStore(
        str(audit / "escalation_requests.json"),
        goal_identity_getter=GoalStore(audit).active_identity,
    )


def _queue(tmp_path: Path) -> HumanTurnQueue:
    return HumanTurnQueue(str(tmp_path), workspace_scope=str(tmp_path))


@contextmanager
def _owner_context(tmp_path: Path, sid: str = "owner-1"):
    tokens = [
        (current_session_id, current_session_id.set(sid)),
        (current_workspace_root, current_workspace_root.set(str(tmp_path))),
        (current_run_generation, current_run_generation.set("real-owner-run")),
    ]
    try:
        yield
    finally:
        for var, token in reversed(tokens):
            var.reset(token)


def _managed_request(tmp_path: Path, store: EscalationStore, sid: str = "owner-1") -> dict:
    with _owner_context(tmp_path, sid):
        rec = store.create(
            tool_name="execute_command", command="true", justification="j",
            session_id=sid, requested_by="ai",
        )
        result = EscalationWaitTool(store).execute(request_id=rec["id"], timeout_s=1)
        assert "已登记原 Goal 的审批接续" in result.content
    return rec


def _enqueue_resume(queue: HumanTurnQueue, tmp_path: Path, rid: str, sid: str = "owner-1") -> dict:
    return queue.enqueue_once(
        sid, "resume", origin="escalation_resume", origin_operation_id=rid,
        expected_workspace_scope=str(tmp_path),
    )


def _claim(queue: HumanTurnQueue, tmp_path: Path, sid: str = "owner-1"):
    return queue.dispatch_claim(
        sid, claimed_by="server-fallback", expected_workspace_scope=str(tmp_path)
    )


def _item(queue: HumanTurnQueue, rid: str) -> dict | None:
    for it in queue.snapshot_items():
        if it.get("origin_operation_id") == rid:
            return it
    return None


def _stub_approval_active(monkeypatch) -> None:
    """把「审批资格仍有效」这一段隔离出来：本文件只验 claim 闸的身份/账本可读性三态。"""
    import llm_loop.tools.escalation as esc_mod

    monkeypatch.setattr(
        esc_mod, "approval_resume_active", lambda rec, audit_dir=None: True
    )


def test_missing_escalation_ledger_holds_instead_of_cancelling(tmp_path: Path) -> None:
    queue = _queue(tmp_path)
    _enqueue_resume(queue, tmp_path, "ESC-missing")
    assert _claim(queue, tmp_path) is None
    it = _item(queue, "ESC-missing")
    assert it is not None
    assert it["status"] == "queued"
    assert it.get("hold_reason") == "escalation_resume_ledger_unavailable"
    assert not it.get("terminal_at")


def test_missing_goal_ledger_holds_instead_of_cancelling(tmp_path: Path, monkeypatch) -> None:
    _stub_approval_active(monkeypatch)
    store = _store(tmp_path)
    GoalStore(_audit(tmp_path)).create("origin objective", "owner-1")
    rec = _managed_request(tmp_path, store)
    queue = _queue(tmp_path)
    _enqueue_resume(queue, tmp_path, rec["id"])
    (_audit(tmp_path) / "goals.jsonl").unlink()
    assert _claim(queue, tmp_path) is None
    it = _item(queue, rec["id"])
    assert it is not None
    assert it["status"] == "queued"
    assert it.get("hold_reason") == "escalation_resume_goal_ledger_unavailable"
    assert not it.get("terminal_at")


def test_corrupt_goal_ledger_holds_instead_of_raising(tmp_path: Path, monkeypatch) -> None:
    _stub_approval_active(monkeypatch)
    store = _store(tmp_path)
    GoalStore(_audit(tmp_path)).create("origin objective", "owner-1")
    rec = _managed_request(tmp_path, store)
    queue = _queue(tmp_path)
    _enqueue_resume(queue, tmp_path, rec["id"])
    (_audit(tmp_path) / "goals.jsonl").write_text('{"broken\n', encoding="utf-8")
    # 账本损坏必须 hold（不执行、不取消、不把异常穿透给派发循环）。
    assert _claim(queue, tmp_path) is None
    it = _item(queue, rec["id"])
    assert it is not None
    assert it["status"] == "queued"
    assert it.get("hold_reason") == "escalation_resume_goal_ledger_unavailable"


def test_proven_owner_mismatch_still_cancels(tmp_path: Path, monkeypatch) -> None:
    """已证明身份不一致（账本可读）必须保持既有拒绝语义：落终态 cancelled。"""
    _stub_approval_active(monkeypatch)
    store = _store(tmp_path)
    GoalStore(_audit(tmp_path)).create("origin objective", "owner-1")
    rec = _managed_request(tmp_path, store)
    queue = _queue(tmp_path)
    _enqueue_resume(queue, tmp_path, rec["id"])
    path = Path(store._path)
    data = json.loads(path.read_text())
    for row in data:
        if row.get("id") == rec["id"]:
            row.setdefault("managed_wait", {})["generation"] = "tampered-generation"
    path.write_text(json.dumps(data, ensure_ascii=False))
    assert _claim(queue, tmp_path) is None
    it = _item(queue, rec["id"])
    assert it is not None
    assert it["status"] == "cancelled"
    assert it.get("hold_reason") == "escalation_resume_owner_changed"


def test_unknown_request_in_readable_ledger_still_cancels(tmp_path: Path) -> None:
    """账本可读且明确查不到该 request → 既有 expired_or_unbound 终态语义不变。"""
    store = _store(tmp_path)
    store.create(
        tool_name="execute_command", command="true", justification="j",
        session_id="owner-1", requested_by="ai",
    )
    queue = _queue(tmp_path)
    _enqueue_resume(queue, tmp_path, "ESC-unknown")
    assert _claim(queue, tmp_path) is None
    it = _item(queue, "ESC-unknown")
    assert it is not None
    assert it["status"] == "cancelled"
    assert it.get("hold_reason") == "escalation_resume_expired_or_unbound"


def test_hold_recovers_once_after_ledger_restored(tmp_path: Path, monkeypatch) -> None:
    """HOLD 恢复：账本恢复后按原 request/operation ID 幂等接续一次，无重复副作用。"""
    _stub_approval_active(monkeypatch)
    store = _store(tmp_path)
    GoalStore(_audit(tmp_path)).create("origin objective", "owner-1")
    rec = _managed_request(tmp_path, store)
    queue = _queue(tmp_path)
    _enqueue_resume(queue, tmp_path, rec["id"])
    goals_path = _audit(tmp_path) / "goals.jsonl"
    original = goals_path.read_text(encoding="utf-8")
    goals_path.unlink()
    assert _claim(queue, tmp_path) is None
    assert _item(queue, rec["id"])["status"] == "queued"
    goals_path.write_text(original, encoding="utf-8")
    claimed = _claim(queue, tmp_path)
    assert claimed is not None
    assert _item(queue, rec["id"])["status"] == "claimed"
    # 无重复副作用：同一 operation ID 只接续一次，再领取无可派发项。
    assert _claim(queue, tmp_path) is None
