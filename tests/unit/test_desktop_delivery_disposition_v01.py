# EVO-20261128-e9aa6f51 R1/R3 + d3ffc7fa M1-M5 + ec93bc32 D1/D2/D4 可证伪性套件。
"""红→绿契约：R3.3 穷举表 + R3.2 lying backend + 构造期不变量 + D1/D2 验收。

- R3.3：delivery_disposition 派生表 2(attempted)×3(dispatch)×3(effect)
  ×4(verification)×3(verified)×3(basis) 全组合逐格断言（oracle=提案 M1 修正表的
  独立转写）。effect=confirmed 且 verification!=passed 的格子：D4 构造期拒绝
  （断言3），可构造的组合全部派生对账；不可构造组合的派生防御由
  test_defensive_invariant_downgrade_leaves_original_fields 以绕过构造方式覆盖。
- 断言1：retry_safe 只由 disposition 推导（not_attempted/not_delivered ⟺ True）。
- 断言2（T-05）：dispatch_state=dispatched 绝不折叠为 not_attempted/not_delivered。
- D4：非法取值/矛盾组合在构造期被拒；合法裸 str 归一为枚举（既有断言兼容）。
- D2：act_outcome_from_ax_err 未知码 → BACKEND_ERROR，已知码 → AX_UNAVAILABLE。
- D1：AXPress 抛异常 → 「结果不可判定（可能已投递）」，不得出现「未投递成功」。
- M8：dry_run/失败/成功的 payload 与审计均带 delivery_disposition/
  delivery_retry_safe；D3 验收：回执 dispatch_state 旁可读 dispatch_basis。
- R3.2：lying backend（自称 ok=True+verified=True+confirmed）遇 post 观测失效
  → 处置降级 delivery_uncertain（不声称 delivered_verified）。
"""
from __future__ import annotations

import hashlib
import itertools
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import pytest
from test_desktop_operate_actoutcome_v01 import FakeOutcomeBackend, _runner

from llm_loop.desktop import macos_actuate
from llm_loop.desktop.models import (
    ActOutcome,
    DeliveryDisposition,
    DesktopErrorCode,
    DispatchBasis,
    DispatchState,
    derive_delivery_disposition,
)

# ── R3.3：派生表穷举（oracle 为提案 M1 修正表的独立转写）───────────────────


def _oracle(attempted, dispatch, effect, verification, verified, basis):
    """提案 M1 修正表的直接转写（独立于 models.py 实现，用于逐格对账）。"""
    if attempted is False:
        return DeliveryDisposition.NOT_ATTEMPTED, True
    if dispatch == DispatchState.NOT_DISPATCHED:
        return DeliveryDisposition.NOT_DELIVERED, True
    if dispatch == DispatchState.UNKNOWN:
        return DeliveryDisposition.DELIVERY_UNCERTAIN, False
    # dispatched：
    if basis in (None, DispatchBasis.EVENT_POSTED_UNVERIFIED):
        return DeliveryDisposition.DELIVERY_UNCERTAIN, False  # M2：HID/无依据
    if effect == "unknown":
        return DeliveryDisposition.DELIVERY_UNCERTAIN, False  # M1 缺口
    if effect == "not_observed":
        return DeliveryDisposition.DELIVERED_UNVERIFIED, False
    # confirmed：
    if verified is True and verification == "passed":
        return DeliveryDisposition.DELIVERED_VERIFIED, False
    return DeliveryDisposition.UNKNOWN, False  # 断言3/4 防御


def test_r33_derivation_exhaustive_grid():
    combos = itertools.product(
        (True, False),                      # attempted
        tuple(DispatchState),               # 3
        ("confirmed", "unknown", "not_observed"),  # 3
        ("passed", "failed", "unavailable", "not_requested"),  # 4
        (True, False, None),                # verified
        (DispatchBasis.AX_ACCEPTED, DispatchBasis.EVENT_POSTED_UNVERIFIED, None),  # 3
    )
    checked = constructed = rejected = 0
    for attempted, dispatch, effect, verification, verified, basis in combos:
        try:
            outcome = ActOutcome(
                ok=dispatch is not DispatchState.NOT_DISPATCHED,
                dispatch_state=dispatch,
                effect_state=effect,
                verification_state=verification,
                verified=verified,
                dispatch_basis=basis,
                attempted=attempted,
            )
        except ValueError:
            # D4 构造期拒绝（断言3：confirmed 必须配 verification=passed）。
            assert effect == "confirmed" and verification != "passed"
            rejected += 1
            continue
        constructed += 1
        result = derive_delivery_disposition(outcome)
        want_disposition, want_retry = _oracle(
            attempted, dispatch, effect, verification, verified, basis
        )
        assert result.disposition is want_disposition, (
            attempted, dispatch, effect, verification, verified, basis)
        assert result.retry_safe is want_retry
        # 断言1：retry_safe 只由 disposition 推导。
        assert result.retry_safe is (
            result.disposition in (DeliveryDisposition.NOT_ATTEMPTED, DeliveryDisposition.NOT_DELIVERED)
        )
        # 断言2（T-05）：dispatched 绝不折叠为「未发生」。
        if dispatch is DispatchState.DISPATCHED and attempted:
            assert result.disposition not in (
                DeliveryDisposition.NOT_ATTEMPTED, DeliveryDisposition.NOT_DELIVERED,
            )
        checked += 1
    assert checked == constructed
    assert rejected > 0  # 构造期拒绝确实存在且被验证
    assert checked + rejected == 2 * 3 * 3 * 4 * 3 * 3


def test_construction_rejects_illegal_vocab_and_contradictions():
    with pytest.raises(ValueError):
        ActOutcome(ok=False, dispatch_state="unknwon")  # 拼写错误构造期拒绝
    with pytest.raises(ValueError):
        ActOutcome(ok=False, dispatch_basis="ax_accapted")
    with pytest.raises(ValueError):
        ActOutcome(ok=True, dispatch_state="not_dispatched")  # 矛盾组合
    with pytest.raises(ValueError):
        ActOutcome(  # confirmed 却 verification=failed
            ok=False, dispatch_state="dispatched",
            effect_state="confirmed", verification_state="failed",
        )
    # 合法裸 str 归一为枚举（既有构造点/断言兼容）。
    outcome = ActOutcome(ok=True, dispatch_state="dispatched")
    assert outcome.dispatch_state == "dispatched"
    assert outcome.dispatch_state is DispatchState.DISPATCHED
    assert json.dumps({"d": outcome.dispatch_state}) == '{"d": "dispatched"}'


def test_d2_ax_err_mapping_uses_ax_error_to_code_contract():
    outcome = macos_actuate.act_outcome_from_ax_err(-99999, "AXPress")
    assert outcome.error is DesktopErrorCode.BACKEND_ERROR  # 未知码
    assert "AX 调用返回错误码 -99999" in (outcome.detail or "")
    known = macos_actuate.act_outcome_from_ax_err(-25211, "AXPress")
    assert known.error is DesktopErrorCode.AX_UNAVAILABLE
    assert "kAXErrorAPIDisabled" in (known.detail or "")
    ok = macos_actuate.act_outcome_from_ax_err(0, "AXPress")
    assert ok.ok and ok.dispatch_state == "dispatched"
    assert ok.dispatch_basis is DispatchBasis.AX_ACCEPTED


def test_d1_axpress_exception_is_uncertain_not_not_delivered(monkeypatch, tmp_path):
    doc = tmp_path / "doc.txt"
    doc.write_bytes(b"hello")
    pre_sha = hashlib.sha256(b"hello").hexdigest()
    from test_desktop_operate_actoutcome_v01 import _window

    from llm_loop.desktop.backend_macos import MacOSDesktopBackend

    monkeypatch.setattr(macos_actuate, "_xcode_focused_window_matches", lambda w: True)
    monkeypatch.setattr(
        macos_actuate, "_xcode_live_document_path", lambda w, r: str(doc)
    )
    monkeypatch.setattr(
        macos_actuate, "_xcode_press_exact_save_menu",
        lambda w: (-1, "xcode_save_press_uncertain"),
    )

    class _FakeEl:
        def release(self):
            return None

    monkeypatch.setattr(
        macos_actuate, "resolve_element_by_axref", lambda w, r: (_FakeEl(), None)
    )
    monkeypatch.setattr(macos_actuate, "ax_read_value_string", lambda el: "hello")

    window = _window(bundle_id="com.apple.dt.xcode", app="Xcode", title="doc")
    outcome = MacOSDesktopBackend().act_save_document(window, "0.1", str(doc), pre_sha)
    assert outcome.ok is False
    assert outcome.dispatch_state == "unknown"
    assert outcome.effect_state == "unknown"
    assert "结果不可判定" in (outcome.detail or "")
    assert "可能已投递" in (outcome.detail or "")
    assert "xcode_save_press_uncertain" in (outcome.detail or "")  # reason 原文保留
    assert "未投递成功" not in (outcome.detail or "")
    assert outcome.dispatch_state != "not_dispatched"
    derived = derive_delivery_disposition(outcome)
    assert derived.disposition is DeliveryDisposition.DELIVERY_UNCERTAIN
    assert derived.retry_safe is False


# ── 工具链：M3/M8/D3 验收（观测值 + 四处写入点）──────────────────────────


def _click_point_kwargs(**extra):
    return {"do": "click", "window_id": 101, "target": {"point": {"x": 100.0, "y": 300.0}}, **extra}


def test_m3_hid_point_receipt_uses_observed_dispatch_and_basis():
    backend = FakeOutcomeBackend(set_value_outcome=ActOutcome(ok=True))
    rows: list[dict] = []
    run, _reg = _runner(backend, rows)
    dry = run(**_click_point_kwargs(dry_run=True))
    payload = run(**_click_point_kwargs(dry_run=False, confirm_token=dry["confirm_token"]))
    assert payload["applied"] is True
    # M3：观测值（fake 如实声明 dispatched/event_posted_unverified）。
    assert payload["dispatch_state"] == "dispatched"
    assert payload["dispatch_basis"] == "event_posted_unverified"  # D3 验收
    # M2：HID 通道派生 delivery_uncertain，不得声称已投递。
    assert payload["delivery_disposition"] == "delivery_uncertain"
    assert payload["delivery_retry_safe"] is False
    row = rows[-1]
    assert row["delivery_disposition"] == "delivery_uncertain"
    assert row["delivery_retry_safe"] is False
    assert row["dispatch_basis"] == "event_posted_unverified"


def test_m8_ax_click_derives_delivered_unverified_and_dry_run_not_attempted():
    backend = FakeOutcomeBackend(set_value_outcome=ActOutcome(ok=True))
    rows: list[dict] = []
    run, _reg = _runner(backend, rows)
    kwargs = {"do": "click", "window_id": 101, "target": {"ax_ref": "0.0"}}
    dry = run(**kwargs, dry_run=True)
    assert dry["delivery_disposition"] == "not_attempted"  # §2.5：dry_run 走同一派生点
    assert dry["delivery_retry_safe"] is True
    payload = run(**kwargs, dry_run=False, confirm_token=dry["confirm_token"])
    assert payload["delivery_disposition"] == "delivered_unverified"
    assert payload["delivery_retry_safe"] is False
    assert payload["dispatch_basis"] == "ax_accepted"


def test_m8_failure_receipts_carry_delivery_fields_and_t05_recovery():
    # 回读不一致：ok=False + dispatched + effect unknown（写入已发生、未确认）。
    outcome = ActOutcome(
        ok=False, error=DesktopErrorCode.BACKEND_ERROR,
        dispatch_state="dispatched", effect_state="unknown",
        verification_state="failed", verification_reason="readback_mismatch",
        dispatch_basis="ax_accepted",
    )
    backend = FakeOutcomeBackend(set_value_outcome=outcome)
    rows: list[dict] = []
    run, _reg = _runner(backend, rows)
    kwargs = {"do": "type", "window_id": 101, "target": {"ax_ref": "0.1"}, "text": "hi"}
    dry = run(**kwargs, dry_run=True)
    payload = run(**kwargs, dry_run=False, confirm_token=dry["confirm_token"])
    assert payload["applied"] is None  # §5.8：不可判定不折叠为 false
    assert payload["delivery_disposition"] == "delivery_uncertain"
    assert payload["delivery_retry_safe"] is False
    # R1-c：recovery.automatic_retry 与 retry_safe 同源（此处恒 False）。
    assert payload["recovery"]["automatic_retry"] is False
    row = rows[-1]
    assert row["delivery_disposition"] == "delivery_uncertain"
    assert row["dispatch_state"] == "dispatched"  # 投递证据保留


def test_not_delivered_failure_is_retry_safe():
    outcome = ActOutcome(
        ok=False, error=DesktopErrorCode.AX_REF_NOT_FOUND,
        detail="ax_ref 在当前 AX 树中不存在（目标已变化）",
        dispatch_state="not_dispatched", attempted=False,
    )
    backend = FakeOutcomeBackend(set_value_outcome=outcome)
    rows: list[dict] = []
    run, _reg = _runner(backend, rows)
    kwargs = {"do": "type", "window_id": 101, "target": {"ax_ref": "0.1"}, "text": "hi"}
    dry = run(**kwargs, dry_run=True)
    payload = run(**kwargs, dry_run=False, confirm_token=dry["confirm_token"])
    assert payload["applied"] is False
    assert payload["delivery_disposition"] == "not_attempted"  # attempted=False
    assert payload["delivery_retry_safe"] is True


def test_r32_lying_backend_downgraded_by_post_observation():
    # lying backend：自称 ok=True + verified=True + confirmed（AX 通道）。
    liar = ActOutcome(
        ok=True, verified=True, dispatch_state="dispatched",
        effect_state="confirmed", verification_state="passed",
        dispatch_basis="ax_accepted",
    )

    class _PostUnavailableBackend(FakeOutcomeBackend):
        def ax_snapshot(self, window, depth, node_limit):
            from llm_loop.desktop.models import AxView

            if self.act_calls:
                return AxView(available=False, failure="ax_unavailable")
            return super().ax_snapshot(window, depth, node_limit)

    backend = _PostUnavailableBackend(set_value_outcome=liar)
    rows: list[dict] = []
    run, _reg = _runner(backend, rows)
    kwargs = {"do": "type", "window_id": 101, "target": {"ax_ref": "0.1"}, "text": "hi"}
    dry = run(**kwargs, dry_run=True)
    payload = run(**kwargs, dry_run=False, confirm_token=dry["confirm_token"])
    # post 观测失效 → 回执 effect=unknown 压过谎言 → 处置降级 delivery_uncertain，
    # 绝不声称 delivered_verified（R3.2：独立校验确有约束力）。
    assert payload["effect_state"] == "unknown"
    assert payload["delivery_disposition"] == "delivery_uncertain"
    assert payload["delivery_retry_safe"] is False
    assert payload["verification"]["state"] == "passed"  # 回执证据保留、不因降级抹除


def test_defensive_invariant_downgrade_leaves_original_fields():
    # 绕过 __post_init__ 造出矛盾组合（模拟非构造路径）→ 派生降级 unknown + 留痕位。
    outcome = ActOutcome(
        ok=False, dispatch_state="dispatched", effect_state="not_observed",
        verification_state="not_requested", dispatch_basis="ax_accepted",
    )
    object.__setattr__(outcome, "effect_state", "confirmed")
    object.__setattr__(outcome, "verification_state", "failed")
    result = derive_delivery_disposition(outcome)
    assert result.disposition is DeliveryDisposition.UNKNOWN
    assert result.retry_safe is False
    assert result.invariant_violated is True
    assert outcome.effect_state == "confirmed"  # 断言5：不改三段原值
    assert outcome.verification_state == "failed"


def test_post_observed_effect_overrides_backend_claim():
    # §2.4 责任矩阵直测：backend 自称 confirmed，工具层观测 not_observed（click
    # 无回读）→ 处置按观测值落 delivered_unverified，不因自称升格 verified。
    outcome = ActOutcome(
        ok=True, dispatch_state="dispatched", effect_state="confirmed",
        verification_state="passed", verified=True, dispatch_basis="ax_accepted",
    )
    backend = FakeOutcomeBackend(set_value_outcome=outcome)
    rows: list[dict] = []
    run, _reg = _runner(backend, rows)
    kwargs = {"do": "click", "window_id": 101, "target": {"ax_ref": "0.0"}}
    dry = run(**kwargs, dry_run=True)
    payload = run(**kwargs, dry_run=False, confirm_token=dry["confirm_token"])
    assert payload["effect_state"] == "not_observed"  # 工具层观测（click 无回读）
    assert payload["delivery_disposition"] == "delivered_unverified"
    assert payload["delivery_retry_safe"] is False
