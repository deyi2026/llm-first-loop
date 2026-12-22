"""reasoning-only guard（dsh-reasoning-only-guard 借鉴）：提交视图剔除空 assistant 消息."""

from __future__ import annotations

from llm_loop.llm.client import drop_empty_assistant_messages


def test_drop_empty_assistant_between_turns():
    msgs = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "hello"},
        {"role": "assistant", "content": ""},
        {"role": "user", "content": "again"},
    ]
    out, dropped = drop_empty_assistant_messages(msgs)
    assert dropped == 1
    assert [m["role"] for m in out] == ["system", "user", "user"]
    assert out is not msgs
    assert len(msgs) == 4  # caller's list is not mutated


def test_keeps_assistant_with_content_tool_calls_reasoning_or_replay():
    msgs = [
        {"role": "assistant", "content": "hi"},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "1"}]},
        {"role": "assistant", "content": "", "reasoning_content": "thought"},
        {"role": "assistant", "content": "", "_provider_replay": {"fields": {}}},
        {"role": "assistant", "content": "   "},
    ]
    out, dropped = drop_empty_assistant_messages(msgs)
    assert dropped == 1  # only the whitespace-only message is zero-information
    assert len(out) == 4


def test_noop_returns_same_object_when_nothing_dropped():
    msgs = [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "yo"}]
    out, dropped = drop_empty_assistant_messages(msgs)
    assert dropped == 0
    assert out is msgs
