"""D21: reviewer wire budget for the read-only reviewer domain.

Real defect (B37/B38 formal independent review, batch1): the Host verify
issuer spawns its reviewer ``review_isolated=True`` with
``required_tools=["read_file", "search_files"]`` (host_verify_issuer
``_READ_ONLY_TOOLS``). ``_is_reviewer_wire`` required an EMPTY tool scope, so
the measured composition estimator never applied and the registry's
Chinese-mixed 0.6 chars/token priced the whole ASCII-heavy wire. R1-R3
succeeded at 348277/489898/498503 wire chars; R4 (539617 chars, 52 read-only
tool receipts) was refused by the local pre-send check even though the real
prompt tokens for R1-R3 (367647 over 1336678 chars = ~3.636 chars/token) fit
GLM's 1M window with a 65536 output reserve.

Scope of the fix under test: ONLY a ``review_isolated`` child whose wire tool
scope stays inside the existing strict read-only domain (empty, or only
``read_file`` / ``search_files``). Physical window, output reserve, provider
input limit, tool-schema reservation and the 0.9 headroom stay unchanged; the
CJK class ratio stays conservative; anything unparseable or out of domain
fails closed to the registry ratio.
"""

from __future__ import annotations

import json
import math
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from llm_loop.core.message import dict_wire_chars
from llm_loop.subagent import runner as runner_mod
from llm_loop.subagent.runner import SubAgentRunner, _wire_chars_per_token

GLM_WINDOW = 1_000_000
GLM_OUTPUT_RESERVE = 65_536
REGISTRY_RATIO = 0.6

# R4 of the real formal review (B38): 539617 wire chars, 52 read-only receipts.
R4_WIRE_CHARS = 539_617


def _read_only_tools() -> list[dict]:
    return [
        {
            "type": "function",
            "function": {
                "name": "read_file",
                "description": "读取本地文本文件或 artifact://v1/... snapshot。" * 6,
                "parameters": {
                    "type": "object",
                    "properties": {"path": {"type": "string"}, "snapshot": {"type": "boolean"}},
                    "required": ["path"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "search_files",
                "description": "按文件名/glob 或内容搜索当前工作区。" * 6,
                "parameters": {
                    "type": "object",
                    "properties": {
                        "pattern": {"type": "string"},
                        "content": {"type": "string"},
                        "root": {"type": "string"},
                    },
                },
            },
        },
    ]


def _wire_item(wire: dict) -> SimpleNamespace:
    return SimpleNamespace(to_llm_dict=lambda: wire)


def _session(wire: list[dict], session_id: str = "child-review") -> SimpleNamespace:
    return SimpleNamespace(messages=[_wire_item(w) for w in wire], session_id=session_id)


def _r4_equivalent_wire(total_chars: int = R4_WIRE_CHARS) -> list[dict]:
    """R4-equivalent mixed wire: CJK task + ASCII receipts + CJK reasoning."""
    wire: list[dict] = [
        {"role": "user", "content": "[独立审查] 核对冻结材料并只输出 JSON。" * 120},
    ]
    for index in range(52):
        wire.append(
            {
                "role": "assistant",
                "content": "",
                "reasoning_content": "先读文件再逐项核对。" * 20,
                "tool_calls": [
                    {
                        "id": f"call-{index}",
                        "type": "function",
                        "function": {
                            "name": "read_file",
                            "arguments": json.dumps(
                                {"path": f"src/llm_loop/mod_{index}.py", "snapshot": True}
                            ),
                        },
                    }
                ],
            }
        )
        wire.append(
            {
                "role": "tool",
                "name": "read_file",
                "tool_call_id": f"call-{index}",
                "content": "def handler():\n    return 1\n" * 300,
            }
        )
    measured = sum(dict_wire_chars(m) for m in wire)
    assert measured < total_chars, f"base wire {measured} already exceeds {total_chars}"
    wire[-1]["content"] += "x" * (total_chars - measured)
    assert sum(dict_wire_chars(m) for m in wire) == total_chars
    return wire


def _stub(
    *,
    limits=(GLM_WINDOW, None, REGISTRY_RATIO),
    review_isolated: bool = True,
    handles: bool = True,
    archive_store: object | None = None,
) -> SimpleNamespace:
    stub = SimpleNamespace(
        _context_limits_resolver=(lambda _label: limits) if limits is not None else None,
        _archive_store=archive_store,
        _handles=(
            {"child-review": SimpleNamespace(review_isolated=review_isolated)}
            if handles
            else {}
        ),
    )
    stub._is_reviewer_wire = SubAgentRunner._is_reviewer_wire.__get__(stub)
    return stub


def _bounded(
    stub: SimpleNamespace,
    wire: list[dict],
    *,
    tools: list[dict] | None = None,
    max_tokens: int = GLM_OUTPUT_RESERVE,
    session_id: str = "child-review",
) -> tuple[list[dict], str]:
    return SubAgentRunner._bounded_child_wire(
        stub,
        _session(wire, session_id=session_id),
        llm=SimpleNamespace(max_tokens=max_tokens),
        model_label="glm/glm-5.3",
        tools=_read_only_tools() if tools is None else tools,
        archived_once=set(),
    )



@contextmanager
def _reservation_spy():
    """Capture the exact kwargs ``_bounded_child_wire`` hands the budget math."""
    from llm_loop.core.loop.engine_services import token_budget

    real = token_budget.reserve_history_after_tools
    seen: dict[str, object] = {}

    def spy(**kwargs: object) -> object:
        seen.update(kwargs)
        return real(**kwargs)

    with patch.object(token_budget, "reserve_history_after_tools", spy):
        yield seen


# ---------------------------------------------------------------------------
# 1) R4-equivalent load: the real defect
# ---------------------------------------------------------------------------


def test_r4_equivalent_read_only_reviewer_wire_is_admitted() -> None:
    wire = _r4_equivalent_wire()
    out, failure = _bounded(_stub(), wire)
    assert failure == "", f"R4-equivalent reviewer wire must be admitted, got {failure!r}"
    assert out == wire


def test_admitted_reviewer_wire_loses_no_message_or_tool_receipt() -> None:
    wire = _r4_equivalent_wire()
    out, failure = _bounded(_stub(), wire)
    assert failure == ""
    assert len(out) == len(wire)
    assert sum(dict_wire_chars(m) for m in out) == R4_WIRE_CHARS
    # every one of the 52 read-only tool receipts survives byte-exact
    assert sum(1 for m in out if m.get("role") == "tool") == 52
    assert out == wire


def test_r4_estimate_stays_conservative_against_real_usage() -> None:
    """B38 measured ~3.636 chars/token on R1-R3; the estimate must charge MORE."""
    wire = _r4_equivalent_wire()
    ratio = _wire_chars_per_token(wire, REGISTRY_RATIO)
    assert ratio < 3.636, "estimate must not be more permissive than real usage"
    assert ratio > REGISTRY_RATIO


# ---------------------------------------------------------------------------
# 2) Domain boundary: only review_isolated + strict read-only scope
# ---------------------------------------------------------------------------


def test_non_reviewer_child_keeps_registry_ratio() -> None:
    wire = _r4_equivalent_wire()
    with _reservation_spy() as seen:
        _bounded(_stub(review_isolated=False), wire)
    assert seen["projection_chars_per_token"] == REGISTRY_RATIO


@pytest.mark.parametrize("extra", ["search_archive", "execute_command", "read_evidence"])
def test_reviewer_wire_outside_read_only_domain_keeps_registry_ratio(extra: str) -> None:
    wire = _r4_equivalent_wire()
    tools = _read_only_tools() + [
        {"type": "function", "function": {"name": extra, "parameters": {}}}
    ]
    with _reservation_spy() as seen:
        _bounded(_stub(), wire, tools=tools)
    assert seen["projection_chars_per_token"] == REGISTRY_RATIO


@pytest.mark.parametrize(
    "bad_tool",
    [
        "not-a-dict",
        {"type": "function"},
        {"type": "function", "function": {"name": 42}},
        {"type": "function", "function": None},
        {"function": {"name": ""}},
    ],
)
def test_unparseable_tool_entry_fails_closed_to_registry(bad_tool: object) -> None:
    wire = _r4_equivalent_wire()
    with _reservation_spy() as seen:
        _bounded(_stub(), wire, tools=[bad_tool])
    assert seen["projection_chars_per_token"] == REGISTRY_RATIO


def test_missing_handle_fails_closed_to_registry() -> None:
    wire = _r4_equivalent_wire()
    with _reservation_spy() as seen:
        _bounded(_stub(handles=False), wire)
    assert seen["projection_chars_per_token"] == REGISTRY_RATIO


def test_handle_of_another_session_fails_closed_to_registry() -> None:
    wire = _r4_equivalent_wire()
    with _reservation_spy() as seen:
        _bounded(_stub(), wire, session_id="some-other-child")
    assert seen["projection_chars_per_token"] == REGISTRY_RATIO


def test_reviewer_probe_failure_never_widens() -> None:
    """A raising probe must leave the registry ratio untouched."""
    wire = _r4_equivalent_wire()
    stub = _stub()

    def boom(_sess: object, _tools: object) -> bool:
        raise RuntimeError("probe exploded")

    stub._is_reviewer_wire = boom
    with _reservation_spy() as seen:
        _bounded(stub, wire)
    assert seen["projection_chars_per_token"] == REGISTRY_RATIO


def test_toolless_reviewer_wire_still_uses_composition() -> None:
    """Existing EVO-20261023-fc5c34b9 behaviour must not regress."""
    wire = _r4_equivalent_wire()
    out, failure = _bounded(_stub(), wire, tools=[])
    assert failure == ""
    assert out == wire


# ---------------------------------------------------------------------------
# 3) Real over-limit still rejected; CJK stays conservative
# ---------------------------------------------------------------------------


def test_genuinely_oversized_reviewer_wire_is_still_rejected() -> None:
    wire = [{"role": "user", "content": "x" * 3_000_000}]
    out, failure = _bounded(_stub(), wire)
    assert out == []
    assert "拒绝静默截断" in failure


def test_cjk_only_reviewer_wire_uses_measured_cjk_ratio() -> None:
    wire = [{"role": "user", "content": "中" * 1_000_000}]
    out, failure = _bounded(_stub(), wire)
    assert failure == ""
    assert out == wire
    assert _wire_chars_per_token(wire, REGISTRY_RATIO) == pytest.approx(1.432, rel=1e-3)


def test_cjk_over_limit_reviewer_wire_still_rejected() -> None:
    wire = [{"role": "user", "content": "中" * 1_400_000}]
    out, failure = _bounded(_stub(), wire)
    assert out == []
    assert "拒绝静默截断" in failure


def test_output_reserve_and_physical_window_still_bind() -> None:
    wire = _r4_equivalent_wire()
    out, failure = _bounded(_stub(), wire, max_tokens=GLM_WINDOW)
    assert out == []
    assert failure == "输出预留已占满该模型的物理窗口"


def test_provider_input_limit_still_binds_under_the_estimator() -> None:
    wire = _r4_equivalent_wire()
    stub = _stub(limits=(GLM_WINDOW, 100_000, REGISTRY_RATIO))
    out, failure = _bounded(stub, wire)
    assert out == []
    assert "拒绝静默截断" in failure


def test_registry_ratio_floor_still_binds() -> None:
    """A registry denser than the measurement keeps the registry rate."""
    wire = [{"role": "user", "content": "x" * 10_000}]
    assert _wire_chars_per_token(wire, 3.0) == pytest.approx(3.0, rel=1e-6)


# ---------------------------------------------------------------------------
# 4) Tool-schema reservation keeps the registry rate
# ---------------------------------------------------------------------------


def test_tool_schema_reserve_stays_at_registry_ratio() -> None:
    wire = _r4_equivalent_wire()
    with _reservation_spy() as seen:
        _bounded(_stub(), wire)
    chars = seen["tool_schema_chars"]
    assert isinstance(chars, int)
    assert seen["tool_schema_tokens"] == math.ceil(chars / REGISTRY_RATIO)
    # history is still priced with the measured composition ratio
    assert seen["projection_chars_per_token"] == pytest.approx(
        _wire_chars_per_token(wire, REGISTRY_RATIO)
    )


def test_non_reviewer_tool_schema_reserve_unchanged() -> None:
    with _reservation_spy() as seen:
        _bounded(_stub(review_isolated=False), _r4_equivalent_wire())
    assert seen["tool_schema_tokens"] is None
    assert seen["projection_chars_per_token"] == REGISTRY_RATIO


# ---------------------------------------------------------------------------
# 5) The estimator must measure the same volume the budget compares
# ---------------------------------------------------------------------------


def _mixed_payload_wire() -> list[dict]:
    return [
        {"role": "user", "content": "a" * 10_000},
        {
            "role": "assistant",
            "content": "b" * 2_000,
            "reasoning_content": "中" * 10_000,
            "tool_calls": [
                {
                    "id": "c1",
                    "type": "function",
                    "function": {"name": "read_file", "arguments": json.dumps({"path": "x"})},
                }
            ],
        },
        {
            "role": "assistant",
            "content": "",
            "_provider_replay": {"fields": {"reasoning_details": [{"text": "中" * 500}]}},
        },
        {"role": "tool", "tool_call_id": "c1", "name": "read_file", "content": "c" * 3_000},
    ]


def test_estimator_measures_the_same_volume_as_the_budget() -> None:
    wire = _mixed_payload_wire()
    counted = sum(len(text) for m in wire for text in runner_mod._wire_measured_texts(m))
    assert counted == sum(dict_wire_chars(m) for m in wire)


def test_dense_unmeasured_payload_no_longer_under_charges() -> None:
    """ASCII content + CJK reasoning: the full-wire ratio must be denser."""
    wire = _mixed_payload_wire()
    content_only = _wire_chars_per_token(
        [{"content": "".join(str(m.get("content") or "") for m in wire)}], REGISTRY_RATIO
    )
    assert _wire_chars_per_token(wire, REGISTRY_RATIO) < content_only


def test_content_only_wire_ratio_is_unchanged() -> None:
    """No behaviour change for wires whose volume is all in ``content``."""
    assert _wire_chars_per_token([{"content": "x" * 10_000}], 0.6) > 2.0
    assert _wire_chars_per_token([{"content": "中" * 10_000}], 0.6) == pytest.approx(
        1.432, rel=1e-3
    )
    assert _wire_chars_per_token([{"content": ""}], 0.3) == pytest.approx(0.3, rel=1e-6)


# ---------------------------------------------------------------------------
# 6) Config missing -> fail closed
# ---------------------------------------------------------------------------


def test_missing_resolver_leaves_wire_unbounded_and_unchanged() -> None:
    wire = _r4_equivalent_wire()
    out, failure = _bounded(_stub(limits=None), wire)
    assert failure == ""
    assert out == wire


def test_unresolvable_limits_leave_wire_unchanged() -> None:
    wire = _r4_equivalent_wire()
    stub = _stub()
    stub._context_limits_resolver = lambda _label: None
    out, failure = _bounded(stub, wire)
    assert failure == ""
    assert out == wire


def test_zero_registry_ratio_never_widens() -> None:
    wire = _r4_equivalent_wire()
    stub = _stub(limits=(GLM_WINDOW, None, 0.0))
    out, failure = _bounded(stub, wire)
    assert failure == ""
    assert out == wire
    assert _wire_chars_per_token(wire, 0.0) == 0.0
