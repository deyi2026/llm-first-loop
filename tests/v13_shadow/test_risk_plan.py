"""V13 shadow risk-plan contract tests (positive and negative cases).

The fake git callable follows the current review_risk convention: return
stdout bytes on success, raise on failure. Never a model-declared verdict.
"""

from __future__ import annotations

from llm_loop.tools.review_risk import _LOW, _MEDIUM
from llm_loop.tools.v13_risk_plan import (
    STAGE_DEV,
    STAGE_INTEGRATION,
    STAGE_PUSH,
    V13_RISK_PLAN_ENABLED,
    classify_and_plan,
    plan_obligations,
)

_BASE = "a" * 40
_CANDIDATE = "b" * 40


def test_default_off() -> None:
    assert V13_RISK_PLAN_ENABLED is False


def _manifest(tier: str, paths, reason: str = "bounded_known_surface", **kw):
    return plan_obligations(
        tier=tier,
        reason=reason,
        paths=paths,
        plan_id="plan-p012",
        material_digest="dig-" + tier,
        **kw,
    )


def test_low_medium_high_stage_matrices() -> None:
    expected_kinds = {
        "low": {
            STAGE_DEV: {"static_equivalence_check"},
            STAGE_INTEGRATION: {"host_equivalence_proof", "focused_tests"},
            STAGE_PUSH: {"outbound_scan", "remote_target_ci"},
        },
        "medium": {
            STAGE_DEV: {"affected_tests"},
            STAGE_INTEGRATION: {"independent_review", "focused_dependencies"},
            STAGE_PUSH: {"reuse_existing_coverage", "outbound_gap_check"},
        },
        "high": {
            STAGE_DEV: {"incremental_positive_negative_cases"},
            STAGE_INTEGRATION: {
                "independent_review",
                "full_r9_parallel",
                "real_entry_verification",
            },
            STAGE_PUSH: {
                "trusted_full_coverage",
                "protected_ci",
                "deploy_rollback_acceptance",
            },
        },
    }
    for tier, matrix in expected_kinds.items():
        manifest = _manifest(tier, ("README.md",))
        assert manifest.tier == tier
        by_stage: dict[str, set[str]] = {}
        for obligation in manifest.obligations:
            by_stage.setdefault(obligation.stage, set()).add(obligation.kind)
        assert by_stage == matrix
        assert all(o.paths == ("README.md",) for o in manifest.obligations)
        assert manifest.complete and manifest.classified


def test_unknown_tier_falls_back_conservatively_to_high() -> None:
    manifest = _manifest("totally_unknown", ("README.md",), reason="unknown")
    assert manifest.tier == "high"
    kinds = {o.kind for o in manifest.obligations}
    assert "full_r9_parallel" in kinds and "trusted_full_coverage" in kinds
    assert manifest.complete


def test_paths_sorted_merged_and_ids_deterministic() -> None:
    one = _manifest("medium", ("z.py", "a.py"))
    two = _manifest("medium", ("a.py", "z.py"))
    assert one.covered_paths == ("a.py", "z.py")
    assert [o.obligation_id for o in one.obligations] == [
        o.obligation_id for o in two.obligations
    ]
    # Same stage+kind never duplicates: one obligation per matrix cell.
    seen: set[tuple[str, str]] = set()
    for obligation in one.obligations:
        key = (obligation.stage, obligation.kind)
        assert key not in seen
        seen.add(key)


def test_empty_changeset_yields_empty_manifest() -> None:
    manifest = _manifest("low", ())
    assert manifest.obligations == ()
    assert manifest.covered_paths == ()
    assert manifest.complete  # nothing to cover


def test_unclassified_manifest_is_explicit_and_never_a_pass() -> None:
    manifest = _manifest("high", (), reason="incomplete", classified=False)
    assert manifest.classified is False
    assert manifest.complete  # vacuous: no paths claimed
    # A consumer must check `classified` before treating this as a plan.
    assert not (manifest.classified and manifest.obligations)


def _fake_git_low_readme(root, *args):
    table = {
        ("merge-base", "--is-ancestor", _BASE, _CANDIDATE): b"",
        ("rev-list", "--max-count=33", f"{_BASE}..{_CANDIDATE}"): b"c1\n",
        ("rev-list", "--merges", "--max-count=1", f"{_BASE}..{_CANDIDATE}"): b"",
        (
            "diff",
            "--raw",
            "-z",
            "--no-renames",
            _BASE,
            _CANDIDATE,
            "--",
        ): b":100644 100644 0000000 1111111 M\0README.md\0",
        (
            "log",
            "--format=",
            "--name-only",
            "-z",
            "--no-renames",
            f"{_BASE}..{_CANDIDATE}",
            "--",
        ): b"README.md\0",
        (
            "log",
            "--format=",
            "-p",
            "--no-ext-diff",
            "--no-textconv",
            "--no-renames",
            "--unified=0",
            f"{_BASE}..{_CANDIDATE}",
            "--",
        ): b"+plain documentation sentence\n",
    }
    try:
        return table[args]
    except KeyError as exc:
        raise RuntimeError(f"unexpected git call: {args}") from exc


def test_classify_and_plan_low_readme_end_to_end(tmp_path) -> None:
    manifest = classify_and_plan(_fake_git_low_readme, tmp_path, _BASE, _CANDIDATE, plan_id="p-low")
    assert manifest.classified is True
    assert manifest.tier == "low"
    assert manifest.reason == "bounded_known_surface"
    assert manifest.covered_paths == tuple(sorted(_LOW))
    assert manifest.complete
    assert any(o.kind == "static_equivalence_check" for o in manifest.obligations)


def test_classify_and_plan_high_for_protected_path(tmp_path) -> None:
    base_table = {
        ("merge-base", "--is-ancestor", _BASE, _CANDIDATE): b"",
        ("rev-list", "--max-count=33", f"{_BASE}..{_CANDIDATE}"): b"c1\n",
        ("rev-list", "--merges", "--max-count=1", f"{_BASE}..{_CANDIDATE}"): b"",
    }
    protected = "src/llm_loop/tools/task_authority.py"
    assert protected not in _LOW and protected not in _MEDIUM

    def git(root, *args):
        if args in base_table:
            return base_table[args]
        if args[:3] == ("diff", "--raw", "-z"):
            return b":100644 100644 0000000 1111111 M\0" + protected.encode() + b"\0"
        if args[:4] == ("log", "--format=", "--name-only", "-z"):
            return f"{protected}\0".encode()
        if args[:3] == ("log", "--format=", "-p"):
            return b"+lease gate scope change\n"
        raise RuntimeError(f"unexpected git call: {args}")

    manifest = classify_and_plan(git, tmp_path, _BASE, _CANDIDATE, plan_id="p-high")
    assert manifest.classified is True
    assert manifest.tier == "high"  # conservative fallback for unclassified paths
    assert manifest.covered_paths == (protected,)
    assert any(o.kind == "full_r9_parallel" for o in manifest.obligations)


def test_classify_and_plan_unclassifiable_evidence_fail_closed(tmp_path) -> None:
    def broken_git(root, *args):
        raise RuntimeError("git unavailable")

    manifest = classify_and_plan(broken_git, tmp_path, _BASE, _CANDIDATE, plan_id="p-bad")
    assert manifest.classified is False
    assert manifest.tier == "high"
    assert manifest.obligations == ()
    assert manifest.reason in ("incomplete_or_unclassifiable_evidence", "unbound_or_empty_range")


def test_material_digest_binds_exact_material(tmp_path) -> None:
    manifest_low = classify_and_plan(_fake_git_low_readme, tmp_path, _BASE, _CANDIDATE, plan_id="p1")
    manifest_relabeled = classify_and_plan(
        _fake_git_low_readme, tmp_path, _BASE, "c" * 40, plan_id="p2"
    )
    assert manifest_low.material_digest != manifest_relabeled.material_digest
    rebuilt = classify_and_plan(_fake_git_low_readme, tmp_path, _BASE, _CANDIDATE, plan_id="p3")
    assert rebuilt.material_digest == manifest_low.material_digest
