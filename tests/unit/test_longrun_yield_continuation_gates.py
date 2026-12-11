"""L01.3 接续硬门回归（v1.2 §11.2 + V12-D6 第 2 项 + V12-D7 凭据验真；零网络）.

覆盖：接续凭据经 durable 签发事实验真（普通新用户消息无凭据不接续；自述凭据不构成
信任）、ingress 通道一致、**当前**预算实时核验、原轮次预算真实扣除与耗尽不刷新、当前
授权更小取小、旧 writer 隔离、首写者权威（CAS）。凭据签发/撤销/过期/operation 绑定的
完整负例见 test_longrun_yield_claim_trust.py。
"""

from __future__ import annotations

from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import pytest

from llm_loop.core.loop.engine_services import run_yield_handoff as yield_mod
from llm_loop.core.loop.engine_services import yield_continuation_claim as claim_mod
from llm_loop.core.run_context import current_run_generation

_GENERATION = "gen-origin"
_NEW_GENERATION = "gen-next"
_ISSUER = "human_turn_queue"
_OPERATION = "op-1"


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
    """被测接续硬门路径的桩宿主：显式声明生产侧真实读写的属性（零网络）.

    生产入口（``issue_continuation_claim`` / ``attach_pending_yield`` …）的 ``engine``
    形参声明为 ``Any``，只按属性名鸭子类型消费；桩宿主本就未经生产 ``__init__``，
    故按真实运行期类型声明属性，不冒充 ``LoopEngine``。
    """

    _event_store: _Store
    _run_state: Callable[[], SimpleNamespace]
    _event_append: Callable[[str, str, dict[str, Any]], _Event]
    _runtime_max_iterations: Callable[[], int | None]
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
    current_limit: int | None = 500,
) -> _StubEngine:
    eng = _StubEngine()
    eng._event_store = store
    # C61：类级赋值（LoopEngine.__setattr__ 守卫拦实例级）；默认标签与
    # _handoff 的 model_policy.model_label="m" 同源——默认模型 run 的合法接续不受影响。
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
        "session_id": "s1",
        "origin_run_generation": _GENERATION,
        "goal_id": "GOAL-1",
        "task_id": "unknown",
        "rounds_completed": 120,
        "reason_codes": ["bounded_protection"],
        "round_budget": {"status": "known", "max_iterations": 500, "source": "explicit_env"},
        "task_budget": {"status": "not_bound"},
        "ingress": {"status": "known", "channel": "web", "entry": "web", "delegated": False},
        "model_policy": {
            "status": "known",
            "model_label": "m",
            "session_model_override": None,
            "override_strict": False,
        },
        "unfinished": {"pending_tool_declarations": 0},
        "continuation": {"idempotency_key": "key-1"},
    }
    payload.update(over)
    return _Event(seq, yield_mod.EVENT_TYPE, payload)


def _continuation(seq, *, handoff_seq=5, origin=_GENERATION, new=_NEW_GENERATION):
    return _Event(
        seq,
        yield_mod.CONTINUATION_EVENT,
        {"handoff_seq": handoff_seq, "origin_run_generation": origin, "new_run_generation": new},
    )


@pytest.fixture(autouse=True)
def _settled_and_unbound(monkeypatch):
    monkeypatch.setattr(
        yield_mod,
        "_settlement",
        lambda engine, sid: {
            "status": "known",
            "settled_refs": [],
            "unsettled": [],
            "pending_receipt_recovery": False,
            "refs_truncated": False,
            "stream_last_seq": 1,
        },
    )
    monkeypatch.setattr(yield_mod, "_live_task_budget", lambda: {"status": "not_bound"})


def _issue(eng, *, handoff_seq=5, issuer=_ISSUER, operation_id=_OPERATION):
    receipt = yield_mod.issue_continuation_claim(
        eng,
        session_id="s1",
        handoff_seq=handoff_seq,
        issuer=issuer,
        operation_id=operation_id,
    )
    assert receipt["issued"] is True, receipt
    return receipt["claim"]


def _attach(eng, claim=None, generation=_NEW_GENERATION, **kw):
    return yield_mod.attach_pending_yield(
        eng, "s1", current_generation=generation, claim=claim, **kw
    )


def test_valid_issued_claim_attaches_and_deducts_used_rounds():
    eng = _engine(store=_Store([_handoff()]))
    out = _attach(eng, claim=_issue(eng))
    assert out["attached"] is True, out
    # 原预算 500 - 已用 120 = 380（不是新 run 的全新 500）。
    assert out["effective_round_budget"] == 380
    assert out["payload"]["rounds_deducted"] == 120
    assert out["payload"]["budget_reset_allowed"] is False
    assert out["payload"]["claim_id"]
    bucket = eng._run_state()
    assert bucket.continuation_round_budget_set is True
    assert bucket.continuation_round_budget == 380


def test_missing_claim_never_attaches():
    out = _attach(_engine(store=_Store([_handoff()])), claim=None)
    assert out["attached"] is False and out["reason"] == "continuation_claim_missing"


@pytest.mark.parametrize(
    ("claim", "reason"),
    [
        ({"schema": "other/v1"}, "continuation_claim_schema"),
        ({"schema": claim_mod.CLAIM_SCHEMA}, "continuation_claim_id_missing"),
        (
            {
                "schema": claim_mod.CLAIM_SCHEMA,
                "claim_id": "forged-id",
                "session_id": "s1",
                "handoff_seq": 5,
                "handoff_idempotency_key": "key-1",
                "issuer": _ISSUER,
                "operation_id": _OPERATION,
                "ingress_channel": "web",
                "origin_run_generation": _GENERATION,
            },
            "continuation_claim_not_issued",
        ),
    ],
)
def test_unverifiable_claim_is_enforced(claim, reason):
    out = _attach(_engine(store=_Store([_handoff()])), claim=claim)
    assert out["attached"] is False and out["reason"] == reason


def test_ingress_gates():
    # 原 handoff 无通道凭据事实 → 签发即拒（不得凭自述通道签发）。
    eng = _engine(store=_Store([_handoff(ingress={"status": "absent"})]))
    receipt = yield_mod.issue_continuation_claim(
        eng, session_id="s1", handoff_seq=5, issuer=_ISSUER, operation_id=_OPERATION
    )
    assert receipt["issued"] is False and receipt["reason"] == "original_ingress_unknown"
    # 本 run 无通道凭据 → 不得接续。
    eng = _engine(store=_Store([_handoff()]), bucket=_bucket(run_ingress_facts=None))
    assert _attach(eng, claim=_issue(eng))["reason"] == "current_ingress_missing"
    # 本 run 通道与原通道不一致 → 不得接续。
    eng = _engine(
        store=_Store([_handoff()]),
        bucket=_bucket(
            run_ingress_facts={"channel": "cli", "entry": "cli", "delegated": False}
        ),
    )
    assert _attach(eng, claim=_issue(eng))["reason"] == "ingress_channel_mismatch"


def test_current_budget_is_verified_live(monkeypatch):
    monkeypatch.setattr(yield_mod, "_live_task_budget", lambda: {"status": "unknown"})
    eng = _engine(store=_Store([_handoff()]))
    assert _attach(eng, claim=_issue(eng))["reason"] == "current_budget_unknown"

    monkeypatch.setattr(
        yield_mod, "_live_task_budget", lambda: {"status": "known", "phase": "stopped"}
    )
    eng = _engine(store=_Store([_handoff()]))
    assert _attach(eng, claim=_issue(eng))["reason"] == "budget_revoked"

    # 原任务预算已绑定、当前不再绑定 → 授权面变化，不得凭旧快照接续。
    monkeypatch.setattr(yield_mod, "_live_task_budget", lambda: {"status": "not_bound"})
    eng = _engine(store=_Store([_handoff(task_budget={"status": "known", "phase": "active"})]))
    assert _attach(eng, claim=_issue(eng))["reason"] == "original_budget_not_bound"


def test_round_budget_gates():
    eng = _engine(store=_Store([_handoff(round_budget={"status": "unknown"})]))
    assert _attach(eng, claim=_issue(eng))["reason"] == "original_round_budget_unknown"

    eng = _engine(store=_Store([_handoff(rounds_completed="unknown")]))
    assert _attach(eng, claim=_issue(eng))["reason"] == "original_rounds_unknown"

    # 有限预算耗尽 → 不得靠新 run 自动刷新。
    eng = _engine(store=_Store([_handoff(rounds_completed=500)]))
    assert _attach(eng, claim=_issue(eng))["reason"] == "original_round_budget_exhausted"
    assert [e for e in eng._event_store.events if e.type == yield_mod.CONTINUATION_EVENT] == []
    # 当前授权更小 → 取小（不放大授权）。
    eng = _engine(store=_Store([_handoff()]), current_limit=50)
    out = _attach(eng, claim=_issue(eng))
    assert out["attached"] is True and out["effective_round_budget"] == 50
    assert out["payload"]["budget_resolution"] == "current_authorization_smaller"
    # 原预算不设固定硬停 → 沿用当前授权解析值，不得凭空造有限预算。
    eng = _engine(
        store=_Store([_handoff(round_budget={"status": "no_fixed_limit"})]), current_limit=None
    )
    out = _attach(eng, claim=_issue(eng))
    assert out["attached"] is True and out["effective_round_budget"] is None


def test_old_writer_and_generation_isolation():
    # 本代次已接续过另一 handoff → 一个 generation 只接续一次。
    store = _Store([_handoff(), _continuation(6, handoff_seq=4, origin="g0", new=_NEW_GENERATION)])
    eng = _engine(store=store)
    assert _attach(eng, claim=_issue(eng))["reason"] == "generation_already_attached"
    # 本代次已被更新代次接续 → 旧 writer 不得再接续。
    store = _Store([_handoff(), _continuation(6, handoff_seq=4, origin="g2", new="g3")])
    eng = _engine(store=store)
    out = _attach(eng, claim=_issue(eng), generation="g2")
    assert out["reason"] == "superseded_writer"


def test_authoritative_continuation_prefers_first_writer():
    rows = [
        {"seq": 9, "payload": {"handoff_seq": 5}},
        {"seq": 7, "payload": {"handoff_seq": 5}},
        {"seq": 8, "payload": {"handoff_seq": 6}},
    ]
    winner = yield_mod._authoritative_continuation(rows, 5)
    assert winner is not None and winner["seq"] == 7
    assert yield_mod._authoritative_continuation(rows, 99) is None


def test_attach_lost_race_does_not_apply_budget(monkeypatch):
    store = _Store([_handoff()])
    eng = _engine(store=store)
    claim = _issue(eng)
    real_scan = yield_mod.scan_yield_handoffs
    calls = {"n": 0}

    def _scan(event_store, session_id):
        calls["n"] += 1
        out = real_scan(event_store, session_id)
        if calls["n"] >= 2:
            # 模拟并发 writer 先落盘（seq 更小）→ 本次接续为输家。
            out = dict(out)
            out["continuations"] = [
                {"seq": 1, "payload": {"handoff_seq": 5, "new_run_generation": "other"}}
            ]
        return out

    monkeypatch.setattr(yield_mod, "scan_yield_handoffs", _scan)
    out = _attach(eng, claim=claim)
    assert out["attached"] is False and out["reason"] == "attach_lost_race"
    assert eng._run_state().continuation_round_budget_set is False


def test_record_refuses_when_generation_superseded():
    store = _Store([_continuation(6, handoff_seq=4, origin=_GENERATION, new="g2")])
    eng = _engine(store=store)
    token = current_run_generation.set(_GENERATION)
    try:
        receipt = yield_mod.record_yield_handoff(
            eng, session_id="s1", rounds=3, reason_codes=["bounded_protection"]
        )
    finally:
        current_run_generation.reset(token)
    assert receipt["persisted"] is False
    assert receipt["refused"] == "superseded_writer"


# ── V12-C61（独审 batch0 P1）：模型策略闸不再对默认模型 fail-open ──────────────


def test_model_policy_default_model_change_is_rejected(monkeypatch):
    """默认模型在交接后漂移 → 不得静默接续（model_label 必须被比较）。"""
    eng = _engine(store=_Store([_handoff()]))
    monkeypatch.setattr(_StubEngine, "_default_model_label", lambda self: "changed-model")
    out = _attach(eng, claim=_issue(eng))
    assert out["attached"] is False and out["reason"] == "continuation_model_changed", out


def test_model_policy_default_model_same_label_attaches():
    """默认模型未变（getter 与 model_label 同源）→ 合法接续不受影响（不回归）。"""
    eng = _engine(store=_Store([_handoff()]))
    out = _attach(eng, claim=_issue(eng))
    assert out["attached"] is True, out


def test_model_policy_unresolvable_effective_model_is_fail_closed(monkeypatch):
    """连生效模型标签都解析不出 → 拒（不冒充同模型）。"""
    eng = _engine(store=_Store([_handoff()]))
    monkeypatch.setattr(_StubEngine, "_default_model_label", lambda self: "")
    out = _attach(eng, claim=_issue(eng))
    assert out["attached"] is False and out["reason"] == "continuation_model_unknown", out
