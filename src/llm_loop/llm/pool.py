"""LLM 客户端路由池（M48 / design §5.3 + M49 / design §5.4）.

- 持有 ProviderRegistry（M47）+ 装配默认 LLMClient + provider/model 级客户端缓存
- get_client(model_override) 按会话级 override 路由：None → 默认；非空 → resolve → 缓存/新建
- fallback_candidates() 解析 MODEL_FALLBACKS env 为合法 provider/model 列表（M49）；
  非法条目跳过并 logging.warning（如实标注），空 = 不启用降级（零回归）
- 零回归: 装配默认 client 始终可路由（未配置注册表时, 仅默认 client 命中）
- 思考参数: 按 registry.supports_thinking 显式传入（M47 §5.5 衔接, 消除硬编码 deepseek.com）

不修改任何环境变量 / 配置文件 / 跨会话状态 (design §七 安全边界).
"""

from __future__ import annotations

import logging
import threading
import weakref
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from llm_loop.llm.client import LLMClient
from llm_loop.llm.providers import ProviderRegistry

logger = logging.getLogger(__name__)


@dataclass
class ModelClientPool:
    """Provider/model 级 LLMClient 缓存 + 路由 (M48 / design §5.3).

    工作流程:
    - get_client(None)            → 直接返回装配默认 client (零回归快路径)
    - get_client(model_ref)       → registry.resolve → client_params → 缓存/构造 client
    - get_thinking(model_ref)     → registry.supports_thinking 显式判定 (衔接 M47)
    - get_default_model()         → 默认 client 的模型名（model_catalog 工具复用）
    - fallback_candidates()       → 解析 MODEL_FALLBACKS env 为合法 (provider, model) 列表 (design §5.4)

    线程安全: registry/cache 读写由内部 RLock 保护；热重载通过 replace_registry 原子切表。
    """

    registry: ProviderRegistry
    default_client: LLMClient
    _provider_cache: dict[str, LLMClient] = field(default_factory=dict)
    _guard: Any = field(default_factory=threading.RLock, init=False, repr=False)
    _default_registry: ProviderRegistry = field(init=False, repr=False)
    _retired_refs: list[tuple[weakref.ReferenceType[LLMClient], Any]] = field(
        default_factory=list, init=False, repr=False
    )
    _retired_ducks: list[Any] = field(default_factory=list, init=False, repr=False)
    # model-admin design §6.2.2: 运行态默认模型（Web 热切换）。
    # None = 未热切换（保持启动装配默认 client 的零回归快路径）；
    # 非 None = canonical "provider/model"，get_client(None) 按其路由。
    # 仅本进程路由事实，不写 env、不改 default_client（启动快照不可变契约保留）。
    _live_default_ref: str | None = field(default=None, init=False, repr=False)
    # 每次 replace_registry +1；供 SSE providers 指纹观测"代数变化"（design §5.6/§6.2.5）。
    _registry_generation: int = field(default=0, init=False, repr=False)
    # Startup-global client defaults are distinct from the resolved default model
    # contract. A fully-qualified default model may override timeout/max_tokens;
    # other routed models must not inherit those model-specific values.
    base_timeout_s: float | None = None
    base_max_tokens: int | None = None
    # M49（design §5.4）: MODEL_FALLBACKS env 原始字符串（构造时由 builder 注入）
    # 解析在 fallback_candidates() 中按调用执行（每次取最新值，避免启动时缓存过期）
    model_fallbacks_raw: str = ""
    model_roles_raw: str = ""
    _roles_generation: int = field(default=0, init=False, repr=False)
    transport_observer: Any | None = None
    guard_audit_file: str | Path | None = None
    # Non-HTTP built-in model transports are injected as exact provider/model
    # factories. They stay lazy and share the ordinary per-model cache.
    external_client_factories: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        # default_client 不参与 provider 热重载；其能力/窗口元数据也必须绑定启动快照。
        self._default_registry = self.registry
        # Direct/test constructors historically supplied only default_client. Keep
        # that contract; factory passes the authoritative Settings baselines.
        if self.base_timeout_s is None:
            self.base_timeout_s = float(getattr(self.default_client, "timeout_s", 120.0))
        if self.base_max_tokens is None:
            self.base_max_tokens = getattr(self.default_client, "max_tokens", None)

    def registry_snapshot(self) -> ProviderRegistry:
        """返回当前不可变 ProviderRegistry 快照（与replace_registry互斥读取）."""
        with self._guard:
            return self.registry

    def roles_generation(self) -> int:
        """Model-role configuration generation (observability only)."""
        with self._guard:
            return self._roles_generation

    def replace_model_roles(self, raw: str) -> None:
        """Atomically replace role candidate mappings without restarting clients."""
        from llm_loop.llm.model_roles import parse_model_roles

        roles, error = parse_model_roles(raw)
        if error:
            raise ValueError(error)
        registry = self.registry_snapshot()
        for role, refs in roles.items():
            available = False
            for ref in refs:
                try:
                    provider_id, model_id = registry.resolve(ref)
                    registry.client_params(provider_id, model_id)
                    available = True
                    break
                except ValueError:
                    continue
            if not available:
                raise ValueError(f"model_roles_role_unavailable:{role}")
        with self._guard:
            self.model_roles_raw = str(raw or "").strip()
            self._roles_generation += 1

    def role_candidates(
        self, role: str, *, registry: ProviderRegistry | None = None
    ) -> list[str]:
        """Resolve one operator-defined role against the current ProviderRegistry."""
        from llm_loop.llm.model_roles import parse_model_roles

        with self._guard:
            raw = self.model_roles_raw
            selected_registry = registry if registry is not None else self.registry
        roles, error = parse_model_roles(raw)
        if error or not role or role not in roles:
            if error:
                logger.warning("LFL_MODEL_ROLES invalid; role routing disabled: %s", error)
            return []
        out: list[str] = []
        for ref in roles[role]:
            try:
                provider_id, model_id = selected_registry.resolve(ref)
                selected_registry.client_params(provider_id, model_id)
            except ValueError as exc:
                logger.warning("LFL_MODEL_ROLES role=%s skips unavailable candidate=%s: %s", role, ref, exc)
                continue
            canonical = f"{provider_id}/{model_id}"
            if canonical not in out:
                out.append(canonical)
        return out

    def role_client_snapshot(self, role: str) -> tuple[tuple[str, LLMClient], ...]:
        """Freeze ordered clients for one role decision under the existing pool lock."""
        with self._guard:
            registry = self.registry
            return tuple(
                (ref, self.get_resolved_client(ref, registry=registry)[0])
                for ref in self.role_candidates(role, registry=registry)
            )

    def fallback_client_snapshot(self) -> tuple[tuple[str, LLMClient], ...]:
        """Resolve the existing operator fallback policy against one live registry."""
        with self._guard:
            registry = self.registry
            clients: list[tuple[str, LLMClient]] = []
            for ref in self.fallback_candidates(registry=registry):
                try:
                    clients.append((ref, self.get_resolved_client(ref, registry=registry)[0]))
                except ValueError:
                    logger.warning("fallback client unavailable ref=%s", ref)
            return tuple(clients)

    def registry_generation(self) -> int:
        """Registry 热重载代数（每次 replace_registry +1；观测用，不参与路由）."""
        with self._guard:
            return self._registry_generation

    def _startup_default_ref(self) -> str:
        """启动装配默认模型的 canonical 引用（无 provider 模型名时回退裸名，fail-open）."""
        provider = str(getattr(self.default_client, "provider", "") or "").strip()
        model = str(getattr(self.default_client, "model", "") or "").strip()
        if provider and model:
            return model if model.startswith(provider + "/") else f"{provider}/{model}"
        if not model:
            return ""
        try:
            pid, mid = self._default_registry.resolve(model)
            return f"{pid}/{mid}"
        except ValueError:
            return model

    def get_default_ref(self) -> str:
        """当前生效默认模型的 canonical 引用（热切换优先，否则启动装配默认）.

        model-admin design §7.5: 读 RLock 下先查热切换引用；未热切换时回退启动
        装配默认的 canonical 化（与旧行为一致，零回归）。
        """
        with self._guard:
            if self._live_default_ref:
                return self._live_default_ref
        return self._startup_default_ref()

    def live_default_ref(self) -> str | None:
        """未回退的热切换默认引用（None = 未热切换，路由保持启动装配快路径）.

        与 get_default_ref()（展示口径，含启动默认回退）区分：routing 只在
        非 None 时改 model_used 标签，未热切换保持既有标签逻辑（零回归）。
        """
        with self._guard:
            return self._live_default_ref

    def set_default_model(self, model_ref: str) -> str:
        """热切换运行态默认模型（design §6.2.2: 先 resolve+构造成功，再提交）.

        只改本进程路由事实（get_client(None)/get_default_ref）；不写 env、
        不改 default_client。构造失败在提交前抛出，运行态零变化（原子性）。
        返回提交后的 canonical "provider/model"。
        """
        ref = str(model_ref or "").strip()
        if not ref:
            raise ValueError("empty model ref")
        client, pid, mid = self.get_resolved_client(ref)
        del client  # 构造即校验；client 已进 per-model 缓存，这里不需要引用
        canonical = f"{pid}/{mid}"
        with self._guard:
            self._live_default_ref = canonical
        return canonical

    def default_registry_snapshot(self) -> ProviderRegistry:
        """返回 default_client 对应的启动 registry 快照。"""
        return self._default_registry

    def _get_client_locked(
        self,
        registry: ProviderRegistry,
        provider_id: str,
        model_id: str,
        *,
        use_cache: bool = True,
    ) -> LLMClient:
        """_guard 已持有时按已解析 provider/model 取或构造 client。"""
        cache_key = f"{provider_id}/{model_id}"
        if use_cache:
            cached = self._provider_cache.get(cache_key)
            if cached is not None:
                return cached
            # 兼容测试/外部旧注入：历史上 provider-only key 用于预置 FakeLLM 避免触网。
            legacy_cached = self._provider_cache.get(provider_id)
            if legacy_cached is not None:
                return legacy_cached
        external_factory = self.external_client_factories.get(cache_key)
        if external_factory is not None:
            client = external_factory()
            if use_cache:
                self._provider_cache[cache_key] = client
            return client
        params = registry.client_params(provider_id, model_id)
        thinking_supported = registry.supports_thinking(provider_id, model_id)
        reasoning_contract_fn = getattr(registry, "reasoning_contract", None)
        if callable(reasoning_contract_fn):
            contract_state = reasoning_contract_fn(provider_id, model_id)
            if isinstance(contract_state, tuple) and len(contract_state) == 2:
                reasoning_capable = bool(contract_state[0])
                reasoning_control = str(contract_state[1])
            else:
                reasoning_capable = bool(thinking_supported)
                reasoning_control = "legacy"
        else:
            # Backward-compatible duck-typed registries used by hot-reload callers
            # before ReasoningContract existed: the only proven fact available is
            # the legacy thinking capability/control bit.
            reasoning_capable = bool(thinking_supported)
            reasoning_control = "legacy"
        provider_timeout = params.get("timeout_s")
        provider_max_tokens = params.get("max_tokens")
        provider_wire_protocol = params.get("wire_protocol")
        send_tool_choice = params.get("send_tool_choice", True)
        reasoning_split = params.get("reasoning_split", False)
        reasoning_effort_map = params.get("reasoning_effort_map")
        reasoning_efforts = params.get("reasoning_efforts")
        reasoning_default_effort = params.get("reasoning_default_effort")
        temperature = params.get("temperature")
        top_p = params.get("top_p")
        top_k = params.get("top_k")
        min_p = params.get("min_p")
        client = LLMClient(
            api_key=params["api_key"],
            base_url=params["base_url"],
            model=params["model"],
            timeout_s=(
                provider_timeout
                if provider_timeout is not None
                else float(self.base_timeout_s or 120.0)
            ),
            max_tokens=(
                provider_max_tokens
                if provider_max_tokens is not None
                else self.base_max_tokens
            ),
            # L02.1: 来源标签与预算值同源——registry 显式值用 registry 标签；
            # 回退全局值时继承默认 client 的 global_explicit/global_default 标注。
            max_tokens_source=(
                params.get("max_tokens_source")
                if provider_max_tokens is not None
                else getattr(self.default_client, "max_tokens_source", None)
            ),
            # Registry omits the default "openai" value from client_params for
            # compatibility. Absence therefore means openai, never "inherit the
            # assembled default model's protocol" (which may be anthropic/google).
            wire_protocol=provider_wire_protocol or "openai",
            trust_env=getattr(self.default_client, "trust_env", None),
            retry_disconnect=int(getattr(self.default_client, "retry_disconnect", 1)),
            anthropic_cache_control=getattr(
                self.default_client, "anthropic_cache_control", None
            ),
            guard_hit_telemetry=getattr(self.default_client, "guard_hit_telemetry", None),
            # model-admin design §6.2.1: duck-typed default client（测试 FakeLLM 等）
            # 没有 thinking 属性时按关闭处理，与 trust_env 等既有防御口径一致。
            thinking_mode=getattr(self.default_client, "thinking_mode", False),
            reasoning_effort=str(getattr(self.default_client, "reasoning_effort", "") or ""),
            reasoning_effort_map=reasoning_effort_map,
            reasoning_efforts=reasoning_efforts,
            reasoning_default_effort=reasoning_default_effort,
            thinking_supported=thinking_supported,
            reasoning_capable=reasoning_capable,
            reasoning_control=reasoning_control,
            provider=provider_id,
            send_tool_choice=bool(send_tool_choice),
            reasoning_split=bool(reasoning_split),
            temperature=temperature,
            top_p=top_p,
            top_k=top_k,
            min_p=min_p,
            guard_audit_file=self.guard_audit_file,
            # 2026-09-18（会话挂载实测自愈）: 连接级失败 → 退休本 provider/model 缓存实例。
            # 本实例的代理/连接配置在构造时固定（trust_env 经 urllib 读系统代理），代理拓扑
            # 变化后旧实例会持续打旧端点；退休后下次调用按当前配置重建，无需外部 refresh/重启。
            on_transport_failure=(
                lambda _error_type, _p=provider_id, _m=model_id: self.retire_client_for(_p, _m)
            ),
            **(
                {"transport_observer": self.transport_observer}
                if self.transport_observer is not None
                else {}
            ),
        )
        if use_cache:
            self._provider_cache[cache_key] = client
        return client

    def get_resolved_client(
        self, model_ref: str, *, registry: ProviderRegistry | None = None
    ) -> tuple[LLMClient, str, str]:
        """在指定不可变registry快照内解析并取client；stale快照不污染current cache。"""
        retire_after = False
        with self._guard:
            selected = registry if registry is not None else self.registry
            provider_id, model_id = selected.resolve(model_ref)
            use_cache = selected is self.registry
            client = self._get_client_locked(
                selected, provider_id, model_id, use_cache=use_cache
            )
            retire_after = not use_cache
        if retire_after:
            # round已捕获旧快照而refresh已切表：本轮仍按旧快照完成；一次性client最后引用释放后关闭。
            self._retire_client(client)
        return client, provider_id, model_id

    def get_client(self, model_override: str | None) -> LLMClient:
        """按会话级 model_override 路由到对应 LLMClient。

        None → 运行态默认（热切换优先；design §6.2.2），未热切换时零回归返回装配默认 client。
        """
        if model_override is None:
            with self._guard:
                live = self._live_default_ref
            if live:
                client, _provider_id, _model_id = self.get_resolved_client(live)
                return client
            with self._guard:
                return self.default_client
        client, _provider_id, _model_id = self.get_resolved_client(model_override)
        return client

    def get_thinking(self, model_override: str | None) -> bool:
        """查询指定 override 是否支持思考参数（与热重载 registry 取同一快照）."""
        with self._guard:
            if model_override is None:
                return self.default_client.thinking_supported is True
            registry = self.registry
            try:
                provider_id, model_id = registry.resolve(model_override)
            except ValueError:
                return False
            return registry.supports_thinking(provider_id, model_id)

    def get_default_model(self) -> str:
        """装配默认 client 的模型名（默认 client 热重载不原地改写）."""
        with self._guard:
            return self.default_client.model

    def cached_provider_ids(self) -> list[str]:
        """已缓存的 provider id 列表（隐藏 per-model cache key 细节）."""
        with self._guard:
            return sorted({key.split("/", 1)[0] for key in self._provider_cache})

    @staticmethod
    def _close_transport(transport: Any) -> None:
        """退休 finalizer 使用：只持底层 transport，不反向持有 LLMClient。"""
        closer = getattr(transport, "close", None)
        if not callable(closer):
            return
        try:
            closer()
        except Exception:  # noqa: BLE001 — GC/退休清理绝不能抛穿
            logger.warning("退休 LLM transport 关闭失败（fail-open）", exc_info=True)

    def _retire_client(self, client: Any) -> None:
        """热重载退休旧 client；真实 LLMClient 最后引用释放后再关闭 transport。"""
        if isinstance(client, LLMClient):
            transport = getattr(client, "_client", None)
            if transport is not None:
                finalizer = weakref.finalize(
                    client, ModelClientPool._close_transport, transport
                )
                with self._guard:
                    self._retired_refs = [
                        pair for pair in self._retired_refs if pair[0]() is not None
                    ]
                    self._retired_refs.append((weakref.ref(client), finalizer))
            return
        # duck/injected client 无法安全拆出 transport；保守持有到 pool.close。
        with self._guard:
            if all(existing is not client for existing in self._retired_ducks):
                self._retired_ducks.append(client)

    def retire_client_for(self, provider_id: str, model_id: str) -> bool:
        """退休单个 provider/model 的缓存 client（2026-09-18 自愈：连接级失败后重建）。

        与 replace_registry 同一退休语义：只在最后引用释放后关闭 transport，在途请求
        持有的旧实例不受影响、不会被强杀。返回是否确有缓存实例被退休。
        """
        key = f"{provider_id}/{model_id}"
        legacy_key = str(provider_id)
        with self._guard:
            client = self._provider_cache.pop(key, None)
            if client is None and legacy_key != key:
                client = self._provider_cache.pop(legacy_key, None)
        if client is None:
            return False
        try:
            self._retire_client(client)
        except Exception:  # noqa: BLE001 — 自愈退休失败绝不能影响本次调用结果
            logger.warning(
                "LLM client 自愈退休登记失败（缓存已移除，下次调用重建）", exc_info=True
            )
        logger.info(
            "LLM client 自愈退休: provider=%s model=%s（连接级失败，下次调用按当前配置重建）",
            provider_id,
            model_id,
        )
        return True

    def replace_registry(self, new_registry: ProviderRegistry) -> None:
        """原子替换 registry 并退休旧 cache（refresh_config 并发安全入口）."""
        with self._guard:
            old_clients = list({id(c): c for c in self._provider_cache.values()}.values())
            self.registry = new_registry
            self._provider_cache.clear()
            self._registry_generation += 1
            # 热切换的默认引用若在新表已不可解析（模型被删/禁用），如实回退启动
            # 默认并告警——绝不静默指向不存在的模型，也不让 chat 因默认路由而崩。
            stale_live = self._live_default_ref
            if stale_live:
                try:
                    new_registry.resolve(stale_live)
                except ValueError:
                    self._live_default_ref = None
                    logger.warning(
                        "运行态默认模型 %s 在新 registry 中已不可解析，回退启动默认（非静默降级）",
                        stale_live,
                    )
        for client in old_clients:
            try:
                self._retire_client(client)
            except Exception:  # noqa: BLE001 — registry commit must not be undone by cleanup
                logger.warning(
                    "旧 LLM client 退休登记失败（registry 已切换，fail-open 保持新表）",
                    exc_info=True,
                )

    def close(self) -> None:
        """关闭 default/current/退休 clients；单对象或 finalizer 只执行一次。"""
        with self._guard:
            clients = [self.default_client, *self._provider_cache.values(), *self._retired_ducks]
            retired_finalizers = [finalizer for _ref, finalizer in self._retired_refs]
            self._provider_cache.clear()
            self._retired_refs.clear()
            self._retired_ducks.clear()
        seen: set[int] = set()
        for client in clients:
            ident = id(client)
            if ident in seen:
                continue
            seen.add(ident)
            self._close_client(client)
        for finalizer in retired_finalizers:
            if getattr(finalizer, "alive", False):
                finalizer()

    def clear_cache(self) -> None:
        """显式清缓存：立即关闭当前缓存 client（保留既有管理/测试契约）."""
        with self._guard:
            clients = list({id(c): c for c in self._provider_cache.values()}.values())
            self._provider_cache.clear()
        for client in clients:
            self._close_client(client)

    def _close_client(self, client: LLMClient) -> None:
        """P2-4(2026-08-15): 单个 client 关闭（duck-typing getattr 防御 + fail-open）.

        无 close 方法的可注入实现（如测试 FakeLLM）跳过；关闭异常记 warning 继续。
        """
        closer = getattr(client, "close", None)
        if closer is None:
            return
        try:
            closer()
        except Exception as exc:  # noqa: BLE001 — 单个关闭失败 fail-open
            logger.warning("LLM 客户端关闭失败（fail-open）: %s", exc)

    def fallback_candidates(
        self, *, registry: ProviderRegistry | None = None
    ) -> list[str]:
        """解析 MODEL_FALLBACKS env 为合法 provider/model 引用列表 (M49 / design §5.4).

        返回:
            list[str]: 全限定 `provider/model` 形式的合法降级候选（如 ["deepseek/deepseek-v4-flash", "local/qwen3.6-27b"]）.
            空 list = 未配置/配置全部非法 = 不启用降级（调用方应保持现状行为，零回归）.

        非法条目处理（fail-soft + 如实标注，不静默吞）:
        - 空条目（连续逗号/首尾逗号）→ 跳过
        - resolve 失败（未知 provider/model/裸名歧义）→ 跳过 + logging.warning 含原因
        - client_params 失败（api_key 缺失）→ 跳过 + logging.warning 含 env var 名字

        设计原则（design §三 原则 2 如实反馈 + 原则 4 密钥不出域）:
        - 仅返回 model 引用（不含 key/base_url），降级链明细不外泄
        - 解析结果不缓存（每次调用重读 model_fallbacks_raw, 便于运行时调整 env；零回归下开销可忽略）

        注意事项:
        - 返回的列表是"当前合法候选"，实际降级触发在 loop.py（M49 降级逻辑）
        - 本方法仅做"候选筛选"，不构造 LLMClient；构造在降级触发时按需走 get_client
        """
        with self._guard:
            raw = (self.model_fallbacks_raw or "").strip()
            selected_registry = registry if registry is not None else self.registry
        if not raw:
            # A configured execution role supplies the ordinary availability chain
            # only when the legacy explicit fallback policy is absent. The default
            # client and user-selected model semantics remain unchanged.
            raw = ",".join(self.role_candidates("execution", registry=selected_registry))
        if not raw:
            return []

        # Operator config is the fallback policy. Runtime only canonicalizes it:
        # resolve refs, validate credentials, drop duplicates and never "fallback"
        # to the already-active default model under a second spelling. Model quality
        # metadata (capability_tier) has zero routing authority.
        default_ref = self.get_default_ref()

        out: list[str] = []
        seen: set[str] = set()
        for raw_item in raw.split(","):
            ref = raw_item.strip()
            if not ref:
                continue
            try:
                provider_id, model_id = selected_registry.resolve(ref)
            except ValueError as exc:
                logger.warning("MODEL_FALLBACKS 跳过非法条目 '%s': %s", ref, exc)
                continue
            canonical = f"{provider_id}/{model_id}"
            try:
                selected_registry.client_params(provider_id, model_id)
            except ValueError as exc:
                logger.warning(
                    "MODEL_FALLBACKS 跳过候选 '%s'（api_key 不可用）: %s",
                    canonical,
                    exc,
                )
                continue
            if canonical == default_ref:
                logger.info("event=fallback.default_candidate_skipped ref=%s", canonical)
                continue
            if canonical in seen:
                logger.info("event=fallback.duplicate_candidate_skipped ref=%s", canonical)
                continue
            seen.add(canonical)
            out.append(canonical)
        return out
