---
method_id: registry-minted-ids-resolve-via-ledger-query-not-repo-grep-0c28e0cda1b8
name: registry-minted-ids-resolve-via-ledger-query-not-repo-grep
description: 未知量是某个登记实体（lane/goal/task/claim 等 id）的归属、状态或是否重复开发时，按 id 的铸造系统选查询面：回执已证明该 id 由协调登记系统铸造并登记在案，其权威记录在账本查询面（按 workspace scope 的事件流、coordination_status、登记回执），用精确 id 一次查询即可结算。对这类 id 做全库文件内容检索先验近零且必然触发全树扫描——本集两次 60s 超时后才由一次事件流查询解决。工作区内容检索保留给源码/工件域标识符。
aliases: lane/goal的id归属去哪查, search_files全库超时怎么办, 避免重复开发的在途检查, 事件流查id一次命中, 这个id属于代码还是登记系统
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:9370aa26-f1b0-426f-b1de-2e84977f4f83:457:9d7946b862e8b51f4754
evidence_refs: learning:learn:b9dcdf6b73b0
created_at: 2026-11-28T20:47:17.724371+08:00
updated_at: 2026-11-28T20:47:17.724371+08:00
---
## Trigger
需要判定一个登记实体 id（lane/goal/task/claim 等）的归属、状态或是否与他人重复开发，且手头回执（登记/领取/创建回执）已表明该 id 由协调登记系统铸造并登记在案

## Discriminator
id 只出现在登记系统回执中、不在源码/工件中：lane 登记回执已列出重叠 lane 的状态与 paths，coordination_status 回执已示范账本面按 goal 暴露 owner/session——即该 id 的权威记录在账本面；全库 grep 对登记铸造的 id 无命中先验，且首次全树检索 60s 超时本身就是'面选错了'的机械信号

## Short path
- 从手头登记回执确认未知量是元数据（归属/状态/路径重叠），不是文件内容
- 用账本查询面按精确 id 检索一次（事件流带 workspace scope 或 coordination_status），拿到归属与历史 provenance 后立即停止
- 登记路径的存在性交给已有的精确路径 stat/read 回执裁决（'路径不存在'即终局），不补宽搜索
- 把重叠结论记入本 lane 备案、不触碰他人 lane，回到原任务链（补基点 sha、建工作树等）

## Stop conditions
- 账本面回执已给出该 id 的归属/状态/重叠清单——停止一切关于该 id 的检索
- 登记路径存在性已由精确路径 stat/read 回执裁决（存在/不存在均为终局），不再用宽搜索复核

## Verification
- 核对账本回执中的 id、状态、owner、paths 与本任务的重叠判定逐项一致
- 两类来源冲突时以账本面为权威，并在 lane/任务备案中留下引用，不用文件系统旁证推翻账本

## Counterexamples
- 标识符属于工件/源码域（代码符号、报错串、文件名）——此时工作区精确内容/文件名检索才是正确面，不得套用本方法去账本乱查
- 账本查询面不可用或按 id 查无果，且没有任何铸造回执证明该 id 登记在案——此时才允许有界的宽发现
- 需要的是登记实体指向的真实文件内容而非元数据——按登记 paths 精确读取即可，仍不做全树 grep
