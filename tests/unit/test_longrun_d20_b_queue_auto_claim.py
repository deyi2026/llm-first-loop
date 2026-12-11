"""V12-D-05（D20）：B 侧**真实队列自动领取**验收（组合树；本 Lane 缺 B 模块即显式 skip）.

验收口径（V12-D-05 派工第 3 项）：
- 部分输出（stream_error_partial）与零已投递（stream_error_zero_delivered）两种场景，都必须
  由 **B 侧真实队列**自动领取（``record_yield_continuation`` → ``promote_due_continuations``
  → ``dispatch_claim(server-fallback)`` → ``continuation_claim_for_item`` 签发 D 侧凭据 →
  锚定账本 → 新 generation run），**不是**只写 handoff、**不是**测试里手工调
  ``issue_continuation_claim``。
- 真实队列从异常 → 新 generation → 完成任务；已结算工具**不重复执行**。
- 跨进程重启（新 EventStore + 新 HumanTurnQueue + 新 engine，同一 durable 目录）后：
  同一 handoff 不得二次领取/二次签发（单一领取）。
- 过载旧账本条目只作观测（``bind_overload_observations``），绝不产生第二个可派发项。

本文件在 D Lane 单独运行时**显式 skip**（``llm_loop.web.yield_continuation`` 不在本 Lane）；
组合树（D + B 队列模块）运行即为真实验收。
"""

from __future__ import annotations

import json
import time

import pytest

from llm_loop.config import Settings
from llm_loop.core.loop.engine import LoopEngine
from llm_loop.core.loop.engine_services import overload_exhausted_fact as oef
from llm_loop.core.loop.engine_services import run_yield_handoff as yield_mod
from llm_loop.core.message import ToolCall, ToolResult, ToolResultStatus
from llm_loop.event_log.store import EventStore
from llm_loop.llm import client as client_mod
from llm_loop.llm.client import LLMResponse
from llm_loop.llm.errors import LLMStreamProviderError
from llm_loop.memory.episode import EpisodeStore

b_yield = pytest.importorskip(
    "llm_loop.web.yield_continuation",
    reason="B 侧接续账本模块不在本 Lane（组合树验收：D + B 队列模块）",
)
from llm_loop.web.human_turn_queue import (  # noqa: E402,I001 — importorskip 之后
    OVERLOAD_HANDOFF_ORIGIN,
    YIELD_CONTINUATION_ORIGIN,
    HumanTurnQueue,
)
from llm_loop.web.overload_handoff import (  # noqa: E402
    bind_overload_handoff_queue,
    promote_due_handoffs,
)

_PARTIAL = ("已投递正文片段" * 10)[:49]
_REAL_MESSAGE = "unknown error, 722 (1000)"


class _RecordingTool:
    name = "progress_probe"
    description = "测试用：记录真实执行"
    parameters = {
        "type": "object",
        "properties": {"step": {"type": "integer"}},
        "required": ["step"],
    }

    def __init__(self) -> None:
        self.calls: list[dict] = []

    def execute(self, **kwargs) -> ToolResult:
        self.calls.append(dict(kwargs))
        return ToolResult(
            status=ToolResultStatus.SUCCESS,
            content=f"fact-{kwargs.get('step')}",
            tool_call_id="",
            tool_name=self.name,
        )


class _StreamFailure:
    def __init__(self, deltas, error) -> None:
        self.deltas = list(deltas)
        self.error = error


class _ScriptedLLM:
    def __init__(self, script) -> None:
        self.model = "fake"
        self.timeout_s = 120.0
        self.max_tokens = None
        self.wire_protocol = "openai"
        self.reasoning_control = "always_on_effort"
        self.reasoning_efforts = ("low", "medium", "high", "xhigh", "max")
        self.reasoning_default_effort = "max"
        self.reasoning_effort_map = None
        self._script = list(script)
        self.calls = 0

    def effective_reasoning_effort(self):
        from llm_loop.core.run_context import current_reasoning_effort

        requested = (current_reasoning_effort.get() or "").strip().lower()
        if requested and requested in self.reasoning_efforts:
            return requested
        return self.reasoning_default_effort

    def _next(self):
        self.calls += 1
        if self.calls <= len(self._script):
            item = self._script[self.calls - 1]
        else:
            item = LLMResponse(content="完成", tool_calls=[], provider="fake")
        if isinstance(item, BaseException):
            raise item
        return item

    def chat(self, messages, tools, **kwargs):
        return self._next()

    def chat_stream(self, messages, tools, **kwargs):
        def _gen():
            item = self._next()
            if isinstance(item, _StreamFailure):
                yield from item.deltas
                raise item.error
            return item
            yield  # pragma: no cover — 标记为生成器

        return _gen()

    def close(self) -> None:
        pass


def _settings(tmp_path):
    return Settings(
        llm_api_key="k",
        llm_base_url="http://t",
        llm_model="m",
        data_dir=str(tmp_path / "data"),
        extract_enabled=False,
        summary_mode="off",
        max_iterations=8,
    )


def _engine(tmp_path, script, *, store, episode_store, hq=None):
    from llm_loop.core.session import SessionStore
    from llm_loop.tools.registry import ToolRegistry

    tool = _RecordingTool()
    registry = ToolRegistry()
    registry.register(tool)
    llm = _ScriptedLLM(script)
    engine = LoopEngine(
        llm_client=llm,  # type: ignore[arg-type]
        registry=registry,  # type: ignore[arg-type]
        memory=None,  # type: ignore[arg-type]
        session=SessionStore(tmp_path / "sessions"),
        settings=_settings(tmp_path),
        episode_store=episode_store,
    )
    engine._event_store = store
    if hq is not None:
        # 生产同口径：唯一账本与记录器一并绑定（engine 不 import web 账本模块）。
        assert bind_overload_handoff_queue(engine, hq) is True
    return engine, tool, llm


def _complete_declaration(call_id="c1", step=1):
    return LLMResponse(
        content="",
        tool_calls=[ToolCall(id=call_id, name="progress_probe", arguments={"step": step})],
        provider="fake",
    )


def _partial_stream_failure() -> _StreamFailure:
    from llm_loop.llm.client import StreamDelta

    return _StreamFailure(
        deltas=[StreamDelta(text=_PARTIAL)],
        error=LLMStreamProviderError(
            f"SSE 流内错误（HTTP 200 码=未知）: {_REAL_MESSAGE}",
            status_code=200,
            provider_code=None,
            body=json.dumps({"error": {"message": _REAL_MESSAGE}}, ensure_ascii=False),
            provider="minimax",
            partial_content=_PARTIAL,
            prompt_tokens=203,
            completion_tokens=2,
            observed_model="MiniMax-M4",
        ),
    )


def _annotated_zero_delivered_exc() -> LLMStreamProviderError:
    """按生产 client 标注路径构造零已投递流内错误（不手写事实字段）."""

    from llm_loop.llm.client import LLMClient

    budget = LLMClient(
        api_key="k", base_url="https://fake.local/v1", model="MiniMax-M4", provider="minimax"
    )._resolved_output_budget(  # noqa: SLF001 — 生产同源预算事实
        messages=[{"role": "user", "content": "hi"}], tools=[]
    )
    exc = LLMStreamProviderError(
        f"SSE 流内错误（HTTP 200 码=未知）: {_REAL_MESSAGE}",
        status_code=200,
        provider_code=None,
        body=json.dumps({"error": {"message": _REAL_MESSAGE}}, ensure_ascii=False),
        provider="minimax",
        prompt_tokens=203,
        completion_tokens=0,
        observed_model="MiniMax-M4",
    )
    assert client_mod._note_stream_error_exhaustion(
        exc,
        provider="minimax",
        model_id="MiniMax-M4",
        wire_protocol="openai",
        physical_attempts=2,
        retries_used=1,
        retry_max=1,
        attempt_cap=3,
        output_budget=budget,
        output_seen=False,
        abort_reason="stream_error_retries_exhausted",
    )
    return exc


def _b_tick(hq, store, engine, sid) -> dict:
    """B 侧 bounded tick 的真实顺序：观测化过载旧条目 → 建立/提升接续项 → 收口凭据."""

    ts = time.time()
    observed = promote_due_handoffs(hq, event_store=store, now=ts)
    recorded = b_yield.record_yield_continuation(hq, session_id=sid, event_store=store, now=ts)
    promoted = b_yield.promote_due_continuations(hq, event_store=store, now=ts)
    reconciled = b_yield.reconcile_continuation_claims(hq, engine=engine, event_store=store, now=ts)
    return {
        "observed": observed,
        "recorded": recorded,
        "promoted": promoted,
        "reconciled": reconciled,
    }


def _b_dispatch(hq, engine, sid, *, cancel_probe, live_budget_probe):
    """B 侧真实派发：server-fallback 领取 → 派发瞬间签发凭据 → 锚定账本."""

    claimed = hq.dispatch_claim(sid, claimed_by="server-fallback")
    if claimed is None:
        return {"claimed": None}
    issued = b_yield.continuation_claim_for_item(
        claimed,
        engine=engine,
        cancel_probe=cancel_probe,
        live_budget_probe=live_budget_probe,
        expected_ingress_channel="web",
    )
    if not issued.get("ok"):
        return {"claimed": claimed, "issued": issued}
    claim = issued["claim"]
    anchored = hq.record_continuation_claim(
        str(claimed.get("queue_id") or ""), claim_id=str(claim.get("claim_id") or ""), now=time.time()
    )
    return {"claimed": claimed, "issued": issued, "claim": claim, "anchored": anchored}


def _cancel_probe(engine, sid):
    from llm_loop.core.loop.engine import _background_cancel_reason

    return lambda: _background_cancel_reason(engine, sid)


def _live_budget_probe():
    return lambda: oef.resolve_task_budget()


def test_b_queue_auto_claims_partial_stream_error_and_resumes_without_duplicate_tools(tmp_path):
    """部分输出：B 真实队列自动领取 → 新 generation 接续完成；已结算工具不重复执行."""

    from llm_loop.core.trace_leak.ingress_token import issue_ingress

    store = EventStore(tmp_path / "events")
    hq = HumanTurnQueue(tmp_path / "queue")
    engine, tool, _llm = _engine(
        tmp_path,
        [
            _complete_declaration(),
            _partial_stream_failure(),
            LLMResponse(content="接续后补全的完整回答", tool_calls=[], provider="fake"),
        ],
        store=store,
        episode_store=EpisodeStore(tmp_path / "episodes"),
    )
    sid = engine.session.create()
    token = issue_ingress("web")
    engine.run(sid, "任务", ingress=token)

    # D 侧事实：部分输出 → 同一 durable 截断事实 + 同一 handoff。
    facts = [e for e in store.read(sid) if e.type == "llm.truncation_partial"]
    assert len(facts) == 1
    assert facts[0].payload["scope"] == "stream_error_partial"
    handoffs = [e for e in store.read(sid) if e.type == yield_mod.EVENT_TYPE]
    assert len(handoffs) == 1

    tick = _b_tick(hq, store, engine, sid)
    assert tick["recorded"]["recorded"] is True, tick["recorded"]
    assert tick["recorded"]["reason_code"] == "yield_continuation_recorded"
    queue_id = str(tick["recorded"]["queue_id"])
    assert any(
        row["queue_id"] == queue_id and row["decision"] == "admit" and row["applied"]
        for row in tick["promoted"]
    ), tick["promoted"]

    dispatched = _b_dispatch(
        hq, engine, sid, cancel_probe=_cancel_probe(engine, sid), live_budget_probe=_live_budget_probe()
    )
    assert dispatched["claimed"] is not None, "server-fallback 必须能领取已提升的接续项"
    assert dispatched["claimed"]["origin"] == YIELD_CONTINUATION_ORIGIN
    assert dispatched["issued"]["ok"] is True, dispatched["issued"]
    assert dispatched["anchored"]["applied"] is True, dispatched["anchored"]
    claim = dispatched["claim"]
    assert claim["issuer"] == b_yield.ISSUER_ID
    assert claim["operation_id"] == queue_id

    result = engine.run(
        sid,
        b_yield.CONTINUATION_MESSAGE,
        ingress=token,
        user_metadata={
            "human_turn_queue_id": queue_id,
            "yield_continuation_claim": claim,
        },
    )
    assert "接续后补全的完整回答" in (result.final_answer or ""), result.final_answer
    continuations = [e for e in store.read(sid) if e.type == yield_mod.CONTINUATION_EVENT]
    assert len(continuations) == 1
    assert continuations[0].payload["claim_id"] == claim["claim_id"]
    assert continuations[0].payload["budget_reset_allowed"] is False
    assert len(tool.calls) == 1, "已结算工具不得重放"

    # 生产 runner 的终态回写（claimed → completed）后，凭据已被 D 侧 attach 消费 →
    # B 侧有界收口为 consumed（不留活凭据）。
    assert hq.mark_terminal(sid, queue_id, "completed") is True
    reconciled = b_yield.reconcile_continuation_claims(
        hq, engine=engine, event_store=store, now=time.time()
    )
    assert any(row["state"] == "consumed" and row["applied"] for row in reconciled), reconciled


def test_b_queue_refuses_second_claim_after_restart(tmp_path):
    """跨进程重启（新 EventStore/新队列/新 engine）：同一 handoff 不得二次领取或二次签发."""

    from llm_loop.core.trace_leak.ingress_token import issue_ingress

    store = EventStore(tmp_path / "events")
    hq = HumanTurnQueue(tmp_path / "queue")
    engine, _tool, _llm = _engine(
        tmp_path,
        [
            _complete_declaration(),
            _partial_stream_failure(),
            LLMResponse(content="接续后完成", tool_calls=[], provider="fake"),
        ],
        store=store,
        episode_store=EpisodeStore(tmp_path / "episodes"),
    )
    sid = engine.session.create()
    token = issue_ingress("web")
    engine.run(sid, "任务", ingress=token)
    tick = _b_tick(hq, store, engine, sid)
    assert tick["recorded"]["recorded"] is True
    dispatched = _b_dispatch(
        hq, engine, sid, cancel_probe=_cancel_probe(engine, sid), live_budget_probe=_live_budget_probe()
    )
    assert dispatched["issued"]["ok"] is True
    engine.run(
        sid,
        b_yield.CONTINUATION_MESSAGE,
        ingress=token,
        user_metadata={
            "human_turn_queue_id": str(dispatched["claimed"]["queue_id"]),
            "yield_continuation_claim": dispatched["claim"],
        },
    )

    # ── 新进程视图：同一 durable 目录 ──
    store_b = EventStore(tmp_path / "events")
    hq_b = HumanTurnQueue(tmp_path / "queue")
    engine_b, _tool_b, _llm_b = _engine(
        tmp_path,
        [LLMResponse(content="不应被派发", tool_calls=[], provider="fake")],
        store=store_b,
        episode_store=EpisodeStore(tmp_path / "episodes"),
    )
    verdict = b_yield.yield_fact_verdict(store_b, sid)
    assert verdict["admit"] is False
    assert verdict["reason_code"] == b_yield.RC_ALREADY_CONTINUED, verdict

    again = b_yield.record_yield_continuation(hq_b, session_id=sid, event_store=store_b)
    assert again["recorded"] is False, again
    assert hq_b.dispatch_claim(sid, claimed_by="server-fallback") is None, "不得二次领取"


def test_b_queue_auto_claims_zero_delivered_and_overload_item_is_observation_only(tmp_path):
    """零已投递：B 真实队列自动领取同一 handoff；过载旧账本条目只作观测（无第二个可派发项）."""

    from llm_loop.core.trace_leak.ingress_token import issue_ingress

    store = EventStore(tmp_path / "events")
    hq = HumanTurnQueue(tmp_path / "queue")
    engine, tool, _llm = _engine(
        tmp_path,
        [
            _complete_declaration(),
            _annotated_zero_delivered_exc(),
            LLMResponse(content="接续后补全的完整回答", tool_calls=[], provider="fake"),
        ],
        store=store,
        episode_store=EpisodeStore(tmp_path / "episodes"),
        hq=hq,
    )
    sid = engine.session.create()
    token = issue_ingress("web")
    # 原人类轮次必须是**真实队列项**（D 侧过载交接按 queue_id 绑定；B 侧无绑定即零副作用拒绝）。
    hq.enqueue(sid, "任务")
    origin_item = hq.dispatch_claim(sid, claimed_by="server-fallback")
    assert origin_item is not None
    origin_queue_id = str(origin_item.get("queue_id") or "")
    engine.run(
        sid,
        "任务",
        ingress=token,
        user_metadata={"human_turn_queue_id": origin_queue_id},
    )
    # B 侧 record_overload_handoff 原子结算原条目（不再 claimed）+ 建唯一观测项；
    # 生产 runner 的终态回写因此不再适用（幂等返回 False 即如实事实）。
    assert hq.mark_terminal(sid, origin_queue_id, "failed", "run_incomplete:llm_error") is False

    assert [e for e in store.read(sid) if e.type == "llm.truncation_partial"] == [], (
        "零已投递不得伪造 partial source"
    )
    exhausted = [e for e in store.read(sid) if e.type == oef.EVENT_TYPE]
    assert len(exhausted) == 1
    assert exhausted[0].payload["request"]["rejection_kind"] == "stream_error_zero_delivered"
    assert exhausted[0].payload["auto_recoverable"] is True, exhausted[0].payload[
        "not_recoverable_reasons"
    ]
    # D 侧登记的过载账本条目存在，但 B 侧只作观测（绝不成为第二个可派发项）。
    overload_items = [
        it for it in hq.snapshot_items() if it.get("origin") == OVERLOAD_HANDOFF_ORIGIN
    ]
    assert len(overload_items) == 1, hq.snapshot_items()

    tick = _b_tick(hq, store, engine, sid)
    assert all(row["decision"] == "observe" for row in tick["observed"]), tick["observed"]
    assert tick["recorded"]["recorded"] is True, tick["recorded"]
    assert any(row["decision"] == "admit" and row["applied"] for row in tick["promoted"])

    dispatched = _b_dispatch(
        hq, engine, sid, cancel_probe=_cancel_probe(engine, sid), live_budget_probe=_live_budget_probe()
    )
    assert dispatched["issued"]["ok"] is True, dispatched["issued"]
    result = engine.run(
        sid,
        b_yield.CONTINUATION_MESSAGE,
        ingress=token,
        user_metadata={
            "human_turn_queue_id": str(dispatched["claimed"]["queue_id"]),
            "yield_continuation_claim": dispatched["claim"],
        },
    )
    assert "接续后补全的完整回答" in (result.final_answer or ""), result.final_answer
    assert len(tool.calls) == 1, "已结算工具不得重放"
    # 过载旧条目始终不是可派发项。
    assert all(
        it.get("handoff_observation_only") or it.get("status") not in ("queued", "claimed")
        for it in hq.snapshot_items()
        if it.get("origin") == OVERLOAD_HANDOFF_ORIGIN
    ), hq.snapshot_items()
