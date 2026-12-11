---
title: 判断 merge_review 400k 冻结 diff 上限是否被突破：必须按 lane 逐路径实测（登记路径口径），不能用组合候选总量代替
scenario: "四 lane 并行 + 隔离组合候选（~/.cache 下的 git worktree）场景下，需要判断 Host 的 merge_review_start 冻结 diff 上限（host_verify_issuer.py: _FROZEN_DIFF_LIMIT=400_000，_lane() 用 _git(output_limit=...) fail-closed 报 review_diff_too_large）是否被某个单 lane 突破，以便决定是否需要分批审查。此前用「组合材料总量 1,637,804 字符」推断「单 lane 必然超限」，属于口径错误。"
root_cause: ""
solution: "对每个 lane 的 worktree 单独实测「若按登记路径提交则冻结 diff 的字符数」：tracked 变更用 `git diff --no-ext-diff --no-color <base> -- <path>`，untracked 用 `git diff --no-ext-diff --no-color --no-index /dev/null <path>`，逐登记路径落盘后求和（chars 用 len(utf-8 decode)）；同时单独统计「登记外 untracked」总量，防止有人 `git add -A` 把垃圾一起提交。实测（2026-12-05）：B lane-82888688=578,257（30/30 路径）；C lane-060b9a42=190,491（16/16，另有 1,486 个登记外 untracked 共 25,160,488 字符）；D2 lane-3ba8c0c1=250,784（21/32，11 个登记路径无变更）；D lane-e5a581c8 已提交 base..head=60,542（15 文件）但 base..worktree=586,627（50/51）。结论：只有 B 与「D 的未提交全量」超 400k，C/D2/D 已提交部分均在限内。另注意 _start_review_for_lane 的 `len(changed) > 12_000` 是 changed 字符串长度而非文件数。"
evidence: 工具回执：measure_lanes.sh / dump_perpath.sh / analyze.py 实跑输出（analyze_report.json 落盘于 ~/.cache/lfl-v12b11-scratch/measure/）；lane 账本 data/audit/lanes.jsonl 285 行实核；host_verify_issuer.py 第 119-122、264-278、713-715、757-786、861-874 行实读。
tags: [lane, merge_review_start, frozen_diff, 400k, 分批审查, 测量口径]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-12-05T10:08:22.188319+08:00"
updated_at: "2026-12-05T10:08:22.188319+08:00"
---