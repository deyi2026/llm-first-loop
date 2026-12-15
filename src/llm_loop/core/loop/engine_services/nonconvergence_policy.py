"""非收敛机械信号的默认处置策略（Owner 裁决 2026-12-15）.

默认疑似观察：机械非收敛信号**不**直接终态终止；本 run 至多一次有界恢复请求；
再触发即带证据终止。不新增机械截断、不放宽任何既有护栏、不注入任何提示。

纯函数：只读"本 run 是否已用过恢复预算"这一机械事实，不解释任务语义。
"""

from __future__ import annotations

from dataclasses import dataclass

RECOVERY_REQUEST_BUDGET = 1

EVENT_SUSPECTED = "llm.nonconvergence_suspected"
EVENT_TERMINAL = "llm.nonconvergence_fuse"


@dataclass(frozen=True)
class NonconvergenceDecision:
    """一次非收敛触发的处置决定（机械事实 → 处置，不含语义判断）。"""

    suspected: bool
    terminal: bool
    continuation: bool
    event: str
    reason: str
    recovery_requests_allowed: int
    recovery_requests_remaining: int


def decide_nonconvergence(*, recovery_used: bool) -> NonconvergenceDecision:
    """首次触发 = 疑似观察（不中断本请求，保留一次有界恢复）；
    再触发 = 走**既有** durable 自动接续（不终止任务、不宣称完成）。"""

    if recovery_used:
        return NonconvergenceDecision(
            suspected=False,
            terminal=False,
            continuation=True,
            event=EVENT_TERMINAL,
            reason="recovery_budget_exhausted_continue_durable",
            recovery_requests_allowed=RECOVERY_REQUEST_BUDGET,
            recovery_requests_remaining=0,
        )
    return NonconvergenceDecision(
        suspected=True,
        terminal=False,
        continuation=False,
        event=EVENT_SUSPECTED,
        reason="suspected_observation",
        recovery_requests_allowed=RECOVERY_REQUEST_BUDGET,
        recovery_requests_remaining=RECOVERY_REQUEST_BUDGET,
    )
