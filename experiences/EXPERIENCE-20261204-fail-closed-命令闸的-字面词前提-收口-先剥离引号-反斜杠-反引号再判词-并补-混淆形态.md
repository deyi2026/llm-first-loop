---
title: "fail-closed 命令闸的\"字面词前提\"收口：先剥离引号/反斜杠/反引号再判词，并补\"混淆形态应拦\"回归"
scenario: "给 fail-closed 的命令闸（lane_main_write_guard）加\"原文不含字面 git 词就放行\"的前提以消除只读命令误拦时，1 个字符的混淆（引号/反斜杠插进 git 词中）即可绕过，而既有解析器本来能拦住。"
root_cause: "前提判定作用在\"原始命令文本\"上，而 shell 在执行前会先做引号去除与反斜杠转义；文本里没有连续 git 字面量 ≠ 执行时没有 git 命令。同时改动只写了\"应放行/应哨兵\"双向用例，没有写\"混淆形态应拦\"用例，所以回退未被测试挡住。"
solution: "1) 前提判定不要直接用原始文本：先剥离单引号、双引号、反斜杠、反引号，再判 \bgit\b；命中即不走快速路径（回到既有解析，方向安全）。2) 任何\"收口/前提\"类改动必须同时写\"应拦\"回归：g\it、g\"it\"、gi''t、反引号拼词，以及全路径 /usr/bin/git、裸 sh -c/bash -c 载荷。3) 用探针做修前/修后对照（同一脚本分别加载旧/新 src），把对照表写进审查文档，再决定是否落地。"
evidence: "探针实测回执（2026-12-04，仓库 ~/Project/llm-first-loop-mirror）：workspace src 与 .releases/69d275a0da1dea6a13a93f14e243de31100be0da/src 的 _git_verbs 对照输出；相关代码 src/llm_loop/core/lane_main_write_guard.py（main 版 :672 精确比较 tokens[i] != \"git\"；:857-864 wrapper 集不含 sh/bash）；文档 docs/ANALYSIS-20261204-code-update-review.md §2.2。"
tags: [fail-closed, 命令闸, lane_main_write_guard, 启发式绕过, 回归测试, 实测对照]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-04T11:16:18.579625+08:00"
updated_at: "2026-12-04T11:16:18.579625+08:00"
---

实测对照（探针 .scratch/probe_guard.py，直接调 _git_verbs；工作区 src vs 运行快照 .releases/69d275a0=main 版 guard）：

- main/运行态：g\it commit → 识别 commit；g"it" commit → 识别；gi''t commit → 识别；`printf g`it commit → 哨兵；事件原命令 find|xargs…; echo "done $(date +%H:%M)" → 哨兵（误拦）；echo "lines=$(wc -l < file)" → 哨兵（误拦）。
- 工作区（原文 \bgit\b 前提）：上述 4 类混淆全部放行（回退）；两类误拦放行（修好）。
- 最小改法（剥离 ' " \ ` 后再判 \bgit\b）：4 类混淆全部保住 + 两类误拦仍修好。

因此：字面词前提只对"动态拼词"（$(printf g)it）有效——而那类在 main 上本来就已放行；真正的收益是误拦，代价是引号/反斜杠混淆。