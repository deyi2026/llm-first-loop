---
title: lane 终态核验：直接读 data/audit/lanes.jsonl，截断的 reap/queue 输出不能作否定判断
scenario: 需要确认某条 lane 是否已落终态（merged/closed/abandoned），尤其在 Goal 收口或合并闸裁决前。
root_cause: ""
solution: "直接读权威账本 data/audit/lanes.jsonl：grep 出该 lane_id 的全部行，取最后一行（账本为登记行+状态行），用 tr ',' '\n' + grep 提取 status/version/head_sha/verify_ref。不要用 lane_reap(dry_run) 或 lane_queue_status 的输出做否定判断——两者都会截断渲染/省略尾部，目标 lane 可能正好在被省略的部分；也不要靠 search_files 找账本（账本不在常规搜索面）或全仓 grep（易超时）。只读管道命令（grep/tr/tail/cut）可避开 here-doc 交解释器的 E6 硬阻断。"
evidence: "2026-12-19 收口 GOAL-20261219-a0d4e989 时实测：lane_reap(dry_run=true, limit=20) 报「扫描在途 18 条」却只渲染 10 条（idle 最小 33h，目标 lane idle≈0.7h 不在其中）；lane_queue_status 回执 248 项，read_evidence 完整投影仅 358 行≈35 项，尾部（最新项）被省略；search_files(pattern=*lane*, content=lane-42c2e29a) 只命中 docs 回执，不覆盖账本；全仓 grep 超时 60s；here-doc 交解释器被 E6_CATASTROPHIC_HARD 阻断。最终 `grep -n \"lane-42c2e29a\" data/audit/lanes.jsonl | tail -2 | tr ',' '\n' | grep -E '\"(status|version|head_sha|verify_ref)\"'` 返回 status=merged / head_sha=e6ad4e6cb / verify_ref=lane-42c2e29a:07bb3562 / version=8，据此确认终态。"
tags: [lane, goal收口, 证据核验, 输出截断, RULE-AI-34]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-12-19T17:21:13.770271+08:00"
updated_at: "2026-12-19T17:21:13.770271+08:00"
---