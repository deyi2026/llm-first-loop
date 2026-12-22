"""Long-run regression: an oversized failed command is observed once and never replayed."""

import hashlib
import json
import re

from llm_loop.core.message import RecoverabilityStatus, ToolCall, ToolResult, ToolResultStatus
from llm_loop.llm.client import LLMResponse
from llm_loop.memory.evidence import (
    BlobStore,
    EvidenceCapture,
    EvidenceFreshness,
    EvidenceLedgerStore,
    EvidenceRef,
    OwnerScope,
    ProjectionEngine,
)
from llm_loop.tools.evidence_enforce import EvidenceEnforcer
from llm_loop.tools.evidence_tools import EvidenceReadTool


def make_evidence(tmp_path, sid):
    owner = OwnerScope(workspace_id=str(tmp_path), session_id=sid)
    blobs = BlobStore(tmp_path / "blobs")
    ledger = EvidenceLedgerStore(tmp_path / "ledger")
    enforcer = EvidenceEnforcer(
        EvidenceCapture(blobs, ledger), projection=ProjectionEngine(), owner_resolver=lambda: owner
    )
    return owner, blobs, ledger, enforcer


def test_failed_command_continues_with_exact_read_without_replay(
    build_test_engine, tmp_path, monkeypatch
):
    line = "synthetic-" + "x" * 110 + ": Operation not permitted\n"
    marker = "unique middle observation"
    header = "[command] synthetic Operation not permitted [exit 1]\n[stderr] "
    raw = header + line * 66_134 + marker + "\n" + line * 66_133
    start = raw.index(marker)
    raw = raw.ljust(19_372_693 - len(line), ".") + line
    executions = []

    def fail_once(**kwargs):
        executions.append(kwargs)
        return ToolResult(ToolResultStatus.FAILURE, raw, "", "execute_command", raw_observation=raw)

    def request_middle(calls):
        message = calls[-1]["messages"][-1]
        assert message["role"] == "tool"
        view = message["content"]
        assert view.startswith("[状态: failure]") and len(view) < 8192
        assert "Operation not permitted" in view and marker not in view
        assert "occurrences=132268" in view
        assert any(t["function"]["name"] == "read_evidence" for t in calls[-1]["tools"])
        match = re.search(r"recovery_ref=(evidence://v1/[a-f0-9]+)", view)
        assert match
        return LLMResponse(
            content=None,
            tool_calls=[
                ToolCall(
                    "page",
                    "read_evidence",
                    {
                        "evidence_ref": match[1],
                        "start": start,
                        "limit": len(marker),
                    },
                )
            ],
            provider="fake",
        )

    engine, fake = build_test_engine(
        [
            {"tool_calls": [ToolCall("once", "execute_command", {"command": "echo synthetic"})]},
            request_middle,
            {"content": "失败原因已确认"},
        ]
    )

    def incident_window(history_budget, budget_info, *args, **kwargs):
        budget_info["limited_by"] = "model_window"
        return 2_296_985

    monkeypatch.setattr(engine._routing, "reserve_tool_schema_from_history_budget", incident_window)
    sid = engine.session.create()
    owner, blobs, ledger, enforcer = make_evidence(tmp_path, sid)
    engine.registry.register(
        EvidenceReadTool(
            blobs, ledger, freshness=EvidenceFreshness(ledger), owner_resolver=lambda: owner
        )
    )
    engine.registry.set_evidence_enforcer(enforcer)
    monkeypatch.setattr(engine.registry.get("execute_command"), "execute", fail_once)
    result = engine.run(sid, "检查失败原因，按引用回读，不要再次执行")
    assert len(executions) == 1
    assert not result.run_incomplete, result.final_answer
    assert result.final_answer == "失败原因已确认"
    assert len(fake.calls) == 3
    page = json.loads(fake.calls[-1]["messages"][-1]["content"].split("] ", 1)[1])
    assert page["content"] == marker
    assert page["range"]["next_start"] == start + len(marker)
    assert page["integrity"]["blob_sha256"] == hashlib.sha256(raw.encode()).hexdigest()
    receipt = next(m for m in engine.session.load(sid).messages if m.tool_call_id == "once")
    assert receipt.status == ToolResultStatus.FAILURE
    assert ledger.count(owner) == 1
    assert receipt.metadata["recoverability_status"] == "recorded"
    assert receipt.metadata["evidence_projection_complete"] is False


def test_failed_observation_never_becomes_a_file_snapshot(tmp_path):
    owner, blobs, ledger, enforcer = make_evidence(tmp_path, "reader")
    call = ToolCall("failed-read", "read_file", {"path": "missing.txt"})
    raw = "Permission denied\n" * 500
    failure = ToolResult(ToolResultStatus.FAILURE, raw, call.id, call.name)
    out = enforcer.apply(call, failure)
    assert out.status is ToolResultStatus.FAILURE
    assert out.evidence_ref and out.evidence_ref in out.content
    assert "occurrences=500" in out.content
    assert out.capability_requirements == ("read_evidence",)
    ref = EvidenceRef(out.evidence_ref)
    record = ledger.require_authorized(owner, ref)
    assert record.source.kind.value == "runtime_snapshot"
    assert record.source.version_policy.value == "snapshot_only"
    assert record.provenance.scope == "failure"
    assert blobs.read_text(record.blob_ref) == raw
    assert not list(ledger.find_by_source(owner, "missing.txt"))
    other = OwnerScope(workspace_id=owner.workspace_id, session_id="different-session")
    assert ledger.get_record(other, ref) is None


def test_failed_observation_archive_unavailable_keeps_raw_for_visibility_guard(
    tmp_path, monkeypatch
):
    _, _, _, enforcer = make_evidence(tmp_path, "storage-error")

    def unavailable(_request):
        raise OSError("synthetic storage failure")

    monkeypatch.setattr(enforcer.capture, "capture", unavailable)
    raw = "failed command\n" * 500
    call = ToolCall("failure", "execute_command", {})
    out = enforcer.apply(call, ToolResult(ToolResultStatus.FAILURE, raw, call.id, call.name))
    assert out.status is ToolResultStatus.FAILURE
    assert out.recoverability_status is RecoverabilityStatus.FAILED
    assert out.content == raw and out.evidence_ref is None
