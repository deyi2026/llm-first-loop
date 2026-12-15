"""D-P0 统一恢复增量：真实失败不被失败回执抵消 / 静态 pending 不误判 / 非收敛默认疑似观察.

零网络、零模型；只钉机械判据与策略纯函数。
"""

from __future__ import annotations

from llm_loop.core.loop.engine_services import round_progress_guard as guard
from llm_loop.core.loop.engine_services import tool_cycle
from llm_loop.core.loop.engine_services.nonconvergence_policy import (
    RECOVERY_REQUEST_BUDGET,
    decide_nonconvergence,
)
from llm_loop.core.message import ToolResult, ToolResultStatus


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


def test_real_failure_not_offset_by_new_failure_receipts():
    """真实失败：新增的失败回执不是进展证据，不得抵消 repeated_failure。"""

    verdict, _ = guard.advance_ledger(
        _ledger(),
        _facts(receipts_committed_total=12, repeated_call_result_failed=True),
    )
    assert verdict.new_evidence is True
    assert guard.REASON_REPEATED_FAILURE in verdict.reasons
    assert verdict.trip is True


def test_static_pending_poll_is_not_repeated_failure():
    """静态 pending 轮询（成功 + 权威状态未变）不得被误记为失败。"""

    verdict, state = guard.advance_ledger(
        _ledger(),
        _facts(
            receipts_committed_total=12,
            repeated_call_result_failed=False,
            duplicate_result_unchanged=True,
        ),
    )
    assert guard.REASON_REPEATED_FAILURE not in verdict.reasons
    assert state["no_evidence_rounds"] == 1


def test_static_pending_poll_reaches_bounded_no_new_evidence():
    """静态 pending 连续无权威进展 → 由既有 no_new_evidence 有界机制收敛（不新增门禁）。"""

    verdict, _ = guard.advance_ledger(
        _ledger(no_evidence_rounds=2),
        _facts(
            receipts_committed_total=12,
            repeated_call_result_failed=False,
            duplicate_result_unchanged=True,
        ),
    )
    assert guard.REASON_REPEATED_FAILURE not in verdict.reasons
    assert guard.REASON_NO_NEW_EVIDENCE in verdict.reasons


def test_authoritative_change_is_progress():
    """权威状态变化（新事实/终态）仍是进展：既不记失败也不累计无进展。"""

    verdict, state = guard.advance_ledger(
        _ledger(),
        _facts(
            receipts_committed_total=12,
            repeated_call_result_failed=False,
            duplicate_result_unchanged=False,
        ),
    )
    assert verdict.trip is False
    assert state["no_evidence_rounds"] == 0


def _result(status, content="x"):
    return ToolResult(
        status=status,
        content=content,
        tool_call_id="c1",
        tool_name="wait",
    )


def test_result_failed_reads_honest_status():
    for st in (
        ToolResultStatus.FAILURE,
        ToolResultStatus.ERROR,
        ToolResultStatus.TIMEOUT,
        ToolResultStatus.BLOCKED,
        ToolResultStatus.UNAUTHORIZED,
    ):
        assert tool_cycle._result_failed(_result(st)) is True
    assert tool_cycle._result_failed(_result(ToolResultStatus.SUCCESS)) is False
    assert tool_cycle._result_failed(None) is False


def test_authoritative_wait_key_ignores_countdown_churn():
    a = tool_cycle._authoritative_wait_key(
        _result(ToolResultStatus.SUCCESS, "state=running remaining_seconds=120 elapsed=12s")
    )
    b = tool_cycle._authoritative_wait_key(
        _result(ToolResultStatus.SUCCESS, "state=running remaining_seconds=97 elapsed=35s")
    )
    assert a and a == b


def test_authoritative_wait_key_tracks_state_change():
    a = tool_cycle._authoritative_wait_key(
        _result(ToolResultStatus.SUCCESS, "state=running remaining_seconds=120")
    )
    b = tool_cycle._authoritative_wait_key(
        _result(ToolResultStatus.SUCCESS, "state=completed remaining_seconds=0")
    )
    assert a != b


def test_nonconvergence_first_trip_is_suspected_not_terminal():
    d = decide_nonconvergence(recovery_used=False)
    assert d.suspected is True
    assert d.terminal is False
    assert d.continuation is False
    assert d.event == "llm.nonconvergence_suspected"
    assert d.recovery_requests_allowed == RECOVERY_REQUEST_BUDGET
    assert d.recovery_requests_remaining == RECOVERY_REQUEST_BUDGET


def test_nonconvergence_second_trip_requests_durable_continuation():
    """再触发（真正循环）：不终止任务，走既有 durable 自动接续。"""

    d = decide_nonconvergence(recovery_used=True)
    assert d.suspected is False
    assert d.terminal is False
    assert d.continuation is True
    assert d.event == "llm.nonconvergence_fuse"
    assert d.recovery_requests_remaining == 0


def _feed(g, text, *, drafts=0, persist=0):
    g.observe_checkpoint(
        reasoning_chars=len(text),
        reasoning_full=text,
        tool_draft_count=drafts,
        persist_seq=persist,
    )


def _looping_texts(n):
    texts = ["alpha beta gamma"]
    for _ in range(n):
        texts.append(texts[-1] + " alpha beta gamma")
    return texts


def test_guard_rearm_requires_fresh_full_streak():
    """疑似观察复位后必须重新攒满 windows 个合格窗口（单请求内有界恢复）。"""

    from llm_loop.core.loop.engine_services.nonconvergence_guard import NonconvergenceGuard

    g = NonconvergenceGuard(windows=3, jaccard_threshold=0.6, min_delta_tokens=2)
    for t in _looping_texts(3):
        _feed(g, t)
    assert g.tripped is True

    g.rearm()
    assert g.tripped is False

    more = _looping_texts(7)[4:]
    _feed(g, more[0])
    _feed(g, more[1])
    assert g.tripped is False
    _feed(g, more[2])
    assert g.tripped is True


def test_normal_long_reasoning_never_trips():
    """正常长推理（语义持续推进）不得被误截断。"""

    from llm_loop.core.loop.engine_services.nonconvergence_guard import NonconvergenceGuard

    g = NonconvergenceGuard(windows=3, jaccard_threshold=0.6, min_delta_tokens=2)
    text = "seed"
    for i in range(12):
        text += f" alpha{i} beta{i} gamma{i} delta{i}"
        _feed(g, text)
        assert g.tripped is False


def test_reasoning_with_new_drafts_or_writes_never_trips():
    """有新工具草稿 / 新持久写入的长推理不得被误截断。"""

    from llm_loop.core.loop.engine_services.nonconvergence_guard import NonconvergenceGuard

    g = NonconvergenceGuard(windows=3, jaccard_threshold=0.6, min_delta_tokens=2)
    for i, t in enumerate(_looping_texts(8)):
        _feed(g, t, drafts=i, persist=i)
        assert g.tripped is False


def test_engine_first_trip_suppresses_without_interrupting_request():
    """engine 流循环：疑似分支必须复位守卫，且不得在顶层 raise（不中断本请求）。"""

    import ast
    import pathlib

    from llm_loop.core.loop import engine as engine_mod

    tree = ast.parse(pathlib.Path(engine_mod.__file__).read_text(encoding="utf-8"))
    hits = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.If) and ast.unparse(node.test).strip() == "cap.fuse_tripped"
    ]
    assert hits, "未找到 cap.fuse_tripped 分支"
    node = hits[0]
    assert not any(isinstance(s, ast.Raise) for s in node.body), "疑似路径不得中断本请求"
    body_src = "\n".join(ast.unparse(s) for s in node.body)
    assert "rearm()" in body_src
    inner = [s for s in node.body if isinstance(s, ast.If) and s.orelse]
    assert inner, "缺少疑似/再触发分支"
    assert any(isinstance(s, ast.Raise) for s in inner[0].orelse)


def test_engine_second_trip_routes_to_existing_durable_handoff():
    """再触发必须复用既有 durable 交接通道（不新增调度层）。"""

    import pathlib

    from llm_loop.core.loop import engine as engine_mod

    src = pathlib.Path(engine_mod.__file__).read_text(encoding="utf-8")
    anchor = src.index('"llm.nonconvergence_fuse"')
    tail = src[anchor : anchor + 4000]
    assert "_record_round_boundary_handoff" in tail
    assert "REASON_BOUNDED_PROTECTION" in tail
    assert '"yield_bounded_protection"' in tail


def test_ui_hold_texts_do_not_claim_auto_continuation():
    """UI 真实状态：未放行原因不得宣称已自动接续。"""

    from llm_loop.web import yield_continuation as yc

    for rc in (yc.RC_CLAIM_POLICY, yc.RC_SUPERSEDED_BY_INGRESS):
        text = yc.HOLD_RECOVERY_CONDITIONS[rc]
        assert "已尝试自动接续但未放行" in text
        assert "需人工" in text
