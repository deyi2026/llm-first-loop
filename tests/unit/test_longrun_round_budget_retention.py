"""L01.1 轮次预算**保留面**回归（v1.2 §11.2 + V12-D6 批准口径；零真实模型、零网络）.

本文件只钉「继续有界」的一半（迁移/解除面见 test_longrun_round_budget_migration.py）:
- 来源不明（直构 Settings 未声明来源）→ 有限上限继续生效，不静默解除限制。
- 显式用户设置（env / runtime.toml / CLI / adjust_strategy / 程序化赋值）原样生效。
- 非法显式值保持有界回退并如实标注（不静默解除限制）。
- 来源必须可区分：显式配置 / 历史默认 / 非法回退 / unknown（迁移裁决与 UI、审计的事实源）。
"""

from __future__ import annotations

from llm_loop.config import Settings, load_settings
from llm_loop.core.message import ToolCall, ToolResult, ToolResultStatus
from llm_loop.core.runtime_params import HARD_CAP_MAX_ITERATIONS, RuntimeParams
from llm_loop.llm.client import LLMResponse

SOURCE_EXPLICIT_ENV = "explicit_env"
SOURCE_HISTORICAL_DEFAULT = "historical_default"
SOURCE_INVALID_FALLBACK = "invalid_fallback"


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


def _engine(tmp_path, *, max_iterations, tool_rounds):
    from llm_loop.core.loop.engine import LoopEngine
    from llm_loop.core.session import SessionStore
    from llm_loop.tools.registry import ToolRegistry

    settings = _settings(tmp_path, max_iterations=max_iterations)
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
    def test_unset_env_keeps_historical_default_500(self, monkeypatch):
        settings = _load(monkeypatch)
        assert settings.max_iterations == 500
        assert settings.max_iterations_source == SOURCE_HISTORICAL_DEFAULT

    def test_explicit_env_value_and_source(self, monkeypatch):
        explicit = _load(monkeypatch, LLM_MAX_ITERATIONS="500")
        assert explicit.max_iterations == 500
        assert explicit.max_iterations_source == SOURCE_EXPLICIT_ENV
        assert _load(monkeypatch, LLM_MAX_ITERATIONS="60").max_iterations == 60

    def test_invalid_env_stays_bounded_and_marked(self, monkeypatch):
        settings = _load(monkeypatch, LLM_MAX_ITERATIONS="abc")
        assert settings.max_iterations == 500  # 不静默解除限制
        assert settings.max_iterations_source == SOURCE_INVALID_FALLBACK
        assert any(
            note.config_name == "LLM_MAX_ITERATIONS" for note in settings.invalid_fallbacks
        )

    def test_class_field_default_unchanged_for_role_callers(self):
        assert Settings.max_iterations == 500


class TestRuntimeParamsBudget:
    def test_default_budget_is_historical_500(self, tmp_path):
        params = RuntimeParams(_settings(tmp_path))
        assert params.max_iterations == 500

    def test_dynamic_budget_still_applies_and_stays_capped(self, tmp_path):
        assert RuntimeParams(_settings(tmp_path), {"max_iterations": 30}).max_iterations == 30
        capped = RuntimeParams(_settings(tmp_path), {"max_iterations": 99999})
        assert capped.max_iterations == HARD_CAP_MAX_ITERATIONS == 500


class TestEngineRoundBudget:
    def test_default_budget_reports_500_not_none(self, tmp_path):
        engine = _engine(tmp_path, max_iterations=500, tool_rounds=1)
        assert engine._runtime_max_iterations() == 500

    def test_explicit_budget_still_hard_stops(self, tmp_path):
        engine = _engine(tmp_path, max_iterations=3, tool_rounds=10)
        sid = engine.session.create()
        result = engine.run(sid, "任务")
        assert result.rounds == 3
        assert "[已达轮数上限]" in result.final_answer
        persisted = engine.session.load(sid)
        last_assistant = [m for m in persisted.messages if m.role == "assistant"][-1]
        assert (last_assistant.metadata or {}).get("run_end_reason") == "max_iterations"
