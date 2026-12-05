"""LLM-First Core Loop 配置（环境变量集中读取与校验）.

设计: design.md §2.4.1 — 密钥仅从环境变量读取（DFX-SEC-02），
不写入任何 JSON/日志；`.env.example` 提供模板。
"""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TypedDict

from llm_loop.codearts.config import CodeArtsSettings

# EVO-20260830（split-brain 修复）: data_dir 默认值从相对 "./data" 改为基于包位置的绝对路径。
# 根因: 相对路径随进程 cwd 漂移——旧主区服务进程 cwd=镜像目录时，EvolutionStore/会话/审计
# 落盘镜像区（实例: EVO-20260829-6a78d4bb/06c96021 落镜像 data/audit/，旧主区 web 审阅页看不到）。
# 绝对化后: 代码所在区=数据所在区，两区天然隔离，不随 cwd 漂移。显式 DATA_DIR env/传参不受影响。
_CODE_ROOT = Path(__file__).resolve().parents[2]
_DEFAULT_DATA_DIR = str(_CODE_ROOT / "data")

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ConfigFallbackNote:
    """配置项非法值回退标注（不含 raw 原文，防密钥经日志扩散）."""

    config_name: str
    fallback_value: Any
    invalid_value_type: str


@dataclass(frozen=True)
class ToolRuntimeSettings:
    """Resolved non-secret tool/runtime mechanics for one process."""

    breaker_pressure_narrow: bool = True
    e18_hard_stop: bool = True
    tool_octet: bool = False
    dsh_home: str = ""
    job_max_concurrent: int = 5
    evidence_capsule: str = "off"
    tool_guidance: str = "off"
    # Independent reference-only Method/Experience/Lesson execution discovery.
    # Canary requires an exact, explicitly approved Web session allowlist.
    knowledge_advisor_mode: str = "off"
    knowledge_advisor_sessions: str = ""
    # P2-1/S2-6（2026-10-25）：默认 auto——首次执行时按 bwrap→docker→sandbox-exec→none
    # 解析（实现见 tools/sandbox.py；解析到 none 必写 warning；EXEC_SANDBOX_STRICT=1
    # 时解析到 none 改为 fail-closed 拒绝执行）。
    exec_sandbox: str = "auto"
    exec_sandbox_image: str = "python:3.13-slim"
    nonconvergence_fuse_windows: int = 3
    nonconvergence_fuse_jaccard: float = 0.6
    nonconvergence_fuse_min_delta: int = 16
    # PR-1（DESIGN-20261103 §6.5）：task claim 层与 fanout 闸的运行参数。
    # 有效值来自环境变量（task_claim.policy_from_env 读同一批变量，
    # tests/test_task_claim.py::test_policy_matches_config_defaults 保证两处不漂移）。
    claim_enforcement: str = "warn"
    claim_ttl_s: int = 1800
    claim_max_ttl_s: int = 28800
    claim_allow_unbounded: bool = False
    max_claims_per_holder: int = 8
    max_running_children: int = 16

    def claim_fields(self, env_int, env_bool, mode) -> dict[str, Any]:
        """claim/fanout 六个字段的环境解析（从 load_settings 抽出以守住函数行数棘轮）.

        抽出来不是为了复用，是因为 load_settings 已经贴着 370 行基线；再往里塞
        6 行会让整个仓库的门禁变红。默认值与 task_claim.policy_from_env 由
        tests/test_task_claim.py::test_policy_matches_config_defaults 锁定一致。
        """
        return {
            "claim_enforcement": mode("LFL_CLAIM_ENFORCEMENT", "warn", {"off", "warn", "enforce"}),
            "claim_ttl_s": max(60, env_int("LFL_CLAIM_TTL_S", 1800)),
            "claim_max_ttl_s": max(60, env_int("LFL_CLAIM_MAX_TTL_S", 28800)),
            "claim_allow_unbounded": env_bool("LFL_CLAIM_ALLOW_UNBOUNDED", False),
            "max_claims_per_holder": max(1, env_int("LFL_CLAIM_MAX_PER_HOLDER", 8)),
            "max_running_children": max(1, min(32, env_int("LFL_MAX_RUNNING_CHILDREN", 16))),
        }

    # Phase5 M2（设计 §2.3）：LLM 流内插话检查点开关——False 时回退保守
    # final_gate 路径（流内不检查插话，等流自然结束），配置级回滚。
    llm_stream_interject_checkpoint: bool = True

    # Phase6：同步 chat 通道（无 chat_stream 的 client：FakeLLM 同步形态 /
    # deepseek-web / chatgpt-web）窗口内打断检查点。开：provider 调用移入
    # worker 线程 + run 线程轮询（消费即时 + INTERRUPTED 结算 + Stop 即时终态）；
    # 关：回退内联阻塞（窗口形态，final_gate 保守收割），配置级回滚。
    sync_chat_interject_checkpoint: bool = True


@dataclass(frozen=True)
class HistoryPolicySettings:
    """Resolved non-secret history/working-set policy for one runtime."""

    working_set_receipts: bool = False
    working_set_batch_chars: int = 32768
    working_set_grace_groups: int = 0
    working_set_soft_result_cap: int = 12
    working_set_hard_result_cap: int = 32
    working_set_min_net_gain_chars: int = 16384
    # Recoverable large tool results keep the exact assistant/tool protocol pair but
    # expose only a bounded byte-exact first window plus evidence handle on first view.
    # 0 disables the projection; 8192 is the conservative production default.
    working_set_first_view_chars: int = 8192
    compress_target_ratio: float = 0.6
    compact_ratio: float = 1.0
    nudge_growth_chars: int = 20000
    head_keep_ratio: float | None = None
    head_keep_force_ratio: float | None = None
    head_keep_target_ratio: float | None = None


_fallback_notes: list[ConfigFallbackNote] = []


def _note_invalid_fallback(name: str, fallback_value: Any, invalid_value_type: str) -> None:
    """记录配置项非法值回退（仅配置项名 + 回退结果 + 类型描述，不回显原始非法值）."""
    _fallback_notes.append(ConfigFallbackNote(name, fallback_value, invalid_value_type))
    logger.warning(
        "配置项 %s 值非法（%s），已回退默认值 %r", name, invalid_value_type, fallback_value
    )


def _strip_inline_comment(val: str) -> str:
    """剥离行内注释: 值与 # 之间的空白分隔处截断（EVO-20260813-ba4a107c）.

    ASSESS-20261008 BUG-13c: 引号内的 ' #' 是值的一部分，不是注释——
    原实现无脑 split(" #") 把 X="abc #def" 截成 "abc 且保留引号。
    无空格的普通 #（如 1#tag）保持不截断（原契约）。
    """
    quote = ""
    for i, ch in enumerate(val):
        if quote:
            if ch == quote:
                quote = ""
        elif ch in ("'", '"'):
            quote = ch
        elif ch == "#" and i > 0 and val[i - 1] in (" ", "\t"):
            return val[:i].rstrip()
    return val


def _strip_quotes(val: str) -> str:
    if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
        return val[1:-1]
    return val


def _raw_env(
    name: str, env: Mapping[str, str] | None = None, *, preserve_raw: bool = False
) -> str:
    """读取环境变量并剥离行内注释（与 load_env_file EVO-ba4a107c 对齐）.

    防外层 shell 残留脏值（如 RETRIEVE_TIMEOUT_S="1  # 注释"）导致解析失败回退默认：
    环境变量优先原则下 .env 无法覆盖已存在的脏值，解析函数自身剥离注释兜底。
    ASSESS-20261008 BUG-13c: 注释剥离改为引号感知，随后剥离包裹引号。
    """
    values = os.environ if env is None else env
    if name in values:
        if preserve_raw:
            return values[name]
        return _strip_quotes(_strip_inline_comment(values[name]))
    return ""


def _env_int(name: str, default: int, env: Mapping[str, str] | None = None) -> int:
    raw = _raw_env(name, env)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        _note_invalid_fallback(name, default, "非整数字符串")
        return default


def _env_int_or_none(name: str, env: Mapping[str, str] | None = None) -> int | None:
    """EVO-20260816-3af5dee3: env 未配置返回 None（history_max_chars 用，None=窗口自适应）.

    独立于 _env_int（其签名保持 int 返回，避免 46 处调用点类型连锁）。
    """
    raw = _raw_env(name, env)
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        _note_invalid_fallback(name, None, "非整数字符串")
        return None


def _env_float(name: str, default: float, env: Mapping[str, str] | None = None) -> float:
    raw = _raw_env(name, env)
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        _note_invalid_fallback(name, default, "非浮点数字符串")
        return default


def _env_float_or_none(name: str, env: Mapping[str, str] | None = None) -> float | None:
    raw = _raw_env(name, env)
    if not raw:
        return None
    try:
        return float(raw)
    except ValueError:
        _note_invalid_fallback(name, None, "非浮点数字符串")
        return None


def load_env_file(path: str | Path | None = None) -> None:
    """从 .env 加载配置到环境变量（M63 配置加载统一，环境变量优先）.

    供 CLI 等非 restart_system.sh 管理的入口在 load_settings 前调用，保证与
    web/feishu 进程（restart_system.sh 已注入 .env）配置一致。

    - 已设置的环境变量不被覆盖（环境优先）
    - 忽略 # 注释与空行；值首尾单/双引号剥离
    - 文件不存在 / 读取失败 fail-open（不阻断启动）
    """
    if path is None:
        path = Path(__file__).resolve().parent.parent.parent / ".env"
    p = Path(path)
    if not p.exists():
        return
    try:
        for key, val in read_env_file_values(p).items():
            if key not in os.environ:
                os.environ[key] = val  # 保留既有写入形式，进程环境始终优先
    except OSError:
        pass  # 读取失败 fail-open


def read_env_file_values(path: str | Path) -> dict[str, str]:
    """Use the CLI's exact dotenv syntax without changing ``os.environ``.

    Repeated keys keep the first value, like ``load_env_file`` before extraction.
    Unlike the RuntimeConfig parser, quoted inline ``#`` is preserved here.
    """
    out: dict[str, str] = {}
    for raw in Path(path).read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        key = key.strip()
        if not key or not key.isidentifier():
            continue
        val = _strip_quotes(_strip_inline_comment(val.strip())).strip()
        out.setdefault(key, val)
    return out


def _env_bool(name: str, default: bool, env: Mapping[str, str] | None = None) -> bool:
    raw = _raw_env(name, env).strip().lower()
    if not raw:
        return default
    if raw in {"1", "true", "yes", "on"}:
        return True
    if raw in {"0", "false", "no", "off"}:
        return False
    # ASSESS-20261008 BUG-13a: 非法值回退传入 default（原硬编码 False——
    # default=True 的开关在 typo 时被静默关掉），告警不泄露原值。
    _note_invalid_fallback(name, default, "非布尔字符串")
    return default


def _env_thinking_mode(name: str, env: Mapping[str, str] | None = None) -> bool:
    """LLM_THINKING_MODE 解析: enabled/1/true/on → True；disabled/0/false/off → False；非法回退 True."""
    raw = _raw_env(name, env).strip().lower()
    if not raw:
        return True  # 未设置默认 enabled
    if raw in {"enabled", "1", "true", "on", "yes"}:
        return True
    if raw in {"disabled", "0", "false", "off", "no"}:
        return False
    _note_invalid_fallback(name, True, "非布尔字符串")
    return True


def _env_effort(name: str, env: Mapping[str, str] | None = None) -> str:
    """LLM_REASONING_EFFORT 解析: low/high/max；非法回退 high."""
    raw = _raw_env(name, env).strip().lower()
    if raw in {"low", "high", "max"}:
        return raw
    if raw:
        _note_invalid_fallback(name, "high", "非 low/high/max 字符串")
    return "high"


# web-carveout M3：_env_{chatgpt,deepseek}_web_{reasoning_effort,context_tokens,
# max_request_chars} 六个校验函数随通道配置迁出删除（2026-10-14）。


def _env_evolve_level(name: str, env: Mapping[str, str] | None = None) -> int:
    """EVOLVE_LOCAL_EXEC 三级解析（0/1/2；旧布尔 true/false 映射 1/0；非法回退 0）."""
    raw = _raw_env(name, env).strip().lower()
    if raw in {"0", "1", "2"}:
        return int(raw)
    if raw in {"true", "yes", "on", "1"}:
        return 1
    if raw in {"false", "no", "off", "0"}:
        return 0
    if raw:
        _note_invalid_fallback(name, 0, "非 0/1/2 或布尔字符串")
    return 0


def _env_exec_mode(name: str, env: Mapping[str, str] | None = None) -> str:
    """EXEC_MODE 解析: readonly/allowlist/blocked；未设置返回空（不启用分级）；非法回退 blocked（安全优先）."""
    raw = _raw_env(name, env).strip().lower()
    if not raw:
        return ""  # 未设置 = 不启用分级（AI 可执行 shell，仅灾难性硬阻断）
    if raw in {"readonly", "allowlist", "blocked"}:
        return raw
    _note_invalid_fallback(name, "blocked", "非 readonly/allowlist/blocked 字符串")
    return "blocked"


def _env_evidence_mode(name: str, env: Mapping[str, str] | None = None) -> str:
    """ERC rollout mode: off/shadow/enforce; invalid values fail safe to off.

    ``enforce`` is an explicit experimental mode. Production enablement remains gated by
    the deterministic ERC rollout phases and compatibility checks in factory/registry.
    """
    raw = _raw_env(name, env).strip().lower()
    if not raw:
        return "off"
    if raw in {"off", "shadow", "enforce"}:
        return raw
    _note_invalid_fallback(name, "off", "非 off/shadow/enforce 字符串")
    return "off"


def _env_multiquery_mode(name: str, env: Mapping[str, str] | None = None) -> str:
    """Retrieval multiquery fusion rollout: off/shadow; invalid fail safe to off.

    ``shadow`` 旁路测量（改写延迟/融合排序差异，返回值与 off 一致）；
    ``enforce``（融合结果生效）须待影子数据 + 接入评审后另行开放。
    """
    raw = _raw_env(name, env).strip().lower()
    if not raw:
        return "off"
    if raw in {"off", "shadow"}:
        return raw
    _note_invalid_fallback(name, "off", "非 off/shadow 字符串")
    return "off"


def _env_method_reflection_mode(name: str, env: Mapping[str, str] | None = None) -> str:
    """Method post-run reflection: off/auto. Unset -> default auto; invalid fail safe to off."""
    raw = _raw_env(name, env).strip().lower()
    if not raw:
        return "auto"
    if raw in {"off", "auto"}:
        return raw
    _note_invalid_fallback(name, "off", "非 off/auto 字符串")
    return "off"


def _env_run_mode(name: str, env: Mapping[str, str] | None = None) -> str:
    """RUN_MODE 运行模式解析（EVO-20260814 P1-A，对齐 Harness 四种运行模式）.

    standard: 全工具集（默认，零回归）
    ptc:      程序化工具调用强化（对齐 Harness PTC 模式）——全工具集但命令执行为
              主路径（web 类工具默认降级禁用，减少 LLM 在低效 web 检索上的往返）
    minimal:  精简工具集——只读 + 必要执行（web/飞书/playwright 等外围工具禁用）
    creative: 宽松默认参数——更大超时/输出阈值/检索上限（对齐 Harness creative 模式）
    非法回退 standard（不阻断启动，安全性不受影响）。
    """
    raw = _raw_env(name, env).strip().lower()
    if not raw:
        return "standard"
    if raw in {"standard", "ptc", "minimal", "creative"}:
        return raw
    _note_invalid_fallback(name, "standard", "非 standard/ptc/minimal/creative 字符串")
    return "standard"


def _count_fallbacks(raw: str) -> int:
    """MODEL_FALLBACKS 计数（仅统计非空逗号分隔项，非法判定由 pool.fallback_candidates 完成）.

    to_status_dict 暴露此计数的目的: AI 可经 architecture_status 自查"是否配置了降级链"，
    但**不暴露降级链明细**（provider/model 引用集合不外泄，密钥安全 DFX-SEC-02 + 设计原则 4）。
    """
    if not raw:
        return 0
    return sum(1 for item in raw.split(",") if item.strip())


MAX_ITERATIONS_SOURCE_EXPLICIT_ENV = "explicit_env"
MAX_ITERATIONS_SOURCE_HISTORICAL_DEFAULT = "historical_default"
MAX_ITERATIONS_SOURCE_INVALID_FALLBACK = "invalid_fallback"
# 直构 Settings 未声明来源 = 不可确证：不得当作历史默认静默解除限制（fail-closed）。
MAX_ITERATIONS_SOURCE_UNKNOWN = "unknown"


def _env_max_iterations(
    name: str, invalid_fallback: int, env: Mapping[str, str] | None = None
) -> tuple[int, str]:
    """L01.1（v1.2 §11.2 + V12-D6 批准）：轮次预算值与来源事实.

    本函数只产出**来源事实**；"确证历史默认 → 不设固定总轮次硬停" 的判定只在
    ``core.runtime_params.resolve_settings_round_budget``（单一判定点，不散落）。
    - 未显式配置 → 值保持历史默认 invalid_fallback，来源 historical_default（确证）。
    - 显式有效正整数 → 原样生效（runtime.toml / .env / CLI / 环境变量），来源 explicit_env；
      不再被历史 500 夹断（显式 >500 的校验见 resolver：按真实安全预算，不按历史默认）。
    - 显式非法值（非整数 / <1）→ 有界回退 invalid_fallback + 如实标注，来源 invalid_fallback。
    """
    raw = _raw_env(name, env)
    if not raw:
        return invalid_fallback, MAX_ITERATIONS_SOURCE_HISTORICAL_DEFAULT
    try:
        value = int(raw)
    except ValueError:
        _note_invalid_fallback(name, invalid_fallback, "非整数字符串")
        return invalid_fallback, MAX_ITERATIONS_SOURCE_INVALID_FALLBACK
    if value < 1:
        _note_invalid_fallback(name, invalid_fallback, "小于 1 的轮次预算")
        return invalid_fallback, MAX_ITERATIONS_SOURCE_INVALID_FALLBACK
    return value, MAX_ITERATIONS_SOURCE_EXPLICIT_ENV


@dataclass(frozen=True)
class Settings:
    """集中配置面：全部运行参数从环境变量装配（design.md §2.4.1）."""

    # ── LLM API（必填）──
    llm_api_key: str
    llm_base_url: str
    llm_model: str

    # ── 循环控制 ──
    # R10(2026-08-14): 默认 20→40——多步任务（读→改→验证→再改）实测常超 20 轮触顶；
    # 主 run 默认直接使用既有资源硬上限 500；不再用 40 轮语义预算提前终止复杂任务。
    # 500 仍是显式防无限循环/副作用资源边界，可由 operator 向下配置。
    # L01.1（v1.2 §11.2 + V12-D6 批准）: 字段值保留历史默认 500（角色/评测/UI 读字段零回归）；
    # 是否设固定总轮次硬停由**来源事实**决定（core.runtime_params resolver 单点判定）：
    #   historical_default（确证）→ 普通前台任务不设固定总轮次硬停（轮次仍计数/展示/审计）；
    #   explicit_env / invalid_fallback / unknown（来源不明）→ 有限上限继续生效，不静默解除。
    # 显式值不再被历史 500 夹断；角色/子代理/DAG 节点预算另有独立契约（不受本字段影响）。
    max_iterations: int = 500
    # 轮次预算来源事实：explicit_env / historical_default / invalid_fallback / unknown。
    # 默认 unknown：直构 Settings 未声明来源即不可确证 → resolver 保留有限上限（fail-closed）。
    max_iterations_source: str = MAX_ITERATIONS_SOURCE_UNKNOWN
    llm_timeout_s: float = 120.0
    llm_max_tokens: int = 16000
    llm_wire_protocol: str = "openai"  # P3-5: 默认 client 协议（openai/anthropic/google）  # 2026-08-15: 显式输出预算（默认 16000，防 thinking/reasoning 占满生成预算后截断最终回答/工具调用）
    # P1-C1: call-time LLM business policy is frozen at startup. ``None`` keeps
    # the existing provider-aware automatic behavior for optional booleans.
    llm_trust_env: bool | None = None
    llm_retry_disconnect: int = 1
    anthropic_cache_control: bool | None = None
    cache_guard_hit_telemetry: bool | None = None

    # ── 数据目录 ──（EVO-20260830: 默认绝对路径 _DEFAULT_DATA_DIR，防 cwd 漂移 split-brain）
    data_dir: str = _DEFAULT_DATA_DIR
    history_policy: HistoryPolicySettings = field(default_factory=HistoryPolicySettings)
    tool_runtime: ToolRuntimeSettings = field(default_factory=ToolRuntimeSettings)
    # ERC v1.1 rollout: off=legacy only; shadow=dual-write no prompt change; enforce=Phase3 capture-before-projection (experimental/offline until R0 completes).
    evidence_mode: str = "off"
    evidence_manifest_limit: int = 8  # Phase5 bounded Recovery Manifest; build clamps 1..20
    # ── D1 事件日志（单一真相源，design.md §2.2.1）──
    # 关闭时事件写入零行为零回归（读路径/既有写路径不受影响）
    event_log_enabled: bool = True
    # EVENT_LOGS_DIR 覆盖（空 = 从 data_dir 派生 event_logs_dir）
    event_logs_dir_override: str = ""
    # ── D1 后续批次 2：读路径切换（退役阶段，design.md §2.4.1）──
    # session_json（默认）= 既有 load 读 session JSON（零回归）
    # event_log = 从事件日志 replay 重建（退役后切换）
    read_path_source: str = "session_json"
    # ── D1 后续批次 3：事件日志滚动策略（design.md §2.4.1）──
    event_log_rotate_bytes: int = 10 * 1024 * 1024  # 0=禁用大小触发
    event_log_rotate_days: int = 30  # 0=禁用天数触发
    event_log_rotate_on_session_end: bool = True
    # ── D1 后续批次 4：pre-step 过滤钩子（design.md §2.4.1）──
    event_hooks_config: str = ""  # 钩子规则配置文件路径（空=钩子链默认空零行为）

    # ── 工具 ──
    tool_timeout_s: float = 60.0
    tool_max_output_chars: int = 100000

    # Context-pressure only: 超物理 history budget 后，允许优先归档/摘要旧长 tool；
    # 未超预算时即使 True 也保持 tool result 原字节。
    # 压力路径候选年龄（0=按占用率调候选年龄；不再触发 under-budget 改写）
    # 默认 8000：常规工具输出（grep/读文件片段/短日志）不触发折叠，大输出（长日志/抓取全文）才降级；
    # 折叠时提取关键事实摘要优先、首尾截断兜底；越小越省 token，越大越少折叠触发）
    mcp_servers_raw: str = ""  # P3-1/P1-B: MCP_SERVERS JSON（stdio 与 http(Streamable HTTP) 服务器列表）
    # P0-1 文件配置开关：空/auto=读 ~/.lfl/mcp.json + 项目根 .mcp.json 两层；
    # user=仅用户级；off=均不读（clone 不可信仓库时防其 .mcp.json 拉起任意进程）
    mcp_file_config: str = ""
    # EVO-20260912-10818cb5: smx 感知层 opt-in（LFL_SMX_PERCEIVE=smx.py 路径；空=默认不注册该工具）
    smx_perceive_path: str = ""
    # SMC Browser Phase 1 live perception: 显式 loopback CDP endpoint 才注册；
    # target_id 为空仅允许 endpoint 恰好一个 page，防程序替操作者猜 tab。
    browser_perception_cdp_url: str = ""
    browser_perception_target_id: str = ""
    # ── profile class 三级授权键（DESIGN-20261005 v4 §4.2，S2）──
    # class: ""≡dedicated（默认档，行为与 S2 之前完全一致）| dedicated | real。
    # real 档须 LFL_BROWSER_REAL_PROFILE_ACK=<subject>|<scope>|<expires YYYY-MM-DD>，
    # 缺/格式坏/过期 ⇒ factory 拒绝注册全部 browser 工具（fail-closed）。
    # REAL_PROFILE_PATHS: real 档用户目录白名单（"," 分隔绝对路径；空=非白名单内指回
    # 即拒绝；"none"=禁用白名单；S3b 判定消费）。
    # ATTESTATION_MODE: shadow|enforce（默认 enforce；S3b 消费，S2 只做合法性门）。
    browser_profile_class: str = ""
    browser_real_profile_ack: str = ""
    browser_real_profile_paths: str = ""
    browser_attestation_mode: str = "enforce"
    # EVO-20260918-753b4a91: CDP websocket 单帧上限（websockets max_size）。库默认 1MiB 会让
    # DOM+AX 大页的 CDP 响应帧 1009 断连并困死会话；默认提升到 128MiB，env 可覆盖。
    browser_cdp_max_frame_bytes: int = 134_217_728
    # Mutation is a separate capability grant: perception opt-in never implies write access.
    browser_action_enabled: bool = False
    # FR-1 local semantic guard (DESIGN-20261007-browser-semantic-guard):
    # additive pre-dispatch gate; default off = exact pre-FR-1 behavior.
    browser_semantic_guard_enabled: bool = False
    # FR-2 post-dispatch settle wait (same design doc): single-round-trip
    # rAF/option-predicate settle between dispatch and post-capture;
    # default off = exact pre-FR-2 behavior (no settle, no "wait" receipt).
    browser_dispatch_settle_enabled: bool = False
    # FR-5b (DESIGN-20261007 M7): inline diff summary on terminal action
    # receipts. Default off = persisted receipts stay byte-identical to the
    # pre-FR-5b shape (no "diff_summary" key inside observed_effects).
    browser_receipt_diff_summary_enabled: bool = False
    # Q5 calibration surface: cap entries per diff class; mechanism is frozen.
    browser_receipt_diff_summary_cap: int = 32
    # ── M3 desktop_perceive（DESIGN-20261027 §5.3/D8/U14；只读感知，macOS）──
    # 隐私追加名单（逗号分隔 bundle_id 子串；只能追加，核心名单硬编码于 privacy.py，
    # 配置无法删除核心项）。默认空 = 仅核心名单生效。
    desktop_privacy_extra: str = ""
    # U14 see 层可见范围（逗号分隔 bundle_id 精确匹配）。默认空 = 全部允许（不默认拒绝）；
    # 非空时名单外 app：apps 标 allowed=false、windows 隐标题、snapshot 拒 app_not_allowed。
    desktop_see_allowlist: str = ""
    # ── M4 desktop_operate（DESIGN-20261027 §5.4/§6.2/§6.4/D5-D9；桌面窄操作）──
    # 写能力总开关（T8：能力不随代码自动上线）。默认 False = act/irreversible 真实投递
    # 一律 writes_disabled；dry_run 与只读自检不受限。上线后每个会话不自动获得写能力，
    # 需用户显式 LFL_DESKTOP_OPERATE_ENABLED=1 并重启宿主。
    desktop_operate_enabled: bool = False
    # act 白名单追加项（逗号分隔 bundle_id，小写精确）。核心四项（Finder/Safari/
    # Chrome/Preview）硬编码于 operate.py；终端/IDE 硬编码只读，追加也无效（T3）。
    desktop_act_allowlist_extra: str = ""
    # D7 force 一次性授权凭据（env 预置；空 = force 永久拒绝）。每会话仅可消耗一次；
    # 宿主当前没有面向 desktop_operate 的人工审批/凭据铸造通道（凭据来源缺口，
    # 见 M4 dev report）：唯一来源是用户在进程启动前亲手设置该 env。
    desktop_force_credential: str = ""
    # ── Fleet ExecutionWorkspace/WorkerLease 生产接线（2026-09-19 slice4 G1）──
    # 缺省全空 = fleet 完全关闭（零行为零回归）；显式配置 LFL_FLEET_WORKSPACE_ROOT
    # 后 factory 才构造 ProjectCoordinator 注入 SubAgentRunner（run 边界
    # lease/心跳续约/结算与 subagent_lease 工具事实面随之开启）。
    fleet_workspace_root: str = ""  # 空=关闭；非空=execution workspace 物理 root
    fleet_project_id: str = ""  # 空=启用时取稳定默认 "default"
    fleet_state_dir: str = ""  # 空=启用时派生 <data_dir>/fleet
    fleet_repo_head: str = ""  # workspace 记录的机械事实；空=未提供
    # ── peer 通道（DESIGN-20261107 §D8/§5.8）：默认全关，零行为零回归 ──
    # 开启后主 app 才挂 /peer/v1 路由（受控端）并注册控制端四工具
    # （peer_list/peer_dispatch/peer_task/peer_fetch）。
    peer_enabled: bool = False  # LFL_PEER_ENABLED=1 显式开启
    peer_node_id: str = ""  # 空=从 hostname 派生稳定 id（lfl-<hostname>）
    peer_display_name: str = ""  # 空=同 node_id
    peer_data_dir: str = ""  # 空=派生 <data_dir>/peer（nodes/secrets/admissions/tasks/artifacts）
    peer_timeout_s: int = 20  # 控制端单请求超时（秒）
    # 受控端声明可执行的 kind（逗号分隔，如 file_read,exec）；空=不开放任何 kind
    peer_kinds: str = ""
    # 闸4 写域根（绝对路径）；空=远程写全拒。读取点只在这里，策略层不读 env。
    peer_write_root: str = ""
    peer_bind_host: str = "127.0.0.1"
    peer_allow_plaintext_bind: bool = False
    # ── EXEC_MODE 命令分级（EVO-20260810-2549e9b6）──
    # 默认空 = 不启用分级（AI 可执行 shell，仅灾难性硬阻断）；可选 readonly/allowlist/blocked 安全分级
    exec_mode: str = ""
    exec_allowlist: str = ""  # allowlist 模式的命令前缀白名单（逗号分隔）
    # ── EVO-20260814 P1-A: RUN_MODE 运行模式（对齐 Harness 四种运行模式）──
    # standard/ptc/minimal/creative（默认 standard 全工具集，零回归）
    run_mode: str = "standard"
    # ── EVO-d5db88d9: 工具 Schema 索引化（TOOL_SCHEMA_LAZY=1 时 LLM 只见精简索引，按需读完整 Schema）──
    # EVO-20260814: 默认开（节 token；环境变量仍可覆盖回 0 兼容旧用户）
    tool_schema_lazy: bool = True
    # ── EVO-20260813-9ced1f4c: 工具执行瀑布（pipeline.py，默认全关零回归）──
    tool_pipeline_enabled: bool = False  # 总开关（TOOL_PIPELINE_ENABLED）
    tool_materialize_enabled: bool = False  # 参数物化+深冻结（TOOL_MATERIALIZE_ENABLED）
    # tool_guard_enabled 已按 ai_rules 约束4 回收（2026-10-07：不立项内核 deny 集，配置链路删除；
    # MonotonicGuard/set_guard 保留为已测 API，装配入口移除）
    # Provider-view only: collapse runs of >=3 byte-equivalent tool action+observation groups.
    # Session/EventLog remain untouched; default off until local canary is explicitly enabled.
    exact_duplicate_tool_fold: bool = False  # LFL_EXACT_DUPLICATE_TOOL_FOLD
    runner_background: bool = True  # 后台 run 执行器（RUNNER_BACKGROUND；0=回退旧 SSE 直驱）
    cache_hit_show_in_answer: bool = False  # EVO-a637d2d7: 常态展示默认关（省固定尾部 token + 根治 AI 复述尾巴）；异常/切换告警注入独立保留（_cache_hint 分支不受此开关影响）

    # ── 认知运行时（Cognitive Runtime v1，design.md §2.1.2 新增 env，缺省零回归）──
    # anchor 退役过渡开关（三态 semantic/anchor/auto，缺省 auto；design 2.1.3.4 冻结点④）
    cog_runtime_anchor_mode: str = "auto"
    # 锚点与投影同轮并存检测门闸（fail-open 剔除锚点；spec 5.2.1-7）
    cog_runtime_dual_source_guard: bool = True
    # 语义状态字段分级路线（v0.1/v0.2，缺省 v0.1；design 2.1.3.3 冻结点③）
    cog_runtime_state_version: str = "v0.1"
    # HOT/WARM/COLD 分级总闸（0 回退平铺聚合原行为；spec 5.2.3-1）
    cog_runtime_tier_enabled: bool = True
    cog_runtime_mode: str = "shadow"  # CR-R1: off|shadow|enforce（与 _env_cog_mode 缺省及镜像 fc45590 同源）
    # Stage 2 allowlist（DESIGN-20260901 rev2 P0-1/P0-2）: operator-owned 控制面文件
    # 绝对路径（仅绝对路径生效，相对=配置无效→fail-closed shadow）；空=名单禁用。
    # 不做存在性校验——读取方每轮 fail-closed 求值（P0-2 全语义在 build._cog_allowlist_hit）。
    cog_enforce_file: str = ""
    cog_runtime_packet_budget: int = 2000  # CR-R1: 生产 decision packet 预算（chars）

    # ── 上下文 ──
    history_max_chars: int | None = (
        None  # None=无独立全局历史 cap；由当前路由模型物理窗口/输出预留收口
    )
    memory_top_k: int = (
        5  # auto-adaptive: env 未显式设置时按上下文占用率自适应（>70%→8/<30%→3，硬上限 20）
    )

    # ── 架构自省（AI-serving, design.md §2.1.4）──
    self_inspection_enabled: bool = True
    status_report_cooldown_s: float = 60.0
    # Diagnostic visibility is independent from RG admission authority.
    local_runtime_observer: str = "disabled"
    local_runtime_admission_authority: str = "legacy"
    lfrt_cli: str = ""
    video_sd_cli: str = ""
    video_model_root: str = ""

    # ── 压缩档案（T22 另存提取替代截断）──
    archive_enabled: bool = True
    experiences_dir: str = "./experiences"  # P1-2: 经验库目录（默认项目根 experiences/）
    methods_dir: str = "./data/methods"  # runtime-learned candidates; keep private/local by default
    method_seed_dir: str = "./methods"  # reviewed tracked Method/Teacher seed assets
    # Learning Plane（design §5.3）: durable journal + 后台 ReflectionRun 消费者。
    # 默认开启（2026-09-17 用户裁决：学习闭环为运行时一等能力）。
    # 空 journal = 空闲守护线程零模型调用；LEARNING_PLANE_ENABLED=0 显式关闭（置空同 0）。
    learning_plane_enabled: bool = True
    # 2026-09-23 学习通道模型隔离（LFL_LEARNING_MODEL）：学习提取/反思的独立
    # 模型引用；空 = 回落会话 source_model（行为不变）。
    learning_model: str = ""
    # Explicit cloud host grant for one independent Learning call; empty keeps
    # whole-run foreground yield. Local/unknown transports never use the grant.
    learning_independent_cloud_hosts: str = ""
    skills_dir: str = (
        "./skills"  # B3(2026-08-14): 插件化 Skill 目录（skills/<name>/SKILL.md；空/不存在=零行为）
    )
    docs_dir: str = "./docs"  # P2-3: 文档检索目录（默认项目根 docs/）
    archive_max_entries: int = 0  # R7: 单会话最大档案条目数（0=不限）
    archive_ttl_days: int = 0  # R7: 条目存活天数（0=不限）
    archive_segment_bytes: int = (
        104857600  # T3b(2026-08-14): 档案单文件分片阈值（默认 100MB；0=不分片）
    )
    audit_ttl_days: int = 30  # P1-3: 审计 JSONL 条目存活天数（0=不清理）
    memory_max_entries: int = 0  # P1-5: 记忆条目上限（0=不限；超限淘汰 decay_score 最低）

    # ── P1 摘要（FR-P1-MEM, §3.6）──
    summary_mode: str = "off"  # off/sync/async
    summary_timeout_s: float = 30.0
    summary_max_input_chars: int = 100000
    summary_model: str = ""  # R6: 独立摘要模型（provider/model 引用，空=用主模型）

    # ── P1 语义检索（FR-P1-RET, §3.6）──
    embedding_provider: str = "none"  # none/hash/api
    embedding_base_url: str = ""
    embedding_model: str = ""
    embedding_api_key: str = ""  # 仅 env 读取，脱敏
    embedding_dim: int = 128
    # Semantic consumers are independently qualified.  EMBEDDING_PROVIDER only means
    # the embedding capability exists; it does not grant every retrieval scope use.
    semantic_memory_enabled: bool = False
    semantic_archive_enabled: bool = False
    semantic_method_enabled: bool = False
    semantic_docs_enabled: bool = False
    semantic_experience_enabled: bool = False
    retrieve_timeout_s: float = 1.0
    retrieve_semantic_top_k: int = (
        20  # auto-adaptive: env 未显式设置时按检索分数自适应（<0.3→10/>0.7→30，硬上限 50）
    )
    # 多查询融合影子模式（REPORT-20260924：off=零行为；shadow=旁路测量改写延迟/融合排序差异，
    # 返回值与 off 逐字节一致；enforce 待影子数据 + 接入评审后再议）
    retrieval_multiquery_mode: str = "off"

    # ── P1 独立提取（FR-P1-EXT, §3.6）──
    extract_enabled: bool = True
    extract_interval_msgs: int = 20
    extract_cooldown_s: float = 600.0
    extract_max_input_chars: int = 100000
    extract_timeout_s: float = 60.0
    # ── task_quality 六路径开关（EVO-20260822-8b7a41c0 env 化持久化；默认关零回归）──
    precheck_enabled: bool = False  # 路径 A 参数预检（缺参拦截+字段级引导反馈）
    fix_loop_enabled: bool = False  # 路径 I 修复循环
    # M66/R8.21 思考链瘦身: 本字段是 unknown-provider 的保守回退策略；已知
    # provider 由 build.py 按实际本轮 replay 协议覆盖（local=none、GLM=tool_calls、
    # DeepSeek=all、MiniMax thinking-off=none），避免 model switch 误用全局默认端点。
    reasoning_tail: int = 0

    # ── P1 校验语义匹配（FR-P1-OPT-01, §3.6）──
    validate_semantic: bool = False
    validate_semantic_threshold: float = 0.75
    # EVO-20260917-27cd77ed C: 声明-回执校验跨轮窗口（轮），默认 8（原 3——
    # 早于 3 轮建立的事实无法补证，DC-20260917T105728591696-f08ab5 实证误判）
    validate_recent_window: int = 8

    # ── M12 AI 自主闭环（§9，默认值保零回归）──

    selfheal_max_attempts: int = 3  # 单故障自愈尝试次数上限
    selfheal_max_per_round: int = 6  # 单轮自愈动作上限
    param_adjust_per_round: int = 3  # 单轮参数调整次数上限

    evolve_enabled: bool = True  # 演进建议通道
    # EVOLVE_LOCAL_EXEC: int（0=仅建议 / 1=白名单局部执行 / 2=全面执行）
    # 向后兼容: _env_evolve_level 读取 0/1/2；旧布尔 true/false 映射 1/0；非法回退 0
    evolve_local_exec: int = 0  # AI 局部演进执行权限（默认仅建议）
    evolve_exec_whitelist: str = (
        ""  # 执行白名单（逗号分隔影响范围/模块/动作类型；级别 1 时仅白名单内自动执行）
    )
    # EVO-20261012-bb3022f4 (E4): 子代理面 spawn_subagent 授予白名单。
    # 空（默认）= 所有 child 工具面剔除 spawn_subagent（防递归舰队，程序级）；
    # "*" = 全量授予；否则逗号分隔 parent session_id，精确授予该父的 child。
    child_spawn_grant: str = ""
    # M2-A（DESIGN-20261116 §3.2，P1-A 宿主接线）: LaneStore 严格锁/跨 Goal
    # 路径检查；默认全关=历史 warn 行为。enforce=true 隐含要求 lock_strict=true
    # 与有效 repo_root（LaneStore 构造 fail-fast，INV-1/INV-2）。
    lane_lock_strict: bool = False
    lane_enforce_cross_goal: bool = False
    lane_repo_root: str = ""  # 路径根绑定基准（绝对路径；空=不绑定）
    self_eval_enabled: bool = True  # 自我评估能力开关（0 时 self_evaluate 工具不注册）
    self_eval_min_samples: int = 5  # 指标最小样本数（不足 → 如实标注"样本不足"）
    self_eval_span: int = 50  # 评估聚合窗口（近 N 轮/条）
    # Method Learning: post-run isolated reflection. Default auto (2026-09-17 用户裁决:
    # 学习闭环为运行时一等能力); explicit METHOD_REFLECTION_MODE=off disables (fail-safe 也回 off).
    method_reflection_mode: str = "auto"
    method_reflection_min_rounds: int = 6
    method_reflection_min_tools: int = 6
    method_reflection_min_failures: int = 2
    method_reflection_timeout_s: float = 120.0

    # ── M20 LLM 思考模式（THK-01, §11.5.1）──
    thinking_mode: bool = True  # LLM_THINKING_MODE（enabled/disabled，默认 enabled）
    reasoning_effort: str = "high"  # LLM_REASONING_EFFORT（low/high/max，默认 high）

    # ── M47 Provider 注册表原始 JSON（design §5.1）──
    # 仅承载 MODEL_PROVIDERS env 的原始字符串, 解析由 llm.providers.load_registry 完成 (fail-soft).
    # to_status_dict 不输出原始 JSON（不暴露配置细节, 仅暴露 bool 标志）.
    model_providers_raw: str = ""

    # ── M49 Fallback 链原始字符串（design §5.4）──
    # 仅承载 MODEL_FALLBACKS env 的原始字符串（逗号分隔 provider/model 引用）,
    # 解析由 llm.pool.ModelClientPool.fallback_candidates 完成（非法条目跳过, 空 = 不启用）.
    # to_status_dict 不输出明细（不暴露降级链细节）, 仅暴露计数（model_fallbacks_count）.
    # 降级仅在默认装配模型失败时生效；会话显式 override（含用户/AI 经 switch_model 选择）
    # 走严格模式失败直接如实反馈，不自动降级（design §5.4 行为规则表核心）。
    model_fallbacks_raw: str = ""
    # Host-owned independent Reviewer model chain. Never sourced from the parent run.
    reviewer_models_raw: str = ""  # LFL_REVIEWER_MODELS (optional, comma-separated)
    model_roles_raw: str = ""  # LFL_MODEL_ROLES (JSON role -> ordered provider/model candidates)

    # ── 外部 web provider 注册模块（web-carveout M3，D2/D3）──
    # deepseek/chatgpt 页面自动化 client 已剥离至独立项目 lfl-web-providers；
    # 中间件经 importlib 加载外部注册模块取回 ProviderSpec 与 client 构造器
    # （失败分级：未配置静默 / 配置失败 warning + 不注册，见 web_provider_registration）。
    web_providers_module: str = ""
    web_providers_module_path: str = ""

    # ── 轻量主统筹 P0（SA-LIGHT-COORDINATOR-P0-LIVE-WIRING-20261126）──
    # 双字段均为空/缺省 = 端点整体 disabled（fail-closed，普通聊天与既有部署
    # 零影响）；orchestrator 角色与访问令牌必须服务端显式配置才启用。
    coordinator_light_role: str = ""
    coordinator_light_token: str = field(default="", repr=False)

    # ── CodeArts 子 Agent 调度集成（design.md §2.1.2，缺省 fail-open 零装配）──
    # CODEARTS_ENABLED=false 或凭证缺失时本组件不注册调度工具，对现有运行时零影响。
    # 凭证类字段（ak/sk/iam_token/webhook_secret）仅从 os.environ 读取，不落盘不日志。
    codearts: CodeArtsSettings = field(default_factory=CodeArtsSettings)

    # 运行时装配（非 env）: 由 builder 注入
    _extra: dict = field(default_factory=dict, repr=False, compare=False)

    # 配置项非法值回退标注（装配期注入，运行时只读；不含 raw 原文）
    invalid_fallbacks: tuple = field(default_factory=tuple, repr=False, compare=False)

    # T3 配置面收敛: env 未显式设置的可自适应配置项集合（消费方据此决定是否走自适应）
    auto_adaptive_keys: frozenset = field(default_factory=frozenset, repr=False, compare=False)

    # L02.1（v1.2 §11.2）: LLM_MAX_TOKENS 是否被 operator 显式配置。仅用于预算来源
    # 标注——历史默认 16000 数值照常生效，但不再被当作显式预算。
    llm_max_tokens_explicit: bool = False

    # ── 派生路径 ──
    @property
    def sessions_dir(self) -> Path:
        return Path(self.data_dir) / "sessions"

    @property
    def evidence_dir(self) -> Path:
        """ERC physical/logical store root; created only when an Evidence store is instantiated."""
        return Path(self.data_dir) / "evidence"

    @property
    def event_logs_dir(self) -> Path:
        """事件日志目录（D1 单一真相源；EVENT_LOGS_DIR 覆盖，默认 data_dir/event_logs）."""
        if self.event_logs_dir_override:
            return Path(self.event_logs_dir_override)
        return Path(self.data_dir) / "event_logs"

    @property
    def memory_dir(self) -> Path:
        return Path(self.data_dir) / "memory"

    @property
    def audit_dir(self) -> Path:
        return Path(self.data_dir) / "audit"

    @property
    def archive_dir(self) -> Path:
        return Path(self.data_dir) / "archives"

    @property
    def recovery_dir(self) -> Path:
        return Path(self.data_dir) / ".recovery"

    def ensure_dirs(self) -> None:
        """确保运行时数据目录存在（幂等）."""
        dirs = [self.sessions_dir, self.memory_dir, self.audit_dir, self.recovery_dir]
        if self.archive_enabled:
            dirs.append(self.archive_dir)
        for d in dirs:
            d.mkdir(parents=True, exist_ok=True)

    def to_status_dict(self) -> dict:
        """架构状态可呈现的配置摘要（不含密钥）."""
        return {
            "llm_base_url": self.llm_base_url,
            "llm_model": self.llm_model,
            # M20（DFX-MNT-07）: 模型与思考参数（AI 可经 architecture_status 自查）
            "thinking_mode": self.thinking_mode,
            "reasoning_effort": self.reasoning_effort,
            "max_iterations": self.max_iterations,
            "llm_timeout_s": self.llm_timeout_s,
            "tool_timeout_s": self.tool_timeout_s,
            "tool_max_output_chars": self.tool_max_output_chars,
            "tool_schema_lazy": self.tool_schema_lazy,
            "tool_pipeline_enabled": self.tool_pipeline_enabled,
            "tool_materialize_enabled": self.tool_materialize_enabled,
            "exact_duplicate_tool_fold": self.exact_duplicate_tool_fold,
            "runner_background": self.runner_background,
            "cache_hit_show_in_answer": self.cache_hit_show_in_answer,
            # ERC v1.1 rollout state is safe to expose; no paths/refs/secrets included.
            "evidence_mode": self.evidence_mode,
            "evidence_manifest_limit": self.evidence_manifest_limit,
            "history_max_chars": self.history_max_chars,
            "memory_top_k": self.memory_top_k,
            "self_inspection_enabled": self.self_inspection_enabled,
            "local_runtime_observer": self.local_runtime_observer,
            "local_runtime_admission_authority": self.local_runtime_admission_authority,
            # P1 配置摘要（不含密钥）
            "summary_mode": self.summary_mode,
            "embedding_provider": self.embedding_provider,
            "embedding_model": self.embedding_model,
            "semantic_memory_enabled": self.semantic_memory_enabled,
            "semantic_archive_enabled": self.semantic_archive_enabled,
            "semantic_method_enabled": self.semantic_method_enabled,
            "semantic_docs_enabled": self.semantic_docs_enabled,
            "semantic_experience_enabled": self.semantic_experience_enabled,
            "extract_enabled": self.extract_enabled,
            "extract_interval_msgs": self.extract_interval_msgs,
            "validate_semantic": self.validate_semantic,
            "precheck_enabled": self.precheck_enabled,
            "fix_loop_enabled": self.fix_loop_enabled,
            # EVO-20260814 P1-A: RUN_MODE 运行模式（standard/ptc/minimal/creative，可查可验证）
            "run_mode": self.run_mode,
            # M12 深化（EXEC-01/08 + EVAL-02/03，architecture_config 可查）
            "evolve_local_exec": self.evolve_local_exec,
            "evolve_exec_whitelist": self.evolve_exec_whitelist,
            "child_spawn_grant": self.child_spawn_grant,
            "lane_lock_strict": self.lane_lock_strict,
            "lane_enforce_cross_goal": self.lane_enforce_cross_goal,
            "lane_repo_root": self.lane_repo_root,
            "self_eval_enabled": self.self_eval_enabled,
            # Method Learning v1: expose only non-sensitive runtime mode/thresholds, never local paths.
            "method_reflection_mode": self.method_reflection_mode,
            "method_reflection_min_rounds": self.method_reflection_min_rounds,
            "method_reflection_min_tools": self.method_reflection_min_tools,
            "method_reflection_min_failures": self.method_reflection_min_failures,
            "method_reflection_timeout_s": self.method_reflection_timeout_s,
            "self_eval_min_samples": self.self_eval_min_samples,
            "self_eval_span": self.self_eval_span,
            # P2-3: 文档检索入口状态（AI 可自查，不暴露路径细节）
            "docs_search_enabled": bool(self.docs_dir),
            # M47: Provider 注册表配置状态（AI 可自查, 不暴露原始 JSON）
            "model_providers_configured": bool(self.model_providers_raw),
            # M49: Fallback 链配置状态（仅计数, 不暴露降级链明细, 密钥安全 DFX-SEC-02）
            "model_fallbacks_count": _count_fallbacks(self.model_fallbacks_raw),
            # web-carveout M3：通道明细配置随剥离迁出；仅保留注册模块入口状态
            "web_providers_module": self.web_providers_module,
            "web_providers_module_configured": bool(self.web_providers_module),
            # CodeArts 集成配置状态（AI 可自查，不暴露凭证细节）
            "codearts_enabled": self.codearts.enabled,
            "codearts_endpoint": self.codearts.endpoint,
            "codearts_region": self.codearts.region,
            "codearts_credential_kind": self.codearts.credential_kind(),
            "codearts_webhook_enabled": self.codearts.webhook_enabled,
            "codearts_approval_required": self.codearts.approval_required,
            "codearts_max_concurrent": self.codearts.max_concurrent,
            # 配置项非法值回退标注（如实标注，AI 可感知；不含密钥与 raw 原文）
            "config_invalid_fallbacks": [
                {
                    "config_name": n.config_name,
                    "fallback_value": n.fallback_value,
                    "invalid_value_type": n.invalid_value_type,
                }
                for n in self.invalid_fallbacks
            ],
            # T3: env 未显式设置的可自适应配置项（AI 可经 architecture_status 感知哪些参数在自适应）
            "auto_adaptive_keys": sorted(self.auto_adaptive_keys),
        }


class _LocalRuntimePaths(TypedDict):
    lfrt_cli: str
    video_sd_cli: str
    video_model_root: str


def _local_runtime_paths(env: Mapping[str, str]) -> _LocalRuntimePaths:
    """Resolve local backend paths once, from the canonical settings input."""
    return {
        "lfrt_cli": str(env.get("LFL_LFRT_CLI", "") or "").strip(),
        "video_sd_cli": str(env.get("LFL_VIDEO_SD_CLI", "") or "").strip(),
        "video_model_root": str(env.get("LFL_VIDEO_MODEL_ROOT", "") or "").strip(),
    }


class _DesktopSettings(TypedDict):
    """M3/M4 desktop 设置项 kwargs（R4 从 load_settings 抽出；键名/默认值/类型不变）。"""

    desktop_privacy_extra: str
    desktop_see_allowlist: str
    desktop_operate_enabled: bool
    desktop_act_allowlist_extra: str
    desktop_force_credential: str


def _desktop_settings(env: Mapping[str, str]) -> _DesktopSettings:
    """M3 感知 + M4 操作设置项解析（原 load_settings 内联 kwargs，逐字等价迁移）。

    M3：desktop_privacy_extra / desktop_see_allowlist；M4（T8/D7）：
    desktop_operate_enabled（写开关，默认 False）/ desktop_act_allowlist_extra /
    desktop_force_credential（一次性凭据，默认空）。
    """
    return {
        "desktop_privacy_extra": env.get("LFL_DESKTOP_PRIVACY_EXTRA", "").strip(),
        "desktop_see_allowlist": env.get("LFL_DESKTOP_SEE_ALLOWLIST", "").strip(),
        "desktop_operate_enabled": _env_bool("LFL_DESKTOP_OPERATE_ENABLED", False, env),
        "desktop_act_allowlist_extra": env.get("LFL_DESKTOP_ACT_ALLOWLIST_EXTRA", "").strip(),
        "desktop_force_credential": env.get("LFL_DESKTOP_FORCE_CREDENTIAL", "").strip(),
    }


class _PeerSettings(TypedDict):
    peer_enabled: bool
    peer_node_id: str
    peer_display_name: str
    peer_data_dir: str
    peer_timeout_s: int
    peer_kinds: str
    peer_write_root: str
    peer_bind_host: str
    peer_allow_plaintext_bind: bool


def _peer_settings(env: Mapping[str, str]) -> _PeerSettings:
    """Resolve the existing peer controls from the canonical configuration snapshot."""
    return {
        "peer_enabled": _env_bool("LFL_PEER_ENABLED", False, env),
        "peer_node_id": env.get("LFL_PEER_NODE_ID", "").strip(),
        "peer_display_name": env.get("LFL_PEER_DISPLAY_NAME", "").strip(),
        "peer_data_dir": env.get("LFL_PEER_DATA_DIR", "").strip(),
        "peer_timeout_s": _env_int("LFL_PEER_TIMEOUT_S", 20, env),
        "peer_kinds": env.get("LFL_PEER_KINDS", "").strip(),
        "peer_write_root": env.get("LFL_PEER_WRITE_ROOT", "").strip(),
        "peer_bind_host": env.get("WEB_HOST", "127.0.0.1").strip() or "127.0.0.1",
        "peer_allow_plaintext_bind": env.get("PEER_ALLOW_PLAINTEXT_BIND", "").strip() == "1",
    }


def _codearts_settings(env: Mapping[str, str]) -> CodeArtsSettings:
    """CodeArts 子代理调度配置装配（原 load_settings 内联 kwargs，逐字等价迁移）。

    抽出目的（R4）：load_settings 需回到 legacy 棘轮基线（388）以内；本块是
    load_settings 内最自包含的嵌套构造调用（20 行 → 1 个 kwarg）。
    """
    return CodeArtsSettings(
        enabled=_env_bool("CODEARTS_ENABLED", False, env),
        endpoint=env.get("CODEARTS_ENDPOINT", "").strip(),
        region=env.get("CODEARTS_REGION", "cn-north-4").strip() or "cn-north-4",
        project_id=env.get("CODEARTS_PROJECT_ID", "").strip(),
        ak=env.get("CODEARTS_AK", "").strip(),
        sk=env.get("CODEARTS_SK", "").strip(),
        iam_token=env.get("CODEARTS_IAM_TOKEN", "").strip(),
        api_version=env.get("CODEARTS_API_VERSION", "v1").strip() or "v1",
        connect_timeout_s=_env_int("CODEARTS_CONNECT_TIMEOUT_S", 10, env),
        call_timeout_s=_env_int("CODEARTS_CALL_TIMEOUT_S", 30, env),
        exec_timeout_s=_env_int("CODEARTS_EXEC_TIMEOUT_S", 1800, env),
        poll_interval_s=_env_int("CODEARTS_POLL_INTERVAL_S", 5, env),
        max_concurrent=_env_int("CODEARTS_MAX_CONCURRENT", 10, env),
        max_retries=_env_int("CODEARTS_MAX_RETRIES", 3, env),
        result_max_bytes=_env_int("CODEARTS_RESULT_MAX_BYTES", 1048576, env),
        webhook_enabled=_env_bool("CODEARTS_WEBHOOK_ENABLED", False, env),
        webhook_secret=env.get("CODEARTS_WEBHOOK_SECRET", "").strip(),
        approval_required=_env_bool("CODEARTS_APPROVAL_REQUIRED", True, env),
    )


def _env_optional_true_set(name: str, env_values: Mapping[str, str]) -> bool | None:
    """Preserve legacy optional bool semantics without later process-env reads."""
    if name not in env_values:
        return None
    return str(env_values.get(name, "")).strip().lower() in {"1", "true", "yes", "on"}

def _env_optional_hit_telemetry(name: str, env_values: Mapping[str, str]) -> bool | None:
    """Preserve CACHE_GUARD_HIT_TELEMETRY's historical explicit-value rule."""
    if name not in env_values:
        return None
    return str(env_values.get(name, "")) not in {"0", "false", "False"}


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    """从显式 mapping（默认进程环境）装配不可变 Settings。"""
    _fallback_notes.clear()
    env_values = os.environ if env is None else env

    def env_int(name: str, default: int) -> int:
        return _env_int(name, default, env_values)

    def env_int_or_none(name: str) -> int | None:
        return _env_int_or_none(name, env_values)

    def env_bool(name: str, default: bool) -> bool:
        return _env_bool(name, default, env_values)

    def env_one(fn, name: str):
        return fn(name, env_values)
    api_key = env_values.get("LLM_API_KEY", "").strip()
    base_url = env_values.get("LLM_BASE_URL", "").strip()
    # M20 CFG-01/02: LLM_MODEL 缺省 → OPENSYGAI_DEEPSEEK_DEFAULT_MODEL → 内置 deepseek-flash
    # （2026-09-10 起官方模型名为 deepseek-flash / V4.1-Flash；旧名 deepseek-v4-flash 仅剩临时路由层）
    model = env_values.get("LLM_MODEL", "").strip()
    if not model:
        model = (
            env_values.get("OPENSYGAI_DEEPSEEK_DEFAULT_MODEL", "").strip() or "deepseek-flash"
        )

    missing: list[str] = []
    if not api_key:
        missing.append("LLM_API_KEY")
    if not base_url:
        missing.append("LLM_BASE_URL")
    if missing:
        raise ValueError(
            "缺少必填环境变量: "
            + ", ".join(missing)
            + "。请参考 .env.example 配置 LLM_API_KEY / LLM_BASE_URL（LLM_MODEL 缺省默认 deepseek-flash）。"
        )

    # Local qualification/probe runs use a deliberately non-secret sentinel key.
    # Such runs must never fall through to the repository's production DATA_DIR:
    # an unisolated Engine can create durable sessions and contaminate Web history.
    if api_key == "local-eval" and not env_values.get("DATA_DIR", "").strip():
        raise ValueError(
            "local-eval 资格化/探测必须显式设置 DATA_DIR 到隔离目录；"
            "拒绝使用默认生产数据目录。"
        )

    # T3: 记录 env 未显式设置的可自适应配置项（消费方据此走自适应，env 显式设置时走固定值）
    _auto_adaptive_keys: set[str] = set()
    if not env_values.get("MEMORY_TOP_K", "").strip():
        _auto_adaptive_keys.add("memory_top_k")
    if not env_values.get("RETRIEVE_SEMANTIC_TOP_K", "").strip():
        _auto_adaptive_keys.add("retrieve_semantic_top_k")

    from llm_loop.runtime.paths import resolve_runtime_paths

    _data_dir_raw = str(env_values.get("DATA_DIR", "") or "").strip()
    _path_env: Mapping[str, str] = env_values
    if env is None:
        # Service bootstrap compatibility: runtime.launch resolves business
        # configuration from runtime-root .env/runtime.toml, but Knowledge path
        # bindings are intentionally not business keys.  The runtime manifest
        # already hydrates these path keys from the canonical runtime-root .env;
        # load_settings must use the same binding or a linked-worktree engine can
        # quarantine its Method/Experience stores while the manifest reports
        # healthy.  Explicit mapping callers remain hermetic and never inherit
        # host dotenv state.
        from llm_loop.runtime.resolver import parse_env_file

        _path_env_mut = dict(env_values)
        _runtime_root_hint = str(
            env_values.get("LFL_RUNTIME_ROOT", "")
            or env_values.get("LFL_WORKSPACE_ROOT", "")
            or _CODE_ROOT
        ).strip()
        try:
            _path_dotenv = parse_env_file(
                Path(_runtime_root_hint).expanduser().resolve() / ".env"
            )
        except Exception:  # noqa: BLE001 - path fallback is compatibility-only
            _path_dotenv = {}
        for _key in (
            "EXPERIENCES_DIR",
            "METHODS_DIR",
            "METHOD_SEED_DIR",
            "SKILLS_DIR",
            "DOCS_DIR",
        ):
            if not str(_path_env_mut.get(_key, "") or "").strip():
                _raw = str(_path_dotenv.get(_key, "") or "").strip()
                if _raw:
                    _path_env_mut[_key] = _raw
        _path_env = _path_env_mut
    _resolved_paths = resolve_runtime_paths(
        data_dir=_data_dir_raw or None,
        code_root=_CODE_ROOT,
        env=_path_env,
        data_dir_explicit=bool(_data_dir_raw),
    )
    _ws_soft = max(1, min(env_int("LFL_TOOL_WORKING_SET_SOFT_RESULT_CAP", 12), 1024))
    _ws_hard = max(
        _ws_soft, min(env_int("LFL_TOOL_WORKING_SET_HARD_RESULT_CAP", 32), 4096)
    )
    _compress_target = _env_float("COMPRESS_TARGET_RATIO", 0.6, env_values)
    if not 0.0 < _compress_target < 1.0:
        _compress_target = 0.6
    _history_policy = HistoryPolicySettings(
        working_set_receipts=env_bool("LFL_TOOL_WORKING_SET_RECEIPTS", False),
        working_set_batch_chars=max(
            4096, min(env_int("LFL_TOOL_WORKING_SET_BATCH_CHARS", 32768), 1_048_576)
        ),
        working_set_grace_groups=max(
            0, min(env_int("LFL_TOOL_WORKING_SET_GRACE_GROUPS", 0), 64)
        ),
        working_set_soft_result_cap=_ws_soft,
        working_set_hard_result_cap=_ws_hard,
        working_set_min_net_gain_chars=max(
            0,
            min(
                env_int("LFL_TOOL_WORKING_SET_MIN_NET_GAIN_CHARS", 16384),
                1_048_576,
            ),
        ),
        working_set_first_view_chars=max(
            0,
            min(env_int("LFL_TOOL_WORKING_SET_FIRST_VIEW_CHARS", 8192), 262_144),
        ),
        compress_target_ratio=_compress_target,
        compact_ratio=_env_float("COMPACT_RATIO", 1.0, env_values),
        nudge_growth_chars=env_int("NUDGE_GROWTH_CHARS", 20000),
        head_keep_ratio=_env_float_or_none("HEAD_KEEP_RATIO", env_values),
        head_keep_force_ratio=_env_float_or_none("HEAD_KEEP_FORCE_RATIO", env_values),
        head_keep_target_ratio=_env_float_or_none("HEAD_KEEP_TARGET_RATIO", env_values),
    )
    def _mode(name: str, default: str, allowed: set[str]) -> str:
        raw = str(env_values.get(name, default) or default).strip().lower()
        return raw if raw in allowed else default

    _nonconvergence_jaccard = _env_float("LFL_NONCONV_FUSE_JACCARD", 0.6, env_values)
    if not 0.0 < _nonconvergence_jaccard <= 1.0:
        _nonconvergence_jaccard = 0.6
    _tool_runtime = ToolRuntimeSettings(
        **ToolRuntimeSettings().claim_fields(env_int, env_bool, _mode),
        breaker_pressure_narrow=env_bool("LFL_BREAKER_PRESSURE_NARROW", True),
        e18_hard_stop=env_bool("LFL_E18_HARD_STOP", True),
        tool_octet=env_bool("LFL_TOOL_OCTET", False),
        dsh_home=str(env_values.get("DSH_HOME", "") or "").strip(),
        job_max_concurrent=max(1, env_int("JOB_MAX_CONCURRENT", 5)),
        evidence_capsule=_mode(
            "LFL_EVIDENCE_CAPSULE", "off", {"on", "shadow", "off"}
        ),
        tool_guidance=_mode(
            "LFL_TOOL_GUIDANCE", "off", {"on", "shadow", "off"}
        ),
        knowledge_advisor_mode=_mode(
            "LFL_KNOWLEDGE_ADVISOR", "off", {"off", "shadow", "canary"}
        ),
        knowledge_advisor_sessions=str(
            env_values.get("LFL_KNOWLEDGE_ADVISOR_SESSIONS", "") or ""
        ),
        exec_sandbox=_mode(
            "EXEC_SANDBOX", "auto", {"auto", "none", "bwrap", "docker", "sandbox-exec"}
        ),
        exec_sandbox_image=str(
            env_values.get("EXEC_SANDBOX_IMAGE", "python:3.13-slim")
            or "python:3.13-slim"
        ).strip(),
        nonconvergence_fuse_windows=env_int("LFL_NONCONV_FUSE_WINDOWS", 3),
        nonconvergence_fuse_jaccard=_nonconvergence_jaccard,
        nonconvergence_fuse_min_delta=env_int("LFL_NONCONV_FUSE_MIN_DELTA", 16),
        llm_stream_interject_checkpoint=_env_bool(
            "LLM_STREAM_INTERJECT_CHECKPOINT", True
        ),
        sync_chat_interject_checkpoint=_env_bool(
            "LFL_SYNC_CHAT_INTERJECT_CHECKPOINT", True
        ),
    )
    _max_iterations_value, _max_iterations_source = _env_max_iterations(
        "LLM_MAX_ITERATIONS", 500, env_values
    )
    settings = Settings(
        llm_api_key=api_key,
        llm_base_url=base_url,
        llm_model=model,
        thinking_mode=env_one(_env_thinking_mode, "LLM_THINKING_MODE"),
        reasoning_effort=env_one(_env_effort, "LLM_REASONING_EFFORT"),
        max_iterations=_max_iterations_value,
        max_iterations_source=_max_iterations_source,
        # ASSESS-20261008 BUG-13b: timeout 是浮点字段，直接走 float parser
        # （原经 env_int 拒绝 "0.5" 后回退 120——用户显式配置被静默丢弃）。
        # rev4 追补: 必须线程 env_values——漏传时 parser 回落 os.environ，
        # 显式 mapping 调用方（hermetic 契约）的 LLM_TIMEOUT_S 被进程环境
        # 覆盖或整体丢弃（复现: mapping=30 → 120; procenv=93 时 → 93）。
        llm_timeout_s=_env_float("LLM_TIMEOUT_S", 120.0, env_values),
        llm_max_tokens=env_int("LLM_MAX_TOKENS", 16000),  # 2026-08-15 显式输出预算
        # L02.1: 显式/历史默认来源标注（数值契约不变）。
        llm_max_tokens_explicit=bool(_raw_env("LLM_MAX_TOKENS", env_values)),
        llm_wire_protocol=env_values.get("LLM_WIRE_PROTOCOL", "openai").strip().lower() or "openai",
        llm_trust_env=_env_optional_true_set("LLM_TRUST_ENV", env_values),
        llm_retry_disconnect=env_int("LLM_RETRY_DISCONNECT", 1),
        anthropic_cache_control=_env_optional_true_set("ANTHROPIC_CACHE_CONTROL", env_values),
        cache_guard_hit_telemetry=_env_optional_hit_telemetry("CACHE_GUARD_HIT_TELEMETRY", env_values),
        data_dir=str(_resolved_paths.data_dir),
        history_policy=_history_policy,
        tool_runtime=_tool_runtime,
        evidence_mode=env_one(_env_evidence_mode, "EVIDENCE_MODE"),
        evidence_manifest_limit=env_int("EVIDENCE_MANIFEST_LIMIT", 8),
        # D1 事件日志（EVENT_LOG_ENABLED / EVENT_LOGS_DIR 透传）
        event_log_enabled=env_bool("EVENT_LOG_ENABLED", True),
        event_logs_dir_override=env_values.get("EVENT_LOGS_DIR", "").strip(),
        read_path_source=env_values.get("READ_PATH_SOURCE", "session_json").strip(),
        event_log_rotate_bytes=int(env_values.get("EVENT_LOG_ROTATE_BYTES", str(10 * 1024 * 1024))),
        event_log_rotate_days=int(env_values.get("EVENT_LOG_ROTATE_DAYS", "30")),
        event_log_rotate_on_session_end=env_bool("EVENT_LOG_ROTATE_ON_SESSION_END", True),
        event_hooks_config=env_values.get("EVENT_HOOKS_CONFIG", "").strip(),
        tool_timeout_s=float(env_int("TOOL_TIMEOUT_S", 60)),
        tool_max_output_chars=env_int("TOOL_MAX_OUTPUT_CHARS", 100000),
        mcp_servers_raw=env_values.get("MCP_SERVERS", "").strip(),  # P3-1 MCP stdio 服务器
        mcp_file_config=env_values.get("MCP_FILE_CONFIG", "").strip(),  # P0-1 MCP 文件配置开关
        smx_perceive_path=env_values.get("LFL_SMX_PERCEIVE", "").strip(),  # EVO-20260912-10818cb5 smx 感知层 opt-in
        # fleet slice 4 (G1): LFL_FLEET_WORKSPACE_ROOT 空=关闭（缺省），非空=接线
        fleet_workspace_root=env_values.get("LFL_FLEET_WORKSPACE_ROOT", "").strip(),
        fleet_project_id=env_values.get("LFL_FLEET_PROJECT_ID", "").strip(),
        fleet_state_dir=env_values.get("LFL_FLEET_STATE_DIR", "").strip(),
        fleet_repo_head=env_values.get("LFL_FLEET_REPO_HEAD", "").strip(),
        **_peer_settings(env_values),
        browser_perception_cdp_url=env_values.get(
            "LFL_BROWSER_PERCEPTION_CDP_URL", ""
        ).strip(),
        browser_perception_target_id=env_values.get(
            "LFL_BROWSER_PERCEPTION_TARGET_ID", ""
        ).strip(),
        browser_profile_class=env_values.get("LFL_BROWSER_PROFILE_CLASS", "").strip().lower(),
        browser_real_profile_ack=env_values.get("LFL_BROWSER_REAL_PROFILE_ACK", "").strip(),
        browser_real_profile_paths=env_values.get("LFL_BROWSER_REAL_PROFILE_PATHS", "").strip(),
        browser_attestation_mode=env_values.get(
            "LFL_BROWSER_ATTESTATION_MODE", "enforce"
        ).strip().lower(),
        browser_action_enabled=env_bool("LFL_BROWSER_ACTION_ENABLED", False),
        browser_semantic_guard_enabled=env_bool("LFL_BROWSER_SEMANTIC_GUARD_ENABLED", False),
        browser_dispatch_settle_enabled=env_bool("LFL_BROWSER_DISPATCH_SETTLE_ENABLED", False),
        browser_receipt_diff_summary_cap=env_int("LFL_BROWSER_RECEIPT_DIFF_SUMMARY_CAP", 32),
        browser_cdp_max_frame_bytes=env_int("LFL_BROWSER_CDP_MAX_FRAME_BYTES", 134_217_728),
        # M3/M4 desktop 设置项（R4 抽出至 _desktop_settings；键名/默认值不变）
        **_desktop_settings(env_values),
        browser_receipt_diff_summary_enabled=env_bool("LFL_BROWSER_RECEIPT_DIFF_SUMMARY_ENABLED", False),
        exec_mode=env_one(_env_exec_mode, "EXEC_MODE"),
        exec_allowlist=env_values.get("EXEC_ALLOWLIST", "").strip(),
        run_mode=env_one(_env_run_mode, "RUN_MODE"),
        tool_schema_lazy=env_bool("TOOL_SCHEMA_LAZY", True),  # EVO-20260814: 默认开
        tool_pipeline_enabled=env_bool("TOOL_PIPELINE_ENABLED", False),
        tool_materialize_enabled=env_bool("TOOL_MATERIALIZE_ENABLED", False),
        exact_duplicate_tool_fold=env_bool("LFL_EXACT_DUPLICATE_TOOL_FOLD", False),
        runner_background=env_bool("RUNNER_BACKGROUND", True),  # EVO 后台 run 改造: 默认开
        # EVO-20260819-2254e3b4 方案B（用户批准）: 回答末尾常态展示缓存命中率
        cache_hit_show_in_answer=env_bool("CACHE_HIT_SHOW_IN_ANSWER", False),
        # 认知运行时（Cognitive Runtime v1，缺省零回归）
        cog_runtime_anchor_mode=env_one(_env_cog_anchor_mode, "COG_RUNTIME_ANCHOR_MODE"),
        cog_runtime_dual_source_guard=env_bool("COG_RUNTIME_DUAL_SOURCE_GUARD", True),
        cog_runtime_state_version=env_one(_env_cog_state_version, "COG_RUNTIME_STATE_VERSION"),
        cog_runtime_tier_enabled=env_bool("COG_RUNTIME_TIER_ENABLED", True),
        cog_runtime_mode=env_one(_env_cog_mode, "COG_RUNTIME_MODE"),
        cog_enforce_file=env_one(_raw_env, "COG_RUNTIME_ENFORCE_FILE").strip(),
        cog_runtime_packet_budget=env_int("COG_RUNTIME_PACKET_BUDGET", 2000),
        history_max_chars=env_int_or_none(
            "HISTORY_MAX_CHARS"
        ),  # EVO-20260816-3af5dee3: None=未配置→按窗口自适应
        memory_top_k=env_int("MEMORY_TOP_K", 5),
        self_inspection_enabled=env_bool("SELF_INSPECTION_ENABLED", True),
        status_report_cooldown_s=float(env_int("STATUS_REPORT_COOLDOWN_S", 60)),
        local_runtime_observer=_mode(
            "LFL_LOCAL_RUNTIME_OBSERVER", "disabled", {"disabled", "lfrt"}
        ),
        local_runtime_admission_authority=_mode(
            "LFL_LOCAL_RUNTIME_ADMISSION_AUTHORITY", "legacy", {"legacy", "lfrt"}
        ),
        **_local_runtime_paths(env_values),
        archive_enabled=env_bool("ARCHIVE_ENABLED", True),
        experiences_dir=str(_resolved_paths.experiences_dir),
        methods_dir=str(_resolved_paths.methods_dir),
        method_seed_dir=str(_resolved_paths.method_seed_dir),
        learning_plane_enabled=env_values.get("LEARNING_PLANE_ENABLED", "1").strip() in {"1", "true", "yes", "on"},
        learning_model=env_values.get("LEARNING_MODEL", "").strip(),
        learning_independent_cloud_hosts=env_values.get("LEARNING_INDEPENDENT_CLOUD_HOSTS", "").strip(),
        skills_dir=str(_resolved_paths.skills_dir),  # primary worktree when linked sidecar, else CODE_ROOT (2026-10-12)
        docs_dir=str(_resolved_paths.docs_dir),
        archive_max_entries=env_int("ARCHIVE_MAX_ENTRIES", 0),
        archive_ttl_days=env_int("ARCHIVE_TTL_DAYS", 0),
        archive_segment_bytes=env_int(
            "ARCHIVE_SEGMENT_BYTES", 104857600
        ),  # T3b: 默认 100MB（0=不分片）
        audit_ttl_days=env_int("AUDIT_TTL_DAYS", 30),
        memory_max_entries=env_int("MEMORY_MAX_ENTRIES", 0),
        # P1（design.md §3.6，非法值回退默认）
        summary_mode=env_values.get("SUMMARY_MODE", "off").strip().lower() or "off",
        summary_timeout_s=float(env_int("SUMMARY_TIMEOUT_S", 30)),
        summary_max_input_chars=env_int("SUMMARY_MAX_INPUT_CHARS", 100000),
        summary_model=env_values.get("SUMMARY_MODEL", "").strip(),
        embedding_provider=env_values.get("EMBEDDING_PROVIDER", "none").strip().lower() or "none",
        embedding_base_url=env_values.get("EMBEDDING_BASE_URL", "").strip(),
        embedding_model=env_values.get("EMBEDDING_MODEL", "").strip(),
        embedding_api_key=env_values.get("EMBEDDING_API_KEY", "").strip(),
        embedding_dim=env_int("EMBEDDING_DIM", 128),
        semantic_memory_enabled=env_bool("SEMANTIC_MEMORY_ENABLED", False),
        semantic_archive_enabled=env_bool("SEMANTIC_ARCHIVE_ENABLED", False),
        semantic_method_enabled=env_bool("SEMANTIC_METHOD_ENABLED", False),
        semantic_docs_enabled=env_bool("SEMANTIC_DOCS_ENABLED", False),
        semantic_experience_enabled=env_bool("SEMANTIC_EXPERIENCE_ENABLED", False),
        retrieve_timeout_s=float(env_int("RETRIEVE_TIMEOUT_S", 1)),
        retrieve_semantic_top_k=env_int("RETRIEVE_SEMANTIC_TOP_K", 20),
        retrieval_multiquery_mode=env_one(_env_multiquery_mode, "RETRIEVAL_MULTIQUERY_MODE"),
        extract_enabled=env_bool("EXTRACT_ENABLED", True),
        extract_interval_msgs=env_int("EXTRACT_INTERVAL_MSGS", 20),
        precheck_enabled=env_bool("PRECHECK_ENABLED", False),  # EVO-20260822-8b7a41c0 env 化持久化
        fix_loop_enabled=env_bool("FIX_LOOP_ENABLED", False),
        reasoning_tail=env_int("REASONING_TAIL", 0),  # R8.21: unknown-provider fail-safe fallback
        extract_cooldown_s=float(env_int("EXTRACT_COOLDOWN_S", 600)),
        extract_max_input_chars=env_int("EXTRACT_MAX_INPUT_CHARS", 100000),
        extract_timeout_s=float(env_int("EXTRACT_TIMEOUT_S", 60)),
        validate_semantic=env_bool("VALIDATE_SEMANTIC", False),
        validate_semantic_threshold=float(env_int("VALIDATE_SEMANTIC_THRESHOLD", 0)) or 0.75,
        validate_recent_window=env_int("VALIDATE_RECENT_WINDOW", 8),  # EVO-20260917-27cd77ed C
        # M12 AI 自主闭环（§9，默认值保零回归）
        selfheal_max_attempts=env_int("SELFHEAL_MAX_ATTEMPTS", 3),
        selfheal_max_per_round=env_int("SELFHEAL_MAX_PER_ROUND", 6),
        param_adjust_per_round=env_int("PARAM_ADJUST_PER_ROUND", 3),
        evolve_enabled=env_bool("EVOLVE_ENABLED", True),
        evolve_local_exec=env_one(_env_evolve_level, "EVOLVE_LOCAL_EXEC"),
        evolve_exec_whitelist=env_values.get("EVOLVE_EXEC_WHITELIST", "").strip(),
        child_spawn_grant=env_values.get("CHILD_SPAWN_GRANT", "").strip(),
        # M2-A（P1-A）: LANE_LOCK_STRICT / LANE_ENFORCE_CROSS_GOAL 用 env_bool
        # 显式解析（false/0/off → False，无 bool("false") 陷阱）。
        lane_lock_strict=env_bool("LANE_LOCK_STRICT", False),
        lane_enforce_cross_goal=env_bool("LANE_ENFORCE_CROSS_GOAL", False),
        lane_repo_root=env_values.get("LANE_REPO_ROOT", "").strip(),
        self_eval_enabled=env_bool("SELF_EVAL_ENABLED", True),
        self_eval_min_samples=env_int("SELF_EVAL_MIN_SAMPLES", 5),
        self_eval_span=env_int("SELF_EVAL_SPAN", 50),
        method_reflection_mode=env_one(_env_method_reflection_mode, "METHOD_REFLECTION_MODE"),
        method_reflection_min_rounds=env_int("METHOD_REFLECTION_MIN_ROUNDS", 6),
        method_reflection_min_tools=env_int("METHOD_REFLECTION_MIN_TOOLS", 6),
        method_reflection_min_failures=env_int("METHOD_REFLECTION_MIN_FAILURES", 2),
        method_reflection_timeout_s=float(env_int("METHOD_REFLECTION_TIMEOUT_S", 120)),
        # M47（design §5.1）: MODEL_PROVIDERS 注册表 JSON, 解析由 llm.providers.load_registry 完成
        model_providers_raw=env_values.get("MODEL_PROVIDERS", "").strip(),
        model_fallbacks_raw=env_values.get("MODEL_FALLBACKS", "").strip(),
        reviewer_models_raw=env_values.get("LFL_REVIEWER_MODELS", "").strip(), model_roles_raw=env_values.get("LFL_MODEL_ROLES", "").strip(),
        # web-carveout M3（D3）：web 通道 18 个内置配置字段随 client 剥离迁出，
        # 中间件仅保留外部注册模块入口（importlib 加载，失败分级见
        # llm/web_provider_registration.py）。通道自身配置见独立项目 .env。
        web_providers_module=env_values.get("LFL_WEB_PROVIDERS_MODULE", "").strip(),
        web_providers_module_path=env_values.get(
            "LFL_WEB_PROVIDERS_MODULE_PATH", ""
        ).strip(),
        # CodeArts 子 Agent 调度集成（design.md §2.1.2，缺省 fail-open 零装配）
        # 凭证类字段仅从注入的 secret/env mapping 读取，不落盘不日志（DFX-SEC-02）
        coordinator_light_role=env_values.get("LFL_COORDINATOR_LIGHT_ROLE", "").strip(),
        coordinator_light_token=env_values.get("LFL_COORDINATOR_LIGHT_TOKEN", "").strip(),
        codearts=_codearts_settings(env_values),
        invalid_fallbacks=tuple(_fallback_notes),
        auto_adaptive_keys=frozenset(_auto_adaptive_keys),
    )
    settings._extra["runtime_paths"] = _resolved_paths
    _runtime_root_raw = str(env_values.get("LFL_RUNTIME_ROOT", "") or "").strip()
    _workspace_root_raw = str(env_values.get("LFL_WORKSPACE_ROOT", "") or "").strip()
    settings._extra["runtime_root"] = str(
        Path(_runtime_root_raw or _workspace_root_raw or _CODE_ROOT).expanduser().resolve()
    )
    return settings


# CR-R1: COG_RUNTIME_* 三态解析（origin/main 移植；适配 ours _raw_env/_note_invalid_fallback）
def _env_cog_mode(name: str, env: Mapping[str, str] | None = None) -> str:
    """COG_RUNTIME_MODE 三态解析: off/shadow/enforce；非法回退 shadow（CR-R1 tasks 2.1）。"""
    raw = _raw_env(name, env).strip().lower()
    if raw in {"off", "shadow", "enforce"}:
        return raw
    if raw:
        _note_invalid_fallback(name, "shadow", "非 off/shadow/enforce 字符串")
    return "shadow"


def _env_cog_anchor_mode(name: str, env: Mapping[str, str] | None = None) -> str:
    """COG_RUNTIME_ANCHOR_MODE 三态解析: semantic/anchor/auto；非法回退 auto（design 2.1.3.4）。"""
    raw = _raw_env(name, env).strip().lower()
    if raw in {"semantic", "anchor", "auto"}:
        return raw
    if raw:
        _note_invalid_fallback(name, "auto", "非 semantic/anchor/auto 字符串")
    return "auto"


def _env_cog_state_version(name: str, env: Mapping[str, str] | None = None) -> str:
    """COG_RUNTIME_STATE_VERSION 分级解析: v0.1/v0.2；非法回退 v0.1（保守起步）。"""
    raw = _raw_env(name, env).strip().lower()
    if raw in {"v0.1", "v0.2"}:
        return raw
    if raw:
        _note_invalid_fallback(name, "v0.1", "非 v0.1/v0.2 字符串")
    return "v0.1"
