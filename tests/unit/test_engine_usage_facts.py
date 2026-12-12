"""_record_round_usage_facts 抽取的语义守卫（R9 patch ad05a27990d7 P1 回归）.

原内联块的 run 级 reasoning_effective 是单调闩（一旦本轮有 reasoning_content 即
True 且 run 内不重置）；抽取初版在函数内初始化为 False 造成逐轮重置——本文件锁定
单调语义：后续轮次无 reasoning_content 也不得抹掉已有事实。tokens/reasoning_tokens
累加与 request.usage 落盘事件一并守护。
"""

from __future__ import annotations

import types

from llm_loop.core.loop.engine import LoopEngine


def _fake_engine():
    state = types.SimpleNamespace(
        vitals_rounds=0,
        vitals_tokens_in=0,
        vitals_tokens_out=0,
        cache_gate_stable_fp=None,
        last_cache_window_stable_fp=None,
        last_cache_window_model=None,
        cache_prefix_epoch=0,
        compact_event_seq=0,
        last_cache_window=None,
    )
    events: list[tuple[str, str, dict]] = []
    eng = types.SimpleNamespace(
        settings=types.SimpleNamespace(llm_model="fake-model"),
        _run_state=lambda: state,
        _kpi_accumulate_llm=lambda *a, **k: None,
        _event_append=lambda sid, etype, payload: events.append((sid, etype, payload)),
    )
    eng._record_round_usage_facts = LoopEngine._record_round_usage_facts.__get__(eng)
    return eng, events


def _resp(**overrides):
    base = dict(
        prompt_tokens=100,
        completion_tokens=50,
        prompt_cache_hit_tokens=20,
        reasoning_content="think",
        reasoning_tokens=7,
    )
    base.update(overrides)
    return types.SimpleNamespace(**base)


def _cap():
    return types.SimpleNamespace(timing=lambda **k: {"total_ms": k.get("total_ms", 0)})


def _call(eng, *, reasoning_effective, reasoning_tokens, resp):
    return eng._record_round_usage_facts(
        resp,
        rounds=1,
        llm_round_ms=12.0,
        planned_label="fake",
        model_used="fake-model",
        session_id="s1",
        messages=[],
        response_context_limit=None,
        response_max_output_tokens=None,
        response_chars_per_token=None,
        model_route_source="",
        model_route_authority="",
        provider_call=None,
        provider_call_coordinator=None,
        cap=_cap(),
        tokens_in=0,
        tokens_out=0,
        tokens_cache_hit=0,
        reasoning_effective=reasoning_effective,
        reasoning_tokens=reasoning_tokens,
        llm_ms_total=0.0,
    )


def test_reasoning_effective_latch_is_monotonic_across_rounds() -> None:
    """P1 回归：本轮有 reasoning → True；下一轮无 reasoning 不得重置为 False。"""
    eng, _ = _fake_engine()
    _, _, _, eff1, _, _ = _call(
        eng, reasoning_effective=False, reasoning_tokens=0, resp=_resp()
    )
    assert eff1 is True
    _, _, _, eff2, _, _ = _call(
        eng, reasoning_effective=eff1, reasoning_tokens=None, resp=_resp(reasoning_content=None)
    )
    assert eff2 is True  # 旧抽取实现此处返回 False（run 级闩被逐轮抹掉）


def test_reasoning_effective_stays_false_without_reasoning() -> None:
    eng, _ = _fake_engine()
    _, _, _, eff, _, _ = _call(
        eng, reasoning_effective=False, reasoning_tokens=None,
        resp=_resp(reasoning_content=None),
    )
    assert eff is False


def test_reasoning_tokens_accumulate() -> None:
    eng, _ = _fake_engine()
    *_, rt1, _ = _call(eng, reasoning_effective=False, reasoning_tokens=None, resp=_resp())
    assert rt1 == 7
    *_, rt2, _ = _call(
        eng, reasoning_effective=True, reasoning_tokens=rt1,
        resp=_resp(reasoning_content="more", reasoning_tokens=3),
    )
    assert rt2 == 10


def test_usage_accumulates_and_usage_event_appended() -> None:
    eng, events = _fake_engine()
    tin, tout, tcache, _, _, ms = _call(
        eng, reasoning_effective=False, reasoning_tokens=None, resp=_resp()
    )
    assert (tin, tout, tcache) == (100, 50, 20)
    assert ms == 12.0
    # 累加器正确传接（第二轮显式传第一轮返回值，不经 _call 的 0 初值）：
    tin2, tout2, tcache2, _, _, ms2 = eng._record_round_usage_facts(
        _resp(prompt_tokens=200, completion_tokens=80, prompt_cache_hit_tokens=0),
        rounds=2,
        llm_round_ms=12.0,
        planned_label="fake",
        model_used="fake-model",
        session_id="s1",
        messages=[],
        response_context_limit=None,
        response_max_output_tokens=None,
        response_chars_per_token=None,
        model_route_source="",
        model_route_authority="",
        provider_call=None,
        provider_call_coordinator=None,
        cap=_cap(),
        tokens_in=tin,
        tokens_out=tout,
        tokens_cache_hit=tcache,
        reasoning_effective=True,
        reasoning_tokens=None,
        llm_ms_total=ms,
    )
    assert (tin2, tout2, tcache2) == (300, 130, 20)
    assert ms2 == 24.0
    usages = [e for e in events if e[1] == "request.usage"]
    assert usages and usages[0][0] == "s1"
