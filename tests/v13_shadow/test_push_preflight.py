"""V13 shadow push-preflight contract tests (positive and negative cases)."""

from __future__ import annotations

from llm_loop.tools.v13_push_preflight import (
    UPDATE_DELETE_REJECTED,
    UPDATE_FAST_FORWARD,
    UPDATE_FORCE_REJECTED,
    UPDATE_NON_FF,
    UPDATE_UP_TO_DATE,
    V13_PUSH_PREFLIGHT_ENABLED,
    PendingSetBinding,
    bind_pending_set,
    classify_update,
    push_preflight_checklist,
)

_LOCAL = "c" * 40
_REMOTE = "a" * 40
_AUTHORIZED = ("github.com/owner/repo.git",)


def test_default_off() -> None:
    assert V13_PUSH_PREFLIGHT_ENABLED is False


def test_fast_forward_is_the_only_allowed_update() -> None:
    verdict = classify_update(
        local_head=_LOCAL, remote_head=_REMOTE, ancestry_is_fast_forward=True
    )
    assert verdict == (UPDATE_FAST_FORWARD, True, None) or (
        verdict.kind == UPDATE_FAST_FORWARD
        and verdict.allowed is True
        and verdict.reason_code is None
    )


def test_update_rejection_matrix() -> None:
    cases = [
        (
            dict(local_head=_LOCAL, remote_head=_REMOTE, ancestry_is_fast_forward=False),
            UPDATE_NON_FF,
            "push_non_fast_forward",
        ),
        (
            dict(
                local_head=_LOCAL,
                remote_head=_REMOTE,
                ancestry_is_fast_forward=True,
                force=True,
            ),
            UPDATE_FORCE_REJECTED,
            "push_force_rejected",
        ),
        (
            dict(
                local_head=_LOCAL,
                remote_head=_REMOTE,
                ancestry_is_fast_forward=True,
                delete_ref=True,
            ),
            UPDATE_DELETE_REJECTED,
            "push_ref_delete_rejected",
        ),
        (
            dict(local_head=_LOCAL, remote_head=_LOCAL, ancestry_is_fast_forward=True),
            UPDATE_UP_TO_DATE,
            "push_up_to_date",
        ),
        (
            dict(local_head="", remote_head=_REMOTE, ancestry_is_fast_forward=True),
            UPDATE_NON_FF,
            "push_head_missing",
        ),
        (
            dict(local_head=_LOCAL, remote_head="", ancestry_is_fast_forward=True),
            UPDATE_NON_FF,
            "push_head_missing",
        ),
    ]
    for kwargs, kind, reason in cases:
        verdict = classify_update(**kwargs)
        assert verdict.kind == kind, kwargs
        assert verdict.allowed is False
        assert verdict.reason_code == reason


def test_pending_set_binding_is_order_independent_and_deduplicated() -> None:
    one = bind_pending_set(("c2" * 20, "c1" * 20, "c2" * 20), first_push=False)
    two = bind_pending_set(("c1" * 20, "c2" * 20), first_push=False)
    assert one.binding_digest == two.binding_digest
    assert one.commit_ids == two.commit_ids == ("c1" * 20, "c2" * 20)
    assert one.commit_count == 2
    empty = bind_pending_set((), first_push=False)
    assert empty.commit_ids == () and empty.commit_count == 0


def test_binding_digest_changes_with_membership() -> None:
    base = bind_pending_set(("a" * 40,), first_push=False)
    plus = bind_pending_set(("a" * 40, "b" * 40), first_push=False)
    assert base.binding_digest != plus.binding_digest


def _checklist(**overrides):
    defaults = dict(
        target_identity=_AUTHORIZED[0],
        authorized_targets=_AUTHORIZED,
        pending_set=bind_pending_set(("a" * 40, "b" * 40), first_push=False),
        ancestry_is_fast_forward=True,
        history_scan_passed=None,
        secrets_scan_passed=True,
        receipts_closed=True,
    )
    defaults.update(overrides)
    return push_preflight_checklist(**defaults)


def test_checklist_holds_on_each_missing_gate() -> None:
    expectations = [
        (
            dict(target_identity="git@example.com:evil/repo.git"),
            "push_target_not_authorized",
        ),
        (
            dict(pending_set=PendingSetBinding((), 0, "d", False)),
            "push_pending_set_empty",
        ),
        (dict(ancestry_is_fast_forward=False), "push_non_fast_forward"),
        (
            dict(pending_set=bind_pending_set(("a" * 40,), first_push=True)),
            "push_full_history_scan_required",
        ),
        (dict(secrets_scan_passed=False), "push_secrets_scan_failed"),
        (dict(receipts_closed=False), "push_required_receipts_missing"),
    ]
    for overrides, expected_reason in expectations:
        verdict = _checklist(**overrides)
        assert verdict.allowed is False, overrides
        assert verdict.reason_code == expected_reason, overrides


def test_checklist_first_push_requires_history_scan_before_pass() -> None:
    held = _checklist(pending_set=bind_pending_set(("a" * 40,), first_push=True))
    assert held.allowed is False
    assert held.required_actions == ("full_history_scan",)
    passed = _checklist(
        pending_set=bind_pending_set(("a" * 40,), first_push=True), history_scan_passed=True
    )
    assert passed.allowed is True
    assert passed.required_actions == ("full_history_scan",)  # evidence binding kept


def test_checklist_allows_exact_authorized_fast_forward() -> None:
    verdict = _checklist()
    assert verdict.allowed is True
    assert verdict.reason_code is None
    assert verdict.required_actions == ()
