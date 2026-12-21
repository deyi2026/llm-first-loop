---
method_id: goal-closure-evidence-refs-via-tracker-task-surface-not-fs-sweep-93e788018aa6
name: goal-closure-evidence-refs-via-tracker-task-surface-not-fs-sweep
description: 权威 tracker 回执已把 goal 判为收口候选（判据全过）并点名建议动作及其输入（update_goal complete + evidence_refs）时，证据引用的权威来源是 tracker 自身任务面：refs 挂在 done 任务上、由 Task Frontier/任务记录供给，账本按 goal id 寻址（如 data/audit/tasks/GOAL-<id>.jsonl）。此时『取证据账本』是 id 寻址的一两跳，不是文件系统发现问题：先 search_files（60s 超时）再 ls data、猜 data/goals、find '*goal*' 的宽枚举只会命中无关 method 卡与截断列表。目录枚举仅作 tracker 面解析失败后的兜底；回执点名的建议动作在权威重查 version 后应直接执行。
aliases: 收口goal时证据refs去哪拿, goal账本按id直取别翻目录, 收口goal别先search_files, 回执已点名建议动作还要不要搜索, update_goal前先查任务面再谈证据
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:b5319fe8-3ce7-43bb-a8c5-fee0e6300d80:3809:8cd65496f04085a2b114
evidence_refs: learning:learn:20189473d71a
created_at: 2026-12-19T23:48:07.830781+08:00
updated_at: 2026-12-19T23:48:07.830781+08:00
---
## Trigger
goal 收口/complete 转换：tracker 回执（coordination_status/goal 详情）已出现『收口候选/判据=goal_gates 全过』行并点名建议动作与 evidence_refs 要求，需要定位或回填证据引用时。

## Discriminator
摩擦点之前回执已给出：①『判据=goal_gates 全过』的裁决与建议动作明细；②姊妹 goal 的『缺自报 evidence_refs（无 done 任务依托，空图 fail-closed）』——证明 refs 挂在 done 任务上、由 tracker 任务面权威供给且 gate 会校验。这把『refs 在哪』从『整个 data/ 目录』缩成『该 goal 的任务记录』；泛模式检索命中几乎全是无关 method 卡，search_files 在大库直接超时。

## Short path
- 解析 tracker 回执：提取 goal id/version、gate 结论、建议动作及其点名输入 evidence_refs——未知量：gate 到底要求什么。
- 一次任务面跳转（Task Frontier/任务详情）：拿 done 任务与 evidence readiness/goal_completion_ready——未知量：refs 挂在哪条任务、是否已验证。
- refs 未内联时，按账本 id 寻址约定（GOAL-<id>.jsonl 这类审计路径）单次直读取 ref 原文——未知量：ref 字符串本身；不做泛模式检索。
- 按回执自身警示先权威重查（快照非事务、核对 expected_version），然后直接执行建议动作 update_goal complete + refs。
- 重拉 tracker 确认 complete/refs 落账即停止；若任务面解析失败才降级为定位查找，仍按精确 id 而非目录扫荡。

## Stop conditions
- tracker 重拉显示 goal complete 且 refs 在账——一切发现动作立即停止。
- 任务面已给出建议动作所需的全部 refs——直接执行，不再枚举文件系统。
- 任务面无 refs/无任务联动——切换假设：refs 需产出（补验证）或沿回执点名的 lane/branch 边取；禁止退回宽枚举。

## Verification
- update_goal 回执 accepted 后，权威重拉一次 tracker：goal 显示 complete 且 evidence_refs 在账，计数与 done 任务的已验证证据一致（本集 4 条）。
- refs 可回溯：每条指向 done 任务的 evidence 项而非目录搜索的命中物。

## Counterexamples
- 回执不含 goal/task id 或证据要求（如口头交接『把那个 goal 收个尾』）：tracker 无锚点，先读设计文档/权威面定位才是第一步，本卡不适用。
- gate 要求的产物在 tracker 之外（如分支上落盘的验证报告）：沿回执已点名的 lane/branch/commit 边直取；若 refs 从未产出，正解是补跑验证生成证据，而不是任何搜索。
- 要查当前回执窗口之外的旧 goal：按精确 id 列审计目录合法；但全 data 的 '*goal*' 模式检索仍不对（本集 31 行命中几乎全为无关方法卡）。
- 续跑活动 goal 找『停点在哪』的场景已另有 frontier-first 卡覆盖：停点判定看 tasks 计数与 checkpoint，与本卡的 refs 定位判别不同，勿互相套用。
