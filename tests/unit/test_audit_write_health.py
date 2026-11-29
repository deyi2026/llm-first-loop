from __future__ import annotations

import errno
from pathlib import Path

from llm_loop.llm.client import LLMResponse
from llm_loop.runtime.audit_health import probe_audit_write
from llm_loop.subagent.runner import SubAgentRunner
from llm_loop.tools.builtin.spawn_subagent import SpawnSubAgentTool


def test_probe_preserves_existing_trace_and_cleans_receipt(tmp_path):
    audit = tmp_path / "audit"
    audit.mkdir()
    trace = audit / "action_trace.jsonl"
    trace.write_bytes(b'{"existing":true}\n')
    assert probe_audit_write(audit) == {"ok": True, "stage": "complete"}
    assert trace.read_bytes() == b'{"existing":true}\n'
    assert list((audit / "tool_execution").iterdir()) == []


def test_probe_reports_real_permission_error_and_cleans(tmp_path, monkeypatch):
    audit = tmp_path / "audit"
    original = Path.write_bytes

    def denied(self, data):
        if self.name == "receipt.tmp":
            raise PermissionError(errno.EPERM, "Operation not permitted")
        return original(self, data)

    monkeypatch.setattr(Path, "write_bytes", denied)
    assert probe_audit_write(audit) == {
        "ok": False, "stage": "tool_execution_atomic_write",
        "errno": errno.EPERM, "error_type": "PermissionError",
    }
    assert list((audit / "tool_execution").iterdir()) == []


def test_spawn_audit_denied_has_no_ghost_and_recovers(build_test_engine, monkeypatch):
    engine, fake = build_test_engine([])
    runner = SubAgentRunner(llm=fake, registry=engine.registry, session_store=engine.session)
    tool = SpawnSubAgentTool(runner)
    original = Path.write_bytes

    def denied(self, data):
        if self.name == "receipt.tmp":
            raise PermissionError(errno.EPERM, "Operation not permitted")
        return original(self, data)

    monkeypatch.setattr(Path, "write_bytes", denied)
    for _ in range(3):
        result = tool.execute(task="test audit failure")
        assert result.status.value == "failure"
        assert "audit_write_unavailable" in result.content
        assert "errno=1" in result.content
    assert not runner._handles
    assert not runner._children_by_parent
    assert not fake.calls
    monkeypatch.setattr(Path, "write_bytes", original)
    fake._responses = [LLMResponse(content="recovered", tool_calls=[], provider="fake")]
    result = tool.execute(task="test audit recovery")
    assert result.status.value == "success", result.content
    assert "child_state=running" in result.content
    with runner._children_guard:
        handle = next(iter(runner._handles.values()))
    assert handle.done_event.wait(5)
    assert handle.result is not None and handle.result.outcome == "completed"


def test_optional_trace_denial_is_degraded_not_hard_gate(tmp_path, monkeypatch):
    import os

    audit = tmp_path / "audit"
    audit.mkdir()
    (audit / "action_trace.jsonl").write_text("existing")
    original = os.open

    def denied(path, flags, *args, **kwargs):
        if Path(path).name == "action_trace.jsonl":
            raise PermissionError(errno.EPERM, "Operation not permitted")
        return original(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", denied)
    result = probe_audit_write(audit)
    assert result["ok"] is True
    assert result["trace"] == {"ok": False, "stage": "action_trace_append",
                               "errno": errno.EPERM, "error_type": "PermissionError"}
