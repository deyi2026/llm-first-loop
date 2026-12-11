---
method_id: verify-contract-gates-green-before-terminal-done-receipt-9a3f8f05e508
name: verify-contract-gates-green-before-terminal-done-receipt
description: 交付动作成功 ≠ 收口条件满足。契约文本的显式顺序（"核验X、Y、Z…真实成功后 <终态动作>"）本身就是执行顺序：必须先把排在终态回执之前的全部强制核验逐项跑到终态 success（未终态项用有界等待+同一查询定点复查），才发终态回执。本集在主分支 CI 仍在跑时就发了 done，导致封账后仍残留 5 次 120s 等待+3 次复查，且自身账本一度自记"main CI 终态核验未完成"——终态账与悬挂核验自相矛盾，若 CI 变红需事后翻账纠正。
aliases: 合并成功后先验主分支CI再确认完成, 收口回执别提前发, 门禁没绿完先别落终态账, 先核验后封账的顺序, 终态确认什么时候才能发
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:60178c68-fce2-4139-ab20-8de4cd35fa3c:6913:9b73c549581fa3ad8bf1
evidence_refs: learning:learn:f52f03f2180d
created_at: 2026-11-27T23:08:45.793733+08:00
updated_at: 2026-11-27T23:08:45.793733+08:00
---
## Trigger
收口类流程中，契约（用户指令/治理规则）显式按序列出多项核验并以单向终态回执（done/close/确认收口）封账；主要不可逆交付动作（如受保护 merge）刚成功，而契约排在终态回执之前的某项核验（如主分支 CI 终态）尚未取得 success 回执，执行者便被触发要发终态回执。

## Discriminator
两个当时可见的事实：①契约文本对核验项的顺序枚举与"真实成功后"限定词，明确把主分支 CI 核验列在终态回执之前；②可机械比对的清单差——自身账本/已知事实中仍存在"未终态"的强制核验项。无需任何事后信息即可判定终态回执不能发。

## Short path
- 交付动作（merge）成功并取得 MERGED/merge SHA 回执后，继续按契约顺序逐项核验后续门（双 parent、origin/main、主分支 CI），每项用定点权威查询取证，不换宽搜索
- 某核验未到终态时：有界等待 + 同一查询复查，等待期间不重排其他动作、不发终态回执
- 全部强制核验拿到 success 终态后，才发终态回执（带实际 SHA/version 等回执值）
- 终态回执后立即汇总报告，报告之后不再产生任何核验性查询

## Stop conditions
- 契约列出的全部强制核验均有终态 success 回执，且终态回执已发出
- 任一门禁失败/权限不足/base 漂移 → 如实 HOLD，不循环、不代用户批准

## Verification
- 发终态回执前做一次机械比对：自身账本"未完成/接续"清单 ∩ 契约核验清单 = 空集，为空才发
- 终态回执之后，本次任务不得再出现针对契约核验项的查询或等待（只允许报告性输出）

## Counterexamples
- 被验对象由终态动作本身产生（必须先 merge 才存在 main 分支 CI）：只守契约排在 finalize 之前的核验顺序，不把物理上不可能提前的核验也强行前置
- 共享队列/槽位设计明确要求先发 done 以释放资源、核验异步补做（契约写明即从契约，卡收口反而阻塞他人）
- 核验为 by-design skipped 或纯信息性（如 nightly 冒烟）：不阻塞收口
- 核验无终态可能且契约提供 HOLD 路径：按 HOLD 收口，不做无限等待
