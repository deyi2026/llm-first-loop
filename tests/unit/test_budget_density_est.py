"""P0（Owner 2026-12-12）: 预算估算接入密度校准（_effective_chars_per_token）.

回归锚点：原会话 4d443578 2026-12-12 12:45 被 context_window_exhausted 误阻断
（1,003,129 估算 tokens / cpt=1.0 / 1M 窗口；持久化真实密度 applied≈2.68 chars/token
≈ 373K tokens，远低于窗口）。
"""
from __future__ import annotations

import json
import math
import re

import pytest

from llm_loop.core.loop.engine_services.token_budget import ProjectionDensityTracker
from llm_loop.llm.output_budget import (
    BLOCK_CONTEXT_EXHAUSTED,
    estimate_input_tokens,
    resolve_output_budget,
)

WINDOW = 1_000_000
GLM_FLASH_APPLIED = 2.680304  # projection_density.json glm/glm-5.3-flash/openai


def _messages_of_chars(chars: int) -> list[dict]:
    text = "中文字符载荷" * (chars // 6 + 1)
    return [{"role": "user", "content": text[:chars]}]


def _tracker_with_persisted_applied(tmp_path) -> ProjectionDensityTracker:
    """模拟跨会话持久化初值（EVO-20261104-305716fa E4 语义）。"""
    store = tmp_path / "projection_density.json"
    store.write_text(
        json.dumps(
            {
                "schema": 1,
                "saved_at": 1797050996.0,
                "surfaces": [
                    {
                        "key": ["glm", "glm-5.3-flash", "openai"],
                        "ratios": [GLM_FLASH_APPLIED] * 32,
                        "ewma": 2.977218,
                        "applied": GLM_FLASH_APPLIED,
                        "total_samples": 29560,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    return ProjectionDensityTracker(store_path=str(store))


def test_real_session_scenario_no_false_block():
    """原事故场景：~1.0M 字符混合载荷在真实密度下不误阻断."""
    chars = 1_000_000
    est = estimate_input_tokens(_messages_of_chars(chars), [], chars_per_token=GLM_FLASH_APPLIED)
    assert est is not None and est < WINDOW, (est,)
    budget = resolve_output_budget(
        context_window=WINDOW, input_tokens=est, field_required=False
    )
    assert budget.blocked_reason is None


def test_low_headroom_still_fail_closed():
    """低余量场景：字符数真实超过窗口时仍阻断（保守语义不回退）."""
    chars = int(WINDOW * GLM_FLASH_APPLIED) + 10
    est = estimate_input_tokens(_messages_of_chars(chars), [], chars_per_token=GLM_FLASH_APPLIED)
    assert est is not None and est > WINDOW
    budget = resolve_output_budget(
        context_window=WINDOW, input_tokens=est, field_required=False
    )
    assert budget.blocked_reason == BLOCK_CONTEXT_EXHAUSTED


def test_persisted_applied_used_and_fallback_preserved(tmp_path):
    """持久化 applied 生效（跨会话不退回 0.6）；无样本新 surface 回落 configured."""
    tracker = _tracker_with_persisted_applied(tmp_path)
    d = tracker.decision("glm", "glm-5.3-flash", "openai", fallback_chars_per_token=0.6)
    assert d.source != "configured_fallback"
    assert math.isclose(d.chars_per_token, GLM_FLASH_APPLIED, rel_tol=0.01)
    fresh = ProjectionDensityTracker(store_path=None)
    d0 = fresh.decision("newprovider", "newmodel", "openai", fallback_chars_per_token=0.6)
    assert d0.source == "configured_fallback" and d0.chars_per_token == 0.6


def test_tracker_tightens_immediately_on_lower_observation(tmp_path):
    """下收紧即时：新观测密度更低（同字符更多 token）→ applied 立即下调."""
    tracker = _tracker_with_persisted_applied(tmp_path)
    before = tracker.decision(
        "glm", "glm-5.3-flash", "openai", fallback_chars_per_token=0.6
    ).chars_per_token
    for _ in range(10):
        tracker.observe(
            "glm", "glm-5.3-flash", "openai",
            provider_visible_chars=1_000_000, prompt_tokens=1_000_000,
        )
    after = tracker.decision(
        "glm", "glm-5.3-flash", "openai", fallback_chars_per_token=0.6
    ).chars_per_token
    assert after < before


def test_upward_relaxation_is_step_bounded(tmp_path):
    """上放松延迟步进（+25%/轮）——新 surface 不会一步跳到真实密度."""
    tracker = ProjectionDensityTracker(store_path=None)
    for _ in range(10):
        tracker.observe(
            "glm", "glm-5.3-flash", "openai",
            provider_visible_chars=2_680_000, prompt_tokens=1_000_000,
        )
    d = tracker.decision("glm", "glm-5.3-flash", "openai", fallback_chars_per_token=0.6)
    assert d.chars_per_token == pytest.approx(0.75)  # 0.6 * 1.25


def test_effective_chars_per_token_wired_into_routing():
    """routing 决策的 chars_per_token 走 density 校准而非静态 0.6."""
    from llm_loop.core.loop.engine import LoopEngine
    from llm_loop.core.loop.engine_services.routing import RoutingService

    host = LoopEngine.__new__(LoopEngine)
    host.settings = type("S", (), {"data_dir": ""})()
    host.llm_pool = None
    service = RoutingService.__new__(RoutingService)
    service._host = host
    service._projection_density_tracker = ProjectionDensityTracker(store_path=None)
    for _ in range(10):
        service._projection_density_tracker.observe(
            "glm", "glm-5.3-flash", "openai",
            provider_visible_chars=2_680_000, prompt_tokens=1_000_000,
        )
    service._pool_registry_snapshot = lambda *a, **k: None  # type: ignore[assignment]
    eff = service._effective_chars_per_token("glm/glm-5.3-flash")
    static = service._provider_chars_per_token("glm/glm-5.3-flash")
    assert static == 0.6
    assert eff == pytest.approx(0.75)  # density applied（步进爬升首轮），非静态 0.6
    assert eff > static


def test_fallback_budget_request_gated_on_llmclient():
    """独审 R9 P1 回归：fallback 对非 LLMClient（duck-typed 桩）不注入 budget_request.

    注入会令 chat_stream(**kwargs) 对 budget_request 抛 TypeError，fallback 候选
    被误报为不可达（与 engine/recovery_controller 同源闸语义）。同时机器断言
    LLMClient 导入与 recovery 同源闸存在（防 patch 外符号漂移——R9 审查员在
    patch-only 视图无法核到的两个绑定事实）。
    """
    import inspect
    from pathlib import Path

    from llm_loop.core.loop.engine_services.fallback import FallbackService

    fb_src = inspect.getsource(FallbackService)
    assert "isinstance(client, LLMClient)" in fb_src, (
        "fallback budget_request 注入必须带 isinstance(LLMClient) 闸"
    )
    fb_file = Path(inspect.getsourcefile(FallbackService))
    fb_text = fb_file.read_text(encoding="utf-8")
    assert re.search(
        r"from llm_loop\.llm\.client import[^\n]*\bLLMClient\b", fb_text
    ), "fallback.py 必须导入 LLMClient（isinstance 闸的符号前提）"
    rc_file = (
        fb_file.parent / "recovery_controller.py"
    ).read_text(encoding="utf-8")
    assert "isinstance(llm_client, LLMClient)" in rc_file, (
        "recovery_controller err1210 重试预算注入必须有同源闸"
    )
