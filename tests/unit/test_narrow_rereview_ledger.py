"""Real temp-ledger round-trip and fail-closed cases for the V13 narrow
re-review verdict ledger (candidate module; default unobserved by gates)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from llm_loop.introspection.narrow_rereview_ledger import (
    NarrowRereviewLedgerError,
    append_narrow_rereview_row,
    build_narrow_rereview_row,
    build_narrow_verify_ref,
    load_narrow_rereview_rows,
    narrow_rereview_acceptable,
)
from llm_loop.tools.review_continuation import (
    NarrowRereviewerBinding,
    NarrowRereviewVerdict,
)

_HEAD = "a" * 40
_TREE = "b" * 64
_DIFF = "c" * 64


def _binding() -> NarrowRereviewerBinding:
    return NarrowRereviewerBinding(
        lane_id="lane-test",
        head_sha=_HEAD,
        tree_sha256=_TREE,
        rereview_units=("u-1", "u-2"),
        policy_version="p1",
    )


def _verdict(
    outcomes: dict | None = None,
    p0: int = 0,
    p1: int = 0,
) -> NarrowRereviewVerdict:
    return NarrowRereviewVerdict(
        lane_id="lane-test",
        head_sha=_HEAD,
        tree_sha256=_TREE,
        policy_version="p1",
        unit_verdicts=outcomes or {"u-1": "pass", "u-2": "pass"},
        p0_count=p0,
        p1_count=p1,
    )


def _row(tmp_path: Path, verdict=None, binding=None) -> dict:
    return build_narrow_rereview_row(
        verdict=verdict or _verdict(),
        binding=binding or _binding(),
        parent_child_id="batch5",
        base_sha="1e4a00dfc",
        branch="feat/x",
        worktree=str(tmp_path / "wt"),
        model="glm-5.3",
        diff_sha256=_DIFF,
        reuse_units=("u-0",),
        plan_id="plan-9",
    )


def test_build_row_matches_obligation_schema_plus_narrow_fields(tmp_path):
    row = _row(tmp_path)
    for key in (
        "child_id",
        "lane_id",
        "base",
        "head",
        "branch",
        "worktree",
        "parent",
        "model",
        "diff_sha256",
        "state",
        "receipt_ref",
        "detail",
        "recorded_at",
    ):
        assert key in row, key
    assert row["state"] == "pass"
    assert row["parent"] == "batch5"
    assert row["child_id"].startswith("narrow:batch5:")
    assert row["narrow_tree_sha256"] == _TREE
    assert row["narrow_policy_version"] == "p1"
    assert row["narrow_rereview_units"] == ["u-1", "u-2"]
    assert row["narrow_reused_units"] == ["u-0"]
    assert len(row["narrow_identity_sha256"]) == 64
    assert row["narrow_unit_verdicts"] == {"u-1": "pass", "u-2": "pass"}
    assert row["plan_id"] == "plan-9"


def test_build_rejects_verdict_failing_binding_check(tmp_path):
    bad = NarrowRereviewVerdict(
        lane_id="lane-test",
        head_sha="f" * 40,
        tree_sha256=_TREE,
        policy_version="p1",
        unit_verdicts={"u-1": "pass"},
        p0_count=0,
        p1_count=0,
    )
    with pytest.raises(NarrowRereviewLedgerError):
        build_narrow_rereview_row(
            verdict=bad,
            binding=_binding(),
            parent_child_id="batch5",
            base_sha="1e4a00dfc",
            branch="feat/x",
            worktree=str(tmp_path / "wt"),
            model="glm-5.3",
            diff_sha256=_DIFF,
        )


def test_state_aggregation_block_and_revise(tmp_path):
    block = build_narrow_rereview_row(
        verdict=_verdict({"u-1": "block", "u-2": "pass"}, p0=1),
        binding=_binding(),
        parent_child_id="x",
        base_sha="b",
        branch="r",
        worktree="w",
        model="m",
        diff_sha256=_DIFF,
    )
    assert block["state"] == "block"
    revise = build_narrow_rereview_row(
        verdict=_verdict({"u-1": "pass", "u-2": "revise"}, p1=1),
        binding=_binding(),
        parent_child_id="x",
        base_sha="b",
        branch="r",
        worktree="w",
        model="m",
        diff_sha256=_DIFF,
    )
    assert revise["state"] == "revise"


def test_append_load_roundtrip_real_temp_ledger(tmp_path):
    ledger = tmp_path / "narrow-ledger.jsonl"
    row = _row(tmp_path)
    assert append_narrow_rereview_row(ledger, row) is True
    info = ledger.lstat()
    assert info.st_mode & 0o077 == 0  # owner-private file
    rows, error = load_narrow_rereview_rows(ledger)
    assert error is None
    assert len(rows) == 1
    assert rows[0] == row  # byte-faithful round trip


def test_acceptable_identity_scope_and_state_matrix(tmp_path):
    ledger = tmp_path / "narrow-ledger.jsonl"
    rows, error = load_narrow_rereview_rows(ledger)
    ok, reasons = narrow_rereview_acceptable(
        rows,
        lane_id="lane-test",
        head_sha=_HEAD,
        tree_sha256=_TREE,
        policy_version="p1",
        rereview_units=("u-1", "u-2"),
    )
    assert (ok, reasons) == (False, ("narrow_rereview_not_recorded",))

    append_narrow_rereview_row(ledger, _row(tmp_path))
    rows, error = load_narrow_rereview_rows(ledger)
    assert error is None
    ok, reasons = narrow_rereview_acceptable(
        rows,
        lane_id="lane-test",
        head_sha=_HEAD,
        tree_sha256=_TREE,
        policy_version="p1",
        rereview_units=("u-1", "u-2"),
    )
    assert (ok, reasons) == (True, ())

    ok, reasons = narrow_rereview_acceptable(
        rows,
        lane_id="lane-test",
        head_sha=_HEAD,
        tree_sha256=_TREE,
        policy_version="p1",
        rereview_units=("u-1",),
    )
    assert (ok, reasons) == (False, ("narrow_rereview_scope_mismatch",))

    ok, reasons = narrow_rereview_acceptable(
        rows,
        lane_id="lane-test",
        head_sha=_HEAD,
        tree_sha256="z" * 64,
        policy_version="p1",
        rereview_units=("u-1", "u-2"),
    )
    assert (ok, reasons) == (False, ("narrow_rereview_not_recorded",))


def test_later_revise_row_supersedes_pass(tmp_path):
    ledger = tmp_path / "narrow-ledger.jsonl"
    append_narrow_rereview_row(ledger, _row(tmp_path))
    append_narrow_rereview_row(
        ledger,
        _row(tmp_path, verdict=_verdict({"u-1": "pass", "u-2": "revise"}, p1=1)),
    )
    rows, _ = load_narrow_rereview_rows(ledger)
    ok, reasons = narrow_rereview_acceptable(
        rows,
        lane_id="lane-test",
        head_sha=_HEAD,
        tree_sha256=_TREE,
        policy_version="p1",
        rereview_units=("u-1", "u-2"),
    )
    assert ok is False
    assert reasons == ("narrow_rereview_state_revise",)


def test_torn_line_fails_closed(tmp_path):
    ledger = tmp_path / "narrow-ledger.jsonl"
    append_narrow_rereview_row(ledger, _row(tmp_path))
    with ledger.open("a", encoding="utf-8") as fh:
        fh.write('{"child_id": "torn-')  # simulated crash mid-write
    rows, error = load_narrow_rereview_rows(ledger)
    assert error == "ledger_corrupt_line:2"
    ok, reasons = narrow_rereview_acceptable(
        rows,
        lane_id="lane-test",
        head_sha=_HEAD,
        tree_sha256=_TREE,
        policy_version="p1",
        rereview_units=("u-1", "u-2"),
        ledger_error=error,
    )
    # The one readable row still matches, but the poisoned read is returned
    # verbatim and never proves acceptance for the unverifiable tail.
    assert (ok, reasons) == (False, ("ledger_corrupt_line:2",))
    full_rows, full_error = load_narrow_rereview_rows(ledger)
    assert full_error is not None
    assert narrow_rereview_acceptable(
        [],
        lane_id="lane-test",
        head_sha=_HEAD,
        tree_sha256=_TREE,
        policy_version="p1",
        rereview_units=("u-1", "u-2"),
    ) == (False, ("narrow_rereview_not_recorded",))


def test_matching_rows_never_prove_a_poisoned_read():
    # Even a fully matching readable prefix cannot prove acceptance while
    # the loader reported any ledger error: the error is returned verbatim.
    row = {
        "child_id": "narrow:x:abc",
        "lane_id": "lane-test",
        "head": _HEAD,
        "state": "pass",
        "narrow_tree_sha256": _TREE,
        "narrow_policy_version": "p1",
        "narrow_rereview_units": ["u-1", "u-2"],
    }
    assert narrow_rereview_acceptable(
        [row],
        lane_id="lane-test",
        head_sha=_HEAD,
        tree_sha256=_TREE,
        policy_version="p1",
        rereview_units=("u-1", "u-2"),
        ledger_error="ledger_unreadable:PermissionError",
    ) == (False, ("ledger_unreadable:PermissionError",))


def test_clean_ledger_proves_exact_acceptance(tmp_path):
    ledger = tmp_path / "narrow-ledger.jsonl"
    assert append_narrow_rereview_row(ledger, _row(tmp_path)) is True
    rows, error = load_narrow_rereview_rows(ledger)
    assert error is None
    assert narrow_rereview_acceptable(
        rows,
        lane_id="lane-test",
        head_sha=_HEAD,
        tree_sha256=_TREE,
        policy_version="p1",
        rereview_units=("u-1", "u-2"),
    ) == (True, ())


def test_symlinked_ledger_is_rejected_without_follow(tmp_path):
    real = tmp_path / "real-ledger.jsonl"
    real.write_text("", encoding="utf-8")
    link = tmp_path / "link-ledger.jsonl"
    os.symlink(real, link)
    assert append_narrow_rereview_row(link, _row(tmp_path)) is False
    assert real.read_text(encoding="utf-8") == ""  # nothing written through


def test_malformed_row_is_refused(tmp_path):
    ledger = tmp_path / "narrow-ledger.jsonl"
    assert append_narrow_rereview_row(ledger, {"child_id": ""}) is False
    assert (
        append_narrow_rereview_row(
            ledger,
            {"child_id": "x", "lane_id": "l", "head": "h", "state": "nope"},
        )
        is False
    )
    assert not ledger.exists()


def test_verify_ref_pins_file_and_sequence(tmp_path):
    ledger = tmp_path / "narrow-ledger.jsonl"
    append_narrow_rereview_row(ledger, _row(tmp_path))
    rows, error = load_narrow_rereview_rows(ledger)
    assert error is None
    ref = build_narrow_verify_ref(ledger, rows[0], seq=len(rows))
    assert ref.startswith("narrow-rereview:lane-test:")
    assert ref.endswith("@narrow-ledger.jsonl#seq1")
    assert _HEAD[:8] in ref
    assert f"tree{_TREE[:8]}" in ref
