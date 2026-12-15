"""V12-D7: 接续凭据可核验签发/验真回归（durable 事实锚定；零网络、零真实模型）.

覆盖：伪造凭据（无签发事实 / D6 结构凭据）拒绝、签发者白名单、逐字段绑定、撤销（跨重启）、
过期、已消费、operation 绑定、跨重启凭据仍可核验、取消不签发/不接续、模型策略不变、
任务预算数值剩余不刷新、未完成工具声明不自动接续。
"""

from __future__ import annotations

import time
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import pytest

from llm_loop.config import Settings
from llm_loop.core.loop.engine import LoopEngine
from llm_loop.core.loop.engine_services import run_yield_handoff as yield_mod
from llm_loop.core.loop.engine_services import yield_continuation_claim as claim_mod
from llm_loop.core.run_context import current_run_generation
from llm_loop.core.session import SessionStore
from llm_loop.core.trace_leak.ingress_token import delegate_ingress, issue_ingress
from llm_loop.llm.client import LLMResponse
from llm_loop.tools.registry import ToolRegistry

_GENERATION = "gen-origin"
_NEW_GENERATION = "gen-next"
_SESSION = "s1"


class _Event:
    def __init__(self, seq, type_, payload):
        self.seq = seq
        self.type = type_
        self.payload = payload


class _Store:
    enabled = True

    def __init__(self, events=()):
        self.events = list(events)
        self._seq = max([e.seq for e in self.events], default=0)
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


def _bucket(**over):
    base = {
        "run_ingress_facts": {"channel": "web", "entry": "web", "delegated": False},
        "continuation_round_budget_set": False,
        "continuation_round_budget": None,
        "yield_continuation": None,
    }
    base.update(over)
    return SimpleNamespace(**base)


class _StubEngine:
    """被测接续门路径的桩宿主：显式声明生产侧真实读写的属性（零网络、零真实模型）.

    生产入口（``issue_continuation_claim`` / ``attach_pending_yield`` …）的 ``engine``
    形参声明为 ``Any``，只按属性名鸭子类型消费；桩宿主本就未经生产 ``__init__``，
    故按真实运行期类型声明属性，不冒充 ``LoopEngine``。
    """

    _event_store: _Store
    _run_state: Callable[[], SimpleNamespace]
    _event_append: Callable[[str, str, dict[str, Any]], _Event]
    _runtime_max_iterations: Callable[[], int]
    _record_action: Callable[..., None]
    registry: SimpleNamespace
    settings: SimpleNamespace
    runner: SimpleNamespace
    runtime: None
    corrections: None


def _engine(
    *,
    store: _Store,
    bucket: SimpleNamespace | None = None,
    obligations: tuple = (),
    cancel_reason: str = "",
    current_limit: int = 500,
) -> _StubEngine:
    eng = _StubEngine()
    eng._event_store = store
    # C61：类级赋值（LoopEngine.__setattr__ 守卫拦实例级）；与 model_policy.model_label="m" 同源。
    _StubEngine._default_model_label = lambda self: "m"
    stable = bucket if bucket is not None else _bucket()
    eng._run_state = lambda: stable
    eng._event_append = lambda session_id, event_type, payload: store.append(
        session_id, event_type, payload
    )
    eng.registry = SimpleNamespace(async_obligations=lambda sid, **kw: list(obligations))
    eng.settings = SimpleNamespace(max_iterations=500, max_iterations_source="explicit_env")
    eng.runtime = None
    eng._runtime_max_iterations = lambda: current_limit
    eng.corrections = None
    eng.runner = SimpleNamespace(
        enabled=True,
        is_cancelled=lambda sid: bool(cancel_reason),
        cancel_reason=lambda sid: cancel_reason,
    )
    eng._record_action = lambda *a, **k: None
    return eng


def _handoff(seq=5, **over):
    payload = {
        "schema": yield_mod.SCHEMA,
        "session_id": _SESSION,
        "origin_run_generation": _GENERATION,
        "goal_id": "GOAL-1",
        "task_id": "unknown",
        "rounds_completed": 120,
        "reason_codes": ["bounded_protection"],
        "progress_evidence": {"new_evidence": 3},
        "round_budget": {"status": "known", "max_iterations": 500, "source": "explicit_env"},
        "task_budget": {"status": "not_bound"},
        "ingress": {"status": "known", "channel": "web", "entry": "web", "delegated": False},
        "model_policy": {
            "status": "known",
            "model_label": "m",
            "session_model_override": None,
            "override_strict": False,
        },
        "unfinished": {"pending_tool_declarations": 0, "note": "continuation resumes remainder"},
        "continuation": {"idempotency_key": "key-1"},
    }
    payload.update(over)
    return _Event(seq, yield_mod.EVENT_TYPE, payload)


def _store_with_handoff(**over):
    return _Store([_handoff(**over)])


def _issue(eng, *, issuer="human_turn_queue", operation_id="op-1", handoff_seq=5, **kw):
    return yield_mod.issue_continuation_claim(
        eng,
        session_id=_SESSION,
        handoff_seq=handoff_seq,
        issuer=issuer,
        operation_id=operation_id,
        **kw,
    )


def _attach(eng, claim=None, *, generation=_NEW_GENERATION, **kw):
    return yield_mod.attach_pending_yield(
        eng, _SESSION, current_generation=generation, claim=claim, **kw
    )


@pytest.fixture(autouse=True)
def _settled_and_unbound(monkeypatch):
    monkeypatch.setattr(
        yield_mod,
        "_settlement",
        lambda engine, sid: {
            "status": "known",
            "settled_refs": [{"execution_id": "e1", "seq": 2, "result_state_sha256": "abc"}],
            "unsettled": [],
            "pending_receipt_recovery": False,
            "refs_truncated": False,
            "stream_last_seq": 3,
        },
    )
    monkeypatch.setattr(yield_mod, "_live_task_budget", lambda: {"status": "not_bound"})


# ── 伪造凭据 ──────────────────────────────────────────────────────────────────


def test_d6_structural_claim_without_claim_id_is_refused():
    eng = _engine(store=_store_with_handoff())
    forged = {
        "schema": "run.yield_continuation_claim/v1",
        "session_id": _SESSION,
        "handoff_seq": 5,
        "handoff_idempotency_key": "key-1",
        "issuer": "human_turn_queue",
        "ingress_channel": "web",
    }
    out = _attach(eng, forged)
    assert out["attached"] is False
    assert out["reason"] == claim_mod.R_SCHEMA


def test_forged_v2_claim_without_issuance_fact_is_refused():
    """用户 metadata 自造"看起来合法"的 v2 凭据：无签发事实即拒（不信任自述）."""

    eng = _engine(store=_store_with_handoff())
    forged = claim_mod.build_claim(
        session_id=_SESSION,
        handoff_seq=5,
        handoff_idempotency_key="key-1",
        issuer="human_turn_queue",
        operation_id="op-1",
        ingress_channel="web",
        origin_run_generation=_GENERATION,
    )
    out = _attach(eng, forged)
    assert out["attached"] is False
    assert out["reason"] == claim_mod.R_NOT_ISSUED
    assert [e for e in eng._event_store.events if e.type == yield_mod.CONTINUATION_EVENT] == []


def test_untrusted_issuer_cannot_issue():
    eng = _engine(store=_store_with_handoff())
    receipt = _issue(eng, issuer="attacker")
    assert receipt["issued"] is False
    assert receipt["reason"] == "issuer_untrusted"
    assert [e for e in eng._event_store.events if e.type == claim_mod.ISSUED_EVENT] == []


def test_issuance_requires_operation_and_known_handoff():
    eng = _engine(store=_store_with_handoff())
    assert _issue(eng, operation_id="")["reason"] == "operation_missing"
    assert _issue(eng, handoff_seq=99)["reason"] == "handoff_not_found"
    assert _issue(eng, issuer="managed_entry")["issued"] is True


# ── 签发→接续、逐字段绑定、单次消费 ───────────────────────────────────────────


def test_issued_claim_attaches_and_records_binding():
    eng = _engine(store=_store_with_handoff())
    receipt = _issue(eng)
    assert receipt["issued"] is True
    claim = receipt["claim"]
    out = _attach(eng, claim, current_operation_id="op-1")
    assert out["attached"] is True, out
    payload = out["payload"]
    assert payload["claim_id"] == claim["claim_id"]
    assert payload["operation_id"] == "op-1"
    assert payload["claim_issuer"] == "human_turn_queue"
    assert payload["budget_reset_allowed"] is False
    assert payload["unfinished"]["pending_tool_declarations"] == 0
    assert payload["progress_evidence"] == {"new_evidence": 3}
    assert payload["model_policy"]["model_label"] == "m"
    assert payload["evidence_refs"]["settled_refs"][0]["execution_id"] == "e1"


@pytest.mark.parametrize(
    "field,value",
    [
        ("issuer", "managed_entry"),
        ("operation_id", "op-2"),
        ("ingress_channel", "feishu"),
        ("handoff_seq", 6),
        ("handoff_idempotency_key", "key-2"),
        ("origin_run_generation", "gen-other"),
        ("session_id", "s2"),
    ],
)
def test_tampered_claim_field_is_refused(field, value):
    eng = _engine(store=_store_with_handoff())
    claim = dict(_issue(eng)["claim"])
    claim[field] = value
    out = _attach(eng, claim)
    assert out["attached"] is False
    assert out["reason"] == claim_mod.R_FIELD_MISMATCH
    assert out.get("claim_detail") == field


def test_claim_is_single_use():
    eng = _engine(store=_store_with_handoff())
    claim = _issue(eng)["claim"]
    assert _attach(eng, claim)["attached"] is True
    again = _attach(eng, claim, generation="gen-next-2")
    assert again["attached"] is False
    assert again["reason"] in {"already_attached", claim_mod.R_CONSUMED}
    assert len([e for e in eng._event_store.events if e.type == yield_mod.CONTINUATION_EVENT]) == 1


def test_operation_binding_mismatch_is_refused():
    eng = _engine(store=_store_with_handoff())
    claim = _issue(eng)["claim"]
    out = _attach(eng, claim, current_operation_id="op-other")
    assert out["attached"] is False
    assert out["reason"] == claim_mod.R_OPERATION


def test_expired_claim_is_refused():
    eng = _engine(store=_store_with_handoff())
    claim = _issue(eng, ttl_s=60, now=1000.0)["claim"]
    out = _attach(eng, claim, now=1000.0 + 61)
    assert out["attached"] is False
    assert out["reason"] == claim_mod.R_EXPIRED
    assert _attach(eng, claim, now=1000.0 + 30)["attached"] is True


# ── 撤销 / 取消 / 跨重启 ─────────────────────────────────────────────────────


def test_revoked_claim_is_refused_across_restart():
    store = _store_with_handoff()
    eng = _engine(store=store)
    claim = _issue(eng)["claim"]
    revoked = yield_mod.revoke_continuation_claim(
        eng, session_id=_SESSION, claim_id=claim["claim_id"], reason="user_cancelled"
    )
    assert revoked["revoked"] is True
    # 模拟进程重启：新 engine + 新 store 视图（同一 durable 事件流）。
    restarted = _engine(store=_Store(store.events))
    out = _attach(restarted, claim)
    assert out["attached"] is False
    assert out["reason"] == claim_mod.R_REVOKED


def test_durable_issuance_survives_restart_and_attaches():
    store = _store_with_handoff()
    eng = _engine(store=store)
    claim = _issue(eng)["claim"]
    restarted = _engine(store=_Store(store.events))
    out = _attach(restarted, claim)
    assert out["attached"] is True, out
    assert out["effective_round_budget"] == 500 - 120


def test_cancelled_session_neither_issues_nor_attaches():
    eng = _engine(store=_store_with_handoff(), cancel_reason="user_cancelled")
    assert _issue(eng)["reason"] == "run_cancelled"
    other = _engine(store=_store_with_handoff())
    claim = _issue(other)["claim"]
    cancelled = _engine(store=_Store(other._event_store.events), cancel_reason="user_cancelled")
    out = _attach(cancelled, claim)
    assert out["attached"] is False
    assert out["reason"] == "run_cancelled"


# ── 模型策略 / 未完成工作 / 任务预算数值剩余 ──────────────────────────────────


def test_model_policy_change_is_refused():
    eng = _engine(store=_store_with_handoff())
    claim = _issue(eng)["claim"]
    assert _attach(eng, claim, dispatch_model="other-model")["reason"] == "continuation_model_changed"
    assert _attach(eng, claim, dispatch_model="m")["attached"] is True


def test_unknown_model_policy_is_fail_closed():
    eng = _engine(store=_store_with_handoff(model_policy={"status": "unknown"}))
    claim = _issue(eng)["claim"]
    assert _attach(eng, claim)["reason"] == "model_policy_unknown"


def test_unfinished_tool_declarations_block_attach():
    eng = _engine(
        store=_store_with_handoff(
            unfinished={"pending_tool_declarations": 1, "note": "truncated declaration"}
        )
    )
    claim = _issue(eng)["claim"]
    assert _attach(eng, claim)["reason"] == "unfinished_tool_declarations"


def _known_budget(budget_id="b1", revision=3, remaining=None):
    return {
        "status": "known",
        "budget_id": budget_id,
        "revision": revision,
        "phase": "active",
        "numeric_status": "known",
        "remaining": remaining if remaining is not None else {"tokens": 100, "usd": None},
    }


def test_task_budget_remaining_is_restored_not_refreshed(monkeypatch):
    eng = _engine(store=_store_with_handoff(task_budget=_known_budget()))
    claim = _issue(eng)["claim"]
    monkeypatch.setattr(
        yield_mod, "_live_task_budget", lambda: _known_budget(remaining={"tokens": 40, "usd": None})
    )
    out = _attach(eng, claim)
    assert out["attached"] is True, out
    assert out["payload"]["task_budget_restoration"]["effective_remaining"] == {
        "tokens": 40,
        "usd": None,
    }


@pytest.mark.parametrize(
    "live,reason",
    [
        (_known_budget(remaining={"tokens": 200, "usd": None}), "task_budget_refreshed"),
        (_known_budget(budget_id="b2"), "task_budget_identity_changed"),
        ({"status": "not_bound"}, "original_budget_not_bound"),
        (_known_budget(revision=2), "task_budget_revision_regressed"),
        ({"status": "known", "budget_id": "b1", "revision": 3, "phase": "active"}, "task_budget_remaining_unknown"),
    ],
)
def test_task_budget_refresh_or_identity_change_is_refused(monkeypatch, live, reason):
    eng = _engine(store=_store_with_handoff(task_budget=_known_budget()))
    claim = _issue(eng)["claim"]
    monkeypatch.setattr(yield_mod, "_live_task_budget", lambda: live)
    out = _attach(eng, claim)
    assert out["attached"] is False
    assert out["reason"] == reason


def test_newly_bound_budget_on_unbound_original_is_refused(monkeypatch):
    eng = _engine(store=_store_with_handoff(task_budget={"status": "not_bound"}))
    claim = _issue(eng)["claim"]
    monkeypatch.setattr(yield_mod, "_live_task_budget", lambda: _known_budget())
    assert _attach(eng, claim)["reason"] == "task_budget_binding_changed"


def test_issued_fact_is_durable_and_bounded():
    eng = _engine(store=_store_with_handoff())
    receipt = _issue(eng, ttl_s=99999, now=time.time())
    claim = receipt["claim"]
    assert claim["expires_at"] - claim["issued_at"] == claim_mod.MAX_TTL_S
    issued = [e for e in eng._event_store.events if e.type == claim_mod.ISSUED_EVENT]
    assert len(issued) == 1
    assert issued[0].payload["fact_source"] == claim_mod.FACT_SOURCE
    assert issued[0].payload["schema"] == claim_mod.ISSUED_SCHEMA


# ── 通用自动接续：接续模型解析必须与实际路由同源（ycont_d705b12437be） ────────
#
# 真实案例：原会话严格覆盖（session_model_override），自动派发 model=None →
# 旧实现用 ``_default_model_label()``（装配默认）解析本 run 生效模型，与实际路由
# （per-call override > 会话 override > 默认装配）不同源 → 误判
# ``continuation_model_changed``，剩余轮次无法继承。


def _strict_override_store(**over):
    return _store_with_handoff(
        model_policy={
            "status": "known",
            "model_label": "prov/strict-model",
            "session_model_override": "prov/strict-model",
            "override_strict": True,
        },
        **over,
    )


def _engine_with_planned(store, *, default="prov/default-model"):
    eng = _engine(store=store)
    _StubEngine._default_model_label = lambda self: default

    def _planned(self, model, sess, *, registry_snapshot=None):
        # 与实际路由同序：per-call override > 会话 override > 默认装配。
        if model is not None:
            return str(model)
        override = getattr(sess, "model_override", None) if sess is not None else None
        if override:
            return str(override)
        return default

    _StubEngine._planned_model_label = _planned
    return eng


def test_strict_override_continuation_resolves_from_actual_route():
    eng = _engine_with_planned(_strict_override_store())
    claim = _issue(eng)["claim"]
    sess = SimpleNamespace(model_override="prov/strict-model")
    out = _attach(eng, claim, sess=sess)
    assert out["attached"] is True, out
    assert out["effective_round_budget"] == 500 - 120


def test_strict_override_continuation_inherits_remaining_rounds():
    eng = _engine_with_planned(_strict_override_store(rounds_completed=82))
    claim = _issue(eng)["claim"]
    sess = SimpleNamespace(model_override="prov/strict-model")
    out = _attach(eng, claim, sess=sess)
    assert out["attached"] is True, out
    assert out["effective_round_budget"] == 418


def test_strict_override_without_session_facts_defers_to_session_verification():
    """自动派发且接续会话事实尚不可读：不得用装配默认误判换模型；
    实际路由由 attach 之后的 ``_verify_continuation_session_model(sess)``
    强制复核（不一致即 HOLD）。"""

    eng = _engine_with_planned(_strict_override_store())
    claim = _issue(eng)["claim"]
    out = _attach(eng, claim)
    assert out["attached"] is True, out
    assert out["effective_round_budget"] == 500 - 120


def test_default_route_change_is_still_refused_without_override():
    """原会话无 override（走默认路由）时，装配默认变化仍必须在 attach 期拒绝."""

    eng = _engine_with_planned(
        _store_with_handoff(
            model_policy={
                "status": "known",
                "model_label": "prov/origin-default",
                "session_model_override": None,
                "override_strict": False,
            }
        )
    )
    claim = _issue(eng)["claim"]
    out = _attach(eng, claim)
    assert out["attached"] is False
    assert out["reason"] == "continuation_model_changed"


def test_continuation_session_with_different_override_is_refused():
    eng = _engine_with_planned(_strict_override_store())
    claim = _issue(eng)["claim"]
    sess = SimpleNamespace(model_override="prov/other-model")
    out = _attach(eng, claim, sess=sess)
    assert out["attached"] is False
    assert out["reason"] == "continuation_model_changed"


def test_explicit_dispatch_model_still_wins_over_session():
    eng = _engine_with_planned(_strict_override_store())
    claim = _issue(eng)["claim"]
    sess = SimpleNamespace(model_override="prov/strict-model")
    out = _attach(eng, claim, dispatch_model="prov/other-model", sess=sess)
    assert out["attached"] is False
    assert out["reason"] == "continuation_model_changed"


# ── 真实 engine 端到端：attach → 会话加载 → 强制模型复核（defer 分支）────────────
#
# 上面的回归经 ``_StubEngine`` 直调 attach，不覆盖「会话加载之后、provider 之前」的
# 强制复核。本节经公共入口 ``engine.run_stream`` 驱动真实链路：
#     _attach_run_continuation → _session_lifecycle.reconcile（会话加载）
#         → _verify_continuation_session_model（provider 前强制复核）
# 结算/任务预算事实沿用本模块 autouse 夹具（外部账本替身）；engine 链路本身为真实
# LoopEngine，provider 边界为记录调用的替身（零网络、零真实模型）。

_E2E_ORIGIN_GEN = "gen-origin-e2e"
_E2E_NEW_GEN = "gen-next-e2e"
_E2E_OPERATION = "op-e2e-1"
_E2E_STRICT = "prov-a/strict-model"


class _E2EEvent:
    def __init__(self, seq: int, type_: str, payload: dict[str, Any]) -> None:
        self.seq = seq
        self.type = type_
        self.payload = payload


class _E2EStore:
    """事件源替身：只实现生产扫描/签发/结算真实读取的方法面。"""

    enabled = True

    def __init__(self) -> None:
        self.events: list[_E2EEvent] = []
        self._seq = 0

    def append(self, session_id: str, event_type: str, payload: dict[str, Any]) -> _E2EEvent:
        self._seq += 1
        event = _E2EEvent(self._seq, event_type, dict(payload))
        self.events.append(event)
        return event

    def exists(self, session_id: str) -> bool:
        return True

    def read(self, session_id: str) -> list[_E2EEvent]:
        return list(self.events)

    def read_matching(self, session_id: str, predicate: Any) -> list[_E2EEvent]:
        return [e for e in self.events if predicate(e)]

    def last_seq(self, session_id: str) -> int:
        return self._seq


class _E2ERecordingLLM:
    """provider 边界替身：记录调用次数（证明复核发生在 provider 之前）。"""

    def __init__(self) -> None:
        self.model = "fake"
        self.timeout_s = 30.0
        self.max_tokens = None
        self.wire_protocol = "openai"
        self.calls = 0

    def chat(self, messages: Any, tools: Any, **kwargs: Any) -> LLMResponse:
        self.calls += 1
        return LLMResponse(content="完成", tool_calls=[], provider="fake")

    def chat_stream(self, messages: Any, tools: Any, **kwargs: Any) -> Any:
        def _gen() -> Any:
            yield from ()
            return self.chat(messages, tools, **kwargs)

        return _gen()

    def close(self) -> None:
        pass


def _e2e_engine(tmp_path: Any, store: _E2EStore, llm: _E2ERecordingLLM) -> LoopEngine:
    settings = Settings(
        llm_api_key="k",
        llm_base_url="http://t",
        llm_model="m",
        data_dir=str(tmp_path / "data"),
        extract_enabled=False,
        summary_mode="off",
    )
    return LoopEngine(
        llm_client=llm,  # type: ignore[arg-type]
        registry=ToolRegistry(),  # type: ignore[arg-type]
        memory=None,  # type: ignore[arg-type]
        session=SessionStore(tmp_path / "sessions"),
        settings=settings,
        event_store=store,
    )


def _e2e_handoff_payload(
    *, session_id: str, channel: str, policy: dict[str, Any]
) -> dict[str, Any]:
    return {
        "schema": yield_mod.SCHEMA,
        "session_id": session_id,
        "origin_run_generation": _E2E_ORIGIN_GEN,
        "goal_id": "GOAL-E2E",
        "task_id": "unknown",
        "rounds_completed": 120,
        "reason_codes": ["bounded_protection"],
        "progress_evidence": {"new_evidence": 3},
        "round_budget": {"status": "known", "max_iterations": 500, "source": "explicit_env"},
        "task_budget": {"status": "not_bound"},
        "ingress": {"status": "known", "channel": channel, "entry": channel, "delegated": False},
        "model_policy": policy,
        "unfinished": {"pending_tool_declarations": 0, "note": "continuation resumes remainder"},
        "continuation": {"idempotency_key": "key-e2e"},
    }


def _e2e_strict_policy(label: str = _E2E_STRICT) -> dict[str, Any]:
    return {
        "status": "known",
        "model_label": label,
        "session_model_override": label,
        "override_strict": True,
    }


def _e2e_prepare(
    tmp_path: Any,
    *,
    channel: str,
    policy: dict[str, Any],
    session_override: str | None,
) -> tuple[LoopEngine, _E2EStore, _E2ERecordingLLM, str, dict[str, Any]]:
    store = _E2EStore()
    llm = _E2ERecordingLLM()
    engine = _e2e_engine(tmp_path, store, llm)
    sid = engine.session.create(
        model_override=session_override,
        model_override_source="user" if session_override else None,
    )
    handoff = store.append(
        sid,
        yield_mod.EVENT_TYPE,
        _e2e_handoff_payload(session_id=sid, channel=channel, policy=policy),
    )
    receipt = yield_mod.issue_continuation_claim(
        engine,
        session_id=sid,
        handoff_seq=int(handoff.seq),
        issuer="managed_entry",
        operation_id=_E2E_OPERATION,
    )
    assert receipt["issued"] is True, receipt
    return engine, store, llm, sid, receipt["claim"]


def _e2e_drive(
    engine: LoopEngine,
    sid: str,
    claim: dict[str, Any],
    *,
    channel: str,
    delegated: bool,
    generation: str = _E2E_NEW_GEN,
) -> None:
    token = issue_ingress(channel)
    if delegated:
        token = delegate_ingress(token, entry="wake-e2e")
    metadata = {claim_mod.CLAIM_META_KEY: claim, "human_turn_queue_id": _E2E_OPERATION}
    gen_token = current_run_generation.set(generation)
    try:
        for _ in engine.run_stream(sid, "继续", ingress=token, user_metadata=metadata):
            pass
    finally:
        current_run_generation.reset(gen_token)


def _e2e_continuations(store: _E2EStore) -> list[_E2EEvent]:
    return [e for e in store.events if e.type == yield_mod.CONTINUATION_EVENT]


@pytest.mark.parametrize("channel", ["web", "feishu", "cli", "wecom"])
@pytest.mark.parametrize("delegated", [False, True])
def test_real_engine_deferred_verification_passes_and_reaches_provider(
    tmp_path: Any, channel: str, delegated: bool
) -> None:
    """正常继承：attach（defer）→ 会话加载 → 强制复核通过 → provider 才被调用。"""

    engine, store, llm, sid, claim = _e2e_prepare(
        tmp_path, channel=channel, policy=_e2e_strict_policy(), session_override=_E2E_STRICT
    )
    _e2e_drive(engine, sid, claim, channel=channel, delegated=delegated)
    assert len(_e2e_continuations(store)) == 1
    assert llm.calls >= 1, "强制复核通过后必须真正进入 provider"


@pytest.mark.parametrize("label", ["prov-a/strict-model", "prov-b/other-strict"])
def test_real_engine_real_model_change_is_refused_before_provider(
    tmp_path: Any, label: str
) -> None:
    """真正模型身份变更：会话 override 与原策略不一致 → HOLD，且 provider 零调用。"""

    engine, store, llm, sid, claim = _e2e_prepare(
        tmp_path,
        channel="web",
        policy=_e2e_strict_policy(label),
        session_override="prov-c/changed",
    )
    with pytest.raises(claim_mod.YieldContinuationRefusedError) as exc:
        _e2e_drive(engine, sid, claim, channel="web", delegated=False)
    assert exc.value.reason == "continuation_session_model_changed"
    assert llm.calls == 0, "复核必须在 provider 之前拒绝（零 provider 调用）"


def test_real_engine_invalid_model_policy_is_refused_without_consuming_claim(
    tmp_path: Any,
) -> None:
    """无效配置（原策略 status 非 known）：attach 期即拒绝，不写接续事实、不误消费凭据。"""

    engine, store, llm, sid, claim = _e2e_prepare(
        tmp_path,
        channel="web",
        policy={
            "status": "unknown",
            "model_label": _E2E_STRICT,
            "session_model_override": _E2E_STRICT,
        },
        session_override=_E2E_STRICT,
    )
    with pytest.raises(claim_mod.YieldContinuationRefusedError) as exc:
        _e2e_drive(engine, sid, claim, channel="web", delegated=False)
    assert exc.value.reason == "model_policy_unknown"
    assert llm.calls == 0
    assert _e2e_continuations(store) == [], "无效配置不得写入接续事实（不误消费凭据）"


@pytest.mark.parametrize("label", ["prov-a/strict-model", "prov-b/other-strict"])
def test_real_engine_real_model_change_refusal_consumes_nothing_then_recovers(
    tmp_path: Any, label: str
) -> None:
    """真正模型身份变更被拒绝：零消费（不写接续事实/凭据未消费/预算未落），合法恢复后可接续."""

    engine, store, llm, sid, claim = _e2e_prepare(
        tmp_path,
        channel="web",
        policy=_e2e_strict_policy(label),
        session_override="prov-c/changed",
    )
    with pytest.raises(claim_mod.YieldContinuationRefusedError) as exc:
        _e2e_drive(engine, sid, claim, channel="web", delegated=False)
    assert exc.value.reason == "continuation_session_model_changed"
    assert llm.calls == 0
    # 拒绝不得消费接续事实/凭据，也不得把预算落到本 run（否则等于刷新预算）。
    assert _e2e_continuations(store) == [], "拒绝后不得写入消费性接续事实"
    bucket = engine._run_state()
    assert getattr(bucket, "continuation_round_budget_set", False) is False
    assert getattr(bucket, "yield_continuation", None) is None

    # 合法模型恢复（会话 override 回到原严格身份）后，同一凭据在新 generation 必须能接续。
    assert engine.session.set_model_override(sid, label, source="user") is True
    _e2e_drive(
        engine,
        sid,
        claim,
        channel="web",
        delegated=False,
        generation=_E2E_NEW_GEN + "-recovered",
    )
    assert len(_e2e_continuations(store)) == 1, "合法恢复后必须真正接续"
    assert llm.calls >= 1, "接续成功后必须真正进入 provider"


class _NCStreamingLLM:
    """流式 provider 替身：每 delta 产出同语义复读推理增量（无工具草稿、无持久写入）."""

    def __init__(self, *, deltas: int, piece: str) -> None:
        self.model = "fake"
        self.timeout_s = 30.0
        self.max_tokens = None
        self.wire_protocol = "openai"
        self.calls = 0
        self.produced = 0
        self._deltas = int(deltas)
        self._piece = piece

    def chat(self, messages: Any, tools: Any, **kwargs: Any) -> LLMResponse:
        self.calls += 1
        return LLMResponse(content="完成", tool_calls=[], provider="fake")

    def chat_stream(self, messages: Any, tools: Any, **kwargs: Any) -> Any:
        self.calls += 1

        def _gen() -> Any:
            for _ in range(self._deltas):
                self.produced += 1
                yield SimpleNamespace(text="", reasoning=self._piece)
            return LLMResponse(content="完成", tool_calls=[], provider="fake")

        return _gen()

    def close(self) -> None:
        pass


def test_real_capture_two_windows_first_suspected_reset_retrigger_durable_handoff(
    tmp_path: Any,
) -> None:
    """真实 InterruptedCapture 运行时：两次窗口 / 首次疑似 / 复位 / 再触发 → durable 交接.

    钉住真实 cap 的 ``_nc_guard`` 接线：复位后必须重新攒满 windows 个合格窗口才可再次
    熔断（cap 缺该属性时会在下一个 delta 立即再触发，消费的 delta 数会少于 7）。
    """

    store = _E2EStore()
    llm = _NCStreamingLLM(deltas=7, piece="重复推理片段 " * 200)
    engine = _e2e_engine(tmp_path, store, llm)
    sid = engine.session.create()

    handoff_calls: list[tuple[Any, ...]] = []
    original_handoff = engine._record_round_boundary_handoff

    def _spy(*args: Any, **kwargs: Any) -> Any:
        handoff_calls.append(args)
        return original_handoff(*args, **kwargs)

    engine._record_round_boundary_handoff = _spy  # type: ignore[method-assign]

    token = issue_ingress("web")
    for _ in engine.run_stream(sid, "继续", ingress=token):
        pass

    types = [e.type for e in store.events]
    assert "llm.nonconvergence_suspected" in types, "首次触发必须是疑似观察（不终止本请求）"
    assert "llm.nonconvergence_fuse" in types, "再触发必须走既有熔断通道"
    assert types.index("llm.nonconvergence_suspected") < types.index("llm.nonconvergence_fuse")
    assert llm.produced == 7, (
        "复位后必须重新攒满 windows 个合格窗口才可再次熔断；"
        f"实际消费 {llm.produced} 个 delta（cap._nc_guard 接线失效时会提前再触发）"
    )
    assert handoff_calls, "再触发必须复用既有 durable 交接通道"
    assert any("bounded_protection" in repr(a) for a in handoff_calls)


def test_deferred_payload_is_rechecked_when_run_state_unreadable(tmp_path: Any) -> None:
    """run 桶不可读时仍须按预检权威事实复核模型策略（fail-closed，不得静默放行）."""

    store = _E2EStore()
    llm = _E2ERecordingLLM()
    engine = _e2e_engine(tmp_path, store, llm)

    original_run_state = engine._run_state
    state_calls = {"n": 0}

    def _flaky_run_state() -> Any:
        state_calls["n"] += 1
        if state_calls["n"] == 1:
            raise RuntimeError("no active bucket")
        return original_run_state()

    engine._run_state = _flaky_run_state  # type: ignore[method-assign]

    sess = SimpleNamespace(model_override="prov-c/changed")
    deferred = {
        "payload": {
            "model_policy": {"status": "known", "session_model_override": "prov-a/strict"}
        }
    }
    with pytest.raises(claim_mod.YieldContinuationRefusedError) as exc:
        engine._verify_continuation_session_model(sess, deferred)
    assert exc.value.reason == "continuation_session_model_changed"

    # 无预检 payload 时保持既有语义（无活跃桶即非接续 run，不误拒）。
    engine._verify_continuation_session_model(sess, None)


def test_planned_model_label_accepts_session_positional() -> None:
    """run_yield_handoff 以 fn(None, sess) 调用；真实签名必须接受第二位置参数."""

    import inspect

    params = list(inspect.signature(LoopEngine._planned_model_label).parameters)
    assert params[:3] == ["self", "model", "sess"], params


def test_engine_imports_external_wait_evidence_from_round_progress_guard() -> None:
    """再触发交接路径引用的 external_wait_evidence 必须在 engine 模块真实可解析."""

    from llm_loop.core.loop import engine as engine_mod
    from llm_loop.core.loop.engine_services import round_progress_guard as guard

    assert engine_mod.external_wait_evidence is guard.external_wait_evidence
