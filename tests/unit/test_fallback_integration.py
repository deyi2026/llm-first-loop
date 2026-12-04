"""P2-6(2026-08-15)：fallback 引擎级集成测试（审计补强项）.

构造真实 `_try_fallback_chain` 触发路径（非单测直接调 mixin）：
FakeLLM 主模型首轮抛 HTTP 500 → 引擎沿 MODEL_FALLBACKS 链降级成功。
断言：回答来自降级模型 + 当前用户结构化 fallback_receipt + architecture_status 快照
降级态可见；成功降级事实不写入会话 prompt；4xx 不进入 availability failover。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from llm_loop.core.message import Message, MessageSource
from llm_loop.llm.client import LLMResponse
from llm_loop.llm.errors import LLMHTTPError, LLMNetworkError, LLMTimeoutError
from llm_loop.llm.pool import ModelClientPool
from llm_loop.llm.providers import load_registry
from tests.conftest import FakeLLM


def _wire_fallback_pool(engine, fake_primary, fake_settings, monkeypatch):
    """把引擎的 llm_pool 换成"主 fake 失败 + fb provider 成功"的真实注册表池."""
    import dataclasses

    # client_params 从环境变量读 key（密钥不出域语义）——测试进程补 fake env
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    new_settings = dataclasses.replace(  # Settings frozen → replace 重建（非打补丁）
        fake_settings,
        model_providers_raw=json.dumps(
            {
                "primary": {
                    "api_key_env": "LLM_API_KEY",
                    "base_url": "https://fake.local/v1",
                    "models": {"fake-model": {}},
                },
                "fb": {
                    "api_key_env": "LLM_API_KEY",
                    "base_url": "https://fake-fb.local/v1",
                    "models": {"fb-model": {}},
                },
            }
        ),
        model_fallbacks_raw="fb/fb-model",
    )
    engine.settings = new_settings  # 引擎状态维度（config_status）读新配置
    registry = load_registry(new_settings)
    fake_primary.model = "fake-model"  # pool.get_default_model() 读 default_client.model
    fake_fb = FakeLLM([LLMResponse(content="降级模型回答", tool_calls=[], provider="fake")])
    pool = ModelClientPool(  # type: ignore[arg-type] — FakeLLM duck typing
        registry=registry,
        default_client=fake_primary,
        model_fallbacks_raw=new_settings.model_fallbacks_raw,
    )
    pool._provider_cache["fb"] = fake_fb  # type: ignore[assignment]  # noqa: SLF001 — test duck client
    engine.llm_pool = pool
    return fake_fb, new_settings


def test_fallback_500_triggers_chain_success(build_test_engine, fake_settings, monkeypatch):
    """主模型 500 → 降级链成功：回答来自降级模型 + 回执/状态/配置计数三可见."""

    def raise_500(calls):  # noqa: ARG001
        raise LLMHTTPError("upstream boom", status_code=500, provider="fake")

    engine, fake = build_test_engine([raise_500])
    fake_fb, new_settings = _wire_fallback_pool(engine, fake, fake_settings, monkeypatch)

    sid = engine.session.create()
    result = engine.run(sid, "hello")

    # ① 回答来自降级模型
    assert result.final_answer == "降级模型回答"
    assert fake_fb.calls, "降级候选未被调用"
    assert result.fallback_receipt == {
        "from": "primary/fake-model",
        "to": "fb/fb-model",
        "reason": "HTTP 500 上游错误",
    }
    # ② R8.9: fallback call 已经完成后不再把 notice 写进未来 prompt history。
    sess = engine.session.load(sid)
    assert not any("[模型降级:" in (m.content or "") for m in sess.messages)
    assistant = next(m for m in reversed(sess.messages) if m.role == "assistant")
    receipt = assistant.metadata.get("runtime_receipt")
    assert isinstance(receipt, dict)
    assert receipt.get("fallback_receipt") == result.fallback_receipt
    assert not (Path(new_settings.data_dir) / "state" / "fallback_notice_stamps.json").exists()
    # ③ architecture_status 快照降级态仍可见
    snap = engine.status.snapshot(session_id=sid)
    fb_state = snap.get("model_fallback") or snap.get("fallback") or {}
    assert fb_state.get("active") is True, f"快照降级态不可见: {list(snap)[:8]}"
    assert fb_state.get("to") == "fb/fb-model"
    # ④ config_status 降级链计数可见
    cfg = new_settings.to_status_dict()
    assert cfg["model_fallbacks_count"] == 1


def test_fallback_400_not_eligible(build_test_engine, fake_settings, monkeypatch):
    """零回归：4xx（非 429）不降级——如实反馈路径，降级候选不被调用."""

    def raise_400(calls):  # noqa: ARG001
        raise LLMHTTPError("bad request", status_code=400, provider="fake")

    engine, fake = build_test_engine([raise_400])
    fake_fb, _ns = _wire_fallback_pool(engine, fake, fake_settings, monkeypatch)

    sid = engine.session.create()
    result = engine.run(sid, "hello")

    assert not fake_fb.calls, "4xx 错误不应触发降级链"
    assert "[LLM 调用异常]" in result.final_answer


def test_fallback_chain_all_failed_summary(build_test_engine, fake_settings, monkeypatch):
    """链全失败：注入汇总消息（含各候选失败原因），回答走原异常如实反馈."""

    def raise_500(calls):  # noqa: ARG001
        raise LLMHTTPError("upstream boom", status_code=500, provider="fake")

    engine, fake = build_test_engine([raise_500])
    fake_fb, _ns = _wire_fallback_pool(engine, fake, fake_settings, monkeypatch)
    # 降级候选也失败
    fake_fb._responses = [raise_500]  # noqa: SLF001

    sid = engine.session.create()
    result = engine.run(sid, "hello")

    sess = engine.session.load(sid)
    assert not any(
        m.role == "system" and "[模型降级] 事实" in (m.content or "") for m in sess.messages
    )
    assert "[LLM 调用异常]" in result.final_answer
    assert "降级链全部失败" in result.final_answer


def test_cross_provider_fallback_rebuilds_reasoning_projection(
    build_test_engine, fake_settings, monkeypatch
):
    """R8.21: GLM primary -> DeepSeek fallback must rebuild provider-specific history."""
    import dataclasses

    def raise_500(calls):  # noqa: ARG001
        raise LLMHTTPError("glm upstream boom", status_code=500, provider="fake")

    engine, primary = build_test_engine([raise_500])
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    settings = dataclasses.replace(
        fake_settings,
        model_providers_raw=json.dumps(
            {
                "glm": {
                    "api_key_env": "LLM_API_KEY",
                    "base_url": "https://open.bigmodel.cn/api/coding/paas/v4",
                    "models": {"glm-primary": {"thinking": True}},
                },
                "deepseek": {
                    "api_key_env": "LLM_API_KEY",
                    "base_url": "https://api.deepseek.com/v1",
                    "models": {"deepseek-backup": {"thinking": True}},
                },
            }
        ),
        model_fallbacks_raw="deepseek/deepseek-backup",
    )
    engine.settings = settings
    registry = load_registry(settings)
    primary.model = "glm-primary"
    backup = FakeLLM([LLMResponse(content="fallback-ok", tool_calls=[], provider="fake")])
    pool = ModelClientPool(  # type: ignore[arg-type]
        registry=registry,
        default_client=primary,
        model_fallbacks_raw=settings.model_fallbacks_raw,
    )
    pool._provider_cache["deepseek"] = backup  # type: ignore[assignment]  # noqa: SLF001 — test duck client
    engine.llm_pool = pool

    sid = engine.session.create()
    sess = engine.session.load(sid)
    sess.messages.extend(
        [
            Message(role="user", content="OLD-Q", source=MessageSource.USER),
            Message(
                role="assistant",
                content="OLD-A",
                reasoning_content="OLD-NON-TOOL-REASONING",
                source=MessageSource.USER,
                model_used="legacy/model",
            ),
        ]
    )
    engine.session.save(sess)

    result = engine.run(sid, "NEXT-Q")

    assert result.final_answer == "fallback-ok"
    assert primary.calls and backup.calls
    primary_history = primary.calls[0]["messages"]
    fallback_history = backup.calls[0]["messages"]
    primary_assistant = next(
        m for m in primary_history if m.get("role") == "assistant" and m.get("content") == "OLD-A"
    )
    fallback_assistant = next(
        m for m in fallback_history if m.get("role") == "assistant" and m.get("content") == "OLD-A"
    )
    assert primary_assistant["reasoning_content"] == "OLD-NON-TOOL-REASONING", (
        "GLM interleaved thinking keeps still-visible historical reasoning; "
        "fallback rebuild must not rely on a stale strip policy"
    )
    assert fallback_assistant["reasoning_content"] == "OLD-NON-TOOL-REASONING", (
        "DeepSeek fallback must rebuild from session truth rather than reuse GLM-projected messages"
    )


def test_fallback_availability_classifier_covers_429_timeout_and_network():
    from llm_loop.core.loop.engine_services.fallback import FallbackService
    from llm_loop.llm.errors import LLMNetworkError, LLMTimeoutError

    assert FallbackService._is_fallback_eligible_error(
        LLMHTTPError("rate limited", status_code=429, provider="primary")
    )
    assert FallbackService._is_fallback_eligible_error(LLMTimeoutError("timed out"))
    assert FallbackService._is_fallback_eligible_error(LLMNetworkError("connection reset"))
    assert not FallbackService._is_fallback_eligible_error(
        LLMHTTPError("invalid request", status_code=400, provider="primary")
    )


@pytest.mark.parametrize(
    "failure",
    [
        lambda: LLMHTTPError("rate limited", status_code=429, provider="primary"),
        lambda: LLMTimeoutError("provider timed out", provider="primary"),
        lambda: LLMNetworkError("TLS connection closed", provider="primary"),
    ],
    ids=["http-429", "timeout", "network"],
)
@pytest.mark.parametrize("policy", ["legacy", "execution_role"])
def test_default_model_availability_failover_returns_truthful_receipt(
    build_test_engine,
    fake_settings,
    monkeypatch,
    failure,
    policy,
):
    def fail_primary(_calls):
        raise failure()

    engine, primary = build_test_engine([fail_primary])
    backup, _settings = _wire_fallback_pool(engine, primary, fake_settings, monkeypatch)
    if policy == "execution_role":
        engine.llm_pool.model_fallbacks_raw = ""
        engine.llm_pool.replace_model_roles(json.dumps({
            "execution": ["primary/fake-model", "fb/fb-model"],
        }))
    result = engine.run(engine.session.create(), "hello")
    assert result.final_answer == "降级模型回答"
    assert result.model_used == "fb/fb-model"
    assert result.fallback_receipt["from"] == "primary/fake-model"
    assert result.fallback_receipt["to"] == "fb/fb-model"
    assert backup.calls


def test_parent_and_child_429_recover_without_cancelling_active_child(
    build_test_engine, fake_settings, monkeypatch,
):
    """An availability failure is not a terminal parent exit while fallback can recover."""
    import re
    import threading

    from llm_loop.core.message import ToolCall
    from llm_loop.core.run_context import current_model_fallback_allowed

    child_entered = threading.Event()
    release_child = threading.Event()

    def parent_busy(_calls):
        assert child_entered.wait(3)
        raise LLMHTTPError("parent limited", status_code=429, provider="primary")

    engine, primary = build_test_engine([
        LLMResponse(content="", tool_calls=[ToolCall(id="spawn-429", name="spawn_subagent", arguments={"task": "bounded read-only check"})], provider="fake"),
        parent_busy, parent_busy,
    ])
    backup, _ = _wire_fallback_pool(engine, primary, fake_settings, monkeypatch)
    runner = engine.registry.get("spawn_subagent")._runner

    def child_busy(_calls):
        assert current_model_fallback_allowed.get() is True
        child_entered.set()
        raise LLMHTTPError("child busy", status_code=429, provider="glm", provider_code="1305")

    def child_backup_tool(_calls):
        assert release_child.wait(3)
        return LLMResponse(content="", tool_calls=[ToolCall(id="child-read-429", name="read_file", arguments={"path": "/nonexistent-fallback-regression"})], provider="fake")

    child_primary = FakeLLM([child_busy])
    child_backup = FakeLLM([child_backup_tool, LLMResponse(content="child-429-recovered", tool_calls=[], provider="fake")])
    runner._llm_resolver = lambda _: child_primary
    runner._fallback_clients_resolver = lambda: (("fb/fb-model", child_backup),)

    def await_child(calls):
        receipt = next(m["content"] for m in calls[-1]["messages"] if m.get("role") == "tool" and "child_id=" in str(m.get("content", "")))
        match = re.search(r"child_id=(subagent_[0-9a-f]+)", receipt)
        assert match
        release_child.set()
        return LLMResponse(content="", tool_calls=[ToolCall(id="await-429", name="subagent_result", arguments={"child_id": match.group(1), "wait_seconds": 3})], provider="fake")

    def parent_final(calls):
        assert any("child-429-recovered" in str(m.get("content", "")) for m in calls[-1]["messages"] if m.get("role") == "tool")
        return LLMResponse(content="parent-and-child-recovered", tool_calls=[], provider="fake")

    backup._responses = [await_child, parent_final]
    sid = engine.session.create()
    try:
        result = engine.run(sid, "complete delegated check despite temporary rate limit")
    finally:
        release_child.set()
    assert result.final_answer == "parent-and-child-recovered"
    assert result.fallback_receipt["to"] == "fb/fb-model"
    assert len(child_primary.calls) == 1
    assert len(child_backup.calls) == 2, "successful fallback stays active for subsequent child round"
    with runner._children_guard:
        handles = [h for h in runner._handles.values() if h.parent_id == sid]
    assert len(handles) == 1 and handles[0].state == "completed"
    assert not handles[0].cancel_requested
    assert current_model_fallback_allowed.get() is False


def test_spawn_inherits_actual_route_not_stale_planned_label(
    build_test_engine, fake_settings, monkeypatch,
):
    """A hot route can differ from planning; spawn must inherit the actual canonical route."""
    import re

    from llm_loop.core.message import ToolCall
    from llm_loop.core.run_context import current_model_label

    engine, primary = build_test_engine([])
    backup, _ = _wire_fallback_pool(engine, primary, fake_settings, monkeypatch)
    engine.llm_pool.set_default_model("fb/fb-model")
    monkeypatch.setattr(engine, "_planned_model_label", lambda *args, **kwargs: "fake-model")
    runner = engine.registry.get("spawn_subagent")._runner
    child = FakeLLM([LLMResponse(content="canonical-child-ok", tool_calls=[], provider="fake")])
    resolved = []

    def resolve(ref):
        resolved.append(ref)
        if ref != "fb/fb-model":
            raise ValueError("ambiguous inherited model")
        return child

    runner._llm_resolver = resolve

    def await_child(calls):
        tool_contents = [m.get("content", "") for m in calls[-1]["messages"] if m.get("role") == "tool"]
        receipts = [content for content in tool_contents if "child_id=" in str(content)]
        assert receipts, (resolved, tool_contents)
        match = re.search(r"child_id=(subagent_[0-9a-f]+)", receipts[0])
        assert match
        return LLMResponse(content="", tool_calls=[ToolCall(id="await-canonical", name="subagent_result",
                           arguments={"child_id": match.group(1), "wait_seconds": 3})], provider="fake")

    backup._responses = [
        LLMResponse(content="", tool_calls=[ToolCall(id="spawn-canonical", name="spawn_subagent",
                    arguments={"task": "bounded read-only check"})], provider="fake"),
        await_child,
        LLMResponse(content="parent-canonical-ok", tool_calls=[], provider="fake"),
    ]
    sid = engine.session.create()
    result = engine.run(sid, "check canonical inheritance")
    assert result.final_answer == "parent-canonical-ok"
    assert resolved == ["fb/fb-model"]
    with runner._children_guard:
        handles = [h for h in runner._handles.values() if h.parent_id == sid]
    assert len(handles) == 1 and handles[0].state == "completed"
    assert current_model_label.get() == ""
