"""P0（Owner 2026-12-12）：轮级有界保护必须区分三类外部等待事实。

真实缺陷（event_stream workspace 回执）：session 4d443578 在 2026-12-12
16:43/16:53/17:08/17:23/17:39/18:07/18:19/19:34 连续出现
``tool.repeat_observed tool=wait; exact_call_count=3`` 紧接
``run.yield handoff_recorded reasons=repeated_failure,bounded_protection``：
等待**已验证运行中**的后台 job（wait 回执 state=running/local_handle=true/
state_durable=true）被 ``round_progress_guard`` 当作"无进展"。

本文件是 RED→GREEN 的定向正反回归：

- 已验证运行中的外部等待 = 正常等待，**不**计 repeated_failure（正向）；
- 真实重复失败（无外部句柄）**仍然**触发 repeated_failure（反向，护栏不取消）；
- 未知/过期句柄（orphaned / cancel_requested / 读失败）**不得**被当作可信等待；
  **本轮调用确实在等**该句柄时，以独立 reason 触发有界保护（反向，fail-closed）；
  仅存在无关句柄时不得无条件触发（2026-12-23 活锁回归）；
- 让出类 run 终态**不得**杀掉本会话已授权的独立长任务；显式取消/异常终态仍然取消。
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from llm_loop.core.loop.engine_services import round_progress_guard as guard

# ───────────────────────── 事实构造 ─────────────────────────


def _facts(**over: Any) -> guard.RoundProgressFacts:
    base: dict[str, Any] = {
        "round": 1,
        "receipts_committed_total": 0,
        "frontier_total": None,
        "frontier_open": None,
        "obligations_outstanding": 0,
        "awaiting_external": False,
        "repeated_exact_call_count": 0,
        "consecutive_empty_searches": 0,
        "context_ratio": None,
        "persistence_degraded": False,
    }
    base.update(over)
    return guard.RoundProgressFacts(**base)


def _snap(**over: Any) -> dict[str, object]:
    snap: dict[str, object] = {
        "job_id": "job-1",
        "session_id": "s1",
        "state": "running",
        "exit_code": None,
        "killed": False,
        "cancel_requested": False,
        "local_handle": True,
        "durable": True,
        "state_durable": True,
        "command_sha256": "a" * 64,
        "origin_run_generation": "g1",
        "origin_operation_id": "op1",
    }
    snap.update(over)
    return snap


class _FakeRegistry:
    def __init__(self, snapshots: Any, *, raise_on_read: bool = False) -> None:
        self._snapshots = snapshots
        self._raise = raise_on_read

    def snapshots_for_session(self, session_id: str) -> tuple[dict[str, object], ...]:
        if self._raise:
            raise RuntimeError("registry unreadable")
        return tuple(self._snapshots)


def _engine(*, fp: str | None = None, count: int = 0) -> Any:
    bucket = SimpleNamespace(
        stagnation_state={"fp": fp, "count": count, "empty_count": 0},
        last_breakdown={},
        round_progress_receipts=0,
        round_progress_ledger=None,
    )
    return SimpleNamespace(
        _run_state=lambda: bucket,
        _tool_cycle=SimpleNamespace(_goal_frontier_counts=lambda sid: (None, None)),
        registry=SimpleNamespace(async_obligations=lambda sid: []),
    )


def _wait_fp(job_id: str | None = None, seconds: int = 120) -> str:
    """``tool_cycle._stagnation_fingerprint`` 同构指纹：``tool|canonical_json(args)``."""

    args: dict[str, Any] = {"seconds": seconds}
    if job_id is not None:
        args["job_id"] = job_id
    import json as _json

    return "wait|" + _json.dumps(args, ensure_ascii=False, sort_keys=True)


def _patch_registry(monkeypatch: pytest.MonkeyPatch, fake: _FakeRegistry) -> None:
    import llm_loop.tools.builtin.job_registry as jr

    monkeypatch.setattr(jr.JobRegistry, "instance", classmethod(lambda cls: fake))


# ───────────────────────── 纯判定：三分 ─────────────────────────


def test_matched_verified_wait_is_trusted_waiting_not_repeated_failure():
    """正向：本轮调用确实在等一个已验证 durable 运行中 job → 不得触发 repeated_failure。"""

    verdict, _ = guard.advance_ledger(
        None,
        _facts(
            repeated_exact_call_count=3,
            verified_external_waiting=1,
            matched_verified_external_waiting=1,
        ),
    )
    assert verdict.trip is False, verdict.reasons
    assert verdict.waiting is True
    assert guard.REASON_REPEATED_FAILURE not in verdict.reasons


def test_matched_verified_wait_does_not_accumulate_no_evidence():
    ledger = None
    for r in range(1, 12):
        verdict, ledger = guard.advance_ledger(
            ledger,
            _facts(
                round=r,
                repeated_exact_call_count=9,
                verified_external_waiting=2,
                matched_verified_external_waiting=2,
            ),
        )
        assert verdict.trip is False, (r, verdict.reasons)
        assert verdict.no_evidence_rounds == 0


def test_unrelated_running_job_must_not_mask_real_repeated_failure():
    """反向（Owner 风险 2）：无关在飞 job 不得掩盖真实重复失败。"""

    verdict, _ = guard.advance_ledger(
        None,
        _facts(
            repeated_exact_call_count=3,
            verified_external_waiting=1,  # 有在飞 job…
            matched_verified_external_waiting=0,  # …但本轮调用没在等它
        ),
    )
    assert verdict.trip is True
    assert verdict.waiting is False
    assert guard.REASON_REPEATED_FAILURE in verdict.reasons


def test_real_repeated_failure_without_external_handle_still_trips():
    """反向：护栏不取消——无任何外部句柄时 repeated_failure 仍然触发。"""

    verdict, _ = guard.advance_ledger(None, _facts(repeated_exact_call_count=3))
    assert verdict.trip is True
    assert guard.REASON_REPEATED_FAILURE in verdict.reasons


def test_matched_stale_handle_trips_distinct_reason_not_repeated_failure():
    """反向：本轮等的是无法验证的句柄 → 不误记 repeated_failure，但仍触发有界保护。"""

    verdict, _ = guard.advance_ledger(
        None,
        _facts(
            repeated_exact_call_count=3,
            unverified_external_handles=1,
            matched_unverified_external_handles=1,
        ),
    )
    assert verdict.trip is True
    assert guard.REASON_AWAITING_UNVERIFIED in verdict.reasons
    assert guard.REASON_REPEATED_FAILURE not in verdict.reasons
    assert verdict.waiting is False


def test_unrelated_stale_handle_does_not_mask_real_repeated_failure():
    """反向：与本轮无关的过期句柄不得掩盖真实重复失败（只报 repeated_failure）。"""

    verdict, _ = guard.advance_ledger(
        None,
        _facts(
            repeated_exact_call_count=3,
            unverified_external_handles=1,
            matched_unverified_external_handles=0,
        ),
    )
    assert verdict.trip is True
    assert guard.REASON_REPEATED_FAILURE in verdict.reasons
    # 本轮调用没有在等该句柄 → 不得按 awaiting_unverified 归因。
    assert guard.REASON_AWAITING_UNVERIFIED not in verdict.reasons


def test_unrelated_unverified_handle_alone_does_not_trip():
    """回归（2026-12-23 会话 896a6dce 活锁）：无关 orphan 句柄不得每轮无条件 trip。

    只有本轮调用确实在等该未验证句柄（matched>0）才触发；否则模型做别的任何
    工具调用都会被轮边界切断并自动接续，形成每代 run 1 轮的活锁。
    """

    verdict, _ = guard.advance_ledger(None, _facts(unverified_external_handles=1))
    assert verdict.trip is False, verdict.reasons
    assert guard.REASON_AWAITING_UNVERIFIED not in verdict.reasons


def test_matched_unverified_handle_alone_trips_without_repeat():
    verdict, _ = guard.advance_ledger(
        None,
        _facts(
            unverified_external_handles=1,
            matched_unverified_external_handles=1,
            current_call_job_refs=("job-1",),
        ),
    )
    assert verdict.trip is True
    assert guard.REASON_AWAITING_UNVERIFIED in verdict.reasons
    assert guard.REASON_REPEATED_FAILURE not in verdict.reasons


def test_matched_verified_wait_does_not_suppress_persistence_pressure():
    """反向（Owner 风险 2）：真实资源压力不被任何外部等待抑制。"""

    verdict, _ = guard.advance_ledger(
        None,
        _facts(
            persistence_degraded=True,
            verified_external_waiting=1,
            matched_verified_external_waiting=1,
        ),
    )
    assert verdict.trip is True
    assert guard.REASON_RESOURCE_PRESSURE in verdict.reasons


def test_matched_verified_wait_does_not_suppress_sustained_context_pressure():
    """反向：上下文持续高压在合法等待期间仍然累计并触发（等待不解释资源耗尽）。"""

    ledger = None
    last = None
    for r in range(6, 12):
        last, ledger = guard.advance_ledger(
            ledger,
            _facts(
                round=r,
                context_ratio=0.9,
                verified_external_waiting=1,
                matched_verified_external_waiting=1,
            ),
        )
    assert last is not None and last.trip is True
    assert guard.REASON_RESOURCE_PRESSURE in last.reasons


# ───────────────────────── 采集：程序事实，不信模型自报 ─────────────────────────


def test_collect_classifies_running_local_job_as_verified(monkeypatch):
    _patch_registry(monkeypatch, _FakeRegistry([_snap()]))
    facts = guard.collect_round_facts(_engine(), "s1", 1)
    assert facts.verified_external_waiting == 1
    assert facts.unverified_external_handles == 0
    assert facts.external_wait_source == "job_registry"


def test_collect_classifies_orphaned_handle_as_unverified(monkeypatch):
    _patch_registry(monkeypatch, _FakeRegistry([_snap(local_handle=False, state="orphaned")]))
    facts = guard.collect_round_facts(_engine(), "s1", 1)
    assert facts.verified_external_waiting == 0
    assert facts.unverified_external_handles == 1


def test_collect_classifies_cancel_requested_job_as_unverified(monkeypatch):
    _patch_registry(monkeypatch, _FakeRegistry([_snap(cancel_requested=True)]))
    facts = guard.collect_round_facts(_engine(), "s1", 1)
    assert facts.verified_external_waiting == 0
    assert facts.unverified_external_handles == 1


def test_collect_classifies_non_durable_running_job_as_unverified(monkeypatch):
    """Owner 风险 2：非 durable 句柄不得算可信等待（让出后接续方读不到权威状态）。"""

    _patch_registry(monkeypatch, _FakeRegistry([_snap(state_durable=False)]))
    facts = guard.collect_round_facts(_engine(), "s1", 1)
    assert facts.verified_external_waiting == 0
    assert facts.unverified_external_handles == 1


def test_collect_matches_current_call_job_ref(monkeypatch):
    """当前等待对象取自精确调用指纹（程序事实），只有匹配才抑制判据。"""

    _patch_registry(monkeypatch, _FakeRegistry([_snap(job_id="job-1")]))
    facts = guard.collect_round_facts(_engine(fp=_wait_fp("job-1"), count=3), "s1", 1)
    assert facts.matched_verified_external_waiting == 1
    assert facts.current_call_job_refs == ("job-1",)


def test_collect_unrelated_job_ref_is_not_matched(monkeypatch):
    _patch_registry(monkeypatch, _FakeRegistry([_snap(job_id="job-1")]))
    facts = guard.collect_round_facts(_engine(fp=_wait_fp("job-OTHER"), count=3), "s1", 1)
    assert facts.verified_external_waiting == 1
    assert facts.matched_verified_external_waiting == 0


def test_collect_wallclock_wait_without_job_id_is_not_matched(monkeypatch):
    """裸墙钟等待没有已验证外部对象 → 不得抑制任何判据。"""

    _patch_registry(monkeypatch, _FakeRegistry([_snap(job_id="job-1")]))
    facts = guard.collect_round_facts(_engine(fp=_wait_fp(None), count=3), "s1", 1)
    assert facts.matched_verified_external_waiting == 0


def test_collect_malformed_fingerprint_is_not_matched(monkeypatch):
    _patch_registry(monkeypatch, _FakeRegistry([_snap(job_id="job-1")]))
    for fp in ("wait|not-json", "no-pipe", "", None):
        facts = guard.collect_round_facts(_engine(fp=fp, count=3), "s1", 1)
        assert facts.matched_verified_external_waiting == 0, fp


def test_collect_matches_unverified_handle_referenced_by_current_call(monkeypatch):
    _patch_registry(monkeypatch, _FakeRegistry([_snap(job_id="job-1", state="orphaned", local_handle=False)]))
    facts = guard.collect_round_facts(_engine(fp=_wait_fp("job-1"), count=3), "s1", 1)
    assert facts.matched_unverified_external_handles == 1
    assert facts.matched_verified_external_waiting == 0


def test_collect_ignores_terminal_jobs(monkeypatch):
    _patch_registry(
        monkeypatch,
        _FakeRegistry(
            [
                _snap(job_id="a", state="completed", exit_code=0),
                _snap(job_id="b", state="failed", exit_code=143),
                _snap(job_id="c", state="killed", killed=True),
            ]
        ),
    )
    facts = guard.collect_round_facts(_engine(), "s1", 1)
    assert facts.verified_external_waiting == 0
    assert facts.unverified_external_handles == 0


def test_collect_registry_read_failure_is_not_trusted_waiting(monkeypatch):
    """fail-closed：读不到不等于在跑，不得据此取消保护。"""

    _patch_registry(monkeypatch, _FakeRegistry([], raise_on_read=True))
    facts = guard.collect_round_facts(_engine(), "s1", 1)
    assert facts.verified_external_waiting == 0
    assert facts.unverified_external_handles == 0
    assert facts.external_wait_source == "unreadable"


def test_evidence_exposes_external_wait_facts(monkeypatch):
    _patch_registry(monkeypatch, _FakeRegistry([_snap()]))
    verdict = guard.observe_round_progress(_engine(), "s1", 1)
    ev = verdict.evidence
    assert ev["verified_external_waiting"] == 1
    assert ev["unverified_external_handles"] == 0
    assert ev["external_wait_source"] == "job_registry"
    assert ev["external_job_refs"] == ["job-1"]


# ───────────────────────── 让出不杀已授权长任务 ─────────────────────────


def test_bounded_protection_yield_preserves_authorized_jobs():
    """只有 yield_bounded_protection 保留在飞 job（该终态已过子任务结算闸）。"""

    assert guard.preserves_authorized_jobs_on_run_end("yield_bounded_protection") is True


@pytest.mark.parametrize(
    "reason",
    [
        # 轮预算边界不保证 obligation 已结算：必须保持既有级联取消（结构化并发契约）。
        "max_iterations",
        "cancelled",
        "error",
        "truncation_receipt_not_durable",
        "completed",
        "",
    ],
)
def test_non_yield_end_reasons_still_cancel(reason: str):
    assert guard.preserves_authorized_jobs_on_run_end(reason) is False


# ───────────────────────── 端到端：真实 wait 轮询场景 ─────────────────────────


def test_observe_polling_running_job_does_not_yield(monkeypatch):
    """复现 4d443578 真实序列：连续同参 wait 轮询已验证运行中的 job 不得让出。"""

    _patch_registry(monkeypatch, _FakeRegistry([_snap()]))
    eng = _engine(fp=_wait_fp("job-1"), count=3)
    verdict = guard.observe_round_progress(eng, "s1", 9)
    assert verdict.trip is False, verdict.reasons
    assert verdict.waiting is True
    assert guard.REASON_REPEATED_FAILURE not in verdict.reasons


def test_observe_polling_without_job_still_yields(monkeypatch):
    """反向：无任何在飞 job 时，同样的连击仍然触发 repeated_failure。"""

    _patch_registry(monkeypatch, _FakeRegistry([]))
    eng = _engine(fp=_wait_fp("job-1"), count=3)
    verdict = guard.observe_round_progress(eng, "s1", 9)
    assert verdict.trip is True
    assert guard.REASON_REPEATED_FAILURE in verdict.reasons


def test_observe_unrelated_running_job_still_yields_repeated_failure(monkeypatch):
    """反向（Owner 风险 2）：有在飞 job 但本轮调用与它无关 → 真实重复失败仍让出。"""

    _patch_registry(monkeypatch, _FakeRegistry([_snap(job_id="job-1")]))
    eng = _engine(fp='read_file|{"path": "/tmp/x"}', count=3)
    verdict = guard.observe_round_progress(eng, "s1", 9)
    assert verdict.trip is True
    assert verdict.waiting is False
    assert guard.REASON_REPEATED_FAILURE in verdict.reasons


def test_observe_bare_wallclock_wait_with_job_running_still_yields(monkeypatch):
    """反向：裸墙钟 wait 无已验证等待对象，不得借在飞 job 掩盖连击。"""

    _patch_registry(monkeypatch, _FakeRegistry([_snap(job_id="job-1")]))
    eng = _engine(fp=_wait_fp(None), count=3)
    verdict = guard.observe_round_progress(eng, "s1", 9)
    assert verdict.trip is True
    assert guard.REASON_REPEATED_FAILURE in verdict.reasons


def test_observe_polling_orphaned_job_holds_with_distinct_reason(monkeypatch):
    _patch_registry(monkeypatch, _FakeRegistry([_snap(local_handle=False, state="orphaned")]))
    eng = _engine(fp=_wait_fp("job-1"), count=3)
    verdict = guard.observe_round_progress(eng, "s1", 9)
    assert verdict.trip is True
    assert guard.REASON_AWAITING_UNVERIFIED in verdict.reasons
    assert guard.REASON_REPEATED_FAILURE not in verdict.reasons


def test_observe_polling_non_durable_job_holds_with_distinct_reason(monkeypatch):
    """反向：非 durable 句柄不得当可信等待（让出后接续方读不到权威状态）。"""

    _patch_registry(monkeypatch, _FakeRegistry([_snap(state_durable=False)]))
    eng = _engine(fp=_wait_fp("job-1"), count=3)
    verdict = guard.observe_round_progress(eng, "s1", 9)
    assert verdict.trip is True
    assert guard.REASON_AWAITING_UNVERIFIED in verdict.reasons
    assert guard.REASON_REPEATED_FAILURE not in verdict.reasons


# ───────────────────────── 引擎接线（防回退） ─────────────────────────


def _engine_source() -> str:
    from pathlib import Path

    import llm_loop.core.loop.engine as engine_mod

    return Path(engine_mod.__file__).read_text(encoding="utf-8")


def test_engine_run_end_cancel_is_gated_by_reverified_preserve():
    src = _engine_source()
    # run 末跳过 cancel_session 必须走「重新核验」入口，而不是只看 reason 的纯谓词。
    assert "_authorized_jobs_preserved_at_run_end(" in src
    assert "preserves_authorized_jobs_on_run_end(" in src
    # 旧的"任何非 completed 终态都无条件级联取消"写法必须已消失。
    assert 'if _run_end_reason != "completed":\n' not in src


def test_engine_budget_handoff_carries_external_wait_identity():
    src = _engine_source()
    assert "external_wait_evidence(" in src


# ───────── run 末跳过 cancel_session 的三条安全前提（Owner 风险 3）─────────


def _run_end_stub() -> Any:
    return SimpleNamespace(_event_store=object())


def _patch_run_end_premises(
    monkeypatch: pytest.MonkeyPatch,
    *,
    allowed: Any = (True, ""),
    cancel: str = "",
    scan: Any = None,
    generation: str = "g1",
    handoff_generation: str | None = None,
    non_durable: Any = frozenset(),
    non_durable_source: str = "job_registry",
) -> None:
    import llm_loop.core.loop.engine as engine_mod

    def _yield_allowed(engine: Any, session_id: str) -> tuple[bool, str]:
        if isinstance(allowed, Exception):
            raise allowed
        return allowed

    def _scan(event_store: Any, session_id: str) -> dict[str, Any]:
        if isinstance(scan, Exception):
            raise scan
        if scan is None:
            return {
                "status": "known",
                "handoffs": [
                    {
                        "seq": 1,
                        "payload": {
                            "origin_run_generation": (
                                generation if handoff_generation is None else handoff_generation
                            )
                        },
                    }
                ],
            }
        return scan

    def _non_durable(session_id: str) -> tuple[frozenset[str], str]:
        if isinstance(non_durable, Exception):
            raise non_durable
        return frozenset(non_durable), non_durable_source

    monkeypatch.setattr(engine_mod._yh, "yield_allowed", _yield_allowed)
    monkeypatch.setattr(engine_mod._yh, "scan_yield_handoffs", _scan)
    monkeypatch.setattr(engine_mod, "_background_cancel_reason", lambda e, s: cancel)
    if non_durable is not None:
        monkeypatch.setattr(engine_mod, "non_preservable_inflight_job_ids", _non_durable)
    monkeypatch.setattr(
        engine_mod, "_current_run_generation", SimpleNamespace(get=lambda: generation)
    )


def _preserve(monkeypatch: pytest.MonkeyPatch, reason: str = "yield_bounded_protection", **kw: Any) -> bool:
    import llm_loop.core.loop.engine as engine_mod

    _patch_run_end_premises(monkeypatch, **kw)
    return bool(
        engine_mod.LoopEngine._authorized_jobs_preserved_at_run_end(_run_end_stub(), "s1", reason)
    )


def test_run_end_preserves_when_all_premises_verified(monkeypatch):
    assert _preserve(monkeypatch) is True


@pytest.mark.parametrize("reason", ["max_iterations", "cancelled", "error", "completed", ""])
def test_run_end_never_preserves_for_non_yield_reasons(monkeypatch, reason: str):
    assert _preserve(monkeypatch, reason=reason) is False


def test_run_end_fails_closed_when_obligations_outstanding(monkeypatch):
    assert _preserve(monkeypatch, allowed=(False, "outstanding_obligations")) is False


def test_run_end_fails_closed_when_obligations_unreadable(monkeypatch):
    assert _preserve(monkeypatch, allowed=(False, "obligations_unknown")) is False


def test_run_end_fails_closed_when_obligations_read_raises(monkeypatch):
    assert _preserve(monkeypatch, allowed=RuntimeError("registry down")) is False


def test_run_end_fails_closed_when_cancelled(monkeypatch):
    assert _preserve(monkeypatch, cancel="user_cancelled") is False


def test_run_end_fails_closed_when_handoff_not_durable(monkeypatch):
    assert _preserve(monkeypatch, scan={"status": "unknown", "handoffs": []}) is False


def test_run_end_fails_closed_when_no_handoff_recorded(monkeypatch):
    assert _preserve(monkeypatch, scan={"status": "known", "handoffs": []}) is False


def test_run_end_fails_closed_when_handoff_scan_raises(monkeypatch):
    assert _preserve(monkeypatch, scan=RuntimeError("event store down")) is False


def test_run_end_fails_closed_when_only_historical_generation_handoff(monkeypatch):
    # 历史代次的 durable 交接**不得**授权本 run 保留在飞 job。
    assert _preserve(monkeypatch, handoff_generation="g0") is False


def test_run_end_fails_closed_when_handoff_generation_unknown(monkeypatch):
    assert _preserve(monkeypatch, handoff_generation="unknown") is False


def test_run_end_fails_closed_when_current_generation_unreadable(monkeypatch):
    assert _preserve(monkeypatch, generation="") is False


@pytest.mark.parametrize(
    ("snapshot", "preserve"),
    [
        pytest.param(_snap(), True, id="durable"),
        pytest.param(_snap(state_durable=False), False, id="not-durable"),
        pytest.param(_snap(cancel_requested=True), False, id="cancel-requested"),
    ],
)
def test_run_end_checks_actual_registry_flags(monkeypatch, snapshot, preserve):
    _patch_registry(monkeypatch, _FakeRegistry([snapshot]))
    # Exercise the real registry classification through the run-end decision.
    assert _preserve(monkeypatch, non_durable=None) is preserve


def test_run_end_fails_closed_when_job_registry_unreadable(monkeypatch):
    assert _preserve(monkeypatch, non_durable_source="unreadable") is False


def test_run_end_fails_closed_when_job_facts_raise(monkeypatch):
    assert _preserve(monkeypatch, non_durable=RuntimeError("registry down")) is False


def test_non_preservable_inflight_job_ids_reads_registry(monkeypatch):
    _patch_registry(
        monkeypatch,
        _FakeRegistry([_snap(state_durable=False), _snap(job_id="job-2")]),
    )
    ids, source = guard.non_preservable_inflight_job_ids("s1")
    assert source == "job_registry"
    assert ids == frozenset({"job-1"})


def test_non_preservable_inflight_job_ids_ignores_durable_and_terminal(monkeypatch):
    _patch_registry(
        monkeypatch,
        _FakeRegistry([_snap(job_id="job-1"), _snap(job_id="job-2", state="completed")]),
    )
    ids, source = guard.non_preservable_inflight_job_ids("s1")
    assert source == "job_registry"
    assert ids == frozenset()


def test_non_preservable_inflight_job_ids_unreadable_is_fail_closed(monkeypatch):
    _patch_registry(monkeypatch, _FakeRegistry([], raise_on_read=True))
    ids, source = guard.non_preservable_inflight_job_ids("s1")
    assert source == "unreadable"
    assert ids == frozenset()


def test_non_preservable_inflight_job_ids_flags_cancel_requested(monkeypatch):
    # durable 取消事实已发生 → 保留会让撤销失效，必须算作不可保留。
    _patch_registry(monkeypatch, _FakeRegistry([_snap(cancel_requested=True)]))
    ids, source = guard.non_preservable_inflight_job_ids("s1")
    assert source == "job_registry"
    assert ids == frozenset({"job-1"})


# ───────── 跨 Run 取消契约：被保留代次必须能被后续非 completed run 收掉 ─────────


def _cascade_stub() -> tuple[Any, list[tuple[str, str]]]:
    calls: list[tuple[str, str]] = []

    def _cancel(session_id: str, *, run_generation: str = "") -> int:
        calls.append((session_id, run_generation))
        return 0

    stub = SimpleNamespace(
        _event_store=object(),
        registry=SimpleNamespace(cancel_session=_cancel),
    )
    return stub, calls


def _patch_cascade_scan(monkeypatch: pytest.MonkeyPatch, scan: Any, generation: str = "g2") -> None:
    import llm_loop.core.loop.engine as engine_mod

    def _scan(event_store: Any, session_id: str) -> dict[str, Any]:
        if isinstance(scan, Exception):
            raise scan
        return scan

    monkeypatch.setattr(engine_mod._yh, "scan_yield_handoffs", _scan)
    monkeypatch.setattr(
        engine_mod, "_current_run_generation", SimpleNamespace(get=lambda: generation)
    )


def test_cascade_cancels_preserved_generation(monkeypatch):
    import llm_loop.core.loop.engine as engine_mod

    stub, calls = _cascade_stub()
    _patch_cascade_scan(
        monkeypatch,
        {"status": "known", "handoffs": [{"seq": 1, "payload": {"origin_run_generation": "g1"}}]},
    )
    engine_mod.LoopEngine._cancel_preserved_generation_jobs(stub, "s1")
    assert calls == [("s1", "g1")]


def test_cascade_skips_current_unknown_and_empty_generations(monkeypatch):
    import llm_loop.core.loop.engine as engine_mod

    stub, calls = _cascade_stub()
    _patch_cascade_scan(
        monkeypatch,
        {
            "status": "known",
            "handoffs": [
                {"seq": 1, "payload": {"origin_run_generation": "g2"}},
                {"seq": 2, "payload": {"origin_run_generation": "unknown"}},
                {"seq": 3, "payload": {"origin_run_generation": ""}},
                {"seq": 4, "payload": {}},
            ],
        },
    )
    engine_mod.LoopEngine._cancel_preserved_generation_jobs(stub, "s1")
    assert calls == []


def test_cascade_dedupes_repeated_generations(monkeypatch):
    import llm_loop.core.loop.engine as engine_mod

    stub, calls = _cascade_stub()
    _patch_cascade_scan(
        monkeypatch,
        {
            "status": "known",
            "handoffs": [
                {"seq": 1, "payload": {"origin_run_generation": "g1"}},
                {"seq": 2, "payload": {"origin_run_generation": "g1"}},
                {"seq": 3, "payload": {"origin_run_generation": "g0"}},
            ],
        },
    )
    engine_mod.LoopEngine._cancel_preserved_generation_jobs(stub, "s1")
    assert calls == [("s1", "g1"), ("s1", "g0")]


def test_cascade_no_action_when_facts_unavailable(monkeypatch):
    import llm_loop.core.loop.engine as engine_mod

    stub, calls = _cascade_stub()
    _patch_cascade_scan(monkeypatch, {"status": "unknown", "handoffs": []})
    engine_mod.LoopEngine._cancel_preserved_generation_jobs(stub, "s1")
    assert calls == []


def test_cascade_no_action_when_scan_raises(monkeypatch):
    import llm_loop.core.loop.engine as engine_mod

    stub, calls = _cascade_stub()
    _patch_cascade_scan(monkeypatch, RuntimeError("event store down"))
    engine_mod.LoopEngine._cancel_preserved_generation_jobs(stub, "s1")
    assert calls == []


def test_engine_run_end_cascades_to_preserved_generations():
    src = _engine_source()
    assert "_cancel_preserved_generation_jobs(session_id)" in src
