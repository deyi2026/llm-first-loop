"""checkpoint decision 记录（RULE-AI-39）单测。"""

from types import SimpleNamespace

import pytest

from llm_loop.introspection.goal import GoalStore, normalize_decision


def _store(tmp_path):
    return GoalStore(str(tmp_path))


def test_checkpoint_decision_persisted_and_returned(tmp_path):
    s = _store(tmp_path)
    g = s.create("决策记录测试", session_id="s1")
    decision = {
        "kind": "material",
        "question": "使用方案 A 还是方案 B",
        "options": [
            {"label": "方案 A", "tradeoff": "改动小但需兼容"},
            {"label": "方案 B", "tradeoff": "更干净但影响面大"},
        ],
        "chosen": "方案 A",
        "reason": "改动小且可回退，能用当前测试覆盖",
        "reversible": True,
        "basis_refs": ["evidence://v1/abc"],
        "needs_human": False,
    }
    upd = s.checkpoint(g.id, what="做出架构选择", decision=decision)
    assert upd is not None
    cp = upd["checkpoints"][-1]
    assert cp["decision"]["kind"] == "material"
    assert cp["decision"]["chosen"] == "方案 A"
    assert cp["decision"]["options"][0]["label"] == "方案 A"
    got = s.get(g.id)
    assert got["checkpoints"][-1]["decision"]["basis_refs"] == ["evidence://v1/abc"]


def test_checkpoint_without_decision_remains_compatible(tmp_path):
    s = _store(tmp_path)
    g = s.create("兼容测试", session_id="s1")
    upd = s.checkpoint(g.id, what="普通里程碑")
    assert upd is not None
    assert "decision" not in upd["checkpoints"][-1]


def test_boundary_decision_requires_needs_human(tmp_path):
    s = _store(tmp_path)
    g = s.create("边界决策测试", session_id="s1")
    base = {
        "kind": "boundary",
        "question": "需要用户提供验证码",
        "chosen": "停下请求最小人工动作",
        "reason": "验证码属于不可自动化边界",
    }
    with pytest.raises(ValueError):
        s.checkpoint(g.id, what="x", decision={**base, "needs_human": False})
    upd = s.checkpoint(
        g.id,
        what="x",
        decision={**base, "needs_human": True, "reversible": False},
    )
    assert upd["checkpoints"][-1]["decision"]["needs_human"] is True


@pytest.mark.parametrize(
    "bad",
    [
        {"kind": "other", "question": "q", "chosen": "c", "reason": "r"},
        {"kind": "routine", "question": "", "chosen": "c", "reason": "r"},
        {"kind": "routine", "question": "q", "chosen": "c", "reason": "r", "needs_human": True},
        {"kind": "routine", "question": "q", "chosen": "c", "reason": "r", "unknown": 1},
        {"kind": "routine", "question": "q", "chosen": "c", "reason": "r", "basis_refs": ["http://x"]},
        {"kind": "routine", "question": "q", "chosen": "c", "reason": "r", "options": [{"label": "", "tradeoff": "x"}]},
        {"kind": "routine", "question": "q", "chosen": "c", "reason": "r", "reversible": "yes"},
    ],
)
def test_invalid_decision_rejected(bad):
    with pytest.raises(ValueError):
        normalize_decision(bad)


def test_checkpoint_tool_passes_decision_and_rejects_invalid(tmp_path):
    from llm_loop.core.run_context import current_session_id as _sid
    from llm_loop.introspection.tools_goal import run_checkpoint_goal

    store = _store(tmp_path)
    goal = store.create("工具层决策测试", session_id="s1")
    host = SimpleNamespace(audit_dir=tmp_path)
    ctx = SimpleNamespace(session_id="s1")
    token = _sid.set("s1")
    try:
        ok = run_checkpoint_goal(
            ctx,
            host,
            {
                "goal_id": goal.id,
                "what": "记录重要决策",
                "decision": {
                    "kind": "material",
                    "question": "选 A 还是 B",
                    "chosen": "A",
                    "reason": "当前证据支持 A",
                },
            },
        )
        assert ok.status.value == "success"
        bad = run_checkpoint_goal(
            ctx,
            host,
            {
                "goal_id": goal.id,
                "what": "非法决策",
                "decision": {"kind": "routine", "question": "q", "chosen": "c", "reason": "r", "needs_human": True},
            },
        )
        assert bad.status.value == "failure"
    finally:
        _sid.reset(token)
