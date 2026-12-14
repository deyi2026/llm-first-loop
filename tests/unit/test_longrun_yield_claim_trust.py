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

from llm_loop.core.loop.engine_services import run_yield_handoff as yield_mod
from llm_loop.core.loop.engine_services import yield_continuation_claim as claim_mod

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
