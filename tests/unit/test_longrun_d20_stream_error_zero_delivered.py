"""V12-D-05（D20）：零已投递流内错误的可恢复接续（复用既有 overload 事实 + 单一领取）.

真实缺口（V12-D-05 派工）：
- client 有界重试耗尽后，未知/非明确永久的零已投递流内错误**永久中断**（无任何可恢复事实）；
- engine._record_stream_error_continuation 在 zero_delivered 时直接拒绝且不写交接。

口径：
- 零已投递 + 零工具 delta + 非明确永久 + 有界重试耗尽 → client 在**真实异常**上标注**同一**
  耗尽事实面（rejection_kind=stream_error_zero_delivered），engine 复用既有
  ``overload.exhausted`` 权威事实与**同一** run.yield_handoff / claim 接续契约（单一领取）。
- 不伪造 partial source（零已投递不写 llm.truncation_partial）；不新增调度器；不静默换模型。
- 同一连续无进展恢复链有界：达上限 → 可见退避/可恢复等待（durable 事实 + 机器可读原因），
  **不是** Goal 永久终止；链在真实进展或新人类任务后重置。
- 明确永久（鉴权/配额/请求错误）仍 fail closed；取消不复活；strict/权限/原预算保留。
"""

from __future__ import annotations

import json
from unittest import mock

from llm_loop.config import Settings
from llm_loop.core.loop.engine import LoopEngine
from llm_loop.core.loop.engine_services import output_budget_recovery as obr
from llm_loop.core.loop.engine_services import overload_exhausted_fact as oef
from llm_loop.core.loop.engine_services import run_yield_handoff as yield_mod
from llm_loop.core.loop.engine_services import yield_continuation_claim as claim_mod
from llm_loop.core.message import ToolCall, ToolResult, ToolResultStatus
from llm_loop.llm import client as client_mod
from llm_loop.llm.client import LLMClient, LLMResponse, ProviderRetryInfo
from llm_loop.llm.errors import LLMHTTPError, LLMStreamProviderError, classify_llm_error
from llm_loop.memory.episode import EpisodeStore

_STREAM_ERROR_KIND = "stream_error_zero_delivered"
_HTTP_KIND = "http_overload"
_REAL_MESSAGE = "unknown error, 722 (1000)"
_PARTIAL = ("已投递正文片段" * 10)[:49]


# ── client：真实 SSE 线形（零已投递）────────────────────────────────────────


class _FakeStreamCtx:
    def __init__(self, lines: list[str], status_code: int = 200) -> None:
        self._lines = list(lines)
        self.status_code = status_code
        self.reason_phrase = "OK"
        self.headers: dict[str, str] = {}
        self.read_calls = 0

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def iter_lines(self):
        yield from self._lines

    def read(self) -> bytes:
        self.read_calls += 1
        return b""


def _sse(data: dict) -> str:
    return "data: " + json.dumps(data, ensure_ascii=False)


def _client(**overrides) -> LLMClient:
    kwargs = dict(
        api_key="k",
        base_url="https://fake.local/v1",
        model="MiniMax-M4",
        timeout_s=10.0,
        provider="minimax",
    )
    kwargs.update(overrides)
    return LLMClient(**kwargs)


def _drive(llm: LLMClient):
    deltas = []
    it = llm.chat_stream([{"role": "user", "content": "hi"}], [])
    while True:
        try:
            deltas.append(next(it))
        except StopIteration as stop:
            return deltas, stop.value
        except Exception as exc:  # noqa: BLE001 — 测试驱动器：异常作为结果返回
            return deltas, exc


_SSE_REAL_ERROR = _sse({"error": {"message": _REAL_MESSAGE}})  # 无 code → unknown


def test_zero_delivered_retries_exhausted_annotates_same_exhausted_facts():
    """零已投递 + 有界重试耗尽 → 真实异常携带同一耗尽事实面（可恢复接续的唯一事实源）."""

    lines = [_SSE_REAL_ERROR]
    with mock.patch("httpx.Client") as client_cls:
        stream = client_cls.return_value.stream
        stream.side_effect = [_FakeStreamCtx(lines), _FakeStreamCtx(lines)]
        deltas, outcome = _drive(_client())

    assert isinstance(outcome, LLMStreamProviderError)
    assert stream.call_count == 2, "零已投递仍复用既有有界预算（不新增重试层）"
    assert [d.provider_retry for d in deltas if d.provider_retry is not None] == [
        ProviderRetryInfo("stream_error", 1, 1)
    ]
    assert outcome.delivered_output is False
    assert outcome.overload_exhausted is True
    assert outcome.overload_abort_reason == "stream_error_retries_exhausted"
    assert outcome.overload_attempts == 1
    assert outcome.rejection_kind == _STREAM_ERROR_KIND
    facts = outcome.overload_facts
    assert facts["rejection_kind"] == _STREAM_ERROR_KIND
    assert facts["physical_attempts"] == 2
    assert facts["overload_retries_used"] == 1
    assert facts["overload_retry_max"] == 1
    assert facts["output_seen"] is False
    assert facts["output_seen_source"] == "observed"
    assert facts["wire_protocol"] == "openai"
    assert isinstance(facts["output_budget"], dict), "每请求预算事实必须随异常保留"


def test_explicit_permanent_zero_delivered_is_never_annotated():
    """明确永久（请求错误）→ 不重试、不标注可恢复事实（fail closed）."""

    lines = [_sse({"error": {"code": "invalid_request_error", "message": "bad request"}})]
    with mock.patch("httpx.Client") as client_cls:
        stream = client_cls.return_value.stream
        stream.side_effect = [_FakeStreamCtx(lines)]
        _deltas, outcome = _drive(_client())

    assert isinstance(outcome, LLMStreamProviderError)
    assert stream.call_count == 1
    assert classify_llm_error(outcome).kind == "client_error"
    assert not hasattr(outcome, "overload_exhausted")
    assert not hasattr(outcome, "rejection_kind")


def test_partial_output_stream_error_is_never_annotated_as_zero_delivered():
    """已投递输出 → 绝不原样重播、绝不按零已投递标注（走 D19 partial 契约）."""

    lines = [_sse({"choices": [{"delta": {"content": _PARTIAL}}]}), _SSE_REAL_ERROR]
    with mock.patch("httpx.Client") as client_cls:
        stream = client_cls.return_value.stream
        stream.side_effect = [_FakeStreamCtx(lines)]
        _deltas, outcome = _drive(_client())

    assert isinstance(outcome, LLMStreamProviderError)
    assert stream.call_count == 1
    assert outcome.delivered_output is True
    assert not hasattr(outcome, "rejection_kind")


def test_cancelled_zero_delivered_is_marked_cancelled_not_exhausted():
    """取消权威为真 → 不重试、不宣称耗尽可恢复（取消不复活）."""

    lines = [_SSE_REAL_ERROR]
    with mock.patch("httpx.Client") as client_cls, mock.patch.object(
        client_mod, "_overload_retry_cancelled", return_value=True
    ):
        stream = client_cls.return_value.stream
        stream.side_effect = [_FakeStreamCtx(lines)]
        _deltas, outcome = _drive(_client())

    assert isinstance(outcome, LLMStreamProviderError)
    assert stream.call_count == 1
    assert outcome.overload_exhausted is False
    assert outcome.overload_abort_reason == "cancelled"


def test_anthropic_zero_delivered_is_annotated_without_new_retry_layer():
    """其它协议：只补真实缺口（标注同一事实面），不新增第二层重试."""

    lines = [_sse({"type": "error", "error": {"type": "api_error", "message": _REAL_MESSAGE}})]
    with mock.patch("httpx.Client") as client_cls:
        stream = client_cls.return_value.stream
        stream.side_effect = [_FakeStreamCtx(lines)]
        _deltas, outcome = _drive(_client(wire_protocol="anthropic"))

    assert isinstance(outcome, LLMStreamProviderError)
    assert stream.call_count == 1, "不得为其它协议新增重试层"
    assert outcome.delivered_output is False
    assert outcome.overload_exhausted is True
    assert outcome.overload_abort_reason == "stream_error_no_bounded_retry"
    facts = outcome.overload_facts
    assert facts["rejection_kind"] == _STREAM_ERROR_KIND
    assert facts["physical_attempts"] == 1
    assert facts["overload_retries_used"] == 0
    assert facts["overload_retry_max"] == 0
    assert facts["wire_protocol"] == "anthropic"


def test_http_overload_facts_carry_explicit_rejection_kind():
    """既有 HTTP 过载事实显式标注 rejection_kind=http_overload（其余字段不变）."""

    from llm_loop.llm.errors import LLMHTTPError as _HTTPError

    exc = _HTTPError("HTTP 529", status_code=529, provider="minimax")
    facts = client_mod._overload_exhaustion_facts(
        provider="minimax",
        model_id="MiniMax-M4",
        wire_protocol="openai",
        physical_attempts=3,
        retries_used=2,
        retry_max=2,
        attempt_cap=3,
        output_budget=None,
        output_seen=False,
        output_seen_source="observed",
    )
    assert facts["rejection_kind"] == _HTTP_KIND
    client_mod._note_overload_exhaustion(exc, attempts=2, abort_reason="exhausted", facts=facts)
    assert exc.overload_exhausted is True


# ── 权威事实：零已投递流内错误的可恢复性与同链有界 ──────────────────────────


def _stream_exc(*, status_code: int = 200, partial: str = "", abort: str = "stream_error_retries_exhausted"):
    exc = LLMStreamProviderError(
        f"SSE 流内错误（HTTP {status_code} 码=未知）: {_REAL_MESSAGE}",
        status_code=status_code,
        provider_code=None,
        body=json.dumps({"error": {"message": _REAL_MESSAGE}}, ensure_ascii=False),
        provider="minimax",
        partial_content=partial,
        prompt_tokens=203,
        completion_tokens=0,
        observed_model="MiniMax-M4",
    )
    exc.overload_attempts = 1
    exc.overload_abort_reason = abort
    exc.overload_exhausted = abort not in ("cancelled", "output_seen", "not_overload")
    exc.rejection_kind = _STREAM_ERROR_KIND
    exc.overload_facts = {
        "provider": "minimax",
        "model": "MiniMax-M4",
        "wire_protocol": "openai",
        "rejection_kind": _STREAM_ERROR_KIND,
        "physical_attempts": 2,
        "overload_retries_used": 1,
        "overload_retry_max": 1,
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
    return exc


def _facts_kwargs(exc, *, chain_bound=None, rounds=3):
    return dict(
        session_id="s-d20",
        run_generation="gen-d20",
        exc=exc,
        rounds=rounds,
        turn_metadata={
            "human_turn_queue_id": "q-d20",
            "ingress_channel": "web",
            "ingress_entry": "web",
        },
        turn_ref=1,
        ingress_event_seq=7,
        session_model_override=None,
        fallback_receipt=None,
        round_budget={
            "status": "known",
            "max_iterations": 8,
            "source": "settings",
            "runtime_override": False,
            "rounds_remaining": 5,
            "rounds_used": 3,
        },
        task_budget={"status": "not_bound", "reason": "", "budget_id": "unknown", "phase": "not_bound"},
        settlement={
            "status": "known",
            "reason": "",
            "stream_last_seq": 12,
            "tool_events_max_seq": 0,
            "settled_count": 0,
            "settled_refs": [],
            "refs_truncated": False,
            "unsettled": [],
            "pending_receipt_recovery": [],
        },
        run_cancelled=False,
        chain_bound=chain_bound,
    )


def test_stream_error_zero_delivered_fact_is_recoverable_when_all_gates_pass():
    payload = oef.build_exhausted_facts(
        **_facts_kwargs(_stream_exc(), chain_bound={"prior": 0, "max": 2, "reason": ""})
    )
    assert payload["auto_recoverable"] is True, payload["not_recoverable_reasons"]
    assert payload["request"]["rejection_kind"] == _STREAM_ERROR_KIND
    assert payload["chain"]["status"] == "known"
    assert payload["chain"]["prior"] == 0
    assert payload["recovery"]["mode"] == "continuation"


def test_stream_error_fact_is_chain_bounded_at_limit():
    payload = oef.build_exhausted_facts(
        **_facts_kwargs(_stream_exc(), chain_bound={"prior": 2, "max": 2, "reason": ""})
    )
    assert payload["auto_recoverable"] is False
    assert oef.NR_CHAIN_BOUNDED in payload["not_recoverable_reasons"]
    assert payload["recovery"]["mode"] == "visible_backoff"


def test_stream_error_fact_unknown_chain_is_not_recoverable():
    payload = oef.build_exhausted_facts(
        **_facts_kwargs(_stream_exc(), chain_bound={"prior": None, "max": 2, "reason": "event_read_failed"})
    )
    assert payload["auto_recoverable"] is False
    assert oef.NR_CHAIN_FACTS_UNKNOWN in payload["not_recoverable_reasons"]


def test_stream_error_fact_missing_chain_bound_is_not_recoverable():
    payload = oef.build_exhausted_facts(**_facts_kwargs(_stream_exc(), chain_bound=None))
    assert payload["auto_recoverable"] is False
    assert oef.NR_CHAIN_FACTS_UNKNOWN in payload["not_recoverable_reasons"]


def test_stream_error_fact_rejects_non_2xx_status():
    payload = oef.build_exhausted_facts(
        **_facts_kwargs(
            _stream_exc(status_code=401), chain_bound={"prior": 0, "max": 2, "reason": ""}
        )
    )
    assert payload["auto_recoverable"] is False
    assert oef.NR_STATUS_NOT_RECOVERABLE in payload["not_recoverable_reasons"]


def test_stream_error_fact_rejects_delivered_output():
    payload = oef.build_exhausted_facts(
        **_facts_kwargs(_stream_exc(partial=_PARTIAL), chain_bound={"prior": 0, "max": 2, "reason": ""})
    )
    assert payload["auto_recoverable"] is False
    assert oef.NR_PARTIAL_OUTPUT in payload["not_recoverable_reasons"]


def test_stream_error_fact_rejects_unknown_abort_reason():
    payload = oef.build_exhausted_facts(
        **_facts_kwargs(
            _stream_exc(abort="something_else"), chain_bound={"prior": 0, "max": 2, "reason": ""}
        )
    )
    assert payload["auto_recoverable"] is False
    assert oef.NR_ABORT_NOT_RECOVERABLE in payload["not_recoverable_reasons"]


def test_http_overload_fact_ignores_chain_gate():
    """既有 HTTP 过载契约不变：链闸只作用于零已投递流内错误."""

    exc = LLMHTTPError("HTTP 529", status_code=529, provider="minimax", retry_after_seconds=12.0)
    exc.overload_attempts = 2
    exc.overload_abort_reason = "exhausted"
    exc.overload_exhausted = True
    exc.overload_facts = {
        "provider": "minimax",
        "model": "MiniMax-M4",
        "wire_protocol": "openai",
        "physical_attempts": 3,
        "overload_retries_used": 2,
        "overload_retry_max": 2,
        "attempt_cap": 3,
        "output_seen": False,
        "output_seen_source": "observed",
        "output_budget": {"output_budget_tokens": None, "output_budget_source": "model_default"},
    }
    payload = oef.build_exhausted_facts(**_facts_kwargs(exc, chain_bound=None))
    assert payload["auto_recoverable"] is True, payload["not_recoverable_reasons"]
    assert payload["request"]["rejection_kind"] == _HTTP_KIND
    assert payload["chain"]["status"] == "not_applicable"


# ── 恢复链口径：零已投递事实与其它无进展事实共用同一有界链 ──────────────────


class _Event:
    def __init__(self, seq, type_, payload):
        self.seq = seq
        self.type = type_
        self.payload = payload


def _overload_event(seq: int, kind: str = _STREAM_ERROR_KIND):
    return _Event(seq, "overload.exhausted", {"request": {"rejection_kind": kind}})


def test_chain_counts_zero_delivered_facts_and_resets_on_real_progress():
    count, _facts = obr.chain_exhaustion_count(
        [_overload_event(1), _overload_event(2)], scopes=obr.NO_PROGRESS_SCOPES
    )
    assert count == 2

    count_after_progress, facts = obr.chain_exhaustion_count(
        [
            _overload_event(1),
            _Event(2, "tool.execution.receipt_committed", {"execution_id": "e1"}),
            _overload_event(3),
        ],
        scopes=obr.NO_PROGRESS_SCOPES,
    )
    assert count_after_progress == 1
    assert facts["chain_boundary_kind"] == obr.BOUNDARY_TOOL_RECEIPT


def test_chain_ignores_http_overload_facts():
    count, _facts = obr.chain_exhaustion_count(
        [_overload_event(1, _HTTP_KIND)], scopes=obr.NO_PROGRESS_SCOPES
    )
    assert count == 0, "既有 HTTP 过载契约不得被本批链闸改变"


def test_chain_default_scope_unchanged_for_output_budget():
    """D18 口径（只计输出预算耗尽）不受本批影响."""

    truncation = _Event(
        1, obr.TRUNCATION_EVENT, {"scope": obr.SCOPE_OUTPUT_BUDGET_EXHAUSTED}
    )
    assert obr.chain_exhaustion_count([truncation])[0] == 1
    assert obr.chain_exhaustion_count([_overload_event(2)])[0] == 0


# ── engine：复用同一权威事实 + 同一 handoff/claim（单一领取）─────────────────


class _Store:
    enabled = True

    def __init__(self):
        self.events = []
        self._seq = 0
        self.last_read_skipped = 0

    def append(self, session_id, event_type, payload):
        self._seq += 1
        event = _Event(self._seq, event_type, dict(payload))
        self.events.append(event)
        return event

    def exists(self, session_id):
        return True

    def read(self, session_id):
        return list(self.events)

    def read_matching(self, session_id, predicate):
        return [e for e in self.events if predicate(e)]

    def last_seq(self, session_id):
        return self._seq

    def check_rotate(self, session_id):
        return None

    def events_of(self, event_type):
        return [e for e in self.events if e.type == event_type]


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
            if isinstance(item, BaseException):
                raise item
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


def _engine(tmp_path, script, *, episode_store=None, store=None):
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
    engine._event_store = store if store is not None else _Store()
    actions: list[tuple] = []
    original = engine._record_action

    def _rec(*args, **kwargs):
        actions.append(args)
        return original(*args, **kwargs)

    engine._record_action = _rec  # type: ignore[method-assign]
    return engine, tool, llm, engine._event_store, actions


def _annotated_zero_delivered_exc() -> LLMStreamProviderError:
    """按**生产** client 标注路径构造（不手写事实字段）."""

    budget = _client()._resolved_output_budget(  # noqa: SLF001 — 生产同源预算事实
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


def _complete_declaration(call_id="c1", step=1):
    return LLMResponse(
        content="",
        tool_calls=[ToolCall(id=call_id, name="progress_probe", arguments={"step": step})],
        provider="fake",
    )


def _no_fallback(engine):
    attempts: list[int] = []

    def _chain(*args, **kwargs):
        attempts.append(1)
        return None, [], None

    engine._try_fallback_chain = _chain  # type: ignore[method-assign]
    return attempts


def test_zero_delivered_annotated_error_writes_fact_and_single_handoff(tmp_path):
    """零已投递 → 权威事实 + 同一 handoff/claim；不伪造 partial source；已结算工具不重放."""

    from llm_loop.core.trace_leak.ingress_token import issue_ingress

    engine, tool, llm, store, _actions = _engine(
        tmp_path,
        [_complete_declaration(), _annotated_zero_delivered_exc()],
        episode_store=EpisodeStore(tmp_path / "episodes"),
    )
    fallback_attempts = _no_fallback(engine)
    sid = engine.session.create()
    token = issue_ingress("web")
    result = engine.run(sid, "任务", ingress=token)

    assert fallback_attempts == [], "不得静默换模型"
    assert llm.calls == 2, "不得追加轮次"
    assert len(tool.calls) == 1

    assert store.events_of("llm.truncation_partial") == [], "零已投递不得伪造 partial source"
    facts = store.events_of(oef.EVENT_TYPE)
    assert len(facts) == 1
    payload = facts[0].payload
    assert payload["auto_recoverable"] is True, payload["not_recoverable_reasons"]
    assert payload["request"]["rejection_kind"] == _STREAM_ERROR_KIND
    assert payload["request"]["output_before_rejection"] is False
    assert payload["chain"]["status"] == "known"

    handoffs = store.events_of(yield_mod.EVENT_TYPE)
    assert len(handoffs) == 1, "单一可接续项（不建第二类）"
    assert yield_mod.REASON_OVERLOAD_EXHAUSTED in handoffs[0].payload["reason_codes"]

    text = result.final_answer or ""
    assert "未宣称完成" in text or "不宣称完成" in text
    assert "接续" in text


def test_zero_delivered_continuation_attaches_with_claim_and_resumes(tmp_path):
    """真实签发凭据 → 新 generation 接续并完成；已结算工具不重放."""

    from llm_loop.core.trace_leak.ingress_token import issue_ingress

    engine, tool, _llm, store, _actions = _engine(
        tmp_path,
        [
            _complete_declaration(),
            _annotated_zero_delivered_exc(),
            LLMResponse(content="接续后补全的完整回答", tool_calls=[], provider="fake"),
        ],
        episode_store=EpisodeStore(tmp_path / "episodes"),
    )
    sid = engine.session.create()
    token = issue_ingress("web")
    engine.run(sid, "任务", ingress=token)

    handoffs = store.events_of(yield_mod.EVENT_TYPE)
    assert len(handoffs) == 1
    issued = yield_mod.issue_continuation_claim(
        engine,
        session_id=sid,
        handoff_seq=handoffs[0].seq,
        issuer="human_turn_queue",
        operation_id="op-1",
    )
    assert issued["issued"] is True, issued

    result = engine.run(
        sid,
        "继续未完成的部分",
        ingress=token,
        user_metadata={
            claim_mod.CLAIM_META_KEY: issued["claim"],
            "human_turn_queue_id": "op-1",
        },
    )
    assert "接续后补全的完整回答" in (result.final_answer or ""), result.final_answer
    continuations = store.events_of(yield_mod.CONTINUATION_EVENT)
    assert len(continuations) == 1
    assert continuations[0].payload["budget_reset_allowed"] is False
    assert len(tool.calls) == 1, "已结算工具不得重放"


def test_zero_delivered_chain_bounded_turns_into_visible_backoff(tmp_path):
    """同链达上限 → durable 事实（chain_bounded）+ 可见退避，不写可接续交接、非永久终止."""

    from llm_loop.core.trace_leak.ingress_token import issue_ingress

    engine, _tool, _llm, store, actions = _engine(
        tmp_path,
        [
            _annotated_zero_delivered_exc(),
            _annotated_zero_delivered_exc(),
            _annotated_zero_delivered_exc(),
        ],
        episode_store=EpisodeStore(tmp_path / "episodes"),
    )
    sid = engine.session.create()
    token = issue_ingress("web")

    engine.run(sid, "任务", ingress=token)
    handoffs = store.events_of(yield_mod.EVENT_TYPE)
    assert len(handoffs) == 1
    first = yield_mod.issue_continuation_claim(
        engine, session_id=sid, handoff_seq=handoffs[0].seq,
        issuer="human_turn_queue", operation_id="op-1",
    )
    assert first["issued"] is True, first

    engine.run(
        sid,
        "继续",
        ingress=token,
        user_metadata={
            claim_mod.CLAIM_META_KEY: first["claim"],
            "human_turn_queue_id": "op-1",
        },
    )
    handoffs = store.events_of(yield_mod.EVENT_TYPE)
    assert len(handoffs) == 2
    second = yield_mod.issue_continuation_claim(
        engine, session_id=sid, handoff_seq=handoffs[-1].seq,
        issuer="human_turn_queue", operation_id="op-2",
    )
    assert second["issued"] is True, second

    third = engine.run(
        sid,
        "继续",
        ingress=token,
        user_metadata={
            claim_mod.CLAIM_META_KEY: second["claim"],
            "human_turn_queue_id": "op-2",
        },
    )

    assert len(store.events_of(yield_mod.EVENT_TYPE)) == 2, "同链必须有界"
    facts = store.events_of(oef.EVENT_TYPE)
    assert len(facts) == 3
    last = facts[-1].payload
    assert last["auto_recoverable"] is False
    assert oef.NR_CHAIN_BOUNDED in last["not_recoverable_reasons"]
    assert last["recovery"]["mode"] == "visible_backoff"

    text = third.final_answer or ""
    assert "可见" in text and ("等待" in text or "退避" in text), text
    assert "未宣称完成" in text or "不宣称完成" in text
    refused = [
        a for a in actions
        if len(a) >= 3 and a[0] == "run.yield" and a[1] == "refused"
        and "stream_error_chain_bounded" in str(a[2])
    ]
    assert refused, [a for a in actions if a and a[0] == "run.yield"]


def test_explicit_permanent_zero_delivered_writes_no_fact_and_no_handoff(tmp_path):
    """明确永久仍 fail closed：无权威事实、无交接."""

    from llm_loop.core.trace_leak.ingress_token import issue_ingress

    exc = LLMStreamProviderError(
        "SSE 流内错误（HTTP 200 码=invalid_request_error）: bad request",
        status_code=200,
        provider_code="invalid_request_error",
        body=json.dumps({"error": {"code": "invalid_request_error"}}, ensure_ascii=False),
        provider="minimax",
    )
    engine, _tool, _llm, store, _actions = _engine(
        tmp_path, [exc], episode_store=EpisodeStore(tmp_path / "episodes")
    )
    sid = engine.session.create()
    token = issue_ingress("web")
    engine.run(sid, "任务", ingress=token)

    assert store.events_of(oef.EVENT_TYPE) == []
    assert store.events_of(yield_mod.EVENT_TYPE) == []
    assert store.events_of("llm.truncation_partial") == []


def test_unannotated_zero_delivered_still_fail_closed_without_fabrication(tmp_path):
    """未标注耗尽事实（如标注失败）→ 仍不伪造事实、不写交接."""

    from llm_loop.core.trace_leak.ingress_token import issue_ingress

    exc = LLMStreamProviderError(
        f"SSE 流内错误（HTTP 200 码=未知）: {_REAL_MESSAGE}",
        status_code=200,
        provider_code=None,
        provider="minimax",
    )
    engine, _tool, _llm, store, _actions = _engine(
        tmp_path, [exc], episode_store=EpisodeStore(tmp_path / "episodes")
    )
    sid = engine.session.create()
    token = issue_ingress("web")
    engine.run(sid, "任务", ingress=token)

    assert store.events_of(oef.EVENT_TYPE) == []
    assert store.events_of(yield_mod.EVENT_TYPE) == []
    assert store.events_of("llm.truncation_partial") == []
