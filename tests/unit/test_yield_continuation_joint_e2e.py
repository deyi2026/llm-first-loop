"""V12-B5 真实组合端到端：D 真实引擎（含 run.yield_handoff/attach）+ B 真实 Web 队列/兜底派发/runner。

组合树建在 tmp（D 的 src 全量 + B 的真实 web 文件 + B 新增 core/continuation_claim.py），
D 的 worktree 与 lane 不被写入。用真实 BackgroundRunner 跑真实 run：让出 → B 建立接续项
→ 提升 → server-fallback 领取 → 派发瞬间签发凭据 → 引擎 attach（预算真实扣除）→ 终态。
不是 mock 固定提示：消息、凭据、预算与事件全部来自真实执行链。

D 树不在场时如实 skip（不以替身冒充）。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

_B_WORKTREE = Path(__file__).resolve().parents[2]
_REPO = _B_WORKTREE.parents[1]
_D_WORKTREE = Path(
    os.environ.get("LFL_D_WORKTREE", str(_REPO / ".worktrees" / "longrun-l01-l02-20261204"))
)
_B_WEB_FILES = (
    # routes.py 直接 import .attachment_admission（main 153 附件准入）；组合树必须
    # 带上，否则在 D 的旧 src 上 import 期 ModuleNotFoundError。
    "attachment_admission.py",
    # routes.py 从 .attachments 导入 AttachmentTooLargeError：web 版从
    # memory.attachments 重导出，D 树旧版没有该异常类，必须一并覆盖。
    "attachments.py",
    "human_turn_queue.py",
    "overload_handoff.py",
    "queue_recovery.py",
    "routes.py",
    "schemas.py",
    "__init__.py",
    "yield_continuation.py",
    "autonomy_recovery.py",
    "autonomy_runtime.py",
    "autonomy_decision.py",
)
# web/attachments.py 重导出的 AttachmentTooLargeError 定义在 memory/attachments.py
# （B 侧新增）；只覆盖 web 会在 import 期 ImportError，故同树带上 B 的 memory 版本。
_B_MEMORY_FILES = ("attachments.py",)
# B 的 web 队列层现在依赖 B 新增的 autonomy 模块（queue_recovery 懒加载
# llm_loop.web.autonomy_runtime / llm_loop.web.autonomy_recovery，后者又依赖
# llm_loop.core.autonomy_mandate → llm_loop.core.autonomy_ledger）。组合树必须带上这些
# B 侧依赖，否则在 D 的旧 src 上会在运行期 ModuleNotFoundError。
_B_CORE_FILES: tuple[str, ...] = ("autonomy_mandate.py", "autonomy_ledger.py")
# routes.py 现从 llm_loop.core.loop.runner 导入 WorkspaceAdmissionBusyError（B 侧新增：
# epoch-bound workspace 准入等锁超时不再冒充 session_busy）；组合树若只覆盖 B 的 web
# 文件，D 的旧 runner 没有该符号 → import 期 ImportError，故同树带上 B 的
# core/loop/runner.py。
_B_CORE_LOOP_FILES: tuple[str, ...] = ("runner.py",)

_INNER = r'''
import hashlib
import json
import secrets
import sys
import time
from pathlib import Path

BASE = Path(sys.argv[1])

from llm_loop.config import Settings
from llm_loop.core.loop.engine import LoopEngine
from llm_loop.core.loop.runner import BackgroundRunner
from llm_loop.core.message import ToolCall, ToolResult, ToolResultStatus
from llm_loop.core.session import SessionStore
from llm_loop.event_log.store import EventStore
from llm_loop.llm.client import LLMResponse
from llm_loop.tools.registry import ToolRegistry
from llm_loop.web import yield_continuation as yc
from llm_loop.web.human_turn_queue import HumanTurnQueue, YIELD_CONTINUATION_ORIGIN
from llm_loop.web.queue_recovery import QueueServerFallback
from llm_loop.core.run_context import current_run_generation

checks = {}
facts = {}


class _Tool:
    name = "progress_probe"
    description = "测试用：记录真实执行"
    parameters = {
        "type": "object",
        "properties": {"step": {"type": "integer"}},
        "required": ["step"],
    }

    def __init__(self):
        self.calls = []

    def execute(self, **kw):
        self.calls.append(dict(kw))
        return ToolResult(
            status=ToolResultStatus.SUCCESS,
            content="fact-%s" % kw.get("step"),
            tool_call_id="",
            tool_name=self.name,
        )


class _LLM:
    """repeat：每轮同一 step（无新证据 → D 侧有界保护在轮边界让出）。

    overload：首调抛**真实** LLMHTTPError（带 client 标注的过载耗尽事实），之后给最终答案
    （让接续 run 能真实到达 completed 终态）。
    """

    def __init__(self, mode="repeat", status_code=529):
        self.model = "fake"
        self.timeout_s = 120.0
        self.max_tokens = None
        self.wire_protocol = "openai"
        self.mode = mode
        self.status_code = status_code
        self.calls = 0

    def _resp(self):
        self.calls += 1
        if self.mode == "overload":
            if self.calls == 1:
                from llm_loop.llm.errors import LLMHTTPError

                exc = LLMHTTPError(
                    "HTTP %d: Overloaded" % self.status_code,
                    status_code=self.status_code,
                    body='{"error":{"type":"overloaded_error"}}',
                    provider="minimax",
                    retry_after_seconds=12.0,
                )
                exc.overload_attempts = 2
                exc.overload_abort_reason = "exhausted"
                exc.overload_exhausted = True
                exc.overload_facts = {
                    "provider": "minimax",
                    "model": "minimax/M4",
                    "wire_protocol": "openai",
                    "physical_attempts": 3,
                    "overload_retries_used": 2,
                    "overload_retry_max": 2,
                    "attempt_cap": 3,
                    "output_seen": False,
                    "output_seen_source": "observed",
                    "output_budget": {
                        "output_budget_tokens": None,
                        "output_budget_source": "model_default",
                        "output_budget_explicit": False,
                        "output_budget_bounded_by": [],
                        "output_budget_notes": [],
                        "output_budget_blocked_reason": None,
                    },
                }
                raise exc
            return LLMResponse(content="接续轮已完成（真实终态）", tool_calls=[], provider="fake")
        step = self.calls if self.mode == "progress" else 1
        return LLMResponse(
            content="",
            tool_calls=[ToolCall(id="c%d" % self.calls, name="progress_probe", arguments={"step": step})],
            provider="fake",
        )

    def chat(self, messages, tools, **kw):
        return self._resp()

    def chat_stream(self, messages, tools, **kw):
        def _gen():
            yield from ()
            return self._resp()

        return _gen()

    def close(self):
        pass


def build(name, *, mode="repeat", max_iterations=40, status_code=529):
    root = BASE / name
    tool = _Tool()
    reg = ToolRegistry()
    reg.register(tool)
    llm = _LLM(mode, status_code=status_code)
    settings = Settings(
        llm_api_key="k",
        llm_base_url="http://t",
        llm_model="m",
        data_dir=str(root / "data"),
        extract_enabled=False,
        summary_mode="off",
        max_iterations=max_iterations,
    )
    engine = LoopEngine(
        llm_client=llm,
        registry=reg,
        memory=None,
        session=SessionStore(root / "sessions"),
        settings=settings,
        episode_store=None,
    )
    engine._event_store = EventStore(root / "events")
    engine.runner = BackgroundRunner(engine)
    hq = HumanTurnQueue(root / "queue")
    fb = QueueServerFallback(engine, hq, min_age_s=0.0)
    sid = engine.session.create()
    return engine, hq, fb, sid, tool, llm, root


def wait_idle(engine, sid, timeout=90.0):
    time.sleep(0.3)
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if not engine.runner.is_running(sid) and not engine.runner.is_sync_active(sid):
                return True
        except Exception:
            pass
        time.sleep(0.05)
    return False


def events(engine, sid, etype):
    return [
        e
        for e in (engine._event_store.read(sid) or [])
        if str(getattr(e, "type", "")) == etype
    ]


# ── A) 快乐路径：让出 → 建立 → 提升 → 领取 → 签发凭据 → attach（预算真实扣除）──
engine, hq, fb, sid, tool, llm, root = build("happy")
hq.enqueue(sid, "原始任务")
checks["run1_started_by_server_fallback"] = fb.tick_once() == 1
wait_idle(engine, sid)
handoffs = events(engine, sid, "run.yield_handoff")
checks["run1_wrote_one_yield_handoff"] = len(handoffs) == 1
checks["no_continuation_before_claim"] = events(engine, sid, "run.yield_continuation") == []
used = int(handoffs[0].payload["rounds_completed"])
limit = int(handoffs[0].payload["round_budget"]["max_iterations"])
checks["run1_left_budget"] = used < limit
facts["run1"] = {"used": used, "limit": limit, "reasons": handoffs[0].payload["reason_codes"]}

checks["continuation_dispatched_by_server_fallback"] = fb.tick_once() == 1
wait_idle(engine, sid)
conts = events(engine, sid, "run.yield_continuation")
checks["attach_happened_once"] = len(conts) == 1
cp = conts[0].payload if conts else {}
checks["attach_bound_to_handoff_seq"] = bool(conts) and cp.get("handoff_seq") == int(handoffs[0].seq)
checks["effective_budget_is_original_minus_used"] = cp.get("effective_round_budget") == limit - used
checks["budget_reset_not_allowed"] = cp.get("budget_reset_allowed") is False
checks["resumes_unfinished_only"] = cp.get("resumes_unfinished_only") is True
checks["claim_issuer_is_server_queue"] = cp.get("claim_issuer") == "human_turn_queue"
checks["issuance_fact_durable"] = len(events(engine, sid, "run.yield_claim_issued")) == 1
checks["no_revocation_on_success"] = events(engine, sid, "run.yield_claim_revoked") == []
items = hq.continuation_items()
checks["exactly_one_continuation_item"] = len(items) == 1
checks["continuation_item_terminal"] = bool(items) and items[0]["status"] in ("completed", "failed")
checks["continuation_message_is_not_original"] = bool(items) and items[0]["message"] == yc.CONTINUATION_MESSAGE
checks["continuation_not_claimed_by_browser"] = bool(items) and items[0].get("claimed_by") == "server-fallback"

# 第三次 tick：同一 handoff 不得被重复接续（首写者权威 + 账本幂等）。
fb.tick_once()
wait_idle(engine, sid)
same = [
    e
    for e in events(engine, sid, "run.yield_continuation")
    if e.payload.get("handoff_seq") == int(handoffs[0].seq)
]
checks["no_duplicate_attach_for_same_handoff"] = len(same) == 1
bound_items = [
    it
    for it in hq.continuation_items()
    if int((it.get("handoff") or {}).get("handoff_seq") or 0) == int(handoffs[0].seq)
]
checks["no_duplicate_item_for_same_handoff"] = len(bound_items) == 1

# ── B) 普通用户新消息不消费旧 handoff；被新输入取代 → 终态 HOLD，不启动 run ──
engine2, hq2, fb2, sid2, _t2, _l2, _r2 = build("normal-message")
hq2.enqueue(sid2, "原始任务")
fb2.tick_once()
wait_idle(engine2, sid2)
h2 = events(engine2, sid2, "run.yield_handoff")
checks["b_run1_handoff"] = len(h2) == 1
hq2.enqueue(sid2, "用户新消息")
fb2.tick_once()  # 记录接续项 + 派发队首（普通消息）
wait_idle(engine2, sid2)
checks["b_normal_message_did_not_attach"] = events(engine2, sid2, "run.yield_continuation") == []
fb2.tick_once()  # 接续项到期：判据应因新人类输入而终态 HOLD，且不启动 run
wait_idle(engine2, sid2)
b_items = hq2.continuation_items()
# 旧 handoff 的接续项必须终态 HOLD：被新的人类输入取代（新 run 产生更新的 handoff →
# handoff_changed）或直接 superseded；两种都是「不自动接续旧 handoff」。
checks["b_continuation_held_final"] = any(
    it.get("handoff_hold_final") is True
    and it.get("hold_reason") in {yc.RC_HANDOFF_CHANGED, yc.RC_SUPERSEDED_BY_INGRESS}
    for it in b_items
)
checks["b_old_handoff_never_attached"] = not any(
    e.payload.get("handoff_seq") == int(h2[0].seq)
    for e in events(engine2, sid2, "run.yield_continuation")
)
checks["b_no_attach_after_supersede"] = events(engine2, sid2, "run.yield_continuation") == []
facts["b_items"] = [
    {
        k: it.get(k)
        for k in ("queue_id", "status", "hold_reason", "handoff_hold_final", "claimed_by", "handoff_start_attempts", "recheck_at")
    }
    for it in hq2.continuation_items()
]
facts["b_event_types"] = sorted({str(getattr(e, "type", "")) for e in (engine2._event_store.read(sid2) or [])})
facts["b_handoff_seq"] = int(h2[0].seq) if h2 else None

# ── C) 取消/撤销：撤销后不派发、不签发凭据、不启动 run ─────────────────────
engine3, hq3, fb3, sid3, _t3, _l3, _r3 = build("cancel")
hq3.enqueue(sid3, "原始任务")
fb3.tick_once()
wait_idle(engine3, sid3)
rec = yc.record_yield_continuation(hq3, session_id=sid3, event_store=engine3._event_store, now=time.time())
checks["c_recorded"] = rec.get("recorded") is True
yc.promote_due_continuations(hq3, event_store=engine3._event_store, now=time.time())
cancelled = hq3.cancel_with_item(sid3, rec["queue_id"], cancelled_by="user")
checks["c_cancelled"] = cancelled is not None and cancelled["status"] == "cancelled"
fb3.tick_once()
wait_idle(engine3, sid3)
checks["c_no_attach_after_cancel"] = events(engine3, sid3, "run.yield_continuation") == []
issued = yc.continuation_claim_for_item(
    cancelled, engine=engine3, cancel_probe=lambda: "", expected_ingress_channel="web"
)
checks["c_no_claim_for_cancelled_item"] = issued["ok"] is False

# ── D) 跨进程重启：durable 账本 + 撤销事实跨重启有效；重新派发重新签发 ──────
engine4, hq4, fb4, sid4, _t4, _l4, root4 = build("restart")
hq4.enqueue(sid4, "原始任务")
fb4.tick_once()
wait_idle(engine4, sid4)
rec4 = yc.record_yield_continuation(hq4, session_id=sid4, event_store=engine4._event_store, now=time.time())
yc.promote_due_continuations(hq4, event_store=engine4._event_store, now=time.time())
claimed4 = hq4.dispatch_claim(sid4, claimed_by="server-fallback")
checks["d_claimed_before_restart"] = claimed4 is not None
issued4 = yc.continuation_claim_for_item(
    claimed4, engine=engine4, cancel_probe=lambda: "", expected_ingress_channel="web"
)
checks["d_claim_issued_before_restart"] = issued4.get("ok") is True
revoked4 = yc.revoke_continuation_claim_for_item(
    claimed4, engine=engine4, claim_id=issued4["claim"]["claim_id"], reason="test_revoke"
)
checks["d_revocation_durable"] = revoked4.get("revoked") is True
hq4.release(sid4, claimed4["queue_id"])
# 模拟进程重启：全新账本实例 + 全新兜底实例（durable 事实不变）。
hq4b = HumanTurnQueue(root4 / "queue")
fb4b = QueueServerFallback(engine4, hq4b, min_age_s=0.0)
checks["d_item_survived_restart"] = len(hq4b.continuation_items()) == 1
_tok = current_run_generation.set("gen-revoke-probe")
try:
    out4 = engine4._attach_pending_yield(
        sid4,
        claim=issued4["claim"],
        dispatch_model=None,
        current_operation_id=claimed4["queue_id"],
        claim_source="user_metadata",
    )
finally:
    current_run_generation.reset(_tok)
checks["d_revoked_claim_refused_after_restart"] = (
    out4.get("attached") is False and "revoked" in str(out4.get("reason") or "")
)
checks["d_dispatch_after_restart"] = fb4b.tick_once() == 1
wait_idle(engine4, sid4)
checks["d_attach_after_restart"] = len(events(engine4, sid4, "run.yield_continuation")) == 1

# ── E) 伪造凭据：无 durable 签发事实 → 引擎拒绝；携带伪造凭据的 run 不得执行 ──
engine5, hq5, fb5, sid5, _t5, _l5, _r5 = build("forged")
hq5.enqueue(sid5, "原始任务")
fb5.tick_once()
wait_idle(engine5, sid5)
_h5 = events(engine5, sid5, "run.yield_handoff")[0]
forged = {
    "schema": "run.yield_continuation_claim/v2",
    "claim_id": "forged-1",
    "session_id": sid5,
    "handoff_seq": int(_h5.seq),
    "handoff_idempotency_key": _h5.payload["continuation"]["idempotency_key"],
    "issuer": "human_turn_queue",
    "operation_id": "q_forged",
    "ingress_channel": "web",
    "origin_run_generation": _h5.payload["origin_run_generation"],
    "issued_at": time.time(),
    "expires_at": time.time() + 900,
}
_tok5 = current_run_generation.set("gen-forged-probe")
try:
    out5 = engine5._attach_pending_yield(
        sid5,
        claim=forged,
        dispatch_model=None,
        current_operation_id="q_forged",
        claim_source="user_metadata",
    )
finally:
    current_run_generation.reset(_tok5)
checks["e_forged_claim_refused"] = (
    out5.get("attached") is False and out5.get("reason") == "continuation_claim_not_issued"
)
raised = False
try:
    from llm_loop.core.trace_leak.ingress_token import issue_ingress

    _it = engine5._run_stream_inner(
        sid5,
        "伪造凭据测试",
        ingress=issue_ingress("web"),
        user_metadata={"human_turn_queue_id": "q_forged", "yield_continuation_claim": forged},
    )
    next(_it)
except Exception as exc:  # noqa: BLE001 — 期望 YieldContinuationRefused
    raised = type(exc).__name__ in {"YieldContinuationRefused", "YieldContinuationRefusedError"}
checks["e_forged_claim_run_not_executed"] = raised
normal_item = hq5.enqueue(sid5, "普通消息")
normal_claimed = hq5.dispatch_claim(sid5, claimed_by="web")
checks["e_normal_item_claimed"] = normal_claimed is not None
refused = yc.continuation_claim_for_item(
    normal_claimed, engine=engine5, cancel_probe=lambda: "", expected_ingress_channel="web"
)
checks["e_no_claim_for_normal_item"] = refused["ok"] is False and refused["reason_code"] == yc.RC_CLAIM_ORIGIN
checks["e_no_issuance_fact_for_normal_item"] = events(engine5, sid5, "run.yield_claim_issued") == []

# ── F) 预算耗尽：不得靠新 run 刷新 → 不建立接续项、不启动 run ───────────────
engine6, hq6, fb6, sid6, _t6, _l6, _r6 = build("exhausted", mode="progress", max_iterations=6)
hq6.enqueue(sid6, "原始任务")
fb6.tick_once()
wait_idle(engine6, sid6)
h6 = events(engine6, sid6, "run.yield_handoff")
checks["f_handoff_written"] = len(h6) == 1
rec6 = yc.record_yield_continuation(hq6, session_id=sid6, event_store=engine6._event_store, now=time.time())
checks["f_refused_budget_exhausted"] = (
    rec6.get("recorded") is False and rec6.get("reason_code") == yc.RC_ROUND_BUDGET_EXHAUSTED
)
checks["f_no_item"] = hq6.continuation_items() == []
fb6.tick_once()
wait_idle(engine6, sid6)
checks["f_no_attach"] = events(engine6, sid6, "run.yield_continuation") == []

# ── G) 过载 429/503/529：真实 run 过载耗尽 → 旧过载账本条目只观测/绑定，唯一可派发项=接续项 ──
from llm_loop.web import overload_handoff as oh
from llm_loop.web.human_turn_queue import OVERLOAD_HANDOFF_ORIGIN

for status_code in (429, 503, 529):
    eng, hq_o, fb_o, sid_o, _t, _l, _r = build(
        "overload-%d" % status_code, mode="overload", status_code=status_code
    )
    oh.bind_overload_handoff_queue(eng, hq_o)
    hq_o.enqueue(sid_o, "原始任务")
    fb_o.tick_once()  # 派发原任务（普通轮次）
    wait_idle(eng, sid_o)
    tag = "overload_%d" % status_code
    exhausted = events(eng, sid_o, "overload.exhausted")
    checks[tag + "_authoritative_fact"] = len(exhausted) == 1
    handoffs_o = events(eng, sid_o, "run.yield_handoff")
    checks[tag + "_one_yield_handoff"] = len(handoffs_o) == 1
    payload_o = handoffs_o[0].payload if handoffs_o else {}
    checks[tag + "_handoff_reason_overload"] = payload_o.get("reason_codes") == ["overload_exhausted"]
    checks[tag + "_handoff_overload_facts_known"] = (
        (payload_o.get("overload") or {}).get("status") == "known"
        and (payload_o.get("overload") or {}).get("auto_recoverable") is True
    )
    # 过载旧账本条目：只观测 + 绑定权威 handoff，永不派发。
    overload_items = [
        it for it in hq_o.snapshot_items() if it.get("origin") == OVERLOAD_HANDOFF_ORIGIN
    ]
    checks[tag + "_legacy_entry_recorded"] = len(overload_items) == 1
    checks[tag + "_continuation_dispatched"] = fb_o.tick_once() == 1
    wait_idle(eng, sid_o)
    observed = [
        it for it in hq_o.snapshot_items() if it.get("origin") == OVERLOAD_HANDOFF_ORIGIN
    ]
    checks[tag + "_legacy_entry_observation_only"] = bool(observed) and all(
        it.get("handoff_observation_only") is True for it in observed
    )
    checks[tag + "_legacy_entry_bound"] = bool(observed) and all(
        it.get("handoff_bound_seq") == int(handoffs_o[0].seq) for it in observed
    ) if handoffs_o else False
    checks[tag + "_legacy_entry_never_claimed"] = bool(observed) and all(
        not it.get("claimed_by") and int(it.get("handoff_start_attempts") or 0) == 0
        for it in observed
    )
    checks[tag + "_legacy_entry_not_dispatchable"] = hq_o.dispatchable_overload_handoffs(sid_o) == []
    conts_o = events(eng, sid_o, "run.yield_continuation")
    checks[tag + "_attach_once"] = len(conts_o) == 1
    cp_o = conts_o[0].payload if conts_o else {}
    checks[tag + "_overload_facts_reverified"] = bool((cp_o.get("overload") or {}).get("reverified"))
    checks[tag + "_claim_issuer_server_queue"] = cp_o.get("claim_issuer") == "human_turn_queue"
    checks[tag + "_issuance_fact_once"] = len(events(eng, sid_o, "run.yield_claim_issued")) == 1
    checks[tag + "_budget_not_reset"] = cp_o.get("budget_reset_allowed") is False
    cont_items = hq_o.continuation_items()
    checks[tag + "_single_dispatchable_item"] = len(cont_items) == 1
    checks[tag + "_continuation_real_terminal"] = bool(cont_items) and cont_items[0]["status"] in (
        "completed",
        "failed",
    )
    checks[tag + "_continuation_run_completed"] = any(
        str(getattr(e, "payload", {}).get("reason") or "") == "completed"
        for e in events(eng, sid_o, "run.end")
    )
    facts[tag] = {
        "effective_round_budget": cp_o.get("effective_round_budget"),
        "budget_resolution": cp_o.get("budget_resolution"),
        "legacy_bound_seq": observed[0].get("handoff_bound_seq") if observed else None,
    }

# ── H) 直接入口（无 queue_id）：观察项绑定/过期 + 唯一可派发项=接续项 ──────────
eng_d, hq_d, fb_d, sid_d, _t, _l, _r = build("direct", mode="overload", status_code=529)
from llm_loop.core.trace_leak.ingress_token import issue_ingress

obs = oh.observe_direct_turn(hq_d, session_id=sid_d, event_store=eng_d._event_store)
checks["direct_observed"] = obs.get("observed") is True
# 真实直接发送路径：经 BackgroundRunner 起 run（无 queue_id、无 user_metadata、无凭据），
# 与 /chat/stream 直发同构（runner 负责设置 run generation）。
eng_d.runner.start(sid_d, "直接发送的原始任务", ingress=issue_ingress("web"))
wait_idle(eng_d, sid_d)
handoffs_d = events(eng_d, sid_d, "run.yield_handoff")
checks["direct_yield_handoff"] = len(handoffs_d) == 1
checks["direct_no_legacy_overload_item"] = not [
    it for it in hq_d.snapshot_items() if it.get("origin") == OVERLOAD_HANDOFF_ORIGIN
]
checks["direct_continuation_dispatched"] = fb_d.tick_once() == 1
wait_idle(eng_d, sid_d)
checks["direct_attach_once"] = len(events(eng_d, sid_d, "run.yield_continuation")) == 1
obs_items = [
    it for it in hq_d.snapshot_items() if it.get("origin") == "overload_direct_observation"
]
checks["direct_observation_expired_bound"] = bool(obs_items) and all(
    it.get("status") == "expired" for it in obs_items
)
checks["direct_single_continuation_item"] = len(hq_d.continuation_items()) == 1

print("E2E_RECEIPT " + json.dumps({"checks": checks, "facts": facts}, ensure_ascii=False))
'''


def test_yield_continuation_joint_e2e(tmp_path):
    d_src = _D_WORKTREE / "src" / "llm_loop"
    if not (d_src / "core" / "loop" / "engine.py").is_file() or not (
        d_src / "core" / "loop" / "engine_services" / "run_yield_handoff.py"
    ).is_file():
        pytest.skip(f"D 真实源码不在场（{d_src}）：联合端到端不以替身冒充")
    overlay = tmp_path / "src" / "llm_loop"
    shutil.copytree(
        d_src, overlay, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "static")
    )
    for name in _B_WEB_FILES:
        shutil.copy2(_B_WORKTREE / "src" / "llm_loop" / "web" / name, overlay / "web" / name)
    for name in _B_MEMORY_FILES:
        shutil.copy2(_B_WORKTREE / "src" / "llm_loop" / "memory" / name, overlay / "memory" / name)
    for name in _B_CORE_FILES:
        shutil.copy2(_B_WORKTREE / "src" / "llm_loop" / "core" / name, overlay / "core" / name)
    for name in _B_CORE_LOOP_FILES:
        shutil.copy2(
            _B_WORKTREE / "src" / "llm_loop" / "core" / "loop" / name,
            overlay / "core" / "loop" / name,
        )
    inner = tmp_path / "inner_e2e.py"
    inner.write_text(_INNER, encoding="utf-8")
    env = dict(os.environ)
    env["PYTHONPATH"] = str(tmp_path / "src")
    env.pop("PYTHONHASHSEED", None)
    proc = subprocess.run(
        [sys.executable, str(inner), str(tmp_path / "base")],
        cwd=str(tmp_path),
        env=env,
        capture_output=True,
        text=True,
        timeout=900,
    )
    assert proc.returncode == 0, f"stdout={proc.stdout[-6000:]}\nstderr={proc.stderr[-6000:]}"
    line = next((row for row in proc.stdout.splitlines() if row.startswith("E2E_RECEIPT ")), "")
    assert line, proc.stdout[-6000:] + proc.stderr[-3000:]
    receipt = json.loads(line.split("E2E_RECEIPT ", 1)[1])
    checks = receipt["checks"]
    failed = {k: v for k, v in checks.items() if v is not True}
    print("E2E_FACTS " + json.dumps(receipt["facts"], ensure_ascii=False))
    assert not failed, failed
    assert len(checks) >= 90, checks
    print("E2E_FACTS " + json.dumps(receipt["facts"], ensure_ascii=False))
