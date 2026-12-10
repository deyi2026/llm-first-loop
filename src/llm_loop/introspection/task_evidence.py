"""Mechanical authenticity checks for Evidence refs recorded by TaskStore.

This module deliberately answers only whether already-declared Evidence refs can be
resolved inside the current trusted owner scope and whether their immutable blobs are
still intact. It never refreshes source freshness and never judges relevance,
sufficiency, acceptance, or task completion.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from llm_loop.memory.evidence import (
    BlobStore,
    EvidenceAuthDeniedError,
    EvidenceBlobLostError,
    EvidenceCorruptedError,
    EvidenceLedgerStore,
    EvidenceRef,
    EvidenceRefUnknownError,
    OwnerScope,
)
from llm_loop.memory.evidence import _file_lock as _evidence_file_lock
from llm_loop.timekeeping import system_local_now


@dataclass(frozen=True, slots=True)
class TaskEvidenceVerificationReport:
    status: str
    checked_at: str
    refs_digest: str
    checked_count: int
    failing_ref: str = ""
    # EVO-20261125-20eace3f：模型可见的原因码，仅 unresolved_or_not_authorized 时非空。
    # ref_unresolved=引用未知或属于他人（二者合并，不暴露他人证据是否存在）；
    # record_missing=本会话的索引在、记录缺失。
    reason: str = ""


class TaskEvidenceVerificationError(ValueError):
    def __init__(self, status: str, *, failing_ref: str = "", reason: str = "") -> None:
        self.status = status
        self.failing_ref = failing_ref
        self.reason = reason
        suffix = f" ref={failing_ref}" if failing_ref else ""
        super().__init__(f"evidence verification failed: status={status}{suffix}")


class TaskEvidenceVerifier:
    """Read-only owner/integrity verifier over the existing Evidence stores."""

    def __init__(
        self,
        blobs: BlobStore,
        ledger: EvidenceLedgerStore,
        *,
        owner_resolver: Callable[[], OwnerScope],
    ) -> None:
        self._blobs = blobs
        self._ledger = ledger
        self._owner_resolver = owner_resolver

    def verify(self, refs: Sequence[str]) -> TaskEvidenceVerificationReport:
        normalized = [str(ref).strip() for ref in refs]
        digest = _refs_digest(normalized)
        checked_at = system_local_now().isoformat()

        parsed: list[EvidenceRef] = []
        for raw in normalized:
            try:
                parsed.append(EvidenceRef(raw))
            except (TypeError, ValueError):
                return TaskEvidenceVerificationReport(
                    status="unsupported_ref",
                    checked_at=checked_at,
                    refs_digest=digest,
                    checked_count=len(parsed),
                    failing_ref=raw,
                )

        try:
            owner = self._owner_resolver()
        except Exception:  # noqa: BLE001
            return TaskEvidenceVerificationReport(
                status="verification_unavailable",
                checked_at=checked_at,
                refs_digest=digest,
                checked_count=0,
                failing_ref=(normalized[0] if normalized else ""),
            )

        try:
            with _evidence_file_lock(self._ledger.root / ".gc.lock"):
                for index, evidence_ref in enumerate(parsed):
                    try:
                        record = self._ledger.require_authorized(owner, evidence_ref)
                    except (EvidenceAuthDeniedError, EvidenceRefUnknownError) as exc:
                        # EVO-20261125-20eace3f：原因码对模型可见。「引用未知」与「属于
                        # 他人」合并为 ref_unresolved——二者若可区分，回执就成了「某 ref
                        # 是否存在于他人账本」的探测口（既有口径见
                        # test_verifier_hides_unknown_vs_other_owner）。
                        own_record_missing = (
                            isinstance(exc, EvidenceRefUnknownError)
                            and getattr(exc, "reason", "") == "record_missing"
                        )
                        return TaskEvidenceVerificationReport(
                            status="unresolved_or_not_authorized",
                            checked_at=checked_at,
                            refs_digest=digest,
                            checked_count=index,
                            failing_ref=evidence_ref.ref,
                            reason="record_missing" if own_record_missing else "ref_unresolved",
                        )
                    try:
                        self._blobs.read_text(record.blob_ref)
                    except EvidenceBlobLostError:
                        return TaskEvidenceVerificationReport(
                            status="blob_missing",
                            checked_at=checked_at,
                            refs_digest=digest,
                            checked_count=index,
                            failing_ref=evidence_ref.ref,
                        )
                    except EvidenceCorruptedError:
                        return TaskEvidenceVerificationReport(
                            status="integrity_failed",
                            checked_at=checked_at,
                            refs_digest=digest,
                            checked_count=index,
                            failing_ref=evidence_ref.ref,
                        )
        except (OSError, KeyError, ValueError, json.JSONDecodeError):
            return TaskEvidenceVerificationReport(
                status="verification_unavailable",
                checked_at=checked_at,
                refs_digest=digest,
                checked_count=0,
                failing_ref=(normalized[0] if normalized else ""),
            )

        return TaskEvidenceVerificationReport(
            status="verified",
            checked_at=checked_at,
            refs_digest=digest,
            checked_count=len(parsed),
        )


def _refs_digest(refs: Sequence[str]) -> str:
    raw = json.dumps(list(refs), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()
