---
method_id: dispatch-pinned-alias-resolve-by-field-identity-not-registry-search-208594d47877
name: dispatch-pinned-alias-resolve-by-field-identity-not-registry-search
description: 任务文本要求核对『某代号（别名）会话存在且用途正确』时，先确认该代号是否已被派工/goal 原文的结构化字段（如 target_session）钉死指称：若是，把该字段与协调视图回执里的 self 身份做一次机械相等比较，即闭合『别名↔本会话』归属；用途标签从父 Goal objective 原文直接取得。不要再到收件箱/知识库/文件系统里枚举寻找独立的别名登记记录——定义文本本身就是权威来源；仅当字段缺失、不相等、指向他人，或验收条款要求独立登记制品时，才升级为定点查询。
aliases: 派工代号会话怎么对上自己, 别名绑定看派工原文就够, 翻不到别名登记别硬翻收件箱, 验收用途标签在哪核对, 本会话身份机械比对
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:1598e0e4-1823-42dd-a1de-d019bb3e79ce:234:cdf2eb5acc56ed254e3c
evidence_refs: learning:learn:456640b024e3
created_at: 2026-12-02T21:01:57.513505+08:00
updated_at: 2026-12-02T21:01:57.513505+08:00
---
## Trigger
验收/核验类任务要求确认某具名会话或对象『别名存在且为某用途』，而派工/goal payload 已携带 target_session 等结构化归属字段。

## Discriminator
进入任何存储枚举之前，goal 回执的 target 字段与 coordination_status 回执的 self 字段已同时在手：二者机械相等即证明该代号指本会话；『验收用途』由父 Goal objective 原文（专用验收会话、唯一只读命令）给出。别名是定义文本内的命名，不存在比定义文本更权威的外部登记处。

## Short path
- 读任务 goal 回执，取 payload 中 target_session 字段（未知量：代号指谁）。
- 用 coordination_status 回执的 self 字段做一次机械相等比较 → 归属绑定闭合，不做任何存储枚举。
- 读父 Goal objective 原文 → 验收用途标签闭合。
- 逐字登记任务 → claim → checkpoint 记录事实链 → evidence 指向 defining 回执 → done → 收口。

## Stop conditions
- target 字段与 self 回执相等、用途标签在定义文本原文中 → 停止发现，转入任务登记与收口。
- 字段缺失、不相等或指向第三方 → 才升级到登记处/协调账本的定点查询，而非宽枚举。

## Verification
- 归属结论只能由两份已入账回执的原始字段做相等比较得出，不做语义推断或事后倒推。
- 任务收口的 evidence 引用直接指向 defining 回执（父 goal objective、coordination_status），保证每个验收项可回溯。

## Counterexamples
- 派工文本只给代号、未携带 target 等归属字段 → 判别事实不存在，必须查权威登记处，不可默认指本会话。
- 验收条款明确要求『某登记处/store 中存在该别名的独立登记记录』这一制品 → payload 字段相等不满足条款，仍须读取该记录。
- target 字段指向其他会话或仅是角色描述而非唯一 id → 绑定归属另有其主或存在歧义，升级定点核对而非假设。
