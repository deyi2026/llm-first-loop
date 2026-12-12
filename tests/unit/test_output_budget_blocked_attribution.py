"""P0 2026-12-12: 预算类 blocked_before_transport 单独归因（不混 projection_invalid）.

原缺陷（run f5987ca9bf2b4d118fba271418af0457，事件 seq1454-1463 + action_trace
2026-12-11T20:15:18 "output budget blocked before transport: context_window_exhausted"）:
minimax provider 未配 chars_per_token → routing 回退全局默认 0.6 → 620538 chars
估算 ≈1.03M tokens ≥ 1M 窗口 → client 把预算 blocked 抛成 LLMProjectionError →
engine 结构投影路径：messages=[] 清空重入 → preflight 在空列表上虚假报
active_run_ingress_missing:1 → 无损重建一轮（retired=0）→ 二次同样 blocked →
fail-closed 终止为 projection_invalid（错误文案「provider wire 未通过机械结构校验」）。

修复：LLMOutputBudgetBlockedError 平级类型（budget_facts 原样携带）+ engine 先行
预算分支——单独归因 output_budget_blocked、不重建、不终止为 projection_invalid；
结构投影语义零回退（合法重建能继续、二次拒绝 fail-closed 原样保留）。
"""

from __future__ import annotations

from unittest import mock

import pytest

from llm_loop.llm.client import LLMClient
from llm_loop.llm.errors import LLMOutputBudgetBlockedError, LLMProjectionError
from llm_loop.llm.output_budget import OutputBudgetRequest
from tests.unit.test_llm_client import _FakeStreamCtx


def _client() -> LLMClient:
    return LLMClient(
        api_key="test",
        base_url="https://fake.local/v1",
        model="m",
        provider="minimax",
        timeout_s=1.0,
    )


def _wire_client(engine) -> LLMClient:
    client = _client()
    engine.llm_pool.default_client = client
    return client


# ── client 级：类型分离与估算事实携带 ──


def test_client_budget_blocked_raises_dedicated_type_not_projection():
    """预算 blocked 必须是独立类型（engine isinstance 分流依据），非 LLMProjectionError."""
    client = _client()
    # 复现原场景量级：≈62 万 chars 载荷（原事故 620538 chars）× cpt=0.6 → 估算 ≥ 1M tokens ≥ 窗口
    big = "测" * 620_000
    messages = [
        {"role": "system", "content": "s"},
        {"role": "user", "content": big},
    ]
    request = OutputBudgetRequest(context_window=1_000_000, chars_per_token=0.6)
    with pytest.raises(LLMOutputBudgetBlockedError) as exc_info:
        list(client.chat_stream(messages, [], budget_request=request))
    exc = exc_info.value
    assert not isinstance(exc, LLMProjectionError)
    assert exc.blocked_reason == "context_window_exhausted"
    facts = exc.budget_facts
    assert facts["context_window"] == 1_000_000
    assert facts["chars_per_token"] == 0.6
    assert facts["estimated_input_tokens"] is not None
    assert facts["estimated_input_tokens"] >= 1_000_000
    assert facts["output_budget_blocked_reason"] == "context_window_exhausted"


def test_client_budget_blocked_is_protocol_dispatch_independent():
    """blocked 判定在协议分发之前（chat_stream 先解析预算再进 _stream_*）——
    anthropic/google/openai 同一口径，协议矩阵不改变类型归属."""
    client = _client()
    big = "测" * 620_000
    messages = [
        {"role": "system", "content": "s"},
        {"role": "user", "content": big},
    ]
    request = OutputBudgetRequest(context_window=1_000_000, chars_per_token=0.6)
    with pytest.raises(LLMOutputBudgetBlockedError):
        list(client.chat_stream(messages, [], budget_request=request))


def test_client_budget_ok_when_density_configured():
    """同量级载荷在合理密度（观测 2.7746）下估算 ≈224K tokens << 1M 窗口 → 不 blocked."""
    client = _client()
    big = "测" * 620_000
    messages = [
        {"role": "system", "content": "s"},
        {"role": "user", "content": big},
    ]
    request = OutputBudgetRequest(context_window=1_000_000, chars_per_token=2.7746)
    with mock.patch.object(client, "_client") as transport:
        transport.stream.return_value = _FakeStreamCtx(
            [
                'data: {"choices": [{"delta": {"content": "ok"}}]}',
                'data: {"choices": [{"delta": {}, "finish_reason": "stop"}]}',
                "data: [DONE]",
            ]
        )
        list(client.chat_stream(messages, [], budget_request=request))
    assert transport.stream.call_count == 1


# ── engine 级：单独归因、不重建、零传输、终态语义 ──


def _blocked_kwargs() -> dict:
    return {
        "budget_request": OutputBudgetRequest(context_window=1_000_000, chars_per_token=0.6)
    }


def test_engine_budget_blocked_attributed_separately(build_test_engine, monkeypatch):
    """engine 对预算 blocked 单独归因：run_end_reason=output_budget_blocked，
    不走投影重建、不终止为 projection_invalid，事件携带预算估算事实."""
    engine, _ = build_test_engine([])
    from llm_loop.event_log.store import EventStore

    engine._event_store = EventStore(str(engine.settings.data_dir) + "/event_logs")
    client = _wire_client(engine)
    monkeypatch.setattr(engine, "_budget_request_kwargs", lambda *a, **k: _blocked_kwargs())
    big = "测" * 620_000
    sid = engine.session.create()
    with mock.patch.object(client, "_client") as transport:
        result = engine.run(sid, big)
        # 零传输：预算在进入 provider 前阻断（零副作用、无伪造工具对、无重放）
        assert transport.stream.call_count == 0
    assert result.run_end_reason == "output_budget_blocked"
    assert "输出预算传输前阻断" in result.final_answer
    assert "上下文投影失败" not in result.final_answer
    assert not result.projection_validator_failed
    assert not result.projection_rebuilt
    events = engine._event_store.read(sid)
    types = [e.type for e in events]
    assert "llm.output_budget_blocked" in types
    assert "provider.projection.rebuild" not in types
    blocked_event = next(e for e in events if e.type == "llm.output_budget_blocked")
    assert blocked_event.payload["blocked_reason"] == "context_window_exhausted"
    facts = blocked_event.payload["budget_facts"]
    assert facts["context_window"] == 1_000_000
    assert facts["chars_per_token"] == 0.6
    assert facts["estimated_input_tokens"] >= 1_000_000


def test_engine_budget_blocked_then_recovered_run_succeeds(build_test_engine, monkeypatch):
    """重复恢复正例：blocked 终态后同会话再次 run（正常预算）→ 正常完成，消息面无残留."""
    engine, _ = build_test_engine([])
    client = _wire_client(engine)
    monkeypatch.setattr(engine, "_budget_request_kwargs", lambda *a, **k: _blocked_kwargs())
    big = "测" * 620_000
    sid = engine.session.create()
    with mock.patch.object(client, "_client") as transport:
        first = engine.run(sid, big)
        assert first.run_end_reason == "output_budget_blocked"
        # 恢复：撤掉失真预算注入，同会话正常预算下再次 run
        monkeypatch.setattr(engine, "_budget_request_kwargs", lambda *a, **k: {})
        transport.stream.return_value = _FakeStreamCtx(
            [
                'data: {"choices": [{"delta": {"content": "recovered"}}]}',
                'data: {"choices": [{"delta": {}, "finish_reason": "stop"}]}',
                "data: [DONE]",
            ]
        )
        second = engine.run(sid, "继续")
    assert second.run_end_reason != "output_budget_blocked"
    assert "recovered" in second.final_answer


def test_engine_real_projection_violation_still_fail_closed(build_test_engine, monkeypatch):
    """反例守卫：真实结构违规（wire 缺失 active ingress 标记且重建无法修复）仍走
    projection_invalid fail-closed——预算归因分支不得吞掉结构语义."""
    engine, _ = build_test_engine([])
    client = _wire_client(engine)
    from types import SimpleNamespace

    def damaged_wire(sess, *args, **kwargs):
        # 每次构建都产出缺 ingress 标记的陈旧 wire
        return [{"role": "system", "content": "STALE_WIRE"}]

    def broken_rebuild(sess, *args, **kwargs):
        # 保守重建也失败（state != "rebuilt"）→ 不替换消息 → client 完整校验拒绝
        return SimpleNamespace(
            state="cannot_rebuild",
            messages=(),
            projected_chars=0,
            budget_chars=0,
            total_groups=0,
            retired_groups=0,
            detail="test_broken_rebuild",
        )

    monkeypatch.setattr(engine, "_build_llm_messages", damaged_wire)
    monkeypatch.setattr(engine, "_build_conservative_active_run_messages", broken_rebuild)
    sid = engine.session.create()
    with mock.patch.object(client, "_client") as transport:
        transport.stream.return_value = _FakeStreamCtx([])
        result = engine.run(sid, "STRUCT_CASE")
    assert result.run_end_reason == "projection_invalid"
    assert "上下文投影失败" in result.final_answer
    assert result.projection_validator_failed
