"""P0-5(2026-08-15): per-run 状态分桶 mixin（审计发现 #7 —— LoopEngine 可重入修复）.

从 engine.py 拆出（对齐 M53 职责 mixin 拆分纪律，守卫 engine.py 体量）：

- ``_RunState``: 单个会话的可变运行状态（停滞指纹/overflow 计数/预警标志/
  快照节流/breakdown/build_info），按 session_id 分桶，跨会话并发 run 不共享。
- 桶解析与一致性锁已对象化为 ``engine_services/run_state.RunStateManager``
  （B5-W4-03：_RunStateMixin 属性 shim 退役，读写触点直迁
  ``self._run_state().<field>`` 显式形态；guard 同时保护桶表与 run 绑定表）。

本模块只保留两个显式 dataclass（B5-W4-03 任务口径：runstate.py 留显式 dataclass）：
``_RunState``（per-session 桶）/ ``RunState``（单次 run 显式状态对象）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class _RunState:
    """单个会话一次/多次 run 的可变运行状态（按 session_id 分桶，跨会话不共享）.

    - stagnation_state: 历史字段名；仅保存精确工具调用/连续空结果观测，不具终止权
    - overflow_reinject_count: overflow 反馈注入次数（同一 run 最多 1 次）
    - context_warning_injected / round_warning_injected: 预警一次性标志
    - last_breakdown / last_build_info: 上下文占用分解快照（architecture_status 消费）
    """

    stagnation_state: dict = field(
        default_factory=lambda: {
            "fp": None, "count": 0, "reminded": False,
            "empty_count": 0, "empty_reminded": False,
        }
    )
    # P1-B: exact provider-callable surface is a factual per-session snapshot only.
    # It never grants permission or changes future projection; get_tool_schema may use
    # the registry/runtime-health facts directly without a promotion state machine.
    current_provider_callable_tools: set[str] = field(default_factory=set)
    # Current-run emergency fallback fact for user delivery only; never prompt authority.
    fallback_receipt: dict[str, str] | None = None
    overflow_reinject_count: int = 0
    # ChatGPT Web browser ingress soft-pressure pass.  One program-owned rebuild is
    # allowed before the physical 150k hard guard; a second soft hit is allowed to
    # proceed to the hard guard instead of looping forever.
    ingress_pressure_compact_count: int = 0
    ingress_pressure_facts: dict[str, Any] = field(default_factory=dict)
    # Browser rendered-wire fitting uses an absolute post-tool-schema history cap.
    # Unlike ``_overflow_shrink_factor`` this is not a ratio over the whole request:
    # exact preflight computes the wire deficit, then removes that many chars (plus a
    # small safety margin) from the only mechanically compressible budget.  The cap is
    # per-run and reset on every fresh human ingress.
    ingress_history_budget_cap: int | None = None
    # Exact read observations that may be reused mechanically inside a run or restored
    # from an adjacent overflow handoff.  This is execution state, never prompt authority.
    longrun_read_cache: dict[str, dict[str, Any]] = field(default_factory=dict)
    longrun_continuity_manifest: dict[str, Any] | None = None
    # EVO-20261104-305716fa E5：参数级重复探索计数（每 run 重置；键=tool|args 或
    # evidence:<ref>；值={"count": int, "hinted": bool}）。仅驱动一次性提示。
    repeat_guard: dict[str, dict[str, Any]] = field(default_factory=dict)
    context_warning_injected: bool = False
    round_warning_injected: bool = False
    # P0-B: ephemeral provider-surface boundary. Prompt-neutral and reset each run.
    convergence_boundary_pending: bool = False
    convergence_boundary_evidence: dict[str, Any] = field(default_factory=dict)
    exhaustion_decision_used: bool = False  # 轮次耗尽决策轮一次性标志（2026-08-15）
    # Phase3 M1 插话分级回执（G1）：engine 工作线程在消费点 stash 的 applied/cbf
    # 回执回调（fail-open，回执失败不阻断主链路——不变量 6）。每次消费调用
    # 重置 pending 集合；仅终答前检查（continued_before_final）消费的行会被
    # 该检查点随后触发。
    interject_applied_callbacks: list[dict[str, Any]] = field(default_factory=list)
    interject_cbf_pending: list[dict[str, Any]] = field(default_factory=list)
    # Phase4 M1 间隙收割（§4.2 CK-A 尾段）：序列间隙消费点（tool_cycle 间隙检查）
    # 收割并消费成功的插话文本。轮首消费时合并进 user_text 辅助视图后清空
    # （单读单清）；仅 engine 工作线程写入（会话单写者纪律不变）。
    interject_harvest_user_texts: list[str] = field(default_factory=list)
    # Phase4 M3 四桶机械归属（§7）：本轮回执是否含 interrupted_for_interjection
    # （tool_cycle 回执落盘时置位；轮首只读）。仅度量戳记用途，不参与决策。
    last_receipt_interrupted: bool = False
    last_breakdown: Any = None
    last_build_info: Any = None
    # 2026-09-03 cache-boundary P1: provider cache window 是跨 run、按 session 的事实。
    # 旧 engine._last_cache_window 为全局单槽，多会话并发会互相覆盖；本桶与现有
    # current_session_id authority 同源，供下一 build 保护上一轮已确认 cached prefix。
    last_cache_window: Any = None
    last_cache_window_model: str = ""
    last_cache_window_turn_ref: int | None = None
    last_cache_window_stable_fp: str = ""
    cache_gate_stable_fp: str = ""
    cache_gate_system_fp: str = ""  # system 轴分量指纹（契约 §5.2，门禁双轴后检输入）
    # Exact fingerprint of the actual projected tool schema array for the current
    # provider attempt. Tool schema bytes are part of the request structure and
    # therefore must participate in cache-prefix stability even though they are
    # not model-visible chat messages.
    cache_gate_tools_fp: str = ""
    # Monotonic provider-prefix epoch for this session. It advances only when an
    # already-observed provider prefix is structurally replaced (model/stable
    # prefix change) or compaction explicitly resets a protected cache boundary.
    cache_prefix_epoch: int = 0
    cache_gate_hint: str | None = None
    # Immediate one-shot continuity for the next genuine human ingress after an
    # interrupted/crashed provider stream.  This is transient provider-view state,
    # never a program-authored conversational message: {text_tail, reasoning_tail,
    # provider, model, source, partial_sha256}.  It is rebuilt from durable storage
    # at run ingress and reset every run.
    interruption_resume: dict[str, Any] | None = None
    # V12-C51（分批独审 batch0 P1）：截断回执未能可靠落盘的 fail-closed 标记。
    # 原为 engine 实例属性，长生命周期 engine 下会跨 run、跨会话残留（上一 run 的
    # WAL 写失败会让后续 run 与并行会话误判 fail-closed 终态）。改为 per-session 桶
    # 字段 + run 入口归零后：同一 run 内真实失败仍 fail-closed，后续/并行 run 互不
    # 污染。读写桥接见 LoopEngine._truncation_receipt_undurable。
    truncation_receipt_undurable: bool = False
    # T5(GPT 复审 P0 串台修复): turn 身份与预算归因入 per-session 桶
    # （此前是 Engine 实例全局 self._current_turn_ref/_last_budget_info——
    #   同一 Engine 服务多 session（Web/飞书/Headless）时并发 run 互相覆盖）
    current_turn_ref: int | None = None
    # Optional, per-session execution-knowledge observer. Created lazily by
    # the existing message-builder boundary only if the explicit mode is on.
    knowledge_runtime: Any = None
    knowledge_turn_identity: str = ""
    # antidrift R3: engine run 入口冻结的 ingress 消息对象（压缩豁免退化路径第二候选身份源）
    active_run_ingress_message: Any = None
    last_budget_info: Any = None
    # Last successful provider request observability. Kept per-session and exposed
    # only through architecture_status/tooling; never injected into model prompts.
    last_request_usage: dict[str, Any] | None = None
    # Prompt-neutral causal facts for the next/active provider request.
    last_request_influence: dict[str, Any] | None = None
    # Physical compaction facts remain independent from ERR1210 recovery.
    compact_event_seq: int = 0
    compact_event_was_compacted: bool = False
    # P2-B: one bounded structural ERR1210 transform opportunity per run.
    err1210_run_seq: int = 0
    # Context Integrity / Routing Epoch: operator registry reloads are allowed globally,
    # but a live run keeps one exact dynamic-routing snapshot until an explicit successful
    # switch_model advances the epoch. These facts are prompt-neutral mechanical state.
    routing_epoch_active: bool = False
    routing_epoch: int = 0
    routing_registry_snapshot: Any = None
    routing_default_registry_snapshot: Any = None
    routing_registry_fp: str = ""
    routing_transition: str = ""
    # R2（antidrift_impl 批1，执行期修正 EX-1）: 收敛回执三件套的桶侧事实面。
    # 真相源=engine 主循环局部计数（rounds/tokens_in/tokens_out/_run_started_at），
    # 本组字段为其机械镜像（每轮 resp 消费点同步；run 入口重置——OQ3 复活即重置，
    # 与 stagnation_state「run 开始重置」同款纪律）。设计原案写在未实例化的
    # RunState(:104) 上，因该对象 B5-W1 冻结未接管，真相容器改落本桶并在此登记。
    convergence_history: list[str] = field(default_factory=list)
    vitals_rounds: int = 0
    vitals_tokens_in: int = 0
    vitals_tokens_out: int = 0
    vitals_started_monotonic: float = 0.0
    # ── V12-D（L01/L02/L03/D9）：D 批实际落在**本桶**的 run 级事实 ──
    # 真相容器是 per-session 桶（``engine._run_state()`` 返回本类）：engine 的
    # ``_reset_run_buckets`` 与各 engine_services 直接读写下列字段。下方 ``RunState``
    # 的同名字段是 B5-W1 冻结字段面的镜像声明（该对象当前未实例化），**不得**据此
    # 推断本桶没有这些字段——类型面必须与真实写入容器一致（V12-D10 Pyright 事实修正）。
    # V12-529-D4：权威过载耗尽事实幂等标记 + 原请求（durable human ingress）事件序号。
    overload_exhausted_fact_recorded: bool = False
    active_run_ingress_event_seq: int | None = None
    # L01.2/L01.3：轮级机械进展账本、让出幂等标记、接续事实、人类输入通道凭据事实。
    round_progress_ledger: dict | None = None
    round_progress_receipts: int = 0
    yield_handoff_recorded: bool = False
    yield_continuation: dict | None = None
    run_ingress_facts: dict | None = None
    # L01.3 接续轮次预算：set=True 表示本 run 是接续 run，预算为**原预算扣除已用轮次**后的
    # 剩余量（不可被 adjust_strategy 刷新）；set=True 且值为 None 表示原预算不设固定硬停。
    continuation_round_budget_set: bool = False
    continuation_round_budget: int | None = None
    # V12-D-03：接续 run 承接"已结算输出预算耗尽"交接时的有界请求变化事实（每 run 归零）。
    # pending=True 表示本 run 必须在首个请求前给出可证明的 wire 变化（否则退避）；
    # recovery_effort 为已应用的降档目标（只作用于本 run，不跨 run 泄漏、不改模型/预算/权限）。
    output_budget_recovery_pending: bool = False
    output_budget_recovery_effort: str | None = None
    nonconvergence_recovery_used: bool = False
    # V12-D9：最终答案截断的权威事实采集回执（run_finalizer 写入；每 run 归零）。
    final_answer_truncation_capture: dict | None = None


@dataclass
class RunState:
    """单次 run 的显式状态对象（R9-P5-03 显式状态流；B5-W1-01 冻结字段面）.

    与 per-session 桶 ``_RunState`` 的生命周期区分：桶字段跨 run 保留
    （快照节流/恢复序号/turn 身份——P0-5/T5 串台修复语义），本对象随单次
    run 创建销毁（design §T6-A/创建销毁策略）。七 service（RunCoordinator/
    TerminationController/ToolCycle/RunFinalizer…）组件间通信一律经此对象，
    禁止直接读写 engine 实例属性（design §469 拦截判据）。

    字段面 = ``_run_stream_inner`` 前段 :310-:497 局部态收编（B5-W1-01 冻结；
    切换渐进：tool_trace 可变对象先行真绑定，其余字段随波次 W1-02+ 逐项接管，
    接管前函数内裸局部仍是真相源——本对象持同值初值镜像）。
    """

    # ── 轮次与终止（TerminationController authority 面，W1-02 接管）──
    rounds: int = 0
    run_end_reason: str = "completed"  # 各结束分支标记；统一出口 run.end 事件用
    cancel_reason: str = ""  # ""=未取消；user_stop/runner_stop（结构化可审计）
    # ── 停滞与预警（:328-:338 run 开始重置语义；W1-02 经 TerminationController 消费；
    #    接管前桶（shim）为真相源，本字段仅持同值初值）──
    stagnation_state: dict = field(
        default_factory=lambda: {
            "fp": None,
            "count": 0,
            "reminded": False,
            "empty_count": 0,
            "empty_reminded": False,
        }
    )
    context_warning_injected: bool = False
    # ── L01.2/L01.3（v1.2 §11.2）: 轮级机械进展账本与让出/接续事实 ──
    # 账本每 run 独立（run 入口重置）；只承载机械计数，不具语义解释权。
    round_progress_ledger: dict | None = None
    # 本 run 已产出的工具回执"新证据"单调计数（events.py 回执提交漏斗维护；每 run 归零）。
    round_progress_receipts: int = 0
    # 本 run 是否已写让出交接事实（幂等标记；每 run 归零）。
    yield_handoff_recorded: bool = False
    # 新 generation 接续事实（attach_pending_yield 成功后写入；供 UI/审计只读消费）。
    yield_continuation: dict | None = None
    # 本 run 的人类输入通道凭据事实（channel/entry/delegated；无凭据为 None）。
    run_ingress_facts: dict | None = None
    # L01.3 接续轮次预算：set=True 表示本 run 是接续 run，预算为**原预算扣除已用轮次**后的
    # 剩余量（不可被 adjust_strategy 刷新）；set=True 且值为 None 表示原预算不设固定硬停。
    continuation_round_budget_set: bool = False
    continuation_round_budget: int | None = None
    # ── 工具循环（ToolCycle authority 面；W1-01 即真绑定——list 可变对象同源）──
    tool_trace: list[dict] = field(default_factory=list)
    # ── 收尾产出（RunFinalizer authority 面，W4-01 接管）──
    final_answer: str = ""
    verification_note: str | None = None
    truncation_noted: bool = False
    # V12-D9：最终答案截断的权威事实采集回执（run 末、写 durable ``llm.truncation_partial``
    # 之前由 RunFinalizer 采集；``_persist_turn`` 复用同一 artifact，不重复写完整源/事实）。
    # 每 run 归零（见 engine._reset_run_buckets）。
    final_answer_truncation_capture: dict | None = None
    resp: Any = None  # M20 THK-04: 最终回答轮思考链来源（异常/停滞路径 None）
    # ── KPI 观测（_KpiMixin 消费面，W5-02 评估裁决时接管）──
    run_started_at: float = 0.0
    model_used: str = ""  # M51: 本轮实际使用的模型标签（每轮 LLM 调用时刷新）
    tokens_in: int = 0  # M52
    tokens_out: int = 0
    tokens_cache_hit: int = 0  # M58: 前缀缓存命中 token（省钱可观测）
    llm_ms_total: float = 0.0  # M59: LLM 调用总耗时（首 token 埋点聚合）
    ttft_first_ms: float | None = None  # M59: 首个 token 延迟
