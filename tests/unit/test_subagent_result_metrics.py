"""EVO-20261224-214169cf: cache-hit / wall-clock passthrough on SubAgentResult.

B3 benchmark contract consumes cache_hit_tokens (int, 0=unprovided) and
wall_seconds (float|None=unmeasured). This suite pins the serialization
round-trip so settlement receipts keep carrying both fields.
"""
from __future__ import annotations

from llm_loop.subagent.runner import SubAgentRunner, SubAgentResult


def test_result_payload_carries_cache_and_wall_fields() -> None:
    result = SubAgentResult(
        final_answer="done",
        outcome="completed",
        rounds=3,
        tokens_in=100,
        tokens_out=20,
        cache_hit_tokens=77,
        wall_seconds=12.345,
    )
    payload = SubAgentRunner._result_payload(result)
    assert payload["cache_hit_tokens"] == 77
    assert payload["wall_seconds"] == 12.345


def test_result_payload_defaults_are_unmeasured_not_zero_wall() -> None:
    payload = SubAgentRunner._result_payload(SubAgentResult(final_answer="x"))
    assert payload["cache_hit_tokens"] == 0
    assert payload["wall_seconds"] is None


def test_result_round_trip_preserves_cache_and_wall() -> None:
    original = SubAgentResult(
        final_answer="ok",
        outcome="completed",
        rounds=2,
        tokens_in=50,
        tokens_out=10,
        cache_hit_tokens=33,
        wall_seconds=1.25,
    )
    restored = SubAgentRunner._result_from_payload(
        SubAgentRunner._result_payload(original)
    )
    assert restored.cache_hit_tokens == 33
    assert restored.wall_seconds == 1.25


def test_result_round_trip_tolerates_missing_fields() -> None:
    restored = SubAgentRunner._result_from_payload({"final_answer": "legacy"})
    assert restored.cache_hit_tokens == 0
    assert restored.wall_seconds is None


def test_wall_seconds_is_a_dataclass_field_construction_regression() -> None:
    """P0 误判回归锁（reviewer subagent_2f5fd6ae95a4/cdc7370694e0 均把
    SubAgentResult 构造中的 wall_seconds= 误读为 _execute_subagent 调用参数；
    原文实证：L1585-1594 调用参数列表不含 wall_seconds，L1604 位于 except 分支
    的 SubAgentResult 构造内，签名与全部调用点均无该 kwarg，构造路径合法）。"""
    built = SubAgentResult(
        final_answer="probe",
        outcome="failed",
        depth=0,
        model_role="main",
        model_attempts=[],
        wall_seconds=1.5,
    )
    assert built.wall_seconds == 1.5
    assert built.cache_hit_tokens == 0
    import dataclasses

    field_names = {f.name for f in dataclasses.fields(SubAgentResult)}
    assert {"wall_seconds", "cache_hit_tokens"} <= field_names
