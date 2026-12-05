"""循环动态参数视图 RuntimeParams（design.md §5.2.1 / FR-AUTO-PARAM-01/02/03）.

修复 PARAM-01 核心缺口: adjust_strategy 的 ctx.strategy 写入 → 循环实际消费。

读取优先级: strategy（AI 调整，会话级动态值） > settings（静态默认，进程级）。
- 未调整参数返回 settings 默认值（P0/P1 零回归）
- 调整参数返回动态值，受白名单数值范围 + 全局 HARD_CAP 约束
- strategy 为 CorrectionContext.strategy 的引用（同一 dict，adjust_strategy 更新立即可见）
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from llm_loop.timekeeping import system_local_now

logger = logging.getLogger(__name__)

# AI 动态调参（adjust_strategy）白名单上限 + 子代理/角色/DAG 节点默认轮次预算。
# L01.1（V12-D6）：它**不是** operator 显式值的夹断上限，也不再是普通前台任务的
# 历史默认硬停——显式值（env/runtime.toml/CLI/程序化）按真实安全预算校验，不按本常量夹断；
# 角色/子代理预算继续以本常量为默认（保留独审/canary/短 Router/学习/DAG 节点预算）。
HARD_CAP_MAX_ITERATIONS = 500

# 来源不明或值非法时的有界回退值（与历史默认同值，但语义是"有界回退"而非"历史默认"）。
BOUNDED_FALLBACK_MAX_ITERATIONS = 500

# 来源事实字面量（与 llm_loop.config 同源；tests 断言两者一致防漂移）。
SOURCE_HISTORICAL_DEFAULT = "historical_default"
SOURCE_INVALID_FALLBACK = "invalid_fallback"
SOURCE_UNKNOWN = "unknown"
SOURCE_RUNTIME_OVERRIDE = "runtime_override"


def resolve_settings_round_budget(settings: Any) -> tuple[int | None, str]:
    """L01.1 单一判定点：settings 轮次预算 → ``(上限或 None, 来源事实)``.

    - ``historical_default``（确证：env / runtime.toml 未显式配置）→ ``None``：
      普通前台任务不设固定总轮次硬停；轮次仍计数/展示/审计；不用超大整数伪装无限。
    - ``explicit_env`` → 原样生效（含 >500；不再被历史 500 夹断）。
    - ``invalid_fallback`` → 有界回退值继续生效。
    - ``unknown``（直构 Settings 未声明来源）→ 有限上限继续生效（fail-closed，
      不静默解除限制；来源不明由 Owner 裁决）。
    值非法（非正整数 / bool / 非 int）一律回落有界回退值并如实标注来源。

    注：代码库内**不存在**与轮次挂钩的真实数值安全预算（既有预算为 token/费用/时间维度），
    因此显式 >500 只做正整数校验 + 既有有界保护（轮级无进展/重复失败/资源压力），
    不新造任意数值上界冒充"安全预算"。
    """

    source = str(getattr(settings, "max_iterations_source", "") or "")
    raw = getattr(settings, "max_iterations", None)
    if source == SOURCE_HISTORICAL_DEFAULT:
        return None, source
    # 判定条件直接内联：布尔中间变量不会把 raw 收窄成 int（Pyright 只认内联 isinstance），
    # 收窄后 int(raw) 的入参类型与运行期一致；判定语义与顺序不变。
    if not isinstance(raw, int) or isinstance(raw, bool) or raw < 1:
        return BOUNDED_FALLBACK_MAX_ITERATIONS, SOURCE_INVALID_FALLBACK
    return int(raw), source or SOURCE_UNKNOWN


@dataclass(frozen=True)
class ParamAdjustRecord:
    """参数调整记录（PARAM-05 审计，前值→后值）."""

    ts: str
    key: str
    before: Any
    after: Any
    session_id: str = ""

    def to_dict(self) -> dict:
        return {
            "ts": self.ts,
            "key": self.key,
            "before": self.before,
            "after": self.after,
            "session_id": self.session_id,
        }


class RuntimeParams:
    """循环动态参数视图（动态优先、静态兜底）."""

    def __init__(self, settings: Any, strategy: dict | None = None) -> None:
        self._settings = settings
        self._strategy = strategy if strategy is not None else {}
        self._round_adjust_count = 0
        self._max_adjust_per_round = 3  # PARAM-03 频次预算（由 config 覆盖）
        self._history: list[ParamAdjustRecord] = []
        self._persist_path: Path | None = None
        self._session_id = ""
        self._context_usage_fn: Any = None  # T3: 上下文占用率回调（0.0-1.0），供 memory_top_k 自适应

    # ── 配置注入（factory 装配）──
    def set_max_adjust_per_round(self, n: int) -> None:
        self._max_adjust_per_round = max(1, int(n))

    def set_persist_path(self, path: str | Path | None) -> None:
        self._persist_path = Path(path) if path else None

    def set_session_id(self, session_id: str) -> None:
        self._session_id = session_id

    def set_context_usage_fn(self, fn: Any) -> None:
        """T3: 注入上下文占用率回调（返回 0.0-1.0），供 memory_top_k 自适应."""
        self._context_usage_fn = fn

    # ── 读取（动态优先、静态兜底）──
    def get(self, key: str, default: Any = None) -> Any:
        """读取参数：strategy 动态值优先（通过范围校验），否则 settings/default 兜底."""
        if key in self._strategy:
            dynamic = self._strategy[key]
            if self._valid(key, dynamic):
                return dynamic
        return default

    def is_overridden(self, key: str) -> bool:
        """该参数是否被显式调整过（strategy 中存在该 key 即视为显式覆盖）.

        用于区分"用户/AI 显式调参"与"静态默认"：如 timeout_s 未显式调整时,
        循环不下发 per-call 覆盖, 让 client 自身的超时（provider 级优先）生效。
        """
        return key in self._strategy

    @property
    def max_iterations(self) -> int | None:
        """本 run 生效的轮次上限；``None`` = 不设固定总轮次硬停（L01.1）.

        AI 动态调参（白名单 5..HARD_CAP）优先；越界动态值不生效（回落 settings 判定，
        不静默夹断 operator 显式值）。
        """

        if "max_iterations" in self._strategy:
            dynamic = self._strategy["max_iterations"]
            if self._valid("max_iterations", dynamic):
                return int(dynamic)
        limit, _source = resolve_settings_round_budget(self._settings)
        return limit

    @property
    def round_budget_source(self) -> str:
        """本 run 轮次预算来源事实（runtime_override / settings 来源）."""

        if "max_iterations" in self._strategy and self._valid(
            "max_iterations", self._strategy["max_iterations"]
        ):
            return SOURCE_RUNTIME_OVERRIDE
        _limit, source = resolve_settings_round_budget(self._settings)
        return source

    @property
    def history_max_chars(self) -> int | None:
        default = self._settings.history_max_chars
        value = self.get("history_budget", default)
        # None 是有意义的：没有独立全局 cap，执行预算由当前路由模型物理窗口决定。
        return int(value) if value is not None else None

    @property
    def llm_timeout_s(self) -> float:
        default = self._settings.llm_timeout_s
        return float(self.get("timeout_s", default))

    @property
    def memory_top_k(self) -> int:
        """记忆检索条数（M57 配置面收敛：AI 经 adjust_strategy 可调，动态优先）.

        T3 自适应: env 未显式设置（auto_adaptive_keys）且 strategy 未调整时，
        按上下文占用率自适应（>70%→8 / <30%→3，硬上限 20）；指标不可用走默认值（零回归）。
        """
        default = getattr(self._settings, "memory_top_k", 5)
        val = self.get("memory_top_k", default)
        adaptive_keys = getattr(self._settings, "auto_adaptive_keys", frozenset())
        if (
            "memory_top_k" in adaptive_keys
            and "memory_top_k" not in self._strategy
            and self._context_usage_fn is not None
        ):
            try:
                ratio = float(self._context_usage_fn())
            except (TypeError, ValueError):
                return int(val)
            if ratio > 0.7:
                return min(8, 20)
            if ratio < 0.3:
                return max(3, 1)
        return int(val)

    @property
    def extract_interval_msgs(self) -> int:
        """会话状态快照注入间隔（M58 配置面收敛：AI 经 adjust_strategy 可调，动态优先）."""
        default = getattr(self._settings, "extract_interval_msgs", 20)
        return int(self.get("extract_interval_msgs", default))

    @property
    def retrieve_semantic_top_k(self) -> int:
        """语义检索召回上限（M59 配置面收敛：AI 经 adjust_strategy 可调，动态优先）."""
        default = getattr(self._settings, "retrieve_semantic_top_k", 20)
        return int(self.get("retrieve_semantic_top_k", default))

    # ── task_quality 六路径开关（D3 定案：动态参数，adjust_strategy 即时调整）──
    @property
    def precheck_enabled(self) -> bool:
        """路径 A 参数预检开关（默认关零回归；动态优先，缺省取 settings 静态值）."""
        default = bool(getattr(self._settings, "precheck_enabled", False))
        return bool(self.get("precheck_enabled", default))

    @property
    def fix_loop_enabled(self) -> bool:
        """路径 I 修复循环开关（默认关零回归；动态优先）."""
        default = bool(getattr(self._settings, "fix_loop_enabled", False))
        return bool(self.get("fix_loop_enabled", default))

    @property
    def reasoning_effort(self) -> str | None:
        """主循环推理档位（EVO-20260923-5342bf75：模型经 adjust_strategy 可调，动态优先）.

        返回 None 表示未显式调整——循环不下发覆盖，client 读取 run 启动时
        latch 的 current_reasoning_effort（会话/启动默认档）。
        与 llm_timeout_s 同构：is_overridden 为真才构成 per-run 覆盖。
        """
        if not self.is_overridden("reasoning_effort"):
            return None
        val = self.get("reasoning_effort")
        return val if isinstance(val, str) else None

    # ── 白名单范围校验（与 strategy_whitelist 一致）──
    def _valid(self, key: str, val: Any) -> bool:
        # EVO-20260923-5342bf75: 字符串枚举档位（reasoning_effort: low/medium/high/max）
        if key == "reasoning_effort":
            return val in ("low", "medium", "high", "max")
        ranges = {
            "max_iterations": (5, HARD_CAP_MAX_ITERATIONS),
            "timeout_s": (5, 600),
            "history_budget": (1000, 200000),  # EVO-20260818: 收敛上限 1M→200K（spec §5.1.1-2）
            "memory_top_k": (1, 50),
            "extract_interval_msgs": (5, 200),
            "retrieve_semantic_top_k": (1, 100),
            "precheck_enabled": (0, 1),
            "fix_loop_enabled": (0, 1),
        }
        r = ranges.get(key)
        if r is None:
            return False
        # 布尔开关允许 0/1
        if key in ("precheck_enabled", "fix_loop_enabled"):
            return val in (0, 1, True, False)
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            return False
        return r[0] <= val <= r[1]

    # ── 调整记录（adjust_strategy 调用的审计入口）──
    def record_adjust(self, key: str, before: Any, after: Any) -> None:
        """记录一次参数调整（PARAM-05）."""
        self._round_adjust_count += 1
        rec = ParamAdjustRecord(
            ts=system_local_now().isoformat(),
            key=key,
            before=before,
            after=after,
            session_id=self._session_id,
        )
        self._history.append(rec)
        self._persist(rec)

    def record_adjust_multi(self, proposed: dict) -> None:
        """批量记录一次策略调整（adjust_strategy 调用，PARAM-03/05）.

        记录前值→后值并落盘；每 key 计一次频次。
        """
        for key, after in proposed.items():
            before = self._strategy.get(key)
            self._round_adjust_count += 1
            rec = ParamAdjustRecord(
                ts=system_local_now().isoformat(),
                key=key,
                before=before,
                after=after,
                session_id=self._session_id,
            )
            self._history.append(rec)
            self._persist(rec)

    def can_adjust(self) -> bool:
        """本 run 内调整次数预算判定（PARAM-03）."""
        return self._round_adjust_count < self._max_adjust_per_round

    def adjust_count(self) -> int:
        return self._round_adjust_count

    def reset_round(self) -> None:
        """每轮循环重置频次计数."""
        self._round_adjust_count = 0

    def current(self) -> dict:
        """当前生效值快照（前值/后值对比、审计用；M57-M59 增策略参数）."""
        return {
            "max_iterations": self.max_iterations,
            # UI-13 只读投影（L01.1/L02.3）：值与来源成对给出，投影侧不重算判定。
            # None 只来自确证 historical_default（普通任务不设固定总轮次硬停），
            # 既不是 unknown，也不是超大整数；其余来源给出有限 int。
            "round_budget_source": self.round_budget_source,
            "timeout_s": self.llm_timeout_s,
            "history_budget": self.history_max_chars,
            "memory_top_k": self.memory_top_k,
            "extract_interval_msgs": self.extract_interval_msgs,
            "retrieve_semantic_top_k": self.retrieve_semantic_top_k,
            "reasoning_effort": self.reasoning_effort,
        }

    def reset(self, key: str | None = None) -> dict:
        """参数回滚（PARAM-06）: 恢复默认值（删除动态值），返回回滚后快照."""
        if key is not None:
            self._strategy.pop(key, None)
        else:
            self._strategy.clear()
        return self.current()

    # ── 持久化（审计可检索，DFX-MNT-05；M18 AA3: 参数调整不跨进程恢复，重启回默认）──
    def _persist(self, rec: ParamAdjustRecord) -> None:
        if self._persist_path is None:
            return
        try:
            self._persist_path.parent.mkdir(parents=True, exist_ok=True)
            with self._persist_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec.to_dict(), ensure_ascii=False) + "\n")
        except OSError:
            pass  # fail-open

    def load_history(self) -> list[dict]:
        """读取调整历史（可检索）."""
        if self._persist_path is None or not self._persist_path.exists():
            return []
        out: list[dict] = []
        try:
            with self._persist_path.open("r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line:
                        out.append(json.loads(line))
        except (OSError, json.JSONDecodeError) as exc:  # fail-open：读调整历史失败返回已读部分
            logger.warning("读参数调整历史失败（fail-open），返回已读部分: %s", exc)
        return out
