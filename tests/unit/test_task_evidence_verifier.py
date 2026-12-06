"""P1 Task evidence authenticity verification.

These tests lock only mechanical properties of already-declared Evidence refs:
owner scope, record/blob presence and immutable blob integrity.  They deliberately
do not score freshness, relevance, sufficiency, or task completion semantics.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from llm_loop.core.message import ToolResultStatus
from llm_loop.core.run_context import current_session_id as _sid
from llm_loop.introspection.goal import GoalStore
from llm_loop.introspection.task_evidence import (
    TaskEvidenceVerificationError,
    TaskEvidenceVerifier,
)
from llm_loop.introspection.task_store import TaskStore
from llm_loop.introspection.tools_task import run_task_update
from llm_loop.memory.evidence import (
    AvailabilityState,
    BlobStore,
    Coverage,
    EvidenceCapture,
    EvidenceLedgerStore,
    EvidenceState,
    FreshnessState,
    OwnerScope,
    Provenance,
    SourceIdentity,
    SourceKind,
    SourceVersionPolicy,
    make_capture_request,
)


def _capture(
    blobs: BlobStore,
    ledger: EvidenceLedgerStore,
    owner: OwnerScope,
    *,
    stable_id: str,
    text: str = "observed truth\n",
):
    request = make_capture_request(
        owner=owner,
        stable_capture_id=stable_id,
        raw_observation=text,
        acquired_at=datetime.now(UTC),
        tool_name="read_file",
        tool_call_id=f"call-{stable_id}",
        source=SourceIdentity(
            kind=SourceKind.FILE,
            locator="notes/a.txt",
            version_policy=SourceVersionPolicy.SNAPSHOT_ONLY,
        ),
        coverage=Coverage(unit="line", start=0, end_exclusive=1, source_complete=True),
        provenance=Provenance(producer="test"),
    )
    return EvidenceCapture(blobs, ledger).capture(request).evidence_ref


@pytest.fixture()
def evidence_env(tmp_path: Path):
    blobs = BlobStore(tmp_path / "evidence" / "blobs")
    ledger = EvidenceLedgerStore(tmp_path / "evidence" / "ledger")
    owner = OwnerScope(workspace_id=str(tmp_path / "workspace"), session_id="sid-owner")
    ref = _capture(blobs, ledger, owner, stable_id="valid")
    verifier = TaskEvidenceVerifier(blobs, ledger, owner_resolver=lambda: owner)
    return blobs, ledger, owner, ref, verifier


def test_verifier_accepts_authorized_intact_ref_even_when_stale(evidence_env):
    _blobs, ledger, owner, ref, verifier = evidence_env
    ledger.update_state(
        owner,
        EvidenceState(
            evidence_ref=ref,
            freshness=FreshnessState.STALE,
            availability=AvailabilityState.AVAILABLE,
            updated_at=datetime.now(UTC).isoformat(),
        ),
    )

    report = verifier.verify([ref.ref])

    assert report.status == "verified"
    assert report.checked_count == 1
    assert report.refs_digest
    assert report.failing_ref == ""


def test_verifier_hides_unknown_vs_other_owner(evidence_env, tmp_path: Path):
    blobs, ledger, _owner, _ref, verifier = evidence_env
    other = OwnerScope(workspace_id=str(tmp_path / "workspace"), session_id="sid-other")
    other_ref = _capture(blobs, ledger, other, stable_id="other")
    unknown_ref = "evidence://v1/" + "a" * 64

    other_report = verifier.verify([other_ref.ref])
    unknown_report = verifier.verify([unknown_ref])

    assert other_report.status == "unresolved_or_not_authorized"
    assert unknown_report.status == "unresolved_or_not_authorized"
    # EVO-20261125-20eace3f：模型可见的原因码同样不得区分二者——否则回执就成了
    # 「某 ref 是否存在于他人账本」的探测口。
    assert other_report.reason == unknown_report.reason == "ref_unresolved"


def test_verifier_distinguishes_missing_and_corrupt_blob(evidence_env):
    blobs, ledger, owner, ref, verifier = evidence_env
    record = ledger.require_authorized(owner, ref)
    assert blobs.delete(record.blob_ref) is True
    assert verifier.verify([ref.ref]).status == "blob_missing"

    ref2 = _capture(blobs, ledger, owner, stable_id="corrupt")
    record2 = ledger.require_authorized(owner, ref2)
    blob_path = blobs.root / "sha256" / record2.blob_ref.sha256[:2] / f"{record2.blob_ref.sha256}.blob"
    blob_path.write_bytes(b"tampered")
    assert verifier.verify([ref2.ref]).status == "integrity_failed"


def test_verifier_reports_unsupported_ref_and_unavailable_owner(evidence_env):
    blobs, ledger, _owner, _ref, _verifier = evidence_env
    verifier = TaskEvidenceVerifier(
        blobs,
        ledger,
        owner_resolver=lambda: (_ for _ in ()).throw(RuntimeError("no current owner")),
    )

    assert verifier.verify(["evidence://legacy/ref"]).status == "unsupported_ref"
    assert verifier.verify(["evidence://v1/" + "b" * 64]).status == "verification_unavailable"


def test_task_store_rejects_unverified_done_without_persisting(evidence_env, tmp_path: Path):
    _blobs, _ledger, _owner, _ref, verifier = evidence_env
    store = TaskStore(tmp_path / "audit", evidence_verifier=verifier)
    task = store.create("G1", "verify", acceptance=["mechanical evidence exists"])
    store.update("G1", task.task_id, status="in_progress")
    missing = "evidence://v1/" + "c" * 64

    with pytest.raises(TaskEvidenceVerificationError) as exc:
        store.update("G1", task.task_id, status="done", evidence_refs=[missing])

    assert exc.value.status == "unresolved_or_not_authorized"
    current = store.get("G1", task.task_id)
    assert current is not None
    assert current.status == "in_progress"
    assert current.evidence_refs == []


def test_task_store_records_successful_verification_metadata(evidence_env, tmp_path: Path):
    _blobs, _ledger, _owner, ref, verifier = evidence_env
    store = TaskStore(tmp_path / "audit", evidence_verifier=verifier)
    task = store.create("G1", "verify", acceptance=["mechanical evidence exists"])
    store.update("G1", task.task_id, status="in_progress")

    done = store.update("G1", task.task_id, status="done", evidence_refs=[ref.ref])

    assert done.status == "done"
    assert done.evidence_verification_status == "verified"
    assert done.evidence_verified_at
    assert done.evidence_refs_digest


def test_done_ref_change_is_verified_and_required_refs_cannot_be_removed(evidence_env, tmp_path: Path):
    _blobs, _ledger, _owner, ref, verifier = evidence_env
    store = TaskStore(tmp_path / "audit", evidence_verifier=verifier)
    task = store.create(
        "G1",
        "verify",
        acceptance=["mechanical evidence exists"],
        evidence_required=True,
    )
    store.update("G1", task.task_id, status="in_progress")
    store.update("G1", task.task_id, status="done", evidence_refs=[ref.ref])
    missing = "evidence://v1/" + "d" * 64

    with pytest.raises(TaskEvidenceVerificationError):
        store.update("G1", task.task_id, evidence_refs=[missing])
    with pytest.raises(ValueError, match="evidence_required=true"):
        store.update("G1", task.task_id, evidence_refs=[])

    current = store.get("G1", task.task_id)
    assert current is not None
    assert current.status == "done"
    assert current.evidence_refs == [ref.ref]


def test_verifier_unavailable_blocks_only_done_records_that_claim_refs(tmp_path: Path):
    store = TaskStore(tmp_path / "audit", evidence_verifier=None)
    task = store.create("G1", "optional", acceptance=["done"])
    store.update("G1", task.task_id, status="in_progress")
    done = store.update("G1", task.task_id, status="done")
    assert done.status == "done"

    task2 = store.create("G1", "claims-ref", acceptance=["done"])
    store.update("G1", task2.task_id, status="in_progress")
    with pytest.raises(TaskEvidenceVerificationError) as exc:
        store.update(
            "G1",
            task2.task_id,
            status="done",
            evidence_refs=["evidence://v1/" + "e" * 64],
        )
    assert exc.value.status == "verification_unavailable"


def test_task_update_off_mode_reports_unavailable_without_exposing_ref(tmp_path: Path):
    audit = tmp_path / "audit"
    goal = GoalStore(audit).create("P1 production tool path", session_id="sid-owner")
    store = TaskStore(audit)
    task = store.create(goal.id, "claim ref", acceptance=["done"])
    store.update(goal.id, task.task_id, status="in_progress")
    claimed_ref = "evidence://v1/" + "f" * 64
    host = SimpleNamespace(
        audit_dir=audit,
        ctx=SimpleNamespace(task_evidence_verifier=None),
    )

    token = _sid.set("sid-owner")
    try:
        result = run_task_update(
            None,
            host,
            {
                "goal_id": goal.id,
                "task_id": task.task_id,
                "status": "done",
                "evidence_refs": [claimed_ref],
            },
        )
    finally:
        _sid.reset(token)

    assert result.status == ToolResultStatus.FAILURE
    assert "verification_unavailable" in result.content
    assert claimed_ref not in result.content
    current = TaskStore(audit).get(goal.id, task.task_id)
    assert current is not None and current.status == "in_progress"


def _update_done(host, goal_id: str, task_id: str, refs: list[str]):
    token = _sid.set("sid-owner")
    try:
        return run_task_update(
            None,
            host,
            {"goal_id": goal_id, "task_id": task_id, "status": "done", "evidence_refs": refs},
        )
    finally:
        _sid.reset(token)


def test_receipt_names_mistyped_ref_and_reason_without_weakening_the_block(evidence_env, tmp_path: Path):
    """EVO-20261125-20eace3f：抄错一位的 ref 仍被拒，但回执点名该 ref 与原因.

    2026-11-25 实测：模型把 64 位 ref 抄错一位，回执只有
    status=unresolved_or_not_authorized，无从知道是哪一条、为什么，于是被误判成
    账本写入故障。校验在第一条解析失败的 ref 即返回，其后的 ref 不会被检查。
    """
    _blobs, _ledger, _owner, ref, verifier = evidence_env
    audit = tmp_path / "audit"
    goal = GoalStore(audit).create("receipt diagnostics", session_id="sid-owner")
    store = TaskStore(audit)
    task = store.create(goal.id, "verify", acceptance=["done"])
    store.update(goal.id, task.task_id, status="in_progress")
    host = SimpleNamespace(audit_dir=audit, ctx=SimpleNamespace(task_evidence_verifier=verifier))
    last = ref.ref[-1]
    mistyped = ref.ref[:-1] + ("0" if last != "0" else "1")

    blocked = _update_done(host, goal.id, task.task_id, [mistyped, ref.ref])

    assert blocked.status == ToolResultStatus.FAILURE
    assert "status=unresolved_or_not_authorized" in blocked.content
    assert f"failing_ref={mistyped}" in blocked.content
    assert "reason=ref_unresolved" in blocked.content
    assert "record_missing" not in blocked.content
    current = TaskStore(audit).get(goal.id, task.task_id)
    assert current is not None and current.status == "in_progress"

    # 正确 ref 仍通过。
    passed = _update_done(host, goal.id, task.task_id, [ref.ref])
    assert passed.status == ToolResultStatus.SUCCESS


def test_receipt_reason_record_missing_only_within_own_scope(evidence_env):
    """EVO-20261125-20eace3f：只有本会话自己的「索引在、记录缺」才给出 record_missing."""
    from llm_loop.memory.evidence import EvidenceRef, EvidenceRefUnknownError

    _blobs, ledger, owner, ref, verifier = evidence_env
    record_path = ledger.root / "owners" / owner.storage_key / "records" / f"{ref.record_id}.json"
    record_path.unlink()
    index_path = ledger.root / "ref_index" / ref.record_id[:2] / f"{ref.record_id}.json"
    assert index_path.exists()

    with pytest.raises(EvidenceRefUnknownError) as store_exc:
        ledger.require_authorized(owner, ref)
    assert store_exc.value.reason == "record_missing"
    assert verifier.verify([ref.ref]).reason == "record_missing"

    unknown = EvidenceRef("evidence://v1/" + "a" * 64)
    with pytest.raises(EvidenceRefUnknownError) as unknown_exc:
        ledger.require_authorized(owner, unknown)
    assert unknown_exc.value.reason == "ref_unknown"
