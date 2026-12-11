---
title: 审稿超窄轮必须写明轮数上限与只报级别，否则子代理会烧尽预算不收敛
scenario: 第 129 期 R3 第一次派发时任务书里写了「只收 P0/P1」但同时要求逐项证据核到具体行，子代理顺手做了全量兜底，14 轮上限用尽后以 exhausted_without_verdict 结束，输出不能当结论用，只能重派。
root_cause: ""
solution: 超窄复审任务书要同时写三件事：①明确的轮数上限（如最多 6 轮工具调用）；②每项只读哪 1-2 个指定文件；③输出只允许固定几行、其余不要写。改法后同一批 4 项复核 4 轮即收敛 PASS。
evidence: 子代理 subagent_4a81a446fb4b（14 轮 exhausted_without_verdict）→ 改任务书后 subagent_193297c7f4d1（4 轮，VERDICT PASS，P0=0 P1=0）。
tags: [审稿, 子代理, 轮数预算, 收敛]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-01T13:40:11.818111+08:00"
updated_at: "2026-12-01T13:40:11.818111+08:00"
---