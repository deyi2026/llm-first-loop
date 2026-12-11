---
title: 函数行数棘轮守卫：未登记函数 ≥120 行即红；守卫对未暂存改动按 HEAD 读取，复验前先 git add
scenario: "改长了 src/ 下的函数后跑全量门禁，tier0 预检在 tests/unit/test_arch_guards.py::test_function_lines_ratchet_within_baseline 失败；或重构后复验发现实测行数没变。"
root_cause: 守卫刻意只度量已暂存/已提交的现实（防把未落盘的修改当成已修）；嵌套 def 的行数计入外层函数的 AST 跨度。
solution: 用行为不变的抽取把函数降到 120 行以下（不重登记基线），改完先 git add 再复验守卫。
evidence: 2026-11-27（EVO-20261127-dd37be50）：首次全量门禁在 tier0 预检失败，报 EscalationStore.decide 实测 136 行、EscalationWaitTool.execute 实测 128 行；重构后未暂存复验仍报同样数字；git add 后 tests/unit/test_arch_guards.py 与受影响测试 209 passed，全量门禁重跑 exit 0。
tags: [ci_gate, 函数行数棘轮, test_arch_guards, git add, 重构]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-11-27T06:09:58.541658+08:00"
updated_at: "2026-11-27T06:09:58.541658+08:00"
---

两个相关事实：

1. 读源口径（test_arch_guards.py::_read_source）：`' M'`（有未暂存改动）→ 读 `git show HEAD:<rel>`；`'M '`（已暂存）→ 读工作区文件。所以工作树里的修复若没 `git add`，守卫仍按提交里的旧版本度量，失败信息里的行数不会变——失败回执末尾的【口径】提示会列出按 HEAD 读取的文件并写明「若修复仅在工作树，先 git add 再复验」。

2. 红线：未登记函数 ≥120 行即红（已登记函数归棘轮管，零增长）。把一个 100 行出头的函数改长时很容易越线——嵌套函数定义的行数也计入外层函数。

处理：不跑 regen_function_size_baseline 去重登记（那等于把新债登记入账），做行为不变的抽取（嵌套 helper 提升为方法 / 把一段回执拼装抽成模块级函数），`git add` 后复验 `pytest tests/unit/test_arch_guards.py`。

在 worktree 里跑门禁时注意：`bash scripts/ci_gate.sh` 的 tier0 预检就会跑这个守卫，越线会让全量门禁在预检处失败。