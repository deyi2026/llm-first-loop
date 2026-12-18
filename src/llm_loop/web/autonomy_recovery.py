"""自主授权会话的「run 中途重启」恢复（crash recovery）。

只覆盖一种事实：某代 run 在事件流里**没有 run.end**，且本进程没有该会话的在飞
run、队列里也没有该会话的待派发项——即进程在 run 中途消失。此时既没有可接续的
交接事实（判据会一直停在「原 run 未终态」），也没有任何机制会再启动它。

恢复动作：在用户签发的 Autonomous Mandate 仍然活动时，向同一会话入队**一次**恢复
轮次（按崩溃代次幂等），并消费一次授权额度。恢复轮次是普通新 run（不携带接续
凭据、不重放已结算工具）；未结算的工具执行由既有 journal recover 收口为
``unknown``，模型必须先核对再继续。任何不确定一律不动作。
"""

from __future__ import annotations

import logging
import time
from datetime import datetime
from typing import Any

logger = logging.getLogger(__name__)

RECOVERY_ORIGIN = "autonomy_recovery"
RECOVERY_MESSAGE = (
    "[自主恢复] 上一轮在进程重启中中断（未落 run 终态）。本 run 由用户签发的有界"
    "自主授权自动启动；可能有未结算的工具执行（回执标记 unknown），先核对当前状态"
    "再继续，不得盲目重放已执行的操作；不要停下来询问用户常规决策。"
)
DEFAULT_GRACE_S = 180.0


def _event_epoch(event: Any) -> float:
    raw = str(getattr(event, "ts", "") or "")
    if not raw:
        return 0.0
    try:
        return datetime.fromisoformat(raw).timestamp()
    except ValueError:
        return 0.0


def crashed_run_identity(
    event_store: Any, session_id: str, *, now: float, grace_s: float = DEFAULT_GRACE_S
) -> str:
    """最近一次 run 是否「未落 run.end 且已静默超过 grace」；是则返回其身份。

    身份两种：``gen:<run_generation>``（有代次事件但无 run.end）或
    ``ingress:<queue_id>``（队列派发的用户消息已落盘、之后无 run.end——进程在
    首个 provider 调用前就消失）。已终态或仍在 grace 窗口内一律返回 ""。
    """

    if event_store is None or not bool(getattr(event_store, "enabled", False)):
        return ""
    try:
        if not bool(event_store.exists(session_id)):
            return ""
        events = list(event_store.read(session_id) or [])
    except Exception:  # noqa: BLE001 — 事实不可读即不动作
        return ""
    last_end_pos = -1
    for pos, event in enumerate(events):
        if str(getattr(event, "type", "")) == "run.end":
            last_end_pos = pos
    tail = events[last_end_pos + 1 :]
    if not tail:
        return ""
    last_generation = ""
    generation_ended = False
    last_ingress = ""
    last_ts = 0.0
    for event in tail:
        payload = getattr(event, "payload", None) or {}
        if not isinstance(payload, dict):
            continue
        last_ts = _event_epoch(event) or last_ts
        generation = str(payload.get("run_generation") or "")
        if generation:
            if generation != last_generation:
                last_generation = generation
                generation_ended = False
            if str(getattr(event, "type", "")) == "run.end":
                generation_ended = True
        if str(getattr(event, "type", "")) == "message.appended":
            metadata = payload.get("metadata")
            queue_id = ""
            if isinstance(metadata, dict):
                queue_id = str(metadata.get("human_turn_queue_id") or "")
            if str(payload.get("role") or "") == "user" and queue_id:
                last_ingress = queue_id
    identity = ""
    if last_generation and not generation_ended:
        identity = f"gen:{last_generation}"
    elif last_ingress:
        identity = f"ingress:{last_ingress}"
    if not identity:
        return ""
    if not last_ts or now - last_ts < grace_s:
        return ""  # 正常等待窗口内：可能只是慢，不是崩溃
    return identity


def crashed_generation(
    event_store: Any, session_id: str, *, now: float, grace_s: float = DEFAULT_GRACE_S
) -> str:
    """兼容旧名：仅返回代次型身份（无代次事件时为空）。"""

    identity = crashed_run_identity(event_store, session_id, now=now, grace_s=grace_s)
    return identity[4:] if identity.startswith("gen:") else ""


def settle_autonomy_crash_recovery(
    queue: Any,
    *,
    engine: Any,
    audit_dir: Any,
    now: float | None = None,
    grace_s: float = DEFAULT_GRACE_S,
) -> list[dict[str, Any]]:
    """对每个活动授权会话判定并（必要时）入队一次恢复轮次；返回已入队回执。"""

    from pathlib import Path

    from llm_loop.core.autonomy_mandate import AutonomyMandateStore

    ts = float(now if now is not None else time.time())
    out: list[dict[str, Any]] = []
    try:
        store = AutonomyMandateStore(Path(audit_dir))
        mandates = store.list_active(now=ts)
    except Exception:  # noqa: BLE001 — 授权账本不可读即不动作
        logger.warning("autonomy crash recovery: mandate ledger unreadable", exc_info=True)
        return out
    event_store = getattr(engine, "_event_store", None)
    runner = getattr(engine, "runner", None)
    for record in mandates:
        session_id = str(record.get("session_id") or "")
        mandate_id = str(record.get("mandate_id") or "")
        if not session_id or not mandate_id:
            continue
        try:
            if runner is not None and (
                runner.is_running(session_id) or runner.is_sync_active(session_id)
            ):
                continue
        except Exception:  # noqa: BLE001 — 活性探针失败即不动作
            continue
        # 跨进程正式活性真值：整 run 租约空闲才可能判定崩溃。
        try:
            from llm_loop.core.session import SessionMutationBusyError

            with engine.session.management_lease(session_id):
                pass
        except SessionMutationBusyError:
            continue  # 另一进程仍有在飞 run：正常等待
        except Exception:  # noqa: BLE001 — 租约不确定即不动作
            continue
        try:
            open_items = [
                item
                for item in queue.snapshot_items()
                if str(item.get("session_id") or "") == session_id
                and str(item.get("status") or "")
                in {"queued", "handoff_pending", "interject_pending"}
            ]
        except Exception:  # noqa: BLE001
            continue
        if open_items:
            continue  # 正常排队/待判据项在走既有管线
        identity = crashed_run_identity(event_store, session_id, now=ts, grace_s=grace_s)
        if not identity:
            continue
        from llm_loop.web.autonomy_runtime import decide

        try:
            if decide(Path(audit_dir), queue, record).state != "active":
                continue
        except Exception:  # noqa: BLE001 — unknown ownership or waits must not revive a run
            logger.warning("autonomy recovery decision unavailable", exc_info=True)
            continue
        generation = identity
        operation_id = f"autonomy-crash:{identity}"
        try:
            # 崩溃已证明：先让 stale claimed 项退出 FIFO 队首（不重放），再入队恢复轮次。
            queue.settle_crashed_claims(session_id, now=ts)
            store.consume_run(mandate_id, handoff_key=operation_id, now=ts)
            outcome = queue.enqueue_once(
                session_id,
                RECOVERY_MESSAGE,
                origin=RECOVERY_ORIGIN,
                origin_operation_id=operation_id,
            )
        except Exception:  # noqa: BLE001 — 入队/消费失败即不宣称恢复
            logger.warning("autonomy crash recovery enqueue failed: sid=%s", session_id[:8])
            continue
        item = outcome.get("item") if isinstance(outcome, dict) else None
        out.append(
            {
                "session_id": session_id,
                "mandate_id": mandate_id,
                "generation": generation,
                "queue_id": (item or {}).get("queue_id") if isinstance(item, dict) else None,
                "duplicate": bool(outcome.get("duplicate")) if isinstance(outcome, dict) else False,
            }
        )
    return out
