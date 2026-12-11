---
method_id: seed-anchor-line-before-anchored-edit-on-empty-files-7a9787204be5
name: seed-anchor-line-before-anchored-edit-on-empty-files
description: 写哨兵以形态原因拒绝多行/heredoc 载荷、需在受管工作区落盘全新文件时：目标为空文件（快照 size_bytes=0）而写入契约（edit_file）要求以非空 old_string 锚定既有原文，直接对空目标发起 edit 注定失败。正确顺序：先用哨兵可通过的单行命令（printf/echo）向每个目标写入唯一占位锚行 → 批量重取快照固化新 snapshot_ref → 以占位行为锚 edit_file 替换为全文，靠回执的写后复读一致与 file_contract 校验收口。禁止对空文件并行重复同一无锚 edit。
aliases: 空文件写入报 old_string 为空怎么办, heredoc 被哨兵拦了怎么落盘新文件, 先写占位行再整体替换, 新文件没锚点没法 edit, 占位锚行重取快照再替换
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:d1fee8e0-a62f-4807-a41f-df2e865fe8b6:21:d784a4e3b8d275902d87
evidence_refs: learning:learn:4c674230a19f
created_at: 2026-12-06T21:44:43.415001+08:00
updated_at: 2026-12-06T21:44:43.415001+08:00
---
## Trigger
受写哨兵与文件快照契约管控的工作区内需创建新文件并写入大段内容：shell 多行载荷（heredoc/命令替换/未闭合引号）已被哨兵以形态原因拒绝，且目标文件为空（快照显示 size_bytes=0、空内容哈希）。

## Discriminator
两个当时已在案的事实共同锁定正确动作：①快照元数据已显示目标为空文件（size_bytes=0），而 edit_file 契约要求非空 old_string 锚定既有原文（『old_string 为空无法定位，插入内容请锚定相邻原文』）——空目标上直接发起 edit 是注定失败的形态，并行重复 N 次只会产生 N 份相同失败回执；②哨兵拒绝回执明示出路是『载荷拆成独立命令』——单行 printf/echo 形态可通过。据此应在发起任何 edit 之前先播种锚行，而不是让失败回执来发现这一点。

## Short path
- 未知量：哨兵允许的形态下如何让空文件满足 edit 的锚点前置？→ 用单行 printf/echo 向每个目标文件各写入一行唯一占位锚（通过哨兵的单命令形态）
- 批量重取 snapshot 固化播种后的新 snapshot_ref（file_contract 的前置证据），一次取齐
- 对每个文件以占位锚行为 old_string 发起 edit_file 替换为全文；未知量：是否原子落盘且一致 → 以『修改完成并已校验/写后复读一致』回执为准
- 机械验证收口：pytest/ruff 通过且 worktree 脏集恰等于登记路径集即停止

## Stop conditions
- 每个目标文件都收到『修改完成并已校验』回执且 expected_snapshot_ref 匹配——落盘阶段即停，不做多余复读
- 发现目标文件已含非空原文锚点 → 跳过播种直接 edit，不再 touch/占位
- 哨兵连单行写入也拒绝且无工具契约通道 → 按环境性阻断上报 blocked，不反复微调同一被拒形态重试

## Verification
- 以工具回执为真值：edit 回执须含快照前置匹配与写后复读一致，不得凭记忆认定已写入
- 落盘后 pytest/ruff 通过、worktree 脏集恰为登记路径、零越界，才进入提交/送审阶段

## Counterexamples
- 目标文件已有原文或可锚上下文（快照非空）：直接 edit_file，播种占位行反而污染原文
- 环境提供无需锚点的直写/创建契约工具，或哨兵放行多行载荷：直接写入，整条播种流程是多余跳数
- 内容极短且可安全单行转义：一次单行命令即可完成，占位+替换白多两跳
- 命令确实含 commit/push 等提交语义：此时哨兵拒绝是权威裁决而非形态误伤，应走 lane 正式登记后在分支提交，不得去形态重试
