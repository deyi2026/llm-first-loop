"""V13 P0-3 shadow risk-plan contract (candidate, default OFF).

Maps the current read-only ``review_risk`` tier classification onto the
approved V13 design §6.2 three-stage responsibility matrix and emits
per-stage obligations plus a coverage manifest. This is a candidate module:

- it imports only the current read-only classifier and never mints an
  execution qualification, review verdict or R9 receipt;
- it is not wired into any admission path; enabling it later still requires
  the ordinary trusted Host delivery path (design §13.1: shadow first, real
  signature). A coverage manifest alone is never a PASS;
- unknown or unclassifiable tiers fall back conservatively to ``high`` (the
  design's LX bucket), and a manifest whose evidence could not be classified
  is marked ``classified=False`` so it can never be read as a pass.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass

from llm_loop.tools.review_risk import _regular_modified_paths, classify_commit_risk

#: Default-OFF. Any future wiring must keep this False until the trusted
#: Host installation enables V13; see DESIGN-20261206-LFL-V13 §13.1(3).
V13_RISK_PLAN_ENABLED = False

STAGE_DEV = "dev"
STAGE_INTEGRATION = "integration"
STAGE_PUSH = "push"

#: Approved design §6.2 responsibility matrix (tier -> stage -> kinds).
_TIER_MATRIX: dict[str, dict[str, tuple[str, ...]]] = {
    "low": {
        STAGE_DEV: ("static_equivalence_check",),
        STAGE_INTEGRATION: ("host_equivalence_proof", "focused_tests"),
        STAGE_PUSH: ("outbound_scan", "remote_target_ci"),
    },
    "medium": {
        STAGE_DEV: ("affected_tests",),
        STAGE_INTEGRATION: ("independent_review", "focused_dependencies"),
        STAGE_PUSH: ("reuse_existing_coverage", "outbound_gap_check"),
    },
    "high": {
        STAGE_DEV: ("incremental_positive_negative_cases",),
        STAGE_INTEGRATION: (
            "independent_review",
            "full_r9_parallel",
            "real_entry_verification",
        ),
        STAGE_PUSH: (
            "trusted_full_coverage",
            "protected_ci",
            "deploy_rollback_acceptance",
        ),
    },
}

_ALLOWED_TIERS = frozenset(_TIER_MATRIX)


@dataclass(frozen=True)
class RiskObligation:
    obligation_id: str
    stage: str
    kind: str
    paths: tuple[str, ...]
    source_tier: str
    source_reason: str


@dataclass(frozen=True)
class RiskPlanManifest:
    plan_id: str
    material_digest: str
    tier: str
    reason: str
    classified: bool
    obligations: tuple[RiskObligation, ...]
    covered_paths: tuple[str, ...]
    uncovered_paths: tuple[str, ...]

    @property
    def complete(self) -> bool:
        """Every path of the classified change set maps to >= 1 obligation."""
        return not self.uncovered_paths


def _obligation_id(stage: str, kind: str, paths: tuple[str, ...]) -> str:
    material = "\n".join((stage, kind, *paths))
    return "obl-" + hashlib.sha256(material.encode("utf-8")).hexdigest()[:16]


def plan_obligations(
    *,
    tier: str,
    reason: str,
    paths,
    plan_id: str,
    material_digest: str,
    classified: bool = True,
) -> RiskPlanManifest:
    """Emit the §6.2 obligations for one classified change set.

    Unknown tiers plan conservatively as ``high``. Obligations never mint a
    qualification: they state what the trusted delivery path must obtain.
    An empty change set yields an empty manifest (nothing to cover).
    """
    effective = tier if tier in _ALLOWED_TIERS else "high"
    normalized = tuple(sorted({str(p) for p in paths if str(p)}))
    obligations: list[RiskObligation] = []
    if normalized:
        for stage, kinds in _TIER_MATRIX[effective].items():
            for kind in kinds:
                obligations.append(
                    RiskObligation(
                        obligation_id=_obligation_id(stage, kind, normalized),
                        stage=stage,
                        kind=kind,
                        paths=normalized,
                        source_tier=effective,
                        source_reason=str(reason or ""),
                    )
                )
    return RiskPlanManifest(
        plan_id=str(plan_id),
        material_digest=str(material_digest),
        tier=effective,
        reason=str(reason or ""),
        classified=bool(classified),
        obligations=tuple(obligations),
        covered_paths=normalized,
        uncovered_paths=(),
    )


def classify_and_plan(
    git: Callable[..., bytes],
    root,
    base: str,
    candidate: str,
    *,
    plan_id: str,
) -> RiskPlanManifest:
    """Run the current read-only classifier, then plan from its real verdict.

    Any failure to obtain the exact changed-path set yields a manifest with
    ``classified=False`` and the conservative ``high`` tier: such a manifest
    states insufficient evidence and must never be consumed as a pass.
    """
    verdict = classify_commit_risk(git, root, base, candidate)
    tier = str(verdict.get("tier") or "")
    reason = str(verdict.get("reason") or "")
    try:
        paths = _regular_modified_paths(
            git(root, "diff", "--raw", "-z", "--no-renames", base, candidate, "--")
        )
    except (OSError, ValueError, RuntimeError):
        return plan_obligations(
            tier="high",
            reason=reason or "incomplete_or_unclassifiable_evidence",
            paths=(),
            plan_id=str(plan_id),
            material_digest=hashlib.sha256(
                "\n".join((str(base), str(candidate))).encode("utf-8")
            ).hexdigest(),
            classified=False,
        )
    material = hashlib.sha256(
        "\n".join((str(base), str(candidate), *sorted(paths))).encode("utf-8")
    ).hexdigest()
    return plan_obligations(
        tier=tier,
        reason=reason,
        paths=paths,
        plan_id=str(plan_id),
        material_digest=material,
        classified=True,
    )


__all__ = [
    "V13_RISK_PLAN_ENABLED",
    "STAGE_DEV",
    "STAGE_INTEGRATION",
    "STAGE_PUSH",
    "RiskObligation",
    "RiskPlanManifest",
    "plan_obligations",
    "classify_and_plan",
]
