"""RoutingService——模型路由职责服务（R9-B5-W4-02b：_RoutingMixin 退役；宿主面显式经 self._host 标注，沿 runtime_params v4 惯例）.

move 自 engine.py 内联路由段与守卫段（327-368）及辅助方法（648-735）与估算常量（77-80）：
- 三级路由（per-call override > 会话 override > 默认装配），model_used 如实标注（M51）
- context/window metadata and model-aware history budget planning; actual provider overflow remains authoritative
"""

# (W4-02b) mixin 时代文件级 pyright 豁免已随宿主显式标注移除；如 pyright 报错回退并登记

from __future__ import annotations

import hashlib
import json
import logging
import os
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, Any

from llm_loop.feedback.honesty import model_unavailable_text
from llm_loop.llm.client import LLMClient

from .local_context_window import LocalContextWindowObserver
from .token_budget import ProjectionDensityTracker, reserve_history_after_tools

if TYPE_CHECKING:
    from llm_loop.core.loop.engine import LoopEngine
    from llm_loop.llm.providers import ProviderRegistry

logger = logging.getLogger(__name__)


# M53: 上下文守卫估算口径（chars/token 保守估计）
# 2026-08-24 校准（拷问产出）: 2 → 0.6 —— 实测大上下文 1.676 tok/char（见 runtime.py 同源注释）
_CHARS_PER_TOKEN_EST = 0.6
# 安全边距: 预留 10% 给响应生成
_CONTEXT_SAFETY_MARGIN = 0.9
# EVO-20260811-10dc2533 P0: 未注册模型保守默认窗口预算（字符）——本地 Ollama/llama.cpp/mlx
# 等未配置 context 的模型，用 8K 保守预算替代全局 budget，防小窗口模型超限硬拒绝。
_UNKNOWN_MODEL_BUDGET_CHARS = 8000
# Unverified loopback serving capacity must not inherit a potentially stale 256K/1M registry claim.
_LOCAL_CONTEXT_UNVERIFIED_TOKENS = 32768


@dataclass
class _RouteDecision:
    """内部路由决策容器（仅内部使用，非对外契约）.

    final_answer_override is reserved for factual routing/resolve failure, never an estimated context rejection.
    """

    llm_client: LLMClient
    model_used: str
    chat_model_arg: str | None
    final_answer_override: str | None = None
    context_limit: int | None = None
    chars_per_token: float = _CHARS_PER_TOKEN_EST
    # R8: exact immutable registry snapshot that supplied metadata for the
    # routed model.  Observational only; never consumed by prompt assembly.
    metadata_registry: ProviderRegistry | None = None


class RoutingService:
    def __init__(self, host: LoopEngine) -> None:
        self._host = host
        # EVO-20261104-305716fa E4：密度校准跨会话持久化（fail-open，无 data_dir
        # 时保持纯内存行为）。
        density_store: str | None = None
        try:
            data_dir = str(getattr(getattr(host, "settings", None), "data_dir", "") or "")
            if data_dir:
                density_store = os.path.join(data_dir, "runtime", "projection_density.json")
        except Exception:
            density_store = None
        self._projection_density_tracker = ProjectionDensityTracker(store_path=density_store)
        self._local_context_observer = LocalContextWindowObserver()

    @staticmethod
    def _registry_fingerprint(registry: Any) -> str:
        """Return a stable secret-free fingerprint for one ProviderRegistry snapshot."""
        if registry is None:
            return ""
        try:
            raw = json.dumps(
                asdict(registry),
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
                default=str,
            ).encode("utf-8")
        except (TypeError, ValueError):
            return ""
        return hashlib.sha256(raw).hexdigest()[:24]

    def _begin_run_routing_epoch(self) -> None:
        """Latch dynamic/default registry identity once for a newly admitted run."""
        # A managed local runtime may have restarted with a smaller n_ctx since
        # the previous user Run; never reuse that Run's cached slot authority.
        observer = getattr(self, "_local_context_observer", None)
        if observer is not None:
            observer.invalidate()
        bucket = self._host._run_state()
        current = self._pool_registry_snapshot()
        default = self._pool_default_registry_snapshot()
        bucket.routing_epoch_active = True
        bucket.routing_epoch = 0
        bucket.routing_registry_snapshot = current
        bucket.routing_default_registry_snapshot = default
        bucket.routing_registry_fp = self._registry_fingerprint(current)
        bucket.routing_transition = "run_start"

    def _advance_run_routing_epoch(self, registry_snapshot: Any, target_model: str) -> None:
        """Advance only for an explicit successful switch_model using its exact snapshot."""
        bucket = self._host._run_state()
        if (
            not bucket.routing_epoch_active
            or not self._host._run_state_mgr.bound_session_id()
        ):
            # Out-of-run switch commands only update durable session override; the next
            # real run will establish epoch 0 from then-current operator configuration.
            return
        bucket.routing_epoch += 1
        bucket.routing_registry_snapshot = registry_snapshot
        bucket.routing_registry_fp = self._registry_fingerprint(registry_snapshot)
        bucket.routing_transition = f"switch_model:{target_model}"

    def _routing_identity(self) -> dict[str, Any]:
        bucket = self._host._run_state()
        return {
            "epoch": int(bucket.routing_epoch),
            "registry_fp": str(bucket.routing_registry_fp or ""),
            "transition": str(bucket.routing_transition or ""),
        }

    def _pool_registry_snapshot(self) -> Any:
        """读取current registry快照；兼容仅暴露 `.registry` 的旧duck pool。"""
        pool = self._host.llm_pool
        if pool is None:
            return None
        getter = getattr(pool, "registry_snapshot", None)
        if callable(getter):
            return getter()
        return getattr(pool, "registry", None)

    def _pool_default_registry_snapshot(self) -> Any:
        """default client启动快照；旧duck pool无该API时回退其当前registry。"""
        pool = self._host.llm_pool
        if pool is None:
            return None
        getter = getattr(pool, "default_registry_snapshot", None)
        if callable(getter):
            return getter()
        return self._pool_registry_snapshot()

    def _round_registry_snapshots(
        self, model: str | None, sess
    ) -> tuple[Any, Any, Any]:
        """Return the run-latched current/default/planning snapshots.

        Outside an active run retain the historical direct-call behavior for tests/admin
        helpers. During a run, provider-admin/refresh may replace the global registry but
        cannot silently alter a later round; only switch_model advances the routing epoch.
        """
        bucket = self._host._run_state()
        if bucket.routing_epoch_active and self._host._run_state_mgr.bound_session_id():
            current = bucket.routing_registry_snapshot
            default = bucket.routing_default_registry_snapshot
        else:
            current = self._pool_registry_snapshot()
            default = self._pool_default_registry_snapshot()
        planning = current if model is not None or bool(sess.model_override) else default
        return current, default, planning

    def _route_model(
        self,
        model,
        sess,
        *,
        registry_snapshot: ProviderRegistry | None = None,
        default_registry_snapshot: ProviderRegistry | None = None,
    ) -> _RouteDecision:
        """Resolve the explicit per-call/session/default model route.

        Context metadata is returned for budgeting/telemetry. Estimated payload size is not
        a second hard authority; actual provider overflow drives deterministic recovery.
        """
        # M48（design §5.3）: 路由决策——
        # - per-call Web model（run() 参数）优先级最高：经池路由到对应 provider client
        #   （正确 base_url/key），并把发送给 LLM 的 model 归一化为裸模型名
        #   （M50 修复: 全限定 provider/model 不得直接透传 LLM API，否则 400）
        # - 否则按会话级 model_override 经 pool 路由（switch_model 设置，持久生效）
        # - pool 未装配（None）→ 用默认 client（零回归）
        current_registry = None
        default_registry = None
        if self._host.llm_pool is not None:
            current_registry = registry_snapshot or self._pool_registry_snapshot()
            default_registry = (
                default_registry_snapshot or self._pool_default_registry_snapshot()
            )
        metadata_registry = current_registry

        chat_model_arg = model  # per-call Web override（None 表示不覆盖）
        if chat_model_arg is not None and self._host.llm_pool is not None:
            # per-call 覆盖：解析 provider/model → 对应 provider client
            try:
                llm_client, pid, resolved_model_id = self._host.llm_pool.get_resolved_client(
                    chat_model_arg, registry=current_registry
                )
                metadata_registry = current_registry
                chat_model_arg = resolved_model_id
                model_used = f"{pid}/{resolved_model_id}"  # M51: 如实标注实际模型
            except ValueError as exc:
                # 模型不在注册表 / 凭据缺失：如实反馈，不静默降级（PREFERENCE_1）
                self._host._record_action("action.llm_decide", "pool_resolve_failed", str(exc)[:200])
                return _RouteDecision(
                    llm_client=self._host.llm,
                    model_used=self._default_model_label(),
                    chat_model_arg=chat_model_arg,
                    final_answer_override=model_unavailable_text(chat_model_arg, exc),
                )
        elif chat_model_arg is None and self._host.llm_pool is not None:
            # 会话级 override 路由：不仅换 client，还必须显式传裸 model id。
            # legacy provider-key FakeLLM/共享 client 以及同provider多模型都依赖该不变量。
            try:
                if sess.model_override:
                    llm_client, pid, resolved_model_id = self._host.llm_pool.get_resolved_client(
                        sess.model_override, registry=current_registry
                    )
                    metadata_registry = current_registry
                    chat_model_arg = resolved_model_id
                    model_used = f"{pid}/{resolved_model_id}"
                else:
                    # model-admin design §6.2.2: 默认路径经 pool（热切换 live 默认生效）。
                    llm_client, model_used, metadata_registry = self._pool_default_route(
                        current_registry=current_registry,
                        default_registry=default_registry,
                    )
            except ValueError as exc:
                # resolve 失败（override 在 refresh_config 后失效等）：如实反馈并回退
                # 默认路径（§6.2.2：优先 live 默认，不冻结启动 client）。
                self._host._record_action("action.llm_decide", "pool_resolve_failed", str(exc)[:200])
                llm_client, model_used, metadata_registry = self._pool_default_route_or_startup(
                    current_registry=current_registry,
                    default_registry=default_registry,
                )
        else:
            llm_client = self._host.llm
            model_used = self._default_model_label()
            metadata_registry = None
        return self._finalize_route_with_local_context(
            llm_client, model_used, chat_model_arg, metadata_registry
        )

    def _finalize_route_with_local_context(
        self,
        llm_client: LLMClient,
        model_used: str,
        chat_model_arg: str | None,
        metadata_registry: ProviderRegistry | None,
    ) -> _RouteDecision:
        """Enforce live local capacity before the provider route can be sent."""
        # A missing live local window is a routing hold, not a near-zero prompt
        # budget.  With a 32K max output, a 32K conservative fallback would
        # otherwise leave one input token and look like another context failure.
        if metadata_registry is not None and model_used.startswith("cognilocal/"):
            _mid = model_used.split("/", 1)[1]
            _provider = metadata_registry.providers.get("cognilocal")
            _observer = getattr(self, "_local_context_observer", None)
            if _provider is not None and _observer is not None:
                _observed = _observer.observe(str(getattr(_provider, "base_url", "") or ""), _mid)
                if _observed.kind == "unavailable":
                    return _RouteDecision(
                        llm_client=llm_client,
                        model_used=model_used,
                        chat_model_arg=chat_model_arg,
                        final_answer_override=(
                            f"本地模型 {model_used} 的实时上下文不可核验"
                            f"（{_observed.reason}）；本次未向 Provider 发送。"
                            "请检查受管本地模型是否已启动、模型别名是否一致，"
                            "以及 /props 和 /slots 是否可用。"
                        ),
                        metadata_registry=metadata_registry,
                    )
                if _observed.kind == "live" and _observed.limit is not None:
                    _model_spec = _provider.models.get(_mid)
                    # The registry may be *smaller* than the serving slots.
                    # Reserve output against the effective window, not just
                    # the observed slot limit, or a 32K registry + 32K output
                    # silently collapses the input budget to one token.
                    _registered_context = getattr(_model_spec, "context", None)
                    _effective_limit = (
                        min(_observed.limit, _registered_context)
                        if type(_registered_context) is int and _registered_context > 0
                        else _observed.limit
                    )
                    _max_output = int(
                        getattr(_model_spec, "max_tokens", None)
                        or getattr(_provider, "max_tokens", None)
                        or getattr(self._host.settings, "llm_max_tokens", 0)
                        or 0
                    )
                    if _max_output >= _effective_limit:
                        return _RouteDecision(
                            llm_client=llm_client,
                            model_used=model_used,
                            chat_model_arg=chat_model_arg,
                            final_answer_override=(
                                f"本地模型 {model_used} 的有效窗口 {_effective_limit} tokens"
                                f" 不大于最大输出预留 {_max_output} tokens；本次未向 Provider 发送。"
                                "请增大受管运行时 n_ctx 或降低该模型 max_tokens。"
                            ),
                            metadata_registry=metadata_registry,
                        )
        # Rule-first: model selection is explicit user/session/default state.
        # No program-side "simple task" classifier may silently substitute a faster model.
        # Physical context metadata is still needed by history budgeting, overflow
        # attribution and telemetry. Do not turn an approximate chars/token conversion
        # into a pre-provider hard rejection.
        context_limit = self._current_context_limit(
            model_used, registry_snapshot=metadata_registry
        )
        chars_per_token = self._effective_chars_per_token(
            model_used, registry_snapshot=metadata_registry
        )
        return _RouteDecision(
            llm_client=llm_client, model_used=model_used, chat_model_arg=chat_model_arg,
            context_limit=context_limit, chars_per_token=chars_per_token,
            metadata_registry=metadata_registry,
        )

    def _default_model_label(
        self, *, registry_snapshot: ProviderRegistry | None = None
    ) -> str:
        """M51: 装配默认模型的全限定标签（provider/model）.

        有 pool 时经注册表 resolve 为全限定 ref；无 pool / resolve 失败 → 裸模型名（零回归）.
        client 无 model 属性（如测试 FakeLLM）→ 返回空串（不伪造标签, 无 footer）.
        """
        model = getattr(self._host.llm, "model", "")
        if not model:
            return ""
        if self._host.llm_pool is not None:
            try:
                registry = registry_snapshot or self._pool_registry_snapshot()
                if registry is None:
                    return model
                # The startup client already carries its provider identity. Prefer it
                # over re-resolving a bare model that may exist under several providers.
                provider = str(getattr(self._host.llm, "provider", "") or "").strip()
                if provider:
                    qualified = model if model.startswith(provider + "/") else f"{provider}/{model}"
                    try:
                        pid, mid = registry.resolve(qualified)
                        return f"{pid}/{mid}"
                    except ValueError:
                        pass  # Legacy/duck clients may not expose a registry provider.
                pid, mid = registry.resolve(model)
                return f"{pid}/{mid}"
            except ValueError as exc:  # fail-open：模型标签 resolve 失败回退裸名
                logger.debug("模型标签 resolve 失败，回退裸名（fail-open）: %s", exc)
        return model

    def _pool_default_route(
        self,
        *,
        current_registry: ProviderRegistry | None,
        default_registry: ProviderRegistry | None,
    ) -> tuple[Any, str, ProviderRegistry | None]:
        """默认路径经 pool 取 client；热切换后标签与元数据指向 live 默认（§6.2.2）.

        live ref 非空 → 标签 = live ref、元数据用当前 registry；否则保持既有启动默认
        标签口径（零回归）。get_client 的 ValueError 不吞：由调用方决定回退。
        """
        pool = self._host.llm_pool
        if pool is None:  # host 未注入 pool：交调用方回退（与 get_client 失败同路径）
            raise ValueError("llm_pool 未初始化")
        client = pool.get_client(None)
        live_getter = getattr(pool, "live_default_ref", None)
        live_ref = str(live_getter() or "") if callable(live_getter) else ""
        if live_ref:
            return client, live_ref, current_registry
        return client, self._default_model_label(registry_snapshot=default_registry), default_registry

    def _current_context_limit(
        self,
        model_label: str,
        *,
        registry_snapshot: ProviderRegistry | None = None,
    ) -> int | None:
        """M53: 查询当前模型的上下文上限（注册表 ModelSpec.context 元数据）.

        model_label 为全限定 "provider/model"（M51 路由已保证）；无 pool / 裸名 / 未知 → None（守卫跳过）.
        """
        if self._host.llm_pool is None or not model_label or "/" not in model_label:
            return None
        pid, mid = model_label.split("/", 1)
        registry = registry_snapshot or self._pool_registry_snapshot()
        if registry is None:
            return None
        spec = registry.providers.get(pid)
        if spec is None or mid not in spec.models:
            return None
        context = spec.models[mid].context
        if not context or context <= 0:
            return None
        # A local registry is not proof of the *running* llama.cpp KV/slot window.
        # Never enlarge beyond the registry, even when a larger live window is seen.
        observer = getattr(self, "_local_context_observer", None)
        # Only the explicitly managed cognilocal provider has the llama.cpp
        # /props + /slots contract. Other loopback endpoints (LM Studio,
        # custom OpenAI servers) keep their existing operator budgets.
        if observer is not None and pid == "cognilocal":
            observed = observer.observe(str(getattr(spec, "base_url", "") or ""), mid)
            if observed.kind == "live" and observed.limit is not None:
                return min(context, observed.limit)
            if observed.kind == "unavailable":
                return min(context, _LOCAL_CONTEXT_UNVERIFIED_TOKENS)
        return context

    # ── 辅助 ──
    def _pool_default_route_or_startup(
        self,
        *,
        current_registry: ProviderRegistry | None,
        default_registry: ProviderRegistry | None,
    ) -> tuple[Any, str, ProviderRegistry | None]:
        """最终回退：再试 live pool，仍失败用启动 client（不伪装成功，§6.2.2）."""
        try:
            return self._pool_default_route(
                current_registry=current_registry,
                default_registry=default_registry,
            )
        except ValueError:
            return (
                self._host.llm,
                self._default_model_label(registry_snapshot=default_registry),
                default_registry,
            )

    def _planned_model_label(
        self,
        model: str | None,
        sess,
        *,
        registry_snapshot: ProviderRegistry | None = None,
    ) -> str:
        """M54: 预测本轮将使用的模型标签（仅标签解析, 不建 client）.

        与路由同序: per-call override > 会话 override > 默认装配。
        用于在构造消息前计算模型窗口感知的压缩预算。
        """
        if model is not None and self._host.llm_pool is not None:
            try:
                registry = registry_snapshot or self._pool_registry_snapshot()
                if registry is None:
                    return model
                pid, mid = registry.resolve(model)
                return f"{pid}/{mid}"
            except ValueError:
                return model
        if self._host.llm_pool is not None and sess.model_override:
            try:
                registry = registry_snapshot or self._pool_registry_snapshot()
                if registry is None:
                    return sess.model_override
                pid, mid = registry.resolve(sess.model_override)
                return f"{pid}/{mid}"
            except ValueError:
                return sess.model_override
        # Match the actual default route, including a provider-qualified hot switch.
        live_getter = getattr(self._host.llm_pool, "live_default_ref", None)
        live_ref = str(live_getter() or "") if callable(live_getter) else ""
        if live_ref:
            return live_ref
        if registry_snapshot is None:
            return self._default_model_label()
        return self._default_model_label(registry_snapshot=registry_snapshot)

    def _density_tracker(self) -> ProjectionDensityTracker:
        # A few narrow unit/duck hosts subclass RoutingService without calling super().__init__.
        # Keep the calibration path mechanically available there without widening the host API.
        tracker = getattr(self, "_projection_density_tracker", None)
        if tracker is None:
            tracker = ProjectionDensityTracker()
            self._projection_density_tracker = tracker
        return tracker

    def _projection_density_surface(
        self,
        model_label: str,
        *,
        registry_snapshot: ProviderRegistry | None = None,
    ) -> tuple[str, str, str]:
        if "/" not in model_label:
            return "", str(model_label or ""), "openai"
        provider_id, model_id = model_label.split("/", 1)
        wire_protocol = "openai"
        registry = registry_snapshot or self._pool_registry_snapshot()
        spec = registry.providers.get(provider_id) if registry is not None else None
        if spec is not None:
            model_spec = (getattr(spec, "models", None) or {}).get(model_id)
            wire_protocol = str(
                getattr(model_spec, "wire_protocol", "openai") or "openai"
            )
        return provider_id, model_id, wire_protocol

    def _projection_density_decision(
        self,
        model_label: str,
        *,
        fallback_chars_per_token: float,
        registry_snapshot: ProviderRegistry | None = None,
    ):
        provider_id, model_id, wire_protocol = self._projection_density_surface(
            model_label, registry_snapshot=registry_snapshot
        )
        return self._density_tracker().decision(
            provider_id,
            model_id,
            wire_protocol,
            fallback_chars_per_token=fallback_chars_per_token,
        )

    def _observe_projection_density(
        self,
        model_label: str,
        *,
        provider_visible_chars: int,
        prompt_tokens: int,
        registry_snapshot: ProviderRegistry | None = None,
    ) -> None:
        provider_id, model_id, wire_protocol = self._projection_density_surface(
            model_label, registry_snapshot=registry_snapshot
        )
        self._density_tracker().observe(
            provider_id,
            model_id,
            wire_protocol,
            provider_visible_chars=provider_visible_chars,
            prompt_tokens=prompt_tokens,
        )

    def _provider_chars_per_token(
        self,
        model_label: str,
        *,
        registry_snapshot: ProviderRegistry | None = None,
    ) -> float:
        """EVO-20260824: provider 级字符/token 估算.

        deepseek 0.6（中文混合实测 1.676 tok/char）/ local 0.9（qwen tokenizer 效率更高,
        统一 0.6 会让本地载荷高估 1.7-2 倍 → 守卫误拦 + 预算过紧）。
        未配置 / 无 pool / 未知 provider → 全局默认 0.6（零回归）。
        """
        if self._host.llm_pool is None or "/" not in model_label:
            return _CHARS_PER_TOKEN_EST
        pid, _mid = model_label.split("/", 1)
        registry = registry_snapshot or self._pool_registry_snapshot()
        if registry is None:
            return _CHARS_PER_TOKEN_EST
        spec = registry.providers.get(pid)
        if spec is None:
            return _CHARS_PER_TOKEN_EST
        provider_cpt = getattr(spec, "chars_per_token", None)
        if provider_cpt is not None and provider_cpt > 0:
            return provider_cpt
        return _CHARS_PER_TOKEN_EST

    def _effective_chars_per_token(
        self,
        model_label: str,
        *,
        registry_snapshot: ProviderRegistry | None = None,
    ) -> float:
        """P0（Owner 2026-12-12）: 预算估算用密度校准后的 chars/token.

        ``_provider_chars_per_token`` 只反映静态配置/全局 0.6——对实测 ~2.4-2.9
        chars/token 的混合载荷（projection_density.json 多 surface、数万样本）系统性
        高估 2.7-4.5 倍，导致真实远小于物理窗口的会话被 ``context_window_exhausted``
        误阻断（原会话 4d443578 2026-12-12 12:45 实例：1,003,129 估算 tokens vs 1M 窗口，
        真实 ~370K）。密度 tracker（EVO-20261104-305716fa E4）从真实 provider usage
        持续校准：有样本用 applied（下收紧即时、上放松步进），无样本/样本不足回落
        configured 值——对新 surface 的 fail-closed 保守语义不变。
        """
        configured = self._provider_chars_per_token(
            model_label, registry_snapshot=registry_snapshot
        )
        return self._projection_density_decision(
            model_label,
            fallback_chars_per_token=configured,
            registry_snapshot=registry_snapshot,
        ).chars_per_token

    def _resolve_history_budget(
        self,
        model_label: str,
        *,
        registry_snapshot: ProviderRegistry | None = None,
    ) -> dict:
        """T5(GPT 复审) 单源 resolver: effective history budget 全口径归因.

        原实现 detail 与 _effective_history_budget 是两份独立 min 链（漂移
        风险：显示值与执行值可能脱节），T5 收敛为本方法单源，两个公开方法
        均为薄委托。2026-09-04 再收敛：history_max_chars=None 表示没有独立
        全局 cap，不能拿默认模型的兼容/诊断预算去限制当前路由模型——
        architecture_status.context_usage.budget 直接展示，AI 与人无需自行推算。
        limited_by ∈ {runtime_override, global_budget, provider_budget,
        input_token_budget, model_window, unknown_model_default}。
        """
        configured_global = getattr(self._host.settings, "history_max_chars", None)
        runtime_override = None
        # T5 修正: 防御式访问（旧 _effective_history_budget 路径不触 self.runtime，
        # 测试桩/老调用方最小依赖面无该属性——单源化后统一 fail-open 风格）
        runtime_view = getattr(self._host, "runtime", None)
        if runtime_view is not None:
            try:
                runtime_override = runtime_view.get("history_budget", None)
            except Exception:  # noqa: BLE001 — 归因失败不阻塞预算计算
                runtime_override = None
        if runtime_override is not None:
            global_budget: int | None = int(runtime_override)
            limited_by = "runtime_override"
        elif configured_global is not None:
            global_budget = int(configured_global)
            limited_by = "global_budget"
        else:
            # None 是真实“无独立全局 cap”，后续由 provider cap / 当前模型物理
            # window / output reserve 决定；不要把 _runtime_history_budget() 的
            # 兼容诊断值重新引入执行 min 链。
            global_budget = None
            limited_by = "model_window"
        provider_budget: int | None = None
        input_token_budget: int | None = None
        configured_cpt = (
            self._provider_chars_per_token(model_label)
            if registry_snapshot is None
            else self._provider_chars_per_token(
                model_label, registry_snapshot=registry_snapshot
            )
        )
        density = self._projection_density_decision(
            model_label,
            fallback_chars_per_token=configured_cpt,
            registry_snapshot=registry_snapshot,
        )
        cpt = density.chars_per_token
        if self._host.llm_pool is not None and "/" in model_label:
            pid, _mid = model_label.split("/", 1)
            registry = registry_snapshot or self._pool_registry_snapshot()
            spec = registry.providers.get(pid) if registry is not None else None
            if spec is not None:
                provider_budget = spec.history_budget_chars
                model_spec = (getattr(spec, "models", None) or {}).get(_mid)
                if model_spec is not None and getattr(model_spec, "max_input_tokens", None):
                    input_token_budget = int(model_spec.max_input_tokens or 0)
                elif getattr(spec, "max_input_tokens", None):
                    input_token_budget = int(spec.max_input_tokens or 0)
        if provider_budget and (
            global_budget is None or provider_budget < global_budget
        ):
            global_budget = provider_budget
            limited_by = "provider_budget"
        limit = (
            self._current_context_limit(model_label)
            if registry_snapshot is None
            else self._current_context_limit(
                model_label, registry_snapshot=registry_snapshot
            )
        )
        model_budget: int | None = None
        if not limit:
            # EVO-20260811-10dc2533 P0: 未注册模型保守默认窗口预算（防本地小窗口必超限）。
            if self._host.llm_pool is not None and "/" in model_label:
                eff = (
                    min(global_budget, _UNKNOWN_MODEL_BUDGET_CHARS)
                    if global_budget is not None
                    else _UNKNOWN_MODEL_BUDGET_CHARS
                )
                if global_budget is None or global_budget > _UNKNOWN_MODEL_BUDGET_CHARS:
                    limited_by = "unknown_model_default"
                return {
                    "configured_global_budget": configured_global,
                    "runtime_override": runtime_override,
                    "provider_budget": provider_budget,
                    "input_token_budget": input_token_budget,
                    "allowed_input_tokens": input_token_budget,
                    "model_window_budget": None,
                    "model_window_budget_tokens": input_token_budget,
                    "projection_chars_per_token": cpt,
                    "projection_density_source": density.source,
                    "projection_density_samples": density.samples,
                    "effective_budget": eff,
                    "limited_by": limited_by,
                    "model": model_label,
                }
            # 无 pool/裸模型且窗口未知：保持保守 100K fallback；这不是已知大窗口
            # 模型的隐藏 cap，而是“没有任何窗口事实”时的 fail-safe。
            eff = global_budget if global_budget is not None else 100_000
            if global_budget is None:
                limited_by = "unknown_model_default"
            return {
                "configured_global_budget": configured_global,
                "runtime_override": runtime_override,
                "provider_budget": provider_budget,
                "input_token_budget": input_token_budget,
                "allowed_input_tokens": input_token_budget,
                "model_window_budget": None,
                "model_window_budget_tokens": input_token_budget,
                "projection_chars_per_token": cpt,
                "projection_density_source": density.source,
                "projection_density_samples": density.samples,
                "effective_budget": eff,
                "limited_by": limited_by,
                "model": model_label,
            }
        # Agency-first: history budget tracks the model's physical context boundary.
        # Reserve concrete output capacity here; if the provider still reports overflow,
        # that real response is the authoritative trigger for deterministic recovery.
        output_tokens = int(getattr(self._host.settings, "llm_max_tokens", 0) or 0)
        if self._host.llm_pool is not None and "/" in model_label:
            pid, mid = model_label.split("/", 1)
            registry = registry_snapshot or self._pool_registry_snapshot()
            spec = registry.providers.get(pid) if registry is not None else None
            if spec is not None:
                model_spec = (getattr(spec, "models", None) or {}).get(mid)
                if model_spec is not None and getattr(model_spec, "max_tokens", None):
                    output_tokens = int(model_spec.max_tokens or 0)
                elif getattr(spec, "max_tokens", None):
                    output_tokens = int(spec.max_tokens or 0)
        allowed_input_tokens = int(limit * _CONTEXT_SAFETY_MARGIN)
        if output_tokens > 0:
            allowed_input_tokens = min(allowed_input_tokens, max(1, limit - output_tokens))
        model_limit_reason = "model_window"
        if input_token_budget and input_token_budget < allowed_input_tokens:
            allowed_input_tokens = input_token_budget
            model_limit_reason = "input_token_budget"
        model_budget = int(allowed_input_tokens * cpt)
        if global_budget is None or model_budget < global_budget:
            eff, limited_by = model_budget, model_limit_reason
        else:
            eff = global_budget
        return {
            "configured_global_budget": configured_global,
            "runtime_override": runtime_override,
            "provider_budget": provider_budget,
            "input_token_budget": input_token_budget,
            "allowed_input_tokens": allowed_input_tokens,
            "model_window_budget": model_budget,
            "model_window_budget_tokens": allowed_input_tokens,
            "projection_chars_per_token": cpt,
            "projection_density_source": density.source,
            "projection_density_samples": density.samples,
            "effective_budget": eff,
            "limited_by": limited_by,
            "model": model_label,
        }

    @staticmethod
    def reserve_tool_schema_from_history_budget(
        history_budget: int,
        budget_info: dict,
        tool_schema_chars: int,
        *,
        tool_schema_tokens: int | None = None,
    ) -> int:
        """Reserve provider-visible tool schema inside the same total input budget.

        ``allowed_input_tokens`` is the resolved physical/provider input authority after
        context margin, output reserve and optional max_input_tokens. Tool schema chars are
        mechanically converted to a conservative token reserve first; only the remaining
        history tokens are bridged back to chars for the existing history projector. System
        prompt is already inside that projector. No semantic tool selection occurs.
        """
        allowed_input_tokens = budget_info.get("allowed_input_tokens")
        projection_cpt = budget_info.get("projection_chars_per_token")
        if (
            isinstance(allowed_input_tokens, int)
            and allowed_input_tokens > 0
            and isinstance(projection_cpt, (int, float))
            and float(projection_cpt) > 0
        ):
            reservation = reserve_history_after_tools(
                allowed_input_tokens=allowed_input_tokens,
                pre_tool_history_budget_chars=history_budget,
                tool_schema_chars=tool_schema_chars,
                tool_schema_tokens=tool_schema_tokens,
                projection_chars_per_token=float(projection_cpt),
            )
            budget_info["tool_schema_reserve_tokens"] = (
                reservation.tool_schema_reserve_tokens
            )
            budget_info["tool_schema_reserve_source"] = (
                "authoritative_tokenizer"
                if isinstance(tool_schema_tokens, int) and tool_schema_tokens >= 0
                else "projection_fallback"
            )
            budget_info["effective_history_budget_tokens"] = (
                reservation.history_token_budget
            )
            budget_info["token_projected_history_budget_chars"] = (
                reservation.projected_history_chars
            )
            return reservation.effective_history_budget_chars

        # Legacy/unknown-capacity compatibility: without token authority preserve the
        # existing char-only behavior rather than inventing a token limit.
        total_input_chars = budget_info.get("model_window_budget")
        if not isinstance(total_input_chars, int) or total_input_chars <= 0:
            return history_budget
        remaining = max(1, total_input_chars - max(0, int(tool_schema_chars or 0)))
        return min(history_budget, remaining)

    def _effective_history_budget_detail(
        self,
        model_label: str,
        *,
        registry_snapshot: ProviderRegistry | None = None,
    ) -> dict:
        """T5: 单源委托（防双实现漂移）."""
        return self._resolve_history_budget(
            model_label, registry_snapshot=registry_snapshot
        )

    def _effective_history_budget(
        self,
        model_label: str,
        *,
        registry_snapshot: ProviderRegistry | None = None,
    ) -> int:
        """M54: 模型窗口感知的历史压缩预算（T5: resolver 单源投影）.

        effective = min(全局预算, 与最终 context guard 同口径的模型输入字符预算
        （90% 物理窗口安全边距并预留 max_tokens）, provider history_budget_chars 若配置)。完整归因字段见
        _resolve_history_budget。
        """
        return self._resolve_history_budget(
            model_label, registry_snapshot=registry_snapshot
        )["effective_budget"]
