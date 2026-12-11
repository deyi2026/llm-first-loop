"""L01.1 轮次预算迁移回归（v1.2 §11.2 + V12-D6 批准口径；零真实模型、零网络）.

口径:
- 确证 historical_default（env / runtime.toml 未显式配置）→ 普通前台任务不设固定总轮次硬停
  （resolver 返回 None；不用超大整数伪装无限）；轮次仍计数/展示/审计。
- 显式值（env / runtime.toml / CLI / 程序化）原样生效；显式 >500 不再被历史 500 夹断。
- 来源不明（直构 Settings 未声明来源）与非法显式值 → 有限上限继续生效（fail-closed）。
- 角色/子代理/DAG 节点预算不变（HARD_CAP_MAX_ITERATIONS 仍是它们的默认）。
- 引擎级确定性回归：>500 轮持续真实进展既不被历史默认硬停，也不被有界保护误停。
"""

from __future__ import annotations

from llm_loop.config import (
    MAX_ITERATIONS_SOURCE_EXPLICIT_ENV,
    MAX_ITERATIONS_SOURCE_HISTORICAL_DEFAULT,
    MAX_ITERATIONS_SOURCE_INVALID_FALLBACK,
    MAX_ITERATIONS_SOURCE_UNKNOWN,
    Settings,
    load_settings,
)
from llm_loop.core.message import ToolCall, ToolResult, ToolResultStatus
from llm_loop.core.runtime_params import (
    BOUNDED_FALLBACK_MAX_ITERATIONS,
    HARD_CAP_MAX_ITERATIONS,
    SOURCE_HISTORICAL_DEFAULT,
    SOURCE_INVALID_FALLBACK,
    SOURCE_RUNTIME_OVERRIDE,
    SOURCE_UNKNOWN,
    RuntimeParams,
    resolve_settings_round_budget,
)
from llm_loop.llm.client import LLMResponse


def _load(monkeypatch, **envs):
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setenv("LLM_BASE_URL", "http://t")
    monkeypatch.setenv("LLM_MODEL", "m")
    monkeypatch.delenv("LLM_MAX_ITERATIONS", raising=False)
    for key, value in envs.items():
        monkeypatch.setenv(key, value)
    return load_settings()


def _settings(tmp_path, **overrides):
    base = {
        "llm_api_key": "k",
        "llm_base_url": "http://t",
        "llm_model": "m",
        "data_dir": str(tmp_path / "data"),
        "extract_enabled": False,
        "summary_mode": "off",
    }
    base.update(overrides)
    return Settings(**base)


class _ProgressTool:
    """每轮返回新的可核验事实（真实进展，不是重复同一失败）。"""

    name = "progress_probe"
    description = "测试用：按 step 返回新的事实"
    parameters = {
        "type": "object",
        "properties": {"step": {"type": "integer"}},
        "required": ["step"],
    }

    def execute(self, **kwargs) -> ToolResult:
        step = int(kwargs.get("step", 0) or 0)
        return ToolResult(
            status=ToolResultStatus.SUCCESS,
            content=f"fact-{step}",
            tool_call_id="",
            tool_name=self.name,
        )


class _ProgressLLM:
    """前 tool_rounds 轮发工具调用（step 递增），之后给终答。"""

    def __init__(self, tool_rounds: int) -> None:
        self.model = "fake"
        self.timeout_s = 120.0
        self.max_tokens = None
        self.wire_protocol = "openai"
        self._tool_rounds = tool_rounds
        self._n = 0

    def chat(self, messages, tools, **kwargs) -> LLMResponse:
        self._n += 1
        if self._n <= self._tool_rounds:
            return LLMResponse(
                content="",
                tool_calls=[
                    ToolCall(id=f"c{self._n}", name="progress_probe", arguments={"step": self._n})
                ],
                provider="fake",
            )
        return LLMResponse(content="完成", tool_calls=[], provider="fake")

    def chat_stream(self, messages, tools, **kwargs):
        def _gen():
            yield from ()
            return self.chat(messages, tools, **kwargs)

        return _gen()

    def close(self) -> None:
        pass


def _engine(tmp_path, *, max_iterations, source, tool_rounds):
    from llm_loop.core.loop.engine import LoopEngine
    from llm_loop.core.session import SessionStore
    from llm_loop.tools.registry import ToolRegistry

    settings = _settings(
        tmp_path, max_iterations=max_iterations, max_iterations_source=source
    )
    registry = ToolRegistry()
    registry.register(_ProgressTool())
    return LoopEngine(
        llm_client=_ProgressLLM(tool_rounds),  # type: ignore[arg-type]
        registry=registry,  # type: ignore[arg-type]
        memory=None,  # type: ignore[arg-type]
        session=SessionStore(tmp_path / "sessions"),
        settings=settings,
    )


class TestConfigBudgetSource:
    def test_unset_env_is_confirmed_historical_default(self, monkeypatch):
        settings = _load(monkeypatch)
        assert settings.max_iterations == 500  # 字段值零回归（角色/UI 读字段）
        assert settings.max_iterations_source == MAX_ITERATIONS_SOURCE_HISTORICAL_DEFAULT
        assert resolve_settings_round_budget(settings) == (None, SOURCE_HISTORICAL_DEFAULT)

    def test_explicit_env_value_and_source(self, monkeypatch):
        explicit = _load(monkeypatch, LLM_MAX_ITERATIONS="500")
        assert explicit.max_iterations == 500
        assert explicit.max_iterations_source == MAX_ITERATIONS_SOURCE_EXPLICIT_ENV
        assert resolve_settings_round_budget(explicit) == (500, "explicit_env")
        assert _load(monkeypatch, LLM_MAX_ITERATIONS="60").max_iterations == 60

    def test_explicit_above_historical_500_is_not_clamped(self, monkeypatch):
        explicit = _load(monkeypatch, LLM_MAX_ITERATIONS="800")
        assert explicit.max_iterations == 800
        assert resolve_settings_round_budget(explicit) == (800, "explicit_env")

    def test_invalid_env_stays_bounded_and_marked(self, monkeypatch):
        for raw in ("abc", "0", "-5"):
            settings = _load(monkeypatch, LLM_MAX_ITERATIONS=raw)
            assert settings.max_iterations == 500, raw
            assert settings.max_iterations_source == MAX_ITERATIONS_SOURCE_INVALID_FALLBACK
            assert any(
                note.config_name == "LLM_MAX_ITERATIONS" for note in settings.invalid_fallbacks
            )

    def test_class_field_default_unchanged_for_role_callers(self):
        assert Settings.max_iterations == 500
        # 直构未声明来源 = 不可确证（不得当作历史默认静默解除限制）。
        assert Settings.max_iterations_source == MAX_ITERATIONS_SOURCE_UNKNOWN


class TestResolver:
    def test_unknown_source_keeps_finite_limit(self, tmp_path):
        limit, source = resolve_settings_round_budget(_settings(tmp_path))
        assert limit == 500 and source == SOURCE_UNKNOWN

    def test_historical_default_is_none_not_a_huge_int(self, tmp_path):
        limit, source = resolve_settings_round_budget(
            _settings(tmp_path, max_iterations_source=MAX_ITERATIONS_SOURCE_HISTORICAL_DEFAULT)
        )
        assert limit is None and source == SOURCE_HISTORICAL_DEFAULT

    def test_invalid_values_fall_back_bounded(self, tmp_path):
        for bad in (0, -3, None, True):
            limit, source = resolve_settings_round_budget(
                _settings(tmp_path, max_iterations=bad, max_iterations_source="explicit_env")
            )
            assert limit == BOUNDED_FALLBACK_MAX_ITERATIONS, bad
            assert source == SOURCE_INVALID_FALLBACK

    def test_source_constants_match_config(self):
        assert SOURCE_HISTORICAL_DEFAULT == MAX_ITERATIONS_SOURCE_HISTORICAL_DEFAULT
        assert SOURCE_INVALID_FALLBACK == MAX_ITERATIONS_SOURCE_INVALID_FALLBACK
        assert SOURCE_UNKNOWN == MAX_ITERATIONS_SOURCE_UNKNOWN


class TestRuntimeParamsBudget:
    def test_unbounded_when_confirmed_historical_default(self, tmp_path):
        params = RuntimeParams(
            _settings(tmp_path, max_iterations_source=MAX_ITERATIONS_SOURCE_HISTORICAL_DEFAULT)
        )
        assert params.max_iterations is None
        assert params.round_budget_source == SOURCE_HISTORICAL_DEFAULT

    def test_explicit_dynamic_budget_still_applies(self, tmp_path):
        params = RuntimeParams(
            _settings(tmp_path, max_iterations_source=MAX_ITERATIONS_SOURCE_HISTORICAL_DEFAULT),
            {"max_iterations": 30},
        )
        assert params.max_iterations == 30
        assert params.round_budget_source == SOURCE_RUNTIME_OVERRIDE

    def test_dynamic_above_ai_whitelist_does_not_apply(self, tmp_path):
        # AI 动态调参白名单仍是 5..HARD_CAP；越界值不生效，且不夹断 operator 显式值。
        params = RuntimeParams(_settings(tmp_path, max_iterations=800), {"max_iterations": 99999})
        assert params.max_iterations == 800

    def test_unknown_source_keeps_limit(self, tmp_path):
        assert RuntimeParams(_settings(tmp_path)).max_iterations == 500


class TestRoleBudgetsUnchanged:
    def test_subagent_default_budget_unchanged(self):
        from llm_loop.subagent import runner

        assert HARD_CAP_MAX_ITERATIONS == 500
        assert runner.MAX_ITERATIONS == HARD_CAP_MAX_ITERATIONS


class TestEngineRoundBudget:
    def test_confirmed_historical_default_reports_none(self, tmp_path):
        engine = _engine(
            tmp_path,
            max_iterations=500,
            source=MAX_ITERATIONS_SOURCE_HISTORICAL_DEFAULT,
            tool_rounds=1,
        )
        assert engine._runtime_max_iterations() is None

    def test_unknown_source_keeps_500(self, tmp_path):
        engine = _engine(tmp_path, max_iterations=500, source=MAX_ITERATIONS_SOURCE_UNKNOWN, tool_rounds=1)
        assert engine._runtime_max_iterations() == 500

    def test_explicit_above_500_is_honored(self, tmp_path):
        engine = _engine(
            tmp_path, max_iterations=800, source=MAX_ITERATIONS_SOURCE_EXPLICIT_ENV, tool_rounds=1
        )
        assert engine._runtime_max_iterations() == 800

    def test_explicit_budget_still_hard_stops(self, tmp_path):
        engine = _engine(
            tmp_path, max_iterations=3, source=MAX_ITERATIONS_SOURCE_EXPLICIT_ENV, tool_rounds=10
        )
        sid = engine.session.create()
        result = engine.run(sid, "任务")
        assert result.rounds == 3
        assert "[已达轮数上限]" in result.final_answer
        persisted = engine.session.load(sid)
        last_assistant = [m for m in persisted.messages if m.role == "assistant"][-1]
        assert (last_assistant.metadata or {}).get("run_end_reason") == "max_iterations"

    def test_unbounded_run_exceeds_historical_500_with_real_progress(self, tmp_path):
        # 引擎级确定性回归（不是仅 guard 层）：>500 轮持续真实进展。
        engine = _engine(
            tmp_path,
            max_iterations=500,
            source=MAX_ITERATIONS_SOURCE_HISTORICAL_DEFAULT,
            tool_rounds=520,
        )
        sid = engine.session.create()
        result = engine.run(sid, "长任务")
        assert result.rounds > 500, f"rounds={result.rounds}"
        assert "[已达轮数上限]" not in result.final_answer
        persisted = engine.session.load(sid)
        last_assistant = [m for m in persisted.messages if m.role == "assistant"][-1]
        end_reason = (last_assistant.metadata or {}).get("run_end_reason")
        assert end_reason != "max_iterations"
        # 有界保护不得把持续真实进展误判为无进展。
        assert end_reason != "yield_bounded_protection", end_reason
