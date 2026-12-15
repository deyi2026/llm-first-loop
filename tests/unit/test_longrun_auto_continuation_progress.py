"""通用自动接续：轮级进展判定不得把正常等待/重复成功调用误判为失败（零网络）.

真实回归案例 ``ycont_d705b12437be``：``review_admission`` 成功返回 pending（工具回执已提交、
``new_evidence=true``）仍被判为 ``repeated_failure``。本文件只钉机械判据：

- 重复同一精确调用但本轮**有**新回执（调用成功）→ 不是失败，不得记 ``repeated_failure``；
- 重复同一精确调用且本轮**无**新回执 → 真实重复失败，仍必须有界恢复；
- 重复同一精确调用且**结果指纹未变**（同一调用+同指纹）→ 真实无进展，按既有
  ``no_new_evidence`` 有界恢复（准确归因，不是失败）；
- 已验证的外部等待（JobRegistry 精确匹配）仍抑制判据（既有契约不变）。
"""

from __future__ import annotations

from llm_loop.core.loop.engine_services import round_progress_guard as guard


def _facts(**over):
    base = dict(
        round=8,
        receipts_committed_total=10,
        frontier_total=3,
        frontier_open=2,
        obligations_outstanding=0,
        awaiting_external=False,
        verified_external_waiting=0,
        unverified_external_handles=0,
        current_call_job_refs=(),
        matched_verified_external_waiting=0,
        matched_unverified_external_handles=0,
        repeated_exact_call_count=3,
        consecutive_empty_searches=0,
        context_ratio=0.1,
        persistence_degraded=False,
    )
    base.update(over)
    return guard.RoundProgressFacts(**base)


def _ledger(**over):
    base = {
        "rounds_observed": 3,
        "last_receipts_total": 9,
        "last_frontier_total": 3,
        "last_frontier_open": 2,
        "no_evidence_rounds": 0,
        "pressure_rounds": 0,
        "last_round": 7,
    }
    base.update(over)
    return base


def test_successful_pending_poll_is_not_repeated_failure():
    """真实案例：成功 pending 轮询 + 本轮有新回执 → 不得记 repeated_failure."""

    verdict, _ = guard.advance_ledger(_ledger(), _facts())
    assert verdict.new_evidence is True
    assert guard.REASON_REPEATED_FAILURE not in verdict.reasons
    assert verdict.trip is False


def test_repeated_failure_without_new_evidence_still_trips():
    """真实重复失败（重复同一调用且本轮无新回执）仍必须有界恢复."""

    verdict, _ = guard.advance_ledger(_ledger(), _facts(receipts_committed_total=9))
    assert guard.REASON_REPEATED_FAILURE in verdict.reasons
    assert verdict.trip is True


def test_duplicate_call_with_unchanged_result_is_bounded_as_no_new_evidence():
    """同一调用+同结果指纹 = 真实无进展 → 有界（no_new_evidence），但不是失败."""

    verdict, state = guard.advance_ledger(
        _ledger(no_evidence_rounds=2), _facts(duplicate_result_unchanged=True)
    )
    assert guard.REASON_REPEATED_FAILURE not in verdict.reasons
    assert guard.REASON_NO_NEW_EVIDENCE in verdict.reasons
    assert verdict.trip is True
    assert state["no_evidence_rounds"] == 3


def test_duplicate_call_with_changed_result_is_progress():
    """同一调用但结果指纹已变（真实新信息）→ 不得累计无进展."""

    verdict, state = guard.advance_ledger(
        _ledger(no_evidence_rounds=2), _facts(duplicate_result_unchanged=False)
    )
    assert verdict.reasons == ()
    assert state["no_evidence_rounds"] == 0


def test_verified_external_wait_still_suppresses():
    """既有契约：当前调用精确匹配的已验证 durable 运行中 job 仍抑制判据."""

    verdict, _ = guard.advance_ledger(
        _ledger(),
        _facts(receipts_committed_total=9, matched_verified_external_waiting=1),
    )
    assert verdict.waiting is True
    assert verdict.reasons == ()
