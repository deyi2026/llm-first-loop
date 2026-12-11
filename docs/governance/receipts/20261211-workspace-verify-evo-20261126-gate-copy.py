"""EVO-20261126-3215b169 落地验证：钉死工作区 src 的全新进程验证（RULE-AI-35）。

背景：运行宿主经 PYTHONPATH 指向 .releases/<hash>/src（发布快照），且其进程
内存为旧模块——本脚本显式把工作区 src 插到 sys.path 首位，验证磁盘上的
新代码本身。对照事实：2026-11-26 15:2x 宿主旧代码对 V1 同款零 git 词只读
管道真实拒绝（exception_log 可查），新代码同输入应放行。

【2026-12-11 治理留档说明（独审 P1 回应）】本文件是 scripts/verify_evo_20261126_gate.py
的原样存证副本（EVO-20261126-3215b169 工作区实现经 RULE-AI-35 双版实测判定 main 已覆盖且
更先进，未采纳；完整 diff 见 20261211-workspace-guard-evo20261126-diff.patch）。原样保留含
原路径语义：下方 _WS_SRC=parent.parent 仅在原位置 scripts/（仓库根下第 2 层）解析正确；
从本留档路径（docs/governance/receipts/，第 3 层）执行必失败（解析到 docs/governance/src）。
复跑请放回 scripts/ 或把 parent.parent 改为 parents[3]。
"""
import sys
from pathlib import Path

_WS_SRC = Path(__file__).resolve().parent.parent / "src"
sys.path.insert(0, str(_WS_SRC))

import llm_loop.core.lane_main_write_guard as g  # noqa: E402

assert Path(g.__file__).resolve().is_relative_to(_WS_SRC), (
    f"未加载工作区代码: {g.__file__}"
)

failures: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    if not cond:
        failures.append(f"{name}: {detail}")
    tag = "PASS " if cond else "FAIL "
    print(tag + name + (f" | {detail}" if detail and not cond else ""))


# V1 误拒类：零 git 词只读管道（含命令替换）→ 空动词
pipeline = (
    'find data -name "*.jsonl" -print0 | xargs -0 wc -c | sort -rn'
    ' | head -5; echo "done $(date +%H:%M)"'
)
v1 = g._git_verbs(pipeline, "/tmp")
check("V1 git-free unparseable yields no verbs", v1 == [], f"got {v1}")

# V2 词边界：digit/legitimate 不构成 git 前提
v2 = g._git_verbs("echo legitimate", "/tmp") == [] and g._git_verbs(
    "echo digit", "/tmp"
) == []
check("V2 word boundary not matched inside words", v2)

# V3 真阳性：含 git 不可解析命令保持哨兵 + 哨兵原因外传
seen: list[str] = []
v3 = g._git_verbs("git commit -m 'x", "/tmp", sentinel_reason=seen)
check(
    "V3 sentinel preserved + reason recorded",
    v3 == [("commit", [], "")] and bool(seen),
    f"verbs={v3} reason={seen}",
)

# V4 回执可观测性：规则 id/命中片段/哨兵原因/命令摘要哈希
receipt = g.format_denial_receipt(
    {
        "reason": "lane_main_write_conflict",
        "reason_code": "main_commit_other_lane",
        "detail": "命令含 git commit 目标 main。",
        "matched": "git commit @目标未知(保守当main)",
        "sentinel": seen[0] if seen else None,
        "command_sha256_12": "aabbccddeeff",
    }
)
needles = (
    "lane_main_write_conflict/main_commit_other_lane",
    "命中: git commit",
    "哨兵原因: ",
    "命令摘要: aabbccddeeff",
)
check(
    "V4 receipt observability",
    all(s in receipt for s in needles),
    receipt,
)

print("RESULT:", "ALL PASS" if not failures else f"{len(failures)} FAILED")
raise SystemExit(1 if failures else 0)
