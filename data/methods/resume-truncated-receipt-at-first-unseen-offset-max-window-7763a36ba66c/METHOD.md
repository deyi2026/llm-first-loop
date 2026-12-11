---
method_id: resume-truncated-receipt-at-first-unseen-offset-max-window-7763a36ba66c
name: resume-truncated-receipt-at-first-unseen-offset-max-window
description: 大产物（长 diff、长日志）经命令回执落成 evidence 句柄时，上下文只内联头部，余部需分页续取。此时『从哪读、读多少』已被封套 range 元数据唯一确定：起点取首个未见偏移（不回读已持有的头部），单次 requested_limit 取接口允许上限——bounded_by_server_max=false 说明上限是自设的，取小只会倍增调用数；逐窗严格按 next_start 衔接直到 complete=true。本集两份 diff 回执（307/377 行）头部已内联，仍各从偏移 0、4000 字窗口起重取同一 ref，至少两次调用纯重读已见内容并多付分页轮次。
aliases: 命令输出太长只看到一半怎么办, 长回执分页最少拉几次, 同一段证据重复拉取浪费调用, 从上次看到的地方接着读, 大产物剩余部分怎么取
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:228d5cb8-0770-4768-8766-79999071327f:3:f6ac77869fc2eeed2585
evidence_refs: learning:learn:2ee49a230907
created_at: 2026-12-04T11:22:59.642265+08:00
updated_at: 2026-12-04T11:22:59.642265+08:00
---
## Trigger
工具回执把大产物存成 evidence 句柄、上下文仅见头部（或 range 元数据显示 complete=false / next_start>0），且任务还需要该产物的未见余部时。

## Discriminator
回执内联头部＋封套元数据（next_start/complete/count/blob_sha256/bounded_by_server_max）在当时已把续取方式定死：起点=首个未见偏移，窗口=接口允许的最大值；任何从 0 起的重读只覆盖已持有内容，不产生新信息。

## Short path
- 先判定未知量落在产物哪个 span，是否真的需要整份
- 若内联头部已含所需 span：不发起任何续取，直接使用
- 否则首次续取起点=首个未见偏移，requested_limit 取接口允许的最大窗口
- 返回 complete=false 时严格从 next_start 续读，窗口仍取上限，不回读已持有区间
- complete=true 或所需段落到手即停，转入后续分析

## Stop conditions
- 最后一个窗口 complete=true，整份产物已取得
- 当前未知量所需的具体段落已到手，无需读完整产物
- 续读发现 blob_sha256/内容与已持有头部不一致或新鲜度被证伪：旧句柄作废，改为整份重新获取而非继续拼接

## Verification
- 各窗口区间无缝衔接，且不与回执内联已见区间重叠
- 末窗口 complete=true，或明确确认未知量 span 已覆盖
- 同 一 evidence ref 的偏移 0 重读次数为 0；续取调用数 ≈ ceil(未见字节数/最大窗口)

## Counterexamples
- 内联回执已完整（无截断、无待续 range）：任何续取都是多余动作，直接分析
- 需要端到端完整性校验或跨版本比对：从 0 全量读取＋哈希才是正确动作，偏移续读会跳过校验基础
- 产物可能已被并发写者更新（freshness unknown 且存在并发写手）：对旧句柄做偏移续读可能拼接新旧内容，应整份重新获取
- 产物很小、单个窗口即可覆盖：偏移/窗口策略无增益，一次读完即可
