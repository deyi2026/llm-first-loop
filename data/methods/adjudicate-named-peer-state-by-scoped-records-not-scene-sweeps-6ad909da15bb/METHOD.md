---
method_id: adjudicate-named-peer-state-by-scoped-records-not-scene-sweeps-6ad909da15bb
name: adjudicate-named-peer-state-by-scoped-records-not-scene-sweeps
description: 接手/推进一个已具名的在途任务前，归属、活跃度、并发改动三个未知量都能用已持有的锚点（对方会话 id、记录 id、精确文件路径）做键控定点查询一次性裁决：按 kind+id 读记录正文得执行者，按 session 过滤事件流取最后动作时间戳得活跃度，对精确路径单独跑 git 查询得改动与否。协调状态全量、收件箱枚举、主题 token 全仓 grep 回答不了任何点名未知量，只扩大候选集；收件箱里陈旧 pending 项是'请求'不是'活动'，不能当并发冲突证据。
aliases: 接手前确认对方会话还活着吗, 归属裁决别翻收件箱, 按会话查活动不扫全库, 单文件有没有人正在改, 场景扫描换点名查询, 陈旧 pending 不是并发证据
status: candidate
source_model: deepseek/deepseek-v4-flash
source_episode_refs: episode:6aad9d83-5beb-41e2-873f-e148e7a1ef6b:1819:ebbcb4c930bf764deb26
evidence_refs: learning:learn:b3bb89ce87a1
created_at: 2026-11-30T23:56:17.740908+08:00
updated_at: 2026-11-30T23:56:17.740908+08:00
---
## Trigger
用户裁决要求接手或推进一个已具名的在途任务（演进记录/lane/文件），且本会话已持有至少一个锚点标识符（对方 session id、记录 id、或精确文件名），需要先裁决归属、对方是否仍活跃、目标文件有无并发写。

## Discriminator
主体与对象均已被具名：状态类未知量存在键控查询面（记录库按 kind+id、事件流按 session 过滤、git 按精确路径），而收件箱全量 pending（含数周前旧项）、状态聚合、'schedule|delivery' 式主题 grep（命中多为无关同名方法文件）与这三个未知量之间没有因果边——这些事实在进入现场扫描之前就已可见。

## Short path
- 按 kind+id 定点读取在途记录正文，解决'归属'（执行者 session 与状态）
- 事件流按对方 session id 过滤，取最近动作时间戳，解决'是否仍在推进'
- 对已知精确路径单独跑 git status/log（主仓库及记录所指 worktree），解决'并发改动'
- 用记录正文中的机器可读原因码在源码树做精确串检索，一步定位缺陷行
- 直读该文件确认机制后即停止发现，转入修复

## Stop conditions
- 归属（执行者身份）、活跃度（最后动作时间戳）、并发改动（精确路径 git 回执）三者各有键控回执支撑时，现场评估结束
- 键控查询返回空或含混时，才升级为宽发现，而不是预先宽发现

## Verification
- 归属结论必须引用记录回执加该 session 事件流时间戳，而非收件箱条目或状态聚合
- '无并发改动'必须来自对精确路径的 git 查询回执，而不是宽 grep 命中集里'没看到'

## Counterexamples
- 尚无任何标识符（只有'某处静默失败'式模糊现象）时，协调状态/worktree 列表等场景扫描正是正确的第一步
- 用户的问题本身就是'收件箱里有什么/谁给我发了请求'——收件箱枚举即目标而非绕路
- 按 session 过滤的事件流不可用或已被轮转清空、记录缺执行者字段时，应退回宽发现并如实标注证据缺口，而非硬猜归属
